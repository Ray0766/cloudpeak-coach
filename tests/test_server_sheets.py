"""Server routes, SSE stream and the sheets YAML round trip."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from cloudpeak.hub import Hub
from cloudpeak.models import AugmentNote, Comp, CompUnit, SetData, Sheets, Augment, Champion
from cloudpeak.plan import PlanStore
from cloudpeak.server import create_app, event_stream, same_origin
from cloudpeak.sheets import load_sheets, merge_sheets, save_sheets, validate_sheets


def make_client(tmp_path):
    hub = Hub()
    hub.publish({"offer": None, "plan": []})
    plan = PlanStore(tmp_path / "plan.json", "19")
    calls = []
    app = create_app(
        hub=hub,
        plan=plan,
        get_sheets_payload=lambda: {"comps": [{"id": "a"}], "augments": []},
        valid_comp_ids=lambda: {"a", "b"},
        on_plan_change=lambda: calls.append(1),
    )
    return TestClient(app), hub, calls


def test_routes(tmp_path):
    client, hub, calls = make_client(tmp_path)
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/docs").status_code == 404
    body = client.get("/api/state").json()
    assert body["version"] == 1 and body["state"]["offer"] is None
    assert client.get("/api/sheets").json()["comps"] == [{"id": "a"}]

    r = client.post("/api/plan", json={"comps": ["b", "zzz", "a", "b"]})
    assert r.status_code == 200 and r.json() == {"comps": ["b", "a"]}  # unknown + duplicate dropped
    assert client.get("/api/plan").json() == {"comps": ["b", "a"]}
    assert calls == [1]
    assert client.post("/api/plan", content=b"not json").status_code == 400
    assert client.post("/api/plan", json={"comps": "a"}).status_code == 400
    assert client.post("/api/plan", json={"comps": ["a"] * 13}).status_code == 400
    bad = client.post("/api/plan", json={"comps": []}, headers={"Origin": "http://evil.example"})
    assert bad.status_code == 403


def test_same_origin():
    assert same_origin(None, "127.0.0.1:8765")
    assert same_origin("http://127.0.0.1:8765", "127.0.0.1:8765")
    assert same_origin("HTTP://LOCALHOST", "localhost:80")
    assert not same_origin("http://127.0.0.1:9999", "127.0.0.1:8765")
    assert not same_origin("null", "127.0.0.1:8765")
    assert not same_origin("https://127.0.0.1:8765", "127.0.0.1:8765")


def test_event_stream_sends_state_then_changes():
    hub = Hub()
    hub.publish({"n": 1})

    async def run():
        disconnected = {"v": False}

        async def is_disc():
            return disconnected["v"]

        gen = event_stream(hub, is_disc, poll_s=0.01, ping_s=100)
        first = await gen.__anext__()
        hub.publish({"n": 2})
        second = await gen.__anext__()
        disconnected["v"] = True
        with pytest.raises(StopAsyncIteration):
            await gen.__anext__()
        return first, second

    first, second = asyncio.run(run())
    assert first.startswith("event: state\n") and '"n":1' in first
    assert '"n":2' in second


def _sheets():
    return Sheets(
        set_key="19",
        meta={"set": "19", "updated": "2026-11-21", "sources": ["https://a"]},
        augment_notes={
            "A1": AugmentNote(rating="S", summary="一行", tags=["经济"], comps=["c1"], note="多行\n第二行", source="user"),
            "on": AugmentNote(rating="?", source="draft"),
        },
        comps=[
            Comp(id="c1", name="测试", tier="A", units=[CompUnit(id="U1", role="carry", items=["I1"], star=2), CompUnit(id="U2")],
                 early=["U2"], traits=["2 某羁绊"], augments=["A1"], tempo="7 级搜", difficulty=2, source="draft"),
        ],
    )


def test_sheets_round_trip_and_tolerance(tmp_path):
    s = _sheets()
    save_sheets(s, tmp_path)
    assert load_sheets("19", tmp_path) == s
    assert not list(tmp_path.glob("*.tmp"))
    raw = (tmp_path / "augments.yaml").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")

    (tmp_path / "comps.yaml").write_text("comps:\n- id: x\n  tier: s\n  units: [U1]\n", encoding="utf-8")
    loaded = load_sheets("19", tmp_path)
    assert loaded.comps[0].tier == "S" and loaded.comps[0].units[0].id == "U1"
    (tmp_path / "comps.yaml").write_text("comps:\n- name: 没有 id\n", encoding="utf-8")
    with pytest.raises(ValueError, match="comps.yaml"):
        load_sheets("19", tmp_path)
    (tmp_path / "comps.yaml").write_text("comps: [\n", encoding="utf-8")
    with pytest.raises(ValueError, match="YAML"):
        load_sheets("19", tmp_path)


def test_merge_keeps_user_entries():
    base = _sheets()
    draft = Sheets(
        set_key="19",
        meta={"set": "19", "status": "新导入", "sources": ["https://b"]},
        augment_notes={"A1": AugmentNote(rating="C"), "A2": AugmentNote(rating="B")},
        comps=[Comp(id="c2", name="新"), Comp(id="c1", name="覆盖")],
    )
    merged = merge_sheets(base, draft)
    assert merged.augment_notes["A1"].rating == "S"  # user entry kept
    assert merged.augment_notes["A2"].rating == "B"
    assert "on" in merged.augment_notes  # base-only kept
    assert [c.id for c in merged.comps] == ["c2", "c1"] and merged.comps[1].name == "覆盖"  # c1 was draft
    assert merged.meta["sources"] == ["https://b", "https://a"] and merged.meta["status"] == "新导入"


def test_validate_reports_unknown_ids():
    setdata = SetData(set_key="19", augments=[Augment(id="A1")], champions=[Champion(id="U1")])
    problems = validate_sheets(_sheets(), setdata)
    text = "\n".join(problems)
    assert "on" in text and "U2" in text and "I1" in text
    assert not any("A1" in p and "海克斯笔记" in p for p in problems)

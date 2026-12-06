"""AI coach: anonymised context and the API call (the client is always a fake here). The ``anthropic`` package
is an optional extra: without it the tests of the call are skipped and the coach says what to install."""

import json
import sys
from types import SimpleNamespace

import pytest

import cloudpeak.coach as coach
from cloudpeak.models import Champion, Item, SetData

try:
    import anthropic
    import httpx2 as httpx
except ImportError:  # the optional extra is not installed
    anthropic = httpx = None
needs_sdk = pytest.mark.skipif(anthropic is None, reason="the optional anthropic package is not installed")

SD = SetData(
    set_key="19",
    champions=[Champion(id="U1", names={"zh_cn": "一费"}, cost=1), Champion(id="U4", names={"zh_cn": "四费"}, cost=4)],
    items=[Item(id="IE", names={"zh_cn": "无尽"}, kind="completed")],
)
GAME_ID = 9876543210
RIOT_ID = "Synthname#TAG1"
KEYS = ["a1b2c3d4e5f6a7b8c9d0", "0f9e8d7c6b5a4f3e2d1c"]
NAMES = ["Synthname", "Othername"]


def snaps():
    out = []
    for w, (hp_me, hp_op) in enumerate([(90, 100), (70, 95)], start=1):
        out.append(
            {
                "game_id": GAME_ID, "write": w, "mtime": 1000.0 + w, "length_s": 300 * w, "stage": f"3-{w}", "alive": 2, "me_slot": 0,
                "players": [
                    {"slot": 0, "key": KEYS[0], "name": NAMES[0], "me": True, "health": hp_me, "alive": True, "standing": 2,
                     "units": [{"id": "U1", "star": w, "items": ["IE"]}]},
                    {"slot": 1, "key": KEYS[1], "name": NAMES[1], "me": False, "health": hp_op, "alive": True, "standing": 1,
                     "units": [{"id": "U4", "star": 2, "items": []}]},
                ],
            }
        )
    return out


GAME = {"game_id": GAME_ID, "riot_id": RIOT_ID, "queue": "NORMAL_TFT", "ranked": False, "length_s": 1800, "placement": 2,
        "players": 8, "ended_at": 5000.0, "final": True}
LEDGER = {"game_id": GAME_ID, "totals": {"bought": 7, "star2": 2, "star3": 0}, "screens": {"carousel": 3},
          "units": {"U1": {"bought": 5, "star2": 2, "star3": 0, "copies": 6}}, "events": [{"ts": 1.0, "kind": "purchase", "unit": "U1"}]}
POINTS = [{"key": "1001.000", "time": "02:00:00", "stage": "3-2", "gold": 40, "level": 6, "hp": 70, "call": "存钱", "reasons": ["利息"],
           "action": "升级", "agree": False, "mark": "me", "frame": "F:\\x\\logs\\frames\\a.jpg", "shown": False,
           "lobby": {"write": 1, "alive": 2, "health": 90, "strength": 2.5, "strength_rank": 2, "hp_rank": 2}}]


def test_context_is_compact_and_anonymous():
    ctx = coach.build_context(GAME, snaps(), LEDGER, POINTS, SD, offers=[{"options": ["甲", "乙", None]}])
    text = coach.context_text(ctx)
    for secret in [str(GAME_ID), RIOT_ID, *KEYS, *NAMES, "frames", "02:00:00"]:
        assert secret not in text
    assert ctx["me_slot"] == "slot 0"
    assert ctx["writes"][1]["hp"] == {"slot 0": 70, "slot 1": 95}
    assert ctx["writes"][1]["my_board"] == ["一费2★[无尽]"]
    assert ctx["writes"][1]["star_ups_since_last_write"] == {"slot 0": ["一费1→2★"]}
    assert ctx["writes"][1]["me_rank"] == {"strength": 2, "hp": 2, "of": 2}
    assert [b["slot"] for b in ctx["final_boards"]] == ["slot 1", "slot 0"]
    assert ctx["ledger"]["units"] == {"一费": {"bought": 5, "star2": 2, "star3": 0}} and "events" not in ctx["ledger"]
    assert ctx["decisions"][0]["lobby"] == {"alive": 2, "strength_rank": 2, "hp_rank": 2, "health": 90}
    assert ctx["augment_offers"] == [["甲", "乙"]]
    assert ctx["game"]["placement"] == 2 and "game_id" not in ctx["game"] and "riot_id" not in ctx["game"]
    assert ctx["missing"] == []


def test_context_degrades_and_check_catches_leaks():
    ctx = coach.build_context({}, [], None, [], None)
    assert ctx["writes"] == [] and ctx["me_slot"] is None and len(ctx["missing"]) == 3
    with pytest.raises(coach.CoachError):
        coach.check_anonymous({"x": f"see {KEYS[0]}"}, GAME, snaps())
    with pytest.raises(coach.CoachError):
        coach.check_anonymous({"x": "01234567-89ab-cdef-0123-456789abcdef"}, None, None)
    with pytest.raises(coach.CoachError):
        coach.check_anonymous({"x": str(GAME_ID)}, GAME, None)


class FakeMessages:
    def __init__(self, response=None, exc=None):
        self.calls = []
        self.response = response
        self.exc = exc

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.response


def fake_client(response=None, exc=None):
    messages = FakeMessages(response, exc)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


def response(text="结论：4-1 该升 8。", stop="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop,
        model=coach.MODEL,
        usage=SimpleNamespace(input_tokens=1200, output_tokens=80, cache_read_input_tokens=0, cache_creation_input_tokens=1100),
    )


@needs_sdk
def test_ask_sends_the_context_and_returns_the_answer():
    client, msgs = fake_client(response())
    ctx = coach.build_context(GAME, snaps(), LEDGER, POINTS, SD)
    out = coach.ask("我哪里亏了？", ctx, client=client, history=[("第一问", "第一答")])
    assert out["ok"] and out["answer"] == "结论：4-1 该升 8。" and out["usage"]["output_tokens"] == 80 and not out["truncated"]
    call = msgs.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["output_config"] == {"effort": coach.EFFORT}
    assert call["betas"] == [coach.FALLBACK_BETA] and call["fallbacks"] == "default"
    assert "thinking" not in call and "temperature" not in call
    roles = [m["role"] for m in call["messages"]]
    assert roles == ["user", "assistant", "user"]
    first = call["messages"][0]["content"]
    assert first[0]["cache_control"] == {"type": "ephemeral"} and coach.context_text(ctx) in first[0]["text"]
    assert call["messages"][2]["content"] == [{"type": "text", "text": "问题：我哪里亏了？"}]
    assert str(GAME_ID) not in json.dumps(call, ensure_ascii=False)


@needs_sdk
def test_ask_handles_refusal_truncation_and_errors():
    client, _ = fake_client(response(stop="refusal"))
    assert coach.ask("q", {}, client=client)["ok"] is False
    client, _ = fake_client(response(stop="max_tokens"))
    assert coach.ask("q", {}, client=client)["truncated"] is True
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    err = anthropic.AuthenticationError("bad key", response=httpx.Response(401, request=req), body=None)
    client, _ = fake_client(exc=err)
    out = coach.ask("q", {}, client=client)
    assert out["ok"] is False and "密钥" in out["error"]
    client, _ = fake_client(exc=anthropic.APIConnectionError(request=req))
    assert "连不上" in coach.ask("q", {}, client=client)["error"]
    assert coach.ask("  ", {}, client=client)["error"] == "问题是空的"


@needs_sdk
def test_ask_without_the_key_says_so_and_never_uses_the_standard_variable(monkeypatch):
    monkeypatch.delenv(coach.KEY_ENV, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-be-used")
    built = []
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: built.append(kw))
    out = coach.ask("q", {})
    assert out["ok"] is False and coach.KEY_ENV in out["error"] and built == []


@needs_sdk
def test_client_takes_the_key_from_the_thesis_variable(monkeypatch):
    monkeypatch.setenv(coach.KEY_ENV, "sk-test-thesis")
    built = []

    def fake_anthropic(**kw):
        built.append(kw)
        client, _ = fake_client(response())
        return client

    monkeypatch.setattr(anthropic, "Anthropic", fake_anthropic)
    out = coach.ask("q", {})
    assert out["ok"] and built == [{"api_key": "sk-test-thesis", "base_url": coach.API_BASE}]


def test_without_the_anthropic_package_the_coach_says_what_to_install_and_the_route_answers(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from cloudpeak.hub import Hub
    from cloudpeak.plan import PlanStore
    from cloudpeak.server import create_app

    monkeypatch.setitem(sys.modules, "anthropic", None)  # "import anthropic" now raises ImportError
    monkeypatch.setenv(coach.KEY_ENV, "sk-test-thesis")
    out = coach.ask("我哪里亏了？", {})
    assert out == {"ok": False, "error": coach.NO_SDK} and "pip install" in out["error"] and "可选" in out["error"]
    assert coach.ask(" ", {})["error"] == "问题是空的"  # the empty question is still answered first
    # the context needs no SDK, and the review page's route passes the message on instead of failing
    ctx = coach.build_context(GAME, snaps(), LEDGER, POINTS, SD)
    assert ctx and coach.context_text(ctx)
    app = create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {}, valid_comp_ids=set,
                     coach_ask=lambda gid, question, history: coach.ask(question, ctx))
    res = TestClient(app).post("/api/coach", json={"game_id": str(GAME_ID), "question": "为什么第四？"})
    assert res.status_code == 200 and res.json()["ok"] is False and "anthropic" in res.json()["error"]

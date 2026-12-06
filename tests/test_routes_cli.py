"""The routes added for the panel (augment pick, AI coach, review), the plan's id spaces, the
autostart shortcut (against a temporary Startup folder) and the CLI commands' wiring."""

import os
import shutil
import sys

import pytest
from fastapi.testclient import TestClient

from cloudpeak.coach import CoachError
from cloudpeak.hub import Hub
from cloudpeak.models import Comp, CompUnit, Sheets
from cloudpeak.plan import PlanStore
from cloudpeak.server import COACH_MAX_QUESTION, COACH_MAX_TURNS, create_app

ORIGIN = {"origin": "http://testserver"}


def client(tmp_path, **kw):
    hub = Hub()
    hub.publish({"offer": None})
    app = create_app(hub=hub, plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {},
                     valid_comp_ids=lambda: {"a"}, **kw)
    return TestClient(app)


def test_augment_pick_route(tmp_path):
    seen = []

    def pick(aid, offer_id, slot):
        if aid == "none":
            raise ValueError("不在对局中")
        seen.append((aid, offer_id, slot))
        return {"augment_id": aid, "offer_id": offer_id, "slot": slot, "source": "panel"}

    c = client(tmp_path, augment_pick=pick)
    r = c.post("/api/augment_pick", json={"augment_id": "DA_X", "offer_id": 12, "slot": 1}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["pick"]["augment_id"] == "DA_X" and seen == [("DA_X", 12, 1)]
    assert c.post("/api/augment_pick", json={"augment_id": "DA_X"}).status_code == 200  # no Origin header: same site
    assert c.post("/api/augment_pick", json={"augment_id": "DA_X"}, headers={"origin": "http://evil.example"}).status_code == 403
    assert c.post("/api/augment_pick", json={"augment_id": ""}).status_code == 400
    assert c.post("/api/augment_pick", json={"augment_id": "DA_X", "slot": 11}).status_code == 400
    assert c.post("/api/augment_pick", json={"augment_id": "DA_X", "offer_id": "x"}).status_code == 400
    assert c.post("/api/augment_pick", content=b"[1]").status_code == 400
    r = c.post("/api/augment_pick", json={"augment_id": "none"})
    assert r.status_code == 409 and r.json()["error"] == "不在对局中"
    assert client(tmp_path).post("/api/augment_pick", json={"augment_id": "DA_X"}).status_code == 404


def test_coach_route_checks_origin_and_sizes(tmp_path):
    asked = []

    def ask(game_id, question, history):
        if game_id == "404":
            raise CoachError("找不到这局的记录")
        asked.append((game_id, question, history))
        return {"ok": True, "answer": "多搜一点", "usage": {"input_tokens": 1}}

    c = client(tmp_path, coach_ask=ask)
    r = c.post("/api/coach", json={"game_id": 123, "question": " 4-1 该搜吗 ", "history": [["上一问", "上一答"]]}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["answer"] == "多搜一点"
    assert asked == [("123", "4-1 该搜吗", [("上一问", "上一答")])]
    assert c.post("/api/coach", json={"game_id": 1, "question": "q"}, headers={"origin": "http://evil.example"}).status_code == 403
    assert c.post("/api/coach", json={"game_id": 1, "question": "x" * (COACH_MAX_QUESTION + 1)}).status_code == 400
    assert c.post("/api/coach", json={"game_id": 1, "question": "q", "history": [["a", "b"]] * (COACH_MAX_TURNS + 1)}).status_code == 400
    assert c.post("/api/coach", json={"game_id": 1, "question": "q", "history": [["a"]]}).status_code == 400
    assert c.post("/api/coach", json={"game_id": "abc", "question": "q"}).status_code == 400
    assert c.post("/api/coach", json={"game_id": 1, "question": ""}).status_code == 400
    assert c.post("/api/coach", content=b"{bad", headers={"content-type": "application/json"}).status_code == 400
    r = c.post("/api/coach", json={"game_id": 404, "question": "q"})
    assert r.status_code == 400 and r.json() == {"ok": False, "error": "找不到这局的记录"}
    assert len(asked) == 1
    assert client(tmp_path).post("/api/coach", json={"game_id": 1, "question": "q"}).status_code == 404


def test_review_route_serves_load_review(tmp_path):
    c = client(tmp_path, get_review=lambda: {"games": [{"id": "1"}], "overall": {}, "personal": {"available": False}})
    assert c.get("/api/review").json()["personal"] == {"available": False}


def test_plan_accepts_every_comp_id_space():
    from cloudpeak.cli import comp_ids_for_plan

    sheets = Sheets(set_key="19", comps=[Comp(id="academy_a", name="甲", units=[CompUnit(id="A")])])
    ids = comp_ids_for_plan(sheets, {"comps": [{"id": 427005, "units": []}]}, {"comps": [{"id": "c_x", "slug": "kda-neeko"}]})
    # "academy:<id>": the key the in-game search and the offer cards' 搭配 lock by (lock:academy:<id> was dropped, and
    # the lock with it)
    assert ids == {"academy_a", "academy:academy_a", "427005", "metatft:427005", "c_x", "blitz:c_x", "kda-neeko"}


def test_live_app_wires_review_coach_and_picks(tmp_path, monkeypatch):
    import cloudpeak.cli as cli
    import cloudpeak.review as review
    from cloudpeak.config import DEFAULTS
    from cloudpeak.models import SetData

    got = {}
    monkeypatch.setattr(review, "load_review", lambda setdata, **kw: got.update(kw) or {"games": [], "overall": {}})
    cache = type("C", (), {"get": staticmethod(lambda: Sheets(set_key="19"))})()
    app = cli._build_app(DEFAULTS, "19", SetData(set_key="19"), Hub(), PlanStore(tmp_path / "p.json", "19"), cache, lambda: None,
                         get_bundles=lambda: ({"comps": []}, None), augment_pick=lambda a, o, s: {"augment_id": a})
    c = TestClient(app)
    assert c.get("/api/review").status_code == 200 and got["bundle"] == {"comps": []} and "db_path" in got and "alias" in got
    assert c.post("/api/augment_pick", json={"augment_id": "DA_X"}).json()["pick"] == {"augment_id": "DA_X"}
    off = {**DEFAULTS, "coach": {"enabled": False}}
    app = cli._build_app(off, "19", SetData(set_key="19"), Hub(), PlanStore(tmp_path / "p.json", "19"), cache, lambda: None,
                         get_bundles=lambda: (None, None))
    assert TestClient(app).post("/api/coach", json={"game_id": 1, "question": "q"}).status_code == 404


def _review_with_names():
    """A review payload shaped like load_review's, with made-up names and game ids."""
    row = lambda slot, name, me=False: {"slot": slot, "name": name, "me": me, "hp": [80], "strength": [10.0]}  # noqa: E731
    board = lambda slot, name: {"slot": slot, "name": name, "me": slot == 0, "standing": slot + 1, "alive": True,  # noqa: E731
                                "health": 50, "strength": 1.0, "unit_count": 1,
                                "units": [{"id": "U", "name": "某棋子", "cost": 1, "star": 2, "items": [], "power": 1.0}]}

    def game(gid, names):
        return {"id": str(gid), "game": {"game_id": gid, "placement": 3, "queue": "RANKED_TFT"},
                "points": [{"key": "1.000", "stage": "3-2", "frame": "F:/x/logs/frames/s/round-3-2.jpg", "lobby": {"health": 50}}],
                "offers": [{"time": "12:00:00", "options": ["海克斯"], "frame": "F:/x/logs/frames/s/offer-01.jpg"}],
                "rounds": {"players": [row(i, n, i == 0) for i, n in enumerate(names)],
                           "final_boards": [board(i, n) for i, n in enumerate(names)]}}

    return {"games": [game(7700000002, ["Made Up One", "Made Up Two"]), game(7700000001, ["Made Up Three", "Made Up Four"]),
                      {"id": "unassigned", "game": None, "points": [], "offers": [], "rounds": None}],
            "overall": {}, "personal": {"available": False}}


def test_the_demo_review_page_shows_synthetic_names_and_game_ids(tmp_path, monkeypatch):
    import json

    import cloudpeak.cli as cli
    import cloudpeak.coach as coach
    import cloudpeak.review as review
    from cloudpeak.config import DEFAULTS
    from cloudpeak.models import SetData

    served = {}

    def build(i):
        return {"offer": None}

    build.bundles = (None, None)
    monkeypatch.setattr(cli, "load_config", lambda: DEFAULTS)
    monkeypatch.setattr(cli, "plan_path", lambda: tmp_path / "plan.json")
    monkeypatch.setattr(cli, "_require_setdata", lambda key: SetData(set_key=key))
    monkeypatch.setattr(cli, "_demo_states", lambda *a, **k: build)
    monkeypatch.setattr(cli, "_serve", lambda app, cfg, args: served.update(app=app))
    monkeypatch.setattr(review, "load_review", lambda setdata, **kw: _review_with_names())
    built = []
    monkeypatch.setattr(coach, "context_for_game", lambda gid, setdata, **kw: built.append(gid) or {"game": gid})
    monkeypatch.setattr(coach, "ask", lambda q, ctx, **kw: {"ok": True, "answer": "a"})
    cli.cmd_demo(cli.build_parser().parse_args(["demo"]))
    c = TestClient(served["app"])
    data = c.get("/api/review").json()
    text = json.dumps(data, ensure_ascii=False)
    for secret in ("Made Up", "7700000001", "7700000002", "frames"):
        assert secret not in text, secret
    first = data["games"][0]
    assert [r["name"] for r in first["rounds"]["players"]] == ["P1", "P2"] and first["rounds"]["final_boards"][1]["name"] == "P2"
    assert first["id"] == str(first["game"]["game_id"]) and first["points"][0]["frame"] is None
    assert data["games"][0]["game"]["game_id"] > data["games"][1]["game"]["game_id"]  # newer games, higher numbers
    assert data["games"][2]["id"] == "unassigned" and data["games"][0]["rounds"]["final_boards"][0]["units"][0]["name"] == "某棋子"
    assert c.get("/api/review").json() == data  # the same numbers on every load
    # the coach box sends the synthetic id; the coach gets the real game (its context is anonymised)
    r = c.post("/api/coach", json={"game_id": first["game"]["game_id"], "question": "q"}, headers=ORIGIN)
    assert r.status_code == 200 and built == ["7700000002"]
    r = c.post("/api/coach", json={"game_id": 7700000001, "question": "q"}, headers=ORIGIN)
    assert r.status_code == 400 and built == ["7700000002"]  # a real id is not a demo id
    assert c.get("/api/frame", params={"path": "x.jpg"}).status_code == 404  # no screenshots (they show the names)


def test_the_demo_keeps_its_selections_and_clicks_in_memory_and_writes_no_file_for_them(tmp_path, monkeypatch):
    """They went to a folder in the temp folder that was removed when the demo ended - and stayed when its
    window was closed or the process killed after a click. Nothing is written now, so nothing can stay."""
    import tempfile

    import cloudpeak.augments as augments
    import cloudpeak.cli as cli
    from cloudpeak import demo
    from cloudpeak.config import DEFAULTS
    from cloudpeak.models import SetData

    temp, real = tmp_path / "temp", tmp_path / "logs-games"  # the temp folder; where a real game's picks go
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))  # what tempfile.gettempdir() answers
    monkeypatch.setattr(augments, "PICKS_DIR", real)
    seen = {}

    def demo_states(cfg, set_key, setdata, cache, plan, picks, write=True):
        seen["picks"] = picks
        picks.offer(demo.DEMO_GAME_ID, {"type": "offer_change", "offer_id": 1, "slots": [{"slot": 0, "id": "DA_A1", "shown": ["DA_A1"], "rerolls": 0}]}, "4-2")
        build = lambda i: {"offer": None}  # noqa: E731
        build.bundles = (None, None)
        return build

    def serve(app, cfg, args):  # while the demo runs: an "I took this" click, as the panel's button sends it
        taken = seen["picks"].pick(demo.DEMO_GAME_ID, None, "DA_A1", "panel", offer_id=1, slot=0)
        seen["taken"] = (taken["augment_id"], taken["stage"], seen["picks"].picks(demo.DEMO_GAME_ID)[0]["source"])
        seen["while_serving"] = sorted(p.name for p in temp.iterdir())
        if seen.get("interrupt"):
            raise KeyboardInterrupt

    monkeypatch.setattr(cli, "load_config", lambda: DEFAULTS)
    monkeypatch.setattr(cli, "plan_path", lambda: tmp_path / "plan.json")
    monkeypatch.setattr(cli, "_require_setdata", lambda key: SetData(set_key=key))
    monkeypatch.setattr(cli, "_demo_states", demo_states)
    monkeypatch.setattr(cli, "_serve", serve)
    args = cli.build_parser().parse_args(["demo"])
    cli.cmd_demo(args)
    assert seen["taken"] == ("DA_A1", "4-2", "panel") and seen["picks"].on_disk is False  # the click counts, in memory
    assert seen["while_serving"] == [] and list(temp.iterdir()) == [] and not real.exists()  # no file while it runs or after
    seen["interrupt"] = True
    with pytest.raises(KeyboardInterrupt):
        cli.cmd_demo(args)
    assert list(temp.iterdir()) == [] and not real.exists()  # also after Ctrl+C
    cli.cmd_demo(cli.build_parser().parse_args(["demo", "--dump", str(tmp_path / "states.json")]))
    assert (tmp_path / "states.json").exists() and list(temp.iterdir()) == [] and not real.exists()
    # a real game's picks are still written and read back
    kept = augments.AugmentPicks(out_dir=tmp_path / "kept")
    kept.pick(7, "3-2", "DA_A1", "panel")
    assert (tmp_path / "kept" / "7.augments.json").exists() and augments.AugmentPicks(out_dir=tmp_path / "kept").picks(7)[0]["augment_id"] == "DA_A1"


def test_the_demo_keeps_its_pins_and_locks_in_memory_and_is_a_game_of_its_own(tmp_path, monkeypatch):
    """A pin or a lock made while trying the demo went to data/plan.json; the lock named no game there, so the
    next real game took it for its own. And a lock saved in a real game showed in the demo as its lock."""
    import json

    import cloudpeak.cli as cli
    from cloudpeak import demo
    from cloudpeak.config import DEFAULTS
    from cloudpeak.models import SetData

    def build(i):
        return {"offer": None}

    build.bundles = (None, None)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"set": "19", "comps": ["a"], "lock": {"comp": "b", "game": "7700000009"}}), encoding="utf-8")
    saved, served = path.read_bytes(), {}
    monkeypatch.setattr(cli, "load_config", lambda: DEFAULTS)
    monkeypatch.setattr(cli, "plan_path", lambda: path)
    monkeypatch.setattr(cli, "_require_setdata", lambda key: SetData(set_key=key))
    monkeypatch.setattr(cli, "_demo_states", lambda cfg, set_key, setdata, cache, plan, picks: served.update(plan=plan) or build)
    monkeypatch.setattr(cli, "comp_ids_for_plan", lambda *a: {"a", "b", "c"})
    monkeypatch.setattr(cli, "_serve", lambda app, cfg, args: served.update(app=app))
    cli.cmd_demo(cli.build_parser().parse_args(["demo"]))
    c = TestClient(served["app"])
    assert c.get("/api/plan").json() == {"comps": ["a"]}  # the saved pins; the lock is another game's
    assert c.post("/api/plan", json={"comps": ["a", "c", "lock:c"]}, headers=ORIGIN).json() == {"comps": ["a", "c", "lock:c"]}
    assert served["plan"].lock_for(demo.DEMO_GAME_ID) == "c"  # the demo's own game holds the lock made in it
    # the players of the saved game it shows are hashed without giving the home a salt file (here tmp_path/.stats_salt)
    from cloudpeak.stats import player_hash

    assert len(player_hash("someone")) == 20
    assert path.read_bytes() == saved and [p.name for p in tmp_path.iterdir()] == ["plan.json"]
    assert PlanStore(path, "19").lock_for(7700000009) == "b"  # the real game still has its lock


def test_coach_context_is_built_for_every_question_so_new_marks_reach_it(monkeypatch):
    """The player marks a disagreement on the review page between two questions: the second one sees it."""
    import cloudpeak.coach as coach
    from cloudpeak.cli import _coach_ask
    from cloudpeak.config import DEFAULTS

    marks = {"1000.000": None}
    built, asked = [], []
    monkeypatch.setattr(coach, "context_for_game", lambda gid, setdata, **kw: built.append(gid) or {"game": gid, "marks": dict(marks)})
    monkeypatch.setattr(coach, "ask", lambda q, ctx, **kw: asked.append((q, ctx, kw)) or {"ok": True})
    ask = _coach_ask({**DEFAULTS, "coach": {"enabled": True, "model": "m-x", "effort": "low"}}, None, {})
    ask("1", "a", [])
    marks["1000.000"] = "me"
    ask("1", "b", [("a", "x")])
    assert built == ["1", "1"] and asked[1][2] == {"history": [("a", "x")], "model": "m-x", "effort": "low"}
    assert [a[1]["marks"]["1000.000"] for a in asked] == [None, "me"]


# ------------------------------------------------------------------ autostart


needs_powershell = pytest.mark.skipif(sys.platform != "win32" or shutil.which("powershell") is None, reason="Windows shortcut")


@needs_powershell
def test_autostart_install_status_remove_in_a_temp_startup_folder(tmp_path):
    from cloudpeak import autostart

    folder = tmp_path / "启动 Startup"
    assert autostart.status(folder) == {"installed": False, "path": str(folder / autostart.LINK_NAME)}
    link = autostart.install(folder)
    assert link.exists() and link.name == autostart.LINK_NAME
    st = autostart.status(folder)
    want = autostart.command()
    assert st["installed"] and st["current"], st
    assert st["target"].lower() == want["target"].lower() and st["target"].endswith(os.path.join(".venv", "Scripts", "python.exe"))
    assert st["arguments"] == "-m cloudpeak live --no-browser" and st["window_style"] == autostart.WINDOW_MINIMIZED
    assert autostart.remove(folder) is True and not link.exists() and autostart.remove(folder) is False


def test_autostart_cli_uses_the_given_folder(tmp_path, monkeypatch, capsys):
    from cloudpeak import autostart, cli

    calls = []
    monkeypatch.setattr(autostart, "install", lambda folder=None, **k: calls.append(("install", folder)) or folder / "x.lnk")
    monkeypatch.setattr(autostart, "status", lambda folder=None, **k: {"installed": False, "path": str(folder)})
    cli.main(["autostart", "install", "--dir", str(tmp_path)])
    cli.main(["autostart", "status", "--dir", str(tmp_path)])
    assert calls == [("install", tmp_path)] and "未安装" in capsys.readouterr().out


def test_icons_sync_command_prints_the_counts(monkeypatch, capsys):
    import cloudpeak.vision as vision
    from cloudpeak import cli

    seen = []
    monkeypatch.setattr(vision, "sync_icons", lambda set_key, channel, log=print: seen.append((set_key, channel)) or
                        {"items": {"a": 1, "b": 2}, "augments": {"c": 3}, "armory_items": {}})
    cli.main(["icons", "sync", "--set", "19", "--channel", "pbe"])
    assert seen == [("19", "pbe")] and "items 2，augments 1，armory_items 0" in capsys.readouterr().out


def test_a_raising_review_answers_its_error_as_json(tmp_path):
    def broken():
        raise TypeError("'<' not supported")

    r = client(tmp_path, get_review=broken).get("/api/review")
    assert r.status_code == 500 and "TypeError" in r.json()["error"]


def test_a_request_for_another_host_name_is_refused_on_every_route(tmp_path):
    """DNS rebinding: a page on rebind.test whose name now points at 127.0.0.1 sends Host and Origin alike."""
    from cloudpeak.server import serve_hosts

    asked = []
    c = client(tmp_path, get_review=lambda: {"games": [{"id": "1", "name": "Made Up"}], "overall": {}},
               coach_ask=lambda g, q, h: asked.append(g) or {"ok": True, "answer": "a"},
               mark_review=lambda k, v: asked.append(k))
    rebind = {"host": "rebind.test:8770", "origin": "http://rebind.test:8770"}
    for method, url, kw in (("get", "/", {}), ("get", "/review", {}), ("get", "/static/app.js", {}), ("get", "/api/state", {}),
                            ("get", "/api/events", {}), ("get", "/api/review", {}), ("get", "/api/sheets", {}),
                            ("post", "/api/coach", {"json": {"game_id": 1, "question": "q"}}),
                            ("post", "/api/plan", {"json": {"comps": ["a"]}}),
                            ("post", "/api/review/mark", {"json": {"key": "1.000", "verdict": "me"}})):
        r = getattr(c, method)(url, headers=rebind, **kw)
        assert r.status_code == 403, (method, url, r.status_code)
    assert asked == []
    # the panel's own addresses (a phone on the LAN uses the PC's IP) still answer
    for host in ("127.0.0.1:8770", "localhost:8770", "[::1]:8770", "192.168.1.5:8770"):
        assert c.get("/api/state", headers={"host": host}).status_code == 200, host
    # on an allowed Host a POST from another origin is still refused (CSRF)
    assert c.post("/api/coach", json={"game_id": 1, "question": "q"},
                  headers={"host": "127.0.0.1:8770", "origin": "http://evil.example"}).status_code == 403
    # once served: only the listening port, and the configured host name
    serve_hosts(c.app, "mypc.lan", 8770)
    assert c.get("/api/state", headers={"host": "127.0.0.1:9999"}).status_code == 403
    assert c.get("/api/state", headers={"host": "mypc.lan:8770"}).status_code == 200


def test_the_demo_aims_at_the_lock_before_the_pins_as_live_does(tmp_path, monkeypatch):
    """PlanStore.get() lists the pins then "lock:<id>"; the target reads the first entry, so the demo
    must hand the panel the lock first (PlanStore.aim), while the comps table keeps get()."""
    import cloudpeak.cli as cli
    import cloudpeak.compcard as compcard
    import cloudpeak.demo as demo
    import cloudpeak.extstats as extstats
    import cloudpeak.panel as panel
    import cloudpeak.state as state
    from cloudpeak.augments import AugmentPicks
    from cloudpeak.config import DEFAULTS
    from cloudpeak.models import SetData

    monkeypatch.setattr(extstats, "load_bundle", lambda key: None)
    monkeypatch.setattr("cloudpeak.blitz.load_blitz", lambda key: None)
    monkeypatch.setattr(compcard, "load_blitz_raw", lambda key: None)
    for name, value in (("demo_match", None), ("demo_huds", []), ("demo_offer_steps", []), ("armory_frames", [])):
        monkeypatch.setattr(demo, name, lambda *a, _v=value, **k: _v)
    monkeypatch.setattr(demo, "demo_vision", lambda *a, **k: {})
    seen = {}

    class Stop(Exception):
        pass

    def build_state(**kw):
        seen["state_plan"] = kw["plan"]
        return {}

    def panel_build(self, inp):
        seen["aim"] = inp.plan
        raise Stop

    monkeypatch.setattr(state, "build_state", build_state)
    monkeypatch.setattr(panel.Panel, "build", panel_build)
    plan = PlanStore(tmp_path / "plan.json", "19")
    plan.set(["blitz:pin_a", "blitz:pin_b", "lock:blitz:locked_c"])
    assert plan.get() == ["blitz:pin_a", "blitz:pin_b", "lock:blitz:locked_c"]
    build = cli._demo_states(DEFAULTS, "19", SetData(set_key="19"), cli.SheetsCache("19"), plan,
                             AugmentPicks(out_dir=tmp_path / "picks"))
    with pytest.raises(Stop):
        build(0)
    assert seen["aim"] == ["lock:blitz:locked_c", "blitz:pin_a", "blitz:pin_b"]
    assert seen["state_plan"] == plan.get()
    plan.set(["blitz:pin_a"])  # unlocked: the first pin
    with pytest.raises(Stop):
        build(0)
    assert seen["aim"] == ["blitz:pin_a"]


def test_plan_aim_is_the_lock_then_the_pins_only_while_the_lock_applies(tmp_path):
    plan = PlanStore(tmp_path / "plan.json", "19")
    plan.set(["a", "lock:b"])
    assert plan.aim() == ["lock:b", "a"]
    assert plan.lock_for("g1") == "b" and plan.aim() == ["lock:b", "a"]
    assert plan.lock_for(None) is None and plan.aim() == ["a"]  # between games the lock does not apply
    assert plan.lock_for("g2") is None and plan.aim() == ["a"]  # a later game cleared it


def test_an_academy_comp_locked_by_its_key_is_the_target(tmp_path):
    """The in-game search and the offer cards' 搭配 lock a TFT Academy comp as lock:academy:<id>: the plan keeps it and the
    panel takes it as the target (it was dropped, and the lock in place with it)."""
    from cloudpeak.cli import comp_ids_for_plan
    from cloudpeak.models import Champion, SetData
    from cloudpeak.panel import PanelInput, pick_target

    sheets = Sheets(set_key="19", comps=[Comp(id="academy_a", name="甲阵", units=[CompUnit(id="A"), CompUnit(id="B")])])
    store = PlanStore(tmp_path / "plan.json", "19")
    assert store.set(["lock:academy:academy_a"], valid_ids=comp_ids_for_plan(sheets, None, None)) == ["lock:academy:academy_a"]
    sd = SetData(set_key="19", champions=[Champion(id=u, names={"zh_cn": u}, cost=1) for u in "AB"])
    t = pick_target(PanelInput(setdata=sd, sheets=sheets, plan=["lock:academy:academy_a"]), None, None, [])
    assert t is not None and t["found"] and t["lock"] == "game" and t["name"] == "甲阵"


def test_the_theme_switch_is_kept_and_goes_with_every_state(tmp_path):
    from cloudpeak.server import ThemeStore

    store = ThemeStore(tmp_path / "ui.json")
    c = client(tmp_path, theme_store=store)
    assert c.get("/api/state").json()["state"]["ui_theme"] == "auto"
    v0 = c.get("/api/state").json()["version"]
    assert c.post("/api/theme", json={"theme": "light"}).json() == {"theme": "light"}
    got = c.get("/api/state").json()
    assert got["state"]["ui_theme"] == "light" and got["version"] > v0  # a new version: the feed sends it at once
    assert ThemeStore(tmp_path / "ui.json").get()[1] == "light"  # kept for the next start
    assert c.post("/api/theme", json={"theme": "purple"}).status_code == 400
    assert c.post("/api/theme", json={"theme": "dark"}, headers={"origin": "http://evil.example"}).status_code == 403

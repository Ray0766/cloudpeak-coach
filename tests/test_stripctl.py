"""The strip's actions (cloudpeak.stripctl, POST /api/strip/act): locking the target, unlocking, and walking the
ring of the target and its alternatives - all through the plan, as the full view's buttons do, the pre-game
pins untouched. Synthetic comps only."""

from __future__ import annotations

from fastapi.testclient import TestClient

import cloudpeak.server as server
from cloudpeak.hub import Hub
from cloudpeak.plan import LOCK_PREFIX, PlanStore
from cloudpeak.stripctl import RING_FRESH_S, StripControls, clean_controls

COMPS = {"blitz:a": "甲阵", "blitz:b": "乙阵", "blitz:c": "丙阵"}
ORIGIN = {"origin": "http://testserver"}


def panel_state(plan: list[str], suggested: str = "blitz:a", comps: dict[str, str] = COMPS) -> dict:
    """The target block as the panel builds it: the in-game lock, else the first pin, else the suggestion; the
    other comps as its alternatives (the first two, as panel.ALTERNATIVES)."""
    lock = next((p[len(LOCK_PREFIX):] for p in plan if p.startswith(LOCK_PREFIX)), None)
    pins = [p for p in plan if not p.startswith(LOCK_PREFIX)]
    key = lock or (pins[0] if pins else suggested)
    if key not in comps:
        return {"target": None, "plan": plan}
    alts = [{"key": k, "name": n} for k, n in comps.items() if k != key][:2]
    return {"plan": plan, "target": {"key": key, "name": comps[key], "found": True, "lock": "game" if lock else ("pin" if pins else None),
                                     "pinned": bool(lock or pins), "alternatives": alts}}


class Rig:
    """A plan file, the state built from it after every change, and a clock."""

    def __init__(self, tmp_path, pins=(), comps=COMPS, valid=None):
        self.plan = PlanStore(tmp_path / "plan.json", "19")
        self.plan.set(list(pins))
        self.comps, self.valid, self.now, self.applied = comps, valid, 100.0, []
        self.ctl = StripControls(lambda: panel_state(self.plan.get(), comps=self.comps), self.plan, self.apply, clock=lambda: self.now)

    def apply(self, comps):
        self.applied.append(list(comps))
        return self.plan.set(comps, valid_ids=self.valid)

    def lock(self):
        return next((p[len(LOCK_PREFIX):] for p in self.plan.get() if p.startswith(LOCK_PREFIX)), None)


def test_lock_holds_the_target_for_this_game_and_unlock_gives_it_back_the_pins_untouched(tmp_path):
    rig = Rig(tmp_path, pins=["blitz:b"])
    res = rig.ctl.act("lock")  # no key: the target on show (the first pin here)
    assert res == {"ok": True, "action": "lock", "key": "blitz:b", "name": "乙阵", "error": None}
    assert rig.plan.get() == ["blitz:b", "lock:blitz:b"] and rig.plan.pins() == ["blitz:b"]
    res = rig.ctl.act("lock", "blitz:c")  # the key the button was drawn with
    assert (res["ok"], res["key"], res["name"]) == (True, "blitz:c", "丙阵") and rig.plan.get() == ["blitz:b", "lock:blitz:c"]
    assert rig.ctl.act("unlock")["ok"] and rig.plan.get() == ["blitz:b"]
    assert rig.plan.aim() == ["blitz:b"]  # the pin is the target again
    # one key for both (the strip's hotkey): lock what is on show, and unlock on the next press
    res = rig.ctl.act("lock_toggle")
    assert (res["action"], res["key"]) == ("lock", "blitz:b") and rig.plan.get() == ["blitz:b", "lock:blitz:b"]
    assert rig.ctl.act("lock_toggle")["action"] == "unlock" and rig.plan.get() == ["blitz:b"]


def test_next_walks_the_target_and_its_alternatives_in_a_ring(tmp_path):
    rig = Rig(tmp_path)
    seen = []
    for _ in range(4):
        res = rig.ctl.act("next")
        assert res["ok"] and res["of"] == 3 and rig.lock() == res["key"]
        seen.append((res["key"], res["name"], res["index"]))
        rig.now += 5.0
    # the suggestion 甲 was on show: its alternatives in order, then 甲 itself (locked), then round again
    assert seen == [("blitz:b", "乙阵", 1), ("blitz:c", "丙阵", 2), ("blitz:a", "甲阵", 0), ("blitz:b", "乙阵", 1)]
    assert rig.plan.pins() == []


def test_a_press_after_a_minute_or_after_another_lock_starts_from_what_is_on_show_then(tmp_path):
    rig = Rig(tmp_path)
    assert rig.ctl.act("next")["key"] == "blitz:b"
    rig.now += RING_FRESH_S + 1  # later in the game: 乙 is the target, its alternatives now are 甲, 丙
    assert rig.ctl.act("next")["key"] == "blitz:a"
    rig.now += 1
    assert rig.ctl.act("next")["key"] == "blitz:c"  # the same ring: 乙 -> 甲 -> 丙
    rig.plan.set(["lock:blitz:a"])  # locked in the full view meanwhile
    rig.now += 1
    assert rig.ctl.act("next")["key"] == "blitz:b"  # a new ring from 甲: its first alternative
    assert rig.ctl.act("unlock")["ok"] and rig.lock() is None
    rig.now += 1
    assert rig.ctl.act("next")["key"] == "blitz:b"  # unlocked: the suggestion 甲 again, then its first alternative


def test_an_action_that_cannot_be_done_says_why_and_changes_nothing(tmp_path):
    none = Rig(tmp_path / "a", comps={})
    assert none.ctl.act("lock") == {"ok": False, "action": "lock", "key": None, "name": None, "error": "还没有目标阵容"}
    assert none.ctl.act("next")["error"] == "还没有目标阵容" and none.applied == []
    alone = Rig(tmp_path / "b", comps={"blitz:a": "甲阵"})
    assert alone.ctl.act("next")["error"] == "没有备选阵容" and alone.applied == []
    gone = Rig(tmp_path / "c", valid={"blitz:a"})  # the data no longer has 乙
    res = gone.ctl.act("next")
    assert (res["ok"], res["key"], res["error"]) == (False, "blitz:b", "这套阵容不在现有数据里") and gone.lock() is None
    assert gone.ctl.act("dance")["ok"] is False


# ------------------------------------------------------------------ the strip window's clicks


RAIL = [{"id": "lock", "rect": [0.6893, 0.004, 0.775, 0.124], "key": "blitz:c"}, {"id": "next", "rect": [0.7821, 0.004, 0.8929, 0.124]},
        {"id": "hide", "rect": [0.9, 0.004, 0.9893, 0.124]}]  # as the strip page draws them: its top right corner
LOCK, NEXT, HIDE, ADVICE = (0.73, 0.06), (0.83, 0.06), (0.95, 0.06), (0.4, 0.5)  # points on each, and on none


def test_the_pages_report_is_checked():
    assert clean_controls(RAIL) == RAIL
    assert clean_controls([{"id": "show", "rect": [-0.2, 0, 1.4, 1]}]) == [{"id": "show", "rect": [0.0, 0.0, 1.0, 1.0]}]  # clamped to the window
    assert clean_controls([]) == []
    for bad in (None, {"id": "lock"}, [{"id": "buy", "rect": [0, 0, 1, 1]}], [{"id": "lock", "rect": [0, 0, 1]}],
                [{"id": "lock", "rect": [0.5, 0, 0.5, 1]}], [{"id": "lock", "rect": [0, 0, 1, "1"]}], [{"id": "lock", "rect": [0, 0, 1, True]}],
                [{"id": "lock", "rect": [0, 0, 1, float("nan")]}], [{"id": "lock", "rect": [0, 0, 1, 1], "key": "../x"}],
                [{"id": "next", "rect": [0, 0, 1, 1]}] * 9):
        assert clean_controls(bad) is None, bad


def test_a_click_on_the_window_does_the_control_under_the_point(tmp_path):
    rig = Rig(tmp_path, pins=["blitz:a"])
    ctl = rig.ctl
    assert ctl.click(*LOCK) == {"control": None, "ok": False}  # the page has reported nothing yet
    ctl.report(clean_controls(RAIL))
    assert ctl.reported()["controls"] == RAIL and ctl.reported()["collapsed"] is False and ctl.reported()["at"] is not None
    res = ctl.click(*LOCK)  # the lock button, as it was drawn: for 丙, whatever the target is by now
    assert (res["control"], res["rect"], res["ok"], res["action"], res["key"]) == ("lock", RAIL[0]["rect"], True, "lock", "blitz:c")
    assert rig.plan.get() == ["blitz:a", "lock:blitz:c"]
    res = ctl.click(*NEXT)
    assert (res["control"], res["ok"], res["key"]) == ("next", True, "blitz:a") and rig.lock() == "blitz:a"  # 丙's first alternative
    assert ctl.click(*ADVICE) == {"control": None, "ok": False} and rig.lock() == "blitz:a"  # on the advice: nothing


def test_hide_and_show_are_one_control_that_flips_the_window_and_the_state_stream_says_so(tmp_path):
    rig = Rig(tmp_path)
    ctl = rig.ctl
    assert ctl.ui() == (0, {"collapsed": False})
    ctl.report(clean_controls(RAIL))
    res = ctl.click(*HIDE)
    assert res == {"control": "hide", "rect": RAIL[2]["rect"], "ok": True, "action": "hide", "key": None, "name": None, "error": None,
                   "collapsed": True, "tab": RAIL[2]["rect"]}  # the window is told where its tab is
    assert ctl.ui() == (1, {"collapsed": True}) and ctl.reported()["collapsed"] is True and rig.applied == []  # the plan is not touched
    # the page has not drawn 展开 yet (its report still says "hide"): the same control shows the window again
    res = ctl.click(*HIDE)
    assert (res["control"], res["collapsed"], ctl.ui()) == ("show", False, (2, {"collapsed": False}))
    ctl.click(*HIDE)
    ctl.report(clean_controls(RAIL[:2] + [dict(RAIL[2], id="show")]))  # drawn as 展开 by now
    res = ctl.click(*HIDE)
    assert (res["control"], res["collapsed"], res["tab"]) == ("show", False, RAIL[2]["rect"]) and ctl.ui()[0] == 4
    # by name (a new strip window starts whole; a hotkey): doing it twice changes nothing more
    assert ctl.act("show")["collapsed"] is False and ctl.ui()[0] == 4
    assert ctl.act("hide")["collapsed"] is True and ctl.act("hide")["collapsed"] is True and ctl.ui() == (5, {"collapsed": True})
    fresh = Rig(tmp_path / "b").ctl  # before the page said where the control is, there is no tab to collapse to
    assert fresh.act("hide")["tab"] is None


# ------------------------------------------------------------------ the routes


def _app(tmp_path, pins=()):
    hub, plan, changes = Hub(), PlanStore(tmp_path / "plan.json", "19"), []
    plan.set(list(pins))

    def rebuilt():
        changes.append(plan.get())
        hub.publish(panel_state(plan.get()))

    rebuilt()
    changes.clear()
    app = server.create_app(hub=hub, plan=plan, get_sheets_payload=lambda: {}, valid_comp_ids=lambda: set(COMPS),
                            on_plan_change=rebuilt)
    return TestClient(app), hub, plan, changes


def test_the_strips_actions_change_the_plan_the_way_post_plan_does(tmp_path):
    client, hub, plan, changes = _app(tmp_path, pins=["blitz:c"])
    res = client.post("/api/strip/act", json={"action": "next"}, headers=ORIGIN)
    assert res.status_code == 200 and res.json()["ok"] and res.json()["key"] == "blitz:a"
    assert plan.get() == ["blitz:c", "lock:blitz:a"] and changes == [["blitz:c", "lock:blitz:a"]]  # the state was built again
    assert hub.snapshot()[1]["target"]["key"] == "blitz:a" and hub.snapshot()[1]["target"]["lock"] == "game"
    same = client.post("/api/plan", json={"comps": ["blitz:c", "lock:blitz:a"]}, headers=ORIGIN)
    assert same.json() == {"comps": plan.get()} and len(changes) == 2
    assert client.post("/api/strip/act", json={"action": "unlock"}, headers=ORIGIN).json()["ok"] and plan.get() == ["blitz:c"]
    res = client.post("/api/strip/act", json={"action": "lock", "key": "blitz:b"}, headers=ORIGIN)
    assert res.json() == {"ok": True, "action": "lock", "key": "blitz:b", "name": "乙阵", "error": None}
    assert plan.get() == ["blitz:c", "lock:blitz:b"]
    # a comp the data does not have is refused by the same id check as POST /api/plan; the lock in force stays
    res = client.post("/api/strip/act", json={"action": "lock", "key": "blitz:zzz"}, headers=ORIGIN)
    assert res.status_code == 200 and res.json()["ok"] is False and plan.get() == ["blitz:c", "lock:blitz:b"]


def test_the_act_route_refuses_other_origins_and_malformed_requests(tmp_path):
    client, _, plan, changes = _app(tmp_path)
    assert client.post("/api/strip/act", json={"action": "lock"}, headers={"origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/strip/act", content=b"{", headers=ORIGIN).status_code == 400
    assert client.post("/api/strip/act", json=["lock"], headers=ORIGIN).status_code == 400
    assert client.post("/api/strip/act", json={"action": "buy"}, headers=ORIGIN).status_code == 400
    assert client.post("/api/strip/act", json={"action": "lock", "key": "../x"}, headers=ORIGIN).status_code == 400
    assert plan.get() == [] and changes == []
    assert client.post("/api/strip/act", json={"action": "lock"}).json()["ok"]  # no Origin header: our own window's request


def test_the_page_reports_its_controls_and_the_windows_click_is_done_by_the_server(tmp_path):
    client, hub, plan, changes = _app(tmp_path)
    assert client.get("/api/strip/controls").json() == {"collapsed": False, "controls": [], "at": None}
    assert client.post("/api/strip/click", json={"x": LOCK[0], "y": LOCK[1]}).json() == {"control": None, "ok": False}
    res = client.post("/api/strip/controls", json={"controls": RAIL}, headers=ORIGIN)
    assert res.status_code == 200 and res.json() == {"ok": True, "controls": 3}
    seen = client.get("/api/strip/controls")
    assert seen.json()["controls"] == RAIL and seen.headers["cache-control"] == "no-store"
    res = client.post("/api/strip/click", json={"x": NEXT[0], "y": NEXT[1]}).json()  # as the strip window sends it: no Origin
    assert (res["control"], res["ok"], res["action"], res["key"]) == ("next", True, "next", "blitz:b")
    assert plan.get() == ["lock:blitz:b"] and hub.snapshot()[1]["target"]["key"] == "blitz:b" and len(changes) == 1
    assert client.post("/api/strip/click", json={"x": ADVICE[0], "y": ADVICE[1]}).json() == {"control": None, "ok": False}
    # refused: another origin, a point outside the window, a report that is not one
    assert client.post("/api/strip/click", json={"x": 0.03, "y": 0.2}, headers={"origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/strip/controls", json={"controls": []}, headers={"origin": "http://evil.example"}).status_code == 403
    assert client.get("/api/strip/controls", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    for bad in ({"x": 1.2, "y": 0.5}, {"x": "0.1", "y": 0.5}, {"x": 0.1}, {"x": True, "y": 0.5}):
        assert client.post("/api/strip/click", json=bad).status_code == 400, bad
    for bad in ({"controls": [{"id": "buy", "rect": [0, 0, 1, 1]}]}, {"controls": "x"}, {}):
        assert client.post("/api/strip/controls", json=bad, headers=ORIGIN).status_code == 400, bad
    assert client.get("/api/strip/controls").json()["controls"] == RAIL and plan.get() == ["lock:blitz:b"]


def test_a_collapsed_strip_is_in_the_state_and_the_stream_moves_when_it_flips(tmp_path):
    """收起 is the window's state, not the game's: the state carries strip_ui only while collapsed (the page
    relabels its control), and the version the stream watches moves with it, though the hub published nothing."""
    client, hub, plan, changes = _app(tmp_path)
    client.post("/api/strip/controls", json={"controls": RAIL}, headers=ORIGIN)
    first = client.get("/api/state").json()
    assert "strip_ui" not in first["state"] and first["version"] == hub.version
    res = client.post("/api/strip/click", json={"x": HIDE[0], "y": HIDE[1]}).json()
    assert (res["control"], res["collapsed"], res["tab"]) == ("hide", True, RAIL[2]["rect"]) and changes == []
    hidden = client.get("/api/state").json()
    assert hidden["state"]["strip_ui"] == {"collapsed": True} and hidden["version"] == first["version"] + 1
    assert hidden["state"]["target"] == first["state"]["target"] and "strip_ui" not in hub.snapshot()[1]
    res = client.post("/api/strip/act", json={"action": "show"}, headers=ORIGIN).json()  # a new strip window starts whole
    assert (res["ok"], res["collapsed"]) == (True, False)
    shown = client.get("/api/state").json()
    assert "strip_ui" not in shown["state"] and shown["version"] == first["version"] + 2

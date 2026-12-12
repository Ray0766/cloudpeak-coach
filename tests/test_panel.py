"""Wiring of the panel blocks (cloudpeak.panel) and the live monitor around them: every block is
published, one target comp, a raising block does not break the others, the screen readers'
cadences, the augment pick signals."""

import copy
import json
import time

import numpy as np
import pytest

import cloudpeak.live as live_mod
from cloudpeak.clientlog import ClientLog
from cloudpeak.config import DEFAULTS
from cloudpeak.detect import OfferTracker
from cloudpeak.hub import Hub
from cloudpeak.live import LiveMonitor, Timeline
from cloudpeak.match import MatchState
from cloudpeak.models import Augment, AugmentMatch, Comp, CompUnit, Offer, Sheets
from cloudpeak.panel import BLOCKS, Panel, PanelInput, econ_lobby, pick_target
from cloudpeak.perceive import HudState
from cloudpeak.plan import PlanStore

from test_games_live import FakeGames, FakeGrabber, FakeOcr
from test_items import BF, CLOAK, GLOVES, IE, BT, bundle, match, setdata
from test_items import blitz as items_blitz

STATE_KEYS = ("match", "target", "recommend", "comps", "pool", "items", "econ", "augments", "scout", "perception",
              "sheets_sync", "blitz", "offer", "last_offer", "advice", "capture", "set")


def blitz():
    b = items_blitz()
    b["comps"][0]["strategy"] = {"type": "roll_5", "level_stage": {"4": "2-1", "5": "2-5", "6": "4-1"}, "level_rolling_gold": {"5": 38}}
    return b


def full_setdata():
    sd = setdata()
    sd.augments = [Augment(id=f"DA_Aug{i}", names={"zh_cn": f"海克斯{i}"}, tier="silver", rounds=["3-2"]) for i in range(5)]
    return sd


def sheets():
    return Sheets(set_key="19", comps=[Comp(id="academy_a", name="甲阵容", units=[CompUnit(id="A"), CompUnit(id="B"), CompUnit(id="C")])])


def hud():
    return HudState(stage="3-2", gold=30, level=5, xp=[6, 20], hp=70, shop=["A", "B", None, "C", None], streak=-2,
                    others_hp=[50])


def vision_readings():
    return {
        "marks": {"value": [{"y": 0.4, "score": 0.97, "hp": 50, "name": "p1"}], "confidence": 0.97, "source": "screen", "stage": "3-2"},
        "bench": {"value": [{"slot": 1, "empty": False, "id": GLOVES, "name": "拳套", "score": 0.8, "alternatives": []},
                            {"slot": 2, "empty": False, "id": CLOAK, "name": "斗篷", "score": 0.8, "alternatives": []},
                            {"slot": 3, "empty": True, "id": None, "name": None, "score": None, "alternatives": []}],
                  "confidence": 0.8, "source": "screen", "stage": "3-2"},
        "augments": {"value": [{"id": "DA_Aug1", "ids": ["DA_Aug1"], "name": "海克斯1", "score": 0.7, "margin": 0.2, "candidates": []}],
                     "confidence": 1.0, "source": "screen", "stage": "3-2"},
        "armory": {"value": [{"text": "无尽之刃", "ids": [IE], "score": 1.0, "x": 0.3}, {"text": "饮血剑", "ids": [BT], "score": 1.0, "x": 0.6}],
                   "confidence": 1.0, "source": "screen", "stage": "3-2"},
    }


def offer(*ids):
    return Offer(options=[AugmentMatch(augment_id=i, score=100.0, ocr_text=i, box=(n * 900.0, 800.0, n * 900.0 + 400, 860.0)) for n, i in enumerate(ids)])


def tracker_with_offer():
    t = OfferTracker(confirm_frames=1)
    t.update(offer("DA_Aug0", "DA_Aug1", "DA_Aug2"), 10.0)
    return t


def panel_input(**kw):
    base = dict(setdata=full_setdata(), sheets=sheets(), bundle=bundle(), blitz=blitz(), match=match(), hud=hud(),
                offer=tracker_with_offer().snapshot(), vision=vision_readings(), screens={"carousel": True, "armory": True})
    base.update(kw)
    return PanelInput(**base)


# ------------------------------------------------------------------ the builder


def test_every_block_is_built_from_fixture_inputs():
    out = Panel().build(panel_input())
    assert set(BLOCKS) <= set(out) and set(out["_ms"]) == set(BLOCKS)
    for name in BLOCKS:
        assert isinstance(out[name], dict) and "error" not in out[name], name
    t = out["target"]
    assert t["source"] == "ranked" and not t["pinned"] and t["found"] and t["units"]
    # every module follows the same comp
    assert out["pool"]["target"]["key"] == t["key"] and out["econ"]["target"]["key"] == t["key"]
    assert out["items"]["target"]["blitz_id"] == t["blitz_id"] == "c_x"
    assert out["augments"]["target"]["linked"]["blitz"] == "c_x"
    assert [u["id"] for u in out["pool"]["units"]] == t["units"]
    # the hooks: bench components, the carousel on screen, the armory options read
    assert out["items"]["bench"]["components"] == [GLOVES, CLOAK] and out["items"]["combine"] is not None
    assert out["items"]["carousel"]["active"] is True
    assert [o["id"] for o in out["items"]["armory"]["options"]] and out["items"]["armory"]["offered"] == [IE, BT]
    # scout: each board classified, the marked player linked by name
    p1 = next(p for p in out["scout"]["players"] if p["slot"] == 1)
    assert p1["next_candidate"] is True and out["scout"]["next_opponents"]["candidates"][0]["by"] == "name"
    assert "comp" in p1
    assert out["perception"]["bench"]["stage"] == "3-2"
    assert out["econ"]["plan"] is not None and out["econ"]["plan"]["source"] == "blitz"


def test_a_raising_block_is_an_error_block_and_the_others_still_build(monkeypatch):
    import cloudpeak.pool as pool

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(pool, "pool_state", boom)
    seen = []
    out = Panel().build(panel_input(), on_error=lambda name, exc: seen.append((name, repr(exc))))
    assert out["pool"] == {"available": False, "error": "RuntimeError: boom"}
    assert seen == [("pool", "RuntimeError('boom')")]
    assert all("error" not in out[n] for n in BLOCKS if n != "pool")


def test_the_pinned_comp_is_the_target_in_any_id_space():
    sd, sh, b, bz = full_setdata(), sheets(), bundle(), blitz()
    cands, _ = Panel().candidates(sd, b, bz)
    # a candidate key (the panel's "set as target") or a key whose candidate is gone: the id inside it
    for pid, tid in (("academy_a", "academy_a"), ("c_x", "c_x"), ("m1", "m1"), ("blitz:c_x", "c_x"), ("metatft:m1", "m1")):
        t = pick_target(PanelInput(setdata=sd, sheets=sh, bundle=b, blitz=bz, plan=[pid]), None, None, cands)
        assert t["pinned"] and t["source"] == "plan" and t["id"] == tid and t["blitz_id"] == "c_x", pid
        assert t["key"] == "blitz:c_x", pid
    t = pick_target(PanelInput(setdata=sd, sheets=sh, bundle=b, blitz=bz, plan=["academy_a"]), None, None, cands)
    assert t["name"] == "甲阵容" and t["academy_id"] == "academy_a"
    comps_block = {"ranked": [{"key": "blitz:c_x"}]}
    t = pick_target(PanelInput(setdata=sd, sheets=sh, bundle=b, blitz=bz, plan=["gone"]), comps_block, None, cands)
    assert t["source"] == "ranked" and "gone" in t["note"]


def test_a_comp_pinned_by_its_candidate_key_is_the_augments_target_too():
    for pid in ("blitz:c_x", "metatft:m1", "c_x"):
        out = Panel().build(panel_input(plan=[pid]))
        a = out["augments"]["target"]
        assert out["target"]["key"] == "blitz:c_x" and a["found"] and a["linked"]["blitz"] == "c_x", pid
        assert out["pool"]["target"]["key"] == out["econ"]["target"]["key"] == "blitz:c_x", pid


def test_econ_lobby_gets_board_strengths_from_the_scout():
    m = match()
    scout = {"players": [{"slot": 0, "me": True, "alive": True, "health": 70, "strength": 20.0},
                         {"slot": 1, "me": False, "alive": True, "health": 50, "strength": 30.0}]}
    lobby, src = econ_lobby(None, m, scout)
    assert src == "eog+scout" and {e["health"]: e["strength"] for e in lobby} == {70: 20.0, 50: 30.0}
    lobby, src = econ_lobby(HudState(stage="3-2", hp=69, others_hp=[50, 41]), m, scout)
    assert src == "hud+scout" and [e["strength"] for e in lobby] == [30.0, None, 20.0]  # 41: no player has that HP


# ------------------------------------------------------------------ the live monitor


class Games(FakeGames):
    pass


def monitor(tmp_path, monkeypatch, plan=None):
    from cloudpeak.winutil import WindowInfo

    win = WindowInfo(hwnd=1, pid=2, title="TFT", cls="UnrealWindow", left=0, top=0, width=3840, height=2160, minimized=False, foreground=True)
    monkeypatch.setattr(live_mod, "find_game_window", lambda *a, **k: win)
    monkeypatch.setattr(live_mod, "visible_fraction", lambda *a, **k: 1.0)
    hub = Hub()
    store = PlanStore(tmp_path / "plan.json", "19")
    if plan:
        store.set(plan)
    mon = LiveMonitor(copy.deepcopy(DEFAULTS), hub, full_setdata(), sheets, store, ocr=FakeOcr([]),
                      timeline=Timeline(enabled=True, root=tmp_path), games=Games(out_dir=tmp_path),
                      stats_path=tmp_path / "stats.db", clientlog=ClientLog(tmp_path / "TFT.log"))
    mon.bundle, mon.blitz = bundle(), blitz()
    m = match()
    snap = {"game_id": 1, "alive": 2, "players": [dict(p, standing=p.get("standing", 1)) for p in m["players"]]}
    mon.match = MatchState(game_id=1, in_game=True, log_available=True, snapshot=snap,
                           ledger={"units": {"A": {"bought": 3, "star2": 1, "star3": 0, "copies": 3}}, "totals": {}, "screens": {},
                                   "copies_is_upper_bound": True, "encounter": None, "items_seen": {}, "items_note": ""},
                           writes=[{"write": 3, "length_s": 900, "stage": "3-2", "mtime": 1.0, "late": False}])
    mon.match._sig = ("fixed",)
    mon.last_hud, mon._hud_at = hud(), time.time()
    mon._vision = vision_readings()
    mon._ui["armory"] = mon._ui["carousel"] = time.time()
    with mon._lock:
        mon.tracker = tracker_with_offer()
    return mon, hub


def test_republish_publishes_every_key(tmp_path, monkeypatch):
    mon, hub = monitor(tmp_path, monkeypatch)
    mon.republish()
    state = hub.snapshot()[1]
    for key in STATE_KEYS:
        assert key in state, key
    for key in ("match", "target", "recommend", "comps", "pool", "items", "econ", "augments", "scout", "perception"):
        assert isinstance(state[key], dict) and "error" not in state[key], key
    json.dumps(state, ensure_ascii=False)  # the panel gets JSON
    # the scores are merged by slot onto the cards on screen
    cards = state["offer"]["options"]
    assert [c["slot"] for c in cards] == [0, 1, 2] and all("total" in c and "reroll" in c for c in cards)
    assert sum(1 for c in cards if c["pick"]) == 1 and state["offer"]["pick"]["id"] == state["augments"]["pick"]["id"]
    # the econ call follows the target comp's plan
    assert mon._econ_plan is not None and mon._econ_call(hud()).source == "blitz"
    assert state["match"]["ledger"]["items_note"] == "" and "encounter" in state["match"]["ledger"]


def test_a_raising_module_publishes_its_error_and_the_rest(tmp_path, monkeypatch):
    import cloudpeak.scout as scout

    mon, hub = monitor(tmp_path, monkeypatch)
    monkeypatch.setattr(scout, "scout_state", lambda *a, **k: 1 / 0)
    mon.republish()
    mon.republish()
    state = hub.snapshot()[1]
    assert state["scout"]["available"] is False and state["scout"]["error"].startswith("ZeroDivisionError")
    assert "error" not in state["econ"] and "error" not in state["items"]
    rows = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    assert [r["where"] for r in rows if r["type"] == "error"] == ["scout"]  # once, not every publish


def test_pinned_plan_drives_every_module(tmp_path, monkeypatch):
    mon, hub = monitor(tmp_path, monkeypatch, plan=["academy_a"])
    mon.republish()
    state = hub.snapshot()[1]
    assert state["target"]["pinned"] and state["target"]["id"] == "academy_a"
    assert state["augments"]["target"]["id"] == "academy_a" and state["items"]["target"]["blitz_id"] == "c_x"


def test_screen_readers_run_at_their_cadences(tmp_path, monkeypatch):
    import cloudpeak.vision as vision

    mon, _ = monitor(tmp_path, monkeypatch)
    mon._vision = {"marks": None, "bench": None, "augments": None, "armory": None}
    mon._ui = {"carousel": None, "armory": None}
    mon._armory_matcher = object()
    calls = []
    monkeypatch.setattr(vision, "read_opponent_marks", lambda img, lines=None: calls.append("marks") or {"value": [], "confidence": 1.0})
    monkeypatch.setattr(vision, "read_item_bench", lambda img, t=None, n=None: calls.append("bench") or {"value": None, "confidence": 0.0})
    monkeypatch.setattr(vision, "read_augments", lambda img, t, c=None, n=None: calls.append("augments") or {"value": None, "confidence": 0.0})
    monkeypatch.setattr(vision, "read_armory", lambda img, ocr, m, lines=None: calls.append("armory") or {"value": None, "confidence": 1.0})
    img = np.zeros((1080, 1920, 3), dtype=np.uint8)
    t0 = 1000.0
    for k in range(4):  # one tick per second
        mon.read_vision(img, hud(), t0 + k)
    # (the picked-augment box at 3-2 with nothing read of it in this game yet: every 2 s, not every 30)
    assert calls.count("marks") == 4 and calls.count("bench") == 2 and calls.count("augments") == 2 and "armory" not in calls
    mon._vision["augments"] = {"value": [{"id": "DA_Aug4", "ids": ["DA_Aug4"]}], "confidence": 1.0}  # read once: the slow cadence
    calls.clear()
    for k in range(4, 30):
        mon.read_vision(img, hud(), t0 + k)
    assert calls.count("augments") == 0 and calls.count("marks") == 26
    mon.read_vision(img, hud(), t0 + 33)
    assert calls.count("augments") == 1
    mon._vision["augments"] = None
    assert mon._vision["marks"]["value"] == [] and mon._vision["bench"] is None  # "not on screen" keeps the last reading
    mon._ui["armory"] = time.time()
    calls.clear()
    mon.read_vision(img, hud(), time.time())
    mon.read_vision(img, hud(), time.time() + 0.5)
    assert calls.count("armory") == 1  # within the window, every armory_every_s
    mon.read_vision(img, HudState(), time.time() + 3)  # the HUD hidden: no marks / bench, the armory still
    assert calls.count("marks") == 2 and calls.count("armory") == 2


def test_the_new_icon_after_an_offer_is_recorded_as_the_pick(tmp_path, monkeypatch):
    mon, hub = monitor(tmp_path, monkeypatch)
    mon._vision["augments"] = {"value": [{"id": "DA_Aug4", "ids": ["DA_Aug4"], "candidates": []}], "confidence": 1.0}
    close = {"type": "offer_close", "seq": 1, "offer_id": 55, "rerolled": [], "resumed": False,
             "slots": [{"slot": i, "id": f"DA_Aug{i}", "shown": [f"DA_Aug{i}"], "rerolls": 0} for i in range(3)]}
    mon._record_offer(dict(close, type="offer_open"), 1.0)
    mon._record_offer(close, 2.0)
    assert mon._aug_watch["count_before"] == 1 and mon._aug_watch["stage"] == "3-2"
    mon._screen_pick([{"id": "DA_Aug4", "ids": ["DA_Aug4"]}, {"id": None, "ids": ["DA_Aug2", "DA_Aug9"]}], mon._aug_watch, hud())
    pick = mon.augment_picks.picks(1)[0]
    assert pick["augment_id"] == "DA_Aug2" and pick["source"] == "screen" and pick["offer_id"] == 55 and pick["slot"] == 2
    assert mon._aug_watch is None
    # a panel click overrides the screen for that selection; the game end hands it to the stats store
    mon.augment_pick("DA_Aug1", offer_id=55)
    assert mon.augment_picks.picks(1)[0]["source"] == "panel" and hub.snapshot()[1]["perception"]["augment_picks"][0]["id"] == "DA_Aug1"
    mon.games.local_puuid = "made-up-puuid"
    mon._finish_picks(1)
    from cloudpeak.stats import StatsDB

    db = StatsDB(tmp_path / "stats.db")
    assert db.conn.execute("SELECT augment_id, stage FROM augment_picks").fetchall() == [("DA_Aug1", "3-2")]
    db.close()


def test_a_pick_click_between_games_is_refused(tmp_path, monkeypatch):
    mon, _ = monitor(tmp_path, monkeypatch)
    mon.match = MatchState()
    with pytest.raises(ValueError):
        mon.augment_pick("DA_Aug1")


def test_a_tick_runs_the_readers_without_breaking_on_a_real_shaped_frame(tmp_path, monkeypatch):
    mon, hub = monitor(tmp_path, monkeypatch)

    from cloudpeak import vision
    from cloudpeak.perceive import HudReader
    from cloudpeak.selfcheck import write_image
    from test_vision import swords_icon

    monkeypatch.setattr(HudReader, "read", lambda self, image: hud())
    # cv2.imwrite silently fails on Windows when the temp path contains Chinese characters.
    write_image(tmp_path / "icons" / "hud" / "swords.png", swords_icon())
    monkeypatch.setattr(vision, "ICON_DIR", tmp_path / "icons")
    with mon._lock:
        mon.tracker = OfferTracker()
    mon._vision = {"marks": None, "bench": None, "augments": None, "armory": None}
    mon._tick(FakeGrabber())
    mon.republish()
    state = hub.snapshot()[1]
    assert mon._vision["marks"] is not None  # read on the HUD frame (no marks on a grey frame: [])
    assert "error" not in state["perception"] if state["perception"] else True
    rows = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    assert not [r for r in rows if r["type"] == "error"]


def test_a_raising_helper_outside_the_blocks_does_not_stop_the_publish_or_the_loop(tmp_path, monkeypatch):
    import cloudpeak.econ as econ
    import cloudpeak.recommend as recommend

    def boom(*a, **k):
        raise RuntimeError("boom")

    mon, hub = monitor(tmp_path, monkeypatch)
    monkeypatch.setattr(econ, "plan_for", boom)  # the econ block and the loop's levelling plan
    mon.republish()
    state = hub.snapshot()[1]
    assert state["econ"]["available"] is False and mon._econ_plan is None
    assert "error" not in state["pool"] and "error" not in state["items"] and state["offer"]["options"]
    monkeypatch.setattr(recommend, "augment_badges", boom)  # the offer cards' tier badges
    monkeypatch.setattr(MatchState, "holdings", boom)  # the held units (the blocks fall back to the match)
    mon.republish()
    state = hub.snapshot()[1]
    assert state["offer"]["options"] and "error" not in state["pool"]
    from cloudpeak.perceive import HudReader

    monkeypatch.setattr(HudReader, "read", lambda self, image: hud())
    monkeypatch.setattr(mon, "republish", lambda: 1 / 0)
    mon._step(FakeGrabber())  # a publish that raises is logged; the capture loop goes on
    assert mon._status["tick_at"] % 5 == 0 and abs(time.time() - mon._status["tick_at"]) < 10  # the loop's heartbeat for the page
    rows = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    wheres = {r["where"] for r in rows if r["type"] == "error"}
    assert {"econ", "econ_plan", "offer_cards", "holdings", "publish"} <= wheres


def test_picks_reach_the_stats_store_only_for_a_game_with_a_final_placement(tmp_path, monkeypatch):
    from cloudpeak.stats import StatsDB

    mon, _ = monitor(tmp_path, monkeypatch)
    mon.games.local_puuid = "made-up-puuid"
    mon.augment_pick("DA_Aug1")

    def rows():
        db = StatsDB(tmp_path / "stats.db")
        try:
            return db.conn.execute("SELECT augment_id FROM augment_picks").fetchall()
        finally:
            db.close()

    for summary in ({"game_id": 1, "placement": None, "placement_range": None, "source": "client-log", "end_reason": "end_of_game"},
                    {"game_id": 1, "placement": None, "placement_range": [5, 8], "source": "eog", "end_reason": "eog_final"}):
        mon.games.summary = summary
        mon.poll_games()
        assert rows() == [], summary  # no final placement: the picks wait (the stats join needs one)
    mon.games.summary = {"game_id": 1, "placement": 4, "placement_range": None, "source": "eog", "end_reason": "end_of_game"}
    mon.poll_games()
    assert rows() == [("DA_Aug1",)]


def test_a_raising_econ_call_leaves_the_rest_of_the_tick_running(tmp_path, monkeypatch):
    import cloudpeak.vision as vision
    from cloudpeak.perceive import HudReader

    mon, hub = monitor(tmp_path, monkeypatch)
    monkeypatch.setattr(HudReader, "read", lambda self, image: hud())
    monkeypatch.setattr(live_mod, "econ_call", lambda *a, **k: 1 / 0)
    calls = []
    monkeypatch.setattr(vision, "read_opponent_marks", lambda img, lines=None: calls.append("marks") or {"value": [], "confidence": 1.0})
    with mon._lock:
        mon.tracker = OfferTracker()
    for _ in range(2):  # the second frame of a round opens its decision point
        mon._tick(FakeGrabber())
    assert calls.count("marks") == 2 and mon._status["message"] == live_mod.MSG_OK
    assert mon._advice is not None and mon._advice["call"] is None and mon._advice["stage"] == "3-2"
    rows = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    decisions = [r for r in rows if r["type"] == "decision"]
    assert len(decisions) == 1 and decisions[0]["call"] is None and decisions[0]["hud"]["gold"] == 30
    assert [r["where"] for r in rows if r["type"] == "error"] == ["econ_call"]  # once, not every tick
    mon.republish()
    assert hub.snapshot()[1]["advice"]["call"] is None


def test_a_pinned_comp_outside_the_top_three_drives_the_comps_block_too():
    from test_items import match as items_match

    b = bundle()
    b["comps"] += [{"id": mid, "units": units, "games": 3000, "avg_place": 4.2}
                   for mid, units in (("m3", ["A", "B"]), ("m4", ["B", "C"]), ("m5", ["A", "C"]), ("m2", ["X"]))]
    me = [{"id": "A", "star": 2, "items": []}, {"id": "B", "star": 2, "items": []}, {"id": "C", "star": 1, "items": []},
          {"id": "X", "star": 1, "items": []}]
    m = items_match(me)
    free = Panel().build(panel_input(bundle=b, match=m))["comps"]
    ranked = [r["key"] for r in free["ranked"]]
    assert "metatft:m2" not in ranked  # outside the top 3
    assert [t["key"] for t in free["transitions"]] == ranked  # unpinned: as before, ranked order
    tagged = {f["id"] for f in free["fielding"]["field"] if "目标阵容" in f["reason"]}
    assert "X" not in tagged and tagged
    out = Panel().build(panel_input(bundle=b, match=m, plan=["metatft:m2"]))
    assert out["target"]["key"] == "metatft:m2" and out["pool"]["target"]["key"] == "metatft:m2"
    c = out["comps"]
    assert [r["key"] for r in c["ranked"]] == ranked  # the ranking itself is not moved by the pin
    assert {f["id"] for f in c["fielding"]["field"] if "目标阵容" in f["reason"]} == {"X"}
    assert c["transitions"][0]["key"] == "metatft:m2" and [t["key"] for t in c["transitions"][1:]] == ranked
    # a pinned Blitz comp (with star conditions) leads the stars too
    pinned_x = Panel().build(panel_input(bundle=b, match=m, plan=["blitz:c_x"]))["comps"]
    assert pinned_x["transitions"][0]["key"] == "blitz:c_x"


def _unwritable_timeline(mon):
    """Make every open(..., 'a') of the timeline raise a real OSError (the path is a directory)."""
    p = mon.timeline.path
    if p.exists():
        p.unlink()
    p.mkdir(parents=True, exist_ok=True)


def test_an_unwritable_timeline_never_stops_the_loop_and_shows_on_the_panel(tmp_path, monkeypatch):
    from cloudpeak.perceive import HudReader

    mon, hub = monitor(tmp_path, monkeypatch)
    monkeypatch.setattr(HudReader, "read", lambda self, image: hud())
    _unwritable_timeline(mon)
    monkeypatch.setattr(mon, "_tick", lambda grabber: (_ for _ in ()).throw(RuntimeError("tick broke")))
    mon._step(FakeGrabber())  # the tick's error and its status / error records all fail to write
    assert mon.timeline.dropped >= 2 and mon.timeline.failing
    _, state = hub.snapshot()
    assert state["capture"]["timeline_dropped"] >= 2 and "时间线写入失败" in state["capture"]["message"]
    assert "内部错误" in state["capture"]["message"]
    # the disk is back: the next write lands, the panel line goes
    mon.timeline.path.rmdir()
    mon.timeline.write("status", message="ok")
    assert not mon.timeline.failing and mon.timeline.path.read_text(encoding="utf-8").count("\n") == 1
    mon.republish()
    _, state = hub.snapshot()
    assert "时间线写入失败" not in state["capture"]["message"]


def test_run_starts_and_publishes_with_an_unwritable_timeline(tmp_path, monkeypatch):
    mon, hub = monitor(tmp_path, monkeypatch)
    for name in ("load_stats_bundle", "check_sheets", "load_blitz_bundle", "backfill_games", "load_icons"):
        monkeypatch.setattr(mon, name, lambda: None)
    monkeypatch.setattr(live_mod, "ScreenGrabber", lambda: type("G", (FakeGrabber,), {"close": lambda self: None})())
    _unwritable_timeline(mon)
    steps = []
    monkeypatch.setattr(mon, "_step", lambda grabber: (steps.append(1), mon._stop.set(), (_ for _ in ()).throw(OSError(28, "No space"))))
    mon.run()  # session_start, the step's escaping error and session_end all fail to write; run still returns
    assert steps == [1] and hub.version > 0 and mon.timeline.dropped >= 2


def test_econ_lobby_does_not_give_one_board_to_two_hud_entries_with_the_same_hp():
    m = match()
    scout = {"players": [{"slot": 0, "me": True, "alive": True, "health": 70, "strength": 20.0},
                         {"slot": 1, "me": False, "alive": True, "health": 50, "strength": 30.0}]}
    lobby, src = econ_lobby(HudState(stage="3-2", hp=69, others_hp=[50, 50, 41]), m, scout)
    assert [e["strength"] for e in lobby] == [None, None, None, 20.0]  # which of the two 50s is slot 1 is unknown


def test_the_hand_takes_the_write_before_so_a_carry_moved_to_the_bench_keeps_its_items():
    """The end-of-game write has no bench: the previous write (same game) still shows the carry and its items."""
    from cloudpeak.panel import hand_of
    from test_items_match import setdata as items_setdata, u

    sd = items_setdata()

    def write(n, board, game=7):
        return {"game_id": game, "last_write": {"write": n, "stage": "3-2"}, "me": {"health": 50, "board": board}, "players": []}

    prev, now = write(5, [u("Ad", items=["IE"]), u("Tk")]), write(6, [u("Tk")])
    hand = hand_of(PanelInput(setdata=sd, match=now, scout_prev=prev))
    assert [(h["id"], h["where"], h["on"]) for h in hand["completed"]] == [("IE", "last_seen", "Ad")]
    assert hand_of(PanelInput(setdata=sd, match=now, scout_prev=write(5, prev["me"]["board"], game=8)))["completed"] == []
    assert hand_of(PanelInput(setdata=sd, match=now))["completed"] == []

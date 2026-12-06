"""What the live loop says about its own readings: which one a game never gave, from which round."""

from __future__ import annotations

import json

import numpy as np

import cloudpeak.econ as econ
from cloudpeak.capture import Frame
from cloudpeak.matcher import AugmentMatcher
from cloudpeak.match import MatchState
from cloudpeak.models import Champion, OcrLine
from cloudpeak.perceive import BOTTOM_ROI, RIGHT_ROI, TOP_ROI, HudReader, HudState
from cloudpeak.readings import ReadingHealth, game_observation, hud_observations, marks_observation
from cloudpeak.winutil import WindowInfo

from test_games_live import FakeGrabber, make_monitor
from test_panel_js import needs_node, offer_tracker
from test_panel_js import run as js_run
from test_panel_js import state as js_state

GAME =WindowInfo(hwnd=5, pid=6, title="TFT", cls="UnrealWindow", left=0, top=0, width=1920, height=1080,
                  minimized=False, foreground=True)


def hub_state(mon):
    return mon.hub.snapshot()[1]


def _events(mon, kind=None):
    rows = [json.loads(line) for line in mon.timeline.path.read_text(encoding="utf-8").splitlines()] if mon.timeline.path.exists() else []
    return [e for e in rows if kind is None or e["type"] == kind]


def _frame():
    return Frame(image=np.zeros((1080, 1920, 3), np.uint8), ts=1.0, window=GAME)


def test_the_stage_alone_is_no_partial_hud(tmp_path, monkeypatch):
    # the opening carousel, the 1-2 round and every later carousel show the top bar and no bottom bar: the one
    # "hud_partial" of a game (the record a changed HUD is found by) went to the first of them
    mon, _ = make_monitor(tmp_path, monkeypatch)
    for stage in ("1-1", "1-2", "2-4"):
        for _ in range(8):
            mon._decision_point(HudState(stage=stage), _frame())
    assert _events(mon, "hud_partial") == [] and _events(mon, "decision") == []
    # the round whose bar is up without the level still gets it
    miss = HudState(stage="3-2", gold=30, shop=["C_Zoe", None, None, None, None])
    for _ in range(5):
        mon._decision_point(miss, _frame())
    partial = _events(mon, "hud_partial")
    assert len(partial) == 1 and partial[0]["stage"] == "3-2" and partial[0]["missing"] == ["level"]


def test_a_reading_never_read_is_named_after_five_expected_looks_and_comes_back():
    h = ReadingHealth(5)
    assert [h.observe("level", True, False, "1-3") for _ in range(4)] == [None] * 4 and h.summary() is None
    assert h.observe("level", True, False, "1-4") == "missing"
    assert h.observe("level", True, False, "2-1") is None  # said once
    assert h.summary() == {"missing": [{"key": "level", "since": "1-3"}], "derived": []} and h.missing() == ["level"]
    assert h.observe("level", True, True, "2-2") == "back" and h.summary() is None
    # read once in this game: a later run of misses (a tooltip, another board) is not named
    assert [h.observe("level", True, False, "3-1") for _ in range(20)] == [None] * 20 and h.summary() is None
    # a look where it is not expected and not read counts for nothing
    assert [h.observe("gold", False, False, "2-4") for _ in range(20)] == [None] * 20
    assert "gold" not in h.tallies()
    assert h.tallies()["level"] == {"seen": 1, "expected": 27}


def test_the_marks_and_the_picked_augments_are_named_when_they_stay_away_in_two_rounds():
    # the team planner dims the player list and the board for as long as it is open: one round of misses is
    # not enough for the two readings it hides
    for key in ("marks", "augments"):
        h = ReadingHealth(5)
        for stage in ("2-1", "2-1"):
            h.stage(stage)
        assert [h.observe(key, True, False, "2-1") for _ in range(30)] == [None] * 30 and h.summary() is None
        for stage in ("2-2", "2-2"):  # the next round, read twice: one misread stage is no new round
            h.stage(stage)
        assert [h.observe(key, True, False, "2-2") for _ in range(5)] == [None] * 4 + ["missing"]
        assert h.summary() == {"missing": [{"key": key, "since": "2-1"}], "derived": []}
        assert h.observe(key, True, True, "2-2") == "back"
    # read in between: the count starts again; a stage read once does not make a round
    h = ReadingHealth(5)
    h.stage("2-1"), h.stage("2-1")
    assert [h.observe("marks", True, False, "2-1") for _ in range(5)] == [None] * 5
    h.stage("2-7")  # one look's misread
    assert [h.observe("marks", True, False, "2-1") for _ in range(5)] == [None] * 5 and h.round == 1
    h.stage("2-1"), h.stage("2-2"), h.stage("2-2")
    assert h.round == 2 and [h.observe("marks", True, False, "2-2") for _ in range(4)] == [None] * 4
    h2 = ReadingHealth(5)
    h2.stage("2-1"), h2.stage("2-1")
    [h2.observe("marks", True, False, "2-1") for _ in range(5)]
    assert h2.observe("marks", True, True, "2-1") is None  # the planner closed
    h2.stage("2-2"), h2.stage("2-2")
    assert [h2.observe("marks", True, False, "2-2") for _ in range(20)] == [None] * 20  # read once in this game: not this rule's
    # every other reading: five looks, whatever the round
    h3 = ReadingHealth(5)
    h3.stage("1-3"), h3.stage("1-3")
    [h3.observe("gold", True, False, "1-3") for _ in range(3)]
    h3.stage("1-4"), h3.stage("1-4")
    assert [h3.observe("gold", True, False, "1-4") for _ in range(2)] == [None, "missing"]
    assert h3.reset() and h3.round == 0


def test_a_reading_the_game_gave_is_named_when_it_stays_away_in_three_rounds():
    h = ReadingHealth(5)
    h.stage("2-1"), h.stage("2-1")
    assert h.observe("level", True, True, "2-1") is None
    # a panel over the badge from one round into the next (a quest panel was held open like that in a real game)
    assert [h.observe("level", True, False, "2-1") for _ in range(40)] == [None] * 40 and not h.away("gold") and h.away("level")
    h.stage("2-2"), h.stage("2-2")
    assert [h.observe("level", True, False, "2-2") for _ in range(60)] == [None] * 60 and h.summary() is None
    # ... and still away five looks into a third: it has been away for one whole round
    h.stage("2-3"), h.stage("2-3")
    assert [h.observe("level", True, False, "2-3") for _ in range(5)] == [None] * 4 + ["missing"]
    assert h.summary() == {"missing": [{"key": "level", "since": "2-1"}], "derived": []}
    assert h.tallies()["level"] == {"seen": 1, "expected": 106, "missing": True, "since": "2-1"}
    assert h.observe("level", True, True, "2-3") == "back" and h.summary() is None and not h.away("level")
    # one read in between and the count starts again
    h.stage("2-5"), h.stage("2-5")
    [h.observe("level", True, False, "2-5") for _ in range(9)]
    h.stage("2-6"), h.stage("2-6")
    [h.observe("level", True, False, "2-6") for _ in range(9)]
    h.observe("level", True, True, "2-6")
    h.stage("2-7"), h.stage("2-7")
    assert [h.observe("level", True, False, "2-7") for _ in range(30)] == [None] * 30
    # the marks and the picked augments, once the game has shown them: the same three rounds
    h.observe("marks", True, True, "2-7")
    [h.observe("marks", True, False, "2-7") for _ in range(5)]
    h.stage("3-1"), h.stage("3-1")
    assert [h.observe("marks", True, False, "3-1") for _ in range(5)] == [None] * 5
    h.stage("3-2"), h.stage("3-2")
    assert [h.observe("marks", True, False, "3-2") for _ in range(5)] == [None] * 4 + ["missing"]


def test_a_reading_got_another_way_is_derived_not_missing_and_the_armory_is_only_counted():
    h = ReadingHealth(5)
    for _ in range(5):
        assert h.observe("level", True, True, "3-2", via="odds") is None
    assert h.summary() == {"missing": [], "derived": [{"key": "level", "via": "odds"}]}
    # the note stands for a reading that is being got: five looks in a row without it and it goes
    assert [h.observe("level", True, False, "3-3") for _ in range(4)] == [None] * 4 and h.summary() is not None
    assert h.observe("level", True, False, "3-3") is None and h.summary() is None
    assert h.observe("level", True, True, "3-3", via="odds") is None and h.summary() == {"missing": [], "derived": [{"key": "level", "via": "odds"}]}
    h.observe("level", True, True, "3-3")  # the badge itself, once: no longer derived
    assert h.summary() is None
    assert [h.observe("armory", True, False, "4-7") for _ in range(30)] == [None] * 30 and h.summary() is None
    tallies = h.reset()
    assert tallies["level"] == {"seen": 7, "expected": 12, "direct": 1, "via": {"odds": 6}} and tallies["armory"] == {"seen": 0, "expected": 30}
    assert h.reset() is None and h.summary() is None


def test_a_reading_that_disagrees_with_the_rest_of_the_screen_is_counted_and_said_when_it_lasts():
    h = ReadingHealth(5)
    assert h.conflict("level", False, "2-1") is None and h.tallies() == {}  # nothing to say, nothing kept
    assert h.conflict("level", True, "3-2") == "conflict"  # the first of the game: the caller writes it down
    assert [h.conflict("level", True, "3-2") for _ in range(3)] == [None] * 3 and h.summary() is None  # four looks: a tooltip
    assert h.conflict("level", True, "3-3") is None
    assert h.summary() == {"missing": [], "derived": [], "conflicts": [{"key": "level", "since": "3-2"}]}
    assert h.conflict("level", False, "3-3") is None and h.summary() is None  # they agree again
    assert h.conflict("level", True, "4-1") is None  # said once per game
    h.observe("level", True, True, "4-1")
    assert h.tallies()["level"] == {"seen": 1, "expected": 1, "conflicts": 6}


def _obs(hud, **kw):
    return {key: (expected, read, via) for key, expected, read, via in hud_observations(hud, **kw)}


def test_what_a_look_expects_rests_on_another_reading_or_on_the_log():
    shop = ["C_Zoe", None, None, None, None]
    # the stage alone (a carousel, the 1-2 round): nothing of the bar is expected
    assert not any(expected for expected, _, _ in _obs(HudState(stage="2-4", hp=91)).values() if expected)
    # the gold and a shop name without the level: the bar is up, the level is expected and not read
    o = _obs(HudState(stage="1-3", gold=4, shop=shop))
    assert o["level"] == (True, False, None) and o["gold"] == (True, True, None) and o["xp"][:2] == (True, False) and o["stage"][:2] == (True, True)
    # one reading alone is no witness for itself
    assert _obs(HudState(stage="1-3", gold=4))["gold"] == (False, True, None)
    # the log says planning: everything on the bar is expected though nothing of it was read
    o = _obs(HudState(), planning=True)
    assert all(o[k][:2] == (True, False) for k in ("stage", "gold", "level", "xp", "odds", "shop"))
    # the level worked out from the odds bar: read, but not at the badge
    o = _obs(HudState(stage="3-2", gold=30, level=6, level_source="odds", odds=[30, 40, 25, 5, 0]))
    assert o["level"] == (True, True, "odds")
    # no XP bar at the level cap; a streak from 2-2
    assert _obs(HudState(stage="6-2", gold=80, level=10, level_source="badge", shop=shop))["xp"][0] is False
    assert _obs(HudState(stage="2-1", gold=8, shop=shop))["streak"][0] is False and _obs(HudState(stage="2-2", gold=8, shop=shop))["streak"][0] is True
    # the HP: the bar is no witness for the player list (a unit's info panel or the team planner covers it);
    # three other players' HP read in the frame are, or the caller saying the list is up
    assert _obs(HudState(stage="6-2", gold=80, shop=shop))["hp"][0] is False
    assert _obs(HudState(stage="6-2", gold=80, shop=shop, others_seen=2))["hp"][0] is False
    assert _obs(HudState(stage="6-2", gold=80, shop=shop, others_seen=3))["hp"] == (True, False, None)
    assert _obs(HudState(stage="6-2", gold=80, shop=shop), planning=True)["hp"][0] is False  # nor is the log
    assert _obs(HudState(stage="6-2", gold=80, shop=shop), list_up=True)["hp"] == (True, False, None)
    # an HP kept from an earlier look or a write: got, not read
    assert _obs(HudState(stage="2-2", gold=8, shop=shop, hp=95, others_seen=5), screen_hp=False)["hp"] == (True, True, "kept")
    assert _obs(HudState(stage="2-2", gold=8, shop=shop, hp=95), screen_hp=False)["hp"] == (False, True, "kept")
    # an offer is expected by 2-2 only when the game was watched from 2-1 or before
    assert _obs(HudState(stage="2-2", gold=8, shop=shop), offers_seen=0, first_stage=(1, 3))["offer"] == (True, False, None)
    assert _obs(HudState(stage="3-5", gold=8, shop=shop), offers_seen=0, first_stage=(3, 5))["offer"][0] is False
    assert _obs(HudState(stage="2-2", gold=8, shop=shop), offers_seen=1, first_stage=(1, 3))["offer"] == (True, True, None)


def test_marks_are_expected_in_the_planning_of_a_player_fight_with_the_list_in_view():
    marked = {"value": [{"y": 0.3}], "list_visible": True}
    none = {"value": [], "list_visible": True}
    assert marks_observation("3-2", marked, True) == ("marks", True, True, None)
    assert marks_observation("3-2", none, True) == ("marks", True, False, None)
    # the marks go when the fight starts: without a witness of the planning phase none is expected
    assert marks_observation("3-2", none) == ("marks", False, False, None) and marks_observation("3-2", marked) == ("marks", False, True, None)
    assert marks_observation("3-7", none, True)[1] is False  # a creep round: nobody is marked
    assert marks_observation("1-3", none, True)[1] is False and marks_observation("3-2", {"value": [], "list_visible": False}, True)[1] is False
    assert marks_observation(None, None, True) == ("marks", False, False, None)


class SceneOcr:
    """OCR that returns the lines of the scene set on it: the top bar's stage, the bottom bar's readings by
    name (a carousel has none), the player list (the local 100 HP and four others) and the streak digit."""

    WHERE = {"level": (0.177, 0.814, 0.213, 0.843), "xp": (0.244, 0.817, 0.266, 0.840), "odds": (0.286, 0.819, 0.435, 0.839),
             "gold": (0.526, 0.819, 0.549, 0.844), "shop": (0.497, 0.967, 0.519, 0.993)}

    def __init__(self):
        self.stage, self.bar = None, {}

    def warm_up(self):
        pass

    def read(self, image, roi, target_height):
        h, w = image.shape[:2]

        def at(text, x0, y0, x1, y1):
            return OcrLine(text=text, conf=0.99, box=(x0 * w, y0 * h, x1 * w, y1 * h))

        if tuple(roi) == TOP_ROI and self.stage:
            return [at(self.stage, 0.397, 0.005, 0.418, 0.030)]
        if tuple(roi) == BOTTOM_ROI:
            return [at(text, *self.WHERE[key]) for key, text in self.bar.items()]
        if tuple(roi) == RIGHT_ROI:
            return [at("100", 0.932, 0.323, 0.951, 0.350)] + [at("100", 0.951, y, 0.965, y + 0.015) for y in (0.17, 0.25, 0.41, 0.48)]
        if tuple(roi) == (0.0, 0.0, 1.0, 1.0) and w < 300:  # the streak digit, read alone (the badge's crop is wider)
            return [at("2", 0.2, 0.2, 0.6, 0.8)]
        return []


FULL = {"gold": "4", "level": "Lvl.2", "xp": "0/2", "odds": "100%0%0%0%0%", "shop": "佐伊"}


def _game(tmp_path, monkeypatch):
    """A monitor in a game whose screen is whatever its SceneOcr says; the coin shows whenever the gold does and
    the streak flame is always lit. ``look(stage, n, **bar)`` shows that scene for n looks and returns the state."""
    mon, hub = make_monitor(tmp_path, monkeypatch)
    scene = SceneOcr()
    mon.ocr = mon.hud_reader.ocr = scene
    mon.hud_reader.matcher = AugmentMatcher([Champion(id="C_Zoe", names={"zh_cn": "佐伊"})], min_len=1)
    monkeypatch.setattr(HudReader, "gold_visible", lambda self, image: "gold" in scene.bar)
    monkeypatch.setattr("cloudpeak.perceive.streak_sign", lambda image: 1)
    mon.match = MatchState(game_id=7, in_game=True, log_available=True)
    mon._vision_game = 7
    mon.vision_cfg["enabled"] = False  # the HUD readings only

    def look(stage, n=1, **bar):
        scene.stage, scene.bar = stage, bar
        for _ in range(n):
            mon._tick(FakeGrabber())
        mon.republish()
        return hub.snapshot()[1]

    return mon, look


def test_a_game_that_never_reads_the_level_says_so_in_the_first_round_its_bar_is_up(tmp_path, monkeypatch):
    mon, look = _game(tmp_path, monkeypatch)
    off = [True]  # the level reading forced off: neither the badge nor the bars give it
    real = econ.resolve_level
    for name in ("cloudpeak.econ.resolve_level", "cloudpeak.live.resolve_level"):
        monkeypatch.setattr(name, lambda *a: (None, None) if off[0] else real(*a))
    # the opening carousel and the 1-2 round: the stage alone, nothing to miss
    for stage in ("1-1", "1-2"):
        state = look(stage, 12)
        assert state["readings"] is None and state["view"]["readings"] is None
    # 1-3: the bar is up and everything on it is read but the level
    state = look("1-3", 4, **FULL)
    assert state["readings"] is None and state["advice"] is None  # four looks: it could be a tooltip
    state = look("1-3", 1, **FULL)
    assert state["readings"] == {"missing": [{"key": "level", "since": "1-3"}], "derived": []}
    view = state["view"]["readings"]
    assert view["line"] == "读不到：等级" and view["missing"][0]["name"] == "等级"
    assert view["title"] == "等级读不到（1-3 起）：没有升级 / 搜牌建议。补丁日自检：python -m cloudpeak selfcheck"
    said = _events(mon, "reading_missing")
    assert [(e["reading"], e["name"], e["stage"], e["reads"]) for e in said] == [("level", "等级", "1-3", 5)]
    assert said[0]["frame"] and "miss-level-1-3-" in said[0]["frame"]  # the frame it was missing on
    # and what that look did read: the rest of the bar, the text in the badge's place
    assert said[0]["seen"] == {"bar": ["gold", "xp", "odds", "shop"], "level_text": "Lvl.2", "planning_by_log": False}
    # it stays named over the following rounds, and is logged once
    state = look("2-1", 30, **FULL)
    assert state["view"]["readings"]["line"] == "读不到：等级" and len(_events(mon, "reading_missing")) == 1
    # the level reads again, whatever the badge's label: the notice goes, the timeline says it came back
    off[0] = False
    state = look("2-2", 1, gold="12", level="等级 3", xp="0/6", odds="75%25%0%0%0%", shop="佐伊")
    assert state["readings"] is None and state["view"]["readings"] is None and state["advice"]["level"] == 3
    assert [(e["reading"], e["stage"]) for e in _events(mon, "reading_back")] == [("level", "2-2")]
    # the game ends: its tallies go to the timeline and the next game starts clean
    mon._new_game(None)
    tallies = _events(mon, "readings")[-1]
    assert tallies["game_id"] == 7 and tallies["readings"]["level"] == {"seen": 1, "expected": 36}
    assert tallies["readings"]["gold"] == {"seen": 36, "expected": 36} and tallies["readings"]["stage"] == {"seen": 60, "expected": 60}
    assert mon.readings.summary() is None and mon.readings.tallies() == {}


def test_a_level_from_the_odds_bar_is_a_note_not_an_alarm(tmp_path, monkeypatch):
    mon, look = _game(tmp_path, monkeypatch)
    state = look("3-2", 6, gold="30", level="???", xp="6/36", odds="30%40%25%5%0%", shop="佐伊")
    assert state["advice"]["level"] == 6 and mon.last_hud.level_source == "odds+xp"
    assert state["readings"] == {"missing": [], "derived": [{"key": "level", "via": "odds+xp"}]}
    view = state["view"]["readings"]
    assert view["line"] is None and view["missing"] == [] and view["title"] == "等级不是直接读到的：由概率条和经验条得出"
    assert _events(mon, "reading_missing") == []


def test_a_badge_against_both_bars_is_written_down_once_and_shown_when_it_lasts(tmp_path, monkeypatch):
    mon, look = _game(tmp_path, monkeypatch)
    wrong = {"gold": "30", "level": "Lvl.9", "xp": "6/36", "odds": "30%40%25%5%0%", "shop": "佐伊"}  # level 6 by both bars
    state = look("3-2", 1, **wrong)
    assert state["advice"]["level"] == 6 and mon.last_hud.level_source == "odds+xp" and state["readings"] is None
    said = _events(mon, "reading_conflict")
    assert [(e["reading"], e["stage"], e["level"], e["source"], e["text"], e["conflict"]) for e in said] == [
        ("level", "3-2", 6, "odds+xp", "Lvl.9", {"badge": 9, "odds": [6], "xp": [6]})]
    assert said[0]["frame"] and "conflict-level-3-2-" in said[0]["frame"]
    # five looks in a row: the full view says it (the strip does not: the level in use is the bars')
    state = look("3-2", 4, **wrong)
    assert state["readings"]["conflicts"] == [{"key": "level", "since": "3-2"}] and state["readings"]["missing"] == []
    view = state["view"]["readings"]
    assert view["line"] is None and view["conflicts"][0]["text"] == "等级：徽标和经验条 / 概率条对不上（3-2 起）"
    assert "econ.XP_TO_NEXT" in view["title"] and "selfcheck" in view["title"]
    # the badge reads right again: the note goes; the game's tallies keep the count, the timeline its one record
    state = look("3-3", 1, **{**wrong, "level": "Lvl.6"})
    assert state["readings"] is None and len(_events(mon, "reading_conflict")) == 1
    look("3-3", 1, **wrong)
    mon._new_game(None)
    assert _events(mon, "readings")[-1]["readings"]["level"] == {"seen": 7, "expected": 7, "direct": 1, "via": {"odds+xp": 6}, "conflicts": 6}
    assert len(_events(mon, "reading_conflict")) == 1


def test_a_level_the_tables_stop_giving_is_named_a_whole_round_on_and_is_no_longer_called_derived(tmp_path, monkeypatch):
    # the badge is not read all game; the odds bar and the XP bar give the level while they are in our tables
    # and stop when a new set's numbers begin (here from level 5)
    mon, look = _game(tmp_path, monkeypatch)
    early = {"gold": "12", "level": "???", "xp": "0/6", "odds": "75%25%0%0%0%", "shop": "佐伊"}
    late = {"gold": "30", "level": "???", "xp": "6/21", "odds": "44%34%20%2%0%", "shop": "佐伊"}
    state = look("2-2", 6, **early)
    assert state["advice"]["level"] == 3 and state["view"]["readings"]["derived"][0]["text"] == "等级不是直接读到的：由概率条和经验条得出"
    state = look("3-1", 4, **late)
    assert mon.last_hud.level is None and state["view"]["readings"]["derived"]  # four looks: it could be a tooltip
    state = look("3-1", 1, **late)
    assert state["readings"] is None and state["view"]["readings"] is None  # no level now: nothing is "worked out"
    state = look("3-1", 20, **late)
    assert state["readings"] is None  # one round of it
    state = look("3-2", 40, **late)
    assert state["readings"] is None  # two: a panel held open across a round change does that
    state = look("3-3", 5, **late)  # (a round counts from the second look that reads its stage)
    assert state["readings"] is None
    state = look("3-3", 1, **late)  # away for the whole of 3-2
    assert state["readings"] == {"missing": [{"key": "level", "since": "3-1"}], "derived": []}
    assert state["view"]["readings"]["line"] == "读不到：等级"
    assert state["view"]["readings"]["title"].startswith("等级读不到（3-1 起）：没有升级 / 搜牌建议")
    assert [(e["reading"], e["stage"]) for e in _events(mon, "reading_missing")] == [("level", "3-3")]


def test_the_log_saying_planning_names_a_bar_of_which_nothing_is_read(tmp_path, monkeypatch):
    mon, look = _game(tmp_path, monkeypatch)
    clock = [1000.0]
    monkeypatch.setattr("cloudpeak.live.time.time", lambda: clock[0])
    mon.match.phase = "CombatDeparture"  # TFT.log: the fight is over, planning is on
    look("1-3", 3)  # the first looks of the phase: a fade, or a carousel the log has not named yet
    assert "gold" not in mon.readings.tallies()
    clock[0] += 6.0
    state = look("1-3", 5)
    assert [m["key"] for m in state["readings"]["missing"]] == ["gold", "level", "xp", "odds", "shop"]
    # five readings away: the line names those that fit the strip's first row and counts them all
    assert state["view"]["readings"]["line"] == "读不到：金币、等级、经验、概率条 等 5 项"
    assert all(name in state["view"]["readings"]["title"] for name in ("金币读不到", "等级读不到", "经验读不到", "概率条读不到", "商店读不到"))
    mon.match.phase = "PlanningDeparture"  # the fight is on: no witness, nothing more is counted
    before = mon.readings.tallies()["gold"]
    look("1-3", 5)
    assert mon.readings.tallies()["gold"] == before == {"seen": 0, "expected": 5, "missing": True, "since": "1-3"}


def test_the_picked_augment_box_is_read_every_two_seconds_until_the_game_has_shown_it(tmp_path, monkeypatch):
    mon, look = _game(tmp_path, monkeypatch)
    mon.vision_cfg["enabled"] = True
    mon.match.phase = "CombatDeparture"  # TFT.log: planning
    clock, reads, shown = [1000.0], [], [False]
    monkeypatch.setattr("cloudpeak.live.time.time", lambda: clock[0])
    monkeypatch.setattr("cloudpeak.vision.read_opponent_marks", lambda *a, **k: {"value": [], "list_visible": False})
    monkeypatch.setattr("cloudpeak.vision.read_item_bench", lambda *a, **k: {"value": [], "conf": 1.0})

    def read_augments(*a, **k):
        reads.append(clock[0])
        return {"value": [{"id": "A0", "ids": ["A0"], "name": "高级贷款"}] if shown[0] else None, "count": int(shown[0]), "note": "x"}

    monkeypatch.setattr("cloudpeak.vision.read_augments", read_augments)
    bar = {"gold": "30", "level": "Lvl.6", "xp": "6/36", "odds": "30%40%25%5%0%", "shop": "佐伊"}

    def seconds(stage, n):
        for _ in range(n):
            clock[0] += 1.0
            state = look(stage, 1, **bar)
        return state

    seconds("1-4", 20)  # before the first augment round there is nothing to look for: the slow cadence
    assert len(reads) == 1
    reads.clear()
    mon._offers_seen = 1  # (the 2-1 offer was seen)
    state = seconds("2-2", 12)  # an icon is due and none was read in this game yet: every 2 s
    assert len(reads) == 6 and state["readings"] is None  # (one round of it could be the team planner)
    state = seconds("2-3", 12)
    assert len(reads) == 12 and [m["key"] for m in state["readings"]["missing"]] == ["augments"]
    said = _events(mon, "reading_missing")[0]
    assert (said["stage"], state["readings"]["missing"][0]["since"]) == ("2-3", "2-2")  # away in two rounds: named in the second
    shown[0] = True
    seconds("2-3", 2)
    reads.clear()
    seconds("2-5", 40)  # read once: back to every 30 s
    assert len(reads) == 1 and mon.readings.summary() is None
    # the box stops reading (in planning, by the log): looked at every 2 s again, and named once it has been
    # away for a whole round
    shown[0] = False
    reads.clear()
    state = seconds("2-6", 40)
    assert len(reads) >= 5 and reads[1] - reads[0] == 2.0 and state["readings"] is None
    state = seconds("2-7", 20)
    assert state["readings"] is None
    state = seconds("3-1", 12)
    assert [m["key"] for m in state["readings"]["missing"]] == ["augments"] and state["readings"]["missing"][0]["since"] == "2-6"
    shown[0] = True
    state = seconds("3-1", 2)
    assert state["readings"] is None and [e["reading"] for e in _events(mon, "reading_back")] == ["augments", "augments"]


def _vision_game(tmp_path, monkeypatch, right):
    """``_game`` with the screen readers on: nobody is marked, the picked-augment box shows nothing, the bench
    is empty; ``right`` are the player list's OCR lines (text, x0, y0, x1, y1). ``seconds(stage, n)``: n looks
    one second apart."""
    mon, look = _game(tmp_path, monkeypatch)
    mon.vision_cfg["enabled"] = True
    real = SceneOcr.read

    def read(self, image, roi, target_height):
        if tuple(roi) != RIGHT_ROI:
            return real(self, image, roi, target_height)
        h, w = image.shape[:2]
        return [OcrLine(text=t, conf=0.99, box=(x0 * w, y0 * h, x1 * w, y1 * h)) for t, x0, y0, x1, y1 in right]

    monkeypatch.setattr(SceneOcr, "read", read)
    monkeypatch.setattr(HudReader, "_own_hp", lambda self, image, state, right: None)  # (no row is read again alone)
    monkeypatch.setattr("cloudpeak.vision.read_item_bench", lambda *a, **k: {"value": [], "conf": 1.0})
    monkeypatch.setattr("cloudpeak.vision.read_augments", lambda *a, **k: {"value": None, "count": 0, "note": "x"})
    clock = [1000.0]
    monkeypatch.setattr("cloudpeak.live.time.time", lambda: clock[0])

    def seconds(stage, n, **bar):
        for _ in range(n):
            clock[0] += 1.0
            state = look(stage, 1, **bar)
        return state

    return mon, seconds


LIST = [("100", 0.932, 0.323, 0.951, 0.350)] + [("100", 0.951, y, 0.965, y + 0.015) for y in (0.17, 0.25, 0.41, 0.48)]
MID = {"gold": "30", "level": "Lvl.6", "xp": "6/36", "odds": "30%40%25%5%0%", "shop": "佐伊"}


def test_a_monitor_started_in_a_fight_does_not_name_the_marks_or_the_picked_augments(tmp_path, monkeypatch):
    # the fight is on (the bar stays up): the marks are gone and the picked-augment box may be another board's
    mon, seconds = _vision_game(tmp_path, monkeypatch, LIST)
    mon.match.phase = "PlanningDeparture"
    state = seconds("3-6", 60, **MID)
    assert state["readings"] is None and _events(mon, "reading_missing") == []
    assert "marks" not in mon.readings.tallies() and "augments" not in mon.readings.tallies()
    # the next round's planning, by the client's own log: now they are expected; one round without them could
    # be the team planner over the screen, a second names them
    mon.match.phase = "CombatDeparture"
    state = seconds("4-1", 30, **MID)
    assert state["readings"] is None and mon.readings.tallies()["marks"] == {"seen": 0, "expected": 25}
    mon.match.phase = "PlanningDeparture"
    seconds("4-1", 20, **MID)
    mon.match.phase = "CombatDeparture"
    state = seconds("4-2", 16, **MID)
    assert [m["key"] for m in state["readings"]["missing"]] == ["augments", "marks"]
    assert state["view"]["readings"]["line"] == "读不到：已选海克斯、对手标记"
    assert [(e["reading"], e["stage"]) for e in _events(mon, "reading_missing")] == [("marks", "4-2"), ("augments", "4-2")]


def test_a_player_list_under_a_panel_does_not_name_the_hp(tmp_path, monkeypatch):
    # the team planner over the list from the first look on, no end-of-game write yet: the bar is up, no HP anywhere
    mon, seconds = _vision_game(tmp_path, monkeypatch, [])
    mon.match.phase = "CombatDeparture"
    state = seconds("3-1", 20, **MID)
    assert state["readings"] is None and "hp" not in mon.readings.tallies()
    # the list in view with the others' HP read and the local one not: that is a miss
    mon2, seconds2 = _vision_game(tmp_path / "b", monkeypatch, LIST[1:])
    state = seconds2("3-1", 5, **MID)
    assert [m["key"] for m in state["readings"]["missing"]] == ["hp"]


def test_a_game_on_screen_that_the_client_log_does_not_name_is_said_on_the_strip(tmp_path, monkeypatch):
    shop = ["C_Zoe", None, None, None, None]
    on = HudState(stage="2-1", gold=8, level=3, level_source="badge", shop=shop)
    assert game_observation(on, False) == ("log", True, False, None) and game_observation(on, True) == ("log", True, True, None)
    # a carousel (the stage alone), a lone number, a menu: no round of a game, nothing expected of the log
    assert game_observation(HudState(stage="2-4"), False)[1] is False and game_observation(HudState(gold=8, shop=shop), False)[1] is False
    assert game_observation(HudState(stage="2-1", gold=8), False)[1] is False

    class Strip:
        def __init__(self):
            self.calls = []

        def show(self, hwnd=None, visible=True):
            self.calls.append("show")

        def hide(self):
            self.calls.append("hide")

        def new_game(self):
            pass

    mon, look = _game(tmp_path, monkeypatch)
    clock = [1000.0]
    monkeypatch.setattr("cloudpeak.live.time.time", lambda: clock[0])
    mon.match = MatchState()  # TFT.log is not there, or names no game: between games as far as the panel knows
    mon.strip = Strip()
    state = look("2-1", 4, **FULL)
    mon._strip_step()
    assert state["match"] is None and state["readings"] is None and mon.strip.calls == ["hide"]
    state = look("2-1", 1, **FULL)
    assert state["readings"] == {"missing": [{"key": "log", "since": "2-1"}], "derived": []} and state["view"]["phase"] == "none"
    view = state["view"]["readings"]
    assert view["line"] == "读不到：客户端日志" and view["missing"][0]["text"] == "客户端日志读不到（2-1 起）：面板当作不在对局中，或只靠结算文件"
    said = _events(mon, "reading_missing")
    assert [(e["reading"], e["stage"]) for e in said] == [("log", "2-1")] and said[0]["seen"]["log_readable"] is False and said[0]["frame"] is None
    # the strip opens to say it, stays through a carousel, and closes once no round has been on screen for a while
    mon._strip_step()
    clock[0] += 60.0
    look("2-4", 3)
    mon._strip_step()
    assert mon.strip.calls == ["hide", "show", "show"]
    clock[0] += 121.0
    mon._strip_step()
    assert mon.strip.calls[-1] == "hide"
    mon.republish()  # ... and the notice with it: the game it was about is no longer on screen
    assert hub_state(mon)["readings"] is None and hub_state(mon)["view"]["readings"] is None
    state = look("2-5", 1, **FULL)  # the same game back on screen (the window was minimised): said again at once
    assert state["view"]["readings"]["line"] == "读不到：客户端日志"
    # the log names the game after all: the notice goes
    mon.match = MatchState(game_id=7, in_game=True, log_available=True)
    state = look("2-5", 1, **FULL)
    assert state["readings"] is None and [e["reading"] for e in _events(mon, "reading_back")] == ["log"]


def test_a_new_game_the_log_did_not_announce_starts_the_count_again(tmp_path, monkeypatch):
    mon, look = _game(tmp_path, monkeypatch)
    look("5-2", 3, **FULL)
    assert mon.readings.tallies()["gold"]["seen"] == 3
    look("1-3", 2, **FULL)  # 1-x after a later stage
    assert mon.readings.tallies()["gold"]["seen"] == 2 and len(_events(mon, "readings")) == 1


def test_the_view_says_nothing_between_games_or_once_out():
    from cloudpeak.view import readings_view

    r = {"missing": [{"key": "level", "since": "1-3"}, {"key": "streak", "since": "2-2"}], "derived": []}
    match = {"me": {"health": 40, "alive": True}}
    v = readings_view({"readings": r, "match": match})
    assert v["line"] == "读不到：等级、连胜/连败" and [m["since"] for m in v["missing"]] == ["1-3", "2-2"]
    assert readings_view({"readings": r, "match": None}) is None  # between games no screen reading is named ...
    lost = {"missing": [{"key": "log", "since": "2-1"}] + r["missing"], "derived": [{"key": "level", "via": "odds"}]}
    v = readings_view({"readings": lost, "match": None})  # ... but the client log is: that is why it is "between games"
    assert v["line"] == "读不到：客户端日志" and [m["key"] for m in v["missing"]] == ["log"] and v["derived"] == []
    assert readings_view({"readings": lost, "match": match})["line"] == "读不到：客户端日志、等级 等 3 项"
    assert readings_view({"readings": r, "match": {"me": {"health": 0, "alive": False}}}) is None
    assert readings_view({"readings": None, "match": match}) is None
    assert readings_view({"readings": {"missing": [{"key": "nope"}], "derived": []}, "match": match}) is None


def test_the_notices_line_fits_the_strip_whatever_is_missing():
    from cloudpeak.readings import READINGS
    from cloudpeak.view import READINGS_LINE_CHARS, readings_view

    match = {"me": {"health": 40, "alive": True}}

    def line(keys):
        return readings_view({"readings": {"missing": [{"key": k, "since": "1-3"} for k in keys], "derived": []}, "match": match})

    assert line(["level"])["line"] == "读不到：等级" and line(["gold", "level", "shop"])["line"] == "读不到：金币、等级、商店"
    assert line(["gold", "level", "xp", "shop"])["line"] == "读不到：金币、等级、经验、商店"
    every = [r.key for r in READINGS if r.announce]
    v = line(every)
    assert v["line"] == "读不到：客户端日志、阶段、金币 等 13 项" and len(v["missing"]) == 13
    assert all(m["name"] + "读不到" in v["title"] for m in v["missing"])  # the tooltip has every one
    assert line(["log", "streak", "offer", "augments"])["line"] == "读不到：客户端日志、连胜/连败 等 4 项"
    assert line(["offer", "augments", "marks"])["line"] == "读不到：海克斯三选一、已选海克斯 等 3 项"
    # whatever is missing, the names shown stay within the budget the strip's row was measured for
    import itertools

    for n in (1, 2, 3, 4):
        for keys in itertools.combinations(every, n):
            text = line(list(keys))["line"]
            names = text.removeprefix("读不到：").split(" 等 ")[0]
            assert len(names) <= READINGS_LINE_CHARS, text


def test_the_notices_line_has_shorter_forms_for_a_row_with_less_room():
    from cloudpeak.readings import READINGS
    from cloudpeak.view import _drawn_width, readings_view

    match = {"me": {"health": 40, "alive": True}}

    def lines(keys):
        v = readings_view({"readings": {"missing": [{"key": k, "since": "1-3"} for k in keys], "derived": []}, "match": match})
        assert v["lines"][0] == v["line"]
        return v["lines"]

    assert lines(["level"]) == ["读不到：等级"]  # one reading away: its name, whatever the room
    # a name fewer each time with the count, then the count alone; a form drawn no shorter than the one before
    # it is left out ("读不到：金币 等 2 项" after "读不到：金币、等级")
    assert lines(["gold", "level"]) == ["读不到：金币、等级", "读不到 2 项"]
    assert lines(["gold", "level", "shop"]) == ["读不到：金币、等级、商店", "读不到：金币 等 3 项", "读不到 3 项"]
    every = [r.key for r in READINGS if r.announce]
    assert lines(every) == ["读不到：客户端日志、阶段、金币 等 13 项", "读不到：客户端日志、阶段 等 13 项", "读不到：客户端日志 等 13 项", "读不到 13 项"]
    import itertools

    for n in (2, 3, 4):
        for keys in itertools.combinations(every, n):
            forms = lines(list(keys))
            widths = [_drawn_width(f) for f in forms]
            assert widths == sorted(widths, reverse=True) and len(set(widths)) == len(widths), forms  # each one shorter
            assert forms[-1] == f"读不到 {n} 项", forms
    assert readings_view({"readings": {"missing": [], "derived": [{"key": "level", "via": "odds"}]}, "match": match})["lines"] == []


def test_which_bar_readings_a_frame_gave():
    assert not any(HudState(stage="2-4", hp=91).bar().values())
    full = HudState(stage="3-2", gold=30, level=6, level_source="badge", xp=[6, 36], odds=[30, 40, 25, 5, 0], shop=["C_Zoe"] + [None] * 4)
    assert all(full.bar().values())
    derived = HudState(stage="3-2", level=6, level_source="odds", odds=[30, 40, 25, 5, 0])
    assert derived.bar() == {"gold": False, "level": False, "xp": False, "odds": True, "shop": False}
    # a bare number in the badge's place that nothing checked: the level, read where it is written (not "derived"),
    # but no witness that the bar is up
    bare = HudState(stage="3-2", level=6, level_source="badge?")
    assert not any(bare.bar().values()) and not any(expected for expected, _, _ in _obs(bare).values())
    assert _obs(HudState(stage="3-2", gold=30, level=6, level_source="badge?"))["level"] == (True, True, None)


# ------------------------------------------------------------------ the strip and the full view say it


@needs_node
def test_the_strip_and_the_full_view_name_the_reading_that_is_missing(tmp_path):
    from cloudpeak.panel import refresh_view

    def with_readings(readings, st=None):
        st = st or js_state()
        st["readings"] = readings
        refresh_view(st)
        return st

    states = {
        "plain": js_state(),
        "miss": with_readings({"missing": [{"key": "level", "since": "1-3"}, {"key": "streak", "since": "2-2"}], "derived": []}),
        "derived": with_readings({"missing": [], "derived": [{"key": "level", "via": "odds"}]}),
        "conflict": with_readings({"missing": [], "derived": [], "conflicts": [{"key": "level", "since": "3-2"}]}),
        "nolog": with_readings({"missing": [{"key": "log", "since": "2-1"}], "derived": []}, {**js_state(), "match": None}),
        "idle": with_readings(None, {**js_state(), "match": None}),
        "offer": with_readings({"missing": [{"key": "augments", "since": "2-2"}], "derived": []}, js_state(offer_tracker())),
    }
    strip = js_run(tmp_path, states, page="strip")["_states"]
    full = js_run(tmp_path, states)["_states"]
    for name in states:
        assert strip[name]["errors"] == [] and full[name]["errors"] == [] and strip[name]["buttons"] == 0, name
    # named at the end of the strip's first row (the call, the pick), which stays first; the sentence behind it
    # in its tooltip
    call = states["miss"]["view"]["call"]
    assert strip["miss"]["text"].startswith((call["verb"] or "") + call["action"] + "读不到：等级、连胜/连败")
    assert "等级读不到（1-3 起）：没有升级 / 搜牌建议" in strip["miss"]["titles"] and "selfcheck" in strip["miss"]["titles"]
    assert strip["offer"]["text"].startswith("选 ") and "读不到：已选海克斯" in strip["offer"]["text"]
    assert strip["offer"]["text"].index("读不到：已选海克斯") < strip["offer"]["text"].index("首选")  # in the pick's row, above the slots
    assert "读不到" not in strip["plain"]["text"] and "读不到" not in strip["derived"]["text"]
    # the full view's top bar: the same line; a reading got another way is a quiet chip there only
    assert "读不到：等级、连胜/连败" in full["miss"]["text"] and "连胜/连败读不到（2-2 起）" in full["miss"]["titles"]
    assert "读不到：已选海克斯" in full["offer"]["text"]
    assert "等级不是直接读到的：由概率条得出" in full["derived"]["text"] and "读不到" not in full["derived"]["text"]
    assert "读不到" not in full["plain"]["text"] and "不是直接读到的" not in full["plain"]["text"]
    # a game on screen that the client log does not name: the panel is "between games", and says why
    assert strip["nolog"]["text"] == "不在对局中读不到：客户端日志" and "客户端日志读不到（2-1 起）" in strip["nolog"]["titles"]
    assert "读不到：客户端日志" in full["nolog"]["text"] and strip["idle"]["text"] == "不在对局中" and "读不到" not in full["idle"]["text"]
    # the badge that keeps disagreeing with the bars: a quiet chip in the full view, nothing on the strip
    assert "等级：徽标和经验条 / 概率条对不上（3-2 起）" in full["conflict"]["text"] and "读不到" not in full["conflict"]["text"]
    assert "对不上" not in strip["conflict"]["text"] and "对不上" not in full["plain"]["text"]


@needs_node
def test_the_strips_note_takes_the_form_its_row_has_room_for_and_is_never_cut(tmp_path):
    from cloudpeak.panel import refresh_view
    from cloudpeak.readings import READINGS

    def px(text):  # the node harness's made-up width of a child of the row (tests/js/panel_render.js textPx)
        return sum(7 if ord(c) < 128 else 14 for c in text) + 16

    def with_missing(keys, st=None):
        st = st or js_state()
        st["readings"] = {"missing": [{"key": k, "since": "2-1"} for k in keys], "derived": []}
        refresh_view(st)
        return st

    states = {"all": with_missing([r.key for r in READINGS if r.announce]), "two": with_missing(["gold", "level"]), "one": with_missing(["level"]),
              "offer": with_missing(["gold", "level"], js_state(offer_tracker()))}
    forms = states["all"]["view"]["readings"]["lines"]
    assert len(forms) == 4 and states["one"]["view"]["readings"]["lines"] == ["读不到：等级"]
    call = states["all"]["view"]["call"]
    rest = px(call["verb"] or "—") + 8 + px(call["action"]) + 8  # the call's row without the note

    def note(row_px, name="all"):
        r = js_run(tmp_path, {name: states[name]}, page="strip", row_px=row_px)["_states"][name]
        assert r["errors"] == [], r["errors"]
        return r["read_note"], r["text"]

    # the longest form under which the row is not cut: with room for all of it, the whole line ...
    for i, form in enumerate(forms):
        got, text = note(rest + px(form))
        assert got["text"] == form and not got["own"] and "s-call" in got["row"] and "has-read" in got["row"], (i, got)
        assert text.startswith((call["verb"] or "") + call["action"] + form)  # at the end of the first row
        assert "客户端日志读不到（2-1 起）" in got["title"] and "金币读不到（2-1 起）" in got["title"]  # every one, whatever the form
        if i:  # ... and 2 px short of the form before it (core.js overflowingX allows 1 px of rounding) is this one
            assert note(rest + px(forms[i - 1]) - 2)[0]["text"] == form
    # no room in the row even for the shortest form: a line of its own right under the row, at full length
    got, text = note(rest + px(forms[-1]) - 2)
    assert got == {"text": forms[0], "title": got["title"], "own": True, "after": 1, "row": None}
    assert text.startswith((call["verb"] or "") + call["action"] + forms[0])
    # one reading away has its one form: its name in the row while that fits, else its name on its own line
    assert note(rest + px("读不到：等级"), "one")[0]["text"] == "读不到：等级" and not note(rest + px("读不到：等级"), "one")[0]["own"]
    got, _ = note(rest + px("读不到：等级") - 2, "one")
    assert got["text"] == "读不到：等级" and got["own"] and got["after"] == 1
    # the pick's row in an offer: the same
    two = states["offer"]["view"]["readings"]["lines"]
    assert two == ["读不到：金币、等级", "读不到 2 项"]
    assert note(2000, "offer")[0]["text"] == two[0] and "s-pick" in note(2000, "offer")[0]["row"]
    assert note(0, "offer")[0] | {"title": ""} == {"text": two[0], "title": "", "own": True, "after": 1, "row": None}
    # without a layout to measure (a page that is not shown) the line is the first form, in the row
    r = js_run(tmp_path, {"all": states["all"]}, page="strip")["_states"]["all"]
    assert r["read_note"]["text"] == forms[0] and not r["read_note"]["own"]

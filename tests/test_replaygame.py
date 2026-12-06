"""The game replay (cloudpeak.replaygame): what it hands the panel, what it measures, and that it names the
target live named. Every game here is synthetic (made-up ids, names and units)."""

import copy
import json
import os
import time
from dataclasses import fields

import pytest

import cloudpeak.live as live_mod
from cloudpeak import cli, replaygame as rg
from cloudpeak.clientlog import ClientLog
from cloudpeak.config import DEFAULTS
from cloudpeak.games import GameRecorder
from cloudpeak.hub import Hub
from cloudpeak.live import LiveMonitor, Timeline
from cloudpeak.models import Augment, Champion, Item, SetData, Sheets, Trait
from cloudpeak.panel import PanelInput
from cloudpeak.perceive import HudState
from cloudpeak.plan import PlanStore
from cloudpeak.stats import unit_alias_map

from test_games_live import ME, OTHER, THIRD, FakeOcr

GAME = 7001  # synthetic
T0 = 1_800_000_000.0  # the synthetic games' clock starts here
BF, GLOVES, IE = "DA_Component_BFSword", "DA_Component_SparringGloves", "DA_InfinityEdge"
P, Q, R = ([f"DA_{t}{i}" for i in (1, 2, 3, 4)] for t in "PQR")  # three comps of four units, costs 1-4


# ------------------------------------------------------------------ a synthetic set and its comp data


def setdata():
    champs = [Champion(id=u, names={"zh_cn": f"{'甲乙丙'['PQR'.index(u[3])]}{u[4]}"}, cost=int(u[4]), traits=[f"DA_T{u[3]}19"]) for u in P + Q + R]
    return SetData(
        set_key="19", champions=champs,
        traits=[Trait(id=f"DA_T{t}19", names={"zh_cn": f"{n}系"}, breakpoints=[2, 4]) for t, n in zip("PQR", "甲乙丙")],
        items=[Item(id=BF, names={"zh_cn": "大剑"}, kind="component"), Item(id=GLOVES, names={"zh_cn": "拳套"}, kind="component"),
               Item(id=IE, names={"zh_cn": "无尽"}, kind="completed", composition=[BF, GLOVES])],
        augments=[Augment(id="DA_AugOne", names={"zh_cn": "海克斯一"}, tier="silver", rounds=["2-1"])],
    )


def bundle():
    def comp(cid, units, avg, carry_items):
        return {"id": cid, "name_parts": [f"DA_T{units[0][3]}19", units[3]], "units": list(units), "games": 5000, "avg_place": avg,
                "builds": [{"unit": units[3], "items": carry_items, "games": 900, "avg_place": avg - 0.4, "place_change": -0.4}]}

    row = lambda games, avg: {"games": games, "avg_place": avg}  # noqa: E731
    return {"source": "metatft-pbe", "fetched_at": T0 - 3600.0,
            "comps": [comp("p", P, 4.4, []), comp("q", Q, 4.3, [IE]), comp("r", R, 3.6, [])],
            "unit_items": {"source": "metatft-pbe", "set_key": "19", "updated": 1,
                           "units": {u: row(10000, 4.5) for u in P + Q + R}, "items": {},
                           "unit_items": {Q[3]: {IE: row(6000, 3.9)}}}}


def data(cfg=None):
    sd = setdata()
    return rg.Data(cfg=cfg or copy.deepcopy(DEFAULTS), setdata=sd, sheets=Sheets(set_key="19"), bundle=bundle(), blitz=None, guides=None,
                   blitz_raw={}, alias=unit_alias_map(sd))


# ------------------------------------------------------------------ the pure parts


def test_the_inputs_table_names_every_panel_input_and_where_it_comes_from():
    """A new PanelInput field fails here until the replay says where it takes it from."""
    assert set(rg.INPUTS) == {f.name for f in fields(PanelInput)}
    assert {src for src, _ in rg.INPUTS.values()} == set(rg.SOURCE_TEXT)
    assert rg.INPUTS["vision"][0] == "stand-in" and "装备栏" in rg.INPUTS["vision"][1]  # the item bench reads are not recorded
    text = "\n".join(rg.render_inputs())
    assert all(name in text for name in rg.INPUTS) and text.index("vision") < text.index("picks")  # what is missing comes first


def test_with_bench_the_vision_row_says_the_item_bench_is_read_from_the_saved_frames(tmp_path):
    assert rg.inputs_table((), bench=True)["vision"] == rg.VISION_BENCH and rg.inputs_table()["vision"] == rg.INPUTS["vision"]
    assert "决策点存下的那张截图" in "\n".join(rg.render_inputs((), bench=True))
    d = data()
    d.bench = True
    assert rg.data_identity(d)["bench"] and "装备栏读自" in rg.render_data(rg.data_identity(d))
    # a frame that is not there (or not an image) is no reading: the build has the bench as not read
    (tmp_path / "bad.jpg").write_bytes(b"not an image")
    assert d.bench_read(tmp_path / "gone.jpg") is None and d.bench_read(tmp_path / "bad.jpg") is None and d.bench_read(None) is None


def _plan(held, holders, build=(), keep=(), spare=(), parts=None):
    return {"items": {"craft": {"components": {
        "available": True, "held": held, "holders": holders, "parts": parts or {"I_IE": ["S", "G"], "I_Shojin": ["S", "T"], "I_Blue": ["T", "T"]},
        "build": list(build), "keep": list(keep), "use": [], "spare": list(spare)}},
        "combine": {"plan": {"pairs": [{"item": "I_Blue", "components": ["T", "T"]}]}}}}


def test_the_craft_measure_counts_what_the_components_allow_and_what_each_advice_named():
    bench = lambda i, c: {"id": c, "where": "bench", "on": None, "slot": f"bench:{i}"}  # noqa: E731
    held = [bench(0, "S"), bench(1, "G"), bench(2, "T"), bench(3, "T"), {"id": "S", "where": "board", "on": "N", "slot": "board:1:0"}]
    holders = [{"unit": "M", "main": True, "wants": ["I_IE", "I_Shojin"]}, {"unit": "N", "main": False, "wants": ["I_Blue", "I_Shojin"]}]
    built = [{"unit": "M", "item": "I_IE"}, {"unit": "N", "item": "I_Blue"}]
    r = rg._craft_read(_plan(held, holders, build=built, spare=[{"on_unit": True}]))
    # at once two: the bench's one sword makes one of M's two items, N gets 蓝霸符 (two tears) or 朔极 (its own sword + a tear)
    assert (r["makeable"], r["main_makeable"], r["named"], r["main_named"]) == (2, 1, 2, 1)
    assert r["named_old"] == 1 and r["bench"] == 4 and r["held"] == 5 and (r["spare"], r["stuck"]) == (0, 1)
    assert rg._most_made([("U", "x", False, "A", "A", ())], ["A"]) == 0  # two copies of one component make it, one does not
    assert rg._most_made([("U", "x", False, "A", "B", ("A",)), ("U", "y", False, "A", "C", ("A",))], ["B", "C"]) == 1  # one copy on it
    assert rg._craft_read({"items": {"craft": {"components": {"available": False}}}}) is None
    m = rg.craft_measure([{"craft": r, "bench_read": True}, {"craft": None}])
    assert m["builds"] == 1 and m["bench"] == 1 and m["named"] == 2 and m["spare_builds"] == 0
    line = rg.render_craft(m)
    assert "手里两件散件就能合的 2 件（主C 1 件），新的合成建议点名 2 件（主C 1 件），原来的「做」（装备栏两两配对）点名 1 件" in line
    assert rg.render_craft({"builds": 0}) is None


def snap(write, stage=None, blank=False):
    return {"write": write, "stage": stage, "players": [] if blank else [{"me": True, "alive": True, "health": 90, "standing": 1, "units": [{"id": "A"}]}]}


def test_a_write_without_a_stage_gets_its_round_from_the_writes_around_it():
    def rounds(*stages):
        return [(r["round"], r["inferred"]) for r in rg.label_rounds([snap(1, blank=True)] + [snap(i + 2, s) for i, s in enumerate(stages)])][1:]

    # one write a combat round, none at a carousel (x-4): the three between 2-2 and 2-7 are 2-3, 2-5, 2-6
    assert rounds(None, "1-3", "2-2", None, None, None, "2-7") == [("1-2", True), ("1-3", False), ("2-2", False), ("2-3", True), ("2-5", True),
                                                                   ("2-6", True), ("2-7", False)]
    assert rounds("3-7", None, "4-2") == [("3-7", False), ("4-1", True), ("4-2", False)]  # across a stage
    # a second write of a round (a player was eliminated) is one too many to tell which is which: unnamed
    assert rounds("3-2", None, None, "3-5") == [("3-2", False), (None, False), (None, False), ("3-5", False)]
    assert rounds("5-6", None, None) == [("5-6", False), (None, False), (None, False)]  # nothing after: unnamed
    assert rg.label_rounds([snap(1, blank=True)]) == [{"round": rg.START, "inferred": False}]


# ------------------------------------------------------------------ the measures, on a scripted panel


SG = 7002  # synthetic: the game the scripted panel answers for
COMPS = {  # key -> (name, units): what the scripted panel names as targets
    "x:0": ("开局强", ["x1", "x2", "x3", "x4"]),
    "m:a": ("甲", ["a1", "a2", "a3", "a4"]),
    "b:a": ("甲", ["a1", "a2", "a3", "a4"]),  # another source's copy of 甲
    "m:b": ("乙", ["b1", "b2", "b3", "b4"]),
    "m:c": ("丙", ["c1", "c2", "c3", "b1"]),
}
FINAL = ["c1", "c2", "b1", "b2", "z9"]
# write -> (the stage the write carries, my health, the target, why it replaced the one before, the first comp's score / its
#           best variant's / the second listed comp's, the target minus its first rival, whether the target has an item term)
SCRIPT = {
    None: (None, None, "x:0", None, (1.00, None, 0.80), 0.20, None),  # before the first write
    1: (None, None, "x:0", None, (1.00, None, 0.80), 0.20, None),  # the start-of-game write
    2: (None, 100, "m:a", "no_units", (1.00, None, 0.99), 0.01, []),
    3: ("1-3", 100, "m:a", None, (1.00, None, 0.97), -0.02, [False]),
    4: ("3-2", 90, "m:a", None, (1.00, 0.94, 0.80), -0.08, [False, True]),
    5: (None, 80, "b:a", "beaten", (1.00, None, 0.96), 0.04, [True]),
    6: ("3-5", 70, "b:a", None, (1.00, None, 0.90), 0.10, [True]),
    7: ("4-1", 60, "m:b", "beaten", (1.00, 0.98, 0.50), 0.02, [False]),
    8: ("4-1", 60, "m:b", None, (1.00, 0.98, 0.50), 0.02, [True]),
    9: ("4-2", 40, "m:c", "beaten", (1.00, None, 0.70), 0.30, [True]),
    10: ("5-1", 0, "m:c", None, (1.00, None, None), None, None),  # out, one comp left to list
}
NO_UNITS = {3}  # the writes at which the scripted target has none of my units
OUT_OF_REACH = {4, 9}  # ... at which my items do not count for it (write 4 is 3-2: before the rule applies)
WRITE_S = 60.0  # seconds between two writes of the scripted game


def write_time(write):
    return T0 + WRITE_S * write


class ScriptedPanel:
    """Stands in for ``panel.Panel``: answers each build from ``SCRIPT`` by the newest write it is handed, and
    keeps what it was handed. Like the real hold it only moves at a write it is shown: a panel that was not
    shown write 5 still names 甲's first copy at write 6."""

    def __init__(self):
        self.seen, self.writes = [], []

    def build(self, inp, on_error=None):
        write = ((inp.match or {}).get("last_write") or {}).get("write")
        self.seen.append(inp)
        self.writes.append(write)
        _, _, key, why, (first, variant, second), lead, items = SCRIPT[write]
        if write == 6 and 5 not in self.writes:
            key = "m:a"
        name, units = COMPS[key]
        ranked = [{"key": key, "name": name, "score": first, "variants": [{"key": "v", "name": name, "score": variant}] if variant else []}]
        if second is not None:
            ranked.append({"key": "other", "name": "别的", "score": second, "variants": []})
        return {"target": {"found": True, "key": key, "name": name, "units": list(units), "pinned": bool(inp.plan), "score": first,
                           "lead": {"state": "leading", "gap": lead, "why": why, "previous": None, "challenger": None},
                           "gear": None if items is None else {"reach": write not in OUT_OF_REACH}},
                "pool": {"target": {"key": key}, "units": [{"id": u, "held": {"lo": 0, "hi": 0 if write in NO_UNITS else 1}} for u in units]},
                "comps": {"ranked": ranked},
                "view": {"errors": []}, "_ms": {}}


def scripted_recording(root):
    """The scripted game's files as the live monitor leaves them: logs/games and logs/timeline under ``root``."""
    games_dir, timeline_dir = root / "logs" / "games", root / "logs" / "timeline"
    games_dir.mkdir(parents=True)
    timeline_dir.mkdir(parents=True)
    snaps = []
    for write in range(1, 11):
        stage, health, key, *_ = SCRIPT[write]
        me = {"slot": 0, "key": "k0", "name": "本人", "me": True, "health": health, "alive": bool(health), "standing": 5 if health == 0 else 1,
              "units": [{"id": u, "star": 1, "items": []} for u in COMPS[key][1][:2]]}
        foe = {"slot": 1, "key": "k1", "name": "对手甲", "me": False, "health": 50, "alive": True, "standing": 2, "units": [{"id": "x1", "star": 2, "items": []}]}
        blank = write == 1
        players = [dict(p, health=-1, alive=False, standing=-1, units=[]) for p in (me, foe)] if blank else [me, foe]
        snaps.append({"game_id": SG, "write": write, "mtime": write_time(write), "length_s": int(WRITE_S * write), "stage": stage,
                      "log_phase": "PlanningDeparture", "late": False, "alive": 0 if blank else 2, "me_slot": 0, "players": players})
    (games_dir / f"{SG}.snapshots.jsonl").write_text("".join(json.dumps(s, ensure_ascii=False) + "\n" for s in snaps), encoding="utf-8")
    events = [
        {"ts": write_time(2) + 5, "kind": "purchase", "unit": "a1"},
        {"ts": write_time(3) + 0.4, "kind": "purchase", "unit": "a2"},  # right after write 3: live may have counted it there
        {"ts": write_time(5) + 5, "kind": "star_up", "unit": "a1", "star": 2},
        {"ts": write_time(6) - 10, "kind": "ui", "screen": "carousel", "node": "WB_Carousel_FG"},
    ]
    ledger = {"game_id": SG, "started_at": T0, "ended_at": write_time(10) + 4, "phase": "PlanningDeparture",
              "units": {"a1": {"bought": 1, "star2": 1, "star3": 0, "copies": 3}, "a2": {"bought": 1, "star2": 0, "star3": 0, "copies": 1}},
              "totals": {"bought": 2, "star2": 1, "star3": 0}, "events": events}
    (games_dir / f"{SG}.ledger.json").write_text(json.dumps(ledger), encoding="utf-8")
    picked = write_time(3) + 30
    augments = {"game_id": SG, "offers": [{"offer_id": 1, "stage": "2-1", "opened_at": picked - 20, "cards": ["DA_AugOne", "DA_AugTwo"], "seen": ["DA_AugOne"],
                                           "rerolls": [0, 0], "closed": True}],
                "picks": [{"augment_id": "DA_AugOne", "stage": "2-1", "offer_id": 1, "slot": 0, "source": "screen", "ts": picked, "in_offer": True, "conflict": False,
                           "signals": [{"augment_id": "DA_AugOne", "source": "screen", "ts": picked, "stage": "2-1", "offer_id": 1, "slot": 0}]}]}
    (games_dir / f"{SG}.augments.json").write_text(json.dumps(augments), encoding="utf-8")
    index = {"game_id": SG, "placement": 5, "final": True, "final_board": [{"id": u, "star": 1, "items": []} for u in FINAL]}
    (games_dir / "index.jsonl").write_text(json.dumps(index) + "\n", encoding="utf-8")

    def decision(ts, stage, target=None, **hud):
        row = {"ts": ts, "type": "decision", "stage": stage, "hud": {"stage": stage, **hud}}
        return dict(row, target=target) if target else row

    timeline = [
        {"ts": T0 - 500, "type": "session_start"},  # before the game: not a restart during it
        decision(write_time(3) - 30, "1-3", gold=4, level=3, hp=None),
        decision(write_time(4) + 10, "3-3", {"key": "m:a", "name": "甲", "pinned": False}, gold=20, level=5, hp=90),  # live showed 甲 too
        decision(write_time(8) + 10, "4-2", {"key": "m:z", "name": "当时的", "pinned": False}, gold=30, level=7, hp=60),  # live showed another comp
        {"ts": write_time(8) + 20, "type": "session_start"},  # the monitor was restarted between write 8 and write 9
        decision(write_time(9) + 10, "5-1", {"key": "m:b", "name": "乙", "pinned": True}, gold=10, level=8, hp=40),  # a comp was pinned then
        decision(write_time(10) + 500, "1-3", gold=1, level=1, hp=100),  # the next game's: not this one's
    ]
    (timeline_dir / "live-20270101-000000.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in timeline), encoding="utf-8")
    return games_dir, timeline_dir


def scripted_data():
    d = rg.Data(cfg=copy.deepcopy(DEFAULTS), setdata=SetData(set_key="19", augments=setdata().augments), alias={})
    d._cands = [{"key": k, "name": name, "units": [{"id": u} for u in units]} for k, (name, units) in COMPS.items()]
    return d


def scripted_game(root, plan=()):
    games_dir, timeline_dir = scripted_recording(root)
    panels = []

    def factory():
        panels.append(ScriptedPanel())
        return panels[-1]

    return rg.replay_game(rg.load_recording(SG, games_dir, timeline_dir), scripted_data(), plan, panel_factory=factory), panels


def test_the_numbers_of_a_scripted_game(tmp_path):
    game, _ = scripted_game(tmp_path)
    s = game["summary"]
    assert (game["writes"], game["staged_writes"], s["builds"], s["errors"]) == (10, 7, 11, 0)  # a build before the first write + one per write
    assert [(b["round"] or "") + ("~" if b["inferred"] else "") for b in game["builds"]] == [
        "开局", "开局", "1-2~", "1-3", "3-2", "3-3~", "3-5", "4-1", "4-1", "4-2", "5-1"]
    # the targets in order, and where they changed
    assert [(x["round"], x["name"], x["why"]) for x in s["sequence"]] == [
        ("开局", "开局强", None), ("1-2~", "甲", "no_units"), ("3-3~", "甲", "beaten"), ("4-1", "乙", "beaten"), ("4-2", "丙", "beaten")]
    assert (s["switch_count"], s["switch_late"], s["switch_same_name"]) == (4, 2, 1)  # 4-1 and 4-2 are "from 4-1 on"; 甲 -> 甲 is a change of source
    assert s["switch_opening"] == 1 and [w["opening"] for w in s["switches"]] == [True, False, False, False]  # the pick made without a board gave way
    assert [(w["round"], w["from"], w["to"], w["late"]) for w in s["switches"]] == [
        ("1-2~", "开局强", "甲", False), ("3-3~", "甲", "甲", False), ("4-1", "甲", "乙", True), ("4-2", "乙", "丙", True)]
    # the target's units on the final board: the round's first write; 4-5 was not written, the last write before it stands in
    cp = s["checkpoints"]
    assert (cp["3-2"]["name"], cp["3-2"]["shared"], cp["3-2"]["units"], cp["3-2"]["exact"]) == ("甲", 0, 4, True)
    assert (cp["4-1"]["write"], cp["4-1"]["name"], cp["4-1"]["shared"], cp["4-1"]["units"]) == (7, "乙", 2, 4)
    assert (cp["4-5"]["round"], cp["4-5"]["name"], cp["4-5"]["shared"], cp["4-5"]["units"], cp["4-5"]["exact"]) == ("4-2", "丙", 3, 4, False)
    # the first comp against the second: the best variant of the first's family is the second when it scores higher
    assert [b["gap12"] for b in game["builds"]] == [0.2, 0.2, 0.01, 0.03, 0.06, 0.04, 0.1, 0.02, 0.02, 0.3, None]
    assert game["builds"][4]["gap12_listed"] == 0.2
    # counted over the builds that advise (my board on it, still in the game: writes 2-9), and over every build
    assert s["playing"] == 8 and s["gap12"] == {"n": 8, "median": 0.035, "below": 5, "min": 0.01, "max": 0.3}
    assert s["gap12_all"] == {"n": 10, "median": 0.05, "below": 5}
    assert s["lead"] == {"n": 8, "behind": 2, "within": 5}
    # a target with none of my units (1-3), and one my items do not count for from 4-1 on (4-2; the one at 3-2 is before the rule)
    assert s["target"] == {"no_units": 1, "out_of_reach": 1} and [b["target"]["held"] for b in game["builds"]][2:5] == [4, 0, 4]
    # the final board and the comp with the most units on it
    assert s["final"]["board"] == FINAL and s["final"]["placement"] == 5
    assert s["final"]["closest"] == {"shared": 3, "of": 5, "names": ["丙"], "keys": ["m:c"], "first_target": "4-2", "health_then": 40}
    # the other way of counting: only the writes with a stage (the panel is not shown 1-2 and 3-3)
    so = game["stage_only"]
    assert (so["of"], so["differs"], so["summary"]["switch_count"], so["summary"]["switch_late"]) == (7, 1, 2, 2)
    assert [x["name"] for x in so["summary"]["sequence"]] == ["甲", "乙", "丙"]
    # what the timeline says live showed: one point agrees, one names another comp, one had a comp pinned
    assert game["live_shown"] == {"points": 3, "same": 1, "pinned": 1, "timing": [], "diff": [{"stage": "4-2", "live": "当时的", "replay": "乙"}]}
    # the purchase 0.4 s after write 3 is inside the time live takes to see a write (no timing kept: twice the interval)
    assert game["ledger_rebuilds"] is True
    assert game["edge"] == {"events": 1, "within_s": 2.0, "interval_s": 1.0, "look_s": None, "measured": False, "differs": 0}
    assert (game["placement"], game["notes"]) == (5, [])


def test_what_the_replay_hands_the_panel_at_each_write(tmp_path):
    game, panels = scripted_game(tmp_path, plan=["lock:m:a"])
    first, restarted = panels[0], panels[1]  # the live way's two panels (the other ways' come after)
    by_write = dict(zip(first.writes, first.seen))
    start, w2, w3, w4, w5, w6, w7 = (by_write[w] for w in (None, 2, 3, 4, 5, 6, 7))
    # before the first write: in the game, no board, nothing bought, no HUD
    assert start.match["writes"] == 0 and start.match["me"] is None and start.hud is None and start.picks == []
    assert start.holdings.ledger_counts == {} and start.holdings.source == "clientlog"
    # the start-of-game write (every health -1, no boards) is no state of the game: the panel gets no board of mine with
    # it, as live's does not (handed over, it reads as me being out)
    w1 = by_write[1]
    assert w1.match["writes"] == 1 and w1.match["me"] is None and w1.match["last_write"]["write"] == 1
    assert [(b["write"], b["board"], b["out"], b["health"]) for b in game["builds"][:2]] == [(None, [], False, None), (1, [], False, None)]
    # the ledger as it stood at the write: a purchase 0.4 s after write 3 counts from write 4
    assert w3.holdings.ledger_counts == {"a1": 1} and w4.holdings.ledger_counts == {"a1": 1, "a2": 1}
    assert w6.holdings.ledger_counts == {"a1": 3, "a2": 1}  # the star-up after write 5: three copies
    assert w3.match["me"]["board"] == [{"id": "a1", "star": 1, "items": []}, {"id": "a2", "star": 1, "items": []}]
    assert w3.match["last_write"] == {"write": 3, "length_s": 180, "stage": "1-3", "round": "1-3", "round_source": "hud", "alive": 2, "late": False,
                                       "mtime": write_time(3)}
    assert w3.match["phase"] == "PlanningDeparture"
    # the HUD: the write's stage with the decision point's readings, else the stage and my health, none without a stage
    assert (w3.hud.stage, w3.hud.level, w3.hud.gold, w3.hud.hp) == ("1-3", 3, 4, 100)
    assert (w4.hud.stage, w4.hud.level, w4.hud.gold, w4.hud.hp) == ("3-2", None, None, 90)
    assert w5.hud is None and w2.hud is None
    assert [b["hud"]["source"] for b in game["builds"]][:6] == [None, None, None, "decision", "write", None]
    # the picks known by then, the write before for the scout, the screens the log showed, no screen reads, the plan
    assert w3.picks == [] and [p["id"] for p in w4.picks] == ["DA_AugOne"] and game["builds"][4]["picks"] == ["DA_AugOne"]
    assert w2.scout_prev["last_write"]["write"] == 1 and w4.scout_prev["last_write"]["write"] == 3 and start.scout_prev is None
    assert w6.screens == {"carousel": True, "armory": False} and w7.screens == {"carousel": False, "armory": False}
    assert all(inp.vision == {"marks": None, "bench": None, "augments": None, "armory": None} and inp.offer is None for inp in first.seen)
    assert all(inp.plan == ["lock:m:a"] for inp in first.seen) and game["builds"][3]["target"]["pinned"]
    # a monitor restarted between write 8 and write 9 starts a new panel from the write on disk; that publish is not listed
    assert first.writes == [None, 1, 2, 3, 4, 5, 6, 7, 8] and restarted.writes == [8, 9, 10]
    assert restarted.seen[0].scout_prev is None and restarted.seen[1].scout_prev["last_write"]["write"] == 8
    assert [b["write"] for b in game["builds"]] == [None, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    # the stage-only way never shows the panel a write without a stage
    assert panels[2].writes == [3, 4, 6, 7, 8] and panels[3].writes == [8, 9, 10]
    # the edge check's replay counts the purchase right after write 3 for write 3
    edge = dict(zip(panels[4].writes, panels[4].seen))
    assert edge[3].holdings.ledger_counts == {"a1": 1, "a2": 1}


# ------------------------------------------------------------------ against live: a synthetic game through the real monitor


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def tick(self, seconds=1.0):
        self.t += seconds
        return self.t


def stamp(t):
    g = time.gmtime(t)
    return f"[{g.tm_year}.{g.tm_mon:02d}.{g.tm_mday:02d}-{g.tm_hour:02d}.{g.tm_min:02d}.{g.tm_sec:02d}:{min(999, int(round(t % 1 * 1000))):03d}][  1]"


class LiveGame:
    """A synthetic game played through the real ``LiveMonitor`` (client log, end-of-game file, recorder, panel) on
    a clock the test moves. What the monitor leaves in logs/games and logs/timeline is what the replay reads."""

    def __init__(self, root, monkeypatch, d):
        self.root, self.d, self.clock, self.actor = root, d, Clock(T0), 0
        monkeypatch.setattr(time, "time", self.clock)  # the log stamps, the file times, the timeline and the monitor agree
        monkeypatch.setattr(live_mod, "load_blitz_raw", lambda key: {})  # not data/ext's
        self.src, self.logp = root / "TFTEoGStats.json", root / "TFT.log"
        self.games_dir, self.timeline_dir = root / "logs" / "games", root / "logs" / "timeline"
        self.mon = self.monitor()

    def monitor(self):
        """A monitor started now on the same files (again during the game: a restart)."""
        d = self.d
        mon = LiveMonitor(copy.deepcopy(d.cfg), Hub(), d.setdata, lambda: d.sheets, PlanStore(self.root / "plan.json", "19"), ocr=FakeOcr([]),
                          timeline=Timeline(enabled=True, root=self.root / "logs"),
                          games=GameRecorder(self.src, self.logp, self.games_dir, unit_alias=d.alias),
                          stats_path=self.root / "stats.db", clientlog=ClientLog(self.logp))
        mon.bundle, mon.blitz, mon._guides = d.bundle, d.blitz, (id(d.bundle), d.guides)  # the data the replay gets, no cache read
        mon.augment_picks._now = self.clock
        mon.timeline.write("session_start")  # LiveMonitor.run's first record
        return mon

    def log(self, *lines):
        with open(self.logp, "a", encoding="utf-8", newline="") as fh:
            fh.write("".join(f"{stamp(self.clock())}{line}\r\n" for line in lines))

    def begin(self, game_id=GAME):
        self.game_id, self.began = game_id, self.clock()
        self.log("RGIOPRms: Received RMS message ID 'x' for resource 'lol-gsm-server/v1/gsm/game-update/IN_PROGRESS' service 'gsm' payload "
                 f"'{{\"id\":{game_id},\"gameState\":\"IN_PROGRESS\",\"playerCredentials\":{{\"gameId\":{game_id},\"queueId\":1090,\"puuid\":\"{ME}\","
                 "\"encryptionKey\":\"k\",\"queueType\":\"NORMAL_TFT\",\"gameCreateDate\":1800000000000}}'",
                 "TFT: [Client] TFTLobbySubsystem_1: Entering LobbyState[ETFTLobbyState::InGame]")
        self.clock.tick(5)

    def buy(self, *units):
        for unit in units:
            self.actor += 1
            self.clock.tick(1)
            self.log(f"TFT: [Client] TFTAudioEventSubsystem: Trigger[Audio.Event.VO.Unit.Purchase] Actor[TFTCharacter_{self.actor} {{{unit}}}] "
                     "Plays Event[A_VO_X_Purchase_Cue] with Interrupt Channel [AC_VO_Action_Shop]")

    def publish(self):
        """One round of the loop without the screen: the log, the end-of-game file, the panel. -> what the page shows of
        the target: (its key, the lead's state, gap, why and previous comp, the state of the line about it, how many of
        the target's units I hold)."""
        self.mon.poll_games()
        self.mon.republish()
        state = self.mon.hub.snapshot()[1]
        t, view = state.get("target") or {}, state.get("view") or {}
        lead = t.get("lead") or {}
        held = sum(1 for u in (state.get("pool") or {}).get("units") or [] if u["held"]["hi"] > 0)
        return (t.get("key"), lead.get("state"), lead.get("gap"), lead.get("why"), lead.get("previous"), (view.get("status") or {}).get("state"), held)

    def fight(self):
        """One fight of the game: TFT.log logs its start and, once it is over, the phase after it (the next round's
        planning: ``clientlog.PLANNING_PHASE``)."""
        line = "TFT: [Client] TFTPerformanceSubsystem_1: Scheduled phase garbage collection - time since last GC start: [20.0] / Phase[ETFTPhaseType::{}]"
        self.clock.tick(2)
        self.log(line.format("PlanningDeparture"))
        self.clock.tick(30)
        self.log(line.format("CombatDeparture"))

    def decide(self, stage, **hud):
        """The round's first full HUD read: live logs a decision point (the HUD, and the target it shows)."""
        self.clock.tick(2)
        self.mon.last_hud, self.mon._hud_at = HudState(stage=stage, **hud), self.clock()
        self.mon._write_decision(self.mon.last_hud, None)

    def write(self, stage, board, hp=100, standing=1, blank=False):
        """The client rewrites its end-of-game file while the HUD shows ``stage`` (None: no fresh HUD); the monitor
        sees it half a second later. ``board``: [(unit, star, items)]. -> the target shown after it."""
        from dataclasses import replace

        self.clock.tick(20)
        if stage:
            self.mon.last_hud, self.mon._hud_at = replace(self.mon.last_hud or HudState(), stage=stage), self.clock()
        else:
            self.mon._hud_at = self.clock() - 60.0
        self.put(board, hp, standing, blank)
        self.clock.tick(0.5)
        return self.publish()

    def put(self, board, hp=100, standing=1, blank=False):
        """The client rewrites its end-of-game file now, whether or not a monitor looks."""
        def player(puuid, name, health, place, units):
            return {"PUUID": puuid, "ffaStanding": -1 if blank else place, "health": -1 if blank else health, "riotIdGameName": name, "riotIdTagLine": "T",
                    "boardPieces": [] if blank else [{"championName": u, "starLevel": star, "itemNames": list(items)} for u, star, items in units]}

        players = [player(ME, "本人", hp, standing, board), player(OTHER, "对手甲", 90, 2, [(R[0], 2, ()), (R[1], 1, ())]),
                   player(THIRD, "对手乙", 80, 3, [(Q[0], 1, ())])]
        eog = {"gameId": self.game_id, "queueType": "NORMAL_TFT", "isRanked": False,
               "statsBlock": {"gameLengthSeconds": int(self.clock() - self.began), "setCoreName": "TFTSet19", "players": players}}
        self.src.write_text(json.dumps(eog, ensure_ascii=False), encoding="utf-8")
        os.utime(self.src, (self.clock(), self.clock()))

    def leave(self):
        self.clock.tick(5)
        self.log("TFT: [Client] TFTLobbySubsystem_1: Entering LobbyState[ETFTLobbyState::EndOfGameSummary]")
        self.mon.poll_games()


def units(*ids, star=1, items=()):
    return [(u, star, tuple(items)) for u in ids]


# the stage the HUD shows at the write (None: not fresh), my board in it, what I bought in the round before it
ROUNDS = [
    (None, units(P[0]), [P[0]]),  # 1-2
    ("1-3", units(P[0], P[1]), [P[1]]),
    ("2-1", units(P[0], P[1], Q[0]), [Q[0]]),
    (None, units(P[0], P[1], P[2]), [P[2]]),  # 2-2
    ("2-3", units(P[0], P[1], P[2]), []),
    ("3-2", units(P[0], P[1], P[2], Q[0]), []),
    ("3-3", units(Q[0], Q[1], Q[2], P[0]), [Q[1], Q[2]]),
    ("3-5", units(Q[0], Q[1], Q[2]) + units(Q[3], items=[IE]), [Q[3]]),
    ("4-1", units(Q[0], Q[1], Q[2]) + units(Q[3], star=2, items=[IE]), [Q[3], Q[3]]),
    ("4-5", units(Q[0], Q[1], Q[2]) + units(Q[3], star=2, items=[IE]), []),
]


def play(game, restart_before=None, pick_at="2-1", game_id=GAME):
    """The synthetic game: a 甲 board that turns to 乙 from 3-3, out at 5-1. -> what live showed (``LiveGame.publish``)
    before the first write and after each write. Between two writes the monitor publishes again (purchases, a pick):
    never a new target."""
    game.begin(game_id)
    shown = [game.publish()]  # in the game, nothing written yet
    shown.append(game.write(None, [], blank=True))  # the start-of-game write
    for i, (stage, board, bought) in enumerate(ROUNDS):
        if stage:
            game.decide(stage, gold=10 + i, level=3 + i // 2, hp=100 - 5 * i)
        game.buy(*bought)
        if stage == pick_at:
            game.mon.augment_pick("DA_AugOne")  # "I took this" on the panel
        assert game.publish()[0] == shown[-1][0]
        if restart_before is not None and stage == restart_before:
            game.mon = game.monitor()
            game.publish()
        shown.append(game.write(stage, board, hp=100 - 5 * i))
    game.decide("5-1", gold=3, level=8, hp=20)
    shown.append(game.write("5-1", ROUNDS[-1][1], hp=0, standing=4))  # out
    game.leave()
    return shown


def replay_of(game, game_id=GAME):
    rec = rg.load_recording(game_id, game.games_dir, game.timeline_dir)
    return rec, rg.replay_game(rec, game.d)


def replayed(builds):
    """The builds of a replay as ``LiveGame.publish`` reports a publish."""
    return [(b["target"]["key"], b["target"]["lead"], b["target"]["lead_gap"], b["target"]["why"], b["target"]["previous"],
             b["status"]["state"], b["target"]["held"]) for b in builds]


def test_the_replay_of_a_game_live_recorded_names_the_target_live_showed_after_every_write(tmp_path, monkeypatch):
    game = LiveGame(tmp_path, monkeypatch, data())
    live = play(game)
    rec, res = replay_of(game)
    builds, s = res["builds"], res["summary"]
    # before the first write and after each of the 12 writes: the same target, the same lead (to the third decimal), the
    # same reason for the last switch, the same line about the target
    assert replayed(builds) == live and len(live) == 13
    shown = [row[0] for row in live]
    assert s["errors"] == 0 and res["ledger_rebuilds"] is True and res["notes"] == [] and res["data_newer"] == []
    # every decision point of the timeline logged the target live showed: the replay names the same one at each
    assert res["live_shown"] == {"points": 9, "same": 9, "pinned": 0, "timing": [], "diff": []}
    # the record itself: the stages the writes carry, the rounds the two without one get, the final board, the placement
    assert [b["stage"] for b in builds] == [None, None, None, "1-3", "2-1", None, "2-3", "3-2", "3-3", "3-5", "4-1", "4-5", "5-1"]
    assert [(b["round"], b["inferred"]) for b in builds if b["inferred"]] == [("1-2", True), ("2-2", True)]
    # the start-of-game write is listed, without a board of mine and not as me being out (live shows the game, not "出局")
    assert [(b["write"], b["round"], b["board"], b["out"], b["health"]) for b in builds[:2]] == [(None, rg.START, [], False, None), (1, rg.START, [], False, None)]
    assert [b["out"] for b in builds[2:]] == [False] * 10 + [True]
    assert (res["writes"], res["staged_writes"], res["placement"], s["final"]["board"]) == (12, 9, 4, Q)
    # the HUD the replay hands over is the decision point's; the pick is known from the write after it
    assert (builds[7]["hud"], builds[5]["hud"]["stage"]) == ({"stage": "3-2", "level": 5, "gold": 15, "hp": 75, "source": "decision"}, None)
    assert [b["picks"] for b in builds[:5]] == [[], [], [], [], ["DA_AugOne"]] and all(b["picks"] == ["DA_AugOne"] for b in builds[4:])
    # what the game was: the strongest comp before any unit; before 3-1 one or two units of 甲 are not a 甲 board
    # (comps.UNITS_COUNT_FROM), so the best-scoring comp (乙, by the hold's two rounds) until three of 甲 are on it (2-3),
    # 乙 once the board had turned
    names = {key: name for key, name in ((b["target"]["key"], b["target"]["name"]) for b in builds)}
    assert [names[k] for k in shown] == (["丙系 · 丙4"] * 3 + ["乙系 · 乙4"] * 3 + ["甲系 · 甲4"] * 3 + ["乙系 · 乙4"] * 4)
    assert s["switch_count"] == sum(1 for a, b in zip(shown, shown[1:]) if a != b) == 3
    # early every comp is in play (the tier first, panel._values; the fixture's MetaTFT comps all rate alike): 甲 takes over by the hold's rounds
    assert [(w["round"], w["why"]) for w in s["switches"]] == [("1-3", "beaten"), ("2-3", "beaten"), ("3-5", "beaten")]
    cp = s["checkpoints"]
    assert (cp["3-2"]["name"], cp["3-2"]["shared"], cp["3-2"]["units"]) == ("甲系 · 甲4", 0, 4)  # none of 甲 was left at the end
    assert (cp["4-5"]["name"], cp["4-5"]["shared"], cp["4-5"]["units"], cp["4-5"]["exact"]) == ("乙系 · 乙4", 4, 4, True)
    assert s["final"]["closest"]["names"] == ["乙系 · 乙4"] and s["final"]["closest"]["shared"] == 4
    assert (s["playing"], s["gap12"]["n"], s["gap12_all"]["n"]) == (10, 10, 13)  # not before the first board, not once out
    # one voice: every page names with a control only the target and its alternatives, and locks three comps at most
    assert s["voice"]["named"]["outside_builds"] == 0 and max(s["voice"]["named"]["lockable_each"]) <= 3


@pytest.mark.parametrize("before", ["3-3", "3-5"])
def test_the_replay_follows_a_monitor_restarted_during_the_game(tmp_path, monkeypatch, before):
    """A restarted monitor has a new panel: its first target is the best comp of the write on disk, whatever was held
    before, and the next write is that panel's first judged round."""
    game = LiveGame(tmp_path, monkeypatch, data())
    live = play(game, restart_before=before)
    rec, res = replay_of(game)
    starts = [e["ts"] for e in rec.events if e["type"] == "session_start"]
    assert [ts > rec.snaps[0]["mtime"] for ts in starts] == [False, True]  # the monitor's start before the game, and the restart in it
    assert replayed(res["builds"]) == live
    assert res["live_shown"]["diff"] == [] and res["live_shown"]["same"] == res["live_shown"]["points"] == 9
    at = next(b for b in res["builds"] if b["stage"] == before)["target"]
    if before == "3-3":  # restarted on the 3-2 write (a 甲 board): 甲 again, and 3-3 is the first round it trails
        assert (at["name"], at["lead"], at["challenger_rounds"]) == ("甲系 · 甲4", "challenged", 1)
    else:  # restarted on the 3-3 write (the board had turned): 乙 is the new panel's first pick, not a switch after two rounds
        assert (at["name"], at["why"], at["previous"]) == ("乙系 · 乙4", None, None)
        # without the restart in the timeline the replay holds 甲 through the round, as an uninterrupted monitor would have
        rec.events = [e for e in rec.events if e["type"] != "session_start"]
        one = next(b for b in rg.replay(rec, game.d) if b["stage"] == "3-5")["target"]
        assert (one["name"], one["why"], one["previous"]) == ("乙系 · 乙4", "beaten", "甲系 · 甲4")


@pytest.mark.parametrize("more_writes", [True, False])
def test_a_write_made_while_live_was_closed_is_replayed_as_the_monitor_started_after_it_showed_it(tmp_path, monkeypatch, more_writes):
    """Live closed for a round: the write of that round is on disk when it starts again (``late``). The new
    monitor shows it on a new panel, with everything bought until then; the replay lists that publish. In stage 3 (from
    comps.UNITS_COUNT_FROM the board decides: 甲 is the target the late write finds held on the panel before it)."""
    game = LiveGame(tmp_path, monkeypatch, data())
    game.begin()
    live = [game.publish()]
    live.append(game.write(None, [], blank=True))
    game.decide("3-1", gold=4, level=3, hp=100)
    game.buy(P[0], P[1])
    live.append(game.write("3-1", units(P[0], P[1])))
    game.decide("3-2", gold=6, level=3, hp=100)
    game.buy(P[2])
    live.append(game.write("3-2", units(P[0], P[1], P[2])))
    game.clock.tick(30)  # live is closed here; the game goes on
    game.buy(Q[0], Q[1], Q[2])
    game.clock.tick(10)
    game.put(units(Q[0], Q[1], Q[2], P[0]))  # written with no monitor running
    game.clock.tick(5)
    game.buy(Q[3], Q[3], Q[3])  # bought after that write, before live is back
    game.clock.tick(20)
    game.mon, started = game.monitor(), game.clock()
    live.append(game.publish())  # the write it finds, on a new panel, with the log up to now
    if more_writes:
        game.decide("3-5", gold=8, level=4, hp=95)
        live.append(game.write("3-5", units(Q[0], Q[1], Q[2]) + units(Q[3], star=2)))
        game.decide("3-6", gold=8, level=4, hp=95)
        live.append(game.write("3-6", units(Q[0], Q[1], Q[2]) + units(Q[3], star=2)))
    game.leave()
    rec, res = replay_of(game)
    assert [s["late"] for s in rec.snaps] == [False, False, False, True] + [False, False] * more_writes
    assert replayed(res["builds"]) == live
    row = res["builds"][4]
    assert (row["write"], row["late"], row["stage"], row["seen_at"]) == (4, True, None, started) and started > row["mtime"]
    # the new panel's first pick: 乙 with the four 乙 units I hold by then, not 甲 held on from the round before
    assert (row["target"]["name"], row["target"]["held"], row["target"]["why"], row["target"]["previous"]) == ("乙系 · 乙4", 4, None, None)
    assert [b["late"] for b in res["builds"]] == [False] * 4 + [True] + [False, False] * more_writes
    assert res["notes"][0].startswith("第 4 次写入是 live 没开着的时候写的：那一行按 live 之后启动的那一刻算")
    # its round: 3-3 between the 3-2 and the 3-5 write; with no write after it nothing tells, and that is said
    assert res["builds"][4]["round"] == ("3-3" if more_writes else None)
    assert [note[:11] for note in res["notes"][1:]] == ([] if more_writes else ["1 次写入的回合不知道"])
    assert any("第 4 次写入是 live 没开着的时候写的" in line for line in rg.render_game(res, "G1", 0.05))
    # the timeline without that start (not kept, or logging was off): the row can only be built at the write's own
    # time, on the panel before it, which live never showed; the replay says so
    rec.events = [e for e in rec.events if e["type"] != "session_start"]
    blind = rg.replay_game(rec, game.d)
    old = blind["builds"][4]
    assert (old["seen_at"], old["target"]["name"], old["target"]["held"]) == (old["mtime"], "甲系 · 甲4", 3)
    assert replayed(blind["builds"])[:4] == live[:4] and replayed(blind["builds"])[4] != live[4]
    assert "时间线里又没有它之后、下一次写入之前的启动记录" in blind["notes"][0] and "第 4 次" in blind["notes"][0]


def test_a_game_live_was_started_in_the_middle_of_is_replayed_from_the_write_it_found(tmp_path, monkeypatch):
    game = LiveGame(tmp_path, monkeypatch, data())
    game.begin()
    game.clock.tick(40)
    game.put([], blank=True)  # nobody looks yet
    game.clock.tick(60)
    game.buy(P[0], P[1], P[2])
    game.clock.tick(20)
    game.put(units(P[0], P[1], P[2]))  # a 甲 board (three of its units: early, fewer would not be 甲 yet), the only write on disk when live starts
    game.clock.tick(5)
    game.buy(Q[0], Q[1], Q[2], Q[3], Q[3], Q[3])
    game.clock.tick(30)
    game.mon, started = game.monitor(), game.clock()
    live = [game.publish()]  # its first publish: that write and everything bought until now
    game.decide("2-1", gold=6, level=3, hp=100)
    live.append(game.write("2-1", units(P[0], P[1], Q[0])))
    game.leave()
    rec, res = replay_of(game)
    assert [s["late"] for s in rec.snaps] == [True, False]
    assert replayed(res["builds"]) == live and [b["kind"] for b in res["builds"]] == ["write", "write"]  # no build before the first write
    # the panel first sees the game with a write made: what was bought before it looked is not known to be on the bench
    # (no sale is logged); only my board counts, the 甲 one
    assert (res["builds"][0]["seen_at"], res["builds"][0]["target"]["name"], res["builds"][0]["target"]["held"]) == (started, "甲系 · 甲4", 3)
    assert len(res["notes"]) == 2 and res["notes"][0].startswith("live 是这局打到一半才开的") and res["notes"][1].startswith("第 1 次写入是 live 没开着的时候写的：")
    # which round that first write was of is not recorded, but it was before the 2-1 one: no number by round is left open
    assert res["builds"][0]["round"] is None and res["summary"]["rounds"] == {"unnamed": 1, "late_unknown": 0, "late_unknown_playing": 0}
    assert res["summary"]["checkpoints"] == {cp: None for cp in rg.CHECKPOINTS}  # the game ended at 2-1
    assert res["live_shown"] == {"points": 1, "same": 1, "pinned": 0, "timing": [], "diff": []}


def test_a_decision_point_logged_before_live_read_the_write_is_not_reported_as_a_difference(tmp_path, monkeypatch):
    """The loop logs a decision point in its look at the screen, then reads the end-of-game file: a point logged
    between a write and that read carries the target of the publish before the write. Where the write changed the
    target, that point names the replay's row before it: said as such, not as live and the replay disagreeing. In stage 3
    (from comps.UNITS_COUNT_FROM every shared unit counts: the target changes by the hold's rounds, which this needs)."""
    from dataclasses import replace

    game = LiveGame(tmp_path, monkeypatch, data())
    game.begin()
    live = [game.publish()]
    live.append(game.write(None, [], blank=True))
    game.decide("3-1", gold=4, level=3, hp=100)
    game.buy(P[0], P[1])
    live.append(game.write("3-1", units(P[0], P[1])))
    game.buy(Q[0], Q[1], Q[2], Q[3], Q[3], Q[3])
    for stage, following in (("3-2", "3-3"), ("3-3", "3-5"), ("3-5", "3-6")):
        game.clock.tick(20)
        game.mon.last_hud, game.mon._hud_at = replace(game.mon.last_hud, stage=stage), game.clock()
        game.put(units(Q[0], Q[1], Q[2]) + units(Q[3], star=2))
        game.clock.tick(0.3)  # the next look: the HUD already shows the following round, the file is not read yet
        game.mon._write_decision(replace(game.mon.last_hud, stage=following, gold=5, level=4, hp=100), None)
        game.mon.last_hud, game.mon._hud_at = replace(game.mon.last_hud, stage=stage), game.clock()
        game.clock.tick(0.3)
        live.append(game.publish())
    game.leave()
    rec, res = replay_of(game)
    assert replayed(res["builds"]) == live  # after every write the replay shows what live showed
    names = [b["target"]["name"] for b in res["builds"]]
    assert names[3:] == ["甲系 · 甲4", "乙系 · 乙4", "乙系 · 乙4"]  # the 3-3 write (the fourth) is the second round 甲 trailed: 乙 from there
    # the point logged 0.3 s after that write still carries 甲, the target before it (the points at 3-1 and after the 3-2
    # write agree; the one after the last write is past the recording's last write and not compared)
    assert res["live_shown"] == {"points": 3, "same": 2, "pinned": 0, "diff": [], "timing": [
        {"stage": "3-5", "write": 4, "after_s": 0.3, "live": "甲系 · 甲4", "replay": "乙系 · 乙4"}]}
    line = next(x for x in rg.render_game(res, "G1", 0.05) if x.startswith("和 live 当时显示的目标对照"))
    assert line == ("和 live 当时显示的目标对照：2/3 个决策点相同；1 个差一次写入（记在一次写入之后 2 秒内，live 多半还没看到那次写入，"
                    "记的是那之前的目标，和回放的上一行相同）：3-5 live「甲系 · 甲4」回放「乙系 · 乙4」")


def test_only_a_point_right_after_a_write_that_names_the_target_before_it_counts_as_timing():
    def build(write, seen_at, key):
        return {"kind": "write" if write else "start", "write": write, "seen_at": seen_at, "target": {"key": key, "name": key.upper(), "pinned": False}}

    def point(ts, stage, key):
        return {"ts": ts, "type": "decision", "stage": stage, "target": {"key": key, "name": key.upper(), "pinned": False}}

    builds = [build(None, None, "a"), build(1, 100.0, "a"), build(2, 200.0, "b"), build(3, 300.0, "c")]
    rec = rg.Recording(game_id="1", snaps=[], events=[
        point(150.0, "1-3", "a"),  # the same
        point(201.5, "2-1", "a"),  # 1.5 s after write 2, naming the target before it
        point(203.0, "2-1", "a"),  # 3 s after it: live had read the write by then
        point(301.0, "2-2", "a"),  # right after write 3, but not the target before it (that was b)
        point(302.0, "2-2", "z"),  # another comp altogether
    ])
    shown = rg.live_shown(rec, builds, within=2.0)
    assert (shown["points"], shown["same"], shown["pinned"]) == (5, 1, 0)
    assert shown["timing"] == [{"stage": "2-1", "write": 2, "after_s": 1.5, "live": "A", "replay": "B"}]
    assert shown["diff"] == [{"stage": "2-1", "live": "A", "replay": "B"}, {"stage": "2-2", "live": "A", "replay": "C"}, {"stage": "2-2", "live": "Z", "replay": "C"}]
    assert rg.live_shown(rec, builds)["timing"] == [] and len(rg.live_shown(rec, builds)["diff"]) == 4  # no window: every one a difference
    # a point right after the first write cannot be "the build before the first one"
    rec.events = [point(100.5, "1-2", "q")]
    assert rg.live_shown(rec, [build(1, 100.0, "a")], within=2.0) == {"points": 1, "same": 0, "pinned": 0, "timing": [], "diff": [{"stage": "1-2", "live": "Q", "replay": "A"}]}


def test_a_recording_with_only_the_writes_is_replayed_from_the_boards_and_says_what_is_missing(tmp_path):
    games_dir, _ = scripted_recording(tmp_path)
    for name in (f"{SG}.ledger.json", f"{SG}.augments.json", "index.jsonl"):
        (games_dir / name).unlink()
    rec = rg.load_recording(SG, games_dir, tmp_path / "no-timeline")
    assert len(rec.notes) == 3 and "账本" in rec.notes[0] and "名次未知" in rec.notes[1] and "决策点" in rec.notes[2]
    panel = ScriptedPanel()
    builds = rg.replay(rec, scripted_data(), panel_factory=lambda: panel)
    w3 = dict(zip(panel.writes, panel.seen))[3]
    assert w3.match["log"] is False and w3.match["ledger"] is None and w3.picks == []
    assert w3.holdings.ledger_counts == {} and w3.holdings.board_counts == {"a1": 1, "a2": 1}  # live's shop inference is not recorded: the board only
    assert (w3.hud.stage, w3.hud.level, w3.hud.hp) == ("1-3", None, 100) and panel.writes == [None, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]  # no restart known
    s = rg.measure(rec, builds, 0.05, scripted_data().candidates())
    assert s["final"]["board"] == ["c1", "c2"] and s["final"]["placement"] is None  # my board in the last write that has one
    assert rg.ledger_rebuilds(rec, {}) is None and rg.live_shown(rec, builds) is None and rg.edge_events(rec, builds, 2.0) == 0
    assert rg.load_recording(999, games_dir, None) is None and rg.recorded_games(games_dir) == [str(SG)]
    # a monitor started after the first write (the write is marked late) never published without one; with no start
    # of it in the timeline the write is built at its own time, and that is said
    rec.snaps[0]["late"] = True
    late = rg.replay(rec, scripted_data(), panel_factory=ScriptedPanel)
    assert [(b["write"], b["late"], b["seen_at"] == b["mtime"]) for b in late][:2] == [(1, True, True), (2, False, True)]
    notes = rg.late_notes(rec, late)
    assert len(notes) == 2 and "打到一半才开" in notes[0] and "第 1 次写入" in notes[1] and "不是 live 显示过的" in notes[1]
    assert rg.replay_game(rec, scripted_data(), panel_factory=ScriptedPanel)["notes"] == rec.notes + notes


def test_how_late_live_saw_a_write_comes_from_the_looks_the_timeline_timed(tmp_path):
    """A purchase logged right after a write may have counted for that write in live: the loop reads the end-of-game
    file after its look at the screen and rests an interval, so it sees a write up to the interval plus a look and a
    publish late. The window is the game's own: the longest look and publish its "perf" records hold."""
    assert rg.PERF_EVERY_S == live_mod.PERF_EVERY_S
    games_dir, timeline_dir = scripted_recording(tmp_path)

    def perf(ts, tick_ms, publish_ms):
        return {"ts": ts, "type": "perf", "tick": {"n": 290, "avg_ms": 400.0, "max_ms": tick_ms}, "republish": {"n": 290, "avg_ms": 20.0, "max_ms": publish_ms}}

    rows = [perf(write_time(1) - 5, 9000.0, 900.0),  # sums up the five minutes before the game: not its looks
            perf(write_time(3), 1109.6, 141.8), perf(write_time(8), 4318.2, 135.3),
            perf(write_time(10) + rg.PERF_EVERY_S - 1, 2.0, 80.0),  # the last minutes of the game are in the record after it
            perf(write_time(10) + rg.PERF_EVERY_S + 1, 9000.0, 900.0),  # after the game
            {"ts": write_time(5), "type": "perf", "tick": {"n": 0}, "republish": {"n": 0}}]  # nothing timed: no max
    with open(timeline_dir / "live-20270101-000000.jsonl", "a", encoding="utf-8") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in rows))
    rec = rg.load_recording(SG, games_dir, timeline_dir)
    assert [e["ts"] for e in rec.perf] == [write_time(3), write_time(5), write_time(8), write_time(10) + rg.PERF_EVERY_S - 1]
    # 1 s interval + (4318.2 ms look + 141.8 ms publish, rounded up to 0.1 s)
    assert rg.look_delay(rec, copy.deepcopy(DEFAULTS)) == {"seconds": 5.5, "interval_s": 1.0, "look_s": 4.5, "measured": True}
    panels = []

    def factory():
        panels.append(ScriptedPanel())
        return panels[-1]

    game = rg.replay_game(rec, scripted_data(), panel_factory=factory)
    # the purchase 5 s after write 2, the one 0.4 s after write 3 and the star-up 5 s after write 5 are inside 5.5 s
    assert game["edge"] == {"events": 3, "within_s": 5.5, "interval_s": 1.0, "look_s": 4.5, "measured": True, "differs": 0}
    counted = dict(zip(panels[-2].writes, panels[-2].seen))  # the replay that counts them for the write they follow
    assert counted[2].holdings.ledger_counts == {"a1": 1} and counted[5].holdings.ledger_counts == {"a1": 3, "a2": 1}
    assert ("注意：写入后 5.5 秒内的买入 / 升星 3 条（live 最多晚这么久看到一次写入：循环间隔 1 秒 + 这一局时间线里最长的一轮看屏和发布 4.5 秒；"
            "这些 live 可能已算进那一回合，回放算在下一回合）；把它们算进那一回合再放一遍，目标一样") in rg.render_game(game, "G1", 0.05)
    # another interval in the config, and a recording without timing
    cfg = copy.deepcopy(DEFAULTS)
    cfg["capture"]["interval_s"] = 0.5
    assert rg.look_delay(rec, cfg)["seconds"] == 5.0
    rec.perf = []
    assert rg.look_delay(rec, cfg) == {"seconds": 1.0, "interval_s": 0.5, "look_s": None, "measured": False}


def test_a_damaged_recording_is_replayed_from_what_can_be_read_and_says_what_was_left_out(tmp_path):
    games_dir, timeline_dir = scripted_recording(tmp_path)
    ledger_path, snaps_path = games_dir / f"{SG}.ledger.json", games_dir / f"{SG}.snapshots.jsonl"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    whole = [dict(e) for e in ledger["events"]]
    ledger["events"] += [{"ts": write_time(2) + 6, "kind": "purchase"},  # no unit
                         {"kind": "star_up", "unit": "a1", "star": 2},  # no time
                         "not an event", {"ts": write_time(2) + 7, "kind": "ui"}]  # no screen
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
    with open(snaps_path, "a", encoding="utf-8") as fh:
        fh.write('{"game_id": 7002, "write": 11, "mti\n\n')  # a line cut short, and an empty one
    rec = rg.load_recording(SG, games_dir, timeline_dir)
    assert rec.ledger["events"] == whole and len(rec.snaps) == 10
    assert rec.notes == ["snapshots.jsonl 里有 1 行读不了，已跳过：少了这几次写入，之后的目标可能和 live 不同",
                         "账本里有 4 条事件缺字段（时间、种类或棋子名），已跳过：买入和升星可能少算"]
    game = rg.replay_game(rec, scripted_data(), panel_factory=ScriptedPanel)
    assert (game["summary"]["errors"], game["summary"]["switch_count"], game["ledger_rebuilds"]) == (0, 4, True)
    assert sum(1 for line in rg.render_game(game, "G1", 0.05) if line.startswith("注意：账本里有 4 条事件缺字段")) == 1
    # a ledger and a picks file cut short are there but cannot be read: said as that, not as "no ledger"
    ledger_path.write_text(ledger_path.read_text(encoding="utf-8")[:200], encoding="utf-8")
    (games_dir / f"{SG}.augments.json").write_text('{"game_id": 70', encoding="utf-8")
    rec = rg.load_recording(SG, games_dir, timeline_dir)
    assert rec.ledger is None and rec.augments is None
    assert [note.split("（")[0] for note in rec.notes] == ["snapshots.jsonl 里有 1 行读不了，已跳过：少了这几次写入，之后的目标可能和 live 不同",
                                                           "账本读不了", "海克斯记录读不了"]
    builds = rg.replay(rec, scripted_data(), panel_factory=ScriptedPanel)
    assert len(builds) == 11 and all(b["picks"] == [] for b in builds)
    ledger_path.unlink()
    assert "没有账本（ledger.json）：只按场上棋子算持有" in rg.load_recording(SG, games_dir, timeline_dir).notes


def test_a_game_that_cannot_be_replayed_is_named_and_the_other_games_keep_their_numbers(tmp_path, monkeypatch, capsys):
    game = LiveGame(tmp_path, monkeypatch, data())
    play(game)
    second = play(game, game_id=GAME + 1, pick_at=None)
    dirs = ["--games-dir", str(game.games_dir), "--timeline-dir", str(game.timeline_dir)]
    path = game.games_dir / f"{GAME}.snapshots.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for player in rows[3]["players"]:
        player["units"] = ["DA_P1"]  # not unit records: the game's state cannot be made of this write
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    code, out, _ = command(monkeypatch, capsys, "all", "--json", *dirs)
    result = json.loads(out)
    assert code == 1 and [g["game_id"] for g in result["games"]] == [str(GAME + 1)] and replayed(result["games"][0]["builds"]) == second
    assert [f["game_id"] for f in result["failed"]] == [str(GAME)] and result["failed"][0]["error"] and result["total"]["games"] == 1
    code, out, _ = command(monkeypatch, capsys, "all", *dirs)
    assert code == 1 and "回放不了的对局 1 局" in out and f"\n  G1　{GAME}：" in out and f"== G2　{GAME + 1}　" in out and "Traceback" not in out


def test_a_game_older_than_the_comp_data_on_disk_says_so(tmp_path):
    """The recording has no comp data: the replay runs on today's. A bundle fetched after the game began is not the
    one live scored with."""
    games_dir, timeline_dir = scripted_recording(tmp_path)
    rec, d = rg.load_recording(SG, games_dir, timeline_dir), scripted_data()
    d.bundle, d.blitz = {"fetched_at": write_time(1) - 10, "comps": []}, {"fetched_at": write_time(4), "comps": []}
    assert rg.data_newer(rec, d) == ["Blitz"]  # MetaTFT's was fetched before the first write: the file live had
    game = rg.replay_game(rec, d, panel_factory=ScriptedPanel)
    assert game["data_newer"] == ["Blitz"] and rg.totals([game, game])["data_newer"] == 2
    assert any("Blitz 的数据包是这局开打之后才取的" in line for line in rg.render_game(game, "G1", 0.05))
    assert any("2/2 局的数据包是开打之后才取的" in line for line in rg.render_summary([game, game], ["G1", "G2"], rg.totals([game, game]), 0.05))
    assert rg.data_newer(rec, scripted_data()) == []  # no bundle at all: nothing to be newer


# ------------------------------------------------------------------ the text and the command


def scripted_result(root, n=1):
    game, _ = scripted_game(root)
    games = [game] * n
    return {"data": rg.data_identity(scripted_data()), "plan": [], "games": games, "total": rg.totals(games)}


def test_one_game_prints_its_rounds_and_its_numbers(tmp_path):
    lines = rg.render(scripted_result(tmp_path))
    text = "\n".join(lines)
    row = next(line for line in lines if line.lstrip().startswith("9 "))
    assert row.split() == ["9", "4-2", "40", "丙", "←", "换（连续落后）", "2/4", "0.300", "0.300", "没说"]
    assert next(line for line in lines if line.lstrip().startswith("3 ")).split()[-1] == "没说"  # the stand-in panel's page has no line about the target
    assert "目标序列：开局 开局强 → 1-2~ 甲（没有共同棋子） → 3-3~ 甲（连续落后） → 4-1 乙（连续落后） → 4-2 丙（连续落后）" in text
    assert "切换 4 次（4-1 起 2 次；含开局没有棋子时按强度给的那套让位 1 次；其中 1 次是同名阵容换数据源）" in text
    assert "目标的棋子在终局场上的个数：3-2 甲 0/4；4-1 乙 2/4；4-5 丙 3/4（用4-2）" in text
    assert "终局场上 5 个棋子，和它相同最多的阵容：丙（3 个）；4-2 第一次成为目标（那时血量 40）" in text
    assert "一二名分差（有棋盘、未出局的 8 次构建）：中位 0.035，5/8 次小于门槛 0.05；目标和头号对手差不到门槛的 5/8 次，目标落后的 2/8 次" in text
    assert "目标一个你的棋子都没有（场上和本局买过的都算）：1/8 次；4-1 起目标够不着你的装备（装备不算进它的分数）：1 次" in text
    assert "次要口径（只在带阶段的写入上判，live 不是这样）：构建 7 次，切换 2 次（4-1 起 2 次），和上面同一次写入目标不同的 1/7 次" in text
    assert "和 live 当时显示的目标对照：1/2 个决策点相同，另有 1 个当时锁定 / 置顶了阵容；不同：4-2 live「当时的」回放「乙」" in text
    assert ("注意：写入后 2 秒内的买入 / 升星 1 条（live 最多晚大约这么久看到一次写入：循环间隔 1 秒的两倍，时间线里没有这一局的耗时记录；"
            "这些 live 可能已算进那一回合，回放算在下一回合）；把它们算进那一回合再放一遍，目标一样") in text
    assert "没有 MetaTFT 数据包" in lines[0] and "换目标：落后 0.05 分、连续 2 回合" in lines[0]  # which data and settings the numbers are for
    assert "[录像里没有] vision" in text and "汇总" not in text  # where the inputs came from; one game: no summary table
    assert "本人" not in text and "对手甲" not in text  # no player names


def stageless(root, keep=()):
    """The scripted game replayed with the stage taken off its writes (the HUD's stage was not read), except the
    writes in ``keep``."""
    games_dir, timeline_dir = scripted_recording(root)
    path = games_dir / f"{SG}.snapshots.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    path.write_text("".join(json.dumps(row if row["write"] in keep else dict(row, stage=None), ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return rg.replay_game(rg.load_recording(SG, games_dir, timeline_dir), scripted_data(), panel_factory=ScriptedPanel)


def test_a_game_whose_writes_carry_no_stage_says_the_round_is_unknown_not_that_the_game_ended_before_it(tmp_path):
    """The stage not read all game (a client update moved the label): the game went to stage 5, but which write was
    3-2 or 4-1 is not known. That is what the numbers by round say, not "the game did not get there" or "0 from 4-1 on"."""
    game = stageless(tmp_path / "none")
    s = game["summary"]
    assert (game["writes"], game["staged_writes"]) == (10, 0)
    assert [b["round"] for b in game["builds"]] == [rg.START, rg.START] + [None] * 9
    assert s["rounds"] == {"unnamed": 9, "late_unknown": 9, "late_unknown_playing": 8}
    assert s["checkpoints"] == {cp: {"unknown": True} for cp in rg.CHECKPOINTS}
    # the four switches are there; none is known to be before or from 4-1 on
    assert (s["switch_count"], s["switch_late"], s["switch_late_unknown"]) == (4, 0, 4) and [w["late"] for w in s["switches"]] == [None] * 4
    assert s["target"]["out_of_reach"] == 0  # write 9's target is out of my items' reach, in a round nobody knows
    assert game["notes"] == ["9 次写入的回合不知道（写入时没读到阶段，前后的回合也补不出来）：按回合算的数（3-2 / 4-1 / 4-5 的目标、「4-1 起」）只算回合已知的，"
                             "算不出的写「回合未知」"]
    text = "\n".join(rg.render_game(game, "G1", 0.05))
    assert "注意：9 次写入的回合不知道" in text and "没打到" not in text
    assert "切换 4 次（4-1 起 0 次，另有 4 次回合未知；含开局没有棋子时按强度给的那套让位 1 次；其中 1 次是同名阵容换数据源）" in text
    assert "目标的棋子在终局场上的个数：3-2 回合未知；4-1 回合未知；4-5 回合未知" in text
    assert "4-1 起目标够不着你的装备（装备不算进它的分数）：0 次（另有 8 次构建回合未知，没算在内）" in text
    # the numbers that do not go by round are the game's as before
    assert s["gap12"] == {"n": 8, "median": 0.035, "below": 5, "min": 0.01, "max": 0.3}
    # in the summary table too, and the games whose checkpoint is not known are not counted as having one
    total = rg.totals([game, game])
    table = rg.render_summary([game, game], ["G1", "G2"], total, 0.05)
    assert table[2].split()[3:8] == ["5", "11", "4（0，4未知）", "回合未知", "回合未知"] and table[4].split()[4] == "8（0，8未知）"
    assert total["checkpoint_half"] == {cp: {"games": 0, "of": 0} for cp in rg.CHECKPOINTS} and total["checkpoint_unknown"] == {cp: 2 for cp in rg.CHECKPOINTS}
    assert ("注意：18 次写入的回合不知道（写入时没读到阶段，前后的回合也补不出来）：「4-1 起」的数只算了回合已知的构建（16 次有棋盘的构建没算在内）；"
            "打没打到不知道的：3-2 2 局，4-1 2 局，4-5 2 局") in table

    # the stage read up to 3-5 and not after: 3-2 is known, 4-1 and 4-5 are not; the switches before 3-5 are not "from 4-1 on"
    game = stageless(tmp_path / "early", keep=(3, 4, 6))
    s = game["summary"]
    assert [b["round"] for b in game["builds"]] == [rg.START, rg.START, "1-2", "1-3", "3-2", "3-3", "3-5", None, None, None, None]
    assert s["checkpoints"]["3-2"]["exact"] and s["checkpoints"]["4-1"] == {"unknown": True} == s["checkpoints"]["4-5"]
    assert [w["late"] for w in s["switches"]] == [False, False, None, None] and (s["switch_late"], s["switch_late_unknown"]) == (0, 2)
    assert s["rounds"] == {"unnamed": 4, "late_unknown": 4, "late_unknown_playing": 3}
    line = next(x for x in rg.render_game(game, "G1", 0.05) if x.startswith("目标的棋子在终局场上的个数"))
    assert line == "目标的棋子在终局场上的个数：3-2 甲 0/4；4-1 回合未知；4-5 回合未知"

    # a stage read again later settles how far the game went: 4-1 is between the unnamed writes and the 4-2 one (the write
    # before 4-2 stands in, named by its number), the switch at the first of them may be before or from 4-1 on, and the
    # game ended at 5-1 with nothing after: nothing is "unknown" about 4-5
    game = stageless(tmp_path / "middle", keep=(3, 4, 6, 9, 10))
    s = game["summary"]
    assert [b["round"] for b in game["builds"]][6:] == ["3-5", None, None, "4-2", "5-1"]
    assert (s["checkpoints"]["4-1"]["round"], s["checkpoints"]["4-1"]["exact"], s["checkpoints"]["4-5"]["round"]) == ("第8次写入", False, "4-2")
    assert [w["late"] for w in s["switches"]] == [False, False, None, True] and (s["switch_late"], s["switch_late_unknown"]) == (1, 1)
    assert s["target"]["out_of_reach"] == 1 and s["rounds"] == {"unnamed": 2, "late_unknown": 2, "late_unknown_playing": 2}
    # a game that ended before a checkpoint with every round known still says so
    assert rg._share(None) == "没打到" and rg._share({"unknown": True}) == "回合未知"


def test_several_games_print_a_summary_row_each_and_a_total(tmp_path):
    result = scripted_result(tmp_path, n=2)
    lines = rg.render(result, inputs=False)
    table = lines[lines.index("== 汇总（live 的判法：开局一次 + 每次写入一次）==") + 1:]
    assert table[0].split() == ["局", "开始", "名次", "构建", "切换（4-1起）", "3-2目标在终局", "4-1目标在终局", "4-5目标在终局", "分差中位", "分差<0.05",
                                "点名在外", "次要口径切换"]
    assert table[1].split()[0] == "G1" and table[1].split()[3:] == ["5", "11", "4（2）", "0/4", "2/4", "3/4（用4-2）", "0.035", "5/8", "0/8", "2（2）"]
    assert table[3].split() == ["合计", "-", "-", "22", "8（4）", "-", "-", "-", "0.035", "10/16", "0/16", "4（4）"]
    assert table[4] == "目标的棋子过半在终局场上的局数：3-2 0/2，4-1 0/2，4-5 2/2"
    assert table[5] == ("切换合计 8 次里，2 次是开局没有棋子时按强度给的那套让位；分差和领先只算有棋盘、未出局的 16 次构建"
                        "（全部 22 次构建里分差<0.05 的是 10/20）")
    assert table[6] == "目标和头号对手差不到门槛 0.05 的构建：10/16；目标落后的：4/16"
    assert table[7] == "目标一个你的棋子都没有的构建：2/16；4-1 起目标够不着你的装备的构建：2"
    assert table[8].endswith("构建 14 次，切换 4 次，分差<0.05 的 6/12（连出局后的构建一起算 6/12）；和 live 判法同一次写入目标不同的 2/14 次")
    assert not any(line.startswith("写入  回合") for line in lines)  # the round tables only on request
    assert sum(1 for line in rg.render(result, rounds=True, inputs=False) if line.startswith("写入  回合")) == 2
    assert result["total"]["checkpoint_half"] == {"3-2": {"games": 0, "of": 2}, "4-1": {"games": 0, "of": 2}, "4-5": {"games": 2, "of": 2}}


def command(monkeypatch, capsys, *argv, on_disk=False):
    """``python -m cloudpeak replaygame ...`` on the synthetic set (``on_disk``: its comp data read from files, not
    handed over). -> (exit code, stdout, stderr)."""
    monkeypatch.setattr(cli, "load_config", lambda: copy.deepcopy(DEFAULTS))
    monkeypatch.setattr(cli, "_require_setdata", lambda key: setdata())
    if not on_disk:
        monkeypatch.setattr(rg, "load_data", lambda cfg, sd, ext_dir=None: data(cfg))
    code = 0
    try:
        cli.main(["replaygame", *argv])
    except SystemExit as exc:
        code = exc.code
    out = capsys.readouterr()
    return code, out.out, out.err


def test_the_command_replays_the_last_game_all_games_or_the_ones_named(tmp_path, monkeypatch, capsys):
    game = LiveGame(tmp_path, monkeypatch, data())
    first = play(game)
    second = play(game, game_id=GAME + 1, pick_at=None)  # the same monitor's next game
    dirs = ["--games-dir", str(game.games_dir), "--timeline-dir", str(game.timeline_dir)]
    # no game named: the last one, with its round table. It is G2, the folder's second game, alone as among all
    code, out, _ = command(monkeypatch, capsys, *dirs)
    assert code == 0 and f"== G2　{GAME + 1}　" in out and str(GAME) + "　" not in out and "写入  回合  血量  目标" in out
    assert command(monkeypatch, capsys, "last", *dirs)[1] == out and command(monkeypatch, capsys, str(GAME + 1), *dirs)[1] == out
    seq = next((ln for ln in out.splitlines() if ln.startswith("目标序列：")), None)
    assert seq == "目标序列：开局 丙系 · 丙4 → 1-3 乙系 · 乙4（连续落后） → 2-3 甲系 · 甲4（连续落后） → 3-5 乙系 · 乙4（连续落后）"
    assert "和 live 当时显示的目标对照：9/9 个决策点相同" in out and "回放给面板的输入（和 live 的差别）：" in out
    assert "本人" not in out and "对手甲" not in out and "对手乙" not in out  # no player names
    # all: both games and the summary; the second game of a monitor replays like its first (a new panel per game)
    code, out, err = command(monkeypatch, capsys, "all", *dirs)
    assert code == 0 and "== 汇总" in out and f"== G1　{GAME}　" in out and f"== G2　{GAME + 1}　" in out and "合计" in out and "写入  回合" not in out
    assert "回放 G1（1/2）" in err and "回放 G2（2/2）" in err  # which game it is on goes to stderr
    code, out, _ = command(monkeypatch, capsys, "all", "--json", *dirs)
    result = json.loads(out)
    assert code == 0 and [(g["label"], g["game_id"]) for g in result["games"]] == [("G1", str(GAME)), ("G2", str(GAME + 1))]
    assert [replayed(g["builds"]) for g in result["games"]] == [first, second] and result["failed"] == []
    assert result["total"]["switch_count"] == 6 and result["total"]["errors"] == 0 and set(result["inputs"]) == set(rg.INPUTS)  # 3 a game
    assert result["data"]["metatft"]["comps"] == 3 and result["data"]["blitz"] is None
    assert "本人" not in out and "对手甲" not in out and "对手乙" not in out
    # one game by its id; a pinned comp is the target all game
    code, out, _ = command(monkeypatch, capsys, str(GAME), "--plan", "p", "--json", *dirs)
    result = json.loads(out)
    pinned = result["games"][0]
    assert code == 0 and pinned["summary"]["switch_count"] == 0 and {b["target"]["key"] for b in pinned["builds"]} == {"metatft:p"}
    assert result["plan"] == ["p"] and "--plan 给的 p" in result["inputs"]["plan"]["text"]
    # ... by its key or locked too, and the text says which plan the replay ran on, in its first lines and in the inputs
    for plan in ("metatft:q", "lock:metatft:q"):
        code, out, _ = command(monkeypatch, capsys, str(GAME), "--plan", plan, *dirs)
        assert code == 0 and f"置顶 / 锁定：{plan}" in out and "切换 0 次" in out
        assert f"[录像里没有] plan：--plan 给的 {plan}，整局都按它置顶 / 锁定" in out and "plan：空（不置顶、不锁定）" not in out
    # a comp no source has: said, exit 1 (the panel would pass over it and the output would be the unpinned replay's)
    for plan in ("nonsense", "lock:metatft:nonsense"):
        code, out, err = command(monkeypatch, capsys, str(GAME), "--plan", "p", "--plan", plan, *dirs)
        assert code == 1 and out == "" and f"--plan 给的阵容在这份数据里找不到：{plan}。" in err
    assert rg.plan_unknown(data(), ["p", "metatft:q", "lock:r", "x", "lock:blitz:y"]) == ["x", "lock:blitz:y"]
    # a game that is not recorded, and a folder without games: said, exit 1
    code, _, err = command(monkeypatch, capsys, "123", *dirs)
    assert code == 1 and "没有这几局的逐回合记录：123" in err and str(GAME) in err
    code, _, err = command(monkeypatch, capsys, "--games-dir", str(tmp_path / "none"))
    assert code == 1 and "没有带逐回合记录的对局" in err
    # all or last next to anything else: which games is unclear, said as that (not "no record of the game all")
    for words in (("all", str(GAME)), ("last", "last"), (str(GAME), "last"), ("all", "last")):
        code, out, err = command(monkeypatch, capsys, *words, *dirs)
        assert code == 1 and out == "" and "all、last 和对局 id 不能一起给" in err and "没有这几局" not in err and str(GAME + 1) in err


def test_the_comp_data_can_come_from_a_kept_copy_of_data_ext(tmp_path, monkeypatch, capsys):
    """data/ext is rewritten by every sync; a copy of it keeps a replay's numbers reproducible."""
    kept = tmp_path / "kept"
    (kept / "metatft").mkdir(parents=True)
    (kept / "metatft" / "bundle-19.json").write_text(json.dumps(bundle()), encoding="utf-8")
    d = rg.load_data(copy.deepcopy(DEFAULTS), setdata(), kept)
    assert [c["id"] for c in d.bundle["comps"]] == ["p", "q", "r"] and d.blitz is None and d.guides is None and d.blitz_raw == {}
    assert rg.data_identity(d)["ext_dir"] == str(kept) and f"阵容数据读自 {kept}" in rg.render_data(rg.data_identity(d))
    game = LiveGame(tmp_path, monkeypatch, data())
    live = play(game)
    dirs = ["--games-dir", str(game.games_dir), "--timeline-dir", str(game.timeline_dir)]
    code, out, _ = command(monkeypatch, capsys, "--ext-dir", str(kept), "--json", *dirs, on_disk=True)
    result = json.loads(out)
    assert code == 0 and result["data"]["ext_dir"] == str(kept) and replayed(result["games"][0]["builds"]) == live
    code, _, err = command(monkeypatch, capsys, "--ext-dir", str(tmp_path / "empty"), *dirs, on_disk=True)
    assert code == 1 and "里没有阵容数据" in err and "bundle-19.json" in err


def test_a_build_that_raised_makes_the_command_exit_1(tmp_path, monkeypatch, capsys):
    import cloudpeak.pool as pool

    game = LiveGame(tmp_path, monkeypatch, data())
    play(game)
    monkeypatch.setattr(pool, "pool_state", lambda *a, **k: 1 / 0)
    code, out, _ = command(monkeypatch, capsys, "--games-dir", str(game.games_dir), "--timeline-dir", str(game.timeline_dir))
    assert code == 1 and "报错 13 处" in out  # the numbers are printed, but not as a clean run


# ------------------------------------------------------------------ what the screen said, counted


def vbuild(key, clock, why=None, gap=0.2, held=True, carry="c", ahead=(), named=(), alts=(), on_board=3, said=False, state=None, **j):
    """One build as ``_read_build`` leaves it, for ``voice_measure``: the target ``key`` judged at round ``clock``."""
    return {"kind": "write", "round": clock, "inferred": False, "board": [{"id": "u"}], "out": False, "round_source": j.pop("source", "hud"),
            "target": {"key": key, "why": why, "lead_gap": gap, "commit": {"held": held}, "alts": list(alts), "on_board": on_board,
                       "items_better": j.pop("better", 0), "pinned": False},
            "status": {"state": state, "standing": None, "said": said}, "named": [{"key": k, "block": b, "lock": lock} for k, b, lock in named],
            "judged": {"clock": ["stage", clock], "carry": carry, "ahead": list(ahead), "trailed": j.pop("trailed", 0), "off_board": j.pop("off", 0),
                       "maybe": j.pop("maybe", 0), "reach": j.pop("reach", True)}}


def test_the_voice_measure_counts_what_was_said_and_what_it_was_judged_from():
    start = dict(vbuild("x", "1-1"), kind="start", board=[])
    builds = [
        start,
        vbuild("a", "1-2", why="no_units", held=False, on_board=1, source=None),  # the opening pick gave way
        vbuild("a", "2-1", held=False, ahead=["b"], gap=-0.1, said=True, on_board=1, off=12, maybe=2),
        vbuild("b", "2-2", why="beaten", carry="d", gap=0.01, state="switched", said=True),  # b led the round before too: proven
        vbuild("b", "2-2", carry="d", gap=0.01),  # the round's second build: not a judged round
        vbuild("c", "4-1", why="beaten", carry="d", ahead=["z"], trailed=2, named=[("c", "card", True), ("q", "items", True), ("r", "fast9", False)],
               alts=["k"], on_board=2, reach=False, better=1),  # c was not ahead at 2-2: it led for one round
        vbuild("e", "4-2", why="beaten", carry="e", source="log"),
    ]
    late = [False, False, False, False, False, True, True]
    v = rg.voice_measure(builds, 0.05, 2, late)
    assert v["playing"] == 6
    assert v["kinds"] == {"opening": 1, "open": 1, "variant": 1, "direction": 1} and v["kinds_late"] == {"opening": 0, "open": 0, "variant": 1, "direction": 1}
    assert v["heir"] == {"beaten": 3, "unproven": 2, "unknown": 0}  # c and e were not a margin above the target a round earlier
    # c's build: two rounds trailed by the hold's count, no comp above it in both by the scores
    assert v["waiting"] == 0 and v["trailed_only"] == 1
    assert v["states"]["1-2"] == {"没说": 2, "说了": 1, "switched": 1} and v["states"]["4+"] == {"没说": 2}
    assert v["near"] == {"n": 2, "silent": 1} and v["changed"] == {"n": 4, "unsaid": 3}
    assert v["named"]["outside_builds"] == 1 and v["named"]["rows"] == {"items": 1, "fast9": 1} and max(v["named"]["lockable_each"]) == 2
    assert v["holdings"]["over_bench"] == 1 and v["holdings"]["maybe_ge_board"] == 1 and len(v["holdings"]["off_board_each"]) == 6
    assert v["late"] == {"n": 2, "under3": 1, "out_of_reach": 1}
    assert v["round_source"] == {"hud": 4, "log": 1, "none": 1} and v["items_better"] == {"builds": 1}
    both = rg.merge_voice([v, v])
    assert both["playing"] == 12 and both["named"]["rows"] == {"items": 2, "fast9": 2} and len(both["named"]["lockable_each"]) == 12
    text = "\n".join(rg.render_voice(both, 0.05, 2))
    assert "离开没成形的目标 2" in text and "没有高出旧目标一个门槛（0.05）的 4 次" in text and "2/12 次构建（items 2 行、fast9 2 行）" in text
    assert "超过 9 个（备战席格数）的构建 2/12" in text and "HUD 8 次 · 日志 2 次 · 没有 2 次" in text


def test_the_waiting_count_reads_each_judged_rounds_scores_not_the_holds_own_counts():
    """``waiting``: builds whose target a comp was a margin above in ``rounds`` judged rounds in a row, by the scores
    (``judged.ahead`` at each round's first build), still the target. Read from the hold's own counts (``judged.led``)
    it was 0 by construction: a hold that stopped taking over could not show there."""
    builds = [vbuild("t", "3-1"), vbuild("t", "3-2", ahead=["z"]), vbuild("t", "3-2", ahead=[]),  # a second build of 3-2: one round
              vbuild("t", "3-3", ahead=["z", "y"]), vbuild("t", "3-5", ahead=["y"]),
              vbuild("u", "3-6", why="beaten", ahead=["y"]), vbuild("u", "3-7", ahead=["x"])]  # a new target: counted afresh
    for b in builds:
        b["judged"]["led"] = 0  # what a hold that stopped counting would say
    v = rg.voice_measure(builds, 0.05, 2, [False] * len(builds))
    assert v["waiting"] == 2  # 3-3 (z: 3-2 and 3-3) and 3-5 (y: 3-3 and 3-5); u at 3-6 and 3-7: once each


def test_a_replayed_game_carries_the_voice_measure_and_the_real_panel_feeds_it(tmp_path, monkeypatch):
    game, _ = scripted_game(tmp_path / "scripted")
    assert game["summary"]["voice"]["playing"] == 8 and game["builds"][2]["judged"] is None  # the stand-in panel keeps nothing of a build
    (tmp_path / "live").mkdir()
    live = LiveGame(tmp_path / "live", monkeypatch, data())
    live.begin()
    live.write(None, [], blank=True)
    live.buy(*P[:3])
    live.write("3-1", units(*P[:3]))  # from 3-1 (comps.UNITS_COUNT_FROM) the board decides: 甲 at once
    live.leave()
    b = replay_of(live)[1]["builds"][-1]
    assert b["judged"]["clock"] == ["stage", "3-1"] and b["judged"]["carry"] and b["judged"]["off_board"] == 0
    assert b["target"]["commit"]["held"] and b["target"]["commit"]["by"] == "board" and b["round_source"] == "hud"
    # the opening pick gave way to 甲 at this write: the line says so (and 甲 leads clearly: nothing more)
    assert {n["block"] for n in b["named"]} >= {"card"} and b["status"] == {"state": "switched", "standing": "clear", "said": True}


# ------------------------------------------------------------------ the round of a write without a stage


def test_a_write_without_a_stage_takes_its_round_from_the_fights_the_log_saw_end(tmp_path, monkeypatch):
    """A write the HUD's stage was not read for (a tooltip over the gold box, the level label missing): the round
    clock fell back to the write's number and the missing-carry discount, the item weight and the reach rule had no
    stage (20 of 124 writes of four real games of 2026-11-26). The client log's fights give it its round."""
    game = LiveGame(tmp_path, monkeypatch, data())
    game.begin()
    game.write(None, [], blank=True)  # the start-of-game write: no fight has ended, no round
    assert game.mon.hub.snapshot()[1]["match"]["last_write"]["round"] is None
    game.buy(*P[:3])
    for _ in range(15):  # 1-2 to 3-7: the next planning round is 4-1
        game.fight()
    game.write(None, units(*P[:3]))
    state = game.mon.hub.snapshot()[1]
    assert (state["match"]["last_write"]["stage"], state["match"]["last_write"]["round"], state["match"]["last_write"]["round_source"]) == (None, "4-1", "log")
    assert game.mon.panel.last["clock"] == ("stage", "4-1")  # one round of the hold, as a write with the stage
    assert state["comps"]["hand"]["stage"] == "4-1" and state["comps"]["hand"]["ramp"] is not None  # the carry discount's stage
    judged = game.mon.panel.hold.judged
    game.write(None, units(*P[:3]))  # a second write in that round (a player eliminated): no fight in between
    assert game.mon.hub.snapshot()[1]["match"]["last_write"]["round"] == "4-1" and game.mon.panel.hold.judged == judged
    game.fight()
    game.write("4-2", units(*P[:3]))  # the HUD's stage when it is read
    assert game.mon.hub.snapshot()[1]["match"]["last_write"]["round_source"] == "hud"
    game.leave()
    builds = replay_of(game)[1]["builds"]  # the replay reads the same log: the same rounds
    assert [b["round_source"] for b in builds] == [None, None, "log", "log", "hud"]
    assert [(b["judged"] or {}).get("clock") for b in builds[2:]] == [["stage", "4-1"], ["stage", "4-1"], ["stage", "4-2"]]


# ------------------------------------------------------------------ the target: one comp, kept on evidence


def test_a_leading_target_my_items_are_out_of_reach_of_is_kept_and_gives_way_only_to_a_comp_above_it_two_rounds(tmp_path, monkeypatch):
    """A recorded game of 2026-11-26 (G4): at 4-2 the target led the next comp by 0.404, my items were out of its
    reach (fewer than ITEMS_REACH_SHARED of its units with my board), and it was replaced in that round by a comp with
    1 of its 8 units on my board. Out of reach, a comp's item term is 0: that is how the items count against it."""
    game = LiveGame(tmp_path, monkeypatch, data())
    game.begin()
    game.write(None, [], blank=True)
    game.buy(P[0], P[1], P[2])
    game.decide("3-1", gold=10, level=4, hp=90)  # from 3-1 (comps.UNITS_COUNT_FROM) the board decides: 甲 at once
    assert game.write("3-1", units(P[0], P[1], P[2]))[0] == "metatft:p"
    game.buy(P[3])
    game.decide("3-2", gold=10, level=6, hp=80)
    game.write("3-2", units(*P))
    game.buy(Q[0], Q[1], Q[2])
    late = units(P[3], star=2, items=[IE]) + units(Q[0], Q[1], Q[2])  # 甲 out of my items' reach, 乙 in it
    shown = []
    for stage in ("4-1", "4-2"):
        game.decide(stage, gold=10, level=7, hp=70)
        shown.append(game.write(stage, late))
        scores = {x["comp"]["key"]: x for x in game.mon.panel.last["scored"]}
        p_items = scores["metatft:p"]["breakdown"]["items"]
        assert (p_items["reach"], p_items["points"], scores["metatft:q"]["breakdown"]["items"]["reach"]) == (False, 0.0, True)
        assert scores["metatft:p"]["score"] > scores["metatft:q"]["score"] + 0.05  # it still leads, without its items
    assert [s[0] for s in shown] == ["metatft:p", "metatft:p"] and all(s[1] == "leading" for s in shown)
    game.buy(Q[3])
    ahead = units(P[3], star=2, items=[IE]) + units(*Q)  # now 乙 is a margin above it: one round is not enough
    after, said = [], []
    for stage in ("4-5", "5-1", "5-2"):
        game.decide(stage, gold=10, level=8, hp=60)
        after.append(game.write(stage, ahead))
        said.append(game.mon.hub.snapshot()[1]["view"]["status"])
    assert [a[0] for a in after] == ["metatft:p", "metatft:q", "metatft:q"] and after[0][1] == "challenged" and after[1][3] == "beaten"
    # what the screen said: behind, with the rounds left; then where the target came from and why, in that round only
    assert said[0]["standing"] == "behind" and "「乙系 · 乙4」更合你现在的棋盘（已连续 1/2 回合），再 1 回合还这样就换过去" in said[0]["text"]
    assert said[1]["state"] == "switched" and said[1]["text"].startswith("从「甲系 · 甲4」换来：它连续 2 回合不如这套合你的棋盘和装备")
    assert said[2]["state"] != "switched"
    game.leave()
    builds = replay_of(game)[1]["builds"]
    assert [b["target"]["key"] for b in builds][-5:] == ["metatft:p", "metatft:p", "metatft:p", "metatft:q", "metatft:q"]
    assert [b["status"]["state"] for b in builds][-3:] == [s["state"] for s in said]


def test_fielding_takes_no_unit_of_the_comp_the_line_says_fits_better_off_the_board_for_a_provisional_target(tmp_path, monkeypatch):
    """A recorded game of 2026-11-26 (G4) at 5-3, 5 health: the target had none of its 9 units on my board, the line said
    the first alternative (6 of its 9 there, its signature champion at 2 stars) 现在更合, and 上场 said to take two of those
    6 off the board for the target's units (11 builds of four recorded games had such a swap). A provisional target a
    margin behind its first alternative gets no swap that takes that one's units down; a locked one does. In stage 3 (from
    comps.UNITS_COUNT_FROM every shared unit counts: 甲 stays the target a round behind, which this needs)."""
    def play_to_3_2(plan=None):
        game = LiveGame(tmp_path / str(len(plan or [])), monkeypatch, data())
        if plan:
            game.mon.plan.set(plan)
        game.begin()
        game.write(None, [], blank=True)
        game.buy(P[0], P[1], P[2], P[3])
        game.decide("3-1", gold=10, level=4, hp=90)
        game.write("3-1", units(P[0], P[1]))
        game.buy(Q[0], Q[1], Q[2], Q[3])
        game.decide("3-2", gold=10, level=4, hp=90)
        game.write("3-2", units(Q[0], Q[1], Q[2], Q[3]))  # 甲1, 甲2 off the board: maybe on the bench
        return game, game.mon.hub.snapshot()[1]

    game, st = play_to_3_2()
    t, f = st["target"], st["comps"]["fielding"]
    assert t["key"] == "metatft:p" and t["commit"]["held"] is False and t["alternatives"][0]["key"] == "metatft:q"
    assert "「乙系 · 乙4」现在更合" in st["view"]["status"]["text"]
    assert f["kept"] and f["up"] == [] and f["down"] == [] and sorted(x["id"] for x in f["field"]) == sorted(Q)
    assert st["view"]["buy"]["up"] == [] and st["view"]["buy"]["down"] == []  # nor on the strip
    _, locked = play_to_3_2(["lock:metatft:p"])  # the target is the player's choice: fielding aims at it
    assert locked["target"]["pinned"] and locked["comps"]["fielding"]["down"] and not locked["comps"]["fielding"].get("kept")


# ------------------------------------------------------------------ what may be on the bench: one round


def test_off_the_board_only_what_was_on_it_the_round_before_or_was_bought_since_counts_as_maybe_held(tmp_path, monkeypatch):
    """Four recorded games of 2026-11-26: every unit bought in a game counted as half held for the rest of it (up to
    24 at once, 54 of 112 builds over the bench's 9 slots; at G4 4-2 the comp that took the target over had 1 of its
    8 units on my board and made 3.0 of reach with four bought 8-12 minutes before), and "上场" suggested units sold long
    ago; a unit never bought (a carousel's) counted for the missing-carry term the round after it left the board, but
    not for the coverage or the reach."""
    game = LiveGame(tmp_path, monkeypatch, data())
    game.begin()
    game.write(None, [], blank=True)
    game.buy(P[0], P[1], P[2], R[0])  # R0 bought, never fielded
    game.decide("2-1", gold=10, level=4, hp=90)
    game.write("2-1", units(P[0], P[1], P[2]))

    def scored():
        return {x["comp"]["key"]: x for x in game.mon.panel.last["scored"]}

    def owned(key):
        return {o["id"]: o["where"] for o in scored()[key]["breakdown"]["coverage"]["owned"]}

    def fielding():
        f = game.mon.hub.snapshot()[1]["comps"]["fielding"] or {}
        return {x["id"] for x in f.get("field", []) + f.get("bench", [])}

    assert owned("metatft:r") == {R[0]: "ledger"} and R[0] in fielding()  # bought this round: maybe on the bench
    game.decide("2-2", gold=10, level=4, hp=90)
    game.write("2-2", units(P[0], P[1], P[2]))
    held = game.mon.panel.last["held"]
    assert not held.maybe(R[0]) and owned("metatft:r") == {} and R[0] not in fielding()  # a round later, never fielded: not held
    assert game.mon.hub.snapshot()[1]["target"]["key"] == "metatft:p"
    game.buy(Q[0], Q[1], Q[2])
    game.decide("3-2", gold=10, level=6, hp=80)
    game.write("3-2", units(Q[0], Q[1], Q[2]) + units(Q[3], items=[IE, IE, IE]))  # Q3 from a carousel: never bought
    assert owned("metatft:p") == {u: "ledger" for u in P[:3]}  # fielded the round before: maybe on the bench
    game.decide("3-3", gold=10, level=6, hp=80)
    game.write("3-3", units(Q[0], Q[1], Q[2]))  # Q3 off the board, with its items
    q = scored()["metatft:q"]["breakdown"]
    # the round after: half held in the coverage, the reach and the missing-carry term alike
    assert owned("metatft:q")[Q[3]] == "ledger" and q["items"]["shared"] == 3.5 and q["carry"]["held"]
    assert owned("metatft:p") == {}  # two rounds off the board
    near = game.mon.panel.last["held"].near
    game.write("3-3", units(Q[0], Q[1], Q[2]))  # a second write in the round (a player eliminated): the same window
    assert game.mon.panel.last["held"].near == near
    # and the same round before for the hand: Q3's items are still on it (the write before is this round's first)
    q = scored()["metatft:q"]["breakdown"]
    assert q["carry"]["held"] and q["items"]["shared"] == 3.5
    game.decide("3-5", gold=10, level=6, hp=80)
    game.write("3-5", units(Q[0], Q[1], Q[2]))
    q = scored()["metatft:q"]["breakdown"]
    assert Q[3] not in owned("metatft:q") and q["items"]["shared"] == 3.0 and not q["carry"]["held"]
    game.leave()
    builds = replay_of(game)[1]["builds"]  # the replay keeps the same rounds: the same counts
    assert [b["judged"]["off_board"] for b in builds[2:]] == [1, 0, 3, 1, 1, 0]


def test_pick_entries_name_an_augment_by_id_or_name_with_a_round():
    from cloudpeak.models import Augment, SetData
    from cloudpeak.replaygame import parse_extra_picks

    sd = SetData(set_key="19", augments=[Augment(id="DA_Sett19_HeroAugment", names={"zh_cn": "爆梗重拳"})])
    assert parse_extra_picks(["爆梗重拳", "DA_Sett19_HeroAugment@3-2", "Sett19_HeroAugment@4-2"], sd) == (
        [("DA_Sett19_HeroAugment", "2-1"), ("DA_Sett19_HeroAugment", "3-2"), ("DA_Sett19_HeroAugment", "4-2")], [])
    assert parse_extra_picks(["没有这个", "爆梗重拳@三二"], sd) == ([], ["没有这个", "爆梗重拳@三二"])

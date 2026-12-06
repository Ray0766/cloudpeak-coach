"""The next-opponent block: the log's fights, the pairing rule, the odds, the view (synthetic games only)."""

from __future__ import annotations

import json

import pytest

from cloudpeak import nextfoe, view
from cloudpeak.models import Champion, Item, SetData, Trait

T0 = 1_800_000_000.0  # a made-up game start (epoch s)


def stamp(ts: float) -> str:
    import time

    t = time.gmtime(ts)
    return f"[{t.tm_year:04d}.{t.tm_mon:02d}.{t.tm_mday:02d}-{t.tm_hour:02d}.{t.tm_min:02d}.{t.tm_sec:02d}:{int(ts * 1000) % 1000:03d}][  1]"


def phase(ts: float, name: str) -> str:
    return f"{stamp(ts)}TFT: [Client] TFTPerformanceSubsystem_1: Scheduled phase garbage collection - x / Phase[ETFTPhaseType::{name}]"


def spell(ts: float, unit: str, actor: str, blocked: bool = False) -> str:
    if blocked:
        return f"{stamp(ts)}TFT: [Client] TFTAudioEventSubsystem: Actor[TFTCharacter_{actor} {{{unit}}}] and Event[Audio.Event.VO.Unit.Spell] was blocked by InterruptChannel[AC_VO_Basic]"
    return f"{stamp(ts)}TFT: [Client] TFTAudioEventSubsystem: Trigger[Audio.Event.VO.Unit.Spell] Actor[TFTCharacter_{actor} {{{unit}}}] Plays Event[A_VO_X_Spell_Cue] with Interrupt Channel [AC_VO_Basic]"


def bought(ts: float, unit: str, actor: str) -> str:
    return f"{stamp(ts)}TFT: [Client] TFTAudioEventSubsystem: Trigger[Audio.Event.VO.Unit.Purchase] Actor[TFTCharacter_{actor} {{{unit}}}] Plays Event[A_VO_X_Purchase_Cue] with Interrupt Channel [AC_VO_Action_Shop]"


def setdata() -> SetData:
    champs = [Champion(id=f"U{i}", names={"zh_cn": f"棋子{i}"}, cost=1 + i % 5, traits=["T_a" if i % 2 else "T_b"]) for i in range(20)]
    traits = [Trait(id="T_a", breakpoints=[2, 4]), Trait(id="T_b", breakpoints=[3]), Trait(id="T_u", breakpoints=[1])]
    return SetData(set_key="19", champions=champs, traits=traits, items=[Item(id="I_sword", kind="completed")])


def board(*ids: int, star: int = 1) -> list[dict]:
    return [{"id": f"U{i}", "star": star, "items": []} for i in ids]


def write(n: int, ts: float, stage: str | None, health: list[int], boards: list[list[dict]], me: int = 0) -> dict:
    return {"game_id": 1, "write": n, "mtime": ts, "stage": stage, "alive": sum(1 for h in health if h > 0),
            "players": [{"slot": s, "key": f"k{s}", "name": f"P{s}", "me": s == me, "health": h, "alive": h > 0, "standing": s + 1,
                         "units": boards[s]} for s, h in enumerate(health)]}


BOARDS = [board(0, 1), board(2, 3), board(4, 5), board(6, 7), board(8, 9), board(10, 11), board(12, 13), board(14, 15)]


# ------------------------------------------------------------------ the log


def test_fightlog_cuts_fights_and_keeps_casts_and_own_actors(tmp_path):
    log = tmp_path / "TFT.log"
    lines = [bought(T0 + 1, "U0", "100"), phase(T0 + 10, "PlanningDeparture"), spell(T0 + 12, "U0", "100"),
             spell(T0 + 13, "U2", "200", blocked=True), phase(T0 + 40, "CombatDeparture"), spell(T0 + 45, "U4", "300"),
             phase(T0 + 60, "PlanningDeparture"), spell(T0 + 70, "U6", "400")]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    fl = nextfoe.read_fights(log)
    assert [(f.start, f.end) for f in fl.fights] == [(T0 + 10, T0 + 40), (T0 + 60, None)]
    assert fl.fights[0].casts == [("U0", "TFTCharacter_100"), ("U2", "TFTCharacter_200")]  # the cast between the fights belongs to none
    assert fl.fights[1].casts == [("U6", "TFTCharacter_400")]
    assert fl.own_actors == {"TFTCharacter_100"}
    assert len(fl.between(T0 + 50)) == 1


def test_fightlog_starts_over_when_the_file_is_replaced(tmp_path):
    log = tmp_path / "TFT.log"
    log.write_text("\n".join([phase(T0, "PlanningDeparture"), phase(T0 + 5, "CombatDeparture")]) + "\n", encoding="utf-8")
    fl = nextfoe.FightLog(log)
    fl.poll()
    assert len(fl.fights) == 1
    log.write_text(phase(T0 + 100, "PlanningDeparture") + "\n", encoding="utf-8")  # shorter: the client restarted
    fl.poll()
    assert [f.start for f in fl.fights] == [T0 + 100]


# ------------------------------------------------------------------ one fight


def test_resolve_fight_names_the_board_the_cues_point_at():
    before = write(5, T0, "2-1", [100] * 8, BOARDS)
    after = write(6, T0 + 60, "2-2", [95, 100, 100, 100, 100, 100, 100, 100], BOARDS)
    f = nextfoe.Fight(T0, T0 + 40, [("U0", "a1"), ("U6", "b1"), ("U7", "b2")])  # U0 is mine, U6/U7 are slot 3's
    r = nextfoe.resolve_fight(f, before, after)
    assert (r["slot"], r["by"], r["result"]) == (3, "log", "loss")


def test_resolve_fight_rejects_a_watched_board_the_health_contradicts():
    before = write(5, T0, "2-1", [100] * 8, BOARDS)
    after = write(6, T0 + 60, "2-2", [100, 100, 100, 100, 100, 100, 100, 100], BOARDS)  # nobody lost: not my fight
    f = nextfoe.Fight(T0, T0 + 40, [("U6", "b1")])
    r = nextfoe.resolve_fight(f, before, after)
    assert r["by"] is None and r["slot"] is None


def test_resolve_fight_by_health_when_the_log_names_nobody():
    before = write(5, T0, "2-1", [100] * 8, BOARDS)
    # I won (0 lost); of the prior candidates 2 and 5 only slot 5 lost health
    after = write(6, T0 + 60, "2-2", [100, 96, 100, 100, 100, 95, 100, 100], BOARDS)
    r = nextfoe.resolve_fight(nextfoe.Fight(T0, T0 + 40, []), before, after, prior={2: 1.0, 5: 1.0})
    assert (r["slot"], r["by"], r["result"]) == (5, "hp", "win")


# ------------------------------------------------------------------ the rule


def test_rule_leaves_out_the_last_four_with_seven_others():
    hist = [{"pvp": True, "dist": {s: 1.0}} for s in (1, 2, 3, 4)]
    w = nextfoe.candidates_for([1, 2, 3, 4, 5, 6, 7], hist)
    assert {s for s, v in w.items() if v > 0} == {5, 6, 7}


def test_rule_with_an_unknown_fight_takes_a_little_of_everyone():
    hist = [{"pvp": True, "dist": {1: 1.0}}, {"pvp": True, "dist": {2: 0.5, 3: 0.5}}]
    w = nextfoe.candidates_for([1, 2, 3, 4, 5], hist)  # 4 others -> the last two fights
    assert w[1] == 0 and w[2] == w[3] == 0.5 and w[4] == w[5] == 1.0


def test_rule_keeps_one_candidate_when_everyone_is_excluded():
    hist = [{"pvp": True, "dist": {1: 1.0}}, {"pvp": True, "dist": {2: 1.0}}]
    w = nextfoe.candidates_for([1, 2], hist)  # 2 others -> the last one fight: only 1 is left
    assert {s for s, v in w.items() if v > 0} == {1}


def test_marks_narrow_and_unlinked_marks_keep_their_share():
    w = {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0}
    assert nextfoe.with_marks(w, [1, 2, 3], 3) == {1: pytest.approx(1 / 3), 2: pytest.approx(1 / 3), 3: pytest.approx(1 / 3)}
    out = nextfoe.with_marks(w, [1, 2], 3)  # the third mark was not linked: its third goes to the rule's others
    assert out[1] == pytest.approx(1 / 3) and out[3] == pytest.approx(1 / 6) and out[4] == pytest.approx(1 / 6)


# ------------------------------------------------------------------ the odds


def test_trait_tiers_count_breakpoints_not_unique_traits():
    sd = setdata()
    # U1, U3, U5, U7 carry T_a (4 -> two tiers); U0, U2 carry T_b (2 < 3)
    assert nextfoe.trait_tiers(board(1, 3, 5, 7, 0, 2), sd) == 2
    assert nextfoe.trait_tiers(board(1, 1), sd) == 0  # the same unit twice counts once


def test_tiers_follow_the_board_gap():
    strong = {"strength": 40.0, "traits": 4, "units": 8}
    weak = {"strength": 12.0, "traits": 1, "units": 6}
    assert nextfoe.win_view(strong, weak)["tier"] == "win"
    assert nextfoe.win_view(weak, strong)["tier"] == "lose"
    even = nextfoe.win_view({"strength": 20.0, "traits": 3, "units": 7}, {"strength": 20.0, "traits": 2, "units": 7})
    assert even["tier"] == "even" and even["text"] == "五五开"
    assert even["replay"] == {"fights": nextfoe.TIER_REPLAY["even"][0], "wins": nextfoe.TIER_REPLAY["even"][1]}


# ------------------------------------------------------------------ the block


def game(n_fights: int, foes: list[int]):
    """Writes and fights of a game whose first fights (2-1 on) were against ``foes``, I always lose 5."""
    snaps = [write(1, T0 - 50, "1-4", [100] * 8, BOARDS)]
    fights, health = [], [100] * 8
    labels = ["1-2", "1-3", "1-4"] + ["2-1", "2-2", "2-3", "2-5", "2-6", "2-7", "3-1", "3-2"]
    t = T0
    for k in range(n_fights):
        label = labels[k]
        snaps.append(write(len(snaps) + 1, t, label, list(health), BOARDS))
        casts = []
        if nextfoe.is_pvp(label):
            foe = foes.pop(0)
            casts = [(BOARDS[foe][0]["id"], f"x{k}")]
            health = list(health)
            health[0] -= 5
        fights.append(nextfoe.Fight(t, t + 30, casts))
        t += 60
    snaps.append(write(len(snaps) + 1, t, None, list(health), BOARDS))  # the write the next fight starts with is not there yet
    snaps.pop()
    return snaps, fights, t


def test_state_in_planning_lists_the_rule_candidates():
    snaps, fights, _ = game(8, [3, 5, 6, 7, 1])  # 2-1 .. 2-6 fought: 3, 5, 6, 7, 1
    st = nextfoe.nextfoe_state(snaps, fights, (), setdata())
    assert st["round"] == "2-7" and st["state"] == "creep"
    snaps, fights, _ = game(9, [3, 5, 6, 7, 1])  # 2-7 (creeps) too: 3-1 is next, the last four were 5 6 7 1
    st = nextfoe.nextfoe_state(snaps, fights, (), setdata())
    assert st["round"] == "3-1" and st["state"] == "likely" and st["source"] == "rule"
    assert {c["slot"] for c in st["candidates"]} == {2, 3, 4}
    assert all(c["p"] == pytest.approx(1 / 3, abs=0.001) for c in st["candidates"])
    assert [h["slot"] for h in st["history"]] == [3, 5, 6, 7, 1] and {h["by"] for h in st["history"]} == {"log"}
    assert st["win"]["tier"] in ("win", "even", "lose")


def test_state_uses_the_rounds_marks():
    snaps, fights, _ = game(9, [3, 5, 6, 7, 1])
    marks = {"value": [{"y": 0.3, "score": 0.9, "hp": None, "name": "P2"}, {"y": 0.4, "score": 0.9, "hp": None, "name": "P4"}], "stage": "3-1"}
    st = nextfoe.nextfoe_state(snaps, fights, (), setdata(), marks=marks)
    assert st["source"] == "marks" and {c["slot"] for c in st["candidates"]} == {2, 4}
    stale = dict(marks, stage="2-6")
    assert nextfoe.nextfoe_state(snaps, fights, (), setdata(), marks=stale)["source"] == "rule"


def test_state_during_the_fight_names_the_opponent_from_the_log():
    snaps, fights, t = game(9, [3, 5, 6, 7, 1])
    snaps.append(write(len(snaps) + 1, t, "3-1", [80, 100, 100, 100, 100, 100, 100, 100], BOARDS))
    fights.append(nextfoe.Fight(t, None, [(BOARDS[4][1]["id"], "y1")]))
    st = nextfoe.nextfoe_state(snaps, fights, (), setdata())
    assert st["round"] == "3-1" and st["phase"] == "combat" and st["state"] == "certain" and st["foe"]["slot"] == 4
    v = view.nextfoe_view({"nextfoe": st, "match": {"me": {"alive": True}}})
    assert v["state"] == "certain" and "P4" in v["text"] and "正在打" in v["text"]
    assert v["win"]["text"] in ("多半能赢", "五五开", "多半打不过") and "场" in v["win"]["detail"]


def test_state_once_out():
    snaps, fights, t = game(4, [3])
    snaps.append(write(len(snaps) + 1, t, "2-2", [-2, 100, 100, 100, 100, 100, 100, 100], BOARDS))
    st = nextfoe.nextfoe_state(snaps, fights, (), setdata())
    assert st["state"] == "out" and st["candidates"] == []


def test_view_lists_candidates_with_their_share():
    snaps, fights, _ = game(9, [3, 5, 6, 7, 1])
    v = view.view_state({"nextfoe": nextfoe.nextfoe_state(snaps, fights, (), setdata())})["nextfoe"]
    assert v["state"] == "likely" and v["round"] == "3-1"
    assert [c["share"] for c in v["candidates"]] == ["33%", "33%", "33%"]
    assert v["text"].startswith("3-1 可能的对手：") and v["short"].startswith("3 个候选")
    assert view.view_state({})["nextfoe"] is None


def test_load_snapshots_skips_the_blank_write(tmp_path):
    p = tmp_path / "1.snapshots.jsonl"
    rows = [{"game_id": 1, "write": 1, "mtime": T0, "alive": 0, "players": []}, write(2, T0 + 20, None, [100] * 8, BOARDS)]
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    assert [r["write"] for r in nextfoe.load_snapshots(p)] == [2]


# ------------------------------------------------------------------ live


def test_live_builds_the_block_from_the_snapshots_file_and_the_log(tmp_path, monkeypatch):
    from test_games_live import FakeGames, make_monitor

    class Games(FakeGames):
        def snapshots_path(self, game_id):
            return tmp_path / f"{game_id}.snapshots.jsonl"

    mon, hub = make_monitor(tmp_path, monkeypatch, games=Games(out_dir=tmp_path))
    snaps, fights, _ = game(9, [3, 5, 6, 7, 1])
    (tmp_path / "1.snapshots.jsonl").write_text("\n".join(json.dumps(s) for s in snaps) + "\n", encoding="utf-8")
    lines = []
    for f in fights:
        lines.append(phase(f.start, "PlanningDeparture"))
        lines += [spell(f.start + 5, u, a) for u, a in f.casts]
        lines.append(phase(f.end, "CombatDeparture"))
    (tmp_path / "TFT.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    mon.fights.poll()
    st = mon._nextfoe({"game_id": 1, "players": snaps[-1]["players"]}, None)
    assert st["round"] == "3-1" and {c["slot"] for c in st["candidates"]} == {2, 3, 4}
    mon.republish()  # out of a game: the block is there and empty, the view's field too
    state = hub.snapshot()[1]
    assert state["nextfoe"] is None and state["view"]["nextfoe"] is None

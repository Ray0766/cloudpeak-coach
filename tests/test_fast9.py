"""Fast-9 ("九五") route hint: the line's timing from Blitz, the gold path to level 9, the HP check, the comps.

All fixtures are synthetic (made-up ids and names)."""

import json

import pytest

from cloudpeak.econ import (
    ALL_IN_LOSSES,
    FAST9_DEFAULT_TIMING,
    XP_TO_NEXT,
    econ_state,
    fast9_comps,
    fast9_hint,
    fast9_timing,
    xp_gold,
)
from cloudpeak.models import Champion, SetData
from cloudpeak.perceive import HudState

SD = SetData(set_key="99", champions=[
    Champion(id="F_Five", names={"zh_cn": "五费甲"}, cost=5),
    Champion(id="F_Five2", names={"zh_cn": "五费乙"}, cost=5),
    Champion(id="F_Four", names={"zh_cn": "四费"}, cost=4),
    Champion(id="F_One", names={"zh_cn": "一费"}, cost=1),
    Champion(id="F_Two", names={"zh_cn": "二费"}, cost=2),
])
PLAN = {"2": "1-3", "3": "1-4", "4": "2-1", "5": "2-5", "6": "3-2", "7": "3-5", "8": "4-2"}


def blitz_comp(cid, kind="fast_9", units=("F_Five", "F_Four", "F_One"), level9=None, avg=4.0, roll=(24, 16)):
    stages = dict(PLAN, **({"9": level9} if level9 else {}))
    return {"id": cid, "slug": cid, "name_ids": [units[0]], "units": [{"id": u} for u in units],
            "strategy": {"type": kind, "level_stage": stages, "level_rolling_gold": {"8": roll[0], "9": roll[1]}},
            "stats": {"avg_placement": avg, "nb_games": 900}}


BLITZ = {"comps": [
    blitz_comp("c_a", level9="5-1", avg=3.6),
    blitz_comp("c_b", kind="fast_10", units=("F_Five2", "F_Five", "F_Two"), avg=3.9, roll=(20, 18)),
    blitz_comp("c_c", avg=4.2, roll=(30, 14)),
    {"id": "c_reroll", "units": [{"id": "F_One"}], "strategy": {"type": "roll_6", "level_stage": {"6": "3-2"}}},
]}
META = {"comps": [
    {"id": "9001", "units": ["F_Five", "F_Four", "F_One"], "name_parts": ["F_Five"], "avg_place": 4.5, "games": 100, "levelling": "Fast 9"},
    {"id": "9002", "units": ["F_Five2", "F_X", "F_Y", "F_Z"], "name_parts": ["F_Five2"], "avg_place": 4.6, "games": 100, "levelling": "Fast 9"},
    {"id": "9003", "units": ["F_One"], "name_parts": ["F_One"], "avg_place": 4.0, "games": 100, "levelling": "lvl 5"},
]}


def test_xp_table_and_gold_to_level():
    assert XP_TO_NEXT[7] == 60 and XP_TO_NEXT[8] == 68
    assert xp_gold(3, 2, 4) == 4  # 4 of 6 XP left: one buy
    assert xp_gold(8, 0, 9) == 68
    assert xp_gold(8, 66, 9) == 4  # a buy is 4 XP even when 2 are missing


def test_timing_is_the_median_of_the_blitz_fast_9_comps():
    t = fast9_timing(BLITZ)
    assert t["comps"] == 3 and t["source"] == "blitz"
    assert t["level8"] == "4-2" and t["level9"] == "5-1" and t["level9_n"] == 1
    assert t["roll8"] == 24 and t["roll9"] == 16
    assert t["level_stage"]["6"] == "3-2"
    empty = fast9_timing(None)
    assert empty["source"] == "rule" and empty["level9"] == FAST9_DEFAULT_TIMING["9"] and empty["level8"] == FAST9_DEFAULT_TIMING["8"]


def _hud(stage, gold, level, xp, hp, streak=None):
    return {"stage": stage, "gold": gold, "level": level, "xp": [xp, XP_TO_NEXT.get(level, 0)], "hp": hp, "streak": streak}


def test_rich_and_healthy_on_the_curve_is_open():
    res = fast9_hint(_hud("2-5", 40, 5, 0, 90, 3), None, SD, BLITZ, META)
    assert res["verdict"] == "open" and res["viable"] is True
    gold = next(c for c in res["checks"] if c["key"] == "gold")
    assert gold["ok"] and gold["path"]["level_at_9"] == 9 and gold["path"]["gold_at_9"] >= 0
    hp = next(c for c in res["checks"] if c["key"] == "hp")
    assert hp["ok"] and hp["losses_left_at_9"] > ALL_IN_LOSSES and hp["share"] == 0.5  # stage 2: rank not used
    assert any(c["key"] == "streak" and "连胜 3" in c["text"] for c in res["checks"])
    json.dumps(res)


def test_low_hp_or_too_little_gold_says_why_not():
    low_hp = fast9_hint(_hud("3-2", 60, 6, 0, 35), None, SD, BLITZ, META)
    assert low_hp["verdict"] == "not_now" and "梭哈" in low_hp["text"]
    broke = fast9_hint(_hud("3-2", 2, 5, 0, 90), None, SD, BLITZ, META)
    assert broke["verdict"] == "not_now" and "差" in broke["text"] and "跟不上九五节奏" in broke["text"]


def test_the_board_rank_sets_the_share_lost_from_stage_3():
    def match(my_cost):
        players = [{"slot": 0, "me": True, "health": 70, "alive": True, "units": [{"id": "F_Four" if my_cost == 4 else "F_One", "star": 2}] * 1}]
        players += [{"slot": i, "me": False, "health": 70, "alive": True, "units": [{"id": "F_Two", "star": 1}]} for i in range(1, 8)]
        return {"me": {"slot": 0, "health": 70, "board": players[0]["units"]}, "players": players}

    strong = fast9_hint(_hud("3-1", 50, 5, 10, 70), match(4), SD, BLITZ, META)
    weak = fast9_hint(_hud("3-1", 50, 5, 10, 70), match(1), SD, BLITZ, META)
    s_hp = next(c for c in strong["checks"] if c["key"] == "hp")
    w_hp = next(c for c in weak["checks"] if c["key"] == "hp")
    assert s_hp["share"] == 0.0 and w_hp["share"] == 1.0
    assert s_hp["ok"] and not w_hp["ok"]
    assert "第 1/8" in s_hp["text"] and "第 8/8" in w_hp["text"]


def test_closed_after_the_level_8_stage_or_at_level_9_and_none_in_stage_1():
    late = fast9_hint(_hud("4-3", 60, 7, 0, 80), None, SD, BLITZ, META)
    assert late["verdict"] == "closed" and "来不及" in late["text"]
    on8 = fast9_hint(_hud("4-5", 60, 8, 20, 80), None, SD, BLITZ, META)
    assert on8["verdict"] != "closed"  # already level 8: the last step to 9 is still judged
    assert fast9_hint(_hud("5-1", 10, 9, 0, 50), None, SD, BLITZ, META)["verdict"] == "closed"
    assert fast9_hint(_hud("1-4", 2, 3, 0, 100), None, SD, BLITZ, META) is None
    unknown = fast9_hint({"stage": "3-1"}, None, SD, BLITZ, META)
    assert unknown["verdict"] == "unknown" and unknown["viable"] is None


def test_comps_are_blitz_fast_9_and_10_plus_metatft_fast_9_not_already_listed():
    rows = fast9_comps(BLITZ, META, SD, ["F_Five", "F_Four"])
    assert [r["id"] for r in rows] == ["c_a", "c_b", "c_c", "9002"]  # 9001 is c_a by its units; 9003 is not fast 9
    a = rows[0]
    assert a["type"] == "fast_9" and a["level_stage"]["8"] == "4-2" and a["level_stage"]["9"] == "5-1"
    assert [f["name"] for f in a["five_costs"]] == ["五费甲"] and a["board_overlap"] == pytest.approx(0.67)
    assert [f["name"] for f in rows[1]["five_costs"]] == ["五费乙", "五费甲"]
    assert rows[3]["source"] == "metatft" and rows[3]["level_stage"]["8"] == "4-2"


def test_a_blitz_comp_of_the_line_is_a_fast9_comp_in_the_wording_the_candidates_give_its_levelling():
    """``comps.candidates`` writes a Blitz comp's strategy type in its own wording (速 9, 速 10): reading the type alone,
    no Blitz comp of the line was a fast-9 comp, so the call's 九五 line never named one and no alternative was tagged
    现在能走九五 (84 builds of four recorded games of 2026-11-26 had one as the target or an alternative)."""
    from cloudpeak.comps import candidates
    from cloudpeak.panel import is_fast9, target_view
    from cloudpeak.view import view_state

    cands = {c["id"]: c for c in candidates(None, BLITZ, SD)}
    assert [cands[k]["levelling"] for k in ("c_a", "c_b", "c_reroll")] == ["速 9", "速 10", "6 级 D 牌"]  # the real shape
    assert is_fast9(cands["c_a"]) and is_fast9(cands["c_b"]) and not is_fast9(cands["c_reroll"])
    assert is_fast9({"levelling": "Fast 9"}) and is_fast9({"levelling": "fast_10"}) and not is_fast9({"levelling": "速 8"})
    scored = [{"comp": cands[k], "score": s, "breakdown": {"coverage": {"value": 0.1}}} for k, s in (("c_reroll", 0.5), ("c_a", 0.4), ("c_b", 0.3))]
    t = target_view({"found": True, "key": "blitz:c_reroll", "name": "c_reroll"}, scored, {}, None, None, 0.05)
    assert [(a["name"], a["fast9"]) for a in t["alternatives"]] == [("五费甲", True), ("五费乙", True)] and t["fast9"] is False
    state = {"match": {"me": {"health": 50}}, "target": t, "econ": {"fast9": {"verdict": "open", "text": "前期可以考虑九五", "checks": []}}}
    v = view_state(state)
    assert v["fast9"]["line"] == "九五：钱和血够走（「五费甲」、「五费乙」是九五阵容）" and v["fast9"]["on"] == ["blitz:c_a", "blitz:c_b"]
    assert v["alternatives"]["blitz:c_a"]["fast9"] and v["alternatives"]["blitz:c_b"]["fast9"]
    t2 = target_view({"found": True, "key": "blitz:c_a", "name": "五费甲"}, scored, {}, None, None, 0.05)
    not_now = dict(state, target=t2, econ={"fast9": {"verdict": "not_now", "text": "现在不建议九五：血量不够", "checks": []}})
    assert t2["fast9"] is True and view_state(not_now)["fast9"]["line"] == "现在不建议九五：血量不够"  # the target goes that way


def test_econ_state_carries_the_hint_only_with_comp_data():
    hud = HudState(stage="2-5", gold=40, level=5, xp=[0, 20], hp=90, streak=3)
    with_data = econ_state(hud, None, SD, None, blitz=BLITZ, metatft=META)
    assert with_data["fast9"]["verdict"] == "open"
    assert econ_state(hud, None, SD, None)["fast9"] is None
    json.dumps(with_data)


def _lobby_match(strengths, hps):
    """Slot 0 is me; each player's board strength is set through the units' cost (one unit each)."""
    cost_unit = {1: "F_One", 2: "F_Two", 4: "F_Four", 5: "F_Five"}
    players = [{"slot": i, "me": i == 0, "health": hp, "alive": True, "units": [{"id": cost_unit[c], "star": 1}]}
               for i, (c, hp) in enumerate(zip(strengths, hps))]
    return {"me": {"slot": 0, "health": hps[0], "board": players[0]["units"]}, "players": players,
            "last_write": {"write": 11, "stage": "3-2"}}


def test_the_panel_ranks_the_fast9_board_among_every_living_player_not_the_hud_hp_matches():
    """The HUD's HP list has no slots: matching it to the last write by HP knew only some boards (and
    one board twice when two HUD entries shared an HP), so the rank jumped between 1/n and n/n. The
    fast-9 hint takes the scout's ranking of all living players, the one the augment standing uses."""
    from cloudpeak.panel import Panel, PanelInput
    from cloudpeak.models import Sheets

    # me: a 2-cost board; above me 1 four-cost and 2 five-costs, below me 4 one-costs -> 4th of 8
    m = _lobby_match([2, 4, 5, 5, 1, 1, 1, 1], [70, 100, 94, 83, 74, 68, 60, 55])
    hud = HudState(stage="3-2", gold=50, level=6, xp=[0, 36], hp=70, others_hp=[100, 94, 83, 83, 74, 68, 40])
    out = Panel().build(PanelInput(setdata=SD, sheets=Sheets(set_key="99"), bundle=META, blitz=BLITZ, match=m, hud=hud, offer_hud=hud,
                                   plan=[], offer=None, vision={}, screens={}))
    f9 = out["econ"]["fast9"]
    hp = next(c for c in f9["checks"] if c["key"] == "hp")
    me = next(p for p in out["scout"]["players"] if p["me"])
    assert me["strength_rank"] == 4
    assert "第 4/8" in hp["text"] and hp["share"] == round(3 / 7, 2)


def test_a_rank_among_too_few_players_falls_back_to_half():
    m = _lobby_match([1, 5], [70, 90])
    res = fast9_hint(_hud("3-2", 50, 6, 0, 70), m, SD, BLITZ, META)
    hp = next(c for c in res["checks"] if c["key"] == "hp")
    assert hp["share"] == 0.5 and "只有 2 人" in hp["text"]
    ranks = {0: {"strength": 1.0, "strength_rank": 2}, 1: {"strength": 9.0, "strength_rank": 1}, 2: {"strength": 0.5, "strength_rank": 3}}
    res = fast9_hint(_hud("3-2", 50, 6, 0, 70), m, SD, BLITZ, META, lobby_ranks=ranks)  # the panel's ranks win
    hp = next(c for c in res["checks"] if c["key"] == "hp")
    assert hp["share"] == 0.5 and "第 2/3" in hp["text"]


def test_once_closed_past_the_level_8_stage_it_stays_closed_for_the_game():
    """Closed at 4-3 (level 7), the hint came back at 4-6 once level 8 was bought; it stays closed until the next game."""
    from cloudpeak.models import Sheets
    from cloudpeak.panel import Panel, PanelInput

    m = dict(_lobby_match([2, 4, 5, 5, 1, 1, 1, 1], [80, 100, 94, 83, 74, 68, 60, 55]), game_id=1)
    panel = Panel()

    def f9(stage, level, match=m):
        hud = HudState(stage=stage, gold=60, level=level, xp=[20, XP_TO_NEXT[level]], hp=80)
        return panel.build(PanelInput(setdata=SD, sheets=Sheets(set_key="99"), bundle=META, blitz=BLITZ, match=match, hud=hud))["econ"]["fast9"]

    assert f9("4-3", 7)["verdict"] == "closed"
    later = f9("4-6", 8)
    assert later["verdict"] == "closed" and later["closed_since"] == "4-3" and "4-3 起本局不再判断" in later["text"]
    assert f9("4-6", 8, dict(m, game_id=2))["verdict"] != "closed"  # a new game starts fresh


def test_an_unread_level_past_the_level_8_stage_does_not_close_the_hint_for_the_game():
    """A HUD read with the stage but no level after 4-2 is not "below level 8": that read is closed, the next read at
    level 8 is judged again."""
    from cloudpeak.models import Sheets
    from cloudpeak.panel import Panel, PanelInput

    m = dict(_lobby_match([2, 4, 5, 5, 1, 1, 1, 1], [80, 100, 94, 83, 74, 68, 60, 55]), game_id=1)
    panel = Panel()

    def f9(stage, level):
        xp = [20, XP_TO_NEXT[level]] if level is not None else None
        hud = HudState(stage=stage, gold=60, level=level, xp=xp, hp=80)
        return panel.build(PanelInput(setdata=SD, sheets=Sheets(set_key="99"), bundle=META, blitz=BLITZ, match=m, hud=hud))["econ"]["fast9"]

    unread = f9("4-3", None)
    assert unread["verdict"] == "closed" and unread["closed_since"] is None and "没读到等级" in unread["text"]
    assert f9("4-3", 8)["verdict"] != "closed"
    assert f9("4-5", 8)["verdict"] != "closed"

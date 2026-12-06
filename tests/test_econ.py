"""Economy module: comp-aware levelling, income forecast, lobby pressure, lose-streak ops, encounter hints."""

import time

from cloudpeak import econ
from cloudpeak.advisor import econ_call, infer_action
from cloudpeak.models import Champion, Encounter, SetData, Trait
from cloudpeak.perceive import HudState

SETDATA = SetData(
    set_key="19",
    champions=[Champion(id="C_A", names={"zh_cn": "甲"}), Champion(id="C_B", names={"zh_cn": "乙"})],
    traits=[Trait(id="T_X", names={"zh_cn": "某羁绊"})],
    encounters=[
        Encounter(id="DA_19_GoldSubscription", names={"zh_cn": "金币订阅"}),
        Encounter(id="DA_19_GoldenGala", names={"zh_cn": "金金金之旅"}),
    ],
)

# synthetic comps in the bundle shapes (blitz.parse_comp / extstats.parse_comps)
REROLL = {
    "id": "c_reroll", "name_ids": ["T_X", "C_A"], "units": [{"id": u} for u in ("C_A", "C_B", "C_C", "C_D")],
    "stats": {"avg_placement": 3.5},
    "strategy": {"type": "roll_5", "level_stage": {"4": "2-3", "5": "3-2", "6": "4-2", "7": "5-1"},
                 "level_rolling_gold": {"5": 30, "6": 20, "7": 10}, "round_rolling_gold": {}, "round_leveling_gold": {}},
}
FAST8 = {
    "id": "c_fast", "name_ids": ["C_B"], "units": [{"id": u} for u in ("C_E", "C_F", "C_G", "C_H")],
    "stats": {"avg_placement": 4.0},
    "strategy": {"type": "fast_8", "level_stage": {"4": "2-1", "5": "2-5", "6": "3-2", "7": "3-6", "8": "4-2"},
                 "level_rolling_gold": {"6": 2, "7": 3, "8": 40, "9": 8}},
}
META_LVL5 = {"id": "427005", "units": ["C_A", "C_B", "C_C", "C_D"], "name_parts": ["T_X"], "avg_place": 3.6, "levelling": "lvl 5"}
META_STD = {"id": "427007", "units": ["C_A", "C_B", "C_C", "C_Z"], "name_parts": ["C_A"], "avg_place": 4.0, "levelling": "Standard"}


def hud(stage, gold, level, xp=(0, 20), hp=None, streak=None, others=None):
    return HudState(stage=stage, gold=gold, level=level, xp=list(xp), hp=hp, streak=streak, others_hp=others)


# ------------------------------------------------------------------ rules
def test_round_structure():
    assert econ.next_round((1, 4)) == (2, 1) and econ.next_round((2, 3)) == (2, 5) and econ.next_round((3, 7)) == (4, 1)
    assert econ.is_pvp((3, 2)) and not econ.is_pvp((3, 7)) and not econ.is_pvp((1, 3))
    assert econ.rounds_between((3, 3), (3, 5)) == 1 and econ.rounds_between((3, 6), (3, 6)) == 0
    assert econ.rounds_between((4, 1), (3, 7)) is None


def test_income_interest_and_streak_gold():
    assert [econ.streak_gold(s) for s in (0, 2, -3, 4, -5, 6, -9)] == [0, 0, 1, 1, 2, 3, 3]
    assert econ.interest(49) == 4 and econ.interest(73) == 5 and econ.base_income((2, 1)) == 4 and econ.base_income((3, 3)) == 5
    f = econ.income_forecast(49, "3-2", streak=-3)
    # lose: 5 + 4 + 1 (streak -4); win: 5 + 4 + 0 (streak broken) + 1 win gold
    assert (f["if_lose"], f["if_win"], f["streak_if_lose"], f["streak_if_win"]) == (10, 10, -4, 1)
    assert f["keep"]["to_next_tier"] == 1 and f["keep"]["free_to_spend"] == 9 and f["source"] == "rule"
    # PvE round: the streak stands, its gold is still paid, no win gold
    pve = econ.income_forecast(30, "3-7", streak=5)
    assert pve["if_win"] == pve["if_lose"] == 5 + 3 + 2 and not pve["pvp"]
    assert econ.interest_effect(47, 8)["lost"] == 1 and econ.interest_effect(63)["free_to_spend"] == 13
    assert econ.income_forecast(None, "3-2") is None


def test_project_gold_over_a_lose_streak():
    # 2-5 with 20 gold, losing 2-5 and 2-6 (streak -3, -4), 2-7 PvE, until 3-1
    g = econ.project_gold(20, "2-5", "3-1", -2, False)
    assert g == 20 + (5 + 2 + 1) + (5 + 2 + 1) + (5 + 3 + 1)


# ------------------------------------------------------------------ damage and pressure
def test_damage_and_losses_left():
    d = econ.damage_per_loss("4-2", board=8)
    assert d["base"] == 7 and d["min"] == 8 and d["max"] == 15 and abs(d["expected"] - 9.8) < 1e-9
    # at stage 4 the new thresholds match the old fixed HP ones: 20 HP ~ 2 losses, 40 HP ~ 4 losses
    assert econ.losses_left(20, "4-1")["expected"] == 2 and econ.losses_left(40, "4-1")["expected"] == 4
    # later stages hit harder: the same 40 HP buys fewer losses at 5-1
    assert econ.losses_left(40, "5-1")["expected"] < 4
    assert econ.losses_left(40, "4-1")["worst"] <= econ.losses_left(40, "4-1")["expected"]


def test_pressure_all_in_and_lobby():
    p = econ.pressure(18, "4-2", gold=30)
    assert p["all_in"] and p["level"] == "high" and "梭哈" in p["text"]
    assert econ.pressure(90, "3-2")["level"] == "low" and econ.pressure(None, "3-2") is None
    lobby = [{"health": 90, "strength": 5.0, "me": False}, {"health": 60, "strength": 4.0, "me": False},
             {"health": 28, "strength": 1.0, "me": False}, {"health": 35, "strength": 2.0, "me": True}]
    p = econ.pressure(35, "4-2", gold=40, lobby=lobby)
    assert p["lobby"]["hp_rank"] == 3 and p["lobby"]["lower_hp"] == 1 and p["lobby"]["strength_rank"] == 3
    assert p["lobby"]["weak"] and p["all_in"]  # 3 losses left, but a bottom-2 board goes one loss earlier
    assert not econ.pressure(35, "4-2", gold=40)["all_in"]
    # a win streak shows the board is winning: one loss later
    assert econ.pressure(20, "4-1", streak=3)["all_in"] is False and econ.pressure(20, "4-1")["all_in"] is True


# ------------------------------------------------------------------ plans
def test_level_plan_sources():
    b = econ.level_plan(REROLL)
    assert b["source"] == "blitz" and b["style"] == "slow" and b["roll_level"] == 5 and b["roll_stage"] == "3-2" and b["roll_gold"] == 30
    f = econ.level_plan(FAST8)
    assert f["style"] == "fast" and f["roll_level"] == 8 and f["roll_stage"] == "4-2"
    m = econ.level_plan(META_LVL5)
    assert m["source"] == "metatft" and m["roll_level"] == 5 and m["level_stage"]["5"] == "3-2"
    assert econ.level_plan({"blitz": None, "metatft": META_STD})["source"] == "metatft"
    assert econ.level_plan({"blitz": REROLL, "metatft": META_STD})["source"] == "blitz"  # Blitz first
    assert econ.level_plan({"levelling": "something new"}) is None and econ.level_plan(None) is None
    assert econ.level_plan(b) is b
    assert econ.plan_level(b, "3-1") == 4 and econ.plan_level(b, "3-2") == 5 and econ.plan_level(b, "5-3") == 7


def test_plan_for_a_comps_candidate():
    blitz, meta = {"comps": [REROLL, FAST8]}, {"comps": [META_LVL5, META_STD]}
    cand = {"key": "blitz:c_reroll", "blitz_id": "c_reroll", "metatft_id": "427005", "name": "某羁绊 · 甲", "levelling": "5 级 D 牌"}
    p = econ.plan_for(cand, blitz, meta)
    assert p["source"] == "blitz" and p["name"] == "某羁绊 · 甲"
    only_meta = econ.plan_for({"blitz_id": None, "metatft_id": "427007"}, blitz, meta)
    assert only_meta["source"] == "metatft" and only_meta["type"] == "Standard"
    assert econ.plan_for({"blitz_id": "gone", "metatft_id": None}, blitz, meta) is None
    # a display-only levelling name is not a MetaTFT label: no plan rather than a wrong one
    assert econ.level_plan({"levelling": "5 级 D 牌"}) is None


def test_comp_aware_call_follows_the_plan_and_names_its_source():
    h = hud("3-2", 49, 5, (0, 20), hp=80)
    fixed = econ_call(h)
    assert fixed.kind == "level" and fixed.source == "rule"  # the generic table wants 6 at 3-2
    reroll = econ_call(h, REROLL)
    assert reroll.kind == "save" and reroll.source == "blitz" and reroll.plan and "roll_5" in reroll.plan
    assert econ_call(hud("3-5", 70, 5, (4, 20), hp=64), REROLL).kind == "roll"  # slow roll above 50
    assert "20" in econ_call(hud("3-5", 70, 5, (4, 20), hp=64), REROLL).text
    assert econ_call(hud("5-1", 46, 6, (14, 36), hp=90), REROLL).kind == "level"  # plan: 7 at 5-1
    # fast 8: save through stage 3 even above 50, level at 4-2, roll down on reaching 8
    assert econ_call(hud("3-5", 62, 7, (10, 60), hp=70), FAST8).kind == "save"
    assert econ_call(hud("4-2", 70, 7, (40, 60), hp=70), FAST8).kind == "level"
    down = econ_call(hud("4-3", 50, 8, (0, 68), hp=60), FAST8)
    assert down.kind == "roll" and "40" in down.text
    assert econ_call(hud("5-2", 40, 8, (20, 68), hp=70), FAST8).kind == "save"  # after the roll-down: keep interest
    meta = econ_call(h, META_LVL5)
    assert meta.kind == "save" and meta.source == "metatft"
    # danger overrides the plan
    assert econ_call(hud("4-2", 30, 6, (0, 36), hp=15), REROLL).kind == "roll"


def test_without_the_level_the_hp_calls_still_come():
    # a test game of 2026-11-26: no level read all game; 5-2 at 24 HP showed "局面没读全，不出建议"
    danger = econ_call(hud("5-2", 47, None, hp=24), REROLL)
    assert danger.kind == "roll" and "梭哈" in danger.text and "该" in danger.reasons[0] and "现在" not in danger.reasons[0]
    low = econ_call(hud("4-6", 62, None, hp=53))
    assert low.kind == "roll" and "血量偏低" in low.text
    safe = econ_call(hud("4-2", 42, None, hp=83), REROLL)
    assert safe.kind == "none" and "没读到等级" in safe.text
    assert econ_call(hud("4-2", None, 7, hp=83)).text == "局面没读全，不出建议"


def test_infer_action_corrections():
    # free XP alone levelled you (8/10 + 2) and no gold went: that is saving, not a level call followed
    assert infer_action(hud("3-1", 40, 4, (8, 10)), hud("3-2", 49, 5, (0, 20))) == "存钱"
    # two points in the same round: no income in between
    assert infer_action(hud("3-6", 64, 5, (6, 20)), hud("3-6", 32, 5, (6, 20))).startswith("花了约 32")
    # XP bought without levelling
    assert infer_action(hud("6-1", 98, 7, (10, 60)), hud("6-2", 87, 7, (52, 60))).startswith("买经验")


# ------------------------------------------------------------------ lose streak
def test_lose_streak_continue_and_stop():
    go = econ.lose_streak_advice(90, 20, "2-5", -2, econ.level_plan(REROLL))
    assert go["advice"] == "continue" and go["stop_at"] == "3-2" and go["stop_source"] == "blitz"
    assert go["per_loss"]["gold"] == 1 and go["hp_at_stop"] > go["hp_floor"]
    low = econ.lose_streak_advice(40, 20, "2-5", -3, econ.level_plan(REROLL))
    assert low["advice"] == "stop" and "止损线" in low["text"]
    rich = econ.lose_streak_advice(95, 80, "2-6", -3, econ.level_plan(REROLL))
    assert rich["advice"] == "stop" and rich["gold_enough"] == 80  # 50 + 30 rolled at level 5
    past = econ.lose_streak_advice(70, 30, "3-3", -4, None)  # no plan: default stop 3-5
    assert past["advice"] == "continue" and past["stop_at"] == "3-5" and past["stop_source"] == "rule"
    assert econ.lose_streak_advice(70, 30, "3-5", -5, None)["advice"] == "stop"
    tempo = econ.lose_streak_advice(90, 20, "2-5", -2, econ.level_plan(META_STD))
    assert tempo["advice"] == "stop" and "前期强度" in tempo["text"]
    assert econ.lose_streak_advice(90, 20, "2-5", None)["advice"] == "n/a"
    assert econ.lose_streak_advice(90, 20, "2-5", 4)["advice"] == "n/a"


# ------------------------------------------------------------------ encounters
def test_encounter_hints():
    gold = econ.encounter_hint("DA_19_GoldSubscription", SETDATA)
    assert gold["kind"] == "income" and gold["name"] == "金币订阅" and gold["known"]
    gala = econ.encounter_hint("DA_19_GoldenGala", SETDATA)
    assert gala["kind"] == "none" and gala["text"] == econ.NO_ECON_EFFECT
    assert econ.encounter_hint("DA_Unknown", SETDATA)["known"] is False and econ.encounter_hint(None, SETDATA) is None


# ------------------------------------------------------------------ played-comp match
def test_classify_board_by_overlap():
    blitz = {"comps": [REROLL, FAST8]}
    meta = {"comps": [META_STD, META_LVL5]}
    m = econ.classify_board(["C_A", "C_B", "C_C", "C_D"], blitz, meta)
    assert m["blitz"]["id"] == "c_reroll" and m["metatft"]["id"] == "427005"  # tie at 0.75 vs 1.0: best overlap
    m = econ.classify_board(["C_A", "C_B", "C_C"], {"comps": []}, meta)  # 0.75 each: better avg placement wins
    assert m["metatft"]["id"] == "427005" and m["blitz"] is None
    assert econ.classify_board(["C_Q"], blitz, meta)["blitz"] is None


# ------------------------------------------------------------------ panel
def test_econ_state_panel():
    match = {"me": {"slot": 1, "health": 66}, "last_write": {"write": 3, "stage": "3-2", "length_s": 900, "alive": 8},
             "players": [{"me": True, "health": 66, "alive": True, "units": [{}] * 6}]
             + [{"me": False, "health": h, "alive": True, "units": [{}] * 6} for h in (90, 80, 70, 50, 30, 20, 10)]}
    st = econ_state_call(hud("3-3", 51, 5, (2, 20), streak=-3), match, REROLL, encounter_id="DA_19_GoldSubscription")
    assert st["call"]["source"] == "blitz" and st["call"]["kind"] == "save"  # 51: 1 over 50 is less than a refresh
    assert st["plan"]["name"] == "某羁绊·甲" and st["plan"]["want_level"] == 5
    assert st["pressure"]["hp"] == 66 and st["pressure"]["hp_source"] == "eog" and st["pressure"]["lobby_source"] == "eog"
    assert st["pressure"]["lobby"]["alive"] == 8 and st["pressure"]["damage"]["board"] == 6
    assert st["income"]["if_lose"] == 5 + 5 + 1 and st["streak"]["advice"] == "stop"  # past the plan's 3-2
    assert st["encounter"]["kind"] == "income" and st["as_of"] == {"write": 3, "stage": "3-2", "length_s": 900}
    # HUD player list wins over the end-of-game file; nothing known degrades with a reason
    live = econ_state_call(hud("3-3", 30, 5, hp=70, others=[95, 60]), match, None)
    assert live["pressure"]["lobby_source"] == "hud" and live["call"]["source"] == "rule"
    assert any("通用节奏表" in m for m in live["missing"])
    bare = econ_state_call(HudState(stage="3-3"), None, None)
    assert bare["call"]["kind"] == "none" and bare["pressure"] is None and bare["income"] is None
    assert econ.econ_state(None, None, SETDATA, None) is None


def econ_state_call(h, match, target, **kw):
    return econ.econ_state(h, match, SETDATA, target, **kw)


def test_econ_state_is_fast():
    h = hud("4-2", 55, 7, (10, 60), hp=50, streak=-2, others=[90, 80, 70, 60, 40, 30, 20])
    t0 = time.perf_counter()
    for _ in range(50):
        econ.econ_state(h, None, SETDATA, REROLL, encounter_id="DA_19_GoldSubscription")
    assert (time.perf_counter() - t0) / 50 < 0.02


def test_weak_board_needs_the_whole_lobby_not_the_known_part():
    """Only 2 of 7 opponents carry a strength (HUD HP changed since the write): the bottom 2 of 8 is
    not decided by being second of 3; once enough known boards are stronger it is."""
    def lobby(strengths):
        rows = [{"health": 60 - k, "strength": s, "me": False} for k, s in enumerate(strengths)]
        return rows + [{"health": 30, "strength": 30.0, "me": True}]

    partial = econ.lobby_summary(lobby([10.0, 50.0, None, None, None, None, None]), 30, "4-2")
    assert partial["strength_rank"] == 2 and partial["strength_known"] == 3 and partial["alive"] == 8
    assert partial["weak"] is False
    p = econ.pressure(30, "4-2", gold=40, lobby=lobby([10.0, 50.0, None, None, None, None, None]))
    assert p["level"] == "medium" and not p["all_in"]
    # 6 known boards stronger: bottom 2 whatever the unknown one is
    assert econ.lobby_summary(lobby([40.0, 50.0, 60.0, 70.0, 80.0, 90.0, None]), 30, "4-2")["weak"] is True
    # everyone known (end-of-game path): unchanged, 4th of 8 is not weak, 7th of 8 is
    assert econ.lobby_summary(lobby([10.0, 20.0, 25.0, 40.0, 50.0, 60.0, 70.0]), 30, "4-2")["weak"] is False
    assert econ.lobby_summary(lobby([10.0, 40.0, 45.0, 50.0, 60.0, 70.0, 80.0]), 30, "4-2")["weak"] is True


def test_all_in_with_too_little_gold_says_sell_and_roll_not_save():
    for gold in (9, 8, 6):
        h = hud("5-2", gold, 8, (20, 68), hp=14)
        press = econ.pressure(14, "5-2", gold)
        assert press["all_in"] and "卖闲置牌凑钱搜" in press["text"]
        for plan in (None, REROLL):
            c = econ_call(h, plan)
            assert c.kind == "roll" and "卖闲置牌凑钱搜" in c.text, (gold, plan and plan["id"], c)
    # the 10-gold all-in and the plain saving calls are unchanged; no "0 gold interest" wording
    assert econ_call(hud("5-2", 30, 8, (20, 68), hp=14)).text.endswith("现在梭哈搜牌稳血")
    early = econ_call(hud("2-1", 4, 5, (0, 20), hp=100))
    assert early.kind == "save" and "保住 0 金" not in early.text


def test_infer_action_tells_a_free_level_from_a_bought_one_and_xp_from_rolling():
    from cloudpeak.advisor import LEVEL_MIXED, Call, agrees

    # passive XP levelled you (18/20 + 2 -> 0/36) and 20 gold went on the shop: a spend, not a level-up
    a = infer_action(hud("3-2", 30, 5, (18, 20)), hud("3-3", 16, 6, (0, 36)))
    assert a.startswith("花了"), a
    assert agrees(Call("roll", ""), a) and not agrees(Call("level", ""), a)
    # passive XP would leave 0/36; 4/36 shows one XP bought on top (4 gold, nothing else): a level-up
    assert infer_action(hud("3-2", 30, 5, (18, 20)), hud("3-3", 33, 6, (4, 36))) == "升级"
    # the same XP buy and ~19 gold more on the shop: a level-up and a roll
    d = infer_action(hud("3-2", 30, 5, (18, 20)), hud("3-3", 12, 6, (4, 36)))
    assert d.startswith(LEVEL_MIXED) and agrees(Call("level", ""), d) and agrees(Call("roll", ""), d), d
    # one XP buy and ~60 gold rolled at level 8: both a level and a roll call agree
    b = infer_action(hud("4-2", 70, 8, (10, 68)), hud("4-3", 10, 8, (16, 68)))
    assert b.startswith("买经验"), b
    assert agrees(Call("roll", ""), b) and agrees(Call("level", ""), b) and not agrees(Call("save", ""), b)
    # XP alone (11 gold: 2 buys and change) stays a plain XP purchase: a roll call does not agree
    c = infer_action(hud("6-1", 98, 7, (10, 60)), hud("6-2", 87, 7, (52, 60)))
    assert c.startswith("买经验") and not agrees(Call("roll", ""), c)


def test_xp_bought_across_a_level_beside_a_roll_counts_as_both():
    """4-1, 60 gold, 7 at 50/60 -> 4-2, 12 gold, 8 at 0/68: 2 XP buys (8 gold) level, ~46 gold went on the shop."""
    from cloudpeak.advisor import LEVEL_MIXED, Call, agrees

    a = infer_action(hud("4-1", 60, 7, (50, 60), hp=30), hud("4-2", 12, 8, (0, 68), hp=30))
    assert a.startswith(LEVEL_MIXED) and "46" in a, a
    assert agrees(Call("roll", ""), a) and agrees(Call("level", ""), a) and not agrees(Call("save", ""), a)
    # the same 2 buys and nothing else: a level-up only
    b = infer_action(hud("4-1", 60, 7, (50, 60), hp=30), hud("4-2", 63, 8, (0, 68), hp=30))
    assert b == "升级" and not agrees(Call("roll", ""), b)
    # two levels at once or no XP read: still a plain level-up
    assert infer_action(hud("4-1", 60, 6, (30, 36), hp=30), hud("4-2", 12, 8, (0, 68), hp=30)) == "升级"
    assert infer_action(hud("4-1", 60, 7, (50, 60), hp=30), HudState(stage="4-2", gold=12, level=8, xp=None, hp=30)) == "升级"


FAST8_SHORT = {  # Blitz lists stages up to 7 only, yet the most gold is rolled at 8
    "id": "c_fast_short", "name_ids": ["C_B"], "units": [{"id": u} for u in ("C_E", "C_F")], "stats": {"avg_placement": 4.0},
    "strategy": {"type": "fast_8", "level_stage": {"4": "2-1", "5": "2-5", "6": "3-2", "7": "3-5"},
                 "level_rolling_gold": {"7": 8, "8": 48}},
}
FAST9_SHORT = {  # most gold at 9, no stage for 9 (and the label table has none either)
    "id": "c_fast9_short", "name_ids": ["C_B"], "units": [{"id": u} for u in ("C_E", "C_F")], "stats": {"avg_placement": 4.0},
    "strategy": {"type": "fast_9", "level_stage": {"4": "2-1", "5": "2-5", "6": "3-2", "7": "3-5", "8": "4-2"},
                 "level_rolling_gold": {"8": 10, "9": 40}},
}


def test_a_fast_plan_never_rolls_down_at_a_lower_level_than_its_roll_level():
    p = econ.level_plan(FAST8_SHORT)
    assert p["roll_level"] == 8 and p["roll_stage"] == "4-2" and p["level_stage"]["8"] == "4-2" and p["roll_gold"] == 48
    assert econ.plan_level(p, "4-2") == 8
    for st in ("3-5", "3-6"):
        assert econ_call(hud(st, 40, 7, (10, 60), hp=70), FAST8_SHORT).kind == "save"
    assert econ_call(hud("4-2", 70, 7, (40, 60), hp=70), FAST8_SHORT).kind == "level"
    down = econ_call(hud("4-3", 50, 8, (0, 68), hp=60), FAST8_SHORT)
    assert down.kind == "roll" and "8 级" in down.text
    q = econ.level_plan(FAST9_SHORT)
    assert q["roll_level"] == 9 and q["roll_stage"] is None
    assert econ_call(hud("3-5", 60, 7, (10, 60), hp=70), FAST9_SHORT).kind == "save"
    slow = econ_call(hud("4-3", 70, 8, (0, 68), hp=70), FAST9_SHORT)
    assert slow.kind == "roll" and "20" in slow.text and "到 8 级了" not in slow.text
    assert econ_call(hud("4-3", 40, 8, (0, 68), hp=70), FAST9_SHORT).kind == "save"
    ls = econ.lose_streak_advice(70, 20, "2-5", -3, q)
    assert ls["stop_at"] == "3-5" and ls["stop_source"] == "rule"
    # complete fast plans and slow plans are unchanged
    assert econ.level_plan(FAST8)["roll_stage"] == "4-2" and econ.level_plan(REROLL)["roll_stage"] == "3-2"

"""Augment strength classes (from set data) and the player's standing shifting tempo / greed cards.

All fixtures are synthetic (made-up ids, names and descriptions in the client's wording)."""

import json

import pytest

from cloudpeak.augments import (
    LETTER_OFFSET,
    STRENGTH_STEP,
    STRENGTH_TABLE,
    augments_state,
    classify_augment,
    strength_state,
    strength_term,
)
from cloudpeak.models import Augment, AugmentMatch, AugmentNote, Champion, Offer, SetData, Sheets


def _aug(aid, desc="", manual=(), tags=(), traits=(), rounds=("2-1", "3-2", "4-2")):
    return Augment(id=aid, names={"zh_cn": aid}, tier="gold", rounds=list(rounds), desc={"zh_cn": desc},
                   manual_tags=list(manual), tags=list(tags), associated_traits=list(traits))


AUGS = [
    _aug("G_Interest", "储存相当于你获得利息的金币。在3-3回合，获得相当于你125%已储存金币的金币。立刻获得3金币。", ["econ"]),
    _aug("T_Item", "获得1个【暴风大剑】。你的队伍获得10%攻击速度。", ["combat", "items"]),
    _aug("M_Epoch", "立刻以及每阶段开始时，获得4经验值和2次免费刷新。", ["econ"]),
    _aug("N_Smith", "立刻获得1件由【暴风大剑】合成的随机成装，并在1个回合后再获得1件。", ["items"]),
    _aug("L_Later", "立刻获得1件随机成装，并在8个玩家对战回合之后提供1个基础装备。", ["items"]),
    _aug("C_Stats", "你的队伍获得10护甲和魔法抗性。", ["combat"]),
    _aug("S_Grow", "你的队伍获得3%物理加成。在每场玩家对战回合结束后，该加成提升1%。", ["combat", "scaling"]),
    _aug("E_Dice", "投掷3个骰子，基于总点数获得奖励。 {Augment.Variant.MagicRoll.Reward}", ["econ", "misc"]),
    _aug("Q_Caption", "在战斗开始8秒后，晕眩所有敌方弈子1.5秒。\n2024云顶之弈澳门公开赛", ["combat"]),
    _aug("H_X_HeroAugment", "获得1个【某人】。", ["combat"], tags=["Augment.Category.Hero"]),
    _aug("R_Box", "获得1个随机棱彩阶强化符文，但会失去8金币。", ["misc"], tags=["Augment.Category.RandomAugment"]),
    _aug("K_Crest", "获得1个【某羁绊纹章】。", ["items", "trait"], traits=["T_Some"]),
    _aug("K_Random", "获得2个随机纹章和2金币。", ["items", "econ", "trait"], tags=["Augment.Category.Trait"]),
]


def make_setdata():
    champs = [Champion(id=f"U{c}", names={"zh_cn": f"{c}费"}, cost=c) for c in (1, 2, 3, 4, 5)]
    return SetData(set_key="99", augments=list(AUGS), champions=champs)


def _players(my_units, others_units, hp_me=80, hp_others=80):
    """8 players, slot 0 is me; units are lists of costs (1 star, no items)."""
    rows = [{"slot": 0, "me": True, "health": hp_me, "alive": True, "units": [{"id": f"U{c}", "star": 1} for c in my_units]}]
    for i, units in enumerate(others_units, 1):
        rows.append({"slot": i, "me": False, "health": hp_others, "alive": True, "units": [{"id": f"U{c}", "star": 1} for c in units]})
    return {"game_id": 1, "me": {"slot": 0, "health": hp_me, "board": rows[0]["units"]}, "players": rows,
            "last_write": {"write": 9, "stage": "3-1", "length_s": 900}}


MID = [[2, 2, 3, 3]] * 7  # seven mid boards
WEAK = [1, 1, 1]
STRONG = [4, 4, 5, 5]


def test_classes_from_descriptions_and_tags():
    cls = {a.id: classify_augment(a)["class"] for a in AUGS}
    assert cls == {
        "G_Interest": "greed",  # interest, paid at 3-3; the 3 gold now is a sweetener
        "T_Item": "tempo",
        "M_Epoch": "mixed",  # now and every stage
        "N_Smith": "tempo",  # the second item one round later still counts as now
        "L_Later": "mixed",
        "C_Stats": "tempo",  # combat without scaling works from the next fight
        "S_Grow": "greed",  # MetaTFT scaling
        "E_Dice": "econ",  # rolled now, but a dice roll pays a resource, not power on the board
        "Q_Caption": "tempo",  # the esports caption is not read as an effect
        "H_X_HeroAugment": "hero",
        "R_Box": "random",
        "K_Crest": "trait",  # a named trait: the comp fit decides
        "K_Random": "tempo",  # trait-tagged but no trait named: judged by what it grants (emblems now)
    }
    g = classify_augment(AUGS[0])
    assert any("3-3" in s for s in g["later"]) and g["now"] == []


def test_gold_rerolls_removers_and_dice_are_econ_not_tempo():
    """Descriptions in the client's wording (Set 19 cards of these kinds); a grant of units or items beside
    the resource keeps a card tempo."""
    cards = {
        "R_Remover": ("选择一个生成金币的神器。获得1个【装备拆卸器】和4金币。", ["econ", "items"], "econ"),
        "R_Loan": ("获得24金币。你的下一个强化符文阶位降低一级。", ["econ", "misc"], "econ"),
        "R_Rolls": ("获得10次免费商店刷新。", ["econ"], "econ"),
        "R_Coin": ("获得18金币，然后抛掷1枚硬币。如果硬币正面朝上，额外获得6金币。", ["econ", "misc"], "econ"),
        "R_Die": ("投掷一个骰子。基于投出的点数获得奖励。", ["econ", "misc"], "econ"),
        "R_GoLong": ("立刻获得10金币。你不再获得利息。利息是你每储存10金币时获得的额外金币。", ["econ", "misc"], "econ"),
        "R_GoldLater": ("立刻获得7金币，然后在每个阶段开始时获得7金币。", ["econ"], "greed"),  # gold now is not power now
        "R_Streak": ("你现在赢得或输掉对战后，增加的连胜或连败数翻倍。获得2金币。", ["econ"], "greed"),  # a standing rule, not a grant
        "R_Gamble": ("获得2金币，并抛掷1枚硬币。如果硬币正面朝上，获得1个【光明版幸运装备宝箱】。如果硬币反面朝上，获得2个【成装锻造器】。",
                     ["econ", "items", "misc"], "tempo"),  # either side of the coin is items now
        "R_Relic": ("从5件光明武器中选择1件。获得1个【装备拆卸器】。", ["items"], "tempo"),
        "R_Kit": ("获得1个【金制拆卸器】、4件随机基础装备和4金币。", ["items"], "tempo"),
    }
    got = {k: classify_augment(_aug(k, d, m)) for k, (d, m, _) in cards.items()}
    assert {k: c["class"] for k, c in got.items()} == {k: v[2] for k, v in cards.items()}
    assert got["R_Remover"]["resource"] and got["R_Remover"]["now"] == [] and "资源" in got["R_Remover"]["why"]
    assert strength_term("econ", {"state": "danger", "name": "危险"}) is None


def test_standing_states():
    sd = make_setdata()
    danger = strength_state({"stage": "4-1", "hp": 12, "streak": -2}, _players([2, 2, 3, 3], MID, hp_me=12), sd, "4-2")
    assert danger["state"] == "danger" and danger["losses_left"] <= 2
    tight = strength_state({"stage": "4-1", "hp": 34}, _players([2, 2, 3, 3], MID, hp_me=34), sd, "4-2")
    assert tight["state"] == "tight" and tight["pressure"] == "medium"
    weak3 = strength_state({"stage": "3-1", "hp": 80, "streak": 1}, _players(WEAK, MID), sd, "3-2")
    assert weak3["state"] == "tight" and weak3["strength_rank"] == 8 and weak3["alive"] == 8
    weak2 = strength_state({"stage": "1-4", "hp": 100}, _players(WEAK, MID, 100, 100), sd, "2-1")
    assert weak2["state"] == "normal"  # stage 2: a weak board at full HP is a lose-streak start
    lose_run = strength_state({"stage": "3-1", "hp": 80, "streak": -3}, _players(WEAK, MID), sd, "3-2")
    assert lose_run["state"] == "ahead"
    strong = strength_state({"stage": "3-1", "hp": 80}, _players(STRONG, MID), sd, "3-2")
    assert strong["state"] == "ahead" and strong["strength_rank"] == 1
    # stage 2: a top board says as little as a bottom one (a test game of 2026-11-26 read "ahead" at 2-1 with 3 units,
    # everyone at 100); a streak still counts
    strong2 = strength_state({"stage": "1-4", "hp": 100}, _players(STRONG, MID, 100, 100), sd, "2-1")
    assert strong2["state"] == "normal" and strong2["strength_rank"] == 1
    streak2 = strength_state({"stage": "1-4", "hp": 100, "streak": 3}, _players(STRONG, MID, 100, 100), sd, "2-1")
    assert streak2["state"] == "ahead"
    # HP from the end-of-game file when the HUD has none; nothing known: no shift
    eog = strength_state({"stage": "3-1"}, _players(STRONG, MID, hp_me=80), sd, "3-2")
    assert eog["hp"] == 80 and eog["hp_source"] == "eog"
    unknown = strength_state(None, None, sd, "3-2")
    assert unknown["state"] == "normal" and unknown["losses_left"] is None
    json.dumps([danger, unknown])


def test_never_ahead_with_the_lobbys_bottom_two_hp_and_the_reason_names_the_hp_rank():
    """Rule (the lead's, heuristic): a lose streak at 71 HP read as "ahead" while every other player had more HP."""
    sd = make_setdata()
    low = strength_state({"stage": "3-1", "hp": 71, "streak": -5}, _players(WEAK, MID, hp_me=71, hp_others=85), sd, "3-2")
    assert low["state"] != "ahead" and low["hp_rank"] == 8
    assert any("血量第 8/8" in r for r in low["reasons"]) and any("不算有余裕" in r for r in low["reasons"])
    high = strength_state({"stage": "3-1", "hp": 90, "streak": -5}, _players(WEAK, MID, hp_me=90, hp_others=85), sd, "3-2")
    assert high["state"] == "ahead" and any("血量第 1/8" in r for r in high["reasons"])


def test_strength_terms_follow_the_table():
    assert strength_term("tempo", {"state": "danger", "name": "危险"})["value"] == pytest.approx(-2 * STRENGTH_STEP)
    assert strength_term("greed", {"state": "danger", "name": "危险"})["value"] == pytest.approx(2 * STRENGTH_STEP)
    assert strength_term("mixed", {"state": "danger", "name": "危险"}) is None  # half tempo, half greed: no shift
    assert strength_term("greed", {"state": "ahead", "name": "有余裕"})["value"] == pytest.approx(-STRENGTH_STEP)
    assert strength_term("tempo", {"state": "ahead", "name": "有余裕"}) is None
    assert strength_term("trait", {"state": "danger", "name": "危险"}) is None
    assert STRENGTH_TABLE["normal"] == {}


def _offer(*ids):
    return Offer(options=[AugmentMatch(augment_id=i, score=100.0, ocr_text=i, box=(n * 900.0, 0, n * 900.0 + 400, 60)) for n, i in enumerate(ids)])


def test_in_danger_an_a_tempo_card_beats_an_s_greed_card_and_ahead_the_s_stays():
    sd = make_setdata()
    sh = Sheets(set_key="99", augment_notes={"G_Interest": AugmentNote(rating="S", stages={"4-2": "S"}),
                                              "T_Item": AugmentNote(rating="A", stages={"4-2": "A"})})
    low = augments_state(_offer("G_Interest", "T_Item"), {"stage": "4-1", "hp": 12, "streak": -2},
                         _players([2, 2, 3, 3], MID, hp_me=12), sd, sh, None, None, None)
    cards = {c["id"]: c for c in low["cards"]}
    assert cards["G_Interest"]["total"] == pytest.approx(LETTER_OFFSET["S"] + 2 * STRENGTH_STEP)
    assert cards["T_Item"]["total"] == pytest.approx(LETTER_OFFSET["A"] - 2 * STRENGTH_STEP)
    assert low["pick"]["id"] == "T_Item" and "局势危险" in low["pick"]["reason"]
    assert low["strength"]["state"] == "danger" and cards["G_Interest"]["strength_class"]["class"] == "greed"
    safe = augments_state(_offer("G_Interest", "T_Item"), {"stage": "4-1", "hp": 80},
                          _players(STRONG, MID, hp_me=80), sd, sh, None, None, None)
    assert safe["strength"]["state"] == "ahead" and safe["pick"]["id"] == "G_Interest"
    json.dumps(low)

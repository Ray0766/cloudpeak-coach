"""The augment playbook (cloudpeak/data/augment_plays_19.json), the units random-unit augments hand over, and the comp
constraint they make, replayed on the owner's game of 2026-11-30 08:26 (timeline live-20261130-082616).

That game: 金色星光秀 (DA_StarOfTheShow) at 2-1 gave a 2-star 凯隐 and a 心之钢纹章; 凯隐 was 3-star at 3-1; the coach's
target was 主宰 · 奥拉夫 at 2-1 and 2-2. The replay below is my board in each end-of-game write (unit, star, items) and the
client log's purchases with their round, copied from that game; no game id, player name, PUUID or frame. The units,
traits and the card's text are the season's own (set 19 PBE data of 2026-11-29); the candidate comps are made up, shaped
as ``comps.candidates`` makes them. ``test_replay_real_candidates`` builds the real candidates when
``CLOUDPEAK_REPLAY_DATA`` names a data folder (one with sets/19 and ext/), and is skipped otherwise.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from cloudpeak import augplay
from cloudpeak.models import Augment, Champion, Item, SetData, Trait
from cloudpeak.recommend import Holdings

PLAYS = augplay.load_plays("19")

TRAITS = {"DA_Heartsteel19": "心之钢", "DA_Mosher19": "舞者", "DA_Virtuosos19": "古典乐", "DA_Pentakill19": "五杀乐队",
          "DA_Trickshot19": "花式射手", "DA_KDA19": "K/DA", "DA_Encore19": "安可", "DA_Prodigy19": "天才", "DA_DemonVision19": "摇滚恶魔",
          "DA_IonicSpark19": "离子火花", "DA_Swiftstriker19": "迅击鼓手", "DA_GlitterBomb19": "高能流行", "DA_Arcanist19": "法师",
          "DA_OceanSong19": "海之歌", "DA_Frontman19": "主唱", "DA_Juggernaut19": "主宰", "DA_Bodyguard19": "护卫", "DA_TrueDamage19": "真实伤害"}
UNITS = {  # id: (name, cost, traits) - set 19's 1-cost units and the others of the replay
    "DA_Elise19": ("伊莉丝", 1, ["DA_IonicSpark19", "DA_Frontman19"]), "DA_Gnar19": ("纳尔", 1, ["DA_Pentakill19", "DA_Trickshot19"]),
    "DA_Katarina19": ("卡特琳娜", 1, ["DA_Virtuosos19", "DA_Mosher19"]), "DA_Kayn19": ("凯隐", 1, ["DA_Heartsteel19", "DA_Mosher19"]),
    "DA_Kennen19": ("凯南", 1, ["DA_TrueDamage19", "DA_Bodyguard19"]), "DA_Lillia19": ("莉莉娅", 1, ["DA_KDA19", "DA_Bodyguard19"]),
    "DA_Neeko19": ("妮蔻", 1, ["DA_KDA19", "DA_Encore19", "DA_Prodigy19"]),
    "DA_Olaf19": ("奥拉夫", 1, ["DA_Pentakill19", "DA_DemonVision19", "DA_Juggernaut19"]),
    "DA_Sett19": ("瑟提", 1, ["DA_Heartsteel19", "DA_Frontman19"]), "DA_Taric19": ("塔里克", 1, ["DA_OceanSong19", "DA_Juggernaut19"]),
    "DA_Varus19": ("韦鲁斯", 1, ["DA_DemonVision19", "DA_Encore19"]), "DA_Yunara19": ("芸阿娜", 1, ["DA_IonicSpark19", "DA_Swiftstriker19"]),
    "DA_Ziggs19": ("吉格斯", 1, ["DA_GlitterBomb19", "DA_Arcanist19", "DA_Swiftstriker19"]),
    "DA_Zoe19": ("佐伊", 1, ["DA_OceanSong19", "DA_Arcanist19"]), "DA_Camille19": ("卡蜜尔", 2, ["DA_DemonVision19", "DA_Mosher19"]),
    "DA_Briar19": ("贝蕾亚", 3, ["DA_IonicSpark19", "DA_Mosher19"]), "DA_KSante19": ("奎桑提", 3, ["DA_Heartsteel19", "DA_Bodyguard19"]),
    "DA_Viego19": ("佛耶戈", 3, ["DA_Pentakill19", "DA_Mosher19"]), "DA_Ezreal19": ("伊泽瑞尔", 2, ["DA_Heartsteel19", "DA_Encore19"]),
}
STAR_DESC = "获得1个2星1费非坦克弈子和1个该弈子某一羁绊的纹章。在3-1回合，额外获得6个该弈子的1星复制体。"


def setdata() -> SetData:
    emblem_traits = ["DA_Heartsteel19", "DA_Mosher19", "DA_Virtuosos19", "DA_Pentakill19", "DA_KDA19", "DA_Prodigy19",
                     "DA_DemonVision19", "DA_IonicSpark19", "DA_Swiftstriker19", "DA_GlitterBomb19", "DA_Arcanist19", "DA_OceanSong19"]
    return SetData(
        set_key="19",
        champions=[Champion(id=k, names={"zh_cn": n}, cost=c, traits=t) for k, (n, c, t) in UNITS.items()],
        traits=[Trait(id=k, names={"zh_cn": v}, breakpoints=[2, 4]) for k, v in TRAITS.items()],
        items=[Item(id=t.replace("19", "19_Emblem"), names={"zh_cn": TRAITS[t] + "纹章"}, kind="emblem", associated_traits=[t])
               for t in emblem_traits],
        augments=[Augment(id="DA_StarOfTheShow", names={"zh_cn": "金色星光秀"}, tier="prismatic", desc={"zh_cn": STAR_DESC}),
                  Augment(id="DA_ConstructACompanion", names={"zh_cn": "挑个好伙计！"}, tier="gold",
                          desc={"zh_cn": "你购买的下个1费弈子变为3星。获得2金币。"}),
                  Augment(id="DA_WorththeWait", names={"zh_cn": "值得等待"}, tier="gold",
                          desc={"zh_cn": "获得1个随机1费弈子。每回合开始时都会获得该弈子的又一个1星复制体，持续至本局游戏结束。"}),
                  Augment(id="DA_Olaf19_HeroAugment", names={"zh_cn": "狂斧渐强音"}, tier="silver", tags=["Hero"],
                          desc={"zh_cn": "获得1个【奥拉夫】。你最强大的那个【奥拉夫】成为一个远程物理射手。"}),
                  Augment(id="DA_19_HeartsteelCrown", names={"zh_cn": "心之钢之冕"}, tier="prismatic", associated_traits=["DA_Heartsteel19"],
                          desc={"zh_cn": "获得1个【心之钢纹章】、1个【坚定之心】和1个【奎桑提】。"}),
                  Augment(id="DA_KDA19_StarPower", names={"zh_cn": "巨星能量"}, tier="gold", associated_traits=["DA_KDA19"],
                          desc={"zh_cn": "当你将1个【K/DA】弈子升至2星时，免费获得1个【K/DA】弈子。获得1个【莉莉娅】和1个【妮蔻】。"}),
                  Augment(id="DA_LevelUp", names={"zh_cn": "升级咯！"}, tier="prismatic",
                          desc={"zh_cn": "在你购买经验值时，获得额外2经验值。立刻获得10经验值。"})],
    )


# ---------------------------------------------------------------- the 11-30 08:26 game
PICK = {"augment_id": "DA_StarOfTheShow", "stage": "2-1", "ts": 0.0}
# (seconds after the pick, round, unit): the client log's purchase cues of that game
BUYS = [(-93.0, "1-3", "DA_Kayn19"), (-83.9, "1-4", "DA_Taric19"), (129.5, "2-3", "DA_Olaf19"), (157.8, "2-3", "DA_Sett19"),
        (157.8, "2-3", "DA_Elise19"), (159.9, "2-3", "DA_Elise19"), (160.8, "2-3", "DA_Kayn19"), (164.9, "2-3", "DA_Briar19"),
        (185.0, "2-3", "DA_Camille19"), (309.3, "2-6", "DA_Sett19"), (379.1, "2-7", "DA_Camille19"), (379.1, "2-7", "DA_Camille19"),
        (379.9, "2-7", "DA_KSante19"), (787.5, "3-6", "DA_Katarina19"), (789.6, "3-6", "DA_Briar19"), (866.0, "3-7", "DA_Sett19")]
EMBLEM = "DA_Heartsteel19_Emblem"
# my board in each end-of-game write: (round, [(unit, star, items)])
WRITES = [
    ("1-3", [("DA_Olaf19", 1, ()), ("DA_Gnar19", 1, ())]),
    ("1-4", [("DA_Olaf19", 1, ()), ("DA_Ziggs19", 2, ("DA_Component_NeedlesslyLargeRod",)), ("DA_Taric19", 2, ())]),
    ("2-1", [("DA_Olaf19", 1, ()), ("DA_Ziggs19", 2, ("DA_Component_NeedlesslyLargeRod",)), ("DA_Kayn19", 2, ())]),
    ("2-2", [("DA_Olaf19", 1, (EMBLEM,)), ("DA_Sett19", 1, ()), ("DA_Taric19", 2, ()), ("DA_Kayn19", 2, ("DA_InfinityEdge",))]),
    ("2-3", [("DA_Olaf19", 2, (EMBLEM,)), ("DA_Sett19", 1, ()), ("DA_Taric19", 2, ()), ("DA_Kayn19", 2, ("DA_InfinityEdge",))]),
    ("2-5", [("DA_Sett19", 1, ()), ("DA_Kayn19", 2, ("DA_InfinityEdge",)), ("DA_Briar19", 1, (EMBLEM,))]),
    ("2-7", [("DA_Sett19", 2, ()), ("DA_Kayn19", 2, ("DA_InfinityEdge",)), ("DA_Briar19", 1, (EMBLEM,)), ("DA_Camille19", 2, ())]),
    ("3-1", [("DA_Sett19", 2, ()), ("DA_Kayn19", 3, ("DA_InfinityEdge",)), ("DA_Briar19", 1, (EMBLEM,)), ("DA_Camille19", 2, ())]),
    ("3-5", [("DA_Sett19", 2, ()), ("DA_Kayn19", 3, ("DA_InfinityEdge",)), ("DA_Elise19", 2, ()), ("DA_Briar19", 1, (EMBLEM,))]),
    ("4-3", [("DA_Sett19", 2, ()), ("DA_Kayn19", 3, ("DA_InfinityEdge",)), ("DA_Briar19", 2, (EMBLEM,)), ("DA_KSante19", 2, ())]),
]
ORDER = ["1-3", "1-4", "2-1", "2-2", "2-3", "2-5", "2-6", "2-7", "3-1", "3-2", "3-3", "3-5", "3-6", "3-7", "4-1", "4-2", "4-3"]


def board_at(i):
    return [{"id": u, "star": s, "items": list(it)} for u, s, it in WRITES[i][1]]


def emblems_on(board, sd):
    from cloudpeak.comps import emblem_traits

    em = emblem_traits(sd)
    return [{"item": i, "trait": em[i]} for u in board for i in u["items"] if i in em]


def ledger_until(stage):
    units = {}
    for _, st, u in BUYS:
        if ORDER.index(st) <= ORDER.index(stage):
            units.setdefault(u, {"bought": 0, "star2": 0, "star3": 0})["bought"] += 1
    return {"units": units}


def events_until(stage):
    return [{"ts": t, "kind": "purchase", "unit": u} for t, st, u in BUYS if ORDER.index(st) <= ORDER.index(stage)]


def kayn_comps():
    """Candidates shaped as comps.candidates makes them (made up): two hold 凯隐, one as its main carry."""
    def c(key, units, carry, levelling, avg, core=()):
        return {"key": key, "name": key, "source": "blitz", "units": [{"id": u, "core": u in core or u == carry, "star": 3 if u == carry and levelling.startswith("5") else None}
                                                                      for u in units],
                "carries": [carry], "main_carry": carry, "levelling": levelling, "avg_place": avg, "games": 1000}
    return [
        c("blitz:olaf", ["DA_Olaf19", "DA_Taric19", "DA_Sett19", "DA_Camille19"], "DA_Olaf19", "5 级 D 牌", 4.0),
        c("blitz:kayn3", ["DA_Kayn19", "DA_Katarina19", "DA_Sett19", "DA_KSante19", "DA_Briar19"], "DA_Kayn19", "5 级 D 牌", 4.34),
        c("blitz:viego", ["DA_Viego19", "DA_Briar19", "DA_Kayn19", "DA_Camille19"], "DA_Viego19", "7 级 D 牌", 3.76, core=("DA_Kayn19",)),
        c("metatft:ezreal", ["DA_Ezreal19", "DA_Sett19", "DA_KSante19"], "DA_Ezreal19", "lvl 6", 4.5),
    ]


def test_playbook_covers_the_set_with_a_known_vocabulary():
    aug = PLAYS["augments"]
    assert PLAYS["set"] == "19" and len(aug) == 367
    for aid, e in aug.items():
        assert e["kinds"] and all(k in PLAYS["kinds"] for k in e["kinds"]), aid
        assert e["comp"]["mode"] in PLAYS["modes"], aid
        assert e["comp"]["note"], aid
        assert e["sources"] and all(s["key"] in augplay.SOURCES for s in e["sources"]), aid
    # the source pages live in the code, not in the data file (a data file naming a source's host reads as an imported list)
    text = (augplay.PLAYS_DIR / "augment_plays_19.json").read_text(encoding="utf-8")
    assert "http" not in text


def test_three_star_cards_say_which_unit_and_when():
    aug = PLAYS["augments"]
    three = {aid for aid, e in aug.items() if e["kinds"][0] == "unit_3star"}
    assert three == {"DA_StarOfTheShow", "DA_BuildABud", "DA_WorththeWait", "DA_WorththeWaitII", "DA_ConstructACompanion",
                     "DA_ForgeAFriend", "DA_18_WeightTheWorth"}
    star = aug["DA_StarOfTheShow"]
    assert star["unit"]["rule"] == "granted_at_pick" and star["unit"]["final_by"] == "3-1" and star["unit"]["star_final"] == 3
    assert star["comp"]["must_carry_3star"] and star["comp"]["mode"] == "carry_3star"
    # the 1-cost non-tanks (Riot's role): 凯隐 in, 瑟提 / 奥拉夫 (tanks) out; 心之钢 names 凯隐 alone
    assert "DA_Kayn19" in star["unit"]["pool"] and "DA_Sett19" not in star["unit"]["pool"] and "DA_Olaf19" not in star["unit"]["pool"]
    owners = [u for u, ts in star["unit"]["emblem_traits"].items() if "DA_Heartsteel19" in ts]
    assert owners == ["DA_Kayn19"]
    assert aug["DA_ConstructACompanion"]["unit"]["rule"] == "next_1cost_bought"
    assert aug["DA_18_WeightTheWorth"]["unit"]["rule"] == "first_3star"
    assert aug["DA_FrontlineFoundation"]["unit"]["star_final"] == 2 and not aug["DA_FrontlineFoundation"]["comp"]["must_carry_3star"]


def test_replay_1130_kayn_from_2_1_on():
    sd = setdata()
    seen = []
    tracker = augplay.UnitTracker()  # as the panel would hold it: fed every write, the pick from 2-1 on
    for i, (stage, _) in enumerate(WRITES):
        board = board_at(i)
        em = emblems_on(board, sd)
        picks = [PICK] if ORDER.index(stage) >= ORDER.index("2-1") else []
        units = tracker.update("game", picks, sd, board=board, emblems=em, ledger=ledger_until(stage), events=events_until(stage),
                               stage=stage)
        if not picks:
            assert units == []
            continue
        row = units[0]
        assert row["unit"] == "DA_Kayn19", (stage, row)
        assert row["certain"] and row["star_final"] == 3 and row["final_by"] == "3-1"
        assert row["star_now"] == (3 if ORDER.index(stage) >= ORDER.index("3-1") else 2)
        cons = augplay.comp_constraints([PICK], sd, units=units, emblems=em, stage=stage)
        assert cons["must_carry_3star"] and cons["unit"] == "DA_Kayn19" and cons["star_final"] == 3
        if em:  # the emblem is on the board from 2-2 on (at 2-1 it is on the item bench, not read here)
            assert cons["trait_vertical"] == "DA_Heartsteel19"
            assert cons["reason_text"] == "金色星光秀：3-1 必得三星凯隐，按凯隐三星玩；心之钢纹章 → 心之钢做主羁绊"
        else:
            assert cons["reason_text"] == "金色星光秀：3-1 必得三星凯隐，按凯隐三星玩"
        assert cons["prefer_traits"][:2] in (["DA_Heartsteel19", "DA_Mosher19"],)
        seen.append(stage)
    assert seen[0] == "2-1"
    found = augplay.comps_with_unit("DA_Kayn19", kayn_comps(), sd)
    assert [(r["key"], r["role"]) for r in found] == [("blitz:kayn3", "main_carry"), ("blitz:viego", "core")]
    assert found[0]["star"] == 3 and found[0]["style"] == "reroll"


def test_at_the_pick_the_board_alone_names_kayn_and_the_emblem_alone_too():
    sd = setdata()
    # 2-1 write: 2-star 吉格斯 was there before the pick (1-4), so only 凯隐's star is the card's
    only_board = augplay.augment_units([PICK], sd, board=board_at(2), ledger=ledger_until("2-1"), stage="2-1", board_before=board_at(1))
    assert only_board[0]["unit"] == "DA_Kayn19" and only_board[0]["evidence"]
    # without the board before, 吉格斯 and 凯隐 both fit: nobody is named
    unsure = augplay.augment_units([PICK], sd, board=board_at(2), ledger=ledger_until("2-1"), stage="2-1")
    assert unsure[0]["unit"] is None and set(unsure[0]["candidates"]) == {"DA_Kayn19", "DA_Ziggs19"} and not unsure[0]["certain"]
    text = augplay.comp_constraints([PICK], sd, units=unsure)["reason_text"]
    assert text.startswith("金色星光秀：给的弈子还没认出（") and "凯隐" in text
    # the emblem read on the item bench alone (no board): 心之钢 -> 凯隐
    only_emblem = augplay.augment_units([PICK], sd, emblems=["DA_Heartsteel19"], stage="2-1")
    assert only_emblem[0]["unit"] == "DA_Kayn19"
    # 舞者 is 凯隐's and 卡特琳娜's: not enough alone
    mosher = augplay.augment_units([PICK], sd, emblems=["DA_Mosher19"], stage="2-1")
    assert mosher[0]["unit"] is None and set(mosher[0]["candidates"]) == {"DA_Katarina19", "DA_Kayn19"}


def test_next_one_cost_bought_and_named_grants():
    sd = setdata()
    pick = {"augment_id": "DA_ConstructACompanion", "stage": "3-2", "ts": 100.0}
    before = augplay.augment_units([pick], sd, events=[{"ts": 50.0, "kind": "purchase", "unit": "DA_Zoe19"}], stage="3-2")
    assert before[0]["unit"] is None and before[0]["rule"] == "next_1cost_bought"
    ev = [{"ts": 50.0, "kind": "purchase", "unit": "DA_Zoe19"}, {"ts": 120.0, "kind": "purchase", "unit": "DA_Camille19"},
          {"ts": 130.0, "kind": "purchase", "unit": "DA_Neeko19"}]
    after = augplay.augment_units([pick], sd, events=ev, stage="3-3")
    assert after[0]["unit"] == "DA_Neeko19" and after[0]["star_now"] == 3 and after[0]["certain"] and after[0]["final_by"] == "3-3"
    crown = augplay.augment_units([{"augment_id": "DA_19_HeartsteelCrown", "stage": "2-1"}], sd)
    assert crown == [{"augment": "DA_19_HeartsteelCrown", "unit": "DA_KSante19", "star_now": 1, "star_final": 1, "final_by": "2-1",
                      "certain": True, "rule": "named", "candidates": ["DA_KSante19"], "evidence": ["海克斯描述写明给这个弈子"]}]


def test_worth_the_wait_lands_eight_planning_rounds_later():
    sd = setdata()
    pick = {"augment_id": "DA_WorththeWait", "stage": "2-1", "ts": 0.0}
    rows = augplay.augment_units([pick], sd, board=[{"id": "DA_Zoe19", "star": 2}], ledger={"units": {}}, stage="2-3")
    assert rows[0]["unit"] == "DA_Zoe19" and rows[0]["final_by"] == "3-3" and rows[0]["star_final"] == 3


def test_hero_and_other_cards_make_softer_constraints():
    sd = setdata()
    hero = augplay.comp_constraints(["DA_Olaf19_HeroAugment"], sd)
    assert not hero["must_carry_3star"] and hero["unit"] == "DA_Olaf19" and "DA_Olaf19" in hero["prefer_units"]
    crown = augplay.comp_constraints(["DA_19_HeartsteelCrown"], sd)
    assert crown["trait_vertical"] == "DA_Heartsteel19" and "DA_KSante19" in crown["prefer_units"]
    plain = augplay.comp_constraints(["DA_LevelUp"], sd)
    assert not plain["must_carry_3star"] and plain["unit"] is None and plain["prefer_style"] == "fast"


def kda_comps():
    """Made up after the 2026-11-30 candidates: K/DA · 妮蔻 (K/DA tier 6), K/DA · 卡莎 (tier 4), and 护卫 · 贾克斯, which
    plays 3 K/DA on the side (tier 1) with 莉莉娅 as a 护卫."""
    def c(key, name_traits, tiers, units, carry):
        return {"key": key, "name": key, "source": "metatft", "name_traits": name_traits, "trait_tiers": tiers,
                "traits": list(tiers), "units": [{"id": u, "core": True} for u in units], "carries": [carry], "main_carry": carry}
    return [
        c("kda_neeko", ["DA_KDA19"], {"DA_KDA19": 6, "DA_Bodyguard19": 1}, ["DA_Neeko19", "DA_Lillia19"], "DA_Neeko19"),
        c("kda_kaisa", ["DA_KDA19"], {"DA_KDA19": 4, "DA_Juggernaut19": 1}, ["DA_Neeko19", "DA_Lillia19"], "DA_Neeko19"),
        c("guardian_jax", ["DA_Bodyguard19"], {"DA_Bodyguard19": 3, "DA_KDA19": 1}, ["DA_Lillia19", "DA_Kennen19"], "DA_Kennen19"),
    ]


def test_trait_augment_plays_its_trait_as_the_vertical_and_its_units_count_only_there():
    sd = setdata()
    e = PLAYS["augments"]["DA_KDA19_StarPower"]
    assert e["comp"]["mode"] == "trait_vertical" and e["comp"]["trait_vertical"] == "DA_KDA19" and e["researched"]
    assert e["grants"] == ["DA_Lillia19", "DA_Neeko19"] and e["grants_need_trait"] == "DA_KDA19"
    cons = augplay.comp_constraints([{"augment_id": "DA_KDA19_StarPower", "stage": "2-1"}], sd)
    assert cons["trait_vertical"] == "DA_KDA19" and cons["require_traits"] == ["DA_KDA19"] and cons["prefer_traits"] == ["DA_KDA19"]
    assert cons["reason_text"] == "巨星能量：K/DA 升2星送K/DA弈子，玩K/DA"
    assert {g["unit"] for g in cons["granted"]} == {"DA_Lillia19", "DA_Neeko19"}
    got = {c["key"]: augplay.comp_satisfies(cons, c, sd) for c in kda_comps()}
    assert got["kda_neeko"]["ok"] and got["kda_kaisa"]["ok"]
    assert set(got["kda_neeko"]["granted_counts"]) == {"DA_Lillia19", "DA_Neeko19"}
    assert not got["guardian_jax"]["ok"] and got["guardian_jax"]["missing_traits"] == ["DA_KDA19"]
    assert got["guardian_jax"]["granted_counts"] == []  # 莉莉娅 is a 护卫 too: no pull toward 护卫 · 贾克斯
    # every trait augment of the set: its trait is the vertical (小分队 alone wants 3 or fewer of it)
    for aid, p in PLAYS["augments"].items():
        if p["kinds"][0] == "trait":
            if aid == "DA_Augment19_Heartsteel_SmallSquad":
                assert p["comp"]["mode"] == "play_trait" and p["comp"]["max_trait_count"] == 3
            else:
                assert p["comp"]["mode"] == "trait_vertical" and p["comp"]["trait_vertical"] == p["traits"][0], aid
            assert p["grants_need_trait"] == p["traits"][0] and p["comp"]["short"], aid


def test_two_high_star_kda_units_on_a_guardian_board_do_not_make_kda_its_main_trait():
    sd = setdata()
    kda, guard = "DA_KDA19", "DA_Bodyguard19"
    sd.trait_by_id()[kda].breakpoints = [3, 5, 7, 10, 13, 15, 21]
    sd.champions.append(Champion(id="DA_Leona19", cost=4, traits=[guard, kda]))
    side = kda_comps()[-1]
    side["units"].extend([{"id": "DA_KSante19"}, {"id": "DA_Leona19"}])
    side["trait_tiers"][kda] = 2
    cons = augplay.comp_constraints(["DA_KDA19_StarPower"], sd)
    assert augplay.comp_plays(side, kda, sd)  # active, but not a vertical
    got = augplay.comp_satisfies(cons, side, sd)
    assert not got["ok"] and got["missing_traits"] == [kda] and not got["granted_counts"]
    # An explicitly named hybrid still qualifies. Without a name, a genuine K/DA board qualifies by its units.
    hybrid = dict(side, name_traits=[guard, kda])
    assert augplay.comp_satisfies(cons, hybrid, sd)["ok"]
    main = dict(side, name_traits=[], units=[{"id": u} for u in ("DA_Lillia19", "DA_Leona19", "DA_Neeko19")])
    assert set(augplay.comp_satisfies(cons, main, sd)["granted_counts"]) == {"DA_Lillia19", "DA_Neeko19"}
    assert augplay.comp_plays(main, guard, sd, vertical=True)  # ordinary traits keep their tier rule


def test_with_augment_units_counts_the_unit_as_held():
    held = Holdings(board_counts={}, ledger_counts={"DA_Kayn19": 1}, near=frozenset())
    out = augplay.with_augment_units(held, [{"augment": "DA_StarOfTheShow", "unit": "DA_Kayn19", "star_now": 2}])
    assert out.ledger_counts["DA_Kayn19"] == 3 and "DA_Kayn19" in out.near
    assert augplay.with_augment_units(held, [{"augment": "DA_StarOfTheShow", "unit": None, "star_now": 2}]) is held


@pytest.mark.skipif(not os.environ.get("CLOUDPEAK_REPLAY_DATA"), reason="CLOUDPEAK_REPLAY_DATA names no data folder")
def test_replay_real_candidates():
    from cloudpeak.augments import load_comp_guides
    from cloudpeak.blitz import load_blitz
    from cloudpeak.comps import candidates
    from cloudpeak.extstats import load_bundle

    data = Path(os.environ["CLOUDPEAK_REPLAY_DATA"])
    sd = SetData.from_dict(json.loads((data / "sets" / "19" / "setdata.json").read_text(encoding="utf-8")))
    cands = candidates(load_bundle("19", data / "ext" / "metatft"), load_blitz("19", data / "ext" / "blitz"), sd,
                       load_comp_guides(data / "ext" / "metatft"))
    units = augplay.augment_units([PICK], sd, board=board_at(2), ledger=ledger_until("2-1"), stage="2-1", board_before=board_at(1))
    assert units[0]["unit"] == "DA_Kayn19"
    found = augplay.comps_with_unit("DA_Kayn19", cands, sd)
    print(json.dumps(found, ensure_ascii=False, indent=1))
    assert any(r["role"] == "main_carry" for r in found)
    # 巨星能量 on the real candidates: the K/DA comps satisfy it, the 护卫 comps around 贾克斯 (3 K/DA on the side) do not
    cons = augplay.comp_constraints(["DA_KDA19_StarPower"], sd)
    ok = {c["name"]: augplay.comp_satisfies(cons, c, sd)["ok"] for c in cands}
    kda = [n for n in ok if n.startswith("K/DA")]
    jax = [n for n in ok if n.startswith("护卫") and "贾克斯" in n]
    print({n: ok[n] for n in kda + jax})
    assert kda and all(ok[n] for n in kda)
    assert jax and not any(ok[n] for n in jax)

"""Build the per-augment playbook ``cloudpeak/data/augment_plays_<set>.json`` from the season data and the comp guides.

    .venv\\Scripts\\python.exe tools\\augment_plays.py [--set 19] [--out FILE] [--check]

Reads the season data (``data/sets/<set>/setdata.json``) and the comp guides the app already imports
(``data/ext/academy/<set>/comps.yaml``, ``data/ext/metatft/comp-augment-tiers-pbe.json``, ``data/ext/blitz/bundle-<set>.json``);
nothing is sent. ``--check`` writes nothing and exits 1 when the file on disk differs from what would be built.

What one entry says (``cloudpeak.augplay`` reads it; the vocabulary is ``KINDS`` / ``MODES`` below):

* ``kinds``: what the card does, from a fixed vocabulary, the main one first;
* ``unit``: the unit a card hands over when the game decides it (random, the next 1-cost bought, the first 3-star):
  the rule, the pool it comes from, its star now and at the end, by when, and the emblem traits that tell pool units
  apart (``augplay.augment_units`` resolves it during a game);
* ``emblem`` / ``hero`` / ``traits``: the trait of an emblem it gives (or where that trait comes from), the hero
  augment's unit, the traits it is built on;
* ``comp``: what it means for the comp to play (``mode``, ``must_carry_3star``, ``trait_vertical``, ``prefer_traits``,
  ``prefer_units``, ``prefer_style``, ``avoid``, ``note`` in plain Chinese);
* ``sources``: where each claim comes from, by key (``augplay.SOURCES`` holds the pages and the dates they were read):
  ``desc`` is the card's own text, the others are comp guides that list the card (with the carry they are built on);
* ``grants`` / ``grants_need_trait``: the units a trait / emblem card hands over and the trait they count for;
* ``play``: how to play it (``tempo`` from ``TEMPOS``, ``favours`` units, ``take_when``, ``skip_when``);
  ``researched``: True for the unit, emblem, hero and trait cards worked out here and for every card of
  ``tools/augment_research_<set>.py`` (merged last); False for the rest, whose entry is the description's reading only.

The hand-written part is ``SPECIAL`` (the cards whose unit the game decides, and a few that change how a comp is
played); every other card is classified from its tags and its description by ``classify``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cloudpeak.config import DATA_DIR  # noqa: E402

OUT_DIR = Path(__file__).resolve().parents[1] / "cloudpeak" / "data"

KINDS = {
    "unit_3star": "保证一个三星弈子（给的、随机的、下一个买的或第一个升三的）",
    "unit_grant": "给指定的弈子",
    "unit_random": "给随机弈子（不指定是谁）",
    "unit_stream": "之后每回合 / 每次升级再给同一个弈子的复制体",
    "emblem": "给指定羁绊的纹章",
    "emblem_unit_trait": "给所给弈子某个羁绊 / 职业的纹章",
    "emblem_random": "给随机纹章",
    "spatula": "给金铲铲 / 金锅锅 / 冠冕",
    "hero": "英雄海克斯：给该英雄并改变它的技能 / 定位",
    "trait": "羁绊海克斯：加强一个羁绊",
    "trait_quest": "棱彩巡演：羁绊任务",
    "unlock": "和可解锁弈子有关",
    "duplicator": "给英雄复制器",
    "reroll": "给刷新 / 利于搜三星",
    "econ": "给金币 / 利息",
    "xp": "给经验 / 加速升级",
    "items_component": "给散件",
    "items_completed": "给成装",
    "items_artifact": "给神器 / 光明装备 / 特殊装备",
    "combat": "战斗属性",
    "positioning": "站位相关",
    "random_augment": "给一个随机海克斯",
    "board_change": "改变棋盘上的弈子（变形、失去弈子、队伍规模）",
    "not_offered": "不会出现在选择里（另一张海克斯的后续等级）",
}

MODES = {
    "carry_3star": "围绕这个三星弈子当主C组阵容",
    "hero_carry": "围绕英雄海克斯的弈子组阵容",
    "trait_vertical": "这个羁绊做主羁绊（纹章多带一个）",
    "play_trait": "阵容里要有这个羁绊",
    "flex_emblem": "按拿到的纹章选阵容",
    "reroll": "偏向低费搜三星的阵容",
    "fast_level": "偏向速 8 / 速 9 的高费阵容",
    "none": "不偏向任何阵容",
}

# Riot's role of each shop unit (``units[].role`` in MetaTFT's season lookup, read 2026-11-30; key ``metatft_roles``).
# "Tank" roles only; everything else is non-tank. Kept here, not read at run time: the season data does not carry roles.
TANKS = {
    "DA_Alistar19", "DA_Amumu19", "DA_Annie19", "DA_Braum19", "DA_DrMundo19", "DA_Ekko19", "DA_Elise19", "DA_Galio19",
    "DA_Garen19", "DA_Gragas19", "DA_Illaoi19", "DA_KSante19", "DA_Kennen19", "DA_Kobuko19", "DA_Leona19", "DA_Lillia19",
    "DA_Nasus19", "DA_Olaf19", "DA_Rell19", "DA_Renekton19", "DA_Sett19", "DA_Shyvana19", "DA_Swain19", "DA_Taric19",
    "DA_Thresh19", "DA_Tibbers19", "DA_Wukong19", "DA_Yorick19", "DA_Zac19",
}
# Class traits (职业) of the 1-cost tanks, for 前线地基's "与其职业相匹配的纹章"
CLASS_TRAITS = {"DA_Bodyguard19", "DA_Juggernaut19", "DA_Frontman19"}

# The main kind of a card is the first of these it has (a crown is an emblem card before an item card)
PRIORITY = ["not_offered", "hero", "unit_3star", "trait_quest", "trait", "emblem", "emblem_unit_trait", "emblem_random",
            "unit_grant", "spatula", "board_change", "random_augment", "duplicator", "unit_stream", "unit_random", "unlock",
            "items_artifact", "items_completed", "items_component", "xp", "reroll", "econ", "positioning", "combat"]

ITEM_WORDS = {  # component names in the descriptions -> what they say about the carry (display only)
    "反曲之弓": "攻速", "暴风大剑": "物理", "无用大棒": "法强", "女神之泪": "法力", "拳套": "暴击", "锁子甲": "护甲",
    "负极斗篷": "魔抗", "巨人腰带": "生命",
}


def unit_play(aid: str, rule: str, pool: list[str], star_now: int, star_final: int, final_by: Any, certain: bool,
              note: str, *, emblem: dict[str, Any] | None = None, emblem_traits: dict[str, list[str]] | None = None,
              kinds: list[str] | None = None, mode: str = "carry_3star", sources: list[dict[str, Any]] | None = None,
              initial: int | None = None, per_round: int | None = None) -> dict[str, Any]:
    unit: dict[str, Any] = {"rule": rule, "pool": pool, "star_now": star_now, "star_final": star_final, "final_by": final_by,
                            "certain": certain}
    if emblem_traits:
        unit["emblem_traits"] = emblem_traits
    if initial is not None:
        unit["copies_at_pick"] = initial
    if per_round is not None:
        unit["copies_per_round"] = per_round
    return {"kinds": kinds or ["unit_3star"], "unit": unit, "emblem": emblem, "hero": None, "traits": [],
            "comp": {"mode": mode, "must_carry_3star": mode == "carry_3star" and star_final >= 3, "trait_vertical": "from_emblem" if emblem else None,
                     "prefer_traits": "unit_traits", "prefer_units": "unit", "prefer_style": None, "avoid": [], "note": note},
            "sources": sources or [{"key": "desc"}]}


def special(sd: Any) -> dict[str, dict[str, Any]]:
    champs = {c.id: c for c in sd.champions if c.shop_unit}
    emblem_tr = {i.associated_traits[0] for i in sd.items if i.kind == "emblem" and i.associated_traits}

    def pool(cost: int, role: str | None = None, unlockable: bool | None = None) -> list[str]:
        out = []
        for c in sorted(champs.values(), key=lambda c: c.id):
            if c.cost != cost or (unlockable is False and c.unlockable):
                continue
            if role == "tank" and c.id not in TANKS or role == "non_tank" and c.id in TANKS:
                continue
            out.append(c.id)
        return out

    def traits_of(units: list[str], only: set[str] | None = None, last: bool = False) -> dict[str, list[str]]:
        out = {}
        for u in units:
            ts = [t for t in champs[u].traits if t in emblem_tr and (only is None or t in only)]
            if last:
                ts = [champs[u].traits[-1]] if champs[u].traits and champs[u].traits[-1] in emblem_tr else []
            out[u] = ts
        return out

    star_pool = pool(1, "non_tank")
    front_pool = pool(1, "tank")
    back_pool = pool(3, "non_tank")
    ninja = {"key": "tftninja"}
    roles = {"key": "metatft_roles"}
    return {
        "DA_StarOfTheShow": unit_play(
            "DA_StarOfTheShow", "granted_at_pick", star_pool, 2, 3, "3-1", True,
            "选它就定了：拿到的 1 费非坦克 2 星，3-1 再给 6 个 → 必三星。按这个弈子三星当主C玩，纹章的羁绊做主羁绊；阵容表里没有带它的阵容时，"
            "它当前中期主C、按纹章羁绊找后期阵容。",
            emblem={"from": "granted_unit_trait", "count": 1}, emblem_traits=traits_of(star_pool),
            kinds=["unit_3star", "emblem_unit_trait", "unit_grant"], sources=[{"key": "desc"}, ninja, roles], initial=3),
        "DA_BuildABud": unit_play(
            "DA_BuildABud", "random_at_pick", pool(1), 3, 3, "pick", True,
            "选它时就给一个随机 1 费三星。它是三星 1 费主C 或前排时按它组阵容（这个赛季的 1 费三星阵容），不是就当前期过渡、正常选阵容。",
            kinds=["unit_3star", "econ"], mode="carry_3star", sources=[{"key": "desc"}, ninja]),
        "DA_WorththeWait": unit_play(
            "DA_WorththeWait", "random_at_pick", pool(1), 1, 3, {"rounds_after_pick": 8}, True,
            "随机 1 费，之后每回合开始再给一个：不花钱约 8 回合（2-1 选约 3-3）自然三星，自己买到更快。按这个弈子三星当主C 玩。",
            kinds=["unit_3star", "unit_stream"], sources=[{"key": "desc"}, ninja], initial=1, per_round=1),
        "DA_WorththeWaitII": unit_play(
            "DA_WorththeWaitII", "random_at_pick", pool(2), 1, 3, {"rounds_after_pick": 7}, True,
            "两个相同的随机 2 费，之后每回合开始再给一个：不花钱约 7 回合（2-1 选约 3-2）自然三星。按这个 2 费三星当主C 玩。",
            kinds=["unit_3star", "unit_stream"], sources=[{"key": "desc"}], initial=2, per_round=1),
        "DA_ConstructACompanion": unit_play(
            "DA_ConstructACompanion", "next_1cost_bought", pool(1), 3, 3, "next_purchase", True,
            "下一个买的 1 费直接三星：先想好要哪套 1 费三星阵容，再买那套的 1 费主C（MetaTFT 的 K/DA 妮蔻、卡莎、阿狸攻略都标 S）。",
            kinds=["unit_3star", "econ"], sources=[{"key": "desc"}, ninja]),
        "DA_ForgeAFriend": unit_play(
            "DA_ForgeAFriend", "next_1cost_bought", pool(1), 3, 3, "next_purchase", True,
            "下一个买的 1 费直接三星（4-2 才出）：买目标阵容里最需要三星的 1 费，通常是前排或 1 费主C。",
            kinds=["unit_3star", "econ"], sources=[{"key": "desc"}, ninja]),
        "DA_18_WeightTheWorth": unit_play(
            "DA_18_WeightTheWorth", "first_3star", [], 3, 3, "first_3star", True,
            "第一个升三星的弈子之后每回合再给一个复制体：选它就走低费搜三星的阵容，第一个三星就是主C；送来的复制体卖钱或再做一个三星。",
            kinds=["unit_3star", "unit_stream", "reroll", "duplicator"], mode="reroll", sources=[{"key": "desc"}, ninja]),
        "DA_FrontlineFoundation": unit_play(
            "DA_FrontlineFoundation", "granted_at_pick", front_pool, 2, 2, None, False,
            "给一个 2 星 1 费坦克和它职业的纹章：前排有了，纹章的职业（护卫 / 主宰 / 主唱）偏向做大；不保证三星，不当主C。",
            emblem={"from": "granted_unit_class", "count": 1}, emblem_traits=traits_of(front_pool, only=CLASS_TRAITS),
            kinds=["unit_grant", "emblem_unit_trait"], mode="flex_emblem", sources=[{"key": "desc"}, ninja, roles], initial=3),
        "DA_BacklineBlueprint": unit_play(
            "DA_BacklineBlueprint", "granted_at_pick", back_pool, 1, 1, None, False,
            "给一个 3 费非坦克和它最后一个羁绊的纹章：按纹章选阵容，给的弈子能当副C就带上；不保证三星。",
            emblem={"from": "granted_unit_last_trait", "count": 1}, emblem_traits=traits_of(back_pool, last=True),
            kinds=["unit_grant", "emblem_unit_trait"], mode="flex_emblem", sources=[{"key": "desc"}, ninja, roles], initial=1),
    }


SPECIAL_MODES: dict[str, tuple[list[str], str, str, list[str]]] = {
    # id: (kinds, mode, note, avoid) for cards that are not about a unit but change which comp to play
    "DA_DoubleTrouble": (["reroll", "combat"], "reroll", "恰好两个同名弈子加属性，升三星送一个 2 星：低费搜三星的阵容（两个三星同名更好）。", []),
    "DA_EarlyLearnings": (["combat", "reroll"], "reroll", "加成随回合涨、1 费双倍：1 费搜三星的阵容（MetaTFT 的凯隐速 5 搜牌攻略以它命名）。", []),
    "DA_NoScoutNoPivot": (["combat", "board_change"], "reroll", "上场后不能下场或卖：早定阵容，适合搜三星、不换阵容的打法。", []),
    "DA_DuplicatorDeal": (["duplicator", "board_change"], "fast_level", "给 3 个复制器但不能再升三星：不要走搜三星的阵容，走 2 星高费阵容。", ["reroll"]),
    "DA_HeroicGrabBag": (["duplicator", "econ"], "reroll", "两个次级复制器（3 费及以下）：利于低费搜三星。", []),
    "DA_HeroicGrabBagPlus": (["duplicator", "econ"], "reroll", "两个次级复制器（3 费及以下）：利于低费搜三星。", []),
    "DA_HeroicGrabBagPlusPlus": (["duplicator", "econ"], "reroll", "两个次级复制器（3 费及以下）：利于低费搜三星。", []),
    "DA_TeamBuilding": (["duplicator"], "reroll", "次级复制器（3 费及以下）两个：利于低费搜三星。", []),
    "DA_PrismaticTicket": (["reroll"], "reroll", "刷新有几率返还：搜牌越多越赚，偏向搜三星阵容。", []),
    "DA_InvestmentStrategy": (["econ", "combat"], "none", "吃利息加生命：存钱打法，不偏向阵容。", []),
    "DA_InvestmentStrategyI": (["econ", "combat"], "none", "吃利息加生命：存钱打法，不偏向阵容。", []),
    "DA_LateGameScaling": (["xp", "combat"], "fast_level", "每回合经验、5 费加成：速 8 / 速 9 的 5 费阵容。", []),
    "DA_GildedSteel": (["unit_random", "combat"], "fast_level", "给两个 5 费、上 5 费时其他弈子减伤：带 5 费的高费阵容。", []),
    "DA_LateGameSpecialist": (["econ"], "fast_level", "9 级给 27 金：速 9 阵容。", []),
    "DA_EpicRolldown": (["reroll"], "fast_level", "8 级给 20 次刷新：速 8 阵容。", []),
    "DA_MaxBuild": (["reroll", "duplicator"], "fast_level", "刷新加 9 级给复制器：速 9 阵容。", []),
    "DA_GoingLong": (["xp", "econ"], "fast_level", "不吃利息、每场给经验：快速升级，走速 8 阵容。", []),
    "DA_Hustler": (["econ"], "none", "不吃利息、每回合给钱：边花边打，不偏向阵容。", []),
    "DA_TimeSkip": (["xp"], "fast_level", "三回合禁商店后给 32 经验：直接升级，走高费阵容。", []),
    "DA_19_AimHigh": (["unlock", "items_completed"], "fast_level", "买可解锁 5 费给推荐装：走带可解锁 5 费的阵容。", []),
    "DA_19_RareCollection": (["unlock", "combat"], "none", "每个不同的可解锁弈子加属性：多解锁、多上可解锁弈子。", []),
    "DA_CursedCrown": (["board_change", "combat"], "none", "人口 +2：多一个羁绊或主C，任何阵容都行；输了掉血翻倍。", []),
    "DA_Dummify": (["board_change", "unit_random"], "none", "失去所有弈子，换一个大假人和随机 2 星 2 费非坦克：重新组阵容。", []),
    "DA_Recombobulator": (["board_change", "econ"], "none", "棋盘上弈子变成高一费的随机弈子：阵容会被打乱，按变出来的弈子重选。", []),
    "DA_PandorasBox": (["board_change", "random_augment", "items_completed"], "none", "棋盘弈子变成高一费随机弈子并重铸装备：阵容会被打乱，按结果重选。", []),
    "DA_SoloLeveling": (["board_change", "combat"], "none", "五个回合只上一个弈子：选最强的单体，之后正常组阵容。", []),
    "DA_Cloning": (["unit_stream"], "reroll", "每场复制场上随机一个弈子：场上弈子种类少更容易出三星（MetaTFT 的玛尔扎哈攻略标 S）。", []),
    "DA_Pilfer": (["unit_stream", "econ"], "none", "复制对手第一个被杀的弈子：不偏向阵容。", []),
    "DA_Expedition": (["board_change", "econ"], "none", "每回合失去备战席最右的弈子：备战席别放要的弈子；不偏向阵容。", []),
    "DA_StandUnited": (["combat"], "none", "每个激活的非单人羁绊加属性：多羁绊铺开的阵容更好。", []),
    "DA_BronzeForLifeI": (["combat"], "none", "每个铜级羁绊加伤害：多羁绊铺开、不做大一个羁绊。", []),
    "DA_BronzeForLifeII": (["combat"], "none", "每个铜级羁绊加伤害：多羁绊铺开、不做大一个羁绊。", []),
    "DA_BattleOfTheBands": (["combat", "trait"], "none", "两个以上激活乐队加属性：阵容里有两个乐队羁绊。", []),
    "DA_VerticalityI": (["combat", "trait"], "none", "同羁绊友军越多越强：做大一个羁绊的阵容（MetaTFT 的金克丝离子火花攻略标 S）。", []),
    "DA_VerticalityII": (["combat", "trait"], "none", "同羁绊友军越多越强：做大一个羁绊的阵容。", []),
    "DA_VerticalityIII": (["combat", "trait"], "none", "同羁绊友军越多越强：做大一个羁绊的阵容。", []),
    "DA_FighterFlight": (["combat"], "none", "战士和刺客加攻速：主C是战士 / 刺客的阵容（Blitz 的舞者 · 佛耶戈列为常用）。", []),
    "DA_FighterFlightII": (["combat"], "none", "战士和刺客加攻速：主C是战士 / 刺客的阵容（Blitz 的舞者 · 佛耶戈列为常用）。", []),
    "DA_MissedConnections": (["unit_random"], "reroll", "每个 1 费各给一个：1 费搜三星的阵容。", []),
    "DA_ClutteredMind": (["unit_random", "xp"], "none", "四个 1 费、备战席满时给经验：不偏向阵容。", []),
    "DA_DuoQueue": (["unit_random", "items_component"], "fast_level", "两个随机 5 费：高费阵容。", []),
    "DA_OneTwoFive": (["unit_random", "items_component"], "none", "一个随机 5 费和散件：不偏向阵容。", []),
    "DA_ThreeStepsAhead": (["unit_random", "items_component"], "none", "输了给 5 费和散件：不偏向阵容。", []),
}


# What each trait augment does, in a few words (from its own text, 2026-11-29 season data), and for 小分队 the most
# units of its trait it wants fielded. The playbook's reason reads "<name>：<short>，玩<trait>".
TRAIT_SHORT: dict[str, tuple[str, int | None]] = {
    "DA_Augment19_Heartsteel_BigSolo": ("心之钢本命吃 150% 心之钢加成", None),
    "DA_Augment19_Heartsteel_SmallSquad": ("只上 3 个以内心之钢时加成 +125%", 3),
    "DA_Augment19_Manager_StakeholderMeeting": ("经纪人格加强，4 回合后送蕾欧娜和 2 个天才", None),
    "DA_Augment19_Manager_StakeholderMeetingLate": ("经纪人格加强，送蕾欧娜和 2 个天才", None),
    "DA_Choreographer19_DanceParty": ("赢了按存活弈子掉金币，编舞师越多越高", None),
    "DA_Classical19_CombatAugment": ("最先阵亡的 3 名友军变雕像沉醉敌人", None),
    "DA_DemonVision19_Deathbringer": ("摇滚恶魔击杀给地狱偶像叠属性", None),
    "DA_DemonVision19_RockAllNite": ("摇滚恶魔加双攻，偶像活得越久越高", None),
    "DA_Glitterbomb19_RerollExe": ("每阶段免费刷新，热度越高越多，送 2 星吉格斯", None),
    "DA_Heavenscale19_TheImmortalJourney": ("送霞、朔极之矛和 10 金", None),
    "DA_IonicSpark19_ForeverBurningBrighter": ("离子火花加双攻，礼物越多越高", None),
    "DA_IonicSpark19_LightUpTheSky": ("每 3 秒打血最多的 3 个敌人，离子火花越多越痛", None),
    "DA_IonicSpark19_OurHeartsAligned": ("离子火花耗蓝给全体离子火花护盾", None),
    "DA_Jazz19_DigOnThis": ("爵士乐加成 ×1.5", None),
    "DA_KDA19_RunningWild": ("最强 2 个 K/DA 开战拿临时推荐装", None),
    "DA_KDA19_StarPower": ("K/DA 升2星送K/DA弈子", None),
    "DA_Oceansong19_EconAugment": ("被乐器强化的海之歌弈子每场有几率掉战利品", None),
    "DA_Pentakill19_GatheringStorm": ("五杀乐队处决叠永久生命", None),
    "DA_Renegade19_HighRolling": ("非主流击杀掉战利品，暴击越高越多", None),
    "DA_Swiftstriker19_DeathByAThousandCuts": ("迅击鼓手攻击 250 / 1000 次各给成装锻造器和 12 金", None),
    "DA_TrueDamage19_PainIntoPassion": ("A 面攒珠光贵气加攻速生命，B 面输了给 3 金", None),
}


def _named_units(zh: str, sd: Any, exclude: str | None = None) -> list[str]:
    """The shop units a card's text names (【瑟提】, 【烈娜塔】 for 烈娜塔·戈拉斯克), in order, once each: a trait card hands them
    over with 获得 or 提供, now or after some rounds."""
    shop = [c for c in sd.champions if c.shop_unit]
    out: list[str] = []
    for name in re.findall(r"【([^】]+)】", zh):
        hit = next((c.id for c in shop if c.name("zh_cn") == name), None)
        if hit is None and len(name) >= 2:
            pre = [c.id for c in shop if c.name("zh_cn").startswith(name)]
            hit = pre[0] if len(pre) == 1 else None
        if hit and hit != exclude and hit not in out:
            out.append(hit)
    return out


def _names(sd: Any) -> tuple[dict[str, str], dict[str, str]]:
    return {c.id: c.name("zh_cn") for c in sd.champions}, {t.id: t.name("zh_cn") for t in sd.traits}


TEMPOS = {  # ``play.tempo``: how the comps a card is played in level and roll
    "reroll_1": "1 费三星：5 级慢 D（3-1 前后搜到三星）",
    "reroll_2": "2 费三星：6 级慢 D",
    "reroll_3": "3 费三星：7 级慢 D",
    "fast8": "速 8：4 费主C，4-1 / 4-2 上 8 级 D 牌",
    "fast9": "速 9：5 费主C，存钱上 9 级再 D",
    "standard": "标准运营：跟着等级曲线升人口",
}


def _style(text: Any) -> str | None:
    """A comp guide's style -> a ``TEMPOS`` key: TFT Academy's "1 费赌" / "4-Cost 速8", MetaTFT's title "Lvl 6 reroll",
    Blitz's strategy "roll_6" / "fast_9"."""
    s = str(text or "").lower()
    for pat, key in ((r"1 费赌|roll_5|lvl 5", "reroll_1"), (r"2 费赌|roll_6|lvl 6", "reroll_2"), (r"3 费赌|roll_7|lvl 7", "reroll_3"),
                     (r"速9|fast_9|fast_10|lvl 9|9 push", "fast9"), (r"速8|fast_8|lvl 8|8 push", "fast8"), (r"standard", "standard")):
        if re.search(pat, s):
            return key
    return None


# The categories whose play is worked out here (unit, emblem, hero and trait cards); the others carry ``researched: false``
# and a play block to fill (docs/augment_plays.md says how).
RESEARCHED_KINDS = {"not_offered", "unit_3star", "hero", "trait", "trait_quest", "emblem", "emblem_unit_trait", "emblem_random", "unit_grant"}


def _play(aid: str, e: dict[str, Any], sd: Any, guides: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """``play``: {tempo (a ``TEMPOS`` key), tempo_text, favours (units: the comps' carries that list the card, the units it
    is about), take_when, skip_when} for a researched card; the same keys with None for the others."""
    champs = {c.id: c for c in sd.champions}
    rows = guides.get(aid) or []
    styles = [r["style"] for r in rows if r.get("style")]
    mode = e["comp"]["mode"]
    unit = e.get("unit") or {}
    tempo = min(styles, key=lambda s: (-styles.count(s), styles.index(s))) if styles else None  # most listed, first on a tie
    hero = e.get("hero")
    if mode == "carry_3star":
        pool_costs = {champs[u].cost for u in unit.get("pool") or [] if u in champs}
        tempo = {1: "reroll_1", 2: "reroll_2", 3: "reroll_3"}.get(min(pool_costs) if pool_costs else 1, "reroll_1")
    elif mode == "hero_carry" and hero in champs and not tempo:
        tempo = {1: "reroll_1", 2: "reroll_2", 3: "reroll_3"}.get(champs[hero].cost, "fast8")
    favours = []
    for u in ([hero] if hero else []) + list(e["comp"].get("prefer_units") or []) + [r["carry"] for r in rows if r.get("carry")]:
        if u and u in champs and u not in favours:
            favours.append(u)
    t = e["comp"].get("trait_vertical") or next(iter(e["comp"].get("prefer_traits") or []), None)
    tn = next((x.name("zh_cn") for x in sd.traits if x.id == t), t) if t else None
    take, skip = {
        "carry_3star": ("看到就拿：保证的三星前中期就能打，阵容按它定。", "只有手里已经有别的三星低费主C、两个三星用不上时才让给别的卡。"),
        "hero_carry": ("已经有这个弈子或它的羁绊、或开局没方向时拿。", "手里是别的成型方向、这个弈子进不了阵容时跳过。"),
        "trait_vertical": (f"手里已经有{tn}弈子 / 纹章，或开局没方向时拿。", f"已经在玩不带{tn}的阵容、转过去要卖掉成型的棋子时跳过。"),
        "play_trait": (f"阵容里本来就有少量{tn}时拿。", f"阵容里没有{tn}时跳过。"),
        "flex_emblem": ("前期没定方向时拿：按给到的纹章选阵容。", "已经定好阵容、纹章大概率用不上时跳过。"),
        "reroll": ("已经在走低费搜三星的阵容时拿。", "走速 8 / 速 9 的高费阵容时跳过。"),
        "fast_level": ("走速 8 / 速 9 的高费阵容时拿。", "在走低费搜三星的阵容时跳过。"),
    }.get(mode, (None, None))
    return {"tempo": tempo, "tempo_text": TEMPOS.get(tempo) if tempo else None, "favours": favours, "take_when": take, "skip_when": skip}


def guide_index(set_key: str) -> dict[str, list[dict[str, Any]]]:
    """{augment id: [{key, carry, tier}]}: the comp guides (imported by the app) that list the card."""
    out: dict[str, list[dict[str, Any]]] = {}
    academy = DATA_DIR / "ext" / "academy" / set_key / "comps.yaml"
    if academy.exists():
        import yaml

        for c in (yaml.safe_load(academy.read_text(encoding="utf-8")) or {}).get("comps") or []:
            carry = next((u["id"] for u in c.get("units") or [] if u.get("role") == "carry"), None)
            for a in c.get("augments") or []:
                out.setdefault(a, []).append({"key": "academy_comps", "carry": carry, "tier": c.get("tier"), "style": _style(c.get("style"))})
    guides = DATA_DIR / "ext" / "metatft" / "comp-augment-tiers-pbe.json"
    if guides.exists():
        bundle = json.loads((DATA_DIR / "ext" / "metatft" / f"bundle-{set_key}.json").read_text(encoding="utf-8"))
        carries = {str(c.get("id")): next((b.get("unit") for b in c.get("builds") or [] if isinstance(b, dict)), None)
                   for c in bundle.get("comps") or []}
        for cid, v in (json.loads(guides.read_text(encoding="utf-8")).get("results") or {}).items():
            for a in v.get("augments") or []:
                out.setdefault(a["id"], []).append({"key": "metatft_guides", "carry": carries.get(str(cid)), "tier": a.get("tier"),
                                                    "style": _style(v.get("source_title"))})
    blitz = DATA_DIR / "ext" / "blitz" / f"bundle-{set_key}.json"
    if blitz.exists():
        for c in json.loads(blitz.read_text(encoding="utf-8")).get("comps") or []:
            carry = next(iter(c.get("carry_units") or []), None)
            for a in c.get("augments") or []:
                out.setdefault(a, []).append({"key": "blitz_comps", "carry": carry, "tier": None,
                                              "style": _style((c.get("strategy") or {}).get("type"))})
    for rows in out.values():  # one row per (source, carry)
        seen, keep = set(), []
        for r in rows:
            k = (r["key"], r["carry"])
            if k not in seen:
                seen.add(k)
                keep.append(r)
        rows[:] = keep
    return out


def _sources(aid: str, guides: dict[str, list[dict[str, Any]]], extra: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    rows = list(extra or [{"key": "desc"}])
    by_key: dict[str, list[str]] = {}
    for r in guides.get(aid) or []:
        by_key.setdefault(r["key"], [])
        if r["carry"] and r["carry"] not in by_key[r["key"]]:
            by_key[r["key"]].append(r["carry"])
    for k, carries in sorted(by_key.items()):
        rows.append({"key": k, "carries": carries})
    return rows


def classify(aug: Any, sd: Any, guides: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    from cloudpeak.augments import augment_grants, hero_unit

    champ_name, trait_name = _names(sd)
    zh = aug.desc.get("zh_cn", "") or ""
    tags = set(aug.tags)
    manual = set(aug.manual_tags)
    kinds: list[str] = []
    entry: dict[str, Any] = {"kinds": kinds, "unit": None, "emblem": None, "hero": None, "traits": list(aug.associated_traits)}
    comp = {"mode": "none", "must_carry_3star": False, "trait_vertical": None, "prefer_traits": [], "prefer_units": [],
            "prefer_style": None, "avoid": [], "note": ""}
    if "Augment.ExcludeFromCatalog" in tags:
        kinds.append("not_offered")
        comp["note"] = "另一张海克斯（金字塔骗局）传给对手的后续等级，选择里不会出现。"
        return {**entry, "comp": comp, "sources": _sources(aug.id, guides)}
    g = augment_grants(aug, sd)
    hero = hero_unit(aug, sd)
    if hero:
        kinds.append("hero")
        entry["hero"] = hero
        traits = [t for t in next((c.traits for c in sd.champions if c.id == hero), [])]
        comp.update(mode="hero_carry", prefer_units=[hero], prefer_traits=traits,
                    note=f"英雄海克斯：给{champ_name.get(hero, hero)}并改它的定位，按{champ_name.get(hero, hero)}当主C组阵容，"
                         f"带它的羁绊（{'、'.join(trait_name.get(t, t) for t in traits)}）。")
        if aug.id == "DA_Annie19_HeroAugment":
            comp["prefer_units"] = [hero, "DA_Tibbers19"]
            comp["note"] += "同时解锁提伯斯，安妮跳到提伯斯身上。"
    shop = {c.id for c in sd.champions if c.shop_unit}
    named = [u for u in g["units"] if u["id"] != hero and u["id"] in shop]  # a training dummy is no unit to play
    if not g["emblems"] and aug.associated_traits and re.search(r"获得1个【[^】]+纹章】", zh):
        # 【大触打击乐纹章】 is the emblem of 酷炫节拍 (the item and the trait are named apart): the card's own trait
        g["emblems"] = [{"item": None, "trait": aug.associated_traits[0], "count": 1}]
    if g["emblems"]:
        kinds.append("emblem")
        tid = g["emblems"][0]["trait"]
        entry["emblem"] = {"trait": tid, "count": g["emblems"][0]["count"]}
    if named:
        kinds.append("unit_grant")
    if g["trait_units"]:
        kinds.append("unit_random")
    if "PrismaticTour" in " ".join(aug.tags) or "棱彩任务" in zh:
        kinds.insert(0, "trait_quest")
        need = max(g["needs"].values()) if g["needs"] else None
        t = aug.associated_traits[0] if aug.associated_traits else None
        comp.update(mode="trait_vertical", trait_vertical=t, prefer_traits=[t] if t else [],
                    note=f"棱彩任务：{trait_name.get(t, t)}" + (f"要做到 {need} 才完成" if need else "的任务要做大才完成")
                         + f"，只玩{trait_name.get(t, t)}做大的阵容。")
        comp["short"] = f"{trait_name.get(t, t)}棱彩任务" + (f"（{need} {trait_name.get(t, t)}）" if need else "")
        entry["grants"] = []
        entry["grants_need_trait"] = t
    elif g["emblems"] and aug.associated_traits:
        t = g["emblems"][0]["trait"]
        units = "、".join(f"{u['star']}星" * (u['star'] > 1) + champ_name.get(u["id"], u["id"]) for u in named)
        comp.update(mode="trait_vertical", trait_vertical=t, prefer_traits=[t], prefer_units=[u["id"] for u in named],
                    note=f"{trait_name.get(t, t)}纹章 + 装备 + {units}：{trait_name.get(t, t)}做主羁绊（纹章多带一个）；"
                         f"送的弈子只在带{trait_name.get(t, t)}的阵容里算。")
        comp["short"] = f"给{trait_name.get(t, t)}纹章和{units}"
        entry["grants"] = [u["id"] for u in named]
        entry["grants_need_trait"] = t
    elif aug.associated_traits and not hero:
        # A trait augment is played with its trait as the vertical: the units it hands over are there to start that
        # trait, so they count only for comps that play it (巨星能量's 莉莉娅 is K/DA + 护卫: no reason for 护卫 · 贾克斯)
        kinds.insert(0, "trait")
        ts = list(aug.associated_traits)
        t = ts[0]
        named_ids = _named_units(zh, sd, exclude=hero)
        short, cap = TRAIT_SHORT.get(aug.id, (None, None))
        tn = trait_name.get(t, t)
        units = "、".join(champ_name.get(u, u) for u in named_ids)
        if cap:  # 小分队: 3 or fewer of the trait fielded
            comp.update(mode="play_trait", prefer_traits=ts, prefer_units=named_ids, max_trait_count=cap,
                        note=f"{short}：{tn}只上 {cap} 个以内，当小羁绊配别的主羁绊" + (f"；送的{units}只在带{tn}的阵容里算" if units else "") + "。")
        else:
            comp.update(mode="trait_vertical", trait_vertical=t, prefer_traits=ts, prefer_units=named_ids,
                        note=f"{short or '羁绊海克斯'}：玩{tn}，{tn}做主羁绊" + (f"；送的{units}只在带{tn}的阵容里算" if units else "") + "。")
        comp["short"] = short
        entry["grants"] = named_ids
        entry["grants_need_trait"] = t
    if not aug.associated_traits and ("GrantsEmblem" in tags or "随机纹章" in zh or "随机羁绊的纹章" in zh):
        kinds.append("emblem_random")
        if comp["mode"] == "none":
            comp.update(mode="flex_emblem", note="随机纹章：按拿到的纹章选能多带一个该羁绊的阵容（纹章评分按读到的纹章算）。")
    if "金铲铲" in zh or "金锅锅" in zh or "冠冕" in zh:
        kinds.append("spatula")
    if "RandomAugment" in " ".join(aug.tags):
        kinds.append("random_augment")
        comp["note"] = comp["note"] or "给一个随机海克斯：看给到的那张再说，本身不偏向阵容。"
    if re.search(r"随机\S{0,6}弈子|\d费弈子|一组弈子|价值\d+金币的随机弈子|弈子空投|同费用弈子|拥有同一羁绊的弈子", zh) and "unit_random" not in kinds:
        kinds.append("unit_random")
    if re.search(r"(?:升级时|每回合|每场)\S{0,12}(?:弈子|复制体|副本)|复制体", zh) and "unit_stream" not in kinds:
        kinds.append("unit_stream")
    if "复制器" in zh:
        kinds.append("duplicator")
    if re.search(r"经验", zh) or "Augment.Property.GrantsXP" in tags:
        kinds.append("xp")
    if re.search(r"商店刷新|次(?:免费)?刷新|免费刷新|刷新次数|商店刷新", zh) or "Reroll" in tags:
        kinds.append("reroll")
    if re.search(r"金币|利息", zh):
        kinds.append("econ")
    item_kinds = {i.name("zh_cn"): i.kind for i in sd.items}
    granted = {item_kinds.get(n) for n in re.findall(r"【([^】]+)】", zh)}  # every item the text names, now or later
    if granted & {"artifact", "radiant", "other"} or re.search(r"神器|光明", zh):
        kinds.append("items_artifact")
    if "completed" in granted or re.search(r"成装|由【[^】]+】合成|锻造器", zh):
        kinds.append("items_completed")
    if "component" in granted or re.search(r"基础装备", zh):
        kinds.append("items_component")
    if any(t.startswith("Positioning.") for t in tags) or re.search(r"前排|后排|同一排|邻格|格内", zh):
        kinds.append("positioning")
    if "combat" in manual or re.search(r"物理加成|法术加成|生命值|攻击速度|护甲|伤害增幅|吸血|暴击", zh):
        kinds.append("combat")
    if "可解锁" in zh:
        kinds.append("unlock")
    if "econ" in manual and not kinds:
        kinds.append("econ")
    if not kinds:
        kinds.append("combat" if "combat" in manual else "econ")
    seen: set[str] = set()
    entry["kinds"] = sorted((k for k in kinds if not (k in seen or seen.add(k))), key=lambda k: PRIORITY.index(k) if k in PRIORITY else len(PRIORITY))
    if aug.id in SPECIAL_MODES:
        k, mode, note, avoid = SPECIAL_MODES[aug.id]
        entry["kinds"] = k + [x for x in entry["kinds"] if x not in k]
        comp.update(mode=mode, note=note, avoid=avoid)
        if mode == "reroll":
            comp["prefer_style"] = "reroll"
        elif mode == "fast_level":
            comp["prefer_style"] = "fast"
    if not comp["note"]:
        comp["note"] = _generic_note(entry["kinds"], zh)
    xp = [int(n) for n in re.findall(r"(\d+)\s*经验", zh)]
    if comp["mode"] == "none" and not comp["prefer_style"] and "xp" in entry["kinds"] and xp and max(xp) >= 10:
        # 10 XP or more at once (升级咯！, 银汤匙, 知识下载 ...): a level ahead, a lean, not a comp
        comp["prefer_style"] = "fast"
        comp["note"] += "一次给 10 经验以上：略偏快速升级的阵容。"
    return {**entry, "comp": comp, "sources": _sources(aug.id, guides)}


def _generic_note(kinds: list[str], zh: str) -> str:
    first = kinds[0]
    words = [w for w in ITEM_WORDS if w in zh]
    if first.startswith("items"):
        what = "、".join(words)
        return "装备类" + (f"（{what}）" if what else "") + "：给的装备进装备评分（谁吃这件装备），不单独决定阵容。"
    return {
        "econ": "经济 / 资源类：不偏向阵容。",
        "reroll": "刷新类：给免费刷新，任何阵容都能用，不偏向阵容。",
        "xp": "经验类：加快升级，不偏向阵容。",
        "combat": "战斗属性：全队加属性，不偏向阵容。",
        "positioning": "站位类：按描述摆位置，不偏向阵容。",
        "unit_random": "随机弈子：给的是谁不定，不偏向阵容（给到的弈子会在棋盘上读到）。",
        "unit_stream": "持续给弈子：给的是谁不定，不偏向阵容。",
        "spatula": "金铲铲 / 金锅锅类：做纹章或冠冕，按做出的纹章选阵容。",
        "duplicator": "复制器：复制一个想升星的弈子，不偏向阵容。",
    }.get(first, "不偏向任何阵容。")


def load_research(set_key: str) -> dict[str, dict[str, Any]]:
    """``RESEARCH`` of tools/augment_research_<set>.py (empty without the file)."""
    import importlib.util

    path = Path(__file__).resolve().parent / f"augment_research_{set_key}.py"
    if not path.exists():
        return {}
    spec = importlib.util.spec_from_file_location(f"augment_research_{set_key}", path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return dict(getattr(mod, "RESEARCH", {}) or {})


def _merge(e: dict[str, Any], r: dict[str, Any]) -> None:
    """A researched entry over a generated one: ``kinds`` replaced, ``comp`` / ``play`` updated key by key, the sources
    added as ``research`` rows (the page stays in the research file: the data file names no host), ``researched`` set."""
    bad = [k for k in r.get("kinds") or [] if k not in KINDS]
    mode = (r.get("comp") or {}).get("mode")
    tempo = (r.get("play") or {}).get("tempo")
    if bad or (mode and mode not in MODES) or (tempo and tempo not in TEMPOS):
        raise SystemExit(f"research entry outside the vocabulary: kinds {bad}, mode {mode}, tempo {tempo}")
    if r.get("kinds"):
        e["kinds"] = list(r["kinds"])
    e["comp"].update(r.get("comp") or {})
    e["play"].update(r.get("play") or {})
    if e["play"].get("tempo"):
        e["play"]["tempo_text"] = TEMPOS[e["play"]["tempo"]]
    for s in r.get("sources") or []:
        e["sources"].append({"key": "research", "read": s.get("read"), "claim": s.get("claim")})
    e["researched"] = True


def build(set_key: str) -> dict[str, Any]:
    from cloudpeak.setdata import load_setdata

    sd = load_setdata(set_key)
    if sd is None:
        raise SystemExit(f"no season data for set {set_key}: sync it first")
    guides = guide_index(set_key)
    specials = special(sd)
    research = load_research(set_key)
    unknown = sorted(set(research) - {a.id for a in sd.augments})
    if unknown:
        raise SystemExit(f"tools/augment_research_{set_key}.py names augments the season data does not have: {unknown}")
    augments: dict[str, Any] = {}
    for aug in sorted(sd.augments, key=lambda a: a.id):
        if aug.id in specials:
            e = specials[aug.id]
            e["sources"] = _sources(aug.id, guides, e["sources"])
        else:
            e = classify(aug, sd, guides)
        e.setdefault("grants", [])
        e.setdefault("grants_need_trait", None)
        e["comp"].setdefault("short", None)
        e["researched"] = e["kinds"][0] in RESEARCHED_KINDS or (e["comp"]["mode"] == "carry_3star")
        e["play"] = _play(aug.id, e, sd, guides) if e["researched"] else \
            {"tempo": None, "tempo_text": None, "favours": [], "take_when": None, "skip_when": None}
        if aug.id in research:
            _merge(e, research[aug.id])
        augments[aug.id] = e
    return {
        "set": set_key,
        "version": 1,
        "built": "2026-11-30",
        "season_data": {"patch": sd.patch, "fetched_at": sd.fetched_at, "augments": len(sd.augments)},
        "kinds": KINDS,
        "modes": MODES,
        "tempos": TEMPOS,
        "augments": augments,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", default="19")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    out = args.out or OUT_DIR / f"augment_plays_{args.set}.json"
    text = json.dumps(build(args.set), ensure_ascii=False, indent=1) + "\n"
    if args.check:
        same = out.exists() and out.read_text(encoding="utf-8") == text
        print("up to date" if same else f"differs: {out}")
        return 0 if same else 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out} ({len(json.loads(text)['augments'])} augments)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

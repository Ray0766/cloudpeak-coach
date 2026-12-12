"""A player-supplied S19 guide. Its snapshot is separate from measured ladder stats."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import compcard, layouts
from .comps import Lookup
from .models import SetData

if TYPE_CHECKING:
    from .panel import PanelInput


KEY = "featured:sona17"
SONA, MUNDO, MEL = "DA_Sona19", "DA_DrMundo19", "DA_Mel19"
KDA = "DA_KDA19"
# Front to back, zero-based: the 10 occupied hexes in the supplied late-game screenshot.
POSITIONS = {
    "DA_Garen19": 0, "DA_Swain19": 1, "DA_KSante19": 2, "DA_Galio19": 3, "DA_Leona19": 4, MUNDO: 5,
    "DA_Smeech19": 13, "DA_19_Ahri": 21, MEL: 25, SONA: 27,
}
# The equipped icons on the board, in board order. Keep optional items separate.
BUILDS = {
    SONA: ("主C", ("DA_BlueBuff", "DA_GuinsoosRageblade", "DA_AdaptiveHelm")),
    MUNDO: ("主坦", ("DA_GargoyleStoneplate", "DA_WarmogsArmor", "DA_Crownguard")),
    MEL: ("副C", ("DA_VoidStaff", "DA_RedBuff", "DA_SpearOfShojin")),
}
ALTERNATIVES = {
    SONA: ("DA_ArchangelsStaff", "DA_RabadonsDeathcap", "DA_HextechGunblade"),
    MUNDO: ("DA_SpiritVisage", "DA_ProtectorsVow", "DA_SteadfastHeart"),
}


def _guide(lk: Lookup) -> dict[str, Any] | None:
    if str(lk.setdata.set_key) != "19" or not POSITIONS.keys() <= lk.champs.keys():
        return None
    units = []
    for uid, pos in POSITIONS.items():
        role, build = BUILDS.get(uid, (None, ()))
        row, col = divmod(pos, compcard.GRID_COLS)
        units.append({"id": uid, "name": lk.unit_name(uid), "cost": lk.cost(uid), "star": None,
                      "pos": pos, "row": row, "col": col, "build_role": role, "carry": uid in (SONA, MEL),
                      "items": [compcard._item(i, lk) for i in build if i in lk.items]})
    board = {**compcard._grid(), "cells": compcard._cells(POSITIONS.items()), "source": "featured"}
    placed = layouts.apply_saved({"key": KEY, "units": units, "board": board})
    by_id = {u["id"]: u for u in placed["units"]}
    # Sona guests K/DA. The screenshot reports its combined star count, not six bodies.
    # The lobby-specific Collab members cannot be inferred from a static screenshot.
    traits = compcard._traits(list(POSITIONS), None, lk, {SONA: [KDA]})
    for t in traits:
        if t["id"] == KDA:
            t.update(count=6, tier=compcard._tier(6, lk.traits[KDA].breakpoints))
    return {
        **placed, "card": KEY, "ids": [KEY], "name": "合奏十七 · 娑娜", "source": "featured",
        "tier": "S", "style": "速升8级", "difficulty": "困难",
        "tags": ["合奏琴女十七", "琴女", "娑娜", "合奏", "十七", "合奏17", "琴女合奏", "Sona",
                 "合奏琴女", "琴女合奏十七", "琴女合奏17", "合奏琴女17", "合奏107", "速十", "速10"],
        "carry": by_id[SONA], "tank": by_id[MUNDO], "secondary": by_id[MEL], "traits": traits,
        "snapshot": "云顶大数据 · S19 截图，时间与样本未知",
        "snapshot_stats": {"avg_place": 3.02, "top4": 0.717, "win": 0.448, "pick_raw": 0.07},
        "tips": [
            "前期按本局名单开 3 合奏过渡，优先经济强化。能连胜再追 5 合奏，血量吃紧先在 8 级稳住。",
            "9 级同时激活至少 9 个非单人羁绊，解锁史密奇。稳住后存钱上 10 级。",
            "解锁娑娜需要达到 10 级，并让合奏弈子在玩家对战中累计灵光一闪 20 次。",
            "琴女选 K/DA，与阿狸、蕾欧娜配合。图中 6 K/DA 按总星级计算，合奏位置随本局名单调整。",
            "娑娜主C，蒙多医生主坦，梅尔副C。蓝霸符给娑娜，朔极之矛给梅尔。",
        ],
    }


def featured_rows(setdata: SetData) -> list[dict[str, Any]]:
    """Sheet-compatible rows. Never populate live rank columns from a screenshot."""
    row = _guide(Lookup(setdata))
    if row is None:
        return []
    row["traits"] = [t["name"] for t in row["traits"]]
    return [row]


def featured_card(inp: PanelInput, key: str) -> dict[str, Any] | None:
    """A normal movable board and planner code without substituting statistical builds."""
    if key != KEY:
        return None
    lk = Lookup(inp.setdata)
    card = _guide(lk)
    if card is None:
        return None
    for u in card["units"]:
        u.update(compcard._unit_base(u["id"], lk), core=u["id"] in BUILDS)
    carries = []
    for uid, (role, build) in BUILDS.items():
        carries.append({
            **compcard._unit_base(uid, lk), "star": None, "build_role": role,
            "items": [{**compcard._item(i, lk), "core": True, "improvement": None} for i in build if i in lk.items],
            "alternatives": [compcard._item(i, lk) for i in ALTERNATIVES.get(uid, ()) if i in lk.items],
            "metatft_builds": [],
        })
    card.update({
        "id": "sona17", "patch": "",
        "stats": {"source": "featured", "rating": card["tier"], "tier": None, "games": None,
                  "avg_place": None, "top4": None, "win": None, "pick_rate": None},
        "carries": carries, "augments": [], "carousel": [], "lineups": [], "variants": [],
        "tempo": {**compcard._tempo(None), "label": card["style"], "source": "featured"},
        "academy": None, "metatft": None, "radiant": None, "emblems_needed": [], "emblem_tips": [],
        "planner": compcard._planner(list(POSITIONS), inp.setdata),
        "notes": [card["snapshot"], "出场率原值 0.07，截图未注明单位。出装按棋盘中的常规装备图标记录。"],
    })
    card["unlocks"] = compcard.unlocks_of(card, None, lk)
    card["level_ups"] = compcard.level_ups(card, lk)
    return card

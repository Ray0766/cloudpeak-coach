"""Home rows and cards for a validated DataTFT board. Keep the source's order, carry and items."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import compcard, featured, layouts
from .collab import STAR_TRAITS
from .comps import Lookup
from .models import SetData
from .tanks import tank_role

if TYPE_CHECKING:
    from .panel import PanelInput


Row = dict[str, Any]
SOURCE = "datatft"


def _entries(sd: SetData, bundle: Row | None) -> list[Row]:
    if not bundle or str(bundle.get("set_key")) != str(sd.set_key):
        return []
    return bundle.get("rows") or []


def _guide(raw: Row, lk: Lookup) -> tuple[dict[str, int], dict[str, list[str]]]:
    """Use a decoded layout only for its exact URL and roster. Omitted holders have no items."""
    if not raw.get("layout_id"):
        return {}, {}
    saved = raw.get("guide")
    if not isinstance(saved, dict) or saved.get("layout_id") != raw["layout_id"]:
        return {}, {}
    pos = saved.get("positions")
    if (not isinstance(pos, dict) or pos.keys() != {u["id"] for u in raw["units"]}
            or any(compcard.decode_position(p) is None for p in pos.values()) or len(set(pos.values())) != len(pos)
            or any(u.get("pos") is not None and u["pos"] != pos[u["id"]] for u in raw["units"])):
        return {}, {}
    items = saved.get("equipment")
    if (not isinstance(items, dict) or not items.keys() <= pos.keys() or raw["carry"] not in items
            or any(not isinstance(build, list) or not 1 <= len(build) <= 3
                   or any(not isinstance(i, str) or i not in lk.items for i in build) for build in items.values())):
        return pos, {}
    return pos, items


def _board(positions: Row, units: list[Row], lk: Lookup, screenshot: bool, blitz: Row | None) -> Row:
    complete = (all(compcard.decode_position(pos) is not None for pos in positions.values())
                and len(set(positions.values())) == len(units))
    if complete or screenshot:
        if not complete:
            positions = featured.POSITIONS
        for u in units:
            u["pos"] = positions[u["id"]]
            u["row"], u["col"] = divmod(u["pos"], compcard.GRID_COLS)
        return {**compcard._grid(), "cells": compcard._cells(positions.items()),
                "source": SOURCE if complete else "featured", "inferred": False}
    # Never treat a partial or colliding layout as a position supplied by the guide.
    tanks = {u["id"] for u in units if tank_role(u["id"], lk)}
    back = [u["id"] for u in units if u["carry"]] + [u["id"] for u in units if not u["carry"] and u["items"]]
    return compcard._place(units, back, tanks, blitz, lk)


def _traits(units: list[Row], badge: str, lk: Lookup) -> tuple[list[Row], list[Row]]:
    extra: dict[str, list[str]] = {}
    emblems = []
    for u in units:
        for item in u["items"]:
            iid = item["id"]
            tid = lk.emblems.get(iid)
            if not tid and lk.item_kind(iid) == "emblem":
                tid = next((t for t in lk.items[iid].associated_traits if t in lk.traits), None)
            if tid:
                extra.setdefault(u["id"], []).append(tid)
                emblems.append({"item": iid, "name": item["name"], "trait": tid, "trait_name": lk.trait_name(tid),
                                "holder": {"id": u["id"], "name": u["name"]}, "better": None, "pick_rate": None})
    traits = compcard._traits([u["id"] for u in units], None, lk, extra)
    # Some breakpoints count stars. An unknown star level contributes only the guaranteed one.
    for tid in STAR_TRAITS.get(str(lk.setdata.set_key), ()):
        if tid not in lk.traits:
            continue
        members = [u for u in units if tid in lk.unit_traits(u["id"]) or tid in extra.get(u["id"], [])]
        count = sum(u["star"] or 1 for u in members)
        trait = lk.traits[tid]
        tier = compcard._tier(count, trait.breakpoints)
        traits = [t for t in traits if t["id"] != tid]
        if tier:
            traits.append({"id": tid, "name": lk.trait_name(tid), "count": count, "tier": tier, "style": None,
                           "desc": trait.desc.get("zh_cn", ""), "minimum": any(u["star"] is None for u in members)})
    traits.sort(key=lambda t: (t["id"] != badge, -t["count"]))
    return traits, emblems


def _row(raw: Row, bundle: Row, lk: Lookup, *, detail: bool = False, blitz: Row | None = None) -> Row:
    key = f"{SOURCE}:{raw['id']}"
    main = raw["carry"]
    positions, equipment = _guide(raw, lk)
    units = []
    for u in raw["units"]:
        uid, star = u["id"], u.get("star")
        items = equipment.get(uid, []) if equipment else u.get("items") or []
        units.append({"id": uid, "name": lk.unit_name(uid), "cost": lk.cost(uid),
                      "star": star if type(star) is int and 1 <= star <= 4 else None,
                      "items": [compcard._item(iid, lk) for iid in items], "carry": uid == main})
    screenshot = (str(lk.setdata.set_key) == "19" and main == featured.SONA
                  and {u["id"] for u in units} == featured.POSITIONS.keys())
    board = _board(positions or {u["id"]: u.get("pos") for u in raw["units"]}, units, lk, screenshot, blitz)
    placed = layouts.apply_saved({"key": key, "units": units, "board": board})
    units = placed["units"]
    badge = raw.get("badge") or ""
    traits, emblems = _traits(units, badge, lk)
    # A badge (e.g. this lobby's 合奏) is a search label, never proof of an activated tier.
    if not detail and badge in lk.traits and not any(t["id"] == badge for t in traits):
        traits.insert(0, {"id": badge, "name": lk.trait_name(badge), "badge_only": True})
    # The client applies its shared nicknames to each full unit object. Also index
    # the source title, localized names and equipment without changing the title.
    tags = [raw["name"], lk.unit_name(main)]
    for u in units:
        tags.extend(lk.champs[u["id"]].names.values())
        tags.extend(item["name"] for item in u["items"])
    if main == featured.SONA:
        tags.extend(["琴女", "琴妈", "Sona"])
    if screenshot:
        tags.extend(["合奏琴女十七", "合奏", "十七", "合奏17", "琴女合奏", "合奏琴女", "琴女合奏十七",
                     "琴女合奏17", "合奏琴女17", "合奏107", "速十", "速10", "Collab Sona", "Fast 10 Sona"])
    return {
        **placed, "id": str(raw["id"]), "card": key, "ids": [key], "source": SOURCE,
        "name": raw["name"], "original": raw["name"], "tags": list(dict.fromkeys(tags)), "tier": raw["tier"], "badge": badge,
        "style": raw.get("style") or "", "carry": next(u for u in units if u["id"] == main),
        "traits": traits, "emblems_needed": emblems, "emblem": emblems[0] if emblems else None,
        "auto_position": bool(board.get("inferred")), "guide_equipment": bool(equipment), "variants": [],
        "patch": bundle.get("patch"), "updated": bundle.get("updated"), "detail_updated": raw.get("detail_updated"),
        "avg_place": raw.get("avg_place"), "win": raw.get("win"), "top4": raw.get("top4"),
        "pick_raw": raw.get("pick_raw"), "pick": None, "games": None,
    }


def trend_rows(setdata: SetData, bundle: Row | None) -> list[Row]:
    """One searchable row per leaderboard entry. Two entries may share a board but differ in carry."""
    lk = Lookup(setdata)
    return [_row(raw, bundle, lk) for raw in _entries(setdata, bundle)] if bundle else []


def trend_card(inp: PanelInput, bundle: Row | None, key: str) -> Row | None:
    """Open this guide by its exact rank id, without transferring stats from another board."""
    raw = next((r for r in _entries(inp.setdata, bundle) if f"{SOURCE}:{r['id']}" == key), None)
    if not raw or not bundle:
        return None
    lk = Lookup(inp.setdata)
    card = _row(raw, bundle, lk, detail=True, blitz=inp.blitz)
    recommended = {u["id"]: u.get("items") or [] for u in raw["units"]} if card["guide_equipment"] else {}
    carries = []
    for u in sorted(card["units"], key=lambda u: (not u["carry"], not u["items"])):
        u.update(compcard._unit_base(u["id"], lk), core=u["carry"] or bool(u["items"]))
        # A different rank build is a complete alternative, including repeated items.
        alt = recommended.get(u["id"], [])
        if sorted(alt) == sorted(i["id"] for i in u["items"]):
            alt = []
        if not u["core"] and not alt:
            continue
        role = "坦克" if tank_role(u["id"], lk) else "配装"
        carries.append({**compcard._unit_base(u["id"], lk), "star": u["star"],
                        "build_role": "主C" if u["carry"] else role if u["items"] else "备选",
                        "items": [{**item, "core": True, "improvement": None} for item in u["items"]],
                        "alternatives": [compcard._item(iid, lk) for iid in alt], "metatft_builds": []})
    notes = []
    if card["auto_position"]:
        notes.append("未提供完整站位，棋盘为推算站位。")
    elif card["board"]["source"] == "featured":
        notes.append("站位沿用同阵容截图，装备采用榜单方案。合奏成员以本局名单为准。")
    if any(t.get("minimum") for t in card["traits"]):
        notes.append("按星级计数的羁绊中，未标星级的弈子暂按一星计。")
    card.update({
        "stats": {"source": SOURCE, "rating": card["tier"], "tier": None, "games": None,
                  "avg_place": card["avg_place"], "top4": card["top4"], "win": card["win"],
                  "pick_raw": card["pick_raw"], "pick_rate": None},
        "carries": carries, "augments": [], "carousel": [], "lineups": [], "emblem_tips": [],
        "tempo": {**compcard._tempo(None), "label": card["style"], "source": SOURCE},
        "academy": None, "metatft": None, "radiant": None, "notes": notes,
        "planner": compcard._planner([u["id"] for u in card["units"]], inp.setdata),
    })
    card["unlocks"] = compcard.unlocks_of(card, None, lk)
    card["level_ups"] = compcard.level_ups(card, lk)
    return card

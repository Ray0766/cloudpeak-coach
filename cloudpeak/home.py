"""The home page's data: the full view out of a game (``/api/home``, drawn by ``web/home.js``).

Built from the local data the panel already uses, nothing fetched here:

* ``comps``: the Blitz comps (the ones with placement statistics), each with its tier (Blitz's own tier
  1-5 shown as S A B C D), average placement, top-4 rate, main carry, units and active traits; sorted
  by tier, then average placement. MetaTFT-only comps have no tier or top-4 rate and are left out.
* ``sheet``: the comps sheet (``sheets.load_sheets``: TFT Academy's imported expert tiers under data/ext/academy,
  merged over the player's own notes in data/sheets; the tiers the comps table always showed).
* ``ladder``: the 3 mainstream comps (at least ``LADDER_MIN_GAMES`` games) with the most active traits.
* ``fits``: per item kind (artifact, emblem, completed, radiant) every item with its best holders from
  MetaTFT's per-unit item statistics. A holder needs ``FIT_MIN_GAMES`` games with the item; its gain is
  the unit's average placement minus its average placement with the item (positive = better), shrunk
  toward 0 by ``games / (games + FIT_SHRINK_GAMES)`` so a small sample does not top the list; the
  holder's letter is S from a gain of 0.6, A from 0.3, B from 0.1, else C. An item's fit is the mean
  gain of its ``FIT_HOLDERS`` best holders; items are sorted by fit.
* ``augments``: every augment with its rating from the sheets (overall and per offer stage), rarity,
  the rounds the set data says it is offered at (``rounds``: the comp card's augment tooltip says 回合
  3-2 4-2 from it) and description; ``strong``: the ``STRONG_AUGMENTS`` S-rated augments the most strong comps play
  (each Blitz comp listing it among its top augments counts 3 for an S comp, 2 for A, 1 for B; then
  the number of MetaTFT comps rating it S inside the comp; then rarity).
* ``units`` / ``traits``: names for the search box.
"""

from __future__ import annotations

import re
from typing import Any

from .augments import board_traits
from .comps import Lookup, candidates, main_carry, tier_cutoffs  # noqa: F401  (tier_cutoffs: home.tier_cutoffs as before)
from .config import APP_REFETCH, for_player
from .models import SetData, Sheets
from .view import augment_desc

BLITZ_TIER = {1: "S", 2: "A", 3: "B", 4: "C", 5: "D"}
TIER_ORDER = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}
FIT_KINDS = ("artifact", "emblem", "completed", "radiant")
FIT_MIN_GAMES = 50
FIT_SHRINK_GAMES = 50
FIT_LETTERS = ((0.6, "S"), (0.3, "A"), (0.1, "B"))
FIT_HOLDERS = 4
LADDER_MIN_GAMES = 500
LADDER_COMPS = 3
STRONG_AUGMENTS = 6
COMP_TIER_WEIGHT = {"S": 3, "A": 2, "B": 1}
RARITY_ORDER = {"prismatic": 0, "gold": 1, "silver": 2}
RARITY_NAMES = {"silver": "白银", "gold": "黄金", "prismatic": "棱彩"}
_CJK = re.compile(r"[一-鿿]")


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _r(v: Any, n: int) -> float | None:
    return round(float(v), n) if _num(v) else None


def _stage_key(stage: str) -> tuple[int, int]:
    a, _, b = str(stage).partition("-")
    return (int(a), int(b)) if a.isdigit() and b.isdigit() else (99, 99)


def fit_letter(gain: float) -> str:
    for edge, letter in FIT_LETTERS:
        if gain >= edge:
            return letter
    return "C"


def _unit(lk: Lookup, uid: str, star: Any = None) -> dict[str, Any]:
    c = lk.champs.get(uid)
    return {"id": uid, "name": c.name("zh_cn") if c else uid, "cost": c.cost if c else None, "star": star if isinstance(star, int) else None}


def _traits(units: list[dict[str, Any]], lk: Lookup) -> list[dict[str, Any]]:
    """The active traits of a board (count reached the first breakpoint), highest tier first."""
    out = []
    for tid, t in board_traits(units, lk.setdata).items():
        if t["tier"] < 1:
            continue
        tr = lk.traits.get(tid)
        out.append({"id": tid, "name": tr.name("zh_cn") if tr else tid, "count": t["count"], "tier": t["tier"],
                    "unique": bool(tr and tr.breakpoints == [1])})
    return sorted(out, key=lambda t: (t["unique"], -t["tier"], -t["count"], t["name"]))


def blitz_row(cand: dict[str, Any], b: dict[str, Any], lk: Lookup) -> dict[str, Any] | None:
    """A single Blitz board with its own rates, for both the family head and its variants."""
    stats = b.get("stats")
    if not isinstance(stats, dict) or not stats:
        return None
    units = [_unit(lk, u["id"], u.get("star")) for u in cand.get("units") or []]
    carry_id = main_carry(cand) or (units[0]["id"] if units else None)  # the main carry the coach uses (not a tank listed first)
    ids = [cand["key"], str(b.get("id"))] + ([str(b["slug"])] if b.get("slug") else [])
    return {
        "key": cand["key"],
        "ids": ids,
        "card": cand["key"],
        "name": cand.get("name") or cand["key"],
        "tier": BLITZ_TIER.get(stats.get("tier")) if isinstance(stats.get("tier"), int) else None,
        "avg_place": _r(stats.get("avg_placement"), 2),
        "top4": _r(stats.get("top4"), 3),
        "win": _r(stats.get("win"), 4),
        "pick": _r(stats["pick_rate"] / 8, 5) if _num(stats.get("pick_rate")) else None,
        "games": stats.get("nb_games") if isinstance(stats.get("nb_games"), int) else None,
        "levelling": cand.get("levelling") or "",
        "carry": _unit(lk, carry_id) if carry_id else None,
        "units": units,
        "traits": _traits(units, lk),
        "source": "blitz",
        # the emblem Blitz counts first among the comp's win conditions: the comps table marks the portrait
        "emblem": _first_emblem(b, lk),
    }


def stat_comps(blitz: dict[str, Any] | None, bundle: dict[str, Any] | None, lk: Lookup) -> list[dict[str, Any]]:
    raw = {str(c.get("id")): c for c in (blitz or {}).get("comps") or [] if isinstance(c, dict)}
    out = []
    cands = candidates(bundle, blitz, lk)
    for cand in cands:
        b = raw.get(str(cand.get("blitz_id"))) if cand.get("source") == "blitz" else None
        if b is not None and (row := blitz_row(cand, b, lk)) is not None:
            out.append(row)
    out += metatft_tiered(cands, out, lk)
    out.sort(key=lambda c: (TIER_ORDER.get(c["tier"] or "", 9), c["avg_place"] if c["avg_place"] is not None else 9.0, c["name"]))
    return merge_copies(out, {c["key"]: c.get("family") or c["key"] for c in cands})


VARIANT_FIELDS = ("key", "card", "ids", "name", "tier", "avg_place", "games", "source")


def merge_copies(rows: list[dict[str, Any]], family: dict[str, str]) -> list[dict[str, Any]]:
    """One row per comp (Ray 2026-11-30: 一样的阵容只保留一个; ``comps.same_comps``): the first row of each family in the
    rows' order (the better tier, then the better average place) stands for it, the others go under it as
    ``variants`` (``VARIANT_FIELDS``, in the same order); every row gets the list, empty for a comp of one copy."""
    heads: dict[str, dict[str, Any]] = {}
    out = []
    for r in rows:
        f = family.get(r["key"], r["key"])
        head = heads.get(f)
        if head is None:
            heads[f] = r
            r["variants"] = []
            out.append(r)
        else:
            head["variants"].append({k: r.get(k) for k in VARIANT_FIELDS})
    return out


def _first_emblem(b: dict[str, Any] | None, lk: Lookup) -> dict[str, Any] | None:
    from .compcard import emblem_conditions

    rows = emblem_conditions(b)
    return {"item": rows[0]["id"], "name": lk.item_name(rows[0]["id"])} if rows else None


def metatft_tiered(cands: list[dict[str, Any]], rated: list[dict[str, Any]], lk: Lookup) -> list[dict[str, Any]]:
    """The MetaTFT comps no Blitz comp links to, as rows of the comps table: MetaTFT gives no letter, only an average
    place over its games, so each goes into the tier whose Blitz comps place like it (``tier_cutoffs`` of the rated
    rows: the cut half way between two tiers' median average places). ``tier_from`` says so; a comp MetaTFT clustered
    on a hero augment keeps ``needs`` (the augment ids)."""
    cuts = tier_cutoffs(rated)
    out = []
    for cand in cands:
        if cand.get("source") != "metatft" or not isinstance(cand.get("avg_place"), (int, float)):
            continue
        avg = float(cand["avg_place"])
        tier = next((t for t, hi in cuts if avg <= hi), None)
        units = [_unit(lk, u["id"], u.get("star")) for u in cand.get("units") or []]
        carry_id = main_carry(cand) or (units[0]["id"] if units else None)
        out.append({
            "key": cand["key"], "ids": [cand["key"], str(cand.get("id"))], "card": cand["key"], "name": cand.get("name") or cand["key"],
            "tier": tier, "tier_from": "metatft_avg", "avg_place": _r(avg, 2), "top4": None, "games": cand.get("games"),
            "levelling": cand.get("levelling") or "", "carry": _unit(lk, carry_id) if carry_id else None, "units": units,
            "traits": _traits(units, lk), "source": "metatft", "needs": list(cand.get("needs_augments") or []),
        })
    return out


def sheet_name(name: str, traits: list[str]) -> str:
    """The sheet comp's name as the comps table shows it: its first two traits, then the Chinese parts
    of its name (``app.js`` cnName)."""
    head = [re.sub(r"^\d+\s*", "", str(t)) for t in traits[:2]]
    parts = [p for p in re.split(r"\s*·\s*", str(name or "")) if _CJK.search(p)]
    return " · ".join(head + [p for p in parts if p not in head]) or str(name or "")


def academy_rating(comp: Any) -> str | None:
    # Retain the source's situational grade, including already cached imports. Never infer X for an unknown rating.
    if comp.tier == "X" or "TFT Academy 标为情境阵容（X）" in (comp.notes or ""):
        return "X"
    return comp.tier if comp.tier in TIER_ORDER else None


def academy_title(comp: Any) -> str:
    if comp.id == "sona_max_cap" and any(u.id == "DA_Sona19" for u in comp.units):
        return "合奏十七 · 娑娜（洛变阵）"
    return sheet_name(comp.name, list(comp.traits))


def sheet_comps(sheets: Sheets, lk: Lookup) -> list[dict[str, Any]]:
    out = []
    for comp in sheets.comps:
        # Rakan's two placeable copies appear in the final layout but cost no additional team slots.
        roster = list({u.id: u for u in comp.units}.values())
        units = [_unit(lk, u.id, u.star) for u in roster]
        out.append({
            "key": comp.id,
            "ids": [comp.id],
            "card": "academy:" + comp.id,
            "name": academy_title(comp),
            "original": comp.name, "tier": academy_rating(comp),
            "tags": ["合奏", "琴女合奏十七", "合奏琴女17", "琴女合奏17", "合奏琴女", "合奏十七", "合奏107",
                     "Collab Sona", "速10", "速十", "Fast 10 Sona"] if comp.id == "sona_max_cap" else [],
            "style": comp.style,
            "difficulty": comp.difficulty,
            "carry": next((u for cu, u in zip(roster, units) if cu.role == "carry"), None)
            or next((u for cu, u in zip(roster, units) if cu.items), None),
            "units": units,
            "traits": [re.sub(r"^\d+\s*", "", str(t)) for t in comp.traits],
        })
    out.sort(key=lambda c: (TIER_ORDER.get(c["tier"] or "", 9), c["name"]))
    return out


def ladder(comps: list[dict[str, Any]]) -> list[str]:
    pool = [c for c in comps if (c["games"] or 0) >= LADDER_MIN_GAMES]
    pool.sort(key=lambda c: (-len(c["traits"]), c["avg_place"] if c["avg_place"] is not None else 9.0))
    return [c["key"] for c in pool[:LADDER_COMPS]]


def item_fits(bundle: dict[str, Any] | None, lk: Lookup) -> dict[str, list[dict[str, Any]]]:
    table = (bundle or {}).get("unit_items") if isinstance((bundle or {}).get("unit_items"), dict) else {}
    base = table.get("units") or {}
    overall = table.get("items") or {}
    rows: dict[str, list[dict[str, Any]]] = {}
    for uid, items in (table.get("unit_items") or {}).items():
        b = base.get(uid) or {}
        if not _num(b.get("avg_place")) or uid not in lk.champs:
            continue
        for iid, s in (items or {}).items():
            it = lk.items.get(iid)
            if it is None or it.kind not in FIT_KINDS or not isinstance(s, dict):
                continue
            n = s.get("games")
            if not _num(n) or n < FIT_MIN_GAMES or not _num(s.get("avg_place")):
                continue
            gain = (b["avg_place"] - s["avg_place"]) * n / (n + FIT_SHRINK_GAMES)
            rows.setdefault(iid, []).append({**_unit(lk, uid), "gain": round(gain, 3), "letter": fit_letter(gain), "games": int(n)})
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in FIT_KINDS}
    for iid, hs in rows.items():
        it = lk.items[iid]
        top = sorted(hs, key=lambda h: -h["gain"])[:FIT_HOLDERS]
        o = overall.get(iid) or {}
        out[it.kind].append({"id": iid, "name": it.name("zh_cn"), "fit": round(sum(h["gain"] for h in top) / len(top), 3),
                             "avg_place": _r(o.get("avg_place"), 2), "holders": top})
    for k in out:
        out[k].sort(key=lambda r: (-r["fit"], r["name"]))
    return out


def augment_rows(setdata: SetData, sheets: Sheets, comps: list[dict[str, Any]], blitz: dict[str, Any] | None,
                 bundle: dict[str, Any] | None) -> tuple[list[dict[str, Any]], list[str]]:
    tier_of = {c["key"]: c["tier"] for c in comps}
    listed: dict[str, int] = {}
    for b in (blitz or {}).get("comps") or []:
        if not isinstance(b, dict):
            continue
        w = COMP_TIER_WEIGHT.get(tier_of.get("blitz:" + str(b.get("id"))) or "", 0)
        for a in b.get("augments") or []:
            if isinstance(a, str):
                listed[a] = listed.get(a, 0) + w
    in_comp: dict[str, int] = {}
    for letters in ((bundle or {}).get("comp_augment_tiers") or {}).values():
        for a, letter in (letters or {}).items() if isinstance(letters, dict) else ():
            if letter == "S":
                in_comp[a] = in_comp.get(a, 0) + 1
    rows = []
    for aug in setdata.augments:
        name = aug.name("zh_cn")
        if not _CJK.search(name or ""):
            continue  # a PBE augment the client still names in English
        note = sheets.augment_notes.get(aug.id)
        letter = note.rating if note and note.rating in TIER_ORDER else None
        stages = {k: v for k, v in (note.stages if note else {}).items() if v in TIER_ORDER and v != letter}
        rows.append({"id": aug.id, "name": name, "rarity": aug.tier, "rarity_name": RARITY_NAMES.get(aug.tier or "", ""),
                     "letter": letter, "stages": stages, "rounds": sorted(set(aug.rounds), key=_stage_key),
                     "desc": augment_desc(aug.desc.get("zh_cn"))})
    rows.sort(key=lambda a: (TIER_ORDER.get(a["letter"] or "", 9), RARITY_ORDER.get(a["rarity"] or "", 9), a["name"]))
    strong = sorted((a for a in rows if a["letter"] == "S"),
                    key=lambda a: (-listed.get(a["id"], 0), -in_comp.get(a["id"], 0), RARITY_ORDER.get(a["rarity"] or "", 9), a["name"]))
    return rows, [a["id"] for a in strong[:STRONG_AUGMENTS]]


def home_payload(setdata: SetData, sheets: Sheets, bundle: dict[str, Any] | None, blitz: dict[str, Any] | None) -> dict[str, Any]:
    lk = Lookup(setdata)
    comps = stat_comps(blitz, bundle, lk)
    augments, strong = augment_rows(setdata, sheets, comps, blitz, bundle)
    used_traits = {t["id"] for c in comps for t in c["traits"]}
    return {
        "set": {"key": setdata.set_key, "name": setdata.set_name, "patch": setdata.patch},
        "fetched_at": {"metatft": (bundle or {}).get("fetched_at"), "blitz": (blitz or {}).get("fetched_at")},
        "comps": comps,
        "sheet": sheet_comps(sheets, lk),
        "ladder": ladder(comps),
        "fits": item_fits(bundle, lk),
        "augments": augments,
        "strong": strong,
        "units": sorted(({"id": c.id, "name": c.name("zh_cn"), "cost": c.cost, "traits": c.traits,
                          "pool": c.pool_count, "tier": c.shop_tier, "unlockable": c.unlockable,
                          "unlock": c.unlock_text.get("zh_cn"), "skill": c.ability_name.get("zh_cn"),
                          "description": c.ability_desc.get("zh_cn")} for c in setdata.champions
                         if c.shop_unit and _CJK.search(c.name("zh_cn") or "")), key=lambda u: (u["cost"] or 9, u["name"])),
        "atlas": sorted(({"id": t.id, "name": t.name("zh_cn"), "steps": t.breakpoints,
                          "description": t.desc.get("zh_cn")} for t in setdata.traits
                         if t.units and t.names.get("zh_cn")), key=lambda t: (-len(t["steps"]), t["name"])),
        "traits": sorted(({"id": t.id, "name": t.name("zh_cn")} for t in setdata.traits
                          if t.id in used_traits and _CJK.search(t.name("zh_cn") or "")), key=lambda t: t["name"]),
        # how the player gets the expert lists when there are none, as the run he is in can (state.sheets_payload)
        "refetch": for_player("python -m cloudpeak sheets import", APP_REFETCH),
    }

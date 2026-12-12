"""Comp cards: what a one-image comp guide shows, for one candidate comp, as plain JSON.

A card carries the final board as a 4 x 7 hex grid (units with stars and items), the carries'
items (which ones the data calls core, what else they hold), recommended augments, carousel
priority, the levelling plan (the stage each level is reached at, gold rolled per level), the
lineup at each level when a source has one, and the Team Planner code.

Sources, in the order they are used:

* Blitz (``blitz.load_blitz`` bundle): units with star level and items, carries, positions,
  augments, carousel priority, ``strategy`` (level stages, rolling gold), win conditions,
  item stats with their holders.
* Blitz raw file (``load_blitz_raw``, data/ext/blitz/raw-<set>.json, written by the same
  ``blitz.sync_blitz``): ``variations.levels`` has, per comp and per level 4..10, up to four
  lineups ranked by Blitz (``comps_rank``; rank 1 was the one with the most boards in all 315
  level slots of the 16.24 file) with their positions, placement and board count. The bundle
  leaves them out; this module reads them. No source has a level-3 lineup: the lineups start at
  level 4, and the card says so instead of making one up. A lineup seen on fewer boards than
  ``comps.PRIOR_GAMES`` is marked ``thin`` (the comp ranking already treats that few games as
  weaker than its prior); a fast-9 comp's early levels are often 2-4 boards.
* MetaTFT (``extstats.load_bundle``): per-comp augment tiers (``comp_augment_tiers``: S / A) and
  the builds per unit with games and average placement. A Blitz comp is linked to the MetaTFT comp
  it stored (``comp["metatft"]``) when that id is still in the MetaTFT bundle, else to the one
  sharing the most units, by the same rule (``blitz.link_metatft``).
* TFT Academy (the pre-game sheets, ``sheets.load_sheets``): the hand-picked augments, the early
  units (no level, no positions), the stage-by-stage tips (English, as the authors wrote them) and
  its tier. Linked by the same unit-overlap rule.

Board encoding (Blitz ``board_position``, 0..27): ``row, col = divmod(position, 7)``. Row 0 is the
front row (the one facing the enemy), row 3 the back row. Checked on the 45 comps of the 16.24
bundle (2026-11-26): 133 of the 156 units with a tank trait (Frontman / Bodyguard / Juggernaut)
stand in row 0 and 1 in row 3; the first-listed carry stands in row 3 in 32 of 45 comps. Columns
run 0..6 left to right as Blitz lists them; whether that is the player's left was not checkable
from positions alone. The grid hint ``shifted_rows`` (rows drawn half a hex to the right) follows
the usual board-builder drawing and is not checked against the client either.

Entry points: ``comp_card(key, setdata, blitz=..., metatft=..., sheets=..., blitz_raw=...)`` and
``load_blitz_raw(set_key)``. See ``comp_card`` for the output shape.
"""

from __future__ import annotations

import re

import json
from pathlib import Path
from typing import Any, Iterable, Sequence
from urllib.parse import quote

from .blitz import CACHE_DIR as BLITZ_DIR
from .blitz import METATFT_LINK_MIN, _Ids, link_metatft
from .comps import HOLDER_MIN, LEVELLING_NAMES, PRIOR_GAMES, Lookup, _left_out, _signature, build_carries
from .models import Comp, SetData, Sheets
from .pool import planner_info
from .recommend import comp_name

GRID_ROWS = 4
GRID_COLS = 7
FRONT_ROW = 0
SHIFTED_ROWS = (1, 3)  # drawing hint: rows offset half a hex to the right (not checked against the client)
ALT_ITEMS = 6  # other items shown per carry: two rows of three under the build, as the reference's 3 x 3 (decorative)
ALT_PLAYED_MIN = 0.03  # an item the unit holds in at least this share of its MetaTFT games can fill those rows (decorative)
METATFT_BUILDS = 2  # MetaTFT builds shown per carry, most games first (decorative)
TIER_ORDER = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}

NOTE_BOARD = "站位来自 Blitz 的阵容统计；第 0 行是前排（对着敌人），第 3 行是后排"
NOTE_NO_BOARD = "这个来源没有站位数据"
NOTE_NO_LV3 = "分等级阵容来自 Blitz，从 4 级开始统计，没有 3 级阵容"
NOTE_NO_RAW = "没有 Blitz 原始数据（data/ext/blitz/raw-<赛季>.json），给不出分等级阵容；重新同步一次 blitz 即可"
NOTE_RELINK = "Blitz 存的 MetaTFT 关联已不在当前 MetaTFT 数据里（聚类编号变了），按棋子重合度重新关联"
NOTE_ACADEMY_TEMPO = "TFT Academy 的分阶段思路是作者原文（英文）"
NOTE_NO_AUGMENTS = "没有来源给出这套阵容的海克斯推荐"
NOTE_INFERRED = "这个来源没有站位：按棋子最相近的 Blitz 阵容和各棋子在 Blitz 阵容里常站的位置推断"
# the augment row is filled to AUG_FILL with the set's S / A rated augments of the comp's traits and its carries' hero
# augments when the sources recommend fewer (decorative: the reference shows a row of 9; 10 of the 45 Blitz comps
# list none, 7 only one)
AUG_FILL = 6
FILL_LETTERS = ("S", "A", "B")


# ------------------------------------------------------------------ small helpers


def icon_url(kind: str, icon_id: str) -> str:
    """The panel URL of a cached icon (``server`` route ``/api/icon/{kind}/{id}``; a placeholder when not cached)."""
    return f"/api/icon/{kind}/{quote(str(icon_id), safe='')}"


def decode_position(position: Any) -> tuple[int, int] | None:
    """Blitz ``board_position`` -> (row, col); row 0 = front. None when not an int in 0..27."""
    if isinstance(position, bool) or not isinstance(position, int) or not 0 <= position < GRID_ROWS * GRID_COLS:
        return None
    return divmod(position, GRID_COLS)


def _num(value: Any, digits: int = 4) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(float(value), digits)


def _int(value: Any) -> int | None:
    v = _num(value, 1)
    return int(v) if v is not None and v.is_integer() else None


def _stage_key(stage: str) -> tuple[int, int]:
    a, _, b = str(stage).partition("-")
    return (int(a), int(b)) if a.isdigit() and b.isdigit() else (99, 99)


def _grid() -> dict[str, Any]:
    return {"rows": GRID_ROWS, "cols": GRID_COLS, "front_row": FRONT_ROW, "shifted_rows": list(SHIFTED_ROWS)}


def _cells(placed: Iterable[tuple[str, int]]) -> list[list[str | None]]:
    """4 x 7 matrix of unit ids (None = empty hex) from (unit id, position) pairs; bad positions skipped."""
    cells: list[list[str | None]] = [[None] * GRID_COLS for _ in range(GRID_ROWS)]
    for uid, pos in placed:
        rc = decode_position(pos)
        if rc is not None and cells[rc[0]][rc[1]] is None:
            cells[rc[0]][rc[1]] = uid
    return cells


def _item(iid: str, lk: Lookup) -> dict[str, Any]:
    return {"id": iid, "name": lk.item_name(iid), "icon": icon_url("items", iid)}


ROLE_CLASS = {"Tank": "坦克", "Caster": "法师", "Fighter": "战士", "Marksman": "射手", "Assassin": "刺客", "Specialist": "特殊"}
ROLE_DAMAGE = {"Attack": "物理", "Magic": "法系", "Hybrid": "混合"}


def role_label(role: Any) -> str | None:
    """The client's role id as words: DA_Role_MagicCaster -> 法系法师, DA_Role_AttackTank_Manaless -> 物理坦克; None for
    none (the set data's Champion.role)."""
    m = re.match(r"DA_Role_(Attack|Magic|Hybrid)(Tank|Caster|Fighter|Marksman|Assassin|Specialist)", str(role or ""))
    return ROLE_DAMAGE[m.group(1)] + ROLE_CLASS[m.group(2)] if m else None


def unit_about(uid: str, lk: Lookup) -> dict[str, Any]:
    """A unit's role and ability from the set data (Ray 2026-11-30: 所有弈子的技能应该都去搜出来): ``{role (words, None),
    ability: {name, desc (per-star numbers joined with "/")} | None}``."""
    c = lk.champs.get(uid)
    name = ((getattr(c, "ability_name", None) or {}).get("zh_cn") or "") if c else ""
    desc = ((getattr(c, "ability_desc", None) or {}).get("zh_cn") or "") if c else ""
    return {"role": role_label(getattr(c, "role", None)) if c else None, "ability": {"name": name, "desc": desc} if name or desc else None}


def _unit_base(uid: str, lk: Lookup) -> dict[str, Any]:
    c = lk.champs.get(uid)
    return {"id": uid, "name": lk.unit_name(uid), "cost": c.cost if c else None, "icon": icon_url("champions", uid), **unit_about(uid, lk)}


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / max(len(a), len(b)) if a and b else 0.0


def _best_link(units: set[str], pool: Iterable[tuple[str, set[str], float]]) -> tuple[str, float] | None:
    """The pool entry sharing the most units (shared / larger size >= ``METATFT_LINK_MIN``), ties to
    the larger weight: the rule ``blitz.link_metatft`` links Blitz to MetaTFT with."""
    best = None
    for key, other, weight in pool:
        ov = _overlap(units, other)
        if ov >= METATFT_LINK_MIN and (best is None or (ov, weight) > best[0]):
            best = ((ov, weight), key)
    return (best[1], round(best[0][0], 3)) if best else None


# ------------------------------------------------------------------ the raw Blitz file

_RAW_CACHE: dict[str, tuple[int, int, dict[str, dict[str, Any]]]] = {}
_EMPTY: dict[str, dict[str, Any]] = {}  # the one result for a missing or unreadable file (callers only read it)


def load_blitz_raw(set_key: str, cache_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """The raw Blitz comps of the last ``blitz`` sync by comp id ({} when the file is missing or bad).

    Read again only when the file changes (size or mtime), a file that failed to parse too (a sync
    cut off mid-write is not parsed again on every publish); ~4 MB for 45 comps. A missing or bad file
    answers one shared empty dict, so the panel's comp-card cache (keyed on its id) holds."""
    path = (Path(cache_dir) if cache_dir is not None else BLITZ_DIR) / f"raw-{set_key}.json"
    try:
        st = path.stat()
    except OSError:
        return _EMPTY
    hit = _RAW_CACHE.get(str(path))
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = None
    data = doc.get("data") if isinstance(doc, dict) else None
    out = {str(c.get("comp_id")): c for c in data or [] if isinstance(c, dict) and c.get("comp_id")} or _EMPTY
    _RAW_CACHE[str(path)] = (st.st_mtime_ns, st.st_size, out)
    return out


# ------------------------------------------------------------------ levelling past the final board

LEVEL_MAX = 10  # the game's highest level
ROW_WORDS = ("前排", "第二排", "第三排", "后排")  # board rows 0..3 (row 0 faces the enemy); columns are not named: whether
# Blitz's column 0 is the player's left was not checkable (module docstring), the board drawing shows the spot
CAP_PREFIX = "封顶可加："  # the line importers.py writes TFT Academy's ``maxCap`` units into a comp's notes as (names)
NOTE_LEVELS_METATFT = "MetaTFT 的数据里没有按等级的棋盘（每套阵容只有一套棋子），给不出升到更高等级补谁"
NOTE_LEVELS_ACADEMY = "TFT Academy 的数据里没有按等级的棋盘"


def _tier(n: int, bps: Sequence[int]) -> int:
    return sum(n >= b for b in bps)


def trait_links(before: Sequence[str], after: Sequence[str], lk: Lookup) -> list[dict[str, Any]]:
    """How the step from one board to another moves the traits: ``[{id, name, from, to, tier_from, tier_to}]`` for each
    trait whose unit count changes and that is active on either side (one that stays below its first breakpoint is not
    a link, nor a unit's own one-unit trait: breakpoints [1]), the ones that gain a tier first."""
    def counts(ids: Sequence[str]) -> dict[str, int]:
        c: dict[str, int] = {}
        for uid in dict.fromkeys(ids):
            for t in lk.unit_traits(uid):
                c[t] = c.get(t, 0) + 1
        return c

    a, b = counts(before), counts(after)
    out = []
    for tid in dict.fromkeys(list(b) + list(a)):
        n0, n1 = a.get(tid, 0), b.get(tid, 0)
        if n0 == n1:
            continue
        bps = list(lk.traits[tid].breakpoints) if tid in lk.traits else []
        t0, t1 = _tier(n0, bps), _tier(n1, bps)
        if (not t0 and not t1) or bps == [1]:
            continue
        out.append({"id": tid, "name": lk.trait_name(tid), "from": n0, "to": n1, "tier_from": t0, "tier_to": t1})
    out.sort(key=lambda t: (-(t["tier_to"] - t["tier_from"]), -t["to"]))
    return out


def _capped(card: dict[str, Any], lk: Lookup) -> list[dict[str, Any]]:
    """TFT Academy's 封顶可加 units of the comp's linked Academy guide (its ``maxCap``: no level, no positions), not on the
    final board already; [] without one."""
    notes = str((card.get("academy") or {}).get("notes") or "")
    line = next((ln for ln in notes.splitlines() if ln.startswith(CAP_PREFIX)), "")
    by_name = {lk.unit_name(uid): uid for uid in lk.champs}
    on_board = {u.get("id") for u in card.get("units") or []}
    ids = [by_name[n] for n in (s.strip() for s in line[len(CAP_PREFIX):].split("、")) if n in by_name]
    return [_unit_base(uid, lk) for uid in dict.fromkeys(ids) if uid not in on_board]


def level_ups(card: dict[str, Any], lk: Lookup) -> dict[str, Any]:
    """What to add when levelling past the final board (a reroll comp's 7 units at 8, 9, 10): ``{final (the final board's
    unit count), levels: [...], capped: [...], note}``.

    ``levels``, one per level from final + 1 to 10, from the source's per-level lineups (Blitz ``variations.levels``,
    the most-played one, as ``lineups``)::

        {level, stage|None, missing: True}                         # the data has no lineup at that level
        {level, stage|None, missing: False, thin, boards, avg_place,
         adds: [{id, name, cost, icon, pos, row, col, where}],     # where: 前排 / 第二排 / 第三排 / 后排 (None: no position)
         drops: [{id, name, cost, icon}],                          # final-board units that lineup does without
         traits: trait_links(final board, that lineup)}

    ``thin``: seen on fewer than ``PRIOR_GAMES`` boards (the card says so and does not offer it); ``capped``: TFT
    Academy's 封顶可加 units (no level); ``note``: why there are no levels (MetaTFT / Academy have no per-level boards)."""
    final = [u["id"] for u in card.get("units") or [] if u.get("id")]
    by_level = {x["level"]: x for x in card.get("lineups") or [] if isinstance(x.get("level"), int)}
    stages = (card.get("tempo") or {}).get("level_stage") or {}
    levels = []
    if by_level:
        for level in range(len(final) + 1, LEVEL_MAX + 1):
            lu = by_level.get(level)
            stage = (lu or {}).get("stage") or stages.get(str(level))
            if lu is None:
                levels.append({"level": level, "stage": stage, "missing": True})
                continue
            ids = list(dict.fromkeys(u["id"] for u in lu["units"]))
            first = {}
            for u in lu["units"]:  # a unit Blitz lists more than once in a lineup (seen on a 1-board one): once
                first.setdefault(u["id"], u)
            adds = [{**{k: u[k] for k in ("id", "name", "cost", "icon", "pos", "row", "col")},
                     "where": ROW_WORDS[u["row"]] if isinstance(u.get("row"), int) and 0 <= u["row"] < len(ROW_WORDS) else None}
                    for u in first.values() if u["id"] not in final]
            levels.append({"level": level, "stage": stage, "missing": False, "thin": bool(lu["thin"]), "boards": lu["boards"],
                           "avg_place": lu["avg_place"], "adds": adds,
                           "drops": [_unit_base(uid, lk) for uid in final if uid not in ids],
                           "traits": trait_links(final, ids, lk)})
    source = card.get("source")
    note = None if by_level else NOTE_LEVELS_METATFT if source == "metatft" else NOTE_LEVELS_ACADEMY if source == "academy" else None
    return {"final": len(final), "levels": levels, "capped": _capped(card, lk), "note": note}


def level_lineups(raw: dict[str, Any] | None, setdata: SetData, level_stage: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Blitz's top-ranked lineup per level (``variations.levels``) of one raw comp, lowest level first.

    ``[{level, stage (the stage Blitz says the comp reaches that level, else None), units: [{id,
    name, cost, icon, pos, row, col}], cells (4 x 7 ids), avg_place, boards, thin (fewer boards
    than ``PRIOR_GAMES``), options (how many lineups Blitz lists for the level)}]``; [] when the raw
    comp has none."""
    variations = (raw or {}).get("variations") if isinstance((raw or {}).get("variations"), dict) else {}
    levels = variations.get("levels") if isinstance(variations.get("levels"), dict) else {}
    ids = _Ids(setdata)
    lk = Lookup(setdata)
    out = []
    for level in sorted((k for k in levels if str(k).isdigit()), key=int):
        options = [o for o in levels[level] or [] if isinstance(o, dict) and o.get("units")]
        if not options:
            continue
        top = min(options, key=lambda o: (_int(o.get("comps_rank")) or 99, -(_int(o.get("nb_boards")) or 0)))
        pos = {}
        for p in top.get("units_positions") or []:
            if isinstance(p, dict) and isinstance(p.get("unit_api_name"), str):
                pos.setdefault(ids.unit(p["unit_api_name"]), _int(p.get("board_position")))
        units = []
        for u in top["units"]:
            if not isinstance(u, dict) or not u.get("name"):
                continue
            uid = ids.unit(u["name"])
            rc = decode_position(pos.get(uid))
            units.append({**_unit_base(uid, lk), "pos": pos.get(uid) if rc else None,
                          "row": rc[0] if rc else None, "col": rc[1] if rc else None})
        units.sort(key=lambda u: (u["row"] if u["row"] is not None else 9, u["col"] if u["col"] is not None else 9))
        out.append({
            "level": int(level),
            "stage": (level_stage or {}).get(str(level)),
            "units": units,
            "cells": _cells((u["id"], u["pos"]) for u in units if u["pos"] is not None),
            "avg_place": _num(top.get("avg_placement"), 2),
            "boards": _int(top.get("nb_boards")),
            "thin": (_int(top.get("nb_boards")) or 0) < PRIOR_GAMES,
            "options": len(options),
        })
    return out


# ------------------------------------------------------------------ resolving a key


def _blitz_name(comp: dict[str, Any], lk: Lookup) -> str:
    parts = [p for p in (lk.name_part(k) for k in comp.get("name_ids") or [] if isinstance(k, str)) if p]  # a hero augment too
    return " · ".join(parts) or str(comp.get("slug") or comp.get("id"))


def resolve(key: str, blitz: dict[str, Any] | None, metatft: dict[str, Any] | None, sheets: Sheets | None) -> tuple[str, Any] | None:
    """("blitz", comp) | ("metatft", comp) | ("academy", Comp) for a candidate key ("blitz:<id>",
    "metatft:<id>", "academy:<id>") or a bare id (Blitz id or slug, MetaTFT id, sheet comp id)."""
    key = str(key or "").strip()
    prefix, sep, rest = key.partition(":")
    want = prefix if sep else None
    ident = rest if sep else key
    if want in (None, "blitz"):
        for c in (blitz or {}).get("comps") or []:
            if isinstance(c, dict) and ident in (str(c.get("id")), str(c.get("slug") or "")):
                return ("blitz", c)
    if want in (None, "metatft"):
        for c in (metatft or {}).get("comps") or []:
            if isinstance(c, dict) and ident == str(c.get("id")):
                return ("metatft", c)
    if want in (None, "academy") and sheets is not None:
        for c in sheets.comps:
            if c.id == ident:
                return ("academy", c)
    return None


def _metatft_link(units: set[str], stored: Any, metatft: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
    """(MetaTFT comp, link info, relinked) for a Blitz comp's units."""
    comps = {str(c.get("id")): c for c in (metatft or {}).get("comps") or [] if isinstance(c, dict) and c.get("units")}
    if isinstance(stored, dict) and str(stored.get("id")) in comps:
        m = comps[str(stored["id"])]
        return m, {"id": str(stored["id"]), "overlap": _num(stored.get("overlap"), 3), "link": "stored"}, False
    probe = [{"units": [{"id": u} for u in sorted(units)]}]
    link_metatft(probe, list(comps.values()))
    got = probe[0].get("metatft")
    if not got:
        return None, None, isinstance(stored, dict)
    return comps[str(got["id"])], {"id": str(got["id"]), "overlap": got.get("overlap"), "link": "overlap"}, isinstance(stored, dict)


def _academy_link(units: set[str], sheets: Sheets | None) -> tuple[Comp | None, float | None]:
    pool = [(c.id, {u.id for u in c.units}, 0.0) for c in (sheets.comps if sheets else [])]
    best = _best_link(units, pool)
    if best is None:
        return None, None
    return next(c for c in sheets.comps if c.id == best[0]), best[1]  # type: ignore[union-attr]


# ------------------------------------------------------------------ card parts


def _augments(blitz_ids: Sequence[str], metatft_tiers: dict[str, str] | None, academy_ids: Sequence[str], setdata: SetData) -> list[dict[str, Any]]:
    """Every augment any source recommends, the ones more sources agree on first, then MetaTFT tier,
    Blitz order, Academy order."""
    augs = setdata.augment_by_id()
    rows: dict[str, dict[str, Any]] = {}

    def row(aid: str) -> dict[str, Any]:
        if aid not in rows:
            a = augs.get(aid)
            rows[aid] = {"id": aid, "name": a.name() if a else aid, "rarity": a.tier if a else None,
                         "icon": icon_url("augments", aid), "blitz": None, "metatft_tier": None, "academy": None}
        return rows[aid]

    for i, aid in enumerate(blitz_ids):
        row(aid)["blitz"] = i + 1
    for aid, tier in (metatft_tiers or {}).items():
        row(aid)["metatft_tier"] = str(tier)
    for i, aid in enumerate(academy_ids):
        row(aid)["academy"] = i + 1

    def order(r: dict[str, Any]) -> tuple:
        n = sum(r[k] is not None for k in ("blitz", "metatft_tier", "academy"))
        return (-n, TIER_ORDER.get(r["metatft_tier"] or "", 9), r["blitz"] or 99, r["academy"] or 99)

    return sorted(rows.values(), key=order)


def _played(metatft: dict[str, Any] | None, uid: str, lk: Lookup) -> list[str]:
    """The completed items the unit holds most often in MetaTFT's per-unit item table (``unit_items``), most games
    first, those on at least ALT_PLAYED_MIN of its games ([] without the table)."""
    table = (metatft or {}).get("unit_items") if isinstance((metatft or {}).get("unit_items"), dict) else {}
    n = ((table.get("units") or {}).get(uid) or {}).get("games")
    rows = (table.get("unit_items") or {}).get(uid) or {}
    if not isinstance(n, (int, float)) or n <= 0 or not isinstance(rows, dict):
        return []
    share = {i: float((r or {}).get("games") or 0) / n for i, r in rows.items() if isinstance(r, dict)}
    return [i for i in sorted(share, key=lambda i: -share[i]) if share[i] >= ALT_PLAYED_MIN and lk.match_kind(i) == "completed"]


def _alternatives(uid: str, build: Sequence[str], first: Iterable[str], metatft: dict[str, Any] | None, lk: Lookup,
                  rules: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Up to ALT_ITEMS other items for a carry: ``first`` (the source's own: Blitz holders, other builds), then the
    items the unit holds most in MetaTFT's per-unit table (``_played``); none of the build, none the comp's effect rules
    leave out for it (``rules``: ``items.effect_reason``)."""
    from .items import effect_reason, utility_group

    seen = set(build)
    out = []
    taken = (rules or {}).get("taken") or {}
    for iid in list(first) + _played(metatft, uid, lk):
        if iid and utility_group(iid) and effect_reason(iid, uid, rules, lk, taken) is not None:
            continue
        if iid and iid not in seen and len(out) < ALT_ITEMS:
            seen.add(iid)
            out.append(iid)
    return [_item(i, lk) for i in out]


def _tank_build(items: Sequence[str], lk: Lookup) -> bool:
    """More than half of a build's items carry the tank tag (``comps.TANK_ITEM_TAG``)."""
    items = [i for i in items if i]
    return bool(items) and sum(1 for i in items if lk.tank_item(i)) / len(items) > 0.5


def _carries(b: dict[str, Any], m: dict[str, Any] | None, lk: Lookup, metatft: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    by_unit = {u.get("id"): u for u in b.get("units") or [] if isinstance(u, dict)}
    win_items = {c["id"]: c for c in b.get("win_conditions") or [] if isinstance(c, dict) and c.get("type") == "item" and c.get("id")}
    held: dict[str, list[tuple[float, str, float]]] = {}  # unit -> [(item pick rate, item, unit's share of it)]
    for it in b.get("items_stats") or []:
        if not isinstance(it, dict) or not it.get("id"):
            continue
        for h in it.get("holders") or []:
            share = h.get("pick_rate") if isinstance(h, dict) else None
            if isinstance(share, (int, float)) and share >= HOLDER_MIN and h.get("id"):
                held.setdefault(h["id"], []).append((float(it.get("pick_rate") or 0.0), it["id"], float(share)))
    builds: dict[str, list[dict[str, Any]]] = {}
    rules = b.get("effects") if isinstance(b.get("effects"), dict) else None  # the comp's effect rules (tanks.py)
    for bd in (m or {}).get("builds") or []:  # the linked comp's builds the rules leave whole (as comps._from_blitz)
        if isinstance(bd, dict) and bd.get("unit") and isinstance(bd.get("items"), list) and not (
                rules and _left_out([str(i) for i in bd["items"]], bd["unit"], rules, rules.get("taken") or {}, lk)):
            builds.setdefault(bd["unit"], []).append(bd)
    carries = [u for u in b.get("carry_units") or [] if isinstance(u, str)] or [u for u, x in by_unit.items() if x.get("items")]
    # the comp's main tanks (tanks.py) too, the guide listing them as carries or not: their builds are by their statistics
    rank = {uid: int(u["tank"].get("rank") or 0) for uid, u in by_unit.items() if isinstance(u.get("tank"), dict)}
    carries += [u for u in sorted(rank, key=rank.get) if u not in carries]
    # the damage carries first: Blitz lists a tank first in some comps (古典乐 · 锤石), the builds column leads with the main
    # carry; then the main tanks, the first first
    carries.sort(key=lambda u: (_tank_build([i for i in (by_unit.get(u) or {}).get("items") or [] if isinstance(i, str)], lk), rank.get(u, 99)))
    out = []
    for uid in carries:
        unit = by_unit.get(uid) or {}
        build = [i for i in unit.get("items") or [] if isinstance(i, str)]
        items = []
        for iid in build:
            cond = win_items.get(iid)
            items.append({**_item(iid, lk), "core": cond is not None, "improvement": cond.get("improvement") if cond else None})
        alts = sorted((x for x in held.get(uid, []) if x[1] not in build), key=lambda x: -x[0])[:ALT_ITEMS]
        mbuilds = sorted(builds.get(uid, []), key=lambda bd: -(bd.get("games") or 0))[:METATFT_BUILDS]
        share = {iid: (pick, sh) for pick, iid, sh in alts}
        out.append({
            **_unit_base(uid, lk),
            "star": _int(unit.get("star_level")),
            "items": items,
            "alternatives": [{**a, "pick_rate": _num(share[a["id"]][0], 3) if a["id"] in share else None,
                              "share": _num(share[a["id"]][1], 3) if a["id"] in share else None}
                             for a in _alternatives(uid, build, [x[1] for x in alts] + [str(i) for bd in mbuilds for i in bd["items"]], metatft, lk, rules)],
            "metatft_builds": [{"items": [_item(str(i), lk) for i in bd["items"]], "games": _int(bd.get("games")),
                                "avg_place": _num(bd.get("avg_place"), 2)} for bd in mbuilds],
            **_tank_part(unit.get("tank"), lk),
            **_dropped_part(unit, lk),
        })
    return out


def _dropped_part(unit: dict[str, Any] | None, lk: Lookup) -> dict[str, Any]:
    """``{"dropped": [{item, why, text}], "refit": {source, avg, games} | None, "dropped_rule"}`` for a unit whose build the
    comp's effect rules left items out of (``tanks.fit_comp``: a reason per item; ``refit``: what took their place, by
    the unit's statistics), {} for another."""
    from .items import RULE_EFFECTS
    from .tanks import RULE_REFIT

    rows = [r for r in (unit or {}).get("dropped") or [] if isinstance(r, dict) and r.get("item")]
    if not rows:
        return {}
    fit = (unit or {}).get("refit") if isinstance((unit or {}).get("refit"), dict) else None
    return {"dropped": [{"item": _item(str(r["item"]), lk), "why": r.get("why"), "text": r.get("text")} for r in rows],
            "refit": {"source": fit.get("source"), "avg": fit.get("avg"), "games": fit.get("games"), "rule": RULE_REFIT} if fit else None,
            "dropped_rule": RULE_EFFECTS}

def _tank_part(note: dict[str, Any] | None, lk: Lookup) -> dict[str, Any]:
    """``{"tank": ...}`` for a main tank's carry (``tanks.py``; {} for another unit): his build by his own statistics beside
    the guide's, each with its numbers over all his boards (every comp, not only this one), the items as the card draws
    them: ``{rank, same, source ("build" | "items": his three best single items, each's numbers in ``rows``), scope "all",
    build: {items, avg, games, diff, letter, top4, win, rows}, was: {items, source, avg, games, ...}, rule, min_games}``."""
    if not isinstance(note, dict) or not isinstance(note.get("build"), dict):
        return {}
    from .tanks import TANK_MIN_GAMES

    b, w = note["build"], note.get("was") or {}

    def nums(x: dict[str, Any]) -> dict[str, Any]:
        return {k: x.get(k) for k in ("avg", "games", "diff", "letter", "top4", "win")}

    return {"tank": {
        "rank": note.get("rank"), "same": bool(note.get("same")), "source": b.get("source"), "scope": "all",
        "build": {"items": [_item(str(i), lk) for i in b.get("items") or []], **nums(b),
                  "rows": [{**r, "item": _item(str(r["item"]), lk)} for r in b.get("rows") or [] if isinstance(r, dict) and r.get("item")]},
        "was": {"items": [_item(str(i), lk) for i in w.get("items") or []], "source": w.get("source"), **nums(w)},
        "rule": note.get("rule"), "min_games": TANK_MIN_GAMES}}


def _traits(unit_ids: Sequence[str], blitz_traits: Iterable[dict[str, Any]] | None, lk: Lookup,
            extra: dict[str, list[str]] | None = None) -> list[dict[str, Any]]:
    """``extra``: traits units have in this comp beyond the set data's (a 合奏 group's units: collab.plan)."""
    counts: dict[str, int] = {}
    for uid in dict.fromkeys(unit_ids):
        for t in dict.fromkeys(lk.unit_traits(uid) + list((extra or {}).get(uid) or [])):
            counts[t] = counts.get(t, 0) + 1
    out = []
    listed = [t for t in blitz_traits or [] if isinstance(t, dict) and t.get("id")]
    for t in listed:
        out.append({"id": t["id"], "name": lk.trait_name(t["id"]), "count": counts.get(t["id"], 0), "tier": _int(t.get("tier")), "style": _int(t.get("style"))})
    if not listed:
        for tid, n in sorted(counts.items(), key=lambda kv: -kv[1]):
            bps = lk.traits[tid].breakpoints if tid in lk.traits else []
            if bps and n >= bps[0]:
                out.append({"id": tid, "name": lk.trait_name(tid), "count": n, "tier": sum(n >= b for b in bps), "style": None})
    for t in out:  # the trait's own text with its tiers (the set data's Trait.desc), for the tooltip
        tr = lk.traits.get(t["id"])
        t["desc"] = ((getattr(tr, "desc", None) or {}).get("zh_cn") or "") if tr is not None and isinstance(getattr(tr, "desc", None), dict) else ""
    return out


def _tempo(strategy: dict[str, Any] | None, levelling: str = "") -> dict[str, Any]:
    s = strategy if isinstance(strategy, dict) else {}
    kind = str(s.get("type") or "")
    stages = {str(k): str(v) for k, v in (s.get("level_stage") or {}).items()} if isinstance(s.get("level_stage"), dict) else {}
    gold = {str(k): v for k, v in (s.get("level_rolling_gold") or {}).items() if isinstance(v, (int, float))} if isinstance(s.get("level_rolling_gold"), dict) else {}
    roll_level = max(gold, key=lambda k: gold[k]) if gold and max(gold.values()) > 0 else None
    return {
        "type": kind or None,
        "label": LEVELLING_NAMES.get(kind, kind) if kind else levelling,
        "level_stage": stages,
        "level_rolling_gold": gold,
        "roll_level": int(roll_level) if roll_level and roll_level.isdigit() else None,
        "roll_stage": stages.get(roll_level) if roll_level else None,
        "source": "blitz" if kind or stages or gold else ("metatft" if levelling else None),
    }


def _label_tempo(m: dict[str, Any], notes: list[str]) -> dict[str, Any]:
    """A MetaTFT comp's tempo from the levelling plan the econ block uses for it (``econ.level_plan``: the
    label's Blitz medians of that type, ``econ.LABEL_PLANS``), with the plan's note; the bare label, and a
    note, when the label is not one the plans know."""
    from .econ import LABEL_PLANS, level_plan

    label = str(m.get("levelling") or "")
    plan = level_plan({"levelling": label, "id": m.get("id"), "name_parts": m.get("name_parts") or []})
    base = LABEL_PLANS.get(" ".join(label.lower().split()))
    if not plan or not base:
        notes.append("节奏：MetaTFT 没给这套阵容的升级节奏" + (f"（标签「{label}」不认识）" if label else ""))
        return _tempo(None, label)
    kind, roll = base["type"], plan.get("roll_level")
    notes.append("节奏：" + str(plan.get("note") or ""))
    return {
        "type": kind,
        "label": LEVELLING_NAMES.get(kind, label),
        "level_stage": dict(plan.get("level_stage") or {}),
        "level_rolling_gold": {str(roll): plan["roll_gold"]} if roll and isinstance(plan.get("roll_gold"), (int, float)) else {},
        "roll_level": roll,
        "roll_stage": plan.get("roll_stage"),
        "source": "metatft",
    }


def _planner(unit_ids: Sequence[str], setdata: SetData) -> dict[str, Any]:
    info = planner_info(unit_ids, setdata)
    return {"code": info["code"], "units": info["units"], "skipped": info["skipped"], "note": info["note"],
            "dup": info["dup_names"], "note_other": info["note_other"]}


# ------------------------------------------------------------------ the card


def _letters(mid: Any, metatft: dict[str, Any] | None, comp_guides: dict[str, dict[str, Any]] | None, setdata: SetData,
             notes: list[str]) -> dict[str, str] | None:
    """MetaTFT's in-comp letters for the card (``augments.comp_letters``): none, with a note, when the
    guide MetaTFT hung on the cluster is not about it."""
    from .augments import comp_letters

    if mid is None:
        return None
    tiers, fit = comp_letters(mid, metatft, comp_guides, setdata)
    if fit is not None and fit["fit"] != "named":
        notes.append(f"MetaTFT 挂在这套上的攻略「{fit['title']}」不是这套的：阵容内海克斯字母不标")
    return tiers


def _blitz_card(b: dict[str, Any], setdata: SetData, metatft: dict[str, Any] | None, sheets: Sheets | None,
                blitz_raw: dict[str, dict[str, Any]] | None, lk: Lookup, comp_guides: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    notes = [NOTE_BOARD]
    carries = [u for u in b.get("carry_units") or [] if isinstance(u, str)]
    pos: dict[str, int] = {}
    placed: list[tuple[str, int]] = []
    for p in b.get("units_positions") or []:
        if isinstance(p, dict) and p.get("id") and decode_position(p.get("position")) is not None:
            pos.setdefault(p["id"], p["position"])
            placed.append((p["id"], p["position"]))
    units = []
    for u in b.get("units") or []:
        if not isinstance(u, dict) or not u.get("id"):
            continue
        rc = decode_position(pos.get(u["id"]))
        units.append({
            **_unit_base(u["id"], lk),
            "star": _int(u.get("star_level")),
            "core": bool(u.get("core")),
            "carry": u["id"] in carries,
            "items": [_item(i, lk) for i in u.get("items") or [] if isinstance(i, str)],
            "pos": pos.get(u["id"]) if rc else None,
            "row": rc[0] if rc else None,
            "col": rc[1] if rc else None,
        })
    unit_ids = [u["id"] for u in units]
    m, mlink, relinked = _metatft_link(set(unit_ids), b.get("metatft"), metatft)
    if relinked:
        notes.append(NOTE_RELINK)
    academy, a_overlap = _academy_link(set(unit_ids), sheets)
    tempo = _tempo(b.get("strategy"))
    lineups: list[dict[str, Any]] = []
    if blitz_raw is None or str(b.get("id")) not in blitz_raw:
        notes.append(NOTE_NO_RAW)
    else:
        lineups = level_lineups(blitz_raw[str(b.get("id"))], setdata, tempo["level_stage"])
        if lineups and lineups[0]["level"] > 3:
            notes.append(NOTE_NO_LV3)
        thin = [str(x["level"]) for x in lineups if x["thin"]]
        if thin:
            notes.append(f"{'、'.join(thin)} 级阵容的样本不到 {PRIOR_GAMES} 盘，只作参考")
    stats = b.get("stats") if isinstance(b.get("stats"), dict) else {}
    mid = mlink["id"] if mlink else None
    card = {
        "key": f"blitz:{b.get('id')}",
        "source": "blitz",
        "id": str(b.get("id")),
        "name": _blitz_name(b, lk),
        "patch": str(b.get("patch") or ""),
        "stats": {"avg_place": _num(stats.get("avg_placement"), 2), "top4": _num(stats.get("top4"), 3), "win": _num(stats.get("win"), 3),
                  "games": _int(stats.get("nb_games")), "pick_rate": _num(stats.get("pick_rate"), 4), "tier": _int(stats.get("tier")), "source": "blitz"},
        "board": {**_grid(), "cells": _cells(placed), "source": "blitz"},
        "units": units,
        "traits": _traits(unit_ids, b.get("traits"), lk),
        "carries": _carries(b, m, lk, metatft),
        "augments": _augments([a for a in b.get("augments") or [] if isinstance(a, str)],
                              _letters(mid, metatft, comp_guides, setdata, notes) if mid else None,
                              academy.augments if academy else [], setdata),
        "carousel": [_item(i, lk) for i in b.get("carousel_priority") or [] if isinstance(i, str)],
        "tempo": tempo,
        "lineups": lineups,
        "metatft": ({**mlink, "games": _int(m.get("games")), "avg_place": _num(m.get("avg_place"), 2), "levelling": str(m.get("levelling") or "")}
                    if m and mlink else None),
        "academy": _academy_part(academy, a_overlap, lk) if academy else None,
        "planner": _planner(unit_ids, setdata),
        "notes": notes,
    }
    if academy and academy.tempo:
        notes.append(NOTE_ACADEMY_TEMPO)
    return card


def _academy_part(c: Comp, overlap: float | None, lk: Lookup) -> dict[str, Any]:
    return {
        "id": c.id, "name": c.name, "tier": c.tier, "style": c.style, "overlap": overlap,
        "early": [_unit_base(u, lk) for u in c.early],
        "tempo": c.tempo, "notes": c.notes,
    }


def _metatft_card(m: dict[str, Any], setdata: SetData, metatft: dict[str, Any] | None, sheets: Sheets | None, lk: Lookup,
                  comp_guides: dict[str, dict[str, Any]] | None = None, blitz: dict[str, Any] | None = None) -> dict[str, Any]:
    notes = [NOTE_INFERRED, "MetaTFT 没有分等级阵容"]
    builds: dict[str, list[dict[str, Any]]] = {}
    for bd in m.get("builds") or []:
        if isinstance(bd, dict) and bd.get("unit") and isinstance(bd.get("items"), list):
            builds.setdefault(bd["unit"], []).append(bd)
    unit_ids = [u for u in dict.fromkeys(m.get("units") or []) if isinstance(u, str)]
    carries = build_carries(m.get("builds"), _signature(m.get("name_parts"), lk), lk)  # main carry first, tanks last
    units = []
    for uid in unit_ids + [u for u in carries if u not in unit_ids]:
        top = max(builds.get(uid, []), key=lambda bd: bd.get("games") or 0, default=None)
        units.append({**_unit_base(uid, lk), "star": None, "core": uid in unit_ids, "carry": uid in carries,
                      "items": [_item(str(i), lk) for i in top["items"]] if top else [], "pos": None, "row": None, "col": None})
    academy, a_overlap = _academy_link(set(unit_ids), sheets)
    mid = str(m.get("id"))
    tanks = {uid for uid, bds in builds.items() if _tank_build([str(i) for bd in bds for i in bd.get("items") or []], lk)}
    board = _place(units, carries, tanks, blitz, lk)
    return {
        "key": f"metatft:{mid}",
        "source": "metatft",
        "id": mid,
        "name": comp_name(m, setdata),
        "patch": "",
        "stats": {"avg_place": _num(m.get("avg_place"), 2), "top4": None, "win": None, "games": _int(m.get("games")),
                  "pick_rate": None, "tier": None, "source": "metatft"},
        "board": board,
        "units": units,
        "traits": _traits(unit_ids, None, lk),
        "carries": [{**_unit_base(uid, lk), "star": None,
                     "items": [{**_item(str(i), lk), "core": False, "improvement": None}
                               for i in max(builds[uid], key=lambda bd: bd.get("games") or 0)["items"]],
                     "alternatives": _alternatives(uid, [str(i) for i in max(builds[uid], key=lambda bd: bd.get("games") or 0)["items"]],
                                                   [str(i) for bd in sorted(builds[uid], key=lambda bd: -(bd.get("games") or 0))[1:] for i in bd["items"]],
                                                   metatft, lk, m.get("effects") if isinstance(m.get("effects"), dict) else None),
                     **_dropped_part(max(builds[uid], key=lambda bd: bd.get("games") or 0), lk),
                     "metatft_builds": [{"items": [_item(str(i), lk) for i in bd["items"]], "games": _int(bd.get("games")),
                                         "avg_place": _num(bd.get("avg_place"), 2)}
                                        for bd in sorted(builds[uid], key=lambda bd: -(bd.get("games") or 0))[:METATFT_BUILDS]],
                     **_tank_part(next((bd["tank"] for bd in builds[uid] if isinstance(bd.get("tank"), dict)), None), lk)}
                    for uid in carries],
        "augments": _augments([], _letters(mid, metatft, comp_guides, setdata, notes), academy.augments if academy else [], setdata),
        "carousel": [],
        "tempo": _label_tempo(m, notes),
        "lineups": [],
        "metatft": {"id": mid, "overlap": 1.0, "link": "self", "games": _int(m.get("games")), "avg_place": _num(m.get("avg_place"), 2),
                    "levelling": str(m.get("levelling") or "")},
        "academy": _academy_part(academy, a_overlap, lk) if academy else None,
        "planner": _planner(unit_ids, setdata),
        "notes": notes,
    }


def _academy_card(c: Comp, setdata: SetData, metatft: dict[str, Any] | None, blitz: dict[str, Any] | None, lk: Lookup) -> dict[str, Any]:
    from dataclasses import replace

    from .tanks import fit_comp
    from .home import academy_rating, academy_title

    # its builds by the comp's effect rules and its main tanks by their statistics, as the Blitz and MetaTFT comps at their
    # load (tanks.py)
    rules, fitted = fit_comp([(u.id, list(u.items), float(len(u.items))) for u in c.units], [u.id for u in c.units if u.role == "carry"],
                             (metatft or {}).get("unit_items"), lk, "academy")
    tnotes = {uid: g["tank"] for uid, g in fitted.items() if g["tank"] is not None}
    c = replace(c, units=[replace(u, items=list(fitted[u.id]["items"])) if u.id in fitted and not fitted[u.id]["same"] else u for u in c.units])
    unit_ids = [u.id for u in c.units]
    pool = [(str(b.get("id")), {u.get("id") for u in b.get("units") or [] if isinstance(u, dict)}, float((b.get("stats") or {}).get("nb_games") or 0))
            for b in (blitz or {}).get("comps") or [] if isinstance(b, dict)]
    blink = _best_link(set(unit_ids), pool)
    units = [{**_unit_base(u.id, lk), "star": u.star, "core": True, "carry": u.role == "carry", "items": [_item(i, lk) for i in u.items],
              "pos": None, "row": None, "col": None} for u in c.units]
    carry_ids = [u.id for u in c.units if u.role == "carry"] + [u.id for u in c.units if u.items and u.role != "carry"]
    board = _place(units, carry_ids, {u.id for u in c.units if _tank_build(list(u.items), lk)}, blitz, lk)
    notes = [NOTE_INFERRED]
    if blink:
        notes.append(f"Blitz 有一套棋子相近的阵容（重合 {blink[1]:.0%}），站位和分等级阵容看 blitz:{blink[0]}")
    if c.tempo:
        notes.append(NOTE_ACADEMY_TEMPO)
    if c.id == "sona_max_cap" and "DA_Sona19" in unit_ids:
        notes.insert(0, "合奏十七（Sona Max Cap）是情境阵容。用合奏过渡，9 级稳住后上 10 找娑娜。终盘无需保留全部过渡弈子。")
        if unit_ids.count("DA_Rakan19") > 1:
            notes.insert(1, "洛随附的两个复制体可以摆位。三格洛只占一个人口，规划代码只录入本体。")
        c = replace(c, name=academy_title(c))
    return {
        "key": f"academy:{c.id}",
        "source": "academy",
        "id": c.id,
        "name": c.name,
        "patch": "",
        "stats": {"avg_place": None, "top4": None, "win": None, "games": None, "pick_rate": None, "tier": None, "source": "academy",
                  "rating": academy_rating(c) or c.tier},
        "board": board,
        "units": units,
        "traits": _traits(unit_ids, None, lk),
        "carries": [{**_unit_base(u.id, lk), "star": u.star, "items": [{**_item(i, lk), "core": False, "improvement": None} for i in u.items],
                     "alternatives": _alternatives(u.id, list(u.items), [], metatft, lk, rules), "metatft_builds": [],
                     **_tank_part(tnotes.get(u.id), lk), **_dropped_part(fitted.get(u.id), lk)}
                    for u in sorted((u for u in c.units if u.items),
                                    key=lambda u: (_tank_build(list(u.items), lk), tnotes[u.id]["rank"] if u.id in tnotes else 99))],
        "augments": _augments([], None, c.augments, setdata),
        "carousel": [],
        "tempo": {"type": None, "label": c.style, "level_stage": {}, "level_rolling_gold": {}, "roll_level": None, "roll_stage": None,
                  "source": "academy" if c.style else None},
        "lineups": [],
        "metatft": None,
        "academy": _academy_part(c, 1.0, lk),
        "blitz_similar": f"blitz:{blink[0]}" if blink else None,
        "planner": _planner(list(dict.fromkeys(unit_ids)), setdata),
        "notes": notes,
    }


NOTE_JAZZ = ("爵士乐多羁绊：在 9 人口里找激活羁绊最多的棋盘（从合奏的核心起逐个加弈子，每步留最好的 {beam} 个，再试着换一两个弈子；"
             "不是穷举），唯一羁绊不算、合奏算；K/DA 按星级算，1–3 费按 2 星、4 费以上按 1 星（和 datatft 的羁绊工具一样）；"
             "纹章放在没有这个羁绊的弈子身上；娑娜客串的乐队按能多开一个羁绊选（{bands}）；羁绊一样多时看爵士乐的加成，再看统计")
NOTE_COLLAB_BUILDS = ("出装：这套没有攻略，主C、副C 和主坦各按他自己在所有阵容里的统计挑三件套（只算普通成装、至少 500 局），"
                      "再按阵容的功能装规则过滤（和主坦的规则一样）")


def _collab_card(key: str, groups: dict[str, Any] | None, setdata: SetData, metatft: dict[str, Any] | None,
                 blitz: dict[str, Any] | None, lk: Lookup) -> dict[str, Any] | None:
    """The card of a 合奏 group's comp (key "collab:<n>", ``collab.plan``): 娑娜 and the group's units, op.gg's Often added
    and the fill to 9; the carries' builds by their own statistics through the comp's effect rules (``tanks.fit_comp``); the
    group's op.gg numbers in ``stats`` and ``collab``. None for a group the list does not have."""
    from .collab import JAZZ_BEAM, THIN_BOARDS, VIEW_LABEL, group_of, guest_bands, jazz_plan, parse_key, plan
    from .tanks import TANK_ITEMS, fit_comp, tank_build

    parsed = parse_key(key, lk)
    if parsed is None:
        return None
    no, slots = parsed
    g = group_of(groups, no)
    if g is None:
        return None
    unit_items = (metatft or {}).get("unit_items") if isinstance((metatft or {}).get("unit_items"), dict) else None
    p = plan(g, groups, unit_items, lk) if slots is None else jazz_plan(g, groups, unit_items, lk, slots)  # type: ignore[arg-type]
    if p is None:
        return None
    builds = {}
    for uid in p["carries"]:
        tb = tank_build(uid, unit_items, lk)
        builds[uid] = list((tb or {}).get("items") or [])
    rules, fitted = fit_comp([(u, builds.get(u, []), float(TANK_ITEMS if builds.get(u) else 0)) for u in p["units"]],
                             p["carries"], unit_items, lk, "collab", main=p["carries"][0] if p["carries"] else None)
    items = {u: list(fitted[u]["items"]) if u in fitted else builds.get(u, []) for u in p["units"]}
    tnotes = {uid: f["tank"] for uid, f in fitted.items() if f["tank"] is not None}
    held = [u for u in p["carries"] if items.get(u)]
    units = [{**_unit_base(u, lk), "star": None, "core": u in p["core"], "carry": u in held, "items": [_item(i, lk) for i in items.get(u) or []],
              "pos": None, "row": None, "col": None, "collab": u in g["units"] or u in p["holders"],
              "why": ("core" if u in p["core"] else "often" if u in p["often"] else "jazz" if u in p.get("jazz_units", ()) else "fill")}
             for u in p["units"]]
    board = _place(units, held, {u for u in held if _tank_build(items[u], lk)}, blitz, lk)
    v = (g.get("views") or {}).get(p["view"]["view"]) or {}
    views = g.get("views") or {}
    names = " · ".join(lk.unit_name(u) for u in p["members"])
    notes = [NOTE_INFERRED, NOTE_COLLAB_BUILDS]
    if p["unseen"]:
        notes.insert(0, "没取到 op.gg 的合奏统计：这套按程序自带的名单拼，没有局数和名次")
    jz = p.get("jazz")
    if jz is not None:
        notes.insert(0, NOTE_JAZZ.format(beam=JAZZ_BEAM, bands="、".join(lk.trait_name(b) for b in guest_bands(lk, p["holders"]))))
    ex = {"no": no, "label": p["view"]["label"], "view": p["view"]["view"], "why": p["view"]["why"], "thin": p["view"]["thin"],
          "boards": v.get("boards"), "avg": v.get("avg"), "top4": v.get("top4"), "win": v.get("win"), "grade": v.get("grade"),
          "group_boards": g.get("boards"), "source": groups.get("source"), "date": groups.get("updated"), "patch": groups.get("patch"),
          "fetched_at": groups.get("fetched_at"),
          "group": [{**_unit_base(u, lk), "share": ((v.get("members") or {}).get(u) or {}).get("share"),
                     "avg": ((v.get("members") or {}).get(u) or {}).get("avg"), "on": u in p["members"]}
                    for u in sorted(g["units"], key=lambda u: -(((v.get("members") or {}).get(u) or {}).get("share") or 0))],
          "often": [{**_unit_base(o["unit"], lk), "share": o.get("share"), "avg": o.get("avg"), "on": o["unit"] in p["often"]}
                    for o in v.get("often") or [] if o.get("unit") in lk.champs],
          "fill": [_unit_base(u, lk) for u in p["fill"]],
          "views": {k: {x: views[k].get(x) for x in ("boards", "avg", "top4", "win", "grade")} for k in ("tier1", "tier2") if k in views},
          "labels": {k: VIEW_LABEL[k] for k in ("tier1", "tier2")}, "thin_boards": THIN_BOARDS,
          "jazz": _jazz_part(jz, lk) if jz is not None else None}
    return {
        "key": f"collab:{no}" if jz is None else key,
        "source": "collab",
        "id": str(no),
        "name": f"合奏 #{no} · {names}" if jz is None else f"合奏 #{no} · 爵士乐多羁绊",
        "patch": groups.get("patch") or "",
        "stats": {"avg_place": v.get("avg"), "top4": v.get("top4"), "win": v.get("win"), "games": v.get("boards"), "pick_rate": v.get("share"),
                  "tier": None, "source": "op.gg"},
        "board": board,
        "units": units,
        "traits": _traits(p["units"], None, lk, p["extra_traits"]),
        "carries": [{**_unit_base(u, lk), "star": None, "items": [{**_item(i, lk), "core": False, "improvement": None} for i in items[u]],
                     "alternatives": _alternatives(u, items[u], [], metatft, lk, rules), "metatft_builds": [],
                     **_tank_part(tnotes.get(u), lk), **_dropped_part(fitted.get(u), lk)}
                    for u in sorted(held, key=lambda u: (_tank_build(items[u], lk), tnotes[u]["rank"] if u in tnotes else 99))],
        "augments": _augments([], None, [], setdata),
        "carousel": [],
        "tempo": {"type": None, "label": None, "level_stage": {}, "level_rolling_gold": {}, "roll_level": None, "roll_stage": None, "source": None},
        "lineups": [],
        "metatft": None,
        "academy": None,
        "collab": ex,
        "planner": _planner(p["units"], setdata),
        "notes": notes,
    }


def _jazz_part(jz: dict[str, Any], lk: Lookup) -> dict[str, Any]:
    """The card's ``collab.jazz``: what the 爵士乐 board opens and why, and whether the statistics put it first
    (``collab.jazz_plan``'s ``jazz``)."""
    from .collab import JAZZ_TIE

    emblems = [{"trait": e["trait"], "name": lk.trait_name(e["trait"]), "unit": e["unit"], "unit_name": lk.unit_name(e["unit"])}
               for e in jz["emblems"]]
    rate = jz.get("rate")
    names = "、".join(f"{e['name']}纹章" for e in emblems) or "没有放得下的纹章"
    why = f"放上{names}，9 人口开 {jz['active']} 个羁绊（原来那套不放纹章开 {jz['base']['active']} 个）"
    if rate:
        why += (f"；爵士乐 {jz['count']} 个（{jz['tier']} 档）：每个激活的羁绊给全队 {rate[0]:g}% 生命值、{rate[1]:g}% 伤害增幅，"
                f"共 +{jz['hp']:g}% 生命值、+{jz['amp']:g}% 伤害增幅")
    me, them = jz.get("place"), (jz.get("base") or {}).get("place")
    if me is None or them is None:
        rank = "弈子统计不全，暂时无法比较两套阵容"
    else:
        compare = f"按 MetaTFT 弈子均名（不含娑娜），这套 {me:.2f}，原阵容 {them:.2f}"
        if jz["first"]:
            if me == them:
                why_first = "均名相同，优先考虑爵士乐加成"
            elif me < them:
                why_first = "这套均名更好"
            else:
                why_first = f"差距在 {JAZZ_TIE:g} 名以内，优先考虑爵士乐加成"
            rank = f"首推 · {compare}，{why_first}"
        else:
            rank = f"不是首推 · {compare}，差距超过 {JAZZ_TIE:g} 名。弈子统计未计入爵士乐加成"
    return {"active": jz["active"], "traits": [{"id": x["trait"], "name": lk.trait_name(x["trait"]), "count": x["count"]} for x in jz["traits"]],
            "count": jz["count"], "tier": jz["tier"], "rate": rate, "hp": jz["hp"], "amp": jz["amp"],
            "band": {"id": jz["band"], "name": lk.trait_name(jz["band"])} if jz.get("band") else None,
            "emblems": emblems, "place": me, "base": jz.get("base"), "first": jz["first"], "why": why, "rank": rank}


UNLOCK_SENTENCE = re.compile(r"[^.。;；\n]*[Uu]nlock[^.。;；\n]*[.。;；]?")


EMBLEM_WORD = re.compile(r"[Ee]mblem")
EMBLEMS_SHOWN = 2  # a comp's emblem win conditions named on its card, Blitz's own order


def emblem_conditions(b: dict[str, Any] | None) -> list[dict[str, Any]]:
    """A raw Blitz comp's win conditions that are an emblem (``type`` item, ``subtype`` emblem), Blitz's order (``rank``)."""
    rows = [w for w in (b or {}).get("win_conditions") or [] if isinstance(w, dict) and w.get("type") == "item"
            and w.get("subtype") == "emblem" and isinstance(w.get("id"), str)]
    return sorted(rows, key=lambda w: w.get("rank") if isinstance(w.get("rank"), (int, float)) else 99)


def emblems_needed(b: dict[str, Any] | None, lk: Lookup) -> list[dict[str, Any]]:
    """The emblems Blitz counts among a comp's win conditions (``emblem_conditions``), the first ``EMBLEMS_SHOWN``:
    ``[{item, name, trait, trait_name, holder: {id, name} | None, better, pick_rate}]``. ``better``: Blitz's
    ``improvement`` (average place without it minus with it: positive = boards with it placed better; partly because a
    board that ends with more items was winning anyway); ``holder``: the unit holding the most of the comp's copies
    (its Blitz item row). [] for a comp without such a condition (and every MetaTFT / TFT Academy card: no source says)."""
    holders = {r.get("id"): r for r in (b or {}).get("items_stats") or [] if isinstance(r, dict)}
    out = []
    for w in emblem_conditions(b)[:EMBLEMS_SHOWN]:
        tid = lk.emblems.get(w["id"])
        hs = sorted((holders.get(w["id"]) or {}).get("holders") or [], key=lambda h: -(h.get("pick_rate") or 0))
        h = hs[0] if hs and isinstance(hs[0], dict) and hs[0].get("id") else None
        out.append({"item": w["id"], "name": lk.item_name(w["id"]), "trait": tid, "trait_name": lk.trait_name(tid) if tid else None,
                    "holder": {"id": h["id"], "name": lk.unit_name(h["id"])} if h else None,
                    "better": _num(w.get("improvement"), 2), "pick_rate": _num(w.get("pick_rate"), 3)})
    return out


def _academy_tips(card: dict[str, Any], sheets: Sheets | None, word: Any) -> list[str]:
    """The sentences of the card's TFT Academy comp (its own, or the one it links to) that say ``word``, as written."""
    aid = (card.get("academy") or {}).get("id") if isinstance(card.get("academy"), dict) else None
    own = card.get("id") if card.get("source") == "academy" else aid
    comp = next((c for c in sheets.comps if c.id == own), None) if sheets is not None and own else None
    out: list[str] = []
    for text in ((comp.tempo or "", comp.notes or "") if comp is not None else ()):
        for s in (x for line in text.splitlines() for x in re.split("(?<=[.。;；])", line)):
            s = s.strip().lstrip("：: ").strip()
            if s and word.search(s) and s not in out:
                out.append(s)
    return out


def _expert_unlock_tips(comp: Any, en_name: str) -> list[str]:
    """The sentences of a TFT Academy comp's tempo / notes (written in English by its authors) about unlocking the unit
    named ``en_name`` (its name, or a word starting with its first four letters: "Vlad" for Vladimir), as written."""
    if comp is None or not en_name:
        return []
    stem = en_name.split()[0][:4].lower()
    out = []
    for text in (getattr(comp, "tempo", "") or "", getattr(comp, "notes", "") or ""):
        for s in UNLOCK_SENTENCE.findall(text):
            words = [w.strip(",.:;()'\"").lower() for w in s.split()]
            if en_name.lower() in s.lower() or any(w.startswith(stem) for w in words):
                tip = s.strip().lstrip("：: ").strip()
                if tip and tip not in out:
                    out.append(tip)
    return out


def unlocks_of(card: dict[str, Any], sheets: Sheets | None, lk: Lookup) -> list[dict[str, Any]]:
    """The units of the comp's final board a player has to unlock before they show up in the shop (Set 19: 32 such
    units): ``[{id, name, cost, text (the game's condition, None in set data synced before 2026-11-29), level (the
    player level the data gives with it), tips (TFT Academy's sentences about unlocking it, English, as written)}]``.
    Board units first, then the carries' units not on it."""
    academy = None
    aid = (card.get("academy") or {}).get("id") if isinstance(card.get("academy"), dict) else None
    if sheets is not None:
        own = card.get("id") if card.get("source") == "academy" else aid
        academy = next((c for c in sheets.comps if c.id == own), None)
    seen, out = set(), []
    for u in list(card.get("units") or []) + list(card.get("carries") or []):
        uid = u.get("id") if isinstance(u, dict) else None
        champ = lk.champs.get(uid) if uid else None
        if champ is None or not champ.unlockable or uid in seen:
            continue
        seen.add(uid)
        out.append({"id": uid, "name": champ.name("zh_cn"), "cost": champ.cost,
                    "text": champ.unlock_text.get("zh_cn") or champ.unlock_text.get("en_us") or None,
                    "level": champ.unlock_level, "tips": _expert_unlock_tips(academy, champ.names.get("en_us", ""))})
    return out


def comp_card(
    key: str,
    setdata: SetData,
    *,
    blitz: dict[str, Any] | None = None,
    metatft: dict[str, Any] | None = None,
    sheets: Sheets | None = None,
    blitz_raw: dict[str, dict[str, Any]] | None = None,
    comp_guides: dict[str, dict[str, Any]] | None = None,
    collab: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """The card of one comp, or None when ``key`` names no comp in the given sources.
    ``collab``: the 合奏 groups (``collab.group_list``) a "collab:<n>" key names (``_collab_card``).

    ``key``: a candidate key ("blitz:<id>", "metatft:<id>", as in the panel's comps block, or
    "academy:<sheet comp id>"), or a bare Blitz id / slug, MetaTFT id or sheet comp id.
    ``blitz``: ``blitz.load_blitz`` bundle; ``metatft``: ``extstats.load_bundle``; ``sheets``:
    ``sheets.load_sheets``; ``blitz_raw``: ``load_blitz_raw`` (without it: no per-level lineups);
    ``comp_guides``: ``augments.load_comp_guides`` (MetaTFT's letters only from a guide about the comp,
    ``augments.comp_letters``; without it the bundle's letters unchecked).

    Output (JSON-serializable; names in the set data's display language; every ``icon`` is a panel
    URL that answers a placeholder tile when the icon is not cached)::

        {key, source: "blitz"|"metatft"|"academy"|"collab", id, name, patch,
         stats: {avg_place, top4, win, games, pick_rate, tier, source},
         board: {rows: 4, cols: 7, front_row: 0, shifted_rows: [1, 3], source,
                 cells: [[unit id | None] * 7] * 4 | None},   # cells[row][col]; row 0 = front
         units: [{id, name, cost, icon, star, core, carry, items: [{id, name, icon}], pos, row, col}],
         traits: [{id, name, count, tier, style}],
         carries: [{id, name, cost, icon, star,
                    items: [{id, name, icon, core, improvement}],   # the build; core = a Blitz win condition
                    alternatives: [{id, name, icon, pick_rate, share}],
                    metatft_builds: [{items: [{id, name, icon}], games, avg_place}]}],
         augments: [{id, name, rarity, icon, blitz: rank|None, metatft_tier: "S"|"A"|None, academy: rank|None}],
         carousel: [{id, name, icon}],
         tempo: {type, label, level_stage: {level: "3-2"}, level_rolling_gold: {level: gold},
                 roll_level, roll_stage, source},
         lineups: [{level, stage|None, units: [{id, name, cost, icon, pos, row, col}], cells,
                    avg_place, boards, thin, options}],   # Blitz, levels 4..10; [] when no source has them
         metatft: {id, overlap, link: "stored"|"overlap"|"self", games, avg_place, levelling}|None,
         academy: {id, name, tier, style, overlap, early: [{id, name, cost, icon}], tempo, notes}|None,
         planner: {code, units, skipped, note, dup (names that may import as another unit), note_other},
         level_ups: {final, levels, capped, note},   # levelling past the final board (``level_ups``)
         notes: [Chinese strings: where the board comes from, what is missing]}

    An Academy card also has ``blitz_similar`` (the Blitz key with the most units in common, or None). A 合奏 card (source
    "collab") has ``collab``: {no, label ("3 合奏" | "5 合奏"), view, why, thin, boards, avg, top4, win, grade, group_boards,
    source, date, patch, group: [{id, name, share, avg, on}], often: [...], fill: [...], views: {tier1, tier2}} (op.gg's).
    """
    lk = Lookup(setdata)
    if str(key or "").startswith("collab:"):
        found: tuple[str, Any] | None = ("collab", None)
    else:
        found = resolve(key, blitz, metatft, sheets)
    if found is None:
        return None
    kind, comp = found
    if kind == "collab":
        c = _collab_card(str(key), collab, setdata, metatft, blitz, lk)
        if c is None:
            return None
        card = c
    elif kind == "blitz":
        card = _blitz_card(comp, setdata, metatft, sheets, blitz_raw, lk, comp_guides)
    elif kind == "metatft":
        card = _metatft_card(comp, setdata, metatft, sheets, lk, comp_guides, blitz)
    else:
        card = _academy_card(comp, setdata, metatft, blitz, lk)
    if not card["augments"]:
        card["notes"].append(NOTE_NO_AUGMENTS)
    _fill_augments(card, sheets, setdata)
    card["unlocks"] = unlocks_of(card, sheets, lk)
    card["emblems_needed"] = emblems_needed(comp if kind == "blitz" else None, lk)
    card["emblem_tips"] = _academy_tips(card, sheets, EMBLEM_WORD)
    card["level_ups"] = level_ups(card, lk)
    # 光明装 picks: which of the comp's units gains most from a radiant item, and which (pages.radiant_picks: over all
    # the unit's MetaTFT boards, the 弈子 page's rule; the comps' own item rows hold too few radiant boards - Blitz had
    # 18 radiant rows over its 48 comps on 2026-11-29). It took the place of the main carry's 光装 row (2026-12-07).
    card["radiant"] = None
    if isinstance((metatft or {}).get("unit_items"), dict):
        from .pages import radiant_picks

        card["radiant"] = radiant_picks([u["id"] for u in card.get("units") or [] if isinstance(u, dict) and u.get("id")],
                                        metatft["unit_items"], lk)
    return card


def _fill_augments(card: dict[str, Any], sheets: Sheets | None, setdata: SetData) -> None:
    """Up to AUG_FILL augments in the card's row (in place): after the sources' own, the set's augments rated
    FILL_LETTERS (the sheets' ratings, the best first) that build on one of the card's traits or are a hero augment of one
    of its carries; ``fill`` True on them."""
    if len(card["augments"]) >= AUG_FILL or sheets is None:
        return
    from .augments import hero_unit

    traits = {t["id"] for t in card.get("traits") or [] if t.get("id")}
    carries = {c["id"] for c in card.get("carries") or []}
    have = {a["id"] for a in card["augments"]}
    order = {k: i for i, k in enumerate(FILL_LETTERS)}
    pool = []
    for a in setdata.augments:
        note = sheets.augment_notes.get(a.id)
        letter = note.rating if note else None
        if a.id in have or letter not in order:
            continue
        if not (traits & set(a.associated_traits) or hero_unit(a, setdata) in carries):
            continue
        pool.append((order[letter], {"prismatic": 0, "gold": 1, "silver": 2}.get(a.tier or "", 3), a.name(), a))
    for _, _, _, a in sorted(pool, key=lambda t: t[:3])[: AUG_FILL - len(card["augments"])]:
        card["augments"].append({"id": a.id, "name": a.name(), "rarity": a.tier, "icon": icon_url("augments", a.id), "blitz": None,
                                 "metatft_tier": None, "academy": None, "fill": True})


# ------------------------------------------------------------------ an inferred board (sources without positions)

_SPOTS: dict[str, Any] = {}  # {"src": the Blitz bundle, "spots": {unit: (row, col)}}


def _usual_spots(blitz: dict[str, Any] | None) -> dict[str, tuple[int, int]]:
    """Each unit's usual hex over every Blitz comp that places it (the median row, then the median column)."""
    if _SPOTS.get("src") is blitz and blitz is not None:
        return _SPOTS["spots"]
    seen: dict[str, list[tuple[int, int]]] = {}
    for b in (blitz or {}).get("comps") or []:
        for p in (b.get("units_positions") or []) if isinstance(b, dict) else []:
            rc = decode_position(p.get("position")) if isinstance(p, dict) and p.get("id") else None
            if rc is not None:
                seen.setdefault(p["id"], []).append(rc)
    spots = {}
    for uid, rcs in seen.items():
        rows = sorted(r for r, _ in rcs)
        row = rows[len(rows) // 2]
        cols = sorted(c for r, c in rcs if r == row)
        spots[uid] = (row, cols[len(cols) // 2])
    _SPOTS.update(src=blitz, spots=spots)
    return spots


def _free(cells: list[list[str | None]], row: int, col: int) -> tuple[int, int] | None:
    """The free hex nearest (row, col): that row first, columns by distance, then the rows next to it."""
    for r in sorted(range(GRID_ROWS), key=lambda r: (abs(r - row), r)):
        for c in sorted(range(GRID_COLS), key=lambda c: (abs(c - col), c)):
            if cells[r][c] is None:
                return r, c
    return None


def _place(units: list[dict[str, Any]], carries: Sequence[str], tanks: set[str], blitz: dict[str, Any] | None, lk: Lookup) -> dict[str, Any]:
    """A board for a comp whose source has no positions (MetaTFT, TFT Academy), in place on ``units`` (pos, row,
    col): each unit where the Blitz comp sharing the most units with it (two or more) places it, else where Blitz
    comps usually place that unit (``_usual_spots``), else by role: the main carry in a back corner, the other
    carries along the back row, tanks in the middle of the front row, the rest in the front row. Carries are
    placed first; a taken hex gives the nearest free one. ``{rows, cols, front_row, shifted_rows, cells, source:
    "inferred", inferred: True}``."""
    ids = [u["id"] for u in units]
    mine = set(ids)
    best, best_n = None, 1
    for b in (blitz or {}).get("comps") or []:
        pos = {p["id"]: p.get("position") for p in (b.get("units_positions") or []) if isinstance(p, dict) and p.get("id")} if isinstance(b, dict) else {}
        n = len(mine & set(pos))
        if n > best_n:
            best, best_n = pos, n
    spots = _usual_spots(blitz)
    cells: list[list[str | None]] = [[None] * GRID_COLS for _ in range(GRID_ROWS)]
    order = [u for u in carries if u in mine] + [u for u in ids if u not in carries]
    back = [(3, 0), (3, 6), (3, 1), (3, 5), (3, 2), (3, 4)]
    for k, uid in enumerate(dict.fromkeys(order)):
        rc = decode_position((best or {}).get(uid)) if best else None
        if rc is None:
            rc = spots.get(uid)
        if rc is None:
            ci = list(carries).index(uid) if uid in carries else None
            rc = back[min(ci, len(back) - 1)] if ci is not None and uid not in tanks else (0, 3)
        spot = _free(cells, *rc)
        if spot is None:
            break
        cells[spot[0]][spot[1]] = uid
    where = {uid: (r, c) for r, row in enumerate(cells) for c, uid in enumerate(row) if uid}
    for u in units:
        if u["id"] in where:
            u["row"], u["col"] = where[u["id"]]
            u["pos"] = u["row"] * GRID_COLS + u["col"]
    return {**_grid(), "cells": cells, "source": "inferred", "inferred": True}


# ------------------------------------------------------------------ builds off a unit's usual role (Ray 2026-11-30)
# "这是认真的吗，莉莉娅坦克带战士装吗；这种不带自己推荐装备的一定要额外说明": a carry whose build here is of another role
# than the unit's usual one says why, with the sources' games; a comp MetaTFT clustered on a hero augment says what that
# augment does and what the comp is without it. The role is tank or damage only: the client's tags do not tell physical
# from magic (珠光护手 is "Magic" and crits, 鬼索 "Attack", 朔极之矛 / 正义之手 both), and a carry's build mixes them.

TANK_TAG, DAMAGE_TAGS = "Item.Equippable.Category.Tank", ("Item.Equippable.Category.Attack", "Item.Equippable.Category.Magic")
ROLE_BUILD = {"tank": "坦克装", "damage": "输出装"}
ROLE_WHO = {"tank": "前排坦克", "damage": "输出"}
USUAL_ITEMS = 3  # the unit's usual build: its completed items most played over all its MetaTFT games


def fill_view(f: dict[str, Any]) -> dict[str, Any]:
    """A utility fill (``items._fill_row``: a missing effect the comp's units don't bring, an item of it on a side carry
    or tank) as the card shows it."""
    return {k: f.get(k) for k in ("group", "group_name", "unit", "unit_name", "item", "item_name", "replaces", "replaces_name", "tag", "text")}


def utility_onto(card: dict[str, Any], comp: dict[str, Any] | None, lk: Lookup) -> None:
    """The comp's utility fills and its holders' shown builds on its card, in place (Ray 2026-12-05: 阵容里没有自带重伤的弈子，
    就先做重伤装；副C、副T 的第一件就是功能装; ``comps.candidates``: each carrier's ``shown_build``, the utility item
    first, and the comp's ``utility_fills``). A carry's and a board unit's items become its shown build - the item a fill
    replaces gone, the fill's item marked ``fill`` - and ``card["utility_fills"]`` lists the fills. Nothing without a
    candidate or shown builds."""
    if not isinstance(comp, dict):
        return
    shown = {h["id"]: h["shown_build"] for h in comp.get("carriers") or [] if isinstance(h, dict) and h.get("shown_build")}
    fills = [fill_view(f) for f in comp.get("utility_fills") or [] if isinstance(f, dict) and f.get("unit") and f.get("item")]
    by = {(f["unit"], lk.base_item(f["item"])): f for f in fills}

    def rebuilt(uid: str, items: list[dict[str, Any]], extra: dict[str, Any]) -> list[dict[str, Any]]:
        have: dict[str, list[dict[str, Any]]] = {}
        for it in items:
            have.setdefault(lk.base_item(it.get("id")), []).append(it)
        out = []
        for iid in shown[uid]:
            same = have.get(lk.base_item(iid))
            it = dict(same.pop(0)) if same else {**_item(str(iid), lk), **extra}
            f = by.get((uid, lk.base_item(iid)))
            if f:
                it["fill"] = f
            out.append(it)
        return out

    for c in card.get("carries") or []:
        if c.get("id") in shown:
            c["items"] = rebuilt(c["id"], list(c.get("items") or []), {"core": False, "improvement": None})
    for u in card.get("units") or []:
        if u.get("id") in shown and (u.get("items") or any(f["unit"] == u["id"] for f in fills)):
            u["items"] = rebuilt(u["id"], list(u.get("items") or []), {})
    card["utility_fills"] = fills


def build_role(items: Iterable[str], lk: Lookup) -> str | None:
    """"tank" or "damage": what most of ``items`` are by the client's item category tags (a tank-tagged item is tank);
    None without one, or on a tie."""
    tank = damage = 0
    for i in items:
        it = lk.items.get(lk.base_item(str(i)))
        tags = set(it.tags or []) if it is not None else set()
        if TANK_TAG in tags:
            tank += 1
        elif tags & set(DAMAGE_TAGS):
            damage += 1
    return "tank" if tank > damage else "damage" if damage > tank else None


def usual_build(unit: str, metatft: dict[str, Any] | None, lk: Lookup) -> dict[str, Any] | None:
    """The unit's usual build over all its MetaTFT games (the bundle's ``unit_items``): ``{items: [{id, name, games}],
    games (the unit's), role}`` - its ``USUAL_ITEMS`` completed items most played; None without the table."""
    ui = (metatft or {}).get("unit_items")
    ui = ui if isinstance(ui, dict) else {}
    rows = (ui.get("unit_items") or {}).get(unit) or {}
    top = sorted(((i, r.get("games") or 0) for i, r in rows.items() if isinstance(r, dict) and lk.match_kind(i) == "completed"),
                 key=lambda x: -x[1])[:USUAL_ITEMS]
    if not top:
        return None
    games = ((ui.get("units") or {}).get(unit) or {}).get("games")
    return {"items": [{"id": i, "name": lk.item_name(i), "games": g} for i, g in top], "games": games,
            "role": build_role([i for i, _ in top], lk)}


def _hero_augments(comp: dict[str, Any] | None, lk: Lookup) -> list[tuple[str, str, str]]:
    """(augment id, its name, its hero) of the hero augments a MetaTFT comp was clustered on (``needs_augments``)."""
    from .augments import hero_unit

    augs = lk.setdata.augment_by_id()
    out = []
    for aid in (comp or {}).get("needs_augments") or []:
        a = augs.get(aid)
        hero = hero_unit(a, lk.setdata) if a is not None else None
        if hero:
            out.append((aid, a.name(), hero))
    return out


def off_role_notes(card: dict[str, Any], comp: dict[str, Any] | None, metatft: dict[str, Any] | None, lk: Lookup) -> None:
    """Sets ``off_role`` on each of the card's carries whose build here is of another role than its usual one (in place):
    ``{role, usual_role, usual: [{id, name, games}], usual_games, reason, games, source, text}``; the reason: the hero
    augment the comp was clustered on that makes the unit a damage dealer, else its part in the comp (主C / 副C / 前排)."""
    from .comps import main_carry

    heroes = {hero: (aid, name) for aid, name, hero in _hero_augments(comp, lk)}
    main = main_carry(comp) if comp else None
    for c in card.get("carries") or []:
        role = build_role([i.get("id") for i in c.get("items") or [] if isinstance(i, dict)], lk)
        usual = usual_build(c.get("id"), metatft, lk)
        if not role or not usual or not usual["role"] or usual["role"] == role:
            continue
        name = c.get("name") or lk.unit_name(c.get("id"))
        if c.get("id") in heroes:
            reason = f"英雄海克斯「{heroes[c['id']][1]}」让{name}变{ROLE_WHO[role]}"
        elif c.get("id") == main:
            reason = f"这套里{name}当主C"
        else:
            reason = f"这套里{name}当{'副C' if role != 'tank' else '前排'}"
        builds = c.get("metatft_builds") or []
        games, source = (builds[0].get("games"), "metatft") if builds else (None, card.get("source"))
        if isinstance(games, int) and games < PRIOR_GAMES:  # too few games of this build to call it the comp's
            continue
        src = {"blitz": "Blitz", "metatft": "MetaTFT", "academy": "TFT Academy"}.get(str(source), source)
        here = f"（{src} 这套 {games} 场）" if isinstance(games, int) else (f"（{src}）" if src else "")
        usual_names = "/".join(i["name"] for i in usual["items"])
        text = (f"{name}这套带{ROLE_BUILD[role]}：{reason}{here}；平时带{usual_names}"
                f"（{ROLE_BUILD[usual['role']]}，MetaTFT 最多的一件 {usual['items'][0]['games']} 场）")
        c["off_role"] = {"role": role, "usual_role": usual["role"], "usual": usual["items"], "usual_games": usual["games"],
                         "reason": reason, "games": games, "source": src, "text": text}


def needs_hero_note(card: dict[str, Any], comp: dict[str, Any] | None, cands: Sequence[dict[str, Any]], metatft: dict[str, Any] | None,
                    lk: Lookup, picks: Iterable[Any] | None = None) -> dict[str, Any] | None:
    """A comp MetaTFT clustered on a hero augment (its ``needs_augments``): ``{augment, name, hero, hero_name, held (None:
    not in a game), text (what the augment makes of the hero, as this comp builds it), without (the hero without it, and
    whether the comp can be played without it: its games are all with the augment; the comp of most units alike without
    one), alt: {key, name, tier, avg_place} | None}``; None for another comp."""
    from .comps import _family_order

    hs = _hero_augments(comp, lk)
    if not hs:
        return None
    aid, aname, hero = hs[0]
    hname = lk.unit_name(hero)
    carry = next((c for c in card.get("carries") or [] if c.get("id") == hero), None)
    items = [i.get("name") for i in (carry or {}).get("items") or [] if isinstance(i, dict)]
    role = build_role([i.get("id") for i in (carry or {}).get("items") or [] if isinstance(i, dict)], lk)
    usual = usual_build(hero, metatft, lk)
    picked = None if picks is None else any((p.get("id") if isinstance(p, dict) else p) == aid for p in picks)
    text = (f"这套要{hname}的英雄海克斯「{aname}」：拿了它{hname}才{'变成' if role == 'damage' else '当'}"
            f"{'输出主C' if role == 'damage' else ROLE_WHO.get(role or '', '主C')}" + (f"、带{'/'.join(items)}" if items else ""))
    mine = {u["id"] for u in (comp or {}).get("units") or []}

    def shared(c: dict[str, Any]) -> int:
        return len(mine & {u["id"] for u in c.get("units") or []})

    alts = [c for c in cands if not c.get("needs_augments") and c.get("key") != (comp or {}).get("key") and mine and shared(c) * 2 >= len(mine)]
    alts.sort(key=lambda c: (-shared(c), _family_order(c)))
    alt = alts[0] if alts else None
    if usual:
        hero_now = f"没有这张海克斯，{hname}就是{ROLE_WHO.get(usual['role'] or '', '平时的定位')}，按{'/'.join(i['name'] for i in usual['items'])}出"
    else:
        hero_now = f"没有这张海克斯，{hname}按平时的出装"
    games = (comp or {}).get("games")
    play = f"；这套 {games} 局都是拿了它的局，不拿它时这套的数据不能照搬" if isinstance(games, int) else "；这套的数据都是拿了它的局"
    if alt and isinstance(alt.get("avg_place"), (int, float)):
        play += f"，同样的棋子按「{alt['name']}」玩（{alt.get('tier') or '?'} 级，均名 {alt['avg_place']:.2f}）"
    elif alt:
        play += f"，同样的棋子按「{alt['name']}」玩"
    else:
        play += "，没有不靠它的同类阵容数据，建议换一套"
    return {"augment": aid, "name": aname, "hero": hero, "hero_name": hname, "held": picked, "text": text, "without": hero_now + play,
            "alt": {"key": alt["key"], "name": alt["name"], "tier": alt.get("tier"), "avg_place": alt.get("avg_place")} if alt else None}

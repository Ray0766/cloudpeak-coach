"""The content pages' data (``/api/pages/*``, drawn by ``web/pages.js``): 热门阵容, 弈子, 装备评级, 强化评级.

Built from the local data the panel already has, nothing fetched here:

* 热门阵容 (``comp_rows``, one comp's tabs ``comp_detail``): the Blitz comps with statistics (bundle and the
  raw file of the same sync, ``compcard.load_blitz_raw``). A row: tier (Blitz's 1-5 shown as S A B C D),
  average placement, top-4 rate, win rate, pick rate (Blitz's ``pick_rate`` is the comp's boards per game, up
  to 8: divided by ``PLAYERS`` it is the share of all boards, as on the 弈子 page), the play style (Blitz's
  levelling type), the difficulty only when the comp is one of the expert sheet's comps (``DIFF_LINK`` of the
  larger board's units shared) and that comp has one, the traits Blitz lists (the count the row's units and
  emblems give, and the count Blitz's tier needs when that is more), the carry (the unit the comp is named after,
  else Blitz's first carry), the units (stars, items) and the Team Planner code. The tabs (raw file): 弈子 (each unit at each star level, or at any star), 装备
  (each carrier's items, or each item over the comp), 三神装 (each carrier's full builds) and 变阵 (Blitz's
  flex boards). The raw file has no trait placements, so there is no 羁绊 tab.
* 弈子 (``unit_tables``): every shop unit of the set from MetaTFT's cached documents (``units-<queue>.json``,
  ``unit-items-<queue>-<unit>.json``): average placement, top-4 / win rate, pick rate (its boards / all
  boards), every item on it (against all its boards) and every three-item build (against its other three-item
  builds), the recommended items and the best build (``_recommend``, ``_best_build``: inside its three-item
  boards, so a unit that is often a bench or trait unit without items is compared as an item holder). No
  source has three-star rates for every unit, so there are none.
* 装备评级 (``item_tiers``): each item's 名次差 averaged over every unit carrying it (weighted by boards),
  lettered against the median of all items (``ITEM_TIER_EDGES``).
* 强化评级 (``augment_tiers``): the expert sheet's letters, overall and per offer stage.

名次差 (one definition everywhere): the average placement of the boards with it minus the average placement of
the boards without it, inside the same population (the comp's boards, or the carrier's boards in the comp, or
all boards with the unit); negative = better with it. Blitz publishes with / without for a few win conditions
(``avg_placement_without``); this computes it for every row from the population's own average and size:
``without = (N * A - n * a) / (N - n)``. Both sides need ``MIN_BOARDS`` boards, else no 名次差 and no letter.

The letter (S/A/B/C, ``letter_for``): the 名次差 shrunk toward 0 by ``h / (h + SHRINK)`` with ``h = n * m / (n + m)``
(n boards with it, m without: the smaller side counts most, so a unit on 99% of a comp's boards is not lettered on
its few boards without it alone), then S at most -0.6, A at most -0.3, B at most -0.1, else C: the home page's
item-fit thresholds (``home.FIT_LETTERS``, there on the gain = minus 名次差), so the two read alike.
"""

from __future__ import annotations

import json
import re
import statistics
from pathlib import Path
from typing import Any, Callable, Iterable

from .augments import board_traits
from .comps import Lookup, candidates
from .config import APP_REFETCH, for_player
from .models import SetData, Sheets
from .stats import SPECIAL_ITEMS, SUPPORT_ITEMS

BLITZ_TIER = {1: "S", 2: "A", 3: "B", 4: "C", 5: "D"}
TIER_ORDER = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}
LETTERS = ((-0.6, "S"), (-0.3, "A"), (-0.1, "B"))  # shrunk 名次差 at most this; else C
MIN_BOARDS = 30  # boards with it AND without it for a 名次差 (fewer: the row has none, or is left out)
SHRINK = 50  # the letter's 名次差 is shrunk by h / (h + SHRINK), h = n * m / (n + m)
PLAYERS = 8  # boards per game (Blitz's pick_rate is boards per game)
STYLE_NAMES = {  # Blitz levelling types as a play-style tag (wording decorative)
    "fast_8": "速升8级", "fast_9": "速升9级", "fast_10": "速升10级", "standard": "标准运营",
    "roll_5": "5级追三星", "roll_6": "6级追三星", "roll_7": "7级追三星",
}
DIFF_NAMES = {1: "简单", 2: "中等", 3: "困难"}
DIFF_LINK = 0.75  # shared units / the larger board for a comp to take the expert sheet comp's difficulty
ITEM_KINDS = ("completed", "artifact", "emblem", "radiant")
KIND_NAMES = {"completed": "普通装备", "artifact": "神器", "emblem": "纹章", "radiant": "光明"}
REC_ITEMS = 5  # recommended items per unit (better with it)
REC_MIN = 3  # fewer than this better with it: the list is filled with the unit's most common items, marked 常用
REC_SHARE = 0.05  # a recommended item is in at least this share of the unit's three-item boards
BUILD_SHARE = 0.03  # the best build is at least this share of the unit's three-item boards (else the most common)
NOT_RECOMMENDED = set(SPECIAL_ITEMS) | set(SUPPORT_ITEMS)  # Thief's Gloves, crowns, support items: not a unit's build
# an item's tier: its 名次差 minus the median of all rated items at most this (else D)
ITEM_TIER_EDGES = ((-0.25, "S"), (-0.10, "A"), (0.05, "B"), (0.20, "C"))
ITEM_HOLDERS = 3  # best holders named per item
STAGES = ("2-1", "3-2", "4-2")
RARITY_ORDER = {"prismatic": 0, "gold": 1, "silver": 2}
RARITY_NAMES = {"silver": "白银", "gold": "黄金", "prismatic": "棱彩"}
AUG_CAPTIONS = {  # the augment tiers' one-line captions (wording decorative)
    "S": "多数对局都强，几乎不挑阵容",
    "A": "强，但要合适的羁绊、装备或阵容",
    "B": "稳定，适合过渡或保底",
    "C": "只在特定情况下好用",
    "D": "基本不拿",
}
RULE_LETTER = "评级按名次差：≤ −0.6 为 S，≤ −0.3 为 A，≤ −0.1 为 B，其余 C（带它或不带它的局数少时先向 0 收缩）"
RULE_DIFF = "名次差 = 带上它的平均排名 − 不带它的平均排名，负数表示带上更好"
# 信息差 (a unit's item tables' third tab; the lead session left its rule to the data, 2026-12-07): the three-item
# builds rated S or A (shrunk 名次差 at most -0.3 against the unit's other three-item builds) whose pick is under the
# median pick of the unit's listed builds - good, and used less than half of its builds are. (A fixed share was tried
# first: under BUILD_SHARE, 3 %, took nearly every S / A build - a median of 25 a unit, up to 92 - as most builds are
# well under it; the median takes 8 a unit, 91 of the live server's 94 units with at least one, 2026-12-07.)
GAP_LETTERS = ("S", "A")
RULE_GAP = ("信息差：三件套里评级 S / A（名次差先按局数向 0 收缩后 ≤ −0.3，和它的其他三件套比），但登场率低于它全部三件套"
            "登场率的中位数的——效果好、比它一半的三件套用得还少（局数少的已先收缩，不是偶然几局）")
_CJK = re.compile(r"[一-鿿]")


# ------------------------------------------------------------------ numbers


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _r(v: Any, n: int) -> float | None:
    return round(float(v), n) if _num(v) else None


def place_diff(n: float, avg: float, n_all: float, avg_all: float) -> float | None:
    """名次差 of a subset (``n`` boards, average ``avg``) inside its population (``n_all`` boards, average
    ``avg_all``): ``avg`` minus the average of the other boards; None when either side has fewer than
    ``MIN_BOARDS`` boards."""
    if not all(_num(x) for x in (n, avg, n_all, avg_all)) or n < MIN_BOARDS or n_all - n < MIN_BOARDS:
        return None
    return avg - (n_all * avg_all - n * avg) / (n_all - n)


def shrunk(diff: float | None, n: float, m: float | None = None) -> float | None:
    """The 名次差 pulled toward 0 by ``h / (h + SHRINK)``, ``h = n * m / (n + m)`` (n boards with it, m without;
    m None: the other side is large, h = n)."""
    if diff is None:
        return None
    h = n if m is None else (n * m / (n + m) if n + m > 0 else 0.0)
    return diff * h / (h + SHRINK)


def letter_for(diff: float | None, n: float, m: float | None = None) -> str | None:
    """S / A / B / C from a 名次差 and its boards with / without it (``LETTERS`` on the shrunk value); None
    without a 名次差."""
    s = shrunk(diff, n, m)
    if s is None:
        return None
    for edge, letter in LETTERS:
        if s <= edge:
            return letter
    return "C"


def row_stats(n: float, avg: float, n_all: float, avg_all: float, *, pick: float | None, top4: Any = None, win: Any = None) -> dict[str, Any]:
    """The columns every table shares: 评级, 排名, 名次差, 前四率, 登顶率, 出场率 (None where the source has none);
    private: the sort key, the boards with / without it and the unrounded 名次差."""
    d = place_diff(n, avg, n_all, avg_all)
    m = n_all - n
    return {"letter": letter_for(d, n, m), "avg": _r(avg, 2), "diff": _r(d, 2), "top4": _r(top4, 3), "win": _r(win, 3),
            "pick": _r(pick, 3), "_key": shrunk(d, n, m), "_n": n, "_m": m, "_d": d}


SPECIAL_KINDS = ("radiant", "artifact")  # 光明装备, 神器 (奥恩神器): a unit's best of each is named apart from its build


# A radiant item's own boards on a unit for it to be named (the unit's best 光明装, a comp's 光明装 picks, the strip's
# radiant choice: items._Ctx.radiant). From MetaTFT's ranked table of 2026-12-07 (set 19): 346 unit x radiant rows, 274
# to 39210 boards, median 2791, 339 of them 500 or more. An average placement's standard error is about 2.3 / sqrt(n):
# 0.10 at 500, a third of the A letter's 0.3, so a row this size is not lettered on noise; the 7 rows under it go.
RADIANT_MIN_GAMES = 500
RADIANT_UNITS = 2  # a comp's 光明装 picks: the units that gain most (Ray 2026-12-07: 谁带光明装胜率最高)
RADIANT_ITEMS = 2  # and each one's best radiant items
RULE_RADIANT = (f"光明装推荐：这套阵容里每个弈子带各件光明装的名次差（带它的局 − 这个弈子不带它的局，和弈子装备表同一口径，"
                f"局数少的先向 0 收缩），只看光明装自己的数据（不拿普通版代替）、自身至少 {RADIANT_MIN_GAMES} 局、名次差为负的；"
                f"按名次差排序，取收益最大的 {RADIANT_UNITS} 个弈子、各自最好的 {RADIANT_ITEMS} 件；登顶率、前四率一并列出")


def _kind_rows(rows: Iterable[tuple[Any, ...]], kind: str, lk: Lookup, better_only: bool = True) -> list[dict[str, Any]]:
    """Of ``rows`` (item id, boards with it, their average place, the unit's boards, the unit's average[, top-4 rate,
    win rate]), the items of ``kind`` the unit does better with than without, best first: shrunk 名次差 (the tables' own
    rule, ``row_stats``; both sides at least ``MIN_BOARDS``) negative (``better_only`` False: any); a radiant item with
    at least ``RADIANT_MIN_GAMES`` boards of its own. ``{item, diff, letter, games, avg, top4, win, _key}``."""
    out = []
    for iid, n, avg, n_all, avg_all, *rates in rows:
        it = lk.items.get(iid)
        if it is None or it.kind != kind or iid in NOT_RECOMMENDED or (kind == "radiant" and n < RADIANT_MIN_GAMES):
            continue
        top4, win = (list(rates) + [None, None])[:2]
        st = row_stats(n, avg, n_all, avg_all, pick=None, top4=top4, win=win)
        if st["_key"] is None or (better_only and st["_key"] >= 0):
            continue
        out.append({"item": _item(lk, iid), "diff": st["diff"], "letter": st["letter"], "games": int(n), "avg": st["avg"],
                    "top4": st["top4"], "win": st["win"], "_key": st["_key"]})
    out.sort(key=lambda r: r["_key"])  # stable: equal keys keep the table's order
    return out


def _best_of_kind(rows: Iterable[tuple[Any, ...]], kind: str, lk: Lookup) -> dict[str, Any] | None:
    """The item of ``kind`` the unit does best with (``_kind_rows``' first), or None: ``{item, diff, letter, games}``."""
    best = _kind_rows(rows, kind, lk)
    return {k: best[0][k] for k in ("item", "diff", "letter", "games")} if best else None


def _unit_rows(uid: str, unit_items: dict[str, Any] | None) -> list[tuple[Any, ...]]:
    """The bundle table's rows of one unit in ``_kind_rows``' shape (none without the unit's baseline)."""
    base = ((unit_items or {}).get("units") or {}).get(uid) or {}
    rows = ((unit_items or {}).get("unit_items") or {}).get(uid) or {}
    G, A = base.get("games"), base.get("avg_place")
    if not (_num(G) and _num(A)):
        return []
    return [(iid, s["games"], s["avg_place"], G, A, s.get("top4"), s.get("win")) for iid, s in rows.items()
            if isinstance(s, dict) and _num(s.get("games")) and _num(s.get("avg_place"))]


def special_items(uid: str, unit_items: dict[str, Any] | None, setdata: SetData | Lookup) -> dict[str, Any]:
    """A unit's best radiant item and best artifact (``SPECIAL_KINDS``) from MetaTFT's unit x item table of the bundle
    (``extstats.unit_item_table``: every board of the unit, with the item or not): ``{radiant, artifact}``, each
    ``_best_of_kind`` or None (no data, or none better than going without)."""
    lk = setdata if isinstance(setdata, Lookup) else Lookup(setdata)
    table = _unit_rows(uid, unit_items)
    return {k: _best_of_kind(table, k, lk) for k in SPECIAL_KINDS}


def radiant_rows(uid: str, unit_items: dict[str, Any] | None, setdata: SetData | Lookup) -> list[dict[str, Any]]:
    """A unit's radiant items better with them than without, best first (``_kind_rows``; their own rows only: an
    ordinary item never stands in for its radiant version here)."""
    lk = setdata if isinstance(setdata, Lookup) else Lookup(setdata)
    return _kind_rows(_unit_rows(uid, unit_items), "radiant", lk)


def radiant_row(uid: str, iid: str, unit_items: dict[str, Any] | None, setdata: SetData | Lookup) -> dict[str, Any] | None:
    """One radiant item on one unit by the picks' rule, better with it or not (the strip's radiant choice,
    items._Ctx.radiant, scores with it); None without its own row of ``RADIANT_MIN_GAMES`` boards or a 名次差."""
    lk = setdata if isinstance(setdata, Lookup) else Lookup(setdata)
    rows = [r for r in _unit_rows(uid, unit_items) if r[0] == iid]
    got = _kind_rows(rows, "radiant", lk, better_only=False)
    return got[0] if got else None


def radiant_picks(unit_ids: Iterable[str], unit_items: dict[str, Any] | None, setdata: SetData | Lookup) -> dict[str, Any] | None:
    """A comp's 光明装 picks (Ray 2026-12-07: 我还要一个阵容里谁带光明装胜率最高的推荐; ``RULE_RADIANT``): of the comp's units,
    the ``RADIANT_UNITS`` whose best radiant item (``radiant_rows``) gains most, each with its best ``RADIANT_ITEMS``:
    ``{units: [{id, name, cost, items: [{item, diff, letter, games, avg, top4, win}]}], min_games, rule}``; None when
    no unit of it has one (no table, or none better than going without)."""
    lk = setdata if isinstance(setdata, Lookup) else Lookup(setdata)
    per: list[tuple[float, str, list[dict[str, Any]]]] = []
    for uid in dict.fromkeys(u for u in unit_ids if isinstance(u, str)):
        rows = radiant_rows(uid, unit_items, lk)
        if rows:
            per.append((rows[0]["_key"], uid, rows))
    if not per:
        return None
    per.sort(key=lambda x: x[0])
    units = []
    for _, uid, rows in per[:RADIANT_UNITS]:
        ch = lk.champs.get(uid)
        units.append({"id": uid, "name": ch.name("zh_cn") if ch else uid, "cost": ch.cost if ch else None,
                      "items": [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows[:RADIANT_ITEMS]]})
    return {"units": units, "min_games": RADIANT_MIN_GAMES, "rule": RULE_RADIANT}


def _sorted(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Best first: rows with a 名次差 by the shrunk value, then the rest by pick rate; the sort key dropped
    (the boards ``_n`` / ``_m`` and ``_d`` stay until ``public``)."""
    rows.sort(key=lambda r: (r["_key"] is None, r["_key"] if r["_key"] is not None else -(r["pick"] or 0)))
    for r in rows:
        r.pop("_key", None)
    return rows


def public(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows as sent: without the private keys (``_n``, ``_m``, ``_d``, ``_key``)."""
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]


def summarize(places: Any) -> dict[str, float] | None:
    """[n1..n8] placement counts -> boards, average placement, top-4 rate, win rate."""
    if not isinstance(places, list) or len(places) != 8 or not all(_num(c) for c in places):
        return None
    counts = [max(0.0, float(c)) for c in places]
    n = sum(counts)
    if n <= 0:
        return None
    return {"n": n, "avg": sum((i + 1) * c for i, c in enumerate(counts)) / n, "top4": sum(counts[:4]) / n, "win": counts[0] / n}


# ------------------------------------------------------------------ names


def _unit(lk: Lookup, uid: str) -> dict[str, Any]:
    c = lk.champs.get(uid)
    return {"id": uid, "name": c.name("zh_cn") if c else uid, "cost": c.cost if c else None}


def _item(lk: Lookup, iid: str) -> dict[str, Any]:
    it = lk.items.get(iid)
    return {"id": iid, "name": it.name("zh_cn") if it else iid, "kind": it.kind if it else None}


def _star(v: Any) -> int | None:
    return int(v) if _num(v) and float(v).is_integer() else None


# ------------------------------------------------------------------ 热门阵容


def _difficulty(units: set[str], sheets: Sheets | None) -> int | None:
    best: tuple[float, int] | None = None
    for c in sheets.comps if sheets else []:
        other = {u.id for u in c.units}
        if not other or not units or c.difficulty not in DIFF_NAMES:
            continue
        ov = len(units & other) / max(len(units), len(other))
        if ov >= DIFF_LINK and (best is None or ov > best[0]):
            best = (ov, c.difficulty)
    return best[1] if best else None


def _trait_counts(units: list[dict[str, Any]], lk: Lookup) -> dict[str, int]:
    """{trait id: count} the row's units give: distinct units with the trait, plus each emblem held by a unit
    without that trait."""
    counted = {tid: t["count"] for tid, t in board_traits(units, lk.setdata).items()}
    for u in units:
        champ = lk.champs.get(u["id"])
        for it in u.get("items") or []:
            item = lk.items.get(it["id"])
            for tid in (item.associated_traits or []) if item is not None and item.kind == "emblem" else []:
                if champ is None or tid not in champ.traits:
                    counted[tid] = counted.get(tid, 0) + 1
    return counted


def _comp_traits(b: dict[str, Any], units: list[dict[str, Any]], lk: Lookup) -> list[dict[str, Any]]:
    """The traits Blitz lists for the comp (its style 1-4), each with the count the row's units give and, when
    Blitz's tier needs more (an emblem or another source the row does not show), that count as ``need``; without
    a list, the active traits of the units."""
    counted = _trait_counts(units, lk)
    out = []
    for t in b.get("traits") or []:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        tr = lk.traits.get(t["id"])
        tier = t.get("tier") if isinstance(t.get("tier"), int) else None
        bps = tr.breakpoints if tr else []
        need = bps[tier - 1] if tier and 0 < tier <= len(bps) else None
        count = counted.get(t["id"]) or need
        out.append({"id": t["id"], "name": tr.name("zh_cn") if tr else t["id"], "count": count,
                    "need": need if need and count and need > count else None,
                    "style": t.get("style") if isinstance(t.get("style"), int) else None})
    if not out:
        for tid, count in counted.items():
            tr = lk.traits.get(tid)
            tier = sum(1 for bp in tr.breakpoints if count >= bp) if tr is not None else 0
            if tier >= 1:
                out.append({"id": tid, "name": tr.name("zh_cn"), "count": count, "need": None, "style": min(tier, 3)})
    out.sort(key=lambda t: (-(t["style"] or 0), -(t["count"] or 0), t["name"]))
    return out


def comp_rows(setdata: SetData, sheets: Sheets | None, bundle: dict[str, Any] | None, blitz: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every Blitz comp with statistics as the 热门阵容 list shows it, by tier then average placement."""
    from .pool import planner_info

    lk = Lookup(setdata)
    cands = candidates(bundle, blitz, lk)
    names = {c["blitz_id"]: c for c in cands if c.get("source") == "blitz"}
    out = []
    for b in (blitz or {}).get("comps") or []:
        stats = b.get("stats") if isinstance(b, dict) and isinstance(b.get("stats"), dict) else None
        if not stats or not b.get("units") or not _num(stats.get("avg_placement")):
            continue
        bid = str(b.get("id"))
        units = []
        for u in b["units"]:
            if not isinstance(u, dict) or not u.get("id"):
                continue
            units.append({**_unit(lk, u["id"]), "star": _star(u.get("star_level")), "core": bool(u.get("core")),
                          "items": [_item(lk, i) for i in u.get("items") or [] if isinstance(i, str)]})
        units.sort(key=lambda x: (x["cost"] if isinstance(x["cost"], int) else 9, x["name"]))
        ids = [u["id"] for u in units]
        carries = [c for c in b.get("carry_units") or [] if c in ids] or [u["id"] for u in units if u["items"]]
        # the portrait: the unit the comp is named after (the last unit of its name), else the first carry
        named = [k for k in b.get("name_ids") or [] if isinstance(k, str) and k in lk.champs and k in ids]
        carries = named[-1:] + [c for c in carries if c not in named[-1:]]
        strategy = b.get("strategy") if isinstance(b.get("strategy"), dict) else {}
        kind = strategy.get("type") or next((t for t in b.get("tags") or [] if t in STYLE_NAMES), "")
        diff = _difficulty(set(ids), sheets)
        cand = names.get(bid) or {}
        out.append({
            "key": "blitz:" + bid,
            "ids": ["blitz:" + bid, bid] + ([str(b["slug"])] if b.get("slug") else []),
            "name": cand.get("name") or bid,
            "tier": BLITZ_TIER.get(stats.get("tier")) if isinstance(stats.get("tier"), int) else None,
            "style": STYLE_NAMES.get(kind, ""),
            "difficulty": DIFF_NAMES.get(diff) if diff else None,
            "avg": _r(stats.get("avg_placement"), 2),
            "top4": _r(stats.get("top4"), 3),
            "win": _r(stats.get("win"), 3),
            "pick": _r(stats["pick_rate"] / PLAYERS, 4) if _num(stats.get("pick_rate")) else None,
            "carry": _unit(lk, carries[0]) if carries else (_unit(lk, ids[0]) if ids else None),
            "traits": _comp_traits(b, units, lk),
            "units": units,
            "code": planner_info(ids, setdata).get("code"),
            "family": cand.get("family") or "blitz:" + bid,
        })
    out.sort(key=lambda c: (TIER_ORDER.get(c["tier"] or "", 9), c["avg"] if c["avg"] is not None else 9.0, c["name"]))
    # one row per comp (comps.same_comps; Ray 2026-11-30 一样的阵容只保留一个): the first of its family in this order
    # stands for it (``copies``: the keys of the others, in order), the others say ``of`` (its key); the list shows them
    # under it on demand (web/pages.js)
    heads: dict[str, dict[str, Any]] = {}
    for r in out:
        fam = r.pop("family")
        head = heads.setdefault(fam, r)
        r["of"] = None if head is r else head["key"]
        r["copies"] = []
        if head is not r:
            head["copies"].append(r["key"])
    return out


def _raw_units(raw: dict[str, Any], unit_id: Callable[[str], str]) -> list[tuple[str, dict[str, Any], float, float]]:
    """(unit id, units_stats entry, boards with the unit, its average) for the raw comp's units."""
    out = []
    for u in raw.get("units_stats") or []:
        if not isinstance(u, dict) or not u.get("name") or not _num(u.get("avg_placement")):
            continue
        levels = u.get("level_stats") if isinstance(u.get("level_stats"), dict) else {}
        n = sum(ls.get("nb_boards") or 0 for ls in levels.values() if isinstance(ls, dict) and _num(ls.get("nb_boards")))
        if n > 0:
            out.append((unit_id(str(u["name"])), u, float(n), float(u["avg_placement"])))
    return out


def comp_detail(b: dict[str, Any], raw: dict[str, Any] | None, setdata: SetData) -> dict[str, Any]:
    """One comp's tabs from the raw Blitz comp: ``units`` (unit x star), ``units_any`` (unit, any star),
    ``items`` (carrier x item), ``items_all`` (item over the comp), ``trios`` (carrier x full build),
    ``variants`` (flex boards); each a list of rows with ``row_stats``' columns, best first."""
    from .blitz import _Ids

    lk = Lookup(setdata)
    ids = _Ids(setdata)
    raw = raw if isinstance(raw, dict) else {}
    stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
    N, A = stats.get("nb_boards"), stats.get("avg_placement")
    out: dict[str, Any] = {"key": "blitz:" + str(b.get("id")), "units": [], "units_any": [], "items": [], "items_all": [], "trios": [], "variants": []}
    if not _num(N) or not _num(A) or N <= 0:
        return out
    holders: dict[tuple[str, str], dict[str, Any]] = {}
    for it in raw.get("items_stats") or []:
        if not isinstance(it, dict) or not it.get("name"):
            continue
        for h in it.get("holders") or []:
            if isinstance(h, dict) and h.get("name"):
                holders[(ids.unit(str(h["name"])), str(it["name"]))] = h
        n = it.get("nb_boards")
        if _num(n) and _num(it.get("avg_placement")) and n >= MIN_BOARDS and str(it["name"]) in lk.items:
            out["items_all"].append({"item": _item(lk, str(it["name"])), **row_stats(n, it["avg_placement"], N, A, pick=n / N)})
    for uid, u, nu, au in _raw_units(raw, ids.unit):
        unit = _unit(lk, uid)
        if nu >= MIN_BOARDS:
            out["units_any"].append({"unit": unit, "star": None, **row_stats(nu, au, N, A, pick=nu / N)})
        levels = u.get("level_stats") if isinstance(u.get("level_stats"), dict) else {}
        for star, ls in sorted(levels.items()):
            n = ls.get("nb_boards") if isinstance(ls, dict) else None
            if _num(n) and n >= MIN_BOARDS and _num(ls.get("avg_placement")):
                out["units"].append({"unit": unit, "star": _star(float(star)) if str(star).isdigit() else None,
                                     **row_stats(n, ls["avg_placement"], N, A, pick=n / N)})
        for t in u.get("top_items") or []:
            n, iid = (t.get("nb_boards"), str(t.get("item_api_name") or "")) if isinstance(t, dict) else (None, "")
            if not _num(n) or n < MIN_BOARDS or iid not in lk.items or not _num(t.get("avg_placement")):
                continue
            h = holders.get((uid, iid)) or {}
            out["items"].append({"unit": unit, "item": _item(lk, iid),
                                 **row_stats(n, t["avg_placement"], nu, au, pick=n / nu, top4=h.get("top_4_percent"), win=t.get("top_1_percent"))})
        for t in u.get("item_trios") or []:
            n = t.get("nb_boards") if isinstance(t, dict) else None
            names = [str(i) for i in t.get("item_api_names") or []] if isinstance(t, dict) else []
            if not _num(n) or n < MIN_BOARDS or len(names) != 3 or not all(i in lk.items for i in names) or not _num(t.get("avg_placement")):
                continue
            out["trios"].append({"unit": unit, "items": [_item(lk, i) for i in names],
                                 **row_stats(n, t["avg_placement"], nu, au, pick=n / nu, win=t.get("top_1_percent"))})
    main = {u.get("id") for u in b.get("units") or [] if isinstance(u, dict)}
    variations = raw.get("variations") if isinstance(raw.get("variations"), dict) else {}
    for f in variations.get("flex_options") or []:
        n = f.get("nb_boards") if isinstance(f, dict) else None
        if not _num(n) or n < MIN_BOARDS or not _num(f.get("avg_placement")):
            continue
        units = []
        for x in f.get("units") or []:
            if isinstance(x, dict) and x.get("name"):
                uid = ids.unit(str(x["name"]))
                units.append({**_unit(lk, uid), "star": _star(x.get("star_level")),
                              "items": [_item(lk, i) for i in x.get("items") or [] if isinstance(i, str) and i in lk.items], "added": uid not in main})
        units.sort(key=lambda x: (x["cost"] if isinstance(x["cost"], int) else 9, x["name"]))
        have = {x["id"] for x in units}
        dropped = sorted((_unit(lk, uid) for uid in main - have if uid), key=lambda x: (x["cost"] or 9, x["name"]))
        out["variants"].append({"units": units, "dropped": dropped,
                                **row_stats(n, f["avg_placement"], N, A, pick=n / N, top4=f.get("top_4_percent"), win=f.get("top_1_percent"))})
    for k in ("units", "units_any", "items", "items_all", "trios", "variants"):
        out[k] = public(_sorted(out[k]))
    return out


# ------------------------------------------------------------------ 弈子 (MetaTFT's cached documents)


_DOCS: dict[str, tuple[tuple, dict[str, Any]]] = {}


def load_metatft_docs(folder: Path, queue: str, set_key: str) -> dict[str, Any]:
    """{"units": doc, "items": doc, "unit_items": {unit id: doc}} from the cache a MetaTFT sync left (another
    set's documents left out); read again only when a file changes."""
    folder = Path(folder)
    files = [folder / f"units-{queue}.json", folder / f"items-{queue}.json"] + sorted(folder.glob(f"unit-items-{queue}-*.json"))
    sig = []
    for p in files:
        try:
            st = p.stat()
            sig.append((p.name, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((p.name, None, None))
    key = str(folder) + "|" + queue + "|" + set_key
    hit = _DOCS.get(key)
    if hit and hit[0] == tuple(sig):
        return hit[1]

    def read(p: Path) -> Any:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        tft_set = str(doc.get("tft_set") or "").replace("TFTSet", "") if isinstance(doc, dict) else ""
        return doc if isinstance(doc, dict) and tft_set in ("", set_key) else None

    prefix = f"unit-items-{queue}-"
    out = {"units": read(files[0]), "items": read(files[1]),
           "unit_items": {p.stem[len(prefix):]: d for p in files[2:] for d in (read(p),) if d is not None}}
    _DOCS[key] = (tuple(sig), out)
    return out


def _boards_total(doc: Any) -> float | None:
    games = doc.get("games") if isinstance(doc, dict) else None
    total = sum(g.get("count") or 0 for g in games if isinstance(g, dict) and _num(g.get("count"))) if isinstance(games, list) else 0
    return float(total) if total > 0 else None


def _plain(lk: Lookup, iid: str) -> bool:
    """An ordinary completed item a unit is built with (not Thief's Gloves, a crown or a support item)."""
    it = lk.items.get(iid)
    return it is not None and it.kind == "completed" and iid not in NOT_RECOMMENDED


def _recommend(full: list[tuple[list[str], dict[str, float]]], items: list[dict[str, Any]], lk: Lookup) -> list[dict[str, Any]]:
    """A unit's recommended items, from its three-item boards (``full``: each listed build and its summary): for
    each ordinary completed item in at least ``REC_SHARE`` of them, its 名次差 = the builds with it minus the
    builds without it (``place_diff`` inside those boards); up to ``REC_ITEMS`` of those better with it, best
    (shrunk) first, each with its ``diff``. Fewer than ``REC_MIN``: filled with the ordinary items most often in
    its three-item builds (else most often on it, ``items``), each marked ``common``."""
    B = sum(s["n"] for _, s in full)
    acc: dict[str, list[float]] = {}
    for names, s in full:
        for iid in set(names):
            a = acc.setdefault(iid, [0.0, 0.0])
            a[0] += s["n"]
            a[1] += s["n"] * s["avg"]
    better = []
    if B > 0:
        AB = sum(s["n"] * s["avg"] for _, s in full) / B
        for iid, (n, t) in acc.items():
            d = place_diff(n, t / n, B, AB) if _plain(lk, iid) and n / B >= REC_SHARE else None
            if d is not None and d < 0:
                better.append((shrunk(d, n, B - n), iid, d))
    better.sort()
    rec = [{**_item(lk, iid), "diff": round(d, 2), "common": False} for _, iid, d in better[:REC_ITEMS]]
    if len(rec) < REC_MIN:
        common = [iid for _, iid in sorted(((-n, iid) for iid, (n, _) in acc.items() if _plain(lk, iid)))]
        common += [r["item"]["id"] for r in sorted(items, key=lambda r: -(r["pick"] or 0)) if _plain(lk, r["item"]["id"])]
        for iid in common:
            if len(rec) >= REC_MIN:
                break
            if all(x["id"] != iid for x in rec):
                rec.append({**_item(lk, iid), "diff": None, "common": True})
    return rec


def _best_build(builds: list[dict[str, Any]], lk: Lookup) -> dict[str, Any] | None:
    """The best build (``builds`` best first): of the ordinary three-item builds in at least ``BUILD_SHARE`` of
    the unit's three-item boards, the one with the best (shrunk) 名次差, better or not; none that common: the
    most common ordinary build, marked ``common``."""
    plain = [b for b in builds if all(_plain(lk, i["id"]) for i in b["items"])]
    best = next((b for b in plain if b["diff"] is not None and (b["pick"] or 0) >= BUILD_SHARE), None)
    common = best is None
    if best is None:
        best = max(plain, key=lambda b: b["pick"] or 0, default=None)
    return {"items": best["items"], "diff": best["diff"], "letter": best["letter"], "common": common} if best else None


def info_gaps(builds: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """信息差 (``RULE_GAP``): of a unit's build rows (best first), those rated ``GAP_LETTERS`` whose pick is under the
    median pick of all of them, in the same order."""
    rows = list(builds)
    picks = [b["pick"] for b in rows if _num(b.get("pick"))]
    if not picks:
        return []
    mid = statistics.median(picks)
    return [b for b in rows if b.get("letter") in GAP_LETTERS and _num(b.get("pick")) and b["pick"] < mid]


def unit_tables(docs: dict[str, Any], setdata: SetData) -> dict[str, dict[str, Any]]:
    """{unit id: {unit row, "items": rows, "builds": rows}} for every shop unit the units document has.

    A unit row: name, cost, traits, ``avg`` / ``top4`` / ``win``, ``pick`` (its boards / all boards), ``rec``
    (``_recommend``) and ``build`` (``_best_build``). Item rows: every item of ``ITEM_KINDS`` on it (boards
    holding at least one copy) against all of the unit's boards; build rows: every three-item build against the
    unit's other three-item builds (the listed builds are its three-item boards; ``pick`` = share of them);
    both with ``row_stats``' columns."""
    lk = Lookup(setdata)
    total = _boards_total(docs.get("units"))
    out: dict[str, dict[str, Any]] = {}
    for r in (docs.get("units") or {}).get("results") or []:
        uid = r.get("unit") if isinstance(r, dict) else None
        champ = lk.champs.get(uid) if isinstance(uid, str) else None
        st = summarize(r.get("places")) if champ is not None else None
        if champ is None or st is None or not champ.shop_unit or not _CJK.search(champ.name("zh_cn") or ""):
            continue
        G, A = st["n"], st["avg"]
        items, full = [], []
        doc = (docs.get("unit_items") or {}).get(uid) or {}
        for it in doc.get("items") or []:
            iid, _, copies = str(it.get("itemName") or "").rpartition("-") if isinstance(it, dict) else ("", "", "")
            s = summarize(it.get("places")) if copies == "1" and iid in lk.items and lk.items[iid].kind in ITEM_KINDS else None
            if s and s["n"] >= MIN_BOARDS:
                items.append({"item": _item(lk, iid), **row_stats(s["n"], s["avg"], G, A, pick=s["n"] / G, top4=s["top4"], win=s["win"])})
        for bd in doc.get("builds") or []:
            names = str(bd.get("buildNames") or "").split("|") if isinstance(bd, dict) else []
            s = summarize(bd.get("places")) if len(names) == 3 and all(i in lk.items for i in names) else None
            if s:
                full.append((names, s))
        B = sum(s["n"] for _, s in full)
        AB = sum(s["n"] * s["avg"] for _, s in full) / B if B else 0.0
        builds = [{"items": [_item(lk, i) for i in names], **row_stats(s["n"], s["avg"], B, AB, pick=s["n"] / B, top4=s["top4"], win=s["win"])}
                  for names, s in full if s["n"] >= MIN_BOARDS]
        specials = {k: _best_of_kind([(r["item"]["id"], r["_n"], r["avg"], G, A) for r in items], k, lk) for k in SPECIAL_KINDS}
        _sorted(items)
        _sorted(builds)
        out[uid] = {
            "id": uid, "name": champ.name("zh_cn"), "cost": champ.cost,
            "traits": [lk.traits[t].name("zh_cn") for t in champ.traits if t in lk.traits],
            **_about(uid, lk),
            "avg": _r(A, 2), "top4": _r(st["top4"], 3), "win": _r(st["win"], 3), "pick": _r(G / total, 3) if total else None,
            "rec": _recommend(full, items, lk), "build": _best_build(builds, lk),
            # the best 光明 item and 神器 (better with it than without, shrunk 名次差): Ray asked for them by name per unit
            "radiant": specials["radiant"], "artifact": specials["artifact"],
            "items": items, "builds": builds,
        }
    return out


def _about(uid: str, lk: Lookup) -> dict[str, Any]:
    """The unit's role and ability (compcard.unit_about) for the 弈子 page."""
    from .compcard import unit_about

    return unit_about(uid, lk)


def unit_rows(tables: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The 弈子 list (without each unit's tables), by average placement."""
    rows = [{k: v for k, v in t.items() if k not in ("items", "builds") and not k.startswith("_")} for t in tables.values()]
    rows.sort(key=lambda r: (r["avg"] if r["avg"] is not None else 9.0, r["name"]))
    return rows


# ------------------------------------------------------------------ 装备评级


def item_tiers(tables: dict[str, dict[str, Any]], docs: dict[str, Any], setdata: SetData) -> dict[str, Any]:
    """{"items": rows, "median": the median ``rated``}: every item of ``ITEM_KINDS`` some unit carries with a
    名次差: its 名次差 averaged over its holders (``diff``, weighted by their boards with it), that shrunk like a
    row by its boards with / without it over all holders (``rated``), its tier (``rated`` minus the median of
    all of them against ``ITEM_TIER_EDGES``), its overall average placement / top-4 rate and its best
    ``ITEM_HOLDERS`` holders; by tier, then ``rated``."""
    lk = Lookup(setdata)
    acc: dict[str, list[Any]] = {}
    for uid, t in tables.items():
        for r in t["items"]:
            if r.get("_d") is None:
                continue
            n, m = r["_n"], r["_m"]
            a = acc.setdefault(r["item"]["id"], [0.0, 0.0, 0.0, []])
            a[0] += n
            a[1] += n * r["_d"]
            a[2] += m
            a[3].append((shrunk(r["_d"], n, m), {"id": uid, "name": t["name"], "cost": t["cost"], "diff": r["diff"], "letter": r["letter"]}))
    overall = {}
    for r in (docs.get("items") or {}).get("results") or []:
        s = summarize(r.get("places")) if isinstance(r, dict) else None
        if s:
            overall[str(r.get("itemName"))] = s
    rows = []
    for iid, (n, total, m, hs) in acc.items():
        it = lk.items.get(iid)
        if it is None or not _CJK.search(it.name("zh_cn") or ""):
            continue
        d = total / n
        o = overall.get(iid) or {}
        key = shrunk(d, n, m)
        rows.append({"id": iid, "name": it.name("zh_cn"), "kind": it.kind, "kind_name": KIND_NAMES.get(it.kind, ""),
                     "diff": round(d, 2), "rated": round(key, 2), "_key": key, "avg": _r(o.get("avg"), 2), "top4": _r(o.get("top4"), 3),
                     "holders": [h for _, h in sorted(hs, key=lambda x: x[0])[:ITEM_HOLDERS]]})
    if not rows:
        return {"items": [], "median": None}
    mid = statistics.median(r["_key"] for r in rows)
    for r in rows:
        r["tier"] = next((letter for edge, letter in ITEM_TIER_EDGES if r["_key"] - mid <= edge), "D")
    rows.sort(key=lambda r: (TIER_ORDER[r["tier"]], r["_key"], r["name"]))
    for r in rows:
        r.pop("_key")
    return {"items": rows, "median": round(mid, 3)}


# ------------------------------------------------------------------ 强化评级


def augment_tiers(setdata: SetData, sheets: Sheets | None) -> list[dict[str, Any]]:
    """Every augment the expert sheet letters (S-D) with a Chinese name: its rarity, the letter, the letter
    at each offer stage it can be offered at (that stage's own letter, else the overall one) and its
    description; by letter, rarity, name."""
    from .view import augment_desc

    rows = []
    notes = sheets.augment_notes if sheets else {}
    for aug in setdata.augments:
        name = aug.name("zh_cn")
        note = notes.get(aug.id)
        letter = note.rating if note and note.rating in TIER_ORDER else None
        if not letter or not _CJK.search(name or ""):
            continue
        offered = [s for s in STAGES if s in aug.rounds] or list(STAGES)
        own = {k: v for k, v in (note.stages or {}).items() if v in TIER_ORDER}
        rows.append({"id": aug.id, "name": name, "rarity": aug.tier, "rarity_name": RARITY_NAMES.get(aug.tier or "", ""),
                     "letter": letter, "stages": {s: own.get(s, letter) for s in offered}, "desc": augment_desc(aug.desc.get("zh_cn"))})
    rows.sort(key=lambda a: (TIER_ORDER[a["letter"]], RARITY_ORDER.get(a["rarity"] or "", 9), a["name"]))
    return rows


# ------------------------------------------------------------------ the pages' data, cached per source


def refetch() -> str:
    """What an empty page (no comp, unit or item statistics: the data was not fetched) tells the player to do, as the
    run he is in can: from source the command, in the packaged app the tray's 重新取数据 (config.for_player)."""
    return for_player("运行一次 python -m cloudpeak setup", APP_REFETCH)


class PagesData:
    """What ``pages_api`` serves, built again only when a source changes: ``get_bundles() -> (MetaTFT bundle,
    Blitz bundle)`` (the ones the panel uses), ``get_sheets()`` (the sheets cache), the raw Blitz file and
    MetaTFT's cached documents (by their files)."""

    def __init__(self, setdata: SetData, get_bundles: Callable[[], tuple[Any, Any]], get_sheets: Callable[[], Sheets | None],
                 metatft_dir: Path | None = None, blitz_dir: Path | None = None, queue: str | None = None) -> None:
        from .extstats import CACHE_DIR, queue_for

        self.setdata = setdata
        self.get_bundles = get_bundles
        self.get_sheets = get_sheets
        self.metatft_dir = Path(metatft_dir) if metatft_dir is not None else CACHE_DIR
        self.blitz_dir = blitz_dir
        self.queue = queue or queue_for(setdata.channel)
        self._memo: dict[str, tuple[Any, Any]] = {}

    def _cached(self, name: str, key: Any, build: Callable[[], Any]) -> Any:
        hit = self._memo.get(name)
        if hit is not None and hit[0] == key:
            return hit[1]
        value = build()
        self._memo[name] = (key, value)
        return value

    def _blitz(self) -> tuple[Any, Any, dict[str, Any]]:
        from .compcard import load_blitz_raw

        bundle, blitz = self.get_bundles()
        return bundle, blitz, load_blitz_raw(self.setdata.set_key, self.blitz_dir)

    def comps(self) -> dict[str, Any]:
        bundle, blitz, _ = self._blitz()
        sheets = self.get_sheets()
        rows = self._cached("comps", (id(bundle), id(blitz), id(sheets)), lambda: comp_rows(self.setdata, sheets, bundle, blitz))
        return {"comps": rows, "rules": {"diff": RULE_DIFF, "letter": RULE_LETTER}, "refetch": refetch()}

    def comp(self, key: str) -> dict[str, Any] | None:
        _, blitz, raw = self._blitz()
        bid = key[len("blitz:"):] if key.startswith("blitz:") else key
        b = next((c for c in (blitz or {}).get("comps") or [] if isinstance(c, dict) and (str(c.get("id")) == bid or c.get("slug") == bid)), None)
        if b is None:
            return None
        return self._cached("comp:" + str(b.get("id")), (id(blitz), id(raw)), lambda: comp_detail(b, raw.get(str(b.get("id"))), self.setdata))

    def _tables(self) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        docs = load_metatft_docs(self.metatft_dir, self.queue, self.setdata.set_key)
        return docs, self._cached("tables", id(docs), lambda: unit_tables(docs, self.setdata))

    def units(self) -> dict[str, Any]:
        _, tables = self._tables()
        return {"units": self._cached("unit_rows", id(tables), lambda: unit_rows(tables)), "rules": {"diff": RULE_DIFF, "letter": RULE_LETTER},
                "refetch": refetch()}

    def unit(self, uid: str) -> dict[str, Any] | None:
        _, tables = self._tables()
        t = tables.get(uid)
        if not t:
            return None
        # the unit's own row too (its name, average place, pick, best radiant / artifact): a card on 一图流 opens these
        # tables on their own, without the 弈子 list
        row = {k: v for k, v in t.items() if k not in ("items", "builds") and not k.startswith("_")}
        return {**row, "id": uid, "items": public(t["items"]), "builds": public(t["builds"]), "gaps": public(info_gaps(t["builds"])),
                "rules": {"diff": RULE_DIFF, "letter": RULE_LETTER, "gap": RULE_GAP}}

    def items(self) -> dict[str, Any]:
        docs, tables = self._tables()
        tiers = self._cached("items", id(tables), lambda: item_tiers(tables, docs, self.setdata))
        rows = tiers["items"]
        return {"items": rows, "median": tiers["median"], "kinds": [[k, KIND_NAMES[k]] for k in ITEM_KINDS if any(r["kind"] == k for r in rows)],
                "edges": [[letter, edge] for edge, letter in ITEM_TIER_EDGES], "refetch": refetch()}

    def augments(self) -> dict[str, Any]:
        sheets = self.get_sheets()
        rows = self._cached("augments", id(sheets), lambda: augment_tiers(self.setdata, sheets))
        return {"augments": rows, "captions": AUG_CAPTIONS, "stages": list(STAGES)}



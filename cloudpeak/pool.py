"""Shared pool, shop odds and the chance to hit a target unit (pure functions, no I/O).

Inputs are the panel's plain data: ``state["match"]`` (``MatchState.content()``), a
``HudState`` (or its dict), ``SetData``, the target unit ids (the wiring phase passes the
top comp's units) and ``Holdings`` (``MatchState.holdings()``). ``pool_state`` is the one
panel function; the rest are helpers that the tests and other modules can call.

Pool model
----------
* Copies per unit: ``Champion.pool_count`` (MetaTFT lookup ``units[].poolCount``; Set 19 PBE
  30/25/18/10/9 for tiers 1-5, the 7-costs 9 and drawn as 5-costs via ``poolCost``).
* Remaining = pool - my copies - copies on the other LIVING players' boards (an n-star unit
  holds 3^(n-1) copies). A dead player's units go back to the pool, so they are not taken
  off. The other players' benches are invisible, so remaining is an UPPER bound (``max``);
  ``low`` also takes off my ledger upper bound and is an estimate, not a bound (it still
  ignores the other benches). The boards are only as fresh as the last end-of-game file
  write (``as_of``).
* Units that must be unlocked (Set 19: 32 of 94) show up only in the shops of players who
  unlocked them. A unit counts as unlocked for me when I hold a copy or it is in my shop now;
  the others are left out of my tier's denominator. A locked target is computed as if
  unlocked and flagged ``locked``.

Shop model (per refresh)
------------------------
Each of the 5 slots draws a cost tier from the level's odds (independently), then a copy
from that tier's remaining pool, every copy equally likely; copies shown in one shop are
drawn without replacement. So with ``q`` = the tier's odds, ``N`` = remaining copies of the
tier available to me, ``K`` = remaining copies of the target::

    P(k copies in a shop) = sum_j Binom(j; 5, q) * Hypergeom(k; N, K, j)

Simplifications: the pool is frozen within the computation except for the copies I buy
(other players' rolls and buys, sales and the copies sitting in other shops are ignored);
an empty tier is not redrawn; bench space and selling are ignored; unlock "guaranteed next
shop" rules are ignored.

Rolling for a star level: every refresh costs ``REROLL_COST``; every copy seen is bought
while gold lasts (``cost`` each) and leaves the pool. ``expected_rolls`` is the mean number
of refreshes until enough copies are found (gold not limited); ``hit_within_gold`` the
chance to complete within a gold budget (refreshes plus purchases). Copies already in the
current shop are bought first, at their cost, before any refresh.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any, Iterable, Sequence

from .models import Champion, SetData

SHOP_SLOTS = 5
# Gold per shop refresh. Standard TFT rule; the repo already relies on it (recommend.py:37) and on
# PBE the reroll inference of PurchaseTracker (even gold drops) works with it. Not separately
# confirmed from a Set 19 source.
REROLL_COST = 2
# Copies that make a 2-star and a 3-star unit (3 one-stars combine; 3 two-stars combine).
STAR_COPIES = {2: 3, 3: 9}
# Copies a board unit takes out of the pool: 3^(star-1), capped at the 3-star count. A 4-star (made
# by an effect from a 3-star, not from 27 copies) is assumed to hold 9; not checked for Set 19.
MAX_UNIT_COPIES = 9

# Shop odds by player level, percent for tiers 1..5.
# Levels 2-9: read off the Set 19 PBE HUD odds bar (perceive.parse_odds) on the hand-saved 1080p
#   frames under logs/frames (2026-11-21 games; frames per level 2: 2, 3: 10, 4: 23, 5: 18, 6: 32,
#   7: 21, 8: 1, 9: 5; one more frame read as level 9 showed the level-8 row, a level-up transition).
# Every one of them equals the Set 18 table at https://www.esportstales.com/teamfight-tactics/
#   champion-pool-size-and-draw-chances (read 2026-11-24, "Data updated to Set 18", byline 2026-08-27).
# Levels 1, 10, 11 come from that Set 18 table only: NOT verified for Set 19 (ODDS_VERIFIED below).
# The HUD's own odds bar (HudState.odds) overrides this table for the current level.
SHOP_ODDS: dict[int, tuple[int, int, int, int, int]] = {
    1: (100, 0, 0, 0, 0),
    2: (100, 0, 0, 0, 0),
    3: (75, 25, 0, 0, 0),
    4: (55, 30, 15, 0, 0),
    5: (45, 33, 20, 2, 0),
    6: (30, 40, 25, 5, 0),
    7: (16, 30, 43, 10, 1),
    8: (15, 20, 32, 30, 3),
    9: (10, 17, 25, 33, 15),
    10: (5, 10, 20, 40, 25),
    11: (1, 2, 12, 50, 35),
}
ODDS_VERIFIED = frozenset(range(2, 10))  # levels seen on the Set 19 PBE HUD
# A HUD odds read is trusted when it has 5 numbers summing to 98..102 (perceive.parse_odds does the same).
ODDS_SUM_RANGE = (98, 102)
# Gold assumed for "chance within N gold" when the HUD gold is unknown: a typical all-in roll-down
# (about 50 gold at 4-1 / 4-2). Marked source "rule".
DEFAULT_BUDGET = 50
# Probabilities below this are shown as "<1%"; numbers are rounded to whole percent.
PCT_FLOOR = 0.01
# Decimals kept for probabilities in the panel JSON (0.0001 = 0.01%, finer than anything shown).
P_DECIMALS = 4

NOTE_REMAINING = (
    "剩余张数 = 卡池总数 − 你的份数 − 其他活着的玩家场上的份数（n 星 = 3^(n−1) 张）。"
    "对手备战席看不到，所以这是上限；数据来自最近一次结算文件写入。"
)
NOTE_PROB = (
    "搜到概率是估计：按当前等级的商店概率，每格先抽费用、再从该费剩余卡里等概率抽一张；"
    "只扣你买走的牌，不计别人同时在搜。范围的两端分别用份数下限 + 剩余上限、份数上限 + 剩余估计下限。"
)


# --------------------------------------------------------------------- small readers


def _get(obj: Any, key: str, default: Any = None) -> Any:
    """Attribute or dict key (HudState objects and their dicts are both accepted)."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _copies(star: Any) -> int:
    star = _int(star)
    return min(3 ** (star - 1), MAX_UNIT_COPIES) if star and star > 0 else 0


def _span(a: float | None, b: float | None) -> dict[str, float | None]:
    """``{lo, hi}`` of two scenario values; a None (cannot happen) makes ``hi`` None."""
    vals = [v for v in (a, b) if v is not None]
    lo = min(vals) if vals else None
    hi = None if (a is None or b is None) else max(a, b)
    return {"lo": lo, "hi": hi}


def _p(p: float | None) -> float | None:
    return None if p is None else round(p, P_DECIMALS)


def _pct_text(lo: float | None, hi: float | None) -> str:
    if lo is None or hi is None:
        return "?"

    def one(p: float) -> str:
        return "<1%" if 0 < p < PCT_FLOOR else f"{round(100 * p)}%"

    a, b = one(min(lo, hi)), one(max(lo, hi))
    return a if a == b else f"{a}–{b}"


def _range_text(lo: int, hi: int) -> str:
    return str(lo) if lo == hi else f"{lo}–{hi}"


# --------------------------------------------------------------------- holdings and boards


def held_copies(match: dict[str, Any] | None, holdings: Any = None) -> dict[str, dict[str, Any]]:
    """My copies per unit as a range: ``{id: {"lo", "hi", "board_star", "source"}}``.

    ``lo`` = copies on my board in the last end-of-game write (the bench is invisible);
    ``hi`` = copies acquired per the TFT.log ledger (no sale events) raised to ``lo``. Both
    come from ``match`` and, when given, from ``holdings`` (``recommend.Holdings``: either the
    ``low()/high()`` form or the older ``counts``/``board_star`` form); bounds are merged with
    max, each staying a bound of the same kind."""
    out: dict[str, dict[str, Any]] = {}

    def put(uid: Any, lo: int = 0, hi: int = 0, star: int | None = None, source: str = "") -> None:
        if not isinstance(uid, str) or not uid:
            return
        row = out.setdefault(uid, {"lo": 0, "hi": 0, "board_star": None, "source": []})
        row["lo"] = max(row["lo"], lo)
        row["hi"] = max(row["hi"], hi, row["lo"])
        if star:
            row["board_star"] = max(row["board_star"] or 0, star)
        if source and source not in row["source"]:
            row["source"].append(source)

    me = _get(match, "me") or {}
    board = me.get("board")
    if board is None:
        board = next((p.get("units") for p in _get(match, "players") or [] if p.get("me")), None)
    sums: dict[str, int] = {}  # several units with the same id on the board add up
    stars: dict[str, int] = {}
    for u in board or []:
        uid, star = u.get("id"), _int(u.get("star"))
        if isinstance(uid, str) and uid and star:
            sums[uid] = sums.get(uid, 0) + _copies(star)
            stars[uid] = max(stars.get(uid, 0), star)
    for uid, n in sums.items():
        put(uid, n, n, stars[uid], "eog")
    ledger = _get(match, "ledger") or {}
    for uid, row in (ledger.get("units") or {}).items():
        put(uid, 0, _int(row.get("copies")) or 0, None, "ledger")

    if holdings is not None:
        low, high = _get(holdings, "low"), _get(holdings, "high")
        src = _get(holdings, "source") or "holdings"
        if callable(low) and callable(high):
            ids = _get(holdings, "ids")
            for uid in ids() if callable(ids) else []:
                put(uid, int(low(uid)), int(high(uid)), None, src)
        else:
            stars = _get(holdings, "board_star") or {}
            for uid, star in stars.items():
                put(uid, _copies(star), _copies(star), _int(star), src)
            for uid, n in (_get(holdings, "counts") or {}).items():
                put(uid, 0, _int(n) or 0, None, src)
        for uid, star in (_get(holdings, "board_star") or {}).items():
            if uid in out and _int(star):
                out[uid]["board_star"] = max(out[uid]["board_star"] or 0, star)
    return {u: r for u, r in out.items() if r["hi"] > 0}


def opponent_copies(match: dict[str, Any] | None) -> tuple[dict[str, int], dict[str, Any]]:
    """Copies on the other living players' boards, and what was counted.

    Returns ``({unit id: copies}, {"players": n counted, "skipped_dead": n, "as_of": {...}|None})``."""
    copies: dict[str, int] = {}
    counted = dead = 0
    for p in _get(match, "players") or []:
        if p.get("me"):
            continue
        if p.get("alive") is False:
            dead += 1  # an eliminated player's units return to the pool
            continue
        counted += 1
        for u in p.get("units") or []:
            uid = u.get("id")
            if isinstance(uid, str) and uid:
                copies[uid] = copies.get(uid, 0) + _copies(u.get("star"))
    return copies, {"players": counted, "skipped_dead": dead, "as_of": as_of(match)}


def as_of(match: dict[str, Any] | None) -> dict[str, Any] | None:
    """``{write, stage, length_s}`` of the end-of-game write the boards come from."""
    last = _get(match, "last_write")
    if not isinstance(last, dict):
        return None
    return {"write": last.get("write"), "stage": last.get("stage"), "length_s": last.get("length_s")}


def unlocked_units(held: dict[str, dict[str, Any]], shop: Sequence[str | None] | None = None) -> set[str]:
    """Units known to be unlocked for me: held (any copy) or in my shop now."""
    return {u for u, r in held.items() if r.get("hi", 0) > 0} | {u for u in shop or [] if u}


def pool_remaining(
    setdata: SetData, held: dict[str, dict[str, Any]], opponents: dict[str, int]
) -> dict[str, dict[str, Any]]:
    """Remaining copies per shop unit with a known pool size.

    ``{id: {"pool", "mine_lo", "mine_hi", "opp", "max", "low", "tier"}}``: ``max`` = pool - my
    lower bound - opponents' boards (upper bound: benches unseen); ``low`` = pool - my upper
    bound - opponents' boards (an estimate)."""
    out: dict[str, dict[str, Any]] = {}
    for c in setdata.shop_champions():
        if not c.pool_count:
            continue
        mine = held.get(c.id) or {}
        lo, hi, opp = int(mine.get("lo", 0)), int(mine.get("hi", 0)), int(opponents.get(c.id, 0))
        out[c.id] = {
            "pool": c.pool_count,
            "mine_lo": lo,
            "mine_hi": hi,
            "opp": opp,
            "max": max(0, c.pool_count - lo - opp),
            "low": max(0, c.pool_count - hi - opp),
            "tier": c.shop_tier,
        }
    return out


def tier_remaining(
    setdata: SetData, remaining: dict[str, dict[str, Any]], tier: int, unlocked: set[str], include: Iterable[str] = ()
) -> tuple[int, int]:
    """Remaining copies of one tier that can show up in my shop: ``(max, low)``.

    Units that need unlocking count only when unlocked for me (or listed in ``include``)."""
    extra = set(include)
    hi = lo = 0
    for c in setdata.shop_champions():
        r = remaining.get(c.id)
        if r is None or c.shop_tier != tier:
            continue
        if c.unlockable and c.id not in unlocked and c.id not in extra:
            continue
        hi += r["max"]
        lo += r["low"]
    return hi, lo


# --------------------------------------------------------------------- odds


def level_odds(level: int | None, hud_odds: Sequence[Any] | None = None) -> dict[str, Any] | None:
    """Tier odds (fractions 0..1, tiers 1..5) at a level: the HUD read when valid, else ``SHOP_ODDS``.

    Returns ``{"odds": [5 floats], "percent": [5 ints], "source": "hud"|"rule", "verified": bool,
    "note": str}`` or None when neither is known."""
    table = SHOP_ODDS.get(level) if isinstance(level, int) else None
    hud = [int(x) for x in hud_odds] if hud_odds and len(hud_odds) == 5 and all(_int(x) is not None for x in hud_odds) else None
    if hud and ODDS_SUM_RANGE[0] <= sum(hud) <= ODDS_SUM_RANGE[1]:
        note = "当前等级的概率取自屏幕底栏"
        if table and tuple(hud) != table:
            note += f"（与 {level} 级概率表 {'/'.join(map(str, table))} 不同，以屏幕为准）"
        total = sum(hud)
        return {"odds": [x / total for x in hud], "percent": hud, "source": "hud", "verified": True, "note": note}
    if table is None:
        return None
    verified = level in ODDS_VERIFIED
    note = f"{level} 级概率表" + ("（Set 19 PBE 屏幕实测）" if verified else "（Set 18 数值，Set 19 未核实）")
    return {"odds": [x / 100 for x in table], "percent": list(table), "source": "rule", "verified": verified, "note": note}


@lru_cache(maxsize=4096)
def shop_distribution(q: float, tier_left: int, unit_left: int, slots: int = SHOP_SLOTS) -> tuple[float, ...]:
    """``P(k copies of the target in one shop)`` for k = 0..slots (see the module docstring).

    ``q``: the tier's odds at the level (0..1); ``tier_left``: remaining copies of the tier that can
    show up in my shop (target included); ``unit_left``: remaining copies of the target."""
    dist = [0.0] * (slots + 1)
    n_tier = max(0, tier_left)
    k_unit = max(0, min(unit_left, n_tier))
    q = min(max(q, 0.0), 1.0)
    for j in range(slots + 1):
        pj = math.comb(slots, j) * q**j * (1 - q) ** (slots - j)
        if pj == 0:
            continue
        n = min(j, n_tier)  # an exhausted tier is not redrawn (simplification)
        if n == 0 or k_unit == 0:
            dist[0] += pj
            continue
        total = math.comb(n_tier, n)
        for k in range(0, min(n, k_unit) + 1):
            dist[k] += pj * math.comb(k_unit, k) * math.comb(n_tier - k_unit, n - k) / total
    return tuple(dist)


def p_in_next_shop(q: float, tier_left: int, unit_left: int) -> float:
    """Chance that the next refresh shows at least one copy of the target."""
    return 1.0 - shop_distribution(q, tier_left, unit_left)[0]


def expected_rolls(need: int, q: float, tier_left: int, unit_left: int) -> float | None:
    """Mean number of refreshes to find ``need`` more copies, buying every copy seen (gold not limited).

    None when it cannot happen (tier odds 0 at this level, or fewer copies left than needed)."""
    if need <= 0:
        return 0.0
    if unit_left < need or q <= 0:
        return None
    # e[n] = expected refreshes with n copies still needed; found = need - n copies left the pool
    e = [0.0] * (need + 1)
    for n in range(1, need + 1):
        found = need - n
        dist = shop_distribution(q, tier_left - found, unit_left - found)
        p0 = dist[0]
        if p0 >= 1.0:
            return None
        acc = 1.0
        for k in range(1, len(dist)):
            acc += dist[k] * e[max(0, n - k)]
        e[n] = acc / (1.0 - p0)
    return e[need]


def hit_within_gold(need: int, gold: int, cost: int, q: float, tier_left: int, unit_left: int) -> float:
    """Chance to find and buy ``need`` more copies with ``gold`` (refreshes at ``REROLL_COST`` plus ``cost`` per copy)."""
    if need <= 0:
        return 1.0
    if unit_left < need or q <= 0 or cost <= 0 or gold < REROLL_COST + cost:
        return 0.0
    # win[n][g]: chance to finish with n copies still needed and g gold; every term refers to less
    # gold, so filling g upwards is enough (no recursion, any budget)
    dists = {n: shop_distribution(q, tier_left - (need - n), unit_left - (need - n)) for n in range(1, need + 1)}
    win = [[1.0] * (gold + 1)] + [[0.0] * (gold + 1) for _ in range(need)]
    for g in range(REROLL_COST + cost, gold + 1):
        g2 = g - REROLL_COST
        for n in range(1, need + 1):
            dist = dists[n]
            total = dist[0] * win[n][g2]
            for k in range(1, len(dist)):
                if dist[k]:
                    buy = min(k, n, g2 // cost)
                    total += dist[k] * win[n - buy][g2 - buy * cost]
            win[n][g] = total
    return win[need][gold]


# --------------------------------------------------------------------- per-unit progress


def _scenario(
    need: int, budget: int | None, in_shop: int, cost: int, q: float | None, tier_left: int, unit_left: int
) -> dict[str, Any]:
    """Chance / expected cost for one (need, pool) scenario; copies in the current shop are bought first."""
    if need <= 0:
        return {"need": 0, "p": 1.0, "rolls": 0.0, "gold": 0}
    take = min(in_shop, need)
    if budget is not None:
        take = min(take, budget // cost) if cost > 0 else 0
    rest, left = need - take, unit_left - take
    if q is None:
        return {"need": need, "p": None, "rolls": None, "gold": None}
    rolls = expected_rolls(rest, q, tier_left - take, left)
    gold = None if rolls is None else round(REROLL_COST * rolls + cost * need)
    p = None
    if budget is not None:
        p = hit_within_gold(rest, budget - take * cost, cost, q, tier_left - take, left)
    return {"need": need, "p": p, "rolls": None if rolls is None else round(rolls, 1), "gold": gold}


def unit_progress(
    champ: Champion,
    held: dict[str, Any] | None,
    rem: dict[str, Any] | None,
    tier_left: tuple[int, int] | None,
    odds: dict[str, Any] | None,
    budget: int | None,
    in_shop: int = 0,
    locked: bool = False,
) -> dict[str, Any]:
    """2-star / 3-star progress for one target unit (see ``pool_state`` for the shape)."""
    lo, hi = int((held or {}).get("lo", 0)), int((held or {}).get("hi", 0))
    hi = max(hi, lo)
    name = champ.name()
    cost = champ.cost if isinstance(champ.cost, int) and champ.cost > 0 else None
    tier = champ.shop_tier
    row: dict[str, Any] = {
        "id": champ.id,
        "name": name,
        "cost": champ.cost,
        "tier": tier,
        "held": {"lo": lo, "hi": hi, "board_star": (held or {}).get("board_star"), "source": "+".join((held or {}).get("source") or []) or "none"},
        "need": {},
        "remaining": None,
        "in_shop": in_shop,
        "p_next_shop": None,
        "star": {},
        "locked": locked,
        "text": "",
    }
    for star, copies in STAR_COPIES.items():
        row["need"][str(star)] = {"lo": max(0, copies - hi), "hi": max(0, copies - lo)}
    if rem is None or tier is None or cost is None:
        row["note"] = "不进商店或卡池张数未知，算不了概率"
        row["text"] = f"{name}：持有 {_range_text(lo, hi)} 张；不进商店或卡池张数未知"
        return row
    row["remaining"] = {
        "max": rem["max"],
        "low": rem["low"],
        "pool": rem["pool"],
        "opp": rem["opp"],
        "source": "metatft+eog",
        "note": "上限：对手备战席看不到",
    }
    q = odds["odds"][tier - 1] if odds else None
    t_hi, t_lo = tier_left or (0, 0)
    if q is not None:
        row["p_next_shop"] = _span(_p(p_in_next_shop(q, t_hi, rem["max"])), _p(p_in_next_shop(q, t_lo, rem["low"]))) | {
            "source": "estimate",
            "note": "下一次刷新至少出现一张的概率（上限：对手备战席看不到）",
        }
    for star, copies in STAR_COPIES.items():
        # holding h copies leaves pool - h: the need and the pool left go together (sold copies go back).
        # board: only the board's copies held, the rest sold; kept: every ledger copy still held
        board = _scenario(max(0, copies - lo), budget, in_shop, cost, q, t_hi, rem["max"])
        kept = _scenario(max(0, copies - hi), budget, in_shop, cost, q, t_lo, rem["low"])
        row["star"][str(star)] = {
            "done": lo >= copies,
            "p_budget": None if board["p"] is None or kept["p"] is None else _span(_p(board["p"]), _p(kept["p"])),
            "rolls": _span(board["rolls"], kept["rolls"]),
            "gold": _span(board["gold"], kept["gold"]),
            "source": "estimate",
            "note": f"从下一次刷新起算（当前商店里的先买）；每次刷新 {REROLL_COST} 金，每张 {cost} 金",
        }
    row["text"] = _unit_text(row, odds, budget)
    return row


def _unit_text(row: dict[str, Any], odds: dict[str, Any] | None, budget: int | None) -> str:
    held, rem = row["held"], row["remaining"]
    parts = [f"{row['name']}：持有 {_range_text(held['lo'], held['hi'])} 张"]
    if held["lo"] >= STAR_COPIES[3]:
        parts.append("已三星")
        return "，".join(parts)
    target = 2 if held["lo"] < STAR_COPIES[2] else 3
    need = row["need"][str(target)]
    parts.append(f"{target}★ 还差 {_range_text(need['lo'], need['hi'])}")
    parts.append(f"池里最多剩 {rem['max']}")
    if row["locked"]:
        parts.append("需先解锁")
    if odds is None:
        parts.append("等级未知，算不了概率")
        return "，".join(parts)
    q = odds["odds"][row["tier"] - 1]
    if q <= 0:
        parts.append(f"当前等级刷不到 {row['tier']} 费")
        return "，".join(parts)
    p = row["p_next_shop"]
    parts.append(f"下次刷新见到 {_pct_text(p['lo'], p['hi'])}")
    star = row["star"][str(target)]
    if star["p_budget"] is not None and budget is not None:
        parts.append(f"{budget} 金内 {target}★ {_pct_text(star['p_budget']['lo'], star['p_budget']['hi'])}")
    return "，".join(parts)


# --------------------------------------------------------------------- shop highlight


def shop_highlight(
    shop: Sequence[str | None] | None, targets: Iterable[str], held: dict[str, dict[str, Any]], setdata: SetData | None = None
) -> list[dict[str, Any]] | None:
    """Mark each shop slot: ``kind`` = "completes" (buying every copy of that unit in the shop reaches a
    2-star / 3-star from the copies held), "target", "other" or "empty".

    ``completes`` is the star reached, ``certain`` True when the board copies (lower bound) already
    reach it, False when only the ledger upper bound does (bench copies may be sold)."""
    if not shop:
        return None
    wanted = set(targets)
    champs = setdata.champion_by_id() if setdata else {}
    in_shop: dict[str, int] = {}
    for uid in shop:
        if uid:
            in_shop[uid] = in_shop.get(uid, 0) + 1
    out: list[dict[str, Any]] = []
    for slot, uid in enumerate(shop):
        if not uid:
            out.append({"slot": slot, "id": None, "name": "", "kind": "empty", "target": False, "completes": None, "certain": None, "text": ""})
            continue
        h = held.get(uid) or {}
        lo, hi, n = int(h.get("lo", 0)), int(h.get("hi", 0)), in_shop[uid]
        completes, certain = None, None
        for star in (3, 2):
            need = STAR_COPIES[star]
            if lo < need <= lo + n:
                completes, certain = star, True
                break
        if completes is None:
            for star in (3, 2):
                need = STAR_COPIES[star]
                if lo < need and hi < need <= hi + n:
                    completes, certain = star, False
                    break
        is_target = uid in wanted
        kind = "completes" if completes else ("target" if is_target else "other")
        name = champs[uid].name() if uid in champs else uid
        if completes:
            text = f"买下可升 {completes}★" + ("" if certain else "（若备战席的还在）")
        elif is_target:
            text = "目标棋子"
        else:
            text = ""
        out.append(
            {"slot": slot, "id": uid, "name": name, "kind": kind, "target": is_target, "completes": completes, "certain": certain, "text": text}
        )
    return out


# --------------------------------------------------------------------- Team Planner code

# Team Planner import string, as MetaTFT's "Copy Team Code to Clipboard" builds it
# (https://www.metatft.com/assets/main-BtWte0_P.js, read 2026-11-24): "02", then the first 10
# units that have a code, each as its 3-hex-digit ``units[].code``, empty slots "000", then the
# set key ("TFTSet19"). Set 13 used "01" with 2-digit codes (https://gist.github.com/bangingheads/
# 243e396f78be1a4d49dc0577abf57a0b, 2024-11-21); Set 18+ codes are >= 0x3e9, so 3 digits.
PLANNER_PREFIX = "02"
PLANNER_SLOTS = 10
PLANNER_EMPTY = "000"


def planner_info(unit_ids: Iterable[str], setdata: SetData) -> dict[str, Any]:
    """The Team Planner code for some units, with what was left out and why.

    ``{"code": str|None, "units": [ids used], "skipped": [ids without a code / unknown],
    "dropped": [ids beyond 10], "ambiguous": {id: [other ids sharing its code]}, "note": str}``"""
    champs = setdata.champion_by_id()
    seen: set[str] = set()
    used: list[str] = []
    skipped: list[str] = []
    dropped: list[str] = []
    for uid in unit_ids:
        if not isinstance(uid, str) or uid in seen:
            continue
        seen.add(uid)
        champ = champs.get(uid)
        if champ is None or not champ.planner_code:
            skipped.append(uid)
        elif len(used) < PLANNER_SLOTS:
            used.append(uid)
        else:
            dropped.append(uid)
    by_code: dict[str, list[str]] = {}
    for c in setdata.shop_champions():
        if c.planner_code:
            by_code.setdefault(c.planner_code, []).append(c.id)
    ambiguous = {u: [o for o in by_code.get(champs[u].planner_code or "", []) if o != u] for u in used}
    ambiguous = {u: others for u, others in ambiguous.items() if others}
    code = None
    if used:
        code = PLANNER_PREFIX + "".join(champs[u].planner_code.zfill(3) for u in used)  # type: ignore[union-attr]
        code += PLANNER_EMPTY * (PLANNER_SLOTS - len(used)) + f"TFTSet{setdata.set_key}"
    notes = []
    if skipped:
        notes.append(f"{len(skipped)} 个棋子没有阵容规划代码，未放入")
    if dropped:
        notes.append(f"阵容规划最多 {PLANNER_SLOTS} 个棋子，多出的 {len(dropped)} 个未放入")
    other = list(notes)  # the notes without the shared-code one (the page names those units itself)
    if ambiguous:
        notes.append("有棋子与别的棋子代码相同，导入后可能显示成另一个：" + "、".join(champs[u].name() for u in ambiguous))
    return {"code": code, "units": used, "skipped": skipped, "dropped": dropped, "ambiguous": ambiguous, "note": "；".join(notes),
            "dup_names": [champs[u].name() for u in ambiguous], "note_other": "；".join(other)}


def planner_code(unit_ids: Iterable[str], setdata: SetData) -> str | None:
    """Team Planner import string for up to 10 units (None when none has a code)."""
    return planner_info(unit_ids, setdata)["code"]


# --------------------------------------------------------------------- panel


def pool_state(
    match: dict[str, Any] | None,
    hud: Any,
    setdata: SetData | None,
    target_ids: Sequence[str] | None,
    holdings: Any = None,
) -> dict[str, Any] | None:
    """Pool / odds / star progress panel.

    Returns None without set data. Otherwise::

        {"as_of": {write, stage, length_s}|None, "level": int|None, "gold": int|None,
         "odds": {odds[5], percent[5], source, verified, note}|None,
         "budget": int, "budget_source": "hud"|"rule",
         "boards": {players, skipped_dead, as_of}, "held_note": str,
         "units": [{id, name, cost, tier, held{lo,hi,board_star,source}, need{"2"/"3": {lo,hi}},
                    remaining{max,low,pool,opp,source,note}|None, in_shop, p_next_shop{lo,hi,source,note}|None,
                    star{"2"/"3": {done, p_budget{lo,hi}|None, rolls{lo,hi}, gold{lo,hi}, source}},
                    locked, text}],
         "shop": [{slot, id, name, kind, target, completes, certain, text}]|None,
         "planner": planner_info(...)|None,
         "missing": [Chinese], "notes": [Chinese], "source": "metatft+eog+ledger+hud"}
    """
    if setdata is None:
        return None
    targets = [t for t in target_ids or [] if isinstance(t, str)]
    champs = setdata.champion_by_id()
    missing: list[str] = []
    notes: list[str] = [NOTE_REMAINING, NOTE_PROB]

    held = held_copies(match, holdings)
    opponents, boards = opponent_copies(match)
    if match is None:
        missing.append("没有对局数据：对手场上的牌没扣，剩余张数只扣了你自己的")
    elif boards["as_of"] is None:
        missing.append("还没有结算文件写入：对手场上的牌没扣")
    remaining = pool_remaining(setdata, held, opponents)

    shop = list(_get(hud, "shop") or []) or None
    if shop is not None and not any(shop):
        shop = None
    level = _int(_get(hud, "level"))
    gold = _int(_get(hud, "gold"))
    odds = level_odds(level, _get(hud, "odds"))
    if odds is None:
        missing.append("没读到等级：概率没算")
    budget, budget_source = (gold, "hud") if gold is not None else (DEFAULT_BUDGET, "rule")
    if gold is None:
        notes.append(f"没读到金币：按 {DEFAULT_BUDGET} 金估算")

    unlocked = unlocked_units(held, shop)
    in_shop: dict[str, int] = {}
    for uid in shop or []:
        if uid:
            in_shop[uid] = in_shop.get(uid, 0) + 1

    units: list[dict[str, Any]] = []
    for uid in dict.fromkeys(targets):
        champ = champs.get(uid)
        if champ is None:
            notes.append(f"目标棋子 {uid} 不在静态数据里")
            continue
        rem = remaining.get(uid)
        tier = champ.shop_tier
        tl = tier_remaining(setdata, remaining, tier, unlocked, include=[uid]) if rem is not None and tier else None
        locked = bool(champ.unlockable and uid not in unlocked)
        units.append(unit_progress(champ, held.get(uid), rem, tl, odds, budget, in_shop.get(uid, 0), locked))
    if any(u["locked"] for u in units):
        notes.append("标“需先解锁”的棋子要先满足解锁条件才会进你的商店；概率按已解锁计算")

    highlight = shop_highlight(shop, targets, held, setdata)
    for row in highlight or []:
        flags = _get(hud, "shop_ambiguous") or []
        row["ambiguous"] = bool(row["slot"] < len(flags) and flags[row["slot"]])
    planner = planner_info(targets, setdata) if targets else None
    return {
        "as_of": boards["as_of"],
        "level": level,
        "gold": gold,
        "odds": odds,
        "budget": budget,
        "budget_source": budget_source,
        "boards": boards,
        "held_note": "你的份数是范围：下限 = 结算文件里你场上的份数；上限 = 客户端日志累计获得的份数（卖掉的也算）",
        "units": units,
        "shop": highlight,
        "planner": planner,
        "missing": missing,
        "notes": notes,
        "source": "metatft+eog+ledger+hud",
    }

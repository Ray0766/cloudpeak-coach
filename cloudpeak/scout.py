"""Scout the lobby from the end-of-game file: all eight boards, a strength number, rankings, changes.

Input is ``state["match"]`` (``MatchState.content()``): the eight players of the
newest end-of-game write with their units (set-data ids, stars, items) and
health. The client writes that file when combat starts and when someone is
eliminated (seen: 110 s and 219 s into a game, and the end), so the boards are
the ones fielded for the last combat, without benches or positions, and may be
a round or more old: every block carries ``as_of`` so the panel can say so.

Board strength is a heuristic, not a win chance (Set 19 has no public combat
model): each unit counts its cost, times a star multiplier, times one plus a
bonus per item it holds; the board is the sum. Blitz's comp data has a
``board_strength`` field that could have served as a scale, but it is null in
all 44 Set 19 comps cached on 2026-11-24 (data/ext/blitz/raw-19.json), so the
weights below are hand-set and say so.

Everything here is pure: no file or network I/O.
"""

from __future__ import annotations

from typing import Any, Iterable

from .models import SetData

# Health and attack damage of a unit grow about 1.8x per star (1* 100%, 2* 180%, 3* 324%). This is the
# long-standing TFT rule, NOT re-verified for Set 19: a 2026-11-24 web search found no current source
# with the number. Abilities scale harder than this at 3*, so 3-star units are, if anything, undercounted.
STAR_MULT_PER_STAR = 1.8
# Bonus a unit's value gets per item it holds, by item kind (setdata Item.kind). Hand-set: a completed
# item is worth about a quarter of a carry's power; radiants and artifacts more; emblems mostly add a trait
# (counted low); a lone component is little. Unknown kinds count as "other".
ITEM_BONUS = {"component": 0.1, "completed": 0.25, "emblem": 0.15, "artifact": 0.3, "radiant": 0.4, "other": 0.1}
# Units whose set-data cost is 0 are summons, training dummies and set mechanics: they take no team slot,
# so they add neither strength nor unit count.
MIN_COST_FOR_SLOT = 1
# Cost weight for a unit missing from set data (a client name the alias map does not know yet).
UNKNOWN_COST = 1

STRENGTH_NOTE = "启发式强度：每个棋子 费用 × 1.8^(星级-1) × (1 + 每件装备加成)，全场相加；不是胜率，没算羁绊和站位"
COUNT_NOTE = "场上棋子数（不含 0 费召唤物），约等于人口；看不到备战席，海克斯或羁绊加的人口会让它偏离等级"
CHANGES_NOTE = "和上一次结算写入相比：同名棋子星级升高、份数增加，说明这段时间在 D 牌或买牌（也可能是从备战席换上来）"


def _champs(setdata: SetData | None) -> dict[str, Any]:
    return setdata.champion_by_id() if setdata is not None else {}


def _items(setdata: SetData | None) -> dict[str, Any]:
    return setdata.item_by_id() if setdata is not None else {}


def _star(u: dict[str, Any]) -> int:
    s = u.get("star")
    return int(s) if isinstance(s, (int, float)) and not isinstance(s, bool) and s >= 1 else 1


def _cost(unit: dict[str, Any], champs: dict[str, Any]) -> int:
    """Set-data cost; UNKNOWN_COST when the unit or its cost is not in set data."""
    ch = champs.get(unit.get("id"))
    return ch.cost if ch is not None and isinstance(ch.cost, int) else UNKNOWN_COST


def star_mult(star: int) -> float:
    return STAR_MULT_PER_STAR ** (max(1, int(star)) - 1)


def unit_power(unit: dict[str, Any], champs: dict[str, Any], items: dict[str, Any]) -> float:
    """One unit's share of the board strength (see the module notes)."""
    cost = _cost(unit, champs)
    if cost < MIN_COST_FOR_SLOT:
        return 0.0
    bonus = sum(ITEM_BONUS.get(items[i].kind if i in items else "other", ITEM_BONUS["other"]) for i in unit.get("items") or [])
    return cost * star_mult(_star(unit)) * (1.0 + bonus)


def board_strength(units: Iterable[dict[str, Any]] | None, setdata: SetData | None) -> float:
    champs, items = _champs(setdata), _items(setdata)
    return round(sum(unit_power(u, champs, items) for u in units or []), 1)


def unit_count(units: Iterable[dict[str, Any]] | None, setdata: SetData | None) -> int:
    """Units that take a team slot (cost >= 1; unknown units count)."""
    champs = _champs(setdata)
    return sum(1 for u in units or [] if _cost(u, champs) >= MIN_COST_FOR_SLOT)


def _copies(units: Iterable[dict[str, Any]] | None) -> tuple[dict[str, int], dict[str, int]]:
    """(copies per id as sum of 3^(star-1), highest star per id)."""
    copies: dict[str, int] = {}
    stars: dict[str, int] = {}
    for u in units or []:
        uid = u.get("id")
        if not uid:
            continue
        s = _star(u)
        copies[uid] = copies.get(uid, 0) + 3 ** (s - 1)
        stars[uid] = max(stars.get(uid, 0), s)
    return copies, stars


def board_changes(prev_units: Iterable[dict[str, Any]] | None, cur_units: Iterable[dict[str, Any]] | None, setdata: SetData | None = None) -> dict[str, Any]:
    """What changed on one board between two writes.

    ``star_ups``: units on both boards whose highest star rose; ``new_units`` / ``gone_units``:
    ids only on the new / old board; ``copies_delta``: change in total copies (3^(star-1) each)."""
    champs = _champs(setdata)
    pc, ps = _copies(prev_units)
    cc, cs = _copies(cur_units)

    def name(uid: str) -> str:
        ch = champs.get(uid)
        return ch.name() if ch is not None else uid

    star_ups = [{"id": u, "name": name(u), "from": ps[u], "to": cs[u]} for u in cs if u in ps and cs[u] > ps[u]]
    new = [{"id": u, "name": name(u), "star": cs[u]} for u in cs if u not in ps]
    gone = [{"id": u, "name": name(u), "star": ps[u]} for u in ps if u not in cs]
    return {
        "star_ups": star_ups,
        "new_units": new,
        "gone_units": gone,
        "copies_delta": sum(cc.values()) - sum(pc.values()),
        "rolled": bool(star_ups),
    }


def _rank(values: dict[Any, float]) -> dict[Any, int]:
    """Competition ranking, highest value first (ties share a rank)."""
    order = sorted(values.values(), reverse=True)
    return {k: 1 + order.index(v) for k, v in values.items()}


def unit_view(u: dict[str, Any], champs: dict[str, Any], items: dict[str, Any]) -> dict[str, Any]:
    ch = champs.get(u.get("id"))
    return {
        "id": u.get("id"),
        "name": ch.name() if ch is not None else u.get("id"),
        "cost": ch.cost if ch is not None else None,
        "star": _star(u),
        "items": [{"id": i, "name": items[i].name() if i in items else i} for i in u.get("items") or []],
        "power": round(unit_power(u, champs, items), 1),
    }


def _write_of(snap: dict[str, Any] | None) -> int | None:
    if not isinstance(snap, dict):
        return None
    w = snap.get("write")
    if w is None:
        w = (snap.get("last_write") or {}).get("write")
    return w if isinstance(w, int) else None


def _players_by_key(snap: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for p in (snap or {}).get("players") or []:
        if isinstance(p, dict):
            out[str(p.get("key") or f"slot{p.get('slot')}")] = p
    return out


def lobby_ranks(players: list[dict[str, Any]], setdata: SetData | None) -> dict[Any, dict[str, Any]]:
    """slot -> {strength, strength_rank, hp_rank} for the players still alive (ranks among them)."""
    alive = [p for p in players if p.get("alive")]
    strength = {p.get("slot"): board_strength(p.get("units"), setdata) for p in players}
    s_rank = _rank({p.get("slot"): strength[p.get("slot")] for p in alive})
    h_rank = _rank({p.get("slot"): float(p.get("health") or 0) for p in alive})
    return {
        p.get("slot"): {"strength": strength[p.get("slot")], "strength_rank": s_rank.get(p.get("slot")), "hp_rank": h_rank.get(p.get("slot"))}
        for p in players
    }


def scout_state(match: dict[str, Any] | None, prev_snapshot: dict[str, Any] | None, setdata: SetData | None) -> dict[str, Any] | None:
    """The scout table for the panel. None between games.

    ``match``: ``state["match"]``. ``prev_snapshot``: the players of the write before the current one,
    either a ``games.make_snapshot`` record or an earlier ``state["match"]`` (both have ``players`` with
    ``key`` / ``slot`` / ``units``); None when there is none. The wiring keeps it: whenever
    ``match["last_write"]["write"]`` grows, the content it had before becomes ``prev_snapshot``."""
    if not match:
        return None
    champs, items = _champs(setdata), _items(setdata)
    last = match.get("last_write") or {}
    players_in = [p for p in match.get("players") or [] if isinstance(p, dict)]
    as_of = {"write": last.get("write"), "stage": last.get("stage"), "length_s": last.get("length_s"), "alive": last.get("alive")}
    notes = []
    if not players_in:
        return {
            "available": False,
            "note": "这局还没有结算文件写入，看不到其他人的棋盘（客户端在开战和有人出局时写这个文件）",
            "as_of": as_of,
            "players": [],
            "ranking": {"strength": [], "hp": []},
            "me": None,
        }
    if setdata is None:
        notes.append("没有静态数据：强度和人口按未知棋子算（每个 1 费）")

    cur_write = _write_of(match)
    prev_ok = (
        isinstance(prev_snapshot, dict)
        and str(prev_snapshot.get("game_id")) == str(match.get("game_id"))
        and _write_of(prev_snapshot) is not None
        and cur_write is not None
        and _write_of(prev_snapshot) < cur_write
    )
    prev_players = _players_by_key(prev_snapshot) if prev_ok else {}
    if not prev_ok:
        notes.append("没有更早的一次写入可比，变化一栏为空")

    ranks = lobby_ranks(players_in, setdata)
    players = []
    for p in players_in:
        key = str(p.get("key") or f"slot{p.get('slot')}")
        units = [u for u in p.get("units") or [] if isinstance(u, dict)]
        views = sorted((unit_view(u, champs, items) for u in units), key=lambda v: (-(v["cost"] or 0), -v["star"], v["name"]))
        prev = prev_players.get(key)
        changes = board_changes(prev.get("units"), units, setdata) if prev is not None else None
        r = ranks[p.get("slot")]
        players.append(
            {
                "slot": p.get("slot"),
                "key": p.get("key"),
                "name": p.get("name") or "",  # game name only (the snapshot never carries the tag)
                "me": bool(p.get("me")),
                "health": p.get("health"),
                "alive": bool(p.get("alive")),
                "standing": p.get("standing"),
                "comp": None,  # filled by the wiring phase from comps.classify_board
                "units": views,
                "strength": r["strength"],
                "strength_rank": r["strength_rank"],
                "hp_rank": r["hp_rank"],
                "unit_count": unit_count(units, setdata),
                "changes": changes,
                "changes_since": _write_of(prev_snapshot) if changes is not None else None,
            }
        )
    alive = [p for p in players if p["alive"]]
    by_strength = sorted(alive, key=lambda p: (p["strength_rank"], p["slot"]))
    by_hp = sorted(alive, key=lambda p: (p["hp_rank"], p["slot"]))
    me = next((p for p in players if p["me"]), None)
    me_block = None
    if me is not None:
        n = len(alive)
        if me["alive"]:
            text = f"场面 {me['strength_rank']}/{n} · 血量 {me['hp_rank']}/{n}"
        else:
            text = "你已出局"
        me_block = {"slot": me["slot"], "strength_rank": me["strength_rank"], "hp_rank": me["hp_rank"], "alive_players": n, "text": text}
    return {
        "available": True,
        "note": "；".join(notes),
        "as_of": as_of,
        "source": "eog",
        "players": players,
        "ranking": {
            "strength": [{"slot": p["slot"], "name": p["name"], "me": p["me"], "value": p["strength"], "rank": p["strength_rank"]} for p in by_strength],
            "hp": [{"slot": p["slot"], "name": p["name"], "me": p["me"], "value": p["health"], "rank": p["hp_rank"]} for p in by_hp],
        },
        "me": me_block,
        "strength_source": "rule",
        "strength_note": STRENGTH_NOTE,
        "count_note": COUNT_NOTE,
        "changes_note": CHANGES_NOTE,
        "hp_source": "eog",
    }

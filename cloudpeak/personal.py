"""The player's own results next to the field: average placement by comp, carry unit and item.

Mine: the games in ``data/stats.db`` marked ``is_me`` (final boards, set-data ids)
and the final records in ``logs/games/index.jsonl`` (``final_board`` +
``placement``); a game in both counts once. Games whose placement is only a
range (the server ended the match with several players alive) are left out and
counted.

The field: MetaTFT's aggregates in the ``ext_stats`` table of the same database
(``unit`` / ``item``: boards that fielded the unit / held the item) and the
MetaTFT comp clusters of the bundle (``extstats.load_bundle``), whose ``units``
are also what my boards are classified against (overlap, below). A comp label
from ``comps.classify_board`` can replace the local classification later.

A gap is only flagged with enough games: at least ``MIN_GAMES_FOR_FLAG`` and a
difference of at least ``FLAG_Z`` standard errors (placement spread of a
uniform 1..8 draw). Below that the row is shown with its sample size and no
verdict.

LP needs the Riot API (tft-league-v1) and a key the player does not have yet:
:func:`lp_state` is a stub that says so.

The loaders open the database read-only; :func:`personal_state` is pure.
"""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .games import latest_records, valid_placement
from .models import SetData

# A comp counts as "the same" when the shared units are at least half of the larger unit list:
# the same rule and threshold blitz.link_metatft uses (cloudpeak/blitz.py:44).
COMP_MIN_OVERLAP = 0.5
# A carry holds at least this many items (the unit the player itemised); boards without one have no carry.
CARRY_MIN_ITEMS = 2
# Item kinds that count as "an item the board was built around" (components and other odds and ends do not).
ITEM_KINDS = ("completed", "radiant", "artifact", "emblem")
# Flag a gap only from this many games of mine in the row. With 10 games the standard error of an average
# placement is about 0.72 places, so anything flagged is at least ~1.4 places off.
MIN_GAMES_FOR_FLAG = 10
# Standard deviation of a placement drawn uniformly from 1..8: sqrt((8^2 - 1) / 12) = 2.29. Real placement
# spreads are close to this (every lobby has one of each placement), so it serves as the noise scale.
PLACEMENT_SD = math.sqrt((8 ** 2 - 1) / 12)
# A gap is flagged when it is at least this many standard errors (about 95% two-sided).
FLAG_Z = 2.0
# The lobby-wide average placement (every lobby has places 1..8).
FIELD_AVG = 4.5


def _ro(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)


def _last_final_records(index_path: Path) -> list[dict[str, Any]]:
    """The final line per game of index.jsonl (GameRecorder.games: start-of-game lines are skipped)."""
    try:
        lines = Path(index_path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return latest_records(lines)


def load_my_games(db_path: Path | None, index_path: Path | None, alias: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """My finished games: [{game_id, placement (int|None), units: [Unit], source, queue, ranked, set}].

    stats.db rows win over index rows for the same game (their unit ids are already set-data ids), except
    a stats.db row without a placement 1-8 (a start-of-game write stored by earlier versions: -1, no units).
    A placement outside 1-8 is None."""
    alias = alias or {}
    out: dict[str, dict[str, Any]] = {}
    for row in _last_final_records(index_path) if index_path else []:
        board = row.get("final_board") or []
        if not row.get("final") or not board:
            continue
        units = [
            {"id": alias.get(str(u.get("id")), str(u.get("id"))), "star": u.get("star"), "items": [str(i) for i in u.get("items") or [] if i]}
            for u in board
            if isinstance(u, dict) and u.get("id")
        ]
        out[str(row.get("game_id"))] = {
            "game_id": str(row.get("game_id")),
            "placement": valid_placement(row.get("placement")),
            "units": units,
            "source": "index",
            "queue": row.get("queue"),
            "ranked": row.get("ranked"),
            "set": row.get("set"),
        }
    if db_path and Path(db_path).exists():
        conn = _ro(db_path)
        try:
            rows = conn.execute(
                "SELECT p.match_id, p.player, p.placement, m.set_key, m.queue, m.ranked FROM players p "
                "JOIN matches m ON m.match_id = p.match_id WHERE p.is_me = 1"
            ).fetchall()
            for match_id, player, placement, set_key, queue, ranked in rows:
                if valid_placement(placement) is None and str(match_id) in out:
                    continue  # no result stored: the index record of the game stands
                units = [
                    {"id": uid, "star": star, "items": json.loads(items or "[]")}
                    for uid, star, items in conn.execute(
                        "SELECT unit_id, star, items FROM units WHERE match_id = ? AND player = ? ORDER BY slot", (match_id, player)
                    )
                ]
                out[str(match_id)] = {
                    "game_id": str(match_id),
                    "placement": valid_placement(placement),
                    "units": units,
                    "source": "stats.db",
                    "queue": queue,
                    "ranked": None if ranked is None else bool(ranked),
                    "set": set_key,
                }
        finally:
            conn.close()
    return list(out.values())


def load_field_stats(db_path: Path | None, set_key: str | None, source: str | None = None) -> dict[str, Any] | None:
    """MetaTFT's per-unit and per-item aggregates from ext_stats: {source, set_key, fetched_at, unit: {id: row}, item: {id: row}}.

    Without ``source`` the source with the most rows for the set is used (``metatft-pbe`` on the PBE)."""
    if not db_path or not Path(db_path).exists():
        return None
    conn = _ro(db_path)
    try:
        where, args = "kind IN ('unit','item')", []
        if set_key:
            where += " AND set_key = ?"
            args.append(set_key)
        if source is None:
            row = conn.execute(f"SELECT source, COUNT(*) FROM ext_stats WHERE {where} GROUP BY source ORDER BY COUNT(*) DESC LIMIT 1", args).fetchone()
            if not row:
                return None
            source = row[0]
        out: dict[str, Any] = {"source": source, "set_key": set_key, "fetched_at": None, "unit": {}, "item": {}}
        for kind, key1, games, avg, top4, fetched in conn.execute(
            f"SELECT kind, key1, games, avg_place, top4, fetched_at FROM ext_stats WHERE {where} AND source = ?", args + [source]
        ):
            out[kind][key1] = {"games": games, "avg_place": avg, "top4": top4}
            out["fetched_at"] = max(out["fetched_at"] or 0, fetched or 0) or None
        return out
    finally:
        conn.close()


# ------------------------------------------------------------------ pure


def comp_overlap(board_ids: set[str], comp_units: Iterable[str]) -> float:
    cu = set(comp_units)
    if not board_ids or not cu:
        return 0.0
    return len(board_ids & cu) / max(len(board_ids), len(cu))


def classify(units: Iterable[dict[str, Any]], comps: list[dict[str, Any]] | None) -> tuple[dict[str, Any] | None, float]:
    """The MetaTFT comp sharing the most of this board (ties: better average placement); None below COMP_MIN_OVERLAP."""
    ids = {u.get("id") for u in units if u.get("id")}
    best, best_key = None, (0.0, -9.0)
    for c in comps or []:
        key = (comp_overlap(ids, c.get("units") or []), -float(c.get("avg_place") or 9))
        if key > best_key:
            best, best_key = c, key
    ov = best_key[0]
    return (best, ov) if best is not None and ov >= COMP_MIN_OVERLAP else (None, ov)


def _kind(item_id: str, items: dict[str, Any]) -> str:
    it = items.get(item_id)
    return it.kind if it is not None else "completed"  # unknown ids are kept (set data may lag the client)


def carry_of(units: Iterable[dict[str, Any]], setdata: SetData | None) -> dict[str, Any] | None:
    """The unit holding the most items (at least CARRY_MIN_ITEMS); ties go to the higher cost, then star."""
    champs = setdata.champion_by_id() if setdata is not None else {}
    items = setdata.item_by_id() if setdata is not None else {}
    best, best_key = None, None
    for u in units:
        n = sum(1 for i in u.get("items") or [] if _kind(i, items) in ITEM_KINDS)
        if n < CARRY_MIN_ITEMS:
            continue
        ch = champs.get(u.get("id"))
        key = (n, (ch.cost or 0) if ch is not None else 0, u.get("star") or 0)
        if best_key is None or key > best_key:
            best, best_key = u, key
    return best


def _comp_name(comp: dict[str, Any], setdata: SetData | None) -> str:
    champs = setdata.champion_by_id() if setdata is not None else {}
    traits = setdata.trait_by_id() if setdata is not None else {}
    parts = []
    for key in comp.get("name_parts") or []:
        if key in champs:
            parts.append(champs[key].name())
        elif key in traits:
            parts.append(traits[key].name())
    if not parts:
        parts = [champs[u].name() for u in (comp.get("units") or [])[:2] if u in champs]
    return " · ".join(parts) or str(comp.get("id"))


def gap_flag(n: int, gap: float | None, min_games: int = MIN_GAMES_FOR_FLAG) -> tuple[bool, str]:
    """(flagged, text). Positive gap = my average placement is worse (higher) than the field's."""
    if gap is None:
        return False, "没有大盘数字"
    if n < min_games:
        return False, f"样本不足（{n}/{min_games} 局），不下结论"
    need = FLAG_Z * PLACEMENT_SD / math.sqrt(n)
    if abs(gap) < need:
        return False, f"差 {gap:+.2f} 名，在误差内（{n} 局要差 {need:.1f} 名以上才算）"
    return True, (f"比大盘差 {gap:.2f} 名" if gap > 0 else f"比大盘好 {-gap:.2f} 名")


def _row(key: str, name: str, places: list[int], field_row: dict[str, Any] | None, min_games: int) -> dict[str, Any]:
    n = len(places)
    avg = sum(places) / n
    field_avg = field_row.get("avg_place") if field_row else None
    gap = round(avg - field_avg, 2) if isinstance(field_avg, (int, float)) else None
    flagged, text = gap_flag(n, gap, min_games)
    return {
        "id": key,
        "name": name,
        "games": n,
        "avg_place": round(avg, 2),
        "top4": round(sum(1 for p in places if p <= 4) / n, 2),
        "field_avg": round(field_avg, 2) if isinstance(field_avg, (int, float)) else None,
        "field_games": field_row.get("games") if field_row else None,
        "gap": gap,
        "flag": flagged,
        "flag_text": text,
    }


def _sorted(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (not r["flag"], -r["games"], -(r["gap"] or 0)))


def lp_state() -> dict[str, Any]:
    """Stub: LP needs the Riot API (tft-league-v1 by-puuid) and a key the player does not have yet."""
    return {
        "available": False,
        "source": "riot-api",
        "note": "LP 曲线还没有：要用 Riot API（tft-league-v1）取排位分，这一版还没接；PBE 本来没有排位分",
    }


def personal_state(
    my_games: list[dict[str, Any]] | None,
    field: dict[str, Any] | None,
    bundle: dict[str, Any] | None,
    setdata: SetData | None,
    *,
    min_games: int = MIN_GAMES_FOR_FLAG,
) -> dict[str, Any]:
    """My average placement by comp, carry unit and item, each next to the field's, with sample sizes."""
    games = [g for g in my_games or [] if isinstance(g, dict)]
    placed = [g for g in games if isinstance(g.get("placement"), int)]
    excluded = len(games) - len(placed)
    champs = setdata.champion_by_id() if setdata is not None else {}
    items = setdata.item_by_id() if setdata is not None else {}
    comps = (bundle or {}).get("comps") or []
    field = field or {}
    missing = []
    if not comps:
        missing.append("没有 MetaTFT 阵容数据，无法按阵容归类")
    if not field.get("unit") and not field.get("item"):
        missing.append("没有 MetaTFT 棋子/装备统计（data/stats.db 的 ext_stats）")
    if not placed:
        return {
            "available": False,
            "games": 0,
            "excluded": excluded,
            "note": "还没有确定名次的对局" + (f"（{excluded} 局名次只知道范围，没算）" if excluded else ""),
            "missing": missing,
            "lp": lp_state(),
        }
    by_comp: dict[str, list[int]] = {}
    comp_of: dict[str, dict[str, Any]] = {}
    by_carry: dict[str, list[int]] = {}
    by_item: dict[str, list[int]] = {}
    unclassified = 0
    for g in placed:
        units = [u for u in g.get("units") or [] if isinstance(u, dict)]
        comp, _ = classify(units, comps)
        if comp is None:
            unclassified += 1
        else:
            cid = str(comp.get("id"))
            by_comp.setdefault(cid, []).append(g["placement"])
            comp_of[cid] = comp
        carry = carry_of(units, setdata)
        if carry is not None:
            by_carry.setdefault(carry["id"], []).append(g["placement"])
        for iid in {i for u in units for i in u.get("items") or [] if _kind(i, items) in ITEM_KINDS}:
            by_item.setdefault(iid, []).append(g["placement"])
    places = [g["placement"] for g in placed]
    comp_rows = [
        _row(cid, _comp_name(comp_of[cid], setdata), p,
             {"avg_place": comp_of[cid].get("avg_place"), "games": comp_of[cid].get("games")}, min_games)
        for cid, p in by_comp.items()
    ]
    carry_rows = [
        _row(uid, champs[uid].name() if uid in champs else uid, p, (field.get("unit") or {}).get(uid), min_games)
        for uid, p in by_carry.items()
    ]
    item_rows = [
        _row(iid, items[iid].name() if iid in items else iid, p, (field.get("item") or {}).get(iid), min_games)
        for iid, p in by_item.items()
    ]
    flagged = sum(r["flag"] for r in comp_rows + carry_rows + item_rows)
    note = f"{len(placed)} 局有确定名次" + (f"，{excluded} 局只知道名次范围没算" if excluded else "")
    note += f"；至少 {min_games} 局、差距超过误差才标出" + (f"，目前标出 {flagged} 项" if flagged else "，目前没有能下结论的项")
    return {
        "available": True,
        "games": len(placed),
        "excluded": excluded,
        "overall": {
            "games": len(placed),
            "avg_place": round(sum(places) / len(places), 2),
            "top4": round(sum(1 for p in places if p <= 4) / len(places), 2),
            "win": round(sum(1 for p in places if p == 1) / len(places), 2),
            "field_avg": FIELD_AVG,
        },
        "by_comp": _sorted(comp_rows),
        "by_carry": _sorted(carry_rows),
        "by_item": _sorted(item_rows),
        "unclassified": unclassified,
        "min_games": min_games,
        "note": note,
        "missing": missing,
        "source": {
            "mine": "stats.db + index.jsonl（终局棋盘）",
            "field": (field.get("source") or "metatft") if field else None,
            "comp": (bundle or {}).get("source"),
            "field_note": "大盘：阵容是 MetaTFT 同一阵容的均名；主 C 和装备是所有带这个棋子/装备的棋盘的均名（不只是主 C）",
            "comp_note": f"阵容按棋子重合度归类（重合 / 较大阵容棋子数 ≥ {COMP_MIN_OVERLAP}）",
            "carry_note": f"主 C = 带成装最多的棋子（至少 {CARRY_MIN_ITEMS} 件）",
        },
        "lp": lp_state(),
    }

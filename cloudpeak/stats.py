"""Local statistics store (SQLite) for item / unit / augment results.

Two layers, one database (``data/stats.db``):

* raw matches  - one row per player per match, with their final board. Fed by
  the client's own end-of-game files (8 boards per game the player plays) and,
  later, by any crawler that produces the same shape. Aggregates are computed
  from these rows with their sample size, so a number is never shown without
  how many games it rests on. A later record of a stored match (a write further
  into the game, or the real end of a game whose start-of-game write earlier
  versions stored with every placement -1) replaces its rows (``ingest_eog_files``).
* precomputed  - stats someone else already aggregated (``ext_stats``), kept
  separate and labelled with their source.

Player identifiers are stored as salted hashes (random per-install salt in
``data/.stats_salt``); names are not stored.

``augment_picks`` is written at the end of each game by
``cloudpeak.augments.AugmentPicks.finish`` (the end-of-game file's augment list is
empty): the pick comes from a click on the panel, or from the screen (the icon
newly shown in the picked-augment box after an offer, ``vision.read_augments``).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .config import DATA_DIR

DB_PATH = DATA_DIR / "stats.db"
SALT_PATH = DATA_DIR / ".stats_salt"
_salt_cache: str | None = None


def open_readonly(db_path: Path) -> sqlite3.Connection:
    """Open an existing database without creating it. Quote URI delimiters in the player's path."""
    return sqlite3.connect(Path(db_path).absolute().as_uri() + "?mode=ro", uri=True)


def _salt() -> str:
    """A random per-install salt kept out of version control, so stored hashes cannot be tested against known PUUIDs."""
    global _salt_cache
    if _salt_cache is None:
        try:
            _salt_cache = SALT_PATH.read_text(encoding="utf-8").strip()
        except OSError:
            _salt_cache = ""
        if not _salt_cache:
            _salt_cache = secrets.token_hex(16)
            SALT_PATH.parent.mkdir(parents=True, exist_ok=True)
            SALT_PATH.write_text(_salt_cache, encoding="utf-8")
    return _salt_cache


def salt_for_reading() -> None:
    """For a process that only shows what is in the home (the demo, the UI fit check): a home without a salt file
    is not given one - the first hash would create ``data/.stats_salt`` - and a salt made up for this process is
    used instead. Its hashes tell the players on a page apart, which is all those pages need of them; a home that
    has its salt uses it as ever."""
    global _salt_cache
    if _salt_cache is None and not SALT_PATH.exists():
        _salt_cache = secrets.token_hex(16)

SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    match_id   TEXT PRIMARY KEY,
    source     TEXT NOT NULL,          -- 'eog' (own client file) | 'riot-api' | ...
    set_key    TEXT,
    queue      TEXT,
    ranked     INTEGER,
    ended_at   REAL,
    length_s   REAL,
    added_at   REAL
);
CREATE TABLE IF NOT EXISTS players (
    match_id   TEXT NOT NULL,
    player     TEXT NOT NULL,          -- salted hash of the PUUID
    placement  INTEGER,
    is_me      INTEGER DEFAULT 0,
    PRIMARY KEY (match_id, player)
);
CREATE TABLE IF NOT EXISTS units (
    match_id   TEXT NOT NULL,
    player     TEXT NOT NULL,
    slot       INTEGER NOT NULL,
    unit_id    TEXT NOT NULL,          -- canonical champion id (set data), raw id if unknown
    star       INTEGER,
    items      TEXT,                   -- JSON list of item ids
    PRIMARY KEY (match_id, player, slot)
);
CREATE TABLE IF NOT EXISTS unit_items (
    match_id   TEXT NOT NULL,
    player     TEXT NOT NULL,
    slot       INTEGER NOT NULL,
    unit_id    TEXT NOT NULL,
    item_id    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_unit_items ON unit_items(unit_id, item_id);
CREATE TABLE IF NOT EXISTS augment_picks (
    match_id   TEXT NOT NULL,
    player     TEXT NOT NULL,
    stage      TEXT,
    augment_id TEXT NOT NULL,
    PRIMARY KEY (match_id, player, augment_id)
);
CREATE TABLE IF NOT EXISTS ext_stats (
    source     TEXT NOT NULL,          -- e.g. 'metatft'
    set_key    TEXT,
    kind       TEXT NOT NULL,          -- 'unit_item' | 'item' | 'unit' | 'augment' | 'comp'
    key1       TEXT NOT NULL,          -- unit id / item id / augment id / comp id
    key2       TEXT NOT NULL DEFAULT '',  -- item id for unit_item
    games      INTEGER,
    avg_place  REAL,
    top4       REAL,
    win        REAL,
    fetched_at REAL,
    PRIMARY KEY (source, set_key, kind, key1, key2)
);
"""


# A board's placement as a result: 1-8. The start-of-game write that earlier versions stored as a
# match has every placement -1 (``games.is_blank``); aggregates and counts leave such boards out.
PLACED = "p.placement BETWEEN 1 AND 8"


def player_hash(puuid: str) -> str:
    return hashlib.sha256((_salt() + (puuid or "")).encode("utf-8")).hexdigest()[:20]


@dataclass
class Stat:
    games: int
    avg_place: float
    top4: float
    win: float

    def to_dict(self) -> dict[str, Any]:
        return {"games": self.games, "avg_place": round(self.avg_place, 2), "top4": round(self.top4, 3), "win": round(self.win, 3)}


# ------------------------------------------------------------ item gains
#
# An item's value on a unit is its gain over the unit's own baseline: average placement of
# boards where the unit held the item minus the unit's average placement over all its games
# (both from the same source and time window). Negative = better. Within one unit this keeps
# the order of the raw averages, so what actually fixes the ranking is (a) shrinking small
# samples and (b) keeping items that are not ordinary build choices out of the main list.
# Across units (who should hold an item) the baseline is what makes the numbers comparable.

# Shrinkage: score = prior + (gain - prior) * n / (n + GAIN_SHRINK_GAMES), the posterior mean of a
# normal-normal model whose prior mean is the unit's own mean item gain (empirical Bayes, one prior
# per unit: ``unit_prior_gain``). No evidence = the item does what an average item does on this
# unit, not "nothing": for a unit that rarely carries (Camille: its items average +0.23 against its
# baseline, the boards that hand it items do worse) a prior of 0 made small samples look relatively
# good. The constant is sigma^2 / tau^2: per-game placement variance sigma^2 = 5.25 (uniform 1..8), and the spread of
# true item gains on one unit tau = 0.26 placements, measured once on the MetaTFT PBE window of
# 2026-11-21 (1420 unit x completed-item rows with >= 1000 games; observed variance of within-unit
# gains 0.068 minus mean sampling variance 0.001). 5.25 / 0.067 = 79, rounded to 80.
GAIN_SHRINK_GAMES = 80
# Below this many games an item is listed but not ranked: the standard error of an average
# placement is about 2.3 / sqrt(n) = 0.23 placements at n = 100, close to tau itself.
GAIN_MIN_GAMES = 100

# Items that are not normal build choices and are listed apart from them, with the reason:
SPECIAL_ITEMS = {
    # random items each round in 3 slots; boards with spare components early, not a carry's build
    "DA_ThiefsGloves": "thief",
    "DA_ThiefsGlovesRadiant": "thief",
    # +1 team size; a board-level item that marks rich boards, not something a unit "uses"
    "DA_TacticiansCrown": "tactician",
    "DA_TacticiansCape": "tactician",
    "DA_TacticiansShield": "tactician",
}
# Support items (setdata kind "other", tag Item.Support in the MetaTFT lookup, read 2026-11-24)
SUPPORT_ITEMS = {"DA_ChaliceOfPower", "DA_RanduinsOmen", "DA_ZekesHerald", "DA_ZZRotPortal"}
# Display order of the groups: ordinary completed items first
ITEM_GROUP_ORDER = ("normal", "special", "emblem", "radiant", "artifact", "support", "component", "other")
ITEM_GROUP_NOTES = {
    "normal": "普通成装：按相对该棋子平均名次的增益排序，小样本向该棋子装备的平均增益收缩",
    "special": "窃贼手套、金铲铲冠冕类：不是普通出装选择，好名次多来自有富余散件或经济的强势局",
    "emblem": "纹章：价值取决于羁绊能否升档，不看棋子本身",
    "radiant": "光明装备：只能从光明海克斯/军械库拿到，不能合成",
    "artifact": "神器：只能从军械库/奥恩拿到，不能合成",
    "support": "辅助装备：加成给队友，不是主C的出装",
    "component": "散件",
    "other": "其他（任务道具、专属道具等）",
}


def item_group(item_id: str, kind: str | None) -> str:
    """Which list an item belongs in: ``normal`` for ordinary completed items, else why it is apart."""
    if item_id in SPECIAL_ITEMS:
        return "special"
    if item_id in SUPPORT_ITEMS:
        return "support"
    if kind == "completed":
        return "normal"
    return kind if kind in ITEM_GROUP_ORDER else "other"


def shrink_gain(gain: float, games: int | float, k: float = GAIN_SHRINK_GAMES, prior: float = 0.0) -> float:
    """Gain pulled toward ``prior`` (the unit's mean item gain, ``unit_prior_gain``) by the sample
    size (see GAIN_SHRINK_GAMES). ``prior`` 0 is the plain shrink toward no effect."""
    n = max(0.0, float(games or 0))
    return prior + (gain - prior) * n / (n + k) if n + k > 0 else prior


def unit_prior_gain(
    baseline: dict[str, Any] | None,
    rows: Iterable[dict[str, Any]],
    kinds: dict[str, str] | None = None,
    *,
    k: float = GAIN_SHRINK_GAMES,
) -> float:
    """The unit's own mean item gain, the prior every item on it is shrunk toward.

    Mean of (avg_place with the item - the unit's avg_place) over its ordinary completed items
    (``item_group`` "normal"), each weighted n / (n + k): its precision under the same model
    (variance tau^2 + sigma^2 / n, with k = sigma^2 / tau^2), so a 40-game item counts a third
    of a 4000-game one. 0 without a baseline or without such rows."""
    base = baseline.get("avg_place") if isinstance(baseline, dict) else None
    if not isinstance(base, (int, float)):
        return 0.0
    kinds = kinds or {}
    num = den = 0.0
    for r in rows:
        item, games, avg = r.get("item"), float(r.get("games") or 0), r.get("avg_place")
        if not item or games <= 0 or not isinstance(avg, (int, float)) or item_group(item, kinds.get(item)) != "normal":
            continue
        w = games / (games + k)
        num += w * (float(avg) - float(base))
        den += w
    return num / den if den else 0.0


def rank_item_gains(
    baseline: dict[str, Any] | None,
    rows: Iterable[dict[str, Any]],
    kinds: dict[str, str] | None = None,
    *,
    k: float = GAIN_SHRINK_GAMES,
    min_games: int = GAIN_MIN_GAMES,
) -> list[dict[str, Any]]:
    """Items on one unit ranked by shrunk gain over the unit's baseline, grouped.

    ``baseline``: {"games", "avg_place"} of the unit over all its games; ``rows``:
    [{"item", "games", "avg_place"}] of boards where the unit held at least one copy;
    ``kinds``: item id -> setdata kind (missing = "other"). Returns
    [{"item", "group", "games", "avg_place", "gain", "score", "ranked"}] sorted by group
    (ITEM_GROUP_ORDER), then ranked before unranked (games < min_games), then score
    (lower = better); ``prior`` is the unit's mean item gain every score is shrunk toward
    (``unit_prior_gain``). Without a baseline nothing can be ranked: gain and score are None."""
    base = baseline.get("avg_place") if isinstance(baseline, dict) else None
    kinds = kinds or {}
    rows = list(rows)
    prior = unit_prior_gain(baseline, rows, kinds, k=k)
    out = []
    for r in rows:
        item, games, avg = r.get("item"), int(r.get("games") or 0), r.get("avg_place")
        if not item or not isinstance(avg, (int, float)):
            continue
        gain = float(avg) - float(base) if isinstance(base, (int, float)) else None
        out.append(
            {
                "item": item,
                "group": item_group(item, kinds.get(item)),
                "games": games,
                "avg_place": round(float(avg), 3),
                "gain": round(gain, 3) if gain is not None else None,
                "score": round(shrink_gain(gain, games, k, prior), 3) if gain is not None else None,
                "prior": round(prior, 3) if gain is not None else None,
                "ranked": gain is not None and games >= min_games,
            }
        )
    order = {g: i for i, g in enumerate(ITEM_GROUP_ORDER)}
    out.sort(key=lambda r: (order.get(r["group"], len(order)), not r["ranked"], r["score"] if r["score"] is not None else 9.0, r["item"]))
    return out


class StatsDB:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else DB_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------- ingest

    def has_match(self, match_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM matches WHERE match_id = ?", (str(match_id),)).fetchone() is not None

    def stored_match(self, match_id: str) -> dict[str, Any] | None:
        """{length_s, ended_at, placed} of a stored match (``placed``: its boards with a placement
        1-8), None when it is not stored."""
        row = self.conn.execute("SELECT length_s, ended_at FROM matches WHERE match_id = ?", (str(match_id),)).fetchone()
        if row is None:
            return None
        placed = self.conn.execute(
            f"SELECT COUNT(*) FROM players p WHERE p.match_id = ? AND {PLACED}", (str(match_id),)
        ).fetchone()[0]
        return {"length_s": row[0], "ended_at": row[1], "placed": placed}

    def add_match(
        self,
        match_id: str,
        source: str,
        players: Iterable[dict[str, Any]],
        *,
        set_key: str | None = None,
        queue: str | None = None,
        ranked: bool | None = None,
        ended_at: float | None = None,
        length_s: float | None = None,
        unit_alias: dict[str, str] | None = None,
        replace: bool = False,
    ) -> bool:
        """Insert one finished match. ``players``: {puuid, placement, is_me, units: [{id, star, items}]}.

        Returns False (and changes nothing) when the match is already stored, unless ``replace``: then
        its rows (match, boards, units, unit items) are replaced by these in one transaction. Augment
        picks stay: they come from the panel and the screen, not from the end-of-game record.
        """
        match_id = str(match_id)
        stored = self.has_match(match_id)
        if stored and not replace:
            return False
        alias = unit_alias or {}
        with self.conn:
            if stored:
                for table in ("unit_items", "units", "players", "matches"):
                    self.conn.execute(f"DELETE FROM {table} WHERE match_id = ?", (match_id,))
            self.conn.execute(
                "INSERT INTO matches VALUES (?,?,?,?,?,?,?,?)",
                (match_id, source, set_key, queue, None if ranked is None else int(bool(ranked)), ended_at, length_s, time.time()),
            )
            for p in players:
                ph = player_hash(str(p.get("puuid", "")))
                self.conn.execute(
                    "INSERT OR REPLACE INTO players VALUES (?,?,?,?)",
                    (match_id, ph, p.get("placement"), int(bool(p.get("is_me")))),
                )
                for slot, u in enumerate(p.get("units") or []):
                    uid = alias.get(str(u.get("id")), str(u.get("id")))
                    items = [str(i) for i in (u.get("items") or []) if i]
                    self.conn.execute(
                        "INSERT OR REPLACE INTO units VALUES (?,?,?,?,?,?)",
                        (match_id, ph, slot, uid, u.get("star"), json.dumps(items)),
                    )
                    for item in items:
                        self.conn.execute("INSERT INTO unit_items VALUES (?,?,?,?,?)", (match_id, ph, slot, uid, item))
        return True

    def add_augment_pick(self, match_id: str, puuid: str, augment_id: str, stage: str | None = None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO augment_picks VALUES (?,?,?,?)",
                (str(match_id), player_hash(puuid), stage, augment_id),
            )

    def put_ext(self, rows: Iterable[dict[str, Any]], replace: tuple[str, ...] | None = None) -> int:
        """Upsert precomputed rows. ``replace`` = (source, set_key, kind[, key1]) deletes that slice first,
        so rows that dropped out of the source's current window do not linger."""
        rows = list(rows)
        n = 0
        now = time.time()
        with self.conn:
            if replace:
                cols = ("source", "set_key", "kind", "key1")[: len(replace)]
                self.conn.execute("DELETE FROM ext_stats WHERE " + " AND ".join(f"{c} = ?" for c in cols), list(replace))
            for r in rows:
                self.conn.execute(
                    "INSERT OR REPLACE INTO ext_stats VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (r["source"], r.get("set_key"), r["kind"], r["key1"], r.get("key2", ""), r.get("games"),
                     r.get("avg_place"), r.get("top4"), r.get("win"), now),
                )
                n += 1
        return n

    # ---------------------------------------------------------- aggregate

    def counts(self) -> dict[str, int]:
        """Stored matches and final boards with a placement (a start-of-game write stored by earlier
        versions, every placement -1, is none), unit-item rows and precomputed rows."""
        q = lambda sql: self.conn.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "matches": q(f"SELECT COUNT(DISTINCT match_id) FROM players p WHERE {PLACED}"),
            "boards": q(f"SELECT COUNT(*) FROM players p WHERE {PLACED}"),
            "my_games": q(f"SELECT COUNT(*) FROM players p WHERE is_me = 1 AND {PLACED}"),
            "unit_items": q("SELECT COUNT(*) FROM unit_items"),
            "ext_rows": q("SELECT COUNT(*) FROM ext_stats"),
        }

    def item_on_unit(self, unit_id: str, min_games: int = 1, set_key: str | None = None) -> list[tuple[str, Stat]]:
        """Per item carried by ``unit_id``: games, average placement, top-4 and win rate (own raw data)."""
        # one row per board that had this unit holding this item (item copies and duplicate units count once)
        sql = (
            "SELECT x.item_id, COUNT(*), AVG(p.placement), AVG(p.placement <= 4), AVG(p.placement = 1) FROM "
            "(SELECT DISTINCT ui.match_id, ui.player, ui.item_id FROM unit_items ui JOIN matches m ON m.match_id = ui.match_id "
            "WHERE ui.unit_id = ?" + (" AND m.set_key = ?" if set_key else "") + ") x "
            f"JOIN players p ON p.match_id = x.match_id AND p.player = x.player WHERE {PLACED} "
            "GROUP BY x.item_id HAVING COUNT(*) >= ? ORDER BY AVG(p.placement)"
        )
        args: list[Any] = [unit_id] + ([set_key] if set_key else []) + [min_games]
        return [(r[0], Stat(r[1], r[2], r[3], r[4])) for r in self.conn.execute(sql, args)]

    def unit_overall(self, unit_id: str, set_key: str | None = None) -> Stat | None:
        sql = (
            "SELECT COUNT(*), AVG(p.placement), AVG(p.placement <= 4), AVG(p.placement = 1) "
            "FROM (SELECT DISTINCT u.match_id, u.player FROM units u JOIN matches m ON m.match_id = u.match_id "
            "WHERE u.unit_id = ?" + (" AND m.set_key = ?" if set_key else "") + ") x "
            f"JOIN players p ON p.match_id = x.match_id AND p.player = x.player WHERE {PLACED}"
        )
        r = self.conn.execute(sql, [unit_id] + ([set_key] if set_key else [])).fetchone()
        return Stat(r[0], r[1], r[2], r[3]) if r and r[0] else None

    def augment_stats(self, augment_id: str) -> Stat | None:
        sql = (
            "SELECT COUNT(*), AVG(p.placement), AVG(p.placement <= 4), AVG(p.placement = 1) FROM augment_picks a "
            f"JOIN players p ON p.match_id = a.match_id AND p.player = a.player WHERE a.augment_id = ? AND {PLACED}"
        )
        r = self.conn.execute(sql, (augment_id,)).fetchone()
        return Stat(r[0], r[1], r[2], r[3]) if r and r[0] else None

    def ext_ranked(
        self, kind: str, key1: str, set_key: str | None = None, min_games: int = 0, limit: int = 10, source: str | None = None
    ) -> list[dict[str, Any]]:
        """Rows of one kind for key1, best raw average placement first.

        Not for item advice: for items on a unit use ``item_gains`` (raw order puts Thief's
        Gloves and emblems, signs of rich boards, on top)."""
        sql = "SELECT source, set_key, key2, games, avg_place, top4, win FROM ext_stats WHERE kind = ? AND key1 = ? AND games >= ?"
        args: list[Any] = [kind, key1, min_games]
        if source:
            sql += " AND source = ?"
            args.append(source)
        if set_key:
            sql += " AND set_key = ?"
            args.append(set_key)
        sql += " ORDER BY avg_place LIMIT ?"
        args.append(limit)
        cols = ("source", "set_key", "key2", "games", "avg_place", "top4", "win")
        return [dict(zip(cols, r)) for r in self.conn.execute(sql, args)]

    def item_gains(
        self,
        unit_id: str,
        set_key: str | None = None,
        source: str | None = None,
        kinds: dict[str, str] | None = None,
        *,
        k: float = GAIN_SHRINK_GAMES,
        min_games: int = GAIN_MIN_GAMES,
    ) -> dict[str, Any]:
        """Precomputed items on ``unit_id`` ranked by ``rank_item_gains`` against the unit's own
        precomputed baseline (``kind = 'unit'``, same source and set). Several sources are not
        mixed: without ``source`` the one with the most unit games is used.
        Returns {"unit", "source", "baseline": {"games", "avg_place"} | None, "items": [...]}."""
        sql = "SELECT source, games, avg_place FROM ext_stats WHERE kind = 'unit' AND key1 = ?"
        args: list[Any] = [unit_id]
        if source:
            sql += " AND source = ?"
            args.append(source)
        if set_key:
            sql += " AND set_key = ?"
            args.append(set_key)
        bases = sorted(self.conn.execute(sql, args).fetchall(), key=lambda r: -(r[1] or 0))
        src = bases[0][0] if bases else source
        baseline = {"games": bases[0][1], "avg_place": bases[0][2]} if bases else None
        sql = "SELECT key2, games, avg_place FROM ext_stats WHERE kind = 'unit_item' AND key1 = ?"
        args = [unit_id]
        if src:
            sql += " AND source = ?"
            args.append(src)
        if set_key:
            sql += " AND set_key = ?"
            args.append(set_key)
        rows = [{"item": r[0], "games": r[1], "avg_place": r[2]} for r in self.conn.execute(sql, args)]
        return {"unit": unit_id, "source": src, "baseline": baseline,
                "items": rank_item_gains(baseline, rows, kinds, k=k, min_games=min_games)}

    def ext(self, kind: str, key1: str, key2: str = "", set_key: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT source, set_key, games, avg_place, top4, win, fetched_at FROM ext_stats WHERE kind = ? AND key1 = ? AND key2 = ?"
        args: list[Any] = [kind, key1, key2]
        if set_key:
            sql += " AND set_key = ?"
            args.append(set_key)
        cols = ("source", "set_key", "games", "avg_place", "top4", "win", "fetched_at")
        return [dict(zip(cols, r)) for r in self.conn.execute(sql, args)]


# ----------------------------------------------------------- EoG ingest


def eog_players(eog: dict[str, Any], local_puuid: str | None) -> list[dict[str, Any]]:
    out = []
    for p in eog.get("statsBlock", {}).get("players") or []:
        if not isinstance(p, dict):
            continue
        out.append(
            {
                "puuid": p.get("PUUID", ""),
                "placement": p.get("ffaStanding"),
                "is_me": bool(local_puuid) and p.get("PUUID") == local_puuid,
                "units": [
                    {"id": u.get("championName"), "star": u.get("starLevel"), "items": u.get("itemNames") or []}
                    for u in p.get("boardPieces") or []
                    if isinstance(u, dict) and u.get("championName")
                ],
            }
        )
    return out


def eog_supersedes(eog: dict[str, Any], stored: dict[str, Any]) -> bool:
    """Whether an end-of-game record is a later record of a stored match (``StatsDB.stored_match``):
    the stored one holds no placement (the start-of-game write, stored as the match by earlier
    versions), or this one is further into the game (gameLengthSeconds grows with every write; after
    the local player is out, later writes settle the others' standings)."""
    if not stored.get("placed"):
        return True
    length = (eog.get("statsBlock") or {}).get("gameLengthSeconds")
    old = stored.get("length_s")
    return isinstance(length, (int, float)) and not isinstance(length, bool) and (old is None or length > old)


def ingest_eog_files(
    db: StatsDB,
    files: Iterable[Path],
    unit_alias: dict[str, str],
    local_puuid: str | None = None,
    *,
    stored_only: bool = False,
    changes: list[dict[str, Any]] | None = None,
) -> int:
    """Load saved end-of-game files (logs/games/<id>.json): a final write (``games.is_final``) of a match
    the store lacks is added; one that is a later record of a stored match (``eog_supersedes``) replaces
    its rows. ``stored_only``: only replace, never add. ``changes`` (a list) gets
    {match_id, action: "added" | "replaced", length_s, was_length_s} per match changed. Returns how many."""
    from .games import identify_local, is_final

    added = 0
    for path in files:
        try:
            eog = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(eog, dict) or not isinstance(eog.get("statsBlock"), dict) or eog.get("gameId") is None:
            continue  # not an end-of-game file (e.g. a ledger next to it)
        stored = db.stored_match(str(eog.get("gameId")))
        if (stored is None and stored_only) or (stored is not None and not eog_supersedes(eog, stored)):
            continue  # nothing to do: skip the client-log scan
        players = [p for p in eog["statsBlock"].get("players") or [] if isinstance(p, dict)]
        puuids = [str(p.get("PUUID")) for p in players]
        local = local_puuid if local_puuid in puuids else identify_local(players, eog.get("gameId"))[0]
        if local:
            local_puuid = local
        if not is_final(eog, local):
            continue
        set_core = str(eog.get("statsBlock", {}).get("setCoreName") or "")
        length = eog.get("statsBlock", {}).get("gameLengthSeconds")
        if db.add_match(
            str(eog.get("gameId")),
            "eog",
            eog_players(eog, local),
            set_key=set_core.replace("TFTSet", "") or None,
            queue=eog.get("queueType"),
            ranked=bool(eog.get("isRanked")),
            ended_at=Path(path).stat().st_mtime,
            length_s=length,
            unit_alias=unit_alias,
            replace=stored is not None,
        ):
            added += 1
            if changes is not None:
                changes.append({"match_id": str(eog.get("gameId")), "action": "replaced" if stored else "added",
                                "length_s": length, "was_length_s": stored["length_s"] if stored else None})
    return added


# Asset names the client log uses that the shop-unit aliases do not cover. Seraphine changes form
# as she levels (MetaTFT files the later forms under a separate non-shop unit, TFT19_Seraphine): in
# a recorded game of 2026-11-21 the log's RisingStar / Superstar star-ups end on a 3-star DA_Seraphine19_Indie.
EXTRA_UNIT_ALIASES = {
    "DA_SeraphineRisingStar19": "DA_Seraphine19_Indie",
    "DA_SeraphineSuperstar19": "DA_Seraphine19_Indie",
}


def unit_alias_map(setdata) -> dict[str, str]:
    """Client asset name -> canonical champion id.

    Precedence: shop units' asset names, then EXTRA_UNIT_ALIASES, then the asset names of units
    that never appear in the shop (MetaTFT files Seraphine's later forms under one of those, but
    on the board they are the shop unit). A name that is itself a champion id is never remapped.
    """
    out: dict[str, str] = {}
    ids = {c.id for c in setdata.champions}

    def add(alias: str, target: str) -> None:
        if alias not in ids:
            out.setdefault(alias, target)

    for c in setdata.champions:
        if c.shop_unit:
            for a in c.aliases:
                add(a, c.id)
    for a, target in EXTRA_UNIT_ALIASES.items():
        if target in ids:
            add(a, target)
    for c in setdata.champions:
        if not c.shop_unit:
            for a in c.aliases:
                add(a, c.id)
    return out

"""Per-game results from the client's own end-of-game file and log.

The client writes ``%LOCALAPPDATA%/TFT/Saved/Logs/TFTEoGStats.json`` with all eight
players' standings, health and boards (augments are empty since Riot removed
them from end-of-game data). It also writes it mid-game (seen at 110 s and
219 s into a match, everyone still at 100 HP), and the last write of a game
can leave several players alive: a recorded game ended with the server
terminating it while three players, the local one included, still had health.

It also writes it once before 1-1 really starts (212 s and 107 s into two games
on 2026-11-26) with every player's health and ffaStanding at -1 and every
board empty (``is_blank``). That write is no result: read by health alone it
had everyone out, and earlier versions recorded it as a finished game with
placement -1 (index line, timeline ``game_end``, stats.db). Index lines with a
placement outside 1-8 are skipped by readers (``start_record``).

That write is also never the game's current state (``GameRecorder.last_snapshot``):
read as current it had the local player out.

So a game is recorded when either

* a write is final by itself (the local player is out with a standing, or at
  most one player has health; never the start-of-game write), or
* the client log shows the player left the match
  (``Entering LobbyState[ETFTLobbyState::EndOfGameSummary]``); the last write
  for that game is then the result. If the local player was still alive in it,
  the placement is only known to lie between 1 and the number of players
  alive, and is stored as None with that range and the reason. A start-of-game
  write gives no placement, and never replaces a game's record.

Each result is copied to ``logs/games/<gameId>.json`` and a one-line summary is
appended to ``logs/games/index.jsonl``; readers take the last final line per
game. A game is often recorded twice: at its final write (the player is out, or
one player is left) and again when the player leaves with more writes since;
the second line carries ``supersedes`` (the end reason, time, placement and
length of the line it replaces), and the live timeline logs it as
``game_update``, not as another ``game_end``.

Every write is also kept: ``logs/games/<gameId>.snapshots.jsonl`` gets the
eight boards (set-data unit ids, stars, items), health and who is alive, and
``logs/games/eog-writes.jsonl`` one line per write with the game time and the
stage the HUD showed then. Those lines tell whether the client rewrites the
file every round (seen before this: 110 s, 219 s and the end). Games the log shows but whose end-of-game file is gone (the next game
overwrote it) get a summary line with what the log knows (id, queue, times).

The local player comes from the log, not from counting: the client's
``playerCredentials`` for a game carry the local PUUID, and its wallet query
names the logged-in account. Counting PUUID mentions (the earlier method) is
the last resort: in that game the runner-up was a party member mentioned
149 times against 236, which the 3x rule rightly refused. A PUUID found once
is cached in ``data/local_identity.json`` (not in git); ``player.puuid`` or
``player.riot_id`` in config.yaml overrides everything.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

from .clientlog import CLIENT_LOG, TFT_LOG_DIR, ClientLog, GameLog, log_files, read_games
from .config import DATA_DIR, LOGS_DIR
from .stats import player_hash

EOG_PATH = TFT_LOG_DIR / "TFTEoGStats.json"
GAMES_DIR = LOGS_DIR / "games"
WRITES_LOG = "eog-writes.jsonl"
IDENTITY_PATH = DATA_DIR / "local_identity.json"
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_CRED = re.compile(r'"playerCredentials":\{"gameId":(\d+),.*?"puuid":"([0-9a-f-]{36})"')
_WALLET = re.compile(r"walletsbalances\?puuid=([0-9a-f-]{36})")
# One entry per log file: {size, mtime_ns, head, offset, accounts, credentials}. A file that grew is
# scanned from where the last scan stopped; a replaced file (other first bytes, or shorter) from 0.
_scan_cache: dict[str, dict[str, Any]] = {}
SCAN_CACHE_MAX = 32  # log files remembered (TFT.log plus its dated backups)
SCAN_HEAD_BYTES = 64  # "Log file open, <local time>": unique per client session (as clientlog.HEAD_BYTES)
# A game without an id takes the end-of-game write made between its start (minus this slack) and its
# end (plus EOG_AFTER_END_S); in the two recorded games the write came 7 and 31 s before the log's end marker.
EOG_BEFORE_START_S = 60.0
EOG_AFTER_END_S = 120.0
GAME_MAX_S = 2 * 3600.0  # upper bound for a game whose end the log never showed
MAX_PLACEMENT = 8  # an 8-player lobby; ffaStanding is -1 in the start-of-game write


def read_eog(path: Path) -> dict[str, Any] | None:
    """Parse the end-of-game file; None while it is missing or half-written."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("statsBlock"), dict):
        return None
    if not isinstance(data["statsBlock"].get("players"), list) or data.get("gameId") is None:
        return None
    return data


def eog_player_list(eog: dict[str, Any]) -> list[dict[str, Any]]:
    players = (eog.get("statsBlock") or {}).get("players")
    return [p for p in players if isinstance(p, dict)] if isinstance(players, list) else []


def local_puuid_from_log(log_path: Path, puuids: list[str], tail_bytes: int = 6_000_000) -> str | None:
    """Fallback: the candidate PUUID mentioned clearly most often (3x the runner-up) in the tail of the client log."""
    try:
        size = log_path.stat().st_size
        with log_path.open("rb") as fh:
            fh.seek(max(0, size - tail_bytes))
            text = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    counts = Counter(m for m in _UUID.findall(text) if m in set(puuids))
    if not counts:
        return None
    ranked = counts.most_common(2)
    best, n = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0
    return best if n >= 5 and n >= 3 * max(1, runner_up) else None


def scan_log_identity(path: Path) -> dict[str, Any]:
    """The local account(s) a whole log file names: ``{"accounts": [...], "credentials": {game_id: puuid}}``.

    One cache entry per file (at most SCAN_CACHE_MAX files): an unchanged file is not read again, a
    file that grew is read from where the last scan stopped (the live TFT.log grows all the time, and
    a failed identification retries every minute), a replaced one from the start."""
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return {"accounts": [], "credentials": {}}
    key = str(p)
    entry = _scan_cache.get(key)
    if entry is not None and entry["size"] == st.st_size and entry["mtime_ns"] == st.st_mtime_ns:
        return {"accounts": entry["accounts"], "credentials": entry["credentials"]}
    try:
        with p.open("rb") as fh:
            head = fh.read(SCAN_HEAD_BYTES)
            if entry is None or st.st_size < entry["offset"] or head != entry["head"]:
                entry = {"head": head, "offset": 0, "accounts": [], "credentials": {}}
            fh.seek(entry["offset"])
            chunk = fh.read()
    except OSError:
        return {"accounts": list((entry or {}).get("accounts") or []), "credentials": dict((entry or {}).get("credentials") or {})}
    end = chunk.rfind(b"\n") + 1  # a half-written last line is read on the next scan
    for line in chunk[:end].decode("utf-8", errors="replace").splitlines():
        if "playerCredentials" in line:
            m = _CRED.search(line)
            if m:
                entry["credentials"][int(m.group(1))] = m.group(2)
        elif "walletsbalances?puuid=" in line:
            m = _WALLET.search(line)
            if m and m.group(1) not in entry["accounts"]:
                entry["accounts"].append(m.group(1))
    entry.update(offset=entry["offset"] + end, size=st.st_size, mtime_ns=st.st_mtime_ns)
    _scan_cache.pop(key, None)
    _scan_cache[key] = entry  # most recently used last
    while len(_scan_cache) > SCAN_CACHE_MAX:
        _scan_cache.pop(next(iter(_scan_cache)))
    return {"accounts": entry["accounts"], "credentials": entry["credentials"]}


def load_identity(path: Path | None = None) -> dict[str, Any] | None:
    try:
        data = json.loads(Path(path or IDENTITY_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("puuid"), str) else None


def save_identity(puuid: str, source: str, path: Path | None = None) -> None:
    """Remember the local PUUID (local file, ignored by git) for games whose log is gone."""
    path = Path(path or IDENTITY_PATH)
    old = load_identity(path)
    if old and old.get("puuid") == puuid:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"puuid": puuid, "source": source, "saved_at": round(time.time(), 3)}), encoding="utf-8")
    tmp.replace(path)


def riot_tag(p: dict[str, Any]) -> str:
    return f"{p.get('riotIdGameName')}#{p.get('riotIdTagLine')}"


def identify_local(
    players: list[dict[str, Any]],
    game_id: int | str | None = None,
    *,
    override_puuid: str | None = None,
    override_riot_id: str | None = None,
    log: ClientLog | None = None,
    log_path: Path = CLIENT_LOG,
    identity_path: Path | None = None,
) -> tuple[str | None, str | None]:
    """(local PUUID, how it was found) for one game's players, or (None, None).

    Order: config override; this game's credentials in the log; the logged-in
    account; the cached PUUID; the backup logs; finally the 3x mention count.
    """
    puuids = [str(p.get("PUUID")) for p in players]
    if override_puuid and override_puuid in puuids:
        return override_puuid, "config"
    if override_riot_id:
        hit = [p for p in players if riot_tag(p).lower() == override_riot_id.strip().lower()]
        if len(hit) == 1:
            return str(hit[0].get("PUUID")), "config"
    gid = int(game_id) if game_id is not None and str(game_id).isdigit() else None

    def remember(puuid: str, source: str) -> tuple[str, str]:
        save_identity(puuid, source, identity_path)
        return puuid, source

    def from_scan(scan: dict[str, Any]) -> tuple[str, str] | None:
        if gid is not None and scan["credentials"].get(gid) in puuids:
            return remember(scan["credentials"][gid], "log-credentials")
        hits = [a for a in scan["accounts"] if a in puuids]
        return remember(hits[0], "log-account") if len(hits) == 1 else None

    if log is not None:  # what the live reader already saw: no file scan
        hit = from_scan({"accounts": [log.account] if log.account else [], "credentials": log.credentials})
        if hit:
            return hit
    hit = from_scan(scan_log_identity(log_path))
    if hit:
        return hit
    cached = load_identity(identity_path)
    if cached and cached["puuid"] in puuids:
        return cached["puuid"], "cache"
    for path in log_files(Path(log_path).parent):
        if Path(path) != Path(log_path):
            hit = from_scan(scan_log_identity(path))
            if hit:
                return hit
    counted = local_puuid_from_log(Path(log_path), puuids)
    return (counted, "log-count") if counted else (None, None)


def valid_placement(value: Any) -> int | None:
    """``value`` when it is a placement (an int 1-8), else None: the start-of-game write's
    ffaStanding -1 (``is_blank``), recorded as a result by earlier versions, is none."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1 <= value <= MAX_PLACEMENT else None


def start_record(row: Any) -> bool:
    """An index line made from the start-of-game write by earlier versions: its placement is set
    but is no placement (-1). Readers skip it; it is no result."""
    if not isinstance(row, dict):
        return False
    place = row.get("placement")
    return place is not None and valid_placement(place) is None


def alive_count(eog: dict[str, Any]) -> int:
    return sum(1 for p in eog_player_list(eog) if (p.get("health") or 0) > 0)


def is_blank(eog: dict[str, Any]) -> bool:
    """The client's start-of-game write: no player has health, a standing or a unit yet.

    Read by health alone it has everyone out; it says nothing about the game's result."""
    return not any(
        (p.get("health") or 0) > 0 or valid_placement(p.get("ffaStanding")) is not None or board_units(p.get("boardPieces"))
        for p in eog_player_list(eog)
    )


def is_final(eog: dict[str, Any], local_puuid: str | None) -> bool:
    """Whether this write settles the game: the local player is out (health <= 0) with a standing,
    or at most one player has health. Never the start-of-game write (``is_blank``)."""
    if is_blank(eog):
        return False
    players = eog_player_list(eog)
    me = next((p for p in players if local_puuid and p.get("PUUID") == local_puuid), None)
    if me is not None and (me.get("health") or 0) <= 0 and valid_placement(me.get("ffaStanding")) is not None:
        return True
    return alive_count(eog) <= 1


def placement_of(eog: dict[str, Any], local_puuid: str | None) -> dict[str, Any]:
    """The local player's placement as far as this write settles it.

    Out (health <= 0): the standing is final. Alive and alone: first. Alive
    with others: anything from 1 to the number alive, so None with that range
    (the file orders the living by health, which is not a result). The
    start-of-game write settles nothing: None with a note."""
    players = eog_player_list(eog)
    alive = alive_count(eog)
    me = next((p for p in players if local_puuid and p.get("PUUID") == local_puuid), None)
    out: dict[str, Any] = {"alive": alive, "me_alive": None, "placement": None, "placement_range": None, "placement_note": None}
    if is_blank(eog):
        out["placement_note"] = "这次结算写入是开局时的空记录（所有人血量和名次都是 -1，棋盘为空），不是结果"
        return out
    if me is None:
        out["placement_note"] = "没认出哪位是你（日志里没有本机账号，config.yaml 也没写 player）"
        return out
    out["me_alive"] = (me.get("health") or 0) > 0
    if not out["me_alive"]:
        out["placement"] = valid_placement(me.get("ffaStanding"))
        if out["placement"] is None:
            out["placement_note"] = "你已出局，但这次结算写入里没有你的名次"
    elif alive <= 1:
        out["placement"] = 1
    else:
        out["placement_range"] = [1, alive]
        out["provisional_standing"] = me.get("ffaStanding")
        out["placement_note"] = f"最后一次结算写入时你还活着，场上还有 {alive} 人，名次只能确定在第 1–{alive} 名"
    return out


def summarize(eog: dict[str, Any], local_puuid: str | None) -> dict[str, Any]:
    block = eog["statsBlock"]
    players = eog_player_list(eog)
    me = next((p for p in players if local_puuid and p.get("PUUID") == local_puuid), None)
    return {
        "game_id": eog.get("gameId"),
        "queue": eog.get("queueType"),
        "ranked": bool(eog.get("isRanked")),
        "set": block.get("setCoreName"),
        "length_s": block.get("gameLengthSeconds"),
        "players": len(players),
        **placement_of(eog, local_puuid),
        "riot_id": riot_tag(me) if me else None,
        "final_board": [
            {"id": u.get("championName"), "star": u.get("starLevel"), "items": u.get("itemNames") or []}
            for u in (me.get("boardPieces") or [] if me else [])
            if isinstance(u, dict)
        ],
    }


def board_units(pieces: Any, alias: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """End-of-game board pieces -> [{id, star, items[, raw]}] with set-data unit ids (``raw`` when renamed)."""
    alias = alias or {}
    units = []
    for u in pieces or []:
        if not isinstance(u, dict) or not u.get("championName"):
            continue
        raw = str(u["championName"])
        unit: dict[str, Any] = {
            "id": alias.get(raw, raw),
            "star": u.get("starLevel"),
            "items": [str(i) for i in u.get("itemNames") or [] if i],
        }
        if unit["id"] != raw:
            unit["raw"] = raw
        units.append(unit)
    return units


def make_snapshot(
    eog: dict[str, Any],
    mtime: float,
    local_puuid: str | None,
    write: int,
    alias: dict[str, str] | None = None,
    stage: str | None = None,
    log_phase: str | None = None,
    late: bool = False,
) -> dict[str, Any]:
    """One end-of-game write as a compact record of all eight players.

    Players carry a salted hash of their PUUID (``key``: stable across writes
    and games on this machine) and their game name, never the PUUID itself.
    ``late``: the write was made before this process looked (its ``stage`` / ``log_phase`` are
    then None: what the HUD shows now is not when it was written)."""
    players = []
    for slot, p in enumerate(eog_player_list(eog)):
        hp = p.get("health")
        players.append(
            {
                "slot": slot,
                "key": player_hash(str(p.get("PUUID") or "")),
                "name": p.get("riotIdGameName") or "",
                "me": bool(local_puuid) and p.get("PUUID") == local_puuid,
                "health": hp,
                "alive": (hp or 0) > 0,
                "standing": p.get("ffaStanding"),
                "units": board_units(p.get("boardPieces"), alias),
            }
        )
    return {
        "game_id": eog.get("gameId"),
        "write": write,
        "mtime": round(mtime, 3),
        "length_s": (eog.get("statsBlock") or {}).get("gameLengthSeconds"),
        "stage": stage,
        "log_phase": log_phase,
        "late": bool(late),
        "alive": sum(1 for p in players if p["alive"]),
        "me_slot": next((p["slot"] for p in players if p["me"]), None),
        "players": players,
    }


def remap_ledger(ledger: dict[str, Any] | None, alias: dict[str, str] | None) -> dict[str, Any] | None:
    """A saved ledger (``GameLog.ledger``) with its unit ids mapped through ``alias``
    (``stats.unit_alias_map``): ledgers written before an alias existed, or without one, carry the
    client's asset names (DA_Ahri19, Seraphine's forms). Units mapping to one id are merged the way
    ``GameLog.ledger`` counts them; the original names stay in the events' ``raw``."""
    if not isinstance(ledger, dict) or not alias:
        return ledger
    units: dict[str, dict[str, int]] = {}
    for uid, c in (ledger.get("units") or {}).items():
        to = alias.get(uid, uid)
        m = units.setdefault(to, {"bought": 0, "star2": 0, "star3": 0, "copies": 0})
        for k in ("bought", "star2", "star3"):
            m[k] += int((c or {}).get(k) or 0)
    for m in units.values():
        m["copies"] = max(m["bought"], 3 * m["star2"], 9 * m["star3"])
    out = dict(ledger, units=dict(sorted(units.items())))
    if isinstance(ledger.get("events"), list):
        rows = []
        for e in ledger["events"]:
            row = dict(e)
            if isinstance(e, dict) and e.get("unit") in alias:
                row["unit"], row["raw"] = alias[e["unit"]], e.get("raw") or e["unit"]
            rows.append(row)
        out["events"] = rows
    enc = ledger.get("encounter")
    if isinstance(enc, dict) and enc.get("unit") in alias:
        out["encounter"] = dict(enc, unit=alias[enc["unit"]], raw=enc.get("raw") or enc["unit"])
    return out


def ledger_needs_remap(ledger: dict[str, Any] | None, alias: dict[str, str] | None) -> bool:
    return bool(alias) and isinstance(ledger, dict) and any(u in alias for u in ledger.get("units") or {})


def read_lines(path: Path) -> list[str]:
    """The lines of a file the tool appends a JSON line to (logs/timeline/live-*.jsonl, logs/games/index.jsonl,
    ``<id>.snapshots.jsonl``); OSError when it cannot be read. A write that did not finish (the process was ended,
    the power went) can cut the last line inside a character: bytes that are no UTF-8 are read as U+FFFD, and that
    line, no JSON then, is skipped by the reader like any other broken one (the whole file read as UTF-8 raised
    UnicodeDecodeError, and the demo, the review page and the recorder's reader stopped there)."""
    return Path(path).read_bytes().decode("utf-8", errors="replace").splitlines()


def latest_records(lines: Iterable[str]) -> list[dict[str, Any]]:
    """The record per game of index.jsonl lines: the last final line, else the last line. Lines made
    from the start-of-game write by earlier versions (``start_record``) are no record and skipped."""
    latest: dict[str, dict[str, Any]] = {}
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or start_record(row):
            continue
        key = str(row.get("game_id"))
        if row.get("final") or key not in latest:  # a final record supersedes earlier lines for the game
            latest.pop(key, None)
            latest[key] = row
    return list(latest.values())


def recorded_games(directory: Path = GAMES_DIR) -> list[dict[str, Any]]:
    """Read only the coach's saved history, without constructing a client recorder."""
    try:
        return latest_records(read_lines(Path(directory) / "index.jsonl"))
    except OSError:
        return []


def _local_text(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else ""


def merge_game_logs(games: Iterable[GameLog]) -> list[GameLog]:
    """One entry per game id across several log files (a reconnect after a client restart splits a game)."""
    merged: dict[int, GameLog] = {}
    for g in games:
        if g.game_id is None:
            continue
        m = merged.get(g.game_id)
        if m is None:
            merged[g.game_id] = replace(g, events=list(g.events), seen=set(g.seen))
            continue
        m.events.extend(g.events)  # a new client session has new actor ids: nothing to deduplicate
        m.seen |= g.seen
        m.phase = g.phase or m.phase
        m.version += g.version
        m.started_at = m.started_at or g.started_at  # files come oldest first
        m.ended_at = g.ended_at or m.ended_at
        m.end_state = g.end_state or m.end_state
        m.local_puuid = m.local_puuid or g.local_puuid
        m.queue = m.queue or g.queue
        m.created_at = m.created_at or g.created_at
        m.source = f"{m.source},{g.source}"
    return list(merged.values())


class GameRecorder:
    """Record each game once: from a final end-of-game write, or when the log says the match is over."""

    def __init__(
        self,
        eog_path: Path = EOG_PATH,
        log_path: Path = CLIENT_LOG,
        out_dir: Path | None = None,
        local_puuid: str | None = None,
        *,
        override_puuid: str | None = None,
        override_riot_id: str | None = None,
        identity_path: Path | None = None,
        unit_alias: dict[str, str] | None = None,
    ) -> None:
        self.eog_path = Path(eog_path)
        self.log_path = Path(log_path)
        self.out_dir = Path(out_dir) if out_dir is not None else GAMES_DIR
        self.local_puuid = local_puuid  # the last one identified (callers pass it on to the stats store)
        self.local_source: str | None = "given" if local_puuid else None
        self.override_puuid = override_puuid
        self.override_riot_id = override_riot_id
        self.identity_path = identity_path
        self.unit_alias = unit_alias or {}  # client asset name -> set-data unit id (stats.unit_alias_map)
        self.started_at = time.time()
        self.last_snapshot: dict[str, Any] | None = None  # newest write of the game being played; None once the player left
        self._writes: dict[str, list[dict[str, Any]]] = {}  # game id -> writes kept (loaded from disk once)
        self._last_mtime: float | None = None
        self._latest: tuple[dict[str, Any], float] | None = None  # last parsed write and its mtime
        self._ident: dict[str, tuple[str | None, str | None, float]] = {}  # game id -> (puuid, source, when)
        self.resume: dict[Any, GameLog] = {}  # game id -> its part in older logs (set by backfill)
        self._known: dict[str, dict[str, Any]] = {str(g.get("game_id")): g for g in self.games() if g.get("final")}

    @property
    def index_path(self) -> Path:
        return self.out_dir / "index.jsonl"

    @property
    def writes_path(self) -> Path:
        return self.out_dir / WRITES_LOG

    def snapshots_path(self, game_id: Any) -> Path:
        return self.out_dir / f"{game_id}.snapshots.jsonl"

    def result(self, game_id: Any) -> dict[str, Any] | None:
        """The index line recorded for a game (None while it has none)."""
        return self._known.get(str(game_id))

    def ledger_path(self, game_id: Any) -> Path:
        return self.out_dir / f"{game_id}.ledger.json"

    def save_ledger(self, game: GameLog) -> dict[str, Any] | None:
        """Write the game's purchase / star-up ledger (clientlog.GameLog.ledger) next to its result.

        A saved ledger with more events stays and is returned instead: ``game`` is then a fragment
        (a coach restarted in the client session after a restart reads only TFT.log's part)."""
        if game.game_id is None or not game.events:
            return None
        led = game.ledger(self.unit_alias)
        saved = self._saved_ledger(game.game_id)
        if saved is not None and len(saved.get("events") or []) > len(led["events"]):
            return saved
        self._write_ledger(game.game_id, led)
        return led

    def _saved_ledger(self, game_id: Any) -> dict[str, Any] | None:
        """The ledger on disk when it is a current one (None when missing, unreadable or outdated)."""
        try:
            led = json.loads(self.ledger_path(game_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return led if isinstance(led, dict) and "items_seen" in led and isinstance(led.get("totals"), dict) else None

    def _write_ledger(self, game_id: Any, led: dict[str, Any]) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        path = self.ledger_path(game_id)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(led, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def _ledger_outdated(self, game_id: Any) -> bool:
        try:
            led = json.loads(self.ledger_path(game_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True
        return not isinstance(led, dict) or "items_seen" not in led

    def normalize_ledgers(self) -> list[str]:
        """Rewrite saved ledgers whose unit ids are client asset names the alias map now renames
        (written by a recorder without the map, or before an alias was added). Returns the game ids."""
        if not self.unit_alias:
            return []
        fixed = []
        for path in sorted(self.out_dir.glob("*.ledger.json")):
            try:
                led = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not ledger_needs_remap(led, self.unit_alias):
                continue
            gid = path.name[: -len(".ledger.json")]
            self._write_ledger(gid, remap_ledger(led, self.unit_alias))
            fixed.append(gid)
        return fixed

    def games(self) -> list[dict[str, Any]]:
        return recorded_games(self.out_dir)

    # ------------------------------------------------------------ identity

    def identify(self, eog: dict[str, Any], log: ClientLog | None = None, game: GameLog | None = None) -> str | None:
        """The local PUUID for this write's game; resolved once per game (a miss is retried after a minute)."""
        players = eog_player_list(eog)
        puuids = [str(p.get("PUUID")) for p in players]
        gid = str(eog.get("gameId"))
        hit = self._ident.get(gid)
        if game is not None and game.local_puuid in puuids and not (self.override_puuid or self.override_riot_id):
            puuid, source = game.local_puuid, "log-credentials"
            save_identity(puuid, source, self.identity_path)
        elif hit is not None and (hit[0] is not None or time.time() - hit[2] < 60):
            puuid, source = hit[0], hit[1]
        elif self.local_puuid in puuids and self.local_source == "given":
            puuid, source = self.local_puuid, "given"
        else:
            puuid, source = identify_local(
                players,
                eog.get("gameId"),
                override_puuid=self.override_puuid,
                override_riot_id=self.override_riot_id,
                log=log,
                log_path=self.log_path,
                identity_path=self.identity_path,
            )
        self._ident[gid] = (puuid, source, time.time())
        if puuid:
            self.local_puuid, self.local_source = puuid, source
        return puuid

    # ---------------------------------------------------------------- poll

    def _read_write(self) -> tuple[dict[str, Any], float] | None:
        """The end-of-game file if it changed since the last look (one stat otherwise)."""
        try:
            mtime = self.eog_path.stat().st_mtime
        except OSError:
            return None
        if mtime == self._last_mtime:
            return None
        eog = read_eog(self.eog_path)
        if eog is None:
            return None  # half-written; try again next poll
        self._last_mtime = mtime
        self._latest = (eog, mtime)
        return eog, mtime

    def writes(self, game_id: Any) -> list[dict[str, Any]]:
        """The writes kept for a game, oldest first: {write, length_s, stage, mtime, late} (read from disk once).
        ``late`` writes were made before the monitor looked: their stage is None, not the HUD's later one."""
        gid = str(game_id)
        if gid not in self._writes:
            rows = []
            try:
                for line in read_lines(self.snapshots_path(gid)):
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    rows.append({k: r.get(k) for k in ("write", "length_s", "stage", "mtime")} | {"late": bool(r.get("late"))})
            except OSError:
                pass
            self._writes[gid] = rows
        return self._writes[gid]

    def _snapshot(
        self, eog: dict[str, Any], mtime: float, local: str | None, stage: str | None, log_phase: str | None
    ) -> dict[str, Any] | None:
        """Keep this write (snapshot file + writes log) unless it is already on disk or an old game's."""
        gid = str(eog.get("gameId"))
        seen = self.writes(gid)
        known = self._known.get(gid)
        if known is not None and not seen and mtime <= (known.get("ended_at") or 0) + 0.001:
            return None  # the last write of a game recorded before snapshots were kept
        if seen and mtime <= (seen[-1].get("mtime") or 0) + 0.001:  # the monitor restarted: this write is on disk
            if known is None:
                last = seen[-1]
                self.last_snapshot = None if is_blank(eog) else make_snapshot(
                    eog, mtime, local, last["write"], self.unit_alias, last.get("stage"),
                    None if last.get("late") else log_phase, bool(last.get("late")))
            return None
        late = mtime < self.started_at  # written before this process looked: the HUD now is not then
        if late:
            stage, log_phase = None, None
        snap = make_snapshot(eog, mtime, local, len(seen) + 1, self.unit_alias, stage, log_phase, late)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        with self.snapshots_path(gid).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(snap, ensure_ascii=False) + "\n")
        seen.append({k: snap[k] for k in ("write", "length_s", "stage", "mtime", "late")})
        row = {
            "game_id": snap["game_id"],
            "write": snap["write"],
            "length_s": snap["length_s"],
            "mtime": snap["mtime"],
            "mtime_text": _local_text(mtime),
            "alive": snap["alive"],
            "stage": stage,
            "log_phase": log_phase,
            "seen": "late" if late else "live",  # late: written before this process looked (stage unknown)
        }
        with self.writes_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        # The start-of-game write (every health -1, no boards) is kept on disk but is no state of the game:
        # read as current it had the local player out (health -1), and the strip closed 10 s later and
        # reopened at the next write (the owner's two test games of 2026-11-26).
        self.last_snapshot = None if is_blank(eog) else snap
        return snap

    def poll(self, log: ClientLog | None = None, stage: str | None = None) -> dict[str, Any] | None:
        """Keep a changed end-of-game write, record a final one, and every game the log reports finished.

        ``stage`` is what the HUD showed when the write was noticed (None when unknown).
        Returns the last record made."""
        result = None
        write = self._read_write()
        if write is not None:
            eog, mtime = write
            local = self.identify(eog, log)
            self._snapshot(eog, mtime, local, stage, getattr(log, "phase", None))
            if is_final(eog, local):
                game = log.current if log is not None else None
                led = game.ledger(self.unit_alias, events=False) if game is not None and str(game.game_id) == str(eog.get("gameId")) else None
                result = self._record(eog, mtime, local, "eog_final", game, led) or result
        if log is not None:
            for game in log.pop_finished():
                result = self.finalize(game, log) or result
        return result

    def _eog_for(self, game: GameLog) -> tuple[dict[str, Any], float] | None:
        """The last end-of-game write that belongs to ``game`` (the in-memory one or the file on disk)."""
        candidates = [self._latest] if self._latest else []
        eog = read_eog(self.eog_path)
        if eog is not None:
            try:
                candidates.append((eog, self.eog_path.stat().st_mtime))
            except OSError:
                pass
        candidates.sort(key=lambda c: c[1], reverse=True)
        if game.ended_at is not None:
            latest = game.ended_at + EOG_AFTER_END_S
        elif game.started_at is not None:
            latest = game.started_at + GAME_MAX_S
        else:
            latest = None
        for eog, mtime in candidates:
            if game.game_id is not None:
                if str(eog.get("gameId")) == str(game.game_id):
                    return eog, mtime
                continue
            # no id: only a write made while this game ran (a later game's write is not its result)
            if game.started_at is not None and mtime < game.started_at - EOG_BEFORE_START_S:
                continue
            if latest is not None and mtime > latest:
                continue
            return eog, mtime
        return None

    def finalize(self, game: GameLog, log: ClientLog | None = None, reason: str = "end_of_game") -> dict[str, Any] | None:
        """The player left ``game`` (or it is being backfilled): record its last write, or what the log knows."""
        snap = self.last_snapshot
        if snap is not None and (game.game_id is None or str(snap.get("game_id")) == str(game.game_id)):
            self.last_snapshot = None  # nothing of this game is current any more
        found = self._eog_for(game)
        if found is not None and game.game_id is None:
            game.game_id = found[0].get("gameId")
        led = self.save_ledger(game)
        if found is None:
            return self._record_log_only(game, reason, led)
        eog, mtime = found
        local = self.identify(eog, log, game)
        return self._record(eog, mtime, local, reason, game, led)

    def backfill(self, log_paths: list[Path] | None = None) -> list[dict[str, Any]]:
        """Record games the client logs show but the index lacks (live and backup logs, oldest first)."""
        paths = log_paths if log_paths is not None else log_files(self.log_path.parent)
        self.normalize_ledgers()  # older ledgers may carry client asset names
        found: list[tuple[GameLog, ClientLog, Path]] = []
        for path in paths:
            games, log = read_games(Path(path))
            found.extend((g, log, Path(path)) for g in games)
        logs = {g.game_id: (log, path) for g, log, path in found if g.game_id is not None}
        out = []
        self.resume = {}
        for game in merge_game_logs(g for g, _, _ in found):
            log, path = logs[game.game_id]
            if not game.finished and path == self.log_path:
                # may still be running; its part in older logs (a client restart split it) is what the
                # live reader of TFT.log misses: LiveMonitor hands it to ClientLog.prepend
                prior = merge_game_logs(g for g, _, p in found if g.game_id == game.game_id and p != self.log_path)
                if prior:
                    self.resume[game.game_id] = prior[0]
                continue
            if not self.ledger_path(game.game_id).exists() or self._ledger_outdated(game.game_id):
                self.save_ledger(game)  # missing, or written before the ledger kept the encounter / item sample
            if str(game.game_id) in self._known:
                continue
            rec = self.finalize(game, log, "backfill")
            if rec:
                out.append(rec)
        eog = read_eog(self.eog_path)  # a final file no log covers (logs rotated away)
        if eog is not None and str(eog.get("gameId")) not in self._known:
            local = self.identify(eog)
            if is_final(eog, local):
                rec = self._record(eog, self.eog_path.stat().st_mtime, local, "backfill")
                if rec:
                    out.append(rec)
        return out

    # -------------------------------------------------------------- record

    def _should_record(
        self, game_id: str, length: Any, placement: Any, writes: int, reason: str, ledger_totals: Any = None
    ) -> bool:
        """New games always; a recorded one again while its placement is still open, or when the
        player leaves and the write count or the ledger grew since the record (the index keeps the full count)."""
        prev = self._known.get(game_id)
        if prev is None:
            return True
        if prev.get("placement") is not None:
            if reason != "end_of_game":
                return False
            return (writes > 0 and writes != prev.get("eog_writes")) or (ledger_totals is not None and ledger_totals != prev.get("ledger_totals"))
        return placement is not None or (length is not None and length != prev.get("length_s"))

    def _append(self, summary: dict[str, Any]) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        with self.index_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(summary, ensure_ascii=False) + "\n")
        self._known[str(summary["game_id"])] = summary

    def _record(
        self,
        eog: dict[str, Any],
        mtime: float,
        local: str | None,
        reason: str,
        game: GameLog | None = None,
        ledger: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        game_id = str(eog.get("gameId"))
        if is_blank(eog) and game_id in self._known:
            return None  # the start-of-game write never replaces a record of the game
        summary = summarize(eog, local)
        writes = self.writes(game_id)
        totals = ledger["totals"] if ledger else None
        if not self._should_record(game_id, summary["length_s"], summary["placement"], len(writes), reason, totals):
            return None
        end_state = game.end_state if game else None
        if end_state == "TERMINATED_IN_ERROR" and summary["placement"] is None and summary.get("placement_note"):
            summary["placement_note"] += "（这局被服务器异常终止）"
        prev = self._known.get(game_id)
        if prev is not None:
            # a later record of a recorded game (the final write, then the player leaving): it replaces the
            # earlier line for every reader (latest_records), and says which one it replaces
            summary["supersedes"] = {k: prev.get(k) for k in ("end_reason", "ended_at", "placement", "length_s")}
        summary.update(
            final=True,
            ended_at=round(mtime, 3),
            ended_at_text=_local_text(mtime),
            end_reason=reason,
            end_state=end_state,
            local_source=self.local_source if local else None,
            source="eog",
            eog_writes=len(writes) if writes else None,  # None: no write of this game was seen
            eog_write_stages=[w.get("stage") for w in writes],
            eog_write_lengths=[w.get("length_s") for w in writes],
            ledger_totals=totals,
        )
        raw_path = self.out_dir / f"{game_id}.json"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        tmp = raw_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(eog, ensure_ascii=False), encoding="utf-8")
        tmp.replace(raw_path)
        self._append(summary)
        return summary

    def _record_log_only(self, game: GameLog, reason: str, ledger: dict[str, Any] | None = None) -> dict[str, Any] | None:
        if game.game_id is None or str(game.game_id) in self._known:
            return None
        begun = game.created_at or game.started_at
        summary = {
            "game_id": game.game_id,
            "queue": game.queue,
            "ranked": (game.queue or "").startswith("RANKED"),
            "set": None,
            "length_s": round(game.ended_at - begun) if game.ended_at and begun else None,
            "players": None,
            "alive": None,
            "me_alive": None,
            "placement": None,
            "placement_range": None,
            "placement_note": "这局的结算文件已被下一局覆盖（或客户端没写），日志里没有名次"
            + ("" if game.ended_at else "；日志在对局中途结束，没有结束时间"),
            "riot_id": None,
            "final_board": [],
            "final": True,
            "ended_at": round(game.ended_at, 3) if game.ended_at else None,
            "ended_at_text": _local_text(game.ended_at),
            "end_reason": reason,
            "end_state": game.end_state,
            "local_source": None,
            "source": "client-log",
            "eog_writes": None,
            "eog_write_stages": [],
            "eog_write_lengths": [],
            "ledger_totals": ledger["totals"] if ledger else None,
        }
        self._append(summary)
        return summary

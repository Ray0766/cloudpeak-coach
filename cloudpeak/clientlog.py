"""Follow the client's own log (``TFT.log``) and split it into games.

The client writes ``%LOCALAPPDATA%/TFT/Saved/Logs/TFT.log`` while it runs and
renames it to ``TFT-backup-<UTC time>.log`` when it starts again. The file is
only read, never written. Timestamps look like ``[2026.11.23-13.29.17:941]``
and are UTC: the header says ``Log file open, 11/24/26 00:23:18`` (local time,
UTC+11) right before the first ``[2026.11.23-13.23.18:594]`` line, and the
server's ``gameCreateDate`` (epoch ms) lands 1-3 s before the line that
carries it.

What a game looks like in the log (checked on the 11-20 and 11-23 logs, ten games):

* ``lol-gsm-server/v1/gsm/game-update/IN_PROGRESS`` carries
  ``"playerCredentials":{"gameId":N, ... "puuid":"<the local account>"}`` when
  the game is created (and again on reconnect). This both names the game and
  identifies the local player; the rest of that line (keys, tokens) is never kept.
* ``Entering LobbyState[ETFTLobbyState::InGame]`` when the match is on screen,
  ``Entering LobbyState[ETFTLobbyState::EndOfGameSummary]`` when the player
  leaves it (dead, won, or the server went away).
* ``GameId[N] in GameState[TERMINATED]`` (or ``TERMINATED_IN_ERROR``) when the
  server ends the game.
* ``walletsbalances?puuid=<uuid>``: the client only ever asks for its own
  wallet, so this names the logged-in account even outside a game.
* A client restart mid-game starts a new TFT.log that opens with
  ``LobbyState[Reconnect]`` and ``Reconnecting to GameId[N]`` (11-23 13:21
  backup). When the new file opens in the menus instead (``SoloMode``,
  ``Frontend`` ...), the old file's open game ended without an end marker.

And what the local player does in it (the ledger):

* Buying a unit plays its purchase voice line, logged either as
  ``Trigger[Audio.Event.VO.Unit.Purchase] Actor[TFTCharacter_N {DA_Kayn19}] Plays ...``
  or, when another line is still playing, as
  ``Actor[TFTCharacter_N {DA_Kayn19}] and Event[Audio.Event.VO.Unit.Purchase] was blocked ...``.
  Both are one purchase; each bought unit is a new actor, so the actor id
  deduplicates. Skins log as ``Actor[BP_Tristana_Skin3_C_N {DA_Tristana19}]``.
* ``Audio.Event.VO.Unit.StarUp.2Star`` / ``.3Star`` the same way, on the actor
  that was upgraded.
* There is no sale event, and units from carousels, orbs or augments make no
  sound until they take part in a star-up. Copies are therefore estimated as
  max(bought, 3 x 2-star-ups, 9 x 3-star-ups): units acquired, an upper bound
  on units held (sales are not seen). On a recorded game this gives exactly
  the copies on the final board for all nine board units (Neeko: 5 bought,
  three 2-star-ups and one 3-star-up -> 9).
* ``Phase[ETFTPhaseType::PlanningDeparture]`` and similar (from the garbage
  collector's per-phase log), and UI screens as
  ``Applying input config for leaf-most node [WB_ArmoryChoice_Evergreen_PC_C_N]``
  (armory) or ``[WB_Carousel_FG_C_N]`` (carousel), one instance id per screen.

Two more signals (checked on the same five files, 11 games, 2026-11-24):

* The lobby's encounter: right after ``Encounter intro zoom override started``
  at the first carousel, the announcing champion speaks:
  ``Event[MS_VO_Mel19_Encounter] Plays on Actor[TFTCharacter_N {DA_Mel19}]``.
  Exactly one such line in each of the 11 games' starts. The log names the
  champion, not the encounter: ``resolve_encounter`` maps it to an encounter
  only when exactly one encounter description names that champion (Mel ->
  Golden Gala, Illaoi -> Gold Subscription, Nunu -> Prismatic Finale);
  Seraphine, Alune, Yuumi and Qiyana are named by no description.
* Items on the local player's bench, sampled: dropping an item onto another
  item logs ``TFTItemSubsystem: HandleDragDropPayloadDroppedOnViewModel
  DroppedItem[TFTItem_N {DA_Component_TearOfTheGoddess}] ReceiverItem[TFTItem_M {...}]``
  (34 lines in 11 games). Both items were the player's at that moment. Gains,
  combines, sales and the item bench as a whole are not logged.

Not in the log (searched for, absent): which augment was picked (the augment
subsystem logs only lifecycle counters, all zero), armory options or the
armory pick, the carousel pick, and the next opponent:
``TFTRoundSubsystem: NextOpponentDetermined skipped, unresolved opponent
ParticipantId[N]`` fires about once per player-combat round but N stays the
same for the whole game (one value per game in all 11), so it does not name
the opponent.
"""

from __future__ import annotations

import calendar
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TFT_LOG_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "TFT" / "Saved" / "Logs"
CLIENT_LOG = TFT_LOG_DIR / "TFT.log"
HEAD_BYTES = 64  # "Log file open, <local time>" makes the first bytes unique per client session

_TS = re.compile(r"^\[(\d{4})\.(\d{2})\.(\d{2})-(\d{2})\.(\d{2})\.(\d{2}):(\d{3})\]")
_LOBBY = re.compile(r"Entering LobbyState\[ETFTLobbyState::(\w+)\]")
_CREDENTIALS = re.compile(r'"playerCredentials":\{"gameId":(\d+),.*?"puuid":"([0-9a-f-]{36})"')
_QUEUE = re.compile(r'"queueType":"(\w+)"')
_CREATED = re.compile(r'"gameCreateDate":(\d+)')
_GSM = re.compile(r"GameId\[(\d+)\] in GameState\[(\w+)\]")
_RECONNECT = re.compile(r"Reconnecting to GameId\[(\d+)\]")
_WALLET = re.compile(r"walletsbalances\?puuid=([0-9a-f-]{36})")
_ACTOR = re.compile(r"Actor\[(\w+) \{(\w+)\}\]")
_STAR = re.compile(r"Audio\.Event\.VO\.Unit\.StarUp\.(\d)Star")
_PHASE = re.compile(r"[Pp]hase\[ETFTPhaseType::(\w+)\]")
_UI = re.compile(r"Applying input config for leaf-most node \[(WB_\w+?)_C_(\d+)\]")
UI_SCREENS = (("WB_ArmoryChoice", "armory"), ("WB_ArmoryTrueDamage", "armory"), ("WB_Carousel", "carousel"))
_ENCOUNTER = re.compile(r"Event\[MS_VO_(\w+?)_Encounter\] Plays on Actor\[(\w+) \{(\w+)\}\]")
_ITEM_DROP = re.compile(r"DroppedItem\[(TFTItem_\d+) \{(\w+)\}\] ReceiverItem\[(TFTItem_\d+) \{(\w+)\}\]")
ITEMS_NOTE = "只在把一件装备拖到另一件装备上时记一笔：这一刻两件都在你手里。获得、合成、卖出都没有日志，所以这只是抽样，不是装备栏全貌"
ENCOUNTER_NOTE = "日志只给出播报遭遇的弈子；按遭遇描述里点名的弈子对应到遭遇，没有唯一对应时 id 为 None"
# After a client restart these lobby states still lead back to (or out of) the open game:
# the 11-23 log's restart opens with Reconnect, then "Reconnecting to GameId[...]", then InGame.
RESTART_PENDING_STATES = ("Reconnect", "EndOfGameInterstitial")
# TFT.log's phase after a fight: the next round's planning (or a carousel, whose screen the log names about 2 s
# later: 2.0-2.1 s on three carousels of one recorded game of 2026-11-26). The fights of a game so far are the times
# this phase was logged (``GameLog.ledger``'s ``combat_ends``): the n-th one opens the round after the n-th fight.
PLANNING_PHASE = "CombatDeparture"
COPIES_NOTE = "估计份数 = max(买入, 3×升二星, 9×升三星)：日志没有卖出事件，所以是持有份数的上限；选秀、法球、海克斯给的棋子在参与升星前看不到"


def parse_log_ts(line: str) -> float | None:
    """Epoch seconds of a ``[YYYY.MM.DD-HH.MM.SS:mmm]`` prefix (UTC); None for unstamped lines."""
    m = _TS.match(line)
    if not m:
        return None
    y, mo, d, h, mi, s, ms = (int(g) for g in m.groups())
    return calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)) + ms / 1000.0


@dataclass
class LogEvent:
    ts: float | None
    # "lobby" | "credentials" | "game_state" | "reconnect" | "account" | "purchase" | "star_up" | "phase" | "ui"
    # | "encounter" {unit, actor, vo} | "item_drop" {item, actor, onto, onto_actor}
    kind: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"ts": self.ts, "kind": self.kind, **self.data}


def parse_line(line: str) -> LogEvent | None:
    """One log line -> the event it carries, or None. Cheap substring checks first: most lines are noise."""
    if "Audio.Event.VO.Unit." in line:
        a = _ACTOR.search(line)
        if a is None:
            return None
        data = {"unit": a.group(2), "actor": a.group(1), "blocked": "was blocked" in line}
        if "Audio.Event.VO.Unit.Purchase" in line:
            return LogEvent(parse_log_ts(line), "purchase", data)
        s = _STAR.search(line)
        return LogEvent(parse_log_ts(line), "star_up", {**data, "star": int(s.group(1))}) if s else None
    if "_Encounter] Plays on Actor[" in line:
        m = _ENCOUNTER.search(line)
        return LogEvent(parse_log_ts(line), "encounter", {"unit": m.group(3), "actor": m.group(2), "vo": m.group(1)}) if m else None
    if "HandleDragDropPayloadDroppedOnViewModel" in line:
        m = _ITEM_DROP.search(line)
        if not m:
            return None
        return LogEvent(
            parse_log_ts(line), "item_drop", {"item": m.group(2), "actor": m.group(1), "onto": m.group(4), "onto_actor": m.group(3)}
        )
    if "ETFTPhaseType::" in line:
        m = _PHASE.search(line)
        return LogEvent(parse_log_ts(line), "phase", {"phase": m.group(1)}) if m else None
    if "leaf-most node [WB_" in line:
        m = _UI.search(line)
        if not m:
            return None
        screen = next((kind for prefix, kind in UI_SCREENS if m.group(1).startswith(prefix)), None)
        return LogEvent(parse_log_ts(line), "ui", {"screen": screen, "node": m.group(1), "instance": m.group(2)}) if screen else None
    if "LobbyState[" in line:
        m = _LOBBY.search(line)
        return LogEvent(parse_log_ts(line), "lobby", {"state": m.group(1)}) if m else None
    if "playerCredentials" in line:
        m = _CREDENTIALS.search(line)
        if not m:
            return None
        q, c = _QUEUE.search(line), _CREATED.search(line)
        return LogEvent(
            parse_log_ts(line),
            "credentials",
            {
                "game_id": int(m.group(1)),
                "puuid": m.group(2),
                "queue": q.group(1) if q else None,
                "created_at": int(c.group(1)) / 1000.0 if c else None,
            },
        )
    if "in GameState[" in line:
        m = _GSM.search(line)
        return LogEvent(parse_log_ts(line), "game_state", {"game_id": int(m.group(1)), "state": m.group(2)}) if m else None
    if "Reconnecting to GameId[" in line:
        m = _RECONNECT.search(line)
        return LogEvent(parse_log_ts(line), "reconnect", {"game_id": int(m.group(1))}) if m else None
    if "walletsbalances?puuid=" in line:
        m = _WALLET.search(line)
        return LogEvent(parse_log_ts(line), "account", {"puuid": m.group(1)}) if m else None
    return None


class LogTail:
    """Complete new lines of a growing file, remembering how far it got.

    A file that got smaller, or whose first bytes changed (the client renamed
    the old log to a backup and started a new one), is read again from the
    start. Nothing is read while size and mtime are unchanged, so an idle poll
    costs one ``stat``.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.offset = 0
        self.available = False  # the file could be read at the last poll
        self.restarts = 0  # times the file was replaced or truncated under us
        self._head = b""
        self._buf = b""
        self._sig: tuple[int, int] | None = None

    def read(self) -> list[str]:
        try:
            st = self.path.stat()
        except OSError:
            self.available = False
            return []
        self.available = True
        sig = (st.st_size, st.st_mtime_ns)
        if sig == self._sig:
            return []
        try:
            with self.path.open("rb") as fh:
                head = fh.read(HEAD_BYTES)
                n = min(len(head), len(self._head))
                if st.st_size < self.offset or head[:n] != self._head[:n]:
                    self.offset, self._buf = 0, b""
                    self.restarts += 1
                if len(head) > len(self._head) or self.offset == 0:
                    self._head = head
                fh.seek(self.offset)
                data = fh.read(max(0, st.st_size - self.offset))
        except OSError:
            self.available = False
            return []
        self._sig = sig
        self.offset += len(data)
        data = self._buf + data
        cut = data.rfind(b"\n")
        if cut < 0:
            self._buf = data
            return []
        self._buf = data[cut + 1 :]
        return [ln.rstrip("\r") for ln in data[:cut].decode("utf-8", errors="replace").split("\n")]


@dataclass
class GameLog:
    """What the client log says about one game."""

    game_id: int | None = None
    started_at: float | None = None  # first credentials / InGame line
    ended_at: float | None = None  # EndOfGameSummary: the player left the match
    end_state: str | None = None  # the server's TERMINATED / TERMINATED_IN_ERROR
    local_puuid: str | None = None  # from this game's player credentials
    queue: str | None = None
    created_at: float | None = None  # the server's gameCreateDate
    source: str = ""  # file name of the log it came from
    phase: str | None = None  # the latest Phase[ETFTPhaseType::...]
    events: list[dict[str, Any]] = field(default_factory=list)  # purchase / star_up / phase / ui, in log order
    version: int = 0  # bumped on every new event (cheap change check for callers)
    seen: set[tuple[Any, ...]] = field(default_factory=set, repr=False)  # dedupe keys: actor ids, screen instances

    @property
    def finished(self) -> bool:
        return self.ended_at is not None

    def add(self, ev: LogEvent) -> bool:
        """Add a ledger event; False when it repeats one already counted (same actor / screen instance / phase)."""
        d = ev.data
        if ev.kind == "phase":
            if d["phase"] == self.phase:
                return False
            self.phase = d["phase"]
            row = {"phase": d["phase"]}
        else:
            if ev.kind == "ui":
                key: tuple[Any, ...] = ("ui", d["instance"])
            elif ev.kind == "item_drop":  # every drop is an action; only the very same line read twice repeats
                key = ("item_drop", ev.ts, d["actor"], d["onto_actor"])
            else:
                key = (ev.kind, d.get("star"), d["actor"])
            if key in self.seen:
                return False
            self.seen.add(key)
            if ev.kind == "ui":
                row = {k: d[k] for k in ("screen", "node") if k in d}
            elif ev.kind == "item_drop":
                row = {"item": d["item"], "onto": d["onto"], "actors": [d["actor"], d["onto_actor"]]}
            else:
                row = {"unit": d["unit"]}
            if ev.kind == "star_up":
                row["star"] = d["star"]
        self.events.append({"ts": ev.ts, "kind": ev.kind, **row})
        self.version += 1
        return True

    def ledger(self, alias: dict[str, str] | None = None, events: bool = True) -> dict[str, Any]:
        """Purchases and star-ups per unit (set-data ids via ``alias``), screens seen, when each fight ended
        (``combat_ends``: the times ``PLANNING_PHASE`` was logged), and the timestamped events.

        ``copies`` is max(bought, 3 x star2, 9 x star3): units acquired, an upper
        bound on units held because sales are not logged (see ``COPIES_NOTE``)."""
        alias = alias or {}
        units: dict[str, dict[str, int]] = {}
        screens: dict[str, int] = {}
        encounter: dict[str, Any] | None = None
        item_actors: dict[str, set[str]] = {}  # item id -> item actors seen holding it
        rows = []
        for e in self.events:
            row = dict(e)
            if e["kind"] in ("purchase", "star_up", "encounter"):
                uid = alias.get(e["unit"], e["unit"])
                if uid != e["unit"]:
                    row["unit"], row["raw"] = uid, e["unit"]
            if e["kind"] in ("purchase", "star_up"):
                c = units.setdefault(row["unit"], {"bought": 0, "star2": 0, "star3": 0, "copies": 0})
                if e["kind"] == "purchase":
                    c["bought"] += 1
                elif e.get("star") in (2, 3):
                    c[f"star{e['star']}"] += 1
            elif e["kind"] == "ui":
                screens[e["screen"]] = screens.get(e["screen"], 0) + 1
            elif e["kind"] == "encounter" and encounter is None:
                encounter = {k: row[k] for k in ("ts", "unit", "raw") if k in row}
            elif e["kind"] == "item_drop":
                for item, actor in zip((e["item"], e["onto"]), e.get("actors") or (None, None)):
                    item_actors.setdefault(item, set()).add(str(actor))
                row.pop("actors", None)
            rows.append(row)
        for c in units.values():
            c["copies"] = max(c["bought"], 3 * c["star2"], 9 * c["star3"])
        out: dict[str, Any] = {
            "game_id": self.game_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "phase": self.phase,
            "units": dict(sorted(units.items())),
            "totals": {k: sum(c[k] for c in units.values()) for k in ("bought", "star2", "star3")},
            "screens": screens,
            "copies_is_upper_bound": True,
            "copies_note": COPIES_NOTE,
            # the champion that announced the lobby's encounter (setdata id); resolve_encounter() names it
            "encounter": encounter,
            # item id -> distinct item actors seen in the player's hands (a sample: see ITEMS_NOTE)
            "items_seen": {k: len(v) for k, v in sorted(item_actors.items())},
            "items_note": ITEMS_NOTE,
            "combat_ends": [e["ts"] for e in self.events if e["kind"] == "phase" and e.get("phase") == PLANNING_PHASE],
        }
        if events:
            out["events"] = rows
        return out

    def summary(self) -> dict[str, Any]:
        return {
            "game_id": self.game_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "end_state": self.end_state,
            "queue": self.queue,
            "created_at": self.created_at,
            "source": self.source,
        }


class ClientLog:
    """Incremental reader of TFT.log that keeps track of the game in progress.

    ``poll()`` reads what was appended since the last call; ``current`` is the
    game being played (None between games), ``pop_finished()`` hands out games
    whose EndOfGameSummary was seen. ``credentials`` maps game id -> local
    PUUID for every game seen, ``account`` is the logged-in account.
    """

    def __init__(self, path: Path = CLIENT_LOG) -> None:
        self.tail = LogTail(path)
        self.current: GameLog | None = None
        self.last: GameLog | None = None  # the most recent game, finished or not
        self.account: str | None = None
        self.credentials: dict[int, str] = {}
        self._finished: list[GameLog] = []
        # The file was replaced while ``current`` was open: the new client session either
        # reconnects to it (Reconnect / reconnect line / InGame first) or opens in its menus,
        # which means that game is over for this client. Undecided until one of those shows.
        self._after_restart = False

    @property
    def available(self) -> bool:
        return self.tail.available

    @property
    def phase(self) -> str | None:
        """The latest round phase of the game in progress (None between games)."""
        return self.current.phase if self.current is not None else None

    def poll(self) -> list[LogEvent]:
        events = []
        restarts = self.tail.restarts
        lines = self.tail.read()
        if self.tail.restarts != restarts and self.current is not None:
            self._after_restart = True
        for line in lines:
            ev = parse_line(line)
            if ev is not None:
                self.apply(ev)
                events.append(ev)
        return events

    def pop_finished(self) -> list[GameLog]:
        out, self._finished = self._finished, []
        return out

    def prepend(self, prior: GameLog) -> bool:
        """Put the first part of the game in progress in front of its events: what an older log (the
        client session before a restart) holds of it, when this reader started after that restart.
        Its dedupe keys stay out: the new client session has its own actor ids. False if not this game."""
        g = self.current
        if g is None or g.game_id is None or g.game_id != prior.game_id:
            return False
        g.events[:0] = prior.events
        g.version += prior.version + 1
        g.started_at = prior.started_at or g.started_at
        g.local_puuid = g.local_puuid or prior.local_puuid
        g.queue = g.queue or prior.queue
        g.created_at = g.created_at or prior.created_at
        g.source = f"{prior.source},{g.source}"
        return True

    def _start(self, ts: float | None, game_id: int | None) -> GameLog:
        if self.current is not None:
            self._finished.append(self.current)  # a new game began without an end marker for the old one
        self._after_restart = False
        self.current = GameLog(game_id=game_id, started_at=ts, source=self.tail.path.name)
        self.last = self.current
        return self.current

    def _close(self) -> None:
        """Hand ``current`` out as finished (the caller sets ``ended_at`` when the log gave one)."""
        if self.current is not None:
            self._finished.append(self.current)
        self.current = None
        self._after_restart = False

    def apply(self, ev: LogEvent) -> None:
        d = ev.data
        if ev.kind == "account":
            self.account = d["puuid"]
        elif ev.kind in ("credentials", "reconnect"):
            gid = d["game_id"]
            g = self.current
            if g is None or (g.game_id is not None and g.game_id != gid):
                last = self.last
                if last is not None and last.game_id == gid and last.finished:
                    return  # a late resend for a game that already ended
                if g is None and last is not None and last.game_id == gid:
                    # closed when the client restarted into its menus, yet it reconnects after all:
                    # carry on with the same ledger rather than start an empty one
                    self._finished = [x for x in self._finished if x is not last]
                    self.current = g = last
                else:
                    g = self._start(ev.ts, gid)
            self._after_restart = False
            g.game_id = gid
            if ev.kind == "credentials":
                g.local_puuid = d["puuid"]
                g.queue = d.get("queue") or g.queue
                g.created_at = d.get("created_at") or g.created_at
                self.credentials[gid] = d["puuid"]
                self.account = self.account or d["puuid"]
        elif ev.kind == "lobby":
            state = d["state"]
            if state == "InGame":
                self._after_restart = False  # back on the board: the open game goes on
                if self.current is None:
                    self._start(ev.ts, None)
            elif state == "EndOfGameSummary" and self.current is not None:
                self.current.ended_at = ev.ts
                self._close()
            elif self._after_restart and state not in RESTART_PENDING_STATES:
                # The restarted client opened in its menus instead of reconnecting: the game
                # that was open in the old file is over for this client. Without this it stays
                # "in progress" (and the panel shows its ledger) until the next game's credentials.
                self._close()
        elif ev.kind == "game_state":
            gid = d["game_id"]
            same = [g for g in (self.current, self.last) if g is not None and g.game_id == gid]
            target = same[0] if same else (self.current if self.current is not None and self.current.game_id is None else None)
            if target is not None:
                target.game_id = gid
                target.end_state = d["state"]
        elif ev.kind in ("purchase", "star_up", "phase", "ui", "encounter", "item_drop") and self.current is not None:
            self.current.add(ev)


def read_games(path: Path) -> tuple[list[GameLog], ClientLog]:
    """Every game in one log file, oldest first (the last one may still be running or cut off)."""
    log = ClientLog(path)
    log.poll()
    games = log.pop_finished()
    if log.current is not None:
        games.append(log.current)
    return games, log


def log_files(log_dir: Path = TFT_LOG_DIR) -> list[Path]:
    """Backups (oldest first) and then the live TFT.log."""
    backups = sorted(Path(log_dir).glob("TFT-backup-*.log"))
    live = Path(log_dir) / "TFT.log"
    return backups + ([live] if live.exists() else [])


def encounter_announcers(setdata: Any) -> dict[str, list[str]]:
    """Champion id -> ids of the encounters whose description names that champion (any locale both have).

    Set 19 descriptions name the announcer ("梅尔将本局游戏的所有强化符文都变为黄金阶" -> Mel).
    A champion named by two encounters maps to both; callers treat that as unresolved."""
    out: dict[str, list[str]] = {}
    for enc in getattr(setdata, "encounters", None) or []:
        for champ in getattr(setdata, "champions", None) or []:
            for locale, text in (enc.desc or {}).items():
                name = (champ.names or {}).get(locale) or ""
                # a one-character name ("洛", Rakan) would match inside other words: it counts only
                # where the description opens with it ("洛将本局游戏的所有强化符文都变为棱彩阶")
                if (len(name) >= 2 and name in text) or (len(name) == 1 and text.startswith(name)):
                    out.setdefault(champ.id, [])
                    if enc.id not in out[champ.id]:
                        out[champ.id].append(enc.id)
                    break
    return out


def resolve_encounter(encounter: dict[str, Any] | None, setdata: Any, locale: str = "zh_cn") -> dict[str, Any] | None:
    """The ledger's ``encounter`` entry -> {id, name, desc, unit, unit_name, source, confidence, note}, or None.

    ``id`` is set only when exactly one encounter description names the announcing champion;
    otherwise it is None and ``candidates`` lists what it could be (empty: no description names it)."""
    if not encounter or not encounter.get("unit"):
        return None
    unit = encounter["unit"]
    champs = {c.id: c for c in getattr(setdata, "champions", None) or []}
    for c in champs.values():  # the log may carry a client asset name that set data keeps as an alias
        if unit in (c.aliases or []):
            unit = c.id
            break
    champ = champs.get(unit)
    hits = encounter_announcers(setdata).get(unit, [])
    encs = {e.id: e for e in getattr(setdata, "encounters", None) or []}
    enc = encs.get(hits[0]) if len(hits) == 1 else None
    return {
        "id": enc.id if enc else None,
        "name": enc.name(locale) if enc else None,
        "desc": (enc.desc or {}).get(locale) if enc else None,
        "unit": unit,
        "unit_name": champ.name(locale) if champ is not None else unit,
        "candidates": hits,
        "ts": encounter.get("ts"),
        "source": "log",
        "confidence": "high" if enc else "none",
        "note": ENCOUNTER_NOTE,
    }

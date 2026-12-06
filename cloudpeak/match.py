"""The game being played, as one piece of state: the log's ledger plus the newest end-of-game write.

``LiveMonitor`` keeps one ``MatchState``, calls ``update()`` every tick (it only
compares counters, so an idle tick costs nothing) and publishes ``content()`` as
``state["match"]``: compact raw data for the features built on it (scouting,
contested comps, star progress, item advice), not a view.

Which game is current: the client log's game in progress (``ClientLog.current``)
when TFT.log is readable; otherwise the game of the newest end-of-game write
until a result is recorded for it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .games import valid_placement
from .recommend import Holdings, PurchaseTracker, holdings

if TYPE_CHECKING:
    from .clientlog import ClientLog
    from .games import GameRecorder

# The ledger keys published in ``state["match"]["ledger"]`` (GameLog.ledger without its events):
# the encounter's announcer and the dragged-item sample feed vision.perception_state and econ.
LEDGER_KEYS = ("units", "totals", "screens", "copies_is_upper_bound", "encounter", "items_seen", "items_note")
FIRST_FIGHT = (1, 2)  # game rule: the first fight of a game is round 1-2 (1-1 is the opening carousel)


def write_round(write: dict[str, Any] | None, ledger: dict[str, Any] | None) -> tuple[str | None, str | None]:
    """(the round an end-of-game write belongs to, where that comes from): the stage the HUD showed when the monitor
    saw the write ("hud"); else, from the client log, the round after the n-th fight, n = the fights that had ended
    when the file was written (``GameLog.ledger``'s ``combat_ends`` up to the write's ``mtime``; ``econ.next_round``
    n times from ``FIRST_FIGHT``: no write at a carousel) ("log"); else (None, None): no fight has ended yet, or the
    log is not readable. Measured once on four recorded games of 2026-11-26: of the 104 writes that carry a stage the
    log's count gives the same round for 102 (the other two are two games' last writes, made 0.6 and 1.2 s after the
    fight that ended them), and it names the round of 12 of the 20 writes without one (the other 8 are each game's
    first two, before any fight)."""
    from .econ import next_round, stage_text

    if not write:
        return None, None
    if write.get("stage"):
        return str(write["stage"]), "hud"
    mtime = write.get("mtime")
    ends = (ledger or {}).get("combat_ends") or []
    if not isinstance(mtime, (int, float)) or not ends:
        return None, None
    fights = sum(1 for ts in ends if isinstance(ts, (int, float)) and ts <= mtime)
    if fights < 1:
        return None, None
    at = FIRST_FIGHT
    for _ in range(fights):
        at = next_round(at)
    return stage_text(at), "log"


@dataclass
class MatchState:
    game_id: int | None = None
    in_game: bool = False
    log_available: bool = False  # TFT.log could be read at the last tick
    phase: str | None = None  # latest Phase[ETFTPhaseType::...] from the log
    snapshot: dict[str, Any] | None = None  # games.make_snapshot() of this game's newest write
    ledger: dict[str, Any] | None = None  # clientlog.GameLog.ledger(alias, events=False)
    writes: list[dict[str, Any]] = field(default_factory=list)  # GameRecorder.writes(): {write, length_s, stage, mtime}
    # the ledger's events with their times (set-data ids): what the HUD's gold is checked against (``handgold``);
    # not published
    events: list[dict[str, Any]] = field(default_factory=list)
    _sig: tuple[Any, ...] = field(default=(), repr=False)

    def update(self, log: "ClientLog", recorder: "GameRecorder", alias: dict[str, str] | None = None) -> bool:
        """Refresh from the log reader and the recorder; True when anything changed."""
        game = log.current
        snap = recorder.last_snapshot
        available = log.available
        if available:
            gid = game.game_id if game is not None else None
            if game is not None and gid is None and snap is not None and (snap.get("mtime") or 0) >= (game.started_at or 0) - 60:
                gid = snap.get("game_id")
            in_game = game is not None
        else:
            gid = snap.get("game_id") if snap is not None else None
            done = recorder.result(gid) if gid is not None else None
            in_game = gid is not None and (done is None or valid_placement(done.get("placement")) is None)
        if snap is not None and (not in_game or str(snap.get("game_id")) != str(gid)):
            snap = None
        writes = recorder.writes(gid) if in_game and gid is not None else []
        sig = (available, in_game, gid, game.version if game is not None else -1, id(snap), len(writes))
        if sig == self._sig:
            return False
        self._sig = sig
        self.game_id, self.in_game, self.log_available = (gid if in_game else None), in_game, available
        self.phase = game.phase if in_game and game is not None else None
        self.snapshot = snap
        led = game.ledger(alias) if in_game and game is not None else None
        self.events = list(led.pop("events") or []) if led is not None else []
        self.ledger = led
        self.writes = list(writes)
        return True

    def me(self) -> dict[str, Any] | None:
        """The local player's entry in the newest snapshot."""
        return next((p for p in (self.snapshot or {}).get("players") or [] if p.get("me")), None)

    def my_board(self) -> list[dict[str, Any]]:
        me = self.me()
        return list(me.get("units") or []) if me else []

    def holdings(self, tracker: PurchaseTracker | None = None) -> Holdings:
        """What the player owns: ledger + board; the shop tracker only when TFT.log is unreadable."""
        if not self.in_game:
            return holdings(None, None, tracker, self.log_available)
        return holdings(self.ledger, self.my_board(), tracker, self.log_available)

    def content(self) -> dict[str, Any] | None:
        """``state["match"]`` (None between games). Only changes when the game does, so the panel is not re-sent idly."""
        if not self.in_game:
            return None
        snap = self.snapshot or {}
        me = self.me()
        last = self.writes[-1] if self.writes else None
        at, source = write_round(last, self.ledger)
        return {
            "game_id": self.game_id,
            "log": self.log_available,
            "phase": self.phase,
            "writes": len(self.writes),
            "write_stages": [w.get("stage") for w in self.writes],
            "last_write": {
                "write": last.get("write"),
                "length_s": last.get("length_s"),
                "stage": last.get("stage"),
                # the round it belongs to: that stage, else the log's count of fights (``write_round``); the panel's
                # round clock and its stage rules read this one
                "round": at,
                "round_source": source,
                "alive": snap.get("alive"),
                "late": bool(last.get("late")),  # written before the monitor looked: stage unknown (None)
                "mtime": last.get("mtime"),  # when the client wrote it (the panel's round memory: what was sold since)
            }
            if last
            else None,
            "me": {k: me.get(k) for k in ("slot", "health", "alive", "standing")} | {"board": me.get("units") or []} if me else None,
            "players": [
                {k: p.get(k) for k in ("slot", "key", "name", "me", "health", "alive", "standing", "units")}
                for p in snap.get("players") or []
            ],
            "ledger": {k: self.ledger.get(k) for k in LEDGER_KEYS} if self.ledger else None,
        }

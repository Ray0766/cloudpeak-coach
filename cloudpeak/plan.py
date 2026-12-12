"""The player's plan: the comps pinned before queueing, and the comp locked in the current game.

Persisted to ``data/plan.json`` as ``{"set", "comps": [pinned ids], "lock": {"comp", "game"} | null}``.
Both are set by the player in the panel, through one list (``/api/plan``): the pins in order, plus
one entry ``"lock:<comp id>"`` for the in-game lock (``LOCK_PREFIX``).

- The pins (the comps table's 置顶 list) are only changed by the player; a lock never touches them.
- The lock belongs to one game: the game the live loop reports when it is made, else the first
  game it reports afterwards (``lock_for``). A later game clears it; between games it does not
  apply. A new lock replaces the old one (locks do not stack).

``PlanStore(path, set_key, save=False)`` (the demo) reads the saved plan and keeps what is set in memory: the
file is left as it is.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Iterable

LOCK_PREFIX = "lock:"
_UNKNOWN = object()  # no game reported yet (``lock_for`` never called: a fresh start)


class PlanStore:
    def __init__(self, path: Path, set_key: str, save: bool = True) -> None:
        self._path = Path(path)
        self._set_key = str(set_key)
        self._keep = bool(save)  # False: nothing is written, what is set lives as long as this object
        self._lock = threading.Lock()
        self._comps: list[str] = []
        self._locked: dict[str, Any] | None = None  # {"comp": id, "game": str | None}
        self._allow_locks = True
        self._game: Any = _UNKNOWN  # the game the live loop reported last
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and str(data.get("set")) == self._set_key:
            comps = data.get("comps") or []
            if isinstance(comps, list):
                self._comps = [str(c) for c in comps if isinstance(c, str) and c and not c.startswith(LOCK_PREFIX)]
            lock = data.get("lock")
            if isinstance(lock, dict) and isinstance(lock.get("comp"), str) and lock["comp"]:
                game = lock.get("game")
                self._locked = {"comp": lock["comp"], "game": str(game) if game is not None else None}

    def _applies(self) -> bool:
        """The lock applies to the game reported last (any game while none was reported)."""
        lk = self._locked
        if lk is None:
            return False
        if self._game is _UNKNOWN or lk["game"] is None:
            return True
        return self._game is not None and str(self._game) == lk["game"]

    def _wire(self) -> list[str]:
        return list(self._comps) + ([LOCK_PREFIX + self._locked["comp"]] if self._applies() else [])  # type: ignore[index]

    def get(self) -> list[str]:
        """The pins, then ``"lock:<id>"`` when a lock applies to the current game: the list the panel
        shows and posts back."""
        with self._lock:
            return self._wire()

    def pins(self) -> list[str]:
        with self._lock:
            return list(self._comps)

    def allow_locks(self, enabled: bool) -> None:
        """Data mode keeps pins, but forgets the game and rejects delayed in-game clicks."""
        with self._lock:
            self._allow_locks = enabled
            if not enabled:
                self._game = None
                if self._locked is not None:
                    self._locked = None
                    self._save()

    def aim(self) -> list[str]:
        """The list the target is picked from (``panel.pick_target`` reads its first entry):
        ``"lock:<id>"`` first when a lock applies to the current game, then the pins. ``get()`` puts
        the lock last (the panel's list); live and the demo both aim with this order."""
        with self._lock:
            return ([LOCK_PREFIX + self._locked["comp"]] if self._applies() else []) + list(self._comps)  # type: ignore[index]

    def lock_for(self, game: Any) -> str | None:
        """The comp locked for ``game`` (the current game, None between games), or None. A lock made
        before any game id was known is stamped with ``game``; a lock of another game is cleared."""
        with self._lock:
            self._game = game
            lk = self._locked
            if lk is None:
                return None
            if lk["game"] is None:
                if game is not None:
                    lk["game"] = str(game)
                    self._save()
                return lk["comp"]
            if game is None:  # its game is over (or not known yet after a restart): kept until another starts
                return None
            if str(game) == lk["game"]:
                return lk["comp"]
            self._locked = None
            self._save()
            return None

    def set(self, comp_ids: Iterable[str], valid_ids: Iterable[str] | None = None) -> list[str]:
        """Replace the pins (order kept, duplicates dropped, unknown ids dropped when ``valid_ids`` is
        given) and the lock (the last ``"lock:<id>"`` entry; none: unlocked). Returns ``get()``."""
        valid = set(valid_ids) if valid_ids is not None else None
        cleaned: list[str] = []
        lock: str | None = None
        for cid in comp_ids:
            if not isinstance(cid, str) or not cid:
                continue
            if cid.startswith(LOCK_PREFIX):
                bare = cid[len(LOCK_PREFIX):]
                lock = bare if bare and (valid is None or bare in valid) else lock
                continue
            if cid in cleaned or (valid is not None and cid not in valid):
                continue
            cleaned.append(cid)
        with self._lock:
            self._comps = cleaned
            if lock is None or not self._allow_locks:
                self._locked = None
            elif not (self._locked is not None and self._locked["comp"] == lock and self._applies()):  # else: the same lock posted back
                game = self._game if self._game is not _UNKNOWN else None
                self._locked = {"comp": lock, "game": str(game) if game is not None else None}
            self._save()
            return self._wire()

    def _save(self) -> None:
        if not self._keep:
            return
        payload = {"set": self._set_key, "comps": self._comps, "lock": self._locked, "updated": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._path)

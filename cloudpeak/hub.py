"""Thread-safe holder for the latest panel state.

The live loop (a worker thread) publishes plain dicts; the web server reads
snapshots and compares version numbers to know when to push an update.
"""

from __future__ import annotations

import copy
import threading
from typing import Any


class Hub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {}
        self._version = 0

    def publish(self, state: dict[str, Any]) -> int:
        """Replace the state. The version only advances when the content changed."""
        with self._lock:
            if state != self._state:
                self._state = copy.deepcopy(state)
                self._version += 1
            return self._version

    def snapshot(self) -> tuple[int, dict[str, Any]]:
        with self._lock:
            return self._version, copy.deepcopy(self._state)

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

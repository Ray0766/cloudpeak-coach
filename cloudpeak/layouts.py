"""Ray's own positions on a comp's board (Ray 2026-12-07: 一图流上的弈子我要可以自己挪动位置; the plan he took: a unit
moved on the 4 x 7 board, or two swapped - nothing taken onto it from the bench, nothing added or removed).

Saved per comp in the data folder (``layouts.json``; not in git, not in a 数据包: datapack.py packs the fetched public
data only). The recommended board (compcard: Blitz's positions, or the one inferred for a source without positions) is
never written over: 恢复推荐站位 drops the saved one and the card is the recommended one again. The file::

    {"format": 1,
     "sets": {"19": {"blitz:c_xxx": {"spots": {"TFT19_Braum": [0, 3], ...},   # unit id -> [row, col]; row 0 = front
                                     "saved": "2026-12-07T12:34:56"}}}}

keyed by the card's own key (``card["key"]``: a MetaTFT comp shown as its Blitz copy saves under the Blitz key, so
both show the same board). Applied to a card (``apply``; in panel.card_for, which every board of a comp comes from:
一图流, the card over the home page, the 阵容表's card, the game page's and the strip's): the units of the board still
in the comp stand where they were put; a unit the board has gained since (a patch, a data refresh) stands on its
recommended hex, the nearest free one when that is taken (compcard._free), and is listed in ``board.new`` (the card
says which); a saved unit no longer on the board is left out. The levels' lineups (前期, levelling past the board) put
the saved units on their saved hexes too and the others where their lineup has them, the nearest free hex on a clash."""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from .compcard import GRID_COLS, GRID_ROWS, _free

FILE_NAME = "layouts.json"
FORMAT = 1
UNIT_ID = re.compile(r"[A-Za-z0-9_.\-]{1,80}")


def default_path() -> Path:
    """The data folder's file (config.DATA_DIR), the one the app keeps (cli._build_app; tests and the fit check give
    their own)."""
    from .config import DATA_DIR

    return DATA_DIR / FILE_NAME


def clean_spots(spots: Any) -> dict[str, tuple[int, int]] | None:
    """``{unit id: (row, col)}`` from a request or the file; None when it is not one (an id that is not a unit id, a
    hex off the board, two units on one hex, none at all)."""
    if not isinstance(spots, dict) or not spots or len(spots) > GRID_ROWS * GRID_COLS:
        return None
    out: dict[str, tuple[int, int]] = {}
    taken: set[tuple[int, int]] = set()
    for uid, rc in spots.items():
        if not isinstance(uid, str) or not UNIT_ID.fullmatch(uid):
            return None
        if not isinstance(rc, (list, tuple)) or len(rc) != 2 or not all(isinstance(v, int) and not isinstance(v, bool) for v in rc):
            return None
        r, c = rc
        if not (0 <= r < GRID_ROWS and 0 <= c < GRID_COLS) or (r, c) in taken:
            return None
        taken.add((r, c))
        out[uid] = (r, c)
    return out


class LayoutStore:
    """The saved boards of one set's comps (the file above; in memory only when ``path`` is None: tests). ``version``
    grows on every change (the panel's cached card is built again: panel.Panel.build)."""

    def __init__(self, path: Path | None, set_key: str) -> None:
        self.path, self.set_key, self.version = path, str(set_key), 0
        self._lock = threading.Lock()
        self._sets: dict[str, dict[str, dict[str, Any]]] = {}
        if path is None:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        sets = data.get("sets") if isinstance(data, dict) else None
        for sk, comps in (sets if isinstance(sets, dict) else {}).items():
            keep = {}
            for key, entry in (comps if isinstance(comps, dict) else {}).items():
                spots = clean_spots(entry.get("spots")) if isinstance(entry, dict) else None
                if isinstance(key, str) and spots:
                    keep[key] = {"spots": spots, "saved": str(entry.get("saved") or "")}
            if keep:
                self._sets[str(sk)] = keep

    def get(self, key: str) -> dict[str, tuple[int, int]] | None:
        with self._lock:
            entry = self._sets.get(self.set_key, {}).get(key)
            return dict(entry["spots"]) if entry else None

    def save(self, key: str, spots: dict[str, tuple[int, int]]) -> None:
        with self._lock:
            self._sets.setdefault(self.set_key, {})[key] = {"spots": dict(spots), "saved": time.strftime("%Y-%m-%dT%H:%M:%S")}
            self.version += 1
            self._write()

    def reset(self, key: str) -> bool:
        """Drops the comp's saved board (恢复推荐站位); False when it had none."""
        with self._lock:
            had = self._sets.get(self.set_key, {}).pop(key, None) is not None
            if had:
                self.version += 1
                self._write()
            return had

    def _write(self) -> None:
        if self.path is None:
            return
        data = {"format": FORMAT, "sets": {sk: {k: {"spots": {u: list(rc) for u, rc in e["spots"].items()}, "saved": e["saved"]}
                                                for k, e in comps.items()} for sk, comps in self._sets.items() if comps}}
        p = Path(self.path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)


_ACTIVE: list[LayoutStore | None] = [None]


def use(store: LayoutStore | None) -> None:
    """The store the cards are built with (cli._build_app: the app's data folder); None: the recommended boards."""
    _ACTIVE[0] = store


def active() -> LayoutStore | None:
    return _ACTIVE[0]


def stamp() -> tuple[int, int] | None:
    """What the panel's cached card depends on here: the store and its version."""
    s = _ACTIVE[0]
    return (id(s), s.version) if s is not None else None


def placed_ids(card: dict[str, Any]) -> set[str]:
    """The units on a card's board (a save holds exactly these: /api/layout)."""
    return {uid for uid, _ in _placed(card.get("units"))} if isinstance((card.get("board") or {}).get("cells"), list) else set()


def _placed(units: Any) -> list[tuple[str, tuple[int, int]]]:
    return [(u["id"], (u["row"], u["col"])) for u in units or [] if isinstance(u, dict) and u.get("id")
            and isinstance(u.get("row"), int) and isinstance(u.get("col"), int)]


def _arrange(placed: list[tuple[str, tuple[int, int]]], spots: dict[str, tuple[int, int]]):
    """(cells, {unit: (row, col)}, the units not saved, put on their own hex or the nearest free one)."""
    cells: list[list[str | None]] = [[None] * GRID_COLS for _ in range(GRID_ROWS)]
    where: dict[str, tuple[int, int]] = {}
    for uid, _ in placed:
        rc = spots.get(uid)
        if rc is not None and uid not in where and cells[rc[0]][rc[1]] is None:
            cells[rc[0]][rc[1]] = uid
            where[uid] = rc
    fresh = []
    for uid, rec in placed:
        if uid in where:  # a unit listed twice (Blitz lists one twice on a rare lineup): once
            continue
        spot = _free(cells, *rec)
        if spot is None:
            continue
        cells[spot[0]][spot[1]] = uid
        where[uid] = spot
        if uid not in spots:
            fresh.append(uid)
    return cells, where, fresh


def _moved(u: Any, where: dict[str, tuple[int, int]]) -> Any:
    if not isinstance(u, dict) or u.get("id") not in where or not isinstance(u.get("row"), int):
        return u
    r, c = where[u["id"]]
    return {**u, "row": r, "col": c, "pos": r * GRID_COLS + c}


def _lineup(lu: Any, spots: dict[str, tuple[int, int]]) -> Any:
    if not isinstance(lu, dict) or not isinstance(lu.get("cells"), list):
        return lu
    placed = _placed(lu.get("units"))
    if not any(uid in spots for uid, _ in placed):
        return lu
    cells, where, _ = _arrange(placed, spots)
    return {**lu, "cells": cells, "units": [_moved(u, where) for u in lu.get("units") or []]}


def apply(card: dict[str, Any], spots: dict[str, tuple[int, int]] | None) -> dict[str, Any]:
    """The card with the saved board (a new dict: the card given, which the panel caches, is not changed): its units'
    pos / row / col and ``board.cells`` from ``spots``, ``board.mine`` True and ``board.new`` the units placed by the
    recommendation because the save does not have them. The card as it is without a save, without a board, or when no
    unit of the save is on the board any more."""
    board = card.get("board") if isinstance(card, dict) else None
    if not spots or not isinstance(board, dict) or not isinstance(board.get("cells"), list):
        return card
    placed = _placed(card.get("units"))
    if not any(uid in spots for uid, _ in placed):
        return card
    cells, where, fresh = _arrange(placed, spots)
    out = dict(card)
    out["board"] = {**board, "cells": cells, "mine": True, "new": fresh}
    out["units"] = [_moved(u, where) for u in card.get("units") or []]
    if isinstance(card.get("lineups"), list):
        out["lineups"] = [_lineup(lu, spots) for lu in card["lineups"]]
    return out


def apply_saved(card: dict[str, Any] | None, lk: Any = None) -> dict[str, Any] | None:
    """``apply`` with the active store's save for the card's key; the levels past the board (compcard.level_ups: where
    each added unit stands) worked out again on the moved lineups."""
    store = _ACTIVE[0]
    if card is None or store is None or not card.get("key"):
        return card
    out = apply(card, store.get(card["key"]))
    if out is not card and lk is not None and "level_ups" in card:
        from .compcard import level_ups

        out["level_ups"] = level_ups(out, lk)
    return out

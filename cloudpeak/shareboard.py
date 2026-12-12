"""Read the board portion of a DataTFT S19 team-builder share link. Never follow the link."""

from __future__ import annotations

import re
import string
from itertools import combinations_with_replacement
from typing import Any
from urllib.parse import unquote

from .items import COMPONENTS, recipes
from .models import SetData

_ALPHABET = string.ascii_uppercase + string.ascii_lowercase
_LINK = re.compile(r"https://www\.datatft\.com/team-builder/([A-Za-z0-9*-]+)[|^][A-Za-z0-9|^*-]*s19")
_CELL = re.compile(r"([A-Zab])([A-Za-z]{2})(?:1([A-Za-z]{2})|2([A-Za-z]{4})|3([A-Za-z]{6}))?(?:\*3)?(?:-1)?")
_EXTRA = {"zC", "zD", "zE"}  # Auxiliary objects on some boards, never a member of the ranked roster.


def _number(pair: str) -> int:
    return _ALPHABET.index(pair[0]) * 52 + _ALPHABET.index(pair[1])


def _equipment(sd: SetData) -> dict[int, str]:
    # The ordinary item slots form the upper triangle of the eight-component recipe table.
    pairs = recipes(sd)
    codes = {n: pairs[key] for n, pair in enumerate(combinations_with_replacement(COMPONENTS[:8], 2), 73)
             if (key := tuple(sorted(pair))) in pairs}
    emblem = sd.item_by_id().get("TFT_Emblem_CHANGEME")
    if emblem and "天才纹章" == emblem.names.get("zh_cn"):
        codes[22] = emblem.id
    return codes


def parse_board(link: str, sd: SetData, heroes: dict[str, str], layout_id: str) -> dict[str, Any] | None:
    """Match every ranked champion exactly once. An unknown item drops the builds but keeps valid positions."""
    if sd.set_key != "19" or sd.channel != "latest" or not isinstance(link, str) or len(link) > 1024:
        return None
    match = _LINK.fullmatch(unquote(link))
    if not match or not heroes or len(heroes) != len(set(heroes.values())):
        return None
    board = match[1]
    codes = _equipment(sd)
    positions: dict[str, int] = {}
    equipment: dict[str, list[str]] = {}
    occupied = set()
    known = True
    cursor = 0
    while cursor < len(board):
        cell = _CELL.match(board, cursor)
        if not cell or cell[1] in occupied:
            return None
        occupied.add(cell[1])
        cursor = cell.end()
        gear = cell[3] or cell[4] or cell[5] or ""
        if cell[2] in _EXTRA and not gear:
            continue
        unit = heroes.get(str(917960 + _number(cell[2])))
        if not unit or unit in positions:
            return None
        positions[unit] = _ALPHABET.index(cell[1])
        if gear:
            slots = [_number(gear[i:i + 2]) for i in range(0, len(gear), 2)]
            if all(slot in codes for slot in slots):
                equipment[unit] = [codes[slot] for slot in slots]
            else:
                known = False
    if positions.keys() != set(heroes.values()):
        return None
    return {"layout_id": layout_id, "positions": positions, "equipment": equipment if known else {}}

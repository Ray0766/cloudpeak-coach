"""What a moment of the game calls for, beyond the blocks that are always on (the panel's ``situation`` block): which of
the situational blocks the page draws now, and what two of them say.

* ``aug_row``: the card's row of recommended augments, while an augment pick is still ahead (fewer than three picked,
  and not past 4-2: the three augment rounds of Set 19 are 2-1 / 3-2 / 4-2, ``augments.AUGMENT_STAGES``);
* ``carousel_soon``: the card's 选秀 box, in the round before a shared carousel and in it (game rule: the carousel is the
  fourth round of every stage from 2 on, and 1-1);
* ``ladder``: 羁绊天梯 - only once an augment that pays for active traits is picked or offered (``LADDER_AUGMENTS``:
  Set 19's 羁绊天梯 "登场2个非唯一羁绊后获得1个奖励。此后提高获得奖励所需的羁绊数" and 联合作战 "每有1个已激活的非唯一羁绊…"):
  the comps closest to my board that field the most non-unique traits, and how many I field now;
* ``offer_turn``: on the augment selection, per card the comp that would lead if it were taken (``panel`` scores the
  comps again with that card among the picks; the hold rule is not applied: the line says where the scores point).

Comps are named as text only (no 看卡 / 锁定 here: the page's controls name the target and its alternatives).
"""

from __future__ import annotations

from typing import Any, Sequence

from .augments import board_traits

# Augments that pay for the count of active non-unique traits (Set 19 set data, read 2026-11-29): 羁绊天梯, 联合作战.
LADDER_AUGMENTS = ("DA_TraitLadder", "DA_StandUnited")
LADDER_COMPS = 3  # comps listed
LADDER_POOL = 10  # of the comps closest to my board (in_play, best value first)
CAROUSEL_ROUND = 4  # the stage's round of the shared carousel, from stage 2 on (1-1 opens the game)
AUGMENTS_PER_GAME = 3
LAST_AUGMENT_STAGE = (4, 2)


def _stage(text: Any) -> tuple[int, int] | None:
    try:
        a, b = str(text).split("-")[:2]
        return int(a), int(b)
    except (ValueError, AttributeError):
        return None


def carousel_soon(stage: Any, phase: Any = None) -> bool:
    """In the shared carousel, or in the round before it (x-3, x-4 from stage 2; 1-1)."""
    if phase == "carousel":
        return True
    s = _stage(stage)
    if s is None:
        return False
    return s == (1, 1) or (s[0] >= 2 and s[1] in (CAROUSEL_ROUND - 1, CAROUSEL_ROUND))


def aug_row(picks: int, stage: Any) -> bool:
    """An augment pick is still ahead: fewer than three picked, and the stage (when known) not past 4-2."""
    s = _stage(stage)
    return picks < AUGMENTS_PER_GAME and (s is None or s <= LAST_AUGMENT_STAGE)


def _active(units: Sequence[str], setdata: Any) -> list[dict[str, Any]]:
    """The active non-unique traits of a board of ``units`` (``home.board_traits``), highest tier first."""
    traits = {t.id: t for t in setdata.traits}
    out = []
    for tid, t in board_traits([{"id": u} for u in units], setdata).items():
        tr = traits.get(tid)
        if t["tier"] >= 1 and tr is not None and tr.breakpoints != [1]:
            out.append({"id": tid, "name": tr.name("zh_cn"), "count": t["count"]})
    out.sort(key=lambda x: -x["count"])
    return out


def ladder(play: Sequence[dict[str, Any]], board: Sequence[dict[str, Any]] | None, picked: Sequence[str], offered: Sequence[str],
           setdata: Any) -> dict[str, Any] | None:
    """``{augment, picked, mine, mine_names, comps: [{key, name, count, names}]}`` when one of ``LADDER_AUGMENTS`` is
    picked or among ``offered``, else None. ``play``: ``panel.in_play`` of the scored comps, best value first."""
    hit = next((a for a in LADDER_AUGMENTS if a in picked), None) or next((a for a in LADDER_AUGMENTS if a in offered), None)
    if hit is None:
        return None
    augs = setdata.augment_by_id()
    mine = _active([u["id"] for u in board or [] if isinstance(u, dict) and u.get("id")], setdata)
    rows = []
    for rank, x in enumerate(play[:LADDER_POOL]):
        act = _active([u["id"] for u in x["comp"].get("units") or []], setdata)
        rows.append((-len(act), rank, {"key": x["comp"]["key"], "name": x["comp"].get("name"), "count": len(act),
                                       "names": [a["name"] for a in act]}))
    rows.sort(key=lambda r: r[:2])
    return {"augment": augs[hit].name() if hit in augs else hit, "picked": hit in picked, "mine": len(mine),
            "mine_names": [a["name"] for a in mine], "comps": [r[2] for r in rows[:LADDER_COMPS]]}

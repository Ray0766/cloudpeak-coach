"""How each comp fits my game now (the panel's ``fit`` block, ``state.fit``): the comps table opened in a game marks the
target and its alternatives and the card opened from it says 这局：场上 a/b · 装备合 a/b · 用得上「X」 from it. (The
round-1 in-game search read every comp from an /api/catalog route; the comps table reads /api/home, so it is gone.)

* ``fit_view`` (every build): per scored comp (``comps.score_all``) its rank, my units of it on the
  board / maybe on the bench, my completed items its holders take, the augments / emblems it uses, and the augment it
  needs (``comps.score_all`` ``needs``). TFT Academy comps are not scored: their row says how many of their units I
  hold, from the same holdings.

No score is shown on the page (``docs/reference.md``: 全屏版 shows no internal numbers); ``rank`` only orders the list.
"""

from __future__ import annotations

from typing import Any, Sequence

from .comps import Lookup
from .models import SetData, Sheets


def _augment_tags(bd: dict[str, Any]) -> list[str]:
    """The picked augments a comp's score counts (its ``augments`` term, parts with points): "海克斯「X」"."""
    rows = (bd.get("augments") or {}).get("augments") or []
    return [f"海克斯「{r['name']}」" for r in rows if r.get("points")]


def _emblem_tags(bd: dict[str, Any]) -> list[str]:
    rows = (bd.get("emblems") or {}).get("emblems") or []
    return [("纹章 " if r.get("status") == "held" else "可合 ") + str(r.get("name")) for r in rows if r.get("points")]


def fit_view(scored: Sequence[dict[str, Any]], held: Any, sheets: Sheets | None, setdata: SetData | Lookup | None = None) -> dict[str, Any]:
    """``{key: {rank, on, maybe, of, items: [matched, held] | None, uses: [tag], needs: [augment id], playable}}`` for
    every scored comp (``rank`` 1 = the best score), plus each TFT Academy comp of ``sheets`` (``academy:<id>``: ``on`` /
    ``maybe`` / ``of`` only). ``items``: completed items its holders take of those I hold (the 装备合 a/b of the
    alternatives); ``uses``: the picked augments and emblems its score counts; ``playable``: False when it is
    clustered on an augment I have not picked."""
    out: dict[str, Any] = {}
    for rank, x in enumerate(scored, start=1):
        c, bd = x["comp"], x.get("breakdown") or {}
        owned = (bd.get("coverage") or {}).get("owned") or []
        it = bd.get("items") or {}
        out[c["key"]] = {
            "rank": rank,
            "on": sum(1 for o in owned if o.get("where") == "board"),
            "maybe": sum(1 for o in owned if o.get("where") != "board"),
            "of": len(c.get("units") or []),
            "items": [it.get("matched"), it.get("held")] if it.get("held") else None,
            "uses": _augment_tags(bd) + _emblem_tags(bd),
            "needs": list(x.get("needs") or []),
            "playable": not x.get("needs"),
        }
    if sheets is not None and held is not None:
        for comp in sheets.comps:
            ids = {u.id for u in comp.units}
            out["academy:" + comp.id] = {
                "rank": None, "on": sum(1 for u in ids if held.on_board(u)), "maybe": sum(1 for u in ids if held.maybe(u)),
                "of": len(ids), "items": None, "uses": [], "needs": [], "playable": True,
            }
    return out

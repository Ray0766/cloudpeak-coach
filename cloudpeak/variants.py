"""Distinct statistical boards for browsing, without changing the coach's candidate list.

The list on the home page groups similar comps and uses Blitz for a linked MetaTFT
cluster. A link can still differ by several champions. Compare the original rosters:
an optional item holder in MetaTFT's builds alone does not make a different board.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .blitz import METATFT_LINK_MIN
from .comps import Lookup, _from_blitz, as_candidate, pick_main_carry, unit_item_fits
from .models import SetData

if TYPE_CHECKING:
    from .panel import PanelInput


def _roster(row: dict[str, Any]) -> frozenset[str]:
    ids = (u.get("id") if isinstance(u, dict) else u for u in row.get("units") or [])
    return frozenset(uid for uid in ids if isinstance(uid, str) and uid)


def variant_rows(setdata: SetData, bundle: dict[str, Any] | None, blitz: dict[str, Any] | None,
                 comps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Additional rows for home.stat_comps, each with its own statistics and original card key."""
    from .home import TIER_ORDER, blitz_row, metatft_tiered

    raw = {f"{source}:{c['id']}": c for source, doc in (("blitz", blitz), ("metatft", bundle))
           for c in (doc or {}).get("comps") or [] if isinstance(c, dict) and c.get("id") and c.get("units")}
    boards = {key: _roster(c) for key, c in raw.items()}
    seen = {boards.get(c["key"], _roster(c)) for c in comps}
    owners = {row["key"]: c["key"] for c in comps for row in [c, *c.get("variants", [])]}
    rated = [row for c in comps for row in [c, *c.get("variants", [])] if row.get("source") == "blitz"]

    # A cluster can have several links. Use the best overlap on the current rosters:
    # the saved overlap may come from the previous refresh of the other source.
    links: dict[str, tuple[float, str]] = {}
    for key, c in raw.items():
        if key not in owners or not isinstance(c.get("metatft"), dict):
            continue
        mid = f"metatft:{c['metatft'].get('id')}"
        if mid not in boards or mid in owners or not boards[mid]:
            continue
        overlap = len(boards[mid] & boards[key]) / max(len(boards[mid]), len(boards[key]))
        if overlap >= METATFT_LINK_MIN and (mid not in links or overlap > links[mid][0]):
            links[mid] = (overlap, owners[key])
    owners.update({key: head for key, (_, head) in links.items()})

    lk = Lookup(setdata)
    played = unit_item_fits((bundle or {}).get("unit_items"))
    rows, meta = [], []
    for key, c in raw.items():
        board = boards[key]
        if not board or board in seen or not board.issubset(lk.champs):
            continue
        if key.startswith("blitz:"):
            link = c.get("metatft")
            linked = raw.get(f"metatft:{link.get('id')}") if isinstance(link, dict) else None
            cand = _from_blitz(c, linked, lk)
            cand["main_carry"] = pick_main_carry(cand, played, lk)
            row = blitz_row(cand, c, lk)
            if not row or row["avg_place"] is None or not row["games"]:
                continue
            rows.append(row)
        else:
            if not isinstance(c.get("avg_place"), (int, float)) or not c.get("games"):
                continue
            cand = as_candidate(c, lk)
            cand["main_carry"] = pick_main_carry(cand, played, lk)
            meta.append(cand)
        seen.add(board)
    # The same pre-merge Blitz population defines the inferred tiers on both lists.
    rows.extend(metatft_tiered(meta, rated, lk))
    for row in rows:
        row.update(variant_of=owners.get(row["key"]), variants=[])
    return sorted(rows, key=lambda r: (TIER_ORDER.get(r["tier"] or "", 9), r["avg_place"], r["name"]))


def variant_card(inp: PanelInput, key: str, cands: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Keep an explicitly requested MetaTFT board even if Blitz has a namesake."""
    from .panel import _same_name, card_for

    if key.startswith("metatft:"):
        target = next((c for c in cands if c["key"] == key), None)
        if target:
            name = _same_name(target.get("name"))
            cands = [c for c in cands if c.get("source") != "blitz" or _same_name(c.get("name")) != name]
    return card_for(inp, key, cands)

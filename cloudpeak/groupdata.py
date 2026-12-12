"""合奏 in the data hub. OP.GG rates a group at a breakpoint, not the suggested board."""

from __future__ import annotations

from typing import Any

from . import collab
from .compcard import _traits
from .comps import Lookup
from .models import SetData


def group_rows(setdata: SetData, bundle: dict[str, Any] | None,
               groups: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Build cards' list rows from a single collab.group_list and MetaTFT snapshot."""
    from .home import _unit

    if not groups or str(groups.get("set_key")) != str(setdata.set_key):
        return []
    lk = Lookup(setdata)
    holders = set(groups.get("holders") or [])
    if groups.get("trait") not in lk.traits or not holders.issubset(lk.champs):
        return []
    table = (bundle or {}).get("unit_items")
    rows = []
    for g in groups.get("groups") or []:
        if not g.get("units") or any(u not in lk.champs for u in g["units"]):
            continue
        plan = collab.plan(g, groups, table if isinstance(table, dict) else None, lk)
        key = f"collab:{g['no']}"
        names = " · ".join(lk.unit_name(u) for u in plan["members"])
        members = sorted(set(g["units"]) - holders, key=lambda u: (lk.cost(u), lk.unit_name(u)))
        # Use the card's trait count: the current group's members gain 合奏 only in this group.
        traits = []
        for t in _traits(plan["units"], None, lk, plan["extra_traits"]):
            traits.append({"id": t["id"], "name": t["name"], "count": t["count"], "tier": t["tier"],
                           "unique": lk.traits[t["id"]].breakpoints == [1]})
        # The combined 'active' bucket and its share are not a 3/5 breakpoint sample or a comp pick rate.
        views = {k: {field: v.get(field) for field in ("boards", "avg", "top4", "win", "grade")}
                 for k, v in (g.get("views") or {}).items() if k in ("tier1", "tier2")}
        pick = plan["view"]
        stats = views.get(pick["view"], {})
        rows.append({
            "key": key, "card": key, "ids": [key], "name": f"合奏 #{g['no']} · {names}", "source": "opgg",
            "no": g["no"], "members": [_unit(lk, u) for u in members], "views": views,
            "label": pick["label"], "thin": not stats or pick["thin"],
            "tier": stats.get("grade") or None, "avg_place": stats.get("avg"), "games": stats.get("boards"),
            "top4": stats.get("top4"), "win": stats.get("win"), "pick": None,
            "units": [_unit(lk, u) for u in plan["units"]], "traits": traits,
            "carry": _unit(lk, plan["carries"][0]) if plan["carries"] else None,
            "levelling": "", "variants": [], "emblem": None,
        })
    return rows

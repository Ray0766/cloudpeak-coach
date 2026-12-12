"""Static data for the manual team planner. No active match, saved plan or player data."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from .collab import STAR_TRAITS
from .models import SetData
from .pool import PLANNER_EMPTY, PLANNER_PREFIX, PLANNER_SLOTS


def planner_payload(setdata: SetData) -> dict[str, Any]:
    """Shop units, their native traits and the same team-code format as pool.planner_info.

    A missing breakpoint is unknown. A trait's reverse unit list also includes conditional
    members (e.g. 娑娜's guest bands), so count only the traits listed on the unit itself.
    """
    key = str(setdata.set_key)
    champs = [c for c in setdata.shop_champions() if isinstance(c.cost, int) and c.cost > 0]
    names = Counter(c.name() for c in champs)
    used = {tid for c in champs for tid in c.traits}
    by_id = setdata.trait_by_id()
    traits = []
    for tid in sorted(used):
        tr = by_id.get(tid)
        steps = sorted({n for n in tr.breakpoints if type(n) is int and n > 0}) if tr else []
        traits.append({"id": tid, "name": tr.name() if tr else tid, "steps": steps,
                       "stars": tid in STAR_TRAITS.get(key, ())})

    units = []
    for c in sorted(champs, key=lambda u: (u.cost, u.name(), u.id)):
        # Two variants of 阿卡丽 share a display name but have different traits and planner codes.
        tag = next((by_id[t].name() for t in c.traits if t in by_id), c.id)
        label = c.name() if names[c.name()] == 1 else f"{c.name()} · {tag}"
        raw = c.planner_code or ""
        code = raw.lower().zfill(3) if re.fullmatch("[0-9a-fA-F]{1,3}", raw) else None
        units.append({"id": c.id, "name": c.name(), "label": label, "cost": c.cost, "traits": list(dict.fromkeys(c.traits)),
                      "front": any(role in (c.role or "") for role in ("Tank", "Fighter")), "unlock": c.unlockable,
                      "code": code if code != PLANNER_EMPTY else None})
    return {"set_key": key, "patch": setdata.patch, "units": units, "traits": traits,
            "code": {"prefix": PLANNER_PREFIX, "slots": PLANNER_SLOTS, "empty": PLANNER_EMPTY, "suffix": f"TFTSet{key}"}}

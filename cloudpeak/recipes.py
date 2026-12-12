"""The recipe book for the manual bag. Inventory stays in the browser."""

import re
from typing import Any

from .items import COMPONENTS, emblem_trait, recipes
from .models import SetData, pick_name


def recipe_payload(setdata: SetData) -> dict[str, Any]:
    """Use the coach's one result per unordered pair, including doubles and emblems."""
    items = setdata.item_by_id()
    parts = {i.id: i for i in setdata.items if i.kind == "component"}
    # Keep the familiar shop order and include any new components from the current set.
    order = {key: n for n, key in enumerate(dict.fromkeys((*COMPONENTS, *parts)))}
    rows = []
    used = set()
    for pair, item_id in recipes(setdata).items():
        if not all(p in parts for p in pair):
            continue  # Incomplete data or an upgrade of a finished item.
        item = items[item_id]
        used.update(pair)
        rows.append({
            "id": item.id,
            "name": item.name(),
            "parts": sorted(pair, key=order.__getitem__),
            "kind": item.kind,
            # The lookup can leave untranslated tooltip keys after the item text.
            "desc": re.sub(r"\{[A-Za-z0-9_.-]+\}", "", pick_name(item.desc)).strip(),
            "trait": emblem_trait(item.id, setdata) if item.kind == "emblem" else None,
        })
    rows.sort(key=lambda row: tuple(order[p] for p in row["parts"]))
    return {
        "components": [{"id": key, "name": parts[key].name()} for key in order if key in used],
        "recipes": rows,
    }

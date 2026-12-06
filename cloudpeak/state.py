"""Build the JSON the panel renders. Pure functions: no I/O, no globals.

The cards built here carry only static information: the synced set data (official name /
description) and the sheets (notes, rating, paired comps); the live input is WHICH augments are
on screen. Options are always listed in screen order (left to right) - never re-ordered by
rating. The live monitor then merges, by slot, the scores of ``augments.augments_state`` onto
the cards of the selection they were computed for (``panel.decorate_offer_cards``: stage letter,
fit-adjusted total, rank, the pick mark, per-card reroll advice and rerolls left), so a card
does show a recommendation - next to the facts, not instead of them.

Panel state (``build_state``)::

    {
      "ts": float,
      "set": {"key", "name", "patch", "channel", "sheets_updated", "sheets_status", "sheets_sources"},
      "capture": {...status dict supplied by the live loop...},
      "offer": null | {"seq": int, "since": float, "options": [card, ...]},
      "last_offer": null | {"seq": int, "closed_at": float, "options": [card, ...]},
      "plan": [comp_id, ...]          # used only to order the comp sheet
    }

    card = {
      "slot": int, "recognized": bool, "ocr_text": str, "score": float,
      "id": str, "name": str, "name_alt": str, "tier": str|null, "desc": str, "icon": str|null,
      "alternatives": [{"id", "name"}],
      "note": null | {"rating", "stages": {stage: rating}, "summary", "tags", "note", "source"},
      "comps": [{"id", "name", "tier"}]
    }

Sheets payload (``sheets_payload``)::

    {
      "set": {...as above...}, "meta": {...},
      "comps": [{"id", "name", "tier", "style", "difficulty", "tempo", "when", "notes", "source",
                 "traits": [str],
                 "units": [{"id", "name", "cost", "role", "star", "icon", "items": [{"id", "name", "icon"}]}],
                 "early": [{"id", "name", "cost", "icon"}],
                 "augments": [{"id", "name", "tier"}]}],
      "augments": [{"id", "name", "name_alt", "tier", "desc", "note": null | {...}}]
    }
"""

from __future__ import annotations

from typing import Any, Sequence

from .models import AugmentMatch, AugmentNote, Comp, Offer, SetData, Sheets, pick_name


def _alt_locale(locales: Sequence[str]) -> str | None:
    return locales[1] if len(locales) > 1 else None


def set_info(setdata: SetData, sheets: Sheets) -> dict[str, Any]:
    return {
        "key": setdata.set_key,
        "name": setdata.set_name,
        "patch": setdata.patch,
        "channel": setdata.channel,
        "sheets_updated": str(sheets.meta.get("updated", "")),
        "sheets_status": str(sheets.meta.get("status", "")),
        "sheets_sources": [str(s) for s in (sheets.meta.get("sources") or []) if s],
    }


def _note_dict(note: AugmentNote | None) -> dict[str, Any] | None:
    if note is None:
        return None
    return {
        "rating": note.rating,
        "stages": dict(note.stages),
        "summary": note.summary,
        "tags": list(note.tags),
        "note": note.note,
        "source": note.source,
    }


def comps_for_augment(augment_id: str, sheets: Sheets) -> list[Comp]:
    """Comps statically paired with an augment: named in its note, or listing it themselves."""
    by_id = sheets.comp_by_id()
    out: list[Comp] = []
    note = sheets.augment_notes.get(augment_id)
    if note:
        for cid in note.comps:
            comp = by_id.get(cid)
            if comp and comp not in out:
                out.append(comp)
    for comp in sheets.comps:
        if augment_id in comp.augments and comp not in out:
            out.append(comp)
    return out


def augment_card(
    slot: int,
    match: AugmentMatch,
    setdata: SetData,
    sheets: Sheets,
    locales: Sequence[str],
) -> dict[str, Any]:
    locale = locales[0] if locales else "zh_cn"
    alt = _alt_locale(locales)
    augs = setdata.augment_by_id()
    aug = augs.get(match.augment_id) if match.augment_id else None
    if aug is None:
        return {
            "slot": slot,
            "recognized": False,
            "ocr_text": match.ocr_text,
            "score": match.score,
            "id": "",
            "name": match.ocr_text,
            "name_alt": "",
            "tier": None,
            "desc": "",
            "icon": None,
            "alternatives": [],
            "note": None,
            "comps": [],
        }
    comps = comps_for_augment(aug.id, sheets)
    return {
        "slot": slot,
        "recognized": True,
        "ocr_text": match.ocr_text,
        "score": match.score,
        "id": aug.id,
        "name": aug.name(locale),
        "name_alt": (aug.names.get(alt, "") if alt else ""),
        "tier": aug.tier,
        "desc": pick_name(aug.desc, locale),
        "icon": aug.icon,
        "alternatives": [
            {"id": a, "name": augs[a].name(locale)} for a in match.alternatives if a in augs
        ],
        "note": _note_dict(sheets.augment_notes.get(aug.id)),
        "comps": [{"id": c.id, "name": c.name, "tier": c.tier} for c in comps],
    }


def offer_cards(
    offer: Offer, setdata: SetData, sheets: Sheets, locales: Sequence[str]
) -> list[dict[str, Any]]:
    return [augment_card(i, m, setdata, sheets, locales) for i, m in enumerate(offer.options)]


def build_state(
    *,
    ts: float,
    capture: dict[str, Any],
    active: Offer | None,
    active_seq: int,
    active_since: float | None,
    last_closed: Offer | None,
    last_closed_at: float | None,
    last_closed_seq: int = 0,
    setdata: SetData,
    sheets: Sheets,
    plan: Sequence[str],
    locales: Sequence[str],
) -> dict[str, Any]:
    offer = None
    if active is not None:
        offer = {
            "seq": active_seq,
            "since": active_since,
            "options": offer_cards(active, setdata, sheets, locales),
        }
    last = None
    if last_closed is not None:
        last = {
            "seq": last_closed_seq,
            "closed_at": last_closed_at,
            "options": offer_cards(last_closed, setdata, sheets, locales),
        }
    return {
        "ts": ts,
        "set": set_info(setdata, sheets),
        "capture": dict(capture),
        "offer": offer,
        "last_offer": last,
        "plan": list(plan),
    }


def sheets_payload(setdata: SetData, sheets: Sheets, locales: Sequence[str]) -> dict[str, Any]:
    locale = locales[0] if locales else "zh_cn"
    alt = _alt_locale(locales)
    champs = setdata.champion_by_id()
    items = setdata.item_by_id()
    augs = setdata.augment_by_id()

    def unit(cid: str) -> dict[str, Any]:
        champ = champs.get(cid)
        return {
            "id": cid,
            "name": champ.name(locale) if champ else cid,
            "cost": champ.cost if champ else None,
            "icon": champ.icon if champ else None,
        }

    def item(iid: str) -> dict[str, Any]:
        it = items.get(iid)
        return {"id": iid, "name": it.name(locale) if it else iid, "icon": it.icon if it else None}

    def aug_ref(aid: str) -> dict[str, Any]:
        aug = augs.get(aid)
        return {"id": aid, "name": aug.name(locale) if aug else aid, "tier": aug.tier if aug else None}

    comps = []
    for comp in sheets.comps:
        comps.append(
            {
                "id": comp.id,
                "name": comp.name,
                "tier": comp.tier,
                "style": comp.style,
                "difficulty": comp.difficulty,
                "tempo": comp.tempo,
                "when": comp.when,
                "notes": comp.notes,
                "source": comp.source,
                "traits": list(comp.traits),
                "units": [
                    {**unit(u.id), "role": u.role, "star": u.star, "items": [item(i) for i in u.items]}
                    for u in comp.units
                ],
                "early": [unit(cid) for cid in comp.early],
                "augments": [aug_ref(a) for a in comp.augments],
            }
        )
    augments = []
    for aug in setdata.augments:
        augments.append(
            {
                "id": aug.id,
                "name": aug.name(locale),
                "name_alt": (aug.names.get(alt, "") if alt else ""),
                "tier": aug.tier,
                "desc": pick_name(aug.desc, locale),
                "note": _note_dict(sheets.augment_notes.get(aug.id)),
            }
        )
    # refetch: how the player gets the expert lists when there are none (the comps table says it), as the run he is in
    # can do it: the command from source, the tray's 重新取数据 in the packaged app
    from .config import APP_REFETCH, for_player

    return {"set": set_info(setdata, sheets), "meta": dict(sheets.meta), "comps": comps, "augments": augments,
            "refetch": for_player("python -m cloudpeak sheets import", APP_REFETCH)}

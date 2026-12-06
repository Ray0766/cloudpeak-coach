"""Import expert tier lists for the pre-game sheets (run before queueing).

Source: TFT Academy's public tier-list JSON (hand-curated by its authors; the
same data its website renders). One request per list, results are written as
YAML under data/ext/academy/<set>/ (not in git) for personal use; the hand-kept
sheets in data/sheets/<set>/ are never written. Augment *statistics* (win rate, average
placement) are not imported - only the authors' letter grades: the overall
letter and one per offer stage (2-1 / 3-2 / 4-2).

:func:`refresh_academy` re-imports in the background once the last check is
older than a few hours (the lists change during PBE and after each patch).
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from .config import DATA_DIR
from .models import RATINGS, AugmentNote, Comp, CompUnit, SetData, Sheets
from .setdata import SyncError, fetch_json

ACADEMY_AUGMENTS = "https://tftacademy.com/api/tierlist/augments?set={set}"
ACADEMY_COMPS = "https://tftacademy.com/api/tierlist/comps?set={set}"
TIER_NAMES = {1: "silver", 2: "gold", 3: "prismatic"}
DIFFICULTY = {"EASY": 1, "MEDIUM": 2, "HARD": 3}
STAGE_ORDER = ("2-1", "3-2", "4-2")
STATE_DIR = DATA_DIR / "ext" / "academy"  # when the lists were last checked (not in git)

Fetch = Callable[[str], Any]
Log = Callable[[str], None]


class Resolver:
    """Map ids used by a guide site onto the ids in the synced set data."""

    def __init__(self, setdata: SetData) -> None:
        from .stats import unit_alias_map

        self.champs: dict[str, str] = {c.id: c.id for c in setdata.champions}
        # the same map the boards and the log use: shop units' asset names, then the hand-written
        # stats.EXTRA_UNIT_ALIASES (Seraphine's later forms), then unlockables' and summons' names
        for alias, target in unit_alias_map(setdata).items():
            self.champs.setdefault(alias, target)
        self.augs = {a.id for a in setdata.augments}
        self.items = {i.id for i in setdata.items}
        self.set_key = setdata.set_key

    def champion(self, cid: str) -> str | None:
        return self.champs.get(cid)

    def item(self, iid: str) -> str | None:
        return iid if iid in self.items else None

    def augment(self, aid: str) -> str | None:
        """Exact id, else the same name with / without the set prefix (ids get renamed between patches)."""
        if aid in self.augs:
            return aid
        prefix = f"DA_{self.set_key}_"
        candidates = []
        if aid.startswith(prefix):
            candidates.append("DA_" + aid[len(prefix):])
        elif aid.startswith("DA_"):
            candidates.append(prefix + aid[3:])
        for cand in candidates:
            if cand in self.augs:
                return cand
        return None


def _style_zh(style: str) -> str:
    text = re.sub(r"\bFast\s*(\d+)\b", r"速\1", style or "")
    text = re.sub(r"\b(\d)-Cost Reroll\b", r"\1 费赌", text)
    return text.strip()


def _slug(raw: str, set_key: str) -> str:
    slug = re.sub(rf"^set-{set_key}-", "", (raw or "").strip().lower())
    slug = re.sub(r"[^a-z0-9]+", "_", slug).strip("_")
    return slug


def _latest(values: list[str]) -> str:
    stamps = sorted(v for v in values if isinstance(v, str) and v)
    return stamps[-1][:10] if stamps else ""


def academy_augment_notes(doc: Any, resolver: Resolver, log: Log) -> tuple[dict[str, AugmentNote], str]:
    lists = doc.get("augments_tierlists") if isinstance(doc, dict) else None
    if not isinstance(lists, list):
        raise SyncError("TFT Academy 海克斯榜结构不符合预期")
    overall: dict[str, str] = {}
    by_stage: dict[str, dict[str, str]] = {}
    unknown: set[str] = set()
    for tierlist in lists:
        if not isinstance(tierlist, dict) or not isinstance(tierlist.get("tier"), dict):
            continue
        stage = str(tierlist.get("stage") or "")
        for letter, ids in tierlist["tier"].items():
            rating = str(letter).upper()
            if rating not in RATINGS or not isinstance(ids, list):
                continue
            for raw in ids:
                aid = resolver.augment(str(raw))
                if aid is None:
                    unknown.add(str(raw))
                    continue
                if stage == "All":
                    overall[aid] = rating
                else:
                    by_stage.setdefault(aid, {})[stage] = rating
    notes: dict[str, AugmentNote] = {}
    order = {s: i for i, s in enumerate(STAGE_ORDER)}
    for aid in list(overall) + [a for a in by_stage if a not in overall]:
        stages = by_stage.get(aid, {})
        notes[aid] = AugmentNote(
            rating=overall.get(aid, "?"),
            stages={s: stages[s] for s in sorted(stages, key=lambda s: (order.get(s, len(order)), s))},
            source="draft",
        )
    if unknown:
        log(f"  {len(unknown)} 个海克斯 id 在静态数据里找不到，已跳过：{', '.join(sorted(unknown)[:8])}")
    updated = _latest([str(t.get("updated", "")) for t in lists if isinstance(t, dict)])
    return notes, updated


def _traits_of(units: list[str], setdata: SetData) -> list[str]:
    champs, traits = setdata.champion_by_id(), setdata.trait_by_id()
    counts: Counter[str] = Counter()
    for cid in units:
        champ = champs.get(cid)
        if champ:
            counts.update(champ.traits)
    out = []
    for tid, n in counts.most_common():
        if n < 2:
            continue
        trait = traits.get(tid)
        out.append(f"{n} {trait.name() if trait else tid}")
    return out


def academy_comps(doc: Any, resolver: Resolver, setdata: SetData, log: Log) -> tuple[list[Comp], str]:
    guides = doc.get("guides") if isinstance(doc, dict) else None
    if not isinstance(guides, list):
        raise SyncError("TFT Academy 阵容榜结构不符合预期")
    champs = setdata.champion_by_id()
    comps: list[Comp] = []
    seen: set[str] = set()
    dropped: set[str] = set()
    for guide in guides:
        if not isinstance(guide, dict) or guide.get("isPublic") is False:
            continue
        cid = _slug(str(guide.get("compSlug") or guide.get("title") or ""), resolver.set_key)
        if not cid or cid in seen:
            continue
        seen.add(cid)
        main_raw = (guide.get("mainChampion") or {}).get("apiName") if isinstance(guide.get("mainChampion"), dict) else None
        main = resolver.champion(str(main_raw)) if main_raw else None
        units: list[CompUnit] = []
        for entry in guide.get("finalComp") or []:
            if not isinstance(entry, dict):
                continue
            uid = resolver.champion(str(entry.get("apiName")))
            if uid is None:
                dropped.add(str(entry.get("apiName")))
                continue
            stars = entry.get("stars")
            units.append(
                CompUnit(
                    id=uid,
                    role="carry" if uid == main else "",
                    items=[i for i in (resolver.item(str(x)) for x in entry.get("items") or []) if i],
                    star=stars if isinstance(stars, int) and stars > 1 else None,
                )
            )
        if not units:
            continue
        early = [u for u in (resolver.champion(str(e.get("apiName"))) for e in guide.get("earlyComp") or [] if isinstance(e, dict)) if u]
        augments = []
        for entry in guide.get("augments") or []:
            if isinstance(entry, dict) and not entry.get("disabled"):
                aid = resolver.augment(str(entry.get("apiName")))
                if aid and aid not in augments:
                    augments.append(aid)
        tier = str(guide.get("tier") or "?").upper()
        notes: list[str] = []
        if tier == "X":
            notes.append("TFT Academy 标为情境阵容（X）。")
        tip = str(guide.get("augmentsTip") or "").strip()
        if tip:
            notes.append(tip)
        cap = [champs[u].name() for u in (resolver.champion(str(e.get("apiName"))) for e in guide.get("maxCap") or [] if isinstance(e, dict)) if u in champs]
        if cap:
            notes.append("封顶可加：" + "、".join(cap))
        tempo = [
            f"{t.get('stage')}：{str(t.get('tip')).strip()}"
            for t in guide.get("tips") or []
            if isinstance(t, dict) and str(t.get("tip") or "").strip()
        ]
        title = str(guide.get("title") or cid)
        main_name = champs[main].name() if main in champs else ""
        comps.append(
            Comp(
                id=cid,
                name=f"{main_name} · {title}" if main_name else title,
                tier=tier if tier in RATINGS else "?",
                style=_style_zh(str(guide.get("style") or "")),
                units=units,
                early=early,
                traits=_traits_of([u.id for u in units], setdata),
                augments=augments,
                tempo="\n".join(tempo),
                notes="\n".join(notes),
                difficulty=DIFFICULTY.get(str(guide.get("difficulty") or "").upper()),
                source="draft",
            )
        )
    if dropped:
        log(f"  {len(dropped)} 个棋子 id 在静态数据里找不到（多为召唤物），已从阵容里略去：{', '.join(sorted(dropped)[:6])}")
    updated = _latest([str(g.get("updated", "")) for g in guides if isinstance(g, dict)])
    return comps, updated


def academy_draft(setdata: SetData, fetch: Fetch = fetch_json, log: Log = print) -> Sheets:
    """Fetch TFT Academy's lists for the set and return them as a draft :class:`Sheets`."""
    resolver = Resolver(setdata)
    aug_url = ACADEMY_AUGMENTS.format(set=setdata.set_key)
    comp_url = ACADEMY_COMPS.format(set=setdata.set_key)
    log(f"  下载 {aug_url}")
    notes, aug_updated = academy_augment_notes(fetch(aug_url), resolver, log)
    log(f"  下载 {comp_url}")
    comps, comp_updated = academy_comps(fetch(comp_url), resolver, setdata, log)
    rated = sum(1 for n in notes.values() if n.rating != "?")
    status = f"TFT Academy 专家梯度：阵容 {len(comps)} 套，海克斯评级 {rated} 个"
    if rated == 0:
        status += "（本赛季海克斯暂无专家评级）"
    if setdata.channel == "pbe":
        status += "；PBE 期间内容变动大"
    meta: dict[str, Any] = {
        "set": setdata.set_key,
        "patch": setdata.patch,
        "updated": time.strftime("%Y-%m-%d"),
        "status": status,
        "academy_updated": max(aug_updated, comp_updated),
        "sources": [aug_url, comp_url],
    }
    return Sheets(set_key=setdata.set_key, meta=meta, augment_notes=notes, comps=comps)


# ------------------------------------------------------------ re-import


def _content(sheets: Sheets) -> tuple:
    return (sheets.augment_notes, sheets.comps)


def import_academy(
    setdata: SetData, directory: Path | None = None, fetch: Fetch = fetch_json, log: Log = print, *, imported: Path | None = None
) -> dict[str, Any]:
    """Fetch TFT Academy's lists and store them as fetched in ``imported`` (default
    data/ext/academy/<set>/, not in git). The hand-kept sheets (``directory``, default
    data/sheets/<set>/) are only read: the result's ``sheets`` is what ``sheets.load_sheets`` gives
    from now on, the lists merged over them with ``source: user`` entries kept.

    The stored lists are rewritten (after a backup next to them) only when a note or a comp of the
    lists changed, so a periodic refresh does not pile up identical backups. Raises
    :class:`SyncError` when the download fails and ``ValueError`` when the hand-kept sheets do not
    parse; nothing is written then.
    """
    from .config import imported_sheets_dir, sheets_dir
    from .sheets import backup_sheets, merge_sheets, read_sheets, save_sheets

    set_key = setdata.set_key
    hand_dir = Path(directory) if directory is not None else sheets_dir(set_key)
    out_dir = Path(imported) if imported is not None else imported_sheets_dir(set_key)
    hand = read_sheets(set_key, hand_dir)
    draft = academy_draft(setdata, fetch=fetch, log=log)
    try:
        stored = _content(read_sheets(set_key, out_dir))
    except ValueError:  # a damaged copy of the lists is replaced
        stored = None
    if stored and stored[1] and not draft.comps:
        # an empty answer (a site hiccup, a set it no longer lists) must not wipe the stored lists
        raise SyncError(f"TFT Academy 返回的阵容榜是空的，保留上一次的 {len(stored[1])} 套")
    changed = stored != _content(draft)
    backup = None
    if changed:
        backup = backup_sheets(set_key, out_dir)
        save_sheets(draft, out_dir)
    merged = merge_sheets(hand, draft)
    return {
        "changed": changed,
        "backup": backup,
        "path": out_dir,
        "sheets": merged,
        "rated": sum(1 for n in merged.augment_notes.values() if n.rating != "?"),
        "staged": sum(1 for n in merged.augment_notes.values() if n.stages),
        "comps": len(merged.comps),
        "academy_updated": draft.meta.get("academy_updated", ""),
    }


def _state_path(set_key: str, state_dir: Path | None) -> Path:
    return (Path(state_dir) if state_dir is not None else STATE_DIR) / f"state-{set_key}.json"


def last_checked(set_key: str, state_dir: Path | None = None) -> float:
    try:
        value = json.loads(_state_path(set_key, state_dir).read_text(encoding="utf-8")).get("checked_at")
        return float(value)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0


def mark_checked(set_key: str, result: dict[str, Any], state_dir: Path | None = None, now: float | None = None) -> None:
    from .extstats import atomic_write_json

    atomic_write_json(
        _state_path(set_key, state_dir),
        {
            "checked_at": time.time() if now is None else now,
            "changed": bool(result.get("changed")),
            "academy_updated": result.get("academy_updated", ""),
        },
    )


def refresh_academy(
    setdata: SetData,
    max_age_s: float,
    *,
    directory: Path | None = None,
    imported: Path | None = None,
    state_dir: Path | None = None,
    fetch: Fetch = fetch_json,
    log: Log = print,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Re-import when the last successful check is older than ``max_age_s``; None when still fresh.

    A failed attempt is not recorded, so the caller's next check retries it; the lists on disk
    stay as they were.
    """
    now = time.time() if now is None else now
    if now - last_checked(setdata.set_key, state_dir) < max_age_s:
        return None
    result = import_academy(setdata, directory, fetch=fetch, log=log, imported=imported)
    mark_checked(setdata.set_key, result, state_dir, now)
    return result

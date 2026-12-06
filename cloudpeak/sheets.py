"""Pre-game sheets on disk: ``augments.yaml`` and ``comps.yaml``, in two folders per set.

* ``data/sheets/<set>/`` (``config.sheets_dir``, not in git): the hand-kept files, the player's own notes
  edited by hand (format: docs/sheets.md). No import writes them (`sheets init` writes a skeleton there
  when asked to); a fresh install has none.
* ``data/ext/academy/<set>/`` (``config.imported_sheets_dir``, not in git): the expert lists as
  the last import fetched them (``importers.import_academy``), rewritten whenever the lists change.

:func:`load_sheets` gives what the panel uses: the hand-kept files with the imported lists merged
over them (:func:`merge_sheets`): entries marked ``source: user`` are never replaced.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml

from .config import imported_sheets_dir, sheets_dir
from .models import RATINGS, AugmentNote, Comp, CompUnit, SetData, Sheets

AUG_FILE = "augments.yaml"
COMP_FILE = "comps.yaml"
SOURCES = ("draft", "user")


# ------------------------------------------------------------------ helpers


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _rating(value: Any) -> str:
    rating = _text(value).strip().upper()
    return rating if rating in RATINGS else "?"


def _source(value: Any) -> str:
    source = _text(value).strip().lower()
    return source if source in SOURCES else "draft"


def _str_list(value: Any, where: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, int, float)):
        return [str(value)]
    if not isinstance(value, list):
        raise ValueError(f"{where} 必须是列表")
    return [str(v) for v in value if v is not None and str(v) != ""]


def _stages(value: Any, where: str) -> dict[str, str]:
    """{stage: rating}; unrated stages are dropped."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{where} 必须是映射（阶段: 评级），例如 2-1: A")
    out = {}
    for stage, rating in value.items():
        r = _rating(rating)
        if str(stage).strip() and r != "?":
            out[str(stage).strip()] = r
    return out


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _read(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}：YAML 语法错误：{exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}：顶层必须是映射（meta / augments / comps）")
    return data


def _merge_meta(*metas: dict[str, Any]) -> dict[str, Any]:
    """Later metas override earlier ones; ``sources`` is the order-preserving union."""
    out: dict[str, Any] = {}
    for meta in metas:
        for key, value in (meta or {}).items():
            if key == "sources":
                merged = out.setdefault("sources", [])
                for url in value or []:
                    if url and str(url) not in merged:
                        merged.append(str(url))
            elif value is not None:
                out[str(key)] = str(value)
    return out


def _read_meta(doc: dict[str, Any], path: Path) -> dict[str, Any]:
    meta = doc.get("meta")
    if meta is None:
        return {}
    if not isinstance(meta, dict):
        raise ValueError(f"{path}：meta 必须是映射")
    out = dict(meta)
    if "sources" in out:
        out["sources"] = _str_list(out["sources"], f"{path}：meta.sources")
    return out


# --------------------------------------------------------------------- load


def _unit(value: Any, path: Path, comp_id: str) -> CompUnit:
    if isinstance(value, str):
        if not value.strip():
            raise ValueError(f"{path}：阵容 {comp_id} 里有空的棋子 id")
        return CompUnit(id=value.strip())
    if not isinstance(value, dict) or not _text(value.get("id")).strip():
        raise ValueError(f"{path}：阵容 {comp_id} 里有缺少 id 的棋子：{value!r}")
    return CompUnit(
        id=_text(value["id"]).strip(),
        role=_text(value.get("role")),
        items=_str_list(value.get("items"), f"{path}：阵容 {comp_id} 的 items"),
        star=_int_or_none(value.get("star")),
    )


def sheet_files(set_key: str, directory: Path | None = None, imported: Path | None = None) -> list[Path]:
    """The files :func:`load_sheets` reads for the same arguments (a cache watches their mtimes)."""
    folders = [Path(directory) if directory is not None else sheets_dir(set_key)]
    if imported is not None or directory is None:
        folders.append(Path(imported) if imported is not None else imported_sheets_dir(set_key))
    return [folder / name for folder in folders for name in (AUG_FILE, COMP_FILE)]


def load_sheets(set_key: str, directory: Path | None = None, imported: Path | None = None) -> Sheets:
    """The sheets the panel uses: the hand-kept files (``directory``, default data/sheets/<set>/) with
    the imported lists (``imported``, default data/ext/academy/<set>/) merged over them as
    :func:`merge_sheets` does. With a ``directory`` and no ``imported``: that folder's files alone.
    Raises ``ValueError`` when a file does not parse."""
    hand_dir = Path(directory) if directory is not None else sheets_dir(set_key)
    if imported is None and directory is None:
        imported = imported_sheets_dir(set_key)
    hand = read_sheets(set_key, hand_dir)
    if imported is None or not any((Path(imported) / name).exists() for name in (AUG_FILE, COMP_FILE)):
        return hand
    return merge_sheets(hand, read_sheets(set_key, Path(imported)))


def read_sheets(set_key: str, base: Path) -> Sheets:
    """The two files of one folder as they are (empty sheets when the folder has neither)."""
    base = Path(base)
    aug_path, comp_path = base / AUG_FILE, base / COMP_FILE
    aug_doc, comp_doc = _read(aug_path), _read(comp_path)
    meta = _merge_meta(_read_meta(comp_doc, comp_path), _read_meta(aug_doc, aug_path))

    notes: dict[str, AugmentNote] = {}
    raw_notes = aug_doc.get("augments")
    if raw_notes is None:
        raw_notes = {}
    if not isinstance(raw_notes, dict):
        raise ValueError(f"{aug_path}：augments 必须是映射（海克斯 id: 笔记）")
    for key, entry in raw_notes.items():
        aid = _text(key).strip()
        if not aid:
            raise ValueError(f"{aug_path}：有一条笔记的海克斯 id 为空")
        if entry is None:
            entry = {}
        if not isinstance(entry, dict):
            raise ValueError(f"{aug_path}：海克斯 {aid} 的笔记必须是映射")
        where = f"{aug_path}：海克斯 {aid}"
        notes[aid] = AugmentNote(
            rating=_rating(entry.get("rating", "?")),
            summary=_text(entry.get("summary")),
            tags=_str_list(entry.get("tags"), where + " 的 tags"),
            comps=_str_list(entry.get("comps"), where + " 的 comps"),
            note=_text(entry.get("note")),
            source=_source(entry.get("source")),
            stages=_stages(entry.get("stages"), where + " 的 stages"),
        )

    comps: list[Comp] = []
    raw_comps = comp_doc.get("comps")
    if raw_comps is None:
        raw_comps = []
    if not isinstance(raw_comps, list):
        raise ValueError(f"{comp_path}：comps 必须是列表")
    for index, entry in enumerate(raw_comps, 1):
        if not isinstance(entry, dict) or not _text(entry.get("id")).strip():
            raise ValueError(f"{comp_path}：第 {index} 套阵容缺少 id")
        cid = _text(entry["id"]).strip()
        raw_units = entry.get("units") or []
        if not isinstance(raw_units, list):
            raise ValueError(f"{comp_path}：阵容 {cid} 的 units 必须是列表")
        where = f"{comp_path}：阵容 {cid}"
        comps.append(
            Comp(
                id=cid,
                name=_text(entry.get("name")) or cid,
                tier=_rating(entry.get("tier", "?")),
                style=_text(entry.get("style")),
                units=[_unit(u, comp_path, cid) for u in raw_units],
                early=_str_list(entry.get("early"), where + " 的 early"),
                traits=_str_list(entry.get("traits"), where + " 的 traits"),
                augments=_str_list(entry.get("augments"), where + " 的 augments"),
                tempo=_text(entry.get("tempo")),
                when=_text(entry.get("when")),
                notes=_text(entry.get("notes")),
                difficulty=_int_or_none(entry.get("difficulty")),
                source=_source(entry.get("source")),
            )
        )
    return Sheets(set_key=str(set_key), meta=meta, augment_notes=notes, comps=comps)


# --------------------------------------------------------------------- save


def _note_doc(note: AugmentNote) -> dict[str, Any]:
    doc: dict[str, Any] = {"rating": note.rating}
    if note.stages:
        doc["stages"] = dict(note.stages)
    if note.summary:
        doc["summary"] = note.summary
    if note.tags:
        doc["tags"] = list(note.tags)
    if note.comps:
        doc["comps"] = list(note.comps)
    if note.note:
        doc["note"] = note.note
    doc["source"] = note.source
    return doc


def _comp_doc(comp: Comp) -> dict[str, Any]:
    doc: dict[str, Any] = {"id": comp.id, "name": comp.name, "tier": comp.tier}
    if comp.style:
        doc["style"] = comp.style
    if comp.difficulty is not None:
        doc["difficulty"] = comp.difficulty
    if comp.traits:
        doc["traits"] = list(comp.traits)
    units = []
    for unit in comp.units:
        u: dict[str, Any] = {"id": unit.id}
        if unit.role:
            u["role"] = unit.role
        if unit.items:
            u["items"] = list(unit.items)
        if unit.star is not None:
            u["star"] = unit.star
        units.append(u)
    if units:
        doc["units"] = units
    for key in ("early", "augments"):
        value = getattr(comp, key)
        if value:
            doc[key] = list(value)
    for key in ("tempo", "when", "notes"):
        value = getattr(comp, key)
        if value:
            doc[key] = value
    doc["source"] = comp.source
    return doc


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _dump(doc: dict[str, Any]) -> str:
    return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=1000)


def save_sheets(sheets: Sheets, directory: Path | None = None) -> None:
    base = Path(directory) if directory is not None else sheets_dir(sheets.set_key)
    meta = {k: (list(v) if k == "sources" else v) for k, v in sheets.meta.items()}
    aug_doc: dict[str, Any] = {}
    comp_doc: dict[str, Any] = {}
    if meta:
        aug_doc["meta"] = meta
        comp_doc["meta"] = meta
    aug_doc["augments"] = {aid: _note_doc(note) for aid, note in sheets.augment_notes.items()}
    comp_doc["comps"] = [_comp_doc(c) for c in sheets.comps]
    _atomic_write(base / AUG_FILE, _dump(aug_doc))
    _atomic_write(base / COMP_FILE, _dump(comp_doc))


# ----------------------------------------------------------------- validate


def validate_sheets(sheets: Sheets, setdata: SetData) -> list[str]:
    problems: list[str] = []
    augs, champs, items = setdata.augment_by_id(), setdata.champion_by_id(), setdata.item_by_id()
    comp_ids: list[str] = [c.id for c in sheets.comps]
    seen: set[str] = set()
    for cid in comp_ids:
        if cid in seen:
            problems.append(f"阵容 id 重复：{cid}")
        seen.add(cid)
    for aid, note in sheets.augment_notes.items():
        if aid not in augs:
            problems.append(f"海克斯笔记 {aid}：本赛季静态数据里没有这个海克斯")
        if note.rating not in RATINGS:
            problems.append(f"海克斯笔记 {aid}：评级 {note.rating!r} 不在 {'/'.join(RATINGS)} 之内")
        for cid in note.comps:
            if cid not in seen:
                problems.append(f"海克斯笔记 {aid}：引用了不存在的阵容 {cid}")
    for comp in sheets.comps:
        if comp.tier not in RATINGS:
            problems.append(f"阵容 {comp.id}：评级 {comp.tier!r} 不在 {'/'.join(RATINGS)} 之内")
        for unit in comp.units:
            if unit.id not in champs:
                problems.append(f"阵容 {comp.id}：棋子 {unit.id} 不在本赛季静态数据里")
            for iid in unit.items:
                if iid not in items:
                    problems.append(f"阵容 {comp.id}：装备 {iid} 不在本赛季静态数据里")
        for cid in comp.early:
            if cid not in champs:
                problems.append(f"阵容 {comp.id}：前期棋子 {cid} 不在本赛季静态数据里")
        for aid in comp.augments:
            if aid not in augs:
                problems.append(f"阵容 {comp.id}：海克斯 {aid} 不在本赛季静态数据里")
    return problems


# ------------------------------------------------------- skeleton and merge


def skeleton_sheets(setdata: SetData) -> Sheets:
    return Sheets(
        set_key=setdata.set_key,
        meta={
            "set": setdata.set_key,
            "patch": setdata.patch,
            "updated": time.strftime("%Y-%m-%d"),
            "status": "未评级骨架",
        },
        augment_notes={a.id: AugmentNote(rating="?", source="draft") for a in setdata.augments},
        comps=[],
    )


def merge_sheets(base: Sheets, draft: Sheets) -> Sheets:
    """Refresh ``base`` with ``draft`` without losing hand edits (``source: user``)."""
    notes: dict[str, AugmentNote] = {}
    for aid in list(draft.augment_notes) + [a for a in base.augment_notes if a not in draft.augment_notes]:
        old = base.augment_notes.get(aid)
        if old is not None and old.source == "user":
            notes[aid] = old
        elif aid in draft.augment_notes:
            notes[aid] = draft.augment_notes[aid]
        else:
            notes[aid] = old  # type: ignore[assignment]

    base_comps = base.comp_by_id()
    draft_ids = {c.id for c in draft.comps}
    comps: list[Comp] = []
    for comp in draft.comps:
        old = base_comps.get(comp.id)
        comps.append(old if old is not None and old.source == "user" else comp)
    comps.extend(c for c in base.comps if c.id not in draft_ids)

    meta = {k: v for k, v in draft.meta.items() if k != "sources"}
    sources: list[str] = []
    for url in list(draft.meta.get("sources") or []) + list(base.meta.get("sources") or []):
        if url not in sources:
            sources.append(url)
    if sources or "sources" in draft.meta or "sources" in base.meta:
        meta["sources"] = sources
    return Sheets(set_key=draft.set_key or base.set_key, meta=meta, augment_notes=notes, comps=comps)


def backup_sheets(set_key: str, directory: Path | None = None) -> Path | None:
    """Copy the current YAML files to ``backup/<timestamp>/`` before they are rewritten."""
    src = Path(directory) if directory is not None else sheets_dir(set_key)
    files = [p for p in (src / AUG_FILE, src / COMP_FILE) if p.exists()]
    if not files:
        return None
    dest = src / "backup" / time.strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)
    for path in files:
        shutil.copy2(path, dest / path.name)
    return dest

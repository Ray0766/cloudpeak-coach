"""Measure the item-bench reader (``vision.read_item_bench``) against hand-made labels: ``python -m cloudpeak evalbench``.

The labels sit next to the frames, ``logs/frames/bench_labels.json`` (logs/ is not in the repository: the frames show
other players' names, and the labels name those frames)::

    {"what": "...", "labelled_by": "...",
     "held_out": ["20261126-", "20261129-"],  # frames whose path starts so are the held-out part, the rest the fit part
     "frames": [{"path": "20260101-120000/round-3-6-120500.jpg",  # relative to the labels file's folder
                 "w": 1920, "h": 1080,
                 "bench": true,  # the item bench is on screen; false: a view without it (loading, end of game)
                 "slots": [{"slot": 1, "item": "DA_Component_BFSword",  # null: an empty slot
                            "same_picture": ["DA_Component_BFSword"]},  # ids drawn with the same icon: any is right
                           ...]}]}

A path written from the repository root (``logs/frames/...``) is read from the labels file's folder all the same.
Per slot: correct (an id of the same picture), missed (a filled slot read without an id), wrong (an id of another
picture), phantom (an empty slot read as an item); by part and by class: component (the ten components, Spatula and
Frying Pan included), completed (completed, radiant, emblem, artifact and support items), other (consumables, armory
items). Per frame: a view without the bench read as a bench. The labels of 2026-11-29 (288 frames of the owner's
games of 11-21 to 11-29, 834 filled slots) are where ``vision.ITEM_MIN`` comes from; measuring again after a patch
day tells whether the icons still match."""

from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

LABELS_NAME = "bench_labels.json"
CLASSES = ("component", "completed", "other")
CLASS_NAMES = {"component": "散件", "completed": "成装", "other": "其余（消耗品、选择器）", "empty": "空格"}
_ROOT_PREFIX = "logs/frames/"


def item_class(kind: str | None) -> str:
    """The class a set-data item kind counts in."""
    if kind == "component":
        return "component"
    return "completed" if kind in ("completed", "radiant", "emblem", "artifact", "support") else "other"


def load_labels(path: Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("frames"), list):
        raise ValueError(f"{path}：缺少 frames 列表（格式见 cloudpeak/bencheval.py 开头）")
    return data


def _rel(path: str) -> str:
    path = str(path or "").replace("\\", "/")
    return path[len(_ROOT_PREFIX):] if path.startswith(_ROOT_PREFIX) else path


def evaluate(labels: dict[str, Any], folder: Path, templates: Any, kinds: dict[str, str], read_image: Callable[[Path], Any],
             read: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """The reader (``read``, default ``vision.read_item_bench``) on every labelled frame under ``folder`` with
    ``templates`` (``vision.prepare_item_icons``); ``kinds``: {item id: set-data kind}.

    Returns ``{parts: [part], table: {part: {class | "empty": {correct, missed, wrong | phantom}}}, frames: {part:
    {bench, bench_unread, no_bench, no_bench_read}}, wrong: [{path, slot, label, read}], missed: {item: n},
    not_found: [path], ms: {n, median, max}}``; the parts are "fit" and "held-out" when the labels name a held-out
    part, else "all"."""
    import numpy as np

    if read is None:
        from .vision import read_item_bench as read
    held = tuple(str(p) for p in labels.get("held_out") or ())
    table: dict[str, dict[str, Counter]] = {}
    frames: dict[str, Counter] = {}
    wrong: list[dict[str, Any]] = []
    missed: Counter = Counter()
    not_found: list[str] = []
    ms: list[float] = []
    for fr in labels["frames"]:
        rel = _rel(fr.get("path"))
        path = Path(folder) / rel
        if not path.is_file():
            not_found.append(rel)
            continue
        part = ("held-out" if rel.startswith(held) else "fit") if held else "all"
        image = read_image(path)
        t0 = time.perf_counter()
        value = read(image, templates).get("value")
        ms.append((time.perf_counter() - t0) * 1000)
        fc = frames.setdefault(part, Counter())
        if not fr.get("bench"):
            fc["no_bench"] += 1
            fc["no_bench_read"] += int(value is not None and any(s.get("id") for s in value))
            continue
        fc["bench"] += 1
        fc["bench_unread"] += int(value is None)
        tp = table.setdefault(part, {})
        for lab in fr.get("slots") or []:
            got = value[int(lab["slot"]) - 1] if value else None
            gid = None if got is None or got.get("empty") else got.get("id")
            if lab.get("item") is None:
                tp.setdefault("empty", Counter())["phantom" if gid else "correct"] += 1
                continue
            same = set(lab.get("same_picture") or [lab["item"]])
            result = "missed" if gid is None else "correct" if gid in same else "wrong"
            tp.setdefault(item_class(kinds.get(lab["item"])), Counter())[result] += 1
            if result == "wrong":
                wrong.append({"path": rel, "slot": lab["slot"], "label": lab["item"], "read": gid})
            elif result == "missed":
                missed[lab["item"]] += 1
    parts = [p for p in ("fit", "held-out", "all") if p in table or p in frames]
    return {"parts": parts, "table": {p: {k: dict(v) for k, v in table.get(p, {}).items()} for p in parts},
            "frames": {p: dict(frames.get(p, {})) for p in parts}, "wrong": wrong, "missed": dict(missed), "not_found": not_found,
            "ms": {"n": len(ms), "median": round(float(np.median(ms)), 1) if ms else None, "max": round(max(ms), 1) if ms else None}}


def render(result: dict[str, Any], names: dict[str, str] | None = None) -> list[str]:
    """The result as lines of the report."""
    names = names or {}
    part_names = {"fit": "拟合部分（定门槛用的）", "held-out": "留作检验的部分", "all": "全部"}
    out = []
    for p in result["parts"]:
        t, f = result["table"].get(p, {}), result["frames"].get(p, {})
        bits = []
        for k in CLASSES:
            c = t.get(k)
            if c:
                bits.append(f"{CLASS_NAMES[k]} {c.get('correct', 0)} 对 / {c.get('missed', 0)} 没认出 / {c.get('wrong', 0)} 认错")
        e = t.get("empty") or {}
        bits.append(f"空格 {e.get('correct', 0)} 对 / {e.get('phantom', 0)} 当成有东西")
        out.append(f"{part_names[p]}：" + "；".join(bits))
        out.append(f"        装备栏在画面上的 {f.get('bench', 0)} 张（其中 {f.get('bench_unread', 0)} 张没读出装备栏），"
                   f"看不到装备栏的 {f.get('no_bench', 0)} 张（其中 {f.get('no_bench_read', 0)} 张当成了装备栏）")
    for w in result["wrong"]:
        out.append(f"认错：{w['path']} 第 {w['slot']} 格 {names.get(w['label'], w['label'])} 读成 {names.get(w['read'], w['read'])}")
    if result["missed"]:
        out.append("没认出：" + "、".join(f"{names.get(i, i)} ×{n}" for i, n in sorted(result["missed"].items(), key=lambda x: -x[1])))
    if result["not_found"]:
        out.append(f"标注里有 {len(result['not_found'])} 张图找不到（没计入）：" + "、".join(result["not_found"][:3]) + (" 等" if len(result["not_found"]) > 3 else ""))
    m = result["ms"]
    if m["n"]:
        out.append(f"读一帧装备栏：中位 {m['median']} ms，最长 {m['max']} ms（{m['n']} 张，本机 CPU）")
    return out

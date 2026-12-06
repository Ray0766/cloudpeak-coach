"""Measure the HUD reader against hand-made labels.

``labels.json`` sits next to the frames::

    {"frames": {"snap-20261121-024426.jpg": {
        "hud": true,                       # planning HUD on screen; false = excluded from the gate
        "stage": "2-1", "gold": 8,        # null = not readable on screen (expected: None)
        "level": 3, "hp": 100,
        "shop": ["芸阿娜", null, ...]      # five slots, zh names; null = empty slot
    }}, "labelled_by": "...", "notes": "..."}

The gate (from the 2026-11-20 review): on at least 100 real frames with the HUD
visible, stage, gold and all five shop slots are read correctly together on at
least 95.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .perceive import HudReader, HudState

GATE_FRAMES = 100
GATE_CORRECT = 95


def load_labels(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    frames = data.get("frames") if isinstance(data, dict) else None
    if not isinstance(frames, dict):
        raise ValueError(f"{path}：缺少 frames 映射")
    return frames


def compare(state: HudState, label: dict[str, Any], names: dict[str, str]) -> dict[str, bool]:
    """Per-field correctness. A null label means the field is not readable, so None is expected."""
    shop_pred = [names.get(x) if x else None for x in state.shop]
    shop_label = list(label.get("shop") or [None] * 5)
    shop_label += [None] * (5 - len(shop_label))
    ok = {"shop": shop_pred == shop_label[:5]}
    for key, value in (("stage", state.stage), ("gold", state.gold), ("level", state.level), ("hp", state.hp)):
        if key in label:  # a field missing from the label was not labelled and is not scored
            ok[key] = value == label[key]
    return ok


def evaluate(
    reader: HudReader, frames_dir: Path, labels: dict[str, Any], names: dict[str, str], read_image
) -> dict[str, Any]:
    rows = []
    for name, label in sorted(labels.items()):
        path = frames_dir / name
        if not path.exists() or not label.get("hud"):
            continue
        state = reader.read(read_image(path))
        ok = compare(state, label, names)
        rows.append({"frame": name, "ok": ok, "pred": state.to_dict(), "label": label})
    n = len(rows)
    fields = ["stage", "gold", "level", "hp", "shop"]
    per_field = {f: [sum(1 for r in rows if r["ok"].get(f)), sum(1 for r in rows if f in r["ok"])] for f in fields}
    gate_ok = sum(1 for r in rows if r["ok"].get("stage") and r["ok"].get("gold") and r["ok"]["shop"])
    return {
        "frames": n,
        "per_field": per_field,
        "gate_correct": gate_ok,
        "gate_passed": n >= GATE_FRAMES and gate_ok >= GATE_CORRECT * n / GATE_FRAMES,
        "rows": rows,
    }


def label_sheets(frames: Iterable[Path], out_dir: Path, read_image, per_sheet: int = 8) -> list[Path]:
    """Render the HUD strips of each frame (top bar, level/gold row, shop names) for labelling."""
    import cv2

    strips_spec = [(0.36, 0.0, 0.47, 0.04), (0.17, 0.80, 0.58, 0.865), (0.28, 0.95, 0.82, 1.0)]
    blocks = []
    for path in frames:
        img = read_image(path)
        img = cv2.resize(img, (1920, 1080), interpolation=cv2.INTER_AREA) if img.shape[0] != 1080 else img
        h, w = img.shape[:2]
        parts = [img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)] for x0, y0, x1, y1 in strips_spec]
        width = max(p.shape[1] for p in parts)
        head = np.full((22, width, 3), 25, np.uint8)
        cv2.putText(head, path.name, (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (120, 220, 250), 1, cv2.LINE_AA)
        rows = [head]
        for p in parts:
            pad = np.full((p.shape[0], width - p.shape[1], 3), 25, np.uint8)
            rows.append(np.hstack([p, pad]))
        blocks.append(np.vstack(rows + [np.full((6, width, 3), 60, np.uint8)]))
    out_dir.mkdir(parents=True, exist_ok=True)
    outs = []
    for i in range(0, len(blocks), per_sheet):
        group = blocks[i:i + per_sheet]
        width = max(b.shape[1] for b in group)
        sheet = np.vstack([np.hstack([b, np.full((b.shape[0], width - b.shape[1], 3), 25, np.uint8)]) for b in group])
        out = out_dir / f"labels-{i // per_sheet:02d}.png"
        ok, buf = cv2.imencode(".png", sheet)
        if ok:
            buf.tofile(str(out))
            outs.append(out)
    return outs

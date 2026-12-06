"""cloudpeak.bencheval (python -m cloudpeak evalbench): the item-bench reader scored slot by slot against labels.
Synthetic frames: made-up icons drawn into the bench column of a black 1080p frame."""

import json

import cv2
import numpy as np

from cloudpeak import vision as V
from cloudpeak.bencheval import evaluate, item_class, load_labels, render
from cloudpeak.cli import _read_image, build_parser


def pattern_icon(seed, size=256):
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 256, (8, 8, 3), dtype=np.uint8)
    return np.dstack([cv2.resize(small, (size, size), interpolation=cv2.INTER_NEAREST), np.full((size, size), 255, np.uint8)])


def save(path, contents, tm, extra=None):
    img = np.zeros((1080, 1920, 3), np.uint8)
    for i, item in enumerate(contents):
        if item is not None:
            y = 264 + 54 * i + 2
            img[y:y + V.ITEM_ICON_PX, 15:15 + V.ITEM_ICON_PX] = tm[item] if item in tm else extra
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imencode(".png", img)[1].tofile(str(path))


def slots(*items):
    out = [{"slot": k + 1, "item": i, "sure": "sure", **({"same_picture": [i]} if i else {})} for k, i in enumerate(items)]
    return out + [{"slot": k, "item": None, "sure": "sure"} for k in range(len(items) + 1, 11)]


def test_each_slot_is_correct_missed_wrong_or_a_phantom_by_part_and_class(tmp_path):
    tm = V.prepare_item_icons({"C_A": pattern_icon(1), "C_B": pattern_icon(2), "I_X": pattern_icon(3)})
    unknown = V.prepare_item_icons({"U": pattern_icon(9)})["U"]  # an item without an icon in the cache
    save(tmp_path / "s1" / "a.png", ["C_A", "I_X", None], tm)
    save(tmp_path / "s2" / "b.png", ["C_A", "U", "C_B"], tm, extra=unknown)
    noisy = np.random.default_rng(0).integers(0, 256, (1080, 1920, 3), dtype=np.uint8)  # a loading screen
    cv2.imencode(".png", noisy)[1].tofile(str(tmp_path / "s1" / "c.png"))
    labels = {"held_out": ["s2"], "frames": [
        {"path": "s1/a.png", "w": 1920, "h": 1080, "bench": True, "slots": slots("C_A", "I_X")},
        # read as C_A though labelled C_B: wrong; the unknown icon: missed; slot 3 labelled empty: a phantom
        {"path": "logs/frames/s2/b.png", "w": 1920, "h": 1080, "bench": True, "slots": slots("C_B", "C_A")},
        {"path": "s1/c.png", "w": 1920, "h": 1080, "bench": False, "slots": []},
        {"path": "s1/gone.png", "w": 1920, "h": 1080, "bench": True, "slots": slots("C_A")}]}
    kinds = {"C_A": "component", "C_B": "component", "I_X": "completed"}
    r = evaluate(labels, tmp_path, tm, kinds, _read_image)
    assert r["parts"] == ["fit", "held-out"] and r["not_found"] == ["s1/gone.png"]
    assert r["table"]["fit"] == {"component": {"correct": 1}, "completed": {"correct": 1}, "empty": {"correct": 8}}
    assert r["table"]["held-out"] == {"component": {"wrong": 1, "missed": 1}, "empty": {"phantom": 1, "correct": 7}}
    assert r["frames"]["fit"] == {"bench": 1, "bench_unread": 0, "no_bench": 1, "no_bench_read": 0}
    assert r["wrong"] == [{"path": "s2/b.png", "slot": 1, "label": "C_B", "read": "C_A"}] and r["missed"] == {"C_A": 1}
    text = "\n".join(render(r, {"C_A": "甲", "C_B": "乙"}))
    assert "留作检验的部分：散件 0 对 / 1 没认出 / 1 认错；空格 7 对 / 1 当成有东西" in text
    assert "认错：s2/b.png 第 1 格 乙 读成 甲" in text and "没认出：甲 ×1" in text and "1 张图找不到" in text
    # without a held-out part every frame is one part
    assert evaluate({"frames": labels["frames"][:1]}, tmp_path, tm, kinds, _read_image)["parts"] == ["all"]


def test_classes_labels_file_and_command(tmp_path):
    assert [item_class(k) for k in ("component", "emblem", "radiant", "consumable", None)] == ["component", "completed", "completed", "other", "other"]
    path = tmp_path / "bench_labels.json"
    path.write_text(json.dumps({"frames": []}), encoding="utf-8")
    assert load_labels(path) == {"frames": []}
    path.write_text("{}", encoding="utf-8")
    try:
        load_labels(path)
        raise AssertionError("a file without frames is refused")
    except ValueError as exc:
        assert "frames" in str(exc)
    args = build_parser().parse_args(["evalbench", str(path), "--json", "--frames", str(tmp_path)])
    assert args.func.__name__ == "cmd_evalbench" and args.labels == str(path) and args.json and args.frames == str(tmp_path)

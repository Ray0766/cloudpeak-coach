"""The shared carousel: what it offers (read from the screen, else the stage's rule) and what to take from it.

Why this module: the carousel advice (``items._carousel``) used to rank components only, whatever the carousel held:
at a 5-4 carousel of completed items (owner, 2026-11-30: "这个五阶段的选秀是成装") it still said 巨人腰带 › 暴风大剑 ›
女神之泪, and "巨人腰带：给 拉露恩 莫雷洛秘典". Nothing read the carousel itself (TFT.log says only that its screen
opened: ``clientlog.UI_SCREENS``).

What is on screen (the saved frames of logs/frames, one game of 2026-11-21, 1080p frames shrunk from the owner's 4K):
every unit walking the carousel carries its item as a square icon of 31-33 px with a dark rim, under a dark shield
with an eye, all over the arena (1080p x 617-1405, y 179-632 on the frames); the units circle, so where an icon is
changes from frame to frame, and a player's name bar or another unit hides one now and then.

* ``read_carousel``: every item icon in the arena (``CAROUSEL_RECT``) - a coarse pass at half size over every item
  icon of the cache (grey, ``COARSE_PX``), then each peak scored again at full size, at the sizes of ``SCALES``, for
  the icons that scored best there; an icon is read at ``CAROUSEL_MIN`` or more. The numbers come from the frames:
  see the constants.
* ``rule_kind``: what a stage's carousel holds when nothing was read (the frames above, and the owner's 11-30
  screenshot): components at 2-4 / 3-4 / 4-4, completed items at 5-4 / 6-4; 1-1 and 7-4 on are not known (None).
* ``carousel_block``: the panel's ``items.carousel`` with what the carousel offers and what to take, by its kind:
  components keep ``items._carousel``'s order (those offered first); completed items: the target comp's main carry's
  build items it lacks (the core of its build), then a utility item when none of its group is in hand, then the
  other holders' build items - each for a holder of the target's final board (a unit only holding items until the
  comp is built is never named). Fields: ``carousel_block``'s docstring.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Sequence

import numpy as np

from .vision import REF_H, STRIP_RECT, _crop, _result

# ------------------------------------------------------------------ reading the screen

# The arena, at 1080p: x from the strip's keep-out edge (vision.STRIP_RECT, 546) to 1420, y 110-700. The icons on
# the seven carousel frames lie at x 617-1405, y 179-632 (their top-left corners 617-1372 / 179-600, plus the icon).
CAROUSEL_RECT = (STRIP_RECT[2], 110 / REF_H, 1420 / 1920, 700 / REF_H)
# Icon sizes tried at full size. On the frames the best size of a right icon was 31, 32 or 33 px (51 icons; 30 and 34
# are one either side for a client drawn a little larger or smaller).
SCALES = (30, 31, 32, 33, 34)
COARSE_PX = 16  # the icons at half size for the coarse pass (32 px / 2)
# A coarse peak is looked at again when its grey score is at least this: the right icons scored 0.729-1.0 there (the
# lowest a half-hidden one), so 0.45 leaves room; at most COARSE_PEAKS peaks, best first (the frames had <= 9 icons).
COARSE_MIN = 0.45
COARSE_PEAKS = 40
COARSE_NMS = 9  # coarse pixels: a peak is the best within 9 x 9 (18 px at full size, about half an icon)
FINE_SLACK = 4  # full-size pixels around a coarse peak searched again (2 coarse pixels each way)
FINE_TOP = 6  # icons scored again per peak: the best this-many of the coarse pass there
# Normalised correlation (TM_CCOEFF_NORMED over the three colour channels) of the best icon at its best size and
# place. On the seven carousel frames (scratch evaluation of 2026-11-30, every icon labelled by eye beside the
# matched icon): right icons 0.864-0.993 (50 of 51), one half-hidden by a name bar 0.755; the best icon of another
# picture on the arena, the tactician, a name bar, a glow or an opened panel <= 0.793 (a glow read as 蓝霸符). Accept
# at the middle of 0.793 and 0.864. Measured on one game only: see the module's evaluation, ``evaluate``.
CAROUSEL_MIN = 0.83
SAME_PX = 20  # two reads closer than this (full-size px, both axes) are one icon: the better is kept
CAROUSEL_NOTE = ("选秀台上每个弈子头上的装备图标，和 CommunityDragon 的装备图标比对；转圈时会被名字条或别的弈子挡住，"
                 "挡住的读不到；光明版和普通版图标相同，按普通版报")


def _same_icon_order(i: str) -> tuple[bool, bool, str]:
    """Of ids sharing one icon, the plain item first (a radiant version and a quest item share it)."""
    return "Radiant" in i, "Quest" in i, i


class CarouselIcons:
    """Item icons prepared once for ``read_carousel``: one entry per picture (ids sharing a picture are one entry, the
    plain item named, the others in ``alternatives``), grey at COARSE_PX and colour at every SCALES size."""

    def __init__(self, icons: dict[str, np.ndarray]) -> None:
        import cv2

        groups: dict[bytes, list[str]] = {}
        for k, icon in icons.items():
            groups.setdefault(icon.tobytes(), []).append(k)
        self.ids: list[str] = []
        self.alternatives: dict[str, list[str]] = {}
        bgr: list[np.ndarray] = []
        for ids in groups.values():
            ids.sort(key=_same_icon_order)
            self.ids.append(ids[0])
            self.alternatives[ids[0]] = ids[1:]
            icon = icons[ids[0]]
            if icon.ndim == 3 and icon.shape[2] == 4:
                a = icon[:, :, 3:4].astype(np.float32) / 255.0
                bgr.append((icon[:, :, :3].astype(np.float32) * a).astype(np.uint8))
            else:
                bgr.append(icon[:, :, :3].astype(np.uint8))
        self.coarse = [cv2.cvtColor(cv2.resize(b, (COARSE_PX, COARSE_PX), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY) for b in bgr]
        self.fine = {px: [cv2.resize(b, (px, px), interpolation=cv2.INTER_AREA) for b in bgr] for px in SCALES}

    def __len__(self) -> int:
        return len(self.ids)


def prepare_carousel_icons(icons: dict[str, np.ndarray]) -> CarouselIcons:
    """BGRA item icons (``vision.load_icons("items")``) -> the templates ``read_carousel`` takes. Do this once."""
    return CarouselIcons(icons)


def scan_carousel(image: np.ndarray, icons: CarouselIcons | None, names: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Every icon place the coarse pass found in the arena with its best icon, at any score, best first, one per
    place (``SAME_PX``): [{id, name, score, px, x, y, alternatives}] (x, y: the icon's top left at 1080p). What
    ``read_carousel`` keeps of it, and what the evaluation measures the threshold on."""
    import cv2

    names = names or {}
    if icons is None or not len(icons):
        return []
    reg, x0, y0 = _crop(image, CAROUSEL_RECT)
    if reg.shape[0] < 2 * COARSE_PX or reg.shape[1] < 2 * COARSE_PX:
        return []
    small = cv2.cvtColor(cv2.resize(reg, (reg.shape[1] // 2, reg.shape[0] // 2), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    maps = np.stack([cv2.matchTemplate(small, t, cv2.TM_CCOEFF_NORMED) for t in icons.coarse])
    best = maps.max(axis=0)
    peak = (best >= cv2.dilate(best, np.ones((COARSE_NMS, COARSE_NMS), np.uint8))) & (best >= COARSE_MIN)
    ys, xs = np.nonzero(peak)
    hits: list[dict[str, Any]] = []
    for j in np.argsort(-best[ys, xs])[:COARSE_PEAKS]:
        cy, cx = int(ys[j]), int(xs[j])
        fx, fy = 2 * cx, 2 * cy
        top: tuple[float, int, int, int, int] | None = None
        for c in np.argsort(-maps[:, cy, cx])[:FINE_TOP]:
            for px in SCALES:
                wx, wy = max(0, fx - FINE_SLACK), max(0, fy - FINE_SLACK)
                win = reg[wy:fy + px + FINE_SLACK + 1, wx:fx + px + FINE_SLACK + 1]
                if win.shape[0] < px or win.shape[1] < px:
                    continue
                _, score, _, at = cv2.minMaxLoc(cv2.matchTemplate(win, icons.fine[px][int(c)], cv2.TM_CCOEFF_NORMED))
                if top is None or score > top[0]:
                    top = (float(score), int(c), px, wx + at[0], wy + at[1])
        if top is not None:
            s, c, px, x, y = top
            iid = icons.ids[c]
            hits.append({"id": iid, "name": names.get(iid, iid), "score": round(s, 3), "px": px,
                         "x": int(round(x0 + x)), "y": int(round(y0 + y)), "alternatives": list(icons.alternatives.get(iid, []))})
    hits.sort(key=lambda h: -h["score"])
    kept: list[dict[str, Any]] = []
    for h in hits:
        if all(abs(h["x"] - k["x"]) > SAME_PX or abs(h["y"] - k["y"]) > SAME_PX for k in kept):
            kept.append(h)
    return kept


def read_carousel(image: np.ndarray, icons: CarouselIcons | None, names: dict[str, str] | None = None) -> dict[str, Any]:
    """The item icons on the carousel: ``value`` [{id, name, score, px, x, y, alternatives}] (``scan_carousel``'s
    places scoring CAROUSEL_MIN or more; ``alternatives``: ids drawn with the same picture), top to bottom; None when
    no icon was read (not a carousel, every unit taken, no icons cached)."""
    kept = [h for h in scan_carousel(image, icons, names) if h["score"] >= CAROUSEL_MIN]
    if not kept:
        return _result(None, 0.0, note=CAROUSEL_NOTE)
    kept.sort(key=lambda h: (h["y"], h["x"]))
    return _result(kept, min(h["score"] for h in kept), note=CAROUSEL_NOTE)


# ------------------------------------------------------------------ measuring the reader

# The labels (``python -m cloudpeak evalcarousel``) sit next to the frames, logs/frames/carousel_labels.json (logs/ is
# not in the repository: the frames show other players' names)::
#
#     {"what": "...", "labelled_by": "...",
#      "frames": [{"path": "manual/snap-20260101-120000.jpg",  # relative to the frames folder
#                  "stage": "5-4",
#                  "items": ["DA_Crownguard", ...]}]}  # every icon visible on the frame, a partly hidden one included
#
# Per labelled frame: correct (read and labelled, copies counted), missed (labelled, not read), wrong (read, not
# labelled). Every other image under the frames folder (the label-sheet folders and the unlabelled "carousel-*" frames
# the live loop keeps left out) is a frame without a carousel: an icon read there is a false read. The best score of a place that is not a labelled icon, on either kind
# of frame, is what CAROUSEL_MIN must stay above; the lowest score of a labelled icon, what it must stay under.
LABELS_NAME = "carousel_labels.json"
FRAME_PREFIX = "carousel-"  # the frames the live loop keeps of a carousel (live._read_carousel): label them before they count


def _frames_under(folder: Any, skip: set[str]) -> list[Any]:
    from pathlib import Path

    out = []
    root = Path(folder)
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if p.suffix.lower() not in (".jpg", ".jpeg", ".png") or any(part.startswith("label-sheets") for part in rel.parts):
            continue
        if rel.as_posix() not in skip and not p.name.startswith(FRAME_PREFIX):  # an unlabelled carousel frame is neither kind
            out.append(p)
    return out


def evaluate(labels: dict[str, Any], folder: Any, icons: CarouselIcons, read_image: Any, others: bool = True) -> dict[str, Any]:
    """The reader on every labelled frame under ``folder`` (and, with ``others``, on every other frame there).

    Returns ``{frames: [{path, stage, labelled, read, correct, missed: [id], wrong: [id]}], totals: {labelled,
    correct, missed, wrong}, scores: {right_min, right_max, right_below_min, other_max, other_at}, others: {frames,
    with_reads, reads: [{path, ids, scores}], max, max_at}, min: CAROUSEL_MIN, not_found, ms: {n, median, max}}``. A
    scanned place counts as a labelled icon when its id is one of the frame's labels not yet taken by a better place."""
    import time
    from pathlib import Path

    rows, ms, not_found = [], [], []
    tot: Counter = Counter()
    right: list[float] = []
    other: list[tuple[float, str, str]] = []
    labelled_paths = set()
    for fr in labels.get("frames") or []:
        rel = str(fr.get("path") or "").replace("\\", "/")
        rel = rel[len("logs/frames/"):] if rel.startswith("logs/frames/") else rel
        labelled_paths.add(rel)
        path = Path(folder) / rel
        if not path.is_file():
            not_found.append(rel)
            continue
        image = read_image(path)
        t0 = time.perf_counter()
        places = scan_carousel(image, icons)
        ms.append((time.perf_counter() - t0) * 1000)
        want = Counter(fr.get("items") or [])
        left = Counter(want)
        for h in places:  # best first: a labelled id takes the best place of its picture
            if left[h["id"]] > 0:
                left[h["id"]] -= 1
                right.append(h["score"])
            else:
                other.append((h["score"], rel, h["id"]))
        got = Counter(h["id"] for h in places if h["score"] >= CAROUSEL_MIN)
        correct = sum((got & want).values())
        row = {"path": rel, "stage": fr.get("stage"), "labelled": sum(want.values()), "read": sum(got.values()), "correct": correct,
               "missed": sorted((want - got).elements()), "wrong": sorted((got - want).elements())}
        rows.append(row)
        tot.update(labelled=row["labelled"], correct=correct, missed=len(row["missed"]), wrong=len(row["wrong"]))
    oth: dict[str, Any] = {"frames": 0, "with_reads": 0, "reads": [], "max": None, "max_at": None}
    if others:
        for path in _frames_under(folder, labelled_paths):
            try:
                image = read_image(path)
            except ValueError:
                continue
            places = scan_carousel(image, icons)
            rel = path.relative_to(folder).as_posix()
            oth["frames"] += 1
            read = [h for h in places if h["score"] >= CAROUSEL_MIN]
            if read:
                oth["with_reads"] += 1
                oth["reads"].append({"path": rel, "ids": [h["id"] for h in read], "scores": [h["score"] for h in read]})
            if places and (oth["max"] is None or places[0]["score"] > oth["max"]):
                oth["max"], oth["max_at"] = places[0]["score"], f"{rel} {places[0]['id']}"
    top_other = max(other) if other else None
    return {"frames": rows, "totals": {k: tot.get(k, 0) for k in ("labelled", "correct", "missed", "wrong")},
            "scores": {"right_min": min(right) if right else None, "right_max": max(right) if right else None,
                       "right_below_min": sorted(s for s in right if s < CAROUSEL_MIN),
                       "other_max": top_other[0] if top_other else None,
                       "other_at": f"{top_other[1]} {top_other[2]}" if top_other else None},
            "others": oth, "min": CAROUSEL_MIN, "not_found": not_found,
            "ms": {"n": len(ms), "median": round(float(np.median(ms)), 1) if ms else None, "max": round(max(ms), 1) if ms else None}}


def render(result: dict[str, Any], names: dict[str, str] | None = None) -> list[str]:
    """``evaluate``'s result as lines of the report."""
    names = names or {}

    def nm(i: str) -> str:
        return names.get(i, i)

    t, s, o = result["totals"], result["scores"], result["others"]
    out = [f"选秀帧 {len(result['frames'])} 张，标注的图标 {t['labelled']} 个：读对 {t['correct']}，漏读 {t['missed']}，读错 {t['wrong']}"
           f"（门槛 carousel.CAROUSEL_MIN = {result['min']}）"]
    for r in result["frames"]:
        bits = [f"{r['path']}（{r['stage']}）：{r['correct']}/{r['labelled']}"]
        if r["missed"]:
            bits.append("漏 " + "、".join(nm(i) for i in r["missed"]))
        if r["wrong"]:
            bits.append("错 " + "、".join(nm(i) for i in r["wrong"]))
        out.append("    " + "；".join(bits))
    out.append(f"标注图标的分数 {s['right_min']}-{s['right_max']}" + (f"（门槛以下：{s['right_below_min']}）" if s["right_below_min"] else "")
               + f"；选秀帧上不是标注图标的位置最高 {s['other_max']}（{s['other_at']}）")
    if o["frames"]:
        out.append(f"其余存帧 {o['frames']} 张（不是选秀）：{o['with_reads']} 张读出了图标；最高分 {o['max']}（{o['max_at']}）")
        for r in o["reads"][:10]:
            out.append(f"    {r['path']}：" + "、".join(f"{nm(i)} {sc}" for i, sc in zip(r["ids"], r["scores"])))
    if result["not_found"]:
        out.append(f"标注里有 {len(result['not_found'])} 张图找不到（没计入）")
    m = result["ms"]
    if m["n"]:
        out.append(f"读一帧选秀：中位 {m['median']} ms，最长 {m['max']} ms（{m['n']} 张，本机 CPU）")
    return out


# ------------------------------------------------------------------ what a stage's carousel holds

# The kind of a stage's shared carousel (round x-4) when the screen was not read, from what recorded carousels show:
# logs/frames/manual, the snapshots of the game of 2026-11-21 (7 frames, labels: carousel_labels.json beside them);
# the owner's screenshot of 2026-11-30 at 5-4 ("这个五阶段的选秀是成装"); and two streamer recordings of set 19 PBE games
# (Chinese client, 1080p, 2026-11-27 and 11-28: 11 games, 45 carousels with items, read and labelled by eye
# 2026-11-30, 449 icons). 7-4 on: no game reached it (None, not known).
RULE = {
    2: ("components", "2-4：录像 11 场全是散件（每场 9-13 个弈子）；2026-11-21 那局存帧也是"),
    3: ("components", "3-4：录像 10 场全是散件（每场 8-11 个）；2026-11-21 那局存帧也是"),
    4: ("components", "4-4：录像 10 场全是散件（每场 8-11 个）"),
    5: ("completed", "5-4：录像 9 场全是成装（每场 9 个，5 场里有 1 个纹章）；Ray 11-30 的截图也是成装"),
    6: ("mixed", "6-4：录像 5 场里 4 场是 4 个散件 + 5 个成装，1 场全是成装"),
}
# The first carousel (1-1) holds no items: one unit hands every player a fixed reward (11 of 11 recorded games, e.g.
# "艾克为你提供1个【成装锻造器】", "提莫每阶段为你提供免费商店刷新次数").
RULE_FIRST = "1-1：没有装备，场上一个弈子给固定奖励（录像 11 局都是这样）"
RULE_UNKNOWN = "不确定：存帧里没有这个阶段的选秀"
KIND_NAMES = {"components": "散件", "completed": "成装", "mixed": "散件和成装都有"}
KIND_MIN_READ = 2  # icons read before the screen decides the kind (one read alone could be the one misread)


def _stage(text: Any) -> tuple[int, int] | None:
    try:
        a, b = str(text).split("-")[:2]
        return int(a), int(b)
    except (ValueError, AttributeError):
        return None


def carousel_stage(stage: Any, active: bool = False) -> str | None:
    """The carousel ``stage`` belongs to: its own at x-4 (1-1); the one coming at a round before it; while the carousel
    is on screen (``active``) and the stage still reads x-3 (the last write before it), x-4; 1-1 is always 1-1. None
    without a stage."""
    s = _stage(stage)
    if s is None:
        return None
    a, b = s
    if a == 1:
        return "1-1" if b <= 1 else "2-4"  # the first carousel is 1-1 itself, on screen or not (it holds no items)
    if b == 4 or (active and b == 3):
        return f"{a}-4"
    return f"{a}-4" if b < 4 else f"{a + 1}-4"


def rule_kind(stage: Any) -> dict[str, Any]:
    """What the carousel of ``stage`` (``carousel_stage``) holds by ``RULE``: {stage, kind (None: not known), basis}."""
    s = _stage(stage)
    if s == (1, 1):
        return {"stage": stage, "kind": None, "basis": RULE_FIRST}
    entry = RULE.get(s[0]) if s and s[1] == 4 else None
    return {"stage": stage, "kind": entry[0] if entry else None, "basis": entry[1] if entry else RULE_UNKNOWN}


def _class(iid: str, lk: Any) -> str:
    kind = lk.item_kind(iid)
    return "component" if kind == "component" else "completed" if kind in ("completed", "radiant") else kind


def screen_kind(offered: Sequence[dict[str, Any]]) -> str | None:
    """The kind the read icons show: "components" / "completed" (emblems and other items count with completed items)
    / "mixed"; None with fewer than KIND_MIN_READ icons."""
    if len(offered) < KIND_MIN_READ:
        return None
    comp = sum(o["count"] for o in offered if o["class"] == "component")
    rest = sum(o["count"] for o in offered) - comp
    return "components" if not rest else "completed" if not comp else "mixed"


# ------------------------------------------------------------------ what to take

# Utility items that do the same thing: of one group, one is enough (owner, 2026-11-30: "红霸符、鬼书、日炎；或者是轻语和
# 薄暮；这种功能一样的装备如果是有了一个就先不考虑再做了"). The groups of items.UTILITY_GROUPS (branch hc-utility, by the
# effect the Set 19 set data descriptions name: 重伤 / 灼烧, 护甲击碎, 魔抗击碎); used from there once it is merged.
UTILITY_GROUPS: dict[str, tuple[str, tuple[str, ...]]] = {
    "wound": ("重伤", ("DA_RedBuff", "DA_Morellonomicon", "DA_SunfireCape")),
    "sunder": ("护甲击碎", ("DA_LastWhisper", "DA_Evenshroud")),
    "shred": ("魔抗击碎", ("DA_VoidStaff", "DA_IonicSpark")),
}
WHY_NAMES = {"core": "主C 缺的出装", "utility": "功能装", "build": "出装棋子缺的出装", "fit": "目标阵容里常带", "none": "目标阵容用不上"}
NOTE_COMPLETED = ("成装选秀：先拿目标阵容主C 出装里还缺、手里散件又合不出的；其次手里还没有的那类功能装（重伤 / 护甲击碎 / 魔抗击碎，"
                  "一类有一件就够）；再其次其他出装棋子缺的。只给目标阵容成型棋盘里的出装棋子，过渡的挂件不给")
NOTE_COMPONENTS = "散件选秀：" + "先拿能和手里散件合成主C下一件装备的散件，其次按 Blitz 攻略的选秀顺序（选秀台上有的排前面）"


def _groups() -> dict[str, tuple[str, tuple[str, ...]]]:
    from . import items as items_mod

    return getattr(items_mod, "UTILITY_GROUPS", None) or UTILITY_GROUPS


def _group_of(iid: str, lk: Any) -> str | None:
    base = lk.base_item(iid)
    return next((g for g, (_n, ids) in _groups().items() if base in ids), None)


def _damage(items: Iterable[str], lk: Any) -> set[str]:
    """"ad" / "ap" the build's items lean to (items.ITEM_CLASS roles; both when tied or unknown)."""
    from .items import ITEM_CLASS

    count = Counter(r for i in items for r in ITEM_CLASS.get(lk.base_item(i), ((), ()))[0] if r in ("ad", "ap"))
    if not count or count["ad"] == count["ap"]:
        return {"ad", "ap"}
    return {"ad"} if count["ad"] > count["ap"] else {"ap"}


def _holders(comp: dict[str, Any], hand: dict[str, Any], lk: Any, bundle: dict[str, Any] | None) -> tuple[list[dict[str, Any]], list[str]]:
    """The target's item holders on its final board, the main carry first, each with the build items it lacks
    (``comps.item_match`` hands out my completed items) as many as its open slots: [{unit, name, role, main, tank,
    build, wants, room, fit}], and the units of the final board."""
    from . import comps as comps_mod
    from .items import ITEM_SLOTS, _fielded

    board = [u for u in hand.get("board") or [] if isinstance(u, dict) and u.get("id")]
    fielded = _fielded(board)
    final = [u.get("id") for u in comp.get("units") or [] if isinstance(u, dict) and u.get("id")]
    carriers = comp.get("carriers")
    if carriers is None:
        carriers = comps_mod.item_carriers(comp, comps_mod.unit_item_fits((bundle or {}).get("unit_items")), lk)
    carriers = [c for c in carriers if not c.get("unlockable") or c["id"] in fielded][: int(comps_mod.ITEM_HOLDERS_MAX)]
    held = comps_mod.held_items(None, hand, lk)
    match = comps_mod.item_match(dict(comp, carriers=carriers), held, lk, have=lambda uid: uid in fielded)
    out = []
    for c in carriers:
        uid = c["id"]
        if final and uid not in final:  # a unit holding items only until the comp is built: never named
            continue
        on = [str(i) for i in (fielded.get(uid) or {}).get("items") or [] if i]
        assigned = [a for a in match["assigned"] if a["to_unit"] == uid]
        staying = sum(1 for a in assigned if a.get("stays"))
        others = sum(1 for i in on if lk.item_kind(i) != "component") - staying
        has = Counter(lk.base_item(a["item"]) for a in assigned)
        wants = []
        for iid in c.get("build") or []:
            base = lk.base_item(iid)
            if has[base] > 0:
                has[base] -= 1
            else:
                wants.append(base)
        room = max(0, ITEM_SLOTS - len(assigned) - max(0, others))
        role = c.get("role") or ("main" if c.get("main") else "second")
        out.append({"unit": uid, "name": lk.unit_name(uid), "role": role, "main": bool(c.get("main")), "tank": bool(c.get("tank")),
                    "build": [lk.base_item(i) for i in c.get("build") or []], "wants": wants[:room], "room": room,
                    "fit": dict(c.get("fit") or {})})
    return out, final


def _row(iid: str, why: str, h: dict[str, Any] | None, lk: Any, text: str, offered: int | None, group: str | None = None) -> dict[str, Any]:
    name = lk.item_name(iid)
    row = {"id": iid, "name": name, "class": _class(iid, lk), "why": why, "why_name": WHY_NAMES[why], "group": group,
           "group_name": _groups()[group][0] if group else None, "unit": h["unit"] if h else None, "unit_name": h["name"] if h else None,
           "role": h["role"] if h else None, "main": bool(h and h["main"]), "offered": offered, "text": text}
    # the shape of a component row of items._carousel, so a page that reads ``order`` shows it as it is
    row.update(component=iid, guide_rank=None, completes=[],
               starts=[{"item": iid, "name": name, "unit": h["unit"], "unit_name": h["name"], "carry_rank": 0}] if h else [])
    return row


def completed_picks(offered: Sequence[dict[str, Any]] | None, comp: dict[str, Any] | None, hand: dict[str, Any] | None,
                    setdata: Any, bundle: dict[str, Any] | None = None) -> dict[str, Any]:
    """What to take at a carousel of completed items, best first: ``{picks: [row], others: [row], holders, missing}``.

    ``offered``: the icons read (``carousel_block``'s ``offered``), None when the screen was not read: then the picks
    are what to look for. A row: ``{id, name, class, why (core / utility / build / fit / none), why_name, group,
    group_name, unit, unit_name, role, main, offered (copies on the carousel; None: not read), text}`` plus the keys
    of a component row (``component`` = the id, ``starts`` = [{item, name, unit, unit_name}]) for a page that reads
    ``order`` as before. ``others``: offered items no holder of the final board takes (``why`` "fit" / "none").

    Order: 1. ``core``: the main carry's build items it lacks whose two components are not both in hand (the build
    order); 2. ``utility``: an item of a UTILITY_GROUPS group none of whose items I hold (nor 1. names), for the holder
    whose build lists it, else the holder the comp's boards give it most (``fit``), else a tank item for a tank holder
    and a damage item for the first holder whose build leans the same way (AD / AP); 3. ``build``: the other holders'
    lacking build items. Recipients are the target's item holders on its final board with a slot open."""
    from . import comps as comps_mod

    lk = comps_mod.Lookup(setdata)
    hand = hand or {}
    missing: list[str] = []
    if comp is None:
        return {"picks": [], "others": [], "holders": [], "missing": ["没有目标阵容：成装选秀不知道该给谁"]}
    comp = comps_mod.as_candidate(comp, lk)
    holders, _final = _holders(comp, hand, lk, bundle)
    if not holders:
        missing.append("目标阵容成型棋盘里没有出装棋子")
    on_screen = None if offered is None else Counter(lk.base_item(o["id"]) for o in offered for _ in range(int(o.get("count") or 1)))
    pool = Counter(on_screen) if on_screen is not None else None
    comps_held = Counter(r["id"] for r in comps_mod.held_items(None, hand, lk)["components"])
    have_groups = {g for g in (_group_of(r["id"], lk) for r in comps_mod.held_items(None, hand, lk)["completed"]) if g}
    picks: list[dict[str, Any]] = []

    def take(iid: str) -> int | None:
        if pool is None:
            return None
        if pool[iid] <= 0:
            return 0
        pool[iid] -= 1
        return on_screen[iid]

    room = {h["unit"]: h["room"] for h in holders}
    main = next((h for h in holders if h["main"]), None)
    for h in holders:  # 1. the main carry's, 3. the other holders' (after the utility items)
        if not h["main"]:
            continue
        for k, iid in enumerate(h["wants"]):
            parts = lk.composition(iid)
            if len(parts) == 2 and (comps_held[parts[0]] >= 2 if parts[0] == parts[1] else comps_held[parts[0]] >= 1 and comps_held[parts[1]] >= 1):
                comps_held.subtract(parts)  # the components in hand make it: the plan builds it, the carousel need not
                continue
            if room[h["unit"]] <= 0 or (pool is not None and pool[iid] <= 0):
                continue
            n = take(iid)
            room[h["unit"]] -= 1
            g = _group_of(iid, lk)
            if g:
                have_groups.add(g)
            picks.append(_row(iid, "core", h, lk, f"{h['name']}（主C）出装里还缺的第 {k + 1} 件", n, g))
    for g, (gname, ids) in _groups().items():  # 2. a utility item of a group not in hand
        if g in have_groups:
            continue
        named = None  # the holder of the group's first row: to look for (screen not read) every item of it is named
        for iid in ids:
            if iid not in lk.items or (pool is not None and pool[iid] <= 0):  # not in this set's data: not offered
                continue
            h = _utility_holder(iid, holders, room, lk) if named is None else _utility_holder(iid, holders, {**room, named: 1}, lk)
            if h is None:
                continue
            n = take(iid)
            if named is None:
                room[h["unit"]] -= 1
                named = h["unit"]
            picks.append(_row(iid, "utility", h, lk, f"{gname}：手里还没有这类功能装，给{h['name']}", n, g))
            if pool is not None:  # one of a group is enough
                break
        if named is not None:
            have_groups.add(g)
    for h in holders:
        if h["main"]:
            continue
        for iid in h["wants"]:
            g = _group_of(iid, lk)
            if g and g in have_groups:  # one of a group is enough
                continue
            if room[h["unit"]] <= 0 or (pool is not None and pool[iid] <= 0):
                continue
            n = take(iid)
            room[h["unit"]] -= 1
            if g:
                have_groups.add(g)
            picks.append(_row(iid, "build", h, lk, f"{h['name']}（{'坦克' if h['tank'] else '出装棋子'}）出装里还缺", n, g))
    others: list[dict[str, Any]] = []
    for iid, n in sorted((pool or Counter()).items()):
        if _class(iid, lk) == "component":
            continue
        for _ in range(max(0, n)):
            fit = max(((float((hh["fit"].get(iid) or [0])[0] or 0), hh) for hh in holders if room[hh["unit"]] > 0), key=lambda x: x[0], default=(0.0, None))
            if fit[1] is not None and fit[0] > 0:
                others.append(_row(iid, "fit", fit[1], lk, f"目标阵容里{fit[1]['name']}常带", on_screen[iid]))
            else:
                others.append(_row(iid, "none", None, lk, "目标阵容的出装棋子用不上", on_screen[iid]))
    if main is None and holders:
        missing.append("目标阵容的主C不在成型棋盘的出装棋子里")
    return {"picks": picks, "others": others, "holders": [{k: h[k] for k in ("unit", "name", "role", "main", "tank", "wants", "room")} for h in holders],
            "missing": missing}


def _utility_holder(iid: str, holders: list[dict[str, Any]], room: dict[str, int], lk: Any) -> dict[str, Any] | None:
    """Who takes a utility item: the holder whose build lists it, else the one the comp's boards give it most, else a
    tank item for the first tank holder and a damage item for the first holder whose build leans the same way."""
    from .items import ITEM_CLASS

    open_ = [h for h in holders if room.get(h["unit"], 0) > 0]
    for h in open_:
        if iid in h["build"]:
            return h
    fits = [(float((h["fit"].get(iid) or [0])[0] or 0), h) for h in open_]
    best = max(fits, key=lambda x: x[0], default=(0.0, None))
    if best[1] is not None and best[0] > 0:
        return best[1]
    roles = set(ITEM_CLASS.get(iid, ((), ()))[0])
    if lk.tank_item(iid) or roles == {"tank"}:
        return next((h for h in open_ if h["tank"]), None)
    return next((h for h in open_ if not h["tank"] and roles & _damage(h["build"], lk)), None)


def carousel_block(base: dict[str, Any] | None, *, read: dict[str, Any] | None, stage: Any, active: bool,
                   target_comp: dict[str, Any] | None, hand: dict[str, Any] | None, setdata: Any,
                   bundle: dict[str, Any] | None = None) -> dict[str, Any]:
    """The panel's ``items.carousel``: ``base`` (``items._carousel``: the component advice) with what the carousel
    offers and what to take from it.

    ``read``: the screen reader's last result while the carousel is on (``read_carousel`` with the HUD ``stage`` it
    was read at), None when not read; ``stage``: the HUD stage (else the last write's); ``active``: TFT.log shows the
    carousel screen now. Fields added to ``base`` (whose ``order``, ``guide``, ``held``, ``source`` keep their meaning
    for components; ``order`` becomes what to take at this carousel):

    * ``stage``: the carousel these fields are about ("5-4"; ``carousel_stage``), None without a stage;
    * ``kind``: "components" | "completed" | "mixed" | None (not known); ``kind_name``; ``kind_source``: "screen"
      (KIND_MIN_READ+ icons read) | "rule" (``RULE``) | None; ``rule``: {stage, kind, basis} (``rule_kind``);
    * ``offered``: the items read on the carousel, [{id, name, class (component / completed / emblem / ...), count,
      score}] by count, None when not read; ``screen``: {read, n, confidence, stage, at};
    * ``components``: the component rows (``base["order"]``) each with ``offered`` (copies read; None: not read), those
      read first;
    * ``completed``: ``completed_picks``' ``picks`` (with screen reads, only what is offered), ``completed_others``: offered
      completed items nobody of the final board takes, ``holders``: the final board's holders and what they lack;
    * ``order``: what to take now, in the shape of a component row (``component`` = the id to take, ``name``,
      ``starts[0]`` = {unit_name, name} for "给 ..."): the completed picks for a completed carousel, the offered
      completed picks then the offered components for a mixed one, the component rows otherwise;
    * ``headline``: one line ("选秀是成装：先拿 X 给 Y"), ``missing``, ``note``."""
    from . import comps as comps_mod

    lk = comps_mod.Lookup(setdata)
    out = dict(base or {"order": [], "guide": [], "held": [], "source": None})
    cstage = carousel_stage(stage, active)
    rule = rule_kind(cstage)
    offered = None
    value = (read or {}).get("value") if isinstance(read, dict) else None
    if value:
        counts = Counter(lk.base_item(h["id"]) for h in value)
        best = {}
        for h in value:
            b = lk.base_item(h["id"])
            best[b] = max(best.get(b, 0.0), float(h.get("score") or 0.0))
        offered = [{"id": i, "name": lk.item_name(i), "class": _class(i, lk), "count": n, "score": round(best[i], 3)}
                   for i, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]
    kind_screen = screen_kind(offered or [])
    kind = kind_screen or rule["kind"]
    out.update(stage=cstage, kind=kind, kind_name=KIND_NAMES.get(kind) if kind else None,
               kind_source="screen" if kind_screen else ("rule" if rule["kind"] else None), rule=rule, offered=offered,
               screen={"read": bool(value), "n": len(value or []), "confidence": (read or {}).get("confidence") if value else None,
                       "stage": (read or {}).get("stage"), "at": (read or {}).get("at")})
    comp_rows = [dict(r) for r in out.get("order") or []]
    on = Counter({o["id"]: o["count"] for o in offered or []})
    for r in comp_rows:
        r["offered"] = on.get(r.get("component"), 0) if offered is not None else None
    if offered is not None:
        comp_rows.sort(key=lambda r: 0 if r["offered"] else 1)  # stable: the component order among those read
    out["components"] = comp_rows
    want_completed = kind in ("completed", "mixed")
    picks = completed_picks(offered if offered is not None else None, target_comp, hand, setdata, bundle) if want_completed else None
    out["completed"] = (picks or {}).get("picks") or []
    out["completed_others"] = (picks or {}).get("others") or []
    out["holders"] = (picks or {}).get("holders") or []
    missing = list(out.get("missing") or []) + list((picks or {}).get("missing") or [])
    if kind == "completed":
        out["order"] = out["completed"]
        out["note"] = NOTE_COMPLETED
    elif kind == "mixed":  # the components read on it, or (by the rule alone, nothing read) the component order
        out["order"] = out["completed"] + [r for r in comp_rows if r["offered"] or offered is None]
        out["note"] = NOTE_COMPLETED + "；" + NOTE_COMPONENTS
    elif kind is None and cstage == "1-1" and offered is None:  # the first carousel holds no items (``RULE_FIRST``)
        out["order"] = []
        out["note"] = RULE_FIRST
    else:
        out["order"] = comp_rows
        out["note"] = NOTE_COMPONENTS if kind == "components" else NOTE_COMPONENTS + f"（{rule['basis']}，按散件给）"
    if kind is None and not (cstage == "1-1" and offered is None):
        missing.append(f"{cstage or '这个'}选秀是散件还是成装：{rule['basis']}，屏幕也没读到，按散件给")
    out["missing"] = missing
    out["headline"] = _headline(out)
    return out


def _headline(out: dict[str, Any]) -> str | None:
    kind, first = out.get("kind"), (out.get("order") or [None])[0]
    head = f"{out.get('stage') or ''}选秀是{KIND_NAMES[kind]}" if kind else f"{out.get('stage') or ''}选秀"
    src = "（读屏）" if out.get("kind_source") == "screen" else "（按阶段）" if out.get("kind_source") == "rule" else "（散件还是成装不确定）"
    if not first:
        if out.get("stage") == "1-1" and not out.get("offered"):
            return "1-1选秀没有装备：场上一个弈子给固定奖励"
        return head + src + ("：台上没有目标阵容要的" if out.get("offered") else "")
    who = first.get("unit_name") or ((first.get("starts") or [{}])[0].get("unit_name"))
    return head + src + f"：先拿{first['name']}" + (f" 给{who}" if who else "")

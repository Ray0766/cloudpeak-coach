"""Patch-day self-check: every screen reading the live loop does, run once on one frame.

    python -m cloudpeak selfcheck                       the game window as it is now
    python -m cloudpeak selfcheck shot.jpg              a saved frame
    python -m cloudpeak selfcheck logs/frames/manual    every image of a folder, then a table per reading
    ... --json                                          the same as JSON
    ... --annotate out.png                              the frame with every region drawn (a folder for a folder)
    ... --expect planning | offer | armory              say what the frame shows
    python -m cloudpeak selfcheck --capture             the window capture on the open game instead (cloudpeak.capcheck)

For each reading it says whether it was read, the value, where it looked (fractions of the frame and
pixels) and what it found there. A client update that moves or renames something shows here as one line
"没读到" with the place to look at, instead of as a game without advice.

Whether a reading is *expected* on a frame is decided as the live loop decides it
(``readings.hud_observations``): by another reading of the same part of the screen, never by the reading
itself. One frame cannot tell planning from a fight, so the two readings only a planning frame of the
player's own board shows (the next-opponent marks, the picked-augment box) are judged only under
``--expect planning``, which also says the bottom bar and the player list are up: every reading is then
expected. On patch day: run it during planning with ``--expect planning``.

A frame passes only when the check could judge it (``verdict``): a frame of which nothing of the bottom bar was
read has no witness that the bar is there, so without ``--expect`` it is neither a pass nor a miss ("unjudged":
a carousel looks like that, and so does a client update that moved the whole bar); a frame of which nothing at
all was read is no pass either ("nothing": an empty item bench alone is ten dark slots, which a black image has
too).

The panel reads two files of the client beside the screen, and a client update can change them as well: TFT.log
(which game is on, its phase, what was bought) and TFTEoGStats.json (every player's board and health, rewritten
each combat round). ``client_files`` runs the panel's own readers on both and the report ends with a row for
each: found or not, what was recognised, how old. With the game window (no path) and a game on screen they are
judged like the readings (a log that names no game in progress is a miss); with an image or a folder they are
only looked at, since the files are this machine's now and the image is not.

Exit code: 0 every expected reading was read and the bottom bar was judged (or ``--expect`` said what the frame
is); 1 a reading was not read (a folder: some reading was read on none of the frames it was expected on), or
nothing at all was read; 2 the check could not run or could not judge (no game window, no image, a file that
is no image, no frame with the bottom bar and no ``--expect``). A folder's files that cannot be decoded (the
live loop may be writing one) are skipped and listed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import perceive as P
from . import vision as V
from .readings import AUGMENT_FROM, BY_KEY, VIA_NAMES, hud_observations, marks_observation, stage_tuple

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
FILE_NAMES = {"log": "客户端日志 TFT.log", "eog": "结算文件 TFTEoGStats.json"}
# the kinds of log lines the panel lives on (clientlog.parse_line), as the report counts them
LOG_EVENTS = (("phase", "阶段"), ("purchase", "买棋子"), ("star_up", "升星"), ("ui", "选秀 / 军械库界面"), ("lobby", "进出对局"))
# The client rewrites TFTEoGStats.json every combat round. In a real log of 2026-11-26 two fights of one game
# end at most 121 s apart (52 rounds of two games); more than twice that with no write during a game is said.
EOG_STALE_S = 300.0
STATUS = {"ok": "读到", "derived": "推出", "missing": "没读到", "absent": "不在画面", "skipped": "没法查"}
SCENES = {"offer": "海克斯三选一", "hud": "备战 / 战斗（底栏在）", "stage_only": "只有顶栏（选秀、1-2 回合、转场）", "none": "不像对局画面"}
EXPECT = ("auto", "planning", "offer", "armory")
# what a check comes to, and its exit code: every expected reading read / one not read / nothing read at all /
# the bottom bar could not be judged
VERDICTS = {"ok": 0, "missing": 1, "nothing": 1, "unjudged": 2}
BAR_KEYS = ("gold", "level", "xp", "odds", "shop")
ASPECT = 16 / 9  # every position is a fraction of a 16:9 frame
ASPECT_TOL = 0.01
# Under this size nothing is read and no reader is run (a 1x1 image stopped the bench reader with an OpenCV error):
# half of the smallest frame the readers were run on (720p, 10 of 11 readings); the bar's digits would be under 8 px tall.
MIN_FRAME = (640, 360)
CHECK_KEYS = ("stage", "gold", "level", "xp", "odds", "shop", "hp", "streak", "offer", "augments", "bench", "marks", "armory")
# How well the bench reader named items the last time it was measured, said beside a bench reading of one frame and
# once under a folder's table (not on every frame): measured on the labelled set of vision.ITEM_MIN (every filled
# item-bench slot of the 288 saved frames, labelled by eye, both parts). The held-out part alone: components 209/209,
# completed items 10/10, the rest 213/217 (4 slots of a Heartsteel selector, scoring 0.679-0.681, under ITEM_MIN,
# unread). The 834 slots are fewer items seen on frame after frame: counted once per game and item, 31 components,
# 13 completed items, 15 others. A past measurement, not this frame's: on a patch day the icons may have changed.
BENCH_MEASURED = ("识别率是上次实测的（2026-11-29，不是这一次读数的结论；补丁后图标可能变了）：logs/frames 288 张存图里人工标注的 834 格次"
                  "（是几十件装备在相邻的帧里反复出现：同一局同一种算一件，散件 31、成装 13、其余 15），散件 281/281、成装 20/20 认对，"
                  "其余（消耗品、选择器）529/533（4 格没认出），没有一格认成别的装备")
# BGR, for the annotated image
COLOURS = {"ok": (80, 200, 80), "derived": (60, 200, 230), "missing": (60, 60, 240), "absent": (150, 150, 150), "skipped": (150, 150, 150)}
Box = tuple[float, float, float, float]


@dataclass
class Check:
    key: str
    name: str
    status: str  # ok | derived | missing | absent | skipped
    value: Any = None
    text: str = ""  # the value in words
    box: Box | None = None  # where it looked, fractions of the frame
    detail: str = ""  # what it found there
    warn: str = ""  # read, but something about it needs a look

    def to_dict(self, w: int, h: int) -> dict[str, Any]:
        b = self.box
        px = [round(b[0] * w), round(b[1] * h), round(b[2] * w), round(b[3] * h)] if b else None
        return {"key": self.key, "name": self.name, "status": self.status, "status_text": STATUS[self.status], "value": self.value,
                "text": self.text, "box": [round(v, 4) for v in b] if b else None, "px": px, "detail": self.detail, "warn": self.warn}


def _union(*boxes: Box) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def reader_boxes(cfg: dict[str, Any]) -> dict[str, Box]:
    """Where each reading looks (fractions of a 16:9 frame), from the readers' own constants."""
    aug_half = (V.AUG_MAX_ICONS * V.AUG_PITCH_PX / 2 + V.AUG_EDGE_PX) / 1920
    return {
        "stage": P.STAGE_BOX,
        "gold": _union(P.GOLD_COIN_WINDOW, P.GOLD_BOX),
        "level": P.LEVEL_BOX,
        "xp": P.XP_BOX,
        "odds": P.ODDS_BOX,
        "shop": P.SHOP_BOX,
        "hp": P.HP_BOX,
        "streak": _union(P.STREAK_ICON, P.STREAK_ROI),
        "offer": tuple(float(v) for v in cfg["ocr"]["roi"]),  # type: ignore[dict-item]
        "augments": (V.AUG_CENTER[0] - aug_half, V.AUG_BOX_ROWS[0] / V.REF_H, V.AUG_CENTER[0] + aug_half, V.AUG_BOX_ROWS[1] / V.REF_H),
        "bench": (V.BENCH_X, V.BENCH_Y0, V.BENCH_X + V.BENCH_PX / 1920, V.BENCH_Y0 + (V.BENCH_SLOTS - 1) * V.BENCH_PITCH + V.BENCH_PX / V.REF_H),
        "marks": V.MARK_STRIP,
        "armory": V.ARMORY_ROI,
    }


def _texts(lines: Any, box: Box, w: int, h: int, limit: int = 4) -> str:
    """The OCR texts whose centre is in ``box``, for "what it found there"."""
    out = []
    for ln in lines or []:
        cx, cy = (ln.box[0] + ln.box[2]) / 2 / w, (ln.box[1] + ln.box[3]) / 2 / h
        if box[0] <= cx <= box[2] and box[1] <= cy <= box[3]:
            out.append(ln.text.strip())
    return " | ".join(out[:limit])


class Checker:
    """The readers, built once (OCR models and icon templates), and ``check(image)``."""

    def __init__(self, cfg: dict[str, Any], setdata: Any, ocr: Any = None, icons: bool = True) -> None:
        from .matcher import AugmentMatcher
        from .ocr import OcrEngine

        self.cfg = cfg
        self.setdata = setdata
        self.locales = tuple(cfg["set"]["locales"])
        self.ocr = ocr or OcrEngine(int(cfg["ocr"]["threads"]), int(cfg["ocr"]["det_limit"]), float(cfg["ocr"]["min_conf"]))
        self.reader = P.HudReader(self.ocr, setdata.champions, locales=self.locales)
        self.matcher = AugmentMatcher(setdata.augments, locales=self.locales)
        self.armory_matcher = V.armory_matcher(setdata)
        items = {**V.load_icons("items"), **V.load_icons("armory_items")} if icons else {}
        augs = V.load_icons("augments") if icons else {}
        self.item_tm = V.prepare_item_icons(items) if items else {}
        self.aug_tm = V.prepare_augment_icons(augs) if augs else {}
        self.names: dict[str, str] = {}
        for group in (setdata.champions, setdata.items, setdata.armory_items, setdata.augments):
            for x in group:
                self.names[x.id] = x.name(self.locales[0])
        self.boxes = reader_boxes(cfg)
        self._others = 0  # numbers read in the other players' HP column of the frame being checked

    # ------------------------------------------------------------ one frame

    def check(self, image: np.ndarray, expect: str = "auto") -> dict[str, Any]:
        """Every reading on one BGR frame: ``{size, aspect_ok, scene, scene_text, checks: [Check.to_dict], read:
        [key], missing: [key], warnings: [str], verdict, ok}`` (``verdict``: a key of ``VERDICTS``; ``ok``: it is
        "ok")."""
        from .live import analyze_image

        h, w = image.shape[:2]
        if w < MIN_FRAME[0] or h < MIN_FRAME[1]:  # too small to be a game frame: nothing to read, no reader run
            checks = [Check(key, BY_KEY[key].name, "absent", box=self.boxes[key]) for key in CHECK_KEYS]
            note = f"画面只有 {w}x{h}：小于 {MIN_FRAME[0]}x{MIN_FRAME[1]}，读不出字，没有检查"
            return {"size": [w, h], "aspect_ok": True, "small": True, "scene": "none", "scene_text": SCENES["none"], "expect": expect,
                    "checks": [c.to_dict(w, h) for c in checks], "read": [], "missing": [], "warnings": [note], "verdict": "nothing", "ok": False}
        hud = self.reader.read(image)
        lines = self.reader.last_lines
        _, offer = analyze_image(image, self.ocr, self.matcher, self.cfg)
        bar = hud.bar()
        scene = "offer" if offer is not None else ("hud" if any(bar.values()) else ("stage_only" if hud.stage else "none"))
        planning = expect == "planning"
        # The local HP is read only with three others' HP in view (perceive.parse_hud). One frame cannot tell
        # a list under a tooltip from a list that is not read: the others' HP digits in their column are the
        # witness (told it is a planning frame, the list is expected whatever was read).
        self._others = hud.others_seen
        obs = {key: (expected, read, via) for key, expected, read, via in hud_observations(hud, planning=planning, list_up=True if planning else None)}
        checks = [self._hud_check(key, hud, obs[key], image, lines) for key in ("stage", "gold", "level", "xp", "odds", "shop", "hp", "streak")]
        up = planning or any(bar.values())
        checks.append(self._offer_check(offer, expect))
        checks.append(self._augments_check(image, hud, planning))
        checks.append(self._bench_check(image, up))
        checks.append(self._marks_check(image, hud, lines.get("right"), planning))
        checks.append(self._armory_check(image, expect))
        bench = next(c for c in checks if c.key == "bench")
        if bench.status == "ok" and not bench.value and not any(c.status in ("ok", "derived") for c in checks if c is not bench):
            # ten dark slots and nothing else on the frame: a black image reads the same
            bench.status, bench.text, bench.warn = "absent", "", ""
            bench.detail = "十格都是暗的，画面上又没有别的读数：黑画面也是这样，不算读到"
        missing = [c.key for c in checks if c.status == "missing"]
        warnings = [f"{c.name}：{c.warn}" for c in checks if c.warn]
        aspect_ok = abs(w / h - ASPECT) <= ASPECT_TOL * ASPECT
        if not aspect_ok:
            warnings.insert(0, f"画面是 {w}x{h}，不是 16:9：读屏的位置都按 16:9 标定，别的比例会读偏")
        read = [c.key for c in checks if c.status in ("ok", "derived")]
        if missing:
            verdict = "missing"
        elif not read:
            verdict = "nothing"
        elif expect == "auto" and scene not in ("hud", "offer"):
            verdict = "unjudged"  # nothing of the bottom bar was read: no witness that it is there, none that it is not
        else:
            verdict = "ok"
        return {"size": [w, h], "aspect_ok": aspect_ok, "scene": scene, "scene_text": SCENES[scene], "expect": expect,
                "checks": [c.to_dict(w, h) for c in checks], "read": read, "missing": missing, "warnings": warnings,
                "verdict": verdict, "ok": verdict == "ok"}

    def _status(self, o: tuple[bool, bool, Any]) -> str:
        expected, read, via = o
        if read:
            return "derived" if via else "ok"
        return "missing" if expected else "absent"

    def _hud_check(self, key: str, hud: Any, o: tuple[bool, bool, Any], image: np.ndarray, lines: dict[str, Any]) -> Check:
        from .econ import XP_TO_NEXT, level_candidates
        from .pool import SHOP_ODDS

        h, w = image.shape[:2]
        c = Check(key, BY_KEY[key].name, self._status(o), box=self.boxes[key])
        if key == "stage":
            c.value, c.text = hud.stage, hud.stage or ""
            c.detail = "顶栏文字「" + _texts(lines.get("top"), P.TOP_ROI, w, h) + "」"
        elif key == "gold":
            score = self.reader.coin_score(image)
            c.value, c.text = hud.gold, "" if hud.gold is None else str(hud.gold)
            if score is None:
                c.detail = "没有金币图标的模板（data/ext/icons/hud/coins.png），金币不读：运行 setup 或 icons sync"
            else:
                c.detail = f"金币图标匹配 {score:.2f}（门槛 {P.GOLD_COIN_MIN:.2f}）"
            if hud.gold is None and score is not None:
                c.detail += "：图标在，数字没读出" if score >= P.GOLD_COIN_MIN else "：图标没认出（被弹窗挡住，或客户端换了图标）"
                found = _texts(lines.get("bottom"), P.GOLD_BOX, w, h)
                c.detail += f"；金币位置的文字「{found}」" if found else ""
        elif key == "level":
            c.value, c.text = hud.level, "" if hud.level is None else str(hud.level)
            bits = [f"徽标处的文字「{hud.level_text}」" if hud.level_text else "徽标处没读到文字"]
            cands = level_candidates(hud.odds, hud.xp)
            if "xp" in cands:
                bits.append(f"经验条 {hud.xp[0]}/{hud.xp[1]} 对应 {'/'.join(map(str, sorted(cands['xp'])))} 级")
            if "odds" in cands:
                bits.append(f"概率条对应 {'/'.join(map(str, sorted(cands['odds'])))} 级")
            if o[2]:
                c.text += f"（由{VIA_NAMES.get(o[2], o[2])}得出）"
            elif hud.level_source == "badge?":
                bits.append("徽标处只有一个数字，没有标签，也没有读到能核对它的经验条 / 概率条")
            c.detail = "；".join(bits)
            if hud.level_conflict:
                took = "取了两条指向的等级" if hud.level != hud.level_conflict["badge"] else "以徽标为准"
                c.warn = (f"徽标读成 {hud.level_conflict['badge']}，和经验条 / 概率条对不上，{took}：徽标被挡住一部分、或刚升级概率条还没跟上时会这样；"
                          "每一帧都这样的话，是新赛季的升级经验表或概率表变了（econ.XP_TO_NEXT、pool.SHOP_ODDS）")
        elif key == "xp":
            c.value, c.text = hud.xp, "" if hud.xp is None else f"{hud.xp[0]}/{hud.xp[1]}"
            c.detail = "经验位置的文字「" + _texts(lines.get("bottom"), _union(P.LEVEL_BOX, P.XP_BOX), w, h) + "」"
            if hud.xp is not None and hud.xp[1] not in XP_TO_NEXT.values():
                c.warn = f"升级所需 {hud.xp[1]} 不在升级经验表里（econ.XP_TO_NEXT）"
        elif key == "odds":
            c.value, c.text = hud.odds, "" if hud.odds is None else "/".join(map(str, hud.odds))
            c.detail = "概率条的文字「" + _texts(lines.get("bottom"), P.ODDS_BOX, w, h, 6) + "」"
            if hud.odds is not None and tuple(hud.odds) not in SHOP_ODDS.values():
                c.warn = "这一行不在概率表里（pool.SHOP_ODDS）"
        elif key == "shop":
            c.value = list(hud.shop)
            slots = []
            for uid, text, blank in zip(hud.shop, hud.shop_text, hud.shop_blank):
                slots.append(self.names.get(uid, uid) if uid else ("空" if blank or not text else f"?{text}"))
            c.text = "、".join(slots) if any(hud.shop) else ""
            unknown = [t for uid, t in zip(hud.shop, hud.shop_text) if t and not uid]
            c.detail = "五格名字「" + " | ".join(t or "-" for t in hud.shop_text) + "」"
            if unknown:
                c.warn = "「" + "、".join(unknown) + "」没对上棋子名：静态数据要重新 sync，或客户端语言不在 config 的 set.locales 里"
        elif key == "hp":
            c.value, c.text = hud.hp, "" if hud.hp is None else str(hud.hp)
            others = hud.others_hp or []
            c.detail = f"其他玩家血量 {' '.join(map(str, others))}" if others else f"其他玩家的血量那一列读到 {self._others} 个数"
            c.detail += "（自己的血量是列表里字更大的那个）"
            if hud.hp is None and c.status == "absent":
                c.detail += "；列表被挡住，或剩下不到 3 个对手时不读"
        elif key == "streak":
            sign = P.streak_sign(image)
            c.value = hud.streak
            c.text = "" if hud.streak is None else (f"连胜 {hud.streak}" if hud.streak > 0 else f"连败 {-hud.streak}")
            c.detail = "火焰图标：" + {1: "橙色（连胜）", -1: "蓝色（连败）", None: "没亮（没有连胜 / 连败，或图标颜色变了）"}[sign]
        return c

    def _offer_check(self, offer: Any, expect: str) -> Check:
        c = Check("offer", BY_KEY["offer"].name, "absent", box=self.boxes["offer"])
        if offer is not None:
            c.status = "ok"
            c.value = [m.augment_id for m in offer.options]
            c.text = "、".join(self.names.get(m.augment_id, f"?{m.ocr_text}") if m.augment_id else f"?{m.ocr_text}" for m in offer.options)
        elif expect == "offer":
            c.status = "missing"
            c.detail = "没有一排对得上海克斯名字的文字：静态数据要重新 sync，或客户端语言不在 config 的 set.locales 里"
        return c

    def _augments_check(self, image: np.ndarray, hud: Any, planning: bool) -> Check:
        """The picked-augment box follows the board: in a fight on another board, while scouting or under a
        panel it is not where it is read, so a frame without it is a miss only when told it is a planning frame."""
        c = Check("augments", BY_KEY["augments"].name, "absent", box=self.boxes["augments"])
        if not self.aug_tm:
            c.status, c.detail = "skipped", "没有海克斯图标缓存：先运行 python -m cloudpeak icons sync"
            return c
        res = V.read_augments(image, self.aug_tm, None, self.names)
        st = stage_tuple(hud.stage)
        if res.get("value") is not None:
            c.status, c.value = "ok", [a.get("id") or a.get("ids") or a.get("candidates") for a in res["value"]]
            c.text = "、".join(a.get("name") or "?" for a in res["value"])
            if any(not a.get("ids") for a in res["value"]):
                c.warn = "有图标没认准：图标缓存要重新 icons sync"
        elif planning and (st is None or st >= AUGMENT_FROM):
            c.status = "missing"
        c.detail = f"图标框里 {res.get('count', 0)} 个图标" + ("" if res.get("value") is not None else "（" + str(res.get("note") or "").split("；")[-1] + "）")
        if c.status == "absent":
            c.detail += "；2-1 选过海克斯之后、自己棋盘的备战画面上才有：要确认就在备战时加 --expect planning"
        return c

    def _bench_check(self, image: np.ndarray, up: bool) -> Check:
        c = Check("bench", BY_KEY["bench"].name, "absent", box=self.boxes["bench"])
        res = V.read_item_bench(image, self.item_tm or None, self.names)
        if res.get("value") is not None:
            filled = [s for s in res["value"] if not s["empty"]]
            c.status, c.value = "ok", [s.get("id") for s in filled]
            c.text = f"{len(filled)} 件" + ("：" + "、".join(s.get("name") or "?" for s in filled) if filled and self.item_tm else "")
            if self.item_tm:
                c.detail = BENCH_MEASURED
            if not self.item_tm:
                c.warn = "没有装备图标缓存，只看得出有几件：先运行 python -m cloudpeak icons sync"
            elif any(not s.get("id") for s in filled):
                c.warn = f"{sum(1 for s in filled if not s.get('id'))} 格的图标没认出（?）：新装备的话重新 icons sync"
        elif up:
            c.status, c.detail = "missing", "左边一列十格既不空也认不出图标：装备栏挪了位置，或图标缓存要重新 icons sync"
        return c

    def _marks_check(self, image: np.ndarray, hud: Any, right_lines: Any, planning: bool) -> Check:
        """The marks go once the fight starts, and one frame cannot tell planning from a fight: a readable list
        without a mark is a miss only when told it is a planning frame (of a round with a player fight)."""
        c = Check("marks", BY_KEY["marks"].name, "absent", box=self.boxes["marks"])
        res = V.read_opponent_marks(image, right_lines)
        _, expected, read, _ = marks_observation(hud.stage, res, planning)
        marks = res.get("value") or []
        if read:
            c.status, c.value = "ok", len(marks)
            # by their HP, not their names: this report gets pasted into bug reports
            hps = [str(m["hp"]) for m in marks if m.get("hp") is not None]
            c.text = f"{len(marks)} 人" + ("（血量 " + "、".join(hps) + "）" if hps else "")
        elif res.get("icon_missing"):
            c.status = "missing" if expected else "absent"
            c.detail = "没有交叉双剑图标的模板（data/ext/icons/hud/swords.png），对手标记不读：运行 setup 或 icons sync"
        elif expected:
            c.status, c.detail = "missing", "玩家列表读得到，但这个有玩家对战的回合的备战画面上没有一个交叉双剑标记：图标可能换了"
        else:
            c.detail = "玩家列表" + ("读得到" if res.get("list_visible") else "没读全") + "，没有标记；开打之后、野怪回合前、选秀时都没有：要确认就在备战时加 --expect planning"
        return c

    def _armory_check(self, image: np.ndarray, expect: str) -> Check:
        c = Check("armory", BY_KEY["armory"].name, "absent", box=self.boxes["armory"])
        res = V.read_armory(image, self.ocr, self.armory_matcher)
        if res.get("value") is not None:
            c.status, c.value = "ok", [o.get("ids") for o in res["value"]]
            c.text = "、".join(self.names.get(o["ids"][0], o["text"]) if o.get("ids") else f"?{o['text']}" for o in res["value"])
        elif expect == "armory":
            c.status, c.detail = "missing", f"面板上没找到标题「{V.ARMORY_TITLE}」"
        return c


# ------------------------------------------------------------------ the client's own files


def client_paths() -> tuple[Path, Path]:
    """Where the client writes its log and its end-of-game file: the paths the live loop reads."""
    from .clientlog import CLIENT_LOG
    from .games import EOG_PATH

    return CLIENT_LOG, EOG_PATH


def _short(path: Path) -> str:
    """The path without the user's own folder (this report gets pasted into bug reports)."""
    import os

    base, text = os.environ.get("LOCALAPPDATA") or "", str(path)
    return "%LOCALAPPDATA%" + text[len(base):] if base and text.lower().startswith(base.lower()) else text


def _ago(seconds: float) -> str:
    s = max(0.0, seconds)
    if s < 90:
        return f"{int(s)} 秒前"
    if s < 5400:
        return f"{int(s // 60)} 分钟前"
    return f"{int(s // 3600)} 小时前" if s < 172800 else f"{int(s // 86400)} 天前"


def client_files(log_path: Path, eog_path: Path, *, game_on: bool = False, now: float | None = None) -> list[dict[str, Any]]:
    """TFT.log and TFTEoGStats.json as two rows like a reading's: ``{key, name, path, status, status_text, text,
    detail, warn}``, read with the panel's own readers (``clientlog.ClientLog``, ``games.read_eog``). ``game_on``:
    a game is on screen now, so a file that is not there, or a log without a game in progress, is a miss
    ("missing"); otherwise such a file is only said ("skipped"). No game id, account or player name is printed."""
    import time
    from collections import Counter

    from .clientlog import ClientLog
    from .games import eog_player_list, read_eog

    now = time.time() if now is None else now
    away = "missing" if game_on else "skipped"
    rows = []

    row: dict[str, Any] = {"key": "log", "name": FILE_NAMES["log"], "path": _short(log_path), "status": away, "text": "没找到", "detail": "", "warn": ""}
    log = ClientLog(log_path)
    events = log.poll()
    if not log.available:
        row["detail"] = "没有这个文件：没开过客户端的机器上是这样；开着对局还这样，是日志换了地方"
    else:
        kinds = Counter(e.kind for e in events)
        last = max((e.ts for e in events if e.ts), default=None)
        counts = "、".join(f"{name} {kinds[k]}" for k, name in LOG_EVENTS if kinds[k])
        try:
            size = f"{log_path.stat().st_size / 1e6:.1f} MB；"
        except OSError:
            size = ""
        row["detail"] = size + f"认出 {sum(kinds.values())} 条记录" + (f"（{counts}）" if counts else "") + (f"，最后一条 {_ago(now - last)}" if last else "")
        if log.current is not None:
            row["status"], row["text"] = "ok", "正在对局中" + (f"，阶段 {log.phase}" if log.phase else "")
            if not kinds["phase"]:
                row["warn"] = "认出了对局，却没有一条阶段记录（Phase[ETFTPhaseType::…]）：备战和战斗分不清，对手标记和已选海克斯不会被点名"
        elif game_on:
            row["status"], row["text"] = "missing", "日志里没有正在进行的对局"
            row["detail"] += "；画面上是对局而日志不认：进入对局的那几行可能变了，面板会当作不在对局中"
        else:
            row["status"], row["text"] = "ok", "读得到，现在不在对局中"
        if not events:
            row["warn"] = "一条记录都没认出：日志的格式可能变了"
    rows.append(row)

    row = {"key": "eog", "name": FILE_NAMES["eog"], "path": _short(eog_path), "status": away, "text": "没找到", "detail": "", "warn": ""}
    try:
        mtime: float | None = eog_path.stat().st_mtime
    except OSError:
        mtime = None
    if mtime is None:
        row["detail"] = "没有这个文件：还没打过一局的机器上是这样"
    else:
        eog = read_eog(eog_path)
        if eog is None:  # the client may be writing it this instant: once more
            time.sleep(0.3)
            eog = read_eog(eog_path)
        age = _ago(now - mtime)
        if eog is None:
            row["text"], row["detail"] = "解析不了", f"最后写入 {age}；不是面板认得的格式（statsBlock.players）：格式变了，或文件坏了"
        else:
            row["status"], row["text"], row["detail"] = "ok", f"{len(eog_player_list(eog))} 个玩家的记录", f"最后写入 {age}"
            if game_on and now - mtime > EOG_STALE_S:
                row["warn"] = "对局中每个战斗回合都会重写它，这么久没动：这一局的棋盘和血量拿不到（开局头两个回合属正常）"
    rows.append(row)
    for r in rows:
        r["status_text"] = STATUS[r["status"]]
    return rows


def render_files(files: list[dict[str, Any]], counted: bool) -> list[str]:
    """The two client files as lines of the report (``counted``: they are part of the conclusion)."""
    if not files:
        return []
    out = ["客户端文件（面板除了读屏还读这两个" + ("" if counted else "；这次只是顺带看一眼，不计入结论") + "）"]
    for f in files:
        out.append(f"[{f['status_text']}] {f['name']}" + (f"：{f['text']}" if f["text"] else ""))
        out.append("        " + f["path"] + ("；" + f["detail"] if f["detail"] else ""))
        if f["warn"]:
            out.append("        注意：" + f["warn"])
    return out


# ------------------------------------------------------------------ output


def render(result: dict[str, Any], title: str) -> list[str]:
    """The result of one frame as lines of text."""
    w, h = result["size"]
    out = [f"补丁日自检：{title}（{w}x{h}）", f"画面：{result['scene_text']}" + ("" if result["expect"] == "auto" else f"；按 --expect {result['expect']} 检查")]
    for c in result["checks"]:
        head = f"[{c['status_text']}] {c['name']}" + (f"：{c['text']}" if c["text"] else "")
        out.append(head)
        if c["status"] in ("absent", "skipped") and not c["detail"]:
            continue
        b, px = c["box"], c["px"]
        where = f"看的是 x {b[0] * 100:.1f}–{b[2] * 100:.1f}% y {b[1] * 100:.1f}–{b[3] * 100:.1f}%（像素 {px[0]},{px[1]}–{px[2]},{px[3]}）"
        out.append("        " + where + ("；" + c["detail"] if c["detail"] else ""))
        if c["warn"]:
            out.append("        注意：" + c["warn"])
    if not result["aspect_ok"] or result.get("small"):
        out.append("注意：" + result["warnings"][0])
    out += render_files(result.get("files") or [], bool(result.get("files_counted")))
    n_read = len(result["read"])
    names = "、".join(BY_KEY[k].name for k in result["read"])
    lost = [BY_KEY[k].name for k in result["missing"]] + [FILE_NAMES[k] for k in result.get("missing_files") or []]
    if result["verdict"] == "missing":
        out.append(f"结论：{n_read} 项读到，{len(lost)} 项该读到却没读到：" + "、".join(lost))
    elif result.get("small"):
        out.append("结论：没有检查：画面太小，不是对局画面")
    elif result["verdict"] == "nothing":
        out.append("结论：一个读数都没读到：不是对局画面，或读屏全部失效（是对局画面的话加 --expect planning 再跑一遍）")
    elif result["verdict"] == "unjudged":
        out.append(f"结论：没法判断：只读到 {n_read} 项（{names}），底栏的读数（金币、等级、经验、概率条、商店）一项都没读到，"
                   "分不清是底栏不在这张画面上（选秀、1-2 回合、转场）还是整条读不到。在备战时再跑，或加 --expect planning")
    else:
        note = "；底栏不在这张画面上（三选一盖着），它的读数没查" if result["scene"] == "offer" and result["expect"] == "auto" else ""
        out.append(f"结论：{n_read} 项读到，没有该读到却没读到的" + note + ("（有注意事项，见上）" if result["warnings"] else ""))
    return out


def summarize(results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Per reading over several frames: on how many it was read, on how many expected, the frames it was missing
    on. ``dead``: readings read on none of the frames they were expected on; ``unjudged``: readings no frame
    expected (nothing is known about them); ``verdict``: a key of ``VERDICTS`` ("unjudged": no frame had a witness
    of the bottom bar and no ``--expect`` said what the frames are)."""
    rows: dict[str, dict[str, Any]] = {}
    for name, res in results.items():
        for c in res["checks"]:
            row = rows.setdefault(c["key"], {"name": c["name"], "read": 0, "derived": 0, "expected": 0, "missing_on": []})
            if c["status"] in ("ok", "derived"):
                row["read"] += 1
                row["expected"] += 1
                row["derived"] += c["status"] == "derived"
            elif c["status"] == "missing":
                row["expected"] += 1
                row["missing_on"].append(name)
    dead = [k for k, r in rows.items() if r["expected"] and not r["read"]]
    unjudged = [k for k, r in rows.items() if not r["expected"]]
    scenes: dict[str, int] = {}
    for res in results.values():
        scenes[res["scene"]] = scenes.get(res["scene"], 0) + 1
    told = any(res.get("expect", "auto") != "auto" for res in results.values())
    if dead:
        verdict = "missing"
    elif not any(r["read"] for r in rows.values()):
        verdict = "nothing"
    elif not told and all(k in unjudged for k in BAR_KEYS):
        verdict = "unjudged"
    else:
        verdict = "ok"
    return {"frames": len(results), "scenes": scenes, "readings": rows, "dead": dead, "unjudged": unjudged,
            "skipped": [], "verdict": verdict, "ok": verdict == "ok"}


def _pad(text: str, width: int) -> str:
    """``text`` padded to ``width`` terminal columns (a CJK character takes two)."""
    import unicodedata

    used = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
    return text + " " * max(0, width - used)


def render_summary(summary: dict[str, Any]) -> list[str]:
    out = [f"共 {summary['frames']} 张：" + "，".join(f"{SCENES[k]} {n}" for k, n in summary["scenes"].items()),
           _pad("读数", 14) + _pad("读到/该读到", 13) + _pad("其中推出", 10) + "没读到的帧"]
    skipped = summary.get("skipped") or []
    if skipped:
        out.insert(1, f"跳过 {len(skipped)} 个解不开的文件（不是图片，或还没写完）：" + "、".join(skipped[:5]) + (" 等" if len(skipped) > 5 else ""))
    for key, r in summary["readings"].items():
        miss = "、".join(r["missing_on"][:3]) + (f" 等 {len(r['missing_on'])} 张" if len(r["missing_on"]) > 3 else "")
        out.append(_pad(r["name"], 14) + _pad(f"{r['read']}/{r['expected']}", 13) + _pad(str(r["derived"] or ""), 10) + miss)
    if summary.get("bench_measured"):
        out.append("装备栏的" + summary["bench_measured"])
    out += render_files(summary.get("files") or [], False)  # under the table, above the conclusion
    unjudged = "、".join(BY_KEY[k].name for k in summary["unjudged"])
    if summary["verdict"] == "missing":
        out.append("结论：有读数在该读到的帧上一次都没读到：" + "、".join(BY_KEY[k].name for k in summary["dead"]))
    elif summary["verdict"] == "nothing":
        out.append("结论：没有一张读到任何读数")
    elif summary["verdict"] == "unjudged":
        out.append("结论：没法判断：没有一张帧读到底栏的任何一项（金币、等级、经验、概率条、商店），分不清是这些帧都没有底栏"
                   "（选秀、1-2 回合、转场）还是整条读不到。给备战时存的帧，或加 --expect planning")
    else:
        out.append("结论：该读到的读数都至少在一张帧上读到了" + (f"；没有一张帧能判断的：{unjudged}" if unjudged else ""))
    return out


def annotate(image: np.ndarray, result: dict[str, Any]) -> np.ndarray:
    """A copy of the frame with every reading's region drawn: green read, yellow derived, red missing, grey
    not on this frame. Labels are the reading's key and value in ASCII (OpenCV draws no Chinese); the report
    has the names."""
    import cv2

    out = image.copy()
    h, w = out.shape[:2]
    scale = max(0.4, h / 1080 * 0.55)
    thick = max(2, round(h / 540))
    for c in result["checks"]:
        if not c["px"]:
            continue
        x0, y0, x1, y1 = c["px"]
        colour = COLOURS[c["status"]]
        read = c["status"] in ("ok", "derived")
        cv2.rectangle(out, (x0, y0), (x1, y1), colour, thick if read or c["status"] == "missing" else 1)
        value = c["value"]
        label = c["key"] + {"missing": " MISSING", "absent": " -", "skipped": " skipped"}.get(c["status"], "")
        if read and isinstance(value, (int, str)) and str(value).isascii():
            label += f"={value}"
        elif read and isinstance(value, list):
            label += "=" + "/".join(map(str, value)) if c["key"] in ("xp", "odds") else f" x{len([v for v in value if v])}"
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
        ty = y0 - 4 if y0 - th - 6 >= 0 else min(h - 4, y1 + th + 4)
        tx = max(0, min(x0, w - tw - 2))
        cv2.rectangle(out, (tx, ty - th - 3), (tx + tw + 2, ty + 3), (0, 0, 0), -1)
        cv2.putText(out, label, (tx + 1, ty), cv2.FONT_HERSHEY_SIMPLEX, scale, colour, max(1, thick - 1), cv2.LINE_AA)
    return out


# ------------------------------------------------------------------ the command


def read_image(path: Path) -> np.ndarray:
    """The image file as a BGR array; ValueError when it is no image (empty, cut short, another kind of file)."""
    import cv2

    try:
        data = np.fromfile(str(path), dtype=np.uint8)  # fromfile: non-ASCII paths
        image = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    except (OSError, cv2.error):
        image = None
    if image is None or image.ndim != 3 or not image.size:
        raise ValueError(f"无法解码图片：{path}")
    return image


def write_image(path: Path, image: np.ndarray) -> None:
    import cv2

    ok, buf = cv2.imencode(path.suffix if path.suffix.lower() in IMAGE_SUFFIXES else ".png", image)
    if not ok:
        raise ValueError(f"无法写图片：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    buf.tofile(str(path))


def grab_game(cfg: dict[str, Any]) -> tuple[np.ndarray | None, str]:
    """(the game window's frame, what it is) or (None, why not), captured as the live loop captures it
    (capture.method, cloudpeak.capture). Only looks: nothing is sent to the game."""
    from .capture import open_capture
    from .winutil import find_game_window

    cap = cfg["capture"]
    win = find_game_window(tuple(cap["window_titles"]), tuple(cap["window_classes"]))
    if win is None or win.minimized:
        return None, "未找到云顶窗口（或已最小化）：开着对局再跑，或给一张存图"
    with open_capture(cfg) as grabber:
        frame = grabber.grab(win)
    if frame.is_black:
        return None, "截到黑屏：请把游戏设为无边框窗口"
    return frame.image, "当前游戏窗口" + ("（按窗口截）" if frame.method == "window" else "")


def run(path: str | None, cfg: dict[str, Any], setdata: Any, *, as_json: bool = False, annotate_to: str | None = None,
        expect: str = "auto", say: Callable[[str], None] = print, checker: Checker | None = None) -> int:
    """The command: one frame (the screen when ``path`` is None, else an image) or every image of a folder.
    Returns the exit code (see the module docstring)."""
    target = Path(path) if path else None
    if target is not None and not target.exists():
        say(f"没有这个文件或目录：{target}")
        return 2
    files: list[Path] | None = None
    if target is not None and target.is_dir():
        files = sorted(p for p in target.rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES)
        if not files:
            say(f"目录里没有图片：{target}")
            return 2
    if files is None:
        if target is None:
            image, title = grab_game(cfg)
            if image is None:  # said before the OCR models and the icons are loaded
                say(title)
                return 2
        else:
            try:
                image, title = read_image(target), str(target)
            except ValueError as exc:
                say(f"{exc}（不是图片，或文件不完整）")
                return 2
        checker = checker or Checker(cfg, setdata)
        result = checker.check(image, expect)
        # the client's two files: judged with the readings when this is the game window with a game on it
        game_on = target is None and (result["scene"] in ("hud", "offer") or expect != "auto")
        result["files"], result["files_counted"] = client_files(*client_paths(), game_on=game_on), game_on
        result["missing_files"] = [f["key"] for f in result["files"] if f["status"] == "missing"]
        if result["missing_files"] and result["verdict"] == "ok":
            result["verdict"], result["ok"] = "missing", False
        if annotate_to:
            write_image(Path(annotate_to), annotate(image, result))
            result["annotated"] = str(Path(annotate_to))
        if as_json:
            say(json.dumps({"image": title, **result}, ensure_ascii=False, indent=1))
        else:
            for line in render(result, title):
                say(line)
            if annotate_to:
                say(f"标注图：{annotate_to}（绿 = 读到，黄 = 推出，红 = 没读到，灰 = 不在这张画面上）")
        return VERDICTS[result["verdict"]]
    checker = checker or Checker(cfg, setdata)
    results: dict[str, dict[str, Any]] = {}
    skipped: list[str] = []
    for f in files:
        name = str(f.relative_to(target)).replace("\\", "/")
        try:
            image = read_image(f)
        except ValueError:  # no image, or one still being written: the rest of the folder is checked
            skipped.append(name)
            if not as_json:
                say(f"{name}: 无法解码，跳过")
            continue
        res = checker.check(image, expect)
        results[name] = res
        if annotate_to:
            dest = Path(annotate_to) / (name.replace("/", "__").rsplit(".", 1)[0] + ".png")
            write_image(dest, annotate(image, res))
        if not as_json:
            missing = "；没读到：" + "、".join(BY_KEY[k].name for k in res["missing"]) if res["missing"] else ""
            say(f"{name}: {res['scene_text']}，读到 {len(res['read'])} 项{missing}")
    if not results:
        say(f"目录里没有一张能解码的图片：{target}（{len(skipped)} 个文件都解不开）")
        return 2
    summary = summarize(results)
    summary["skipped"] = skipped
    summary["files"] = client_files(*client_paths())
    summary["bench_measured"] = None
    for res in results.values():  # the past measurement is said once, under the table, not on every frame
        for c in res["checks"]:
            if c["key"] == "bench" and c["detail"] == BENCH_MEASURED:
                c["detail"], summary["bench_measured"] = "", BENCH_MEASURED
    if as_json:
        say(json.dumps({"folder": str(target), "summary": summary, "frames": results}, ensure_ascii=False, indent=1))
    else:
        for line in render_summary(summary):
            say(line)
        if annotate_to:
            say(f"标注图在：{annotate_to}")
    return VERDICTS[summary["verdict"]]

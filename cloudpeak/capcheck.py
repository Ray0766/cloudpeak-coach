"""The in-game check of the window capture (``python -m cloudpeak selfcheck --capture``).

    python -m cloudpeak selfcheck --capture             with a game open (best during planning)
    ... --wait 30                                       how long to wait for you to bring another window to the front
    ... --json                                          the same as JSON

The window capture (cloudpeak.wgc) was measured on test windows of ours (cloudpeak/wgc.py says what came out);
whether it holds for the game client can only be seen with the game open, so this check captures the game
window both ways - the window's own content and the screen grab - and says item by item:

    window       按窗口截得到        a frame of the client area's size that is not black
    same         和屏幕截图一样      where nothing covers the game, the two frames show the same pixels, not moved by a pixel
    cover        盖住一块不进画面    a window of ours over part of the game is in the screen grab, not in the window capture
    covered      被盖住时还在更新    new frames keep coming while that window covers part of the game
    border       没有黄框            Windows draws no yellow border around the captured game
    background   被挡住、不在前台时还在更新  new frames keep coming while another window is in front and covers at least
                 1 - capture.min_visible of the game (you bring it there): what lets the live loop read a covered game
    timing       每帧耗时            both ways, at the game's size

Why each needs the game is written next to it (ITEMS). Nothing is sent to the game: the window over it is
ours (topmost, never activated, clicks pass through it), shown on the strip's own place (the keep-out zone,
cloudpeak.stripwin.game_rect) for about two seconds; the foreground is never changed by the check - for
"background" it asks you to bring another window to the front and waits.

The verdict is written to the home's data/capture_check.json, which ``capture.method: auto`` reads: the window
capture is used once window, same, cover, covered and border held - on this machine and Windows build, for a game
window like the one checked (its size, borderless or not, its monitor's scale: capture.WINDOW_KEYS); a covered or
background game is read only once background held too.

Exit code: 0 the items the window capture needs held (background held too, or could not be checked); 1 an item did
not hold; 2 the check could not run (no game window, a minimized one, not Windows) or could not check an item the
window capture needs (both captures black all along, our window over the game not on screen). Nothing is written
then: a run that learnt nothing never replaces the verdict of an earlier one.

This command is the manual re-check: with ``capture.method: auto`` the live loop makes the same check by itself
during a game (cloudpeak.autocap), with no window of its own - our strip, already over the game, is its cover - on
the judgements below (the pixel judgements and the ``*_result`` functions are both checks' one place). A verdict
says which made it (``made``: "hand" here, "auto" there).
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

STATUS = {"ok": "成立", "failed": "不成立", "skipped": "没法查", "info": "实测"}


@dataclass(frozen=True)
class Item:
    key: str
    name: str
    why_game: str  # why it cannot be checked without the game


ITEMS = (
    Item("window", "按窗口截得到", "游戏客户端是不是一个 Windows Graphics Capture 截得到的窗口（独占全屏、受保护的画面截出来是黑的），只有它自己的窗口能回答"),
    Item("same", "和屏幕截图一样", "裁出客户区的位置和大小要对上游戏的窗口样式（无边框 / 带标题栏）和缩放，测试窗口对上了不等于游戏对上"),
    Item("cover", "盖住一块不进画面", "要证明游戏条盖着的那块读到的是游戏自己的画面，只能在游戏上盖"),
    Item("covered", "被盖住时还在更新", "游戏被盖住一部分时还画不画新帧由游戏自己决定（测试窗口一直在画）"),
    Item("border", "没有黄框", "黄框画在被截的窗口上，要看游戏窗口（尤其无边框铺满屏幕时）有没有"),
    Item("background", "被挡住、不在前台时还在更新",
         "游戏被别的窗口挡住、不在前台时会不会停画或降帧由游戏决定；要你把别的窗口切到前面并盖住游戏，检查不替你切"),
    Item("timing", "每帧耗时", "按游戏窗口的实际大小量"),
)
BY_KEY = {i.key: i for i in ITEMS}
NEEDED = ("window", "same", "cover", "covered", "border")  # for the window capture to be used (auto)

# Judging thresholds of this check (heuristics, to be looked at against the first real runs; every number is printed):
SAME_TOL = 24  # a pixel is "the same" when no channel differs by more than this (the game animates between the two grabs)
SAME_MIN = 0.90  # share of the compared pixels that must be the same. Test windows: 100 %; a wrong crop by several px
# (the title bar of a windowed test window is 52 px at 175 %) leaves a small share. A crop 1 px off does not: on 40
# saved real frames it kept 0.91-0.95 the same (2 px: 0.83-0.89), so the share alone passes it. The phase correlation
# (``offset``) found every such offset exactly (1, 2, 8 px; at 10 % brightness too) and gave (0, 0) for every
# unmoved pair; between two saved frames of one game 2-16 s apart it gave an offset for 9 of 261 (the picture had
# changed), so "same" asks for (0, 0) in one of its pairs, not in all (measured 2026-11-27, scratch same_power.py)
SAME_PAIRS = 3  # pairs of grabs compared, the best counts
SAME_TRIES = 12  # grabs at most, 0.25 s apart, to get them where neither frame is black (a fade is gone about 1 s
# later: capture.black_confirm_s's measurement, config.py)
GRID = (16, 9)  # cells whose centre has the game on top are compared (another window, our strip, are left out)
MAGENTA = (255, 0, 255)  # our cover window (RGB); nothing of the game's UI is pure magenta
COVER_SEEN_MIN = 0.90  # the cover is on screen: this share of its rect is magenta in the screen grab
COVER_TRIES = 3  # looks at the screen, the cover put on top again before each: the live loop's strip, at the same
# place, puts itself on top again every stripwin.TOPMOST_EVERY_S (3 s) and may have just done so
WINDOW_BLACK_WAIT_S = 5.0  # a black window capture is looked at again for this long (0.25 s apart) before it counts:
# a fade is gone about 1 s later, an exclusive-fullscreen game is black all along (capture.black_confirm_s's measurement)
COVER_LEAK_MAX = 0.01  # the window capture shows none of it: at most this share
UPDATE_S = 2.0  # how long new frames are counted while covered
BACKGROUND_S = 3.0  # and while another window is in front
UPDATE_MIN_FRAMES = 3  # new frames needed in that time (a game drawing 60+ a second gives one each look)
UPDATE_EVERY_S = 0.2
FRESH_MAX_S = 0.5  # and the last of them no older than this
BORDER_BAND = 6  # px inside each edge of the window's frame. Measured: the border is 3 px, drawn just inside the
BORDER_RISE = 0.30  # window; with it a 6-px band went from 0-14 % to 50-55 % yellow, without it stayed as it was;
BORDER_EDGES = 2  # an edge counts when its yellow share rose by BORDER_RISE, the border when this many edges do
TIMING_GRABS = 20


@dataclass
class Result:
    key: str
    status: str  # ok | failed | skipped | info
    text: str
    detail: str = ""
    numbers: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        item = BY_KEY[self.key]
        return {"key": self.key, "name": item.name, "status": self.status, "status_text": STATUS[self.status], "text": self.text,
                "detail": self.detail, "numbers": self.numbers, "why_game": item.why_game}


# ------------------------------------------------------------------ pixel judgements (no window needed)


def magenta_share(img: np.ndarray) -> float:
    """Share of a BGR image that is our cover's magenta."""
    if img.size == 0:
        return 0.0
    b, g, r = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
    return float(((r > 230) & (b > 230) & (g < 25)).mean())


def yellow_share(img: np.ndarray) -> float:
    """Share of a BGR image that looks like the capture border (strong red and green, little blue)."""
    if img.size == 0:
        return 0.0
    b, g, r = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
    return float(((r > 180) & (g > 120) & (b < 100) & (r - b > 120)).mean())


def cell_pixels(shape: tuple[int, ...], mask: np.ndarray) -> np.ndarray:
    """The pixels (H x W bool) of the cells ``mask`` marks (a grid of them over an image of ``shape``)."""
    h, w = shape[:2]
    gx, gy = mask.shape[1], mask.shape[0]
    keep = np.zeros((h, w), dtype=bool)
    for iy in range(gy):
        for ix in range(gx):
            if mask[iy, ix]:
                keep[iy * h // gy:(iy + 1) * h // gy, ix * w // gx:(ix + 1) * w // gx] = True
    return keep


def same_share(a: np.ndarray, b: np.ndarray, mask: np.ndarray | None = None) -> tuple[float, int]:
    """(share of the compared pixels that are the same within SAME_TOL, how many were compared). ``mask``: a
    GRID-shaped bool array, True for the cells to compare."""
    if a.shape != b.shape:
        return 0.0, 0
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2) <= SAME_TOL
    if mask is not None:
        keep = cell_pixels(diff.shape, mask)
        n = int(keep.sum())
        return (float(diff[keep].mean()) if n else 0.0), n
    return float(diff.mean()), int(diff.size)


def is_black(img: np.ndarray) -> bool:
    """As capture.Frame.is_black judges a frame."""
    return float(img[::16, ::16].mean()) < 2.0


def offset(a: np.ndarray, b: np.ndarray, mask: np.ndarray | None = None) -> tuple[int, int] | None:
    """How far ``b`` is shifted against ``a`` (dx, dy in px), from the phase correlation of their grey images
    (``mask``: only the cells it marks, the rest left black in both; None when it cannot be had)."""
    try:
        import cv2

        ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float32)
        gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.float32)
        if mask is not None and not mask.all():
            keep = cell_pixels(ga.shape, mask)
            ga[~keep] = 0
            gb[~keep] = 0
        (dx, dy), _ = cv2.phaseCorrelate(ga, gb)
        return int(round(dx)), int(round(dy))
    except Exception:
        return None


def changed_share(a: np.ndarray, b: np.ndarray, box: tuple[float, float, float, float] | None = None) -> float:
    """Share of the pixels that changed by more than SAME_TOL between two frames (in ``box``, fractions)."""
    if a.shape != b.shape:
        return 1.0
    if box:
        h, w = a.shape[:2]
        x0, y0, x1, y1 = int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)
        a, b = a[y0:y1, x0:x1], b[y0:y1, x0:x1]
    if a.size == 0:
        return 0.0
    return float((np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2) > SAME_TOL).mean())


def edge_bands(rect: tuple[int, int, int, int], k: int = BORDER_BAND) -> dict[str, tuple[int, int, int, int]]:
    l, t, w, h = rect
    return {"上": (l, t, w, k), "下": (l, t + h - k, w, k), "左": (l, t, k, h), "右": (l + w - k, t, k, h)}


def edge_yellow(screen: Callable[[tuple[int, int, int, int]], np.ndarray], frame_rect: tuple[int, int, int, int]) -> dict[str, float]:
    """The yellow share of each band just inside the window frame's edges, from ``screen(rect)`` (a screen grab)."""
    return {k: yellow_share(screen(r)) for k, r in edge_bands(frame_rect).items()}


def same_pair(window_img: np.ndarray, screen_img: np.ndarray, mask: np.ndarray) -> tuple[float, int, tuple[int, int] | None]:
    """One pair of the "same" item: (share the same, pixels compared, offset of the window capture against the
    screen), compared where ``mask`` (GRID-shaped) has the game itself on top."""
    share, n = same_share(window_img, screen_img, mask)
    return share, n, offset(screen_img, window_img, mask)


def crop(image: np.ndarray, rect: tuple[int, int, int, int], origin: tuple[int, int]) -> np.ndarray:
    """``rect`` (screen px) out of ``image``, whose top-left pixel is at screen ``origin``, clipped to the image."""
    h, w = image.shape[:2]
    x0, y0 = max(0, rect[0] - origin[0]), max(0, rect[1] - origin[1])
    x1, y1 = min(w, rect[0] + rect[2] - origin[0]), min(h, rect[1] + rect[3] - origin[1])
    return image[y0:max(y0, y1), x0:max(x0, x1)]


def strip_alike(screen_img: np.ndarray, window_img: np.ndarray, rect: tuple[int, int, int, int], origin: tuple[int, int]) -> float | None:
    """How alike the screen grab and the window capture of the game are where our strip is (``rect``, screen px; both
    images of the client area at ``origin``): the share of the pixels the same within SAME_TOL, as "same" counts
    them. The strip is in the screen grab there and must not be in the window capture, so a window capture showing
    the game there is far from the screen grab, one showing the strip as alike as two grabs of one picture. None
    when the rect misses the frame, or the window capture is black there (nothing to tell apart)."""
    a, b = crop(screen_img, rect, origin), crop(window_img, rect, origin)
    if a.size == 0 or a.shape != b.shape or is_black(b):
        return None
    return same_share(a, b)[0]


# ------------------------------------------------------------------ the items' results (both checks)


def window_size_result(win: Any, img: np.ndarray) -> Result | None:
    """"window" failed when the frame is not of the client area's size (None: it is)."""
    if img.shape[:2] != (win.height, win.width):
        return Result("window", "failed", f"截到的是 {img.shape[1]}x{img.shape[0]}，窗口的客户区是 {win.width}x{win.height}")
    return None


def window_black_result(screen_lit: bool) -> Result:
    """"window" after a black window capture for WINDOW_BLACK_WAIT_S: failed when the screen grab had the game lit."""
    if screen_lit:
        return Result("window", "failed", "按窗口截到的是黑屏", "屏幕截图上有画面：游戏的画面不让这样截")
    return Result("window", "skipped", f"两种截法都是黑的（{WINDOW_BLACK_WAIT_S:.0f} 秒里一直是）",
                  "过场的话等游戏有画面时再查；独占全屏的话请把游戏设为无边框窗口")


def window_ok_result(win: Any, img: np.ndarray, first: float | None) -> Result:
    return Result("window", "ok", f"{win.width}x{win.height}，平均亮度 {img.mean():.0f}",
                  f"开截后 {first * 1000:.0f} ms 来第一帧" if first is not None else "", {"first_frame_ms": None if first is None else round(first * 1000, 1)})


def same_result(pairs: list[tuple[float, int, tuple[int, int] | None]], mask: np.ndarray, tries: int = SAME_TRIES, *,
                need_offset: bool = False) -> Result:
    """"same" from the pairs taken where neither frame was black: one pair not moved (phase correlation 0, 0) whose
    share is SAME_MIN or more; every pair moved: the crop is off. When no pair's offset could be had (``offset``
    None), the share alone decides - unless ``need_offset`` (the automatic check, with nobody reading the result):
    a crop 1 px off keeps 0.91-0.95 of the pixels the same (SAME_MIN's measurement), so the share alone would let it
    in, and the item fails."""
    cells = int(mask.sum())
    if not pairs:
        return Result("same", "skipped", f"比的时候游戏画面一直是黑的（{tries} 次）：过场？换个时候再查")
    aligned = [p for p in pairs if p[2] == (0, 0)]
    known = [p[2] for p in pairs if p[2] is not None]
    share, n, _ = max(aligned or pairs, key=lambda p: p[0])  # the game animates between the two grabs: the closest pair counts
    nums = {"same_share": round(share, 4), "compared_px": n, "cells": cells, "of_cells": int(mask.size),
            "offsets_px": [list(p[2]) if p[2] is not None else None for p in pairs]}
    detail = f"比了没被挡住的 {cells}/{mask.size} 格，{n / 1e4:.0f} 万个像素，{len(pairs)} 对"
    if known and not aligned:  # every pair moved the same way or another: the crop is off
        shift = max(set(known), key=known.count)
        return Result("same", "failed", f"按窗口截的画面相对屏幕错开 {shift[0]}, {shift[1]} 像素",
                      detail + f"；{share:.1%} 的像素一样（差 {SAME_TOL} 以内）", nums)
    if not known and need_offset:
        return Result("same", "failed", "算不出按窗口截的画面相对屏幕错开了没有（相位相关出错）",
                      detail + f"；{share:.1%} 的像素一样，可错开 1 像素也有九成以上一样：自动查不只按比例判", nums)
    detail += "；没法算错开了没有（cv2），只按一样的比例判" if not known else "；没有错开（相位相关 0, 0）"
    if share >= SAME_MIN:
        return Result("same", "ok", f"{share:.1%} 的像素一样（差 {SAME_TOL} 以内）", detail, nums)
    return Result("same", "failed", f"只有 {share:.1%} 的像素一样（要 {SAME_MIN:.0%}）", detail, nums)


def strip_cover_result(shares: list[float], rect: tuple[int, int, int, int]) -> Result:
    """"cover" of the automatic check (cloudpeak.autocap): our strip, which the live loop keeps over the game, in place
    of the magenta window, on pairs taken while the window manager had the strip on top at its rect (COVER_SEEN_MIN of
    the points there). The window capture holds when in every pair it is not alike the screen grab there
    (``strip_alike`` under SAME_MIN: "same"'s measure of alike); one pair as alike as that and it showed the strip."""
    worst = max(shares)
    l, t, w, h = rect
    nums = {"rect": list(rect), "alike_in_strip": [round(s, 4) for s in shares], "pairs": len(shares)}
    if worst >= SAME_MIN:
        return Result("cover", "failed", f"按窗口截的画面里也有游戏条（那块和屏幕截图 {worst:.1%} 一样）", f"游戏条 {w}x{h} @ ({l},{t})", nums)
    return Result("cover", "ok", f"游戏条那块按窗口截和屏幕截图最多 {worst:.1%} 一样：按窗口截里没有游戏条",
                  f"游戏条 {w}x{h} @ ({l},{t})，在最上面时比了 {len(shares)} 对（{SAME_MIN:.0%} 一样就算有）", nums)


def border_result(before: dict[str, float], now: dict[str, float], asked: bool) -> Result:
    """"border": the bands just inside the window frame's edges with the capture on (``now``) against the same bands
    before it started; ``asked``: the session was given IsBorderRequired = false."""
    rose = [k for k in now if now[k] - before.get(k, 0.0) >= BORDER_RISE]
    nums = {"edge_yellow_before": {k: round(v, 3) for k, v in before.items()}, "edge_yellow_capturing": {k: round(v, 3) for k, v in now.items()},
            "border_off_asked": asked}
    note = "已请求不画黄框（IsBorderRequired = false）" if asked else "这个 Windows 不能请求不画黄框（Windows 10）"
    if len(rose) >= BORDER_EDGES:
        return Result("border", "failed", f"截的时候游戏窗口边上有黄框（{'、'.join(rose)}边）", note, nums)
    return Result("border", "ok", "截的时候游戏窗口边上没有黄框", note, nums)


def updates_result(key: str, n: int, age: float | None, imgs: list[np.ndarray], seconds: float, extra: str = "",
                   region: str | None = None) -> Result:
    """"covered" / "background": ``n`` new frames in ``seconds``, the last ``age`` s old; ``imgs`` the first and the
    last picture (whole frames, or the part ``region`` names: then no top-bar share)."""
    moved = changed_share(imgs[0], imgs[-1])
    nums: dict[str, Any] = {"new_frames": n, "seconds": round(seconds, 1), "last_age_ms": None if age is None else round(age * 1000, 1),
                            "changed_share": round(moved, 4)}
    if region is None:
        from .perceive import TOP_ROI

        top = changed_share(imgs[0], imgs[-1], TOP_ROI)
        nums["top_bar_changed_share"] = round(top, 4)
        detail = f"画面变了 {moved:.1%}（顶栏，回合和计时所在，变了 {top:.1%}）" + extra
    else:
        detail = f"{region}变了 {moved:.1%}" + extra
    ok = n >= UPDATE_MIN_FRAMES and age is not None and age <= FRESH_MAX_S
    age_text = "" if age is None else f"，最后一帧是 {age * 1000:.0f} ms 前画的"
    return Result(key, "ok" if ok else "failed", f"{seconds:.0f} 秒里来了 {n} 帧新画面{age_text}", detail, nums)


def timing_result(client: tuple[int, int, int, int], screen_ms: float, window_ms: float | None, grabs: int = TIMING_GRABS) -> Result:
    nums: dict[str, Any] = {"screen_ms": round(screen_ms, 1), "grabs": grabs}
    if window_ms is None:
        return Result("timing", "info", f"屏幕截图 {screen_ms:.1f} ms 一帧", f"{client[2]}x{client[3]}，{grabs} 次的中位数", nums)
    nums["window_ms"] = round(window_ms, 1)
    return Result("timing", "info", f"按窗口截 {window_ms:.1f} ms，屏幕截图 {screen_ms:.1f} ms 一帧",
                  f"{client[2]}x{client[3]}，各 {grabs} 次的中位数", nums)


# ------------------------------------------------------------------ what the check looks with


class Looks:
    """How the check looks at the game: the real one (``RealLooks``) or a test's. Every method only looks, except
    ``cover``, which shows a window of ours."""

    def find_window(self) -> Any: ...
    def describe(self, win: Any) -> dict[str, Any]: ...  # what the verdict is of (cloudpeak.capture.describe_window)
    def start(self, hwnd: int) -> Any: ...  # a capture session: .grab() -> BGR, .last_time, .age_s, .border_off, .close()
    def screen(self, rect: tuple[int, int, int, int]) -> np.ndarray: ...
    def frame_rect(self, win: Any) -> tuple[int, int, int, int]: ...  # the window's captured frame on screen
    def uncovered(self, win: Any) -> np.ndarray: ...  # GRID-shaped: True where the game is on top
    def cover(self, rect: tuple[int, int, int, int]) -> Any: ...  # context manager: our window over rect; .pump(), .raise_()
    def foreground(self) -> int: ...
    def covered_share(self, win: Any) -> float: ...
    def sleep(self, s: float) -> None: time.sleep(s)
    def clock(self) -> float: return time.perf_counter()


class GameLooks(Looks):
    """The real looks both checks take (this one and the live loop's, cloudpeak.autocap): describe the game window,
    start a window capture of it, grab the screen, the window's frame on screen, where the game is on top. Nothing
    here shows a window: the cover is RealLooks' alone."""

    def __init__(self) -> None:
        from .winutil import set_dpi_awareness

        set_dpi_awareness()
        import mss

        self._sct = mss.MSS()

    def describe(self, win: Any) -> dict[str, Any]:
        from .capture import describe_window

        return describe_window(win)

    def start(self, hwnd: int) -> Any:
        from .wgc import WindowCapture

        return WindowCapture(hwnd)

    def screen(self, rect: tuple[int, int, int, int]) -> np.ndarray:
        l, t, w, h = rect
        return np.asarray(self._sct.grab({"left": l, "top": t, "width": w, "height": h}))[:, :, :3].copy()

    def frame_rect(self, win: Any) -> tuple[int, int, int, int]:
        from .wgc import frame_bounds

        return frame_bounds(win.hwnd) or (win.left, win.top, win.width, win.height)

    def uncovered(self, win: Any) -> np.ndarray:
        from .winutil import uncovered_cells

        return uncovered_cells(win, GRID)

    def close(self) -> None:
        try:
            self._sct.close()
        except Exception:
            pass


class RealLooks(GameLooks):
    """``selfcheck --capture``'s looks: GameLooks, finding the game window by the config, and the magenta cover."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        super().__init__()
        self.cfg = cfg

    def find_window(self) -> Any:
        from .winutil import find_game_window

        cap = self.cfg["capture"]
        return find_game_window(tuple(cap["window_titles"]), tuple(cap["window_classes"]))

    def cover(self, rect: tuple[int, int, int, int]) -> Any:
        return CoverWindow(rect)

    def foreground(self) -> int:
        from .winutil import _user32

        return int(_user32.GetForegroundWindow() or 0)

    def covered_share(self, win: Any) -> float:
        """As the live loop sees it: 1 - winutil.visible_fraction, our strip counted as the game (the live process
        registers it as its overlay; this one finds it by its class)."""
        import ctypes
        import ctypes.wintypes as wt

        from .stripwin import HOST_CLASS
        from .winutil import add_overlay, visible_fraction

        u = ctypes.WinDLL("user32")
        u.FindWindowW.restype, u.FindWindowW.argtypes = wt.HWND, [wt.LPCWSTR, wt.LPCWSTR]
        host = u.FindWindowW(HOST_CLASS, None)
        if host:
            add_overlay(int(host))
        return 1.0 - visible_fraction(win)


class CoverWindow:
    """A magenta window of ours over ``rect`` (screen px) while in the ``with`` block: topmost, never activated (no
    focus is taken from the game), no taskbar button, clicks pass through it to whatever is below. Messages
    are pumped by ``pump`` (the caller's thread created it)."""

    def __init__(self, rect: tuple[int, int, int, int]) -> None:
        self.rect = rect
        self.hwnd = 0

    def __enter__(self) -> "CoverWindow":
        import ctypes
        import ctypes.wintypes as wt

        u = self._u = ctypes.WinDLL("user32")
        g = ctypes.WinDLL("gdi32")
        k = ctypes.WinDLL("kernel32")
        self._proc_t = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM)
        u.DefWindowProcW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        self._proc = self._proc_t(lambda h, m, w, l: 3 if m == 0x21 else u.DefWindowProcW(h, m, w, l))  # MA_NOACTIVATE

        class WC(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("style", ctypes.c_uint), ("lpfnWndProc", self._proc_t), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON), ("hCursor", wt.HANDLE),
                        ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]

        k.GetModuleHandleW.restype = wt.HMODULE
        g.CreateSolidBrush.restype = wt.HBRUSH
        g.CreateSolidBrush.argtypes = [wt.DWORD]
        u.CreateWindowExW.restype = wt.HWND
        u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
        u.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.DWORD, ctypes.c_ubyte, wt.DWORD]
        u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        u.DestroyWindow.argtypes = [wt.HWND]
        u.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
        u.PeekMessageW.argtypes = [ctypes.c_void_p, wt.HWND, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        r, gg, b = MAGENTA
        self._brush = g.CreateSolidBrush(r | (gg << 8) | (b << 16))
        self._hinst = k.GetModuleHandleW(None)
        self._name = f"CloudpeakCaptureCheck{id(self)}"
        wc = WC(cbSize=ctypes.sizeof(WC), lpfnWndProc=self._proc, hInstance=self._hinst, hbrBackground=self._brush, lpszClassName=self._name)
        if not u.RegisterClassExW(ctypes.byref(wc)):
            raise OSError("RegisterClassExW failed")
        # WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TRANSPARENT; WS_POPUP
        ex = 0x8 | 0x80 | 0x08000000 | 0x80000 | 0x20
        l, t, w, h = self.rect
        self.hwnd = int(u.CreateWindowExW(ex, self._name, "cloudpeak capture check", 0x80000000, l, t, w, h, None, None, self._hinst, None) or 0)
        if not self.hwnd:
            raise OSError("CreateWindowExW failed")
        u.SetLayeredWindowAttributes(self.hwnd, 0, 255, 2)  # LWA_ALPHA, opaque
        u.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
        self.pump()
        return self

    def raise_(self) -> None:
        """Put it on top of the topmost windows again (our strip may have gone over it): SetWindowPos of our own
        window, not moved, not activated."""
        import ctypes
        import ctypes.wintypes as wt

        self._u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        if self.hwnd:  # HWND_TOPMOST; SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
            self._u.SetWindowPos(self.hwnd, wt.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)

    def pump(self) -> None:
        import ctypes
        import ctypes.wintypes as wt

        msg = wt.MSG()
        while self._u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            self._u.TranslateMessage(ctypes.byref(msg))
            self._u.DispatchMessageW(ctypes.byref(msg))

    def __exit__(self, *_exc: Any) -> None:
        import ctypes

        if self.hwnd:
            self._u.DestroyWindow(self.hwnd)
            self.pump()
        self._u.UnregisterClassW(self._name, self._hinst)
        ctypes.WinDLL("gdi32").DeleteObject(ctypes.c_void_p(self._brush))


# ------------------------------------------------------------------ the check


def _frames_over(session: Any, looks: Looks, seconds: float, pump: Callable[[], None] = lambda: None) -> tuple[int, float | None, list[np.ndarray]]:
    """Grabs every UPDATE_EVERY_S for ``seconds``: (new frames seen, age of the last in s, [first, last] images)."""
    seen, first, last = set(), None, None
    end = looks.clock() + seconds
    t0 = getattr(session, "last_time", None)
    while True:
        pump()
        img = session.grab()
        first = img if first is None else first
        last = img
        t = getattr(session, "last_time", None)
        if t is not None and t != t0:
            seen.add(t)
        if looks.clock() >= end:
            break
        looks.sleep(UPDATE_EVERY_S)
    return len(seen), getattr(session, "age_s", None), [first, last]


def check(looks: Looks, *, wait_s: float = 30.0, prompt: Callable[[str], None] = print,
          min_visible: float = 0.75) -> tuple[list[Result], dict[str, Any] | None, str | None]:
    """Run the items on the game window: (results, the window's description, why the check could not run).
    ``min_visible``: capture.min_visible, under which the live loop counts the game as covered."""
    from .stripwin import game_rect

    win = looks.find_window()
    if win is None:
        return [], None, "未找到云顶窗口：开着对局再跑（最好在备战阶段）"
    if win.minimized:
        return [], None, "游戏窗口最小化了：把游戏放到前面再跑"
    client = (win.left, win.top, win.width, win.height)
    about = dict(looks.describe(win))  # the verdict holds for a game window like this one (capture.WINDOW_KEYS)
    res: dict[str, Result] = {}
    frame_rect = looks.frame_rect(win)
    about["frame"] = list(frame_rect)
    # the border is judged against the screen around the window before the capture started
    before = edge_yellow(looks.screen, frame_rect)
    try:
        session = looks.start(win.hwnd)
    except Exception as exc:
        session = None
        res["window"] = Result("window", "failed", "按窗口截起不来", f"{exc}"[:300])
    try:
        if session is not None:
            try:
                img = session.grab()
            except Exception as exc:
                img = None
                res["window"] = Result("window", "failed", "按窗口截不到画面", f"{exc}"[:300])
            if img is not None:
                res["window"] = _window_item(looks, session, win, client, img)
        if res["window"].status == "ok":
            prompt("接下来约 10 秒：在游戏条的位置盖一块品红色方块约 2 秒（本工具自己的窗口：不抢焦点，点击会穿过它），"
                   "不向游戏发送任何东西")
            looks.sleep(0.3)  # the border, if any, is drawn by now
            steps = (("border", lambda: _border(looks, session, frame_rect, before, res)),
                     ("same", lambda: _same(looks, session, win, client, res)),
                     ("cover", lambda: _cover_and_updates(looks, session, win, client, game_rect(client), res)),
                     ("background", lambda: _background(looks, session, win, res, wait_s, prompt, 1.0 - min_visible)))
            for key, step in steps:
                try:
                    step()
                except Exception as exc:  # the game closed, the capture broke: this item says so, the others go on
                    from .wgc import WgcError

                    lost = isinstance(exc, WgcError)
                    res.setdefault(key, Result(key, "failed" if lost else "skipped", "按窗口截中途断了" if lost else "查的时候出错", f"{exc!r}"[:300]))
                    if key == "cover":
                        res.setdefault("covered", Result("covered", res[key].status, res[key].text, res[key].detail))
        filler = "按窗口截不到画面，这项查不了" if res["window"].status == "failed" else "第一项没查成，这项也查不了"
        for item in ITEMS:
            if item.key != "timing" and item.key not in res:
                res[item.key] = Result(item.key, "skipped", filler)
        res["timing"] = _timing(looks, session if res["window"].status == "ok" else None, client)
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
    return [res[i.key] for i in ITEMS], about, None


def _window_item(looks: Looks, session: Any, win: Any, client: tuple[int, int, int, int], img: np.ndarray) -> Result:
    wrong = window_size_result(win, img)
    if wrong is not None:
        return wrong
    screen_lit, end = False, looks.clock() + WINDOW_BLACK_WAIT_S
    while is_black(img):  # a fade passes; a window capture the game does not allow stays black while the screen is not
        screen_lit = screen_lit or not is_black(looks.screen(client))
        if looks.clock() >= end:
            break
        looks.sleep(0.25)
        img = session.grab()
    if is_black(img):
        return window_black_result(screen_lit)
    return window_ok_result(win, img, getattr(session, "first_frame_s", None))


def _same(looks: Looks, session: Any, win: Any, client: tuple[int, int, int, int], res: dict[str, Result]) -> None:
    mask = looks.uncovered(win)
    if not mask.any():
        res["same"] = Result("same", "skipped", "游戏整个被挡住了：把游戏放在最前面再查")
        return
    # pairs (share the same, pixels compared, offset of the window capture against the screen), neither frame black
    pairs: list[tuple[float, int, tuple[int, int] | None]] = []
    for _ in range(SAME_TRIES):
        a = session.grab()
        b = looks.screen(client)
        if is_black(a) or is_black(b):  # a fade: nothing to compare (black is the same everywhere, moved or not)
            looks.sleep(0.25)
            continue
        pairs.append(same_pair(a, b, mask))
        if len(pairs) == SAME_PAIRS:
            break
    res["same"] = same_result(pairs, mask)


def _cover_and_updates(looks: Looks, session: Any, win: Any, client: tuple[int, int, int, int], rect: tuple[int, int, int, int],
                       res: dict[str, Result]) -> None:
    l, t, w, h = rect
    x0, y0 = l - client[0], t - client[1]
    try:
        cover = looks.cover(rect)
        with cover:
            seen, tries = 0.0, 0
            for tries in range(1, COVER_TRIES + 1):
                if tries > 1 and hasattr(cover, "raise_"):
                    cover.raise_()  # our strip (or another topmost window) went over it
                cover.pump()
                looks.sleep(0.25 if tries == 1 else 0.1)  # drawn and composed
                cover.pump()
                seen = magenta_share(looks.screen(rect))
                if seen >= COVER_SEEN_MIN:
                    break
            img = session.grab()
            leak = magenta_share(img[y0:y0 + h, x0:x0 + w])
            nums = {"rect": list(rect), "screen_magenta": round(seen, 4), "window_magenta": round(leak, 4), "screen_looks": tries}
            if seen < COVER_SEEN_MIN:
                res["cover"] = Result("cover", "skipped", f"盖上去的窗口没出现在屏幕截图里（置顶了 {tries} 次，还是被别的置顶窗口挡着？）", "", nums)
            elif leak <= COVER_LEAK_MAX:
                res["cover"] = Result("cover", "ok", f"屏幕截图里 {seen:.0%} 是盖上去的品红色，按窗口截的画面里 {leak:.1%}",
                                      f"盖的是游戏条的位置 {w}x{h} @ ({l},{t})", nums)
            else:
                res["cover"] = Result("cover", "failed", f"按窗口截的画面里也有 {leak:.1%} 是盖上去的品红色", "", nums)
            n, age, imgs = _frames_over(session, looks, UPDATE_S, cover.pump)
            res["covered"] = updates_result("covered", n, age, imgs, UPDATE_S, "；游戏条的位置被盖着")
    except OSError as exc:
        res["cover"] = Result("cover", "skipped", "盖不上窗口", str(exc)[:200])
        res["covered"] = Result("covered", "skipped", "盖不上窗口")


def _border(looks: Looks, session: Any, frame_rect: tuple[int, int, int, int], before: dict[str, float], res: dict[str, Result]) -> None:
    """The yellow border: the bands just inside the window frame's edges with the capture on, against the same
    bands before it started."""
    res["border"] = border_result(before, edge_yellow(looks.screen, frame_rect), bool(getattr(session, "border_off", False)))


def _background(looks: Looks, session: Any, win: Any, res: dict[str, Result], wait_s: float, prompt: Callable[[str], None],
                need: float = 0.25) -> None:
    """New frames while another window is in front and covers at least ``need`` of the game (1 - min_visible):
    the state in which the live loop reads a covered game through the window capture, so the state measured."""
    if wait_s <= 0:
        res["background"] = Result("background", "skipped", "没查（--wait 0）")
        return

    def ready() -> bool:
        return looks.foreground() != win.hwnd and looks.covered_share(win) >= need

    if not ready():
        prompt(f"请在 {wait_s:.0f} 秒内把别的窗口切到前面，并让它挡住游戏至少 {need:.0%}（最好整个盖住，比如浏览器里的全屏版）；"
               "检查不会替你切，也不会碰游戏")
        end = looks.clock() + wait_s
        while not ready() and looks.clock() < end:
            session.grab()  # keep the pool moving
            looks.sleep(0.25)
        if looks.foreground() == win.hwnd:
            res["background"] = Result("background", "skipped", f"游戏在 {wait_s:.0f} 秒里一直在前台，这项没查")
            return
        covered = looks.covered_share(win)
        if covered < need:
            res["background"] = Result("background", "skipped", f"别的窗口在前面，但游戏只被挡住 {covered:.0%}，这项没查",
                                       f"面板在游戏被挡住 {need:.0%} 以上时才靠按窗口截照读，所以要在这样的状态下量：盖住更多再查",
                                       {"covered_share": round(covered, 3), "covered_needed": round(need, 3)})
            return
    looks.sleep(0.5)
    covered = looks.covered_share(win)
    n, age, imgs = _frames_over(session, looks, BACKGROUND_S)
    covered = min(covered, looks.covered_share(win))
    if covered < need or looks.foreground() == win.hwnd:  # the game came out again while it was measured
        res["background"] = Result("background", "skipped", "量的时候游戏又回到前台或露出来了，这项没查", "",
                                   {"covered_share": round(covered, 3), "covered_needed": round(need, 3)})
        prompt("可以切回游戏了")
        return
    r = updates_result("background", n, age, imgs, BACKGROUND_S, f"；游戏不在前台，被挡住 {covered:.0%}")
    r.numbers["covered_share"] = round(covered, 3)
    r.numbers["covered_needed"] = round(need, 3)
    res["background"] = r
    prompt("可以切回游戏了")


def _timing(looks: Looks, session: Any, client: tuple[int, int, int, int]) -> Result:
    def median_ms(fn: Callable[[], Any]) -> float:
        times = []
        for _ in range(TIMING_GRABS):
            t0 = looks.clock()
            fn()
            times.append(looks.clock() - t0)
        return float(np.median(times)) * 1000

    screen_ms = median_ms(lambda: looks.screen(client))
    return timing_result(client, screen_ms, None if session is None else median_ms(session.grab))


MADE = ("hand", "auto")  # who made a verdict: selfcheck --capture (or the app's 自检) | the live loop (cloudpeak.autocap)


def verdict(results: list[Result], about: dict[str, Any] | None, build: int | None, machine: str | None = None, *,
            made: str = "hand", measured: dict[str, Any] | None = None) -> dict[str, Any]:
    """What ``capture.method: auto`` reads (cloudpeak.capture.verdict_allows): it holds for this machine
    (``machine``, capture.machine_id), this Windows build and a game window like ``about`` (capture.WINDOW_KEYS).
    ``made``: who made it (MADE); ``measured``: what the automatic check measured besides the items (its looks, their
    cost). ``failed`` names the needed items that failed and only those; ``not_checked`` the needed items that were not
    checked (skipped: the automatic check stops at a failed item, this one could not check them). The window capture
    is used only when every needed item held."""
    by = {r.key: r for r in results}
    failed = [BY_KEY[k].name for k in NEEDED if by[k].status == "failed"]
    not_checked = [BY_KEY[k].name for k in NEEDED if by[k].status not in ("ok", "failed")]
    bg = by["background"].status
    out = {"version": 2, "checked_at": time.strftime("%Y-%m-%d %H:%M"), "made": made, "windows_build": build, "machine": machine,
           "game_window": about, "window_ok": not failed and not not_checked,
           "background_ok": True if bg == "ok" else (False if bg == "failed" else None),
           "failed": failed, "not_checked": not_checked, "items": [r.to_dict() for r in results]}
    if measured:
        out["measured"] = measured
    return out


def unchecked(results: list[Result]) -> list[str]:
    """The items the window capture needs that could not be checked, when none of them failed: a run that learnt
    nothing (the verdict is not written)."""
    needed = [r for r in results if r.key in NEEDED]
    if any(r.status == "failed" for r in needed):
        return []
    return [BY_KEY[r.key].name for r in needed if r.status == "skipped"]


def render(results: list[Result], about: dict[str, Any], v: dict[str, Any], saved: str | None) -> list[str]:
    from .capture import window_text

    out = [f"按窗口截自检：当前游戏窗口（{window_text(about)}）"]
    for r in results:
        out.append(f"[{STATUS[r.status]}] {BY_KEY[r.key].name}：{r.text}")
        if r.detail:
            out.append("        " + r.detail)
        if r.status == "skipped":
            out.append("        要开着游戏查的原因：" + BY_KEY[r.key].why_game)
    missing = unchecked(results)
    if missing:
        out.append("结论：这次没查完（" + "、".join(missing) + " 没法查），没写结论，之前的结论不变；换个时候再跑一次")
    elif v["window_ok"]:
        bg = {True: "被挡住、不在前台时也读", False: "游戏不在前台时不画新帧：被挡住时照旧不读", None: "不在前台时还画不画没查：被挡住时照旧不读"}[v["background_ok"]]
        out.append(f"结论：按窗口截在这台机器的游戏上成立；capture.method 为 auto 时会用它（{bg}），"
                   "游戏窗口的大小、样式、缩放和这次一样时才用；开着的面板下一次截图起就按这个结论，不用重启")
    else:
        rest = "；" + "、".join(v["not_checked"]) + " 没查" if v.get("not_checked") else ""
        out.append("结论：按窗口截没有全部成立（" + "、".join(v["failed"]) + " 没过" + rest + "）；auto 继续用屏幕截图")
    if saved:
        out.append(f"已记下：{saved}")
    return out


def run(cfg: dict[str, Any], *, as_json: bool = False, wait_s: float = 30.0, say: Callable[[str], None] = print,
        prompt: Callable[[str], None] | None = None, looks: Looks | None = None, save: bool = True) -> int:
    """The command. Returns the exit code (see the module docstring)."""
    from .capture import machine_id, save_verdict, windows_build

    if sys.platform != "win32" and looks is None:
        say("按窗口截只在 Windows 上有")
        return 2
    prompt = prompt or ((lambda text: print(text, file=sys.stderr, flush=True)) if as_json else say)
    own = looks is None
    looks = looks or RealLooks(cfg)
    try:
        results, about, why_not = check(looks, wait_s=wait_s, prompt=prompt,
                                        min_visible=float((cfg.get("capture") or {}).get("min_visible", 0.75)))
    finally:
        if own:
            looks.close()  # type: ignore[attr-defined]
    if why_not:
        say(json.dumps({"error": why_not}, ensure_ascii=False) if as_json else why_not)
        return 2
    v = verdict(results, about, windows_build(), machine_id())
    missing = unchecked(results)
    saved = str(save_verdict(v)) if save and not missing else None  # a run that learnt nothing keeps the last verdict
    if as_json:
        say(json.dumps({**v, "saved": saved, "unchecked": missing}, ensure_ascii=False, indent=1))
    else:
        for line in render(results, about or {}, v, saved):
            say(line)
    if any(r.status == "failed" for r in results):
        return 1
    return 2 if missing else 0

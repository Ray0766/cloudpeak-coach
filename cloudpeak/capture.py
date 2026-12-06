"""Passive capture of the game window's client area: a screen grab (``ScreenGrabber``, mss) or a window capture
(``WindowGrabber``, Windows Graphics Capture through cloudpeak.wgc), chosen by ``capture.method``.

- screen (``mss``): a plain desktop screen grab of the rect the game's client area has on screen, the same class
  of OS API a screen recorder uses. Whatever is over the game there is in the frame: our strip (painted black,
  ``blank_rect``), a browser in front.
- window: the game window's own content, copied by the Desktop Window Manager; a window over it is not in the
  frame. Nothing is sent to the game (cloudpeak.wgc says what is and is not done).
- auto (default): the window capture once the in-game check found it to hold on this machine's game (its verdict,
  ``data/capture_check.json``: this machine, this Windows build, and a game window like the one checked - size,
  borderless or not, monitor scale), else the screen grab. The live loop makes that check by itself during a game
  (cloudpeak.autocap); ``python -m cloudpeak selfcheck --capture`` makes it by hand.

Every frame is the client area as H x W x 3 BGR uint8, whichever way it was had (the readers do not know).
``Capture`` is what the live loop uses: the method, the fallback to the screen grab whenever the window capture
fails, comes back black where the screen is not, or is not available, and what it says about it (``on_event``,
the timeline). A grabber must be created and used on one thread.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .winutil import WindowInfo, set_dpi_awareness

METHODS = ("auto", "window", "screen")
VERDICT_NAME = "capture_check.json"  # in the home's data/: written by selfcheck --capture, read by auto
# After the window capture failed (it could not start, gave no frame, came back black where the screen was not):
# the screen grab for this long, then the window capture is tried again (a new game window is tried at once).
# Basis: a failure that stays (exclusive fullscreen) would otherwise start a session (70-100 ms, measured
# 2026-11-27 on test windows) on every look; once a minute it is noise.
RETRY_S = 60.0
# A window-captured frame older than this is no picture of the game now: the game has stopped drawing (or the
# DWM stopped copying it) and the look is skipped like a hidden window. Basis: the game draws 60+ frames a second
# while it is shown; a look waits for a frame at most 0.1 s (wgc.WindowCapture.grab), so a frame seconds old
# means nothing has come for seconds.
STALE_S = 3.0
# While the window capture is in use, the screen grab is taken beside it this often to see whether our strip shows in
# the window capture (it must not: a strip seen there is a mismatch, see MISMATCHES). Basis: RETRY_S's - a screen grab
# (25-91 ms at 1080p-4K, cloudpeak/wgc.py) once a minute is noise.
SPOT_EVERY_S = RETRY_S
# What a window capture in use can do that its verdict said it would not (Capture's mismatch fallbacks): each falls
# back at once, and a verdict the live loop made by itself (made: auto) is then marked failed with it, so that the
# next game checks the window capture again (cloudpeak.autocap). Their names, as the verdict's "failed" lists them:
MISMATCHES = {
    "black": "按窗口截到黑屏而屏幕上不黑",
    "size": "按窗口截的大小和游戏窗口对不上",
    "strip": "按窗口截的画面里有游戏条",
    "stale": "游戏在前台时按窗口截的画面停住了",
}


def blank_rect(image: np.ndarray, rect: tuple[int, int, int, int], origin: tuple[int, int]) -> tuple[float, float, float, float] | None:
    """Paint ``rect`` (left, top, width, height in screen px) black in ``image``, whose top-left pixel is at
    screen ``origin``: our own strip window over the game is then never read as the game, nor does its
    light keep a black grab from reading as black. Returns the painted part as frame fractions (x0, y0, x1,
    y1), None when the rect misses the frame. Only a screen grab has the strip in it."""
    h, w = image.shape[:2]
    x0, y0 = max(0, rect[0] - origin[0]), max(0, rect[1] - origin[1])
    x1, y1 = min(w, rect[0] + rect[2] - origin[0]), min(h, rect[1] + rect[3] - origin[1])
    if x1 <= x0 or y1 <= y0:
        return None
    image[y0:y1, x0:x1] = 0
    return (x0 / w, y0 / h, x1 / w, y1 / h)


class Resized(ValueError):
    """The window capture's frame is not the size the game window was looked up with: the window changed size in
    between (once), or the capture does not give its client area (again and again)."""


@dataclass
class Frame:
    image: np.ndarray  # H x W x 3, BGR, uint8
    ts: float  # time.time() at capture (a window capture: when the game drew it)
    window: WindowInfo
    method: str = "screen"  # "screen": the screen there (our strip included) | "window": the game window's own content
    age: float = 0.0  # seconds between the game drawing it and the grab returning (window capture; 0 for the screen)
    drawn: int | None = None  # window capture: the frame's own time stamp (100 ns), the same for the same frame

    @property
    def is_black(self) -> bool:
        """True when the grab came back (almost) entirely black, e.g. exclusive fullscreen."""
        sample = self.image[::16, ::16]
        return float(sample.mean()) < 2.0


class ScreenGrabber:
    """Thin wrapper around ``mss``; create it on the thread that calls :meth:`grab`."""

    method = "screen"

    def __init__(self) -> None:
        set_dpi_awareness()
        import mss  # imported lazily so the rest of the package works without it

        self._sct = mss.MSS()

    def grab(self, win: WindowInfo) -> Frame:
        if win.width <= 0 or win.height <= 0:
            raise ValueError("window has an empty client area")
        raw = self._sct.grab(win.region)
        # mss returns BGRA; drop alpha and copy so the buffer outlives the next grab.
        image = np.asarray(raw)[:, :, :3].copy()
        return Frame(image=image, ts=time.time(), window=win)

    def close(self) -> None:
        try:
            self._sct.close()
        except Exception:
            pass

    def __enter__(self) -> "ScreenGrabber":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


class WindowGrabber:
    """Window capture of the game window (cloudpeak.wgc): one session per window, started on the first grab of a
    window and again for another window. Raises ``wgc.WgcError`` when it cannot give a frame."""

    method = "window"

    def __init__(self, session: Callable[[int], Any] | None = None) -> None:
        set_dpi_awareness()
        from . import wgc

        self._wgc = wgc
        self._session_factory = session or (lambda hwnd: wgc.WindowCapture(hwnd))
        self._cap: Any = None
        self._hwnd: int | None = None

    @property
    def session(self) -> Any:
        """The current capture session (None before the first grab and after a failure)."""
        return self._cap

    def grab(self, win: WindowInfo) -> Frame:
        if win.width <= 0 or win.height <= 0:
            raise ValueError("window has an empty client area")
        if win.minimized:
            raise self._wgc.WgcClosed("the window is minimized")
        if self._cap is None or self._hwnd != win.hwnd:
            self._end()
            self._cap, self._hwnd = self._session_factory(win.hwnd), win.hwnd
        try:
            image = self._cap.grab()
        except self._wgc.WgcError:
            self._end()  # the next grab starts a new session
            raise
        if image.shape[:2] != (win.height, win.width):  # resized since the window was looked up: the screen grab's rect is stale too
            raise Resized(f"captured {image.shape[1]}x{image.shape[0]}, the window was {win.width}x{win.height}")
        age = float(getattr(self._cap, "age_s", None) or 0.0)
        return Frame(image=image, ts=time.time() - age, window=win, method="window", age=age, drawn=getattr(self._cap, "last_time", None))

    def _end(self) -> None:
        if self._cap is not None:
            try:
                self._cap.close()
            except Exception:
                pass
        self._cap, self._hwnd = None, None

    def close(self) -> None:
        self._end()

    def __enter__(self) -> "WindowGrabber":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


# ------------------------------------------------------------------ the verdict of the in-game check


def verdict_path() -> Path:
    from .config import DATA_DIR

    return DATA_DIR / VERDICT_NAME


def load_verdict(path: Path | None = None) -> dict[str, Any] | None:
    """The last ``selfcheck --capture`` verdict (None: never run, or unreadable)."""
    try:
        data = json.loads((path or verdict_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save_verdict(verdict: dict[str, Any], path: Path | None = None) -> Path:
    from .extstats import atomic_write_json

    target = path or verdict_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(target, verdict)
    return target


def machine_id() -> str | None:
    """A tag of this Windows installation, kept in the verdict: a hash of its MachineGuid (the computer's name where
    that cannot be read), so that a verdict copied with a home to another computer is not taken for one of that
    computer's game. Only a hash is kept, and only in the verdict file (not in git)."""
    import hashlib
    import platform

    raw = None
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                raw = str(winreg.QueryValueEx(key, "MachineGuid")[0])
        except OSError:
            raw = None
    raw = raw or platform.node()
    return hashlib.sha256(("cloudpeak capture check " + raw).encode("utf-8")).hexdigest()[:16] if raw else None


# What a verdict is of, besides the machine and its Windows build: the game window it was checked on. The check
# holds for that window: its class (the game client, not some other window), its client size, where its client
# area lies in its frame (0, 0: borderless; a title bar and borders move it, which is what the crop of a window
# capture must get right) and the effective DPI of its monitor (another scale changes the frame around it).
WINDOW_KEYS = ("class", "size", "client_offset", "dpi")


def window_desc(win: WindowInfo, client_offset: tuple[int, int] | None, dpi: int | None) -> dict[str, Any]:
    return {"class": win.cls, "size": [int(win.width), int(win.height)],
            "client_offset": [int(client_offset[0]), int(client_offset[1])] if client_offset else None,
            "dpi": int(dpi) if dpi else None}


def describe_window(win: WindowInfo) -> dict[str, Any]:
    """``window_desc`` of the game window now, asked of the window manager (read-only: where the client area lies
    in the window's frame - cloudpeak.wgc.client_offset - and the DPI of its monitor). Unknown parts are None,
    which matches no verdict. The process is made per-monitor DPI aware first, as for a grab: the DWM's frame bounds
    are physical px whatever the process, the client area's position only once it is aware."""
    try:
        from .wgc import client_offset
        from .winutil import monitor_info

        set_dpi_awareness()
        off = client_offset(win.hwnd)
        mon = monitor_info(win.hwnd)
        return window_desc(win, off[:2] if off else None, mon.dpi if mon else None)
    except Exception:
        return window_desc(win, None, None)


def window_text(desc: dict[str, Any], cls: bool = False) -> str:
    """A game window as the owner would name it: 3840x2160，无边框，缩放 175%."""
    size = "x".join(str(v) for v in desc.get("size") or []) or "大小不明"
    off = desc.get("client_offset")
    style = "样式不明" if not off else ("无边框" if list(off) == [0, 0] else "带标题栏")
    dpi = desc.get("dpi")
    scale = f"缩放 {round(dpi * 100 / 96)}%" if type(dpi) is int and dpi > 0 else "缩放不明"
    return f"{size}，{style}，{scale}" + (f"，窗口类 {desc.get('class')}" if cls else "")


def _well_formed(verdict: dict[str, Any]) -> bool:
    """The file as selfcheck --capture writes it (a hand-edited "yes" or "26300" is not one)."""
    game = verdict.get("game_window")
    return (type(verdict.get("windows_build")) is int and type(verdict.get("window_ok")) is bool
            and verdict.get("background_ok") in (True, False, None) and isinstance(verdict.get("machine"), (str, type(None)))
            and verdict.get("made") in (None, "hand", "auto")  # None: written before verdicts said who made them (by hand)
            and isinstance(game, dict) and all(k in game for k in WINDOW_KEYS))


def made_text(verdict: dict[str, Any] | None) -> str:
    """Who made the verdict and when, as the owner reads it: 对局中自动查的（2026-11-29 20:05） / 手动查的（...）; and
    who measured its background item when that was done later."""
    if not isinstance(verdict, dict):
        return "还没查过"
    auto = verdict.get("made") == "auto"
    out = ("对局中自动查的" if auto else "手动查的") + f"（{verdict.get('checked_at') or '时间不明'}）"
    bad = verdict.get("invalidated")
    if isinstance(bad, dict):
        out += f"，{bad.get('at') or ''} 用的时候对不上了"
    if verdict.get("background_made") == "auto":
        out += f"；被挡住时还画不画是对局中自动量的（{verdict.get('background_at') or '时间不明'}）"
    return out


NOT_AUTO = "capture.method 不是 auto"  # self_check_off's first reason: the live loop checks nothing by itself then


def border_seen(verdict: dict[str, Any] | None, build: int | None, machine: str | None = None) -> bool:
    """A verdict of this Windows build and machine found a yellow border round the captured game (its border item
    failed, whoever made it): the border is the system's, so another check on this build would draw it again."""
    if not isinstance(verdict, dict) or not _well_formed(verdict) or verdict.get("window_ok") is not False:
        return False
    if (build is not None and verdict.get("windows_build") != build) or (machine is not None and verdict.get("machine") != machine):
        return False
    return any(isinstance(i, dict) and i.get("key") == "border" and i.get("status") == "failed" for i in verdict.get("items") or [])


def self_check_off(method: str, build: int | None, verdict: dict[str, Any] | None = None, machine: str | None = None,
                   strip_off: str | None = None) -> str | None:
    """Why the live loop does not check the window capture by itself in a game here (None: it does, whenever no verdict
    lets the window capture in - cloudpeak.autocap), as the owner reads it:

    - capture.method is not auto: window and screen are the owner's own choice (NOT_AUTO)
    - a Windows before wgc.BORDER_OFF_BUILD (Windows 10): a capture session cannot be asked for no yellow border, so
      the check would draw one round the game - every game, since its failed verdict is checked again the next
    - no strip to take for the cover (``strip_off``: cloudpeak.autocap.strip_off's why): the check could not conclude
    - a verdict of this build and machine already found the border (``border_seen``): checking again would draw it
      again; another Windows build is checked again (an update can change it), and selfcheck --capture by hand

    Then nothing is checked automatically and the reasons say so (``verdict_allows``'s ``off``)."""
    if method != "auto":
        return NOT_AUTO
    from .wgc import BORDER_OFF_BUILD

    if build is not None and build < BORDER_OFF_BUILD:
        return f"这个 Windows（build {build}）按窗口截时关不掉黄框"
    if strip_off:
        return strip_off
    if border_seen(verdict, build, machine):
        return "上次查到按窗口截时游戏窗口边上有黄框"
    return None


def verdict_allows(verdict: dict[str, Any] | None, build: int | None, *, machine: str | None = None,
                   window: dict[str, Any] | None = None, off: str | None = None) -> tuple[bool, bool, str]:
    """What the in-game check allows: (window capture, reading while the game is covered or not in front, why).
    Both need a verdict of this Windows build (an update can change what the capture does), of this machine
    (``machine``: ``machine_id``; None = not compared) and, once the game window is known (``window``:
    ``describe_window``), of a window like it - WINDOW_KEYS all the same. Without ``window`` it says what the
    verdict allows for a window like the one checked. ``off``: why the live loop does not check by itself here
    (``self_check_off``; None: it does) - what the reason says comes next."""
    # Every way to no verdict ends in the check being made again: by the live loop itself in a game (capture.method
    # auto, cloudpeak.autocap), or by hand (the command named, which the app's self-test replaces with its own way) -
    # by hand only, when the live loop does not check here (``off``).
    hand = "（可以开着对局运行 python -m cloudpeak selfcheck --capture 手动查）"
    if off:
        first = again = f"{off}，对局中不自己查{hand}"
        later = ""
    else:
        first, again, later = "对局中会自己查（也可以开着对局运行 python -m cloudpeak selfcheck --capture）", "对局中会自己再查", "下一局"

    def also(text: str) -> str:  # the manual way beside the automatic one (already said when off)
        return "" if off else text

    if not verdict:
        return False, False, f"还没在对局里查过按窗口截：{first}"
    if not _well_formed(verdict):
        return False, False, (f"按窗口截的结论文件（data/{VERDICT_NAME}）格式不对：{again}"
                              + also("（也可以开着对局再跑一次 python -m cloudpeak selfcheck --capture）"))
    if build is not None and verdict.get("windows_build") != build:
        return False, False, (f"按窗口截是在 Windows build {verdict.get('windows_build')} 上查的，现在是 {build}：{again}"
                              + also("（也可以再运行一次 selfcheck --capture）"))
    if machine is not None and verdict.get("machine") != machine:
        return False, False, (f"按窗口截的结论是在别的电脑（或重装前的系统）上查的：{again}"
                              + also("（也可以在这台电脑上开着对局再跑一次 selfcheck --capture）"))
    checked = verdict["game_window"]
    if verdict.get("window_ok") is not True:
        failed = "、".join(verdict.get("failed") or []) or "有一项没过"
        bad = verdict.get("invalidated")
        if isinstance(bad, dict):
            return False, False, f"对局中自动查过的按窗口截后来用的时候对不上（{failed}，{bad.get('at', '')}）：{later}{again}"
        return False, False, f"对局里查过按窗口截，没过（{failed}，{verdict.get('checked_at', '')}）：{later}{again}"
    if window is not None and any(window.get(k) != checked.get(k) for k in WINDOW_KEYS):
        cls = window.get("class") != checked.get("class")
        return False, False, (f"按窗口截查的是 {window_text(checked, cls)} 的游戏窗口，现在是 {window_text(window, cls)}："
                              f"{again}" + also("（也可以开着这样的对局再跑一次 selfcheck --capture）"))
    background = verdict.get("background_ok") is True
    where = f"{verdict.get('checked_at', '')}，{window_text(checked)}" + ("" if window is not None else "；游戏窗口要和那时一样")
    if background:
        return True, True, f"对局里查过按窗口截，可用（{where}）"
    measures = off != NOT_AUTO  # the background item is measured by the live loop whenever capture.method is auto
    if verdict.get("background_ok") is False:
        tail = "；游戏被挡住、不在前台时上次量的是不画了，被挡住时照旧不读" + ("，下一局被挡住时再量" if measures else "")
    else:
        tail = "；游戏被挡住、不在前台时还画不画还没量，被挡住时照旧不读" + ("，对局中游戏被挡住时会自己量" if measures else "")
    return True, False, f"对局里查过按窗口截，可用（{where}）" + tail


# ------------------------------------------------------------------ what the live loop uses


class Capture:
    """The capture the live loop (and selfcheck, doctor, snap) uses, by ``method`` (auto | window | screen).

    ``in_use`` is the method the next grab tries ("window" or "screen") and ``reason`` why; ``reads_covered`` is
    True when a covered or background game may be read (the window capture is in use and the in-game check
    found the game drawing while not in front). The verdict holds for the machine and the game window it was
    checked on: the method is decided again for each game window that is not like the last one decided for
    (``describe``: its size, style, monitor scale), and whenever ``verdict_file`` changes (selfcheck --capture run
    while the panel is open: no restart needed). Every change is said through ``on_event(kind, **fields)``.
    A grab that the window capture cannot give is the screen grab's (``fallback``), and the window capture
    rests RETRY_S after that (a new game window is tried at once).

    A mismatch (MISMATCHES: a black frame where the screen is not, a frame of another size twice running, our
    strip seen in it - looked at every SPOT_EVERY_S beside a screen grab, ``strip`` - or a stale frame while the
    game is in front and not covered) falls back the same way and marks a verdict the live loop made by itself
    (made: auto) failed (``invalidations`` counts them), so that it is checked again."""

    def __init__(self, method: str = "auto", *, verdict: dict[str, Any] | None = None, verdict_file: Path | None = None,
                 build: int | None = None, machine: str | None = None,
                 describe: Callable[[WindowInfo], dict[str, Any]] | None = None,
                 available: Callable[[], tuple[bool, str]] | None = None, screen: Callable[[], Any] | None = None,
                 window: Callable[[], Any] | None = None, on_event: Callable[..., None] | None = None,
                 covering: Callable[[], Any] | None = None, visible: Callable[[WindowInfo], float] | None = None,
                 uncovered: Callable[[WindowInfo], np.ndarray] | None = None, strip: Callable[[], Any] | None = None,
                 strip_off: str | None = None, min_visible: float = 0.75, clock: Callable[[], float] = time.monotonic) -> None:
        self.requested = method if method in METHODS else "auto"
        self._screen_factory = screen or ScreenGrabber
        self._window_factory = window or WindowGrabber
        self._on_event = on_event or (lambda kind, **fields: None)
        self._covering = covering or (lambda: None)  # our strip's rect on screen (blanked in a screen grab before judging it black)
        # our strip's rect while it is whole and on top of the game there (None otherwise): where a window capture
        # in use is compared with the screen grab every SPOT_EVERY_S
        self._strip = strip or (lambda: None)
        self._strip_off = strip_off  # why the live loop has no strip to check the window capture with (autocap.strip_off)
        self._spot_at: float | None = None
        self.invalidations = 0  # verdicts made automatically that a mismatch marked failed (cloudpeak.autocap reads it)
        self._visible = visible
        self._uncovered = uncovered or _uncovered_cells  # GRID-shaped: True where the game itself is on top
        self._resized = 0  # window captures in a row whose size was not the window's
        self._min_visible = float(min_visible)
        self._clock = clock
        self._stale = False
        self._screen: Any = None
        self._window: Any = None
        self._rest_until = 0.0
        self._rest_hwnd: int | None = None
        self.fallbacks = 0
        self._said: dict[tuple[int, str], float] = {}  # (game window, fallback reason) -> when it was last said
        # verdict_file: the verdict is read from it (in place of ``verdict``) and again on each grab it has changed
        self._verdict_file = verdict_file if self.requested != "screen" else None
        self._verdict_stamp = _stamp(self._verdict_file) if self._verdict_file is not None else None
        if self._verdict_file is not None:
            verdict = load_verdict(self._verdict_file)
        self._verdict, self._build, self._machine = verdict, build, machine
        self._describe = describe or describe_window
        self._available = available or _probe
        self._availability: tuple[bool, str] | None = None  # asked once, when first needed
        self._desc: dict[str, Any] | None = None  # the game window the method was last decided for
        self.in_use, self.reason, self._reads_covered = self._decide(None)
        self.method = self.in_use  # the method of the last frame (before any: the one tried first)
        self._say_method()

    def _decide(self, desc: dict[str, Any] | None) -> tuple[str, str, bool]:
        """(method, why, reads covered) for a game window like ``desc`` (None: before one is seen)."""
        if self.requested == "screen":
            return "screen", "capture.method: screen", False
        allowed, background, why = verdict_allows(self._verdict, self._build, machine=self._machine, window=desc, off=self.self_check_off)
        if self.requested == "auto" and not allowed:
            return "screen", why, False
        if self._availability is None:
            self._availability = self._available()
        ok, unavailable = self._availability
        if not ok:
            return "screen", f"这台机器不能按窗口截：{unavailable}", False
        return "window", why if self.requested == "auto" else "capture.method: window（" + why + "）", allowed and background

    @property
    def window_desc(self) -> dict[str, Any] | None:
        """The game window the method was last decided for (``describe``; None before one, or without a verdict)."""
        return self._desc

    @property
    def verdict(self) -> dict[str, Any] | None:
        """The verdict the method was last decided by (read from ``verdict_file`` when it changed)."""
        return self._verdict

    @property
    def verdict_file(self) -> Path | None:
        return self._verdict_file

    @property
    def build(self) -> int | None:
        return self._build

    @property
    def machine(self) -> str | None:
        return self._machine

    @property
    def self_check_off(self) -> str | None:
        """Why the live loop does not check the window capture by itself here (``self_check_off``; None: it does)."""
        return self_check_off(self.requested, self._build, self._verdict, self._machine, self._strip_off)

    def check_wanted(self, desc: dict[str, Any]) -> bool:
        """Whether the live loop's own in-game check (cloudpeak.autocap) is wanted for a game window like ``desc``:
        capture.method auto, this machine can capture a window at all, nothing keeps the check off here
        (``self_check_off``: a Windows that cannot switch the yellow border off, no strip to cover with, a border found
        on this build) and no
        verdict lets the window capture be used for such a window (none, another build or machine, a failed or
        invalidated one, another window)."""
        if self.requested != "auto":
            return False
        if self._availability is None:
            self._availability = self._available()
        if not self._availability[0] or self.self_check_off:
            return False
        return not verdict_allows(self._verdict, self._build, machine=self._machine, window=desc)[0]

    @property
    def background_wanted(self) -> bool:
        """The window capture is in use (not resting) under a verdict for this game window that has not found the
        game drawing while it is covered and not in front: the live loop measures that by itself
        (cloudpeak.autocap), and until then a covered game is not read."""
        if self.in_use != "window" or self._rest_until or self._desc is None:
            return False
        allowed, background, _ = verdict_allows(self._verdict, self._build, machine=self._machine, window=self._desc)
        return allowed and not background

    def _say_method(self) -> None:
        self._on_event("capture", event="method", requested=self.requested, method=self.in_use, reason=self.reason,
                       reads_covered=self.reads_covered)

    def follow(self, win: WindowInfo) -> None:
        """Decide again when this game window is not like the one decided for (another size, style or monitor
        scale, another client): a verdict holds for a window like the one it was checked on. Without a verdict
        there is nothing a window could change."""
        if self.requested == "screen" or not isinstance(self._verdict, dict):
            return
        desc = self._describe(win)
        if desc == self._desc:
            return
        first, self._desc = self._desc is None, desc
        decided, was = self._decide(desc), (self.in_use, self.reason, self._reads_covered)
        # the first game window that is like the one checked only makes the reason exact: not said again
        self._apply(decided, say=not first or (decided[0], decided[2]) != (was[0], was[2]))

    def _apply(self, decided: tuple[str, str, bool], *, say: bool) -> None:
        if decided == (self.in_use, self.reason, self._reads_covered):
            return
        if decided[0] != self.in_use:
            self._spot_at = None  # the strip is looked for SPOT_EVERY_S after the window capture comes in
        self.in_use, self.reason, self._reads_covered = decided
        if self.in_use != "window" and self._window is not None:  # its session is not needed now
            try:
                self._window.close()
            except Exception:
                pass
            self._window = None
        if say:
            self._say_method()

    def _reload(self, win: WindowInfo) -> None:
        """The verdict file changed (written, replaced, removed): read it and decide again for this game window."""
        if self._verdict_file is None:
            return
        stamp = _stamp(self._verdict_file)
        if stamp == self._verdict_stamp:
            return
        self._verdict_stamp, self._verdict = stamp, load_verdict(self._verdict_file)
        self._desc = self._describe(win) if isinstance(self._verdict, dict) else None
        # a new verdict was made just now (by the live loop's own check or by hand), capturing the window: a rest after
        # an earlier failure of the window capture is over
        self._rest_until, self._rest_hwnd = 0.0, None
        self._apply(self._decide(self._desc), say=True)

    @property
    def reads_covered(self) -> bool:
        """A covered game may be read: the window capture is in use (not resting after a failure) and the in-game
        check found the game drawing while not in front. A frame that came from the screen all the same is
        never read as a covered game (live checks ``Frame.method``)."""
        return self._reads_covered and not self._rest_until

    def _screen_grabber(self) -> Any:
        if self._screen is None:
            self._screen = self._screen_factory()
        return self._screen

    def refresh(self, win: WindowInfo) -> None:
        """Bring the method up to date for this game window (the verdict file read again if it changed, the method
        decided again for a window not like the last one): ``grab`` does it first, and the live loop before it asks
        ``reads_covered`` of a covered game, which is then the answer for this window."""
        self._reload(win)
        self.follow(win)

    def grab(self, win: WindowInfo) -> Frame:
        self.refresh(win)
        if self.in_use == "window" and self._window_turn(win):
            from .wgc import WgcError

            try:
                if self._window is None:
                    self._window = self._window_factory()
                frame = self._window.grab(win)
            except Resized as exc:
                self._resized += 1
                if self._resized < 2:  # the window changed size since it was looked up: the screen grab for this look only
                    self.method = "screen"
                    return self._screen_grabber().grab(win)
                return self._fallback(win, f"window capture failed: {exc}"[:300], "size")  # twice running: it does not fit
            except (WgcError, OSError, ValueError) as exc:
                return self._fallback(win, f"window capture failed: {exc}"[:300])
            self._resized = 0
            if frame.is_black and self._screen_shows_more(win):  # the screen shows the game and the window capture does not
                return self._fallback(win, "window capture black where the screen is not", "black")
            stale = frame.age > STALE_S
            if stale and self._in_front(win):  # the game is in front and draws: the capture is not getting its frames
                return self._fallback(win, f"window capture stale ({frame.age:.1f} s) while the game is in front", "stale")
            if stale != self._stale:
                self._stale = stale
                self._on_event("capture", event="stale" if stale else "fresh", age=round(frame.age, 1))
            if self._strip_seen(win, frame):
                return self._fallback(win, "our strip seen in the window capture", "strip")
            self.method = "window"
            if self._rest_until:
                self._rest_until, self._rest_hwnd = 0.0, None
                self._on_event("capture", event="window_back", method="window")
            return frame
        frame = self._screen_grabber().grab(win)
        self.method = "screen"
        return frame

    def _screen_shows_more(self, win: WindowInfo) -> bool:
        """A black window capture against the screen: the screen grab of the game is not black where the game itself
        is on top (``uncovered``: our strip, a window over part of the game, are not judged - a fade is black on both,
        whatever is lit over it; a covered game cannot be judged)."""
        visible = self._visible or _visible_fraction
        if visible(win) < self._min_visible:
            return False
        screen = self._screen_grabber().grab(win)
        rect = self._covering()
        if rect:
            blank_rect(screen.image, rect, (win.left, win.top))
        return not black_where(screen.image, self._uncovered(win))

    def _in_front(self, win: WindowInfo) -> bool:
        """The game is the foreground window and not covered (capture.min_visible): it draws, whatever it does when
        it is not in front."""
        return bool(win.foreground) and (self._visible or _visible_fraction)(win) >= self._min_visible

    def _strip_seen(self, win: WindowInfo, frame: Frame) -> bool:
        """Every SPOT_EVERY_S while the game is in front: a screen grab beside this window-captured frame, compared
        where our strip is whole and on top (``strip``; capcheck.strip_alike, the automatic check's cover item): as
        alike as SAME_MIN there, the window capture shows the strip. The live loop gives the strip's rect only after a
        look that showed a round of the game (LiveMonitor._spot_strip), where the automatic check looks too; without
        it the spot check waits for the next look that has it."""
        now = self._clock()
        if self._spot_at is None:
            self._spot_at = now + SPOT_EVERY_S  # the check that let the window capture in looked at it just now
        if now < self._spot_at or not self._in_front(win):
            return False
        rect = self._strip()
        if not rect:
            return False
        from .capcheck import SAME_MIN, is_black, strip_alike

        self._spot_at = now + SPOT_EVERY_S
        screen = self._screen_grabber().grab(win)
        if is_black(screen.image) or frame.is_black:
            return False
        alike = strip_alike(screen.image, frame.image, rect, (win.left, win.top))
        return alike is not None and alike >= SAME_MIN

    def _invalidate(self, kind: str, reason: str) -> None:
        """A mismatch of the window capture in use: a verdict the live loop made by itself (made: auto) that let it in
        is written back failed with it (``invalidated``), so that the next game checks it again. A verdict made by
        hand stays as it is: its owner re-checks with selfcheck --capture."""
        v = self._verdict
        if self._verdict_file is None or not isinstance(v, dict) or v.get("made") != "auto" or v.get("window_ok") is not True:
            return
        bad = {**v, "window_ok": False, "failed": [MISMATCHES[kind]],
               "invalidated": {"at": time.strftime("%Y-%m-%d %H:%M"), "kind": kind, "reason": reason}}
        try:
            save_verdict(bad, self._verdict_file)
        except OSError as exc:
            self._on_event("capture", event="invalidate_failed", mismatch=kind, error=repr(exc)[:200])
            return
        self.invalidations += 1
        self._on_event("capture", event="invalidated", mismatch=kind, name=MISMATCHES[kind], reason=reason, made="auto")

    def _window_turn(self, win: WindowInfo) -> bool:
        """The window capture is tried unless it is resting after a failure on this same window."""
        if not self._rest_until:
            return True
        return win.hwnd != self._rest_hwnd or self._clock() >= self._rest_until

    def _fallback(self, win: WindowInfo, reason: str, mismatch: str | None = None) -> Frame:
        self.fallbacks += 1
        if mismatch is not None:
            self._invalidate(mismatch, reason)
        self._spot_at = None
        if self._window is not None:
            try:
                self._window.close()
            except Exception:
                pass
            self._window = None
        now = self._clock()
        self._rest_until, self._rest_hwnd = now + RETRY_S, win.hwnd
        # Every fallback is said, with its reason: a retry after the rest that fails again (perhaps for another
        # reason) and a new game window that fails at once, too. Only the same reason on the same window is said at
        # most once per RETRY_S (a retry on one window comes no sooner; two windows taking turns could otherwise
        # say it every look).
        self._said = {k: t for k, t in self._said.items() if now - t < RETRY_S}
        if (win.hwnd, reason) not in self._said:
            self._said[(win.hwnd, reason)] = now
            self._on_event("capture", event="fallback", method="screen", reason=reason, retry_s=RETRY_S, fallbacks=self.fallbacks)
        self.method = "screen"
        return self._screen_grabber().grab(win)

    def close(self) -> None:
        for g in (self._window, self._screen):
            if g is not None:
                try:
                    g.close()
                except Exception:
                    pass
        self._window = self._screen = None

    def __enter__(self) -> "Capture":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def black_where(image: np.ndarray, mask: np.ndarray) -> bool:
    """True when ``image`` is (almost) black in the cells ``mask`` marks (a grid of them over the image), judged as
    ``Frame.is_black`` judges a whole frame; True when no cell is marked (nothing to judge by)."""
    h, w = image.shape[:2]
    gy, gx = mask.shape
    parts = [image[iy * h // gy:(iy + 1) * h // gy:16, ix * w // gx:(ix + 1) * w // gx:16].reshape(-1, image.shape[2])
             for iy in range(gy) for ix in range(gx) if mask[iy, ix]]
    parts = [p for p in parts if p.size]
    return True if not parts else float(np.concatenate(parts).mean()) < 2.0


def _uncovered_cells(win: WindowInfo) -> np.ndarray:
    from .winutil import uncovered_cells

    return uncovered_cells(win)


def _stamp(path: Path) -> tuple[int, int] | None:
    """When the file was last written and its size (None: not there): a change means read it again."""
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _visible_fraction(win: WindowInfo) -> float:
    from .winutil import visible_fraction

    return visible_fraction(win)


def _probe() -> tuple[bool, str]:
    from . import wgc

    return wgc.probe()


def windows_build() -> int | None:
    """The Windows build number (None off Windows), had without cloudpeak.wgc: ``capture.method: screen``, the way
    back to the screen grab alone, needs nothing of the window capture's module, not even its import."""
    return int(sys.getwindowsversion().build) if sys.platform == "win32" else None


def open_capture(cfg: dict[str, Any], on_event: Callable[..., None] | None = None, **kw: Any) -> Capture:
    """``Capture`` by the config's ``capture.method`` and the saved verdict of the in-game check (``screen``
    reads neither the verdict nor anything of cloudpeak.wgc)."""
    cap = cfg.get("capture") or {}
    method = str(cap.get("method") or "auto")
    if "verdict" not in kw and method != "screen":
        kw["verdict_file"] = verdict_path()  # read now and again whenever selfcheck --capture writes it
    build = kw.pop("build") if "build" in kw else windows_build()
    if "machine" not in kw:
        kw["machine"] = machine_id() if method != "screen" else None
    return Capture(method, build=build, on_event=on_event, min_visible=float(cap.get("min_visible", 0.75)), **kw)

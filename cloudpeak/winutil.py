"""Windows helpers (ctypes only): DPI awareness, locating the game window, geometry.

Everything here is a read-only query against the window manager. Nothing
touches the game process itself: no process handle is opened, no memory is
read, no input is sent, nothing is injected.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import threading
from typing import Any
from dataclasses import dataclass

_IS_WINDOWS = sys.platform == "win32"

if _IS_WINDOWS:
    _user32 = ctypes.windll.user32
    _EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    _user32.WindowFromPoint.argtypes = [wt.POINT]
    _user32.WindowFromPoint.restype = wt.HWND
    _user32.GetAncestor.argtypes = [wt.HWND, ctypes.c_uint]
    _user32.GetAncestor.restype = wt.HWND
    _user32.GetForegroundWindow.restype = wt.HWND
    _user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    _user32.MonitorFromWindow.restype = wt.HMONITOR
    _user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
    _user32.MonitorFromPoint.restype = wt.HMONITOR
    _user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.c_void_p]

_GA_ROOT = 2
_MONITOR_DEFAULTTOPRIMARY = 1
_MONITOR_DEFAULTTONEAREST = 2
_dpi_set = False
# Our own windows drawn over the game (the strip, cloudpeak.stripwin): visible_fraction counts a sample
# point under one of them as the game, so the strip does not stop the capture. The readers keep out of
# the strip's rect (vision.STRIP_RECT).
_overlays: set[int] = set()
_overlays_lock = threading.Lock()


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


@dataclass(frozen=True)
class MonitorInfo:
    left: int  # the whole monitor, physical screen pixels
    top: int
    width: int
    height: int
    dpi: int  # effective DPI: 96 = 100 %, 168 = 175 %

    @property
    def scale(self) -> float:
        return self.dpi / 96.0


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    pid: int
    title: str
    cls: str
    left: int  # client area, physical screen pixels (may be negative on multi-monitor setups)
    top: int
    width: int
    height: int
    minimized: bool
    foreground: bool

    @property
    def region(self) -> dict[str, int]:
        """The client area as an mss-style monitor dict."""
        return {"left": self.left, "top": self.top, "width": self.width, "height": self.height}


def set_dpi_awareness() -> None:
    """Make this process per-monitor DPI aware so all coordinates are physical pixels."""
    global _dpi_set
    if _dpi_set or not _IS_WINDOWS:
        return
    _dpi_set = True
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        if _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            _user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def _window_text(hwnd: int) -> str:
    n = _user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _describe(hwnd: int) -> WindowInfo:
    pid = wt.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    client = wt.RECT()
    _user32.GetClientRect(hwnd, ctypes.byref(client))
    origin = wt.POINT(0, 0)
    _user32.ClientToScreen(hwnd, ctypes.byref(origin))
    return WindowInfo(
        hwnd=int(hwnd),
        pid=int(pid.value),
        title=_window_text(hwnd),
        cls=_class_name(hwnd),
        left=int(origin.x),
        top=int(origin.y),
        width=int(client.right - client.left),
        height=int(client.bottom - client.top),
        minimized=bool(_user32.IsIconic(hwnd)),
        foreground=int(_user32.GetForegroundWindow() or 0) == int(hwnd),
    )


def find_game_window(
    titles: tuple[str, ...] = ("TFT",),
    class_names: tuple[str, ...] = ("UnrealWindow",),
) -> WindowInfo | None:
    """Locate the visible top-level game window.

    A window matches when its title (stripped, case-insensitive) equals one of
    ``titles`` and, if ``class_names`` is non-empty, its class is one of them.
    When several match, the largest client area wins.
    """
    if not _IS_WINDOWS:
        return None
    set_dpi_awareness()
    wanted_titles = {t.strip().casefold() for t in titles}
    wanted_classes = {c.casefold() for c in class_names}
    found: list[WindowInfo] = []

    def _cb(hwnd, _lparam):
        if not _user32.IsWindowVisible(hwnd):
            return True
        if _window_text(hwnd).strip().casefold() not in wanted_titles:
            return True
        if wanted_classes and _class_name(hwnd).casefold() not in wanted_classes:
            return True
        found.append(_describe(hwnd))
        return True

    _user32.EnumWindows(_EnumWindowsProc(_cb), 0)
    if not found:
        return None
    return max(found, key=lambda w: w.width * w.height)


def add_overlay(hwnd: int) -> None:
    """Count ``hwnd`` (a window of ours over the game) as the game in ``visible_fraction``."""
    with _overlays_lock:
        _overlays.add(int(hwnd))


def remove_overlay(hwnd: int) -> None:
    with _overlays_lock:
        _overlays.discard(int(hwnd))


def overlays() -> frozenset[int]:
    with _overlays_lock:
        return frozenset(_overlays)


def visible_fraction(win: WindowInfo, grid: int = 3) -> float:
    """Fraction of sample points inside the client area whose top-most window is ``win`` (or one of
    our own overlays, ``add_overlay``: the strip sits over the game on purpose).

    Used to skip frames while another window covers the game (a region screen
    grab would otherwise read that other window).
    """
    if not _IS_WINDOWS or win.minimized or win.width <= 0 or win.height <= 0:
        return 0.0
    game = {win.hwnd} | overlays()
    hits = 0
    total = 0
    for iy in range(grid):
        for ix in range(grid):
            x = win.left + int(win.width * (ix + 0.5) / grid)
            y = win.top + int(win.height * (iy + 0.5) / grid)
            top = _user32.WindowFromPoint(wt.POINT(x, y))
            root = _user32.GetAncestor(top, _GA_ROOT) if top else None
            total += 1
            if root and int(root) in game:
                hits += 1
    return hits / total if total else 0.0


def overlay_share(rect: tuple[int, int, int, int], grid: int = 3) -> float:
    """Share of a ``grid`` x ``grid`` of points inside ``rect`` (left, top, width, height in physical screen px) whose
    top-most window is one of our own overlays (``add_overlay``: the strip): where the strip is, the screen shows it.
    A window marked click-through (WS_EX_TRANSPARENT) is passed over by the window manager's hit test and not counted."""
    if not _IS_WINDOWS or rect[2] <= 0 or rect[3] <= 0:
        return 0.0
    ours = overlays()
    if not ours:
        return 0.0
    hits = 0
    for iy in range(grid):
        for ix in range(grid):
            x = rect[0] + int(rect[2] * (ix + 0.5) / grid)
            y = rect[1] + int(rect[3] * (iy + 0.5) / grid)
            top = _user32.WindowFromPoint(wt.POINT(x, y))
            root = _user32.GetAncestor(top, _GA_ROOT) if top else None
            hits += bool(root) and int(root) in ours
    return hits / (grid * grid)


def uncovered_cells(win: WindowInfo, grid: tuple[int, int] = (16, 9)) -> Any:
    """A ``grid`` (columns, rows) of cells over the client area as a rows x columns bool array: True where the
    top-most window at the cell's centre is the game window itself (our own overlays and any other window are
    False: in a screen grab they are what shows there)."""
    import numpy as np

    gx, gy = grid
    out = np.zeros((gy, gx), dtype=bool)
    if not _IS_WINDOWS or win.minimized or win.width <= 0 or win.height <= 0:
        return out
    for iy in range(gy):
        for ix in range(gx):
            x = win.left + int(win.width * (ix + 0.5) / gx)
            y = win.top + int(win.height * (iy + 0.5) / gy)
            top = _user32.WindowFromPoint(wt.POINT(x, y))
            root = _user32.GetAncestor(top, _GA_ROOT) if top else None
            out[iy, ix] = bool(root) and int(root) == int(win.hwnd)
    return out


def client_rect(hwnd: int | None) -> tuple[int, int, int, int] | None:
    """``hwnd``'s client area in physical screen px (left, top, width, height); None without a live window."""
    if not _IS_WINDOWS or not hwnd or not _user32.IsWindow(wt.HWND(hwnd)):
        return None
    set_dpi_awareness()
    w = _describe(hwnd)
    return (w.left, w.top, w.width, w.height) if w.width > 0 and w.height > 0 else None


def monitor_info(hwnd: int | None = None) -> MonitorInfo | None:
    """The monitor ``hwnd`` is on (nearest), or the primary monitor without a (live) ``hwnd``: its rect in
    physical pixels and its effective DPI (this process is made per-monitor DPI aware first)."""
    if not _IS_WINDOWS:
        return None
    set_dpi_awareness()
    hmon = _user32.MonitorFromWindow(wt.HWND(hwnd), _MONITOR_DEFAULTTONEAREST) if hwnd else None
    if not hmon:  # no window, or it is gone: the primary monitor
        hmon = _user32.MonitorFromPoint(wt.POINT(0, 0), _MONITOR_DEFAULTTOPRIMARY)
    if not hmon:
        return None
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    if not _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    dpi_x, dpi_y = wt.UINT(96), wt.UINT(96)
    try:
        ctypes.windll.shcore.GetDpiForMonitor(wt.HMONITOR(hmon), 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))  # MDT_EFFECTIVE_DPI
    except (AttributeError, OSError):
        pass
    r = mi.rcMonitor
    return MonitorInfo(left=int(r.left), top=int(r.top), width=int(r.right - r.left), height=int(r.bottom - r.top),
                       dpi=int(dpi_x.value) or 96)

"""The strip: a small window over the game screen, always on top while a game is on. Once it is up nothing
done to it takes the focus from the game (a click, a hotkey, 收起 / 展开, hiding, moving, closing), and a click on
one of its controls is done by the panel (lock / unlock, the next comp, 收起). The one moment the focus can leave
the game is the launch, when Edge activates its new window: it is handed back (see Focus below).

It shows the panel's ``/strip`` page (cloudpeak/web/strip.html) with Edge in app mode (``msedge --app``)
and its own profile under ``data/strip-profile``, so the owner's own Edge is never touched. No new
dependency: ctypes only. What Edge does and what is done about it (measured on this machine: Edge
158, Windows 11, 3840x2160 at 175 %):

- Place: the strip follows the game window (strip.follow_game, the default): its rect is the keep-out zone
  of the game's client area (``game_rect``: vision.STRIP_RECT in physical px, the same share of the frame
  at every resolution and display scaling), and the page scales its 560 x 250 design to it (``/strip?fit=1``).
  There is no lower limit: on a game under 1080 lines the strip only gets smaller (``small_text``), which is
  said - the open record, `strip open`, the full view - and not prevented: a bigger strip would cover the game's
  own UI (the offer, the picked augments, the stage), from the player whatever the capture and, with the screen
  grab (capture.method), from the readers too.
  With follow_game off it is the rect set by hand in config.yaml (``physical_rect``), the page unscaled.
- Topmost: an inactive Chromium window ignores HWND_TOPMOST from another process (24 of 24 tries in
  one measurement after it lost the focus, hidden or shown; now and then one worked). So the strip is
  a window of this process ("the host"), created WS_EX_TOPMOST (re-asserted every few seconds, which
  always works for an own window), and Edge's window is made its child (SetParent), clipped by it.
- Edge draws its own title bar (51 physical px at 175 %) and borders inside its window. The child is
  placed so that only the page lies in the host's client area; where the page is comes from
  Chromium's own hit test (WM_NCHITTEST: HTCLIENT), measured after the restyle and checked again.
- Focus: Edge activates its new window when it is allowed to. When that took the focus from the
  window that had it just before the launch (the game), that window gets it back (SetForegroundWindow;
  no input is sent). Measured 2026-11-27 with nobody at the keyboard (14 launches): Edge took it once or
  twice at every launch, for 40-120 ms, and it was handed back each time. Whether Windows lets a background
  process hand it back while the player is using the game is not measured: the open record's ``focus`` says
  what happened (taken, returned, failed; failed > 0 = the game was left without the focus).
  After the launch: the Edge child is disabled, so mouse input goes to the host, which answers
  WM_MOUSEACTIVATE with MA_NOACTIVATE (Chromium's own window answers MA_ACTIVATE): a click never takes
  the focus from the game. The host is a tool window (no taskbar button, not in Alt+Tab) with
  WS_EX_NOACTIVATE. ``click_through`` adds WS_EX_LAYERED | WS_EX_TRANSPARENT (alpha 255: opaque) so
  clicks reach the game below instead of being swallowed.
- Clicks: the page never gets one (its window is disabled, and enabling it would let Chromium take the
  focus). The host gets the click (WM_LBUTTONDOWN) and hands its point, as fractions of the page, to the
  panel (POST /api/strip/click); the page has told the panel where it drew its controls, and the panel
  does the one under the point (cloudpeak.stripctl), through the plan like the full view's buttons. The
  strip redraws from the state stream. Nothing is sent to any window: no SendInput, no posted mouse or
  key messages, no hooks; the game gets nothing from us and a click on the strip does not reach it.
- 收起: the host's region is cut down to the control that was clicked (SetWindowRgn); outside its region
  a window is neither drawn nor hit, so the game shows and is clicked there. Edge's window keeps its
  size behind it and the page goes on drawing: 展开 is instant. A strip without controls (strip.controls off,
  or click_through) has no control to leave: its 收起 hotkey puts all of it away (an empty region) and the same
  key brings it back.
- Hotkeys (strip.hotkeys, off by default): RegisterHotKey on the host while it shows, given back when it
  hides or closes. They do what the controls do, through the panel as well.
- A fresh Edge profile signs in with the Windows account and turns sync on by itself (implicit
  sign-in); the strip's Edge runs with that feature, sync and background networking switched off.
- Temp files: Edge is started with TEMP / TMP in its own profile folder (``edge_env``: data/strip-profile/tmp,
  emptied at each start), so nothing it leaves reaches the user's temp folder. Measured 2026-11-27 with the real
  window (Edge 158, three starts, the first on a new profile): each start added one 123-byte line to cv_debug.log
  in the temp folder and no folder (headless Edge on a new profile also leaves an empty "Importer_0_4 (N)" there,
  which the UI fit check found). While it runs Edge also keeps a few "<guid>.tmp" files there (nine 5 s after the
  start, two from 60 s on, most of 0 bytes, one of 346 KB) and removes them when it ends, also when this process
  is killed (measured the same day, a 120 s session and a killed one).

The Edge process is put in a job object that ends it when this process ends, also when the console is
closed and atexit does not run. Nothing here touches the game process: the game window only tells
which monitor the strip goes on and which window had the focus.
"""

from __future__ import annotations

import atexit
import collections
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from . import winutil
from .config import DATA_DIR, DEFAULTS

STRIP_TITLE = "云巅教练 · 游戏条"  # the <title> of cloudpeak/web/strip.html: how the strip's window is told apart
STRIP_PATH = "/strip"
EDGE_CLASS = "Chrome_WidgetWin_1"
PROFILE_DIR = DATA_DIR / "strip-profile"
STATE_NAME = "strip.json"  # {pid, hwnd, host} of the open strip, in the profile folder: for `strip close`
TEMP_NAME = "tmp"  # Edge's temp folder, in the profile folder (``edge_env``)
EDGE_ARGS = (
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-sync",
    "--disable-background-networking",
    "--disable-component-update",
    "--no-pings",
    "--disable-features=msImplicitSignin",  # Edge's sign-in with the Windows account
    "--hide-crash-restore-bubble",
)
MIN_W, MIN_H = 120, 40  # logical px
DESIGN_W, DESIGN_H = 560, 250  # the strip page's design in CSS px (cloudpeak/web/strip.js DESIGN_W / DESIGN_H)
DESIGN_TEXT = 12  # its smallest text in design px (cloudpeak/web/strip.css; the UI fit check's floor)
FIT_TRIES = 8  # placements of Edge's window until the page covers the host (two when the first request is met)
FIT_SLACK = 2  # px the page may pass the host's right / bottom edge (see fit_step)
STEP_S = 0.25  # the controller thread's beat
TOPMOST_EVERY_S = 3.0  # the host is put back on top (and moved with the game's monitor) this often while open
FIND_TIMEOUT_S = 20.0  # from the launch until Edge's window is there
FOCUS_WATCH_S = 1.5  # after the window shows, how long Edge's activation is watched for (and undone)
HOST_CLASS = "cloudpeak_strip_host"
HOST_BG = 0x001C1512  # COLORREF (0x00BBGGRR) of the panel's background #12151c: no white flash before the page paints
CLOSE_WAIT_S = 3.0  # WM_CLOSE, then the job (the process tree) is ended
RETRY_S = 60.0  # after a failed launch
# The panel answers a click within this (the plan saved, the state built again), else the click is dropped. The
# controller thread waits for the answer, so the wait is kept under one beat of keeping the strip on top
# (TOPMOST_EVERY_S, 3 s); the answers measured on the real window took 31-110 ms (2026-11-27, 8 actions).
PANEL_TIMEOUT_S = 2.0
# Global hotkeys (strip.hotkeys, off by default): RegisterHotKey on our own window while the strip shows - the
# system's own hotkey table, no keyboard hook, nothing read from or sent to the game. The actions, in id order:
HOTKEY_ACTIONS = ("lock", "next", "hide")  # lock / unlock the target, the next comp, 收起 / 展开
HOTKEY_MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
HOTKEY_KEYS = {**{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)}, **{str(d): 0x30 + d for d in range(10)},
               **{f"f{n}": 0x6F + n for n in range(1, 25)}, "space": 0x20, "tab": 0x09, "insert": 0x2D, "delete": 0x2E,
               "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27}
_MOD_NOREPEAT = 0x4000  # a held key fires once
# Combinations the strip does not take, whatever config.yaml says (``parse_hotkey``): a registered hotkey is taken
# from every program while the strip shows. Win + any key is reserved for the system (RegisterHotKey's own
# documentation). Alt + F4 / Tab / Space and Ctrl + Alt + Tab / Delete manage windows and the session. Ctrl + C, V,
# X, Z, Y, A, S are the clipboard, undo / redo, select all and save of nearly every program. Shift on top changes
# none of these (Alt+Shift+Tab, Ctrl+Shift+Z).
HOTKEY_RESERVED = ({(0x1, k) for k in ("f4", "tab", "space")} | {(0x1 | 0x2, k) for k in ("tab", "delete")}
                   | {(0x2, k) for k in "cvxzyas"})

Rect = tuple[int, int, int, int]  # left, top, width, height (physical px)
NO_REGION = (0, 0, 0, 0)  # an empty window region (``_Host.set_region``): the window is neither drawn nor hit anywhere

_IS_WINDOWS = sys.platform == "win32"
WS_SYSMENU, WS_THICKFRAME, WS_CAPTION = 0x00080000, 0x00040000, 0x00C00000
WS_POPUP, WS_CHILD, WS_CLIPCHILDREN = 0x80000000, 0x40000000, 0x02000000
WS_MINIMIZEBOX, WS_MAXIMIZEBOX = 0x00020000, 0x00010000
WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = 0x00000008, 0x00000020, 0x00000080
WS_EX_APPWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x00040000, 0x00080000, 0x08000000
_GWL_STYLE, _GWL_EXSTYLE = -16, -20
_HWND_TOPMOST = -1
_SWP_NOSIZE, _SWP_NOMOVE, _SWP_NOACTIVATE, _SWP_FRAMECHANGED = 0x1, 0x2, 0x10, 0x20
_SW_HIDE, _SW_SHOWNA = 0, 8
_WM_CLOSE, _WM_NCHITTEST, _HTCLIENT, _SMTO_ABORTIFHUNG = 0x0010, 0x0084, 1, 0x0002
_WM_DESTROY, _WM_MOUSEACTIVATE, _MA_NOACTIVATE = 0x0002, 0x0021, 3
_WM_LBUTTONDOWN = 0x0201
_WM_HOTKEY, _WM_APP_KEYS = 0x0312, 0x8001  # the system's hotkey message; ours: (un)register the hotkeys (wParam 1 / 0)
_SWP_NOZORDER = 0x0004
_LWA_ALPHA = 0x2


# ------------------------------------------------------------------ pure parts


def parse_hotkey(spec: Any) -> tuple[int, int] | None:
    """"ctrl+alt+l" as (RegisterHotKey modifiers, virtual key); None when it is not a hotkey of the strip: no
    known key, two keys, a key other than F1-F24 without ctrl or alt (shift + a letter is typing, and a bare
    key would be taken from the game), or a combination that belongs to Windows or to every program
    (HOTKEY_RESERVED, and anything with win)."""
    parts = [p.strip().lower() for p in str(spec or "").split("+")]
    if not parts or any(not p for p in parts):
        return None
    mods, keys = 0, []
    for p in parts:
        if p in HOTKEY_MODS:
            mods |= HOTKEY_MODS[p]
        else:
            keys.append(p)
    if len(keys) != 1 or keys[0] not in HOTKEY_KEYS:
        return None
    vk = HOTKEY_KEYS[keys[0]]
    if not mods & (0x1 | 0x2) and not 0x70 <= vk <= 0x87:
        return None
    if mods & 0x8 or (mods & ~0x4, keys[0]) in HOTKEY_RESERVED:
        return None
    return mods, vk


def strip_settings(cfg: dict[str, Any]) -> dict[str, Any]:
    """``cfg["strip"]`` over the defaults: enabled, follow_game, controls, click_through, x, y, w, h as
    numbers (logical px; only used with follow_game off), and the hotkeys: ``hotkeys`` {action: (modifiers,
    virtual key)} - empty unless strip.hotkeys.enabled - and ``hotkeys_bad`` (actions whose key is not one)."""
    base = dict(DEFAULTS["strip"])
    base.update(cfg.get("strip") or {})
    out: dict[str, Any] = {"enabled": bool(base.get("enabled")), "follow_game": bool(base.get("follow_game")),
                           "controls": bool(base.get("controls")), "click_through": bool(base.get("click_through")),
                           "hotkeys": {}, "hotkeys_bad": []}
    keys = {**DEFAULTS["strip"]["hotkeys"], **(base.get("hotkeys") if isinstance(base.get("hotkeys"), dict) else {})}
    if keys.get("enabled"):
        for action in HOTKEY_ACTIONS:
            parsed = parse_hotkey(keys.get(action))
            if parsed is not None and parsed not in out["hotkeys"].values():
                out["hotkeys"][action] = parsed
            elif keys.get(action):  # empty = this action has no hotkey
                out["hotkeys_bad"].append(action)
    for key, low in (("x", None), ("y", None), ("w", MIN_W), ("h", MIN_H)):
        try:
            value = int(round(float(base.get(key))))
        except (TypeError, ValueError):
            value = int(DEFAULTS["strip"][key])
        out[key] = max(low, value) if low is not None else value
    return out


def strip_url(host: str | None, port: int) -> str:
    """The strip page on the panel's server (a wildcard bind host is reached on 127.0.0.1)."""
    name = (host or "").strip().strip("[]")
    if name in ("", "0.0.0.0", "::"):
        name = "127.0.0.1"
    if ":" in name:
        name = f"[{name}]"
    return f"http://{name}:{int(port)}{STRIP_PATH}"


def window_url(url: str, settings: dict[str, Any]) -> str:
    """The page as the strip window opens it (cloudpeak/web/strip.js reads the query): ``fit=1`` with
    follow_game (the page scales its 560 x 250 design to the window; a strip sized by hand shows it unscaled, as
    before); ``win=1`` always (the page gets no clicks here: it reports where its controls are, and offers 收起);
    ``rail=0`` when the controls are off or clicks go through to the game (no controls drawn)."""
    query = (["fit=1"] if settings.get("follow_game") else []) + ["win=1"]
    if not has_rail(settings):
        query.append("rail=0")
    return f"{url}?{'&'.join(query)}"


def has_rail(settings: dict[str, Any]) -> bool:
    """The strip window's page draws its controls: strip.controls on and the clicks not going through to the game."""
    return bool(settings.get("controls", True)) and not settings.get("click_through")


def panel_base(url: str) -> str:
    """The panel's own address from its strip page's (``strip_url``): "http://127.0.0.1:8770"."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def tab_px(size: tuple[int, int], tab: Any) -> tuple[int, int, int, int] | None:
    """The collapsed strip's tab in the host's client px (left, top, right, bottom): the rect of the 收起
    control, given as fractions of the page (``tab``: x0, y0, x1, y1), rounded outwards. None when it is no
    rect inside the window (the window then stays whole)."""
    try:
        x0, y0, x1, y1 = (float(v) for v in tab)
    except (TypeError, ValueError):
        return None
    w, h = size
    left, top = max(0, math.floor(x0 * w)), max(0, math.floor(y0 * h))
    right, bottom = min(w, math.ceil(x1 * w)), min(h, math.ceil(y1 * h))
    return (left, top, right, bottom) if right > left and bottom > top else None


def game_rect(client: Rect) -> Rect:
    """The strip on a game whose client area is ``client`` (physical left, top, width, height): the keep-out
    zone (``vision.STRIP_RECT``, fractions of the game's frame like every reader region) in physical px, its
    edges rounded inwards. It depends on the game window alone, not on the display scaling: 490 x 219 px on
    a 1920 x 1080 game, 653 x 292 on 2560 x 1440, 980 x 438 on 3840 x 2160, so no reader region is covered at
    any resolution or scale (the page scales its design to the window, ``window_url``)."""
    from .vision import STRIP_RECT

    left, top, w, h = client
    x0, y0 = math.ceil(STRIP_RECT[0] * w - 1e-6), math.ceil(STRIP_RECT[1] * h - 1e-6)
    x1, y1 = math.floor(STRIP_RECT[2] * w + 1e-6), math.floor(STRIP_RECT[3] * h + 1e-6)
    return (left + x0, top + y0, max(1, x1 - x0), max(1, y1 - y0))


def page_scale(rect: Rect) -> float:
    """Physical px per design px of the page in a strip window of ``rect`` that follows the game (strip.js
    stripScale: the scale at which the 560 x 250 design fits both ways)."""
    return min(rect[2] / DESIGN_W, rect[3] / DESIGN_H)


def small_text(settings: dict[str, Any], rect: Rect | None) -> float | None:
    """The physical px of the strip's smallest text (12 design px) when the page is scaled further down than on
    a game of ``vision.REF_H`` lines - 1920 x 1080: scale 0.875, 10.5 px; the frame the readers' constants are
    written for and the smallest game the strip's layout was measured on - else None. The strip keeps to the
    keep-out zone, so on a smaller game it can only shrink: 8.7 px on a 1600 x 900 game, 7.4 on 1366 x 768
    (measured in the strip window, 2026-11-27), hard to read. None too for a strip placed by hand (its page is
    not scaled)."""
    from .vision import REF_H

    if rect is None or not settings.get("follow_game"):
        return None
    scale = page_scale(rect)
    return round(DESIGN_TEXT * scale, 1) if scale < page_scale(game_rect((0, 0, REF_H * 16 // 9, REF_H))) - 1e-9 else None


def strip_rect(settings: dict[str, Any], mon: winutil.MonitorInfo, client: Rect | None = None) -> Rect:
    """Where the strip goes (physical px). follow_game: the keep-out zone of the game's client area
    (``game_rect``; without a game window, of a game filling ``mon``: `strip open` by hand, the demo).
    Otherwise the rect configured by hand (``physical_rect``)."""
    if not settings.get("follow_game"):
        return physical_rect(settings, mon, client)
    if client is None or client[2] <= 0 or client[3] <= 0:
        client = (mon.left, mon.top, mon.width, mon.height)
    return game_rect(client)


def physical_rect(settings: dict[str, Any], mon: winutil.MonitorInfo, client: Rect | None = None) -> Rect:
    """The rect configured by hand (strip.follow_game off): the logical x, y, w, h on ``mon`` in physical px
    (times the monitor's scale).

    With the game's ``client`` area (physical left, top, width, height) the strip starts no further left
    or up than the top-left corner of the keep-out zone on it (``vision.STRIP_RECT``: right of the emote
    button): the logical x of 64 is that corner only at 175 %; at 150 % it was 96 physical px, 16 px over
    the emote button's frame and left of the zone (games of 2026-11-26)."""
    from .vision import STRIP_RECT

    s = mon.scale
    left, top = mon.left + round(settings["x"] * s), mon.top + round(settings["y"] * s)
    if client is not None and client[2] > 0 and client[3] > 0:
        left = max(left, client[0] + math.ceil(STRIP_RECT[0] * client[2] - 1e-6))
        top = max(top, client[1] + math.ceil(STRIP_RECT[1] * client[3] - 1e-6))
    return (left, top, round(settings["w"] * s), round(settings["h"] * s))


def child_rect(window: Rect, page: Rect, size: tuple[int, int]) -> Rect:
    """Where Edge's window goes inside the host's client area (host client coordinates) so that the
    page, which now sits at ``page`` inside ``window`` (screen coordinates), fills the host exactly
    (``size``): Edge's title bar and borders end up outside the host and are clipped away."""
    left, top = page[0] - window[0], page[1] - window[1]
    right = window[0] + window[2] - (page[0] + page[2])
    bottom = window[1] + window[3] - (page[1] + page[3])
    return (-left, -top, size[0] + left + right, size[1] + top + bottom)


def fit_step(offset: tuple[int, int], page: tuple[int, int], size: tuple[int, int], grow: tuple[int, int]) -> tuple[int, int] | None:
    """One look at the page while fitting it into the host: None when it fits - it covers the host's
    ``size`` from the host's corner (``offset``: the page's corner in host client px) and passes each edge by
    FIT_SLACK px at most (clipped by the host) - else the px to ask for beyond ``size`` on the next placement.
    Chromium sizes its window in DIP, so not every size can be had: at 150 % a page asked to be 490 px wide
    came out 489 (measured, Edge, 2026-11-27) and one asked to be 491 covers the host; a page a pixel short
    would leave a line of the host's background showing."""
    over = (offset[0] + page[0] - size[0], offset[1] + page[1] - size[1])  # past the right / bottom edge
    if any(not -FIT_SLACK <= o <= 0 for o in offset):  # not in place (the first look): the same request from where it is now
        return grow
    if all(0 <= o <= FIT_SLACK for o in over):
        return None
    return (grow[0] + (over[0] < 0) - (over[0] > FIT_SLACK), grow[1] + (over[1] < 0) - (over[1] > FIT_SLACK))


def host_styles(click_through: bool) -> tuple[int, int]:
    """The host window: a topmost tool popup that the system does not activate; click_through adds
    WS_EX_LAYERED | WS_EX_TRANSPARENT (clicks reach the window below)."""
    ex = WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    if click_through:
        ex |= WS_EX_LAYERED | WS_EX_TRANSPARENT
    return WS_POPUP | WS_CLIPCHILDREN, ex


def child_style(style: int) -> int:
    """Edge's top-level app window as a plain child: no caption, frame or popup bit."""
    style &= ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)
    return (style | WS_CHILD) & 0xFFFFFFFF


def edge_command(edge: str, url: str, profile: Path, settings: dict[str, Any]) -> list[str]:
    """msedge.exe in app mode on ``url`` with its own profile; the initial size and position (logical
    px on the primary monitor) are only a first guess, the window is placed after it shows."""
    return [edge, f"--app={url}", f"--user-data-dir={profile}", *EDGE_ARGS,
            f"--window-size={settings['w']},{settings['h']}", f"--window-position={settings['x']},{settings['y']}"]


def edge_env(profile: Path) -> dict[str, str]:
    """The environment Edge is started in: this process's, with TEMP / TMP pointing at a folder inside the profile
    folder that is emptied first (only one Edge runs on a profile, ``open_strip``): what a start leaves there
    is gone at the next one, and none of it is in the user's own temp folder."""
    tmp = Path(profile) / TEMP_NAME
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    return dict(os.environ, TEMP=str(tmp), TMP=str(tmp))


def find_edge() -> str | None:
    """msedge.exe: the App Paths registry entry, else the usual install folders."""
    if not _IS_WINDOWS:
        return None
    import winreg

    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as key:
                path = winreg.QueryValue(key, None)
        except OSError:
            continue
        if path and Path(path.strip('"')).is_file():
            return path.strip('"')
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base and (Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe").is_file():
            return str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
    return None


# ------------------------------------------------------------------ Win32

if _IS_WINDOWS:
    _u = ctypes.WinDLL("user32", use_last_error=True)
    _k = ctypes.WinDLL("kernel32", use_last_error=True)
    _g = ctypes.WinDLL("gdi32")
    _EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    _u.EnumWindows.argtypes = [_EnumProc, wt.LPARAM]
    _u.EnumChildWindows.argtypes = [wt.HWND, _EnumProc, wt.LPARAM]
    for _name in ("IsWindow", "IsWindowVisible"):
        getattr(_u, _name).argtypes = [wt.HWND]
    _u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _u.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _u.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
    _u.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _u.GetWindowTextLengthW.argtypes = [wt.HWND]
    _u.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    _u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _u.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    _u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    _u.SetParent.argtypes = [wt.HWND, wt.HWND]
    _u.SetParent.restype = wt.HWND
    _u.GetParent.argtypes = [wt.HWND]
    _u.GetParent.restype = wt.HWND
    _u.EnableWindow.argtypes = [wt.HWND, wt.BOOL]
    _u.DefWindowProcW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]
    _u.DefWindowProcW.restype = ctypes.c_ssize_t
    _u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    _u.CreateWindowExW.restype = wt.HWND
    _u.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, ctypes.c_uint, ctypes.c_uint]
    _u.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    _u.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    _u.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, ctypes.c_ubyte, wt.DWORD]
    _u.PostMessageW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]
    _u.SendMessageTimeoutW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM, ctypes.c_uint, ctypes.c_uint,
                                       ctypes.POINTER(ctypes.c_size_t)]
    _u.GetForegroundWindow.restype = wt.HWND
    _u.SetForegroundWindow.argtypes = [wt.HWND]
    _g.CreateSolidBrush.argtypes = [wt.COLORREF]
    _g.CreateSolidBrush.restype = wt.HBRUSH
    _g.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    _g.CreateRectRgn.restype = wt.HRGN
    _g.DeleteObject.argtypes = [wt.HGDIOBJ]
    _u.SetWindowRgn.argtypes = [wt.HWND, wt.HRGN, wt.BOOL]
    _u.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    _u.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
    _k.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    _k.GetModuleHandleW.restype = wt.HMODULE
    _k.CreateJobObjectW.restype = wt.HANDLE
    _k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    _k.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    _k.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    _k.TerminateJobObject.argtypes = [wt.HANDLE, ctypes.c_uint]
    _k.OpenProcess.restype = wt.HANDLE
    _k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _k.CloseHandle.argtypes = [wt.HANDLE]
    _k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    _k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    _k.CreateToolhelp32Snapshot.restype = wt.HANDLE
    _k.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


if _IS_WINDOWS:
    _k.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4


class _BASIC_LIMIT(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wt.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wt.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD),
                ("SchedulingClass", wt.DWORD)]


class _EXTENDED_LIMIT(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BASIC_LIMIT), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _text(hwnd: int) -> str:
    n = _u.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    _u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _u.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid_of(hwnd: int) -> int:
    pid = wt.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def window_rect(hwnd: int) -> Rect | None:
    r = wt.RECT()
    if not _u.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return (int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top))


def window_styles(hwnd: int) -> tuple[int, int]:
    return (_u.GetWindowLongPtrW(hwnd, _GWL_STYLE) & 0xFFFFFFFF, _u.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE) & 0xFFFFFFFF)


def client_origin(hwnd: int) -> tuple[int, int]:
    o = wt.POINT(0, 0)
    _u.ClientToScreen(hwnd, ctypes.byref(o))
    return int(o.x), int(o.y)


def hit_page(hwnd: int) -> Rect | None:
    """Where the web page sits, by Chromium's own hit test (WM_NCHITTEST works on a hidden window too):
    the HTCLIENT area through the window's middle, scanned in from each edge. Measured exact to the
    pixel; Chromium's page child window (Chrome_RenderWidgetHostHWND, created only now and then) is
    1 px off at the top, so it is not used."""
    w = window_rect(hwnd)
    if not w or w[2] <= 2 or w[3] <= 2:
        return None
    mx, my = w[0] + w[2] // 2, w[1] + w[3] // 2

    def client(x: int, y: int) -> bool:
        res = ctypes.c_size_t(0)
        ok = _u.SendMessageTimeoutW(hwnd, _WM_NCHITTEST, 0, ((y & 0xFFFF) << 16) | (x & 0xFFFF), _SMTO_ABORTIFHUNG, 200,
                                    ctypes.byref(res))
        return bool(ok) and res.value == _HTCLIENT

    top = next((y for y in range(w[1], my) if client(mx, y)), None)
    bottom = next((y for y in range(w[1] + w[3] - 1, my, -1) if client(mx, y)), None)
    left = next((x for x in range(w[0], mx) if client(x, my)), None)
    right = next((x for x in range(w[0] + w[2] - 1, mx, -1) if client(x, my)), None)
    if top is None or bottom is None or left is None or right is None:
        return None
    return (left, top, right - left + 1, bottom - top + 1)


def _created(pid: int) -> int | None:
    """When the process ``pid`` was started (FILETIME, 100 ns ticks), None when it cannot be opened (gone, or not ours
    to query)."""
    h = _k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        times = [ctypes.c_ulonglong() for _ in range(4)]  # creation, exit, kernel, user
        return int(times[0].value) if _k.GetProcessTimes(h, *(ctypes.byref(t) for t in times)) else None
    finally:
        _k.CloseHandle(h)


def descendants(root: int, parents: dict[int, int], created: Callable[[int], int | None]) -> set[int]:
    """``root`` and every process descended from it, from a table pid -> parent pid. The parent pid a process keeps is
    the id its parent had when it was started; Windows gives a freed id to the next process that starts, so a process
    whose parent ended long ago names as its parent whatever process has that id now - an Edge of ours, say. A process
    is counted a child of a process of the tree only when it started after it (``created``: the start time, None when
    it is not known: not counted), as a process cannot start before its parent: a window of the player's own (his
    browser, an Electron app, whose top-level windows have Edge's window class too) is never taken for ours."""
    born: dict[int, int | None] = {}

    def start(pid: int) -> int | None:
        if pid not in born:
            born[pid] = created(pid)
        return born[pid]

    tree = {root}
    grew = True
    while grew:
        grew = False
        for pid, parent in parents.items():
            if parent in tree and pid not in tree and pid != parent:
                mine, theirs = start(pid), start(parent)
                if mine is not None and theirs is not None and mine >= theirs:
                    tree.add(pid)
                    grew = True
    return tree


def process_tree(root: int) -> set[int]:
    """``root`` and every process descended from it (Toolhelp snapshot; ``descendants``: by start time too, not by the
    parent pid alone)."""
    snap = _k.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wt.HANDLE(-1).value:
        return {root}
    parents: dict[int, int] = {}
    try:
        e = _PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = _k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            parents[int(e.th32ProcessID)] = int(e.th32ParentProcessID)
            ok = _k.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k.CloseHandle(snap)
    return descendants(root, parents, _created)


def find_strip_window(pids: set[int]) -> int | None:
    """The strip's top-level window among ``pids``' visible Edge windows: the one titled STRIP_TITLE
    (Edge may append to the title), else (page still loading) the largest one with a caption."""
    titled: list[int] = []
    framed: list[tuple[int, int]] = []

    def cb(hwnd, _l):
        if _u.IsWindowVisible(hwnd) and _class(hwnd) == EDGE_CLASS and _pid_of(hwnd) in pids:
            if _text(hwnd).startswith(STRIP_TITLE):
                titled.append(int(hwnd))
            elif window_styles(hwnd)[0] & WS_CAPTION == WS_CAPTION:
                r = window_rect(hwnd)
                framed.append(((r[2] * r[3]) if r else 0, int(hwnd)))
        return True

    _u.EnumWindows(_EnumProc(cb), 0)
    if titled:
        return titled[0]
    return max(framed)[1] if framed else None


def _image_name(pid: int) -> str:
    h = _k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        return buf.value if _k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        _k.CloseHandle(h)


def _wait_pid(pid: int, timeout_s: float) -> bool:
    """True when the process is gone (or never was) within ``timeout_s``."""
    h = _k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not h:
        return True
    try:
        return _k.WaitForSingleObject(h, int(timeout_s * 1000)) == 0
    finally:
        _k.CloseHandle(h)


def _kill_tree(pid: int) -> None:
    """taskkill /T /F: the process and its children (Windows' own tool; its output is not read)."""
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)


class _Job:
    """A job object whose processes end when it is closed or terminated, or when this process ends."""

    def __init__(self) -> None:
        self.handle = _k.CreateJobObjectW(None, None)
        if self.handle:
            info = _EXTENDED_LIMIT()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            _k.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info))  # extended limits

    def assign(self, pid: int) -> bool:
        if not self.handle:
            return False
        h = _k.OpenProcess(0x0100 | 0x0001, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if not h:
            return False
        try:
            return bool(_k.AssignProcessToJobObject(self.handle, h))
        finally:
            _k.CloseHandle(h)

    def close(self, terminate: bool) -> None:
        if self.handle:
            if terminate:
                _k.TerminateJobObject(self.handle, 1)
            _k.CloseHandle(self.handle)
            self.handle = None


# ------------------------------------------------------------------ the host window (ours) and one Edge window in it


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]


if _IS_WINDOWS:
    _WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM)

    def _host_proc(hwnd, msg, wparam, lparam):
        if msg == _WM_MOUSEACTIVATE:  # a click on the strip never activates it
            return _MA_NOACTIVATE
        if msg == _WM_LBUTTONDOWN:  # the click itself (Edge's window is disabled: its clicks come here): where it was
            host = _hosts.get(int(hwnd or 0))
            if host is not None and host.on_click is not None:
                try:
                    host.on_click(*click_point(lparam))
                except Exception:  # never out of a window procedure
                    pass
            return 0
        if msg in (_WM_HOTKEY, _WM_APP_KEYS):  # one of our hotkeys was pressed; or: register / unregister them (on this thread)
            host = _hosts.get(int(hwnd or 0))
            if host is not None:
                try:
                    host.pressed(int(wparam)) if msg == _WM_HOTKEY else host.register_keys(bool(wparam))
                except Exception:
                    pass
            return 0
        if msg == _WM_DESTROY:
            host = _hosts.pop(int(hwnd or 0), None)
            if host is not None:
                host.register_keys(False)
            _u.PostQuitMessage(0)
            return 0
        return _u.DefWindowProcW(hwnd, msg, wparam, lparam)

    _HOST_PROC = _WNDPROC(_host_proc)  # kept alive for the process
    _host_class_lock = threading.Lock()
    _host_class_done = False

_hosts: dict[int, "_Host"] = {}  # host window -> its object, for the window procedure


def click_point(lparam: int) -> tuple[int, int]:
    """The client x, y of a mouse message's lParam (two signed 16-bit words)."""
    return ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value


class _Host:
    """The strip's own window: a topmost tool popup on its own thread (which pumps its messages; the
    Edge child's input queue is attached to it). ``on_click(x, y)`` hears a left click on it (client px), on
    that thread: it must return at once. ``hotkeys`` {action: (modifiers, virtual key)} are registered for the
    window while it shows (RegisterHotKey belongs to the window's thread); ``on_hotkey(action)`` hears one,
    on that thread too. ``keys_failed``: the actions whose key the system refused (another program has it)."""

    def __init__(self, rect: Rect, click_through: bool, on_click: Callable[[int, int], Any] | None = None,
                 hotkeys: dict[str, tuple[int, int]] | None = None, on_hotkey: Callable[[str], Any] | None = None) -> None:
        self.rect = rect
        self.click_through = click_through
        self.on_click = on_click
        self.hotkeys = dict(hotkeys or {})
        self.on_hotkey = on_hotkey
        self.keys_on: set[str] = set()
        self.keys_failed: list[str] = []
        self.hwnd: int | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="cloudpeak-strip-host", daemon=True)
        self._thread.start()
        self._ready.wait(5.0)
        if not self.hwnd:
            raise OSError("游戏条宿主窗口建不起来")

    def _run(self) -> None:
        global _host_class_done
        hinst = _k.GetModuleHandleW(None)
        with _host_class_lock:
            if not _host_class_done:
                wc = _WNDCLASSW(lpfnWndProc=ctypes.cast(_HOST_PROC, ctypes.c_void_p).value, hInstance=hinst,
                                hbrBackground=_g.CreateSolidBrush(HOST_BG), lpszClassName=HOST_CLASS)
                _host_class_done = bool(_u.RegisterClassW(ctypes.byref(wc))) or ctypes.get_last_error() == 1410  # already exists
        style, ex = host_styles(self.click_through)
        hwnd = _u.CreateWindowExW(ex, HOST_CLASS, STRIP_TITLE, style, *self.rect, None, None, hinst, None)
        if hwnd and self.click_through:
            _u.SetLayeredWindowAttributes(hwnd, 0, 255, _LWA_ALPHA)  # opaque: layered only for the click-through
        self.hwnd = int(hwnd) if hwnd else None
        if self.hwnd:
            _hosts[self.hwnd] = self
            self.register_keys(True)
        self._ready.set()
        if not hwnd:
            return
        msg = wt.MSG()
        while _u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _u.TranslateMessage(ctypes.byref(msg))
            _u.DispatchMessageW(ctypes.byref(msg))

    def register_keys(self, on: bool) -> None:
        """The window's own thread: register the hotkeys (a key another program holds is left out and named
        in ``keys_failed``) or give them all back."""
        for n, (action, (mods, vk)) in enumerate(self.hotkeys.items(), start=1):
            if on and action not in self.keys_on:
                if _u.RegisterHotKey(self.hwnd, n, mods | _MOD_NOREPEAT, vk):
                    self.keys_on.add(action)
                    if action in self.keys_failed:
                        self.keys_failed.remove(action)
                elif action not in self.keys_failed:
                    self.keys_failed.append(action)
            elif not on and action in self.keys_on:
                _u.UnregisterHotKey(self.hwnd, n)
                self.keys_on.discard(action)

    def pressed(self, n: int) -> None:
        """WM_HOTKEY with id ``n`` (the action's place in ``hotkeys``, from 1)."""
        actions = list(self.hotkeys)
        if self.on_hotkey is not None and 1 <= n <= len(actions):
            self.on_hotkey(actions[n - 1])

    def show(self) -> None:
        _u.ShowWindow(self.hwnd, _SW_SHOWNA)
        if self.hotkeys:
            _u.PostMessageW(self.hwnd, _WM_APP_KEYS, 1, 0)

    def hide(self) -> None:
        _u.ShowWindow(self.hwnd, _SW_HIDE)  # Edge (its child) stays: showing it again is instant
        if self.hotkeys:  # the game cannot be seen: its keys belong to whatever is in front
            _u.PostMessageW(self.hwnd, _WM_APP_KEYS, 0, 0)

    def place(self, rect: Rect) -> None:
        self.rect = rect
        _u.SetWindowPos(self.hwnd, wt.HWND(_HWND_TOPMOST), *rect, _SWP_NOACTIVATE)

    def raise_(self) -> None:
        """Back to the top of the topmost band (another topmost window may have come above)."""
        _u.SetWindowPos(self.hwnd, wt.HWND(_HWND_TOPMOST), 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)

    def set_region(self, box: tuple[int, int, int, int] | None) -> None:
        """Cut the window down to ``box`` (client px: left, top, right, bottom; NO_REGION = to nothing) or make
        it whole again (None).
        Outside its region a window is neither drawn nor hit: the game shows and gets the clicks there. Edge's
        window inside is clipped with it and keeps its size, so the page is not laid out again."""
        rgn = _g.CreateRectRgn(*box) if box is not None else None
        if not _u.SetWindowRgn(self.hwnd, rgn, True) and rgn:
            _g.DeleteObject(rgn)  # not taken over by the system

    def alive(self) -> bool:
        return bool(self.hwnd and _u.IsWindow(self.hwnd))

    def close(self) -> None:
        if self.hwnd and _u.IsWindow(self.hwnd):
            _u.PostMessageW(self.hwnd, _WM_CLOSE, 0, 0)  # DefWindowProc destroys it; WM_DESTROY ends the pump
        self._thread.join(2.0)


class StripWindow:
    """One launched Edge app window on the strip page, held by our host window."""

    def __init__(self, url: str, settings: dict[str, Any], edge: str, profile: Path) -> None:
        self.url, self.settings, self.edge, self.profile = url, settings, edge, Path(profile)
        self.proc: subprocess.Popen | None = None
        self.job: _Job | None = None
        self.hwnd: int | None = None  # Edge's window (a child of the host once adopted)
        self.host: _Host | None = None
        self.target: Rect | None = None
        self.before: int | None = None  # the foreground window just before the launch (the game)
        self.game: int | None = None  # the game window the strip is shown for
        # What happened to the focus (the timeline's strip open / focus events): which window had it before the
        # launch and after the open ("game" / "other" / "none"; "strip" = one of ours), how often the strip was
        # found holding it, how often it was handed back, and how often handing it back failed (the game is
        # then without the focus: a real problem while playing).
        self.focus: dict[str, Any] = {"before": None, "taken": 0, "returned": 0, "failed": 0, "after": None}
        self._focus_seen: tuple[int, int, int] = (0, 0, 0)
        self._holding = False  # the last look found the strip holding the focus
        self._kept = False  # ... and handing it back failed in this stretch
        self.fitted = False  # the page fills the host exactly (checked after placing)
        self.shown = True  # False while the game is minimized or covered (the host hidden, Edge kept)
        # A left click on the strip, as fractions of the page (x, y in 0..1); called on the host's thread, must
        # return at once (the controller queues it). The click goes nowhere else: not to Edge, not to the game.
        self.on_click: Callable[[float, float], Any] | None = None
        self.on_key: Callable[[str], Any] | None = None  # one of settings["hotkeys"] was pressed: its action (same rules)
        self.tab: tuple[float, ...] | None = None  # collapsed to this rect of the page (fractions): the 收起 control
        self.away = False  # put away whole (``put_away``): nothing of the strip is drawn or hit

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc is not None else None

    @property
    def focus_returned(self) -> bool:
        return self.focus["returned"] > 0

    def _focus_kind(self, hwnd: Any) -> str:
        hwnd = int(hwnd or 0)
        if not hwnd:
            return "none"
        if hwnd in {self.hwnd, self.host.hwnd if self.host else None} - {None}:
            return "strip"
        return "game" if self.game and hwnd == int(self.game) else "other"

    def open(self, target: Rect, stop: threading.Event, game: int | None = None) -> str | None:
        """Launch, find Edge's window, hand the focus back if Edge took it, adopt it into the host.
        None when the strip is up, else why not. ``game``: the game window (to tell it in ``focus``)."""
        if open_strip(self.profile) is not None:
            return "另一个进程的游戏条开着（同一个 Edge 配置目录只能开一个）"
        self.game = game
        self.before = int(_u.GetForegroundWindow() or 0) or None
        self.focus["before"] = self._focus_kind(self.before)
        self.profile.mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen(edge_command(self.edge, self.url, self.profile, self.settings), env=edge_env(self.profile),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.job = _Job()
        self.job.assign(self.proc.pid)
        t0 = time.monotonic()
        while self.hwnd is None:
            if stop.is_set():
                return "stopped"
            if self.proc.poll() is not None:
                return f"Edge 退出了（{self.proc.returncode}）"
            if time.monotonic() - t0 > FIND_TIMEOUT_S:
                return f"{FIND_TIMEOUT_S:.0f} 秒内没等到 Edge 的窗口"
            self.hwnd = find_strip_window(process_tree(self.proc.pid))
            if self.hwnd is None:
                stop.wait(0.05)
        t1 = time.monotonic()
        while time.monotonic() - t1 < FOCUS_WATCH_S and not stop.is_set():
            self.return_focus()
            stop.wait(0.05)
        if stop.is_set():
            return "stopped"
        self.host = _Host(target, self.settings["click_through"], self._clicked, self.settings.get("hotkeys"),
                          lambda action: self.on_key(action) if self.on_key is not None else None)
        self.target = target
        self._adopt()
        self.host.show()
        self.return_focus()
        self.focus["after"] = self._focus_kind(_u.GetForegroundWindow())
        self._focus_seen = (self.focus["taken"], self.focus["returned"], self.focus["failed"])
        winutil.add_overlay(self.host.hwnd)
        self._save_state()
        return None

    def return_focus(self) -> None:
        """The strip has the focus (Edge activated its window, maybe late): give it back to the window
        that had it before the launch (the game). The strip itself never takes it. Counted in ``focus``
        (a stretch of holding it counts once as taken)."""
        before = self.before
        fg = int(_u.GetForegroundWindow() or 0)
        ours = {self.hwnd, self.host.hwnd if self.host else None} - {None}
        if fg not in ours:
            self._holding = False
            return
        if not self._holding:
            self.focus["taken"] += 1
            self._holding, self._kept = True, False
        if before and before not in ours and _u.IsWindow(before) and _u.SetForegroundWindow(before):
            self.focus["returned"] += 1
            self._holding = False
        elif not self._kept:  # once per stretch: the strip keeps the focus
            self.focus["failed"] += 1
            self._kept = True

    def focus_news(self) -> dict[str, Any] | None:
        """``focus`` when its counts changed since the open or the last call (the strip took the focus later)."""
        seen = (self.focus["taken"], self.focus["returned"], self.focus["failed"])
        if seen == self._focus_seen:
            return None
        self._focus_seen = seen
        return dict(self.focus, now=self._focus_kind(_u.GetForegroundWindow()))

    def _adopt(self) -> None:
        """Edge's window into the host as a disabled child, placed so the page fills the host."""
        hwnd, host = self.hwnd, self.host.hwnd
        _u.ShowWindow(hwnd, _SW_HIDE)
        style, ex = window_styles(hwnd)
        _u.SetWindowLongPtrW(hwnd, _GWL_STYLE, ctypes.c_int32(child_style(style)).value)
        _u.SetWindowLongPtrW(hwnd, _GWL_EXSTYLE, ctypes.c_int32(ex & ~WS_EX_APPWINDOW).value)
        if _u.GetParent(hwnd) != host:
            _u.SetParent(hwnd, host)
        _u.EnableWindow(hwnd, False)  # mouse input goes to the host: no activation; the page itself gets no input
        self._fit()
        _u.ShowWindow(hwnd, _SW_SHOWNA)

    def _fit(self) -> None:
        """Place the child so the page covers the host's client area; measure again after each move
        (Chromium rounds its size and insets in DIP: ``fit_step``)."""
        hwnd, (w, h) = self.hwnd, self.target[2:]
        _u.SetWindowPos(hwnd, None, 0, 0, w + 64, h + 128, _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_FRAMECHANGED)
        self.fitted = False
        grow = (0, 0)
        for _ in range(FIT_TRIES):
            win = window_rect(hwnd)
            page = hit_page(hwnd)
            if not win or not page:
                return
            ox, oy = client_origin(self.host.hwnd)
            step = fit_step((page[0] - ox, page[1] - oy), page[2:], (w, h), grow)
            if step is None:
                self.fitted = True
                return
            grow = step
            _u.SetWindowPos(hwnd, None, *child_rect(win, page, (w + grow[0], h + grow[1])), _SWP_NOZORDER | _SWP_NOACTIVATE)

    def _clicked(self, x: int, y: int) -> None:
        """A left click on the host at client px ``x``, ``y`` (the host's thread): handed on as fractions of the page."""
        w, h = (self.target or (0, 0, 0, 0))[2:]
        if self.on_click is not None and w > 0 and h > 0:
            self.on_click(min(1.0, max(0.0, (x + 0.5) / w)), min(1.0, max(0.0, (y + 0.5) / h)))

    def set_collapsed(self, tab: Any) -> bool:
        """Collapse the strip to ``tab`` (the 收起 control's rect, fractions of the page) or make it whole
        again (None): the host's region is cut to it, nothing is moved or resized. False when ``tab`` is no
        rect inside the window (the strip stays whole)."""
        box = tab_px(self.target[2:], tab) if tab is not None and self.target else None
        self.tab = tuple(float(v) for v in tab) if box else None
        self.away = False
        if self.host is not None:
            self.host.set_region(box)
        return box is not None or tab is None

    def put_away(self) -> None:
        """Collapse the strip to nothing: a strip without controls has no tab to leave (its 收起 hotkey). The
        host's region is empty - nothing of it is drawn or hit - while the window stays shown, so its hotkeys
        stay registered and the same key brings it back (``set_collapsed(None)``)."""
        self.tab, self.away = None, True
        if self.host is not None:
            self.host.set_region(NO_REGION)

    @property
    def collapsed(self) -> bool:
        """Not whole: cut down to its tab, or put away."""
        return self.tab is not None or self.away

    @property
    def covered(self) -> Rect | None:
        """The physical screen rect the strip covers: its tab's while collapsed, else the whole strip's; None
        while it is put away (or not placed yet)."""
        if self.target is None or self.away:
            return None
        box = tab_px(self.target[2:], self.tab) if self.tab else None
        if box is None:
            return self.target
        return (self.target[0] + box[0], self.target[1] + box[1], box[2] - box[0], box[3] - box[1])

    def alive(self) -> bool:
        return bool(self.proc is not None and self.proc.poll() is None and self.hwnd and _u.IsWindow(self.hwnd)
                    and self.host is not None and self.host.alive())

    @property
    def hotkeys_state(self) -> dict[str, list[str]] | None:
        """With hotkeys configured: {"on": the actions whose key is registered, "failed": those whose key
        another program holds or that is no key}; None without."""
        if not (self.settings.get("hotkeys") or self.settings.get("hotkeys_bad")):
            return None
        host = self.host
        return {"on": sorted(host.keys_on) if host else [], "failed": list(self.settings.get("hotkeys_bad") or []) + (list(host.keys_failed) if host else [])}

    def set_shown(self, on: bool) -> None:
        """Hide the host (and Edge in it) while the game cannot be seen; show it again, on top."""
        if self.host is None:
            return
        if on:
            self.host.show()
            self.host.raise_()
        else:
            self.host.hide()
        self.shown = on

    def keep(self, target: Rect) -> None:
        """Re-assert: the host back on top of the topmost band; moved and the page refitted when the
        target changed (the game moved to another monitor); Edge's window adopted again if it left; the
        focus handed back if the strip has it."""
        if target != self.target:
            self.target = target
            self.host.place(target)
            self._fit()
            if self.tab:  # still collapsed: the same control of the page, at the new size
                self.host.set_region(tab_px(target[2:], self.tab))
        else:
            self.host.raise_()
        if _u.GetParent(self.hwnd) != self.host.hwnd:
            self._adopt()
        self.return_focus()

    def close(self) -> None:
        """WM_CLOSE to Edge, then the job (Edge and its child processes) is ended, then the host."""
        if self.host is not None and self.host.hwnd:
            winutil.remove_overlay(self.host.hwnd)
        if self.hwnd and _u.IsWindow(self.hwnd):
            _u.PostMessageW(self.hwnd, _WM_CLOSE, 0, 0)
        if self.proc is not None:
            try:
                self.proc.wait(CLOSE_WAIT_S)
            except subprocess.TimeoutExpired:
                pass
        if self.job is not None:
            self.job.close(terminate=True)
        if self.proc is not None and self.proc.poll() is None:
            _kill_tree(self.proc.pid)  # not in the job (the assignment failed)
            try:
                self.proc.wait(CLOSE_WAIT_S)
            except subprocess.TimeoutExpired:
                pass
        if self.host is not None:
            self.host.close()
        self._clear_state()

    def _save_state(self) -> None:
        try:
            state = {"pid": self.pid, "hwnd": self.hwnd, "host": self.host.hwnd if self.host else None}
            (self.profile / STATE_NAME).write_text(json.dumps(state), encoding="utf-8")
        except OSError:
            pass

    def _clear_state(self) -> None:
        try:
            path = self.profile / STATE_NAME
            if path.is_file() and json.loads(path.read_text(encoding="utf-8")).get("pid") == self.pid:
                path.unlink()
        except (OSError, ValueError):
            pass


# ------------------------------------------------------------------ the controller the live loop drives


class StripController:
    """At most one strip window, managed by a daemon thread (Edge's launch takes a second or two and
    must not hold up the capture loop). ``show`` / ``hide`` only say what is wanted; while shown, the
    host is put back on top every TOPMOST_EVERY_S. A window closed from outside stays closed until
    ``new_game``; a failed launch is retried after RETRY_S. ``on_event(kind, **fields)`` hears
    open / close / gone / failed / error / click / hotkey / unanswered.

    A left click on the strip is handed to the panel as a point (``panel("click", {x, y})``: POST
    /api/strip/click on the panel that serves ``url``, cloudpeak.stripctl), which does the control the page
    drew there; 收起 / 展开 come back as an order for this window (``StripWindow.set_collapsed``). A hotkey
    (strip.hotkeys) asks the panel for its action by name (``panel("act", {action})``). No input is sent
    anywhere, and none of this takes the focus from the game (only Edge's launch can, for a moment: the open
    record's ``focus``). ``panel`` can be given instead (tests)."""

    def __init__(self, url: str, settings: dict[str, Any], *, edge: str | None = None, profile: Path = PROFILE_DIR,
                 on_event: Callable[..., Any] | None = None, panel: Callable[[str, dict[str, Any]], Any] | None = None) -> None:
        self.url = url
        self.settings = settings
        self.edge = edge if edge is not None else find_edge()
        self.profile = Path(profile)
        self.on_event = on_event
        self.panel = panel if panel is not None else self._post
        self._clicks: collections.deque[tuple[Any, Any, Any]] = collections.deque()  # (window, x, y) or (window, hotkey action, None)
        self._lock = threading.Lock()
        self._want = False
        self._visible = True  # False: the game is minimized or covered, the open strip is hidden (not closed)
        self._game: int | None = None
        self._latched = False
        self._win: StripWindow | None = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._retry_at = 0.0
        self.last_error: str | None = None
        atexit.register(self.shutdown)

    # -- what the caller wants

    def show(self, game_hwnd: int | None = None, visible: bool = True) -> None:
        """A game is on (on ``game_hwnd``'s monitor); ``visible`` False while the game is minimized or
        covered: the strip is hidden then, not closed (no new Edge launch when the game is back)."""
        with self._lock:
            changed = not self._want or game_hwnd != self._game or visible != self._visible
            self._want, self._game, self._visible = True, game_hwnd, visible
            if self._thread is None and not self._stop.is_set():
                self._thread = threading.Thread(target=self._run, name="cloudpeak-strip", daemon=True)
                self._thread.start()
        if changed:
            self._wake.set()

    def hide(self) -> None:
        with self._lock:
            changed = self._want
            self._want = False
        if changed:
            self._wake.set()

    def new_game(self) -> None:
        """A new game: a strip closed from outside during the last one may open again."""
        with self._lock:
            self._latched = False
            self._retry_at = 0.0

    @property
    def window(self) -> StripWindow | None:
        return self._win

    def covering(self) -> Rect | None:
        """The physical screen rect the strip covers now (its tab's while collapsed): None when no strip is
        up, it is hidden with the game, or it was put away by its hotkey."""
        win = self._win
        if win is None or not getattr(win, "shown", True) or getattr(win, "away", False):
            return None
        return getattr(win, "covered", None) or getattr(win, "target", None)

    def small_text(self) -> float | None:
        """The open strip's smallest text in physical px when the game window is under 1080 lines (``small_text``:
        the strip is then hard to read), else None."""
        win = self._win
        return small_text(self.settings, getattr(win, "target", None)) if win is not None else None

    def shutdown(self, timeout: float | None = None) -> None:
        """Close the window and stop the thread (also at exit)."""
        self._stop.set()
        self._wake.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
        win, self._win = self._win, None
        if win is not None:
            win.close()
            self._event("close", reason="exit")
        # A mode change can retire many strips in one process. Their event handlers
        # retain the old monitor, including the OCR models and the last game.
        atexit.unregister(self.shutdown)

    # -- the thread

    def _event(self, kind: str, **fields: Any) -> None:
        if kind in ("failed", "error"):
            self.last_error = str(fields.get("error") or fields.get("reason") or kind)
        if self.on_event is not None:
            try:
                self.on_event(kind, **fields)
            except Exception:
                pass

    def _target(self, game: int | None) -> Rect | None:
        mon = winutil.monitor_info(game)
        return strip_rect(self.settings, mon, winutil.client_rect(game)) if mon is not None else None

    # -- clicks: the host window hands a point over, the panel does the control under it

    def _post(self, what: str, body: dict[str, Any]) -> Any:
        """POST /api/strip/<what> on the panel that serves the strip page (loopback, never through a proxy);
        its JSON answer, None when it did not answer in PANEL_TIMEOUT_S."""
        try:
            req = urllib.request.Request(f"{panel_base(self.url)}/api/strip/{what}", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=PANEL_TIMEOUT_S) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (OSError, ValueError):
            return None

    def _quietly(self, what: str, body: dict[str, Any]) -> None:
        try:
            self.panel(what, body)
        except Exception:
            pass

    def _clicked(self, win: Any, x: float, y: float) -> None:
        """The host's thread: queue the click and wake ours."""
        self._clicks.append((win, x, y))
        self._wake.set()

    def _keyed(self, win: Any, action: str) -> None:
        """The host's thread: queue the hotkey and wake ours."""
        self._clicks.append((win, action, None))
        self._wake.set()

    def _do_clicks(self) -> None:
        """Our thread: hand each queued click (a point) or hotkey (an action) to the panel and do what comes
        back for this window (收起 / 展开). A click the panel does not answer (it is down, restarting, or busy
        past PANEL_TIMEOUT_S) is dropped together with those queued behind it, which would each wait as long
        while the strip is not kept on top: said once as ``unanswered`` (``error`` when the call failed), with
        how many more were dropped."""
        while self._clicks:
            win, x, y = self._clicks.popleft()
            if win is not self._win or self._stop.is_set():
                continue  # a click on a window that is gone
            key = x if y is None else None
            failed = None
            try:
                if key is None:
                    res = self.panel("click", {"x": round(x, 5), "y": round(y, 5)})
                else:  # lock: unlock when locked; hide: show when collapsed
                    action = {"lock": "lock_toggle", "hide": "show" if win.collapsed else "hide"}.get(key, key)
                    res = self.panel("act", {"action": action})
            except Exception as exc:
                res, failed = None, repr(exc)[:300]
            if not isinstance(res, dict):
                dropped = len(self._clicks)
                self._clicks.clear()
                what = {"what": "click" if key is None else "hotkey", "dropped": dropped}
                self._event("error", error=failed, **what) if failed else self._event("unanswered", **what)
                return
            control = res.get("control") if key is None else res.get("action")
            if not control:
                continue  # beside the controls: nothing was done
            fields = {k: res.get(k) for k in ("ok", "key", "name", "error") if res.get(k) is not None}
            if control in ("hide", "show"):
                tab = res.get("tab") or res.get("rect")  # where the page drew 收起 (a click was on it; a hotkey asks the panel)
                if not res.get("collapsed"):
                    win.set_collapsed(None)
                elif not has_rail(self.settings):  # a strip without controls has no tab to leave: all of it goes
                    win.put_away()
                elif tab is None or not win.set_collapsed(tab):
                    # the page draws 收起 but has not said where yet (a window's first moment): nothing is cut, and
                    # the panel, which took the strip for collapsed, is told it is whole
                    self._quietly("act", {"action": "show"})
                    fields.update(ok=False, error="页面还没报告「收起」按钮的位置，稍后再按一次")
                fields["collapsed"] = win.collapsed
            self._event("click" if key is None else "hotkey", control=control, **fields)

    def _run(self) -> None:
        next_keep = 0.0
        while not self._stop.is_set():
            self._wake.wait(STEP_S)
            self._wake.clear()
            if self._stop.is_set():
                break
            with self._lock:
                want, game, latched, visible = self._want, self._game, self._latched, self._visible
            try:
                self._do_clicks()
                win = self._win
                if win is not None and not win.alive():
                    self._win = None
                    win.close()
                    with self._lock:
                        self._latched = True
                    self._event("gone", pid=win.pid)
                elif win is not None and (not want or latched):
                    self._win = None
                    win.close()
                    self._event("close", reason="hide")
                elif win is not None and win.shown != visible:
                    win.set_shown(visible)
                    self._event("shown" if visible else "hidden")
                    next_keep = time.monotonic() + TOPMOST_EVERY_S
                elif win is not None and not visible:
                    pass  # hidden with the game: nothing to keep on top
                elif win is not None and time.monotonic() >= next_keep:
                    target = self._target(game)
                    if target is not None:
                        win.keep(target)
                        news = win.focus_news()
                        if news is not None:  # the strip took the focus after the open: what happened then
                            self._event("focus", focus=news)
                    next_keep = time.monotonic() + TOPMOST_EVERY_S
                elif win is None and want and visible and not latched and time.monotonic() >= self._retry_at:
                    self._open(game)
                    next_keep = time.monotonic() + TOPMOST_EVERY_S
            except Exception as exc:  # the strip is a bonus: never let it end the thread
                self._event("error", error=repr(exc)[:300])
                self._retry_at = time.monotonic() + RETRY_S
        win, self._win = self._win, None
        if win is not None:
            win.close()
            self._event("close", reason="exit")

    def _open(self, game: int | None) -> None:
        if not self.edge:
            with self._lock:
                self._latched = True
            self._event("failed", reason="没找到 Edge（msedge.exe）")
            return
        target = self._target(game)
        if target is None:
            self._retry_at = time.monotonic() + RETRY_S
            self._event("failed", reason="读不到显示器")
            return
        win = StripWindow(window_url(self.url, self.settings), self.settings, self.edge, self.profile)
        try:
            why = win.open(target, self._stop, game)
        except Exception:
            win.close()
            raise
        if why is not None:
            win.close()
            if why != "stopped":
                self._retry_at = time.monotonic() + RETRY_S
                self._event("failed", reason=why)
            return
        self._win = win
        win.on_click = lambda x, y, w=win: self._clicked(w, x, y)
        win.on_key = lambda action, w=win: self._keyed(w, action)
        # a new strip window is whole: the panel may still hold "collapsed" from a window that is gone (not
        # waited for: the launch must not hang on the panel)
        threading.Thread(target=self._quietly, args=("act", {"action": "show"}), name="cloudpeak-strip-show", daemon=True).start()
        # focus: {before, taken, returned, failed, after}: taken 0 = Edge never had the focus (nothing to hand
        # back); failed > 0 = the strip kept it and the game was left without it
        keys = getattr(win, "hotkeys_state", None)  # only with strip.hotkeys.enabled: which are on, which could not be had
        # scale: physical px per design px of the page (a strip that follows the game); small_text_px: its smallest
        # text, only on a game under 1080 lines, where the strip is hard to read
        size = {"scale": round(page_scale(target), 3)} if self.settings.get("follow_game") else {}
        small = small_text(self.settings, target)
        if small is not None:
            size["small_text_px"] = small
        self._event("open", rect=list(target), pid=win.pid, fitted=win.fitted, focus_returned=win.focus_returned,
                    focus=dict(win.focus), **size, **({"hotkeys": keys} if keys else {}))


# ------------------------------------------------------------------ `strip close` from another process


def open_strip(profile: Path = PROFILE_DIR) -> tuple[int, int] | None:
    """(Edge pid, window) of a strip that is open now (this or another process), from the state file:
    only when that window still belongs to that Edge process and has the strip's title. A second Edge
    on the same profile would hand its window to the first one, so a strip is not opened twice."""
    try:
        state = json.loads((Path(profile) / STATE_NAME).read_text(encoding="utf-8"))
        pid, hwnd = int(state["pid"]), int(state["hwnd"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if _u.IsWindow(hwnd) and _pid_of(hwnd) == pid and _class(hwnd) == EDGE_CLASS and _text(hwnd).startswith(STRIP_TITLE):
        return pid, hwnd
    return None


def close_strip(profile: Path = PROFILE_DIR) -> str:
    """Close the strip another process opened (live or `strip open`), from its state file: only a
    window of that Edge process with the strip's title is closed, then that process tree is ended (the
    process that opened it sees the window gone and removes its host window)."""
    path = Path(profile) / STATE_NAME
    found = open_strip(profile)
    if found is None:
        path.unlink(missing_ok=True)
        return "没有开着的游戏条"
    pid, hwnd = found
    _u.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
    if not _wait_pid(pid, CLOSE_WAIT_S) and Path(_image_name(pid)).name.lower() == "msedge.exe":
        _kill_tree(pid)
    path.unlink(missing_ok=True)
    return f"已关闭游戏条（Edge 进程 {pid}）"

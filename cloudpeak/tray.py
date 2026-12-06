"""The packaged app's tray icon (the notification area), through ctypes: no new dependency.

What it offers (``menu_items``): 打开全屏版 (also a click or double click on the icon), the update notice when
there is one (``有新版本 X（下载安装包）``: opens the installer's address in the default browser, which downloads
it; the app itself downloads nothing), 重新取数据 (the first run's fetch again, after a patch), 自检 (the app's self-test in a process of its
own; with a game open it also checks the window capture on it), 导出数据包 / 导入数据包 (the fetched data in one zip, for a
friend whose network does not reach the sources: cloudpeak.datapack) and 退出. The menu is plain data and an action is a
function (``act``): the tests drive both without a window.

The icon belongs to a hidden top-level window of ours (never shown) on its own thread, which pumps its messages:
the menu, the icon's clicks, a second start of the app asking for the full view (``WM_APP_OPEN``, posted by
cloudpeak.desktop), ``WM_CLOSE`` (``CloudpeakCoach.exe --quit``, the installer and the uninstaller ask the running
app to end this way) and the end of the Windows session. Explorer forgets every icon when it restarts: the
icon is added again on its "TaskbarCreated" broadcast. Nothing here reads or sends anything to another window.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable

WINDOW_CLASS = "CloudpeakCoachApp"  # the hidden window's class: how --quit and a second start find the running app
WM_APP_OPEN = 0x8000 + 0x21  # WM_APP + 0x21: "open the full view" (a second start of the app)
_WM_TRAY = 0x8000 + 0x20  # the icon's callback message
_WM_CLOSE, _WM_DESTROY, _WM_ENDSESSION, _WM_QUERYENDSESSION, _WM_COMMAND, _WM_NULL = 0x10, 0x2, 0x16, 0x11, 0x111, 0x0
_WM_CONTEXTMENU, _WM_LBUTTONUP, _WM_LBUTTONDBLCLK, _WM_RBUTTONUP = 0x7B, 0x202, 0x203, 0x205
_NIN_SELECT, _NIN_KEYSELECT, _NIN_BALLOONUSERCLICK = 0x400, 0x401, 0x405
_NIM_ADD, _NIM_MODIFY, _NIM_DELETE, _NIM_SETVERSION = 0, 1, 2, 4
_NIF_MESSAGE, _NIF_ICON, _NIF_TIP, _NIF_INFO, _NIF_SHOWTIP = 0x1, 0x2, 0x4, 0x10, 0x80
_NIIF_USER, _NIIF_LARGE_ICON = 0x4, 0x20
_NOTIFYICON_VERSION_4 = 4
_MF_STRING, _MF_SEPARATOR, _MF_GRAYED = 0x0, 0x800, 0x1
_TPM_RIGHTBUTTON, _TPM_RETURNCMD, _TPM_NONOTIFY = 0x2, 0x100, 0x80

OPEN, UPDATE, REFETCH, QUIT, SELFTEST, EXPORT, IMPORT = 1, 2, 3, 4, 5, 6, 7  # menu command ids


@dataclass(frozen=True)
class Item:
    cmd: int  # 0 = a separator
    label: str = ""
    enabled: bool = True
    default: bool = False


def menu_items(update_version: str | None = None, busy: bool = False) -> list[Item]:
    """The menu, top to bottom. ``update_version``: a newer release was found; ``busy``: the data is being fetched
    (重新取数据 and the data pack's two are greyed out)."""
    items = [Item(OPEN, "打开全屏版", default=True)]
    if update_version:
        items.append(Item(UPDATE, f"有新版本 {update_version}（下载安装包）"))
    items += [Item(0), Item(REFETCH, "重新取数据（游戏更新补丁之后）", enabled=not busy),
              Item(EXPORT, "导出数据包（发给取不到数据的朋友）", enabled=not busy), Item(IMPORT, "导入数据包（朋友发来的）", enabled=not busy),
              Item(SELFTEST, "自检（开着对局时也查按窗口截图）"), Item(0), Item(QUIT, "退出")]
    return items


def act(cmd: int, actions: dict[int, Callable[[], Any]]) -> bool:
    """Do the menu command ``cmd``; False when it is not one. An action that raises is not let out of the window
    procedure (it is printed: the app's log)."""
    fn = actions.get(cmd)
    if fn is None:
        return False
    try:
        fn()
    except Exception as exc:
        print(f"[tray] {cmd}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    return True


# ------------------------------------------------------------------ Win32

_IS_WINDOWS = sys.platform == "win32"


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT), ("uCallbackMessage", wt.UINT),
                ("hIcon", wt.HICON), ("szTip", ctypes.c_wchar * 128), ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD),
                ("szInfo", ctypes.c_wchar * 256), ("uVersion", wt.UINT), ("szInfoTitle", ctypes.c_wchar * 64),
                ("dwInfoFlags", wt.DWORD), ("guidItem", _GUID), ("hBalloonIcon", wt.HICON)]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]


if _IS_WINDOWS:
    _u = ctypes.WinDLL("user32", use_last_error=True)
    _k = ctypes.WinDLL("kernel32", use_last_error=True)
    _sh = ctypes.WinDLL("shell32", use_last_error=True)
    _WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM)
    _u.DefWindowProcW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]
    _u.DefWindowProcW.restype = ctypes.c_ssize_t
    _u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    _u.CreateWindowExW.restype = wt.HWND
    _u.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
    _u.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
    _u.RegisterWindowMessageW.restype = wt.UINT
    _u.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, ctypes.c_uint, ctypes.c_uint]
    _u.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    _u.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    _u.DestroyWindow.argtypes = [wt.HWND]
    _u.PostMessageW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]
    _u.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    _u.FindWindowW.restype = wt.HWND
    _u.CreatePopupMenu.restype = wt.HMENU
    _u.AppendMenuW.argtypes = [wt.HMENU, ctypes.c_uint, ctypes.c_size_t, wt.LPCWSTR]
    _u.SetMenuDefaultItem.argtypes = [wt.HMENU, ctypes.c_uint, ctypes.c_uint]
    _u.TrackPopupMenuEx.argtypes = [wt.HMENU, ctypes.c_uint, ctypes.c_int, ctypes.c_int, wt.HWND, ctypes.c_void_p]
    _u.DestroyMenu.argtypes = [wt.HMENU]
    _u.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
    _u.SetForegroundWindow.argtypes = [wt.HWND]
    _u.CreateIconFromResourceEx.argtypes = [ctypes.c_void_p, wt.DWORD, wt.BOOL, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    _u.CreateIconFromResourceEx.restype = wt.HICON
    _u.DestroyIcon.argtypes = [wt.HICON]
    _u.GetSystemMetrics.argtypes = [ctypes.c_int]
    _u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _u.AllowSetForegroundWindow.argtypes = [wt.DWORD]
    _sh.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    _k.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    _k.GetModuleHandleW.restype = wt.HMODULE
    _k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _k.OpenProcess.restype = wt.HANDLE
    _k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    _k.WaitForSingleObject.restype = wt.DWORD
    _k.CloseHandle.argtypes = [wt.HANDLE]

_trays: dict[int, "Tray"] = {}


def _make_icon(size: int) -> Any:
    """The app's icon (cloudpeak.appicon) at ``size`` px as an HICON; None when it cannot be made."""
    try:
        from .appicon import icon_image

        data = icon_image(size)
        buf = ctypes.create_string_buffer(data, len(data))
        return _u.CreateIconFromResourceEx(buf, len(data), True, 0x00030000, size, size, 0) or None
    except Exception:
        return None


def find_running(title: str) -> int | None:
    """The hidden window of the app running with ``title`` (cloudpeak.desktop names it after the home folder)."""
    if not _IS_WINDOWS:
        return None
    hwnd = _u.FindWindowW(WINDOW_CLASS, title)
    return int(hwnd) if hwnd else None


def post(hwnd: int, message: int) -> bool:
    """Post ``message`` (WM_APP_OPEN, or WM_CLOSE: end the app) to the running app's window; lets it take the
    foreground for the window it opens (this process was started by the user, so it may hand that on)."""
    pid = wt.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value:
        _u.AllowSetForegroundWindow(pid.value)
    return bool(_u.PostMessageW(hwnd, message, 0, 0))


def owner_process(hwnd: int) -> Any:
    """A handle (SYNCHRONIZE) to the process that owns ``hwnd``, to wait for its end with ``wait_process``; None
    when it cannot be had. Taken before the window is asked to close: while it is held, the process id is not reused."""
    if not _IS_WINDOWS:
        return None
    pid = wt.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    return _k.OpenProcess(0x00100000, False, pid.value) or None  # SYNCHRONIZE


def wait_process(handle: Any, timeout_s: float) -> bool:
    """Wait up to ``timeout_s`` for the process of ``handle`` (owner_process) to end, then close the handle.
    True: it ended."""
    try:
        return _k.WaitForSingleObject(handle, max(0, int(timeout_s * 1000))) == 0  # WAIT_OBJECT_0
    finally:
        _k.CloseHandle(handle)


WM_CLOSE = _WM_CLOSE


class Tray:
    """The icon and its hidden window, on a thread of their own. ``actions`` {command id: function}: OPEN, UPDATE,
    REFETCH, SELFTEST, QUIT (QUIT is also what WM_CLOSE and the end of the session do); ``state()`` -> (update version or
    None, busy) builds the menu each time it opens. The functions run on the tray's thread: they must return soon."""

    def __init__(self, title: str, tip: str, actions: dict[int, Callable[[], Any]],
                 state: Callable[[], tuple[str | None, bool]] = lambda: (None, False), show_icon: bool = True) -> None:
        self.title, self.tip, self.actions, self.state = title, tip[:127], actions, state
        self.show_icon = show_icon  # False: the hidden window only (a second start and --quit still find the app)
        # whether the notification area took the icon (the last NIM_ADD: at the start, again on "TaskbarCreated");
        # False with no taskbar on the desktop, before Explorer is up, or with show_icon False
        self.icon_shown = False
        self.hwnd: int | None = None
        self.icon: Any = None
        self.big_icon: Any = None
        self._balloon_click: Callable[[], Any] | None = None
        self._ready = threading.Event()
        self._quitting = False
        self.thread = threading.Thread(target=self._run, name="cloudpeak-tray", daemon=True)

    def start(self, timeout: float = 5.0) -> bool:
        self.thread.start()
        self._ready.wait(timeout)
        return self.hwnd is not None

    # -- on the tray's thread

    def _data(self, flags: int) -> _NOTIFYICONDATAW:
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = flags
        return nid

    def _add(self) -> bool:
        if not self.show_icon:
            return False
        nid = self._data(_NIF_MESSAGE | _NIF_ICON | _NIF_TIP | _NIF_SHOWTIP)
        nid.uCallbackMessage = _WM_TRAY
        nid.hIcon = self.icon
        nid.szTip = self.tip
        ok = bool(_sh.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid)))
        nid.uVersion = _NOTIFYICON_VERSION_4
        _sh.Shell_NotifyIconW(_NIM_SETVERSION, ctypes.byref(nid))
        self.icon_shown = ok
        return ok

    def _run(self) -> None:
        hinst = _k.GetModuleHandleW(None)
        wc = _WNDCLASSW(lpfnWndProc=ctypes.cast(_TRAY_PROC, ctypes.c_void_p).value, hInstance=hinst, lpszClassName=WINDOW_CLASS)
        if not _u.RegisterClassW(ctypes.byref(wc)) and ctypes.get_last_error() != 1410:  # 1410: the class exists already
            self._ready.set()
            return
        self.taskbar_created = _u.RegisterWindowMessageW("TaskbarCreated")
        hwnd = _u.CreateWindowExW(0, WINDOW_CLASS, self.title, 0, 0, 0, 0, 0, None, None, hinst, None)  # never shown
        if not hwnd:
            self._ready.set()
            return
        self.hwnd = int(hwnd)
        _trays[self.hwnd] = self
        small = _u.GetSystemMetrics(49) or 16  # SM_CXSMICON
        self.icon = _make_icon(small)
        self.big_icon = _make_icon(_u.GetSystemMetrics(11) or 32)  # SM_CXICON: the notification's picture
        self._add()
        self._ready.set()
        msg = wt.MSG()
        while _u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _u.TranslateMessage(ctypes.byref(msg))
            _u.DispatchMessageW(ctypes.byref(msg))

    def _menu(self) -> None:
        version, busy = self.state()
        menu = _u.CreatePopupMenu()
        for item in menu_items(version, busy):
            if item.cmd == 0:
                _u.AppendMenuW(menu, _MF_SEPARATOR, 0, None)
            else:
                _u.AppendMenuW(menu, _MF_STRING | (0 if item.enabled else _MF_GRAYED), item.cmd, item.label)
            if item.default:
                _u.SetMenuDefaultItem(menu, item.cmd, 0)
        pt = wt.POINT()
        _u.GetCursorPos(ctypes.byref(pt))
        _u.SetForegroundWindow(self.hwnd)  # else the menu does not close when the user clicks elsewhere
        cmd = _u.TrackPopupMenuEx(menu, _TPM_RIGHTBUTTON | _TPM_RETURNCMD | _TPM_NONOTIFY, pt.x, pt.y, self.hwnd, None)
        _u.PostMessageW(self.hwnd, _WM_NULL, 0, 0)
        _u.DestroyMenu(menu)
        if cmd:
            act(int(cmd), self.actions)

    def _proc(self, msg: int, wparam: int, lparam: int) -> int | None:
        if msg == _WM_TRAY:
            event = lparam & 0xFFFF
            if event in (_WM_CONTEXTMENU, _WM_RBUTTONUP):
                self._menu()
            elif event in (_NIN_SELECT, _NIN_KEYSELECT, _WM_LBUTTONUP, _WM_LBUTTONDBLCLK):
                act(OPEN, self.actions)
            elif event == _NIN_BALLOONUSERCLICK and self._balloon_click is not None:
                act(-1, {-1: self._balloon_click})
            return 0
        if msg == WM_APP_OPEN:
            act(OPEN, self.actions)
            return 0
        if msg in (_WM_CLOSE, _WM_ENDSESSION) and (msg == _WM_CLOSE or wparam):
            if not self._quitting:
                self._quitting = True
                act(QUIT, self.actions)
            return 0
        if msg == _WM_QUERYENDSESSION:
            return 1
        if msg == getattr(self, "taskbar_created", -1):  # Explorer started again: our icon is gone from its list
            self._add()
            return 0
        if msg == _WM_DESTROY:
            _u.PostQuitMessage(0)
            return 0
        return None

    # -- from any thread

    def notify(self, title: str, text: str, on_click: Callable[[], Any] | None = None) -> bool:
        """A notification from the icon (Windows shows it as a toast; with 专注 / 请勿打扰 on, during a game, it goes
        to the notification centre). ``on_click``: what a click on it does."""
        if self.hwnd is None or not self.show_icon:
            return False
        self._balloon_click = on_click
        nid = self._data(_NIF_INFO)
        nid.szInfoTitle = title[:63]
        nid.szInfo = text[:255]
        nid.dwInfoFlags = (_NIIF_USER | _NIIF_LARGE_ICON) if self.big_icon else 0
        nid.hBalloonIcon = self.big_icon
        return bool(_sh.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(nid)))

    def set_tip(self, tip: str) -> None:
        self.tip = tip[:127]
        if self.hwnd is not None:
            nid = self._data(_NIF_TIP | _NIF_SHOWTIP)
            nid.szTip = self.tip
            _sh.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(nid))

    def close(self) -> None:
        """Remove the icon and end the tray's thread (any thread)."""
        hwnd = self.hwnd
        if hwnd is None:
            return
        if self.show_icon:
            _sh.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(self._data(0)))
        self._quitting = True
        _u.PostMessageW(hwnd, _WM_DESTROY_SELF, 0, 0)
        if threading.current_thread() is not self.thread:
            self.thread.join(timeout=3.0)
        for icon in (self.icon, self.big_icon):
            if icon:
                _u.DestroyIcon(icon)
        self.icon = self.big_icon = None


_WM_DESTROY_SELF = 0x8000 + 0x22  # posted by close(): DestroyWindow must run on the window's own thread

if _IS_WINDOWS:
    def _tray_proc(hwnd, msg, wparam, lparam):
        tray = _trays.get(int(hwnd or 0))
        if tray is not None:
            if msg == _WM_DESTROY_SELF:
                _trays.pop(int(hwnd), None)
                _u.DestroyWindow(hwnd)
                _u.PostQuitMessage(0)
                return 0
            try:
                out = tray._proc(int(msg), int(wparam or 0), int(lparam or 0))
            except Exception:  # never out of a window procedure
                out = None
            if out is not None:
                return out
        return _u.DefWindowProcW(hwnd, msg, wparam, lparam)

    _TRAY_PROC = _WNDPROC(_tray_proc)  # kept alive for the process

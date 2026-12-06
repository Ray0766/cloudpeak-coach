"""A window of the test's own for the window-capture tests: D3D11 with a flip-model swap chain (as a game draws),
placed below every monitor so nothing shows, never activated, no taskbar button. It draws ``pattern`` with a
frame counter (``counter``) in its top rows, on a thread of its own with its own message pump."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time
import uuid
from ctypes import POINTER, byref, c_uint32, c_void_p
from typing import Any

import numpy as np

COUNTER_BITS, CELL = 16, 16


def pattern(w: int, h: int) -> np.ndarray:
    """BGRA: B = x mod 256, G = y mod 256, R from the 256-px block (an offset by any amount shows)."""
    x = np.arange(w, dtype=np.int64)[None, :]
    y = np.arange(h, dtype=np.int64)[:, None]
    img = np.empty((h, w, 4), dtype=np.uint8)
    img[:, :, 0] = x & 255
    img[:, :, 1] = y & 255
    img[:, :, 2] = ((x >> 8) * 37 + (y >> 8) * 101) & 255
    img[:, :, 3] = 255
    return img


def counter(img: np.ndarray) -> int:
    """The frame counter drawn in the top rows of a BGR(A) frame of the window."""
    n = 0
    for b in range(COUNTER_BITS):
        if img[CELL // 2, b * CELL + CELL // 2, 0] > 127:
            n |= 1 << b
    return n


def _draw_counter(img: np.ndarray, n: int) -> None:
    for b in range(COUNTER_BITS):
        img[0:CELL, b * CELL:(b + 1) * CELL, :3] = 255 if (n >> b) & 1 else 0


_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("style", ctypes.c_uint), ("lpfnWndProc", _WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON), ("hCursor", wt.HANDLE),
                ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]


def _vcall(p: Any, idx: int, restype: Any, argtypes: tuple, *args: Any) -> Any:
    vt = ctypes.cast(p, POINTER(POINTER(c_void_p)))[0]
    return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(vt[idx])(p, *args)



def on_the_screens_desktop() -> bool:
    """Whether this thread's desktop is the one the screen shows (the input desktop). On another one (a desktop made
    with CreateDesktop and not switched to, a service's, a locked session's) nothing is composed: the window capture
    of a window there gets no frame and the screen grab (BitBlt) fails, so the tests that capture one cannot run."""
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user32.GetThreadDesktop.restype = wt.HANDLE
    user32.GetThreadDesktop.argtypes = [wt.DWORD]
    user32.OpenInputDesktop.restype = wt.HANDLE
    user32.OpenInputDesktop.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    user32.CloseDesktop.argtypes = [wt.HANDLE]
    user32.GetUserObjectInformationW.argtypes = [wt.HANDLE, ctypes.c_int, c_void_p, wt.DWORD, POINTER(wt.DWORD)]

    def name(desk: Any) -> str | None:
        buf, need = ctypes.create_unicode_buffer(256), wt.DWORD()
        return buf.value if desk and user32.GetUserObjectInformationW(desk, 2, buf, ctypes.sizeof(buf), byref(need)) else None  # UOI_NAME

    mine = name(user32.GetThreadDesktop(kernel32.GetCurrentThreadId()))
    shown = user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS; none to open: locked, or a service
    if not shown:
        return False
    try:
        return mine is not None and mine == name(shown)
    finally:
        user32.CloseDesktop(shown)


class D3DWindow:
    """``with D3DWindow(w, h) as win:`` the window is up and drawing (``win.hwnd``, ``win.drawn``); RuntimeError when
    a window or a D3D11 device cannot be had here (no GPU, no desktop)."""

    def __init__(self, w: int = 640, h: int = 360) -> None:
        self.w, self.h = w, h
        self.hwnd = 0
        self.drawn = 0
        self.error: str | None = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="wgc-test-window", daemon=True)

    def __enter__(self) -> "D3DWindow":
        self._thread.start()
        if not self._ready.wait(10) or self.error:
            self._stop.set()
            raise RuntimeError(self.error or "the test window did not come up")
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(10)

    def _run(self) -> None:
        # private instances: the argtypes set here are not those of ctypes.windll, which the package uses
        user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        kernel32.GetModuleHandleW.restype = wt.HMODULE
        user32.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
        user32.DestroyWindow.argtypes = [wt.HWND]
        user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        user32.DefWindowProcW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.CreateWindowExW.restype = wt.HWND
        user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
        user32.SetThreadDpiAwarenessContext.restype = c_void_p
        user32.SetThreadDpiAwarenessContext.argtypes = [c_void_p]
        user32.SetThreadDpiAwarenessContext(c_void_p(-4))  # physical px, like the code under test
        proc = _WNDPROC(lambda hwnd, msg, wp, lp: 3 if msg == 0x21 else user32.DefWindowProcW(hwnd, msg, wp, lp))  # 0x21: MA_NOACTIVATE
        name = f"CloudpeakWgcTest{id(self)}"
        wc = _WNDCLASSEXW(cbSize=ctypes.sizeof(_WNDCLASSEXW), lpfnWndProc=proc, hInstance=kernel32.GetModuleHandleW(None), lpszClassName=name)
        sc = dev = ctx = None
        try:
            if not user32.RegisterClassExW(byref(wc)):
                raise OSError("RegisterClassExW failed")
            below = user32.GetSystemMetrics(77) + user32.GetSystemMetrics(79) + 200  # SM_YVIRTUALSCREEN + SM_CYVIRTUALSCREEN
            ex = 0x80 | 0x08000000  # WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            hwnd = user32.CreateWindowExW(ex, name, "cloudpeak capture test", 0x80000000, 0, below, self.w, self.h, None, None,
                                          wc.hInstance, None)  # WS_POPUP: client area = window
            if not hwnd:
                raise OSError("CreateWindowExW failed")
            self.hwnd = int(hwnd)
            sc, dev, ctx = self._swap_chain(hwnd)
            user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
            img = pattern(self.w, self.h)
            iid_tex = (ctypes.c_ubyte * 16)(*uuid.UUID("6F15AAF2-D208-4E89-9AB4-489535D34F9C").bytes_le)
            msg = wt.MSG()
            while not self._stop.is_set():
                while user32.PeekMessageW(byref(msg), None, 0, 0, 1):
                    user32.TranslateMessage(byref(msg))
                    user32.DispatchMessageW(byref(msg))
                self.drawn += 1
                _draw_counter(img, self.drawn)
                tex = c_void_p()
                _vcall(sc, 9, ctypes.HRESULT, (c_uint32, c_void_p, POINTER(c_void_p)), 0, ctypes.addressof(iid_tex), byref(tex))
                _vcall(ctx, 48, None, (c_void_p, c_uint32, c_void_p, c_void_p, c_uint32, c_uint32), tex, 0, None,
                       img.ctypes.data_as(c_void_p), self.w * 4, 0)  # UpdateSubresource
                _vcall(tex, 2, c_uint32, ())
                _vcall(sc, 8, ctypes.c_long, (c_uint32, c_uint32), 1, 0)  # Present(1, 0)
                self._ready.set()
                time.sleep(0.005)
        except Exception as exc:  # no window or no device here: the test skips
            self.error = repr(exc)
            self._ready.set()
        finally:
            for p in (sc, ctx, dev):
                if p:
                    _vcall(p, 2, c_uint32, ())
            if self.hwnd:
                user32.DestroyWindow(wt.HWND(self.hwnd))
            user32.UnregisterClassW(name, wc.hInstance)

    def _swap_chain(self, hwnd: Any) -> tuple[c_void_p, c_void_p, c_void_p]:
        class MODE(ctypes.Structure):
            _fields_ = [("Width", c_uint32), ("Height", c_uint32), ("RefN", c_uint32), ("RefD", c_uint32), ("Format", c_uint32),
                        ("Scanline", c_uint32), ("Scaling", c_uint32)]

        class SCD(ctypes.Structure):
            _fields_ = [("BufferDesc", MODE), ("SampleCount", c_uint32), ("SampleQuality", c_uint32), ("BufferUsage", c_uint32),
                        ("BufferCount", c_uint32), ("OutputWindow", wt.HWND), ("Windowed", wt.BOOL), ("SwapEffect", c_uint32),
                        ("Flags", c_uint32)]

        f = ctypes.WinDLL("d3d11").D3D11CreateDeviceAndSwapChain
        f.restype = ctypes.HRESULT
        # B8G8R8A8, RENDER_TARGET_OUTPUT, 2 buffers, FLIP_DISCARD (each frame is drawn whole)
        desc = SCD(MODE(self.w, self.h, 0, 1, 87, 0, 0), 1, 0, 0x20, 2, hwnd, True, 4, 0)
        sc, dev, ctx, lvl = c_void_p(), c_void_p(), c_void_p(), c_uint32()
        f(None, 1, None, 0x20, None, 0, 7, byref(desc), byref(sc), byref(dev), byref(lvl), byref(ctx))
        return sc, dev, ctx

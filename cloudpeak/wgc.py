"""Windows Graphics Capture of one window's own content, through ctypes (no new dependency).

Windows Graphics Capture (WGC, Windows 10 1903 and later) is the OS API behind a screen recorder's "window
capture": the Desktop Window Manager (DWM) copies what the window itself drew into a buffer of ours. A window
over it - our strip, a browser in front - is not in that copy, and the window does not have to be in front.
A minimized window draws nothing and gives no new frames (the live loop does not look at a minimized game).

What happens and what does not: the window is named to the DWM by its handle
(IGraphicsCaptureItemInterop::CreateForWindow) and the DWM does the copying, on the GPU, into a frame pool of
ours. Nothing is sent to the captured window or to its process: no message (unlike PrintWindow, whose WM_PRINT
goes to the window), no input, no handle to the process, no hook, nothing loaded into it. Only the window
manager is asked where the window and its client area are (GetClientRect, ClientToScreen,
DwmGetWindowAttribute), as cloudpeak.winutil does for the screen grab.

How a frame is had (``WindowCapture.grab``): the pool is free-threaded and is only polled
(TryGetNextFrame), on the caller's thread: no event handler, no message loop, no thread of ours. It has two
buffers: one holds the newest frame we took (a window that draws nothing new still gives its picture), the
other takes the DWM's next copy, and with both full the DWM copies nothing more - so a look once a second
costs about one GPU copy a second. The waiting frame is as old as the last look, so a grab drops a frame
older than ``fresh_s`` and waits up to ``wait_s`` for the next one (a game draws one every frame time, 7-17 ms
at 60-144 fps); a window that draws nothing new in that time is returned as last drawn. The client area is cut
out of the window's frame (title bar and borders of a windowed game) on the GPU and only that is read back:
the same pixels, size and BGR layout as the screen grab of that area (cloudpeak.capture.ScreenGrabber).

Measured on test windows of ours (a D3D11 flip-model one and a GDI one, 2026-11-27, Windows 11 build 26300,
RTX 5090, 3840x2160 at 175 %): every pixel the same as the screen grab where nothing covers the window and as
drawn where a window of ours covers part or all of it; frames keep coming while covered and never in front;
none while minimized (they come again after, same session); a resize makes the pool start over at the new
size; at 1920x1080 / 2560x1440 / 3840x2160, grabbed back to back, 6 / 13 / 28 ms a grab (median of 300; mss 25 /
33 / 67) and at the live loop's one look a second, where each look waits for the window's next frame, 13-16 / 17-22
/ 32-33 ms (mss 25-30 / 33-50 / 67-91; three measurements that day, the builder's, the verifier's and the fixer's),
12 / 24 ms of CPU a look at one look a second (mss 15 / 35); the frame returned is 5 / 10 / 20 ms old by its own
timestamp (``age_s``; 37 / 47 / 52 ms counted from when the test window drew it); the first frame 6-14 ms after
the session starts, the session 70-100 ms to start; no yellow border with IsBorderRequired = false.

Two things the session is asked for: no yellow border around the captured window (IsBorderRequired =
false; Windows 11 - Windows 10 has no such switch and always draws it) and no mouse cursor in the frame
(IsCursorCaptureEnabled = false, Windows 10 2004 and later; the screen grab has none either). Whether the
border is really gone on the game is one of the in-game checks (cloudpeak.capcheck).

Thread rule (as for the screen grab): create a ``WindowCapture``, grab and close it on one thread. COM is
initialised on that thread as multi-threaded when nothing did it before (an STA thread works too).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import time
import uuid
from ctypes import POINTER, byref, c_int32, c_int64, c_uint32, c_void_p
from typing import Any

import numpy as np

_IS_WINDOWS = sys.platform == "win32"
# The first Windows build whose capture session can be asked for no yellow border (IsBorderRequired, the
# GraphicsCaptureSession3 interface: Windows 11, Windows Server 2022): before it, every capture of the game draws a
# yellow border round it, which is why the live loop's own check is not made there (cloudpeak.capture.self_check_off).
BORDER_OFF_BUILD = 20348


class WgcError(RuntimeError):
    """The window capture could not start or could not give a frame (the caller falls back to the screen grab)."""


class WgcClosed(WgcError):
    """The captured window is gone (closed) or minimized: no frame comes from it now."""


# ------------------------------------------------------------------ COM / WinRT plumbing


class GUID(ctypes.Structure):
    _fields_ = [("Data1", c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> GUID:
    u = uuid.UUID(text)
    g = GUID(u.fields[0], u.fields[1], u.fields[2])
    g.Data4[:] = list(u.bytes[8:])
    return g


class SizeInt32(ctypes.Structure):
    _fields_ = [("Width", c_int32), ("Height", c_int32)]


class _D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [("Width", c_uint32), ("Height", c_uint32), ("MipLevels", c_uint32), ("ArraySize", c_uint32),
                ("Format", c_uint32), ("SampleCount", c_uint32), ("SampleQuality", c_uint32), ("Usage", c_uint32),
                ("BindFlags", c_uint32), ("CPUAccessFlags", c_uint32), ("MiscFlags", c_uint32)]


class _D3D11_BOX(ctypes.Structure):
    _fields_ = [("left", c_uint32), ("top", c_uint32), ("front", c_uint32), ("right", c_uint32), ("bottom", c_uint32), ("back", c_uint32)]


class _D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [("pData", c_void_p), ("RowPitch", c_uint32), ("DepthPitch", c_uint32)]


# Interface ids (Windows SDK: windows.graphics.capture.interop.h, windows.graphics.directx.direct3d11.interop.h,
# d3d11.h, dxgi.h and the Windows.Graphics.Capture / Windows.Foundation metadata)
IID_IGraphicsCaptureItemInterop = _guid("3628E81B-3CAC-4C60-B7F4-23CE0E0C3356")
IID_IGraphicsCaptureItem = _guid("79C3F95B-31F7-4EC2-A464-632EF5D30760")
IID_IGraphicsCaptureSessionStatics = _guid("2224A540-5974-49AA-B232-0882536F4CB5")
IID_IGraphicsCaptureSession = _guid("814E42A9-F70F-4AD7-939B-FDDCC6EB880D")
IID_IGraphicsCaptureSession2 = _guid("2C39AE40-7D2E-5044-804E-8B6799D4CF9E")  # IsCursorCaptureEnabled
IID_IGraphicsCaptureSession3 = _guid("F2CDD966-22AE-5EA1-9596-3A289344C3BE")  # IsBorderRequired
IID_IDirect3D11CaptureFramePoolStatics2 = _guid("589B103F-6BBC-5DF5-A991-02E28B3B66D5")  # CreateFreeThreaded
IID_IDirect3D11CaptureFramePool = _guid("24EB6D22-1975-422E-82E7-780DBD8DDF24")
IID_IDirect3D11CaptureFrame = _guid("FA50C623-38DA-4B32-ACF3-FA9734AD800E")
IID_IClosable = _guid("30D5A829-7FA4-4026-83BB-D75BAE4EA99E")
IID_IDirect3DDevice = _guid("A37624AB-8D5F-4650-9D3E-9EAE3D9BC670")
IID_IDirect3DDxgiInterfaceAccess = _guid("A9B3D012-3DF2-4EE3-B8D1-8695F457D3C1")
IID_IDXGIDevice = _guid("54EC77FA-1377-44E6-8C32-88FD5F44C84C")
IID_ID3D11Texture2D = _guid("6F15AAF2-D208-4E89-9AB4-489535D34F9C")

_DXGI_FORMAT_B8G8R8A8_UNORM = 87  # = DirectXPixelFormat.B8G8R8A8UIntNormalized
_D3D11_USAGE_STAGING = 3
_D3D11_CPU_ACCESS_READ = 0x20000
_D3D11_MAP_READ = 1
_D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20
_D3D11_SDK_VERSION = 7
_D3D_DRIVER_TYPE_HARDWARE = 1
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106: COM was initialised on this thread as an STA - fine
_DWMWA_EXTENDED_FRAME_BOUNDS = 9

_PROTOS: dict[tuple[Any, ...], Any] = {}


def _proto(restype: Any, argtypes: tuple[Any, ...]) -> Any:
    key = (restype, argtypes)
    fn = _PROTOS.get(key)
    if fn is None:
        fn = _PROTOS[key] = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return fn


class _Com:
    """One COM interface pointer of ours (released by ``release``)."""

    __slots__ = ("p",)

    def __init__(self, p: int | None) -> None:
        if not p:
            raise WgcError("null interface pointer")
        self.p = int(p)

    def call(self, index: int, argtypes: tuple[Any, ...], *args: Any, restype: Any = ctypes.HRESULT) -> Any:
        """Method ``index`` of the interface's vtable (IUnknown 0-2, IInspectable 3-5, the interface's own from 6)."""
        vtbl = ctypes.cast(c_void_p(self.p), POINTER(POINTER(c_void_p)))[0]
        return _proto(restype, argtypes)(vtbl[index])(self.p, *args)

    def qi(self, iid: GUID) -> "_Com":
        out = c_void_p()
        self.call(0, (POINTER(GUID), POINTER(c_void_p)), byref(iid), byref(out))
        return _Com(out.value)

    def release(self) -> None:
        if self.p:
            p, self.p = self.p, 0
            vtbl = ctypes.cast(c_void_p(p), POINTER(POINTER(c_void_p)))[0]
            _proto(c_uint32, ())(vtbl[2])(p)

    def close(self) -> None:
        """IClosable.Close (WinRT objects holding GPU memory: frames, the pool, the session), then release."""
        if not self.p:
            return
        try:
            closable = self.qi(IID_IClosable)
            try:
                closable.call(6, ())
            finally:
                closable.release()
        except (OSError, WgcError):
            pass
        self.release()


_dll: dict[str, Any] = {}


def _lib(name: str) -> Any:
    if name not in _dll:
        _dll[name] = ctypes.WinDLL(name, use_last_error=True)
    return _dll[name]


def _init_thread() -> None:
    """COM on this thread (multi-threaded unless it is already an STA, which works too)."""
    ro = _lib("combase").RoInitialize
    ro.argtypes, ro.restype = [c_uint32], ctypes.c_long
    hr = ro(1)  # RO_INIT_MULTITHREADED
    if hr < 0 and hr != _RPC_E_CHANGED_MODE:
        raise WgcError(f"RoInitialize failed: 0x{hr & 0xFFFFFFFF:08X}")


def _factory(class_name: str, iid: GUID) -> _Com:
    combase = _lib("combase")
    create, delete, get = combase.WindowsCreateString, combase.WindowsDeleteString, combase.RoGetActivationFactory
    create.argtypes, create.restype = [wt.LPCWSTR, c_uint32, POINTER(c_void_p)], ctypes.HRESULT
    delete.argtypes, delete.restype = [c_void_p], ctypes.HRESULT
    get.argtypes, get.restype = [c_void_p, POINTER(GUID), POINTER(c_void_p)], ctypes.HRESULT
    hstr = c_void_p()
    create(class_name, len(class_name), byref(hstr))
    try:
        out = c_void_p()
        get(hstr, byref(iid), byref(out))
        return _Com(out.value)
    finally:
        delete(hstr)


def _qpc_100ns() -> int:
    """Now on the clock of a frame's SystemRelativeTime (QueryPerformanceCounter in 100 ns units)."""
    k32 = ctypes.windll.kernel32
    count, freq = c_int64(), c_int64()
    k32.QueryPerformanceCounter(byref(count))
    k32.QueryPerformanceFrequency(byref(freq))
    return count.value * 10_000_000 // freq.value


def windows_build() -> int | None:
    """The Windows build number (26100 = Windows 11 24H2), None off Windows."""
    if not _IS_WINDOWS:
        return None
    return int(sys.getwindowsversion().build)


def probe() -> tuple[bool, str]:
    """Whether this machine can do a window capture at all (no window is captured): (available, why / what)."""
    if not _IS_WINDOWS:
        return False, "不是 Windows"
    build = windows_build() or 0
    if build < 18362:
        return False, f"Windows build {build}：要 1903（18362）或更新"
    try:
        _init_thread()
        statics = _factory("Windows.Graphics.Capture.GraphicsCaptureSession", IID_IGraphicsCaptureSessionStatics)
        try:
            ok = ctypes.c_bool()
            statics.call(6, (POINTER(ctypes.c_bool),), byref(ok))
        finally:
            statics.release()
    except (OSError, WgcError) as exc:
        return False, f"系统不提供窗口截图：{exc}"
    if not ok.value:
        return False, "系统说不支持窗口截图（GraphicsCaptureSession.IsSupported = false）"
    return True, f"Windows build {build}" + ("" if build >= BORDER_OFF_BUILD else "（不能关掉黄框：要 Windows 11）")


# ------------------------------------------------------------------ D3D11 device


def _d3d_device() -> tuple[_Com, _Com, _Com]:
    """(ID3D11Device, ID3D11DeviceContext, the WinRT IDirect3DDevice over it) on the default adapter."""
    d3d11 = _lib("d3d11")
    create = d3d11.D3D11CreateDevice
    create.argtypes = [c_void_p, c_uint32, c_void_p, c_uint32, c_void_p, c_uint32, c_uint32,
                       POINTER(c_void_p), POINTER(c_uint32), POINTER(c_void_p)]
    create.restype = ctypes.HRESULT
    dev, ctx, level = c_void_p(), c_void_p(), c_uint32()
    create(None, _D3D_DRIVER_TYPE_HARDWARE, None, _D3D11_CREATE_DEVICE_BGRA_SUPPORT, None, 0, _D3D11_SDK_VERSION,
           byref(dev), byref(level), byref(ctx))
    device, context = _Com(dev.value), _Com(ctx.value)
    try:
        dxgi = device.qi(IID_IDXGIDevice)
        try:
            wrap = d3d11.CreateDirect3D11DeviceFromDXGIDevice
            wrap.argtypes, wrap.restype = [c_void_p, POINTER(c_void_p)], ctypes.HRESULT
            insp = c_void_p()
            wrap(dxgi.p, byref(insp))
        finally:
            dxgi.release()
        inspectable = _Com(insp.value)
        try:
            winrt_device = inspectable.qi(IID_IDirect3DDevice)
        finally:
            inspectable.release()
    except BaseException:
        context.release()
        device.release()
        raise
    return device, context, winrt_device


# ------------------------------------------------------------------ the capture


def frame_bounds(hwnd: int) -> tuple[int, int, int, int] | None:
    """The window's visible bounds on screen (left, top, width, height, physical px): what a window capture's frame
    shows (DWMWA_EXTENDED_FRAME_BOUNDS: title bar and borders included, the invisible resize border and shadow
    not); None when the window is gone."""
    user32 = ctypes.windll.user32
    if not user32.IsWindow(wt.HWND(hwnd)):
        return None
    bounds = wt.RECT()
    hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), _DWMWA_EXTENDED_FRAME_BOUNDS, byref(bounds), ctypes.sizeof(bounds))
    if hr != 0:  # no DWM bounds: the window rect
        user32.GetWindowRect(wt.HWND(hwnd), byref(bounds))
    return (bounds.left, bounds.top, bounds.right - bounds.left, bounds.bottom - bounds.top)


def client_offset(hwnd: int) -> tuple[int, int, int, int] | None:
    """Where the client area lies in a window capture's frame (``frame_bounds``): (x, y, width, height) in physical
    px; None when the window is gone or has no client area."""
    user32 = ctypes.windll.user32
    bounds = frame_bounds(hwnd)
    if bounds is None:
        return None
    client = wt.RECT()
    user32.GetClientRect(wt.HWND(hwnd), byref(client))
    origin = wt.POINT(0, 0)
    user32.ClientToScreen(wt.HWND(hwnd), byref(origin))
    w, h = client.right - client.left, client.bottom - client.top
    if w <= 0 or h <= 0:
        return None
    return (origin.x - bounds[0], origin.y - bounds[1], w, h)


class WindowCapture:
    """A capture session on one window (``hwnd``). Create, ``grab`` and ``close`` it on one thread.

    ``border``: ask for the yellow border (False: ask for none, which Windows 11 grants); ``cursor``: the mouse
    cursor in the frame. ``border_off`` and ``cursor_off`` say what the session was given."""

    def __init__(self, hwnd: int, *, border: bool = False, cursor: bool = False) -> None:
        if not _IS_WINDOWS:
            raise WgcError("not Windows")
        from .winutil import set_dpi_awareness

        set_dpi_awareness()  # the client area in physical px, as the frame is
        self.hwnd = int(hwnd)
        self.border_off = False
        self.cursor_off = False
        self.started_at = time.perf_counter()
        self.first_frame_s: float | None = None  # from the start of the session to its first frame
        self.frames = 0  # frames taken from the pool (also those dropped as too old)
        self.last_time: int | None = None  # SystemRelativeTime (100 ns) of the last frame grabbed
        self.age_s: float | None = None  # how old the last frame grabbed was when it was read back
        # Two buffers: one is the newest frame, held so that a window which draws nothing new still gives its
        # picture; the other stays free for the DWM's next copy (one buffer held would stop the copies).
        self._buffers = 2
        self._device = self._context = self._winrt_device = None
        self._item = self._pool = self._session = None
        self._held: _Com | None = None  # the newest frame taken from the pool
        self._held_time = 0
        self._staging: _Com | None = None
        self._staging_size = (0, 0)
        self._pool_size = (0, 0)
        try:
            _init_thread()
            self._device, self._context, self._winrt_device = _d3d_device()
            interop = _factory("Windows.Graphics.Capture.GraphicsCaptureItem", IID_IGraphicsCaptureItemInterop)
            try:
                item = c_void_p()
                interop.call(3, (wt.HWND, POINTER(GUID), POINTER(c_void_p)), wt.HWND(self.hwnd), byref(IID_IGraphicsCaptureItem), byref(item))
            finally:
                interop.release()
            self._item = _Com(item.value)
            size = SizeInt32()
            self._item.call(7, (POINTER(SizeInt32),), byref(size))
            if size.Width <= 0 or size.Height <= 0:
                raise WgcClosed("the window has no size (minimized?)")
            statics = _factory("Windows.Graphics.Capture.Direct3D11CaptureFramePool", IID_IDirect3D11CaptureFramePoolStatics2)
            try:
                pool = c_void_p()
                statics.call(6, (c_void_p, c_int32, c_int32, SizeInt32, POINTER(c_void_p)),
                             self._winrt_device.p, _DXGI_FORMAT_B8G8R8A8_UNORM, self._buffers, size, byref(pool))
            finally:
                statics.release()
            self._pool = _Com(pool.value)
            self._pool_size = (size.Width, size.Height)
            session = c_void_p()
            self._pool.call(10, (c_void_p, POINTER(c_void_p)), self._item.p, byref(session))
            self._session = _Com(session.value)
            self._set_flag(IID_IGraphicsCaptureSession2, bool(cursor), "cursor_off")
            self._set_flag(IID_IGraphicsCaptureSession3, bool(border), "border_off")
            self.started_at = time.perf_counter()
            self._session.call(6, ())  # StartCapture
        except OSError as exc:
            self.close()
            raise WgcError(f"window capture could not start: {exc}") from exc
        except BaseException:
            self.close()
            raise

    def _set_flag(self, iid: GUID, value: bool, attr: str) -> None:
        """IsCursorCaptureEnabled / IsBorderRequired (method 7 of Session2 / Session3) set to ``value``; ``attr``
        is True when it was switched off. A Windows without that interface keeps its default (on)."""
        try:
            iface = self._session.qi(iid)  # type: ignore[union-attr]
        except OSError:
            return
        try:
            iface.call(7, (ctypes.c_bool,), bool(value))
            setattr(self, attr, not value)
        except OSError:
            pass
        finally:
            iface.release()

    # ------------------------------------------------------------ frames

    def _next(self) -> tuple[_Com, int, tuple[int, int]] | None:
        """The pool's next frame: (frame, SystemRelativeTime in 100 ns, content size), None when none is waiting."""
        out = c_void_p()
        self._pool.call(7, (POINTER(c_void_p),), byref(out))  # type: ignore[union-attr]
        if not out.value:
            return None
        frame = _Com(out.value)
        try:
            t = c_int64()
            frame.call(7, (POINTER(c_int64),), byref(t))
            size = SizeInt32()
            frame.call(8, (POINTER(SizeInt32),), byref(size))
        except BaseException:
            frame.close()
            raise
        self.frames += 1
        if self.first_frame_s is None:
            self.first_frame_s = time.perf_counter() - self.started_at
        return frame, int(t.value), (size.Width, size.Height)

    def _take(self) -> bool:
        """Every frame waiting in the pool, the newest kept (``_held``); a frame whose content size is not the
        pool's (the window was resized) makes the pool start over at the new size. True when a frame came."""
        came = False
        while True:
            got = self._next()
            if got is None:
                return came
            frame, t, size = got
            if size != self._pool_size:
                frame.close()
                self._drop_held()
                self._recreate(size)
                continue
            self._drop_held()
            self._held, self._held_time, came = frame, t, True

    def _drop_held(self) -> None:
        if self._held is not None:
            self._held.close()
            self._held = None

    def _recreate(self, size: tuple[int, int]) -> None:
        if size[0] <= 0 or size[1] <= 0:
            raise WgcClosed("the window has no size (minimized?)")
        self._pool.call(6, (c_void_p, c_int32, c_int32, SizeInt32), self._winrt_device.p,  # type: ignore[union-attr]
                        _DXGI_FORMAT_B8G8R8A8_UNORM, self._buffers, SizeInt32(*size))
        self._pool_size = size

    def grab(self, region: tuple[int, int, int, int] | None = None, *, fresh_s: float = 0.03, wait_s: float = 0.1) -> np.ndarray:
        """The window's client area now (``region``: x, y, w, h inside the window's frame, default ``client_offset``)
        as an H x W x 3 BGR uint8 array (``age_s``: how old that picture is). A frame older than ``fresh_s`` is
        replaced by the next one if it comes within ``wait_s`` (a window drawing 10 frames a second or more
        gives one in that time); a window that has drawn nothing new is returned as it last drew. No frame at
        all after ``wait_s`` (nothing drawn since the capture started): WgcError; the window gone or
        minimized: WgcClosed."""
        if self._pool is None:
            raise WgcError("the capture is closed")
        user32 = ctypes.windll.user32
        if not user32.IsWindow(wt.HWND(self.hwnd)):
            raise WgcClosed("the window is gone")
        if user32.IsIconic(wt.HWND(self.hwnd)):
            raise WgcClosed("the window is minimized")
        try:
            self._take()  # the frame the DWM copied after the last grab: as old as that grab, mostly
            fresh_100ns = int(fresh_s * 10_000_000)
            if self._held is None or _qpc_100ns() - self._held_time > fresh_100ns:
                deadline = time.perf_counter() + wait_s
                while time.perf_counter() < deadline:
                    if self._take():
                        break
                    time.sleep(0.001)
            if self._held is None:
                raise WgcError(f"no frame from the window within {wait_s:.2f} s")
            region = region or client_offset(self.hwnd)
            if region is None:
                raise WgcClosed("the window has no client area")
            image = self._read(self._held, region)
            self.last_time = self._held_time
            self.age_s = max(0.0, (_qpc_100ns() - self._held_time) / 10_000_000)
            return image
        except OSError as exc:
            raise WgcError(f"window capture failed: {exc}") from exc

    def _read(self, frame: _Com, region: tuple[int, int, int, int]) -> np.ndarray:
        """``region`` of the frame's texture, copied on the GPU into a staging texture and read back."""
        x, y, w, h = region
        pw, ph = self._pool_size
        if x < 0 or y < 0 or x + w > pw or y + h > ph:
            raise WgcError(f"client area {region} is not inside the captured frame {pw}x{ph}")
        surface = c_void_p()
        frame.call(6, (POINTER(c_void_p),), byref(surface))
        surface_obj = _Com(surface.value)
        try:
            access = surface_obj.qi(IID_IDirect3DDxgiInterfaceAccess)
            try:
                tex = c_void_p()
                access.call(3, (POINTER(GUID), POINTER(c_void_p)), byref(IID_ID3D11Texture2D), byref(tex))
            finally:
                access.release()
        finally:
            surface_obj.release()
        texture = _Com(tex.value)
        try:
            staging = self._staging_for(w, h)
            box = _D3D11_BOX(x, y, 0, x + w, y + h, 1)
            ctx = self._context
            ctx.call(46, (c_void_p, c_uint32, c_uint32, c_uint32, c_uint32, c_void_p, c_uint32, POINTER(_D3D11_BOX)),  # type: ignore[union-attr]
                     staging.p, 0, 0, 0, 0, texture.p, 0, byref(box), restype=None)  # CopySubresourceRegion
            mapped = _D3D11_MAPPED_SUBRESOURCE()
            ctx.call(14, (c_void_p, c_uint32, c_uint32, c_uint32, POINTER(_D3D11_MAPPED_SUBRESOURCE)),  # type: ignore[union-attr]
                     staging.p, 0, _D3D11_MAP_READ, 0, byref(mapped))  # Map
            try:
                pitch = int(mapped.RowPitch)
                raw = (ctypes.c_ubyte * (pitch * h)).from_address(mapped.pData)
                image = np.frombuffer(raw, dtype=np.uint8).reshape(h, pitch)[:, : w * 4].reshape(h, w, 4)[:, :, :3].copy()
            finally:
                ctx.call(15, (c_void_p, c_uint32), staging.p, 0, restype=None)  # type: ignore[union-attr]  # Unmap
        finally:
            texture.release()
        return image

    def _staging_for(self, w: int, h: int) -> _Com:
        if self._staging is not None and self._staging_size == (w, h):
            return self._staging
        if self._staging is not None:
            self._staging.release()
            self._staging = None
        desc = _D3D11_TEXTURE2D_DESC(w, h, 1, 1, _DXGI_FORMAT_B8G8R8A8_UNORM, 1, 0, _D3D11_USAGE_STAGING, 0, _D3D11_CPU_ACCESS_READ, 0)
        out = c_void_p()
        self._device.call(5, (POINTER(_D3D11_TEXTURE2D_DESC), c_void_p, POINTER(c_void_p)), byref(desc), None, byref(out))  # type: ignore[union-attr]
        self._staging, self._staging_size = _Com(out.value), (w, h)
        return self._staging

    def close(self) -> None:
        """End the session and give back every buffer (safe to call twice)."""
        self._drop_held()
        for name in ("_session", "_pool"):
            obj = getattr(self, name, None)
            if obj is not None:
                obj.close()
                setattr(self, name, None)
        for name in ("_staging", "_item", "_winrt_device", "_context", "_device"):
            obj = getattr(self, name, None)
            if obj is not None:
                obj.release()
                setattr(self, name, None)

    def __enter__(self) -> "WindowCapture":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

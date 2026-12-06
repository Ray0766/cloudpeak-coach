"""cloudpeak.wgc: the window capture through ctypes. The first tests need no window; the last ones capture a D3D11
window of the test's own placed below every monitor (nothing shows, it is never activated) and skip where there
is no desktop, no GPU or no Windows Graphics Capture, or on a desktop the screen does not show."""

from __future__ import annotations

import sys
import time
import uuid

import numpy as np
import pytest

from cloudpeak import wgc

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows Graphics Capture")


def test_guids_are_laid_out_as_windows_reads_them():
    g = wgc._guid("3628E81B-3CAC-4C60-B7F4-23CE0E0C3356")
    assert bytes(g) == uuid.UUID("3628E81B-3CAC-4C60-B7F4-23CE0E0C3356").bytes_le


def test_nothing_is_sent_to_the_window_and_no_input_api_is_named():
    """What the module may call: the DWM, D3D11 and the window manager's read-only queries. No message, no input,
    no process handle, no hook. Every OS function is reached as a ctypes attribute (user32.IsWindow), so every name
    the code uses is in its syntax tree (the docstrings, which name what is not done, are not)."""
    import ast
    from pathlib import Path

    tree = ast.parse(Path(wgc.__file__).read_text(encoding="utf-8"))
    used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert {"IsWindow", "GetClientRect", "ClientToScreen", "DwmGetWindowAttribute", "RoGetActivationFactory", "D3D11CreateDevice"} <= used
    for name in used:
        assert not any(bad in name for bad in ("SendMessage", "PostMessage", "SendInput", "keybd_event", "mouse_event", "SetWindowsHook",
                                                "OpenProcess", "WriteProcessMemory", "CreateRemoteThread", "PrintWindow", "SetForeground",
                                                "SetWindowPos", "ShowWindow", "SetFocus", "AttachThreadInput")), name


@windows_only
def test_probe_says_whether_this_machine_can_capture_a_window_without_capturing_one():
    ok, why = wgc.probe()
    assert isinstance(ok, bool) and isinstance(why, str) and why


@windows_only
def test_a_window_that_is_not_there_has_no_client_area_and_cannot_be_captured():
    assert wgc.client_offset(0x7FFFFFF0) is None and wgc.frame_bounds(0x7FFFFFF0) is None
    with pytest.raises(wgc.WgcError):
        wgc.WindowCapture(0x7FFFFFF0)


def _window(w=640, h=360, captured=True):
    """The test's window, up and drawing. ``captured``: the test captures it (by the window or from the screen), which
    needs the desktop the screen shows; a test that only looks at the window (its rect, its DPI) runs anywhere."""
    from wgc_window import D3DWindow, on_the_screens_desktop

    ok, why = wgc.probe()
    if not ok:
        pytest.skip(f"no window capture here: {why}")
    if captured and not on_the_screens_desktop():  # they failed there (WgcClosed: no size; BitBlt failed), they did not skip
        pytest.skip("not on the desktop the screen shows: a window there is not composed, nothing to capture")
    try:
        return D3DWindow(w, h).__enter__()
    except RuntimeError as exc:
        pytest.skip(f"no D3D11 test window here: {exc}")


@windows_only
def test_a_window_of_ours_is_captured_pixel_for_pixel_and_keeps_coming():
    from wgc_window import counter, pattern

    win = _window()
    try:
        time.sleep(0.2)
        with wgc.WindowCapture(win.hwnd) as cap:
            first = cap.grab()
            assert first.shape == (360, 640, 3) and first.dtype == np.uint8 and first.flags["C_CONTIGUOUS"]
            ref = pattern(640, 360)[:, :, :3]
            assert np.array_equal(first[32:], ref[32:])  # below the counter: every pixel as drawn
            assert cap.border_off and cap.cursor_off  # Windows 11: no yellow border, no cursor
            assert cap.first_frame_s is not None and cap.age_s is not None and cap.age_s < 1.0
            bounds = wgc.frame_bounds(win.hwnd)  # a popup window: the frame is the client area
            assert bounds is not None and bounds[2:] == (640, 360) and wgc.client_offset(win.hwnd) == (0, 0, 640, 360)
            n0 = counter(first)
            time.sleep(0.3)
            later = cap.grab()
            assert counter(later) > n0  # the window drew on and the capture followed
    finally:
        win.close()


@windows_only
def test_a_closed_window_ends_the_capture():
    win = _window(320, 200)
    try:
        time.sleep(0.2)
        cap = wgc.WindowCapture(win.hwnd)
        cap.grab()
    finally:
        win.close()
    with pytest.raises(wgc.WgcClosed):
        cap.grab()
    cap.close()
    cap.close()  # twice is fine
    with pytest.raises(wgc.WgcError):
        cap.grab()

"""The strip window (cloudpeak.stripwin): its geometry and settings, the keep-out zone the screen readers
stay out of, the capture's visibility check counting it as the game, the controller's open / close /
latch logic (with a fake window: no Edge is started here), live's open/close hooks, the /strip route
and the CLI wiring."""

from __future__ import annotations

import copy
import sys
import time
from dataclasses import replace

import numpy as np

import pytest
from fastapi.testclient import TestClient

import cloudpeak.server as server
import cloudpeak.stripwin as S
from cloudpeak import perceive as P, vision as V, winutil
from cloudpeak.config import DEFAULTS
from cloudpeak.hub import Hub
from cloudpeak.live import STRIP_OUT_CLOSE_S, LiveMonitor
from cloudpeak.match import MatchState
from cloudpeak.plan import PlanStore

MON_4K_175 = winutil.MonitorInfo(left=0, top=0, width=3840, height=2160, dpi=168)


# ------------------------------------------------------------------ settings and geometry


def test_settings_default_and_clamped():
    assert S.strip_settings({}) == {"enabled": True, "follow_game": True, "controls": True, "click_through": False,
                                    "hotkeys": {}, "hotkeys_bad": [], "x": 64, "y": 0, "w": 560, "h": 250}
    s = S.strip_settings({"strip": {"x": "70.4", "w": 10, "h": None, "click_through": 1, "follow_game": 0, "controls": 0}})
    assert (s["x"], s["w"], s["h"], s["click_through"], s["follow_game"], s["controls"]) == (70, S.MIN_W, 250, True, False, False)


def test_url_and_rect_and_edge_command():
    assert S.strip_url("0.0.0.0", 8770) == "http://127.0.0.1:8770/strip"
    assert S.strip_url("::", 1) == "http://127.0.0.1:1/strip" and S.strip_url("::1", 2) == "http://[::1]:2/strip"
    assert S.strip_url("192.168.1.5", 8770) == "http://192.168.1.5:8770/strip"
    # the window's page: scaled to the window when the strip follows the game (unscaled when sized by hand), told
    # that it is in the strip window (it reports its controls), and without controls when they could not be clicked
    url = "http://127.0.0.1:8770/strip"
    assert S.window_url(url, S.strip_settings({})) == url + "?fit=1&win=1"
    assert S.window_url(url, S.strip_settings({"strip": {"follow_game": False}})) == url + "?win=1"
    assert S.window_url(url, S.strip_settings({"strip": {"controls": False}})) == url + "?fit=1&win=1&rail=0"
    assert S.window_url(url, S.strip_settings({"strip": {"click_through": True}})) == url + "?fit=1&win=1&rail=0"
    assert S.panel_base(url) == "http://127.0.0.1:8770" and S.panel_base("http://[::1]:2/strip") == "http://[::1]:2"
    assert S.physical_rect(S.strip_settings({}), MON_4K_175) == (112, 0, 980, 438)  # 560 x 250 logical at 175 %
    second = winutil.MonitorInfo(left=3840, top=-200, width=2560, height=1440, dpi=96)
    assert S.physical_rect(S.strip_settings({}), second) == (3904, -200, 560, 250)
    cmd = S.edge_command("msedge.exe", "http://127.0.0.1:8770/strip", S.PROFILE_DIR, S.strip_settings({}))
    assert cmd[:3] == ["msedge.exe", "--app=http://127.0.0.1:8770/strip", f"--user-data-dir={S.PROFILE_DIR}"]
    assert "--disable-features=msImplicitSignin" in cmd and "--disable-sync" in cmd and "--no-first-run" in cmd


def test_edge_is_started_with_a_temp_folder_inside_its_profile_that_is_emptied_first(tmp_path, monkeypatch):
    """Each start of the strip's Edge added a line to cv_debug.log in the user's temp folder (and a headless Edge on
    a new profile leaves an Importer_0_4 (N) folder there): what Edge leaves stays in the strip's own folder, and
    only what the last start left."""
    monkeypatch.setenv("TEMP", str(tmp_path / "user-temp"))
    monkeypatch.setenv("CLOUDPEAK_TEST_MARK", "kept")
    profile = tmp_path / "strip-profile"
    env = S.edge_env(profile)  # a profile that does not exist yet: made with its temp folder
    tmp = profile / S.TEMP_NAME
    assert env["TEMP"] == env["TMP"] == str(tmp) and tmp.is_dir() and env["CLOUDPEAK_TEST_MARK"] == "kept"
    (tmp / "Importer_0_4 (2)").mkdir()
    (tmp / "cv_debug.log").write_text("x", encoding="utf-8")
    (profile / "Local State").write_text("{}", encoding="utf-8")
    assert S.edge_env(profile)["TEMP"] == str(tmp) and list(tmp.iterdir()) == []  # the next start: emptied
    assert sorted(p.name for p in profile.iterdir()) == ["Local State", S.TEMP_NAME] and not (tmp_path / "user-temp").exists()


def test_edge_title_bar_and_borders_end_up_outside_the_host():
    # measured at 175 %: Edge's page sits 11 px in from the left, 51 down, 10 / 9 px from the right / bottom
    window, page = (94, -51, 1001, 498), (105, 0, 980, 438)
    assert S.child_rect(window, page, (980, 438)) == (-11, -51, 1001, 498)
    assert S.child_rect((0, 0, 1100, 600), (11, 51, 1079, 540), (980, 438)) == (-11, -51, 1001, 498)


def test_host_and_child_styles():
    style, ex = S.host_styles(False)
    assert style & S.WS_POPUP and not style & S.WS_CAPTION
    assert ex & S.WS_EX_TOPMOST and ex & S.WS_EX_TOOLWINDOW and ex & S.WS_EX_NOACTIVATE and not ex & S.WS_EX_TRANSPARENT
    assert S.host_styles(True)[1] & (S.WS_EX_LAYERED | S.WS_EX_TRANSPARENT) == S.WS_EX_LAYERED | S.WS_EX_TRANSPARENT
    edge_app_window = 0x16CF0000  # as Edge creates it (caption, thick frame, system menu, min / max boxes)
    child = S.child_style(edge_app_window)
    assert child & S.WS_CHILD and not child & (S.WS_CAPTION | S.WS_THICKFRAME | S.WS_POPUP | S.WS_SYSMENU)


def test_a_process_whose_parent_id_is_now_one_of_ours_is_not_taken_for_ours():
    """The parent id a process keeps is its parent's when it started; Windows gives a freed id to the next process, so
    a process of the player's whose parent ended can name an Edge of ours as its parent. Counted ours only when it
    started after that process (a run of 2026-11-28 took another program's window for ours by the parent id alone)."""
    # 100: our Edge (started at 50). 200 names 100 but started at 10 (its parent was an older process with that id),
    # 500 is its child; 300 and 400 are ours; 600's start is not known (not ours to open, or gone): not counted.
    parents = {100: 4, 200: 100, 300: 100, 400: 300, 500: 200, 600: 100, 700: 700}
    started = {100: 50, 200: 10, 300: 60, 400: 70, 500: 20, 600: None, 700: 1}
    assert S.descendants(100, parents, started.get) == {100, 300, 400}
    assert S.descendants(100, parents, lambda pid: 5) == {100, 200, 300, 400, 500, 600}  # started together: all are


@pytest.mark.skipif(sys.platform != "win32", reason="Toolhelp and process times")
def test_the_process_tree_holds_a_child_started_now_and_not_the_parent_of_its_root():
    import os
    import subprocess

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdin=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        tree = S.process_tree(os.getpid())
        assert child.pid in tree and os.getpid() in tree and os.getppid() not in tree
        assert S._created(child.pid) >= S._created(os.getpid()) > 0
    finally:
        child.kill()
        child.wait()


def test_the_strip_page_has_the_title_the_window_is_found_by():
    page = server.WEB_DIR / "strip.html"
    if not page.is_file():
        pytest.skip("cloudpeak/web/strip.html is not on this branch")
    assert f"<title>{S.STRIP_TITLE}</title>" in page.read_text(encoding="utf-8")


# ------------------------------------------------------------------ capture interplay


def _reader_regions() -> dict[str, tuple[float, float, float, float]]:
    """Every region a screen reader reads, as frame fractions (x0, y0, x1, y1)."""
    aug_half = (V.AUG_MAX_ICONS * V.AUG_PITCH_PX / 2 + V.AUG_EDGE_PX + 2) / 1920
    bench_bottom = V.BENCH_Y0 + (V.BENCH_SLOTS - 1) * V.BENCH_PITCH + V.BENCH_PX / V.REF_H
    shop = (P.SHOP_LEFT, 0.900, P.SHOP_LEFT + (P.SHOP_SLOTS - 1) * P.SHOP_STEP + 0.096, 0.995)
    return {
        "hud top": P.TOP_ROI, "hud bottom": P.BOTTOM_ROI, "hud right": P.RIGHT_ROI, "gold": P.GOLD_ROI,
        "gold coin": P.GOLD_COIN_WINDOW, "streak icon": P.STREAK_ICON, "streak": P.STREAK_ROI, "shop": shop,
        "offer ocr": tuple(DEFAULTS["ocr"]["roi"]), "marks": V.MARK_STRIP, "armory": V.ARMORY_ROI,
        "bench": (V.BENCH_X, V.BENCH_Y0, V.BENCH_X + V.BENCH_PX / 1920, bench_bottom),
        # the picked-augment reader crops from y = 0 only to keep frame rows; it reads AUG_BOX_ROWS
        "augment box": (V.AUG_CENTER[0] - aug_half, V.AUG_BOX_ROWS[0] / V.REF_H, V.AUG_CENTER[0] + aug_half, V.AUG_BOX_ROWS[1] / V.REF_H),
    }


def test_no_screen_reader_reads_inside_the_strip():
    sx0, sy0, sx1, sy1 = V.STRIP_RECT
    for name, (x0, y0, x1, y1) in _reader_regions().items():
        assert x1 <= sx0 or x0 >= sx1 or y1 <= sy0 or y0 >= sy1, name


def test_the_keep_out_zone_covers_the_default_strip():
    left, top, w, h = S.physical_rect(S.strip_settings({}), MON_4K_175)
    x0, y0, x1, y1 = left / 3840, top / 2160, (left + w) / 3840, (top + h) / 2160
    sx0, sy0, sx1, sy1 = V.STRIP_RECT
    assert sx0 <= x0 and sy0 <= y0 and x1 <= sx1 and y1 <= sy1


@pytest.mark.parametrize("dpi, expect", [
    (168, (112, 0, 980, 438)),  # 175 %: as measured
    (144, (112, 0, 840, 375)),  # 150 % (the game's monitor on 2026-11-26): was x 96, 16 px over the emote button
    (96, (112, 0, 560, 250)),  # 100 %: was x 64
])
def test_the_strip_on_a_4k_game_starts_right_of_the_emote_button_and_covers_no_reader(dpi, expect):
    mon = winutil.MonitorInfo(left=-3840, top=0, width=3840, height=2160, dpi=dpi)  # the game's monitor, left of the main one
    client = (-3840, 0, 3840, 2160)  # borderless: the game fills it
    rect = S.physical_rect(S.strip_settings({}), mon, client)
    assert (rect[0] + 3840, *rect[1:]) == expect
    x0, y0, x1, y1 = (rect[0] - client[0]) / 3840, rect[1] / 2160, (rect[0] - client[0] + rect[2]) / 3840, (rect[1] + rect[3]) / 2160
    sx0, sy0, sx1, sy1 = V.STRIP_RECT
    assert sx0 <= x0 and sy0 <= y0 and x1 <= sx1 and y1 <= sy1  # live logs no outside_keep_out for it
    for name, (rx0, ry0, rx1, ry1) in _reader_regions().items():
        assert rx1 <= x0 or rx0 >= x1 or ry1 <= y0 or ry0 >= y1, name


GAMES = ((1920, 1080), (2560, 1440), (3840, 2160))
SCALES = (100, 125, 150, 175, 200)


def _frame_box(rect, client):
    """A physical rect as fractions of the game's client area (x0, y0, x1, y1)."""
    return ((rect[0] - client[0]) / client[2], (rect[1] - client[1]) / client[3],
            (rect[0] - client[0] + rect[2]) / client[2], (rect[1] - client[1] + rect[3]) / client[3])


def _covered(box):
    x0, y0, x1, y1 = box
    return [name for name, (rx0, ry0, rx1, ry1) in _reader_regions().items() if not (rx1 <= x0 or rx0 >= x1 or ry1 <= y0 or ry0 >= y1)]


@pytest.mark.parametrize("size", GAMES)
@pytest.mark.parametrize("pct", SCALES)
def test_the_strip_follows_the_game_window_and_covers_no_reader_at_any_resolution_or_scale(size, pct):
    """1080p / 1440p / 4K at 100-200 %: the strip is the keep-out zone of the game's client area, the same
    physical rect at every display scaling, and the 560 x 250 design scaled to it fills it (within a design px)."""
    w, h = size
    mon = winutil.MonitorInfo(left=0, top=0, width=w, height=h, dpi=round(96 * pct / 100))
    client = (0, 0, w, h)  # borderless: the game fills its monitor
    rect = S.strip_rect(S.strip_settings({}), mon, client)
    assert rect == {1080: (56, 0, 490, 219), 1440: (75, 0, 653, 292), 2160: (112, 0, 980, 438)}[h]
    x0, y0, x1, y1 = _frame_box(rect, client)
    sx0, sy0, sx1, sy1 = V.STRIP_RECT
    assert sx0 <= x0 and sy0 <= y0 and x1 <= sx1 and y1 <= sy1  # live logs no outside_keep_out for it
    assert _covered((x0, y0, x1, y1)) == []
    k = min(rect[2] / 560, rect[3] / 250)  # strip.js stripScale, in physical px per design px
    assert rect[2] / k - 560 < 1 and rect[3] / k - 250 < 1


@pytest.mark.parametrize("size", GAMES)
@pytest.mark.parametrize("pct", SCALES)
def test_a_strip_sized_by_hand_covers_readers_on_most_screens(size, pct):
    """follow_game off (the behaviour until 2026-11-27): 64, 0, 560 x 250 logical px times the display scaling.
    It is inside the keep-out zone only on a 4K game up to 175 % and on 1440p at 100 %; everywhere else it hides
    the picked-augment box and the offer, mostly the stage too (the review's finding, computed here)."""
    w, h = size
    mon = winutil.MonitorInfo(left=0, top=0, width=w, height=h, dpi=round(96 * pct / 100))
    rect = S.strip_rect(S.strip_settings({"strip": {"follow_game": False}}), mon, (0, 0, w, h))
    assert rect == S.physical_rect(S.strip_settings({}), mon, (0, 0, w, h)) and rect[2:] == (round(5.6 * pct), round(2.5 * pct))
    clear = (h == 2160 and pct <= 175) or (h == 1440 and pct == 100)
    covered = _covered(_frame_box(rect, (0, 0, w, h)))
    assert (covered == []) == clear, covered
    if h == 1080:
        assert "augment box" in covered and "offer ocr" in covered and ("hud top" in covered) == (pct >= 125)


def test_the_strip_follows_a_windowed_game_and_a_second_monitor_and_fills_in_for_no_game():
    mon = winutil.MonitorInfo(left=-3840, top=0, width=3840, height=2160, dpi=144)  # the game's monitor, left of the main one
    assert S.strip_rect(S.strip_settings({}), mon, (-3840, 0, 3840, 2160)) == (-3728, 0, 980, 438)
    windowed = (-3000, 300, 1920, 1080)  # a 1080p window on it: the zone of the window, not of the monitor
    rect = S.strip_rect(S.strip_settings({}), mon, windowed)
    assert rect == (-2944, 300, 490, 219) and _covered(_frame_box(rect, windowed)) == []
    odd = (10, 20, 1707, 960)  # a size that is no multiple: every edge rounded inwards
    x0, y0, x1, y1 = _frame_box(S.game_rect(odd), odd)
    assert V.STRIP_RECT[0] <= x0 and x1 <= V.STRIP_RECT[2] and y1 <= V.STRIP_RECT[3] and _covered((x0, y0, x1, y1)) == []
    # no game window (`strip open` by hand, the demo): where it would be on a game filling the monitor
    assert S.strip_rect(S.strip_settings({}), mon, None) == (-3728, 0, 980, 438)
    assert S.strip_rect(S.strip_settings({}), mon, (0, 0, 0, 0)) == (-3728, 0, 980, 438)


def test_the_page_is_fitted_when_it_covers_the_host_within_two_pixels():
    """Chromium sizes its window in DIP: a page a pixel short (490 asked, 489 got, at 150 %) is asked a pixel
    bigger; one that covers the host and passes an edge by two pixels at most is fitted."""
    size = (490, 219)
    assert S.fit_step((11, 51), (543, 347), size, (0, 0)) == (0, 0)  # the first look: Edge's title bar and borders still inside
    assert S.fit_step((0, 0), (490, 219), size, (0, 0)) is None
    assert S.fit_step((0, 0), (489, 219), size, (0, 0)) == (1, 0)  # a pixel short: ask for 491
    assert S.fit_step((0, 0), (491, 219), size, (1, 0)) is None
    assert S.fit_step((0, 0), (490, 218), size, (0, 0)) == (0, 1)
    assert S.fit_step((-1, 0), (491, 219), size, (0, 0)) is None  # a pixel past the left edge too: clipped
    assert S.fit_step((0, 0), (495, 219), size, (2, 0)) == (1, 0)  # far too wide: ask for less
    assert S.fit_step((-1, 0), (490, 219), size, (0, 0)) == (1, 0)  # shifted left and now short on the right


def test_a_strip_configured_further_right_or_down_keeps_its_place():
    mon = winutil.MonitorInfo(left=0, top=0, width=3840, height=2160, dpi=144)
    settings = S.strip_settings({"strip": {"x": 300, "y": 40}})
    assert S.physical_rect(settings, mon, (0, 0, 3840, 2160))[:2] == (450, 60)
    windowed = (500, 300, 1920, 1080)  # a windowed game: the zone's corner on its client area
    assert S.physical_rect(S.strip_settings({}), mon, windowed)[:2] == (556, 300)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows window manager")
def test_visible_fraction_counts_the_strip_as_the_game(monkeypatch):
    game = winutil.WindowInfo(hwnd=1, pid=2, title="TFT", cls="UnrealWindow", left=0, top=0, width=3840, height=2160,
                              minimized=False, foreground=True)
    strip = 777
    # the strip covers the (1/6, 1/6) sample point (640, 360), like the default strip at 175 %
    monkeypatch.setattr(winutil._user32, "WindowFromPoint", lambda pt: strip if pt.x < 1085 and pt.y < 438 else 1)
    monkeypatch.setattr(winutil._user32, "GetAncestor", lambda hwnd, flag: hwnd)
    assert winutil.visible_fraction(game) == pytest.approx(8 / 9)
    winutil.add_overlay(strip)
    try:
        assert winutil.visible_fraction(game) == 1.0
    finally:
        winutil.remove_overlay(strip)
    assert strip not in winutil.overlays()


# ------------------------------------------------------------------ the controller (fake window: no Edge)


class FakeHost:
    """The host window as far as collapsing goes: the regions it was cut to (None = whole again)."""

    def __init__(self):
        self.regions = []

    def set_region(self, box):
        self.regions.append(box)


class FakeWindow:
    """No Edge and no window; collapsing is the real window's own code over a host that only records."""

    made: list["FakeWindow"] = []

    def __init__(self, url, settings, edge, profile):
        self.url, self.target, self.closed, self.kept = url, None, False, []
        self.up, self.pid, self.fitted, self.focus_returned, self.shown = True, 4242, True, False, True
        self.focus = {"before": "game", "taken": 0, "returned": 0, "failed": 0, "after": "game"}
        self.news = None
        self.game = None
        self.tab, self.away, self.on_click, self.on_key = None, False, None, None
        self.host = FakeHost()
        FakeWindow.made.append(self)

    def set_shown(self, on):
        self.shown = on

    set_collapsed, put_away = S.StripWindow.set_collapsed, S.StripWindow.put_away
    collapsed, covered = property(S.StripWindow.collapsed.fget), property(S.StripWindow.covered.fget)

    def open(self, target, stop, game=None):
        self.target, self.game, self.tab = target, game, None
        return None

    def focus_news(self):
        news, self.news = self.news, None
        return news

    def alive(self):
        return self.up and not self.closed

    def keep(self, target):
        self.kept.append(target)

    def close(self):
        self.closed = True


def _until(cond, timeout=3.0):
    t0 = time.monotonic()
    while not cond() and time.monotonic() - t0 < timeout:
        time.sleep(0.02)
    return cond()


def _opened(ctl, events):
    """Ask for the strip and wait until its open record is in ``events`` (kinds, or (kind, fields)): the window is
    wired to the controller and whatever comes next is in ``events`` after it. The fake window."""
    ctl.show(1)
    assert _until(lambda: any((e if isinstance(e, str) else e[0]) == "open" for e in events))
    win = FakeWindow.made[-1]
    assert ctl.window is win and win.on_click is not None and win.on_key is not None
    return win


def test_controller_opens_closes_latches_and_reopens_next_game(monkeypatch, tmp_path):
    FakeWindow.made = []
    monkeypatch.setattr(S, "StripWindow", FakeWindow)
    monkeypatch.setattr(S, "STEP_S", 0.02)
    monkeypatch.setattr(S.winutil, "monitor_info", lambda hwnd=None: MON_4K_175)
    monkeypatch.setattr(S.winutil, "client_rect", lambda hwnd=None: None)
    events = []
    ctl = S.StripController("http://127.0.0.1:1/strip", S.strip_settings({}), edge="msedge.exe", profile=tmp_path,
                            on_event=lambda kind, **f: events.append(kind))
    try:
        ctl.show(1)
        assert _until(lambda: ctl.window is not None) and FakeWindow.made[0].target == (112, 0, 980, 438)
        ctl.hide()
        assert _until(lambda: ctl.window is None) and FakeWindow.made[0].closed
        ctl.show(1)
        assert _until(lambda: ctl.window is not None) and len(FakeWindow.made) == 2
        FakeWindow.made[1].up = False  # closed from outside (`strip close`) or Edge died
        assert _until(lambda: "gone" in events) and ctl.window is None
        ctl.show(1)
        time.sleep(0.2)
        assert ctl.window is None and len(FakeWindow.made) == 2  # stays closed for this game
        ctl.new_game()
        ctl.show(1)
        assert _until(lambda: ctl.window is not None) and len(FakeWindow.made) == 3
        assert ctl.covering() == (112, 0, 980, 438)
        ctl.show(1, visible=False)  # the game minimized or covered: hidden, not closed
        assert _until(lambda: not FakeWindow.made[2].shown) and ctl.window is FakeWindow.made[2] and ctl.covering() is None
        ctl.show(1)
        assert _until(lambda: FakeWindow.made[2].shown) and len(FakeWindow.made) == 3 and "hidden" in events and "shown" in events
    finally:
        ctl.shutdown()
    assert FakeWindow.made[2].closed and events[-1] == "close"


def test_controller_logs_the_focus_at_the_open_and_when_the_strip_takes_it_later(monkeypatch, tmp_path):
    FakeWindow.made = []
    monkeypatch.setattr(S, "StripWindow", FakeWindow)
    monkeypatch.setattr(S, "STEP_S", 0.02)
    monkeypatch.setattr(S, "TOPMOST_EVERY_S", 0.05)
    monkeypatch.setattr(S.winutil, "monitor_info", lambda hwnd=None: MON_4K_175)
    monkeypatch.setattr(S.winutil, "client_rect", lambda hwnd=None: None)
    events = []
    ctl = S.StripController("u", S.strip_settings({}), edge="msedge.exe", profile=tmp_path,
                            on_event=lambda kind, **f: events.append((kind, f)))
    try:
        ctl.show(7)
        assert _until(lambda: any(k == "open" for k, _ in events))
        opened = next(f for k, f in events if k == "open")
        assert opened["focus"] == {"before": "game", "taken": 0, "returned": 0, "failed": 0, "after": "game"}
        assert FakeWindow.made[0].game == 7
        FakeWindow.made[0].news = {"before": "game", "taken": 1, "returned": 0, "failed": 1, "after": "game", "now": "strip"}
        assert _until(lambda: any(k == "focus" for k, _ in events))
        assert next(f for k, f in events if k == "focus")["focus"]["failed"] == 1
    finally:
        ctl.shutdown()


def test_a_game_under_1080_lines_only_makes_the_strip_smaller_and_the_open_record_says_so(monkeypatch, tmp_path):
    """The strip never leaves the keep-out zone, so there is no lower limit to its size: on a game smaller than
    1920 x 1080 its text is under 10.5 physical px. That is said, with the px, not prevented."""
    import re
    from pathlib import Path

    js = (Path(S.__file__).parent / "web" / "strip.js").read_text(encoding="utf-8")
    assert (S.DESIGN_W, S.DESIGN_H) == tuple(int(re.search(rf"const DESIGN_{d} = (\d+);", js).group(1)) for d in "WH")
    follow, by_hand = S.strip_settings({}), S.strip_settings({"strip": {"follow_game": False}})
    assert S.page_scale(S.game_rect((0, 0, 1920, 1080))) == 0.875  # 12 design px = 10.5 physical px: the reference
    for game in ((1920, 1080), (2560, 1440), (3840, 2160), (3440, 1440)):
        assert S.small_text(follow, S.game_rect((0, 0, *game))) is None, game
    small = {game: S.small_text(follow, S.game_rect((0, 0, *game))) for game in ((1600, 900), (1366, 768), (1280, 720), (1904, 1001))}
    assert small == {(1600, 900): 8.7, (1366, 768): 7.4, (1280, 720): 7.0, (1904, 1001): 9.7}  # the last: a 1080p game in a window
    assert S.small_text(by_hand, (0, 0, 200, 100)) is None and S.small_text(follow, None) is None  # placed by hand: not scaled
    FakeWindow.made = []
    monkeypatch.setattr(S, "StripWindow", FakeWindow)
    monkeypatch.setattr(S, "STEP_S", 0.02)
    laptop = winutil.MonitorInfo(left=0, top=0, width=1366, height=768, dpi=96)
    monkeypatch.setattr(S.winutil, "monitor_info", lambda hwnd=None: laptop if hwnd == 2 else MON_4K_175)
    monkeypatch.setattr(S.winutil, "client_rect", lambda hwnd=None: None)
    events = []
    ctl = S.StripController("http://127.0.0.1:1/strip", follow, edge="msedge.exe", profile=tmp_path,
                            on_event=lambda kind, **f: events.append((kind, f)))
    try:
        assert ctl.small_text() is None  # no strip up
        ctl.show(2)
        assert _until(lambda: any(k == "open" for k, _ in events))
        opened = events[-1][1]
        assert (opened["rect"], opened["scale"], opened["small_text_px"]) == ([40, 0, 348, 155], 0.62, 7.4) and ctl.small_text() == 7.4
        ctl.hide()
        assert _until(lambda: ctl.window is None) and ctl.small_text() is None
        ctl.show(1)  # a 4K game: the scale is in the record, nothing is small
        assert _until(lambda: [k for k, _ in events].count("open") == 2)
        assert events[-1][1]["scale"] == 1.75 and "small_text_px" not in events[-1][1] and ctl.small_text() is None
    finally:
        ctl.shutdown()


# ------------------------------------------------------------------ clicks: the window hands a point to the panel


HIDE_RECT = [0.9, 0.004, 0.9893, 0.124]  # where the strip page draws 收起 (fractions of the page)


def test_a_click_point_is_the_messages_two_signed_words_and_the_tab_is_the_controls_rect_in_px():
    assert S.click_point((40 << 16) | 900) == (900, 40)
    assert S.click_point(((-3 & 0xFFFF) << 16) | (-7 & 0xFFFF)) == (-7, -3)  # a point left of / above the window
    assert S.tab_px((980, 438), HIDE_RECT) == (882, 1, 970, 55)  # rounded outwards: the whole control shows
    assert S.tab_px((490, 219), HIDE_RECT) == (441, 0, 485, 28)
    assert S.tab_px((490, 219), [-0.1, 0, 1.2, 2]) == (0, 0, 490, 219)  # never beyond the window
    for bad in (None, [0.5, 0, 0.5, 1], [0.2, 0.3], "tab", [0, 0, "a", 1]):
        assert S.tab_px((490, 219), bad) is None, bad


class FakePanel:
    """The panel's answers to the strip window (POST /api/strip/click and /act), and what it was asked."""

    def __init__(self):
        self.asked, self.collapsed = [], False

    def __call__(self, what, body):
        self.asked.append((what, body))
        if what == "act":
            self.collapsed = body["action"] == "hide"
            return {"ok": True, "action": body["action"], "collapsed": self.collapsed, "tab": HIDE_RECT}
        x, y = body["x"], body["y"]
        if HIDE_RECT[0] <= x < HIDE_RECT[2] and HIDE_RECT[1] <= y < HIDE_RECT[3]:
            self.collapsed = not self.collapsed
            return {"control": "show" if not self.collapsed else "hide", "rect": HIDE_RECT, "ok": True, "collapsed": self.collapsed,
                    "tab": HIDE_RECT, "key": None, "name": None, "error": None}
        if y < 0.124 and 0.78 <= x < 0.89:
            return {"control": "next", "rect": [0.78, 0.004, 0.89, 0.124], "ok": True, "action": "next", "key": "blitz:b", "name": "乙阵", "error": None}
        return {"control": None, "ok": False}


def test_a_click_on_the_strip_goes_to_the_panel_as_a_point_and_hide_cuts_the_window_to_its_tab(monkeypatch, tmp_path):
    FakeWindow.made = []
    monkeypatch.setattr(S, "StripWindow", FakeWindow)
    monkeypatch.setattr(S, "STEP_S", 0.02)
    monkeypatch.setattr(S.winutil, "monitor_info", lambda hwnd=None: MON_4K_175)
    monkeypatch.setattr(S.winutil, "client_rect", lambda hwnd=None: None)
    events, panel = [], FakePanel()
    ctl = S.StripController("http://127.0.0.1:1/strip", S.strip_settings({}), edge="msedge.exe", profile=tmp_path,
                            on_event=lambda kind, **f: events.append((kind, f)), panel=panel)
    try:
        win = _opened(ctl, events)
        assert _until(lambda: ("act", {"action": "show"}) in panel.asked)  # a new strip window is whole
        assert ctl.covering() == (112, 0, 980, 438)
        win.on_click(0.83, 0.06)  # as the host's window procedure calls it, on its own thread
        assert _until(lambda: any(k == "click" for k, _ in events))
        assert panel.asked[-1] == ("click", {"x": 0.83, "y": 0.06})
        assert events[-1] == ("click", {"control": "next", "ok": True, "key": "blitz:b", "name": "乙阵"})
        win.on_click(0.4, 0.5)  # on the advice: asked, nothing done, nothing logged
        assert _until(lambda: panel.asked[-1] == ("click", {"x": 0.4, "y": 0.5})) and len([e for e in events if e[0] == "click"]) == 1
        win.on_click(0.95, 0.06)  # 收起
        assert _until(lambda: events[-1] == ("click", {"control": "hide", "ok": True, "collapsed": True}))
        assert win.tab == tuple(HIDE_RECT) and ctl.covering() == (112 + 882, 1, 88, 54)  # only the tab is blanked in the frames
        assert win.host.regions == [(882, 1, 970, 55)]  # the window is cut to the control, not to the page
        win.on_click(0.95, 0.06)  # the tab: 展开
        assert _until(lambda: events[-1] == ("click", {"control": "show", "ok": True, "collapsed": False}))
        assert win.tab is None and ctl.covering() == (112, 0, 980, 438) and win.host.regions[-1] is None
        gone = FakeWindow("u", {}, "e", tmp_path)  # a click queued for a window that is no longer the strip
        ctl._clicked(gone, 0.95, 0.06)
        time.sleep(0.15)
        assert win.tab is None and panel.asked[-1] == ("click", {"x": 0.95, "y": 0.06}) and len(panel.asked) == 5
    finally:
        ctl.shutdown()


def test_a_panel_that_does_not_answer_drops_the_click_and_those_queued_behind_it_and_the_strip_goes_on(monkeypatch, tmp_path):
    """The controller thread waits for the panel's answer (PANEL_TIMEOUT_S at most) and keeps the strip on top in
    between: three clicks on a panel that is down are one wait, not three."""
    import re
    import threading
    from pathlib import Path

    FakeWindow.made = []
    monkeypatch.setattr(S, "StripWindow", FakeWindow)
    monkeypatch.setattr(S, "STEP_S", 0.02)
    monkeypatch.setattr(S.winutil, "monitor_info", lambda hwnd=None: MON_4K_175)
    monkeypatch.setattr(S.winutil, "client_rect", lambda hwnd=None: None)
    events, asked, gate, mode = [], [], threading.Event(), ["silent"]

    def panel(what, body):
        if what != "click":
            return None
        asked.append((body["x"], body["y"]))
        gate.wait(3.0)  # the panel hangs: what is clicked meanwhile queues up behind this one
        if mode[0] == "down":
            raise OSError("down")
        return {"control": "next", "ok": True, "key": "blitz:b", "name": "乙阵"} if mode[0] == "up" else None

    ctl = S.StripController("not a url", S.strip_settings({}), edge="msedge.exe", profile=tmp_path,
                            on_event=lambda kind, **f: events.append((kind, f)), panel=panel)
    try:
        win = _opened(ctl, events)
        for mode[0], said in (("silent", ("unanswered", {"what": "click", "dropped": 2})),
                              ("down", ("error", {"error": "OSError('down')", "what": "click", "dropped": 2}))):
            gate.clear()
            n = len(asked)
            win.on_click(0.83, 0.06)
            assert _until(lambda: len(asked) == n + 1)  # the first is with the panel
            win.on_click(0.84, 0.06)
            win.on_click(0.85, 0.06)
            gate.set()
            assert _until(lambda: events[-1] == said), events[-1]
            time.sleep(0.15)
            assert len(asked) == n + 1 and not ctl._clicks  # the two behind it were never sent
        assert ctl.window is win and win.tab is None and not any(k == "click" for k, _ in events)
        mode[0] = "up"  # the panel is back: the next click is done
        win.on_click(0.83, 0.06)
        assert _until(lambda: events[-1] == ("click", {"control": "next", "ok": True, "key": "blitz:b", "name": "乙阵"}))
        assert ctl._post("click", {"x": 0.5, "y": 0.5}) is None  # the real sender on an address that is none: no answer, no error
    finally:
        gate.set()
        ctl.shutdown()
    # where the two waits come from: one unanswered click costs less than one beat of keeping the strip on top, and
    # the page reports its controls as often as the state stream pings
    assert S.PANEL_TIMEOUT_S < S.TOPMOST_EVERY_S
    js = (Path(S.__file__).parent / "web" / "strip.js").read_text(encoding="utf-8")
    assert int(re.search(r"const REPORT_EVERY_MS = (\d+);", js).group(1)) == server.PING_S * 1000


@pytest.mark.skipif(sys.platform != "win32", reason="Windows window manager")
def test_the_host_window_hears_a_left_click_without_being_activated_and_can_be_cut_to_a_tab():
    """A real host window of ours, never shown: its window procedure is called the way the system calls it for
    a click (no input is sent, nothing is posted to another window). It answers MA_NOACTIVATE, passes the
    click's point on, and its region can be cut down and restored."""
    clicks = []
    fg = int(S._u.GetForegroundWindow() or 0)
    host = S._Host((40, 40, 300, 120), False, on_click=lambda x, y: clicks.append((x, y)))
    try:
        style, ex = S.window_styles(host.hwnd)
        assert ex & S.WS_EX_NOACTIVATE and ex & S.WS_EX_TOPMOST and ex & S.WS_EX_TOOLWINDOW and not S._u.IsWindowVisible(host.hwnd)
        assert S._host_proc(host.hwnd, S._WM_MOUSEACTIVATE, 0, 0) == S._MA_NOACTIVATE
        assert S._host_proc(host.hwnd, S._WM_LBUTTONDOWN, 1, (17 << 16) | 250) == 0 and clicks == [(250, 17)]
        # a mouse move is the host's own (Edge's window is disabled) and goes nowhere: the page has no hover, so its
        # tooltips (the collapsed 展开's list of missing readings) never show in the strip window
        assert S._host_proc(host.hwnd, 0x0200, 0, (17 << 16) | 250) == 0 and clicks == [(250, 17)]  # WM_MOUSEMOVE
        host.on_click = lambda x, y: 1 / 0  # a failing listener never escapes the window procedure
        assert S._host_proc(host.hwnd, S._WM_LBUTTONDOWN, 1, 0) == 0
        host.set_region((200, 0, 260, 30))
        box = wt_rect()
        assert S._u.GetWindowRgnBox(host.hwnd, box) in (2, 3) and (box.left, box.top, box.right, box.bottom) == (200, 0, 260, 30)
        host.set_region(None)
        assert S._u.GetWindowRgnBox(host.hwnd, box) == 0  # no region: the window is whole
        assert int(S._u.GetForegroundWindow() or 0) == fg
    finally:
        host.close()
    assert host.hwnd not in S._hosts


def wt_rect():
    import ctypes
    import ctypes.wintypes as wt

    S._u.GetWindowRgnBox.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    S._u.IsWindowEnabled.argtypes = [wt.HWND]
    return wt.RECT()


class FakeEdge:
    """msedge.exe as far as StripWindow goes (subprocess.Popen): a process that runs until it is waited for."""

    started: list[list[str]] = []
    env: dict[str, str] | None = None  # the environment of the last one started

    def __init__(self, cmd, **kwargs):
        self.pid, self.returncode = 4242, None
        FakeEdge.started.append(list(cmd))
        FakeEdge.env = kwargs.get("env")

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = 0
        return 0


class FakeJob:
    def assign(self, pid):
        return True

    def close(self, terminate):
        pass


@pytest.mark.skipif(sys.platform != "win32", reason="Windows window manager")
def test_the_real_strip_window_hands_a_click_on_as_fractions_of_the_page_and_collapses_to_the_tab(monkeypatch, tmp_path):
    """StripWindow.open() itself - the real host window, its window procedure, the adoption and the fit - with a
    window of ours standing in for Edge's (no Edge is started) and ShowWindow switched off (nothing shows on the
    screen). What the controller tests' fake window cannot see: the host is made with the window's own click and
    hotkey listeners, a click's px become fractions of the page (x by its width, y by its height), 收起 cuts the
    host to the control and not to the page, and a strip put away has an empty region."""
    import json
    import threading

    box = wt_rect()
    shows, taken = [], {}
    monkeypatch.setattr(S._u, "ShowWindow", lambda hwnd, cmd: shows.append((int(hwnd or 0), cmd)) or 0)
    monkeypatch.setattr(S._u, "RegisterHotKey", lambda hwnd, n, mods, vk: taken.setdefault(n, (mods, vk)) and 1)
    monkeypatch.setattr(S._u, "UnregisterHotKey", lambda hwnd, n: taken.pop(n, None) is not None)
    edge = S._Host((0, 0, 200, 100), False)  # stands in for Edge's top-level window: the whole of it is "the page"
    monkeypatch.setattr(S.subprocess, "Popen", FakeEdge)
    monkeypatch.setattr(S, "_Job", FakeJob)
    monkeypatch.setattr(S, "process_tree", lambda pid: {pid})
    monkeypatch.setattr(S, "find_strip_window", lambda pids: edge.hwnd)
    monkeypatch.setattr(S, "FOCUS_WATCH_S", 0.0)
    FakeEdge.started = []
    settings = S.strip_settings({"strip": {"hotkeys": {"enabled": True}}})
    win = S.StripWindow(S.window_url("http://127.0.0.1:1/strip", settings), settings, "msedge.exe", tmp_path)
    (tmp_path / S.TEMP_NAME / "Importer_0_4").mkdir(parents=True)  # what the start before left in Edge's temp folder
    clicks, keys = [], []
    win.on_click = lambda x, y: clicks.append((x, y))  # as the controller sets them
    win.on_key = keys.append
    target = (40, 60, 300, 120)  # wider than high: x and y are told apart
    try:
        assert win.open(target, threading.Event()) is None
        host = win.host.hwnd
        assert FakeEdge.started[0][1] == "--app=http://127.0.0.1:1/strip?fit=1&win=1"
        # Edge's temp folder is in its profile folder, not the user's, and starts empty
        assert FakeEdge.env["TEMP"] == FakeEdge.env["TMP"] == str(tmp_path / S.TEMP_NAME) and list((tmp_path / S.TEMP_NAME).iterdir()) == []
        assert not S._u.IsWindowVisible(host) and (host, S._SW_SHOWNA) in shows  # asked to show, without activating
        style, ex = S.window_styles(host)
        assert ex & S.WS_EX_NOACTIVATE and ex & S.WS_EX_TOPMOST and ex & S.WS_EX_TOOLWINDOW
        # Edge's window is a disabled child that covers the host exactly: the page fills the strip
        assert S._u.GetParent(edge.hwnd) == host and not S._u.IsWindowEnabled(edge.hwnd) and S.window_styles(edge.hwnd)[0] & S.WS_CHILD
        assert win.fitted and S.window_rect(host) == target and S.window_rect(edge.hwnd) == target
        assert json.loads((tmp_path / S.STATE_NAME).read_text(encoding="utf-8")) == {"pid": 4242, "hwnd": edge.hwnd, "host": host}
        # a click, as the system delivers it to the host: the middle of the px, as fractions of the page
        assert S._host_proc(host, S._WM_MOUSEACTIVATE, 0, 0) == S._MA_NOACTIVATE
        assert S._host_proc(host, S._WM_LBUTTONDOWN, 1, (17 << 16) | 250) == 0
        assert clicks == [(pytest.approx(250.5 / 300), pytest.approx(17.5 / 120))]
        S._host_proc(host, S._WM_LBUTTONDOWN, 1, (119 << 16) | 299)  # the last px of the page
        assert clicks[-1] == (pytest.approx(299.5 / 300), pytest.approx(119.5 / 120))
        # a hotkey (the system's table is replaced above): the action by its id
        assert win.hotkeys_state == {"on": ["hide", "lock", "next"], "failed": []} and len(taken) == 3
        S._host_proc(host, S._WM_HOTKEY, 2, 0)
        assert keys == ["next"]
        # 收起: the host is cut to the control's rect
        assert win.set_collapsed(HIDE_RECT) and win.collapsed and S.tab_px((300, 120), HIDE_RECT) == (270, 0, 297, 15)
        assert S._u.GetWindowRgnBox(host, box) in (2, 3) and (box.left, box.top, box.right, box.bottom) == (270, 0, 297, 15)
        assert win.covered == (40 + 270, 60, 27, 15)
        # the game window changed size while collapsed: the same control of the page at the new size, and a
        # click is a fraction of the new size
        bigger = (40, 60, 600, 240)
        win.keep(bigger)
        assert win.fitted and S.window_rect(host) == bigger and S.window_rect(edge.hwnd) == bigger
        assert S._u.GetWindowRgnBox(host, box) in (2, 3) and (box.left, box.top, box.right, box.bottom) == (540, 0, 594, 30)
        S._host_proc(host, S._WM_LBUTTONDOWN, 1, (100 << 16) | 500)
        assert clicks[-1] == (pytest.approx(500.5 / 600), pytest.approx(100.5 / 240))
        # 展开: no region; a tab that is no rect leaves the strip whole
        assert win.set_collapsed(None) and not win.collapsed and S._u.GetWindowRgnBox(host, box) == 0
        assert not win.set_collapsed([0.5, 0, 0.5, 1]) and not win.collapsed and S._u.GetWindowRgnBox(host, box) == 0
        # put away (the hide hotkey of a strip without controls): an empty region, nothing covered
        win.put_away()
        assert win.collapsed and win.covered is None and S._u.GetWindowRgnBox(host, box) == 1  # NULLREGION
        assert win.set_collapsed(None) and win.covered == bigger and S._u.GetWindowRgnBox(host, box) == 0
        assert win.alive() and int(S._u.GetForegroundWindow() or 0) not in (host, edge.hwnd)
    finally:
        win.close()
        edge.close()
    assert not win.alive() and not S._u.IsWindow(edge.hwnd) and not (tmp_path / S.STATE_NAME).exists() and taken == {}
    assert host not in S._hosts and host not in winutil.overlays()


# ------------------------------------------------------------------ hotkeys (off by default)


def test_hotkeys_are_off_by_default_and_a_key_is_modifiers_plus_one_key():
    assert DEFAULTS["strip"]["hotkeys"]["enabled"] is False and S.strip_settings({})["hotkeys"] == {}
    ctrl_alt = S.HOTKEY_MODS["ctrl"] | S.HOTKEY_MODS["alt"]
    assert S.parse_hotkey("ctrl+alt+l") == (ctrl_alt, 0x4C) and S.parse_hotkey(" Ctrl + ALT + L ") == (ctrl_alt, 0x4C)
    assert S.parse_hotkey("alt+shift+f9") == (S.HOTKEY_MODS["alt"] | S.HOTKEY_MODS["shift"], 0x78)
    assert S.parse_hotkey("f8") == (0, 0x77) and S.parse_hotkey("shift+f8") == (S.HOTKEY_MODS["shift"], 0x77)  # a function key alone is one
    assert S.parse_hotkey("alt+3") == (S.HOTKEY_MODS["alt"], 0x33) and S.parse_hotkey("control+pageup") == (S.HOTKEY_MODS["ctrl"], 0x21)
    # not hotkeys: a bare letter (the game's own keys), shift + a letter (typing), two keys, no key, an unknown one
    for bad in ("d", "shift+d", "ctrl+a+b", "ctrl+alt", "", None, "ctrl+alt+", "ctrl+mouse1", 7):
        assert S.parse_hotkey(bad) is None, bad
    on = S.strip_settings({"strip": {"hotkeys": {"enabled": True}}})  # the defaults: the actions' initials on ctrl+alt
    assert on["hotkeys"] == {"lock": (ctrl_alt, 0x4C), "next": (ctrl_alt, 0x4E), "hide": (ctrl_alt, 0x48)} and on["hotkeys_bad"] == []
    mixed = S.strip_settings({"strip": {"hotkeys": {"enabled": True, "lock": "f9", "next": "x", "hide": ""}}})
    assert mixed["hotkeys"] == {"lock": (0, 0x78)} and mixed["hotkeys_bad"] == ["next"]  # "" = no key for that action
    twice = S.strip_settings({"strip": {"hotkeys": {"enabled": True, "lock": "f9", "next": "F9"}}})
    assert list(twice["hotkeys"]) == ["lock", "hide"] and twice["hotkeys_bad"] == ["next"]  # one key cannot do two things


def test_a_combination_that_belongs_to_windows_or_to_every_program_is_not_given_to_the_strip():
    """A registered hotkey is taken from every program while the strip shows: ctrl+c in config.yaml would switch
    copying off everywhere. Such a key is refused and its action named as failed, like a key that is none."""
    for bad in ("alt+f4", "alt+tab", "alt+shift+tab", "alt+space", "ctrl+alt+delete", "ctrl+alt+tab", "win+l", "win+shift+f9", "ctrl+win+d",
                "ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z", "ctrl+shift+z", "ctrl+y", "ctrl+a", "ctrl+s", "Control + C"):
        assert S.parse_hotkey(bad) is None, bad
    ctrl, alt, shift = (S.HOTKEY_MODS[m] for m in ("ctrl", "alt", "shift"))
    # the same keys in combinations nothing is known to own stay available
    assert S.parse_hotkey("ctrl+alt+c") == (ctrl | alt, 0x43) and S.parse_hotkey("ctrl+shift+l") == (ctrl | shift, 0x4C)
    assert S.parse_hotkey("alt+f5") == (alt, 0x74) and S.parse_hotkey("ctrl+tab") == (ctrl, 0x09) and S.parse_hotkey("ctrl+f4") == (ctrl, 0x73)
    s = S.strip_settings({"strip": {"hotkeys": {"enabled": True, "lock": "alt+f4", "next": "ctrl+c", "hide": "win+h"}}})
    assert s["hotkeys"] == {} and s["hotkeys_bad"] == ["lock", "next", "hide"]
    # the defaults are none of them
    assert S.strip_settings({"strip": {"hotkeys": {"enabled": True}}})["hotkeys_bad"] == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows window manager")
def test_the_host_registers_its_hotkeys_while_it_shows_and_names_the_one_it_could_not_get(monkeypatch):
    """A real host window, never shown, with the system's hotkey table replaced (no hotkey is really taken)."""
    taken, held = {}, {(0x3, 0x4E)}  # another program holds ctrl+alt+n

    def register(hwnd, n, mods, vk):
        if (mods & ~S._MOD_NOREPEAT, vk) in held:
            return 0
        taken[n] = (mods, vk)
        return 1

    monkeypatch.setattr(S._u, "RegisterHotKey", register)
    monkeypatch.setattr(S._u, "UnregisterHotKey", lambda hwnd, n: taken.pop(n, None) is not None)
    keys = S.strip_settings({"strip": {"hotkeys": {"enabled": True}}})["hotkeys"]
    heard = []
    host = S._Host((40, 40, 300, 120), False, hotkeys=keys, on_hotkey=heard.append)
    try:
        assert host.keys_on == {"lock", "hide"} and host.keys_failed == ["next"]
        assert taken == {1: (0x3 | S._MOD_NOREPEAT, 0x4C), 3: (0x3 | S._MOD_NOREPEAT, 0x48)}  # a held key fires once
        assert S._host_proc(host.hwnd, S._WM_HOTKEY, 3, 0) == 0 and S._host_proc(host.hwnd, S._WM_HOTKEY, 1, 0) == 0
        S._host_proc(host.hwnd, S._WM_HOTKEY, 9, 0)  # not one of ours
        assert heard == ["hide", "lock"]
        S._host_proc(host.hwnd, S._WM_APP_KEYS, 0, 0)  # the strip steps aside with the game: the keys are given back
        assert taken == {} and host.keys_on == set()
        held.clear()
        S._host_proc(host.hwnd, S._WM_APP_KEYS, 1, 0)  # shown again: all three now
        assert host.keys_on == {"lock", "next", "hide"} and host.keys_failed == [] and len(taken) == 3
    finally:
        host.close()
    assert taken == {}  # given back when the window goes


def test_a_hotkey_does_what_the_control_does_through_the_panel(monkeypatch, tmp_path):
    FakeWindow.made = []
    monkeypatch.setattr(S, "StripWindow", FakeWindow)
    monkeypatch.setattr(S, "STEP_S", 0.02)
    monkeypatch.setattr(S.winutil, "monitor_info", lambda hwnd=None: MON_4K_175)
    monkeypatch.setattr(S.winutil, "client_rect", lambda hwnd=None: None)
    events, asked = [], []

    def panel(what, body):
        asked.append((what, body))
        action = body.get("action")
        if action in ("hide", "show"):
            return {"ok": True, "action": action, "collapsed": action == "hide", "tab": HIDE_RECT, "key": None, "name": None, "error": None}
        if action == "lock_toggle":
            return {"ok": True, "action": "lock", "key": "blitz:a", "name": "甲阵", "error": None}
        return {"ok": False, "action": action, "key": None, "name": None, "error": "没有备选阵容"}

    ctl = S.StripController("http://127.0.0.1:1/strip", S.strip_settings({"strip": {"hotkeys": {"enabled": True}}}), edge="msedge.exe",
                            profile=tmp_path, on_event=lambda kind, **f: events.append((kind, f)), panel=panel)
    try:
        win = _opened(ctl, events)
        win.on_key("lock")  # as the host's window procedure calls it for WM_HOTKEY
        assert _until(lambda: events[-1] == ("hotkey", {"control": "lock", "ok": True, "key": "blitz:a", "name": "甲阵"}))
        assert ("act", {"action": "lock_toggle"}) in asked
        win.on_key("next")
        assert _until(lambda: events[-1] == ("hotkey", {"control": "next", "ok": False, "error": "没有备选阵容"}))
        win.on_key("hide")
        assert _until(lambda: events[-1] == ("hotkey", {"control": "hide", "ok": True, "collapsed": True})) and win.tab == tuple(HIDE_RECT)
        win.on_key("hide")  # the same key shows it again
        assert _until(lambda: events[-1] == ("hotkey", {"control": "show", "ok": True, "collapsed": False})) and win.tab is None
        assert [b["action"] for w, b in asked if w == "act"][-4:] == ["lock_toggle", "next", "hide", "show"]
    finally:
        ctl.shutdown()


def _strip_panel(tmp_path):
    """The panel's own strip code (cloudpeak.stripctl) as the controller's ``panel``, without HTTP."""
    from cloudpeak.stripctl import StripControls

    plan = PlanStore(tmp_path / "plan.json", "19")
    controls = StripControls(lambda: {"target": None}, plan, plan.set)
    return controls, lambda what, body: controls.click(body["x"], body["y"]) if what == "click" else controls.act(body["action"])


@pytest.mark.parametrize("off", ({"controls": False}, {"click_through": True}))
def test_the_hide_hotkey_of_a_strip_without_controls_puts_all_of_it_away_and_brings_it_back(monkeypatch, tmp_path, off):
    """strip.controls off (or click_through) with the hotkeys on: the page draws no 收起, so there is no tab to
    collapse to. The key takes the whole strip off the screen and the same key brings it back; the panel and the
    window agree at every press (the window used to stay whole while the panel said collapsed, for good)."""
    FakeWindow.made = []
    monkeypatch.setattr(S, "StripWindow", FakeWindow)
    monkeypatch.setattr(S, "STEP_S", 0.02)
    monkeypatch.setattr(S.winutil, "monitor_info", lambda hwnd=None: MON_4K_175)
    monkeypatch.setattr(S.winutil, "client_rect", lambda hwnd=None: None)
    controls, panel = _strip_panel(tmp_path)
    settings = S.strip_settings({"strip": {**off, "hotkeys": {"enabled": True}}})
    assert not S.has_rail(settings) and S.window_url("u", settings).endswith("&rail=0")
    events = []
    ctl = S.StripController("http://127.0.0.1:1/strip", settings, edge="msedge.exe", profile=tmp_path,
                            on_event=lambda kind, **f: events.append((kind, f)), panel=panel)
    try:
        win = _opened(ctl, events)
        controls.report([])  # the page without a rail reports no control
        for press in range(2):
            win.on_key("hide")
            assert _until(lambda: events[-1] == ("hotkey", {"control": "hide", "ok": True, "collapsed": True}))
            assert win.away and win.collapsed and win.host.regions[-1] == S.NO_REGION and controls.ui()[1] == {"collapsed": True}
            assert ctl.covering() is None  # nothing of the strip is in the grab: no rect is blanked
            win.on_key("hide")  # the same key again
            assert _until(lambda: events[-1] == ("hotkey", {"control": "show", "ok": True, "collapsed": False}))
            assert not win.away and not win.collapsed and win.host.regions[-1] is None and controls.ui()[1] == {"collapsed": False}
            assert ctl.covering() == (112, 0, 980, 438)
    finally:
        ctl.shutdown()


def test_the_hide_hotkey_before_the_page_said_where_its_control_is_does_nothing_and_says_so(monkeypatch, tmp_path):
    """A strip with controls whose page has not reported them yet (a window's first moment): the press is not
    done - the window stays whole and the panel is told so - and the next press, after the report, collapses."""
    FakeWindow.made = []
    monkeypatch.setattr(S, "StripWindow", FakeWindow)
    monkeypatch.setattr(S, "STEP_S", 0.02)
    monkeypatch.setattr(S.winutil, "monitor_info", lambda hwnd=None: MON_4K_175)
    monkeypatch.setattr(S.winutil, "client_rect", lambda hwnd=None: None)
    controls, panel = _strip_panel(tmp_path)
    events = []
    ctl = S.StripController("http://127.0.0.1:1/strip", S.strip_settings({"strip": {"hotkeys": {"enabled": True}}}), edge="msedge.exe",
                            profile=tmp_path, on_event=lambda kind, **f: events.append((kind, f)), panel=panel)
    try:
        win = _opened(ctl, events)
        win.on_key("hide")
        assert _until(lambda: events[-1][0] == "hotkey")
        assert events[-1] == ("hotkey", {"control": "hide", "ok": False, "error": "页面还没报告「收起」按钮的位置，稍后再按一次", "collapsed": False})
        assert not win.collapsed and win.host.regions == [] and ctl.covering() == (112, 0, 980, 438)
        assert controls.ui()[1] == {"collapsed": False}  # the panel was told: the page does not relabel its control
        controls.report([{"id": "hide", "rect": HIDE_RECT}])
        win.on_key("hide")
        assert _until(lambda: events[-1] == ("hotkey", {"control": "hide", "ok": True, "collapsed": True}))
        assert win.tab == tuple(HIDE_RECT) and not win.away and win.host.regions == [(882, 1, 970, 55)] and controls.ui()[1] == {"collapsed": True}
    finally:
        ctl.shutdown()


class _FocusUser32:
    """GetForegroundWindow / SetForegroundWindow / IsWindow over a fake foreground window."""

    def __init__(self, fg, allow=True):
        self.fg, self.allow, self.calls = fg, allow, []

    def GetForegroundWindow(self):
        return self.fg

    def SetForegroundWindow(self, hwnd):
        self.calls.append(hwnd)
        if self.allow:
            self.fg = hwnd
        return int(self.allow)

    def IsWindow(self, hwnd):
        return True


def test_the_strip_counts_taking_the_focus_handing_it_back_and_failing_to(monkeypatch, tmp_path):
    win = S.StripWindow("u", S.strip_settings({}), "msedge.exe", tmp_path)
    win.hwnd, win.before, win.game = 300, 5, 5
    fake = _FocusUser32(fg=5)
    monkeypatch.setattr(S, "_u", fake)
    win.return_focus()  # the game has it: nothing taken
    assert win.focus["taken"] == 0 and fake.calls == [] and win.focus_news() is None
    fake.fg = 300  # Edge activated its window
    win.return_focus()
    assert win.focus == {"before": None, "taken": 1, "returned": 1, "failed": 0, "after": None} and fake.fg == 5
    assert win.focus_returned and win.focus_news()["now"] == "game"
    fake.fg, fake.allow = 300, False  # a background process may not hand it back: the game is left without it
    for _ in range(3):
        win.return_focus()
    assert (win.focus["taken"], win.focus["returned"], win.focus["failed"]) == (2, 1, 1)
    assert win.focus_news()["now"] == "strip" and win.focus_news() is None


def test_controller_without_edge_does_nothing_and_says_why(monkeypatch, tmp_path):
    monkeypatch.setattr(S, "StripWindow", FakeWindow)
    monkeypatch.setattr(S, "STEP_S", 0.02)
    events = []
    ctl = S.StripController("u", S.strip_settings({}), edge="", profile=tmp_path, on_event=lambda kind, **f: events.append(f))
    try:
        FakeWindow.made = []
        ctl.show(None)
        assert _until(lambda: ctl.last_error is not None)
        assert FakeWindow.made == [] and "Edge" in ctl.last_error
    finally:
        ctl.shutdown()


# ------------------------------------------------------------------ live's hooks


class FakeStrip:
    def __init__(self, rect=None):
        self.calls = []
        self.on_event = None
        self.rect = rect
        self.small = None

    def show(self, hwnd=None, visible=True):
        self.calls.append(("show", hwnd) if visible else ("show hidden", hwnd))

    def covering(self):
        return self.rect

    def small_text(self):
        return self.small

    def hide(self):
        self.calls.append(("hide",))

    def new_game(self):
        self.calls.append(("new_game",))

    def shutdown(self):
        self.calls.append(("shutdown",))


def _live(tmp_path, strip):
    from cloudpeak.clientlog import ClientLog
    from cloudpeak.live import Timeline
    from cloudpeak.models import SetData, Sheets

    from test_games_live import FakeGames, FakeOcr

    return LiveMonitor(copy.deepcopy(DEFAULTS), Hub(), SetData(set_key="19"), lambda: Sheets(set_key="19"),
                       PlanStore(tmp_path / "plan.json", "19"), ocr=FakeOcr([]), timeline=Timeline(enabled=True, root=tmp_path),
                       games=FakeGames(out_dir=tmp_path), stats_path=tmp_path / "stats.db",
                       clientlog=ClientLog(tmp_path / "TFT.log"), strip=strip)


def test_live_shows_the_strip_in_a_game_and_hides_it_after_it(tmp_path):
    strip = FakeStrip()
    mon = _live(tmp_path, strip)
    assert strip.on_event is not None  # its events go to the timeline
    game = winutil.WindowInfo(hwnd=5, pid=6, title="TFT", cls="UnrealWindow", left=0, top=0, width=3840, height=2160,
                              minimized=False, foreground=True)
    mon._strip_step(now=100.0)
    assert strip.calls[-1] == ("hide",)  # no game
    mon.match = MatchState(game_id=9, in_game=True, log_available=True)
    mon._match_content = {"me": {"health": 40, "alive": True}}
    mon._strip_step(now=101.0)
    assert strip.calls[-1] == ("hide",)  # a game, but no game window
    mon._game_win = game
    mon._strip_step(now=102.0)
    assert strip.calls[-1] == ("show", 5)
    mon._match_content = {"me": {"health": 0, "alive": False}}  # out
    mon._strip_step(now=110.0)
    assert strip.calls[-1] == ("show", 5)
    mon._strip_step(now=110.0 + STRIP_OUT_CLOSE_S - 0.1)
    assert strip.calls[-1] == ("show", 5)
    mon._strip_step(now=110.0 + STRIP_OUT_CLOSE_S)
    assert strip.calls[-1] == ("hide",)  # 10 s after the player is out
    mon._new_game(10)
    assert ("new_game",) in strip.calls and mon._out_since is None
    mon._match_content = {"me": {"health": 30, "alive": True}}
    mon._game_win = replace(game, minimized=True, foreground=False)
    mon._strip_step(now=150.0)
    assert strip.calls[-1] == ("show hidden", 5)  # the game minimized: the strip steps aside, still open
    mon._game_win, mon._game_visible = game, False  # covered by another window
    mon._strip_step(now=151.0)
    assert strip.calls[-1] == ("show hidden", 5)
    mon._game_visible = True
    mon._strip_step(now=152.0)
    assert strip.calls[-1] == ("show", 5)
    mon._match_content = {"me": {"health": 30, "alive": True}}
    mon._game_win = None  # the TFT window went away
    mon._strip_step(now=200.0)
    assert strip.calls[-1] == ("hide",)
    mon.stop()
    assert strip.calls[-1] == ("shutdown",)


def test_the_strips_own_rect_is_blanked_in_the_frame_and_a_strip_past_the_keep_out_zone_is_said(tmp_path):
    """The live loop paints the strip's rect black before the readers and the black check: a black grab with
    the strip in it stays black, and a strip bigger than the keep-out zone is reported once."""
    from cloudpeak.capture import Frame

    game = winutil.WindowInfo(hwnd=5, pid=6, title="TFT", cls="UnrealWindow", left=0, top=0, width=3840, height=2160,
                              minimized=False, foreground=True)
    strip = FakeStrip(rect=(112, 0, 980, 438))
    mon = _live(tmp_path, strip)
    img = np.zeros((2160, 3840, 3), np.uint8)
    img[0:438, 112:1092] = 200  # the strip's page, bright
    frame = Frame(image=img, ts=1.0, window=game)
    assert not frame.is_black
    mon._blank_strip(frame, game)
    assert frame.is_black and not mon._status.get("strip_over")
    strip.rect = (112, 0, 980, 700)  # h 400 logical at 175 %: into the offer reader
    mon._blank_strip(Frame(image=img.copy(), ts=2.0, window=game), game)
    mon._blank_strip(Frame(image=img.copy(), ts=3.0, window=game), game)
    assert mon._status["strip_over"] is True
    lines = mon.timeline.path.read_text(encoding="utf-8").splitlines()
    assert sum('"outside_keep_out"' in x for x in lines) == 1  # said once for that rect
    # a strip on a game under 1080 lines is small: its smallest text goes into the capture status (the full view
    # says it), and out again when the strip is no longer small
    assert mon._status["strip_small"] is None
    strip.small = 7.4
    mon._blank_strip(Frame(image=img.copy(), ts=4.0, window=game), game)
    assert mon._status["strip_small"] == 7.4 and mon._capture_status()["strip_small"] == 7.4  # what the state carries
    strip.small = None
    mon._blank_strip(Frame(image=img.copy(), ts=5.0, window=game), game)
    assert mon._status["strip_small"] is None


def test_a_window_capture_has_no_strip_in_it_so_nothing_is_blanked_or_said_wherever_the_strip_is(tmp_path):
    """frame.method "window": the game's own content. A strip past the keep-out zone hides game screen from the
    player only (not from the readers): no blank, no outside_keep_out; the small-text report is the player's and stays."""
    from cloudpeak.capture import Frame

    game = winutil.WindowInfo(hwnd=5, pid=6, title="TFT", cls="UnrealWindow", left=0, top=0, width=3840, height=2160,
                              minimized=False, foreground=True)
    strip = FakeStrip(rect=(112, 0, 980, 700))  # past the zone: into the offer reader
    mon = _live(tmp_path, strip)
    img = np.full((2160, 3840, 3), 90, np.uint8)
    frame = Frame(image=img, ts=1.0, window=game, method="window")
    mon._blank_strip(frame, game)
    assert int(frame.image[0:700, 112:1092].min()) == 90 and mon._status["strip_over"] is False
    strip.small = 7.4
    mon._blank_strip(Frame(image=img.copy(), ts=2.0, window=game, method="window"), game)
    assert mon._status["strip_small"] == 7.4
    lines = mon.timeline.path.read_text(encoding="utf-8").splitlines() if mon.timeline.path.exists() else []
    assert not any('"outside_keep_out"' in x for x in lines)
    # the same strip in a screen grab (a fallback): blanked and said, as before
    mon._blank_strip(Frame(image=img.copy(), ts=3.0, window=game), game)
    assert mon._status["strip_over"] is True


def test_a_strip_kept_at_its_1080p_size_on_a_smaller_game_would_cover_the_games_own_ui():
    """Why the strip still shrinks under 1080 lines with the window capture: the layout reason. Kept at 490 x 219 px
    from the zone's corner it reaches the offer, the picked-augment box and the top bar (the stage's) on 1600x900,
    1366x768 and 1280x720 games: the reader regions are where the game draws them."""
    ref = S.game_rect((0, 0, 1920, 1080))
    under = {}
    for gw, gh in ((1600, 900), (1366, 768), (1280, 720)):
        zone = S.game_rect((0, 0, gw, gh))
        box = (zone[0] / gw, 0.0, (zone[0] + ref[2]) / gw, ref[3] / gh)
        under[(gw, gh)] = sorted(k for k, b in _reader_regions().items() if not (b[2] <= box[0] or b[0] >= box[2] or b[3] <= box[1] or b[1] >= box[3]))
    assert under[(1600, 900)] == under[(1366, 768)] == under[(1280, 720)] == ["augment box", "hud top", "offer ocr"]
    assert S.game_rect((0, 0, 1600, 900))[2:] == (408, 182)  # what it is instead: the zone, smaller


# ------------------------------------------------------------------ route and CLI


def _client(tmp_path, monkeypatch, with_page):
    web = tmp_path / "web"
    web.mkdir(parents=True)
    if with_page:
        (web / "strip.html").write_text(f"<title>{S.STRIP_TITLE}</title>", encoding="utf-8")
    monkeypatch.setattr(server, "WEB_DIR", web)
    app = server.create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {},
                            valid_comp_ids=lambda: set())
    return TestClient(app)


@pytest.mark.skipif(sys.platform != "win32", reason="the strip is Windows only")
@pytest.mark.parametrize("small", (None, 7.4))
def test_strip_open_says_where_the_strip_is_and_when_it_is_small(monkeypatch, capsys, small):
    """`python -m cloudpeak strip open` against a panel that answers, with the controller replaced (no Edge, no
    window): it names the strip's rect, and a strip on a game under 1080 lines is said to be hard to read."""
    import contextlib
    import io
    import urllib.request

    from cloudpeak import cli

    class Ctl:
        edge, last_error = "msedge.exe", None

        def __init__(self, url, settings, on_event=None):
            self.window = FakeWindow(url, settings, self.edge, None)
            self.window.target, self.window.up = (40, 0, 348, 155) if small else (112, 0, 980, 438), False  # closed at once

        def show(self, hwnd=None):
            pass

        def small_text(self):
            return small

        def shutdown(self):
            pass

    monkeypatch.setattr(S, "StripController", Ctl)
    monkeypatch.setattr(S, "open_strip", lambda *a: None)
    monkeypatch.setattr(winutil, "find_game_window", lambda *a: None)
    monkeypatch.setattr(cli, "load_config", lambda: copy.deepcopy(DEFAULTS))
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout=None: contextlib.closing(io.BytesIO(b"<")))
    cli.main(["strip", "open", "--port", "8899"])
    said = capsys.readouterr().out
    assert ("游戏条已打开：物理像素 (40, 0, 348, 155)" if small else "游戏条已打开：物理像素 (112, 0, 980, 438)") in said and "游戏条已关闭" in said
    assert ("游戏窗口低于 1080p：游戏条跟着缩小，最小字只有 7.4 像素" in said) == bool(small)


def test_strip_route_serves_the_page_uncached_or_404(tmp_path, monkeypatch):
    res = _client(tmp_path, monkeypatch, with_page=True).get("/strip")
    assert res.status_code == 200 and res.headers["cache-control"] == "no-cache" and S.STRIP_TITLE in res.text
    assert _client(tmp_path / "b", monkeypatch, with_page=False).get("/strip").status_code == 404


def test_live_gets_a_strip_only_when_enabled_with_the_advisor(monkeypatch):
    from cloudpeak import cli

    monkeypatch.setattr(S, "find_edge", lambda: "msedge.exe")
    args = cli.build_parser().parse_args(["live", "--port", "8899", "--host", "0.0.0.0"])
    cfg = copy.deepcopy(DEFAULTS)
    if sys.platform == "win32":
        ctl = cli._strip_for_live(cfg, *cli._server_addr(cfg, args))
        assert ctl.url == "http://127.0.0.1:8899/strip" and ctl.edge == "msedge.exe"
    cfg["advisor"]["show_live"] = False
    assert cli._strip_for_live(cfg, *cli._server_addr(cfg, args)) is None
    cfg = copy.deepcopy(DEFAULTS)
    cfg["strip"]["enabled"] = False
    assert cli._strip_for_live(cfg, *cli._server_addr(cfg, args)) is None
    assert cli.build_parser().parse_args(["strip", "close"]).func is cli.cmd_strip


def test_the_small_strip_note_says_what_a_bigger_strip_would_cover_whatever_the_capture():
    """The full view's note on a strip under 1080 lines: a bigger strip would hide the offer, the picked augments and
    the top bar from the player whatever the capture (and from the readers with the screen grab), not only "what is
    read" (with the window capture the readers see under the strip); the page asks for app.js anew before each use
    (/static is answered no-cache and named without a version: tests/test_static_fresh.py)."""
    from pathlib import Path

    web = Path(S.__file__).resolve().parent / "web"
    app = (web / "app.js").read_text(encoding="utf-8")
    line = next(x for x in app.splitlines() if "跟着游戏窗口等比缩小" in x)
    assert "三选一" in line and "已选海克斯" in line and "顶栏" in line and "屏幕截图时读屏也读不到" in line
    assert "放大就会盖住读屏的地方" not in app
    assert 'src="/static/app.js"' in (web / "index.html").read_text(encoding="utf-8")

"""The live loop's own in-game check of the window capture (cloudpeak.autocap), through the live loop's look
(LiveMonitor._tick) with a fake screen, a fake game window on it, our strip over it and a fake window capture of it,
each told how to misbehave. No window is created and nothing is captured: the fakes stand in for both."""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path

import numpy as np
import pytest

import cloudpeak.live as live_mod
from cloudpeak import autocap as A
from cloudpeak import capcheck as K
from cloudpeak import capture as C
from cloudpeak import wgc, winutil
from cloudpeak.capture import Capture, Frame
from cloudpeak.clientlog import ClientLog
from cloudpeak.config import DEFAULTS
from cloudpeak.hub import Hub
from cloudpeak.live import LiveMonitor, Timeline
from cloudpeak.models import SetData, Sheets
from cloudpeak.plan import PlanStore
from cloudpeak.stripwin import game_rect
from cloudpeak.winutil import WindowInfo

from test_games_live import FakeGames, FakeOcr

W, H = 320, 180
BUILD, MACHINE = 26300, "m1"


def game_image(n: int) -> np.ndarray:
    """The game: a static pattern; a top-bar box and a box under our strip that change with every frame drawn."""
    x = np.arange(W)[None, :]
    y = np.arange(H)[:, None]
    img = np.zeros((H, W, 3), dtype=np.uint8)
    img[:, :, 0] = (x * 7) & 255
    img[:, :, 1] = (y * 5) & 255
    img[:, :, 2] = ((x // 16 + y // 16) * 40) & 255
    img[0:8, 110:150] = (n * 37) & 255
    img[12:24, 20:60] = (n * 53 + 40) & 255  # under the strip
    return img


def strip_look(h: int, w: int) -> np.ndarray:
    """Our strip as the screen shows it: its dark page, a line of light text."""
    img = np.full((h, w, 3), (24, 18, 15), dtype=np.uint8)
    img[h // 3:h // 3 + 3, 4:w - 4] = (230, 230, 230)
    return img


class World:
    """The screen, the game window on it (its client area at 0, 0), our strip over the game and what each capture
    gives. Every ``step`` the game draws a frame (unless told to stop)."""

    def __init__(self, **kw):
        self.black_window = self.leaks_strip = self.border_on = self.stops_under_strip = self.stops_covered = False
        self.shift = 0
        self.border_off = True  # the session can switch the yellow border off (Windows 11)
        self.strip = "whole"  # "whole" | "collapsed" | None (not open)
        self.covered = 0.0  # share of the game another window covers (from the left)
        self.foreground = True
        self.round_on = True  # a round of the game is on screen (its HUD read): not a loading screen or a carousel
        self.hwnd = 7
        self.border_after = 0  # the border shows from this window grab on (the DWM draws it once the capture runs)
        self.still_under_strip = False  # the game draws new frames, but the part under the strip stays as it is
        self.shift_first = False  # only the first window grab is 1 px off (the game moved between the two grabs)
        self.window_shape = None  # (h, w) of the window capture's frame when it is not the client area's
        self.window_fails = 0  # window captures in use that raise (then the capture rests RETRY_S on the screen grab)
        self.__dict__.update(kw)
        self.drawn, self.t, self.sessions, self.open_sessions, self.starts = 1, 0.0, [], 0, 0
        self.window_grabs = 0
        self.windows_made = []  # anything that would have put a window on the screen

    # -- what is where
    def win(self):
        return WindowInfo(hwnd=self.hwnd, pid=1, title="TFT", cls="UnrealWindow", left=0, top=0, width=W, height=H,
                          minimized=False, foreground=self.foreground)

    def strip_rect(self):
        return game_rect((0, 0, W, H))

    def visible_fraction(self, win=None):
        return 1.0 - self.covered

    def mask(self, win=None):
        m = np.ones((K.GRID[1], K.GRID[0]), dtype=bool)
        if self.covered:
            m[:, : int(round(K.GRID[0] * self.covered))] = False
        if self.strip == "whole":
            l, t, w, h = self.strip_rect()
            for iy in range(K.GRID[1]):
                for ix in range(K.GRID[0]):
                    cx, cy = W * (ix + 0.5) / K.GRID[0], H * (iy + 0.5) / K.GRID[1]
                    if l <= cx < l + w and t <= cy < t + h:
                        m[iy, ix] = False
        return m

    def step(self, seconds=1.0):
        self.t += seconds
        stopped = (self.stops_covered and (self.covered or not self.foreground)) or (self.stops_under_strip and self.strip == "whole")
        if not stopped:
            self.drawn += 1

    # -- the pictures
    def picture(self):
        img = game_image(self.drawn)
        if self.still_under_strip:
            img[12:24, 20:60] = 99
        return img

    def window_image(self):
        if self.black_window:
            return np.zeros((H, W, 3), np.uint8)
        img = self.picture()
        if self.window_shape:
            return img[: self.window_shape[0], : self.window_shape[1]].copy()
        if self.shift or (self.shift_first and self.window_grabs <= 1):
            img = np.roll(img, self.shift or 1, axis=1)
        if self.leaks_strip and self.strip == "whole":
            l, t, w, h = self.strip_rect()
            img[t:t + h, l:l + w] = strip_look(h, w)
        return img

    def screen(self, rect):
        canvas = np.full((H + 40, W + 40, 3), 30, dtype=np.uint8)
        canvas[0:H, 0:W] = self.picture()
        if self.covered:
            canvas[0:H, 0:int(W * self.covered)] = (90, 140, 60)  # another program's window
        if self.strip == "whole":
            l, t, w, h = self.strip_rect()
            canvas[t:t + h, l:l + w] = strip_look(h, w)
        if self.border_on and self.open_sessions and self.window_grabs >= self.border_after:
            for sl in ((slice(0, 3), slice(0, W)), (slice(H - 3, H), slice(0, W)), (slice(0, H), slice(0, 3)), (slice(0, H), slice(W - 3, W))):
                canvas[sl] = (0, 200, 255)  # BGR yellow
        l, t, w, h = rect
        return canvas[t:t + h, l:l + w].copy()


class Session:
    """The check's own window capture session (capcheck.GameLooks.start's stand-in)."""

    def __init__(self, world):
        self.world, self.border_off, self.first_frame_s, self.closed = world, world.border_off, 0.01, False
        self.last_time, self.age_s = None, None
        world.starts += 1
        world.open_sessions += 1
        world.sessions.append(self)

    def grab(self):
        w = self.world
        w.window_grabs += 1
        self.last_time, self.age_s = w.drawn, 0.01 if not (w.stops_under_strip and w.strip == "whole") else 2.0
        return w.window_image()

    def close(self):
        if not self.closed:
            self.closed = True
            self.world.open_sessions -= 1


class Looks(K.Looks):
    """What the check looks with: the world's. ``cover`` is the one way a check could show a window: it must never
    be called here."""

    def __init__(self, world):
        self.world = world

    def describe(self, win):
        return C.window_desc(win, (0, 0), 168)

    def start(self, hwnd):
        return Session(self.world)

    def screen(self, rect):
        return self.world.screen(rect)

    def frame_rect(self, win):
        return (0, 0, W, H)

    def uncovered(self, win):
        return self.world.mask(win)

    def cover(self, rect):
        self.world.windows_made.append(("cover", rect))
        raise AssertionError("the automatic check put a window of its own over the game")

    def foreground(self):
        raise AssertionError("the automatic check asked for the foreground through the manual check's looks")


class ScreenGrabber:
    def __init__(self, world):
        self.world = world

    def grab(self, win):
        return Frame(image=self.world.screen((win.left, win.top, win.width, win.height)), ts=self.world.t, window=win)

    def close(self):
        pass


class WindowGrabber:
    """The live loop's window capture (capture.WindowGrabber's stand-in) once it is in use."""

    def __init__(self, world):
        self.world, self.closed = world, False
        world.open_sessions += 1

    def grab(self, win):
        w = self.world
        if w.window_fails:
            w.window_fails -= 1
            raise wgc.WgcError("the capture broke")
        w.window_grabs += 1
        age = 4.0 if (w.stops_covered and (w.covered or not w.foreground)) else 0.01
        return Frame(image=w.window_image(), ts=w.t, window=win, method="window", age=age, drawn=w.drawn)

    def close(self):
        if not self.closed:
            self.closed = True
            self.world.open_sessions -= 1


class StripWindow:
    def __init__(self, world):
        self.world = world

    @property
    def target(self):
        return self.world.strip_rect()

    @property
    def shown(self):
        return self.world.strip is not None

    @property
    def collapsed(self):
        return self.world.strip == "collapsed"


class Strip:
    """The live loop's strip controller (stripwin.StripController's stand-in): open over the game, whole or collapsed."""

    def __init__(self, world):
        self.world, self.on_event = world, (lambda *a, **k: None)

    @property
    def window(self):
        return StripWindow(self.world) if self.world.strip is not None else None

    def covering(self):
        s = self.world.strip
        if s == "whole":
            return self.world.strip_rect()
        if s == "collapsed":
            l, t, w, h = self.world.strip_rect()
            return (l + w - 10, t, 10, 8)  # its tab
        return None

    def small_text(self):
        return None

    def show(self, *a, **k):
        pass

    def hide(self):
        pass

    def new_game(self):
        pass

    def shutdown(self):
        pass


def setup(tmp_path, monkeypatch, verdict=None, build=BUILD, **kw):
    """A live monitor in a game (the client log's game 1) with the world's game window, strip and captures, its
    capture (capture.Capture on the home's verdict file) and the check (autocap.AutoCheck) on it."""
    world = World(**kw)
    cfg = copy.deepcopy(DEFAULTS)
    monkeypatch.setattr(live_mod, "find_game_window", lambda *a, **k: world.win())
    monkeypatch.setattr(live_mod, "visible_fraction", lambda *a, **k: world.visible_fraction())
    monkeypatch.setattr(winutil, "overlay_share", lambda rect: 1.0 if world.strip == "whole" else 0.0)
    monkeypatch.setattr(live_mod, "round_on_screen", lambda raw: world.round_on)  # what the HUD read says of the game
    mon = LiveMonitor(cfg, Hub(), SetData(set_key="19", augments=[]), lambda: Sheets(set_key="19"), PlanStore(tmp_path / "plan.json", "19"),
                      ocr=FakeOcr([]), timeline=Timeline(enabled=True, root=tmp_path), games=FakeGames(out_dir=tmp_path),
                      stats_path=tmp_path / "stats.db", clientlog=ClientLog(tmp_path / "TFT.log"), strip=Strip(world))
    mon.match.in_game, mon.match.game_id = True, 1
    mon._round_shown = world.round_on  # the look before these showed a round of the game
    path = tmp_path / C.VERDICT_NAME
    if verdict is not None:
        C.save_verdict(verdict, path)
    clock = lambda: world.t  # noqa: E731
    say = lambda kind, **f: mon.timeline.write(kind, **f)  # noqa: E731
    looks = Looks(world)
    cap = Capture("auto", verdict_file=path, build=build, machine=MACHINE, describe=looks.describe, available=lambda: (True, "ok"),
                  screen=lambda: ScreenGrabber(world), window=lambda: WindowGrabber(world), on_event=say, covering=mon._strip_covering,
                  visible=world.visible_fraction, uncovered=world.mask, strip=mon._spot_strip, clock=clock)
    mon.autocap = A.AutoCheck(cap, looks, verdict_file=path, build=build, machine=MACHINE, on_event=say, clock=clock)
    return mon, cap, world, path


def tick(mon, cap, world, n=1):
    for _ in range(n):
        world.step()
        mon._tick(cap)


def records(mon, event=None):
    rows = [json.loads(line) for line in mon.timeline.path.read_text(encoding="utf-8").splitlines()] if mon.timeline.path.exists() else []
    return [r for r in rows if r["type"] == "capture" and (event is None or r.get("event") == event)]


def done(mon):
    return [r for r in records(mon, "auto_check") if r.get("step") == "done"]


def statuses(v):
    return {i["key"]: i["status"] for i in v["items"]}


def test_a_game_that_is_captured_well_gets_its_verdict_by_itself_and_the_capture_switches(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    assert cap.in_use == "screen"
    tick(mon, cap, world, 6)  # looks of the check at the 1st, 3rd, 5th: not yet all
    assert C.load_verdict(path) is None and world.open_sessions == 1
    tick(mon, cap, world, 1)  # the 7th: the 4th look of the check - "covered" counted three new frames
    v = C.load_verdict(path)
    assert v["made"] == "auto" and v["window_ok"] is True and v["background_ok"] is None and v["failed"] == []
    assert statuses(v) == {"window": "ok", "same": "ok", "cover": "ok", "covered": "ok", "border": "ok", "background": "skipped", "timing": "info"}
    assert v["machine"] == MACHINE and v["windows_build"] == BUILD and {k: v["game_window"][k] for k in C.WINDOW_KEYS} == C.window_desc(world.win(), (0, 0), 168)
    m = v["measured"]
    assert m["looks"] == 4 and m["every_s"] == A.LOOK_EVERY_S == K.UPDATE_S and m["spread_s"] == 6.0 and m["look_ms_median"] is not None
    same = next(i for i in v["items"] if i["key"] == "same")  # the strip's cells left out of the comparison
    assert same["numbers"]["compared_px"] == int(K.cell_pixels((H, W), world.mask()).sum()) < H * W
    assert same["numbers"]["cells"] == int(world.mask().sum()) < same["numbers"]["of_cells"]
    assert world.open_sessions == 0  # the check's session is closed
    [rec] = done(mon)
    assert rec["result"] == "ok" and rec["failed"] == [] and rec["reason"] is None and rec["saved"] == str(path)
    tick(mon, cap, world)
    assert cap.in_use == "window" and cap.method == "window" and "可用" in cap.reason
    assert [r["method"] for r in records(mon, "method")][-1] == "window"
    assert not cap.reads_covered and cap.background_wanted  # a covered game: not read until it is measured
    assert world.windows_made == []


def test_the_check_looks_one_look_in_two_seconds_only_in_a_game_with_the_game_in_front_and_uncovered(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 4)
    assert world.window_grabs == 2  # the 1st and the 3rd look
    world.window_grabs = 0
    mon.match.in_game, mon.match.game_id = False, None  # the log says no game: the check under way stops
    tick(mon, cap, world, 4)
    assert world.window_grabs == 0 and world.open_sessions == 0 and C.load_verdict(path) is None
    assert [r["why"] for r in records(mon, "auto_check") if r.get("step") == "stopped"] == ["no game"]
    mon.match.in_game, mon.match.game_id = True, 2
    for state in ({"foreground": False}, {"covered": 0.5}):  # another window has the focus; another window covers half
        world.__dict__.update(state)
        tick(mon, cap, world, 4)
        assert world.window_grabs == 0 and world.starts == 1, state
        world.__dict__.update(foreground=True, covered=0.0)
    tick(mon, cap, world, 8)
    assert C.load_verdict(path)["window_ok"] is True and world.starts == 2


def test_the_check_looks_only_after_a_look_that_showed_a_round_of_the_game(tmp_path, monkeypatch):
    """The log says a game is on, but the screen shows its loading screen, a carousel or a fade (no HUD read): no look
    of the check then - a dark, bare picture under a strip of nearly one colour comes close to the cover item's
    threshold (the module docstring's measurement). A look that shows a round lets the next one look."""
    mon, cap, world, path = setup(tmp_path, monkeypatch, round_on=False)
    tick(mon, cap, world, 10)
    assert world.starts == 0 and world.window_grabs == 0 and C.load_verdict(path) is None
    world.round_on = True
    tick(mon, cap, world, 1)  # this look reads the HUD: a round
    assert world.starts == 0
    tick(mon, cap, world, 1)
    assert world.starts == 1
    real = live_mod.round_on_screen
    monkeypatch.setattr(live_mod, "round_on_screen", lambda raw: (_ for _ in ()).throw(ValueError("a reader broke")))
    tick(mon, cap, world, 2)  # a HUD read that breaks says no round (and is in the timeline), the loop goes on
    assert not mon._round_shown and world.window_grabs == 1
    monkeypatch.setattr(live_mod, "round_on_screen", real)


@pytest.mark.parametrize("trouble, item, text", [
    ({"black_window": True}, "window", "按窗口截到的是黑屏"),
    ({"shift": 1}, "same", "按窗口截的画面相对屏幕错开 1, 0 像素"),
    ({"leaks_strip": True}, "cover", "按窗口截的画面里也有游戏条"),
    ({"stops_under_strip": True}, "covered", "秒里来了 0 帧新画面"),
    ({"border_on": True}, "border", "截的时候游戏窗口边上有黄框"),
    ({"border_off": False}, "border", "这个 Windows 不能请求不画黄框"),
])
def test_each_item_that_fails_keeps_the_screen_grab_says_why_once_and_is_checked_again_next_game(tmp_path, monkeypatch, trouble, item, text):
    mon, cap, world, path = setup(tmp_path, monkeypatch, **trouble)
    tick(mon, cap, world, 12)
    v = C.load_verdict(path)
    assert v["made"] == "auto" and v["window_ok"] is False and v["failed"] == [K.BY_KEY[item].name]  # that item only
    assert set(v["not_checked"]) == {K.BY_KEY[k].name for k in K.NEEDED if statuses(v)[k] == "skipped"}
    got = next(i for i in v["items"] if i["key"] == item)
    assert got["status"] == "failed" and text in got["text"]
    [rec] = done(mon)  # said once
    assert rec["result"] == "failed" and K.BY_KEY[item].name in rec["reason"] and text in rec["reason"]
    assert rec["failed"] == v["failed"] and rec["not_checked"] == v["not_checked"]
    assert cap.in_use == "screen" and f"没过（{K.BY_KEY[item].name}，" in cap.reason
    starts = world.starts
    tick(mon, cap, world, 10)
    assert world.starts == starts and len(done(mon)) == 1 and world.open_sessions == 0  # not again in this game
    mon.match.game_id = 2  # the next game
    tick(mon, cap, world)
    if item != "border":
        assert "下一局对局中会自己再查" in cap.reason and world.starts == starts + 1
    else:  # the border is the system's: checking again on this build would draw it round the game again, every game
        assert world.starts == starts and world.open_sessions == 0 and cap.self_check_off == "上次查到按窗口截时游戏窗口边上有黄框"
        assert "对局中不自己查" in cap.reason and "selfcheck --capture 手动查" in cap.reason and "会自己" not in cap.reason
        mon.match.game_id = 3
        tick(mon, cap, world, 10)
        assert world.starts == starts and len(done(mon)) == 1
        assert C.self_check_off("auto", BUILD + 1, v, MACHINE) is None  # another Windows build is checked again
        assert C.self_check_off("auto", BUILD, v, "another machine") is None
    assert world.windows_made == []


def test_a_windows_that_cannot_switch_the_yellow_border_off_is_never_checked_by_itself_and_the_reason_says_so(tmp_path, monkeypatch):
    """Windows 10 (before wgc.BORDER_OFF_BUILD): a capture session cannot be asked for no yellow border, so the check
    would draw one round the game - and again every game, a failed verdict being checked again the next. No session
    is started at all; the capture's reason (said once in the timeline) and doctor say so and name the manual way."""
    mon, cap, world, path = setup(tmp_path, monkeypatch, build=19045)
    tick(mon, cap, world, 12)
    mon.match.game_id = 2
    tick(mon, cap, world, 12)
    assert world.starts == 0 and world.window_grabs == 0 and C.load_verdict(path) is None and records(mon, "auto_check") == []
    assert cap.in_use == "screen" and cap.self_check_off == "这个 Windows（build 19045）按窗口截时关不掉黄框"
    assert cap.reason == ("还没在对局里查过按窗口截：这个 Windows（build 19045）按窗口截时关不掉黄框，对局中不自己查"
                          "（可以开着对局运行 python -m cloudpeak selfcheck --capture 手动查）")
    assert [r["reason"] for r in records(mon, "method")] == [cap.reason]
    assert C.self_check_off("auto", wgc.BORDER_OFF_BUILD) is None and C.self_check_off("auto", wgc.BORDER_OFF_BUILD - 1) is not None
    assert wgc.BORDER_OFF_BUILD == 20348 and C.self_check_off("window", 26300) == C.self_check_off("screen", 26300) == C.NOT_AUTO


def waiting(mon):
    return [r for r in records(mon, "auto_check") if r.get("step") == "waiting"]


@pytest.mark.parametrize("state", ["collapsed", None])
def test_without_the_strip_whole_on_the_game_no_session_is_open_and_the_check_starts_once_it_is(tmp_path, monkeypatch, state):
    """Collapsed to its tab, or closed: the check could not conclude (the strip is its cover), so it opens no session and
    grabs nothing - not for the whole game - and says once that it waits; once the strip is whole it starts."""
    mon, cap, world, path = setup(tmp_path, monkeypatch, strip=state)
    tick(mon, cap, world, 30)
    assert world.starts == 0 and world.window_grabs == 0 and world.open_sessions == 0 and C.load_verdict(path) is None
    assert [r["why"] for r in waiting(mon)] == [A.WAITING]  # said once in the game
    world.strip = "whole"
    tick(mon, cap, world, 8)
    v = C.load_verdict(path)
    assert world.starts == 1 and v["window_ok"] is True and statuses(v)["cover"] == "ok" and statuses(v)["covered"] == "ok"
    cover = next(i for i in v["items"] if i["key"] == "cover")
    assert cover["numbers"]["rect"] == list(world.strip_rect()) and max(cover["numbers"]["alike_in_strip"]) < K.SAME_MIN


def test_a_strip_that_goes_away_when_only_cover_and_covered_are_left_closes_the_session_until_it_is_back(tmp_path, monkeypatch):
    """What was judged is kept; the session is closed on the first look without the strip whole and started again on
    the first look with it, where the check goes on."""
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 5)  # looks 1-3: window, same, border and cover judged; covered has counted 3 looks
    a = mon.autocap._attempt
    assert {k: r.status for k, r in a.res.items()} == {"window": "ok", "border": "ok", "same": "ok", "cover": "ok"}
    assert world.open_sessions == 1 and a.covered_looks == 3
    world.strip = "collapsed"
    grabs = world.window_grabs
    tick(mon, cap, world, 12)
    assert world.open_sessions == 0 and world.window_grabs == grabs and mon.autocap.active and C.load_verdict(path) is None
    assert len(waiting(mon)) == 1
    world.strip = "whole"
    tick(mon, cap, world, 2)
    v = C.load_verdict(path)
    assert world.starts == 2 and world.open_sessions == 0 and v["window_ok"] is True and statuses(v)["covered"] == "ok"
    covered = next(i for i in v["items"] if i["key"] == "covered")
    assert covered["numbers"]["looks"] == 4 and covered["numbers"]["new_frames"] == 3


def test_the_strip_waited_for_before_the_other_items_are_judged_keeps_the_session_until_they_are(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 1)  # the first look: started, window judged
    world.strip = "collapsed"
    tick(mon, cap, world, 4)  # same and border still to judge: the session stays and they are judged
    a = mon.autocap._attempt
    assert {"window", "same", "border"} <= set(a.res) and world.open_sessions == 1
    tick(mon, cap, world, 2)  # then nothing but cover and covered is left: closed
    assert world.open_sessions == 0 and mon.autocap.active


def test_a_strip_another_window_is_over_or_off_the_game_is_not_taken_for_a_cover(tmp_path, monkeypatch):
    """The window manager does not have the strip on top at its rect (another topmost window), or the strip is not on
    the game window (follow_game off, on another monitor): no session, the check waits."""
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(winutil, "overlay_share", lambda rect: 0.5)
    tick(mon, cap, world, 16)
    assert C.load_verdict(path) is None and world.starts == 0 and len(waiting(mon)) == 1
    monkeypatch.setattr(winutil, "overlay_share", lambda rect: 1.0)
    monkeypatch.setattr(world, "strip_rect", lambda: (W - 100, 0, 130, 50))  # partly beside the game
    tick(mon, cap, world, 16)
    assert C.load_verdict(path) is None and world.starts == 0


@pytest.mark.parametrize("change, why", [
    ({"strip": {"enabled": False}}, "strip.enabled: false"),
    ({"advisor": {"show_live": False}}, "advisor.show_live: false"),
    ({"strip": {"click_through": True}}, "strip.click_through: true"),
    ({}, "比如没找到 Edge"),
])
def test_with_no_strip_to_cover_with_the_check_is_not_made_and_the_reason_says_so(tmp_path, monkeypatch, change, why):
    """The live loop hands its capture why it has no strip for the cover (autocap.strip_off): nothing is checked by
    itself then, and the reason names the manual check instead of promising one."""
    from test_games_live import make_monitor

    mon, _ = make_monitor(tmp_path, monkeypatch)  # no strip was made
    for key, part in change.items():
        mon.cfg[key].update(part)
    if not change:
        assert A.strip_off(mon.cfg, None) is not None and A.strip_off(mon.cfg, object()) is None
    for name in ("load_stats_bundle", "check_sheets", "load_blitz_bundle", "backfill_games", "load_icons"):
        monkeypatch.setattr(mon, name, lambda: None)
    monkeypatch.setattr(live_mod, "ScreenGrabber", lambda: ScreenGrabber(World()))
    monkeypatch.setattr(C, "verdict_path", lambda: tmp_path / "none.json")
    monkeypatch.setattr(C, "_probe", lambda: (True, "Windows build 26300"))
    monkeypatch.setattr(C, "windows_build", lambda: 26300)
    seen = []
    monkeypatch.setattr(mon, "_step", lambda grabber: (seen.append(grabber), mon._stop.set()))
    mon.run()
    cap = seen[0]
    assert why in cap.self_check_off and not cap.check_wanted(C.window_desc(World().win(), (0, 0), 168))
    assert why in cap.reason and "对局中不自己查" in cap.reason and "selfcheck --capture 手动查" in cap.reason and "会自己" not in cap.reason
    if change:
        assert A.strip_off(mon.cfg, object()) == cap.self_check_off  # doctor's, which has no strip of its own


def test_same_is_not_passed_on_the_share_alone_when_no_offset_can_be_had(tmp_path, monkeypatch):
    """selfcheck --capture falls back to the share when the phase correlation cannot be had (a person reads it); the
    check made with nobody reading does not: a crop 1 px off keeps most pixels the same (SAME_MIN's measurement)."""
    monkeypatch.setattr(K, "offset", lambda a, b, mask=None: None)
    mon, cap, world, path = setup(tmp_path, monkeypatch, shift=1)
    tick(mon, cap, world, 12)
    v = C.load_verdict(path)
    same = next(i for i in v["items"] if i["key"] == "same")
    assert v["window_ok"] is False and v["failed"] == ["和屏幕截图一样"] and same["status"] == "failed"
    assert same["text"] == "算不出按窗口截的画面相对屏幕错开了没有（相位相关出错）" and same["numbers"]["same_share"] >= K.SAME_MIN
    assert same["numbers"]["offsets_px"] == [None] * K.SAME_PAIRS and cap.in_use == "screen"
    pairs = [(0.95, 100, None)] * 3
    mask = np.ones((K.GRID[1], K.GRID[0]), dtype=bool)
    assert K.same_result(pairs, mask).status == "ok" and K.same_result(pairs, mask, need_offset=True).status == "failed"


def test_same_takes_the_best_of_its_pairs_so_one_pair_the_game_moved_between_the_grabs_does_not_fail_it(tmp_path, monkeypatch):
    """SAME_PAIRS pairs, the best counts (capcheck's constants: the game animates between the two grabs)."""
    mon, cap, world, path = setup(tmp_path, monkeypatch, shift_first=True)
    tick(mon, cap, world, 7)
    v = C.load_verdict(path)
    same = next(i for i in v["items"] if i["key"] == "same")
    assert v["window_ok"] is True and same["numbers"]["offsets_px"] == [[1, 0], [0, 0], [0, 0]] and K.SAME_PAIRS == 3


def test_the_border_is_judged_on_a_look_after_the_session_started_not_on_its_first(tmp_path, monkeypatch):
    """The DWM draws the border once the capture runs, not at the session's first grab: judged on a later look."""
    mon, cap, world, path = setup(tmp_path, monkeypatch, border_on=True, border_after=2)
    tick(mon, cap, world, 12)
    v = C.load_verdict(path)
    assert v["window_ok"] is False and v["failed"] == ["没有黄框"]


def test_covered_waits_while_the_part_under_the_strip_has_not_changed(tmp_path, monkeypatch):
    """New frames keep coming but the part of the picture under the strip stays as it is: nothing is proved about the
    strip-covered part yet, so covered neither passes nor fails - it waits for a change."""
    mon, cap, world, path = setup(tmp_path, monkeypatch, still_under_strip=True)
    tick(mon, cap, world, 16)
    a = mon.autocap._attempt
    assert C.load_verdict(path) is None and "covered" not in a.res and a.covered_looks == 8 and len(a.covered_n) == 7
    world.still_under_strip = False
    tick(mon, cap, world, 2)
    v = C.load_verdict(path)
    assert v["window_ok"] is True and next(i for i in v["items"] if i["key"] == "covered")["numbers"]["changed_share"] > 0


def test_a_window_capture_of_another_size_twice_running_fails_the_window_item(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch, window_shape=(H - 2, W))
    tick(mon, cap, world, 2)
    assert C.load_verdict(path) is None  # once: the window may have changed size since it was looked up
    tick(mon, cap, world, 2)
    v = C.load_verdict(path)
    window = next(i for i in v["items"] if i["key"] == "window")
    assert v["failed"] == ["按窗口截得到"] and window["text"] == f"截到的是 {W}x{H - 2}，窗口的客户区是 {W}x{H}"


def test_a_capture_resting_after_a_failure_under_a_verdict_that_lets_it_in_is_not_checked(tmp_path, monkeypatch):
    """The window capture broke once: the screen grab for RETRY_S, then it is tried again. Its frames are screen grabs
    then, but the verdict still lets the window capture in for this window: nothing to check."""
    good = {"version": 2, "made": "hand", "windows_build": BUILD, "machine": MACHINE, "window_ok": True, "background_ok": True,
            "checked_at": "2026-11-29 10:00", "game_window": C.window_desc(WindowInfo(7, 1, "TFT", "UnrealWindow", 0, 0, W, H, False, True), (0, 0), 168)}
    mon, cap, world, path = setup(tmp_path, monkeypatch, verdict=good, window_fails=1)
    tick(mon, cap, world, 20)
    assert cap.fallbacks == 1 and cap.method == "screen" and world.starts == 0 and C.load_verdict(path) == good
    tick(mon, cap, world, int(C.RETRY_S))
    assert cap.method == "window" and world.starts == 0


def test_background_is_measured_for_background_s_even_when_the_looks_come_faster(tmp_path, monkeypatch):
    """BACKGROUND_S of looks, not UPDATE_MIN_FRAMES of them: at a look every 0.5 s the frames are counted by the 4th
    look, the time is not over before the 7th."""
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 9)
    assert cap.background_wanted
    world.foreground, world.covered = False, 0.9
    for _ in range(int(K.BACKGROUND_S / 0.5)):  # the first look and 5 more: 2.5 s
        world.step(0.5)
        mon._tick(cap)
    assert C.load_verdict(path)["background_ok"] is None
    world.step(0.5)
    mon._tick(cap)
    v = C.load_verdict(path)
    bg = next(i for i in v["items"] if i["key"] == "background")
    assert v["background_ok"] is True and bg["numbers"]["seconds"] == K.BACKGROUND_S and bg["numbers"]["looks"] == 7


def test_a_fade_is_waited_out_and_never_compared(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    real_screen, real_window = world.screen, world.window_image
    world.screen = lambda rect: real_screen(rect) * 0
    world.window_image = lambda: real_window() * 0
    tick(mon, cap, world, 12)  # both black for 12 s: nothing judged, no verdict
    assert C.load_verdict(path) is None and mon.autocap._attempt.res == {} and mon.autocap._attempt.same == []
    world.screen, world.window_image = real_screen, real_window
    tick(mon, cap, world, 8)
    assert C.load_verdict(path)["window_ok"] is True


def test_another_game_window_starts_the_check_over_and_a_verdict_for_it_is_not_one_for_another(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 3)
    world.hwnd = 8  # the client restarted: another window
    tick(mon, cap, world, 2)  # the next look of the check
    assert world.starts == 2 and world.open_sessions == 1
    assert [r["why"] for r in records(mon, "auto_check") if r.get("step") == "stopped"] == ["another game or window"]


def test_a_verdict_that_lets_the_window_capture_in_is_not_checked_again(tmp_path, monkeypatch):
    good = {"version": 2, "made": "hand", "windows_build": BUILD, "machine": MACHINE, "window_ok": True, "background_ok": True,
            "checked_at": "2026-11-29 10:00", "game_window": C.window_desc(WindowInfo(7, 1, "TFT", "UnrealWindow", 0, 0, W, H, False, True), (0, 0), 168)}
    mon, cap, world, path = setup(tmp_path, monkeypatch, verdict=good)
    tick(mon, cap, world, 10)
    assert world.starts == 0 and cap.method == "window" and C.load_verdict(path) == good


def test_background_is_measured_only_while_the_game_is_covered_and_not_in_front_and_then_a_covered_game_is_read(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 9)
    assert cap.in_use == "window" and cap.background_wanted
    grabs = world.window_grabs
    world.foreground = False  # not in front, but nothing covers it (a second monitor): read anyway, nothing measured
    tick(mon, cap, world, 6)
    assert C.load_verdict(path)["background_ok"] is None and mon._status["message"] == "正常"
    world.foreground, world.covered = True, 0.9  # covered by a topmost window while the game keeps the focus: not that state
    tick(mon, cap, world, 6)
    assert C.load_verdict(path)["background_ok"] is None and world.window_grabs == grabs + 6  # the 6 uncovered looks only
    assert mon._status["message"] == live_mod.MSG_HIDDEN
    world.foreground, world.covered = False, 0.9  # the full view in front, alt-tab
    tick(mon, cap, world, 3)  # BACKGROUND_S is not over yet
    assert C.load_verdict(path)["background_ok"] is None and mon._status["message"] == live_mod.MSG_HIDDEN
    tick(mon, cap, world, 1)
    v = C.load_verdict(path)
    assert v["background_ok"] is True and v["background_made"] == "auto" and v["made"] == "auto" and v["window_ok"] is True
    bg = next(i for i in v["items"] if i["key"] == "background")
    assert bg["status"] == "ok" and bg["made"] == "auto" and bg["numbers"]["covered_share"] == 0.9 and bg["numbers"]["new_frames"] == 3
    [rec] = records(mon, "auto_background")
    assert rec["result"] == "ok"
    tick(mon, cap, world, 1)  # the next look reads the verdict again: the covered game is read
    assert cap.reads_covered and mon._status["message"] == "正常" and mon._status["visible"]
    assert "被挡住" not in cap.reason


def test_a_game_that_stops_drawing_when_covered_is_not_read_covered_and_is_measured_again_next_game(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch, stops_covered=True)
    tick(mon, cap, world, 9)
    world.foreground, world.covered = False, 1.0
    tick(mon, cap, world, 5)
    v = C.load_verdict(path)
    assert v["background_ok"] is False and v["window_ok"] is True
    tick(mon, cap, world, 5)
    assert not cap.reads_covered and mon._status["message"] == live_mod.MSG_HIDDEN and len(records(mon, "auto_background")) == 1
    assert "下一局被挡住时再量" in cap.reason
    grabs = world.window_grabs
    tick(mon, cap, world, 3)
    assert world.window_grabs == grabs  # measured once a game
    mon.match.game_id = 2
    tick(mon, cap, world, 5)
    assert len(records(mon, "auto_background")) == 2


def test_a_game_that_comes_out_again_before_background_s_is_measured_from_the_start(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 9)
    world.foreground, world.covered = False, 0.9
    tick(mon, cap, world, 2)
    world.foreground, world.covered = True, 0.0
    tick(mon, cap, world, 1)
    world.foreground, world.covered = False, 0.9
    tick(mon, cap, world, 3)
    assert C.load_verdict(path)["background_ok"] is None
    tick(mon, cap, world, 1)
    assert C.load_verdict(path)["background_ok"] is True


def test_a_mismatch_after_the_switch_falls_back_invalidates_the_automatic_verdict_and_the_next_game_checks_again(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 9)
    assert cap.method == "window"
    world.black_window = True  # exclusive fullscreen now, say: black where the screen is not
    tick(mon, cap, world, 1)
    v = C.load_verdict(path)
    assert v["window_ok"] is False and v["failed"] == [C.MISMATCHES["black"]] and v["invalidated"]["kind"] == "black"
    assert [r["mismatch"] for r in records(mon, "invalidated")] == ["black"] and cap.invalidations == 1
    tick(mon, cap, world, 1)
    assert cap.in_use == "screen" and "后来用的时候对不上" in cap.reason
    starts = world.starts
    tick(mon, cap, world, 10)
    assert world.starts == starts  # not again in the game it went wrong in
    world.black_window = False
    mon.match.game_id = 2
    tick(mon, cap, world, 8)
    v = C.load_verdict(path)
    assert world.starts == starts + 1 and v["window_ok"] is True and "invalidated" not in v
    tick(mon, cap, world, 1)
    assert cap.method == "window"


def test_the_strip_seen_later_in_the_window_capture_invalidates_it_too(tmp_path, monkeypatch):
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 9)
    world.leaks_strip = True
    tick(mon, cap, world, int(C.SPOT_EVERY_S) + 1)
    v = C.load_verdict(path)
    assert v["window_ok"] is False and v["failed"] == [C.MISMATCHES["strip"]] and cap.invalidations == 1


def test_the_spot_check_for_the_strip_looks_only_after_a_look_that_showed_a_round(tmp_path, monkeypatch):
    """As the check itself: on a loading screen, a fade or a carousel the picture under the strip can come close to the
    strip (autocap's docstring), so the spot check does not compare there and a good verdict is not undone by it."""
    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 9)
    assert cap.method == "window"
    world.leaks_strip, world.round_on = True, False  # what a loading screen as alike as the strip would look like to it
    tick(mon, cap, world, 3 * int(C.SPOT_EVERY_S))
    assert C.load_verdict(path)["window_ok"] is True and cap.invalidations == 0 and cap.method == "window"
    world.round_on = True
    tick(mon, cap, world, 2)  # a look that shows a round, then the look after it compares
    assert C.load_verdict(path)["failed"] == [C.MISMATCHES["strip"]] and cap.invalidations == 1


def test_the_check_never_shows_a_window_nor_touches_the_focus_by_its_code():
    """autocap and the live loop's part of it: no cover window (capcheck.CoverWindow, Looks.cover, RealLooks), no
    window made, no foreground changed, nothing sent to a window."""
    root = Path(A.__file__).resolve().parent
    for name in ("autocap.py", "live.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        assert not used & {"cover", "CoverWindow", "RealLooks", "check", "run"} - ({"run"} if name == "live.py" else set()), name
        for word in used:
            assert not any(bad in word for bad in ("CreateWindow", "ShowWindow", "SetForeground", "SetWindowPos", "SendMessage", "PostMessage",
                                                   "SendInput", "SetFocus", "keybd_event", "mouse_event")), (name, word)
    assert not hasattr(K.GameLooks, "cover") or K.GameLooks.cover is K.Looks.cover  # the real looks it uses have none of their own


def test_the_cover_window_is_never_made_on_the_live_path(tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr(K, "CoverWindow", lambda rect: made.append(rect) or pytest.fail("CoverWindow made"))
    monkeypatch.setattr(K.RealLooks, "cover", lambda self, rect: made.append(rect) or pytest.fail("RealLooks.cover called"))
    for i, trouble in enumerate(({}, {"leaks_strip": True}, {"strip": "collapsed"})):
        home = tmp_path / f"run{i}"
        home.mkdir()
        mon, cap, world, path = setup(home, monkeypatch, **trouble)
        tick(mon, cap, world, 12)
        world.foreground, world.covered = False, 0.9
        tick(mon, cap, world, 6)
        assert world.windows_made == [] and made == []


def test_the_live_loop_makes_the_check_for_auto_only(tmp_path, monkeypatch):
    from test_games_live import make_monitor

    for method, made in (("auto", True), ("screen", False), ("window", False)):
        mon, _ = make_monitor(tmp_path, monkeypatch)
        mon.cfg["capture"]["method"] = method
        for name in ("load_stats_bundle", "check_sheets", "load_blitz_bundle", "backfill_games", "load_icons"):
            monkeypatch.setattr(mon, name, lambda: None)
        monkeypatch.setattr(live_mod, "ScreenGrabber", lambda: ScreenGrabber(World()))
        monkeypatch.setattr(C, "verdict_path", lambda: tmp_path / "none.json")
        seen = []
        monkeypatch.setattr(mon, "_step", lambda grabber: (seen.append(mon.autocap), mon._stop.set()))
        mon.run()
        assert (isinstance(seen[0], A.AutoCheck)) is made, method
        if made:
            assert seen[0].cap is not None and seen[0]._file == tmp_path / "none.json"
            assert seen[0].cap._strip == mon._spot_strip  # the capture's spot check gets the strip only after a round


def test_whole_strip_is_the_strips_rect_only_while_it_is_open_shown_whole_and_on_top():
    world = World()
    strip = Strip(world)
    assert A.whole_strip(strip, on_top=lambda r: 1.0) == world.strip_rect()
    assert A.whole_strip(strip, on_top=lambda r: 8 / 9) is None  # one point of nine under another window: under COVER_SEEN_MIN
    world.strip = "collapsed"
    assert A.whole_strip(strip, on_top=lambda r: 1.0) is None
    world.strip = None
    assert A.whole_strip(strip, on_top=lambda r: 1.0) is None and A.whole_strip(None) is None


def test_the_verdict_says_who_made_it_and_doctor_says_so(tmp_path, monkeypatch):
    from cloudpeak import doctor

    mon, cap, world, path = setup(tmp_path, monkeypatch)
    tick(mon, cap, world, 9)
    v = C.load_verdict(path)
    assert C.made_text(v).startswith("对局中自动查的（") and "被挡住时" not in C.made_text(v)
    cfg = copy.deepcopy(DEFAULTS)
    rows = doctor.check_capture(cfg, probe=lambda: (True, "Windows build 26300"), verdict=v, build=BUILD, machine=MACHINE,
                                find_window=lambda: world.win(), describe=lambda w: C.window_desc(w, (0, 0), 168))
    assert "对局中自动查的（" + v["checked_at"] + "）" in rows[1].detail
    hand = {**v, "made": "hand"}
    del hand["made"]  # a verdict from before verdicts said who made them: by hand
    rows = doctor.check_capture(cfg, probe=lambda: (True, ""), verdict=hand, build=BUILD, machine=MACHINE, find_window=lambda: None)
    assert "手动查的（" in rows[1].detail
    assert "用的时候对不上了" in C.made_text({**v, "invalidated": {"at": "2026-11-29 21:00"}})
    assert "被挡住时还画不画是对局中自动量的（2026-11-29 21:05）" in C.made_text({**v, "background_made": "auto", "background_at": "2026-11-29 21:05"})
    assert not C.verdict_allows({**v, "made": "robot"}, BUILD)[0]  # not as the checks write it

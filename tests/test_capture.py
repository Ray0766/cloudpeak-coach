"""cloudpeak.capture: which capture the live loop uses (capture.method, the in-game check's verdict), the fallback to
the screen grab, the verdict file and what the live loop does with a window capture. No window is captured here:
the backends are fakes."""

from __future__ import annotations

import json

import numpy as np
import pytest

from cloudpeak import capture as C
from cloudpeak import live as live_mod
from cloudpeak.capture import Capture, Frame, WindowGrabber, load_verdict, save_verdict, verdict_allows
from cloudpeak.wgc import WgcClosed, WgcError
from cloudpeak.winutil import WindowInfo

from test_games_live import make_monitor

WIN = WindowInfo(hwnd=11, pid=2, title="TFT", cls="UnrealWindow", left=0, top=0, width=64, height=36, minimized=False, foreground=True)
DESC = C.window_desc(WIN, (0, 0), 168)  # a borderless game on a 175 % monitor
GOOD = {"version": 2, "windows_build": 26300, "machine": "m1", "game_window": DESC, "window_ok": True, "background_ok": True,
        "checked_at": "2026-11-28 20:00"}


def like(win, offset=(0, 0), dpi=168):
    return C.window_desc(win, offset, dpi)


def image(value=60):
    return np.full((36, 64, 3), value, dtype=np.uint8)


class Screen:
    def __init__(self, value=60):
        self.value, self.grabs, self.closed = value, 0, False

    def grab(self, win):
        self.grabs += 1
        return Frame(image=image(self.value), ts=1.0, window=win)

    def close(self):
        self.closed = True


class Window:
    """A WindowGrabber stand-in: ``script`` is what each grab gives (a value for the image, an exception, or
    ("age", seconds)), then good frames."""

    def __init__(self, script):
        self.script, self.grabs, self.closed = list(script), 0, False

    def grab(self, win):
        self.grabs += 1
        step = self.script.pop(0) if self.script else 60
        if isinstance(step, BaseException):
            raise step
        age = 0.0
        if isinstance(step, tuple):
            step, age = 60, step[1]
        return Frame(image=image(step), ts=1.0, window=win, method="window", age=age)

    def close(self):
        self.closed = True


def make(method="auto", verdict=GOOD, script=(), available=(True, "ok"), screen_value=60, **kw):
    events, screen, windows = [], Screen(screen_value), []
    scripts = [list(script)]  # the first window grabber's grabs; later ones give good frames

    def window():
        windows.append(Window(scripts.pop(0) if scripts else []))
        return windows[-1]

    clock = kw.pop("clock", None) or [0.0]
    cap = Capture(method, verdict=verdict, build=26300, machine=kw.pop("machine", "m1"), describe=kw.pop("describe", like),
                  uncovered=kw.pop("uncovered", lambda w: np.ones((9, 16), bool)),
                  available=lambda: available, screen=lambda: screen, window=window,
                  on_event=lambda kind, **f: events.append((kind, f)), visible=kw.pop("visible", lambda w: 1.0),
                  clock=lambda: clock[0], **kw)
    return cap, events, screen, windows, clock


def test_auto_uses_the_screen_grab_until_the_in_game_check_passed_on_this_windows_build():
    cap, events, screen, windows, _ = make(verdict=None)
    assert cap.in_use == "screen" and not cap.reads_covered and "selfcheck --capture" in cap.reason
    assert cap.grab(WIN).method == "screen" and screen.grabs == 1 and windows == []
    assert events == [("capture", {"event": "method", "requested": "auto", "method": "screen", "reason": cap.reason, "reads_covered": False})]
    cap, *_ = make(verdict={**GOOD, "windows_build": 22631})
    assert cap.in_use == "screen" and "22631" in cap.reason and "26300" in cap.reason
    cap, *_ = make(verdict={**GOOD, "window_ok": False, "failed": ["和屏幕截图一样"]})
    assert cap.in_use == "screen" and "没过" in cap.reason and "和屏幕截图一样" in cap.reason


def test_auto_uses_the_window_capture_once_the_check_passed_and_reads_a_covered_game_only_if_it_kept_drawing():
    cap, events, screen, windows, _ = make()
    assert cap.in_use == "window" and cap.reads_covered and events[0][1]["method"] == "window"
    frame = cap.grab(WIN)
    assert frame.method == "window" and cap.method == "window" and screen.grabs == 0 and windows[0].grabs == 1
    cap, *_ = make(verdict={**GOOD, "background_ok": None})
    assert cap.in_use == "window" and not cap.reads_covered and "被挡住时照旧不读" in cap.reason


def test_a_verdict_holds_only_for_this_machine_and_a_game_window_like_the_one_checked():
    """Checked on a 64x36 borderless game at 175 %: another size, a title bar, another scale, another window class (a
    stand-in the check was pointed at) or another machine's verdict give the screen grab, and the timeline says why;
    the window capture comes back for a window like the one checked."""
    titled = lambda w: like(w, (2, 52))
    for describe, said in ((titled, "带标题栏"), (lambda w: like(w, dpi=96), "缩放 100%"),
                           (lambda w: like(WindowInfo(**{**w.__dict__, "cls": "CloudpeakStandin"})), "CloudpeakStandin")):
        cap, events, screen, windows, _ = make(describe=describe)
        assert cap.in_use == "window" and "游戏窗口要和那时一样" in cap.reason  # no window seen yet
        assert cap.grab(WIN).method == "screen" and windows == [] and not cap.reads_covered
        assert said in cap.reason and "64x36，无边框，缩放 175%" in cap.reason and "selfcheck --capture" in cap.reason
        assert [f["method"] for k, f in events if f.get("event") == "method"] == ["window", "screen"]
    big = WindowInfo(**{**WIN.__dict__, "width": 1280, "height": 720})
    cap, events, screen, windows, _ = make()
    assert cap.grab(WIN).method == "window" and cap.reads_covered and "64x36，无边框，缩放 175%" in cap.reason
    assert cap.grab(big).method == "screen" and "1280x720" in cap.reason and windows[0].closed  # its session is let go
    assert cap.grab(WIN).method == "window" and len(windows) == 2
    assert [f["method"] for k, f in events if f.get("event") == "method"] == ["window", "screen", "window"]
    cap, *_ = make(machine="m2")
    assert cap.in_use == "screen" and "别的电脑" in cap.reason
    cap, *_ = make("window", describe=titled)  # forced: used, but a covered game is read only for a window like the checked one
    assert cap.grab(WIN).method == "window" and not cap.reads_covered


def test_screen_never_asks_for_the_window_capture_and_window_needs_this_machine_to_have_it():
    asked = []
    cap = Capture("screen", verdict=GOOD, build=26300, available=lambda: asked.append(1) or (True, ""), screen=Screen)
    assert cap.in_use == "screen" and asked == []
    cap, *_ = make("window", verdict=None, available=(False, "Windows build 17763：要 1903（18362）或更新"))
    assert cap.in_use == "screen" and "17763" in cap.reason
    cap, *_ = make("window", verdict=None)
    assert cap.in_use == "window" and not cap.reads_covered  # forced: used, but a covered game is not read unchecked
    cap, *_ = make("nonsense", verdict=None)
    assert cap.requested == "auto" and cap.in_use == "screen"


def test_a_failing_window_capture_gives_the_screen_grab_and_rests_a_minute_on_that_window():
    cap, events, screen, windows, clock = make(script=[WgcError("no frame from the window within 0.10 s")])
    frame = cap.grab(WIN)
    assert frame.method == "screen" and screen.grabs == 1 and windows[0].closed and cap.fallbacks == 1
    fallback = [f for k, f in events if f.get("event") == "fallback"]
    assert fallback == [{"event": "fallback", "method": "screen", "reason": "window capture failed: no frame from the window within 0.10 s",
                         "retry_s": C.RETRY_S, "fallbacks": 1}]
    clock[0] = C.RETRY_S - 1
    assert cap.grab(WIN).method == "screen" and len(windows) == 1  # resting
    other = WindowInfo(**{**WIN.__dict__, "hwnd": 12})
    assert cap.grab(other).method == "window" and len(windows) == 2  # a new game window is tried at once
    assert [f["event"] for k, f in events][-1] == "window_back"


def test_every_fallback_is_said_with_its_reason_and_the_same_one_on_one_window_once_a_rest():
    """A black frame, then after the rest the window gone, then a new game window failing at once: three fallbacks,
    three records, each with its reason. Two windows taking turns with the same failure are said once a rest each."""
    scripts = [[0], [WgcClosed("the window is gone")], [WgcError("no frame from the window within 0.10 s")]]
    events, clock = [], [0.0]
    cap = Capture("auto", verdict=GOOD, build=26300, machine="m1", describe=like, available=lambda: (True, ""), screen=Screen,
                  window=lambda: Window(scripts.pop(0) if scripts else [WgcError("again")]), on_event=lambda k, **f: events.append(f),
                  visible=lambda w: 1.0, uncovered=lambda w: np.ones((9, 16), bool), clock=lambda: clock[0])
    other = WindowInfo(**{**WIN.__dict__, "hwnd": 12})
    assert cap.grab(WIN).method == "screen"
    clock[0] = C.RETRY_S + 1
    assert cap.grab(WIN).method == "screen"
    assert cap.grab(other).method == "screen" and cap.fallbacks == 3
    said = [(f["reason"], f["fallbacks"]) for f in events if f.get("event") == "fallback"]
    assert said == [("window capture black where the screen is not", 1), ("window capture failed: the window is gone", 2),
                    ("window capture failed: no frame from the window within 0.10 s", 3)]
    for _ in range(10):  # the two windows take turns, each failing "again" at once
        clock[0] += 1
        cap.grab(WIN)
        cap.grab(other)
    again = [f for f in events if f.get("event") == "fallback" and f["reason"].endswith("again")]
    assert cap.fallbacks == 23 and len(again) == 2  # once for each window in this minute


def test_after_the_rest_the_window_capture_is_tried_again_and_its_return_is_said_once():
    cap, events, screen, windows, clock = make(script=[WgcClosed("the window is minimized")])
    cap.grab(WIN)
    clock[0] = C.RETRY_S + 1
    assert cap.grab(WIN).method == "window" and cap.grab(WIN).method == "window"
    assert [f["event"] for k, f in events] == ["method", "fallback", "window_back"]


def test_a_black_window_capture_where_the_screen_shows_the_game_falls_back():
    cap, events, screen, windows, _ = make(script=[0])
    assert cap.grab(WIN).method == "screen" and "black where the screen is not" in events[-1][1]["reason"]


def test_a_black_window_capture_is_a_fade_when_the_screen_is_black_too_our_strip_aside():
    # the screen grab is black but for our strip's light (its rect is blanked before judging)
    strip = (0, 0, 16, 9)

    class StripLit(Screen):
        def grab(self, win):
            img = image(0)
            img[0:9, 0:16] = 200
            return Frame(image=img, ts=1.0, window=win)

    events, windows = [], []
    cap = Capture("auto", verdict=GOOD, build=26300, describe=like, available=lambda: (True, ""), screen=StripLit,
                  window=lambda: windows.append(Window([0])) or windows[-1], on_event=lambda k, **f: events.append(f),
                  covering=lambda: strip, visible=lambda w: 1.0, uncovered=lambda w: np.ones((9, 16), bool))
    frame = cap.grab(WIN)
    assert frame.method == "window" and frame.is_black and not [e for e in events if e.get("event") == "fallback"]


def test_a_black_window_capture_is_a_fade_whatever_another_window_lights_over_part_of_the_game():
    """A fade while another window is over a corner of the game (less than min_visible covers): the screen is lit
    only where that window is, which is not judged; lit where the game itself is on top, it falls back."""
    class CornerLit(Screen):
        def grab(self, win):
            img = image(0)
            img[0:9, 48:64] = 220  # the top-right cell of a 4 x 4 grid
            return Frame(image=img, ts=1.0, window=win)

    mask = np.ones((4, 4), bool)
    mask[0, 3] = False  # another window is on top there
    for judged, falls_back in ((mask, False), (np.ones((4, 4), bool), True)):
        events, windows = [], []
        cap = Capture("auto", verdict=GOOD, build=26300, machine="m1", describe=like, available=lambda: (True, ""), screen=CornerLit,
                      window=lambda: windows.append(Window([0])) or windows[-1], on_event=lambda k, **f: events.append(f),
                      visible=lambda w: 0.9, uncovered=lambda w, m=judged: m)
        assert (cap.grab(WIN).method == "screen") is falls_back
        assert bool([e for e in events if e.get("event") == "fallback"]) is falls_back
    assert C.black_where(image(0), np.zeros((4, 4), bool))  # nothing to judge by: not taken for a lit screen


def test_a_window_resized_between_lookup_and_grab_gives_one_screen_grab_without_a_rest_and_twice_running_falls_back():
    cap, events, screen, windows, clock = make(script=[C.Resized("captured 64x36, the window was 80x45"), 60,
                                                       C.Resized("captured 64x36, the window was 80x45"),
                                                       C.Resized("captured 64x36, the window was 80x45")])
    assert cap.grab(WIN).method == "screen" and cap.reads_covered and cap.fallbacks == 0  # this look only
    assert cap.grab(WIN).method == "window" and len(windows) == 1 and not windows[0].closed  # same session
    assert cap.grab(WIN).method == "screen" and cap.fallbacks == 0
    assert cap.grab(WIN).method == "screen" and cap.fallbacks == 1 and not cap.reads_covered  # twice running: it does not fit
    assert [f["reason"] for k, f in events if f.get("event") == "fallback"] == ["window capture failed: captured 64x36, the window was 80x45"]


def test_a_black_window_capture_of_a_covered_game_cannot_be_judged_by_the_screen_and_is_kept():
    cap, events, screen, windows, _ = make(script=[0], visible=lambda w: 0.2)
    frame = cap.grab(WIN)
    assert frame.method == "window" and frame.is_black and screen.grabs == 0


def test_a_stale_window_capture_of_a_game_not_in_front_is_said_when_it_starts_and_when_it_ends():
    behind = WindowInfo(**{**WIN.__dict__, "foreground": False})  # another window has the focus: the game may stop drawing
    cap, events, *_ = make(script=[("age", 5.0), ("age", 6.0), ("age", 0.01)])
    for _ in range(3):
        assert cap.grab(behind).method == "window"
    said = [f for k, f in events if f.get("event") in ("stale", "fresh")]
    assert said == [{"event": "stale", "age": 5.0}, {"event": "fresh", "age": 0.0}] and cap.fallbacks == 0


def test_a_stale_window_capture_while_the_game_is_in_front_falls_back_and_marks_an_automatic_verdict_failed(tmp_path):
    """The game in front and uncovered draws: a frame seconds old there means the capture gets none of it. A verdict the
    live loop made by itself is written back failed (checked again next game); one made by hand is left as it is."""
    path = tmp_path / C.VERDICT_NAME
    for made, invalidated in (("auto", True), ("hand", False)):
        save_verdict({**GOOD, "made": made}, path)
        events, windows = [], []
        cap = Capture("auto", verdict_file=path, build=26300, machine="m1", describe=like, available=lambda: (True, ""), screen=Screen,
                      window=lambda: windows.append(Window([("age", C.STALE_S + 2)])) or windows[-1],
                      on_event=lambda k, **f: events.append(f), visible=lambda w: 1.0)
        assert cap.grab(WIN).method == "screen" and cap.fallbacks == 1 and windows[0].closed
        assert [f["reason"] for f in events if f.get("event") == "fallback"] == ["window capture stale (5.0 s) while the game is in front"]
        v = load_verdict(path)
        assert (v["window_ok"] is False) is invalidated and cap.invalidations == int(invalidated)
        if invalidated:
            assert v["failed"] == [C.MISMATCHES["stale"]] and v["invalidated"]["kind"] == "stale"
            assert [f["mismatch"] for f in events if f.get("event") == "invalidated"] == ["stale"]
            cap.grab(WIN)  # the next look reads the file again: the screen grab, and why
            assert cap.in_use == "screen" and "后来用的时候对不上" in cap.reason and "下一局对局中会自己再查" in cap.reason


@pytest.mark.parametrize("kind", ["black", "size"])
def test_the_other_mismatches_mark_an_automatic_verdict_failed_too(tmp_path, kind):
    path = tmp_path / C.VERDICT_NAME
    save_verdict({**GOOD, "made": "auto"}, path)
    script = [0] if kind == "black" else [C.Resized("captured 64x36, the window was 80x45")] * 2
    events = []
    cap = Capture("auto", verdict_file=path, build=26300, machine="m1", describe=like, available=lambda: (True, ""), screen=Screen,
                  window=lambda: Window(list(script)), on_event=lambda k, **f: events.append(f), visible=lambda w: 1.0,
                  uncovered=lambda w: np.ones((9, 16), bool))
    cap.grab(WIN)
    cap.grab(WIN)
    v = load_verdict(path)
    assert v["window_ok"] is False and v["failed"] == [C.MISMATCHES[kind]] and cap.invalidations == 1
    assert not C.verdict_allows(v, 26300, machine="m1", window=DESC)[0]


def test_a_window_capture_that_merely_cannot_start_or_whose_game_closed_keeps_the_verdict(tmp_path):
    """Not a mismatch: the game closing at a game's end, a session that does not start. The fallback rests, the
    verdict stays."""
    path = tmp_path / C.VERDICT_NAME
    save_verdict({**GOOD, "made": "auto"}, path)
    for failure in (WgcClosed("the window is gone"), WgcError("window capture could not start")):
        cap = Capture("auto", verdict_file=path, build=26300, machine="m1", describe=like, available=lambda: (True, ""), screen=Screen,
                      window=lambda f=failure: Window([f]), visible=lambda w: 1.0)
        assert cap.grab(WIN).method == "screen" and cap.fallbacks == 1 and cap.invalidations == 0
    assert load_verdict(path)["window_ok"] is True


def test_the_strip_seen_in_the_window_capture_is_looked_for_once_a_spot_interval_and_is_a_mismatch(tmp_path):
    """While the window capture is in use and the game in front, a screen grab beside it every SPOT_EVERY_S where our
    strip is whole and on top: the window capture as alike as the screen there shows the strip."""
    path = tmp_path / C.VERDICT_NAME
    save_verdict({**GOOD, "made": "auto"}, path)
    strip = (0, 0, 16, 9)

    class StripScreen(Screen):
        def grab(self, win):
            self.grabs += 1
            img = image(60)
            img[0:9, 0:16] = 200  # the strip on the screen
            return Frame(image=img, ts=1.0, window=win)

    class Leaky(Window):
        leak = False

        def grab(self, win):
            f = super().grab(win)
            if Leaky.leak:
                f.image[0:9, 0:16] = 200
            return f

    clock, screens = [0.0], []
    cap = Capture("auto", verdict_file=path, build=26300, machine="m1", describe=like, available=lambda: (True, ""),
                  screen=lambda: screens.append(StripScreen()) or screens[-1], window=lambda: Leaky([]), visible=lambda w: 1.0,
                  strip=lambda: strip, clock=lambda: clock[0])
    assert cap.grab(WIN).method == "window" and not screens  # the check that let it in has just looked
    clock[0] = C.SPOT_EVERY_S
    assert cap.grab(WIN).method == "window" and screens[0].grabs == 1  # looked: the game there, not the strip
    clock[0] = C.SPOT_EVERY_S + 1
    assert cap.grab(WIN).method == "window" and screens[0].grabs == 1  # not again before the next interval
    Leaky.leak = True
    clock[0] = 2 * C.SPOT_EVERY_S
    assert cap.grab(WIN).method == "screen" and cap.invalidations == 1
    assert load_verdict(path)["failed"] == [C.MISMATCHES["strip"]]


def test_the_window_grabber_keeps_one_session_per_window_and_says_what_it_cannot_give():
    made = []

    class Session:
        def __init__(self, hwnd):
            self.hwnd, self.closed, self.age_s, self.fail = hwnd, False, 0.02, None
            made.append(self)

        def grab(self):
            if self.fail:
                raise self.fail
            return image()

        def close(self):
            self.closed = True

    g = WindowGrabber(session=Session)
    f = g.grab(WIN)
    assert f.method == "window" and f.image.shape == (36, 64, 3) and f.age == pytest.approx(0.02) and g.session is made[0]
    g.grab(WIN)
    assert len(made) == 1
    w99 = WindowInfo(**{**WIN.__dict__, "hwnd": 99})
    g.grab(w99)
    assert len(made) == 2 and made[0].closed
    with pytest.raises(C.Resized):  # resized since the window was looked up
        g.grab(WindowInfo(**{**WIN.__dict__, "hwnd": 99, "width": 80}))
    with pytest.raises(WgcClosed):
        g.grab(WindowInfo(**{**WIN.__dict__, "hwnd": 99, "minimized": True}))
    made[1].fail = WgcError("device removed")
    with pytest.raises(WgcError):
        g.grab(w99)
    assert made[1].closed and g.session is None  # the next grab starts a new session
    g.grab(w99)
    assert len(made) == 3
    g.close()
    assert made[2].closed


def test_the_verdict_file_round_trips_and_a_broken_one_is_no_verdict(tmp_path):
    path = tmp_path / "data" / C.VERDICT_NAME
    assert load_verdict(path) is None
    save_verdict(GOOD, path)
    assert load_verdict(path) == GOOD
    path.write_text("{not json", encoding="utf-8")
    assert load_verdict(path) is None
    path.write_text("[1, 2]", encoding="utf-8")
    assert load_verdict(path) is None
    assert verdict_allows(GOOD, 26300)[:2] == (True, True) and verdict_allows(GOOD, None)[:2] == (True, True)


@pytest.mark.parametrize("bad", [{"windows_build": "26300"}, {"windows_build": True}, {"windows_build": None},
                                 {"window_ok": "yes"}, {"window_ok": 1}, {"background_ok": "yes"}, {"game_window": None},
                                 {"game_window": {"size": [64, 36], "class": "UnrealWindow"}}, {"machine": 5}])
def test_a_verdict_not_as_the_check_writes_it_allows_nothing_and_says_so(bad):
    allowed, background, why = verdict_allows({**GOOD, **bad}, 26300)
    assert (allowed, background) == (False, False) and "格式不对" in why and "selfcheck --capture" in why


def test_the_screen_method_needs_nothing_of_the_window_capture(monkeypatch):
    """capture.method: screen is the way back to the screen grab alone: it must work where cloudpeak.wgc cannot even
    be imported, and reads no verdict."""
    import sys

    import cloudpeak

    monkeypatch.setitem(sys.modules, "cloudpeak.wgc", None)  # unimportable
    monkeypatch.delattr(cloudpeak, "wgc", raising=False)
    monkeypatch.setattr(C, "load_verdict", lambda *a: pytest.fail("the screen method read the verdict"))
    screen = Screen()
    cap = C.open_capture({"capture": {"method": "screen"}}, screen=lambda: screen)
    assert cap.in_use == "screen" and cap.grab(WIN).method == "screen" and screen.grabs == 1
    assert C.windows_build() == (sys.getwindowsversion().build if sys.platform == "win32" else None)


def test_the_verdict_file_stays_out_of_git():
    """The verdict is of this machine's game: committed and published, it would turn the window capture on for a
    clone on the same Windows build that never checked its own game."""
    import shutil
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    name = f"data/{C.VERDICT_NAME}"
    assert "/data/" in (root / ".gitignore").read_text(encoding="utf-8").splitlines()  # all of data/, the verdict with it
    git = shutil.which("git")
    if git and (root / ".git").exists():
        assert subprocess.run([git, "check-ignore", "-q", name], cwd=root).returncode == 0


def test_open_capture_reads_the_method_from_the_config_and_the_verdict_from_the_home(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "verdict_path", lambda: tmp_path / C.VERDICT_NAME)
    cfg = {"capture": {"method": "auto", "min_visible": 0.75}}
    assert C.open_capture(cfg, available=lambda: (True, ""), build=26300).in_use == "screen"
    save_verdict({**GOOD, "machine": C.machine_id()}, tmp_path / C.VERDICT_NAME)
    assert C.open_capture(cfg, available=lambda: (True, ""), build=26300).in_use == "window"  # this machine's, by default
    save_verdict(GOOD, tmp_path / C.VERDICT_NAME)  # another machine's ("m1")
    assert C.open_capture(cfg, available=lambda: (True, ""), build=26300).in_use == "screen"
    assert C.open_capture({"capture": {"method": "screen"}}, build=26300).in_use == "screen"


# ------------------------------------------------------------------ the live loop with a window capture


class Covered:
    """A grabber whose game is read while covered (the window capture after a passed in-game check)."""

    reads_covered = True

    def __init__(self, age=0.0):
        self.age, self.grabs = age, 0

    def grab(self, win):
        self.grabs += 1
        return Frame(image=np.full((2160, 3840, 3), 60, dtype=np.uint8), ts=100.0, window=win, method="window", age=self.age)


def test_a_covered_game_is_read_only_through_a_capture_that_reads_it_and_the_strip_still_steps_aside(tmp_path, monkeypatch):
    mon, _ = make_monitor(tmp_path, monkeypatch)
    monkeypatch.setattr(live_mod, "visible_fraction", lambda *a, **k: 0.1)  # a browser in front of the game
    from test_games_live import FakeGrabber

    mon._tick(FakeGrabber())
    assert mon._status["message"] == live_mod.MSG_HIDDEN and not mon._game_visible
    grabber = Covered()
    mon._tick(grabber)
    assert grabber.grabs == 1 and mon._status["message"] == "正常" and mon._status["visible"]
    assert not mon._game_visible  # the strip steps aside while the game is covered


def test_a_window_capture_whose_game_stopped_drawing_is_not_read(tmp_path, monkeypatch):
    mon, _ = make_monitor(tmp_path, monkeypatch)
    mon._tick(Covered(age=C.STALE_S + 1))
    assert mon._status["message"] == live_mod.MSG_STALE and not mon._status["visible"]
    mon._tick(Covered(age=0.01))
    assert mon._status["message"] == "正常"


def test_the_session_says_which_capture_it_uses_and_why(tmp_path, monkeypatch):
    from test_games_live import FakeGrabber

    mon, _ = make_monitor(tmp_path, monkeypatch)
    for name in ("load_stats_bundle", "check_sheets", "load_blitz_bundle", "backfill_games", "load_icons"):
        monkeypatch.setattr(mon, name, lambda: None)
    monkeypatch.setattr(live_mod, "ScreenGrabber", lambda: type("G", (FakeGrabber,), {"close": lambda self: None})())
    monkeypatch.setattr(C, "verdict_path", lambda: tmp_path / "none.json")
    monkeypatch.setattr(mon, "_step", lambda grabber: (grabber.grab(live_mod.find_game_window()), mon._stop.set()))
    mon.run()
    rows = [json.loads(line) for line in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    kinds = [r["type"] for r in rows]
    assert kinds.index("session_start") < kinds.index("capture") < kinds.index("session_end")
    rec = next(r for r in rows if r["type"] == "capture")
    assert rec["event"] == "method" and rec["requested"] == "auto" and rec["method"] == "screen" and "selfcheck --capture" in rec["reason"]


def test_selfcheck_on_the_game_window_captures_it_as_the_live_loop_does_and_says_how(monkeypatch):
    import cloudpeak.selfcheck as sc

    opened = []
    monkeypatch.setattr("cloudpeak.winutil.find_game_window", lambda *a, **k: WIN)

    def fake_open(cfg, **kw):
        opened.append(cfg["capture"]["method"])
        return Capture("auto", verdict=GOOD, build=26300, describe=like, available=lambda: (True, ""), screen=Screen,
                       window=lambda: Window([]))

    monkeypatch.setattr(C, "open_capture", fake_open)
    image, title = sc.grab_game({"capture": {"method": "auto", "window_titles": ["TFT"], "window_classes": ["UnrealWindow"]}})
    assert opened == ["auto"] and image.shape == (36, 64, 3) and title == "当前游戏窗口（按窗口截）"


def test_a_resting_window_capture_reads_no_covered_game_and_a_screen_frame_of_a_covered_game_is_not_read(tmp_path, monkeypatch):
    cap, *_ = make(script=[WgcError("gone")])
    assert cap.reads_covered
    cap.grab(WIN)
    assert not cap.reads_covered  # resting: the screen grab would read whatever covers the game

    class FellBack(Covered):
        def grab(self, win):
            return Frame(image=np.full((2160, 3840, 3), 60, dtype=np.uint8), ts=100.0, window=win)  # the screen's

    mon, _ = make_monitor(tmp_path, monkeypatch)
    monkeypatch.setattr(live_mod, "visible_fraction", lambda *a, **k: 0.1)
    mon._tick(FellBack())
    assert mon._status["message"] == live_mod.MSG_HIDDEN and not mon._status["visible"]


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="the window manager of Windows")
def test_describe_window_names_a_real_window_of_ours_and_a_gone_one_matches_nothing():
    from test_wgc import _window

    win = _window(320, 200, captured=False)  # below every monitor, never activated; skips without a desktop or GPU
    try:
        info = WindowInfo(hwnd=win.hwnd, pid=0, title="", cls="CloudpeakWgcTest", left=0, top=0, width=320, height=200,
                          minimized=False, foreground=False)
        d = C.describe_window(info)
        assert d["client_offset"] == [0, 0] and type(d["dpi"]) is int and d["dpi"] >= 96 and d["size"] == [320, 200]
        assert d["class"] == "CloudpeakWgcTest" and set(d) == set(C.WINDOW_KEYS)
    finally:
        win.close()
    gone = C.describe_window(info)
    assert gone["client_offset"] is None  # a verdict never holds for it
    assert not verdict_allows({**GOOD, "game_window": d}, 26300, window=gone)[0]


def test_a_verdict_written_while_the_panel_runs_is_used_from_the_next_grab_without_a_restart(tmp_path):
    """selfcheck --capture run while the live loop is open: the next look reads the new verdict (and one removed or
    failed later), and the timeline says each change."""
    path = tmp_path / C.VERDICT_NAME
    events, windows = [], []
    cap = Capture("auto", verdict_file=path, build=26300, machine="m1", describe=like, available=lambda: (True, ""),
                  screen=Screen, window=lambda: windows.append(Window([])) or windows[-1],
                  on_event=lambda k, **f: events.append(f), visible=lambda w: 1.0)
    assert cap.in_use == "screen" and cap.grab(WIN).method == "screen"
    save_verdict(GOOD, path)
    assert cap.grab(WIN).method == "window" and cap.reads_covered and "可用" in cap.reason
    assert cap.grab(WIN).method == "window" and len(windows) == 1  # read once: nothing changed since
    save_verdict({**GOOD, "window_ok": False, "failed": ["没有黄框"]}, path)
    assert cap.grab(WIN).method == "screen" and "没有黄框" in cap.reason and windows[0].closed
    path.unlink()
    assert cap.grab(WIN).method == "screen" and "还没在对局里查过" in cap.reason
    said = [(f["method"], f["reason"][:12]) for f in events if f.get("event") == "method"]
    assert [m for m, _ in said] == ["screen", "window", "screen", "screen"]


def test_open_capture_watches_the_homes_verdict_file(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "verdict_path", lambda: tmp_path / C.VERDICT_NAME)
    cap = C.open_capture({"capture": {"method": "auto"}}, available=lambda: (True, ""), build=26300, machine="m1",
                         describe=like, screen=Screen, window=lambda: Window([]))
    assert cap.grab(WIN).method == "screen"
    save_verdict(GOOD, tmp_path / C.VERDICT_NAME)
    assert cap.grab(WIN).method == "window"


def test_the_live_loop_asks_reads_covered_for_this_game_window_not_the_last_one(tmp_path, monkeypatch):
    """Checked on a 64x36 game; the game is now 1280x720 and covered: reads_covered is decided for this window
    before the live loop asks it (capture.method window: the window capture, but a covered game is not read)."""
    mon, _ = make_monitor(tmp_path, monkeypatch)
    big = WindowInfo(**{**WIN.__dict__, "width": 1280, "height": 720})
    monkeypatch.setattr(live_mod, "find_game_window", lambda *a, **k: big)
    monkeypatch.setattr(live_mod, "visible_fraction", lambda *a, **k: 0.1)  # a browser in front of the game
    cap, events, screen, windows, _ = make("window")
    cap.follow(WIN)
    assert cap.reads_covered  # as decided for the window checked
    mon._tick(cap)
    assert not cap.reads_covered and windows == [] and screen.grabs == 0 and mon._status["message"] == live_mod.MSG_HIDDEN
    minimized = WindowInfo(**{**big.__dict__, "minimized": True})
    monkeypatch.setattr(live_mod, "find_game_window", lambda *a, **k: minimized)
    said = len(events)
    mon._tick(cap)
    assert len(events) == said  # a minimized game is not described (it has no client area): nothing decided or said

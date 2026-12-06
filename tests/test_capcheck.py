"""selfcheck --capture (cloudpeak.capcheck) on injected captures: a fake screen with a fake game window on it and a
fake window capture of it, each told how to misbehave. No window is created and nothing is captured."""

from __future__ import annotations

import json

import numpy as np
import pytest

from cloudpeak import capcheck as K
from cloudpeak import capture as C
from cloudpeak.cli import build_parser
from cloudpeak.winutil import WindowInfo

W, H, X0, Y0 = 320, 180, 100, 60
WIN = WindowInfo(hwnd=7, pid=1, title="TFT", cls="UnrealWindow", left=X0, top=Y0, width=W, height=H, minimized=False, foreground=True)


def game_image(n: int) -> np.ndarray:
    """The game: a static pattern, and a top-bar box that changes every frame it draws."""
    x = np.arange(W)[None, :]
    y = np.arange(H)[:, None]
    img = np.zeros((H, W, 3), dtype=np.uint8)
    img[:, :, 0] = (x * 7) & 255
    img[:, :, 1] = (y * 5) & 255
    img[:, :, 2] = ((x // 16 + y // 16) * 40) & 255
    img[0:8, 110:150] = (n * 37) & 255
    return img


class Session:
    def __init__(self, looks):
        self.looks, self.border_off, self.first_frame_s, self.closed = looks, True, 0.012, False
        self.last_time, self.age_s = None, 0.01

    def grab(self):
        lk = self.looks
        if lk.black or lk.fade > 0:
            lk.fade -= 1
            return np.zeros((H, W, 3), np.uint8)
        drawing = not ((lk.cover_on and lk.stops_when_covered) or (lk.fg_calls_left <= 0 and lk.stops_in_background))
        if drawing:
            lk.drawn += 1
            self.last_time, self.age_s = lk.drawn, 0.01
        else:
            self.age_s = 2.0
        img = game_image(lk.drawn)
        if lk.shift:
            img = np.roll(img, lk.shift, axis=1)
        if lk.leaks_cover and lk.cover_on:
            l, t, w, h = lk.cover_rect
            img[t - Y0:t - Y0 + h, l - X0:l - X0 + w] = (255, 0, 255)
        return img

    def close(self):
        self.closed = True


class Cover:
    def __init__(self, looks, rect):
        self.looks, self.rect = looks, rect

    def __enter__(self):
        self.looks.cover_on, self.looks.cover_rect = True, self.rect
        return self

    def __exit__(self, *exc):
        self.looks.cover_on = False

    def pump(self):
        pass

    def raise_(self):
        self.looks.cover_hidden = max(0, self.looks.cover_hidden - 1)


class Looks(K.Looks):
    def __init__(self, **kw):
        self.black = self.leaks_cover = self.stops_when_covered = self.stops_in_background = self.border_on = False
        self.screen_black = False
        self.shift = self.fade = 0  # fade: the first so many window grabs are black
        self.cover_hidden = 0  # our strip is over the cover until it has been put on top this many times
        self.switch_after = 3  # foreground() calls before you bring another window to the front (None: never)
        self.window = WIN
        self.__dict__.update(kw)
        self.fg_calls_left = self.switch_after if self.switch_after is not None else 10 ** 9
        self.drawn, self.cover_on, self.cover_rect, self.session, self.t = 0, False, None, None, 0.0

    def find_window(self):
        return self.window

    def describe(self, win):
        return C.window_desc(win, (0, 0), 168)

    def start(self, hwnd):
        self.session = Session(self)
        return self.session

    def frame_rect(self, win):
        return (X0, Y0, W, H)

    def screen(self, rect):
        canvas = np.full((400, 600, 3), 30, dtype=np.uint8)  # the desktop
        canvas[Y0:Y0 + H, X0:X0 + W] = 0 if self.screen_black else game_image(self.drawn)
        if self.border_on and self.session is not None and not self.session.closed:
            for sl in ((slice(Y0, Y0 + 3), slice(X0, X0 + W)), (slice(Y0 + H - 3, Y0 + H), slice(X0, X0 + W)),
                       (slice(Y0, Y0 + H), slice(X0, X0 + 3)), (slice(Y0, Y0 + H), slice(X0 + W - 3, X0 + W))):
                canvas[sl] = (0, 200, 255)  # BGR yellow
        if self.cover_on:
            l, t, w, h = self.cover_rect
            canvas[t:t + h, l:l + w] = (255, 0, 255) if not self.cover_hidden else (60, 60, 60)  # (the strip's grey)
        l, t, w, h = rect
        return canvas[t:t + h, l:l + w].copy()

    def uncovered(self, win):
        return np.ones((K.GRID[1], K.GRID[0]), dtype=bool)

    def cover(self, rect):
        return Cover(self, rect)

    def foreground(self):
        self.fg_calls_left -= 1
        return WIN.hwnd if self.fg_calls_left > 0 else 4242

    def covered_share(self, win):
        """``covered``: a share, or a list of the shares the calls give in turn (the last one stays)."""
        c = self.__dict__.get("covered", 0.85)
        if isinstance(c, list):
            return c.pop(0) if len(c) > 1 else c[0]
        return c

    def sleep(self, s):
        self.t += s

    def clock(self):
        self.t += 0.001
        return self.t


def run(tmp_path, monkeypatch, as_json=False, wait_s=30.0, **kw):
    monkeypatch.setattr(C, "verdict_path", lambda: tmp_path / C.VERDICT_NAME)
    out, prompts = [], []
    looks = Looks(**kw)
    code = K.run({}, as_json=as_json, wait_s=wait_s, say=out.append, prompt=prompts.append, looks=looks)
    return code, out, prompts, C.load_verdict(tmp_path / C.VERDICT_NAME), looks


def statuses(verdict):
    return {i["key"]: i["status"] for i in verdict["items"]}


def test_every_item_holds_on_a_game_that_is_captured_well_and_auto_then_uses_the_window_capture(tmp_path, monkeypatch):
    code, out, prompts, v, looks = run(tmp_path, monkeypatch)
    assert code == 0 and looks.session.closed
    assert statuses(v) == {"window": "ok", "same": "ok", "cover": "ok", "covered": "ok", "border": "ok", "background": "ok", "timing": "info"}
    assert v["window_ok"] is True and v["background_ok"] is True and v["failed"] == [] and v["game_window"]["size"] == [W, H]
    assert v["machine"] == C.machine_id() and v["version"] == 2
    assert {k: v["game_window"][k] for k in C.WINDOW_KEYS} == C.window_desc(WIN, (0, 0), 168)  # what the verdict is of
    assert out[0] == f"按窗口截自检：当前游戏窗口（{W}x{H}，无边框，缩放 175%）"
    assert "[成立] 和屏幕截图一样：100.0% 的像素一样（差 24 以内）" in out
    assert any(line.startswith("[成立] 盖住一块不进画面：屏幕截图里 100% 是盖上去的品红色，按窗口截的画面里 0.0%") for line in out)
    assert out[-2].startswith("结论：按窗口截在这台机器的游戏上成立；capture.method 为 auto 时会用它（被挡住、不在前台时也读）")
    assert "不用重启" in out[-2] and "大小、样式、缩放和这次一样时才用" in out[-2]
    assert out[-1].startswith("已记下：")
    assert any("切到前面" in p for p in prompts) and prompts[-1] == "可以切回游戏了" and any("品红色方块" in p for p in prompts)
    cap = C.open_capture({"capture": {"method": "auto"}}, available=lambda: (True, ""), build=v["windows_build"], screen=lambda: None,
                         describe=looks.describe, window=lambda: None)
    assert cap.in_use == "window" and cap.reads_covered
    cap.follow(WIN)  # the window checked
    assert cap.in_use == "window" and cap.reads_covered
    cap.follow(WindowInfo(**{**WIN.__dict__, "width": 2 * W}))  # another size: checked again first
    assert cap.in_use == "screen" and "再跑一次 selfcheck --capture" in cap.reason


def test_a_black_window_capture_fails_the_first_item_and_leaves_the_rest_unchecked(tmp_path, monkeypatch):
    code, out, _, v, _ = run(tmp_path, monkeypatch, black=True)
    assert code == 1 and v["window_ok"] is False and v["failed"] == ["按窗口截得到"]  # only the item that failed
    assert v["not_checked"] == ["和屏幕截图一样", "盖住一块不进画面", "被盖住时还在更新", "没有黄框"]
    s = statuses(v)
    assert s["window"] == "failed" and {s[k] for k in ("same", "cover", "covered", "border", "background")} == {"skipped"}
    assert "[不成立] 按窗口截得到：按窗口截到的是黑屏" in out and "        屏幕截图上有画面：游戏的画面不让这样截" in out
    assert any(line.startswith("        要开着游戏查的原因：") for line in out)  # a skipped item says why it needs the game
    assert out[-2] == "结论：按窗口截没有全部成立（按窗口截得到 没过；和屏幕截图一样、盖住一块不进画面、被盖住时还在更新、没有黄框 没查）；auto 继续用屏幕截图"
    assert "没过（按窗口截得到，" in C.verdict_allows(v, v["windows_build"])[2]  # the reason names only it


def test_a_frame_cut_from_the_wrong_place_fails_same_and_says_by_how_much(tmp_path, monkeypatch):
    code, out, _, v, _ = run(tmp_path, monkeypatch, shift=5)
    assert code == 1 and statuses(v)["same"] == "failed"
    assert "[不成立] 和屏幕截图一样：按窗口截的画面相对屏幕错开 5, 0 像素" in out


def test_a_crop_one_pixel_off_fails_same_although_most_pixels_are_alike(tmp_path, monkeypatch):
    """1 px off keeps most pixels within SAME_TOL (here and on real frames): the phase correlation says it."""
    code, out, _, v, _ = run(tmp_path, monkeypatch, shift=1)
    item = next(i for i in v["items"] if i["key"] == "same")
    assert item["status"] == "failed" and item["numbers"]["same_share"] >= K.SAME_MIN and code == 1
    assert item["text"] == "按窗口截的画面相对屏幕错开 1, 0 像素" and item["numbers"]["offsets_px"] == [[1, 0]] * 3
    ok = next(i for i in run(tmp_path, monkeypatch)[3]["items"] if i["key"] == "same")
    assert ok["status"] == "ok" and ok["numbers"]["offsets_px"] == [[0, 0]] * 3 and "没有错开" in ok["detail"]


def test_same_skips_black_frames_compares_only_uncovered_cells_and_needs_one_unmoved_pair():
    looks = Looks()
    session = looks.start(WIN.hwnd)
    client = (X0, Y0, W, H)
    black_screens = [True, True]  # a fade during the first two pairs
    real_screen = looks.screen

    def screen(rect):
        img = real_screen(rect)
        return img * 0 if black_screens and black_screens.pop(0) else img

    looks.screen = screen
    res = {}
    K._same(looks, session, WIN, client, res)
    assert res["same"].status == "ok" and res["same"].numbers["offsets_px"] == [[0, 0]] * 3 and looks.t >= 0.5
    looks.screen = lambda rect: real_screen(rect) * 0  # black all along: nothing compared, not a verdict
    K._same(looks, session, WIN, client, res)
    assert res["same"].status == "skipped" and "一直是黑的" in res["same"].text
    # another window over the left half: in the screen grab only; compared and correlated only where the game shows
    mask = np.zeros((K.GRID[1], K.GRID[0]), bool)
    mask[:, K.GRID[0] // 2:] = True
    looks.uncovered = lambda win: mask

    def covered(rect):
        img = real_screen(rect)
        img[:, : W // 2] = (40, 200, 90)
        return img

    looks.screen = covered
    K._same(looks, session, WIN, client, res)
    assert res["same"].status == "ok" and res["same"].numbers["cells"] == mask.sum() and res["same"].numbers["offsets_px"] == [[0, 0]] * 3


def test_a_fade_while_the_check_starts_is_waited_out(tmp_path, monkeypatch):
    code, out, _, v, _ = run(tmp_path, monkeypatch, fade=4)  # about a second of black frames
    assert code == 0 and statuses(v)["window"] == "ok" and v["window_ok"] is True


def test_both_captures_black_all_along_learn_nothing_exit_2_and_keep_the_last_verdict(tmp_path, monkeypatch):
    """A fade that does not end, or exclusive fullscreen: the screen grab is black too, so nothing is known about the
    window capture; an earlier verdict that passed stays as it was."""
    code, out, _, v, _ = run(tmp_path, monkeypatch)
    assert code == 0 and v["window_ok"] is True
    before = (tmp_path / C.VERDICT_NAME).read_text(encoding="utf-8")
    code, out, _, v, _ = run(tmp_path, monkeypatch, black=True, screen_black=True)
    assert code == 2 and (tmp_path / C.VERDICT_NAME).read_text(encoding="utf-8") == before
    assert "[没法查] 按窗口截得到：两种截法都是黑的（5 秒里一直是）" in out
    assert out[-1] == "结论：这次没查完（按窗口截得到、和屏幕截图一样、盖住一块不进画面、被盖住时还在更新、没有黄框 没法查），没写结论，之前的结论不变；换个时候再跑一次"
    code, out, _, v, _ = run(tmp_path, monkeypatch, black=True, screen_black=True, as_json=True)
    data = json.loads(out[-1])
    assert code == 2 and data["saved"] is None and "按窗口截得到" in data["unchecked"]


def test_the_cover_is_put_on_top_again_when_the_strip_went_over_it_and_unseen_it_learns_nothing(tmp_path, monkeypatch):
    code, out, _, v, _ = run(tmp_path, monkeypatch, cover_hidden=1)  # the strip re-asserted its topmost just then
    item = next(i for i in v["items"] if i["key"] == "cover")
    assert code == 0 and item["status"] == "ok" and item["numbers"]["screen_looks"] == 2
    before = (tmp_path / C.VERDICT_NAME).read_text(encoding="utf-8")
    code, out, _, v, _ = run(tmp_path, monkeypatch, cover_hidden=9)
    assert code == 2 and (tmp_path / C.VERDICT_NAME).read_text(encoding="utf-8") == before  # the pass stays
    assert any(x.startswith("[没法查] 盖住一块不进画面：盖上去的窗口没出现在屏幕截图里（置顶了 3 次") for x in out)
    assert out[-1].startswith("结论：这次没查完（盖住一块不进画面 没法查）")
    code, out, _, v, _ = run(tmp_path, monkeypatch, cover_hidden=9, border_on=True)  # an item failed as well: written
    assert code == 1 and v["window_ok"] is False and v["failed"] == ["没有黄框"] and "盖住一块不进画面" in v["not_checked"]


def test_our_window_seen_in_the_window_capture_fails_cover(tmp_path, monkeypatch):
    code, out, _, v, _ = run(tmp_path, monkeypatch, leaks_cover=True)
    assert code == 1 and statuses(v)["cover"] == "failed" and v["window_ok"] is False


def test_a_game_that_stops_drawing_while_covered_fails_covered(tmp_path, monkeypatch):
    code, out, _, v, _ = run(tmp_path, monkeypatch, stops_when_covered=True)
    assert code == 1 and statuses(v)["covered"] == "failed"
    assert any(x.startswith("[不成立] 被盖住时还在更新：2 秒里来了 0 帧新画面") for x in out)


def test_a_yellow_border_fails_border(tmp_path, monkeypatch):
    code, out, _, v, _ = run(tmp_path, monkeypatch, border_on=True)
    assert code == 1 and statuses(v)["border"] == "failed" and statuses(v)["same"] == "ok"
    assert any(x.startswith("[不成立] 没有黄框：截的时候游戏窗口边上有黄框（上、下、左、右边）") for x in out)


def test_a_game_that_stops_in_the_background_keeps_the_window_capture_but_not_reading_it_covered(tmp_path, monkeypatch):
    code, out, _, v, _ = run(tmp_path, monkeypatch, stops_in_background=True)
    assert code == 1 and statuses(v)["background"] == "failed" and v["window_ok"] is True and v["background_ok"] is False
    assert "游戏不在前台时不画新帧：被挡住时照旧不读" in out[-2]
    cap = C.open_capture({"capture": {"method": "auto"}}, available=lambda: (True, ""), build=v["windows_build"], screen=lambda: None)
    assert cap.in_use == "window" and not cap.reads_covered


def test_background_is_unchecked_when_you_keep_the_game_in_front_or_say_wait_0(tmp_path, monkeypatch):
    code, out, _, v, _ = run(tmp_path, monkeypatch, switch_after=None)
    assert code == 0 and statuses(v)["background"] == "skipped" and v["background_ok"] is None and v["window_ok"] is True
    assert "[没法查] 被挡住、不在前台时还在更新：游戏在 30 秒里一直在前台，这项没查" in out
    code, out, prompts, v, _ = run(tmp_path, monkeypatch, wait_s=0)
    assert code == 0 and statuses(v)["background"] == "skipped" and not any("切到前面" in p for p in prompts)


def test_background_is_measured_only_while_the_game_is_covered_as_much_as_the_live_loop_needs_to_read_it_covered(tmp_path, monkeypatch):
    """The game not in front but uncovered (the check started from a terminal on another monitor) proves nothing
    about a covered game: unchecked, and no reading of a covered game. Covered enough once you put a window over it:
    measured."""
    code, out, prompts, v, _ = run(tmp_path, monkeypatch, switch_after=0, covered=0.0)
    s = statuses(v)
    assert s["background"] == "skipped" and v["background_ok"] is None and v["window_ok"] is True and code == 0
    assert "[没法查] 被挡住、不在前台时还在更新：别的窗口在前面，但游戏只被挡住 0%，这项没查" in out
    assert any("挡住游戏至少 25%" in p for p in prompts)
    item = next(i for i in v["items"] if i["key"] == "background")
    assert item["numbers"] == {"covered_share": 0.0, "covered_needed": 0.25}
    cap = C.open_capture({"capture": {"method": "auto"}}, available=lambda: (True, ""), build=v["windows_build"], screen=lambda: None)
    assert cap.in_use == "window" and not cap.reads_covered
    code, out, prompts, v, _ = run(tmp_path, monkeypatch, switch_after=0, covered=[0.0, 0.0, 0.1, 1.0])  # you cover it while it waits
    assert statuses(v)["background"] == "ok" and v["background_ok"] is True and code == 0
    assert next(i for i in v["items"] if i["key"] == "background")["numbers"]["covered_share"] == 1.0
    code, out, prompts, v, _ = run(tmp_path, monkeypatch, covered=[0.9, 0.9, 0.9, 0.1])  # uncovered while measured
    assert statuses(v)["background"] == "skipped" and any("又回到前台或露出来了" in x for x in out)
    monkeypatch.setattr(C, "verdict_path", lambda: tmp_path / C.VERDICT_NAME)
    looks = Looks(covered=0.3)  # min_visible 0.6 in the config: 40 % covered is needed
    K.run({"capture": {"min_visible": 0.6}}, say=[].append, prompt=[].append, looks=looks)
    v = C.load_verdict(tmp_path / C.VERDICT_NAME)
    assert statuses(v)["background"] == "skipped"


def test_without_a_game_window_the_check_cannot_run(tmp_path, monkeypatch):
    code, out, _, v, _ = run(tmp_path, monkeypatch, window=None)
    assert code == 2 and out == ["未找到云顶窗口：开着对局再跑（最好在备战阶段）"] and v is None
    code, out, _, v, _ = run(tmp_path, monkeypatch, window=WindowInfo(**{**WIN.__dict__, "minimized": True}))
    assert code == 2 and "最小化" in out[0]


def test_json_has_every_item_with_why_it_needs_the_game_and_prompts_stay_out_of_it(tmp_path, monkeypatch):
    code, out, prompts, v, _ = run(tmp_path, monkeypatch, as_json=True)
    data = json.loads(out[-1])
    assert code == 0 and len(out) == 1 and prompts
    assert [i["key"] for i in data["items"]] == [i.key for i in K.ITEMS] and all(i["why_game"] for i in data["items"])
    timing = next(i for i in data["items"] if i["key"] == "timing")
    assert set(timing["numbers"]) >= {"window_ms", "screen_ms"} and data["saved"].endswith(C.VERDICT_NAME)


def test_the_pixel_judgements():
    a = np.zeros((90, 160, 3), np.uint8)
    b = a.copy()
    b[:, :80] = 200  # the left half differs
    assert K.same_share(a, b)[0] == pytest.approx(0.5)
    mask = np.zeros((K.GRID[1], K.GRID[0]), bool)
    mask[:, K.GRID[0] // 2:] = True  # only the right half compared
    assert K.same_share(a, b, mask) == (1.0, 90 * 80)
    m = np.zeros((10, 10, 3), np.uint8)
    m[:5] = (255, 0, 255)
    assert K.magenta_share(m) == 0.5 and K.yellow_share(m) == 0.0
    m[:] = (0, 200, 255)
    assert K.yellow_share(m) == 1.0


def test_selfcheck_capture_is_a_flag_of_the_selfcheck_command():
    args = build_parser().parse_args(["selfcheck", "--capture", "--wait", "0", "--json"])
    assert args.capture and args.wait == 0 and args.json and args.path is None
    assert not build_parser().parse_args(["selfcheck"]).capture


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows Graphics Capture")
def test_the_real_looks_run_the_whole_check_on_a_window_of_ours(tmp_path, monkeypatch):
    """RealLooks, what the owner's run uses, on a D3D11 window of the test's own placed below every monitor (nothing
    shows, it is never activated; skips without a desktop, a GPU or the window capture). Only the magenta cover is
    left out (it would show). Every other look runs for real: find_window, describe, frame_rect, start, screen,
    uncovered, foreground, covered_share, close; a missing import or name in any of them fails here, not in a game.
    Below the monitors the screen grab is black, so same and cover cannot be checked there, and nothing covers the
    window, so background is not measured: exit 2, nothing written."""
    from test_wgc import _window

    from cloudpeak.stripwin import game_rect

    win = _window(320, 180)
    try:
        cfg = {"capture": {"window_titles": ["cloudpeak capture test"], "window_classes": [], "min_visible": 0.75}}
        looks = K.RealLooks(cfg)
        shown = []

        class NoCover:  # stands in for CoverWindow, which would put a window on the screen
            def __init__(self, rect):
                shown.append(rect)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                pass

            def pump(self):
                pass

            def raise_(self):
                pass

        monkeypatch.setattr(looks, "cover", NoCover)
        for name, value in (("UPDATE_S", 0.8), ("BACKGROUND_S", 0.4), ("TIMING_GRABS", 3), ("SAME_TRIES", 2)):
            monkeypatch.setattr(K, name, value)
        monkeypatch.setattr(C, "verdict_path", lambda: tmp_path / C.VERDICT_NAME)
        out = []
        try:
            code = K.run(cfg, wait_s=1.0, say=out.append, prompt=lambda text: None, looks=looks, as_json=True)
        finally:
            looks.close()
    finally:
        win.close()
    data = json.loads(out[-1])
    items = {i["key"]: i for i in data["items"]}
    assert not [i for i in data["items"] if i["text"] in ("查的时候出错", "按窗口截中途断了")], data["items"]
    assert items["window"]["status"] == "ok" and items["border"]["status"] == "ok" and items["covered"]["status"] == "ok"
    # below the monitors the window is still what is at its points (uncovered, covered_share 0), the screen grab black
    assert items["background"]["status"] == "skipped" and items["background"]["numbers"]["covered_share"] == 0.0
    assert items["same"]["status"] == "skipped" and "一直是黑的" in items["same"]["text"]
    assert items["cover"]["status"] == "skipped" and items["cover"]["numbers"]["screen_looks"] == K.COVER_TRIES
    assert set(items["timing"]["numbers"]) >= {"window_ms", "screen_ms"}
    assert data["game_window"]["size"] == [320, 180] and data["game_window"]["client_offset"] == [0, 0]
    assert shown == [game_rect((data["game_window"]["frame"][0], data["game_window"]["frame"][1], 320, 180))]
    assert code == 2 and data["saved"] is None and not (tmp_path / C.VERDICT_NAME).exists()

"""The environment check (python -m cloudpeak doctor): what is a fault, what is only said, and the exit status."""

import copy
import socket

import pytest

import cloudpeak.doctor as doctor
from cloudpeak.config import DEFAULTS
from cloudpeak.doctor import BAD, INFO, OK, Row


def test_a_missing_required_package_is_a_fault_a_missing_optional_one_is_not_and_a_version_off_the_lock_is_said(tmp_path):
    lock = tmp_path / "requirements.txt"
    lock.write_text("# pins\nnumpy==2.4.6\nopencv-python-headless==5.1.0.95\nPyYAML==6.0.3\n", encoding="utf-8")
    have = {"numpy": "2.5.0", "opencv-python-headless": "5.1.0.95", "PyYAML": "6.0.3"}
    rows = doctor.check_packages(lock, find=lambda module: None if module in ("cv2", "anthropic") else object(), version=have.get)
    assert rows[0].state == BAD and "opencv-python-headless" in rows[0].detail and "pip install -r requirements.txt" in rows[0].detail
    assert rows[1].label == "可选依赖 anthropic" and rows[1].state == INFO and "requirements-coach.txt" in rows[1].detail
    rows = doctor.check_packages(lock, find=lambda module: object(), version=lambda dist: have.get(dist, "1.0"))
    assert rows[0].state == OK and "numpy 2.5.0（锁定 2.4.6）" in rows[0].detail and "PyYAML" not in rows[0].detail
    assert rows[1].state == OK
    same = doctor.check_packages(lock, find=lambda module: object(), version={**have, "numpy": "2.4.6"}.get)
    assert same[0].state == OK and same[0].detail.endswith("版本和 requirements.txt 一致")
    assert doctor.check_packages(tmp_path / "none.txt", find=lambda module: object(), version=have.get)[0].detail == "9 个必需的包都在"


def test_no_game_open_is_said_and_is_not_a_fault():
    rows = doctor.check_game(copy.deepcopy(DEFAULTS), find_window=lambda titles, classes: None)
    assert [r.state for r in rows] == [INFO] and "没开游戏" in rows[0].detail
    lines, status = doctor.report([Row("Python", OK, "3.11"), *rows])
    assert status == 0 and lines[-1].startswith("都正常") and lines[1].startswith("[--] 游戏窗口：")
    lines, status = doctor.report([Row("图标", BAD, "没有"), *rows])
    assert status == 1 and lines[0] == "[!!] 图标：没有" and lines[-1] == "有 1 项要处理（上面标 !! 的）"


def test_the_screen_reading_rows_name_selfcheck_as_the_item_by_item_check(monkeypatch):
    """doctor's 读屏 row says only that the OCR engine read some lines of a frame; which reading came out and which did
    not is what selfcheck tells, and the row (and the row without a game) names that command."""
    import numpy as np

    import cloudpeak.capture as capture
    import cloudpeak.ocr as ocr
    import cloudpeak.winutil as winutil

    class Grabber:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def grab(self, win):
            return capture.Frame(image=np.full((1080, 1920, 3), 90, np.uint8), ts=0.0, window=win)

    class Engine:
        def __init__(self, *args):
            pass

        def read(self, image, roi, height):
            return ["4-2", "50"]

    monkeypatch.setattr(capture, "ScreenGrabber", Grabber)
    monkeypatch.setattr(ocr, "OcrEngine", Engine)
    monkeypatch.setattr(winutil, "visible_fraction", lambda win: 1.0)
    game = winutil.WindowInfo(hwnd=1, pid=2, title="TFT", cls="UnrealWindow", left=0, top=0, width=1920, height=1080, minimized=False, foreground=True)
    rows = doctor.check_game(copy.deepcopy(DEFAULTS), find_window=lambda titles, classes: game)
    assert [(r.label, r.state) for r in rows] == [("游戏窗口", OK), ("截屏", OK), ("读屏", OK)]
    assert rows[2].detail.startswith("2 行文字，") and "用 python -m cloudpeak selfcheck 逐项看" in rows[2].detail
    none = doctor.check_game(copy.deepcopy(DEFAULTS), find_window=lambda titles, classes: None)
    assert "用 python -m cloudpeak selfcheck 逐项看" in none[0].detail and none[0].state == INFO


def test_the_data_rows_point_at_setup_when_nothing_is_there_and_count_what_is(tmp_path):
    key = "781"  # a set nobody set up in the suite's home
    row, data = doctor.check_setdata(key)
    assert row.state == BAD and data is None and "setup.bat" in row.detail
    for check in (doctor.check_metatft, doctor.check_blitz):
        assert check(key).state == BAD and "cloudpeak setup" in check(key).detail
    assert doctor.check_sheets(key, None).state == BAD
    assert doctor.check_icons(tmp_path).state == BAD and "装备 0" in doctor.check_icons(tmp_path).detail
    for kind, n in (("items", 3), ("augments", 2), ("armory_items", 1)):
        (tmp_path / kind).mkdir()
        for i in range(n):
            (tmp_path / kind / f"{i}.png").write_bytes(b"x")
    (tmp_path / "index.json").write_text("{}", encoding="utf-8")
    assert doctor.check_icons(tmp_path).state == BAD and "只显示名字" in doctor.check_icons(tmp_path).detail  # no portraits yet
    (tmp_path / "champions").mkdir()
    (tmp_path / "champions" / "a.png").write_bytes(b"x")
    # an install from before the HUD icons were fetched: every other icon, no coin and no swords, so no gold
    # and no next-opponent marks read
    no_hud = doctor.check_icons(tmp_path)
    assert no_hud.state == BAD and "cloudpeak icons sync" in no_hud.detail
    assert "界面图标缺 2 个（hud/coins.png、hud/swords.png）：读不到金币、对手标记" in no_hud.detail
    (tmp_path / "hud").mkdir()
    (tmp_path / "hud" / "coins.png").write_bytes(b"x")
    assert "界面图标缺 1 个（hud/swords.png）：读不到对手标记" in doctor.check_icons(tmp_path).detail
    (tmp_path / "hud" / "swords.png").write_bytes(b"x")
    done = doctor.check_icons(tmp_path)
    assert done.state == OK and done.detail == "装备 3，海克斯 2，军械库 1，英雄头像 1，界面图标 2"


def test_icons_the_last_sync_listed_that_are_not_on_disk_are_a_fault_with_how_many_of_what(tmp_path):
    """Some of every kind on disk was "OK": a cache with 100 of 159 item icons and 300 of 367 augment icons
    removed passed, and so did a sync that fetched only a part."""
    import json

    have = {"items": "abc", "augments": "de", "armory_items": "f", "champions": "g", "hud": ["coins", "swords"]}
    for kind, ids in have.items():
        (tmp_path / kind).mkdir()
        for api in ids:
            (tmp_path / kind / f"{api}.png").write_bytes(b"x")
    index = {"source": "s", "fetched_at": "t", **{kind: {api: f"{kind}/{api}.png" for api in ids} for kind, ids in have.items()}}

    def row(idx=index):
        (tmp_path / "index.json").write_text(json.dumps(idx) if isinstance(idx, dict) else idx, encoding="utf-8")
        return doctor.check_icons(tmp_path)

    assert row().state == OK and doctor.icons_not_on_disk(tmp_path) == {}
    # the sync could not fetch two augments and a portrait: its index says which, the row says how many of what
    short = row({**index, "missing": {"items": [], "augments": ["h", "i"], "armory_items": [], "champions": ["j"]}})
    assert short.state == BAD and "还有 3 个不在（海克斯 2，英雄头像 1）" in short.detail and "cloudpeak icons sync" in short.detail
    assert short.detail.startswith("装备 3，海克斯 2，军械库 1，英雄头像 1，界面图标 2；")
    # files removed after a complete sync (an index of before "missing" was written lists them too)
    (tmp_path / "items" / "a.png").unlink()
    (tmp_path / "items" / "b.png").unlink()
    gone = row()
    assert gone.state == BAD and "装备 1，" in gone.detail and "还有 2 个不在（装备 2）" in gone.detail
    assert row("not json").state == OK and row("[]").state == OK  # an index that cannot be read: the counts, as before


def test_edge_is_a_fault_only_when_the_strip_is_wanted(monkeypatch):
    monkeypatch.setattr(doctor.sys, "platform", "win32")
    cfg = copy.deepcopy(DEFAULTS)
    assert doctor.check_edge(cfg, find_edge=lambda: r"C:\x\msedge.exe").state == OK
    missing = doctor.check_edge(cfg, find_edge=lambda: None)
    assert missing.state == BAD and "游戏条开不了" in missing.detail
    cfg["strip"]["enabled"] = False
    assert doctor.check_edge(cfg, find_edge=lambda: None).state == INFO


def test_the_port_is_fine_when_free_or_held_by_the_panel_itself_and_a_fault_when_something_else_holds_it():
    cfg = copy.deepcopy(DEFAULTS)
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen(1)
        cfg["server"]["port"] = held.getsockname()[1]
        assert doctor.check_port(cfg, panel_answers=lambda host, port: True).state == OK
        other = doctor.check_port(cfg, panel_answers=lambda host, port: False)
        assert other.state == BAD and "被别的程序占着" in other.detail
    free = doctor.check_port(cfg, panel_answers=lambda host, port: False)
    assert free.state == OK and free.detail.endswith("空着")


def test_the_ocr_engine_reads_the_drawn_test_card():
    pytest.importorskip("rapidocr")
    row = doctor.check_ocr(copy.deepcopy(DEFAULTS))
    assert row.state == OK and "读出了测试图" in row.detail


def test_the_command_exits_zero_with_everything_there_and_no_game_and_one_when_a_row_is_a_fault(monkeypatch, capsys):
    from cloudpeak import cli

    monkeypatch.setattr(cli, "load_config", lambda: copy.deepcopy(DEFAULTS))
    rows = [Row("静态数据", OK, "有"), Row("游戏窗口", INFO, "没开游戏（正常）")]
    monkeypatch.setattr(doctor, "run", lambda cfg, set_key: rows)
    with pytest.raises(SystemExit) as done:
        cli.main(["doctor"])
    assert done.value.code == 0 and "[--] 游戏窗口：没开游戏（正常）" in capsys.readouterr().out
    rows.append(Row("Edge", BAD, "没找到"))
    with pytest.raises(SystemExit) as done:
        cli.main(["doctor"])
    assert done.value.code == 1 and "[!!] Edge：没找到" in capsys.readouterr().out


def test_the_whole_check_runs_on_an_empty_home_without_raising(monkeypatch):
    """Every row is produced even when nothing is set up (the suite's home has no set 782)."""
    monkeypatch.setattr(doctor, "check_ocr", lambda cfg: Row("OCR 引擎", OK, "skipped here"))
    monkeypatch.setattr(doctor, "check_game", lambda cfg: [Row("游戏窗口", INFO, "没开游戏")])
    monkeypatch.setattr(doctor, "check_port", lambda cfg: Row("面板端口", OK, "空着"))
    rows = doctor.run(copy.deepcopy(DEFAULTS), "782")
    labels = [r.label for r in rows]
    assert labels[:2] == ["Python", "依赖"] and {"静态数据", "专家榜单", "MetaTFT 统计", "Blitz 阵容", "图标", "Edge", "游戏窗口", "面板端口"} <= set(labels)
    assert {"截屏方式", "按窗口截"} <= set(labels)
    assert doctor.report(rows)[1] == 1  # nothing was set up


def test_the_capture_rows_do_not_promise_a_check_the_live_loop_does_not_make():
    """Where the live loop does not check by itself (capture.self_check_off: Windows 10, a border found on this build,
    capture.method not auto), doctor says why and names the manual check instead."""
    from cloudpeak.capture import window_desc
    from cloudpeak.winutil import WindowInfo

    cfg = copy.deepcopy(DEFAULTS)
    rows = doctor.check_capture(cfg, probe=lambda: (True, "Windows build 19045（不能关掉黄框：要 Windows 11）"), verdict=None, build=19045,
                                machine="m1", find_window=lambda: None)
    assert rows[1].detail == ("这台机器能按窗口截（Windows build 19045（不能关掉黄框：要 Windows 11））；在游戏上成不成立还没查过："
                              "这个 Windows（build 19045）按窗口截时关不掉黄框，对局中不自己查（可以开着对局运行 python -m cloudpeak selfcheck --capture 手动查）")
    assert "会自己" not in rows[0].detail and "关不掉黄框" in rows[0].detail
    game = WindowInfo(hwnd=5, pid=1, title="TFT", cls="UnrealWindow", left=0, top=0, width=1920, height=1080, minimized=False, foreground=True)
    border = {"version": 2, "made": "auto", "windows_build": 26300, "machine": "m1", "game_window": window_desc(game, (0, 0), 96),
              "window_ok": False, "background_ok": None, "failed": ["没有黄框"], "checked_at": "2026-11-29 20:00",
              "items": [{"key": "border", "status": "failed"}]}
    rows = doctor.check_capture(cfg, probe=lambda: (True, "Windows build 26300"), verdict=border, build=26300, machine="m1", find_window=lambda: None)
    assert "上次查到按窗口截时游戏窗口边上有黄框，对局中不自己查" in rows[1].detail and "会自己" not in rows[0].detail + rows[1].detail
    rows = doctor.check_capture(cfg, probe=lambda: (True, "Windows build 26301"), verdict=border, build=26301, machine="m1", find_window=lambda: None)
    assert "对局中会自己再查" in rows[1].detail  # another build: checked again
    no_strip = copy.deepcopy(DEFAULTS)
    no_strip["strip"]["enabled"] = False  # nothing to take for the cover
    rows = doctor.check_capture(no_strip, probe=lambda: (True, "Windows build 26300"), verdict=None, build=26300, machine="m1", find_window=lambda: None)
    assert "没开游戏条（strip.enabled: false），没有东西可当遮挡，对局中不自己查" in rows[1].detail and "会自己" not in rows[0].detail
    cfg["capture"]["method"] = "window"
    rows = doctor.check_capture(cfg, probe=lambda: (True, "Windows build 26300"), verdict=None, build=26300, machine="m1", find_window=lambda: None)
    assert "会自己" not in rows[0].detail and "capture.method 不是 auto，对局中不自己查" in rows[0].detail
    assert rows[1].detail == "这台机器能按窗口截（Windows build 26300）；在游戏上成不成立还没查过"


def test_the_capture_rows_say_the_method_in_use_whether_this_machine_can_capture_a_window_and_what_the_game_check_found():
    from cloudpeak.capture import window_desc
    from cloudpeak.winutil import WindowInfo

    cfg = copy.deepcopy(DEFAULTS)
    game = WindowInfo(hwnd=5, pid=1, title="TFT", cls="UnrealWindow", left=0, top=0, width=3840, height=2160, minimized=False, foreground=True)
    good = {"version": 2, "windows_build": 26300, "machine": "m1", "game_window": window_desc(game, (0, 0), 168), "window_ok": True,
            "background_ok": None, "checked_at": "2026-11-28 20:00"}
    rows = doctor.check_capture(cfg, probe=lambda: (True, "Windows build 26300"), verdict=None, build=26300, machine="m1",
                                find_window=lambda: None)
    assert [(r.label, r.state) for r in rows] == [("截屏方式", OK), ("按窗口截", INFO)]
    assert rows[0].detail.startswith("capture.method = auto：用屏幕截图（还没在对局里查过按窗口截") and "selfcheck --capture" in rows[0].detail
    assert rows[1].detail == "这台机器能按窗口截（Windows build 26300）；在游戏上成不成立还没查过：capture.method 为 auto 时对局中会自己查"
    assert "对局中会自己查" in rows[0].detail
    rows = doctor.check_capture(cfg, probe=lambda: (True, "Windows build 26300"), verdict=good, build=26300, machine="m1",
                                find_window=lambda: None)
    assert rows[0].detail.startswith("capture.method = auto：用按窗口截（对局里查过按窗口截，可用（2026-11-28 20:00，3840x2160，无边框，缩放 175%；游戏窗口要和那时一样）")
    assert rows[1].state == OK and rows[1].detail.endswith("；这个结论是手动查的（2026-11-28 20:00）")  # a verdict of before "made": by hand
    auto = {**good, "made": "auto", "background_ok": True, "background_made": "auto", "background_at": "2026-11-28 20:30"}
    rows = doctor.check_capture(cfg, probe=lambda: (True, ""), verdict=auto, build=26300, machine="m1", find_window=lambda: None)
    assert rows[1].detail.endswith("；这个结论是对局中自动查的（2026-11-28 20:00）；被挡住时还画不画是对局中自动量的（2026-11-28 20:30）")
    bad = {**auto, "window_ok": False, "failed": ["按窗口截到黑屏而屏幕上不黑"], "invalidated": {"at": "2026-11-28 21:00", "kind": "black"}}
    rows = doctor.check_capture(cfg, probe=lambda: (True, ""), verdict=bad, build=26300, machine="m1", find_window=lambda: None)
    assert "用屏幕截图（对局中自动查过的按窗口截后来用的时候对不上（按窗口截到黑屏而屏幕上不黑，2026-11-28 21:00）：下一局对局中会自己再查" in rows[0].detail
    assert "2026-11-28 21:00 用的时候对不上了" in rows[1].detail and rows[1].state == INFO
    # with the game open: for that window, as the live loop decides
    same = doctor.check_capture(cfg, probe=lambda: (True, ""), verdict=good, build=26300, machine="m1", find_window=lambda: game,
                                describe=lambda w: window_desc(w, (0, 0), 168))
    assert same[0].detail.startswith("capture.method = auto：用按窗口截") and same[1].state == OK
    titled = doctor.check_capture(cfg, probe=lambda: (True, ""), verdict=good, build=26300, machine="m1", find_window=lambda: game,
                                  describe=lambda w: window_desc(w, (2, 52), 168))
    assert titled[0].detail.startswith("capture.method = auto：用屏幕截图（按窗口截查的是 3840x2160，无边框") and "带标题栏" in titled[0].detail
    assert titled[1].state == INFO and "带标题栏" in titled[1].detail
    other = doctor.check_capture(cfg, probe=lambda: (True, ""), verdict=good, build=26300, machine="m2", find_window=lambda: None)
    assert "用屏幕截图" in other[0].detail and "别的电脑" in other[1].detail
    rows = doctor.check_capture(cfg, probe=lambda: (False, "Windows build 17763：要 1903（18362）或更新"), verdict=good, build=17763,
                                machine="m1", find_window=lambda: None)
    assert "用屏幕截图" in rows[0].detail and rows[1].state == INFO and "17763" in rows[1].detail
    cfg["capture"]["method"] = "screen"
    assert doctor.check_capture(cfg, probe=lambda: (True, ""), verdict=good, build=26300, machine="m1",
                                find_window=lambda: None)[0].detail.startswith("capture.method = screen：用屏幕截图")
    cfg["capture"]["method"] = "windows"
    assert doctor.check_capture(cfg, probe=lambda: (True, ""), verdict=None, build=26300, machine="m1", find_window=lambda: None)[0].state == BAD

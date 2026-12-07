"""The desktop app (cloudpeak.desktop, cloudpeak.firstrun, cloudpeak.tray, cloudpeak.update, cloudpeak.appicon) without
building it: the home rule, one instance, the port, the update check with an injected fetch, the first run's state
machine with fake steps, the first-run page's routes, the server's switch, the tray's menu and actions, the second
start and --quit, the full view's opener. Nothing here opens a window, shows a tray icon, starts Edge or a server,
or reaches the network."""

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import cloudpeak.config as config
import cloudpeak.desktop as desktop
import cloudpeak.firstrun as firstrun
import cloudpeak.tray as tray
import cloudpeak.update as update
from cloudpeak import __version__, appicon
from cloudpeak.bootstrap import Step
from cloudpeak.config import DEFAULTS

REPO = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ the home folder


def test_the_home_is_the_named_folder_else_the_apps_local_app_data_folder_else_the_checkout(tmp_path):
    root = tmp_path / "checkout"
    named = tmp_path / "named"
    local = tmp_path / "local"
    assert config.home_dir({"CLOUDPEAK_HOME": str(named), "LOCALAPPDATA": str(local)}, app=True, root=root) == named.resolve()
    assert config.home_dir({"CLOUDPEAK_HOME": str(named)}, app=False, root=root) == named.resolve()
    assert config.home_dir({"CLOUDPEAK_HOME": "", "LOCALAPPDATA": str(local)}, app=True, root=root) == local.resolve() / "CloudpeakCoach"
    assert config.home_dir({"LOCALAPPDATA": str(local)}, app=False, root=root) == root  # from source: the checkout
    assert config.home_dir({}, app=True, root=root) == Path.home().resolve() / "AppData" / "Local" / "CloudpeakCoach"
    assert not named.exists() and not local.exists()  # naming a home creates nothing
    assert config.is_app() is False  # a checkout has no cloudpeak/_build.py
    assert config.APP_NAME == "CloudpeakCoach"


def test_the_packaged_package_finds_its_home_in_local_app_data(tmp_path):
    """The package as the build ships it (with the _build module the build writes): no variable, the app's folder."""
    pkg = tmp_path / "shipped" / "cloudpeak"
    shutil.copytree(REPO / "cloudpeak", pkg, ignore=shutil.ignore_patterns("__pycache__", "web"))
    (pkg / "_build.py").write_text("APP = True\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("CLOUDPEAK_HOME", "PYTHONPATH")}
    env.update(PYTHONPATH=str(pkg.parent), PYTHONUTF8="1", LOCALAPPDATA=str(tmp_path / "lad"))
    code = "import cloudpeak.config as c; print(c.HOME); print(c.is_app())"
    run = dict(env=env, cwd=tmp_path, capture_output=True, encoding="utf-8", timeout=60, check=True)  # cwd: not the checkout's package
    out = subprocess.run([sys.executable, "-c", code], **run).stdout.split("\n")
    assert Path(out[0]) == (tmp_path / "lad").resolve() / "CloudpeakCoach" and out[1] == "True"
    env["CLOUDPEAK_HOME"] = str(tmp_path / "mine")  # the variable still wins
    out = subprocess.run([sys.executable, "-c", code], **run).stdout.split("\n")
    assert Path(out[0]) == (tmp_path / "mine").resolve()
    assert not (tmp_path / "lad").exists()


# ------------------------------------------------------------------ one instance, the port, the state file


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows named mutex")
def test_only_the_first_instance_of_a_home_owns_the_mutex_until_it_lets_go(tmp_path):
    name = f"Local\\cloudpeak-test-{uuid.uuid4().hex}"
    a, b = desktop.SingleInstance(name), desktop.SingleInstance(name)
    assert a.first and not b.first
    a.release()
    b.release()
    c = desktop.SingleInstance(name)
    assert c.first
    c.release()
    # one instance per home folder: another home has another name, and another window title
    assert desktop.mutex_name(tmp_path / "a") != desktop.mutex_name(tmp_path / "b")
    assert desktop.mutex_name(tmp_path / "a") == desktop.mutex_name(tmp_path / "a")
    assert desktop.window_title(tmp_path / "a").startswith("云巅教练 ")


def test_the_app_takes_its_own_port_or_the_next_free_one_and_never_the_source_versions():
    assert DEFAULTS["app"]["port"] != DEFAULTS["server"]["port"]  # 8780 against live's 8770
    taken = {8780, 8781}
    assert desktop.pick_port("127.0.0.1", 8780, is_free=lambda h, p: p not in taken) == 8782
    assert desktop.pick_port("127.0.0.1", 8780, is_free=lambda h, p: True) == 8780
    assert desktop.pick_port("127.0.0.1", 8780, tries=3, is_free=lambda h, p: False) is None


def test_the_state_file_names_the_running_apps_port(tmp_path):
    path = tmp_path / "data" / "app.json"
    desktop.write_state(path, 1234, 8782)
    assert desktop.read_state(path) == {"pid": 1234, "port": 8782, "version": __version__}
    path.write_text("not json", encoding="utf-8")
    assert desktop.read_state(path) is None and desktop.read_state(tmp_path / "none.json") is None


# ------------------------------------------------------------------ the second start, --quit


def test_a_second_start_asks_the_running_app_for_its_full_view_or_opens_its_port(tmp_path):
    posted = []
    got = desktop.hand_over(tmp_path, find=lambda title: 77, post=lambda hwnd, msg: posted.append((hwnd, msg)) or True,
                            sleep=lambda s: None)
    assert got == "asked" and posted == [(77, tray.WM_APP_OPEN)]
    # its window does not turn up (it is starting, or it was killed): the port it wrote, in the browser
    desktop.write_state(desktop.state_path(), 1, 8783)
    opened = []
    try:
        got = desktop.hand_over(tmp_path, find=lambda title: None, post=lambda h, m: True, wait_s=0, sleep=lambda s: None, browser=opened.append)
    finally:
        desktop.state_path().unlink()
    assert got == "browser" and opened == ["http://127.0.0.1:8783/"]
    assert desktop.hand_over(tmp_path, find=lambda title: None, post=lambda h, m: True, wait_s=0, sleep=lambda s: None,
                             browser=opened.append) == "none"


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows version")
def test_the_app_learns_the_windows_version_without_starting_cmd(monkeypatch):
    """Python 3.11's platform module ran `ver` in cmd.exe (onnxruntime asks on import): a console of its own for a
    process without one, the packaged app. main() makes it take the version Windows gives the process instead."""
    import platform

    monkeypatch.setattr(platform, "_syscmd_ver", platform._syscmd_ver)  # put back after the test
    monkeypatch.setattr(platform, "_uname_cache", None)
    monkeypatch.setattr(desktop, "quit_running", lambda home: 0)
    assert desktop.main(["--quit"]) == 0  # main does it first, whatever it is asked
    started = []
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: started.append(a) or "")
    _release, version, _csd, _ptype = platform.win32_ver()
    assert started == [] and version == "{}.{}.{}".format(*sys.getwindowsversion().platform_version)
    assert platform.system() == "Windows" and platform.release() and started == []


def test_quit_asks_the_running_app_to_close_and_waits_for_it(tmp_path):
    posted = []
    assert desktop.quit_running(tmp_path, find=lambda title: None, post=lambda h, m: posted.append(m)) == 0 and posted == []
    seen = iter([5, 5, None])
    assert desktop.quit_running(tmp_path, find=lambda title: next(seen), post=lambda h, m: posted.append(m) or True, sleep=lambda s: None) == 0
    assert posted == [tray.WM_CLOSE]
    assert desktop.quit_running(tmp_path, find=lambda title: 5, post=lambda h, m: True, wait_s=0.05, sleep=lambda s: None) == 1
    # the window gone is not enough: the process too (its files stay open until it ends), waited for in what is left
    waited = []
    seen = iter([5, None])
    assert desktop.quit_running(tmp_path, find=lambda title: next(seen), post=lambda h, m: True, sleep=lambda s: None,
                                owner=lambda h: "proc", wait_end=lambda p, s: waited.append((p, s)) or True) == 0
    assert waited and waited[0][0] == "proc" and 0 < waited[0][1] <= desktop.QUIT_WAIT_S
    seen = iter([5, None])
    assert desktop.quit_running(tmp_path, find=lambda title: next(seen), post=lambda h, m: True, sleep=lambda s: None,
                                owner=lambda h: "proc", wait_end=lambda p, s: False) == 1
    closed = []  # the window never goes: the handle is closed all the same
    assert desktop.quit_running(tmp_path, find=lambda title: 5, post=lambda h, m: True, wait_s=0.05, sleep=lambda s: None,
                                owner=lambda h: "proc", wait_end=lambda p, s: closed.append(s) or False) == 1 and closed == [0]
    # tray.wait_process on a real process: a child of this test, still running, then ended
    if sys.platform == "win32":
        import ctypes

        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            k32 = ctypes.WinDLL("kernel32")
            k32.OpenProcess.restype = ctypes.c_void_p
            assert tray.wait_process(k32.OpenProcess(0x00100000, False, child.pid), 0.05) is False
            handle = k32.OpenProcess(0x00100000, False, child.pid)
            child.kill()
            assert tray.wait_process(handle, 5) is True
        finally:
            child.kill()
            child.wait()
    assert desktop.parse_args(["--quit"]).quit and desktop.parse_args(["--no-view", "--no-tray"]).no_tray


def test_the_cli_runs_the_app_with_its_flags(monkeypatch):
    from cloudpeak import cli

    got = []
    monkeypatch.setattr(desktop, "main", lambda argv: got.append(argv) or 0)
    with pytest.raises(SystemExit) as exit_:
        cli.main(["app", "--no-view", "--no-tray"])
    assert exit_.value.code == 0 and got == [["--no-view", "--no-tray"]]
    with pytest.raises(SystemExit):
        cli.main(["app", "--selftest", "--no-open"])  # the packaged app's self-test, from a checkout
    assert got[-1] == ["--selftest", "--no-open"]


# ------------------------------------------------------------------ the update check


def test_versions_compare_as_numbers_and_a_pre_release_is_never_newer():
    assert update.version_key("v0.2.0") == (0, 2, 0) and update.version_key(" 1.10 ") == (1, 10)
    assert update.version_key("v0.2.0-rc1") is None and update.version_key(None) is None and update.version_key("latest") is None
    assert update.is_newer("v0.1.10", "0.1.9") and update.is_newer("0.2", "0.1.9") and update.is_newer("1.0.0.1", "1.0")
    assert not update.is_newer("v0.1.0", "0.1.0") and not update.is_newer("0.1", "0.1.0") and not update.is_newer("v0.0.9", "0.1.0")
    assert not update.is_newer("v0.3.0-beta", "0.1.0")


def test_the_check_reads_the_latest_release_and_names_the_installer_of_every_version():
    asked = []

    def fetch(url):
        asked.append(url)
        return {"tag_name": "v9.0.0", "html_url": "https://github.com/Ray0766/cloudpeak-coach/releases/tag/v9.0.0"}

    got = update.check(DEFAULTS["app"]["release_api"], fetch, current="0.1.0")
    assert asked == ["https://api.github.com/repos/Ray0766/cloudpeak-coach/releases/latest"]
    assert got == update.Update("9.0.0", "https://github.com/Ray0766/cloudpeak-coach/releases/tag/v9.0.0")
    assert got.download == "https://github.com/Ray0766/cloudpeak-coach/releases/latest/download/CloudpeakCoach-Setup.exe"
    assert update.check("u", lambda url: {"tag_name": f"v{__version__}"}) is None  # this version
    assert update.check("u", lambda url: {"tag_name": "v9.0.0", "prerelease": True}) is None
    assert update.check("u", lambda url: {"tag_name": "v9.0.0", "draft": True}) is None
    assert update.check("u", lambda url: ["not", "a", "release"]) is None
    assert update.check("u", lambda url: {"tag_name": "v9.0.0"}).page == update.RELEASES_PAGE


def test_the_watch_says_each_new_version_once_and_keeps_quiet_about_failures():
    said, found = [], []
    answers = iter([OSError("offline"), {"tag_name": "v0.0.1"}, {"tag_name": "v9.0.0"}, {"tag_name": "v9.0.0"}, {"tag_name": "v9.1.0"}])

    def fetch(url):
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    watch = update.UpdateWatch("u", found.append, fetch=fetch, current="0.1.0", log=said.append)
    results = [watch.once() for _ in range(5)]
    assert [r.version if r else None for r in results] == [None, None, "9.0.0", "9.0.0", "9.1.0"]
    assert [u.version for u in found] == ["9.0.0", "9.1.0"]  # the same version is said once
    assert said[0].startswith("[update] 没查到新版本（OSError: offline）") and said[1] == "[update] 0.1.0 已是最新"
    # the schedule: a first wait, a check, then the daily wait; a stop during a wait ends it
    waits = []
    calls = iter([False, True])
    watch = update.UpdateWatch("u", found.append, fetch=lambda url: {"tag_name": "v0.0.1"}, log=said.append,
                               wait=lambda s: waits.append(s) or next(calls))
    watch.run()
    assert waits == [update.FIRST_AFTER_S, update.EVERY_S]


def test_the_update_check_is_switched_off_in_config():
    cfg = copy.deepcopy(DEFAULTS)
    assert DEFAULTS["app"]["update_check"] is True
    assert update.update_watch(cfg, lambda u: None).url == DEFAULTS["app"]["release_api"]
    cfg["app"]["update_check"] = False
    assert update.update_watch(cfg, lambda u: None) is None


# ------------------------------------------------------------------ the first run


def _steps(log, fail=(), sets_data=True):
    def step(key, needs=True):
        def run(ctx):
            log.append((key, getattr(ctx.setdata, "patch", ctx.setdata)))
            if key == "setdata" and key not in fail and sets_data:
                ctx.setdata = type("S", (), {"patch": "fresh"})()
            if key in fail:
                raise RuntimeError(f"{key} 断网了")
            return f"{key} 好了"
        return Step(key, f"{key} 的标题", run, f"{key}-cmd", needs_setdata=needs)

    return (step("setdata", needs=False), step("sheets"), step("icons"))


def test_the_first_run_fetches_every_step_and_ends_done():
    ran, ends = [], []
    fr = firstrun.FirstRun(DEFAULTS, "19", "pbe", steps=_steps(ran), have_setdata=lambda: True, on_end=ends.append, threaded=False)
    assert fr.snapshot()["phase"] == "idle" and [r["status"] for r in fr.snapshot()["steps"]] == ["pending"] * 3
    assert fr.start()
    snap = fr.snapshot()
    assert snap["phase"] == "done" and ends == ["done"] and [k for k, _ in ran] == ["setdata", "sheets", "icons"]
    assert [(r["status"], r["text"]) for r in snap["steps"]] == [("ok", "setdata 好了"), ("ok", "sheets 好了"), ("ok", "icons 好了")]
    assert snap["failed"] == [] and snap["rounds"] == 1
    assert not any("重试" in line or line.startswith("[") for line in snap["lines"])  # the console's retry commands are not the page's


def test_a_failed_source_leaves_the_panel_openable_and_a_retry_fetches_only_what_failed():
    ran, ends = [], []
    on_disk = {"have": True}
    steps = _steps(ran, fail={"sheets"})
    fr = firstrun.FirstRun(DEFAULTS, "19", "pbe", steps=steps, have_setdata=lambda: on_disk["have"], on_end=ends.append, threaded=False,
                           load_setdata=lambda: type("S", (), {"patch": "on disk"})())
    fr.start()
    snap = fr.snapshot()
    assert snap["phase"] == "partial" and snap["failed"] == ["sheets"] and ends == ["partial"]
    assert [r["status"] for r in snap["steps"]] == ["ok", "failed", "ok"] and snap["steps"][1]["text"] == "RuntimeError: sheets 断网了"
    ran.clear()
    fr.steps = _steps(ran)  # the network is back
    fr.retry()
    assert ran == [("sheets", "on disk")]  # only the failed step, from the set data on disk
    assert fr.snapshot()["phase"] == "done" and [r["status"] for r in fr.snapshot()["steps"]] == ["ok", "ok", "ok"] and fr.rounds == 2


def test_without_set_data_the_first_run_fails_until_a_retry_gets_it():
    ran = []
    on_disk = {"have": False}
    fr = firstrun.FirstRun(DEFAULTS, "19", "pbe", steps=_steps(ran, fail={"setdata"}), have_setdata=lambda: on_disk["have"],
                           load_setdata=lambda: None, threaded=False)
    fr.start()
    snap = fr.snapshot()
    assert snap["phase"] == "failed" and [r["status"] for r in snap["steps"]] == ["failed", "skipped", "skipped"]
    assert ran == [("setdata", None)]  # the others need the set data: not run
    fr.steps = _steps(ran)
    on_disk["have"] = True
    ran.clear()
    fr.retry()
    assert [k for k, _ in ran] == ["setdata", "sheets", "icons"] and fr.snapshot()["phase"] == "done"


def test_a_fetch_is_not_started_twice():
    fr = firstrun.FirstRun(DEFAULTS, "19", "pbe", steps=_steps([]), have_setdata=lambda: True, threaded=False)
    fr.phase = "fetching"
    assert fr.start() is False and fr.retry() is False
    fr.phase = "done"
    assert fr.start(["nothing"]) is False  # no step chosen


def _page_client(view, actions):
    return TestClient(firstrun.app(view, actions))


def test_the_first_run_page_shows_the_state_and_takes_its_buttons_from_its_own_origin_only():
    did = []
    c = _page_client(lambda: {"phase": "partial", "steps": []}, {"retry": lambda: did.append("retry") or True,
                                                                 "continue": lambda: did.append("continue") or False})
    for path in ("/", "/setup"):
        page = c.get(path)
        assert page.status_code == 200 and "云巅教练" in page.text and page.headers["cache-control"] == "no-cache"
        # served before the panel exists: the one file it loads, the mark, it serves itself at the panel's address
        assert set(re.findall(r'"(/static/[^"]*)"', page.text)) == {"/static/logo.svg"}
    logo = c.get("/static/logo.svg")
    assert logo.status_code == 200 and logo.headers["content-type"] == "image/svg+xml" and logo.headers["cache-control"] == "no-cache"
    assert logo.content == (REPO / "cloudpeak" / "web" / "logo.svg").read_bytes()
    assert c.get("/api/firstrun").json() == {"phase": "partial", "steps": []}
    assert c.post("/api/firstrun/retry", headers={"origin": "http://testserver"}).json() == {"ok": True}
    assert c.post("/api/firstrun/continue").json() == {"ok": False}  # no Origin header: the same rule as the panel's
    assert c.post("/api/firstrun/retry", headers={"origin": "http://evil.example"}).status_code == 403
    assert c.post("/api/firstrun/nothing", headers={"origin": "http://testserver"}).status_code == 404
    assert did == ["retry", "continue"]
    assert c.get("/api/state").status_code == 503  # the panel is not up yet
    assert c.get("/", headers={"host": "rebound.example"}).status_code == 403  # the panel's Host check


def test_the_switch_sends_everything_to_the_first_run_until_the_panel_is_up_and_setup_there_always():
    fallback, panel = object(), object()
    sw = desktop.Switch(fallback, keep=firstrun.ROUTES)
    assert sw.route("/") is fallback and sw.route("/api/state") is fallback
    sw.target = panel
    assert sw.route("/") is panel and sw.route("/api/state") is panel and sw.route("/static/app.js") is panel
    assert sw.route("/setup") is fallback and sw.route("/api/firstrun") is fallback and sw.route("/api/firstrun/retry") is fallback
    assert sw.route("/setupx") is panel


# ------------------------------------------------------------------ the app around them


class _FakeView:
    def __init__(self):
        self.opened, self.closed = [], 0

    def open(self, url, fresh=False):
        self.opened.append((url, fresh))
        return "window"

    def close(self):
        self.closed += 1


class _FakeMonitor:
    def __init__(self):
        self.started = self.stopped = 0

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1


def _app(tmp_path, monkeypatch, steps, have=True, setdata=True):
    from cloudpeak import cli, setdata as setdata_mod
    from fastapi import FastAPI

    monitors = []

    def make_live(cfg, key, sd, host, port, say=None):
        monitors.append(_FakeMonitor())
        web = FastAPI()
        web.state.host_names = set()
        return monitors[-1], web

    monkeypatch.setattr(setdata_mod, "load_setdata", lambda key: (type("S", (), {"patch": "p"})() if setdata else None))
    monkeypatch.setattr(cli, "make_live", make_live)
    monkeypatch.setattr(config, "load_config", lambda: copy.deepcopy(DEFAULTS))
    fr = firstrun.FirstRun(DEFAULTS, "19", "pbe", steps=steps, have_setdata=lambda: have, threaded=False)
    app = desktop.DesktopApp(copy.deepcopy(DEFAULTS), log=lambda line: None, first_run=fr, full_view=_FakeView())
    app.port = 8842
    return app, monitors


def test_the_app_opens_the_panel_after_a_good_fetch_and_says_why_when_it_cannot(tmp_path, monkeypatch):
    app, monitors = _app(tmp_path, monkeypatch, _steps([]))
    assert app.view()["phase"] == "idle" and app.switch.target is None
    app.firstrun.start()  # done -> the panel starts by itself
    assert app.phase == "ready" and app.view()["phase"] == "ready" and app.switch.target is not None and monitors[0].started == 1
    assert app.view()["version"] == __version__ and app.view()["home"] == str(config.HOME)
    assert app.start_panel() is False  # already up
    # 重新取数据: the panel closes, the fetch runs, the panel opens again; the view is loaded anew on /setup
    assert app.refetch() is True
    assert monitors[0].stopped == 1 and monitors[1].started == 1 and app.phase == "ready"
    assert app.full.opened[-1] == ("http://127.0.0.1:8842/setup", True)
    # no set data: the page says so
    app2, _ = _app(tmp_path, monkeypatch, _steps([]), setdata=False)
    assert app2.start_panel() is False and app2.phase == "error" and "没有第 19 赛季的静态数据" in app2.view()["error"]


def test_a_panel_that_did_not_open_can_be_opened_again_from_the_first_run_page(tmp_path, monkeypatch):
    from cloudpeak import cli

    app, monitors = _app(tmp_path, monkeypatch, _steps([]))
    real = cli.make_live
    monkeypatch.setattr(cli, "make_live", lambda *a, **kw: (_ for _ in ()).throw(OSError("端口被占")))
    app.firstrun.start()
    assert app.view()["phase"] == "error" and "OSError" in app.view()["error"] and app.switch.target is None
    monkeypatch.setattr(cli, "make_live", real)
    assert app.start_panel() is True and app.view()["phase"] == "ready"  # the page's 再试一次打开面板 (POST continue)


NODE = shutil.which("node") or next((p for p in (r"C:\Program Files\nodejs\node.exe",) if Path(p).exists()), None)


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_the_first_run_page_offers_what_each_phase_allows_and_a_new_try_when_the_panel_did_not_open():
    views = [{"phase": p, "error": "OSError: 端口被占", "steps": [], "lines": []} for p in ("fetching", "partial", "failed", "error")]
    out = subprocess.run([NODE, str(REPO / "tests" / "js" / "firstrun_page.js"), str(REPO / "cloudpeak" / "web" / "firstrun.html"),
                          json.dumps(views)], capture_output=True, text=True, encoding="utf-8", timeout=60, check=True).stdout
    shown = {v["phase"]: v for v in json.loads(out)}
    assert shown["fetching"]["buttons"] == {} and not shown["fetching"]["bad"]
    assert set(shown["partial"]["buttons"]) == {"retry", "go"} and shown["partial"]["buttons"]["go"]["posts"] == ["/api/firstrun/continue"]
    assert set(shown["failed"]["buttons"]) == {"retry"} and shown["failed"]["buttons"]["retry"]["posts"] == ["/api/firstrun/retry"]
    error = shown["error"]
    assert error["bad"] and "面板没能打开：OSError: 端口被占" in error["say"] and set(error["buttons"]) == {"go"}
    assert error["buttons"]["go"] == {"text": "再试一次打开面板", "posts": ["/api/firstrun/continue"]}
    page = (REPO / "cloudpeak" / "web" / "firstrun.html").read_text(encoding="utf-8")
    assert "3–8 分钟" in page and "4–8 分钟" not in page  # measured: 178, 266, 272, 321 and 456 s
    assert "「重试没成功的」" in shown["failed"]["say"]  # the button's own name (it said 点「重试」)


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_the_first_run_page_offers_a_friends_data_pack_when_the_fetch_did_not_get_everything():
    pack = {"state": "failed", "text": "没导入：数据包是第 18 赛季的"}
    views = [{"phase": "fetching", "steps": [], "lines": []}, {"phase": "partial", "steps": [], "lines": []},
             {"phase": "failed", "steps": [], "lines": []}, {"phase": "failed", "steps": [], "lines": [], "pack": pack},
             {"phase": "partial", "steps": [], "lines": [], "pack": {"state": "working", "text": "正在导入…"}}]
    out = subprocess.run([NODE, str(REPO / "tests" / "js" / "firstrun_page.js"), str(REPO / "cloudpeak" / "web" / "firstrun.html"),
                          json.dumps(views)], capture_output=True, text=True, encoding="utf-8", timeout=60, check=True).stdout
    fetching, partial, failed, refused, working = json.loads(out)
    assert not fetching["pack"]["shown"] and partial["pack"]["shown"] and failed["pack"]["shown"]
    assert "导出数据包" in partial["say"] and "导入朋友发来的数据包" in failed["say"]
    assert refused["pack"] == {"shown": True, "say": "没导入：数据包是第 18 赛季的", "bad": True}
    assert working["pack"] == {"shown": False, "say": "正在导入…", "bad": False} and working["buttons"] == {}


def test_the_first_run_page_takes_a_pack_from_its_own_origin_only():
    got = []
    c = TestClient(firstrun.app(lambda: {"phase": "failed"}, {}, upload=lambda data: got.append(data) or True))
    assert c.post("/api/firstrun/pack", content=b"PK zip", headers={"origin": "http://testserver"}).json() == {"ok": True}
    assert got == [b"PK zip"]
    assert c.post("/api/firstrun/pack", content=b"x", headers={"origin": "http://evil.example"}).status_code == 403
    big = c.post("/api/firstrun/pack", content=b"x", headers={"origin": "http://testserver", "content-length": str(firstrun.PACK_MAX_BYTES + 1)})
    assert big.status_code == 413 and len(got) == 1
    assert TestClient(firstrun.app(lambda: {}, {})).post("/api/firstrun/pack", content=b"x", headers={"origin": "http://testserver"}).status_code == 404


def _friends_pack(tmp_path):
    from cloudpeak import datapack

    from test_datapack import _data

    return Path(datapack.export_pack(tmp_path / "pack.zip", "19", "latest", _data(tmp_path / "theirs"))["path"])


def test_the_tray_imports_a_friends_pack_and_opens_the_panel_with_it(tmp_path, monkeypatch):
    app, monitors = _app(tmp_path, monkeypatch, _steps([], fail={"icons"}))
    app.data_dir = tmp_path / "mine"
    app.firstrun.start()
    assert app.view()["phase"] == "partial" and monitors == []
    pack = _friends_pack(tmp_path)
    app.pick_file = lambda: None  # the dialog cancelled: nothing happens
    assert app.import_pack() is False and app.pack["state"] == "" and not app.data_dir.exists()
    app.pick_file = lambda: str(pack)
    assert app.import_pack() is True
    assert (app.data_dir / "ext/blitz/bundle-19.json").exists() and app.phase == "ready" and monitors[-1].started == 1
    assert app.pack["state"] == "done" and "17 个文件、2 行统计" in app.view()["pack"]["text"]
    # again, with the panel up: it closes for the import and opens again
    assert app.import_pack(pack) is True and monitors[0].stopped == 1 and monitors[-1].started == 1 and app.phase == "ready"
    # a pack of another set: said, nothing changes, the panel stays
    from test_datapack import _pack_with

    assert app.import_pack(_pack_with(tmp_path, manifest={"set": "18"})) is False
    assert app.pack["state"] == "failed" and "第 18 赛季" in app.pack["text"] and app.phase == "ready" and len(monitors) == 2


def test_the_first_run_pages_upload_is_imported_and_its_temp_file_removed(tmp_path, monkeypatch):
    app, monitors = _app(tmp_path, monkeypatch, _steps([], fail={"icons"}))
    app.data_dir = tmp_path / "mine"
    app.firstrun.start()
    threads = []
    monkeypatch.setattr(desktop.threading, "Thread", lambda target, args=(), **kw: threads.append((target, args)) or type("T", (), {"start": lambda self: None})())
    assert app.upload_pack(_friends_pack(tmp_path).read_bytes()) is True
    assert app.busy() and app.upload_pack(b"again") is False  # one at a time
    target, args = threads[0]
    tmp = args[0]
    assert tmp.exists()
    assert target(*args) is True and not tmp.exists() and app.phase == "ready" and app.busy() is False


def test_the_tray_exports_the_pack_into_downloads_and_shows_it(tmp_path, monkeypatch):
    from test_datapack import _data

    shown = []
    app, _ = _app(tmp_path, monkeypatch, _steps([]))
    app.data_dir = _data(tmp_path / "mine")
    app.reveal = shown.append
    out = app.export_pack(tmp_path / "Downloads")
    assert out is not None and out.exists() and shown == [out] and out.name.startswith("云巅教练数据包-第19赛季-")
    assert app.pack["state"] == "done" and "导入数据包" in app.pack["text"]
    app.data_dir = tmp_path / "empty"
    assert app.export_pack(tmp_path / "Downloads") is None and "还没有第 19 赛季的数据" in app.pack["text"]


def test_a_partial_fetch_waits_for_the_player_to_open_the_panel(tmp_path, monkeypatch):
    app, monitors = _app(tmp_path, monkeypatch, _steps([], fail={"icons"}))
    app.firstrun.start()
    assert app.view()["phase"] == "partial" and monitors == [] and app.busy() is False
    assert app.start_panel() is True and app.view()["phase"] == "ready"
    app.quit()
    assert app.full.closed == 1


def test_the_app_runs_without_the_ai_coach_unless_its_package_is_there(monkeypatch):
    import importlib.util

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert desktop.app_config(copy.deepcopy(DEFAULTS))["coach"]["enabled"] is False
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    assert desktop.app_config(copy.deepcopy(DEFAULTS))["coach"]["enabled"] is True


# ------------------------------------------------------------------ the full view's opener


def test_the_full_view_is_an_edge_app_window_of_its_own_profile_else_a_browser_tab(tmp_path, monkeypatch):
    import cloudpeak.stripwin as stripwin

    opened = []
    tab = desktop.FullView(tmp_path / "p", edge="", browser=opened.append)
    assert tab.open("http://127.0.0.1:8842/") == "tab" and opened == ["http://127.0.0.1:8842/"]

    started, jobs = [], []

    class FakeJob:
        def __init__(self):
            jobs.append(self)
            self.pids, self.closed = [], False

        def assign(self, pid):
            self.pids.append(pid)
            return True

        def close(self, terminate):
            self.closed = terminate

    monkeypatch.setattr(stripwin, "_Job", FakeJob)
    popen = lambda cmd, **kw: started.append((cmd, kw["env"])) or _FakeProc(4242)  # noqa: E731
    win = desktop.FullView(tmp_path / "p", edge="msedge.exe", popen=popen)
    monkeypatch.setattr(win, "windows", lambda: [])
    assert win.open("http://127.0.0.1:8842/") == "window"
    cmd, env = started[0]
    assert cmd[0] == "msedge.exe" and "--app=http://127.0.0.1:8842/" in cmd and f"--user-data-dir={tmp_path / 'p'}" in cmd
    assert "--start-maximized" in cmd and "--disable-sync" in cmd and env["TEMP"] == str(tmp_path / "p" / "tmp")
    assert win.root == 4242 and jobs[0].pids == [4242]
    win.close()
    assert jobs[0].closed is True and win.root is None and win.proc is None


class _FakeProc:
    """A launched Edge as subprocess.Popen gives it: ``pid``, ``poll()`` (None while it runs), ``wait(timeout)``."""

    def __init__(self, pid, ends_on_wait=True):
        self.pid, self.code, self.ends_on_wait, self.waited = pid, None, ends_on_wait, []

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        self.waited.append(timeout)
        if self.ends_on_wait:
            self.code = 0
            return 0
        raise subprocess.TimeoutExpired("msedge.exe", timeout)


def test_the_full_view_knows_its_edge_by_the_process_object_so_a_reused_process_id_is_never_taken_for_it(tmp_path, monkeypatch):
    import cloudpeak.stripwin as stripwin

    monkeypatch.setattr(stripwin, "_Job", lambda: type("J", (), {"assign": lambda self, pid: True, "close": lambda self, terminate: None})())
    procs = []
    win = desktop.FullView(tmp_path / "p", edge="msedge.exe", popen=lambda cmd, **kw: procs.append(_FakeProc(4242)) or procs[-1])
    assert win.open("http://127.0.0.1:8842/") == "window" and win._alive() and win.proc is procs[0]
    # the player closed the full view: our Edge ended; Windows gives its id to a new msedge.exe of the player's own
    procs[0].code = 0
    monkeypatch.setattr(stripwin, "_image_name", lambda pid: r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    assert not win._alive() and win.windows() == []  # not ours: its windows are neither brought to the front nor closed
    assert win.open("http://127.0.0.1:8842/") == "window" and len(procs) == 2 and win.proc is procs[1]  # a new Edge of ours


def test_a_fresh_full_view_ends_the_open_edge_and_starts_a_new_one_on_the_page_never_hands_it_to_the_ending_one(tmp_path, monkeypatch):
    """重新取数据 loads /setup anew (refetch: open(fresh=True)). Handing the address to the Edge whose window was just
    closed left no window at all (measured); the Edge is ended and a new one of ours started on the page instead."""
    import cloudpeak.stripwin as stripwin

    jobs, procs, started, closed, focused = [], [], [], [], []

    class FakeJob:
        def __init__(self):
            jobs.append(self)
            self.pids, self.terminated = [], False

        def assign(self, pid):
            self.pids.append(pid)
            return True

        def close(self, terminate):
            self.terminated = terminate

    monkeypatch.setattr(stripwin, "_Job", FakeJob)

    def popen(cmd, **kw):
        started.append((cmd, kw["env"]))
        procs.append(_FakeProc(100 + len(procs)))
        return procs[-1]

    win = desktop.FullView(tmp_path / "p", edge="msedge.exe", popen=popen)
    shown = []
    monkeypatch.setattr(win, "windows", lambda: list(shown) if win._alive() else [])
    monkeypatch.setattr(win, "_post_close", closed.append)
    monkeypatch.setattr(win, "_focus", focused.append)
    now, during_sleep = [1000.0], []
    win.clock = lambda: now[0]

    def sleep(s):
        now[0] += s
        if during_sleep:
            during_sleep.pop(0)()

    win.sleep = sleep
    assert win.open("http://127.0.0.1:8842/") == "window" and win.root == 100
    shown.append(11)  # its window is up
    assert win.open("http://127.0.0.1:8842/") == "focused" and focused == [11] and len(procs) == 1
    assert win.open("http://127.0.0.1:8842/setup", fresh=True) == "window"
    assert closed == [11] and procs[0].waited and jobs[0].terminated  # closed, waited for, then its job ended
    cmd, env = started[-1]
    assert "--app=http://127.0.0.1:8842/setup" in cmd and env["TEMP"] == str(tmp_path / "p" / "tmp")  # a browser of its own
    assert win.root == 101 and jobs[1].pids == [101]  # the new Edge is ours, in a new job
    # an Edge that does not end by itself is ended with its job, and the new one is started all the same
    procs[1].ends_on_wait = False
    assert win.open("http://127.0.0.1:8842/setup", fresh=True) == "window" and jobs[1].terminated and win.root == 102
    # no window yet: a launch moments ago is on its way (not a second Edge); one long without a window is ended first
    shown.clear()
    now[0] += 1.0
    t0 = now[0]
    assert win.open("http://127.0.0.1:8842/") == "starting" and len(procs) == 3 and now[0] - t0 >= desktop.SETTLE_S
    now[0] += stripwin.FIND_TIMEOUT_S
    assert win.open("http://127.0.0.1:8842/") == "window" and procs[2].waited and jobs[2].terminated and win.root == 103
    # a click that came twice: the window of the Edge just started shows while open() waits, and is brought to the front
    during_sleep.append(lambda: shown.append(12))
    assert win.open("http://127.0.0.1:8842/") == "focused" and focused[-1] == 12 and len(procs) == 4
    # the player closed the window and asked for it again at once: the Edge ends while open() waits, a new one is started
    shown.clear()
    during_sleep.append(lambda: setattr(procs[3], "code", 0))
    assert win.open("http://127.0.0.1:8842/again") == "window" and win.root == 104
    assert "--app=http://127.0.0.1:8842/again" in started[-1][0]


# ------------------------------------------------------------------ the tray


def test_the_tray_menu_offers_the_full_view_the_update_a_new_fetch_the_self_test_and_quit():
    labels = [(i.cmd, i.label, i.enabled) for i in tray.menu_items()]
    assert labels[0] == (tray.OPEN, "打开全屏版", True) and labels[-1] == (tray.QUIT, "退出", True)
    assert [i.cmd for i in tray.menu_items()] == [tray.OPEN, 0, tray.REFETCH, tray.EXPORT, tray.IMPORT, tray.SELFTEST, 0, tray.QUIT]
    assert (tray.EXPORT, "导出数据包（发给取不到数据的朋友）", True) in labels and (tray.IMPORT, "导入数据包（朋友发来的）", True) in labels
    assert (tray.SELFTEST, "自检（开着对局时也查按窗口截图）", True) in labels
    assert tray.menu_items()[0].default and tray.UPDATE not in [i.cmd for i in tray.menu_items()]
    with_update = tray.menu_items("9.0.0")
    assert with_update[1].cmd == tray.UPDATE and with_update[1].label == "有新版本 9.0.0（下载安装包）"
    busy = {i.cmd: i.enabled for i in tray.menu_items(busy=True)}
    assert busy[tray.REFETCH] is False and busy[tray.OPEN] and busy[tray.QUIT] and busy[tray.SELFTEST]
    assert busy[tray.EXPORT] is False and busy[tray.IMPORT] is False


def test_the_trays_self_test_runs_the_apps_self_test_in_a_process_of_its_own_one_at_a_time(tmp_path, monkeypatch):
    started = []

    class Proc:
        def __init__(self):
            self.code = None

        def poll(self):
            return self.code

    def popen(cmd, **kw):
        started.append((cmd, kw))
        return Proc()

    app, _ = _app(tmp_path, monkeypatch, _steps([]))
    app.popen = popen
    assert app.run_selftest() is True
    cmd, kw = started[0]
    assert cmd == [sys.executable, "-m", "cloudpeak", "app", "--selftest"] and kw["cwd"] == str(config.ROOT)  # from a checkout
    assert kw["creationflags"] == subprocess.CREATE_NO_WINDOW and kw["stdout"] == subprocess.DEVNULL
    assert app.run_selftest() is False and len(started) == 1  # the last one has not ended
    app.selftest_proc.code = 0
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert app.run_selftest() is True and started[1][0] == [sys.executable, "--selftest"] and started[1][1]["cwd"] is None


def test_a_menu_command_runs_its_action_and_an_action_that_fails_does_not_escape(capsys):
    did = []
    actions = {tray.OPEN: lambda: did.append("open"), tray.QUIT: lambda: did.append("quit"), tray.REFETCH: lambda: 1 / 0}
    assert tray.act(tray.OPEN, actions) and tray.act(tray.QUIT, actions) and did == ["open", "quit"]
    assert tray.act(tray.REFETCH, actions) is True and "ZeroDivisionError" in capsys.readouterr().err
    assert tray.act(99, actions) is False


@pytest.mark.skipif(sys.platform != "win32", reason="the notification area")
def test_the_tray_keeps_whether_the_notification_area_took_its_icon(monkeypatch):
    answers, asked = [], []

    class Shell:  # Shell_NotifyIconW, answering NIM_ADD as told: no icon is shown anywhere
        def Shell_NotifyIconW(self, message, nid):
            asked.append(message)
            return answers.pop(0) if message == tray._NIM_ADD else 1

    monkeypatch.setattr(tray, "_sh", Shell())
    t = tray.Tray("云巅教练 test", "tip", actions={})
    t.hwnd = 1  # no window is made: _add alone, as the start and "TaskbarCreated" call it
    answers[:] = [0]
    assert t._add() is False and t.icon_shown is False  # no taskbar (yet)
    answers[:] = [1]
    assert t._add() is True and t.icon_shown is True  # Explorer is up: added again
    quiet = tray.Tray("云巅教练 test", "tip", actions={}, show_icon=False)
    quiet.hwnd = 1
    asked.clear()
    assert quiet._add() is False and quiet.icon_shown is False and asked == []


def test_the_app_says_how_to_open_and_quit_it_when_the_notification_area_did_not_take_its_icon(tmp_path, monkeypatch):
    app, _ = _app(tmp_path, monkeypatch, _steps([]))
    said = []
    app.say = said.append

    def stand_in(started, shown):  # cloudpeak.tray's names, a Tray that only answers start() and icon_shown
        class Tray:
            def __init__(self, title, tip, actions, state, show_icon):
                self.icon_shown = shown and show_icon

            def start(self):
                return started

        return type("TrayModule", (), {"Tray": Tray, "OPEN": 1, "UPDATE": 2, "REFETCH": 3, "QUIT": 4, "SELFTEST": 5, "EXPORT": 6, "IMPORT": 7})

    app.start_tray(stand_in(True, True))
    assert said == []
    app.start_tray(stand_in(True, False))
    assert len(said) == 1 and "托盘图标没加上" in said[0] and "再打开一次云巅教练是打开全屏版" in said[0]
    assert "退出：.venv\\Scripts\\python.exe -m cloudpeak app --quit" in said[0]  # from source
    monkeypatch.setattr(config, "is_app", lambda: True)
    app.start_tray(stand_in(True, False))
    assert "退出：CloudpeakCoach.exe --quit" in said[1]
    app.tray_icon = False  # --no-tray: no icon was asked for, nothing to say
    app.start_tray(stand_in(True, False))
    assert len(said) == 2
    app.start_tray(stand_in(False, False))
    assert len(said) == 3 and "托盘图标没建起来" in said[2]


# ------------------------------------------------------------------ the icon


def test_the_icon_is_drawn_by_code_in_every_size_windows_asks_for():
    import struct

    data = appicon.ico_bytes()
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind, count) == (0, 1, len(appicon.SIZES))
    sizes = [data[6 + 16 * i] or 256 for i in range(count)]
    assert sizes == list(appicon.SIZES)
    assert appicon.icon_image(256).startswith(b"\x89PNG\r\n\x1a\n") and appicon.icon_image(32)[:4] == (40).to_bytes(4, "little")
    img = appicon.draw(32)
    assert img.shape == (32, 32, 4) and img[0, 0, 3] == 0 and img[16, 16, 3] == 255  # rounded corners, an opaque middle


def _logo_svg():
    """The committed web/logo.svg parsed: (root, {"square" | "summit" | "strokes": its colour as (r, g, b)})."""
    import xml.etree.ElementTree as ET

    root = ET.fromstring((REPO / appicon.MARK_SVG).read_text(encoding="utf-8"))
    ns = {"s": "http://www.w3.org/2000/svg"}
    rgb = lambda h: tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))  # noqa: E731
    return root, {"square": rgb(root.find("s:rect", ns).get("fill")), "summit": rgb(root.find("s:polygon", ns).get("fill")),
                  "strokes": rgb(root.find("s:g", ns).get("stroke"))}


@pytest.mark.parametrize("size", [16, 32, 256])
def test_the_mark_is_drawn_in_the_svgs_three_colours_the_summit_over_the_strokes(size):
    import numpy as np

    colours = _logo_svg()[1]
    img = appicon.draw(size)
    opaque = img[img[..., 3] == 255][:, :3]
    whole = {k: (img[..., :3] == c).all(axis=-1) & (img[..., 3] == 255) for k, c in colours.items()}
    counts = {k: int(m.sum()) for k, m in whole.items()}
    assert len(opaque) > 0.85 * size * size  # not blank: the square, transparent only round its corners
    # whole pixels of each colour (at 16 px: 8 of the summit's, 44 of the strokes'), the rest their edges' blends
    assert counts["square"] > counts["strokes"] > counts["summit"] >= 8 * (size // 16) ** 2
    assert sum(counts.values()) >= 0.75 * len(opaque)
    rows = {k: np.nonzero(m.any(axis=1))[0] for k, m in whole.items()}
    assert rows["summit"].max() < rows["strokes"].min()  # the summit is the top stroke of 云


def test_the_committed_svg_files_are_what_appicon_writes_from_its_numbers():
    files = appicon.svg_files()
    assert set(files) == {"cloudpeak/web/logo.svg", "docs/wordmark-light.svg", "docs/wordmark-dark.svg"}
    for rel, text in files.items():  # read_text: a checkout with CRLF endings reads the same
        assert (REPO / rel).read_text(encoding="utf-8") == text, f"{rel} is not appicon's: python -m cloudpeak.appicon writes it again"
        assert "\n".join(appicon.svg_body("    " if "wordmark" in rel else "  ")) in text  # the wordmarks carry the same mark


def test_the_svg_marks_shapes_are_appicons_grid_scaled_to_its_view_box():
    root, colours = _logo_svg()
    ns = {"s": "http://www.w3.org/2000/svg"}
    k = 256 / appicon.GRID

    def pts(text):  # "x,y x,y ..." in viewBox units -> [x, y, x, y, ...] in grid units
        return [float(v) / k for p in text.split() for v in p.split(",")]

    def flat(shape):
        return pytest.approx([v for point in shape for v in point])

    rect = root.find("s:rect", ns)
    assert root.get("viewBox") == "0 0 256 256" and (rect.get("width"), rect.get("height")) == ("256", "256")
    assert float(rect.get("rx")) / k == pytest.approx(appicon.RADIUS)
    assert pts(root.find("s:polygon", ns).get("points")) == flat(appicon.SUMMIT)
    group = root.find("s:g", ns)
    assert float(group.get("stroke-width")) / k == pytest.approx(appicon.STROKE)
    assert (group.get("stroke-linecap"), group.get("stroke-linejoin"), group.get("fill")) == ("round", "round", "none")
    lines = [pts(p.get("points")) for p in group.findall("s:polyline", ns)]
    assert len(lines) == len(appicon.STROKES) and all(got == flat(want) for got, want in zip(lines, appicon.STROKES))
    assert colours == {"square": appicon.BACKGROUND, "summit": appicon.GOLD, "strokes": appicon.SNOW}


# ------------------------------------------------------------------ the self-test


def test_the_self_test_is_doctors_report_on_the_apps_port_with_the_apps_own_hints(monkeypatch, tmp_path):
    import cloudpeak.doctor as doctor

    monkeypatch.setattr(desktop, "state_path", lambda: tmp_path / "app.json")  # no app running
    monkeypatch.setattr(desktop, "port_free", lambda host, port: True)
    seen, order = {}, []

    def run(cfg, set_key):
        order.append("doctor")
        seen.update(port=cfg["server"]["port"], set=set_key)
        return [doctor.Row("静态数据", doctor.BAD, "没有第 19 赛季的静态数据。" + doctor.SETUP_HINT), doctor.Row("OCR 引擎", doctor.OK, "读出了测试图")]

    monkeypatch.setattr(doctor, "run", run)
    # the in-game check of the window capture comes first (doctor then reports the verdict it saved), its row last
    monkeypatch.setattr(desktop, "capture_check", lambda cfg: order.append("capture") or doctor.Row(desktop.CAPTURE_LABEL, doctor.INFO, "没查"))
    cfg = copy.deepcopy(DEFAULTS)
    lines, _ = desktop.selftest(cfg, strip=False)
    assert order == ["capture", "doctor"] and lines[3] == f"[--] {desktop.CAPTURE_LABEL}：没查"
    order.clear()
    assert desktop.selftest(cfg, strip=False, capture=False)[0][3].startswith("有 1 项") and order == ["doctor"]
    cfg = copy.deepcopy(DEFAULTS)
    lines, status = desktop.selftest(cfg, strip=False)
    assert status == 1 and seen == {"port": 8780, "set": "19"} and cfg["server"]["port"] == 8770  # the caller's config untouched
    assert lines[0].startswith(f"云巅教练 {__version__} 自检") and "源代码" in lines[0] and doctor.SETUP_HINT in lines[1]
    monkeypatch.setattr(config, "is_app", lambda: True)
    lines, _ = desktop.selftest(cfg, strip=False)
    assert "安装版" in lines[0] and "从托盘图标的菜单点「重新取数据」" in lines[1] and doctor.SETUP_HINT not in "\n".join(lines)
    assert desktop.parse_args(["--selftest", "--no-open"]).selftest


def test_the_self_test_checks_the_port_the_app_runs_on_or_would_take_not_app_port_alone(monkeypatch, tmp_path):
    """The app moves on to the next free port when app.port is taken (pick_port) and writes it in data/app.json; the
    tray's 自检 runs while it does. Measured 2026-11-28: app.port 8831 taken by another program, the app on 8832, and
    the self-test said [!!] 8831 is taken."""
    import cloudpeak.doctor as doctor

    cfg = {"server": {"host": "127.0.0.1"}, "app": {"port": 8831}}
    up = {8832}
    answers = lambda host, port: port in up  # noqa: E731 - the app that answers there
    taken = {8831}
    free = lambda host, port: port not in taken  # noqa: E731
    # running: its port, said to be the one used when it is not app.port
    assert desktop.selftest_port(cfg, {"pid": 1, "port": 8832}, answers, free) == (8832, True, "（8831 被别的程序占着，云巅教练用的是这个）")
    up = {8831}
    assert desktop.selftest_port(cfg, {"pid": 1, "port": 8831}, answers, free) == (8831, True, "")
    # not running (no state, or a state left behind whose port does not answer): the port it would take
    assert desktop.selftest_port(cfg, {}, answers, free) == (8832, False, "（8831 被别的程序占着，云巅教练打开时会用这个）")
    assert desktop.selftest_port(cfg, {"pid": 1, "port": 8835}, answers, free)[:2] == (8832, False)
    taken = set()
    assert desktop.selftest_port(cfg, {}, answers, free) == (8831, False, "")
    taken = set(range(8831, 8841))  # all ten taken: app.port, which doctor says is taken
    assert desktop.selftest_port(cfg, {}, answers, free) == (8831, False, "")
    # the self-test checks that port: the app running there is OK, also while it fetches (doctor knows the panel by
    # its routes, which are not up then: it said taken), and the line says why it is not app.port
    monkeypatch.setattr(desktop, "capture_check", lambda cfg: doctor.Row(desktop.CAPTURE_LABEL, doctor.INFO, "没查"))
    monkeypatch.setattr(doctor, "run", lambda cfg, set_key: [doctor.check_port(cfg, panel_answers=lambda h, p: False)])
    monkeypatch.setattr(doctor.socket.socket, "bind", lambda self, addr: (_ for _ in ()).throw(OSError("taken")))
    monkeypatch.setattr(desktop, "selftest_port", lambda cfg: (8832, True, "（8831 被别的程序占着，云巅教练用的是这个）"))
    lines, status = desktop.selftest({**copy.deepcopy(DEFAULTS), "app": {"port": 8831}}, strip=False)
    assert "[OK] 面板端口：127.0.0.1:8832 上是正在运行的云巅教练（8831 被别的程序占着，云巅教练用的是这个）" in lines and status == 0
    monkeypatch.setattr(desktop, "selftest_port", lambda cfg: (8832, False, "（8831 被别的程序占着，云巅教练打开时会用这个）"))
    lines, status = desktop.selftest({**copy.deepcopy(DEFAULTS), "app": {"port": 8831}}, strip=False)
    assert any(line.startswith("[!!] 面板端口：127.0.0.1:8832 被别的程序占着") for line in lines) and status == 1


def test_the_running_app_is_known_by_its_first_run_route(monkeypatch):
    import io
    import urllib.request

    seen = []

    def fake(url, timeout):
        seen.append(url)
        return io.BytesIO(json.dumps({"phase": "fetching"}).encode("utf-8")) if url.endswith(":8832/api/firstrun") else io.BytesIO(b"[]")

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    assert desktop.app_answers("0.0.0.0", 8832) and not desktop.app_answers("127.0.0.1", 8833)
    assert seen == ["http://127.0.0.1:8832/api/firstrun", "http://127.0.0.1:8833/api/firstrun"]


def test_the_self_test_checks_the_window_capture_on_an_open_game_and_saves_its_verdict_as_selfcheck_capture_does():
    """capcheck.run (injected) is what `selfcheck --capture` runs: it saves the verdict capture.method auto reads.
    The app asks it not to wait for the player to bring another window to the front (no console to ask in)."""
    import cloudpeak.doctor as doctor

    calls = []

    def fake(lines, code):
        def run(cfg, *, wait_s, say, prompt):
            calls.append(wait_s)
            prompt("接下来约 10 秒：在游戏条的位置盖一块品红色方块约 2 秒")
            for line in lines:
                say(line)
            return code
        return run

    checked = ["按窗口截自检：当前游戏窗口（1920x1080，无边框，缩放 100%）", "[成立] 按窗口截得到：截到 1920x1080",
               "[没法查] 被挡住、不在前台时还在更新：" + desktop.NO_BACKGROUND,
               "结论：按窗口截在这台机器的游戏上成立；capture.method 为 auto 时会用它", "已记下：data/capture_check.json"]
    row = desktop.capture_check(DEFAULTS, run=fake(checked, 0))
    assert calls == [0.0] and row.label == desktop.CAPTURE_LABEL and row.state == doctor.OK
    assert row.detail.startswith("查了，在这台机器的游戏上成立，已记下") and "已记下：data/capture_check.json" in row.detail
    assert "品红色方块" in row.detail and "--wait" not in row.detail and "自检只查游戏在前台时" in row.detail
    assert desktop.capture_check(DEFAULTS, run=fake(checked, 1)).state == doctor.INFO
    assert desktop.capture_check(DEFAULTS, run=fake(checked, 2)).detail.startswith("查了，没查完：没写结论")
    # no game window: nothing checked, nothing written, and it says when to run it
    none = desktop.capture_check(DEFAULTS, run=lambda cfg, **kw: kw["say"]("未找到云顶窗口：开着对局再跑（最好在备战阶段）") or 2)
    assert none.state == doctor.INFO and none.detail.startswith("没查（未找到云顶窗口") and "游戏条盖着的地方" in none.detail

    def broken(cfg, **kw):
        raise OSError("no capture")

    assert "查的时候出错" in desktop.capture_check(DEFAULTS, run=broken).detail
    # the text replaced is capcheck's own for a background item that is not waited for
    import cloudpeak.capcheck as capcheck

    res = {}
    capcheck._background(None, None, None, res, 0.0, print)
    assert res["background"].status == "skipped" and res["background"].text == desktop.NO_BACKGROUND


def test_the_self_tests_strip_is_on_a_profile_of_its_own_never_the_live_strips():
    assert desktop.SELFTEST_PROFILE not in ("strip-profile", desktop.VIEW_PROFILE)
    import inspect

    assert "profile=DATA_DIR / SELFTEST_PROFILE" in inspect.getsource(desktop.strip_check)


def _hint_rows(tmp_path, monkeypatch):
    """doctor's rows whose hints name a command of the source version, made by doctor's and capture's own code."""
    import contextlib
    import socket

    import numpy as np

    import cloudpeak.capture as capture
    import cloudpeak.doctor as doctor
    import cloudpeak.ocr as ocr
    import cloudpeak.winutil as winutil

    rows = [doctor.Row("静态数据", doctor.BAD, "没有第 19 赛季的静态数据。" + doctor.SETUP_HINT)]
    rows += doctor.check_packages(find=lambda module: None)  # missing packages, and the AI coach's
    icons = tmp_path / "icons"
    for kind, name in (("items", "1"), ("augments", "2"), ("champions", "3")):
        (icons / kind).mkdir(parents=True)
        (icons / kind / f"{name}.png").write_bytes(b"")
    (icons / "index.json").write_text("{}", encoding="utf-8")
    rows.append(doctor.check_icons(icons))  # the HUD icons missing: icons sync
    cfg = copy.deepcopy(DEFAULTS)
    rows += doctor.check_game(cfg, find_window=lambda *a: None)  # no game: doctor, selfcheck
    win = type("W", (), {"width": 1920, "height": 1080, "left": 0, "top": 0, "minimized": False})()
    frame = type("F", (), {"method": "screen", "is_black": False, "image": np.zeros((1080, 1920, 3), np.uint8)})()
    monkeypatch.setattr(winutil, "visible_fraction", lambda w: 1.0)
    monkeypatch.setattr(capture, "open_capture", lambda cfg: contextlib.nullcontext(type("G", (), {"grab": lambda self, w: frame})()))
    monkeypatch.setattr(ocr, "OcrEngine", lambda *a: type("O", (), {"read": lambda self, *a: []})())
    rows += doctor.check_game(cfg, find_window=lambda *a: win)  # the reading row: selfcheck
    good = {"version": 2, "checked_at": "2026-11-28 10:00", "windows_build": 26300, "machine": "m", "window_ok": True,
            "background_ok": None, "failed": [], "items": [],
            "game_window": {"class": "RiotWindowClass", "size": [1920, 1080], "client_offset": [0, 0], "dpi": 96}}
    for verdict, build, machine, window in ((None, 26300, "m", None), ({"x": 1}, 26300, "m", None), (good, 26400, "m", None),
                                            (good, 26300, "n", None), (good, 26300, "m", {**good["game_window"], "size": [2560, 1440]})):
        rows.append(doctor.Row("按窗口截", doctor.INFO, capture.verdict_allows(verdict, build, machine=machine, window=window)[2]))
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        cfg["server"]["port"] = taken.getsockname()[1]
        rows.append(doctor.check_port(cfg, panel_answers=lambda host, port: False))
    return rows


SOURCE_ONLY = ("python -m", ".venv", "setup.bat", "selfcheck", "doctor", "pip install", "requirements", "server: {port")


def test_the_packaged_apps_self_test_names_the_apps_own_ways_never_a_command_of_the_source_version(tmp_path, monkeypatch):
    import cloudpeak.doctor as doctor

    rows = _hint_rows(tmp_path, monkeypatch)
    monkeypatch.setattr(doctor, "run", lambda cfg, set_key: list(rows))
    monkeypatch.setattr(desktop, "capture_check", lambda cfg: doctor.Row(desktop.CAPTURE_LABEL, doctor.INFO, "没查"))
    source, _ = desktop.selftest(copy.deepcopy(DEFAULTS), strip=False)
    for word in SOURCE_ONLY:  # the rows do name them from a checkout
        assert any(word in line for line in source), word
    monkeypatch.setattr(config, "is_app", lambda: True)
    app, _ = desktop.selftest(copy.deepcopy(DEFAULTS), strip=False)
    assert len(app) == len(source)
    left = [line for line in app if any(word in line for word in SOURCE_ONLY)]
    assert left == []
    text = "\n".join(app)
    assert "从托盘图标的菜单点「重新取数据」" in text and "托盘菜单里的「自检」" in text and "app: {port: 另一个端口}" in text
    assert "重新安装云巅教练" in text and "安装版不带" in text

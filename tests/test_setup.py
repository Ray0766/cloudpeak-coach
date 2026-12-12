"""The first-run setup (setup.bat -> tools/install.py -> python -m cloudpeak setup): every source is a fake here,
nothing is downloaded and nothing is installed; the batch files run in a scratch folder with stand-ins for pip
and the package."""

import ast
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import cloudpeak.bootstrap as bootstrap
from cloudpeak.bootstrap import Step, run_setup, summary
from cloudpeak.config import DEFAULTS
from cloudpeak.models import Augment, Champion, SetData

ROOT = Path(__file__).resolve().parent.parent


def _setdata(key):
    return SetData(set_key=key, set_name="合成赛季", patch="99.1", channel="pbe", augments=[Augment(id="DA_A1", names={"zh_cn": "一"})],
                   champions=[Champion(id="DA_U1", names={"zh_cn": "甲"}, cost=1)])


def test_every_step_runs_in_order_with_a_heading_a_result_line_and_its_own_progress():
    said = []
    order = []

    def step(key, needs=True, fail=None):
        def run(ctx):
            order.append(key)
            ctx.sub(f"{key} 的进度")
            if key == "a":
                ctx.setdata = object()
            if fail:
                raise fail
            return f"{key} 好了"
        return Step(key, f"第 {key} 步（说明）", run, f"{key}-cmd", needs_setdata=needs)

    steps = (step("a", needs=False), step("b", fail=RuntimeError("断网了")), step("c"))
    results = run_setup(DEFAULTS, "19", "pbe", say=said.append, steps=steps)
    assert order == ["a", "b", "c"]  # a failed step does not stop the next one
    assert [(r.key, r.ok) for r in results] == [("a", True), ("b", False), ("c", True)]
    assert said[0] == "[1/3] 第 a 步（说明） …" and said[1] == "    a 的进度" and said[2].startswith("    完成（") and said[2].endswith("：a 好了")
    assert any(m.startswith("    没成功（") and m.endswith("：RuntimeError: 断网了") for m in said)
    assert "    之后可以单独重试：.venv\\Scripts\\python.exe -m cloudpeak b-cmd --set 19" in said
    lines = summary(results, 12.0)
    assert "2/3 步完成（12 秒），没完成的：" in lines and "  第 b 步：RuntimeError: 断网了" in lines
    assert "    重试：.venv\\Scripts\\python.exe -m cloudpeak b-cmd --set 19" in lines
    done = summary([r for r in results if r.ok], 3.0)
    assert done[1] == "都取好了（3 秒）。下一步：" and any("start-panel.bat" in x for x in done) and any("cloudpeak demo" in x for x in done)
    # the stats store held by a running panel is said as that, a source's own message is passed on as it is
    import sqlite3

    assert bootstrap._why(sqlite3.OperationalError("database is locked")).startswith("统计库被占用（面板正在运行并写入？）")
    from cloudpeak.extstats import ExtError

    assert bootstrap._why(ExtError("HTTP 503：/x")) == "HTTP 503：/x"


def test_without_static_data_the_other_steps_are_skipped_and_said_so_unless_an_older_copy_is_on_disk(monkeypatch):
    import cloudpeak.setdata as setdata_mod

    said = []
    ran = []
    steps = (Step("setdata", "静态数据", lambda ctx: (_ for _ in ()).throw(setdata_mod.SyncError("HTTP 503")), "sync", needs_setdata=False),
             Step("icons", "图标", lambda ctx: ran.append(ctx.setdata.patch) or "有了", "icons sync"))
    monkeypatch.setattr(setdata_mod, "load_setdata", lambda set_key: None)
    results = run_setup(DEFAULTS, "774", "pbe", say=said.append, steps=steps)
    assert [(r.ok, r.skipped) for r in results] == [(False, False), (False, True)] and ran == []
    assert "    没成功（0 秒）：HTTP 503" in said and "    跳过：没有静态数据（第 1 步没成功，本机也没有上一次的）" in said
    # an older copy on disk: said, and the later steps use it
    monkeypatch.setattr(setdata_mod, "load_setdata", lambda set_key: _setdata(set_key))
    said.clear()
    results = run_setup(DEFAULTS, "774", "pbe", say=said.append, steps=steps)
    assert [r.ok for r in results] == [False, True] and ran == ["99.1"] and "    沿用本机已有的静态数据（99.1）" in said


def test_the_setup_command_fetches_the_six_sources_once_each_and_exits_nonzero_only_when_one_failed(monkeypatch, capsys):
    import cloudpeak.blitz as blitz
    import cloudpeak.collab as collab
    import cloudpeak.extstats as extstats
    import cloudpeak.importers as importers
    import cloudpeak.setdata as setdata_mod
    import cloudpeak.vision as vision
    from cloudpeak import cli
    from cloudpeak.config import setdata_path
    from cloudpeak.models import Sheets

    key = "775"
    calls = []
    monkeypatch.setattr("cloudpeak.config.load_config", lambda path=None: DEFAULTS)
    monkeypatch.setattr(setdata_mod, "sync_setdata", lambda set_key, channel, locales, log=print: calls.append(("setdata", set_key, channel)) or _setdata(set_key))
    monkeypatch.setattr(importers, "import_academy", lambda setdata, log=print: calls.append(("sheets", setdata.set_key)) or {
        "changed": True, "comps": 3, "rated": 5, "academy_updated": "2026-11-26", "sheets": Sheets(set_key=key)})
    monkeypatch.setattr(extstats, "sync_metatft", lambda setdata, db, fetcher, force=False, log=print: calls.append(("metatft", force)) or {
        "bundle": {"comps": [{"id": "m1"}]}, "counts": {"comp": 1, "unit": 2, "item": 3, "requests": 4}})
    monkeypatch.setattr(blitz, "sync_blitz", lambda setdata, cfg, metatft_comps=None, log=print: calls.append(("blitz", metatft_comps)) or {
        "comps": [{}, {}], "query": {"patch": "99.1"}, "metatft_linked": 1})
    monkeypatch.setattr(collab, "sync_collab", lambda setdata, log=print: calls.append(("collab", setdata.set_key)) or {
        "groups": [{}] * 40, "patch": "99.1b", "updated": "2026-12-07T05:12:59Z", "check": {"missing": [], "added": []}})
    monkeypatch.setattr(vision, "sync_icons", lambda set_key, channel, log=print: calls.append(("icons", set_key, channel)) or {
        "items": {"a": 1}, "augments": {}, "armory_items": {}, "champions": {"x": 1, "y": 2}})
    cli.main(["setup", "--set", key, "--channel", "latest", "--force"])
    out = capsys.readouterr().out
    assert calls == [("setdata", key, "latest"), ("sheets", key), ("metatft", True), ("blitz", [{"id": "m1"}]), ("collab", key),
                     ("icons", key, "latest")]
    assert [line[:5] for line in out.splitlines() if line.startswith("[")] == ["[1/6]", "[2/6]", "[3/6]", "[4/6]", "[5/6]", "[6/6]"]
    assert "合奏 40 组（99.1b，op.gg 统计于 2026-12-07T05:12:59Z），和自带名单一致" in out
    assert "都取好了" in out and "阵容 3 套，海克斯评级 5 个" in out and "champions 2" in out and "这次发了 4 个请求" in out
    assert setdata_path(key).exists() and importers.last_checked(key) > 0  # saved under the home folder; live's refresh counts from now
    # one source down: the rest still runs, the closing lines name the retry, the exit status is 1
    monkeypatch.setattr(blitz, "sync_blitz", lambda *a, **k: (_ for _ in ()).throw(blitz.BlitzError("Blitz 上没有找到第 775 赛季的阵容数据")))
    calls.clear()
    with pytest.raises(SystemExit) as exit_:
        cli.main(["setup", "--set", key])
    out = capsys.readouterr().out
    assert exit_.value.code == 1 and [c[0] for c in calls] == ["setdata", "sheets", "metatft", "collab", "icons"]
    assert "5/6 步完成" in out and "Blitz 阵容攻略：Blitz 上没有找到第 775 赛季的阵容数据" in out
    assert f"重试：.venv\\Scripts\\python.exe -m cloudpeak blitz --set {key}" in out


def test_icons_that_did_not_all_download_are_not_a_finished_step(monkeypatch):
    """The listing answered and files then failed (the host went away, a filter that blocks .png): setup said
    "done" and exited 0 with no icon on disk."""
    import cloudpeak.vision as vision

    index = {"items": {"a": "items/a.png"}, "augments": {}, "armory_items": {}, "champions": {},
             "missing": {"items": ["b", "c"], "augments": ["x"], "armory_items": [], "champions": []}}
    monkeypatch.setattr(vision, "sync_icons", lambda set_key, channel, log=print: index)
    icons = next(s for s in bootstrap.STEPS if s.key == "icons")
    steps = (Step("icons", icons.title, icons.run, icons.retry, needs_setdata=False),)
    said = []
    results = run_setup(DEFAULTS, "19", "pbe", say=said.append, steps=steps)
    assert [r.ok for r in results] == [False] and results[0].text.startswith("有 3 个图标没下到（装备 2，海克斯 1），下到的：items 1，")
    assert any(m.startswith("    没成功（") for m in said) and f"    之后可以单独重试：{bootstrap.PYTHON} -m cloudpeak icons sync --set 19" in said
    assert "0/1 步完成（1 秒），没完成的：" in summary(results, 1.0)
    index["missing"] = {kind: [] for kind in index["missing"]}
    assert [r.ok for r in run_setup(DEFAULTS, "19", "pbe", say=said.append, steps=steps)] == [True]


def test_a_missing_set_points_at_setup():
    from cloudpeak import cli

    with pytest.raises(SystemExit):
        cli._require_setdata("776")


def _comps_doc(set_no, comps=2):
    """A tft-comps-api/comps_data answer for a set, in the shape extstats.parse_comps reads."""
    details = {str(i): {"Cluster": i, "units_string": "DA_U1, DA_U2", "overall": {"count": 100 + i, "avg": 4.2}} for i in range(comps)}
    return {"results": {"data": {"cluster_details": details}}, "tft_set": f"TFTSet{set_no}"}


def test_check_channel_says_which_set_each_metatft_queue_serves_and_whether_the_channel_matches(monkeypatch, capsys):
    """Which channel a set is read from changes when MetaTFT's ranked queue changes to it, not on a date: on
    2026-11-27 that queue (1100) served set 18 and the PBE queue set 19, and nothing told which was which."""
    import cloudpeak.extstats as extstats
    from cloudpeak import cli
    from cloudpeak.bootstrap import check_channel
    from cloudpeak.extstats import ExtError

    asked = []

    def metatft(ranked, pbe):
        def get(path):
            asked.append(path)
            answer = {"/tft-comps-api/comps_data?queue=1100": ranked, "/tft-comps-api/comps_data?queue=pbe": pbe}[path]
            if isinstance(answer, Exception):
                raise answer
            return answer
        return get

    def run(channel, ranked, pbe, set_key="19"):
        said = []
        return check_channel(set_key, channel, said.append, metatft(ranked, pbe)), said

    # that day's answers: the set is on the PBE queue only
    status, said = run("pbe", _comps_doc(18, 3), _comps_doc(19))
    assert status == 0 and asked == ["/tft-comps-api/comps_data?queue=1100", "/tft-comps-api/comps_data?queue=pbe"]  # the sync's first request, once a queue
    assert said == ["MetaTFT 现在每个队列的阵容数据是第几赛季（要的是第 19 赛季，现在的通道是 pbe）：",
                    "  排位队列（通道 latest）：第 18 赛季，3 套阵容", "  PBE 队列（通道 pbe）：第 19 赛季，2 套阵容",
                    "结论：通道 pbe 的队列有第 19 赛季的数据，现在的设置不用改。",
                    "  排位队列还不是第 19 赛季：它那一行变成第 19 赛季之后，再把通道换成 latest。"]
    # switched before the ranked queue did: said, with the setting that undoes it
    status, said = run("latest", _comps_doc(18), _comps_doc(19))
    assert status == 1 and said[-1].startswith("结论：通道 latest 的队列没有第 19 赛季的数据（MetaTFT 统计会同步不到），通道 pbe 的队列有：在 config.yaml 写 set: {channel: pbe}，再运行 setup.bat")
    # the ranked queue serves the set: the line that says how to switch; switched: nothing to do
    status, said = run("pbe", _comps_doc(19), _comps_doc(19))
    assert status == 0 and said[-1] == ("  排位队列也已经是第 19 赛季了：打正式服的话，在 config.yaml 写 set: {channel: latest}，"
                                        "再运行 setup.bat（或 .venv\\Scripts\\python.exe -m cloudpeak setup）。")
    status, said = run("latest", _comps_doc(19), _comps_doc(20))
    assert status == 0 and said[-1] == "结论：通道 latest 的队列有第 19 赛季的数据，现在的设置不用改。"
    # the set's document with no comp in it is not yet the set's data (sync_metatft syncs nothing from it)
    status, said = run("latest", _comps_doc(19, 0), _comps_doc(19))
    assert status == 1 and "  排位队列（通道 latest）：第 19 赛季，0 套阵容" in said
    # the set on neither queue; MetaTFT not reachable, for both queues, for one
    status, said = run("pbe", _comps_doc(18), _comps_doc(19), set_key="21")
    assert status == 1 and said[-1].startswith("结论：两个队列都没有第 21 赛季的阵容数据")
    status, said = run("pbe", ExtError("HTTP 503：/x"), ExtError("HTTP 503：/x"))
    assert status == 1 and "  排位队列（通道 latest）：没查到（HTTP 503：/x）" in said and said[-1] == "结论：通道 pbe 的队列没查到，稍后再试。"
    status, said = run("pbe", ExtError("HTTP 503：/x"), _comps_doc(19))
    assert status == 0 and len(said) == 4  # the ranked queue unknown: nothing is said about switching
    status, said = run("latest", _comps_doc(18), ExtError("超时"))
    assert status == 1 and said[-1] == "结论：通道 latest 的队列没有第 19 赛季的数据，另一个队列没查到，稍后再试。"
    assert run("beta", _comps_doc(19), _comps_doc(19)) == (1, ["通道只能是 pbe 或 latest，现在是 'beta'（--channel，或 config.yaml 的 set.channel）。"])
    # the command: asks MetaTFT (here a fake), prints, exits with that status and runs none of the five steps
    monkeypatch.setattr("cloudpeak.config.load_config", lambda path=None: DEFAULTS)
    monkeypatch.setattr(extstats, "_get", metatft(_comps_doc(18), _comps_doc(19)))
    monkeypatch.setattr(bootstrap, "run_setup", lambda *a, **k: pytest.fail("--check-channel fetches no data"))
    with pytest.raises(SystemExit) as exit_:
        cli.main(["setup", "--check-channel", "--channel", "pbe"])
    out = capsys.readouterr().out
    assert exit_.value.code == 0 and "  排位队列（通道 latest）：第 18 赛季，2 套阵容" in out and "结论：通道 pbe 的队列有第 19 赛季的数据" in out
    with pytest.raises(SystemExit) as exit_:
        cli.main(["setup", "--check-channel", "--channel", "latest", "--set", "19"])
    assert exit_.value.code == 1 and "set: {channel: pbe}" in capsys.readouterr().out
    # no --channel: the configured one, by default the ranked queue (latest)
    with pytest.raises(SystemExit) as exit_:
        cli.main(["setup", "--check-channel"])
    out = capsys.readouterr().out
    assert exit_.value.code == 1 and "现在的通道是 latest" in out and "set: {channel: pbe}" in out


# ---------------------------------------------------------------- the installer (tools/install.py) and the .bat files


def _installer():
    spec = importlib.util.spec_from_file_location("tools_install", ROOT / "tools" / "install.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_installer_makes_the_venv_installs_the_pins_then_fetches_and_stops_at_the_stage_that_failed(tmp_path, monkeypatch):
    inst = _installer()
    py = str(inst.venv_python(tmp_path))
    stages = {"venv": ["PY", "-m", "venv", ".venv"], "pip": [py, "-m", "pip", "install", "--disable-pip-version-check", "-r", "requirements.txt"],
              "setup": [py, "-m", "cloudpeak", "setup", "--set", "19"]}

    def go(failing=None):
        said, ran = [], []

        def run(command, cwd):
            assert cwd == tmp_path
            ran.append(next(name for name, argv in stages.items() if list(command) == argv))
            return 1 if ran[-1] == failing else 0

        return inst.install(tmp_path, ["--set", "19"], say=said.append, run=run, python="PY"), said, ran

    monkeypatch.setattr(inst, "LONG_PATH", len(str(tmp_path)))  # this folder is not "over the limit"
    status, said, ran = go()
    assert status == 0 and ran == ["venv", "pip", "setup"]  # a virtual environment, the pinned dependencies, then the data
    assert [line[:5] for line in said] == ["[1/3]", "[2/3]", "[3/3]"] and "建立虚拟环境" in said[0]
    assert go("venv") == (1, [said[0], inst.FAIL], ["venv"])
    status, said, ran = go("pip")
    assert status == 1 and ran == ["venv", "pip"] and said[-1] == inst.FAIL_PIP  # no data without the packages
    status, said, ran = go("setup")
    assert status == 1 and ran == ["venv", "pip", "setup"] and said[-1] == inst.FAIL
    # a .venv that is there is kept and said; a folder with a long path gets the hint before pip runs (Windows)
    inst.venv_python(tmp_path).parent.mkdir(parents=True)
    inst.venv_python(tmp_path).write_bytes(b"")
    monkeypatch.setattr(inst, "LONG_PATH", len(str(tmp_path)) - 1)
    status, said, ran = go()
    assert status == 0 and ran == ["pip", "setup"] and said[0] == inst.HAVE_VENV
    assert (said[1] == inst.LONG_PATH_TIP) == (os.name == "nt") and said[-2:] == [inst.INSTALL, inst.FETCH]


def test_the_installer_needs_nothing_but_the_standard_library():
    """It runs on the Python a person has, before any dependency is installed."""
    tree = ast.parse((ROOT / "tools" / "install.py").read_text(encoding="utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert mods <= set(sys.stdlib_module_names), mods - set(sys.stdlib_module_names)


def test_every_batch_file_is_ascii_with_crlf_line_ends():
    """cmd.exe loses its place in a batch file with other characters in it (it ran half of a Chinese echo line of
    setup.bat as a command), and loses labels in LF-only files: what a person reads is printed by Python or typed
    from a text file."""
    bats = sorted(ROOT.glob("*.bat"))
    assert {"setup.bat", "start-panel.bat", "start-strip.bat"} <= {p.name for p in bats}
    for path in bats:
        data = path.read_bytes()
        assert max(data) < 0x80, f"{path.name}: byte {max(data):#x} at offset {data.index(max(data))}"
        assert data.count(b"\n") == data.count(b"\r\n") > 0, f"{path.name}: not CRLF"
    assert "*.bat text eol=crlf" in (ROOT / ".gitattributes").read_text(encoding="utf-8")
    for name in ("no-python.txt", "no-venv.txt"):  # what the two batch files type when there is nothing to run
        assert "setup.bat" in (ROOT / "tools" / name).read_text(encoding="utf-8")


STAND_IN = "import sys\nprint('STAND-IN {name}', *sys.argv[1:])\nsys.exit({status})\n"


def _scratch_clone(tmp_path: Path, venv: bool, installer: str | None = None) -> Path:
    """A folder with the real batch files and what they type, stand-ins for pip and the package (they print their
    arguments), an empty requirements.txt and, with ``venv``, a real virtual environment without pip.
    ``installer``: the text of tools/install.py instead of the real one."""
    box = tmp_path / "克隆 的 文件夹"  # other characters and spaces in the path, as a download folder may have
    (box / "tools").mkdir(parents=True)
    for name in ("setup.bat", "start-panel.bat", "tools/no-python.txt", "tools/no-venv.txt", "tools/install.py"):
        shutil.copyfile(ROOT / name, box / name)
    if installer is not None:
        (box / "tools" / "install.py").write_text(installer, encoding="utf-8")
    (box / "requirements.txt").write_text("", encoding="utf-8")
    for name in ("pip", "cloudpeak"):  # found before any installed one: python -m looks in the folder it runs in first
        (box / name).mkdir()
        (box / name / "__main__.py").write_text(STAND_IN.format(name=name, status=0), encoding="utf-8")
    if venv:
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(box / ".venv")], check=True, timeout=120)
    return box


def _double_click(bat: Path, *args: str, path: str | None = None) -> tuple[int, str]:
    """Run a batch file as a double-click does: by cmd in a NEW console (hidden here), which starts in the
    machine's own code page. Returns its exit status and what it printed. ``path``: the PATH it sees."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CLOUDPEAK_HOME")}
    if path is not None:
        env = {k: v for k, v in env.items() if k.upper() != "PATH"} | {"PATH": path}
    hidden = subprocess.STARTUPINFO()
    hidden.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    hidden.wShowWindow = 0
    proc = subprocess.run(["cmd", "/c", str(bat), *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          cwd=str(bat.parent), env=env, startupinfo=hidden, creationflags=subprocess.CREATE_NEW_CONSOLE, timeout=180)
    return proc.returncode, proc.stdout.decode("utf-8", errors="replace")


def _taken_for_a_command(out: str) -> list[str]:
    """Lines of cmd saying that a piece of the batch file is not a command (what a misread file looks like)."""
    return [line for line in out.splitlines() if "is not recognized as an internal or external command" in line or "不是内部或外部命令" in line]


SYSTEM32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows batch file")
def test_setup_bat_double_clicked_runs_the_three_stages_in_order_and_no_piece_of_it_is_taken_for_a_command(tmp_path, monkeypatch):
    # The pip stand-in changes from exit(0) to exit(1) in the same second, with the same size.
    # Do not reuse the first run's timestamp-based bytecode when exercising the failure path.
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    box = _scratch_clone(tmp_path, venv=True)
    status, out = _double_click(box / "setup.bat", "--set", "19")
    lines = out.splitlines()
    assert not _taken_for_a_command(out), out
    wanted = ["[1/3]", "[2/3]", "STAND-IN pip install --disable-pip-version-check -r requirements.txt", "[3/3]", "STAND-IN cloudpeak setup --set 19"]
    at = [next((i for i, line in enumerate(lines) if line.startswith(w)), -1) for w in wanted]
    assert -1 not in at and at == sorted(at), out  # every stage is said before it runs, the arguments reach the last one
    assert status == 0
    # a stage that fails is the batch file's exit status, and the last stage does not run
    (box / "pip" / "__main__.py").write_text(STAND_IN.format(name="pip", status=1), encoding="utf-8")
    status, out = _double_click(box / "setup.bat")
    assert status == 1 and "依赖没装上" in out and "[3/3]" not in out and not _taken_for_a_command(out)


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows batch file")
def test_setup_bat_without_a_venv_hands_over_to_the_python_it_finds_and_says_so_when_there_is_none(tmp_path):
    box = _scratch_clone(tmp_path, venv=False, installer=STAND_IN.format(name="install", status=3))
    python_dir = str(Path(getattr(sys, "_base_executable", sys.executable)).parent)
    status, out = _double_click(box / "setup.bat", "--set", "19", path=os.pathsep.join([python_dir, SYSTEM32]))
    assert "STAND-IN install --set 19" in out.splitlines() and status == 3 and not _taken_for_a_command(out), out
    status, out = _double_click(box / "setup.bat", path=SYSTEM32)  # no py launcher, no python
    assert status == 1 and "没有找到 Python 3.10" in out and "STAND-IN" not in out and not _taken_for_a_command(out), out


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows batch file")
def test_the_panel_launcher_says_to_run_setup_first_in_a_folder_without_a_venv(tmp_path):
    box = _scratch_clone(tmp_path, venv=False)
    status, out = _double_click(box / "start-panel.bat")
    assert status == 1 and "setup.bat" in out and "还没有安装" in out and not _taken_for_a_command(out), out

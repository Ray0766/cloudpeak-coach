"""The shortcut of a run from source (cloudpeak.shortcut, ``python -m cloudpeak shortcut``): what it runs and shows,
written into temp folders through an injected runner that stands in for the Windows Script Host. Nothing here
starts PowerShell or writes on the real desktop or in the real Start menu."""

import json
import re
import struct
import sys
from pathlib import Path, PureWindowsPath

import pytest

from cloudpeak import appicon, cli, shortcut


class FakeShell:
    """The runner: _WRITE makes the file and keeps what was set, _READ answers it as the script's JSON."""

    def __init__(self):
        self.links = {}
        self.writes = []

    def __call__(self, script, env):
        link = env["CLOUDPEAK_LNK"]
        if script is shortcut._WRITE:
            self.writes.append(link)
            self.links[link] = {"target": env["CLOUDPEAK_TARGET"], "arguments": env["CLOUDPEAK_ARGS"],
                                "workdir": env["CLOUDPEAK_DIR"], "icon": env["CLOUDPEAK_ICON"], "description": env["CLOUDPEAK_DESC"]}
            Path(link).write_bytes(b"lnk")
            return ""
        assert script is shortcut._READ
        return json.dumps(self.links.get(link, {}), ensure_ascii=False)


def _places(tmp_path):
    root, data = tmp_path / "检出 checkout", tmp_path / "home" / "data"
    desk, start = tmp_path / "桌面 Desktop", tmp_path / "开始菜单 Programs"
    return root, data, desk, start


def test_install_writes_the_icon_and_a_shortcut_that_opens_the_app_with_pythonw_in_the_checkout(tmp_path):
    root, data, desk, start = _places(tmp_path)
    shell = FakeShell()
    links = shortcut.install([desk, start], root=root, data_dir=data, run=shell)
    assert links == [desk / shortcut.LINK_NAME, start / shortcut.LINK_NAME] and all(link.exists() for link in links)
    for link in links:
        assert shell.links[str(link)] == {"target": str(root / ".venv" / "Scripts" / "pythonw.exe"), "arguments": "-m cloudpeak app",
                                          "workdir": str(root), "icon": f"{data / 'cloudpeak.ico'},0", "description": shortcut.DESCRIPTION}
    ico = (data / "cloudpeak.ico").read_bytes()
    assert ico == appicon.ico_bytes() and struct.unpack("<HHH", ico[:6]) == (0, 1, len(appicon.SIZES))  # the mark, every size
    rows = shortcut.status([desk, start, tmp_path / "elsewhere"], root=root, data_dir=data, run=shell)
    assert [(r["installed"], r.get("ours"), r.get("current")) for r in rows] == [(True, True, True), (True, True, True), (False, None, None)]
    assert shortcut.remove([desk], root=root, run=shell) == [(desk / shortcut.LINK_NAME, "removed", "")] and not links[0].exists()
    assert shortcut.remove([desk], root=root, run=shell) == [(desk / shortcut.LINK_NAME, "none", "")]


def test_the_shortcut_is_not_named_as_the_installed_apps_which_installing_or_uninstalling_it_replaces_or_deletes():
    nsi = (Path(__file__).resolve().parent.parent / "tools" / "installer.nsi").read_text(encoding="utf-8")
    app_name = re.search(r'^!define APP_NAME "([^"]+)"$', nsi, re.M).group(1)
    for folder in ("$DESKTOP", "$SMPROGRAMS"):  # the folders shortcut.known_folder gives (FOLDERID_Desktop, _Programs)
        assert f'CreateShortCut "{folder}\\${{APP_NAME}}.lnk"' in nsi and f'Delete "{folder}\\${{APP_NAME}}.lnk"' in nsi
    assert shortcut.LINK_NAME.lower() != f"{app_name}.lnk".lower() and shortcut.LINK_NAME.startswith(app_name)


def test_a_shortcut_of_the_same_name_that_opens_something_else_is_left_alone_unless_forced(tmp_path):
    root, data, desk, start = _places(tmp_path)
    shell = FakeShell()
    installed = desk / shortcut.LINK_NAME  # another checkout's: it has the same name
    desk.mkdir(parents=True)
    installed.write_bytes(b"lnk")
    shell.links[str(installed)] = {"target": r"C:\x\other checkout\.venv\Scripts\pythonw.exe", "arguments": "-m cloudpeak app"}
    named = r"另一个检出的云巅教练（C:\x\other checkout）"
    with pytest.raises(shortcut.ShortcutError, match="--force") as refused:
        shortcut.install([start, desk], root=root, data_dir=data, run=shell)
    assert named in str(refused.value)
    assert shell.writes == [] and not (data / "cloudpeak.ico").exists() and not start.exists()  # nothing written at all
    assert shortcut.status([desk], root=root, data_dir=data, run=shell)[0]["ours"] is False
    assert shortcut.remove([desk], root=root, run=shell) == [(installed, "other", named)] and installed.exists()
    shortcut.install([desk], root=root, data_dir=data, run=shell, force=True)
    assert shell.links[str(installed)]["arguments"] == "-m cloudpeak app"
    shell.links[str(installed)]["target"] = "elsewhere.exe"
    assert shortcut.remove([desk], root=root, run=shell, force=True) == [(installed, "removed", "")] and not installed.exists()


def test_a_shortcut_is_described_as_another_checkouts_app_only_when_it_runs_one_else_by_its_command():
    assert shortcut.other_checkout({"target": r"C:\x\别的 检出\.venv\Scripts\PythonW.exe", "arguments": "-m cloudpeak app"}) \
        == PureWindowsPath(r"C:\x\别的 检出")
    assert shortcut.describe({"target": r"C:\x\别的 检出\.venv\Scripts\pythonw.exe", "arguments": "-m cloudpeak app"}) \
        == r"另一个检出的云巅教练（C:\x\别的 检出）"
    for got in ({"target": r"C:\x\别的 检出\.venv\Scripts\pythonw.exe", "arguments": "-m cloudpeak live"},  # not the app
                {"target": r"C:\x\别的 检出\Scripts\pythonw.exe", "arguments": "-m cloudpeak app"},  # not a checkout's .venv
                {"target": r"C:\x\CloudpeakCoach\CloudpeakCoach.exe", "arguments": ""}, {}):
        assert shortcut.other_checkout(got) is None
    assert shortcut.describe({"target": r"C:\Windows\notepad.exe", "arguments": ""}) == r"C:\Windows\notepad.exe"
    assert shortcut.describe({}) == "?"


def test_a_shortcut_of_this_checkout_with_another_icon_or_folder_is_ours_but_not_current(tmp_path):
    root, data, desk, _ = _places(tmp_path)
    shell = FakeShell()
    shortcut.install([desk], root=root, data_dir=data, run=shell)
    shell.links[str(desk / shortcut.LINK_NAME)]["icon"] = r"C:\x\icon.ico,0"
    row = shortcut.status([desk], root=root, data_dir=data, run=shell)[0]
    assert row["ours"] is True and row["current"] is False
    shortcut.install([desk], root=root, data_dir=data, run=shell)  # ours: overwritten without --force
    assert shortcut.status([desk], root=root, data_dir=data, run=shell)[0]["current"] is True


@pytest.mark.parametrize("flags, places", [([], ["desktop"]), (["--start-menu"], ["start-menu"]),
                                           (["--desktop", "--start-menu"], ["desktop", "start-menu"])])
def test_the_command_puts_it_on_the_desktop_unless_told_otherwise(tmp_path, monkeypatch, capsys, flags, places):
    root, data, desk, start = _places(tmp_path)
    shell = FakeShell()
    asked = []
    monkeypatch.setattr(shortcut, "known_folder", lambda place: asked.append(place) or {"desktop": desk, "start-menu": start}[place])
    real_install, real_status = shortcut.install, shortcut.status
    monkeypatch.setattr(shortcut, "install", lambda folders, force=False: real_install(folders, root=root, data_dir=data, run=shell, force=force))
    monkeypatch.setattr(shortcut, "status", lambda folders: real_status(folders, root=root, data_dir=data, run=shell))
    cli.main(["shortcut", "install", *flags])
    assert asked == places and sorted(shell.links) == sorted(str({"desktop": desk, "start-menu": start}[p] / shortcut.LINK_NAME) for p in places)
    out = capsys.readouterr().out
    assert "已放好" in out and "-m cloudpeak app" in out
    cli.main(["shortcut", "status", *flags])
    assert "有：" in capsys.readouterr().out


def test_the_command_with_a_folder_asks_for_no_known_folder_and_refuses_another_programs_shortcut(tmp_path, monkeypatch, capsys):
    root, data, desk, _ = _places(tmp_path)
    shell = FakeShell()
    monkeypatch.setattr(shortcut, "known_folder", lambda place: pytest.fail("--dir names the folder"))
    real_install, real_remove, shortcut_status = shortcut.install, shortcut.remove, shortcut.status
    monkeypatch.setattr(shortcut, "install", lambda folders, force=False: real_install(folders, root=root, data_dir=data, run=shell, force=force))
    monkeypatch.setattr(shortcut, "remove", lambda folders, force=False: real_remove(folders, root=root, run=shell, force=force))
    other = tmp_path / "other"
    other.mkdir()
    (other / shortcut.LINK_NAME).write_bytes(b"lnk")
    shell.links[str(other / shortcut.LINK_NAME)] = {"target": "CloudpeakCoach.exe", "arguments": ""}
    with pytest.raises(SystemExit) as end:
        cli.main(["shortcut", "install", "--dir", str(other)])
    assert end.value.code == 1 and "--force" in capsys.readouterr().err
    with pytest.raises(SystemExit) as end:
        cli.main(["shortcut", "remove", "--dir", str(other)])
    assert end.value.code == 1 and "没删" in capsys.readouterr().out and (other / shortcut.LINK_NAME).exists()
    # another checkout's: status and remove name it as that checkout
    shell.links[str(other / shortcut.LINK_NAME)] = {"target": r"C:\x\R1\.venv\Scripts\pythonw.exe", "arguments": "-m cloudpeak app"}
    monkeypatch.setattr(shortcut, "status", lambda folders: shortcut_status(folders, root=root, data_dir=data, run=shell))
    cli.main(["shortcut", "status", "--dir", str(other)])
    assert r"是另一个检出（C:\x\R1）的，不是这个检出的" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["shortcut", "remove", "--dir", str(other)])
    assert r"打开的是 另一个检出的云巅教练（C:\x\R1），不是这个检出的" in capsys.readouterr().out
    cli.main(["shortcut", "install", "--dir", str(desk)])
    cli.main(["shortcut", "remove", "--dir", str(desk)])
    assert "已删除" in capsys.readouterr().out and not (desk / shortcut.LINK_NAME).exists()


def test_install_says_so_when_the_startup_folder_starts_live_too(tmp_path, monkeypatch, capsys):
    """live (autostart's, at login) and the app the shortcut opens keep each other out nowhere: both would watch a game."""
    from cloudpeak import autostart

    root, data, desk, _ = _places(tmp_path)
    shell = FakeShell()
    startup = tmp_path / "启动 Startup"
    monkeypatch.setattr(autostart, "startup_dir", lambda: startup)
    real_install = shortcut.install
    monkeypatch.setattr(shortcut, "install", lambda folders, force=False: real_install(folders, root=root, data_dir=data, run=shell, force=force))
    cli.main(["shortcut", "install", "--dir", str(desk)])
    assert "开机启动" not in capsys.readouterr().out
    startup.mkdir()
    (startup / autostart.LINK_NAME).write_bytes(b"lnk")
    cli.main(["shortcut", "install", "--dir", str(desk)])
    out = capsys.readouterr().out
    assert "已放好" in out and "开机启动也装着" in out and str(startup / autostart.LINK_NAME) in out and "autostart remove" in out
    assert (startup / autostart.LINK_NAME).read_bytes() == b"lnk"  # said, not changed


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' known folders")
def test_the_desktop_and_the_start_menu_are_the_users_known_folders():
    # only asks Windows where they are: nothing is written there
    for place in shortcut.PLACES:
        assert shortcut.known_folder(place).is_dir()


def test_the_app_command_runs_without_a_console_as_pythonw_starts_it(monkeypatch):
    """pythonw.exe gives the program no sys.stdout / sys.stderr (None): the CLI's start and `app --quit` (no app
    running in the suite's home) end without touching them."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    with pytest.raises(SystemExit) as end:
        cli.main(["app", "--quit"])
    assert end.value.code == 0

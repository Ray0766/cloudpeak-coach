"""A shortcut that opens the desktop app from a checkout: 云巅教练（源代码）.lnk on the desktop and / or in the Start menu.

The installed app has its own (tools/installer.nsi: the Start menu always, the desktop when its box is ticked); this
is the same for a run from source - the owner's checkout and every contributor's. Its name is not the installed app's
云巅教练.lnk: the installer writes that name and the uninstaller deletes it in these same two folders without asking,
so a shortcut of that name would be replaced or deleted by installing or uninstalling the app; under its own name
the two sit side by side and the Start menu's search tells them apart. The shortcut runs
``<checkout>\\.venv\\Scripts\\pythonw.exe -m cloudpeak app`` in the checkout: no console window (pythonw), the app as
the installer's program runs it (cloudpeak.desktop: the tray icon, the full view, the first run's fetch when there
is no data; what it prints goes to logs\\app.log; a second double click brings the full view to the front). Its icon
is the app's mark (cloudpeak.appicon) written as data\\cloudpeak.ico in the home folder (git ignores data/), again on
every install. The shortcut is written and read through the Windows Script Host as cloudpeak.autostart writes its own.

A 云巅教练（源代码）.lnk that is already there and opens something else - another checkout's - is left alone unless
``force``: install does not overwrite it, remove does not delete it.

``python -m cloudpeak shortcut install | remove | status`` with ``--desktop`` (the default) and / or ``--start-menu``;
``--dir`` a folder instead of those.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path, PureWindowsPath
from typing import Any

from .autostart import AutostartError, Runner, _powershell
from .config import DATA_DIR, ROOT

LINK_NAME = "云巅教练（源代码）.lnk"  # not the installer's 云巅教练.lnk (tools/installer.nsi: APP_NAME): see above
ARGUMENTS = "-m cloudpeak app"
ICON_NAME = "cloudpeak.ico"
DESCRIPTION = "云巅教练：从源代码打开桌面应用（python -m cloudpeak app）"
PLACES = ("desktop", "start-menu")
_KNOWN_FOLDERS = {"desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",  # FOLDERID_Desktop (also when it is moved or in OneDrive)
                  "start-menu": "A77F5D77-2E2B-44C3-A6A2-ABA601054A51"}  # FOLDERID_Programs: Start Menu\Programs

_WRITE = r"""
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:CLOUDPEAK_LNK)
$s.TargetPath = $env:CLOUDPEAK_TARGET
$s.Arguments = $env:CLOUDPEAK_ARGS
$s.WorkingDirectory = $env:CLOUDPEAK_DIR
$s.IconLocation = $env:CLOUDPEAK_ICON
$s.Description = $env:CLOUDPEAK_DESC
$s.Save()
"""
_READ = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:CLOUDPEAK_LNK)
@{target = $s.TargetPath; arguments = $s.Arguments; workdir = $s.WorkingDirectory; icon = $s.IconLocation; description = $s.Description} | ConvertTo-Json -Compress
"""


class ShortcutError(AutostartError):
    pass


def known_folder(place: str) -> Path:
    """The current user's folder for ``place`` ("desktop", "start-menu"), as Windows has it (SHGetKnownFolderPath)."""
    import ctypes
    import ctypes.wintypes as wt
    import uuid

    if sys.platform != "win32":
        raise ShortcutError("快捷方式只在 Windows 上有")

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

    guid = GUID.from_buffer_copy(uuid.UUID(_KNOWN_FOLDERS[place]).bytes_le)
    shell32, ole32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
    shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wt.DWORD, wt.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
    shell32.SHGetKnownFolderPath.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    path = ctypes.c_wchar_p()
    hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path))
    try:
        if hr != 0 or not path.value:
            raise ShortcutError(f"找不到{'桌面' if place == 'desktop' else '开始菜单'}文件夹（0x{hr & 0xFFFFFFFF:08x}）")
        return Path(path.value)
    finally:
        ole32.CoTaskMemFree(ctypes.cast(path, ctypes.c_void_p))


def command(root: Path = ROOT, data_dir: Path = DATA_DIR) -> dict[str, str]:
    """What the shortcut runs and shows: {target, arguments, workdir, icon}."""
    root = Path(root)
    return {"target": str(root / ".venv" / "Scripts" / "pythonw.exe"), "arguments": ARGUMENTS, "workdir": str(root),
            "icon": f"{Path(data_dir) / ICON_NAME},0"}


def write_icon(data_dir: Path = DATA_DIR) -> Path:
    """The app's mark as an .ico in ``data_dir`` (rewritten: the mark may have changed since the last install)."""
    from .appicon import ico_bytes

    path = Path(data_dir) / ICON_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(ico_bytes())
    return path


def read(link: Path, run: Runner = _powershell) -> dict[str, Any]:
    """{target, arguments, workdir, icon, description} of the shortcut ``link``."""
    try:
        got = json.loads(run(_READ, {"CLOUDPEAK_LNK": str(link)}).strip() or "{}")
    except ValueError as exc:
        raise ShortcutError(f"读不出快捷方式 {link}：{exc}") from exc
    return {k: got.get(k) for k in ("target", "arguments", "workdir", "icon", "description")}


def _same(a: Any, b: str) -> bool:
    return str(a or "").lower() == b.lower()


def ours(got: dict[str, Any], root: Path = ROOT) -> bool:
    """The shortcut opens this checkout's app (whatever its icon)."""
    want = command(root)
    return _same(got.get("target"), want["target"]) and got.get("arguments") == want["arguments"]


def other_checkout(got: dict[str, Any]) -> PureWindowsPath | None:
    """The checkout whose app the shortcut ``got`` opens (``<checkout>\\.venv\\Scripts\\pythonw.exe -m cloudpeak
    app``, what install writes), else None. With ``ours`` false: another checkout's."""
    target = PureWindowsPath(str(got.get("target") or ""))
    if got.get("arguments") != ARGUMENTS or [p.lower() for p in target.parts[-3:]] != [".venv", "scripts", "pythonw.exe"]:
        return None
    return target.parents[2]


def describe(got: dict[str, Any]) -> str:
    """What the shortcut ``got`` opens, in words: another checkout's app as that checkout, else its command."""
    other = other_checkout(got)
    if other is not None:
        return f"另一个检出的云巅教练（{other}）"
    return f"{got.get('target') or '?'} {got.get('arguments') or ''}".rstrip()


def install(folders: list[Path], root: Path = ROOT, data_dir: Path = DATA_DIR, run: Runner = _powershell,
            force: bool = False) -> list[Path]:
    """Write the icon, then LINK_NAME in each of ``folders``; the links written. A LINK_NAME of something else
    already in a folder: ShortcutError before anything is written, unless ``force``."""
    links = [Path(folder) / LINK_NAME for folder in folders]
    if not force:
        for link in links:
            if link.exists():
                got = read(link, run)
                if not ours(got, root):
                    raise ShortcutError(f"{link} 已经有了，打开的是 {describe(got)}：没有覆盖。要换成这个检出的，加 --force")
    write_icon(data_dir)
    cmd = command(root, data_dir)
    for link in links:
        link.parent.mkdir(parents=True, exist_ok=True)
        run(_WRITE, {"CLOUDPEAK_LNK": str(link), "CLOUDPEAK_TARGET": cmd["target"], "CLOUDPEAK_ARGS": cmd["arguments"],
                     "CLOUDPEAK_DIR": cmd["workdir"], "CLOUDPEAK_ICON": cmd["icon"], "CLOUDPEAK_DESC": DESCRIPTION})
        if not link.exists():
            raise ShortcutError(f"快捷方式没有写出来：{link}")
    return links


def remove(folders: list[Path], root: Path = ROOT, run: Runner = _powershell,
           force: bool = False) -> list[tuple[Path, str, str]]:
    """Delete LINK_NAME from each of ``folders``: [(link, "removed" | "none" | "other", what it opens)]; "other" is
    one that opens something else (``describe``: the third item, empty for the others), left there unless ``force``."""
    out = []
    for folder in folders:
        link = Path(folder) / LINK_NAME
        if not link.exists():
            out.append((link, "none", ""))
            continue
        got = None if force else read(link, run)
        if got is not None and not ours(got, root):
            out.append((link, "other", describe(got)))
        else:
            link.unlink()
            out.append((link, "removed", ""))
    return out


def status(folders: list[Path], root: Path = ROOT, data_dir: Path = DATA_DIR, run: Runner = _powershell) -> list[dict[str, Any]]:
    """For each folder {path, installed} and, when there is one, what it runs and ``ours`` (this checkout's app) and
    ``current`` (also in the checkout, with the icon in data_dir)."""
    want = command(root, data_dir)
    out = []
    for folder in folders:
        link = Path(folder) / LINK_NAME
        row: dict[str, Any] = {"path": str(link), "installed": link.exists()}
        if link.exists():
            try:
                got = read(link, run)
            except AutostartError as exc:
                out.append(row | {"error": str(exc)})
                continue
            row.update(got)
            row["ours"] = ours(got, root)
            row["current"] = row["ours"] and _same(got.get("workdir"), want["workdir"]) and _same(got.get("icon"), want["icon"])
        out.append(row)
    return out

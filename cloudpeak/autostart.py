"""Start the live panel at Windows login: a shortcut in the user's Startup folder.

The shortcut runs ``<repo>\\.venv\\Scripts\\python.exe -m cloudpeak live --no-browser`` in the repo
folder, in a minimized console window (WindowStyle 7). Not ``pythonw``: uvicorn's logging needs a
console (see cli._serve). The shortcut is written and read through the Windows Script Host
(``WScript.Shell`` via PowerShell), which handles any characters in the paths.

``python -m cloudpeak autostart install | remove | status`` (``--dir`` points at another folder).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Callable

from .config import ROOT

LINK_NAME = "cloudpeak live.lnk"
ARGUMENTS = "-m cloudpeak live --no-browser"
WINDOW_MINIMIZED = 7  # SW_SHOWMINNOACTIVE: the console starts minimized and does not take focus
DESCRIPTION = "cloudpeak live panel (remove: python -m cloudpeak autostart remove)"

_WRITE = r"""
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:CLOUDPEAK_LNK)
$s.TargetPath = $env:CLOUDPEAK_TARGET
$s.Arguments = $env:CLOUDPEAK_ARGS
$s.WorkingDirectory = $env:CLOUDPEAK_DIR
$s.WindowStyle = [int]$env:CLOUDPEAK_STYLE
$s.Description = $env:CLOUDPEAK_DESC
$s.Save()
"""
_READ = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:CLOUDPEAK_LNK)
@{target = $s.TargetPath; arguments = $s.Arguments; workdir = $s.WorkingDirectory; window_style = $s.WindowStyle} | ConvertTo-Json -Compress
"""


class AutostartError(RuntimeError):
    pass


def startup_dir() -> Path:
    """The current user's Startup folder."""
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def command(root: Path = ROOT) -> dict[str, str]:
    """What the shortcut runs: {target, arguments, workdir}."""
    root = Path(root)
    return {"target": str(root / ".venv" / "Scripts" / "python.exe"), "arguments": ARGUMENTS, "workdir": str(root)}


def _powershell(script: str, env: dict[str, str]) -> str:
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            env={**os.environ, **env}, capture_output=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AutostartError(f"PowerShell 运行失败：{exc}") from exc
    if done.returncode != 0:
        raise AutostartError("PowerShell 出错：" + done.stderr.decode("utf-8", errors="replace").strip()[:300])
    return done.stdout.decode("utf-8", errors="replace")


Runner = Callable[[str, dict[str, str]], str]


def install(folder: Path | None = None, root: Path = ROOT, run: Runner = _powershell) -> Path:
    """Write (or overwrite) the Startup shortcut; returns its path."""
    folder = Path(folder) if folder is not None else startup_dir()
    folder.mkdir(parents=True, exist_ok=True)
    link = folder / LINK_NAME
    cmd = command(root)
    run(_WRITE, {"CLOUDPEAK_LNK": str(link), "CLOUDPEAK_TARGET": cmd["target"], "CLOUDPEAK_ARGS": cmd["arguments"],
                 "CLOUDPEAK_DIR": cmd["workdir"], "CLOUDPEAK_STYLE": str(WINDOW_MINIMIZED), "CLOUDPEAK_DESC": DESCRIPTION})
    if not link.exists():
        raise AutostartError(f"快捷方式没有写出来：{link}")
    return link


def remove(folder: Path | None = None) -> bool:
    """Delete the Startup shortcut; False when there was none."""
    link = (Path(folder) if folder is not None else startup_dir()) / LINK_NAME
    if not link.exists():
        return False
    link.unlink()
    return True


def status(folder: Path | None = None, root: Path = ROOT, run: Runner = _powershell) -> dict[str, Any]:
    """{installed, path, target, arguments, workdir, window_style, current}: ``current`` is True when the
    shortcut runs this repo's live command minimized."""
    link = (Path(folder) if folder is not None else startup_dir()) / LINK_NAME
    out: dict[str, Any] = {"installed": link.exists(), "path": str(link)}
    if not link.exists():
        return out
    try:
        got = json.loads(run(_READ, {"CLOUDPEAK_LNK": str(link)}).strip() or "{}")
    except (AutostartError, ValueError) as exc:
        return out | {"error": str(exc)}
    want = command(root)
    out.update({k: got.get(k) for k in ("target", "arguments", "workdir", "window_style")})
    out["current"] = (
        str(got.get("target") or "").lower() == want["target"].lower()
        and got.get("arguments") == want["arguments"]
        and str(got.get("workdir") or "").lower() == want["workdir"].lower()
        and got.get("window_style") == WINDOW_MINIMIZED
    )
    return out

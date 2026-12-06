"""First run, from a fresh clone to a panel with data: what setup.bat runs.

    <any Python 3.10+> tools\\install.py [arguments of ``python -m cloudpeak setup``, e.g. --set 19]

Three stages, each said before it starts:

  1. a virtual environment in .venv                       (kept when it is already there)
  2. the pinned dependencies of requirements.txt, by pip  (installs only what is missing)
  3. the data: ``python -m cloudpeak setup``              (set data, tier lists, MetaTFT and Blitz comps, icons)

Safe to run again. Only the standard library is used: this runs on whatever Python the person has,
before any dependency is installed.

Why this is not in setup.bat itself: cmd.exe loses its place in a batch file that has non-ASCII
characters in it. In a new console window (a double-click) it skipped 52 bytes of setup.bat and ran the
second half of a Chinese ``echo`` line as a command (measured 2026-11-27, Windows 11, every start code
page); which bytes it skips depends on the file, so the next edit could have dropped the pip line. The
.bat files are therefore ASCII only (tests/test_setup.py holds them to it) and everything a person reads
during the install is printed from here, or typed from the UTF-8 files next to this one.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Callable, Sequence

ROOT = Path(__file__).resolve().parent.parent
# Windows without long paths enabled: a file of a package must fit in 259 characters. The longest one of the
# pinned packages is 124 characters below this folder (onnxruntime), 147 with the optional coach (anthropic).
LONG_PATH = 100

OLD_PYTHON = "这个 Python 是 {version}，需要 3.10 或更新的版本。先装 Python 3.11（https://www.python.org/downloads/ ，安装时勾上 Add python.exe to PATH），再运行 setup.bat。"
HAVE_VENV = "[1/3] 虚拟环境 .venv 已经有了，接着用"
MAKE_VENV = "[1/3] 建立虚拟环境 .venv（用 Python {version}）…"
LONG_PATH_TIP = ("提示：这个文件夹的路径超过 100 个字符。Windows 默认限制路径长度，pip 可能装不上某些包；"
                 "装不上时把整个文件夹挪到短一点的位置（例如 C:\\tft）再运行 setup.bat。")
INSTALL = "[2/3] 安装依赖：requirements.txt 里锁定的版本，第一次要下载约 120 MB（装好后 .venv 约 360 MB）…"
FETCH = "[3/3] 取数据 …"
FAIL_PIP = ("依赖没装上，见上面 pip 的报错。requirements.txt 是在 Python 3.11 上锁定的：别的 Python 版本缺某个包时，"
            "装 Python 3.11 后删掉 .venv 文件夹再运行 setup.bat。")
FAIL = "没有全部完成，见上面的说明；修好后再运行一次 setup.bat 即可，已经做完的部分不会重来。"
STOPPED = "已中断。再运行一次 setup.bat 会接着做，已经做完的部分不会重来。"

Run = Callable[[Sequence[str], Path], int]


def venv_python(root: Path) -> Path:
    return root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _say(text: str) -> None:
    print(text, flush=True)  # before the next stage's own output, also when this goes to a file


def _run(command: Sequence[str], cwd: Path) -> int:
    return subprocess.call([str(part) for part in command], cwd=str(cwd), env=dict(os.environ, PYTHONUTF8="1"))


def install(root: Path = ROOT, args: Sequence[str] = (), say: Callable[[str], None] = _say, run: Run = _run,
            python: str = sys.executable) -> int:
    """The three stages in ``root``; the exit status (0: all done). ``run(command, cwd) -> status`` starts a stage."""
    py = venv_python(root)
    if py.exists():
        say(HAVE_VENV)
    else:
        say(MAKE_VENV.format(version=platform.python_version()))
        if run([python, "-m", "venv", ".venv"], root) != 0:
            say(FAIL)
            return 1
    if os.name == "nt" and len(str(root)) > LONG_PATH:
        say(LONG_PATH_TIP)
    say(INSTALL)
    if run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "-r", "requirements.txt"], root) != 0:
        say(FAIL_PIP)
        return 1
    say(FETCH)
    if run([str(py), "-m", "cloudpeak", "setup", *args], root) != 0:
        say(FAIL)  # the setup command has said which source failed and how to retry it alone
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    if sys.version_info < (3, 10):
        _say(OLD_PYTHON.format(version=platform.python_version()))
        return 1
    try:
        return install(args=list(sys.argv[1:] if argv is None else argv))
    except KeyboardInterrupt:
        _say(STOPPED)
        return 1


if __name__ == "__main__":
    sys.exit(main())

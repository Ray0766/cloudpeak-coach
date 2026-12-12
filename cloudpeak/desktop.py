"""The desktop app: what the installer's program runs (tools/build_app.py packages it; from a checkout,
``python -m cloudpeak app`` runs the same).

* No console window at any time: the program is built without one, and what the tool prints goes to
  ``logs/app.log`` in the home folder (config.home_dir: ``%LOCALAPPDATA%\\CloudpeakCoach`` for the app).
* One instance per home folder (a named mutex, ``SingleInstance``): a second start asks the running one to open its
  full view and ends; ``--quit`` asks it to end (what the installer and the uninstaller do before they touch the files).
* A tray icon (cloudpeak.tray): 打开全屏版, 重新取数据, 自检, 退出, and the update notice when there is one.
* The first run fetches what ``setup`` fetches, its progress on a page of the app (cloudpeak.firstrun), and then
  the panel starts in data mode as in ``live`` (cli.make_live). Observing the game is opt-in on every launch.
  The page and the panel share one server: ``Switch`` sends a request to the first-run page until the
  panel is up, and ``/setup`` to it always.
* The port: ``app.port`` (8780), not the source version's 8770, so the app and a developer's panel never ask for
  the same one; when it is taken, the next free one of the nine after it (``pick_port``); data/app.json and the
  tray's tooltip say which.
* The full view opens in an Edge window of its own (``FullView``: app mode, its own profile in data/view-profile, in
  a job object that ends it with the app), else in the default browser. Measured 2026-11-28 against the packaged
  panel (three runs each, until a window carries the page's title): the app window 0.75-0.95 s (1.4 s on a new
  profile) against 0.72-0.88 s for a tab of a browser that is not running and 0.15-0.17 s for a tab of one that is;
  about 0.8 GB of working set over its processes against 0.9 GB for a browser window with the tab; the profile 36 MB.
  The window is taken for what does not depend on the player's browser: the same Edge and profile on every machine
  (the strip needs Edge anyway), a window of the app's own that a second start or the tray brings to the front
  (no new tab each time) and that ends with the app, no address bar or tabs.
* The update check (cloudpeak.update): notify only, off with ``app: {update_check: false}``.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
from typing import Any, Callable

from . import __version__

APP_TITLE = "云巅教练"
HANDOVER_WAIT_S = 15.0  # a second start waits this long for the first one's window (it may be starting)
QUIT_WAIT_S = 20.0  # --quit waits this long for the running app to end
PORT_TRIES = 10  # app.port and the nine after it
LOG_KEEP = 2_000_000  # bytes of logs/app.log kept: a bigger one is moved to app.log.1 at the start
VIEW_PROFILE = "view-profile"  # the full view's Edge profile, in data/
# the self-test's strip, in data/: not the live strip's profile (data/strip-profile), whose Edge runs while a game is
# on - a launch there would be handed to that Edge (a second window over the game) and empty its temp folder
SELFTEST_PROFILE = "selftest-profile"
SETTLE_S = 1.5  # FullView.open: how long an Edge of ours with no window is watched for a window or its end


# ------------------------------------------------------------------ names, ports, the instance


def instance_key(home: Path) -> str:
    """A short name for the home folder: one app per home folder runs at a time."""
    return hashlib.sha1(os.path.normcase(str(home)).encode("utf-8")).hexdigest()[:10]


def window_title(home: Path) -> str:
    """The title of the running app's hidden window (cloudpeak.tray), how a second start or --quit finds it."""
    return f"{APP_TITLE} {instance_key(home)}"


def mutex_name(home: Path) -> str:
    return f"Local\\CloudpeakCoach-{instance_key(home)}"


class SingleInstance:
    """A named mutex: ``first`` is True for the process that made it. Held until ``release`` or the process ends."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.handle = None
        self.first = True
        if sys.platform != "win32":
            return
        import ctypes
        import ctypes.wintypes as wt

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = wt.HANDLE
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
        self.handle = k32.CreateMutexW(None, False, name)
        self.first = bool(self.handle) and ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS

    def release(self) -> None:
        if self.handle:
            import ctypes

            ctypes.windll.kernel32.CloseHandle(self.handle)
            self.handle = None


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def pick_port(host: str, first: int, tries: int = PORT_TRIES, is_free: Callable[[str, int], bool] = port_free) -> int | None:
    """``first`` or the next free one of the ``tries - 1`` after it; None when all are taken."""
    for port in range(int(first), int(first) + tries):
        if is_free(host, port):
            return port
    return None


def state_path() -> Path:
    from .config import DATA_DIR

    return DATA_DIR / "app.json"


def write_state(path: Path, pid: int, port: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pid": pid, "port": port, "version": __version__}), encoding="utf-8")


def read_state(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# ------------------------------------------------------------------ the output, a message without a console


def log_to_file(logs_dir: Path) -> Path:
    """stdout and stderr into logs/app.log (UTF-8, line by line), the old log moved to app.log.1 when big."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    path = logs_dir / "app.log"
    try:
        if path.stat().st_size > LOG_KEEP:
            os.replace(path, logs_dir / "app.log.1")
    except OSError:
        pass
    fh = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stderr = fh
    try:
        import faulthandler

        faulthandler.enable(fh)
    except Exception:
        pass
    return path


def message_box(text: str, title: str = APP_TITLE) -> None:
    """A Windows message box (there is no console to print to)."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 | 0x10000)  # MB_ICONERROR | MB_SETFOREGROUND
    else:
        print(text, file=sys.stderr)


def pick_pack_file(initial_dir: Path | None = None) -> str | None:
    """Windows' own 打开 dialog for a data pack (*.zip), starting in ``initial_dir``; the chosen path, None when
    cancelled. Modal, on the calling thread (which it makes a COM apartment for the dialog's shell parts)."""
    if sys.platform != "win32":
        return None
    import ctypes
    import ctypes.wintypes as wt

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [("lStructSize", wt.DWORD), ("hwndOwner", wt.HWND), ("hInstance", wt.HINSTANCE), ("lpstrFilter", wt.LPCWSTR),
                    ("lpstrCustomFilter", wt.LPWSTR), ("nMaxCustFilter", wt.DWORD), ("nFilterIndex", wt.DWORD), ("lpstrFile", wt.LPWSTR),
                    ("nMaxFile", wt.DWORD), ("lpstrFileTitle", wt.LPWSTR), ("nMaxFileTitle", wt.DWORD), ("lpstrInitialDir", wt.LPCWSTR),
                    ("lpstrTitle", wt.LPCWSTR), ("Flags", wt.DWORD), ("nFileOffset", wt.WORD), ("nFileExtension", wt.WORD),
                    ("lpstrDefExt", wt.LPCWSTR), ("lCustData", wt.LPARAM), ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", wt.LPCWSTR),
                    ("pvReserved", ctypes.c_void_p), ("dwReserved", wt.DWORD), ("FlagsEx", wt.DWORD)]

    buf = ctypes.create_unicode_buffer(1024)
    filt = ctypes.create_unicode_buffer("云巅教练数据包 (*.zip)\0*.zip\0所有文件 (*.*)\0*.*\0\0")
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.lpstrFilter = ctypes.cast(filt, wt.LPCWSTR)
    ofn.lpstrFile = ctypes.cast(buf, wt.LPWSTR)
    ofn.nMaxFile = len(buf)
    ofn.lpstrInitialDir = str(initial_dir) if initial_dir else None
    ofn.lpstrTitle = "选朋友发来的云巅教练数据包"
    ofn.Flags = 0x00080000 | 0x00001000 | 0x00000800 | 0x00000008  # EXPLORER | FILEMUSTEXIST | PATHMUSTEXIST | NOCHANGEDIR
    ole32 = ctypes.windll.ole32
    inited = ole32.CoInitializeEx(None, 0x2) in (0, 1)  # COINIT_APARTMENTTHREADED (S_OK, S_FALSE)
    try:
        ok = ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn))
    finally:
        if inited:
            ole32.CoUninitialize()
    return buf.value if ok and buf.value else None


def reveal_file(path: Path) -> None:
    """Open the folder of ``path`` in Explorer with the file selected."""
    if sys.platform == "win32":
        subprocess.Popen(["explorer", f"/select,{path}"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# ------------------------------------------------------------------ one server for the first run and the panel


class Switch:
    """The server's app (ASGI): a request goes to ``target`` (the panel) once it is set, else to ``fallback`` (the
    first-run page); the first-run routes (firstrun.ROUTES) go to ``fallback`` always."""

    def __init__(self, fallback: Any, keep: tuple[str, ...] = ()) -> None:
        self.fallback = fallback
        self.target: Any = None
        self.keep = keep

    def route(self, path: str) -> Any:
        if self.target is None or any(path == p or path.startswith(p + "/") for p in self.keep):
            return self.fallback
        return self.target

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":  # the server is run with lifespan off; answer one anyway
            message = await receive()
            await send({"type": message["type"] + ".complete"})
            return
        await self.route(scope.get("path") or "/")(scope, receive, send)


# ------------------------------------------------------------------ the full view


class FullView:
    """The full view in an Edge window of its own (app mode, its own profile, in a job object: closed with the app);
    in the default browser when there is no Edge. ``open(url)`` brings an open window to the front instead of
    opening a second one.

    The launched Edge is known by its process object (``proc``, the Popen), not by its process id alone: while the
    object is held, Windows gives that id to no other process, so a window of the player's own Edge is never taken
    for ours (an id kept after the handle is gone can be any new msedge.exe of the player's)."""

    def __init__(self, profile: Path, edge: str | None = None, browser: Callable[[str], Any] = webbrowser.open,
                 popen: Callable[..., Any] = subprocess.Popen) -> None:
        from .stripwin import find_edge

        self.profile = Path(profile)
        self.edge = edge if edge is not None else find_edge()
        self.browser = browser
        self.popen = popen
        self.proc: Any = None  # the Edge browser process of the profile (the first launch), held until close()
        self.job: Any = None
        self.clock: Callable[[], float] = time.monotonic
        self.sleep: Callable[[float], Any] = time.sleep
        self.launched = float("-inf")  # when proc was started (clock)
        self._lock = threading.RLock()  # the tray's thread and the refetch thread both open it

    @property
    def root(self) -> int | None:
        return self.proc.pid if self.proc is not None else None

    def command(self, url: str) -> list[str]:
        from .stripwin import EDGE_ARGS

        return [str(self.edge), f"--app={url}", f"--user-data-dir={self.profile}", *EDGE_ARGS, "--start-maximized"]

    def _alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def windows(self) -> list[int]:
        """The open full-view windows (visible, titled top-level windows of our Edge)."""
        if not self._alive() or sys.platform != "win32":
            return []
        import ctypes
        import ctypes.wintypes as wt

        from .stripwin import EDGE_CLASS, _class, _pid_of, _text, process_tree

        pids = process_tree(int(self.root))  # type: ignore[arg-type]
        found: list[int] = []
        user32 = ctypes.windll.user32
        proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

        def each(hwnd, _lparam):
            h = int(hwnd or 0)
            if h and user32.IsWindowVisible(hwnd) and _pid_of(h) in pids and _class(h) == EDGE_CLASS and _text(h):
                found.append(h)
            return True

        user32.EnumWindows(proc(each), 0)
        return found

    def open(self, url: str, fresh: bool = False) -> str:
        """"focused" (a window was open and is brought to the front), "window" (an Edge of ours was started on
        ``url``), "starting" (one was started moments ago and its window is not there yet: no second one) or "tab"
        (no Edge: the default browser). ``fresh``: the page must be loaded anew, so the open window is closed and a new
        one started on ``url``.

        A window is always opened by an Edge started here, never handed to the one that runs: a launch on a profile
        whose Edge runs gives that Edge the address and ends, and an Edge whose last window was just closed (by a
        fresh open, or by the player) is ending: the address handed to it opened no window (the verifier's run), or
        the launch became a browser of its own outside the job, its window not known as ours and left open when the
        app ended (measured 2026-11-28 on a desktop of its own). So an Edge of ours with no window to keep is ended
        first: WM_CLOSE to its windows, up to CLOSE_WAIT_S for it to end, then its job. An Edge started less than
        FIND_TIMEOUT_S ago that has no window is starting (a click that came twice) or ending (its window was closed
        at once: it ended 0.25 s after WM_CLOSE, measured): up to SETTLE_S tells which."""
        if not self.edge:
            self.browser(url)
            return "tab"
        from .stripwin import FIND_TIMEOUT_S

        with self._lock:
            wins = self.windows()
            if not wins and not fresh and self._alive() and self.clock() - self.launched < FIND_TIMEOUT_S:
                wins = self._settle()
                if not wins and self._alive():
                    return "starting"  # its window is on the way: no second Edge
            if wins and not fresh:
                self._focus(wins[0])
                return "focused"
            if self._alive():
                self._end(wins)
            self.close()  # the job of an Edge that has ended
            self._launch(url)
            return "window"

    def _settle(self) -> list[int]:
        """Our Edge has no window: up to SETTLE_S for it to show one (it is starting) or to end (it was ending)."""
        t0 = self.clock()
        while True:
            wins = self.windows()
            if wins or not self._alive() or self.clock() - t0 >= SETTLE_S:
                return wins
            self.sleep(0.05)

    def _launch(self, url: str) -> None:
        from .stripwin import edge_env

        proc = self.popen(self.command(url), env=edge_env(self.profile), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)
        self.proc, self.launched = proc, self.clock()
        if sys.platform == "win32":
            from .stripwin import _Job

            self.job = _Job()
            self.job.assign(proc.pid)

    def _end(self, wins: list[int]) -> None:
        """Our Edge ends: WM_CLOSE to its windows, up to CLOSE_WAIT_S for it to go, then its job (what is left)."""
        from .stripwin import CLOSE_WAIT_S

        proc = self.proc
        for h in wins:
            self._post_close(h)
        try:
            proc.wait(timeout=CLOSE_WAIT_S)
        except subprocess.TimeoutExpired:
            pass
        self.close()

    def _post_close(self, hwnd: int) -> None:
        import ctypes

        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE to a window of our own Edge

    def _focus(self, hwnd: int) -> None:
        import ctypes

        user32 = ctypes.windll.user32
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)

    def close(self) -> None:
        """End our Edge (the windows and its processes)."""
        with self._lock:
            if self.job is not None:
                self.job.close(terminate=True)
                self.job = None
            self.proc = None


# ------------------------------------------------------------------ the app


class DesktopApp:
    """The running app: the tray, the server, the first run, the panel. ``run()`` returns when it is quit."""

    def __init__(self, cfg: dict[str, Any], *, open_view: bool = True, tray_icon: bool = True, log: Callable[[str], Any] | None = None,
                 first_run: Any = None, full_view: FullView | None = None, popen: Callable[..., Any] = subprocess.Popen,
                 pick_file: Callable[[], str | None] | None = None, reveal: Callable[[Path], Any] = reveal_file,
                 data_dir: Path | None = None) -> None:
        """``first_run`` (a firstrun.FirstRun), ``full_view``, ``popen`` (the self-test's process), ``pick_file`` (the
        打开 dialog for a data pack), ``reveal`` (Explorer on an exported pack) and ``data_dir`` replace the real ones
        (tests)."""
        from . import firstrun
        from .config import DATA_DIR, HOME, LOGS_DIR

        self.cfg = cfg
        self.home = HOME
        self.log_path = LOGS_DIR / "app.log"
        self.say = log or (lambda line: print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}", flush=True))
        self.open_at_start = open_view
        self.tray_icon = tray_icon
        self.set_key = str(cfg["set"]["key"])
        self.channel = str(cfg["set"]["channel"])
        self.data_dir = Path(data_dir) if data_dir is not None else DATA_DIR
        self.pick_file = pick_file or (lambda: pick_pack_file(self._downloads()))
        self.reveal = reveal
        self.pack: dict[str, Any] = {"state": "", "text": ""}  # the last export / import: choosing, working, done, failed
        self.host = str((cfg.get("server") or {}).get("host") or "127.0.0.1")
        self.port: int | None = None
        self.phase = "idle"  # idle, fetching (the first run's), starting, ready, error
        self.error = ""
        self.monitor: Any = None
        self.update: Any = None
        self.updates: Any = None
        self.tray: Any = None
        self.server: Any = None
        self.popen = popen
        self.selftest_proc: Any = None
        self._lock = threading.Lock()
        self.firstrun = first_run or firstrun.FirstRun(cfg, self.set_key, self.channel)
        self.firstrun.on_end = self._fetched
        self.switch = Switch(firstrun.app(self.view, {"retry": self.firstrun.retry, "continue": self.start_panel},
                                          upload=self.upload_pack), keep=firstrun.ROUTES)
        self.full = full_view or FullView(DATA_DIR / VIEW_PROFILE)

    # -- what the page and the tray see

    @property
    def url(self) -> str:
        shown = "127.0.0.1" if self.host in ("0.0.0.0", "::") else self.host
        return f"http://{shown}:{self.port}/"

    def view(self) -> dict[str, Any]:
        """What the first-run page shows: the fetch's state, and the panel's once the fetch is not running
        (phase: idle, fetching, done / partial / failed, starting, ready, error)."""
        snap = self.firstrun.snapshot()
        if snap["phase"] == "fetching" or self.phase == "idle":
            phase = snap["phase"]
        else:
            phase = self.phase
        return {**snap, "phase": phase, "error": self.error, "version": __version__, "home": str(self.home), "log": str(self.log_path),
                "pack": dict(self.pack)}

    def busy(self) -> bool:
        return self.firstrun.phase == "fetching" or self.phase == "starting" or self.pack.get("state") in ("choosing", "working")

    # -- actions (the tray's thread, the server's threads)

    def open_view(self, path: str = "", fresh: bool = False) -> None:
        if self.port is None:
            return
        how = self.full.open(self.url + path.lstrip("/"), fresh=fresh)
        self.say(f"全屏版：{how} {self.url}{path.lstrip('/')}")

    def open_download(self) -> None:
        from .update import DOWNLOAD_URL

        webbrowser.open(self.update.download if self.update is not None else DOWNLOAD_URL)

    def refetch(self) -> bool:
        """重新取数据 (after a patch): the panel closes, the first run's fetch runs again, the panel opens again."""
        if self.busy():
            return False
        self.say("重新取数据：先关面板")
        self._stop_panel()
        with self._lock:
            self.phase = "idle"
        started = self.firstrun.start()
        self.open_view("setup", fresh=True)
        return started

    # -- 数据包 (cloudpeak.datapack): the fetched data, for a friend whose network does not reach the sources

    @staticmethod
    def _downloads() -> Path:
        from .datapack import downloads_dir

        return downloads_dir()

    def _pack_say(self, state: str, text: str, notify: bool = False) -> None:
        self.pack = {"state": state, "text": text, "at": time.time()}
        if text:
            self.say(f"数据包：{text}")
        if notify and self.tray is not None:
            self.tray.notify("云巅教练数据包", text)

    def export_pack(self, folder: Path | None = None) -> Path | None:
        """托盘的「导出数据包」: this set's fetched data into a zip in the Downloads folder, shown in Explorer."""
        from .datapack import PackError, export_pack, file_name

        if self.busy():
            return None
        self._pack_say("working", "正在导出…")
        out = Path(folder or self._downloads()) / file_name(self.set_key)
        try:
            res = export_pack(out, self.set_key, self.channel, self.data_dir)
        except PackError as exc:
            self._pack_say("failed", f"没导出：{exc}", notify=True)
            return None
        except Exception as exc:
            self._pack_say("failed", f"没导出：{type(exc).__name__}: {exc}", notify=True)
            return None
        self._pack_say("done", f"已导出 {res['files']} 个文件（{res['bytes'] / 1e6:.0f} MB）到 {out}。把它发给朋友，"
                               "朋友在托盘菜单点「导入数据包」选它", notify=True)
        try:
            self.reveal(out)
        except OSError:
            pass
        return out

    def import_pack(self, path: str | Path | None = None) -> bool:
        """托盘的「导入数据包」 (``path`` None: the 打开 dialog): check the pack, close the panel, put the pack's data in,
        open the panel."""
        if self.busy():
            return False
        if path is None:
            self._pack_say("choosing", "")
            chosen = self.pick_file()
            if not chosen:
                self._pack_say("", "")
                return False
            path = chosen
        self._pack_say("working", "正在检查数据包…")
        return self._import(Path(path))

    def upload_pack(self, data: bytes) -> bool:
        """The first-run page's 「导入朋友发来的数据包」: the chosen file's bytes, imported on a thread of its own."""
        import tempfile

        if self.busy():
            return False
        self._pack_say("working", "正在检查数据包…")
        fd, tmp = tempfile.mkstemp(prefix="cloudpeak-pack-", suffix=".zip")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        threading.Thread(target=self._import, args=(Path(tmp), False), name="cloudpeak-pack", daemon=True).start()
        return True

    def _import(self, path: Path, keep: bool = True) -> bool:
        """The import itself (the pack state is "working"); ``keep`` False: ``path`` is a temp file of ours, removed after."""
        from .datapack import PackError, check_pack, describe, import_pack

        try:
            try:
                check_pack(path, self.set_key, self.channel)
            except PackError as exc:
                self._pack_say("failed", f"没导入：{exc}", notify=True)
                return False
            self._pack_say("working", "正在导入…（面板先关一下）")
            self._stop_panel()
            with self._lock:
                if self.phase in ("ready", "error"):
                    self.phase = "idle"
            try:
                res = import_pack(path, self.set_key, self.channel, self.data_dir)
            except Exception as exc:  # a pack checked a moment ago: the disk, a file in use
                self._pack_say("failed", f"没导入完：{type(exc).__name__}: {exc}", notify=True)
                if self.firstrun.have_setdata():
                    self.start_panel()
                return False
            self._pack_say("done", f"已导入朋友 {describe(res['made_at'])} 取的数据：{res['files']} 个文件、{res['rows']} 行统计。"
                                   "网络通了以后，托盘菜单「重新取数据」会换成最新的", notify=True)
            self.start_panel()
            return True
        finally:
            if not keep:
                try:
                    os.unlink(path)
                except OSError:
                    pass

    def run_selftest(self) -> bool:
        """托盘的「自检」: ``--selftest`` in a process of its own (selftest_command; its report, logs/selftest.txt,
        opens when it is done), one at a time. No game window or screen access in the child process."""
        if self.selftest_proc is not None and self.selftest_proc.poll() is None:
            self.say("自检：上一次的还没完")
            return False
        from .config import ROOT

        self.selftest_proc = self.popen(selftest_command(), cwd=None if getattr(sys, "frozen", False) else str(ROOT),
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.say("自检：开始（结果写进 logs/selftest.txt，完了会打开）")
        return True

    def quit(self) -> None:
        self.say("退出")
        self.full.close()
        if self.server is not None:
            self.server.should_exit = True

    # -- the first run and the panel

    def _fetched(self, phase: str) -> None:
        self.say(f"取数据结束：{phase}")
        if phase == "done":
            self.start_panel()

    def start_panel(self) -> bool:
        """Build the data-only panel and put it behind the server. Observation is opt-in on every start."""
        with self._lock:
            if self.phase in ("starting", "ready") or self.firstrun.phase == "fetching":
                return False
            self.phase = "starting"
        try:
            from .cli import _weights, make_live
            from .config import load_config
            from .server import serve_hosts
            from .setdata import load_setdata

            cfg = app_config(load_config())
            _weights(cfg)
            setdata = load_setdata(self.set_key)
            if setdata is None:
                raise RuntimeError(f"没有第 {self.set_key} 赛季的静态数据")
            monitor, web = make_live(cfg, self.set_key, setdata, self.host, int(self.port or 0), say=self.say)
            serve_hosts(web, self.host, int(self.port or 0))
            monitor.start()
            self.monitor = monitor
            self.switch.target = web
            with self._lock:
                self.phase = "ready"
            self.say(f"面板已打开：{self.url}")
            return True
        except Exception as exc:
            self.say("面板没能打开：" + "".join(traceback.format_exception(exc)))
            with self._lock:
                self.phase, self.error = "error", f"{type(exc).__name__}: {exc}"
            return False

    def _stop_panel(self) -> None:
        self.switch.target = None
        monitor, self.monitor = self.monitor, None
        if monitor is not None:
            monitor.stop()

    def _begin(self) -> None:
        """After the server listens: the panel, or the first run when the set data is not on disk."""
        t0 = time.monotonic()
        while self.server is not None and not self.server.started and not self.server.should_exit and time.monotonic() - t0 < 30:
            time.sleep(0.05)
        if self.firstrun.have_setdata():
            if self.open_at_start:
                self.open_view()  # the page says 正在打开面板 until the panel is up
            self.start_panel()
        else:
            self.say(f"第一次运行：没有第 {self.set_key} 赛季的数据，开始取")
            self.firstrun.start()
            if self.open_at_start:
                self.open_view()

    def _on_update(self, update: Any) -> None:
        from .update import DOWNLOAD_URL

        self.update = update
        if self.tray is not None:
            self.tray.notify(f"云巅教练有新版本 {update.version}", f"现在是 {__version__}。点这里下载新的安装包：{DOWNLOAD_URL}",
                             on_click=self.open_download)

    def start_tray(self, tray_mod: Any) -> None:
        """The tray (cloudpeak.tray, or a stand-in module): its hidden window, by which a second start and --quit find
        the app, and its icon unless --no-tray. Says when the window did not come up, or the notification area did not
        take the icon (no taskbar yet, Explorer not running: it is added again when Explorer starts), and then how to
        open the full view and quit without the icon's menu."""
        from .config import for_player

        self.tray = tray_mod.Tray(window_title(self.home), f"{APP_TITLE} {__version__} · {self.url}",
                                  actions={tray_mod.OPEN: self.open_view, tray_mod.UPDATE: self.open_download,
                                           # closing the panel waits for the live loop and the strip: not on the tray's thread
                                           tray_mod.REFETCH: lambda: threading.Thread(target=self.refetch, name="cloudpeak-refetch", daemon=True).start(),
                                           tray_mod.EXPORT: lambda: threading.Thread(target=self.export_pack, name="cloudpeak-pack", daemon=True).start(),
                                           tray_mod.IMPORT: lambda: threading.Thread(target=self.import_pack, name="cloudpeak-pack", daemon=True).start(),
                                           tray_mod.SELFTEST: self.run_selftest, tray_mod.QUIT: self.quit},
                                  state=lambda: (self.update.version if self.update is not None else None, self.busy()),
                                  show_icon=self.tray_icon)
        if not self.tray.start():
            self.say("托盘图标没建起来（只能从「开始」菜单再打开一次来打开全屏版；退出：CloudpeakCoach.exe --quit）")
        elif self.tray_icon and not self.tray.icon_shown:
            quit_how = for_player(".venv\\Scripts\\python.exe -m cloudpeak app --quit", "CloudpeakCoach.exe --quit")
            self.say("托盘图标没加上：任务栏没有收下它（资源管理器没在运行或还没起来；它起来时会再加一次）。"
                     f"没有图标时，再打开一次云巅教练是打开全屏版；退出：{quit_how}")

    def run(self) -> int:
        import uvicorn

        from . import tray as tray_mod
        from .config import HOME

        self.port = pick_port(self.host, int((self.cfg.get("app") or {}).get("port") or 8780))
        if self.port is None:
            first = int((self.cfg.get("app") or {}).get("port") or 8780)
            message_box(f"云巅教练没能启动：端口 {first}–{first + PORT_TRIES - 1} 都被占用。"
                        f"在 {HOME / 'config.yaml'} 里写 app: {{port: 另一个端口}} 后再打开。")
            return 1
        write_state(state_path(), os.getpid(), self.port)
        self.say(f"云巅教练 {__version__} 启动：面板 {self.url}，数据在 {self.home}")
        if sys.platform == "win32":
            self.start_tray(tray_mod)
        from .update import update_watch

        self.updates = update_watch(self.cfg, self._on_update, log=self.say)
        if self.updates is not None:
            self.updates.start()
        config = uvicorn.Config(self.switch, host=self.host, port=self.port, log_level="warning", lifespan="off",
                                access_log=False, timeout_graceful_shutdown=2, proxy_headers=False)
        self.server = uvicorn.Server(config)
        threading.Thread(target=self._begin, name="cloudpeak-app-begin", daemon=True).start()
        try:
            self.server.run()
        finally:
            self.shutdown()
        return 0

    def shutdown(self) -> None:
        if self.updates is not None:
            self.updates.stop()
        self.full.close()
        self._stop_panel()
        if self.tray is not None:
            self.tray.close()
        try:
            if (read_state(state_path()) or {}).get("pid") == os.getpid():
                state_path().unlink()
        except OSError:
            pass
        self.say("已退出")


def selftest_command() -> list[str]:
    """How the tray starts the self-test: the packaged program itself, else this Python on the checkout."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--selftest"]
    return [sys.executable, "-m", "cloudpeak", "app", "--selftest"]


def app_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """config.yaml as the app runs it: the AI coach only when its package is there (the app does not bundle it)."""
    import importlib.util

    if importlib.util.find_spec("anthropic") is None:
        cfg.setdefault("coach", {})["enabled"] = False
    return cfg


# ------------------------------------------------------------------ the second start, --quit


def hand_over(home: Path, find: Callable[[str], int | None] | None = None, post: Callable[[int, int], bool] | None = None,
              wait_s: float = HANDOVER_WAIT_S, sleep: Callable[[float], Any] = time.sleep,
              browser: Callable[[str], Any] = webbrowser.open) -> str:
    """A second start: ask the running app to open its full view. "asked", or "browser" when its window did not
    turn up in ``wait_s`` (the full view is opened from data/app.json's port in the default browser), or "none"."""
    from . import tray

    find = find or tray.find_running
    post = post or tray.post
    t0 = time.monotonic()
    while True:
        hwnd = find(window_title(home))
        if hwnd:
            return "asked" if post(hwnd, tray.WM_APP_OPEN) else "none"
        if time.monotonic() - t0 >= wait_s:
            break
        sleep(0.25)
    state = read_state(state_path())
    if state and state.get("port"):
        browser(f"http://127.0.0.1:{int(state['port'])}/")
        return "browser"
    return "none"


def quit_running(home: Path, find: Callable[[str], int | None] | None = None, post: Callable[[int, int], bool] | None = None,
                 wait_s: float = QUIT_WAIT_S, sleep: Callable[[float], Any] = time.sleep,
                 owner: Callable[[int], Any] | None = None, wait_end: Callable[[Any, float], bool] | None = None) -> int:
    """``--quit``: ask the running app to end and wait for it. 0: it ended or none was running; 1: still running.

    Ended means its process has ended, not only its hidden window: the window goes first and the process still holds
    its files open for a moment after (measured 2026-12-06: 70 ms after the window, with the panel up), and the
    uninstaller deletes the program files right after this returns; a file still open stays behind."""
    from . import tray

    find = find or tray.find_running
    post = post or tray.post
    owner = owner or tray.owner_process
    wait_end = wait_end or tray.wait_process
    hwnd = find(window_title(home))
    if not hwnd:
        return 0
    proc = owner(hwnd)
    post(hwnd, tray.WM_CLOSE)
    t0 = time.monotonic()
    while find(window_title(home)):
        if time.monotonic() - t0 >= wait_s:
            if proc is not None:
                wait_end(proc, 0)  # closes the handle
            return 1
        sleep(0.2)
    if proc is None:
        return 0
    return 0 if wait_end(proc, max(0.0, wait_s - (time.monotonic() - t0))) else 1


# ------------------------------------------------------------------ the self-test (the app has no console for `doctor`)


def strip_check(cfg: dict[str, Any], timeout: float = 40.0) -> tuple[bool, str]:
    """The strip window as a game would open it, against a panel of its own on a free port (the strip page, no
    data): the Edge app window inside our topmost host window, then one frame of that window by the window capture
    (cloudpeak.wgc), on a profile of its own (SELFTEST_PROFILE: the app may have the live strip open). Closes it
    again. (ok, what happened)."""
    import tempfile

    import uvicorn

    from .config import DATA_DIR
    from .hub import Hub
    from .plan import PlanStore
    from .server import create_app, serve_hosts
    from .stripwin import StripController, strip_settings, strip_url

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    tmp = Path(tempfile.mkdtemp(prefix="cloudpeak-selftest-"))
    web = create_app(hub=Hub(), plan=PlanStore(tmp / "plan.json", str(cfg["set"]["key"])), get_sheets_payload=dict, valid_comp_ids=set)
    serve_hosts(web, "127.0.0.1", port)
    server = uvicorn.Server(uvicorn.Config(web, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, name="cloudpeak-selftest-panel", daemon=True)
    thread.start()
    ctl = StripController(strip_url("127.0.0.1", port), strip_settings(cfg), profile=DATA_DIR / SELFTEST_PROFILE)
    try:
        if not ctl.edge:
            return False, "没找到 Edge（msedge.exe）"
        t0 = time.monotonic()
        while not server.started and time.monotonic() - t0 < 10:
            time.sleep(0.05)
        ctl.show(None)
        while ctl.window is None and ctl.last_error is None and time.monotonic() - t0 < timeout:
            time.sleep(0.2)
        win = ctl.window
        if win is None:
            return False, f"没打开：{ctl.last_error or '超时'}"
        opened = time.monotonic() - t0
        time.sleep(1.5)  # the page paints
        from .wgc import WindowCapture

        cap = WindowCapture(int(win.host.hwnd))
        try:
            frame = cap.grab(wait_s=1.0)
        finally:
            cap.close()
        lit = int(frame.max()) if frame.size else 0
        ok = frame.ndim == 3 and frame.shape[2] == 3 and lit > 100
        return ok, (f"Edge 窗口在宿主窗口里打开了（{opened:.1f} 秒，物理像素 {win.target}）；按窗口截到 {frame.shape[1]}×{frame.shape[0]} 的一帧"
                    f"（最亮的像素 {lit}{'' if ok else '：像是没画出来'}）")
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        ctl.shutdown()
        server.should_exit = True
        thread.join(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)


def app_hints() -> list[tuple[str, str]]:
    """(what a hint of doctor's or of the capture verdict's says to do in a checkout, what the packaged app's
    self-test says instead), in the order they are replaced: the app has no setup.bat, .venv, doctor or selfcheck;
    it fetches from its tray menu, observes the game only after opt-in and has its port under app:."""
    from .doctor import SELFCHECK, SETUP_HINT

    menu = "托盘图标的菜单"
    return [
        (SETUP_HINT.replace("cloudpeak setup", "pip install -r requirements.txt"), "重新安装云巅教练（程序文件夹里少了文件）"),
        (SETUP_HINT, f"从{menu}点「重新取数据」"),
        ("运行 .venv\\Scripts\\python.exe -m cloudpeak icons sync（只补缺的）", f"从{menu}点「重新取数据」（图标只补缺的）"),
        ("要用：.venv\\Scripts\\python.exe -m pip install -r requirements-coach.txt", "安装版不带"),
        (f"进了对局再运行一次 doctor，会检查截屏和读屏；每个读数读没读到，用 {SELFCHECK} 逐项看",
         "托盘菜单里的「自检」只检查数据与环境。开启实时辅助后，在面板查看读数"),
        (f"读没读到，用 {SELFCHECK} 逐项看", "读没读到，安装版的自检不逐项查"),
        ("开着对局运行 python -m cloudpeak selfcheck --capture", "开启实时辅助后在面板查看截图状态"),
        ("再跑一次 python -m cloudpeak selfcheck --capture", "开启实时辅助后在面板查看截图状态"),
        ("再运行一次 selfcheck --capture", "开启实时辅助后在面板查看截图状态"),
        ("再跑一次 selfcheck --capture", "开启实时辅助后在面板查看截图状态"),
        ("server: {port: 另一个端口}", "app: {port: 另一个端口}"),
    ]


CAPTURE_LABEL = "按窗口截（对局中）"
NO_BACKGROUND = "没查（--wait 0）"  # capcheck's text for the background item when it is not waited for


def capture_check(cfg: dict[str, Any], run: Callable[..., int] | None = None) -> Any:
    """With a game open: the in-game check of the window capture (capcheck, what ``selfcheck --capture`` runs), its
    verdict saved for ``capture.method: auto`` as that command saves it - the app has no other way to make it, and
    without it the screen grab is used, the strip's place blacked out. The background item is left out: it waits
    for the player to bring another window to the front when asked, and the app has no console to ask in (a covered
    game is then not read, as before). Without a game: not checked, and says when to run it. A doctor Row."""
    from . import capcheck
    from .doctor import INFO, OK, Row

    lines: list[str] = []
    try:
        code = (run or capcheck.run)(cfg, wait_s=0.0, say=lines.append, prompt=lines.append)
    except Exception as exc:
        return Row(CAPTURE_LABEL, INFO, f"查的时候出错：{exc!r}"[:400])
    lines = [line.replace(NO_BACKGROUND, "没查（自检只查游戏在前台时：被挡住、不在前台时照旧不读）") for line in lines]
    if not any(line.startswith("按窗口截自检：") for line in lines):  # no game window (or a minimized one): nothing checked
        why = "；".join(lines) or "查不了"
        return Row(CAPTURE_LABEL, INFO, f"没查（{why}）：查过之后，游戏条盖着的地方才读游戏自己的画面")
    head = {0: (OK, "查了，在这台机器的游戏上成立，已记下：之后游戏条盖着的地方也读游戏自己的画面"),
            1: (INFO, "查了，有一项不成立：继续用屏幕截图")}.get(code, (INFO, "查了，没查完：没写结论，之前的结论不变"))
    return Row(CAPTURE_LABEL, head[0], head[1] + "".join("\n    " + line for line in lines))


def app_answers(host: str, port: int) -> bool:
    """Whether the program on ``port`` is this app: its first-run route answers with its snapshot (firstrun.ROUTES are
    served before the panel is up and after; the panel's own routes only after)."""
    import urllib.request

    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    try:
        with urllib.request.urlopen(f"http://{shown}:{port}/api/firstrun", timeout=2) as resp:
            data = json.loads(resp.read(65536).decode("utf-8"))
    except Exception:
        return False
    return isinstance(data, dict) and "phase" in data


def selftest_port(cfg: dict[str, Any], state: dict[str, Any] | None = None, answers: Callable[[str, int], bool] | None = None,
                  is_free: Callable[[str, int], bool] | None = None) -> tuple[int, bool, str]:
    """The port the self-test checks, whether the app itself runs there, and what to add to the line about it. The app
    takes ``app.port`` or, when that is taken, the next free one of the nine after it (``pick_port``), and writes it in
    data/app.json: so the port of the running app (``app_answers`` there) when it runs - the tray's 自检 runs while it
    does, during the first run too - else the one it would take now; ``app.port`` itself when all ten are taken (doctor
    then says that it is taken)."""
    host = str((cfg.get("server") or {}).get("host") or "127.0.0.1")
    first = int((cfg.get("app") or {}).get("port") or 8780)
    state = read_state(state_path()) if state is None else state
    running = (state or {}).get("port")
    if isinstance(running, int) and not isinstance(running, bool) and (answers or app_answers)(host, running):
        return running, True, "" if running == first else f"（{first} 被别的程序占着，云巅教练用的是这个）"
    port = pick_port(host, first, is_free=is_free or port_free)
    if port is None or port == first:
        return first, False, ""
    return port, False, f"（{first} 被别的程序占着，云巅教练打开时会用这个）"


def selftest(cfg: dict[str, Any], strip: bool = True, capture: bool = True, *, data_only: bool = False) -> tuple[list[str], int]:
    """The tray and ``--selftest`` use data_only. For a separate in-game test with ``capture``, the window capture first (its verdict is
    what doctor's capture rows then report); doctor's checks (the packages, the data, Edge, OCR on a drawn card,
    whether this machine can capture a window, the game when one is open, the app's port) and, with ``strip``, the
    strip window and a frame of it by the window capture. (the report's lines, the exit status: 1 when something
    needs fixing)."""
    from .config import is_app
    from .doctor import BAD, OK, Row, report, run

    cfg = copy.deepcopy(cfg)
    port, running, note = selftest_port(cfg)  # the app's port (the one it runs on, or would take), not live's
    cfg.setdefault("server", {})["port"] = port
    cap_row = capture_check(cfg) if not data_only and capture and sys.platform == "win32" else None
    key = str(cfg["set"]["key"])
    rows = run(cfg, key, data_only=True) if data_only else run(cfg, key)
    # doctor knows the panel by its routes: the running app is said to be there also while it fetches (no panel yet)
    said = f"{cfg['server'].get('host') or '127.0.0.1'}:{port} 上是正在运行的云巅教练"
    rows = [Row(r.label, OK if running else r.state, (said if running else r.detail) + note) if r.label == "面板端口" else r
            for r in rows]
    if cap_row is not None:
        rows.append(cap_row)
    if not data_only and strip and sys.platform == "win32":
        ok, text = strip_check(cfg)
        rows.append(Row("游戏条窗口", OK if ok else BAD, text))
    lines, status = report(rows)
    if is_app():  # doctor's hints name the source version's commands: the app's own ways instead
        for source, app in app_hints():
            lines = [line.replace(source, app) for line in lines]
    head = [f"云巅教练 {__version__} 自检，{time.strftime('%Y-%m-%d %H:%M:%S')}，{'安装版' if is_app() else '源代码'}，Python {sys.version.split()[0]}"]
    return head + lines, status


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="CloudpeakCoach", description="云巅教练（桌面应用）")
    p.add_argument("--quit", action="store_true", help="让正在运行的云巅教练退出（安装和卸载时用）")
    p.add_argument("--no-view", action="store_true", help="启动时不打开全屏版（只有托盘图标）")
    p.add_argument("--no-tray", action="store_true", help="不显示托盘图标（测试用：再打开一次仍会打开全屏版，退出用 --quit）")
    p.add_argument("--selftest", action="store_true", help="自检（仅检查数据与环境），结果写进 logs/selftest.txt 并打开")
    p.add_argument("--no-open", action="store_true", help="--selftest：只写文件，不打开")
    return p.parse_args(argv)


def no_ver_command() -> None:
    """Python 3.11's platform module learns the Windows version by running ``ver`` in cmd.exe (``platform._syscmd_ver``,
    which ``win32_ver`` - so ``platform.system``, ``.release``, ``.version`` and ``.uname`` - asks; onnxruntime does on
    import, rapidocr after it). cmd.exe is a console program: started by a process that has no console (the packaged
    app), it gets a console of its own, which subprocess starts hidden (measured 2026-11-28: cmd.exe and conhost.exe in
    the app's process tree, no window seen; with Windows Terminal as the default terminal: not checked). When ``ver``
    gives nothing, ``win32_ver`` takes ``sys.getwindowsversion().platform_version`` (kernel32.dll's version, whatever
    the program's manifest says): here it gives nothing, and no process is started. The build can lag the system's
    (10.0.26100 where ver says 10.0.26300, on the author's machine): what is asked is the release (onnxruntime: 10 or
    later) and whether the build is at least 18362 (rapidocr, for DirectML). Python 3.12 asks WMI first."""
    import platform

    if sys.platform == "win32" and callable(getattr(platform, "_syscmd_ver", None)):
        platform._syscmd_ver = lambda system="", release="", version="", supported_platforms=(): (system, release, version)


def main(argv: list[str] | None = None) -> int:
    from .config import HOME, LOGS_DIR, is_app, load_config

    no_ver_command()  # before anything imports onnxruntime
    args = parse_args(argv)
    if args.quit:  # before the log: the uninstaller runs this, also for a home it is about to remove
        return quit_running(HOME)
    if is_app() or sys.stdout is None or sys.stderr is None:  # the packaged app, or no console (pythonw)
        log_to_file(LOGS_DIR)
    if args.selftest:
        lines, status = selftest(app_config(load_config()), data_only=True)
        out = LOGS_DIR / "selftest.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
        print("\n".join(lines), flush=True)
        if not args.no_open and sys.platform == "win32":
            os.startfile(out)  # type: ignore[attr-defined]
        return status
    inst = SingleInstance(mutex_name(HOME))
    if not inst.first:
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} 已经在运行：{hand_over(HOME)}", flush=True)
        return 0
    try:
        try:
            cfg = app_config(load_config())
        except Exception as exc:  # a config.yaml that does not parse
            message_box(f"云巅教练没能启动：{HOME / 'config.yaml'} 读不了（{exc}）。改好或删掉它再打开。")
            return 1
        return DesktopApp(cfg, open_view=not args.no_view, tray_icon=not args.no_tray).run()
    except Exception as exc:
        traceback.print_exc()
        message_box(f"云巅教练出错退出了：{type(exc).__name__}: {exc}\n\n详情在 {LOGS_DIR / 'app.log'}")
        return 1
    finally:
        inst.release()

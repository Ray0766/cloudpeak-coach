"""Environment check: ``python -m cloudpeak doctor``.

One row per thing the tool needs, in three states: ``OK``; ``!!`` something to fix (the row says
how, and the exit status is 1); ``--`` said but not a fault (no game running, an optional package
that is not installed). A machine that is set up and simply has no game open exits 0.

What is checked: the Python version; the packages of pyproject.toml's dependencies (and how they
differ from the pinned requirements.txt); the set's static data; the sheets; the MetaTFT and Blitz
bundles; the icon cache; Microsoft Edge (the strip window); the OCR engine on a drawn test card; how the
game is captured (capture.method, whether this machine can capture a window, what the in-game check of the
window capture found); the game window, a capture of it and an OCR pass over it when a game is open; the
panel's port.
Nothing here reaches the network (the port check asks only this machine).
"""

from __future__ import annotations

import importlib.util
import json
import socket
import sys
import time
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Callable

from .config import ROOT

OK, BAD, INFO = "ok", "bad", "info"
MARK = {OK: "OK", BAD: "!!", INFO: "--"}
SETUP_HINT = "运行 setup.bat（或 .venv\\Scripts\\python.exe -m cloudpeak setup）"
# import name, distribution: pyproject.toml's dependencies (tests/test_packaging.py keeps the two lists the same)
REQUIRED = (("fastapi", "fastapi"), ("uvicorn", "uvicorn"), ("yaml", "PyYAML"), ("numpy", "numpy"), ("cv2", "opencv-python-headless"),
            ("mss", "mss"), ("rapidocr", "rapidocr"), ("onnxruntime", "onnxruntime"), ("rapidfuzz", "RapidFuzz"))
OPTIONAL = (("anthropic", "anthropic", "赛后 AI 教练"),)


@dataclass
class Row:
    label: str
    state: str  # OK | BAD | INFO
    detail: str

    def line(self) -> str:
        return f"[{MARK[self.state]}] {self.label}：{self.detail}"


def _canon(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def _pins(path: Path) -> dict[str, str]:
    """{distribution: version} of a requirements file's ``name==version`` lines ({} when it is not there)."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    return {_canon(name): version for name, _, version in (ln.partition("==") for ln in lines if "==" in ln and not ln.startswith("#"))}


def _version(dist: str) -> str | None:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return None


def _age(ts: Any) -> str:
    try:
        hours = (time.time() - float(ts)) / 3600
    except (TypeError, ValueError):
        return "时间未知"
    return f"{hours * 60:.0f} 分钟前" if hours < 1 else (f"{hours:.0f} 小时前" if hours < 48 else f"{hours / 24:.0f} 天前")


def check_python() -> Row:
    return Row("Python", OK if sys.version_info[:2] >= (3, 10) else BAD, sys.version.split()[0] + ("" if sys.version_info[:2] >= (3, 10) else "：需要 3.10 以上"))


def check_packages(lock: Path | None = None, find: Callable[[str], Any] = importlib.util.find_spec,
                   version: Callable[[str], str | None] = _version) -> list[Row]:
    """The required packages (missing: a fault), how they differ from the lock, and the optional ones."""
    pins = _pins(lock if lock is not None else ROOT / "requirements.txt")
    missing, drift = [], []
    for module, dist in REQUIRED:
        if find(module) is None:
            missing.append(dist)
            continue
        have, want = version(dist), pins.get(_canon(dist))
        if have and want and have != want:
            drift.append(f"{dist} {have}（锁定 {want}）")
    if missing:
        rows = [Row("依赖", BAD, f"缺 {len(missing)} 个包：{'、'.join(missing)}。{SETUP_HINT.replace('cloudpeak setup', 'pip install -r requirements.txt')}")]
    else:
        text = f"{len(REQUIRED)} 个必需的包都在"
        text += "，版本和 requirements.txt 一致" if pins and not drift else ("" if not drift else f"；和 requirements.txt 不同：{'、'.join(drift)}")
        rows = [Row("依赖", OK, text)]
    for module, dist, what in OPTIONAL:
        have = version(dist) if find(module) is not None else None
        rows.append(Row(f"可选依赖 {dist}", OK if have else INFO,
                        f"{have}（{what}）" if have else f"没装（只有{what}用到；要用：.venv\\Scripts\\python.exe -m pip install -r requirements-coach.txt）"))
    return rows


def check_setdata(set_key: str) -> tuple[Row, Any]:
    from .setdata import load_setdata

    try:
        data = load_setdata(set_key)
    except Exception as exc:
        return Row("静态数据", BAD, f"{exc}。{SETUP_HINT}"), None
    if data is None:
        return Row("静态数据", BAD, f"没有第 {set_key} 赛季的静态数据。{SETUP_HINT}"), None
    return Row("静态数据", OK, f"第 {set_key} 赛季 {data.set_name}，版本 {data.patch}（{data.channel}），{len(data.champions)} 个棋子，{len(data.augments)} 个海克斯"), data


def check_sheets(set_key: str, setdata: Any) -> Row:
    from .config import imported_sheets_dir
    from .importers import last_checked
    from .sheets import AUG_FILE, COMP_FILE, load_sheets, validate_sheets

    try:
        sheets = load_sheets(set_key)
    except Exception as exc:
        return Row("专家榜单", BAD, f"读取失败：{exc}")
    rated = sum(1 for n in sheets.augment_notes.values() if n.rating != "?")
    problems = len(validate_sheets(sheets, setdata)) if setdata is not None else 0
    imported = any((imported_sheets_dir(set_key) / name).exists() for name in (AUG_FILE, COMP_FILE))
    checked = last_checked(set_key)
    text = f"海克斯评级 {rated} 个，阵容 {len(sheets.comps)} 套" + (f"，校验问题 {problems} 个" if problems else "")
    text += f"；榜单上次核对：{_age(checked)}" if checked else ("" if imported else "；还没导入过榜单，只有 data/sheets 里你自己的笔记")
    if not sheets.augment_notes and not sheets.comps:
        return Row("专家榜单", BAD, f"是空的。{SETUP_HINT}")
    return Row("专家榜单", OK, text)


def check_metatft(set_key: str) -> Row:
    from .extstats import load_bundle

    bundle = load_bundle(set_key)
    if not bundle or not bundle.get("comps"):
        return Row("MetaTFT 统计", BAD, f"没有阵容数据：首页的热门阵容和局内的阵容推荐会是空的。{SETUP_HINT}")
    return Row("MetaTFT 统计", OK, f"阵容 {len(bundle['comps'])} 套，{_age(bundle.get('fetched_at'))}取的")


def check_blitz(set_key: str) -> Row:
    from .blitz import load_blitz

    bundle = load_blitz(set_key)
    if not bundle or not bundle.get("comps"):
        return Row("Blitz 阵容", BAD, f"没有：阵容卡没有升级节奏、站位和星级条件。{SETUP_HINT}")
    return Row("Blitz 阵容", OK, f"{len(bundle['comps'])} 套（{(bundle.get('query') or {}).get('patch') or '?'}），{_age(bundle.get('fetched_at'))}取的")


def icons_not_on_disk(folder: Path) -> dict[str, int]:
    """{kind: how many} of the icons the last sync's index lists - the ones it fetched and the ones it could
    not ("missing") - whose file is not in ``folder`` now. {} when all are there or the index cannot be read."""
    from .vision import SYNC_KINDS

    try:
        index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(index, dict):
        return {}
    missing = index.get("missing") if isinstance(index.get("missing"), dict) else {}
    out: dict[str, int] = {}
    for kind in SYNC_KINDS:
        listed = index.get(kind) if isinstance(index.get(kind), dict) else {}
        ids = {str(api) for api in listed} | {str(api) for api in missing.get(kind) or []}
        gone = sum(1 for api in ids if not (folder / kind / f"{api}.png").exists())
        if gone:
            out[kind] = gone
    return out


def check_icons(directory: Path | None = None) -> Row:
    from .vision import CHAMPION_KIND, HUD_ICONS, HUD_KIND, HUD_NEEDED_FOR, ICON_DIR, ICON_KINDS, lacking_text

    folder = Path(directory) if directory is not None else ICON_DIR
    counts = {kind: len(list((folder / kind).glob("*.png"))) for kind in ICON_KINDS + (CHAMPION_KIND,)}
    text = f"装备 {counts['items']}，海克斯 {counts['augments']}，军械库 {counts['armory_items']}，英雄头像 {counts[CHAMPION_KIND]}"
    text += f"，界面图标 {sum(1 for key in HUD_ICONS if (folder / HUD_KIND / f'{key}.png').exists())}"
    if not (folder / "index.json").exists() or not counts["items"] or not counts["augments"]:
        return Row("图标", BAD, f"{text}：装备栏和已选海克斯认不出。{SETUP_HINT}")
    if not counts[CHAMPION_KIND]:
        return Row("图标", BAD, f"{text}：面板上的英雄只显示名字。{SETUP_HINT}")
    hud = [key for key in HUD_ICONS if not (folder / HUD_KIND / f"{key}.png").exists()]
    if hud:  # an install from before these were fetched has every other icon and no HUD folder
        what = "、".join(HUD_NEEDED_FOR.get(key, key) for key in hud)
        files = "、".join(f"{HUD_KIND}/{key}.png" for key in hud)
        return Row("图标", BAD, f"{text}；界面图标缺 {len(hud)} 个（{files}）：读不到{what}。"
                                f"运行 .venv\\Scripts\\python.exe -m cloudpeak icons sync（只补缺的）")
    gone = icons_not_on_disk(folder)
    if gone:  # a sync that got only a part, or files removed since: having some of each kind is not having them all
        return Row("图标", BAD, f"{text}；上次同步的清单里还有 {sum(gone.values())} 个不在（{lacking_text(gone)}）：这些认不出、不显示。"
                                f"运行 .venv\\Scripts\\python.exe -m cloudpeak icons sync（只补缺的）")
    return Row("图标", OK, text)


def check_edge(cfg: dict[str, Any], find_edge: Callable[[], str | None] | None = None) -> Row:
    from .stripwin import find_edge as real_find, strip_settings

    wanted = strip_settings(cfg)["enabled"] and (cfg.get("advisor") or {}).get("show_live", True)
    path = (find_edge or real_find)() if sys.platform == "win32" else None
    if path:
        return Row("Edge", OK, f"{path}（游戏条用它开窗口）")
    if sys.platform != "win32":
        return Row("Edge", INFO, "游戏条只在 Windows 上有")
    if not wanted:
        return Row("Edge", INFO, "没找到 msedge.exe；config.yaml 里游戏条是关着的，不影响")
    return Row("Edge", BAD, "没找到 msedge.exe：游戏条开不了，只有浏览器里的全屏版。装上 Microsoft Edge，或在 config.yaml 写 strip: {enabled: false}")


SELFCHECK = "python -m cloudpeak selfcheck"  # the item-by-item check of every screen reading (cloudpeak.selfcheck)


def check_ocr(cfg: dict[str, Any]) -> Row:
    """The OCR engine on a card drawn here ("LEVEL 7  50 GOLD  4-2"): the models load and read."""
    try:
        import cv2
        import numpy as np

        from .ocr import OcrEngine

        card = np.full((270, 960, 3), 28, np.uint8)
        cv2.putText(card, "LEVEL 7  50 GOLD  4-2", (40, 160), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (235, 235, 235), 4, cv2.LINE_AA)
        ocr = OcrEngine(int(cfg["ocr"]["threads"]), int(cfg["ocr"]["det_limit"]), float(cfg["ocr"]["min_conf"]))
        ocr.read(card, (0.0, 0.0, 1.0, 1.0), 270)  # loads the models
        t0 = time.perf_counter()
        text = " ".join(line.text for line in ocr.read(card, (0.0, 0.0, 1.0, 1.0), 270))
        ms = (time.perf_counter() - t0) * 1000
    except Exception as exc:
        return Row("OCR 引擎", BAD, f"起不来：{exc!r}")
    if "4-2" in text and "50" in text:
        return Row("OCR 引擎", OK, f"读出了测试图（{ms:.0f} ms）")
    return Row("OCR 引擎", BAD, f"测试图读成了 {text!r}（应有 50 和 4-2）")


def check_capture(cfg: dict[str, Any], probe: Callable[[], tuple[bool, str]] | None = None, verdict: Any = ...,
                  build: int | None = ..., machine: Any = ..., find_window: Callable[[], Any] | None = None,  # type: ignore[assignment]
                  describe: Callable[[Any], dict[str, Any]] | None = None) -> list[Row]:
    """How the game is captured (cloudpeak.capture): the method asked for and the one the live loop will use (for the
    open game window, when there is one: a verdict holds for a window like the one checked), and whether this
    machine can capture a window at all plus what the in-game check found on its game, and who made that verdict
    when: the live loop by itself during a game (capture.method auto, cloudpeak.autocap) or ``selfcheck --capture``."""
    from .capture import METHODS, NOT_AUTO, Capture, load_verdict, machine_id, made_text, self_check_off, verdict_allows, windows_build
    from .autocap import strip_off
    from .wgc import probe as wgc_probe
    from .winutil import find_game_window

    cap_cfg = cfg.get("capture") or {}
    method = str(cap_cfg.get("method") or "auto")
    verdict = load_verdict() if verdict is ... else verdict
    build = windows_build() if build is ... else build
    machine = machine_id() if machine is ... else machine
    win = (find_window or (lambda: find_game_window(tuple(cap_cfg.get("window_titles") or ()), tuple(cap_cfg.get("window_classes") or ()))))()
    win = None if win is None or win.minimized else win
    ok, why = (probe or wgc_probe)()
    desc = None
    if method not in METHODS:
        rows = [Row("截屏方式", BAD, f"capture.method 是 {method!r}：只能是 auto / window / screen（现在按 auto 处理）")]
    else:
        cap = Capture(method, verdict=verdict, build=build, machine=machine, describe=describe, available=lambda: (ok, why),
                      screen=lambda: None, window=lambda: None, strip_off=strip_off(cfg))
        if win is not None:
            cap.follow(win)  # as the live loop decides for this game window
            desc = cap.window_desc
        used = {"window": "按窗口截", "screen": "屏幕截图"}[cap.in_use]
        rows = [Row("截屏方式", OK, f"capture.method = {method}：用{used}（{cap.reason}）" + ("；游戏被挡住时也读" if cap.reads_covered else ""))]
    if not ok:
        rows.append(Row("按窗口截", INFO, f"这台机器不能按窗口截：{why}；用屏幕截图"))
        return rows
    off = self_check_off(method if method in METHODS else "auto", build, verdict, machine, strip_off(cfg))
    allowed, _background, said = verdict_allows(verdict, build, machine=machine, window=desc, off=off)
    if verdict is None:
        auto = ("" if off == NOT_AUTO else
                f"：{off}，对局中不自己查（可以开着对局运行 python -m cloudpeak selfcheck --capture 手动查）" if off else
                "：capture.method 为 auto 时对局中会自己查")
        rows.append(Row("按窗口截", INFO, f"这台机器能按窗口截（{why}）；在游戏上成不成立还没查过{auto}"))
    else:
        rows.append(Row("按窗口截", OK if allowed else INFO, f"这台机器能按窗口截（{why}）；{said}；这个结论是{made_text(verdict)}"))
    return rows


def check_game(cfg: dict[str, Any], find_window: Callable[..., Any] | None = None) -> list[Row]:
    """The game window, a capture and an OCR pass over it; without a game one row that is not a fault."""
    from .winutil import find_game_window, visible_fraction

    cap = cfg["capture"]
    try:
        win = (find_window or find_game_window)(tuple(cap["window_titles"]), tuple(cap["window_classes"]))
    except Exception as exc:
        return [Row("游戏窗口", INFO, f"查不了（{exc!r}）")]
    if win is None:
        return [Row("游戏窗口", INFO, f"没开游戏（正常）。进了对局再运行一次 doctor，会检查截屏和读屏；每个读数读没读到，用 {SELFCHECK} 逐项看")]
    rows = [Row("游戏窗口", BAD if win.minimized else OK,
                f"{win.width}x{win.height} @ ({win.left},{win.top})，可见比例 {visible_fraction(win):.0%}" + ("，已最小化" if win.minimized else ""))]
    try:
        from .capture import open_capture
        from .ocr import OcrEngine

        with open_capture(cfg) as grabber:  # as the live loop captures it
            frame = grabber.grab(win)
        how = "按窗口截" if frame.method == "window" else "屏幕截图"
        rows.append(Row("截屏", BAD if frame.is_black else OK,
                        "黑屏：请把游戏改成无边框窗口" if frame.is_black else f"{frame.image.shape[1]}x{frame.image.shape[0]}，平均亮度 {frame.image.mean():.0f}（{how}）"))
        ocr = OcrEngine(int(cfg["ocr"]["threads"]), int(cfg["ocr"]["det_limit"]), float(cfg["ocr"]["min_conf"]))
        ocr.read(frame.image, cfg["ocr"]["roi"], int(cfg["ocr"]["target_height"]))  # warm-up
        t0 = time.perf_counter()
        lines = ocr.read(frame.image, cfg["ocr"]["roi"], int(cfg["ocr"]["target_height"]))
        ms = (time.perf_counter() - t0) * 1000
        # this row is the OCR engine on the offer's region; which of the readings came out is selfcheck's to say
        rows.append(Row("读屏", OK if ms < 1500 else BAD,
                        f"{len(lines)} 行文字，{ms:.0f} ms / 帧（只看 OCR 起没起来、快不快；阶段、金币、等级、商店这些读数读没读到，用 {SELFCHECK} 逐项看）"))
    except Exception as exc:
        rows.append(Row("截屏 / 读屏", BAD, repr(exc)))
    return rows


def _panel_answers(host: str, port: int) -> bool:
    """Whether the program on the port is this panel (its /api/plan answers with JSON)."""
    import urllib.request

    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    try:
        with urllib.request.urlopen(f"http://{shown}:{port}/api/plan", timeout=2) as resp:
            return isinstance(json.loads(resp.read(65536).decode("utf-8")), (dict, list))
    except Exception:
        return False


def check_port(cfg: dict[str, Any], panel_answers: Callable[[str, int], bool] = _panel_answers) -> Row:
    host, port = cfg["server"]["host"], int(cfg["server"]["port"])
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return Row("面板端口", OK, f"{host}:{port} 空着")
        except OSError:
            pass
    if panel_answers(host, port):
        return Row("面板端口", OK, f"{host}:{port} 上面板已经在运行")
    return Row("面板端口", BAD, f"{host}:{port} 被别的程序占着：关掉它，或在 config.yaml 写 server: {{port: 另一个端口}}")


def run(cfg: dict[str, Any], set_key: str, *, data_only: bool = False) -> list[Row]:
    rows = [check_python(), *check_packages()]
    setdata_row, setdata = check_setdata(set_key)
    rows += [setdata_row, check_sheets(set_key, setdata), check_metatft(set_key), check_blitz(set_key), check_icons(), check_edge(cfg)]
    if data_only:
        rows.append(Row("实时辅助", INFO, "本次只检查数据与环境，未探测游戏窗口、截图或运行识别"))
    elif not any(r.label == "依赖" and r.state == BAD for r in rows):  # the OCR engine needs the packages
        rows += [check_ocr(cfg), *check_capture(cfg), *check_game(cfg)]
    rows.append(check_port(cfg))
    return rows


def report(rows: list[Row]) -> tuple[list[str], int]:
    """The lines to print and the exit status: 1 when a row is a fault."""
    bad = sum(1 for r in rows if r.state == BAD)
    lines = [r.line() for r in rows]
    lines.append(f"有 {bad} 项要处理（上面标 !! 的）" if bad else "都正常" + ("（标 -- 的只是说明，不用处理）" if any(r.state == INFO for r in rows) else ""))
    return lines, 1 if bad else 0

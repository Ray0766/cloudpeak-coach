"""Build the desktop app and its installer, CloudpeakCoach-Setup.exe: one command, from a checkout.

    python tools\\build_app.py              (CPython 3.11, 64-bit, on Windows: the Python requirements.txt is locked on)

    --work DIR        the build's own environment, downloads and intermediate files (default: build\\app, ignored by git)
    --out DIR         the results (default: dist, ignored by git): CloudpeakCoach-Setup.exe, the app folder
                      CloudpeakCoach\\ (what the installer installs; runs where it is), SHA256SUMS.txt
    --no-installer    the app folder only

Steps (each says what it does and how long it took):

  1. a virtual environment in <work>\\venv with requirements.txt and tools\\build-requirements.txt (PyInstaller),
     both pinned; nothing is installed anywhere else
  2. the package copied to <work>\\src, with cloudpeak\\_build.py added (APP = True: the app keeps its data in
     %LOCALAPPDATA%\\CloudpeakCoach, config.home_dir; the version and the commit it was built from)
  3. the icon, drawn by cloudpeak.appicon (no image file in the repository)
  4. PyInstaller: one folder, no console window: CloudpeakCoach.exe and _internal\\ (Python, the packages, the OCR
     models of rapidocr, the panel's web files). No data of any source and no icon of Riot's is in it: the app
     fetches them on its first run, as setup does. What it collects that the app never loads is removed then
     (LEFT_OUT: OpenCV's FFmpeg)
  5. the licences in the app folder: LICENSE.txt (GPL-3.0, this program), NOTICE.txt (what is bundled under which
     licence, where this version's source is, and where the source of the MPL-2.0 packages and of the LGPL-2.1
     GEOS that shapely bundles is), licenses\\<name>\\ (each bundled package's own licence files as it ships them;
     MPL-2.0 files stay under MPL-2.0)
  6. code signing - OPTIONAL, skipped unless a certificate is configured (it costs money; the owner decides):
       CLOUDPEAK_SIGN_PFX=<file.pfx> [CLOUDPEAK_SIGN_PASSWORD=...]   or   CLOUDPEAK_SIGN_THUMBPRINT=<certificate in the store>
       [CLOUDPEAK_SIGNTOOL=<signtool.exe>, default: the newest in the Windows 10/11 SDK]
       [CLOUDPEAK_SIGN_TIMESTAMP=<RFC 3161 server>, default http://timestamp.digicert.com]
     signs CloudpeakCoach.exe, then the installer and its uninstaller. Unsigned, Windows SmartScreen shows
     「Windows 已保护你的电脑」 on the first start of the downloaded installer (更多信息 -> 仍要运行)
  7. NSIS 3.11 (downloaded once into <work>\\tools from SourceForge and checked against NSIS_SHA256; zlib/libpng
     licence) compiles tools\\installer.nsi into CloudpeakCoach-Setup.exe

The installer's name is the same in every version (cloudpeak.update.INSTALLER): the address
https://github.com/Ray0766/cloudpeak-coach/releases/latest/download/CloudpeakCoach-Setup.exe is always the newest.
Standard library only (this runs before the build environment exists); the steps that need the packages run in
the build environment (``_inside``). Measured 2026-11-28 on the owner's machine: see docs/app.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "CloudpeakCoach"
INSTALLER = f"{NAME}-Setup.exe"
SOURCE_URL = "https://github.com/Ray0766/cloudpeak-coach"
NSIS_VERSION = "3.11"
NSIS_URL = f"https://sourceforge.net/projects/nsis/files/NSIS%203/{NSIS_VERSION}/nsis-{NSIS_VERSION}.zip/download"
NSIS_SHA256 = "c7d27f780ddb6cffb4730138cd1591e841f4b7edb155856901cdf5f214394fa1"  # the zip as downloaded 2026-11-28
TIMESTAMP_URL = "http://timestamp.digicert.com"
ENTRY = "import sys\nfrom cloudpeak.desktop import main\n\nsys.exit(main())\n"
# Files of a package's own that carry its licence, besides the dist-info's
LICENCE_NAME = re.compile(r"(LICEN[CS]E|COPYING|NOTICE|AUTHORS|ThirdPartyNotices)[^/\\]*$", re.IGNORECASE)
EXTRA_LICENCE_FILES = {  # bundled third-party code whose notices are kept in the package folder, not in its dist-info
    "opencv-python-headless": ["cv2/LICENSE.txt", "cv2/LICENSE-3RD-PARTY.txt"],
    "onnxruntime": ["onnxruntime/LICENSE", "onnxruntime/ThirdPartyNotices.txt", "onnxruntime/Privacy.md"],
}
# What PyInstaller collects that the app never loads, removed from the app folder (step_trim): OpenCV's build of
# FFmpeg (LGPL, 41 MB) is loaded only to read or write video files and streams, and the app opens none (no
# VideoCapture / VideoWriter; checked 2026-11-28: cv2, OCR and template matching work without it)
LEFT_OUT = ("_internal/cv2/opencv_videoio_ffmpeg*.dll",)
GEOS_SOURCE = "https://download.osgeo.org/geos/geos-{v}.tar.bz2"  # GEOS's own release archives (LGPL-2.1)
GEOS_TAG = "https://github.com/libgeos/geos/releases/tag/{v}"
SDIST = "https://pypi.org/project/{name}/{version}/#files"  # a package's source distribution of that version


def say(text: str) -> None:
    print(text, flush=True)


def run(cmd: list[str], **kw) -> None:
    say("    > " + " ".join(str(c) for c in cmd[:6]) + (" ..." if len(cmd) > 6 else ""))
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def version() -> str:
    text = (ROOT / "cloudpeak" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__ = "([^"]+)"', text).group(1)  # type: ignore[union-attr]


def commit() -> str:
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "cloudpeak"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        return head + ("+changes" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def venv_python(work: Path) -> Path:
    return work / "venv" / "Scripts" / "python.exe"


# ------------------------------------------------------------------ steps (outside the build environment)


def step_env(work: Path) -> Path:
    py = venv_python(work)
    if not py.exists():
        run([sys.executable, "-m", "venv", work / "venv"])
    run([py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", ROOT / "requirements.txt",
         "-r", ROOT / "tools" / "build-requirements.txt"])
    return py


TEXT_SUFFIXES = (".py", ".pyi", ".html", ".js", ".css", ".json", ".txt", ".md", ".svg", ".yaml", ".yml")


def lf_endings(folder: Path) -> int:
    """The text files under ``folder`` (TEXT_SUFFIXES) with LF line endings, as git keeps them: a checkout made with
    core.autocrlf has CRLF in them, and the app would carry other bytes from the same commit. How many changed."""
    changed = 0
    for path in sorted(folder.rglob("*")):
        if path.suffix.lower() in TEXT_SUFFIXES and path.is_file():
            data = path.read_bytes()
            if b"\r\n" in data:
                path.write_bytes(data.replace(b"\r\n", b"\n"))
                changed += 1
    return changed


def step_stage(work: Path, ver: str) -> Path:
    src = work / "src"
    shutil.rmtree(src, ignore_errors=True)
    shutil.copytree(ROOT / "cloudpeak", src / "cloudpeak", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_build.py"))
    lf_endings(src / "cloudpeak")
    built = time.strftime("%Y-%m-%d")
    (src / "cloudpeak" / "_build.py").write_text(
        '"""Written by tools/build_app.py: this package is the packaged app (config.is_app)."""\n\n'
        f"APP = True\nVERSION = {ver!r}\nCOMMIT = {commit()!r}\nBUILT = {built!r}\nSOURCE = {SOURCE_URL!r}\n", encoding="utf-8")
    (work / "entry").mkdir(parents=True, exist_ok=True)
    (work / "entry" / f"{NAME}.py").write_text(ENTRY, encoding="utf-8")
    return src


def version_file(work: Path, ver: str) -> Path:
    nums = tuple(int(p) for p in (ver.split(".") + ["0", "0", "0"])[:4])
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('080404b0', [
      StringStruct('ProductName', '云巅教练'),
      StringStruct('FileDescription', '云巅教练'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('ProductVersion', '{ver}'),
      StringStruct('OriginalFilename', '{NAME}.exe'),
      StringStruct('InternalName', '{NAME}'),
      StringStruct('LegalCopyright', 'GPL-3.0-or-later; {SOURCE_URL}')])]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""
    path = work / "version.txt"
    path.write_text(text, encoding="utf-8")
    return path


def step_pyinstaller(py: Path, work: Path, src: Path, ico: Path, ver: str) -> Path:
    dist = work / "pyi-dist"
    shutil.rmtree(dist / NAME, ignore_errors=True)
    run([py, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--name", NAME,
         "--icon", ico, "--version-file", version_file(work, ver), "--paths", src,
         "--add-data", f"{src / 'cloudpeak' / 'web'};cloudpeak/web",
         "--add-data", f"{src / 'cloudpeak' / 'data'};cloudpeak/data",  # the augment playbook (augplay.load_plays)
         "--collect-data", "rapidocr",  # the OCR models and the library's own config files
         "--collect-submodules", "uvicorn",  # its protocols and loops are imported by name
         "--collect-submodules", "cloudpeak",  # the commands import their modules inside functions
         "--exclude-module", "tkinter", "--exclude-module", "anthropic", "--exclude-module", "pytest",
         "--noupx", "--distpath", dist, "--workpath", work / "pyi-build", "--specpath", work,
         work / "entry" / f"{NAME}.py"], cwd=work)
    return dist / NAME


def step_trim(app: Path) -> list[str]:
    """Remove what LEFT_OUT names from the app folder: [the paths removed, relative to it]."""
    gone = []
    for pattern in LEFT_OUT:
        for path in sorted(app.glob(pattern)):
            path.unlink()
            gone.append(path.relative_to(app).as_posix())
    return gone


def step_licences(py: Path, app: Path, ver: str, work: Path) -> None:
    shutil.copyfile(ROOT / "LICENSE", app / "LICENSE.txt")
    run([py, Path(__file__).resolve(), "_licences", str(app), ver, str(work / "pyi-build" / NAME / "PYZ-00.toc")])


def canon(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def top_names(app: Path, pyz_toc: Path) -> set[str]:
    """The top-level import names in the app folder: the modules PyInstaller put into its archive (PYZ-00.toc: the
    archive's path and [(module, source, kind)]) and the folders and files of _internal (the packages that carry
    binaries or data)."""
    import ast

    names: set[str] = set()
    try:
        names |= {str(entry[0]).split(".")[0] for entry in ast.literal_eval(pyz_toc.read_text(encoding="utf-8"))[1]}
    except (OSError, ValueError, SyntaxError, IndexError, TypeError):
        pass
    internal = app / "_internal"
    if internal.is_dir():
        names |= {path.name.split(".")[0] for path in internal.iterdir()}
    return names


def bundled_pins(pins: list[str], tops: set[str], dists_of: dict[str, list[str]]) -> list[str]:
    """The packages of requirements.txt (``pins``) that are in the app: one of their top-level import names is
    (``dists_of``: importlib.metadata.packages_distributions(), import name -> distributions)."""
    there = {canon(d) for top in tops for d in dists_of.get(top, [])}
    return [name for name in pins if canon(name) in there]


def signing() -> list[str] | None:
    """The signtool command without the file, or None when no certificate is configured (then nothing is signed)."""
    pfx, thumb = os.environ.get("CLOUDPEAK_SIGN_PFX"), os.environ.get("CLOUDPEAK_SIGN_THUMBPRINT")
    if not pfx and not thumb:
        return None
    tool = os.environ.get("CLOUDPEAK_SIGNTOOL") or find_signtool()
    if not tool:
        raise SystemExit("签名：配置了证书，但没找到 signtool.exe（装 Windows SDK，或用 CLOUDPEAK_SIGNTOOL 指定）")
    cmd = [tool, "sign", "/fd", "sha256", "/td", "sha256", "/tr", os.environ.get("CLOUDPEAK_SIGN_TIMESTAMP") or TIMESTAMP_URL,
           "/d", "云巅教练", "/du", SOURCE_URL]
    if pfx:
        cmd += ["/f", pfx] + (["/p", os.environ["CLOUDPEAK_SIGN_PASSWORD"]] if os.environ.get("CLOUDPEAK_SIGN_PASSWORD") else [])
    else:
        cmd += ["/sha1", str(thumb)]
    return cmd


def find_signtool() -> str | None:
    kits = Path(os.environ.get("ProgramFiles(x86)") or "C:/Program Files (x86)") / "Windows Kits" / "10" / "bin"
    found = sorted(kits.glob("10.*/x64/signtool.exe"), key=lambda p: [int(n) for n in p.parent.parent.name.split(".")])
    return str(found[-1]) if found else None


def step_nsis(work: Path) -> Path:
    tools = work / "tools"
    exe = tools / f"nsis-{NSIS_VERSION}" / "makensis.exe"
    if exe.exists():
        return exe
    tools.mkdir(parents=True, exist_ok=True)
    zpath = tools / f"nsis-{NSIS_VERSION}.zip"
    if not zpath.exists():
        say(f"    下载 NSIS {NSIS_VERSION}：{NSIS_URL}")
        req = urllib.request.Request(NSIS_URL, headers={"User-Agent": "cloudpeak-coach-build"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            zpath.write_bytes(resp.read())
    digest = hashlib.sha256(zpath.read_bytes()).hexdigest()
    if digest != NSIS_SHA256:
        zpath.unlink()
        raise SystemExit(f"NSIS 的压缩包和记下的 SHA-256 对不上（{digest}），删掉了；再运行一次会重新下载")
    with zipfile.ZipFile(zpath) as z:
        z.extractall(tools)
    return exe


def step_installer(makensis: Path, work: Path, app: Path, ico: Path, out: Path, ver: str, sign: list[str] | None) -> Path:
    files = work / "files.nsh"
    lines = [f'RMDir /r "$INSTDIR\\{p.name}"' if p.is_dir() else f'Delete "$INSTDIR\\{p.name}"' for p in sorted(app.iterdir())]
    files.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    size_kb = sum(p.stat().st_size for p in app.rglob("*") if p.is_file()) // 1024
    target = out / INSTALLER
    v4 = ".".join((ver.split(".") + ["0", "0", "0"])[:4])
    cmd = [makensis, "/V2", "/INPUTCHARSET", "UTF8", f"/DVERSION={ver}", f"/DVERSION4={v4}", f"/DSRCDIR={app}",
           f"/DOUTFILE={target}", f"/DICON={ico}", f"/DLICENSE={ROOT / 'LICENSE'}", f"/DFILES={files}", f"/DSIZE_KB={size_kb}"]
    if sign:
        cmd.append("/DSIGN=" + subprocess.list2cmdline(sign + ["%1"]))
    run(cmd + [ROOT / "tools" / "installer.nsi"])
    return target


def write_checksums(paths: list[Path], out: Path) -> list[str]:
    """``out``\\SHA256SUMS.txt as ``sha256sum -c`` reads it in ``out``: a line a file, its hash, " *" (binary) and its
    path from ``out`` with forward slashes (the program is in its folder: CloudpeakCoach/CloudpeakCoach.exe), LF line
    ends (it named CloudpeakCoach.exe alone, with CRLF: sha256sum -c read neither). Its lines."""
    sums = [f"{sha256(p)} *{p.resolve().relative_to(out.resolve()).as_posix()}" for p in paths]
    (out / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")
    return sums


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="打包桌面应用和安装包 CloudpeakCoach-Setup.exe")
    p.add_argument("--work", default=str(ROOT / "build" / "app"),
                   help="工作目录：构建用的虚拟环境、PyInstaller 的中间文件、下载的 NSIS（默认 build\\app，约 670 MB，打完可以删）")
    p.add_argument("--out", default=str(ROOT / "dist"), help="结果放哪（默认 dist）：安装包、程序文件夹、SHA256SUMS.txt")
    p.add_argument("--no-installer", action="store_true", help="只打程序文件夹，不下载 NSIS、不打安装包")
    args = p.parse_args(argv)
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64") or sys.version_info[:2] != (3, 11):
        say(f"要在 Windows 64 位上用 CPython 3.11 运行（requirements.txt 是在它上面锁定的）；现在是 {platform.python_version()} {platform.machine()}")
        return 2
    work, out = Path(args.work).resolve(), Path(args.out).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    # the tools' caches in the work folder, not in the user's %LOCALAPPDATA% (pip's, PyInstaller's), unless set
    os.environ.setdefault("PIP_CACHE_DIR", str(work / "cache" / "pip"))
    os.environ.setdefault("PYINSTALLER_CONFIG_DIR", str(work / "cache" / "pyinstaller"))
    ver = version()
    times: dict[str, float] = {}

    def timed(label: str, fn, *a):
        say(f"[{len(times) + 1}] {label} …")
        t0 = time.monotonic()
        result = fn(*a)
        times[label] = time.monotonic() - t0
        say(f"    {times[label]:.0f} 秒")
        return result

    py = timed("构建环境（requirements.txt + PyInstaller）", step_env, work)
    src = timed("复制源代码，写 _build.py", step_stage, work, ver)
    ico = work / f"{NAME}.ico"
    timed("画图标", lambda: subprocess.run([str(py), str(Path(__file__).resolve()), "_icon", str(ico), str(src)], check=True))
    built = timed("PyInstaller", step_pyinstaller, py, work, src, ico, ver)
    gone = timed("去掉用不到的文件", step_trim, built)
    say("    " + ("、".join(gone) if gone else "没有要去掉的"))
    timed("许可证文件", step_licences, py, built, ver, work)
    sign = signing()
    if sign is None:
        say("[签名] 跳过：没有配置证书（CLOUDPEAK_SIGN_PFX 或 CLOUDPEAK_SIGN_THUMBPRINT）。没签名的安装包第一次打开时，"
            "SmartScreen 会显示「Windows 已保护你的电脑」：点「更多信息」→「仍要运行」")
    else:
        timed("签名 CloudpeakCoach.exe", run, sign + [str(built / f"{NAME}.exe")])
    app = out / NAME
    shutil.rmtree(app, ignore_errors=True)
    shutil.copytree(built, app)
    results = [app / f"{NAME}.exe"]
    if not args.no_installer:
        makensis = timed(f"NSIS {NSIS_VERSION}", step_nsis, work)
        results.append(timed("安装包", step_installer, makensis, work, app, ico, out, ver, sign))
    sums = write_checksums(results, out)
    folder = sum(p.stat().st_size for p in app.rglob("*") if p.is_file())
    say("")
    say(f"版本 {ver}：应用文件夹 {app}（{folder / 1e6:.0f} MB）")
    for path, line in zip(results, sums):
        say(f"  {path}  {path.stat().st_size / 1e6:.1f} MB  sha256 {line.split()[0]}")
    say("用时：" + "，".join(f"{k} {v:.0f} 秒" for k, v in times.items()))
    return 0


# ------------------------------------------------------------------ in the build environment (``_inside``)


def _icon(target: str, src: str) -> None:
    sys.path.insert(0, src)
    from cloudpeak.appicon import ico_bytes

    Path(target).write_bytes(ico_bytes())


def _licence_of(dist) -> str:
    meta = dist.metadata
    expr = meta.get("License-Expression")
    if expr:
        return expr
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    text = (meta.get("License") or "").strip().splitlines()
    return "; ".join(classifiers) or (text[0][:80] if text else "见许可证文件")


def mpl_text(bundled: list[tuple[str, str, str]]) -> str:
    """The MPL-2.0 packages of ``bundled`` [(name, version, licence)]: their files stay under MPL-2.0, and where each
    one's source code form is (its source distribution of that version)."""
    mpl = [(n, v) for n, v, what in bundled if "MPL" in what or "Mozilla" in what]
    if not mpl:
        return ""
    return ("其中 MPL-2.0 的文件仍按 MPL-2.0 授权（" + "、".join(f"{n} {v}" for n, v in mpl) + "），它们的源代码："
            + "；".join(SDIST.format(name=n, version=v) for n, v in mpl) + "。")


def lgpl_text(geos: str | None, shapely: str | None, ffmpeg_left_out: bool) -> str:
    """What of LGPL is in the app and where its source is: GEOS, which the shapely wheel bundles (a DLL the program
    links at run time, which the user may replace with an interface-compatible build); OpenCV's FFmpeg, left out."""
    out = []
    if geos:
        out.append(f"LGPL-2.1：shapely {shapely} 带的 GEOS {geos}（_internal\\Shapely.libs\\ 下的 geos-*.dll 和 geos_c-*.dll，"
                   f"许可证全文在 licenses\\shapely\\licenses_LICENSE_GEOS）。本程序在运行时动态链接它，你可以换上自己编译的、"
                   f"接口兼容的版本。GEOS {geos} 的源代码：{GEOS_SOURCE.format(v=geos)}（也在 {GEOS_TAG.format(v=geos)}）。")
    if ffmpeg_left_out:
        out.append("OpenCV 的 FFmpeg（opencv_videoio_ffmpeg*.dll，LGPL）没有打包进来：本程序不读也不写视频。"
                   "licenses\\opencv-python-headless 里 OpenCV 自己的说明照原样保留，其中提到的 FFmpeg 不在本安装包里。")
    return "\n".join(out)


def _licences(app: str, ver: str, pyz_toc: str) -> None:
    """licenses\\<name>\\ for Python, PyInstaller's bootloader and every package of requirements.txt that is in the
    app (bundled_pins), and NOTICE.txt."""
    from importlib import metadata

    app_dir = Path(app)
    lic = app_dir / "licenses"
    shutil.rmtree(lic, ignore_errors=True)
    lic.mkdir()
    pins = [line.split("==")[0] for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")]
    kept = bundled_pins(pins, top_names(app_dir, Path(pyz_toc)), metadata.packages_distributions())
    left = [name for name in pins if name not in kept]
    rows = []
    bundled: list[tuple[str, str, str]] = []
    py_lic = Path(sys.base_prefix) / "LICENSE.txt"
    (lic / "python").mkdir()
    if py_lic.exists():
        shutil.copyfile(py_lic, lic / "python" / "LICENSE.txt")
    rows.append((f"Python {platform.python_version()}", "PSF-2.0", "licenses\\python"))
    for name in kept + ["pyinstaller"]:
        dist = metadata.distribution(name)
        key = canon(dist.metadata["Name"])
        dest = lic / key
        dest.mkdir()
        files = [f for f in dist.files or [] if (".dist-info/" in str(f).replace("\\", "/") and LICENCE_NAME.search(str(f)))]
        files += [f for f in dist.files or [] if str(f).replace("\\", "/") in EXTRA_LICENCE_FILES.get(key, [])]
        for f in files:
            path = Path(dist.locate_file(f))
            if path.is_file():
                rel = str(f).replace("\\", "/").split(".dist-info/", 1)[-1]
                target = dest / rel.replace("/", "_")
                shutil.copyfile(path, target)
        what = _licence_of(dist)
        if not any(dest.iterdir()):  # a package that ships no licence file: what its metadata says
            (dest / "METADATA-licence.txt").write_text(f"{dist.metadata['Name']} {dist.version}: {what}\n"
                                                       + (dist.metadata.get("License") or ""), encoding="utf-8")
        label = f"{dist.metadata['Name']} {dist.version}"
        if key == "pyinstaller":
            label, what = f"PyInstaller {dist.version} 的启动程序（CloudpeakCoach.exe 本身）", "GPL-2.0-or-later WITH PyInstaller Bootloader exception"
        else:
            bundled.append((dist.metadata["Name"], dist.version, what))
        rows.append((label, what, f"licenses\\{key}"))
    width = max(len(r[0]) for r in rows)
    table = "\n".join(f"  {a.ljust(width)}  {b}  ({c})" for a, b, c in rows)
    geos = shapely_version = None
    if list((app_dir / "_internal" / "Shapely.libs").glob("geos*.dll")):
        import shapely

        geos, shapely_version = shapely.geos_version_string, shapely.__version__
    ffmpeg_out = (app_dir / "_internal" / "cv2").is_dir() and not list((app_dir / "_internal" / "cv2").glob("opencv_videoio_ffmpeg*.dll"))
    sources = "\n".join(t for t in (mpl_text(bundled), lgpl_text(geos, shapely_version, ffmpeg_out)) if t)
    unused = f"\nrequirements.txt 里另有这些包，程序用不到，没有打包进来：{'、'.join(left)}\n" if left else ""
    notice = f"""云巅教练（cloudpeak-coach）{ver}，Windows 桌面版

本程序是自由软件：你可以按自由软件基金会发布的 GNU 通用公共许可证第 3 版，或（由你选择）任何更新的版本
（GPL-3.0-or-later）使用、修改和再分发它。全文见 LICENSE.txt。本程序不提供任何担保。

源代码：本版本的完整源代码在 {SOURCE_URL}
（以版本标签 v{ver} 为准）。打包方法见仓库里的 tools/build_app.py 和 docs/app.md。

打包在里面的第三方软件，各自的许可证文件按原样放在 licenses\\ 下。
{sources}
OCR 模型（rapidocr 带的 PP-OCR 检测、识别、方向分类模型）来自 PaddleOCR，Apache-2.0。

{table}
{unused}
安装程序 CloudpeakCoach-Setup.exe 由 NSIS {NSIS_VERSION} 生成（zlib/libpng 许可证；其中 bzip2 模块为 bzip2 许可证，
LZMA 模块为 CPL-1.0 并带 NSIS 的链接例外）。

不在安装包里的：赛季数据、专家榜单、阵容统计和 Riot 的图标。它们在第一次运行时从各自的公开来源下载
（MetaTFT、Blitz、TFT Academy、CommunityDragon、Riot Data Dragon），存在 %LOCALAPPDATA%\\CloudpeakCoach。

云巅教练 (cloudpeak-coach) was created under Riot Games' "Legal Jibber Jabber" policy using assets owned by Riot Games.
Riot Games does not endorse or sponsor this project.
"""
    (app_dir / "NOTICE.txt").write_text(notice, encoding="utf-8-sig")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "_icon":
        _icon(sys.argv[2], sys.argv[3])
    elif len(sys.argv) > 1 and sys.argv[1] == "_licences":
        _licences(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        sys.exit(main())

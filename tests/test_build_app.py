"""tools/build_app.py without building: the installer's name, the optional signing step, what the installer script is
given, the uninstaller's file list, the version resource. Nothing is installed, downloaded or compiled here."""

import importlib.util
import re
from pathlib import Path

import pytest

import cloudpeak.update as update

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("tools_build_app", ROOT / "tools" / "build_app.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
NSI = (ROOT / "tools" / "installer.nsi").read_text(encoding="utf-8")
SIGN_VARS = ("CLOUDPEAK_SIGN_PFX", "CLOUDPEAK_SIGN_PASSWORD", "CLOUDPEAK_SIGN_THUMBPRINT", "CLOUDPEAK_SIGNTOOL", "CLOUDPEAK_SIGN_TIMESTAMP")


def test_the_installer_has_one_name_in_every_version_and_the_update_notice_points_at_it():
    assert build.INSTALLER == update.INSTALLER == "CloudpeakCoach-Setup.exe"
    assert update.DOWNLOAD_URL == f"{build.SOURCE_URL}/releases/latest/download/{build.INSTALLER}"
    assert build.version() == __import__("cloudpeak").__version__
    assert re.fullmatch(r"[0-9a-f]{64}", build.NSIS_SHA256) and build.NSIS_VERSION in build.NSIS_URL


def test_signing_is_skipped_unless_a_certificate_is_configured(monkeypatch):
    for name in SIGN_VARS:
        monkeypatch.delenv(name, raising=False)
    assert build.signing() is None
    monkeypatch.setenv("CLOUDPEAK_SIGNTOOL", "signtool.exe")
    monkeypatch.setenv("CLOUDPEAK_SIGN_PFX", "cert.pfx")
    monkeypatch.setenv("CLOUDPEAK_SIGN_PASSWORD", "pw")
    cmd = build.signing()
    assert cmd[:2] == ["signtool.exe", "sign"] and cmd[cmd.index("/f") + 1] == "cert.pfx" and cmd[cmd.index("/p") + 1] == "pw"
    assert cmd[cmd.index("/fd") + 1] == "sha256" and cmd[cmd.index("/tr") + 1] == build.TIMESTAMP_URL
    monkeypatch.delenv("CLOUDPEAK_SIGN_PFX")
    monkeypatch.setenv("CLOUDPEAK_SIGN_THUMBPRINT", "ab12")
    cmd = build.signing()
    assert cmd[cmd.index("/sha1") + 1] == "ab12" and "/f" not in cmd


def test_the_installer_script_gets_every_define_it_uses_and_removes_exactly_what_it_installed(tmp_path, monkeypatch):
    app = tmp_path / "CloudpeakCoach"
    (app / "_internal" / "x").mkdir(parents=True)
    (app / "CloudpeakCoach.exe").write_bytes(b"MZ")
    (app / "NOTICE.txt").write_text("n", encoding="utf-8")
    ran = []
    monkeypatch.setattr(build, "run", lambda cmd, **kw: ran.append([str(c) for c in cmd]))
    target = build.step_installer(Path("makensis.exe"), tmp_path, app, tmp_path / "a.ico", tmp_path, "0.1.0", None)
    assert target == tmp_path / "CloudpeakCoach-Setup.exe"
    cmd = ran[0]
    given = {arg[2:].split("=", 1)[0] for arg in cmd if arg.startswith("/D")}
    defined_here = set(re.findall(r'^!define (\w+)', NSI, re.M))
    used = set(re.findall(r"\$\{(\w+)\}", NSI)) - defined_here - {"GetParameters", "GetOptions", "un.GetParameters", "un.GetOptions", "SIGN"}
    assert used <= given, used - given
    assert "/DVERSION4=0.1.0.0" in cmd and cmd[-1].endswith("installer.nsi")
    files = (tmp_path / "files.nsh").read_bytes()
    assert files.startswith(b"\xef\xbb\xbf")  # UTF-8 with a BOM: NSIS reads it as UTF-8
    lines = files.decode("utf-8-sig").splitlines()
    assert sorted(lines) == ['Delete "$INSTDIR\\CloudpeakCoach.exe"', 'Delete "$INSTDIR\\NOTICE.txt"', 'RMDir /r "$INSTDIR\\_internal"']
    # signing configured: makensis signs the installer and the uninstaller through the same command
    build.step_installer(Path("makensis.exe"), tmp_path, app, tmp_path / "a.ico", tmp_path, "0.1.0", ["signtool.exe", "sign", "/sha1", "ab"])
    assert any(arg.startswith("/DSIGN=") and arg.endswith("%1") for arg in ran[1])
    assert "!finalize '${SIGN}'" in NSI and "!uninstfinalize '${SIGN}'" in NSI


def test_the_installer_is_per_user_and_its_uninstaller_asks_before_it_removes_the_data():
    assert "RequestExecutionLevel user" in NSI and 'InstallDir "$LOCALAPPDATA\\Programs\\${APP_ID}"' in NSI
    assert 'WriteRegStr HKCU "${UNINST_KEY}"' in NSI and "HKLM" not in NSI
    assert '--quit' in NSI  # a running app ends before its files are replaced or removed
    removal = NSI[NSI.index('Section "Uninstall"'):]
    assert 'MessageBox MB_YESNO' in removal and "/SD IDNO" in removal and 'RMDir /r "$LOCALAPPDATA\\${APP_ID}"' in removal
    assert 'RMDir /r "$INSTDIR"' not in NSI  # only what it installed (files.nsh), then the folder if it is empty
    assert '!insertmacro MUI_LANGUAGE "SimpChinese"' in NSI


def test_opencvs_ffmpeg_is_left_out_of_the_app_and_nothing_else(tmp_path):
    app = tmp_path / "CloudpeakCoach"
    cv2 = app / "_internal" / "cv2"
    cv2.mkdir(parents=True)
    for name in ("cv2.pyd", "opencv_videoio_ffmpeg510_64.dll", "LICENSE.txt"):
        (cv2 / name).write_bytes(b"x")
    assert build.step_trim(app) == ["_internal/cv2/opencv_videoio_ffmpeg510_64.dll"]
    assert sorted(p.name for p in cv2.iterdir()) == ["LICENSE.txt", "cv2.pyd"]
    assert build.step_trim(app) == []


def test_the_notice_says_where_the_source_of_the_mpl_packages_and_of_the_lgpl_geos_is():
    text = build.mpl_text([("certifi", "2026.10.23", "Mozilla Public License 2.0 (MPL 2.0)"), ("tqdm", "4.70.1", "MPL-2.0 AND MIT"),
                           ("numpy", "2.4.6", "BSD-3-Clause")])
    assert "certifi 2026.10.23、tqdm 4.70.1" in text and "numpy" not in text
    assert "https://pypi.org/project/certifi/2026.10.23/#files" in text and "https://pypi.org/project/tqdm/4.70.1/#files" in text
    assert build.mpl_text([("numpy", "2.4.6", "BSD-3-Clause")]) == ""
    lgpl = build.lgpl_text("3.14.1", "2.2.0", True)
    assert "GEOS 3.14.1" in lgpl and "https://download.osgeo.org/geos/geos-3.14.1.tar.bz2" in lgpl and "LGPL-2.1" in lgpl
    assert "https://github.com/libgeos/geos/releases/tag/3.14.1" in lgpl and "FFmpeg" in lgpl and "没有打包进来" in lgpl
    assert build.lgpl_text(None, None, False) == ""


def test_the_licence_list_has_the_packages_pyinstaller_bundled_and_not_the_rest_of_requirements(tmp_path):
    app = tmp_path / "CloudpeakCoach"
    for name in ("cv2", "Shapely.libs", "numpy-2.4.6.dist-info"):
        (app / "_internal" / name).mkdir(parents=True)
    (app / "_internal" / "python311.dll").write_bytes(b"")
    toc = tmp_path / "PYZ-00.toc"
    toc.write_text(repr(("PYZ-00.pyz", [("yaml", "y.py", "PYMODULE"), ("yaml.reader", "r.py", "PYMODULE"),
                                       ("certifi.core", "c.py", "PYMODULE"), ("json", "j.py", "PYMODULE")])), encoding="utf-8")
    tops = build.top_names(app, toc)
    assert {"cv2", "Shapely", "numpy-2", "python311", "yaml", "certifi", "json"} <= tops
    dists_of = {"cv2": ["opencv-python-headless"], "yaml": ["PyYAML"], "_yaml": ["PyYAML"], "certifi": ["certifi"],
                "google": ["protobuf"], "six": ["six"], "shapely": ["shapely"]}
    pins = ["certifi", "opencv-python-headless", "protobuf", "PyYAML", "six"]
    assert build.bundled_pins(pins, tops, dists_of) == ["certifi", "opencv-python-headless", "PyYAML"]
    assert build.top_names(app, tmp_path / "missing.toc") >= {"cv2"}  # no archive list: the folder alone


def test_the_notice_names_the_version_tag_of_the_public_repository_not_a_local_commit():
    import inspect

    src = inspect.getsource(build._licences)
    assert "{SOURCE_URL}" in src and "以版本标签 v{ver} 为准" in src and "提交" not in src and "head" not in src


def test_the_packaged_text_files_have_the_line_endings_git_keeps_whatever_the_checkout_has(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "page.html").write_bytes(b"<p>a</p>\r\n<p>b</p>\r\n")
    (tmp_path / "mod.py").write_bytes(b"x = 1\n")
    (tmp_path / "web" / "model.onnx").write_bytes(b"\x00\r\n\x01")
    (tmp_path / "web" / "summit-dawn.webp").write_bytes(b"RIFF\r\n\x00\x00WEBP")
    assert build.lf_endings(tmp_path) == 1
    assert (tmp_path / "web" / "page.html").read_bytes() == b"<p>a</p>\n<p>b</p>\n"
    assert (tmp_path / "web" / "model.onnx").read_bytes() == b"\x00\r\n\x01"  # not a text file: untouched
    assert (tmp_path / "web" / "summit-dawn.webp").read_bytes() == b"RIFF\r\n\x00\x00WEBP"


def test_the_version_resource_names_the_program(tmp_path):
    text = build.version_file(tmp_path, "0.1.0").read_text(encoding="utf-8")
    assert "filevers=(0, 1, 0, 0)" in text and "StringStruct('ProductName', '云巅教练')" in text and "CloudpeakCoach.exe" in text


@pytest.mark.parametrize("name", ["build_app.py", "build-requirements.txt", "installer.nsi"])
def test_the_build_files_name_no_path_of_this_machine(name):
    text = (ROOT / "tools" / name).read_text(encoding="utf-8")
    assert not re.search(r"\b[A-Za-z]:[\\/](?!Program Files)", text.replace("C:/Program Files (x86)", "")), name


def test_the_checksums_file_is_read_by_sha256sum_c_in_the_output_folder(tmp_path):
    import hashlib

    out = tmp_path / "dist"
    (out / "CloudpeakCoach").mkdir(parents=True)
    exe, setup = out / "CloudpeakCoach" / "CloudpeakCoach.exe", out / "CloudpeakCoach-Setup.exe"
    exe.write_bytes(b"MZ program")
    setup.write_bytes(b"MZ installer")
    lines = build.write_checksums([exe, setup], out)
    data = (out / "SHA256SUMS.txt").read_bytes()
    assert b"\r" not in data and data.decode("utf-8").splitlines() == lines
    for line in lines:  # as sha256sum -c reads a line: "<hash> *<path from the folder it runs in>"
        digest, name = re.fullmatch(r"([0-9a-f]{64}) \*(\S+)", line).groups()
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    assert [line.split("*")[1] for line in lines] == ["CloudpeakCoach/CloudpeakCoach.exe", "CloudpeakCoach-Setup.exe"]

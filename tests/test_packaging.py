"""The dependency manifest (pyproject.toml) and its pinned files (requirements*.txt) against the code: every
third-party import is declared, the optional AI coach's package is an extra, every requirement is pinned."""

import ast
import re
import sys
from pathlib import Path

import pytest

tomllib = pytest.importorskip("tomllib")  # Python 3.11+

ROOT = Path(__file__).resolve().parent.parent
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
# import name -> the distribution that provides it
PROVIDES = {"cv2": "opencv-python-headless", "yaml": "pyyaml", "PIL": "pillow", "numpy": "numpy", "mss": "mss", "rapidocr": "rapidocr",
            "onnxruntime": "onnxruntime", "rapidfuzz": "rapidfuzz", "fastapi": "fastapi", "starlette": "fastapi", "uvicorn": "uvicorn",
            "anthropic": "anthropic", "httpx2": "httpx2", "pytest": "pytest", "packaging": "onnxruntime"}


def canon(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def names(requirements) -> set[str]:
    return {canon(re.split(r"[\[<>=!~; ]", r, maxsplit=1)[0]) for r in requirements}


def third_party_imports(folder: Path) -> dict[str, list[str]]:
    """{top-level module: [files]} of every absolute import under ``folder`` that is neither the standard
    library, nor the package, nor another test module."""
    local = {p.stem for p in folder.rglob("*.py")} | {"cloudpeak"}
    found: dict[str, list[str]] = {}
    for path in sorted(folder.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module else [])
            for mod in mods:
                top = mod.split(".")[0]
                if top not in sys.stdlib_module_names and top not in local:
                    found.setdefault(top, []).append(path.name)
    return found


def pins(filename: str) -> dict[str, str]:
    out = {}
    for line in (ROOT / filename).read_text(encoding="utf-8").splitlines():
        if line and not line.startswith(("#", "-r ")):
            name, _, version = line.partition("==")
            assert version and re.fullmatch(r"[A-Za-z0-9_.\-]+", name), f"{filename}: not an exact pin: {line!r}"
            out[canon(name)] = version
    return out


def test_every_third_party_import_of_the_package_is_a_declared_dependency_and_anthropic_is_only_an_extra():
    base, extras = names(PROJECT["dependencies"]), PROJECT["optional-dependencies"]
    used = third_party_imports(ROOT / "cloudpeak")
    assert not set(used) - set(PROVIDES), f"imports nobody declared: { {m: used[m] for m in set(used) - set(PROVIDES)} }"
    for module, files in used.items():
        dist = PROVIDES[module]
        if module == "anthropic":
            assert set(files) == {"coach.py"} and dist in names(extras["coach"]) and dist not in base  # the optional coach only
        else:
            assert dist in base, f"{module} (imported by {sorted(set(files))}) needs {dist} in pyproject.toml's dependencies"
    assert "opencv-python-headless" in base  # cv2 is imported directly, not only through rapidocr
    for module, files in third_party_imports(ROOT / "tests").items():
        assert PROVIDES.get(module) in base | names(extras["dev"]) | names(extras["coach"]), (module, sorted(set(files)))


def test_doctor_checks_the_packages_the_manifest_declares():
    from cloudpeak.doctor import OPTIONAL, REQUIRED

    assert {canon(dist) for _, dist in REQUIRED} == names(PROJECT["dependencies"])
    assert all(PROVIDES[module] == canon(dist) for module, dist in REQUIRED)
    assert {canon(dist) for _, dist, _ in OPTIONAL} == names(PROJECT["optional-dependencies"]["coach"])


def test_the_requirement_files_pin_every_dependency_and_keep_the_extras_apart():
    base, dev, coach = pins("requirements.txt"), pins("requirements-dev.txt"), pins("requirements-coach.txt")
    assert names(PROJECT["dependencies"]) <= set(base)
    assert names(PROJECT["optional-dependencies"]["dev"]) <= set(base) | set(dev)
    assert "anthropic" in coach and "anthropic" not in base and "anthropic" not in dev
    assert "pytest" in dev and "pytest" not in base
    assert not set(base) & set(dev) and not set(base) & set(coach)  # an extra's file lists only what it adds
    for filename in ("requirements-dev.txt", "requirements-coach.txt"):
        assert "-r requirements.txt" in (ROOT / filename).read_text(encoding="utf-8").splitlines()


def test_the_lock_check_compares_the_pins_and_leaves_out_an_extra_that_is_not_installed(monkeypatch, capsys):
    """In the .venv setup.bat makes (no anthropic, no pytest) the check ended with "anthropic is required but not
    installed" and exit 1: a person who installed as documented could not check the lock at all."""
    import importlib.util

    pytest.importorskip("packaging")
    spec = importlib.util.spec_from_file_location("tools_lock_requirements", ROOT / "tools" / "lock_requirements.py")
    lock = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lock)

    def locked(filename):  # {distribution: its "Name==version" line}
        text = (ROOT / filename).read_text(encoding="utf-8")
        return {canon(line.partition("==")[0]): line for line in text.splitlines() if line and not line.startswith(("#", "-r "))}

    installed = {"base": locked("requirements.txt"), "dev": locked("requirements-dev.txt")}

    def closure(roots):  # an environment that has exactly the locked versions, without the coach extra
        if "anthropic" in names(roots):
            raise lock.NotInstalled("anthropic<3,>=2.11 is required but not installed in X")
        return {**installed["base"], **(installed["dev"] if "pytest" in names(roots) else {})}

    monkeypatch.setattr(lock, "closure", closure)
    monkeypatch.setattr(lock.platform, "python_version", lambda: "3.99.0")  # another Python than the one named in the files
    before = {name: (ROOT / name).read_bytes() for name in lock.FILES.values()}
    assert lock.main(["--check"]) == 0
    out = capsys.readouterr().out
    assert "up to date: requirements.txt, requirements-dev.txt" in out and "not checked: requirements-coach.txt (anthropic" in out
    installed["base"]["numpy"] = "numpy==0.0.1"  # a version that is not the pinned one
    assert lock.main(["--check"]) == 1 and "differ from this environment: requirements.txt" in capsys.readouterr().out
    assert before == {name: (ROOT / name).read_bytes() for name in lock.FILES.values()}  # a check writes nothing
    with pytest.raises(SystemExit):  # writing the files needs every extra installed
        lock.render()


def test_the_licence_declared_is_the_licence_file_and_the_name_is_the_owners():
    """The owner's choices: GPL-3.0-or-later with its full text in LICENSE (declared and shipped together),
    and the public name cloudpeak-coach (云巅教练)."""
    licence = ROOT / "LICENSE"
    assert PROJECT["license"] == "GPL-3.0-or-later" and PROJECT["license-files"] == ["LICENSE"]
    text = licence.read_text(encoding="utf-8")
    assert text.lstrip().startswith("GNU GENERAL PUBLIC LICENSE") and "Version 3, 29 June 2007" in text
    assert "OWNER'S CHOICE" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert PROJECT["name"] == "cloudpeak-coach"


def test_no_source_test_or_doc_file_names_a_real_game_by_its_id():
    """The repository is to be published: a recorded game is named by its date (or as G1-G4), never by its game id
    (the owner's games of 2026-11-21 to 2026-11-26 had ids 45xxxxxxxx; 22 lines of 11 files named them)."""
    game_id = re.compile(r"(?<![\d_])45\d{8}(?![\d_])")
    files = [p for d in ("cloudpeak", "tests", "tools") for p in (ROOT / d).rglob("*") if p.suffix in (".py", ".js", ".css", ".html", ".md", ".bat")]
    files += [*ROOT.glob("*.md"), *ROOT.glob("requirements*.txt"), *ROOT.glob("*.bat"), ROOT / "pyproject.toml"]
    hits = [f"{p.relative_to(ROOT)}:{n}" for p in files for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
            if game_id.search(line)]
    assert hits == []

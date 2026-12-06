"""Write the pinned requirement files from the environment this script runs in:

    .venv\\Scripts\\python.exe tools\\lock_requirements.py            (--check: write nothing, exit 1 when the pins differ)

    requirements.txt        pyproject.toml's dependencies       the panel, the live monitor, the screen readers
    requirements-dev.txt    + its "dev" extra                   the test suite
    requirements-coach.txt  + its "coach" extra                 the optional AI coach

Each file pins (name==version) every installed distribution its requirements pull in here, their
dependencies included, so the files say what the suite last passed with - not what a resolver would pick
today. After changing a dependency: install it into the working .venv, run the suite, run this script, commit
the three files with pyproject.toml. A requirement that is not installed here is an error (install the extra
first: pip install -e .[dev,coach]).

--check compares the pins only (not the comment naming the Python that wrote them) and checks what this
environment can answer for: in the .venv setup.bat makes, which has neither extra, it checks requirements.txt
and says that the other two files were not checked.

Needs Python 3.11+ (tomllib) and the `packaging` distribution (onnxruntime depends on it)."""

from __future__ import annotations

import platform
import sys
import tomllib
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parent.parent
FILES = {"": "requirements.txt", "dev": "requirements-dev.txt", "coach": "requirements-coach.txt"}
WHAT = {"": "the panel, the live monitor and the screen readers", "dev": "the test suite", "coach": "the optional AI coach"}


class NotInstalled(Exception):
    """A requirement of the manifest is not installed in this environment."""


def closure(roots: list[str]) -> dict[str, str]:
    """{canonical name: "Name==version"} of the requirements and everything they depend on in this environment."""
    dists = {canonicalize_name(d.metadata["Name"]): d for d in metadata.distributions()}
    seen: dict[tuple[str, tuple[str, ...]], str] = {}
    todo: list[tuple[Requirement, tuple[str, ...]]] = [(Requirement(r), ("",)) for r in roots]
    while todo:
        req, parent_extras = todo.pop()
        if req.marker is not None and not any(req.marker.evaluate({"extra": extra}) for extra in parent_extras):
            continue  # another platform, another Python, or an extra nobody asked for
        name = canonicalize_name(req.name)
        dist = dists.get(name)
        if dist is None:
            raise NotInstalled(f"{req} is required but not installed in {sys.prefix}")
        extras = tuple(sorted(req.extras)) or ("",)
        if (name, extras) in seen:
            continue
        seen[(name, extras)] = f"{dist.metadata['Name']}=={dist.version}"
        todo += [(Requirement(raw), extras + ("",)) for raw in dist.requires or []]
    return {name: pin for (name, _), pin in seen.items()}


def render(skipped: dict[str, str] | None = None) -> dict[str, str]:
    """{file name: its text} from this environment. A file whose extra is not installed here is an error, or,
    given ``skipped``, left out and noted there ({file name: what is not installed})."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    try:
        base = closure(project["dependencies"])
    except NotInstalled as exc:
        raise SystemExit(str(exc)) from exc
    where = f"CPython {platform.python_version()} on {platform.system()} {platform.machine()}"
    out: dict[str, str] = {}
    for extra, filename in FILES.items():
        if extra:
            try:
                full = closure(project["dependencies"] + project["optional-dependencies"][extra])
            except NotInstalled as exc:
                if skipped is None:
                    raise SystemExit(str(exc)) from exc
                skipped[filename] = str(exc)
                continue
            pins = {n: p for n, p in full.items() if n not in base}
            head = [f"# {WHAT[extra]}: what the \"{extra}\" extra of pyproject.toml adds to requirements.txt.", "-r requirements.txt"]
        else:
            pins = base
            head = [f"# {WHAT[extra]}: pyproject.toml's dependencies and everything they pull in."]
        lines = [f"# Written by tools/lock_requirements.py from a working environment ({where}); do not edit by hand.",
                 *head, *(pins[n] for n in sorted(pins))]
        out[filename] = "\n".join(lines) + "\n"
    return out


def _pins(text: str | None) -> list[str]:
    """The lines of a requirements file that are not comments: what gets installed."""
    return [line for line in (text or "").splitlines() if line.strip() and not line.startswith("#")]


def main(argv: list[str] | None = None) -> int:
    check = "--check" in (sys.argv[1:] if argv is None else argv)
    skipped: dict[str, str] = {}
    stale, same = [], []
    for filename, text in render(skipped if check else None).items():
        path = ROOT / filename
        old = path.read_text(encoding="utf-8").replace("\r\n", "\n") if path.exists() else None
        if old == text or (check and old is not None and _pins(old) == _pins(text)):
            same.append(filename)
            continue
        stale.append(filename)
        if not check:
            path.write_text(text, encoding="utf-8", newline="\n")
    if check:
        if stale:
            print("differ from this environment: " + ", ".join(stale))
        if same:
            print("up to date" + (": " + ", ".join(same) if stale or skipped else ""))
        for filename, why in skipped.items():
            print(f"not checked: {filename} ({why})")
        return 1 if stale else 0
    print("written: " + ", ".join(stale) if stale else "nothing to change")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""A browser that keeps its profile (the strip window's Edge keeps data/strip-profile; anybody's browser keeps its
cache) runs a changed script or style at its very next load: the panel's three pages are opened in headless Edge on
a kept profile, a script and a style of each are changed on disk, and the page is reloaded, opened again, and
opened by a new Edge on the same profile (tests/ui/fresh_probe.js). Needs Microsoft Edge and Node.js; no local data."""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cloudpeak.server as server  # noqa: E402
from fit_check import EDGE, NODE, find  # noqa: E402
from test_fit import free_port  # noqa: E402
from cloudpeak.hub import Hub  # noqa: E402
from cloudpeak.plan import PlanStore  # noqa: E402

PAGES = {"/": ("core.js", "panel.css"), "/strip": ("core.js", "panel.css"), "/review": ("review.js", "style.css")}
# what a page reads of its marked script and style: the letter each of them carries
READ = ("[document.documentElement.dataset.fresh || null,"
        " getComputedStyle(document.documentElement).getPropertyValue('--fresh').trim() || null]")
DAY_S = 86400


def marks(web: Path, letter: str) -> list[dict[str, str]]:
    """The lines that make every page's marked script and style say ``letter`` (the last one appended wins)."""
    names = sorted({name for pair in PAGES.values() for name in pair})
    return [{"path": str(web / name), "append": (f"\ndocument.documentElement.dataset.fresh = '{letter}';\n" if name.endswith(".js")
                                                  else f"\nhtml {{ --fresh: {letter}; }}\n")} for name in names]


@contextlib.contextmanager
def serving(app, port: int):
    """The app on 127.0.0.1:port in this process until the block ends."""
    import uvicorn

    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, name="fresh-server", daemon=True)
    thread.start()
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/plan", timeout=1).read()
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("the panel did not start")
        yield
    finally:
        srv.should_exit = True
        thread.join(10)


@pytest.mark.skipif(not (find(EDGE, "msedge") and find(NODE, "node")), reason="needs Microsoft Edge and Node.js")
def test_a_changed_script_or_style_runs_at_the_next_load_of_a_browser_that_kept_its_profile(tmp_path, monkeypatch):
    web = tmp_path / "web"
    shutil.copytree(server.WEB_DIR, web)
    for e in marks(web, "A"):
        with open(e["path"], "a", encoding="utf-8") as f:
            f.write(e["append"])
    # the files as they are in a checkout ten days after its last update: a server that says nothing about caching
    # lets a browser keep such a file for a day without asking again (a tenth of its age)
    old = time.time() - 10 * DAY_S
    for p in web.iterdir():
        os.utime(p, (old, old))
    monkeypatch.setattr(server, "WEB_DIR", web)
    app = server.create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {},
                            valid_comp_ids=lambda: set())
    port = free_port()
    server.serve_hosts(app, "127.0.0.1", port)
    temp = tmp_path / "temp"
    temp.mkdir()
    job = tmp_path / "job.json"
    job.write_text(json.dumps({"edge": find(EDGE, "msedge"), "base": f"http://127.0.0.1:{port}", "pages": list(PAGES), "read": READ,
                               "profile": str(tmp_path / "profile"), "edits": [marks(web, "B"), marks(web, "C")]}), encoding="utf-8")
    with serving(app, port):
        proc = subprocess.run([find(NODE, "node"), str(HERE / "fresh_probe.js"), str(job)], capture_output=True, encoding="utf-8",
                              errors="replace", timeout=180, env=dict(os.environ, TEMP=str(temp), TMP=str(temp)))
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert {page: got["read"] for page, got in out["first"].items()} == {page: ["A", "A"] for page in PAGES}
    stale = {f"{step} {page}": (got["read"], [s for s in got["static"] if s["cache"]])
             for step, want in (("reload", "B"), ("visit", "B"), ("relaunch", "C"))
             for page, got in out[step].items() if got["read"] != [want, want]}
    assert not stale, stale  # the page ran the script or the style from before the change
    assert list(out["reload"]) == ["/review"] and list(out["visit"]) == list(out["relaunch"]) == list(PAGES)
    # Edge's profile and its temp files are gone with the run
    assert not (tmp_path / "profile").exists() and list(temp.iterdir()) == []

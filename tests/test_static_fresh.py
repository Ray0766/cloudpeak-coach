"""No page runs a script or a style older than the files on disk: the pages and every file under /static are
answered so that a browser asks before each use, whatever it kept, and the pages carry no version to keep in step
by hand (tests/ui/test_fresh.py holds a real Edge with a kept profile to the same)."""

import os
import re

from fastapi.testclient import TestClient

import cloudpeak.server as server
from cloudpeak.hub import Hub
from cloudpeak.plan import PlanStore

PAGES = {"/": "index.html", "/strip": "strip.html", "/review": "review.html"}
# what a page loads: a script's src, a stylesheet's (or any other link's) href
LOADS = re.compile(r'<(?:script\b[^>]*\bsrc|link\b[^>]*\bhref)="([^"]*)"')
BACKGROUNDS = {"/static/summit-dawn.webp", "/static/summit-night.webp"}


def client(tmp_path) -> TestClient:
    return TestClient(server.create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {},
                                        valid_comp_ids=lambda: set()))


def test_every_page_and_every_file_it_loads_is_asked_for_before_each_use(tmp_path):
    c = client(tmp_path)
    loaded = set()
    for url, name in PAGES.items():
        page = c.get(url)
        assert page.status_code == 200 and page.headers["cache-control"] == "no-cache", url
        loads = LOADS.findall(page.text)
        assert loads and loads == LOADS.findall((server.WEB_DIR / name).read_text(encoding="utf-8")), url
        for ref in loads:
            # a script or style from anywhere else would not be under /static's rule; a version in the address
            # (app.js?v=...) is one somebody has to raise by hand with every change, which is what went wrong
            assert re.fullmatch(r"/static/[a-z]+\.(js|css|svg)", ref), f"{name} loads {ref}: a file under /static, named without a version"
            loaded.add(ref)
        assert '<link rel="icon" type="image/svg+xml" href="/static/logo.svg">' in page.text, f"{name}: the app's mark as its icon"
    # The two backgrounds are requested by the shared stylesheet, not directly by the HTML.
    assert "/static/app.css" in loaded
    art = set(re.findall(r'url\("(/static/[^"]+\.webp)"\)', c.get("/static/app.css").text))
    assert art == BACKGROUNDS
    loaded.update(art)
    on_disk = {f"/static/{p.name}" for p in server.WEB_DIR.iterdir() if p.suffix in (".js", ".css", ".svg", ".webp")}
    assert loaded == on_disk  # every script, style and image of the panel is loaded by a page, and is there
    assert c.get("/static/logo.svg").headers["content-type"] == "image/svg+xml"
    for ref in sorted(on_disk) + ["/static/app.js?v=20261127f"]:  # with a version too (a page kept from before)
        res = c.get(ref)
        assert res.status_code == 200 and res.headers["cache-control"] == "no-cache" and res.headers.get("etag"), ref
        if ref in BACKGROUNDS:
            assert res.headers["content-type"] == "image/webp", ref
            assert res.content == (server.WEB_DIR / ref.removeprefix("/static/")).read_bytes(), ref
        again = c.get(ref, headers={"If-None-Match": res.headers["etag"]})  # the question a browser asks before using its copy
        assert again.status_code == 304 and again.content == b"" and again.headers["cache-control"] == "no-cache", ref


def test_a_changed_file_is_never_answered_as_unchanged(tmp_path, monkeypatch):
    web = tmp_path / "web"
    web.mkdir()
    (web / "a.js").write_bytes(b"var a = 1;\n")
    old = os.stat(web / "a.js").st_mtime - 10 * 86400  # a file from ten days ago, as in a checkout
    os.utime(web / "a.js", (old, old))
    monkeypatch.setattr(server, "WEB_DIR", web)
    c = client(tmp_path)
    first = c.get("/static/a.js")
    assert first.text == "var a = 1;\n" and first.headers["cache-control"] == "no-cache"
    assert c.get("/static/a.js", headers={"If-None-Match": first.headers["etag"]}).status_code == 304
    (web / "a.js").write_bytes(b"var a = 2;\n")  # the same length: an update that changes one character
    asked = c.get("/static/a.js", headers={"If-None-Match": first.headers["etag"], "If-Modified-Since": first.headers["last-modified"]})
    assert asked.status_code == 200 and asked.text == "var a = 2;\n" and asked.headers["etag"] != first.headers["etag"]
    assert asked.headers["cache-control"] == "no-cache"
    assert c.get("/static/missing.js").status_code == 404


# what a script or a style can load by itself, unnamed in any page (so the check above does not see it): a stylesheet's
# @import, a module's import(), a worker, an element made for a script or a style, the markup of one
INDIRECT = re.compile(r"""@import|\bimport\s*\(|importScripts\s*\(|new\s+(?:Shared)?Worker\s*\(|createElement\(\s*['"](?:script|link)['"]|<(?:script|link)\b""")


def test_no_script_or_style_comes_from_anywhere_but_a_page_and_from_nowhere_but_static(tmp_path):
    """The pages' files are all a script or a style runs: none of them loads another, and no folder is served beside
    /static (where every file is asked for before each use), so none can be loaded from where the rule does not hold."""
    from starlette.routing import Mount

    assert [r.path for r in client(tmp_path).app.routes if isinstance(r, Mount)] == ["/static"]
    for p in sorted(server.WEB_DIR.iterdir()):
        if p.suffix in (".js", ".css"):
            found = INDIRECT.search(p.read_text(encoding="utf-8"))
            assert found is None, f"{p.name} loads a script or a style itself ({found.group(0)!r}): name it in the page instead"

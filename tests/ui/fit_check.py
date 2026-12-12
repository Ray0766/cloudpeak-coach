"""Fit check of the panel's pages at the browser sizes it is opened in: the full view in every phase
(tests/ui/fit_states.py; out of a game it is the home page 开局准备), the 阵容表's layer over a game page and a page of the
nav opened during a game (回到对局 on its bar), the home page's lists (阵容表 #comps, #cards, #augments, #items) and its card
over the page, a unit of 一图流 (#cards) clicked (its item tables over the page, on each tab), the content pages (#/comps with a comp opened on each of its tabs, #/units with a unit opened, #/items,
#/augments), the strip page and /review, each loaded in
headless Edge (tests/ui/fit_measure.js) from the panel's own app on 127.0.0.1:8852 (the demo's app on the real
local data; never 8766 / 8770).

Reports per page: horizontal page overflow, content cut by an overflow:hidden box (a one-line ellipsis on a
name whose full text is in its tooltip excepted), elements outside the page and text under 12px, and on a game
page what says the one thing (``voice``): more than ``LOCKS_MAX`` lock buttons on show, at ``ONE_VOICE_SIZES`` the page
taller than the window (it has to scroll), the first alternative's row not whole on the first screen or the call or
the alternatives folded, the nav not on the top bar's line or not on one line, the strip's line about the target cut; a page whose scripts did not run as they should
(``broken``: the state never drawn, still 连接中…, an uncaught exception or a console error); saves a screenshot of
each and one contact sheet per
size, and lists what the one-screen fold folded on each game page at ``ONE_VOICE_SIZES`` (``folded``: what was open
before those two sizes were one screen). Exit status 1 when anything was found.

    $env:PYTHONPATH = "."; $env:PYTHONUTF8 = "1"
    .venv\\Scripts\\python.exe tests\\ui\\fit_check.py --out <dir> [--sizes 1366x768,390x844] [--states stress,offer_open] [--pages full,home,pages,strip,review] [--scheme dark|light] [--theme auto|light|dark]

Needs the real data in data/ and logs/ (as the demo), Node.js and Microsoft Edge; not run by pytest
(tests/ui/test_fit.py runs a few sizes when Edge and the data are there)."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

PORT = 8852
SIZES = [(2560, 1360, 1), (2194, 1130, 1), (1920, 1040, 1), (1920, 1040, 1.25), (1600, 900, 1), (1366, 768, 1), (1280, 720, 1), (1024, 768, 1),
         (768, 1024, 1), (390, 844, 1)]
STRIP_STATES = ("planning_blitz", "offer_open", "stress", "stress_offer", "out", "unread", "offer_unread", "carousel_unread", "armory", "said_open",
                "said_switched", "said_behind", "said_close_variant", "said_close")
# one voice on a game page: the target's card and its alternatives are the only comps with a lock (1 + panel.ALTERNATIVES);
# at these sizes (the panel's own window on a 4K screen at 175%, and a 1080p one) a game page is one screen - no taller than
# the window, nothing cut, nothing outside it (ONE_SCREEN in core.js) - and the first alternative, the comp the line about
# the target names, is whole on it, beside the card
from cloudpeak.panel import ALTERNATIVES  # noqa: E402

LOCKS_MAX = 1 + ALTERNATIVES
ONE_VOICE_SIZES = ("2194x1130", "1920x1040")
# and the browser maximised on an ultrawide screen (2560 x 945: the page scrolls there) and on a 1080p one (1920 x 945:
# one screen); the armory with a holder for each option (fit_states.GIVE)
SIZES += [(2560, 945, 1), (1920, 945, 1)]
STRIP_STATES += ("armory_unread",)
# the home page beyond its front page (page "home"): its lists (the nav's 阵容表 / 一图流 / 海克斯评级 / 装备), a pinned
# comp's card over the page (act "card"), the 阵容表's card under the tiers with its 前期 board (act "rank"); see ACTS in
# fit_measure.js. 2194 x 1130: the panel's own window (a 4K screen at 175%)
HOME_RUNS = ({"page": "/#comps", "state": "nogame", "name": "home-comps"}, {"page": "/#cards", "state": "nogame", "name": "home-cards"},
             {"page": "/#augments", "state": "nogame", "name": "home-augments"}, {"page": "/#items", "state": "nogame", "name": "home-items"},
             {"page": "/", "state": "nogame_pins", "name": "home-card", "act": "card"},
             {"page": "/#comps", "state": "nogame_pins", "name": "home-rank", "act": "rank"},
             # a unit on 一图流's first card with a board dragged with the mouse onto an empty hex (act "drag-unit"; the
             # run's own layouts file: the boards of the runs after it show the move, 我的站位)
             {"page": "/#cards", "state": "nogame", "name": "home-drag", "act": "drag-unit"},
             # a unit on 一图流's cards clicked: its item tables over the page, on each tab (acts "unit-*")
             {"page": "/#cards", "state": "nogame", "name": "home-unit-items", "act": "unit-items"},
             {"page": "/#cards", "state": "nogame", "name": "home-unit-builds", "act": "unit-builds"},
             {"page": "/#cards", "state": "nogame", "name": "home-unit-gaps", "act": "unit-gaps"})
# a game page (page "full"): the 阵容表 over it (act "table": every comp, by how well it fits the game), and pages of the
# nav opened during it, in place of the game view (a list of the home page; a content page), 回到对局 on their bars
GAME_RUNS = ({"page": "/", "state": "picked", "name": "game-table", "act": "table"},
             {"page": "/", "state": "picked", "name": "game-table-pick", "act": "table-pick"},
             {"page": "/#cards", "state": "planning_blitz", "name": "game-cards"},
             {"page": "/#cards", "state": "planning_blitz", "name": "game-unit", "act": "unit-items"},
             {"page": "/#/units", "state": "planning_blitz", "name": "game-units"},
             {"page": "/", "state": "collab", "name": "game-collab-card", "act": "collab-card"},
             {"page": "/", "state": "collab_jazz", "name": "game-collab-jazz", "act": "collab-jazz"})
# the content pages (pages.js): each list, a comp opened on each tab and a unit opened (acts "comp-*", "unit-open")
PAGE_RUNS = ({"page": "/#/comps", "state": "nogame", "name": "pages-comps"},
             {"page": "/#/comps", "state": "nogame", "name": "pages-comp-units", "act": "comp-units"},
             {"page": "/#/comps", "state": "nogame", "name": "pages-comp-items", "act": "comp-items"},
             {"page": "/#/comps", "state": "nogame", "name": "pages-comp-trios", "act": "comp-trios"},
             {"page": "/#/comps", "state": "nogame", "name": "pages-comp-variants", "act": "comp-variants"},
             {"page": "/#/units", "state": "nogame", "name": "pages-units"},
             {"page": "/#/units", "state": "nogame", "name": "pages-unit-open", "act": "unit-open"},
             {"page": "/#/items", "state": "nogame", "name": "pages-items"},
             {"page": "/#/augments", "state": "nogame", "name": "pages-augments"})
EDGE = [Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"), Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")]
NODE = [Path(r"C:\Program Files\nodejs\node.exe")]


def find(cands: list[Path], name: str) -> str | None:
    hit = next((str(p) for p in cands if p.exists()), None)
    return hit or shutil.which(name)


def remove_folder(folder: Path, seconds: float = 10.0) -> bool:
    """Remove a scratch folder, retrying while a browser process that is still going away holds a file in it."""
    deadline = time.monotonic() + seconds
    while True:
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists() or time.monotonic() > deadline:
            return not folder.exists()
        time.sleep(0.2)


def serve(states: dict[str, dict[str, Any]], port: int = PORT, web: str | None = None, scratch: Path | None = None,
          theme: str | None = None):
    """The panel's app (as the demo builds it) plus POST /__fit/show?name=: publishes that state. Returns the
    uvicorn server (``should_exit = True`` stops it) once it answers. ``scratch``: the folder its plan file
    goes to (the caller removes it); without one a temp folder that is removed when this process exits. ``theme``: the
    nav's theme switch as set (auto / light / dark: state.ui_theme), kept in memory - the data folder's ui.json is never
    written."""
    import uvicorn
    from fastapi.responses import JSONResponse

    from cloudpeak.cli import _build_app
    from cloudpeak.hub import Hub
    from cloudpeak.plan import PlanStore
    from cloudpeak.server import serve_hosts

    ctx = states["_ctx"]
    hub = Hub()
    if scratch is None:
        import atexit

        scratch = Path(tempfile.mkdtemp(prefix="cloudpeak-fit-"))
        atexit.register(remove_folder, scratch)
    plan = PlanStore(Path(scratch) / "plan.json", ctx["set_key"])
    if web:  # another copy of cloudpeak/web (a before / after comparison)
        import cloudpeak.server as server_mod

        server_mod.WEB_DIR = Path(web)
    import cloudpeak.server as server_mod

    import cloudpeak.layouts as layouts_mod

    # the boards the player moved (layouts.py): the run's own file in its scratch folder, never the data folder's (a
    # run that drags a unit saves there; the folder goes when the run ends)
    layouts_mod.default_path = lambda: Path(scratch) / layouts_mod.FILE_NAME
    real_store = server_mod.ThemeStore
    if theme:  # the app's theme store, in memory with the switch set (cli._build_app takes server.ThemeStore when called)
        store = real_store(None)
        store.set(theme)
        server_mod.ThemeStore = lambda *a, **k: store
    def change_fixture_mode(enabled):
        # UI exercise only: publish a fixture through the real endpoint. Never create a game observer.
        state = dict(states["platform"], ts=time.time(), live_enabled=enabled, advice_enabled=enabled, plan=plan.get())
        hub.publish(state)
        return {"ok": True, "live_enabled": enabled, "live_available": True}

    def fixture_plan_saved():
        if "platform" in states:
            hub.publish(dict(hub.snapshot()[1], plan=plan.get()))

    try:
        app = _build_app(ctx["cfg"], ctx["set_key"], ctx["setdata"], hub, plan, ctx["cache"], fixture_plan_saved,
                         get_bundles=lambda: (ctx["bundle"], ctx["blitz"]), augment_pick=lambda *a: {"ok": True},
                         set_mode=change_fixture_mode if "platform" in states else None, anonymize=True)
    finally:
        server_mod.ThemeStore = real_store

    def show(name: str):
        st = states.get(name)
        if st is None:
            return JSONResponse({"error": "unknown state " + name}, status_code=404)
        st = dict(st, ts=time.time())
        plan.set(st.get("plan") or [])
        hub.publish(st)
        return {"ts": st["ts"]}

    app.add_api_route("/__fit/show", show, methods=["POST"])
    serve_hosts(app, "127.0.0.1", port)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, name="fit-server", daemon=True).start()
    import urllib.request

    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/plan", timeout=1).read()
            return server
        except OSError:
            time.sleep(0.1)
    raise SystemExit("the fit server did not start")


def voice(r: dict[str, Any]) -> list[str]:
    """What breaks the one voice on one measured game page (``fit_measure.js``'s locks, docH, altFirst, folded, topNav,
    stripStatus)."""
    rep = r["report"]
    out = []
    # the game view on show (not a page of the nav opened in its place: a content page over it is pg)
    game = any(m in str(rep.get("mode")) for m in ("mode-game", "mode-offer")) and not rep.get("pg")
    if game and (rep.get("locks") or 0) > LOCKS_MAX:
        out.append(f"{rep['locks']} 个锁定按钮（最多 {LOCKS_MAX}）")
    if game and r.get("size") in ONE_VOICE_SIZES and rep["docH"] > rep["vh"] + 1:
        out.append(f"页面高 {rep['docH']}px，超过一屏 {rep['vh']}px：要滚动")
    if game and r.get("size") in ONE_VOICE_SIZES and rep.get("altFirst") is not None and rep["altFirst"] > rep["vh"] + 1:
        out.append(f"备选第一行的底在 {rep['altFirst']}px，首屏高 {rep['vh']}px")
    shut = [f.split("=", 1)[-1] for f in rep.get("folded") or [] if f.split("=", 1)[0] in ("call", "alts")]
    if game and r.get("size") in ONE_VOICE_SIZES and shut:  # the page's first word and its one list of other comps
        out.append("一屏折叠收起了：" + "、".join(shut))
    nav = rep.get("topNav")
    if game and r.get("size") in ONE_VOICE_SIZES and nav and not (nav.get("sameLine") and nav.get("oneLine")):  # the nav on the bar's one line
        out.append("顶栏的导航" + ("没在顶栏那一行" if not nav.get("sameLine") else "折成了几行"))
    if (rep.get("stripStatus") or {}).get("cut"):
        out.append("游戏条的目标那一行被截断：" + rep["stripStatus"]["text"])
    return out


def broken(rep: dict[str, Any]) -> list[str]:
    """A page whose scripts did not run as they should: it never drew the published state (a script that does not parse
    leaves it on 连接中…), still says 连接中…, or threw / logged an error (``fit_measure.js``'s stuck, connecting,
    jsErrors)."""
    out = [rep["stuck"]] if rep.get("stuck") else []
    if rep.get("connecting"):
        out.append("页面还停在「连接中…」")
    return out + [f"脚本错误：{e}" for e in rep.get("jsErrors") or []]


def issues(rep: dict[str, Any], r: dict[str, Any] | None = None) -> int:
    return ((1 if rep["hOverflow"] else 0) + len(rep["clipped"]) + len(rep["outside"]) + len(rep["small"]) + len(broken(rep))
            + (len(voice(r)) if r is not None else 0))


def contact_sheet(rows: list[dict[str, Any]], path: Path, title: str) -> None:
    """One image per size: each page's screenshot scaled to one width, its name and its issue count above it."""
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 22)
        big = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 30)
    except OSError:
        font = big = ImageFont.load_default()
    w0 = rows[0]["w"]
    tw = 640 if w0 >= 1200 else (480 if w0 >= 700 else 300)
    cols = max(1, min(len(rows), 3600 // (tw + 20)))
    max_h = 2600
    thumbs = []
    for r in rows:
        im = Image.open(r["png"]).convert("RGB")
        k = tw / im.width
        im = im.resize((tw, max(1, int(im.height * k))), Image.LANCZOS)
        if im.height > max_h:
            im = im.crop((0, 0, tw, max_h))
        thumbs.append((r, im))
    label_h = 64
    grid = [thumbs[i:i + cols] for i in range(0, len(thumbs), cols)]
    heights = [max(im.height for _, im in row) + label_h for row in grid]
    sheet = Image.new("RGB", (cols * (tw + 20) + 20, sum(heights) + 70 + 20 * len(grid)), (12, 14, 18))
    d = ImageDraw.Draw(sheet)
    d.text((20, 16), title, fill=(230, 230, 230), font=big)
    y = 70
    for row, h in zip(grid, heights):
        x = 20
        for r, im in row:
            n = issues(r["report"], r)
            name = (r.get("name") or r["page"].strip("/") or "full") + " · " + r["state"]
            d.text((x, y), name, fill=(230, 230, 230), font=font)
            d.text((x, y + 28), "0 问题" if n == 0 else f"{n} 问题", fill=(120, 200, 140) if n == 0 else (240, 110, 100), font=font)
            sheet.paste(im, (x, y + label_h))
            x += tw + 20
        y += h + 20
    sheet.save(path, quality=88)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--sizes", help="comma-separated WxH[@scale]; default: all")
    ap.add_argument("--states", help="comma-separated state names (tests/ui/fit_states.py NAMES); default: all")
    ap.add_argument("--pages", default="full,home,pages,strip,review")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--web", help="serve the pages from this copy of cloudpeak/web instead (e.g. git archive of an older commit)")
    ap.add_argument("--probe", help="a JavaScript expression evaluated on each page after the measurement (debugging; in report.json)")
    ap.add_argument("--theme", choices=("auto", "light", "dark"),
                    help="the nav's theme switch as set (state.ui_theme; default: the data folder's choice, auto when none)")
    ap.add_argument("--scheme", choices=("dark", "light"), default="dark",
                    help="the system colour scheme the pages see (prefers-color-scheme; default dark, the pages' look before the light theme)")
    args = ap.parse_args()
    edge, node = find(EDGE, "msedge"), find(NODE, "node")
    if not edge or not node:
        print("needs Microsoft Edge and Node.js", file=sys.stderr)
        return 2
    import fit_states

    sizes = SIZES
    if args.sizes:
        sizes = []
        for s in args.sizes.split(","):
            wh, _, sc = s.partition("@")
            w, h = wh.split("x")
            sizes.append((int(w), int(h), float(sc) if sc else 1))
    names = args.states.split(",") if args.states else list(fit_states.NAMES)
    pages = args.pages.split(",")
    ctx, build = fit_states.load()
    states: dict[str, Any] = {n: build(n) for n in names}
    states["_ctx"] = ctx
    runs = []
    if "platform" in pages or "lobby" in pages:
        states["platform"] = dict(states.get("nogame") or build("nogame"), live_enabled=False,
                                  live_available=True, advice_enabled=False, capture={}, plan=[])
        keys = ("explore", "collab", "planner", "recipes", "traits", "odds") if "platform" in pages else ("explore",)
        runs += [{"name": "data-" + key, "page": "/" if key == "explore" else "/#" + key,
                  "state": "platform"} for key in keys]
    if "full" in pages:
        runs += [{"page": "/", "state": n} for n in names]
        runs += [dict(r) for r in GAME_RUNS if r["state"] in names]
    if "home" in pages:
        runs += [dict(r) for r in HOME_RUNS if r["state"] in names]
    if "pages" in pages:
        runs += [dict(r) for r in PAGE_RUNS if r["state"] in names]
    if "strip" in pages:
        runs += [{"page": "/strip", "state": n} for n in names if n in STRIP_STATES]
    if "stripwin" in pages:  # the page as the strip window opens it (stripwin.window_url): scaled to the window, with its controls
        runs += [{"page": "/strip?fit=1&win=1", "state": n, "name": "strip-window"} for n in names if n in STRIP_STATES]
    if "review" in pages:
        runs.append({"page": "/review", "state": names[0]})
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    # one scratch folder in the temp folder for this run's plan file and Edge's profile, removed when the run
    # ends whatever happened (fit_measure.js removes the profile itself too); nothing of a run stays behind
    scratch = Path(tempfile.mkdtemp(prefix="cloudpeak-fit-"))
    server = None
    try:
        server = serve(states, args.port, args.web, scratch, theme=args.theme)
        job = out / "job.json"
        job.write_text(json.dumps({"edge": edge, "base": f"http://127.0.0.1:{args.port}", "out": str(out), "sizes": sizes, "runs": runs,
                                    "probe": args.probe, "scheme": args.scheme, "profile": str(scratch / "edge-profile")}), encoding="utf-8")
        # about 3 s a page; the default run (every size, every page: ~680 pages) took longer than the 30 minutes this
        # used to allow and came to nothing, so the time allowed grows with the job (8 s a page, at least 30 minutes)
        proc = subprocess.run([node, str(HERE / "fit_measure.js"), str(job)], capture_output=True, encoding="utf-8", errors="replace",
                              timeout=max(1800, 8 * len(runs) * len(sizes)))
        if proc.returncode != 0 or not proc.stdout.strip():
            print(f"fit_measure.js exited with code {proc.returncode} without a usable report.\n{proc.stderr}", file=sys.stderr)
            return 2
        results = json.loads(proc.stdout.strip().splitlines()[-1])["results"]
        if len(results) != len(runs) * len(sizes):
            print(f"Incomplete measurements: {len(results)} of {len(runs) * len(sizes)} pages", file=sys.stderr)
            return 2
    finally:
        if server is not None:
            server.should_exit = True
        if not remove_folder(scratch):
            print(f"could not remove {scratch}", file=sys.stderr)
    (out / "report.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    total = 0
    by_size: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        by_size.setdefault(r["size"], []).append(r)
        if args.probe:
            print(f"{r['size']:>12} {r.get('name') or r['page']:<14} {r['state']:<15} probe: {json.dumps(r['report'].get('probe'), ensure_ascii=False)}")
        n = issues(r["report"], r)
        total += n
        if n:
            rep = r["report"]
            print(f"{r['size']:>12} {r.get('name') or r['page']:<14} {r['state']:<15} {n} 问题"
                  + (f"  横向溢出 {rep['hOverflow']}px" if rep["hOverflow"] else ""))
            for kind in ("clipped", "outside", "small"):
                for x in rep[kind][:6]:
                    print(f"{'':>14}{kind}: {x}")
                if len(rep[kind]) > 6:
                    print(f"{'':>14}{kind}: … +{len(rep[kind]) - 6}")
            for x in voice(r):
                print(f"{'':>14}voice: {x}")
            for x in broken(rep):
                print(f"{'':>14}broken: {x}")
    shut = [r for r in results if r["size"] in ONE_VOICE_SIZES and r["page"] == "/" and r["report"].get("folded") is not None
            and any(m in str(r["report"].get("mode")) for m in ("mode-game", "mode-offer")) and not r["report"].get("pg")]
    if shut:  # what was open, the page scrolling, before these sizes were one screen
        print("一屏折叠默认收起的块（标题行「已收起 · 点开」）和其他折叠步：")
        for r in shut:
            names = [f.split("=", 1)[-1] for f in r["report"]["folded"]]
            label = r["state"] + (f" ({r['name']})" if r.get("name") else "")
            print(f"{r['size']:>12} {label:<19} {'、'.join(names) or '—'}  |  {' '.join(r['report'].get('foldSteps') or []) or '—'}")
    for size, rows in by_size.items():
        n = sum(issues(r["report"], r) for r in rows)
        contact_sheet(rows, out / f"sheet-{size}.jpg", f"{size}  ·  {len(rows)} 页  ·  {n} 问题")
    print(f"共 {len(results)} 页，{total} 个问题；截图和每个尺寸的总览图在 {out}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())

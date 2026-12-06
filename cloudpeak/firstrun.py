"""The packaged app's first run: the data that ``python -m cloudpeak setup`` fetches (cloudpeak.bootstrap: the set's
static data, the expert lists, MetaTFT and Blitz comps, the icons), fetched by the app itself with its progress on
a page of the app (``/setup``, web/firstrun.html) instead of a console.

``FirstRun`` is the state machine, without a window or a server (the tests drive it with fake steps):

    idle --start--> fetching --> done      every step succeeded
                                 partial   a step failed, the set data is there: the panel can open with what it has
                                 failed    no set data (the first step failed and none is on disk): nothing to show yet
    partial / failed --retry--> fetching   only the steps that did not succeed, the rest is kept

``app()`` is the page, its mark and its four routes; cloudpeak.desktop serves it in front of the panel (and at /setup after).
The same fetch runs again from the tray (重新取数据, after a patch): the panel is closed meanwhile and opened again.
"""

from __future__ import annotations

import collections
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from .bootstrap import STEPS, Result, Step, run_setup

PAGE = Path(__file__).resolve().parent / "web" / "firstrun.html"
LOGO = PAGE.parent / "logo.svg"  # the page's one other file, at the address the panel serves it (/static/logo.svg)
ROUTES = ("/setup", "/api/firstrun")  # served by this app also while the panel is up (cloudpeak.desktop.Switch)
LINES = 80  # progress lines kept for the page


class FirstRun:
    """``run(cfg, set_key, channel, say=, steps=, setdata=) -> [Result]`` is bootstrap.run_setup (tests: a fake);
    ``have_setdata() -> bool``: the set's static data is on disk; ``load_setdata()`` reads it (a retry without the
    first step starts from it). ``on_end(phase)`` hears every fetch's end, on the fetch's thread."""

    def __init__(self, cfg: dict[str, Any], set_key: str, channel: str, *, steps: tuple[Step, ...] = STEPS,
                 run: Callable[..., list[Result]] = run_setup, have_setdata: Callable[[], bool] | None = None,
                 load_setdata: Callable[[], Any] | None = None, on_end: Callable[[str], Any] | None = None,
                 threaded: bool = True) -> None:
        from .config import setdata_path

        self.cfg, self.set_key, self.channel = cfg, str(set_key), channel
        self.steps = steps
        self._run = run
        self.have_setdata = have_setdata or (lambda: setdata_path(self.set_key).exists())
        self.load_setdata = load_setdata or self._load
        self.on_end = on_end
        self.threaded = threaded
        self._lock = threading.Lock()
        self.phase = "idle"
        self.status: dict[str, dict[str, Any]] = {s.key: self._row(s, "pending") for s in steps}
        self.lines: collections.deque[str] = collections.deque(maxlen=LINES)
        self.started: float | None = None
        self.ended: float | None = None
        self.rounds = 0
        self.thread: threading.Thread | None = None

    @staticmethod
    def _row(step: Step, status: str) -> dict[str, Any]:
        return {"key": step.key, "title": step.title, "status": status, "text": "", "seconds": None}

    def _load(self) -> Any:
        from .setdata import load_setdata

        try:
            return load_setdata(self.set_key)
        except Exception:
            return None

    # ---------------------------------------------------------------- control

    def start(self, keys: list[str] | None = None) -> bool:
        """Fetch ``keys`` (all steps when None) unless a fetch is running; False when one is or none was chosen."""
        chosen = tuple(s for s in self.steps if keys is None or s.key in keys)
        with self._lock:
            if self.phase == "fetching" or not chosen:
                return False
            self.phase = "fetching"
            self.rounds += 1
            self.started, self.ended = time.time(), None
            for s in chosen:
                self.status[s.key] = self._row(s, "waiting")
        if self.threaded:
            self.thread = threading.Thread(target=self._work, args=(chosen,), name="cloudpeak-firstrun", daemon=True)
            self.thread.start()
        else:
            self._work(chosen)
        return True

    def retry(self) -> bool:
        """The steps that did not succeed, again."""
        return self.start([k for k, row in self.status.items() if row["status"] in ("failed", "skipped", "pending")])

    # ---------------------------------------------------------------- the fetch

    def _say(self, line: str) -> None:
        text = str(line).rstrip()
        if text.strip().startswith(("之后可以单独重试", "[")):  # the console's retry commands and step headings: the page has its own
            return
        with self._lock:
            self.lines.append(text.strip())

    def _wrap(self, step: Step) -> Step:
        """The step, saying on its row when it starts and how it ended (the page shows each as it happens)."""
        from .bootstrap import _why

        def run(ctx: Any) -> str:
            t0 = time.monotonic()
            with self._lock:
                self.status[step.key]["status"] = "running"
            try:
                text = step.run(ctx)
            except Exception as exc:
                with self._lock:
                    self.status[step.key].update(status="failed", text=_why(exc), seconds=round(time.monotonic() - t0, 1))
                raise
            with self._lock:
                self.status[step.key].update(status="ok", text=str(text), seconds=round(time.monotonic() - t0, 1))
            return text

        return replace(step, run=run)

    def _work(self, chosen: tuple[Step, ...]) -> None:
        start_with = None if any(s.key == "setdata" for s in chosen) else self.load_setdata()
        try:
            results = self._run(self.cfg, self.set_key, self.channel, say=self._say, steps=tuple(self._wrap(s) for s in chosen),
                                setdata=start_with)
        except BaseException as exc:  # run_setup lets nothing but an interruption out; say it and end as failed
            results = [Result(s.key, s.title, False, 0.0, f"{type(exc).__name__}: {exc}") for s in chosen]
        with self._lock:
            for r in results:
                row = self.status.get(r.key)
                if row is not None:
                    row.update(status="ok" if r.ok else ("skipped" if r.skipped else "failed"), text=r.text, seconds=round(r.seconds, 1))
            all_ok = all(row["status"] == "ok" for row in self.status.values())
        phase = "done" if all_ok else ("partial" if self.have_setdata() else "failed")
        with self._lock:
            self.phase, self.ended = phase, time.time()
        if self.on_end is not None:
            self.on_end(phase)

    # ---------------------------------------------------------------- the page's view

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"phase": self.phase, "steps": [dict(self.status[s.key]) for s in self.steps], "lines": list(self.lines),
                    "set": self.set_key, "rounds": self.rounds,
                    "seconds": round((self.ended or time.time()) - self.started, 1) if self.started else None,
                    "failed": [k for k, row in self.status.items() if row["status"] in ("failed", "skipped")],
                    "have_setdata": self.have_setdata()}


PACK_MAX_BYTES = 200 * 1024 * 1024  # an uploaded data pack (cloudpeak.datapack): a whole set's is about 25 MB


def app(view: Callable[[], dict[str, Any]], actions: dict[str, Callable[[], Any]],
        upload: Callable[[bytes], Any] | None = None) -> FastAPI:
    """The first-run page and its API (FastAPI, with the panel's Host check: cloudpeak.server):

    GET  /, /setup              the page (web/firstrun.html)
    GET  /static/logo.svg       the app's mark, the page's icon and the mark beside its title (the panel's own
                                /static answers it once the panel is up)
    GET  /api/firstrun          ``view()``: the FirstRun's snapshot with the app's phase
    POST /api/firstrun/<name>   ``actions[name]()`` (retry, continue): {"ok": what it returned}
    POST /api/firstrun/pack     the body is a data pack (the page's 「导入朋友发来的数据包」): ``upload(bytes)``

    Every other path answers 503 (the panel is not up yet). A POST must come from the page's own origin."""
    from .server import LOCAL_NAMES, _HostCheck, same_origin

    web = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    web.state.host_names = set(LOCAL_NAMES)
    web.state.port = None
    web.add_middleware(_HostCheck, state=web.state)

    def page() -> FileResponse:
        return FileResponse(PAGE, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})

    web.get("/")(page)
    web.get("/setup")(page)

    @web.get("/static/logo.svg")
    def logo() -> FileResponse:
        return FileResponse(LOGO, media_type="image/svg+xml", headers={"Cache-Control": "no-cache"})

    @web.get("/api/firstrun")
    def api_view() -> JSONResponse:
        return JSONResponse(view(), headers={"Cache-Control": "no-store"})

    @web.post("/api/firstrun/pack")
    async def api_pack(request: Request) -> JSONResponse:
        if not same_origin(request.headers.get("origin"), request.headers.get("host"), request.url.scheme):
            return JSONResponse({"error": "只接受面板自己页面的请求"}, status_code=403)
        if upload is None:
            return JSONResponse({"error": "没有 pack"}, status_code=404)
        try:
            size = int(request.headers.get("content-length") or 0)
        except ValueError:
            size = 0
        if size > PACK_MAX_BYTES:
            return JSONResponse({"error": "文件太大，不是数据包"}, status_code=413)
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > PACK_MAX_BYTES:
                return JSONResponse({"error": "文件太大，不是数据包"}, status_code=413)
        return JSONResponse({"ok": bool(upload(bytes(data)))})

    @web.post("/api/firstrun/{name}")
    def api_act(name: str, request: Request) -> JSONResponse:
        if not same_origin(request.headers.get("origin"), request.headers.get("host"), request.url.scheme):
            return JSONResponse({"error": "只接受面板自己页面的请求"}, status_code=403)
        fn = actions.get(name)
        if fn is None:
            return JSONResponse({"error": f"没有 {name}"}, status_code=404)
        return JSONResponse({"ok": bool(fn())})

    @web.api_route("/{rest:path}", methods=["GET", "POST"])
    def not_yet(rest: str) -> JSONResponse:
        return JSONResponse({"error": "面板还没打开（正在取数据或正在启动）", "setup": "/setup"}, status_code=503)

    return web

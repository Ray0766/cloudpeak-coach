"""Local web server for the panel (FastAPI + Server-Sent Events).

Routes: ``/`` (panel), ``/strip`` (the strip window's page, when web/strip.html exists),
``/static/*`` (assets), ``/api/state``, ``/api/events`` (SSE), ``/api/sheets``, ``/api/plan`` (GET / POST),
``/api/strip/act`` (POST: the strip's lock / unlock / next comp, cloudpeak.stripctl), ``/api/strip/controls`` (POST: the
strip window's page says where its controls are; GET: what it said), ``/api/strip/click`` (POST: the strip window
hands over a click's point, the control under it is done), ``/review`` + ``/api/review`` +
``/api/review/mark``, ``/api/frame``, ``/api/icon/{kind}/{id}`` (cached champion portraits and
item / augment / armory icons), ``/api/icons`` (which icons are cached, so the panel shows a name
instead of a placeholder tile), ``/api/compcard?key=`` (one comp's card, on demand),
``/api/augment_pick`` (POST: "I took this card"), ``/api/collab`` (GET: the 合奏 groups; POST: this game's group),
``/api/coach`` (POST: a question about a
finished game for the AI coach). Nothing else.
Every POST checks that the request comes from the panel's own origin.

A page never runs a script or a style older than the files on disk: the pages and everything under ``/static`` are
answered ``Cache-Control: no-cache``, so a browser may keep a file but asks before every use (an unchanged file
answers 304 without its body). The pages name their scripts and styles without a version (``/static/app.js``): there
is none to keep in step by hand. Without that header a browser decides by itself how long a file stays good (a tenth
of its age: a day for a file ten days old), and the Edge of the strip window, which keeps its profile, ran the old
script after an update whenever the version in the page had not been raised with it.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Iterable
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import augicon
from .config import DATA_DIR, for_player
from .hub import Hub
from .plan import PlanStore
from .stripctl import ACTIONS as STRIP_ACTIONS, StripControls, clean_controls

WEB_DIR = Path(__file__).resolve().parent / "web"
ICON_DIR = DATA_DIR / "ext" / "icons"  # = vision.ICON_DIR, without importing the screen readers
ICON_KINDS = ("champions", "items", "augments", "armory_items")
ICON_ID = re.compile(r"[A-Za-z0-9_+\-]{1,120}")  # set-data ids ("DA_AllThatShimmers+" is one): no dot, no slash
# A comp key ("blitz:<id>" / "metatft:<id>" / "academy:<sheet id>") or a bare id or slug; it is only looked up.
COMP_KEY = re.compile(r"[A-Za-z0-9_:+.\-]{1,120}")
# Cached icons never change in place (a sync keeps files already there), so a browser may keep one for a
# day without asking; a re-sync after deleting the cache shows within a day, or at once on a hard reload.
ICON_MAX_AGE = 86400
# What an icon not in the cache answers: a neutral tile, so an <img> never shows a broken-image mark.
NO_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="8" fill="#2a2f3a"/>'
    '<text x="32" y="42" font-size="28" text-anchor="middle" fill="#8a93a6" font-family="sans-serif">?</text></svg>'
)
MAX_PLAN = 12
POLL_S = 0.2
PING_S = 15.0
DEFAULT_PORTS = {"http": 80, "https": 443}
LOCAL_NAMES = ("localhost",)  # Host names the panel answers besides IP literals (serve_hosts adds the bind name)
COACH_MAX_QUESTION = 500  # characters per question
COACH_MAX_TURNS = 10  # earlier (question, answer) pairs sent back with a question
COACH_MAX_ANSWER = 8000  # characters per earlier answer
COACH_MAX_BYTES = 200_000  # request body


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


class _Static(StaticFiles):
    """``/static``: the panel's scripts, styles and artwork. Every answer says ``Cache-Control: no-cache`` (the 304 of an
    unchanged file too), so a kept copy is never used without asking; the ETag it is asked with is Starlette's (the
    file's time and size)."""

    async def get_response(self, path: str, scope: Any) -> Response:
        response = await super().get_response(path, scope)
        # Windows' MIME registry can leave WebP untyped. Set it here without changing other file routes.
        if path.lower().endswith(".webp") and response.status_code == 200:
            response.headers["Content-Type"] = "image/webp"
        response.headers["Cache-Control"] = "no-cache"
        return response


def sse_event(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {_json(data)}\n\n"


async def event_stream(
    hub: Hub,
    is_disconnected: Callable[[], Awaitable[bool]],
    poll_s: float = POLL_S,
    ping_s: float = PING_S,
) -> AsyncIterator[str]:
    """Current state first, then a new event whenever the hub's version changes."""
    version, state = hub.snapshot()
    yield sse_event("state", {"version": version, "state": state, "api": API})
    last_ping = time.monotonic()
    while True:
        await asyncio.sleep(poll_s)
        if await is_disconnected():
            return
        if hub.version != version:
            version, state = hub.snapshot()
            yield sse_event("state", {"version": version, "state": state, "api": API})
            last_ping = time.monotonic()
        elif time.monotonic() - last_ping >= ping_s:
            yield ": ping\n\n"
            last_ping = time.monotonic()


THEMES = ("auto", "light", "dark")  # 跟随系统 / 浅色 / 深色: the nav's theme switch


class ThemeStore:
    """The page theme the nav's switch chose, one for every window of this program (the full view, the strip, the
    review page): ``auto`` follows the system (prefers-color-scheme), ``light`` / ``dark`` override it. Saved to
    ``path`` (a small JSON file) when one is given; in memory only otherwise (tests, the self-test). ``version`` grows on
    every change so the state feed sends it at once."""

    def __init__(self, path: Path | None = None) -> None:
        self.path, self.version, self.theme = path, 0, "auto"
        self._lock = threading.Lock()
        if path is not None:
            try:
                t = json.loads(Path(path).read_text(encoding="utf-8")).get("theme")
                self.theme = t if t in THEMES else "auto"
            except (OSError, ValueError, AttributeError):
                pass

    def get(self) -> tuple[int, str]:
        with self._lock:
            return self.version, self.theme

    def set(self, theme: str) -> str:
        if theme not in THEMES:
            raise ValueError(theme)
        with self._lock:
            if theme != self.theme:
                self.theme, self.version = theme, self.version + 1
                if self.path is not None:
                    p = Path(self.path)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    tmp = p.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps({"theme": theme}, ensure_ascii=False), encoding="utf-8")
                    tmp.replace(p)
            return self.theme


class _Feed:
    """The hub's state and the strip window's own state as one versioned source (what ``event_stream`` reads:
    ``version``, ``snapshot()``). While the strip is collapsed to its tab the state carries ``strip_ui``:
    {"collapsed": true}; otherwise it is the hub's state unchanged. Both versions only grow, so does their sum."""

    def __init__(self, hub: Hub, strip: StripControls, theme: "ThemeStore | None" = None) -> None:
        self.hub, self.strip, self.theme = hub, strip, theme or ThemeStore()

    @property
    def version(self) -> int:
        return self.hub.version + self.strip.ui()[0] + self.theme.get()[0]

    def snapshot(self) -> tuple[int, dict[str, Any]]:
        version, state = self.hub.snapshot()
        ui_version, ui = self.strip.ui()
        if ui["collapsed"] and state.get("live_enabled") is not False:
            state["strip_ui"] = ui
        theme_version, theme = self.theme.get()
        state["ui_theme"] = theme  # the nav's theme switch (auto / light / dark), the same for every window
        return version + ui_version + theme_version, state


def _host_port(netloc: str, scheme: str) -> tuple[str, int] | None:
    parts = urlsplit(f"{scheme}://{netloc}")
    try:
        port = parts.port
    except ValueError:
        return None
    if not parts.hostname:
        return None
    return parts.hostname.lower(), port or DEFAULT_PORTS.get(scheme, 80)


def _inside_as_text(path: str, root: Path) -> bool:
    """``path`` is an absolute local path inside ``root``, judged on the text alone: no UNC or device
    path (\\\\host\\..., //host/..., \\\\?\\..., \\\\.\\...), no other drive, no NUL, inside after ``..`` is folded."""
    if not path or "\x00" in path:
        return False
    if os.path.altsep:
        path = path.replace(os.path.altsep, os.sep)
    if path.startswith(os.sep * 2) or not os.path.isabs(path):
        return False
    base = str(root)
    if os.path.normcase(os.path.splitdrive(path)[0]) != os.path.normcase(os.path.splitdrive(base)[0]):
        return False
    p, b = os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.normpath(base))
    try:
        return p != b and os.path.commonpath([p, b]) == b
    except ValueError:
        return False


def host_allowed(host: str | None, names: Iterable[str], port: int | None = None, scheme: str = "http") -> bool:
    """The request's Host is this panel: an IP literal (a phone on the LAN uses the PC's address; a DNS
    rebinding always sends a name) or one of ``names``, on ``port`` when it is known."""
    hp = _host_port(host.strip(), scheme) if host else None
    if hp is None:
        return False
    name, p = hp
    if port is not None and p != port:
        return False
    if name in names:
        return True
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


class _HostCheck:
    """ASGI middleware: refuse every request (pages, static files, SSE, API) whose Host is not the panel.
    Same-origin checks compare Origin with Host, and a DNS rebinding page controls both."""

    def __init__(self, app: Any, state: Any) -> None:
        self.app = app
        self.state = state

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            host = next((v.decode("latin-1") for k, v in scope.get("headers") or [] if k == b"host"), None)
            if not host_allowed(host, self.state.host_names, self.state.port, scope.get("scheme") or "http"):
                if scope["type"] == "http":
                    await JSONResponse({"error": "Host 不是本机面板地址"}, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def serve_hosts(app: FastAPI, host: str | None, port: int) -> None:
    """What ``_serve`` listens on: the port, and the bind host's name when it is one (not 0.0.0.0 / ::)."""
    app.state.port = int(port)
    name = (host or "").strip().strip("[]").lower()
    if name and name not in ("0.0.0.0", "::"):
        app.state.host_names = set(app.state.host_names) | {name}


def same_origin(origin: str | None, host: str | None, scheme: str = "http") -> bool:
    """True when there is no Origin header, or it names the same host:port the request was sent to."""
    if origin is None:
        return True
    parts = urlsplit(origin.strip())
    if parts.scheme not in DEFAULT_PORTS or parts.scheme != scheme.lower() or not host:
        return False
    a = _host_port(parts.netloc, parts.scheme)
    b = _host_port(host.strip(), scheme)
    return a is not None and a == b


# What the pages of this program expect of the server, bumped when a page needs a route or a field an older server
# lacks: a page from a newer checkout (or app update) served by an older running program sees a smaller number (or
# none) on /api/state and the state events and says the program is old and has to be restarted, instead of failing
# on a 404. 4: opt-in live observation and the planning pages.
API = 4


def create_app(
    *,
    hub: Hub,
    plan: PlanStore,
    get_sheets_payload: Callable[[], dict[str, Any]],
    valid_comp_ids: Callable[[], set[str]],
    on_plan_change: Callable[[], None] | None = None,
    get_review: Callable[[], dict[str, Any]] | None = None,
    mark_review: Callable[[str, str | None], Any] | None = None,
    frames_dir: Path | None = None,
    augment_pick: Callable[[str, Any, int | None], dict[str, Any]] | None = None,
    coach_ask: Callable[[str, str, list[tuple[str, str]]], dict[str, Any]] | None = None,
    icon_dir: Path | None = None,
    comp_card: Callable[[str], dict[str, Any] | None] | None = None,
    home_data: Callable[[], dict[str, Any]] | None = None,
    theme_store: "ThemeStore | None" = None,
    layout_store: Any = None,
    collab_list: Callable[[], dict[str, Any]] | None = None,
    collab_act: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    set_mode: Callable[[bool], dict[str, Any]] | None = None,
    refresh_data: Callable[[], dict[str, Any]] | None = None,
) -> FastAPI:
    """``augment_pick(augment_id, offer_id, slot)`` records a panel click (raises ValueError when
    there is no game); ``coach_ask(game_id, question, history)`` returns ``coach.ask``'s dict (raises
    ``coach.CoachError`` for an unknown game). Either None: the route answers 404.
    ``icon_dir``: the icon cache ``/api/icon`` serves from (default ``ICON_DIR``, = vision.ICON_DIR).
    ``comp_card(key)``: ``compcard.comp_card`` on the panel's bundles, None for an unknown key.
    ``home_data()``: the home page's data (``home.home_payload``); None: ``/api/home`` answers 404.
    ``layout_store``: the comps' boards as the player moved them (``layouts.LayoutStore``); None: ``/api/layout`` answers 404.
    ``collab_list()``: every 合奏 group (``collab.list_payload``, ``GET /api/collab``); ``collab_act(body)``: this game's group as
    the panel gives it (``collab.Choice.act``: raises ValueError for a bad body; ``POST /api/collab``). None: the route answers 404.
"""
    icon_root = Path(icon_dir) if icon_dir is not None else ICON_DIR
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.host_names = set(LOCAL_NAMES)
    app.state.port = None  # any until serve_hosts() sets the listening port
    app.add_middleware(_HostCheck, state=app.state)
    app.mount("/static", _Static(directory=str(WEB_DIR)), name="static")

    def apply_plan(comps: list[str]) -> list[str]:
        """Save a plan list (pins, plus at most one "lock:<id>") and have the state built again: what POST
        /api/plan and the strip's actions both do."""
        saved = plan.set(comps, valid_ids=valid_comp_ids())
        if on_plan_change is not None:
            on_plan_change()
        return saved

    strip = StripControls(lambda: hub.snapshot()[1], plan, apply_plan)
    app.state.strip = strip
    themes = theme_store or ThemeStore()
    feed = _Feed(hub, strip, themes)  # what /api/state and /api/events send: the hub's state, plus strip_ui while collapsed

    def strip_disabled() -> bool:
        return set_mode is not None and not hub.snapshot()[1].get("live_enabled")

    mode_lock = threading.Lock()

    def switch_mode(enabled: bool) -> dict[str, Any]:
        assert set_mode is not None
        # A strip click can trigger a republish. Reset outside the session lock and serialize
        # requests from different windows so one session cannot reset the next one's strip.
        with mode_lock:
            if enabled and strip_disabled():
                strip.reset()
            try:
                return set_mode(enabled)
            finally:
                if not enabled:
                    strip.reset()

    async def own_json(request: Request) -> tuple[dict[str, Any], JSONResponse | None]:
        """A POST's JSON object when it comes from the panel's own origin: (body, None), else ({}, the refusal)."""
        if not same_origin(request.headers.get("origin"), request.headers.get("host"), request.url.scheme):
            return {}, JSONResponse({"error": "来源不匹配"}, status_code=403)
        try:
            body = json.loads((await request.body()).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}, JSONResponse({"error": "请求体不是 JSON"}, status_code=400)
        if not isinstance(body, dict):
            return {}, JSONResponse({"error": "请求体必须是对象"}, status_code=400)
        return body, None

    @app.exception_handler(RequestValidationError)
    async def bad_body(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"error": "请求不合法：请求体不是 JSON，或缺少参数"}, status_code=400)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/strip")
    def strip_page() -> Any:
        """The strip's page (cloudpeak.stripwin opens it in the always-on-top strip window); 404 without it."""
        if strip_disabled():
            return JSONResponse({"error": "未开启实时辅助"}, status_code=409)
        page = WEB_DIR / "strip.html"
        if not page.is_file():
            return JSONResponse({"error": "没有游戏条页面（cloudpeak/web/strip.html）"}, status_code=404)
        return FileResponse(page, headers={"Cache-Control": "no-cache", "X-Cloudpeak-Mode": "live" if set_mode else "demo"})

    @app.get("/api/state")
    def api_state() -> JSONResponse:
        version, state = feed.snapshot()
        return JSONResponse({"version": version, "state": state, "api": API})

    def local_peer(request: Request) -> bool:
        try:
            peer = ipaddress.ip_address(request.client.host if request.client else "")
            return (getattr(peer, "ipv4_mapped", None) or peer).is_loopback
        except ValueError:
            return False

    @app.post("/api/data/refresh")
    async def api_refresh(request: Request) -> JSONResponse:
        _, bad = await own_json(request)
        if bad is not None:
            return bad
        if not local_peer(request) or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "只允许在本机刷新公开资料"}, status_code=403)
        if refresh_data is None:
            return JSONResponse({"error": "此面板不支持在线更新"}, status_code=404)
        try:
            result = await asyncio.to_thread(refresh_data)
        except RuntimeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        return JSONResponse(result)

    @app.post("/api/mode")
    async def api_mode(request: Request) -> JSONResponse:
        """Only the loopback peer may switch modes. Both launchers disable proxy headers."""
        body, bad = await own_json(request)
        if bad is not None:
            return bad
        if set_mode is None:
            return JSONResponse({"error": "此面板不支持切换模式"}, status_code=404)
        if not local_peer(request) or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "请在运行面板的电脑上切换模式"}, status_code=403)
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            return JSONResponse({"error": "enabled 必须是布尔值"}, status_code=400)
        try:
            result = await asyncio.to_thread(switch_mode, enabled)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        except RuntimeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        return JSONResponse(result)

    @app.get("/api/events")
    async def api_events(request: Request) -> StreamingResponse:
        return StreamingResponse(
            event_stream(feed, request.is_disconnected),
            media_type="text/event-stream; charset=utf-8",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/sheets")
    def api_sheets() -> JSONResponse:
        return JSONResponse(get_sheets_payload())

    @app.get("/api/plan")
    def api_plan_get() -> JSONResponse:
        return JSONResponse({"comps": plan.get()})

    @app.post("/api/plan")
    async def api_plan_post(request: Request) -> JSONResponse:
        if not same_origin(request.headers.get("origin"), request.headers.get("host"), request.url.scheme):
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        try:
            body = json.loads((await request.body()).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return JSONResponse({"error": "请求体不是 JSON"}, status_code=400)
        comps = body.get("comps") if isinstance(body, dict) else None
        if not isinstance(comps, list) or len(comps) > MAX_PLAN or not all(isinstance(c, str) for c in comps):
            return JSONResponse({"error": f"comps 必须是不超过 {MAX_PLAN} 个字符串的列表"}, status_code=400)
        return JSONResponse({"comps": apply_plan(comps)})

    @app.post("/api/strip/act")
    async def api_strip_act(request: Request) -> JSONResponse:
        """One of the strip's actions (``stripctl.ACTIONS``): {"action": "lock" | "unlock" | "next" | "hide" |
        "show", "key"?: a comp to lock instead of the current target}. Answers what was done: {ok, action, key,
        name, error}, for hide / show also {collapsed, tab}."""
        body, bad = await own_json(request)
        if bad is not None:
            return bad
        if strip_disabled():
            return JSONResponse({"error": "未开启实时辅助"}, status_code=409)
        action, key = body.get("action"), body.get("key")
        if action not in STRIP_ACTIONS:
            return JSONResponse({"error": "action 必须是 " + " / ".join(STRIP_ACTIONS)}, status_code=400)
        if key is not None and not (isinstance(key, str) and COMP_KEY.fullmatch(key)):
            return JSONResponse({"error": "key 不合法"}, status_code=400)
        return JSONResponse(strip.act(action, key))

    @app.get("/api/strip/controls")
    def api_strip_controls_get(request: Request) -> JSONResponse:
        """Where the strip window's page drew its controls last: {collapsed, controls: [{id, rect, key?}], at}."""
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        if strip_disabled():
            return JSONResponse({"error": "未开启实时辅助"}, status_code=409)
        return JSONResponse(strip.reported(), headers={"Cache-Control": "no-store"})

    @app.post("/api/strip/controls")
    async def api_strip_controls(request: Request) -> JSONResponse:
        """The strip window's page says where its controls are: {"controls": [{"id", "rect": [x0, y0, x1, y1] as
        fractions of its window, "key"?}]} (the page gets no clicks there, see stripctl)."""
        body, bad = await own_json(request)
        if bad is not None:
            return bad
        if strip_disabled():
            return JSONResponse({"error": "未开启实时辅助"}, status_code=409)
        controls = clean_controls(body.get("controls"))
        if controls is None:
            return JSONResponse({"error": "controls 不合法"}, status_code=400)
        strip.report(controls)
        return JSONResponse({"ok": True, "controls": len(controls)})

    @app.post("/api/strip/click")
    async def api_strip_click(request: Request) -> JSONResponse:
        """A click on the strip window (sent by the window itself, cloudpeak.stripwin): {"x", "y"} as fractions
        of the page (the window's whole client area, also while only its tab shows). The control under the point
        is done: {control, rect, ok, ...} (``StripControls.click``); control null = the point is on none."""
        body, bad = await own_json(request)
        if bad is not None:
            return bad
        if strip_disabled():
            return JSONResponse({"error": "未开启实时辅助"}, status_code=409)
        x, y = body.get("x"), body.get("y")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in (x, y)):
            return JSONResponse({"error": "x、y 必须是 0–1 的数"}, status_code=400)
        return JSONResponse(strip.click(float(x), float(y)))

    @app.get("/review")
    def review_page() -> FileResponse:
        return FileResponse(WEB_DIR / "review.html", headers={"Cache-Control": "no-cache"})

    # Whether the review page offers the AI coach: only when /api/coach answers. Off, the page draws this line instead
    # of the coach's box and its buttons (the packaged app does not carry the coach: its player could do nothing there)
    coach_off = None if coach_ask is not None else for_player("AI 教练未启用（config.yaml 的 coach.enabled）", "安装版不带 AI 教练")

    @app.get("/api/review")
    def api_review() -> JSONResponse:
        if get_review is None:
            return JSONResponse({"games": [], "overall": {}, "coach_off": coach_off})
        try:
            return JSONResponse({**get_review(), "coach_off": coach_off})
        except Exception as exc:  # the page shows this instead of staying blank
            return JSONResponse({"error": f"复盘数据生成失败：{type(exc).__name__}: {exc}"[:300]}, status_code=500)

    @app.post("/api/review/mark")
    async def api_review_mark(request: Request) -> JSONResponse:
        if mark_review is None:
            return JSONResponse({"error": "未启用"}, status_code=404)
        if not same_origin(request.headers.get("origin"), request.headers.get("host"), request.url.scheme):
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        try:
            body = json.loads((await request.body()).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return JSONResponse({"error": "请求体不是 JSON"}, status_code=400)
        key = body.get("key") if isinstance(body, dict) else None
        verdict = body.get("verdict") if isinstance(body, dict) else None
        if not isinstance(key, str) or not key or len(key) > 40 or verdict not in ("advice", "me", "unclear", None):
            return JSONResponse({"error": "key 或 verdict 不合法"}, status_code=400)
        mark_review(key, verdict)
        return JSONResponse({"ok": True})

    @app.post("/api/augment_pick")
    async def api_augment_pick(request: Request) -> JSONResponse:
        if augment_pick is None:
            return JSONResponse({"error": "未启用"}, status_code=404)
        if not same_origin(request.headers.get("origin"), request.headers.get("host"), request.url.scheme):
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        try:
            body = json.loads((await request.body()).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return JSONResponse({"error": "请求体不是 JSON"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "请求体必须是对象"}, status_code=400)
        aid, offer_id, slot = body.get("augment_id"), body.get("offer_id"), body.get("slot")
        if not isinstance(aid, str) or not aid.strip() or len(aid) > 120:
            return JSONResponse({"error": "augment_id 不合法"}, status_code=400)
        if offer_id is not None and (isinstance(offer_id, bool) or not isinstance(offer_id, int)):
            return JSONResponse({"error": "offer_id 必须是整数"}, status_code=400)
        if slot is not None and (isinstance(slot, bool) or not isinstance(slot, int) or not 0 <= slot < 10):
            return JSONResponse({"error": "slot 必须是 0–9 的整数"}, status_code=400)
        try:
            pick = augment_pick(aid.strip(), offer_id, slot)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        return JSONResponse({"ok": True, "pick": pick})

    @app.post("/api/coach")
    def api_coach(request: Request, body: Any = Body(None)) -> JSONResponse:
        """A plain def: FastAPI runs it in its thread pool (a call takes ~10 s)."""
        if coach_ask is None:
            # the packaged app does not carry the coach (cloudpeak.desktop.app_config): no setting turns it on there
            return JSONResponse({"error": for_player("AI 教练未启用（config.yaml 的 coach.enabled）", "AI 教练未启用：安装版不带 AI 教练")},
                                status_code=404)
        if not same_origin(request.headers.get("origin"), request.headers.get("host"), request.url.scheme):
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        try:
            size = int(request.headers.get("content-length") or 0)
        except ValueError:
            size = 0
        if size > COACH_MAX_BYTES:
            return JSONResponse({"error": "请求太大"}, status_code=413)
        if not isinstance(body, dict):
            return JSONResponse({"error": "请求体必须是对象"}, status_code=400)
        gid, question, history = body.get("game_id"), body.get("question"), body.get("history") or []
        if isinstance(gid, bool) or not isinstance(gid, (int, str)) or not str(gid).isdigit() or len(str(gid)) > 20:
            return JSONResponse({"error": "game_id 不合法"}, status_code=400)
        if not isinstance(question, str) or not question.strip():
            return JSONResponse({"error": "问题是空的"}, status_code=400)
        if len(question) > COACH_MAX_QUESTION:
            return JSONResponse({"error": f"问题不能超过 {COACH_MAX_QUESTION} 字"}, status_code=400)
        if not isinstance(history, list) or len(history) > COACH_MAX_TURNS:
            return JSONResponse({"error": f"history 最多 {COACH_MAX_TURNS} 轮"}, status_code=400)
        turns: list[tuple[str, str]] = []
        for turn in history:
            if (not isinstance(turn, (list, tuple)) or len(turn) != 2 or not all(isinstance(x, str) for x in turn)
                    or len(turn[0]) > COACH_MAX_QUESTION or len(turn[1]) > COACH_MAX_ANSWER):
                return JSONResponse({"error": "history 的每一轮必须是 [问, 答] 两个字符串，且不超长"}, status_code=400)
            turns.append((turn[0], turn[1]))
        from .coach import CoachError

        try:
            res = coach_ask(str(gid), question.strip(), turns)
        except CoachError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return JSONResponse(res)

    @app.get("/api/frame")
    def api_frame(path: str, request: Request) -> Any:
        """Serve a saved screenshot, only from inside the frames directory."""
        if frames_dir is None:
            return JSONResponse({"error": "未启用"}, status_code=404)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        root = frames_dir.resolve()
        if not _inside_as_text(path, root):  # before any file-system call: resolving a UNC path connects to its host
            return JSONResponse({"error": "不允许"}, status_code=404)
        target = Path(path).resolve()
        if root not in target.parents or target.suffix.lower() != ".jpg" or not target.is_file():
            return JSONResponse({"error": "不允许"}, status_code=404)
        return FileResponse(target)

    @app.get("/api/icon/{kind}/{icon_id}")
    def api_icon(kind: str, icon_id: str, request: Request) -> Any:
        """A cached icon by set-data id (``icons sync`` fills the cache): ``kind`` is one of
        ``ICON_KINDS``. Not cached: a neutral placeholder tile (200, ``X-Icon-Missing: 1``, not cached
        by the browser, so the real icon shows once synced). The path is built only from a whitelisted
        kind and an id without dots or slashes, then checked to sit in that kind's folder. An augment asked for
        with ``?tier=silver|gold|prismatic`` comes in that tier's colours as the game draws it (augicon.py; any
        other value: a neutral grey), the cached file itself untouched."""
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        if kind not in ICON_KINDS or not ICON_ID.fullmatch(icon_id):
            return JSONResponse({"error": "不允许"}, status_code=404)
        folder = (icon_root / kind).resolve()
        target = (folder / f"{icon_id}.png").resolve()
        if target.parent != folder or not target.is_file():
            return Response(NO_ICON_SVG, media_type="image/svg+xml",
                            headers={"Cache-Control": "no-store", "X-Icon-Missing": "1"})
        st = target.stat()
        # an augment with ?tier=: its icon in that tier's colours (augicon.py: the cached texture is a packed mask the
        # game colours itself), else the file as cached
        tier = augicon.tier_of(request.query_params.get("tier")) if kind == "augments" and "tier" in request.query_params else None
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}' + (f"-{tier}-{augicon.VERSION}" if tier else "") + '"'
        headers = {"Cache-Control": f"public, max-age={ICON_MAX_AGE}", "ETag": etag}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        if tier:
            return Response(augicon.tinted_file(target, tier), media_type="image/png", headers=headers)
        return FileResponse(target, media_type="image/png", headers=headers)

    @app.get("/api/icons")
    def api_icons(request: Request) -> JSONResponse:
        """The ids each icon kind has cached ({kind: [id]}): the panel draws a portrait / icon only for
        these and the name text for the rest."""
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        return JSONResponse(cached_icons(icon_root), headers={"Cache-Control": "no-cache"})

    @app.post("/api/theme")
    async def api_theme(request: Request) -> JSONResponse:
        """The nav's theme switch: ``{theme: auto | light | dark}``; every window gets it with the next state
        (``state.ui_theme``)."""
        body, refused = await own_json(request)
        if refused is not None:
            return refused
        try:
            theme = themes.set(str(body.get("theme")))
        except ValueError:
            return JSONResponse({"error": "theme 只能是 auto / light / dark"}, status_code=400)
        return JSONResponse({"theme": theme})

    @app.get("/api/compcard")
    def api_compcard(key: str, request: Request) -> JSONResponse:
        """One comp's card (``compcard.comp_card``) by candidate key or id; 404 when no source has it."""
        if comp_card is None:
            return JSONResponse({"error": "未启用"}, status_code=404)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        if not COMP_KEY.fullmatch(key or ""):
            return JSONResponse({"error": "key 不合法"}, status_code=400)
        try:
            card = comp_card(key)
        except Exception as exc:  # the panel shows this in the card's place
            return JSONResponse({"error": f"阵容卡生成失败：{type(exc).__name__}: {exc}"[:300]}, status_code=500)
        if card is None:
            return JSONResponse({"error": "没有这套阵容（Blitz / MetaTFT / TFT Academy 里都找不到）"}, status_code=404)
        return JSONResponse(card, headers={"Cache-Control": "no-cache"})

    @app.post("/api/layout")
    async def api_layout(request: Request) -> JSONResponse:
        """The player's own board of a comp (layouts.py; Ray 2026-12-07: 一图流上的弈子我要可以自己挪动位置): {"key": the
        card's key, "spots": {unit id: [row, col]}} saves it - every unit on the card's board, each on a hex of its own (a
        move or a swap, nothing added or taken off); {"key", "reset": true} drops it (恢复推荐站位). Answers {ok, key,
        card}: the comp's card as every board now shows it."""
        if layout_store is None or comp_card is None:
            return JSONResponse({"error": "未启用"}, status_code=404)
        body, bad = await own_json(request)
        if bad is not None:
            return bad
        key = body.get("key")
        if not isinstance(key, str) or not COMP_KEY.fullmatch(key):
            return JSONResponse({"error": "key 不合法"}, status_code=400)
        from .layouts import clean_spots, placed_ids

        try:
            card = comp_card(key)
        except Exception as exc:
            return JSONResponse({"error": f"阵容卡生成失败：{type(exc).__name__}: {exc}"[:300]}, status_code=500)
        if card is None:
            return JSONResponse({"error": "没有这套阵容"}, status_code=404)
        own = str(card.get("key") or key)  # a MetaTFT comp shown as its Blitz copy: saved under the board's own key
        if body.get("reset") is True:
            layout_store.reset(own)
        else:
            spots = clean_spots(body.get("spots"))
            if spots is None or set(spots) != placed_ids(card):
                return JSONResponse({"error": "站位不合法：只能在棋盘里移动或交换这套阵容的弈子"}, status_code=400)
            layout_store.save(own, spots)
        return JSONResponse({"ok": True, "key": own, "card": comp_card(key)}, headers={"Cache-Control": "no-cache"})

    @app.get("/api/collab")
    def api_collab_list(request: Request) -> JSONResponse:
        """Every 合奏 group with op.gg's numbers and the picker's units (collab.list_payload)."""
        if collab_list is None:
            return JSONResponse({"error": "未启用"}, status_code=404)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        return JSONResponse(collab_list(), headers={"Cache-Control": "no-cache"})

    @app.post("/api/collab")
    async def api_collab(request: Request) -> JSONResponse:
        """This game's 合奏 group (Ray 2026-12-07): {"units": [the 合奏 units seen]} narrows the groups (one left is chosen),
        {"group": n} chooses one, {"clear": true} clears. Answers {ok, collab: the choice (seen, chosen, auto, candidates, key)}."""
        if collab_act is None:
            return JSONResponse({"error": "未启用"}, status_code=404)
        body, bad = await own_json(request)
        if bad is not None:
            return bad
        try:
            view = collab_act(body)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse({"ok": True, "collab": view})

    @app.get("/api/home")
    def api_home(request: Request) -> JSONResponse:
        """The home page's data (the full view out of a game): comps by the stats, item fits, augments."""
        if home_data is None:
            return JSONResponse({"error": "未启用"}, status_code=404)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "来源不匹配"}, status_code=403)
        try:
            data = home_data()
        except Exception as exc:  # the page shows this in the sections' place
            return JSONResponse({"error": f"首页数据生成失败：{type(exc).__name__}: {exc}"[:300]}, status_code=500)
        return JSONResponse(data, headers={"Cache-Control": "no-cache"})

    return app


def cached_icons(icon_root: Path) -> dict[str, list[str]]:
    """{kind: sorted ids of the cached ``<id>.png`` files} for every ``ICON_KINDS`` folder (missing: [])."""
    out: dict[str, list[str]] = {}
    for kind in ICON_KINDS:
        folder = Path(icon_root) / kind
        try:
            names = os.listdir(folder)
        except OSError:
            names = []
        out[kind] = sorted(n[:-4] for n in names if n.endswith(".png") and ICON_ID.fullmatch(n[:-4]))
    return out

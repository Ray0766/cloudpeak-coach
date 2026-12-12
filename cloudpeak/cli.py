"""Command line entry point:  python -m cloudpeak <command>

  setup      first run: everything below that downloads, in one go with progress (cloudpeak.bootstrap)
  sync       download the static set data (names, descriptions) for the configured set
  sheets     import | init | check the pre-game sheets
  blitz      download Blitz's comp guides (level stages, rolling gold, win conditions)
  collab     download op.gg's 合奏 (Collab) groups and their numbers (cloudpeak.collab)
  icons      sync: download the item / augment icons the screen readers compare with, and champion portraits
  live       run the panel, with game observation off until enabled on this machine
  app        the desktop app the installer carries (cloudpeak.desktop): a tray icon, the first run's fetch on a page,
             then what live runs, on app.port; no console output (logs/app.log when there is no console)
  strip      open | close the strip window by hand
  demo       run the panel on real local data without capture (--dump FILE: write the states)
  autostart  install | remove | status: start `live --no-browser` at Windows login
  shortcut   install | remove | status: a 云巅教练（源代码） shortcut on the desktop (--start-menu: in the Start menu) that opens
             `app` from this checkout without a console (cloudpeak.shortcut)
  games      record and list games;  stats  the local stats store, item gains per unit
  replay     run the detector on saved screenshots
  replaygame replay recorded games through the panel, write by write: target switches, the target against the
             final board, the score gap, the items list's first row (cloudpeak.replaygame)
  snap       save one screenshot of the game window
  doctor     check the environment
"""

from __future__ import annotations

import argparse
import sqlite3
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from .config import apply_weights, load_config, plan_path, setdata_path, sheets_dir
from .models import AugmentMatch, Offer, SetData, Sheets

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


def _say(msg: str = "") -> None:
    print(msg, flush=True)


def _fail(msg: str, code: int = 1) -> "NoReturn":  # type: ignore[name-defined]
    print(msg, file=sys.stderr, flush=True)
    raise SystemExit(code)


def _set_key(args: argparse.Namespace, cfg: dict[str, Any]) -> str:
    return str(getattr(args, "set", None) or cfg["set"]["key"])


def _require_setdata(set_key: str) -> SetData:
    from .setdata import load_setdata

    data = load_setdata(set_key)
    if data is None:
        _fail(f"没有第 {set_key} 赛季的静态数据（{setdata_path(set_key)}）。第一次用先运行 setup.bat"
              f"（或 python -m cloudpeak setup --set {set_key}：静态数据、榜单、阵容统计和图标一次取齐）")
    return data


class SheetsCache:
    """Sheets that reload themselves when the YAML files change on disk."""

    def __init__(self, set_key: str, check_every: float = 2.0) -> None:
        self.set_key = set_key
        self.check_every = check_every
        self._lock = threading.Lock()
        self._sheets = Sheets(set_key=set_key)
        self._stamp: tuple[float, ...] | None = None
        self._checked = 0.0
        self.error: str | None = None
        self.get()

    def _mtimes(self) -> tuple[float, ...]:
        from .sheets import sheet_files

        out = []
        for path in sheet_files(self.set_key):  # the hand-kept files and the imported lists
            try:
                out.append(path.stat().st_mtime)
            except OSError:
                out.append(0.0)
        return tuple(out)

    def get(self) -> Sheets:
        from .sheets import load_sheets

        with self._lock:
            now = time.monotonic()
            if self._stamp is not None and now - self._checked < self.check_every:
                return self._sheets
            self._checked = now
            stamp = self._mtimes()
            if stamp == self._stamp:
                return self._sheets
            self._stamp = stamp
            try:
                self._sheets = load_sheets(self.set_key)
                self.error = None
            except Exception as exc:  # keep serving the last good sheets
                self.error = str(exc)
                print(f"[sheets] 读取失败，沿用上一版：{exc}", file=sys.stderr, flush=True)
            return self._sheets


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def _server_addr(cfg: dict[str, Any], args: argparse.Namespace) -> tuple[str, int]:
    return getattr(args, "host", None) or cfg["server"]["host"], int(getattr(args, "port", None) or cfg["server"]["port"])


def _serve(app, cfg: dict[str, Any], args: argparse.Namespace) -> None:
    import uvicorn

    host, port = _server_addr(cfg, args)
    if not _port_free(host, port):
        _fail(f"端口 {host}:{port} 已被占用（面板可能已经在运行）。可用 --port 换一个。")
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{shown}:{port}/"
    _say(f"面板地址：{url}    （Ctrl+C 退出）")
    if cfg["server"].get("open_browser", True) and not getattr(args, "no_browser", False):
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    from .server import serve_hosts

    serve_hosts(app, host, port)  # requests for another Host name (DNS rebinding) are refused
    uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=False)


# --------------------------------------------------------------------- sync


def cmd_sync(args: argparse.Namespace) -> None:
    from .setdata import save_setdata, sync_setdata

    cfg = load_config()
    set_key = _set_key(args, cfg)
    channel = args.channel or cfg["set"]["channel"]
    _say(f"同步第 {set_key} 赛季静态数据（来源通道：{channel}）…")
    data = sync_setdata(set_key, channel=channel, locales=tuple(cfg["set"]["locales"]), log=_say)
    path = save_setdata(data)
    _say(
        f"完成：{len(data.augments)} 个海克斯，{len(data.champions)} 个棋子（可进商店 {len(data.shop_champions())}），"
        f"{len(data.traits)} 个羁绊，{len(data.items)} 件装备，{len(data.encounters)} 个遭遇事件，"
        f"{len(data.armory_items)} 件军械库物品 -> {path}"
    )


# ------------------------------------------------------------------- sheets


def cmd_sheets(args: argparse.Namespace) -> None:
    from .sheets import load_sheets, merge_sheets, read_sheets, save_sheets, skeleton_sheets, validate_sheets

    cfg = load_config()
    set_key = _set_key(args, cfg)
    setdata = _require_setdata(set_key)
    if args.action == "import":
        from .importers import import_academy, mark_checked
        from .setdata import SyncError

        _say(f"导入第 {set_key} 赛季的专家梯度榜（赛前静态资料；手写的笔记 {sheets_dir(set_key)} 不会被改写）…")
        try:
            res = import_academy(setdata, log=_say)
        except (SyncError, ValueError) as exc:  # the download, or hand-kept sheets that do not parse
            _fail(f"导入失败：{exc}")
        mark_checked(set_key, res)  # the live loop's periodic refresh starts counting from now
        merged = res["sheets"]
        if res["changed"]:
            _say(
                f"已写入 {res['path']}：海克斯笔记 {len(merged.augment_notes)} 条（已评级 {res['rated']}，"
                f"带分阶段评级 {res['staged']}），阵容 {res['comps']} 套"
                + (f"；旧版备份在 {res['backup']}" if res["backup"] else "")
            )
        else:
            _say(f"榜单和上次导入的相比没有变化（TFT Academy 更新于 {res['academy_updated'] or '未知'}），未改写文件")
        problems = validate_sheets(merged, setdata)
        if problems:
            _say(f"校验发现 {len(problems)} 个问题（不影响使用）：")
            for p in problems[:15]:
                _say("  - " + p)
        return
    if args.action == "init":
        skeleton = skeleton_sheets(setdata)
        # the hand-kept files only (not the imported lists); the skeleton only fills gaps: everything already there wins
        merged = merge_sheets(skeleton, read_sheets(set_key, sheets_dir(set_key)))
        if not merged.meta.get("status"):
            merged.meta.update(skeleton.meta)
        save_sheets(merged)
        _say(f"已写入 {sheets_dir(set_key)}：{len(merged.augment_notes)} 条海克斯笔记，{len(merged.comps)} 套阵容")
        return
    current = load_sheets(set_key)
    problems = validate_sheets(current, setdata)
    rated = sum(1 for n in current.augment_notes.values() if n.rating != "?")
    _say(f"第 {set_key} 赛季：{len(current.augment_notes)} 条海克斯笔记（已评级 {rated}），{len(current.comps)} 套阵容")
    if problems:
        _say(f"发现 {len(problems)} 个问题：")
        for p in problems:
            _say("  - " + p)
        raise SystemExit(2)
    _say("校验通过")


# --------------------------------------------------------------------- live


def comp_ids_for_plan(sheets: Sheets, bundle: dict[str, Any] | None, blitz: dict[str, Any] | None) -> set[str]:
    """Ids the plan may pin: TFT Academy comps (id, or "academy:<id>" as the in-game search and the offer cards' 搭配
    name them), Blitz comps (id or slug), MetaTFT comps and the comps block's candidate keys ("blitz:<id>",
    "metatft:<id>")."""
    ids = {c.id for c in sheets.comps} | {f"academy:{c.id}" for c in sheets.comps}  # the in-game search locks by key
    for c in (blitz or {}).get("comps") or []:
        if isinstance(c, dict) and c.get("id"):
            ids |= {str(c["id"]), f"blitz:{c['id']}"} | ({str(c["slug"])} if c.get("slug") else set())
    for c in (bundle or {}).get("comps") or []:
        if isinstance(c, dict) and c.get("id") is not None:
            ids |= {str(c["id"]), f"metatft:{c['id']}"}
    return ids


def _coach_ask(cfg: dict[str, Any], setdata: SetData, alias: dict[str, str]):
    """``coach_ask(game_id, question, history)`` for the server, or None when ``coach.enabled`` is off.

    The game's context is built for every question (~6 ms): the player's marks on the review page,
    and a later record of the game (its placement), change it. Unchanged files give the same bytes,
    so the API's prompt cache still hits."""
    coach_cfg = cfg.get("coach") or {}
    if not coach_cfg.get("enabled", True):
        return None

    def ask(game_id: str, question: str, history: list[tuple[str, str]]) -> dict[str, Any]:
        from .coach import EFFORT, MODEL, ask as coach_ask, context_for_game

        ctx = context_for_game(game_id, setdata, alias=alias)  # CoachError for an unknown game
        return coach_ask(question, ctx, history=history, model=str(coach_cfg.get("model") or MODEL),
                         effort=str(coach_cfg.get("effort") or EFFORT))

    return ask


def _build_app(cfg: dict[str, Any], set_key: str, setdata: SetData, hub, plan, cache: SheetsCache, on_plan_change,
               get_bundles=None, augment_pick=None, anonymize: bool = False, get_collab=None, collab_act=None, set_mode=None, refresh_data=None,
               get_rank=None):
    """The web app. ``get_bundles() -> (MetaTFT bundle, Blitz bundle)``: the ones the panel uses (the
    plan accepts their comp ids, the review page compares with them); ``augment_pick``: see server.
    ``anonymize`` (the demo): the review page with synthetic player names and game ids, no screenshots.
    ``get_collab()``: the 合奏 groups the panel goes by (``collab.group_list``; default: what is on disk); ``collab_act(body)``:
    a 合奏 pick from the panel (``collab.Choice.act`` and the state built again; None: ``POST /api/collab`` answers 404)."""
    from .config import LOGS_DIR
    from .pages import PagesData
    from .pages_api import register_pages
    from .review import load_review, save_mark
    from .config import DATA_DIR
    from .layouts import LayoutStore, default_path as layouts_path, use as use_layouts
    from .server import ThemeStore, create_app
    from .state import sheets_payload
    from .stats import DB_PATH, unit_alias_map

    from . import datatft

    if get_rank is None:
        # Read-only replay/test sessions have no background scheduler.
        rank_cache = datatft.load_rank(setdata)
        get_rank = lambda: rank_cache  # noqa: E731
    locales = tuple(cfg["set"]["locales"])
    alias = unit_alias_map(setdata)
    if get_bundles is None:
        from .extstats import load_bundle
        from .tanks import applied

        get_bundles = lambda: applied(load_bundle(set_key), None, setdata)  # noqa: E731  # main tanks by their statistics (tanks.py)
    if get_collab is None:
        from .collab import current

        get_collab = lambda: current(set_key)  # noqa: E731

    # the whole review: decision points, every write's lobby, final boards, ledgers, me vs the field
    get_review = lambda: load_review(setdata, alias=alias, bundle=get_bundles()[0], db_path=DB_PATH)  # noqa: E731
    coach_ask = _coach_ask(cfg, setdata, alias)
    frames_dir: Path | None = LOGS_DIR / "frames"
    if anonymize:
        from .demo import ReviewAnonymizer

        anon, real_review = ReviewAnonymizer(), get_review
        get_review = lambda: anon.review(real_review())  # noqa: E731
        coach_ask = anon.coach(coach_ask) if coach_ask is not None else None
        frames_dir = None  # a round frame shows the lobby's real names
    names: dict[str, Any] = {}  # the candidates of the bundles in use (for the Blitz copy of a MetaTFT comp), the bundle objects themselves
    # the comps' boards as the player moved them (layouts.py): every card built from here on (panel.card_for) uses them
    layouts = LayoutStore(layouts_path(), set_key)
    use_layouts(layouts)

    def comp_card(key: str) -> dict[str, Any] | None:  # any comp's card, from the bundles the panel uses, as the target block shows it
        from .augments import load_comp_guides
        from .comps import Lookup, candidates
        from .compcard import load_blitz_raw
        from .extstats import queue_for
        from .panel import PanelInput, card_for

        bundle, blitz = get_bundles()
        guides = load_comp_guides(queue=queue_for(setdata.channel)) if bundle is not None else None
        src = names.get("src")  # the objects, by identity (an id can be reused once its object is freed)
        if src is None or src[0] is not bundle or src[1] is not blitz:  # candidates' names do not depend on the guides
            names.update(src=(bundle, blitz), cands=candidates(bundle, blitz, Lookup(setdata)))
        inp = PanelInput(setdata=setdata, sheets=cache.get(), bundle=bundle, blitz=blitz, blitz_raw=load_blitz_raw(set_key), comp_guides=guides,
                         collab_groups=get_collab())
        from .featured import featured_card
        from .variants import variant_card
        if key.startswith("datatft:"):
            from .trendcard import trend_card

            return trend_card(inp, get_rank(), key)
        if key.startswith("featured:"):
            return featured_card(inp, key)
        # Only the data catalog exposes every independent MetaTFT board. In a game the
        # coach's selected Blitz counterpart and its board must stay identical.
        if hub.snapshot()[1].get("live_enabled") is False:
            return variant_card(inp, key, names["cands"])
        return card_for(inp, key, names["cands"])

    def collab_list() -> dict[str, Any]:  # GET /api/collab: every 合奏 group with its numbers, the picker's units
        from .collab import list_payload
        from .comps import Lookup

        return list_payload(get_collab(), Lookup(setdata))

    home_memo: dict[str, Any] = {}

    def home_data() -> dict[str, Any]:  # the home page's data, built again when a bundle or the sheets change
        from .home import home_payload

        bundle, blitz = get_bundles()
        sheets = cache.get()
        # the objects themselves, compared by identity: an id alone can be reused by a new object once the old
        # one is freed (two bundle refreshes between two requests would answer the old bundle's page)
        from .groupdata import group_rows
        from .featured import featured_rows
        from .variants import variant_rows

        src = home_memo.get("src")
        groups = get_collab()
        rank = get_rank()
        current = (bundle, blitz, sheets, groups, rank)
        if src is None or any(a is not b for a, b in zip(src, current)):
            data = home_payload(setdata, sheets, bundle, blitz)
            data["featured"] = featured_rows(setdata)
            data["variants"] = variant_rows(setdata, bundle, blitz, data["comps"])
            data["groups"] = group_rows(setdata, bundle, groups)
            data["fetched_at"]["opgg"] = (groups or {}).get("fetched_at")
            data["meta_patch"] = (bundle or {}).get("unit_patch")
            data["opgg_patch"] = (groups or {}).get("patch")
            data["refreshable"] = refresh_data is not None
            data["rank_available"] = datatft.supported(setdata)
            data["trends"] = []
            if rank:
                from .trendcard import trend_rows

                data["trends"] = trend_rows(setdata, rank)
                data["fetched_at"]["datatft"] = rank["fetched_at"]
                data["rank"] = datatft.metadata(rank, setdata.patch, data["meta_patch"], data["opgg_patch"])
            home_memo.update(src=current, data=data)
        return home_memo["data"]

    def allowed_pins():
        from .featured import featured_rows

        pins = comp_ids_for_plan(cache.get(), *get_bundles()) | {row["key"] for row in featured_rows(setdata)}
        return pins | {f"datatft:{c['id']}" for c in (get_rank() or {}).get("rows", [])}

    app = create_app(
        hub=hub,
        plan=plan,
        get_sheets_payload=lambda: sheets_payload(setdata, cache.get(), locales),
        valid_comp_ids=allowed_pins,
        on_plan_change=on_plan_change,
        get_review=get_review,
        mark_review=lambda key, verdict: save_mark(key, verdict),
        frames_dir=frames_dir,
        augment_pick=augment_pick,
        coach_ask=coach_ask,
        comp_card=comp_card,
        home_data=home_data,
        theme_store=ThemeStore(DATA_DIR / "ui.json"),
        layout_store=layouts,
        collab_list=collab_list,
        collab_act=collab_act,
        set_mode=set_mode, refresh_data=refresh_data,
    )
    register_pages(app, PagesData(setdata, get_bundles, cache.get))  # the content pages (cloudpeak/pages_api.py)
    return app


def _weights(cfg: dict[str, Any]) -> None:
    """config.yaml's score weights onto their modules (config.apply_weights); says what it could not use."""
    skipped = apply_weights(cfg)
    if skipped:
        _say("config.yaml 的 weights 里这些没有用上（名字不认识或不是数字）：" + "、".join(skipped))


def cmd_live(args: argparse.Namespace) -> None:
    cfg = load_config()
    _weights(cfg)
    set_key = _set_key(args, cfg)
    setdata = _require_setdata(set_key)
    session, app = make_live(cfg, set_key, setdata, *_server_addr(cfg, args))
    session.start()
    try:
        _serve(app, cfg, args)
    finally:
        session.stop()


def icons_missing(icon_dir: Path) -> str | None:
    """What ``live`` (and the packaged app, in its log) says when the icon cache is missing or has no portraits, as the
    run it is in can fetch them: the command from source, the tray's 重新取数据 in the app (config.for_player)."""
    from .config import APP_REFETCH, for_player

    if not (icon_dir / "index.json").exists():
        return "没有图标缓存：装备栏和已选海克斯认不出。" + for_player("运行一次 python -m cloudpeak icons sync（约 20 MB）", APP_REFETCH)
    if not any((icon_dir / "champions").glob("*.png")):
        return "没有英雄头像缓存：面板上的英雄只显示名字。" + for_player("运行一次 python -m cloudpeak icons sync（已有的图标不重下，头像约 2.5 MB）",
                                                                     APP_REFETCH)
    return None


def make_live(cfg: dict[str, Any], set_key: str, setdata: SetData, host: str, port: int, say=_say) -> tuple[Any, Any]:
    """Build the data panel shared by the CLI and desktop. Each run starts with observation off."""
    from .hub import Hub
    from .plan import PlanStore
    from .server import ICON_DIR
    from .session import PanelSession

    cache = SheetsCache(set_key)
    sheets = cache.get()
    rated = sum(1 for n in sheets.augment_notes.values() if n.rating != "?")
    say(
        f"第 {set_key} 赛季 {setdata.set_name}（{setdata.patch}）：{len(setdata.augments)} 个海克斯，"
        f"笔记 {len(sheets.augment_notes)} 条（已评级 {rated}），阵容 {len(sheets.comps)} 套"
    )
    missing = icons_missing(ICON_DIR)
    if missing:
        say(missing)
    hub = Hub()
    plan = PlanStore(plan_path(), set_key)

    def make_monitor(feed, public):
        from .live import LiveMonitor

        strip = _strip_for_live(cfg, host, port, say)
        try:
            monitor = LiveMonitor(cfg, feed, setdata, cache.get, plan, strip=strip, public_data=public)
        except Exception:
            if strip is not None:
                strip.shutdown()
            raise
        say(f"时间线日志：{monitor.timeline.path}")
        return monitor

    session = PanelSession(cfg, setdata, hub, plan, cache.get, make_monitor, say)
    app = _build_app(cfg, set_key, setdata, hub, plan, cache, session.republish,
                     get_bundles=lambda: (session.bundle, session.blitz),
                     augment_pick=session.augment_pick, set_mode=session.set_mode, refresh_data=session.refresh_now,
                     get_collab=lambda: session.collab_groups, collab_act=session.collab_act, get_rank=lambda: session.rank_bundle)
    say("已进入纯数据模式，未开启实时辅助。")
    return session, app


def cmd_app(args: argparse.Namespace) -> None:
    """The desktop app from a checkout (cloudpeak.desktop: the packaged program runs the same main)."""
    from .desktop import main as app_main

    flags = {"--quit": args.quit, "--no-view": args.no_view, "--no-tray": args.no_tray, "--selftest": args.selftest,
             "--no-open": args.no_open}
    raise SystemExit(app_main([flag for flag, on in flags.items() if on]))


def _strip_for_live(cfg: dict[str, Any], host: str, port: int, say=_say) -> Any:
    """The strip window's controller for live: only with strip.enabled and advisor.show_live, on Windows."""
    from .stripwin import StripController, strip_settings, strip_url

    settings = strip_settings(cfg)
    if not settings["enabled"] or not (cfg.get("advisor") or {}).get("show_live", True) or sys.platform != "win32":
        return None
    ctl = StripController(strip_url(host, port), settings)
    if not ctl.edge:
        say("没找到 Edge（msedge.exe）：不开游戏条，第二屏面板照常")
        return None
    return ctl


def cmd_strip(args: argparse.Namespace) -> None:
    """open: the strip window against a panel that is already running (live or demo), on the game's
    monitor (the primary one without a game), until Ctrl+C, --seconds or the window is closed;
    close: close a strip that live or another `strip open` opened."""
    import urllib.error
    import urllib.request

    from .stripwin import StripController, close_strip, open_strip, panel_base, strip_settings, strip_url
    from .winutil import find_game_window

    if sys.platform != "win32":
        _fail("游戏条只在 Windows 上有")
    if args.action == "close":
        _say(close_strip())
        return
    cfg = load_config()
    url = strip_url(*_server_addr(cfg, args))
    try:
        with urllib.request.urlopen(url, timeout=3) as resp:
            resp.read(1)
            observe = getattr(resp, "headers", {}).get("X-Cloudpeak-Mode") == "live"
    except urllib.error.HTTPError as exc:
        if exc.code == 409:
            _fail("请先在本机面板开启实时辅助，再打开游戏条")
        _fail(f"{url} 返回 {exc.code}：面板里没有游戏条页面（cloudpeak/web/strip.html）")
    except (urllib.error.URLError, OSError) as exc:
        _fail(f"连不上 {url}（{exc}）：先运行 start-panel.bat（python -m cloudpeak live），或用 --port 指定面板端口")
    if open_strip() is not None:
        _fail("游戏条已经开着（live 在对局中开的，或另一个 strip open）；要关掉用 python -m cloudpeak strip close")
    cap = cfg["capture"]
    game = find_game_window(tuple(cap["window_titles"]), tuple(cap["window_classes"])) if observe else None

    def still_enabled() -> bool:
        # The manual strip is in a separate process. Its parent panel can be stopped or switched off.
        if not observe:
            return True
        try:
            with urllib.request.urlopen(panel_base(url) + "/api/strip/controls", timeout=1) as resp:
                return resp.status == 200
        except OSError:
            return False

    ctl = StripController(url, strip_settings(cfg), on_event=lambda kind, **f: _say(f"[游戏条] {kind} {f}" if f else f"[游戏条] {kind}"))
    if not ctl.edge:
        _fail("没找到 Edge（msedge.exe）")
    ctl.show(game.hwnd if game is not None else None)
    t0 = time.monotonic()
    try:
        while ctl.window is None and ctl.last_error is None and time.monotonic() - t0 < 40:
            time.sleep(0.2)
            if not still_enabled():
                return
        win = ctl.window
        if win is None:
            _fail(f"游戏条没打开：{ctl.last_error or '超时'}")
        _say(f"游戏条已打开：物理像素 {win.target}（{'游戏所在' if game else '主'}显示器）；Ctrl+C 关闭")
        small = ctl.small_text()
        if small is not None:
            _say(f"游戏窗口低于 1080p：游戏条跟着缩小，最小字只有 {small:g} 像素，难以看清；把游戏分辨率调到 1920×1080 或以上")
        while win.alive() and (args.seconds is None or time.monotonic() - t0 < args.seconds) and still_enabled():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        ctl.shutdown()
    _say("游戏条已关闭")


# --------------------------------------------------------------------- demo


# The demo's cycle: (name, what the panel's 演示 chip says, seconds). It starts in a planning round, where the full
# view shows the target's card, the other comps and the shop row and the strip its controls, long enough to try
# 锁定 / 换一套; then the carousel, an augment selection (opened, rerolled, picked: only with a selection in the
# timeline) and the armory (only with a saved frame that shows one). How long each stays is a matter of taste.
DEMO_PHASES = (("planning", "备战", 20.0), ("carousel", "选秀", 6.0), ("offer_open", "三选一", 12.0), ("offer_reroll", "刷新后", 10.0),
               ("offer_closed", "刚选完", 8.0), ("armory", "军械库", 8.0))


def _demo_states(cfg: dict[str, Any], set_key: str, setdata: SetData, cache: SheetsCache, plan, picks) -> Any:
    """``build(phase_index) -> state`` for the demo: every block from real local data (see cloudpeak.demo), in a game
    the player is still in. ``build.phases``: the ``DEMO_PHASES`` this home's data can show; ``build.source``: where
    the game is from ("recorded", "sample": made up from the comp data, None: there is none)."""
    import copy

    from . import demo
    from .advisor import econ_call
    from .blitz import link_metatft, load_blitz
    from .detect import OfferTracker
    from .extstats import load_bundle
    from .panel import Panel, PanelInput, decorate_offer_cards, econ_lobby, econ_plan, refresh_view
    from .perceive import HudState
    from .state import build_state
    from .stats import unit_alias_map

    from .augments import load_comp_guides
    from .compcard import load_blitz_raw
    from .extstats import queue_for
    from .tanks import applied

    locales = tuple(cfg["set"]["locales"])
    alias = unit_alias_map(setdata)
    bundle = load_bundle(set_key)
    blitz = load_blitz(set_key)
    if blitz is not None:
        link_metatft(blitz["comps"], (bundle or {}).get("comps"))
    applied(bundle, blitz, setdata)  # main tanks built by their statistics, as live (tanks.py)
    guides = load_comp_guides(queue=queue_for(setdata.channel)) if bundle is not None else None
    blitz_raw = load_blitz_raw(set_key)
    from .collab import Choice, current as collab_current

    collab_groups = collab_current(set_key)  # 合奏: what is on disk; the demo's pick stays in memory
    collab_choice = Choice()
    # The game: the last recorded one with the player put back into a planning round (it is a game that ended, and
    # the page of a player who is out says 已出局 and nothing else); without a recorded game, one made up from the
    # comp data, so that a new install sees the in-game page too.
    passed_over: list[str] = []  # the newer recorded games it could not show (a final file damaged, or without the player)
    recorded = demo.demo_match(setdata, alias, passed_over=passed_over)
    sample = demo.sample_game(setdata, bundle, blitz) if recorded is None else None
    match = demo.alive_match(recorded) if recorded is not None else (sample[0] if sample else None)
    huds = [sample[1]] if sample else [demo.alive_hud(h) for h in demo.demo_huds()]
    huds = huds or [HudState(stage="3-2", gold=30, level=5, xp=[6, 20], hp=demo.ALIVE_HP)]
    steps = demo.demo_offer_steps(setdata)
    ocr = None
    frames = demo.armory_frames()
    if frames:
        try:
            from .ocr import OcrEngine

            ocr = OcrEngine(int(cfg["ocr"]["threads"]), int(cfg["ocr"]["det_limit"]), float(cfg["ocr"]["min_conf"]))
        except Exception as exc:  # no OCR model: the demo shows no armory options
            _say(f"演示：OCR 不可用，跳过军械库（{exc!r}）")
    readings: dict[str, Any] = {}
    for frame in frames[:3] or [None]:
        readings = demo.demo_vision(setdata, ocr=ocr, armory_frame=frame)
        if readings.get("armory") or frame is None:
            break
    marks = readings.get("marks")
    if marks and marks.get("value") and match:
        # the frame's player list is from another game and was not OCR'd: name the marks after this
        # lobby's living opponents so the demo shows linked candidates
        alive = [p for p in match["players"] if p.get("alive") and not p.get("me")]
        for m, p in zip(marks["value"], alive):
            m["name"], m["hp"] = p["name"], p.get("health")
    for tracker in steps:  # the selections, for the "I took this" button
        snap = tracker.snapshot()
        if snap and snap.get("offer_id") is not None:
            picks.offer(demo.DEMO_GAME_ID, {**snap, "type": "offer_close" if snap["state"] == "closed" else "offer_change"}, "4-2")
    offers = {
        "offer_open": steps[0] if steps else OfferTracker(),
        "offer_reroll": next((t for t in steps[1:] if t.active is not None), steps[0] if steps else OfferTracker()),
        "offer_closed": next((t for t in reversed(steps) if t.active is None), OfferTracker()),
    }
    # what this home's data can show: no augment selection without one in the timeline, no armory without a frame of one
    phases = tuple(p for p in DEMO_PHASES if (steps or not p[0].startswith("offer_")) and (readings.get("armory") or p[0] != "armory"))
    shop_hud = next((h for h in huds if any(h.shop)), huds[0])  # the planning round has the shop row: a reading with a shop
    panel = Panel()
    blitz_summary = {"state": "ok", "error": None, "at": None, "query": (blitz or {}).get("query"), "note": (blitz or {}).get("note", ""),
                     "comps": len((blitz or {}).get("comps") or []), "fetched_at": (blitz or {}).get("fetched_at")}

    def build(i: int) -> dict[str, Any]:
        name, label, _ = phases[i % len(phases)]
        tracker = copy.deepcopy(offers[name]) if name in offers else OfferTracker()
        hud = shop_hud if name == "planning" else huds[i % len(huds)]
        now = time.time()
        state = build_state(
            ts=now,
            capture={"window": True, "visible": True, "black": False, "size": [3840, 2160], "ocr_ms": 200, "message": "演示模式（未截屏）"},
            active=tracker.active, active_seq=tracker.seq, active_since=tracker.active_since,
            last_closed=tracker.last_closed, last_closed_at=tracker.last_closed_at, last_closed_seq=tracker.last_closed_seq,
            setdata=setdata, sheets=cache.get(), plan=plan.get(), locales=locales,
        )
        state["demo_phase"] = label  # the chip's text as it is (the page shows a name it does not know unchanged)
        state["last_game"] = None
        state["match"] = match
        inp = PanelInput(setdata=setdata, sheets=cache.get(), bundle=bundle, blitz=blitz, match=match, hud=hud, offer_hud=hud,
                         plan=plan.aim(), offer=tracker.snapshot(), vision=copy.deepcopy(readings),
                         screens={"carousel": name == "carousel", "armory": name == "armory"},
                         picks=picks.view(demo.DEMO_GAME_ID, setdata)["picks"], comp_guides=guides, blitz_raw=blitz_raw,
                         collab_groups=collab_groups, collab=collab_choice.view(collab_groups))
        blocks = panel.build(inp)
        blocks.pop("_ms", None)
        blocks["recommend"]["sync"] = {"state": "ok", "error": None, "at": None}
        decorate_offer_cards(state, blocks["recommend"], blocks["augments"], bundle)
        state.update(blocks)
        state["sheets_sync"] = {"state": "ok", "error": None, "at": None}
        state["blitz"] = blitz_summary
        target = blocks["target"] if isinstance(blocks.get("target"), dict) and blocks["target"].get("found") else None
        lobby, _ = econ_lobby(hud, match, blocks.get("scout") if isinstance(blocks.get("scout"), dict) else None)
        call = econ_call(hud, econ_plan(target, bundle, blitz), lobby)
        state["advice_enabled"] = True
        state["advice"] = {"stage": hud.stage, "gold": hud.gold, "level": hud.level, "xp": hud.xp, "hp": hud.hp, "call": call.to_dict()}
        refresh_view(state)  # as live does: the view with the offer's descriptions and the advice
        return state

    build.bundles = (bundle, blitz)  # type: ignore[attr-defined]  # for the plan's valid ids and the review
    build.collab = (collab_choice, collab_groups)  # type: ignore[attr-defined]
    build.phases = phases  # type: ignore[attr-defined]
    build.source = "recorded" if recorded is not None else ("sample" if sample else None)  # type: ignore[attr-defined]
    build.passed_over = len(passed_over)  # type: ignore[attr-defined]
    return build


def _demo_game_line(source: str | None, passed_over: int) -> str:
    """What the demo's first line says of its game (``build.source``), and of the ``passed_over`` newer recorded games
    it could not show."""
    from .demo import ALIVE_HP

    unshown = f"录过的对局里最近 {passed_over} 局的结算文件读不出来，或在里面找不到你" if passed_over else ""
    if source == "recorded":
        files = f"{unshown}，用的是再早的一局：它的结算文件和账本" if passed_over else "最近一局的结算文件和账本"
        return (f"用本机真实数据（{files}、时间线里的局面和三选一、截图）。那一局已经打完："
                f"演示里把你放回备战回合、血量记成 {ALIVE_HP}，这样才看得到对局中的页面")
    none = f"录过的 {passed_over} 局，结算文件都读不出来或在里面找不到你" if passed_over else "还没有录过对局"
    if source == "sample":
        return f"{none}：用本机的阵容数据拼了一桌虚构的对局（棋盘、血量、商店都是编的，不是谁打出来的）"
    return f"{none}，也没有阵容数据（先运行 setup.bat）：只有局外的首页"


def cmd_demo(args: argparse.Namespace) -> None:
    """Serve the panel with every block built from real local data (no capture), cycling through ``DEMO_PHASES``
    (planning -> carousel -> offer -> reroll -> picked -> armory, as far as the data has them); ``--dump FILE``
    writes those states as JSON and exits."""
    import json

    from . import demo
    from .augments import AugmentPicks
    from .hub import Hub
    from .plan import PlanStore
    from .stats import salt_for_reading

    cfg = load_config()
    _weights(cfg)
    set_key = _set_key(args, cfg)
    setdata = _require_setdata(set_key)
    cache = SheetsCache(set_key)
    hub = Hub()
    salt_for_reading()  # the demo only reads the home: one without data/.stats_salt is not given one
    # The demo's plan starts from the saved one and stays in memory: a pin or a lock made while trying the demo is
    # not written to data/plan.json (a lock saved from the demo named no game, and the next real game took it for
    # its own). The demo is a game of its own: a lock saved in a real game does not apply to it.
    plan = PlanStore(plan_path(), set_key, save=False)
    plan.lock_for(demo.DEMO_GAME_ID)
    # The demo's selections and "I took this" clicks are kept in memory: nothing goes to logs/, and nothing to the
    # temp folder (a folder there was removed when the demo ended, but stayed when its window was closed or killed).
    picks = AugmentPicks(on_disk=False)
    build = _demo_states(cfg, set_key, setdata, cache, plan, picks)
    phases = getattr(build, "phases", DEMO_PHASES)
    if args.dump:
        t0 = time.perf_counter()
        states = {name: build(i) for i, (name, _, _) in enumerate(phases)}
        ms = (time.perf_counter() - t0) * 1000 / len(states)
        Path(args.dump).write_text(json.dumps(states, ensure_ascii=False, indent=1), encoding="utf-8")
        _say(f"已写出 {len(states)} 个演示状态（每个约 {ms:.0f} ms）：{args.dump}")
        return
    stop = threading.Event()
    step = {"i": 0}
    lock = threading.Lock()

    def publish() -> None:
        with lock:
            hub.publish(build(step["i"]))

    def pick(aid: str, offer_id: Any, slot: int | None) -> dict[str, Any]:
        res = picks.pick(demo.DEMO_GAME_ID, None, aid, "panel", offer_id=offer_id, slot=slot)
        publish()
        return res

    # the demo states' 合奏 choice and groups (_demo_states; a stand-in build without them: a choice of its own, no groups)
    from .collab import Choice

    collab_choice, collab_groups = getattr(build, "collab", None) or (Choice(), None)

    def collab_act(body: dict[str, Any]) -> dict[str, Any]:  # the demo's 合奏 pick: in memory
        res = collab_choice.act(body, collab_groups)
        publish()
        return res

    def driver() -> None:
        while not stop.is_set():
            publish()
            if stop.wait(phases[step["i"] % len(phases)][2]):
                break
            step["i"] += 1

    app = _build_app(cfg, set_key, setdata, hub, plan, cache, publish, get_bundles=lambda: build.bundles, augment_pick=pick,
                     anonymize=True, get_collab=lambda: collab_groups, collab_act=collab_act)
    threading.Thread(target=driver, name="cloudpeak-demo", daemon=True).start()
    game = _demo_game_line(getattr(build, "source", "recorded"), getattr(build, "passed_over", 0))
    _say(f"演示模式：{game}。循环播放“{' -> '.join(label for _, label, _ in phases)}”，玩家名换成 P1..P8；不截屏、不读游戏。")
    _say("游戏条：浏览器打开 /strip，或另开一个窗口运行 start-strip.bat；锁定 / 换一套 都可以点，演示里的置顶和锁定不保存。")
    try:
        _serve(app, cfg, args)
    finally:
        stop.set()


# --------------------------------------------------------------- replaygame


def cmd_replaygame(args: argparse.Namespace) -> None:
    """Recorded games (logs/games) through the panel with today's code, as live judges them (cloudpeak.replaygame)."""
    import json

    from . import replaygame

    def note(line: str) -> None:  # beside the result: stdout stays the table or the JSON
        print(line, file=sys.stderr, flush=True)

    cfg = load_config()
    skipped = apply_weights(cfg)  # as live: config.yaml's score weights
    if skipped:
        note("config.yaml 的 weights 里这些没有用上（名字不认识或不是数字）：" + "、".join(skipped))
    set_key = _set_key(args, cfg)
    setdata = _require_setdata(set_key)
    ext = Path(args.ext_dir) if args.ext_dir else None
    data = replaygame.load_data(cfg, setdata, ext)
    data.bench = bool(getattr(args, "bench", False))
    if ext is not None and data.bundle is None and data.blitz is None:
        _fail(f"{ext} 里没有阵容数据：要的是 data/ext 的一份拷贝（metatft/bundle-{set_key}.json、blitz/bundle-{set_key}.json）")
    extra, bad = replaygame.parse_extra_picks(args.pick or [], setdata)
    if bad:
        _fail("--pick 认不出：" + "、".join(bad) + "（要海克斯的 id 或中文名，回合写成 @3-2）")
    result, error = replaygame.run(
        args.game, data,
        games_dir=Path(args.games_dir) if args.games_dir else replaygame.GAMES_DIR,
        timeline_dir=Path(args.timeline_dir) if args.timeline_dir else replaygame.TIMELINE_DIR,
        plan=args.plan or [], progress=note, extra_picks=extra)
    if error or result is None:
        _fail(error or "没有可回放的对局")
    if args.json:
        _say(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        for line in replaygame.render(result, rounds=True if args.rounds else None):
            _say(line)
    if result["total"]["errors"] or result["failed"]:
        # a block raised during a build (the numbers above are not what the page would show), or a game could not be
        # replayed at all (it is listed, the others' numbers stand)
        raise SystemExit(1)


# -------------------------------------------------------------------- games


def cmd_games(args: argparse.Namespace) -> None:
    """Record finished games the client file and logs show (if new) and list recorded games."""
    from .games import GameRecorder, valid_placement
    from .setdata import load_setdata
    from .stats import unit_alias_map

    cfg = load_config()
    player = cfg.get("player") or {}
    setdata = load_setdata(_set_key(args, cfg))  # ledgers are saved with set-data unit ids when it is there
    rec = GameRecorder(override_puuid=player.get("puuid"), override_riot_id=player.get("riot_id"),
                       unit_alias=unit_alias_map(setdata) if setdata else None)
    new = [g for g in (rec.poll(),) if g] + rec.backfill()  # backfill reads TFT.log and its backups
    for g in new:
        place = valid_placement(g.get("placement"))
        _say(f"新记录一局：#{g['game_id']}，" + (f"第 {place} 名" if place else f"名次未定：{g.get('placement_note') or '?'}"))
    games = sorted(rec.games(), key=lambda g: g.get("ended_at") or 0)
    if not games:
        _say("还没有记录到对局。只有开启实时辅助后才会自动记录，也可以打完一局后运行本命令。")
        return
    for g in games[-args.last:]:
        kind = ("排位 " if g.get("ranked") else "") + str(g.get("queue") or "")
        place = valid_placement(g.get("placement"))
        rng = g.get("placement_range")
        shown = str(place) if place else (f"{rng[0]}–{rng[1]}" if rng else "?")
        who = g.get("riot_id") or ("（只有日志记录）" if g.get("source") == "client-log" else "（未识别本人）")
        _say(
            f"{g.get('ended_at_text') or '时间未知':<19}  {kind:<20} 第 {shown} 名  "
            f"{who}  {g.get('length_s') or '?'} 秒  #{g.get('game_id')}"
        )
    placed = [g["placement"] for g in games if valid_placement(g.get("placement"))]
    ranked = [g["placement"] for g in games if valid_placement(g.get("placement")) and g.get("ranked")]
    if placed:
        _say(
            f"共 {len(games)} 局，其中 {len(placed)} 局有名次，平均 {sum(placed) / len(placed):.2f}"
            + (f"；排位 {len(ranked)} 局，平均 {sum(ranked) / len(ranked):.2f}" if ranked else "")
        )


# -------------------------------------------------------------------- stats


def cmd_collab(args: argparse.Namespace) -> None:
    from .collab import CollabError, load_bundled, load_collab, sync_collab

    cfg = load_config()
    set_key = _set_key(args, cfg)
    setdata = _require_setdata(set_key)
    _say(f"下载第 {set_key} 赛季的 op.gg 合奏统计…")
    try:
        bundle = sync_collab(setdata, log=_say)
    except CollabError as exc:
        old, own = load_collab(set_key), load_bundled(set_key)
        _fail(f"失败：{exc}" + (f"；保留上一次的 {len(old['groups'])} 组" if old else
                                f"；用程序自带的 {len(own['groups'])} 组名单（没有局数和名次）" if own else ""))
    names = {c.id: c.name() for c in setdata.champions}
    for g in bundle["groups"]:
        v = (g.get("views") or {}).get("tier1") or {}
        avg = f"3 合奏均名 {v['avg']:.2f}（{v['boards']} 局）" if isinstance(v.get("avg"), (int, float)) else "3 合奏没有统计"
        _say(f"  #{g['no']:<2} {' / '.join(names.get(u, u) for u in g['units'])}：{avg}")


def cmd_blitz(args: argparse.Namespace) -> None:
    from .blitz import BlitzError, load_blitz, sync_blitz
    from .extstats import load_bundle

    cfg = load_config()
    set_key = _set_key(args, cfg)
    setdata = _require_setdata(set_key)
    metatft = (load_bundle(set_key) or {}).get("comps")
    _say(f"下载第 {set_key} 赛季的 Blitz 阵容数据…")
    try:
        bundle = sync_blitz(setdata, cfg.get("blitz") or {}, metatft_comps=metatft, log=_say)
    except BlitzError as exc:
        old = load_blitz(set_key)
        _fail(f"失败：{exc}" + (f"；保留上一次的 {len(old['comps'])} 套阵容" if old else ""))
    names = {c.id: c.name() for c in setdata.champions} | {t.id: t.name() for t in setdata.traits}
    if bundle["note"]:
        _say("  " + bundle["note"])
    if bundle["unknown_units"]:
        _say(f"  静态数据里没有的棋子 id：{', '.join(bundle['unknown_units'][:10])}")
    for c in bundle["comps"][: args.top]:
        st = c["stats"]
        levels = " ".join(f"{lvl}级{stage}" for lvl, stage in c["strategy"]["level_stage"].items() if int(lvl) >= 5)
        link = f"MetaTFT {c['metatft']['id']}（{c['metatft']['shared']} 个棋子相同）" if c["metatft"] else "MetaTFT 无对应"
        _say(
            f"  {' '.join(names.get(n, n) for n in c['name_ids'])}：均名 {st['avg_placement']}，{st['nb_games']} 局，"
            f"{c['strategy']['type']}，{levels}；{link}"
        )


def cmd_stats(args: argparse.Namespace) -> None:
    """Load saved end-of-game files into the local stats store and query it."""
    from .config import LOGS_DIR
    from .stats import StatsDB, ingest_eog_files, unit_alias_map

    cfg = load_config()
    set_key = _set_key(args, cfg)
    setdata = _require_setdata(set_key)
    db = StatsDB()
    try:
        if args.sync:
            from .extstats import ExtError, Fetcher, sync_metatft

            _say(f"同步 MetaTFT 统计（第 {set_key} 赛季，{'PBE' if setdata.channel == 'pbe' else '排位'}数据）…")
            try:
                res = sync_metatft(setdata, db, Fetcher(max_age_s=float(cfg["ext"]["refresh_hours"]) * 3600), force=args.force, log=_say)
            except ExtError as exc:
                _fail(f"同步失败：{exc}")
            except sqlite3.OperationalError as exc:
                _fail(f"同步失败：统计库被占用（实时监测正在写入？）稍后再试。{exc}")
            except Exception as exc:  # upstream shape change, disk, ...: a message, not a traceback
                _fail(f"同步失败：{type(exc).__name__}: {exc}")
            _say("完成：" + "，".join(f"{k} {v}" for k, v in res["counts"].items()))
        changes: list[dict] = []
        ingest_eog_files(db, sorted((LOGS_DIR / "games").glob("*.json")), unit_alias_map(setdata), changes=changes)
        added = sum(1 for c in changes if c["action"] == "added")
        replaced = [c for c in changes if c["action"] == "replaced"]
        if added:
            _say(f"新导入 {added} 局")
        if replaced:  # a later record of a stored game (e.g. its start-of-game write had been stored as the result)
            _say("用这局后来的记录替换：" + "，".join(f"#{c['match_id']}（{c['was_length_s']} 秒 → {c['length_s']} 秒）" for c in replaced))
        c = db.counts()
        _say(f"统计库：{c['matches']} 局，{c['boards']} 个终局棋盘（其中你的 {c['my_games']} 个），{c['unit_items']} 条棋子-装备记录，外部统计 {c['ext_rows']} 行")
        if args.unit:
            champs = {ch.id: ch for ch in setdata.champions}
            items = {it.id: it.name() for it in setdata.items}
            target = next((ch.id for ch in setdata.champions if args.unit in (ch.id, ch.name(), ch.names.get("en_us"))), args.unit)
            overall = db.unit_overall(target)
            _say(f"{champs[target].name() if target in champs else target}：" + (f"{overall.games} 次上场，平均第 {overall.avg_place:.2f} 名" if overall else "没有记录"))
            for item, st in db.item_on_unit(target, min_games=args.min_games):
                _say(f"  [你的对局] {items.get(item, item)}：{st.games} 个棋盘，平均第 {st.avg_place:.2f} 名，前四 {st.top4:.0%}，吃鸡 {st.win:.0%}")
            from .extstats import source_name
            from .stats import ITEM_GROUP_NOTES

            # gain over the unit's own baseline, shrunk toward the unit's mean item gain, grouped
            # (raw average placement put Thief's Gloves first for Camille: richer boards, not a build)
            res = db.item_gains(target, set_key=set_key, source=source_name(setdata.channel), kinds={i.id: i.kind for i in setdata.items})
            base = res["baseline"]
            _say(f"  [{res['source']}] 基线：{base['games']} 局，平均第 {base['avg_place']:.2f} 名" if base else "  外部统计里没有这个棋子的基线")
            prior = next((r["prior"] for r in res["items"] if r.get("prior") is not None), None)
            if prior is not None:
                _say(f"  小样本向这个棋子各件成装的平均增益 {prior:+.2f} 收缩；不足 100 局的不排名")
            group = None
            for r in res["items"]:
                if not r["ranked"]:
                    continue
                if r["group"] != group:
                    group = r["group"]
                    _say(f"  -- {ITEM_GROUP_NOTES.get(group, group)}")
                _say(f"  {items.get(r['item'], r['item'])}：{r['games']} 局，平均第 {r['avg_place']:.2f} 名，"
                     f"比基线 {r['gain']:+.2f}，收缩后 {r['score']:+.2f}")
    finally:
        db.close()


# -------------------------------------------------------------------- icons


def cmd_icons(args: argparse.Namespace) -> None:
    """Download the icons vision compares with and the champion portraits the panel shows
    (data/ext/icons, not in git; files already there are kept)."""
    from .vision import HUD_NEEDED_FOR, ICON_DIR, SYNC_KINDS, lacking, lacking_text, sync_icons

    cfg = load_config()
    set_key = _set_key(args, cfg)
    channel = args.channel or cfg["set"]["channel"]
    hud = "、".join(HUD_NEEDED_FOR.values())
    _say(f"同步第 {set_key} 赛季的装备 / 海克斯 / 军械库图标、英雄头像和读{hud}用的界面图标（{channel}，CommunityDragon）到 {ICON_DIR} …")
    try:
        index = sync_icons(set_key, channel, log=_say)
    except Exception as exc:  # network, upstream shape: a message, not a traceback
        _fail(f"同步失败：{type(exc).__name__}: {exc}")
    have = "，".join(f"{k} {len(index.get(k) or {})}" for k in SYNC_KINDS)
    short = lacking(index)
    if short:  # some files did not download: say so and exit 1; the next run fetches only those
        _fail(f"没有全部下到：有 {sum(short.values())} 个图标没下到（{lacking_text(short)}），下到的：{have}。再运行一次，只补没下到的")
    _say("完成：" + have)


# ---------------------------------------------------------------- data pack


def cmd_pack(args: argparse.Namespace) -> None:
    """数据包 (cloudpeak.datapack): export this set's fetched data into one zip, or import a friend's."""
    from .datapack import PackError, describe, downloads_dir, export_pack, file_name, import_pack

    cfg = load_config()
    set_key = _set_key(args, cfg)
    channel = args.channel or cfg["set"]["channel"]
    try:
        if args.action == "export":
            out = Path(args.path) if args.path else downloads_dir() / file_name(set_key)
            if out.is_dir():
                out = out / file_name(set_key)
            res = export_pack(out, set_key, channel)
            _say(f"已导出 {res['files']} 个文件、{res['rows']} 行统计（{res['bytes'] / 1e6:.1f} MB）：{res['path']}")
        else:
            if not args.path:
                _fail("要给数据包的路径：pack import <文件.zip>")
            res = import_pack(Path(args.path), set_key, channel)
            _say(f"已导入 {describe(res['made_at'])} 取的数据：{res['files']} 个文件、{res['rows']} 行统计。面板开着的话，关掉再开才用上")
    except PackError as exc:
        _fail(str(exc))


# ---------------------------------------------------------------- autostart


def cmd_autostart(args: argparse.Namespace) -> None:
    """A Startup-folder shortcut that runs ``live --no-browser`` in a minimized console at login."""
    from .autostart import AutostartError, install, remove, status

    folder = Path(args.dir) if args.dir else None
    try:
        if args.action == "install":
            link = install(folder)
            _say(f"已安装：{link}")
            _say("登录 Windows 后会在最小化的控制台里运行 python -m cloudpeak live --no-browser")
        elif args.action == "remove":
            _say("已删除开机启动快捷方式" if remove(folder) else "没有安装开机启动")
        else:
            st = status(folder)
            if not st["installed"]:
                _say(f"未安装（{st['path']}）")
                return
            _say(f"已安装：{st['path']}")
            if st.get("error"):
                _say(f"  读不出快捷方式内容：{st['error']}")
                return
            _say(f"  运行：{st.get('target')} {st.get('arguments')}（工作目录 {st.get('workdir')}，窗口样式 {st.get('window_style')}）")
            if not st.get("current"):
                _say("  和当前仓库的命令不一致：重新运行 autostart install 可更新")
    except AutostartError as exc:
        _fail(str(exc))


# ----------------------------------------------------------------- shortcut


def cmd_shortcut(args: argparse.Namespace) -> None:
    """云巅教练（源代码）.lnk on the desktop (the default) and / or in the Start menu, or in --dir: it opens the desktop
    app from this checkout with pythonw.exe (cloudpeak.shortcut)."""
    from . import shortcut
    from .autostart import AutostartError

    try:
        if args.dir:
            folders = [Path(args.dir)]
        else:
            places = [p for p, on in (("desktop", args.desktop), ("start-menu", args.start_menu)) if on] or ["desktop"]
            folders = [shortcut.known_folder(p) for p in places]
        if args.action == "install":
            for link in shortcut.install(folders, force=args.force):
                _say(f"已放好：{link}")
            cmd = shortcut.command()
            _say(f"双击它打开云巅教练：{cmd['target']} {cmd['arguments']}（工作目录 {cmd['workdir']}）。不开控制台；"
                 "托盘里是它的图标，输出写在 logs\\app.log；退出从托盘菜单点「退出」，"
                 "或者运行 .venv\\Scripts\\python.exe -m cloudpeak app --quit")
            if not Path(cmd["target"]).exists():
                _say(f"注意：{cmd['target']} 还不存在。先双击 setup.bat 建好 .venv，快捷方式才打得开")
            from . import autostart

            started = autostart.startup_dir() / autostart.LINK_NAME
            if started.exists():  # the CLI and desktop have independent switches
                _say(f"注意：开机启动也装着（{started}：登录 Windows 后运行 live --no-browser）。它和这个快捷方式打开的桌面应用"
                     "各有独立的辅助开关。若两边都开启，可能重复记录并出现两条游戏条。请只在一处开启。"
                     "不要开机启动了就运行 .venv\\Scripts\\python.exe -m cloudpeak autostart remove")
        elif args.action == "remove":
            refused = False
            for link, what, opens in shortcut.remove(folders, force=args.force):
                if what == "other":
                    refused = True
                _say({"removed": f"已删除：{link}", "none": f"没有：{link}",
                      "other": f"没删：{link} 打开的是 {opens}，不是这个检出的；要删加 --force"}[what])
            if refused:
                raise SystemExit(1)
        else:
            for row in shortcut.status(folders):
                if not row["installed"]:
                    _say(f"没有：{row['path']}")
                    continue
                _say(f"有：{row['path']}")
                if row.get("error"):
                    _say(f"  读不出快捷方式内容：{row['error']}")
                    continue
                _say(f"  运行：{row.get('target')} {row.get('arguments')}（工作目录 {row.get('workdir')}，图标 {row.get('icon')}）")
                if not row.get("ours"):
                    other = shortcut.other_checkout(row)
                    _say(f"  是另一个检出（{other}）的，不是这个检出的" if other else "  打开的不是这个检出的云巅教练")
                elif not row.get("current"):
                    _say("  和当前检出的不完全一致：重新运行 shortcut install 可更新")
    except AutostartError as exc:
        _fail(str(exc))


# ------------------------------------------------------------------ evalhud


def cmd_evalhud(args: argparse.Namespace) -> None:
    """Label sheets for frames, or the HUD reader's accuracy against labels (the 95/100 gate)."""
    from .hudeval import GATE_CORRECT, GATE_FRAMES, evaluate, label_sheets, load_labels
    from .ocr import OcrEngine
    from .perceive import HudReader

    cfg = load_config()
    set_key = _set_key(args, cfg)
    folder = Path(args.dir)
    if args.sheets:
        frames = sorted(p for p in folder.glob("*.jpg"))
        outs = label_sheets(frames, folder / "label-sheets", _read_image)
        _say(f"{len(frames)} 帧，生成 {len(outs)} 张标注图：{folder / 'label-sheets'}")
        return
    label_files = [Path(p) for p in args.labels] if args.labels else [folder / "labels.json"]
    setdata = _require_setdata(set_key)
    names = {c.id: c.name("zh_cn") for c in setdata.champions}
    ocr = OcrEngine(int(cfg["ocr"]["threads"]), int(cfg["ocr"]["det_limit"]), float(cfg["ocr"]["min_conf"]))
    reader = HudReader(ocr, setdata.champions)
    result = {"frames": 0, "per_field": {}, "gate_correct": 0, "rows": []}
    for path in label_files:
        labels = {k: v for k, v in load_labels(path).items() if int(v.get("batch", 0) or 0) >= args.min_batch}
        part = evaluate(reader, path.parent, labels, names, _read_image)
        result["frames"] += part["frames"]
        result["gate_correct"] += part["gate_correct"]
        result["rows"] += part["rows"]
        for k, (ok, total) in part["per_field"].items():
            acc = result["per_field"].setdefault(k, [0, 0])
            acc[0] += ok
            acc[1] += total
        _say(f"{path}：{part['gate_correct']}/{part['frames']}")
    n = result["frames"]
    result["gate_passed"] = n >= GATE_FRAMES and result["gate_correct"] >= GATE_CORRECT * n / GATE_FRAMES
    if not n:
        _fail("标注里没有 hud=true 的帧")
    for row in result["rows"]:
        bad = [k for k, v in row["ok"].items() if not v]
        if bad and args.verbose:
            pred = row["pred"]
            shop = [names.get(x) if x else None for x in pred["shop"]]
            _say(f"  {row['frame']}: 错 {bad} | 读到 stage={pred['stage']} gold={pred['gold']} level={pred['level']} hp={pred['hp']} shop={shop}")
    pf = result["per_field"]
    _say("逐项正确：" + "，".join(f"{k} {v[0]}/{v[1]}" for k, v in pf.items() if v[1]) + "（未标注的项不计分）")
    _say(
        f"门槛（阶段+金币+商店同时正确）：{result['gate_correct']}/{n}；"
        f"要求至少 {GATE_FRAMES} 帧中 {GATE_CORRECT} 帧正确 -> {'通过' if result['gate_passed'] else '未通过'}"
        + ("" if n >= GATE_FRAMES else f"（帧数还不够 {GATE_FRAMES}）")
    )


def cmd_evalbench(args: argparse.Namespace) -> None:
    """The item-bench reader's accuracy against the bench labels (``cloudpeak.bencheval``): per part and class,
    correct / missed / wrong, with the icons in the cache now."""
    import json

    from . import vision
    from .bencheval import LABELS_NAME, evaluate, load_labels, render
    from .config import LOGS_DIR

    cfg = load_config()
    setdata = _require_setdata(_set_key(args, cfg))
    path = Path(args.labels) if args.labels else LOGS_DIR / "frames" / LABELS_NAME
    if not path.is_file():
        _fail(f"没有标注文件：{path}（格式见 cloudpeak/bencheval.py 开头）")
    try:
        labels = load_labels(path)
    except ValueError as exc:
        _fail(str(exc))
    icons = {**vision.load_icons("items"), **vision.load_icons("armory_items")}
    if not icons:
        _fail("没有装备图标缓存：先运行 python -m cloudpeak icons sync")
    kinds = {i.id: i.kind for i in setdata.items}
    names = {i.id: i.name("zh_cn") for i in setdata.items}
    for a in setdata.armory_items:
        kinds.setdefault(a.id, "armory")
        names.setdefault(a.id, a.name("zh_cn"))
    result = evaluate(labels, Path(args.frames) if args.frames else path.parent, vision.prepare_item_icons(icons), kinds, _read_image)
    if args.json:
        _say(json.dumps({"labels": str(path), "item_min": vision.ITEM_MIN, **result}, ensure_ascii=False, indent=1))
        return
    _say(f"{path}：{len(labels['frames'])} 张，门槛 vision.ITEM_MIN = {vision.ITEM_MIN}，图标 {len(icons)} 个")
    for line in render(result, names):
        _say(line)


def cmd_evalcarousel(args: argparse.Namespace) -> None:
    """The carousel reader's accuracy against the carousel labels (``cloudpeak.carousel.evaluate``): per frame read
    right / missed / wrong, the scores the threshold sits between, and the other saved frames as frames without a
    carousel."""
    import json

    from . import vision
    from .carousel import CAROUSEL_MIN, LABELS_NAME, evaluate, prepare_carousel_icons, render
    from .config import LOGS_DIR

    cfg = load_config()
    setdata = _require_setdata(_set_key(args, cfg))
    path = Path(args.labels) if args.labels else LOGS_DIR / "frames" / LABELS_NAME
    if not path.is_file():
        _fail(f"没有标注文件：{path}（格式见 cloudpeak/carousel.py 的 measuring the reader 一节）")
    labels = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(labels, dict) or not isinstance(labels.get("frames"), list):
        _fail(f"{path}：缺少 frames 列表")
    icons = vision.load_icons("items")
    if not icons:
        _fail("没有装备图标缓存：先运行 python -m cloudpeak icons sync")
    folder = Path(args.frames) if args.frames else LOGS_DIR / "frames"
    result = evaluate(labels, folder, prepare_carousel_icons(icons), _read_image, others=not args.labelled_only)
    if args.json:
        _say(json.dumps({"labels": str(path), **result}, ensure_ascii=False, indent=1))
        return
    names = {i.id: i.name("zh_cn") for i in setdata.items}
    _say(f"{path}：门槛 {CAROUSEL_MIN}，图标 {len(icons)} 个，存帧目录 {folder}")
    for line in render(result, names):
        _say(line)


# ------------------------------------------------------------ replay / snap


def _read_image(path: Path):
    import cv2
    import numpy as np

    data = np.fromfile(str(path), dtype=np.uint8)  # fromfile + imdecode: non-ASCII paths are fine
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法解码图片：{path}")
    return image


def cmd_replay(args: argparse.Namespace) -> None:
    from .live import analyze_image
    from .matcher import AugmentMatcher
    from .ocr import OcrEngine

    cfg = load_config()
    set_key = _set_key(args, cfg)
    setdata = _require_setdata(set_key)
    target = Path(args.path)
    files = sorted(p for p in target.rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES) if target.is_dir() else [target]
    if not files:
        _fail(f"没有找到图片：{target}")
    matcher = AugmentMatcher(setdata.augments, locales=tuple(cfg["set"]["locales"]))
    ocr = OcrEngine(int(cfg["ocr"]["threads"]), int(cfg["ocr"]["det_limit"]), float(cfg["ocr"]["min_conf"]))
    names = setdata.augment_by_id()
    hits = 0
    for path in files:
        image = _read_image(path)
        t0 = time.perf_counter()
        lines, offer = analyze_image(image, ocr, matcher, cfg)
        ms = (time.perf_counter() - t0) * 1000
        if offer is None:
            _say(f"{path.name}: 无三选一（{len(lines)} 行文字，{ms:.0f} ms）")
        else:
            hits += 1
            shown = " | ".join(
                (names[m.augment_id].name() if m.augment_id in names else f"未识别[{m.ocr_text}]") + f"({m.score:.0f})"
                for m in offer.options
            )
            _say(f"{path.name}: {shown}（{ms:.0f} ms）")
        if args.dump:
            for ln in lines:
                hit = matcher.match(ln.text)
                tag = f"  => {names[hit.ids[0]].name()} ({hit.score:.0f})" if hit else ""
                _say(f"    [{ln.box[0]:5.0f},{ln.box[1]:5.0f}] {ln.conf:.2f} {ln.text}{tag}")
    _say(f"共 {len(files)} 张，检测到三选一 {hits} 张")


def cmd_snap(args: argparse.Namespace) -> None:
    from .capture import open_capture
    from .config import LOGS_DIR
    from .live import save_jpeg
    from .winutil import find_game_window

    cfg = load_config()
    cap = cfg["capture"]
    win = find_game_window(tuple(cap["window_titles"]), tuple(cap["window_classes"]))
    if win is None or win.minimized:
        _fail("未找到云顶窗口（或已最小化）")
    with open_capture(cfg) as grabber:  # as the live loop captures it (capture.method)
        frame = grabber.grab(win)
    path = LOGS_DIR / "frames" / "manual" / f"snap-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    save_jpeg(path, frame.image, max_width=frame.image.shape[1] if args.full else 1920)
    _say(f"已保存：{path}" + ("（黑屏）" if frame.is_black else "") + ("（按窗口截）" if frame.method == "window" else ""))


def cmd_selfcheck(args: argparse.Namespace) -> None:
    """Patch-day self-check: every screen reading on the game window as it is now, an image or a folder of
    images (``cloudpeak.selfcheck``). Exits 0 / 1 / 2: all read / a reading missing or nothing read / could not
    run or could not judge. ``--capture``: the in-game check of the window capture instead (``cloudpeak.capcheck``)."""
    from .selfcheck import run
    from .setdata import load_setdata

    cfg = load_config()
    if getattr(args, "capture", False):
        from .capcheck import run as run_capture

        if args.path:
            _fail("--capture 截的是开着的游戏窗口，不接图片或目录", code=2)
        raise SystemExit(run_capture(cfg, as_json=args.json, wait_s=float(args.wait), say=_say))
    set_key = _set_key(args, cfg)
    setdata = load_setdata(set_key)
    if setdata is None:
        _fail(f"没有第 {set_key} 赛季的静态数据。先运行：python -m cloudpeak sync --set {set_key}", code=2)
    raise SystemExit(run(args.path, cfg, setdata, as_json=args.json, annotate_to=args.annotate, expect=args.expect, say=_say))


# ------------------------------------------------------------------- doctor


def cmd_doctor(args: argparse.Namespace) -> None:
    """The environment check (cloudpeak.doctor): packages, data, icons, Edge, OCR, the game window when there
    is one, the port. Exit status 1 only when a row needs fixing; no game open is not one."""
    from .doctor import report, run

    cfg = load_config()
    lines, status = report(run(cfg, _set_key(args, cfg)))
    for line in lines:
        _say(line)
    raise SystemExit(status)


# --------------------------------------------------------------------- main


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cloudpeak", description="云巅教练：读游戏画面和客户端自己写的文件，显示阵容、经济、装备和海克斯的参考；从不向游戏发送任何输入")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_set(p: argparse.ArgumentParser) -> None:
        p.add_argument("--set", help="赛季编号，默认取 config.yaml 的 set.key")

    def add_server(p: argparse.ArgumentParser) -> None:
        p.add_argument("--host", help="监听地址，默认 127.0.0.1；想用手机看可设 0.0.0.0")
        p.add_argument("--port", type=int, help="端口，默认 8770")
        p.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")

    from .bootstrap import register as register_setup

    register_setup(sub, add_set)

    p = sub.add_parser("sync", help="下载赛季静态数据")
    add_set(p)
    p.add_argument("--channel", choices=["pbe", "latest"], help="数据通道，默认取 config.yaml")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("sheets", help="赛前笔记：import 导入专家梯度榜 / init 生成骨架 / check 校验")
    p.add_argument("action", choices=["import", "init", "check"])
    add_set(p)
    p.set_defaults(func=cmd_sheets)

    p = sub.add_parser("live", help="运行面板，默认纯数据，可在本机按需开启实时辅助")
    add_set(p)
    add_server(p)
    p.set_defaults(func=cmd_live)

    p = sub.add_parser("app", help="桌面应用（安装包里的程序就是它）：托盘图标、第一次运行时在页面上取数据、更新提示，然后同 live")
    p.add_argument("--quit", action="store_true", help="让正在运行的桌面应用退出")
    p.add_argument("--no-view", action="store_true", help="启动时不打开全屏版")
    p.add_argument("--no-tray", action="store_true", help="不显示托盘图标（测试用；退出用 --quit）")
    p.add_argument("--selftest", action="store_true", help="安装版的自检（写进 logs/selftest.txt 并打开），从源代码跑同一个")
    p.add_argument("--no-open", action="store_true", help="--selftest：只写文件，不打开")
    p.set_defaults(func=cmd_app)

    p = sub.add_parser("strip", help="游戏条：open 手动打开（面板要已在运行）/ close 关掉")
    p.add_argument("action", choices=["open", "close"])
    p.add_argument("--host", help="面板地址，默认 127.0.0.1")
    p.add_argument("--port", type=int, help="面板端口，默认 8770")
    p.add_argument("--seconds", type=float, help="开这么多秒后自动关闭（默认一直开到 Ctrl+C）")
    p.set_defaults(func=cmd_strip)

    p = sub.add_parser("demo", help="不截屏，用本机真实数据演示面板（玩家名换成 P1..P8）")
    add_set(p)
    add_server(p)
    p.add_argument("--dump", help="把各个演示状态写成 JSON 文件后退出，不开面板")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("icons", help="sync：下载屏幕识别用的装备 / 海克斯 / 军械库图标（约 17 MB）、读金币和对手标记用的 2 个界面图标，和面板用的英雄头像（约 2 MB）")
    p.add_argument("action", choices=["sync"])
    p.add_argument("--channel", choices=["pbe", "latest"], help="数据通道，默认取 config.yaml")
    add_set(p)
    p.set_defaults(func=cmd_icons)

    p = sub.add_parser("pack", help="数据包：export 把取到的数据打成一个 zip（默认放进「下载」文件夹）发给取不到数据的朋友 / import <zip> 导入朋友发来的")
    p.add_argument("action", choices=["export", "import"])
    p.add_argument("path", nargs="?", help="export：存到哪（文件或文件夹）；import：数据包文件")
    p.add_argument("--channel", choices=["pbe", "latest"], help="数据通道，默认取 config.yaml")
    add_set(p)
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser("autostart", help="开机启动：install 安装 / remove 删除 / status 查看")
    p.add_argument("action", choices=["install", "remove", "status"])
    p.add_argument("--dir", help="快捷方式所在文件夹，默认是当前用户的「启动」文件夹")
    p.set_defaults(func=cmd_autostart)

    p = sub.add_parser("shortcut", help="快捷方式：install 在桌面放一个「云巅教练（源代码）」，双击用源代码打开桌面应用（不开控制台）/ remove 删除 / status 查看")
    p.add_argument("action", choices=["install", "remove", "status"])
    p.add_argument("--desktop", action="store_true", help="放在桌面（不给位置时就是桌面）")
    p.add_argument("--start-menu", action="store_true", help="放在开始菜单（和 --desktop 一起给就两处都放）")
    p.add_argument("--dir", help="放在这个文件夹，代替桌面和开始菜单")
    p.add_argument("--force", action="store_true", help="那里已有一个打开别的程序的「云巅教练（源代码）」（比如另一个检出的）时也覆盖 / 删除")
    p.set_defaults(func=cmd_shortcut)

    p = sub.add_parser("replay", help="对保存的截图跑一遍识别")
    p.add_argument("path", help="图片文件或目录")
    p.add_argument("--dump", action="store_true", help="打印每一行 OCR 文字")
    add_set(p)
    p.set_defaults(func=cmd_replay)

    p = sub.add_parser("replaygame", help="用现在的代码把记录下来的对局按回合重放：目标序列和切换次数、目标与终局棋盘的重合、一二名分差、点名在外")
    p.add_argument("game", nargs="*", help="对局 id（可给多个），或 all = 每一局并出汇总表，或 last = 最近一局（默认）；三种不能一起给。"
                                           "输出里的 G<n> 是 logs/games 里按开打时间排的第 n 局，单放一局和放全部时是同一个号")
    p.add_argument("--rounds", action="store_true", help="多局时也打印每一局的逐回合表（单局默认打印）")
    p.add_argument("--json", action="store_true", help="输出 JSON（每次构建一行数据、每局的度量、汇总、输入来源）")
    p.add_argument("--plan", action="append", metavar="ID", help="按置顶 / 锁定某套阵容重放（阵容的 key 或 id，锁定写 lock:<key>，可给多次；数据里找不到就报错）；默认不置顶")
    p.add_argument("--pick", action="append", metavar="海克斯[@回合]", help="假设这局还在这个回合（默认 2-1）选了这个海克斯（id 或中文名，可给多次）："
                   "从那回合起按选了它重放，棋盘还是录下的；它给的棋子、纹章和装备按面板的算法算")
    p.add_argument("--games-dir", help="对局记录目录，默认 logs/games")
    p.add_argument("--timeline-dir", help="时间线目录，默认 logs/timeline")
    p.add_argument("--ext-dir", help="阵容数据从这里读（data/ext 的一份拷贝：metatft、blitz 两个文件夹），默认读 data/ext。"
                                     "data/ext 每隔几小时被同步改写，留一份拷贝才能以后复现同样的数字")
    p.add_argument("--bench", action="store_true", help="装备栏从 live 在决策点存下的截图里再读一遍（写入之后、下一次写入之前的那张；"
                                                        "要图标缓存）；默认当装备栏没读到。目标的分数会因此和不加时不同")
    add_set(p)
    p.set_defaults(func=cmd_replaygame)

    p = sub.add_parser("games", help="记录并列出每局名次（读客户端结算文件）")
    p.add_argument("--last", type=int, default=20, help="显示最近几局，默认 20")
    p.set_defaults(func=cmd_games)

    p = sub.add_parser("stats", help="统计库：导入每局结算并按棋子查装备的平均名次")
    p.add_argument("--unit", help="棋子 id、中文名或英文名")
    p.add_argument("--min-games", type=int, default=1, help="至少出现几次才列出")
    p.add_argument("--sync", action="store_true", help="先从 MetaTFT 同步棋子/装备/阵容统计（默认 6 小时内用缓存）")
    p.add_argument("--force", action="store_true", help="忽略缓存，强制重新下载")
    add_set(p)
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("collab", help="下载 op.gg 的合奏统计（40 组合奏各自的名次、常带的弈子）")
    add_set(p)
    p.set_defaults(func=cmd_collab)

    p = sub.add_parser("blitz", help="下载 Blitz 阵容数据（升级节奏、各级搜牌金币、成型条件）")
    p.add_argument("--top", type=int, default=10, help="列出均名最好的几套，默认 10")
    add_set(p)
    p.set_defaults(func=cmd_blitz)

    p = sub.add_parser("evalhud", help="局面读取准确率：--sheets 生成标注图；否则按 labels.json 计分")
    p.add_argument("dir", nargs="?", default="logs/frames/manual", help="截图目录（生成标注图时用；计分时默认读 <dir>/labels.json）")
    p.add_argument("--labels", action="append", help="标注文件，可给多次；帧在标注文件所在目录")
    p.add_argument("--min-batch", type=int, default=0, help="只计 batch 不小于此值的帧（排除调参时用过的帧）")
    p.add_argument("--sheets", action="store_true", help="生成标注用的裁剪图")
    p.add_argument("-v", "--verbose", action="store_true", help="列出读错的帧")
    add_set(p)
    p.set_defaults(func=cmd_evalhud)

    p = sub.add_parser("evalbench", help="装备栏读图准确率：按 logs/frames/bench_labels.json 逐格计分（格式见 cloudpeak/bencheval.py）")
    p.add_argument("labels", nargs="?", help="标注文件，默认 logs/frames/bench_labels.json")
    p.add_argument("--frames", help="图片所在的目录（标注里的路径相对于它），默认是标注文件所在的目录")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    add_set(p)
    p.set_defaults(func=cmd_evalbench)

    p = sub.add_parser("evalcarousel", help="选秀读图准确率：按 logs/frames/carousel_labels.json 逐帧计分，其余存帧当作非选秀画面（格式见 cloudpeak/carousel.py）")
    p.add_argument("labels", nargs="?", help="标注文件，默认 logs/frames/carousel_labels.json")
    p.add_argument("--frames", help="存帧目录（标注里的路径相对于它），默认 logs/frames")
    p.add_argument("--labelled-only", action="store_true", help="只读标注的帧，不扫其余存帧")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    add_set(p)
    p.set_defaults(func=cmd_evalcarousel)

    p = sub.add_parser("snap", help="保存一张游戏窗口截图")
    p.add_argument("--full", action="store_true", help="保存原始分辨率")
    p.set_defaults(func=cmd_snap)

    p = sub.add_parser("doctor", help="环境自检")
    add_set(p)
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("selfcheck", help="补丁日自检：对当前游戏画面、一张存图或一个目录的图把每个读数跑一遍，逐项说读到没有、读到什么、看的是哪里；再看一眼客户端的日志和结算文件",
                       description="退出码：0 该读到的都读到了；1 有读数没读到（目录：有读数在该读到的帧上一次都没读到），或一个读数都没读到；"
                                   "2 没法检查或没法判断（没开游戏、没有图、图片解不开、没有静态数据；画面上读不到底栏的任何一项而又没加 --expect）")
    p.add_argument("path", nargs="?", help="图片文件或目录；不给就截当前的游戏窗口")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--annotate", metavar="PATH", help="把每个读数的区域画在图上存到这里（给目录时这里也是目录）")
    p.add_argument("--expect", choices=["auto", "planning", "offer", "armory"], default="auto",
                   help="画面是什么：planning = 备战（底栏每一项都该读到），offer = 海克斯三选一，armory = 军械库；默认按读到的内容判断")
    p.add_argument("--capture", action="store_true",
                   help="改查按窗口截（开着对局跑）：两种截法都截一遍，逐项说截不截得到、和屏幕截图一样不一样、被盖住和不在前台时还更不更新、"
                        "有没有黄框、每帧多久；结论记进 data/capture_check.json，capture.method 为 auto 时据此决定用不用按窗口截"
                        "（auto 时 live 在对局中也会自己查，这是手动复查）。"
                        "退出码 0 查到的都成立，1 有一项不成立，2 没法查")
    p.add_argument("--wait", type=float, default=30.0, metavar="SECONDS",
                   help="--capture：等你把别的窗口切到前面并盖住游戏的秒数（查游戏被挡住、不在前台时还画不画）；0 = 不查这一项")
    add_set(p)
    p.set_defaults(func=cmd_selfcheck)
    return parser


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # the Windows console defaults to GBK
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        _say("已退出")

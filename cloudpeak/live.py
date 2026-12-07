"""The live loop: look at the game window, notice augment offers, read the HUD, publish panel state.

Each tick: find the window -> grab one frame -> OCR the configured region -> ask
``detect.find_offer`` whether augment names are lined up -> update the tracker. With no
offer on screen the HUD is read (``perceive.HudReader``) and the screen readers of
``cloudpeak.vision`` run at their own cadences (config ``vision``), each keeping its
last result: the next-opponent marks every tick while the HUD is visible, the item
bench every few seconds, the picked-augment box after an offer closes and now and
then, the armory panel only shortly after TFT.log shows the armory screen. No model
is called here and nothing operates the game.

Besides the screen, each tick reads what the client appended to TFT.log
(purchases, star-ups, phases, screens, game start/end) and stats the end-of-game file
(parsed only when its mtime changed); both feed ``self.match`` and the recorded
games. Both files are only read.

``republish`` builds the panel state: the offer cards (``state.build_state``), the match,
and the analysis blocks of ``cloudpeak.panel`` around one target comp, each guarded.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import tanks
from .advisor import econ_call
from .autocap import open_autocheck, strip_off, whole_strip
from .capture import STALE_S, Frame, ScreenGrabber, blank_rect, open_capture
from .clientlog import PLANNING_PHASE, ClientLog
from .compcard import load_blitz_raw
from .config import LOGS_DIR
from .detect import OfferTracker, find_offer, settle_tier
from .econ import resolve_level
from .games import GameRecorder, valid_placement
from .handgold import GoldWatch
from .match import MatchState
from .hub import Hub
from .matcher import AugmentMatcher
from .models import Offer, OcrLine, SetData, Sheets
from .ocr import OcrEngine
from .perceive import HudReader, HudState
from .panel import Panel, PanelInput, decorate_offer_cards, econ_lobby, econ_plan, player_out, refresh_view
from .readings import (AUGMENT_FROM, BY_KEY, Observation, ReadingHealth, game_observation, hud_observations, marks_observation,
                       reader_observation, round_on_screen, stage_tuple)
from .recommend import PurchaseTracker
from .plan import LOCK_PREFIX, PlanStore
from .collab import Choice
from .state import build_state
from .stats import unit_alias_map
from .winutil import find_game_window, visible_fraction

MSG_OK = "正常"
BUNDLE_RECHECK_S = 300.0  # how often the loop checks whether the MetaTFT bundle is stale or a sync failed
# A failed Blitz refresh (offline, or no data for the set yet) is retried after 5, 10, 20 ... minutes,
# at most this long: each attempt downloads 3.6-5 MB (latest + the PBE probes).
BLITZ_BACKOFF_MAX_S = 6 * 3600.0
ERROR_REPEAT_S = 60.0  # the same error from the same place is written to the timeline once a minute
HUD_FRESH_S = 10.0  # a HUD stage older than this is not attached to an end-of-game write
OFFER_HUD_S = 120.0  # the HUD read before an offer still tells the offer's stage this long after
CAROUSEL_SAVED = 2  # frames kept per carousel whose read saw icons (timeline.save_carousel_frames)
PERF_EVERY_S = 300.0  # a timeline "perf" record (tick, screen readers, republish, blocks) this often
STRIP_OUT_CLOSE_S = 10.0  # the strip window closes this long after the player is out
TICK_EVERY_S = 5  # capture.tick_at: when the loop last went round, rounded down to this (the page greys a stalled loop)
STRIP_KEEP_OUT_TOL = 1 / 1080  # the strip's rect may pass vision.STRIP_RECT by a pixel (rounding) before it is reported
# Reads of one round in a row with the stage but without the gold or the level before that is logged as a
# "hud_partial" (once per game): a tooltip over the gold box lasts a look or two, a missing level label all
# game (2026-11-26: no decision point in two games while 42 purchases logged the stage and the gold).
HUD_MISS_READS = 5
# Once TFT.log's phase after a fight (clientlog.PLANNING_PHASE: the next round's planning, or a carousel) has lasted
# this long with no carousel, armory or offer open, the bottom bar is on screen whatever is read of it
# (readings.ReadingHealth).
PLANNING_SETTLE_S = 5.0
MSG_NO_WINDOW = "未找到云顶窗口"
MSG_HIDDEN = "游戏窗口被遮挡或已最小化"
MSG_BLACK = "截到黑屏：请把游戏设为无边框窗口"
MSG_STALE = "游戏窗口的画面停住了（游戏没在画）"


def analyze_image(
    image: np.ndarray, ocr: OcrEngine, matcher: AugmentMatcher, cfg: dict[str, Any]
) -> tuple[list[OcrLine], Offer | None]:
    """Run the same OCR + detection the live loop uses on one BGR image (used by ``replay``). The cards of
    an offer found are held to one tier, measured from their glyphs' colours (``detect.settle_tier``)."""
    from .vision import offer_card_tier

    h, w = image.shape[:2]
    lines = ocr.read(image, cfg["ocr"]["roi"], int(cfg["ocr"]["target_height"]))
    det = cfg["detect"]
    offer = find_offer(
        lines,
        matcher,
        w,
        h,
        min_options=int(det["min_options"]),
        row_tolerance=float(det["row_tolerance"]),
        min_spacing=float(det["min_spacing"]),
    )
    if offer is not None:
        settle_tier(offer, [offer_card_tier(image, m.box)["tier"] for m in offer.options], matcher)
    return lines, offer


def rest_after(elapsed: float, interval: float) -> float:
    """Seconds the loop waits after a tick that took ``elapsed``: the rest of its interval, and a
    whole interval after a tick that overran it (an overrun must not start the next tick at once:
    back-to-back ticks keep the CPU busy next to the game)."""
    return interval if elapsed >= interval else max(0.05, interval - elapsed)


def save_jpeg(path: Path, image: np.ndarray, max_width: int = 1920, quality: int = 85) -> None:
    """Write a (down-scaled) JPEG. Uses imencode + tofile so non-ASCII paths work on Windows."""
    import cv2

    h, w = image.shape[:2]
    if w > max_width:
        scale = max_width / float(w)
        image = cv2.resize(image, (max_width, max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    path.parent.mkdir(parents=True, exist_ok=True)
    buf.tofile(str(path))


class Timeline:
    """Append-only JSONL log of what the monitor noticed, plus optional screenshots."""

    def __init__(self, enabled: bool, root: Path | None = None) -> None:
        self.enabled = enabled
        self.session = time.strftime("%Y%m%d-%H%M%S")
        root = root or LOGS_DIR
        self.path = root / "timeline" / f"live-{self.session}.jsonl"
        self.frames_dir = root / "frames" / self.session
        self._lock = threading.Lock()
        self.dropped = 0  # records lost to write errors (disk full, no permission, a locked file)
        self.failing = False  # the last write failed (every write tries again)
        self.last_error: str | None = None

    def write(self, kind: str, **fields: Any) -> None:
        """Append one record. Never raises: the capture loop and its error handling write here, so a
        disk problem only counts a dropped record (shown on the panel) and the next write tries again."""
        if not self.enabled:
            return
        record = {"ts": round(time.time(), 3), "time": time.strftime("%H:%M:%S"), "type": kind, **fields}
        with self._lock:
            try:
                line = json.dumps(record, ensure_ascii=False) + "\n"
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
            except (OSError, TypeError, ValueError) as exc:
                self.dropped += 1
                self.failing = True
                self.last_error = repr(exc)[:200]
                return
            self.failing = False

    def save_frame(self, name: str, image: np.ndarray) -> str | None:
        if not self.enabled:
            return None
        path = self.frames_dir / name
        try:
            save_jpeg(path, image)
        except Exception as exc:  # never let a disk problem stop the loop
            self.write("error", where="save_frame", error=repr(exc))
            return None
        return str(path)


def write_hp(match: dict[str, Any] | None) -> tuple[Any, int | None]:
    """(the newest end-of-game write's number, my health in it) from ``state["match"]``; (None, None) without."""
    m = match if isinstance(match, dict) else {}
    write = (m.get("last_write") or {}).get("write") if isinstance(m.get("last_write"), dict) else None
    me = m.get("me") if isinstance(m.get("me"), dict) else {}
    health = me.get("health")
    return write, (int(health) if isinstance(health, (int, float)) and not isinstance(health, bool) and health > 0 else None)


class LiveMonitor:
    def __init__(
        self,
        cfg: dict[str, Any],
        hub: Hub,
        setdata: SetData,
        get_sheets: Callable[[], Sheets],
        plan: PlanStore,
        ocr: OcrEngine | None = None,
        timeline: Timeline | None = None,
        games: GameRecorder | None = None,
        stats_path: Path | None = None,
        clientlog: ClientLog | None = None,
        strip: Any = None,
    ) -> None:
        """``strip``: a ``stripwin.StripController`` (cli.cmd_live makes one when strip.enabled and
        advisor.show_live), opened while a game is on (``_strip_step``); None = no strip."""
        self.cfg = cfg
        self.hub = hub
        self.setdata = setdata
        self.get_sheets = get_sheets
        self.plan = plan
        self.locales = tuple(cfg["set"]["locales"])
        self.matcher = AugmentMatcher(setdata.augments, locales=self.locales)
        self.ocr = ocr or OcrEngine(
            threads=int(cfg["ocr"]["threads"]),
            det_limit=int(cfg["ocr"]["det_limit"]),
            min_conf=float(cfg["ocr"]["min_conf"]),
            spin_when_busy=bool(cfg["ocr"].get("spin_during_offers", True)),
        )
        det = cfg["detect"]
        self.tracker = OfferTracker(confirm_frames=int(det["confirm_frames"]), release_s=float(det["release_s"]))
        tl = cfg["timeline"]
        self.timeline = timeline or Timeline(enabled=bool(tl["enabled"]))
        player = cfg.get("player") or {}
        self._unit_alias = unit_alias_map(setdata)
        self.games = games if games is not None else GameRecorder(
            override_puuid=player.get("puuid"), override_riot_id=player.get("riot_id"), unit_alias=self._unit_alias
        )
        self.clientlog = clientlog if clientlog is not None else ClientLog()  # TFT.log, read incrementally
        self.match = MatchState()  # the game in progress: ledger, newest end-of-game write, write count
        self.stats_path = stats_path  # None = data/stats.db
        self._last_game: dict[str, Any] | None = None
        self._save_offer_frames = bool(tl["save_offer_frames"])
        self._save_carousel_frames = bool(tl.get("save_carousel_frames", True))
        self._snapshot_every = float(tl["snapshot_every_s"] or 0)
        self.hud_reader = HudReader(self.ocr, setdata.champions, locales=self.locales)
        self._decision_stage: str | None = None
        self._pending_stage: str | None = None
        self._partial: tuple[str | None, int] = (None, 0)  # (stage, reads in a row without the gold or the level)
        self._hud_missed = False  # a "hud_partial" was logged in this game
        # which readings this game is giving (cloudpeak.readings): published as state["readings"]
        self.readings = ReadingHealth(HUD_MISS_READS)
        self._offers_seen = 0  # augment offers detected in this game
        self._log_phase: tuple[str | None, float] = (None, 0.0)  # TFT.log's phase and when the loop first saw it
        self._log_planning = False  # _planning() at the last HUD look: the witness of the marks and the picked augments
        self._round_seen_at = 0.0  # when a look last showed a round of a game (readings.round_on_screen)
        self._round_shown = False  # the last look did (the window capture's own check looks only after such a look)
        self._round_before = False  # the look before this one did (what this look's grab is judged after)
        self.last_hud: HudState | None = None
        self._hud_at = 0.0  # when last_hud was read (a stale stage is not passed on)
        self._show_advice = bool((cfg.get("advisor") or {}).get("show_live", True))
        self._hp: int | None = None  # last HP read this game; the player list is often covered
        self._hp_write: Any = None  # the end-of-game write that was newest when _hp was read (or taken from a write)
        self._advice: dict[str, Any] | None = None
        self.purchases = PurchaseTracker({c.id: c.cost or 1 for c in setdata.shop_champions()})
        # the HUD's gold reads of the game in progress (cloudpeak.handgold): purchases it confirms, sales it shows; each
        # record goes to the timeline (type "gold"), and the replay reads them back
        self.gold = GoldWatch()
        self._gold_said: tuple[Any, set[Any]] = (None, set())  # (game, the judgements of rises already in the timeline)
        self.bundle: dict[str, Any] | None = None
        self._bundle_thread: threading.Thread | None = None
        self._sync: dict[str, Any] = {"state": "idle", "error": None, "at": None}  # shown in the panel
        self._next_bundle_check = 0.0
        self.blitz: dict[str, Any] | None = None  # Blitz comp guides (cloudpeak.blitz), linked to MetaTFT comps
        self._blitz_thread: threading.Thread | None = None
        self._blitz_sync: dict[str, Any] = {"state": "idle", "error": None, "at": None}
        self._next_blitz_check = 0.0
        self._blitz_failures = 0  # consecutive failed refreshes (backoff)
        self._blitz_retry_at = 0.0  # no refresh before this time after a failure
        # 合奏 (cloudpeak.collab): op.gg's groups and numbers, refreshed as the Blitz comps (collab.refresh_hours, backing off
        # after a failure, the last copy kept); the groups the panel goes by (op.gg's, else the list bundled with the program)
        # and this game's group as the player gave it on the panel (cleared when the next game starts)
        self.collab_bundle: dict[str, Any] | None = None
        self.collab_groups: dict[str, Any] | None = None
        self.collab_choice = Choice()
        self._collab_thread: threading.Thread | None = None
        self._collab_sync: dict[str, Any] = {"state": "idle", "error": None, "at": None}
        self._next_collab_check = 0.0
        self._collab_failures = 0
        self._collab_retry_at = 0.0
        self._errors: dict[str, tuple[str, float]] = {}  # where -> (last error, when written)
        self._sheets_thread: threading.Thread | None = None
        self._sheets_sync: dict[str, Any] = {"state": "idle", "error": None, "at": None}  # TFT Academy re-import
        self._next_sheets_check = 0.0
        self._next_snapshot = 0.0
        self._lock = threading.Lock()  # guards tracker + _status (loop thread vs. web thread)
        self._status: dict[str, Any] = {
            "window": False,
            "visible": False,
            "black": False,
            "size": None,
            "ocr_ms": None,
            "message": "启动中",
        }
        self._last_content: dict[str, Any] | None = None
        self._publish_lock = threading.Lock()  # republish() is called from the loop and the web thread
        self._last_message = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # ---- panel blocks around one target comp (cloudpeak.panel)
        from .augments import AugmentPicks

        self.panel = Panel(target_cfg=cfg.get("target"))  # keeps the suggested target between publishes
        self.augment_picks = AugmentPicks(out_dir=getattr(self.games, "out_dir", None))
        self._picks_lock = threading.Lock()  # the loop (offers, screen picks) and the web thread (panel clicks)
        self._picks_handed: dict[str, tuple[Any, ...]] = {}  # game id -> the picks handed to the stats store
        self._target: dict[str, Any] | None = None  # the last published target comp
        self._target_line: dict[str, Any] | None = None  # the last published line about it (view.status)
        self._econ_plan: dict[str, Any] | None = None  # its levelling plan (econ.plan_for)
        self._match_content: dict[str, Any] | None = None  # the last state["match"]
        self._scout: dict[str, Any] | None = None  # the last scout block (strengths for the econ lobby)
        self._scout_write: Any = None  # write number of _scout_cur
        self._scout_cur: dict[str, Any] | None = None
        self._scout_prev: dict[str, Any] | None = None
        self._guides: tuple[int, Any] = (0, None)  # (id of the MetaTFT bundle, its comp guides): re-read with the bundle
        # ---- screen readers (cloudpeak.vision): last result per reader, read at config cadences
        self.vision_cfg: dict[str, Any] = dict(cfg.get("vision") or {})
        self._vision: dict[str, Any] = {"marks": None, "bench": None, "augments": None, "armory": None, "carousel": None}
        self._vision_next: dict[str, float] = {"bench": 0.0, "augments": 0.0, "armory": 0.0, "carousel": 0.0}
        self._carousel_saved = 0  # frames of the carousel on screen saved (timeline.save_carousel_frames), per carousel
        self._aug_read_at = 0.0  # when the picked-augment box was last looked at
        self._vision_game: Any = None  # the game the cached readings belong to
        self._aug_watch: dict[str, Any] | None = None  # after an offer closes: look for the new icon
        self._aug_count_before: int | None = None  # snapshot at first open, also for a resumed selection
        self._late: dict[str, Any] | None = None  # full readings in a row that were the same: {sig, n, stage}
        self._ui: dict[str, float | None] = {"carousel": None, "armory": None}  # last TFT.log screen open per kind
        self._ui_scan: tuple[int, int] = (0, 0)  # (id of the GameLog, events scanned)
        self._item_tm: dict[str, Any] = {}  # item icon templates (vision.prepare_item_icons), loaded in run()
        self._aug_tm: dict[str, Any] = {}  # augment glyph templates
        self._names: dict[str, str] = {}
        self._armory_matcher: Any = None
        self._carousel_icons: Any = None  # carousel.prepare_carousel_icons of the item icons, loaded in run()
        self._perf: dict[str, Any] = {"since": time.time(), "tick": [], "republish": [], "readers": {}, "blocks": {}}
        # ---- the strip window over the game (cloudpeak.stripwin)
        self.strip = strip
        self._game_win: Any = None  # the game window of the last tick (None: not found)
        self._game_visible = True  # the last tick could see the game (not minimized, not covered)
        self._black_since: float | None = None  # first look of the current run of black frames
        self._strip_over: Any = None  # the strip's frame box last reported outside vision.STRIP_RECT
        self._out_since: float | None = None  # when the player was first seen out in this game
        # the loop's own in-game check of the window capture (cloudpeak.autocap; capture.method auto), made in run()
        self.autocap: Any = None
        if strip is not None and getattr(strip, "on_event", None) is None:
            strip.on_event = lambda kind, **fields: self.timeline.write("strip", event=kind, **fields)
        # ---- the next opponent (cloudpeak.nextfoe): the fights' spell cues of the same TFT.log, its own reader; off
        # for a stand-in client log without a file (tests)
        from .nextfoe import FightLog

        log_path = getattr(getattr(self.clientlog, "tail", None), "path", None)
        self.fights: FightLog | None = FightLog(log_path) if log_path is not None else None
        self._fights_lock = threading.Lock()  # the loop polls, a web-thread publish reads
        self._foe_marks: dict[str, list[Any]] = {}  # round -> the slots the screen marked before it (None: not linked)
        self._foe_snaps: tuple[Any, list[dict[str, Any]]] = (None, [])  # (file signature, the game's writes)

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self.run, name="cloudpeak-live", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)
        if self.strip is not None:
            self.strip.shutdown()

    # ----------------------------------------------------------------- loop

    def run(self) -> None:
        cap = self.cfg["capture"]
        self.timeline.write(
            "session_start",
            set=self.setdata.set_key,
            patch=self.setdata.patch,
            augments=len(self.setdata.augments),
            vocabulary=len(self.matcher),
        )
        self._safe(self.load_stats_bundle, "stats_load")
        self._safe(self.check_sheets, "sheets_check")
        self._safe(self.load_blitz_bundle, "blitz_load")
        self._safe(self.load_collab_bundle, "collab_load")
        self._safe(self.backfill_games, "backfill")
        self._safe(self.load_icons, "icons")
        self._safe(self.republish, "publish")
        try:
            self.ocr.warm_up()
            # the screen grab is ScreenGrabber of this module (tests put a fake one in its place)
            say = lambda kind, **fields: self.timeline.write(kind, **fields)  # noqa: E731
            grabber = open_capture(self.cfg, on_event=say, screen=lambda: ScreenGrabber(), covering=self._strip_covering,
                                   strip=self._spot_strip, strip_off=strip_off(self.cfg, self.strip))
        except Exception as exc:
            self._set_status(message=f"启动失败：{exc!r}")
            self.timeline.write("error", where="startup", error=repr(exc))
            self._safe(self.republish, "publish")
            return
        try:
            self.autocap = open_autocheck(self.cfg, grabber, on_event=say)
        except Exception as exc:  # the check is a bonus: the screen grab works without it
            self.timeline.write("error", where="autocap", error=repr(exc))
        try:
            while not self._stop.is_set():
                started = time.perf_counter()
                try:
                    self._step(grabber)
                except Exception as exc:  # _step guards its parts; nothing may end the capture loop
                    self._error("loop", exc)
                with self._lock:
                    busy = self.tracker.active is not None
                interval = float(cap["interval_offer_s"] if busy else cap["interval_s"])
                self._stop.wait(rest_after(time.perf_counter() - started, interval))
        finally:
            if self.autocap is not None:
                self._safe(self.autocap.close, "autocap")
            grabber.close()
            self.timeline.write("session_end")

    def _step(self, grabber: Any) -> None:
        """One loop iteration. The screen, the client log and the data refreshes fail separately:
        a broken capture must not stop the game record (it does not need the screen), and the
        other way round."""
        t0 = time.perf_counter()
        try:
            self._tick(grabber)
        except Exception as exc:  # keep the loop alive; surface the problem in the panel
            self._set_status(message=f"内部错误：{exc!r}")
            self._error("tick", exc)
        self._set_status(tick_at=int(time.time() // TICK_EVERY_S * TICK_EVERY_S))  # coarse: no publish every second
        self._perf_add("tick", t0)
        try:
            self.poll_games()
        except Exception as exc:
            self._error("poll_games", exc)
        try:
            if time.time() >= self._next_bundle_check:
                self.load_stats_bundle()
            if time.time() >= self._next_sheets_check:
                self.check_sheets()
            if time.time() >= self._next_blitz_check:
                self.load_blitz_bundle()
            if time.time() >= self._next_collab_check:
                self.load_collab_bundle()
        except Exception as exc:
            self._error("refresh", exc)
        try:
            self.republish()
        except Exception as exc:  # a broken publish must not end the capture loop
            self._error("publish", exc)
        try:
            self._strip_step()
        except Exception as exc:
            self._error("strip", exc)

    def _error(self, where: str, exc: BaseException, every_s: float = ERROR_REPEAT_S) -> None:
        """Timeline error event; the same error from the same place again only once a minute (the loop
        runs every second and a persistent failure would fill the timeline)."""
        text = repr(exc)
        last = self._errors.get(where)
        now = time.time()
        if last is not None and last[0] == text and now - last[1] < every_s:
            return
        self._errors[where] = (text, now)
        self.timeline.write("error", where=where, error=text[:500])

    def _safe(self, fn: Any, where: str) -> None:
        try:
            fn()
        except Exception as exc:
            self.timeline.write("error", where=where, error=repr(exc))

    def _capture_status(self) -> dict[str, Any]:
        """``_status`` plus the timeline's dropped records while its writes fail (caller holds _lock)."""
        cap = dict(self._status)
        tl = self.timeline
        cap["timeline_dropped"] = tl.dropped
        if tl.failing:
            note = f"时间线写入失败，已丢 {tl.dropped} 条"
            msg = cap.get("message")
            cap["message"] = note if not msg or msg == MSG_OK else f"{msg}；{note}"
        return cap

    def _set_status(self, **fields: Any) -> None:
        with self._lock:
            self._status.update(fields)
        message = fields.get("message")
        if message and message != self._last_message:
            self._last_message = message
            self.timeline.write("status", message=message)

    def _strip_covering(self) -> Any:
        """Our strip's rect on screen while it covers the game (None without one): blanked in a screen grab."""
        covering = getattr(self.strip, "covering", None) if self.strip is not None else None
        return covering() if callable(covering) else None

    def _whole_strip(self) -> Any:
        """Our strip's rect while it is open, shown, not collapsed and on top of the game there (None otherwise): the
        window capture's own check and its spot check look for it there (cloudpeak.autocap.whole_strip)."""
        return whole_strip(self.strip)

    def _spot_strip(self) -> Any:
        """Our strip's rect for the capture's spot check of a window capture in use (capture.Capture's ``strip``): only
        after a look that showed a round of the game, as the window capture's own check looks only then - on a loading
        screen the picture under the strip can come close to the strip itself (cloudpeak.autocap's docstring: 89.6 %
        alike against SAME_MIN's 90 %), and a spot check that took it for the strip would undo a good verdict."""
        return self._whole_strip() if self._round_before else None

    def _game_on(self) -> Any:
        """The game in progress by the client's own log (its id), None when it names none."""
        with self._lock:
            return self.match.game_id if self.match.in_game else None

    def _autocap_look(self, win: Any, frame: Frame, visible: float, screen_ms: float, round_on: bool) -> None:
        """The look's screen grab to the window capture's own check (before the strip is blanked in it); ``round_on``:
        the look before showed a round of the game (its HUD)."""
        if self.autocap is not None:
            self._try("autocap", lambda: self.autocap.look(win, frame, game=self._game_on(), strip=self._whole_strip,
                                                           visible=visible, screen_ms=screen_ms, round_on=round_on))

    def _autocap_background(self, win: Any, visible: float) -> None:
        """Every look at the game window: the window capture's own check measures, while the game is covered and not
        in front, whether it keeps drawing so (it grabs nothing otherwise)."""
        if self.autocap is not None:
            self._try("autocap", lambda: self.autocap.background(win, game=self._game_on(), visible=visible))

    def _tick(self, grabber: Any) -> None:
        cap = self.cfg["capture"]
        # whether the last look showed a round of a game (its HUD): the window capture's own check looks only then;
        # this look says it again once its HUD is read (a look that reads none - no window, covered, black, an
        # offer up - shows none)
        round_before, self._round_shown = self._round_shown, False
        self._round_before = round_before
        win = find_game_window(tuple(cap["window_titles"]), tuple(cap["window_classes"]))
        self._game_win = win
        now = time.time()
        if win is None:
            self._black_since = None
            self._set_status(window=False, visible=False, black=False, size=None, ocr_ms=None, message=MSG_NO_WINDOW)
            self._feed(None, now, None)  # the game is gone: let an open offer time out
            return
        # A covered game (another window in front) is not read: a screen grab would read that other window. A
        # window capture would not, and reads it once the in-game check found the game drawing while it is not in
        # front (capture.Capture.reads_covered, brought up to date for this window first: a verdict holds for a
        # window like the one checked); the strip still steps aside then (_strip_step).
        refresh = getattr(grabber, "refresh", None)
        if callable(refresh) and not win.minimized:
            refresh(win)
        shown = 0.0 if win.minimized else visible_fraction(win)
        visible = not win.minimized and shown >= float(cap["min_visible"])
        # the window capture's own check measures whether a covered game keeps drawing: it grabs it while it is covered
        # and not in front (that frame is not read either), and starts over when the game comes out
        self._autocap_background(win, shown)
        if win.minimized or not (visible or getattr(grabber, "reads_covered", False)):
            # we cannot see the game; keep whatever was showing rather than guessing
            self._game_visible = False
            self._black_since = None
            self._set_status(window=True, visible=False, black=False, size=[win.width, win.height], message=MSG_HIDDEN)
            return
        self._game_visible = visible
        t_grab = time.perf_counter()
        frame = grabber.grab(win)
        if frame.method == "screen" and visible:  # our strip still in it, as the check needs it
            self._autocap_look(win, frame, shown, (time.perf_counter() - t_grab) * 1000, round_before)
        stale = frame.age > STALE_S  # a window capture of a game that has stopped drawing: no picture of it now
        if stale or (not visible and frame.method != "window"):  # covered, and the window capture gave way to the screen
            self._black_since = None
            self._set_status(window=True, visible=False, black=False, size=[win.width, win.height], message=MSG_STALE if stale else MSG_HIDDEN)
            return
        self._blank_strip(frame, win)
        if frame.is_black:
            # Nothing to read in a black frame. A fade (between rounds, at a game's end, while the next one
            # loads) is black for a look or so; only frames black for capture.black_confirm_s are a black
            # capture (exclusive fullscreen) and said on the panel.
            if self._black_since is None:
                self._black_since = now
            if now - self._black_since >= float(cap.get("black_confirm_s", 0.0)):
                self._set_status(window=True, visible=True, black=True, size=[win.width, win.height], message=MSG_BLACK)
            return
        self._black_since = None
        status: dict[str, Any] = {}
        busy = getattr(self.ocr, "busy", None)
        if callable(busy):  # an open offer is read every interval_offer_s: warm (spinning) OCR threads
            busy(self.tracker.active is not None)
        if self.tracker.active is None and self.cfg["detect"].get("skip_when_hud", True) and self.hud_reader.gold_visible(frame.image):
            offer = None  # the HUD is up (its gold coin): no offer on screen, the offer read is skipped
        else:
            t0 = time.perf_counter()
            _lines, offer = analyze_image(frame.image, self.ocr, self.matcher, self.cfg)
            # coarse on purpose: avoids a panel update every tick
            status["ocr_ms"] = int(round((time.perf_counter() - t0) * 1000.0 / 100.0) * 100)
        self._set_status(window=True, visible=True, black=False, size=[win.width, win.height], message=MSG_OK, **status)
        self._feed(offer, frame.ts, frame)
        if offer is None and self.tracker.active is None:
            raw = self.hud_reader.read(frame.image)
            self._round_shown = bool(self._try("round_shown", lambda: round_on_screen(raw), False))
            self.last_hud = self._with_level(self._with_known_hp(raw))
            self._hud_at = time.time()
            self._try("readings", lambda: self._observe_hud(raw, self.last_hud, frame.image, now))
            self._update_advice(self.last_hud)
            with self._lock:
                bought = self.purchases.update(self.last_hud)
            if bought:
                self.timeline.write("purchase", stage=self.last_hud.stage, units=bought, gold=self.last_hud.gold)
            hud_now = self.last_hud
            self._try("gold", lambda: self.gold_look(hud_now, frame.ts))
            self._decision_point(self.last_hud, frame)
            self.read_vision(frame.image, self.last_hud, now)
        if self._snapshot_every > 0 and now >= self._next_snapshot:
            self._next_snapshot = now + self._snapshot_every
            self.timeline.save_frame(f"snap-{time.strftime('%H%M%S')}.jpg", frame.image)

    def _with_known_hp(self, hud: HudState) -> HudState:
        """Fill a missing HP with the last one read in this game (reset when a new game starts), or with my health
        in an end-of-game write newer than that read when it is lower (``write_hp``): the HUD read 18 for six rounds
        of a real game (2026-11-26, 4-7 to 5-6) while the writes said 7, and the calls said one loss was left."""
        opening = bool(hud.stage and hud.stage.startswith("1-"))
        if opening:  # a new game: the last game's HP and writes do not count
            self._hp, self._hp_write = None, None
        write, health = (None, None) if opening else write_hp(self._match_content)
        if hud.hp is not None:
            self._hp, self._hp_write = hud.hp, write
            return hud
        if health is not None and write is not None and write != self._hp_write and (self._hp is None or health < self._hp):
            self._hp, self._hp_write = health, write
        return replace(hud, hp=self._hp) if self._hp is not None else hud

    def _with_level(self, hud: HudState) -> HudState:
        """A missing level from the shop odds bar and the XP bar (``econ.resolve_level``; a HUD read by
        ``perceive.parse_hud`` has it already, with its source). Both games of 2026-11-26 logged no decision
        point although stage and gold were read (42 purchases): the level was missing in every round, so there
        was no econ call from the HUD and nothing for the review."""
        if hud.level is not None or not hud.stage:
            return hud
        level, source = resolve_level(None, False, hud.odds, hud.xp)
        return replace(hud, level=level, level_source=source) if level is not None else hud

    # ------------------------------------------------------------ the gold (cloudpeak.handgold)

    def gold_look(self, hud: HudState, at: float) -> None:
        """One HUD read's gold, for the game in progress by the client log: a change (or the first read after a
        pause) is a record, kept and written to the timeline."""
        rec = self.gold.look(self._game_on(), at, hud.stage, hud.gold, hud.level, shop=list(hud.shop or []), xp=hud.xp)
        if rec is not None:
            self.timeline.write("gold", **rec)

    def _gold_input(self, now: float) -> dict[str, Any] | None:
        """``PanelInput.gold``: this game's gold records and the ledger's events (None without a readable log)."""
        if not (self.match.in_game and self.match.log_available) or self.match.game_id is None:
            return None
        records = list(self.gold.records) if self.gold.game == self.match.game_id else []
        return {"records": records, "events": list(self.match.events), "now": now}

    def _write_gold_said(self) -> None:
        """Each rise of the gold the panel judged (``Panel.last["gold"]``), to the timeline once per judgement (again
        when a later build judges it otherwise - a purchase confirmed since, a round begun): "sale" (``units``: every
        unit it may be the sale of; ``sold``: those every way to explain it sells; ``sure``: sold and nothing else
        named) or "gold_rise" (no way: no unit in hand sells for it)."""
        said = (self.panel.last or {}).get("gold") or {}
        game = self.match.game_id
        if self._gold_said[0] != game:
            self._gold_said = (game, set())
        for r in said.get("rises") or []:
            key = (r["at"], tuple(r.get("units") or ()), tuple(tuple(s) for s in r.get("sold") or ()), bool(r.get("sure")), r.get("why"))
            if key in self._gold_said[1]:
                continue
            self._gold_said[1].add(key)
            kind = "sale" if r.get("units") else "gold_rise"
            self.timeline.write(kind, stage=r.get("stage"), units=list(r.get("units") or []), sold=list(r.get("sold") or []),
                                sure=bool(r.get("sure")), why=r.get("why"), gold_before=r.get("before"), gold_after=r.get("after"),
                                value=r.get("surplus"), values=list(r.get("surpluses") or []), at=r.get("at"), since=r.get("since"))

    # ------------------------------------------------------------ reading health

    def _planning(self, now: float) -> bool:
        """The client's own log says the planning phase is on (and has been for PLANNING_SETTLE_S) with no
        carousel, armory or offer open and the player in the game: the bottom bar is on screen."""
        phase = self.match.phase if self.match.in_game else None
        if phase != self._log_phase[0]:
            self._log_phase = (phase, now)
        if phase != PLANNING_PHASE or now - self._log_phase[1] < PLANNING_SETTLE_S:
            return False
        return self.tracker.active is None and not any(self._screens(now).values()) and not player_out(self._match_content)

    def _observe(self, obs: Observation, stage: str | None, image: np.ndarray | None = None, seen: dict[str, Any] | None = None) -> None:
        """One look at one reading (``readings.ReadingHealth.observe``). A reading that becomes missing (never
        read in this game, expected HUD_MISS_READS looks in a row) is written to the timeline once, with the
        frame and ``seen`` (what the look did read); so is its coming back."""
        key, expected, read, via = obs
        try:
            with self._lock:
                event = self.readings.observe(key, expected, read, stage, via)
        except Exception as exc:  # the count is a report on the readers: it must never stop one
            self._error("readings", exc)
            return
        if event == "missing":
            saved = self.timeline.save_frame(f"miss-{key}-{stage or 'x'}-{time.strftime('%H%M%S')}.jpg", image) if image is not None else None
            self.timeline.write("reading_missing", reading=key, name=BY_KEY[key].name, stage=stage, reads=self.readings.miss_reads, frame=saved,
                                **({"seen": seen} if seen else {}))
        elif event == "back":
            self.timeline.write("reading_back", reading=key, name=BY_KEY[key].name, stage=stage)

    def _observe_hud(self, raw: HudState, hud: HudState, image: np.ndarray | None, now: float) -> None:
        """Every HUD reading of one look: ``raw`` as read from the screen, ``hud`` with the HP filled in."""
        with self._lock:
            restart = self.readings.stage(raw.stage)
        if restart:  # 1-x after a later stage and nothing announced the new game (TFT.log unreadable)
            self._reset_readings(self._vision_game)
            self.readings.stage(raw.stage)
        planning = self._log_planning = self._planning(now)
        # what this look did read, for the record of a reading that goes missing on it
        seen = {"bar": [k for k, v in raw.bar().items() if v], "level_text": raw.level_text, "planning_by_log": planning}
        if round_on_screen(raw):
            self._round_seen_at = now
        # the client log against the screen: a round of a game is on and TFT.log names no game in progress
        self._observe(game_observation(raw, self.match.log_available and self.match.in_game), raw.stage, None,
                      {**seen, "log_readable": bool(self.match.log_available)})
        for obs in hud_observations(hud, planning=planning, screen_hp=raw.hp is not None, offers_seen=self._offers_seen,
                                    first_stage=self.readings.first_stage):
            self._observe(obs, raw.stage, image, seen)
        if any(raw.bar().values()):  # the bar is up: the badge's number against the odds bar and the XP bar
            with self._lock:
                event = self.readings.conflict("level", raw.level_conflict is not None, raw.stage)
            if event == "conflict":  # the first of this game: the frame and both sides, for the record
                saved = self.timeline.save_frame(f"conflict-level-{raw.stage or 'x'}-{time.strftime('%H%M%S')}.jpg", image) if image is not None else None
                self.timeline.write("reading_conflict", reading="level", name=BY_KEY["level"].name, stage=raw.stage, level=raw.level,
                                    source=raw.level_source, text=raw.level_text, conflict=raw.level_conflict, frame=saved)

    def _log_lost(self, now: float) -> bool:
        """The screen shows a game that the client log does not name: the reading "log" is missing and a look
        showed a round of a game within OFFER_HUD_S (a carousel or an offer hides the bar for less; once the
        game has left the screen for longer the notice has nothing to be about)."""
        return "log" in self.readings.missing() and now - self._round_seen_at < OFFER_HUD_S

    def _readings_summary(self, now: float) -> dict[str, Any] | None:
        """``ReadingHealth.summary()`` as published: the client log is named only while ``_log_lost``."""
        summary = self.readings.summary()
        if not summary or self._log_lost(now) or not any(m["key"] == "log" for m in summary["missing"]):
            return summary
        rest = {**summary, "missing": [m for m in summary["missing"] if m["key"] != "log"]}
        return rest if rest["missing"] or rest["derived"] or rest.get("conflicts") else None

    def _reset_readings(self, game_id: Any) -> None:
        """A game is over (or another began): its per-reading tallies go to the timeline, the count starts again."""
        with self._lock:
            tallies = self.readings.reset()
            self._offers_seen = 0
        if tallies:
            self.timeline.write("readings", game_id=game_id, readings=tallies)

    def _econ_call(self, hud: HudState) -> Any:
        """The level / roll / save call by the target comp's levelling plan and the lobby (b4)."""
        with self._lock:
            plan, match, scout = self._econ_plan, self._match_content, self._scout
        lobby, _ = econ_lobby(hud, match, scout)
        return econ_call(hud, plan, lobby)

    def _econ_call_dict(self, hud: HudState) -> dict[str, Any] | None:
        """``_econ_call`` as a dict, None after a (rate-limited) timeline error: a broken call must not
        stop the purchases, the decision point and the screen readers of the same tick."""
        try:
            return self._econ_call(hud).to_dict()
        except Exception as exc:
            self._error("econ_call", exc)
            return None

    def _update_advice(self, hud: HudState) -> None:
        """Live econ call from the latest fully read HUD (shown in the panel when advisor.show_live)."""
        if not hud.stage or hud.gold is None or hud.level is None:
            return
        call = self._econ_call_dict(hud)
        with self._lock:
            self._advice = {
                "stage": hud.stage,
                "gold": hud.gold,
                "level": hud.level,
                "xp": hud.xp,
                "hp": hud.hp,
                "call": call,  # None: the panel falls back to the econ block's call
            }

    def _hud_miss(self, hud: HudState, frame: Frame | None) -> None:
        """The HUD's stage was read but its gold or level was not (even from the odds / XP bar), so the round
        gets no decision point and no econ call: said once per game with what OCR read around the level / XP
        and gold boxes and the frame, so a changed HUD (a client patch) shows in the timeline."""
        if self._hud_missed:
            return
        self._hud_missed = True
        lines = []
        if frame is not None:
            h, w = frame.image.shape[:2]
            for ln in (getattr(self.hud_reader, "last_lines", None) or {}).get("bottom") or []:
                x0, y0, x1, y1 = ln.box
                cx, cy = (x0 + x1) / 2 / w, (y0 + y1) / 2 / h
                if 0.78 <= cy <= 0.88 and cx <= 0.6:
                    lines.append({"text": ln.text, "cx": round(cx, 3), "cy": round(cy, 3)})
        saved = self.timeline.save_frame(f"hud-miss-{hud.stage}-{time.strftime('%H%M%S')}.jpg", frame.image) if frame is not None else None
        self.timeline.write("hud_partial", stage=hud.stage, missing=[k for k in ("gold", "level") if getattr(hud, k) is None],
                            hud={k: getattr(hud, k) for k in ("gold", "level", "level_text", "level_conflict", "xp", "odds")}, lines=lines[:12], frame=saved)

    def _decision_point(self, hud: HudState, frame: Frame | None) -> None:
        """At the first fully read frame of each new round, log the HUD and the call for the post-game review.
        A round whose reads have the stage and the gold but never the level (HUD_MISS_READS in a row) is
        logged without it (the call then rests on the HP alone)."""
        if not hud.stage:
            return
        if hud.gold is None or hud.level is None:
            # only while the bottom bar is on screen (one of its readings was read): the stage alone is a carousel,
            # the 1-2 round or a full-screen panel, where there is no gold and no level to miss. Without this the
            # one "hud_partial" of a game went to its first carousel.
            if hud.stage != self._decision_stage and any(hud.bar().values()):
                n = self._partial[1] + 1 if self._partial[0] == hud.stage else 1
                self._partial = (hud.stage, n)
                if n == HUD_MISS_READS:
                    self._hud_miss(hud, frame)
                    if hud.gold is not None:
                        self._write_decision(hud, frame)
            return
        self._partial = (None, 0)
        if hud.stage == self._decision_stage:
            self._pending_stage = None
            return
        if hud.stage != self._pending_stage:
            self._pending_stage = hud.stage  # a one-frame misread must not open a decision point
            return
        self._write_decision(hud, frame)

    def _write_decision(self, hud: HudState, frame: Frame | None) -> None:
        self._pending_stage = None
        self._decision_stage = hud.stage
        call = self._econ_call_dict(hud)  # None: the review shows the point without a call
        with self._lock:
            plan = self._econ_plan
            target = self._target
            status = self._target_line or {}
        saved = None
        if frame is not None and self._save_offer_frames:
            saved = self.timeline.save_frame(f"round-{hud.stage}-{time.strftime('%H%M%S')}.jpg", frame.image)
        lead = (target or {}).get("lead") or {}
        self.timeline.write(
            "decision", stage=hud.stage, hud=hud.to_dict(), call=call, frame=saved, shown=self._show_advice,
            plan={k: plan.get(k) for k in ("source", "comp_id", "type")} if plan else None,
            # the target shown at this point (locked or suggested), its lead, what the line about it said (view.status's
            # state) and whether anything of the board was sunk in it: target switches and what the screen said can be
            # counted from the timeline even when the comp has no levelling plan
            target={"key": target.get("key"), "name": target.get("name"), "pinned": bool(target.get("pinned")),
                    "lock": target.get("lock"), "lead": lead.get("state"), "gap": lead.get("gap"), "status": status.get("state"),
                    "committed": ((target.get("commit") or {}).get("held"))} if target else None,
        )

    def _feed(self, offer: Offer | None, ts: float, frame: Frame | None) -> None:
        hud = self.last_hud  # read between selections: a selection hidden for long resumes in its round
        stage = hud.stage if hud is not None and time.time() - self._hud_at < HUD_FRESH_S else None
        with self._lock:
            event = self.tracker.update(offer, ts, stage=stage)
        if not event:
            return
        names = self.setdata.augment_by_id()
        options = [
            {
                "id": m.augment_id,
                "name": names[m.augment_id].name(self.locales[0]) if m.augment_id in names else "",
                "ocr_text": m.ocr_text,
                "score": m.score,
            }
            for m in event["offer"].options
        ]
        saved = None
        if frame is not None and self._save_offer_frames and event["type"] != "offer_close":
            saved = self.timeline.save_frame(f"offer-{event['seq']:02d}-{time.strftime('%H%M%S')}.jpg", frame.image)
        self.timeline.write(event["type"], seq=event["seq"], options=options, frame=saved, offer_id=event.get("offer_id"),
                            rerolled=event.get("rerolled"), resumed=event.get("resumed"),
                            tier=getattr(event["offer"], "tier", None), tier_source=getattr(event["offer"], "tier_source", None))
        self._record_offer(event, ts)

    # -------------------------------------------------------------- publish

    def load_stats_bundle(self) -> None:
        """Load the cached MetaTFT bundle; refresh it in the background when missing or older than
        ext.refresh_hours (0 = never: only `stats --sync` / `setup` download it)."""
        from .extstats import load_bundle

        self._next_bundle_check = time.time() + BUNDLE_RECHECK_S
        if self._bundle_thread and self._bundle_thread.is_alive():
            return
        bundle = load_bundle(self.setdata.set_key)
        tanks.apply(bundle, None, self.setdata)  # its comps' main tanks built by their statistics (the Blitz comps: at their load)
        with self._lock:
            if bundle is not None:
                self.bundle = bundle
            current = self.bundle
        max_age = float((self.cfg.get("ext") or {}).get("refresh_hours", 6) or 0) * 3600
        try:
            age = time.time() - float((current or {}).get("fetched_at") or 0)
        except (TypeError, ValueError):
            age = max_age + 1
        if max_age > 0 and (current is None or age > max_age):
            self._bundle_thread = threading.Thread(target=self._refresh_bundle, args=(max_age,), name="cloudpeak-stats", daemon=True)
            self._bundle_thread.start()

    def _refresh_bundle(self, max_age: float) -> None:
        from .extstats import ExtError, Fetcher, sync_metatft
        from .stats import StatsDB

        self.timeline.write("status", message="正在同步 MetaTFT 统计")
        with self._lock:
            self._sync = {"state": "running", "error": None, "at": time.time()}
        self._safe(self.republish, "publish")
        state: dict[str, Any]
        try:
            db = StatsDB(self.stats_path)
            try:
                res = sync_metatft(self.setdata, db, Fetcher(max_age_s=max_age), log=lambda m: None)
            finally:
                db.close()
            tanks.apply(res["bundle"], None, self.setdata)
            with self._lock:
                self.bundle = res["bundle"]
            self.timeline.write("stats_sync", counts=res["counts"])
            state = {"state": "ok", "error": None, "at": time.time()}
        except Exception as exc:  # any failure: keep the old bundle, show it, retry on the next check
            self.timeline.write("error", where="stats_sync", error=repr(exc))
            msg = str(exc) if isinstance(exc, ExtError) else f"{type(exc).__name__}: {exc}"
            state = {"state": "error", "error": msg[:200], "at": time.time()}
        with self._lock:
            self._sync = state
        self._safe(self.republish, "publish")

    def load_blitz_bundle(self) -> None:
        """Load the cached Blitz comps (re-linked to the current MetaTFT comps); refresh them in
        the background when missing or older than blitz.refresh_hours. A failed refresh keeps them."""
        from .blitz import link_metatft, load_blitz

        self._next_blitz_check = time.time() + BUNDLE_RECHECK_S
        cfg = self.cfg.get("blitz") or {}
        hours = float(cfg.get("refresh_hours", 6) or 0)
        if self._blitz_thread and self._blitz_thread.is_alive():
            return
        blitz = load_blitz(self.setdata.set_key)
        with self._lock:
            bundle = self.bundle
            metatft = (bundle or {}).get("comps")
        if blitz is not None:
            link_metatft(blitz["comps"], metatft)
            tanks.apply(bundle, blitz, self.setdata)  # main tanks by the bundle's statistics (its comps already: at its load)
            with self._lock:
                self.blitz = blitz
        try:
            age = time.time() - float((blitz or {}).get("fetched_at") or 0)
        except (TypeError, ValueError):
            age = float("inf")
        if hours > 0 and (blitz is None or age > hours * 3600) and time.time() >= self._blitz_retry_at:
            self._blitz_thread = threading.Thread(target=self._refresh_blitz, args=(dict(cfg), metatft), name="cloudpeak-blitz", daemon=True)
            self._blitz_thread.start()

    def _refresh_blitz(self, cfg: dict[str, Any], metatft: list[dict[str, Any]] | None) -> None:
        from .blitz import BlitzError, sync_blitz

        with self._lock:
            self._blitz_sync = {"state": "running", "error": None, "at": time.time()}
        state: dict[str, Any]
        try:
            blitz = sync_blitz(self.setdata, cfg, metatft_comps=metatft, log=lambda m: None)
            with self._lock:
                bundle = self.bundle
            tanks.apply(bundle, blitz, self.setdata)
            with self._lock:
                self.blitz = blitz
            self.timeline.write("blitz_sync", query=blitz["query"], comps=len(blitz["comps"]), linked=blitz["metatft_linked"], note=blitz["note"])
            state = {"state": "ok", "error": None, "at": time.time()}
            self._blitz_failures, self._blitz_retry_at = 0, 0.0
        except Exception as exc:  # keep the cached comps, show the problem, retry later (backing off)
            self.timeline.write("error", where="blitz_sync", error=repr(exc))
            msg = str(exc) if isinstance(exc, BlitzError) else f"{type(exc).__name__}: {exc}"
            self._blitz_failures += 1
            wait = min(BUNDLE_RECHECK_S * 2 ** (self._blitz_failures - 1), BLITZ_BACKOFF_MAX_S)
            self._blitz_retry_at = time.time() + wait
            state = {"state": "error", "error": msg[:200], "at": time.time(), "retry_at": round(self._blitz_retry_at)}
        with self._lock:
            self._blitz_sync = state
        self._safe(self.republish, "publish")

    def load_collab_bundle(self) -> None:
        """Load op.gg's cached 合奏 groups (else the list bundled with the program); refresh them in the background when
        missing or older than collab.refresh_hours. A failed refresh keeps them (as the Blitz comps)."""
        from .collab import group_list, load_collab

        self._next_collab_check = time.time() + BUNDLE_RECHECK_S
        hours = float((self.cfg.get("collab") or {}).get("refresh_hours", 6) or 0)
        if self._collab_thread and self._collab_thread.is_alive():
            return
        bundle = load_collab(self.setdata.set_key)
        groups = group_list(self.setdata.set_key, bundle)
        with self._lock:
            self.collab_bundle, self.collab_groups = bundle, groups
        try:
            age = time.time() - float((bundle or {}).get("fetched_at") or 0)
        except (TypeError, ValueError):
            age = float("inf")
        if hours > 0 and (bundle is None or age > hours * 3600) and time.time() >= self._collab_retry_at:
            self._collab_thread = threading.Thread(target=self._refresh_collab, name="cloudpeak-collab", daemon=True)
            self._collab_thread.start()

    def _refresh_collab(self) -> None:
        from .collab import CollabError, group_list, sync_collab

        with self._lock:
            self._collab_sync = {"state": "running", "error": None, "at": time.time()}
        state: dict[str, Any]
        try:
            bundle = sync_collab(self.setdata, log=lambda m: None)
            with self._lock:
                self.collab_bundle, self.collab_groups = bundle, group_list(self.setdata.set_key, bundle)
            self.timeline.write("collab_sync", groups=len(bundle["groups"]), patch=bundle.get("patch"), updated=bundle.get("updated"),
                                check=bundle.get("check"))
            state = {"state": "ok", "error": None, "at": time.time()}
            self._collab_failures, self._collab_retry_at = 0, 0.0
        except Exception as exc:  # keep the last groups, show the problem, retry later (backing off)
            self.timeline.write("error", where="collab_sync", error=repr(exc))
            msg = str(exc) if isinstance(exc, CollabError) else f"{type(exc).__name__}: {exc}"
            self._collab_failures += 1
            wait = min(BUNDLE_RECHECK_S * 2 ** (self._collab_failures - 1), BLITZ_BACKOFF_MAX_S)
            self._collab_retry_at = time.time() + wait
            state = {"state": "error", "error": msg[:200], "at": time.time(), "retry_at": round(self._collab_retry_at)}
        with self._lock:
            self._collab_sync = state
        self._safe(self.republish, "publish")

    def collab_act(self, body: dict[str, Any]) -> dict[str, Any]:
        """A 合奏 action from the panel (``collab.Choice.act``: raises ValueError for a bad one); the state is built again."""
        with self._lock:
            groups = self.collab_groups
        view = self.collab_choice.act(body, groups)
        self.timeline.write("collab_pick", game_id=self.match.game_id, seen=view["seen"], chosen=view["chosen"], auto=view["auto"])
        self._safe(self.republish, "publish")
        return view

    def check_sheets(self) -> None:
        """Re-import the TFT Academy lists in the background when the last check is older than
        sheets.refresh_hours. The panel picks the new YAML up through ``get_sheets``."""
        self._next_sheets_check = time.time() + BUNDLE_RECHECK_S
        hours = float((self.cfg.get("sheets") or {}).get("refresh_hours", 12) or 0)
        if hours <= 0 or (self._sheets_thread and self._sheets_thread.is_alive()):
            return
        from .importers import last_checked

        if time.time() - last_checked(self.setdata.set_key) < hours * 3600:
            return
        self._sheets_thread = threading.Thread(target=self._refresh_sheets, args=(hours * 3600,), name="cloudpeak-sheets", daemon=True)
        self._sheets_thread.start()

    def _refresh_sheets(self, max_age: float) -> None:
        from .importers import refresh_academy

        with self._lock:
            self._sheets_sync = {"state": "running", "error": None, "at": time.time()}
        state: dict[str, Any]
        try:
            res = refresh_academy(self.setdata, max_age, log=lambda m: None)
            if res is not None:
                self.timeline.write(
                    "sheets_sync", changed=res["changed"], rated=res["rated"], staged=res["staged"],
                    comps=res["comps"], academy_updated=res["academy_updated"],
                )
            state = {"state": "ok", "error": None, "at": time.time()}
        except Exception as exc:  # keep the sheets on disk; the next check retries
            self.timeline.write("error", where="sheets_sync", error=repr(exc))
            state = {"state": "error", "error": f"{type(exc).__name__}: {exc}"[:200], "at": time.time()}
        with self._lock:
            self._sheets_sync = state
        self._safe(self.republish, "publish")

    def backfill_games(self) -> None:
        """Record games the client logs show finished while the monitor was not running, and bring the
        stats store's matches up to the recorded results (``refresh_stats_matches``)."""
        added = self.games.backfill()
        if added:
            self.timeline.write("backfill", games=[{k: g.get(k) for k in ("game_id", "placement", "source")} for g in added])
        self._safe(self.refresh_stats_matches, "stats_refresh")
        resume = getattr(self.games, "resume", None) or {}
        if resume:  # the game in TFT.log began before a client restart: its first part is in a backup log
            self.clientlog.poll()
            game = self.clientlog.current
            if game is not None and game.game_id in resume and self.clientlog.prepend(resume[game.game_id]):
                self.timeline.write("resume", game_id=game.game_id, events=len(resume[game.game_id].events))

    def refresh_stats_matches(self) -> None:
        """Replace stats-store matches whose recorded result (``logs/games/<id>.json``) is a later record
        of the game (``stats.eog_supersedes``): earlier versions stored a game's start-of-game write as
        the match and kept it when the real end was recorded. Matches the store lacks are not added here
        (``poll_games`` adds each game it records; ``python -m cloudpeak stats`` loads all)."""
        from .stats import DB_PATH, StatsDB, ingest_eog_files

        records, out_dir = getattr(self.games, "games", None), getattr(self.games, "out_dir", None)
        if records is None or out_dir is None or not Path(self.stats_path or DB_PATH).exists():
            return
        files = [f for f in (Path(out_dir) / f"{g.get('game_id')}.json" for g in records()) if f.exists()]
        if not files:
            return
        changes: list[dict[str, Any]] = []
        db = StatsDB(self.stats_path)
        try:
            ingest_eog_files(db, files, self._unit_alias, getattr(self.games, "local_puuid", None), stored_only=True, changes=changes)
        finally:
            db.close()
        if changes:
            self.timeline.write("stats_refresh", matches=changes)

    def poll_games(self) -> dict[str, Any] | None:
        """Follow the client log, keep each end-of-game write, refresh the match state, record a
        finished game (final write or the log's end-of-game marker) and log it on the timeline."""
        self.clientlog.poll()
        if self.fights is not None:
            try:
                with self._fights_lock:
                    self.fights.poll()
            except Exception as exc:  # the next-opponent block only; the rest of the poll goes on
                self._error("nextfoe_log", exc)
        self._scan_screens()
        fresh = self.last_hud is not None and time.time() - self._hud_at < HUD_FRESH_S
        summary = self.games.poll(log=self.clientlog, stage=self.last_hud.stage if fresh else None)
        with self._lock:
            self.match.update(self.clientlog, self.games, self._unit_alias)
            gid = self.match.game_id
        if gid != self._vision_game:
            self._new_game(gid)
        if summary is None:
            return None
        self._last_game = {
            k: summary.get(k) for k in ("game_id", "placement", "placement_range", "queue", "ranked", "ended_at_text")
        }
        with self._lock:
            self.purchases.reset()
        # a later record of a game already recorded (final write, then the player left) is no new game
        kind = "game_update" if summary.get("supersedes") else "game_end"
        self.timeline.write(kind, **{k: v for k, v in summary.items() if k != "final_board"})
        if valid_placement(summary.get("placement")) is not None:  # else the picks wait: a later record may bring it
            self._finish_picks(summary.get("game_id"))
        if summary.get("source") != "eog":
            return summary  # known from the log only: no boards to add
        try:  # every finished lobby adds 8 boards (units, stars, items, placements) to the local stats store
            from .stats import StatsDB, ingest_eog_files

            raw = self.games.out_dir / f"{summary['game_id']}.json"
            db = StatsDB(self.stats_path)
            try:
                ingest_eog_files(db, [raw], self._unit_alias, self.games.local_puuid)
            finally:
                db.close()
        except Exception as exc:  # stats are a bonus; never break the loop over them
            self.timeline.write("error", where="stats_ingest", error=repr(exc))
        return summary

    def _blank_strip(self, frame: Frame, win: Any) -> None:
        """A screen grab has our strip window in it: its rect is painted black before any reader or the black
        check sees the frame, and a strip reaching past vision.STRIP_RECT (another scale, a bigger or moved strip
        in config.yaml) hides game screen some reader may need: said once per rect in the timeline and as
        capture.strip_over (the full view shows it). A window capture (frame.method "window") is the game's own
        content, without the strip: nothing is painted and nothing is said, wherever the strip is - what it
        hides then is hidden from the player only, which the keep-out zone still guards (stripwin.game_rect).
        capture.strip_small: the strip's smallest text in physical px while the game window is under 1080 lines
        (the strip shrinks with it and is hard to read), else None, whichever the capture."""
        from .vision import STRIP_RECT

        rect = self._strip_covering() if frame.method == "screen" else None
        box = blank_rect(frame.image, rect, (win.left, win.top)) if rect else None
        sx0, sy0, sx1, sy1 = STRIP_RECT
        t = STRIP_KEEP_OUT_TOL
        over = box is not None and (box[0] < sx0 - t or box[1] < sy0 - t or box[2] > sx1 + t or box[3] > sy1 + t)
        if over and box != self._strip_over:
            self.timeline.write("strip", event="outside_keep_out", box=[round(v, 4) for v in box], keep_out=list(STRIP_RECT))
        self._strip_over = box if over else None
        small = getattr(self.strip, "small_text", None) if self.strip is not None else None
        self._set_status(strip_over=bool(over), strip_small=small() if callable(small) else None)

    def _new_game(self, game_id: Any) -> None:
        """The current game changed (or ended): readings of the old one no longer apply."""
        self._reset_readings(self._vision_game)
        with self._lock:
            self._vision_game = game_id
            self._vision = {"marks": None, "bench": None, "augments": None, "armory": None, "carousel": None}
            self._aug_watch = self._late = None
            self._aug_count_before = None
            self._scout_write = self._scout_cur = self._scout_prev = None
            self._foe_marks = {}
            self._out_since = None
            self._hud_missed, self._partial = False, (None, 0)
        self.collab_choice.new_game(game_id)  # a group chosen in the game before is cleared once this one starts
        if self.strip is not None:
            self.strip.new_game()

    def _strip_step(self, now: float | None = None) -> None:
        """The strip is open while a game is on and its window is there; it closes when the game ends,
        STRIP_OUT_CLOSE_S after the player is out, or when the game window goes (the controller only
        acts on a change; a strip closed from outside stays closed until the next game). It is open too
        while the screen shows a game that the client log does not name (the reading "log" is missing and a
        look showed a round within OFFER_HUD_S, which spans a carousel or an offer): the strip is where the
        player sees why the panel says 不在对局中."""
        if self.strip is None:
            return
        now = time.time() if now is None else now
        with self._lock:
            in_game = bool(self.match.in_game and self.match.game_id is not None)
            out = player_out(self._match_content)
            in_game = in_game or self._log_lost(now)
        if not in_game or not out:
            self._out_since = None
        elif self._out_since is None:
            self._out_since = now
        gone = self._out_since is not None and now - self._out_since >= STRIP_OUT_CLOSE_S
        win = self._game_win
        if in_game and win is not None and not gone:
            # the game minimized or covered (another window in front): the strip steps aside too
            self.strip.show(win.hwnd, visible=bool(self._game_visible and not win.minimized))
        else:
            self.strip.hide()

    def _finish_picks(self, game_id: Any) -> None:
        """Hand the game's recorded augment picks to the stats store (augment_picks table)."""
        if game_id is None:
            return
        try:
            with self._picks_lock:
                picks = self.augment_picks.picks(game_id)
                if not picks:
                    return
                sig = tuple((p.get("augment_id"), p.get("stage")) for p in picks)
                handed = self._picks_handed.get(str(game_id))
                if handed == sig:
                    return  # a later record of the game (game_update): these picks are in the store already
                from .stats import StatsDB

                db = StatsDB(self.stats_path)
                try:
                    n = self.augment_picks.finish(game_id, db, getattr(self.games, "local_puuid", None))
                finally:
                    db.close()
                self._picks_handed[str(game_id)] = sig
            self.timeline.write("augment_picks", game_id=game_id, added=n, **({"update": True} if handed else {}))
        except Exception as exc:  # a bonus: never break the loop over it
            self._error("augment_picks", exc)

    def _scan_screens(self) -> None:
        """Remember when TFT.log last showed the carousel / armory screen (new events only)."""
        game = self.clientlog.current
        if game is None:
            return
        start = self._ui_scan[1] if self._ui_scan[0] == id(game) else 0
        events = game.events
        for e in events[start:]:
            if e.get("kind") == "ui" and e.get("screen") in self._ui:
                self._ui[e["screen"]] = e.get("ts") or time.time()
        self._ui_scan = (id(game), len(events))

    def _screens(self, now: float | None = None) -> dict[str, bool]:
        """Which screens TFT.log opened recently enough to still be on: {carousel, armory}."""
        now = time.time() if now is None else now
        windows = {"carousel": float(self.vision_cfg.get("carousel_window_s", 45.0)), "armory": float(self.vision_cfg.get("armory_window_s", 30.0))}
        return {k: (ts is not None and 0 <= now - ts <= windows[k]) for k, ts in self._ui.items()}

    # ------------------------------------------------------------- screen readers

    def load_icons(self) -> None:
        """Item / augment icon templates for the screen readers (data/ext/icons, ``icons sync``)."""
        from . import vision

        from .carousel import prepare_carousel_icons

        plain = vision.load_icons("items")
        items = {**plain, **vision.load_icons("armory_items")}
        augs = vision.load_icons("augments")
        self._item_tm = vision.prepare_item_icons(items) if items else {}
        self._carousel_icons = prepare_carousel_icons(plain) if plain else None
        self._aug_tm = vision.prepare_augment_icons(augs) if augs else {}
        names: dict[str, str] = {}
        for group in (self.setdata.items, self.setdata.armory_items, self.setdata.augments):
            for x in group:
                names[x.id] = x.name(self.locales[0])
        self._names = names
        self._armory_matcher = vision.armory_matcher(self.setdata)
        if not items or not augs:
            from .config import APP_REFETCH, for_player

            self.timeline.write("status", message="没有图标缓存：" + for_player("运行 python -m cloudpeak icons sync ", APP_REFETCH)
                                + "后装备栏和已选海克斯才认得出")

    def _reader(self, key: str, fn: Callable[[], dict[str, Any]], stage: str | None, keep_none: bool = True) -> dict[str, Any] | None:
        """Run one screen reader; keep its result (with the HUD stage) unless it saw nothing and
        ``keep_none`` says to keep the last reading then. Errors are logged, never raised."""
        t0 = time.perf_counter()
        try:
            res = fn()
        except Exception as exc:
            self._error(f"vision_{key}", exc)
            return None
        finally:
            self._perf_add(("readers", key), t0)
        if res.get("value") is None and keep_none:
            return res
        with self._lock:
            self._vision[key] = {**res, "stage": stage, "at": round(time.time(), 1)}
        return res

    def read_vision(self, image: np.ndarray, hud: HudState, now: float) -> None:
        """The screen readers at their cadences (config ``vision``); each keeps its last result."""
        from . import vision

        v = self.vision_cfg
        if not v.get("enabled", True):
            return
        if hud.visible:
            if v.get("marks", True):  # ~0.5 ms; uses the OCR lines the HUD read already has
                res = self._reader("marks", lambda: vision.read_opponent_marks(image, self.hud_reader.last_lines.get("right")), hud.stage)
                self._observe(marks_observation(hud.stage, res, self._log_planning), hud.stage, image)
            if now >= self._vision_next["bench"]:  # ~20-50 ms (1080p, CPU)
                self._vision_next["bench"] = now + float(v.get("bench_every_s", 3.0))
                res = self._reader("bench", lambda: vision.read_item_bench(image, self._item_tm or None, self._names), hud.stage)
                self._observe(reader_observation("bench", res, any(hud.bar().values())), hud.stage, image)
            if now >= self._vision_next["augments"] or self._augments_unread(hud, now):
                self._read_augments(image, hud, now)
        self._read_armory(image, hud, now)
        self._read_carousel(image, hud, now)

    def _augments_unread(self, hud: HudState, now: float) -> bool:
        """An icon is due in the picked-augment box (from 2-2 on), this game has not shown one yet (or the box
        was not read at its last look in a planning phase), and the last look at it was augments_watch_every_s
        ago: look again now, not at the slow cadence."""
        st = stage_tuple(hud.stage)
        if st is None or st < AUGMENT_FROM or (self._vision.get("augments") is not None and not self.readings.away("augments")):
            return False
        return now >= self._aug_read_at + float(self.vision_cfg.get("augments_watch_every_s", 2.0))

    def _read_augments(self, image: np.ndarray, hud: HudState, now: float) -> None:
        """The picked-augment box: every few seconds for a while after an offer closes (the new icon
        is the pick), and from 2-2 on until this game has shown it once, or while it stays away in planning
        (a box that never reads then gets its five looks within a round, not one look a round); else now and
        then with every icon template (~44 ms)."""
        from . import vision

        v = self.vision_cfg
        watch = self._aug_watch
        if watch is not None and now > watch["until"]:
            self._aug_watch = watch = None
        self._aug_read_at = now
        self._vision_next["augments"] = now + float(v.get("augments_watch_every_s", 2.0) if watch else v.get("augments_every_s", 30.0))
        # A choice can also grant an unoffered icon. Identify the whole box
        # against the full cache before intersecting its new slots with the offer.
        res = self._reader("augments", lambda: vision.read_augments(image, self._aug_tm or None, None, self._names), hud.stage)
        # from the round after the first augment round the box has an icon, on the player's own board: expected
        # while the log says planning (in a fight on another board, and while scouting, it is not where it is read)
        st = stage_tuple(hud.stage)
        self._observe(reader_observation("augments", res, st is not None and st >= AUGMENT_FROM and self._log_planning), hud.stage, image)
        if res and res.get("value") is not None:
            if watch is not None:
                self._screen_pick(res["value"], watch, hud)
            else:
                self._late_pick(res["value"], hud)

    def _screen_pick(self, icons: list[dict[str, Any]], watch: dict[str, Any], hud: HudState) -> None:
        """An icon newly shown after an offer closed is the card taken: record it (source "screen")."""
        before = watch.get("count_before")
        round_index = watch.get("round_index")
        if round_index is not None:
            before = max(round_index, before or 0)  # a stale box may predate the previous selection
        if before is None or len(icons) <= before:
            return
        new = icons[before:]
        if watch["seen"]:
            offered = {i for icon in new for i in icon.get("ids") or [] if i in watch["seen"]}
            aid = offered.pop() if len(offered) == 1 else None
        else:
            # The reader sets id only for a confident, unique texture match.
            aid = new[0].get("id") if len(new) == 1 else None
        game_id = self.match.game_id
        if not aid or game_id is None:
            return
        try:
            with self._picks_lock:
                self.augment_picks.pick(game_id, watch.get("stage"), aid, "screen", offer_id=watch.get("offer_id"))
            self.timeline.write("augment_pick", source="screen", augment=aid, offer_id=watch.get("offer_id"), stage=watch.get("stage"))
        except Exception as exc:
            self._error("augment_pick", exc)
        self._aug_watch = None

    def _late_pick(self, icons: list[dict[str, Any]], hud: HudState) -> None:
        """A pick the watch after its offer missed (the box was covered or the view elsewhere): a full
        reading that names a card of an earlier selection of this game with no pick recorded adds it
        (source "screen-late", at that selection's stage), once; a recorded pick is never replaced and
        a game gets at most one pick per augment round.

        The box shows the augments of the board on screen, so scouting shows someone else's. No
        reliable board-owner cue was found on the saved frames, hence two guards: every pick already
        recorded must be in the reading, and the same reading (every icon named) must come
        ``vision.augments_late_reads`` full reads in a row (augments_every_s apart, so 30 s and more)."""
        from .augments import AUGMENT_STAGES, _same_round

        game_id = self.match.game_id
        sig = tuple(tuple(sorted(i.get("ids") or [])) for i in icons)
        if game_id is None or not sig or not all(sig):
            self._late = None
            return
        last = self._late if self._late is not None and self._late["sig"] == sig else None
        self._late = {"sig": sig, "n": last["n"] + 1 if last else 1, "stage": last["stage"] if last else hud.stage}
        if self._late["n"] < int(self.vision_cfg.get("augments_late_reads", 2)):
            return
        added = []
        try:
            with self._picks_lock:
                rec = self.augment_picks.game(game_id)
                picks = rec.picks
                if any(not any(p["augment_id"] in ids for ids in sig) for p in picks):
                    return  # a pick of this game is not in the box: someone else's board (or a misread)
                free = [ids for ids in sig if not any(p["augment_id"] in ids for p in picks)]
                done = {p.get("stage") for p in picks if p.get("stage")}
                hits = [(o, {i for ids in free for i in ids if i in (o.get("seen") or [])}) for o in rec.offers
                        if not any(_same_round(p, o.get("offer_id"), o.get("stage")) for p in picks)]
                for o, mine in hits:
                    stage = o.get("stage")
                    if len(picks) >= len(AUGMENT_STAGES) or (stage and stage in done):
                        continue  # the most a game has, or this round has its pick (one offer seen as two)
                    others = [h for q, h in hits if q is not o and (not stage or q.get("stage") != stage)]
                    if len(mine) != 1 or any(mine & h for h in others):
                        continue  # none, two, or a card two rounds showed: not sure which round it was
                    aid = next(iter(mine))
                    self.augment_picks.pick(game_id, stage or self._late["stage"], aid, "screen-late", offer_id=o.get("offer_id"))
                    added.append((aid, o.get("offer_id"), stage or self._late["stage"]))
                    if stage:
                        done.add(stage)
        except Exception as exc:
            self._error("augment_pick", exc)
        for aid, offer_id, stage in added:
            self.timeline.write("augment_pick", source="screen-late", augment=aid, offer_id=offer_id, stage=stage,
                                seen_stage=self._late["stage"], reads=self._late["n"])

    def _read_armory(self, image: np.ndarray, hud: HudState, now: float) -> None:
        """The armory options (OCR, ~300 ms): only within vision.armory_window_s of TFT.log showing the
        armory screen, every vision.armory_every_s until four options were read."""
        from . import vision

        v = self.vision_cfg
        if not self._screens(now).get("armory"):
            if self._vision.get("armory") is not None:
                with self._lock:
                    self._vision["armory"] = None  # the panel is gone: its options no longer apply
            return
        got = (self._vision.get("armory") or {}).get("value") or []
        if self._armory_matcher is None or now < self._vision_next["armory"] or len([o for o in got if o.get("ids")]) >= 4:
            return
        self._vision_next["armory"] = now + float(v.get("armory_every_s", 2.0))
        res = self._reader("armory", lambda: vision.read_armory(image, self.ocr, self._armory_matcher), hud.stage)
        self._observe(reader_observation("armory", res, True), hud.stage)  # counted only: the panel may be gone already

    def _read_carousel(self, image: np.ndarray, hud: HudState, now: float) -> None:
        """The item icons on the carousel (``carousel.read_carousel``, ~250 ms at 1080p): only within
        vision.carousel_window_s of TFT.log showing the carousel screen and while the bottom bar is not on screen
        (a carousel shows the stage alone: ``HudState.bar``; with the bar up, the icons of items on my units and the
        trait icons of the team planner read as items: 9 of the 391 other saved frames, all with the bar up), every
        vision.carousel_every_s. The first CAROUSEL_SAVED reads of a carousel that saw icons keep their frame
        (timeline.save_carousel_frames: "carousel-<stage>-<time>-<n>.jpg"), for measuring the reader again."""
        from . import carousel

        if not self._screens(now).get("carousel"):
            if self._vision.get("carousel") is not None:
                with self._lock:
                    self._vision["carousel"] = None  # the carousel is over: what it offered no longer applies
            self._carousel_saved = 0
            return
        if self._carousel_icons is None or any(hud.bar().values()) or now < self._vision_next["carousel"]:
            return
        self._vision_next["carousel"] = now + float(self.vision_cfg.get("carousel_every_s", 2.0))
        res = self._reader("carousel", lambda: carousel.read_carousel(image, self._carousel_icons, self._names), hud.stage)
        if res and res.get("value") and self._save_carousel_frames and self._carousel_saved < CAROUSEL_SAVED:
            self._carousel_saved += 1
            self.timeline.save_frame(f"{carousel.FRAME_PREFIX}{hud.stage or 'x'}-{time.strftime('%H%M%S')}-{self._carousel_saved}.jpg", image)

    def _record_offer(self, event: dict[str, Any], ts: float) -> None:
        """Keep the selection for the pick record; after it closes, watch the picked-augment box."""
        from .augments import AUGMENT_STAGES, offer_stage

        game_id = self.match.game_id
        if event.get("type") == "offer_open":
            self._offers_seen += 1
            self._aug_watch = None
            if not event.get("resumed"):
                known = (self._vision.get("augments") or {}).get("value")
                self._aug_count_before = len(known) if known is not None else None
        hud = self.last_hud if self.last_hud is not None and time.time() - self._hud_at < OFFER_HUD_S else None
        seen = []
        for slot in event.get("slots") or []:
            for t in slot.get("shown") or []:
                if t and not str(t).startswith("?") and t not in seen:
                    seen.append(t)
        stage = offer_stage(hud.stage if hud else None, seen, self.setdata).get("value")
        if game_id is not None:
            try:
                with self._picks_lock:
                    self.augment_picks.offer(game_id, event, stage)
            except Exception as exc:
                self._error("augment_offer", exc)
        if event.get("type") == "offer_close":
            self._aug_watch = {
                "offer_id": event.get("offer_id"), "seen": seen, "stage": stage,
                "count_before": self._aug_count_before,
                "round_index": AUGMENT_STAGES.index(stage) if stage in AUGMENT_STAGES else None,
                "until": time.time() + float(self.vision_cfg.get("augments_after_offer_s", 20.0)),
            }
            self._vision_next["augments"] = 0.0  # look on the next frame with the HUD

    def augment_pick(self, augment_id: str, offer_id: Any = None, slot: int | None = None) -> dict[str, Any]:
        """The player clicked "I took this" on the panel (source "panel"). Raises ValueError between games."""
        game_id = self.match.game_id
        if game_id is None:
            raise ValueError("不在对局中：没有可记录的对局")
        with self._picks_lock:
            pick = self.augment_picks.pick(game_id, None, augment_id, "panel", offer_id=offer_id, slot=slot)
        self.timeline.write("augment_pick", source="panel", augment=pick["augment_id"], offer_id=pick.get("offer_id"), stage=pick.get("stage"))
        self._safe(self.republish, "publish")
        return pick

    # ---------------------------------------------------------------- timing

    def _perf_add(self, key: Any, t0: float) -> None:
        ms = (time.perf_counter() - t0) * 1000.0
        if isinstance(key, tuple):
            bucket = self._perf[key[0]].setdefault(key[1], [])
        else:
            bucket = self._perf[key]
        bucket.append(ms)
        if len(bucket) > 600:
            del bucket[:300]

    def perf_summary(self) -> dict[str, Any]:
        """{part: {n, avg_ms, max_ms}} over the recent ticks / reads / publishes."""
        def stat(xs: list[float]) -> dict[str, Any]:
            return {"n": len(xs), "avg_ms": round(sum(xs) / len(xs), 2), "max_ms": round(max(xs), 2)} if xs else {"n": 0}

        return {
            "tick": stat(self._perf["tick"]),
            "republish": stat(self._perf["republish"]),
            "readers": {k: stat(v) for k, v in self._perf["readers"].items()},
            "blocks": {k: stat(v) for k, v in self._perf["blocks"].items()},
        }

    def _maybe_log_perf(self) -> None:
        if time.time() - self._perf["since"] < PERF_EVERY_S:
            return
        self.timeline.write("perf", **self.perf_summary())
        self._perf = {"since": time.time(), "tick": [], "republish": [], "readers": {}, "blocks": {}}

    # ---------------------------------------------------------------- publish

    def _scout_previous(self, match: dict[str, Any] | None) -> dict[str, Any] | None:
        """The match content of the end-of-game write before the current one (same game), for the
        scout's changes: the current content becomes the previous one when the write number grows."""
        write = ((match or {}).get("last_write") or {}).get("write")
        if match and write != self._scout_write:
            self._scout_prev, self._scout_cur, self._scout_write = self._scout_cur, match, write
        prev = self._scout_prev
        if match and prev and str(prev.get("game_id")) == str(match.get("game_id")):
            return prev
        return None

    def _nextfoe(self, match: dict[str, Any] | None, hud: HudState | None) -> dict[str, Any] | None:
        """``state["nextfoe"]`` (``nextfoe.nextfoe_state``): this game's writes from its snapshots file, its fights from
        the log's spell cues, the screen's marks of this round. Also keeps the marks seen before each round: a fight the
        log cannot name is then narrowed to the marked players its health allows. None between games."""
        from .nextfoe import Fight, load_snapshots, nextfoe_state

        gid = (match or {}).get("game_id")
        path_of = getattr(self.games, "snapshots_path", None)
        if not match or gid is None or path_of is None:
            return None
        path = Path(path_of(gid))
        try:
            st = path.stat()
            sig = (str(path), st.st_size, st.st_mtime_ns)
        except OSError:
            return None
        if self._foe_snaps[0] != sig:
            self._foe_snaps = (sig, load_snapshots(path))
        snaps = self._foe_snaps[1]
        if not snaps:
            return None
        fights: list[Any] = []
        own: set[str] = set()
        if self.fights is not None:
            cur = getattr(self.clientlog, "current", None)
            t0 = cur.started_at if cur is not None and getattr(cur, "game_id", None) == gid and cur.started_at else None
            if t0 is None:
                t0 = (snaps[0].get("mtime") or 0) - 600.0  # the first write comes ~3 min into a game
            with self._fights_lock:
                fights = [Fight(f.start, f.end, list(f.casts)) for f in self.fights.between(t0 - 5.0)]
                own = set(self.fights.own_actors)
        marks = self._vision.get("marks")
        stage = hud.stage if hud is not None else None
        if isinstance(marks, dict) and marks.get("value") and marks.get("stage") and self._log_planning:
            from .vision import match_marks_to_players

            links = match_marks_to_players(marks["value"], match.get("players") or [])
            self._foe_marks[str(marks["stage"])] = [x.get("slot") for x in links]
        return nextfoe_state(snaps, fights, own, self.setdata, marks=marks, hud_stage=stage,
                             marks_by_round=self._foe_marks, game_id=gid)

    def _comp_guides(self, bundle: dict[str, Any] | None) -> dict[str, dict[str, Any]] | None:
        """MetaTFT's comp guides (``augments.load_comp_guides``: their titles let the augment scoring
        check that a guide is about the target comp), read again whenever the bundle object changes
        (the same sync writes both)."""
        from .augments import load_comp_guides
        from .extstats import queue_for

        if bundle is None:
            return None
        if self._guides[0] != id(bundle):
            self._guides = (id(bundle), load_comp_guides(queue=queue_for(self.setdata.channel)))
        return self._guides[1]

    def _try(self, where: str, fn: Callable[[], Any], default: Any = None) -> Any:
        """``fn()``, or ``default`` after a (rate-limited) timeline error: the publish's helpers
        outside the panel blocks must not stop the publish."""
        try:
            return fn()
        except Exception as exc:
            self._error(where, exc)
            return default

    def republish(self) -> None:
        """Rebuild the panel state and publish it if anything visible changed."""
        t0 = time.perf_counter()
        sheets = self.get_sheets()
        # the in-game lock applies to its own game only (a new game clears it); the pins stay
        locked = self._try("plan_lock", lambda: self.plan.lock_for(self.match.game_id))
        plan = self.plan.get()  # the pins (+ "lock:<id>"): the panel's comps table and its lock buttons
        aim = ([LOCK_PREFIX + locked] if locked else []) + self.plan.pins()  # the target: the lock, else the first pin
        with self._lock:
            content = build_state(
                ts=0.0,
                capture=self._capture_status(),
                active=self.tracker.active,
                active_seq=self.tracker.seq,
                active_since=self.tracker.active_since,
                last_closed=self.tracker.last_closed,
                last_closed_at=self.tracker.last_closed_at,
                last_closed_seq=self.tracker.last_closed_seq,
                setdata=self.setdata,
                sheets=sheets,
                plan=plan,
                locales=self.locales,
            )
            content["last_game"] = self._last_game
            content["match"] = match = self.match.content()
            self._match_content = match
            bundle, blitz = self.bundle, self.blitz  # one snapshot for every block
            now = time.time()
            hud = self.last_hud if self.last_hud is not None and now - self._hud_at < HUD_FRESH_S else None
            offer_hud = self.last_hud if self.last_hud is not None and now - self._hud_at < OFFER_HUD_S else None
            picks = None
            if self.match.game_id is not None:
                try:
                    with self._picks_lock:
                        picks = self.augment_picks.view(self.match.game_id, self.setdata)["picks"]
                except Exception as exc:
                    self._error("augment_picks", exc)
            inp = PanelInput(
                setdata=self.setdata, sheets=sheets, bundle=bundle, blitz=blitz, match=match,
                holdings=self._try("holdings", lambda: self.match.holdings(self.purchases)),  # None: from the match
                hud=hud, offer_hud=offer_hud, plan=aim,
                offer=self.tracker.snapshot(), scout_prev=self._scout_previous(match), vision=dict(self._vision),
                screens=self._screens(now), picks=picks,
                comp_guides=self._try("comp_guides", lambda: self._comp_guides(bundle)),
                blitz_raw=self._try("blitz_raw", lambda: load_blitz_raw(self.setdata.set_key)),
                gold=self._try("gold_input", lambda: self._gold_input(now)),
                collab_groups=self.collab_groups,
                collab=self._try("collab", lambda: self.collab_choice.view(self.collab_groups)),
            )
            blocks = self.panel.build(inp, on_error=self._error)
            self._try("gold_said", self._write_gold_said)
            for name, ms in blocks.pop("_ms").items():
                self._perf["blocks"].setdefault(name, []).append(ms)
                if len(self._perf["blocks"][name]) > 600:
                    del self._perf["blocks"][name][:300]
            rec = blocks["recommend"]
            if isinstance(rec, dict):
                rec["sync"] = dict(self._sync)
            self._try("offer_cards", lambda: decorate_offer_cards(content, rec, blocks["augments"], bundle))
            content.update(blocks)
            target = blocks["target"] if isinstance(blocks.get("target"), dict) and blocks["target"].get("found") else None
            self._target = target
            self._econ_plan = self._try("econ_plan", lambda: econ_plan(target, bundle, blitz)) if target else None
            self._scout = blocks["scout"] if isinstance(blocks.get("scout"), dict) and blocks["scout"].get("players") else None
            content["sheets_sync"] = dict(self._sheets_sync)
            blitz_d = blitz or {}
            content["blitz"] = {  # a summary only: the comps stay in self.blitz
                **self._blitz_sync,
                "query": blitz_d.get("query"),
                "note": blitz_d.get("note", ""),
                "comps": len(blitz_d.get("comps") or []),
                "fetched_at": blitz_d.get("fetched_at"),
            }
            content["collab_sync"] = {**self._collab_sync, "fetched_at": (self.collab_bundle or {}).get("fetched_at"),
                                      "source": (self.collab_groups or {}).get("source")}
            content["advice_enabled"] = self._show_advice
            content["advice"] = self._advice if self._show_advice else None
            content["readings"] = self._readings_summary(time.time())  # which readings this game has not given (None: all fine)
            content["nextfoe"] = self._try("nextfoe", lambda: self._nextfoe(match, hud))
            self._try("view", lambda: refresh_view(content))  # with the offer's descriptions and the advice
            view = content.get("view") if isinstance(content.get("view"), dict) else {}
            self._target_line = view.get("status") if isinstance(view.get("status"), dict) else None
        self._perf_add("republish", t0)
        self._maybe_log_perf()
        with self._publish_lock:
            if content == self._last_content:
                return
            self._last_content = content
            state = dict(content)
            state["ts"] = time.time()
            self.hub.publish(state)

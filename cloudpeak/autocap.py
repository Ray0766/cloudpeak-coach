"""The in-game check of the window capture, made by the live loop itself (``capture.method: auto``).

Until a verdict lets the window capture be used for the game window on screen (data/capture_check.json: none yet,
another Windows build or machine, another size, style or scale of window, a failed one, one a later mismatch marked
failed - capture.MISMATCHES), the live loop checks it during a real game, with nobody's help and with no window of
its own: the items of ``selfcheck --capture`` (cloudpeak.capcheck, whose judgements and thresholds are used as they
are), on looks the loop takes anyway.

When (``AutoCheck.look``): the client's own log says a game is in progress, the look before showed a round of it (its
HUD: the stage and the bottom bar, readings.round_on_screen), the game window is the foreground and not covered
(winutil.visible_fraction >= capture.min_visible) and the loop's look was a screen grab. A round, not a loading
screen or a fade: there the picture under the strip can be nearly one dark colour, and so can the strip - on 266
saved real frames (1080p, 2026-11-21 and -26) our strip's page as the demo draws it was at most 76.1 % alike the
game's picture under it, its bare 连接中… page 89.6 % - on a loading screen, a hair under SAME_MIN, where the cover
item would take the game for the strip (measured 2026-11-29: strip_alike of headless Edge's screenshots of
/strip?fit=1&win=1 at 490x219 against each frame's keep-out zone; none reached SAME_MIN). Then one look
in LOOK_EVERY_S (2 s, capcheck.UPDATE_S) - not every look: the "covered" item counts UPDATE_MIN_FRAMES new frames,
which at one check look per UPDATE_S span 6 s, never less than the UPDATE_S capcheck counts them over; and the
"same" item takes the best of SAME_PAIRS pairs, which 2 s apart are of pictures that differ (SAME_MIN's measurement:
two frames of one game 2-16 s apart had changed) and so are independent tries. On such a look the window capture is
grabbed right after the loop's screen grab, and judged against it:

    window    a frame of the client area's size that is not black; black while the screen grab shows the game
              (where the game itself is on top) for WINDOW_BLACK_WAIT_S: failed. Both black: a fade, waited out
    same      the cells where the game itself is on top (our strip and any other window left out): SAME_PAIRS
              pairs with neither frame black, judged as capcheck judges them (phase correlation at 0, 0 in one of
              them and SAME_MIN of the pixels within SAME_TOL); no offset to be had in any of them: failed, not the
              share alone (a crop 1 px off keeps 0.91-0.95 of the pixels the same)
    cover     the strip's rect, while the strip is open, shown, not collapsed, on the game window and on top there
              (the window manager says so for COVER_SEEN_MIN of the points in it): in the screen grab, not in the
              window capture - the two not as alike there as SAME_MIN in any of SAME_PAIRS pairs
              (capcheck.strip_cover_result). The strip is the cover: the magenta window of selfcheck --capture is
              never made here
    covered   on those looks, UPDATE_MIN_FRAMES new frames of the window capture after the first, the last no older
              than FRESH_MAX_S, and the strip-covered part of the picture changed (else it waits)
    border    the bands just inside the game window's frame in the screen grab, before the session started and on a
              later look (capcheck.border_result); a session that could not be asked for no border fails it at once
              and is closed at once
    timing    both grabs' median time at the game's size

Without the strip so (collapsed, closed, put away, under another topmost window, off the game) the check cannot
conclude, and has no session open: it starts on a look with the strip whole on top of the game (the timeline says
once a game that it waits for it); and once only cover and covered are left, its session is closed on a look without
the strip so and started again on the next look with it (what was judged is kept).

Not made at all (capture.self_check_off, which the capture's reason and doctor say): with no strip to take for the
cover (``strip_off``: strip.enabled or advisor.show_live off, a click-through strip the window manager passes over,
no strip made - no Edge); on a Windows before
wgc.BORDER_OFF_BUILD (Windows 10), whose capture session cannot be asked for no yellow border - the check would draw
one round the game, and again every game - and once a verdict of this Windows build and machine found the border
(the border is the system's: checking again would draw it again; another build is checked again).

Every needed item held (capcheck.NEEDED): the verdict is written (``made: auto``, with ``measured``: the looks it
took and their extra time), and the capture switches to the window capture at its next look (capture.Capture reads
the file again when it changes). An item failed: a failed verdict is written (nothing lets the window capture in),
the timeline says why once (``capture`` ``auto_check``), the screen grab stays, and the next game checks again - not
the next look; not even then when the border item failed (above). A game that ends first, or a game window that changes size or style, starts the check over.

Background (``AutoCheck.background``): once the window capture is in use under a verdict whose background item is not
true, a look at a game that is covered (1 - capture.min_visible of it or more) and not the foreground - the player
brought another window up: the full view, alt-tab - grabs the window capture (the loop's capture, its frames are not
read); BACKGROUND_S of such looks in a row with UPDATE_MIN_FRAMES new frames, the last fresh and the picture changed,
set ``background_ok`` true (fresh frames that stop: false, measured again next game); only then is a covered game
read (capture.Capture.reads_covered). A game that comes out again first is measured from the start the next time.
The state measured is capcheck's: covered and not in front (a game in front of nothing, not the foreground, is read
anyway - it is not covered - and proves nothing about a covered one).

Nothing here shows a window, changes the foreground or sends anything to the game: it only grabs (the screen, the
game window's own content through Windows Graphics Capture) and asks the window manager (cloudpeak.winutil).
Created, used and closed on the live loop's thread (the window capture's thread rule).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .capcheck import (BACKGROUND_S, BY_KEY, COVER_SEEN_MIN, FRESH_MAX_S, ITEMS, NEEDED, SAME_PAIRS, UPDATE_MIN_FRAMES, UPDATE_S,
                       WINDOW_BLACK_WAIT_S, Result, border_result, changed_share, crop, edge_yellow, is_black, same_pair,
                       same_result, strip_alike, strip_cover_result, timing_result, updates_result, verdict, window_black_result,
                       window_ok_result, window_size_result)
from .capture import black_where, load_verdict, save_verdict, verdict_allows

LOOK_EVERY_S = UPDATE_S  # one look of the check in this many seconds (see the module docstring for why)
BACKGROUND_SKIPPED = "对局中自动查：等游戏被挡住、不在前台时再量"
WAITING = "游戏条没展开、关着、不在游戏上或被别的窗口压着：拿它当遮挡，等它整条在游戏上、在最上面时再查"


@dataclass
class _Attempt:
    """One check of one game window in one game."""

    game: Any
    hwnd: int
    desc: dict[str, Any]
    about: dict[str, Any]
    frame_rect: tuple[int, int, int, int]
    client: tuple[int, int, int, int]
    before: dict[str, float]  # the frame's edge bands' yellow share before the session started
    session: Any = None
    res: dict[str, Result] = field(default_factory=dict)
    looks: int = 0  # looks that grabbed the window capture
    started_look: int = 0  # the look the session started on (the border is judged on a later one)
    black_since: float | None = None
    resized: int = 0
    same: list[tuple[float, int, Any]] = field(default_factory=list)
    cover_pairs: list[float] = field(default_factory=list)  # strip_alike of each pair
    covered: list[tuple[Any, Any, np.ndarray]] = field(default_factory=list)  # (frame time, age, strip part): first and last
    covered_n: set = field(default_factory=set)  # frame times seen after the first
    covered_at: list[float] = field(default_factory=list)  # clock of the first and the last
    covered_looks: int = 0  # looks with the strip whole and on top
    window_ms: list[float] = field(default_factory=list)
    screen_ms: list[float] = field(default_factory=list)
    look_ms: list[float] = field(default_factory=list)  # the check's own time per look (the loop's grab not counted)
    first_at: float = 0.0
    last_at: float = 0.0


class AutoCheck:
    """The live loop's own in-game check of the window capture (see the module docstring), on ``cap`` (the live
    loop's capture.Capture) with ``looks`` (capcheck.GameLooks: describe, start, screen, frame_rect, uncovered; a
    test's fake). ``on_event(kind, **fields)``: the timeline."""

    def __init__(self, cap: Any, looks: Any = None, *, verdict_file: Path, build: int | None, machine: str | None,
                 min_visible: float = 0.75, on_event: Callable[..., None] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.cap = cap
        self._looks = looks
        self._file = Path(verdict_file)
        self._build, self._machine = build, machine
        self.min_visible = float(min_visible)
        self._on_event = on_event or (lambda kind, **fields: None)
        self._clock = clock
        self._attempt: _Attempt | None = None
        self._done_game: Any = None  # the game the check concluded in, or a verdict made by it was found wrong in
        self._next_at = 0.0
        self._seen_invalidations = int(getattr(cap, "invalidations", 0))
        self._bg: dict[str, Any] | None = None
        self._bg_done_game: Any = None
        self._waited_game: Any = None  # the game the timeline was told the check waits for the strip in

    @property
    def looks(self) -> Any:
        if self._looks is None:
            from .capcheck import GameLooks

            self._looks = GameLooks()
        return self._looks

    @property
    def active(self) -> bool:
        """A check is under way in this game (its session open, or closed while it waits for the strip)."""
        return self._attempt is not None

    # ------------------------------------------------------------ the main check

    def look(self, win: Any, frame: Any, *, game: Any, strip: Callable[[], Any] | None = None, visible: float = 1.0,
             screen_ms: float | None = None, round_on: bool = True) -> None:
        """One look of the live loop at the game: ``frame`` its screen grab (our strip still in it), ``game`` the game
        in progress by the client's log (None: none), ``strip()`` the strip's rect while it is whole and on top (None
        otherwise), ``visible`` the game window's visible fraction, ``screen_ms`` how long the screen grab took,
        ``round_on`` the look before showed a round of the game (its HUD: readings.round_on_screen) - not a loading
        screen, a fade or a carousel (see the module docstring for why)."""
        if game is None:
            self._end("no game")
            return
        invalidations = int(getattr(self.cap, "invalidations", 0))
        if invalidations != self._seen_invalidations:  # a verdict made here was found wrong in this game: the next one checks
            self._seen_invalidations = invalidations
            self._done_game = game
            self._end("invalidated")
        if game == self._done_game:
            return
        if getattr(self.cap, "self_check_off", None):
            self._end("off")
            return  # nothing is checked by itself here (capture.self_check_off; the capture's reason says why)
        if getattr(frame, "method", None) != "screen" or win.minimized or not win.foreground or visible < self.min_visible:
            return  # not now: the game is not in front, or covered (the check waits, its session open)
        if not round_on:
            return  # not now: no round of the game on screen (a loading screen, a fade, a carousel, an offer)
        now = self._clock()
        if now < self._next_at:
            return
        self._next_at = now + LOOK_EVERY_S
        t0 = time.perf_counter()
        desc = self.looks.describe(win)
        if not self.cap.check_wanted(desc):
            self._end("not wanted")  # a verdict holds for this window (or no window capture here, or not auto)
            return
        a = self._attempt
        if a is not None and (a.game != game or a.hwnd != win.hwnd or a.desc != desc):
            self._end("another game or window")
            a = None
        rect = strip() if strip is not None else None
        if rect and not _on(tuple(rect), win):
            rect = None  # the strip is not over the game (follow_game off, another monitor): no cover there
        if not rect and (a is None or a.session is None or _strip_left(a)):
            # the check cannot conclude without our strip whole on top of the game (the cover): no session while it is not
            if a is not None:
                self._close_session(a)
            if self._waited_game != game:
                self._waited_game = game
                self._on_event("capture", event="auto_check", step="waiting", why=WAITING)
            return
        if a is None:
            a = self._begin(win, game, desc, now)
        elif a.session is None:
            self._start(a, win)  # the strip is back: the session again, what was judged kept
        if a.session is not None and not self._concluded(a):
            self._judge(a, win, frame, tuple(rect) if rect else None, screen_ms, now)
        a.look_ms.append((time.perf_counter() - t0) * 1000)
        a.last_at = now
        if self._concluded(a):
            self._conclude(a)

    def _begin(self, win: Any, game: Any, desc: dict[str, Any], now: float) -> _Attempt:
        """The bands around the window before the session (the border is judged against them), then the session (the
        window capture, border off)."""
        frame_rect = tuple(self.looks.frame_rect(win))
        a = _Attempt(game=game, hwnd=win.hwnd, desc=desc, about={**desc, "frame": list(frame_rect)}, frame_rect=frame_rect,
                     client=(win.left, win.top, win.width, win.height), before=edge_yellow(self.looks.screen, frame_rect),
                     first_at=now, last_at=now)
        self._attempt = a
        self._on_event("capture", event="auto_check", step="start", size=desc.get("size"), frame=list(frame_rect))
        self._start(a, win)
        return a

    def _start(self, a: _Attempt, win: Any) -> None:
        """The check's window capture session (border off): at the start, and again when the strip is back."""
        try:
            a.session = self.looks.start(win.hwnd)
        except Exception as exc:
            a.res["window"] = Result("window", "failed", "按窗口截起不来", f"{exc}"[:300])
            return
        if not getattr(a.session, "border_off", False):  # not asked: a yellow border round the game while it captures
            base = border_result(a.before, a.before, False)
            a.res["border"] = Result("border", "failed", "这个 Windows 不能请求不画黄框：按窗口截时游戏窗口边上会有黄框",
                                     base.detail, base.numbers)
            self._close_session(a)  # at once: the border shows only while a session is open
        a.started_look = a.looks

    def _judge(self, a: _Attempt, win: Any, frame: Any, rect: tuple[int, int, int, int] | None, screen_ms: float | None,
               now: float) -> None:
        from .wgc import WgcClosed

        t0 = time.perf_counter()
        try:
            img = a.session.grab()
        except WgcClosed:
            self._end("the game window is gone")  # closed or minimized under us: nothing learnt, the next look starts over
            return
        except Exception as exc:
            name = "按窗口截不到画面" if "window" not in a.res else "按窗口截中途断了"
            a.res["window"] = Result("window", "failed", name, f"{exc!r}"[:300])
            return
        a.window_ms.append((time.perf_counter() - t0) * 1000)
        if screen_ms is not None:
            a.screen_ms.append(float(screen_ms))
        a.looks += 1
        screen = frame.image
        mask = self.looks.uncovered(win)
        wrong = window_size_result(win, img)
        if wrong is not None:  # once: the window may have changed size since it was looked up; twice running: it does not fit
            a.resized += 1
            if a.resized >= 2:
                a.res["window"] = wrong
            return
        a.resized = 0
        screen_black = black_where(screen, mask)  # judged where the game itself is on top (our strip's light left out)
        if "window" not in a.res:
            if is_black(img):
                if not screen_black:  # the screen shows the game and the window capture does not
                    a.black_since = now if a.black_since is None else a.black_since
                    if now - a.black_since >= WINDOW_BLACK_WAIT_S:
                        a.res["window"] = window_black_result(True)
                return
            a.res["window"] = window_ok_result(win, img, getattr(a.session, "first_frame_s", None))
        if is_black(img) or screen_black:
            return  # a fade: nothing to compare (black is the same everywhere, moved or not)
        if "border" not in a.res and a.looks > a.started_look + 1:
            a.res["border"] = border_result(a.before, edge_yellow(self.looks.screen, a.frame_rect), bool(getattr(a.session, "border_off", False)))
        if "same" not in a.res and mask.any():
            a.same.append(same_pair(img, screen, mask))
            if len(a.same) >= SAME_PAIRS:
                a.res["same"] = same_result(a.same, mask, need_offset=True)
        if rect:
            self._strip_items(a, win, img, screen, rect, now)

    def _strip_items(self, a: _Attempt, win: Any, img: np.ndarray, screen: np.ndarray, rect: tuple[int, int, int, int], now: float) -> None:
        """cover and covered, on a look with our strip whole and on top of the game at ``rect``."""
        origin = (win.left, win.top)
        if "cover" not in a.res:
            alike = strip_alike(screen, img, rect, origin)
            if alike is not None:
                a.cover_pairs.append(alike)
                if len(a.cover_pairs) >= SAME_PAIRS:
                    a.res["cover"] = strip_cover_result(a.cover_pairs, rect)
        if "covered" in a.res:
            return
        part = crop(img, rect, origin)
        if part.size == 0:
            return
        t, age = getattr(a.session, "last_time", None), getattr(a.session, "age_s", None)
        a.covered_looks += 1
        if a.covered_looks == 1:  # the first: the frame the new ones are counted against
            a.covered, a.covered_at = [(t, age, part.copy())], [now, now]
            return
        if t is not None and t != a.covered[0][0]:
            a.covered_n.add(t)
        a.covered[1:] = [(t, age, part.copy())]  # the first and the last are kept
        a.covered_at[1] = now
        if a.covered_looks <= UPDATE_MIN_FRAMES:  # the first and UPDATE_MIN_FRAMES more
            return
        n = len(a.covered_n)
        if n >= UPDATE_MIN_FRAMES and age is not None and age <= FRESH_MAX_S and changed_share(a.covered[0][2], a.covered[-1][2]) <= 0:
            return  # frames came, but the part under the strip has not changed yet: waits
        a.res["covered"] = updates_result("covered", n, age, [a.covered[0][2], a.covered[-1][2]], a.covered_at[1] - a.covered_at[0],
                                          region="游戏条盖着的那块")
        a.res["covered"].numbers["looks"] = a.covered_looks

    @staticmethod
    def _concluded(a: _Attempt) -> bool:
        if any(a.res.get(k) is not None and a.res[k].status == "failed" for k in NEEDED):
            return True
        return all(a.res.get(k) is not None and a.res[k].status == "ok" for k in NEEDED)

    def _conclude(self, a: _Attempt) -> None:
        """Every needed item held, or one failed: the verdict, the timeline's one record, the session closed; the
        next check is in the next game."""
        failed_first = next((k for k in NEEDED if a.res.get(k) is not None and a.res[k].status == "failed"), None)
        results = []
        for item in ITEMS:
            r = a.res.get(item.key)
            if item.key == "timing":
                r = timing_result(a.client, float(np.median(a.screen_ms)) if a.screen_ms else 0.0,
                                  float(np.median(a.window_ms)) if a.window_ms else None, grabs=len(a.window_ms))
            elif item.key == "background":
                r = Result("background", "skipped", BACKGROUND_SKIPPED)
            elif r is None:
                r = Result(item.key, "skipped", f"「{BY_KEY[failed_first].name}」没过，这项没再查" if failed_first else "没查")
            results.append(r)
        measured = {"looks": a.looks, "spread_s": round(a.last_at - a.first_at, 1),
                    "look_ms_median": round(float(np.median(a.look_ms)), 1) if a.look_ms else None,
                    "look_ms_max": round(max(a.look_ms), 1) if a.look_ms else None,
                    "window_grab_ms_median": round(float(np.median(a.window_ms)), 1) if a.window_ms else None,
                    "every_s": LOOK_EVERY_S}
        v = verdict(results, a.about, self._build, self._machine, made="auto", measured=measured)
        saved = None
        try:
            saved = str(save_verdict(v, self._file))
        except OSError as exc:
            self._on_event("capture", event="auto_check", step="save_failed", error=repr(exc)[:200])
        self._done_game = a.game
        by = {r.key: r for r in results}
        self._on_event("capture", event="auto_check", step="done", result="ok" if v["window_ok"] else "failed", failed=v["failed"],
                       not_checked=v["not_checked"],
                       reason="；".join(f"{BY_KEY[k].name}：{by[k].text}" for k in NEEDED if by[k].status == "failed")[:400] or None,
                       items={r.key: r.status for r in results}, measured=measured, saved=saved,
                       numbers={k: by[k].numbers for k in ("same", "cover", "covered", "border", "timing") if by[k].numbers})
        self._close_session(a)
        self._attempt = None

    def _end(self, why: str) -> None:
        """The check under way stops without a verdict (nothing learnt): its session closed."""
        a = self._attempt
        if a is None:
            return
        self._attempt = None
        self._close_session(a)
        if a.looks:
            self._on_event("capture", event="auto_check", step="stopped", why=why, looks=a.looks,
                           items={k: r.status for k, r in a.res.items()})

    @staticmethod
    def _close_session(a: _Attempt) -> None:
        if a.session is not None:
            try:
                a.session.close()
            except Exception:
                pass
            a.session = None

    # ------------------------------------------------------------ background

    def background(self, win: Any, *, game: Any, visible: float) -> None:
        """A look of the live loop at a game it does not read because it is covered: with the window capture in use
        under a verdict for this window whose background item is not true (``cap.background_wanted``), measure it."""
        cap = self.cap
        if game is None or win.minimized or game == self._bg_done_game or not getattr(cap, "background_wanted", False):
            self._bg = None
            return
        covered, need = 1.0 - float(visible), 1.0 - self.min_visible
        if win.foreground or covered < need:  # not the state a covered game is read in
            self._bg = None
            return
        t0 = time.perf_counter()
        frame = cap.grab(win)
        if getattr(frame, "method", None) != "window":  # the window capture gave way: nothing measured
            self._bg = None
            return
        now = self._clock()
        bg = self._bg
        if bg is None:
            self._bg = {"since": now, "t0": frame.drawn, "first": frame.image, "seen": set(), "covered": covered, "looks": 1,
                        "ms": [(time.perf_counter() - t0) * 1000]}
            return
        if frame.drawn is not None and frame.drawn != bg["t0"]:
            bg["seen"].add(frame.drawn)
        bg["looks"] += 1
        bg["covered"] = min(bg["covered"], covered)
        bg["ms"].append((time.perf_counter() - t0) * 1000)
        if now - bg["since"] < BACKGROUND_S or bg["looks"] - 1 < UPDATE_MIN_FRAMES:
            return  # the first picture is kept, the last is the one of the look that judges
        r = updates_result("background", len(bg["seen"]), frame.age, [bg["first"], frame.image], now - bg["since"],
                           f"；游戏不在前台，被挡住 {bg['covered']:.0%}")
        if r.status == "ok" and r.numbers["changed_share"] <= 0:
            self._bg = None  # frames came, the picture did not change: measured again from the next look
            return
        r.numbers.update(covered_share=round(bg["covered"], 3), covered_needed=round(need, 3), looks=bg["looks"],
                         grab_ms_median=round(float(np.median(bg["ms"])), 1))
        self._bg = None
        self._bg_done_game = game
        self._save_background(win, r)

    def _save_background(self, win: Any, r: Result) -> None:
        v = load_verdict(self._file)
        desc = self.looks.describe(win)
        if not verdict_allows(v, self._build, machine=self._machine, window=desc)[0]:
            return  # the verdict changed meanwhile (selfcheck --capture, a mismatch): nothing to add to
        item = {**r.to_dict(), "made": "auto"}
        items = [item if isinstance(i, dict) and i.get("key") == "background" else i for i in (v.get("items") or [])]
        if not any(isinstance(i, dict) and i.get("key") == "background" for i in items):
            items.append(item)
        new = {**v, "background_ok": r.status == "ok", "background_made": "auto", "background_at": time.strftime("%Y-%m-%d %H:%M"),
               "items": items}
        saved = None
        try:
            saved = str(save_verdict(new, self._file))
        except OSError as exc:
            self._on_event("capture", event="auto_background", result="save_failed", error=repr(exc)[:200])
            return
        self._on_event("capture", event="auto_background", result="ok" if r.status == "ok" else "failed", text=r.text,
                       numbers=r.numbers, saved=saved)

    def close(self) -> None:
        self._end("closed")
        self._bg = None
        looks = self._looks
        if looks is not None and hasattr(looks, "close"):
            try:
                looks.close()
            except Exception:
                pass


def _strip_left(a: _Attempt) -> bool:
    """Only the items that need the strip (cover, covered) are left to judge."""
    return all(k in a.res for k in NEEDED if k not in ("cover", "covered"))


def _on(rect: tuple[int, int, int, int], win: Any) -> bool:
    """``rect`` (screen px) lies on the game window's client area."""
    l, t, w, h = rect
    return w > 0 and h > 0 and l >= win.left and t >= win.top and l + w <= win.left + win.width and t + h <= win.top + win.height


def strip_off(cfg: dict[str, Any], strip: Any = True) -> str | None:
    """Why the live loop has no strip to take for the cover (None: it has one), as the owner reads it: the check needs
    our strip whole on top of the game (``whole_strip``), so without one it is not made (capture.self_check_off).
    ``strip``: the live loop's strip controller (None: none was made - no Edge); doctor, which has none, leaves it out."""
    from .stripwin import strip_settings

    settings = strip_settings(cfg)
    if not settings["enabled"]:
        return "没开游戏条（strip.enabled: false），没有东西可当遮挡"
    if not (cfg.get("advisor") or {}).get("show_live", True):
        return "对局中不显示建议（advisor.show_live: false），也就没有游戏条可当遮挡"
    if settings["click_through"]:  # WS_EX_TRANSPARENT: WindowFromPoint passes over it (winutil.overlay_share)
        return "游戏条设成了点击穿透（strip.click_through: true），看不出它在不在最上面，不能当遮挡"
    if strip is None:
        return "这次没有游戏条（比如没找到 Edge），没有东西可当遮挡"
    return None


def whole_strip(strip: Any, on_top: Callable[[tuple[int, int, int, int]], float] | None = None) -> tuple[int, int, int, int] | None:
    """The rect of our strip (``strip``: the live loop's stripwin.StripController) while it is open, shown, whole -
    not collapsed to its tab nor put away - and on top of whatever is there: the window manager has the strip at
    COVER_SEEN_MIN of the points in it (``on_top``: winutil.overlay_share). What the cover item and the capture's
    spot check look at; None otherwise."""
    win = getattr(strip, "window", None) if strip is not None else None
    if win is None or not getattr(win, "shown", False) or getattr(win, "collapsed", True):
        return None
    rect = getattr(win, "target", None)
    if not rect:
        return None
    if on_top is None:
        from .winutil import overlay_share as on_top
    rect = tuple(int(v) for v in rect)
    return rect if on_top(rect) >= COVER_SEEN_MIN else None


def open_autocheck(cfg: dict[str, Any], cap: Any, on_event: Callable[..., None] | None = None, **kw: Any) -> AutoCheck | None:
    """The live loop's own check for ``cap`` (capture.open_capture's), when capture.method is auto (None otherwise:
    window and screen are the owner's choice, nothing is checked for them)."""
    from .capture import machine_id, verdict_path, windows_build

    capture_cfg = cfg.get("capture") or {}
    if str(capture_cfg.get("method") or "auto") != "auto":
        return None
    kw.setdefault("verdict_file", getattr(cap, "verdict_file", None) or verdict_path())
    kw.setdefault("build", cap.build if hasattr(cap, "build") else windows_build())
    kw.setdefault("machine", cap.machine if hasattr(cap, "machine") else machine_id())
    return AutoCheck(cap, on_event=on_event, min_visible=float(capture_cfg.get("min_visible", 0.75)), **kw)

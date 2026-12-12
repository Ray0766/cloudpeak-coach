"""The strip's controls, server-side: lock, unlock and "the next comp" without the full view.

A one-screen player cannot reach the full view in a game, so the strip offers its two decisions - keep this
target, or look at another one - as actions the server performs (``act``, POST /api/strip/act). The plan
changes through the same function as POST /api/plan (``apply_plan``: PlanStore.set, then the state is built
again), so the full view and the strip change it the same way and every page redraws from the state stream.

A click on the strip window never takes the focus from the game and its page gets no input (cloudpeak.stripwin:
Edge's window is a disabled child of our own no-activate window), so nothing is clicked "in the page" there: the page tells the
server where its controls are (``report``: rects as fractions of its window, POST /api/strip/controls), the
window hands a click's point to the server (``click``, POST /api/strip/click), and the server does what the
control under that point says. A browser tab on /strip, whose buttons do get clicks, posts the action itself.
Nothing here sends input to anything; the game is not involved.

Actions:
  lock [key]  lock a comp for this game (without a key: the current target); the pre-game pins stay
  unlock      drop the in-game lock: the first pin, else the suggestion, is the target again
  lock_toggle unlock when a comp is locked for this game, else lock the current target (one hotkey for both)
  next        lock the next comp of the ring - the target, then the alternatives the full view lists under it,
              then the target again. The ring is made at the first press and walked by the following ones;
              a new one is made once RING_FRESH_S passed without a press, or the lock was changed elsewhere
              (so a press later in the game starts from that moment's alternatives).
  hide, show  the strip window collapses to its tab - the control that was hit, 收起 / 展开 - and comes back.
              The window does it (stripwin cuts its region down to that control; the page is not resized); the
              state is kept here so that the page can relabel the control (``strip_ui`` in the state stream).
              A click on either control flips it, whatever the page had drawn by then.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable

from .plan import LOCK_PREFIX

PLAN_ACTIONS = ("lock", "unlock", "next", "lock_toggle")
WINDOW_ACTIONS = ("hide", "show")
ACTIONS = PLAN_ACTIONS + WINDOW_ACTIONS  # what ``act`` does, and the ids the page's controls carry
MAX_CONTROLS = 8
KEY = re.compile(r"[A-Za-z0-9_:+.\-]{1,120}")  # a comp key or id (= server.COMP_KEY)
# A ring is walked while its presses are at most this far apart. Source: the full view's own "this is still
# the same look" time (app.js CARD_BACK_MS: an alternative's card goes back to the target's after 60 s untouched).
RING_FRESH_S = 60.0


def clean_controls(raw: Any) -> list[dict[str, Any]] | None:
    """The page's report as a list of {id, rect (x0, y0, x1, y1 as fractions of the window), key?}; None when
    it is not one (an unknown id, a rect that is not four numbers with x0 < x1 and y0 < y1, too many)."""
    if not isinstance(raw, list) or len(raw) > MAX_CONTROLS:
        return None
    out: list[dict[str, Any]] = []
    for c in raw:
        if not isinstance(c, dict) or c.get("id") not in ACTIONS:
            return None
        rect, key = c.get("rect"), c.get("key")
        if (not isinstance(rect, (list, tuple)) or len(rect) != 4
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or v != v for v in rect)):
            return None
        x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in rect)
        if not (x0 < x1 and y0 < y1):
            return None
        if key is not None and not (isinstance(key, str) and KEY.fullmatch(key)):
            return None
        out.append({"id": c["id"], "rect": [x0, y0, x1, y1], **({"key": key} if key else {})})
    return out


class StripControls:
    """``get_state()`` is the panel state (``hub.snapshot()[1]``), ``plan`` the PlanStore, ``apply_plan(comps)``
    saves a plan list and rebuilds the state (the body of POST /api/plan); it returns the saved list."""

    def __init__(self, get_state: Callable[[], dict[str, Any]], plan: Any, apply_plan: Callable[[list[str]], list[str]],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._get_state, self._plan, self._apply, self._clock = get_state, plan, apply_plan, clock
        self._lock = threading.Lock()
        self._ring: dict[str, Any] | None = None  # {"keys": [...], "names": {...}, "i": int, "at": float}
        self._controls: list[dict[str, Any]] = []  # as the strip window's page drew them last
        self._reported: float | None = None
        self._collapsed = False  # the strip window shows its tab only
        self._version = 0  # of the window's state (``ui``): the state stream sends it on

    def _target(self) -> dict[str, Any] | None:
        t = (self._get_state() or {}).get("target")
        return t if isinstance(t, dict) and t.get("found") and t.get("key") else None

    def reset(self) -> None:
        """The live strip closed. Its hit boxes, next-comp ring and collapsed tab expire together."""
        with self._lock:
            self._controls, self._reported, self._ring = [], None, None
            if self._collapsed:
                self._collapsed = False
                self._version += 1

    def _locked(self) -> str | None:
        return next((p[len(LOCK_PREFIX):] for p in self._plan.get() if p.startswith(LOCK_PREFIX)), None)

    def _set_lock(self, key: str | None) -> bool:
        """The pins and the new lock as one plan list. The lock in force goes in front of the new one: the
        plan takes the last lock it knows, so a comp the data no longer has leaves the old lock in place."""
        old = self._locked() if key else None
        locks = [LOCK_PREFIX + k for k in ((old if old != key else None), key) if k]
        saved = self._apply(self._plan.pins() + locks)
        return (LOCK_PREFIX + key in saved) if key else not any(p.startswith(LOCK_PREFIX) for p in saved)

    def act(self, action: str, key: str | None = None) -> dict[str, Any]:
        """Do one action; ``{ok, action, key, name, error}`` (``error``: why not, in Chinese, for a log), plus
        ``collapsed`` and ``tab`` (the rect of the 收起 / 展开 control as the page drew it, None before it did)
        for hide / show."""
        if action == "lock_toggle":  # one key for both (the strip's hotkey)
            action = "unlock" if self._locked() else "lock"
        with self._lock:
            if action in WINDOW_ACTIONS:
                if self._collapsed != (action == "hide"):
                    self._collapsed = action == "hide"
                    self._version += 1
                tab = next((list(c["rect"]) for c in self._controls if c["id"] in WINDOW_ACTIONS), None)
                return dict(self._done(action, None, None, True, ""), collapsed=self._collapsed, tab=tab)
            if action == "unlock":
                self._ring = None
                return self._done(action, None, None, self._set_lock(None), "解锁没有生效")
            if action == "lock":
                t = self._target()
                key = key or (t["key"] if t else None)
                if not key:
                    return self._done(action, None, None, False, "还没有目标阵容")
                name = t.get("name") if t and t.get("key") == key else self._alt_name(t, key)
                self._ring = None
                return self._done(action, key, name, self._set_lock(key), "这套阵容不在现有数据里")
            if action == "next":
                return self._next()
        return self._done(action, None, None, False, "没有这个操作")

    def _next(self) -> dict[str, Any]:
        now = self._clock()
        ring = self._ring
        if ring is not None and now - ring["at"] <= RING_FRESH_S and self._locked() == ring["keys"][ring["i"]]:
            ring["i"] = (ring["i"] + 1) % len(ring["keys"])
        else:
            t = self._target()
            if t is None:
                return self._done("next", None, None, False, "还没有目标阵容")
            alts = [a for a in t.get("alternatives") or [] if isinstance(a, dict) and a.get("key") and a["key"] != t["key"]]
            if not alts:
                return self._done("next", None, None, False, "没有备选阵容")
            names = {t["key"]: t.get("name"), **{a["key"]: a.get("name") for a in alts}}
            ring = self._ring = {"keys": list(names), "names": names, "i": 1, "at": now}
        ring["at"] = now
        key = ring["keys"][ring["i"]]
        return dict(self._done("next", key, ring["names"].get(key), self._set_lock(key), "这套阵容不在现有数据里"),
                    index=ring["i"], of=len(ring["keys"]))

    @staticmethod
    def _alt_name(t: dict[str, Any] | None, key: str) -> str | None:
        return next((a.get("name") for a in (t or {}).get("alternatives") or [] if isinstance(a, dict) and a.get("key") == key), None)

    @staticmethod
    def _done(action: str, key: str | None, name: Any, ok: bool, why: str) -> dict[str, Any]:
        return {"ok": bool(ok), "action": action, "key": key, "name": name if isinstance(name, str) else None, "error": None if ok else why}

    # -- the strip window: where the page drew its controls, and a click on the window

    def report(self, controls: list[dict[str, Any]]) -> None:
        """The controls as the strip window's page drew them last (``clean_controls``)."""
        with self._lock:
            self._controls, self._reported = list(controls), time.time()

    def reported(self) -> dict[str, Any]:
        with self._lock:
            return {"collapsed": self._collapsed, "controls": [dict(c) for c in self._controls], "at": self._reported}

    def ui(self) -> tuple[int, dict[str, Any]]:
        """(version, the strip window's own state: {collapsed}); the version moves when it changes."""
        with self._lock:
            return self._version, {"collapsed": self._collapsed}

    def click(self, x: float, y: float) -> dict[str, Any]:
        """A click on the strip window at ``x``, ``y`` (fractions of the page: the window's whole client area,
        also while only its tab shows): ``{control, rect, ...act's result}``. The control under the point is
        done; 收起 and 展开 are one control that flips the window, whichever label the page had drawn by then.
        ``control`` None: the point is on no control, nothing is done."""
        with self._lock:
            hit = next((c for c in self._controls if c["rect"][0] <= x < c["rect"][2] and c["rect"][1] <= y < c["rect"][3]), None)
            action = hit["id"] if hit is not None else None
            if action in WINDOW_ACTIONS:
                action = "show" if self._collapsed else "hide"
        if hit is None:
            return {"control": None, "ok": False}
        return {"control": action, "rect": list(hit["rect"]), **self.act(action, hit.get("key"))}

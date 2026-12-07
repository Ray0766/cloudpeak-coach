"""The panel's analysis blocks, built around one target comp, each in its own guard.

``Panel.build`` is shared by the live monitor (``LiveMonitor.republish``) and the demo (``cli
demo``). It is pure apart from a small cache of the comp candidates: everything comes in through
``PanelInput`` (the monitor gathers it from the log, the end-of-game file, the HUD and the screen
readers; the demo from files on disk).

One target comp for every module (``target``): the comp locked in this game ("lock:<id>" first in
``PanelInput.plan``, see ``plan.PlanStore``), else the first comp pinned before the game (any id
space: a TFT Academy comp id, a Blitz comp id or slug, a MetaTFT comp id, or a candidate key
"blitz:<id>" / "metatft:<id>"), else the suggestion: the comp ``Panel`` holds (``hold_target``: the
best-scoring comp, kept until a challenger clearly beats it in consecutive rounds), else the comps
block's first ranked comp. A locked comp never changes until it is unlocked (or, for an in-game
lock, the next game starts). Each module gets the id it accepts: units for the pool, the Blitz
(else MetaTFT) id for items, the pinned / ranked id for augments (all three id spaces), and
``econ.plan_for`` builds the levelling plan. The target block also carries the lead (how far ahead
it is, a challenger, why it was kept) and the next two comps, each lockable from the panel: the
hold, the lead and that list all compare with one list of other comps (``rivals``).

Every block is a dict or None; a block that raises becomes ``{"available": False, "error":
"<type>: <msg>"}`` (``error_block``) and is reported through ``on_error`` - one block failing never
stops the others.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from .config import DEFAULTS
from .handgold import confirmed_counts
from .models import SetData, Sheets
from .plan import LOCK_PREFIX

# Order of computation: later blocks use earlier ones (target <- comps; compcard <- target; econ <- scout;
# augments <- scout's lobby ranks).
BLOCKS = ("recommend", "comps", "target", "fit", "compcard", "pool", "items", "scout", "econ", "augments", "situation", "perception",
          "quests", "collab")
# Fields of an ``augments_state`` card copied onto the offer card of the same slot (the offer card's
# own fields - slot, id, name, tier, desc, note ... - are kept).
CARD_FIELDS = ("letter", "total", "rank", "pick", "breakdown", "reroll", "rerolls", "rerolls_left", "rerolls_left_min", "shown", "tier_name", "hero",
               "strength_class")
HAND_TERMS = ("augments", "emblems", "carry", "collab")  # the score terms ``comps.hand_context`` adds (shown on the target block)
ALT_FACES = 3  # portraits next to an alternative's name: its signature champions, then its carries (display only)
CRAFT_OTHERS = 10  # other comps (best score first) handed to the craft advice; it searches items.CRAFT_ALT_COMPS of them
ERROR_LEN = 200
KEY_PREFIXES = ("blitz:", "metatft:", "academy:")  # comp keys (comps.candidates; pick_target's Academy fallback)
ANCHOR_STAR = 2  # a signature champion fielded at this star or more anchors its comp (hold_target)
ALTERNATIVES = 2  # comps listed under the target, each lockable
# On the comps, items and econ blocks once the local player is out (``player_out``): the fast-9 hint, the
# craft advice, the hand's score terms and the emblem comps are not offered any more (None)
OUT_NOTE = "你已出局：不再给九五、合成和手里的纹章 / 海克斯建议"


def error_block(exc: BaseException, **extra: Any) -> dict[str, Any]:
    return {"available": False, "error": f"{type(exc).__name__}: {exc}"[:ERROR_LEN], **extra}


@dataclass
class PanelInput:
    setdata: SetData
    sheets: Sheets | None = None
    bundle: dict[str, Any] | None = None  # MetaTFT bundle (extstats.load_bundle)
    blitz: dict[str, Any] | None = None  # Blitz bundle (blitz.load_blitz, linked to the MetaTFT comps)
    match: dict[str, Any] | None = None  # state["match"] (MatchState.content())
    holdings: Any = None  # recommend.Holdings (None: from ``match``)
    hud: Any = None  # a fresh HudState, None when stale or not read
    offer_hud: Any = None  # the last HudState read before an offer (the offer screen hides the HUD)
    plan: list[str] = field(default_factory=list)  # pinned comp ids, first = the target ("lock:<id>": locked in this game)
    offer: dict[str, Any] | None = None  # OfferTracker.snapshot()
    scout_prev: dict[str, Any] | None = None  # the match content of the previous end-of-game write
    vision: dict[str, Any] = field(default_factory=dict)  # {"marks", "bench", "augments", "armory"}: reader results
    screens: dict[str, bool] = field(default_factory=dict)  # {"carousel": bool, "armory": bool}: opened recently (TFT.log)
    picks: list[dict[str, Any]] | None = None  # AugmentPicks.view(game)["picks"]
    comp_guides: dict[str, dict[str, Any]] | None = None  # augments.load_comp_guides(): MetaTFT guide titles (None: unchecked)
    blitz_raw: dict[str, dict[str, Any]] | None = None  # compcard.load_blitz_raw(): per-level lineups for the comp card
    # the HUD's gold against the log (cloudpeak.handgold): {"records": the game's gold records (None: none recorded),
    # "events": the ledger's events with their times, "now": the time of this build}; None: not checked (no log)
    gold: dict[str, Any] | None = None
    # 合奏 (collab.py): the groups (collab.group_list) and this game's group as the player gave it (collab.Choice.view);
    # None: no list / no choice
    collab_groups: dict[str, Any] | None = None
    collab: dict[str, Any] | None = None


@dataclass
class TargetHold:
    """The suggested target between builds (``Panel.hold``; a restart or a new game starts fresh)."""

    game: Any = None  # the game it belongs to
    key: str | None = None  # the held comp (a candidate key)
    since: Any = None  # the round (``round_clock``) it was chosen in
    previous: str | None = None  # the name of the comp it replaced
    # why it replaced that one: "beaten" (it was a margin above the replaced one in the rounds), "no_units" (the
    # replaced one shared no unit with me); None for the first pick
    why: str | None = None
    # "variant" (it has the replaced one's main carry: the items stay) | "direction" (another carry); None for the first pick
    kind: str | None = None
    beaten: list[Any] = field(default_factory=list)  # consecutive judged rounds some comp was a margin above it
    # per comp key, the consecutive judged rounds (up to the last) that comp was a margin above it
    ahead: dict[str, int] = field(default_factory=dict)
    challenger: str | None = None  # the best of the comps a margin above it in the last judged round
    judged: Any = None  # the last round judged (each round once, at its first build)


@dataclass
class RoundMemory:
    """What the panel keeps of the rounds of a game (``Panel.rounds``; a restart or a new game starts fresh, as
    ``hold`` does), to bound the units that may be on the bench (``Holdings.near``): my board at the newest build of
    the round before (``prev_board``) and the ledger at that round's first build (``prev_ledger``: what was bought
    since). A round is a ``round_clock`` value."""

    game: Any = None
    clock: Any = None
    board: list[dict[str, Any]] = field(default_factory=list)  # my units (with their items) at this round's newest build
    ledger: dict[str, tuple[int, ...]] = field(default_factory=dict)  # ``ledger_marks`` at this round's first build
    prev_board: list[dict[str, Any]] = field(default_factory=list)
    prev_ledger: dict[str, tuple[int, ...]] = field(default_factory=dict)
    at: float | None = None  # when the write of this round's first build was made (``last_write.mtime``)
    prev_at: float | None = None  # the same of the round before: what was bought or sold since counts (None: all game)

    def near(self, marks: dict[str, tuple[int, ...]]) -> frozenset[str]:
        """The units on my board the round before, and those acquired since it began (``marks`` against ``prev_ledger``)."""
        out = {u["id"] for u in self.prev_board if isinstance(u, dict) and u.get("id")}
        for uid, now in marks.items():
            was = self.prev_ledger.get(uid) or (0,) * len(now)
            if any(a > b for a, b in zip(now, was)):
                out.add(uid)
        return frozenset(out)


def ledger_marks(match: dict[str, Any] | None, held: Any, confirmed: dict[str, int] | None = None) -> dict[str, tuple[int, ...]]:
    """Per unit what the log counted of it: (bought, star2, star3) from ``match["ledger"]["units"]`` - with
    ``confirmed`` (``handgold.confirmed_counts``), the purchases the HUD's gold confirmed in place of every one bought;
    without a readable log, the shop inference's copies (``Holdings.ledger_counts``)."""
    units = ((match or {}).get("ledger") or {}).get("units")
    if isinstance(units, dict) and getattr(held, "source", None) == "clientlog":
        out = {uid: tuple(int(row.get(k) or 0) for k in ("bought", "star2", "star3")) for uid, row in units.items() if isinstance(row, dict)}
        if confirmed is not None:
            out = {uid: (int(confirmed.get(uid, 0)),) + m[1:] for uid, m in out.items()}
        return out
    return {uid: (int(n),) for uid, n in (getattr(held, "ledger_counts", None) or {}).items()}


def next_rounds(mem: RoundMemory, match: dict[str, Any] | None, clock: Any, marks: dict[str, tuple[int, ...]],
                scout_prev: dict[str, Any] | None) -> RoundMemory:
    """``mem`` after one build of round ``clock`` (pure). A new round: the round before's newest board and first
    ledger become ``prev_*``. A game the panel first sees before any write: nothing before it, everything bought counts
    as just bought. One it first sees with writes already made (started or restarted mid-game): the board of the write
    before (``scout_prev``, same game) as the round before's, the ledger as it is (nothing counts as just bought)."""
    game = _game_of(match)
    board = [u for u in ((match or {}).get("me") or {}).get("board") or [] if isinstance(u, dict)]
    at = _time(((match or {}).get("last_write") or {}).get("mtime"))
    if game != mem.game:
        if not (match or {}).get("writes"):
            return RoundMemory(game=game, clock=clock, board=board, ledger=dict(marks), at=at)
        prev = scout_prev if isinstance(scout_prev, dict) and str(scout_prev.get("game_id")) == str(game) else None
        prev_board = [u for u in ((prev or {}).get("me") or {}).get("board") or [] if isinstance(u, dict)]
        prev_at = _time(((prev or {}).get("last_write") or {}).get("mtime"))
        return RoundMemory(game=game, clock=clock, board=board, ledger=dict(marks), prev_board=prev_board, prev_ledger=dict(marks),
                           at=at, prev_at=prev_at if prev_at is not None else at)
    if clock != mem.clock:
        return RoundMemory(game=game, clock=clock, board=board, ledger=dict(marks), prev_board=mem.board, prev_ledger=mem.ledger,
                           at=at, prev_at=mem.at)
    return replace(mem, board=board)


def _time(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def gold_hand(held: Any, mem: RoundMemory, match: dict[str, Any] | None, gold: dict[str, Any], checks: list[dict[str, Any]],
              costs: dict[str, int], picks: list[dict[str, Any]] | None = None) -> tuple[Any, dict[str, Any]]:
    """``held`` (its ``near`` from ``mem``) after what the HUD's gold showed sold since the round before began
    (``handgold``): a unit sold for sure (every way to explain a rise sells it) leaves ``near`` once no piece of it
    is left (a piece of my board in the newest write sold: ``sold``, and off the board counts); a unit a rise may be
    the sale of, among other ways to explain it, stays in, ``unsure``. -> (the holdings, {checks, rises}: what the
    gold said, for the timeline)."""
    from .handgold import attribute, gold_rises

    since = mem.prev_at if mem.prev_at is not None else float("-inf")
    now = float(gold.get("now") or 0.0)
    events = list(gold.get("events") or [])
    rises = [r for r in gold_rises(gold.get("records"), events, checks, now, picks) if r["since"] > since]
    if not rises:
        return held, {"checks": checks, "rises": []}
    board = [u for u in ((match or {}).get("me") or {}).get("board") or [] if isinstance(u, dict) and u.get("id")]
    at = mem.at if mem.at is not None else since
    judged, left = attribute(rises, hand_pieces(board, mem.prev_board, events, checks, costs, since, at))
    remaining = {p["id"] for p in left}
    gone = {u for r in judged for u, _, _ in r["sold"] if u not in remaining}
    unsure = {u for r in judged for u in r["units"]} - gone
    sold = tuple((uid, int(star)) for r in judged for uid, star, on_board in r["sold"] if on_board)
    out = held
    if sold:
        counts, stars = dict(held.board_counts), dict(held.board_star)
        for uid, st in sold:
            counts[uid] = max(0, int(counts.get(uid, 0)) - 3 ** (st - 1))
            if counts[uid] == 0:
                counts.pop(uid)
                stars.pop(uid, None)
        out = replace(out, board_counts=counts, board_star=stars, sold=sold)
    near = None if out.near is None else frozenset(out.near - gone)
    out = replace(out, near=near, unsure=frozenset(unsure))
    return out, {"checks": checks, "rises": judged}


def hand_pieces(board: list[dict[str, Any]], prev_board: list[dict[str, Any]], events: list[dict[str, Any]],
                checks: list[dict[str, Any]], costs: dict[str, int], since: float, at: float) -> list[dict[str, Any]]:
    """What may be in hand, for ``handgold.attribute``: the pieces of my board in the newest write (made at ``at``),
    those of the write before not on it now ("prev"), the purchases since ``since`` the gold did not show unmade
    ("bought"), and, as other ways to explain a rise, every unit bought before ``since`` ("old": up to two pieces,
    and one of each star the log's star-ups made). A star-up (the log's) merges three pieces of the star below into
    one: after the write, on the board if one of them was; before it, the board shows what came of it."""
    from .handgold import sell_value

    star = lambda u: int(u.get("star") or 1) if isinstance(u.get("star"), int) else 1  # noqa: E731
    val = lambda uid, st: sell_value(int(costs.get(uid) or 0), st)  # noqa: E731
    pieces = [{"id": u["id"], "value": val(u["id"], star(u)), "since": at, "kind": "board", "star": star(u)} for u in board]
    left_on = Counter(u["id"] for u in board)
    for u in prev_board:  # on my board the round before and not now: maybe on the bench
        if isinstance(u, dict) and u.get("id"):
            if left_on[u["id"]] > 0:
                left_on[u["id"]] -= 1
                continue
            pieces.append({"id": u["id"], "value": val(u["id"], star(u)), "since": since, "kind": "prev", "star": star(u)})
    status = {(float(c["ts"]), c["unit"]): c["status"] for c in checks}
    old: dict[tuple[str, int], int] = {}
    timed = sorted((e for e in events if e.get("kind") in ("purchase", "star_up") and isinstance(e.get("ts"), (int, float))
                    and e.get("unit")), key=lambda e: e["ts"])
    for e in timed:
        uid, ts = e["unit"], float(e["ts"])
        if ts <= since:
            key = (uid, 1) if e["kind"] == "purchase" else (uid, int(e.get("star") or 2))
            old[key] = min(2 if key[1] == 1 else 1, old.get(key, 0) + 1)
        elif e["kind"] == "purchase":
            if status.get((ts, uid)) != "unconfirmed" and int(costs.get(uid) or 0) > 0:
                pieces.append({"id": uid, "value": val(uid, 1), "since": ts, "kind": "bought", "star": 1})
        else:
            st = int(e.get("star") or 2)
            kinds = ("bought", "prev") if ts < at else ("bought", "prev", "board")
            parts = sorted((p for p in pieces if p["id"] == uid and p["star"] == st - 1 and p["kind"] in kinds and p["since"] < ts),
                           key=lambda p: (kinds.index(p["kind"]), -p["since"]))[:3]
            for p in parts:
                pieces.remove(p)
            on_board = any(p["kind"] == "board" for p in parts)
            if ts >= at or not any(p["id"] == uid and p["star"] == st and p["kind"] == "board" for p in pieces):
                pieces.append({"id": uid, "value": val(uid, st), "since": ts, "kind": "board" if on_board else "bought", "star": st})
    for (uid, st), n in old.items():
        if int(costs.get(uid) or 0) > 0:
            pieces.extend({"id": uid, "value": val(uid, st), "since": float("-inf"), "kind": "old", "star": st} for _ in range(n))
    return pieces


class Panel:
    """Builds the blocks; keeps the comp candidates while the bundles are the same objects, the
    suggested target between builds (``hold``) and the round before (``rounds``)."""

    def __init__(self, target_cfg: dict[str, Any] | None = None) -> None:
        self._key: tuple[int, int, int, int] | None = None
        self._cands: list[dict[str, Any]] = []
        self._lk: Any = None
        self._memo: dict[str, tuple[Any, Any]] = {}  # block -> (inputs key, result): blocks the HUD does not change
        cfg = {**DEFAULTS["target"], **(target_cfg or {})}
        self.switch_margin = max(0.0, float(cfg["switch_margin"]))
        self.switch_rounds = max(1, int(cfg["switch_rounds"]))
        self.hold = TargetHold()
        # the units random-unit augments handed over (augplay.UnitTracker: 金色星光秀's unit, read off the board and the log)
        from .augplay import UnitTracker

        self.unit_tracker = UnitTracker()
        self.rounds = RoundMemory()
        # what this build judged with, for the replay's measures (``replaygame._read_build``); never in the blocks
        self.last: dict[str, Any] = {}
        self.fast9_closed: tuple[Any, dict[str, Any]] | None = None  # (game, {stage, text}): the fast-9 line closed this game
        self.emblem_pick: dict[tuple[Any, Any], str] = {}  # (game, trait) -> the comp an emblem trait was first shown with

    def _cached(self, name: str, key: Any, fn: Callable[[], Any]) -> Any:
        """``fn()`` again only when ``key`` changed (a shallow copy out: callers add fields to it)."""
        hit = self._memo.get(name)
        if hit is None or hit[0] != key:
            hit = (key, fn())
            self._memo[name] = hit
        return dict(hit[1]) if isinstance(hit[1], dict) else hit[1]

    def candidates(self, setdata: SetData, bundle: dict[str, Any] | None, blitz: dict[str, Any] | None,
                   comp_guides: dict[str, dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], Any]:
        from .comps import Lookup, candidates

        key = (id(setdata), id(bundle), id(blitz), id(comp_guides))
        if key != self._key:
            self._lk = Lookup(setdata)
            self._cands = candidates(bundle, blitz, self._lk, comp_guides)
            self._key = key
        return self._cands, self._lk

    def build(self, inp: PanelInput, on_error: Callable[[str, BaseException], None] | None = None) -> dict[str, Any]:
        """{block: dict|None} for BLOCKS, plus "_ms": {block: milliseconds}."""
        from . import catalog as catalog_mod, comps as comps_mod, quests as quests_mod, view as view_mod

        out: dict[str, Any] = {}
        ms: dict[str, float] = {}
        held: Any = inp.holdings
        if held is None:
            try:
                held = comps_mod.holdings_from_match(inp.match)
            except Exception as exc:  # the blocks that need the holdings fail on their own
                if on_error is not None:
                    on_error("holdings", exc)
        clock = round_clock(inp.match, inp.hud)
        gold_said: dict[str, Any] | None = None
        if inp.match is not None and held is not None:
            # off the board, only what was on it the round before or bought since counts as maybe on the bench: a unit
            # bought rounds ago and not fielded since was counted as held for the rest of the game (up to 24 at once;
            # 54 of 112 builds of four recorded games had more of them than the bench's 9 slots). A purchase counts once
            # the HUD's gold confirmed it, and not after the gold showed it sold (cloudpeak.handgold: the game of
            # 2026-11-30 said 「换上 伊莉丝」 at 2-7 for an Elise bought and sold at 2-6)
            try:
                checks = None
                costs: dict[str, int] = {}
                if isinstance(inp.gold, dict) and getattr(held, "source", None) == "clientlog":
                    from .handgold import purchase_checks

                    costs = {c.id: int(c.cost or 0) for c in inp.setdata.champions}
                    checks = purchase_checks(inp.gold.get("records"), inp.gold.get("events") or [], costs, float(inp.gold.get("now") or 0.0))
                marks = ledger_marks(inp.match, held, confirmed_counts(checks) if checks is not None else None)
                self.rounds = next_rounds(self.rounds, inp.match, clock, marks, inp.scout_prev)
                held = replace(held, near=self.rounds.near(marks))
                if checks is not None:
                    held, gold_said = gold_hand(held, self.rounds, inp.match, inp.gold, checks, costs, inp.picks)  # type: ignore[arg-type]
            except Exception as exc:  # unbounded, as before
                if on_error is not None:
                    on_error("rounds", exc)

        def guard(name: str, fn: Callable[[], Any], **on_fail: Any) -> None:
            t0 = time.perf_counter()
            try:
                out[name] = fn()
            except Exception as exc:  # one block's bad data must not break the others
                out[name] = error_block(exc, **on_fail)
                if on_error is not None:
                    on_error(name, exc)
            ms[name] = round((time.perf_counter() - t0) * 1000.0, 2)

        cands: list[dict[str, Any]] = []
        lk: Any = None

        def prepare() -> None:
            nonlocal cands, lk
            cands, lk = self.candidates(inp.setdata, inp.bundle, inp.blitz, inp.comp_guides)

        try:
            prepare()
        except Exception as exc:
            if on_error is not None:
                on_error("candidates", exc)

        # recommend and scout depend on the match, the holdings and the bundles, not on the HUD: they are
        # computed again only when those change (~10 ms and ~3 ms saved on most ticks)
        base = (id(inp.setdata), id(inp.bundle), id(inp.blitz), id(inp.comp_guides), _json_key(inp.match))
        guard("recommend", lambda: self._cached("recommend", base + (_holdings_key(held),), lambda: self._recommend(inp, held)),
              owned=[], comps=[])
        def pinned() -> dict[str, Any] | None:  # the pinned comp needs no comps block (the ranked one does)
            t = pick_target(inp, None, None, cands) if inp.plan and cands is not None else None
            return t if isinstance(t, dict) and t.get("found") and t.get("pinned") else None

        pin: dict[str, Any] | None = None
        try:
            pin = pinned()
        except Exception:  # pick_target raises again in the target block, which reports it
            pin = None
        # what I hold besides units (picked augments, emblems, Spatula / Frying Pan): it moves the scores
        # and feeds the craft advice; None (outside a game, out of it, or it failed) scores as before
        out_now = player_out(inp.match)
        hand: dict[str, Any] | None = None
        try:
            prev_board = self.rounds.prev_board if inp.match is not None and self.rounds.game == _game_of(inp.match) else None
            hand = None if out_now else hand_of(inp, prev_board=prev_board)
            if hand is not None:
                # which unit a random-unit augment gave (augplay): then the hand again with it (comps.augment_units' rows)
                me = (inp.match or {}).get("me") or {}
                rows = [r for r in self.unit_tracker.update(_game_of(inp.match), inp.picks, inp.setdata, board=me.get("board") or [],
                                                            emblems=hand.get("emblems"), ledger=(inp.match or {}).get("ledger"),
                                                            events=(inp.gold or {}).get("events"), stage=hand.get("stage"))
                        if isinstance(r, dict) and r.get("unit")]
                if rows:
                    hand = hand_of(inp, prev_board=prev_board, promised=rows)
            if held is not None:
                held = comps_mod.with_granted(held, hand)  # units a picked augment handed over: on the bench until fielded
        except Exception as exc:
            if on_error is not None:
                on_error("hand", exc)
        # every candidate scored once: the comps block's ranking and the suggestion use the same scores
        scored: list[dict[str, Any]] = []
        if cands and held is not None:
            try:
                board = list(((inp.match or {}).get("me") or {}).get("board") or [])
                scored = comps_mod.score_all(cands, held, board, comps_mod.opponents(inp.match), lk, hand=hand)
            except Exception as exc:  # the comps block scores (and fails) on its own
                if on_error is not None:
                    on_error("scores", exc)
        board_star = dict(getattr(held, "board_star", None) or {})
        self.last = {"scored": scored, "held": held, "clock": clock, "board_star": board_star, "gold": gold_said}
        lead: dict[str, Any] | None = None
        if pin is not None:
            self.hold = TargetHold(game=_game_of(inp.match))  # a lock replaces the suggestion: unlocking starts fresh
        elif scored:
            try:
                self.hold, lead = hold_target(self.hold, scored, board_star, _game_of(inp.match), clock,
                                              self.switch_margin, self.switch_rounds, out=player_out(inp.match))
            except Exception as exc:  # the ranked comp stands in
                lead = None
                if on_error is not None:
                    on_error("hold", exc)
        aim: Any = pin if pin is not None else (self.hold.key if lead is not None else None)
        guard("comps", lambda: comps_mod.comps_state(inp.match, inp.hud, inp.setdata, inp.bundle, inp.blitz, held,
                                                     target=aim, scored=scored or None, hand=hand, comp_guides=inp.comp_guides,
                                                     cands=cands or None))
        if isinstance(out.get("comps"), dict) and scored:
            try:
                self._hold_emblem_comps(out["comps"], scored, _game_of(inp.match))
            except Exception as exc:  # the list as ranked stands
                if on_error is not None:
                    on_error("emblem_comps", exc)
        guard("target", lambda: self._target(inp, out.get("comps"), out.get("recommend"), cands, lk, scored, board_star, lead))
        if isinstance(out.get("target"), dict):
            out["target"]["promise_note"] = promise_note(hand, cands, inp.setdata) if hand is not None and cands else None
        # every comp's fit to my game now, for the comps table in a game (``catalog.fit_view``)
        guard("fit", lambda: catalog_mod.fit_view(scored, held, inp.sheets) if scored else None)
        target = out["target"] if isinstance(out.get("target"), dict) and out["target"].get("found") else None
        fielding = out["comps"].get("fielding") if isinstance(out.get("comps"), dict) else None
        if isinstance(fielding, dict):
            try:
                if keeps_board(target, fielding, scored):
                    out["comps"]["fielding"] = board_as_is(fielding)
            except Exception as exc:  # the swaps as fielding found them stand
                if on_error is not None:
                    on_error("fielding", exc)
        from .layouts import stamp as layouts_stamp

        card_key = ((target or {}).get("key"), id(inp.setdata), id(inp.bundle), id(inp.blitz), id(inp.sheets), id(inp.blitz_raw),
                    id(inp.comp_guides), layouts_stamp())  # a board the player moved (layouts.py): built again
        guard("compcard", lambda: self._cached("compcard", card_key, lambda: target_card(inp, target, cands)))
        guard("pool", lambda: self._pool(inp, held, target))
        guard("items", lambda: self._items(inp, target, hand, cands, lk, scored))
        scout_key = base + (_json_key(inp.scout_prev), _json_key((inp.vision.get("marks") or {}).get("value")))
        guard("scout", lambda: self._cached("scout", scout_key, lambda: self._scout(inp, cands, lk)))
        guard("econ", lambda: self._econ(inp, target, out.get("scout")))
        guard("augments", lambda: self._augments(inp, target, out.get("scout")))
        guard("situation", lambda: self._situation(inp, hand, held, scored, cands, lk, target, out.get("augments")))
        guard("perception", lambda: self._perception(inp))
        # the picked augments that ask something (a goal, a condition each round), with what the readings show of it
        guard("quests", lambda: {"items": []} if out_now or inp.match is None else quests_mod.quests_state(
            inp.picks, inp.setdata, lk if lk is not None else comps_mod.Lookup(inp.setdata), inp.match,
            getattr(inp.hud, "level", None), inp.vision.get("bench") if isinstance(inp.vision.get("bench"), dict) else None))
        # this game's 合奏 group (collab.py): the panel's picker and the chosen group's card keys (with the hand's emblems:
        # its 爵士乐 board's too)
        guard("collab", lambda: collab_block(inp, lk, hand))
        if out_now:  # nothing left to play for: the hand, craft and fast-9 suggestions are withdrawn, with one line why
            for name in ("comps", "items", "econ"):
                if isinstance(out.get(name), dict) and "error" not in out[name]:
                    out[name]["out_note"] = OUT_NOTE
        out["view"] = view_mod.view_state({**out, "match": inp.match})  # what the page shows, as fields (cloudpeak.view)
        if on_error is not None:  # a view part that failed is None on the page: its error goes where the blocks' go
            for err in out["view"].get("errors") or []:
                on_error("view", RuntimeError(err))
        out["_ms"] = ms
        return out

    def _situation(self, inp: PanelInput, hand: dict[str, Any] | None, held: Any, scored: list[dict[str, Any]],
                   cands: list[dict[str, Any]], lk: Any, target: dict[str, Any] | None, aug_block: Any) -> dict[str, Any] | None:
        """Which situational blocks the page draws now and what two of them say (``cloudpeak.situation``): ``{stage,
        picks, aug_row, carousel_soon, ladder, offer_turn: {augment id: {key, name, same}}}``; None outside a game."""
        from . import comps as comps_mod, situation as sit

        if not inp.match:
            return None
        stage = (hand or {}).get("stage")
        if stage is None:
            last = inp.match.get("last_write") or {}
            stage = last.get("stage") or last.get("round")
        picked = [p.get("id") if isinstance(p, dict) else p for p in inp.picks or []]
        cards = [c for c in (aug_block or {}).get("cards") or [] if isinstance(aug_block, dict) and isinstance(c, dict) and c.get("id")]
        board_star = dict(getattr(held, "board_star", None) or {})
        play = in_play(_values(scored, board_star, self.switch_margin)[1]) if scored else []
        board = list(((inp.match or {}).get("me") or {}).get("board") or [])
        out: dict[str, Any] = {"stage": str(stage) if stage else None, "picks": len(picked),
                               "aug_row": sit.aug_row(len(picked), stage),
                               "carousel_soon": sit.carousel_soon(stage, "carousel" if inp.screens.get("carousel") else None),
                               "ladder": sit.ladder(play, board, picked, [c["id"] for c in cards], inp.setdata) if scored else None,
                               "offer_turn": None}
        if cards and scored and held is not None and hand is not None:
            turn = {}
            now = target or {}
            for c in cards[:3]:
                two = hand_of(replace(inp, picks=list(inp.picks or []) + [{"id": c["id"]}]), prev_board=self.rounds.prev_board)
                h2 = comps_mod.with_granted(held, two)
                s2 = comps_mod.score_all(cands, h2, board, comps_mod.opponents(inp.match), lk, hand=two)
                p2 = in_play(_values(s2, dict(getattr(h2, "board_star", None) or {}), self.switch_margin)[1]) if s2 else []
                if p2:
                    top = p2[0]["comp"]
                    # fixed: the comp's exceptions with this card picked (海克斯定死...); early: before 3-1, where an
                    # exception ranks a comp above any tier - and no comp is chosen yet unless the target is locked or pinned
                    turn[c["id"]] = {"key": top["key"], "name": top.get("name"),
                                     "same": top["key"] == now.get("key") or _same_name(top.get("name")) == _same_name(now.get("name")),
                                     "fixed": [f["text"] for f in p2[0].get("fixed") or [] if isinstance(f, dict) and f.get("text")],
                                     "early": is_early(s2), "chosen": bool(now.get("pinned"))}
            out["offer_turn"] = turn or None
        return out

    def _hold_emblem_comps(self, comps_block: dict[str, Any], scored: list[dict[str, Any]], game: Any) -> None:
        """The comps each emblem trait suits (``comps.emblem_comps``, "能玩 X" in the craft advice) as the target is
        held: only comps ``in_play`` (sharing a unit with me while any does), and the one shown first for a trait
        stays first for the game while it is still listed (a real game's 制作人 emblem pointed at 5 comps in turn
        from 2-5 to 5-3, one of them sharing no unit with me)."""
        play = {x["comp"]["key"] for x in in_play(scored)}
        self.emblem_pick = {k: v for k, v in self.emblem_pick.items() if k[0] == game}
        for row in comps_block.get("emblem_comps") or []:
            if not isinstance(row, dict):
                continue
            comps = [c for c in row.get("comps") or [] if isinstance(c, dict) and c.get("key") in play]
            held = self.emblem_pick.get((game, row.get("trait")))
            first = next((c for c in comps if c["key"] == held), None)
            if first is not None:
                comps = [first] + [c for c in comps if c is not first]
            elif comps:
                self.emblem_pick[(game, row.get("trait"))] = comps[0]["key"]
            row["comps"] = comps

    # ------------------------------------------------------------------ blocks

    def _target(self, inp: PanelInput, comps_block: Any, rec_block: Any, cands: list[dict[str, Any]], lk: Any,
                scored: list[dict[str, Any]], board_star: dict[str, int], lead: dict[str, Any] | None) -> dict[str, Any] | None:
        t = pick_target(inp, comps_block, rec_block, cands, held=self.hold.key if lead is not None else None)
        if t is not None and scored:
            board = list(((inp.match or {}).get("me") or {}).get("board") or [])
            target_view(t, scored, board_star, lk, lead, self.switch_margin, board=board, held=self.last.get("held"), sheets=inp.sheets)
        return t

    @staticmethod
    def _recommend(inp: PanelInput, held: Any) -> dict[str, Any]:
        from .recommend import recommend_state

        return recommend_state(held, inp.bundle, inp.setdata, blitz=inp.blitz, match=inp.match, comp_guides=inp.comp_guides)

    @staticmethod
    def _pool(inp: PanelInput, held: Any, target: dict[str, Any] | None) -> dict[str, Any] | None:
        from .pool import pool_state

        res = pool_state(inp.match, inp.hud, inp.setdata, target["units"] if target else [], held)
        if res is not None:
            res["target"] = _target_ref(target)
        return res

    @staticmethod
    def _items(inp: PanelInput, target: dict[str, Any] | None, hand: dict[str, Any] | None = None,
               cands: list[dict[str, Any]] | None = None, lk: Any = None, scored: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        from .comps import target_candidate
        from .items import armory_choice, items_state

        tid = (target.get("blitz_id") or target.get("metatft_id") or target.get("id")) if target else None
        bench = bench_components(inp.vision.get("bench"), inp.setdata)
        # the craft advice judges for the target comp as a candidate (an Academy target too); the
        # alternative if the target changes comes from the other comps, best first
        tc = target_candidate(target, cands or [], lk if lk is not None else inp.setdata) if hand is not None and target else None
        twin = blitz_twin(tc, cands or []) if tc is not None else None
        if twin is not None:  # a MetaTFT target with a Blitz comp of its name: judge with the Blitz copy (emblem rows, holders)
            tc = twin
        others = [x["comp"] for x in scored or [] if tc is None or x["comp"]["key"] != tc["key"]][:CRAFT_OTHERS]
        res = items_state(inp.match, inp.setdata, inp.bundle, inp.blitz, tid, components=bench or None,
                          hand=hand, target_comp=tc, others=others, lead=(target or {}).get("lead"))
        if target and isinstance(res.get("target"), dict) and not res["target"].get("name"):  # a MetaTFT comp: no Blitz name
            res["target"]["name"] = target.get("name")
        res["bench"] = {"components": bench, "source": "screen"} if bench is not None else None
        if isinstance(res.get("carousel"), dict):
            res["carousel"] = carousel_of(inp, res["carousel"], target, hand, tc, cands, lk)
            res["carousel"]["active"] = bool(inp.screens.get("carousel"))
        offered = armory_offered(inp.vision.get("armory"))
        res["armory"] = None
        if offered:
            res["armory"] = armory_choice(offered, inp.match, inp.setdata, inp.bundle, inp.blitz, tid, components=bench or None)
            res["armory"].update(active=bool(inp.screens.get("armory")), offered=offered, source="screen")
        return res

    def _scout(self, inp: PanelInput, cands: list[dict[str, Any]], lk: Any) -> dict[str, Any] | None:
        from .comps import classify_board
        from .scout import scout_state

        res = scout_state(inp.match, inp.scout_prev, inp.setdata)
        if not res or not res.get("players"):
            return res
        units_by_slot = {p.get("slot"): p.get("units") or [] for p in (inp.match or {}).get("players") or [] if isinstance(p, dict)}
        for p in res["players"]:
            p["comp"] = classify_board(units_by_slot.get(p["slot"]) or [], cands, lk) if cands else None
        nxt = next_opponents(inp.vision.get("marks"), inp.match)
        res["next_opponents"] = nxt
        marked = {c["slot"] for c in (nxt or {}).get("candidates") or [] if c.get("slot") is not None}
        for p in res["players"]:
            p["next_candidate"] = p["slot"] in marked
        return res

    def _econ(self, inp: PanelInput, target: dict[str, Any] | None, scout: Any) -> dict[str, Any] | None:
        from .econ import econ_state

        plan = econ_plan(target, inp.bundle, inp.blitz)
        lobby, source = econ_lobby(inp.hud, inp.match, scout if isinstance(scout, dict) else None)
        game = _game_of(inp.match)
        latch = self.fast9_closed[1] if self.fast9_closed is not None and game is not None and self.fast9_closed[0] == game else None
        out_now = player_out(inp.match)  # out of the game: no fast-9 hint (the bundles are what it is computed from)
        res = econ_state(inp.hud, inp.match, inp.setdata, plan, lobby=lobby, encounter_id=encounter_id(inp.match, inp.setdata),
                         blitz=None if out_now else inp.blitz, metatft=None if out_now else inp.bundle,
                         lobby_ranks=lobby_ranks_of(scout), fast9_closed=latch)
        f9 = (res or {}).get("fast9")
        if latch is None and game is not None and isinstance(f9, dict) and f9.get("closed_since"):  # closed by the timing: for the game
            window = next((c for c in f9.get("checks") or [] if c.get("key") == "window"), {})
            self.fast9_closed = (game, {"stage": f9["closed_since"], "text": window.get("text")})
        if res is not None:
            res["target"] = _target_ref(target)
            res["lobby_source"] = source
            if isinstance(res.get("pressure"), dict):
                res["pressure"]["lobby_source"] = source
        return res

    @staticmethod
    def _augments(inp: PanelInput, target: dict[str, Any] | None, scout: Any = None) -> dict[str, Any] | None:
        from .augments import augments_state

        hud = inp.hud if inp.hud is not None else inp.offer_hud
        res = augments_state(inp.offer, hud, inp.match, inp.setdata, inp.sheets, inp.bundle, inp.blitz, target["id"] if target else None,
                             comp_guides=inp.comp_guides, lobby_ranks=lobby_ranks_of(scout), chosen=bool(target and target.get("pinned")))
        if res is not None and inp.picks is not None:
            res["picks"] = inp.picks
        return res

    @staticmethod
    def _perception(inp: PanelInput) -> dict[str, Any] | None:
        from .vision import perception_state

        v = inp.vision
        res = perception_state(marks=v.get("marks"), bench=v.get("bench"), augments=v.get("augments"), armory=v.get("armory"),
                               ledger=(inp.match or {}).get("ledger"), match=inp.match, setdata=inp.setdata)
        if res is not None:
            for key, part in (("next_opponents", "marks"), ("bench", "bench"), ("augments", "augments"), ("armory", "armory")):
                if key in res and isinstance(v.get(part), dict):
                    res[key]["stage"] = v[part].get("stage")  # the HUD stage when it was read
            if inp.picks:
                res["augment_picks"] = inp.picks
        elif inp.picks:
            res = {"augment_picks": inp.picks}
        return res


def _json_key(value: Any) -> str:
    import json

    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _holdings_key(held: Any) -> Any:
    near = getattr(held, "near", None)
    return tuple(_json_key(getattr(held, k, None)) for k in ("board_counts", "ledger_counts", "board_star", "source", "note")) + (
        None if near is None else tuple(sorted(near)), tuple(sorted(getattr(held, "unsure", None) or ())), tuple(getattr(held, "sold", None) or ()))


# ------------------------------------------------------------------ target


def _cand_target(c: dict[str, Any], source: str, pinned: bool, pid: str | None = None, name: str | None = None) -> dict[str, Any]:
    return {
        "key": c["key"], "id": pid or str(c["id"]), "name": name or c["name"], "source": source, "pinned": pinned, "lock": None, "found": True,
        "comp_source": c["source"], "blitz_id": c.get("blitz_id"), "metatft_id": c.get("metatft_id"), "academy_id": None,
        "units": [u["id"] for u in c.get("units") or []], "core": [u["id"] for u in c.get("units") or [] if u.get("core")],
        "family": c.get("family") or c["key"],  # its comp (comps.same_comps): a variant swap within it is not a switch
    }


def _bare_id(pid: str) -> str:
    """The comp id inside a key "blitz:<id>" / "metatft:<id>" / "academy:<id>" (else the id itself)."""
    for prefix in KEY_PREFIXES:
        if pid.startswith(prefix) and len(pid) > len(prefix):
            return pid[len(prefix):]
    return pid


def _target_ref(target: dict[str, Any] | None) -> dict[str, Any] | None:
    return {k: target.get(k) for k in ("key", "id", "name", "source", "pinned")} if target else None


def _pinned_target(pid: str, inp: PanelInput, cands: list[dict[str, Any]], by_key: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The target for one plan entry (a key or an id of any source), None when no source has it."""
    from .augments import resolve_target

    c = by_key.get(pid)
    if c is not None:  # a candidate key (the panel's "set as target"): the id is the candidate's own
        return _cand_target(c, "plan", True)
    bare = _bare_id(pid)  # the modules take ids, not keys (a key whose candidate is gone)
    c = next((c for c in cands if bare in (str(c.get("blitz_id")), str(c.get("metatft_id")))), None)
    if c is not None:
        return _cand_target(c, "plan", True, bare)
    pid = bare
    res = resolve_target(pid, inp.bundle, inp.blitz, inp.sheets, inp.setdata)
    if not (res and res["found"]):
        return None
    b, m, a = res["blitz"], res["metatft"], res["academy"]
    c = next((c for c in cands if b is not None and c.get("blitz_id") == b.get("id")), None) or next(
        (c for c in cands if m is not None and str(c.get("metatft_id")) == str(m.get("id"))), None)
    name = a.name if a is not None and res["source"] == "academy" and a.name else res["name"]
    if c is not None:
        out = _cand_target(c, "plan", True, pid, name)
    else:  # an Academy comp no Blitz / MetaTFT comp shares half its units with
        out = {"key": f"{res['source']}:{pid}", "id": pid, "name": name, "source": "plan", "pinned": True, "found": True,
               "comp_source": res["source"], "blitz_id": None, "metatft_id": None, "academy_id": None,
               "units": list(res["units"]), "core": list(res["units"])}
    out["academy_id"] = a.id if a is not None else None
    return out


def pick_target(inp: PanelInput, comps_block: Any, rec_block: Any, cands: list[dict[str, Any]],
                held: str | None = None) -> dict[str, Any] | None:
    """The one target comp: the in-game lock ("lock:<id>", the first plan entry), else the first
    pinned comp (``lock`` says which: "game" / "pin"; a lock whose comp no source has any more falls
    back to the pin, with a ``note``), else ``held`` (the suggestion ``hold_target`` keeps, a
    candidate key), else the comps block's (else the recommend block's) first ranked comp. None when
    there is none (no comp data)."""
    by_key = {c["key"]: c for c in cands}
    plan = [str(p) for p in inp.plan]
    tries = plan[:1] if plan[:1] and plan[0].startswith(LOCK_PREFIX) else []
    tries += [p for p in plan if not p.startswith(LOCK_PREFIX)][:1]
    gone: list[str] = []
    for pid in tries:
        scope = "pin"
        if pid.startswith(LOCK_PREFIX):
            pid, scope = pid[len(LOCK_PREFIX):], "game"
        out = _pinned_target(pid, inp, cands, by_key)
        if out is not None:
            out["lock"] = scope
            if gone:
                out["note"] = "、".join(gone) + " 在 Blitz / MetaTFT / TFT Academy 里都找不到，改用置顶的阵容"
            return out
        gone.append(f"{'本局锁定' if scope == 'game' else '置顶'}的阵容 {_bare_id(pid)}")
    note = ("、".join(gone) + " 在 Blitz / MetaTFT / TFT Academy 里都找不到，改用按分数建议的阵容") if gone else None
    ranked = (comps_block or {}).get("ranked") if isinstance(comps_block, dict) else None
    key = held if held in by_key else (ranked[0]["key"] if ranked else None)
    if key is None and isinstance(rec_block, dict) and rec_block.get("comps"):
        key = rec_block["comps"][0].get("key")
    c = by_key.get(key) if key else None
    if c is None:
        return None
    out = _cand_target(c, "ranked", False)
    if note:
        out["note"] = note
    return out


def _game_of(match: dict[str, Any] | None) -> Any:
    return (match or {}).get("game_id")


def round_clock(match: dict[str, Any] | None, hud: Any) -> Any:
    """What counts as one round for ``hold_target``: the round of the newest end-of-game write (the
    board the scores read: one write per combat round, two when a player is eliminated, both of one
    round), which is the stage the HUD showed at the write, else the round the client log's count of fights
    gives it (``match.write_round``: ``last_write.round``), else that write's number (neither is known),
    else the HUD stage before the game's first write, else None."""
    last = (match or {}).get("last_write") or {}
    if last.get("stage"):
        return ("stage", str(last["stage"]))
    if last.get("round"):
        return ("stage", str(last["round"]))
    if last.get("write") is not None:
        return ("write", last["write"])
    stage = hud.get("stage") if isinstance(hud, dict) else getattr(hud, "stage", None)
    return ("stage", str(stage)) if stage else None


def player_out(match: dict[str, Any] | None) -> bool:
    """The local player is out of the game (health 0 or less in the newest write)."""
    me = (match or {}).get("me") or {}
    health = me.get("health")
    return (isinstance(health, (int, float)) and health <= 0) or me.get("alive") is False


def _same_name(name: Any) -> str:
    """A comp name for comparing: two comps with one display name (two data sources) are one comp."""
    return "".join(str(name or "").split())


def anchor_of(comp: dict[str, Any], board_star: dict[str, int]) -> tuple[str, int] | None:
    """The comp's signature champion (``comps`` "signature": the one in its name) on my board at
    ``ANCHOR_STAR`` or more, the highest star first: (unit id, star), else None."""
    best: tuple[str, int] | None = None
    for uid in comp.get("signature") or []:
        star = int(board_star.get(uid) or 0)
        if star >= ANCHOR_STAR and (best is None or star > best[1]):
            best = (uid, star)
    return best


def committed(comp: dict[str, Any], board: list[dict[str, Any]] | None, board_star: dict[str, int], lk: Any = None) -> dict[str, Any] | None:
    """What my board has sunk into ``comp``, else None: ``{by, on_board, of}``. ``by``: "board" (``comps.CLASSIFY_MIN_SHARED``
    of its units are on my board: the least a board needs to be called that comp), else "anchor" (its signature
    champion fielded at ``ANCHOR_STAR``, ``anchor_of``), else "items" (its main carry fielded with
    ``comps.ITEM_COMMIT_MIN`` completed items other than tank items on it; needs ``lk``). ``on_board`` of ``of``: its
    units on my board. Only what the screen says about a target rests on this (``target.commit``: a target with nothing
    sunk in it is shown as provisional); the choice of the target does not."""
    from .comps import CLASSIFY_MIN_SHARED, ITEM_COMMIT_MIN, main_carry

    units = [u["id"] if isinstance(u, dict) else u for u in comp.get("units") or []]
    mine = [u for u in board or [] if isinstance(u, dict) and u.get("id")]
    on = len({u["id"] for u in mine} & set(units))
    by = None
    if on >= CLASSIFY_MIN_SHARED:
        by = "board"
    elif anchor_of(comp, board_star):
        by = "anchor"
    elif lk is not None:
        carry = main_carry(comp) if comp.get("key") else None
        for u in mine:
            if carry and u["id"] == carry:
                built = [i for i in u.get("items") or [] if i and lk.item_kind(i) in ("completed", "radiant") and not lk.tank_item(i)]
                if len(built) >= ITEM_COMMIT_MIN:
                    by = "items"
    return {"by": by, "on_board": on, "of": len(units)} if by else None


def commit_view(comp: dict[str, Any], board: list[dict[str, Any]] | None, board_star: dict[str, int], lk: Any = None) -> dict[str, Any]:
    """``committed`` for the target block: ``{held, by, on_board, of}`` (``held`` False: nothing of mine is sunk in it)."""
    hit = committed(comp, board, board_star, lk)
    if hit is not None:
        return {"held": True, **hit}
    units = {u["id"] if isinstance(u, dict) else u for u in comp.get("units") or []}
    return {"held": False, "by": None, "on_board": len({u.get("id") for u in board or [] if isinstance(u, dict)} & units), "of": len(units)}


# The tier first (Ray: "绝对是优先玩S级阵容的 ... 如果不是特别胡，或者海克斯定死了要玩什么"). Early (``comps.UNITS_COUNT_FROM``:
# while the board is what the shop gave) the value is a rank: a comp an exception holds for (``comps.fixed_reasons``) first,
# then the better tier, then the score - EARLY_FIXED and EARLY_TIER_STEP are not weights, only larger than any early score
# (well under 2). From it a tier step is worth the switch margin: the tier decides between comps that fit alike and never
# moves a built board to a comp it shares a unit with. The tier: the comp's own by statistics (``comps`` candidates:
# Blitz's, a MetaTFT comp's from its average place); none: as a B.
EARLY_TIER_STEP = 10.0
EARLY_FIXED = 100.0
TIER_RANK = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}
TIER_UNKNOWN = 2


def tier_rank(comp: dict[str, Any]) -> int:
    return TIER_RANK.get(str(comp.get("tier") or ""), TIER_UNKNOWN)


def is_early(scored: list[dict[str, Any]]) -> bool:
    """Before ``comps.UNITS_COUNT_FROM`` (each scored entry says, ``comps.score_comp``)."""
    return any(x.get("early") for x in scored)


def _values(scored: list[dict[str, Any]], board_star: dict[str, int], margin: float) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """Per candidate key the score plus ``margin`` when the comp is anchored on my board, plus its tier (early: tier
    first, an exception before it - EARLY_TIER_STEP / EARLY_FIXED; from 3-1 a ``margin`` a tier step), and the scored
    entries in that order (ties keep the score order)."""
    early = is_early(scored)
    worst = max(TIER_RANK.values())

    def value(x: dict[str, Any]) -> float:
        v = x["score"] + (margin if anchor_of(x["comp"], board_star) else 0.0)
        steps = worst - tier_rank(x["comp"])
        if early:
            return v + EARLY_TIER_STEP * steps + (EARLY_FIXED if x.get("fixed") else 0.0)
        return v + margin * steps

    vals = {x["comp"]["key"]: round(value(x), 3) for x in scored}
    order = [x for _, x in sorted(enumerate(scored), key=lambda ix: (-vals[ix[1]["comp"]["key"]], ix[0]))]
    return vals, order


def in_play(order: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The scored comps that share a unit with me (``coverage`` > 0: on my board, or maybe on the bench -
    ``Holdings.maybe``: on it the round before or bought since), in ``order``; all of them while none does, and every
    one before ``comps.UNITS_COUNT_FROM``: then the tier comes first (``_values``) and one or two cheap units are on every
    early board (2026-11-30's game had 主宰 · 奥拉夫 as the only comp in play, so the target, from 1-2 on 奥拉夫 alone). A
    comp MetaTFT clusters on an augment I have not picked
    (``comps.score_all`` ``needs``: 7 of its comps of 2026-11-27 are boards of players who took a hero augment) is left out
    either way: only that augment's taker plays it. A comp with none of my units is never suggested, as the
    target or an alternative, while one with some is: its score is only its strength (a 1-3 board of two units
    otherwise kept such a comp as the target into stage 3, with its augment advice).

    A comp out of my items' reach (``comps.item_reach``, from ITEM_RAMP[0] on) stays in: its item term is 0 already
    (``comps.item_match``), which is how my items count against it. Leaving it out as well switched the target in
    the round it fell out of reach, to whatever led then: a recorded game of 2026-11-26 (G4) gave up at 4-2 a target
    0.404 ahead of the next comp for one with 1 of its 8 units on my board."""
    def counts(x: dict[str, Any]) -> bool:
        cov = (x.get("breakdown") or {}).get("coverage") or {}
        c = cov.get("value")
        return isinstance(c, (int, float)) and c > 0 and not cov.get("gated")

    playable = playable_now(order)
    if is_early(order):  # the tier first (``_values``): every comp is a choice until the board is built
        return playable or order
    return [x for x in playable if counts(x)] or playable or order


def playable_now(order: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The comps of ``order`` I can play: not clustered on an augment I have not picked (``needs``), and - while any is
    left - built on the trait a picked trait augment asks for (``off_trait`` empty: Ray 2026-11-30, 专属强化只可能玩对应
    阵容 - 巨星能量 picked, only K/DA's vertical comps, not the best tier of the others)."""
    mine = [x for x in order if not x.get("needs")]  # a comp clustered on an augment I have not picked: not mine to play
    return [x for x in mine if not x.get("off_trait")] or mine


def rivals(order: list[dict[str, Any]], key: Any, name: Any, family: Any = None) -> list[dict[str, Any]]:
    """The comps other than the target (candidate key ``key``, display name ``name``, ``family``: its comp,
    ``comps.same_comps``), best value first (``order`` from ``_values``): one per family (the best variant), none of
    the target's own (the target is its comp: Ray 2026-11-30, 一样的阵容只保留一个), and a comp with the target's name
    is the target (another source's copy).

    The one list the hold compares with, the line about the target names and the alternatives show: the
    challenger the hold reacts to is always its first entry, listed with a lock button."""
    names = {_same_name(name)} if name else set()
    if family is None:
        family = next((x["comp"].get("family") for x in order if x["comp"]["key"] == key), None)
    families: set[Any] = {family or key}
    out = []
    for x in order:
        c = x["comp"]
        n, fam = _same_name(c.get("name")), c.get("family") or c["key"]
        if c["key"] == key or n in names or fam in families:
            continue
        names.add(n)
        families.add(fam)
        out.append(x)
    return out


def _versus(key: Any, value: float | None, riv: list[dict[str, Any]], vals: dict[str, float], order: list[dict[str, Any]],
            margin: float) -> dict[str, Any]:
    """gap (the target's value minus the first rival's; < 0 behind it), narrow, and that rival as
    ``challenger`` when it is ahead (also on equal values when it ranks first: a tie-break)."""
    top = riv[0]["comp"] if riv else None
    gap = round(value - vals[top["key"]], 3) if top is not None and value is not None else None
    out: dict[str, Any] = {"gap": gap, "narrow": gap is not None and gap < margin, "challenger": None}
    pos = {x["comp"]["key"]: i for i, x in enumerate(order)}
    if gap is not None and (gap < 0 or (gap == 0 and pos.get(top["key"], 0) < pos.get(key, -1))):  # type: ignore[index]
        out["challenger"] = {"key": top["key"], "name": top["name"], "gap": round(-gap, 3), "rounds": 0}  # type: ignore[index]
    return out


def above(play: list[dict[str, Any]], key: Any, name: Any, vals: dict[str, float], margin: float, family: Any = None) -> list[str]:
    """The comps of ``play`` (in its order: best value first) a ``margin`` above comp ``key`` (display name
    ``name``), every one of them (no ``rivals`` thinning) but its own comp's: a comp of its ``family`` or with its
    name is it (``hold_target`` moves to the family's best variant instead)."""
    n = _same_name(name)
    fam = family or key
    return [x["comp"]["key"] for x in play if x["comp"]["key"] != key and _same_name(x["comp"].get("name")) != n
            and (x["comp"].get("family") or x["comp"]["key"]) != fam and round(vals[x["comp"]["key"]] - vals[key], 3) >= margin]


def promise_note(hand: dict[str, Any] | None, cands: list[dict[str, Any]], setdata: Any) -> str | None:
    """When a picked augment makes a unit 3-star for certain and no comp has it as its main carry (augplay.comps_with_unit):
    what to do with it (the hc-augplay agent, 2026-11-30): 「三星凯隐不在任何阵容的主C位 → 前中期凯隐三星当主C，按心之钢 /
    舞者找后期阵容」; None otherwise (or when it cannot be told)."""
    try:
        from .augplay import comps_with_unit

        for p in (hand or {}).get("augment_units") or []:
            if not (p.get("certain") and int(p.get("star_final") or 0) >= 3 and p.get("unit")):
                continue
            if any(r.get("role") == "main_carry" for r in comps_with_unit(p["unit"], cands, setdata)):
                return None
            champ = next((c for c in setdata.champions if c.id == p["unit"]), None)
            names = {t.id: t.name("zh_cn") for t in setdata.traits}
            traits = " / ".join(names.get(t, t) for t in (champ.traits if champ else []) if names.get(t))
            who = p.get("name") or p["unit"]
            return f"三星{who}不在任何阵容的主C位 → 前中期{who}三星当主C" + (f"，按{traits}找后期阵容" if traits else "")
    except Exception:  # a note, not advice: none rather than a failed block
        return None
    return None


def _augment_fix(x: dict[str, Any]) -> bool:
    """A scored comp fixed by a picked augment (``comps.fixed_reasons`` kind "augment": 海克斯定死)."""
    return any(isinstance(f, dict) and f.get("kind") == "augment" for f in x.get("fixed") or [])


def best_variant(key: Any, order: list[dict[str, Any]], play: list[dict[str, Any]], by_key: dict[str, dict[str, Any]]) -> Any:
    """The variant of comp ``key``'s comp (its family) that fits my board best now: the first of the family in
    ``play``, else in ``order`` (best value first); ``key`` when it has none other."""
    comp = (by_key.get(key) or {}).get("comp") or {}
    fam = comp.get("family") or key
    return next((x["comp"]["key"] for pool in (play, order) for x in pool if (x["comp"].get("family") or x["comp"]["key"]) == fam), key)


def _take_over(game: Any, key: str, clock: Any, old: dict[str, Any], why: str, play: list[dict[str, Any]],
               vals: dict[str, float], by_key: dict[str, dict[str, Any]], margin: float) -> TargetHold:
    """The hold of comp ``key`` replacing comp ``old`` at round ``clock``: this round's comparison is its first judged
    round (the comps a margin above it now have one round each)."""
    from .comps import main_carry

    new = by_key[key]["comp"]
    now = above(play, key, new["name"], vals, margin, new.get("family"))
    carry = main_carry(new)
    return TargetHold(game=game, key=key, since=clock, previous=old["name"], why=why,
                      kind="variant" if carry and carry == main_carry(old) else "direction",
                      beaten=[clock] if now else [], ahead={k: 1 for k in now}, challenger=now[0] if now else None, judged=clock)


def hold_target(
    hold: TargetHold,
    scored: list[dict[str, Any]],
    board_star: dict[str, int],
    game: Any,
    clock: Any,
    margin: float,
    rounds: int,
    out: bool = False,
) -> tuple[TargetHold, dict[str, Any] | None]:
    """One build's step of the suggested target: (the new hold, the lead) - pure.

    Each comp's value is its score (``comps.score_all``), plus ``margin`` when its signature
    champion is on my board at 2 stars or more: a fielded 2-star carry is the board saying which
    variant I play (大触打击乐 · 德莱文 with Draven 2-star, not 大触打击乐 · 悠米 without Yuumi). Only comps
    ``in_play`` (sharing a unit with me while any does) are picked, challenge or show; a held comp out of it gives
    way at its round's judgement to the first of its ``rivals``. The held comp is judged once per round, at the
    round's first build (``round_clock``; later builds of the round - purchases, ticks, a second write when a player
    is eliminated - do not count): every comp in play a ``margin`` above it (``above``: variants of its own family
    too, switching changes the carry and the items; a comp with its name is itself) has its own count of
    consecutive judged rounds it was (``TargetHold.ahead``). The first of them, best value first, with ``rounds``
    such rounds takes over - so the comp switched to has led the target in each of those rounds itself, a target
    one round behind never switches while ``rounds`` is 2 or more, and no comp stays a margin above the target for
    ``rounds`` judged rounds without taking over. Handing over to the round's leader instead switched to a comp
    that had led for one round (7 of 19 switches for trailing in four recorded games of 2026-11-26); counting one
    rival at a time held a target the rounds' leaders all beat (G1 2-3 to 2-7: four different leaders, the target
    ranked 41st at 2-6), which counting every comp above it does not. No held comp yet, a new game, or a held comp
    gone from the data: the best comp. ``out`` (the local player is out of the game): the held comp stays.

    The lead, from this build's values: ``{state: leading|kept|challenged, gap (value minus the
    first rival's; < 0 behind it), narrow (gap < margin), challenger {key, name, gap, rounds, carry,
    carry_name} when that rival is ahead, margin, rounds, trailed (the consecutive judged rounds some comp was a
    margin above the target), heirs (the comps in play that take over at the next judged round if they are a margin
    above it then: those with ``rounds`` - 1 such rounds, best value first; None while ``rounds`` is 1, when any comp
    would), since (the round it was chosen in), previous (the name of the comp it replaced), why
    (``TargetHold.why``), kind (``TargetHold.kind``), changed ({from, why, kind} in the round it took over, else
    None), frozen (out)}``; "kept": the rival is ahead by less than the
    margin, "challenged": by the margin, with ``challenger.rounds``: the judged rounds in a row that rival was."""
    if not scored:
        return hold, None
    vals, order = _values(scored, board_star, margin)
    play = in_play(order)
    playing = {x["comp"]["key"] for x in play}
    by_key = {x["comp"]["key"]: x for x in scored}
    fixed = next((x for x in play if _augment_fix(x)), None)
    if game != hold.game or hold.key not in vals:
        hold = TargetHold(game=game, key=play[0]["comp"]["key"], since=clock, judged=clock)
    elif (not out and fixed is not None and not _augment_fix(by_key[hold.key])
          and (fixed["comp"].get("family") or fixed["comp"]["key"]) != (by_key[hold.key]["comp"].get("family") or hold.key)):
        # a picked augment fixes a comp the held one is not (海克斯定死: its hero, its trait as the main one, a certain
        # 3-star it carries; comps.fixed_reasons): at once, no rounds to wait - a pick does not go away (the hc-augplay
        # agent, 2026-11-30: 三星一确定就立刻转向; a trait's own augment the same)
        hold = _take_over(game, fixed["comp"]["key"], clock, by_key[hold.key]["comp"], "augment", play, vals, by_key, margin)
    elif not out and clock is not None and clock != hold.judged:  # the round's first build: its one judgement
        # one comp, its variant my board fits best now (comps.same_comps): not a switch, the hold goes on
        hold = replace(hold, key=best_variant(hold.key, order, play, by_key))
        held = by_key[hold.key]["comp"]
        riv = rivals(play, hold.key, held["name"], held.get("family"))
        top = riv[0]["comp"]["key"] if riv else None
        if top is not None and hold.key not in playing:  # no unit of mine while others have some: nothing to hold
            hold = _take_over(game, top, clock, held, "no_units", play, vals, by_key, margin)
        else:
            now = above(play, hold.key, held["name"], vals, margin, held.get("family"))
            ahead = {k: hold.ahead.get(k, 0) + 1 for k in now}
            heir = next((k for k in now if ahead[k] >= rounds), None)
            if heir is not None:
                hold = _take_over(game, heir, clock, held, "beaten", play, vals, by_key, margin)
            else:
                hold = replace(hold, beaten=hold.beaten + [clock] if now else [], ahead=ahead, challenger=now[0] if now else None,
                               judged=clock)
    held = by_key[hold.key]["comp"]
    vs = _versus(hold.key, vals[hold.key], rivals(play, hold.key, held["name"], held.get("family")), vals, play, margin)
    ch = vs["challenger"]
    state = "leading" if ch is None else ("challenged" if ch["gap"] >= margin else "kept")
    if ch is not None:
        from .comps import main_carry

        ch_comp = by_key[ch["key"]]["comp"]
        ch["rounds"] = hold.ahead.get(ch["key"], 0)
        ch["carry"] = main_carry(ch_comp)
    # the round it took over in: the switch is said on the screen in that round (``view.status``)
    changed = ({"from": hold.previous, "why": hold.why, "kind": hold.kind}
               if hold.previous and clock is not None and hold.since == clock else None)
    # who takes over next round if still a margin above: the line names its first alternative as the one only when it
    # is the only one (several led together: a recorded game of 2026-11-26, G1, named one at 3-5 and changed to the
    # other at 3-6)
    heirs = [x["comp"]["key"] for x in play if hold.ahead.get(x["comp"]["key"], 0) >= rounds - 1] if rounds > 1 else None
    lead: dict[str, Any] = {"state": state, **vs, "margin": margin, "rounds": rounds, "trailed": len(hold.beaten), "heirs": heirs,
                            "since": list(hold.since) if isinstance(hold.since, tuple) else hold.since,
                            "previous": hold.previous, "why": hold.why, "kind": hold.kind, "changed": changed, "frozen": bool(out)}
    return hold, lead


def keeps_board(target: dict[str, Any] | None, fielding: Any, scored: list[dict[str, Any]]) -> bool:
    """The fielding block's swaps (``comps.fielding``: up / down, aimed at the target) would take a unit of the comp
    the line about the target says fits better off my board: the target is provisional (``target.commit``: nothing
    of my board sunk in it) and neither locked nor pinned, its first alternative is a margin above it (the line says
    「Y」现在更合) and one of the units fielding takes down is Y's. A recorded game of 2026-11-26 (G4) at 5-3, 5 health:
    上场 said to take two of the 6 units of the first alternative (2-star signature champion) off the board for a
    target with none of its 9 there (4 builds of four recorded games had such a swap)."""
    if not isinstance(target, dict) or target.get("pinned") or not isinstance(fielding, dict) or not fielding.get("down"):
        return False
    commit = target.get("commit") if isinstance(target.get("commit"), dict) else {}
    lead = target.get("lead") if isinstance(target.get("lead"), dict) else {}
    alts = [a for a in target.get("alternatives") or [] if isinstance(a, dict) and a.get("key")]
    gap, margin = lead.get("gap"), lead.get("margin")
    if commit.get("held") is not False or not alts or not isinstance(gap, (int, float)) or not isinstance(margin, (int, float)) or -gap < margin:
        return False
    first = next((x["comp"] for x in scored if x["comp"]["key"] == alts[0]["key"]), None)
    theirs = {u["id"] if isinstance(u, dict) else u for u in (first or {}).get("units") or []}
    return any(isinstance(d, dict) and d.get("id") in theirs for d in fielding["down"])


def board_as_is(fielding: dict[str, Any]) -> dict[str, Any]:
    """``comps.fielding`` without its swaps (``keeps_board``): my board as it is, nothing up or down; ``kept``: True."""
    board = [x for x in fielding.get("field") or [] if isinstance(x, dict) and x.get("from") == "board"] + list(fielding.get("down") or [])
    return dict(fielding, field=board, bench=[], up=[], down=[], kept=True)


def _anchor_view(anchor: tuple[str, int] | None, lk: Any) -> dict[str, Any] | None:
    if not anchor:
        return None
    return {"id": anchor[0], "name": lk.unit_name(anchor[0]) if lk is not None else anchor[0], "star": anchor[1]}


def faces(comp: dict[str, Any], n: int = ALT_FACES) -> list[str]:
    """Up to ``n`` champion ids that stand for a comp next to its name: the signature champions (in
    its name), then its carries."""
    return list(dict.fromkeys(list(comp.get("signature") or []) + list(comp.get("carries") or [])))[:n]


def hand_terms(x: dict[str, Any] | None) -> dict[str, Any] | None:
    """The hand's score terms of one scored comp for display: ``{augments|emblems|carry: {points,
    reasons}}``, None when it was scored without a hand."""
    bd = (x or {}).get("breakdown") or {}
    if not any(k in bd for k in HAND_TERMS):
        return None
    out = {k: {"points": bd[k].get("points"), "reasons": list(bd[k].get("reasons") or [])} for k in HAND_TERMS if k in bd}
    # the augments / emblems the score counts, by name (the line about the target says what the suggestion uses)
    if "augments" in out:
        out["augments"]["names"] = [r["name"] for r in bd["augments"].get("augments") or [] if r.get("points")]
    if "emblems" in out:
        out["emblems"]["names"] = [r["name"] for r in bd["emblems"].get("emblems") or [] if r.get("points")]
    return out


GEAR_KEYS = ("carry", "carry_name", "matched", "held", "commit_sum", "reach", "shared", "late", "missing", "components")


def gear_of(x: dict[str, Any] | None, lk: Any) -> dict[str, Any] | None:
    """One scored comp's own item term (``comps.item_match`` and ``item_reach``, the one its score counts) for the
    page: ``{carry, carry_name, carry_cost, matched, held, commit_sum, reach, shared, late, missing, components,
    assigned (each with its holder's ``to_cost``)}``; None without one."""
    it = ((x or {}).get("breakdown") or {}).get("items")
    if not isinstance(it, dict):
        return None
    cost = (lambda u: lk.cost(u)) if lk is not None else (lambda u: None)
    out = {k: it.get(k) for k in GEAR_KEYS}
    out["carry_cost"] = cost(it["carry"]) if it.get("carry") else None
    out["assigned"] = [dict(a, to_cost=cost(a["to_unit"])) for a in it.get("assigned") or [] if isinstance(a, dict) and a.get("to_unit")]
    return out


def items_better(alt: dict[str, Any] | None, target: dict[str, Any] | None) -> bool:
    """My items suit the alternative better than the target (``gear_of`` each): it is in their reach and is credited
    with ``comps.ITEM_MATCH_STEP`` more of my completed items other than tank items (``commit_sum``; a target out of
    their reach counts 0)."""
    from .comps import ITEM_MATCH_STEP

    if not alt or alt.get("reach") is False:
        return False
    mine = float((target or {}).get("commit_sum") or 0.0) if (target or {}).get("reach") is not False else 0.0
    return float(alt.get("commit_sum") or 0.0) - mine >= ITEM_MATCH_STEP - 1e-9


REASONS_SHOWN = 4   # a comp's 推荐理由 on the in-game pick (view.choice), its biggest score terms first (decorative)
WARNINGS_SHOWN = 2  # and the terms that cost it most, as 提醒 (decorative)
_ITEMS_WHY = re.compile(r"装备合 (\d+)/(\d+)")


def core_need_text(core: dict[str, Any] | None) -> str | None:
    """The main carry's core item missing (``comps.core_item_term`` with points < 0), in words: 缺核心装：X（需要 A和B）
    / （有 A，还差 B）; None when it is held, craftable or there is none. No "+": a wrapped line starting "+ B" read as
    one of the pick's ＋ reasons."""
    if not core or float(core.get("points") or 0.0) >= 0 or not core.get("name"):
        return None
    have, need = core.get("have") or [], core.get("need") or []
    how = f"（有 {'、'.join(have)}，还差 {'、'.join(need)}）" if have and need else f"（需要 {'和'.join(need)}）" if need else ""
    return f"缺核心装：{core['name']}{how}"


def pick_reasons(x: dict[str, Any] | None) -> dict[str, list[dict[str, str]]]:
    """Why one scored comp is worth picking, in words, from its own score terms (``comps.score_comp`` breakdown) - no
    number of the score itself: ``{good: [{key, text}], bad: [{key, text}], info: [{key, text}]}``, good and bad the
    terms that added (took) most first. good: 场上已有 (coverage, with stars), 装备适配 (the items term, as the
    alternatives' 装备合 a/b), 强度 (the comp's average place), 海克斯适配 / 纹章适配 (the hand's terms, by name); bad: the
    main carry's core item missing (缺核心装), N 人在争, the main carry not in hand, an emblem the comp cannot use; info: my
    units it has that do not count yet (fewer than ``comps.CLASSIFY_MIN_SHARED``: an early board is not a comp on one or
    two cheap units). A term of no points says nothing."""
    from .comps import CLASSIFY_MIN_SHARED

    bd = (x or {}).get("breakdown") or {}
    pts = lambda k: float(((bd.get(k) or {}).get("points")) or 0.0)  # noqa: E731
    good: list[tuple[float, str, str]] = []
    bad: list[tuple[float, str, str]] = []
    info: list[dict[str, str]] = []
    cov = bd.get("coverage") or {}
    if cov.get("gated") and cov.get("owned"):
        on = [str(o.get("name")) for o in cov["owned"] if isinstance(o, dict) and o.get("where") != "ledger"]
        maybe = [str(o.get("name")) for o in cov["owned"] if isinstance(o, dict) and o.get("where") == "ledger"]
        has = (f"场上只有它的 {'、'.join(on[:3])}（{len(on)} 个）" if on else "场上没有它的棋子") + (
            f"，{'、'.join(maybe[:2])} 可能在备战席（算半个）" if maybe else "")
        info.append({"key": "coverage", "text": f"{has}：不到 {CLASSIFY_MIN_SHARED} 个，前期不按棋子定"})
    need = core_need_text(bd.get("core_item"))
    if need:
        bad.append((pts("core_item"), "core_item", need))
    # what ranks a comp, in that order (``_values``): an exception (特别胡 / 海克斯定死), its tier (S said as a reason), then the terms
    for f in (x or {}).get("fixed") or []:
        good.append((EARLY_FIXED, "fixed", f["text"]))
    if ((x or {}).get("comp") or {}).get("tier") == "S":
        good.append((EARLY_TIER_STEP, "tier", "S 级（按统计）"))
    owned = [o for o in (bd.get("coverage") or {}).get("owned") or [] if isinstance(o, dict) and o.get("where") in ("board", "augment")]
    if pts("coverage") > 0 and owned:
        names = [str(o.get("name")) for o in owned]
        starred = [f"{u.get('name')} {u.get('star')}★" for u in (bd.get("stars") or {}).get("units") or [] if isinstance(u, dict)]
        text = "场上已有 " + "、".join(names[:3]) + (f" 等 {len(names)} 个" if len(names) > 3 else "") + (f"（{'、'.join(starred[:2])}）" if starred else "")
        good.append((pts("coverage") + pts("stars"), "coverage", text))
    m = _ITEMS_WHY.search(str((x or {}).get("why") or ""))
    if pts("items") > 0:
        good.append((pts("items"), "items", f"装备适配：你的 {m.group(2)} 件成装它用得上 {m.group(1)} 件" if m and int(m.group(1)) > 0
                     else "装备适配：你手里的装备它用得上"))
    avg = (bd.get("strength") or {}).get("avg_place")
    if pts("strength") > 0 and isinstance(avg, (int, float)):  # no data source, no game count, no 2-decimal number (the
        good.append((pts("strength"), "strength", f"强度：均名 {avg:.1f}"))  # view's texts carry none: test_view)
    augs = [str(r.get("name")) for r in (bd.get("augments") or {}).get("augments") or [] if isinstance(r, dict) and (r.get("points") or 0) > 0]
    if pts("augments") > 0 and augs:
        good.append((pts("augments"), "augments", "海克斯适配：" + "、".join(f"「{n}」" for n in augs[:2])))
    rows = [r for r in (bd.get("emblems") or {}).get("emblems") or [] if isinstance(r, dict)]
    em_good = [str(r.get("name")) for r in rows if (r.get("points") or 0) > 0]
    if pts("emblems") > 0 and em_good:
        good.append((pts("emblems"), "emblems", "纹章适配：" + "、".join(em_good[:2])))
    em_bad = [str(r.get("name")) for r in rows if (r.get("points") or 0) < 0]
    if pts("emblems") < 0 and em_bad:
        bad.append((pts("emblems"), "emblems", "用不上你的 " + "、".join(em_bad[:2])))
    enc = bd.get("encounter") or {}
    if pts("encounter") > 0 and enc.get("name"):  # Ray 2026-11-30: 推荐理由里写「用得上城邦送的 X」
        good.append((pts("encounter"), "encounter", f"用得上城邦送的 {enc['name']}" + (f"（{enc['until']} 起能上场）" if enc.get("until") else "")))
    co = bd.get("collab") or {}
    if pts("collab") > 0 and co.get("units"):  # this game's 合奏 group (collab.py)
        good.append((pts("collab"), "collab", f"合奏：有这局合奏组的 {co['count']} 个弈子（{'、'.join(u['name'] for u in co['units'][:5])}）"))
    players = [p for p in (bd.get("contested") or {}).get("players") or [] if isinstance(p, dict)]
    if pts("contested") < 0 and players:
        bad.append((pts("contested"), "contested", f"{len(players)} 个对手在拿它的棋子"))
    carry = bd.get("carry") or {}
    if pts("carry") < 0 and carry.get("carry_name"):
        bad.append((pts("carry"), "carry", f"主C {carry['carry_name']} 还不在手"))
    good.sort(key=lambda g: -g[0])
    bad.sort(key=lambda b: (b[1] != "core_item", b[0]))  # the core item first: the pick's own reason to wait
    return {"good": [{"key": k, "text": t} for _, k, t in good[:REASONS_SHOWN]],
            "bad": [{"key": k, "text": t} for _, k, t in bad[:WARNINGS_SHOWN]], "info": info}


def tier_view(comp: dict[str, Any] | None, sheets: Any, lk: Any) -> dict[str, Any] | None:
    """A comp's tier as the page says it: ``{tier (the one the ranking uses: by statistics), source ("blitz" | "metatft_avg"),
    expert (TFT Academy's letter of the guide sharing most of its units, ``compcard._academy_link``; None without one)}``.
    The two often disagree (Blitz vs Academy on 2026-11-30: 13 of 43 linked comps alike): the ranking keeps the statistic
    one (this patch's games, every comp has one, the 阵容表's letter); the expert's is shown beside it."""
    if not comp:
        return None
    expert = None
    if sheets is not None and getattr(sheets, "comps", None):
        from .compcard import _academy_link

        a, _ = _academy_link({u["id"] for u in comp.get("units") or [] if isinstance(u, dict) and u.get("id")}, sheets)
        expert = a.tier if a is not None and a.tier in TIER_RANK else None
    return {"tier": comp.get("tier"), "source": comp.get("tier_source"), "expert": expert}


_TERM_WORDS = {"coverage": "场上已有的它的棋子更多", "stars": "它的棋子星级更高", "items": "装备更合", "augments": "海克斯更合",
               "emblems": "纹章更合", "core_item": "核心装已有或能合", "strength": "均名更好", "contested": "争它的人更少",
               "carry": "主C 已在手", "anchor": "招牌棋子已 2★", "encounter": "用得上城邦送的弈子",
               "collab": "这局的合奏弈子更多"}


def over_tier(mine: dict[str, Any], pool: list[dict[str, Any]], vals: dict[str, float], board_star: dict[str, int],
              lk: Any) -> dict[str, Any] | None:
    """Why the target ranks above a comp of a better tier (Ray: S first unless 特别胡 or an augment fixes the comp):
    ``{than (that comp's name), tier, text}`` against the best-valued comp of the best tier in ``pool`` better than the
    target's; None when no better tier is in it. Early that is an exception (``comps.fixed_reasons``); from 3-1 the
    terms it scores higher on, most first (``_TERM_WORDS``)."""
    mt = tier_rank(mine["comp"])
    better = [x for x in pool if tier_rank(x["comp"]) < mt and x["comp"]["key"] != mine["comp"]["key"]]
    if not better:
        return None
    top = min(better, key=lambda x: (tier_rank(x["comp"]), -vals.get(x["comp"]["key"], 0.0)))
    if mine.get("fixed"):
        text = "；".join(f["text"] for f in mine["fixed"])
    else:
        def terms(x: dict[str, Any]) -> dict[str, float]:
            out = {k: float(v.get("points") or 0.0) for k, v in (x.get("breakdown") or {}).items() if isinstance(v, dict)}
            out["anchor"] = 1.0 if anchor_of(x["comp"], board_star) else 0.0
            return out

        a, b = terms(mine), terms(top)
        ahead = sorted(((a.get(k, 0.0) - b.get(k, 0.0), k) for k in set(a) | set(b)), reverse=True)
        text = "、".join([_TERM_WORDS[k] for d, k in ahead if d > 0 and k in _TERM_WORDS][:2]) or "合手程度相近，按分数"
    return {"than": top["comp"]["name"], "tier": top["comp"].get("tier"), "text": text}


def _alt_view(x: dict[str, Any], value: float, target_value: float | None, board_star: dict[str, int], lk: Any,
              target: dict[str, Any] | None = None, board: list[dict[str, Any]] | None = None, sheets: Any = None) -> dict[str, Any]:
    """One alternative for the page: who it is, its gap to the target, why, and what it asks of my board and items
    (``carry`` / ``same_carry`` as the target's, ``on_board`` of ``of`` of its units, ``items``: ``gear_of``,
    ``items_better``); ``target``: the target's scored entry."""
    from .comps import main_carry

    c = x["comp"]
    carry = main_carry(c)
    units = [u["id"] for u in c.get("units") or []]
    mine = {u.get("id") for u in board or [] if isinstance(u, dict)}
    gear = gear_of(x, lk)
    return {
        "key": c["key"], "id": c["id"], "name": c["name"], "source": c.get("source"), "score": x["score"],
        "gap": round(value - target_value, 3) if target_value is not None else None, "why": x.get("why"),
        "anchor": _anchor_view(anchor_of(c, board_star), lk), "levelling": c.get("levelling"), "avg_place": c.get("avg_place"),
        "games": c.get("games"), "place_source": c.get("place_source"), "faces": faces(c), "hand": hand_terms(x),
        "carry": carry, "carry_name": (lk.unit_name(carry) if lk is not None else carry) if carry else None,
        "same_carry": bool(carry) and target is not None and carry == main_carry(target["comp"]),
        "on_board": len(mine & set(units)), "of": len(units), "items": gear,
        "items_better": items_better(gear, gear_of(target, lk)) if target is not None else False,
        "fast9": is_fast9(c), "reasons": pick_reasons(x), "tier": tier_view(c, sheets, lk), "fixed": list(x.get("fixed") or []),
    }


def is_fast9(comp: dict[str, Any] | None) -> bool:
    """A comp of the fast-9 line by its levelling, as the fast-9 hint picks its comps: Blitz's strategy type
    (``econ.FAST9_TYPES``), which ``comps.candidates`` writes in its wording (``comps.LEVELLING_NAMES``: 速 9, 速 10),
    or MetaTFT's label (``econ.FAST9_LABELS``). Reading the type alone, every Blitz comp of the line was taken for
    another (84 builds of four recorded games of 2026-11-26 had one as the target or an alternative, none was marked)."""
    import re

    from .comps import LEVELLING_NAMES
    from .econ import FAST9_LABELS, FAST9_TYPES

    lv = str((comp or {}).get("levelling") or "")
    return (lv in FAST9_TYPES or lv in {LEVELLING_NAMES.get(t) for t in FAST9_TYPES}
            or re.sub(r"\s+", " ", lv.strip().lower()) in FAST9_LABELS)


def _unit_rows(ids: list[str], comps: list[dict[str, Any]], lk: Any) -> list[dict[str, Any]]:
    """Up to ``ALT_FACES`` of ``ids`` as ``{id, name}``: core first (in any of ``comps``), cheap first."""
    core = {u["id"] for c in comps for u in c.get("units") or [] if isinstance(u, dict) and u.get("core")}
    cost = (lambda u: lk.cost(u) or 9) if lk is not None else (lambda u: 9)
    name = (lambda u: lk.unit_name(u)) if lk is not None else (lambda u: u)
    order = sorted(dict.fromkeys(ids), key=lambda u: (u not in core, cost(u), name(u)))
    return [{"id": u, "name": name(u)} for u in order[:ALT_FACES]]


def versus_view(target: dict[str, Any], rival: dict[str, Any], held: Any, lk: Any) -> dict[str, Any]:
    """What the target and ``rival`` (two candidates) ask of my units, for the one line about the target:
    ``{key, name, same_carry, carry, carry_name, both_have, both_need, only_target, only_rival}`` (``comps.main_carry``;
    the lists: ``{id, name}``, up to ``ALT_FACES`` each, core first, cheap first; "have": ``Holdings.in_hand``)."""
    from .comps import main_carry

    tc, rc = main_carry(target), main_carry(rival)
    t_ids = [u["id"] for u in target.get("units") or []]
    r_ids = [u["id"] for u in rival.get("units") or []]
    have = (lambda u: bool(held.in_hand(u))) if held is not None and hasattr(held, "in_hand") else (lambda u: False)
    both = [u for u in t_ids if u in r_ids]
    pair = [target, rival]
    return {"key": rival.get("key"), "name": rival.get("name"), "same_carry": bool(tc) and tc == rc, "carry": rc,
            "carry_name": (lk.unit_name(rc) if lk is not None else rc) if rc else None,
            "both_have": _unit_rows([u for u in both if have(u)], pair, lk),
            "both_need": _unit_rows([u for u in both if not have(u)], pair, lk),
            "only_target": _unit_rows([u for u in t_ids if u not in r_ids and not have(u)], pair, lk),
            "only_rival": _unit_rows([u for u in r_ids if u not in t_ids and not have(u)], pair, lk)}


def target_view(t: dict[str, Any], scored: list[dict[str, Any]], board_star: dict[str, int], lk: Any,
                lead: dict[str, Any] | None, margin: float, board: list[dict[str, Any]] | None = None,
                held: Any = None, sheets: Any = None) -> dict[str, Any]:
    """Adds to the target block (in place): its ``score``, ``anchor`` (signature champion fielded at
    2 stars+), ``commit`` (``commit_view`` on ``board``, my units in the newest write), ``alternatives`` (the first
    ``ALTERNATIVES`` of its ``rivals``; ``gap`` = their value minus the target's) and ``lead``, whose gap, challenger
    and ``versus`` (``versus_view`` with the first alternative, ``held`` my holdings) are taken from the same list:
    the line about the target (``view.status``), the chips and the lock buttons name the same comps. A locked target
    gets ``lead.state`` "locked" (the first rival as ``challenger`` when ahead)."""
    vals, order = _values(scored, board_star, margin)
    mine = next((x for x in scored if x["comp"]["key"] == t.get("key")), None)
    tv = vals.get(t.get("key"))
    t["score"] = mine["score"] if mine else None
    t["why"] = mine.get("why") if mine else None
    t["hand"] = hand_terms(mine)
    t["anchor"] = _anchor_view(anchor_of(mine["comp"], board_star), lk) if mine else None
    t["commit"] = commit_view(mine["comp"] if mine else {"units": list(t.get("units") or [])}, board, board_star, lk)
    t["gear"] = gear_of(mine, lk)  # its item term: the card's 装备 section draws it, as the score counted it
    from .comps import main_carry

    tc = main_carry(mine["comp"]) if mine else None  # as each alternative's (the strip's pick of three names them by it)
    t["carry"], t["carry_name"] = tc, ((lk.unit_name(tc) if lk is not None else tc) if tc else None)
    t["fast9"] = is_fast9(mine["comp"]) if mine else False
    t["reasons"] = pick_reasons(mine)
    t["core_need"] = core_need_text(((mine or {}).get("breakdown") or {}).get("core_item"))  # the card says it under its head
    t["levelling"] = mine["comp"].get("levelling") if mine else t.get("levelling")
    t["avg_place"] = mine["comp"].get("avg_place") if mine else t.get("avg_place")
    t["tier"] = tier_view(mine["comp"] if mine else None, sheets, lk)
    t["fixed"] = list((mine or {}).get("fixed") or [])
    play = in_play(order)
    from .comps import variants_of

    every = [x["comp"] for x in scored]
    t["variants"] = variants_of(mine["comp"], every, lk) if mine else []  # the other copies of its comp (comps.same_comps)
    # early (comps.UNITS_COUNT_FROM) the next comps come from every comp by value, not only those my board already is
    pool = playable_now(order) if is_early(scored) else play
    riv = rivals(pool, t.get("key"), mine["comp"]["name"] if mine else t.get("name"), mine["comp"].get("family") if mine else None)
    t["alternatives"] = [dict(_alt_view(x, vals[x["comp"]["key"]], tv, board_star, lk, target=mine, board=board, sheets=sheets),
                              variants=variants_of(x["comp"], every, lk)) for x in riv[:ALTERNATIVES]]
    t["over_tier"] = over_tier(mine, pool, vals, board_star, lk) if mine else None
    vs = _versus(t.get("key"), tv, riv, vals, play, margin)
    if vs["challenger"] is not None:
        from .comps import main_carry

        carry = main_carry(next(x["comp"] for x in scored if x["comp"]["key"] == vs["challenger"]["key"]))
        vs["challenger"].update(carry=carry, carry_name=(lk.unit_name(carry) if lk is not None else carry) if carry else None)
    vs["versus"] = versus_view(mine["comp"], riv[0]["comp"], held, lk) if mine and riv else None
    if t.get("pinned"):
        lead = {"state": "locked", **vs, "narrow": False, "margin": margin, "rounds": None, "since": None, "previous": None,
                "changed": None, "frozen": False}
    elif lead is not None:
        was = lead.get("challenger") or {}
        if vs["challenger"] is not None and was.get("key") == vs["challenger"]["key"]:
            vs["challenger"]["rounds"] = was.get("rounds", 0)
        lead = dict(lead, **vs)
    t["lead"] = lead
    return t


# ------------------------------------------------------------------ helpers


def hand_of(inp: PanelInput, prev_board: list[dict[str, Any]] | None = None,
            promised: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """``comps.hand_context`` for this build: the augments picked this game, the item bench as the
    screen read it (every recognised slot: components, emblems, Spatula / Frying Pan, completed
    items; None when not read), my board with its items from the newest end-of-game write (and my board of the
    round before, ``prev_board``: ``Panel.rounds``, else the write before, ``scout_prev``: a unit moved to the bench
    keeps its items for one round; a second write in a round left the round before's items out), and the
    stage (the fresh HUD's, else the one that write carries, else the round the client log gives it,
    ``last_write.round``). None outside a game."""
    from .comps import augment_units, encounter_gift, hand_context

    if not inp.match:
        return None
    stage = getattr(inp.hud, "stage", None) if inp.hud is not None else None
    if isinstance(inp.hud, dict):
        stage = inp.hud.get("stage")
    if not stage:
        last = inp.match.get("last_write") or {}
        stage = last.get("stage") or last.get("round")
    board = list((inp.match.get("me") or {}).get("board") or [])
    if prev_board is None:
        prev = inp.scout_prev if isinstance(inp.scout_prev, dict) and str(inp.scout_prev.get("game_id")) == str(inp.match.get("game_id")) else None
        prev_board = list(((prev or {}).get("me") or {}).get("board") or []) if prev else None
    bench = inp.vision.get("bench")
    hand = hand_context(inp.picks or [], bench if isinstance(bench, dict) and bench.get("value") is not None else None,
                        board, inp.setdata, stage=stage, prev_board=prev_board, gift=encounter_gift(inp.match, inp.setdata),
                        promised=promised if promised is not None else augment_units(inp.match, inp.setdata))
    group = collab_hand(inp)
    if group is not None:  # the comps holding 3+ of its units rank higher (comps.collab_term)
        hand["collab"] = group
    return hand


def collab_hand(inp: PanelInput) -> dict[str, Any] | None:
    """This game's 合奏 group as the score takes it (``comps.collab_term``): ``{no, units, holders}``; None when none is chosen."""
    from .collab import group_of

    no = (inp.collab or {}).get("chosen") if isinstance(inp.collab, dict) else None
    g = group_of(inp.collab_groups, no) if no is not None else None
    if g is None:
        return None
    return {"no": g["no"], "units": list(g["units"]), "holders": list((inp.collab_groups or {}).get("holders") or [])}


def collab_block(inp: PanelInput, lk: Any, hand: dict[str, Any] | None = None) -> dict[str, Any]:
    """The panel's ``collab`` block (``collab.state_block``; the 转职 emblems of ``hand``, ``collab.emblem_slots``, give the
    chosen group a 爵士乐 card)."""
    from .collab import emblem_slots, state_block
    from .comps import Lookup

    return state_block(inp.collab_groups, inp.collab, lk if lk is not None else Lookup(inp.setdata), emblem_slots(hand))


def lobby_ranks_of(scout: Any) -> dict[Any, dict[str, Any]] | None:
    """``scout.lobby_ranks`` by slot, from the scout block the panel already built (None without one:
    the augment scoring ranks the lobby itself)."""
    players = [p for p in (scout or {}).get("players") or [] if isinstance(p, dict)] if isinstance(scout, dict) else []
    if not players:
        return None
    return {p.get("slot"): {"strength": p.get("strength"), "strength_rank": p.get("strength_rank"), "hp_rank": p.get("hp_rank")}
            for p in players}


def blitz_twin(comp: dict[str, Any] | None, cands: list[dict[str, Any]]) -> dict[str, Any] | None:
    """For a MetaTFT candidate, the first Blitz candidate with its name (another source's copy of the
    same comp, as ``rivals`` counts it; Blitz has the board, the level lineups and the emblem rows),
    else None."""
    if not comp or comp.get("source") != "metatft":
        return None
    name = _same_name(comp.get("name"))
    return next((c for c in cands if c.get("source") == "blitz" and _same_name(c.get("name")) == name), None)


def card_for(inp: PanelInput, key: str, cands: list[dict[str, Any]] | None = None, name: str | None = None,
             what: str = "这套") -> dict[str, Any] | None:
    """The card of one comp (``compcard.comp_card`` on ``inp``'s bundles; ``key`` a candidate key or an
    id), None when no source has it. A MetaTFT comp with a Blitz comp of its name (``blitz_twin``) gets
    the Blitz copy's card (MetaTFT has no board and no level lineups), with a note and ``twin_of``; the
    target block and the on-demand route (``/api/compcard``) show the same card for one key."""
    from .compcard import comp_card

    me = next((c for c in cands or [] if c.get("key") == key), None) or next(
        (c for c in cands or [] if c.get("source") == "metatft" and str(c.get("metatft_id")) == str(key)), None)
    twin = blitz_twin(me, cands or [])
    card = comp_card(twin["key"] if twin is not None else key, inp.setdata, blitz=inp.blitz, metatft=inp.bundle, sheets=inp.sheets,
                     blitz_raw=inp.blitz_raw, comp_guides=inp.comp_guides, collab=inp.collab_groups)
    if card is not None and twin is not None:
        card["notes"].insert(0, f"{what}是 MetaTFT 的「{name or me['name']}」：MetaTFT 没有站位和分等级阵容，这里是 Blitz 同名阵容的卡")  # type: ignore[index]
        card["twin_of"] = me["key"]  # type: ignore[index]
    if card is not None and me is not None:
        # the other copies of its comp (comps.same_comps), each a card of its own: the lists show one entry per comp
        from .comps import Lookup, variants_of

        shown = twin["key"] if twin is not None else me["key"]
        card["variants"] = [v for v in variants_of(me, cands or [], Lookup(inp.setdata)) if v["key"] != shown]
    if card is not None:
        # a build off its unit's usual role says why; a comp clustered on a hero augment says what it is without it
        # (Ray 2026-11-30: 莉莉娅坦克带战士装吗 - 不带自己推荐装备的一定要额外说明)
        from .compcard import needs_hero_note, off_role_notes
        from .comps import Lookup as _Lk

        lk = _Lk(inp.setdata)
        off_role_notes(card, me, inp.bundle, lk)
        card["needs_hero"] = needs_hero_note(card, me, cands or [], inp.bundle, lk, picks=inp.picks if inp.match is not None else None)
        # the missing utility effects filled on a side carry / tank, each holder's build in the order it is made (the
        # utility item first: Ray 2026-12-05), from the comp whose card this is (the Blitz twin's when it shows that)
        from .compcard import utility_onto

        utility_onto(card, twin if twin is not None else me, lk)
        # the board as the player moved it, when they did (layouts.py; Ray 2026-12-07): every board of the comp comes
        # from here - 一图流, the card over the home page, the 阵容表's, the game page's and the strip's
        from .layouts import apply_saved

        card = apply_saved(card, lk)
    return card


def target_card(inp: PanelInput, target: dict[str, Any] | None, cands: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The target comp's card (``card_for``), None without a target or when no source has its key."""
    if not target or not target.get("key"):
        return None
    return card_for(inp, target["key"], cands, name=target.get("name"), what="目标")


def econ_plan(target: dict[str, Any] | None, bundle: dict[str, Any] | None, blitz: dict[str, Any] | None) -> dict[str, Any] | None:
    """The target comp's levelling plan (``econ.plan_for``), None without one."""
    from .econ import plan_for

    if not target or not (target.get("blitz_id") or target.get("metatft_id")):
        return None
    return plan_for({"blitz_id": target.get("blitz_id"), "metatft_id": target.get("metatft_id"), "name": target.get("name")}, blitz, bundle)


def econ_lobby(hud: Any, match: dict[str, Any] | None, scout: dict[str, Any] | None) -> tuple[list[dict[str, Any]] | None, str | None]:
    """``econ.lobby_from`` plus each player's board strength from the scout block.

    From the end-of-game write ("eog"): strengths by slot. From the HUD's player list ("hud", fresher
    HP but no names): a strength only where exactly one living player of the last write and exactly
    one HUD entry have that HP (two HUD entries with one HP are two players: neither is known), and
    mine. The source gets "+scout" when any strength was attached. The fast-9 hint does not rank
    boards from this list (it takes ``lobby_ranks_of``: every living player of the write)."""
    from .econ import lobby_from

    lobby, source = lobby_from(hud, match)
    players = [p for p in (scout or {}).get("players") or [] if isinstance(p, dict)]
    if not lobby or not players:
        return lobby, source
    strength = {p.get("slot"): p.get("strength") for p in players}
    if source == "eog":
        rows = [p for p in (match or {}).get("players") or [] if isinstance(p, dict) and p.get("alive", True)]
        lobby = [{"health": p.get("health"), "strength": strength.get(p.get("slot")), "me": bool(p.get("me")),
                  "board": len(p.get("units") or [])} for p in rows]
        attached = any(e["strength"] is not None for e in lobby)
    else:
        others = [p for p in players if p.get("alive") and not p.get("me")]
        mine = next((p for p in players if p.get("me")), None)
        hud_count = Counter(e.get("health") for e in lobby if not e.get("me"))
        attached = False
        for e in lobby:
            if e.get("me"):
                e["strength"] = mine.get("strength") if mine else None
            else:
                same = [p for p in others if p.get("health") == e.get("health")]
                e["strength"] = same[0].get("strength") if len(same) == 1 and hud_count[e.get("health")] == 1 else None
            attached = attached or e["strength"] is not None
    return lobby, (f"{source}+scout" if attached else source)


def encounter_id(match: dict[str, Any] | None, setdata: SetData) -> str | None:
    """The lobby's encounter id from the log's announcer (None when it does not name exactly one)."""
    from .clientlog import resolve_encounter

    enc = ((match or {}).get("ledger") or {}).get("encounter")
    res = resolve_encounter(enc, setdata) if enc else None
    return res.get("id") if res else None


def bench_components(bench: dict[str, Any] | None, setdata: SetData) -> list[str] | None:
    """Component ids on the item bench (screen), None when the bench was not read."""
    if not isinstance(bench, dict) or bench.get("value") is None:
        return None
    kinds = {i.id: i.kind for i in setdata.items}
    return [s["id"] for s in bench["value"] if not s.get("empty") and s.get("id") and kinds.get(s["id"]) == "component"]


def carousel_of(inp: PanelInput, base: dict[str, Any], target: dict[str, Any] | None, hand: dict[str, Any] | None,
                tc: dict[str, Any] | None, cands: list[dict[str, Any]] | None, lk: Any) -> dict[str, Any]:
    """The items block's ``carousel``: the component advice (``base``) with what the carousel offers - the screen read
    (``inp.vision["carousel"]``), else the stage's rule - and what to take from it (``carousel.carousel_block``). An
    error there keeps the component advice (``error`` says what went wrong) rather than losing the items block."""
    from .carousel import carousel_block
    from .comps import target_candidate

    try:
        comp = tc if tc is not None else (target_candidate(target, cands or [], lk if lk is not None else inp.setdata) if target else None)
        read = inp.vision.get("carousel") if isinstance(inp.vision.get("carousel"), dict) else None
        stage = (read or {}).get("stage") or (hand or {}).get("stage")
        if stage is None:
            last = (inp.match or {}).get("last_write") or {}
            stage = last.get("stage") or last.get("round")
        return carousel_block(base, read=read, stage=stage, active=bool(inp.screens.get("carousel")), target_comp=comp, hand=hand,
                              setdata=inp.setdata, bundle=inp.bundle)
    except Exception as exc:  # the component advice stays
        return {**base, "error": f"{type(exc).__name__}: {exc}"[:ERROR_LEN]}


def armory_offered(armory: dict[str, Any] | None) -> list[str]:
    """The ids read from the armory panel, left to right (the first id of each option)."""
    if not isinstance(armory, dict) or not armory.get("value"):
        return []
    return [o["ids"][0] for o in armory["value"] if o.get("ids")]


def next_opponents(marks: dict[str, Any] | None, match: dict[str, Any] | None) -> dict[str, Any] | None:
    """The players marked as possible next opponents (screen), linked to the match's players."""
    from .vision import MARKS_NOTE, match_marks_to_players

    if not isinstance(marks, dict) or marks.get("value") is None:
        return None
    links = match_marks_to_players(marks["value"], (match or {}).get("players"))
    return {"candidates": links, "count": len(links), "source": "screen", "confidence": marks.get("confidence"),
            "stage": marks.get("stage"), "note": MARKS_NOTE}


def refresh_view(content: dict[str, Any]) -> None:
    """``content["view"]`` again from the whole published state: the offer / last offer (with the augment
    descriptions) and the advice are added to it after ``Panel.build``, which only sees its own blocks."""
    from . import view as view_mod

    content["view"] = view_mod.view_state(content)


def decorate_offer_cards(content: dict[str, Any], rec: Any, augments: Any, bundle: dict[str, Any] | None) -> None:
    """Tier badges (the recommended comps' augment letters) on every offer card, and the
    ``augments_state`` scores merged by slot onto the cards of the selection they were computed for."""
    from .recommend import augment_badges

    comp_ids = [c["id"] for c in (rec or {}).get("comps") or []] if isinstance(rec, dict) else []
    for block in (content.get("offer"), content.get("last_offer")):
        if not block:
            continue
        if not (isinstance(rec, dict) and rec.get("error")):  # the old rule: no badges when the comps block broke
            badges = augment_badges([c["id"] for c in block["options"]], bundle, comp_ids)
            for card in block["options"]:
                card["tiers"] = badges.get(card["id"])
    if not isinstance(augments, dict) or not augments.get("cards"):
        return
    block = content.get("offer") if augments.get("state") == "active" else content.get("last_offer")
    if not block:
        return
    scored = augments["cards"]
    for card in block["options"]:
        hit = next((a for a in scored if a.get("slot") == card.get("slot") and a.get("id") == card.get("id")), None)
        if hit is None and card.get("id"):
            same = [a for a in scored if a.get("id") == card["id"]]
            hit = same[0] if len(same) == 1 else None
        if hit is None:
            continue
        for k in CARD_FIELDS:
            if k in hit:
                card[k] = hit[k]
    block["pick"] = augments.get("pick")
    block["offer_id"] = augments.get("offer_id")

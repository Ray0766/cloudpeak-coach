"""Inputs for ``python -m cloudpeak demo``: every panel block from real local data, nothing captured.

* the match: the newest recorded game with a final end-of-game file (``logs/games/<id>.json``) that can be read
  and shows the local player, and its TFT.log ledger, shown as ``state["match"]`` with synthetic player names P1..P8, synthetic
  keys and a synthetic game id (the panel can be shown to others); the review page the same way
  (``ReviewAnonymizer``: names, game ids, no screenshots). That game is over and the player usually out of it,
  and a player who is out sees 已出局 and nothing else: the demo shows it with the player put back into a planning
  round (``alive_match``, ``alive_hud``: the one thing made up about it). A home without a recorded game (a new
  install) gets a made-up planning round from its comp data instead (``sample_game``);
* the HUD: the decision points the live loop logged (``logs/timeline``), the newest first;
* the augment offers: the newest selection in the timeline, replayed through ``OfferTracker`` so
  the per-slot rerolls are real;
* the screen readers: a real 1080p round frame (``logs/frames``) through the marks, item bench
  and picked-augment readers, and the armory reader on a frame that shows the armory panel.

Every loader returns None (or an empty value) when its files are missing; the demo then shows
that block as missing, like the live panel would, and leaves out the phases it has nothing for
(``cli.DEMO_PHASES``: no augment selection without one in the timeline, no armory without a frame of one).
"""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

from .config import LOGS_DIR

GAMES_DIR = LOGS_DIR / "games"
TIMELINE_DIR = LOGS_DIR / "timeline"
FRAMES_DIR = LOGS_DIR / "frames"
DEMO_GAME_ID = 1000000001  # not a real game id
DEMO_REVIEW_ID = 1000000101  # the review page's first synthetic game id (the oldest game), not a real one
OFFER_TYPES = ("offer_open", "offer_change", "offer_close")
# Made up, not read from anything: the HP the demo's player is given so that the in-game page shows (the saved
# game is one the player went out of), and the planning round of the game shown when no game was recorded -
# eight players alive with these HP at 3-5, the local one on level 6 (a board of 6) with 32 gold, 10 XP into it.
ALIVE_HP = 46
SAMPLE_HP = (ALIVE_HP, 88, 79, 71, 63, 55, 38, 24)
SAMPLE_STAGE, SAMPLE_LEVEL, SAMPLE_GOLD, SAMPLE_XP = "3-5", 6, 32, 10


def demo_name(slot: Any) -> str:
    return f"P{int(slot) + 1}" if isinstance(slot, int) else "P?"


def anonymize_match(match: dict[str, Any] | None, game_id: int = DEMO_GAME_ID) -> dict[str, Any] | None:
    """Synthetic names (P<slot+1>), keys and game id; boards, HP and the ledger stay as they are."""
    if not match:
        return match
    out = dict(match, game_id=game_id)
    out["players"] = [dict(p, name=demo_name(p.get("slot")), key=f"demo{p.get('slot')}") for p in match.get("players") or []]
    return out


class ReviewAnonymizer:
    """The review page for the demo: synthetic player names (P<slot+1>) and game ids, no screenshots
    (a round frame shows the lobby's names). A game keeps its synthetic id while the demo runs (older
    games, lower numbers), and the id maps back to the real game for the AI coach, whose context is
    anonymised already."""

    def __init__(self, first: int = DEMO_REVIEW_ID) -> None:
        self._first = first
        self._ids: dict[str, int] = {}  # real game id -> synthetic
        self._real: dict[str, str] = {}  # synthetic -> real
        self._lock = threading.Lock()

    def game_id(self, real: Any) -> int:
        key = str(real)
        with self._lock:
            if key not in self._ids:
                self._ids[key] = syn = self._first + len(self._ids)
                self._real[str(syn)] = key
            return self._ids[key]

    def real_id(self, synthetic: Any) -> str | None:
        with self._lock:
            return self._real.get(str(synthetic))

    def review(self, payload: dict[str, Any]) -> dict[str, Any]:
        out = copy.deepcopy(payload)
        games = [g for g in out.get("games") or [] if isinstance(g, dict)]
        for g in reversed(games):  # the payload is newest first
            game = g.get("game") if isinstance(g.get("game"), dict) else None
            real = game.get("game_id") if game else None
            if real is None and g.get("id") not in (None, "unassigned"):
                real = g["id"]
            if real is None:
                continue
            syn = self.game_id(real)  # the group id is str(game_id): one mapping for both
            g["id"] = str(syn)
            if game is not None:
                game["game_id"] = syn
        _scrub(out)
        return out

    def coach(self, ask: Any) -> Any:
        """``ask(game_id, question, history)`` that takes the synthetic ids the demo's review page shows."""
        from .coach import CoachError

        def demo_ask(game_id: str, question: str, history: list[tuple[str, str]]) -> dict[str, Any]:
            real = self.real_id(game_id)
            if real is None:
                raise CoachError("找不到这局：先刷新复盘页")
            return ask(real, question, history)

        return demo_ask


def _scrub(value: Any) -> None:
    """In place: every player row (a dict with slot, name and me) named P<slot+1>, every frame path dropped."""
    if isinstance(value, dict):
        if "slot" in value and "name" in value and "me" in value:
            value["name"] = demo_name(value.get("slot"))
        if "frame" in value:
            value["frame"] = None
        for v in value.values():
            _scrub(v)
    elif isinstance(value, list):
        for v in value:
            _scrub(v)


def final_games(games_dir: Path = GAMES_DIR) -> list[dict[str, Any]]:
    """The index records with their final end-of-game file on disk and the local player known, newest first."""
    from .games import GameRecorder

    rows = [g for g in GameRecorder(out_dir=Path(games_dir)).games()
            if g.get("source") == "eog" and g.get("riot_id") and (Path(games_dir) / f"{g.get('game_id')}.json").exists()]
    return sorted(rows, key=lambda g: g.get("ended_at") or 0, reverse=True)


def demo_match(setdata: Any, alias: dict[str, str] | None, games_dir: Path = GAMES_DIR,
               passed_over: list[str] | None = None) -> dict[str, Any] | None:
    """``state["match"]`` from the newest final file that shows the local player, with its ledger (anonymised); None
    without one. A final file that cannot be read, or in which no player has the Riot ID its index record names
    (damaged or edited: there is nobody to put back into the game), is passed over for the game before it, and
    ``passed_over`` gets one entry per game passed over (why, not which: the demo names no game)."""
    from .match import MatchState
    from .review import final_file_snapshot, load_ledger

    for record in final_games(games_dir):
        snap = final_file_snapshot(record, games_dir, alias)
        if snap is not None and any(p.get("me") for p in snap.get("players") or []):
            break
        if passed_over is not None:
            passed_over.append("unreadable" if snap is None else "no local player")
    else:
        return None
    snap["write"] = 1
    ledger = load_ledger(record["game_id"], games_dir, alias)
    if ledger is None or "items_seen" not in ledger:  # saved before the ledger kept the encounter / item sample
        ledger = log_ledger(record["game_id"], alias) or ledger
    m = MatchState(game_id=record["game_id"], in_game=True, log_available=ledger is not None, phase="PlanningDeparture",
                   snapshot=snap, ledger={k: v for k, v in (ledger or {}).items() if k != "events"} or None,
                   writes=[{"write": 1, "length_s": snap.get("length_s"), "stage": None, "mtime": snap.get("mtime"), "late": True}])
    return anonymize_match(m.content())


def alive_match(match: dict[str, Any] | None) -> dict[str, Any] | None:
    """The demo's game with the local player still in it, in a planning phase: the last saved game is one that
    ended, its final write says PlanningDeparture (a combat phase) and the player is usually out, and a page
    of a player who is out shows 已出局 and nothing else. The player gets ``ALIVE_HP``; the boards stay. A game in
    which the local player is not known (``demo_match`` passes such a game over) has nobody to put back: only its
    phase changes."""
    if not match:
        return match
    m = copy.deepcopy(match)
    m["phase"] = "Planning"
    if m.get("me"):
        m["me"].update(health=ALIVE_HP, alive=True)
    for p in m.get("players") or []:
        if p.get("me"):
            p.update(health=ALIVE_HP, alive=True)
    return m


def alive_hud(hud: Any) -> Any:
    """A HUD reading with the HP ``alive_match`` gives the player (the logged one is from the game as it went)."""
    hud = copy.deepcopy(hud)
    hud.hp = ALIVE_HP
    return hud


def sample_game(setdata: Any, bundle: dict[str, Any] | None, blitz: dict[str, Any] | None) -> tuple[dict[str, Any], Any] | None:
    """A made-up game for a home without a recorded one (a new install): ``(state["match"], HUD reading)`` of a
    planning round, or None without comp data. Nothing in it was played: the eight boards are the first comps of
    the local comp data (as ``comps.candidates`` lists them), the local player's is the ``SAMPLE_LEVEL`` cheapest
    units of the first one, and the shop holds two more of that comp, one the player has and two of the next comp."""
    from .comps import Lookup, candidates
    from .econ import XP_TO_NEXT
    from .match import MatchState
    from .perceive import SHOP_SLOTS, HudState

    lk = Lookup(setdata)
    comps = [c for c in candidates(bundle, blitz, lk) if len(c.get("units") or []) >= SAMPLE_LEVEL][:len(SAMPLE_HP)]
    if not comps:
        return None

    def board(comp: dict[str, Any], size: int) -> list[dict[str, Any]]:  # the cheapest units, a pair of each under 3 gold
        ids = sorted((u["id"] for u in comp["units"]), key=lk.cost)[:size]
        return [{"id": uid, "star": 2 if lk.cost(uid) <= 2 else 1, "items": []} for uid in ids]

    players = [{"slot": slot, "key": f"demo{slot}", "name": demo_name(slot), "me": slot == 0, "health": hp, "alive": True,
                "standing": sorted(SAMPLE_HP, reverse=True).index(hp) + 1,
                "units": board(comps[slot % len(comps)], SAMPLE_LEVEL if slot == 0 else SAMPLE_LEVEL + 1)}
               for slot, hp in enumerate(SAMPLE_HP)]
    mine = players[0]["units"]
    units = {u["id"]: {"bought": 3 if u["star"] == 2 else 1, "star2": int(u["star"] == 2), "star3": 0, "copies": 3 if u["star"] == 2 else 1}
             for u in mine}
    ledger = {"units": dict(sorted(units.items())), "totals": {k: sum(c[k] for c in units.values()) for k in ("bought", "star2", "star3")},
              "screens": {}, "copies_is_upper_bound": True, "encounter": None, "items_seen": {}, "items_note": ""}
    snap = {"game_id": DEMO_GAME_ID, "write": 1, "mtime": None, "length_s": None, "stage": SAMPLE_STAGE, "log_phase": "Planning",
            "late": False, "alive": len(players), "me_slot": 0, "players": players}
    match = MatchState(game_id=DEMO_GAME_ID, in_game=True, log_available=True, phase="Planning", snapshot=snap, ledger=ledger,
                       writes=[{"write": 1, "length_s": None, "stage": SAMPLE_STAGE, "mtime": None, "late": False}]).content()
    have = [u["id"] for u in mine]
    more = sorted((u["id"] for u in comps[0]["units"] if u["id"] not in have), key=lk.cost)[:2]
    other = [u["id"] for u in players[1]["units"] if u["id"] not in have + more][:2]
    shop = (more[:1] + other[:1] + have[:1] + more[1:] + other[1:] + [None] * SHOP_SLOTS)[:SHOP_SLOTS]
    hud = HudState(stage=SAMPLE_STAGE, gold=SAMPLE_GOLD, level=SAMPLE_LEVEL, xp=[SAMPLE_XP, XP_TO_NEXT[SAMPLE_LEVEL]], hp=ALIVE_HP, shop=shop)
    return match, hud


def log_ledger(game_id: Any, alias: dict[str, str] | None) -> dict[str, Any] | None:
    """The game's ledger straight from the client logs that still cover it (read only), else None."""
    from .clientlog import log_files, read_games
    from .games import merge_game_logs

    found = []
    for path in log_files():
        try:
            games, _ = read_games(path)
        except OSError:
            continue
        found += [g for g in games if str(g.game_id) == str(game_id)]
    merged = merge_game_logs(found)
    return merged[0].ledger(alias, events=False) if merged else None


def _timeline_files(timeline_dir: Path) -> list[Path]:
    return sorted(Path(timeline_dir).glob("live-*.jsonl"), reverse=True)


def _events(path: Path) -> list[dict[str, Any]]:
    from .games import read_lines

    try:
        lines = read_lines(path)
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def demo_huds(timeline_dir: Path = TIMELINE_DIR, limit: int = 4) -> list[Any]:
    """HUD readings of the newest logged decision points (stage, gold and level read), newest first."""
    from .review import _hud

    for path in _timeline_files(timeline_dir):
        rows = [r for r in _events(path) if r.get("type") == "decision" and isinstance(r.get("hud"), dict)]
        huds = [h for h in (_hud(r["hud"]) for r in reversed(rows)) if h is not None and h.stage and h.gold is not None and h.level is not None]
        if huds:
            huds.sort(key=lambda h: h.hp is None)  # the ones with HP first (stable: newest first otherwise)
            return huds[:limit]
    return []


def demo_offer_steps(setdata: Any, timeline_dir: Path = TIMELINE_DIR) -> list[Any]:
    """The newest selection in the timeline replayed through an OfferTracker: one tracker copy per
    event (open, each reroll, close) with the cards at their screen positions."""
    import copy

    from .detect import OfferTracker
    from .models import AugmentMatch, Offer

    known = setdata.augment_by_id()
    for path in _timeline_files(timeline_dir):
        rows = [r for r in _events(path) if r.get("type") in OFFER_TYPES]
        opens = [i for i, r in enumerate(rows) if r["type"] == "offer_open"]
        if not opens:
            continue
        start = opens[-1]
        while True:  # an open right after a close is the same selection flickering: start at its first open
            earlier = [i for i in opens if i < start]
            if earlier and rows[start - 1]["type"] == "offer_close" and rows[start]["ts"] - rows[start - 1]["ts"] < 6:
                start = earlier[-1]
            else:
                break
        tracker = OfferTracker(confirm_frames=1)
        steps = []
        for r in rows[start:]:
            if r["type"] == "offer_close":
                ev = tracker.update(None, r["ts"] + tracker.release_s + 0.01)
            else:
                opts = [AugmentMatch(augment_id=o.get("id") if o.get("id") in known else "", score=float(o.get("score") or 100.0),
                                     ocr_text=str(o.get("ocr_text") or ""), box=(640.0 * k, 540.0, 640.0 * k + 400, 580.0))
                        for k, o in enumerate(r.get("options") or [])]
                ev = tracker.update(Offer(options=opts), r["ts"])
            if ev:
                steps.append(copy.deepcopy(tracker))
        if steps:
            return steps
    return []


def round_frames(frames_dir: Path = FRAMES_DIR) -> list[Path]:
    """Round screenshots the live loop saved, newest first."""
    return sorted(Path(frames_dir).glob("*/round-*.jpg"), key=lambda p: (p.parent.name, p.name), reverse=True)


def read_image(path: Path) -> Any:
    import cv2
    import numpy as np

    return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)


def demo_vision(setdata: Any, frames_dir: Path = FRAMES_DIR, ocr: Any = None, armory_frame: Path | None = None) -> dict[str, Any]:
    """Real screen readings: marks, item bench and picked augments from the newest round frame that
    shows the augment box, the armory options from ``armory_frame`` (OCR) when given."""
    from . import vision

    names = {x.id: x.name() for group in (setdata.items, setdata.armory_items, setdata.augments) for x in group}
    item_tm = vision.prepare_item_icons({**vision.load_icons("items"), **vision.load_icons("armory_items")})
    aug_tm = vision.prepare_augment_icons(vision.load_icons("augments"))
    out: dict[str, Any] = {"marks": None, "bench": None, "augments": None, "armory": None}
    for path in round_frames(frames_dir)[:8]:
        img = read_image(path)
        if img is None:
            continue
        stage = path.stem.split("-", 1)[1].rsplit("-", 1)[0] if path.stem.count("-") >= 3 else None
        augs = vision.read_augments(img, aug_tm or None, None, names)
        if augs.get("value") is None and out["augments"] is None and path != round_frames(frames_dir)[-1]:
            continue
        out["augments"] = {**augs, "stage": stage}
        out["marks"] = {**vision.read_opponent_marks(img, None), "stage": stage}
        out["bench"] = {**vision.read_item_bench(img, item_tm or None, names), "stage": stage}
        out["frame"] = path.name
        break
    if armory_frame is not None and ocr is not None and Path(armory_frame).exists():
        img = read_image(Path(armory_frame))
        if img is not None:
            res = vision.read_armory(img, ocr, vision.armory_matcher(setdata))
            if res.get("value"):
                out["armory"] = {**res, "stage": None}
    return out


def armory_frames(frames_dir: Path = FRAMES_DIR, games_dir: Path = GAMES_DIR, window_s: float = 30.0) -> list[Path]:
    """Screenshots taken (``snap-YYYYmmdd-HHMMSS.jpg``, local time) within ``window_s`` after a saved
    ledger shows the armory screen opening: the frames most likely to show the armory panel."""
    import time as _time

    opened: list[float] = []
    for path in Path(games_dir).glob("*.ledger.json"):
        try:
            led = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        opened += [e["ts"] for e in led.get("events") or [] if isinstance(e, dict) and e.get("kind") == "ui"
                   and e.get("screen") == "armory" and isinstance(e.get("ts"), (int, float))]
    out = []
    for path in sorted(Path(frames_dir).glob("*/snap-*.jpg")):
        try:
            taken = _time.mktime(_time.strptime(path.stem[5:20], "%Y%m%d-%H%M%S"))
        except ValueError:
            continue
        if any(0 <= taken - t <= window_s for t in opened):
            out.append(path)
    return out

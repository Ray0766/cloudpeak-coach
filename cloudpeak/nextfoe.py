"""Who the next fight is against, and how it is likely to go.

Three things are put together here (``nextfoe_state``):

* **Past fights, from the client log.** ``TFT.log`` logs a voice cue whenever a unit casts in the fight the camera
  shows: ``Trigger[Audio.Event.VO.Unit.Spell] Actor[TFTCharacter_N {DA_Jax19}] Plays ...`` (or ``... and
  Event[Audio.Event.VO.Unit.Spell] was blocked ...``). Between ``Phase[ETFTPhaseType::PlanningDeparture]`` (the fight
  starts) and ``CombatDeparture`` (it ends) those are the local player's units and the opponent's. The units that are
  neither on the local board nor on an actor the local player bought (purchase / star-up cues are only ever the local
  player's) name the opponent: the one living player whose board, in the end-of-game write made as the fight
  started, holds them (``resolve_fight``). A fight the player spent watching another board names that board's owner;
  the health of the next write tells most of those apart (exactly one of the two must lose health, unless both do),
  and a fight that names nobody is left unknown.
  Checked on the eight recorded games of 2026-11-26..30 (``tools/nextfoe_eval.py``): of 137 player-vs-player fights
  with the local player alive, the cues named exactly one board in 101, and the health agreed in 100 of those (99 won
  or lost, 1 draw). Those 100 are the truth every number below is measured on.
* **The pairing rule.** Riot's patch 12.4 notes (2022-02-15) added the mark in the player list: "Opponents you have
  yet to fight during your current stage will have an icon by their Tactician in the UI indicating they may be your
  next opponent" (https://teamfighttactics.leagueoflegends.com/en-gb/news/game-updates/teamfight-tactics-patch-12-4-notes/,
  read 2026-11-30). No Riot page found gives the rule itself, so it is measured here (``EXCLUDE_LAST``): with eight
  alive, the opponent was never one of the last four (of the 47 fights whose excluded fights were all known, 46 kept to
  the rule; the one exception came three fights after the last meeting and is likely a watched board misread as mine),
  and on the 70 saved round frames with eight alive and some mark the screen marked three players in 50 (the other 20
  are early stage-2 rounds, where fewer than four have been fought); with seven alive never one of the last three.
  Among the players the rule leaves, the one fought longest ago was not more often the opponent (ranked by last
  meeting, oldest first: 13 / 17 / 9 of 39 fights, an exploration outside the tool), so they share the chance equally.
  The marks the screen reader reads (``vision.read_opponent_marks``) are the game's own list and narrow it further.
* **The fight.** Both boards of the latest write: the scout's board strength (cost x 1.8^(star-1) x item bonus,
  ``scout.board_strength``) and the trait tiers each board has active (``trait_tiers``). A logistic fit on the 99 won or
  lost fights above (``WIN_MODEL``), judged leave-one-game-out on the boards known in planning (the write before the
  fight): 68.7% right (Brier 0.202 against 0.247 for the base rate), against 55.6% for "always lose"; on the fight's
  own boards 76.8%. 99 fights of one player are too few for a percentage, so it is said in three tiers (``TIERS``), each
  with what the replay gave for it (``TIER_REPLAY``). In the exploration the unit, star and item counts, the boards'
  total cost and the comps' MetaTFT average placement were tried as well and did not beat these two (alone, leave one
  game out: 53-67%; MetaTFT's average placement 50%, half the boards matched no comp confidently).

Pure, except ``FightLog`` (follows TFT.log, read only) and ``load_snapshots`` (reads ``<id>.snapshots.jsonl``).
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from .clientlog import CLIENT_LOG, LogTail, parse_log_ts

# ------------------------------------------------------------------ rule and model constants

# Others alive (living players besides me) -> how many of my latest player-vs-player fights' opponents cannot be the
# next one. 7 -> 4 and 6 -> 3: measured (module notes); 5 -> 2 and 4 -> 2: no fight in the replays contradicts them and
# the screen showed 3 and 2 marks there; 3 -> 2, 2 -> 1, 1 -> 0: never fewer than one candidate. The live marks
# override this whenever they are read.
EXCLUDE_LAST = {7: 4, 6: 3, 5: 2, 4: 2, 3: 2, 2: 1, 1: 0}
RULE_NOTE = ("配对规则（录像实测）：8 人都活着时不会碰到最近 4 场打过的人，7 人时最近 3 场；剩下的人机会均等。"
             "屏幕上列表里的交叉双剑标记是游戏给的候选，读到时以它为准")
# P(win) = 1 / (1 + exp(-(intercept + strength * log((S_me + 1) / (S_foe + 1)) + traits * (T_me - T_foe)))),
# S = scout.board_strength, T = trait_tiers. Fit on the 99 replay fights with the boards of the write before the fight
# (what planning knows; tools/nextfoe_eval.py "weights on all"); the intercept is below 0: this player lost 55 of the 99.
WIN_MODEL = {"intercept": -0.507, "strength": 1.463, "traits": 0.471}
# (upper bound of the model's P, key, text); P is only used to pick the tier, never shown
TIERS = ((0.35, "lose", "多半打不过"), (0.65, "even", "五五开"), (math.inf, "win", "多半能赢"))
# Leave-one-game-out on the 99 replay fights, boards of the write before the fight: (fights, wins) per tier.
TIER_REPLAY = {"lose": (35, 7), "even": (42, 21), "win": (22, 16)}
WIN_NOTE = ("按双方最近一次结算写入的棋盘比：棋子强度（费用 × 星级 × 装备）和激活的羁绊档数；"
            "用 8 局录像里能认出对手的 99 场对战校准，样本少，只分三档，不给百分比")
SPELL_CUE = "Audio.Event.VO.Unit.Spell"
OWN_CUES = ("Audio.Event.VO.Unit.Purchase", "Audio.Event.VO.Unit.StarUp")
FIGHT_START, FIGHT_END = "PlanningDeparture", "CombatDeparture"
WRITE_SLACK_S = 8.0  # the end-of-game write of a fight lands within this of its PlanningDeparture line (seen: < 1 s)
MAX_FIGHTS = 600  # fights kept by FightLog (a long session holds ~40 per game)
_ACTOR = re.compile(r"Actor\[(\w+) \{(\w+)\}\]")
_PHASE = re.compile(r"[Pp]hase\[ETFTPhaseType::(\w+)\]")


# ------------------------------------------------------------------ the client log's fights


@dataclass
class Fight:
    start: float
    end: float | None = None
    casts: list[tuple[str, str]] = field(default_factory=list)  # (unit id, actor) in log order


class FightLog:
    """The fights of TFT.log: one per PlanningDeparture .. CombatDeparture, with the units that cast in it, and the
    actors the local player bought or starred up. Reads only what was appended (``LogTail``); a replaced file starts
    over (the fights of the old file are gone with it)."""

    def __init__(self, path: Path = CLIENT_LOG) -> None:
        self.tail = LogTail(Path(path))
        self.fights: list[Fight] = []
        self.own_actors: set[str] = set()
        self._restarts = 0

    def poll(self) -> int:
        lines = self.tail.read()
        if self.tail.restarts != self._restarts:
            self._restarts = self.tail.restarts
            self.fights, self.own_actors = [], set()
        n = 0
        for line in lines:
            n += self.feed(line)
        return n

    def feed(self, line: str) -> int:
        if "ETFTPhaseType::" in line:
            m = _PHASE.search(line)
            ts = parse_log_ts(line)
            if m is None or ts is None:
                return 0
            open_ = self.fights[-1] if self.fights and self.fights[-1].end is None else None
            if m.group(1) == FIGHT_START:
                if open_ is not None:
                    open_.end = ts
                self.fights.append(Fight(start=ts))
                if len(self.fights) > MAX_FIGHTS:
                    del self.fights[: len(self.fights) - MAX_FIGHTS]
                return 1
            if open_ is not None:  # CombatDeparture, or anything else after the fight (a carousel)
                open_.end = ts
            return 1
        if "Audio.Event.VO.Unit." not in line:
            return 0
        a = _ACTOR.search(line)
        if a is None:
            return 0
        if SPELL_CUE in line:
            if self.fights and self.fights[-1].end is None:
                self.fights[-1].casts.append((a.group(2), a.group(1)))
                return 1
            return 0
        if any(c in line for c in OWN_CUES):
            self.own_actors.add(a.group(1))
            return 1
        return 0

    def between(self, t0: float | None, t1: float | None = None) -> list[Fight]:
        return [f for f in self.fights if (t0 is None or f.start >= t0) and (t1 is None or f.start <= t1)]


def read_fights(path: Path) -> FightLog:
    log = FightLog(path)
    log.poll()
    return log


def load_snapshots(path: Path) -> list[dict[str, Any]]:
    """The writes of one game that have living players (the start-of-game write has none), oldest first."""
    out = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("alive") and isinstance(row.get("players"), list):
            out.append(row)
    out.sort(key=lambda r: (r.get("mtime") or 0, r.get("write") or 0))
    return out


# ------------------------------------------------------------------ rounds


def fight_label(k: int) -> str:
    """The round of the k-th fight of a game (1-based): 1-2, 1-3, 1-4, then six per stage (x-4 is the carousel)."""
    from .econ import next_round, stage_text

    at = (1, 2)
    for _ in range(max(0, k - 1)):
        at = next_round(at)
    return stage_text(at)


def is_pvp(label: str | None) -> bool:
    from .econ import is_pvp as pvp, parse_stage

    s = parse_stage(label)
    return bool(s and pvp(s))


# ------------------------------------------------------------------ one fight's opponent


def _me(players: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    return next((p for p in players if p.get("me")), None)


def _ids(units: Any) -> set[str]:
    return {u.get("id") for u in units or [] if isinstance(u, dict) and u.get("id")}


def _health(p: dict[str, Any] | None) -> int | None:
    h = (p or {}).get("health")
    return h if isinstance(h, (int, float)) and not isinstance(h, bool) else None


def cue_scores(fight: Fight, players: Sequence[dict[str, Any]], own_actors: Iterable[str] = ()) -> dict[Any, int]:
    """slot -> how many of the fight's foreign casting units (not on my board, not my actors) its board holds."""
    me = _me(players)
    mine = _ids((me or {}).get("units"))
    own = set(own_actors)
    foreign = {u for u, a in fight.casts if a not in own and u not in mine}
    out = {}
    for p in players:
        if p.get("me") or not p.get("alive"):
            continue
        out[p.get("slot")] = len(foreign & _ids(p.get("units")))
    return out


def damage(before: dict[str, Any] | None, after: dict[str, Any] | None) -> dict[Any, int]:
    """slot -> health lost between two writes (players alive in ``before`` and present in ``after``)."""
    if not before or not after:
        return {}
    later = {p.get("slot"): _health(p) for p in after.get("players") or []}
    out = {}
    for p in before.get("players") or []:
        h0, h1 = _health(p), later.get(p.get("slot"))
        if p.get("alive") and h0 is not None and h1 is not None:
            out[p.get("slot")] = h0 - h1
    return out


def resolve_fight(fight: Fight, before: dict[str, Any], after: dict[str, Any] | None, own_actors: Iterable[str] = (),
                  prior: dict[Any, float] | None = None) -> dict[str, Any]:
    """Who the local player fought: ``{dist: {slot: p}, slot, by: log | hp | None, result: win | loss | draw | None}``.

    ``by`` "log": the cues name one board and the health does not contradict it; "hp": the cues name nobody, and only
    the players the health allows (opposite result, or both lost) among ``prior`` remain - ``dist`` spreads over
    them; None: nothing is known (``dist`` = ``prior``)."""
    players = [p for p in before.get("players") or [] if isinstance(p, dict)]
    me = _me(players)
    dmg = damage(before, after)
    my = dmg.get((me or {}).get("slot"))
    others = [p.get("slot") for p in players if not p.get("me") and p.get("alive")]
    prior = {s: v for s, v in (prior or {s: 1.0 for s in others}).items() if s in others and v > 0} or {s: 1.0 for s in others}

    def fits(slot: Any) -> bool:
        d = dmg.get(slot)
        return my is None or d is None or (my > 0) != (d > 0) or (my > 0 and d > 0)

    def result(slot: Any) -> str | None:
        d = dmg.get(slot)
        if my is None:
            return None
        if my > 0 and d is not None and d > 0:
            return "draw"
        return "loss" if my > 0 else "win"

    scores = cue_scores(fight, players, own_actors)
    best = max(scores.values()) if scores else 0
    tops = [s for s, v in scores.items() if v == best] if best > 0 else []
    if len(tops) == 1 and fits(tops[0]) and not (my == 0 and dmg.get(tops[0]) == 0):
        return {"dist": {tops[0]: 1.0}, "slot": tops[0], "by": "log", "result": result(tops[0])}
    if len(tops) > 1 and any(s in prior for s in tops):  # the cues name a few boards: the health picks among them
        prior = {s: prior.get(s, 0.0) or 1e-3 for s in tops if s in prior}
    if my is not None:
        ok = {s: v for s, v in prior.items() if dmg.get(s) is not None and fits(s)}
        total = sum(ok.values())
        if ok and total > 0 and (len(ok) < len(prior) or len(prior) == 1):
            dist = {s: v / total for s, v in ok.items()}
            slot = next(iter(dist)) if len(dist) == 1 else None
            return {"dist": dist, "slot": slot, "by": "hp", "result": result(slot) if slot is not None else ("loss" if my > 0 else "win")}
    total = sum(prior.values())
    return {"dist": {s: v / total for s, v in prior.items()}, "slot": None, "by": None,
            "result": None if my is None else ("loss" if my > 0 else "win")}


# ------------------------------------------------------------------ the game so far


def _write_at(snaps: Sequence[dict[str, Any]], ts: float) -> dict[str, Any] | None:
    before = [s for s in snaps if (s.get("mtime") or 0) <= ts + WRITE_SLACK_S]
    return before[-1] if before else None


def _write_after(snaps: Sequence[dict[str, Any]], fight: Fight) -> dict[str, Any] | None:
    if fight.end is None:
        return None
    return next((s for s in snaps if (s.get("mtime") or 0) >= fight.end - 2.0 and (s.get("mtime") or 0) > fight.start + WRITE_SLACK_S), None)


def candidates_for(others: Sequence[Any], history: Sequence[dict[str, Any]]) -> dict[Any, float]:
    """The pairing rule: slot -> weight for the next fight. Each of the latest ``EXCLUDE_LAST[len(others)]`` fights
    takes its opponent out with the chance it was that opponent (``dist``), so an unknown fight takes out a little of
    everyone instead of no one. At least the one candidate fought longest ago is kept."""
    others = list(others)
    n = EXCLUDE_LAST.get(len(others), max(0, (len(others) + 1) // 2))
    window = [h for h in history if h.get("pvp")][-n:] if n else []
    w = {s: 1.0 for s in others}
    for h in window:
        for s, p in (h.get("dist") or {}).items():
            if s in w:
                w[s] *= max(0.0, 1.0 - p)
    if sum(w.values()) <= 1e-9 and others:
        last_seen = {s: max((i for i, h in enumerate(history) if (h.get("dist") or {}).get(s, 0) > 0.5), default=-1) for s in others}
        oldest = min(last_seen.values())
        w = {s: 1.0 if last_seen[s] == oldest else 0.0 for s in others}
    return w


def with_marks(weights: dict[Any, float], linked: Sequence[Any], n_marks: int) -> dict[Any, float]:
    """``weights`` narrowed to the screen's marks: the marked players the reader linked to a slot share
    linked/``n_marks`` of the chance by their rule weight (alike when the rule gives them none); the share of marks it
    could not link stays with the rule's other candidates. ``weights`` unchanged when no mark is linked."""
    inside = {s: weights[s] for s in dict.fromkeys(linked) if s in weights}
    if not inside:
        return dict(weights)
    if sum(inside.values()) <= 1e-9:
        inside = {s: 1.0 for s in inside}
    n = max(int(n_marks), len(inside))
    t = sum(inside.values())
    out = {s: v / t * len(inside) / n for s, v in inside.items()}
    rest = n - len(inside)
    outside = {s: v for s, v in weights.items() if s not in inside and v > 0}
    if rest > 0 and outside:
        to = sum(outside.values())
        out.update({s: v / to * rest / n for s, v in outside.items()})
    return out


def game_history(snaps: Sequence[dict[str, Any]], fights: Sequence[Fight], own_actors: Iterable[str] = (),
                 marks_by_round: dict[str, Sequence[Any]] | None = None) -> list[dict[str, Any]]:
    """Every fight of the game in order, resolved: ``{k, round, pvp, start, end, write, dist, slot, by, result}``.
    ``round`` is the stage of the write the fight started with when the HUD gave it, else the k-th fight's round.
    ``marks_by_round``: the slots the screen marked before a round (live keeps them), a prior for "hp" resolution."""
    own = set(own_actors)
    out: list[dict[str, Any]] = []
    for k, f in enumerate(fights, 1):
        before = _write_at(snaps, f.start)
        if before is None:
            continue
        label = before.get("stage") if (before.get("mtime") or 0) >= f.start - WRITE_SLACK_S and before.get("stage") else fight_label(k)
        players = [p for p in before.get("players") or [] if isinstance(p, dict)]
        alive = bool((_me(players) or {}).get("alive"))  # after the local player is out the log shows others' fights
        row: dict[str, Any] = {"k": k, "round": label, "pvp": is_pvp(label) and alive, "start": f.start, "end": f.end, "write": before.get("write")}
        if row["pvp"] and f.end is not None:
            others = [p.get("slot") for p in players if not p.get("me") and p.get("alive")]
            prior = candidates_for(others, out)
            seen = list((marks_by_round or {}).get(label) or [])
            if seen:
                prior = with_marks(prior, [s for s in seen if s in prior], len(seen))
            row.update(resolve_fight(f, before, _write_after(snaps, f), own, prior))
        else:
            row.update({"dist": {}, "slot": None, "by": None, "result": None})
        out.append(row)
    return out


# ------------------------------------------------------------------ the fight's odds


def trait_tiers(units: Any, setdata: Any) -> int:
    """Trait tiers a board has active: every breakpoint reached, counting each unit once and emblems for their trait;
    a trait with a single breakpoint counts only when it needs more than one unit (unique traits are not a tier)."""
    if setdata is None:
        return 0
    champs, items, traits = setdata.champion_by_id(), setdata.item_by_id(), setdata.trait_by_id()
    count: dict[str, int] = {}
    for uid in _ids(units):
        ch = champs.get(uid)
        for t in (ch.traits if ch is not None else []):
            count[t] = count.get(t, 0) + 1
    for u in units or []:
        for i in (u.get("items") or []) if isinstance(u, dict) else []:
            it = items.get(i)
            if it is not None and it.kind == "emblem":
                for t in it.associated_traits:
                    count[t] = count.get(t, 0) + 1
    tiers = 0
    for t, n in count.items():
        tr = traits.get(t)
        bps = tr.breakpoints if tr is not None else []
        if len(bps) > 1:
            tiers += sum(1 for b in bps if n >= b)
        elif len(bps) == 1 and bps[0] > 1 and n >= bps[0]:
            tiers += 1
    return tiers


def board_side(units: Any, setdata: Any) -> dict[str, Any]:
    from .scout import board_strength, unit_count

    return {"strength": board_strength(units, setdata), "traits": trait_tiers(units, setdata), "units": unit_count(units, setdata)}


def model_p(me: dict[str, Any], foe: dict[str, Any]) -> float:
    m = WIN_MODEL
    z = (m["intercept"] + m["strength"] * math.log((me["strength"] + 1.0) / (foe["strength"] + 1.0))
         + m["traits"] * (me["traits"] - foe["traits"]))
    return 1.0 / (1.0 + math.exp(-z))


def tier_of(p: float) -> tuple[str, str]:
    for hi, key, text in TIERS:
        if p < hi:
            return key, text
    return TIERS[-1][1], TIERS[-1][2]


def win_view(me: dict[str, Any], foe: dict[str, Any]) -> dict[str, Any]:
    """``{tier, text, replay: {fights, wins}, me, foe, why}`` for one pairing (``board_side`` of each)."""
    p = model_p(me, foe)
    key, text = tier_of(p)
    n, w = TIER_REPLAY[key]
    bits = []
    ds, dt = me["strength"] - foe["strength"], me["traits"] - foe["traits"]
    bits.append(f"棋子强度 {me['strength']:g} 对 {foe['strength']:g}")
    bits.append(f"激活羁绊 {me['traits']} 档对 {foe['traits']} 档")
    return {"tier": key, "text": text, "replay": {"fights": n, "wins": w}, "me": me, "foe": foe,
            "p_model": round(p, 3), "why": "，".join(bits), "lead": {"strength": round(ds, 1), "traits": dt}}


# ------------------------------------------------------------------ the block


def _linked_marks(marks: dict[str, Any] | None, players: Sequence[dict[str, Any]]) -> tuple[list[Any], int]:
    """(linked slots, marks read) of a screen read; ([], 0) when nothing usable was read."""
    from .vision import match_marks_to_players

    if not isinstance(marks, dict) or not marks.get("value"):
        return [], 0
    links = match_marks_to_players(marks["value"], list(players))
    return [x["slot"] for x in links if x.get("slot") is not None], len(links)


def nextfoe_state(snaps: Sequence[dict[str, Any]], fights: Sequence[Fight], own_actors: Iterable[str] = (),
                  setdata: Any = None, marks: dict[str, Any] | None = None, hud_stage: str | None = None,
                  marks_by_round: dict[str, Sequence[Any]] | None = None, game_id: Any = None) -> dict[str, Any] | None:
    """``state["nextfoe"]``: the next (or the running) fight's opponent and its odds. None without a write with
    living players. ``snaps``: this game's writes (``load_snapshots``); ``fights``: this game's fights from the log
    (``FightLog.between``); ``marks``: the latest ``vision.read_opponent_marks`` result with its ``stage`` (used when it
    is the round's); ``hud_stage``: the HUD's stage now. See the module notes for the method and its measured accuracy."""
    snaps = [s for s in snaps if isinstance(s, dict)]
    if not snaps:
        return None
    hist = game_history(snaps, fights, own_actors, marks_by_round)
    running = bool(fights) and fights[-1].end is None
    last = snaps[-1]
    players = [p for p in last.get("players") or [] if isinstance(p, dict)]
    me = _me(players)
    if me is None:
        return None
    if not me.get("alive"):
        return {"game_id": game_id, "state": "out", "round": None, "candidates": [], "foe": None, "win": None,
                "history": _history_out(hist, players), "note": "你已出局", "as_of": last.get("write")}
    k = len(fights) if running else len(fights) + 1
    if running and hist and hist[-1]["k"] == len(fights):
        label = hist[-1]["round"]
    else:
        from .econ import next_round, parse_stage, stage_text

        prev = next((h["round"] for h in reversed(hist) if parse_stage(h["round"])), None)
        label = stage_text(next_round(parse_stage(prev))) if prev and not running else (hud_stage or fight_label(k))
    others = [p for p in players if not p.get("me") and p.get("alive")]
    by_slot = {p.get("slot"): p for p in others}
    out: dict[str, Any] = {"game_id": game_id, "round": label, "phase": "combat" if running else "planning",
                           "as_of": last.get("write"), "rule": {"others": len(others), "exclude_last": EXCLUDE_LAST.get(len(others)), "note": RULE_NOTE},
                           "history": _history_out(hist, players), "win_note": WIN_NOTE, "method": METHOD}
    if not is_pvp(label):
        out.update(state="creep", candidates=[], foe=None, win=None, note="下一场打野怪（或选秀），没有对手")
        return out
    past = [h for h in hist if not (running and h["k"] == len(fights))]
    weights = candidates_for(list(by_slot), past)
    source = "rule"
    marked, n_marks = ([], 0)
    if marks is not None and marks.get("stage") == label and not running:
        marked, n_marks = _linked_marks(marks, players)
        marked = [s for s in marked if s in by_slot]
    if marked:
        weights, source = with_marks(weights, marked, n_marks), "marks"
    if running and fights:
        f = fights[-1]
        before = _write_at(snaps, f.start)
        if before is not None:
            scores = cue_scores(f, [p for p in before.get("players") or [] if isinstance(p, dict)], own_actors)
            best = max(scores.values()) if scores else 0
            tops = [s for s, v in scores.items() if v == best] if best > 0 else []
            if len(tops) == 1 and tops[0] in by_slot:
                weights, source = {tops[0]: 1.0}, "log"
    total = sum(weights.values())
    if total <= 0:
        out.update(state="unknown", candidates=[], foe=None, win=None, note="算不出候选")
        return out
    me_side = board_side(me.get("units"), setdata)
    last_met = {}
    for h in hist:
        if h.get("slot") is not None:
            last_met[h["slot"]] = h["round"]
    cands = []
    for s, w in sorted(weights.items(), key=lambda kv: (-kv[1], str(kv[0]))):
        if w <= 0:
            continue
        p = by_slot[s]
        cands.append({"slot": s, "name": p.get("name") or "", "health": p.get("health"), "p": round(w / total, 3),
                      "last_met": last_met.get(s), "win": win_view(me_side, board_side(p.get("units"), setdata))})
    certain = len(cands) == 1
    out["candidates"] = cands
    out["source"] = source
    out["marks"] = {"read": n_marks, "linked": len(marked)} if n_marks else None
    out["state"] = "certain" if certain else "likely"
    out["foe"] = cands[0] if certain else None
    # the odds over the candidates: P weighted by each one's chance, then the tier of that
    p_all = sum(c["p"] * c["win"]["p_model"] for c in cands) / max(1e-9, sum(c["p"] for c in cands))
    key, text = tier_of(p_all)
    n, wins = TIER_REPLAY[key]
    out["win"] = {"tier": key, "text": text, "replay": {"fights": n, "wins": wins}, "over": "foe" if certain else "candidates"}
    out["note"] = {"log": "对手已经在打：日志里对方的棋子在放技能", "marks": "屏幕标出的候选", "rule": "按配对规则推的候选（没读到屏幕标记）"}[source]
    return out


METHOD = {
    "foe": "过去每一场的对手：日志里对战时放技能的棋子对上开战那次结算写入里各家的棋盘，再用下一次写入的血量核对；下一场：避开最近几场的对手（见 rule），读到屏幕标记就用标记",
    "foe_replay": ("8 局录像、100 场认得出对手的对战：只用配对规则，实际对手 99% 在候选里，平均 4.0 个候选，给实际对手的机会平均 0.29"
                   "（活着的人均分是 0.17），猜最可能的那个对 32.5%；加上存档截图里的屏幕标记（70 场）：100% 在候选里，0.36，猜对 35.9%"),
    "win": WIN_NOTE,
}


def _history_out(hist: Sequence[dict[str, Any]], players: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    names = {p.get("slot"): p.get("name") or "" for p in players}
    return [{"round": h["round"], "slot": h.get("slot"), "name": names.get(h.get("slot")) if h.get("slot") is not None else None,
             "by": h.get("by"), "result": h.get("result")} for h in hist if h.get("pvp") and h.get("end") is not None]


# ------------------------------------------------------------------ replay check


def evaluate(games: Sequence[tuple[list[dict[str, Any]], FightLog, float | None, float | None]], setdata: Any,
             marks: dict[tuple[int, str], Sequence[Any]] | None = None) -> dict[str, Any]:
    """The replay check behind the numbers in the module notes. ``games``: (snapshots, the FightLog holding the game,
    game start, game end) per game; ``marks``: {(game index, round): marked slots} from saved round frames, optional.

    Truth for a fight: the cues name one opponent and the health agrees (``resolve_fight`` "log"). For each such
    fight the prediction is made the way planning would: the history before it, the write before it."""
    import numpy as np

    rows, fights_out, counts = [], [], {"pvp": 0, "cue_one": 0, "truth": 0}
    for gi, (snaps, flog, t0, t1) in enumerate(games):
        fights = flog.between(t0, t1)
        hist = game_history(snaps, fights, flog.own_actors)
        for i, h in enumerate(hist):
            if not h["pvp"] or h["end"] is None:
                continue
            counts["pvp"] += 1
            before = _write_at(snaps, h["start"])
            sc = cue_scores(fights[h["k"] - 1], before.get("players") or [], flog.own_actors)
            best = max(sc.values()) if sc else 0
            if best > 0 and sum(1 for v in sc.values() if v == best) == 1:
                counts["cue_one"] += 1
            if h["by"] != "log":
                continue
            counts["truth"] += 1
            prev = [s for s in snaps if (s.get("mtime") or 0) < h["start"] - WRITE_SLACK_S]
            if not prev:
                continue
            pre = prev[-1]
            players = [p for p in pre.get("players") or [] if isinstance(p, dict)]
            others = [p.get("slot") for p in players if not p.get("me") and p.get("alive")]
            w = candidates_for(others, hist[:i])
            tot = sum(w.values())
            p = {s: v / tot for s, v in w.items()}
            top = max(p.values())
            tops = [s for s, v in p.items() if v == top]
            row = {"game": gi, "round": h["round"], "others": len(others), "n_cands": sum(1 for v in p.values() if v > 0),
                   "p_true": p.get(h["slot"], 0.0), "top1": (1.0 / len(tops)) if h["slot"] in tops else 0.0, "in_set": p.get(h["slot"], 0.0) > 0,
                   "uniform": 1.0 / len(others) if others else 0.0}
            mk = list((marks or {}).get((gi, h["round"])) or [])
            if mk and any(s in p for s in mk):
                w2 = with_marks(w, [s for s in mk if s in p], len(mk))
                t2 = sum(w2.values())
                row["marks_p_true"] = w2.get(h["slot"], 0.0) / t2
                row["marks_in_set"] = w2.get(h["slot"], 0.0) > 0
                row["marks_top1"] = (1.0 / sum(1 for v in w2.values() if v == max(w2.values()))) if w2.get(h["slot"], 0.0) == max(w2.values()) else 0.0
            rows.append(row)
            at = _write_at(snaps, h["start"])
            me_pre = _me(players)
            foe_pre = next((q for q in players if q.get("slot") == h["slot"]), None)
            at_players = at.get("players") or []
            me_at, foe_at = _me(at_players), next((q for q in at_players if q.get("slot") == h["slot"]), None)
            if me_pre and foe_pre and me_at and foe_at and h["result"] in ("win", "loss"):
                fights_out.append({"game": gi, "win": h["result"] == "win",
                                   "pre": (board_side(me_pre.get("units"), setdata), board_side(foe_pre.get("units"), setdata)),
                                   "at": (board_side(me_at.get("units"), setdata), board_side(foe_at.get("units"), setdata))})
    n = len(rows)
    foe = {
        "truth_fights": n, "counts": counts,
        "in_set": sum(r["in_set"] for r in rows) / n if n else None,
        "top1": sum(r["top1"] for r in rows) / n if n else None,
        "p_true": sum(r["p_true"] for r in rows) / n if n else None,
        "candidates": sum(r["n_cands"] for r in rows) / n if n else None,
        "uniform_p": sum(r["uniform"] for r in rows) / n if n else None,
        "certain": sum(1 for r in rows if r["n_cands"] == 1), "certain_right": sum(1 for r in rows if r["n_cands"] == 1 and r["in_set"]),
    }
    mrows = [r for r in rows if "marks_p_true" in r]
    if mrows:
        foe["marks"] = {"fights": len(mrows), "in_set": sum(r["marks_in_set"] for r in mrows) / len(mrows),
                        "p_true": sum(r["marks_p_true"] for r in mrows) / len(mrows),
                        "top1": sum(r["marks_top1"] for r in mrows) / len(mrows),
                        "rule_top1_same": sum(r["top1"] for r in mrows) / len(mrows),
                        "rule_p_true_same": sum(r["p_true"] for r in mrows) / len(mrows)}
    # the win model, leave one game out, on the boards known in planning ("pre") and at the fight ("at")
    win: dict[str, Any] = {"fights": len(fights_out), "wins": sum(f["win"] for f in fights_out)}

    def feats(f: dict[str, Any], tag: str) -> list[float]:
        a, b = f[tag]
        return [1.0, math.log((a["strength"] + 1) / (b["strength"] + 1)), float(a["traits"] - b["traits"])]

    def fit(X: Any, y: Any, l2: float = 1.0) -> Any:
        wv = np.zeros(X.shape[1])
        reg = l2 * np.diag(np.r_[0.0, np.ones(X.shape[1] - 1)])
        for _ in range(50):
            pr = 1 / (1 + np.exp(-X @ wv))
            wv -= np.linalg.solve((X * (pr * (1 - pr))[:, None]).T @ X + reg, X.T @ (pr - y) + reg @ wv)
        return wv

    if fights_out:
        y = np.array([1.0 if f["win"] else 0.0 for f in fights_out])
        for tag in ("pre", "at"):
            X = np.array([feats(f, tag) for f in fights_out])
            P = np.zeros(len(y))
            for g in sorted({f["game"] for f in fights_out}):
                tr = np.array([f["game"] != g for f in fights_out])
                if tr.all() or not tr.any():
                    continue
                P[~tr] = 1 / (1 + np.exp(-X[~tr] @ fit(X[tr], y[tr])))
            tiers = {}
            for key in ("lose", "even", "win"):
                sel = np.array([tier_of(v)[0] == key for v in P])
                tiers[key] = {"fights": int(sel.sum()), "wins": int(y[sel].sum())}
            win[tag] = {"accuracy": float(np.mean((P > 0.5) == (y == 1))), "brier": float(np.mean((P - y) ** 2)),
                        "brier_base": float(np.mean((y.mean() - y) ** 2)), "tiers": tiers, "weights_all": [round(float(v), 3) for v in fit(X, y)]}
        win["always_lose"] = float(1 - y.mean())
    return {"foe": foe, "win": win}

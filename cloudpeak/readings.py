"""The screen readings the live loop lives on, and whether the game being played is giving them.

A reading can stop working for a whole game without an error anywhere: a client update moves or renames
something, and the reader simply returns nothing (both games of 2026-11-26 after such an update read the
stage and the gold and never the level; the panel said "局面没读全"). ``ReadingHealth`` counts, per game and
per reading, the looks where the reading was *expected* and was not read, and names a reading as missing
once it has been expected ``miss_reads`` looks in a row without ever being read in this game (the marks and
the picked augments: in each of two rounds, see below). A reading the game did give is named when it then
stays away ``miss_reads`` looks in each of ``LOST_ROUNDS`` rounds with nothing read in between, which covers
one whole round: a tooltip, a panel or another player's board does not last that, a table that is out of date
from some level on does (the level worked out from the two bars up to level 4 and from nothing after it).

"Expected" never rests on the reading itself. The witnesses are:

* another reading of the same part of the screen was read in the same frame (``HudState.bar``: the gold,
  the level badge, the XP, the odds bar and a shop name are read independently of each other, and none of
  them shows during a carousel, the 1-2 round or an augment offer);
* the client's own log says the planning phase is on (``planning``: TFT.log's phase after a fight, with no
  carousel, armory or offer open), which also covers a bar of which nothing at all is read;
* what a round must have (a streak from 2-2 on, a picked augment from 2-2 on, a mark before a player fight).

The bottom bar being up is no witness for what is not on it. Expected by the bar alone, a monitor started in a
fight named the marks, and one started under the team planner the HP, with nothing wrong:

* the next-opponent marks go when the fight starts and the picked-augment box follows the board on screen, so
  those two are expected only while the client log says planning (without TFT.log they are counted, never
  named);
* the player list goes under a unit's info panel or the team planner while the bar stays up, so the local HP is
  expected only in a frame where three other players' HP were read;
* the team planner dims the list and the board while the log says planning (a saved round-start frame of
  2026-11-21 has the list's numbers and no mark under it), so the marks and the picked augments are named only
  when they stayed away ``miss_reads`` looks in each of two rounds (``Reading.rounds``): one round later than
  the rest, for the two readings the panel loses least by.

A reading can also be read and wrong. The one reading with a second opinion on screen is the level: the badge's
number against the odds bar and the XP bar (``HudState.level_conflict``). ``conflict`` counts the looks where they
disagree: the first of a game goes to the timeline, and a disagreement that lasts ``miss_reads`` looks in a row
is published (one look of it is a misread; every look of it is a table a new set changed).

Pure: no I/O, no screen. The live loop feeds it (``LiveMonitor._observe``) and publishes ``summary()`` as
``state["readings"]``; ``view.readings_view`` words it for the strip and the full view.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MISS_READS = 5  # looks in a row; the live loop passes its HUD_MISS_READS (a tooltip lasts a look or two)
# perceive.parse_hud takes the local HP only with three other players' HP in view (four players alive): the
# same three, read in the frame, are the witness that the player list is on screen.
HP_MIN_OTHERS = 3
STREAK_FROM = (2, 2)  # the first player fight is 2-1: from the next round on there is a streak of at least one
AUGMENT_FROM = (2, 2)  # the first augment is picked in 2-1 (augments.AUGMENT_STAGES): one icon from 2-2 on
OFFER_SEEN_FROM = (2, 1)  # a monitor that saw the game at 2-1 or earlier saw the first offer
PVP_ROUNDS = (1, 2, 3, 5, 6)  # rounds of a stage (from stage 2) with a player fight: someone is marked before it
XP_LEVEL_MAX = 9  # the XP bar has a need up to this level (econ.XP_TO_NEXT); at the level cap it shows none
# A reading that was read earlier in the game is named when it stays away in this many rounds running: the end
# of one, the whole of the next, the start of a third. In 144 saved frames taken 15 s apart through one game
# (2026-11-21) a reading of the bottom bar is away for two frames running at most, one of them across a round
# change (a quest panel held open over the odds bar from 3-2 into 3-3), so two rounds would have named it; a
# whole round lasts 34 s at the least and about 77 s in the median (52 rounds of two games in a real log,
# 2026-11-26).
LOST_ROUNDS = 3


@dataclass(frozen=True)
class Reading:
    key: str
    name: str  # as the strip and the full view say it
    effect: str  # what the panel loses without it, one clause
    announce: bool = True  # False: counted and reported, never named as missing (no witness for "expected")
    rounds: int = 1  # rounds it must stay away in (miss_reads expected looks each) before it is named


READINGS: tuple[Reading, ...] = (
    # Not a screen reading: the client's own log (TFT.log), which names the game being played. The whole in-game
    # panel hangs on it, so a round of a game on screen with no game in the log is said like a reading that is
    # away (``game_observation``), also between games as the panel sees it.
    Reading("log", "客户端日志", "面板当作不在对局中，或只靠结算文件"),
    Reading("stage", "阶段", "按回合的建议和记录都停了"),
    Reading("gold", "金币", "没有经济建议和决策点"),
    Reading("level", "等级", "没有升级 / 搜牌建议"),
    Reading("xp", "经验", "算不出升级还差多少金"),
    Reading("odds", "概率条", "概率改用内置的表"),
    Reading("shop", "商店", "买牌提示停了"),
    Reading("hp", "血量", "血量改用结算文件里的（慢一回合）"),
    Reading("streak", "连胜/连败", "连败止损的判断停了"),
    Reading("offer", "海克斯三选一", "选海克斯时不会给建议"),
    Reading("augments", "已选海克斯", "选了哪张要在面板上点", rounds=2),
    Reading("bench", "装备栏", "只算场上棋子身上的装备"),
    Reading("marks", "对手标记", "不标下一个可能的对手", rounds=2),
    # The armory panel closes as soon as the player picks: the log's "armory open" is no witness that it is
    # still on screen, so a look without it proves nothing.
    Reading("armory", "军械库", "军械库不给首选", announce=False),
)
BY_KEY = {r.key: r for r in READINGS}
VIA_NAMES = {"odds": "概率条", "xp": "经验条", "odds+xp": "概率条和经验条", "kept": "结算文件或上一次读数"}

Observation = tuple[str, bool, bool, "str | None"]  # (reading, expected, read, how when not read directly)


def stage_tuple(stage: Any) -> tuple[int, int] | None:
    try:
        a, b = str(stage).split("-")
        return int(a), int(b)
    except (ValueError, AttributeError):
        return None


@dataclass
class _Track:
    seen: int = 0  # looks that gave it (directly or through ``via``)
    direct: int = 0  # of those, read where it is written
    expected: int = 0  # looks where it was expected
    run: int = 0  # expected looks in a row without it, since it was last read
    since: str | None = None  # the stage of the first look of that run
    round_at: int | None = None  # the round (ReadingHealth.round) the newest look of that run was in
    round_looks: int = 0  # looks of that run in that round
    full_rounds: int = 0  # rounds in which that run has ``miss_reads`` looks
    missing: bool = False  # named: ``run`` reached the limit (ReadingHealth.observe)
    via: dict[str, int] = field(default_factory=dict)  # how it was got instead, by source
    conflicts: int = 0  # looks where it disagreed with what else the screen says (the level badge against the bars)
    conflict_run: int = 0  # of those, in a row up to the last look
    conflict_since: str | None = None  # the stage of the first look of that run


class ReadingHealth:
    """One game's tally per reading; ``observe`` says when a reading becomes missing or comes back."""

    def __init__(self, miss_reads: int = MISS_READS) -> None:
        self.miss_reads = max(1, int(miss_reads))
        self._tracks: dict[str, _Track] = {}
        self.first_stage: tuple[int, int] | None = None  # the first stage read in this game
        self.last_stage: str | None = None
        # a round counter by the stage the screen shows: one more each time a later stage is read twice in a row
        # (one misread stage is no new round)
        self.round = 0
        self._round_stage: tuple[int, int] | None = None
        self._round_pending: tuple[int, int] | None = None

    def reset(self) -> dict[str, Any] | None:
        """Forget the game; returns its tallies (``tallies``), None when nothing was observed."""
        out = self.tallies() if self._tracks else None
        self._tracks = {}
        self.first_stage = self.last_stage = None
        self.round, self._round_stage, self._round_pending = 0, None, None
        return out

    def stage(self, stage: str | None) -> bool:
        """Note the stage a look read. True when it starts a new game (1-x after a later stage) that nothing
        else announced: the caller resets."""
        st = stage_tuple(stage)
        if st is None:
            return False
        last = stage_tuple(self.last_stage)
        if st[0] == 1 and last is not None and last[0] > 1:
            return True
        self.last_stage = stage
        if self.first_stage is None:
            self.first_stage = st
        if self._round_stage is None or st > self._round_stage:
            if self._round_stage is None or st == self._round_pending:
                self.round += 1
                self._round_stage, self._round_pending = st, None
            else:
                self._round_pending = st
        else:
            self._round_pending = None
        return False

    def observe(self, key: str, expected: bool, read: bool, stage: str | None = None, via: str | None = None) -> str | None:
        """One look at one reading. Returns "missing" when this look makes it missing, "back" when a missing
        reading is read, else None. Missing: never read in this game and expected ``miss_reads`` looks in a row
        (a reading with ``rounds`` > 1: that many looks in each of ``rounds`` rounds); or read earlier in this
        game and away that many looks in each of ``LOST_ROUNDS`` rounds since."""
        if not expected and not read:
            return None
        t = self._tracks.setdefault(key, _Track())
        t.expected += 1
        if read:
            t.seen += 1
            if via:
                t.via[via] = t.via.get(via, 0) + 1
            else:
                t.direct += 1
            was = t.missing
            t.run, t.since, t.missing = 0, None, False
            t.round_at, t.round_looks, t.full_rounds = None, 0, 0
            return "back" if was else None
        t.run += 1
        if t.run == 1:
            t.since = stage
        if t.round_at != self.round:
            t.round_at, t.round_looks = self.round, 0
        t.round_looks += 1
        if t.round_looks == self.miss_reads:
            t.full_rounds += 1
        info = BY_KEY[key]
        if t.seen:
            away = t.full_rounds >= max(LOST_ROUNDS, info.rounds)
        else:
            away = t.run >= self.miss_reads if info.rounds <= 1 else t.full_rounds >= info.rounds
        if not t.missing and away and info.announce:
            t.missing = True
            return "missing"
        return None

    def away(self, key: str) -> bool:
        """The reading's newest expected look did not give it (a run of misses is on)."""
        t = self._tracks.get(key)
        return t is not None and t.run > 0

    def conflict(self, key: str, on: bool, stage: str | None = None) -> str | None:
        """One look's check of a reading against what else the screen says (``on``: they disagree). Returns
        "conflict" at the first disagreement of this game, else None."""
        t = self._tracks.get(key)
        if not on:
            if t is not None:
                t.conflict_run, t.conflict_since = 0, None
            return None
        if t is None:
            t = self._tracks.setdefault(key, _Track())
        t.conflicts += 1
        t.conflict_run += 1
        if t.conflict_run == 1:
            t.conflict_since = stage
        return "conflict" if t.conflicts == 1 else None

    def missing(self) -> list[str]:
        return [r.key for r in READINGS if self._tracks.get(r.key) and self._tracks[r.key].missing]

    def summary(self) -> dict[str, Any] | None:
        """What the panel says: ``{"missing": [{key, since}], "derived": [{key, via}]}``, plus ``"conflicts":
        [{key, since}]`` when there is one; None when every reading is fine. ``derived``: a reading that was never
        read where it is written but got from another source ``miss_reads`` times (the level from the odds bar),
        for as long as it is being got (not once ``miss_reads`` looks in a row went without it).
        ``conflicts``: a reading that has disagreed with the rest of the screen for the last ``miss_reads`` looks.
        Changes only when a reading changes state."""
        missing, derived, conflicts = [], [], []
        for r in READINGS:
            t = self._tracks.get(r.key)
            if t is None:
                continue
            if t.conflict_run >= self.miss_reads:
                conflicts.append({"key": r.key, "since": t.conflict_since})
            if t.missing:
                missing.append({"key": r.key, "since": t.since})
            elif t.direct == 0 and sum(t.via.values()) >= self.miss_reads and t.run < self.miss_reads:
                derived.append({"key": r.key, "via": max(t.via, key=lambda k: t.via[k])})
        if not (missing or derived or conflicts):
            return None
        return {"missing": missing, "derived": derived, **({"conflicts": conflicts} if conflicts else {})}

    def tallies(self) -> dict[str, Any]:
        """Per reading ``{seen, expected}`` (+ ``direct`` and ``via`` when it was got another way, ``missing``
        when it is named, ``conflicts`` when looks disagreed with the rest of the screen): the game's record for
        the timeline."""
        out: dict[str, Any] = {}
        for r in READINGS:
            t = self._tracks.get(r.key)
            if t is None:
                continue
            row: dict[str, Any] = {"seen": t.seen, "expected": t.expected}
            if t.via:
                row.update(direct=t.direct, via=dict(t.via))
            if t.missing:
                row.update(missing=True, since=t.since)
            if t.conflicts:
                row.update(conflicts=t.conflicts)
            out[r.key] = row
        return out


def hud_observations(hud: Any, *, planning: bool = False, list_up: bool | None = None, screen_hp: bool | None = None,
                     offers_seen: int | None = None, first_stage: tuple[int, int] | None = None) -> list[Observation]:
    """What one HUD read (``perceive.HudState``) says about each HUD reading, with its witness.

    ``planning``: the client log says the planning phase is on (the bar is on screen whatever was read of
    it); ``list_up``: the player list is in view (None: by this frame's own witness, three other players' HP
    read in it; True: the caller says so); ``screen_hp``: whether the HP in ``hud`` was read from the screen in
    this look (False: filled in from an earlier look or a write); ``offers_seen``: augment offers detected in
    this game so far (None: not counted); ``first_stage``: the first stage this game was seen at."""
    bar = hud.bar()
    up = planning or any(bar.values())

    def beside(key: str) -> bool:  # another reading of the bar was read in this frame
        return planning or any(v for k, v in bar.items() if k != key)

    st = stage_tuple(hud.stage)
    obs: list[Observation] = [("stage", up, st is not None, None)]
    for key in ("gold", "odds", "shop"):
        obs.append((key, beside(key), bar[key], None))
    obs.append(("xp", beside("xp") and not (hud.level is not None and hud.level > XP_LEVEL_MAX), bar["xp"], None))
    via = hud.level_source if hud.level is not None and hud.level_source not in (None, "badge", "badge?") else None
    obs.append(("level", beside("level"), hud.level is not None, via))
    kept = hud.hp is not None and screen_hp is False  # filled in, not read in this look
    listed = hud.others_seen >= HP_MIN_OTHERS if list_up is None else bool(list_up)
    obs.append(("hp", listed, hud.hp is not None, "kept" if kept else None))
    obs.append(("streak", up and st is not None and st >= STREAK_FROM, hud.streak is not None, None))
    if offers_seen is not None:
        watched = first_stage is not None and first_stage <= OFFER_SEEN_FROM
        obs.append(("offer", up and watched and st is not None and st >= AUGMENT_FROM, offers_seen > 0, None))
    return obs


def round_on_screen(hud: Any) -> bool:
    """The frame shows a round of a game: the stage and two readings of the bottom bar."""
    return stage_tuple(hud.stage) is not None and sum(hud.bar().values()) >= 2


def game_observation(hud: Any, log_game: bool) -> Observation:
    """The client log as a reading: expected while the screen shows a round of a game (``round_on_screen``),
    read when the log names a game in progress (``log_game``: TFT.log could be read and has one)."""
    return ("log", round_on_screen(hud), bool(log_game), None)


def marks_observation(stage: Any, marks: dict[str, Any] | None, planning: bool = False) -> Observation:
    """The next-opponent marks (``vision.read_opponent_marks``'s result): expected in the planning phase
    (``planning``: the client log, or the caller, says so; the marks go when the fight starts) of a round with a
    player fight while the player list is readable (``list_visible``); read when at least one player is marked.
    On 44 saved round-start frames with the list readable before a player fight, 43 had a mark (the other one is
    under the team planner)."""
    st = stage_tuple(stage)
    pvp = st is not None and st >= (2, 1) and st[1] in PVP_ROUNDS
    return ("marks", planning and pvp and bool((marks or {}).get("list_visible")), bool((marks or {}).get("value")), None)


def reader_observation(key: str, result: dict[str, Any] | None, expected: bool) -> Observation:
    """A ``cloudpeak.vision`` reader's result as an observation: read when it has a value."""
    return (key, expected, bool(result) and result.get("value") is not None, None)

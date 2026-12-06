"""What the gold on the HUD says about the units in hand: purchases it confirms and sales it shows.

The client log names every purchase (``clientlog``: the purchase voice line) but no sale, so a unit bought and sold
again stayed "maybe on the bench" for the round after (the game of 2026-11-30: Elise bought at 2-6 and sold, and the
strip said 「换上 伊莉丝」 at 2-7 - bought in the fight of 2-6, after the write). The loop reads the HUD about once a
second (``LiveMonitor._tick``), gold included; in a planning and in a fight (the bench can be bought into and sold
from in both) the gold moves by what the player does - a purchase, a reroll (-2), experience (-4), a sale (+ the
unit's sell value) - and by the sources listed at ``LOOT_AFTER``.

* ``GoldWatch`` (live) keeps the reads of the game in progress as records - one per change of stage, gold or level,
  one after a pause in the reads, and one every ``HEARTBEAT_S`` while nothing changes - each with ``since``: the time
  of the read before it, which showed the previous record's values. The records go to the timeline (type "gold"), so
  the replay has exactly what live had.
* ``purchase_checks``: a purchase from the log is confirmed when the gold fell by at least what the log's purchases
  of those seconds cost (the purchase's own cost included), from the last read ``EARLY_S`` before its stamp to a read
  up to ``CONFIRM_S`` after it, in the same round. Read all through, the gold never rising, and not confirmed: it stays
  in the ledger but is not offered for the board (``Holdings.near``). Not read then (the game off screen, an offer up,
  a recording made before the gold was kept), or the gold rose in those seconds (a sale in the same second takes up
  the drop): the gold cannot tell, it counts as before.
* ``gold_rises``: two reads in a row (``GAP_S`` apart at most) of one phase of the log (a planning, a fight), same
  round and level, where the gold rose, with what else may have moved it between them: the log's purchases that may have shown there, rerolls
  (what the shop showed before and after, ``rerolled``), experience (the XP bar).
* ``attribute`` (the panel knows what may be in hand, ``panel.hand_pieces``): every way to explain the rise as the
  sale of one or two pieces, by the sell rule (``sell_value``), with those rerolls and that experience
  (``explanations``). A unit is sold for sure only when every way sells it; the units of the other ways are maybe sold
  ("unsure"). What may be in hand counts the units bought before the round before as a way too (maybe still on the
  bench), and three pieces merged by the log's star-up as the piece they made. Not counted, so a rise can still be
  taken for the wrong sale: units the log never names - a carousel pick, a PvE drop, an augment's or a duplicator's
  unit - kept on the bench and sold.

Measured on six recorded games (the four of 2026-11-26, the one of 2026-11-29 and the game of 2026-11-30; 133
shop-tracker purchases - the first HUD read that showed a purchase's gold drop - matched to the log's purchase line of
the same unit): the read came 0-2.48 s after the log's stamp for 120 of them (median 1.14 s), 2.5-4.12 s for 11, 6.3 s
for one, and one read 0.19 s before the stamp. Those times are taken after the screen read, which took 0.6 s a look in
the game of 2026-11-30 (perf records: tick 620-670 ms on average, 291-302 ticks per 300 s, so a look about once a
second).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from .econ import CAROUSEL_ROUND, GOLD_PER_BUY, REROLL_COST, WIN_GOLD, XP_PER_BUY

# Two reads further apart than this are not consecutive (an offer, a carousel, the game covered or hidden): the loop
# looks about once a second (perf records of the game of 2026-11-30: 291-302 ticks per 300 s).
GAP_S = 2.5
# The HUD may show a purchase this long before the log's stamp: one read was taken after the screen read 0.19 s
# before the stamp, i.e. its frame about 0.8 s before it (a screen read took 0.6 s); 1 s covers it.
EARLY_S = 1.0
# The reads up to this long after a purchase's stamp may show its gold: 132 of the 133 matched purchases showed by
# 4.12 s (the first read that showed the drop, after the screen read); one took 6.3 s and would stay unconfirmed.
CONFIRM_S = 4.5
# A rise is judged once the log has had this long to name the purchases of its seconds (as CONFIRM_S).
SETTLE_S = CONFIRM_S
# While the gold stays the same a record is still made this often, so the records show that the HUD was being read
# (a purchase the gold did not move is then "unconfirmed", not "unread"): about 360 records in a 30-minute game.
HEARTBEAT_S = 5.0
# Between two reads (about a second apart, GAP_S at most) a rise is explained with at most this many rerolls (a fast
# roll-down: several presses a second), and the purchases that may have shown their drop there are summed in every
# combination up to this many (the opening batch of the game of 2026-11-30: five purchase lines in 1.3 s).
MAX_ROLLS = 3
MAX_INFLIGHT = 6
# The log's phases (TFT.log "Phase[ETFTPhaseType::...]"), each logged as the phase it names ends. In the game of
# 2026-11-30 every write of the end-of-game file (2-28 of its 31) came within 0.01 s of a PlanningDeparture, i.e. as
# the fight began, and of its 40 purchases 26 came after a CombatDeparture (planning), 7 after a DraftDeparture (the
# planning after a carousel) and 7 after a PlanningDeparture (in the fight: units can be bought and sold from the
# bench while it is on) - fix/timing.py of the work of 2026-11-30.
PLANNING_AFTER = ("CombatDeparture", "DraftDeparture")  # the planning is on
COMBAT_AFTER = "PlanningDeparture"  # the fight is on

# Gold that is not a sale (set data 19, data/sets/19/setdata.json, read 2026-11-30, and the game rule,
# https://wiki.leagueoflegends.com/en-us/TFT:Gold read 2026-11-30):
# * the round's income, interest and streak gold: "at the beginning of each planning phase" (the rule). The HUD's
#   stage changes 2-7 s after the log's phase (the round's second read with the new stage, the decision point, came
#   3.3-7.8 s after the CombatDeparture in the plain rounds of the game of 2026-11-30); whether the income shows in
#   the same read as the new stage is not measured, so a rise from the log's planning on until one read after the
#   first that shows the new stage is only a maybe ("round_start");
# * the PvP win: "After winning a PvP round, gain an additional 1" (the rule; whether in the fight or with the next
#   round's income is not said, nor measured): in a PvP fight a rise may be it (``WIN_GOLD`` as another way);
# * an augment pick: 115 of the 367 augments give gold, most of them at once ("立刻获得 4 金币", 四分之四拍) - the
#   offer is on screen then, the loop reads no HUD while it is, so the reads around a pick are not consecutive (GAP_S);
# * a level-up: 后期专家 (27 gold at level 9), 生日礼物 (1 gold per level) - a rise with the level changing is skipped;
# * dropped gold picked up: the loot of the PvE rounds (1-2..1-4 and x-7, econ.PVE_ROUND; 迅捷蟹派对 adds loot),
#   and gold dropped in a fight (恶意货币化, 是我，宝贝！, 皮纳塔) - picked up in the planning after the fight. The
#   gold alone cannot tell such a pickup from a sale, so in a PvE fight and the planning right after it
#   (``loot_round``) a rise only marks the units it could be unsure ("loot"), it takes none out;
# * the carousel (x-4): no rise in it is judged (砍价高手's gold comes with it); the encounters' gold (金币订阅) comes at
#   a stage's start, with the income.
LOOT_AFTER = ((1, 2), (1, 3), (1, 4))  # stage 1's PvE rounds; from stage 2 on, every x-7 (econ.PVE_ROUND)
# Augments (set 19, by their descriptions in data/sets/19/setdata.json, read 2026-11-30) that once picked bring gold
# in a planning or a fight, not at the pick nor only with a round's or a stage's start (the income: "round_start"):
# fights' drops and wins (恶意货币化, 是我，宝贝！, 皮纳塔, 有用之材, 舞蹈派对, 弑君突刺, 化痛苦为激情, 存心失利, 克隆,
# 基础装备大冒险, 高瞻远瞩, 千刀万剐, 一波带走俩), stealing (金字塔骗局), the 经纪人's buffs (生涯规划), an anvil opened (锻造器套娃),
# an artifact or item that makes gold (闪若金鳞, 金霖龙), and 作弊码 (its reward is not said: the game of 2026-11-30 had
# it). With one of them picked a rise is only a maybe ("augment"). Not here: the gold at a level-up (后期专家, 生日礼物:
# a level change is not judged), at 3-3 (资本利得: taken as the round's start).
GOLD_AUGMENTS = frozenset({
    "DA_19_PyramidScheme", "DA_19_PyramidScheme_Level2", "DA_19_PyramidScheme_Level3", "DA_19_PyramidScheme_Level4",
    "DA_19_PyramidScheme_Level6", "DA_19_PyramidScheme_Level7", "DA_19_PyramidScheme_Level8",
    "DA_Augment19_Manager_ManagementTrack", "DA_Augment19_Manager_ManagementTrackPlus", "DA_CalculatedLoss",
    "DA_Choreographer19_DanceParty", "DA_Cloning", "DA_ComponentQuest", "DA_GoodForSomethingI", "DA_ItsMeBaby",
    "DA_Kingslayer", "DA_MaliciousMonetization", "DA_Pinata", "DA_TheGoldenDragon", "DA_TrueDamage19_PainIntoPassion",
    "DA_Swiftstriker19_DeathByAThousandCuts", "DA_SpeedyDoubleKill", "DA_NestingAnvils", "DA_NestingAnvilsPlus",
    "DA_AllThatShimmers", "DA_AllThatShimmers+", "DA_CheatCode", "DA_CheatCodeGold", "DA_CheatCodePrismatic",
    "DA_FutureFocused",
})
# Augments that give free rerolls (a shop rerolled for no gold): 四分之四拍, 四分之三拍, DD街区(+), 存心失利, 大买特买, 投资+/++,
# 认知过载; and XP for no gold (遥遥领先, 物尽其用(+)): with one picked, a reroll the shop shows may have cost nothing and
# the XP bar's gain may not be bought.
FREE_REROLL_AUGMENTS = frozenset({"DA_FourFourTime", "DA_ThreeFourTime", "DA_TradeSector", "DA_TradeSectorPlus", "DA_CalculatedLoss",
                                  "DA_ShoppingSpree", "DA_InvestedPlus", "DA_InvestedPlusPlus", "DA_CognitiveOverload"})
FREE_XP_AUGMENTS = frozenset({"DA_GoingLong", "DA_Slammin", "DA_SlamminPlus"})
NOTE_UNSURE = "金币涨的数对得上它的卖价，可能已卖掉（也对得上卖别的、刷新或买经验抵掉一部分，或是别处来的金币，定不了）"


def sell_value(cost: int, star: int = 1) -> int:
    """Gold a unit sells for (game rule, patch V10.12, https://wiki.leagueoflegends.com/en-us/TFT:Gold read
    2026-11-30): a 1-star or 1-cost unit sells for all it cost, any other for 1 gold less (2-star 3-cost: 8). Not
    checked in set 19 (no recording has the gold of a sale): the timeline's "sale" records of the next live games
    can check it, a 2-star's above all."""
    copies = 3 ** (max(1, int(star)) - 1)
    return cost * copies if star <= 1 or cost == 1 else cost * copies - 1


def _stage(text: Any) -> tuple[int, int] | None:
    from .econ import parse_stage

    return parse_stage(text) if text else None


def is_pvp(stage: tuple[int, int]) -> bool:
    from .econ import is_pvp as pvp

    return pvp(stage)


def loot_round(stage: Any) -> bool:
    """The planning right after a PvE fight (1-3, 1-4, 2-1, then 3-1, 4-1 ...): its loot is picked up now."""
    from .econ import PVE_ROUND, next_round

    s = _stage(stage)
    if s is None:
        return False
    return any(next_round(p) == s for p in LOOT_AFTER) or (s[0] >= 3 and next_round((s[0] - 1, PVE_ROUND)) == s)


# ------------------------------------------------------------------ the reads


@dataclass
class GoldWatch:
    """The HUD's gold reads of the game in progress, as records (see the module docstring); ``look`` returns the
    record a read makes (to be written to the timeline), else None. Each record also says what the shop and the XP
    bar showed of the seconds since the read before it (``since``): ``rolled`` (the shop was rerolled: ``rerolled``;
    None when the shops were not read well enough to tell) and ``xp_gain`` (the XP bar's gain at the same level and
    the same need; None when not read)."""

    game: Any = None
    records: list[dict[str, Any]] = field(default_factory=list)
    last: tuple[float, str, int, Any] | None = None  # (at, stage, gold, level) of the last read with stage and gold
    last_shop: Any = None  # the shop and XP bar of that read
    last_xp: Any = None

    def look(self, game: Any, at: float, stage: Any, gold: Any, level: Any = None, shop: Any = None,
             xp: Any = None) -> dict[str, Any] | None:
        if game != self.game:
            self.game, self.records, self.last, self.last_shop, self.last_xp = game, [], None, None, None
        if game is None or not stage or not isinstance(gold, int) or isinstance(gold, bool):
            return None
        last, self.last = self.last, (float(at), str(stage), int(gold), level)
        shop0, xp0, self.last_shop, self.last_xp = self.last_shop, self.last_xp, shop, xp
        if (last is not None and last[1:] == (str(stage), int(gold), level) and at - last[0] <= GAP_S
                and self.records and at - self.records[-1]["at"] < HEARTBEAT_S):
            return None
        rec = {"at": round(float(at), 3), "stage": str(stage), "gold": int(gold), "level": level,
               "since": round(last[0], 3) if last is not None else None,
               "rolled": rerolled(shop0, shop) if last is not None else None,
               "xp_gain": xp_gain(xp0, xp) if last is not None and last[3] == level else None}
        self.records.append(rec)
        return rec


def rerolled(before: Any, after: Any) -> bool | None:
    """Two shops read one after the other: True when two or more slots named in both differ (a reroll replaces every
    slot; a purchase only empties one: ``recommend.PurchaseTracker`` reads a reroll the same way), False when two or
    more are named in both and at most one differs, None when fewer are named in both (the shop closed, as it often
    is in a fight, or not read)."""
    if not isinstance(before, (list, tuple)) or not isinstance(after, (list, tuple)):
        return None
    both = [(x, y) for x, y in zip(before, after) if x and y]
    if len(both) < 2:
        return None
    return sum(1 for x, y in both if x != y) >= 2


def xp_gain(before: Any, after: Any) -> int | None:
    """The XP bar's gain between two reads of one level (``[current, needed]`` each), None when either was not read,
    the need differs or the bar went down (a misread)."""
    ok = lambda v: isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(n, int) for n in v)  # noqa: E731
    if not (ok(before) and ok(after)) or before[1] != after[1] or after[0] < before[0]:
        return None
    return int(after[0] - before[0])


RECORD_KEYS = ("at", "stage", "gold", "level", "since", "rolled", "xp_gain")


def records_from(timeline: Iterable[dict[str, Any]], lo: float, hi: float) -> list[dict[str, Any]] | None:
    """The "gold" records of a recorded timeline read between ``lo`` and ``hi`` (one game), in order; None when the
    timeline has none there (recorded before live kept them)."""
    out = [{k: e.get(k) for k in RECORD_KEYS} for e in timeline
           if e.get("type") == "gold" and isinstance(e.get("at"), (int, float)) and lo <= e["at"] <= hi]
    return sorted(out, key=lambda r: r["at"]) or None


def _value_at(records: Sequence[dict[str, Any]], t: float) -> dict[str, Any] | None:
    """The record whose values the last read at or before ``t`` showed (None: no read before ``t``)."""
    hit = None
    for r in records:
        if r["at"] > t:
            break
        hit = r
    return hit


def _read_through(records: Sequence[dict[str, Any]], lo: float, hi: float, now: float) -> bool | None:
    """The HUD's gold was read all through ``lo``..``hi`` (no pause longer than ``GAP_S``): True / False, or None
    while that cannot be told yet (the last record is too recent for the next one to be due)."""
    if not records or records[0]["at"] > lo:
        return False
    for r in records[1:]:
        since = r.get("since")
        if isinstance(since, (int, float)) and r["at"] - since > GAP_S and since < hi and r["at"] > lo:
            return False  # a pause inside the window
    last = records[-1]["at"]
    if last >= hi:
        return True
    if now <= last + HEARTBEAT_S + GAP_S:
        return None  # the next record (a change or the heartbeat) is not due yet
    return False  # no record since, not even the heartbeat: the reads stopped after the last one


# ------------------------------------------------------------------ purchases


def purchase_checks(records: Sequence[dict[str, Any]] | None, events: Sequence[dict[str, Any]], costs: dict[str, int],
                    now: float) -> list[dict[str, Any]]:
    """Each log purchase (``events``: the ledger's, set-data ids, with ``ts``) with what the gold says of it:
    ``[{ts, unit, cost, status, before, after}]``. ``status``: "confirmed"; "pending" (not yet, ``CONFIRM_S`` has not
    passed); "unconfirmed" (the gold was read around it, never rose, and did not fall by its cost); "unread" (no gold
    read in the seconds before it, or the reads stopped as it was made - the game not on screen, an offer, nothing
    recorded - or the gold rose in those seconds: the gold cannot tell, it counts as before)."""
    buys = sorted((e for e in events if e.get("kind") == "purchase" and isinstance(e.get("ts"), (int, float))), key=lambda e: e["ts"])
    records = list(records or [])
    out = []
    for p in buys:
        t, cost = float(p["ts"]), int(costs.get(p["unit"]) or 0)
        row = {"ts": t, "unit": p["unit"], "cost": cost, "status": "unread", "before": None, "after": None, "seen": None}
        out.append(row)
        ref = t - EARLY_S
        before = _value_at(records, ref)
        if before is not None:
            for r in records:
                if r["at"] <= before["at"] or r["at"] <= ref:
                    continue
                if r["at"] > t + CONFIRM_S or r["stage"] != before["stage"]:
                    break
                spent = sum(int(costs.get(q["unit"]) or 0) for q in buys if ref < q["ts"] <= max(r["at"], t))
                if cost > 0 and before["gold"] - r["gold"] >= spent:
                    row.update(status="confirmed", before=before["gold"], after=r["gold"], seen=r["at"])
                    break
        if row["status"] == "confirmed" or before is None:  # no read before it (none recorded): the gold cannot tell
            continue
        read = _read_through(records, before["at"], t + CONFIRM_S, now)
        if now < t + CONFIRM_S or read is None:
            row["status"] = "pending"
        elif read and not _rose(records, before["at"], t + CONFIRM_S):
            row["status"] = "unconfirmed"
        # else the gold rose in those seconds: a sale (or another source) may have taken up the drop, it cannot tell
    return out


def _rose(records: Sequence[dict[str, Any]], lo: float, hi: float) -> bool:
    """The gold rose from one record to the next somewhere in ``lo``..``hi``."""
    return any(a["gold"] < b["gold"] for a, b in zip(records, records[1:]) if lo <= a["at"] and b["at"] <= hi)


def confirmed_counts(checks: Sequence[dict[str, Any]]) -> dict[str, int]:
    """Purchases per unit the gold confirmed, or that it could not judge (nothing recorded: as before)."""
    out: dict[str, int] = {}
    for c in checks:
        if c["status"] in ("confirmed", "unread"):
            out[c["unit"]] = out.get(c["unit"], 0) + 1
    return out


# ------------------------------------------------------------------ rises


def _phase(events: Sequence[dict[str, Any]], t: float) -> dict[str, Any] | None:
    """The log's phase event in force at ``t`` (the last at or before it), None before the first."""
    hit = None
    for e in events:
        if e.get("kind") == "phase" and isinstance(e.get("ts"), (int, float)):
            if e["ts"] > t:
                break
            hit = e
    return hit


def _round_started(records: Sequence[dict[str, Any]], began: float) -> float | None:
    """When the HUD first showed the stage of the planning the log began at ``began``: the first record from then on
    whose stage is not that of the last record before (None: not yet)."""
    old = None
    for r in records:
        if r["at"] < began:
            old = r["stage"]
        elif r["stage"] != old:
            return float(r["at"])
    return None


def misreads(records: Sequence[dict[str, Any]], buys: Sequence[dict[str, Any]]) -> set[int]:
    """The records (their index) that are a single read of another number between reads of the same (the read
    before it showed the record before it, ``since``; the read after it is the next record), all of one round and
    consecutive (``GAP_S``), with no purchase stamped from ``CONFIRM_S`` before the read before it to ``EARLY_S``
    after the read after it: a misread of the number, up (18 -> 26 -> 18) or down (18 -> 10 -> 18), so neither of its
    two pairs is a rise."""
    out = set()
    for k in range(1, len(records) - 1):
        p, b, c = records[k - 1], records[k], records[k + 1]
        since = b.get("since")
        if (b["gold"] != p["gold"] == c["gold"] and p["stage"] == b["stage"] == c["stage"]
                and isinstance(since, (int, float)) and b["at"] - since <= GAP_S and c.get("since") == b["at"]
                and c["at"] - b["at"] <= GAP_S
                and not any(since - CONFIRM_S < q["ts"] <= c["at"] + EARLY_S for q in buys)):
            out.add(k)
    return out


def gold_rises(records: Sequence[dict[str, Any]] | None, events: Sequence[dict[str, Any]], checks: Sequence[dict[str, Any]],
               now: float, picks: Sequence[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The rises of the gold a sale may explain: ``[{at, since, stage, phase, before, after, surplus, surpluses,
    rolls, xp, win, flags}]``. Two reads whose gold rose are judged when they are consecutive (``GAP_S``), of one
    round and level, inside one phase of the log - a planning (``PLANNING_AFTER``) or a fight (``COMBAT_AFTER``:
    ``phase`` "combat", only the bench can be sold then) - not of a carousel, the log has had ``SETTLE_S`` since, and
    neither is a single read of another number between two of the same (``misreads``).

    What else moved the gold between the two reads, as far as it can be told:
    * the log's purchases that may have shown their drop in those seconds (stamped from ``CONFIRM_S`` before the
      first read to ``EARLY_S`` after the second; a confirmed one only when the read that showed its drop is the
      second): ``surplus`` = the rise + those the gold showed there, ``surpluses`` = the rise + every sum of them
      the gold may have shown there (``surplus`` among them);
    * ``rolls``: rerolls (2 gold each) - none when the shop read before and after shows none (``rerolled``), else
      1-``MAX_ROLLS`` (rerolled; from 0 with an augment of ``FREE_REROLL_AUGMENTS`` picked) or 0-``MAX_ROLLS``
      (not read);
    * ``xp``: experience bought (4 gold each) - what the XP bar's gain shows (up to it with an augment of
      ``FREE_XP_AUGMENTS`` picked), else 0 or 1;
    * ``win``: the PvP win's gold, in a PvP fight (``WIN_GOLD``, else 0);
    * ``flags``: gold that is not a sale and of no known amount - "loot" (a PvE fight, the planning right after one:
      ``loot_round``), "round_start" (the income of a planning that had just begun, ``_round_started``), "augment"
      (an augment of ``GOLD_AUGMENTS`` picked in this round or before: ``picks``, ``AugmentPicks.view``'s, with
      ``id`` and ``stage``; one without a stage counts from the start)."""
    if not records:
        return []
    buys = [e for e in events if e.get("kind") == "purchase" and isinstance(e.get("ts"), (int, float))]
    by_buy = {(float(c["ts"]), c["unit"]): c for c in checks}
    blips = misreads(records, buys)
    picked = [(_stage(p.get("stage")), p.get("id") or p.get("augment_id")) for p in picks or [] if isinstance(p, dict)]
    out = []
    for k, (a, b) in enumerate(zip(records, records[1:])):
        if k in blips or k + 1 in blips:
            continue  # one read of another number and back at once, nothing bought: a misread, not a sale
        since = b.get("since")
        if not isinstance(since, (int, float)) or b["at"] - since > GAP_S or since < a["at"] or now < b["at"] + SETTLE_S:
            continue
        if b["gold"] <= a["gold"] or b["stage"] != a["stage"] or b.get("level") != a.get("level"):
            continue
        ph = _phase(events, since)
        stage = _stage(b["stage"])
        if (ph is None or _phase(events, b["at"]) is not ph or ph.get("phase") not in PLANNING_AFTER + (COMBAT_AFTER,)
                or stage is None or stage == (1, 1) or (stage[0] >= 2 and stage[1] == CAROUSEL_ROUND)):
            continue
        fight = ph.get("phase") == COMBAT_AFTER
        flags = []
        if (fight and not is_pvp(stage)) or (not fight and loot_round(b["stage"])):
            flags.append("loot")
        if not fight:
            shown_at = _round_started(records, float(ph["ts"]))
            if shown_at is None or since <= shown_at:
                flags.append("round_start")
        held = {aug for at, aug in picked if at is None or at <= stage}  # picked in this round or before
        if held & GOLD_AUGMENTS:
            flags.append("augment")
        rise = b["gold"] - a["gold"]
        shown, maybe = 0, []
        for q in buys:
            if not since - CONFIRM_S < q["ts"] <= b["at"] + EARLY_S:
                continue
            c = by_buy.get((float(q["ts"]), q.get("unit"))) or {}
            paid = int(c.get("cost") or 0)
            if c.get("status") == "confirmed" and c.get("seen") is not None:
                if since < c["seen"] <= b["at"]:
                    shown += paid
            elif paid > 0:
                maybe.append(paid)
        sums = {0}
        for c in maybe[:MAX_INFLIGHT]:
            sums |= {x + c for x in sums}
        rolled = b.get("rolled")
        free = bool(held & FREE_REROLL_AUGMENTS)
        rolls = [0] if rolled is False else list(range(1 if rolled and not free else 0, MAX_ROLLS + 1))
        g = b.get("xp_gain")
        xp = [0, 1] if not (isinstance(g, int) and g % XP_PER_BUY == 0) else (
            list(range(g // XP_PER_BUY + 1)) if held & FREE_XP_AUGMENTS else [g // XP_PER_BUY])
        out.append({"at": b["at"], "since": since, "stage": b["stage"], "phase": "combat" if fight else "planning",
                    "before": a["gold"], "after": b["gold"], "surplus": rise + shown, "surpluses": sorted(rise + shown + x for x in sums),
                    "rolls": rolls, "xp": xp, "win": [0, WIN_GOLD] if fight and is_pvp(stage) else [0], "flags": flags})
    return out


# ------------------------------------------------------------------ which unit


def explanations(rise: dict[str, Any], classes: dict[tuple[str, int, bool], tuple[int, int]]) -> set[tuple[tuple[str, int, bool], ...]]:
    """Every way the rise is the sale of one or two pieces of ``classes`` ({(id, star, on the board): (sell value,
    pieces)}): its ``surpluses``, less the PvP win's gold of ``win``, plus 2 per reroll of ``rolls`` and 4 per
    experience of ``xp``, made of their sell values. ``()``: no sale at all (a surplus the win, the rerolls and the
    experience alone make 0, or one of ``flags``: gold of no known amount)."""
    targets = {s - w + REROLL_COST * k + GOLD_PER_BUY * m for s in rise["surpluses"] for w in rise.get("win") or [0]
               for k in rise["rolls"] for m in rise["xp"]}
    out: set[tuple[tuple[str, int, bool], ...]] = {()} if rise.get("flags") else set()
    keys = sorted(classes)
    by_value: dict[int, list[tuple[tuple[str, int, bool], ...]]] = {}
    for i, k1 in enumerate(keys):
        v1, n1 = classes[k1]
        by_value.setdefault(v1, []).append((k1,))
        for k2 in keys[i:]:
            if k1 != k2 or n1 >= 2:
                by_value.setdefault(v1 + classes[k2][0], []).append((k1, k2))
    for v in targets:
        if v == 0:
            out.add(())
        out.update(by_value.get(v, ()))
    return out


def attribute(rises: Sequence[dict[str, Any]], pieces: Sequence[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Each rise -> the units it may be the sale of, from ``pieces`` (``[{id, value, since, kind: "board" | "prev"
    | "bought" | "old", star}]``: what may be in hand and from when; "old": bought before the round before began,
    not counted as in hand but maybe still on the bench, so its sale is another way to explain a rise). A unit is
    sold for sure only when every way to explain the rise (``explanations``) sells it; the other units of them are
    only maybe sold. -> (the rises with ``units`` (every unit a way names), ``sold`` (those sold for sure, as
    [id, star, on the board]), ``sure`` (sold for sure and nothing else named) and ``why`` ("sold", "ambiguous",
    the first flag, "no_match"), the pieces left)."""
    left = [dict(p) for p in pieces]
    out = []
    for r in sorted(rises, key=lambda r: r["at"]):
        avail = [p for p in left if p["since"] < r["since"] and not (r.get("phase") == "combat" and p["kind"] == "board")]
        classes: dict[tuple[str, int, bool], tuple[int, int]] = {}
        for p in avail:
            key = (p["id"], int(p["star"]), p["kind"] == "board")
            classes[key] = (int(p["value"]), classes.get(key, (0, 0))[1] + 1)
        ways = explanations(r, classes)
        row = dict(r, units=[], sold=[], sure=False, why="no_match")
        if ways:
            counts = [Counter(w) for w in ways]
            sure = counts[0]
            for c in counts[1:]:
                sure &= c
            named = sorted({k[0] for w in ways for k in w})
            sold = sorted(sure.elements())
            for key in sold:  # an old piece first: the unit stays maybe in hand while a piece of it is left
                cands = [p for p in avail if (p["id"], int(p["star"]), p["kind"] == "board") == key and p in left]
                cands.sort(key=lambda p: (p["kind"] != "old", -p["since"]))
                if cands:
                    left.remove(cands[0])
            only = {k[0] for k in sold}
            row.update(units=named, sold=[list(k) for k in sold], sure=bool(sold) and set(named) == only,
                       why="sold" if sold and set(named) == only else (r["flags"][0] if r.get("flags") else "ambiguous"))
        out.append(row)
    return out, left

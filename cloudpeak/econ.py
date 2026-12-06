"""Economy panel: the target comp's levelling plan, next-round income, lobby pressure, lose-streak ops, encounters,
and the fast-9 ("九五") route hint.

Everything here is a pure function over plain data: a :class:`~cloudpeak.perceive.HudState`, the
``state["match"]`` content dict, :class:`~cloudpeak.models.SetData`, and a target comp taken from the Blitz
bundle (``strategy``: level per stage, gold rolled per level) or the MetaTFT bundle (``levelling`` label).
No file or network I/O. :func:`econ_state` is the panel entry point; the level/roll/save call itself is
:func:`cloudpeak.advisor.econ_call`, which uses the helpers here. :func:`fast9_hint` (a heuristic) says whether
a fast-9 line is open from your gold, HP, streak and board rank, and lists the fast_9 / fast_10 comps.

Game-rule numbers (income, interest, streak gold, damage per loss) are module constants with their source.
None of them was read from a Set 19 client; the comments say which ones the local recordings agree with.
"""

from __future__ import annotations

import re
import statistics
from typing import Any, Callable, Iterable

from .perceive import HudState

Stage = tuple[int, int]

# ---------------------------------------------------------------- round structure
# Stage 1 has planning rounds 1-2..1-4 (PvE minions). From stage 2 on, rounds run x-1..x-7: x-4 is the shared
# carousel (no planning phase and no income: no decision point in logs/timeline is ever an x-4, and a
# recorded game of 2026-11-21 went 3-3 59 gold -> 3-5 70 gold, i.e. one income of 5 + 5 interest + 1 streak) and x-7 is a PvE
# round (no player damage; the loot is random and not forecast here).
CAROUSEL_ROUND = 4
PVE_ROUND = 7
LAST_ROUND = 7
MAX_ROUNDS = 60  # guard for forward simulations (stage 2-1 to 9-7 is under 60 planning rounds)

# ---------------------------------------------------------------- income rules
# Source for this block: https://wiki.leagueoflegends.com/en-us/TFT:Gold (read 2026-11-24), "Income" section.
# Not verified in a Set 19 client. Local check (a recorded game of 2026-11-21, logs/timeline): 3-2 49 -> 3-3 59 and
# 3-3 59 -> 3-5 70 while losing every round = 5 base + 4/5 interest + 1 streak gold, which fits the table.
BASE_INCOME = 5  # passive gold at the start of every planning round from 2-2 on
EARLY_INCOME = {(1, 2): 2, (1, 3): 2, (1, 4): 3, (2, 1): 4}  # the early rounds pay less
INTEREST_STEP = 10  # +1 gold per 10 gold held at the end of the planning phase ...
INTEREST_CAP = 5  # ... at most +5 (augments can change this; not modelled)
WIN_GOLD = 1  # +1 after winning a PvP round
# Streak gold by streak length, win or loss: 3-4 -> +1, 5 -> +2, 6+ -> +3 (thresholds start at 3 since patch 14.1).
STREAK_GOLD = ((6, 3), (5, 2), (3, 1))
REROLL_COST = 2  # gold per shop refresh (same wiki page; unchanged for many sets)
XP_PER_BUY = 4  # XP per 4-gold purchase
GOLD_PER_BUY = 4
PASSIVE_XP = 2  # free XP per planning round (logs/timeline: 3-3 2/20 -> 3-5 4/20 with no gold spent)

# ---------------------------------------------------------------- damage rules
# Loss damage = stage base damage + 1 per surviving enemy unit. Base by stage: the patch 14.8 table
# (0/2/5/8/10/12/17, https://www.tacter.com/tft/guides/new-player-damage-system-tft-set-11-patch-148-de50e615)
# with Riot's patch 16.1 change, stage 3 5 -> 6 and stage 4 8 -> 7
# (https://teamfighttactics.leagueoflegends.com/en-us/news/game-updates/teamfight-tactics-patch-16-1, read 2026-11-24).
# The PBE HUD in logs/timeline shows 16.1's XP table (7->8 needs 60, 9->10 needs 68), so 16.1-era rules still
# apply. Stage 5/6 are NOT verified: the League wiki lists 9/11 there. Stage 7+ is 17.
STAGE_DAMAGE = {1: 0, 2: 2, 3: 6, 4: 7, 5: 10, 6: 12}
LATE_STAGE_DAMAGE = 17
# Share of the winner's board still alive when you lose (estimate). From the five losses in a recorded game of 2026-11-21
# with HP read before and after (logs/timeline): 8, 8, 10 in stage 3 and 9, 8 in stage 4, i.e. 2, 2, 4, 2, 1
# survivors of a ~6-7 unit board with STAGE_DAMAGE; the mean share is 0.35.
SURVIVOR_SHARE = 0.35

# ---------------------------------------------------------------- pressure thresholds
# These replace advisor.LOW_HP = 40 and CRITICAL_HP = 20. At stage 4 one loss costs about 7 + 0.35 * 7 = 9.5,
# so 20 HP is 2 losses and 40 HP is 4 losses: the same thresholds there, but they now scale with the stage.
ALL_IN_LOSSES = 2  # can take this many losses or fewer: roll everything now
LOW_LOSSES = 4  # this many or fewer: stop greeding interest, roll to stabilise
ALL_IN_MIN_GOLD = 10  # below 5 rerolls an all-in is not worth calling (the old CRITICAL rule's gold floor)
LOW_ROLL_MIN_GOLD = 20  # the old LOW rule's gold floor
WEAK_RANK = 2  # bottom-2 board strength in the lobby: go all-in one loss earlier
WINNING_STREAK = 2  # winning 2+ in a row shows the board wins now: all-in one loss later (mirror of WEAK_RANK)

# ---------------------------------------------------------------- lose-streak rules
LOSE_STREAK_MIN = 2  # the advice starts once you have lost 2 in a row (streak gold starts at 3)
LOSE_STREAK_DEFAULT_STOP = (3, 5)  # without a comp plan, stop by 3-5 (a rule set by hand, not measured: most comps spend at 4-1)
# HP to keep when the streak ends: enough for this many losses from the stop round on, while you stabilise.
LOSE_STREAK_RESERVE_LOSSES = 4
# A plan that reaches level 7 by this round wants early board strength; a deliberate lose streak works against it.
TEMPO_LEVEL7_BY = (3, 5)
SLOW_ROLL_FLOOR = 50  # slow roll: keep the full interest, roll only the gold above it

# Standard tempo (stage, round) -> level, the generic curve most guides teach; used when no comp plan is known
# and as the typical opponent board size. Fast-8 / reroll lines deviate on purpose.
STANDARD_LEVELS = [((2, 1), 4), ((2, 5), 5), ((3, 2), 6), ((4, 1), 7), ((4, 5), 8), ((5, 5), 9)]

# MetaTFT 'levelling' label -> level per stage and the level you roll at. MetaTFT gives only the label; the
# stages are the median level_stage of the Blitz comps of the matching strategy type in
# data/ext/blitz/bundle-19.json (fetched 2026-11-24, 44 comps; a level is kept when more than half of the comps
# of that type list it). 'Fast 9' lists no level-9 stage because only 1 of 13 fast_9 comps reaches 9 by majority.
LABEL_PLANS: dict[str, dict[str, Any]] = {
    "lvl 5": {"type": "roll_5", "style": "slow", "roll_level": 5, "roll_gold": 30,
              "level_stage": {"4": "2-3", "5": "3-2", "6": "4-2", "7": "5-1"}},
    "lvl 6": {"type": "roll_6", "style": "slow", "roll_level": 6, "roll_gold": 45,
              "level_stage": {"4": "2-3", "5": "3-1", "6": "3-2", "7": "4-5"}},
    "lvl 7": {"type": "roll_7", "style": "slow", "roll_level": 7, "roll_gold": 69,
              "level_stage": {"4": "2-1", "5": "2-5", "6": "3-2", "7": "3-7"}},
    "fast 8": {"type": "fast_8", "style": "fast", "roll_level": 8, "roll_gold": 35,
               "level_stage": {"4": "2-3", "5": "2-5", "6": "3-2", "7": "3-6", "8": "4-2"}},
    "fast 9": {"type": "fast_9", "style": "fast", "roll_level": 8, "roll_gold": 23,
               "level_stage": {"4": "2-1", "5": "2-5", "6": "3-2", "7": "3-5", "8": "4-2"}},
    "standard": {"type": "standard", "style": "fast", "roll_level": 8, "roll_gold": 21,
                 "level_stage": {"4": "2-1", "5": "2-5", "6": "3-2", "7": "3-5", "8": "4-2"}},
}
FAST_MIN_ROLL_LEVEL = 7  # for non-reroll Blitz comps, the roll level is the level >= 7 with the most gold rolled
ROLLDOWN_WINDOW = 2  # planning rounds from the plan's roll stage that count as the roll-down (then: roll above 50)
MIN_ROLL_GOLD = REROLL_COST  # less than one refresh above the floor is not a roll

# ---------------------------------------------------------------- encounters
# Encounter id -> (kind, economy implication). Written from the setdata descriptions
# (data/sets/19/setdata.json, 25 encounters, all tagged Encounter.Round.Early); amounts the description does
# not give are not guessed. Ids not listed here have no direct economy effect (augment tiers, items).
ENCOUNTER_ECON: dict[str, tuple[str, str]] = {
    "DA_19_GoldSubscription": ("income", "每阶段开始额外给金币：可以多存利息或提前升级（描述没写金额）"),
    "DA_19_RerollSubscription": ("rolls", "每阶段有免费刷新：先用免费刷新，慢搜阵容更划算"),
    "DA_19_CheaperLevels": ("xp", "每级少 2 点经验：升级更便宜，快 8/快 9 可以提前（HUD 读到的经验已含此效果）"),
    "DA_19_ScuttleParty": ("loot", "野怪回合多掉战利品：PvE 回合收入偏高（预测未计）"),
    "DA_19_StimmyEncounter": ("hp", "血量 40 及以下给强力战利品：低血代价变小，但不要为它故意掉血"),
    "DA_19_SuperstarEncounter": ("units", "每 2 场送 1 张初始弈子：这张牌不用花钱追"),
    "DA_19_PrismaticTour": ("units", "送 3 张不同的 1 费弈子：前期少花钱买牌"),
    "DA_19_2CostStart": ("tempo", "开局多 1 张 2 费：前期更强，偏向连胜而不是连败"),
    "DA_19_3CostStart": ("tempo", "开局多 1 张 3 费：前期更强，偏向连胜而不是连败"),
    "DA_19_UpgradedStart": ("tempo", "初始弈子直接 2 星：前期更强，偏向连胜而不是连败"),
}
NO_ECON_EFFECT = "对经济没有直接影响"

# ---------------------------------------------------------------- fast 9 ("九五") route hint (heuristic)
# XP to the next level, read once from the HUD's XP bar in the local timelines (logs/timeline, 2026-11-21..26:
# every level 2..9 seen 2-14 times, always the same number). Level 9 -> 10 is the 68 the patch-16.1 note above quotes.
XP_TO_NEXT = {2: 2, 3: 6, 4: 10, 5: 20, 6: 36, 7: 60, 8: 68, 9: 68}

FAST9_TYPES = ("fast_9", "fast_10")  # Blitz strategy.type of the comps that level past 8 for five-costs
FAST9_LABELS = ("fast 9",)  # MetaTFT levelling labels of the same line (lowercased)
FAST9_FROM = (2, 1)  # the hint starts at the first augment round (stage 1 is too early to tell)
# Timings when the Blitz bundle has no fast_9 / fast_10 comp to take medians from. Measured once on the bundle of
# 2026-11-26 (16 comps): level 8 at 4-2 in 15 of 16 (4-1 in one); level 9 listed by majority in 2, both at 5-1;
# median gold rolled at level 8 = 24, at level 9 = 16.
FAST9_DEFAULT_TIMING = {"8": "4-2", "9": "5-1"}
FAST9_DEFAULT_ROLL = {"8": 24, "9": 16}
FAST9_DEFAULT_SHARE = 0.5  # share of fights lost until level 9 when the board's lobby rank is unknown (a coin flip)
FAST9_RANK_FROM = (3, 1)  # the board rank sets the share lost only from here: stage-2 boards are 3-4 units and change
#                          every round (as augments.STRENGTH_WEAK_FROM); before it, FAST9_DEFAULT_SHARE
FAST9_RANK_MIN = 3  # players ranked (me + two opponents) before the rank sets the share: econ.lobby_summary's strength_rank
#                   needs two opponents too; with fewer the share would jump between 0 and 1
FAST9_COMPS_MAX = 6  # comps listed in the hint
FIVE_COST = 5
FAST9_NOTE = ("启发式：按现在的金币、利息和连胜/连败金逐回合推到 9 级时点（按计划时点买经验，不算 8 级 D 牌、野怪掉落和胜利金），"
              "血量按场面排名估计输的比例（第 2 阶段按一半），到 9 级时要还在梭哈线以上；不是胜率。时点和 D 牌金是 Blitz 九五阵容的中位数")


# ================================================================= stage helpers
def parse_stage(stage: Any) -> Stage | None:
    """'3-2' -> (3, 2); a (stage, round) tuple passes through; anything else -> None."""
    if isinstance(stage, (tuple, list)) and len(stage) == 2 and all(isinstance(x, int) for x in stage):
        return int(stage[0]), int(stage[1])
    try:
        a, b = str(stage or "").split("-")
        return int(a), int(b)
    except ValueError:
        return None


def stage_text(s: Stage) -> str:
    return f"{s[0]}-{s[1]}"


def next_round(s: Stage) -> Stage:
    """The next planning round (skips the x-4 carousel)."""
    a, b = s
    if a <= 1:
        return (1, max(b + 1, 2)) if b < 4 else (2, 1)
    if b >= LAST_ROUND:
        return (a + 1, 1)
    b += 1
    return (a, b + 1) if b == CAROUSEL_ROUND else (a, b)


def is_pvp(s: Stage) -> bool:
    return s[0] >= 2 and s[1] not in (CAROUSEL_ROUND, PVE_ROUND)


def rounds_between(a: Stage, b: Stage) -> int | None:
    """Planning rounds from a (exclusive) to b (inclusive): 0 for the same round, None if b is before a."""
    if b < a:
        return None
    n, r = 0, a
    while r < b and n < MAX_ROUNDS:
        r = next_round(r)
        n += 1
    return n


def standard_level(s: Stage) -> int:
    level = 3
    for at, lvl in STANDARD_LEVELS:
        if s >= at:
            level = lvl
    return level


# ================================================================= income
def base_income(s: Stage) -> int:
    if s < (1, 2):
        return 0
    return EARLY_INCOME.get(s, BASE_INCOME)


def interest(gold: int) -> int:
    return max(0, min(INTEREST_CAP, int(gold) // INTEREST_STEP))


def streak_gold(streak: int | None) -> int:
    n = abs(streak or 0)
    for at, gold in STREAK_GOLD:
        if n >= at:
            return gold
    return 0


def streak_after(streak: int | None, won: bool) -> int:
    s = streak or 0
    if won:
        return s + 1 if s > 0 else 1
    return s - 1 if s < 0 else -1


def round_income(s: Stage, gold_kept: int, streak: int | None, won: bool | None) -> tuple[int, int | None]:
    """Gold paid at the start of the round after ``s`` and the streak then. ``won`` None: outcome unknown (no win gold)."""
    nxt = next_round(s)
    if is_pvp(s) and won is not None:
        new = streak_after(streak, won)
        return base_income(nxt) + interest(gold_kept) + streak_gold(new) + (WIN_GOLD if won else 0), new
    # PvE rounds and unknown outcomes leave the streak as it is (streak gold is still paid on PvE rounds, wiki V10.6)
    return base_income(nxt) + interest(gold_kept) + streak_gold(streak), streak


def interest_effect(gold: int, spend: int = 0) -> dict[str, int]:
    """What spending ``spend`` now does to next round's interest, and how far the nearest tiers are."""
    now = interest(gold)
    after = interest(max(0, gold - spend))
    floor = min(now * INTEREST_STEP, INTEREST_CAP * INTEREST_STEP)
    return {
        "interest": now,
        "interest_after_spend": after,
        "lost": now - after,
        "free_to_spend": max(0, gold - floor),  # gold you can spend without dropping a tier
        "to_next_tier": 0 if now >= INTEREST_CAP else (now + 1) * INTEREST_STEP - gold,
    }


def income_forecast(gold: int | None, stage: Any, streak: int | None = None, spend: int = 0) -> dict[str, Any] | None:
    """Next round's income if you win / lose this round's combat, keeping ``gold - spend``."""
    s = parse_stage(stage)
    if s is None or gold is None:
        return None
    kept = max(0, gold - spend)
    nxt = next_round(s)
    pvp = is_pvp(s)
    if pvp:
        win, win_streak = round_income(s, kept, streak, True)
        lose, lose_streak = round_income(s, kept, streak, False)
    else:
        win, win_streak = round_income(s, kept, streak, None)
        lose, lose_streak = win, win_streak
    eff = interest_effect(gold, spend)
    parts = [f"基础 {base_income(nxt)}", f"利息 {interest(kept)}"]
    if pvp:
        text = f"下回合收入：赢 +{win} / 输 +{lose}（{'，'.join(parts)}，赢再 +{WIN_GOLD}"
        text += "，连胜/连败金按结果）" if streak is not None else "，连胜金未读到未计）"
    else:
        text = f"下回合收入 +{win}（{'，'.join(parts)}；本回合打野怪，连胜不变" + ("，掉落未计）" if s[0] >= 2 else "）")
    if eff["to_next_tier"] and eff["to_next_tier"] <= 3:
        text += f"；再存 {eff['to_next_tier']} 金多 1 利息"
    elif eff["free_to_spend"]:
        text += f"；花 {eff['free_to_spend']} 金以内不掉利息"
    return {
        "stage": stage_text(s),
        "next_stage": stage_text(nxt),
        "gold": gold,
        "kept": kept,
        "base": base_income(nxt),
        "interest": interest(kept),
        "streak": streak,
        "streak_if_win": win_streak if pvp else None,
        "streak_if_lose": lose_streak if pvp else None,
        "if_win": win,
        "if_lose": lose,
        "pvp": pvp,
        "keep": eff,
        "text": text,
        "source": "rule",
        "note": "规则来自 League wiki TFT:Gold（2026-11-24 读），未在 Set 19 客户端核实；"
        + ("连胜未读到，连胜金按 0 算；" if streak is None else "")
        + "野怪回合掉落、经济强化符文未计",
    }


def project_gold(gold: int, stage: Any, until: Any, streak: int | None, won: bool | None, spend_per_round: int = 0) -> int | None:
    """Gold at the start of ``until`` if every combat before it ends ``won`` (None: unknown) and you spend nothing else."""
    s, u = parse_stage(stage), parse_stage(until)
    if s is None or u is None or u < s:
        return None
    g, st, r = gold, streak, s
    for _ in range(MAX_ROUNDS):
        if r >= u:
            break
        kept = max(0, g - spend_per_round)
        pay, st = round_income(r, kept, st, won if is_pvp(r) else None)
        g = kept + pay
        r = next_round(r)
    return g


# ================================================================= damage and pressure
def typical_board(s: Stage) -> int:
    """Units on a typical opponent board at this round: the standard level."""
    return standard_level(s)


def stage_damage(s: Stage) -> int:
    return STAGE_DAMAGE.get(s[0], LATE_STAGE_DAMAGE) if s[0] >= 1 else 0


def damage_per_loss(stage: Any, board: int | None = None) -> dict[str, Any] | None:
    s = parse_stage(stage)
    if s is None:
        return None
    base = stage_damage(s)
    b = max(1, int(board)) if board else typical_board(s)
    return {
        "stage": stage_text(s),
        "base": base,
        "board": b,
        "expected": round(base + SURVIVOR_SHARE * b, 1),
        "min": base + 1,
        "max": base + b,
        "source": "rule",
        "note": f"每输一场 = 阶段伤害 {base} + 对手存活棋子数；存活数按对手 {b} 个棋子的 {int(SURVIVOR_SHARE * 100)}% 估计"
        "（本机 1 局 5 次输的平均）；阶段伤害按 16.1 补丁，5/6 阶段未核实",
    }


def _survivable(hp: float, s: Stage, damage: Callable[[Stage], float]) -> int:
    cum, n, r = 0.0, 0, s
    for _ in range(MAX_ROUNDS):
        if is_pvp(r):
            cum += damage(r)
            if hp - cum <= 0:
                return n
            n += 1
        r = next_round(r)
    return n


def losses_left(hp: int | None, stage: Any, board: int | None = None) -> dict[str, Any] | None:
    """How many consecutive PvP losses you survive from this round's combat on (damage grows with the stage)."""
    s = parse_stage(stage)
    if s is None or hp is None:
        return None

    def board_at(r: Stage) -> int:
        return max(int(board or 0), typical_board(r))

    expected = _survivable(hp, s, lambda r: stage_damage(r) + SURVIVOR_SHARE * board_at(r))
    worst = _survivable(hp, s, lambda r: stage_damage(r) + board_at(r))
    return {"expected": expected, "worst": worst}


def _lobby_entries(lobby: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    out = []
    for e in lobby or []:
        if not isinstance(e, dict) or not isinstance(e.get("health"), (int, float)):
            continue
        board = e.get("board")
        if board is None and isinstance(e.get("units"), list):
            board = len(e["units"])
        strength = e.get("strength")
        out.append({
            "health": int(e["health"]),
            "strength": float(strength) if isinstance(strength, (int, float)) else None,
            "me": bool(e.get("me")),
            "board": int(board) if isinstance(board, (int, float)) else None,
        })
    return out


def lobby_summary(lobby: Iterable[dict[str, Any]] | None, hp: int, stage: Any) -> dict[str, Any] | None:
    entries = _lobby_entries(lobby)
    if not entries:
        return None
    alive = [e for e in entries if e["health"] > 0]
    others = [e for e in alive if not e["me"]]
    me = next((e for e in alive if e["me"]), {"health": hp, "strength": None, "me": True, "board": None})
    mine = losses_left(hp, stage)
    out_before = sum(1 for e in others if (losses_left(e["health"], stage) or {}).get("expected", 99) < (mine or {}).get("expected", 0))
    known = [e for e in others if e["strength"] is not None]
    strength_rank = None
    if me["strength"] is not None and len(known) >= 2:
        strength_rank = 1 + sum(1 for e in known if e["strength"] > me["strength"])  # 1 = strongest
    boards = [e["board"] for e in others if e["board"]]
    return {
        "alive": len(others) + 1,
        "hp_rank": 1 + sum(1 for e in others if e["health"] > hp),  # 1 = most HP
        "lower_hp": sum(1 for e in others if e["health"] < hp),
        "out_before_me": out_before,  # others expected to run out of losses before you
        "strength_rank": strength_rank,
        "strength_known": len(known) + (1 if me["strength"] is not None else 0),
        # bottom WEAK_RANK of everyone alive even if every opponent of unknown strength is weaker
        # (the HUD path knows only some boards); with all known this is the bottom WEAK_RANK of them
        "weak": strength_rank is not None and strength_rank > len(others) + 1 - WEAK_RANK,
        "opponent_board": int(statistics.median(boards)) if boards else None,
    }


def pressure(
    hp: int | None, stage: Any, gold: int | None = None, lobby: Iterable[dict[str, Any]] | None = None, streak: int | None = None
) -> dict[str, Any] | None:
    """Losses you can still take, the damage per loss now, and whether to go all-in (replaces the fixed HP thresholds).

    A bottom-2 board in the lobby (``strength``) moves the thresholds one loss earlier; a win streak of
    WINNING_STREAK or more (the board is winning now) moves them one loss later.
    """
    s = parse_stage(stage)
    if s is None or hp is None or s < (2, 1):
        return None
    lob = lobby_summary(lobby, hp, s) if lobby is not None else None
    board = lob["opponent_board"] if lob else None
    dmg = damage_per_loss(s, board)
    left = losses_left(hp, s, board)
    assert dmg is not None and left is not None
    n = left["expected"]
    weak = bool(lob and lob["weak"])
    winning = streak is not None and streak >= WINNING_STREAK
    shift = (1 if weak else 0) - (1 if winning else 0)
    all_in = n <= ALL_IN_LOSSES + shift
    level = "high" if all_in else "medium" if n <= LOW_LOSSES + shift else "low"
    per = round(dmg["expected"])
    if all_in:
        text = f"还能输约 {n} 场（每场约 -{per}）：现在梭哈搜牌稳血"
        if gold is not None and gold < ALL_IN_MIN_GOLD:
            text = f"还能输约 {n} 场（每场约 -{per}），但只有 {gold} 金：卖闲置牌凑钱搜"
    elif level == "medium":
        text = f"还能输约 {n} 场（每场约 -{per}）：别贪利息，搜到能赢"
    else:
        text = f"还能输约 {n} 场（每场约 -{per}）：血量安全"
    if weak:
        text += "；你的阵容在大厅偏弱"
    if winning:
        text += f"；正在连胜 {streak}，放宽一场"
    reasons = [f"{stage_text(s)} 每输一场约 {dmg['min']}–{dmg['max']} 血（估计 {per}）", f"最坏情况还能输 {left['worst']} 场"]
    if lob:
        reasons.append(f"存活 {lob['alive']} 人，你的血量第 {lob['hp_rank']}，预计有 {lob['out_before_me']} 人比你先倒")
    return {
        "hp": hp,
        "stage": stage_text(s),
        "damage": dmg,
        "losses_left": left,
        "level": level,
        "all_in": all_in,
        "lobby": lob,
        "text": text,
        "reasons": reasons,
        "source": "rule",
        "note": "可输场数是估计：按每个后续 PvP 回合都输、伤害随阶段增长累加；大厅强度没有时只看血量",
    }


# ================================================================= comp levelling plan
def _stage_map(raw: Any) -> dict[int, Stage]:
    out: dict[int, Stage] = {}
    for k, v in (raw.items() if isinstance(raw, dict) else []):
        st = parse_stage(v)
        if str(k).isdigit() and st:
            out[int(k)] = st
    return out


def _int_map(raw: Any) -> dict[int, int]:
    return {int(k): int(v) for k, v in (raw.items() if isinstance(raw, dict) else []) if str(k).isdigit() and isinstance(v, (int, float))}


def _finish(plan: dict[str, Any], steps: dict[int, Stage]) -> dict[str, Any]:
    r = plan["roll_level"]
    if r not in steps and plan["style"] == "fast":
        # a fast plan rolls at its roll level, never at a lower one: take that level's stage from the
        # label table's plan of the same type, else leave the roll stage open (only roll above 50)
        base = next((b for b in LABEL_PLANS.values() if b["type"] == plan["type"]), None)
        st = parse_stage((base or {}).get("level_stage", {}).get(str(r)))
        if st is not None and all(st >= v for lvl, v in steps.items() if lvl < r):
            steps = {**steps, r: st}
            plan["note"] += f"；{r} 级时点 Blitz 没给，取同类阵容（{plan['type']}）的中位数"
    elif r not in steps:
        lower = [lvl for lvl in steps if lvl <= r]
        r = max(lower) if lower else max(steps)
    plan["roll_level"] = r
    plan["roll_stage"] = stage_text(steps[r]) if r in steps else None
    plan["level_stage"] = {str(k): stage_text(v) for k, v in sorted(steps.items())}
    plan["kind"] = "level_plan"
    return plan


def _blitz_plan(comp: dict[str, Any]) -> dict[str, Any] | None:
    st = comp.get("strategy") if isinstance(comp.get("strategy"), dict) else {}
    steps = _stage_map(st.get("level_stage"))
    if not steps:
        return None
    kind = str(st.get("type") or "")
    gold = _int_map(st.get("level_rolling_gold"))
    m = re.fullmatch(r"roll_(\d+)", kind)
    if m:
        style, roll = "slow", int(m.group(1))
    else:
        style = "fast"
        late = {lvl: g for lvl, g in gold.items() if lvl >= FAST_MIN_ROLL_LEVEL and g > 0}
        roll = min(late, key=lambda lvl: (-late[lvl], lvl)) if late else max(steps)
    plan = {
        "source": "blitz",
        "comp_id": str(comp.get("id") or ""),
        "name_ids": [str(x) for x in comp.get("name_ids") or []],
        "type": kind,
        "style": style,
        "roll_level": roll,
        "roll_gold": None,
        "round_rolling_gold": st.get("round_rolling_gold") or {},
        "round_leveling_gold": st.get("round_leveling_gold") or {},
        "note": "Blitz 该阵容玩家的每级时点（中位）和每级搜牌金",
    }
    plan = _finish(plan, steps)
    plan["roll_gold"] = gold.get(plan["roll_level"])
    return plan


def _metatft_plan(comp: dict[str, Any]) -> dict[str, Any] | None:
    label = re.sub(r"\s+", " ", str(comp.get("levelling") or "").strip().lower())
    base = LABEL_PLANS.get(label)
    if base is None:
        return None
    plan = {
        "source": "metatft",
        "comp_id": str(comp.get("id") or ""),
        "name_ids": [str(x) for x in comp.get("name_parts") or []],
        "type": str(comp.get("levelling")),
        "style": base["style"],
        "roll_level": base["roll_level"],
        "roll_gold": base["roll_gold"],
        "round_rolling_gold": {},
        "round_leveling_gold": {},
        "note": f"MetaTFT 只给标签「{comp.get('levelling')}」；每级时点取 Blitz 同类阵容（{base['type']}）的中位数",
    }
    return _finish(plan, _stage_map(base["level_stage"]))


def level_plan(target: Any) -> dict[str, Any] | None:
    """Normalise a target comp into a levelling plan; Blitz strategy first, then the MetaTFT label, else None.

    ``target`` may be: None; a Blitz comp (has ``strategy``); a MetaTFT comp (has ``levelling``);
    ``{"blitz": comp|None, "metatft": comp|None}``; or a plan this function returned before.
    """
    if not isinstance(target, dict):
        return None
    if target.get("kind") == "level_plan":
        return target
    if isinstance(target.get("strategy"), dict):
        plan = _blitz_plan(target)
        if plan:
            return plan
    for key, build in (("blitz", _blitz_plan), ("metatft", _metatft_plan)):
        if isinstance(target.get(key), dict):
            plan = build(target[key])
            if plan:
                return plan
    if "levelling" in target:
        return _metatft_plan(target)
    return None


def plan_for(comp: Any, blitz: dict[str, Any] | None = None, metatft: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Levelling plan for a comp that names its sources by id (a ``comps.candidates`` entry: ``blitz_id``,
    ``metatft_id``, ``name``): looks the raw comps up in the bundles, then :func:`level_plan`."""
    if not isinstance(comp, dict):
        return None
    if comp.get("kind") == "level_plan" or isinstance(comp.get("strategy"), dict):
        return level_plan(comp)

    def find(bundle: dict[str, Any] | None, cid: Any) -> dict[str, Any] | None:
        if cid is None:
            return None
        return next((c for c in (bundle or {}).get("comps") or [] if isinstance(c, dict) and str(c.get("id")) == str(cid)), None)

    plan = level_plan({"blitz": find(blitz, comp.get("blitz_id")), "metatft": find(metatft, comp.get("metatft_id"))})
    if plan and isinstance(comp.get("name"), str) and comp["name"]:
        plan = dict(plan, name=comp["name"])
    return plan


def plan_level(plan: dict[str, Any], stage: Any) -> int:
    """The level the plan has reached by this round (3 before its first listed level)."""
    s = parse_stage(stage)
    level = 3
    if s is None:
        return level
    for lvl, st in _stage_map(plan.get("level_stage")).items():
        if s >= st and lvl > level:
            level = lvl
    return level


SOURCE_NAMES = {"blitz": "Blitz", "metatft": "MetaTFT", "rule": "通用节奏表"}


def plan_label(plan: dict[str, Any] | None, setdata: Any = None) -> str:
    """Short Chinese label of the plan for call reasons, e.g. 'K/DA·妮蔻（Blitz roll_5）'."""
    if not plan:
        return SOURCE_NAMES["rule"]
    name = plan.get("name") or display_name(plan.get("name_ids") or [], setdata) or plan.get("comp_id") or "?"
    return f"{name}（{SOURCE_NAMES.get(plan['source'], plan['source'])} {plan.get('type')}）"


def display_name(ids: list[str], setdata: Any) -> str:
    if not ids:
        return ""
    names: dict[str, str] = {}
    for attr in ("traits", "champions", "augments"):  # augments: Blitz names some comps after a hero augment
        for x in getattr(setdata, attr, None) or []:
            try:
                names[x.id] = x.name()
            except Exception:  # noqa: BLE001 - a partial setdata object must not break the panel
                continue
    return "·".join(names[i] for i in ids if names.get(i) and names[i] != i)  # an id with no name left out, never raw


# ================================================================= lose streak
def lose_streak_advice(hp: int | None, gold: int | None, stage: Any, streak: int | None, plan: dict[str, Any] | None = None) -> dict[str, Any]:
    """Early-game deliberate lose streak: keep going or stop now, with the numbers behind it."""
    s = parse_stage(stage)
    out: dict[str, Any] = {"streak": streak, "advice": "n/a", "text": "", "reasons": [], "source": "rule"}
    if s is None or streak is None:
        out["text"] = "没读到连胜/连败"
        return out
    if streak >= 3:
        out["text"] = f"连胜 {streak}：每回合多 {streak_gold(streak) + WIN_GOLD} 金（连胜金+胜利金），能保就保"
        return out
    if streak > -LOSE_STREAK_MIN:
        out["text"] = "没有连败"
        return out
    stop = parse_stage(plan["roll_stage"]) if plan else None  # a plan may leave its roll stage open
    stop_source = plan["source"] if stop is not None else "rule"
    stop = stop or LOSE_STREAK_DEFAULT_STOP
    out.update(stop_at=stage_text(stop), stop_source=stop_source)
    dmg = damage_per_loss(s)
    assert dmg is not None
    per_loss_gold = streak_gold(streak_after(streak, False))
    out["per_loss"] = {"gold": per_loss_gold, "hp": round(dmg["expected"])}
    # HP and gold at the stop round if every PvP combat until then is lost
    hp_cost, r = 0.0, s
    for _ in range(MAX_ROUNDS):
        if r >= stop:
            break
        if is_pvp(r):
            hp_cost += stage_damage(r) + SURVIVOR_SHARE * typical_board(r)
        r = next_round(r)
    floor_cost, r, n = 0.0, stop, 0
    for _ in range(MAX_ROUNDS):
        if n >= LOSE_STREAK_RESERVE_LOSSES:
            break
        if is_pvp(r):
            floor_cost += stage_damage(r) + SURVIVOR_SHARE * typical_board(r)
            n += 1
        r = next_round(r)
    hp_floor = round(floor_cost)
    gold_at_stop = project_gold(gold, s, stop, streak, False) if gold is not None else None
    gold_enough = SLOW_ROLL_FLOOR + int((plan or {}).get("roll_gold") or 0)
    out.update(
        hp_floor=hp_floor,
        hp_at_stop=None if hp is None else round(hp - hp_cost),
        gold_at_stop=gold_at_stop,
        gold_enough=gold_enough,
        note=f"止损血线 = 从 {stage_text(stop)} 起再输 {LOSE_STREAK_RESERVE_LOSSES} 场的预计掉血；"
        f"够用的钱 = 利息封顶 {SLOW_ROLL_FLOOR} + 计划在 {(plan or {}).get('roll_level', '?')} 级的平均搜牌金；连败金按 3-4/5/6+ = 1/2/3",
    )
    reasons = [f"多输 1 场：+{per_loss_gold} 金连败金，约 -{round(dmg['expected'])} 血"]
    if gold_at_stop is not None and s < stop:
        reasons.append(f"一直输到 {stage_text(stop)}：约 {gold_at_stop} 金" + ("" if hp is None else f"、{round(hp - hp_cost)} 血"))
    out["reasons"] = reasons
    tempo = None
    if plan:
        seven = _stage_map(plan.get("level_stage")).get(7)
        if plan.get("style") == "fast" and seven is not None and seven <= TEMPO_LEVEL7_BY:
            tempo = f"该阵容 {stage_text(seven)} 就上 7 级，要前期强度"
    if s >= stop:
        out.update(advice="stop", text=f"已到 {stage_text(stop)}（{'计划的搜牌点' if plan else '连败最晚点'}）：结束连败，开始花钱")
    elif tempo:
        out.update(advice="stop", text=f"{tempo}：不适合故意连败，止损")
    elif hp is None:
        out.update(advice="unknown", text=f"连败 {-streak}：血量没读到，无法判断能不能继续")
    elif hp - hp_cost < hp_floor:
        out.update(advice="stop", text=f"连败输到 {stage_text(stop)} 预计只剩 {round(hp - hp_cost)} 血，低于止损线 {hp_floor}：现在止损")
    elif gold is not None and gold >= gold_enough:
        out.update(advice="stop", text=f"已有 {gold} 金 ≥ {gold_enough}（够计划用）：再输只是掉血，止损")
    else:
        out.update(advice="continue", text=f"连败 {-streak}：可以继续输到 {stage_text(stop)}（每场 +{per_loss_gold} 金、约 -{round(dmg['expected'])} 血）")
    return out


# ================================================================= encounters
def encounter_hint(encounter_id: str | None, setdata: Any = None) -> dict[str, Any] | None:
    if not encounter_id:
        return None
    enc = next((e for e in getattr(setdata, "encounters", None) or [] if getattr(e, "id", None) == encounter_id), None)
    name = enc.name() if enc is not None else encounter_id
    kind, text = ENCOUNTER_ECON.get(encounter_id, ("none", NO_ECON_EFFECT))
    return {
        "id": encounter_id,
        "name": name,
        "kind": kind,
        "text": text,
        "known": enc is not None,
        "source": "setdata",
        "note": "按奇遇描述写的提示；描述没写的数值不推测" if enc is not None else "setdata 里没有这个奇遇 id",
    }


# ================================================================= played-comp match (for the measure)
def overlap(a: Iterable[str], b: Iterable[str]) -> float:
    """Shared units / the larger set (the same measure blitz.link_metatft uses)."""
    sa, sb = set(a), set(b)
    return len(sa & sb) / max(len(sa), len(sb)) if sa and sb else 0.0


MATCH_MIN_OVERLAP = 0.5  # as blitz.METATFT_LINK_MIN (blitz.py:44): below half the units shared, not that comp


def classify_board(board_ids: Iterable[str], blitz: dict[str, Any] | None, metatft: dict[str, Any] | None) -> dict[str, Any]:
    """Closest Blitz and MetaTFT comp to a board by unit overlap (ties: better average placement)."""
    ids = list(board_ids)

    def best(comps: list[dict[str, Any]], units: Callable[[dict[str, Any]], list[str]], avg: Callable[[dict[str, Any]], float]):
        scored = [(overlap(ids, units(c)), -avg(c), c) for c in comps]
        scored = [x for x in scored if x[0] >= MATCH_MIN_OVERLAP]
        if not scored:
            return None, 0.0
        top = max(scored, key=lambda x: (x[0], x[1]))
        return top[2], round(top[0], 3)

    b_comp, b_ov = best((blitz or {}).get("comps") or [], lambda c: [u["id"] for u in c.get("units") or []],
                        lambda c: float((c.get("stats") or {}).get("avg_placement") or 9))
    m_comp, m_ov = best((metatft or {}).get("comps") or [], lambda c: list(c.get("units") or []), lambda c: float(c.get("avg_place") or 9))
    return {"blitz": b_comp, "metatft": m_comp, "overlap": {"blitz": b_ov, "metatft": m_ov}}


# ================================================================= fast 9 ("九五")
def _hud_field(hud: Any, name: str) -> Any:
    return hud.get(name) if isinstance(hud, dict) else getattr(hud, name, None)


def _fast9_blitz(blitz: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [c for c in (blitz or {}).get("comps") or []
            if isinstance(c, dict) and str((c.get("strategy") or {}).get("type") or "") in FAST9_TYPES]


def fast9_timing(blitz: dict[str, Any] | None) -> dict[str, Any]:
    """The fast-9 line's levelling plan: per level 4..9 the median stage over the Blitz comps of type FAST9_TYPES
    that list it, and the median gold rolled at 8 and 9; FAST9_DEFAULT_* where no comp gives one."""
    comps = _fast9_blitz(blitz)
    stages: dict[int, list[Stage]] = {lvl: [] for lvl in range(4, 10)}
    rolls: dict[str, list[int]] = {"8": [], "9": []}
    for c in comps:
        st = c.get("strategy") or {}
        for lvl, raw in (st.get("level_stage") or {}).items():
            s = parse_stage(raw)
            if str(lvl).isdecimal() and int(lvl) in stages and s:
                stages[int(lvl)].append(s)
        for lvl, g in (st.get("level_rolling_gold") or {}).items():
            if str(lvl) in rolls and isinstance(g, (int, float)):
                rolls[str(lvl)].append(int(g))
    plan: dict[int, Stage] = {}
    for lvl in sorted(stages):
        got = sorted(stages[lvl])
        default = parse_stage(FAST9_DEFAULT_TIMING.get(str(lvl)) or LABEL_PLANS["fast 9"]["level_stage"].get(str(lvl)))
        s = got[(len(got) - 1) // 2] if got else default
        if s is not None and all(s > v for v in plan.values()):  # a lone early listing cannot precede a lower level
            plan[lvl] = s
        elif default is not None and all(default > v for v in plan.values()):
            plan[lvl] = default
    out: dict[str, Any] = {"comps": len(comps), "source": "blitz" if comps else "rule",
                           "level_stage": {str(k): stage_text(v) for k, v in sorted(plan.items())}}
    for lvl in ("8", "9"):
        out[f"level{lvl}"] = out["level_stage"].get(lvl) or FAST9_DEFAULT_TIMING[lvl]
        out[f"level{lvl}_n"] = len(stages[int(lvl)])
        out[f"roll{lvl}"] = int(statistics.median(rolls[lvl])) if rolls[lvl] else FAST9_DEFAULT_ROLL[lvl]
    return out


def level_candidates(odds: Any, xp: Any) -> dict[str, set[int]]:
    """The levels the HUD's two other level-dependent numbers allow: ``{"odds": {7}, "xp": {7}}``. ``odds``: the
    levels whose row in ``pool.SHOP_ODDS`` the odds bar equals (levels 1 and 2 share one); ``xp``: the levels whose
    ``XP_TO_NEXT`` is the XP bar's "needed" number (8 and 9 share 68). A bar that was not read, or that is in neither
    table (a new set may change them), has no key: it says nothing."""
    from .pool import SHOP_ODDS

    out: dict[str, set[int]] = {}
    if isinstance(odds, (list, tuple)) and len(odds) == 5 and all(isinstance(v, int) for v in odds):
        rows = {lv for lv, row in SHOP_ODDS.items() if list(row) == list(odds)}
        if rows:
            out["odds"] = rows
    if isinstance(xp, (list, tuple)) and len(xp) == 2 and all(isinstance(v, int) for v in xp) and 0 <= xp[0] < xp[1]:
        levels = {lv for lv, need in XP_TO_NEXT.items() if need == xp[1]}
        if levels:
            out["xp"] = levels
    return out


def resolve_level(badge: int | None, labelled: bool, odds: Any, xp: Any) -> tuple[int | None, str | None]:
    """(the player level, where it came from) from the three places the HUD shows it: the number in the level badge
    (``perceive.parse_level``; ``labelled``: its text had a known level word), the shop odds bar and the XP bar's
    need (``level_candidates``). The source is "badge", "badge?", "odds", "xp" or "odds+xp"; (None, None) when nothing
    tells one level. "badge?": a number in the badge's place with no known level word beside it and no bar to check
    it against (a bare digit there is taken as the level, but any 1..11 a tooltip leaves in that place reads the same).

    * The badge's number that no bar which was read excludes is the level.
    * A labelled badge (the level as the game writes it) that one bar excludes stays the level: one table of ours may
      be out of date in a new set, and the odds bar runs a moment behind a level-up (a saved frame of 2026-11-21:
      two levels bought at once, "Lvl. 9" and 2/68 with the odds still on level 8's row; 68 is the need of 8 and 9,
      so the XP bar does not exclude the badge there). When each of the two bars excludes it and they agree on
      one other level, that level is taken: two readings against one. A real badge with half of its digit painted
      over, as a tooltip's edge would cover it, read "Lvl.9" at level 2 and "Lvl.2" at levels 3 and 4 (4 of 40
      saved frames treated so, both bars on the true level in each); for the tables to be the wrong side, a new
      set would have to move the XP needs and the odds rows by the same step.
    * A number without a known word (a bare number, a label in a language this code has no word for) that a bar
      excludes: the bars decide, when they agree on one level.
    * No badge (covered, moved, relabelled into something unreadable): the one level both bars allow.

    So no single one of the three can silence the level, and none can assert it against the other two: both games of
    2026-11-26 after a client update read the stage and the gold all game and never the level, whose only reader
    matched the letters "Lvl". ``level_conflict`` says when the badge and the bars disagreed."""
    cands = level_candidates(odds, xp)
    sets = list(cands.values())
    both = set.intersection(*sets) if sets else set()
    fact = next(iter(both)) if len(both) == 1 else None
    source = "+".join(cands) if fact is not None else None
    if badge is None:
        return fact, source
    checked = "badge" if labelled or any(badge in s for s in sets) else "badge?"
    if all(badge in s for s in sets):
        return badge, checked
    if labelled:  # a bar excludes what the game writes: only the two of them, each excluding it, overrule it
        return (fact, source) if fact is not None and len(sets) == 2 and not any(badge in s for s in sets) else (badge, checked)
    if not both:  # the bars contradict each other as well: neither is a judge of the badge
        return badge, checked
    return fact, source


def level_conflict(badge: int | None, odds: Any, xp: Any) -> dict[str, Any] | None:
    """What the bars say against the badge's number: ``{"badge": 9, "odds": [1, 2], "xp": [2]}`` (the levels each
    bar that was read allows) when one of them excludes it, else None. Kept with the HUD read
    (``HudState.level_conflict``) whichever side ``resolve_level`` took: one frame of it is a misread, a whole game
    of it a table that a new set changed (``XP_TO_NEXT``, ``pool.SHOP_ODDS``)."""
    if badge is None:
        return None
    cands = level_candidates(odds, xp)
    if all(badge in s for s in cands.values()):
        return None
    return {"badge": badge, **{k: sorted(v) for k, v in cands.items()}}


def level_from_hud(odds: Any, xp: Any) -> int | None:
    """The player level from the shop odds bar and the XP bar alone (``resolve_level`` without a badge): None when
    they do not tell one level (levels 1 and 2 share the odds row, 8 and 9 the XP need) or disagree."""
    return resolve_level(None, False, odds, xp)[0]


def xp_gold(level: int, xp: int, to_level: int) -> int:
    """Gold to buy from ``level`` (with ``xp`` into it) to ``to_level`` (4 gold per 4 XP; passive XP not counted)."""
    need = sum(XP_TO_NEXT.get(lv, XP_TO_NEXT[max(XP_TO_NEXT)]) for lv in range(level, to_level)) - max(0, xp)
    return GOLD_PER_BUY * -(-max(0, need) // XP_PER_BUY)


def _fast9_path(gold: int, level: int, xp: int, s: Stage, streak: int | None, timing: dict[str, Any]) -> dict[str, Any]:
    """Round by round from ``s`` to the level-9 stage, following the line's plan (``fast9_timing``): XP bought to the
    plan's level on each round, passive XP, and income on the gold kept as things are now (streak kept, no win gold:
    ``round_income`` with the outcome unknown; PvE loot not counted). No roll-down is spent: the plan is to save for 9
    (Blitz's fast-9 players roll a median ``roll8`` at 8, spread over several rounds; reported, not simulated)."""
    plan = {int(k): parse_stage(v) for k, v in timing["level_stage"].items()}
    l9 = plan.get(9) or parse_stage(FAST9_DEFAULT_TIMING["9"])
    assert l9 is not None
    g, lvl, x, r, st = gold, level, xp, s, streak
    short_at, short_by = None, 0
    gold_at_8 = gold if level >= 8 else None

    def level_to(target: int) -> None:
        nonlocal g, lvl, x, short_at, short_by
        while lvl < target and lvl in XP_TO_NEXT:
            cost = xp_gold(lvl, x, lvl + 1)
            if g < cost:
                if short_at is None:
                    short_at, short_by = stage_text(r), cost - g
                return
            g -= cost
            x += cost // GOLD_PER_BUY * XP_PER_BUY - XP_TO_NEXT[lvl]
            lvl += 1

    for _ in range(MAX_ROUNDS):
        level_to(max([k for k, v in plan.items() if v is not None and r >= v] or [lvl]))
        if r >= l9:
            break
        if gold_at_8 is None and lvl >= 8:
            gold_at_8 = g
        pay, st = round_income(r, g, st, None)
        g += pay
        r = next_round(r)
        if lvl < max(XP_TO_NEXT):
            x += PASSIVE_XP
            while lvl in XP_TO_NEXT and x >= XP_TO_NEXT[lvl]:
                x -= XP_TO_NEXT[lvl]
                lvl += 1
    return {"gold_at_8": gold_at_8, "gold_at_9": g, "level_at_9": lvl, "short_at": short_at, "short_by": short_by}


def fast9_hint(
    hud: Any,
    match: dict[str, Any] | None,
    setdata: Any,
    blitz: dict[str, Any] | None,
    metatft: dict[str, Any] | None,
    lobby_ranks: dict[Any, dict[str, Any]] | None = None,
    closed: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Whether a fast-9 line ("九五": level 9 for the five-costs) is open now, and the comps that play it.

    ``closed``: ``{stage, text}`` of an earlier hint of this game that closed because the line's level-8
    stage had passed below level 8 (``closed_since`` of that hint; the panel keeps it per game): the hint
    stays closed, also once level 8 is bought later.

    From FAST9_FROM until the line's level-8 stage (later only if you already are level 8): the gold path to level 9
    (``_fast9_path``: income from your gold, interest and streak as they are now) must leave the line's level-9
    roll-down, and your HP after the fights you lose until then (share lost = (board rank - 1) / (players - 1) from
    the lobby's board strength rank among the living players from FAST9_RANK_FROM on, FAST9_DEFAULT_SHARE before it or
    with fewer than FAST9_RANK_MIN players ranked) must still be above
    ``pressure``'s all-in line at the level-9 stage (more than ALL_IN_LOSSES losses left: you can roll at 9 rather than
    be dead on arrival). Comps: Blitz comps of type FAST9_TYPES and MetaTFT comps
    labelled FAST9_LABELS (those not already a Blitz comp by shared units), with level timings and five-costs.
    ``hud``: HudState or dict (stage, gold, level, xp, hp, streak); ``lobby_ranks``: ``scout.lobby_ranks`` by slot
    (the scout block's: the same ranking of every living player of the last end-of-game write that the augment
    standing uses), else computed from ``match["players"]``. The HUD's HP list has no slots, so it never ranks boards."""
    s = parse_stage(_hud_field(hud, "stage"))
    if s is None or s < FAST9_FROM:
        return None
    timing = fast9_timing(blitz)
    l8, l9 = parse_stage(timing["level8"]), parse_stage(timing["level9"])
    assert l8 is not None and l9 is not None
    gold, level, hp, streak = (_hud_field(hud, k) for k in ("gold", "level", "hp", "streak"))
    xp_raw = _hud_field(hud, "xp")
    xp = int(xp_raw[0]) if isinstance(xp_raw, (list, tuple)) and xp_raw and isinstance(xp_raw[0], int) else 0
    me = (match or {}).get("me") if isinstance((match or {}).get("me"), dict) else None
    if not isinstance(hp, int) and me and isinstance(me.get("health"), int):
        hp = me["health"]
    checks: list[dict[str, Any]] = []
    missing: list[str] = []

    # --- window
    closed_since = None
    if isinstance(level, int) and level >= 9:
        window = {"key": "window", "ok": False, "text": "已经 9 级了"}
    elif isinstance(closed, dict) and closed.get("text"):
        closed_since = str(closed.get("stage") or "")
        window = {"key": "window", "ok": False, "text": f"{closed['text']}（{closed_since} 起本局不再判断）"}
    elif s > l8 and isinstance(level, int) and level < 8:
        closed_since = stage_text(s)  # a level read below 8 past the stage: the panel keeps it closed for the game
        window = {"key": "window", "ok": False, "text": f"已过 {timing['level8']}（九五阵容上 8 级的时点）还没到 8 级：来不及了"}
    elif s > l8 and not isinstance(level, int):
        # an unread level is not "below 8": closed for this read only, never latched for the game
        window = {"key": "window", "ok": False, "text": f"已过 {timing['level8']}（九五阵容上 8 级的时点），没读到等级：这次不判断"}
    else:
        window = {"key": "window", "ok": True, "text": f"九五节奏：{timing['level8']} 上 8 级、{timing['level9']} 上 9 级（Blitz 九五阵容中位数）"}
    checks.append(window)

    # --- gold
    path = None
    if isinstance(gold, int) and isinstance(level, int) and window["ok"]:
        path = _fast9_path(gold, level, xp, s, streak, timing)
        left = path["gold_at_9"] if path["level_at_9"] >= 9 else None
        if path["short_at"] or left is None:
            gold_check = {"key": "gold", "ok": False,
                          "text": f"按现在的金币、利息和连胜/连败金，{path['short_at'] or timing['level9']} 升级差 {path['short_by'] or '?'} 金：跟不上九五节奏"}
        else:
            at8 = f"{timing['level8']} 上 8 级后剩 {path['gold_at_8']} 金，" if path.get("gold_at_8") is not None and level < 8 else ""
            gold_check = {"key": "gold", "ok": True,
                          "text": f"{at8}{timing['level9']} 升 9 级后剩 {left} 金（9 级 D 牌中位数 {timing['roll9']} 金靠之后的收入和野怪掉落）"}
        gold_check.update(gold_now=gold, interest=interest(gold), streak_gold=streak_gold(streak), path=path)
        checks.append(gold_check)
    elif window["ok"]:
        missing.append("没读到金币或等级")

    # --- HP
    ranks_note = None
    share = FAST9_DEFAULT_SHARE
    players = [p for p in (match or {}).get("players") or [] if isinstance(p, dict)]
    rk = lobby_ranks
    if rk is None and players:
        from .scout import lobby_ranks as scout_ranks

        rk = scout_ranks(players, setdata)
    rk = rk or {}
    my_slot = next((p.get("slot") for p in players if p.get("me")), (me or {}).get("slot"))
    rank = (rk.get(my_slot) or {}).get("strength_rank") if my_slot is not None else None
    n = sum(1 for r in rk.values() if isinstance(r, dict) and r.get("strength_rank") is not None)
    if isinstance(rank, int) and n >= FAST9_RANK_MIN:
        if s >= FAST9_RANK_FROM:
            share = (rank - 1) / (n - 1)
            ranks_note = f"场面强度第 {rank}/{n}：估计输 {share:.0%} 的对局"
        else:
            ranks_note = f"第 2 阶段棋子少，场面第 {rank}/{n} 还不作数：按输一半估计"
    elif isinstance(rank, int):
        ranks_note = f"场面排名只有 {n} 人，不作数：按输一半估计"
    if isinstance(hp, int) and window["ok"]:
        lose_hp, r = 0.0, s
        for _ in range(MAX_ROUNDS):
            if r >= l9:
                break
            if is_pvp(r):
                lose_hp += share * (stage_damage(r) + SURVIVOR_SHARE * typical_board(r))
            r = next_round(r)
        hp_at_9 = round(hp - lose_hp)
        left_at_9 = (losses_left(max(0, hp_at_9), l9) or {}).get("expected", 0) if hp_at_9 > 0 else 0
        ok = left_at_9 > ALL_IN_LOSSES
        checks.append({"key": "hp", "ok": ok, "hp_now": hp, "hp_at_9": hp_at_9, "losses_left_at_9": left_at_9, "share": round(share, 2),
                       # the projected HP stays in the fields only: it follows the board rank, which jumps between rounds
                       # (a real game: 81 HP at 3-1 "预计 -7 血", 50 HP at 3-6 "预计 34 血")
                       "text": (f"到 {timing['level9']} 时还能输约 {left_at_9} 场，9 级有时间搜牌" if ok
                                else f"到 {timing['level9']} 时只能再输 {left_at_9} 场：到 9 级时已经要梭哈")
                       + f"（{ranks_note or '场面排名未知，按输一半估计'}）"})
    elif window["ok"]:
        missing.append("没读到血量")

    # --- streak (a reason, already in the gold path)
    if streak:
        word = "连胜" if streak > 0 else "连败"
        checks.append({"key": "streak", "ok": None, "text": f"{word} {abs(streak)}：每回合 +{streak_gold(streak)} 连胜/连败金（已算进金币推算，按保持现状）"})

    decided = [c for c in checks if c["key"] in ("gold", "hp")]
    fails = [c["text"] for c in decided if not c["ok"]]
    if not window["ok"]:
        verdict, viable = "closed", False
    elif fails:
        verdict, viable = "not_now", False  # one failing check is enough, the other may be unknown
    elif len(decided) == 2:
        verdict, viable = "open", True
    else:
        verdict, viable = "unknown", None
    text = {
        "open": "前期可以考虑九五：金币和血量都够撑到 9 级",
        "not_now": "现在不建议九五：" + "；".join(fails),
        "closed": "九五已不适用：" + window["text"],
        "unknown": "九五判断不了：" + "；".join(missing or ["数据不足"]),
    }[verdict]
    return {
        "verdict": verdict,
        "viable": viable,
        "text": text,
        "stage": stage_text(s),
        "closed_since": closed_since,  # the round the line's level-8 stage closed it in (this game), else None
        "timing": timing,
        "checks": checks,
        "comps": fast9_comps(blitz, metatft, setdata, [u.get("id") for u in (me or {}).get("board") or [] if isinstance(u, dict)]),
        "missing": missing,
        "source": "rule",
        "note": FAST9_NOTE,
    }


def fast9_comps(blitz: dict[str, Any] | None, metatft: dict[str, Any] | None, setdata: Any, board_ids: Iterable[str] = ()) -> list[dict[str, Any]]:
    """The fast-9 / fast-10 comps: Blitz (strategy.type in FAST9_TYPES) and MetaTFT (levelling in FAST9_LABELS, those
    sharing under MATCH_MIN_OVERLAP of their units with every listed Blitz comp), best average placement first."""
    costs: dict[str, int] = {}
    names: dict[str, str] = {}
    for c in getattr(setdata, "champions", None) or []:
        costs[c.id] = c.cost if isinstance(c.cost, int) else 0
        try:
            names[c.id] = c.name()
        except Exception:  # noqa: BLE001 - a partial setdata object must not break the panel
            names[c.id] = c.id
    board = list(board_ids)
    rows = []
    b_units_all = []
    for c in _fast9_blitz(blitz):
        units = [u.get("id") for u in c.get("units") or [] if isinstance(u, dict) and u.get("id")]
        b_units_all.append(units)
        st = c.get("strategy") or {}
        stats = c.get("stats") or {}
        rows.append({
            "source": "blitz", "id": str(c.get("id")), "name": display_name([str(x) for x in c.get("name_ids") or []], setdata) or str(c.get("slug") or c.get("id")),
            "type": st.get("type"), "level_stage": {k: v for k, v in (st.get("level_stage") or {}).items() if str(k) in ("7", "8", "9", "10")},
            "roll_gold": {k: v for k, v in (st.get("level_rolling_gold") or {}).items() if str(k) in ("8", "9", "10") and v},
            "five_costs": [{"id": u, "name": names.get(u, u)} for u in units if costs.get(u) == FIVE_COST],
            "avg_placement": stats.get("avg_placement"), "games": stats.get("nb_games"),
            "board_overlap": round(overlap(board, units), 2) if board else None,
            "note": "Blitz 该阵容玩家的每级时点（中位）和每级 D 牌金",
        })
    for m in (metatft or {}).get("comps") or []:
        if not isinstance(m, dict) or re.sub(r"\s+", " ", str(m.get("levelling") or "").strip().lower()) not in FAST9_LABELS:
            continue
        units = [u for u in m.get("units") or [] if isinstance(u, str)]
        if any(overlap(units, b) >= MATCH_MIN_OVERLAP for b in b_units_all):
            continue
        rows.append({
            "source": "metatft", "id": str(m.get("id")), "name": display_name([str(x) for x in m.get("name_parts") or []], setdata) or str(m.get("id")),
            "type": str(m.get("levelling")), "level_stage": dict(LABEL_PLANS["fast 9"]["level_stage"]), "roll_gold": {},
            "five_costs": [{"id": u, "name": names.get(u, u)} for u in units if costs.get(u) == FIVE_COST],
            "avg_placement": m.get("avg_place"), "games": m.get("games"),
            "board_overlap": round(overlap(board, units), 2) if board else None,
            "note": "MetaTFT 只给「Fast 9」标签：时点取 Blitz 同类阵容的中位数",
        })
    rows.sort(key=lambda r: (r["avg_placement"] if isinstance(r["avg_placement"], (int, float)) else 9, r["source"]))
    return rows[:FAST9_COMPS_MAX]


# ================================================================= panel
def lobby_from(hud: HudState | None, match: dict[str, Any] | None) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Lobby HP from the live HUD player list, else from the last end-of-game file write (board sizes from it too)."""
    players = [p for p in (match or {}).get("players") or [] if isinstance(p, dict)]
    boards = [len(p.get("units") or []) for p in players if not p.get("me") and p.get("alive", True)]
    if hud is not None and hud.others_hp:
        median = int(statistics.median(boards)) if boards else None
        lobby = [{"health": h, "strength": None, "me": False, "board": median} for h in hud.others_hp]
        if hud.hp is not None:
            lobby.append({"health": hud.hp, "strength": None, "me": True})
        return lobby, "hud"
    if players:
        lobby = [{"health": p.get("health"), "strength": None, "me": bool(p.get("me")), "board": len(p.get("units") or [])}
                 for p in players if p.get("alive", True)]
        return lobby, "eog"
    return None, None


def _as_of(match: dict[str, Any] | None) -> dict[str, Any] | None:
    lw = (match or {}).get("last_write")
    return {k: lw.get(k) for k in ("write", "stage", "length_s")} if isinstance(lw, dict) else None


def econ_state(
    hud: HudState | None,
    match: dict[str, Any] | None,
    setdata: Any,
    target_comp_plan: Any,
    lobby: list[dict[str, Any]] | None = None,
    encounter_id: str | None = None,
    blitz: dict[str, Any] | None = None,
    metatft: dict[str, Any] | None = None,
    lobby_ranks: dict[Any, dict[str, Any]] | None = None,
    fast9_closed: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """The economy panel: call (level/roll/save), income forecast, pressure, streak advice, encounter hint, and the
    fast-9 route hint (``fast9_hint``, only when the Blitz or MetaTFT bundle is given; ``lobby_ranks``: the scout
    block's ``scout.lobby_ranks`` by slot for its board rank, else computed from ``match``; ``fast9_closed``: its
    ``closed`` input, the close of an earlier hint of this game)."""
    from dataclasses import replace

    from .advisor import econ_call  # advisor imports this module

    if hud is None and not match:
        return None
    missing: list[str] = []
    plan = level_plan(target_comp_plan)
    if plan is None:
        missing.append("没有目标阵容的节奏数据：用通用节奏表")
    else:
        plan = dict(plan, name=plan.get("name") or display_name(plan.get("name_ids") or [], setdata))
    hp_source = "hud"
    me = (match or {}).get("me") if isinstance((match or {}).get("me"), dict) else None
    if hud is not None and hud.hp is None and me and isinstance(me.get("health"), int):
        hud = replace(hud, hp=me["health"])
        hp_source = "eog"
    if hud is None or hud.hp is None:
        missing.append("没读到血量")
    if hud is None or hud.streak is None:
        missing.append("没读到连胜/连败")
    lobby_source = "given"
    if lobby is None:
        lobby, lobby_source = lobby_from(hud, match)
    if not lobby:
        missing.append("没有大厅血量")
    stage = hud.stage if hud is not None else (_as_of(match) or {}).get("stage")
    call = econ_call(hud, plan, lobby) if hud is not None else None
    if call is not None and call.kind == "none":
        missing.append(call.text)
    income = income_forecast(hud.gold, stage, hud.streak) if hud is not None else None
    press = pressure(hud.hp if hud else None, stage, hud.gold if hud else None, lobby, hud.streak if hud else None)
    if press is not None:
        press["hp_source"] = hp_source
        press["lobby_source"] = lobby_source
    streak = lose_streak_advice(hud.hp if hud else None, hud.gold if hud else None, stage, hud.streak if hud else None, plan)
    plan_out = None
    if plan:
        plan_out = {k: plan.get(k) for k in ("source", "comp_id", "type", "style", "roll_level", "roll_stage", "roll_gold", "level_stage", "note")}
        plan_out["name"] = plan["name"]
        plan_out["want_level"] = plan_level(plan, stage) if stage else None
    return {
        "stage": stage,
        "call": call.to_dict() if call else None,
        "plan": plan_out,
        "income": income,
        "pressure": press,
        "streak": streak,
        "encounter": encounter_hint(encounter_id, setdata),
        "fast9": (fast9_hint(hud, match, setdata, blitz, metatft, lobby_ranks, closed=fast9_closed)
                  if (blitz or metatft) and hud is not None else None),
        "missing": missing,
        "as_of": _as_of(match),
    }

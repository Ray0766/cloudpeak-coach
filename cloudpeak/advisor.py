"""Shadow advisor: deterministic calls at each decision point, logged (and shown live when advisor.show_live).

Economy and tempo follow the target comp's levelling plan when one is known (Blitz: the level each stage and
the gold rolled per level; else the MetaTFT ``levelling`` label), otherwise the generic tempo table most guides
teach. HP danger is judged by how many losses you can still take at this stage (:func:`econ.pressure`), not by a
fixed HP number. Nothing here calls a model. The point is measurement: after the game, every call is set beside
what the player actually did, and the player marks the disagreements. If the calls lose those comparisons, the
rules (or the idea of live advice) are wrong for this player.

Inputs are what the HUD reader sees (stage, gold, level, XP, own HP, streak, other players' HP), plus an
optional target comp and lobby list.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from . import econ
from .econ import parse_stage  # noqa: F401 - re-exported: callers import it from here
from .perceive import HudState

# Standard tempo: (stage, round) from which a level is expected (econ.STANDARD_LEVELS). Used when no comp plan
# is known; fast-8 / reroll lines deviate on purpose and are followed when the target comp is known.
LEVEL_TARGETS = econ.STANDARD_LEVELS
XP_PER_BUY = econ.XP_PER_BUY
GOLD_PER_BUY = econ.GOLD_PER_BUY
# The fixed LOW_HP = 40 / CRITICAL_HP = 20 thresholds are replaced by losses left (econ.LOW_LOSSES /
# econ.ALL_IN_LOSSES); at stage 4 they agree with the old numbers.
SPENT_MIN = 6  # gold gone between two points below this counts as saving (a sell, rounding)
SELL_SLACK = 30  # kept gold may exceed the gold read before by what selling units brought in
MIXED = "买经验并搜牌"  # infer_action: XP bought and more gold spent on the shop (agrees with a level and a roll call)
LEVEL_MIXED = "升级并搜牌"  # infer_action: the same when the XP bought crossed one level


@dataclass
class Call:
    kind: str  # "level" | "roll" | "save" | "none"
    text: str  # one short line in Chinese
    reasons: list[str] = field(default_factory=list)
    source: str = "rule"  # where the tempo came from: "blitz" | "metatft" | "rule" (the generic table)
    plan: str | None = None  # the target comp the tempo follows, when one is known

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def target_level(stage: tuple[int, int]) -> int:
    return econ.standard_level(stage)


def buys_to_level(xp: list[int] | None) -> int | None:
    if not xp or len(xp) != 2 or xp[1] <= 0:
        return None
    missing = max(0, xp[1] - xp[0])
    return -(-missing // XP_PER_BUY)


def econ_call(hud: HudState, plan: Any = None, lobby: list[dict[str, Any]] | None = None) -> Call:
    """Level / roll / save for this planning phase.

    ``plan``: a target comp (Blitz comp, MetaTFT comp, ``{"blitz": .., "metatft": ..}`` or an
    :func:`econ.level_plan` result); None uses the generic table. ``lobby``: ``[{health, strength|None, me}]``.
    """
    stage = parse_stage(hud.stage)
    if stage is None or hud.gold is None:
        return Call("none", "局面没读全，不出建议")
    if stage < (2, 1):
        return Call("none", "开局阶段，不出建议")
    gold, level, hp = hud.gold, hud.level, hud.hp
    lp = econ.level_plan(plan)
    source = lp["source"] if lp else "rule"
    label = econ.plan_label(lp) if lp else None

    def call(kind: str, text: str) -> Call:
        return Call(kind, text, reasons, source, label)

    if lp:
        want = econ.plan_level(lp, stage)
        reasons = [f"按 {label} 的节奏，{hud.stage} 该 {want} 级" + (f"，现在 {level} 级" if level is not None else ""), f"金币 {gold}"]
    else:
        want = target_level(stage)
        reasons = [f"{hud.stage} 的标准人口是 {want} 级" + (f"，现在 {level} 级" if level is not None else ""), f"金币 {gold}"]
    press = econ.pressure(hp, stage, gold, lobby, hud.streak) if hp is not None else None
    if hp is not None:
        reasons.append(f"血量 {hp}" + (f"，还能输约 {press['losses_left']['expected']} 场" if press else ""))

    if press and press["all_in"]:
        n = press["losses_left"]["expected"]
        if gold >= econ.ALL_IN_MIN_GOLD:
            return call("roll", f"血量危险（还能输约 {n} 场）：现在梭哈搜牌稳血")
        return call("roll", f"血量危险（还能输约 {n} 场），但只有 {gold} 金：卖闲置牌凑钱搜")
    if level is None:
        # The HP calls above and below need no level; the level / plan calls do. In a test game
        # of 2026-11-26 no level was read all game and the panel said "局面没读全" down to 5 HP.
        if press and press["level"] == "medium" and gold >= econ.LOW_ROLL_MIN_GOLD:
            return call("roll", f"血量偏低（还能输约 {press['losses_left']['expected']} 场）：搜到成型后再存钱")
        return call("none", "没读到等级：只在血量吃紧时给建议")
    if level < want:
        buys = buys_to_level(hud.xp)
        cost = None if buys is None else buys * GOLD_PER_BUY
        if cost is not None and cost <= gold:
            return call("level", f"升到 {level + 1} 级（约 {cost} 金）")
        if cost is not None:
            reasons.append(f"升级还差约 {cost - gold} 金")
    if press and press["level"] == "medium" and gold >= econ.LOW_ROLL_MIN_GOLD:
        return call("roll", f"血量偏低（还能输约 {press['losses_left']['expected']} 场）：搜到成型后再存钱")
    keep = min(econ.SLOW_ROLL_FLOOR, gold // 10 * 10)
    hold = f"保住 {keep} 金利息档" if keep > 0 else "攒到 10 金才有利息"
    if lp:
        roll, roll_stage = lp["roll_level"], parse_stage(lp["roll_stage"])
        if roll_stage is None:  # no stage for the plan's roll level: no roll-down call, only rolling above 50
            reasons.append(f"计划在 {roll} 级搜牌，但没有 {roll} 级的时点：只在 {econ.SLOW_ROLL_FLOOR} 金以上慢搜")
            excess = gold - econ.SLOW_ROLL_FLOOR
            if stage >= (4, 1) and excess >= econ.MIN_ROLL_GOLD:
                return call("roll", f"慢搜：花掉 {econ.SLOW_ROLL_FLOOR} 以上的 {excess} 金")
            return call("save", f"存钱（{hold}，{econ.SLOW_ROLL_FLOOR} 以上再慢搜）")
        if level >= roll and stage >= roll_stage:
            since = econ.rounds_between(roll_stage, stage) or 0
            if lp["style"] == "fast" and since < econ.ROLLDOWN_WINDOW and gold >= econ.MIN_ROLL_GOLD:
                avg = f"（该阵容在 {roll} 级平均搜 {lp['roll_gold']} 金）" if lp.get("roll_gold") else ""
                return call("roll", f"到 {roll} 级了：搜牌到成型{avg}")
            excess = gold - econ.SLOW_ROLL_FLOOR
            if excess >= econ.MIN_ROLL_GOLD:
                return call("roll", f"慢搜：花掉 {econ.SLOW_ROLL_FLOOR} 以上的 {excess} 金")
            return call("save", f"存钱（{hold}，{econ.SLOW_ROLL_FLOOR} 以上再慢搜）")
        reasons.append(f"计划 {lp['roll_stage']} 起在 {roll} 级搜牌，之前存钱")
        return call("save", f"存钱（{hold}）")
    if stage >= (4, 1) and gold > econ.SLOW_ROLL_FLOOR:
        return call("roll", f"利息已满：可花掉 {gold - econ.SLOW_ROLL_FLOOR} 金搜牌或升级")
    return call("save", f"存钱（{hold}）")


def infer_action_legacy(before: HudState, after: HudState | None) -> str:
    """The first version (kept to reproduce the 11-21 review numbers): flat income, any level-up counts as levelling."""
    if after is None or before.gold is None or after.gold is None or before.level is None or after.level is None:
        return "未知"
    if after.level > before.level:
        return "升级"
    income = 5 + min(5, before.gold // 10)
    spent = before.gold + income - after.gold
    if spent >= SPENT_MIN:
        return f"花了约 {spent} 金（买牌/搜牌/买经验）"
    return "存钱"


def _spent(before: HudState, after: HudState, ticks: int) -> int:
    """Gold the player spent between two decision points ``ticks`` planning rounds apart.

    Income is paid on the gold kept at the end of a planning phase (econ.round_income), so solve for the kept
    gold that leads to the gold read at ``after``. Streak gold counts when the HUD read it; win gold counts when
    both HP reads exist and HP did not drop. PvE loot is not known and shows up as negative spending.
    """
    assert before.gold is not None and after.gold is not None
    if ticks <= 0:
        return before.gold - after.gold
    b_stage = parse_stage(before.stage)
    assert b_stage is not None
    won = None
    if before.hp is not None and after.hp is not None and ticks == 1 and econ.is_pvp(b_stage):
        won = after.hp >= before.hp
    last_extra = econ.streak_gold(after.streak) if after.streak is not None else 0

    def end_gold(kept: int) -> int:
        g, r = kept, b_stage
        for i in range(ticks):
            nxt = econ.next_round(r)
            g += econ.base_income(nxt) + econ.interest(g)
            if i == ticks - 1:
                g += last_extra + (econ.WIN_GOLD if won else 0)
            r = nxt
        return g

    best = min(range(0, max(before.gold, after.gold) + SELL_SLACK), key=lambda k: (abs(end_gold(k) - after.gold), -k))
    return before.gold - best


def infer_action(before: HudState, after: HudState | None) -> str:
    """What the player did between two decision points, from the HUD alone (coarse).

    Two points in the same round add no income; a level-up the free XP alone explains is not a purchase;
    XP bought without levelling counts as following a level call; XP bought (levelling one level or not)
    with more gold spent on the shop counts as both.
    """
    if after is None or before.gold is None or after.gold is None or before.level is None or after.level is None:
        return "未知"
    b, a = parse_stage(before.stage), parse_stage(after.stage)
    ticks = econ.rounds_between(b, a) if b and a else None
    if ticks is None:
        return infer_action_legacy(before, after)
    spent = _spent(before, after, ticks)
    natural = econ.PASSIVE_XP * ticks
    xp_ok = bool(before.xp and after.xp and len(before.xp) == 2 and len(after.xp) == 2 and before.xp[1] > 0)
    if after.level > before.level:
        free_level = xp_ok and before.xp[0] + natural >= before.xp[1] and after.level == before.level + 1
        # passive XP alone leaves before + natural - needed: XP above that was bought
        bought = free_level and after.xp[0] - (before.xp[0] + natural - before.xp[1]) >= XP_PER_BUY
        if not free_level or bought:
            if xp_ok and after.level == before.level + 1:
                # XP bought = what crossed the level and the progress after it, minus the passive XP
                buys = max(0, -(-(after.xp[0] + before.xp[1] - before.xp[0] - natural) // XP_PER_BUY))
                rest = spent - buys * GOLD_PER_BUY  # gold beyond the XP buys: shop / rerolls
                if rest >= SPENT_MIN:
                    return f"{LEVEL_MIXED}（共花了约 {spent} 金，其中约 {rest} 金买牌/搜牌）"
            return "升级"
    elif after.level == before.level and xp_ok and after.xp[1] == before.xp[1]:
        gained = after.xp[0] - before.xp[0] - natural
        if gained >= XP_PER_BUY:
            rest = spent - gained // XP_PER_BUY * GOLD_PER_BUY  # gold beyond the XP buys: shop / rerolls
            if rest >= SPENT_MIN:
                return f"{MIXED}（未升级，共花了约 {spent} 金，其中约 {rest} 金买牌/搜牌）"
            return f"买经验（未升级，花了约 {max(spent, 0)} 金）"
    if spent >= SPENT_MIN:
        return f"花了约 {spent} 金（买牌/搜牌）"
    return "存钱"


def agrees(call: Call, action: str) -> bool | None:
    if call.kind == "none" or action == "未知":
        return None
    if call.kind == "level":
        return action == "升级" or action.startswith("买经验") or action.startswith(LEVEL_MIXED)
    if call.kind == "save":
        return action == "存钱"
    if call.kind == "roll":
        return action.startswith("花了") or action.startswith(MIXED) or action.startswith(LEVEL_MIXED)
    return None


def agreement(points: list[tuple[HudState, Call]], infer: Callable[[HudState, HudState | None], str] = infer_action) -> dict[str, Any]:
    """Calls against inferred actions over one game's decision points, in order (the review's agreement measure)."""
    rows = []
    for i, (hud, call) in enumerate(points):
        after = points[i + 1][0] if i + 1 < len(points) else None
        action = infer(hud, after)
        rows.append({"stage": hud.stage, "call": call.kind, "source": call.source, "action": action, "agree": agrees(call, action)})
    compared = [r for r in rows if r["agree"] is not None]
    disagree = [r for r in compared if r["agree"] is False]
    return {
        "points": len(rows),
        "compared": len(compared),
        "agree": len(compared) - len(disagree),
        "disagree": len(disagree),
        "disagree_by_call": dict(Counter(r["call"] for r in disagree)),
        "rows": rows,
    }

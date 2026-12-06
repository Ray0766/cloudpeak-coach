"""Augments that ask something of the player - a goal to reach, or a condition to keep every round - as reminders.

Which augments: read from each picked augment's own description in the set data (``RULES``: a pattern of its wording),
never from a list of names. On the Set 19 data of 2026-11-30 (367 augments) the rules match 23:

* goal - 棱彩巡演 ×9 (DA_19_*PrismaticTour*: 「棱彩任务」, the tour's goal its sentence 「在激活…的情况下…」 / 「…总星级达到
  21」), 作弊码 ×3 (「当你完成“作弊码”规定的动作序列时，获得1个奖励」), 远征 (「失去备战席最右侧栏位的弈子…总价值达到33金币时」),
  顶尖构筑 (「当你到达9级时」);
* round - 物尽其用 ×2 (「回合结束时，如果你的备战席没有任何装备」), 清晰头脑 / 纷乱头脑 (the bench empty / full at the
  round's end), 耐心是一种美德 (「如果你在上一回合未购买任何弈子」), 双子守护神 (「如果你的第一排有且只有2个弈子」), 好事成双
  (「如果你恰好登场了相同英雄的2个弈子」), 小分队 (「当你登场3个或更少的【心之钢】弈子时」), 乐队之战 (「如果你拥有2及以上的
  已激活乐队」).

Left out on purpose (nothing to do): rewards that come by themselves after some rounds (四分之三拍, 团队建设, 时间跳跃 ...),
by chance (意外之礼, 舞蹈派对), at a health threshold (神力天铸), or from fights alone (挖角: the units it hands over
count by themselves).

What a reminder says: the description's own sentence (the game's words: what to do and what it pays), and the progress
where a reading shows it - otherwise it says it cannot be seen. Readable: the player level (HUD), my board as the last
end-of-round write has it (a round behind: units, stars, traits), the item bench as the screen read it. Not readable:
the unit bench (the screen readers do not read it), what was bought, the front row, the 作弊码 sequence, the 远征 total.
A goal reached and a round condition met now leave the list (``status`` done / ok); the page shows the rest.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from .models import DEFAULT_LOCALE, pick_name

# (key, kind, the description's wording, the sentence quoted: the first sentence of the description that matches)
RULES: tuple[tuple[str, str, re.Pattern[str], re.Pattern[str]], ...] = (
    ("tour", "goal", re.compile(r"棱彩任务"), re.compile(r"情况下|激活时|总星级达到")),
    ("code", "goal", re.compile(r"当你完成.{0,8}规定的动作序列"), re.compile(r"当你完成")),
    ("expedition", "goal", re.compile(r"失去备战席.{0,40}总价值达到\d+"), re.compile(r"失去备战席|总价值达到")),
    ("level", "goal", re.compile(r"当你到达\d+级时"), re.compile(r"当你到达\d+级时")),
    ("bench", "round", re.compile(r"回合结束时.{0,12}备战席|回合结束时你的备战席"), re.compile(r"备战席")),
    ("nobuy", "round", re.compile(r"如果你在上一回合未购买"), re.compile(r"未购买")),
    ("front", "round", re.compile(r"如果你的第一排"), re.compile(r"第一排")),
    ("pair", "round", re.compile(r"如果你恰好登场了相同英雄的\d+个"), re.compile(r"恰好登场")),
    ("few", "round", re.compile(r"当你登场\d+个或更少的"), re.compile(r"或更少")),
    ("bands", "round", re.compile(r"如果你拥有\d+及以上的已激活"), re.compile(r"已激活")),
)
EQUIPMENT_KINDS = ("component", "completed", "emblem", "radiant", "artifact")  # 物尽其用's 装备 (消耗品除外); "other" mixes
# support items with consumables (幸运装备宝箱, 打捞术): not counted
SENTENCE = re.compile(r"[^。！!]+[。！!]?")
NOT_SEEN = "进度看不出（读屏和日志里都没有）"


QUOTED = 2  # sentences of the description quoted at most (远征: what happens each round, then what it pays)


def rule_of(desc: str) -> tuple[str, str, str] | None:
    """(key, kind, the quoted sentences) of a description that asks something, else None."""
    d = " ".join(str(desc or "").split())
    for key, kind, pat, quote in RULES:
        if pat.search(d):
            sents = [s.strip() for s in SENTENCE.findall(d) if quote.search(s)][:QUOTED]
            return key, kind, "".join(sents) or d
    return None


def _board(match: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [u for u in (((match or {}).get("me") or {}).get("board") or []) if isinstance(u, dict) and u.get("id")]


def _trait_units(board: Iterable[dict[str, Any]], trait_name: str, lk: Any) -> dict[str, int]:
    """My board's units carrying the trait named ``trait_name`` (as the set data names it): {unit id: its best star}."""
    out: dict[str, int] = {}
    for u in board:
        if any(lk.trait_name(t) == trait_name for t in lk.unit_traits(u["id"])):
            out[u["id"]] = max(out.get(u["id"], 0), int(u.get("star") or 1))
    return out


def _progress(key: str, sent: str, lk: Any, match: dict[str, Any] | None, level: int | None,
              bench: dict[str, Any] | None) -> tuple[str | None, str]:
    """(progress text or None, status: todo | ok | done | unknown) for one rule, from what was read."""
    board = _board(match)
    if key == "level":
        m = re.search(r"到达(\d+)级", sent)
        if m and isinstance(level, int):
            need = int(m.group(1))
            return (f"现在 {level} 级，到 {need} 级兑现", "done" if level >= need else "todo")
        return (None, "unknown")
    if key == "tour":
        bits, done = [], False
        stars = re.search(r"【(.+?)】的弈子总星级达到(\d+)", sent)
        if stars and board:
            got = sum(_trait_units(board, stars.group(1), lk).values())
            bits.append(f"{stars.group(1)} 总星级 {got}/{stars.group(2)}")
            done = got >= int(stars.group(2))
        need = re.search(r"【\((\d+)\)(.+?)】", sent)
        if need and board:
            bits.append(f"{need.group(2)} 现在 {len(_trait_units(board, need.group(2), lk))}/{need.group(1)} 个")
        lv = re.search(r"到达(\d+)级", sent)
        if lv and isinstance(level, int):
            bits.append(f"现在 {level}/{lv.group(1)} 级")
        if not bits:
            return (None, "unknown")
        rest = "" if stars else "，其余看不出"
        return ("、".join(bits) + ("（按上回合结算的场上）" if board else "") + rest, "done" if done else "todo")
    if key == "bench" and "装备" in sent:
        slots = (bench or {}).get("value") if isinstance(bench, dict) else None
        if not isinstance(slots, list):
            return (None, "unknown")
        n = sum(1 for s in slots if isinstance(s, dict) and not s.get("empty") and s.get("id")
                and getattr(lk.items.get(s["id"]), "kind", None) in EQUIPMENT_KINDS)
        return (f"装备栏现在有 {n} 件装备", "todo" if n else "ok")
    if key == "pair" and board:
        counts: dict[str, int] = {}
        for u in board:
            counts[u["id"]] = counts.get(u["id"], 0) + 1
        two = [lk.unit_name(uid) for uid, n in counts.items() if n == 2]
        return ((f"场上正好 2 个：{'、'.join(two)}", "ok") if two else ("场上还没有正好 2 个同名弈子", "todo"))
    if key == "few" and board:
        m = re.search(r"登场(\d+)个或更少的【(.+?)】", sent)
        if m:
            n = len(_trait_units(board, m.group(2), lk))
            return (f"{m.group(2)} 现在 {n} 个（按上回合结算的场上）", "ok" if n <= int(m.group(1)) else "todo")
    return (None, "unknown")


def quests_state(picks: Iterable[Any] | None, setdata: Any, lk: Any, match: dict[str, Any] | None = None,
                 level: int | None = None, bench: dict[str, Any] | None = None) -> dict[str, Any]:
    """The picked augments that ask something: ``{items: [{id, name, tier, kind, rule, text, progress, status}]}`` (text:
    the description's sentence; progress: what the readings show, or ``NOT_SEEN``; status: todo | ok | done | unknown),
    ``items`` empty when none does. ``picks``: the game's ``AugmentPicks`` view (dicts with ``id``) or ids."""
    by_id = {a.id: a for a in getattr(setdata, "augments", None) or []}
    items, seen = [], set()
    for p in picks or []:
        aid = p.get("id") if isinstance(p, dict) else p
        a = by_id.get(str(aid)) if aid else None
        if a is None or a.id in seen:
            continue
        seen.add(a.id)
        hit = rule_of(pick_name(a.desc or {}, DEFAULT_LOCALE) or "")
        if hit is None:
            continue
        key, kind, sent = hit
        progress, status = _progress(key, sent, lk, match, level, bench)
        items.append({"id": a.id, "name": a.name(), "tier": a.tier, "kind": kind, "rule": key, "text": sent,
                      "progress": progress if progress is not None else NOT_SEEN, "status": status})
    return {"items": items}

"""What the panel page and the game strip show, as structured fields: ``view_state(state) -> dict``.

Pure: built only from the panel's own blocks (``Panel.build`` output plus ``match``); nothing is read
from disk and nothing is computed again. The page renders these fields as they are and never takes a
server sentence apart itself. The existing blocks stay as they are (the review page and the tests read
them); this is one more block, ``state["view"]``.

Fields (each None when its inputs are missing; one part failing leaves the others, see ``errors``):

* ``phase``: none | carousel | offer | armory | planning | combat | out.
* ``call``: the econ call verb first: ``{kind, verb, action, situation, extra, lines: [{text, tone}],
  short: [{text, tone}], danger}`` (verb: D牌 / 梭哈 / 慢搜 / 花钱 / 升级 / 存钱; danger: the situation is the losses left).
* ``tempo``: ``{stage, level, want, pace, roll_level, roll_stage}`` (pace: 比计划快 / 按计划 / 比计划慢).
* ``stop``: D 到哪停 for the target: ``{stop, go: [row], opt: [row], done: [row]}``, row = ``{id, name,
  star, missing: [few, most], maybe, share, text}``.
* ``status``: the one line about the target, written here and drawn as it is (``status_view``): ``{state, standing,
  text, short, rival: {key, name}, provisional}``; ``carry_warn``: [str].
* ``alternatives``: ``{key: {tags: [{text, tone}], board_like}}`` (tags: 场上有 a/b, 装备合 a/b, n 人在争,
  主C 不在手).
* ``choice``: the in-game pick of three while no comp is locked or pinned (``choice_view``): the suggestion and its
  alternatives, each with its reasons in words.
* ``quests``: the picked augments' tasks still to do (``quests_view``): ``[{id, name, tier, kind, text, progress,
  status}]``, the description's own sentence and what the readings show of it.
* ``core_need``: the target's main carry lacks its core item (``comps.core_item``) and its components are not in hand:
  ``缺核心装：X（需要 A和B）``; None otherwise.
* ``gear``: what my items do for the target and each alternative, the item term their scores counted (``gear_view``);
  ``gear_held``: my items, ``{completed: [{item, name, where, where_text}], components: [...], bench_read, early,
  missing: [str]}`` (``where``: board | bench | last_seen, the last on a unit gone from the board since the write
  before; ``where_text`` the same in Chinese).
* ``overlays``: ``{comp key: {unit id: {have: [lo, hi], star, target, tag, text, none, shop}}}``
  (tag: shop | done | have | None) for the target and every ranked comp.
* ``units``: the target's unit progress rows; ``budget``.
* ``carries``: ``{unit id: {next: {item, name} | None, held: [item id]}}``.
* ``shop``: the five slots with a tag; ``buy``: ``{hits: [...], down: [...], up: [...]}``.
* ``transform``: ``{comp key: {add, sell, counts}}`` (where an item goes is said once, in ``gear``).
* ``offer``: the augment offer, ``{state, stage, head: {slot, id, name, reason, close}, cards: {slot:
  {tags, reroll, card_rank, letter, rank, pick, cls, desc}}}`` (desc: the Chinese description without the
  Worlds footnote, None when the client text is English).
* ``strength``: ``{state, name, text}``; ``fast9``: ``{verdict, text, fail, on, line}`` (``on``: the keys of the target and
  the alternatives that are fast-9 comps; ``line``: the call's one line about it, None when it says nothing).
* ``craft``: ``{emblems, bases, components}`` (``components``: what the components in hand become for the target,
  ``_plan_view``: build / keep / use / spare rows; with components only, ``emblems`` and ``bases`` are empty lists);
  ``combine``: what the bench components make and for whom, ``{pairs: [{components: [{id, name}], item, name, unit,
  unit_name}]}`` (only once the bench is read).
* ``out``: ``{note, standing}`` once the local player is out.
* ``readings``: the screen readings this game has not given, ``{missing: [{key, name, since, text}], derived:
  [{key, name, via, text}], conflicts: [{key, name, since, text}], line, lines, title}`` (``readings_view``); None
  when all are read.
* ``nextfoe``: the next (or running) fight's opponent and the odds (``nextfoe_view``): ``{round, state, phase, source,
  text, short, candidates: [{slot, name, share, p, health, last_met, tier, tier_text, why}], win: {tier, text, detail},
  note, method}``; built from ``state["nextfoe"]`` (``cloudpeak.nextfoe``).
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable

from . import comps as comps_mod
from .augments import PICK_CLOSE
from .comps import STAR_COMMON_PICK, STAR_MIN_GAIN

VERB = {"roll": "D牌", "level": "升级", "save": "存钱"}
REROLL = {"reroll": "建议刷新", "free": "刷了不亏", "keep": "留着", "none_left": "没有刷新次数", "unknown": "说不准"}
STREAK = {"continue": "继续连败", "stop": "止损"}
# match.phase is the last ETFTPhaseType the client log named: "PlanningDeparture" leaves planning (the
# fight is on), "CombatDeparture" leaves the fight (planning again)
COMBAT_PHASES = ("PlanningDeparture", "Combat", "CombatCeremony")


# words that name where a number came from ("（Blitz roll_6）", "（最近一次结算文件写入）")
_SOURCE_WORD = re.compile(r"Blitz|MetaTFT|TFT Academy|Academy|结算文件|HUD|屏幕|日志|攻略|统计")
# a clause that only reports a source's number ("Blitz 该阵容带它均名 3.50（阵容平均 4.00，400 局）")
_SOURCE_CLAUSE = re.compile(r"Blitz|MetaTFT|Academy|均名|\d 局")
# the Worlds / tournament souvenir line at the end of some augment descriptions ("…\n2024【画中灵】全球总决赛", "2024 云顶之弈澳门公开赛")
_WORLDS_TAIL = re.compile(r"\s*\d{4}\s*(?:【[^】]*】\s*全球总决赛|云顶之弈[^\n。；]*公开赛)\s*$")
# unresolved Riot localization tokens that occasionally leak into PBE zh_cn strings ("{Augment.Variant.Foo.Tooltip}")
_RAW_TOKEN = re.compile(r"\{[A-Za-z0-9_.-]+\}")
_CJK = re.compile(r"[一-鿿]")
OPT_STAR_MIN_SHARE = 10  # an optional star reached by fewer % of the boards is not shown (noise at Master+)


def _drop_source_parens(s: str) -> str:
    """``s`` without the (possibly nested) full-width parentheses whose text names a data source."""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(s):
        if ch == "（":
            if depth == 0:
                out.append(s[start:i])
                start = i
            depth += 1
        elif ch == "）" and depth:
            depth -= 1
            if depth == 0:
                group = s[start:i + 1]
                if not _SOURCE_WORD.search(group):
                    out.append(group)
                start = i + 1
    out.append(s[start:])
    return "".join(out)


def no_source(text: Any) -> str:
    """A server sentence without the parentheses that name its data source (nested ones too), and
    without the clauses (between "；") that only report a source's numbers."""
    s = _drop_source_parens(str(text or ""))
    parts = [p for p in s.split("；") if p.strip() and not _SOURCE_CLAUSE.search(p)]
    return re.sub(r"\s+的", " 的", "；".join(parts)).strip()


def no_parens(text: Any) -> str:
    """``text`` without its (possibly nested) full-width parentheses: the numbers behind a verdict."""
    out, depth = [], 0
    for ch in str(text or ""):
        if ch == "（":
            depth += 1
        elif ch == "）" and depth:
            depth -= 1
        elif not depth:
            out.append(ch)
    return "".join(out).strip()


def augment_desc(text: Any) -> str | None:
    """An augment's description as the page shows it: without the Worlds / tournament souvenir line or unresolved
    localization tokens; None when the client's zh_cn text is English (a few PBE augments)."""
    s = _RAW_TOKEN.sub("", str(text or ""))
    s = _WORLDS_TAIL.sub("", s)
    s = re.sub(r"[ \t]{2,}", " ", s).strip()
    return s if s and _CJK.search(s) else None


def _get(d: Any, *path: str) -> Any:
    for k in path:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _span(a: Any, b: Any) -> str:
    return f"{a}" if a == b or not _num(b) else f"{a}–{b}"


def _target_key(state: dict[str, Any]) -> Any:
    t = state.get("target")
    return t.get("key") if isinstance(t, dict) and t.get("found") else None


# ------------------------------------------------------------------ phase


def player_out(state: dict[str, Any]) -> bool:
    """The local player is out: health 0 or less / not alive in the newest write, a frozen target, or a
    block saying so (``out_note``)."""
    me = _get(state, "match", "me") or {}
    health = me.get("health")
    if (_num(health) and health <= 0) or me.get("alive") is False:
        return True
    if _get(state, "target", "lead", "frozen"):
        return True
    return any(isinstance(state.get(k), dict) and state[k].get("out_note") for k in ("econ", "comps", "items"))


def phase(state: dict[str, Any]) -> str:
    if not state.get("match"):
        return "none"
    if player_out(state):
        return "out"
    aug = state.get("augments")
    if isinstance(aug, dict) and aug.get("state") == "active" and aug.get("cards"):
        return "offer"
    if _get(state, "items", "armory", "active"):
        return "armory"
    if _get(state, "items", "carousel", "active"):
        return "carousel"
    if str(_get(state, "match", "phase") or "") in COMBAT_PHASES:
        return "combat"
    return "planning"


# ------------------------------------------------------------------ econ call


def split_call(call: dict[str, Any] | None) -> dict[str, Any] | None:
    """``advisor.econ_call``'s sentence as verb + action (+ situation, + extra): the verb first.

    The sentences are the advisor's own templates ("血量偏低（还能输约 3 场）：搜到成型后再存钱", "升到 9 级（约
    40 金）", "存钱（保住 50 金利息档）", "慢搜：花掉 …"); anything else keeps its whole text as the action."""
    if not isinstance(call, dict) or not call.get("text"):
        return None
    kind = call.get("kind") or "none"
    text = str(call["text"]).strip()
    out: dict[str, Any] = {"kind": kind, "verb": VERB.get(kind), "action": text, "situation": None, "extra": None}
    if kind == "none":
        out["verb"] = None
        return out
    if text.startswith("存钱（") and text.endswith("）"):
        first, _, rest = text[3:-1].partition("，")
        out.update(verb="存钱", action=first, extra=rest or None)
        return out
    head, sep, tail = text.partition("：")
    action = tail if sep else text
    if sep:
        if head.startswith("慢搜"):
            out["verb"] = "慢搜"
        elif head == "利息已满":
            out.update(verb="花钱", situation=head)
        else:
            out["situation"] = head
    if action.startswith("现在梭哈"):
        out["verb"], action = "梭哈", action[len("现在梭哈"):] or "搜牌"
    elif "凑钱搜" in action:
        out["verb"] = "梭哈"
    if action.endswith("）") and "（" in action:  # "搜牌到成型（该阵容在 6 级平均搜 71 金）", "升到 9 级（约 40 金）"
        a, _, p = action.rpartition("（")
        action, out["extra"] = a.strip(), p[:-1]
    out["action"] = action
    if out["situation"]:  # "血量偏低（还能输约 3 场）" / "…（还能输约 1 场），但只有 9 金"
        out["situation"] = out["situation"].replace("），但", " · ").replace("（", " · ").replace("）", "").replace("，但", " · ")
    return out


def tempo_line(reasons: list[Any] | None) -> str | None:
    """The call's first reason without the plan's name and source: "按计划 4-1 该 6 级，现在 8 级"."""
    r0 = str((reasons or [None])[0] or "")
    if not r0:
        return None
    if "的节奏，" in r0:
        return "按计划 " + r0.split("的节奏，", 1)[1]
    return no_source(r0)


def call_view(state: dict[str, Any]) -> dict[str, Any] | None:
    econ = state.get("econ") if isinstance(state.get("econ"), dict) else {}
    call = econ.get("call") or _get(state, "advice", "call")
    out = split_call(call)
    if out is None:
        return None
    lines: list[dict[str, Any]] = []
    short: list[dict[str, str]] = []
    out["danger"] = "还能输" in (out["situation"] or "")
    if out["situation"]:
        short.append({"text": out["situation"], "tone": "red" if out["danger"] else ""})
    tl = tempo_line(call.get("reasons"))
    if tl and out["kind"] != "none":
        lines.append({"text": tl, "tone": ""})  # not in short: the strip's card has the tempo row
    pr = econ.get("pressure") if isinstance(econ.get("pressure"), dict) else None
    if pr and pr.get("text") and not out["danger"]:
        lines.append({"text": no_source(pr["text"]), "tone": "red" if pr.get("level") == "high" else ""})
        n = _get(pr, "losses_left", "expected")
        if _num(n):
            short.insert(0, {"text": f"还能输约 {n} 场", "tone": "red" if pr.get("level") in ("high", "medium") else ""})
    keep = _get(econ, "income", "keep", "free_to_spend")
    if _num(keep) and keep > 0:
        lines.append({"text": f"花 {keep} 金以内不掉利息", "tone": ""})
    sk = econ.get("streak") if isinstance(econ.get("streak"), dict) else None
    if sk and sk.get("advice") in STREAK and sk.get("text"):
        lines.append({"text": f"{STREAK[sk['advice']]}：{no_source(sk['text'])}", "tone": "hot"})
        tail = no_source(sk["text"]).split("：")[-1]
        short.append({"text": tail, "tone": ""})
    enc = econ.get("encounter") if isinstance(econ.get("encounter"), dict) else None
    if enc and enc.get("kind") not in (None, "none") and enc.get("text"):
        lines.append({"text": f"奇遇 {enc.get('name') or ''}：{no_source(enc['text'])}", "tone": ""})
    out["lines"] = lines
    out["short"] = short
    return out


def tempo_view(state: dict[str, Any]) -> dict[str, Any] | None:
    plan = _get(state, "econ", "plan")
    level = _get(state, "pool", "level")
    if not _num(level):
        level = _get(state, "advice", "level")
    stage = _get(state, "econ", "stage") or _get(state, "advice", "stage")
    if not isinstance(plan, dict) and not stage:
        return None
    want = plan.get("want_level") if isinstance(plan, dict) else None
    pace = None
    if _num(level) and _num(want):
        pace = "比计划快" if level > want else ("比计划慢" if level < want else "按计划")
    return {"stage": stage, "level": level if _num(level) else None, "want": want, "pace": pace,
            "roll_level": plan.get("roll_level") if isinstance(plan, dict) else None,
            "roll_stage": plan.get("roll_stage") if isinstance(plan, dict) else None}


# ------------------------------------------------------------------ the target comp


def _star_row(r: dict[str, Any], kind: str) -> dict[str, Any]:
    miss = list(r.get("missing") or [0, 0])
    share = round((r.get("pick_rate") or 0) * 100)
    tail = "日志里张数可能已够，看看备战席" if r.get("maybe") else "还差 " + _span(miss[0], miss[1]) + " 张"
    text = f"{r.get('name')} {r.get('star')}★，{tail}"
    if kind == "opt":
        text = f"{r.get('name')} {r.get('star')}★，只有 {share if share else '<1'}% 的棋盘做到，{tail}"
    elif kind == "done":
        text = f"{r.get('name')} {r.get('star')}★ 已到"
    return {"id": r.get("id"), "name": r.get("name"), "star": r.get("star"), "missing": miss, "maybe": bool(r.get("maybe")),
            "share": share, "text": text}


def _pct(p: Any) -> str | None:
    if not (isinstance(p, (list, tuple)) and len(p) == 2 and _num(p[0]) and _num(p[1])):
        return None
    lo, hi = round(p[0] * 100), round(p[1] * 100)
    return f"{lo}%" if lo == hi else f"{lo}–{hi}%"


def with_pool(stop: dict[str, Any] | None, units: list[dict[str, Any]]) -> dict[str, Any] | None:
    """D 到哪停's rows to chase (go / opt) with what the card's units table said of them, now that the table is gone
    (the plan of 2026-11-29: its copies left and chance go to D 到哪停): ``left`` (at most left in the pool), ``p`` (the
    chance within the budget, ``units_view``), and a clause on ``text``: 「池里最多剩 N 张 · 预算内做到 X%」."""
    if not isinstance(stop, dict):
        return stop
    by = {u.get("id"): u for u in units or [] if isinstance(u, dict)}
    for kind in ("go", "opt"):
        for r in stop.get(kind) or []:
            u = by.get(r.get("id")) or {}
            r["left"], r["p"] = u.get("left"), u.get("p")
            bits = ([f"池里最多剩 {u['left']} 张"] if _num(u.get("left")) else []) + ([f"预算内做到 {_pct(u.get('p'))}"] if _pct(u.get("p")) else [])
            if bits:
                r["text"] = f"{r['text']}（{' · '.join(bits)}）"
    return stop


def _no_copy(r: dict[str, Any]) -> bool:
    """Not one copy of the unit yet (board or ledger)."""
    c = r.get("copies")
    return isinstance(c, (list, tuple)) and len(c) == 2 and _num(c[1]) and c[1] <= 0


def stop_view(state: dict[str, Any], key: Any = None) -> dict[str, Any] | None:
    """D 到哪停 as rows (``comps.star_advice``'s rule: worth chasing = gain >= STAR_MIN_GAIN; standard =
    reached by >= STAR_COMMON_PICK of the boards; the rest are optional). ``idle`` while the call is not to roll or
    level (``none``: the opening, a call that waits; ``save``): no row to chase then (a real game showed "伊泽瑞尔
    3★ 差 9 张 · 内瑟斯 3★ 差 9 张" from 2-1 to 3-3 with no copy of either). A unit with no copy yet is not a row to
    chase either. ``twin``: the comp whose star conditions these are (a MetaTFT target borrows its main carry's
    Blitz comp's)."""
    key = key or _target_key(state)
    st = next((s for s in _get(state, "comps", "stars") or [] if isinstance(s, dict) and s.get("key") == key), None)
    if not st or not st.get("available"):
        return None
    call = split_call(_get(state, "econ", "call") or _get(state, "advice", "call"))
    idle = call is not None and call["kind"] in ("none", "save")
    rows = [r for r in st.get("rows") or [] if isinstance(r, dict)]
    worth = [r for r in rows if (r.get("gain") or 0) >= STAR_MIN_GAIN]
    standard = [r for r in worth if (r.get("pick_rate") or 0) >= STAR_COMMON_PICK]
    todo = [r for r in standard if not r.get("met")]
    go = [] if idle else [r for r in todo if not _no_copy(r)][:2]
    opt = [] if idle else [r for r in worth if not r.get("met") and not _no_copy(r)
                           and OPT_STAR_MIN_SHARE / 100 <= (r.get("pick_rate") or 0) < STAR_COMMON_PICK][:2]
    done = [r for r in standard if r.get("met")][:3]
    return {"stop": not todo, "idle": idle, "go": [_star_row(r, "go") for r in go], "opt": [_star_row(r, "opt") for r in opt],
            "done": [_star_row(r, "done") for r in done], "twin": _get(st, "twin", "name")}


def _names(rows: Any) -> str:
    return "、".join(str(r.get("name") or r.get("id")) for r in rows or [] if isinstance(r, dict))


def status_view(state: dict[str, Any]) -> dict[str, Any] | None:
    """The one line about the target (the card under its head, the strip's 目标 row), from the target block: no score
    in it. ``{state, standing, text, short, rival, provisional}``:

    * ``standing``: how the target stands now - open (nothing of my board is sunk in it, ``target.commit``: the card is
      the closest comp, provisional), behind (its first alternative is a margin above it), close (within the margin
      either way), clear (it leads by the margin or more: no line), locked;
    * ``state``: "switched" in the round the target changed (from which comp and why, then the standing), else the
      standing;
    * ``text``: the line; ``short``: the strip's few words, about how the target stands now (刚换目标 in the round it
      changed while it leads: where it came from is the card's), pointing at the first alternative by its main carry
      (X 那套), as 同主C 另一配法 when it has the target's main carry, or at n 套 when several take over next round; ``rival``: the comp the line
      names (the first alternative, the one the strip's 换一套 locks first); ``provisional``: an unlocked target nothing
      is sunk in (卡头「暂定」).

    The comp it says the target changes to is the first alternative only while that one is the only comp that takes
    over next round (``lead.heirs``); with others it says the best of them then takes over, and a comp it does not
    name that would is counted in a clause of its own.

    None without a target, once I am out, or once its lead is frozen."""
    t = state.get("target") if isinstance(state.get("target"), dict) and state["target"].get("found") else None
    lead = t.get("lead") if t is not None and isinstance(t.get("lead"), dict) else None
    if t is None or lead is None or lead.get("frozen") or player_out(state):
        return None
    margin = float(lead.get("margin") or 0.0)
    rounds = int(lead.get("rounds") or 1)
    gap = lead.get("gap") if _num(lead.get("gap")) else None
    alts = [a for a in t.get("alternatives") or [] if isinstance(a, dict) and a.get("key")]
    first = alts[0] if alts else None
    vs = lead.get("versus") if isinstance(lead.get("versus"), dict) and first and lead["versus"].get("key") == first["key"] else {}
    ch = lead.get("challenger") if isinstance(lead.get("challenger"), dict) else {}
    done = int(ch.get("rounds") or 0) if first and ch.get("key") == first["key"] else 0
    left = max(1, rounds - done)
    heirs = [k for k in lead.get("heirs") or [] if k]  # the comps that take over next round if still a margin above
    others = [k for k in heirs if not first or k != first["key"]]
    many = bool(first) and first["key"] in heirs and bool(others)  # the first alternative and others: the best of them
    commit = t.get("commit") if isinstance(t.get("commit"), dict) else {}
    pinned = bool(t.get("pinned"))
    provisional = not pinned and commit.get("held") is False
    y = f"「{first['name']}」" if first else ""
    carry = vs.get("carry_name") or (first or {}).get("name")
    # the strip's name for it: its main carry's comp, which says nothing when the target has that carry too
    them = "同主C 另一配法" if vs.get("same_carry") else f"{carry} 那套"
    rival = {"key": first["key"], "name": first["name"]} if first else None
    out = {"state": None, "standing": None, "text": None, "short": None, "rival": rival, "provisional": provisional}
    if pinned:  # locked in this game (lock "game", 卡头「本局锁定」) or pinned before it (卡头「赛前置顶」)
        out["state"] = out["standing"] = "locked"
        if first and gap is not None and -gap >= margin:
            held = "已锁定" if t.get("lock") == "game" else "已置顶"
            out["text"], out["short"] = f"{held}；按现在的棋盘{y}更合", f"{them}更合"
        return out
    now: str | None = None
    if provisional:
        standing, short = "open", "方向未定"
        on, of = commit.get("on_board") or 0, commit.get("of") or 0
        if not [u for u in _get(state, "match", "me", "board") or [] if isinstance(u, dict)]:
            now = "方向未定：还没有棋子，先按强度给一套"  # my board is empty: the strongest comp stands in
        else:  # the closest comp only while none of the alternatives ranks above it
            now = (f"方向未定：场上只有这套的 {on}/{of} 个棋子" if on else "方向未定：场上没有这套的棋子") + (
                "，这张卡是最接近的一套" if first is None or gap is None or gap >= 0 else "，暂按这套")
        if first and gap is not None and abs(gap) < margin:
            now += f"；{y}一样接近"
        elif first and gap is not None and -gap >= margin:
            now += (f"；{y}等 {len(heirs)} 套现在更合，再 {left} 回合还这样就换给那时最合的一套" if many
                    else f"；{y}现在更合，再 {left} 回合还这样就换过去")
    elif first is None or gap is None or gap >= margin:
        standing, short = "clear", None
    elif -gap >= margin and many:  # which one takes over is not known yet: nor its main carry
        standing, short = "behind", f"{len(heirs)} 套更合 · 再 {left} 回合换"
        now = f"{y}等 {len(heirs)} 套更合你现在的棋盘（已连续 {done}/{rounds} 回合），再 {left} 回合还这样就换给那时最合的一套"
    elif -gap >= margin:
        standing, short = "behind", f"{them}更合 · 再 {left} 回合换"
        now = (f"{y}更合你现在的棋盘（已连续 {done}/{rounds} 回合），再 {left} 回合还这样就换过去" if done
               else f"{y}更合你现在的棋盘，结算后还这样才开始算")
        if vs.get("same_carry"):
            now += "；主C 相同，装备不用动"
        elif vs.get("carry_name"):
            now += f"；主C 要换成 {vs['carry_name']}"
    else:
        standing, short = "close", f"和{them}差不多" if vs.get("same_carry") else f"和 {them}差不多"
        if vs.get("same_carry"):
            now = f"和{y}差不多：主C 都是 {vs.get('carry_name')}，装备不用动"
            if vs.get("only_target"):
                now += f"；这套另要 {_names(vs['only_target'])}"
            if vs.get("only_rival"):
                now += f"{'，' if vs.get('only_target') else '；'}那套另要 {_names(vs['only_rival'])}"
        elif vs.get("both_need"):
            now = f"和{y}差不多：两套都要 {_names(vs['both_need'])}，先拿这些"
        elif vs.get("both_have"):
            now = f"和{y}差不多：两套共用的棋子你都有了，看先来哪个主C"
        else:
            now = f"和{y}差不多：两套没有共用的棋子，先别为其中一套卖棋子"
    if others and not many:  # comps the line does not name take over next round if still a margin above
        note = f"另有 {len(others)} 套已连续 {rounds - 1}/{rounds} 回合更合，再 1 回合还这样就换给其中最合的一套"
        now = f"{now}；{note}" if now else note
    out["standing"] = out["state"] = standing
    pn = t.get("promise_note") if t is not None else None  # a certain 3-star no comp carries (panel.promise_note): said first
    if pn:
        now = f"{pn}；{now}" if now else pn
    out["text"], out["short"] = now, short
    changed = lead.get("changed") if isinstance(lead.get("changed"), dict) else None
    if changed and changed.get("from"):
        promise = next((str(f.get("text")) for f in t.get("fixed") or [] if isinstance(f, dict) and f.get("kind") == "augment"), None)
        why = ("你手里没有它的棋子" if changed.get("why") == "no_units"
               else (promise or "海克斯必出三星的弈子在这套里") if changed.get("why") == "augment"
               else f"它连续 {rounds} 回合不如这套合你的棋盘和装备")
        head = f"从「{changed['from']}」换来：{why}" + ("（主C 没变，装备不用动）" if changed.get("kind") == "variant" else "")
        out["state"] = "switched"
        out["text"] = head + (f"；{now}" if now else "")
        # how it stands now; the comp it came from is the card's (a 23-character name was cut in the strip at 980x438
        # and 490x219, and it was not the comp 换一套 locks first)
        out["short"] = short or "刚换目标"
    uses = uses_view(t)
    out["uses"] = uses
    if uses and out["state"] == "switched" and not short:  # the strip says what the new target is for
        out["short"] = f"按「{uses['first']}」换的目标"
    return out


def uses_view(t: dict[str, Any] | None) -> dict[str, Any] | None:
    """What of my hand the target's score counts (``target.hand``: picked augments, emblems), for the line under the
    card's head: ``{text: "用得上：海克斯「A」· 纹章 B", first}``; None when it counts none."""
    hand = (t or {}).get("hand") if isinstance((t or {}).get("hand"), dict) else {}
    augs = [str(n) for n in _get(hand, "augments", "names") or []]
    ems = [str(n) for n in _get(hand, "emblems", "names") or []]
    if not augs and not ems:
        return None
    bits = [f"海克斯「{n}」" for n in augs] + ems  # an emblem's name says 纹章
    return {"text": "用得上：" + " · ".join(bits), "first": (augs or ems)[0]}


def carry_warn(state: dict[str, Any]) -> list[str]:
    if player_out(state):
        return []
    carry = _get(state, "target", "hand", "carry")
    if not isinstance(carry, dict) or not _num(carry.get("points")) or carry["points"] >= 0:
        return []
    if carry.get("ledger_only"):  # bought, not seen on the board: on the bench or sold, the player knows which
        return []
    name = carry.get("carry_name")
    return [f"主C {name} 不在手"] if name else []


_ITEMS_TAG = re.compile(r"装备合 (\d+)/(\d+)$")


def why_tags(why: Any) -> list[dict[str, str]]:
    """The parts of an alternative's ``why`` (``comps._why``) worth a glance: how much of it is on the
    board, how many of my completed items its item holders take (red when none of ITEM_COMMIT_MIN or more),
    who contests it, a missing carry; the score inputs (均名, 核心, 纹章) are left out."""
    out = []
    for part in str(why or "").split(" · "):
        part = part.strip()
        m = _ITEMS_TAG.match(part)
        if part.startswith("场上有"):
            if part.startswith("场上有 0/"):
                continue
            out.append({"text": no_parens(part), "tone": ""})
        elif m:
            none = int(m.group(1)) == 0 and int(m.group(2)) >= comps_mod.ITEM_COMMIT_MIN
            out.append({"text": part, "tone": "red" if none else ""})
        elif part.endswith("人在争"):
            out.append({"text": part, "tone": "red"})
        elif part.startswith("主C ") and "不在手" in part:
            out.append({"text": re.sub(r"（[+\-−]?[\d.]+）$", "", part), "tone": "red"})
    return out


def alternatives_view(state: dict[str, Any]) -> dict[str, Any]:
    """Per alternative: its tags, whether it is the board's look-alike, the emblems in hand it plays and the target does
    not (``emblems``: their names), whether fast 9 is open and it is a fast-9 comp (``fast9``); once the player is out
    the in-game parts are left out. Whether it scores above the target is not shown: the line about the target
    (``status_view``) says what matters of that once."""
    bc = _get(state, "comps", "board_comp")
    out_now = player_out(state)
    # the emblems in hand the target does not play, each with the comps its trait suits (comps.emblem_comps): an
    # alternative among them is tagged 用得上 X; fast 9 open and the alternative a fast-9 comp: 现在能走九五
    ec = {r.get("trait"): {c.get("key") for c in r.get("comps") or [] if isinstance(c, dict)}
          for r in _get(state, "comps", "emblem_comps") or [] if isinstance(r, dict)}
    held_emblems: dict[str, set] = {}
    for e in _get(state, "items", "craft", "emblems") or []:
        if isinstance(e, dict) and not e.get("in_target") and e.get("name"):
            held_emblems.setdefault(str(e["name"]), set()).update(ec.get(e.get("trait")) or set())
    fast9_open = _get(state, "econ", "fast9", "verdict") == "open"
    out = {}
    for a in _get(state, "target", "alternatives") or []:
        if not isinstance(a, dict) or not a.get("key"):
            continue
        emblems = [] if out_now else [e for e, keys in held_emblems.items() if a["key"] in keys]
        out[a["key"]] = {"tags": [] if out_now else why_tags(a.get("why")),
                         "board_like": bool(not out_now and isinstance(bc, dict) and bc.get("key") == a["key"]),
                         "emblems": emblems, "fast9": bool(not out_now and fast9_open and a.get("fast9"))}
    return out


def choice_view(state: dict[str, Any]) -> dict[str, Any] | None:
    """The in-game pick while no comp is chosen: the target is the panel's own suggestion (no lock this game, no pin)
    and the player is in a game. ``{comps: [{key, name, carry_name (its main carry's), levelling, avg_place, anchor, on_board, of, suggested, tier
    ({tier, source, expert}: ``panel.tier_view``), fixed (``comps.fixed_reasons``), over_tier (the suggestion only: why it
    is above a better tier, ``panel.over_tier``), variants (the other copies of its comp: ``comps.variants_of``), reasons:
    {good, bad, info}}]}`` - the suggestion first, then its
    alternatives (``panel.ALTERNATIVES``: three in all), each with the
    reasons its own score gave (``panel.pick_reasons``, no score shown). None once a comp is locked or pinned, out of a
    game, once the player is out, or with nothing to choose between (fewer than two comps)."""
    t = _get(state, "target")
    if not isinstance(t, dict) or not t.get("found") or t.get("pinned") or t.get("lock") in ("game", "pin") or player_out(state):
        return None
    if phase(state) in ("none", "out"):
        return None
    alts = [a for a in t.get("alternatives") or [] if isinstance(a, dict) and a.get("key")]
    if not alts:
        return None

    def entry(c: dict[str, Any], suggested: bool) -> dict[str, Any]:
        anchor = c.get("anchor") if isinstance(c.get("anchor"), dict) else None
        commit = c.get("commit") if isinstance(c.get("commit"), dict) else {}
        return {"key": c["key"], "name": c.get("name"), "carry_name": c.get("carry_name"), "levelling": c.get("levelling"), "avg_place": c.get("avg_place"),
                "anchor": anchor, "suggested": suggested, "tier": c.get("tier") if isinstance(c.get("tier"), dict) else None,
                "fixed": [f for f in c.get("fixed") or [] if isinstance(f, dict)],
                "over_tier": t.get("over_tier") if suggested and isinstance(t.get("over_tier"), dict) else None,
                "on_board": c.get("on_board") if "on_board" in c else commit.get("on_board"),
                "of": c.get("of") if "of" in c else commit.get("of"),
                "variants": [v for v in c.get("variants") or [] if isinstance(v, dict)],
                "reasons": c.get("reasons") if isinstance(c.get("reasons"), dict) else {"good": [], "bad": []}}

    return {"comps": [entry(t, True)] + [entry(a, False) for a in alts]}


def quests_view(state: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The picked augments' tasks to remind of now (the panel's ``quests`` block, cloudpeak/quests.py): the ones not done
    and not met this round - a goal reached and a round condition met now leave the list; one whose progress cannot be
    seen stays. ``[{id, name, tier, kind, text, progress, status}]``; None when there is none, out of a game or out."""
    items = _get(state, "quests", "items")
    if not isinstance(items, list) or player_out(state) or phase(state) in ("none", "out"):
        return None
    keep = [{k: q.get(k) for k in ("id", "name", "tier", "kind", "text", "progress", "status")}
            for q in items if isinstance(q, dict) and q.get("status") in ("todo", "unknown")]
    return keep or None


_FROM_SHORT = {"board": "{}身上", "last_seen": "{}身上，不在场上", "bench": "装备栏"}


def _moves(g: dict[str, Any]) -> str | None:
    """The items that have to move to their holder in one comp, one line (the card's 装备 section, in words, under the
    line about the target: that section is below the first screen of the panel's window): 「无尽（甲身上）→ 乙；板甲
    （装备栏）→ 丙」; None when every item is on its holder already."""
    out = []
    for a in g.get("assigned") or []:
        if not isinstance(a, dict) or a.get("stays") or not a.get("to_name") or a.get("where") not in _FROM_SHORT:
            continue
        if a["where"] != "bench" and not a.get("on_name"):
            continue
        out.append(f"{a.get('name') or a.get('item')}（{_FROM_SHORT[a['where']].format(a.get('on_name'))}）→ {a['to_name']}")
    return "；".join(out) or None


def _gear_rows(g: dict[str, Any]) -> dict[str, Any]:
    """One comp's item term (``panel.gear_of``) as the card's 装备 section draws it, and its moves in words (``moves``)."""
    assigned = []
    for a in g.get("assigned") or []:
        if not isinstance(a, dict):
            continue
        row = {k: a.get(k) for k in ("item", "name", "to_unit", "to_name", "to_cost", "fit", "core")}
        # where it is now when it has to move to its holder (the bench, another unit); nothing when it stays
        row["from"] = None if a.get("stays") else (_where(a.get("where"), a.get("on_name")) or None)
        # off a unit only with a remover (it takes all its items off) or by selling the unit
        row["remover"] = bool(not a.get("stays") and a.get("where") in ("board", "last_seen") and a.get("on_name"))
        assigned.append(row)
    return {"carry": g.get("carry"), "carry_name": g.get("carry_name"), "carry_cost": g.get("carry_cost"), "matched": g.get("matched"),
            "held": g.get("held"), "assigned": assigned, "reach": g.get("reach", True) is not False, "shared": g.get("shared"),
            "missing": [{k: x.get(k) for k in ("item", "name", "count", "have")} for x in g.get("missing") or [] if isinstance(x, dict)],
            "far": _far_text(g), "moves": _moves(g)}


def gear_view(state: dict[str, Any]) -> dict[str, Any] | None:
    """What my items do for the target and for each alternative (their own item term, as their scores counted it:
    ``target.gear``, ``alternatives[].items``): ``{comp key: {carry, carry_name, carry_cost, matched, held, assigned:
    [{item, name, to_unit, to_name, to_cost, fit, core, from, remover}], missing: [{item, name, count, have}], reach,
    shared, far}}`` (``from``: where the item is when it has to move to its holder, e.g. 装备栏 / 在X身上, None when it
    is on it already; ``far``: why my items do not count for it, from 4-1 out of their reach; ``moves``: the items that
    have to move, in one line). None out of a game or once I am out. The card's 装备 section is the one place that says
    where an item goes (``moves`` is its own rows in words)."""
    t = state.get("target") if isinstance(state.get("target"), dict) and state["target"].get("found") else None
    if t is None or player_out(state) or not isinstance(_get(state, "comps", "gear_held"), dict):
        return None
    out = {}
    if isinstance(t.get("gear"), dict):
        out[t["key"]] = _gear_rows(t["gear"])
    for alt in t.get("alternatives") or []:
        if isinstance(alt, dict) and alt.get("key") and isinstance(alt.get("items"), dict):
            out[alt["key"]] = _gear_rows(alt["items"])
    return out


def _far_text(c: dict[str, Any]) -> str | None:
    """Why my items do not count for a comp out of reach (``comps.item_reach``), one line; None in reach."""
    if c.get("reach", True) is not False:
        return None
    shared = c.get("shared")
    have = f"只有 {shared:g} 个" if _num(shared) else "不够"
    return f"你场上和它相同的棋子{have}（不到 {comps_mod.ITEMS_REACH_SHARED:g} 个）：装备不算进它的分数"


def gear_held_view(state: dict[str, Any]) -> dict[str, Any] | None:
    """My completed items and components (``where``: board / bench / last_seen, ``where_text`` in Chinese), whether the
    item bench was read, whether the early item weight applies, and what is missing (one line each): the top of the
    card's 装备 section (``comps.gear_held``)."""
    gh = _get(state, "comps", "gear_held")
    if player_out(state) or not isinstance(gh, dict):
        return None
    held = gh.get("held") if isinstance(gh.get("held"), dict) else {}
    rows = lambda key: [{**{k: h.get(k) for k in ("item", "name", "where")}, "where_text": _where(h.get("where"), h.get("on_name")) or None}  # noqa: E731
                        for h in held.get(key) or [] if isinstance(h, dict)]
    return {"completed": rows("completed"), "components": rows("components"), "bench_read": gh.get("bench_read"),
            "early": bool(_get(gh, "weight", "early")), "missing": [str(m) for m in gh.get("missing") or []]}


def _overlay(have: list[Any], star: Any, target: Any, shop: Any) -> dict[str, Any]:
    lo, hi = (have + [0, 0])[:2]
    lo, hi = lo or 0, hi or 0
    t = target if _num(target) and target > 0 else 1
    s = star if _num(star) else 0
    tag, text = None, None
    if shop:
        tag, text = "shop", "商店有"
    elif s >= t and s > 0:
        tag, text = "done", f"✓ {t}★" if t > 1 else "✓"
    elif hi > 0:
        tag, text = "have", "有 " + _span(lo, hi)
    return {"have": [lo, hi], "star": s, "target": t, "tag": tag, "text": text, "none": hi == 0 and not shop, "shop": shop}


def overlays(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per comp key, per unit: copies held, the board star, the card's star, what to mark on its hex."""
    shop = {s["id"]: s.get("kind") for s in _get(state, "pool", "shop") or [] if isinstance(s, dict) and s.get("id")}
    out: dict[str, dict[str, Any]] = {}
    for c in _get(state, "comps", "ranked") or []:
        if not isinstance(c, dict) or not c.get("key"):
            continue
        out[c["key"]] = {u["id"]: _overlay([u.get("min"), u.get("max")], u.get("board_star"), u.get("target_star"), shop.get(u["id"]))
                         for u in c.get("units") or [] if isinstance(u, dict) and u.get("id")}
    key = _target_key(state)
    card = state.get("compcard") if isinstance(state.get("compcard"), dict) else {}
    stars = {u.get("id"): u.get("star") for u in card.get("units") or [] if isinstance(u, dict)}
    rows = _get(state, "pool", "units") or []
    if key and rows:
        mine = dict(out.get(key) or {})
        for u in rows:
            if isinstance(u, dict) and u.get("id"):
                h = u.get("held") or {}
                mine[u["id"]] = _overlay([h.get("lo"), h.get("hi")], h.get("board_star"), stars.get(u["id"]), shop.get(u["id"]))
        out[key] = mine
    return out


def _next_star(u: dict[str, Any], target: int) -> str | None:
    stars = u.get("star") or {}
    for k in sorted(stars, key=lambda x: int(x)):
        if int(k) <= max(target, 2) and isinstance(stars[k], dict) and not stars[k].get("done"):
            return k
    return None


def units_view(state: dict[str, Any]) -> list[dict[str, Any]]:
    """The target's units for the card's progress table: held, the next star (up to the card's star) and
    how many copies it still needs, at most left in the pool, the chance within the budget, in the shop."""
    card = state.get("compcard") if isinstance(state.get("compcard"), dict) else {}
    stars = {u.get("id"): u.get("star") or 1 for u in card.get("units") or [] if isinstance(u, dict)}
    out = []
    for u in _get(state, "pool", "units") or []:
        if not isinstance(u, dict) or not u.get("id"):
            continue
        h = u.get("held") or {}
        target = int(stars.get(u["id"]) or 1)
        nxt = _next_star(u, target)
        need = (u.get("need") or {}).get(nxt) if nxt else None
        p = (u.get("star") or {}).get(nxt, {}).get("p_budget") if nxt else None
        out.append({"id": u["id"], "name": u.get("name"), "cost": u.get("cost"), "have": [h.get("lo") or 0, h.get("hi") or 0],
                    "star": h.get("board_star"), "target": target,
                    "next": {"star": int(nxt), "need": [need.get("lo"), need.get("hi")]} if nxt and isinstance(need, dict) else None,
                    "left": _get(u, "remaining", "max"), "p": [p.get("lo"), p.get("hi")] if isinstance(p, dict) else None,
                    "in_shop": u.get("in_shop") or 0, "locked": bool(u.get("locked")), "done": nxt is None})
    out.sort(key=lambda r: (r["cost"] or 0, r["name"] or ""))
    return out


def carries_view(state: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for c in _get(state, "items", "carries") or []:
        if not isinstance(c, dict) or not c.get("unit"):
            continue
        nxt = next((n for n in c.get("next") or [] if isinstance(n, dict)), None)
        out[c["unit"]] = {"next": {"item": nxt.get("item"), "name": nxt.get("name"), "bis": bool(nxt.get("bis"))} if nxt and not c.get("full") else None,
                          "held": [h.get("item") for h in c.get("held") or [] if isinstance(h, dict)], "full": bool(c.get("full"))}
    return out


def shop_view(state: dict[str, Any], units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {u["id"]: u for u in units}
    out = []
    for s in _get(state, "pool", "shop") or []:
        if not isinstance(s, dict):
            continue
        kind = s.get("kind") or "other"
        tag = None
        if kind == "target":
            u = by_id.get(s.get("id"))
            nx = (u or {}).get("next")
            tag = f"买 · {nx['star']}★ 差 {_span(*nx['need'])}" if nx and _num(nx["need"][0]) else "买"
        elif kind == "completes":
            tag = f"买了升 {s.get('completes') or '?'}★" + ("（可能）" if s.get("certain") is False else "")
        out.append({"slot": s.get("slot"), "id": s.get("id"), "name": s.get("name"), "kind": kind, "tag": tag,
                    "ambiguous": bool(s.get("ambiguous"))})
    return out


def buy_view(state: dict[str, Any], shop: list[dict[str, Any]]) -> dict[str, Any]:
    f = _get(state, "comps", "fielding") or {}
    # unsure: the gold's rise matches its sale (comps.fielding, handgold.NOTE_UNSURE): maybe sold already
    unit = lambda u: {"id": u.get("id"), "name": u.get("name"), "star": u.get("star"), "unsure": bool(u.get("unsure"))}  # noqa: E731
    def note(tag: Any) -> str:  # the row already says 买: a bare "买" tag adds nothing
        t = str(tag or "").replace("买 · ", "").replace("买了", "").strip()
        return "" if t == "买" else t

    hits = [{"slot": s["slot"], "id": s["id"], "name": s["name"], "kind": s["kind"], "text": note(s["tag"])}
            for s in shop if s["kind"] in ("target", "completes")]
    return {"hits": hits, "down": [unit(u) for u in f.get("down") or [] if isinstance(u, dict)],
            "up": [unit(u) for u in f.get("up") or [] if isinstance(u, dict)]}


def transform_view(state: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for t in _get(state, "comps", "transitions") or []:
        if not isinstance(t, dict) or not t.get("key"):
            continue
        add = [{"id": u.get("id"), "name": u.get("name"), "star": u.get("star"), "core": bool(u.get("core"))} for u in t.get("add") or []]
        sell = [{"id": u.get("id"), "name": u.get("name"), "star": u.get("star")} for u in t.get("sell") or []]
        out[t["key"]] = {"add": add, "sell": sell, "counts": {"add": len(add), "sell": len(sell)}}
    return out


# ------------------------------------------------------------------ augment offer


def _letter_text(letter: Any) -> str | None:
    if not isinstance(letter, dict) or not letter.get("value"):
        return None
    if letter.get("fallback") or not letter.get("stage"):
        return f"总评 {letter['value']}"
    return f"{letter['stage']} 评级 {letter['value']}"


def _part_text(p: dict[str, Any]) -> str | None:
    """One score term of an offer card in words, without its number or data source."""
    key, label, v = p.get("key"), str(p.get("label") or ""), p.get("value")
    if key in ("letter", "fit_cap") or not _num(v) or v == 0:
        return None
    if key == "strength":
        return label[:-1] if label.endswith("类") else label
    if key == "stage_tilt":
        return label.replace("整体偏移", "整体" + ("偏强" if v < 0 else "偏弱"))
    if key in ("comp_tier", "comp_tier_loose"):
        return "目标阵容攻略里评 " + label.rsplit(" ", 1)[-1]
    if key in ("comp_list_blitz", "comp_list_academy"):
        return "目标阵容推荐带这张"
    return no_source(label)


def _reroll(card: dict[str, Any]) -> dict[str, Any] | None:
    r = card.get("reroll")
    if not isinstance(r, dict) or not r.get("advice"):
        return None
    adv = r["advice"]
    text = {"reroll": "比随机一张差", "keep": "不比随机一张差", "none_left": None, "unknown": None}.get(adv)
    if adv == "free":
        p = r.get("p_beats_pick")
        text = f"{round(p * 100)}% 机会刷出比首选好的" if _num(p) else "刷出更好的机会不小"
    left = card.get("rerolls_left") if _num(card.get("rerolls_left")) else r.get("rerolls_left")
    return {"advice": adv, "verdict": REROLL.get(adv, adv), "text": text, "left": left if _num(left) else None,
            "left_min": card.get("rerolls_left_min") if _num(card.get("rerolls_left_min")) else None,
            "p": round(r["p_beats_pick"] * 100) if _num(r.get("p_beats_pick")) else None}


TARGET_FIT_KEYS = ("trait_missing", "comp_tier", "comp_tier_loose")  # augments.score_augment's terms that read the current target


def _turn_fixes(turn: Any, name: Any) -> bool:
    """An offered card that would fix another comp (its ``offer_turn``: a comp other than the target first, by an exception
    of this card - 海克斯定死「X」) while no comp is chosen (before 3-1, the target neither locked nor pinned)."""
    if not isinstance(turn, dict) or turn.get("same") or turn.get("chosen") or not turn.get("early") or not name:
        return False
    return any(f"「{name}」" in str(f) for f in turn.get("fixed") or [])


def _fixed_reroll(r: dict[str, Any] | None, turn: dict[str, Any]) -> dict[str, Any] | None:
    """The reroll call of a card that fixes another comp (``_turn_fixes``): not 「建议刷新」 by the target it replaces."""
    if r is None or r.get("advice") != "reroll":
        return r
    return dict(r, advice="keep", verdict=REROLL["keep"], text=f"它定死「{turn.get('name')}」：不拿现在的目标比")


def offer_view(state: dict[str, Any]) -> dict[str, Any] | None:
    a = state.get("augments")
    if not isinstance(a, dict) or not a.get("cards"):
        return None
    from .augments import listed_in

    rec_rows = [x for x in _get(state, "compcard", "augments") or [] if isinstance(x, dict) and x.get("id")]
    recommended = [x.get("id") for x in rec_rows]
    rec_names = {x["id"]: x.get("name") or x["id"] for x in rec_rows}
    shown = state.get("offer") if a.get("state") == "active" else state.get("last_offer")  # the selection scored
    descs = {o.get("slot"): o.get("desc") for o in _get(shown, "options") or [] if isinstance(o, dict)}
    turns = _get(state, "situation", "offer_turn") or {}
    cards = {}
    for c in a["cards"]:
        if not isinstance(c, dict):
            continue
        # a card that fixes another comp while none is chosen (early, the target not locked or pinned: Ray 2026-11-30,
        # 「kda的专属强化你推荐玩护卫」): it is judged by that comp, not by the current target - the target's 「没有 X」 and
        # its 比随机一张差 / 建议刷新 are left out
        turn = turns.get(c.get("id")) if isinstance(turns, dict) else None
        fixes = _turn_fixes(turn, c.get("name"))
        tags = []
        for p in c.get("breakdown") or []:
            t = _part_text(p) if isinstance(p, dict) else None
            if t and not (fixes and p["value"] > 0 and str(p.get("key") or "") in TARGET_FIT_KEYS):
                tags.append({"text": t, "good": p["value"] < 0})
        sc = c.get("strength_class") if isinstance(c.get("strength_class"), dict) else {}
        cards[str(c.get("slot"))] = {
            "slot": c.get("slot"), "id": c.get("id"), "name": c.get("name"), "recognized": bool(c.get("recognized", True)),
            "tier": c.get("tier"),  # silver / gold / prismatic (set data): the page colours the card by it
            "letter": _get(c, "letter", "value"), "letter_text": _letter_text(c.get("letter")), "rank": c.get("rank"),
            "pick": bool(c.get("pick")), "tags": tags, "reroll": _fixed_reroll(_reroll(c), turn) if fixes else _reroll(c),
            # the card's place in the comp card's list, any round's version of it (英勇福袋+ for a listed 英勇福袋++);
            # card_rank_of: the listed version's name when it is another one
            "card_rank": recommended.index(listed_in(c.get("id"), recommended)) + 1 if listed_in(c.get("id"), recommended) else None,
            "card_rank_of": (rec_names.get(listed_in(c.get("id"), recommended))
                             if listed_in(c.get("id"), recommended) not in (None, c.get("id")) else None),
            "cls": {"class": sc.get("class"), "name": sc.get("name"), "resource": list(sc.get("resource") or [])} if sc.get("name") else None,
            "desc": augment_desc(c.get("desc") or descs.get(c.get("slot"))),
        }
    head = None
    pick = a.get("pick") if isinstance(a.get("pick"), dict) else None
    if pick is not None:
        best = cards.get(str(pick.get("slot"))) or {}
        bits = [b for b in [best.get("letter_text")] if b] + [t["text"] for t in best.get("tags") or [] if t["good"]][:2]
        runner = next((c for c in cards.values() if c.get("rank") == 2), None)
        close = runner["name"] if runner and _num(pick.get("margin")) and pick["margin"] < PICK_CLOSE else None
        head = {"slot": pick.get("slot"), "id": pick.get("id"), "name": pick.get("name"), "reason": "；".join(bits), "close": close}
    return {"state": a.get("state"), "stage": _get(a, "stage", "value"), "head": head, "cards": cards,
            "per_slot": a.get("rerolls_per_slot")}


def strength_view(state: dict[str, Any]) -> dict[str, Any] | None:
    s = _get(state, "augments", "strength")
    if not isinstance(s, dict) or not s.get("state"):
        return None
    return {"state": s.get("state"), "name": s.get("name"), "text": no_source(s.get("text")),
            "reasons": [no_source(r) for r in s.get("reasons") or []][:3]}


# ------------------------------------------------------------------ fast 9, craft, out


def fast9_view(state: dict[str, Any]) -> dict[str, Any] | None:
    if player_out(state):
        return None
    f = _get(state, "econ", "fast9")
    if not isinstance(f, dict) or not f.get("verdict") or f["verdict"] == "closed" or not f.get("text"):
        return None
    text = no_parens(no_source(f["text"]))  # the verdict and the reason, without the numbers behind them
    fail = next((no_parens(no_source(c["text"])) for c in f.get("checks") or [] if isinstance(c, dict) and c.get("ok") is False and c.get("text")), None)
    fail = fail if fail and fail not in text else None
    # the target and its alternatives that are fast-9 comps (panel.is_fast9): the only comps the page names for it
    t = state.get("target") if isinstance(state.get("target"), dict) and state["target"].get("found") else {}
    on = ([t["key"]] if t.get("fast9") else []) + [a["key"] for a in t.get("alternatives") or [] if isinstance(a, dict) and a.get("fast9")]
    names = ([t.get("name")] if t.get("fast9") else []) + [a.get("name") for a in t.get("alternatives") or [] if isinstance(a, dict) and a.get("fast9")]
    line = None
    if f["verdict"] == "open":  # the economy allows it: said whatever the comps (the call's last line)
        line = "九五：钱和血够走" + (f"（{'、'.join(f'「{n}」' for n in names)}是九五阵容）" if names else "")
    elif f["verdict"] == "not_now" and t.get("fast9"):  # only when the target itself goes that way
        line = text  # econ's own sentence: 现在不建议九五：<why>
    return {"verdict": f["verdict"], "text": text, "fail": fail, "on": on, "line": line}


def _effect(text: Any) -> str:
    return str(text or "").split("（")[0].split("，")[0]


def _where(where: Any, on_name: Any) -> str:
    if where == "board":
        return f"在{on_name}身上" if on_name else "在场上"
    if where == "last_seen":  # on a unit gone from the board since the write before (most likely on the bench)
        return f"在{on_name}身上（不在场上）" if on_name else ""
    return "装备栏" if where == "bench" else ""


def unlocks_view(state: dict[str, Any], units: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The target card's units to unlock (``compcard.unlocks_of``) that I have not had yet this game (none on the board
    or bought: ``units_view`` have high bound 0): the left column's 要解锁 block, on screen only while one is left.
    ``[{id, name, cost, text, level, tips}]``; None when there is none (or no target card, or I am out)."""
    card = state.get("compcard") if isinstance(state.get("compcard"), dict) else None
    if card is None or player_out(state) or not card.get("unlocks"):
        return None
    had = {u.get("id") for u in units or [] if isinstance(u, dict) and isinstance(u.get("have"), list) and len(u["have"]) == 2
           and _num(u["have"][1]) and u["have"][1] > 0}
    left = [u for u in card["unlocks"] if isinstance(u, dict) and u.get("id") not in had]
    return left or None


def emblem_need_view(state: dict[str, Any], craft: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """The target card's emblems that Blitz counts among its win conditions (``compcard.emblems_needed``) with where I
    stand on each: ``status`` 有 (held: ``craft.emblems``), 能合 (a Spatula / Frying Pan and its partner in hand:
    ``craft.bases`` options ready), 缺. None without such an emblem (or a target card), or once I am out."""
    card = state.get("compcard") if isinstance(state.get("compcard"), dict) else None
    if card is None or player_out(state) or not card.get("emblems_needed"):
        return None
    held = {e.get("item") for e in (craft or {}).get("emblems") or [] if isinstance(e, dict)}
    ready = {o.get("item") for b in (craft or {}).get("bases") or [] if isinstance(b, dict)
             for o in b.get("options") or [] if isinstance(o, dict) and o.get("ready")}
    return [{**e, "status": "有" if e.get("item") in held else "能合" if e.get("item") in ready else "缺"}
            for e in card["emblems_needed"] if isinstance(e, dict)]


BENCH_WHERE = "装备栏"  # _where's text for a copy on the item bench


def _make_line(r: dict[str, Any]) -> dict[str, Any]:
    """A build / use row of the component plan as a make line: 「做 X（a+b）给 U」, （主C） for the main carry; when one
    half sits on a unit and the other on the bench: 「：a 在 U 身上，把装备栏的 b 拖上去」. Icons: ``item``, ``parts``."""
    comps = [c for c in r.get("components") or [] if isinstance(c, dict)]
    parts = "+".join(str(c.get("name")) for c in comps)
    text = f"做 {r.get('name')}（{parts}）" + (f"给 {r['unit_name']}" if r.get("unit_name") else "") + ("（主C）" if r.get("main") else "")
    on_unit = [c for c in comps if c.get("where") and c["where"] != BENCH_WHERE]
    on_bench = [c for c in comps if c.get("where") == BENCH_WHERE]
    drag = None
    if on_unit and on_bench:
        drag = f"{on_unit[0].get('name')}{on_unit[0]['where']}，把{on_bench[0].get('name')}拖上去"
        text += f"：{on_unit[0].get('name')}{on_unit[0]['where']}，把装备栏的{on_bench[0].get('name')}拖上去"
    return {"kind": "make", "text": text, "item": r.get("item"), "name": r.get("name"), "parts": [c.get("id") for c in comps],
            "unit": r.get("unit"), "unit_name": r.get("unit_name"), "main": bool(r.get("main")), "drag": drag,
            # a utility item (items.UTILITY_GROUPS: one per group) and whether it is its group's first, for the page's tag
            "utility": _utility_name(r), "first_of_kind": bool(r.get("first_of_kind")),
            # missing wound is made first, before the main carry's items (items.component_plan ``priority``: Ray 2026-12-05)
            "priority": r.get("priority")}


def _spare_short(comp: dict[str, Any], text: str) -> str:
    """Compact one-line summary of a spare component for quick in-game scanning; full explanation stays in ``text``."""
    cname = str(comp.get("name") or "")
    where = str(comp.get("where") or "")
    loc = f"{cname}（{where}）" if cname and where else (cname or "")
    if where and where != BENCH_WHERE:
        return f"{loc} · 暂空置（换人需拆卸）"
    m = re.search(r"配上([^就是]+)就是([^（]+)（[^）]*）的([^；。]+)", text)
    if m and loc:
        return f"{loc} · 等{m.group(1)} → {m.group(2)}{m.group(3)}"
    if loc and "用不上" in text:
        return f"{loc} · 本套用不上"
    return text


def gear_actions(gear: dict[str, Any] | None, held: dict[str, Any] | None, combine: dict[str, Any] | None,
                 tkey: Any, plan: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The left column's 装备 block: what to do with my items for the target, as actions, one line each (``lines:
    [{kind, text, ...}]``, ``first``: the strip's line). With the component plan (``plan``: ``view.craft.components``,
    ``items.component_plan``): make (its build rows, the main carry's first, then its use rows: ``_make_line``), keep (a
    half kept for its other half; ``instead``: the build item it could make now instead, one or the other), spare (no
    use planned), note (what the plan says is missing); without it make is the bench pairing (``combine``). Then move
    (an item that has to go to its holder, ``gear[target].assigned[].from``), idle (a completed item the target's
    holders take none of: every item should have someone to wear it), far (from 4-1 my items do not count for a target
    I share too few units with). None with nothing to do (or no target)."""
    g = (gear or {}).get(tkey) if tkey is not None else None
    lines: list[dict[str, Any]] = []
    if isinstance(plan, dict) and any(plan.get(k) for k in ("build", "keep", "use", "spare")):
        lines += [_make_line(r) for r in (plan.get("build") or []) + (plan.get("use") or []) if isinstance(r, dict)]
        for r in plan.get("keep") or []:
            if isinstance(r, dict) and r.get("text"):
                ins = r.get("instead") if isinstance(r.get("instead"), dict) else None
                comp = r.get("component") if isinstance(r.get("component"), dict) else {}
                text = str(r["text"])  # its tag says 留: "留着腰带…" reads "留 腰带…"
                lines.append({"kind": "keep", "text": text[2:] if text.startswith("留着") else text, "item": comp.get("id"),
                              "comp_name": comp.get("name"), "where": comp.get("where"), "needs": r.get("needs"),
                              "needs_name": r.get("needs_name"), "target_item": r.get("item"), "target_name": r.get("name"),
                              "unit": r.get("unit"), "unit_name": r.get("unit_name"), "main": bool(r.get("main")),
                              "instead": ins.get("name") if ins else None})
        for r in plan.get("spare") or []:
            if isinstance(r, dict) and r.get("text"):
                comp = r.get("component") if isinstance(r.get("component"), dict) else {}
                full = str(r["text"])
                # same_kind: it would make a utility item whose group is in hand or planned; on_filler: it sits on a filler (挂件)
                lines.append({"kind": "spare", "text": full, "short": _spare_short(comp, full), "item": comp.get("id"),
                              "comp_name": comp.get("name"), "where": comp.get("where"),
                              "same_kind": _same_kind(r.get("same_kind")), "on_filler": bool(r.get("on_filler"))})
        lines += [{"kind": "note", "text": str(m)} for m in plan.get("missing") or []]
    else:
        for p in (combine or {}).get("pairs") or []:
            parts = "+".join(str(c.get("name")) for c in p.get("components") or [])
            lines.append({"kind": "make", "text": f"做 {p.get('name')}（{parts}）" + (f"给 {p['unit_name']}" if p.get("unit_name") else ""),
                          "item": p.get("item"), "name": p.get("name"), "parts": [c.get("id") for c in p.get("components") or []],
                          "unit": p.get("unit"), "unit_name": p.get("unit_name")})
    if isinstance(g, dict):
        for a in g.get("assigned") or []:
            if a.get("from") and a.get("to_name"):
                lines.append({"kind": "move", "text": f"{a.get('name')}：{a['from']} → {a['to_name']}" + ("（要拆卸器或卖掉它）" if a.get("remover") else ""),
                              "item": a.get("item"), "name": a.get("name"), "from": a.get("from"), "to_unit": a.get("to_unit"),
                              "to_name": a.get("to_name"), "remover": bool(a.get("remover"))})
        if g.get("far"):
            lines.append({"kind": "far", "text": str(g["far"])})
        else:
            left: dict[str, int] = {}
            for a in g.get("assigned") or []:
                left[a.get("item")] = left.get(a.get("item"), 0) + 1
            idle: dict[tuple[Any, Any, Any], int] = {}  # (item_id, name, where) -> copies nobody in the plan wears
            for h in (held or {}).get("completed") or []:
                if left.get(h.get("item"), 0) > 0:
                    left[h["item"]] -= 1
                    continue
                key = (h.get("item"), h.get("name"), h.get("where_text"))
                idle[key] = idle.get(key, 0) + 1
            for (item_id, name, where_text), n in idle.items():
                lines.append({"kind": "idle", "item": item_id, "name": name, "where": where_text,
                              "text": f"{name}{f' ×{n}' if n > 1 else ''}{f'（{where_text}）' if where_text else ''}：计划里没人用"})
    if not lines:
        return None
    # Order by immediate 30-second turn urgency: craft/move/equip first, save/spare last
    order = {"make": 0, "move": 1, "idle": 2, "keep": 3, "spare": 4, "far": 5, "note": 6}
    lines.sort(key=lambda ln: order.get(ln.get("kind"), 9))
    first = next((ln for ln in lines if ln["kind"] != "note"), lines[0])
    # first_line: that line whole (its short form, its utility tags) for the strip, which shows it in two lines at most
    return {"lines": lines, "first": first["text"], "first_line": first}


def craft_view(state: dict[str, Any]) -> dict[str, Any] | None:
    if player_out(state):
        return None
    craft = _get(state, "items", "craft")
    if not isinstance(craft, dict):
        return None
    ec = {r.get("trait"): r for r in _get(state, "comps", "emblem_comps") or [] if isinstance(r, dict)}
    tkey = _target_key(state)
    alts = {a.get("key") for a in _get(state, "target", "alternatives") or [] if isinstance(a, dict)}
    emblems = []
    for e in craft.get("emblems") or []:
        if not isinstance(e, dict):
            continue
        play = None
        if not e.get("in_target"):  # named only when it is one of the target's alternatives, as text (no control)
            c = next((c for c in (ec.get(e.get("trait")) or {}).get("comps") or [] if isinstance(c, dict) and c.get("key") != tkey
                      and c.get("key") in alts), None)
            play = {"name": c.get("name")} if c else None
        emblems.append({"item": e.get("item"), "name": e.get("name"), "where": _where(e.get("where"), e.get("on_name")),
                        "in_target": bool(e.get("in_target")), "effect": _effect(e.get("effect")), "trait": e.get("trait_name"),
                        "holder": _get(e, "holder", "name"), "play": play})
    bases = []
    for b in craft.get("bases") or []:
        if not isinstance(b, dict):
            continue
        opts = []
        for o in b.get("options") or []:
            if not isinstance(o, dict):
                continue
            if o.get("partner_held"):
                partner = "+" + str(o.get("partner_name") or "") + (f"（{_where(o.get('partner_where'), o.get('lands_on_name'))}）" if o.get("partner_where") else "")
            elif o.get("shared_with"):
                partner = f"{o.get('partner_name') or ''}已算给{o['shared_with']}（二选一）"
            else:
                partner = "还差" + str(o.get("partner_name") or "")
            now = b.get("now") if isinstance(b.get("now"), dict) else None
            best = b.get("best") if isinstance(b.get("best"), dict) else None
            tag = ("能合·暂缓" if b.get("wait") else "现在能合") if now and o.get("item") == now.get("item") and o.get("partner_held") else (
                "最合适" if best and o.get("item") == best.get("item") else None)
            opts.append({"item": o.get("item"), "name": o.get("name"), "partner": partner, "ready": bool(o.get("partner_held")),
                         "in_target": bool(o.get("in_target")), "effect": _effect(o.get("effect")), "holder": _get(o, "holder", "name"),
                         "holder_id": _get(o, "holder", "unit"), "tag": tag})
        alt = b.get("alternative") if isinstance(b.get("alternative"), dict) else None
        if alt is not None and _get(alt, "comp", "key") not in alts:  # "如果改玩 X" only for one of the alternatives
            alt = None
        bases.append({"id": b.get("id"), "name": b.get("name"), "where": _where(b.get("where"), b.get("on_name")),
                      "advice": no_source(b.get("advice")) or None, "muted": bool(b.get("wait") or b.get("consumed_by")), "options": opts[:4],
                      "alternative": {"name": _get(alt, "comp", "name"), "text": no_source(alt.get("text"))} if alt and alt.get("text") else None})
    components = _plan_view(craft.get("components"))
    if not emblems and not bases and components is None:
        return None
    return {"emblems": emblems, "bases": bases, "components": components}


def _plan_copy(c: Any) -> dict[str, Any]:
    return {"id": c.get("id"), "name": c.get("name"), "where": _where(c.get("where"), c.get("on_name"))} if isinstance(c, dict) else {}


def _instead_view(i: Any) -> dict[str, Any] | None:
    if not isinstance(i, dict):
        return None
    return {"item": i.get("item"), "name": i.get("name"), "with": _plan_copy(i.get("with")), "unit": i.get("unit"), "unit_name": i.get("unit_name")}


def _utility_name(r: dict[str, Any]) -> str | None:
    """A plan row's utility group as a name ("重伤", "护甲击碎", "魔抗击碎"; ``items.UTILITY_GROUPS``), None for other items."""
    u = r.get("utility")
    return str(u.get("name")) if isinstance(u, dict) and u.get("name") else None


def _same_kind(s: Any) -> dict[str, Any] | None:
    """A leftover's utility item not made because its group is in hand or planned: {item, name, group, have, planned}
    (``name``: the item it would make; ``have``: the name of the one in hand or planned)."""
    if not isinstance(s, dict):
        return None
    # where: 装备栏 / 在 X 身上, or a comp unit's own ability (items.component_plan: 「自带魔抗击碎」 for 玛尔扎哈的技能)
    return {"item": s.get("item"), "name": s.get("name"), "group": s.get("group_name"), "have": s.get("have_name"),
            "where": s.get("have_where"), "planned": bool(s.get("planned"))}


def _plan_view(p: Any) -> dict[str, Any] | None:
    """The components in hand for the target (``items.component_plan``) as rows: ``build`` (make now: {item, name,
    components: [{id, name, where}], unit, unit_name, role, main, utility, first_of_kind, text}, the main carry's first;
    ``utility``: the group name of a utility item, ``first_of_kind``: the group's first one, made before the side
    holders' builds), ``keep`` (wait for the
    other half: {component, item, name, unit, unit_name, main, needs, needs_name, instead, text}; a craft card's emblem
    half has ``item`` None and ``instead``: {item, name, with: {id, name, where}, unit, unit_name}, the main carry's
    build item it would make now instead, one or the other, or None), ``use`` (the rest, so none sits
    idle: {item, name, components, unit, unit_name, utility, text}), ``spare`` (no use planned: {component, same_kind,
    on_filler, text}: ``same_kind`` (``_same_kind``) when it would make a utility item whose group is in hand or planned,
    ``on_filler`` when it sits on a unit outside the target's holders), ``every_used``,
    ``first`` (the first line: the first build row's text, else the first keep / use / spare row's), ``carry_name``,
    ``missing``; None with no component in hand."""
    if not isinstance(p, dict) or not p.get("available"):
        return None

    def rows(key: str) -> list[dict[str, Any]]:
        return [r for r in p.get(key) or [] if isinstance(r, dict)]

    build = [{"item": r.get("item"), "name": r.get("name"), "components": [_plan_copy(c) for c in r.get("components") or []],
              "unit": r.get("unit"), "unit_name": r.get("unit_name"), "role": r.get("role"), "main": bool(r.get("main")),
              "utility": _utility_name(r), "first_of_kind": bool(r.get("first_of_kind")), "priority": r.get("priority"),
              "text": r.get("text")} for r in rows("build")]
    keep = [{"component": _plan_copy(r.get("component")), "item": r.get("item"), "name": r.get("name"), "unit": r.get("unit"),
             "unit_name": r.get("unit_name"), "main": bool(r.get("main")), "needs": r.get("needs"), "needs_name": r.get("needs_name"),
             "instead": _instead_view(r.get("instead")), "text": r.get("text")} for r in rows("keep")]
    use = [{"item": r.get("item"), "name": r.get("name"), "components": [_plan_copy(c) for c in r.get("components") or []],
            "unit": r.get("unit"), "unit_name": r.get("unit_name"), "utility": _utility_name(r), "text": r.get("text")} for r in rows("use")]
    spare = [{"component": _plan_copy(r.get("component")), "same_kind": _same_kind(r.get("same_kind")), "on_filler": bool(r.get("on_filler")),
              "text": r.get("text")} for r in rows("spare")]
    first = next((r["text"] for r in build + keep + use + spare if r.get("text")), None)
    return {"build": build, "keep": keep, "use": use, "spare": spare, "every_used": bool(p.get("every_used")), "first": first,
            "carry_name": p.get("carry_name"), "missing": [str(m) for m in p.get("missing") or []], "holders": _plan_holders(p)}


def _plan_holders(p: dict[str, Any]) -> list[dict[str, Any]]:
    """The target's holders this hand builds for, each ``{unit, shown_build: [{id, name}], fills}``: its build in the order
    it is made (``items.component_plan`` ``shown_build``: the utility item first, the hand's own variant of it when it
    makes one) and the utility fills it receives (``compcard.fill_view``) - the card and the strip draw these in a game.
    Names from the plan's rows and fills (None for an item none of them names: the page has the card's)."""
    from .compcard import fill_view

    names: dict[str, Any] = {}
    for key in ("build", "use"):
        for r in p.get(key) or []:
            if isinstance(r, dict) and r.get("item"):
                names.setdefault(r["item"], r.get("name"))
    out = []
    for h in p.get("holders") or []:
        if not isinstance(h, dict) or not h.get("unit") or not h.get("shown_build"):
            continue
        fills = [fill_view(f) for f in h.get("utility_fills") or [] if isinstance(f, dict) and f.get("item")]
        for f in fills:
            names.setdefault(f["item"], f.get("item_name"))
        out.append({"unit": h["unit"], "shown_build": [{"id": i, "name": names.get(i)} for i in h["shown_build"]], "fills": fills})
    return out


def combine_view(state: dict[str, Any]) -> dict[str, Any] | None:
    """The bench components' best pairing (``items.combine_options``): which two make what, for whom; no
    value numbers. None until the bench is read, and once the player is out."""
    if player_out(state):
        return None
    cb = _get(state, "items", "combine")
    if not isinstance(cb, dict):
        return None
    names = {c.get("id"): c.get("name") for c in cb.get("components") or [] if isinstance(c, dict)}
    pairs = []
    for p in _get(cb, "plan", "pairs") or []:
        if not isinstance(p, dict) or not p.get("item"):
            continue
        pairs.append({"components": [{"id": c, "name": names.get(c) or c} for c in p.get("components") or []], "item": p["item"],
                      "name": p.get("name"), "unit": p.get("unit"), "unit_name": p.get("unit_name")})
    return {"pairs": pairs[:3]} if pairs else None


# The names in the notice's one line: its box on the strip is 62 % of the first row (332 px of the 560 px strip) at
# 14 px a character, which holds "读不到：" + 13 characters of names + " 等 12 项". With eleven readings away the
# line was cut in the middle of the sixth name; the tooltip and the timeline name them all.
READINGS_LINE_CHARS = 13


def _readings_line(names: list[str]) -> str:
    """"读不到：金币、等级" for the names that fit ``READINGS_LINE_CHARS`` (the first one always), then the count
    of all of them: "读不到：阶段、金币、等级、经验 等 11 项"."""
    shown: list[str] = []
    for name in names:
        if shown and len("、".join(shown + [name])) > READINGS_LINE_CHARS:
            break
        shown.append(name)
    return "读不到：" + "、".join(shown) + (f" 等 {len(names)} 项" if len(shown) < len(names) else "")


def _drawn_width(text: str) -> float:
    """How wide ``text`` is drawn, in full-width characters (a space, a digit or a Latin letter: about half)."""
    return sum(0.5 if ord(c) < 128 else 1.0 for c in text)


def _readings_lines(names: list[str]) -> list[str]:
    """``_readings_line(names)`` and its shorter forms, longest first, for a row with less room than that line's
    budget was measured for (the strip's first row beside its controls is 371 px of the 560, and a long call or
    the pick takes its part of that): a name fewer each time with the count, then the count alone ("读不到 13
    项"). The page takes the first that fits (strip.js readingsNote). A form drawn no shorter than the one before
    it is left out ("读不到：金币 等 2 项" after "读不到：金币、等级"); one missing reading has its one form, its
    name."""
    out = [_readings_line(names)]
    if len(names) > 1:
        forms = ["读不到：" + "、".join(names[:n]) + f" 等 {len(names)} 项" for n in range(len(names) - 1, 0, -1)]
        for form in forms + [f"读不到 {len(names)} 项"]:
            if _drawn_width(form) < _drawn_width(out[-1]):
                out.append(form)
    return out


def readings_view(state: dict[str, Any]) -> dict[str, Any] | None:
    """``state["readings"]`` (``readings.ReadingHealth.summary``: the screen readings this game has not given) in
    words. ``missing``: [{key, name, since, text}] (``since``: the stage it was first expected at; ``text``: its
    name and what the panel loses without it); ``derived``: [{key, name, via, text}], a reading never read where it
    is written but got another way (the level from the odds bar); ``conflicts``: [{key, name, since, text}], a
    reading that keeps disagreeing with the rest of the screen (the level badge against the odds bar and the XP
    bar); ``line``: the strip's and the top bar's one line, naming the missing readings that fit it and counting
    them when there are more (``_readings_line``); ``lines``: that line and its shorter forms, for a row of the
    strip with less room (``_readings_lines``); ``title``: the sentences behind it, for every one. None when
    all are read, once the player is out, and between games, where only the client log is named (a game on screen
    that TFT.log does not name is "between games" to the panel)."""
    from .readings import BY_KEY, VIA_NAMES

    r = state.get("readings")
    if not isinstance(r, dict) or player_out(state):
        return None
    if not state.get("match"):
        r = {"missing": [m for m in r.get("missing") or [] if isinstance(m, dict) and m.get("key") == "log"]}
    missing, derived = [], []
    for m in r.get("missing") or []:
        info = BY_KEY.get(m.get("key")) if isinstance(m, dict) else None
        if info is not None:
            since = m.get("since")
            missing.append({"key": info.key, "name": info.name, "since": since,
                            "text": f"{info.name}读不到" + (f"（{since} 起）" if since else "") + f"：{info.effect}"})
    for d in r.get("derived") or []:
        info = BY_KEY.get(d.get("key")) if isinstance(d, dict) else None
        if info is not None:
            via = VIA_NAMES.get(d.get("via"), d.get("via"))
            derived.append({"key": info.key, "name": info.name, "via": via, "text": f"{info.name}不是直接读到的：由{via}得出"})
    conflicts = []
    for c in r.get("conflicts") or []:
        info = BY_KEY.get(c.get("key")) if isinstance(c, dict) else None
        if info is not None:
            since = c.get("since")
            conflicts.append({"key": info.key, "name": info.name, "since": since,
                              "text": f"{info.name}：徽标和经验条 / 概率条对不上" + (f"（{since} 起）" if since else "")})
    if not missing and not derived and not conflicts:
        return None
    lines = _readings_lines([m["name"] for m in missing]) if missing else []
    line = lines[0] if lines else None
    title = "；".join([m["text"] for m in missing] + [d["text"] for d in derived] + [c["text"] for c in conflicts])
    if conflicts:
        title += "：一直这样多半是新赛季的升级经验表或概率表变了（econ.XP_TO_NEXT、pool.SHOP_ODDS）"
    if missing or conflicts:
        from .config import APP_REFETCH, for_player

        # the app's self-test checks the capture and the OCR, not each reading (desktop.app_hints): it is named for that
        title += "。" + for_player("补丁日自检：python -m cloudpeak selfcheck",
                                  f"客户端更新之后：先{APP_REFETCH}；还是读不到，多半是客户端改了界面，要等新版本"
                                  "（托盘的「自检」查截屏和文字识别，不逐项查读数）")
    return {"missing": missing, "derived": derived, "conflicts": conflicts, "line": line, "lines": lines, "title": title}


def _foe_share(p: Any) -> str | None:
    return f"{round(float(p) * 100)}%" if _num(p) else None


def nextfoe_view(state: dict[str, Any]) -> dict[str, Any] | None:
    """The next fight's opponent and the odds, from ``state["nextfoe"]`` (``cloudpeak.nextfoe``): ``{round, state, phase,
    source, text, short, candidates: [{slot, name, share, p, health, last_met, tier, tier_text, why}], win: {tier, text,
    detail}, note, method}``. ``state``: certain (one opponent: ``source`` log = the fight is on and the log names
    it, else the only one left) | likely (``candidates`` with their chance, most likely first) | creep | out | unknown.
    ``tier``: win | even | lose, shown as 多半能赢 / 五五开 / 多半打不过 (``tier_text``); no percentage on purpose: the
    replay calibration has 99 fights. None out of a game."""
    nf = state.get("nextfoe")
    if not isinstance(nf, dict) or player_out(state) and nf.get("state") != "out":
        return None
    st = nf.get("state")
    rnd = nf.get("round")
    cands = []
    for c in nf.get("candidates") or []:
        if not isinstance(c, dict):
            continue
        w = c.get("win") if isinstance(c.get("win"), dict) else {}
        cands.append({"slot": c.get("slot"), "name": c.get("name") or "", "share": _foe_share(c.get("p")), "p": c.get("p"),
                      "health": c.get("health"), "last_met": c.get("last_met"), "tier": w.get("tier"), "tier_text": w.get("text"),
                      "why": w.get("why")})
    win = nf.get("win") if isinstance(nf.get("win"), dict) else None
    win_out = None
    if win:
        rep = win.get("replay") or {}
        detail = f"录像里这一档 {rep.get('fights')} 场赢了 {rep.get('wins')} 场" if rep.get("fights") else None
        win_out = {"tier": win.get("tier"), "text": win.get("text"), "detail": detail, "over": win.get("over")}
    if st == "certain" and cands:
        c = cands[0]
        how = "正在打" if nf.get("source") == "log" else "确定"
        text = f"{rnd} 对手：{c['name']}（{how}）"
        short = f"对 {c['name']}：{c['tier_text']}" if c.get("tier_text") else f"对 {c['name']}"
    elif st == "likely" and cands:
        text = f"{rnd} 可能的对手：" + " · ".join(f"{c['name']} {c['share']}" for c in cands)
        short = f"{len(cands)} 个候选：{win_out['text']}" if win_out else f"{len(cands)} 个候选"
    elif st == "creep":
        text, short = f"{rnd} 打野怪，没有对手", None
    else:
        text, short = nf.get("note"), None
    return {"round": rnd, "state": st, "phase": nf.get("phase"), "source": nf.get("source"), "text": text, "short": short,
            "candidates": cands, "win": win_out, "note": nf.get("note"), "method": nf.get("method")}


def out_view(state: dict[str, Any]) -> dict[str, Any] | None:
    if not state.get("match") or not player_out(state):
        return None
    note = next((state[k]["out_note"] for k in ("econ", "comps", "items") if isinstance(state.get(k), dict) and state[k].get("out_note")), None)
    return {"note": note, "standing": _get(state, "match", "me", "standing")}


# ------------------------------------------------------------------ the comps a page names


IN_GAME = ("carousel", "offer", "armory", "planning", "combat")  # the phases whose page is a game page (app.js inGame)


def named_comps(view: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]:
    """Every comp an in-game page names with a control of its own (看卡 / 锁定 / 锁定这套): ``[{key, block, lock}]``, read
    from the fields the page draws (``view``, ``state["target"]``) the way app.js, card.js and strip.js draw them.
    ``block``: card (the target's own card) | alts | fast9 | craft (a Spatula's "如果改玩") | emblem (an emblem's
    "能玩"); ``lock``:
    the control locks that comp. [] out of a game. An augment card's "搭配" buttons are left out: they are that
    augment's own comps, not advice on what to play.

    A page says one thing when every entry is the target or one of its alternatives (``replaygame`` counts the
    builds where one is not; the tests hold the demo states and synthetic games to it)."""
    if view.get("phase") not in IN_GAME:
        return []
    offer = view.get("phase") == "offer"  # the three cards, the call, the lobby and the alternatives; the card beside them
    t = state.get("target") if isinstance(state.get("target"), dict) and state["target"].get("found") else None
    out: list[dict[str, Any]] = []

    def put(key: Any, block: str, lock: bool) -> None:
        if key:
            out.append({"key": key, "block": block, "lock": lock})

    if t is not None:
        put(t.get("key"), "card", True)
        for a in t.get("alternatives") or []:
            if isinstance(a, dict):
                put(a.get("key"), "alts", True)
    if not offer:
        for c in _get(view, "fast9", "comps") or []:
            if isinstance(c, dict):
                put(c.get("key"), "fast9", False)
        for b in _get(view, "craft", "bases") or []:
            put(_get(b, "alternative", "key"), "craft", False)
    for e in _get(view, "craft", "emblems") or []:
        put(_get(e, "play", "key"), "emblem", False)
    return out


# ------------------------------------------------------------------ all


def view_state(state: dict[str, Any]) -> dict[str, Any]:
    """The page's structured fields from the panel blocks in ``state`` (see the module docstring). Never
    raises: a part that fails is None and named in ``errors``."""
    out: dict[str, Any] = {"errors": []}

    def part(name: str, fn: Callable[[], Any]) -> Any:
        try:
            out[name] = fn()
        except Exception as exc:  # one part's bad data must not stop the others (nor the panel build)
            out[name] = None
            out["errors"].append(f"{name}: {type(exc).__name__}: {exc}"[:200])
        return out[name]

    if not isinstance(state, dict):
        return {"errors": ["state is not a dict"], "phase": "none"}
    part("phase", lambda: phase(state))
    part("out", lambda: out_view(state))
    part("call", lambda: call_view(state))
    part("tempo", lambda: tempo_view(state))
    part("stop", lambda: stop_view(state))
    part("status", lambda: status_view(state))
    part("carry_warn", lambda: carry_warn(state))
    part("alternatives", lambda: alternatives_view(state))
    part("choice", lambda: choice_view(state))
    part("quests", lambda: quests_view(state))
    # the target's main carry lacks its core item and its components are not in hand (panel.core_need_text): a line on its card
    part("core_need", lambda: None if player_out(state) else _get(state, "target", "core_need"))
    part("gear", lambda: gear_view(state))
    part("gear_held", lambda: gear_held_view(state))
    part("overlays", lambda: overlays(state))
    units = part("units", lambda: units_view(state)) or []
    part("stop", lambda: with_pool(out.get("stop"), units))
    part("unlocks", lambda: unlocks_view(state, units))  # the card's units table is gone: its pool numbers join D 到哪停
    part("budget", lambda: _get(state, "pool", "budget"))
    part("carries", lambda: carries_view(state))
    shop = part("shop", lambda: shop_view(state, units)) or []
    part("buy", lambda: buy_view(state, shop))
    part("transform", lambda: transform_view(state))
    part("offer", lambda: offer_view(state))
    part("strength", lambda: strength_view(state))
    part("fast9", lambda: fast9_view(state))
    part("craft", lambda: craft_view(state))
    part("combine", lambda: combine_view(state))
    part("emblem_need", lambda: emblem_need_view(state, out.get("craft")))
    part("actions_gear", lambda: gear_actions(out.get("gear"), out.get("gear_held"), out.get("combine"), _target_key(state),
                                             (out.get("craft") or {}).get("components")))
    part("situation", lambda: state.get("situation") if isinstance(state.get("situation"), dict) and not player_out(state) else None)
    part("readings", lambda: readings_view(state))
    part("nextfoe", lambda: nextfoe_view(state))
    return out

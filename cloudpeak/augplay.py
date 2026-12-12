"""What each picked augment means for the comp to play: the per-augment playbook, the unit a card hands over when the
game decides it, and the constraints that follow.

The playbook (``cloudpeak/data/augment_plays_<set>.json``, built by ``tools/augment_plays.py``) gives every augment of
the set a few kinds from a fixed vocabulary (``unit_3star``, ``emblem``, ``hero``, ``trait`` ... : the file's
``kinds``), what it implies for the comp (``comp.mode``: ``carry_3star``, ``hero_carry``, ``trait_vertical``,
``play_trait``, ``flex_emblem``, ``reroll``, ``fast_level``, ``none``) and where each claim comes from (``SOURCES``).

Three functions read it, all pure:

* ``augment_units(picks, setdata, ...)``: the units the picked augments hand over, the random ones included
  (金色星光秀, 来个好伙计！, 值得等待 / II, 挑个好伙计！, 锻造挚友, 等待得值, 前线地基, 后排蓝图) and the named
  ones (``augments.augment_grants``): ``[{augment, unit, star_now, star_final, final_by, certain, rule, candidates,
  evidence}]``. How a random unit is told apart (``_resolve``):

  - the pool it is drawn from (the playbook's ``unit.pool``: cost and Riot's tank / non-tank role);
  - an emblem the card gave (``hand_context(...)["emblems"]``: on a unit of the board or on the item bench): only pool
    units with that trait (``unit.emblem_traits``; 心之钢 -> 凯隐 alone among the 1-cost non-tanks);
  - my board in the newest end-of-game write (``match["me"]["board"]``): a pool unit at a star the copies the client log
    saw bought cannot explain (a 2-star 凯隐 with one bought: three copies needed) is the card's; the bench is not read;
  - the client log (``match.events`` / ``GameLog.ledger(events=True)["events"]``: ``purchase`` and ``star_up``): the
    first 1-cost bought after the pick (挑个好伙计！), the first 3-star after it (等待得值), a star-up the purchases do
    not explain (值得等待: the copies come without a purchase sound, the star-up is logged).

  A unit is named only when one pool unit is left; otherwise ``unit`` is None and ``candidates`` lists the rest.
  ``certain`` is True when the unit is named and the card's own text guarantees ``star_final`` (6 copies at 3-1, a copy
  every round): what the comp scoring may treat as held at ``star_final`` from ``final_by`` on.
* ``comp_constraints(picks, setdata, ...)``: one constraint for the comp from all picks: ``{must_carry_3star, unit,
  star_final, final_by, trait_vertical, prefer_traits, prefer_units, prefer_style, avoid, reason_text, per_augment}``.
* ``comps_with_unit(unit, cands, setdata)``: the candidate comps (``comps.candidates``) that hold a unit, and as what
  (main carry, carry, core, flex).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

from .models import SetData

PLAYS_DIR = Path(__file__).resolve().parent / "data"

# Where the playbook's claims come from (``sources[].key`` in the file). The pages are named here, not in the data file:
# a data file naming a data source's host reads as an imported list (tools/publish_check.py, third-party-list).
SOURCES: dict[str, dict[str, Any]] = {
    "desc": {"what": "海克斯自己的描述（赛季数据 zh_cn，2026-11-29 从 MetaTFT 赛季 lookup 同步）", "url": None, "read": None},
    "tftninja": {"what": "TFT Ninja 第 19 赛季海克斯表（页面写 Updated Nov 24, 2026，PBE 19.1.0.6018196）：给弈子的效果、3-1 的 6 个复制体",
                 "url": "https://tft.ninja/sets/19/augments", "read": "2026-11-30"},
    "metatft_roles": {"what": "MetaTFT 第 19 赛季 lookup 的 units[].role（坦克 / 非坦克），release rls-19.1.0.6045507",
                      "url": "https://data.metatft.com/lookups/TFTSet19_pbe_en_us.json", "read": "2026-11-30"},
    "academy_comps": {"what": "TFT Academy 阵容攻略列出的海克斯（应用导入的 comps.yaml，Academy 2026-11-29 更新）",
                      "url": "https://tftacademy.com/api/tierlist/comps?set=19", "read": "2026-11-30"},
    "metatft_guides": {"what": "MetaTFT 阵容攻略里的海克斯 S / A 评级（应用导入的 comp-augment-tiers-pbe.json）",
                       "url": "https://api-hc.metatft.com/tft-comps-api/comp_augment_tiers?queue=pbe", "read": "2026-11-30"},
    "blitz_comps": {"what": "Blitz 阵容的常用海克斯（应用导入的 bundle-19.json）",
                    "url": "https://data.v2.iesdev.com/api/v1/query_objects/prod/tft/analyzed_comps", "read": "2026-11-30"},
    "research": {"what": "逐个海克斯查到的玩法：页面地址在 tools/augment_research_19.py 的同一条目里（read / claim 在数据文件里）",
                 "url": None, "read": None},
}

# Rules that need a unit picked out of a pool at run time (the playbook's ``unit.rule``)
RANDOM_RULES = ("granted_at_pick", "random_at_pick", "next_1cost_bought", "first_3star")


@lru_cache(maxsize=4)
def load_plays(set_key: str = "19") -> dict[str, Any]:
    """The playbook of a set (``{set, version, kinds, modes, augments: {id: entry}}``); an empty one when the set has none."""
    path = PLAYS_DIR / f"augment_plays_{set_key}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"set": set_key, "version": 0, "kinds": {}, "modes": {}, "augments": {}}


def play_of(aid: str, set_key: str = "19") -> dict[str, Any] | None:
    return load_plays(set_key)["augments"].get(aid)


# ------------------------------------------------------------------ small readers


def _pick(p: Any) -> tuple[str | None, str | None, float | None]:
    """(augment id, stage picked, time picked) of a pick: an id, ``AugmentPicks`` dicts (``augment_id``, ``stage``, ``ts``)
    or ``view`` dicts (``id``)."""
    if isinstance(p, str):
        return p or None, None, None
    if isinstance(p, dict):
        aid = p.get("augment_id") or p.get("id")
        ts = p.get("ts")
        return (str(aid) if aid else None), (str(p["stage"]) if p.get("stage") else None), (float(ts) if isinstance(ts, (int, float)) else None)
    return None, None, None


def _stage(s: Any) -> tuple[int, int] | None:
    from .econ import parse_stage

    return parse_stage(s)


def _after(stage: Any, rounds: int) -> str | None:
    """The planning round ``rounds`` rounds after ``stage`` (``econ.next_round``: the x-4 carousel not counted)."""
    from .econ import next_round, stage_text

    st = _stage(stage)
    if st is None:
        return None
    for _ in range(max(0, rounds)):
        st = next_round(st)
    return stage_text(st)


def _rounds_between(a: Any, b: Any) -> int | None:
    from .econ import next_round

    sa, sb = _stage(a), _stage(b)
    if sa is None or sb is None or sb < sa:
        return None if sa is None or sb is None else 0
    n = 0
    while sa < sb and n < 60:
        sa = next_round(sa)
        n += 1
    return n


def _board(board: Iterable[Any] | None) -> dict[str, int]:
    """{unit: highest star} of a board ([{id, star}])."""
    out: dict[str, int] = {}
    for u in board or []:
        if isinstance(u, dict) and u.get("id"):
            s = u.get("star") if isinstance(u.get("star"), int) else 1
            out[str(u["id"])] = max(out.get(str(u["id"]), 0), int(s))
    return out


def _bought(ledger: dict[str, Any] | None, uid: str) -> int:
    row = ((ledger or {}).get("units") or {}).get(uid) or {}
    return int(row.get("bought") or 0)


def _emblem_traits(emblems: Iterable[Any] | None) -> list[str]:
    """The traits of the emblems held: ``hand_context(...)["emblems"]`` rows ({trait}), or trait ids."""
    out = []
    for e in emblems or []:
        t = e.get("trait") if isinstance(e, dict) else e
        if t and t not in out:
            out.append(str(t))
    return out


def _names(setdata: SetData) -> tuple[dict[str, str], dict[str, str], dict[str, Any]]:
    champs = {c.id: c for c in setdata.champions}
    return {c.id: c.name() for c in setdata.champions}, {t.id: t.name() for t in setdata.traits}, champs


# ------------------------------------------------------------------ the units


def _resolve(aid: str, play: dict[str, Any], stage_picked: str | None, ts_picked: float | None, setdata: SetData, *,
             board: dict[str, int], emblems: list[str], ledger: dict[str, Any] | None, events: Sequence[dict[str, Any]],
             stage: Any, before: dict[str, int] | None = None) -> dict[str, Any]:
    """One random-unit card -> its ``augment_units`` row (see the module docstring for the evidence)."""
    unit = play["unit"]
    rule = unit["rule"]
    unit_name, trait_name, champs = _names(setdata)
    pool = list(unit.get("pool") or [])
    evidence: list[str] = []
    after = [e for e in events if isinstance(e, dict) and (ts_picked is None or (isinstance(e.get("ts"), (int, float)) and e["ts"] >= ts_picked))]
    cands = list(pool)
    star_final = int(unit.get("star_final") or 1)
    final_by: Any = unit.get("final_by")
    picked_unit: str | None = None

    def narrow(found: list[str], why: str) -> None:
        nonlocal cands
        keep = [u for u in cands if u in found]
        if keep:
            cands = keep
            evidence.append(why)
        elif found:
            evidence.append(why + "（和其他读数对不上，没用）")

    if rule == "next_1cost_bought":
        buys = [e["unit"] for e in after if e.get("kind") == "purchase" and (champs.get(e.get("unit")) is not None and champs[e["unit"]].cost == 1)]
        if buys:
            picked_unit = buys[0]
            evidence.append(f"选它之后买的第一个 1 费是{unit_name.get(picked_unit, picked_unit)}（客户端日志的购买语音）")
        else:
            threes = [u for u, s in board.items() if s >= 3 and u in pool and _bought(ledger, u) < 9]
            if len(threes) == 1:
                picked_unit = threes[0]
                evidence.append(f"场上的三星{unit_name.get(picked_unit, picked_unit)}买的不到 9 个")
        cands = [picked_unit] if picked_unit else []
    elif rule == "first_3star":
        ups = [e["unit"] for e in after if e.get("kind") == "star_up" and e.get("star") == 3]
        if ups:
            picked_unit = ups[0]
            evidence.append(f"选它之后第一个升三星的是{unit_name.get(picked_unit, picked_unit)}（客户端日志的升星语音）")
        else:
            threes = [u for u, s in board.items() if s >= 3]
            if len(threes) == 1 and ts_picked is None:
                picked_unit = threes[0]
                evidence.append(f"场上唯一的三星是{unit_name.get(picked_unit, picked_unit)}")
        cands = [picked_unit] if picked_unit else []
    else:
        traits_by_unit = unit.get("emblem_traits") or {}
        held = emblems
        if held and traits_by_unit:
            found = [u for u in pool if set(traits_by_unit.get(u) or []) & set(held)]
            narrow(found, "纹章：" + "、".join(trait_name.get(t, t) for t in held) + " → " + "、".join(unit_name.get(u, u) for u in found) if found else "纹章")
        unexplained = []
        for u in pool:
            s = board.get(u)
            # a 1-star unit nobody bought is as likely a carousel's: only a star the purchases cannot reach counts, and
            # only one the board before the pick did not show already (a 2-star there came from somewhere else)
            if not s or s < max(2, int(unit.get("star_now") or 1)) or (before is not None and before.get(u, 0) >= s):
                continue
            if 3 ** (s - 1) > _bought(ledger, u):
                unexplained.append(u)
        if unexplained:
            narrow(unexplained, "棋盘：" + "、".join(f"{board[u]}星{unit_name.get(u, u)}" for u in unexplained) + "，买的个数凑不出这个星级")
        ups = []
        for e in after:
            if e.get("kind") == "star_up" and e.get("unit") in pool:
                need = 3 if e.get("star") == 2 else 9
                if need > _bought(ledger, e["unit"]):  # the card's copies make no purchase sound; the star-up is logged
                    ups.append(e["unit"])
        if ups:
            narrow(sorted(set(ups)), "升星语音：" + "、".join(unit_name.get(u, u) for u in sorted(set(ups))) + " 升星，买的个数凑不出")
        if len(cands) == 1 and (emblems or unexplained or ups):
            picked_unit = cands[0]
    # star now and when the final star lands
    if picked_unit and board.get(picked_unit):
        star_now = board[picked_unit]
    else:
        star_now = int(unit.get("star_now") or 1)
    if isinstance(final_by, dict) and "rounds_after_pick" in final_by:
        final_by = _after(stage_picked, int(final_by["rounds_after_pick"])) if stage_picked else None
        if unit.get("copies_per_round") and stage_picked and stage:
            copies = int(unit.get("copies_at_pick") or 1) + int(unit["copies_per_round"]) * (_rounds_between(stage_picked, stage) or 0)
            copies += _bought(ledger, picked_unit) if picked_unit else 0
            star_now = max(star_now, 3 if copies >= 9 else 2 if copies >= 3 else 1)
    elif final_by == "pick":
        final_by = stage_picked
    elif final_by in ("next_purchase", "first_3star"):
        final_by = str(stage) if picked_unit and stage else None
    if star_final >= 3 and final_by and stage and _stage(stage) and _stage(final_by) and _stage(stage) >= _stage(final_by) and picked_unit:
        star_now = max(star_now, star_final)
    return {
        "augment": aid,
        "unit": picked_unit,
        "star_now": star_now,
        "star_final": star_final,
        "final_by": final_by,
        "certain": bool(picked_unit) and bool(unit.get("certain")),
        "rule": rule,
        "candidates": cands if not picked_unit else [picked_unit],
        "evidence": evidence,
    }


def augment_units(picks: Iterable[Any] | None, setdata: SetData, *, board: Iterable[Any] | None = None,
                  emblems: Iterable[Any] | None = None, ledger: dict[str, Any] | None = None,
                  events: Sequence[dict[str, Any]] | None = None, stage: Any = None,
                  board_before: Iterable[Any] | None = None,
                  prior: Sequence[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The units the picked augments hand over: ``[{augment, unit, star_now, star_final, final_by, certain, rule,
    candidates, evidence}]`` (see the module docstring).

    ``board``: my units in the newest end-of-game write ([{id, star}]); ``emblems``: the emblems held
    (``hand_context(...)["emblems"]`` or trait ids); ``ledger``: ``GameLog.ledger`` (``units: {id: {bought ...}}``);
    ``events``: the client log's events with ``ts`` (``purchase`` / ``star_up``); ``stage``: the round now. ``prior``: this
    function's answer of an earlier tick of the same game: a unit named there stays named (its evidence can leave the
    board: the emblem moves, the unit goes to the bench). ``board_before``: my board in a write made before the pick
    (the round before's, ``comps.hand_context``'s ``prev_board``): a star it already showed is not the card's."""
    from .augments import augment_grants

    by = setdata.augment_by_id()
    held_board = _board(board)
    held_emblems = _emblem_traits(emblems)
    kept = {r["augment"]: r for r in prior or [] if isinstance(r, dict) and r.get("unit") and r.get("rule") in RANDOM_RULES}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in picks or []:
        aid, stage_picked, ts = _pick(p)
        if not aid or aid in seen:
            continue
        seen.add(aid)
        play = play_of(aid, setdata.set_key) or {}
        if (play.get("unit") or {}).get("rule") in RANDOM_RULES:
            row = _resolve(aid, play, stage_picked, ts, setdata, board=held_board, emblems=held_emblems, ledger=ledger,
                           events=list(events or []), stage=stage, before=_board(board_before) if board_before is not None else None)
            old = kept.get(aid)
            if old and not row["unit"]:
                row = {**row, "unit": old["unit"], "certain": old.get("certain", row["certain"]), "candidates": [old["unit"]],
                       "star_now": max(row["star_now"], int(old.get("star_now") or 1)),
                       "final_by": row["final_by"] or old.get("final_by"), "evidence": list(old.get("evidence") or []) + ["（上一次认出的）"]}
            out.append(row)
            continue
        a = by.get(aid)
        if a is None:
            continue
        shop = {c.id for c in setdata.champions if c.shop_unit}
        for u in augment_grants(a, setdata)["units"]:
            if u["id"] not in shop:
                continue
            star = max(int(u.get("star") or 1), held_board.get(u["id"], 0))
            out.append({"augment": aid, "unit": u["id"], "star_now": star, "star_final": int(u.get("star") or 1), "final_by": stage_picked,
                        "certain": True, "rule": "named", "candidates": [u["id"]], "evidence": ["海克斯描述写明给这个弈子"]})
    return out


class UnitTracker:
    """``augment_units`` across the ticks of one game: it keeps my board of each round it saw (so a pick's
    ``board_before`` is the board of the newest round before the pick) and the last answer (``prior``). A new game
    (another ``game``) starts fresh. Feed it every build; it holds nothing the panel cannot rebuild from the next game on."""

    def __init__(self) -> None:
        self.game: Any = None
        self.boards: dict[str, list[dict[str, Any]]] = {}  # round -> my board seen in it (the last write of that round)
        self.rows: list[dict[str, Any]] = []

    def update(self, game: Any, picks: Iterable[Any] | None, setdata: SetData, *, board: Iterable[Any] | None = None,
               emblems: Iterable[Any] | None = None, ledger: dict[str, Any] | None = None,
               events: Sequence[dict[str, Any]] | None = None, stage: Any = None) -> list[dict[str, Any]]:
        if game != self.game:
            self.game, self.boards, self.rows = game, {}, []
        if stage and _stage(stage) and board is not None:
            self.boards[str(stage)] = [dict(u) for u in board if isinstance(u, dict)]
        out: list[dict[str, Any]] = []
        done: set[str] = set()
        for p in picks or []:
            aid, picked, _ = _pick(p)
            if not aid or aid in done:
                continue
            done.add(aid)
            st = _stage(picked)
            earlier = sorted((s for s in self.boards if st and _stage(s) and _stage(s) < st), key=_stage)
            before = self.boards[earlier[-1]] if earlier else None
            out += augment_units([p], setdata, board=board, emblems=emblems, ledger=ledger, events=events, stage=stage,
                                 board_before=before, prior=self.rows)
        self.rows = out
        return out


def with_augment_units(held: Any, units: Sequence[dict[str, Any]] | None) -> Any:
    """``held`` (``recommend.Holdings``) with each named ``augment_units`` unit counted as acquired at ``star_now``
    (``ledger_counts`` raised to 3^(star-1) copies; ``near`` gets the unit: it may be on the bench). Unchanged without one."""
    from dataclasses import replace

    rows = [r for r in units or [] if r.get("unit")]
    if not rows or held is None:
        return held
    ledger = dict(held.ledger_counts)
    for r in rows:
        ledger[r["unit"]] = max(ledger.get(r["unit"], 0), held.low(r["unit"]), 3 ** (max(1, int(r.get("star_now") or 1)) - 1))
    near = None if held.near is None else frozenset(held.near | {r["unit"] for r in rows})
    return replace(held, ledger_counts=ledger, near=near)


# ------------------------------------------------------------------ the constraint


def comp_constraints(picks: Iterable[Any] | None, setdata: SetData, *, units: Sequence[dict[str, Any]] | None = None,
                     emblems: Iterable[Any] | None = None, stage: Any = None) -> dict[str, Any]:
    """What the picked augments ask of the comp, as one constraint: ``{must_carry_3star, unit, star_final, final_by,
    certain, trait_vertical, require_traits (the comp must play these: a trait augment, an emblem crown, a prismatic
    tour), prefer_traits, prefer_units, prefer_style ("reroll" | "fast" | None), avoid (styles), granted: [{unit,
    augment, need_trait}] (units the cards hand over; one with ``need_trait`` counts only for a comp that plays that
    trait: 巨星能量's 莉莉娅 is K/DA + 护卫 and must not pull toward 护卫 · 贾克斯), reason_text, per_augment: [{augment,
    mode, kinds, note, sources}]}``. ``comp_satisfies`` checks a candidate against it.

    ``units``: ``augment_units(...)`` for the same picks (named units feed ``unit`` / ``prefer_units``); ``emblems``: the
    emblems held (a 金色星光秀 emblem among them names the vertical). The first card that guarantees a 3-star sets
    ``must_carry_3star``; a hero augment's unit comes next, then the rest add traits and units to prefer."""
    names, traits, champs = _names(setdata)
    aug_names = {a.id: a.name() for a in setdata.augments}
    by_aug = {r["augment"]: r for r in units or []}
    held_traits = _emblem_traits(emblems)
    out: dict[str, Any] = {"must_carry_3star": False, "unit": None, "star_final": None, "final_by": None, "certain": False,
                           "trait_vertical": None, "require_traits": [], "prefer_traits": [], "prefer_units": [], "prefer_style": None,
                           "avoid": [], "granted": [], "reason_text": "", "per_augment": []}
    reasons: list[str] = []

    def add(key: str, values: Iterable[Any]) -> None:
        for v in values:
            if v and v not in out[key]:
                out[key].append(v)

    seen: set[str] = set()
    for p in picks or []:
        aid, _, _ = _pick(p)
        if not aid or aid in seen:
            continue
        seen.add(aid)
        play = play_of(aid, setdata.set_key)
        if not play:
            continue
        comp = play.get("comp") or {}
        mode = comp.get("mode") or "none"
        name = aug_names.get(aid, aid)
        out["per_augment"].append({"augment": aid, "name": name, "mode": mode, "kinds": play.get("kinds") or [],
                                   "note": comp.get("note") or "", "sources": play.get("sources") or []})
        row = by_aug.get(aid)
        uid = (row or {}).get("unit")
        if mode == "carry_3star":
            star_final = (row or {}).get("star_final") or (play.get("unit") or {}).get("star_final") or 3
            final_by = (row or {}).get("final_by")
            if uid:
                unit_traits = list(champs[uid].traits) if uid in champs else []
                vertical = next((t for t in held_traits if t in ((play.get("unit") or {}).get("emblem_traits") or {}).get(uid, [])), None)
                if not out["must_carry_3star"]:
                    out.update(must_carry_3star=star_final >= 3, unit=uid, star_final=star_final, final_by=final_by,
                               certain=bool((row or {}).get("certain")))
                    if vertical and play.get("emblem"):
                        out["trait_vertical"] = vertical
                add("prefer_units", [uid])
                add("prefer_traits", ([vertical] if vertical else []) + unit_traits)
                when = f"{final_by} " if final_by and final_by != (p.get("stage") if isinstance(p, dict) else None) else ""
                text = f"{name}：{when}必得三星{names.get(uid, uid)}，按{names.get(uid, uid)}三星玩"
                if vertical:
                    text += f"；{traits.get(vertical, vertical)}纹章 → {traits.get(vertical, vertical)}做主羁绊"
                reasons.append(text)
            else:
                cands = (row or {}).get("candidates") or []
                rule = (play.get("unit") or {}).get("rule")
                if rule == "next_1cost_bought":
                    reasons.append(f"{name}：下一个买的 1 费直接三星，先定阵容再买它的 1 费主C")
                elif rule == "first_3star":
                    reasons.append(f"{name}：第一个升三星的弈子之后每回合再送，走搜三星阵容")
                else:
                    who = "、".join(names.get(u, u) for u in cands[:4]) + (" 等" if len(cands) > 4 else "")
                    reasons.append(f"{name}：给的弈子还没认出（{who}），认出后按它三星玩")
                if comp.get("prefer_style"):
                    out["prefer_style"] = out["prefer_style"] or comp["prefer_style"]
        elif mode == "hero_carry":
            hero = play.get("hero")
            add("prefer_units", comp.get("prefer_units") or ([hero] if hero else []))
            add("prefer_traits", comp.get("prefer_traits") or [])
            if not out["unit"]:
                out["unit"] = hero
            reasons.append(f"{name}：英雄海克斯，按{names.get(hero, hero)}当主C玩")
        elif mode == "trait_vertical":
            t = comp.get("trait_vertical")
            if t and not out["trait_vertical"]:
                out["trait_vertical"] = t
            add("require_traits", [t] if t else [])
            add("prefer_traits", [t] if t else [])
            add("prefer_units", comp.get("prefer_units") or [])
            short = comp.get("short")
            reasons.append(f"{name}：{short}，玩{traits.get(t, t)}" if short else f"{name}：{traits.get(t, t)}做主羁绊")
        elif mode == "play_trait":
            add("prefer_traits", comp.get("prefer_traits") or [])
            add("prefer_units", comp.get("prefer_units") or [])
            cap = comp.get("max_trait_count")
            tn = "、".join(traits.get(t, t) for t in comp.get("prefer_traits") or [])
            reasons.append(f"{name}：{tn}只上 {cap} 个以内" if cap else f"{name}：阵容里要有{tn}")
        elif mode == "flex_emblem":
            if uid:
                add("prefer_units", [uid])
            reasons.append(f"{name}：按拿到的纹章选阵容")
        elif mode in ("reroll", "fast_level"):
            style = comp.get("prefer_style") or ("reroll" if mode == "reroll" else "fast")
            out["prefer_style"] = out["prefer_style"] or style
            reasons.append(f"{name}：" + ("偏向搜三星的阵容" if style == "reroll" else "偏向速 8 / 速 9 的阵容"))
        elif comp.get("prefer_style") and not out["prefer_style"]:
            out["prefer_style"] = comp["prefer_style"]
        add("avoid", comp.get("avoid") or [])
        for g in play.get("grants") or []:
            out["granted"].append({"unit": g, "augment": aid, "need_trait": play.get("grants_need_trait")})
    if out["prefer_style"] in out["avoid"]:
        out["prefer_style"] = None
    out["reason_text"] = "；".join(reasons)
    return out


# ------------------------------------------------------------------ the comps


def style_of(comp: dict[str, Any]) -> str | None:
    """"reroll" (level 5 / 6 / 7 roll-down: Blitz ``5 级 D 牌``, MetaTFT ``lvl 5``), "fast" (速 8 / 9 / 10, ``Fast 9``),
    or None (standard, unknown) for a candidate (``comps.candidates``)."""
    lv = str(comp.get("levelling") or "").lower()
    if any(k in lv for k in ("d 牌", "lvl 5", "lvl 6", "lvl 7", "reroll")):
        return "reroll"
    if "速" in lv or "fast" in lv:
        return "fast"
    return None


def comp_plays(comp: dict[str, Any], trait: str, setdata: SetData, vertical: bool = False) -> bool:
    """The candidate plays ``trait``. ``vertical``: as its main trait, not on the side: named in the comp's name
    (``name_traits``), or at its second tier or higher (``trait_tiers``: 1 = the first breakpoint), or its units reach the
    trait's second breakpoint. For star-based traits, a high tier can come from just two units. Unless the comp
    names the trait, use its main traits by board membership. Without ``vertical``: the first breakpoint is enough."""
    tiers = comp.get("trait_tiers") or {}
    if trait in (comp.get("name_traits") or []):
        return True
    if vertical:
        from .collab import STAR_TRAITS
        from .comps import main_traits

        if trait in STAR_TRAITS.get(str(setdata.set_key), ()):
            # 护卫 · 贾克斯 · 萨勒芬妮 reaches tier 2 K/DA with just 莉莉娅 and 蕾欧娜.
            return trait in main_traits(comp, setdata)
    tier = tiers.get(trait)
    if isinstance(tier, int) and tier >= (2 if vertical else 1):
        return True
    if not vertical and trait in (comp.get("traits") or []):
        return True
    champs = {c.id: c for c in setdata.champions}
    tr = next((t for t in setdata.traits if t.id == trait), None)
    n = sum(1 for u in comp.get("units") or [] if isinstance(u, dict) and trait in (getattr(champs.get(u.get("id")), "traits", None) or []))
    bps = list(tr.breakpoints) if tr else []
    need = (bps[1] if vertical and len(bps) > 1 else bps[0]) if bps else None
    return need is not None and n >= need


def comp_satisfies(constraint: dict[str, Any], comp: dict[str, Any], setdata: SetData) -> dict[str, Any]:
    """A candidate against ``comp_constraints``: ``{ok, traits_ok, missing_traits, unit_role (comps_with_unit's role of
    the 3-star unit, None when the comp lacks it), granted_counts: [units of ``granted`` that count for this comp]}``.
    ``ok``: it plays every ``require_traits`` as its vertical (``comp_plays``) and, with ``must_carry_3star``, holds the
    unit as main carry, carry or core. A granted unit with a ``need_trait`` counts only where that trait is the vertical."""
    missing = [t for t in constraint.get("require_traits") or [] if not comp_plays(comp, t, setdata, vertical=True)]
    role = None
    if constraint.get("unit"):
        rows = comps_with_unit(constraint["unit"], [comp], setdata)
        role = rows[0]["role"] if rows else None
    unit_ok = not constraint.get("must_carry_3star") or role in ("main_carry", "carry", "core")
    counts = [g["unit"] for g in constraint.get("granted") or []
              if not g.get("need_trait") or comp_plays(comp, g["need_trait"], setdata, vertical=True)]
    return {"ok": not missing and unit_ok, "traits_ok": not missing, "missing_traits": missing, "unit_role": role,
            "granted_counts": counts}


def comps_with_unit(unit: str | None, cands: Sequence[dict[str, Any]] | None, setdata: SetData) -> list[dict[str, Any]]:
    """The candidates (``comps.candidates``) holding ``unit``, best role first: ``[{key, name, role ("main_carry" |
    "carry" | "core" | "flex"), star (the comp's planned star of the unit, when its guide gives one), style, avg_place,
    games, source}]``; empty without a unit."""
    from .comps import main_carry

    if not unit:
        return []
    order = {"main_carry": 0, "carry": 1, "core": 2, "flex": 3}
    out = []
    for c in cands or []:
        row = next((u for u in c.get("units") or [] if isinstance(u, dict) and u.get("id") == unit), None)
        if row is None:
            continue
        if main_carry(c) == unit:
            role = "main_carry"
        elif unit in (c.get("carries") or []):
            role = "carry"
        elif row.get("core"):
            role = "core"
        else:
            role = "flex"
        out.append({"key": c.get("key"), "name": c.get("name"), "role": role, "star": row.get("star"), "style": style_of(c),
                    "avg_place": c.get("avg_place"), "games": c.get("games"), "source": c.get("source")})
    out.sort(key=lambda r: (order[r["role"]], r["avg_place"] if isinstance(r["avg_place"], (int, float)) else 9.0))
    return out

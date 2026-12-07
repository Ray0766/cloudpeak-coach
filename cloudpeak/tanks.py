"""A comp's main tank built by his own statistics (Ray 2026-12-07, on the 实时教练 card of 天才 · 玛尔扎哈 · 艾克: 你看这个
艾克，他是这个阵容里唯一的主坦，肯定是优先带他胜率最高的那几件装备啊; 别的阵容也一样. The lead session's rule, taken).

The main tanks of a comp (``main_tanks``): its units whose role is a tank (the client's ``DA_Role_*Tank*``) and whose
build in the comp is a tank build (more than half of it tank items, ``Lookup.tank_item``: a tank-role unit the guide
builds as a carry - 雷克顿 / 奥拉夫 with 无尽之刃, 安妮 with 珠光护手 - is the comp's carry, not its tank, and keeps
its build), the one given most items first (Blitz's ``avg_items``; a MetaTFT comp: its build's boards). Two such units
are both main tanks (the second after the first); a tank the guide gives no build is not one.

A main tank's build (``tank_build``): of the unit's three-item builds over all its MetaTFT boards (every comp, not only
this one: the bundle's ``unit_builds``), the ones of ordinary items (no radiant item, emblem, artifact, crown or support
item: what the comp can make) with at least ``TANK_MIN_GAMES`` boards, the best by the 弈子 page's 三神装 rule
(``pages.row_stats``: 名次差 against the unit's other three-item boards, shrunk toward 0 by its boards - with 500+
boards nearly the order of the average placements). The guide's own build competes too when it has as many boards,
whatever its items (阿木木's Blitz build holds 天才纹章 and places better than any ordinary one: it stays). Without
such a build, his three best single items by the same rule (``source`` "items"). The guide's build stays beside it
for comparison (``was``, with its own numbers).

Every build of the comp also goes through the comp's effect rules (Ray 2026-12-07: 很显然这个蚂蚱是自带减魔抗的，这个阵容
不需要出减法抗装备；而且主C是法伤，主T为什么要带薄暮; the rules: items.py, "the comp's effect rules", ``effect_reason``): the
builds are walked main carry, the guide's other carries, the main tanks, the rest (``fit_comp``), and a utility item the
rules leave out (护甲击碎 / 魔抗击碎 the comp's damage does not meet, an effect a unit's ability or a build walked before
applies already, a 重伤 / 魔抗击碎 item on the main carry: a physical one keeps his 最后的轻语) is dropped with its
reason (``dropped``: the card says it). A main tank's build is picked among his builds the rules leave whole (the filter first, then the best); another unit keeps the
guide's other items and gets the best of his builds holding them (``refit``: the same boards and rule, else his best
single items), or the build stays short without the table.

Applied once to the comps as they are loaded (``apply``: the Blitz comps and the MetaTFT comps of the bundle in use),
so the card (one 图流, the card over the home page, the game page's target), the board's items, the game's 装备
按目标阵容, the strip and the components' plan (``comps.item_carriers``) all read the same build.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from .comps import Lookup
from .items import build_reasons, effect_reason, effect_rules, take_build
from .models import SetData

TANK_MIN_GAMES = 500  # a build's own boards (the standard error of an average placement is ~2.3 / sqrt(n): 0.10 at 500)
TANK_ITEMS = 3
RULE_TANK = (f"主坦按他自己的统计出装：这个弈子在所有阵容里的三件套（只算普通成装、至少 {TANK_MIN_GAMES} 局，先去掉阵容的功能装规则"
             "不要的），按名次差"
             "（和他其他三件套比，局数少的先向 0 收缩，和弈子页三神装同一口径）取最好的一套；没有够局数的三件套时取单件前三。"
             "攻略原来那套留作对照")
RULE_REFIT = (f"功能装按规则去掉后，补上这个弈子在所有阵容里带着其余几件的最好三件套（只算普通成装、至少 {TANK_MIN_GAMES} 局，"
              "按名次差）；没有就补单件统计最好的")
ROLE_TANK = "Tank"


def _lk(setdata: SetData | Lookup) -> Lookup:
    return setdata if isinstance(setdata, Lookup) else Lookup(setdata)


def is_tank_build(items: Iterable[str], lk: Lookup) -> bool:
    """More than half of the build's items carry the tank tag (as compcard._tank_build)."""
    got = [i for i in items if i]
    return bool(got) and sum(1 for i in got if lk.tank_item(i)) / len(got) > 0.5


def tank_role(uid: str, lk: Lookup) -> bool:
    ch = lk.champs.get(uid)
    return ch is not None and ROLE_TANK in str(getattr(ch, "role", "") or "")


def main_tanks(units: Iterable[tuple[str, list[str], float]], setdata: SetData | Lookup) -> list[str]:
    """The comp's main tanks (the module's rule) of ``units`` (unit id, its build in the comp, how many items it is
    given), the most items first."""
    lk = _lk(setdata)
    got = [(uid, w) for uid, items, w in units if items and tank_role(uid, lk) and is_tank_build(items, lk)]
    seen: dict[str, float] = {}
    for uid, w in got:
        seen[uid] = max(seen.get(uid, w), w)
    return sorted(seen, key=lambda u: -seen[u])


def _builds(uid: str, unit_items: dict[str, Any] | None) -> tuple[float, float, dict[str, Any]] | None:
    b = ((unit_items or {}).get("unit_builds") or {}).get(uid)
    if not isinstance(b, dict) or not b.get("games") or not isinstance(b.get("avg_place"), (int, float)):
        return None
    return float(b["games"]), float(b["avg_place"]), b.get("builds") or {}


def _row(items: list[str], s: dict[str, Any], N: float, A: float, lk: Lookup) -> dict[str, Any]:
    from .pages import row_stats

    st = row_stats(s["games"], s["avg_place"], N, A, pick=s["games"] / N, top4=s.get("top4"), win=s.get("win"))
    return {"items": items, "games": int(s["games"]), "avg": st["avg"], "diff": st["diff"], "letter": st["letter"],
            "top4": st["top4"], "win": st["win"], "pick": st["pick"], "_key": st["_key"]}


def build_stats(uid: str, items: Iterable[str], unit_items: dict[str, Any] | None, setdata: SetData | Lookup) -> dict[str, Any] | None:
    """A three-item build's numbers on the unit (over all its boards; None when the bundle has no row of it)."""
    got = _builds(uid, unit_items)
    items = [i for i in items if i]
    if got is None or len(items) != TANK_ITEMS:
        return None
    N, A, rows = got
    s = rows.get("|".join(sorted(items)))
    return _public(_row(items, s, N, A, _lk(setdata))) if isinstance(s, dict) else None


def tank_build(uid: str, unit_items: dict[str, Any] | None, setdata: SetData | Lookup,
               guide: Iterable[str] | None = None, ok: Callable[[list[str]], bool] | None = None) -> dict[str, Any] | None:
    """The unit's best build by his own statistics (the module's rule; ``guide``: the comp's build of him, a candidate
    whatever its items; ``ok``: the builds the comp's effect rules leave whole, the others are no candidates):
    ``{items, source: "build" | "items", games, avg, diff, letter, top4, win, pick}`` (``source`` "items": his three best
    single items ``ok`` takes, each's numbers in ``rows``); None without data."""
    from .pages import _plain

    lk = _lk(setdata)
    got = _builds(uid, unit_items)
    if got is not None:
        N, A, rows = got
        cands = []
        mine = "|".join(sorted(i for i in guide or [] if i))
        for key, s in rows.items():
            items = key.split("|")
            if not isinstance(s, dict) or s.get("games", 0) < TANK_MIN_GAMES or not (key == mine or all(_plain(lk, i) for i in items)):
                continue
            if key == mine:
                items = [i for i in guide or [] if i]  # in the guide's order
            if ok is not None and not ok(items):
                continue
            r = _row(items, s, N, A, lk)
            if r["_key"] is not None:
                cands.append(r)
        if cands:
            best = min(cands, key=lambda r: r["_key"])
            return {**_public(best), "source": "build"}
    return _singles(uid, [], TANK_ITEMS, unit_items, lk, ok)


def _singles(uid: str, kept: list[str], size: int, unit_items: dict[str, Any] | None, lk: Lookup,
             ok: Callable[[list[str]], bool] | None) -> dict[str, Any] | None:
    """``kept`` filled up to ``size`` with the unit's best single items (``TANK_MIN_GAMES`` boards, ordinary, by the
    same rule), each one ``ok`` takes with those before: ``{items, source "items", rows}``, None when none is added."""
    from .pages import _plain, _unit_rows, row_stats

    singles = []
    for iid, n, avg, G, A1, *rates in _unit_rows(uid, unit_items):
        if n < TANK_MIN_GAMES or not _plain(lk, iid):
            continue
        st = row_stats(n, avg, G, A1, pick=n / G, top4=(rates + [None])[0], win=(rates + [None, None])[1])
        if st["_key"] is not None:
            singles.append((st["_key"], iid, st, int(n)))
    singles.sort(key=lambda x: x[0])
    items, rows = list(kept), []
    for _, iid, st, n in singles:
        if len(items) >= size:
            break
        if iid in items or (ok is not None and not ok(items + [iid])):
            continue
        items.append(iid)
        rows.append({"item": iid, "games": n, "avg": st["avg"], "diff": st["diff"], "letter": st["letter"]})
    return {"items": items, "source": "items", "rows": rows} if rows else None


def refit(uid: str, kept: list[str], size: int, unit_items: dict[str, Any] | None, setdata: SetData | Lookup,
          ok: Callable[[list[str]], bool] | None = None) -> dict[str, Any] | None:
    """What the effect rules leave of a build of ``size`` items (``kept``) filled up by the unit's statistics
    (``RULE_REFIT``): the best of his three-item builds holding ``kept`` (ordinary items besides, ``TANK_MIN_GAMES``
    boards, ``ok``), ``kept`` first; else his best single items (``_singles``); None without data."""
    from collections import Counter

    from .pages import _plain

    lk = _lk(setdata)
    if size <= len(kept):
        return None
    got = _builds(uid, unit_items)
    if got is not None and size == TANK_ITEMS:
        N, A, rows = got
        cands = []
        for key, s in rows.items():
            if not isinstance(s, dict) or s.get("games", 0) < TANK_MIN_GAMES:
                continue
            rest = Counter(key.split("|"))
            rest.subtract(Counter(kept))
            if any(v < 0 for v in rest.values()):
                continue
            extra = [i for i, v in rest.items() for _ in range(v)]
            items = list(kept) + extra
            if not all(_plain(lk, i) for i in extra) or (ok is not None and not ok(items)):
                continue
            r = _row(items, s, N, A, lk)
            if r["_key"] is not None:
                cands.append(r)
        if cands:
            return {**_public(min(cands, key=lambda r: r["_key"])), "source": "build"}
    return _singles(uid, kept, size, unit_items, lk, ok)


def _public(r: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _same(a: Iterable[str], b: Iterable[str]) -> bool:
    return sorted(a) == sorted(b)


def _note(uid: str, tb: dict[str, Any], was: list[str], source: str, rank: int, unit_items: dict[str, Any] | None,
          lk: Lookup) -> dict[str, Any]:
    return {"rank": rank, "build": tb, "same": _same(tb["items"], was),
            "was": {"items": list(was), "source": source, **(build_stats(uid, was, unit_items, lk) or {})}, "rule": RULE_TANK}


def _rules_key(rules: dict[str, Any], uid: str, taken: dict[str, tuple[str, str]]) -> tuple[Any, ...]:
    return (uid == rules.get("main"), rules.get("damage"), tuple(sorted(rules.get("abilities") or {})),
            tuple(sorted((g, tuple(t)) for g, t in taken.items())))


def fit_comp(units: Iterable[tuple[str, list[str], float]], carries: Iterable[str], unit_items: dict[str, Any] | None,
             setdata: SetData | Lookup, source: str, main: str | None = None, memo: dict[Any, Any] | None = None
             ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """A comp's builds by the module's rules: ``units`` (unit id, the guide's build of it, how many items it is given),
    ``carries`` (the guide's, main carry first), ``main`` (its main carry: ``comps.pick_main_carry``; None: the first
    carry not built as a tank). Returns (the comp's effect rules: ``items.effect_rules`` with ``taken``: {group: [unit,
    item]} of the builds, {uid: {items, same (as the guide's), dropped: [``effect_reason``], tank: a main tank's note
    (``tank_notes``) | None, refit: ``refit``'s answer | None}})."""
    lk = _lk(setdata)
    memo = {} if memo is None else memo
    units = [(uid, [i for i in items if i], w) for uid, items, w in units]
    builds: dict[str, list[str]] = {}
    for uid, items, _ in units:
        builds.setdefault(uid, items)
    tanks = main_tanks(units, lk)
    carries = [u for u in carries if u in builds]
    if main is None:
        main = next((u for u in carries if not is_tank_build(builds[u], lk)), None) or next(iter(carries), None)
    rules = effect_rules(list(builds), main, lk)
    head = [u for u in [main, *carries] if u and u not in tanks]
    order = list(dict.fromkeys(u for u in [*head, *tanks, *builds] if u in builds))
    taken: dict[str, tuple[str, str]] = {}
    out: dict[str, dict[str, Any]] = {}
    for uid in order:
        was = builds[uid]
        seen = dict(taken)

        def ok(items: list[str], uid: str = uid, seen: dict[str, tuple[str, str]] = seen) -> bool:
            return not build_reasons(items, uid, rules, lk, seen)[1]

        note, fit = None, None
        keep, dropped = build_reasons(was, uid, rules, lk, seen)
        new = was if not dropped else keep
        if uid in tanks:
            mkey = (uid, tuple(sorted(was)), _rules_key(rules, uid, seen))
            if mkey not in memo:  # (his best of the builds the rules leave whole, his best of all)
                memo[mkey] = (tank_build(uid, unit_items, lk, guide=was, ok=ok), tank_build(uid, unit_items, lk, guide=was))
            tb, best = memo[mkey]
            if tb is not None:
                note = _note(uid, tb, was, source, tanks.index(uid), unit_items, lk)
                new = list(tb["items"])
                why = {r["item"]: r for r in dropped}
                for i in (best or {}).get("items") or []:  # what the rules took out of his best (薄暮法袍 in a magic comp)
                    r = None if i in new or i in why else effect_reason(i, uid, rules, lk, seen)
                    if r is not None:
                        why[i] = r
                dropped = [r for i, r in why.items() if i not in new]
        elif dropped:
            fit = refit(uid, keep, len(was), unit_items, lk, ok)
            if fit is not None:
                new = list(fit["items"])
        take_build(new, uid, taken)
        out[uid] = {"items": list(new), "same": _same(new, was), "dropped": dropped, "tank": note, "refit": fit}
    rules["taken"] = {g: list(t) for g, t in taken.items()}
    return rules, out


def tank_notes(units: Iterable[tuple[str, list[str], float]], unit_items: dict[str, Any] | None, setdata: SetData | Lookup,
               source: str, memo: dict[Any, Any] | None = None, carries: Iterable[str] = ()) -> dict[str, dict[str, Any]]:
    """The comp's main tanks (``main_tanks`` of ``units``: unit id, its build in the comp, how many items it is given), each
    with his build by his statistics after the comp's effect rules (``fit_comp``): ``{uid: {rank, build, same, was:
    {items, source, <its numbers>}, rule}}``; a tank without data has none."""
    _, got = fit_comp(units, carries, unit_items, setdata, source, memo=memo)
    return {uid: g["tank"] for uid, g in got.items() if g["tank"] is not None}


_UNIT_KEYS = ("tank", "dropped", "refit")


def _restore_blitz(comp: dict[str, Any]) -> None:
    comp.pop("effects", None)
    for u in comp.get("units") or []:  # back to the guide's builds (applied again with another bundle)
        if isinstance(u, dict):
            if "items_blitz" in u:
                u["items"] = list(u.pop("items_blitz"))
            for k in _UNIT_KEYS:
                u.pop(k, None)


def _restore_metatft(comp: dict[str, Any]) -> None:
    comp.pop("effects", None)
    if "builds_metatft" in comp:  # back to MetaTFT's builds
        comp["builds"] = comp.pop("builds_metatft")


def _apply_blitz(comp: dict[str, Any], linked: dict[str, Any] | None, unit_items: dict[str, Any] | None, lk: Lookup,
                 played: dict[str, dict[str, float]], memo: dict[Any, Any]) -> None:
    from .comps import _from_blitz, pick_main_carry

    cand = _from_blitz(comp, linked, lk)  # its carries and main carry as the game reads them
    units = [u for u in comp.get("units") or [] if isinstance(u, dict) and u.get("id")]
    rules, got = fit_comp([(u["id"], [i for i in u.get("items") or [] if isinstance(i, str)], float(u.get("avg_items") or 0)) for u in units],
                          cand["carries"], unit_items, lk, "blitz", main=pick_main_carry(cand, played, lk), memo=memo)
    comp["effects"] = rules
    for u in units:
        g = got.get(u["id"])
        if g is None:
            continue
        for k in _UNIT_KEYS:
            if g[k]:
                u[k] = g[k]
        if not g["same"]:
            u["items_blitz"] = [i for i in u.get("items") or [] if isinstance(i, str)]
            u["items"] = list(g["items"])


def _apply_metatft(comp: dict[str, Any], unit_items: dict[str, Any] | None, lk: Lookup, played: dict[str, dict[str, float]],
                   memo: dict[Any, Any]) -> None:
    from .comps import _from_metatft, pick_main_carry

    builds = [bd for bd in comp.get("builds") or [] if isinstance(bd, dict) and bd.get("unit") and isinstance(bd.get("items"), list)]
    first: dict[str, dict[str, Any]] = {}
    for bd in builds:  # each unit's most played build in the comp
        if bd["unit"] not in first or (bd.get("games") or 0) > (first[bd["unit"]].get("games") or 0):
            first[bd["unit"]] = bd
    cand = _from_metatft(comp, lk)
    rules, got = fit_comp([(uid, [str(i) for i in bd["items"]], float(bd.get("games") or 0)) for uid, bd in first.items()],
                          cand["carries"], unit_items, lk, "metatft", main=pick_main_carry(cand, played, lk), memo=memo)
    comp["effects"] = rules
    taken = rules["taken"]
    out, changed = [], False
    for bd in comp.get("builds") or []:
        uid = bd.get("unit") if isinstance(bd, dict) else None
        g = got.get(uid) if uid in first else None
        if g is None:
            out.append(bd)
            continue
        if bd is first[uid]:
            if g["same"] and not any(g[k] for k in _UNIT_KEYS):
                out.append(bd)
                continue
            # his build in its place: the comp's boards of the build it replaces stay for the order (the most played
            # first); its average placement does not when the items changed (the note has a main tank's build's numbers)
            changed = True
            out.append({**bd, "items": list(g["items"]), "avg_place": bd.get("avg_place") if g["same"] else None,
                        **{k: g[k] for k in _UNIT_KEYS if g[k]}})
        elif g["tank"] is not None:  # a main tank's other builds in the comp: his build is his statistics' one
            changed = True
        elif build_reasons([str(i) for i in bd["items"]], uid, rules, lk, {k: t for k, t in taken.items() if t[0] != uid})[1]:
            changed = True  # another build of a unit the rules leave an item out of
        else:
            out.append(bd)
    if changed:
        comp["builds_metatft"] = comp.get("builds")
        comp["builds"] = out


def applied(bundle: dict[str, Any] | None, blitz: dict[str, Any] | None, setdata: SetData | Lookup) -> tuple[Any, Any]:
    """``apply``, the two back (a loader's one line)."""
    apply(bundle, blitz, setdata)
    return bundle, blitz


def apply(bundle: dict[str, Any] | None, blitz: dict[str, Any] | None, setdata: SetData | Lookup) -> None:
    """Every comp's main tanks built by their statistics (in place, again with another bundle: the comps keep the guide's
    builds in ``items_blitz`` / ``builds_metatft``): the Blitz comps of ``blitz`` and the MetaTFT comps of ``bundle``, by
    the bundle's table. Without the table's builds (a bundle of before 2026-12-07 whose raw documents are gone) the
    single items decide; without the table the comps keep (or get back) the guide's builds."""
    from .comps import unit_item_fits

    unit_items = (bundle or {}).get("unit_items")
    if not isinstance(unit_items, dict):
        unit_items = None
    lk = _lk(setdata)
    memo: dict[str, Any] = {}
    played = unit_item_fits(unit_items)
    metas = [c for c in (bundle or {}).get("comps") or [] if isinstance(c, dict)]
    blitzes = [c for c in (blitz or {}).get("comps") or [] if isinstance(c, dict)]
    for c in metas:
        _restore_metatft(c)
    for c in blitzes:
        _restore_blitz(c)
    by_id = {str(c.get("id")): c for c in metas if c.get("units")}
    for c in blitzes:
        link = c.get("metatft") if isinstance(c.get("metatft"), dict) else None
        _apply_blitz(c, by_id.get(str(link.get("id"))) if link else None, unit_items, lk, played, memo)
    for c in metas:
        _apply_metatft(c, unit_items, lk, played, memo)

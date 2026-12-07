"""Panel states for the fit check (tests/ui/fit_check.py): every phase of the full view built the way the
demo builds them (``cloudpeak.cli._demo_states``: real local data from data/ext, data/sets, data/sheets,
logs/games and logs/timeline, no capture), with the player alive in the last saved game
(``cloudpeak.demo.alive_match``, the demo's own), plus stress
states (a 22-character comp name, 10 units of which 2 have no position, 3 long augment cards, a Spatula
and a Frying Pan on the bench, fast 9 open, 7 opponents with 16-character names) and three states of a game
whose screen readings are away (``UNREAD``: every one behind the stress state's long call, two in an offer, one
in a carousel), and the line about the target in each of its forms (``SAID``: on the real game's planning page, its
lead and commit set to that form, on comps that are what the form says: around one main carry the panel's own target
and its first alternative, on a board of one of two comps of one main carry when the real game's has none, around two the
pinned Blitz comp, unpinned, and its first alternative). Out of a game the full view is the home page: ``nogame`` has no
pins, ``nogame_pins`` three (two comps and one the data does not have). The comps pinned are picked by what they are for
(``pins``), never by id.

``load()`` returns ``(ctx, build)``: ``build(name) -> state`` for each name in ``NAMES``."""

from __future__ import annotations

import copy
import time
from typing import Any

NAMES = ("nogame", "nogame_pins", "carousel", "offer_open", "offer_reroll", "armory", "planning_blitz", "planning_tank", "planning_meta", "combat",
         "out", "stale",
         "stress", "stress_offer", "unread", "offer_unread", "carousel_unread", "said_open", "said_switched", "said_behind",
         "said_close_variant", "said_close", "picked", "picked_offer", "collab_pick", "collab", "collab_jazz")
# three augments picked (羁绊天梯 among them: its block on; no augment pick ahead: the card's augment row off), a hero
# augment and a crown that hand over a unit, an emblem and an item (situation.py, comps.augment_grants)
PICKED = ("DA_TraitLadder", "DA_Sett19_HeroAugment", "DA_19_HeartsteelCrown", "DA_Slammin", "DA_CheatCode")  # the last two ask
# something each round / goal: 现在's task lines and the strip's 任务 row (cloudpeak/quests.py)
# the augment offer with 羁绊天梯 picked before (``picked_offer``: its block a fourth panel under the three cards)
# 合奏 (cloudpeak/collab.py): ``collab_pick`` one unit of COLLAB_GROUP clicked (the groups that have it listed),
# ``collab`` COLLAB_GROUP chosen (its block's 看合奏阵容卡; fit_check's act "collab-card" opens its card), ``collab_jazz``
# the same with a Spatula and a Frying Pan on the bench (emblems to make: the block's 看爵士乐多羁绊卡, act "collab-jazz"). The groups are
# fixed for the set: #8 is the one the round-34 report names (天才 · 玛尔扎哈's 玛尔扎哈 is in it), else the first
COLLAB_GROUP = 8
# the line about the target (view.status) in each form: 方向未定 with a comp a margin better, just switched (and close),
# behind, close around one main carry, close around two: (the target's value minus its first alternative's, rounds that
# alternative led, nothing of my board sunk in the target, switched from another comp, one main carry)
SAID = {"said_open": (-0.1, 1, True, False, False), "said_switched": (-0.02, 0, False, True, False), "said_behind": (-0.12, 1, False, False, False),
        "said_close_variant": (-0.02, 0, False, False, True), "said_close": (0.02, 0, False, False, False)}
# a game whose screen readings are away (cloudpeak.readings; live publishes them as state["readings"]): the state
# each is built on and the readings missing. None = every reading the panel names.
UNREAD = {"unread": ("stress", None), "offer_unread": ("offer_open", ("gold", "level")), "carousel_unread": ("carousel", ("level",))}
# the armory with a holder for each option (给 <unit>: this set's armory has consumables only, which name none): its three
# options with the longest names, the card's unit with the longest name as their holder and a reading away, so that the
# strip's first row cannot hold 给 <unit> (each: the state it is built on and the readings missing, as in UNREAD)
GIVE = {"armory_unread": ("armory", ("level",))}
NAMES += tuple(GIVE)
UNREAD.update(GIVE)

# The comps the states pin are picked from the local data by what they are for, in the data's order, never by id (a sync
# changes the comps: 2026-12-06's switch to the live server took both ids the states named): ``pins["placed"]`` a Blitz
# comp whose 9 units all have a position, 2 of them not on ``pins["eight"]``'s card, and pinned, its first alternative
# another main carry; ``pins["eight"]`` one of 8 units, all placed (the stress card adds 2 more); ``pins["said"]`` (the
# line about the target's forms around two carries, SAID) a Blitz comp something of my board is sunk in (else every form
# is 方向未定: on the live data no comp of 9 units is), pinned, its first alternative another main carry. ``load()``
# puts them in ``ctx["pins"]``.
PLACED_UNITS, EIGHT_UNITS = 9, 8
GONE = "blitz:c_gone0000"           # a pin the data does not have (the home page names it as such)
LONG_COMP = "星之守护者斗士永恩加里奥阿狸莫甘娜卡莎佐伊"   # 22 characters
LONG_PLAYERS = ["超级无敌暴风雨夜里的孤独行者一号", "WWWWWWWWWWWWWWWW", "MMMMMMMMMMMMMMMM", "暴风雨夜里的孤独行者二号超级无敌",
                "云顶之弈最强王者永远的神一二三四", "QuiteLongNameXYZ", "孤独行者三号超级无敌暴风雨夜里的"]
LONG_AUGS = ["超长名字的海克斯强化一号测试", "另一个特别长的海克斯名字二号", "第三个名字很长的海克斯强化"]
LONG_DESC = ("获得一件随机的成装和两件随机的散件；之后每个阶段开始时，你的每个主C额外获得 15% 攻击速度和 20 点法术强度，"
             "并且每当你的棋子在战斗中阵亡时，获得 1 枚金币（每回合最多 3 枚）；如果你这回合输了，再获得一次免费刷新。")


def load() -> tuple[dict[str, Any], Any]:
    from cloudpeak import demo
    from cloudpeak.advisor import econ_call
    from cloudpeak.augments import load_comp_guides
    from cloudpeak.blitz import link_metatft, load_blitz
    from cloudpeak.compcard import load_blitz_raw
    from cloudpeak.config import load_config
    from cloudpeak.detect import OfferTracker
    from cloudpeak.extstats import load_bundle, queue_for
    from cloudpeak.panel import Panel, PanelInput, decorate_offer_cards, econ_lobby, econ_plan, refresh_view
    from cloudpeak.perceive import HudState
    from cloudpeak.setdata import load_setdata
    from cloudpeak.cli import SheetsCache
    from cloudpeak.compcard import comp_card
    from cloudpeak.comps import Lookup, candidates
    from cloudpeak.state import build_state
    from cloudpeak.stats import salt_for_reading, unit_alias_map
    from cloudpeak.tanks import applied
    from cloudpeak.collab import Choice, current as collab_current

    salt_for_reading()  # the fit check reads the home's data and leaves it as it was, as the demo does
    cfg = load_config()
    set_key = str(cfg["set"]["key"])
    setdata = load_setdata(set_key)
    if setdata is None:
        raise SystemExit("no set data in data/sets (copy the real data first, see tests/ui/fit_check.py)")
    cache = SheetsCache(set_key)
    locales = tuple(cfg["set"]["locales"])
    alias = unit_alias_map(setdata)
    bundle = load_bundle(set_key)
    blitz = load_blitz(set_key)
    if blitz is not None:
        link_metatft(blitz["comps"], (bundle or {}).get("comps"))
    applied(bundle, blitz, setdata)  # main tanks built by their statistics, as the demo and live
    guides = load_comp_guides(queue=queue_for(setdata.channel)) if bundle is not None else None
    blitz_raw = load_blitz_raw(set_key)
    collab_groups = collab_current(set_key)  # op.gg's cached groups, else the bundled list
    dead = demo.demo_match(setdata, alias)
    alive = demo.alive_match(dead)  # as the demo shows it: the player back in a planning round
    huds = demo.demo_huds() or [HudState(stage="3-2", gold=30, level=5, xp=[6, 20], hp=80)]
    hud = demo.alive_hud(next((h for h in huds if h.gold is not None and h.gold >= 20), huds[0]))
    steps = demo.demo_offer_steps(setdata)
    trackers = {
        "none": OfferTracker(),
        "open": steps[0] if steps else OfferTracker(),
        "reroll": next((t for t in steps[1:] if t.active is not None), steps[0] if steps else OfferTracker()),
    }
    armory_ids = [a.id for a in setdata.armory_items][:3]
    panel = Panel()
    spat, pan = "DA_Component_Spatula", "DA_Component_FryingPan"

    def bench(*ids: str) -> dict[str, Any]:
        names = {i.id: i.name() for i in setdata.items}
        return {"value": [{"slot": n + 1, "empty": False, "id": x, "name": names.get(x, x), "score": 0.9, "alternatives": []} for n, x in enumerate(ids)],
                "confidence": 0.9, "source": "screen", "stage": hud.stage}

    def make(match: Any, tracker: Any, plan: list[str], vision: dict[str, Any] | None = None, screens: dict[str, bool] | None = None,
             capture: dict[str, Any] | None = None, picks: list[dict[str, Any]] | None = None, fresh: bool = False,
             collab: dict[str, Any] | None = None) -> dict[str, Any]:
        """One state. ``fresh``: built by a panel of its own, which has seen nothing before (the states share one, which
        holds its target from one build to the next, as in a game)."""
        tracker = copy.deepcopy(tracker)
        state = build_state(
            ts=time.time(),
            capture=capture or {"window": True, "visible": True, "black": False, "size": [3840, 2160], "ocr_ms": 200},
            active=tracker.active, active_seq=tracker.seq, active_since=tracker.active_since,
            last_closed=tracker.last_closed, last_closed_at=tracker.last_closed_at, last_closed_seq=tracker.last_closed_seq,
            setdata=setdata, sheets=cache.get(), plan=plan, locales=locales,
        )
        state["last_game"] = None
        state["match"] = match
        inp = PanelInput(setdata=setdata, sheets=cache.get(), bundle=bundle, blitz=blitz, match=match, hud=hud, offer_hud=hud,
                         plan=[p for p in plan if p.startswith("lock:")] + [p for p in plan if not p.startswith("lock:")],
                         offer=tracker.snapshot(), vision=copy.deepcopy(vision or {}), screens=screens or {}, picks=list(picks or []),
                         comp_guides=guides, blitz_raw=blitz_raw, collab_groups=collab_groups,
                         collab=collab if collab is not None else Choice().view(collab_groups))
        blocks = (Panel() if fresh else panel).build(inp)
        blocks.pop("_ms", None)
        decorate_offer_cards(state, blocks["recommend"], blocks["augments"], bundle)
        state.update(blocks)
        target = blocks["target"] if isinstance(blocks.get("target"), dict) and blocks["target"].get("found") else None
        lobby, _ = econ_lobby(hud, match, blocks.get("scout") if isinstance(blocks.get("scout"), dict) else None)
        call = econ_call(hud, econ_plan(target, bundle, blitz), lobby)
        state["advice_enabled"] = True
        state["advice"] = {"stage": hud.stage, "gold": hud.gold, "level": hud.level, "xp": hud.xp, "hp": hud.hp, "call": call.to_dict()}
        refresh_view(state)
        return state

    def placed(n: int) -> list[tuple[str, set[str]]]:
        """(key, unit ids) of the Blitz comps whose card has ``n`` units, each with a position, in the data's order."""
        out = []
        for c in (blitz or {}).get("comps") or []:
            key = f"blitz:{c.get('id')}"
            units = (comp_card(key, setdata, blitz=blitz, metatft=bundle) or {}).get("units") or []
            if len(units) == n and all(u.get("pos") is not None for u in units):
                out.append((key, {u["id"] for u in units}))
        return out

    def carries(state: dict[str, Any], same: bool) -> bool:
        """The target found with its main carry, and its first alternative (the comp ``lead.versus`` is of) one of the same
        main carry (``same``) or of another."""
        t = state.get("target") or {}
        first = next((a for a in t.get("alternatives") or [] if isinstance(a, dict)), None)
        carry = (t.get("gear") or {}).get("carry_name")
        vs = (t.get("lead") or {}).get("versus") or {}
        return bool(t.get("found") and carry and first and first.get("carry_name") and vs.get("key") == first["key"]
                    and first.get("same_carry") is same and (first["carry_name"] == carry) is same)

    eights, nines = placed(EIGHT_UNITS), placed(PLACED_UNITS)
    if not eights or not nines:
        raise SystemExit(f"no Blitz comp of {EIGHT_UNITS} or {PLACED_UNITS} placed units in the local data (the pins of tests/ui/fit_states.py)")
    eight_key, eight_ids = eights[0]
    extra = [k for k, ids in nines if len(ids - eight_ids) >= 10 - EIGHT_UNITS]
    pins = {"eight": eight_key,
            "placed": next((k for k in extra if carries(make(alive, trackers["none"], [k], fresh=True), same=False)), (extra or [nines[0][0]])[0])}
    held = lambda st: ((st.get("target") or {}).get("commit") or {}).get("held") is True  # noqa: E731
    keys = [f"blitz:{c.get('id')}" for c in (blitz or {}).get("comps") or []]
    pins["said"] = next((k for k in keys for st in [make(alive, trackers["none"], [k], fresh=True)] if held(st) and carries(st, same=False)),
                        pins["placed"])

    def tank_out(key: str, past: int) -> bool:
        """The card's main tank built by his statistics in place of the guide's build (tanks.py, Ray 2026-12-07), from the
        ``past``-th of its carries on (3: not among the first three, the builds column draws him a fourth)."""
        cs = (comp_card(key, setdata, blitz=blitz, metatft=bundle) or {}).get("carries") or []
        return any(c.get("tank") and c["tank"].get("rank") == 0 and not c["tank"].get("same") for c in cs[past:])

    # ``pins["tank"]``: a Blitz comp whose main tank's build is his statistics' and is not among its first three carries
    # (the builds column at its fullest), locked; else one with such a main tank anywhere
    pins["tank"] = next((k for k in keys if tank_out(k, 3)), next((k for k in keys if tank_out(k, 0)), pins["placed"]))
    one_carry: dict[str, Any] = {}

    def one_carry_game() -> Any:
        """The game of the line's forms around one main carry, its states built by a panel of their own (the states' one
        holds the real game's target): the demo's own when the panel's target and its first alternative there are two comps
        of one main carry; else the demo's game with my board (and what the log counted bought) the units of a comp (2
        stars, no items) whose main carry a comp of another family shares, the first (in the data's order) on which they
        are. On 2026-12-06's live data the demo game's 3-star 玛尔扎哈 made the target the one 玛尔扎哈 comp, every
        alternative another carry."""
        if "game" in one_carry:
            return one_carry["game"]
        one_carry["game"] = alive
        if carries(make(alive, trackers["none"], [], fresh=True), same=True) or not (alive or {}).get("me"):
            return alive
        cands = candidates(bundle, blitz, Lookup(setdata))
        families: dict[Any, set[Any]] = {}
        for c in cands:
            families.setdefault(c.get("main_carry"), set()).add(c.get("family") or c["key"])
        for c in cands:
            if not c.get("main_carry") or len(families[c["main_carry"]]) < 2:
                continue
            m = copy.deepcopy(alive)
            board = [{"id": u["id"], "star": 2, "items": []} for u in c.get("units") or []]
            m["me"]["board"] = board
            for p in m.get("players") or []:
                if p.get("me"):
                    p["units"] = copy.deepcopy(board)
            # what the log counted bought is the board too (the holdings count it: the real game's 3-star 玛尔扎哈 stayed)
            m["ledger"] = dict(m.get("ledger") or {}, units={u["id"]: {"bought": 3, "star2": 1, "star3": 0, "copies": 3} for u in board})
            if carries(make(m, trackers["none"], [], fresh=True), same=True):
                one_carry["game"] = m
                break
        return one_carry["game"]

    def long_players(match: dict[str, Any]) -> dict[str, Any]:
        m = copy.deepcopy(match)
        others = [p for p in m.get("players") or [] if not p.get("me")]
        for p, name in zip(others, LONG_PLAYERS):
            p["name"] = name
            p.update(alive=True, health=max(int(p.get("health") or 0), 12))
        return m

    def stress(state: dict[str, Any]) -> dict[str, Any]:
        """The card's name 22 characters, 2 more units without a position, fast 9 open (its comps listed)."""
        card = state.get("compcard") or {}
        other = comp_card(pins["placed"], setdata, blitz=blitz, metatft=bundle) or {}
        have = {u["id"] for u in card.get("units") or []}
        extra = [copy.deepcopy(u) for u in other.get("units") or [] if u["id"] not in have][:10 - len(have)]
        for u in extra:
            u["carry"] = False
        card["units"] = (card.get("units") or []) + extra
        card["name"] = LONG_COMP
        if isinstance(state.get("target"), dict):
            state["target"]["name"] = LONG_COMP
            for a in state["target"].get("alternatives") or []:
                a["name"] = LONG_COMP[::-1]
        f9 = (state.get("econ") or {}).get("fast9")
        if isinstance(f9, dict):
            f9.update(verdict="open", viable=True, text="前期可以考虑九五：金币和血量都够撑到 9 级")
            for c in f9.get("checks") or []:
                if isinstance(c, dict):
                    c["ok"] = True
        refresh_view(state)
        return state

    def long_offer(state: dict[str, Any]) -> dict[str, Any]:
        for block in (state.get("offer"), state.get("last_offer")):
            for o, name in zip((block or {}).get("options") or [], LONG_AUGS):
                o["name"] = name
                o["desc"] = LONG_DESC
        for c, name in zip((state.get("augments") or {}).get("cards") or [], LONG_AUGS):
            c["name"] = name
            c["desc"] = LONG_DESC
        pick = (state.get("augments") or {}).get("pick")
        if isinstance(pick, dict) and isinstance(pick.get("slot"), int) and pick["slot"] < len(LONG_AUGS):
            pick["name"] = LONG_AUGS[pick["slot"]]
        return stress(state)

    bench_two = bench("DA_Component_BFSword", "DA_Component_RecurveBow", "DA_Component_GiantsBelt")
    bench_craft = bench(spat, pan, "DA_Component_GiantsBelt", "DA_Component_NeedlesslyLargeRod")
    armory = {"value": [{"ids": [i], "score": 0.9} for i in armory_ids], "confidence": 0.9, "source": "screen"}

    def unread(state: dict[str, Any], keys: Any) -> dict[str, Any]:
        """``state`` with these screen readings missing since 2-1 (None: every one the panel names)."""
        from cloudpeak.readings import READINGS

        keys = keys or [r.key for r in READINGS if r.announce]
        state["readings"] = {"missing": [{"key": k, "since": "2-1"} for k in keys], "derived": [], "conflicts": []}
        refresh_view(state)
        return state

    def said(gap: float, rounds: int, open_: bool, switched: bool, one_carry: bool) -> dict[str, Any]:
        """The real game's planning page with its target's lead (and commit) set so that the line about it takes one
        form, on a target and a first alternative that are what the line says: around one main carry, the panel's own
        suggestion and its first alternative (the same carry: ``one_carry_game``); around two, the Blitz comp that is
        something of my board is sunk in (``pins["said"]``) and its first alternative (another carry), unpinned. What the
        line names of their units is the panel's (``lead.versus``), the comp it came from its last alternative."""
        from cloudpeak.config import DEFAULTS

        if one_carry:
            state = make(one_carry_game(), trackers["none"], [], fresh=True)
        else:
            state = make(alive, trackers["none"], [pins["said"]])
        state["plan"] = []
        t = state.get("target") or {}
        t.update(pinned=False, lock=None)
        alts = [a for a in t.get("alternatives") or [] if isinstance(a, dict)]
        if not alts:
            return state
        first = alts[0]
        lead = dict(t.get("lead") or {})
        margin = lead.get("margin") or DEFAULTS["target"]["switch_margin"]
        lead.update(state="challenged" if -gap >= margin else "kept" if gap < 0 else "leading", gap=gap, narrow=abs(gap) < margin,
                    margin=margin, rounds=DEFAULTS["target"]["switch_rounds"], frozen=False, heirs=[first["key"]] if rounds else [],
                    challenger={"key": first["key"], "name": first["name"], "gap": -gap, "rounds": rounds} if gap < 0 else None,
                    changed={"from": alts[-1]["name"], "why": "beaten", "kind": "direction"} if switched else None)
        t["lead"] = lead
        if open_:
            t["commit"] = {"held": False, "by": None, "on_board": 2, "of": len(t.get("units") or []) or 8}
        refresh_view(state)
        return state

    def holders(state: dict[str, Any]) -> dict[str, Any]:
        """The armory's options: the three with the longest names, each with the card's unit with the longest name as its
        holder (as the panel gives an item it finds one for), the first one picked."""
        a = (state.get("items") or {}).get("armory") or {}
        units = (state.get("compcard") or {}).get("units") or []
        unit = max(units, key=lambda u: len(u.get("name") or ""), default=None)
        longest = sorted(setdata.armory_items, key=lambda i: -len(i.name()))[:3]
        a["options"] = [dict((a.get("options") or [{}])[0], id=i.id, name=i.name(), best={"unit": unit["id"], "name": unit["name"]} if unit else None)
                        for i in longest]
        a["pick"] = longest[0].id if longest else None
        refresh_view(state)
        return state

    def build(name: str) -> dict[str, Any]:
        if name in GIVE:
            return unread(holders(build(GIVE[name][0])), GIVE[name][1])
        if name in UNREAD:
            return unread(build(UNREAD[name][0]), UNREAD[name][1])
        if name in SAID:
            return said(*SAID[name])
        if name == "nogame":
            return make(None, trackers["none"], [])
        if name == "nogame_pins":
            return make(None, trackers["none"], [pins["placed"], pins["eight"], GONE])
        if name == "carousel":
            return make(alive, trackers["none"], [], screens={"carousel": True})
        if name == "offer_open":
            return make(alive, trackers["open"], [])
        if name == "offer_reroll":
            return make(alive, trackers["reroll"], [])
        if name == "armory":
            return make(alive, trackers["none"], [pins["placed"]], vision={"armory": armory}, screens={"armory": True})
        if name == "planning_blitz":
            return make(alive, trackers["none"], [pins["placed"]], vision={"bench": bench_two})
        if name == "planning_tank":  # the target's main tank built by his statistics, the guide's build under it (tanks.py)
            return make(alive, trackers["none"], ["lock:" + pins["tank"]], vision={"bench": bench_two})
        if name == "planning_meta":
            return make(alive, trackers["none"], [])
        if name in ("collab_pick", "collab", "collab_jazz"):
            nos = [g["no"] for g in (collab_groups or {}).get("groups") or []]
            no = COLLAB_GROUP if COLLAB_GROUP in nos else (nos or [None])[0]
            c = Choice()
            if no is not None:
                g = next(g for g in collab_groups["groups"] if g["no"] == no)
                c.act({"units": [g["units"][3 if len(g["units"]) > 3 else 0]]} if name == "collab_pick" else {"group": no}, collab_groups)
            return make(alive, trackers["none"], [pins["placed"]], vision={"bench": bench_craft if name == "collab_jazz" else bench_two},
                        collab=c.view(collab_groups))
        if name == "picked":
            return make(alive, trackers["none"], [], vision={"bench": bench_two}, picks=[{"id": a} for a in PICKED])
        if name == "picked_offer":
            return make(alive, trackers["open"], [], picks=[{"id": PICKED[0]}])
        if name == "combat":
            m = copy.deepcopy(alive)
            m["phase"] = "Combat"
            return make(m, trackers["none"], [pins["placed"]])
        if name == "out":
            return make(dead, trackers["none"], [])
        if name == "stale":
            return make(alive, trackers["none"], [pins["placed"]], capture={"window": True, "visible": False, "black": False})
        if name == "stress":
            return stress(make(long_players(alive), trackers["none"], ["lock:" + pins["eight"]], vision={"bench": bench_craft}))
        if name == "stress_offer":
            return long_offer(make(long_players(alive), trackers["open"], ["lock:" + pins["eight"]], vision={"bench": bench_craft}))
        raise KeyError(name)

    ctx = {"cfg": cfg, "set_key": set_key, "setdata": setdata, "cache": cache, "bundle": bundle, "blitz": blitz, "pins": pins}
    return ctx, build


if __name__ == "__main__":  # a summary of each state: python tests/ui/fit_states.py
    c, b = load()
    print("pins", c["pins"])
    for n in NAMES:
        s = b(n)
        v = s.get("view") or {}
        cc = s.get("compcard") or {}
        print(n, v.get("phase"), (s.get("target") or {}).get("key"), cc.get("name"), len(cc.get("units") or []),
              "craft" if v.get("craft") else "", (v.get("fast9") or {}).get("verdict"), len((s.get("offer") or {}).get("options") or []))

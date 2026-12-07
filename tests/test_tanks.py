"""A comp's main tank built by his own statistics (tanks.py; Ray 2026-12-07 on 天才 · 玛尔扎哈 · 艾克: 他是这个阵容里唯一的
主坦，肯定是优先带他胜率最高的那几件装备啊; 别的阵容也一样): which units are main tanks, which build they get (the best of
their three-item builds over all their boards with TANK_MIN_GAMES of them, the guide's own competing; else their three best
single items), and that the card, the comp's holders (item_carriers), the strip's best-in-slot (_Ctx.bis) and the utility
fills all read that one build. Synthetic set data and tables (the numbers echo 艾克's on 2026-12-07); the comps' main carry
deals physical damage, so the comp's effect rules (items.effect_reason, tests/test_effect_rules.py) leave his builds whole."""

from __future__ import annotations

import copy

from cloudpeak import comps, tanks
from cloudpeak.blitz import link_metatft
from cloudpeak.compcard import comp_card
from cloudpeak.comps import Lookup, candidates
from cloudpeak.items import _Ctx, utility_builds
from cloudpeak.models import Champion, Item, SetData
from cloudpeak.pages import row_stats

TANK = [comps.TANK_ITEM_TAG]
C1, C2 = "C_Belt", "C_Vest"
CROWN, EVEN, SUN, GARG, STEAD = "T_Crown", "DA_Evenshroud", "DA_SunfireCape", "T_Gargoyle", "T_Steadfast"  # 冕卫 薄暮 日炎 石像鬼 振奋
IE, GB = "D_IE", "D_GB"
EMB, RAD = "E_Emblem", "T_Crown_Radiant"


def setdata():
    def item(i, zh, kind="completed", tags=()):
        return Item(id=i, names={"zh_cn": zh}, kind=kind, composition=[C1, C2] if kind == "completed" else [], tags=list(tags))

    def champ(i, zh, role):
        return Champion(id=i, names={"zh_cn": zh}, cost=3, role=role)

    return SetData(
        set_key="19",
        champions=[champ("TK", "艾克", "DA_Role_MagicTank"), champ("T2", "布隆", "DA_Role_ADTank"), champ("CA", "烬", "DA_Role_AttackSpecialist_Ammo"),
                   champ("OT", "雷克顿", "DA_Role_ADTank"), champ("NB", "无装坦", "DA_Role_ADTank"), champ("AM", "阿木木", "DA_Role_MagicTank")],
        traits=[],
        items=[item(C1, "腰带", "component"), item(C2, "锁子甲", "component"),
               item(CROWN, "冕卫", tags=TANK), item(EVEN, "薄暮法袍", tags=TANK), item(SUN, "日炎斗篷", tags=TANK),
               item(GARG, "石像鬼石板甲", tags=TANK), item(STEAD, "振奋盔甲", tags=TANK), item(IE, "无尽之刃"), item(GB, "枪刃"),
               item(EMB, "纹章", "emblem"), item(RAD, "光明冕卫", "radiant", TANK)],
    )


def s(games, avg, top4=None, win=None):
    return {"games": games, "avg_place": avg, "top4": top4, "win": win}


def key(*items):
    return "|".join(sorted(items))


def table():
    return {
        "source": "metatft", "set_key": "19", "updated": 1, "items": {},
        "units": {"TK": s(60000, 4.47), "T2": s(30000, 4.6), "AM": s(20000, 4.3)},
        "unit_items": {
            "TK": {CROWN: s(40000, 4.04), EVEN: s(9000, 3.95), SUN: s(6000, 4.2), GARG: s(30000, 4.3), STEAD: s(28000, 4.25)},
            "T2": {GARG: s(2000, 3.8), STEAD: s(1500, 3.9), SUN: s(900, 4.0), CROWN: s(400, 3.0),  # 400 boards: too few
                   IE: s(600, 4.8)},
        },
        "unit_builds": {
            "TK": {"games": 40000, "avg_place": 4.0, "builds": {
                key(CROWN, GARG, STEAD): s(27426, 3.92, 0.55, 0.12),  # the guide's
                key(CROWN, EVEN, SUN): s(3577, 2.96, 0.71, 0.20),  # his best
                key(EVEN, SUN, GARG): s(TANK_MIN - 1, 1.5),  # far better, too few boards
                key(RAD, CROWN, EVEN): s(800, 2.0),  # a radiant item: not a build the comp makes
            }},
            "T2": {"games": 1200, "avg_place": 4.4, "builds": {key(GARG, STEAD, SUN): s(300, 3.5)}},  # none with enough boards
            "AM": {"games": 30000, "avg_place": 4.1, "builds": {
                key(EMB, GARG, STEAD): s(9716, 3.05),  # the guide's, an emblem in it: it competes, and wins
                key(EVEN, SUN, GARG): s(1000, 3.3)}},
        },
    }


TANK_MIN = tanks.TANK_MIN_GAMES


def bunit(uid, items, avg_items):
    return {"id": uid, "star_level": 2, "items": list(items), "core": True, "avg_items": avg_items}


def blitz():
    return {"source": "blitz", "fetched_at": 1.0, "query": {"patch": "16.24"}, "comps": [
        {"id": "c1", "name_ids": ["CA"], "carry_units": ["CA", "OT"],
         "units": [bunit("CA", [IE, GB, IE], 2.9), bunit("TK", [CROWN, GARG, STEAD], 2.72), bunit("T2", [GARG, STEAD, SUN], 2.0),
                   bunit("OT", [IE, GB], 2.5), bunit("NB", [], 1.61)],
         "items_stats": [], "stats": {"avg_placement": 4.2, "nb_games": 5000}},
        {"id": "c2", "name_ids": ["AM"], "carry_units": ["CA"],
         "units": [bunit("CA", [IE, GB, IE], 2.9), bunit("AM", [EMB, GARG, STEAD], 2.5)],
         "items_stats": [], "stats": {"avg_placement": 4.4, "nb_games": 3000}}]}


def bundle():
    return {"source": "metatft", "comps": [
        {"id": "m1", "units": ["CA", "TK", "T2"], "games": 5000, "avg_place": 4.1, "name_parts": ["CA"],
         "builds": [{"unit": "CA", "items": [IE, GB, IE], "games": 900, "avg_place": 3.9},
                    {"unit": "TK", "items": [CROWN, GARG, STEAD], "games": 800, "avg_place": 3.9},
                    {"unit": "TK", "items": [GARG, STEAD, SUN], "games": 300, "avg_place": 4.1}]}],
        "unit_items": table()}


def loaded():
    sd, b, bz = setdata(), bundle(), blitz()
    link_metatft(bz["comps"], b["comps"])
    tanks.apply(b, bz, sd)
    return sd, b, bz


def units(bz, cid):
    return {u["id"]: u for u in next(c for c in bz["comps"] if c["id"] == cid)["units"]}


def test_the_main_tanks_are_the_tank_role_units_the_comp_builds_as_tanks_the_most_items_first():
    sd = setdata()
    c1 = blitz()["comps"][0]
    got = tanks.main_tanks([(u["id"], u["items"], u["avg_items"]) for u in c1["units"]], sd)
    # 雷克顿 (a tank by role) built with damage items is a carry; a tank given no items is not one; a caster never
    assert got == ["TK", "T2"]
    assert tanks.is_tank_build([CROWN, GARG, IE], Lookup(sd)) and not tanks.is_tank_build([CROWN, IE, GB], Lookup(sd))
    assert tanks.TANK_MIN_GAMES == 500 and "500" in tanks.RULE_TANK and "所有阵容" in tanks.RULE_TANK


def test_his_build_is_the_best_of_his_builds_with_enough_boards_by_the_units_page_rule():
    sd = setdata()
    tb = tanks.tank_build("TK", table(), sd, guide=[CROWN, GARG, STEAD])
    assert tb["source"] == "build" and sorted(tb["items"]) == sorted([CROWN, EVEN, SUN])
    want = row_stats(3577, 2.96, 40000, 4.0, pick=3577 / 40000, top4=0.71, win=0.20)
    assert (tb["avg"], tb["games"], tb["diff"], tb["letter"]) == (want["avg"], 3577, want["diff"], want["letter"])
    assert not any(k.startswith("_") for k in tb)
    # without that build: the guide's (the rare 1.5 and the radiant 2.0 never)
    t = table()
    del t["unit_builds"]["TK"]["builds"][key(CROWN, EVEN, SUN)]
    assert sorted(tanks.tank_build("TK", t, sd, guide=[CROWN, GARG, STEAD])["items"]) == sorted([CROWN, GARG, STEAD])
    # the guide's own build competes whatever its items: 阿木木's emblem build stays, in the guide's order
    am = tanks.tank_build("AM", table(), sd, guide=[EMB, GARG, STEAD])
    assert am["items"] == [EMB, GARG, STEAD] and am["games"] == 9716
    assert sorted(tanks.tank_build("AM", table(), sd)["items"]) == sorted([EVEN, SUN, GARG])  # not a candidate unless his guide's


def test_without_a_build_of_enough_boards_his_three_best_single_items():
    sd = setdata()
    tb = tanks.tank_build("T2", table(), sd, guide=[GARG, STEAD, SUN])
    assert tb["source"] == "items" and tb["items"] == [GARG, STEAD, SUN]  # 冕卫 (400 boards) never; 无尽 places worse than him
    assert [r["item"] for r in tb["rows"]] == tb["items"] and tb["rows"][0]["games"] == 2000
    assert tanks.tank_build("TK", None, sd) is None and tanks.tank_build("NB", table(), sd) is None


def test_applied_at_the_load_the_comps_hold_his_build_and_keep_the_guides_and_again_is_the_same():
    sd, b, bz = loaded()
    tk, t2, am = units(bz, "c1")["TK"], units(bz, "c1")["T2"], units(bz, "c2")["AM"]
    assert sorted(tk["items"]) == sorted([CROWN, EVEN, SUN]) and tk["items_blitz"] == [CROWN, GARG, STEAD]
    note = tk["tank"]
    assert note["rank"] == 0 and not note["same"] and note["was"]["avg"] == 3.92 and note["was"]["games"] == 27426
    assert note["was"]["source"] == "blitz" and note["build"]["avg"] == 2.96 and note["rule"] == tanks.RULE_TANK
    # the second: his three best single items, but 日炎斗篷 (重伤) is on 艾克's build already and the effect does not stack
    # (items.effect_reason): the next one takes its place, the reason kept for the card
    assert t2["tank"]["rank"] == 1 and t2["tank"]["build"]["source"] == "items" and not t2["tank"]["same"]
    assert t2["items"] == [GARG, STEAD, IE] and t2["items_blitz"] == [GARG, STEAD, SUN]
    assert [(r["item"], r["why"]) for r in t2["dropped"]] == [(SUN, "item")] and "艾克已带日炎斗篷" in t2["dropped"][0]["text"]
    assert am["tank"]["same"] and am["items"] == [EMB, GARG, STEAD] and "items_blitz" not in am
    assert "tank" not in units(bz, "c1")["OT"] and "tank" not in units(bz, "c1")["CA"]
    # MetaTFT's comp: his most played build replaced by it (that build's comp average dropped), his other builds gone
    m1 = b["comps"][0]
    tkb = [bd for bd in m1["builds"] if bd["unit"] == "TK"]
    assert len(tkb) == 1 and sorted(tkb[0]["items"]) == sorted([CROWN, EVEN, SUN]) and tkb[0]["games"] == 800 and tkb[0]["avg_place"] is None
    assert tkb[0]["tank"]["was"]["source"] == "metatft" and len(m1["builds_metatft"]) == 3
    # again (another bundle: the next sync) from the guide's builds: the same; without a table: the guide's back
    before = copy.deepcopy((b, bz))
    tanks.apply(b, bz, sd)
    assert (b, bz) == before
    tanks.apply({"comps": b["comps"]}, bz, sd)
    assert units(bz, "c1")["TK"]["items"] == [CROWN, GARG, STEAD] and "tank" not in units(bz, "c1")["TK"]
    assert [bd["items"] for bd in b["comps"][0]["builds"]] == [[IE, GB, IE], [CROWN, GARG, STEAD], [GARG, STEAD, SUN]]


def test_the_card_the_holders_and_the_strip_read_one_build():
    sd, b, bz = loaded()
    card = comp_card("blitz:c1", sd, blitz=bz, metatft=b)
    # the main tanks show in the builds column though the guide does not list them as carries: damage carries first
    assert [c["id"] for c in card["carries"]] == ["CA", "OT", "TK", "T2"]
    tk = card["carries"][2]
    assert [i["id"] for i in tk["items"]] == units(bz, "c1")["TK"]["items"]
    t = tk["tank"]
    assert (t["rank"], t["same"], t["source"], t["scope"], t["min_games"]) == (0, False, "build", "all", TANK_MIN)
    assert (t["build"]["avg"], t["build"]["games"], t["was"]["avg"], t["was"]["games"]) == (2.96, 3577, 3.92, 27426)
    assert [i["name"] for i in t["was"]["items"]] == ["冕卫", "石像鬼石板甲", "振奋盔甲"] and "所有阵容" in t["rule"]
    assert "tank" not in card["carries"][0]
    assert [i["id"] for i in next(u for u in card["units"] if u["id"] == "TK")["items"]] == [i["id"] for i in tk["items"]]
    # the comp as the game reads it: his one build (the linked MetaTFT comp's builds of him add nothing), the holders'
    c = next(c for c in candidates(b, bz, sd) if c["key"] == "blitz:c1")
    assert c["main_tanks"] == ["TK", "T2"] and c["builds"]["TK"] == [units(bz, "c1")["TK"]["items"]]
    holder = next(h for h in comps.item_carriers(c, {}, sd) if h["id"] == "TK")
    assert holder["build"] == units(bz, "c1")["TK"]["items"] and holder["core"] == sorted([CROWN, EVEN, SUN])
    assert _Ctx(None, sd, b, bz, "c1").bis("TK") == (units(bz, "c1")["TK"]["items"], "blitz")
    # MetaTFT's card of the comp: the same build and note
    mc = comp_card("metatft:m1", sd, blitz=bz, metatft=b)
    mtk = next(x for x in mc["carries"] if x["id"] == "TK")
    assert sorted(i["id"] for i in mtk["items"]) == sorted([CROWN, EVEN, SUN]) and mtk["tank"]["build"]["games"] == 3577
    m = next(c for c in candidates(b, {"comps": []}, sd) if c["key"] == "metatft:m1")
    assert m["main_tanks"] == ["TK"]


def test_a_utility_fill_never_takes_a_main_tanks_item():
    """The comp lacks 护甲击碎 (sunder): before, the fill went to the tank (薄暮法袍, the frontline aura, in place of one of
    his items); his build is his statistics' now (one without a sunder item here): a side carry takes it (最后的轻语 on a
    free slot)."""
    sd = setdata()
    sd.items += [Item(id="DA_LastWhisper", names={"zh_cn": "最后的轻语"}, kind="completed", composition=[C1, C2])]
    bz = {"source": "blitz", "fetched_at": 1.0, "query": {}, "comps": [
        {"id": "c3", "name_ids": ["CA"], "carry_units": ["CA", "OT"],
         "units": [bunit("CA", [IE, GB, IE], 2.9), bunit("OT", [GB], 1.0), bunit("TK", [CROWN, GARG, STEAD], 2.72)],
         "items_stats": [], "stats": {"avg_placement": 4.2, "nb_games": 5000}}]}

    def fills(bz):
        c = next(c for c in candidates(None, bz, sd) if c["key"] == "blitz:c3")
        return [(f["unit"], f["item"], f["replaces"]) for f in utility_builds(c, sd, None, bz)[0] if f["group"] == "sunder"]

    (who, item, replaces), = fills(bz)  # the guide's tank: the earlier rule, one of his items out
    assert (who, item) == ("TK", EVEN) and replaces in (CROWN, GARG, STEAD)
    t = table()
    builds = t["unit_builds"]["TK"]["builds"]
    builds[key(CROWN, SUN, GARG)] = builds.pop(key(CROWN, EVEN, SUN))
    tanks.apply({"unit_items": t}, bz, sd)
    assert sorted(units(bz, "c3")["TK"]["items"]) == sorted([CROWN, SUN, GARG])
    assert fills(bz) == [("OT", "DA_LastWhisper", None)]

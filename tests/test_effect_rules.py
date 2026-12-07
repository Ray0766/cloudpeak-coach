"""The comp's effect rules (items.effect_reason, tanks.fit_comp; Ray 2026-12-07 on 天才 · 玛尔扎哈 · 艾克: 很显然这个蚂蚱是
自带减魔抗的，这个阵容不需要出减法抗装备；而且主C是法伤，主T为什么要带薄暮): a utility item is left out of a build when its
resistance shred does not meet the comp's damage, when a unit's ability or another build of the comp applies its effect
already (they do not stack), or when the unit is the main carry (the owner's UTILITY_OFF_MAIN of 2026-11-30, the same rule
set), a 护甲击碎 item but (UTILITY_ON_MAIN, Ray 2026-12-07 「按建议定」: a physical main carry keeps 最后的轻语, a magic one
drops it by the damage rule); the main tank's build is picked by the statistics after the filter, another unit's build is refilled from his
statistics; the card says why per item, and the holders, the next items and the components' plan follow the same rules.
Synthetic set data and tables (the numbers echo 艾克's and 拉露恩's on 2026-12-07)."""

from __future__ import annotations

import copy

from cloudpeak import comps, tanks
from cloudpeak.compcard import comp_card
from cloudpeak.comps import Lookup, candidates, hand_context
from cloudpeak.items import (RULE_EFFECTS, _Ctx, component_plan, effect_reason, effect_rules, group_ok, next_items,
                             unit_damage, utility_builds)
from cloudpeak.models import Champion, Item, SetData

TANK = [comps.TANK_ITEM_TAG]
SW, BO, RO, TE, VE, CL, BE, GL = "C_Sword", "C_Bow", "C_Rod", "C_Tear", "C_Vest", "C_Cloak", "C_Belt", "C_Glove"
CROWN, GARG, STEAD, THORN = "T_Crown", "T_Gargoyle", "T_Steadfast", "T_Thorn"  # 冕卫 石像鬼 振奋 棘刺
EVEN, SUN, VOID, MOR, LW = "DA_Evenshroud", "DA_SunfireCape", "DA_VoidStaff", "DA_Morellonomicon", "DA_LastWhisper"
SPEAR, GUN, IE, GB = "D_Spear", "D_Gunblade", "D_IE", "D_GB"


def setdata():
    def comp_(i, zh):
        return Item(id=i, names={"zh_cn": zh}, kind="component")

    def item(i, zh, parts, tags=()):
        return Item(id=i, names={"zh_cn": zh}, kind="completed", composition=list(parts), tags=list(tags))

    def champ(i, zh, role, text):
        return Champion(id=i, names={"zh_cn": zh}, cost=3, role=role, ability_desc={"zh_cn": text} if text else {})

    return SetData(
        set_key="19",
        champions=[champ("MZ", "玛尔扎哈", "DA_Role_MagicCaster", "对目标发射一道光束，造成魔法伤害。对1格范围内的敌人施加持续4秒的30%魔抗击碎"),
                   champ("AL", "拉露恩", "DA_Role_MagicCaster", "造成魔法伤害"),
                   champ("EK", "艾克", "DA_Role_MagicTank", "造成魔法伤害并获得护盾"),
                   champ("JH", "烬", "DA_Role_AttackSpecialist_Ammo", "造成物理伤害"),
                   champ("GN", "纳尔", "DA_Role_HybridSpecialist_Ammo", "投掷回旋镖，造成物理伤害"),
                   champ("XX", "混合坦", "DA_Role_HybridTank", "")],
        traits=[],
        items=[comp_(c, c[2:]) for c in (SW, BO, RO, TE, VE, CL, BE, GL)] + [
            item(CROWN, "冕卫", (CL, BE), TANK), item(GARG, "石像鬼石板甲", (VE, CL), TANK), item(STEAD, "振奋盔甲", (VE, BE), TANK),
            item(THORN, "棘刺背心", (VE, VE), TANK), item(EVEN, "薄暮法袍", (BE, BE), TANK), item(SUN, "日炎斗篷", (CL, TE), TANK),
            item(VOID, "虚空之杖", (RO, TE)), item(MOR, "莫雷洛秘典", (RO, BE)), item(SPEAR, "朔极之矛", (SW, TE)),
            item(GUN, "海克斯科技枪刃", (SW, RO)), item(IE, "无尽之刃", (SW, GL)), item(GB, "鬼索的狂暴之刃", (SW, BO)),
            item(LW, "最后的轻语", (BO, GL))],
    )


def s(games, avg):
    return {"games": games, "avg_place": avg}


def key(*items):
    return "|".join(sorted(items))


def table():
    return {
        "source": "metatft", "set_key": "19", "updated": 1, "items": {},
        "units": {"EK": s(60000, 4.47), "AL": s(40000, 4.3), "JH": s(50000, 4.4), "MZ": s(30000, 4.2)},
        "unit_items": {
            "EK": {CROWN: s(40000, 4.04), EVEN: s(9000, 3.95), SUN: s(6000, 4.2), GARG: s(30000, 4.3), STEAD: s(28000, 4.25), THORN: s(5000, 4.1)},
            "AL": {MOR: s(20000, 4.1), SPEAR: s(15000, 4.0), VOID: s(10000, 3.9), GUN: s(8000, 4.0)},
            "JH": {IE: s(30000, 4.2), GB: s(20000, 4.2), LW: s(25000, 4.0), SPEAR: s(3000, 4.1)},
        },
        "unit_builds": {
            "EK": {"games": 40000, "avg_place": 4.0, "builds": {
                key(CROWN, EVEN, SUN): s(3577, 2.96),  # his best of all: 薄暮 (护甲击碎) and 日炎 (重伤)
                key(CROWN, GARG, STEAD): s(27426, 3.92),  # the guide's
                key(THORN, CROWN, GARG): s(864, 3.64),  # the best the rules leave whole in the magic comp
                key(CROWN, SUN, GARG): s(2000, 3.3)}},  # 日炎: 拉露恩's 莫雷洛 has 重伤 there
            "AL": {"games": 30000, "avg_place": 4.2, "builds": {
                key(MOR, SPEAR, VOID): s(6000, 3.6),  # the guide's
                key(GUN, MOR, SPEAR): s(5032, 3.39),  # the best holding the two the rules leave
                key(MOR, SPEAR, IE): s(400, 2.5),  # too few boards
                key(GUN, SPEAR, VOID): s(4000, 3.0)}},  # 虚空之杖 again
            "JH": {"games": 40000, "avg_place": 4.3, "builds": {
                key(IE, GB, LW): s(9000, 3.4), key(IE, GB, SPEAR): s(800, 3.6), key(IE, GB, EVEN): s(900, 3.0)}},
        },
    }


def bunit(uid, items, avg_items):
    return {"id": uid, "star_level": 2, "items": list(items), "core": True, "avg_items": avg_items}


def blitz():
    return {"source": "blitz", "fetched_at": 1.0, "query": {"patch": "16.24"}, "comps": [
        {"id": "c1", "name_ids": ["MZ", "EK"], "carry_units": ["MZ", "AL"], "metatft": {"id": "m1"},
         "units": [bunit("MZ", [GUN, IE, SPEAR], 2.9), bunit("AL", [MOR, SPEAR, VOID], 2.8), bunit("EK", [CROWN, GARG, STEAD], 2.72)],
         "items_stats": [], "stats": {"avg_placement": 4.2, "nb_games": 5000}},
        {"id": "c2", "name_ids": ["JH"], "carry_units": ["JH", "GN"],
         "units": [bunit("JH", [IE, GB, LW], 2.9), bunit("GN", [GB, IE], 2.0), bunit("EK", [CROWN, GARG, STEAD], 2.5)],
         "items_stats": [], "stats": {"avg_placement": 4.3, "nb_games": 3000}}]}


def bundle():
    return {"source": "metatft", "comps": [
        {"id": "m1", "units": ["MZ", "AL", "EK"], "games": 5000, "avg_place": 4.1, "name_parts": ["MZ"],
         "builds": [{"unit": "MZ", "items": [GUN, IE, SPEAR], "games": 900, "avg_place": 3.9},
                    {"unit": "AL", "items": [MOR, VOID, GUN], "games": 700, "avg_place": 3.8},
                    {"unit": "AL", "items": [MOR, SPEAR, GUN], "games": 300, "avg_place": 4.0},
                    {"unit": "EK", "items": [CROWN, GARG, STEAD], "games": 800, "avg_place": 3.9}]}],
        "unit_items": table()}


def loaded():
    sd, b, bz = setdata(), bundle(), blitz()
    tanks.apply(b, bz, sd)
    return sd, b, bz


def units(bz, cid):
    return {u["id"]: u for u in next(c for c in bz["comps"] if c["id"] == cid)["units"]}


def whys(u):
    return [(r["item"], r["why"]) for r in u.get("dropped") or []]


def test_a_units_damage_is_its_roles_else_its_abilitys():
    sd = setdata()
    assert [unit_damage(u, sd) for u in ("MZ", "EK", "JH", "GN", "XX", "nobody")] == ["magic", "magic", "physical", "physical", None, None]
    assert unit_damage("MZ", Lookup(sd)) == "magic"


def test_the_rules_say_why_an_item_is_left_out():
    sd = setdata()
    lk = Lookup(sd)
    rules = effect_rules(["MZ", "AL", "EK"], "MZ", sd)
    assert (rules["main"], rules["damage"], rules["damage_name"], rules["abilities"]) == ("MZ", "magic", "魔法伤害", {"shred": ["MZ", "30%"]})
    assert rules["rule"] == RULE_EFFECTS and "效果不叠加" in RULE_EFFECTS and "装不给主C" in RULE_EFFECTS and "物理主C 照常带" in RULE_EFFECTS
    taken = {"wound": ("AL", MOR)}
    got = {(i, u): effect_reason(i, u, rules, lk, taken) for i, u in ((LW, "MZ"), (EVEN, "EK"), (VOID, "AL"), (SUN, "EK"), (MOR, "AL"), (IE, "EK"))}
    # the magic main carry's 最后的轻语: out by the damage rule (护甲击碎 is no main-carry rule any more)
    assert got[(LW, "MZ")]["why"] == "damage" and got[(LW, "MZ")]["text"] == "最后的轻语：护甲击碎只对物理伤害有用，本阵容主C打魔法伤害"
    assert got[(EVEN, "EK")]["why"] == "damage" and got[(EVEN, "EK")]["text"] == "薄暮法袍：护甲击碎只对物理伤害有用，本阵容主C打魔法伤害"
    assert got[(VOID, "AL")]["why"] == "ability" and got[(VOID, "AL")]["text"] == "虚空之杖：玛尔扎哈的技能已有 30% 魔抗击碎，效果不叠加"
    assert got[(SUN, "EK")]["why"] == "item" and got[(SUN, "EK")]["text"] == "日炎斗篷：拉露恩已带莫雷洛秘典（重伤），效果不叠加"
    assert got[(MOR, "AL")] is None and got[(IE, "EK")] is None  # the same item on the same unit is no second source
    assert not group_ok("sunder", rules) and group_ok("shred", rules) and group_ok("wound", rules)
    phys = effect_rules(["JH", "GN"], "JH", sd)
    assert phys["damage"] == "physical" and group_ok("sunder", phys) and not group_ok("shred", phys)
    assert effect_reason(EVEN, "GN", phys, lk) is None and effect_reason(VOID, "GN", phys, lk)["why"] == "damage"
    # the physical main carry: 最后的轻语 stays (UTILITY_ON_MAIN); 重伤 and 魔抗击碎 stay off him
    assert effect_reason(LW, "JH", phys, lk) is None
    assert effect_reason(MOR, "JH", phys, lk)["text"] == "莫雷洛秘典：重伤装不给主C" and effect_reason(VOID, "JH", phys, lk)["why"] == "main"
    assert effect_reason(EVEN, "EK", None, lk) is None  # no rules (no comp): nothing is left out


def test_at_the_load_the_main_tank_and_the_side_carry_lose_what_the_rules_leave_out_and_get_their_best_without_it():
    sd, b, bz = loaded()
    c1 = units(bz, "c1")
    ek, al, mz = c1["EK"], c1["AL"], c1["MZ"]
    # 艾克, the magic comp's main tank: 薄暮 (护甲击碎, physical damage only) and 日炎 (拉露恩's 莫雷洛 has 重伤) out of his
    # best; the best of his builds left whole (棘刺 / 冕卫 / 石像鬼 3.64, 864 boards, above the guide's 3.92)
    assert sorted(ek["items"]) == sorted([THORN, CROWN, GARG]) and ek["items_blitz"] == [CROWN, GARG, STEAD]
    assert whys(ek) == [(EVEN, "damage"), (SUN, "item")]
    assert (ek["tank"]["build"]["avg"], ek["tank"]["build"]["games"], ek["tank"]["same"]) == (3.64, 864, False)
    # 拉露恩: 虚空之杖 out (玛尔扎哈's ability applies 30% 魔抗击碎), her best build holding the other two in its place
    assert al["items"] == [MOR, SPEAR, GUN] and al["items_blitz"] == [MOR, SPEAR, VOID] and whys(al) == [(VOID, "ability")]
    assert (al["refit"]["source"], al["refit"]["avg"], al["refit"]["games"]) == ("build", 3.39, 5032)
    assert mz["items"] == [GUN, IE, SPEAR] and "dropped" not in mz and "items_blitz" not in mz
    e = next(c for c in bz["comps"] if c["id"] == "c1")["effects"]
    assert (e["main"], e["damage"], e["taken"]) == ("MZ", "magic", {"wound": ["AL", MOR]})
    # the physical comp: 烬 is its main carry and keeps his 最后的轻语 (a 护甲击碎 item: UTILITY_ON_MAIN); 艾克 there
    # loses 薄暮 out of his best (烬's 轻语 is the comp's 护甲击碎, they do not stack), the best left whole in its place
    c2 = units(bz, "c2")
    assert c2["JH"]["items"] == [IE, GB, LW] and "dropped" not in c2["JH"] and "items_blitz" not in c2["JH"]
    assert sorted(c2["EK"]["items"]) == sorted([CROWN, SUN, GARG]) and whys(c2["EK"]) == [(EVEN, "item")]
    assert c2["EK"]["dropped"][0]["text"] == "薄暮法袍：烬已带最后的轻语（护甲击碎），效果不叠加"
    assert (c2["EK"]["tank"]["build"]["avg"], c2["EK"]["tank"]["build"]["games"]) == (3.3, 2000)
    assert next(c for c in bz["comps"] if c["id"] == "c2")["effects"]["taken"]["sunder"] == ["JH", LW]
    # MetaTFT's comp: 拉露恩's most played build refilled (its comp average dropped: not that build's), the other kept
    al_builds = [bd for bd in b["comps"][0]["builds"] if bd["unit"] == "AL"]
    assert [bd["items"] for bd in al_builds] == [[MOR, GUN, SPEAR], [MOR, SPEAR, GUN]] and al_builds[0]["avg_place"] is None
    assert whys(al_builds[0]) == [(VOID, "ability")] and b["comps"][0]["effects"]["damage"] == "magic"
    # again: the same; without the table the rules still apply, the build stays short
    before = copy.deepcopy((b, bz))
    tanks.apply(b, bz, sd)
    assert (b, bz) == before
    tanks.apply({"comps": b["comps"]}, bz, sd)
    assert units(bz, "c1")["AL"]["items"] == [MOR, SPEAR] and units(bz, "c1")["EK"]["items"] == [CROWN, GARG, STEAD]
    assert units(bz, "c2")["JH"]["items"] == [IE, GB, LW]


def test_the_card_the_holders_the_fills_the_next_items_and_the_components_follow_the_rules():
    sd, b, bz = loaded()
    lk = Lookup(sd)
    card = comp_card("blitz:c1", sd, blitz=bz, metatft=b)
    by = {c["id"]: c for c in card["carries"]}
    assert [d["text"] for d in by["EK"]["dropped"]] == ["薄暮法袍：护甲击碎只对物理伤害有用，本阵容主C打魔法伤害",
                                                       "日炎斗篷：拉露恩已带莫雷洛秘典（重伤），效果不叠加"]
    assert [d["text"] for d in by["AL"]["dropped"]] == ["虚空之杖：玛尔扎哈的技能已有 30% 魔抗击碎，效果不叠加"]
    assert by["AL"]["refit"]["avg"] == 3.39 and by["AL"]["dropped_rule"] == RULE_EFFECTS and "dropped" not in by["MZ"]
    # the other items it is shown with: none the rules leave out (MetaTFT's table has 虚空之杖 on her, 薄暮 / 日炎 on him)
    assert VOID not in [a["id"] for a in by["AL"]["alternatives"]]
    assert not {EVEN, SUN} & {a["id"] for a in by["EK"]["alternatives"]}
    # the comp as the game reads it: the linked MetaTFT builds the rules leave an item out of add nothing
    raw = bundle()["comps"][0]
    e = next(c for c in bz["comps"] if c["id"] == "c1")["effects"]
    assert comps._left_out([MOR, VOID, GUN], "AL", e, e["taken"], lk)
    built = comps._from_blitz(next(c for c in bz["comps"] if c["id"] == "c1"), raw, lk)
    assert [MOR, VOID, GUN] not in built["builds"]["AL"] and built["effects"] is e
    c = next(c for c in candidates(b, bz, sd) if c["key"] == "blitz:c1")
    assert not any(VOID in s or EVEN in s for bs in c["builds"].values() for s in bs)
    # no 护甲击碎 fill for a magic comp (before: one on a side unit); 重伤 is on 拉露恩's build, 魔抗击碎 on 玛尔扎哈's ability
    assert utility_builds(c, sd, b, bz)[0] == []
    # the next items: none the target's rules leave out (薄暮 places well on 艾克 over all his boards)
    nxt = [r["item"] for r in next_items("EK", [], _Ctx(None, sd, b, bz, "c1"), top=20)]
    assert EVEN not in nxt and SUN not in nxt and CROWN in nxt
    # the physical comp: 最后的轻语 is 烬's next item, 薄暮 not 艾克's (烬's 轻语 is the comp's 护甲击碎)
    assert EVEN not in [r["item"] for r in next_items("EK", [], _Ctx(None, sd, b, bz, "c2"), top=20)]
    assert LW in [r["item"] for r in next_items("JH", [], _Ctx(None, sd, b, bz, "c2"), top=20)]

    def made(cid, bench):
        tgt = next(c for c in candidates(b, bz, sd) if c["key"] == "blitz:" + cid)
        board = [{"id": u, "star": 2, "items": []} for u in ("MZ", "AL", "EK", "JH", "GN")]
        p = component_plan(hand_context([], bench, board, sd), sd, b, tgt, bz)
        return [(r["item"], r["unit"]) for r in p["build"] + p["use"]]

    # two Belts make 薄暮法袍: never in the magic comp (nobody takes it), nor in the physical one while 烬 wants his
    # 最后的轻语 (the comp's 护甲击碎, not the first of its kind on a side holder); a Bow and a Glove make 烬 his 轻语
    assert all(item != EVEN for item, _ in made("c1", [BE, BE]))
    assert all(item != EVEN for item, _ in made("c2", [BE, BE])) and all(item != EVEN for item, _ in made("c2", [BO, SW, BE, BE]))
    assert (LW, "JH") in made("c2", [BO, GL]) and all(item != LW for item, _ in made("c1", [BO, GL]))
    # a Rod and a Tear make 虚空之杖: 玛尔扎哈's ability applies it in the magic comp
    assert all(item != VOID for item, _ in made("c1", [RO, TE]))

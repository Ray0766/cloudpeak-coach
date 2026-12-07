"""Utility items (items.UTILITY_GROUPS) and filler units in the component plan (items.component_plan, craft_advice):
one item per missing effect, wound before the main carry, sunder and shred after it, for a side carry or a tank.

The fixtures are synthetic (made-up units and comps); the utility items carry their real Set 19 ids, which is what
the groups are keyed by, with the names the owner uses for them."""

from cloudpeak import comps
from cloudpeak.comps import candidates, hand_context
from cloudpeak.items import UTILITY_GROUPS, component_plan, craft_advice, utility_group, wound_fill
from cloudpeak.models import Champion, Item, SetData, Trait
from cloudpeak.view import craft_view

S, G, T, B, V, R, W, C = "C_Sword", "C_Glove", "C_Tear", "C_Belt", "C_Vest", "C_Rod", "C_Bow", "C_Cloak"
IE, SHOJ, JG, WARM = "I_IE", "I_Shojin", "I_JG", "I_Warmog"
RED, MORELLO, SUN = "DA_RedBuff", "DA_Morellonomicon", "DA_SunfireCape"
LW, EVEN = "DA_LastWhisper", "DA_Evenshroud"
TANK = [comps.TANK_ITEM_TAG]


def setdata():
    def item(i, zh, parts=(), tags=()):
        return Item(id=i, names={"zh_cn": zh}, kind="completed" if parts else "component", composition=list(parts), tags=list(tags))

    return SetData(
        set_key="19",
        champions=[Champion(id="M", names={"zh_cn": "主C"}, cost=4, traits=["T_A"]),
                   Champion(id="N", names={"zh_cn": "副C"}, cost=3, traits=["T_A"]),
                   Champion(id="K", names={"zh_cn": "坦克"}, cost=2, traits=["T_A"]),
                   Champion(id="Z", names={"zh_cn": "挂件"}, cost=1, traits=[])],
        traits=[Trait(id="T_A", names={"zh_cn": "甲"}, breakpoints=[2, 4], units=["M", "N", "K"])],
        items=[item(c, c[2:]) for c in (S, G, T, B, V, R, W, C, comps.SPATULA)] + [
            Item(id="T_A_Emblem", names={"zh_cn": "甲纹章"}, kind="emblem", composition=[comps.SPATULA, G], associated_traits=["T_A"]),
            item(IE, "无尽", (S, G)), item(SHOJ, "朔极", (S, T)), item(JG, "珠光", (R, G)), item(WARM, "狂徒", (B, B), TANK),
            item(RED, "红霸符", (W, W)), item(MORELLO, "鬼书", (B, R)), item(SUN, "日炎", (V, B), TANK),
            item(LW, "轻语", (W, G)), item(EVEN, "薄暮", (C, B), TANK)],
    )


def bunit(uid, items=()):
    return {"id": uid, "star_level": 2, "items": list(items), "core": True, "avg_items": 1.0}


def blitz(main_items=(IE, SHOJ, JG), side_items=(MORELLO,), tank_items=(WARM,)):
    return {"source": "blitz", "fetched_at": 1.0, "query": {"patch": "16.24"}, "comps": [{
        "id": "alpha", "slug": "alpha", "name_ids": ["T_A", "M"], "patch": "16.24", "tags": [], "carry_units": ["M", "N", "K"],
        "units": [bunit("M", main_items), bunit("N", side_items), bunit("K", tank_items)], "traits": [{"id": "T_A", "tier": 2}],
        "augments": [], "carousel_priority": [], "strategy": {"type": "fast_8"}, "win_conditions": [], "play_conditions": [],
        "items_stats": [], "units_positions": [], "stats": {"avg_placement": 4.0, "nb_games": 2000, "tags": []}, "metatft": None}]}


META = {"source": "metatft-pbe", "fetched_at": 2.0, "comps": [], "comp_augment_tiers": {}}


def target(sd, bz):
    return next(c for c in candidates(META, bz, sd) if c["key"] == "blitz:alpha")


def u(uid, items=()):
    return {"id": uid, "star": 2, "items": list(items)}


def plan(bench, board, bz=None, sd=None):
    sd = sd or setdata()
    bz = bz or blitz()
    return component_plan(hand_context([], bench, board, sd), sd, None, target(sd, bz), bz)


def made(p):
    return [(r["item"], r["unit"]) for r in p["build"] + p["use"]]


def test_the_groups_are_the_same_effect_items_of_the_set_data():
    assert {g: ids for g, (_n, ids) in UTILITY_GROUPS.items()} == {
        "wound": ("DA_RedBuff", "DA_Morellonomicon", "DA_SunfireCape"),
        "sunder": ("DA_LastWhisper", "DA_Evenshroud"),
        "shred": ("DA_VoidStaff", "DA_IonicSpark")}
    assert utility_group("DA_SunfireCape_Radiant") == "wound" and utility_group("DA_RedBuffRadiant") == "wound"
    assert utility_group("DA_InfinityEdge") is None and utility_group(None) is None


def test_with_no_wound_item_in_hand_one_is_made_first_for_a_side_carry_or_tank():
    # 腰带 + 大棒 = 鬼书, the side carry's build item; the main carry's full, nothing of the group in hand
    p = plan([B, R, S, T], [u("M", [IE, JG]), u("N"), u("K")])
    assert made(p)[:2] == [(MORELLO, "N"), (SHOJ, "M")]
    row = p["build"][0]
    assert row["priority"] == "wound" and "阵容里没有自带重伤的弈子" in row["text"]
    assert row["first_of_kind"] and row["utility"] == {"group": "wound", "name": "重伤"} and not row["main"]
    assert "先做红霸符 / 鬼书 / 日炎之一，给能大范围挂减益的副C 或副T" in row["text"]
    assert p["utility"]["wound"]["have"] == {"item": MORELLO, "name": "鬼书", "where": "给副C", "planned": True}
    # before the side holders' own builds: the tank's 狂徒 would take both belts, the wound item comes first
    q = plan([B, B, R, V], [u("M", [IE, SHOJ, JG]), u("N"), u("K")])
    assert q["build"][0]["item"] in (MORELLO, SUN) and q["build"][0]["first_of_kind"]


def test_a_wound_item_in_hand_stops_another_one():
    board = [u("M", [IE, SHOJ, JG]), u("N"), u("K", [RED])]
    p = plan([B, R, V, B], board)
    assert not any(utility_group(i) == "wound" for i, _ in made(p))
    assert not any("先做红霸符" in r["text"] for r in p["build"])
    assert p["utility"]["wound"]["have"]["name"] == "红霸符"
    n = next(h for h in p["holders"] if h["unit"] == "N")
    assert n["skipped"] == [{"item": MORELLO, "name": "鬼书", "why": "same_kind", "group": "wound", "have": "红霸符"}]
    assert MORELLO not in n["still"]
    # 红霸符 on the item bench counts the same
    q = plan([B, R, RED], [u("M", [IE, SHOJ, JG]), u("N"), u("K")])
    assert not any(utility_group(i) == "wound" for i, _ in made(q))
    # the leftovers say why: 已有同类
    spare = [s for s in q["spare"] if s["same_kind"]]
    assert spare and spare[0]["same_kind"]["have_name"] == "红霸符" and "已有同类：红霸符（装备栏）" in spare[0]["text"]
    v = craft_view({"items": {"craft": {"components": q, "bases": [], "emblems": []}}, "match": {"me": {"alive": True, "health": 50}}})
    vs = next(s for s in v["components"]["spare"] if s["same_kind"])
    assert vs["same_kind"] == {"item": MORELLO, "name": "鬼书", "group": "重伤", "have": "红霸符", "where": "装备栏", "planned": False}  # where: since 2026-11-30


def test_a_second_one_is_not_made_in_the_same_plan():
    p = plan([B, R, W, W, V, B], [u("M", [IE, SHOJ, JG]), u("N"), u("K")])
    assert sum(1 for i, _ in made(p) if utility_group(i) == "wound") == 1


def test_a_utility_item_is_never_the_main_carrys_but_a_sunder_one():
    bz = blitz(main_items=(RED, IE, SHOJ), side_items=(MORELLO,), tank_items=(WARM, EVEN))
    p = plan([W, W, S, G], [u("M"), u("N"), u("K")], bz)
    assert (RED, "M") not in made(p) and (IE, "M") in made(p)
    m = p["holders"][0]
    assert m["main"] and RED not in m["wants"] and {"item": RED, "why": "main"}.items() <= m["skipped"][0].items()
    assert not any(k.get("item") == RED and k["unit"] == "M" for k in p["keep"])
    # a 护甲击碎 item stays the main carry's (UTILITY_ON_MAIN, Ray 2026-12-07 「按建议定」: 物理主C 照常可以带轻语; the
    # damage rule takes it off a magic one): his 轻语 is made, and it is the comp's 护甲击碎, the tank's 薄暮 is left out
    bz = blitz(main_items=(LW, IE, SHOJ), side_items=(MORELLO,), tank_items=(WARM, EVEN))
    p = plan([W, G, S, G], [u("M"), u("N"), u("K")], bz)
    assert (LW, "M") in made(p) and (IE, "M") in made(p) and not p["holders"][0]["skipped"]
    k = p["holders"][2]
    assert (k["unit"], k["skipped"][0]["item"], k["skipped"][0]["why"]) == ("K", EVEN, "item")
    # nor while his 轻语 waits for its halves: two that make 薄暮 make no second 护甲击碎 (before 2026-12-07: the tank's
    # 薄暮 was that group's first one)
    for bench in ([C, B, S, G], [C, B]):
        q = plan(bench, [u("M"), u("N"), u("K")], bz)
        assert (EVEN, "K") not in made(q) and LW in q["holders"][0]["wants"]


def test_without_a_utility_item_in_its_group_the_plan_is_as_before():
    p = plan([S, G, T], [u("M"), u("K")])
    assert [(b["item"], b["unit"]) for b in p["build"]] == [(IE, "M")]
    assert [(k["component"]["id"], k["item"]) for k in p["keep"]] == [(T, SHOJ)]
    assert all(r["utility"] is None for r in p["build"]) and p["utility"]["wound"]["have"] is None


def test_a_filler_on_the_board_is_given_nothing():
    """A 1-cost unit outside the target comp (挂件, sold later) is given no item: not a build, not a use-up, not an
    emblem; a component stuck on it stays there (余), nothing else is dropped on it."""
    sd = setdata()
    bz = blitz()
    board = [u("M", [IE, SHOJ, JG]), u("N", [MORELLO, JG, IE]), u("K", [WARM, SUN, IE]), u("Z", [V])]
    table = {"units": {"Z": {"games": 1000, "avg_place": 4.5}},
             "unit_items": {"Z": {i: {"games": 500, "avg_place": 3.5} for i in (SUN, WARM, IE, SHOJ, JG, "T_A_Emblem")}}}
    for bench in ([B], [B, B], [S, G], [S, T], [comps.SPATULA, G]):
        hand = hand_context([], bench, board, sd)
        res = craft_advice(hand, sd, {"unit_items": table, **META}, bz, target(sd, bz))
        p = res["components"]
        assert not any(r["unit"] == "Z" for r in p["build"] + p["use"] + p["keep"]), bench
        assert all(((b.get("now") or {}).get("holder") or {}).get("unit") != "Z" for b in res["bases"]), bench
        assert all(((o.get("holder") or {}).get("unit")) != "Z" for b in res["bases"] for o in b["options"]), bench
    p = component_plan(hand_context([], [B], board, sd), sd, {"unit_items": table}, target(sd, bz), bz)
    assert [(s["component"]["id"], s["on_unit"], s["on_filler"]) for s in p["spare"]] == [(V, True, True), (B, False, False)]
    # a Spatula whose other half sits on the filler would make the emblem on it: not made now, and said why
    res = craft_advice(hand_context([], [comps.SPATULA], board[:3] + [u("Z", [G])], sd), sd, META, bz, target(sd, bz))
    card = res["bases"][0]
    assert card["now"] is None and card["best"]["lands_on_filler"] and "合了会落在挂件挂件身上" in card["advice"]


def test_without_a_target_the_first_ranked_comp_decides_who_is_a_filler():
    sd = setdata()
    bz = blitz()
    hand = hand_context([], [S, G], [u("M"), u("Z")], sd)
    res = craft_advice(hand, sd, META, bz, None, others=[target(sd, bz)])
    assert [(b["item"], b["unit"]) for b in res["components"]["build"]] == [(IE, "M")]
    assert any("排第一的推荐阵容" in m for m in res["missing"])
    # no comp at all: nothing is made (no holders to make it for)
    p = component_plan(hand, sd, None, None)
    assert p["build"] == p["use"] == [] and any("装备只推荐给目标阵容" in m for m in p["missing"])


def test_a_unit_whose_ability_applies_the_effect_covers_its_group(monkeypatch):
    # the owner: 玛尔扎哈's ability shreds magic resist, 崔斯特's trait wounds - a comp fielding one makes no item of that
    # group first ("除非消化不掉": only from components nothing else uses)
    from cloudpeak import items

    monkeypatch.setitem(items.UNIT_UTILITY, "K", ("wound",))
    p = plan([B, R, S, T], [u("M", [IE, JG]), u("N"), u("K")])
    assert not any(r.get("first_of_kind") for r in p["build"])
    assert not any(utility_group(r["item"]) == "wound" for r in p["build"])
    assert p["utility"]["wound"]["have"] == {"item": None, "name": "坦克的技能", "where": "自带重伤", "planned": False}
    n = next(h for h in p["holders"] if h["unit"] == "N")
    assert n["skipped"] == [{"item": MORELLO, "name": "鬼书", "why": "same_kind", "group": "wound", "have": "坦克的技能"}]
    # without the unit in the comp the group is open again (the first test's plan)
    monkeypatch.delitem(items.UNIT_UTILITY, "K")
    assert plan([B, R, S, T], [u("M", [IE, JG]), u("N"), u("K")])["build"][0]["first_of_kind"]


def test_wound_claims_a_contested_component_even_when_the_main_build_needs_it():
    board = [u("M", [IE, SHOJ]), u("N"), u("K")]
    p = plan([B, R, G], board)
    assert [(r["item"], r["unit"], r.get("priority")) for r in p["build"]] == [(MORELLO, "N", "wound")]
    sd = setdata()
    sd.champions[-1].ability_desc = {"zh_cn": "对敌人施加重伤"}
    bz = blitz(side_items=(IE,))
    bz["comps"][0]["units"].append(bunit("Z"))  # target includes Z even before it is fielded
    assert target(sd, bz)["utility_fill"] is None
    p = plan([B, R, G], board, bz, sd)
    assert p["build"][0]["item"] == JG and p["build"][0]["main"]
    assert not any(r.get("priority") for r in p["build"]) and p["utility_fill"] is None


def test_sunder_and_shred_follow_the_main_carry():
    sd = setdata()
    spark = "DA_IonicSpark"
    sd.items.append(Item(id=spark, kind="completed", composition=[R, C], tags=TANK))
    p = plan([W, G, R, C, S, T], [u("M", [IE, JG]), u("N"), u("K")], blitz(side_items=(LW,), tank_items=(WARM, spark)), sd)
    assert p["build"][0]["item"] == SHOJ and p["build"][0]["main"]
    assert {r["utility"]["group"] for r in p["build"][1:] if r.get("first_of_kind")} == {"sunder", "shred"}


def test_build_fill_uses_fit_and_replaces_the_least_improvement_without_changing_scores():
    sd = setdata()
    bz = blitz(side_items=(IE, SHOJ, JG))
    bz["comps"][0]["items_stats"] = [
        {"id": MORELLO, "pick_rate": .8, "avg_placement": 3.5, "holders": [{"id": "N", "pick_rate": .9}]},
        {"id": IE, "avg_placement": 3.2}, {"id": SHOJ, "avg_placement": 4.1}, {"id": JG, "avg_placement": 3.6}]
    c = target(sd, bz)
    fill = c["utility_fill"]
    assert (fill["unit"], fill["item"], fill["replaces"], fill["tag"]) == ("N", MORELLO, SHOJ, "补重伤")
    assert c["carriers"][1]["fill"] == fill == wound_fill(c, sd, META, bz)
    original = comps.item_carriers(c, {}, sd)
    assert [{k: v for k, v in h.items() if k not in {"shown_build", "fill", "utility_fills"}} for h in c["carriers"]] == original
    board = [u("M"), u("N"), u("K")]
    hand = hand_context([], [B, R, SHOJ], board, sd)
    held = comps.held_items(None, hand, comps.Lookup(sd))
    assert comps.item_match(c, held, sd) == comps.item_match(dict(c, carriers=original), held, sd)
    # A prepared candidate retains its measured replacement even for callers without the raw Blitz bundle.
    assert component_plan(hand_context([], [B, R], board, sd), sd, target=c)["utility_fill"] == fill
    for bench in ([B, R], [G]):
        p = plan(bench, board, bz, sd)
        n = next(h for h in p["holders"] if h["unit"] == "N")
        assert p["utility_fill"] == n["fill"] == fill
        assert n["build"] == [IE, SHOJ, JG] and n["wants"] == [MORELLO, IE, JG]
        assert p["parts"][MORELLO] == [B, R]


def test_held_or_recommended_wound_including_radiant_suppresses_fill():
    sd = setdata()
    radiant = RED + "_Radiant"
    sd.items.append(Item(id=radiant, kind="radiant"))
    assert target(sd, blitz(main_items=(radiant,)))["utility_fill"] is None
    bz = blitz(side_items=(IE,))
    assert target(sd, bz)["utility_fill"]["item"] == SUN
    for bench, board in [([radiant, B, R], [u("M")]), ([B, R], [u("M"), u("Z", [SUN])])]:
        p = plan(bench, board, bz, sd)
        assert p["utility_fill"] is None and all(h["fill"] is None for h in p["holders"])
        assert not any(r.get("priority") for r in p["build"])


def test_role_fallback_short_build_last_item_and_no_side_holder():
    sd = setdata()
    bz = blitz(side_items=(IE,), tank_items=(JG,))
    c = target(sd, bz)
    assert (c["utility_fill"]["unit"], c["utility_fill"]["item"], c["utility_fill"]["replaces"]) == ("N", MORELLO, None)
    sd.item_by_id()[IE].tags = ["Item.Equippable.Category.Attack"]
    bz = blitz(side_items=(IE, SHOJ, JG), tank_items=(JG,))
    c = target(sd, bz)
    assert (c["utility_fill"]["item"], c["utility_fill"]["replaces"]) == (RED, JG)
    p = plan([W, W], [u("N")], bz, sd)
    assert p["build"][0]["priority"] == "wound" and p["utility_fill"] == c["utility_fill"]
    assert wound_fill(dict(c, carriers=[c["carriers"][0]]), sd) is None


def test_hand_fill_follows_a_craftable_alternative_and_respects_holder_slots():
    sd = setdata()
    bz = blitz(side_items=(IE,))
    assert target(sd, bz)["utility_fill"]["item"] == SUN
    p = plan([B], [u("K", [WARM, WARM, WARM]), u("N", [R])], bz, sd)
    row = p["build"][0]
    assert (row["priority"], row["item"], row["unit"], row["lands_on"]) == ("wound", MORELLO, "N", "N")
    assert p["utility_fill"]["item"] == MORELLO and p["utility_fill"]["replaces"] is None
    assert next(h for h in p["holders"] if h["unit"] == "N")["fill"] == p["utility_fill"]


def test_each_side_holder_makes_its_listed_utility_before_ordinary_items():
    sd = setdata()
    sd.champions[0].ability_desc = {"zh_cn": "造成重伤"}
    spark = "DA_IonicSpark"
    sd.items.append(Item(id=spark, kind="completed", composition=[R, C], tags=TANK))
    bz = blitz(main_items=(SHOJ,), side_items=(IE, LW), tank_items=(WARM, spark))
    c = target(sd, bz)
    assert c["utility_fills"] == []
    assert [h["shown_build"] for h in c["carriers"]] == [[SHOJ], [LW, IE], [spark, WARM]]
    p = plan([S, T, W, G, R, C, B, B, S, G], [u("M"), u("N"), u("K")], bz, sd)
    rows = p["build"]
    assert [r["item"] for r in rows] == [SHOJ, LW, spark, IE, WARM]
    assert [r["unit"] for r in rows] == ["M", "N", "K", "N", "K"]
    assert [r["utility"]["group"] for r in rows if r.get("first_of_kind")] == ["sunder", "shred"]
    assert [h["shown_build"] for h in p["holders"]] == [h["shown_build"] for h in c["carriers"]]


def test_innate_and_held_effects_keep_the_original_shown_order():
    sd = setdata()
    bz = blitz(side_items=(IE, LW))
    board = [u("M"), u("N"), u("K")]
    sd.champions[0].ability_desc = {"zh_cn": "造成重伤和护甲击碎"}
    assert target(sd, bz)["carriers"][1]["shown_build"] == [IE, LW]
    p = plan([W, G], board, bz, sd)
    assert p["holders"][1]["shown_build"] == [IE, LW] and not p["utility_fills"]
    assert all(r.get("utility") is None for r in p["build"])
    sd.champions[0].ability_desc = {"zh_cn": "造成重伤"}
    assert target(sd, bz)["carriers"][1]["shown_build"] == [LW, IE]
    p = plan([EVEN, W, G], board, bz, sd)
    assert p["holders"][1]["shown_build"] == [IE, LW] and not p["utility_fills"]
    assert all(r.get("utility") is None for r in p["build"])


def test_three_fills_share_three_distinct_slots_and_keep_the_wound_alias():
    sd = setdata()
    spark = "DA_IonicSpark"
    sd.items.append(Item(id=spark, kind="completed", composition=[R, C], tags=TANK))
    bz = blitz(side_items=(IE,), tank_items=(WARM, WARM, WARM))
    c = target(sd, bz)
    tank = c["carriers"][2]
    assert c["utility_fills"] == tank["utility_fills"]
    assert c["utility_fill"] == tank["fill"] == c["utility_fills"][0]
    assert [(f["tag"], f["unit"], f["item"], f["replaces"]) for f in c["utility_fills"]] == [
        ("补重伤", "K", SUN, WARM), ("补护甲击碎", "K", EVEN, WARM), ("补魔抗击碎", "K", spark, WARM)]
    assert tank["shown_build"] == [SUN, EVEN, spark] and tank["build"] == [WARM] * 3
    p = plan([RED], [u("M"), u("N"), u("K")], bz, sd)
    assert p["utility_fill"] is None and p["holders"][2]["fill"] is None
    assert p["utility_fills"] == p["holders"][2]["utility_fills"] == c["utility_fills"][1:]
    assert p["holders"][2]["shown_build"] == p["holders"][2]["wants"] == [EVEN, spark, WARM]
    # The bow is stuck on the side carry. Its craftable Last Whisper takes the aura's place in this hand.
    p = plan([G], [u("M", [IE, SHOJ, JG]), u("N", [W]), u("K")], bz, sd)
    assert [(r["unit"], r["item"]) for r in p["build"]] == [("N", LW)]
    assert [(f["unit"], f["item"], f["replaces"]) for f in p["utility_fills"]] == [
        ("K", SUN, WARM), ("N", LW, None), ("K", spark, WARM)]
    assert p["holders"][1]["shown_build"] == [LW, IE]
    assert p["holders"][2]["shown_build"] == [SUN, spark, WARM]


def test_fill_preserves_a_listed_utility_even_when_it_has_the_weakest_gain():
    sd = setdata()
    bz = blitz(side_items=(IE,), tank_items=(WARM, WARM, EVEN))
    bz["comps"][0]["items_stats"] = [{"id": EVEN, "avg_placement": 5.0}]
    c = target(sd, bz)
    assert [(f["group"], f["replaces"]) for f in c["utility_fills"]] == [("wound", WARM)]
    assert c["carriers"][2]["shown_build"] == [SUN, EVEN, WARM]


def test_the_units_whose_ability_covers_a_group_are_set_19s():
    from cloudpeak.items import UNIT_UTILITY

    assert UNIT_UTILITY == {"DA_Annie19": ("wound",), "DA_Malzahar19": ("shred",),
                            "DA_Vladimir19": ("wound", "sunder", "shred"), "DA_TwistedFate19": ("wound",)}
    assert all(g in UTILITY_GROUPS for gs in UNIT_UTILITY.values() for g in gs)


def test_which_units_cover_a_group_is_read_from_their_ability_and_own_trait_texts():
    from cloudpeak.items import UNIT_UTILITY, unit_utility

    sd = SetData(set_key="19", champions=[
        Champion(id="Mal", names={"zh_cn": "玛尔扎哈"}, traits=["T_P"], ability_desc={"zh_cn": "对1格范围内的敌人施加持续4秒的30%魔抗击碎"}),
        Champion(id="TF", names={"zh_cn": "崔斯特"}, traits=["T_TF"], ability_desc={"zh_cn": "投掷卡牌，造成魔法伤害"}),
        Champion(id="Pal", names={"zh_cn": "舞伴"}, traits=["T_TF", "T_P"], ability_desc={"zh_cn": "治疗"}),
        Champion(id="X", names={"zh_cn": "路人"}, traits=["T_P"], ability_desc={"zh_cn": "造成物理伤害"})],
        traits=[Trait(id="T_TF", units=["TF"], desc={"zh_cn": "他们的伤害会对敌人们造成持续3秒的1%灼烧效果和33%重伤效果。"}),
                Trait(id="T_P", units=["Mal", "Pal", "X"], desc={"zh_cn": "你的队伍获得重伤"})])
    # a trait shared by several units covers nobody: only a unit's own ability or its own (unique) trait counts
    assert unit_utility(sd) == {"Mal": ("shred",), "TF": ("wound",)}
    # a set data file without ability text: the table read on 2026-11-30
    assert unit_utility(SetData(set_key="19", champions=[Champion(id="Mal")])) == UNIT_UTILITY


def test_an_ability_description_gets_its_numbers_per_star_and_a_trait_tier_its_column():
    from cloudpeak.setdata import resolve_description

    desc = '造成<TFTAttribute style="colorMagic" attributeID="A.Magic1"/>魔法伤害和<TFTCurveTable row="Shred"/>%魔抗击碎'
    assert resolve_description(desc, {"Shred": [[1, 30], [4, 30]]}, None, {"A.Magic1": [260, 390, 625, 1105]}) == \
        "造成260/390/625魔法伤害和30%魔抗击碎"
    tier = '(3)<TFTCurveTable row="Mana" column="3"/>'
    assert resolve_description(tier, {"Mana": [[1, 2], [2, 3], [3, 5], [4, 6]]}) == "(3)5"
    assert resolve_description('(4)<TFTCurveTable row="Heal" column="2"/>', {"Heal": [[1, 0], [3, 0], [4, 0.1]]}) == "(4)0"

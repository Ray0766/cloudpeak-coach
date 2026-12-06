"""What the components in hand become for the target comp (items.component_plan, items.craft_advice["components"]):
the main carry's build items first, a component kept for a build item whose other half is missing, the rest used up.

All fixtures are synthetic (made-up units, items, comps); the hands are built with comps.hand_context as the panel
builds them (the item bench as the screen read it, my units' items from the end-of-game write)."""

from cloudpeak import comps
from cloudpeak.comps import candidates, hand_context
from cloudpeak.items import component_plan, craft_advice, items_state
from cloudpeak.models import Champion, Item, SetData, Trait
from cloudpeak.view import craft_view

S, G, T, B, V, R, W = "C_Sword", "C_Glove", "C_Tear", "C_Belt", "C_Vest", "C_Rod", "C_Bow"
IE, SHOJ, JG, WARM, SUN, GARG, ARCH, BLUE, RAGE = ("I_IE", "I_Shojin", "I_JG", "I_Warmog", "I_Sunfire", "I_Gargoyle", "I_Arch",
                                                  "I_Blue", "I_Rage")
TANK = [comps.TANK_ITEM_TAG]


def setdata():
    def item(i, zh, parts=(), tags=()):
        return Item(id=i, names={"zh_cn": zh}, kind="completed" if parts else "component", composition=list(parts), tags=list(tags))

    return SetData(
        set_key="19",
        champions=[Champion(id="M", names={"zh_cn": "主C"}, cost=4, traits=["T_A"]),
                   Champion(id="N", names={"zh_cn": "副C"}, cost=3, traits=["T_A"]),
                   Champion(id="K", names={"zh_cn": "坦克"}, cost=2, traits=["T_A"]),
                   Champion(id="Z", names={"zh_cn": "过渡"}, cost=1, traits=[])],
        traits=[Trait(id="T_A", names={"zh_cn": "甲"}, breakpoints=[2, 4], units=["M", "N", "K"])],
        items=[item(c, c[2:]) for c in (S, G, T, B, V, R, W, comps.SPATULA)] + [
            Item(id="T_A_Emblem", names={"zh_cn": "甲纹章"}, kind="emblem", composition=[comps.SPATULA, B], associated_traits=["T_A"]),
            item(IE, "无尽", (S, G)), item(SHOJ, "朔极", (S, T)), item(JG, "珠光", (R, G)), item(WARM, "狂徒", (B, B), TANK),
            item(SUN, "日炎", (V, B), TANK), item(GARG, "石像鬼", (V, V), TANK), item(ARCH, "大天使", (R, T)),
            item(BLUE, "蓝霸符", (T, T)), item(RAGE, "羊刀", (W, W))],
    )


def bunit(uid, items=()):
    return {"id": uid, "star_level": 2, "items": list(items), "core": True, "avg_items": 1.0}


BLITZ = {"source": "blitz", "fetched_at": 1.0, "query": {"patch": "16.24"}, "comps": [{
    "id": "alpha", "slug": "alpha", "name_ids": ["T_A", "M"], "patch": "16.24", "tags": [], "carry_units": ["M", "K"],
    "units": [bunit("M", [IE, SHOJ, JG]), bunit("K", [WARM, SUN]), bunit("N", [ARCH, BLUE])], "traits": [{"id": "T_A", "tier": 2}],
    "augments": [], "carousel_priority": [], "strategy": {"type": "fast_8"}, "win_conditions": [], "play_conditions": [],
    "items_stats": [], "units_positions": [], "stats": {"avg_placement": 4.0, "nb_games": 2000, "tags": []}, "metatft": None}]}
META = {"source": "metatft-pbe", "fetched_at": 2.0, "comps": [], "comp_augment_tiers": {}}


def target(sd):
    return next(c for c in candidates(META, BLITZ, sd) if c["key"] == "blitz:alpha")


def u(uid, items=()):
    return {"id": uid, "star": 2, "items": list(items)}


def plan(bench, board, sd=None, bundle=None, comp=True):
    sd = sd or setdata()
    hand = hand_context([], bench, board, sd)
    return component_plan(hand, sd, bundle, target(sd) if comp else None)


def test_the_main_carrys_build_comes_first_and_a_half_waits_for_the_other():
    p = plan([S, G, T], [u("M"), u("K")])
    assert [(b["item"], b["unit"], b["main"]) for b in p["build"]] == [(IE, "M", True)]  # its first build item
    assert [c["id"] for c in p["build"][0]["components"]] == [S, G] and p["build"][0]["lands_on"] is None
    # the Tear goes into the main carry's next build item (朔极 = 剑 + 眼泪): kept for it, the Sword it needs is named
    assert [(k["component"]["id"], k["item"], k["needs"]) for k in p["keep"]] == [(T, SHOJ, S)]
    assert p["every_used"] and p["spare"] == [] and p["carry"] == "M"
    assert p["build"][0]["text"].startswith("合无尽（Sword+Glove）给主C（主C）")
    main = p["holders"][0]
    assert main["wants"] == [IE, SHOJ, JG] and main["still"] == [SHOJ, JG]


def test_a_component_on_the_carry_meets_one_from_the_bench_there():
    p = plan([S], [u("M", [G]), u("K")])
    b = p["build"][0]
    assert (b["item"], b["lands_on"]) == (IE, "M") and [c["where"] for c in b["components"]] == ["board", "bench"]
    assert "主C身上有Glove，把装备栏的Sword拖上去" in b["text"] and p["every_used"]


def test_completed_items_held_count_and_the_next_build_item_is_made():
    p = plan([S, T], [u("M", [IE]), u("K")])
    assert [(b["item"], b["unit"]) for b in p["build"]] == [(SHOJ, "M")]
    assert p["holders"][0]["wants"] == [SHOJ, JG]  # 无尽 is on it already


def test_other_holders_follow_the_main_carry():
    p = plan([B, B, R, T], [u("M", [IE, SHOJ, JG]), u("K"), u("N")])
    built = [(b["item"], b["unit"]) for b in p["build"]]
    assert built == [(WARM, "K"), (ARCH, "N")]  # the main carry is full: the tank's build, then the other carry's
    assert p["keep"] == [] and p["every_used"]


def test_what_no_build_item_takes_becomes_a_tank_item_for_the_tank_and_a_second_copy_waiting_is_said():
    p = plan([V, V], [u("M", [IE, SHOJ, JG]), u("K", [WARM, SUN]), u("N")])
    # two vests are no build item of anybody's (the tank has its 日炎): a tank item for the tank, not left idle
    assert [(x["item"], x["unit"], x["source"]) for x in p["use"]] == [(GARG, "K", "tank")] and p["every_used"]
    q = plan([V, V], [u("M", [IE, SHOJ, JG]), u("K", [WARM]), u("N")])
    # the tank still wants 日炎 (护甲 + 腰带), but only the main carry's halves are kept: the vests are used now
    assert q["keep"] == [] and [(x["item"], x["unit"]) for x in q["use"]] == [(GARG, "K")] and q["every_used"]


def test_only_the_main_carrys_halves_wait_and_a_lone_half_says_what_it_would_make():
    p = plan([T, V], [u("M", [IE]), u("K", [WARM])])
    # 眼泪 waits for a sword (the main carry's 朔极); the vest would be the tank's 日炎 with a belt, and is not held back
    assert [(k["component"]["id"], k["item"]) for k in p["keep"]] == [(T, SHOJ)]
    assert [s["component"]["id"] for s in p["spare"]] == [V] and not p["every_used"]
    assert "配上Belt就是坦克（出装棋子）的日炎" in p["spare"][0]["text"]
    q = plan([T, T, S], [u("M", [IE, SHOJ]), u("K")])
    # the main carry has room for one more (珠光 = 杖 + 拳套): nothing of its build in hand; 眼泪 x2 is 蓝霸符, the other
    # carry's build item (N, not fielded, still a holder): made now rather than left idle
    assert [(b["item"], b["unit"]) for b in q["build"]] == [(BLUE, "N")]
    assert [s["component"]["id"] for s in q["spare"]] == [S]
    assert "已经留了一件在等" in plan([T, T], [u("M", [IE]), u("K")])["spare"][0]["text"]


def test_a_component_nobody_can_use_is_said_and_every_used_is_false():
    p = plan([W], [u("M"), u("K")])
    assert p["build"] == p["keep"] == p["use"] == [] and not p["every_used"]
    assert p["spare"][0]["component"]["id"] == W and "目标阵容的出装里用不上" in p["spare"][0]["text"]


def test_a_component_stuck_on_a_unit_outside_the_comp_stays_there_even_when_that_unit_gains_from_it():
    board = [u("M", [IE, SHOJ, JG]), u("K", [WARM, SUN]), u("N", [ARCH, BLUE]), u("Z", [V])]
    table = {"units": {"Z": {"games": 1000, "avg_place": 4.5}}, "unit_items": {"Z": {SUN: {"games": 500, "avg_place": 4.0}}}}
    # every holder is full and MetaTFT measures 过渡 gaining from a 日炎: 过渡 is no unit of the target (a filler, sold
    # later), so nothing is made on it; the vest is 过渡's until a remover, the belt has no use yet
    for q in (plan([B], board, bundle={"unit_items": table}), plan([B], board)):
        assert q["use"] == [] and [(s["component"]["id"], s["on_unit"], s["on_filler"]) for s in q["spare"]] == [(V, True, True), (B, False, False)]
        assert "下一件拖给过渡的散件会和它合成" in q["spare"][0]["text"] and not q["every_used"]


def test_without_the_bench_nothing_is_made_now_and_it_says_why():
    sd = setdata()
    hand = hand_context([], None, [u("M", [G]), u("K", [S])], sd)
    p = component_plan(hand, sd, None, target(sd))
    assert p["build"] == [] and p["use"] == [] and not p["bench_read"]
    assert any("装备栏没读到" in m for m in p["missing"])
    # the glove on the carry waits for a sword from the bench: it is kept for 无尽 where it is
    assert [(k["component"]["on"], k["item"], k["needs"]) for k in p["keep"]] == [("M", IE, S)]


def test_one_copy_is_used_once():
    p = plan([S, G, G], [u("M"), u("K")])
    used = [c["slot"] for b in p["build"] + p["use"] for c in b["components"]] + [k["component"]["slot"] for k in p["keep"]]
    assert len(used) == len(set(used)) == 3
    assert [(b["item"], b["unit"]) for b in p["build"]] == [(IE, "M")]
    assert [(k["component"]["id"], k["item"]) for k in p["keep"]] == [(G, JG)]  # the second glove waits for a rod: 珠光


def test_without_a_target_nothing_is_made_for_whoever_measures_best():
    sd = setdata()
    table = {"units": {"Z": {"games": 1000, "avg_place": 4.5}, "M": {"games": 1000, "avg_place": 4.5}},
             "unit_items": {"Z": {GARG: {"games": 400, "avg_place": 3.9}}}}
    p = component_plan(hand_context([], [V, V], [u("Z"), u("M")], sd), sd, {"unit_items": table}, None)
    # no comp: no holders, so no unit is known not to be a filler; the vests are left (余)
    assert p["use"] == [] and [s["component"]["id"] for s in p["spare"]] == [V, V]
    assert any("没有目标阵容" in m for m in p["missing"]) and p["holders"] == []


def test_a_component_a_spatula_card_makes_its_emblem_with_now_is_not_used_again():
    sd = setdata()
    hand = hand_context([], [comps.SPATULA, B, B], [u("M"), u("K")], sd)
    res = craft_advice(hand, sd, META, BLITZ, target(sd))
    card = res["bases"][0]
    assert card["now"]["item"] == "T_A_Emblem" and card["now"]["partner_slot"] == "bench:1"
    p = res["components"]
    # one belt goes into the emblem: the tank's 狂徒 (two belts) is not made, the other belt says what it would make
    assert p["build"] == [] and [(k["component"]["slot"], k["item"], k["name"]) for k in p["keep"]] == [("bench:1", None, "甲纹章")]
    assert "和" in p["keep"][0]["text"] and "合甲纹章" in p["keep"][0]["text"]
    assert [s["component"]["slot"] for s in p["spare"]] == ["bench:2"] and "就是坦克（出装棋子）的狂徒" in p["spare"][0]["text"]


def test_craft_advice_and_the_items_block_carry_the_plan_and_the_view_shows_its_rows():
    sd = setdata()
    hand = hand_context([], [S, G, T], [u("M"), u("K")], sd)
    res = craft_advice(hand, sd, META, BLITZ, target(sd))
    assert res["available"] and res["components"]["build"][0]["item"] == IE and res["bases"] == []
    block = items_state(None, sd, META, BLITZ, "alpha", hand=hand, target_comp=target(sd))
    assert block["craft"]["components"]["keep"][0]["item"] == SHOJ
    v = craft_view({"items": block, "match": {"me": {"alive": True, "health": 50}}})
    assert v is not None and v["bases"] == [] and v["emblems"] == []
    c = v["components"]
    assert [b["name"] for b in c["build"]] == ["无尽"] and c["build"][0]["unit_name"] == "主C" and c["build"][0]["main"]
    assert [x["name"] for x in c["build"][0]["components"]] == ["Sword", "Glove"]
    assert c["keep"][0]["needs_name"] == "Sword" and c["every_used"] and c["first"] == c["build"][0]["text"]


def test_an_emblem_half_that_would_make_the_main_carrys_item_now_says_so_one_or_the_other():
    """A craft card's "now" keeps its emblem's other half; when that half and another held copy make a build item the
    main carry lacks (where the two can meet), the plan's keep row and the card both say it: one or the other."""
    sd = setdata()
    tear_emblem = next(i for i in sd.items if i.id == "T_A_Emblem")
    tear_emblem.composition = [comps.SPATULA, T]  # this set's emblem is Spatula + Tear: the Tear is half of 朔极 too
    res = craft_advice(hand_context([], [comps.SPATULA, T, S], [u("M"), u("K")], sd), sd, META, BLITZ, target(sd))
    card, p = res["bases"][0], res["components"]
    assert card["now"]["item"] == "T_A_Emblem" and card["now"]["partner_slot"] == "bench:1"
    k = next(k for k in p["keep"] if k["item"] is None)
    assert (k["instead"]["item"], k["instead"]["with"]["id"], k["instead"]["unit"], k["instead"]["with_use"]) == (SHOJ, S, "M", "keep")
    assert "或者：Tear+Sword（装备栏）现在就能合主C（主C）的朔极，和纹章二选一" in k["text"]
    assert card["instead"]["item"] == SHOJ and "或者不合纹章：Tear+Sword现在就能合主C（主C）的朔极" in card["advice"]
    # the sword still waits for a glove (无尽) in the plan: nothing is decided for the player
    assert [(x["component"]["id"], x["item"]) for x in p["keep"] if x["item"]] == [(S, IE)]
    v = craft_view({"items": {"craft": res}, "match": {"me": {"alive": True, "health": 50}}})
    vk = next(x for x in v["components"]["keep"] if x["item"] is None)
    assert vk["instead"] == {"item": SHOJ, "name": "朔极", "with": {"id": S, "name": "Sword", "where": "装备栏"}, "unit": "M", "unit_name": "主C"}
    # the Tear on the main carry meets a sword from the bench there; on another unit it would make the item there: not said
    on_carry = craft_advice(hand_context([], [comps.SPATULA, S], [u("M", [T]), u("K")], sd), sd, META, BLITZ, target(sd))
    assert on_carry["bases"][0]["instead"]["item"] == SHOJ
    on_tank = craft_advice(hand_context([], [comps.SPATULA, S], [u("M"), u("K", [T])], sd), sd, META, BLITZ, target(sd))
    assert on_tank["bases"][0]["now"] and on_tank["bases"][0]["instead"] is None
    # no sword in hand: nothing to say
    alone = craft_advice(hand_context([], [comps.SPATULA, T], [u("M"), u("K")], sd), sd, META, BLITZ, target(sd))
    assert alone["bases"][0]["instead"] is None and "或者" not in alone["bases"][0]["advice"]
    assert all(x.get("instead") is None for x in alone["components"]["keep"])

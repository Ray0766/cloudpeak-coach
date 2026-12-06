"""In-game item advice (cloudpeak.items) on synthetic set data, statistics, guides and boards."""

import json
from pathlib import Path

import pytest

from cloudpeak import items as it
from cloudpeak.models import ArmoryItem, Champion, Item, SetData, Trait
from cloudpeak.stats import GAIN_SHRINK_GAMES, rank_item_gains, shrink_gain, unit_prior_gain

BF, GLOVES, CLOAK, ROD, BELT, SPAT, BOW = (
    "DA_Component_BFSword", "DA_Component_SparringGloves", "DA_Component_NegatronCloak", "DA_Component_NeedlesslyLargeRod",
    "DA_Component_GiantsBelt", "DA_Component_Spatula", "DA_Component_RecurveBow")
IE, BT, GB, MORELLO, WARMOG, TG = (
    "DA_InfinityEdge", "DA_Bloodthirster", "DA_HextechGunblade", "DA_Morellonomicon", "DA_WarmogsArmor", "DA_ThiefsGloves")
EMBLEM = "DA_Tb19_Emblem"  # grants trait DA_TB19 (matched case-insensitively)
FISH = "DA_Artifact_Fishbones"
IE_RADIANT = "DA_InfinityEdgeRadiant"
DUP = "DA_Consumable_LesserChampionDuplicator"


def setdata():
    def item(i, kind, comp=(), zh=None):
        return Item(id=i, names={"zh_cn": zh or i}, kind=kind, composition=list(comp))

    return SetData(
        set_key="19",
        champions=[
            Champion(id="A", names={"zh_cn": "甲"}, cost=4, traits=["DA_TA19"]),
            Champion(id="B", names={"zh_cn": "乙"}, cost=2, traits=["DA_TA19", "DA_TB19"]),
            Champion(id="C", names={"zh_cn": "丙"}, cost=1, traits=["DA_TB19"]),
            Champion(id="X", names={"zh_cn": "戊"}, cost=3, traits=[]),
        ],
        traits=[Trait(id="DA_TA19", names={"zh_cn": "羁绊A"}, breakpoints=[2, 4]),
                Trait(id="DA_TB19", names={"zh_cn": "羁绊B"}, breakpoints=[2, 3])],
        items=[item(c, "component") for c in (BF, GLOVES, CLOAK, ROD, BELT, SPAT, BOW)]
        + [item(IE, "completed", (BF, GLOVES), "无尽之刃"), item(BT, "completed", (BF, CLOAK), "饮血剑"),
           item(GB, "completed", (BF, ROD), "枪刃"), item(MORELLO, "completed", (BELT, ROD), "莫雷洛"),
           item(WARMOG, "completed", (BELT, BELT), "狂徒"), item(TG, "completed", (GLOVES, GLOVES), "窃贼手套"),
           item(EMBLEM, "emblem", (SPAT, CLOAK), "B纹章"), item(FISH, "artifact", (), "鱼骨头"),
           item(IE_RADIANT, "radiant", (), "光明无尽")],
        armory_items=[ArmoryItem(id=DUP, names={"zh_cn": "次级复制器"}, tags=["Item.Equippable.Item.Duplicator"])],
    )


def bundle():
    s = lambda games, avg: {"games": games, "avg_place": avg}  # noqa: E731
    return {
        "source": "metatft-pbe",
        "comps": [{"id": "m1", "units": ["A", "B", "C"], "games": 5000, "avg_place": 4.0,
                   "builds": [{"unit": "A", "items": [IE, BT, GB], "games": 900, "avg_place": 3.5, "place_change": -0.5}]}],
        "unit_items": {
            "source": "metatft-pbe", "set_key": "19", "updated": 1,
            "units": {"A": s(10000, 4.5), "B": s(10000, 4.6), "C": s(10000, 5.0)},
            "items": {},
            "unit_items": {
                "A": {IE: s(5000, 3.9), BT: s(4000, 4.2), GB: s(50, 2.0), TG: s(3000, 3.5), MORELLO: s(2000, 4.4)},
                "B": {WARMOG: s(6000, 4.0), BT: s(500, 4.5), IE: s(200, 5.5)},
                "C": {IE: s(1000, 3.0)},
            },
        },
    }


def blitz():
    return {"source": "blitz", "query": {"patch": "16.24"}, "fetched_at": 1.0, "comps": [{
        "id": "c_x", "name_ids": ["DA_TA19", "A"], "carry_units": ["A", "B"],
        "units": [{"id": "A", "star_level": 2, "items": [IE, BT, MORELLO], "core": True},
                  {"id": "B", "star_level": 3, "items": [WARMOG], "core": True},
                  {"id": "C", "star_level": 2, "items": [], "core": True}],
        "carousel_priority": [GLOVES, BF, BELT],
        "items_stats": [{"id": FISH, "type": "ornn", "avg_placement": 3.0, "pick_rate": 0.1, "nb_games": 400, "holders": []},
                        {"id": IE, "type": "other", "avg_placement": 3.5, "pick_rate": 0.8, "nb_games": 1000,
                         "holders": [{"id": "A", "avg_placement": 3.4, "pick_rate": 0.9, "top4": 0.7, "win": 0.2}]}],
        "stats": {"avg_placement": 4.0, "nb_games": 2000}, "metatft": {"id": "m1", "shared": 3, "overlap": 1.0}}]}


def match(my_units=None):
    me = my_units if my_units is not None else [
        {"id": "A", "star": 2, "items": [BF]}, {"id": "B", "star": 2, "items": []}, {"id": "C", "star": 1, "items": []}]
    return {
        "game_id": 1, "last_write": {"write": 3, "length_s": 900, "stage": "3-2", "alive": 7},
        "me": {"slot": 0, "health": 70, "alive": True, "standing": 2, "board": me},
        "players": [
            {"slot": 0, "key": "k0", "name": "me", "me": True, "health": 70, "alive": True, "units": me},
            {"slot": 1, "key": "k1", "name": "p1", "me": False, "health": 50, "alive": True,
             "units": [{"id": "X", "star": 2, "items": [IE, MORELLO, BF]}, {"id": "A", "star": 1, "items": [IE]}]},
            {"slot": 2, "key": "k2", "name": "p2", "me": False, "health": 0, "alive": False, "units": []},
        ],
    }


def ctx(m=None, target="c_x", b=None, bz=None):
    return it._Ctx(match() if m is None else m, setdata(), bundle() if b is None else b, blitz() if bz is None else bz, target)


# ------------------------------------------------------------------ ranking


def test_rank_item_gains_groups_special_items_and_shrinks_small_samples():
    base = {"games": 10000, "avg_place": 4.5}
    rows = [{"item": IE, "games": 5000, "avg_place": 3.9}, {"item": GB, "games": 150, "avg_place": 3.6},
            {"item": BT, "games": 60, "avg_place": 2.0}, {"item": TG, "games": 3000, "avg_place": 3.0},
            {"item": EMBLEM, "games": 800, "avg_place": 2.5}]
    kinds = {IE: "completed", GB: "completed", BT: "completed", TG: "completed", EMBLEM: "emblem"}
    r = rank_item_gains(base, rows, kinds)
    # the prior: the unit's completed items' mean gain, each weighted n / (n + k)
    w = {n: n / (n + GAIN_SHRINK_GAMES) for n in (5000, 150, 60)}
    prior = (w[5000] * -0.6 + w[150] * -0.9 + w[60] * -2.5) / sum(w.values())
    assert round(unit_prior_gain(base, rows, kinds), 6) == round(prior, 6) and r[0]["prior"] == round(prior, 3)
    # Gunblade's 150 games are pulled toward that prior (-1.09), not toward 0: it now ranks above IE
    assert [x["item"] for x in r] == [GB, IE, BT, TG, EMBLEM]  # raw order would put BT, emblem, TG first
    assert [x["group"] for x in r] == ["normal", "normal", "normal", "special", "emblem"]
    assert r[0]["gain"] == -0.9 and r[0]["score"] == round(prior + (-0.9 - prior) * w[150], 3)
    assert r[2]["ranked"] is False  # 60 games: listed, not ranked
    assert shrink_gain(-1.0, 0) == 0.0 and shrink_gain(-1.0, 0, prior=0.3) == 0.3
    assert all(x["gain"] is None and not x["ranked"] for x in rank_item_gains(None, rows, kinds))


def test_a_unit_whose_items_do_badly_shrinks_small_samples_toward_that_not_toward_zero():
    # Camille's case: boards that hand it items finish worse than its baseline (+0.23 on average)
    base = {"games": 100000, "avg_place": 4.8}
    rows = [{"item": IE, "games": 4000, "avg_place": 5.05}, {"item": BT, "games": 3000, "avg_place": 5.0},
            {"item": GB, "games": 120, "avg_place": 4.8}]  # a small sample at the baseline itself
    kinds = {IE: "completed", BT: "completed", GB: "completed"}
    r = {x["item"]: x for x in rank_item_gains(base, rows, kinds)}
    assert r[GB]["prior"] > 0.15
    assert r[GB]["score"] > 0.05  # toward the unit's +0.2x, not shown as "no worse than average"
    assert r[GB]["score"] < r[IE]["score"]  # still better than the measured-bad items


def test_unit_item_ranking_from_the_bundle_table():
    top = it.unit_item_ranking("A", bundle(), setdata())
    assert [r["item"] for r in top] == [IE, BT, MORELLO]  # Gunblade (50 games) and Thief's Gloves left out
    assert top[0]["name"] == "无尽之刃" and top[0]["value"] > 0
    assert [r["item"] for r in it.unit_item_ranking("A", bundle(), setdata(), group="special")] == [TG]
    assert it.unit_item_ranking("A", None, setdata()) == []


# ------------------------------------------------------------------ classification


def test_classify_radiant_emblem_and_recipes():
    sd = setdata()
    r = it.classify(IE_RADIANT, sd)
    assert r["base"] == IE and r["roles"] == ["ad"] and r["group"] == "radiant"
    m = it.classify(MORELLO, sd)
    assert m["roles"] == ["ap"] and m["flags"] == ["antiheal"]
    assert it.classify(EMBLEM, sd)["trait"] == "DA_TB19"
    assert it.emblem_trait("TFT_Emblem_CHANGEME", sd) == "DA_Prodigy19"
    assert it.classify(DUP, sd)["kind"] == "armory"
    assert it.recipes(sd)[tuple(sorted((GLOVES, BF)))] == IE


def test_every_real_item_has_a_class():
    path = Path(__file__).resolve().parents[1] / "data" / "sets" / "19" / "setdata.json"
    if not path.exists():
        pytest.skip("no local set data")
    sd = SetData.from_dict(json.loads(path.read_text(encoding="utf-8")))
    missing = [i.id for i in sd.items
               if (i.kind in ("completed", "artifact") or i.id in it.ITEM_CLASS) and it.base_item(i.id) not in it.ITEM_CLASS
               and i.id not in it.SPECIAL_ITEMS]
    missing += [i.id for i in sd.items if i.kind == "radiant" and "LuckyItemChest" not in i.id and i.id not in it.SPECIAL_ITEMS
                and it.base_item(i.id) not in it.ITEM_CLASS]
    assert missing == []
    assert all(it.emblem_trait(i.id, sd) for i in sd.items if i.kind == "emblem")


# ------------------------------------------------------------------ carries, next items, holders


def test_carries_come_from_the_target_comp_then_the_board():
    c = it.my_carries(ctx())
    assert [x["unit"] for x in c] == ["A", "B"]
    assert c[0]["bis"] == [IE, BT, MORELLO] and c[0]["bis_source"] == "blitz" and c[0]["on_board"]
    # no target comp: a fielded unit with two finished items is a carry
    c = it.my_carries(ctx(match([{"id": "C", "star": 2, "items": [IE, BT]}, {"id": "B", "star": 1, "items": [WARMOG]}]), target=None))
    assert [x["unit"] for x in c] == ["C"]


def test_next_items_use_gain_plus_guide_and_skip_held_or_thin_items():
    c = ctx()
    nxt = it.next_items("A", [BF], c)
    assert [e["item"] for e in nxt] == [IE, BT, MORELLO]  # Gunblade has 50 games: left out
    p = c.prior("A")  # A's completed items: IE, BT, Gunblade, Morello (Thief's Gloves is apart)
    assert nxt[0]["bis"] and nxt[0]["uses_held_component"] and nxt[0]["value"] == round(-(p + (-0.6 - p) * 5000 / 5080) + it.BIS_BONUS, 3)
    assert nxt[0]["blitz"]["games"] == 900 and nxt[0]["blitz"]["gain"] == -0.6
    assert IE not in [e["item"] for e in it.next_items("A", [IE], c)]
    # all slots used but one is a component: only items finishing it
    assert {e["item"] for e in it.next_items("A", [MORELLO, WARMOG, BF], c)} <= {IE, BT, GB}
    assert it.next_items("A", [IE, BT, MORELLO], c) == [] and it.next_items("A", [TG], c) == []


def test_who_gains_puts_carries_first_and_needs_evidence():
    c = ctx()
    hs = it.who_gains(IE, c)
    assert [h["unit"] for h in hs] == ["A", "B", "C"]  # C gains most on paper but is not a carry
    assert hs[0]["carry"] and hs[0]["bis"] and not hs[2]["carry"]
    assert [h["unit"] for h in it.who_gains(GB, c)] == []  # 50 games on A, none elsewhere
    full = ctx(match([{"id": "A", "star": 2, "items": [IE, BT, MORELLO]}, {"id": "C", "star": 1, "items": [IE]}]))
    assert it.who_gains(IE, full) == []  # A is full, C already holds one


def test_emblem_goes_where_the_trait_reaches_a_new_tier():
    hs = it.who_gains(EMBLEM, ctx())
    assert [h["unit"] for h in hs] == ["A"]  # B and C already have trait B
    assert hs[0]["trait"]["activates"] and hs[0]["trait"]["now"] == 2 and hs[0]["trait"]["after"] == 3
    fit = it.emblem_fit(EMBLEM, {"id": "A", "items": []}, [], setdata())
    assert fit["valid"] and not fit["activates"] and fit["after"] == 1 and fit["next"] == 2
    assert it.emblem_fit(EMBLEM, {"id": "A", "items": []}, [{"id": "B", "star": 1, "items": []}], setdata())["activates"]
    assert not it.emblem_fit(EMBLEM, {"id": "A", "items": [EMBLEM]}, [], setdata())["valid"]  # already has it


# ------------------------------------------------------------------ opponents


def test_opponent_items_count_roles_flags_and_contested_items():
    sd = setdata()
    c = ctx()
    opps = it.opponent_items(match(), sd, it.my_carries(c))
    assert [o["slot"] for o in opps] == [1, 2]
    o = opps[0]
    assert o["counts"]["ad"] == 2 and o["counts"]["ap"] == 1 and o["counts"]["component"] == 1 and o["lean"] == "物理"
    assert {f["flag"]: f["items"] for f in o["flags"]} == {"antiheal": ["莫雷洛"]}
    assert o["contested"][0] == {"item": IE, "name": "无尽之刃", "unit": "A", "unit_name": "甲", "my_units": ["A"],
                                 "my_unit_names": ["甲"], "same_unit": True}
    assert o["same_carry"] == ["甲"] and o["carry"]["unit"] == "X"
    s = it.lobby_summary(opps)
    assert s["alive"] == 1 and s["antiheal"] == 1 and s["same_carry"] == 1


# ------------------------------------------------------------------ components, carousel, armory


def test_combine_lists_items_and_the_best_pairing():
    res = it.combine_options([BF, GLOVES, CLOAK, GLOVES, "nonsense"], ctx())
    assert res["unknown"] == ["nonsense"]
    by_item = {o["item"]: o for o in res["options"]}
    assert set(by_item) == {IE, BT, TG}
    assert by_item[IE]["best"]["unit"] == "A" and by_item[TG]["group"] == "special" and by_item[TG]["value"] == 0.0
    assert [p["item"] for p in res["plan"]["pairs"]] == [IE]  # IE beats BT; Thief's Gloves is never paired by data
    assert [a["item"] for a in res["attached"]][:2] == [IE, BT]  # A already holds a B.F. Sword
    assert res["attached"][0]["add"] == GLOVES


def test_best_pairing_is_exhaustive():
    vals = {tuple(sorted(p)): v for p, v in [((BF, GLOVES), 1.0), ((BF, CLOAK), 0.9), ((GLOVES, ROD), 0.8), ((CLOAK, ROD), 0.1)]}
    total, plan = it._best_pairing([BF, GLOVES, CLOAK, ROD], vals)
    assert round(total, 3) == 1.7 and sorted(plan) == sorted([tuple(sorted((BF, CLOAK))), tuple(sorted((GLOVES, ROD)))])


def test_carousel_puts_completing_components_before_the_guide():
    car = it.carousel_priority(blitz(), "c_x", setdata(), bundle(), match())
    order = [r["component"] for r in car["order"]]
    assert order[:4] == [GLOVES, CLOAK, BF, BELT]  # Gloves / Cloak finish A's IE / BT with the sword on A
    assert car["order"][0]["completes"][0]["item"] == IE and car["order"][0]["guide_rank"] == 1
    assert car["order"][3]["starts"][0]["item"] == WARMOG
    assert [g["component"] for g in car["guide"]] == [GLOVES, BF, BELT]


def test_armory_scores_fit_and_explains_rules():
    res = it.armory_choice([FISH, TG, DUP, GLOVES, "DA_Unknown"], match(), setdata(), bundle(), blitz(), "c_x", components=[BF])
    by = {o["id"]: o for o in res["options"]}
    assert by[FISH]["source"] == "blitz" and by[FISH]["value"] == round(1.0 * 400 / (400 + GAIN_SHRINK_GAMES), 3)
    assert by[TG]["value"] is None and by[TG]["source"] == "rule"
    p = ctx().prior("A")
    assert by[GLOVES]["makes"] == IE and by[GLOVES]["value"] == round(-(p + (-0.6 - p) * 5000 / 5080) + it.BIS_BONUS, 3)
    assert by[DUP]["value"] is None and "乙" in by[DUP]["text"] and "甲" not in by[DUP]["text"]  # A costs 4 > 3
    assert by["DA_Unknown"]["value"] is None
    assert res["pick"] == GLOVES and [o["value"] is None for o in res["options"]][-3:] == [True, True, True]


# ------------------------------------------------------------------ panel


def test_items_state_full_and_degraded():
    st = it.items_state(match(), setdata(), bundle(), blitz(), "m1", components=[GLOVES, CLOAK, BF])
    assert st["available"] and st["target"]["blitz_id"] == "c_x" and st["target"]["metatft_id"] == "m1"
    assert st["as_of"] == {"write": 3, "stage": "3-2", "length_s": 900}
    assert st["carries"][0]["next"][0]["item"] == IE and st["carries"][0]["held"][0]["item"] == BF
    assert st["combine"]["options"] and st["carousel"]["order"] and st["missing"] == []
    json.dumps(st, ensure_ascii=False)

    bare = it.items_state(None, setdata(), None, None, None)
    assert bare["available"] is False and bare["opponents"] == [] and bare["combine"] is None
    assert len(bare["missing"]) == 3 and bare["as_of"] is None
    json.dumps(bare, ensure_ascii=False)

    no_stats = it.items_state(match(), setdata(), None, blitz(), "c_x")
    nxt = no_stats["carries"][0]["next"]
    assert [e["item"] for e in nxt] == [IE, BT, MORELLO] and all(e["value"] == it.BIS_BONUS for e in nxt)  # guide only
    assert any("MetaTFT" in m for m in no_stats["missing"])


def test_set_data_tags_and_associated_traits_classify_items_the_table_lacks():
    sd = setdata()
    sd.items.append(Item(id="DA_NewSetBlade", names={"zh_cn": "新刃"}, kind="completed",
                         tags=["Item.Equippable.Category.Attack", "Item.Burn"]))
    sd.items.append(Item(id="DA_OddlyNamedBadge", names={"zh_cn": "徽章"}, kind="emblem", associated_traits=["DA_TA19"]))
    cl = it.classify("DA_NewSetBlade", sd)
    assert cl["roles"] == ["ad"] and cl["flags"] == ["antiheal"]
    assert it.emblem_trait("DA_OddlyNamedBadge", sd) == "DA_TA19" and it.emblem_trait(EMBLEM, sd) == "DA_TB19"


def test_armory_component_pairs_with_the_components_on_my_units_too():
    """Nothing on the bench, a B.F. Sword on 甲: Gloves / Cloak finish 甲's guide items there."""
    res = it.armory_choice([BELT, CLOAK, GLOVES], match(), setdata(), bundle(), blitz(), "c_x", components=[])
    by = {o["id"]: o for o in res["options"]}
    attached = {(a["add"], a["item"]): a for a in it.combine_options([GLOVES, CLOAK], ctx())["attached"] if a["unit"] == "A"}
    assert by[GLOVES]["value"] == attached[(GLOVES, IE)]["value"] > 0 and by[GLOVES]["makes"] == IE
    assert by[CLOAK]["value"] == attached[(CLOAK, BT)]["value"] > 0
    assert by[GLOVES]["best"]["unit"] == "A" and "甲" in by[GLOVES]["text"] and BF in by[GLOVES]["text"]
    assert by[BELT]["value"] == 0.0
    assert res["pick"] == GLOVES
    # the same sword on the bench instead: the bench pairing gives the same value (one use, not added up)
    bench = it.armory_choice([GLOVES], match([{"id": "A", "star": 2, "items": []}, {"id": "B", "star": 2, "items": []}]),
                             setdata(), bundle(), blitz(), "c_x", components=[BF])
    both = it.armory_choice([GLOVES], match(), setdata(), bundle(), blitz(), "c_x", components=[BF])
    assert both["options"][0]["value"] == bench["options"][0]["value"] == by[GLOVES]["value"]


def test_an_armory_component_finishing_a_special_item_on_a_unit_is_named_not_scored():
    """Gloves on 甲 + offered Gloves = Thief's Gloves (strong MetaTFT gain, special group): worth 0 as on the
    bench, so the Cloak finishing 乙's Bloodthirster is the pick; combine_options' attached agrees."""
    m = match([{"id": "A", "star": 2, "items": [GLOVES]}, {"id": "B", "star": 2, "items": [BF]}, {"id": "C", "star": 1, "items": []}])
    res = it.armory_choice([GLOVES, CLOAK, BELT], m, setdata(), bundle(), blitz(), "c_x", components=[])
    by = {o["id"]: o for o in res["options"]}
    assert by[GLOVES]["value"] == 0.0 and "窃贼手套" in by[GLOVES]["text"] and "甲" in by[GLOVES]["text"]
    assert by[CLOAK]["value"] > 0 and by[CLOAK]["makes"] == BT and res["pick"] == CLOAK
    bench = it.armory_choice([GLOVES], match([{"id": "A", "star": 2, "items": []}]), setdata(), bundle(), blitz(), "c_x",
                             components=[GLOVES])
    assert bench["options"][0]["value"] == by[GLOVES]["value"]
    tg = next(a for a in it.combine_options([GLOVES], ctx(m))["attached"] if a["item"] == TG)
    assert tg["value"] == 0.0 and tg["group"] == "special" and tg["metatft"] is not None

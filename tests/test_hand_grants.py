"""What a picked augment hands over counts from the pick, comps MetaTFT clusters on an augment need it, and the in-game
comp catalog. All fixtures are synthetic (made-up units, traits, items, augments)."""

import json

from cloudpeak.augments import augment_grants
from cloudpeak.catalog import fit_view
from cloudpeak.comps import Lookup, hand_context, item_carriers, score_all, with_granted
from cloudpeak.extstats import cluster_augments, load_bundle, parse_comps
from cloudpeak.models import Augment, Champion, Comp, CompUnit, Item, SetData, Sheets, Trait
from cloudpeak.panel import in_play
from cloudpeak.recommend import Holdings

TRAITS = {"A": ["T_Alpha"], "B": ["T_Alpha"], "C": ["T_Alpha"], "D": ["T_Alpha"], "E": ["T_Beta"], "F": ["T_Beta"],
          "G": ["T_Beta"], "H": ["T_Beta"], "R": ["T_Rare"]}


def augment(aid, desc, traits=(), tags=()):
    return Augment(id=aid, names={"zh_cn": aid[3:]}, desc={"zh_cn": desc}, associated_traits=list(traits), tags=list(tags))


def setdata():
    return SetData(
        set_key="19",
        champions=[Champion(id=k, names={"zh_cn": "单位" + k}, cost=2, traits=t) for k, t in TRAITS.items()]
        + [Champion(id="L", names={"zh_cn": "长名字·全称"}, cost=3, traits=[])],
        traits=[Trait(id="T_Alpha", names={"zh_cn": "阿尔法"}, breakpoints=[2, 4], units=list("ABCD")),
                Trait(id="T_Beta", names={"zh_cn": "贝塔"}, breakpoints=[2, 4], units=list("EFGH")),
                Trait(id="T_Rare", names={"zh_cn": "稀有"}, breakpoints=[2, 7], units=["R"])],
        items=[Item(id="C_Sword", names={"zh_cn": "剑"}, kind="component"),
               Item(id="C_Rod", names={"zh_cn": "杖"}, kind="component"),
               Item(id="I_Blade", names={"zh_cn": "大剑"}, kind="completed", composition=["C_Sword", "C_Sword"]),
               Item(id="I_Mix", names={"zh_cn": "混合"}, kind="completed", composition=["C_Sword", "C_Rod"]),
               Item(id="E_Beta", names={"zh_cn": "贝塔纹章"}, kind="emblem", associated_traits=["T_Beta"])],
        augments=[
            augment("DA_BetaCrown", "获得1个【贝塔纹章】、1个【剑】和1个2星【单位E】。", ["T_Beta"]),
            augment("DA_Later", "在4个回合后，获得1个【单位A】和2个【阿尔法】弈子。", ["T_Alpha"]),
            augment("DA_Tour", "获得【稀有】棱彩任务、3个【稀有】弈子和7金币。 在【(7)稀有】激活时，让友军变强！", ["T_Rare"]),
            augment("DA_Long", "某个效果！获得1个【长名字】。"),
            augment("DA_E_HeroAugment", "获得1个【单位E】。你最强大的那个【单位E】成为一个物理射手。", tags=["Augment.Category.Hero"]),
        ],
    )


def comp(key, units, source="blitz", needs=(), traits=()):
    c = {"key": key, "source": source, "id": key, "name": key, "family": key, "units": [{"id": u, "core": True} for u in units],
            "carries": [units[0]], "main_carry": units[0], "builds": {}, "holders": {}, "item_fit": {}, "traits": list(traits),
            "trait_tiers": {}, "name_traits": list(traits), "augments": [], "augment_tiers": {}, "needs_augments": list(needs),
            "emblem_stats": {}, "unit_picks": {}, "avg_place": 4.5, "games": 100, "place_source": source}
    c["carriers"] = item_carriers(c, None, setdata())
    return c


def test_grants_read_the_cards_own_text():
    sd = setdata()
    by = sd.augment_by_id()
    crown = augment_grants(by["DA_BetaCrown"], sd)
    assert crown["units"] == [{"id": "E", "star": 2, "count": 1}]
    assert crown["emblems"] == [{"item": "E_Beta", "trait": "T_Beta", "count": 1}]
    assert crown["items"] == [{"id": "C_Sword", "count": 1}]
    later = augment_grants(by["DA_Later"], sd)  # "在4个回合后": nothing at the pick
    assert later["units"] == [] and later["trait_units"] == []
    tour = augment_grants(by["DA_Tour"], sd)  # the quest's name is no grant; its breakpoint is what it asks
    assert tour["units"] == [] and tour["trait_units"] == [{"trait": "T_Rare", "count": 3}] and tour["needs"] == {"T_Rare": 7}
    assert augment_grants(by["DA_Long"], sd)["units"] == [{"id": "L", "star": 1, "count": 1}]  # after "！", a name's start


def test_gifts_count_once_unless_read():
    sd = setdata()
    hand = hand_context([{"id": "DA_BetaCrown"}], None, [{"id": "A", "star": 1, "items": []}], sd, stage="2-2")
    assert [e["item"] for e in hand["emblems"]] == ["E_Beta"] and hand["emblems"][0]["from_augment"] == "BetaCrown"
    assert [c["id"] for c in hand["components"]] == ["C_Sword"]
    assert hand["granted_units"][0]["id"] == "E"
    # the bench read with the emblem on it and the sword gone into a completed item on the board: nothing added twice
    hand = hand_context([{"id": "DA_BetaCrown"}], ["E_Beta"], [{"id": "A", "star": 1, "items": ["I_Blade"]}], sd, stage="2-2")
    assert [e["item"] for e in hand["emblems"]] == ["E_Beta"] and hand["components"] == []


def test_granted_unit_is_maybe_held_and_scores():
    sd = setdata()
    held = Holdings(board_counts={"A": 1}, board_star={"A": 1}, near=frozenset({"A"}))
    hand = hand_context([{"id": "DA_BetaCrown"}], None, [{"id": "A", "star": 1, "items": []}], sd, stage="2-2")
    more = with_granted(held, hand)
    assert more.maybe("E") and not held.maybe("E") and more.on_board("A")
    beta = comp("beta", list("EFGH"))
    before = score_all([beta], held, [{"id": "A", "star": 1}], [], sd, hand=hand)[0]
    after = score_all([beta], more, [{"id": "A", "star": 1}], [], sd, hand=hand)[0]
    # the share it owns grows (its points wait for CLASSIFY_MIN_SHARED shared units: one maybe-held unit is not the comp yet)
    assert after["breakdown"]["coverage"]["value"] > before["breakdown"]["coverage"]["value"] == 0
    assert after["breakdown"]["coverage"]["gated"] and after["breakdown"]["coverage"]["shared"] == 0.5
    # a hero augment's unit is held outright, as the missing-carry term counts it
    hero = hand_context([{"id": "DA_E_HeroAugment"}], None, [{"id": "A", "star": 1, "items": []}], sd, stage="2-2")
    x = score_all([beta], held, [{"id": "A", "star": 1}], [], sd, hand=hero)[0]
    assert [o["where"] for o in x["breakdown"]["coverage"]["owned"]] == ["augment"]


def test_quest_needs_its_count():
    sd = setdata()
    hand = hand_context([{"id": "DA_Tour"}], None, [{"id": "R", "star": 1, "items": []}], sd, stage="2-2")
    held = Holdings(board_counts={"R": 1}, board_star={"R": 1})
    x = score_all([comp("rare", ["R", "A"], traits=["T_Rare"])], held, [{"id": "R", "star": 1}], [], sd, hand=hand)[0]
    part = x["breakdown"]["augments"]["augments"][0]["parts"][0]
    assert part["points"] == 0.0 and "(7)稀有" in part["text"]


def test_a_comp_clustered_on_an_augment_needs_it():
    sd = setdata()
    held = Holdings(board_counts={"E": 1}, board_star={"E": 1})
    cands = [comp("metatft:1", list("EFGH"), "metatft", needs=["DA_E_HeroAugment"]), comp("blitz:2", ["E", "A"])]
    hand = hand_context([], None, [{"id": "E", "star": 1, "items": []}], sd, stage="2-2")
    scored = score_all(cands, held, [{"id": "E", "star": 1}], [], sd, hand=hand)
    assert [x["comp"]["key"] for x in in_play(scored)] == ["blitz:2"]
    hand = hand_context([{"id": "DA_E_HeroAugment"}], None, [{"id": "E", "star": 1, "items": []}], sd, stage="2-2")
    scored = score_all(cands, held, [{"id": "E", "star": 1}], [], sd, hand=hand)
    assert {x["comp"]["key"] for x in in_play(scored)} == {"metatft:1", "blitz:2"}
    clus = next(x for x in scored if x["comp"]["key"] == "metatft:1")
    assert any("拿了" in p["text"] for r in clus["breakdown"]["augments"]["augments"] for p in r["parts"])


def test_cluster_augments_from_the_raw_name(tmp_path):
    raw = {"results": {"data": {"cluster_details": {"7": {
        "Cluster": 7, "units_string": "DA_E, DA_F", "traits_string": "DA_Beta_1", "name": [{"name": "DA_F", "type": "unit"}],
        "name_string": "DA_E_HeroAugment, DA_F", "overall": {"count": 100, "avg": 4.0}, "builds": []}}}}}
    assert cluster_augments(raw["results"]["data"]["cluster_details"]["7"], ["DA_F"]) == ["DA_E_HeroAugment"]
    assert parse_comps(raw)[0]["augments"] == ["DA_E_HeroAugment"]
    # a bundle written before the field existed gets it from the raw document of the same sync
    (tmp_path / "comps-pbe.json").write_text(json.dumps(raw), encoding="utf-8")
    (tmp_path / "bundle-19.json").write_text(json.dumps({"source": "metatft-pbe", "comps": [{"id": "7", "units": ["DA_E"]}],
                                                         "unit_items": None}), encoding="utf-8")
    assert load_bundle("19", tmp_path)["comps"][0]["augments"] == ["DA_E_HeroAugment"]


def test_fit_follows_the_scores():
    sd = setdata()
    sheets = Sheets(set_key="19", comps=[Comp(id="ac1", name="阿尔法速推", units=[CompUnit(id="A"), CompUnit(id="B")], tier="A")])
    held = Holdings(board_counts={"A": 1}, board_star={"A": 1})
    scored = score_all([comp("blitz:x", ["A", "C"])], held, [{"id": "A", "star": 1}], [], sd)
    fit = fit_view(scored, held, sheets)
    assert fit["blitz:x"]["rank"] == 1 and fit["blitz:x"]["on"] == 1 and fit["blitz:x"]["of"] == 2
    assert fit["academy:ac1"] == {"rank": None, "on": 1, "maybe": 0, "of": 2, "items": None, "uses": [], "needs": [], "playable": True}


def test_lookup_composition_used_for_gifts():
    assert Lookup(setdata()).composition("I_Mix") == ["C_Sword", "C_Rod"]

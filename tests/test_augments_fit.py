"""Augment comp fit against the target comp: stale MetaTFT links, guide letters checked against the
guide's title, the fit cap, hero augments on the comp's carry.

All fixtures are synthetic (made-up ids and names)."""

import json

import pytest

from cloudpeak.augments import (
    BLITZ_LIST_BONUS,
    COMP_TIER_WEIGHT,
    FIT_CAP,
    HERO_CARRY_IN_TARGET,
    HERO_IN_TARGET,
    LETTER_OFFSET,
    augments_state,
    guide_fit,
    load_comp_guides,
    parse_comp_guides,
    resolve_target,
    target_carries,
)
from cloudpeak.models import Augment, AugmentMatch, AugmentNote, Champion, Comp, CompUnit, Offer, SetData, Sheets, Trait


def _aug(aid, rounds=("2-1",), tags=(), name=None, desc=""):
    return Augment(id=aid, names={"zh_cn": name or aid}, tier="gold", rounds=list(rounds), tags=list(tags), desc={"zh_cn": desc})


def make_setdata():
    augs = [
        _aug("Y_Generic", name="通用S"),
        _aug("Y_CompPick", name="阵容专属"),
        _aug("Y_Bad", name="D卡"),
        _aug("Y_Filler", name="填充"),
        _aug("V_Carry_HeroAugment", tags=["Augment.Category.Hero"], name="主C英雄卡"),
        _aug("V_Tank_HeroAugment", tags=["Augment.Category.Hero"], name="前排英雄卡"),
    ]
    champs = [
        Champion(id="V_Carry", names={"zh_cn": "主C", "en_us": "Zed"}, cost=4, traits=["T_Blade"]),
        Champion(id="V_Tank", names={"zh_cn": "前排", "en_us": "Braum"}, cost=2, traits=["T_Wall"]),
        Champion(id="V_Mid", names={"zh_cn": "中排", "en_us": "Kaisa"}, cost=3, traits=["T_Blade"]),
        Champion(id="V_Other", names={"zh_cn": "别的", "en_us": "Lux"}, cost=1, traits=["T_Wall"]),
    ]
    traits = [
        Trait(id="T_Blade", names={"zh_cn": "刀锋", "en_us": "Blademaster"}, breakpoints=[2]),
        Trait(id="T_Wall", names={"zh_cn": "壁垒", "en_us": "Bastion"}, breakpoints=[2]),
    ]
    return SetData(set_key="99", augments=augs, champions=champs, traits=traits)


def make_sheets():
    return Sheets(set_key="99", augment_notes={
        "Y_Generic": AugmentNote(rating="S", stages={"2-1": "S"}),
        "Y_CompPick": AugmentNote(rating="B", stages={"2-1": "B"}),
        "Y_Bad": AugmentNote(rating="D", stages={"2-1": "D"}),
        "Y_Filler": AugmentNote(rating="A", stages={"2-1": "A"}),
    })


def make_blitz(link="427001"):
    """One Blitz comp whose MetaTFT link names a cluster id the MetaTFT cache no longer has."""
    return {"comps": [
        {"id": "c_blade", "slug": "blade", "name_ids": ["T_Blade", "V_Carry"], "carry_units": ["V_Carry"],
         "units": [{"id": u} for u in ("V_Carry", "V_Tank", "V_Mid")], "traits": [{"id": "T_Blade", "tier": 1}],
         "augments": ["Y_CompPick"], "stats": {"avg_placement": 4.0, "nb_games": 1000},
         "metatft": {"id": link, "overlap": 1.0}},
    ]}


def make_bundle():
    return {"comps": [
        {"id": "429001", "units": ["V_Carry", "V_Tank", "V_Mid"], "traits": ["T_Blade_1"], "name_parts": ["T_Blade", "V_Carry"],
         "avg_place": 4.1, "games": 9000, "builds": []},
        {"id": "429002", "units": ["V_Other", "V_Tank"], "traits": ["T_Wall_1"], "name_parts": ["T_Wall", "V_Other"],
         "avg_place": 4.5, "games": 4000, "builds": []},
    ], "comp_augment_tiers": {"429001": {"Y_CompPick": "S"}}}


def _offer(*ids):
    return Offer(options=[AugmentMatch(augment_id=i, score=100.0, ocr_text=i, box=(n * 900.0, 0, n * 900.0 + 400, 60)) for n, i in enumerate(ids)])


def _parts(card):
    return {p["key"]: p["value"] for p in card["breakdown"]}


def test_a_stale_blitz_link_is_replaced_by_the_metatft_comp_with_the_same_units():
    sd, bundle = make_setdata(), make_bundle()
    t = resolve_target("c_blade", bundle, make_blitz(), None, sd)
    assert t["metatft"]["id"] == "429001" and t["metatft_via"] == "overlap"
    assert resolve_target("c_blade", bundle, make_blitz(link="429001"), None, sd)["metatft_via"] == "link"
    # the other way round: a MetaTFT target finds the Blitz comp by units when no Blitz link points at it
    m = resolve_target("429001", bundle, make_blitz(), None, sd)
    assert m["blitz"]["id"] == "c_blade" and m["metatft_via"] == "id"


def test_a_strong_comp_signal_turns_a_b_card_above_a_generic_s_but_never_a_d_card():
    sd, sh, bundle, blitz = make_setdata(), make_sheets(), make_bundle(), make_blitz()
    st = augments_state(_offer("Y_Generic", "Y_CompPick", "Y_Bad"), {"stage": "1-4"}, None, sd, sh, bundle, blitz, "c_blade")
    cards = {c["id"]: c for c in st["cards"]}
    comp = _parts(cards["Y_CompPick"])
    assert comp["comp_tier"] == pytest.approx(COMP_TIER_WEIGHT * LETTER_OFFSET["S"])
    assert comp["comp_list_blitz"] == BLITZ_LIST_BONUS
    assert cards["Y_CompPick"]["total"] == pytest.approx(LETTER_OFFSET["B"] + LETTER_OFFSET["S"] + BLITZ_LIST_BONUS)
    assert st["pick"]["id"] == "Y_CompPick"  # B + in-comp S + Blitz list (-0.40) beats a generic S (-0.30)
    assert "阵容" in st["pick"]["reason"]
    assert st["target"]["linked"]["metatft"] == "429001" and st["target"]["linked"]["metatft_via"] == "overlap"
    # every comp source on a D card (in-comp S, Blitz list, Academy list: -0.50) stops at the cap and stays below the generic S
    bundle["comp_augment_tiers"]["429001"]["Y_Bad"] = "S"
    blitz["comps"][0]["augments"].append("Y_Bad")
    sh.comps = [Comp(id="blade_guide", name="刀锋", units=[CompUnit(id=u) for u in ("V_Carry", "V_Tank", "V_Mid")], augments=["Y_Bad"])]
    st2 = augments_state(_offer("Y_Generic", "Y_Bad"), {"stage": "1-4"}, None, sd, sh, bundle, blitz, "c_blade")
    bad = st2["cards"][1]
    p = _parts(bad)
    assert p["comp_list_academy"] < 0
    assert p["fit_cap"] == pytest.approx(-FIT_CAP - (p["comp_tier"] + p["comp_list_blitz"] + p["comp_list_academy"]))
    assert bad["total"] == pytest.approx(LETTER_OFFSET["D"] - FIT_CAP)
    assert st2["pick"]["id"] == "Y_Generic"
    json.dumps(st)


def test_a_guide_counts_only_when_its_title_names_the_comp():
    sd, sh, bundle, blitz = make_setdata(), make_sheets(), make_bundle(), make_blitz()
    named = {"429001": {"title": "ZED > Blademaster > Lvl 8 push", "distance": 0.2, "tiers": {"Y_CompPick": "A"}}}
    st = augments_state(_offer("Y_Generic", "Y_CompPick"), {"stage": "1-4"}, None, sd, sh, bundle, blitz, "c_blade", comp_guides=named)
    assert _parts(st["cards"][1])["comp_tier"] == pytest.approx(LETTER_OFFSET["A"])  # the guide's letters replace the bundle's
    assert st["target"]["guide"]["fit"] == "named" and "点名" in st["target"]["guide"]["note"]
    # the guide's carry is only a unit somewhere in the comp, not in its name: MetaTFT hung it on the nearest cluster
    loose = {"429001": {"title": "KAISA > Bastion > Lvl 7 reroll", "distance": 0.47, "tiers": {"Y_CompPick": "S"}}}
    st2 = augments_state(_offer("Y_Generic", "Y_CompPick"), {"stage": "1-4"}, None, sd, sh, bundle, blitz, "c_blade", comp_guides=loose)
    p = _parts(st2["cards"][1])
    assert "comp_tier" not in p and p["comp_tier_loose"] == 0.0
    assert any("不是这套的" in m for m in st2["missing"])
    assert guide_fit(loose["429001"], bundle["comps"][0], sd)["fit"] == "loose"


def test_guides_are_parsed_with_title_and_distance_and_loaded_from_the_cache(tmp_path):
    doc = {"results": {"429001": {"augments": [{"id": "Y_CompPick", "tier": "s"}], "source_title": "ZED > Blademaster", "distance": 0.18056},
                       "429009": {"augments": [], "source_title": "EMPTY"}}}
    parsed = parse_comp_guides(doc)
    assert parsed == {"429001": {"title": "ZED > Blademaster", "tiers": {"Y_CompPick": "S"}, "distance": 0.181}}
    (tmp_path / "comp-augment-tiers-pbe.json").write_text(json.dumps(doc), encoding="utf-8")
    assert load_comp_guides(tmp_path) == parsed
    assert load_comp_guides(tmp_path, queue="1100") is None


def test_a_hero_augment_on_the_comps_carry_counts_more_than_one_on_another_unit():
    sd, sh, bundle, blitz = make_setdata(), make_sheets(), make_bundle(), make_blitz()
    target = resolve_target("c_blade", bundle, blitz, sh, sd)
    assert target_carries(target, sd) == {"V_Carry"}
    st = augments_state(_offer("V_Carry_HeroAugment", "V_Tank_HeroAugment"), {"stage": "1-4"}, None, sd, sh, bundle, blitz, "c_blade")
    carry, tank = (_parts(c) for c in st["cards"])
    assert carry["hero_carry"] == HERO_CARRY_IN_TARGET and "hero_target" not in carry
    assert tank["hero_target"] == HERO_IN_TARGET
    assert st["pick"]["id"] == "V_Carry_HeroAugment"
    assert [c["name"] for c in st["target"]["carries"]] == ["主C"]


def test_the_comp_ranking_card_and_recommend_block_take_in_comp_letters_only_from_a_guide_about_the_comp():
    """The augment block dropped a loose guide's letters while the comp ranking's hand term still gave
    W_AUG_LISTED for them and the comp card still marked them S / A."""
    from cloudpeak.compcard import comp_card
    from cloudpeak.comps import W_AUG_LISTED, Lookup, augments_early, candidates, hand_context, score_all
    from cloudpeak.recommend import holdings, recommend_state

    sd, bundle = make_setdata(), make_bundle()
    loose = {"429001": {"title": "KAISA > Bastion > Lvl 7 reroll", "distance": 0.47, "tiers": {"Y_CompPick": "S"}}}
    named = {"429001": {"title": "ZED > Blademaster > Lvl 8 push", "distance": 0.2, "tiers": {"Y_CompPick": "A"}}}
    lk = Lookup(sd)
    hand = hand_context(["Y_CompPick"], [], [], lk, stage="3-2")

    def listed(guides):
        c = next(c for c in candidates(bundle, None, lk, guides) if c["key"] == "metatft:429001")
        x = next(x for x in score_all([c], holdings({"units": {}}, []), [], [], lk, hand=hand))
        return c, [p for r in x["breakdown"]["augments"]["augments"] for p in r["parts"] if p["key"] == "listed"]

    c, parts = listed(loose)
    assert c["augment_tiers"] == {} and c["guide"]["fit"] == "loose" and parts == []
    c, parts = listed(named)
    # at 3-2 an augment weighs as a built item early (``comps.augments_early``: twice up to 4-1)
    assert c["augment_tiers"] == {"Y_CompPick": "A"} and [p["points"] for p in parts] == [W_AUG_LISTED * augments_early("3-2")]
    c, parts = listed(None)  # no guides file: the bundle's letters, unchecked
    assert c["augment_tiers"] == {"Y_CompPick": "S"} and c["guide"] is None and len(parts) == 1
    card = comp_card("metatft:429001", sd, metatft=bundle, comp_guides=loose)
    assert all(a["metatft_tier"] is None for a in card["augments"]) and any("不是这套的" in n for n in card["notes"])
    assert next(a for a in comp_card("metatft:429001", sd, metatft=bundle, comp_guides=named)["augments"])["metatft_tier"] == "A"
    rec = recommend_state(holdings({"units": {}}, [{"id": "V_Carry", "star": 1}]), bundle, sd, comp_guides=loose)
    row = next(r for r in rec["comps"] if r["key"] == "metatft:429001")
    assert row["augment_tiers"] == []

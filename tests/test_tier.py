"""S first (Ray, 2026-11-30: "绝对是优先玩S级阵容的 ... 如果不是特别胡，或者海克斯定死了要玩什么"): the comps' tiers
(comps.candidates), the exceptions (comps.fixed_reasons), the ranking (panel._values / in_play), what the pick says
(panel.pick_reasons / tier_view / over_tier). Synthetic data (tests/test_items_match.py's set)."""

from cloudpeak.comps import candidates, hand_context, score_all
from cloudpeak.models import Comp, CompUnit, Sheets
from cloudpeak.panel import EARLY_TIER_STEP, _values, in_play, over_tier, pick_reasons, tier_view
from cloudpeak.recommend import holdings

from test_items_match import bcomp, bunit, setdata


def blitz(tier_ad=2, tier_ap=1):
    """ad: an A-tier comp (carry Ad, 无尽 its core item on 80 % of its boards); ap: an S-tier comp (carry Ap)."""
    ad = bcomp("ad", [bunit("Ad", ["IE", "DB", "LW"]), bunit("Tk"), bunit("Fx"), bunit("Gx"), bunit("Hx")], ["Ad"], avg=4.0,
               items_stats=[{"id": "IE", "pick_rate": 0.8, "avg_placement": 3.7, "nb_games": 800, "holders": [{"id": "Ad", "pick_rate": 0.95}]}])
    ap = bcomp("ap", [bunit("Ap", ["Cap"]), bunit("Ix"), bunit("Tk"), bunit("Hx"), bunit("Fx")], ["Ap"], avg=4.0)
    ad["stats"]["tier"], ap["stats"]["tier"] = tier_ad, tier_ap
    return {"comps": [ad, ap]}


def scored(board, stage, bench=(), picks=(), comps=None):
    sd = setdata()
    hand = hand_context(list(picks), list(bench), board, sd, stage=stage)
    star = {u["id"]: u["star"] for u in board}
    held = holdings({"units": {}}, board)
    return score_all(candidates(None, comps or blitz(), sd), held, board, [], sd, hand=hand), star


def u(uid, star=1, items=()):
    return {"id": uid, "star": star, "items": list(items)}


def test_each_comp_carries_its_tier_by_statistics():
    sd = setdata()
    cands = {c["key"]: c for c in candidates(None, blitz(), sd)}
    assert (cands["blitz:ad"]["tier"], cands["blitz:ad"]["tier_source"]) == ("A", "blitz") and cands["blitz:ap"]["tier"] == "S"
    meta = {"comps": [{"id": "m", "units": ["Gx", "Hx", "Ix"], "name_parts": ["Gx"], "games": 900, "avg_place": 4.0, "builds": []}],
            "comp_augment_tiers": {}}
    m = next(c for c in candidates(meta, blitz(), sd) if c["key"] == "metatft:m")
    assert (m["tier"], m["tier_source"]) == ("S", "metatft_avg")  # it places like the S comp (both 4.0: the cut is half way)


def test_early_an_s_comp_ranks_above_a_better_fitting_a_comp_unless_an_exception_holds():
    # three units of ad on the board at 2-1: ad fits better, ap is S
    sc, star = scored([u("Ad"), u("Tk"), u("Gx")], "2-1")
    vals, order = _values(sc, star, 0.05)
    assert [x["comp"]["key"] for x in order] == ["blitz:ap", "blitz:ad"] and {x["comp"]["key"] for x in in_play(order)} == {"blitz:ap", "blitz:ad"}
    assert vals["blitz:ap"] - vals["blitz:ad"] > EARLY_TIER_STEP - 1
    # a lucky start: ad's carry 2-star, its core item craftable, my board ad's (3 of my 4 units)
    sc, star = scored([u("Ad", 2), u("Tk"), u("Gx"), u("Ix")], "2-1", bench=["Sword", "Bow"])
    ad = next(x for x in sc if x["comp"]["key"] == "blitz:ad")
    assert [f["kind"] for f in ad["fixed"]] == ["lucky"] and ad["fixed"][0]["text"] == "特别胡：主C 单位Ad 2★、核心装 无尽能合、场上 3/4 是这套"
    assert _values(sc, star, 0.05)[1][0]["comp"]["key"] == "blitz:ad"
    # not lucky without the core item (no components for it)
    sc, star = scored([u("Ad", 2), u("Tk"), u("Gx"), u("Ix")], "2-1")
    assert not next(x for x in sc if x["comp"]["key"] == "blitz:ad")["fixed"] and _values(sc, star, 0.05)[1][0]["comp"]["key"] == "blitz:ap"


def test_from_3_1_the_tier_only_decides_between_comps_that_fit_alike():
    # the same board at 3-2: a tier step is the switch margin, and ad's three units are worth more than that
    sc, star = scored([u("Ad"), u("Tk"), u("Gx")], "3-2")
    vals, order = _values(sc, star, 0.05)
    assert order[0]["comp"]["key"] == "blitz:ad" and in_play(order)[0]["comp"]["key"] == "blitz:ad"
    # the two alike on the board (Tk and Fx are in both): ap, the S comp, first
    sc, star = scored([u("Tk"), u("Fx")], "3-2", comps=blitz())
    assert _values(sc, star, 0.05)[1][0]["comp"]["key"] == "blitz:ap"


def test_the_reasons_say_s_and_an_exception_first_and_the_suggestion_says_what_put_it_above_a_better_tier():
    sc, star = scored([u("Ad", 2), u("Tk"), u("Gx"), u("Ix")], "2-1", bench=["Sword", "Bow"])
    vals, order = _values(sc, star, 0.05)
    ad, ap = (next(x for x in sc if x["comp"]["key"] == k) for k in ("blitz:ad", "blitz:ap"))
    assert pick_reasons(ap)["good"][0] == {"key": "tier", "text": "S 级（按统计）"}
    assert pick_reasons(ad)["good"][0]["key"] == "fixed" and pick_reasons(ad)["good"][0]["text"].startswith("特别胡：")
    ot = over_tier(ad, order, vals, star, None)
    assert ot["tier"] == "S" and ot["than"] == ap["comp"]["name"] and ot["text"].startswith("特别胡：")
    assert over_tier(ap, order, vals, star, None) is None  # nothing better than S
    # from 3-1 the terms it scores higher on
    sc, star = scored([u("Ad"), u("Tk"), u("Gx")], "3-2")
    vals, order = _values(sc, star, 0.05)
    ad = next(x for x in sc if x["comp"]["key"] == "blitz:ad")
    assert over_tier(ad, order, vals, star, None)["text"].startswith("场上已有的它的棋子更多")


def test_an_augment_of_the_comps_hero_or_trait_fixes_it_and_a_listed_one_does_not():
    from cloudpeak.comps import Lookup, fixed_reasons

    sd = setdata()
    comp = next(c for c in candidates(None, blitz(), sd) if c["key"] == "blitz:ap")
    held = holdings({"units": {}}, [])
    bd = {"core_item": {"points": 0.0, "item": None}, "augments": {"augments": [
        {"name": "英雄之力", "points": 0.12, "parts": [{"key": "hero", "points": 0.12}]},
        {"name": "常见搭配", "points": 0.06, "parts": [{"key": "listed", "points": 0.06}]},
        {"name": "要五个", "points": 0.0, "parts": [{"key": "trait", "points": 0.0}]}]}}
    assert fixed_reasons(comp, held, bd, [], 0, Lookup(sd)) == [{"kind": "augment", "text": "海克斯定死：「英雄之力」"}]


def test_the_expert_tier_is_shown_beside_the_statistic_one():
    sd = setdata()
    ad = next(c for c in candidates(None, blitz(), sd) if c["key"] == "blitz:ad")
    sheets = Sheets(set_key="19", comps=[Comp(id="g", name="指南", tier="S", style="", units=[CompUnit(id=x) for x in ("Ad", "Tk", "Fx", "Gx")])])
    assert tier_view(ad, sheets, None) == {"tier": "A", "source": "blitz", "expert": "S"}
    assert tier_view(ad, None, None) == {"tier": "A", "source": "blitz", "expert": None}

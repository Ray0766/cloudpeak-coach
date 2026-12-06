"""Units picked augments hand over or promise, which the augment's text cannot name (Ray, 2026-11-30: "一定会给一个3星的
海克斯，都是应该有对应的带这个3星的弈子的阵容"; 金色星光秀: a random 1-cost unit at 2 stars, six more copies at 3-1): read from
the client-log ledger's ``augment_units`` (``comps.augment_units``; which unit it was is the ledger's to say), the unit
held, a comp with it scores one owned unit (two as its carry / named unit), and certain to be 3-star on a comp built on it
the augment fixes that comp (``fixed_reasons``: 海克斯定死, above a better tier early). Synthetic data (test_tier's set)."""

from cloudpeak.comps import PROMISE_CORE, PROMISE_MAIN, W_AUG_HERO, augment_units, candidates, hand_context, score_all
from cloudpeak.panel import _values
from cloudpeak.recommend import holdings

from test_items_match import setdata
from test_tier import blitz

STAR = "DA_StarOfTheShow"


def match(rows):
    return {"ledger": {"augment_units": rows, "units": {}}, "me": {"board": []}}


def test_the_ledgers_rows_are_read_and_a_unit_not_in_the_set_is_left_out():
    sd = setdata()
    rows = augment_units(match([{"augment": STAR, "unit": "Ad", "star_now": 2, "star_final": 3, "final_by": "3-1", "certain": True},
                                {"augment": STAR, "unit": "Nobody", "star_now": 2}]), sd)
    assert rows == [{"augment": STAR, "augment_name": STAR, "unit": "Ad", "name": "单位Ad", "star_now": 2, "star_final": 3,
                     "final_by": "3-1", "certain": True}]
    assert augment_units(match(None), sd) == [] and augment_units({"ledger": {}}, sd) == [] and augment_units(None, sd) == []


def scored(rows, board, stage="2-1"):
    sd = setdata()
    hand = hand_context([{"id": STAR}], [], board, sd, stage=stage, promised=augment_units(match(rows), sd))
    star = {u["id"]: u["star"] for u in board}
    return score_all(candidates(None, blitz(), sd), holdings({"units": {}}, board), board, [], sd, hand=hand), star


def by(sc, key):
    return next(x for x in sc if x["comp"]["key"] == key)


def test_a_certain_three_star_unit_fixes_the_comp_built_on_it_above_a_better_tier():
    board = [{"id": "Tk", "star": 1, "items": []}, {"id": "Fx", "star": 1, "items": []}]
    sc, star = scored([{"augment": STAR, "unit": "Ad", "star_now": 2, "star_final": 3, "final_by": "3-1", "certain": True}], board)
    ad, ap = by(sc, "blitz:ad"), by(sc, "blitz:ap")
    assert ad["fixed"] == [{"kind": "augment", "promised": True, "text": f"海克斯定死：「{STAR}」必出三星 单位Ad"}] and not ap["fixed"]
    part = ad["breakdown"]["augments"]["augments"][0]["parts"][0]
    # its main carry, certain: PROMISE_MAIN before 4-1, not weighed by the augments' early factor
    assert part["key"] == "promised" and part["role"] == "main_carry" and part["points"] == PROMISE_MAIN
    assert "必出3星单位Ad是这套的主C（3-1 三星）" in part["text"]
    assert ad["breakdown"]["carry"]["held"]
    assert _values(sc, star, 0.05)[1][0]["comp"]["key"] == "blitz:ad"  # the A comp above the S comp (ap)


def test_a_unit_the_comp_is_not_built_on_or_not_certain_counts_without_fixing():
    board = [{"id": "Fx", "star": 1, "items": []}]
    # Tk is in both comps, a core unit of each, neither's carry: PROMISE_CORE each, no exception, the S comp first
    sc, star = scored([{"augment": STAR, "unit": "Tk", "star_now": 2, "star_final": 3, "certain": True}], board)
    assert all(not x["fixed"] and x["breakdown"]["augments"]["augments"][0]["parts"][0]["points"] == PROMISE_CORE for x in sc)
    assert _values(sc, star, 0.05)[1][0]["comp"]["key"] == "blitz:ap"
    # the carry, but not certain to reach 3 stars (值得等待 before its copies): counted twice, no exception
    sc, _ = scored([{"augment": STAR, "unit": "Ad", "star_now": 1, "star_final": 3, "certain": False}], board)
    ad = by(sc, "blitz:ad")
    assert not ad["fixed"] and ad["breakdown"]["augments"]["augments"][0]["parts"][0]["key"] == "promised"


def test_a_unit_an_augment_hands_over_for_a_trait_counts_only_where_that_trait_is_the_vertical():
    """巨星能量 hands over 莉莉娅 (K/DA and 护卫) for K/DA: on the bench it counts for a K/DA comp, not for 护卫 · 贾克斯
    (granted_units' need_trait; augplay.comp_plays vertical). test_comps' set: C is 阿尔法 and 贝塔, b3 plays 贝塔 to its
    second breakpoint, b1 only at its first."""
    from cloudpeak.comps import score_comp, with_granted

    from test_comps import BLITZ, META
    from test_hand import setdata as hand_set

    sd = hand_set()
    by = {c["key"]: c for c in candidates(META, BLITZ, sd)}
    board = [{"id": "G", "star": 1, "items": []}]
    for need, b1_has in ((None, True), ("T_Beta", False)):
        hand = hand_context([], [], board, sd, stage="2-1")
        hand["granted_units"] = [{"id": "C", "name": "单位C", "star": 1, "count": 1, "augment": "X", "augment_name": "X", "need_trait": need}]
        held = with_granted(holdings({"units": {}}, board), hand)
        owned = lambda key: {o["id"] for o in score_comp(by[key], held, board, [], sd, hand=hand)["breakdown"]["coverage"]["owned"]}  # noqa: E731
        assert ("C" in owned("blitz:b1")) == b1_has and "C" in owned("blitz:b3")


def test_an_augment_that_fixes_a_comp_switches_the_target_at_once_and_says_why():
    from cloudpeak.panel import TargetHold, hold_target

    def entry(key, score, fixed=()):
        return {"comp": {"key": key, "id": key, "name": key, "family": key, "signature": [], "source": "metatft", "levelling": "",
                         "avg_place": 4.0, "games": 1000, "place_source": "metatft", "units": [{"id": key}]},
                "score": score, "why": "", "fixed": list(fixed), "early": False}
    p, q = entry("p", 0.50), entry("q", 0.40)
    h, _ = hold_target(TargetHold(), [p, q], {}, 1, ("write", 1), 0.05, 2)
    assert h.key == "p"
    q2 = entry("q", 0.40, [{"kind": "augment", "promised": True, "text": f"海克斯定死：「{STAR}」必出三星 q"}])
    h, lead = hold_target(h, [p, q2], {}, 1, ("write", 1), 0.05, 2)  # the same round: no judgement due, still at once
    assert h.key == "q" and h.why == "augment" and lead["changed"]["why"] == "augment"


def test_a_certain_three_star_no_comp_carries_is_said():
    from cloudpeak.panel import promise_note

    sd = setdata()
    cands = candidates(None, blitz(), sd)
    hand = {"augment_units": [{"augment": STAR, "unit": "Fx", "name": "单位Fx", "star_now": 2, "star_final": 3, "certain": True}]}
    assert promise_note(hand, cands, sd) == "三星单位Fx不在任何阵容的主C位 → 前中期单位Fx三星当主C，按某羁绊找后期阵容"
    assert promise_note({"augment_units": [dict(hand["augment_units"][0], unit="Ad", name="单位Ad")]}, cands, sd) is None
    assert promise_note({"augment_units": [dict(hand["augment_units"][0], certain=False)]}, cands, sd) is None

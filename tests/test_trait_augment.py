"""A trait's own augment turns the suggestion to the comps built on that trait (Ray, 2026-11-30: "这合理吗，kda的专属强化你
推荐玩护卫" - 巨星能量 is K/DA's, and 莉莉娅, which it hands over, is K/DA and 护卫): a comp whose main trait it is (``comps.
main_traits``) gets the trait's credit and is fixed by it (海克斯定死), one that plays the trait beside another main
trait gets half and is not fixed; and while no comp is chosen the offer card of such an augment is not judged by the
target it would replace (``view._turn_fixes``: no 「目标阵容和场上都没有 X」, no 建议刷新). Synthetic data (test_comps' comps on test_hand's set, which has 贝塔之力)."""

from cloudpeak.comps import AUG_TRAIT_MINOR, W_AUG_TRAIT, candidates, hand_context, main_traits, score_all
from cloudpeak.recommend import holdings
from cloudpeak.view import _fixed_reroll, _turn_fixes

from test_comps import BLITZ, META
from test_hand import setdata


def test_the_augment_fixes_the_comps_built_on_its_trait_and_gives_half_where_the_trait_is_only_beside():
    sd = setdata()
    cands = candidates(META, BLITZ, sd)
    by = {c["key"]: c for c in cands}
    assert main_traits(by["blitz:b1"], sd) == {"T_Alpha"} and main_traits(by["metatft:m3"], sd) == {"T_Beta"}
    board = [{"id": "G", "star": 1, "items": []}]
    hand = hand_context([{"id": "AUG_Beta"}], [], board, sd, stage="2-1")
    sc = {x["comp"]["key"]: x for x in score_all(cands, holdings({"units": {}}, board), board, [], sd, hand=hand)}
    early = sc["blitz:b1"]["breakdown"]["augments"]["early"]
    b1 = sc["blitz:b1"]["breakdown"]["augments"]["augments"][0]["parts"][0]
    assert b1["key"] == "trait" and not b1["fixes"] and b1["points"] == round(W_AUG_TRAIT * AUG_TRAIT_MINOR * early, 4)
    assert "只是副羁绊" in b1["text"] and not sc["blitz:b1"]["fixed"]
    m3 = sc["metatft:m3"]["breakdown"]["augments"]["augments"][0]["parts"][0]
    assert m3["fixes"] and m3["points"] == round(W_AUG_TRAIT * early, 4) and "主羁绊" in m3["text"]
    assert sc["metatft:m3"]["fixed"] == [{"kind": "augment", "text": "海克斯定死：「贝塔之力」"}]


def test_an_offer_card_that_fixes_another_comp_early_is_not_judged_by_the_current_target():
    turn = {"key": "k", "name": "K/DA · 妮蔻", "same": False, "fixed": ["海克斯定死：「巨星能量」"], "early": True, "chosen": False}
    assert _turn_fixes(turn, "巨星能量")
    assert not _turn_fixes(dict(turn, chosen=True), "巨星能量")  # a comp locked or pinned: judged by it as before
    assert not _turn_fixes(dict(turn, early=False), "巨星能量") and not _turn_fixes(dict(turn, same=True), "巨星能量")
    assert not _turn_fixes(dict(turn, fixed=["特别胡：主C X 2★"]), "巨星能量")  # fixed by something else
    r = _fixed_reroll({"advice": "reroll", "verdict": "建议刷新", "text": "比随机一张差", "left": 1}, turn)
    assert r["advice"] == "keep" and r["text"] == "它定死「K/DA · 妮蔻」：不拿现在的目标比" and r["left"] == 1
    assert _fixed_reroll({"advice": "free", "text": "x"}, turn) == {"advice": "free", "text": "x"}


def test_a_trait_augment_picked_leaves_only_the_comps_built_on_its_trait_to_suggest():
    """Ray 2026-11-30: 专属强化只可能玩对应阵容 - with 巨星能量 picked, the play table (augplay) asks for K/DA as the
    vertical (hand's vertical_traits); a comp not built on it carries ``off_trait`` and is not suggested while one built on
    it is left (panel.playable_now), whatever its tier."""
    from cloudpeak.comps import Lookup, _vertical_traits
    from cloudpeak.panel import playable_now

    assert _vertical_traits([{"id": "DA_KDA19_StarPower"}], Lookup(setdata())) == ["DA_KDA19"]
    assert _vertical_traits([{"id": "AUG_Gold"}], Lookup(setdata())) == []
    s = {"comp": {"key": "s", "tier": "S"}, "needs": [], "off_trait": ["K/DA"]}
    k = {"comp": {"key": "k", "tier": "C"}, "needs": [], "off_trait": []}
    h = {"comp": {"key": "h", "tier": "S"}, "needs": ["HERO"], "off_trait": []}
    assert [x["comp"]["key"] for x in playable_now([s, k, h])] == ["k"]
    assert [x["comp"]["key"] for x in playable_now([s, h])] == ["s"]  # none built on it: the others stay

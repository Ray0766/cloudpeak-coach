"""The main carry's core item and the early board (2026-11-30: a game's target was 主宰 · 奥拉夫 from 1-2 on one 奥拉夫,
without 羊刀): comps.core_item / core_item_term, the early gate on coverage in comps.score_comp, panel.in_play,
panel.pick_reasons / core_need_text. Synthetic data (tests/test_items_match.py's set: 无尽 = 大剑 + 弓)."""

from cloudpeak.comps import (
    CLASSIFY_MIN_SHARED,
    CORE_ITEM_SHARE,
    PRIOR_GAMES,
    UNITS_COUNT_FROM,
    W_STRENGTH,
    candidates,
    core_item,
    core_item_term,
    hand_context,
    held_items,
    score_all,
)
from cloudpeak.panel import core_need_text, in_play, pick_reasons
from cloudpeak.recommend import holdings
from cloudpeak.view import view_state

from test_items_match import bcomp, bunit, setdata


def ad_comp(ie_share=0.8, ie_on_carry=0.95, ie_avg=3.7, avg=4.0, games=1000):
    """An AD comp whose carry Ad builds 无尽 / 死亡之刃 / 轻语; 无尽 on ``ie_share`` of its boards, Ad holding
    ``ie_on_carry`` of the copies."""
    return bcomp("ad", [bunit("Ad", ["IE", "DB", "LW"]), bunit("Tk", ["Plate"]), bunit("Fx"), bunit("Gx"), bunit("Hx")], ["Ad", "Tk"],
                 avg=avg, games=games, items_stats=[
                     {"id": "IE", "pick_rate": ie_share, "avg_placement": ie_avg, "nb_games": int(games * ie_share),
                      "holders": [{"id": "Ad", "pick_rate": ie_on_carry}]},
                     {"id": "DB", "pick_rate": 0.4, "avg_placement": 3.9, "nb_games": int(games * 0.4), "holders": [{"id": "Ad", "pick_rate": 0.9}]}])


def cand(**kw):
    return candidates(None, {"comps": [ad_comp(**kw)]}, setdata())[0]


def test_the_core_item_is_the_carrys_most_held_build_item_and_costs_what_the_comps_boards_without_it_lose():
    c = cand()
    k = c["core_item"]
    assert (k["unit"], k["item"], k["name"], k["parts"], k["source"]) == ("Ad", "IE", "无尽", ["Sword", "Bow"], "blitz")
    assert k["share"] == 0.76  # 80 % of the boards carry it, Ad 95 % of those
    # without it: (4.0 - 0.8 x 3.7) / 0.2 = 5.2; f x (without - with) = 0.8 x 1.5 = 1.2 places, shrunk by 200 / (200 + 12)
    assert (k["with"], k["without"], k["games_without"]) == (3.7, 5.2, 200)
    assert k["loss"] == round(1.2 * 200 / (200 + PRIOR_GAMES), 3)
    # on fewer than CORE_ITEM_SHARE of the boards with the carry: no core item; an item the boards without it do better
    # without costs nothing
    assert CORE_ITEM_SHARE == 0.5 and cand(ie_share=0.5, ie_on_carry=0.9)["core_item"] is None
    assert cand(ie_avg=4.2)["core_item"]["loss"] == 0.0


def test_a_metatft_comps_core_item_comes_from_its_carrys_builds():
    sd = setdata()
    meta = {"comps": [{"id": "m", "units": ["Ad", "Tk", "Fx"], "name_parts": ["Ad"], "games": 4000, "avg_place": 4.0,
                       "builds": [{"unit": "Ad", "items": ["IE", "DB", "LW"], "games": 600, "avg_place": 3.8},
                                  {"unit": "Ad", "items": ["IE", "DB", "Mix"], "games": 300, "avg_place": 4.1},
                                  {"unit": "Ad", "items": ["DB", "LW", "Mix"], "games": 100, "avg_place": 4.9}]}],
            "comp_augment_tiers": {}}
    k = candidates(meta, None, sd)[0]["core_item"]
    # 死亡之刃 is in all three builds (no board without it: no cost to measure); 无尽 in 900 of 1000 games
    assert (k["item"], k["share"], k["source"], k["games_without"]) == ("IE", 0.9, "metatft", 100)
    assert k["with"] == 3.9 and k["without"] == 4.9 and k["loss"] == round(0.9 * 1.0 * 100 / 112, 3)


def test_the_core_item_costs_only_when_it_is_neither_held_nor_craftable_and_says_which_component_is_missing():
    sd = setdata()
    core = cand()["core_item"]

    def term(board, bench):
        hand = hand_context([], bench, board, sd, stage="2-1")
        return core_item_term(core, held_items(board, hand, sd), sd)

    none = term([{"id": "Fx", "star": 1, "items": []}], [])
    assert none["points"] == -round(W_STRENGTH * core["loss"], 3) and none["need"] == ["大剑", "弓"] and none["have"] == []
    assert core_need_text(none) == "缺核心装：无尽（需要 大剑和弓）"
    half = term([{"id": "Fx", "star": 1, "items": []}], ["Sword"])
    assert half["points"] < 0 and (half["have"], half["need"]) == (["大剑"], ["弓"])
    assert core_need_text(half) == "缺核心装：无尽（有 大剑，还差 弓）"
    assert term([{"id": "Fx", "star": 1, "items": []}], ["Sword", "Bow"])["points"] == 0.0  # craftable
    assert term([{"id": "Fx", "star": 1, "items": ["IE"]}], [])["points"] == 0.0  # held (on any unit)
    assert core_item_term(None, {"completed": [], "components": []}, sd) == {"points": 0.0, "item": None}
    assert core_need_text({"points": 0.0, "name": "无尽"}) is None


def board(*ids):
    return [{"id": u, "star": 1, "items": []} for u in ids]


def scored(units, stage, comps=None):
    sd = setdata()
    b = board(*units)
    hand = hand_context([], [], b, sd, stage=stage)
    cands = candidates(None, {"comps": comps or [ad_comp(), bcomp("ap", [bunit("Ap", ["Cap"]), bunit("Tk"), bunit("Fx"), bunit("Ix"), bunit("Hx")],
                                                                      ["Ap"], avg=3.6)]}, sd)
    return score_all(cands, holdings({"units": {}}, b), b, [], sd, hand=hand)


def test_before_the_first_rolls_a_comp_counts_my_units_only_from_three_of_them():
    assert (UNITS_COUNT_FROM, CLASSIFY_MIN_SHARED) == ("3-1", 3)
    two = {x["comp"]["key"]: x["breakdown"]["coverage"] for x in scored(["Ad", "Gx"], "2-1")}
    assert two["blitz:ad"]["gated"] and two["blitz:ad"]["points"] == 0.0 and two["blitz:ad"]["value"] > 0 and two["blitz:ad"]["shared"] == 2
    three = {x["comp"]["key"]: x["breakdown"]["coverage"] for x in scored(["Ad", "Gx", "Fx"], "2-1")}
    assert not three["blitz:ad"]["gated"] and three["blitz:ad"]["points"] > 0
    late = {x["comp"]["key"]: x["breakdown"]["coverage"] for x in scored(["Ad", "Gx"], "3-1")}  # from 3-1 every unit counts
    assert not late["blitz:ad"]["gated"] and late["blitz:ad"]["points"] > 0
    # the stage not read: a board of fewer than three units is early (a level below 3), one of three or more is not
    unread = {x["comp"]["key"]: x["breakdown"]["coverage"] for x in scored(["Ad", "Gx"], None)}
    assert unread["blitz:ad"]["gated"] and unread["blitz:ad"]["points"] == 0.0
    fielded = {x["comp"]["key"]: x["breakdown"]["coverage"] for x in scored(["Ad", "Gx", "Ix"], None)}
    assert not fielded["blitz:ad"]["gated"] and fielded["blitz:ad"]["points"] > 0  # two of ad's units, a board of three


def test_early_the_pick_is_made_among_all_comps_and_from_3_1_among_those_sharing_my_units():
    # before 3-1 every comp is a choice (the tier comes first: panel._values), two units of ad or three
    early = scored(["Ad", "Gx"], "2-1")
    assert {x["comp"]["key"] for x in in_play(early)} == {"blitz:ad", "blitz:ap"} and early[0]["comp"]["key"] == "blitz:ap"
    assert {x["comp"]["key"] for x in in_play(scored(["Ad", "Gx", "Fx"], "2-1"))} == {"blitz:ad", "blitz:ap"}
    # at 3-1 the comps that share a unit with me (as before)
    assert [x["comp"]["key"] for x in in_play(scored(["Ad", "Gx"], "3-1"))] == ["blitz:ad"]


def test_the_reasons_say_the_missing_core_item_first_and_what_early_units_do_not_count_for():
    x = next(x for x in scored(["Ad", "Gx"], "2-1") if x["comp"]["key"] == "blitz:ad")
    r = pick_reasons(x)
    assert r["bad"][0] == {"key": "core_item", "text": "缺核心装：无尽（需要 大剑和弓）"}
    assert r["info"] == [{"key": "coverage", "text": "场上只有它的 单位Ad、单位Gx（2 个）：不到 3 个，前期不按棋子定"}]
    assert "缺核心装 无尽" in x["why"]


def test_the_view_carries_the_targets_missing_core_item_for_its_card():
    st = {"match": {"me": {"health": 50}}, "target": {"found": True, "key": "blitz:ad", "core_need": "缺核心装：无尽（需要 大剑和弓）"}}
    assert view_state(st)["core_need"] == "缺核心装：无尽（需要 大剑和弓）"
    assert view_state(dict(st, match={"me": {"health": 0}}))["core_need"] is None

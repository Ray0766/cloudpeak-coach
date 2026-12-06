"""state["view"] (cloudpeak/view.py): the structured fields the page renders instead of taking the server's
sentences apart - the econ call verb first, the phase, D 到哪停 rows, the hex overlays, the offer's reasons
without numbers or data sources - and that one bad block never stops the panel. Synthetic data."""

import json
import re
from pathlib import Path

import pytest

from cloudpeak.detect import OfferTracker
from cloudpeak.models import AugmentMatch, Offer
from cloudpeak.panel import Panel
from cloudpeak.view import augment_desc, split_call, view_state, why_tags

from test_integrate import inp, match

ROOT = Path(__file__).resolve().parent.parent

CALLS = [  # advisor.econ_call's sentences -> (verb, action, situation, extra)
    ("roll", "血量危险（还能输约 1 场）：现在梭哈搜牌稳血", ("梭哈", "搜牌稳血", "血量危险 · 还能输约 1 场", None)),
    ("roll", "血量危险（还能输约 1 场），但只有 9 金：卖闲置牌凑钱搜", ("梭哈", "卖闲置牌凑钱搜", "血量危险 · 还能输约 1 场 · 只有 9 金", None)),
    ("level", "升到 9 级（约 40 金）", ("升级", "升到 9 级", None, "约 40 金")),
    ("roll", "血量偏低（还能输约 3 场）：搜到成型后再存钱", ("D牌", "搜到成型后再存钱", "血量偏低 · 还能输约 3 场", None)),
    ("save", "存钱（保住 50 金利息档，50 以上再慢搜）", ("存钱", "保住 50 金利息档", None, "50 以上再慢搜")),
    ("save", "存钱（攒到 10 金才有利息）", ("存钱", "攒到 10 金才有利息", None, None)),
    ("roll", "慢搜：花掉 50 以上的 14 金", ("慢搜", "花掉 50 以上的 14 金", None, None)),
    ("roll", "到 6 级了：搜牌到成型（该阵容在 6 级平均搜 71 金）", ("D牌", "搜牌到成型", "到 6 级了", "该阵容在 6 级平均搜 71 金")),
    ("roll", "利息已满：可花掉 14 金搜牌或升级", ("花钱", "可花掉 14 金搜牌或升级", "利息已满", None)),
    ("none", "局面没读全，不出建议", (None, "局面没读全，不出建议", None, None)),
]


@pytest.mark.parametrize("kind,text,want", CALLS)
def test_the_econ_call_is_split_verb_first(kind, text, want):
    v = split_call({"kind": kind, "text": text})
    assert (v["verb"], v["action"], v["situation"], v["extra"]) == want


def test_the_split_follows_the_advisors_own_sentences():
    """The split knows the advisor's templates: if one is reworded this fails, not the panel."""
    src = (ROOT / "cloudpeak" / "advisor.py").read_text(encoding="utf-8")
    for frag in ("）：现在梭哈搜牌稳血", "），但只有 {gold} 金：卖闲置牌凑钱搜", "升到 {level + 1} 级（约 {cost} 金）", "）：搜到成型后再存钱",
                 'f"存钱（{hold}', "慢搜：花掉", " 级了：搜牌到成型{avg}", "利息已满：可花掉", "的节奏，{hud.stage} 该"):
        assert frag in src, frag


def offer_tracker():
    t = OfferTracker(confirm_frames=1)
    t.update(Offer(options=[AugmentMatch(augment_id=i, score=100.0, ocr_text=i, box=(n * 900.0, 800.0, n * 900.0 + 400, 860.0))
                            for n, i in enumerate(("AUG_Beta", "AUG_Gold", "AUG_BetaCrown"))]), 10.0)
    return t


def strings(v, out=None, key=None):
    """Every display string in the view (ids and keys left out)."""
    out = [] if out is None else out
    if isinstance(v, dict):
        for k, x in v.items():
            strings(x, out, k)
    elif isinstance(v, list):
        for x in v:
            strings(x, out, key)
    elif isinstance(v, str) and key not in ("key", "id", "item", "holder_id", "errors"):
        out.append(v)
    return out


def test_the_panel_publishes_the_view_with_its_phase_and_no_data_source_in_any_text():
    mid = Panel().build(inp())
    v = mid["view"]
    assert v["errors"] == [] and v["phase"] == "planning"
    assert v["call"]["verb"] in ("D牌", "梭哈", "慢搜", "花钱", "升级", "存钱") and v["call"]["action"]
    assert v["tempo"]["stage"] == "3-2" and v["tempo"]["pace"] in ("比计划快", "按计划", "比计划慢", None)
    key = mid["target"]["key"]
    assert set(v["overlays"][key]) >= set(mid["target"]["units"])  # every unit of the target has its hex overlay
    for o in v["overlays"][key].values():
        assert o["tag"] in ("shop", "done", "have", None) and (o["text"] is None) == (o["tag"] is None)
    offer = Panel().build(inp(offer=offer_tracker().snapshot()))
    vo = offer["view"]
    assert vo["phase"] == "offer" and vo["offer"]["head"]["name"] and len(vo["offer"]["cards"]) == 3
    assert all(c["reroll"] is None or c["reroll"]["verdict"] for c in vo["offer"]["cards"].values())
    for v2 in (v, vo):
        texts = strings(v2)
        assert texts and not [t for t in texts if re.search(r"Blitz|MetaTFT|Academy|结算文件|−?\d\.\d\d", t)], v2


def test_once_out_or_between_games_the_phase_says_so():
    m = match()
    m["me"].update(health=-3, alive=False)
    assert Panel().build(inp(match=m))["view"]["phase"] == "out"
    assert Panel().build(inp(match=None, hud=None))["view"]["phase"] == "none"


def test_the_stop_rows_follow_the_comps_blocks_advice():
    st = {"target": {"key": "k", "found": True}, "comps": {"stars": [{"key": "k", "available": True, "advice": [], "rows": [
        {"id": "A", "name": "甲", "star": 3, "gain": 1.2, "pick_rate": 0.5, "met": False, "maybe": False, "missing": [8, 9]},
        {"id": "B", "name": "乙", "star": 2, "gain": 0.9, "pick_rate": 0.6, "met": True, "maybe": False, "missing": [0, 0]},
        {"id": "C", "name": "丙", "star": 3, "gain": 1.5, "pick_rate": 0.02, "met": False, "maybe": False, "missing": [9, 9]},
        {"id": "E", "name": "戊", "star": 3, "gain": 0.6, "pick_rate": 0.15, "met": False, "maybe": False, "missing": [4, 6]},
        {"id": "D", "name": "丁", "star": 3, "gain": 0.1, "pick_rate": 0.9, "met": False, "maybe": False, "missing": [9, 9]}]}]}}
    s = view_state(st)["stop"]
    assert s["stop"] is False and [r["text"] for r in s["go"]] == ["甲 3★，还差 8–9 张"]
    # an optional star fewer than 10 % of the boards reach (丙, 2 %) is not shown
    assert [r["text"] for r in s["opt"]] == ["戊 3★，只有 15% 的棋盘做到，还差 4–6 张"] and [r["name"] for r in s["done"]] == ["乙"]


def test_an_alternatives_why_keeps_the_board_the_contest_and_a_missing_carry_only():
    tags = why_tags("场上有 7/9（另 2 个可能在备战席） · 核心 加里奥2★ · 装备契合 3.0/4 · 2 人在争 · 均名 4.77（MetaTFT 5811 局） · 纹章 主唱纹章 · 主C 卡莎 不在手（-0.18）")
    assert tags == [{"text": "场上有 7/9", "tone": ""}, {"text": "2 人在争", "tone": "red"}, {"text": "主C 卡莎 不在手", "tone": "red"}]


def test_pick_reasons_name_the_terms_that_added_most_in_words_and_never_the_score():
    """A comp's 推荐理由 come from its own score terms, the biggest first: the augment it uses by name, the units of mine
    on the board (a unit only maybe on the bench is not named) with their stars, my items it uses as the alternatives'
    装备合 a/b says, its average place; the terms that cost most are the 提醒 (two at most); the score is not in them."""
    from cloudpeak.panel import WARNINGS_SHOWN, pick_reasons

    x = {"score": 7.31, "why": "场上有 3/8 · 装备合 2/3 · 均名 3.9", "comp": {"key": "blitz:a"}, "breakdown": {
        "coverage": {"points": 2.0, "owned": [{"name": "甲", "where": "board"}, {"name": "乙", "where": "board"}, {"name": "丙", "where": "ledger"}]},
        "stars": {"points": 0.5, "units": [{"name": "甲", "star": 2}]},
        "items": {"points": 1.2},
        "strength": {"points": 0.8, "avg_place": 3.9, "games": 812},
        "augments": {"points": 3.0, "augments": [{"name": "大海克斯", "points": 3.0}, {"name": "无关的", "points": 0}]},
        "emblems": {"points": -0.4, "emblems": [{"name": "护卫纹章", "points": -0.4}]},
        "contested": {"points": -0.6, "players": [{"name": "p1"}, {"name": "p2"}]},
        "carry": {"points": -1.0, "carry_name": "卡莎"}}}
    r = pick_reasons(x)
    assert [(g["key"], g["text"]) for g in r["good"]] == [
        ("augments", "海克斯适配：「大海克斯」"), ("coverage", "场上已有 甲、乙（甲 2★）"),
        ("items", "装备适配：你的 3 件成装它用得上 2 件"), ("strength", "强度：均名 3.9")]
    assert WARNINGS_SHOWN == 2 and [(b["key"], b["text"]) for b in r["bad"]] == [("carry", "主C 卡莎 还不在手"), ("contested", "2 个对手在拿它的棋子")]
    assert "7.31" not in json.dumps(r, ensure_ascii=False)
    assert pick_reasons(None) == {"good": [], "bad": [], "info": []}
    x["breakdown"]["strength"]["points"] = -0.2  # a below-average comp: its average place is no reason
    assert "strength" not in [g["key"] for g in pick_reasons(x)["good"]]


def test_the_pick_of_three_shows_while_no_comp_is_locked_or_pinned_in_a_game():
    """view.choice: the suggestion and its two alternatives, each with its reasons, while the target is the panel's own
    suggestion; a lock this game or a pin (the player chose), no alternatives, no game or being out: none."""
    reasons = {"good": [{"key": "coverage", "text": "场上已有 甲"}], "bad": []}
    t = {"found": True, "key": "blitz:a", "name": "阿", "pinned": False, "lock": None, "levelling": "速 8", "avg_place": 4.1, "score": 9.9,
         "commit": {"held": False, "on_board": 2, "of": 8}, "reasons": reasons,
         "alternatives": [{"key": "blitz:b", "name": "波", "on_board": 1, "of": 7, "reasons": reasons, "avg_place": 4.5, "score": 8.8},
                          {"key": "blitz:c", "name": "次", "on_board": 0, "of": 8, "reasons": {"good": [], "bad": [{"key": "contested", "text": "2 个对手在拿它的棋子"}]}}]}
    st = {"match": {"me": {"health": 50}}, "target": t}
    ch = view_state(st)["choice"]
    assert [(c["key"], c["suggested"], c["on_board"], c["of"]) for c in ch["comps"]] == [
        ("blitz:a", True, 2, 8), ("blitz:b", False, 1, 7), ("blitz:c", False, 0, 8)]
    assert ch["comps"][0]["levelling"] == "速 8" and ch["comps"][2]["reasons"]["bad"][0]["key"] == "contested"
    assert "score" not in json.dumps(ch) and "9.9" not in json.dumps(ch)
    for lock in ("game", "pin"):
        assert view_state(dict(st, target=dict(t, lock=lock, pinned=True)))["choice"] is None
    assert view_state(dict(st, target=dict(t, alternatives=[])))["choice"] is None
    assert view_state({"match": {"me": {"health": 0}}, "target": t})["choice"] is None  # out
    assert view_state({"match": None, "target": t})["choice"] is None  # no game


def test_an_augment_description_loses_the_worlds_line_and_an_english_one_is_not_shown():
    assert augment_desc("获得1个【英雄复制器】。" + chr(10) + "2020【银河战争】全球总决赛") == "获得1个【英雄复制器】。"
    assert augment_desc("After each player combat, gain a copy of a champion.") is None and augment_desc(None) is None


def test_the_bench_components_pairing_is_shown_without_its_value():
    st = {"match": {"me": {"health": 50}}, "items": {"combine": {
        "components": [{"id": "G", "name": "拳套"}, {"id": "B", "name": "腰带"}],
        "plan": {"pairs": [{"components": ["G", "B"], "item": "F", "name": "强袭者的链枷", "unit": "U", "unit_name": "伊泽瑞尔", "value": -0.31}]}}}}
    assert view_state(st)["combine"] == {"pairs": [{"components": [{"id": "G", "name": "拳套"}, {"id": "B", "name": "腰带"}], "item": "F",
                                                    "name": "强袭者的链枷", "unit": "U", "unit_name": "伊泽瑞尔"}]}
    st["match"]["me"]["health"] = 0
    assert view_state(st)["combine"] is None


def test_a_broken_block_leaves_the_rest_of_the_view():
    v = view_state({"match": {"me": {"health": 50}}, "pool": {"units": "x", "shop": [None, {"id": "A", "kind": "target"}]},
                    "econ": {"call": {"kind": "save", "text": "存钱（保住 30 金利息档）"}}, "comps": {"stars": 5}})
    assert v["phase"] == "planning" and v["call"]["verb"] == "存钱"
    assert json.dumps(v, ensure_ascii=False)


def test_the_offer_cards_take_their_descriptions_from_the_published_offer_once_the_view_is_refreshed():
    """Panel.build sees only its own blocks; the offer (open) or the last offer (closed) and its descriptions are
    added to the published state afterwards, and refresh_view recomputes the view from the whole state."""
    from cloudpeak.panel import refresh_view

    cards = [{"slot": 0, "id": "A1", "name": "甲"}, {"slot": 1, "id": "B1", "name": "乙"}]
    for state_name, key in (("active", "offer"), ("closed", "last_offer")):
        content = {"augments": {"state": state_name, "cards": cards},
                   key: {"options": [{"slot": 0, "id": "A1", "desc": "获得 1 个装备"}, {"slot": 1, "id": "B1", "desc": "获得 10 金币"}]}}
        assert view_state({k: v for k, v in content.items() if k == "augments"})["offer"]["cards"]["0"]["desc"] is None
        refresh_view(content)
        got = content["view"]["offer"]["cards"]
        assert (got["0"]["desc"], got["1"]["desc"]) == ("获得 1 个装备", "获得 10 金币"), state_name


def test_the_card_says_where_my_items_go_for_the_target_and_each_alternative_as_their_scores_counted_it():
    """One place says where an item goes: the item term each comp's score counted (its ``item_match``), for the target
    and its alternatives only; an alternative my items suit a step more than the target is tagged 装备更合."""
    from cloudpeak.comps import comps_state, hand_context, score_all
    from cloudpeak.panel import target_view
    from cloudpeak.recommend import holdings

    from test_items_match import BLITZ, setdata as items_setdata, u

    sd = items_setdata()
    board = [u("Ap"), u("Hx"), u("Fx", items=["IE", "DB"]), u("Gx", items=["Plate"])]
    match = {"game_id": 1, "last_write": {"write": 4, "stage": "3-2"}, "me": {"health": 60, "board": board}, "players": []}
    held, hand = holdings(None, board), hand_context([], [], board, sd, stage="3-2")
    st = comps_state(match, None, sd, None, BLITZ, held, target="blitz:ap", hand=hand)
    from cloudpeak.comps import Lookup, candidates

    lk = Lookup(sd)
    scored = score_all(candidates(None, BLITZ, lk), held, board, [], lk, hand=hand)
    t = target_view({"key": "blitz:ap", "name": "ap", "found": True}, scored, {}, lk, None, 0.05, board=board, held=held)
    state = {"match": match, "comps": st, "target": t}
    v = view_state(state)
    alt = next(a for a in t["alternatives"] if a["key"] == "blitz:ad")
    assert set(v["gear"]) == {"blitz:ap"} | {a["key"] for a in t["alternatives"]}  # the target and its alternatives only
    first = v["gear"]["blitz:ad"]["assigned"][0]
    assert {k: first[k] for k in first if k != "to_cost"} == {
        "item": "IE", "name": "无尽", "to_unit": "Ad", "to_name": "单位Ad", "fit": 1.0, "core": True,
        "from": "在单位Fx身上", "remover": True}  # it has to move from Fx to its holder: a remover or selling Fx
    assert isinstance(first["to_cost"], int) and isinstance(v["gear"]["blitz:ad"]["carry_cost"], int)
    # the same rows in words, under the line about the target (the section is below the first screen)
    assert v["gear"]["blitz:ad"]["moves"] == "无尽（单位Fx身上）→ 单位Ad；死亡之刃（单位Fx身上）→ 单位Ad；板甲（单位Gx身上）→ 单位Tk"
    assert v["gear"]["blitz:ap"]["moves"] == "板甲（单位Gx身上）→ 单位Tk"
    from cloudpeak.view import _moves

    assert _moves({"assigned": [{"name": "无尽", "to_name": "乙", "where": "bench", "stays": False},
                                {"name": "板甲", "to_name": "丙", "where": "last_seen", "on_name": "丁", "stays": False},
                                {"name": "大剑", "to_name": "甲", "where": "board", "on_name": "甲", "stays": True}]}) ==         "无尽（装备栏）→ 乙；板甲（丁身上，不在场上）→ 丙"  # an item on its holder already is not a move
    assert _moves({"assigned": [{"name": "大剑", "to_name": "甲", "where": "board", "on_name": "甲", "stays": True}]}) is None
    assert v["gear"]["blitz:ad"]["matched"] == alt["items"]["matched"] == 3  # what its score counted
    assert alt["items_better"] and v["gear"]["blitz:ap"]["reach"] is True  # 3-2: before 4-1 every comp is in reach
    assert [x["item"] for x in v["gear"]["blitz:ap"]["missing"]] == ["Cap", "Gun"]
    from cloudpeak.view import _where

    assert _where("last_seen", "单位Ad") == "在单位Ad身上（不在场上）"  # a unit gone from the board since the write before
    assert v["gear_held"]["completed"][0] == {"item": "IE", "name": "无尽", "where": "board", "where_text": "在单位Fx身上"}
    assert v["gear_held"]["bench_read"] is True and v["gear_held"]["early"] and v["gear_held"]["missing"] == []
    assert all("moves" not in tr for tr in v["transform"].values())  # the card's foot says what to add and sell only
    out = view_state(dict(state, match={"me": {"health": 0}}))
    assert out["gear"] is None and out["gear_held"] is None
    assert view_state({"match": None})["gear"] is None


def test_an_alternative_my_items_suit_half_an_item_better_is_tagged_and_a_target_out_of_their_reach_counts_none():
    """装备更合 (``panel.items_better``): the alternative is in my items' reach and is credited with ``ITEM_MATCH_STEP``
    (half an item) more of my completed items than the target, which counts 0 out of their reach."""
    from cloudpeak.comps import ITEM_MATCH_STEP
    from cloudpeak.panel import items_better

    target = {"commit_sum": 1.0, "reach": True}
    assert not items_better({"commit_sum": 1.0 + ITEM_MATCH_STEP - 0.1, "reach": True}, target)  # less than half an item more
    assert items_better({"commit_sum": 1.0 + ITEM_MATCH_STEP, "reach": True}, target)
    far = {"commit_sum": 2.0, "reach": False}
    assert items_better({"commit_sum": ITEM_MATCH_STEP, "reach": True}, far)  # the target's 2.0 count for nothing
    assert not items_better({"commit_sum": ITEM_MATCH_STEP - 0.1, "reach": True}, far)
    assert not items_better({"commit_sum": 3.0, "reach": False}, target) and not items_better(None, target)  # out of reach: never


def test_the_alternatives_item_tag_is_red_when_none_of_two_or_more_items_fit():
    assert why_tags("场上有 3/8 · 装备合 2/3 · 均名 4.10（Blitz 900 局）") == [{"text": "场上有 3/8", "tone": ""}, {"text": "装备合 2/3", "tone": ""}]
    assert why_tags("装备合 0/3")[0]["tone"] == "red" and why_tags("装备合 0/1")[0]["tone"] == ""


def test_the_comps_a_page_names_with_a_control_are_listed_with_their_block():
    from cloudpeak.view import named_comps

    state = {"target": {"found": True, "key": "t", "alternatives": [{"key": "a1"}, {"key": "a2"}]}}
    view = {"phase": "planning", "status": {"rival": {"key": "a1"}}, "fast9": {"comps": [{"key": "f1"}, {"key": None}]},
            "craft": {"emblems": [{"play": {"key": "e1"}}, {"play": None}], "bases": [{"alternative": {"key": "c1"}}, {"alternative": None}]}}
    rows = named_comps(view, state)
    assert [(r["key"], r["block"], r["lock"]) for r in rows] == [
        ("t", "card", True), ("a1", "alts", True), ("a2", "alts", True), ("f1", "fast9", False), ("c1", "craft", False), ("e1", "emblem", False)]
    # the offer page draws the card and the alternatives, not the left column's lists
    assert [r["block"] for r in named_comps(dict(view, phase="offer"), state)] == ["card", "alts", "alts", "emblem"]
    assert named_comps(dict(view, phase="none"), state) == [] and named_comps(dict(view, phase="out"), state) == []


def test_fast9_is_one_line_of_the_call_and_emblems_and_spatulas_name_only_the_alternatives_as_text():
    """The 九五 block listed 4 fast-9 comps with 看卡 (18 rows outside the target and its alternatives over four recorded
    games), the emblem rows' 能玩 X and the Spatula's 如果改玩 X named any comp with 看卡 (15 rows): now fast 9 is a line of
    the call naming only the target or an alternative, the alternatives are tagged, and the emblem / Spatula rows name
    an alternative only, in words."""
    alts = [{"key": "a1", "name": "甲", "fast9": True, "why": ""}, {"key": "a2", "name": "乙", "fast9": False, "why": ""}]
    state = {"match": {"me": {"health": 50}},
             "target": {"found": True, "key": "t", "name": "目标", "fast9": False, "alternatives": alts},
             "econ": {"fast9": {"verdict": "open", "text": "前期可以考虑九五", "checks": [],
                                "comps": [{"source": "blitz", "id": "z", "name": "别的九五"}]}},
             "comps": {"emblem_comps": [{"trait": "T1", "comps": [{"key": "a2", "name": "乙"}, {"key": "zz", "name": "别的"}]},
                                        {"trait": "T2", "comps": [{"key": "zz", "name": "别的"}]}]},
             "items": {"craft": {"emblems": [{"item": "E1", "name": "一号纹章", "trait": "T1", "trait_name": "一号", "in_target": False},
                                             {"item": "E2", "name": "二号纹章", "trait": "T2", "trait_name": "二号", "in_target": False}],
                                 "bases": [{"id": "S", "name": "金铲铲", "options": [], "alternative": {"comp": {"key": "zz", "name": "别的"}, "text": "如果改玩别的：…"}},
                                           {"id": "S2", "name": "金铲铲", "options": [], "alternative": {"comp": {"key": "a2", "name": "乙"}, "text": "如果改玩乙：…"}}]}}}
    from cloudpeak.view import named_comps

    v = view_state(state)
    assert v["fast9"] == {"verdict": "open", "text": "前期可以考虑九五", "fail": None, "on": ["a1"], "line": "九五：钱和血够走（「甲」是九五阵容）"}
    assert v["alternatives"]["a1"]["fast9"] and not v["alternatives"]["a2"]["fast9"]
    assert v["alternatives"]["a2"]["emblems"] == ["一号纹章"] and v["alternatives"]["a1"]["emblems"] == []
    assert [e["play"] for e in v["craft"]["emblems"]] == [{"name": "乙"}, None]  # only an alternative, and no key: no control
    assert [b["alternative"] for b in v["craft"]["bases"]] == [None, {"name": "乙", "text": "如果改玩乙：…"}]
    assert named_comps(v, state) == [{"key": "t", "block": "card", "lock": True}, {"key": "a1", "block": "alts", "lock": True},
                                     {"key": "a2", "block": "alts", "lock": True}]
    not_now = dict(state, econ={"fast9": {"verdict": "not_now", "text": "现在不建议九五：血量不够", "checks": []}})
    assert view_state(not_now)["fast9"]["line"] is None  # the target is no fast-9 comp: nothing said
    mine = dict(not_now, target=dict(state["target"], fast9=True))
    assert view_state(mine)["fast9"]["line"] == "现在不建议九五：血量不够"  # the target goes that way: why not now
    assert view_state(dict(state, econ={"fast9": {"verdict": "unknown", "text": "判断不了", "checks": []}}))["fast9"]["line"] is None

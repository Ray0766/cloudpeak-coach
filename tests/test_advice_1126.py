"""Fixes from the review of the four real games of 2026-11-26: a MetaTFT target borrows its main carry's Blitz star
conditions, the D line waits while the call is not to roll, a newer lower HP in the end-of-game write replaces a
stale HUD read, the comp an emblem trait points at holds for the game and shares my units, and the fast-9 reason
drops the projected HP. All data is synthetic."""

from cloudpeak.comps import candidates, star_twin, stars_for
from cloudpeak.recommend import holdings
from cloudpeak.view import stop_view

from test_items_match import bcomp, bunit, setdata


def blitz_with_stars():
    b = bcomp("dv", [bunit("Ad", ["IE", "DB", "LW"]), bunit("Tk", ["Plate"]), bunit("Fx"), bunit("Gx")], ["Ad", "Tk"])
    b["win_conditions"] = [{"type": "unit", "id": "Ad", "star": 3, "improvement": 0.9, "avg_placement": 3.0,
                            "avg_placement_without": 3.9, "pick_rate": 0.6}]
    other = bcomp("ap", [bunit("Ap", ["Cap"]), bunit("Fx")], ["Ap"])
    other["win_conditions"] = [{"type": "unit", "id": "Ap", "star": 2, "improvement": 0.5, "avg_placement": 3.5,
                                "avg_placement_without": 4.0, "pick_rate": 0.7}]
    return {"comps": [b, other]}


def metatft_ad():
    return {"comps": [{"id": 7, "units": ["Ad", "Fx", "Hx"], "builds": [{"unit": "Ad", "items": ["IE", "DB", "LW"], "games": 500}],
                       "name_parts": ["Ad"], "avg_place": 4.1, "games": 900, "levelling": "", "traits": []}]}


def test_a_metatft_target_borrows_the_star_conditions_of_the_blitz_comp_around_its_main_carry():
    """G1 4-2 to 6-1: target metatft 大触打击乐 · 德莱文 had no D 到哪停 in 12 roll / all-in calls, while the Blitz
    大触打击乐 · 花式射手 · 德莱文 (another name, the same carry) had 德莱文 3★."""
    sd = setdata()
    cands = candidates(metatft_ad(), blitz_with_stars(), sd)
    meta = next(c for c in cands if c["source"] == "metatft")
    assert star_twin(meta, cands)["key"] == "blitz:dv"
    st = stars_for(meta, cands, holdings({"units": {"Ad": {"copies": 4}}}, [{"id": "Ad", "star": 2}]), sd)
    assert st["key"] == meta["key"] and st["available"] and st["twin"]["key"] == "blitz:dv"
    assert [(r["id"], r["star"], r["missing"]) for r in st["rows"]] == [("Ad", 3, [5, 6])]  # 4 bought, a 2-star on the board
    lone = dict(meta, main_carry="Hx")
    assert stars_for(lone, cands, holdings(None, []), sd) is None  # no Blitz comp around its carry


def stars_state(kind, copies=(1, 1)):
    row = {"id": "Ad", "name": "单位Ad", "star": 3, "gain": 0.9, "pick_rate": 0.6, "met": False, "maybe": False,
           "copies": list(copies), "missing": [9 - copies[1], 9 - copies[0]], "avg_place": 3.0, "avg_place_without": 3.9}
    return {"target": {"found": True, "key": "k"}, "comps": {"stars": [{"key": "k", "available": True, "rows": [row]}]},
            "econ": {"call": {"kind": kind, "text": "存钱（保住 50 金利息档）" if kind == "save" else "搜牌：花到 10 金"}}}


def test_the_d_line_waits_while_the_call_is_not_to_roll_and_skips_a_unit_with_no_copy():
    """G1 1-3: 开局阶段，不出建议 next to a D line of two 3-stars; G2 2-1 to 3-3: two 3-stars with no copy of either."""
    assert stop_view(stars_state("roll"))["go"][0]["name"] == "单位Ad"
    idle = stop_view(stars_state("save"))
    assert idle["idle"] and idle["go"] == [] and idle["stop"] is False
    assert stop_view(stars_state("none"))["idle"]
    none = stop_view(stars_state("roll", copies=(0, 0)))
    assert none["go"] == [] and none["stop"] is False  # nothing to chase yet, and no "可以停 D" either


def test_a_newer_lower_hp_in_the_write_replaces_a_stale_hud_read():
    """G1 4-7 to 5-6: the HUD said 18 (filled from an old read), the writes said 7."""
    from cloudpeak.live import LiveMonitor, write_hp
    from cloudpeak.perceive import HudState

    lm = LiveMonitor.__new__(LiveMonitor)
    lm._hp, lm._hp_write = None, None
    lm._match_content = {"last_write": {"write": 22, "stage": "4-6"}, "me": {"health": 18}}
    assert write_hp(lm._match_content) == (22, 18)
    assert lm._with_known_hp(HudState(stage="4-6", hp=18)).hp == 18
    lm._match_content = {"last_write": {"write": 23, "stage": "4-7"}, "me": {"health": 7}}
    assert lm._with_known_hp(HudState(stage="4-7", hp=None)).hp == 7  # a newer write, lower: it wins
    lm._match_content = {"last_write": {"write": 23, "stage": "4-7"}, "me": {"health": 7}}
    assert lm._with_known_hp(HudState(stage="5-1", hp=None)).hp == 7
    assert lm._with_known_hp(HudState(stage="5-1", hp=12)).hp == 12  # a real read is always taken
    assert lm._with_known_hp(HudState(stage="5-1", hp=None)).hp == 12  # the same write as that read: the read stands
    assert lm._with_known_hp(HudState(stage="1-2", hp=None)).hp is None  # a new game


def test_the_comp_an_emblem_points_at_holds_for_the_game_and_shares_my_units():
    """G4: the 制作人 emblem pointed at five comps in turn from 2-5 to 5-3, one sharing no unit with me."""
    from cloudpeak.panel import Panel

    def x(key, cover):
        return {"comp": {"key": key}, "score": 0.0, "breakdown": {"coverage": {"value": cover}}}

    p = Panel()
    scored = [x("a", 0.2), x("b", 0.3), x("none", 0.0)]
    block = {"emblem_comps": [{"trait": "T", "comps": [{"key": "none"}, {"key": "a"}, {"key": "b"}]}]}
    p._hold_emblem_comps(block, scored, game=1)
    assert [c["key"] for c in block["emblem_comps"][0]["comps"]] == ["a", "b"]
    block = {"emblem_comps": [{"trait": "T", "comps": [{"key": "b"}, {"key": "a"}]}]}
    p._hold_emblem_comps(block, scored, game=1)
    assert [c["key"] for c in block["emblem_comps"][0]["comps"]] == ["a", "b"]  # a stays first for the game
    block = {"emblem_comps": [{"trait": "T", "comps": [{"key": "b"}]}]}
    p._hold_emblem_comps(block, scored, game=1)
    assert [c["key"] for c in block["emblem_comps"][0]["comps"]] == ["b"]  # a is gone from the list: b now
    block = {"emblem_comps": [{"trait": "T", "comps": [{"key": "a"}, {"key": "b"}]}]}
    p._hold_emblem_comps(block, scored, game=1)
    assert [c["key"] for c in block["emblem_comps"][0]["comps"]] == ["b", "a"]
    block = {"emblem_comps": [{"trait": "T", "comps": [{"key": "a"}, {"key": "b"}]}]}
    p._hold_emblem_comps(block, scored, game=2)  # a new game starts over
    assert [c["key"] for c in block["emblem_comps"][0]["comps"]] == ["a", "b"]

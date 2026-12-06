"""The comp card and the page draw the utility fills (Ray 2026-12-05: 阵容里没有自带重伤的弈子，就先做重伤装；副C、副T 的第一件
就是功能装; use-first b7ca792's ``items.utility_builds`` / ``component_plan``): a holder's build in the order it is made,
the fill's item in place of the one it replaces, marked; the hand's holders and the wound row's priority reach the view.
``compcard.utility_onto``, ``view._plan_view`` / ``_plan_holders``, ``view.gear_actions``."""

from cloudpeak.comps import Lookup
from cloudpeak.compcard import utility_onto
from cloudpeak.view import _plan_view, gear_actions

from test_hand import setdata

FILL = {"group": "wound", "group_name": "重伤", "unit": "B", "unit_name": "单位B", "item": "I_Sun", "item_name": "日炎斗篷",
        "replaces": "I_Plate", "replaces_name": "石板", "tag": "补重伤", "text": "阵容里没有自带重伤的弈子，给单位B补日炎斗篷，替换石板"}


def test_a_fill_takes_the_place_of_the_item_it_replaces_in_the_build_and_on_the_board():
    lk = Lookup(setdata())
    comp = {"carriers": [{"id": "A", "shown_build": ["I_X", "I_Y"]}, {"id": "B", "shown_build": ["I_Sun", "I_Mail", "I_Visage"]},
                         {"id": "D", "shown_build": ["I_Sun2"]}],
            "utility_fills": [FILL, dict(FILL, unit="D", unit_name="单位D", item="I_Sun2", replaces=None, replaces_name=None, tag="补护甲击碎")]}
    plate, mail, visage = ({"id": i, "name": n} for i, n in (("I_Plate", "石板"), ("I_Mail", "狂徒"), ("I_Visage", "振奋")))
    card = {"carries": [{"id": "A", "items": [{"id": "I_X", "name": "x", "core": True}, {"id": "I_Y", "name": "y"}]},
                        {"id": "B", "items": [plate, mail, visage]}],
            "units": [{"id": "B", "items": [plate, mail, visage]}, {"id": "D", "items": []}, {"id": "E", "items": []}]}
    utility_onto(card, comp, lk)
    a, b = card["carries"]
    assert a["items"] == [{"id": "I_X", "name": "x", "core": True}, {"id": "I_Y", "name": "y"}]  # the main carry's as it was
    assert [i["id"] for i in b["items"]] == ["I_Sun", "I_Mail", "I_Visage"] and b["items"][0]["fill"]["tag"] == "补重伤"
    assert b["items"][0]["core"] is False and "fill" not in b["items"][1] and b["items"][1]["name"] == "狂徒"
    units = {u["id"]: u for u in card["units"]}
    assert [i["id"] for i in units["B"]["items"]] == ["I_Sun", "I_Mail", "I_Visage"] and units["B"]["items"][0]["fill"]["item_name"] == "日炎斗篷"
    assert [i["id"] for i in units["D"]["items"]] == ["I_Sun2"] and units["E"]["items"] == []  # a unit with a fill gets its item
    assert [f["tag"] for f in card["utility_fills"]] == ["补重伤", "补护甲击碎"]
    bare = {"carries": [{"id": "A", "items": []}], "units": []}
    utility_onto(bare, None, lk)
    assert "utility_fills" not in bare


def test_the_hands_holders_and_the_wound_rows_priority_reach_the_view_and_the_gear_lines():
    red = dict(FILL, item="I_Red", item_name="红霸符")
    plan = {"available": True, "build": [{"item": "I_Red", "name": "红霸符", "components": [], "unit": "B", "unit_name": "单位B",
                                          "utility": {"group": "wound", "name": "重伤"}, "first_of_kind": True, "priority": "wound",
                                          "text": "做 红霸符 给 单位B"}],
            "holders": [{"unit": "B", "shown_build": ["I_Red", "I_Mail"], "utility_fills": [red]}, {"unit": "A", "shown_build": []}]}
    v = _plan_view(plan)
    assert v["build"][0]["priority"] == "wound"
    assert v["holders"] == [{"unit": "B", "shown_build": [{"id": "I_Red", "name": "红霸符"}, {"id": "I_Mail", "name": None}],
                             "fills": [{k: red[k] for k in ("group", "group_name", "unit", "unit_name", "item", "item_name", "replaces",
                                                            "replaces_name", "tag", "text")}]}]
    g = gear_actions(None, None, None, "blitz:x", plan=v)
    assert g["lines"][0]["priority"] == "wound" and g["first_line"]["priority"] == "wound"

"""The buy row of the strip and the shop row of the full view: a shop slot is marked "buy" only when it holds a
unit of the target comp or a unit whose copies in the shop complete a star; every other slot is left alone.
Synthetic units; the two pages are rendered in Node (tests/js/panel_render.js), skipped without it."""

from cloudpeak.panel import Panel
from cloudpeak.perceive import HudState
from cloudpeak.view import buy_view, shop_view

from test_integrate import inp
from test_panel_js import needs_node, run, state

# My board has one 单位E: the two in the shop make it a 2-star. 单位F is on the target comp's card. 单位J is
# neither, and the fifth slot is empty.
SHOP = ["E", "F", "E", "J", None]
NOTHING = ["J", "G", "J", None, None]  # nothing of the card, and no copies that complete a star


def hud(shop):
    return HudState(stage="3-2", gold=40, level=6, xp=[4, 36], hp=70, streak=2, shop=list(shop))


def test_the_tags_and_notes_say_what_buying_a_slot_does_and_only_hits_get_one():
    state_ = {
        "pool": {"shop": [
            {"slot": 0, "id": "T", "name": "甲", "kind": "target"},
            {"slot": 1, "id": "U", "name": "乙", "kind": "target"},
            {"slot": 2, "id": "V", "name": "丙", "kind": "completes", "completes": 3, "certain": False},
            {"slot": 3, "id": "W", "name": "丁", "kind": "other", "ambiguous": True},
            None,
            {"slot": 4, "id": None, "name": "", "kind": "empty"},
        ]},
        "comps": {"fielding": {"down": [{"id": "D", "name": "下", "star": 1}, "junk"], "up": [{"id": "P", "name": "上", "star": 2}]}},
    }
    shop = shop_view(state_, [{"id": "T", "next": {"star": 2, "need": [1, 2]}}, {"id": "U", "next": None}])
    assert [(s["slot"], s["kind"], s["tag"]) for s in shop] == [
        (0, "target", "买 · 2★ 差 1–2"), (1, "target", "买"), (2, "completes", "买了升 3★（可能）"), (3, "other", None), (4, "empty", None)]
    assert [s["ambiguous"] for s in shop] == [False, False, False, True, False]
    buy = buy_view(state_, shop)
    assert buy["hits"] == [
        {"slot": 0, "id": "T", "name": "甲", "kind": "target", "text": "2★ 差 1–2"},
        {"slot": 1, "id": "U", "name": "乙", "kind": "target", "text": ""},  # the row already says 买
        {"slot": 2, "id": "V", "name": "丙", "kind": "completes", "text": "升 3★（可能）"},
    ]
    assert buy["down"] == [{"id": "D", "name": "下", "star": 1, "unsure": False}] and buy["up"] == [{"id": "P", "name": "上", "star": 2, "unsure": False}]
    assert buy_view({}, shop_view({}, [])) == {"hits": [], "down": [], "up": []}  # no shop read


def test_the_panel_marks_the_cards_units_and_star_completing_copies_and_no_other_slot():
    view = Panel().build(inp(hud=hud(SHOP)))["view"]
    assert [(s["slot"], s["id"], s["kind"], s["tag"]) for s in view["shop"]] == [
        (0, "E", "completes", "买了升 2★"), (1, "F", "target", "买"), (2, "E", "completes", "买了升 2★"), (3, "J", "other", None), (4, None, "empty", None)]
    assert [(h["slot"], h["id"], h["kind"], h["text"]) for h in view["buy"]["hits"]] == [
        (0, "E", "completes", "升 2★"), (1, "F", "target", ""), (2, "E", "completes", "升 2★")]
    bare = Panel().build(inp(hud=hud(NOTHING)))["view"]
    assert bare["buy"]["hits"] == [] and [s["kind"] for s in bare["shop"]] == ["other", "other", "other", "empty", "empty"]
    assert all(s["tag"] is None for s in bare["shop"])
    unread = Panel().build(inp(hud=hud([None] * 5)))["view"]  # the shop was not read: no slots, no hits
    assert unread["buy"]["hits"] == [] and not [s for s in unread["shop"] if s["kind"] != "empty"]


@needs_node
def test_the_strips_buy_row_names_the_hits_only_and_says_so_when_there_is_none(tmp_path):
    states = {"hits": state(hud=hud(SHOP)), "bare": state(hud=hud(NOTHING)), "unread": state(hud=hud([None] * 5))}
    drawn = run(tmp_path, states, page="strip")["_states"]
    row = drawn["hits"]["buy_row"]
    assert row["text"].startswith("买")
    assert row["hits"] == [{"name": "单位E", "cls": "gold-t"}, {"name": "单位F", "cls": "blue-t"}, {"name": "单位E", "cls": "gold-t"}]
    assert row["notes"] == ["升 2★", "升 2★"] and row["more"] is None
    assert "单位J" not in row["text"]  # in the shop, not on the card: not in the buy row
    bare = drawn["bare"]["buy_row"]
    assert bare["hits"] == [] and bare["text"] == "买商店里没有阵容卡上的棋子" and "单位J" not in bare["text"] and "单位G" not in bare["text"]
    assert drawn["unread"]["buy_row"]["hits"] == [] and "单位" not in drawn["unread"]["buy_row"]["text"]
    assert not any(d["errors"] for d in drawn.values())


@needs_node
def test_the_full_views_shop_row_colours_and_tags_only_the_slots_to_buy(tmp_path):
    states = {"hits": state(hud=hud(SHOP)), "bare": state(hud=hud(NOTHING))}
    drawn = run(tmp_path, states)["_states"]
    assert [(s["cls"], s["name"], s["tag"]) for s in drawn["hits"]["shop"]] == [
        ("slot completes", "单位E", "买了升 2★"), ("slot target", "单位F", "买"), ("slot completes", "单位E", "买了升 2★"),
        ("slot other", "单位J", ""), ("slot other", "空", "")]
    assert [(s["cls"], s["tag"]) for s in drawn["bare"]["shop"]] == [("slot other", "")] * 5
    assert not any(d["errors"] for d in drawn.values())

"""Purchase inference, comp matching and the MetaTFT parsers."""

import json
from collections import Counter

from cloudpeak.extstats import (
    Fetcher,
    parse_augment_tiers,
    parse_comp_augment_tiers,
    parse_comps,
    parse_unit_items,
    parse_units,
    summarize_places,
)
from cloudpeak.models import Champion, Item, SetData, Trait
from cloudpeak.perceive import HudState
from cloudpeak.recommend import PurchaseTracker, augment_badges, holdings, match_comps, recommend_state

COSTS = {"A": 1, "B": 2, "C": 4, "D": 1}


def hud(stage, gold, shop, blank=None, ambiguous=None):
    shop = list(shop)
    return HudState(
        stage=stage, gold=gold, level=5, shop=shop,
        shop_blank=list(blank) if blank is not None else [x is None for x in shop],
        shop_ambiguous=list(ambiguous) if ambiguous is not None else [False] * 5,
    )


def test_single_and_multi_buy_with_xp():
    t = PurchaseTracker(COSTS)
    t.update(hud("3-2", 30, ["A", "B", "C", "D", None]))
    assert t.update(hud("3-2", 29, [None, "B", "C", "D", None])) == ["A"]
    assert t.update(hud("3-2", 19, [None, None, None, "D", None])) == ["B", "C"]  # two at once, 2 + 4 + 4 (XP)
    assert t.owned == Counter({"A": 1, "B": 1, "C": 1})


def test_reroll_cover_sale_and_new_round_are_not_purchases():
    t = PurchaseTracker(COSTS)
    t.update(hud("3-2", 30, ["A", "B", "C", "D", None]))
    assert t.update(hud("3-2", 28, ["D", "A", "B", "C", "A"])) == []  # reroll: shop replaced, -2 gold
    assert t.update(hud("3-2", 28, ["D", None, "B", "C", "A"], blank=[False] * 5)) == []  # slot covered by a tooltip
    assert t.update(hud("3-2", 31, ["D", None, "B", "C", "A"])) == []  # sold something: gold went up
    assert t.update(hud("3-3", 40, ["A", None, None, None, None])) == []  # new round: free refresh and income
    assert t.update(hud("3-3", 40, [None, None, None, None, None])) == []  # vanished but no gold drop
    assert sum(t.owned.values()) == 0


def test_new_game_resets():
    t = PurchaseTracker(COSTS)
    t.update(hud("4-1", 30, ["C", None, None, None, None]))
    t.update(hud("4-1", 26, [None, None, None, None, None]))
    assert t.owned["C"] == 1
    t.update(hud("1-2", 0, [None] * 5))
    assert not t.owned


COMPS = [
    {"id": "1", "units": ["A", "B", "C"], "games": 5000, "avg_place": 4.1, "builds": [
        {"unit": "C", "items": ["I1", "I2", "I3"], "games": 900, "avg_place": 3.2},
        {"unit": "C", "items": ["I1", "I2", "I4"], "games": 300, "avg_place": 3.0},
        {"unit": "B", "items": ["I4"], "games": 50, "avg_place": 2.0}]},
    {"id": "2", "units": ["D", "B"], "games": 9000, "avg_place": 3.5, "builds": []},
]


def setdata():
    return SetData(
        set_key="19",
        champions=[Champion(id=k, names={"zh_cn": "单位" + k}, cost=v) for k, v in COSTS.items()],
        items=[Item(id=f"I{i}", names={"zh_cn": f"装备{i}"}) for i in range(1, 5)],
        traits=[Trait(id="T", names={"zh_cn": "羁绊"})],
    )


def test_match_counts_owned_units_then_placement():
    assert [c["id"] for c, _ in match_comps({}, COMPS, COSTS)] == ["2", "1"]  # nothing owned: best average first
    assert match_comps({"C": 1}, COMPS, COSTS)[0][0]["id"] == "1"
    # reviewer case: a weak comp must not win on a smaller denominator or one expensive unit
    comps = [
        {"id": "weak", "units": ["A", "X"], "games": 100, "avg_place": 6.2, "builds": []},
        {"id": "strong", "units": ["A", "B", "C", "D", "E", "F", "G", "H", "I"], "games": 100, "avg_place": 3.0, "builds": []},
    ]
    assert match_comps({"A": 1}, comps)[0][0]["id"] == "strong"  # same overlap: better placement first
    assert match_comps({"A": 1, "B": 1}, comps)[0][0]["id"] == "strong"  # more owned units first
    # flex units that only appear in a comp's builds count too
    flex = [{"id": "f", "units": ["A"], "games": 1, "avg_place": 5.0, "builds": [{"unit": "K", "items": [], "games": 9, "avg_place": 3}]}]
    assert match_comps({"K": 1}, flex)[0][1] == 0.5


def test_comp_view_builds_tiers_and_flex():
    comp = {"id": "1", "units": ["A", "B", "C"], "games": 5000, "avg_place": 4.1, "builds": [
        {"unit": "C", "items": ["I1", "I2", "I3"], "games": 900, "avg_place": 3.2, "place_change": -0.4},
        {"unit": "D", "items": ["I1", "I2", "I4"], "games": 300, "avg_place": 3.0, "place_change": -1.1},
        {"unit": "B", "items": ["I4"], "games": 50, "avg_place": 2.0, "place_change": -2.0}]}
    t = PurchaseTracker(COSTS)
    t.owned.update(["C"])
    v = recommend_state(t, {"comps": [comp], "comp_augment_tiers": {"1": {"I1": "A", "I2": "S", "I3": "B"}}}, setdata())["comps"][0]
    assert [c["unit"] for c in v["carries"]] == ["单位D", "单位C"]  # biggest gain first; the 50-game build is hidden
    assert v["carries"][0]["place_change"] == -1.1
    assert [u["id"] for u in v["units"] if u["flex"]] == ["D"] and v["owned_units"] == 1
    assert [a["tier"] for a in v["augment_tiers"]] == ["S", "A", "B"]
    few = recommend_state(t, {"comps": [dict(comp, builds=comp["builds"][2:])]}, setdata())["comps"][0]
    assert few["carries"] == [] and "样本不足" in few["builds_note"]
    assert recommend_state(PurchaseTracker(COSTS), None, setdata())["available"] is False


def test_augment_badges():
    bundle = {"augment_tiers": {"X": "S"}, "comp_augment_tiers": {"1": {"X": "A"}}}
    b = augment_badges(["X", "Y", ""], bundle, ["1"])
    assert b["X"]["overall"] == "S" and b["X"]["in_comps"] == [{"comp": "1", "tier": "A"}]
    assert b["Y"]["overall"] is None and "" not in b


def test_summarize_places():
    s = summarize_places([1, 1, 0, 0, 0, 0, 0, 2])
    assert s["games"] == 4 and s["avg_place"] == 4.75 and s["top4"] == 0.5 and s["win"] == 0.25
    assert summarize_places([0] * 8) is None and summarize_places([1, 2]) is None


def test_parsers():
    units = {"results": [{"unit": "A", "places": [1, 0, 0, 0, 0, 0, 0, 1]}, {"unit": "DA_18_Old", "places": [5] * 8}], "tft_set": "TFTSet19"}
    assert [r["key1"] for r in parse_units(units, "19", "m", {"A"})] == ["A"]
    ui = {"items": [{"itemName": "I1-1", "places": [1] * 8}, {"itemName": "I1-2", "places": [1] * 8}],
          "builds": [{"buildNames": "I1|I2|I3", "places": [2] * 8}]}
    rows = parse_unit_items(ui, "A", "19", "m")
    assert [(r["kind"], r["key2"]) for r in rows] == [("unit_item", "I1"), ("unit_build", "I1|I2|I3")]
    assert parse_comps({"results": {"data": {"cluster_details": {"8": {"units_string": "A", "overall": {"count": 5}}}}}}) == []  # no avg
    comps = {"results": {"data": {"cluster_details": {"7": {
        "Cluster": 7, "units_string": "A, B", "traits_string": "T_2", "name": [{"name": "T"}],
        "overall": {"count": 10, "avg": 4.0}, "builds": [{"unit": "A", "buildName": ["I1"], "count": 5, "avg": 3.0}], "levelling": "lvl 7"}}}}}
    parsed = parse_comps(comps)
    assert parsed[0]["units"] == ["A", "B"] and parsed[0]["builds"][0]["items"] == ["I1"] and parsed[0]["games"] == 10
    tiers = {"tier_list_set": "TFTSet18", "content": {"content": {"tierList": [{"label": "S", "content": [{"id": "X"}]}]}}}
    assert parse_augment_tiers(tiers, "19") == {} and parse_augment_tiers(tiers, "18") == {"X": "S"}
    assert parse_comp_augment_tiers({"tft_set": "TFTSet19", "results": {"7": {"augments": [{"id": "X", "tier": "a"}]}}}, "19") == {"7": {"X": "A"}}


def test_fetcher_caches(tmp_path):
    calls = []

    def get(path):
        calls.append(path)
        return {"n": len(calls)}

    f = Fetcher(tmp_path, max_age_s=3600, get=get, pause_s=0)
    assert f.fetch("a", "/x") == {"n": 1}
    assert f.fetch("a", "/x") == {"n": 1} and len(calls) == 1  # served from the cache
    assert f.fetch("a", "/x", force=True) == {"n": 2}
    assert json.loads((tmp_path / "a.json").read_text(encoding="utf-8")) == {"n": 2}


def test_covered_slot_is_not_a_purchase_even_when_gold_drop_matches():
    # reviewer case: press F (-4) while a 4-cost is covered by a tooltip
    t = PurchaseTracker(COSTS)
    t.update(hud("3-2", 30, ["A", "B", "C", "D", None]))
    assert t.update(hud("3-2", 26, ["A", "B", None, "D", None], blank=[False, False, False, False, True])) == []
    assert not t.owned


def test_purchase_followed_by_reroll_is_credited_only_when_nothing_else_explains_it():
    costs = {"A": 1, "B": 2, "C": 4, "D": 1, "E": 3}
    t = PurchaseTracker(costs)
    t.update(hud("3-2", 30, ["B", "C", "E", "B", None]))
    # bought E (3) then rerolled once (2): an odd drop needs an odd-cost unit, and E is the only fit
    assert t.update(hud("3-2", 25, ["D", "A", "C", "D", "A"])) == ["E"]
    # bought a 1-cost then rerolled: A and D are both 1-cost, so nothing is credited
    assert t.update(hud("3-2", 22, ["B", "C", "B", "C", "B"])) == []
    # bought C (4) + one reroll = 6 is also three rerolls: not credited
    assert t.update(hud("3-2", 16, ["A", "A", "D", "E", "B"])) == []
    assert t.owned == Counter({"E": 1})


def test_unit_bought_from_the_rerolled_shop_is_not_credited_to_the_old_one():
    # reviewer case: reroll (-2), then buy F (1) from the new shop (-1); A is the old shop's only 1-cost
    costs = {"A": 1, "B": 2, "C": 2, "D": 4, "E": 4, "F": 1, "G": 3}
    t = PurchaseTracker(costs)
    t.update(hud("3-2", 10, ["A", "B", "C", "D", "E"]))
    assert t.update(hud("3-2", 7, [None, "G", "B", "D", "C"])) == []  # F's slot is empty in the new shop
    # same drop with an unread (covered) slot in the new shop: still unknown
    t.update(hud("3-2", 30, ["A", "B", "C", "D", "E"]))
    assert t.update(hud("3-2", 27, ["G", "G", None, "D", "C"], blank=[False] * 5)) == []
    # an old slot that could not be read may be the unit that was bought (1-cost, + reroll = 3)
    t.update(hud("3-2", 30, ["A", None, "C", "D", "E"], blank=[False] * 5))
    assert t.update(hud("3-2", 27, ["G", "G", "B", "D", "C"])) == []
    assert not t.owned
    # everything known: bought A, then rerolled into a full shop
    t.update(hud("3-2", 30, ["A", "B", "C", "D", None]))
    assert t.update(hud("3-2", 27, ["G", "G", "B", "D", "C"])) == ["A"]


def test_two_rerolls_without_buying_are_not_a_purchase():
    # reproduced bug (recommend.py:78-88 before): -4 was read as one reroll + the old shop's 2-cost
    t = PurchaseTracker(COSTS)
    t.update(hud("3-2", 30, ["A", "B", "C", "D", None]))
    assert t.update(hud("3-2", 26, ["D", "D", "A", "C", "A"])) == []
    assert not t.owned


def test_holdings_merge_ledger_and_board():
    ledger = {"units": {"A": {"copies": 4}, "B": {"copies": 9}}}
    board = [{"id": "A", "star": 2, "items": []}, {"id": "C", "star": 2, "items": []}, {"id": "C", "star": 1, "items": []}]
    h = holdings(ledger, board)
    # both bounds are kept: the board is the lower bound, the ledger (raised to the board) the upper one
    assert h.board_counts == {"A": 3, "C": 4} and h.ledger_counts == {"A": 4, "B": 9}
    assert h.board_star == {"A": 2, "C": 2} and h.source == "clientlog"
    # A: board 3..ledger 4; B: only in the ledger (bench or sold); C: never bought (carousel) but on the board
    assert [(u, h.low(u), h.high(u)) for u in h.ids()] == [("A", 3, 4), ("B", 0, 9), ("C", 4, 4)]
    assert h.counts == {"A": 4, "B": 9, "C": 4}  # the single number is the upper bound
    t = PurchaseTracker(COSTS)
    t.owned.update(["D"])
    shop = holdings(ledger, board, t, log_available=False)
    assert shop.source == "shop" and shop.ledger_counts == {"D": 1} and shop.board_counts == {"A": 3, "C": 4}
    rec = recommend_state(h, {"comps": COMPS}, setdata())
    assert rec["owned_source"] == "clientlog"
    assert rec["owned"][0] == {"id": "B", "name": "单位B", "count": 9, "min": 0, "max": 9, "range": "0–9", "board_star": None}
    assert {o["id"]: o["range"] for o in rec["owned"]} == {"B": "0–9", "A": "3–4", "C": "4"}
    assert "下限" in rec["owned_note"] and "上限" in rec["owned_note"]
    assert recommend_state(t, None, setdata())["owned_source"] == "shop"


def test_ambiguous_name_is_not_credited():
    t = PurchaseTracker(COSTS)
    t.update(hud("3-2", 30, ["A", "B", "C", "D", None], ambiguous=[False, False, True, False, False]))
    assert t.update(hud("3-2", 26, ["A", "B", None, "D", None])) == []

"""A ranked comp has its own identity, items, rates and layout, independent of statistical lookalikes."""

from copy import deepcopy

import pytest

from cloudpeak import layouts
from cloudpeak.featured import POSITIONS, SONA
from cloudpeak.models import Item
from cloudpeak.panel import PanelInput
from cloudpeak.trendcard import trend_card, trend_rows

from test_featured import sample
from test_hand import setdata


def _bundle(*rows):
    return {"set_key": "19", "patch": "19.1c", "updated": "2026-12-12T01:53:12", "fetched_at": 1797089500, "rows": list(rows)}


def _row():
    return {"id": 100, "name": "单位A 单位D", "tier": "A", "carry": "D", "badge": "T_Beta",
            "units": [{"id": "A", "pos": 0, "items": ["T_Beta_Emblem"]}, {"id": "E", "pos": 2, "items": []},
                      {"id": "D", "pos": 27, "star": 3, "items": ["I_Blade", "I_Blade"]}]}


def test_rank_preserves_identical_boards_with_different_carries_and_never_fills_missing_metrics():
    sd = setdata()
    sd.champion_by_id()["D"].names["en_us"] = "Bravo"
    guide = _row()
    bundle = _bundle(guide, dict(guide, id=101, tier="S", carry="A", badge="unknown"))
    before = deepcopy(bundle)
    rows = trend_rows(sd, bundle)
    assert [r["key"] for r in rows] == ["datatft:100", "datatft:101"]
    assert [r["carry"]["id"] for r in rows] == ["D", "A"]
    assert [r["tier"] for r in rows] == ["A", "S"]
    assert rows[0]["name"] == rows[0]["original"] == "单位A 单位D"
    assert {"单位A", "单位D", "Bravo", "大剑"} <= set(rows[0]["tags"])
    assert all(r["ids"] == [r["card"]] == [r["key"]] for r in rows)
    assert rows[0]["traits"][0]["id"] == "T_Beta"
    assert all(t["id"] != "unknown" for t in rows[1]["traits"])
    for row in rows:
        card = trend_card(PanelInput(sd), bundle, row["key"])
        assert card["carries"][0]["id"] == row["carry"]["id"]
        assert card["source"] == card["stats"]["source"] == "datatft"
        assert all(card["stats"][k] is None for k in ("avg_place", "win", "top4", "pick_raw", "pick_rate", "games"))
        assert row["patch"] == card["patch"] == bundle["patch"]
        assert row["updated"] == card["updated"] == bundle["updated"]
    assert bundle == before


def test_stars_items_emblems_and_valid_source_positions_are_the_same_in_planner_and_card():
    sd, bundle = setdata(), _bundle(_row())
    row, = trend_rows(sd, bundle)
    card = trend_card(PanelInput(sd), bundle, row["key"])
    for result in (row, card):
        assert result["auto_position"] is False and result["board"]["source"] == "datatft"
        assert result["board"]["cells"][0][0] == "A" and result["board"]["cells"][3][6] == "D"
        assert result["carry"]["star"] == 3
        assert [i["id"] for i in result["carry"]["items"]] == ["I_Blade", "I_Blade"]
        assert result["emblems_needed"][0]["holder"]["id"] == "A"
        assert [(t["id"], t["count"], t["tier"]) for t in result["traits"]] == [("T_Beta", 2, 1), ("T_Alpha", 2, 1)]
    assert card["carries"][0]["star"] == 3 and card["level_ups"]["final"] == 3


@pytest.mark.parametrize("pos", [None, 0, 28, -1, True, "27"])
def test_a_partial_invalid_or_duplicate_position_infers_the_whole_board(pos):
    sd, raw = setdata(), _row()
    raw["units"][-1]["pos"] = pos
    card = trend_card(PanelInput(sd), _bundle(raw), "datatft:100")
    assert card["auto_position"] and card["board"]["inferred"]
    assert layouts.placed_ids(card) == {"A", "D", "E"}
    assert len({u["pos"] for u in card["units"]}) == 3


def test_sona_uses_the_matching_screenshot_layout_but_the_current_source_items_and_metrics(monkeypatch):
    sd = sample()
    sd.items.append(Item("DA_JeweledGauntlet"))
    items = ["DA_AdaptiveHelm", "DA_BlueBuff", "DA_JeweledGauntlet"]
    raw = {"id": 16415, "name": "合奏十七 娑娜", "carry": SONA, "badge": "DA_Collab19", "tier": "S",
           "units": [{"id": uid, "items": items if uid == SONA else []} for uid in POSITIONS],
           "style": "速升8级", "avg_place": 3.0185, "win": 0.448, "top4": 0.717, "pick_raw": 0.07,
           "detail_updated": "2026-12-12T16:26:41"}
    bundle, key = _bundle(raw), "datatft:16415"
    store = layouts.LayoutStore(None, "19")
    monkeypatch.setattr(layouts, "_ACTIVE", [store])
    card = trend_card(PanelInput(sd), bundle, key)
    assert card["board"]["source"] == "featured" and not card["auto_position"]
    assert {u["id"]: u["pos"] for u in card["units"]} == POSITIONS
    assert [i["id"] for i in card["carries"][0]["items"]] == items
    assert card["planner"]["code"].endswith("TFTSet19")
    assert card["stats"]["avg_place"] == 3.0185 and card["tempo"]["label"] == "速升8级"
    assert card["stats"]["pick_rate"] is None and card["pick_raw"] == 0.07
    assert card["detail_updated"] == raw["detail_updated"] and "snapshot_stats" not in card
    store.save(key, {SONA: (2, 1)})
    for moved in (trend_card(PanelInput(sd), bundle, key), trend_rows(sd, bundle)[0]):
        assert moved["board"]["mine"] and moved["carry"]["pos"] == 15
        assert {"琴女", "合奏琴女十七", "Sona"} <= set(moved["tags"])
    raw["units"].pop(0)
    assert trend_card(PanelInput(sd), bundle, key)["auto_position"]


def test_a_complete_source_layout_supersedes_even_a_matching_screenshot():
    sd = sample()
    units = [{"id": uid, "pos": 27 - pos, "items": []} for uid, pos in POSITIONS.items()]
    bundle = _bundle(dict(_row(), carry=SONA, units=units))
    row, = trend_rows(sd, bundle)
    for result in (row, trend_card(PanelInput(sd), bundle, row["key"])):
        assert result["board"]["source"] == "datatft" and result["carry"]["pos"] == 0
        assert "合奏琴女十七" in result["tags"] and not result["auto_position"]
    units[0]["pos"] = None
    assert trend_rows(sd, bundle)[0]["carry"]["pos"] == POSITIONS[SONA]


def test_kda_uses_total_stars_and_an_emblem_counts_only_once_per_wearer():
    sd = sample()
    sd.items.append(Item("temporary", kind="emblem", associated_traits=["DA_KDA19"]))
    row = dict(_row(), carry="DA_19_Ahri", badge="DA_KDA19", units=[
        {"id": "DA_19_Ahri", "star": 3, "items": []},
        {"id": "DA_Leona19", "items": []},
        {"id": "DA_Galio19", "star": 2, "items": ["temporary", "temporary"]},
    ])
    trait, = trend_card(PanelInput(sd), _bundle(row), "datatft:100")["traits"]
    assert trait["count"] == 6 and trait["tier"] == 2 and trait["minimum"]


def test_foreign_sets_and_keys_do_not_fall_back_to_another_guide():
    sd, raw = setdata(), _row()
    inp = PanelInput(sd)
    assert trend_rows(sd, None) == []
    assert trend_card(inp, _bundle(raw), "blitz:100") is None
    assert trend_card(inp, _bundle(raw), "datatft:1") is None
    wrong = dict(_bundle(raw), set_key="18")
    assert trend_rows(sd, wrong) == [] and trend_card(inp, wrong, "datatft:100") is None


def test_a_bound_board_keeps_repeated_items_and_counts_only_equipped_emblems():
    sd, raw = setdata(), _row()
    raw["layout_id"] = "a" * 64
    saved = {"layout_id": raw["layout_id"], "positions": {"A": 0, "D": 27, "E": 2},
             "equipment": {"D": ["I_Blade", "I_Crown", "I_Crown"], "E": ["T_Gamma_Emblem"]}}
    raw["guide"] = saved
    bundle = _bundle(raw)
    before = deepcopy((bundle, saved))
    card = trend_card(PanelInput(sd), bundle, "datatft:100")
    for result in (card, trend_rows(sd, bundle)[0]):
        assert result["guide_equipment"] and result["board"]["source"] == "datatft"
        assert {u["id"]: [i["id"] for i in u["items"]] for u in result["units"] if u["items"]} == saved["equipment"]
        assert [(e["item"], e["holder"]["id"]) for e in result["emblems_needed"]] == [("T_Gamma_Emblem", "E")]
        assert not any(t["id"] == "T_Beta" and t.get("tier") for t in result["traits"])
    assert [c["id"] for c in card["carries"]] == ["D", "E", "A"]
    assert [i["id"] for i in card["carries"][0]["alternatives"]] == ["I_Blade", "I_Blade"]
    assert card["carries"][2]["items"] == []
    assert [i["id"] for i in card["carries"][2]["alternatives"]] == ["T_Beta_Emblem"]
    assert (bundle, saved) == before


@pytest.mark.parametrize("change", [
    {"layout_id": "b" * 64}, {"positions": {"A": 0, "D": 27}}, {"positions": {"A": 0, "D": 27, "E": 27}},
    {"equipment": None}, {"equipment": {}}, {"equipment": {"D": ["I_Crown"], "J": ["I_Blade"]}},
    {"equipment": {"D": ["I_Crown"], "E": ["unknown"]}}, {"equipment": {"D": ["I_Crown"] * 4}},
])
def test_unbound_or_invalid_guide_uses_the_rank_recommendations_as_a_whole(change):
    sd, raw = setdata(), _row()
    raw["layout_id"] = "a" * 64
    for u in raw["units"]:
        u.pop("pos")
    saved = {"layout_id": raw["layout_id"], "positions": {"A": 0, "D": 27, "E": 2},
             "equipment": {"D": ["I_Crown"]}, **change}
    raw["guide"] = saved
    card = trend_card(PanelInput(sd), _bundle(raw), "datatft:100")
    assert not card["guide_equipment"]
    assert [i["id"] for i in card["carry"]["items"]] == ["I_Blade", "I_Blade"]
    assert card["emblems_needed"][0]["item"] == "T_Beta_Emblem"
    assert all(not c["alternatives"] for c in card["carries"])
    assert card["auto_position"] == ("equipment" not in change)


def test_synced_sona_guide_requires_the_matching_public_layout_hash():
    sd = sample()
    sd.items.append(Item("DA_JeweledGauntlet"))
    saved = {"layout_id": "a" * 64, "positions": POSITIONS,
             "equipment": {SONA: ["DA_BlueBuff", "DA_GuinsoosRageblade", "DA_AdaptiveHelm"]}}
    raw = dict(_row(), id=16415, carry=SONA, guide=saved, layout_id=saved["layout_id"],
               units=[{"id": uid, "items": ["DA_JeweledGauntlet"] if uid == SONA else []} for uid in POSITIONS])
    card = trend_card(PanelInput(sd), _bundle(raw), "datatft:16415")
    assert card["guide_equipment"] and card["board"]["source"] == "datatft"
    assert [i["id"] for i in card["carry"]["items"]] == ["DA_BlueBuff", "DA_GuinsoosRageblade", "DA_AdaptiveHelm"]
    assert [i["id"] for i in card["carries"][0]["alternatives"]] == ["DA_JeweledGauntlet"]
    raw["layout_id"] = "f" * 64
    card = trend_card(PanelInput(sd), _bundle(raw), "datatft:16415")
    assert not card["guide_equipment"] and card["board"]["source"] == "featured"
    assert [i["id"] for i in card["carry"]["items"]] == ["DA_JeweledGauntlet"]

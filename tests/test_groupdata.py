"""The data hub's 合奏 rows and cards must describe the same group and breakpoint."""

from copy import deepcopy

from cloudpeak import collab
from cloudpeak.compcard import comp_card
from cloudpeak.groupdata import group_rows

from test_collab import BUNDLED, COLLAB, GROUP1, SONA, groups, setdata, table


def test_rows_link_to_the_corresponding_card_with_all_candidates_and_the_same_dynamic_traits():
    sd, data, meta = setdata(), groups(), {"unit_items": table()}
    before = deepcopy(data)
    rows = group_rows(sd, meta, data)
    assert data == before
    assert [r["no"] for r in rows] == [1, 2]
    row = rows[0]
    card = comp_card(row["card"], sd, metatft=meta, collab=data)
    assert row["key"] == row["card"] == "collab:1" and row["ids"] == ["collab:1"]
    assert row["source"] == "opgg" and row["name"] == card["name"] == "合奏 #1 · 甲 · 丙 · 乙"
    assert [u["id"] for u in row["units"]] == [u["id"] for u in card["units"]]
    assert row["carry"]["id"] == "AA"
    assert {u["id"] for u in row["members"]} == set(GROUP1)
    assert SONA in {u["id"] for u in row["units"]} - {u["id"] for u in row["members"]}
    assert next(t for t in row["traits"] if t["id"] == COLLAB) == {
        "id": COLLAB, "name": "合奏", "count": 4, "tier": 1, "unique": False,
    }
    assert row["label"] == "3 合奏" and row["tier"] == "B"
    assert row["views"] == card["collab"]["views"] and set(row["views"]) == {"tier1", "tier2"}
    assert (row["games"], row["avg_place"], row["top4"], row["win"]) == (850, 4.4, 0.53, 0.15)
    assert row["pick"] is None


def test_five_collab_uses_its_own_sample_even_without_a_grade():
    data = groups()
    data["groups"][0]["views"]["tier2"].update(boards=600, avg=3.5, top4=0.68, win=0.27, grade=None)
    row = group_rows(setdata(), None, data)[0]
    assert row["label"] == "5 合奏" and row["tier"] is None
    assert (row["games"], row["avg_place"], row["top4"], row["win"]) == (600, 3.5, 0.68, 0.27)
    assert next(t["count"] for t in row["traits"] if t["id"] == COLLAB) == 5


def test_bundled_or_combined_only_groups_never_claim_sample_data_for_a_breakpoint():
    sd = setdata()
    assert not group_rows(sd, None, None)
    assert not group_rows(sd, None, {**groups(), "set_key": "18"})
    fallback = collab.group_list("19", None, BUNDLED)
    combined = groups()
    views = combined["groups"][0]["views"]
    combined["groups"][0]["views"] = {"active": views["active"]}
    for data in (fallback, combined):
        row = group_rows(sd, None, data)[0]
        assert row["members"] and row["units"] and row["thin"]
        assert row["views"] == {}
        assert all(row[key] is None for key in ("games", "avg_place", "top4", "win", "tier", "pick"))

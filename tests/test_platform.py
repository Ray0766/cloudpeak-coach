"""The data hub's home fields and standalone shop calculator, independent of the live game."""

from math import comb

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cloudpeak.home import home_payload
from cloudpeak.models import Champion, Trait
from cloudpeak.pages import PagesData, comp_rows
from cloudpeak.pages_api import register_pages, roll_table

from test_home import data as home_data
from test_pool import _setdata


def test_home_rates_match_the_comp_page_and_distinguish_zero_from_unknown():
    sd, sheets, bundle, blitz = home_data()
    bundle["fetched_at"], blitz["fetched_at"] = 100, 200
    alpha, beta, _ = blitz["comps"]
    alpha["stats"].update(win=0.2034, pick_rate=0.4, nb_games=850, nb_boards=1000)
    beta["stats"].update(win=0, pick_rate=0)
    home = home_payload(sd, sheets, bundle, blitz)
    assert home["fetched_at"] == {"metatft": 100, "blitz": 200}
    by_key = {c["key"]: c for c in home["comps"]}
    row = by_key["blitz:alpha"]
    detail = next(c for c in comp_rows(sd, sheets, bundle, blitz) if c["key"] == row["key"])
    # Blitz counts boards per game. Divide by eight for a share of boards, but keep games distinct.
    assert row["pick"] == detail["pick"] == 0.05
    assert row["games"] == 850
    assert row["win"] == 0.2034 and detail["win"] == 0.203
    assert row["top4"] == detail["top4"] == 0.6
    for key in ("pick", "win"):
        assert by_key["blitz:beta"][key] == 0
        assert by_key["blitz:gamma"][key] is None


def test_home_keeps_the_set_atlas_and_shop_details_even_without_stat_bundles():
    sd, sheets, _, _ = home_data()
    sd.champions.extend([
        Champion("X7", names={"zh_cn": "庚"}, cost=7, pool_tier=5, pool_count=9, traits=["Extra"],
                 unlockable=True, unlock_text={"zh_cn": "解锁条件"}, ability_name={"zh_cn": "绝技"},
                 ability_desc={"zh_cn": "技能说明"}),
        Champion("summon", names={"zh_cn": "召唤物"}, shop_unit=False),
        Champion("unnamed", names={"en_us": "No translation"}, cost=1),
    ])
    sd.traits.extend([
        Trait("Extra", names={"zh_cn": "额外羁绊"}, breakpoints=[1, 2, 3], units=["X7"], desc={"zh_cn": "羁绊说明"}),
        Trait("Unused", names={"zh_cn": "无弈子"}),
    ])
    home = home_payload(sd, sheets, None, None)
    assert home["fetched_at"] == {"metatft": None, "blitz": None}
    assert home["traits"] == []
    atlas = {t["id"]: t for t in home["atlas"]}
    assert set(atlas) == {"T_Alpha", "T_Beta", "T_Gamma", "Extra"}
    assert atlas["Extra"] == {"id": "Extra", "name": "额外羁绊", "steps": [1, 2, 3], "description": "羁绊说明"}
    units = {u["id"]: u for u in home["units"]}
    assert "summon" not in units and "unnamed" not in units
    assert units["X7"] == {"id": "X7", "name": "庚", "cost": 7, "tier": 5, "pool": 9, "traits": ["Extra"],
                           "unlockable": True, "unlock": "解锁条件", "skill": "绝技", "description": "技能说明"}


def test_roll_table_counts_five_slots_without_replacement_and_charges_for_buys():
    sd = _setdata()
    table = roll_table(sd, "A1", held=0, other=0, target=3, gold=5)
    # At level 2 all slots are one-cost. A3 is locked, so A1 and A2 have 30 copies each.
    assert (table["total"], table["left"], table["need"], table["refresh"]) == (60, 30, 3, 2)
    rows = {r["level"]: r for r in table["rows"]}
    assert list(rows) == list(range(1, 12))
    assert [level for level, r in rows.items() if r["verified"]] == list(range(2, 10))
    assert rows[2]["rate"] == 1
    assert rows[2]["next"] == pytest.approx(1 - comb(30, 5) / comb(60, 5))
    assert rows[2]["finish"] == pytest.approx(sum(comb(30, k) * comb(30, 5 - k) for k in range(3, 6)) / comb(60, 5))
    # Two paid refreshes plus a single buy. A missed shop returns its cards to the pool.
    table = roll_table(sd, "A1", held=2, other=27, target=3, gold=5)
    assert (table["total"], table["left"], table["need"]) == (31, 1, 1)
    assert table["rows"][1]["next"] == pytest.approx(5 / 31)
    assert table["rows"][1]["finish"] == pytest.approx(1 - (26 / 31) ** 2)


def test_roll_table_includes_the_selected_unlockable_and_buys_it_at_its_real_cost():
    sd = _setdata()
    # X7 is the only member of the five-cost pool. At level 7 each slot has a 1% chance.
    for gold, expected in [(8, 0), (9, 1 - 0.99**5)]:
        table = roll_table(sd, "X7", held=0, other=0, target=1, gold=gold)
        assert (table["total"], table["left"], table["cost"]) == (9, 9, 7)
        row = table["rows"][6]
        assert row["rate"] == 0.01 and row["next"] == pytest.approx(1 - 0.99**5)
        assert row["finish"] == pytest.approx(expected)
        assert table["rows"][5]["next"] == table["rows"][5]["finish"] == 0
    sd.set_key = "18"
    assert not any(r["verified"] for r in roll_table(sd, "X7", 0, 0, 1, 9)["rows"])


def test_roll_table_reports_an_unreachable_target_separately_from_a_depleted_pool():
    sd = _setdata()
    short = roll_table(sd, "D1", held=1, other=8, target=3, gold=300)
    assert short["left"] == 1 and short["need"] == 2 and short["rows"][7]["next"] > 0
    assert all(row["finish"] == 0 for row in short["rows"])
    done = roll_table(sd, "D1", held=3, other=7, target=3, gold=0)
    assert done["left"] == done["need"] == 0
    assert all(row["next"] == 0 and row["finish"] == 1 for row in done["rows"])
    assert roll_table(sd, "D1", 3, 8, 3, 0)["error"]


@pytest.fixture
def client():
    app = FastAPI()
    register_pages(app, PagesData(_setdata(), lambda: (None, None), lambda: None))
    with TestClient(app) as http:
        yield http


URL = "/api/pages/odds"
PARAMS = dict(unit="A1", held=0, other=0, target=9, gold=300)


def test_odds_route_returns_bounded_probabilities_and_refuses_cross_site_requests(client):
    response = client.get(URL, params=PARAMS)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-cache"
    assert response.json() == roll_table(_setdata(), "A1", 0, 0, 9, 300)
    assert all(0 <= row[key] <= 1 for row in response.json()["rows"] for key in ("rate", "next", "finish"))
    assert client.get(URL, params=PARAMS, headers={"sec-fetch-site": "cross-site"}).status_code == 403


@pytest.mark.parametrize("overrides, status", [
    ({"unit": "?"}, 400), ({"unit": "absent"}, 404), ({"unit": "S0"}, 404),
    ({"held": -1}, 400), ({"held": 10}, 400), ({"other": -1}, 400), ({"other": 101}, 400),
    ({"held": 1, "other": 30}, 400), ({"target": 2}, 400),
    ({"gold": -1}, 400), ({"gold": 301}, 400), ({"gold": "1.5"}, 422),
])
def test_odds_route_validates_ids_counts_and_budget(client, overrides, status):
    response = client.get(URL, params={**PARAMS, **overrides})
    assert response.status_code == status
    assert response.json().get("error" if status != 422 else "detail")

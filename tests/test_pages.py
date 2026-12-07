"""The content pages' data (cloudpeak.pages) and routes (cloudpeak.pages_api): 名次差 (with minus without, inside
the same population), the letter rule (shrink by both sides' boards, thresholds, sample floors), the 热门阵容 rows
(pick rate per board, trait counts the units give, the named carry) and one comp's tabs from a Blitz comp and its
raw file, the 弈子 tables and their recommended items / best build inside the three-item boards from MetaTFT's
documents, the item tiers against the median, the augment letters per stage, and the routes' answers.
Synthetic data (test_hand's made-up units, traits and items)."""

import copy
import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cloudpeak.models import Augment, AugmentNote, Comp, CompUnit, Item, Sheets
from cloudpeak.pages import (
    MIN_BOARDS,
    PagesData,
    augment_tiers,
    comp_detail,
    comp_rows,
    info_gaps,
    item_tiers,
    letter_for,
    load_metatft_docs,
    place_diff,
    shrunk,
    unit_tables,
)
from cloudpeak.pages_api import register_pages

from test_hand import BLITZ, META, setdata

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ the numbers


def test_place_diff_is_with_minus_without_and_needs_boards_on_both_sides():
    # 100 boards at 3.0 inside 1000 at 4.0: the other 900 average (4000 - 300) / 900
    assert place_diff(100, 3.0, 1000, 4.0) == pytest.approx(3.0 - 3700 / 900)
    assert place_diff(MIN_BOARDS - 1, 3.0, 1000, 4.0) is None  # too few with it
    assert place_diff(1000 - MIN_BOARDS + 1, 3.0, 1000, 4.0) is None  # too few without it
    assert place_diff(500, 4.0, 1000, 4.0) == pytest.approx(0.0)


def test_the_letter_shrinks_the_difference_by_its_boards_then_cuts_at_the_home_thresholds():
    assert letter_for(-1.2, 50) == "S"  # -1.2 * 50 / 100 = -0.6
    assert letter_for(-1.1, 50) == "A"  # -0.55
    assert letter_for(-0.6, 50) == "A"  # -0.3
    assert letter_for(-0.2, 1000) == "B"
    assert letter_for(-0.05, 1000) == "C"
    assert letter_for(0.4, 1000) == "C"
    assert letter_for(None, 1000) is None
    # both sides count: h = n * m / (n + m); a unit on 1000 boards and missing from only 40 is not lettered on those 40
    assert letter_for(-0.9, 1000) == "S"  # -0.9 * 1000 / 1050 = -0.857
    assert letter_for(-0.9, 1000, 40) == "A"  # h = 38.5: -0.9 * 38.5 / 88.5 = -0.39
    assert shrunk(-0.9, 1000, 40) == pytest.approx(-0.9 * (40000 / 1040) / (40000 / 1040 + 50))


# ------------------------------------------------------------------ 热门阵容


def comp_data():
    sd = setdata()
    blitz = copy.deepcopy(BLITZ)
    alpha, beta, gamma = blitz["comps"]
    alpha["units"][1]["star_level"] = 3
    alpha["traits"] = [{"id": "T_Alpha", "tier": 2, "style": 3}, {"id": "T_Beta", "tier": 2, "style": 2}]
    alpha["carry_units"] = ["B", "D"]  # the comp is named after D: D is the portrait
    beta["units"][3]["items"] = ["T_Beta_Emblem"]  # A holds a Beta emblem: the fourth Beta
    alpha["strategy"] = {"type": "roll_6"}
    alpha["stats"].update(tier=1, top4=0.7, win=0.2, pick_rate=0.4, nb_boards=1000)  # 0.4 boards per game
    beta["stats"].update(tier=2, top4=0.6, win=0.15, pick_rate=0.05)
    gamma["stats"].pop("avg_placement")  # no statistics: not on the page
    sheets = Sheets(set_key="19", comps=[
        Comp(id="s_alpha", name="Alpha", difficulty=3, units=[CompUnit(id=u) for u in "ABCD"]),
        Comp(id="s_beta", name="Beta", difficulty=1, units=[CompUnit(id=u) for u in "EF"]),  # 2 of beta's 4 units: not the same comp
    ])
    return sd, sheets, blitz


def test_comp_rows_carry_the_stats_style_difficulty_traits_and_units():
    sd, sheets, blitz = comp_data()
    rows = comp_rows(sd, sheets, META, blitz)
    assert [(r["key"], r["tier"]) for r in rows] == [("blitz:alpha", "S"), ("blitz:beta", "A")]
    a = rows[0]
    assert (a["avg"], a["top4"], a["win"], a["pick"]) == (3.0, 0.7, 0.2, 0.05)  # 0.4 boards per game of 8 = 5% of boards
    assert a["style"] == "6级追三星" and rows[1]["style"] == "速升8级"
    assert a["difficulty"] == "困难" and rows[1]["difficulty"] is None
    assert a["ids"] == ["blitz:alpha", "alpha", "alpha"] and a["carry"]["id"] == "D"
    # the count the row's units give; when Blitz's tier needs more (Beta's second breakpoint, 3), that too
    assert a["traits"] == [{"id": "T_Alpha", "name": "阿尔法", "count": 4, "need": None, "style": 3},
                           {"id": "T_Beta", "name": "贝塔", "count": 1, "need": 3, "style": 2}]
    assert rows[1]["traits"][0]["count"] == 4 and rows[1]["traits"][0]["need"] is None  # C, E, F and A's emblem
    assert [(u["id"], u["star"], [i["name"] for i in u["items"]]) for u in a["units"]] == [
        ("A", 2, []), ("B", 3, []), ("C", 2, []), ("D", 2, ["大剑"])]  # by cost
    assert a["code"] is None  # the synthetic set has no Team Planner codes


def raw_alpha():
    return {
        "comp_id": "alpha",
        "stats": {"avg_placement": 4.0, "nb_boards": 1000},
        "units_stats": [{
            "name": "D", "avg_placement": 3.8, "pick_rate": 0.9,
            "level_stats": {"1": {"avg_placement": 5.0, "nb_boards": 20}, "2": {"avg_placement": 4.2, "nb_boards": 580},
                            "3": {"avg_placement": 3.0, "nb_boards": 300}},
            "top_items": [{"item_api_name": "I_Blade", "avg_placement": 3.5, "nb_boards": 450, "pick_rate": 0.5, "top_1_percent": 0.25},
                          {"item_api_name": "I_Crown", "avg_placement": 2.0, "nb_boards": 10, "pick_rate": 0.01, "top_1_percent": 0.5}],
            "item_trios": [{"item_api_names": ["I_Blade", "I_Blade", "I_Crown"], "avg_placement": 3.0, "nb_boards": 90, "pick_rate": 0.1,
                            "top_1_percent": 0.3}],
        }],
        "items_stats": [{"name": "I_Blade", "avg_placement": 3.6, "nb_boards": 500, "pick_rate": 0.5,
                         "holders": [{"name": "D", "avg_placement": 3.5, "top_4_percent": 0.66, "top_1_percent": 0.25}]}],
        "variations": {"flex_options": [
            {"avg_placement": 3.0, "nb_boards": 100, "top_4_percent": 0.8, "top_1_percent": 0.3,
             "units": [{"name": u, "star_level": 2.0, "items": []} for u in "ABDE"]},
            {"avg_placement": 2.0, "nb_boards": 12, "units": [{"name": "A"}]},  # too few boards
        ]},
    }


def test_a_comps_tabs_compute_every_row_inside_its_own_population():
    sd, _, blitz = comp_data()
    d = comp_detail(blitz["comps"][0], raw_alpha(), sd)
    # 弈子 by star: 3-star D (300 boards at 3.0) vs the comp's other 700; the 20 one-star boards are too few
    assert [(r["unit"]["id"], r["star"]) for r in d["units"]] == [("D", 3), ("D", 2)]
    s3 = d["units"][0]
    assert s3["diff"] == round(3.0 - (4000 - 900) / 700, 2) and s3["letter"] == "S" and s3["pick"] == 0.3
    assert s3["top4"] is None and s3["win"] is None  # the raw file has no unit top-4 / win rates
    assert d["units"][1]["letter"] == "C"  # 2-star: worse than the rest
    assert d["units_any"][0]["diff"] == round(3.8 - (4000 - 3420) / 100, 2) and d["units_any"][0]["pick"] == 0.9
    # 装备 by carrier: D's 450 boards with the blade vs its other 450 boards; top-4 rate from the holder row
    blade = d["items"][0]
    assert (blade["unit"]["id"], blade["item"]["id"]) == ("D", "I_Blade") and len(d["items"]) == 1  # the crown: 10 boards
    assert blade["diff"] == round(3.5 - (3420 - 1575) / 450, 2) and blade["letter"] == "A"
    assert (blade["pick"], blade["top4"], blade["win"]) == (0.5, 0.66, 0.25)
    # the item over the whole comp
    assert d["items_all"][0]["diff"] == round(3.6 - 2200 / 500, 2) and d["items_all"][0]["letter"] == "S"
    # 三神装: the exact build vs D's other boards
    trio = d["trios"][0]
    assert [i["id"] for i in trio["items"]] == ["I_Blade", "I_Blade", "I_Crown"]
    assert trio["diff"] == round(3.0 - (3420 - 270) / 810, 2) and trio["letter"] == "A" and trio["pick"] == 0.1
    # 变阵: E added, C missing; the 12-board option is left out
    assert len(d["variants"]) == 1
    v = d["variants"][0]
    assert [(u["id"], u["added"]) for u in v["units"]] == [("A", False), ("E", True), ("B", False), ("D", False)]
    assert [u["id"] for u in v["dropped"]] == ["C"]
    assert (v["top4"], v["win"], v["pick"], v["letter"]) == (0.8, 0.3, 0.1, "S")
    assert not any(k.startswith("_") for tab in ("units", "items", "trios", "variants") for r in d[tab] for k in r)


def test_a_comp_without_its_raw_file_has_empty_tabs():
    sd, _, blitz = comp_data()
    d = comp_detail(blitz["comps"][0], None, sd)
    assert d["key"] == "blitz:alpha" and all(d[k] == [] for k in ("units", "units_any", "items", "items_all", "trios", "variants"))


# ------------------------------------------------------------------ 弈子, 装备评级


def docs():
    return {
        "units": {"results": [{"unit": "A", "places": [100] * 8}, {"unit": "D", "places": [50] * 8}, {"unit": "NOPE", "places": [9] * 8}],
                  "games": [{"count": 8000}]},
        "items": {"results": [{"itemName": "I_Blade", "places": [20, 20, 10, 10, 10, 10, 10, 10]}]},
        "unit_items": {
            "A": {"items": [
                {"itemName": "I_Blade-1", "places": [30, 30, 20, 20, 10, 10, 0, 0]},  # 120 boards at 340 / 120
                {"itemName": "I_Blade-2", "places": [50, 0, 0, 0, 0, 0, 0, 0]},  # two copies: not a row
                {"itemName": "C_Sword-1", "places": [10] * 8},  # a component: not a row
                {"itemName": "T_Beta_Emblem-1", "places": [5] * 8},  # an emblem at the unit's average: a row, never recommended
                {"itemName": "I_Crown-1", "places": [2] * 8},  # 16 boards: too few
             ],
             # its three-item boards (180): the blade in 140 of them at 230 / 140, the other 40 at 6.5
             "builds": [{"buildNames": "I_Blade|I_Blade|I_Crown", "places": [20, 20, 10, 10, 0, 0, 0, 0]},  # 60 at 130 / 60
                        {"buildNames": "I_Crown|I_Crown|I_Crown", "places": [0, 0, 0, 0, 10, 10, 10, 10]},  # 40 at 6.5
                        {"buildNames": "I_Blade|T_Beta_Emblem|I_Blade", "places": [20, 20, 0, 0, 0, 0, 0, 0]},  # an emblem in it: not the best build
                        {"buildNames": "I_Blade|DA_ThiefsGloves|I_Crown", "places": [40, 0, 0, 0, 0, 0, 0, 0]},  # the gloves: never recommended
                        {"buildNames": "I_Blade|I_Crown", "places": [30] * 8}]},  # two items: not a build
            "D": {"items": [{"itemName": "I_Blade-1", "places": [5, 5, 5, 5, 10, 10, 10, 10]}], "builds": []},  # worse with it
        },
    }


def unit_set():
    sd = setdata()
    sd.items.append(Item(id="DA_ThiefsGloves", names={"zh_cn": "窃贼手套"}, kind="completed"))
    return sd


def test_unit_tables_give_the_units_stats_items_builds_and_recommendations():
    t = unit_tables(docs(), unit_set())
    assert set(t) == {"A", "D"}  # an id the set does not know is left out
    a = t["A"]
    assert (a["avg"], a["top4"], a["win"], a["pick"]) == (4.5, 0.5, 0.125, 0.1)
    assert a["traits"] == ["阿尔法"] and a["cost"] == 1
    # the item table: against all of the unit's boards
    assert [r["item"]["id"] for r in a["items"]] == ["I_Blade", "T_Beta_Emblem"]
    blade = a["items"][0]
    assert blade["diff"] == round(340 / 120 - (3600 - 340) / 680, 2) and blade["letter"] == "S" and blade["pick"] == 0.15
    assert (blade["top4"], blade["win"]) == (0.833, 0.25)
    # the build table: each three-item build against the unit's other three-item boards (180 at 490 / 180)
    assert len(a["builds"]) == 4
    bb = next(b for b in a["builds"] if [i["id"] for i in b["items"]] == ["I_Blade", "I_Blade", "I_Crown"])
    assert bb["diff"] == round(130 / 60 - (490 - 130) / 120, 2) and bb["pick"] == round(60 / 180, 3)
    # recommended: inside the three-item boards the blade is better (140 at 230 / 140 vs 40 at 6.5); the crown is
    # worse and the gloves are never recommended, so the list is filled to REC_MIN with the most common item
    assert [(r["id"], r["diff"], r["common"]) for r in a["rec"]] == [("I_Blade", round(230 / 140 - 6.5, 2), False), ("I_Crown", None, True)]
    # the best build: ordinary items only (the emblem and gloves builds place better but are not ordinary)
    assert [i["id"] for i in a["build"]["items"]] == ["I_Blade", "I_Blade", "I_Crown"] and a["build"]["common"] is False
    assert a["build"]["diff"] == bb["diff"]
    d = t["D"]
    # worse with its only item and no three-item boards: its most common item, marked common; no build
    assert d["items"][0]["diff"] > 0 and [(r["id"], r["common"]) for r in d["rec"]] == [("I_Blade", True)] and d["build"] is None


def test_item_tiers_average_the_holders_and_letter_against_the_median():
    sd = setdata()
    big = 10 ** 6  # boards without it: many, so the shrink is about n / (n + 50)

    def row(iid, diff, n, m=big):
        # the table shows the rounded 名次差; the tiers weigh the unrounded one (_d)
        return {"item": {"id": iid}, "diff": None if diff is None else round(diff, 2), "letter": letter_for(diff, n, m), "_n": n, "_m": m, "_d": diff}

    tables = {
        "A": {"name": "单位A", "cost": 1, "items": [row("I_Blade", -1.004, 1000), row("I_Crown", 0.0, 1000), row("T_Beta_Emblem", 0.5, 1000)]},
        "D": {"name": "单位D", "cost": 4, "items": [row("I_Blade", 0.0, 3000)]},
        "B": {"name": "单位B", "cost": 2, "items": [row("T_Alpha_Emblem", 0.05, 1000), row("I_Crown", None, 1000)]},
    }
    got = item_tiers(tables, docs(), sd)
    rows = {r["id"]: r for r in got["items"]}
    assert rows["I_Blade"]["diff"] == round(-1.004 * 1000 / 4000, 2)  # weighted by the unrounded -1.004, not -1.0
    assert rows["I_Blade"]["rated"] == round(shrunk(-1.004 / 4, 4000, 4 * big), 2)  # what the tier is cut on
    assert [h["id"] for h in rows["I_Blade"]["holders"]] == ["A", "D"]  # best first
    assert rows["I_Blade"]["avg"] == 3.9 and rows["I_Blade"]["top4"] == 0.6
    # median of the shrunk values: (0 + 0.0476) / 2 ~ 0.024; blade -0.25 -> S, crown 0 -> B, emblems
    assert got["median"] == pytest.approx(0.024, abs=0.001)
    assert {k: r["tier"] for k, r in rows.items()} == {"I_Blade": "S", "I_Crown": "B", "T_Alpha_Emblem": "B", "T_Beta_Emblem": "D"}
    assert rows["T_Beta_Emblem"]["kind_name"] == "纹章"
    # few boards: the tier is cut on the value shrunk toward 0, and both are sent
    few = item_tiers({"A": {"name": "单位A", "cost": 1, "items": [row("I_Blade", -0.6, 40, 400), row("I_Crown", 0.0, 4000)]}}, docs(), sd)["items"]
    blade = next(r for r in few if r["id"] == "I_Blade")
    assert blade["diff"] == -0.6 and blade["rated"] == round(shrunk(-0.6, 40, 400), 2) and blade["rated"] > -0.3


# ------------------------------------------------------------------ 强化评级


def test_augment_tiers_take_the_stage_letter_where_the_augment_is_offered():
    sd = setdata()
    by = {a.id: a for a in sd.augments}
    by["AUG_Beta"].rounds = ["2-1", "3-2"]
    sd.augments.append(Augment(id="AUG_English", names={"zh_cn": "Some Augment"}, tier="gold"))
    sheets = Sheets(set_key="19", augment_notes={
        "AUG_Beta": AugmentNote(rating="S", stages={"2-1": "A"}), "AUG_BetaCrown": AugmentNote(rating="B"),
        "AUG_Gold": AugmentNote(rating="?"), "AUG_English": AugmentNote(rating="S")})
    rows = {a["id"]: a for a in augment_tiers(sd, sheets)}
    assert set(rows) == {"AUG_Beta", "AUG_BetaCrown"}  # unrated, or named in English: left out
    assert rows["AUG_Beta"]["stages"] == {"2-1": "A", "3-2": "S"}  # not offered at 4-2
    assert rows["AUG_BetaCrown"]["stages"] == {"2-1": "B", "3-2": "B", "4-2": "B"}  # no rounds known: every stage
    assert rows["AUG_Beta"]["desc"] == "贝塔棋子更强。"


# ------------------------------------------------------------------ the cache and the routes


def write_docs(folder: Path, set_tag: str = "TFTSet19") -> None:
    d = docs()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "units-pbe.json").write_text(json.dumps(dict(d["units"], tft_set=set_tag)), encoding="utf-8")
    (folder / "items-pbe.json").write_text(json.dumps(dict(d["items"], tft_set=set_tag)), encoding="utf-8")
    for uid, doc in d["unit_items"].items():
        (folder / f"unit-items-pbe-{uid}.json").write_text(json.dumps(dict(doc, tft_set=set_tag)), encoding="utf-8")


def test_metatft_documents_of_another_set_are_left_out_and_a_changed_file_is_read_again(tmp_path):
    write_docs(tmp_path / "m")
    got = load_metatft_docs(tmp_path / "m", "pbe", "19")
    assert set(got["unit_items"]) == {"A", "D"} and got["units"]["results"][0]["unit"] == "A"
    assert load_metatft_docs(tmp_path / "m", "pbe", "19") is got  # unchanged: the same documents
    (tmp_path / "m" / "unit-items-pbe-D.json").write_text(json.dumps({"tft_set": "TFTSet18", "items": []}), encoding="utf-8")
    again = load_metatft_docs(tmp_path / "m", "pbe", "19")
    assert again is not got and set(again["unit_items"]) == {"A"}


def pages_data(tmp_path):
    sd, sheets, blitz = comp_data()
    sd.augments[1].rounds = ["2-1"]
    sheets.augment_notes["AUG_Beta"] = AugmentNote(rating="S")
    write_docs(tmp_path / "metatft")
    (tmp_path / "blitz").mkdir()
    (tmp_path / "blitz" / "raw-19.json").write_text(json.dumps({"data": [raw_alpha()]}), encoding="utf-8")
    return PagesData(sd, lambda: (META, blitz), lambda: sheets, metatft_dir=tmp_path / "metatft", blitz_dir=tmp_path / "blitz", queue="pbe")


def test_the_pages_data_answers_each_page_without_private_fields(tmp_path):
    data = pages_data(tmp_path)
    assert [c["key"] for c in data.comps()["comps"]] == ["blitz:alpha", "blitz:beta"]
    assert data.comp("blitz:alpha")["units"][0]["star"] == 3 and data.comp("alpha")["key"] == "blitz:alpha"  # by key or bare id
    assert data.comp("blitz:nope") is None
    units = data.units()["units"]
    assert [u["id"] for u in units] == ["A", "D"] and "items" not in units[0]
    unit = data.unit("A")
    assert unit["items"][0]["item"]["id"] == "I_Blade" and not any(k.startswith("_") for r in unit["items"] + unit["builds"] for k in r)
    assert data.unit("Z") is None
    items = data.items()
    assert items["kinds"] == [["completed", "普通装备"], ["emblem", "纹章"]] and {r["id"] for r in items["items"]} == {"I_Blade", "T_Beta_Emblem"}
    assert isinstance(items["median"], float) and items["edges"][0] == ["S", -0.25]
    augs = data.augments()
    assert [a["id"] for a in augs["augments"]] == ["AUG_Beta"] and augs["stages"] == ["2-1", "3-2", "4-2"]
    assert data.comps() is not None and data.comps()["comps"] is data.comps()["comps"]  # built once while the sources stay


def test_a_units_detail_carries_its_own_row_and_the_good_builds_few_play(tmp_path):
    """A unit on 一图流's cards opens its tables on their own (Ray 2026-12-07: 一图流的时候我要点开每个弈子都能直接显示他的
    装备胜率): the detail carries the unit's row (name, its average place the 名次差 is against, pick) and 信息差 - the
    builds rated S / A whose pick is under the median pick of its builds, best first (pages.info_gaps, RULE_GAP)."""
    rows = [{"letter": "S", "pick": 0.01}, {"letter": "S", "pick": 0.2}, {"letter": "A", "pick": 0.02}, {"letter": "B", "pick": 0.001},
            {"letter": None, "pick": 0.001}, {"letter": "A", "pick": None}, {"letter": "A", "pick": 0.03}, {"letter": "C", "pick": 0.5}]
    # the picks' median is 0.02 (of 0.001 0.001 0.01 0.02 0.03 0.2 0.5): S / A under it, in their order; at it, above
    # it or without a pick: out; no picks at all: none
    assert info_gaps(rows) == [rows[0]] and info_gaps(iter(rows)) == [rows[0]] and info_gaps([{"letter": "S", "pick": None}]) == []
    unit = pages_data(tmp_path).unit("A")
    assert (unit["name"], unit["avg"], unit["pick"], unit["cost"]) == ("单位A", 4.5, 0.1, 1) and "名次差" in unit["rules"]["diff"]
    mid = sorted(b["pick"] for b in unit["builds"])[len(unit["builds"]) // 2] if len(unit["builds"]) % 2 else None
    assert unit["gaps"] == info_gaps(unit["builds"]) and (mid is None or all(b["pick"] < mid for b in unit["gaps"]))
    assert unit["rules"]["gap"].startswith("信息差：") and "中位数" in unit["rules"]["gap"]
    assert not any(k.startswith("_") for r in unit["gaps"] for k in r)


def test_the_routes_answer_the_data_refuse_bad_keys_and_cross_site_and_say_what_failed(tmp_path):
    app = FastAPI()
    register_pages(app, pages_data(tmp_path))
    c = TestClient(app)
    assert [x["key"] for x in c.get("/api/pages/comps").json()["comps"]] == ["blitz:alpha", "blitz:beta"]
    assert c.get("/api/pages/comp", params={"key": "blitz:alpha"}).json()["key"] == "blitz:alpha"
    assert c.get("/api/pages/comp", params={"key": "../etc"}).status_code == 400
    assert c.get("/api/pages/comp", params={"key": "blitz:nope"}).status_code == 404
    assert c.get("/api/pages/unit", params={"id": "A"}).json()["id"] == "A"
    assert c.get("/api/pages/unit", params={"id": "a/b"}).status_code == 400
    for page in ("units", "items", "augments"):
        assert c.get("/api/pages/" + page).status_code == 200
    assert c.get("/api/pages/units", headers={"sec-fetch-site": "cross-site"}).status_code == 403

    class Broken:
        def comps(self):
            raise ValueError("x")

    bad = FastAPI()
    register_pages(bad, Broken())
    r = TestClient(bad).get("/api/pages/comps")
    assert r.status_code == 500 and r.json()["error"].startswith("阵容列表生成失败")


def test_the_panel_page_loads_the_content_pages_and_links_them():
    html = (ROOT / "cloudpeak" / "web" / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r'src="/static/([a-z]+)\.js', html)
    assert scripts.index("pages") > scripts.index("core") and "pages.css" in html
    # the bar's links (#pnav and every other bar of the full view) are nav.js's, loaded before pages.js
    nav = (ROOT / "cloudpeak" / "web" / "nav.js").read_text(encoding="utf-8")
    assert scripts.index("nav") < scripts.index("pages") and 'id="pnav"' in html
    assert set(re.findall(r"'#/([a-z]+)'", nav)) == {"comps", "units", "items", "augments"}
    js = (ROOT / "cloudpeak" / "web" / "pages.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "对局数" not in js and "样本" not in js

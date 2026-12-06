"""The home page's data (cloudpeak.home, /api/home): comp tiers and top-4 rates from the Blitz stats, the
item-fit rule (sample floor, shrink, letters), the trait ladder, the strong augments and the sheet's names.
Synthetic data (test_hand's made-up units, traits and items)."""

import copy

from fastapi.testclient import TestClient

from cloudpeak.home import FIT_MIN_GAMES, fit_letter, home_payload, sheet_name
from cloudpeak.hub import Hub
from cloudpeak.models import AugmentNote, Augment, Comp, CompUnit, Item, Sheets
from cloudpeak.plan import PlanStore
from cloudpeak.server import create_app

from test_hand import BLITZ, META, setdata


def data():
    sd = setdata()
    sd.items.append(Item(id="ART_Orb", names={"zh_cn": "宝珠"}, kind="artifact"))
    sd.augments.append(Augment(id="AUG_English", names={"zh_cn": "Some Augment"}))
    blitz = copy.deepcopy(BLITZ)
    for c, tier, top4 in zip(blitz["comps"], (2, 1, None), (0.6, 0.7, 0.5)):
        if tier:
            c["stats"]["tier"] = tier
        c["stats"]["top4"] = top4
    blitz["comps"][1]["augments"] = ["AUG_Beta"]  # beta is the S comp: its top augment counts 3
    blitz["comps"][0]["augments"] = ["AUG_Gold"]  # alpha is A: 2
    bundle = copy.deepcopy(META)
    bundle["unit_items"] = {
        "units": {"A": {"games": 5000, "avg_place": 4.5}, "D": {"games": 5000, "avg_place": 4.4}, "F": {"games": 5000, "avg_place": 4.0}},
        "items": {"ART_Orb": {"games": 900, "avg_place": 4.1}},
        "unit_items": {
            "A": {"ART_Orb": {"games": 150, "avg_place": 3.5}},  # gain 1.0 * 150 / 200 = 0.75: S
            "D": {"ART_Orb": {"games": 50, "avg_place": 3.8}},   # 0.6 * 50 / 100 = 0.3: A
            "F": {"ART_Orb": {"games": FIT_MIN_GAMES - 1, "avg_place": 2.0}, "I_Blade": {"games": 400, "avg_place": 3.85}},  # too few games
        },
    }
    sheets = Sheets(set_key="19", augment_notes={
        "AUG_Gold": AugmentNote(rating="S"), "AUG_Beta": AugmentNote(rating="S", stages={"2-1": "A", "3-2": "S"}),
        "AUG_BetaCrown": AugmentNote(rating="S"), "D_HeroAugment": AugmentNote(rating="B"), "AUG_English": AugmentNote(rating="S")})
    sheets.comps.append(Comp(id="sheet_beta", name="单位F · Beta Reroll", tier="A", style="2-Cost Reroll", traits=["3 贝塔", "2 阿尔法"],
                             units=[CompUnit(id="F", role="carry", items=["I_Blade"]), CompUnit(id="E")]))
    return sd, sheets, bundle, blitz


def test_comps_take_the_stats_tier_and_top4_and_are_sorted_by_tier_then_placement():
    p = home_payload(*data())
    assert [(c["key"], c["tier"]) for c in p["comps"]] == [("blitz:beta", "S"), ("blitz:alpha", "A"), ("blitz:gamma", None)]
    beta = p["comps"][0]
    assert beta["ids"] == ["blitz:beta", "beta", "beta"] and beta["card"] == "blitz:beta"
    assert beta["avg_place"] == 4.0 and beta["top4"] == 0.7 and beta["carry"]["id"] == "F" and beta["carry"]["name"] == "单位F"
    # active traits from the units: C, E, F play Beta 3 (tier 1 of [2, 3] reached twice); A and C play Alpha 2
    assert [(t["name"], t["count"], t["tier"]) for t in beta["traits"]] == [("贝塔", 3, 2), ("阿尔法", 2, 1)]
    assert p["ladder"][0] == "blitz:beta"  # most active traits among comps with enough games


def test_item_fits_keep_holders_with_enough_games_shrink_the_gain_and_letter_it():
    fits = home_payload(*data())["fits"]
    orb = fits["artifact"][0]
    assert orb["name"] == "宝珠" and orb["avg_place"] == 4.1
    assert [(h["id"], h["gain"], h["letter"]) for h in orb["holders"]] == [("A", 0.75, "S"), ("D", 0.3, "A")]  # F: too few games
    assert orb["fit"] == round((0.75 + 0.3) / 2, 3)
    assert [r["id"] for r in fits["completed"]] == ["I_Blade"] and fits["completed"][0]["holders"][0]["letter"] == "B"  # 0.15 * 400 / 450 = 0.13
    assert [fit_letter(g) for g in (0.6, 0.59, 0.3, 0.1, 0.09, -1)] == ["S", "A", "A", "B", "C", "C"]


def test_strong_augments_are_s_rated_and_ranked_by_the_strong_comps_that_play_them():
    p = home_payload(*data())
    assert p["strong"] == ["AUG_Beta", "AUG_Gold", "AUG_BetaCrown"]  # listed by the S comp, then the A comp, then by name
    names = {a["id"]: a for a in p["augments"]}
    assert "AUG_English" not in names  # the client still names it in English
    assert names["AUG_Beta"]["stages"] == {"2-1": "A"} and names["AUG_Beta"]["desc"] == "贝塔棋子更强。"
    assert names["D_HeroAugment"]["letter"] == "B" and names["AUG_Gold"]["desc"] is None


def test_an_augment_carries_the_rounds_it_is_offered_at_in_stage_order():
    """The comp card's augment tooltip says 回合 3-2 4-2 from the set data's rounds (in stage order, once each)."""
    sd, sheets, bundle, blitz = data()
    aug = next(a for a in sd.augments if a.id == "AUG_Beta")
    aug.rounds = ["4-2", "2-1", "4-2"]
    names = {a["id"]: a for a in home_payload(sd, sheets, bundle, blitz)["augments"]}
    assert names["AUG_Beta"]["rounds"] == ["2-1", "4-2"] and names["AUG_Gold"]["rounds"] == []


def test_the_sheet_comps_keep_their_tier_and_get_the_tables_name():
    sheet = home_payload(*data())["sheet"]
    assert sheet[0]["name"] == "贝塔 · 阿尔法 · 单位F" and sheet[0]["card"] == "academy:sheet_beta" and sheet[0]["tier"] == "A"
    assert sheet[0]["carry"]["id"] == "F" and sheet[0]["traits"] == ["贝塔", "阿尔法"]
    assert sheet_name("泽丽 · Goth Baddie", ["3 迅击鼓手", "3 爵士乐"]) == "迅击鼓手 · 爵士乐 · 泽丽"


def test_the_home_route_answers_the_data_a_404_without_it_and_the_error_in_chinese(tmp_path):
    def app(home):
        return TestClient(create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {},
                                     valid_comp_ids=lambda: set(), icon_dir=tmp_path / "icons", home_data=home))

    assert app(lambda: {"comps": []}).get("/api/home").json() == {"comps": []}
    assert app(None).get("/api/home").status_code == 404

    def boom():
        raise ValueError("x")

    r = app(boom).get("/api/home")
    assert r.status_code == 500 and r.json()["error"].startswith("首页数据生成失败")
    assert app(lambda: {}).get("/api/home", headers={"sec-fetch-site": "cross-site"}).status_code == 403

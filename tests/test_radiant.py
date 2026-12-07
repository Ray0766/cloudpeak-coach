"""光明装推荐 (Ray 2026-12-07: 我还要一个阵容里谁带光明装胜率最高的推荐; pages.radiant_picks): which of a comp's units
gains most from a radiant item and which, by the 弈子 tables' 名次差 (row_stats), from the radiant items' own rows only
(an ordinary item never stands in), with enough boards (RADIANT_MIN_GAMES); the unit's best 光装 on the 弈子 page is the
first of them; the strip's radiant choice (items.who_gains / armory_choice) scores with the same rows, so the card and the
strip give one answer. Synthetic set data and table."""

from __future__ import annotations

import pytest

import test_items as ti
from cloudpeak import items as it
from cloudpeak.models import Item
from cloudpeak.pages import RADIANT_ITEMS, RADIANT_MIN_GAMES, RADIANT_UNITS, radiant_picks, radiant_row, row_stats, special_items

R_IE, R_BT, R_GB, R_WM = "DA_InfinityEdgeRadiant", "DA_BloodthirsterRadiant", "DA_HextechGunbladeRadiant", "DA_WarmogsArmorRadiant"


def setdata():
    sd = ti.setdata()
    sd.items = [i for i in sd.items if i.id != R_IE] + [
        Item(id=R_IE, names={"zh_cn": "光明版无尽之刃"}, kind="radiant"), Item(id=R_BT, names={"zh_cn": "光明版饮血剑"}, kind="radiant"),
        Item(id=R_GB, names={"zh_cn": "光明版枪刃"}, kind="radiant"), Item(id=R_WM, names={"zh_cn": "光明版狂徒"}, kind="radiant")]
    return sd


def s(games, avg, top4=None, win=None):
    return {"games": games, "avg_place": avg, "top4": top4, "win": win}


def table():
    return {"source": "metatft", "set_key": "19", "updated": 1,
            "units": {"A": s(10000, 4.5), "B": s(10000, 4.6), "C": s(10000, 5.0)}, "items": {},
            "unit_items": {
                "A": {R_IE: s(3000, 3.6, 0.70, 0.15), R_BT: s(2000, 4.0, 0.62, 0.21),
                      R_GB: s(RADIANT_MIN_GAMES - 1, 2.0),  # far better, but too few boards of its own
                      ti.IE: s(5000, 3.9)},  # an ordinary item: never in the radiant picks
                "B": {R_BT: s(1500, 4.1, 0.60, 0.20), R_WM: s(800, 4.8)},  # worse with 光明狂徒 than without: never named
                "C": {ti.IE: s(1000, 3.0)},  # only the ordinary 无尽: no radiant pick (no proxy)
            }}


def key(n, avg, G, A):
    return row_stats(n, avg, G, A, pick=None)["_key"]


def test_the_comps_picks_are_its_units_that_gain_most_each_with_its_best_radiant_items():
    sd = setdata()
    got = radiant_picks(["A", "B", "C", "A"], table(), sd)
    assert RADIANT_UNITS == 2 and RADIANT_ITEMS == 2 and got["min_games"] == RADIANT_MIN_GAMES == 500
    assert [u["id"] for u in got["units"]] == ["A", "B"]  # by each unit's best shrunk 名次差: A's 光明无尽 before B's 光明饮血
    a, b = got["units"]
    assert (a["name"], a["cost"]) == ("甲", 4)
    assert [r["item"]["id"] for r in a["items"]] == [R_IE, R_BT] and [r["item"]["id"] for r in b["items"]] == [R_BT]
    ie = a["items"][0]
    # the 弈子 tables' row: 名次差 against the unit's boards without it, its letter, boards, the rates as the source has them
    want = row_stats(3000, 3.6, 10000, 4.5, pick=None, top4=0.70, win=0.15)
    assert {k: ie[k] for k in ("diff", "letter", "avg", "top4", "win")} == {k: want[k] for k in ("diff", "letter", "avg", "top4", "win")}
    assert ie["games"] == 3000 and ie["diff"] == -1.29 and ie["letter"] == "S" and not any(k.startswith("_") for k in ie)
    assert key(3000, 3.6, 10000, 4.5) < key(1500, 4.1, 10000, 4.6) < 0
    assert "名次差" in got["rule"] and "500" in got["rule"] and "不拿普通版代替" in got["rule"]
    assert radiant_picks(["C"], table(), sd) is None and radiant_picks(["A"], None, sd) is None and radiant_picks([], table(), sd) is None


def test_a_units_best_radiant_on_the_units_page_is_the_first_of_its_picks_with_enough_boards():
    sd = setdata()
    assert special_items("A", table(), sd)["radiant"]["item"]["id"] == R_IE  # not the 499-board 光明枪刃
    t = table()
    t["unit_items"]["A"][R_GB]["games"] = RADIANT_MIN_GAMES
    assert special_items("A", t, sd)["radiant"]["item"]["id"] == R_GB == radiant_picks(["A"], t, sd)["units"][0]["items"][0]["item"]["id"]


def test_one_radiant_row_better_or_not_and_none_without_its_own_row():
    sd = setdata()
    worse = radiant_row("B", R_WM, table(), sd)
    assert worse["diff"] > 0 and worse["games"] == 800  # the strip scores it (low), the card never names it
    assert radiant_row("C", R_IE, table(), sd) is None  # the ordinary 无尽's row does not stand in
    assert radiant_row("A", R_GB, table(), sd) is None and radiant_row("A", ti.IE, table(), sd) is None


def test_the_strips_radiant_choice_and_the_cards_picks_are_one_answer():
    sd = setdata()
    b = dict(ti.bundle(), unit_items=table())
    card = radiant_picks(["A", "B", "C"], b["unit_items"], sd)
    res = it.armory_choice([R_BT, R_IE], ti.match(), sd, b, ti.blitz(), "c_x")
    best = res["options"][0]
    assert best["id"] == card["units"][0]["items"][0]["item"]["id"] == R_IE
    assert best["best"]["unit"] == card["units"][0]["id"] == "A"
    assert best["value"] == pytest.approx(-key(3000, 3.6, 10000, 4.5), abs=1e-3)
    assert best["best"]["radiant"]["diff"] == card["units"][0]["items"][0]["diff"]
    assert "名次差 -1.29" in best["text"] and "登顶率 15.0%" in best["text"] and "和阵容卡的光明装推荐同一口径" in best["text"]
    # a unit without the radiant item's own row: the earlier rule (its ordinary version, said so), not the card's
    ctx = it._Ctx(ti.match(), sd, b, ti.blitz(), "c_x")
    c = next(h for h in it.who_gains(R_IE, ctx, top=5) if h["unit"] == "C")
    assert "radiant" not in c and "用普通版" in c["text"]


def test_the_strip_follows_the_card_over_a_carry_first_and_over_an_ordinary_items_stand_in():
    """The card's top pick is a unit of the comp that is not one of its carries (C, 丙), and another offered radiant item
    has no row of its own, only its ordinary version's (光明狂徒 on B), scored higher: the strip still takes the card's."""
    sd = setdata()
    t = table()
    del t["unit_items"]["A"][R_IE]
    t["unit_items"]["A"][R_BT] = s(2000, 4.3)
    t["unit_items"]["C"][R_BT] = s(1500, 4.6, 0.55, 0.12)
    del t["unit_items"]["B"][R_WM], t["unit_items"]["B"][R_BT]
    t["unit_items"]["B"][ti.WARMOG] = s(6000, 4.0)  # 光明狂徒 on B: its ordinary 狂徒's row stands in (the earlier rule)
    b = dict(ti.bundle(), unit_items=t)
    card = radiant_picks(["A", "B", "C"], t, sd)
    assert (card["units"][0]["id"], card["units"][0]["items"][0]["item"]["id"]) == ("C", R_BT)
    ctx = it._Ctx(ti.match(), sd, b, ti.blitz(), "c_x")
    assert [h["unit"] for h in it.who_gains(R_BT, ctx, top=5)][:2] == ["C", "A"]  # the card's rule first, carry or not
    stand_in = it.who_gains(R_WM, ctx, top=1)[0]
    assert stand_in["unit"] == "B" and "radiant" not in stand_in and stand_in["value"] > -key(1500, 4.6, 10000, 5.0)
    res = it.armory_choice([R_WM, R_BT], ti.match(), sd, b, ti.blitz(), "c_x")
    assert [o["id"] for o in res["options"]] == [R_BT, R_WM] and res["pick"] == R_BT and res["options"][0]["best"]["unit"] == "C"

"""One comp, one entry (Ray, 2026-11-30: "一样的阵容只保留一个"): copies of a comp (``comps.same_comps``) are one family;
the comps table (``home.stat_comps``), 热门阵容 (``pages.comp_rows``), the target and its alternatives
(``panel.target_view``) and the card (``panel.card_for``) keep one entry and list the others under it. Synthetic data
(tests/test_items_match.py's set)."""

import copy

from cloudpeak.comps import Lookup, candidates, hand_context, score_all
from cloudpeak.home import stat_comps
from cloudpeak.pages import comp_rows
from cloudpeak.panel import PanelInput, card_for, target_view
from cloudpeak.recommend import holdings

from test_items_match import bcomp, bunit, setdata


def blitz():
    """ad1 and ad2: one main carry (Ad), one main trait, four of five units alike - one comp, ad1 (S, the better place)
    its head; ap: another carry, another comp."""
    ad1 = bcomp("ad1", [bunit("Ad", ["IE"]), bunit("Tk"), bunit("Fx"), bunit("Gx"), bunit("Hx")], ["Ad"], avg=3.9, games=900)
    ad2 = bcomp("ad2", [bunit("Ad", ["IE"]), bunit("Tk"), bunit("Fx"), bunit("Gx"), bunit("Ix")], ["Ad"], avg=4.3, games=400)
    ap = bcomp("ap", [bunit("Ap", ["Cap"]), bunit("Tk"), bunit("Fx"), bunit("Hx")], ["Ap"], avg=4.1, games=700)
    ad2["name_ids"] = ["Ad", "Ix"]  # another name: one comp by its units, not by a shared name
    for c, tier in ((ad1, 1), (ad2, 2), (ap, 2)):
        c["stats"]["tier"] = tier
    return {"comps": [ad1, ad2, ap]}


def test_the_comps_table_keeps_the_better_copy_and_lists_the_other_under_it():
    sd = setdata()
    rows = stat_comps(blitz(), None, Lookup(sd))
    assert [r["key"] for r in rows] == ["blitz:ad1", "blitz:ap"]
    v = rows[0]["variants"]
    assert [(x["key"], x["tier"], x["avg_place"], x["games"], x["source"]) for x in v] == [("blitz:ad2", "A", 4.3, 400, "blitz")]
    assert rows[1]["variants"] == []


def test_the_hot_comps_rows_fold_a_copy_under_its_comp():
    sd = setdata()
    rows = {r["key"]: r for r in comp_rows(sd, None, None, blitz())}
    assert rows["blitz:ad1"]["of"] is None and rows["blitz:ad1"]["copies"] == ["blitz:ad2"]
    assert rows["blitz:ad2"]["of"] == "blitz:ad1" and rows["blitz:ad2"]["copies"] == []
    assert rows["blitz:ap"]["of"] is None and rows["blitz:ap"]["copies"] == []


def test_the_target_lists_its_copies_and_its_alternatives_are_other_comps():
    sd = setdata()
    cands = candidates(None, blitz(), sd)
    board = [{"id": "Ad", "star": 1, "items": []}, {"id": "Tk", "star": 1, "items": []}, {"id": "Gx", "star": 1, "items": []}]
    sc = score_all(cands, holdings({"units": {}}, board), board, [], sd, hand=hand_context([], [], board, sd, stage="3-2"))
    t = target_view({"key": "blitz:ad1", "name": next(c["name"] for c in cands if c["key"] == "blitz:ad1"), "pinned": False},
                    sc, {}, Lookup(sd), None, 0.05, board=board)
    assert [v["key"] for v in t["variants"]] == ["blitz:ad2"] and t["variants"][0]["plus"] == ["单位Ix"] and t["variants"][0]["minus"] == ["单位Hx"]
    assert [a["key"] for a in t["alternatives"]] == ["blitz:ap"]  # not ad2: it is the target's comp
    assert t["alternatives"][0]["variants"] == []


def test_the_card_of_a_comp_lists_its_copies():
    sd = setdata()
    b = blitz()
    cands = candidates(None, b, sd)
    inp = PanelInput(setdata=sd, blitz=copy.deepcopy(b))
    card = card_for(inp, "blitz:ad2", cands)
    assert card is not None and [v["key"] for v in card["variants"]] == ["blitz:ad1"]
    assert card_for(inp, "blitz:ap", cands)["variants"] == []

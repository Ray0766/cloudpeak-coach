"""The unit the lobby's encounter hands me (Ray, 2026-11-30: "城邦送个5费的；那最好是能够后期能用上"): read from the
client-log ledger's ``encounter_gift`` (``comps.encounter_gift``; which purchase was the gift is the ledger's to say),
a comp it is in gets "用得上城邦送的 X" (``_hand_terms``' encounter term), a comp whose main carry it is is fixed by it
like an augment (``fixed_reasons``: 城邦定死, above a better tier early), and the 上场 advice leaves it out until it can be
fielded (``gift_held_back`` / ``fielding``). Synthetic data (tests/test_items_match.py's set)."""

from cloudpeak.comps import (W_ENCOUNTER_GIFT, Lookup, candidates, encounter_gift, fielding, gift_held_back, hand_context,
                             score_all)
from cloudpeak.models import Encounter
from cloudpeak.panel import _values, pick_reasons
from cloudpeak.recommend import holdings

from test_tier import blitz
from test_items_match import setdata

STAR = Encounter(id="DA_19_5CostEncounter", names={"zh_cn": "顶流明星"}, desc={"zh_cn": "获得1个携带着1件推荐装备的5费弈子，该弈子在4-6回合前无法登场。"})


def sd_with_encounter():
    sd = setdata()
    sd.encounters.append(STAR)
    return sd


def match(gift, encounter_unit="Ad"):
    return {"ledger": {"encounter": {"unit": encounter_unit}, "encounter_gift": gift, "units": {}}, "me": {"board": []}}


def test_the_gift_is_read_with_the_stage_its_encounter_says_it_cannot_be_fielded_before():
    sd = sd_with_encounter()
    g = encounter_gift(match({"unit": "Ap", "items": ["Cap"], "encounter": "DA_19_5CostEncounter"}), sd)
    assert g == {"unit": "Ap", "name": "单位Ap", "cost": 4, "items": ["Cap"], "until": "4-6", "encounter": "DA_19_5CostEncounter",
                 "encounter_name": "顶流明星"}
    assert encounter_gift(match({"unit": "Ap", "until": "3-2"}), sd)["until"] == "3-2"  # the field's own stage first
    assert encounter_gift(match(None), sd) is None and encounter_gift(match({"unit": "NotAUnit"}), sd) is None
    assert encounter_gift({"ledger": {}}, sd) is None and encounter_gift(None, sd) is None


def scored(gift, board, stage):
    sd = sd_with_encounter()
    g = encounter_gift(match(gift), sd)
    hand = hand_context([], [], board, sd, stage=stage, gift=g)
    star = {u["id"]: u["star"] for u in board}
    return score_all(candidates(None, blitz(), sd), holdings({"units": {}}, board), board, [], sd, hand=hand), star, hand


def test_a_comp_that_uses_the_gift_says_so_and_one_whose_main_carry_it_is_is_fixed_by_it():
    board = [{"id": "Tk", "star": 1, "items": []}, {"id": "Fx", "star": 1, "items": []}]
    # the gift is the A comp's main carry (Ad): 城邦定死, above the S comp (ap) early
    sc, star, _ = scored({"unit": "Ad", "encounter": "DA_19_5CostEncounter"}, board, "2-1")
    ad, ap = (next(x for x in sc if x["comp"]["key"] == k) for k in ("blitz:ad", "blitz:ap"))
    assert ad["breakdown"]["encounter"]["points"] == round(W_ENCOUNTER_GIFT, 3) and ap["breakdown"]["encounter"]["points"] == 0
    assert ad["fixed"] == [{"kind": "encounter", "text": "城邦定死：送的 单位Ad 是这套的主C"}]
    assert _values(sc, star, 0.05)[1][0]["comp"]["key"] == "blitz:ad"
    assert ad["breakdown"]["carry"]["held"]  # the main carry is in hand: no missing-carry cut
    assert {"key": "encounter", "text": "用得上城邦送的 单位Ad（4-6 起能上场）"} in pick_reasons(ad)["good"]
    # a unit both comps have (Tk is not a main carry): both say it, neither is fixed by it, the S comp stays first
    sc, star, _ = scored({"unit": "Tk", "encounter": "DA_19_5CostEncounter"}, board, "2-1")
    assert all(x["breakdown"]["encounter"]["points"] > 0 and not x["fixed"] for x in sc)
    assert _values(sc, star, 0.05)[1][0]["comp"]["key"] == "blitz:ap"


def test_the_field_advice_leaves_the_gift_out_until_it_can_be_fielded():
    sd = sd_with_encounter()
    lk = Lookup(sd)
    board = [{"id": "Tk", "star": 1, "items": []}]
    g = encounter_gift(match({"unit": "Ap", "encounter": "DA_19_5CostEncounter"}), sd)
    held = holdings({"units": {"Ap": {"copies": 1}}}, board)
    before = hand_context([], [], board, sd, stage="3-2", gift=g)
    assert gift_held_back(before) == {"Ap": "4-6"}
    f = fielding(board, held, 2, None, lk, gift_held_back(before))
    assert "Ap" not in [x["id"] for x in f["field"]] and f["held_back"] == [{"id": "Ap", "name": "单位Ap", "until": "4-6"}]
    assert "城邦送的 单位Ap 4-6 前不能上场" in f["note"]
    after = hand_context([], [], board, sd, stage="4-6", gift=g)
    assert gift_held_back(after) == {} and "Ap" in [x["id"] for x in fielding(board, held, 2, None, lk, gift_held_back(after))["field"]]
    assert gift_held_back(hand_context([], [], board, sd, stage="3-2", gift=dict(g, until=None))) == {}  # no stage said: no hold

"""Augment advice: stage letters, composite score and pick, per-slot rerolls, hero augments, pick record.

All fixtures are synthetic (made-up ids and names)."""

import json

import pytest

from cloudpeak.augments import (
    BLITZ_LIST_BONUS,
    COMP_TIER_WEIGHT,
    FIT_TRAIT_IN_TARGET,
    FIT_TRAIT_MISSING,
    FIT_TRAIT_ON_BOARD,
    LETTER_OFFSET,
    REROLL_MARGIN,
    AugmentPicks,
    augments_state,
    board_traits,
    eligible_pool,
    hero_info,
    hero_unit,
    offer_stage,
    reroll_advice,
    resolve_target,
    stage_letter,
    stage_tilts,
)
from cloudpeak.detect import REROLLS_PER_SLOT, OfferSlots, OfferTracker
from cloudpeak.models import (
    Augment,
    AugmentMatch,
    AugmentNote,
    Champion,
    Comp,
    CompUnit,
    Item,
    Offer,
    SetData,
    Sheets,
    Trait,
)


def _aug(aid, tier="silver", rounds=("3-2",), traits=(), tags=(), manual=(), name=None, desc=""):
    return Augment(id=aid, names={"zh_cn": name or aid}, tier=tier, rounds=list(rounds), associated_traits=list(traits),
                   tags=list(tags), manual_tags=list(manual), desc={"zh_cn": desc})


def make_setdata():
    augs = [
        _aug("X_Good", name="好卡"),
        _aug("X_Plain", name="普通卡"),
        _aug("X_Weak", name="弱卡"),
        _aug("X_Other", name="另一张"),
        _aug("X_Late", rounds=("4-2",), name="后期卡"),
        _aug("X_Gold", tier="gold", rounds=("3-2", "4-2")),
        _aug("X_StarCirclet", traits=["T_Star"], name="星之环"),
        _aug("X_Unrated", rounds=("2-1", "3-2")),
        _aug("U_Hero_HeroAugment", rounds=("2-1",), tags=["Augment.Category.Hero"], name="英雄卡", desc="获得1个【小英雄】。"),
        _aug("X_Pyramid", rounds=(), tags=["Augment.ExcludeFromCatalog"]),
    ]
    champs = [
        Champion(id="U_A", names={"zh_cn": "甲"}, cost=1, traits=["T_Star"]),
        Champion(id="U_B", names={"zh_cn": "乙"}, cost=2, traits=["T_Star", "T_Guard"]),
        Champion(id="U_C", names={"zh_cn": "丙"}, cost=3, traits=["T_Guard"]),
        Champion(id="U_Hero", names={"zh_cn": "小英雄"}, cost=1, traits=["T_Guard"]),
    ]
    traits = [
        Trait(id="T_Star", names={"zh_cn": "星"}, breakpoints=[2, 4], units=["U_A", "U_B"]),
        Trait(id="T_Guard", names={"zh_cn": "卫"}, breakpoints=[2], units=["U_B", "U_C", "U_Hero"]),
    ]
    items = [Item(id="I_Sword", names={"zh_cn": "剑"}), Item(id="I_Bow", names={"zh_cn": "弓"})]
    return SetData(set_key="99", augments=augs, champions=champs, traits=traits, items=items)


def make_sheets():
    notes = {
        "X_Good": AugmentNote(rating="A", stages={"3-2": "S"}),
        "X_Plain": AugmentNote(rating="A", stages={"3-2": "A"}),
        "X_Weak": AugmentNote(rating="B", stages={"3-2": "C"}),
        "X_Other": AugmentNote(rating="A"),  # no stage letter: falls back to the overall rating
        "X_StarCirclet": AugmentNote(rating="B", stages={"3-2": "B"}),
        "X_Late": AugmentNote(rating="A", stages={"4-2": "A"}),
    }
    comps = [Comp(id="star_comp", name="星之阵", units=[CompUnit(id="U_A"), CompUnit(id="U_B")], augments=["X_Plain"])]
    return Sheets(set_key="99", augment_notes=notes, comps=comps)


def make_blitz():
    return {
        "comps": [
            {"id": "c_star", "slug": "star", "name_ids": ["T_Star", "U_B"], "carry_units": ["U_B"],
             "units": [{"id": "U_A", "items": []}, {"id": "U_B", "items": ["I_Sword"]}],
             "traits": [{"id": "T_Star", "tier": 1}], "augments": ["X_StarCirclet"],
             "stats": {"avg_placement": 4.1, "nb_games": 900}, "metatft": {"id": "100", "overlap": 1.0}},
            {"id": "c_hero", "slug": "hero", "name_ids": ["T_Guard", "U_Hero"], "carry_units": ["U_Hero"],
             "units": [{"id": "U_Hero", "items": ["I_Bow"]}, {"id": "U_C", "items": []}],
             "traits": [{"id": "T_Guard", "tier": 1}], "augments": ["U_Hero_HeroAugment"],
             "stats": {"avg_placement": 4.4, "nb_games": 300}, "metatft": None},
        ]
    }


def make_bundle():
    return {
        "comps": [
            {"id": "100", "units": ["U_A", "U_B"], "traits": ["T_Star_1"], "name_parts": ["T_Star", "U_B"], "avg_place": 4.0, "games": 5000,
             "builds": [{"unit": "U_B", "items": ["I_Sword"], "games": 500, "avg_place": 3.5}]},
            {"id": "200", "units": ["U_Hero", "U_C"], "traits": ["T_Guard_1"], "name_parts": ["U_Hero"], "avg_place": 4.6, "games": 3000,
             "builds": [{"unit": "U_Hero", "items": ["I_Bow", "I_Sword"], "games": 400, "avg_place": 4.2},
                        {"unit": "U_Hero", "items": ["I_Sword"], "games": 50, "avg_place": 3.0}]},
        ],
        "augment_tiers": {},
        "comp_augment_tiers": {"100": {"X_Weak": "S"}},
    }


def _offer(*ids, score=100.0):
    return Offer(options=[AugmentMatch(augment_id=i, score=score, ocr_text=i or "未知卡", box=(n * 900.0, 0, n * 900.0 + 400, 60))
                          for n, i in enumerate(ids)])


def _match(units):
    return {"game_id": 1, "me": {"board": [{"id": u, "star": 1, "items": []} for u in units]},
            "last_write": {"write": 1, "stage": "3-1", "length_s": 900}}


# ------------------------------------------------------------------- stage


def test_hud_stage_before_the_screen_maps_to_the_next_augment_round():
    sd = make_setdata()
    st = offer_stage("3-1", ["X_Good", "X_Gold"], sd)
    assert st["value"] == "3-2" and st["source"] == "hud+rounds"
    assert offer_stage("3-2", [], sd)["value"] == "3-2"
    assert offer_stage("1-4", [], sd)["source"] == "hud"


def test_card_rounds_decide_when_the_hud_is_missing_or_disagrees():
    sd = make_setdata()
    assert offer_stage(None, ["X_Good", "X_Gold"], sd)["value"] == "3-2"  # {3-2} & {3-2, 4-2}
    st = offer_stage("1-2", ["X_Late"], sd)  # stale HUD says 2-1, the card is 4-2 only
    assert st["value"] == "4-2" and st["source"] == "rounds"
    amb = offer_stage(None, ["X_Gold"], sd)
    assert amb["value"] is None and amb["candidates"] == ["3-2", "4-2"]


def test_stage_letter_and_overall_fallback():
    sh = make_sheets()
    assert stage_letter("X_Good", "3-2", sh)["value"] == "S"
    fb = stage_letter("X_Other", "3-2", sh)
    assert fb["value"] == "A" and fb["fallback"] and fb["stage"] is None
    assert stage_letter("X_Unrated", "3-2", sh)["value"] is None


def test_stage_tilt_only_when_academy_letters_move_a_category():
    sd = SetData(set_key="99", augments=[_aug(f"E{i}", manual=["econ"]) for i in range(25)])
    shifted = Sheets(set_key="99", augment_notes={f"E{i}": AugmentNote(rating="A", stages={"4-2": "B"}) for i in range(25)})
    assert stage_tilts(sd, shifted) == {("econ", "4-2"): pytest.approx(0.15)}
    flat = Sheets(set_key="99", augment_notes={f"E{i}": AugmentNote(rating="A", stages={"4-2": "A"}) for i in range(25)})
    assert stage_tilts(sd, flat) == {}


# ----------------------------------------------------------------- scoring


def test_letters_become_placement_offsets_and_the_best_card_is_the_pick():
    sd, sh = make_setdata(), make_sheets()
    st = augments_state(_offer("X_Plain", "X_Good", "X_Weak"), {"stage": "3-1"}, None, sd, sh, None, None, None)
    totals = {c["id"]: c["total"] for c in st["cards"]}
    assert totals == {"X_Plain": LETTER_OFFSET["A"], "X_Good": LETTER_OFFSET["S"], "X_Weak": LETTER_OFFSET["C"]}
    assert [c["pick"] for c in st["cards"]] == [False, True, False]
    assert [c["slot"] for c in st["cards"]] == [0, 1, 2]  # screen order kept
    assert st["pick"]["slot"] == 1 and "好卡" in st["pick"]["reason"] and "S" in st["pick"]["reason"]
    assert st["rarity"]["tier"] == "silver" and st["stage"]["value"] == "3-2"
    json.dumps(st)  # the panel gets plain JSON


def test_trait_fit_against_target_comp_and_board():
    sd, sh, blitz, bundle = make_setdata(), make_sheets(), make_blitz(), make_bundle()
    offer = _offer("X_StarCirclet", "X_Plain", "X_Other")
    with_target = augments_state(offer, {"stage": "3-1"}, None, sd, sh, bundle, blitz, "c_star")
    circ = with_target["cards"][0]
    keys = {p["key"]: p["value"] for p in circ["breakdown"]}
    assert keys["trait_target"] == FIT_TRAIT_IN_TARGET and keys["comp_list_blitz"] == BLITZ_LIST_BONUS
    assert circ["total"] == pytest.approx(LETTER_OFFSET["B"] + FIT_TRAIT_IN_TARGET + BLITZ_LIST_BONUS)
    assert with_target["cards"][2]["total"] == pytest.approx(LETTER_OFFSET["A"])  # no fit: below the circlet now
    # the target's Academy guide (linked by shared units) lists X_Plain
    plain = {p["key"] for p in with_target["cards"][1]["breakdown"]}
    assert "comp_list_academy" in plain
    off_target = augments_state(offer, {"stage": "3-1"}, None, sd, sh, bundle, blitz, "c_hero")
    assert {p["key"]: p["value"] for p in off_target["cards"][0]["breakdown"]}["trait_missing"] == FIT_TRAIT_MISSING
    board_only = augments_state(offer, {"stage": "3-1"}, _match(["U_A", "U_B"]), sd, sh, None, None, None)
    assert {p["key"]: p["value"] for p in board_only["cards"][0]["breakdown"]}["trait_board"] == FIT_TRAIT_ON_BOARD
    assert board_only["board"]["as_of"] == {"write": 1, "stage": "3-1", "length_s": 900}


def test_metatft_in_comp_letter_counts_in_full():
    sd, sh, blitz, bundle = make_setdata(), make_sheets(), make_blitz(), make_bundle()
    st = augments_state(_offer("X_Weak", "X_Plain"), {"stage": "3-1"}, None, sd, sh, bundle, blitz, "100")
    weak = {p["key"]: p["value"] for p in st["cards"][0]["breakdown"]}
    assert COMP_TIER_WEIGHT == 1.0 and weak["comp_tier"] == pytest.approx(LETTER_OFFSET["S"])
    assert st["target"]["source"] == "metatft" and st["target"]["linked"]["blitz"] == "c_star"


def test_resolve_target_in_every_id_space():
    sd, sh, blitz, bundle = make_setdata(), make_sheets(), make_blitz(), make_bundle()
    b = resolve_target("c_star", bundle, blitz, sh, sd)
    assert b["source"] == "blitz" and b["metatft"]["id"] == "100" and b["academy"].id == "star_comp"
    assert b["traits"]["T_Star"] >= 1 and b["name"] == "星 · 乙"
    a = resolve_target("star_comp", bundle, blitz, sh, sd)
    assert a["source"] == "academy" and a["blitz"]["id"] == "c_star" and a["metatft"]["id"] == "100"
    assert resolve_target("nope", bundle, blitz, sh, sd)["found"] is False
    assert resolve_target(None, bundle, blitz, sh, sd) is None


def test_unrecognised_card_is_shown_but_not_scored():
    sd, sh = make_setdata(), make_sheets()
    st = augments_state(_offer("X_Plain", "", "X_Good"), None, None, sd, sh, None, None, None)
    unk = st["cards"][1]
    assert not unk["recognized"] and unk["total"] is None and unk["name"] == "未知卡"
    assert st["pick"]["id"] == "X_Good"
    assert augments_state(None, None, None, sd, sh, None, None, None) is None


def test_board_traits_count_distinct_units():
    sd = make_setdata()
    t = board_traits([{"id": "U_A"}, {"id": "U_A"}, {"id": "U_B"}, {"id": "U_C"}], sd)
    assert t["T_Star"] == {"count": 2, "tier": 1} and t["T_Guard"] == {"count": 2, "tier": 1}


# ------------------------------------------------------------------ reroll


def test_pool_is_same_rarity_at_this_round_minus_what_was_seen():
    sd = make_setdata()
    ids = {a.id for a in eligible_pool(sd, "silver", "3-2", exclude=["X_Good"])}
    assert ids == {"X_Plain", "X_Weak", "X_Other", "X_StarCirclet", "X_Unrated"}
    assert "X_Late" in {a.id for a in eligible_pool(sd, "silver", "4-2")}
    assert eligible_pool(sd, None, "3-2") == []


def test_reroll_advice_against_the_expected_random_card():
    pool = [-0.3, -0.15, -0.15, 0.0]  # expected -0.15
    worse = reroll_advice(0.15, -0.3, -0.3, pool, 2)
    assert worse["advice"] == "reroll" and worse["expected"] == pytest.approx(-0.15) and worse["delta"] > REROLL_MARGIN
    ok = reroll_advice(-0.15, -0.15, -0.15, pool, 2, is_pick=True)
    assert ok["advice"] == "keep"
    free = reroll_advice(-0.15, -0.15, -0.15, pool, 1, is_pick=False)  # a tie: rerolling the other copy costs nothing
    assert free["advice"] == "free" and free["gain"] > 0 and free["p_beats_pick"] == pytest.approx(0.25)
    assert reroll_advice(0.3, -0.3, -0.3, pool, 0)["advice"] == "none_left"
    assert reroll_advice(0.0, 0.0, 0.0, [], 2)["advice"] == "unknown"
    pick = reroll_advice(-0.3, -0.3, -0.15, pool, 2, is_pick=True)
    assert pick["gain"] < 0  # rerolling the pick would lose it


def test_offer_slots_count_rerolls_per_card():
    """The 3-2 selection of a real game: slot 0 once, slot 1 once, slot 2 twice (button greyed)."""
    t = OfferTracker(confirm_frames=1, release_s=2.5)
    ev = t.update(_offer("a", "b", "c"), 100.0)
    oid = ev["offer_id"]
    assert ev["type"] == "offer_open" and ev["rerolled"] == []
    for ids, slot in ((("d", "b", "c"), 0), (("d", "e", "c"), 1), (("d", "e", "f"), 2), (("d", "e", "g"), 2)):
        ev = t.update(_offer(*ids), 101.0 + slot)
        assert ev["type"] == "offer_change" and ev["rerolled"] == [slot] and ev["offer_id"] == oid
    slots = ev["slots"]
    assert [s["rerolls"] for s in slots] == [1, 1, 2]
    assert [s["rerolls_left"] for s in slots] == [REROLLS_PER_SLOT - 1, REROLLS_PER_SLOT - 1, 0]
    assert slots[2]["shown"] == ["c", "f", "g"]
    assert t.slots.seen() == ["a", "d", "b", "e", "c", "f", "g"]


def test_two_slots_changing_in_one_reading_and_a_flicker_keep_the_offer():
    t = OfferTracker(confirm_frames=1, release_s=2.5, reopen_s=6.0)
    oid = t.update(_offer("a", "b", "c"), 10.0)["offer_id"]
    ev = t.update(_offer("x", "y", "c"), 23.0)
    assert ev["rerolled"] == [0, 1]
    t.update(None, 24.0)
    assert t.update(None, 26.0)["type"] == "offer_close"
    ev = t.update(_offer("x", "y", "c"), 27.0)  # back within reopen_s: the same selection
    assert ev["type"] == "offer_open" and ev["resumed"] and ev["offer_id"] == oid
    assert [s["rerolls"] for s in ev["slots"]] == [1, 1, 0]
    t.update(None, 28.0)
    t.update(None, 31.0)
    later = t.update(_offer("p", "q", "r"), 300.0)  # the next augment round
    assert not later["resumed"] and later["offer_id"] != oid
    assert [s["rerolls"] for s in later["slots"]] == [0, 0, 0]


def test_a_hidden_card_is_not_a_reroll_and_a_better_reading_is_not_either():
    slots = OfferSlots(1, _offer("a", "", "c"), 0.0)
    a_c = Offer(options=[_offer("a", "x", "c").options[0], _offer("a", "x", "c").options[2]])  # at their own positions
    assert slots.apply(a_c, 1.0) == []  # middle card hidden by the cursor
    assert slots.apply(_offer("a", "b", "c"), 2.0) == []  # the unrecognised name now reads as "b"
    assert slots.ids() == ["a", "b", "c"] and [s.rerolls for s in slots.slots] == [0, 0, 0]


def test_snapshot_feeds_the_panel_with_rerolls_left():
    sd, sh = make_setdata(), make_sheets()
    t = OfferTracker(confirm_frames=1)
    t.update(_offer("X_Weak", "X_Plain", "X_Other"), 1.0)
    t.update(_offer("X_Weak", "X_Plain", "X_Good"), 2.0)
    snap = t.snapshot()
    assert snap["state"] == "active" and snap["slots"][2]["rerolls"] == 1
    st = augments_state(snap, {"stage": "3-1"}, None, sd, sh, None, None, None)
    assert st["offer_id"] == snap["offer_id"] and st["state"] == "active"
    cards = st["cards"]
    assert cards[2]["rerolls_left"] == REROLLS_PER_SLOT - 1 and cards[2]["shown"] == ["另一张", "好卡"]
    assert cards[0]["reroll"]["advice"] == "reroll"  # C at 3-2: worse than a random silver card
    assert st["pool"]["size"] == 2 and st["pool"]["expected"] == 0.0  # X_StarCirclet (B), X_Unrated (unrated = B)
    json.dumps(st)


# -------------------------------------------------------------------- hero


def test_hero_augment_maps_to_its_unit_and_its_comps():
    sd, blitz, bundle = make_setdata(), make_blitz(), make_bundle()
    hero = sd.augment_by_id()["U_Hero_HeroAugment"]
    assert hero_unit(hero, sd) == "U_Hero"
    assert hero_unit(sd.augment_by_id()["X_Good"], sd) is None
    info = hero_info(hero, sd, bundle, blitz, {"U_Hero"}, None)
    assert info["unit"]["name"] == "小英雄" and info["on_board"] is True
    srcs = [(c["source"], c["id"]) for c in info["comps"]]
    assert ("blitz", "c_hero") in srcs and ("metatft", "200") in srcs
    blitz_row = next(c for c in info["comps"] if c["id"] == "c_hero")
    assert blitz_row["carry"] and blitz_row["lists_this"] and blitz_row["avg_placement"] == 4.4
    meta_items = next(i for i in info["items"] if i["source"] == "metatft")
    assert [i["id"] for i in meta_items["items"]] == ["I_Bow", "I_Sword"]  # the 50-game build is below the sample floor


def test_hero_unit_falls_back_to_the_name_in_the_description():
    sd = make_setdata()
    odd = _aug("Odd_HeroAugment", tags=["Augment.Category.Hero"], desc="获得1个【小英雄】。")
    assert hero_unit(odd, sd) == "U_Hero"


# ------------------------------------------------------------------- picks


class FakeDB:
    def __init__(self):
        self.calls = []

    def add_augment_pick(self, match_id, puuid, augment_id, stage=None):
        self.calls.append((match_id, puuid, augment_id, stage))


def _event(offer_id, ids, type_="offer_change"):
    return {"type": type_, "offer_id": offer_id, "slots": [{"slot": i, "id": a, "shown": [a], "rerolls": 0} for i, a in enumerate(ids)]}


def test_pick_is_tied_to_its_offer_and_slot_and_saved(tmp_path):
    clock = iter(range(1000, 2000))
    picks = AugmentPicks(out_dir=tmp_path, now=lambda: float(next(clock)))
    picks.offer(77, _event(5, ["a", "b", "c"]), "3-2")
    p = picks.pick(77, None, "b", "screen")
    assert (p["offer_id"], p["slot"], p["stage"], p["in_offer"]) == (5, 1, "3-2", True)
    data = json.loads((tmp_path / "77.augments.json").read_text(encoding="utf-8"))
    assert data["picks"][0]["augment_id"] == "b" and data["offers"][0]["cards"] == ["a", "b", "c"]
    again = AugmentPicks(out_dir=tmp_path)
    assert again.picks(77)[0]["augment_id"] == "b"  # read back from disk


def test_a_stronger_signal_overrides_and_disagreement_is_flagged(tmp_path):
    picks = AugmentPicks(out_dir=tmp_path)
    picks.offer(1, _event(5, ["a", "b", "c"]), "3-2")
    picks.pick(1, "3-2", "b", "screen")
    p = picks.pick(1, "3-2", "c", "panel")
    assert p["augment_id"] == "c" and p["source"] == "panel" and p["conflict"]
    p = picks.pick(1, "3-2", "a", "screen")  # weaker than the click: kept as a signal only
    assert p["augment_id"] == "c" and len(p["signals"]) == 3
    picks.offer(1, _event(9, ["x", "y", "z"]), "4-2")
    picks.pick(1, None, "z", "log")
    assert [(q["stage"], q["augment_id"]) for q in picks.picks(1)] == [("3-2", "c"), ("4-2", "z")]
    with pytest.raises(ValueError):
        picks.pick(1, "4-2", "", "panel")


def test_finish_hands_picks_to_the_stats_store(tmp_path):
    from cloudpeak.stats import StatsDB

    picks = AugmentPicks(out_dir=tmp_path)
    picks.pick(3, "2-1", "a", "panel")
    picks.pick(3, "3-2", "b", "panel")
    fake = FakeDB()
    assert picks.finish(3, fake, "made-up-puuid") == 2
    assert fake.calls == [("3", "made-up-puuid", "a", "2-1"), ("3", "made-up-puuid", "b", "3-2")]
    assert picks.finish(3, FakeDB(), None) == 0
    db = StatsDB(tmp_path / "s.db")
    try:
        assert picks.finish(3, db, "made-up-puuid") == 2
        assert db.conn.execute("SELECT COUNT(*) FROM augment_picks").fetchone()[0] == 2
    finally:
        db.close()


def test_hiding_the_selection_for_longer_than_reopen_s_keeps_its_rerolls():
    """The player hides the 3-2 cards for ~10 s to look at the board (the HUD reads 3-2 meanwhile)."""
    t = OfferTracker(confirm_frames=2, release_s=2.5, reopen_s=6.0)
    ts = 100.0
    for _ in range(2):  # the HUD last read 3-1 before the cards covered it
        t.update(_offer("a", "b", "c"), ts, stage="3-1")
        ts += 0.5
    oid = t.slots.offer_id
    for ids in (("a", "b", "f"), ("a", "b", "g")):  # slot 2 rerolled twice: its button is grey
        for _ in range(2):
            t.update(_offer(*ids), ts)
            ts += 0.5
    assert [s.rerolls for s in t.slots.slots] == [0, 0, 2]
    close = None
    for _ in range(10):  # hidden: the HUD is read once a second
        close = t.update(None, ts, stage="3-2") or close
        ts += 1.0
    assert close["type"] == "offer_close"
    back = None
    for _ in range(2):
        back = t.update(_offer("a", "b", "g"), ts, stage="3-2") or back
        ts += 0.5
    assert back["type"] == "offer_open" and back["resumed"] and back["offer_id"] == oid
    assert [s["rerolls_left"] for s in back["slots"]] == [REROLLS_PER_SLOT, REROLLS_PER_SLOT, 0]
    # the next augment round minutes later: a new selection even if one card repeats
    for _ in range(3):
        t.update(None, ts, stage="3-3")
        ts += 1.0
    nxt = None
    ts += 300.0
    for _ in range(2):
        nxt = t.update(_offer("a", "p", "q"), ts, stage="4-2") or nxt
        ts += 0.5
    assert not nxt["resumed"] and nxt["offer_id"] > oid and [s["rerolls"] for s in nxt["slots"]] == [0, 0, 0]


def test_a_reroll_to_an_unrecognised_card_is_a_reroll_and_the_old_card_is_gone():
    from cloudpeak.models import AugmentMatch as AM

    t = OfferTracker(confirm_frames=2, release_s=2.5)
    ts = 10.0
    for _ in range(2):
        t.update(_offer("good", "mid", "weak"), ts)
        ts += 0.5
    unrec = Offer(options=[AM(augment_id="", score=0.0, ocr_text="认不出的新卡", box=(0.0, 0, 400.0, 60))]
                  + _offer("good", "mid", "weak").options[1:])
    events = [t.update(unrec, ts + 0.5 * k) for k in range(4)]
    changes = [e for e in events if e]
    assert [e["type"] for e in changes] == ["offer_change"] and changes[0]["rerolled"] == [0]
    s0 = t.slots.slots[0]
    assert s0.augment_id == "" and s0.rerolls == 1 and t.slots.ids() == ["", "mid", "weak"]
    assert "good" in t.slots.seen()  # it was shown: the pool of seen cards keeps it
    # a reading that only lacks a card (hidden by a tooltip) is still not a reroll
    partial = Offer(options=_offer("good", "mid", "weak").options[1:])
    assert all(t.update(partial, ts + 3 + k) is None for k in range(3))
    assert [s.rerolls for s in t.slots.slots] == [1, 0, 0]


def test_a_card_unreadable_in_the_frame_another_slot_rerolls_is_not_counted_twice():
    """Slot 0 rerolls while slot 1's name reads as the same garbled text in both confirm frames:
    the reading is confirmed, slot 0's reroll counts, slot 1 keeps its card and its count."""
    from cloudpeak.models import AugmentMatch as AM

    t = OfferTracker(confirm_frames=2, release_s=2.5)
    ts = 10.0
    for _ in range(2):
        t.update(_offer("a", "b", "c"), ts)
        ts += 0.5
    garbled = Offer(options=[_offer("d").options[0], AM(augment_id="", score=0.0, ocr_text="乱码一", box=(900.0, 0, 1300.0, 60)),
                             _offer("a", "b", "c").options[2]])
    events = [e for e in (t.update(garbled, ts), t.update(garbled, ts + 0.5)) if e]
    assert [(e["type"], e["rerolled"]) for e in events] == [("offer_change", [0])]
    assert [s.rerolls for s in t.slots.slots] == [1, 0, 0] and t.slots.ids() == ["d", "b", "c"]
    for k in range(3):
        t.update(_offer("d", "b", "c"), ts + 1.0 + 0.5 * k)
    assert [s.rerolls for s in t.slots.slots] == [1, 0, 0] and t.slots.ids() == ["d", "b", "c"]


def test_two_different_unreadable_texts_at_a_known_card_are_not_one_reading():
    from cloudpeak.models import AugmentMatch as AM

    t = OfferTracker(confirm_frames=2, release_s=2.5)
    ts = 10.0
    for _ in range(2):
        t.update(_offer("a", "b", "c"), ts)
        ts += 0.5
    garbled = lambda txt: Offer(options=[_offer("d").options[0], AM(augment_id="", score=0.0, ocr_text=txt, box=(900.0, 0, 1300.0, 60)),  # noqa: E731
                                         _offer("a", "b", "c").options[2]])
    assert t.update(garbled("乱码一"), ts) is None and t.update(garbled("乱码二"), ts + 0.5) is None
    for k in range(3):
        t.update(_offer("d", "b", "c"), ts + 1.0 + 0.5 * k)
    assert [s.rerolls for s in t.slots.slots] == [1, 0, 0] and t.slots.ids() == ["d", "b", "c"]


def _named(*cards):
    """An offer of (augment id, OCR text) cards at the _offer positions ("" id: not recognised)."""
    return Offer(options=[AugmentMatch(augment_id=i, score=100.0 if i else 0.0, ocr_text=txt, box=(n * 900.0, 0, n * 900.0 + 400, 60))
                          for n, (i, txt) in enumerate(cards)])


def test_a_known_name_read_in_part_under_the_cursor_is_not_a_reroll():
    """The cursor or a tooltip covers part of slot 0's name: OCR reads a piece of it (also with one wrong glyph)."""
    full = _named(("a", "星辰之刃"), ("b", "黄金时代"), ("c", "孤注一掷"))
    t = OfferTracker(confirm_frames=2, release_s=2.5)
    ts = 10.0
    for _ in range(2):
        t.update(full, ts)
        ts += 0.5
    for part in ("星辰", "辰之刃", "星晨之"):
        for _ in range(3):
            assert t.update(_named(("", part), ("b", "黄金时代"), ("c", "孤注一掷")), ts) is None
            ts += 0.5
        for _ in range(2):
            t.update(full, ts)
            ts += 0.5
    assert [s.rerolls for s in t.slots.slots] == [0, 0, 0] and t.slots.ids() == ["a", "b", "c"]
    assert t.slots.slots[0].shown == ["a"]


def test_a_known_card_back_after_an_unreadable_reading_was_hidden_not_rerolled():
    """Tooltip text over slot 0 for two frames counts as a reroll to an unknown card; the same card reading
    again takes it back (a rerolled-away card does not come back in its selection)."""
    full = _named(("a", "星辰之刃"), ("b", "黄金时代"), ("c", "孤注一掷"))
    t = OfferTracker(confirm_frames=2, release_s=2.5)
    ts = 10.0
    for _ in range(2):
        t.update(full, ts)
        ts += 0.5
    over = _named(("", "攻击力加成百分之十"), ("b", "黄金时代"), ("c", "孤注一掷"))
    for _ in range(2):
        t.update(over, ts)
        ts += 0.5
    assert [s.rerolls for s in t.slots.slots] == [1, 0, 0] and t.slots.ids() == ["", "b", "c"]
    events = [e for e in (t.update(full, ts), t.update(full, ts + 0.5)) if e]
    assert events and events[-1]["rerolled"] == []
    assert [s.rerolls for s in t.slots.slots] == [0, 0, 0] and t.slots.ids() == ["a", "b", "c"]
    assert t.slots.slots[0].shown == ["a"] and events[-1]["slots"][0]["rerolls_left"] == REROLLS_PER_SLOT


def test_two_rerolls_through_a_card_the_matcher_does_not_know_count_one_to_two():
    """Slot 2 rerolls into a card the matcher does not know (counted), then into a known one: two rerolls.
    The same readings also come from text over the name for two frames and then one reroll (see the next
    test), so the count is 1-2: the upper end keeps the second reroll, rerolls left takes the lower one and
    the unrecognised reading is marked as maybe not a card."""
    t = OfferTracker(confirm_frames=2, release_s=2.5)
    ts = 10.0
    for _ in range(2):
        t.update(_named(("a", "星辰之刃"), ("b", "黄金时代"), ("c", "孤注一掷")), ts)
        ts += 0.5
    for _ in range(4):
        t.update(_named(("a", "星辰之刃"), ("b", "黄金时代"), ("", "回响之歌")), ts)
        ts += 0.5
    assert [s.rerolls for s in t.slots.slots] == [0, 0, 1]
    events = []
    for _ in range(4):
        events.append(t.update(_named(("a", "星辰之刃"), ("b", "黄金时代"), ("d", "团队精神")), ts))
        ts += 0.5
    assert [e["rerolled"] for e in events if e] == [[2]]
    s2 = t.slots.slots[2].to_dict()
    assert (s2["rerolls"], s2.get("rerolls_max"), s2["rerolls_left"], s2.get("rerolls_left_min")) == (1, 2, 1, 0)
    assert s2["shown"] == ["c", "??回响之歌", "d"] and t.slots.ids() == ["a", "b", "d"]


def _tip_then_reroll(clean_frames):
    """Slot 0 (普通卡) under tooltip text for two frames, ``clean_frames`` frames of its name again, then
    rerolled into 弱卡 (C at 3-2): one reroll in truth."""
    full = _named(("X_Plain", "普通卡"), ("X_Good", "好卡"), ("X_Other", "另一张"))
    tip = _named(("", "攻击力加成百分之十"), ("X_Good", "好卡"), ("X_Other", "另一张"))
    rolled = _named(("X_Weak", "弱卡"), ("X_Good", "好卡"), ("X_Other", "另一张"))
    t = OfferTracker(confirm_frames=2, release_s=2.5)
    ts = 10.0
    for off, n in ((full, 2), (tip, 2), (full, clean_frames), (rolled, 3)):
        for _ in range(n):
            t.update(off, ts)
            ts += 0.5
    return t


def test_text_over_a_known_name_then_a_reroll_with_no_clean_frame_between_is_not_none_left():
    """Tooltip text over slot 0 for two frames counts (as a reroll to an unknown card would); the card is then
    rerolled with no clean frame of it between. Text and one reroll, or an unknown card and two rerolls: the
    count is 1-2, rerolls left and the advice take the lenient end (the button shows the rest)."""
    t = _tip_then_reroll(0)
    s0 = t.snapshot()["slots"][0]
    assert (s0["rerolls"], s0["rerolls_left"], s0.get("rerolls_max"), s0.get("rerolls_left_min")) == (1, 1, 2, 0)
    assert s0["shown"] == ["X_Plain", "??攻击力加成百分之十", "X_Weak"] and "可能还剩 1 次" in s0["rerolls_note"]
    st = augments_state(t.snapshot(), {"stage": "3-1"}, None, make_setdata(), make_sheets(), None, None, None)
    c0 = st["cards"][0]
    assert c0["reroll"]["advice"] == "reroll" and c0["rerolls_left"] == 1 and c0["rerolls_left_min"] == 0
    assert c0["shown"] == ["普通卡", "攻击力加成百分之十（可能是挡住名字的文字）", "弱卡"]
    json.dumps(st)


def test_text_over_a_known_name_then_the_name_once_then_a_reroll_is_one_reroll():
    t = _tip_then_reroll(1)  # the clean frame is strong (three near-exact names): it takes the tooltip's count back
    s0 = t.snapshot()["slots"][0]
    assert (s0["rerolls"], s0["rerolls_left"], s0.get("rerolls_max"), s0.get("rerolls_left_min")) == (1, 1, 1, 1)
    assert s0["shown"] == ["X_Plain", "X_Weak"] and "可能" not in s0["rerolls_note"]
    c0 = augments_state(t.snapshot(), {"stage": "3-1"}, None, make_setdata(), make_sheets(), None, None, None)["cards"][0]
    assert c0["reroll"]["advice"] == "reroll" and c0["rerolls_left"] == 1 and c0["rerolls_left_min"] == 1


def test_a_new_card_read_in_part_while_it_comes_in_then_in_full_is_one_reroll():
    t = OfferTracker(confirm_frames=2, release_s=2.5)
    ts = 10.0
    for _ in range(2):
        t.update(_named(("a", "星辰之刃"), ("b", "黄金时代"), ("c", "孤注一掷")), ts)
        ts += 0.5
    for _ in range(2):  # the new card's name is only partly drawn (or read with a wrong glyph)
        t.update(_named(("a", "星辰之刃"), ("b", "黄金时代"), ("", "团队精")), ts)
        ts += 0.5
    for _ in range(3):
        t.update(_named(("a", "星辰之刃"), ("b", "黄金时代"), ("d", "团队精神")), ts)
        ts += 0.5
    s2 = t.slots.slots[2]
    assert s2.rerolls == 1 and s2.shown == ["c", "d"] and t.slots.ids() == ["a", "b", "d"]

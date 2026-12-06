"""What I hold besides units: picked augments, emblems, Spatula / Frying Pan (comps.hand_context), their
terms in the comp score, the missing-carry discount, emblem -> comps, and the craft advice (items).

All fixtures are synthetic (made-up units, traits, items, augments, comps)."""

from cloudpeak import comps
from cloudpeak.comps import (
    augments_early,
    CARRY_DISCOUNT,
    CRAFTABLE_WEIGHT,
    LEDGER_ONLY_WEIGHT,
    W_AUG_HERO,
    W_AUG_LISTED,
    W_AUG_TRAIT,
    W_EMBLEM,
    bench_items,
    candidates,
    carry_ramp,
    comps_state,
    emblem_comps,
    hand_context,
    score_all,
    score_comp,
)
from cloudpeak.items import craft_advice, items_state
from cloudpeak.models import Augment, Champion, Item, SetData, Trait
from cloudpeak.recommend import holdings

SPAT, PAN = "DA_Component_Spatula", "DA_Component_FryingPan"
COSTS = {"A": 1, "B": 2, "C": 3, "D": 4, "E": 1, "F": 2, "G": 1, "H": 2, "I": 3, "J": 4}
TRAITS = {"A": ["T_Alpha"], "B": ["T_Alpha"], "C": ["T_Alpha", "T_Beta"], "D": ["T_Alpha"], "E": ["T_Beta"],
          "F": ["T_Beta"], "G": ["T_Gamma"], "H": ["T_Gamma"], "I": ["T_Gamma"], "J": ["T_Gamma"]}


def setdata():
    return SetData(
        set_key="19",
        champions=[Champion(id=k, names={"zh_cn": "单位" + k}, cost=v, traits=TRAITS[k]) for k, v in COSTS.items()],
        traits=[
            Trait(id="T_Alpha", names={"zh_cn": "阿尔法"}, breakpoints=[2, 4], units=["A", "B", "C", "D"]),
            Trait(id="T_Beta", names={"zh_cn": "贝塔"}, breakpoints=[2, 3], units=["C", "E", "F"]),
            Trait(id="T_Gamma", names={"zh_cn": "伽马"}, breakpoints=[3, 5], units=["G", "H", "I", "J"]),
        ],
        items=[
            Item(id="C_Sword", names={"zh_cn": "剑"}, kind="component"),
            Item(id="C_Belt", names={"zh_cn": "腰带"}, kind="component"),
            Item(id="C_Rod", names={"zh_cn": "杖"}, kind="component"),
            Item(id=SPAT, names={"zh_cn": "金铲铲"}, kind="component"),
            Item(id=PAN, names={"zh_cn": "金锅锅"}, kind="component"),
            Item(id="I_Blade", names={"zh_cn": "大剑"}, kind="completed", composition=["C_Sword", "C_Sword"]),
            Item(id="T_Beta_Emblem", names={"zh_cn": "贝塔纹章"}, kind="emblem", composition=[SPAT, "C_Belt"], associated_traits=["T_Beta"]),
            Item(id="T_Gamma_Emblem", names={"zh_cn": "伽马纹章"}, kind="emblem", composition=[SPAT, "C_Rod"], associated_traits=["T_Gamma"]),
            Item(id="T_Alpha_Emblem", names={"zh_cn": "阿尔法纹章"}, kind="emblem", composition=[PAN, "C_Sword"], associated_traits=["T_Alpha"]),
            Item(id="I_Crown", names={"zh_cn": "冠冕"}, kind="completed", composition=[SPAT, SPAT], desc={"zh_cn": "+1 人口"}),
        ],
        augments=[
            Augment(id="D_HeroAugment", names={"zh_cn": "英雄D"}, tags=["Augment.Category.Hero"]),
            Augment(id="AUG_Beta", names={"zh_cn": "贝塔之力"}, associated_traits=["T_Beta"], desc={"zh_cn": "贝塔棋子更强。"}),
            Augment(id="AUG_BetaCrown", names={"zh_cn": "贝塔之冕"}, associated_traits=["T_Beta"],
                    desc={"zh_cn": "获得1个【贝塔纹章】和1个【单位E】。"}),
            Augment(id="AUG_Gold", names={"zh_cn": "金币"}),
        ],
    )


def bunit(uid, core=True, star=2, items=()):
    return {"id": uid, "star_level": star, "items": list(items), "core": core, "avg_items": 1.0}


def blitz_comp(cid, units, avg=4.0, games=1000, **extra):
    c = {"id": cid, "slug": cid, "name_ids": extra.pop("name_ids", []), "patch": "16.24", "tags": [],
         "carry_units": extra.pop("carry_units", []), "units": units, "traits": extra.pop("traits", []),
         "augments": extra.pop("augments", []), "carousel_priority": [], "strategy": {"type": "fast_8"}, "win_conditions": [],
         "play_conditions": [], "items_stats": extra.pop("items_stats", []), "units_positions": [],
         "stats": {"avg_placement": avg, "nb_games": games, "tags": []}, "metatft": extra.pop("metatft", None)}
    c.update(extra)
    return c


# alpha: carry D (4-cost), plays Alpha 4; beta: carry F, plays Beta 3 with an emblem row; gamma: carry J
BLITZ = {
    "source": "blitz", "fetched_at": 1.0, "query": {"patch": "16.24"},
    "comps": [
        blitz_comp("alpha", [bunit("A"), bunit("B"), bunit("C"), bunit("D", items=["I_Blade"])], avg=3.0, games=2000,
                   name_ids=["T_Alpha", "D"], carry_units=["D"], traits=[{"id": "T_Alpha", "tier": 2}], augments=["AUG_Gold"]),
        blitz_comp("beta", [bunit("C"), bunit("E"), bunit("F", items=["I_Blade"]), bunit("A")], avg=4.0, games=2000,
                   name_ids=["T_Beta", "F"], carry_units=["F"], traits=[{"id": "T_Beta", "tier": 1}],
                   items_stats=[{"id": "T_Beta_Emblem", "type": "emblem", "avg_placement": 3.5, "pick_rate": 0.1, "nb_games": 400,
                                 "holders": [{"id": "A", "avg_placement": 3.4, "pick_rate": 0.7}]},
                                {"id": "I_Blade", "type": "other", "avg_placement": 3.9, "pick_rate": 0.5, "nb_games": 1000, "holders": []}]),
        blitz_comp("gamma", [bunit("G"), bunit("H"), bunit("I"), bunit("J", items=["I_Blade"])], avg=4.4, games=2000,
                   name_ids=["T_Gamma", "J"], carry_units=["J"], traits=[{"id": "T_Gamma", "tier": 1}]),
    ],
}
META = {"source": "metatft-pbe", "fetched_at": 2.0, "comps": [], "comp_augment_tiers": {}}


def u(uid, star=1, items=()):
    return {"id": uid, "star": star, "items": list(items)}


def held(board, ledger=None):
    return holdings({"units": {k: {"copies": v} for k, v in (ledger or {}).items()}}, board)


def cands():
    return candidates(META, BLITZ, setdata())


def gamma_with(*units):
    """The gamma candidate with these units added to its board (not core)."""
    import copy

    blitz = copy.deepcopy(BLITZ)
    next(c for c in blitz["comps"] if c["id"] == "gamma")["units"].extend(bunit(x, core=False) for x in units)
    return next(c for c in candidates(META, blitz, setdata()) if c["key"] == "blitz:gamma")


def by_key(scored, key):
    return next(x for x in scored if x["comp"]["key"] == key)


# ------------------------------------------------------------------ hand_context


def test_hand_context_reads_picks_emblems_spatulas_and_what_they_can_make():
    sd = setdata()
    board = [u("A", items=["T_Beta_Emblem"]), u("G", items=["C_Rod"]), u("H", items=[SPAT])]
    hand = hand_context([{"stage": "2-1", "id": "D_HeroAugment"}, {"augment_id": "AUG_BetaCrown"}, "AUG_Gold", "AUG_Gold"],
                        [SPAT, "C_Belt", "C_Sword", SPAT], board, sd, stage="3-5")
    assert [a["id"] for a in hand["augments"]] == ["D_HeroAugment", "AUG_BetaCrown", "AUG_Gold"]  # a repeated pick counts once
    assert hand["hero_units"] == ["D"] and hand["augments"][1]["grants_emblem"] == "T_Beta"
    assert [(e["item"], e["where"], e["on"]) for e in hand["emblems"]] == [("T_Beta_Emblem", "board", "A")]
    assert sorted((b["where"], b["on"]) for b in hand["bases"]) == [("bench", None), ("bench", None), ("board", "H")]
    made = {(c["base_slot"], c["partner_slot"]): (c["item"], c["on"]) for c in hand["craftable"]}
    # Spatula on the bench + belt on the bench: Beta emblem, held anywhere; + rod on G: Gamma emblem lands on G
    assert made[("bench:0", "bench:1")] == ("T_Beta_Emblem", None)
    assert made[("bench:0", "board:1:0")] == ("T_Gamma_Emblem", "G")
    # the Spatula on H + the belt on the bench lands on H; + the rod on G cannot meet it (both on units)
    assert made[("board:2:0", "bench:1")] == ("T_Beta_Emblem", "H")
    assert ("board:2:0", "board:1:0") not in made
    crowns = [c for c in hand["craftable"] if c["kind"] == "neutral"]
    assert crowns and all(c["item"] == "I_Crown" for c in crowns)  # two Spatulas make the crown, each pair listed once
    assert len({tuple(sorted((c["base_slot"], c["partner_slot"]))) for c in crowns}) == len(crowns)
    assert hand["ramp"] == carry_ramp("3-5") and hand["bench_read"] and not hand["missing"]
    unread = hand_context([], None, board, sd)
    assert not unread["bench_read"] and len(unread["missing"]) == 2 and unread["ramp"] is None


def test_bench_items_takes_every_recognised_slot_and_none_when_unread():
    bench = {"value": [{"slot": 1, "empty": False, "id": SPAT}, {"slot": 2, "empty": True, "id": None},
                       {"slot": 3, "empty": False, "id": None}, {"slot": 4, "empty": False, "id": "T_Beta_Emblem"}]}
    assert bench_items(bench) == [SPAT, "T_Beta_Emblem"]
    assert bench_items({"value": None}) is None and bench_items(None) is None
    assert hand_context([], bench, [], setdata())["bases"][0]["slot"] == "bench:0"


# ------------------------------------------------------------------ score terms


def test_held_emblem_counts_for_comps_playing_its_trait_and_leaves_the_items_term():
    sd = setdata()
    board = [u("A", items=["T_Beta_Emblem"]), u("E")]
    h = held(board)
    before = score_all(cands(), h, board, [], sd)
    after = score_all(cands(), h, board, [], sd, hand=hand_context([], [], board, sd, stage="2-1"))
    b0, b1 = by_key(before, "blitz:beta"), by_key(after, "blitz:beta")
    assert b0["breakdown"]["items"]["counted"] == 1 and b1["breakdown"]["items"]["counted"] == 0  # the emblem moved to its own term
    em = b1["breakdown"]["emblems"]
    assert em["points"] == round(W_EMBLEM, 3) and em["emblems"][0]["tier_up"] is False  # beta has 3 Beta units (C, E, F): top tier already
    assert "贝塔纹章" in em["reasons"][0] and "Blitz" in em["reasons"][0] and "贝塔纹章" in b1["why"]
    assert by_key(after, "blitz:gamma")["breakdown"]["emblems"]["points"] == 0.0  # gamma does not play Beta
    # an emblem on a unit that has the trait already adds nobody
    wasted = [u("E", items=["T_Beta_Emblem"])]
    w = by_key(score_all(cands(), held(wasted), wasted, [], sd, hand=hand_context([], [], wasted, sd)), "blitz:beta")
    assert w["breakdown"]["emblems"]["points"] == 0.0 and "本来就有" in w["breakdown"]["emblems"]["reasons"][0]


def test_an_emblem_whose_blitz_row_is_clearly_worse_than_the_comps_items_counts_less_and_says_why():
    """Rule (heuristic): the row's value on the craft cards' scale (shrunk gain minus the comp's mean
    item-row gain) at EMBLEM_WORSE or more placements worse keeps EMBLEM_WORSE_KEEP of the emblem's points."""
    import copy

    sd = setdata()
    worse = copy.deepcopy(BLITZ)
    beta = next(c for c in worse["comps"] if c["id"] == "beta")
    beta["items_stats"][0]["avg_placement"] = 4.6  # boards with the emblem: 0.6 worse than the comp's 4.0
    beta["items_stats"] += [{"id": f"I_{n}", "type": "other", "avg_placement": 3.8, "pick_rate": 0.3, "nb_games": 800, "holders": []}
                            for n in range(4)]
    board = [u("A", items=["T_Beta_Emblem"]), u("E")]
    hand = hand_context([], [], board, sd, stage="3-1")
    em = by_key(score_all(candidates(META, worse, sd), held(board), board, [], sd, hand=hand), "blitz:beta")["breakdown"]["emblems"]
    assert em["points"] == round(W_EMBLEM * comps.EMBLEM_WORSE_KEEP, 3) and em["emblems"][0]["data_worse"] is True
    assert "数据显示带它更差" in em["reasons"][0] and "启发式" in em["reasons"][0]
    good = by_key(score_all(cands(), held(board), board, [], sd, hand=hand), "blitz:beta")["breakdown"]["emblems"]
    assert good["points"] == round(W_EMBLEM, 3) and good["emblems"][0]["data_worse"] is False and "更差" not in good["reasons"][0]


def test_craftable_emblem_counts_half_and_one_spatula_makes_one_emblem():
    sd = setdata()
    board = [u("G")]
    hand = hand_context([], [SPAT, "C_Belt", "C_Rod"], board, sd, stage="2-1")
    scored = score_all(cands(), held(board), board, [], sd, hand=hand)
    beta, gamma = by_key(scored, "blitz:beta"), by_key(scored, "blitz:gamma")
    assert beta["breakdown"]["emblems"]["points"] == round(W_EMBLEM * CRAFTABLE_WEIGHT, 3)
    assert gamma["breakdown"]["emblems"]["points"] == round(W_EMBLEM * CRAFTABLE_WEIGHT, 3)
    assert [r["status"] for r in beta["breakdown"]["emblems"]["emblems"]] == ["craftable"]  # one Spatula: one emblem per comp
    assert "可合成贝塔纹章" in beta["breakdown"]["emblems"]["reasons"][0]
    two = hand_context([], [SPAT, SPAT, "C_Belt"], board, sd)
    beta2 = by_key(score_all(cands(), held(board), board, [], sd, hand=two), "blitz:beta")
    assert beta2["breakdown"]["emblems"]["points"] == round(W_EMBLEM * CRAFTABLE_WEIGHT, 3)  # one belt: still one emblem


def test_picked_augments_credit_hero_unit_trait_and_the_comps_own_list():
    sd = setdata()
    board = [u("A")]
    hand = hand_context(["D_HeroAugment", "AUG_Beta", "AUG_Gold"], [], board, sd, stage="2-1")
    scored = score_all(cands(), held(board), board, [], sd, hand=hand)
    alpha, beta, gamma = (by_key(scored, k)["breakdown"]["augments"] for k in ("blitz:alpha", "blitz:beta", "blitz:gamma"))
    two = augments_early("2-1")  # an augment is weighed like a built item early: twice up to 4-1
    assert two == 2.0 and alpha["early"] == two
    assert alpha["points"] == round((W_AUG_HERO + W_AUG_LISTED) * two, 3)  # D is in alpha; alpha's Blitz guide lists AUG_Gold
    assert beta["points"] == round(W_AUG_TRAIT * two, 3) and gamma["points"] == 0.0
    assert any("英雄海克斯" in r for r in alpha["reasons"]) and any("Blitz" in r for r in alpha["reasons"])
    # MetaTFT in-comp letter S / A counts as listed, B does not
    meta = {"comps": [{"id": "m9", "units": ["G", "H", "I", "J"], "traits": ["T_Gamma_1"], "name_parts": ["T_Gamma"], "games": 900,
                       "avg_place": 4.5, "builds": []}], "comp_augment_tiers": {"m9": {"AUG_Gold": "A", "AUG_Beta": "B"}}}
    m9 = candidates(meta, None, sd)[0]
    assert m9["augment_tiers"] == {"AUG_Gold": "A", "AUG_Beta": "B"}
    assert score_comp(m9, held(board), board, [], sd, hand=hand)["breakdown"]["augments"]["points"] == round(W_AUG_LISTED * two, 3)
    # an augment that hands over an emblem: counted once, as the emblem, when the emblem is in hand
    crown = hand_context(["AUG_BetaCrown"], ["T_Beta_Emblem"], board, sd)
    beta_c = by_key(score_all(cands(), held(board), board, [], sd, hand=crown), "blitz:beta")["breakdown"]
    assert beta_c["augments"]["points"] == 0.0 and beta_c["emblems"]["points"] == round(W_EMBLEM, 3)
    # the bench read without the emblem: the card put it there (or on a unit off the board), so it still counts once, as
    # the emblem it handed over
    no_emblem = by_key(score_all(cands(), held(board), board, [], sd, hand=hand_context(["AUG_BetaCrown"], [], board, sd)), "blitz:beta")
    assert no_emblem["breakdown"]["augments"]["points"] == 0.0 and no_emblem["breakdown"]["emblems"]["points"] == round(W_EMBLEM, 3)


def test_missing_main_carry_discount_ramps_from_3_1_to_4_1():
    sd = setdata()
    board = [u("A"), u("B"), u("C")]  # alpha's units without its carry D
    h = held(board)
    def carry(stage, hand_picks=(), hh=h):
        x = by_key(score_all(cands(), hh, board, [], sd, hand=hand_context(list(hand_picks), [], board, sd, stage=stage)), "blitz:alpha")
        return x["breakdown"]["carry"], x["score"]
    assert carry("2-5")[0]["points"] == 0.0 and carry("3-1")[0]["points"] == 0.0
    part, full = carry("3-5")[0], carry("4-1")[0]
    assert full["ramp"] == 1.0 and abs(full["points"] + CARRY_DISCOUNT * full["base"]) <= 0.001 and full["carry"] == "D"
    assert 0 < part["ramp"] < 1 and full["points"] < part["points"] < 0
    assert "主C 单位D 不在手" in full["reasons"][0] and carry("5-1")[0]["ramp"] == 1.0
    ledger = carry("4-1", hh=held(board, {"D": 1}))[0]  # bought once, never on the board: half the discount
    assert abs(ledger["points"] + CARRY_DISCOUNT * LEDGER_ONLY_WEIGHT * ledger["base"]) <= 0.001 and ledger["points"] < 0
    assert ledger["ledger_only"] and not ledger["held"]
    assert "可能在备战席（上回合在场或刚买" in ledger["reasons"][0]
    assert carry("4-1", hh=held(board + [u("D")]))[0]["points"] == 0.0  # on the board: held
    assert carry("4-1", ["D_HeroAugment"])[0]["points"] == 0.0  # the hero augment hands it over
    assert carry(None)[0]["points"] == 0.0 and carry(None)[0]["ramp"] is None


def test_regression_a_comp_without_its_carry_stops_leading_on_coverage_at_4_1():
    """The 2026-11-26 pattern, synthetic: most units of a comp whose carry I never had (alpha: D) and its
    better average placement lead the ranking; with the hand at 4-1 the comp whose carry I bought (beta:
    F, in the ledger) and whose trait my emblem on the bench serves (Beta) leads. E is in the ledger too: beta shares A, C
    and the half-counted F and E with me, the three units (CLASSIFY_MIN_SHARED) from which my board is a comp."""
    sd = setdata()
    board = [u("A"), u("B"), u("C")]
    h = held(board, {"F": 1, "E": 1})
    before = score_all(cands(), h, board, [], sd)
    assert before[0]["comp"]["key"] == "blitz:alpha"
    hand = hand_context([], ["T_Beta_Emblem"], board, sd, stage="4-1")
    after = score_all(cands(), h, board, [], sd, hand=hand)
    assert after[0]["comp"]["key"] == "blitz:beta"
    assert by_key(after, "blitz:beta")["breakdown"]["emblems"]["points"] == round(W_EMBLEM, 3)
    # the carry rule alone (no emblem): off before 3-1, enough at 4-1
    early = score_all(cands(), h, board, [], sd, hand=hand_context([], [], board, sd, stage="2-5"))
    late = score_all(cands(), h, board, [], sd, hand=hand_context([], [], board, sd, stage="4-1"))
    assert early[0]["comp"]["key"] == "blitz:alpha" and late[0]["comp"]["key"] == "blitz:beta"
    assert by_key(after, "blitz:alpha")["breakdown"]["carry"]["points"] < 0
    assert "主C 单位D 不在手" in by_key(after, "blitz:alpha")["why"]


def test_emblem_comps_lists_the_comps_of_each_emblem_trait_in_hand():
    sd = setdata()
    board = [u("G", items=["C_Rod"])]
    hand = hand_context([], ["T_Beta_Emblem", SPAT], board, sd, stage="3-2")
    scored = score_all(cands(), held(board), board, [], sd, hand=hand)
    rows = {r["trait"]: r for r in emblem_comps(hand, cands(), sd, scored=scored)}
    assert set(rows) == {"T_Beta", "T_Gamma"}
    beta = rows["T_Beta"]
    assert beta["emblems"][0]["status"] == "held" and [c["key"] for c in beta["comps"]][0] == "blitz:beta"
    assert beta["comps"][0]["key_trait"] and beta["comps"][0]["blitz"]["games"] == 400
    assert {c["key"] for c in beta["comps"]} >= {"blitz:beta"} and "blitz:gamma" not in {c["key"] for c in beta["comps"]}
    gamma = rows["T_Gamma"]
    assert gamma["emblems"][0]["status"] == "craftable" and gamma["emblems"][0]["from"] == ["金铲铲", "杖"]
    assert gamma["comps"][0]["key"] == "blitz:gamma" and gamma["comps"][0]["effect"].startswith("伽马 4→5")
    assert emblem_comps(None, cands(), sd) == []


def test_comps_state_with_hand_scores_with_it_and_shows_the_hand():
    sd = setdata()
    board = [u("A"), u("B"), u("C", items=["T_Beta_Emblem"]), u("F")]
    match = {"me": {"board": board}, "players": [], "ledger": None}
    hand = hand_context(["AUG_Gold"], [], board, sd, stage="4-1")
    block = comps_state(match, None, sd, META, BLITZ, held(board), hand=hand)
    assert block["ranked"][0]["key"] == "blitz:beta" and "carry" in block["ranked"][0]["breakdown"]
    assert "board" not in block["hand"] and block["hand"]["emblems"][0]["item"] == "T_Beta_Emblem"
    assert block["emblem_comps"][0]["trait"] == "T_Beta"
    plain = comps_state(match, None, sd, META, BLITZ, held(board))
    assert plain["hand"] is None and plain["emblem_comps"] is None and "carry" not in plain["ranked"][0]["breakdown"]


# ------------------------------------------------------------------ craft advice


def test_craft_advice_makes_the_target_comps_emblem_and_names_the_holder_and_data():
    sd = setdata()
    board = [u("A"), u("E"), u("G", items=["C_Rod"])]
    hand = hand_context([], [SPAT, "C_Belt"], board, sd, stage="3-2")
    cs = cands()
    beta = next(c for c in cs if c["key"] == "blitz:beta")
    gamma = next(c for c in cs if c["key"] == "blitz:gamma")
    res = craft_advice(hand, sd, META, BLITZ, beta, others=[gamma])
    assert res["target"]["key"] == "blitz:beta" and len(res["bases"]) == 1
    b = res["bases"][0]
    best = b["best"]
    assert best["item"] == "T_Beta_Emblem" and best["partner_held"] and best["in_target"] and best is b["now"]
    assert best["holder"]["unit"] == "A"  # in the comp, without Beta, the Blitz holder of the emblem
    assert best["blitz"]["games"] == 400 and best["value"] is not None and best["value"] > 0
    assert b["advice"].startswith("现在合：金铲铲+腰带→贝塔纹章")
    gam = next(o for o in b["options"] if o["item"] == "T_Gamma_Emblem")
    assert gam["lands_on"] == "G" and not gam["in_target"] and "目标阵容不打伽马" in gam["text"]
    alt = b["alternative"]
    assert alt["comp"]["key"] == "blitz:gamma" and alt["option"]["item"] == "T_Gamma_Emblem" and alt["text"].startswith("如果改玩")


def test_craft_advice_waits_for_the_missing_component_and_lists_crowns_apart():
    sd = setdata()
    board = [u("G")]
    hand = hand_context([], [SPAT, SPAT, "C_Rod"], board, sd)
    beta = next(c for c in cands() if c["key"] == "blitz:beta")
    res = craft_advice(hand, sd, None, BLITZ, beta)
    b = res["bases"][0]
    # Gamma is makeable but the target does not play it: no "now" (the tag is only for what the target uses)
    assert b["best"]["item"] == "T_Beta_Emblem" and not b["best"]["partner_held"] and b["now"] is None
    assert "还差腰带" in b["advice"] and "先留着" in b["advice"]
    assert [n["item"] for n in res["neutral"]] == ["I_Crown"] and "+1 人口" in res["neutral"][0]["text"]
    none = craft_advice(hand, sd, None, BLITZ, None)
    assert none["target"] is None and "没有目标阵容" in none["missing"][-1] and none["bases"][0]["advice"].startswith("金铲铲能合")
    empty = craft_advice(hand_context([], [], [], sd), sd)
    assert not empty["available"] and empty["bases"] == []


def test_craft_advice_says_who_should_hold_an_emblem_in_hand():
    sd = setdata()
    board = [u("A"), u("E", items=["T_Beta_Emblem"])]
    hand = hand_context([], ["T_Beta_Emblem"], board, sd)
    beta = next(c for c in cands() if c["key"] == "blitz:beta")
    res = craft_advice(hand, sd, None, BLITZ, beta)
    on_e, bench = res["emblems"]
    assert "本来就有" in on_e["text"] and on_e["in_target"]
    assert bench["holder"]["unit"] == "A" and bench["text"].startswith("在装备栏：给单位A")


def test_target_candidate_finds_the_candidate_or_builds_one_from_units():
    sd = setdata()
    cs = cands()
    assert comps.target_candidate({"key": "blitz:beta"}, cs, sd)["key"] == "blitz:beta"
    acad = comps.target_candidate({"key": "academy:x1", "id": "x1", "name": "学院阵容", "units": ["G", "H", "I"]}, cs, sd)
    assert acad["key"] == "academy:x1" and [u["id"] for u in acad["units"]] == ["G", "H", "I"]
    res = craft_advice(hand_context([], [SPAT, "C_Rod"], [], sd), sd, None, None, acad)
    assert res["bases"][0]["best"]["item"] == "T_Gamma_Emblem" and res["bases"][0]["best"]["in_target"]  # the units play Gamma 3
    assert comps.target_candidate(None, cs, sd) is None


def test_items_state_adds_craft_only_with_a_hand():
    sd = setdata()
    board = [u("A")]
    match = {"me": {"board": board}, "players": []}
    beta = next(c for c in cands() if c["key"] == "blitz:beta")
    res = items_state(match, sd, None, BLITZ, "beta", hand=hand_context([], [SPAT, "C_Belt"], board, sd), target_comp=beta)
    assert res["craft"]["bases"][0]["best"]["item"] == "T_Beta_Emblem"
    assert items_state(match, sd, None, BLITZ, "beta")["craft"] is None


def test_candidates_carry_trait_tiers_augment_lists_and_emblem_rows():
    beta = next(c for c in cands() if c["key"] == "blitz:beta")
    assert beta["trait_tiers"] == {"T_Beta": 1} and beta["name_traits"] == ["T_Beta"]
    row = beta["emblem_stats"]["T_Beta_Emblem"]
    assert row["gain"] == -0.5 and row["holders"][0]["id"] == "A"
    assert beta["item_prior"] is not None and beta["item_prior"] < 0  # both rows beat the comp average
    assert next(c for c in cands() if c["key"] == "blitz:alpha")["augments"] == ["AUG_Gold"]
    assert comps.trait_info(beta, "T_Gamma", setdata())["count"] == 0


def test_emblem_fit_on_a_trait_without_breakpoints_says_so():
    from cloudpeak.items import emblem_fit

    sd = setdata()
    sd.traits.append(Trait(id="T_Ocean", names={"zh_cn": "海洋"}, breakpoints=[], units=[]))
    sd.items.append(Item(id="T_Ocean_Emblem", names={"zh_cn": "海洋纹章"}, kind="emblem", associated_traits=["T_Ocean"]))
    fit = emblem_fit("T_Ocean_Emblem", u("A"), [u("A")], sd)
    assert fit["valid"] and not fit["activates"] and fit["note"] == "海洋 0→1（没有档位数据）"  # was "已过最高档"
    assert emblem_fit("T_Beta_Emblem", u("A"), [u("A"), u("E")], sd)["note"] == "贝塔 1→2，升到 2 人档"


# ------------------------------------------------------------------ craft advice: review fixes


def test_a_craft_value_without_a_blitz_row_is_the_holders_gain_over_its_average_item_like_the_blitz_rows():
    """The Blitz emblem row is placements better than the comp's average item (its prior taken off); the
    holder's MetaTFT fallback was its shrunk gain without its prior: +0.30 for an emblem 0.11 places worse
    than the unit's average, mixed into one ranking with the Blitz rows."""
    sd = setdata()
    board = [u("A")]
    table = {"units": {"A": {"games": 10000, "avg_place": 4.5}}, "items": {},
             "unit_items": {"A": {"T_Gamma_Emblem": {"games": 40, "avg_place": 4.61}, "I_Blade": {"games": 5000, "avg_place": 4.0}}}}
    meta = dict(META, unit_items=table)
    gamma = gamma_with("A")  # A is one of the comp's units: a unit outside it is a filler and holds no emblem
    res = craft_advice(hand_context([], [SPAT, "C_Rod"], board, sd), sd, meta, BLITZ, gamma)
    o = res["bases"][0]["best"]
    stat = o["holder"]["metatft"]
    assert o["item"] == "T_Gamma_Emblem" and o["holder"]["unit"] == "A" and o["blitz"] is None
    assert o["value_source"] == "metatft" and o["value"] == round(-(stat["score"] - stat["prior"]), 3) and o["value"] < 0
    beta = next(c for c in cands() if c["key"] == "blitz:beta")
    assert craft_advice(hand_context([], [SPAT, "C_Belt"], board, sd), sd, meta, BLITZ, beta)["bases"][0]["best"]["value_source"] == "blitz"


def test_two_cards_alternatives_do_not_both_use_one_component():
    """Two Spatulas and one Belt, a target that plays no Beta: both cards' "如果改玩…" took the one Belt."""
    sd = setdata()
    gamma = next(c for c in cands() if c["key"] == "blitz:gamma")
    beta = next(c for c in cands() if c["key"] == "blitz:beta")
    first, second = craft_advice(hand_context([], [SPAT, SPAT, "C_Belt"], [u("A")], sd), sd, META, BLITZ, gamma, others=[beta])["bases"]
    a1, a2 = first["alternative"], second["alternative"]
    assert a1["option"]["item"] == "T_Beta_Emblem" and a1["option"]["partner_held"] and a1["option"]["partner_slot"] == "bench:2"
    assert a2 is None or not a2["option"]["partner_held"]
    if a2 is not None:
        assert a2["option"]["shared_with"] and "二选一" in a2["text"]


def test_one_emblem_has_one_holder_and_value_on_both_cards_when_they_share_its_component():
    """The Rod on A is the first card's other half; the second card's same recipe would use that Rod too,
    so the emblem lands on A there as well (it was judged for another unit: two values for one emblem)."""
    sd = setdata()
    board = [u("A", items=["C_Rod"]), u("B")]
    table = {"units": {"A": {"games": 10000, "avg_place": 4.5}, "B": {"games": 10000, "avg_place": 4.5}}, "items": {},
             "unit_items": {"A": {"T_Gamma_Emblem": {"games": 400, "avg_place": 4.9}, "I_Blade": {"games": 5000, "avg_place": 4.4}},
                            "B": {"T_Gamma_Emblem": {"games": 400, "avg_place": 3.9}, "I_Blade": {"games": 5000, "avg_place": 4.4}}}}
    gamma = gamma_with("A", "B")  # both in the comp: the emblem does not land on a filler
    first, second = craft_advice(hand_context([], [SPAT, SPAT], board, sd), sd, dict(META, unit_items=table), BLITZ, gamma)["bases"]
    o1 = next(o for o in first["options"] if o["item"] == "T_Gamma_Emblem")
    o2 = next(o for o in second["options"] if o["item"] == "T_Gamma_Emblem")
    assert o1["partner_held"] and o2["shared_with"] == "金铲铲"
    assert o1["lands_on"] == o2["lands_on"] == "A" and o1["holder"]["unit"] == o2["holder"]["unit"] == "A"
    assert o1["value"] == o2["value"] and o1["value_source"] == "metatft"


def _twin_meta():
    """A MetaTFT comp with beta's name (another source's copy) that plays Gamma."""
    return dict(META, comps=[{"id": "m7", "units": ["C", "E", "F", "G", "H", "I"], "name_parts": ["T_Beta", "F"],
                              "traits": ["T_Beta_1", "T_Gamma_1"], "games": 500, "avg_place": 4.6, "builds": []}])


def test_a_comp_with_no_unit_of_the_trait_is_not_its_key_trait_and_says_the_tier_comes_from_emblems():
    import copy

    sd = setdata()
    blitz = copy.deepcopy(BLITZ)
    gamma = next(c for c in blitz["comps"] if c["id"] == "gamma")
    gamma["traits"].append({"id": "T_Beta", "tier": 2})  # Blitz lists Beta 2 for a comp of Gamma units only
    cs = candidates(META, blitz, sd)
    hand = hand_context([], ["T_Beta_Emblem"], [u("A")], sd)
    row = next(c for r in emblem_comps(hand, cs, sd) for c in r["comps"] if c["key"] == "blitz:gamma")
    assert row["count"] == 0 and row["key_trait"] is False
    assert "这套没有贝塔棋子" in row["effect"] and "来自纹章" in row["effect"]
    beta = next(c for r in emblem_comps(hand, cs, sd) for c in r["comps"] if c["key"] == "blitz:beta")
    assert "来自纹章" not in beta["effect"]


def test_the_craft_alternative_and_emblem_comps_skip_a_copy_of_the_target_under_its_name():
    sd = setdata()
    cs = candidates(_twin_meta(), BLITZ, sd)
    beta = next(c for c in cs if c["key"] == "blitz:beta")
    twin = next(c for c in cs if c["key"] == "metatft:m7")
    gamma = next(c for c in cs if c["key"] == "blitz:gamma")
    assert "".join(twin["name"].split()) == "".join(beta["name"].split()) and twin["family"] == beta["family"]  # one name: one comp
    board = [u("A"), u("G")]
    res = craft_advice(hand_context([], [SPAT, "C_Rod"], board, sd), sd, _twin_meta(), BLITZ, beta, others=[twin, gamma])
    alt = res["bases"][0]["alternative"]
    assert alt["comp"]["key"] == "blitz:gamma" and alt["text"].startswith("如果改玩" + gamma["name"])
    assert "该阵容伽马" in alt["text"] and "目标阵容" not in alt["text"]
    hand = hand_context([], ["T_Beta_Emblem"], board, sd)
    rows = emblem_comps(hand, cs, sd)
    keys = [c["key"] for r in rows for c in r["comps"]]
    assert "blitz:beta" in keys and "metatft:m7" not in keys  # one entry per comp name (beta and its MetaTFT copy both play Beta)


def test_a_suggested_target_that_leads_narrowly_or_is_challenged_holds_the_craft_back():
    sd = setdata()
    board = [u("A"), u("E")]
    hand = hand_context([], [SPAT, "C_Belt"], board, sd)
    beta = next(c for c in cands() if c["key"] == "blitz:beta")
    narrow = {"state": "kept", "narrow": True, "challenger": {"key": "blitz:gamma", "name": "伽马", "gap": 0.02, "rounds": 0}}
    challenged = dict(narrow, state="challenged")
    for lead, why in ((narrow, "目标领先不多"), (challenged, "目标正被「伽马」挑战")):
        b = craft_advice(hand, sd, META, BLITZ, beta, lead=lead)["bases"][0]
        assert b["advice"].startswith("目标未定，暂缓（" + why) and b["wait"] and b["now"]["item"] == "T_Beta_Emblem"
    for lead in ({"state": "leading", "narrow": False, "challenger": None}, {"state": "locked", "narrow": False}, None):
        b = craft_advice(hand, sd, META, BLITZ, beta, lead=lead)["bases"][0]
        assert b["advice"].startswith("现在合：") and b["wait"] is None


def test_two_cards_do_not_both_use_one_component_and_a_base_taken_as_the_other_half_says_so():
    sd = setdata()
    board = [u("A"), u("E")]
    beta = next(c for c in cands() if c["key"] == "blitz:beta")
    first, second = craft_advice(hand_context([], [SPAT, SPAT, "C_Belt"], board, sd), sd, META, BLITZ, beta)["bases"]
    assert first["now"]["item"] == "T_Beta_Emblem" and first["advice"].startswith("现在合：")
    assert second["now"] is None and second["best"]["item"] == "T_Beta_Emblem" and not second["best"]["partner_held"]
    assert second["best"]["shared_with"] == "金铲铲" and "二选一" in second["advice"]
    # a recipe of the two bases: the second base is the first card's other half
    sd.items = [Item(id=i.id, names=i.names, kind=i.kind, composition=[SPAT, PAN], associated_traits=i.associated_traits)
                if i.id == "T_Alpha_Emblem" else i for i in sd.items]
    alpha = next(c for c in candidates(META, BLITZ, sd) if c["key"] == "blitz:alpha")
    spat, pan = craft_advice(hand_context([], [SPAT, PAN], [u("E")], sd), sd, META, BLITZ, alpha)["bases"]
    assert spat["now"]["item"] == "T_Alpha_Emblem" and pan["consumed_by"] == "金铲铲" and pan["now"] is None
    assert "只能合一个" in pan["advice"]

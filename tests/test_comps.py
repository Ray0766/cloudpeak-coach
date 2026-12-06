"""Comp ranking v2, board classification, contested comps, star conditions, transitions, fielding, traits.

All fixtures are synthetic (made-up units, traits, items, players)."""

import json

from cloudpeak.comps import (
    ITEM_ROLE_PICK,
    opponents as comps_opps,
    as_candidate,
    candidates,
    classify_board,
    comps_state,
    contested,
    emblem_traits,
    fielding,
    item_fit,
    rank_comps,
    score_all,
    star_advice,
    trait_progress,
    transition,
)
from cloudpeak.models import Champion, Item, SetData, Trait
from cloudpeak.perceive import HudState
from cloudpeak.recommend import Holdings, holdings, recommend_state

COSTS = {"A": 1, "B": 2, "C": 3, "D": 4, "E": 1, "F": 2, "G": 1, "H": 2, "I": 3, "J": 4, "K": 5}
TRAITS = {"A": ["T_Alpha"], "B": ["T_Alpha"], "C": ["T_Alpha", "T_Beta"], "D": ["T_Alpha"], "E": ["T_Beta"],
          "F": ["T_Beta"], "G": ["T_Gamma"], "H": ["T_Gamma"], "I": ["T_Gamma"], "J": ["T_Gamma"], "K": ["T_Uniq"]}


def setdata():
    return SetData(
        set_key="19",
        champions=[Champion(id=k, names={"zh_cn": "单位" + k}, cost=v, traits=TRAITS[k]) for k, v in COSTS.items()],
        traits=[
            Trait(id="T_Alpha", names={"zh_cn": "阿尔法"}, breakpoints=[2, 4], units=["A", "B", "C", "D"]),
            Trait(id="T_Beta", names={"zh_cn": "贝塔"}, breakpoints=[2, 3], units=["C", "E", "F"]),
            Trait(id="T_Gamma", names={"zh_cn": "伽马"}, breakpoints=[3, 5], units=["G", "H", "I", "J"]),
            Trait(id="T_Uniq", names={"zh_cn": "独一"}, breakpoints=[1], units=["K"]),
        ],
        items=[
            Item(id="C_Sword", names={"zh_cn": "剑"}, kind="component"),
            Item(id="C_Rod", names={"zh_cn": "杖"}, kind="component"),
            Item(id="C_Belt", names={"zh_cn": "腰带"}, kind="component"),
            Item(id="I_Blade", names={"zh_cn": "大剑"}, kind="completed", composition=["C_Sword", "C_Sword"]),
            Item(id="I_Staff", names={"zh_cn": "大杖"}, kind="completed", composition=["C_Rod", "C_Rod"]),
            Item(id="I_Mix", names={"zh_cn": "混合"}, kind="completed", composition=["C_Sword", "C_Rod"]),
            Item(id="I_Plate", names={"zh_cn": "板甲"}, kind="completed", composition=["C_Belt", "C_Belt"]),
            Item(id="I_BladeRadiant", names={"zh_cn": "光明大剑"}, kind="radiant"),
            Item(id="T_Beta_Emblem", names={"zh_cn": "贝塔纹章"}, kind="emblem"),
            Item(id="TFT_Emblem_X", names={"zh_cn": "伽马纹章"}, kind="emblem"),
            Item(id="Art_1", names={"zh_cn": "神器"}, kind="artifact"),
        ],
    )


def bunit(uid, core=True, star=2, items=()):
    return {"id": uid, "star_level": star, "items": list(items), "core": core, "avg_items": 1.0}


def cond(uid, star, gain, pick, avg=3.0):
    return {"type": "unit", "id": uid, "star": star, "subtype": str(star), "rank": 1, "avg_placement": avg,
            "avg_placement_without": avg + gain, "improvement": gain, "pick_rate": pick, "tier": 1, "score": 1.0}


def blitz_comp(cid, units, link=None, avg=4.0, games=1000, **extra):
    c = {"id": cid, "slug": cid, "name_ids": extra.pop("name_ids", []), "patch": "16.24", "tags": [],
         "carry_units": extra.pop("carry_units", []), "units": units, "traits": extra.pop("traits", []),
         "augments": [], "carousel_priority": [], "strategy": {"type": "fast_8"}, "win_conditions": extra.pop("win", []),
         "play_conditions": extra.pop("play", []), "items_stats": extra.pop("items_stats", []), "units_positions": [],
         "stats": {"avg_placement": avg, "nb_games": games, "tags": []}, "metatft": {"id": link, "shared": 4, "overlap": 0.8} if link else None}
    c.update(extra)
    return c


BLITZ = {
    "source": "blitz", "fetched_at": 1.0, "query": {"patch": "16.24"},
    "comps": [
        blitz_comp("b1", [bunit("A"), bunit("B"), bunit("C"), bunit("D", star=3, items=["I_Blade", "I_Blade", "I_Mix"]),
                          bunit("E", core=False)],
                   link="m1", avg=3.5, games=1000, name_ids=["T_Alpha", "D"], carry_units=["D"],
                   traits=[{"id": "T_Alpha", "tier": 2}],
                   items_stats=[{"id": "I_Staff", "type": "other", "avg_placement": 3.4, "pick_rate": 0.5, "nb_games": 500,
                                 "holders": [{"id": "C", "pick_rate": 0.6}, {"id": "A", "pick_rate": 0.1}]},
                                {"id": "I_Plate", "type": "other", "avg_placement": 3.4, "pick_rate": 0.15, "nb_games": 150,
                                 "holders": [{"id": "B", "pick_rate": 0.9}]},
                                {"id": "I_Rare", "type": "other", "avg_placement": 3.4, "pick_rate": 0.05, "nb_games": 50,
                                 "holders": [{"id": "B", "pick_rate": 0.9}]}],
                   win=[cond("D", 3, 1.2, 0.4), cond("C", 2, 0.8, 0.6), cond("B", 3, 1.5, 0.05), cond("A", 2, 0.1, 0.9),
                        {"type": "item", "id": "I_Blade", "star": None, "improvement": 0.5, "pick_rate": 0.5}]),
        blitz_comp("b2", [bunit("G"), bunit("H"), bunit("I"), bunit("J"), bunit("K", core=False)], link="m2", avg=4.8, games=500,
                   name_ids=["T_Gamma"], traits=[{"id": "T_Gamma", "tier": 1}]),
        blitz_comp("b3", [bunit("A"), bunit("B"), bunit("C"), bunit("E"), bunit("F")], link="m1", avg=4.0, games=800,
                   name_ids=["T_Alpha", "T_Beta"]),
    ],
}

META = {
    "source": "metatft-pbe", "fetched_at": 2.0, "comp_augment_tiers": {"m1": {"AUG": "S"}},
    "comps": [
        {"id": "m1", "units": ["A", "B", "C", "D", "E"], "traits": ["T_Alpha_2"], "name_parts": ["T_Alpha"], "games": 5000,
         "avg_place": 4.0, "levelling": "lvl 8", "builds": [{"unit": "D", "items": ["I_Blade", "I_Blade", "I_Mix"], "games": 300,
                                                            "avg_place": 3.0, "place_change": -1.0}]},
        {"id": "m2", "units": ["G", "H", "I", "J", "K"], "traits": ["T_Gamma_1"], "name_parts": ["T_Gamma"], "games": 4000,
         "avg_place": 4.6, "builds": []},
        {"id": "m3", "units": ["E", "F", "G", "H"], "traits": ["T_Beta_2"], "name_parts": ["T_Beta"], "games": 9000,
         "avg_place": 3.2, "builds": [{"unit": "F", "items": ["I_Staff"], "games": 400, "avg_place": 3.0}]},
    ],
}


def u(uid, star=1, items=()):
    return {"id": uid, "star": star, "items": list(items)}


def held(board, ledger=None):
    return holdings({"units": {k: {"copies": v} for k, v in (ledger or {}).items()}}, board)


def test_candidates_prefer_blitz_and_keep_unlinked_metatft():
    cands = candidates(META, BLITZ, setdata())
    keys = [c["key"] for c in cands]
    assert keys == ["blitz:b1", "blitz:b2", "blitz:b3", "metatft:m3"]  # m1, m2 are represented by their Blitz entries
    b1 = cands[0]
    # b3 shares four of b1's five units and MetaTFT m1, but has no main carry of b1's (D): another comp (same_comps)
    assert b1["metatft_id"] == "m1" and b1["family"] == "blitz:b1" and cands[2]["family"] == "blitz:b3"
    assert b1["name"] == "阿尔法 · 单位D" and b1["levelling"] == "速 8"
    assert b1["avg_place"] == 3.5 and b1["metatft_avg_place"] == 4.0 and b1["metatft_games"] == 5000
    # item fit: recommended builds fit fully, items_stats by pick rate (0.15 / 0.30 = 0.5), rare items not at all
    assert b1["item_fit"]["I_Blade"] == 1.0 and b1["item_fit"]["I_Staff"] == 1.0 and b1["item_fit"]["I_Plate"] == 0.5
    assert "I_Rare" not in b1["item_fit"]
    assert b1["holders"]["I_Staff"] == ["C"]  # A holds 10% of the copies: not a holder
    m3 = cands[3]
    assert m3["traits"] == ["T_Beta"] and [x["core"] for x in m3["units"]] == [True] * 4
    assert candidates(None, None, setdata()) == []
    only_meta = candidates(META, None, setdata())
    assert [c["key"] for c in only_meta] == ["metatft:m1", "metatft:m2", "metatft:m3"]
    assert as_candidate(META["comps"][0], setdata())["key"] == "metatft:m1"
    assert as_candidate(BLITZ["comps"][1], setdata())["key"] == "blitz:b2"


def test_candidates_name_their_signature_champions_and_one_scoring_serves_the_ranking():
    sd = setdata()
    cands = candidates(META, BLITZ, sd)
    by_key = {c["key"]: c for c in cands}
    assert by_key["blitz:b1"]["signature"] == ["D"]  # name_ids: a trait and a champion
    assert by_key["blitz:b2"]["signature"] == [] and by_key["metatft:m3"]["signature"] == []  # named after a trait only
    named = candidates({"comps": [dict(META["comps"][2], name_parts=["T_Beta", "F"])]}, None, sd)
    assert named[0]["signature"] == ["F"]
    board = [u("A"), u("B"), u("C", 2, ["I_Staff"]), u("D", 1, ["I_Blade"])]
    scored = score_all(cands, held(board), board, [], sd)
    assert [x["comp"]["key"] for x in scored] == [x["comp"]["key"] for x in rank_comps(cands, held(board), board, [], sd, top=0, dedupe=False)]
    assert [x["score"] for x in scored] == sorted((x["score"] for x in scored), reverse=True)
    before = [dict(x) for x in scored]
    reused = rank_comps(cands, held(board), board, [], sd, scored=scored)
    assert reused == rank_comps(cands, held(board), board, [], sd)
    assert scored == before  # the shared list is not changed by the ranking
    st = comps_state(None, None, sd, META, BLITZ, held(board), scored=scored)
    assert [r["key"] for r in st["ranked"]] == [r["comp"]["key"] for r in reused]
    assert comps_state(None, None, sd, META, BLITZ, held(board), scored=scored, cands=cands) == st  # the panel's cached candidates


def test_emblem_traits_by_id_and_by_name():
    assert emblem_traits(setdata()) == {"T_Beta_Emblem": "T_Beta", "TFT_Emblem_X": "T_Gamma"}


def test_rank_by_coverage_stars_items_contest_strength():
    sd = setdata()
    cands = candidates(META, BLITZ, sd)
    board = [u("A"), u("B"), u("C", 2, ["I_Staff"]), u("D", 1, ["I_Blade"])]
    ranked = rank_comps(cands, held(board), board, [], sd, top=0)
    first = ranked[0]
    assert first["comp"]["key"] == "blitz:b1"
    # b3 (MetaTFT m1's too, no main carry D): another comp, ranked on its own (same_comps; one comp's copies:
    # test_copies_of_one_comp_are_one_family_ranked_once)
    assert first["variants"] == [] and "blitz:b3" in [r["comp"]["key"] for r in ranked]
    br = first["breakdown"]
    assert br["coverage"]["value"] > 0.5 and [m["id"] for m in br["coverage"]["missing"]] == ["E"]
    assert br["stars"]["units"] == [{"id": "C", "name": "单位C", "star": 2}] and br["stars"]["points"] > 0
    # 2 items divided by the floor of 3: I_Blade in the main carry D's build (1.0), I_Staff on C, a unit only in the
    # comp's item rows (its pick-rate fit 1.0 x the pick role's share)
    assert br["items"]["value"] == round((1.0 + ITEM_ROLE_PICK) / 3, 3)
    assert br["strength"]["source"] == "blitz" and br["strength"]["points"] > 0
    assert "场上有 4/5" in first["why"] and "均名 3.50（Blitz 1000 局）" in first["why"]
    # the same board with a 2-star C scores higher than with a 1-star C
    flat = [u("A"), u("B"), u("C", 1, ["I_Staff"]), u("D", 1, ["I_Blade"])]
    assert rank_comps(cands, held(flat), flat, [], sd)[0]["score"] < first["score"]
    # contested: an opponent holding b1's whole core costs it W_CONTEST points
    opp = [{"slot": 3, "name": "对手", "health": 50, "alive": True, "me": False, "units": [u(x, 2) for x in "ABCD"]}]
    by_key = {r["comp"]["key"]: r for r in rank_comps(cands, held(board), board, opp, sd, top=0, dedupe=False)}
    c = by_key["blitz:b1"]["breakdown"]["contested"]
    assert c["players"][0]["slot"] == 3 and c["players"][0]["share"] == 1.0 and c["points"] == -0.3
    assert by_key["blitz:b1"]["score"] == round(first["score"] - 0.3, 3)
    dead = [dict(opp[0], alive=False)]  # an eliminated player's board does not contest anything
    assert rank_comps(cands, held(board), board, comps_opps({"players": dead}), sd)[0]["score"] == first["score"]


def test_copies_of_one_comp_are_one_family_ranked_once():
    """Ray 2026-11-30 一样的阵容只保留一个 (comps.same_comps): b4 is b1 with F for E - one main carry (D), one main trait,
    4 of 5 units shared - so one family, b1 (the better average place) its head; b3 (no main carry) stays apart."""
    from cloudpeak.comps import SAME_COMP_MIN, Lookup, same_comp, variants_of

    sd = setdata()
    b4 = blitz_comp("b4", [bunit("A"), bunit("B"), bunit("C"), bunit("D", star=3, items=["I_Blade"]), bunit("F")], avg=4.2, games=300,
                    name_ids=["T_Alpha", "D", "F"], carry_units=["D"], traits=[{"id": "T_Alpha", "tier": 2}])
    cands = candidates(META, dict(BLITZ, comps=BLITZ["comps"] + [b4]), sd)
    by = {c["key"]: c for c in cands}
    assert by["blitz:b4"]["family"] == by["blitz:b1"]["family"] == "blitz:b1" and by["blitz:b3"]["family"] == "blitz:b3"
    assert 4 / 5 >= SAME_COMP_MIN and same_comp(by["blitz:b1"], by["blitz:b4"], sd) and not same_comp(by["blitz:b1"], by["blitz:b3"], sd)
    v = variants_of(by["blitz:b1"], cands, Lookup(sd))
    assert [(x["key"], x["plus"], x["minus"]) for x in v] == [("blitz:b4", ["单位F"], ["单位E"])]
    board = [u("A"), u("B"), u("C"), u("D", 1, ["I_Blade"]), u("F")]
    ranked = rank_comps(cands, held(board), board, [], sd, top=0)
    keys = [r["comp"]["key"] for r in ranked]
    assert ("blitz:b1" in keys) != ("blitz:b4" in keys)  # one of the two stands for the comp, the other under it
    head = next(r for r in ranked if r["comp"]["key"] in ("blitz:b1", "blitz:b4"))
    assert [x["key"] for x in head["variants"]] == [k for k in ("blitz:b1", "blitz:b4") if k != head["comp"]["key"]]


def test_short_comp_cannot_win_on_a_small_denominator_and_ledger_counts_half():
    sd = setdata()
    weak = {"id": "weak", "units": ["A", "X"], "games": 100, "avg_place": 6.2, "builds": []}
    strong = {"id": "strong", "units": ["A", "B", "C", "D", "E", "F", "G", "H", "I"], "games": 100, "avg_place": 3.0, "builds": []}
    cands = candidates({"comps": [weak, strong]}, None, sd)
    board = [u("A")]
    assert rank_comps(cands, held(board), board, [], sd)[0]["comp"]["id"] == "strong"
    # a unit only in the ledger (bench or sold) counts half of a unit on the board
    on = rank_comps(cands, held([u("B")]), [u("B")], [], sd, top=0, dedupe=False)
    off = rank_comps(cands, held([], {"B": 1}), [], [], sd, top=0, dedupe=False)
    cov = lambda r: next(x for x in r if x["comp"]["id"] == "strong")["breakdown"]["coverage"]  # noqa: E731
    assert abs(cov(off)["value"] * 2 - cov(on)["value"]) < 2e-3 and cov(off)["owned"][0]["where"] == "ledger"


def test_item_fit_components_emblems_radiant_and_neutral():
    sd = setdata()
    b1 = candidates(META, BLITZ, sd)[0]
    board = [u("D", 1, ["I_BladeRadiant", "C_Rod", "C_Belt", "T_Beta_Emblem", "Art_1", "I_Plate"])]
    fit = item_fit(b1, board, sd)
    by = {f["item"]: f for f in fit["fits"] + fit["misfits"]}
    assert fit["counted"] == 5 and "Art_1" not in by  # the artifact is left out
    assert by["I_BladeRadiant"]["fit"] == 1.0  # radiant counts as its normal version
    assert by["C_Rod"]["fit"] == 0.5 and by["C_Belt"]["fit"] == 0.5  # Rod -> Staff/Mix, Belt -> Plate (pick 15%)
    assert by["T_Beta_Emblem"]["fits"] is False  # b1 does not play T_Beta
    assert by["I_Plate"]["fit"] == 0.5 and by["I_Plate"]["holders"] == ["单位B"]
    assert fit["value"] == round((1 + 0.5 + 0.5 + 0 + 0.5) / 5, 3)


def test_classify_board_and_contested():
    sd = setdata()
    cands = candidates(META, BLITZ, sd)
    near = classify_board([u("G", 2), u("H"), u("I"), u("A")], cands, sd)
    assert near["key"] == "blitz:b2" and near["confident"] and [s["id"] for s in near["shared"]] == ["G", "H", "I"]
    assert classify_board([u("A")], cands, sd)["confident"] is False  # one unit: not clearly anything
    assert classify_board([], cands, sd) is None and classify_board([u("A")], [], sd) is None
    assert classify_board(["G", "H", "I"], META["comps"], sd)["key"] == "metatft:m2"  # raw comps and bare ids work too
    match = {"players": [
        {"slot": 0, "me": True, "alive": True, "units": [u("A"), u("B")]},
        {"slot": 1, "name": "甲", "health": 60, "me": False, "alive": True, "units": [u("A", 2), u("B"), u("C"), u("D", 2)]},
        {"slot": 2, "name": "乙", "health": 40, "me": False, "alive": True, "units": [u("A"), u("B"), u("G"), u("H"), u("I")]},
        {"slot": 3, "name": "丙", "health": 0, "me": False, "alive": False, "units": [u("A"), u("B"), u("C"), u("D")]},
    ]}
    b1 = cands[0]
    out = contested(match, [b1], sd, pool=cands)
    rows = out["blitz:b1"]
    assert [r["slot"] for r in rows] == [1, 2]  # the dead player is not counted; I am not either
    assert rows[0]["plays_it"] and rows[0]["nearest"] == "阿尔法 · 单位D" and rows[0]["share"] == 1.0
    assert rows[0]["carries"] == [{"id": "D", "name": "单位D", "star": 2}]
    assert rows[1]["plays_it"] is False and rows[1]["share"] < 0.5  # two cheap shared units, plays another comp
    assert contested(None, [b1], sd) == {"blitz:b1": []}


def test_star_advice_continue_stop_and_maybe():
    sd = setdata()
    b1 = candidates(META, BLITZ, sd)[0]
    # D at 1-star with 5 copies acquired, C at 1-star
    h = held([u("D"), u("C")], {"D": 5, "C": 2})
    s = star_advice(b1, h, sd)
    assert s["available"] and s["stop"] is False
    rows = {(r["id"], r["star"]): r for r in s["rows"]}
    assert rows[("D", 3)]["missing"] == [4, 8] and rows[("D", 3)]["copies"] == [1, 5]
    assert s["advice"][0].startswith("继续 D：单位D 3★") and "还差 4–8 张" in s["advice"][0]
    assert any(a.startswith("可选：单位B 3★") for a in s["advice"])  # 5% pick rate: a luxury, not a target
    assert not any("单位A" in a for a in s["advice"])  # 0.1 places is not worth chasing
    # everything standard reached: stop
    h2 = held([u("D", 3), u("C", 2)], {"D": 9, "C": 3})
    s2 = star_advice(b1, h2, sd)
    assert s2["stop"] is True and s2["advice"][0].startswith("可以停 D：") and "单位D3★" in s2["advice"][0]
    # enough copies in the ledger but not on the board: maybe on the bench
    h3 = held([u("D", 2), u("C", 2)], {"D": 9, "C": 3})
    r3 = {(r["id"], r["star"]): r for r in star_advice(b1, h3, sd)["rows"]}
    assert r3[("D", 3)]["maybe"] and "看看备战席" in star_advice(b1, h3, sd)["advice"][0]
    m3 = candidates(META, BLITZ, sd)[3]
    assert star_advice(m3, h, sd)["available"] is False


def test_transition_add_sell_and_items():
    sd = setdata()
    cands = candidates(META, BLITZ, sd)
    b1, b2 = cands[0], cands[1]
    board = [u("A"), u("C", 2, ["I_Staff"]), u("G", 1, ["I_Blade"]), u("K")]
    h = held(board, {"B": 1})
    t = transition(b1, board, h, sd, others=[b2])
    assert [a["id"] for a in t["add"]] == ["B", "D", "E"]  # core first, cheap first; E is flex
    assert t["add"][0]["maybe_bench"] is True and t["add"][1]["maybe_bench"] is False
    assert [k["id"] for k in t["keep"]] == ["A", "C"]
    sell = {s["id"]: s for s in t["sell"]}
    assert set(sell) == {"G", "K"} and sell["G"]["items"] == ["大剑"] and sell["G"]["used_by"] == ["伽马"]
    items = {i["item"]: i for i in t["items"]}
    assert items["I_Staff"]["stays"] and items["I_Staff"]["to"] == ["单位C"]
    assert items["I_Blade"]["fits"] and items["I_Blade"]["to"] == ["单位D"] and not items["I_Blade"]["stays"]
    assert t["summary"].startswith("补 3 个（核心 2）· 卖 2 个")


def test_fielding_prefers_traits_and_top_comp_and_flags_the_ledger():
    sd = setdata()
    b1 = candidates(META, BLITZ, sd)[0]
    board = [u("A"), u("B"), u("G"), u("H")]
    h = held(board, {"C": 1, "J": 1})
    f = fielding(board, h, 3, b1, sd)
    assert f["slots"] == 3 and f["level_source"] == "hud"
    assert {x["id"] for x in f["field"]} == {"A", "B", "C"}  # Alpha 3 + the top comp beats Gamma pieces
    assert [x["id"] for x in f["up"]] == ["C"] and f["up"][0]["from"] == "ledger" and "可能已卖掉" in f["up"][0]["reason"]
    assert {x["id"] for x in f["down"]} == {"G", "H"} and "备战席看不到" in f["note"]
    assert f["traits"][0]["id"] == "T_Alpha" and f["traits"][0]["count"] == 3
    nolevel = fielding(board, h, None, None, sd)
    assert nolevel["slots"] == 4 and nolevel["level_source"] == "board" and "没读到等级" in nolevel["note"]


def test_trait_progress_counts_unique_units_emblems_and_marks_the_shop():
    sd = setdata()
    board = [u("A"), u("A"), u("C", 1, ["TFT_Emblem_X"]), u("E"), u("G"), u("K")]
    tp = trait_progress(board, sd, ["B", "F", "A", None, "H", "K"])
    rows = {r["id"]: r for r in tp["traits"]}
    assert rows["T_Alpha"]["count"] == 2 and rows["T_Alpha"]["tier"] == 1 and rows["T_Alpha"]["next"] == 4  # two A count once
    assert rows["T_Beta"]["count"] == 2 and rows["T_Beta"]["need"] == 1
    assert rows["T_Gamma"]["count"] == 2 and rows["T_Gamma"]["active"] is False  # G + the emblem on C
    assert rows["T_Uniq"]["active"]
    shop = {m["id"]: m for m in tp["shop"]}
    assert shop["F"]["raises"] == [{"id": "T_Beta", "name": "贝塔", "from": 2, "to": 3}]
    assert shop["H"]["raises"][0]["to"] == 3  # Gamma 2 -> 3 activates the first tier
    assert shop["B"]["raises"] == []  # Alpha 2 -> 3 stays at tier 1
    assert shop["A"]["on_board"] and shop["A"]["raises"] == []
    assert shop["K"]["raises"] == []  # unique traits are not marked
    assert [m["slot"] for m in tp["shop"]] == [0, 1, 2, 4, 5]


def match_fixture():
    return {
        "game_id": 1, "log": True, "phase": "PlanningDeparture", "writes": 2, "write_stages": ["3-2", "4-1"],
        "last_write": {"write": 2, "length_s": 1200, "stage": "4-1", "alive": 7},
        "me": {"slot": 0, "health": 70, "alive": True, "standing": 2,
               "board": [u("A", 2), u("B"), u("C", 1, ["I_Staff"]), u("D", 1, ["I_Blade"])]},
        "players": [
            {"slot": 0, "key": "k0", "name": "我", "me": True, "health": 70, "alive": True, "standing": 2,
             "units": [u("A", 2), u("B"), u("C", 1, ["I_Staff"]), u("D", 1, ["I_Blade"])]},
            {"slot": 1, "key": "k1", "name": "甲", "me": False, "health": 60, "alive": True, "standing": 3,
             "units": [u("G", 2), u("H"), u("I"), u("J")]},
        ],
        "ledger": {"units": {"A": {"copies": 4}, "D": {"copies": 2}, "F": {"copies": 1}}, "totals": {}, "screens": {},
                   "copies_is_upper_bound": True},
    }


def test_comps_state_full_and_degraded():
    sd = setdata()
    hud = HudState(stage="4-1", level=5, shop=["E", "F", None, "J", "K"])
    st = comps_state(match_fixture(), hud, sd, META, BLITZ, None)
    json.dumps(st, ensure_ascii=False)  # JSON-serialisable
    assert st["available"] and st["in_game"] and st["missing"] == []
    assert st["as_of"] == {"write": 2, "stage": "4-1", "length_s": 1200}
    assert st["ranked"][0]["key"] == "blitz:b1" and st["ranked"][0]["variants"] == []
    units = {x["id"]: x for x in st["ranked"][0]["units"]}
    assert units["A"]["min"] == 3 and units["A"]["max"] == 4 and units["D"]["max"] == 2  # both bounds, from the match
    assert st["board_comp"]["key"] == "blitz:b1"
    assert st["stars"][0]["key"] == "blitz:b1" and st["transitions"][0]["key"] == "blitz:b1"
    assert st["fielding"]["slots"] == 5 and st["traits"]["shop"][0]["id"] == "E"
    # b3 is its own comp now (same_comps), so b2 is fourth: the full list
    gamma = next(r for r in comps_state(match_fixture(), hud, sd, META, BLITZ, None, top=0)["ranked"] if r["key"] == "blitz:b2")
    assert gamma["contested"][0]["slot"] == 1 and gamma["breakdown"]["contested"]["points"] < 0
    assert st["owned_source"] == "clientlog" and "下限" in st["owned_note"]
    # between games: still a list (by strength), and it says what is missing
    idle = comps_state(None, None, sd, META, None, None)
    assert idle["in_game"] is False and idle["ranked"][0]["key"] == "metatft:m3"  # best average placement
    assert any("不在对局中" in m for m in idle["missing"]) and any("Blitz" in m for m in idle["missing"])
    assert idle["fielding"] is None and idle["as_of"] is None and idle["stars"] == []
    empty = comps_state(None, None, sd, None, None, None)
    assert empty["available"] is False and empty["ranked"] == []
    assert comps_state(None, None, None, META, BLITZ, None) is None


def test_recommend_state_uses_v2_and_keeps_its_shape():
    sd = setdata()
    m = match_fixture()
    h = holdings(m["ledger"], m["me"]["board"])
    rec = recommend_state(h, META, sd, blitz=BLITZ, match=m)
    first = rec["comps"][0]
    assert first["key"] == "blitz:b1" and first["id"] == "m1"  # MetaTFT id kept for the augment badges
    assert first["comp_source"] == "blitz" and first["score"] > 0 and first["why"]
    assert first["carries"][0]["unit"] == "单位D" and first["augment_tiers"] == [{"id": "AUG", "name": "AUG", "tier": "S"}]
    assert first["owned_units"] == 4 and first["total_units"] == 5
    units = {x["id"]: x for x in first["units"]}
    assert units["A"]["owned"] == 4 and units["A"]["owned_min"] == 3 and units["E"]["flex"]
    plain = recommend_state(h, META, sd)  # live's call today: MetaTFT only, no match
    assert plain["comps"][0]["id"] == "m1" and plain["comps"][0]["comp_source"] == "metatft"
    assert recommend_state(Holdings(), None, sd, blitz=BLITZ)["available"] is True

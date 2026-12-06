"""Comp cards. All fixtures are synthetic (made-up units, items, augments, comps)."""

import json
import os
from pathlib import Path

from cloudpeak import compcard
from cloudpeak.compcard import comp_card, decode_position, level_lineups, load_blitz_raw, resolve
from cloudpeak.models import Augment, Champion, Comp, CompUnit, Item, SetData, Sheets, Trait

COSTS = {"Tank": 1, "Wall": 2, "Gun": 4, "Mage": 3, "Flex": 2, "Spare": 1}
TRAITS = {"Tank": ["T_Guard"], "Wall": ["T_Guard"], "Gun": ["T_Shot"], "Mage": ["T_Shot"], "Flex": ["T_Guard", "T_Shot"], "Spare": []}
CODES = {"Tank": "001", "Wall": "002", "Gun": "003", "Mage": "004", "Flex": "005", "Spare": "006"}


def setdata():
    return SetData(
        set_key="19",
        champions=[Champion(id=k, names={"zh_cn": "单位" + k}, cost=v, traits=TRAITS[k], planner_code=CODES[k]) for k, v in COSTS.items()],
        traits=[Trait(id="T_Guard", names={"zh_cn": "守卫"}, breakpoints=[2, 4]), Trait(id="T_Shot", names={"zh_cn": "射手"}, breakpoints=[2])],
        items=[Item(id=i, names={"zh_cn": "装备" + i}, kind="completed") for i in ("I_Edge", "I_Buff", "I_Flail", "I_Spear", "I_Plate", "I_Rare")]
        + [Item(id="C_Sword", names={"zh_cn": "剑"}, kind="component")],
        augments=[Augment(id=a, names={"zh_cn": "海克斯" + a}, tier="gold") for a in ("A_One", "A_Two", "A_Three", "A_Four")],
    )


def blitz_comp(**extra):
    c = {
        "id": "c_one", "slug": "guard-gun", "name_ids": ["T_Guard", "Gun"], "patch": "16.24", "tags": [],
        "carry_units": ["Gun", "Mage"],
        "units": [
            {"id": "Tank", "star_level": 2, "items": [], "core": True},
            {"id": "Wall", "star_level": 2, "items": ["I_Plate"], "core": True},
            {"id": "Gun", "star_level": 3, "items": ["I_Edge", "I_Buff", "I_Flail"], "core": True},
            {"id": "Mage", "star_level": 2, "items": ["I_Spear"], "core": False},
        ],
        # tank front (row 0), carry in the back corner (row 3)
        "units_positions": [{"id": "Tank", "position": 2}, {"id": "Wall", "position": 4}, {"id": "Gun", "position": 27}, {"id": "Mage", "position": 21}],
        "traits": [{"id": "T_Guard", "tier": 1, "style": 1}, {"id": "T_Shot", "tier": 1, "style": 2}],
        "augments": ["A_One", "A_Two"],
        "carousel_priority": ["C_Sword"],
        "strategy": {"type": "fast_8", "level_stage": {"4": "2-1", "5": "2-5", "8": "4-2"}, "level_rolling_gold": {"6": 5, "8": 60, "9": 10}},
        "win_conditions": [{"type": "item", "id": "I_Edge", "improvement": 0.9, "rank": 2}, {"type": "unit", "id": "Gun", "star": 3, "improvement": 1.2}],
        "play_conditions": [],
        "items_stats": [
            {"id": "I_Spear", "pick_rate": 0.4, "holders": [{"id": "Gun", "pick_rate": 0.3}, {"id": "Mage", "pick_rate": 0.7}]},
            {"id": "I_Rare", "pick_rate": 0.2, "holders": [{"id": "Gun", "pick_rate": 0.9}]},
            {"id": "I_Plate", "pick_rate": 0.5, "holders": [{"id": "Gun", "pick_rate": 0.1}]},  # Gun holds too few
        ],
        "stats": {"avg_placement": 3.5, "nb_games": 900, "pick_rate": 0.05, "tier": 1, "top4": 0.6, "win": 0.2},
        "metatft": {"id": "old_cluster_7", "shared": 4, "overlap": 1.0},  # a cluster id the current bundle no longer has
    }
    c.update(extra)
    return c


METATFT = {
    "comps": [
        {"id": "m1", "units": ["Tank", "Wall", "Gun", "Mage"], "name_parts": ["Gun"], "games": 5000, "avg_place": 4.1, "levelling": "Fast 8",
         "builds": [{"unit": "Gun", "items": ["I_Edge", "I_Buff", "I_Spear"], "games": 800, "avg_place": 3.9},
                    {"unit": "Gun", "items": ["I_Edge", "I_Buff", "I_Flail"], "games": 1200, "avg_place": 3.7}]},
        {"id": "m2", "units": ["Flex", "Spare", "Mage"], "name_parts": ["Mage"], "games": 300, "avg_place": 4.6, "levelling": "lvl 7",
         "builds": [{"unit": "Mage", "items": ["I_Spear"], "games": 100, "avg_place": 4.5}]},
    ],
    "comp_augment_tiers": {"m1": {"A_Three": "S", "A_Two": "A"}},
}

SHEETS = Sheets(set_key="19", comps=[
    Comp(id="guard_gun", name="单位Gun · Guard Gun", tier="A", style="速8",
         units=[CompUnit(id="Tank"), CompUnit(id="Wall"), CompUnit(id="Gun", role="carry", items=["I_Edge"], star=3), CompUnit(id="Flex")],
         early=["Tank", "Spare"], augments=["A_Four", "A_One"], tempo="Stage 2: streak."),
])


def raw_comp():
    def opt(rank, names, positions, boards=100, avg=3.0):
        return {"comps_rank": rank, "nb_boards": boards, "avg_placement": avg, "units": [{"name": n} for n in names],
                "units_positions": [{"board_position": p, "unit_api_name": n} for n, p in positions.items()]}

    return {"comp_id": "c_one", "variations": {"levels": {
        "5": [opt(2, ["Tank", "Wall", "Gun", "Mage", "Spare"], {"Tank": 1, "Wall": 2, "Gun": 26, "Mage": 25, "Spare": 3}),
              opt(1, ["Tank", "Wall", "Gun", "Mage", "Flex"], {"Tank": 1, "Wall": 2, "Gun": 27, "Mage": 21, "Flex": 9}, avg=2.9)],
        "4": [opt(1, ["Tank", "Wall", "Gun", "Mage"], {"Tank": 3, "Wall": 4, "Gun": 27, "Mage": 21})],
        "6": [],
    }}}


def card(**kw):
    args = dict(blitz={"comps": [blitz_comp()]}, metatft=METATFT, sheets=SHEETS, blitz_raw={"c_one": raw_comp()})
    args.update(kw)
    return comp_card(kw.pop("key", "blitz:c_one"), setdata(), **{k: v for k, v in args.items() if k != "key"})


def test_positions_decode_row_major_with_row_0_in_front():
    assert [decode_position(p) for p in (0, 6, 7, 20, 21, 27)] == [(0, 0), (0, 6), (1, 0), (2, 6), (3, 0), (3, 6)]
    assert [decode_position(p) for p in (28, -1, None, True, 3.0, "3")] == [None] * 6


def test_blitz_card_board_units_and_carries():
    c = card()
    assert c["key"] == "blitz:c_one" and c["source"] == "blitz" and c["name"] == "守卫 · 单位Gun"
    b = c["board"]
    assert (b["rows"], b["cols"], b["front_row"], b["shifted_rows"]) == (4, 7, 0, [1, 3])
    assert b["cells"][0] == [None, None, "Tank", None, "Wall", None, None]
    assert b["cells"][3] == ["Mage", None, None, None, None, None, "Gun"] and b["cells"][1] == b["cells"][2] == [None] * 7
    gun = next(u for u in c["units"] if u["id"] == "Gun")
    assert (gun["row"], gun["col"], gun["pos"], gun["star"], gun["carry"]) == (3, 6, 27, 3, True)
    assert gun["icon"] == "/api/icon/champions/Gun" and [i["id"] for i in gun["items"]] == ["I_Edge", "I_Buff", "I_Flail"]
    carry = c["carries"][0]
    assert carry["id"] == "Gun" and [(i["id"], i["core"], i["improvement"]) for i in carry["items"]] == [
        ("I_Edge", True, 0.9), ("I_Buff", False, None), ("I_Flail", False, None)]
    assert [(a["id"], a["share"]) for a in carry["alternatives"]] == [("I_Spear", 0.3), ("I_Rare", 0.9)]  # by item pick rate
    assert [bd["games"] for bd in carry["metatft_builds"]] == [1200, 800]
    assert [t["count"] for t in c["traits"]] == [2, 2]
    assert c["carousel"] == [{"id": "C_Sword", "name": "剑", "icon": "/api/icon/items/C_Sword"}]


def test_blitz_card_relinks_metatft_and_merges_augments():
    c = card()
    assert c["metatft"]["id"] == "m1" and c["metatft"]["link"] == "overlap" and compcard.NOTE_RELINK in c["notes"]
    # A_One: Blitz 1 + Academy 2; A_Two: Blitz 2 + MetaTFT A; then the single-source ones: MetaTFT S, Academy
    assert [(a["id"], a["blitz"], a["metatft_tier"], a["academy"]) for a in c["augments"]] == [
        ("A_Two", 2, "A", None), ("A_One", 1, None, 2), ("A_Three", None, "S", None), ("A_Four", None, None, 1)]
    assert c["academy"]["id"] == "guard_gun" and c["academy"]["overlap"] == 0.75
    assert [u["id"] for u in c["academy"]["early"]] == ["Tank", "Spare"]


def test_blitz_card_tempo_and_level_lineups():
    c = card()
    t = c["tempo"]
    assert t["type"] == "fast_8" and t["label"] == "速 8" and t["roll_level"] == 8 and t["roll_stage"] == "4-2"
    lv = c["lineups"]
    assert [x["level"] for x in lv] == [4, 5]  # level 6 has no lineup: left out
    assert [x["stage"] for x in lv] == ["2-1", "2-5"]
    five = lv[1]
    assert {u["id"] for u in five["units"]} == {"Tank", "Wall", "Gun", "Mage", "Flex"}  # Blitz's rank 1, not the first listed
    assert five["cells"][1][2] == "Flex" and five["options"] == 2 and five["avg_place"] == 2.9
    assert compcard.NOTE_NO_LV3 in c["notes"]
    # 100 boards each: not thin; a lineup seen on fewer boards than the comp ranking's prior is
    raw = raw_comp()
    raw["variations"]["levels"]["4"][0]["nb_boards"] = compcard.PRIOR_GAMES - 1
    thin = card(blitz_raw={"c_one": raw})
    assert [x["thin"] for x in lv] == [False, False] and [x["thin"] for x in thin["lineups"]] == [True, False]
    assert any(n.startswith("4 级阵容的样本不到") for n in thin["notes"])


def test_levels_past_the_final_board_say_whom_to_add_where_the_traits_it_moves_and_what_the_data_lacks():
    """The final board has 4 units; Blitz's most-played lineups past it: 5 adds Flex (row 1), 6 adds Flex and Spare and
    does without Mage (Spare listed twice: once), 7 is seen on too few boards, 8..10 are not in the data. The linked
    Academy guide's 封顶可加 names a unit off the board, one on it and a name the set does not know."""
    raw = raw_comp()
    raw["variations"]["levels"]["6"] = [{"comps_rank": 1, "nb_boards": 40, "avg_placement": 2.5,
                                        "units": [{"name": n} for n in ("Tank", "Wall", "Gun", "Flex", "Spare", "Spare")],
                                        "units_positions": [{"board_position": p, "unit_api_name": n}
                                                            for n, p in {"Tank": 1, "Wall": 2, "Gun": 27, "Flex": 9, "Spare": 0}.items()]}]
    raw["variations"]["levels"]["7"] = [{"comps_rank": 1, "nb_boards": compcard.PRIOR_GAMES - 1, "avg_placement": 3.0,
                                        "units": [{"name": n} for n in ("Tank", "Wall", "Gun", "Mage", "Flex", "Spare", "Spare")],
                                        "units_positions": []}]
    sheets = Sheets(set_key="19", comps=[Comp(**{**SHEETS.comps[0].__dict__, "notes": "封顶可加：单位Spare、单位Gun、没这个人"})])
    lu = card(blitz_raw={"c_one": raw}, sheets=sheets)["level_ups"]
    assert lu["final"] == 4 and lu["note"] is None and [u["id"] for u in lu["capped"]] == ["Spare"]
    five, six, seven = lu["levels"][:3]
    assert [x["level"] for x in lu["levels"]] == [5, 6, 7, 8, 9, 10] and all(x["missing"] for x in lu["levels"][3:])
    assert [(a["id"], a["where"], a["row"]) for a in five["adds"]] == [("Flex", "第二排", 1)] and five["drops"] == []
    assert (five["boards"], five["avg_place"], five["thin"], five["stage"]) == (100, 2.9, False, "2-5")
    # Flex carries both traits: each goes 2 -> 3 and stays in its tier
    assert [(t["id"], t["from"], t["to"], t["tier_from"], t["tier_to"]) for t in five["traits"]] == [("T_Guard", 2, 3, 1, 1), ("T_Shot", 2, 3, 1, 1)]
    # front to back, as the lineup lists them
    assert [(a["id"], a["where"]) for a in six["adds"]] == [("Spare", "前排"), ("Flex", "第二排")] and [d["id"] for d in six["drops"]] == ["Mage"]
    assert [(t["id"], t["from"], t["to"]) for t in six["traits"]] == [("T_Guard", 2, 3)]  # Shot: Mage out, Flex in, still 2
    assert seven["thin"] and seven["boards"] == compcard.PRIOR_GAMES - 1
    assert lu["levels"][3]["stage"] == "4-2"  # level 8 is missing, its stage from the comp's levelling plan


def test_trait_links_name_a_new_or_higher_tier_and_skip_the_rest():
    sd = SetData(set_key="19",
                 champions=[Champion(id="A", names={"zh_cn": "A"}, cost=1, traits=["T_Two", "T_Own"]),
                            Champion(id="B", names={"zh_cn": "B"}, cost=1, traits=["T_Two"]),
                            Champion(id="C", names={"zh_cn": "C"}, cost=1, traits=["T_Four"])],
                 traits=[Trait(id="T_Two", names={"zh_cn": "二"}, breakpoints=[2, 4]), Trait(id="T_Own", names={"zh_cn": "独"}, breakpoints=[1]),
                         Trait(id="T_Four", names={"zh_cn": "四"}, breakpoints=[4])])
    from cloudpeak.comps import Lookup

    out = compcard.trait_links(["B"], ["B", "A", "C"], Lookup(sd))
    # T_Two 1 -> 2: newly active; T_Own (a unit's own one-unit trait) and T_Four (still below 4) are not links
    assert out == [{"id": "T_Two", "name": "二", "from": 1, "to": 2, "tier_from": 0, "tier_to": 1}]
    assert compcard.trait_links(["A", "B"], ["A"], Lookup(sd))[0]["tier_to"] == 0  # one that drops out of its tier is named


def test_metatft_and_academy_cards_say_they_have_no_per_level_boards():
    m = card(key="metatft:m1")["level_ups"]
    assert m["levels"] == [] and m["note"] == compcard.NOTE_LEVELS_METATFT
    sheets = Sheets(set_key="19", comps=[Comp(**{**SHEETS.comps[0].__dict__, "notes": "封顶可加：单位Spare"})])
    a = card(key="academy:guard_gun", sheets=sheets)["level_ups"]
    assert a["levels"] == [] and a["note"] == compcard.NOTE_LEVELS_ACADEMY and [u["id"] for u in a["capped"]] == ["Spare"]
    assert card(blitz_raw=None)["level_ups"]["levels"] == []  # no raw file: no levels (the card's notes say why)


def test_a_comp_no_source_gives_augments_for_says_so():
    bare = blitz_comp(augments=[], metatft=None)
    c = comp_card("c_one", setdata(), blitz={"comps": [bare]}, metatft={"comps": []}, sheets=None)
    assert c["augments"] == [] and compcard.NOTE_NO_AUGMENTS in c["notes"]
    assert compcard.NOTE_NO_AUGMENTS not in card()["notes"]


def test_without_the_raw_file_the_card_says_so_and_invents_no_lineups():
    c = card(blitz_raw=None)
    assert c["lineups"] == [] and compcard.NOTE_NO_RAW in c["notes"] and compcard.NOTE_NO_LV3 not in c["notes"]
    assert card(blitz_raw={})["lineups"] == []


def test_planner_code_and_json_round_trip():
    c = card()
    assert c["planner"]["code"] == "02" + "001002003004" + "000" * 6 + "TFTSet19"
    assert json.loads(json.dumps(c, ensure_ascii=False)) == c


def test_metatft_and_academy_cards():
    m = card(key="metatft:m2")
    assert m["source"] == "metatft" and m["lineups"] == [] and m["board"]["inferred"] and m["board"]["source"] == "inferred"
    assert m["carries"][0]["id"] == "Mage" and compcard.NOTE_INFERRED in m["notes"]
    # no positions in MetaTFT: every unit on the inferred board, the main carry in a back corner, the rest where the
    # Blitz comp sharing the most units (Flex, Spare: none here) or its own role puts it
    placed = {x: (r, c) for r, row in enumerate(m["board"]["cells"]) for c, x in enumerate(row) if x}
    assert set(placed) == {"Flex", "Spare", "Mage"} and placed["Mage"] == (3, 0)
    assert all((u["row"], u["col"]) == placed[u["id"]] for u in m["units"])
    # the tempo section from the levelling plan the econ block uses for the comp (MetaTFT label -> Blitz medians)
    from cloudpeak.econ import LABEL_PLANS
    assert m["tempo"]["label"] == "7 级 D 牌" and m["tempo"]["type"] == "roll_7" and m["tempo"]["source"] == "metatft"
    assert m["tempo"]["level_stage"] == LABEL_PLANS["lvl 7"]["level_stage"] and m["tempo"]["roll_level"] == 7
    assert m["tempo"]["roll_stage"] == "3-7" and m["tempo"]["level_rolling_gold"] == {"7": 69}
    assert any(n.startswith("节奏：MetaTFT 只给标签「lvl 7」") for n in m["notes"])
    meta = {"comps": [dict(METATFT["comps"][1], levelling="")]}
    bare = comp_card("metatft:m2", setdata(), metatft=meta)
    assert bare["tempo"]["level_stage"] == {} and "节奏：MetaTFT 没给这套阵容的升级节奏" in bare["notes"]
    a = card(key="academy:guard_gun")
    assert a["source"] == "academy" and a["blitz_similar"] == "blitz:c_one" and a["board"]["inferred"]
    b = card()  # the Blitz comp sharing the most units gives its positions: an Academy comp of its units stands as it does
    spots = {x: (r, c) for r, row in enumerate(b["board"]["cells"]) for c, x in enumerate(row) if x}
    assert all(spots[x] == (r, c) for r, row in enumerate(a["board"]["cells"]) for c, x in enumerate(row) if x and x in spots)
    assert [x["id"] for x in a["augments"]] == ["A_Four", "A_One"] and a["carries"][0]["items"][0]["id"] == "I_Edge"
    json.dumps(m), json.dumps(a)


def test_resolve_accepts_keys_bare_ids_and_slugs():
    blitz = {"comps": [blitz_comp()]}
    assert resolve("guard-gun", blitz, METATFT, SHEETS)[0] == "blitz"
    assert resolve("c_one", blitz, METATFT, SHEETS)[0] == "blitz"
    assert resolve("m1", blitz, METATFT, SHEETS)[0] == "metatft"
    assert resolve("guard_gun", blitz, METATFT, SHEETS)[0] == "academy"
    assert resolve("metatft:c_one", blitz, METATFT, SHEETS) is None
    assert card(key="blitz:nope") is None


def test_level_lineups_map_raw_unit_names_and_skip_bad_positions():
    raw = {"variations": {"levels": {"4": [{"comps_rank": 1, "units": [{"name": "Tank"}, {"name": "Gun"}],
                                            "units_positions": [{"board_position": 40, "unit_api_name": "Tank"},
                                                                {"board_position": 22, "unit_api_name": "Gun"}]}]}}}
    out = level_lineups(raw, setdata())
    assert out[0]["stage"] is None and [(u["id"], u["row"], u["col"]) for u in out[0]["units"]] == [("Gun", 3, 1), ("Tank", None, None)]
    assert level_lineups(None, setdata()) == [] and level_lineups({"variations": []}, setdata()) == []


def test_load_blitz_raw_reads_by_comp_id_and_rereads_on_change(tmp_path):
    path = tmp_path / "raw-19.json"
    assert load_blitz_raw("19", tmp_path) == {}
    path.write_text(json.dumps({"query": {}, "data": [raw_comp()]}), encoding="utf-8")
    assert list(load_blitz_raw("19", tmp_path)) == ["c_one"]
    path.write_text(json.dumps({"query": {}, "data": [dict(raw_comp(), comp_id="c_two"), raw_comp()]}), encoding="utf-8")
    os.utime(path, ns=(1, 10**18))
    assert sorted(load_blitz_raw("19", tmp_path)) == ["c_one", "c_two"]
    path.write_text("{bad", encoding="utf-8")
    os.utime(path, ns=(1, 2 * 10**18))
    assert load_blitz_raw("19", tmp_path) == {}


def test_load_blitz_raw_caches_a_bad_or_missing_file_as_one_shared_empty_result(tmp_path, monkeypatch):
    """A file cut off mid-sync is parsed once per change, not on every publish; a missing one answers the
    same object each time (the panel's comp-card cache keys on its id)."""
    path = tmp_path / "raw-19.json"
    path.write_text('{"data": [' + '{"comp_id": "x"},' * 50, encoding="utf-8")
    reads = []
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (reads.append(self.name), real(self, *a, **k))[1])
    first, second = load_blitz_raw("19", tmp_path), load_blitz_raw("19", tmp_path)
    assert first == {} and first is second and reads == ["raw-19.json"]
    empty = tmp_path / "none"
    assert load_blitz_raw("19", empty) is load_blitz_raw("19", empty)


def test_a_metatft_comp_main_carry_is_its_named_damage_unit_not_the_tank_with_more_build_games():
    """MetaTFT builds sorted by games put a tank first (大触打击乐 · 德莱文: the tank's build had more games
    than the named carry's); the main carry is the damage unit in the name, tank builds last."""
    from cloudpeak.comps import Lookup, build_carries, candidates

    sd = setdata()
    sd.items += [Item(id="I_Vest", names={"zh_cn": "甲"}, kind="completed", tags=["Item.Equippable.Category.Tank"]),
                 Item(id="I_Mail", names={"zh_cn": "铠"}, kind="completed", tags=["Item.Equippable.Category.Tank"]),
                 Item(id="I_Bow", names={"zh_cn": "弓"}, kind="completed", tags=["Item.Equippable.Category.Attack"])]
    meta = {"comps": [{"id": "m9", "units": ["Tank", "Gun", "Mage", "Wall"], "name_parts": ["Gun"], "games": 3000, "avg_place": 4.5,
                       "levelling": "lvl 7",
                       "builds": [{"unit": "Gun", "items": ["I_Edge", "I_Bow", "I_Buff"], "games": 630, "avg_place": 3.8},
                                  {"unit": "Tank", "items": ["I_Vest", "I_Mail", "I_Plate"], "games": 760, "avg_place": 3.9},
                                  {"unit": "Mage", "items": ["I_Bow", "I_Spear", "I_Rare"], "games": 900, "avg_place": 3.3}]}]}
    lk = Lookup(sd)
    assert build_carries(meta["comps"][0]["builds"], ["Gun"], lk) == ["Gun", "Mage", "Tank"]
    assert build_carries(meta["comps"][0]["builds"], [], lk) == ["Mage", "Gun", "Tank"]  # no name: most games among the damage builds
    cand = candidates(meta, None, lk)[0]
    assert cand["carries"][0] == "Gun"
    c = comp_card("metatft:m9", sd, metatft=meta)
    assert [x["id"] for x in c["carries"]] == ["Gun", "Mage", "Tank"]


def test_a_carrys_other_items_fill_two_rows_from_its_most_played_and_the_augments_fill_to_six():
    """The reference's 3 x 3 builds and its row of augments: a comp whose source gives one build had a 1 x 3 grid,
    10 of the 45 Blitz comps listed no augment."""
    from cloudpeak.models import AugmentNote

    meta = dict(METATFT, unit_items={"units": {"Gun": {"games": 1000}}, "items": {},
                                     "unit_items": {"Gun": {"I_Rare": {"games": 400}, "I_Plate": {"games": 100}, "I_Spear": {"games": 50},
                                                            "I_Edge": {"games": 900}, "C_Sword": {"games": 600}, "I_Flail": {"games": 10}}}})
    c = comp_card("blitz:c_one", setdata(), blitz={"comps": [blitz_comp()]}, metatft=meta, sheets=SHEETS)
    gun = next(x for x in c["carries"] if x["id"] == "Gun")
    # the comp's own holder rows first (by the item's pick rate: I_Spear, I_Rare), then what it holds most (I_Plate);
    # never a build item, a component or an item on under 3% of its games
    assert [a["id"] for a in gun["alternatives"]] == ["I_Spear", "I_Rare", "I_Plate"]
    sd = setdata()
    sd.augments[2].associated_traits = ["T_Guard"]  # A_Three builds on a trait the comp plays
    sd.augments[3].associated_traits = ["T_Other"]
    sheets = Sheets(set_key="19", comps=SHEETS.comps, augment_notes={"A_Three": AugmentNote(rating="S"), "A_Four": AugmentNote(rating="S")})
    filled = comp_card("blitz:c_one", sd, blitz={"comps": [blitz_comp(augments=[])]}, metatft=None, sheets=sheets)
    assert [(a["id"], a.get("fill", False)) for a in filled["augments"]] == [("A_Four", False), ("A_One", False), ("A_Three", True)]

"""My built items against each comp (comps.item_match): completed items assigned to the comp's item holders,
three per holder, each once, tank items to tanks; components only for open slots; the main carry's missing
items; the item weight's stage ramp; the "按你的装备" list. All data is synthetic."""

import pytest

from cloudpeak.comps import (
    COMPONENT_FIT,
    COMPONENT_LONE,
    ITEM_FIT_FLOOR,
    ITEM_HOLDERS_MAX,
    ITEM_ROLE_SECOND,
    TANK_ITEM_TAG,
    W_ITEMS,
    W_ITEMS_EARLY,
    candidates,
    comps_state,
    hand_context,
    held_items,
    item_match,
    items_weight,
    score_all,
)
import cloudpeak.comps as comps_mod
from cloudpeak.models import Champion, Item, SetData, Trait
from cloudpeak.recommend import holdings

TANK = [TANK_ITEM_TAG]
UNITS = {"Ad": 4, "Ap": 4, "Tk": 2, "Fx": 1, "Gx": 1, "Hx": 2, "Ix": 3}


def setdata():
    comp = lambda i, a, b, tags=(), name=None: Item(id=i, names={"zh_cn": name or i}, kind="completed", composition=[a, b], tags=list(tags))  # noqa: E731
    return SetData(
        set_key="19",
        champions=[Champion(id=k, names={"zh_cn": "单位" + k}, cost=v, traits=["T_X"]) for k, v in UNITS.items()],
        traits=[Trait(id="T_X", names={"zh_cn": "某羁绊"}, breakpoints=[2, 4], units=list(UNITS))],
        items=[
            Item(id="Sword", names={"zh_cn": "大剑"}, kind="component"),
            Item(id="Rod", names={"zh_cn": "大棒"}, kind="component"),
            Item(id="Vest", names={"zh_cn": "锁甲"}, kind="component"),
            Item(id="Bow", names={"zh_cn": "弓"}, kind="component"),
            Item(id="DA_Component_Spatula", names={"zh_cn": "金铲铲"}, kind="component"),
            comp("IE", "Sword", "Bow", name="无尽"),
            comp("DB", "Sword", "Sword", name="死亡之刃"),
            comp("LW", "Bow", "Bow", name="轻语"),
            comp("Mix", "Sword", "Rod", name="混合"),
            comp("Cap", "Rod", "Rod", name="帽子"),
            comp("Gun", "Rod", "Bow", name="法枪"),
            comp("Plate", "Vest", "Vest", TANK, name="板甲"),
            comp("Bramble", "Vest", "Bow", TANK, name="反甲"),
            comp("Claw", "Vest", "Rod", TANK, name="龙爪"),
            Item(id="IERadiant", names={"zh_cn": "光明无尽"}, kind="radiant"),
            Item(id="RadiantChest", names={"zh_cn": "光明版幸运装备宝箱"}, kind="radiant", tags=["Radiant", "Item.Equippable.Consumable.Radiant"]),
            Item(id="Art", names={"zh_cn": "神器"}, kind="artifact"),
            Item(id="T_X_Emblem", names={"zh_cn": "某纹章"}, kind="emblem"),
        ],
    )


def bunit(uid, items=(), core=True):
    return {"id": uid, "star_level": 2, "items": list(items), "core": core}


def bcomp(cid, units, carry_units, avg=4.0, games=1000, items_stats=()):
    return {"id": cid, "slug": cid, "name_ids": [carry_units[0]], "carry_units": carry_units, "units": units, "traits": [{"id": "T_X", "tier": 1}],
            "augments": [], "strategy": {"type": "fast_8"}, "win_conditions": [], "play_conditions": [], "items_stats": list(items_stats),
            "stats": {"avg_placement": avg, "nb_games": games}, "metatft": None}


# ad: an AD carry (IE, DB, LW) and a tank (Plate, Bramble); ap: an AP carry (Cap, Gun, Mix) and the same tank
BLITZ = {"comps": [
    bcomp("ad", [bunit("Ad", ["IE", "DB", "LW"]), bunit("Tk", ["Plate", "Bramble"]), bunit("Fx"), bunit("Gx")], ["Ad", "Tk"], avg=4.2),
    bcomp("ap", [bunit("Ap", ["Cap", "Gun", "Mix"]), bunit("Tk", ["Plate", "Bramble"]), bunit("Fx"), bunit("Hx")], ["Ap", "Tk"], avg=4.0),
]}


def by_key(cands, key):
    return next(c for c in cands if c["key"] == key)


def u(uid, star=1, items=()):
    return {"id": uid, "star": star, "items": list(items)}


def mine(board, bench=()):
    """``held_items`` the way the panel builds it: the hand with the bench as read (``bench`` None: not read)."""
    sd = setdata()
    hand = hand_context([], None if bench is None else list(bench), board, sd, stage="3-2")
    return held_items(board, hand, sd), hand


# ------------------------------------------------------------------ the assignment


def test_completed_items_go_to_the_holders_builds_and_the_ad_comp_takes_ad_items():
    sd = setdata()
    cands = candidates(None, BLITZ, sd)
    items, _ = mine([u("Fx", items=["IE", "DB"]), u("Gx", items=["Plate"])], bench=[])
    ad = item_match(by_key(cands, "blitz:ad"), items, sd)
    # the main carry's build items in full; a tank item on the tank at the side holders' share
    assert [(a["item"], a["to_unit"], a["fit"], a["core"]) for a in ad["assigned"]] == [("IE", "Ad", 1.0, True), ("DB", "Ad", 1.0, True),
                                                                                       ("Plate", "Tk", ITEM_ROLE_SECOND, True)]
    assert ad["value"] == round((2 + ITEM_ROLE_SECOND) / 3, 3) and ad["matched"] == ad["held"] == 3 and not ad["unused"]
    ap = item_match(by_key(cands, "blitz:ap"), items, sd)
    assert [a["item"] for a in ap["assigned"]] == ["Plate"] and {x["item"] for x in ap["unused"]} == {"IE", "DB"}
    assert ap["value"] == round(ITEM_ROLE_SECOND / 3, 3)
    assert ad["carry"] == "Ad" and ap["carry"] == "Ap"


def test_a_holder_takes_three_items_each_copy_once_and_a_radiant_counts_as_its_normal_version():
    sd = setdata()
    ad = by_key(candidates(None, BLITZ, sd), "blitz:ad")
    items, _ = mine([u("Fx", items=["IERadiant", "DB", "LW"]), u("Gx", items=["IE"])], bench=[])
    m = item_match(ad, items, sd)
    on_ad = [a["item"] for a in m["assigned"] if a["to_unit"] == "Ad"]
    assert len(on_ad) == 3 and "IERadiant" in on_ad  # radiant IE in the build, the plain IE has no fourth slot
    assert [x["item"] for x in m["unused"]] == ["IE"] and m["missing"] == []


def test_a_tank_item_goes_to_a_tank_holder_only_unless_the_holders_own_build_has_it():
    sd = setdata()
    blitz = {"comps": [bcomp("c", [bunit("Ad", ["IE", "DB", "LW"]), bunit("Fx")], ["Ad"],
                             items_stats=[{"id": "Claw", "pick_rate": 0.9, "holders": [{"id": "Ad", "pick_rate": 0.9}]},
                                          {"id": "Gun", "pick_rate": 0.9, "holders": [{"id": "Ad", "pick_rate": 0.9}]}])]}
    c = candidates(None, blitz, sd)[0]
    items, _ = mine([u("Fx", items=["Claw", "Gun"])], bench=[])
    m = item_match(c, items, sd)
    assert [a["item"] for a in m["assigned"]] == ["Gun"] and m["assigned"][0]["source"] == "blitz"  # 81% of the boards: a full fit
    assert [x["item"] for x in m["unused"]] == ["Claw"]  # the carry is not a tank: the tank item stays unused


def test_an_item_with_a_second_holder_moves_there_to_free_the_main_carrys_slot(monkeypatch):
    """Greedy alone puts IE on the carry first (fit 1.0 on both) and leaves DB / LW / Mix fighting for two slots."""
    sd = setdata()
    blitz = {"comps": [bcomp("c", [bunit("Ad", ["IE", "DB", "LW"]), bunit("Hx", ["IE"]), bunit("Fx")], ["Ad", "Hx"],
                             items_stats=[{"id": "Mix", "pick_rate": 0.9, "holders": [{"id": "Ad", "pick_rate": 0.9}]}])]}
    c = candidates(None, blitz, sd)[0]
    items, _ = mine([u("Fx", items=["IE", "DB", "LW"]), u("Gx", items=["Mix"])], bench=[])
    m = item_match(c, items, sd)
    assert m["matched"] == 4 and m["value"] == round((3 + ITEM_ROLE_SECOND) / 4, 3)  # three on the main carry, IE on the side holder
    assert next(a["to_unit"] for a in m["assigned"] if a["item"] == "IE") == "Hx"
    # an item on another holder of the comp stays there: taking it off costs a remover or the unit, and the main
    # carry fits it only 0.3 better (ITEM_MOVE_MIN 0.5); the main carry's missing items name it
    held_on_hx, _ = mine([u("Hx", items=["IE"])], bench=[])
    m2 = item_match(c, held_on_hx, sd)
    assert m2["assigned"][0]["to_unit"] == "Hx" and m2["assigned"][0]["stays"] is True
    assert [x["item"] for x in m2["missing"]] == ["IE", "DB"]
    # with a smaller move cost the main carry takes its build item, also from the other holder that holds it now
    monkeypatch.setattr(comps_mod, "ITEM_MOVE_MIN", 0.2)
    m3 = item_match(c, held_on_hx, sd)
    assert m3["assigned"][0]["to_unit"] == "Ad" and m3["assigned"][0]["stays"] is False
    assert [x["item"] for x in m3["missing"]] == ["DB", "LW"]


def test_components_count_half_for_an_open_slot_and_the_missing_items_name_the_held_part():
    sd = setdata()
    ad = by_key(candidates(None, BLITZ, sd), "blitz:ad")
    items, _ = mine([u("Fx", items=["IE"])], bench=["Bow", "Rod", "Art", "DA_Component_Spatula"])
    assert [h["id"] for h in items["components"]] == ["Bow", "Rod"]  # the artifact and the Spatula are left out
    m = item_match(ad, items, sd)
    # IE is on Ad already: the Bow goes into its LW; the Rod into a tank item for the tank (any tank item suits a tank)
    assert [(x["item"], x["makes"], x["to_unit"]) for x in m["components"]] == [("Bow", "LW", "Ad"), ("Rod", "Claw", "Tk")]
    lone = COMPONENT_FIT * COMPONENT_LONE  # no second Bow in hand: the LW is not there yet
    assert m["components"][0]["fit"] == lone and m["components"][0]["with"] is None
    assert m["components"][1]["fit"] == round(lone * ITEM_ROLE_SECOND, 3)
    assert m["value"] == round((1 + lone + lone * ITEM_ROLE_SECOND) / max(1 + 2 * COMPONENT_FIT, ITEM_FIT_FLOOR), 3)
    assert [x["item"] for x in m["missing"]] == ["DB", "LW"]  # two at most; LW is built from the held Bow
    assert m["missing"][1]["have"] == ["弓"] and m["missing"][0]["have"] == []
    full = [u("Fx", items=["IE", "DB", "LW"])]
    m2 = item_match(ad, mine(full, bench=["Bow"])[0], sd)
    assert not any(x["to_unit"] == "Ad" for x in m2["components"])  # the carry's three slots are taken


def test_a_holder_takes_a_build_item_in_as_many_copies_as_a_build_lists_and_the_missing_items_fit_its_open_slots():
    """Three IE for a carry whose build has one IE: one is its build item, the others go elsewhere or stay unused,
    and the carry still misses DB and LW for its two open slots (not three slots full of IE)."""
    sd = setdata()
    ad = by_key(candidates(None, BLITZ, sd), "blitz:ad")
    items, _ = mine([u("Fx", items=["IE", "IE", "IE"])], bench=[])
    m = item_match(ad, items, sd)
    assert [(a["item"], a["to_unit"], a["core"]) for a in m["assigned"]] == [("IE", "Ad", True)]
    assert len(m["unused"]) == 2 and m["fit_sum"] == 1.0 and m["value"] == round(1 / 3, 3)
    assert [x["item"] for x in m["missing"]] == ["DB", "LW"]
    two = {"comps": [bcomp("db2", [bunit("Ad", ["DB", "DB", "IE"]), bunit("Fx")], ["Ad"])]}
    m2 = item_match(candidates(None, two, sd)[0], mine([u("Fx", items=["DB", "DB", "DB"])], bench=[])[0], sd)
    assert [a["item"] for a in m2["assigned"]] == ["DB", "DB"] and len(m2["unused"]) == 1  # the build lists two
    assert [(x["item"], x["count"]) for x in m2["missing"]] == [("IE", 1)]
    full = item_match(ad, mine([u("Fx", items=["IE", "DB", "LW"])], bench=[])[0], sd)
    assert full["missing"] == []


def test_components_pair_into_one_item_per_recipe_and_the_partner_must_be_in_hand():
    """Two Rods and a Sword for a carry whose build is one Mix (Sword + Rod): one Mix, not three."""
    sd = setdata()
    blitz = {"comps": [bcomp("t", [bunit("Ap", ["Mix"]), bunit("Fx")], ["Ap"])]}
    c = candidates(None, blitz, sd)[0]
    m = item_match(c, mine([u("Fx")], bench=["Rod", "Rod", "Sword"])[0], sd)
    assert sorted((x["item"], x["makes"], x["to_unit"], x["with"]) for x in m["components"]) == [("Rod", "Mix", "Ap", "Sword"), ("Sword", "Mix", "Ap", "Rod")]
    assert m["fit_sum"] == 2 * COMPONENT_FIT and m["completed_sum"] == 0.0 and m["pairs"] == 1
    # Sword, Sword, Bow for the AD carry: the pair DB, then the Bow alone (its partner Sword is in the pair)
    ad = by_key(candidates(None, BLITZ, sd), "blitz:ad")
    m2 = item_match(ad, mine([u("Fx")], bench=["Sword", "Sword", "Bow"])[0], sd)
    made = sorted((x["makes"], x["fit"]) for x in m2["components"])
    assert made[:2] == [("DB", COMPONENT_FIT), ("DB", COMPONENT_FIT)] and made[2][1] == COMPONENT_FIT * COMPONENT_LONE
    assert m2["component_sum"] == 2 * COMPONENT_FIT + COMPONENT_FIT * COMPONENT_LONE


def test_bench_items_count_and_an_unread_bench_is_said():
    sd = setdata()
    board = [u("Fx", items=["IE"])]
    read, _ = mine(board, bench=["DB"])
    assert [(h["id"], h["where"]) for h in read["completed"]] == [("IE", "board"), ("DB", "bench")] and read["bench_read"] is True
    unread, hand = mine(board, bench=None)
    assert [h["id"] for h in unread["completed"]] == ["IE"] and unread["bench_read"] is False
    assert any("成装" in m for m in hand["missing"])
    no_hand = held_items(board + [u("Gx", items=["T_X_Emblem"])], None, sd, emblems=True)
    assert no_hand["bench_read"] is None and [h["id"] for h in no_hand["emblems"]] == ["T_X_Emblem"]


def test_a_radiant_consumable_is_no_completed_item_and_does_not_raise_the_item_weight():
    """光明版幸运装备宝箱 is kind "radiant" in the set data but a chest that opens into items (a consumable tag)."""
    sd = setdata()
    items, hand = mine([u("Fx", items=["IE"])], bench=["RadiantChest", "DB"])
    assert [h["id"] for h in items["completed"]] == ["IE", "DB"]
    ad = by_key(candidates(None, BLITZ, sd), "blitz:ad")
    m = item_match(ad, items, sd)
    assert m["held"] == 2 and m["matched"] == 2 and not m["unused"]
    one, hand1 = mine([u("Fx", items=["IE"])], bench=["RadiantChest"])
    scored = score_all(candidates(None, BLITZ, sd), holdings(None, [u("Fx")]), [u("Fx", items=["IE"])], [], sd, hand=hand1)
    assert all(x["breakdown"]["items"]["weight"] == W_ITEMS for x in scored)  # one completed item: no early weight
    assert "装备合 1/1" in next(x for x in scored if x["comp"]["key"] == "blitz:ad")["why"]


# ------------------------------------------------------------------ the weight and the ranking


@pytest.mark.parametrize("stage,held,weight", [
    ("2-1", 2, W_ITEMS_EARLY), ("4-1", 3, W_ITEMS_EARLY), ("4-3", 2, round(W_ITEMS_EARLY - (W_ITEMS_EARLY - W_ITEMS) * 2 / 5, 3)),
    ("4-6", 2, W_ITEMS), ("5-1", 4, W_ITEMS), ("2-1", 1, W_ITEMS), (None, 4, W_ITEMS),
])
def test_the_item_weight_is_early_until_4_1_falls_by_4_6_and_needs_two_completed_items(stage, held, weight):
    assert items_weight(stage, held)["weight"] == pytest.approx(weight)


def test_built_ad_items_put_the_ad_comp_first_early_even_when_the_board_leans_ap():
    sd = setdata()
    cands = candidates(None, BLITZ, sd)
    board = [u("Ap"), u("Hx"), u("Fx", items=["IE", "DB"]), u("Gx", items=["LW"])]
    h = holdings(None, board)
    early = hand_context([], [], board, sd, stage="3-2")
    scored = score_all(cands, h, board, [], sd, hand=early)
    assert scored[0]["comp"]["key"] == "blitz:ad"
    it = scored[0]["breakdown"]["items"]
    assert it["weight"] == W_ITEMS_EARLY and it["points"] == W_ITEMS_EARLY and it["early"]
    assert "装备合 3/3" in scored[0]["why"] and "装备合 0/3" in scored[1]["why"]
    late = score_all(cands, h, board, [], sd, hand=hand_context([], [], board, sd, stage="5-1"))
    assert late[0]["comp"]["key"] == "blitz:ap"  # later the units weigh more: 2 AP-comp units on the board
    assert next(x for x in late if x["comp"]["key"] == "blitz:ad")["breakdown"]["items"]["weight"] == W_ITEMS


def test_late_my_items_count_only_for_comps_in_their_reach_and_the_comps_block_says_what_my_items_are():
    sd = setdata()
    board = [u("Ap"), u("Hx"), u("Fx", items=["IE", "DB"]), u("Gx", items=["Plate"])]
    match = {"game_id": 1, "last_write": {"write": 4, "stage": "3-2"}, "me": {"health": 60, "board": board}, "players": []}
    st = comps_state(match, None, sd, None, BLITZ, holdings(None, board), hand=hand_context([], [], board, sd, stage="3-2"))
    gh = st["gear_held"]
    assert [h["item"] for h in gh["held"]["completed"]] == ["IE", "DB", "Plate"] and gh["weight"]["early"] and gh["missing"] == []
    ad = next(x for x in st["ranked"] if x["key"] == "blitz:ad")["breakdown"]["items"]
    assert ad["matched"] == 3 and ad["reach"] is True  # 3-2: before 4-1 every comp is in reach
    late = comps_state(match, None, sd, None, BLITZ, holdings(None, board), target="blitz:ap",
                       hand=hand_context([], [], board, sd, stage="4-1"))
    ad_late = next(x for x in late["ranked"] if x["key"] == "blitz:ad")["breakdown"]["items"]
    assert ad_late["points"] == 0.0 and ad_late["reach"] is False and ad_late["shared"] == 2.0  # ad shares only Fx, Gx with my board: 2 < 3
    led = holdings({"units": {"Ad": {"copies": 1}, "Tk": {"copies": 1}}}, board)  # bought, not on the board: half each
    ledger = comps_state(match, None, sd, None, BLITZ, led, hand=hand_context([], [], board, sd, stage="4-1"))
    ad_led = next(x for x in ledger["ranked"] if x["key"] == "blitz:ad")["breakdown"]["items"]
    assert ad_led["reach"] is True and ad_led["shared"] == 3.0  # 2 + 0.5 + 0.5 = 3
    assert "items_comps" not in st  # the 按你的装备 list is gone: the target card's 装备 section and the alternatives' tags say it


# ------------------------------------------------------------------ roles, tanks, the bench, the list's order


def test_an_item_counts_in_full_on_the_main_carry_and_less_on_a_side_holder_and_a_comp_keeps_four_holders():
    """A Cap is the AP carry's own build item in one comp and a side carry's in another: the comp whose main carry
    takes it counts it in full. A comp keeps ITEM_HOLDERS_MAX holders however many units its source names."""
    sd = setdata()
    blitz = {"comps": [bcomp("apc", [bunit("Ap", ["Cap", "Gun"]), bunit("Fx")], ["Ap"]),
                       bcomp("adc", [bunit("Ad", ["IE", "DB"]), bunit("Hx", ["Cap"]), bunit("Fx")], ["Ad", "Hx"])]}
    cands = candidates(None, blitz, sd)
    items, _ = mine([u("Gx", items=["Cap"])], bench=[])
    apc, adc = (item_match(by_key(cands, k), items, sd) for k in ("blitz:apc", "blitz:adc"))
    assert (apc["assigned"][0]["to_unit"], apc["assigned"][0]["fit"]) == ("Ap", 1.0)
    assert (adc["assigned"][0]["to_unit"], adc["assigned"][0]["fit"]) == ("Hx", ITEM_ROLE_SECOND)
    many = {"comps": [bcomp("six", [bunit(k, ["IE"]) for k in ("Ad", "Ap", "Tk", "Fx", "Gx", "Hx")], ["Ad"])]}
    holders = candidates(None, many, sd)[0]["carriers"]
    assert len(holders) == ITEM_HOLDERS_MAX == 4
    assert [(h["id"], h["role"]) for h in holders] == [("Ad", "main"), ("Ap", "second"), ("Tk", "second"), ("Fx", "second")]


def test_tank_items_go_to_any_tank_alike_and_neither_raise_the_item_weight_nor_point_at_a_comp():
    sd = setdata()
    cands = candidates(None, BLITZ, sd)
    board = [u("Ap"), u("Fx", items=["Plate", "Claw"])]  # Plate is in the tank's build, Claw in none
    items, hand = mine(board, bench=[])
    ad, ap = (item_match(by_key(cands, k), items, sd) for k in ("blitz:ad", "blitz:ap"))
    assert [(a["item"], a["to_unit"], a["fit"]) for a in ad["assigned"]] == [("Plate", "Tk", ITEM_ROLE_SECOND), ("Claw", "Tk", ITEM_ROLE_SECOND)]
    assert ad["completed_sum"] == ap["completed_sum"] and ad["held_commit"] == 0 and ad["commit_sum"] == ad["matched_commit"] == 0
    scored = score_all(cands, holdings(None, board), board, [], sd, hand=hand)
    assert all(x["breakdown"]["items"]["weight"] == W_ITEMS for x in scored)  # two completed items, both tank: no early weight
    match = {"game_id": 1, "last_write": {"write": 4, "stage": "3-2"}, "me": {"health": 60, "board": board}, "players": []}
    gh = comps_state(match, None, sd, None, BLITZ, holdings(None, board), hand=hand)["gear_held"]
    assert any("坦克装" in m for m in gh["missing"])


def test_a_unit_moved_to_the_bench_keeps_its_items_for_one_write_and_a_sold_units_items_count_once():
    """The end-of-game write has no bench: a carry moved there takes its items out of the write."""
    sd = setdata()
    prev = [u("Ad", items=["IE", "DB"]), u("Tk", items=["Plate"])]
    now = [u("Tk", items=["Plate"])]
    benched = hand_context([], [], now, sd, stage="3-2", prev_board=prev)
    assert [(h["id"], h["where"], h["on"]) for h in benched["completed"]] == [("Plate", "board", "Tk"), ("IE", "last_seen", "Ad"),
                                                                             ("DB", "last_seen", "Ad")]
    sold = hand_context([], ["IE", "DB"], now, sd, stage="3-2", prev_board=prev)  # sold: its items are on the item bench
    assert [(h["id"], h["where"]) for h in sold["completed"]] == [("Plate", "board"), ("IE", "bench"), ("DB", "bench")]
    later = hand_context([], [], now, sd, stage="3-3", prev_board=now)  # still off the board a write later: gone
    assert [h["id"] for h in later["completed"]] == ["Plate"]
    merged = hand_context([], [], [u("Ad", 2, items=["IE", "DB"])], sd, prev_board=[u("Ad", items=["IE"]), u("Ad", items=["DB"]), u("Ad")])
    assert [(h["id"], h["where"]) for h in merged["completed"]] == [("IE", "board"), ("DB", "board")]  # three copies made a 2-star


def test_a_tank_first_in_carry_units_is_not_the_main_carry_and_an_unlock_only_holder_needs_the_unit():
    """古典乐 · 锤石 (Blitz carry_units starts with the tank 锤石): the damage carry 烬 took my damage items at the side
    share only. 纳什男爵 / 史密奇 (7-cost, unlock only) took items while nobody had them."""
    from cloudpeak.comps import item_carriers, main_carry

    sd = setdata()
    sd.champions.append(Champion(id="Baron", names={"zh_cn": "男爵"}, cost=7, traits=["T_X"], shop_unit=False, unlockable=True))
    blitz = {"comps": [bcomp("c", [bunit("Tk", ["Plate", "Bramble", "Claw"]), bunit("Ad", ["IE", "DB", "LW"]), bunit("Baron", ["Mix"]),
                                   bunit("Hx", ["Gun"]), bunit("Ix", ["Cap"]), bunit("Fx")], ["Tk", "Ad", "Baron", "Hx", "Ix"])]}
    c = candidates(None, blitz, sd)[0]
    assert main_carry(c) == "Ad" and c["carries"][0] == "Tk"
    holders = item_carriers(c, None, sd)
    assert [h["id"] for h in holders] == ["Ad", "Tk", "Baron", "Hx", "Ix"] and holders[2]["unlockable"]  # four besides the unlock-only one
    items, _ = mine([u("Fx", items=["Mix", "Cap"])], bench=[])
    none = item_match(c, items, sd, have=lambda uid: uid != "Baron")
    assert [a["to_unit"] for a in none["assigned"]] == ["Ix"] and [x["item"] for x in none["unused"]] == ["Mix"]
    got = item_match(c, items, sd, have=lambda uid: True)  # the unit is mine: it takes its build item
    assert [a["to_unit"] for a in got["assigned"]] == ["Baron"] and [x["item"] for x in got["unused"]] == ["Cap"]  # Ix is fifth again


def test_a_carry_benched_for_one_write_is_held_for_the_carry_term_as_its_items_are_for_the_items_term():
    """G4 3-7 of 2026-11-26: 德莱文 on the bench with three items lost 0.32 as "主C 不在手" while its items still counted."""
    sd = setdata()
    blitz = {"comps": [bcomp("ad", [bunit("Ad", ["IE", "DB", "LW"]), bunit("Tk", ["Plate"]), bunit("Fx")], ["Ad", "Tk"])]}
    c = candidates(None, blitz, sd)[0]
    prev = [u("Ad", items=["IE", "DB"]), u("Tk"), u("Fx")]
    now = [u("Tk"), u("Fx")]
    hand = hand_context([], [], now, sd, stage="4-5", prev_board=prev)
    assert hand["kept_units"] == ["Ad"]
    held = holdings({"units": {"Ad": {"copies": 1}}}, now)
    s = score_all([c], held, now, [], sd, hand=hand)[0]
    assert s["breakdown"]["carry"]["held"] is True and s["breakdown"]["carry"]["points"] == 0.0
    later = hand_context([], [], now, sd, stage="4-6", prev_board=now)  # a write later it is no longer counted
    assert later["kept_units"] == [] and score_all([c], held, now, [], sd, hand=later)[0]["breakdown"]["carry"]["points"] < 0


def test_the_missing_items_name_a_held_component_for_one_of_them_only():
    """One 暴风大剑 was named for both 夜之锋刃 and 斯特拉克的挑战护手, as if it made both."""
    sd = setdata()
    ad = by_key(candidates(None, BLITZ, sd), "blitz:ad")
    m = item_match(ad, mine([u("Fx")], bench=["Sword", "Bow"])[0], sd)
    assert [(x["item"], x["have"]) for x in m["missing"]] == [("IE", ["大剑", "弓"]), ("DB", [])]

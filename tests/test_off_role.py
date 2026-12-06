"""A build off its unit's usual role says why, and a comp clustered on a hero augment says what it is without it (Ray,
2026-11-30: "这是认真的吗，莉莉娅坦克带战士装吗；这种不带自己推荐装备的一定要额外说明" - K/DA · 莉莉娅 is MetaTFT's comp of
the players who took 我又蹦又唱, which makes her a damage carry; she usually wears tank items). ``compcard.build_role``,
``usual_build``, ``off_role_notes``, ``needs_hero_note``. Synthetic data (test_hand's set, its items tagged here)."""

from cloudpeak.comps import Lookup
from cloudpeak.compcard import build_role, needs_hero_note, off_role_notes, usual_build
from cloudpeak.models import Item

from test_hand import setdata

TANK, ATTACK, MAGIC = "Item.Equippable.Category.Tank", "Item.Equippable.Category.Attack", "Item.Equippable.Category.Magic"


def tagged():
    sd = setdata()
    sd.items += [Item(id=i, names={"zh_cn": n}, kind="completed", composition=["C_Belt", "C_Belt"], tags=[t])
                 for i, n, t in (("I_Plate", "石板", TANK), ("I_Mail", "狂徒", TANK), ("I_Visage", "振奋", TANK),
                                 ("I_Arch", "大天使", MAGIC), ("I_Thirst", "饮血", ATTACK), ("I_Titan", "泰坦", ATTACK))]
    return sd


BUNDLE = {"unit_items": {"units": {"D": {"games": 9000}},
                         "unit_items": {"D": {"I_Plate": {"games": 1100}, "I_Mail": {"games": 700}, "I_Visage": {"games": 500},
                                              "I_Thirst": {"games": 90}, "C_Belt": {"games": 5000}}}}}


def card(games=894):
    return {"source": "metatft", "carries": [{"id": "D", "name": "单位D", "items": [{"id": "I_Arch", "name": "大天使"}, {"id": "I_Thirst", "name": "饮血"},
                                                                                   {"id": "I_Titan", "name": "泰坦"}],
                                              "metatft_builds": [{"items": [], "games": games}]}]}


def comp(needs=("D_HeroAugment",)):
    return {"key": "metatft:1", "name": "阿尔法 · 单位D", "source": "metatft", "games": 4652, "needs_augments": list(needs),
            "units": [{"id": u} for u in ("A", "B", "C", "D")], "main_carry": "D"}


def test_a_build_is_tank_or_damage_by_most_of_its_items_and_the_usual_one_is_the_units_most_played():
    lk = Lookup(tagged())
    assert build_role(["I_Arch", "I_Thirst", "I_Titan"], lk) == "damage" and build_role(["I_Plate", "I_Mail", "I_Thirst"], lk) == "tank"
    assert build_role(["I_Plate", "I_Thirst"], lk) is None and build_role([], lk) is None
    u = usual_build("D", BUNDLE, lk)
    assert [i["name"] for i in u["items"]] == ["石板", "狂徒", "振奋"] and u["role"] == "tank" and u["games"] == 9000  # components left out
    assert usual_build("D", None, lk) is None


def test_a_hero_augments_damage_build_on_a_usual_tank_says_why_with_the_games():
    lk = Lookup(tagged())
    c = card()
    off_role_notes(c, comp(), BUNDLE, lk)
    o = c["carries"][0]["off_role"]
    assert o["text"] == "单位D这套带输出装：英雄海克斯「英雄D」让单位D变输出（MetaTFT 这套 894 场）；平时带石板/狂徒/振奋（坦克装，MetaTFT 最多的一件 1100 场）"
    # the same build on the comp's main carry without the augment: its part in the comp; too few games: nothing
    c = card()
    off_role_notes(c, comp(needs=()), BUNDLE, lk)
    assert c["carries"][0]["off_role"]["reason"] == "这套里单位D当主C"
    c = card(games=5)
    off_role_notes(c, comp(), BUNDLE, lk)
    assert "off_role" not in c["carries"][0]


def test_the_hero_augments_comp_says_what_the_hero_is_without_it_and_where_to_play_its_units():
    lk = Lookup(tagged())
    alike = {"key": "blitz:2", "name": "阿尔法 · 单位A", "source": "blitz", "tier": "B", "avg_place": 4.1, "games": 900, "needs_augments": [],
             "units": [{"id": u} for u in ("A", "B", "C", "E")]}
    n = needs_hero_note(card(), comp(), [comp(), alike], BUNDLE, lk, picks=[{"id": "AUG_Gold"}])
    assert n["held"] is False and n["alt"]["key"] == "blitz:2"
    assert n["text"] == "这套要单位D的英雄海克斯「英雄D」：拿了它单位D才变成输出主C、带大天使/饮血/泰坦"
    assert n["without"] == ("没有这张海克斯，单位D就是前排坦克，按石板/狂徒/振奋出；这套 4652 局都是拿了它的局，不拿它时这套的数据不能照搬，"
                            "同样的棋子按「阿尔法 · 单位A」玩（B 级，均名 4.10）")
    assert needs_hero_note(card(), comp(), [comp()], BUNDLE, lk, picks=[{"id": "D_HeroAugment"}])["held"] is True
    assert needs_hero_note(card(), comp(), [comp()], BUNDLE, lk)["held"] is None  # out of a game
    assert needs_hero_note(card(), comp(), [comp()], BUNDLE, lk)["without"].endswith("没有不靠它的同类阵容数据，建议换一套")
    assert needs_hero_note(card(), comp(needs=()), [], BUNDLE, lk) is None

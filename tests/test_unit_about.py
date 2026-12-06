"""A unit's role and ability, and a trait's text, on the comp card and the 弈子 page (Ray, 2026-11-30: "所有弈子的技能应该都
去搜出来，所有的羁绊也都搜出来"; the set data's Champion.role / ability_name / ability_desc and Trait.desc).
``compcard.role_label``, ``unit_about``, ``_traits``."""

from cloudpeak.comps import Lookup
from cloudpeak.compcard import _traits, role_label, unit_about

from test_hand import setdata


def test_the_clients_role_reads_as_words():
    assert role_label("DA_Role_MagicCaster") == "法系法师" and role_label("DA_Role_AttackTank_Manaless") == "物理坦克"
    assert role_label("DA_Role_HybridSpecialist_Ammo") == "混合特殊" and role_label(None) is None and role_label("x") is None


def test_a_unit_carries_its_role_and_ability_and_a_trait_its_text():
    sd = setdata()
    ch = sd.champions[0]
    ch.role, ch.ability_name, ch.ability_desc = "DA_Role_AttackMarksman", {"zh_cn": "连射"}, {"zh_cn": "造成100/150/225物理伤害。"}
    lk = Lookup(sd)
    assert unit_about(ch.id, lk) == {"role": "物理射手", "ability": {"name": "连射", "desc": "造成100/150/225物理伤害。"}}
    assert unit_about(sd.champions[1].id, lk) == {"role": None, "ability": None}
    sd.traits[0].desc = {"zh_cn": "阿尔法更强。\n(2)一点\n(4)更多"}
    rows = _traits(["A", "B", "C", "D"], None, Lookup(sd))
    assert next(t for t in rows if t["id"] == "T_Alpha")["desc"] == "阿尔法更强。\n(2)一点\n(4)更多"

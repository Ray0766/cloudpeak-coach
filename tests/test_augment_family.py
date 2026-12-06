"""One augment's versions across the rounds are one augment for the comp's list (Ray, 2026-11-30: "这个玩的天才玛尔扎哈，推荐
海克斯就有英勇福袋，这里还不优先选？根据定阵也得推荐对应海克斯" - 3-2 offered 英勇福袋+, the comp lists 英勇福袋++), and a
comp the player chose (locked or pinned) weighs its listed augments more than a letter step (``augments.augment_family``,
``listed_in``, ``CHOSEN_LIST_BONUS``)."""

from cloudpeak.augments import (BLITZ_LIST_BONUS, CHOSEN_LIST_BONUS, ScoreContext, augment_family, listed_in, score_augment)
from cloudpeak.models import Augment


def test_the_rounds_versions_of_an_augment_are_one_family():
    assert augment_family("DA_HeroicGrabBagPlus") == augment_family("DA_HeroicGrabBagPlusPlus") == "DA_HeroicGrabBag"
    assert augment_family("DA_CelestialBlessingIII") == augment_family("DA_CelestialBlessingI") == "DA_CelestialBlessing"
    assert augment_family("DA_JeweledLotus_I") == "DA_JeweledLotus" and augment_family("DA_TeamBuilding") == "DA_TeamBuilding"
    assert listed_in("DA_HeroicGrabBagPlus", ["DA_TeamBuilding", "DA_HeroicGrabBagPlusPlus"]) == "DA_HeroicGrabBagPlusPlus"
    assert listed_in("DA_TeamBuilding", ["DA_TeamBuilding"]) == "DA_TeamBuilding" and listed_in("DA_X", ["DA_Y"]) is None


def ctx(chosen):
    target = {"found": True, "source": "blitz", "traits": {}, "units": [], "blitz": {"augments": ["DA_HeroicGrabBagPlusPlus"]}, "academy": None}
    return ScoreContext(stage="3-2", sheets=None, board_traits=None, board_ids=None, target=target, chosen=chosen)


def test_a_listed_augments_other_version_counts_and_a_chosen_comp_weighs_it_more_than_a_letter_step():
    aug = Augment(id="DA_HeroicGrabBagPlus", names={"zh_cn": "英勇福袋+"})
    for chosen, value in ((False, BLITZ_LIST_BONUS), (True, CHOSEN_LIST_BONUS)):
        _, parts, _ = score_augment(aug, ctx(chosen))
        part = next(p for p in parts if p["key"] == "comp_list_blitz")
        assert part["value"] == value and part["listed"] == "DA_HeroicGrabBagPlusPlus" and "另一个版本" in part["note"]
    assert -0.15 > CHOSEN_LIST_BONUS > -0.30  # above an A (one step), below an S (two)

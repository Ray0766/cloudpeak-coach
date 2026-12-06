"""A comp named after a hero augment shows the augment's name, never its raw id (the lead session, 2026-12-06: the offer
page's top bar said 按「海之歌 · 迅击鼓手 · 雷克顿 · DA_Renekton19_HeroAugment」打分 - Blitz's ``name_ids`` of that comp end
in the hero augment, and the names were built from units and traits only). An id the set data has no name for is left
out of the name. ``SetData.name_part``, ``Lookup.name_part`` and the four builders: ``comps._blitz_name``,
``compcard._blitz_name``, ``augments.comp_title``, ``econ.display_name``. Synthetic set data."""

from cloudpeak import compcard, comps
from cloudpeak.augments import comp_title
from cloudpeak.comps import Lookup
from cloudpeak.econ import display_name
from cloudpeak.models import Augment, Champion, SetData, Trait

HERO, NAMELESS, UNKNOWN = "DA_Renekton19_HeroAugment", "DA_Nameless_HeroAugment", "DA_Gone19_HeroAugment"
IDS = ["DA_OceanSong19", "DA_Swiftstriker19", "DA_Renekton19", HERO]


def setdata() -> SetData:
    return SetData(set_key="19",
                   champions=[Champion(id="DA_Renekton19", names={"zh_cn": "雷克顿"}, cost=2, traits=["DA_OceanSong19"])],
                   traits=[Trait(id="DA_OceanSong19", names={"zh_cn": "海之歌"}), Trait(id="DA_Swiftstriker19", names={"zh_cn": "迅击鼓手"})],
                   augments=[Augment(id=HERO, names={"zh_cn": "救生员值班中", "en_us": "Lifeguard on Duty"}), Augment(id=NAMELESS)])


def test_a_comp_named_after_a_hero_augment_shows_its_name():
    sd = setdata()
    lk = Lookup(sd)
    comp = {"id": "c_x", "slug": "oceansong19-renekton19", "name_ids": IDS}
    want = "海之歌 · 迅击鼓手 · 雷克顿 · 救生员值班中"
    assert sd.name_part(HERO) == lk.name_part(HERO) == "救生员值班中"
    assert comps._blitz_name(comp, lk) == compcard._blitz_name(comp, lk) == comp_title(IDS, sd) == want
    assert display_name(IDS, sd) == want.replace(" · ", "·")


def test_an_id_with_no_name_is_left_out_never_shown_raw():
    sd = setdata()
    lk = Lookup(sd)
    for extra in (NAMELESS, UNKNOWN):  # in the set data without a name, or not in it at all
        ids = IDS[:3] + [extra]
        assert sd.name_part(extra) is None and lk.name_part(extra) is None
        names = [comps._blitz_name({"name_ids": ids}, lk), compcard._blitz_name({"name_ids": ids}, lk), comp_title(ids, sd), display_name(ids, sd)]
        assert all("DA_" not in n for n in names), names
        assert names[0] == names[1] == names[2] == "海之歌 · 迅击鼓手 · 雷克顿"
    # nothing named at all: the builders' own fallbacks, as before
    assert comps._blitz_name({"slug": "s", "name_ids": [UNKNOWN]}, lk) == "s" and comp_title([UNKNOWN], sd, "f") == "f" and display_name([UNKNOWN], sd) == ""

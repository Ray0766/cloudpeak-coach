"""Unit tests for the pure logic: name matching, offer detection, debouncing, state building."""

import numpy as np

from cloudpeak.detect import OfferTracker, find_offer, is_strong
from cloudpeak.matcher import AugmentMatcher, allowed_edits, normalize
from cloudpeak.models import (
    Augment,
    AugmentMatch,
    AugmentNote,
    Champion,
    Comp,
    CompUnit,
    Offer,
    OcrLine,
    SetData,
    Sheets,
)
from cloudpeak.ocr import crop_and_scale
from cloudpeak.state import build_state, comps_for_augment, sheets_payload

AUGS = [
    Augment(id="A_Pandora2", names={"zh_cn": "潘朵拉的装备 II", "en_us": "Pandora's Items II"}, tier="gold"),
    Augment(id="A_Pandora1", names={"zh_cn": "潘朵拉的装备 I", "en_us": "Pandora's Items I"}, tier="silver"),
    Augment(id="A_LevelUp", names={"zh_cn": "升级咯！", "en_us": "Level Up!"}, tier="prismatic"),
    Augment(id="A_Rock", names={"zh_cn": "摇滚恶魔之心", "en_us": "Rock Heart"}, tier="silver"),
    Augment(id="A_Rich", names={"zh_cn": "暴富", "en_us": "Rich Get Richer"}, tier="gold"),
    Augment(id="A_RichPlus", names={"zh_cn": "暴富+", "en_us": "Rich Get Richer+"}, tier="prismatic"),
    Augment(id="A_Encore", names={"zh_cn": "安可时间", "en_us": "Encore Time"}, tier="gold"),
]
W, H = 3840, 2160


def line(text, cx, cy, h=60, w=400, conf=0.99):
    return OcrLine(text=text, conf=conf, box=(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))


def matcher():
    return AugmentMatcher(AUGS, locales=("zh_cn", "en_us"))


# ---------------------------------------------------------------- normalize


def test_normalize_folds_width_case_punctuation_and_numerals():
    assert normalize("潘朵拉的装备 Ⅱ") == normalize("潘朵拉的装备II") == "潘朵拉的装备ii"
    assert normalize("Pandora's Items II") == "pandorasitemsii"
    assert normalize("Pandora's Items 11") == normalize("Pandora's Items ll") == "pandorasitemsii"
    assert normalize("升级咯！") == normalize("升级咯!") == "升级咯"
    assert normalize("暴富+") == "暴富+"
    assert normalize("  ") == ""


def test_allowed_edits_grows_with_length():
    assert allowed_edits(2) == 0
    assert allowed_edits(4) == 1
    assert allowed_edits(8) == 2
    assert allowed_edits(40) == 4


# ------------------------------------------------------------------ matcher


def test_exact_match_in_either_locale():
    m = matcher()
    assert m.match("升级咯！").ids == ["A_LevelUp"]
    assert m.match("level up!").ids == ["A_LevelUp"]
    assert m.match("升级咯！").exact


def test_one_wrong_glyph_still_matches_but_is_not_exact():
    hit = matcher().match("摇滚恶魔之芯")
    assert hit is not None and hit.ids == ["A_Rock"]
    assert not hit.exact and hit.distance == 1 and 80 <= hit.score < 100


def test_ocr_forms_and_the_client_spellings():
    assert normalize("疊弒搖黃強，一ニニ三！Ⅱ＋") == normalize("叠弑摇黄强,一二二三!II+")
    names = ["丶掷骰犭王人灬", "我看不到舞台", "一二二三", "暴击符文+"]
    m = AugmentMatcher([Augment(id=n, names={"zh_cn": n}) for n in names])
    for text, name in zip(["掷骰王人", "举高点，提伯斯！我看不到", "一ニニ三", "暴击符文＋"], names):
        assert m.match(text).ids == [name]
    assert m.match("暴击符文") is None and m.match("散装") is None


def test_only_a_long_unique_prefix_can_restore_a_cut_off_title():
    stem = "甲乙丙丁戊己庚辛"

    def entries(*ends):
        return AugmentMatcher([Augment(id=stem + e, names={"zh_cn": stem + e}) for e in ends])

    assert entries("第一乐章").match(stem).ids == [stem + "第一乐章"]
    assert entries("第一乐章", "第二乐章").match(stem) is None
    assert entries("第一乐章").match(stem[:4]) is None
    assert entries("+").match(stem) is None
    assert entries("", "+").match(stem).ids == [stem]


def test_short_names_need_an_exact_match():
    m = matcher()
    assert m.match("暴富").ids == ["A_Rich"]
    assert m.match("暴福") is None  # 2 characters: no edits allowed
    assert m.match("暴富+").ids == ["A_RichPlus"]


def test_tier_variants_stay_distinct():
    m = matcher()
    assert m.match("潘朵拉的装备 I").ids == ["A_Pandora1"]
    assert m.match("潘朵拉的装备 II").ids == ["A_Pandora2"]


def test_unrelated_text_does_not_match():
    m = matcher()
    assert m.match("2格内的敌人们会被施加30%护甲击碎。在战斗的最") is None
    assert m.match("购买经验值") is None
    assert m.match("4") is None
    assert m.match("") is None


# ------------------------------------------------------------------- detect


def test_three_names_on_a_row_make_an_offer_in_screen_order():
    lines = [
        line("升级咯！", 2900, 900),
        line("潘朵拉的装备 II", 1920, 905),
        line("安可时间", 940, 895),
        line("获得一个随机装备。", 1920, 1100, h=40),
    ]
    offer = find_offer(lines, matcher(), W, H)
    assert offer is not None
    assert offer.key == ("A_Encore", "A_Pandora2", "A_LevelUp")
    assert is_strong(offer)


def test_scattered_names_are_not_an_offer():
    lines = [line("升级咯！", 2900, 400), line("潘朵拉的装备 II", 1920, 1000), line("安可时间", 940, 1600)]
    assert find_offer(lines, matcher(), W, H) is None


def test_two_names_need_exact_matches():
    exact = [line("升级咯！", 2900, 900), line("安可时间", 940, 900)]
    assert find_offer(exact, matcher(), W, H) is not None
    fuzzy = [line("升级略！", 2900, 900), line("安可时间", 940, 900)]
    assert find_offer(fuzzy, matcher(), W, H) is None


def test_unknown_third_option_is_reported_unrecognised():
    lines = [
        line("升级咯！", 2900, 900),
        line("全新海克斯名字", 1920, 900),  # not in the static data yet
        line("安可时间", 940, 900),
        line("小字说明", 1920, 905, h=20),  # wrong glyph height: ignored
        line("散装", 3250, 900),  # a player notification on the same row
    ]
    offer = find_offer(lines, matcher(), W, H)
    assert offer is not None and len(offer.options) == 3
    assert [m.augment_id for m in offer.options] == ["A_Encore", "", "A_LevelUp"]
    assert offer.options[1].ocr_text == "全新海克斯名字"
    assert not is_strong(offer)


def test_same_name_twice_on_a_row_is_rejected():
    lines = [line("升级咯！", 2900, 900), line("升级咯！", 1920, 900), line("升级咯！", 940, 900)]
    assert find_offer(lines, matcher(), W, H) is None


# ------------------------------------------------------------------ tracker


def _offer(*ids, score=100.0):
    return Offer(options=[AugmentMatch(augment_id=i, score=score, ocr_text=i, box=(n * 900.0, 0, n * 900.0 + 400, 60)) for n, i in enumerate(ids)])


def test_strong_offer_opens_immediately_then_closes_after_release():
    t = OfferTracker(confirm_frames=2, release_s=2.5)
    ev = t.update(_offer("a", "b", "c"), 10.0)
    assert ev and ev["type"] == "offer_open" and ev["seq"] == 1
    assert t.update(_offer("a", "b", "c"), 11.0) is None
    assert t.update(None, 12.0) is None  # not yet released
    ev = t.update(None, 13.6)
    assert ev and ev["type"] == "offer_close"
    assert t.active is None and t.last_closed is not None


def test_weak_offer_needs_two_frames():
    t = OfferTracker(confirm_frames=2, release_s=2.5)
    weak = _offer("a", "b", "c", score=80.0)
    assert t.update(weak, 1.0) is None
    ev = t.update(weak, 2.0)
    assert ev and ev["type"] == "offer_open"


def test_subset_is_the_same_offer_and_reroll_is_a_change():
    t = OfferTracker(confirm_frames=2, release_s=2.5)
    t.update(_offer("a", "b", "c"), 1.0)
    assert t.update(_offer("a", "c"), 2.0) is None  # one name hidden by a tooltip
    assert t.active.key == ("a", "b", "c")
    ev = t.update(_offer("a", "b", "d"), 3.0)  # reroll of the third card
    assert ev and ev["type"] == "offer_change" and ev["seq"] == 2
    assert t.active.key == ("a", "b", "d")


def test_none_frames_reset_pending():
    t = OfferTracker(confirm_frames=2, release_s=2.5)
    weak = _offer("a", "b", "c", score=80.0)
    assert t.update(weak, 1.0) is None
    assert t.update(None, 2.0) is None
    assert t.update(weak, 3.0) is None  # counting starts again
    assert t.update(weak, 4.0)["type"] == "offer_open"


# ---------------------------------------------------------------------- ocr


def test_crop_and_scale_maps_back_to_frame_coordinates():
    frame = np.zeros((2160, 3840, 3), dtype=np.uint8)
    crop, scale, x0, y0 = crop_and_scale(frame, (0.14, 0.22, 0.86, 0.78), 1080)
    assert scale == 0.5
    assert (x0, y0) == (538, 475)
    assert crop.shape[0] == round((round(0.78 * 2160) - 475) * 0.5)
    small = np.zeros((720, 1280, 3), dtype=np.uint8)
    crop, scale, x0, y0 = crop_and_scale(small, (0, 0, 1, 1), 1080)
    assert scale == 1.0 and crop.shape[:2] == (720, 1280)


# -------------------------------------------------------------------- state


def _setdata():
    return SetData(
        set_key="19",
        set_name="Test",
        patch="19.1",
        channel="pbe",
        augments=AUGS,
        champions=[Champion(id="C_Ahri", names={"zh_cn": "阿狸", "en_us": "Ahri"}, cost=4)],
    )


def _sheets():
    return Sheets(
        set_key="19",
        meta={"updated": "2026-11-21", "status": "preliminary"},
        augment_notes={"A_LevelUp": AugmentNote(rating="S", summary="早升人口", comps=["kda"])},
        comps=[
            Comp(id="kda", name="KDA 阿狸", tier="S", units=[CompUnit(id="C_Ahri", role="carry")], augments=["A_Encore"]),
            Comp(id="rock", name="摇滚", tier="A", augments=["A_Rock"]),
        ],
    )


def test_comps_for_augment_uses_note_and_comp_lists():
    sheets = _sheets()
    assert [c.id for c in comps_for_augment("A_LevelUp", sheets)] == ["kda"]
    assert [c.id for c in comps_for_augment("A_Encore", sheets)] == ["kda"]
    assert comps_for_augment("A_Rich", sheets) == []


def test_build_state_keeps_screen_order_and_marks_plan():
    offer = _offer("A_Rock", "A_LevelUp", "")
    state = build_state(
        ts=1.0,
        capture={"window": True},
        active=offer,
        active_seq=3,
        active_since=0.5,
        last_closed=None,
        last_closed_at=None,
        setdata=_setdata(),
        sheets=_sheets(),
        plan=["kda"],
        locales=("zh_cn", "en_us"),
    )
    cards = state["offer"]["options"]
    assert [c["id"] for c in cards] == ["A_Rock", "A_LevelUp", ""]  # never re-ordered by rating
    assert cards[0]["name"] == "摇滚恶魔之心" and cards[0]["name_alt"] == "Rock Heart"
    assert all("in_plan" not in c for c in cards)  # the pinned plan never marks an offered option
    assert cards[1]["comps"] == [{"id": "kda", "name": "KDA 阿狸", "tier": "S"}]
    assert cards[1]["note"]["rating"] == "S"
    assert cards[2]["recognized"] is False
    assert state["set"]["sheets_status"] == "preliminary" and state["plan"] == ["kda"]


def test_sheets_payload_resolves_names():
    payload = sheets_payload(_setdata(), _sheets(), ("zh_cn", "en_us"))
    kda = payload["comps"][0]
    assert kda["units"][0]["name"] == "阿狸" and kda["units"][0]["cost"] == 4
    assert kda["augments"][0] == {"id": "A_Encore", "name": "安可时间", "tier": "gold"}
    assert len(payload["augments"]) == len(AUGS)

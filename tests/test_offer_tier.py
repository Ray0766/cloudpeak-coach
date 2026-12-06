"""The cards of one augment selection share a tier: the tier from the glyphs' colours, and a name read with the
wrong roman numeral held to it (2026-11-30, 4-2: "星界赐福 II" read as "星界赐福ⅡI", shown as the prismatic III)."""

import numpy as np

from cloudpeak.detect import OfferTracker, find_offer, offer_tier, settle_tier
from cloudpeak.live import analyze_image
from cloudpeak.matcher import AugmentMatcher, family_key
from cloudpeak.models import Augment, AugmentMatch, Offer, OcrLine
from cloudpeak.vision import offer_card_tier

AUGS = [
    Augment(id="B1", names={"zh_cn": "星界赐福", "en_us": "Celestial Blessing"}, tier="silver"),
    Augment(id="B2", names={"zh_cn": "星界赐福 II", "en_us": "Celestial Blessing II"}, tier="gold"),
    Augment(id="B3", names={"zh_cn": "星界赐福 III", "en_us": "Celestial Blessing III"}, tier="prismatic"),
    Augment(id="Forge", names={"zh_cn": "便携锻炉", "en_us": "Portable Forge"}, tier="gold"),
    Augment(id="Guns", names={"zh_cn": "悬枪济世", "en_us": "Armed and Generous"}, tier="gold"),
    Augment(id="Tons1", names={"zh_cn": "成吨的属性", "en_us": "Tons of Stats!"}, tier="gold"),
    Augment(id="Tons2", names={"zh_cn": "成吨的属性！", "en_us": "TONS of Stats!"}, tier="prismatic"),
    Augment(id="Core", names={"zh_cn": "贸易中心", "en_us": "Commerce Core"}, tier="prismatic"),
    Augment(id="Royal", names={"zh_cn": "版税", "en_us": "Royalties"}, tier="prismatic"),
    Augment(id="Rich", names={"zh_cn": "暴富", "en_us": "Rich"}, tier="silver"),
    Augment(id="RichPlus", names={"zh_cn": "暴富+", "en_us": "Rich+"}, tier="silver"),
]
W, H = 1920, 1080
X = (531, 961, 1391)  # name centres of the three cards at 1080p


def matcher():
    return AugmentMatcher(AUGS, locales=("zh_cn", "en_us"))


def line(text, cx, top=530, w=110, h=31):
    return OcrLine(text=text, conf=0.99, box=(cx - w / 2, top, cx + w / 2, top + h))


def row(*texts):
    return [line(t, x) for t, x in zip(texts, X)]


# ------------------------------------------------------------------ matcher families


def test_family_is_the_name_without_its_numeral():
    m = matcher()
    assert family_key("星界赐福ⅡI") == family_key("星界赐福 II") == family_key("星界赐福") == "星界赐福"
    assert family_key("暴富+") != family_key("暴富")  # the "+" is read reliably: another family
    assert m.family("B2") == ["B1", "B2", "B3"]
    assert m.family("Tons1") == ["Tons1", "Tons2"]  # "！" is dropped: one name
    assert m.family("Rich") == ["Rich"] and m.family("Forge") == ["Forge"]
    assert m.tier("B3") == "prismatic" and m.tier("nope") is None


def test_the_misread_numeral_is_an_exact_other_name():
    # what the live loop did: Ⅱ folds to "ii", the extra I makes "iii", an exact III
    hit = matcher().match("星界赐福ⅡI")
    assert hit.ids == ["B3"] and hit.exact


# ------------------------------------------------------------------ settle_tier


def test_gold_glyphs_turn_a_misread_iii_into_ii():
    m = matcher()
    offer = find_offer(row("便携锻炉", "悬枪济世", "星界赐福ⅡI"), m, W, H)
    assert offer.key == ("Forge", "Guns", "B3")
    settle_tier(offer, ["gold", "gold", "gold"], m)
    assert offer.key == ("Forge", "Guns", "B2")
    assert (offer.tier, offer.tier_source) == ("gold", "screen")
    card = offer.options[2]
    assert card.ocr_text == "星界赐福ⅡI" and card.score < 95 and "B3" in card.alternatives  # one edit off the name chosen


def test_without_colours_the_names_of_one_tier_decide():
    m = matcher()
    offer = find_offer(row("便携锻炉", "悬枪济世", "星界赐福ⅡI"), m, W, H)
    settle_tier(offer, [None, None, None], m)
    assert offer.key == ("Forge", "Guns", "B2")
    assert (offer.tier, offer.tier_source) == ("gold", "names")


def test_a_true_iii_stays_on_a_prismatic_selection():
    m = matcher()
    offer = find_offer(row("星界赐福Ⅲ", "贸易中心", "版税"), m, W, H)
    settle_tier(offer, ["prismatic", "prismatic", None], m)
    assert offer.key == ("B3", "Core", "Royal") and offer.options[0].score == 100.0


def test_the_exclamation_mark_is_told_by_the_tier():
    m = matcher()
    offer = find_offer(row("贸易中心", "成吨的属性！", "版税"), m, W, H)
    assert offer.options[1].augment_id == "Tons1"  # both names normalize alike: the first one won
    settle_tier(offer, ["prismatic", "prismatic", "prismatic"], m)
    assert offer.key == ("Core", "Tons2", "Royal") and offer.options[1].score == 100.0


def test_garbled_numerals_outside_edit_budget_need_a_unique_stem_and_colour():
    for stem, raw in [("星界赐福", "星界赐福ⅢⅢ"), ("纵深", "纵深ⅢII"), ("奇异二重奏", "奇异二重奏ⅢⅢ")]:
        m = AugmentMatcher(AUGS + [Augment(id=stem + "3", names={"zh_cn": stem + " III"}, tier="prismatic")]
                           if stem != "星界赐福" else AUGS)
        expected = "B3" if stem == "星界赐福" else stem + "3"
        offer = find_offer(row("贸易中心", raw, "版税"), m, W, H)
        assert offer.key == ("Core", "", "Royal")
        settle_tier(offer, [None] * 3, m)
        assert offer.key[1] == ""
        settle_tier(offer, ["prismatic"] * 3, m)
        assert offer.key[1] == expected
        assert m.numeral_at_tier("错" + raw, "prismatic") is None
    assert matcher().numeral_at_tier("便携锻炉ⅢⅢ", "gold") is None


def test_colours_outvote_one_odd_card_and_split_colours_decide_nothing():
    m = matcher()
    offer = Offer(options=[AugmentMatch("Forge", 100.0, "便携锻炉", (0, 0, 1, 1)), AugmentMatch("Guns", 100.0, "悬枪济世", (0, 0, 1, 1)),
                           AugmentMatch("B3", 100.0, "星界赐福ⅡI", (0, 0, 1, 1))])
    assert offer_tier(offer, ["gold", "gold", "prismatic"], m) == ("gold", "screen")
    assert offer_tier(offer, ["gold", "prismatic", None], m) == ("gold", "names")  # no colour majority: the names
    lone = Offer(options=[AugmentMatch("B3", 100.0, "星界赐福ⅡI", (0, 0, 1, 1)), AugmentMatch("", 0.0, "新海克斯", (0, 0, 1, 1))])
    assert offer_tier(lone, [None, None], m) == (None, None)  # a family of several tiers does not vote
    settle_tier(lone, [None, None], m)
    assert lone.key == ("B3", "") and lone.tier is None


# ------------------------------------------------------------------ glyph colours


def _card(bgr):
    """A 1080p frame: dark card background, a glyph of colour(s) ``bgr`` above a name centred at x 961."""
    img = np.full((H, W, 3), (60, 20, 30), np.uint8)  # dark violet, like the card
    cols = bgr if isinstance(bgr, list) else [bgr]
    for n, c in enumerate(cols):
        img[370 + n * 20:370 + (n + 1) * 20, 921:1001] = c
    return img, (906.0, 530.0, 1016.0, 561.0)


def test_glyph_colours_give_the_tier():
    gold = (30, 190, 245)  # saturated yellow
    silver = (235, 215, 200)  # blue-grey, unsaturated
    pink, cyan, white = (235, 140, 240), (245, 235, 150), (250, 250, 250)
    assert offer_card_tier(*_card(gold))["tier"] == "gold"
    assert offer_card_tier(*_card(silver))["tier"] == "silver"
    assert offer_card_tier(*_card([pink, white, cyan, white]))["tier"] == "prismatic"
    faded = offer_card_tier(*_card((15, 95, 120)))  # a glyph still fading in: nothing bright
    assert faded["tier"] is None and faded["bright"] == 0


def test_glyph_box_scales_with_the_frame():
    img, box = _card((30, 190, 245))
    import cv2

    big = cv2.resize(img, (W * 2, H * 2), interpolation=cv2.INTER_NEAREST)
    res = offer_card_tier(big, tuple(v * 2 for v in box))
    assert res["tier"] == "gold" and abs(res["bright"] - offer_card_tier(img, box)["bright"]) <= 1


class _Ocr:
    def __init__(self, lines):
        self.lines = lines

    def read(self, image, roi, target_height):
        return self.lines


def test_analyze_image_holds_the_cards_to_their_glyphs_tier():
    img = np.full((H, W, 3), (60, 20, 30), np.uint8)
    for x in X:
        img[370:470, x - 40:x + 40] = (30, 190, 245)
    cfg = {"ocr": {"roi": [0.14, 0.22, 0.86, 0.78], "target_height": 1080},
           "detect": {"min_options": 2, "row_tolerance": 0.035, "min_spacing": 0.08}}
    _, offer = analyze_image(img, _Ocr(row("便携锻炉", "悬枪济世", "星界赐福ⅡI")), matcher(), cfg)
    assert offer.key == ("Forge", "Guns", "B2") and (offer.tier, offer.tier_source) == ("gold", "screen")


# ------------------------------------------------------------------ tracker


def test_a_numeral_read_two_ways_is_not_a_reroll():
    m = matcher()
    t = OfferTracker()
    ii = find_offer(row("便携锻炉", "悬枪济世", "星界赐福Ⅱ"), m, W, H)
    iii = find_offer(row("便携锻炉", "悬枪济世", "星界赐福ⅡI"), m, W, H)  # not settled: the reading as it was
    t.update(ii, 1.0)
    for n in range(8):  # 2026-11-30: II and III alternated eight times on one card, eight "rerolls" were counted
        t.update(iii if n % 2 == 0 else ii, 2.0 + n)
    assert [s.rerolls for s in t.slots.slots] == [0, 0, 0]
    other = find_offer(row("便携锻炉", "悬枪济世", "暴富"), m, W, H)
    t.update(other, 20.0)
    t.update(other, 20.5)
    assert [s.rerolls for s in t.slots.slots] == [0, 0, 1]  # another name in the slot still is one

"""The player level is read by where it is and what it must be: any label (or none) in the level badge, checked
against the shop odds bar and the XP bar, and taken from those two when the badge gives nothing."""

from __future__ import annotations

import pytest

from cloudpeak.econ import level_candidates, level_conflict, level_from_hud, resolve_level
from cloudpeak.matcher import AugmentMatcher
from cloudpeak.models import Champion, OcrLine
from cloudpeak.perceive import LEVEL_MAX, parse_hud, parse_level, split_badge_xp

W, H = 1920, 1080
ODDS = {5: "45%33%20%2%0%", 6: "30%40%25%5%0%", 7: "16%30%43%10%1%", 8: "15%20%32%30%3%"}
XP_NEED = {5: 20, 6: 36, 7: 60, 8: 68}


def at(text, x0, y0, x1, y1):
    return OcrLine(text=text, conf=0.99, box=(x0 * W, y0 * H, x1 * W, y1 * H))


def badge(text, x1=0.213):
    """A line where the level badge is: left edge 0.177, as on every real read (x1 0.213 for "Lvl.7")."""
    return at(text, 0.177, 0.814, x1, 0.843)


def bars(level, xp=True, odds=True):
    out = []
    if xp:
        out.append(at(f"16/{XP_NEED[level]}", 0.244, 0.817, 0.266, 0.840))
    if odds:
        out.append(at(ODDS[level], 0.286, 0.819, 0.435, 0.839))
    return out


def hud(bottom):
    return parse_hud([], bottom, [], W, H, AugmentMatcher([Champion(id="C_Zoe", names={"zh_cn": "佐伊"})], min_len=1))


LABELS = ["Lvl.7", "Lvl. 7", "等级 7", "等级7", "等级：7", "Lv.7", "Lv7", "7级", "7 级", "7", "Level 7", "Niveau 7",
          "Уровень 7", "レベル7", "Seviye 7", "LvI.7", "Lv1.7", "Lv17", "LVL.7", "７"]


@pytest.mark.parametrize("text", LABELS)
def test_any_label_in_the_badge_gives_the_level(text):
    # alone, with nothing to check it against: taken, and marked when it has no known level word either
    alone = hud([badge(text)])
    assert (alone.level, alone.level_source) == (7, "badge" if parse_level(text)[1] else "badge?"), text
    assert alone.level_text == text  # what the client writes there goes to the timeline with every decision point
    # and with the two bars saying the same
    checked = hud([badge(text)] + bars(7))
    assert (checked.level, checked.level_source, checked.xp) == (7, "badge", [16, 60]), text


def test_the_label_is_known_or_not():
    assert parse_level("Lvl.7") == (7, True) and parse_level("等级 7") == (7, True) and parse_level("7级") == (7, True)
    assert parse_level("7") == (7, False) and parse_level("Niveau 7") == (7, False)
    assert parse_level("Lv10") == (10, True) and parse_level("Lvl.10") == (10, True) and parse_level("Lvl.1O") == (10, True)
    assert parse_level("Lvl.1") == (1, True) and parse_level("Lv1.1") == (1, True) and parse_level("Lv.1") == (1, True)
    # "Lvl." whose l was read as 1 and whose number was not read at all is the label, not level 1
    for text in ("Lv1.", "Lv1", "LV1:", "Lvl", "LvI."):
        assert parse_level(text) == (None, True), text
    assert parse_level(f"等级 {LEVEL_MAX}") == (LEVEL_MAX, True)


@pytest.mark.parametrize("text", ["", "Lvl.", "等级", "Lvl.0", f"Lvl.{LEVEL_MAX + 1}", "Lvl.123", "+5%", "5%", "3 7", "2-1",
                                  "获得4经验值。升级可提升你的小队规模", "(13★) WATCH ME", "16/60"])
def test_text_that_is_no_level(text):
    assert parse_level(text)[0] is None, text


@pytest.mark.parametrize("text, level, xp", [
    ("Lvl.7 16/60", 7, [16, 60]), ("Lvl.716/60", 7, [16, 60]),  # with and without the space between them
    ("等级 5 0/20", 5, [0, 20]), ("等级50/20", 5, [0, 20]), ("3级 2/6", 3, [2, 6]), ("Lvl.10/2", 1, [0, 2]),
])
def test_the_xp_joined_to_the_badge_is_read_as_the_xp(text, level, xp):
    s = hud([badge(text, x1=0.266)])
    assert (s.level, s.level_source, s.xp) == (level, "badge", xp)
    assert split_badge_xp("Lvl.7") == ("Lvl.7", None) and split_badge_xp("16/60") == ("", [16, 60])


def test_without_the_badge_the_two_bars_give_the_level():
    for bottom, expect in (
        (bars(7), (7, "odds+xp")),
        (bars(7, xp=False), (7, "odds")),
        (bars(7, odds=False), (7, "xp")),
        (bars(8, odds=False), (None, None)),  # 8 and 9 need the same XP
        ([badge("???")] + bars(6), (6, "odds+xp")),  # a badge nobody can read
        ([at("Lvl.7", 0.60, 0.814, 0.64, 0.843)] + bars(6), (6, "odds+xp")),  # a level written somewhere else is not the badge
    ):
        s = hud(bottom)
        assert (s.level, s.level_source) == expect
    assert hud([]).level is None and hud([]).level_source is None
    # the text in the badge's place is kept also when no level came of it; nothing there, nothing kept
    assert hud([badge("???")] + bars(6)).level_text == "???" and hud(bars(6)).level_text is None


def test_the_bars_judge_a_number_that_has_no_known_label():
    # the game writes "Lvl. 7" and one bar says otherwise: the badge stays (a table of ours may be out of date)
    assert resolve_level(7, True, [30, 40, 25, 5, 0], None) == (7, "badge")
    assert resolve_level(7, True, None, [16, 36]) == (7, "badge")
    assert resolve_level(7, True, [30, 40, 25, 5, 0], [16, 60]) == (7, "badge")  # the bars against each other
    assert resolve_level(7, True, [30, 40, 25, 5, 0], [2, 68]) == (7, "badge")  # ... and telling no one level
    # each of the two bars excludes it and they are on one other level: two readings against one, the badge was misread
    assert resolve_level(7, True, [30, 40, 25, 5, 0], [16, 36]) == (6, "odds+xp")
    # a real frame (2026-11-21, 6-3): two levels bought at once, the badge at 9 and the XP bar at 2/68 already,
    # the odds bar still on level 8's row. 68 is the need of 8 and of 9: the XP bar does not exclude the badge,
    # so it is one bar against it, and the badge stays (the disagreement is kept)
    assert resolve_level(9, True, [15, 20, 32, 30, 3], [2, 68]) == (9, "badge")
    assert level_conflict(9, [15, 20, 32, 30, 3], [2, 68]) == {"badge": 9, "odds": [8], "xp": [8, 9]}
    assert resolve_level(9, False, [15, 20, 32, 30, 3], [2, 68]) == (8, "odds+xp")  # a bare 9 there: the bars decide
    # a bare number, or an unknown word: the bars decide when they exclude it
    assert resolve_level(7, False, [30, 40, 25, 5, 0], [16, 36]) == (6, "odds+xp")
    assert resolve_level(7, False, [30, 40, 25, 5, 0], None) == (6, "odds")
    assert resolve_level(7, False, None, [2, 68]) == (None, None)  # not 7, and 8 or 9: no level
    assert resolve_level(8, False, None, [2, 68]) == (8, "badge")  # one of the levels the XP bar allows
    # the bars contradict each other: neither is a judge
    assert resolve_level(7, False, [30, 40, 25, 5, 0], [16, 60]) == (7, "badge")
    # a bar that is in no table says nothing (a new set may change the odds or the XP): the bare number is
    # taken, marked as one nothing checked; one bar that allows it is a check
    assert resolve_level(7, False, [40, 30, 20, 9, 1], [16, 61]) == (7, "badge?") and resolve_level(7, False, None, None) == (7, "badge?")
    assert resolve_level(7, False, None, [16, 60]) == (7, "badge") and resolve_level(7, True, None, None) == (7, "badge")
    s = hud([badge("5秒")] + bars(7))  # a tooltip's "5 s" over the badge, the bars in view
    assert (s.level, s.level_source) == (7, "odds+xp")


def test_a_misread_badge_gives_way_to_two_bars_that_agree_and_the_read_says_so():
    # what real OCR returned for real badges whose digit was painted over, with the bars of the frame
    for text, level, xp, odds, truth in (
        ("Lvl.9", 2, "0/2", "100%0%0%0%0%", 2),  # half the digit covered at level 2
        ("Lvl.2", 3, "4/6", "75%25%0%0%0%", 3),
        ("Lvl.2", 4, "2/10", "55%30%15%0%0%", 4),
        ("Lv1.", 5, "4/20", "45%33%20%2%0%", 5),  # the whole digit covered: the l read as 1
    ):
        s = hud([badge(text), at(xp, 0.244, 0.817, 0.266, 0.840), at(odds, 0.286, 0.819, 0.435, 0.839)])
        assert (s.level, s.level_source, s.level_text) == (truth, "odds+xp", text), text
    # the read keeps what stood against what: for the timeline's decision points and the self-check
    s = hud([badge("Lvl.9"), at("0/2", 0.244, 0.817, 0.266, 0.840), at("100%0%0%0%0%", 0.286, 0.819, 0.435, 0.839)])
    assert s.level_conflict == {"badge": 9, "odds": [1, 2], "xp": [2]} and s.to_dict()["level_conflict"] == s.level_conflict
    # one bar against a labelled badge: the badge stays, the disagreement is kept all the same
    s = hud([badge("Lvl.7")] + bars(6, xp=False))
    assert (s.level, s.level_source, s.level_conflict) == (7, "badge", {"badge": 7, "odds": [6]})
    # nothing against it: no conflict (the bars agree, or none of them is read or in a table)
    assert hud([badge("Lvl.7")] + bars(7)).level_conflict is None and hud([badge("Lvl.7")]).level_conflict is None
    assert hud(bars(7)).level_conflict is None and hud([badge("Lv1.")] + bars(5)).level_conflict is None
    assert level_conflict(7, [40, 30, 20, 9, 1], [16, 61]) is None and level_conflict(None, [30, 40, 25, 5, 0], None) is None
    assert level_conflict(8, None, [2, 68]) is None and level_conflict(7, None, [2, 68]) == {"badge": 7, "xp": [8, 9]}


def test_a_badge_the_band_read_missed_is_read_again_alone(monkeypatch):
    # real OCR on a real frame whose badge was repainted as a bare "7": the band read returned no line for it
    # (a lone digit, as with the streak), the badge's own box upscaled did
    import numpy as np

    from cloudpeak.perceive import BOTTOM_ROI, LEVEL_ROI, HudReader

    class Ocr:
        def __init__(self, alone):
            self.alone, self.crops = alone, []

        def read(self, image, roi, target_height):
            h, w = image.shape[:2]
            if tuple(roi) == BOTTOM_ROI:
                return [OcrLine(text=t, conf=0.99, box=(x0 * w, y0 * h, x1 * w, y1 * h)) for t, x0, y0, x1, y1 in (
                    ("16/60", 0.244, 0.817, 0.266, 0.840), ("30", 0.526, 0.819, 0.549, 0.844))]
            if tuple(roi) == (0.0, 0.0, 1.0, 1.0):  # an upscaled crop: here the badge's
                self.crops.append((w, h))
                return [OcrLine(text=self.alone, conf=0.99, box=(0.15 * w, 0.2 * h, 0.3 * w, 0.8 * h))] if self.alone else []
            return []

    monkeypatch.setattr(HudReader, "coin_score", lambda self, image: 0.97)
    frame = np.zeros((1080, 1920, 3), np.uint8)
    ocr = Ocr("7")
    s = HudReader(ocr, []).read(frame)
    assert (s.level, s.level_source, s.level_text, s.gold, s.xp) == (7, "badge", "7", 30, [16, 60])
    assert ocr.crops == [(round((LEVEL_ROI[2] - LEVEL_ROI[0]) * 1920) * 3, int((LEVEL_ROI[3] - LEVEL_ROI[1]) * 1080) * 3)] or len(ocr.crops) == 1
    # nothing there either: the XP bar alone gives the level
    s = HudReader(Ocr(""), []).read(frame)
    assert (s.level, s.level_source, s.level_text) == (7, "xp", None)
    # a 4K frame: the same box, the crop scaled as a 1080p one
    s = HudReader(Ocr("等级 7"), []).read(np.zeros((2160, 3840, 3), np.uint8))
    assert (s.level, s.level_source, s.level_text) == (7, "badge", "等级 7")
    # the bar is not up (a carousel): the badge is not looked for
    class Empty(Ocr):
        def read(self, image, roi, target_height):
            return super().read(image, roi, target_height) if tuple(roi) == (0.0, 0.0, 1.0, 1.0) else []

    monkeypatch.setattr(HudReader, "coin_score", lambda self, image: 0.2)
    ocr = Empty("7")
    assert HudReader(ocr, []).read(frame).level is None and ocr.crops == []


def test_what_the_bars_allow():
    assert level_candidates([16, 30, 43, 10, 1], [16, 60]) == {"odds": {7}, "xp": {7}}
    assert level_candidates([100, 0, 0, 0, 0], [0, 2]) == {"odds": {1, 2}, "xp": {2}}
    assert level_from_hud([100, 0, 0, 0, 0], [0, 2]) == 2  # together they tell one level
    assert level_candidates(None, [10, 68]) == {"xp": {8, 9}}
    assert level_candidates([40, 30, 20, 9, 1], [70, 68]) == {}  # no such row; more XP than the level needs
    assert level_candidates("x", ["a", 2]) == {}

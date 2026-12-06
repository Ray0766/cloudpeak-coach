"""The local HP when the band read returns the other players' HP and not the local one: a lone digit is often
missed there (one recorded game of 2026-11-26 showed 18 HP from 4-7 on while it was 7), so the list row it must be in is read
again alone, and the number is taken when it is in order with its neighbours."""

from __future__ import annotations

import numpy as np

from cloudpeak.models import OcrLine
from cloudpeak.perceive import HP_ROW_PITCH, HP_ROW_Y0, RIGHT_ROI, HudReader, hp_fits_row, list_hp, own_hp_rows

W, H = 1920, 1080


def other(hp, row):
    y = HP_ROW_Y0 + row * HP_ROW_PITCH
    return OcrLine(text=str(hp), conf=0.99, box=(0.954 * W, y * H, 0.966 * W, (y + 0.016) * H))


def own(hp, row):
    y = HP_ROW_Y0 + row * HP_ROW_PITCH - 0.001
    return OcrLine(text=str(hp), conf=0.99, box=(0.932 * W, y * H, 0.951 * W, (y + 0.027) * H))


class ListOcr:
    """The band read returns ``band``; each row read again alone returns the next entry of ``alone`` (a text
    drawn as the local entry, or None for nothing)."""

    def __init__(self, band, alone=()):
        self.band, self.alone, self.crops = band, list(alone), 0

    def read(self, image, roi, target_height):
        if tuple(roi) == RIGHT_ROI:
            return self.band
        if tuple(roi) == (0.0, 0.0, 1.0, 1.0):
            h, w = image.shape[:2]
            self.crops += 1
            text = self.alone.pop(0) if self.alone else None
            # a lone digit as the real read returns it: 0.021 of the frame tall, at x 0.936-0.947
            return [OcrLine(text=text, conf=0.99, box=(0.56 * w, 0.3 * h, 0.78 * w, 0.7 * h))] if text else []
        return []


def read(band, alone=(), size=(H, W)):
    ocr = ListOcr(band, alone)
    state = HudReader(ocr, []).read(np.zeros((*size, 3), np.uint8))
    return state, ocr


def test_the_rows_the_local_hp_can_be_in():
    others, mine = list_hp([other(74, 0), other(64, 1), other(46, 2), other(33, 3), other(13, 4)], W, H)
    assert [hp for _, hp in others] == [74, 64, 46, 33, 13] and mine == []
    assert [k for k, _ in own_hp_rows(others)] == [5]  # the row under the lowest one read
    box = own_hp_rows(others)[0][1]
    assert box[0] == 0.91 and box[2] == 0.957 and box[1] < HP_ROW_Y0 + 5 * HP_ROW_PITCH < box[3]
    gap, _ = list_hp([other(95, 0), other(79, 1), other(40, 3), other(21, 4)], W, H)
    assert [k for k, _ in own_hp_rows(gap)] == [2, 5]
    assert own_hp_rows(others[:2]) == []  # fewer than three others read: the list is not trusted (as before)
    sparse, _ = list_hp([other(95, 1), other(40, 4), other(21, 6)], W, H)
    assert own_hp_rows(sparse) == []  # too many rows unread to tell
    assert hp_fits_row(7, 5, others) and not hp_fits_row(80, 5, others)  # sorted by HP: no more than the row above
    assert hp_fits_row(50, 2, gap) and not hp_fits_row(30, 2, gap) and not hp_fits_row(90, 2, gap)


def test_a_one_digit_hp_the_band_read_missed_is_read_from_its_row():
    band = [other(74, 0), other(64, 1), other(46, 2), other(33, 3), other(13, 4)]
    state, ocr = read(band, alone=["7"])
    assert state.hp == 7 and state.others_hp == [74, 64, 46, 33, 13] and ocr.crops == 1
    # on a 4K frame the same rows
    big = [OcrLine(text=l.text, conf=l.conf, box=tuple(v * 2 for v in l.box)) for l in band]
    assert read(big, alone=["7"], size=(2160, 3840))[0].hp == 7
    # nothing in the row (the entry is under a tooltip): no HP, as before
    state, _ = read(band, alone=[None])
    assert state.hp is None and state.others_hp is None
    # a number that cannot be there (more than the player above it): not taken
    assert read(band, alone=["80"])[0].hp is None
    # two rows could hold it and both give a number in order: unclear, not taken
    gap = [other(95, 0), other(79, 1), other(40, 3), other(21, 4)]
    assert read(gap, alone=["50", "9"])[0].hp is None
    assert read(gap, alone=["50", None])[0].hp == 50 and read(gap, alone=[None, "9"])[0].hp == 9


def test_no_second_read_when_the_band_read_has_the_hp_or_too_little_of_the_list():
    band = [other(95, 0), other(79, 1), own(54, 2), other(40, 3), other(21, 4)]
    state, ocr = read(band)
    assert state.hp == 54 and ocr.crops == 0
    state, ocr = read([other(52, 0), other(30, 1)], alone=["7"])  # two others: the local HP is not read (as before)
    assert state.hp is None and ocr.crops == 0
    state, ocr = read([], alone=["7"])  # a carousel, a tooltip over the list
    assert state.hp is None and ocr.crops == 0

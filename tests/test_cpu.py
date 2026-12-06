"""The live loop's CPU: the OCR sessions run on the configured thread count without spin-waiting,
the offer read is skipped while the HUD (its gold coin) is on screen and no offer is open, and a
tick that overran its interval is followed by a whole interval of rest. Synthetic frames."""

import numpy as np
import pytest

from cloudpeak.live import rest_after
from cloudpeak.ocr import OcrEngine, session_options
from cloudpeak.perceive import HudReader

from test_games_live import FakeGrabber
from test_panel import monitor


def test_session_options_take_the_thread_count_and_do_not_spin():
    opts = session_options(3)
    assert (opts.intra_op_num_threads, opts.inter_op_num_threads) == (3, 1)
    assert opts.get_session_config_entry("session.intra_op.allow_spinning") == "0"
    assert opts.get_session_config_entry("session.inter_op.allow_spinning") == "0"


def test_the_ocr_models_run_on_calm_sessions_unless_an_offer_keeps_them_busy():
    pytest.importorskip("rapidocr")
    import cv2

    before = cv2.getNumThreads()
    try:
        eng = OcrEngine(threads=3)
        rapid = eng._ensure()
        models = (rapid.text_det, rapid.text_rec)
        assert eng.sessions == 2
        calm = [m.session.session for m in models]
        for s in calm:
            opts = s.get_session_options()
            assert (opts.intra_op_num_threads, opts.inter_op_num_threads) == (3, 1)
            assert opts.get_session_config_entry("session.intra_op.allow_spinning") == "0"
        assert cv2.getNumThreads() == 3  # OpenCV's pool too
        blank = np.full((1080, 1920, 3), 40, dtype=np.uint8)
        assert eng.read(blank) == []  # still reads
        eng.busy(True)  # an offer is open: the library's own (spinning) sessions, same thread count
        assert all(m.session.session is not s for m, s in zip(models, calm))
        assert all(m.session.session.get_session_options().intra_op_num_threads == 3 for m in models)
        assert eng.read(blank) == []
        eng.busy(False)
        assert [m.session.session for m in models] == calm
        quiet = OcrEngine(threads=3, spin_when_busy=False)
        quiet._ensure()
        quiet.busy(True)  # ocr.spin_during_offers false: calm sessions throughout
        assert all(p[0].session is p[1] for p in quiet._pairs)
    finally:
        cv2.setNumThreads(before)


def test_the_tick_keeps_the_ocr_busy_while_an_offer_is_open(tmp_path, monkeypatch):
    mon, _ = monitor(tmp_path, monkeypatch)
    states = []
    mon.ocr.busy = states.append
    mon._tick(FakeGrabber())  # the monitor's tracker has an offer open
    mon.tracker.active = None
    mon._tick(FakeGrabber())
    assert states == [True, False]


def offer_reads(tmp_path, monkeypatch, coin, open_offer):
    mon, _ = monitor(tmp_path, monkeypatch)
    roi = mon.cfg["ocr"]["roi"]
    calls = []
    read = mon.ocr.read
    mon.ocr.read = lambda image, r, th: (calls.append(tuple(r)), read(image, r, th))[1]
    monkeypatch.setattr(HudReader, "gold_visible", lambda self, image: coin)
    if not open_offer:
        mon.tracker.active = None
    mon._tick(FakeGrabber())
    return sum(1 for r in calls if r == tuple(roi))


def test_the_offer_read_is_skipped_while_the_hud_is_up_and_no_offer_is_open(tmp_path, monkeypatch):
    assert offer_reads(tmp_path, monkeypatch, coin=True, open_offer=False) == 0
    assert offer_reads(tmp_path / "b", monkeypatch, coin=False, open_offer=False) == 1  # no coin: an offer may be up
    assert offer_reads(tmp_path / "c", monkeypatch, coin=True, open_offer=True) == 1  # an open offer: every tick (rerolls)


def test_the_offer_read_runs_every_tick_when_the_gate_is_off(tmp_path, monkeypatch):
    mon, _ = monitor(tmp_path, monkeypatch)
    mon.cfg["detect"]["skip_when_hud"] = False
    calls = []
    read = mon.ocr.read
    mon.ocr.read = lambda image, r, th: (calls.append(tuple(r)), read(image, r, th))[1]
    monkeypatch.setattr(HudReader, "gold_visible", lambda self, image: True)
    mon.tracker.active = None
    mon._tick(FakeGrabber())
    assert tuple(mon.cfg["ocr"]["roi"]) in calls


def test_a_tick_that_overran_its_interval_rests_a_whole_interval():
    assert rest_after(0.3, 1.0) == pytest.approx(0.7)
    assert rest_after(0.98, 1.0) == 0.05  # the floor
    assert rest_after(1.2, 1.0) == 1.0  # not 50 ms: back-to-back ticks never rest
    assert rest_after(2.7, 1.0) == 1.0
    assert rest_after(0.3, 0.5) == pytest.approx(0.2)  # the offer cadence

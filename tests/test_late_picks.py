"""Augment picks the watch after an offer missed: the window path with a card that grants another
augment, and the late path (source "screen-late") with its guards. Synthetic augments only."""

from __future__ import annotations

from pathlib import Path

from test_panel import hud, monitor


def icon(*ids):
    return {"id": ids[0] if len(ids) == 1 else None, "ids": list(ids), "candidates": []}


def close_offer(mon, offer_id, cards, seen=()):
    """An offer of ``cards`` (plus rerolled-away ``seen``) opened and closed; the watch it starts ends unused."""
    slots = [{"slot": i, "id": c, "shown": [c] + [s for s in seen if i == 0], "rerolls": 0} for i, c in enumerate(cards)]
    ev = {"type": "offer_close", "seq": 1, "offer_id": offer_id, "rerolled": [], "resumed": False, "slots": slots}
    mon._record_offer(dict(ev, type="offer_open"), 1.0)
    mon._record_offer(ev, 2.0)
    mon._aug_watch = None  # the window passed without a reading


def test_a_card_granting_another_augment_is_still_the_pick_of_the_window(tmp_path, monkeypatch):
    mon, _ = monitor(tmp_path, monkeypatch)
    mon._vision["augments"] = {"value": [icon("DA_Aug4")], "confidence": 1.0}
    close_offer(mon, 55, ["DA_Aug0", "DA_Aug1", "DA_Aug2"])
    mon._aug_watch = {"offer_id": 55, "seen": ["DA_Aug0", "DA_Aug1", "DA_Aug2"], "stage": "3-2", "count_before": 1, "round_index": 1}
    # the box grew by two: the card taken (DA_Aug1, a "blind box") and the augment it handed out (DA_Aug3)
    mon._screen_pick([icon("DA_Aug4"), icon("DA_Aug1"), icon("DA_Aug3")], mon._aug_watch, hud())
    assert [(p["augment_id"], p["stage"], p["source"]) for p in mon.augment_picks.picks(1)] == [("DA_Aug1", "3-2", "screen")]


def test_reopening_keeps_the_pre_offer_count_and_only_accepts_a_named_offered_icon(tmp_path, monkeypatch):
    mon, _ = monitor(tmp_path, monkeypatch)
    mon._vision["augments"] = {"value": [icon("old")]}
    event = {"type": "offer_open", "offer_id": 7, "slots": [{"id": "DA_Aug1", "shown": ["DA_Aug1"]}]}
    mon._record_offer(event, 1.0)
    mon._record_offer(dict(event, type="offer_close"), 2.0)
    mon._vision["augments"] = {"value": [icon("old"), icon("foreign")]}
    mon._record_offer(dict(event, resumed=True), 3.0)
    mon._record_offer(dict(event, type="offer_close"), 4.0)
    watch = mon._aug_watch
    assert watch["count_before"] == 1
    for wrong in (icon("foreign"), dict(icon(), candidates=["DA_Aug1"])):
        mon._screen_pick([icon("old"), wrong], watch, hud())
        assert not mon.augment_picks.picks(1)
    mon._screen_pick([icon("old"), icon("DA_Aug1", "same-picture")], watch, hud())
    assert mon.augment_picks.picks(1)[0]["augment_id"] == "DA_Aug1"


def test_offer_without_readable_names_needs_one_sure_new_icon(tmp_path, monkeypatch):
    mon, _ = monitor(tmp_path, monkeypatch)
    mon._vision["augments"] = {"value": [icon("old")]}
    event = {"type": "offer_open", "offer_id": 7, "slots": []}
    mon._record_offer(event, 1.0)
    mon._record_offer(dict(event, type="offer_close"), 2.0)
    watch = mon._aug_watch
    assert not watch["seen"]
    for ambiguous in ([icon("first"), icon("second")], [icon("shared", "shared-plus")], [dict(icon(), candidates=["maybe"])]):
        mon._screen_pick([icon("old"), *ambiguous], watch, hud())
        assert not mon.augment_picks.picks(1)
    mon._screen_pick([icon("old"), icon("new")], watch, hud())
    assert [(p["augment_id"], p["source"], p["offer_id"]) for p in mon.augment_picks.picks(1)] == [("new", "screen", 7)]


def test_stale_small_box_does_not_make_an_old_icon_the_new_pick(tmp_path, monkeypatch):
    mon, _ = monitor(tmp_path, monkeypatch)
    watch = {"seen": ["old-offered", "new"], "count_before": 1, "round_index": 2, "stage": "4-2"}
    mon._screen_pick([icon("first"), icon("old-offered")], watch, hud())
    assert not mon.augment_picks.picks(1)
    mon._screen_pick([icon("first"), icon("old-offered"), icon("new")], watch, hud())
    assert mon.augment_picks.picks(1)[0]["augment_id"] == "new"


def test_a_missed_pick_is_recorded_late_once_and_only_from_the_own_box(tmp_path, monkeypatch):
    mon, _ = monitor(tmp_path, monkeypatch)
    close_offer(mon, 21, ["DA_Aug0", "DA_Aug1", "DA_Aug2"])  # 2-1 (stage from the cards' rounds: 3-2 in this set data)
    mon.augment_picks.pick(1, "2-1", "DA_Aug0", "panel", offer_id=21)
    close_offer(mon, 32, ["DA_Aug3", "DA_Aug4", "DA_Aug2"], seen=["DA_Aug1"])
    own = [icon("DA_Aug0"), icon("DA_Aug4")]
    foreign = [icon("DA_Aug9"), icon("DA_Aug4")]  # scouting: someone else's box, without this game's 2-1 pick
    mon._late_pick(foreign, hud())
    mon._late_pick(foreign, hud())
    assert len(mon.augment_picks.picks(1)) == 1
    mon._late_pick(own, hud())  # once is not enough
    assert len(mon.augment_picks.picks(1)) == 1
    mon._late_pick(own, hud())
    picks = mon.augment_picks.picks(1)
    assert [(p["augment_id"], p["offer_id"], p["source"]) for p in picks] == [("DA_Aug0", 21, "panel"), ("DA_Aug4", 32, "screen-late")]
    mon._late_pick(own, hud())
    mon._late_pick([icon("DA_Aug0"), icon("DA_Aug3")], hud())  # a later different reading never replaces it
    mon._late_pick([icon("DA_Aug0"), icon("DA_Aug3")], hud())
    assert [p["augment_id"] for p in mon.augment_picks.picks(1)] == ["DA_Aug0", "DA_Aug4"]
    rows = [r for r in mon.timeline.path.read_text(encoding="utf-8").splitlines() if '"screen-late"' in r]
    assert len(rows) == 1 and '"seen_stage": "3-2"' in rows[0]
    # the panel marks a recorded pick whatever its source (the source itself is not shown)
    app = (Path(__file__).resolve().parent.parent / "cloudpeak" / "web" / "app.js").read_text(encoding="utf-8")
    assert "已记录：选了这张" in app

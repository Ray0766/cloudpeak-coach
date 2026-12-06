"""Fixes from the phase-1 review: separate failure domains in the loop, Blitz backoff, late
end-of-game writes, the id-less game's write window, the identity scan cache, aliases."""

import json
import os
import time

import cloudpeak.games as games
from cloudpeak.clientlog import GameLog
from cloudpeak.games import GameRecorder, remap_ledger, scan_log_identity
from cloudpeak.models import Champion, SetData
from cloudpeak.stats import unit_alias_map

from test_games_live import ME, FakeGames, eog, make_monitor, write_log, credentials


def test_poll_games_runs_when_the_capture_fails(tmp_path, monkeypatch):
    mon, hub = make_monitor(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(mon, "_tick", lambda grabber: (_ for _ in ()).throw(RuntimeError("no screen")))
    monkeypatch.setattr(mon, "poll_games", lambda: calls.append(1))
    mon._step(object())
    mon._step(object())
    assert calls == [1, 1]  # the game record does not need the screen
    rows = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    errors = [r for r in rows if r["type"] == "error" and r["where"] == "tick"]
    assert len(errors) == 1  # the same error twice in a row is written once
    assert hub.snapshot()[1]["capture"]["message"].startswith("内部错误")


def test_blitz_refresh_backs_off_after_a_failure(tmp_path, monkeypatch):
    import cloudpeak.blitz as blitz

    mon, _ = make_monitor(tmp_path, monkeypatch)
    mon.cfg["blitz"]["refresh_hours"] = 6  # the suite's monitors refresh nothing by themselves (tests/conftest.py)
    monkeypatch.setattr(blitz, "load_blitz", lambda set_key, cache_dir=None: None)
    attempts = []

    def fail(*a, **k):
        attempts.append(1)
        raise blitz.BlitzError("offline")

    monkeypatch.setattr(blitz, "sync_blitz", fail)
    mon.load_blitz_bundle()
    mon._blitz_thread.join(5)
    assert attempts == [1] and mon._blitz_sync["state"] == "error" and mon._blitz_retry_at > time.time() + 200
    mon.load_blitz_bundle()  # the next check comes before the retry time: no new download
    assert attempts == [1] and not mon._blitz_thread.is_alive()
    mon._blitz_retry_at = 0
    mon.load_blitz_bundle()
    mon._blitz_thread.join(5)
    assert attempts == [1, 1] and mon._blitz_failures == 2
    assert mon._blitz_retry_at - time.time() > 500  # doubled


def test_a_write_made_before_the_monitor_looked_gets_no_hud_stage(tmp_path):
    src, log, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    write_log(log, [credentials(10, 77)])
    src.write_text(json.dumps(eog(77, 1, length=900, my_hp=60, other_hp=40)), encoding="utf-8")
    old = time.time() - 600
    os.utime(src, (old, old))
    rec = GameRecorder(src, log, out)
    rec.poll(stage="6-1")
    assert rec.last_snapshot["stage"] is None and rec.last_snapshot["late"] is True
    assert rec.writes(77)[-1]["late"] is True and rec.writes(77)[-1]["stage"] is None
    row = json.loads((out / "eog-writes.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["seen"] == "late" and row["stage"] is None
    src.write_text(json.dumps(eog(77, 1, length=1000, my_hp=50, other_hp=30)), encoding="utf-8")
    now = time.time() + 5
    os.utime(src, (now, now))
    rec.poll(stage="6-2")
    assert rec.last_snapshot["stage"] == "6-2" and rec.last_snapshot["late"] is False


def test_a_game_without_id_does_not_take_a_later_games_write(tmp_path):
    src, log, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    src.write_text(json.dumps(eog(88, 1)), encoding="utf-8")
    t = src.stat().st_mtime
    rec = GameRecorder(src, log, out)
    old = GameLog(game_id=None, started_at=t - 4000, ended_at=t - 2000)
    assert rec._eog_for(old) is None  # written long after that game ended
    assert rec._eog_for(GameLog(game_id=None, started_at=t - 1000, ended_at=t + 10))[0]["gameId"] == 88
    assert rec._eog_for(GameLog(game_id=None, started_at=t - 3 * 3600, ended_at=None)) is None


def test_identity_scan_keeps_one_entry_per_file_and_reads_only_what_was_added(tmp_path, monkeypatch):
    monkeypatch.setattr(games, "_scan_cache", {})
    log = tmp_path / "TFT.log"
    write_log(log, ["Log file open, 11/24/26 00:00:00", "nothing"])
    assert scan_log_identity(log) == {"accounts": [], "credentials": {}}
    for k in range(5):  # the live log grows; a failed identification rescans every minute
        write_log(log, [f"line {k}"], mode="a")
        scan_log_identity(log)
    write_log(log, [credentials(30, 4242)], mode="a")
    assert scan_log_identity(log)["credentials"] == {4242: ME}
    assert len(games._scan_cache) == 1 and games._scan_cache[str(log)]["offset"] == log.stat().st_size
    write_log(log, ["Log file open, 11/24/26 05:00:00", "new session"])  # the client replaced the file
    assert scan_log_identity(log)["credentials"] == {}


def _seraphine_setdata():
    return SetData(set_key="19", champions=[
        Champion(id="DA_Seraphine19_Indie", names={"zh_cn": "萨勒芬妮"}, aliases=["DA_SeraphineIndie19"], shop_unit=True),
        Champion(id="TFT19_Seraphine", names={"zh_cn": "萨勒芬妮（进化）"}, aliases=["DA_SeraphineRisingStar19", "DA_SeraphineSuperstar19"], shop_unit=False),
        Champion(id="DA_19_Ahri", names={"zh_cn": "阿狸"}, aliases=["DA_Ahri19"], shop_unit=True),
    ])


def test_guide_resolver_maps_seraphines_forms_like_the_boards():
    from cloudpeak.importers import Resolver

    sd = _seraphine_setdata()
    r = Resolver(sd)
    alias = unit_alias_map(sd)
    for raw in ("DA_SeraphineRisingStar19", "DA_SeraphineSuperstar19", "DA_SeraphineIndie19", "DA_Ahri19"):
        assert r.champion(raw) == alias[raw] != "TFT19_Seraphine"
    assert r.champion("TFT19_Seraphine") == "TFT19_Seraphine"


def test_saved_ledgers_are_rewritten_with_set_data_ids(tmp_path):
    alias = unit_alias_map(_seraphine_setdata())
    raw = {"units": {"DA_SeraphineIndie19": {"bought": 4, "star2": 1, "star3": 0, "copies": 4},
                     "DA_SeraphineRisingStar19": {"bought": 0, "star2": 1, "star3": 1, "copies": 9},
                     "DA_Ahri19": {"bought": 2, "star2": 0, "star3": 0, "copies": 2}},
           "totals": {"bought": 6, "star2": 2, "star3": 1},
           "events": [{"ts": 1.0, "kind": "purchase", "unit": "DA_Ahri19"}]}
    led = remap_ledger(raw, alias)
    assert led["units"]["DA_Seraphine19_Indie"] == {"bought": 4, "star2": 2, "star3": 1, "copies": 9}
    assert led["units"]["DA_19_Ahri"]["copies"] == 2 and led["events"][0] == {"ts": 1.0, "kind": "purchase", "unit": "DA_19_Ahri", "raw": "DA_Ahri19"}
    out = tmp_path / "games"
    out.mkdir()
    (out / "5.ledger.json").write_text(json.dumps(raw), encoding="utf-8")
    rec = GameRecorder(tmp_path / "none.json", tmp_path / "TFT.log", out, unit_alias=alias)
    assert rec.normalize_ledgers() == ["5"]
    assert set(json.loads((out / "5.ledger.json").read_text(encoding="utf-8"))["units"]) == {"DA_Seraphine19_Indie", "DA_19_Ahri"}
    assert rec.normalize_ledgers() == []
    from cloudpeak.review import load_ledger

    (out / "6.ledger.json").write_text(json.dumps(raw), encoding="utf-8")
    assert "DA_19_Ahri" in load_ledger(6, out, alias)["units"]

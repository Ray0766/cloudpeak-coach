"""End-of-game recording, and the live loop wired end to end with fakes."""

import copy
import json
import os

import numpy as np

import cloudpeak.live as live_mod
from cloudpeak.capture import Frame
from cloudpeak.clientlog import ClientLog, LogTail, parse_line, parse_log_ts
from cloudpeak.config import DEFAULTS
from cloudpeak.games import GameRecorder, identify_local, is_final, load_identity, local_puuid_from_log, placement_of
from cloudpeak.hub import Hub
from cloudpeak.live import LiveMonitor, Timeline
from cloudpeak.models import Augment, OcrLine, SetData, Sheets
from cloudpeak.plan import PlanStore
from cloudpeak.winutil import WindowInfo

ME = "5d0c6a3e-7f21-4b9e-9c42-0a1b2c3d4e5f"
OTHER = "2fa901ae-58d3-554e-8197-19b183c31c05"


THIRD = "0c3f2b7a-1d2e-5f60-8a9b-c0d1e2f3a4b5"


def eog(game_id, my_place, length=1500, my_hp=None, other_hp=0, third_hp=None):
    if my_hp is None:
        my_hp = 30 if my_place == 1 else 0
    players = [
        {"PUUID": ME, "ffaStanding": my_place, "health": my_hp, "riotIdGameName": "me", "riotIdTagLine": "OCE",
         "boardPieces": [{"championName": "DA_19_Ahri", "starLevel": 2, "itemNames": ["DA_BlueBuff"]}]},
        {"PUUID": OTHER, "ffaStanding": 9 - my_place, "health": other_hp, "riotIdGameName": "x", "riotIdTagLine": "1", "boardPieces": []},
    ]
    if third_hp is not None:
        players.append({"PUUID": THIRD, "ffaStanding": 3, "health": third_hp, "riotIdGameName": "y", "riotIdTagLine": "2", "boardPieces": []})
    return {
        "gameId": game_id,
        "queueType": "RANKED_TFT",
        "isRanked": True,
        "statsBlock": {"gameLengthSeconds": length, "setCoreName": "TFTSet19", "players": players},
    }


def stamp(sec):
    return f"[2026.11.23-13.{sec // 60:02d}.{sec % 60:02d}:000][  1]"


def credentials(sec, game_id, puuid=ME):
    # same shape as the client's gsm IN_PROGRESS message (the real one also carries keys, never stored)
    return (f"{stamp(sec)}RGIOPRms: Received RMS message ID 'x' for resource 'lol-gsm-server/v1/gsm/game-update/IN_PROGRESS' "
            f"service 'gsm' payload '{{\"id\":{game_id},\"gameState\":\"IN_PROGRESS\",\"playerCredentials\":{{\"gameId\":{game_id},"
            f"\"queueId\":1090,\"puuid\":\"{puuid}\",\"encryptionKey\":\"k\",\"queueType\":\"NORMAL_TFT\",\"gameCreateDate\":1795440000000}}}}'")


def lobby(sec, state):
    return f"{stamp(sec)}TFT: [Client] TFTLobbySubsystem_1: Entering LobbyState[ETFTLobbyState::{state}]"


def gsm(sec, game_id, state="TERMINATED"):
    return f"{stamp(sec)}TFT: [Client] TFTGsmService_1: GameId[{game_id}] in GameState[{state}] ErrorMessage[]"


def wallet(sec, puuid=ME):
    return f"{stamp(sec)}RGIOPHttp: UTFTInventoryService::GetWallet: Query Start | GET https://x/v1/walletsbalances?puuid={puuid}&accountId=1"


def game_lines(start, game_id, end_state="TERMINATED", puuid=ME):
    return [credentials(start, game_id, puuid), lobby(start + 1, "InGame"), f"{stamp(start + 2)}noise {OTHER}",
            gsm(start + 30, game_id, end_state), lobby(start + 31, "EndOfGameSummary")]


def write_log(path, lines, mode="w"):
    with open(path, mode, encoding="utf-8", newline="") as fh:
        fh.write("".join(line + "\r\n" for line in lines))


def test_local_player_is_the_puuid_the_client_log_repeats(tmp_path):
    log = tmp_path / "TFT.log"
    log.write_text(("session puuid=%s\n" % ME) * 20 + ("lobby %s\n" % OTHER) * 2, encoding="utf-8")
    assert local_puuid_from_log(log, [ME, OTHER]) == ME
    log.write_text(("a %s\n" % ME) * 3 + ("b %s\n" % OTHER) * 3, encoding="utf-8")
    assert local_puuid_from_log(log, [ME, OTHER]) is None  # not clear-cut: refuse to guess


def test_log_timestamps_are_utc():
    assert parse_log_ts("[2026.11.23-14.04.07:294][260]x") == 1795442647.294  # gameCreateDate 1795442646677 on that line
    assert parse_log_ts("LogWindows: no stamp") is None


def test_clientlog_splits_games_and_follows_a_new_file(tmp_path):
    path = tmp_path / "TFT.log"
    write_log(path, ["Log file open, 11/24/26 00:23:18", wallet(1)] + game_lines(10, 101))
    log = ClientLog(path)
    log.poll()
    done = log.pop_finished()
    assert [(g.game_id, g.local_puuid, g.end_state, g.queue) for g in done] == [(101, ME, "TERMINATED", "NORMAL_TFT")]
    assert log.account == ME and log.current is None and done[0].ended_at - done[0].started_at == 31
    # a half-written line waits for its newline
    with open(path, "a", encoding="utf-8", newline="") as fh:
        fh.write(credentials(100, 102)[:60])
    assert log.poll() == [] and log.current is None
    with open(path, "a", encoding="utf-8", newline="") as fh:
        fh.write(credentials(100, 102)[60:] + "\r\n" + lobby(101, "InGame") + "\r\n")
    log.poll()
    assert log.current.game_id == 102
    # the client restarted: TFT.log is a new, shorter file; reconnect into the same game, then it is terminated
    write_log(path, ["Log file open, 11/24/26 01:00:00", f"{stamp(200)}TFT: Reconnecting to GameId[102]",
                     gsm(230, 102, "TERMINATED_IN_ERROR"), lobby(231, "EndOfGameSummary")])
    log.poll()
    assert log.tail.restarts == 1
    assert [(g.game_id, g.end_state) for g in log.pop_finished()] == [(102, "TERMINATED_IN_ERROR")]


def test_restart_into_the_menus_ends_the_open_game(tmp_path):
    # reviewer case: the old file ends mid-game, the restarted client sits in the lobby
    path = tmp_path / "TFT.log"
    write_log(path, ["Log file open, 11/24/26 00:00:00", credentials(10, 301), lobby(11, "InGame"), buy(20, "DA_Kayn19", "TFTCharacter_1")])
    log = ClientLog(path)
    log.poll()
    old = log.current
    assert old.game_id == 301 and len(old.events) == 1
    write_log(path, ["Log file open, 11/24/26 00:30:00"])  # header only: undecided, still in the game
    log.poll()
    assert log.tail.restarts == 1 and log.current is old and log.pop_finished() == []
    write_log(path, ["Log file open, 11/24/26 00:30:00", lobby(100, "SoloMode"), lobby(101, "Frontend")])
    log.poll()
    assert log.current is None and log.pop_finished() == [old] and not old.finished  # no end time: none was logged
    # it reconnects after all: the same game (and ledger) goes on, and ends once
    write_log(path, ["Log file open, 11/24/26 00:30:00", lobby(100, "SoloMode"), lobby(101, "Frontend"),
                     lobby(110, "Reconnect"), f"{stamp(111)}TFT: Reconnecting to GameId[301]", lobby(112, "InGame"),
                     lobby(150, "EndOfGameSummary")], mode="w")
    log.poll()
    assert log.pop_finished() == [old] and old.finished and len(old.events) == 1


def test_restart_that_reconnects_keeps_the_game_through_the_reconnect_screens(tmp_path):
    path = tmp_path / "TFT.log"
    write_log(path, ["Log file open, 11/24/26 00:00:00", credentials(10, 302), lobby(11, "InGame")])
    log = ClientLog(path)
    log.poll()
    old = log.current
    # the real restart: Reconnect, the reconnect line, then back in game; a failed attempt passes through Frontend
    write_log(path, ["Log file open, 11/24/26 00:40:00", lobby(200, "Reconnect"), f"{stamp(201)}TFT: Reconnecting to GameId[302]",
                     lobby(210, "Frontend"), lobby(212, "Reconnect"), f"{stamp(213)}TFT: Reconnecting to GameId[302]"])
    log.poll()
    assert log.current is old and log.pop_finished() == []
    write_log(path, [lobby(230, "InGame"), buy(240, "DA_Kayn19", "TFTCharacter_9")], mode="a")
    log.poll()
    assert log.current is old and old.events[-1]["unit"] == "DA_Kayn19"


def test_log_tail_rereads_a_replaced_file_of_the_same_size(tmp_path):
    path = tmp_path / "TFT.log"
    write_log(path, ["Log file open, 11/24/26 00:00:00", "a"])
    tail = LogTail(path)
    assert tail.read() == ["Log file open, 11/24/26 00:00:00", "a"]
    before = path.stat().st_mtime_ns
    write_log(path, ["Log file open, 11/24/26 00:00:09", "b"])
    os.utime(path, ns=(before + 10**9, before + 10**9))
    assert tail.read() == ["Log file open, 11/24/26 00:00:09", "b"]


def test_local_player_from_log_credentials_not_mention_counts(tmp_path):
    # the real failure: a party member is mentioned almost as often as you, so counting refuses
    log = tmp_path / "TFT.log"
    write_log(log, [f"{stamp(1)}friend {OTHER}"] * 120 + [f"{stamp(2)}self {ME}"] * 200 + game_lines(10, 55))
    players = eog(55, 1)["statsBlock"]["players"]
    assert local_puuid_from_log(log, [ME, OTHER]) is None
    assert identify_local(players, 55, log_path=log) == (ME, "log-credentials")
    assert load_identity()["puuid"] == ME  # cached for games whose log is gone
    write_log(log, ["nothing here"])
    assert identify_local(players, 56, log_path=log) == (ME, "cache")
    assert identify_local(players, 56, log_path=log, override_riot_id="x#1") == (OTHER, "config")


def test_recorder_copies_each_game_once(tmp_path):
    src, log, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    log.write_text(("puuid=%s\n" % ME) * 30, encoding="utf-8")
    src.write_text(json.dumps(eog(111, 3)), encoding="utf-8")
    rec = GameRecorder(src, log, out)
    first = rec.poll()
    assert first["placement"] == 3 and first["ranked"] and first["final_board"][0]["star"] == 2
    assert rec.poll() is None  # unchanged file
    src.write_text("{half", encoding="utf-8")
    assert rec.poll() is None  # half-written file is skipped, not recorded
    src.write_text(json.dumps(eog(222, 1)), encoding="utf-8")
    assert rec.poll()["placement"] == 1
    assert [g["game_id"] for g in GameRecorder(src, log, out).games()] == [111, 222]
    assert (out / "222.json").exists()


class FakeOcr:
    def __init__(self, lines):
        self.lines = lines

    def warm_up(self):
        pass

    def read(self, image, roi, target_height):
        return self.lines


class FakeGrabber:
    def grab(self, win):
        return Frame(image=np.full((2160, 3840, 3), 60, dtype=np.uint8), ts=100.0, window=win)


class FakeGames:
    def __init__(self, summary=None, out_dir=None):
        self.summary = summary
        self.out_dir = out_dir
        self.local_puuid = None
        self.last_snapshot = None

    def writes(self, game_id):
        return []

    def result(self, game_id):
        return None

    def poll(self, **kwargs):
        s, self.summary = self.summary, None
        return s

    def backfill(self):
        return []


def make_monitor(tmp_path, monkeypatch, games=None):
    cfg = copy.deepcopy(DEFAULTS)
    augs = [Augment(id=f"A{i}", names={"zh_cn": name}) for i, name in enumerate(["高级贷款", "志存高远", "双排"])]
    lines = [OcrLine(text=a.names["zh_cn"], conf=0.99, box=(cx - 200, 1050, cx + 200, 1110)) for a, cx in zip(augs, (1040, 1920, 2770))]
    win = WindowInfo(hwnd=1, pid=2, title="TFT", cls="UnrealWindow", left=0, top=0, width=3840, height=2160, minimized=False, foreground=True)
    monkeypatch.setattr(live_mod, "find_game_window", lambda *a, **k: win)
    monkeypatch.setattr(live_mod, "visible_fraction", lambda *a, **k: 1.0)
    hub = Hub()
    mon = LiveMonitor(
        cfg, hub, SetData(set_key="19", augments=augs), lambda: Sheets(set_key="19"),
        PlanStore(tmp_path / "plan.json", "19"), ocr=FakeOcr(lines),
        timeline=Timeline(enabled=True, root=tmp_path), games=games or FakeGames(out_dir=tmp_path),
        stats_path=tmp_path / "stats.db", clientlog=ClientLog(tmp_path / "TFT.log"),
    )
    return mon, hub


def test_live_tick_reaches_the_panel(tmp_path, monkeypatch):
    mon, hub = make_monitor(tmp_path, monkeypatch)
    mon._tick(FakeGrabber())
    mon.republish()
    _, state = hub.snapshot()
    assert state["capture"]["window"] and state["capture"]["message"] == "正常"
    assert [c["id"] for c in state["offer"]["options"]] == ["A0", "A1", "A2"]
    events = [json.loads(l)["type"] for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    assert "offer_open" in events


def test_finished_game_is_logged_and_published(tmp_path, monkeypatch):
    summary = {"game_id": 7, "placement": 2, "queue": "RANKED_TFT", "ranked": True, "ended_at_text": "t", "final_board": [], "source": "eog"}
    mon, hub = make_monitor(tmp_path, monkeypatch, games=FakeGames(summary, out_dir=tmp_path))
    assert mon.poll_games()["placement"] == 2
    mon.republish()
    assert hub.snapshot()[1]["last_game"]["placement"] == 2
    rows = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["type"] == "game_end" and "final_board" not in rows[-1]


def test_mid_game_snapshot_is_not_a_result(tmp_path):
    # the client also writes the file mid-game (everyone alive); only the final write counts
    src, log, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    log.write_text(("puuid=%s\n" % ME) * 30, encoding="utf-8")
    src.write_text(json.dumps(eog(333, 1, length=219, my_hp=100, other_hp=100)), encoding="utf-8")
    rec = GameRecorder(src, log, out)
    assert rec.poll() is None and rec.games() == []
    src.write_text(json.dumps(eog(333, 1, length=2230, my_hp=37, other_hp=-4)), encoding="utf-8")
    final = rec.poll()
    assert final["placement"] == 1 and final["length_s"] == 2230 and final["final"]
    # a legacy non-final line for the same game is superseded by the final one
    with (out / "index.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"game_id": 444, "placement": 1, "length_s": 219}) + "\n")
        fh.write(json.dumps({"game_id": 444, "placement": 6, "length_s": 2100, "final": True}) + "\n")
    games = {g["game_id"]: g for g in GameRecorder(src, log, out).games()}
    assert games[444]["placement"] == 6 and games[333]["length_s"] == 2230


class HudOcr(FakeOcr):
    """Returns HUD text for the HUD regions and nothing for the augment-offer region."""

    def read(self, image, roi, target_height):
        from cloudpeak.perceive import BOTTOM_ROI, TOP_ROI

        def at(text, x0, y0, x1, y1):
            return OcrLine(text=text, conf=0.99, box=(x0 * 3840, y0 * 2160, x1 * 3840, y1 * 2160))

        if tuple(roi) == TOP_ROI:
            return [at("3-2", 0.397, 0.005, 0.418, 0.030)]
        if tuple(roi) == BOTTOM_ROI:
            return [at("Lvl.5", 0.178, 0.815, 0.212, 0.843), at("6/20", 0.245, 0.819, 0.265, 0.838), at("30", 0.526, 0.819, 0.549, 0.844)]
        return []


def test_live_advice_is_published_and_can_be_switched_off(tmp_path, monkeypatch):
    from cloudpeak.perceive import HudReader

    monkeypatch.setattr(HudReader, "gold_visible", lambda self, image: True)
    for show in (True, False):
        mon, hub = make_monitor(tmp_path / str(show), monkeypatch)
        mon.cfg["advisor"]["show_live"] = show
        mon._show_advice = show
        mon.ocr = mon.hud_reader.ocr = HudOcr([])
        mon._tick(FakeGrabber())
        mon.republish()
        state = hub.snapshot()[1]
        assert state["advice_enabled"] is show
        if show:
            assert state["advice"]["stage"] == "3-2" and state["advice"]["gold"] == 30
            assert state["advice"]["call"]["kind"] == "level"  # behind the 3-2 curve, 16 gold to level is affordable
        else:
            assert state["advice"] is None


def test_a_failed_read_is_stale_until_the_whole_read_recovers(tmp_path, monkeypatch):
    from cloudpeak.perceive import HudState

    mon, hub = make_monitor(tmp_path, monkeypatch)
    write_log(tmp_path / "TFT.log", game_lines(10, 601)[:2])
    mon.vision_cfg["enabled"] = False
    monkeypatch.setattr(mon.hud_reader, "gold_visible", lambda image: True)
    monkeypatch.setattr(mon.hud_reader, "read", lambda image: HudState(stage="3-2", gold=30, level=5))
    mon._step(FakeGrabber())
    assert hub.snapshot()[1]["advice"]["gold"] == 30  # the game and the first HUD were seen on the same tick

    def fail(*args):
        raise RuntimeError("unavailable")

    # A failed grab and then two successful grabs with a broken HUD reader. The heartbeat
    # keeps advancing, but neither the panel nor the strip should present fresh advice.
    with monkeypatch.context() as patch:
        patch.setattr(FakeGrabber, "grab", fail)
        mon._step(FakeGrabber())
    assert hub.snapshot()[1]["capture"]["read_error"] is True
    monkeypatch.setattr(mon.hud_reader, "read", fail)
    for _ in range(2):
        mon._step(FakeGrabber())
        cap = hub.snapshot()[1]["capture"]
        assert cap["read_error"] and cap["window"] and cap["visible"] and cap["tick_at"]
    monkeypatch.setattr(mon.hud_reader, "read", lambda image: HudState(stage="3-3", gold=39, level=6))
    mon._step(FakeGrabber())
    state = hub.snapshot()[1]
    assert not state["capture"]["read_error"] and state["capture"]["message"] == live_mod.MSG_OK
    assert state["advice"]["gold"] == 39
    rows = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    assert sum(r["type"] == "status" and r["message"] == live_mod.MSG_OK for r in rows) == 2  # no false recoveries


def test_a_slow_web_publish_cannot_replace_a_newer_capture_error(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    mon, hub = make_monitor(tmp_path, monkeypatch)
    prepared, newer = Event(), Event()

    def delay_once():
        if not prepared.is_set():
            prepared.set()
            newer.wait(0.2)  # let the live loop publish first if it can overtake the web thread

    monkeypatch.setattr(mon, "_maybe_log_perf", delay_once)
    with ThreadPoolExecutor(max_workers=2) as workers:
        web = workers.submit(mon.republish)
        assert prepared.wait(5)
        mon._set_status(read_error=True)
        live = workers.submit(mon.republish)
        live.add_done_callback(lambda _: newer.set())
        web.result(timeout=5)
        live.result(timeout=5)
    assert hub.snapshot()[1]["capture"]["read_error"] is True


def test_the_next_game_never_sees_a_previous_hud_call_offer_or_decision(tmp_path, monkeypatch):
    from cloudpeak.perceive import HudState

    log = tmp_path / "TFT.log"
    write_log(log, game_lines(10, 601)[:2])
    mon, hub = make_monitor(tmp_path, monkeypatch)
    mon.poll_games()
    mon.vision_cfg["enabled"] = False
    read = HudState(stage="6-1", hp=5, gold=68, level=8)
    monkeypatch.setattr(mon.hud_reader, "gold_visible", lambda image: True)
    monkeypatch.setattr(mon.hud_reader, "read", lambda image: read)
    for _ in range(2):
        mon._step(FakeGrabber())
    assert hub.snapshot()[1]["view"]["call"]["danger"] and mon._decision_stage == "6-1"
    monkeypatch.setattr(mon.hud_reader, "gold_visible", lambda image: False)
    mon._tick(FakeGrabber())
    assert mon.tracker.active is not None
    mon._feed(None, 110.0, None)
    assert mon.tracker.last_closed is not None

    write_log(log, game_lines(10, 601)[2:], mode="a")
    mon.poll_games()
    mon.republish()
    assert hub.snapshot()[1]["match"] is None and hub.snapshot()[1]["advice"] is None
    write_log(log, game_lines(100, 602)[:2], mode="a")
    mon.poll_games()
    mon.republish()
    state = hub.snapshot()[1]
    assert state["match"]["game_id"] == 602
    assert state["offer"] is state["last_offer"] is state["advice"] is state["view"]["call"] is None
    assert mon._with_known_hp(HudState(stage="2-1")).hp is None  # even if no opening round was visible
    assert mon._decision_stage is None
    # Even the same first stage (a late reconnect) needs its own round decision.
    monkeypatch.setattr(mon.hud_reader, "gold_visible", lambda image: True)
    for _ in range(2):
        mon._step(FakeGrabber())
    rows = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    assert [r["stage"] for r in rows if r["type"] == "decision"] == ["6-1", "6-1"]


def test_a_new_game_without_the_old_end_marker_owns_its_first_frame(tmp_path, monkeypatch):
    from cloudpeak.perceive import HudState

    log = tmp_path / "TFT.log"
    mon, hub = make_monitor(tmp_path, monkeypatch)
    mon.vision_cfg["enabled"] = False
    writes = []
    monkeypatch.setattr(mon.games, "poll", lambda log, stage: writes.append((log.current.game_id, stage)))
    monkeypatch.setattr(mon.hud_reader, "gold_visible", lambda image: True)
    write_log(log, game_lines(10, 601)[:2])
    monkeypatch.setattr(mon.hud_reader, "read", lambda image: HudState(stage="6-1", hp=5, gold=68, level=8))
    mon._step(FakeGrabber())
    assert mon.gold.game == 601 and mon.gold.records[-1]["gold"] == 68

    # TFT.log jumps straight to the next game's credentials. Even without a 1-x HUD, no
    # old HP should fill this read, and a file written now takes 2-1, not the previous 6-1.
    write_log(log, game_lines(100, 602)[:2], mode="a")
    monkeypatch.setattr(mon.hud_reader, "read", lambda image: HudState(stage="2-1", gold=12, level=4))
    mon._step(FakeGrabber())
    state = hub.snapshot()[1]
    assert mon.gold.game == 602 and [r["gold"] for r in mon.gold.records] == [12]
    assert state["match"]["game_id"] == 602 and state["advice"]["stage"] == "2-1"
    assert state["advice"]["hp"] is None and writes[-1] == (602, "2-1")
    monkeypatch.setattr(mon.hud_reader, "read", lambda image: HudState(stage="2-2", gold=19, level=4))
    mon._step(FakeGrabber())
    assert writes[-1] == (602, "2-2") and len(writes) == 3


def test_failed_sync_keeps_the_last_bundle_and_says_so(tmp_path, monkeypatch):
    import cloudpeak.extstats as ext

    cache = tmp_path / "ext"
    real = ext.Fetcher
    monkeypatch.setattr(ext, "CACHE_DIR", cache)
    monkeypatch.setattr(ext, "Fetcher", lambda max_age_s: real(cache, max_age_s, get=lambda p: {"error": "maintenance"}, pause_s=0))
    good = {"comps": [{"id": "1", "units": [], "games": 10, "avg_place": 4.0, "builds": []}], "fetched_at": 1.0}
    mon, hub = make_monitor(tmp_path, monkeypatch)
    mon.bundle = good
    mon._refresh_bundle(0)
    assert mon.bundle is good and mon._sync["state"] == "error"
    assert not any(cache.glob("comps-*.json"))  # the bad document is not cached for the retry
    _, state = hub.snapshot()
    assert state["recommend"]["sync"]["state"] == "error" and state["recommend"]["available"]


def test_bad_bundle_data_does_not_stop_publishing(tmp_path, monkeypatch):
    mon, hub = make_monitor(tmp_path, monkeypatch)
    mon.bundle = {"comps": [{"id": "x", "units": [{"not": "a string"}], "games": 1, "avg_place": 4.0, "builds": []}]}
    mon._tick(FakeGrabber())
    mon.republish()
    _, state = hub.snapshot()
    assert state["capture"]["message"] == "正常" and state["recommend"]["available"] is False
    assert "TypeError" in state["recommend"]["error"]
    rows = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    assert any(r["type"] == "error" and r.get("where") == "recommend" for r in rows)


def test_game_left_alive_is_recorded_with_an_open_placement(tmp_path):
    # a recorded game: the server ended it while you and two others were alive; it used to be skipped
    src, logp, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    write_log(logp, game_lines(10, 900, "TERMINATED_IN_ERROR")[:3])  # in game, no end yet
    src.write_text(json.dumps(eog(900, 1, length=2037, my_hp=56, other_hp=37, third_hp=13)), encoding="utf-8")
    rec, log = GameRecorder(src, logp, out), ClientLog(logp)
    log.poll()
    assert rec.poll(log=log) is None  # a mid-game write is not a result
    write_log(logp, game_lines(10, 900, "TERMINATED_IN_ERROR")[3:], mode="a")
    log.poll()
    row = rec.poll(log=log)
    assert row["placement"] is None and row["placement_range"] == [1, 3] and row["alive"] == 3 and row["me_alive"]
    assert "还活着" in row["placement_note"] and "异常终止" in row["placement_note"]
    assert row["end_reason"] == "end_of_game" and row["end_state"] == "TERMINATED_IN_ERROR" and row["local_source"] == "log-credentials"
    assert (out / "900.json").exists()
    # alone and alive when the player leaves: first
    write_log(logp, game_lines(100, 901), mode="a")
    src.write_text(json.dumps(eog(901, 1, my_hp=20, other_hp=0)), encoding="utf-8")
    log.poll()
    assert rec.poll(log=log)["placement"] == 1
    assert rec.poll(log=log) is None  # nothing new


def test_backfill_records_every_game_the_logs_show(tmp_path):
    src, logp, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    write_log(tmp_path / "TFT-backup-2026.11.20-16.19.32.log", game_lines(10, 700) + game_lines(100, 701))
    write_log(logp, game_lines(10, 702)[:2])  # 702 is still being played
    src.write_text(json.dumps(eog(701, 6, my_hp=-3, other_hp=40)), encoding="utf-8")
    rec = GameRecorder(src, logp, out)
    rows = {r["game_id"]: r for r in rec.backfill()}
    assert set(rows) == {700, 701}
    assert rows[700]["source"] == "client-log" and rows[700]["placement"] is None and rows[700]["length_s"] is not None
    assert rows[701]["source"] == "eog" and rows[701]["placement"] == 6 and rows[701]["end_reason"] == "backfill"
    assert rec.backfill() == []  # idempotent
    assert {g["game_id"] for g in GameRecorder(src, logp, out).games()} == {700, 701}


def test_every_write_is_kept_and_counted(tmp_path):
    src, logp, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    write_log(logp, game_lines(10, 800)[:2])
    alias = {"DA_Ahri19": "DA_19_Ahri", "DA_Camille19": "DA_Camille19"}
    rec, log = GameRecorder(src, logp, out, unit_alias=alias), ClientLog(logp)
    rec.started_at = 0.0  # the monitor was running before these (1970) writes: none is "late"
    log.poll()

    def write(length, my_hp, other_hp, mtime):
        g = eog(800, 1, length=length, my_hp=my_hp, other_hp=other_hp)
        g["statsBlock"]["players"][1]["boardPieces"] = [{"championName": "DA_Ahri19", "starLevel": 2, "itemNames": ["DA_IE", ""]}]
        src.write_text(json.dumps(g), encoding="utf-8")
        os.utime(src, (mtime, mtime))

    write(110, 100, 100, 1_000_000)
    assert rec.poll(log=log, stage="1-4") is None
    assert rec.poll(log=log, stage="1-4") is None  # unchanged file: one stat, nothing new
    write(219, 90, 80, 1_000_100)
    rec.poll(log=log)  # no HUD reading at that moment
    snaps = [json.loads(l) for l in rec.snapshots_path(800).read_text(encoding="utf-8").splitlines()]
    assert [s["write"] for s in snaps] == [1, 2] and snaps[1]["length_s"] == 219
    me, other = snaps[0]["players"]
    assert me["me"] and not other["me"] and snaps[0]["me_slot"] == 0 and snaps[0]["alive"] == 2
    assert other["units"] == [{"id": "DA_19_Ahri", "star": 2, "items": ["DA_IE"], "raw": "DA_Ahri19"}]
    assert ME not in rec.snapshots_path(800).read_text(encoding="utf-8")  # players are keyed by a salted hash
    assert len(me["key"]) == 20 and me["name"] == "me"
    rows = [json.loads(l) for l in rec.writes_path.read_text(encoding="utf-8").splitlines()]
    assert [(r["write"], r["length_s"], r["stage"], r["alive"]) for r in rows] == [(1, 110, "1-4", 2), (2, 219, None, 2)]
    assert rec.last_snapshot["write"] == 2
    # a restarted monitor neither duplicates the write on disk nor loses the count
    rec2 = GameRecorder(src, logp, out, unit_alias=alias)
    assert rec2.poll(stage="2-1") is None and len(rec2.writes(800)) == 2 and rec2.last_snapshot["write"] == 2
    # the player leaves: the index line carries the count and the stage of each write
    write(1500, 30, 0, 1_000_200)
    write_log(logp, game_lines(10, 800)[2:], mode="a")
    log.poll()
    row = rec.poll(log=log, stage="5-6")
    assert row["placement"] == 1 and row["eog_writes"] == 3
    assert row["eog_write_stages"] == ["1-4", None, "5-6"] and row["eog_write_lengths"] == [110, 219, 1500]
    assert rec.last_snapshot is None  # the game is over
    # an old game's last write, already recorded, is not taken for a new write after a restart
    rec3 = GameRecorder(src, logp, out)
    rec3.poll()
    assert len(rec3.writes(800)) == 3


def test_writes_after_the_result_update_the_count_when_the_player_leaves(tmp_path):
    src, logp, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    write_log(logp, game_lines(10, 810)[:2])
    rec, log = GameRecorder(src, logp, out), ClientLog(logp)
    log.poll()
    src.write_text(json.dumps(eog(810, 6, length=900, my_hp=-2, other_hp=50, third_hp=40)), encoding="utf-8")
    os.utime(src, (2_000_000, 2_000_000))
    assert rec.poll(log=log)["placement"] == 6  # out: final at once
    src.write_text(json.dumps(eog(810, 6, length=960, my_hp=-2, other_hp=50, third_hp=0)), encoding="utf-8")
    os.utime(src, (2_000_050, 2_000_050))
    assert rec.poll(log=log) is None  # spectating: the result does not change
    write_log(logp, game_lines(10, 810)[2:], mode="a")
    log.poll()
    row = rec.poll(log=log)
    assert row["placement"] == 6 and row["eog_writes"] == 2 and row["end_reason"] == "end_of_game"
    assert [g["eog_writes"] for g in GameRecorder(src, logp, out).games()] == [2]


def blank_eog(game_id, length=212):
    """The client's start-of-game write (seen 212 s and 107 s in, before 1-1): every health and
    ffaStanding -1, every board empty."""
    players = [{"PUUID": puuid, "ffaStanding": -1, "health": -1, "riotIdGameName": name, "riotIdTagLine": "1", "boardPieces": []}
               for puuid, name in ((ME, "me"), (OTHER, "x"), (THIRD, "y"))]
    return {"gameId": game_id, "queueType": "NORMAL_TFT", "isRanked": False,
            "statsBlock": {"gameLengthSeconds": length, "setCoreName": "TFTSet19", "players": players}}


def test_the_start_of_game_write_is_no_result(tmp_path):
    # read by health alone the start-of-game write had everyone out: it was recorded as a finished game, placement -1
    src, logp, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    write_log(logp, game_lines(10, 950)[:3])  # in game
    rec, log = GameRecorder(src, logp, out), ClientLog(logp)
    log.poll()
    blank = blank_eog(950)
    assert not is_final(blank, ME)
    told = placement_of(blank, ME)
    assert told["placement"] is None and told["me_alive"] is None and "开局" in told["placement_note"]
    src.write_text(json.dumps(blank), encoding="utf-8")
    os.utime(src, (3_000_000, 3_000_000))
    assert rec.poll(log=log) is None and rec.games() == [] and not rec.index_path.exists()
    assert len(rec.writes(950)) == 1  # the write itself is still kept
    # the real end: out in 4th
    src.write_text(json.dumps(eog(950, 4, length=2228, my_hp=-8, other_hp=33)), encoding="utf-8")
    os.utime(src, (3_002_000, 3_002_000))
    row = rec.poll(log=log)
    assert row["placement"] == 4 and row["length_s"] == 2228 and row["eog_writes"] == 2
    # a start-of-game write after the record (a reconnect) does not replace it when the player leaves
    src.write_text(json.dumps(blank_eog(950, length=2240)), encoding="utf-8")
    os.utime(src, (3_002_100, 3_002_100))
    write_log(logp, game_lines(10, 950)[3:], mode="a")
    log.poll()
    assert rec.poll(log=log) is None
    assert [(g["placement"], g["length_s"]) for g in GameRecorder(src, logp, out).games()] == [(4, 2228)]
    # a game left with only the start-of-game write: recorded, without a placement
    write_log(logp, game_lines(100, 951), mode="a")
    src.write_text(json.dumps(blank_eog(951, length=107)), encoding="utf-8")
    os.utime(src, (3_010_000, 3_010_000))
    log.poll()
    row = rec.poll(log=log)
    assert row["game_id"] == 951 and row["placement"] is None and row["placement_range"] is None and "开局" in row["placement_note"]


def test_a_start_brings_stored_matches_up_to_their_recorded_result(tmp_path, monkeypatch):
    # earlier versions stored the start-of-game write as the match (212 s, placements -1, no units) and kept it
    # when the real end was recorded; the next start replaces it. A recorded game the store lacks is not added here.
    from cloudpeak.stats import StatsDB

    out = tmp_path / "games"
    out.mkdir()
    (out / "970.json").write_text(json.dumps(eog(970, 4, length=2228, my_hp=-8, other_hp=33)), encoding="utf-8")
    (out / "971.json").write_text(json.dumps(eog(971, 2, length=1800, my_hp=-1, other_hp=20)), encoding="utf-8")
    rows = [{"game_id": 970, "placement": -1, "alive": 0, "length_s": 212, "final": True, "source": "eog"},
            {"game_id": 970, "placement": 4, "alive": 1, "length_s": 2228, "final": True, "source": "eog"},
            {"game_id": 971, "placement": 2, "alive": 1, "length_s": 1800, "final": True, "source": "eog"}]
    (out / "index.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    db = StatsDB(tmp_path / "stats.db")
    db.add_match("970", "eog", [{"puuid": p, "placement": -1, "is_me": p == ME, "units": []} for p in (ME, OTHER)], length_s=212)
    db.close()
    rec = GameRecorder(tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", out, local_puuid=ME)
    mon, _ = make_monitor(tmp_path, monkeypatch, games=rec)
    mon.backfill_games()
    db = StatsDB(tmp_path / "stats.db")
    try:
        assert db.conn.execute("SELECT length_s FROM matches WHERE match_id = '970'").fetchone() == (2228,)
        assert db.conn.execute("SELECT placement FROM players WHERE match_id = '970' AND is_me = 1").fetchone() == (4,)
        assert db.conn.execute("SELECT COUNT(*) FROM units WHERE match_id = '970'").fetchone() == (1,)
        assert not db.has_match("971")
    finally:
        db.close()
    events = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    refresh = [e for e in events if e["type"] == "stats_refresh"]
    assert [m["match_id"] for m in refresh[0]["matches"]] == ["970"] and not any(e["type"] == "error" for e in events)
    mon.backfill_games()  # nothing left to replace
    events = [json.loads(l) for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    assert sum(e["type"] == "stats_refresh" for e in events) == 1


def test_index_lines_from_the_start_of_game_write_are_no_record(tmp_path):
    # what earlier versions wrote for the start-of-game write: placement -1, nobody alive, no board
    src, logp, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    logp.write_text(("puuid=%s\n" % ME) * 30, encoding="utf-8")
    out.mkdir()
    start = {"placement": -1, "alive": 0, "me_alive": False, "final": True, "source": "eog", "end_reason": "eog_final", "final_board": []}
    rows = [dict(start, game_id=960, length_s=212), dict(start, game_id=960, placement=4, alive=2, length_s=2228,
                                                          end_reason="end_of_game"), dict(start, game_id=961, length_s=107)]
    (out / "index.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    rec = GameRecorder(src, logp, out)
    assert [(g["game_id"], g["placement"]) for g in rec.games()] == [(960, 4)]
    assert rec.result(961) is None  # not recorded yet: its real end is
    src.write_text(json.dumps(eog(961, 2, length=1900, my_hp=-3, other_hp=20)), encoding="utf-8")
    assert rec.poll()["placement"] == 2
    assert {g["game_id"]: g["placement"] for g in GameRecorder(src, logp, out).games()} == {960: 4, 961: 2}



def buy(sec, unit, actor, blocked=False):
    if blocked:
        return (f"{stamp(sec)}TFT: [Client] TFTAudioEventSubsystem: Actor[TFTCharacter_{actor} {{{unit}}}] and "
                "Event[Audio.Event.VO.Unit.Purchase] was blocked by InterruptChannel[AC_VO_Action_Shop]")
    return (f"{stamp(sec)}TFT: [Client] TFTAudioEventSubsystem: Trigger[Audio.Event.VO.Unit.Purchase] "
            f"Actor[TFTCharacter_{actor} {{{unit}}}] Plays Event[A_VO_X_Purchase_Cue] with Interrupt Channel [AC_VO_Action_Shop]")


def star(sec, unit, actor, n, blocked=False):
    if blocked:
        return (f"{stamp(sec)}TFT: [Client] TFTAudioEventSubsystem: Actor[{actor} {{{unit}}}] and "
                f"Event[Audio.Event.VO.Unit.StarUp.{n}Star] was blocked by InterruptChannel[AC_VO_Action_Power]")
    return (f"{stamp(sec)}TFT: [Client] TFTAudioEventSubsystem: Trigger[Audio.Event.VO.Unit.StarUp.{n}Star] "
            f"Actor[{actor} {{{unit}}}] Plays Event[A_VO_X_StarUp_Cue] with Interrupt Channel [AC_VO_Action_Power]")


def phase(sec, name):
    return f"{stamp(sec)}TFT: [Client] TFTPerformanceSubsystem_1: Scheduled phase garbage collection - time since last GC start: [20.0] / Phase[ETFTPhaseType::{name}]"


def screen(sec, node, instance):
    return f"{stamp(sec)}LogUIActionRouter: Display: Applying input config for leaf-most node [{node}_C_{instance}]"


LEDGER_LINES = [
    phase(12, "PlanningDeparture"),
    buy(13, "DA_Neeko19", 1), buy(14, "DA_Neeko19", 2, blocked=True), buy(15, "DA_Neeko19", 3),
    star(15, "DA_Neeko19", "TFTCharacter_1", 2),
    star(15, "DA_Neeko19", "TFTCharacter_1", 2, blocked=True),  # the same star-up seen twice: counted once
    buy(16, "DA_Tristana19", 4), buy(16, "DA_Tristana19", 4),  # one actor, two lines: one purchase
    star(17, "DA_Tristana19", "BP_Tristana_Skin3_C_9", 2),  # skins log another actor class
    buy(18, "DA_SeraphineRisingStar19", 5),
    screen(19, "WB_Carousel_FG", 77), screen(19, "WB_Carousel_FG", 77), screen(20, "WB_ArmoryChoice_Evergreen_PC", 78),
    screen(20, "WB_PromoCarousel_PC", 79),  # the store's promo carousel is not a game screen
    phase(21, "CombatDeparture"), phase(21, "CombatDeparture"),
]


def test_purchase_and_star_up_lines_parse():
    ev = parse_line(buy(13, "DA_Kayn19", 2147427442, blocked=True))
    assert ev.kind == "purchase" and ev.data["unit"] == "DA_Kayn19" and ev.data["actor"] == "TFTCharacter_2147427442" and ev.data["blocked"]
    ev = parse_line(star(1, "DA_Ziggs19", "TFTCharacter_7", 3))
    assert ev.kind == "star_up" and ev.data["star"] == 3
    assert parse_line(f"{stamp(1)}TFT: Trigger[Audio.Event.VO.Unit.Spell] Actor[TFTCharacter_1 {{DA_Zoe19}}] Plays") is None
    assert parse_line(phase(1, "DraftDeparture")).data == {"phase": "DraftDeparture"}


def test_ledger_counts_purchases_star_ups_and_screens(tmp_path):
    path = tmp_path / "TFT.log"
    write_log(path, game_lines(10, 600)[:2] + LEDGER_LINES)
    log = ClientLog(path)
    log.poll()
    alias = {"DA_SeraphineRisingStar19": "DA_Seraphine19_Indie"}
    led = log.current.ledger(alias)
    assert led["units"]["DA_Neeko19"] == {"bought": 3, "star2": 1, "star3": 0, "copies": 3}
    assert led["units"]["DA_Tristana19"] == {"bought": 1, "star2": 1, "star3": 0, "copies": 3}  # 2-star from 1 bought: 3 copies
    assert led["units"]["DA_Seraphine19_Indie"]["bought"] == 1
    assert led["totals"] == {"bought": 5, "star2": 2, "star3": 0} and led["screens"] == {"carousel": 1, "armory": 1}
    assert led["copies_is_upper_bound"] and "上限" in led["copies_note"]
    assert log.phase == "CombatDeparture"
    assert led["combat_ends"] == [next(e["ts"] for e in led["events"] if e.get("phase") == "CombatDeparture")]  # the fight ended once
    kinds = [e["kind"] for e in led["events"]]
    assert kinds.count("phase") == 2 and kinds.count("purchase") == 5
    sera = next(e for e in led["events"] if e.get("raw"))
    assert sera == {"ts": sera["ts"], "kind": "purchase", "unit": "DA_Seraphine19_Indie", "raw": "DA_SeraphineRisingStar19"}
    v = log.current.version
    log.poll()
    assert log.current.version == v  # nothing appended, nothing re-counted


def test_ledger_is_saved_when_the_player_leaves(tmp_path):
    src, logp, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    write_log(logp, game_lines(10, 610)[:2] + LEDGER_LINES + game_lines(10, 610)[2:])
    src.write_text(json.dumps(eog(610, 3, my_hp=0, other_hp=10)), encoding="utf-8")
    rec, log = GameRecorder(src, logp, out), ClientLog(logp)
    log.poll()
    row = rec.poll(log=log)
    assert row["ledger_totals"] == {"bought": 5, "star2": 2, "star3": 0}
    saved = json.loads(rec.ledger_path(610).read_text(encoding="utf-8"))
    assert saved["game_id"] == 610 and saved["units"]["DA_Neeko19"]["copies"] == 3 and len(saved["events"]) == 11


def test_match_state_is_published_and_drives_owned_units(tmp_path, monkeypatch):
    from cloudpeak.models import Champion

    src, logp, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    write_log(logp, game_lines(10, 620)[:2] + LEDGER_LINES)
    g = eog(620, 1, length=300, my_hp=90, other_hp=80)
    g["statsBlock"]["players"][0]["boardPieces"] = [{"championName": "DA_Neeko19", "starLevel": 2, "itemNames": []},
                                                    {"championName": "DA_Kayn19", "starLevel": 1, "itemNames": []}]
    src.write_text(json.dumps(g), encoding="utf-8")
    mon, hub = make_monitor(tmp_path, monkeypatch, games=GameRecorder(src, logp, out))
    mon.clientlog = ClientLog(logp)
    mon.setdata.champions = [Champion(id=u, names={"zh_cn": u}, cost=1) for u in ("DA_Neeko19", "DA_Kayn19", "DA_Tristana19")]
    mon.bundle = {"comps": [{"id": "1", "units": ["DA_Neeko19", "DA_Kayn19"], "games": 10, "avg_place": 4.0, "builds": []}]}
    mon.poll_games()
    mon.republish()
    v1, state = hub.snapshot()
    m = state["match"]
    assert m["game_id"] == 620 and m["log"] and m["phase"] == "CombatDeparture" and m["writes"] == 1
    assert m["me"]["board"][0] == {"id": "DA_Neeko19", "star": 2, "items": []} and len(m["players"]) == 2
    assert m["ledger"]["units"]["DA_Neeko19"]["copies"] == 3 and "events" not in m["ledger"]
    owned = {o["id"]: o for o in state["recommend"]["owned"]}
    assert state["recommend"]["owned_source"] == "clientlog"
    assert owned["DA_Kayn19"]["count"] == 1 and owned["DA_Kayn19"]["board_star"] == 1  # on the board, never bought
    assert state["recommend"]["comps"][0]["owned_units"] == 2
    mon.poll_games()
    mon.republish()
    assert hub.version == v1  # an idle tick does not re-send the panel
    write_log(logp, game_lines(10, 620)[2:], mode="a")
    mon.poll_games()
    mon.republish()
    assert hub.snapshot()[1]["match"] is None  # the player left


SPLIT_GAME = 4242  # synthetic


def _split_logs(tmp_path, finished=True):
    """A game split by a client restart: five buys and a 2-star in a backup, a reconnect and one buy in TFT.log."""
    logs = tmp_path / "Logs"
    logs.mkdir()
    g = SPLIT_GAME
    write_log(logs / "TFT-backup-2026.11.23-13.21.58.log", [
        credentials(10, g), lobby(11, "InGame"), buy(12, "DA_Neeko19", 1), buy(13, "DA_Neeko19", 2),
        buy(14, "DA_Neeko19", 3), star(14, "DA_Neeko19", "TFTCharacter_1", 2), buy(15, "DA_Ekko19", 4), buy(16, "DA_Ekko19", 5)])
    tail = [gsm(230, g), lobby(231, "EndOfGameSummary")] if finished else []
    write_log(logs / "TFT.log", [lobby(200, "Reconnect"), f"{stamp(201)}TFT: Reconnecting to GameId[{g}]",
                                 lobby(202, "InGame"), buy(203, "DA_Akali19", 99)] + tail)
    eogp = logs / "TFTEoGStats.json"
    if finished:
        eogp.write_text(json.dumps(eog(g, 4)), encoding="utf-8")
    return logs, eogp


def _split_monitor(tmp_path, monkeypatch, logs, eogp, sub):
    d = tmp_path / sub
    d.mkdir()
    rec = GameRecorder(eog_path=eogp, log_path=logs / "TFT.log", out_dir=tmp_path / "games", identity_path=tmp_path / "id.json")
    mon, _ = make_monitor(d, monkeypatch, games=rec)
    mon.clientlog = ClientLog(logs / "TFT.log")
    return mon, rec


def _saved_totals(rec):
    return json.loads(rec.ledger_path(SPLIT_GAME).read_text(encoding="utf-8"))["totals"]


def test_a_restarted_coach_keeps_the_merged_ledger_of_a_split_game(tmp_path, monkeypatch):
    logs, eogp = _split_logs(tmp_path)
    mon, rec = _split_monitor(tmp_path, monkeypatch, logs, eogp, "run1")
    mon.backfill_games()
    assert _saved_totals(rec) == {"bought": 6, "star2": 1, "star3": 0}
    lines = rec.index_path.read_text(encoding="utf-8").splitlines()
    mon.poll_games()  # reads TFT.log from 0: hands out the reconnect fragment of the recorded game
    assert _saved_totals(rec) == {"bought": 6, "star2": 1, "star3": 0}
    assert rec.index_path.read_text(encoding="utf-8").splitlines() == lines
    types = [json.loads(l)["type"] for l in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    assert "game_end" not in types
    mon2, rec2 = _split_monitor(tmp_path, monkeypatch, logs, eogp, "run2")
    mon2.backfill_games()
    mon2.poll_games()
    assert [g["ledger_totals"] for g in rec2.games()] == [{"bought": 6, "star2": 1, "star3": 0}]


def test_a_coach_started_after_a_client_restart_keeps_the_first_half_of_the_game(tmp_path, monkeypatch):
    logs, eogp = _split_logs(tmp_path, finished=False)
    mon, rec = _split_monitor(tmp_path, monkeypatch, logs, eogp, "run1")
    mon.backfill_games()
    mon.poll_games()
    assert mon.match.game_id == SPLIT_GAME
    assert mon.match.ledger["totals"] == {"bought": 6, "star2": 1, "star3": 0}
    write_log(logs / "TFT.log", [gsm(230, SPLIT_GAME), lobby(231, "EndOfGameSummary")], mode="a")
    eogp.write_text(json.dumps(eog(SPLIT_GAME, 4)), encoding="utf-8")
    row = mon.poll_games()
    assert row["ledger_totals"] == {"bought": 6, "star2": 1, "star3": 0}
    assert _saved_totals(rec) == {"bought": 6, "star2": 1, "star3": 0}


def test_a_ledger_with_more_events_is_written_over_a_smaller_one(tmp_path):
    logp = tmp_path / "TFT.log"
    write_log(logp, [credentials(10, 77), lobby(11, "InGame"), buy(12, "DA_Neeko19", 1)])
    rec = GameRecorder(tmp_path / "eog.json", logp, tmp_path / "games", identity_path=tmp_path / "id.json")
    log = ClientLog(logp)
    log.poll()
    rec.save_ledger(log.current)
    write_log(logp, [buy(13, "DA_Neeko19", 2)], mode="a")
    log.poll()
    assert rec.save_ledger(log.current)["totals"]["bought"] == 2
    assert json.loads(rec.ledger_path(77).read_text(encoding="utf-8"))["totals"]["bought"] == 2


def test_the_live_feed_passes_a_fresh_hud_stage_to_the_offer_tracker(tmp_path, monkeypatch):
    import time as _time

    from cloudpeak.perceive import HudState

    mon, _ = make_monitor(tmp_path, monkeypatch)
    seen = []
    monkeypatch.setattr(mon.tracker, "update", lambda offer, ts, stage=None: seen.append(stage))
    mon.last_hud, mon._hud_at = HudState(stage="3-2"), _time.time()
    mon._feed(None, 1.0, None)
    mon._hud_at = _time.time() - 60  # stale
    mon._feed(None, 2.0, None)
    assert seen == ["3-2", None]

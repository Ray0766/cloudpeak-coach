"""Regressions from the owner's two test games of 2026-11-26 (timeline
live-20261126-144328): the strip closed and reopened at each game's start, the second record of a game
was logged as another game_end with its augment picks again, a one-look black grab flagged the capture,
and no round had the level read (no decision point, no econ call from the HUD)."""

from __future__ import annotations

import json
import os
from dataclasses import replace

import numpy as np

from cloudpeak.capture import Frame
from cloudpeak.clientlog import ClientLog
from cloudpeak.econ import level_from_hud
from cloudpeak.games import GameRecorder
from cloudpeak.match import MatchState
from cloudpeak.panel import player_out
from cloudpeak.perceive import HudState
from cloudpeak.winutil import WindowInfo

from test_games_live import ME, FakeGrabber, blank_eog, eog, game_lines, make_monitor, write_log
from test_stripwin import FakeStrip, _live

GAME = WindowInfo(hwnd=5, pid=6, title="TFT", cls="UnrealWindow", left=0, top=0, width=3840, height=2160,
                  minimized=False, foreground=True)


GID_1126 = 7_126_001  # synthetic: the game id of the first of the two


def _events(mon):
    return [json.loads(line) for line in mon.timeline.path.read_text(encoding="utf-8").splitlines()]


def _write(src, game, mtime):
    src.write_text(json.dumps(game), encoding="utf-8")
    os.utime(src, (mtime, mtime))


def test_the_start_of_game_write_is_not_the_games_state_and_the_strip_stays_open(tmp_path):
    # 17:42:21 write 1 (every health -1) -> the player read as out -> the strip closed at 17:42:34 and
    # reopened at 17:42:43 after write 2; the same in the second game
    src, logp, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    write_log(logp, game_lines(10, GID_1126)[:3])  # in game
    rec, log = GameRecorder(src, logp, out), ClientLog(logp)
    log.poll()
    match = MatchState()
    _write(src, blank_eog(GID_1126, length=47), 1_795_675_341)
    rec.poll(log=log)
    match.update(log, rec)
    assert len(rec.writes(GID_1126)) == 1  # kept on disk
    assert rec.last_snapshot is None and match.in_game and match.game_id == GID_1126
    content = match.content()
    assert content["me"] is None and not player_out(content)

    strip = FakeStrip()
    mon = _live(tmp_path / "live", strip)
    mon.match, mon._match_content, mon._game_win = match, content, GAME
    for t in range(0, 25):  # 20 s with the start-of-game write as the newest one: never closed
        mon._strip_step(now=1000.0 + t)
    assert ("hide",) not in strip.calls and strip.calls[-1] == ("show", 5)

    early = eog(GID_1126, 1, length=68, my_hp=100, other_hp=100)
    _write(src, early, 1_795_675_361)
    rec.poll(log=log)
    match.update(log, rec)
    assert rec.last_snapshot["write"] == 2 and match.content()["me"]["health"] == 100


def test_the_later_record_of_a_game_supersedes_the_first_and_is_no_new_game(tmp_path, monkeypatch):
    # game 1 was won: the final write (one player left) recorded it at 18:16:04, the player leaving at 18:16:18
    # recorded it again with two more writes; both went to the timeline as game_end with augment_picks added 3
    from cloudpeak.stats import StatsDB

    src, logp, out = tmp_path / "TFTEoGStats.json", tmp_path / "TFT.log", tmp_path / "games"
    gid = GID_1126
    write_log(logp, game_lines(10, gid)[:3])
    rec = GameRecorder(src, logp, out, local_puuid=ME)
    mon, _ = make_monitor(tmp_path, monkeypatch, games=rec)
    mon.clientlog = ClientLog(logp)
    for stage, aug in (("2-1", "DA_PatientStudy"), ("3-2", "DA_Heavenscale19_TheImmortalJourney"), ("4-2", "DA_Royalties")):
        mon.augment_picks.pick(gid, stage, aug, "screen")
    _write(src, eog(gid, 1, length=2070, my_hp=12, other_hp=0), 1_795_677_363)
    first = mon.poll_games()
    assert first["placement"] == 1 and first["end_reason"] == "eog_final" and "supersedes" not in first
    _write(src, eog(gid, 1, length=2075, my_hp=12, other_hp=0), 1_795_677_371)
    write_log(logp, game_lines(10, gid)[3:], mode="a")
    second = mon.poll_games()
    assert second["end_reason"] == "end_of_game" and second["eog_writes"] == 2
    assert second["supersedes"] == {"end_reason": "eog_final", "ended_at": first["ended_at"], "placement": 1, "length_s": 2070}
    games = GameRecorder(src, logp, out).games()
    assert [(g["game_id"], g["length_s"], g["end_reason"]) for g in games] == [(gid, 2075, "end_of_game")]
    events = _events(mon)
    assert [e["type"] for e in events if e["type"] in ("game_end", "game_update", "augment_picks")] == [
        "game_end", "augment_picks", "game_update"]
    update = next(e for e in events if e["type"] == "game_update")
    assert update["supersedes"]["end_reason"] == "eog_final" and update["game_id"] == gid
    db = StatsDB(tmp_path / "stats.db")
    try:
        assert db.conn.execute("SELECT COUNT(*), MAX(length_s) FROM matches").fetchone() == (1, 2075)
        assert db.conn.execute("SELECT COUNT(*) FROM augment_picks").fetchone() == (3,)
    finally:
        db.close()


def test_a_black_look_or_two_is_no_black_capture(tmp_path, monkeypatch):
    # 18:16:13 / 18:16:17 / 18:17:34 ...: "截到黑屏" for one look each, at fades and loading
    mon, _ = make_monitor(tmp_path, monkeypatch)

    class Black:
        def grab(self, win):
            return Frame(image=np.zeros((2160, 3840, 3), np.uint8), ts=1.0, window=win)

    clock = [1000.0]
    monkeypatch.setattr("cloudpeak.live.time.time", lambda: clock[0])
    mon._tick(FakeGrabber())
    assert mon._status["message"] == "正常"
    for t in (1.0, 2.0, 4.9):
        clock[0] = 1000.0 + t
        mon._tick(Black())
        assert mon._status["message"] == "正常" and not mon._status["black"]
    clock[0] = 1006.0
    mon._tick(Black())  # black for capture.black_confirm_s: exclusive fullscreen
    assert mon._status["black"] and mon._status["message"] == "截到黑屏：请把游戏设为无边框窗口"
    clock[0] = 1007.0
    mon._tick(FakeGrabber())
    assert mon._status["message"] == "正常"
    clock[0] = 1008.0
    mon._tick(Black())  # a new run of black starts the wait again
    assert not mon._status["black"]


def test_the_level_comes_from_the_odds_or_the_xp_bar_when_its_label_is_not_read():
    assert level_from_hud([16, 30, 43, 10, 1], None) == 7
    assert level_from_hud(None, [2, 6]) == 3
    assert level_from_hud([45, 33, 20, 2, 0], [4, 20]) == 5
    assert level_from_hud([100, 0, 0, 0, 0], None) is None  # levels 1 and 2 share the row
    assert level_from_hud(None, [10, 68]) is None  # 8 and 9 need the same XP
    assert level_from_hud([45, 33, 20, 2, 0], [2, 6]) is None  # they disagree: no guess
    assert level_from_hud([40, 30, 20, 9, 1], None) is None


def test_a_round_without_the_level_gets_it_from_the_odds_and_a_missing_level_is_said_once(tmp_path, monkeypatch):
    mon, _ = make_monitor(tmp_path, monkeypatch)
    hud = HudState(stage="3-2", gold=30, level=None, xp=[6, 36], odds=[30, 40, 25, 5, 0])
    assert mon._with_level(hud).level == 6
    frame = Frame(image=np.zeros((1080, 1920, 3), np.uint8), ts=1.0, window=GAME)
    for _ in range(2):
        mon._decision_point(mon._with_level(hud), frame)
    assert [e["stage"] for e in _events(mon) if e["type"] == "decision"] == ["3-2"]
    bare = HudState(stage="3-3", gold=30, level=None, xp=None, odds=None)
    for _ in range(12):
        mon._decision_point(mon._with_level(bare), frame)
    partial = [e for e in _events(mon) if e["type"] == "hud_partial"]
    assert len(partial) == 1 and partial[0]["missing"] == ["level"] and partial[0]["stage"] == "3-3"
    # the round still gets its decision point, without the level, after HUD_MISS_READS reads
    level_less = [e for e in _events(mon) if e["type"] == "decision" and e["stage"] == "3-3"]
    assert len(level_less) == 1 and level_less[0]["hud"]["level"] is None and level_less[0]["call"]["kind"] == "none"
    mon._new_game(99)
    for _ in range(5):
        mon._decision_point(replace(bare, stage="2-1"), frame)
    assert sum(e["type"] == "hud_partial" for e in _events(mon)) == 2  # once per game

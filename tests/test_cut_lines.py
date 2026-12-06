"""A file the tool appends JSON lines to whose last write did not finish (the process was ended, the power went) can
end inside a character: its readers keep the lines before it, as they do with any other broken line. Read as UTF-8
the whole file raised UnicodeDecodeError: the demo did not start, and the review page and the recorder's list of
games stopped there."""

import json

import cloudpeak.demo as demo
import cloudpeak.review as review
from cloudpeak.games import GameRecorder, read_lines


def cut_inside_a_character(path, rows):
    """``rows`` as JSON lines, then the start of one more whose text ends after the first byte of 局 (3 bytes)."""
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) + '{"type": "decision", "note": "对局'
    raw = text.encode("utf-8")
    path.write_bytes(raw[:-2])  # 局 is the last character: two of its bytes are lost
    return path


def test_a_line_file_cut_inside_a_character_is_read_up_to_the_cut(tmp_path):
    path = cut_inside_a_character(tmp_path / "a.jsonl", [{"n": 1, "who": "本人"}])
    assert read_lines(path)[0] == '{"n": 1, "who": "本人"}' and len(read_lines(path)) == 2

    timeline = tmp_path / "timeline"
    timeline.mkdir()
    hud = {"stage": "3-2", "gold": 30, "level": 5, "hp": 70, "shop": ["U1", None, None, None, None]}
    rows = [{"type": "decision", "ts": 1.0, "hud": hud}, {"type": "offer_open", "ts": 2.0, "options": [{"id": "", "ocr_text": "符文"}]}]
    cut_inside_a_character(timeline / "live-20261127-000000.jsonl", rows)
    assert [(h.stage, h.gold, h.level) for h in demo.demo_huds(timeline)] == [("3-2", 30, 5)]  # the demo starts
    assert len(demo.demo_offer_steps(type("S", (), {"augment_by_id": lambda self: {}})(), timeline)) == 1
    assert [e["type"] for e in review.load_events(timeline)] == ["decision", "offer_open"]  # the review page

    games = tmp_path / "games"
    games.mkdir()
    cut_inside_a_character(games / "index.jsonl", [{"game_id": 7001, "source": "eog", "final": True, "riot_id": "本人#1", "placement": 3}])
    assert [g["game_id"] for g in GameRecorder(out_dir=games).games()] == [7001]  # the recorder's list of games
    snap = {"write": 1, "length_s": 900, "stage": "3-2", "mtime": 1.0, "players": [{"slot": 0, "name": "本人", "alive": True, "units": []}]}
    cut_inside_a_character(games / "7001.snapshots.jsonl", [snap])
    assert [s["write"] for s in review.load_snapshots(7001, games)] == [1]
    assert [w["write"] for w in GameRecorder(out_dir=games).writes(7001)] == [1]

"""HUD parsing, the shadow advisor rules, review assembly and the review routes."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from cloudpeak.advisor import Call, agreement, agrees, econ_call, infer_action, infer_action_legacy
from cloudpeak.hub import Hub
from cloudpeak.matcher import AugmentMatcher
from cloudpeak.models import Champion, OcrLine
from cloudpeak.perceive import STREAK_ICON, HudState, parse_hud, parse_odds, parse_streak, streak_sign
from cloudpeak.plan import PlanStore
from cloudpeak.review import build_review, load_marks, save_mark
from cloudpeak.server import create_app

W, H = 1920, 1080
CHAMPS = [Champion(id="C_Zoe", names={"zh_cn": "佐伊"}), Champion(id="C_Jhin", names={"zh_cn": "烬"}),
          Champion(id="C_Yunara", names={"zh_cn": "芸阿娜"})]


def at(text, x0, y0, x1, y1):
    return OcrLine(text=text, conf=0.99, box=(x0 * W, y0 * H, x1 * W, y1 * H))


def matcher():
    return AugmentMatcher(CHAMPS, min_len=1)


def test_parse_hud_reads_fields_by_position():
    top = [at("总2-1", 0.383, 0.0, 0.421, 0.032)]
    bottom = [
        at("Lvl.3", 0.178, 0.815, 0.212, 0.843), at("2/6", 0.249, 0.817, 0.266, 0.840), at("8", 0.531, 0.819, 0.542, 0.843),
        at("离子火花", 0.394, 0.912, 0.444, 0.936),  # trait text on a shop card: ignored
        at("芸阿娜", 0.392, 0.967, 0.423, 0.991), at("1", 0.481, 0.973, 0.489, 0.987),
        at("佐伊", 0.497, 0.967, 0.519, 0.993), at("烬", 0.708, 0.967, 0.718, 0.991),
    ]
    right = [at("95", 0.932, 0.323, 0.951, 0.350)] + [at("100", 0.951, y, 0.965, y + 0.015) for y in (0.17, 0.25, 0.41, 0.48)]
    s = parse_hud(top, bottom, right, W, H, matcher())
    assert (s.stage, s.gold, s.level, s.xp, s.hp) == ("2-1", 8, 3, [2, 6], 95)
    assert s.shop == [None, "C_Yunara", "C_Zoe", None, "C_Jhin"] and s.visible


def test_hp_needs_the_player_list_visible():
    # a unit tooltip covers the list: big numbers there must not be taken as HP
    right = [at("30", 0.953, 0.735, 0.968, 0.760), at("45", 0.925, 0.735, 0.946, 0.760)]
    assert parse_hud([], [], right, W, H, matcher()).hp is None


def test_odds_and_other_players_hp():
    bottom = [
        at("Lvl.5", 0.177, 0.815, 0.211, 0.842),
        at("45%33%20%2%", 0.286, 0.819, 0.410, 0.837), at("0%", 0.412, 0.819, 0.435, 0.839),  # bar split in two lines
        at("2", 0.593, 0.811, 0.604, 0.836),  # the streak digit is not read from the band
    ]
    # sorted by HP top to bottom; the local entry (54) is the large one; a dead player's "0" is dropped
    right = [at(t, 0.954, y, 0.966, y + 0.016) for t, y in (("95", 0.176), ("79", 0.250), ("57", 0.324), ("0", 0.700))]
    right.append(at("54", 0.932, 0.546, 0.951, 0.572))
    s = parse_hud([], bottom, right, W, H, matcher())
    assert s.odds == [45, 33, 20, 2, 0] and s.streak is None
    assert s.hp == 54 and s.others_hp == [95, 79, 57]
    # late game: two others left is not enough to trust the local HP, but their HP is still read
    late = parse_hud([], [], [at("52", 0.955, 0.176, 0.966, 0.192), at("37", 0.932, 0.25, 0.951, 0.276)], W, H, matcher())
    assert late.others_hp == [52] and late.hp is None
    # no local entry: a tooltip covers the list
    assert parse_hud([], [], [at("52", 0.955, 0.176, 0.966, 0.192)], W, H, matcher()).others_hp is None


def test_parse_odds():
    assert parse_odds(" 30%  40% ▲ 25%  5%  0%") == [30, 40, 25, 5, 0]
    assert parse_odds("16% 30%  43%10% 1%") == [16, 30, 43, 10, 1]
    assert parse_odds("45%33%20%2%") is None  # a part is missing
    assert parse_odds("45% 33% 20% 2% 9%") is None  # does not add up to 100


def test_streak_sign_and_value():
    import numpy as np

    def frame(bgr):
        img = np.zeros((1080, 1920, 3), np.uint8)
        x0, y0, x1, y1 = STREAK_ICON
        cx, cy = int((x0 + x1) / 2 * 1920), int((y0 + y1) / 2 * 1080)
        img[cy - 8:cy + 8, cx - 6:cx + 6] = bgr  # the flame
        return img

    assert streak_sign(frame((30, 110, 240))) == 1  # orange: winning
    assert streak_sign(frame((230, 140, 40))) == -1  # blue: losing
    assert streak_sign(frame((120, 120, 120))) is None  # grey: no streak icon
    digits = [at("3", 0.593, 0.811, 0.604, 0.836)]
    assert parse_streak(digits, -1) == -3 and parse_streak(digits, 1) == 3
    assert parse_streak(digits, None) is None and parse_streak([at("m", 0.6, 0.81, 0.61, 0.83)], 1) is None


def hud(stage, gold, level, xp=(0, 10), hp=None):
    return HudState(stage=stage, gold=gold, level=level, xp=list(xp), hp=hp)


def test_econ_rules():
    assert econ_call(hud("3-2", 30, 5, (6, 20))).kind == "level"  # behind the curve and 4 buys = 16 gold affordable
    assert econ_call(hud("3-5", 12, 6, (0, 36), hp=15)).kind == "roll"  # critical HP
    assert econ_call(hud("4-2", 64, 7, (0, 68), hp=70)).kind == "roll"  # interest capped late
    save = econ_call(hud("2-2", 23, 4, (2, 10), hp=90))
    assert save.kind == "save" and "20" in save.text
    assert econ_call(hud("1-3", 3, 2)).kind == "none"
    assert econ_call(HudState(stage="2-1")).kind == "none"


def test_action_inference_and_agreement():
    assert infer_action(hud("2-2", 20, 4), hud("2-3", 27, 4)) == "存钱"
    assert infer_action(hud("2-2", 20, 4), hud("2-3", 18, 5)) == "升级"  # 2 XP buys (8 gold), nothing else
    assert infer_action(hud("2-2", 20, 4), hud("2-3", 10, 5)).startswith("升级并搜牌")  # and 7 gold more on the shop
    assert infer_action(hud("2-2", 30, 4), hud("2-3", 12, 4)).startswith("花了")
    assert infer_action(hud("2-2", 30, 4), None) == "未知"
    assert agrees(Call("save", ""), "存钱") is True
    assert agrees(Call("level", ""), "存钱") is False
    assert agrees(Call("none", ""), "存钱") is None


def test_build_review_groups_by_game_and_counts_marks():
    events = [
        {"ts": 1000.0, "time": "t1", "type": "decision", "stage": "3-2", "hud": hud("3-2", 30, 5, (6, 20)).to_dict(), "call": {"kind": "level", "text": "升"}},
        {"ts": 1040.0, "time": "t2", "type": "decision", "stage": "3-3", "hud": hud("3-3", 38, 5).to_dict(), "call": {"kind": "save", "text": "存"}},
        {"ts": 1080.0, "time": "t3", "type": "decision", "stage": "3-5", "hud": hud("3-5", 45, 5).to_dict(), "call": {"kind": "save", "text": "存"}},
        {"ts": 5000.0, "time": "t4", "type": "decision", "stage": "2-1", "hud": hud("2-1", 4, 3).to_dict(), "call": {"kind": "save", "text": "存"}},
    ]
    games = [{"game_id": 9, "ended_at": 1500.0, "length_s": 1200, "placement": 3, "ranked": True}]
    data = build_review(events, games, {"1000.000": "me"})
    unassigned, g = data["games"][0], data["games"][1]  # the open (not yet ended) game is listed first
    assert g["game"]["game_id"] == 9 and unassigned["game"] is None and len(unassigned["points"]) == 1
    first = g["points"][0]
    assert first["action"] == "存钱" and first["agree"] is False and first["mark"] == "me"
    assert g["summary"]["disagree"] == 1 and g["summary"]["me_right"] == 1 and g["summary"]["advice_share"] == 0.0


def test_marks_round_trip(tmp_path):
    path = tmp_path / "marks.json"
    save_mark("1.000", "advice", path)
    save_mark("2.000", "me", path)
    save_mark("1.000", None, path)
    assert load_marks(path) == {"2.000": "me"}


def test_review_routes(tmp_path):
    frames = tmp_path / "frames"
    (frames / "s").mkdir(parents=True)
    (frames / "s" / "a.jpg").write_bytes(b"\xff\xd8\xff")
    (tmp_path / "secret.jpg").write_bytes(b"x")
    marks = {}
    app = create_app(
        hub=Hub(), plan=PlanStore(tmp_path / "p.json", "19"), get_sheets_payload=lambda: {}, valid_comp_ids=set,
        get_review=lambda: {"games": [], "overall": {"points": 0}},
        mark_review=lambda k, v: marks.__setitem__(k, v), frames_dir=frames,
    )
    c = TestClient(app)
    assert c.get("/review").status_code == 200 and c.get("/static/review.js").status_code == 200
    assert c.get("/api/review").json()["overall"]["points"] == 0
    assert c.post("/api/review/mark", json={"key": "1.000", "verdict": "me"}).json() == {"ok": True} and marks == {"1.000": "me"}
    assert c.post("/api/review/mark", json={"key": "1.000", "verdict": "maybe"}).status_code == 400
    assert c.post("/api/review/mark", json={"key": "1", "verdict": "me"}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert c.get("/api/frame", params={"path": str(frames / "s" / "a.jpg")}).status_code == 200
    assert c.get("/api/frame", params={"path": str(tmp_path / "secret.jpg")}).status_code == 404
    assert c.get("/api/frame", params={"path": str(frames / "s" / ".." / ".." / "secret.jpg")}).status_code == 404


def test_review_keeps_shown_and_shadow_points_apart():
    events = [
        {"ts": 10.0, "type": "decision", "stage": "3-2", "hud": hud("3-2", 30, 5).to_dict(), "call": {"kind": "save", "text": "存"}},
        {"ts": 20.0, "type": "decision", "stage": "3-3", "hud": hud("3-3", 40, 5).to_dict(), "call": {"kind": "save", "text": "存"}, "shown": True},
    ]
    data = build_review(events, [], {})
    assert data["overall_shadow"]["points"] == 1 and data["overall_shown"]["points"] == 1
    assert data["games"][0]["advice_shown"] is True


# ------------------------------------------------------------------ roll/level agreement measure (review rec. 4)
def measure_agreement(events, games, blitz, metatft):
    """Re-run the review's agreement count per game: the logged call, the generic table and the comp-aware call.

    The target comp is what the player actually played: the final board matched by unit overlap against the
    bundle comps (econ.classify_board). Returns {game_id: {variant: {inference: agreement summary}}, "_comp": ...}.
    """
    from cloudpeak.econ import classify_board
    from cloudpeak.review import _hud

    out = {}
    decisions = [e for e in events if e.get("type") == "decision" and isinstance(e.get("hud"), dict)]
    for g in games:
        end = g.get("ended_at")
        if not isinstance(end, (int, float)):
            continue
        length = g.get("length_s") if isinstance(g.get("length_s"), (int, float)) else 2400
        points = [e for e in decisions if end - length - 120 <= e["ts"] <= end + 5]  # the review's game window
        board = [u.get("id") for u in g.get("final_board") or [] if isinstance(u, dict)]
        if not points or not board:
            continue
        comp = classify_board(board, blitz, metatft)
        target = {"blitz": comp["blitz"], "metatft": comp["metatft"]}
        huds = [_hud(e["hud"]) for e in points]
        logged = [Call(**{k: v for k, v in (e.get("call") or {}).items() if k in ("kind", "text", "reasons")}) for e in points]
        variants = {"logged": logged, "fixed": [econ_call(h) for h in huds], "comp": [econ_call(h, target) for h in huds]}
        out[g["game_id"]] = {
            name: {inf: agreement(list(zip(huds, calls)), fn) for inf, fn in (("legacy", infer_action_legacy), ("current", infer_action))}
            for name, calls in variants.items()
        }
        out[g["game_id"]]["_comp"] = {k: (comp[k] or {}).get("id") for k in ("blitz", "metatft")} | {"overlap": comp["overlap"]}
    return out


def test_agreement_measure_on_a_synthetic_game():
    reroll = {"id": "c_r", "units": [{"id": u} for u in ("A", "B", "C")], "stats": {"avg_placement": 3.0},
              "strategy": {"type": "roll_5", "level_stage": {"5": "3-2", "6": "4-2"}, "level_rolling_gold": {"5": 30}}}
    huds = [hud("3-2", 49, 5, (0, 20), hp=80), hud("3-3", 59, 5, (2, 20), hp=80), hud("3-5", 70, 5, (4, 20), hp=80),
            hud("3-6", 60, 5, (6, 20), hp=80)]
    events = [{"ts": 1000.0 + i, "type": "decision", "hud": h.to_dict(), "call": econ_call(h).to_dict()} for i, h in enumerate(huds)]
    games = [{"game_id": 1, "ended_at": 1100.0, "length_s": 600, "final_board": [{"id": u} for u in ("A", "B", "C")]}]
    m = measure_agreement(events, games, {"comps": [reroll]}, None)[1]
    assert m["_comp"]["blitz"] == "c_r"
    # the player saved at 49, saved at 59 (59 -> 70 is one income), then rolled at 70: the reroll plan
    # (slow roll above 50 from 3-2) agrees twice, the generic table (level 6 at 3-2) never
    assert m["fixed"]["current"]["agree"] == 0 and m["comp"]["current"]["agree"] == 2
    assert m["comp"]["current"]["compared"] == m["fixed"]["current"]["compared"] == 3
    assert m["logged"]["legacy"]["disagree_by_call"] == {"level": 3}


def test_agreement_measure_on_the_local_recordings():
    """The real comparison (logs/timeline + logs/games + the bundles). Skips when the local data is absent.

    Run with -s to print the table. 2026-11-24, a recorded game of 2026-11-21 (K/DA reroll, 1st): logged call 5/22 agree
    (16 of 17 disagreements 'level'), generic table re-run 6/22, comp-aware (Blitz roll_5) 11/22.
    """
    import pytest

    from cloudpeak.blitz import load_blitz
    from cloudpeak.extstats import load_bundle
    from cloudpeak.games import GameRecorder
    from cloudpeak.review import load_events

    # the checkout's own recordings, read by path (the suite's home is a temp folder: tests/conftest.py)
    real = Path(__file__).resolve().parents[1]
    ext = real / "data" / "ext"
    events, blitz, metatft = load_events(real / "logs" / "timeline"), load_blitz("19", ext / "blitz"), load_bundle("19", ext / "metatft")
    if not events or not (blitz or metatft):
        pytest.skip("no local timeline or bundle")
    result = measure_agreement(events, GameRecorder(out_dir=real / "logs" / "games").games(), blitz, metatft)
    if not result:
        pytest.skip("no recorded game with both decision points and a final board")
    for gid, m in result.items():
        print(gid, m["_comp"])
        for name in ("logged", "fixed", "comp"):
            for inf in ("legacy", "current"):
                a = m[name][inf]
                print(f"  {name:6s} {inf:7s} compared {a['compared']} agree {a['agree']} disagree {a['disagree']} {a['disagree_by_call']}")
        assert m["comp"]["current"]["compared"] > 0



def test_the_frame_route_checks_the_path_as_text_before_touching_the_file_system(tmp_path, monkeypatch):
    import pathlib

    frames = tmp_path / "frames"
    (frames / "s").mkdir(parents=True)
    (frames / "s" / "a.jpg").write_bytes(b"\xff\xd8\xff")
    app = create_app(hub=Hub(), plan=PlanStore(tmp_path / "p.json", "19"), get_sheets_payload=lambda: {}, valid_comp_ids=set,
                     frames_dir=frames)
    c = TestClient(app)
    touched = []
    real = pathlib.Path.resolve

    def spy(self, *a, **k):
        touched.append(str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "resolve", spy)
    for bad in (r"\192.0.2.7\share\x.jpg", "//192.0.2.7/share/x.jpg", r"\?\UNC\192.0.2.7\share\x.jpg", r"\.\pipe\x.jpg",
                "Z:" + str(frames / "s" / "a.jpg")[2:], "s/a.jpg", str(frames / "s" / ".." / ".." / "x.jpg")):
        assert c.get("/api/frame", params={"path": bad}).status_code == 404, bad
    assert not any("192.0.2.7" in t or t.startswith("\\\\") for t in touched), touched
    assert c.get("/api/frame", params={"path": str(frames / "s" / "a.jpg")}).status_code == 200
    # a page on another site may not embed the screenshots
    assert c.get("/api/frame", params={"path": str(frames / "s" / "a.jpg")}, headers={"sec-fetch-site": "cross-site"}).status_code == 403

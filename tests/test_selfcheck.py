"""The patch-day self-check (python -m cloudpeak selfcheck): every reading on one frame, item by item, with
where it looked; its exit code, its JSON, its folder table and its annotated image. Synthetic screens only:
the OCR is a fake that returns the lines of the scene coded in the frame's first pixel."""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

import cloudpeak.selfcheck as sc
from cloudpeak.cli import build_parser
from cloudpeak.config import DEFAULTS
from cloudpeak.models import Augment, Champion, OcrLine, SetData
from cloudpeak.perceive import BOTTOM_ROI, RIGHT_ROI, TOP_ROI, HudReader
from cloudpeak.vision import ARMORY_ROI

WHERE = {"level": (0.177, 0.814, 0.213, 0.843), "xp": (0.244, 0.817, 0.266, 0.840), "odds": (0.286, 0.819, 0.435, 0.839),
         "gold": (0.526, 0.819, 0.549, 0.844), "shop": (0.497, 0.967, 0.519, 0.993)}
FULL = {"gold": "30", "level": "Lvl.6", "xp": "6/36", "odds": "30%40%25%5%0%", "shop": "佐伊"}
LIVE = {"list": True, "streak": 2, "marks": 2}  # the player list, a win streak of 2, two players marked
SCENES = [
    {"stage": "3-2", "bar": FULL, **LIVE},  # 0 planning
    {"stage": "3-2", "bar": {**FULL, "level": "等级 6"}, **LIVE},  # 1 another label
    {"stage": "3-2", "bar": {**FULL, "level": "???"}, **LIVE},  # 2 the badge unreadable: from the bars
    {"stage": "3-2", "bar": {"gold": "30", "level": "???", "odds": "40%30%20%9%1%", "shop": "佐伊"}, **LIVE},  # 3 no level at all
    {"stage": "2-4", "bar": {}, "list": True},  # 4 a carousel: the top bar only
    {"stage": None, "bar": {}, "list": False},  # 5 nothing
    {"stage": "3-2", "bar": {}, **LIVE, "offer": ["高级贷款", "志存高远", "双排"]},  # 6 an augment offer
    {"stage": "4-7", "bar": {}, "list": True, "armory": ["无尽之刃", "蓝霸符"]},  # 7 the armory
    {"stage": "3-2", "bar": FULL, "list": True},  # 8 planning, but no streak flame and nobody marked
    {"stage": "3-2", "bar": FULL, "list": False, "streak": 2},  # 9 a tooltip over the player list
    {"stage": "3-2", "bar": {**FULL, "level": "Lvl.9"}, **LIVE},  # 10 the badge misread, both bars on level 6
    {"stage": "3-2", "bar": {"gold": "30", "level": "Lvl.7", "odds": "30%40%25%5%0%", "shop": "佐伊"}, **LIVE},  # 11 one bar against the badge
]


class SceneOcr:
    def read(self, image, roi, target_height):
        h, w = image.shape[:2]
        scene = SCENES[int(image[0, 0, 0])]

        def at(text, x0, y0, x1, y1):
            return OcrLine(text=text, conf=0.99, box=(x0 * w, y0 * h, x1 * w, y1 * h))

        roi = tuple(roi)
        if roi == TOP_ROI:
            return [at(scene["stage"], 0.397, 0.005, 0.418, 0.030)] if scene["stage"] else []
        if roi == BOTTOM_ROI:
            return [at(text, *WHERE[key]) for key, text in scene["bar"].items()]
        if roi == RIGHT_ROI and scene["list"]:
            return [at("80", 0.932, 0.323, 0.951, 0.350)] + [at(str(hp), 0.951, y, 0.965, y + 0.015) for hp, y in ((95, 0.17), (90, 0.25), (72, 0.41), (60, 0.48))]
        if roi == tuple(DEFAULTS["ocr"]["roi"]) and scene.get("offer"):
            return [at(name, cx - 0.05, 0.49, cx + 0.05, 0.52) for name, cx in zip(scene["offer"], (0.27, 0.50, 0.73))]
        if roi == (0.0, 0.0, 1.0, 1.0) and scene.get("streak") and w < 300:  # the streak digit, read alone (the badge's crop is wider)
            return [at(str(scene["streak"]), 0.2, 0.2, 0.6, 0.8)]
        if roi == ARMORY_ROI and scene.get("armory"):
            return [at("选择一个", 0.47, 0.775, 0.53, 0.795)] + [at(name, cx - 0.03, 0.905, cx + 0.03, 0.93) for name, cx in zip(scene["armory"], (0.31, 0.44))]
        return []


@pytest.fixture(autouse=True)
def client_files_dir(tmp_path, monkeypatch):
    """The client's two files are looked for in an empty folder of the test's, never on this machine."""
    folder = tmp_path / "client-logs"
    folder.mkdir()
    monkeypatch.setattr(sc, "client_paths", lambda: (folder / "TFT.log", folder / "TFTEoGStats.json"))
    return folder


def frame(scene: int, w: int = 1920, h: int = 1080) -> np.ndarray:
    image = np.zeros((h, w, 3), np.uint8)
    image[0, 0, 0] = scene
    return image


@pytest.fixture
def checker(monkeypatch):
    from cloudpeak.models import Item

    setdata = SetData(set_key="19", champions=[Champion(id="C_Zoe", names={"zh_cn": "佐伊"}, cost=1)],
                      augments=[Augment(id=f"A{i}", names={"zh_cn": n}) for i, n in enumerate(["高级贷款", "志存高远", "双排"])],
                      items=[Item(id="I_IE", names={"zh_cn": "无尽之刃"}), Item(id="I_BB", names={"zh_cn": "蓝霸符"})])
    monkeypatch.setattr(HudReader, "coin_score", lambda self, image: 0.97 if "gold" in SCENES[int(image[0, 0, 0])]["bar"] else 0.31)
    monkeypatch.setattr("cloudpeak.perceive.streak_sign", lambda image: 1 if SCENES[int(image[0, 0, 0])].get("streak") else None)
    real_marks = sc.V.read_opponent_marks

    def marks(image, right_lines=None):  # the marks are pixels: the scene says how many players carry one
        res = {k: v for k, v in real_marks(image, right_lines).items() if k != "icon_missing"}  # as if the icon were synced
        n = SCENES[int(image[0, 0, 0])].get("marks", 0)
        return {**res, "value": [{"y": 0.2 + 0.1 * i, "score": 0.97, "hp": hp, "name": f"玩家{i}"} for i, hp in zip(range(n), (95, 90))]}

    monkeypatch.setattr(sc.V, "read_opponent_marks", marks)
    return sc.Checker(copy.deepcopy(DEFAULTS), setdata, ocr=SceneOcr(), icons=False)


def by_key(result):
    return {c["key"]: c for c in result["checks"]}


def test_a_planning_frame_reads_every_hud_number_and_says_where_it_looked(checker):
    r = checker.check(frame(0))
    c = by_key(r)
    assert r["scene"] == "hud" and r["ok"] and r["missing"] == [] and r["aspect_ok"]
    assert {k: c[k]["value"] for k in ("stage", "gold", "level", "xp", "odds", "hp")} == {
        "stage": "3-2", "gold": 30, "level": 6, "xp": [6, 36], "odds": [30, 40, 25, 5, 0], "hp": 80}
    assert all(c[k]["status"] == "ok" for k in ("stage", "gold", "level", "xp", "odds", "shop", "hp", "bench"))
    assert c["shop"]["text"] == "空、空、佐伊、空、空" and c["offer"]["status"] == "absent" and c["armory"]["status"] == "absent"
    assert c["augments"]["status"] == "skipped" and "icons sync" in c["augments"]["detail"]  # no icon cache in this test
    # the level: the badge's text and what the two bars say
    assert "徽标处的文字「Lvl.6」" in c["level"]["detail"] and "经验条 6/36 对应 6 级" in c["level"]["detail"] and "概率条对应 6 级" in c["level"]["detail"]
    assert "金币图标匹配 0.97（门槛 0.80）" in c["gold"]["detail"] and "其他玩家血量 95 90 72 60" in c["hp"]["detail"]
    # where: fractions of the frame and pixels of this frame
    assert c["level"]["box"] == [0.16, 0.8, 0.235, 0.865] and c["level"]["px"] == [307, 864, 451, 934]
    big = by_key(checker.check(frame(0, 3840, 2160)))
    assert big["level"]["px"] == [614, 1728, 902, 1868] and big["level"]["value"] == 6
    assert c["streak"]["text"] == "连胜 2" and "橙色（连胜）" in c["streak"]["detail"]
    assert c["marks"]["text"] == "2 人（血量 95、90）" and "玩家" not in json.dumps(r["checks"][-2], ensure_ascii=False).replace("其他玩家", "")  # by HP, no names
    # a streak is expected from 2-2 on: a frame without its flame says so
    bare = checker.check(frame(8))
    assert bare["missing"] == ["streak"] and not bare["ok"] and "没亮" in by_key(bare)["streak"]["detail"]
    # nobody marked: one frame cannot tell planning from a fight (where the marks are gone), so it is a miss
    # only when the user says the frame is a planning frame
    assert by_key(bare)["marks"]["status"] == "absent" and "--expect planning" in by_key(bare)["marks"]["detail"]
    told = checker.check(frame(8), expect="planning")
    assert told["missing"] == ["streak", "marks"] and "图标可能换了" in by_key(told)["marks"]["detail"]


def test_without_the_hud_icons_the_gold_and_the_marks_say_what_to_run(checker, monkeypatch):
    """An install from before setup fetched the client's coin and swords icons: no gold and no marks are read,
    and the report names the missing file and the command instead of blaming a popup or a changed icon."""
    monkeypatch.setattr(HudReader, "coin_score", lambda self, image: None)
    monkeypatch.setattr(sc.V, "read_opponent_marks", lambda image, right_lines=None: {"value": None, "list_visible": True, "icon_missing": True})
    c = by_key(checker.check(frame(0), expect="planning"))
    assert c["gold"]["value"] is None and "coins.png" in c["gold"]["detail"] and "icons sync" in c["gold"]["detail"]
    assert c["marks"]["status"] == "missing" and "swords.png" in c["marks"]["detail"] and "icons sync" in c["marks"]["detail"]


def test_the_level_under_another_label_from_the_bars_or_not_at_all(checker):
    other = by_key(checker.check(frame(1)))["level"]
    assert (other["status"], other["value"]) == ("ok", 6) and "徽标处的文字「等级 6」" in other["detail"]
    derived = by_key(checker.check(frame(2)))["level"]
    assert (derived["status"], derived["value"], derived["text"]) == ("derived", 6, "6（由概率条和经验条得出）")
    assert "徽标处的文字「???」" in derived["detail"]
    r = checker.check(frame(3))
    c = by_key(r)
    assert c["level"]["status"] == "missing" and c["xp"]["status"] == "missing" and "level" in r["missing"] and not r["ok"]
    assert c["odds"]["status"] == "ok" and "不在概率表里" in c["odds"]["warn"]  # read, but no row of the table
    assert any("概率条" in w for w in r["warnings"])
    # the badge against the bars: which side was taken, and that a set's tables may have changed
    misread = by_key(checker.check(frame(10)))["level"]
    assert (misread["status"], misread["value"]) == ("derived", 6) and "徽标处的文字「Lvl.9」" in misread["detail"]
    assert misread["warn"].startswith("徽标读成 9，和经验条 / 概率条对不上，取了两条指向的等级") and "econ.XP_TO_NEXT" in misread["warn"]
    one = by_key(checker.check(frame(11)))["level"]
    assert (one["status"], one["value"]) == ("ok", 7) and one["warn"].startswith("徽标读成 7，和经验条 / 概率条对不上，以徽标为准")


def test_only_what_the_scene_shows_is_expected(checker):
    carousel = checker.check(frame(4))
    assert carousel["scene"] == "stage_only" and carousel["missing"] == []
    assert by_key(carousel)["gold"]["status"] == "absent" and "图标没认出" in by_key(carousel)["gold"]["detail"]
    # ... but a frame with nothing of the bottom bar is no pass: a client update that moved the bar looks the same
    assert carousel["verdict"] == "unjudged" and not carousel["ok"] and by_key(carousel)["bench"]["status"] == "ok"
    assert sc.render(carousel, "x")[-1].startswith("结论：没法判断：只读到 3 项（阶段、血量、装备栏），底栏的读数") and "--expect planning" in sc.render(carousel, "x")[-1]
    nothing = checker.check(frame(5))
    # a black frame: ten dark slots are no item bench when nothing else was read
    assert nothing["scene"] == "none" and nothing["missing"] == [] and nothing["read"] == [] and nothing["verdict"] == "nothing" and not nothing["ok"]
    assert by_key(nothing)["bench"]["status"] == "absent" and "黑画面也是这样" in by_key(nothing)["bench"]["detail"]
    assert sc.render(nothing, "x")[-1].startswith("结论：一个读数都没读到")
    told = checker.check(frame(5), expect="planning")  # the user says it is a planning frame: all of the bar is expected
    assert {"stage", "gold", "level", "xp", "odds", "shop", "hp"} <= set(told["missing"]) and not told["ok"]
    offer = checker.check(frame(6))
    assert offer["scene"] == "offer" and by_key(offer)["offer"]["value"] == ["A0", "A1", "A2"] and offer["missing"] == []
    assert offer["verdict"] == "ok" and "底栏不在这张画面上（三选一盖着），它的读数没查" in sc.render(offer, "x")[-1]
    assert by_key(offer)["offer"]["text"] == "高级贷款、志存高远、双排"
    assert by_key(checker.check(frame(4), expect="offer"))["offer"]["status"] == "missing"
    armory = by_key(checker.check(frame(7)))["armory"]
    assert armory["status"] == "ok" and armory["text"] == "无尽之刃、蓝霸符"
    assert by_key(checker.check(frame(4), expect="armory"))["armory"]["status"] == "missing"


def test_a_frame_that_is_not_16_9_is_said(checker):
    r = checker.check(frame(0, 1920, 1200))
    assert not r["aspect_ok"] and "不是 16:9" in r["warnings"][0]
    assert "不是 16:9" in "\n".join(sc.render(r, "x"))


def test_a_bench_reading_says_how_well_the_reader_names_items(checker, monkeypatch):
    checker.item_tm = {"I_IE": np.zeros((35, 35, 3), np.uint8)}  # an icon cache (its pixels do not matter here)
    slots = [{"slot": 1, "empty": False, "id": "I_IE", "name": "无尽之刃"}] + [{"slot": k, "empty": True, "id": None, "name": None} for k in range(2, 11)]
    monkeypatch.setattr(sc.V, "read_item_bench", lambda image, templates=None, names=None: {"value": slots, "confidence": 0.9})
    c = by_key(checker.check(frame(0)))["bench"]
    assert c["status"] == "ok" and c["text"] == "1 件：无尽之刃" and not c["warn"]
    assert c["detail"] == sc.BENCH_MEASURED and "散件 281/281" in c["detail"] and "没有一格认成别的装备" in c["detail"]
    # a past measurement on the saved frames, not this reading's verdict, and how few items the slots are
    assert "上次实测" in c["detail"] and "不是这一次读数的结论" in c["detail"] and "散件 31、成装 13、其余 15" in c["detail"]


def test_a_folder_says_the_bench_measurement_once_under_its_table(checker, monkeypatch, tmp_path):
    checker.item_tm = {"I_IE": np.zeros((35, 35, 3), np.uint8)}
    slots = [{"slot": 1, "empty": False, "id": "I_IE", "name": "无尽之刃"}] + [{"slot": k, "empty": True, "id": None, "name": None} for k in range(2, 11)]
    monkeypatch.setattr(sc.V, "read_item_bench", lambda image, templates=None, names=None: {"value": slots, "confidence": 0.9})
    for k in range(3):
        _save(tmp_path / "frames" / f"f{k}.png", frame(0))
    out: list[str] = []
    assert sc.run(str(tmp_path / "frames"), checker.cfg, None, say=out.append, checker=checker) == 0
    assert sum(sc.BENCH_MEASURED in line for line in out) == 1 and "装备栏的" + sc.BENCH_MEASURED in out
    out.clear()
    assert sc.run(str(tmp_path / "frames"), checker.cfg, None, as_json=True, say=out.append, checker=checker) == 0
    data = json.loads(out[-1])
    assert data["summary"]["bench_measured"] == sc.BENCH_MEASURED
    assert [by_key(r)["bench"]["detail"] for r in data["frames"].values()] == ["", "", ""]


def test_the_report_names_each_reading_and_its_place(checker):
    text = "\n".join(sc.render(checker.check(frame(0)), "shot.jpg"))
    assert text.startswith("补丁日自检：shot.jpg（1920x1080）\n画面：备战 / 战斗（底栏在）")
    assert "[读到] 等级：6" in text and "[读到] 金币：30" in text and "[不在画面] 海克斯三选一" in text and "[读到] 连胜/连败：连胜 2" in text
    assert "看的是 x 16.0–23.5% y 80.0–86.5%（像素 307,864–451,934）" in text
    # (this test has no icon cache: the bench is read as occupied slots only, and the report says so)
    assert "        注意：没有装备图标缓存，只看得出有几件" in text
    assert text.splitlines()[-1] == "结论：10 项读到，没有该读到却没读到的（有注意事项，见上）"
    bare = "\n".join(sc.render(checker.check(frame(8), expect="planning"), "x"))
    assert bare.splitlines()[1] == "画面：备战 / 战斗（底栏在）；按 --expect planning 检查"
    assert "[没读到] 连胜/连败" in bare and bare.splitlines()[-1] == "结论：8 项读到，2 项该读到却没读到：连胜/连败、对手标记"
    told = "\n".join(sc.render(checker.check(frame(5), expect="planning"), "x"))
    assert told.splitlines()[-1].startswith("结论：0 项读到，7 项该读到却没读到：阶段、金币、等级、经验、概率条、商店、血量")
    # the player list under a tooltip (no HP column read): the HP is not expected of such a frame
    assert "列表被挡住" in "\n".join(sc.render(checker.check(frame(9)), "x")) and checker.check(frame(9))["missing"] == []


def _save(path, image):
    sc.write_image(path, image)
    return path


def test_the_command_on_an_image_a_folder_and_without_a_game(checker, tmp_path, monkeypatch):
    cfg = checker.cfg
    out: list[str] = []
    good = _save(tmp_path / "frames" / "planning.png", frame(1))
    _save(tmp_path / "frames" / "carousel.png", frame(4))
    _save(tmp_path / "frames" / "中文名.png", frame(3))  # a non-ASCII path
    # one image, as JSON, with the annotated copy
    marked = tmp_path / "out" / "marked.png"
    code = sc.run(str(good), cfg, None, as_json=True, annotate_to=str(marked), say=out.append, checker=checker)
    data = json.loads(out[-1])
    assert code == 0 and data["ok"] and data["missing"] == [] and data["annotated"] == str(marked) and data["image"] == str(good)
    assert {c["key"] for c in data["checks"]} == {"stage", "gold", "level", "xp", "odds", "shop", "hp", "streak", "offer", "augments", "bench", "marks", "armory"}
    drawn = sc.read_image(marked)
    assert drawn.shape == (1080, 1920, 3) and drawn.any()  # the boxes are drawn on a black frame
    # a folder: one line per frame, a table per reading, and the readings that never read where expected
    out.clear()
    code = sc.run(str(tmp_path / "frames"), cfg, None, say=out.append, checker=checker, annotate_to=str(tmp_path / "marked"))
    text = "\n".join(out)
    assert code == 0 and "planning.png: 备战 / 战斗（底栏在），读到" in text and "carousel.png: 只有顶栏" in text
    assert "中文名.png: 备战 / 战斗（底栏在），读到" in text and "没读到：等级、经验" in text
    assert "结论：该读到的读数都至少在一张帧上读到了" in text  # the level is read on planning.png
    out.clear()
    assert sc.run(str(tmp_path / "frames" / "中文名.png"), cfg, None, say=out.append, checker=checker) == 1
    assert out[-1] == "结论：8 项读到，2 项该读到却没读到：等级、经验"
    assert sorted(p.name for p in (tmp_path / "marked").iterdir()) == ["carousel.png", "planning.png", "中文名.png"]
    summary = sc.summarize({"a": checker.check(frame(1)), "b": checker.check(frame(3)), "c": checker.check(frame(2))})
    assert summary["readings"]["level"] == {"name": "等级", "read": 2, "derived": 1, "expected": 3, "missing_on": ["b"]}
    assert summary["dead"] == [] and summary["ok"] and summary["scenes"] == {"hud": 3}
    only = sc.summarize({"b": checker.check(frame(3))})
    assert only["dead"] == ["level", "xp"] and not only["ok"]
    assert "结论：有读数在该读到的帧上一次都没读到：等级、经验" in "\n".join(sc.render_summary(only))
    assert summary["verdict"] == "ok" and summary["unjudged"] == ["offer", "augments", "armory"]
    assert sc.render_summary(summary)[-1] == "结论：该读到的读数都至少在一张帧上读到了；没有一张帧能判断的：海克斯三选一、已选海克斯、军械库"
    # no pass without a judged bottom bar: one frame of the top bar alone, a black one, a folder of such frames
    carousel = _save(tmp_path / "bare" / "carousel.png", frame(4))
    black = _save(tmp_path / "bare" / "black.png", frame(5))
    out.clear()
    assert sc.run(str(carousel), cfg, None, say=out.append, checker=checker) == 2 and out[-1].startswith("结论：没法判断")
    assert sc.run(str(black), cfg, None, say=out.append, checker=checker) == 1 and out[-1].startswith("结论：一个读数都没读到")
    assert sc.run(str(tmp_path / "bare"), cfg, None, say=out.append, checker=checker) == 2
    assert out[-1].startswith("结论：没法判断：没有一张帧读到底栏的任何一项")
    bare = sc.summarize({"a": checker.check(frame(4)), "b": checker.check(frame(5))})
    assert bare["verdict"] == "unjudged" and not bare["ok"] and bare["dead"] == [] and set(sc.BAR_KEYS) <= set(bare["unjudged"])
    assert sc.summarize({"b": checker.check(frame(5))})["verdict"] == "nothing"
    # told what the frames are, the same folder is judged: every reading of the bar is a miss
    assert sc.run(str(tmp_path / "bare"), cfg, None, say=out.append, checker=checker, expect="planning") == 1
    assert sc.run(str(carousel), cfg, None, say=out.append, checker=checker, expect="planning") == 1
    # could not run: no such path, an empty folder, no game window
    (tmp_path / "empty").mkdir()
    assert sc.run(str(tmp_path / "nope.png"), cfg, None, say=out.append, checker=checker) == 2
    assert sc.run(str(tmp_path / "empty"), cfg, None, say=out.append, checker=checker) == 2
    monkeypatch.setattr("cloudpeak.winutil.find_game_window", lambda *a, **k: None)
    assert sc.run(None, cfg, None, say=out.append, checker=checker) == 2 and "未找到云顶窗口" in out[-1]


def test_a_file_that_is_no_image_is_said_and_a_folder_goes_on_without_it(checker, tmp_path):
    cfg = checker.cfg
    out: list[str] = []
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "zero.png").write_bytes(b"")  # an empty file
    (bad / "text.jpg").write_text("not an image", encoding="utf-8")
    whole = _save(tmp_path / "whole.png", frame(0)).read_bytes()
    (bad / "cut.png").write_bytes(whole[: len(whole) // 3])  # a frame the live loop is still writing
    for name in ("zero.png", "text.jpg", "cut.png"):
        with pytest.raises(ValueError, match="无法解码图片"):
            sc.read_image(bad / name)
        out.clear()
        assert sc.run(str(bad / name), cfg, None, say=out.append, checker=checker) == 2  # could not run: no traceback
        assert len(out) == 1 and out[0].startswith("无法解码图片：") and out[0].endswith("（不是图片，或文件不完整）")
    # a folder of nothing but such files: could not run
    out.clear()
    assert sc.run(str(bad), cfg, None, say=out.append, checker=checker) == 2 and out[-1].startswith("目录里没有一张能解码的图片")
    # with a good frame among them: the bad ones are skipped and listed, the good one decides
    _save(bad / "planning.png", frame(0))
    out.clear()
    assert sc.run(str(bad), cfg, None, say=out.append, checker=checker) == 0
    text = "\n".join(out)
    assert "cut.png: 无法解码，跳过" in text and "planning.png: 备战 / 战斗（底栏在），读到" in text
    assert "跳过 3 个解不开的文件（不是图片，或还没写完）：cut.png、text.jpg、zero.png" in text and "共 1 张" in text
    out.clear()
    assert sc.run(str(bad), cfg, None, as_json=True, say=out.append, checker=checker) == 0
    data = json.loads(out[-1])
    assert data["summary"]["skipped"] == ["cut.png", "text.jpg", "zero.png"] and list(data["frames"]) == ["planning.png"]
    # a frame too small to be a game frame: said, no reader run on it (a 1x1 image stopped the bench reader)
    for w, h in ((1, 1), (10, 10), (320, 180)):
        r = checker.check(np.zeros((h, w, 3), np.uint8))
        assert r["verdict"] == "nothing" and r["read"] == [] and len(r["checks"]) == 13 and all(c["status"] == "absent" for c in r["checks"])
        assert f"画面只有 {w}x{h}" in "\n".join(sc.render(r, "x"))
    tiny = _save(tmp_path / "tiny.png", np.zeros((1, 1, 3), np.uint8))
    assert sc.run(str(tiny), cfg, None, say=out.append, checker=checker) == 1 and out[-1] == "结论：没有检查：画面太小，不是对局画面"
    assert checker.check(frame(0, 1280, 720))["verdict"] == "ok"  # the smallest size the readers were run on is checked as ever


def test_the_clients_two_files_are_read_with_the_panels_readers(client_files_dir, checker, tmp_path):
    from test_games_live import ME, buy, credentials, eog, lobby, phase, stamp, write_log
    from cloudpeak.clientlog import parse_log_ts

    log, stats = sc.client_paths()
    t0 = parse_log_ts(stamp(0))
    # neither file: said; a miss only when a game is on screen
    rows = {r["key"]: r for r in sc.client_files(log, stats, now=t0)}
    assert rows["log"]["status"] == rows["eog"]["status"] == "skipped" and rows["log"]["text"] == "没找到" and rows["log"]["status_text"] == "没法查"
    assert [r["status"] for r in sc.client_files(log, stats, game_on=True, now=t0)] == ["missing", "missing"]
    # a game in progress in the log, a write in the end-of-game file
    write_log(log, ["Log file open, 11/24/26 00:23:18", credentials(10, 4242), lobby(11, "InGame"), phase(40, "PlanningDeparture"),
                    buy(50, "DA_Kayn19", 1), buy(51, "DA_Kayn19", 2), phase(70, "CombatDeparture")])
    stats.write_text(json.dumps(eog(4242, 3, my_hp=40, other_hp=55)), encoding="utf-8")
    rows = {r["key"]: r for r in sc.client_files(log, stats, game_on=True, now=t0 + 75)}
    assert (rows["log"]["status"], rows["log"]["text"]) == ("ok", "正在对局中，阶段 CombatDeparture")
    assert "认出 6 条记录（阶段 2、买棋子 2、进出对局 1），最后一条 5 秒前" in rows["log"]["detail"] and rows["log"]["warn"] == ""
    assert (rows["eog"]["status"], rows["eog"]["text"]) == ("ok", "2 个玩家的记录") and rows["eog"]["detail"].startswith("最后写入 ")
    # nothing that names the game, the account or a player goes into the report
    text = "\n".join(sc.render_files(list(rows.values()), True))
    # (looked for outside the two file paths: they are this test's temp folder, and a temp folder or a Windows
    # user with "me" or "4242" in its name - a user called James, a scratch folder "readme" - failed this test)
    said = text.replace(rows["log"]["path"], "").replace(rows["eog"]["path"], "")
    assert said != text and "4242" not in said and ME not in said and "me" not in said.replace("message", "")
    assert text.splitlines()[0] == "客户端文件（面板除了读屏还读这两个）" and "[读到] 客户端日志 TFT.log：正在对局中，阶段 CombatDeparture" in text
    assert "这次只是顺带看一眼，不计入结论" in sc.render_files(list(rows.values()), False)[0]
    # the log reads but names no game in progress while a game is on screen: the lines that open a game changed
    write_log(log, ["Log file open, 11/24/26 00:23:18", phase(40, "PlanningDeparture"), buy(50, "DA_Kayn19", 1)])
    row = sc.client_files(log, stats, game_on=True, now=t0 + 75)[0]
    assert (row["status"], row["text"]) == ("missing", "日志里没有正在进行的对局") and "面板会当作不在对局中" in row["detail"]
    assert sc.client_files(log, stats, now=t0 + 75)[0]["text"] == "读得到，现在不在对局中"
    # a game without one phase line; a log of which no line is recognised; an end-of-game file of another shape
    write_log(log, ["Log file open, 11/24/26 00:23:18", credentials(10, 4242), lobby(11, "InGame")])
    assert "没有一条阶段记录" in sc.client_files(log, stats, game_on=True, now=t0 + 75)[0]["warn"]
    write_log(log, ["Log file open, 11/24/26 00:23:18", "another format entirely"])
    assert "一条记录都没认出" in sc.client_files(log, stats, now=t0 + 75)[0]["warn"]
    stats.write_text("{\"players\": []}", encoding="utf-8")
    row = sc.client_files(log, stats, game_on=True, now=t0 + 75)[1]
    assert (row["status"], row["text"]) == ("missing", "解析不了") and "statsBlock.players" in row["detail"]
    # an image or a folder: the files are looked at and said, never part of the verdict
    out: list[str] = []
    good = _save(tmp_path / "planning.png", frame(0))
    assert sc.run(str(good), checker.cfg, None, say=out.append, checker=checker) == 0
    text = "\n".join(out)
    assert "客户端文件（面板除了读屏还读这两个；这次只是顺带看一眼，不计入结论）" in text and "[没法查] 结算文件 TFTEoGStats.json：解析不了" in text
    assert out[-1].startswith("结论：10 项读到，没有该读到却没读到的")
    out.clear()
    assert sc.run(str(tmp_path), checker.cfg, None, say=out.append, checker=checker) == 0
    # a folder: the table of the readings whole, then the two files, then the conclusion
    head = next(i for i, line in enumerate(out) if line.startswith("读数"))
    files = next(i for i, line in enumerate(out) if line.startswith("客户端文件"))
    assert [line.split()[0] for line in out[head + 1:files]] == ["阶段", "金币", "等级", "经验", "概率条", "商店", "血量", "连胜/连败", "海克斯三选一", "已选海克斯", "装备栏", "对手标记", "军械库"]
    assert out[files + 1].startswith("[读到] 客户端日志 TFT.log") and out[-1].startswith("结论：") and len(out) - files in (6, 7)


def test_the_command_reads_the_game_window_when_no_path_is_given(client_files_dir, checker, monkeypatch):
    from test_games_live import credentials, eog, lobby, phase, write_log
    from cloudpeak.capture import Frame
    from cloudpeak.winutil import WindowInfo

    win = WindowInfo(hwnd=1, pid=2, title="TFT", cls="UnrealWindow", left=0, top=0, width=1920, height=1080, minimized=False, foreground=True)

    class Grabber:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def grab(self, w):
            image = frame(0)
            image[200:800, 200:1700] = 60  # not a black grab
            return Frame(image=image, ts=1.0, window=w)

    monkeypatch.setattr("cloudpeak.winutil.find_game_window", lambda *a, **k: win)
    monkeypatch.setattr("cloudpeak.capture.ScreenGrabber", Grabber)
    out: list[str] = []
    # the game is on screen and the client's log names none: a miss like a reading's
    assert sc.run(None, checker.cfg, None, say=out.append, checker=checker, expect="planning") == 1
    assert out[0] == "补丁日自检：当前游戏窗口（1920x1080）" and "[读到] 等级：6" in out
    assert "[没读到] 客户端日志 TFT.log：没找到" in out and "客户端文件（面板除了读屏还读这两个）" in out
    assert out[-1] == "结论：10 项读到，2 项该读到却没读到：客户端日志 TFT.log、结算文件 TFTEoGStats.json"
    # with both files as the client writes them: every reading read and both files read
    log, stats = sc.client_paths()
    write_log(log, ["Log file open, 11/24/26 00:23:18", credentials(10, 4242), lobby(11, "InGame"), phase(40, "CombatDeparture")])
    stats.write_text(json.dumps(eog(4242, 3, my_hp=40, other_hp=55)), encoding="utf-8")
    out.clear()
    assert sc.run(None, checker.cfg, None, say=out.append, checker=checker, expect="planning") == 0
    assert "[读到] 客户端日志 TFT.log：正在对局中，阶段 CombatDeparture" in out and "[读到] 结算文件 TFTEoGStats.json：2 个玩家的记录" in out
    assert out[-1].startswith("结论：10 项读到，没有该读到却没读到的")
    out.clear()
    assert sc.run(None, checker.cfg, None, as_json=True, say=out.append, checker=checker, expect="planning") == 0
    data = json.loads(out[-1])
    assert [f["key"] for f in data["files"]] == ["log", "eog"] and data["files_counted"] is True and data["missing_files"] == []


def test_selfcheck_is_a_sub_command():
    args = build_parser().parse_args(["selfcheck", "shot.png", "--json", "--annotate", "out.png", "--expect", "planning"])
    assert args.func.__name__ == "cmd_selfcheck" and (args.path, args.json, args.annotate, args.expect) == ("shot.png", True, "out.png", "planning")
    assert build_parser().parse_args(["selfcheck"]).path is None

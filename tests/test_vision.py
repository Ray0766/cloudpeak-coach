"""Screen readers in cloudpeak.vision on synthetic frames (geometry of the 1080p client, also scaled to 4K).

No real frame or real icon is used here: icons are made-up patterns, the frames are drawn by the test."""

from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from cloudpeak import vision as V
from cloudpeak.models import OcrLine, SetData

RNG = np.random.default_rng(19)


def frame(value=25, noise=4):
    """A 1080p BGR frame of a flat colour with a little noise (flat windows make correlation undefined)."""
    img = np.full((1080, 1920, 3), value, np.float32) + RNG.normal(0, noise, (1080, 1920, 3))
    return np.clip(img, 0, 255).astype(np.uint8)


def to_4k(img):
    return cv2.resize(img, (3840, 2160), interpolation=cv2.INTER_CUBIC)


def line(text, x0, y0, x1, y1, k=1):
    return OcrLine(text=text, conf=0.9, box=(x0 * k, y0 * k, x1 * k, y1 * k))


# ------------------------------------------------------------------ next-opponent marks


def swords_icon():
    """A made-up white silhouette of two crossed blades with guards in a 128 x 128 BGRA icon (the shape of the
    client's HUD icon, not its pixels)."""
    alpha = np.zeros((128, 128), np.uint8)
    cv2.line(alpha, (24, 104), (100, 28), 255, 14)
    cv2.line(alpha, (104, 104), (40, 40), 255, 14)
    cv2.line(alpha, (20, 52), (52, 20), 255, 10)
    cv2.line(alpha, (76, 20), (108, 52), 255, 10)
    return np.dstack([np.full((128, 128, 3), 255, np.uint8), alpha])


@pytest.fixture(autouse=True)
def swords_on_disk(tmp_path, monkeypatch):
    """The marks reader's icon where `icons sync` puts it; the coin tests point ICON_DIR elsewhere themselves."""
    (tmp_path / "icons" / "hud").mkdir(parents=True)
    (tmp_path / "icons" / "hud" / "swords.png").write_bytes(cv2.imencode(".png", swords_icon())[1].tobytes())
    monkeypatch.setattr(V, "ICON_DIR", tmp_path / "icons")
    return tmp_path / "icons"


def test_without_the_swords_icon_no_mark_is_read_and_the_list_still_is(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "ICON_DIR", tmp_path / "never-synced")
    r = V.read_opponent_marks(frame(), right_lines())
    assert r["value"] is None and r["icon_missing"] and r["list_visible"] is True


def mark_frame():
    img = frame()
    t = V._mark_template()
    for top in (440, 700):  # two marked rows
        img[top:top + t.shape[0], 1833:1833 + t.shape[1]] = t[:, :, None]
    # a green tick (the win/loss result drawn in the same place) is not a mark
    cv2.line(img, (1834, 545), (1839, 551), (60, 200, 60), 2)
    cv2.line(img, (1839, 551), (1848, 538), (60, 200, 60), 2)
    return img


def right_lines(k=1):
    return [
        line("Alpha", 1700, 421, 1800, 436, k), line("56", 1826, 421, 1846, 435, k),  # row of the first mark
        line("Bravo", 1700, 520, 1800, 536, k), line("44", 1826, 521, 1846, 535, k),  # unmarked row
        line("54", 1770, 590, 1830, 620, k),  # the local player's big entry
        line("Charlie", 1700, 681, 1800, 696, k), line("32", 1826, 681, 1846, 695, k),
    ]


@pytest.mark.parametrize("scale", [1, 2])
def test_marks_are_found_and_named_at_1080p_and_4k(scale):
    img = mark_frame() if scale == 1 else to_4k(mark_frame())
    r = V.read_opponent_marks(img, right_lines(scale))
    assert r["source"] == "screen" and r["list_visible"] is True and r["count"] == 2
    assert [(m["hp"], m["name"]) for m in r["value"]] == [(56, "Alpha"), (32, "Charlie")]
    assert abs(r["value"][0]["y"] - 448.5 / 1080) < 0.003
    assert r["confidence"] >= V.MARK_MIN


def test_no_marks_and_unknown_visibility_without_lines():
    r = V.read_opponent_marks(frame())
    assert r["value"] == [] and r["count"] == 0 and r["list_visible"] is None
    # lines without the local player's own entry: the list is not (fully) on screen
    r = V.read_opponent_marks(mark_frame(), [ln for ln in right_lines() if ln.text != "54"])
    assert r["list_visible"] is False and r["count"] == 2


def test_marks_link_to_match_players_by_name_then_unique_hp():
    marks = [{"hp": 56, "name": "Alpha"}, {"hp": 32, "name": None}, {"hp": 44, "name": None}]
    players = [
        {"slot": 1, "name": "Me", "me": True, "health": 54},
        {"slot": 3, "name": "Alpha", "health": 60},  # stale HP: the name still links it
        {"slot": 5, "name": "Charlie", "health": 32},
        {"slot": 6, "name": "Delta", "health": 44}, {"slot": 7, "name": "Echo", "health": 44},  # HP shared: no link
    ]
    got = V.match_marks_to_players(marks, players)
    assert [(g["slot"], g["by"]) for g in got] == [(3, "name"), (5, "hp"), (None, None)]
    assert V.match_marks_to_players(None, players) == []


# ------------------------------------------------------------------ item bench


def pattern_icon(seed, size=256):
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 256, (8, 8, 3), dtype=np.uint8)
    bgr = cv2.resize(small, (size, size), interpolation=cv2.INTER_NEAREST)
    return np.dstack([bgr, np.full((size, size), 255, np.uint8)])


def bench_frame(templates, contents, k=1):
    img = frame(value=0, noise=0)
    for i, item in enumerate(contents):
        if item is None:
            continue
        y = 264 + 54 * i + 2
        img[y:y + V.ITEM_ICON_PX, 15:15 + V.ITEM_ICON_PX] = templates[item]
    return to_4k(img) if k == 2 else img


@pytest.mark.parametrize("k", [1, 2])
def test_bench_slots_are_read_top_to_bottom(k):
    icons = {"DA_A": pattern_icon(1), "DA_A_Radiant": pattern_icon(1), "DA_B": pattern_icon(2)}
    tm = V.prepare_item_icons(icons)
    r = V.read_item_bench(bench_frame(tm, ["DA_A", "DA_B", None, "DA_B"], k), tm, {"DA_A": "甲", "DA_B": "乙"})
    v = r["value"]
    assert len(v) == V.BENCH_SLOTS and r["filled"] == 3
    assert [s["id"] for s in v[:4]] == ["DA_A", "DA_B", None, "DA_B"] and all(s["empty"] for s in v[4:])
    assert v[0]["name"] == "甲" and v[0]["alternatives"] == ["DA_A_Radiant"]  # same icon: plain item first
    assert v[2]["empty"] and r["confidence"] >= V.ITEM_MIN


def test_a_stack_count_badge_does_not_hide_the_item():
    """A stackable item (item remover, salvager) carries its count in a gold square at the icon's top-left: that
    corner is left out of the match, so the rest of the icon scores as if the badge were not there."""
    icons = {"DA_A": pattern_icon(1), "DA_B": pattern_icon(2), "DA_Salvager": pattern_icon(3)}
    tm = V.prepare_item_icons(icons)
    img = bench_frame(tm, ["DA_Salvager", "DA_A"])
    for top in (266, 320):  # a badge with a "2" on both icons
        img[top:top + V.BADGE_PX[1], 15:15 + V.BADGE_PX[0]] = (40, 200, 230)
        cv2.putText(img, "2", (17, top + 11), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (20, 20, 20), 1)
    v = V.read_item_bench(img, tm)["value"]
    assert [s["id"] for s in v[:2]] == ["DA_Salvager", "DA_A"]
    assert min(s["score"] for s in v[:2]) > 0.99
    # the whole icon, badge included, scores lower: what the reader did before the corner was left out
    crop = img[264:264 + V.BENCH_PX, 13:13 + V.BENCH_PX]
    assert float(cv2.matchTemplate(crop, tm["DA_Salvager"], cv2.TM_CCOEFF_NORMED).max()) < 0.9


def test_the_icon_bank_scores_as_opencv_matches(monkeypatch):
    """ItemBank (one matrix product for every icon and offset) gives cv2's TM_CCOEFF_NORMED over three channels."""
    icons = {f"DA_{k}": pattern_icon(k) for k in range(5)}
    tm = V.prepare_item_icons(icons)
    monkeypatch.setattr(V, "BADGE_PX", (0, 0))
    bank = V.ItemBank(tm)
    rng = np.random.default_rng(3)
    for crop in (rng.integers(0, 256, (V.BENCH_PX, V.BENCH_PX, 3), dtype=np.uint8),
                 cv2.copyMakeBorder(tm["DA_2"], 1, 3, 3, 1, cv2.BORDER_CONSTANT, value=(9, 9, 9))):
        want = [float(cv2.matchTemplate(crop, tm[i], cv2.TM_CCOEFF_NORMED).max()) for i in bank.ids]
        assert np.allclose(bank.scores(crop), want, atol=1e-5)


def test_of_ids_sharing_one_icon_the_plain_item_is_named():
    icon = pattern_icon(7)
    tm = V.prepare_item_icons({"DA_Heartsteel19_PrismaticQuestItem": icon, "DA_Heartsteel19_Emblem": icon, "DA_B": pattern_icon(8)})
    v = V.read_item_bench(bench_frame(tm, ["DA_Heartsteel19_Emblem"]), tm)["value"]
    assert v[0]["id"] == "DA_Heartsteel19_Emblem" and v[0]["alternatives"] == ["DA_Heartsteel19_PrismaticQuestItem"]


def test_bench_without_templates_reads_occupancy_and_unknown_columns_are_not_a_bench():
    tm = V.prepare_item_icons({"DA_A": pattern_icon(1)})
    r = V.read_item_bench(bench_frame(tm, ["DA_A"]))
    assert [s["empty"] for s in r["value"][:2]] == [False, True] and r["value"][0]["id"] is None
    noisy = frame(value=120, noise=60)  # a loading screen: nothing empty, nothing known
    assert V.read_item_bench(noisy, tm)["value"] is None
    assert V.read_item_bench(noisy)["value"] is None


# ------------------------------------------------------------------ picked augments


def glyph_icon(seed, size=256):
    """BGRA like CommunityDragon's augment icons: the glyph in the red channel, opaque."""
    rng = np.random.default_rng(seed)
    r = np.zeros((size, size), np.uint8)
    for _ in range(5):
        p1, p2 = rng.integers(40, 216, 2), rng.integers(40, 216, 2)
        cv2.line(r, tuple(int(v) for v in p1), tuple(int(v) for v in p2), 255, 18)
    cv2.circle(r, tuple(int(v) for v in rng.integers(70, 186, 2)), int(rng.integers(20, 50)), 255, -1)
    return np.dstack([r // 2, np.zeros_like(r), r, np.full_like(r, 255)])


def augment_frame(templates, ids, empty_positions=(), background=200, glyph=1.0):
    """The picked-augment box with ``ids`` drawn in it (glyph brightness scaled by ``glyph``) on a flat ``background``."""
    img = frame(value=background, noise=4)  # bright clouds around the box
    n = len(ids)
    cx, cy = 510, 246
    x0, x1 = int(round(cx - n * V.AUG_PITCH_PX / 2)), int(round(cx + n * V.AUG_PITCH_PX / 2))
    img[227:266, x0:x1] = 30
    for i, aid in enumerate(ids):
        if i in empty_positions:
            continue
        c = cx + (i - (n - 1) / 2) * V.AUG_PITCH_PX
        g = templates[aid] * glyph
        gx, gy = int(round(c - g.shape[1] / 2)), int(round(cy - g.shape[0] / 2))
        region = img[gy:gy + g.shape[0], gx:gx + g.shape[1]]
        img[gy:gy + g.shape[0], gx:gx + g.shape[1]] = np.maximum(region, np.clip(g, 0, 255).astype(np.uint8)[:, :, None])
    return img


@pytest.fixture
def aug_templates():
    icons = {f"DA_G{i}": glyph_icon(i) for i in range(1, 6)}
    icons["DA_G5Plus"] = icons["DA_G5"].copy()  # an augment and its "+" share one icon
    return V.prepare_augment_icons(icons)


@pytest.mark.parametrize("n", [1, 2, 3])
def test_augment_box_is_counted_and_each_icon_named(aug_templates, n):
    ids = ["DA_G1", "DA_G2", "DA_G3"][:n]
    r = V.read_augments(augment_frame(aug_templates, ids), aug_templates, names={"DA_G1": "一"})
    assert r["count"] == n and [a["id"] for a in r["value"]] == ids
    assert r["value"][0]["name"] == "一" and r["value"][0]["margin"] >= V.AUG_ID_MARGIN
    r4k = V.read_augments(to_4k(augment_frame(aug_templates, ids)), aug_templates)
    assert [a["id"] for a in r4k["value"]] == ids


def test_augments_sharing_an_icon_are_listed_together(aug_templates):
    r = V.read_augments(augment_frame(aug_templates, ["DA_G1", "DA_G5"]), aug_templates, names={"DA_G5": "五", "DA_G5Plus": "五+"})
    second = r["value"][1]
    assert second["id"] is None and sorted(second["ids"]) == ["DA_G5", "DA_G5Plus"] and set(second["name"].split(" / ")) == {"五", "五+"}


def test_wide_view_moves_the_box_with_the_board_and_counts_past_bright_glyph_tips(aug_templates):
    ids = ["DA_G1", "DA_G2", "DA_G3"]
    img = augment_frame(aug_templates, ids)
    img[230:233, 458:563] = img[260:263, 458:563] = 150
    # Same board height in a wider client. The added space is on both sides.
    wide = cv2.copyMakeBorder(img, 0, 0, 50, 50, cv2.BORDER_REPLICATE)
    r = V.read_augments(wide, aug_templates)
    assert [a["id"] for a in r["value"]] == ids


def test_more_than_six_augment_variants_can_share_a_texture(aug_templates):
    variants = {f"variant{i}": aug_templates["DA_G1"] for i in range(8)}
    r = V.read_augments(augment_frame(aug_templates, ["DA_G1"]), {**variants, "other": aug_templates["DA_G2"]})
    assert r["value"][0]["id"] is None
    assert set(r["value"][0]["ids"]) == set(variants)


def test_a_dim_arena_beside_two_icons_does_not_extend_their_box():
    v = np.full((270, 240), 100, np.uint8)
    v[228:230] = v[263] = 30  # dark arena in three of the four sampled rows
    v[228:265, 82:158] = 30  # two complete icon cells around x=120
    assert V.augment_box_count(v, 120) == 2


def test_augments_absent_covered_or_without_icons(aug_templates):
    assert V.read_augments(frame(value=200), aug_templates)["value"] is None  # no box
    assert V.read_augments(augment_frame(aug_templates, ["DA_G1", "DA_G2"], empty_positions={1}), aug_templates)["value"] is None
    assert V.read_augments(augment_frame(aug_templates, ["DA_G1"]), {})["value"] is None  # icons not synced
    only = V.read_augments(augment_frame(aug_templates, ["DA_G2", "DA_G3"]), aug_templates, candidates=["DA_G2", "DA_G3"])
    assert [a["id"] for a in only["value"]] == ["DA_G2", "DA_G3"]


def test_end_icons_beside_a_glowing_arena_are_still_read(aug_templates):
    """The template is wider than an icon cell: a bright arena beside the box sank the first icon of a
    real 3-4 icon box under AUG_GLYPH_MIN and the whole reading was dropped (3-2 to 5-1 of one game)."""
    ids = ["DA_G1", "DA_G2", "DA_G3", "DA_G4"]
    r = V.read_augments(augment_frame(aug_templates, ids, background=255, glyph=0.6), aug_templates)
    assert r["value"] is not None and [a["id"] for a in r["value"]] == ids


# ------------------------------------------------------------------ armory


class FakeOcr:
    def __init__(self, lines):
        self.lines = lines
        self.calls = 0

    def read(self, image, roi, target_height):
        self.calls += 1
        return self.lines


def _armory_setdata():
    return SetData.from_dict({
        "set_key": "19",
        "items": [
            {"id": "DA_Component_RecurveBow", "names": {"zh_cn": "反曲之弓"}, "kind": "component"},
            {"id": "DA_Component_GiantsBelt", "names": {"zh_cn": "巨人腰带"}, "kind": "component"},
            {"id": "DA_Component_ChainVest", "names": {"zh_cn": "锁子甲"}, "kind": "component"},
        ],
        "armory_items": [{"id": "DA_Consumable_ItemRemover", "names": {"zh_cn": "装备拆卸器"}}],
    })


def test_armory_options_are_read_left_to_right():
    lines = [
        line("选择一个", 900, 836, 1016, 860),
        line("巨人腰带", 800, 982, 880, 1002), line("反曲之弓", 560, 982, 640, 1002),
        line("锁子甲", 1050, 982, 1110, 1002), line("装备拆御器", 1270, 982, 1372, 1002),  # one OCR slip
        line("28", 1060, 862, 1076, 878),  # the timer is not an option
    ]
    ocr = FakeOcr(lines)
    r = V.read_armory(frame(), ocr, V.armory_matcher(_armory_setdata()))
    assert ocr.calls == 1 and r["count"] == 4
    assert [o["ids"] for o in r["value"]] == [["DA_Component_RecurveBow"], ["DA_Component_GiantsBelt"], ["DA_Component_ChainVest"], ["DA_Consumable_ItemRemover"]]
    assert r["value"][3]["score"] < 1.0 and 0.3 < r["value"][0]["x"] < 0.32


def test_no_armory_without_its_title():
    shop_lines = [line("反曲之弓", 560, 982, 640, 1002), line("选择一个", 900, 40, 1016, 70)]  # an augment offer's title sits at the top
    r = V.read_armory(frame(), FakeOcr([]), V.armory_matcher(_armory_setdata()), lines=shop_lines)
    assert r["value"] is None


# ------------------------------------------------------------------ icon cache and the HUD hook


def test_sync_icons_downloads_by_texture_name_and_loads_them(tmp_path):
    png = cv2.imencode(".png", np.dstack([np.full((8, 8, 3), 90, np.uint8), np.full((8, 8), 255, np.uint8)]))[1].tobytes()
    lookup = {"items": [{"apiName": "DA_Component_BFSword", "icon": "T_Component_BFSword"}],
              "augments": [{"apiName": "DA_X", "icon": "T_AugmentIcon_X"}, {"apiName": "DA_Gone", "icon": "T_Nowhere"}, {"apiName": "DA_NoIcon"}],
              "armory_items": []}
    listing = "tft/plugins/item/component_bfsword/t_component_bfsword.png\ntft/plugins/augment/x/t_augmenticon_x.png\ntft/a.txt\n"
    asked = []

    def get(url):
        asked.append(url)
        if "metatft" in url:
            return json.dumps(lookup).encode()
        if url.endswith("files.exported.txt"):
            return listing.encode()
        return png

    logs = []
    idx = V.sync_icons(directory=tmp_path, get=get, log=logs.append)
    assert idx["items"] == {"DA_Component_BFSword": "items/DA_Component_BFSword.png"} and idx["augments"] == {"DA_X": "augments/DA_X.png"}
    assert "海克斯：1 个图标，导出里没有的 1 个" in logs
    assert json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))["armory_items"] == {}
    loaded = V.load_icons("augments", tmp_path)
    assert list(loaded) == ["DA_X"] and loaded["DA_X"].shape == (8, 8, 4)
    n = len(asked)
    V.sync_icons(directory=tmp_path, get=get, log=logs.append)
    assert len(asked) == n + 2  # files already there are not fetched again
    assert V.load_icons("items", tmp_path / "missing") == {}


def test_hud_reader_keeps_the_last_ocr_lines():
    from cloudpeak.perceive import HudReader

    lines = [line("12", 1830, 300, 1846, 314)]
    reader = HudReader(FakeOcr(lines), [])
    reader.read(frame())
    assert set(reader.last_lines) == {"top", "bottom", "right"} and reader.last_lines["right"] == lines


# ------------------------------------------------------------------ the gold coin (HUD icon from the sync)


def coin_icon():
    """A made-up white silhouette in a 128 x 128 BGRA icon, as the client's HUD icons are: an oval with a
    crescent cut out of its lower left (the shape of the real coin, not its pixels)."""
    alpha = np.zeros((128, 128), np.uint8)
    cv2.ellipse(alpha, (64, 60), (48, 36), -15, 0, 360, 255, -1)
    cv2.ellipse(alpha, (52, 78), (26, 12), -10, 0, 360, 0, -1)
    return np.dstack([np.full((128, 128, 3), 255, np.uint8), alpha])


def coin_frame(tint=(90, 170, 210), at=(1000, 890)):
    """A 1080p frame of the dark HUD with the coin drawn tinted where the client draws it."""
    from cloudpeak.perceive import coin_template

    img = frame(value=28)
    shape = coin_template(coin_icon()).astype(np.float32) / 255.0
    x, y = at
    h, w = shape.shape
    patch = img[y:y + h, x:x + w].astype(np.float32)
    img[y:y + h, x:x + w] = np.clip(patch * (1 - shape[:, :, None]) + np.array(tint, np.float32) * shape[:, :, None], 0, 255).astype(np.uint8)
    return img


@pytest.fixture
def coin_on_disk(tmp_path, monkeypatch):
    (tmp_path / "coin" / "hud").mkdir(parents=True)
    (tmp_path / "coin" / "hud" / "coins.png").write_bytes(cv2.imencode(".png", coin_icon())[1].tobytes())
    monkeypatch.setattr(V, "ICON_DIR", tmp_path / "coin")
    return tmp_path / "coin"


def test_the_coin_template_is_the_icon_shrunk_to_its_1080p_width_on_black():
    from cloudpeak.perceive import GOLD_COIN_PX, coin_template

    t = coin_template(coin_icon())
    assert t.dtype == np.uint8 and t.shape[1] == GOLD_COIN_PX + 2 and 10 <= t.shape[0] <= GOLD_COIN_PX + 2
    assert t[0].max() == t[-1].max() == t[:, 0].max() == t[:, -1].max() == 0 and t.max() >= 250  # 1 px of black around
    with pytest.raises(ValueError):
        coin_template(np.zeros((8, 8, 4), np.uint8))


@pytest.mark.parametrize("scale", [1, 2])
def test_the_coin_is_seen_bright_or_dim_at_1080p_and_4k_and_not_where_a_popup_covers_it(coin_on_disk, scale):
    from cloudpeak.perceive import GOLD_COIN_MIN, HudReader

    reader = HudReader(None, [])
    for tint in ((90, 170, 210), (40, 70, 85)):  # bright, and dimmed as the HUD draws it at times
        img = coin_frame(tint)
        img = img if scale == 1 else to_4k(img)
        assert reader.coin_score(img) >= 0.9 and reader.gold_visible(img)
    covered = frame(value=120, noise=40)  # a popup's busy texture over the counter
    covered = covered if scale == 1 else to_4k(covered)
    assert reader.coin_score(covered) < GOLD_COIN_MIN and not reader.gold_visible(covered)


def test_without_the_coin_icon_no_gold_is_read_and_selfcheck_says_why(tmp_path, monkeypatch):
    from cloudpeak.perceive import HudReader

    monkeypatch.setattr(V, "ICON_DIR", tmp_path / "never-synced")
    digits = [OcrLine(text="30", conf=0.99, box=(0.526 * 1920, 0.819 * 1080, 0.549 * 1920, 0.844 * 1080))]
    reader = HudReader(FakeOcr(digits), [])
    img = coin_frame()
    assert not reader.coin_ready() and reader.coin_score(img) is None and not reader.gold_visible(img)
    assert reader.read(img).gold is None  # whatever OCR finds there could be a popup's
    # the icon arrives (a sync while the panel runs): the next frame uses it
    (tmp_path / "never-synced" / "hud").mkdir(parents=True)
    (tmp_path / "never-synced" / "hud" / "coins.png").write_bytes(cv2.imencode(".png", coin_icon())[1].tobytes())
    assert reader.coin_ready() and reader.read(img).gold == 30


def test_perception_state_combines_screen_and_log():
    sd = SetData.from_dict({
        "set_key": "19",
        "champions": [{"id": "DA_Mel19", "names": {"zh_cn": "梅尔"}}],
        "encounters": [{"id": "DA_19_GoldenGala", "names": {"zh_cn": "金金金之旅"}, "desc": {"zh_cn": "梅尔将本局游戏的所有强化符文都变为黄金阶。"}}],
        "items": [{"id": "DA_Component_ChainVest", "names": {"zh_cn": "锁子甲"}}],
        "augments": [{"id": "DA_G1", "names": {"zh_cn": "一"}}],
    })
    ledger = {"encounter": {"ts": 1.0, "unit": "DA_Mel19"}, "items_seen": {"DA_Component_ChainVest": 2}}
    marks = {"value": [{"y": 0.4, "score": 0.99, "hp": 56, "name": "Alpha"}], "confidence": 0.99}
    match = {"players": [{"slot": 3, "name": "Alpha", "health": 60}], "last_write": {"write": 1, "stage": "4-2", "length_s": 900}}
    bench = {"value": [{"slot": 1, "empty": False, "id": "DA_Component_ChainVest", "name": "DA_Component_ChainVest", "alternatives": []}]
             + [{"slot": k, "empty": True, "id": None, "name": None, "alternatives": []} for k in range(2, 11)], "confidence": 0.9}
    augs = {"value": [{"id": "DA_G1", "ids": ["DA_G1"], "candidates": []}], "confidence": 1.0}
    st = V.perception_state(marks=marks, bench=bench, augments=augs, armory={"value": None}, ledger=ledger, match=match, setdata=sd)
    assert st["encounter"]["id"] == "DA_19_GoldenGala" and st["encounter"]["source"] == "log"
    assert st["items_seen"]["items"] == [{"id": "DA_Component_ChainVest", "name": "锁子甲", "count": 2}]
    assert st["next_opponents"]["candidates"] == [{"slot": 3, "name": "Alpha", "hp": 56, "by": "name"}]
    assert st["next_opponents"]["as_of"]["stage"] == "4-2" and st["next_opponents"]["source"] == "screen"
    assert st["bench"]["items"][0]["name"] == "锁子甲" and st["bench"]["free"] == 9
    assert st["augments"]["picked"][0]["name"] == "一" and "armory" not in st
    json.dumps(st)  # JSON-serialisable
    assert V.perception_state() is None

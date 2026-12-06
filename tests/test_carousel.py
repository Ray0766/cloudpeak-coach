"""The carousel: reading the item icons on it (cloudpeak.carousel.read_carousel).

All images are synthetic (made-up icons pasted on a made-up arena): the repository holds no image taken from the game."""

import cv2
import numpy as np

from cloudpeak import carousel as cs
from cloudpeak import comps
from cloudpeak.comps import candidates, hand_context
from cloudpeak.items import items_state
from cloudpeak.models import Champion, Item, SetData, Trait
from cloudpeak.panel import PanelInput, carousel_of


def _icon(seed: int) -> np.ndarray:
    """A made-up 64 px BGRA icon: smooth random colour blobs on a dark rim, opaque."""
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 255, (6, 6, 3), dtype=np.uint8)
    rgb = cv2.resize(small, (64, 64), interpolation=cv2.INTER_CUBIC)
    rgb[:3], rgb[-3:], rgb[:, :3], rgb[:, -3:] = 10, 10, 10, 10
    return np.dstack([rgb, np.full((64, 64), 255, np.uint8)])


ICONS = {f"DA_Item{k}": _icon(k) for k in range(8)}
ICONS["DA_Item0Radiant"] = ICONS["DA_Item0"].copy()  # a radiant item shares its base item's picture


def _arena(h: int = 1080, seed: int = 99) -> np.ndarray:
    rng = np.random.default_rng(seed)
    w = h * 16 // 9
    base = cv2.resize(rng.integers(90, 200, (9, 16, 3), dtype=np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
    return base


def _paste(img: np.ndarray, icon: np.ndarray, x: int, y: int, px: int) -> None:
    f = img.shape[0] / 1080
    s = round(px * f)
    img[round(y * f):round(y * f) + s, round(x * f):round(x * f) + s] = cv2.resize(icon[:, :, :3], (s, s), interpolation=cv2.INTER_AREA)


def test_icons_on_the_arena_are_read_where_they_are_whatever_their_size():
    icons = cs.prepare_carousel_icons(ICONS)
    img = _arena()
    placed = [("DA_Item1", 700, 250, 31), ("DA_Item2", 1000, 300, 32), ("DA_Item3", 820, 480, 33), ("DA_Item1", 1200, 560, 32)]
    for iid, x, y, px in placed:
        _paste(img, ICONS[iid], x, y, px)
    res = cs.read_carousel(img, icons, {"DA_Item1": "一号"})
    got = [(h["id"], h["x"], h["y"]) for h in res["value"]]
    assert sorted(g[0] for g in got) == sorted(p[0] for p in placed)
    for iid, x, y, _px in placed:  # each where it was pasted, within a pixel or two
        assert any(g[0] == iid and abs(g[1] - x) <= 2 and abs(g[2] - y) <= 2 for g in got)
    assert res["value"][0]["name"] == "一号" and res["confidence"] >= cs.CAROUSEL_MIN and res["source"] == "screen"


def test_a_shared_picture_is_read_as_the_plain_item_with_the_radiant_one_beside_it():
    icons = cs.prepare_carousel_icons(ICONS)
    assert len(icons) == 8 and "DA_Item0Radiant" not in icons.ids
    img = _arena()
    _paste(img, ICONS["DA_Item0"], 900, 400, 32)
    (h,) = cs.read_carousel(img, icons)["value"]
    assert h["id"] == "DA_Item0" and h["alternatives"] == ["DA_Item0Radiant"]


def test_a_4k_frame_is_read_like_a_1080p_one():
    icons = cs.prepare_carousel_icons(ICONS)
    img = _arena(2160)
    _paste(img, ICONS["DA_Item5"], 760, 300, 32)
    (h,) = cs.read_carousel(img, icons)["value"]
    assert h["id"] == "DA_Item5" and abs(h["x"] - 760) <= 2 and abs(h["y"] - 300) <= 2


def test_nothing_on_the_arena_or_no_icons_cached_reads_none():
    icons = cs.prepare_carousel_icons(ICONS)
    assert cs.read_carousel(_arena(), icons)["value"] is None
    assert cs.read_carousel(_arena(), None)["value"] is None
    assert cs.read_carousel(_arena(), cs.prepare_carousel_icons({}))["value"] is None


def test_an_icon_outside_the_arena_is_not_read():
    icons = cs.prepare_carousel_icons(ICONS)
    img = _arena()
    _paste(img, ICONS["DA_Item4"], 100, 900, 32)  # the item bench's corner of the screen, left of and under the arena
    _paste(img, ICONS["DA_Item6"], 1600, 400, 32)  # the player list's side
    assert cs.read_carousel(img, icons)["value"] is None


def test_the_evaluation_counts_right_missed_and_wrong_and_scores_the_other_frames(tmp_path):
    icons = cs.prepare_carousel_icons(ICONS)
    (tmp_path / "game").mkdir()
    a = _arena()
    _paste(a, ICONS["DA_Item1"], 700, 250, 32)
    _paste(a, ICONS["DA_Item2"], 1000, 300, 32)
    cv2.imwrite(str(tmp_path / "game" / "carousel.png"), a)
    cv2.imwrite(str(tmp_path / "game" / "other.png"), _arena(seed=5))
    (tmp_path / "label-sheets").mkdir()
    cv2.imwrite(str(tmp_path / "label-sheets" / "sheet.png"), a)  # a label sheet is not a frame
    cv2.imwrite(str(tmp_path / "game" / "carousel-5-4-120000-1.png"), a)  # a kept carousel frame not labelled yet: not counted
    labels = {"frames": [{"path": "game/carousel.png", "stage": "5-4", "items": ["DA_Item1", "DA_Item3"]}]}
    res = cs.evaluate(labels, tmp_path, icons, lambda p: cv2.imread(str(p)))
    assert res["totals"] == {"labelled": 2, "correct": 1, "missed": 1, "wrong": 1}
    assert res["frames"][0]["missed"] == ["DA_Item3"] and res["frames"][0]["wrong"] == ["DA_Item2"]
    assert res["others"]["frames"] == 1 and res["others"]["with_reads"] == 0
    assert any("读对 1，漏读 1，读错 1" in line for line in cs.render(res))


# ------------------------------------------------------------------ what the stage's carousel holds


def test_the_carousel_a_stage_belongs_to():
    assert cs.carousel_stage("5-4") == "5-4" and cs.carousel_stage("5-3") == "5-4" and cs.carousel_stage("4-5") == "5-4"
    assert cs.carousel_stage("5-3", active=True) == "5-4"  # the last write before it still says x-3
    assert cs.carousel_stage("1-1") == "1-1" and cs.carousel_stage("1-3") == "2-4" and cs.carousel_stage(None) is None
    assert cs.carousel_stage("1-1", active=True) == "1-1"  # the first carousel on screen: no items, not 2-4's components


def test_the_rule_says_components_to_4_4_completed_at_5_4_mixed_at_6_4_and_no_items_at_1_1():
    # the recorded carousels of 2026-11-27 / 11-28: 6-4 was 4 components + 5 completed items in 4 of 5
    assert [cs.rule_kind(s)["kind"] for s in ("2-4", "3-4", "4-4", "5-4", "6-4")] == ["components"] * 3 + ["completed", "mixed"]
    first = cs.rule_kind("1-1")
    assert first["kind"] is None and first["basis"].startswith("1-1：没有装备")
    for s in ("7-4", None):
        r = cs.rule_kind(s)
        assert r["kind"] is None and r["basis"].startswith("不确定")


# ------------------------------------------------------------------ what to take (synthetic set data and comp)

S, G, T, B, V, R = ("DA_Component_BFSword", "DA_Component_SparringGloves", "DA_Component_TearOfTheGoddess", "DA_Component_GiantsBelt",
                    "DA_Component_ChainVest", "DA_Component_NeedlesslyLargeRod")
IE, SHOJ, JG, WARM, SUN, ARCH, BLUE, MORELLO, REDBUFF, IONIC, XTRA = (
    "I_IE", "I_Shojin", "I_JG", "I_Warmog", "DA_SunfireCape", "I_Arch", "I_Blue", "DA_Morellonomicon", "DA_RedBuff",
    "DA_IonicSpark", "I_Nobody")
TANK = [comps.TANK_ITEM_TAG]


def setdata():
    def item(i, zh, parts=(), tags=()):
        return Item(id=i, names={"zh_cn": zh}, kind="completed" if parts else "component", composition=list(parts), tags=list(tags))

    return SetData(
        set_key="19",
        champions=[Champion(id="M", names={"zh_cn": "主C"}, cost=4, traits=["T_A"]),
                   Champion(id="N", names={"zh_cn": "副C"}, cost=3, traits=["T_A"]),
                   Champion(id="K", names={"zh_cn": "坦克"}, cost=2, traits=["T_A"]),
                   Champion(id="Z", names={"zh_cn": "过渡"}, cost=1, traits=[])],
        traits=[Trait(id="T_A", names={"zh_cn": "甲"}, breakpoints=[2, 4], units=["M", "N", "K"])],
        items=[item(c, c[13:]) for c in (S, G, T, B, V, R)] + [
            item(IE, "无尽", (S, G)), item(SHOJ, "朔极", (S, T)), item(JG, "珠光", (R, G)), item(WARM, "狂徒", (B, B), TANK),
            item(SUN, "日炎", (V, B), TANK), item(ARCH, "大天使", (R, T)), item(BLUE, "蓝霸符", (T, T)),
            item(MORELLO, "鬼书", (R, B)), item(REDBUFF, "红霸符", (S, B)), item(IONIC, "离子火花", (V, T), TANK),
            item(XTRA, "没人要", (G, G))],
    )


def bunit(uid, items=()):
    return {"id": uid, "star_level": 2, "items": list(items), "core": True, "avg_items": 1.0}


BLITZ = {"source": "blitz", "fetched_at": 1.0, "query": {"patch": "16.24"}, "comps": [{
    "id": "alpha", "slug": "alpha", "name_ids": ["T_A", "M"], "patch": "16.24", "tags": [], "carry_units": ["M", "K"],
    "units": [bunit("M", [IE, SHOJ, JG]), bunit("K", [WARM, SUN]), bunit("N", [ARCH, BLUE])], "traits": [{"id": "T_A", "tier": 2}],
    "augments": [], "carousel_priority": [B, S, T], "strategy": {"type": "fast_8"}, "win_conditions": [], "play_conditions": [],
    "items_stats": [], "units_positions": [], "stats": {"avg_placement": 4.0, "nb_games": 2000, "tags": []}, "metatft": None}]}
META = {"source": "metatft-pbe", "fetched_at": 2.0, "comps": [], "comp_augment_tiers": {}}


def target(sd):
    return next(c for c in candidates(META, BLITZ, sd) if c["key"] == "blitz:alpha")


def u(uid, items=()):
    return {"id": uid, "star": 2, "items": list(items)}


def read(*ids):
    return {"value": [{"id": i, "score": 0.95} for i in ids], "confidence": 0.95, "source": "screen", "stage": "5-4", "at": 1.0}


def block(sd, read_=None, stage="5-4", bench=(), board=(), active=True):
    match = {"me": {"board": list(board)}, "players": []}
    base = items_state(match, sd, None, BLITZ, "alpha")["carousel"]
    hand = hand_context([], list(bench), list(board), sd)
    return cs.carousel_block(base, read=read_, stage=stage, active=active, target_comp=target(sd), hand=hand, setdata=sd)


def test_a_completed_carousel_read_from_the_screen_gives_the_main_carrys_missing_build_item_first():
    sd = setdata()
    b = block(sd, read(XTRA, WARM, IE, MORELLO, IE), board=[u("M"), u("K")])
    assert (b["kind"], b["kind_source"], b["stage"]) == ("completed", "screen", "5-4")
    assert {o["id"]: o["count"] for o in b["offered"]} == {IE: 2, WARM: 1, MORELLO: 1, XTRA: 1}
    rows = [(r["id"], r["why"], r["unit"]) for r in b["order"]]
    assert rows[0] == (IE, "core", "M")  # one copy: the main carry needs one
    assert (MORELLO, "utility", "M") in rows and (WARM, "build", "K") in rows
    assert rows.index((MORELLO, "utility", "M")) < rows.index((WARM, "build", "K"))
    assert {r["id"] for r in b["completed_others"]} == {IE, XTRA}  # the second 无尽 and the item nobody uses
    assert b["order"][0]["component"] == IE and b["order"][0]["starts"][0]["unit_name"] == "主C"  # the old row shape
    assert b["headline"] == "5-4选秀是成装（读屏）：先拿无尽 给主C"
    assert all(r["offered"] for r in b["order"])


def test_a_utility_item_is_left_when_one_of_its_group_is_in_hand():
    sd = setdata()
    b = block(sd, read(MORELLO, SUN, IONIC), board=[u("M"), u("K", [REDBUFF])])  # 红霸符 in hand: 重伤 is covered
    ids = [r["id"] for r in b["order"]]
    assert MORELLO not in ids and SUN not in ids  # 日炎 is 坦克's build item, but of the 重伤 group already in hand
    assert IONIC in ids and next(r for r in b["order"] if r["id"] == IONIC)["unit"] == "K"  # a tank item for the tank
    assert MORELLO in [r["id"] for r in b["completed_others"]]


def test_a_unit_holding_items_until_the_comp_is_built_is_never_named():
    sd = setdata()
    b = block(sd, read(IE, JG, SHOJ, ARCH), board=[u("Z", [WARM, SUN]), u("M")])
    assert all(r["unit"] in ("M", "N", "K") for r in b["order"] + b["completed_others"] if r["unit"])
    assert "Z" not in [h["unit"] for h in b["holders"]]


def test_a_build_item_the_components_in_hand_make_is_not_taken_at_the_carousel():
    sd = setdata()
    b = block(sd, read(IE, SHOJ), bench=[S, G], board=[u("M")])
    assert [(r["id"], r["why"]) for r in b["order"]][0] == (SHOJ, "core")  # 剑 + 手套 in hand make 无尽 already


def test_without_a_screen_read_the_stage_rule_decides_and_the_picks_are_what_to_look_for():
    sd = setdata()
    b = block(sd, None, stage="5-3", active=False, board=[u("M"), u("K")])
    assert (b["kind"], b["kind_source"], b["stage"], b["offered"]) == ("completed", "rule", "5-4", None)
    assert [r["id"] for r in b["order"] if r["why"] == "core"] == [IE, SHOJ, JG]
    util = [r for r in b["order"] if r["why"] == "utility"]
    assert {r["group"] for r in util} == {"wound", "shred"} and all(r["offered"] is None for r in util)
    assert b["headline"].startswith("5-4选秀是成装（按阶段）")


def test_a_components_carousel_keeps_the_component_order_with_those_on_the_carousel_first():
    sd = setdata()
    b = block(sd, read(T, S), stage="5-4", board=[u("M")])  # the screen beats the rule
    assert (b["kind"], b["kind_source"]) == ("components", "screen")
    assert sorted(r["component"] for r in b["order"][:2]) == sorted([S, T])
    assert all(r["offered"] for r in b["order"][:2]) and not any(r["offered"] for r in b["order"][2:])
    assert b["completed"] == [] and b["order"] == b["components"]


def test_a_stage_the_rule_does_not_know_keeps_the_component_advice_and_says_so():
    sd = setdata()
    b = block(sd, None, stage="7-4", board=[u("M")])
    assert b["kind"] is None and b["kind_source"] is None and b["order"] == b["components"] and b["order"]
    assert any("不确定" in m for m in b["missing"])


def test_the_panel_keeps_the_component_advice_when_the_carousel_block_fails():
    sd = setdata()
    base = {"order": [{"component": S}], "guide": [], "held": [], "source": "blitz"}
    inp = PanelInput(setdata=sd, vision={"carousel": {"value": "not a list"}}, screens={"carousel": True})
    out = carousel_of(inp, base, None, None, None, None, None)
    assert out["order"] == [{"component": S}] and "error" in out
    ok = carousel_of(PanelInput(setdata=sd, vision={"carousel": read(IE, JG)}, screens={"carousel": True}), base, None, None, None, None, None)
    assert ok["kind"] == "completed" and ok["order"] == [] and any("没有目标阵容" in m for m in ok["missing"])


# ------------------------------------------------------------------ the live loop


def test_the_live_loop_reads_the_carousel_only_while_it_is_on_and_the_bottom_bar_is_not(tmp_path, monkeypatch):
    import time

    from test_panel import hud, monitor

    from cloudpeak.perceive import HudState

    mon, _ = monitor(tmp_path, monkeypatch)
    mon._carousel_icons = cs.prepare_carousel_icons(ICONS)
    mon._ui = {"carousel": None, "armory": None}
    calls = []
    monkeypatch.setattr(cs, "read_carousel", lambda img, icons, names=None: calls.append(1) or {"value": [{"id": "DA_Item1"}], "confidence": 0.9})
    img = np.zeros((1080, 1920, 3), dtype=np.uint8)
    now = time.time()
    mon.read_vision(img, HudState(stage="5-4"), now)
    assert calls == [] and mon._vision.get("carousel") is None  # TFT.log has not shown the carousel
    mon._ui["carousel"] = now
    mon.read_vision(img, hud(), now)  # the bottom bar is up: not the carousel on screen
    assert calls == []
    mon.read_vision(img, HudState(stage="5-4"), now)
    mon.read_vision(img, HudState(stage="5-4"), now + 0.5)  # within carousel_every_s
    assert calls == [1] and mon._vision["carousel"]["stage"] == "5-4"
    for k in range(1, 4):
        mon.read_vision(img, HudState(stage="5-4"), now + 2.1 * k)
    saved = sorted(p.name for p in mon.timeline.frames_dir.glob("carousel-*.jpg"))
    assert len(calls) == 4 and len(saved) == 2 and saved[0].startswith("carousel-5-4-")  # two frames kept per carousel
    mon._ui["carousel"] = now - 100  # over
    mon.read_vision(img, HudState(stage="5-5"), now + 10)
    assert mon._vision["carousel"] is None and mon._carousel_saved == 0


def test_by_the_rule_alone_6_4_gives_completed_items_then_components_and_1_1_no_items():
    sd = setdata()
    b = block(sd, None, stage="6-4", board=[u("M"), u("K")])
    assert (b["kind"], b["kind_source"]) == ("mixed", "rule")
    assert b["order"] and any(r.get("component") for r in b["order"][len(b["completed"]):])  # the components follow
    first = block(sd, None, stage="1-1", active=False)
    assert first["order"] == [] and first["headline"] == "1-1选秀没有装备：场上一个弈子给固定奖励"
    assert not any("散件还是成装" in m for m in first["missing"])

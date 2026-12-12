"""The panel page (cloudpeak/web: core.js + card.js + app.js, and strip.js) run in Node with a small DOM
(tests/js/panel_render.js) on states the panel builds from synthetic data: each game phase gets its
layout, portraits only for cached ids (the name otherwise), the comp card with its board, 看卡 and back,
the planner code copied, the craft advice, nothing out of the game that belongs to it, no data source /
score / [object Object] in the text; the strip's advice has no button in it, its rail locks, unlocks and asks
for the next comp, and in the strip window the page says where those controls are. Skipped without Node."""

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from cloudpeak.compcard import comp_card
from cloudpeak.detect import OfferTracker
from cloudpeak.models import AugmentMatch, Offer, Sheets
from cloudpeak.panel import Panel, decorate_offer_cards
from cloudpeak.state import build_state

from test_integrate import SPAT, bundle, blitz, inp, match, setdata

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node") or next((p for p in (r"C:\Program Files\nodejs\node.exe",) if Path(p).exists()), None)
NO_ICONS = {"champions": [], "items": [], "augments": [], "armory_items": []}
needs_node = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def coded():
    """The synthetic set with made-up Team Planner codes (the comp card's planner code needs them)."""
    sd = setdata()
    for i, c in enumerate(sd.champions):
        c.planner_code = f"{i + 1:03x}"
    return sd


def state(tracker=None, **kw):
    """A published state built by the panel. ``choice`` (default False): keep view.choice, the pick of three a game with
    no comp locked or pinned shows in the middle (2026-11-30) in place of the target's card - the card's own tests draw
    the card, so by default it is left out; the pick's own test sets it."""
    keep_choice = kw.pop("choice", False)
    sd = coded()
    t = tracker or OfferTracker()
    content = build_state(ts=1.0, capture={"window": True, "visible": True, "black": False}, active=t.active, active_seq=t.seq,
                          active_since=t.active_since, last_closed=t.last_closed, last_closed_at=t.last_closed_at,
                          last_closed_seq=t.last_closed_seq, setdata=sd, sheets=Sheets(set_key="19"), plan=kw.pop("plan", None) or [],
                          locales=["zh_cn"])
    p = inp(offer=t.snapshot(), setdata=sd, plan=[x for x in content["plan"]], **kw)
    content["match"] = p.match
    blocks = Panel().build(p)
    blocks.pop("_ms")
    decorate_offer_cards(content, blocks["recommend"], blocks["augments"], p.bundle)
    content.update(blocks)
    if not keep_choice and isinstance(content.get("view"), dict):
        content["view"]["choice"] = None
    return content


def offer_tracker():
    t = OfferTracker(confirm_frames=1)
    t.update(Offer(options=[AugmentMatch(augment_id=i, score=100.0, ocr_text=i, box=(n * 900.0, 800.0, n * 900.0 + 400, 860.0))
                            for n, i in enumerate(("AUG_Beta", "AUG_Gold", "AUG_BetaCrown"))]), 10.0)
    return t


def run(tmp_path, states, icons=NO_ICONS, **extra):
    cards = {k: comp_card(k, coded(), blitz=blitz(), metatft=bundle()) for k in ("blitz:alpha", "blitz:beta", "blitz:gamma")}
    path = tmp_path / "input.json"
    path.write_text(json.dumps({"states": states, "icons": icons, "cards": cards, **extra}, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([NODE, str(ROOT / "tests" / "js" / "panel_render.js"), str(ROOT / "cloudpeak" / "web"), str(path)],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def out_state():
    m = match()
    m["me"].update(health=-3, alive=False)
    m["players"][0].update(health=-3, alive=False)
    return state(match=m)


@needs_node
def test_each_phase_gets_its_layout_and_portraits_are_drawn_only_for_cached_ids(tmp_path):
    states = {"mid": state(), "offer": state(offer_tracker()), "locked": state(plan=["lock:blitz:alpha"]), "out": out_state(),
              "none": state(match=None, hud=None)}
    assert [states[k]["view"]["phase"] for k in states] == ["planning", "offer", "planning", "out", "none"]
    icons = {**NO_ICONS, "champions": ["C", "E", "F", "A"], "items": ["T_Beta_Emblem", SPAT]}
    res = run(tmp_path, states, icons)
    r = res["_states"]
    assert [r[k]["mode"].split()[1] for k in states] == ["mode-game", "mode-offer", "mode-game", "mode-nogame", "mode-nogame"]
    # a new layout (game -> offer -> game -> home) starts at the page's top; the same layout keeps its scroll
    assert [r[k]["scrolls"] for k in states] == [0, 1, 2, 3, 3]
    for name, x in r.items():
        assert x["errors"] == [], (name, x["errors"])
        assert set(x["portraits"]) <= {"C", "E", "F", "A"}, name  # only cached ids get an <img>
        shown = x["text"] + "\n" + x["titles"]
        assert not re.search(r"\[object Object\]|undefined|\bnull\b|NaN", shown), (name, shown[:300])
        # no data source on a game page; out of a game 开局准备's 准备好了没有 says how old each source's data is, by name
        sources = "" if name in ("out", "none") else "Blitz|MetaTFT|Academy|"
        assert not re.search(sources + r"结算文件|合成 [+−-]", shown), (name, re.findall(r".{0,20}(?:" + sources + r"结算文件|合成).{0,20}", shown))
    mid = r["mid"]
    assert mid["card"]["name"] == states["mid"]["target"]["name"] and mid["card"]["hexes"] == 28 and mid["card"]["filled"] == 2
    assert mid["verb"] and mid["action"] and mid["alt_rows"] and all(b == ["看卡", "锁定"] for b in mid["alt_rows"])
    assert "单位D" in r["locked"]["name_fallbacks"]  # an uncached champion is drawn as its name
    # a comp with no positions in its source: its units in a row, no empty board
    assert r["locked"]["card"]["hexes"] == 0 and r["locked"]["card"]["unplaced"] == 4 and r["locked"]["card"]["head_buttons"] == ["解锁"]
    assert r["offer"]["offer_cards"] == 3 and r["offer"]["pick_buttons"] == 3 and "阵容卡推荐" in r["offer"]["text"]
    # out of the game: no call, no fast-9 / craft / hand rows; the page says why
    for name in ("out", "none"):
        assert r[name]["verb"] is None and r[name]["stop"] == [] and r[name]["craft_tags"] == [] and "数据停了" not in r[name]["text"], name
        assert not re.search(r"现在能合|继续 D|可以走", r[name]["text"]), name
    assert "已出局 · 第 2 名" in r["out"]["text"] and "赛后对账" in r["out"]["text"]


@needs_node
def test_jazz_card_with_missing_statistics_has_a_neutral_label(tmp_path):
    st = state()
    jazz = {"active": 8, "count": 2, "first": None, "why": "加成 8%", "rank": "弈子统计不全，暂时无法比较两套阵容"}
    st["compcard"]["collab"] = {"label": "3 合奏", "jazz": jazz}
    page = run(tmp_path, {"jazz": st})["_states"]["jazz"]
    assert not page["errors"]
    assert "统计不足" in page["text"] and "弈子统计不全" in page["text"] and "首推" not in page["text"]


@needs_node
def test_kanka_shows_another_comps_card_and_back_returns_to_the_target(tmp_path):
    st = state()
    alt = st["target"]["alternatives"][0]
    clicks = [{"state": "mid", "within": ".alt", "text": "看卡", "then": {"within": ".cc-head", "text": "回到目标"}},
              {"state": "mid", "within": ".alt", "text": "看卡", "nth": 1, "label": "error"}]
    res = run(tmp_path, {"mid": st}, card_errors={st["target"]["alternatives"][1]["key"]: "阵容卡生成失败：ValueError: boom"}, clicks=clicks)
    show, err = res["_clicks"]
    assert show["found"] and show["after"]["card"]["alt"] and show["after"]["card"]["head_buttons"] == ["回到目标", "锁定这套"]
    assert show["after"]["card"]["name"] == comp_card(alt["key"], coded(), blitz=blitz(), metatft=bundle())["name"]  # its own card
    assert show["then_found"] and show["then"]["card"]["name"] == st["target"]["name"] and not show["then"]["card"]["alt"]
    assert err["after"]["error"] == "阵容卡生成失败：ValueError: boom"  # said once


@needs_node
def test_the_planner_code_is_copied_and_its_warning_is_text(tmp_path):
    st = state()
    st["compcard"]["planner"].update(dup=["甲"], note_other="阵容规划最多 10 个棋子，多出的 1 个未放入")
    res = run(tmp_path, {"mid": st}, clicks=[{"state": "mid", "within": ".cc-head", "cls": "cc-copy"}])  # the copy icon, top right
    # the unit that may import as another one is named first, in the copy icon's tooltip (no box of its own)
    assert res["_states"]["mid"]["card"]["planner_note"] == "导入后 甲 可能显示成别的棋子；阵容规划最多 10 个棋子，多出的 1 个未放入"
    assert "planner" not in res["_states"]["mid"]["card"]["sections"]
    assert res["_clicks"][0]["found"] and res["_copied"] == [st["compcard"]["planner"]["code"]]


@needs_node
def test_sentences_wrap_and_only_names_are_cut_to_one_line(tmp_path):
    """A sentence (the call's situation and lines, D 到哪停, the craft advice, the lobby, the tempo line, the
    planner note, the offer's reason and description) is a .para that wraps; a one-line cut (.ell, the whole
    text in its tooltip) is left for names and labels."""
    from test_integrate import bench

    states = {"mid": state(vision={"bench": bench(SPAT, "C_Belt")}), "offer": state(offer_tracker())}
    states["mid"]["compcard"]["planner"].update(dup=["甲"], note_other="阵容规划最多 10 个棋子，多出的 1 个未放入")
    r = run(tmp_path, states)["_states"]
    sentences = r"call-sit|bullet|\bgo\b|\bok\b|\bopt\b|strength|lobby|tempo-line|sub-line|\bwhy\b|desc|t-item"
    for name, x in r.items():
        assert x["errors"] == [], name
        cut = [c for c in x["cut_lines"] if re.search(sentences, c)]
        assert not cut, (name, cut)
    paras = " ".join(r["mid"]["paras"] + r["offer"]["paras"])
    assert all(re.search(k, paras) for k in ("bullet", "tempo-line", "lobby", "strength")), paras  # the planner note: the copy icon's tooltip
    assert re.search(r"\bwhy\b", paras) and not any("nm" in c.split() for c in r["offer"]["cut_lines"] if "a-name" in c)


@needs_node
def test_two_spatulas_and_one_belt_show_one_makeable_card_and_the_other_says_the_belt_is_taken(tmp_path):
    from test_integrate import bench

    st = state(vision={"bench": bench(SPAT, SPAT, "C_Belt")})
    r = run(tmp_path, {"mid": st})["_states"]["mid"]
    assert r["errors"] == []
    assert sum("现在能合" in t for t in r["craft_tags"]) == 1
    assert any("腰带已算给金铲铲（二选一）" in t for t in r["craft_tags"])


@needs_node
def test_one_name_for_each_levelling_line_and_a_long_hex_name_is_smaller(tmp_path):
    st = state()
    st["compcard"]["tempo"].update(type=None, label="Fast 9")
    st["target"]["alternatives"][0]["levelling"] = "fast_10"
    placed = {i for row in st["compcard"]["board"]["cells"] for i in row if i}
    unit = next(u for u in st["compcard"]["units"] if u["id"] in placed)
    unit["name"] = "烈娜塔·戈拉斯克"
    r = run(tmp_path, {"mid": st})["_states"]["mid"]
    shown = r["text"] + r["titles"]
    assert "九五" in r["text"] and "速十" in r["text"] and not re.search(r"fast|速 ?\d", shown, re.I)
    long = [n for n in r["card"]["hex_names"] if n["text"] == "烈娜塔·戈拉斯克"]
    assert long and long[0]["cls"] == "hex-name long"


@needs_node
def test_every_portrait_on_the_board_has_its_name_and_the_card_lists_the_comps_other_copies(tmp_path):
    """Ray 2026-11-30: 一图流给每个弈子的头上写个名字 - a name on each portrait (a long one by its first part, the whole
    name in the tooltip), over the items; none on the strip's small board. 一样的阵容只保留一个: the card's 其他配法 rows
    open the copy's own card in a game."""
    st = state()
    placed = [i for row in st["compcard"]["board"]["cells"] for i in row if i]
    units = {u["id"]: u for u in st["compcard"]["units"]}
    units[placed[0]]["name"] = "烈娜塔·戈拉斯克"
    st["compcard"]["variants"] = [{"key": "blitz:beta", "name": "贝塔 · 二", "source": "blitz", "tier": "B", "avg_place": 4.3, "games": 400,
                                   "plus": ["单位X"], "minus": ["单位Y"]}]
    icons = dict(NO_ICONS, champions=sorted(units))
    r = run(tmp_path, {"mid": st}, icons=icons)["_states"]["mid"]
    nms = r["card"]["hex_nms"]
    assert len(nms) == len(placed) and nms[0]["text"] == "烈娜塔" and "烈娜塔·戈拉斯克" in nms[0]["title"]
    with_items = [n for n in nms if "has-items" in n["cell"]]
    assert with_items  # placed over the items there (panel.css .hex-cell.has-items .hex-nm)
    assert r["card"]["variants"] == [{"text": "B贝塔 · 二Blitz · 均名 4.30 · 400 局多 单位X；少 单位Y", "pick": True}]
    strip = run(tmp_path, {"mid": st}, icons=icons, page="strip")["_states"]["mid"]
    assert strip["card"]["hex_nms"] == []


@needs_node
def test_the_strips_advice_has_no_buttons_and_puts_the_verb_first(tmp_path):
    states = {"mid": state(), "offer": state(offer_tracker()), "out": out_state()}
    r = run(tmp_path, states, page="strip")["_states"]
    for name, x in r.items():
        assert x["errors"] == [] and x["buttons"] == 0, name  # its controls are on the rail, beside it
        assert not re.search(r"\[object Object\]|undefined|\bnull\b|Blitz|MetaTFT|Academy", x["text"] + x["titles"]), name
    assert r["mid"]["verb"] == states["mid"]["view"]["call"]["verb"] and r["mid"]["card"]["name"] == states["mid"]["target"]["name"]
    head = states["offer"]["view"]["offer"]["head"]
    assert r["offer"]["text"].startswith("选 " + "左中右"[head["slot"]]) and head["name"] in r["offer"]["text"]
    assert r["out"]["text"] == "已出局：这局不再给建议" and r["out"]["card"] is None


@needs_node
def test_the_strips_rail_locks_unlocks_and_asks_for_the_next_comp(tmp_path):
    """In a game the rail has two controls: 锁定 (the target on show, by its key) or 解锁 once it is locked for
    this game (the card then says 本局锁定), and 换一套; each posts its action to /api/strip/act. Out of a game,
    after the player is out and with rail=0 there is no rail."""
    states = {"mid": state(), "offer": state(offer_tracker()), "locked": state(plan=["lock:blitz:alpha"]), "pinned": state(plan=["blitz:beta"]),
              "out": out_state(), "none": state(match=None, hud=None)}
    r = run(tmp_path, states, page="strip", clicks=[{"state": "mid", "rail": True, "text": "锁定"}, {"state": "mid", "rail": True, "text": "换一套"},
                                                     {"state": "locked", "rail": True, "text": "解锁"}])
    s = r["_states"]
    key = states["mid"]["target"]["key"]
    assert states["mid"]["target"]["alternatives"] and states["locked"]["target"]["lock"] == "game"
    for name in ("mid", "offer"):
        assert [(b["tag"], b["text"], b["ctl"], b["key"]) for b in s[name]["rail"]] == [("BUTTON", "锁定", "lock", states[name]["target"]["key"]),
                                                                                       ("BUTTON", "换一套", "next", None)], name
        assert not s[name]["no_rail"] and all(b["title"] for b in s[name]["rail"]), name
    assert s["mid"]["name_chips"] == []  # a suggestion: no chip
    assert [(b["text"], b["ctl"], b["key"], b["cls"]) for b in s["locked"]["rail"]] == [("解锁", "unlock", None, "s-ctl on"), ("换一套", "next", None, "s-ctl")]
    assert s["locked"]["name_chips"] == ["本局锁定"] and s["pinned"]["name_chips"] == ["赛前置顶"]
    assert s["pinned"]["rail"][0]["text"] == "锁定"  # a pin can be locked for this game too
    for name in ("out", "none"):
        assert s[name]["no_rail"] and s[name]["rail"] == [], name
    assert all(x["posted"] == [] and x["errors"] == [] for x in s.values())  # a browser tab reports no controls
    assert [c["posts"] for c in r["_clicks"]] == [[{"url": "/api/strip/act", "body": {"action": "lock", "key": key}}],
                                                  [{"url": "/api/strip/act", "body": {"action": "next"}}],
                                                  [{"url": "/api/strip/act", "body": {"action": "unlock"}}]]
    off = run(tmp_path, {"mid": state()}, page="strip", query="?fit=1&win=1&rail=0", window=[560, 250])["_states"]["mid"]
    assert off["no_rail"] and off["rail"] == [] and off["posted"] == [{"url": "/api/strip/controls", "body": {"controls": []}}]
    # a target without alternatives: 换一套 is there, dimmed, and is no control
    lone = state()
    lone["target"]["alternatives"] = []
    rail = run(tmp_path, {"lone": lone}, page="strip")["_states"]["lone"]["rail"]
    assert [(b["tag"], b["text"], b["ctl"], b["cls"]) for b in rail] == [("BUTTON", "锁定", "lock", "s-ctl"), ("SPAN", "换一套", None, "s-ctl off")]


@needs_node
def test_in_the_strip_window_the_page_says_where_its_controls_are(tmp_path):
    """win=1 (the strip window, where the page gets no clicks): each drawing posts the controls' rects as
    fractions of the window to /api/strip/controls - once per layout, again when it changes. There the rail ends
    with 收起, also out of a game."""
    states = {"mid": state(), "same": state(), "locked": state(plan=["lock:blitz:alpha"]), "none": state(match=None, hud=None)}
    s = run(tmp_path, states, page="strip", query="?fit=1&win=1", window=[560, 250])["_states"]
    key = states["mid"]["target"]["key"]
    rects = [[round((400 + 54 * i) / 560, 4), 0.004, round((450 + 54 * i) / 560, 4), 0.124] for i in range(3)]  # the test DOM's made-up layout
    assert [b["text"] for b in s["mid"]["rail"]] == ["锁定", "换一套", "收起"]
    assert s["mid"]["posted"] == [{"url": "/api/strip/controls", "body": {"controls": [
        {"id": "lock", "rect": rects[0], "key": key}, {"id": "next", "rect": rects[1]}, {"id": "hide", "rect": rects[2]}]}}]
    assert s["same"]["posted"] == []  # nothing moved
    assert s["locked"]["posted"][0]["body"]["controls"] == [{"id": "unlock", "rect": rects[0]}, {"id": "next", "rect": rects[1]},
                                                             {"id": "hide", "rect": rects[2]}]
    assert [b["text"] for b in s["none"]["rail"]] == ["收起"] and not s["none"]["no_rail"]
    assert s["none"]["posted"] == [{"url": "/api/strip/controls", "body": {"controls": [{"id": "hide", "rect": rects[0]}]}}]


@needs_node
def test_the_carousels_give_line_moves_under_the_first_row_when_the_rail_leaves_it_no_room(tmp_path):
    """The carousel's first row beside the rail: 选秀 and three items, then 给 <unit> <item>, which the rail cut to 给…
    (980 x 438 and 490 x 219, the carousel's demo state). With no room for it in the row it is a line of its own right
    under the row, the item it is about named first; with room it stays at the row's end."""
    st = state()
    st["view"]["phase"] = "carousel"
    st["items"] = dict(st.get("items") or {}, carousel={"order": [
        {"component": "C_Sword", "name": "暴风大剑", "starts": [{"unit_name": "单位C", "name": "饮血剑"}]},
        {"component": "C_Belt", "name": "巨人腰带", "starts": []}, {"component": "C_Rod", "name": "无用大棒", "starts": []}]})

    def strip(row_px):
        r = run(tmp_path, {"c": st}, page="strip", row_px=row_px)["_states"]["c"]
        assert r["errors"] == [], r["errors"]
        return r["text"]

    assert "无用大棒给 单位C 饮血剑" in strip(2000) and "暴风大剑：给" not in strip(2000)  # room: at the end of the row
    narrow = strip(200)
    assert "无用大棒暴风大剑：给 单位C 饮血剑" in narrow and "无用大棒给" not in narrow  # none: the next line, whole


@needs_node
def test_harden_cores_fields_reach_the_page_a_completed_carousel_the_next_foe_a_maybe_sold_unit_and_utility_items(tmp_path):
    """The integration of 2026-11-30 (harden-core): a carousel of completed items (cloudpeak/carousel.py) says its kind and
    whom each item is for - the strip's 给 U without the item named twice, the card's 选秀 box its order, not the comp's
    components; the next fight's opponent (view.nextfoe) over the opponents with its chance and its odds in words only;
    a unit maybe sold (fielding unsure) marked in 换上; the gear lines' utility tags (one per group)."""
    st = state()
    st["view"]["phase"] = "carousel"
    st["items"] = dict(st.get("items") or {}, carousel={"stage": "5-4", "kind": "completed", "kind_name": "成装", "kind_source": "screen",
                                                         "order": [{"id": "I_Sun", "component": "I_Sun", "name": "日炎斗篷", "why": "core", "unit_name": "单位C",
                                                                    "text": "单位C（主C）出装里还缺的第 1 件", "starts": [{"unit_name": "单位C", "name": "日炎斗篷"}]}]})
    slot = next(p["slot"] for p in st["scout"]["players"] if not p.get("me"))
    st["view"]["nextfoe"] = {"round": "5-5", "state": "likely", "text": "5-5 可能的对手：甲 50% · 乙 50%", "short": "对 甲：五五开",
                             "candidates": [{"slot": slot, "name": "甲", "share": "50%", "tier": "lose", "tier_text": "多半打不过", "why": "他场面第一"}],
                             "win": {"tier": "even", "text": "五五开", "detail": "录像里这一档 30 场赢了 15 场"}}
    st["comps"]["fielding"] = dict(st["comps"].get("fielding") or {}, up=[{"id": "A", "name": "单位A", "star": 1, "unsure": True}], down=[])
    st["view"]["actions_gear"] = {"lines": [{"kind": "make", "text": "做 离子火花（大棒+斗篷）给 单位B", "item": "I_Ion", "parts": [], "utility": "魔抗击碎",
                                             "first_of_kind": True},
                                            {"kind": "spare", "text": "斗篷（装备栏）：……", "same_kind": {"name": "离子火花", "group": "魔抗击碎", "have": "日炎"},
                                             "on_filler": True}], "first": "做 离子火花"}
    r = run(tmp_path, {"c": st})["_states"]["c"]
    assert r["errors"] == [], r["errors"]
    text = r["text"]
    assert "5-4 选秀是成装（读屏）" in text and "日炎斗篷（给 单位C）" in text
    assert "5-5 可能的对手：甲 50% · 乙 50%" in text and "下一场 50% · 多半打不过" in text and "%胜" not in text
    assert "可能已卖掉" in text
    assert "魔抗击碎" in text and "同类已有" in text and "挂件上" in text and "主C 的装备之后先做这件" in r["titles"]
    s = run(tmp_path, {"c": st}, page="strip", row_px=2000)["_states"]["c"]
    assert s["errors"] == [] and "成装选秀" in s["text"] and "给 单位C" in s["text"] and "给 单位C 日炎斗篷" not in s["text"]


@needs_node
def test_a_utility_fill_is_marked_in_the_build_and_on_the_board_and_the_hand_decides_it_in_a_game(tmp_path):
    """Ray 2026-12-05 (阵容里没有自带重伤的弈子，就先做重伤装；副C、副T 的第一件就是功能装): the card's own fills
    (compcard.utility_onto) - the item marked in the build and on the board, a line under the builds with its tag, who wears
    it and what it replaces; in a game the hand's (view.craft.components.holders) in their place, the strip's build too;
    the wound make line says 先做."""
    fill = {"group": "wound", "group_name": "重伤", "unit": "F", "unit_name": "单位F", "item": "I_Sun", "item_name": "日炎斗篷",
            "replaces": "I_Blade", "replaces_name": "大剑", "tag": "补重伤", "text": "阵容里没有自带重伤的弈子，给单位F补日炎斗篷，替换大剑"}
    st = state()
    cc = st["compcard"]
    sun = {"id": "I_Sun", "name": "日炎斗篷", "core": False, "fill": fill}
    cc["carries"][0]["items"] = [sun]
    next(u for u in cc["units"] if u["id"] == "F")["items"] = [sun]
    cc["utility_fills"] = [fill]
    comps = (st["view"].get("craft") or {}).get("components")
    assert comps and any(h["unit"] == "F" for h in comps["holders"])  # the panel's own: the hand's build for 单位F
    comps["holders"] = []  # no hand: the card's own
    r = run(tmp_path, {"c": st})["_states"]["c"]
    assert r["errors"] == [], r["errors"]
    assert "补重伤" in r["text"] and "单位F 带 日炎斗篷（替换大剑）" in r["text"]
    assert "日炎斗篷（补重伤：阵容里没有自带重伤的弈子，给单位F补日炎斗篷，替换大剑）" in r["titles"]
    # in a game the hand makes 红霸符 for it instead: the card and the strip draw the hand's build, the gear line says 先做
    red = dict(fill, item="I_Red", item_name="红霸符", text="阵容里没有自带重伤的弈子，给单位F补红霸符，替换大剑")
    st["view"]["craft"] = dict(st["view"].get("craft") or {}, components={
        "build": [], "keep": [], "use": [], "spare": [], "every_used": True, "first": None, "carry_name": None, "missing": [],
        "holders": [{"unit": "F", "shown_build": [{"id": "I_Red", "name": "红霸符"}], "fills": [red]}]})
    make = {"kind": "make", "text": "做 红霸符（大剑+腰带）给 单位F", "item": "I_Red", "parts": [], "utility": "重伤", "first_of_kind": True,
            "priority": "wound"}
    st["view"]["actions_gear"] = {"lines": [make], "first": make["text"], "first_line": make}
    r = run(tmp_path, {"c": st})["_states"]["c"]
    assert r["errors"] == [], r["errors"]
    assert "单位F 带 红霸符（替换大剑）" in r["text"] and "单位F 带 日炎斗篷" not in r["text"] and "先做" in r["text"]
    assert "重伤装最先做" in r["titles"]
    s = run(tmp_path, {"c": st}, page="strip", row_px=2000)["_states"]["c"]
    assert s["errors"] == [] and "补重伤" in s["text"] and "先做" in s["text"]
    assert "红霸符（补重伤：阵容里没有自带重伤的弈子，给单位F补红霸符，替换大剑）" in s["titles"]


@needs_node
def test_the_first_carousel_says_it_holds_no_items_instead_of_a_pick(tmp_path):
    """use-first 5a746ee (cloudpeak/carousel.py RULE_FIRST, 11 of 11 recorded games): the 1-1 carousel holds no items - a
    unit gives a fixed reward; its order is empty and its headline says so. The page's 选秀 panel, the card's 选秀 box
    (not the comp's component order as if it were on it) and the strip's first row say that line."""
    st = state()
    st["view"]["phase"] = "carousel"
    st["items"] = dict(st.get("items") or {}, carousel={"stage": "1-1", "kind": None, "kind_name": None, "kind_source": None, "offered": None,
                                                         "order": [], "headline": "1-1选秀没有装备：场上一个弈子给固定奖励",
                                                         "note": "1-1：没有装备，场上一个弈子给固定奖励（录像 11 局都是这样）"})
    r = run(tmp_path, {"c": st})["_states"]["c"]
    assert r["errors"] == [], r["errors"]
    assert r["text"].count("1-1选秀没有装备：场上一个弈子给固定奖励") == 2  # the 选秀 panel and the card's box
    assert "录像 11 局都是这样" in r["titles"] and "选秀先拿" not in r["text"]
    s = run(tmp_path, {"c": st}, page="strip", row_px=2000)["_states"]["c"]
    assert s["errors"] == [] and "1-1 没有装备：场上一个弈子给固定奖励" in s["text"] and "1-1选秀" not in s["text"]


@needs_node
def test_the_card_says_a_hero_augment_comp_without_its_augment_and_why_a_build_is_off_its_units_role(tmp_path):
    """Ray 2026-11-30 (莉莉娅坦克带战士装吗): the card's line under its head for a comp clustered on a hero augment not
    taken (compcard.needs_hero_note, orange), and the reason under a build off its unit's usual role (off_role_notes)."""
    st = state()
    cc = st["compcard"]
    cc["needs_hero"] = {"augment": "X", "name": "我又蹦又唱", "hero": "L", "hero_name": "莉莉娅", "held": False,
                        "text": "这套要莉莉娅的英雄海克斯「我又蹦又唱」：拿了它莉莉娅才变成输出主C", "without": "没有这张海克斯，莉莉娅就是前排坦克"}
    cc["carries"][0]["off_role"] = {"text": "莉莉娅这套带输出装：英雄海克斯「我又蹦又唱」让莉莉娅变输出（MetaTFT 这套 894 场）"}
    r = run(tmp_path, {"mid": st})["_states"]["mid"]
    assert r["errors"] == [], r["errors"]
    assert "这套要莉莉娅的英雄海克斯「我又蹦又唱」：拿了它莉莉娅才变成输出主C。你没拿到：没有这张海克斯，莉莉娅就是前排坦克" in r["text"]
    assert "让莉莉娅变输出（MetaTFT 这套 894 场）" in r["text"] + r["titles"]


@needs_node
def test_a_main_tanks_build_by_his_statistics_shows_with_the_guides_and_where_the_numbers_are_from(tmp_path):
    """Ray 2026-12-07 (主坦肯定是优先带他胜率最高的那几件装备; tanks.py, compcard._tank_part): the builds column shows the
    comp's main tank though the guide does not list him among its first three carries; under his build a line with its
    average placement and boards, the guide's build with its icons and numbers, and that the numbers are his over all
    comps; the rule in the tooltip, his portrait's tooltip says it all. The guide's build being his best, or his three
    best single items standing in, say so."""
    def it(i, n):
        return {"id": i, "name": n, "icon": None}

    def note(same, source, rows=()):
        return {"rank": 0, "same": same, "source": source, "scope": "all", "min_games": 500, "rule": "主坦按他自己的统计出装（规则）",
                "build": {"items": [it("I_Crown", "冕卫"), it("I_Even", "薄暮法袍"), it("I_Sun", "日炎斗篷")], "avg": 2.96, "games": 3577,
                          "diff": -1.2, "letter": "S", "top4": 0.71, "win": 0.2, "rows": list(rows)},
                "was": {"items": [it("I_Crown", "冕卫"), it("I_Garg", "石像鬼石板甲"), it("I_Stead", "振奋盔甲")], "source": "blitz",
                        "avg": 3.92, "games": 27426}}

    def with_tank(t):
        st = state()
        cc = st["compcard"]
        cc["carries"] = (cc["carries"] * 3)[:3] + [{"id": "E", "name": "单位E", "cost": 1, "star": 2, "alternatives": [], "metatft_builds": [],
                                                    "items": [dict(i, core=False, improvement=None) for i in t["build"]["items"]], "tank": t}]
        return st

    singles = [{"item": it("I_Even", "薄暮法袍"), "games": 9000, "avg": 3.95}, {"item": it("I_Ion", "离子火花"), "games": 5000, "avg": 3.98},
               {"item": it("I_Crown", "冕卫"), "games": 40000, "avg": 4.04}]
    r = run(tmp_path, {"mid": with_tank(note(False, "build")), "same": with_tank(note(True, "build")),
                       "items": with_tank(note(False, "items", singles))})["_states"]
    card = r["mid"]["card"]
    assert r["mid"]["errors"] == [], r["mid"]["errors"]
    assert len(card["builds"]) == 4  # the first three carries and the main tank
    (t,) = card["tank"]
    assert t["rows"][0] == "主坦按统计均名 2.96 · 3577 局" and t["rows"][1].startswith("Blitz原配") and t["rows"][1].endswith("均名 3.92 · 27426 局")
    assert t["icons"] == 3 and t["foot"] == "统计是单位E在所有阵容里的，不只这套"
    assert t["title"].startswith("单位E是主坦，装备按他自己的统计：冕卫、薄暮法袍、日炎斗篷（均名 2.96 · 3577 局）；Blitz原配 冕卫、石像鬼石板甲、振奋盔甲（均名 3.92 · 27426 局）")
    assert t["title"].endswith("主坦按他自己的统计出装（规则）")
    assert any(f.startswith("单位E（主坦）：单位E是主坦") for f in card["build_faces"])
    (s,) = r["same"]["card"]["tank"]
    assert s["rows"] == ["主坦Blitz这套也是他统计最好的 · 均名 2.96 · 3577 局"] and s["icons"] == 0
    (i,) = r["items"]["card"]["tank"]
    assert i["rows"][0] == "主坦按单件统计薄暮法袍 3.95 · 离子火花 3.98 · 冕卫 4.04" and "没有够局数的三件套，取单件前三" in i["title"]


@needs_node
def test_the_items_the_comps_effect_rules_left_out_of_a_build_show_under_it_each_with_its_reason(tmp_path):
    """Ray 2026-12-07 (这个蚂蚱是自带减魔抗的，这个阵容不需要出减法抗装备；主C是法伤，主T为什么要带薄暮; tanks.fit_comp,
    compcard._dropped_part): under a build a line per item the rules left out, its reason; what took the place (by the
    unit's statistics) and the rule in the tooltip, the portrait's tooltip has the lines too."""
    st = state()
    cc = st["compcard"]
    c = dict(cc["carries"][0])
    c["dropped"] = [{"item": {"id": "I_Void", "name": "虚空之杖", "icon": None}, "why": "ability",
                     "text": "虚空之杖：玛尔扎哈的技能已有 30% 魔抗击碎，效果不叠加"},
                    {"item": {"id": "I_Even", "name": "薄暮法袍", "icon": None}, "why": "damage",
                     "text": "薄暮法袍：护甲击碎只对物理伤害有用，本阵容主C打魔法伤害"}]
    c["refit"] = {"source": "build", "avg": 3.39, "games": 5032, "rule": "补位规则"}
    c["dropped_rule"] = "功能装按阵容过滤（规则）"
    cc["carries"] = [c] + cc["carries"][1:]
    r = run(tmp_path, {"mid": st})["_states"]["mid"]
    assert r["errors"] == [], r["errors"]
    (d,) = r["card"]["dropped"]
    assert d["rows"] == ["不带虚空之杖：玛尔扎哈的技能已有 30% 魔抗击碎，效果不叠加", "不带薄暮法袍：护甲击碎只对物理伤害有用，本阵容主C打魔法伤害"]
    assert "空出的位置换成他带着其余几件的最好三件套（均名 3.39 · 5032 局）" in d["title"]
    assert d["title"].endswith("功能装按阵容过滤（规则）\n补位规则")
    assert any("不带虚空之杖：玛尔扎哈的技能已有 30% 魔抗击碎" in f for f in r["card"]["build_faces"])


@needs_node
def test_the_strip_shows_the_next_foe_the_carousels_kind_the_gear_lines_tags_and_a_maybe_sold_unit(tmp_path):
    """Ray 2026-11-30 (小窗没有变化啊 - he plays with the strip): the next foe in one line (view.nextfoe), the carousel's
    kind, source and what was read on it under the call, the gear line whole with its utility tag, and the "?" of a
    unit maybe sold."""
    st = state()
    slot = next(p["slot"] for p in st["scout"]["players"] if not p.get("me"))
    st["view"]["nextfoe"] = {"round": "3-1", "state": "likely", "text": "3-1 可能的对手：甲 50% · 乙 50%",
                             "candidates": [{"slot": slot, "name": "甲", "share": "50%", "tier": "lose"}, {"slot": 99, "name": "乙", "share": "50%"}],
                             "win": {"tier": "lose", "text": "多半打不过"}}
    st["view"]["actions_gear"] = {"lines": [{"kind": "make", "text": "做 离子火花（大棒+斗篷）给 单位B", "utility": "魔抗击碎"}],
                                  "first": "做 离子火花（大棒+斗篷）给 单位B", "first_line": {"kind": "make", "text": "做 离子火花（大棒+斗篷）给 单位B", "utility": "魔抗击碎"}}
    st["view"]["buy"] = dict(st["view"].get("buy") or {}, up=[{"id": "A", "name": "单位A", "star": 1, "unsure": True}], down=[])
    r = run(tmp_path, {"c": st}, page="strip", row_px=2000)["_states"]["c"]
    assert r["errors"] == [], r["errors"]
    assert "下一场 甲 50% · 乙 50% 多半打不过" in r["text"] and "魔抗击碎" in r["text"] and "单位A?" in r["text"]
    car = state()
    car["view"]["phase"] = "carousel"
    car["items"] = dict(car.get("items") or {}, carousel={"stage": "2-4", "kind": "components", "kind_name": "散件", "kind_source": "screen",
                                                          "offered": [{"id": "C_Sword", "name": "暴风大剑", "count": 2}, {"id": "C_Belt", "name": "巨人腰带", "count": 1}],
                                                          "order": [{"component": "C_Sword", "name": "暴风大剑", "offered": 2, "starts": []},
                                                                    {"component": "C_Rod", "name": "无用大棒", "offered": 0, "starts": []}]})
    r = run(tmp_path, {"c": car}, page="strip", row_px=2000)["_states"]["c"]
    assert r["errors"] == [] and "2-4 选秀是散件（读屏） · 台上：暴风大剑×2 巨人腰带" in r["text"]
    assert "无用大棒：台上没读到" in r["titles"]


@needs_node
def test_a_collapsed_strip_window_reads_expand_and_turns_red_when_the_data_is_stale(tmp_path):
    """state.strip_ui.collapsed (the window is cut down to its last control): that control reads 展开 and is
    reported as "show"; with stale data it is red and its tooltip says why, with a screen reading missing orange and
    its tooltip names it (it said nothing of it). A browser tab has no such control."""
    import time

    folded, stuck = state(), state()
    for st in (folded, stuck):
        st["strip_ui"] = {"collapsed": True}
    stuck["capture"]["tick_at"] = time.time() - 60
    s = run(tmp_path, {"folded": folded, "stuck": stuck}, page="strip", query="?fit=1&win=1", window=[560, 250])["_states"]
    last = s["folded"]["rail"][-1]
    assert (last["text"], last["ctl"], last["cls"]) == ("展开", "show", "s-ctl on") and len(s["folded"]["rail"]) == 3
    assert s["folded"]["posted"][0]["body"]["controls"][-1]["id"] == "show"
    last = s["stuck"]["rail"][-1]
    assert (last["text"], last["cls"]) == ("展开", "s-ctl warn") and last["title"].startswith("数据停了")
    tab = run(tmp_path, {"folded": folded}, page="strip")["_states"]["folded"]["rail"]
    assert [b["text"] for b in tab] == ["锁定", "换一套"]
    # a screen reading missing (the note 读不到：X the collapsed strip no longer shows): 展开 is orange with a dot (strip.css),
    # its tooltip names the readings; stale data still makes it red
    from cloudpeak.panel import refresh_view

    unread, both = state(), state()
    for st in (unread, both):
        st["strip_ui"] = {"collapsed": True}
        st["readings"] = {"missing": [{"key": "level", "since": "2-1"}], "derived": [], "conflicts": []}
        refresh_view(st)
    both["capture"]["tick_at"] = time.time() - 60
    s = run(tmp_path, {"unread": unread, "both": both}, page="strip", query="?fit=1&win=1", window=[560, 250])["_states"]
    last = s["unread"]["rail"][-1]
    assert (last["text"], last["ctl"], last["cls"]) == ("展开", "show", "s-ctl read") and "等级读不到（2-1 起）" in last["title"]
    assert s["both"]["rail"][-1]["cls"] == "s-ctl warn"


@needs_node
def test_the_strip_window_scales_the_design_to_its_size_and_a_browser_tab_does_not(tmp_path):
    """/strip?fit=1 (the strip window): the frame is laid out at the 560 x 250 design and scaled to the window,
    whatever the window's size in CSS px; a window of another shape keeps the smaller scale and the extra room.
    Without fit=1 (a browser tab, a strip placed by hand) nothing is scaled."""
    st = {"mid": state()}

    def frame(window, query="?fit=1"):
        r = run(tmp_path, st, page="strip", query=query, window=list(window))["_states"]["mid"]
        assert r["errors"] == [] and r["card"]["name"] == st["mid"]["target"]["name"]
        size = {k: float(v[:-2]) for k, v in r["frame"].items() if k != "transform"}
        return r["html"], size, r["frame"].get("transform")

    assert frame((490, 219)) == ("fit", {"width": 560.0, "height": pytest.approx(250, abs=0.5)}, "scale(0.875)")  # a 1080p game at 100 %
    assert frame((980, 438)) == ("fit", {"width": 560.0, "height": pytest.approx(250, abs=0.5)}, "scale(1.75)")  # 4K at 100 %
    assert frame((560, 250))[2] == "scale(1)" and frame((280, 125))[2] == "scale(0.5)"  # 4K at 175 %; 1080p at 175 %
    html, size, transform = frame((877, 292))  # a 3440 x 1440 game: wider than the design
    assert size == {"width": pytest.approx(877 / (292 / 250)), "height": pytest.approx(250)} and transform.startswith("scale(1.168")
    assert frame((490, 219), query="") == ("", {}, None)


def items_state():
    """The planning state with built items (the synthetic set has none on its board): an alternative my two items
    suit (one has to move to its main carry, the tank item stays on the tank) and the target they do not."""
    st = state()
    alt, t = st["target"]["alternatives"][0], st["target"]
    v = st["view"]
    v["gear_held"] = {"completed": [{"item": "I_IE", "name": "无尽", "where": "board", "where_text": "在单位G身上"},
                                    {"item": "I_Plate", "name": "板甲", "where": "bench", "where_text": "装备栏"}],
                      "components": [{"item": "C_Rod", "name": "杖", "where": "bench", "where_text": "装备栏"}],
                      "bench_read": True, "early": True, "missing": []}
    v["gear"] = {
        alt["key"]: {"carry": "D", "carry_name": "单位D", "carry_cost": 4, "matched": 2, "held": 2,
                     "assigned": [{"item": "I_IE", "name": "无尽", "to_unit": "D", "to_name": "单位D", "to_cost": 4, "fit": 1.0, "core": True,
                                   "from": "在单位G身上", "remover": True},
                                  {"item": "I_Plate", "name": "板甲", "to_unit": "E", "to_name": "单位E", "to_cost": 2, "fit": 0.7, "core": True, "from": "装备栏"}],
                     "missing": [{"item": "I_DB", "name": "死亡之刃", "count": 2, "have": ["杖"]}], "reach": True, "shared": 3.0, "far": None},
        t["key"]: {"carry": "B", "carry_name": "单位B", "carry_cost": 3, "matched": 1, "held": 2,
                   "assigned": [{"item": "I_Plate", "name": "板甲", "to_unit": "E", "to_name": "单位E", "to_cost": 2, "fit": 0.7, "core": False, "from": "装备栏"}],
                   "missing": [], "reach": False, "shared": 1.0, "far": "你场上和它相同的棋子只有 1 个（不到 3 个）：装备不算进它的分数",
                   "moves": "板甲（装备栏）→ 单位E"},
    }
    alt["items_better"] = True
    v["alternatives"][alt["key"]]["tags"].append({"text": "装备合 2/2", "tone": ""})
    return st


@needs_node
def test_the_left_column_says_what_to_do_with_my_items_and_the_card_no_longer_does(tmp_path):
    """现在做什么: the call on top, then the blocks of the moment, each only when it has something to say - 装备 (view.
    actions_gear: one action a line, its kind tagged, four lines then "+N 条"), 纹章 (view.craft.emblems, moved from the
    card), 羁绊天梯 (view.situation.ladder, text only); the alternatives head the right column, the opponents under them. The
    card has no 装备 section, no 散件 box, no unit table and no item line under its head (an alternative's card neither);
    under the line about the target a smaller line says what of mine the target uses (view.status.uses)."""
    st = items_state()
    v = st["view"]
    lines = [{"kind": "make", "text": "做 无尽（剑+拳套）给 单位B"}, {"kind": "move", "text": "无尽：在单位G身上 → 单位D（要拆卸器或卖掉它）"},
             {"kind": "idle", "text": "板甲（装备栏）：计划里没人用"}, {"kind": "far", "text": "你场上和它相同的棋子只有 1 个（不到 3 个）：装备不算进它的分数"},
             {"kind": "make", "text": "做 死亡之刃（剑+剑）给 单位B"}]
    v["actions_gear"] = {"lines": lines, "first": lines[0]["text"]}
    v["craft"] = {"emblems": [{"item": "T_Beta_Emblem", "name": "贝塔纹章", "where": "装备栏", "in_target": True, "effect": "贝塔 3 → 4", "trait": "贝塔",
                               "holder": None, "play": None}], "bases": []}
    v["situation"] = dict(v["situation"], ladder={"augment": "羁绊天梯", "picked": True, "mine": 2, "mine_names": ["贝塔", "阿尔法"],
                                                  "comps": [{"key": "blitz:alpha", "name": "阿尔法·单位D", "count": 3, "names": ["阿尔法", "贝塔", "伽马"]}]})
    clicks = [{"state": "mid", "within": '[data-name="alts"]', "text": "看卡"}]
    res = run(tmp_path, {"mid": st, "plain": state()}, icons={**NO_ICONS, "items": ["T_Beta_Emblem"]}, clicks=clicks)
    r = res["_states"]["mid"]
    assert r["errors"] == [] and not r["items_block"] and r["gear"] is None
    cols = r["columns"]
    order = ["call", "shop", "stop", "gear", "field", "emblems", "unlocks", "ladder"]
    got = [n for n in cols["left"] if n in order]
    assert cols["left"][0] == "call" and got == sorted(got, key=order.index) and {"gear", "emblems", "ladder"} <= set(got), cols
    assert cols["right"][0] == "alts" and "alts" not in cols["left"] and cols["right"][1:] in ([], ["scout"])
    g = r["gear_block"]
    assert [x["text"] for x in g["lines"]] == ["做" + lines[0]["text"][2:], "挪" + lines[1]["text"], "闲" + lines[2]["text"], "远" + lines[3]["text"]]
    assert [x["cls"] for x in g["lines"]] == ["gear-act k-make", "gear-act k-move", "gear-act k-idle", "gear-act k-far"]
    assert g["more"] == "+1 条" and g["more_title"] == lines[4]["text"] and g["buttons"] == []
    assert r["emblems"] == ["贝塔纹章装备栏→ 贝塔 3 → 4"]
    assert r["ladder"] == {"title": "羁绊天梯", "lines": ["你现在开了 2 个非唯一羁绊：贝塔、阿尔法", "阿尔法 · 单位D · 3 个羁绊：阿尔法、贝塔、伽马"], "buttons": []}
    sections = r["card"]["sections"]
    assert not {"card-gear", "card-craft", "card-combine"} & set(sections) and r["card"]["gear_line"] is None
    assert r["uses_line"] == v["status"]["uses"]["text"] and "装备更合" in r["text"]
    tag = next(x for x in r["alt_tags"] if x["text"] == "装备合 2/2")
    assert "items" in tag["cls"] and tag["title"] == "你的 2 件成装，这套的出装棋子用得上 2 件"
    # nothing to do with the items, no emblem, no ladder: no block
    plain = res["_states"]["plain"]
    # components only (a belt kept for the spatula, a rod nobody uses yet): the component plan's 留 / 余 rows still make the
    # block (they did not draw at all before the plan, view.craft.components)
    assert [x["cls"] for x in plain["gear_block"]["lines"]] == ["gear-act k-keep", "gear-act k-spare"]
    assert plain["gear_block"]["lines"][0]["text"].startswith("留腰带（装备栏）") and plain["gear_block"]["lines"][1]["text"].startswith("余杖")
    assert plain["ladder"] is None and len(plain["emblems"] or []) == len((state()["view"].get("craft") or {}).get("emblems") or [])
    show = res["_clicks"][0]
    assert show["found"] and show["after"]["card"]["alt"] and show["after"]["gear"] is None
    assert not {"card-gear", "card-craft", "card-combine"} & set(show["after"]["card"]["sections"])


@needs_node
def test_the_cards_augment_row_and_carousel_box_come_with_the_game(tmp_path):
    """view.situation: the card's row of recommended augments only while an augment pick is still ahead, its 选秀 box only
    in the round before a shared carousel and in it; without the field (an older server) both as before."""
    def with_sit(**kw):
        st = state()
        cc = st["compcard"]
        cc["augments"] = [{"id": "AUG_Beta", "name": "贝塔之力", "rarity": "gold"}]
        cc["carousel"] = [{"id": "C_Sword", "name": "暴风大剑"}]
        if kw:
            st["view"]["situation"] = dict(st["view"]["situation"], **kw)
        else:
            st["view"].pop("situation", None)
        return st

    r = run(tmp_path, {"ahead": with_sit(aug_row=True, carousel_soon=True), "done": with_sit(aug_row=False, carousel_soon=False),
                       "none": with_sit()})["_states"]
    assert r["ahead"]["card"]["augs"] == ["贝塔之力"] and "card-carousel" in r["ahead"]["card"]["sections"]
    assert r["done"]["card"]["augs"] == [] and "card-carousel" not in r["done"]["card"]["sections"] and "card-tempo" in r["done"]["card"]["sections"]
    assert r["none"]["card"]["augs"] == ["贝塔之力"] and "card-carousel" in r["none"]["card"]["sections"]
    assert all(x["errors"] == [] for x in r.values())


@needs_node
def test_each_augment_card_says_which_comp_leads_if_it_is_taken_and_the_trait_ladder_is_on_its_card(tmp_path):
    """view.situation.offer_turn: 选它 → 还是「X」 when the target stays, 选它 → 推荐转向「X」 when another comp would lead
    (text only); 羁绊天梯 offered: its block on that card; picked before: a panel of its own under the cards."""
    st = state(offer_tracker())
    sit = st["view"]["situation"]
    target = spaced(sit["offer_turn"]["AUG_Beta"]["name"])
    sit["offer_turn"]["AUG_Gold"] = {"key": "blitz:alpha", "name": "阿尔法·单位D", "same": False}
    ladder = {"augment": "金币", "picked": False, "mine": 1, "mine_names": ["贝塔"],
              "comps": [{"key": "blitz:gamma", "name": "伽马·单位J", "count": 4, "names": ["伽马", "贝塔", "阿尔法", "德尔塔"]}]}
    sit["ladder"] = ladder
    picked = state(offer_tracker())
    picked["view"]["situation"]["ladder"] = dict(ladder, augment="羁绊天梯", picked=True)
    r = run(tmp_path, {"offer": st, "picked": picked})["_states"]
    o = r["offer"]
    assert o["errors"] == [] and o["offer_cards"] == 3
    assert o["offer_turns"] == ["选它 → 还是「" + target + "」", "选它 → 推荐转向「阿尔法 · 单位D」", "选它 → 还是「" + target + "」"]
    assert o["offer_ladder"] == [None, ["你现在开了 1 个非唯一羁绊：贝塔", "伽马 · 单位J · 4 个羁绊：伽马、贝塔、阿尔法、德尔塔"], None]
    assert o["ladder"] is None
    p = r["picked"]
    assert p["offer_ladder"] == [None, None, None] and p["ladder"]["title"] == "羁绊天梯" and p["ladder"]["buttons"] == []


@needs_node
def test_live_session_reconnects_and_serializes_plan_edits():
    subprocess.run([NODE, str(ROOT / "tests/js/live_session.js"), str(ROOT / "cloudpeak/web/core.js")],
                   check=True, timeout=10)


@needs_node
def test_quick_search_and_first_pin_keep_the_other_pins_and_lock(tmp_path):
    import time

    home = home_data()
    home["fetched_at"] = {"metatft": time.time() - 120, "blitz": time.time() - 240}
    st = state(match=None, hud=None, plan=["blitz:alpha", "blitz:beta", "lock:blitz:gamma"])
    st.pop("recommend", None)
    st.pop("blitz", None)
    title = next(c["name"] for c in home["comps"] if c["key"] == "blitz:gamma")
    clicks = [{"state": "idle", "text": "设为首选"},
              {"state": "idle", "within": ".h-finder", "cls": "app-search", "type": title,
               "then": {"within": ".h-finder", "text": "置顶"}},
              {"state": "idle", "within": ".h-finder", "cls": "app-search", "type": "没有这种阵容"}]
    result = run(tmp_path, {"idle": st}, home=home, clicks=clicks)
    assert result["_startup"] == ["/api/icons"]
    ready = {k: v for k, v, _ in result["_states"]["idle"]["home"]["ready"]}
    assert ready["读数"] == "进对局后检查" and ready["MetaTFT 统计"] == "2 分钟前取的" and ready["Blitz 阵容"] == "4 分钟前取的"
    promote, find, empty = result["_clicks"]
    assert promote["posts"][0]["body"]["comps"] == ["blitz:beta", "blitz:alpha", "lock:blitz:gamma"]
    assert find["then_posts"][0]["body"]["comps"] == ["blitz:alpha", "blitz:beta", "blitz:gamma", "lock:blitz:gamma"]
    assert "没有匹配的阵容" in empty["after"]["text"]


@needs_node
def test_out_of_a_game_the_home_page_is_the_pre_game_check_with_the_last_game_the_data_and_the_pins(tmp_path):
    """开局准备: pins, searchable comps, connection and data age, and the last game when available."""
    import time

    home = home_data()
    none, last = state(match=None, hud=None), state(match=None, hud=None)
    none["recommend"]["fetched_at"] = time.time() - 3 * 3600
    none["blitz"] = {"state": "error", "error": "HTTP 503", "fetched_at": time.time() - 30 * 3600}
    none["sheets_sync"] = {"state": "ok", "error": None, "at": None}
    none["set"]["sheets_updated"] = "2026-11-27"
    last["last_game"] = {"game_id": "1", "placement": 4, "ended_at_text": "21:05"}
    pinned = state(match=None, hud=None, plan=["blitz:alpha"])
    clicks = [{"state": "pinned", "within": ".h-pins", "cls": "h-tile", "then": {"within": ".cc-head", "text": "取消置顶"}}]
    res = run(tmp_path, {"none": none, "out": out_state(), "last": last, "pinned": pinned}, home=home, clicks=clicks)
    r = res["_states"]
    h = r["none"]["home"]
    assert r["none"]["errors"] == [] and h["blocks"] == ["h-pins", "h-finder", "h-ready"]
    assert h["nav"] == ["跟随系统", "浅色", "深色"] and h["where"] == "不在对局中"  # links straight on the bar; the theme switch's buttons
    assert h["nav_items"] == [x + [x[1] == "#"] for x in NAV_ITEMS] and h["nav_seps"] == 0 and h["old"] is None
    ready = {k: (v, tone) for k, v, tone in h["ready"]}
    assert ready["MetaTFT 统计"] == ("3 小时前取的", "t-ok")
    assert ready["Blitz 阵容"][0].startswith("更新失败：HTTP 503；现在用的是30 小时前取的") and ready["Blitz 阵容"][1] == "t-bad"
    assert ready["TFT Academy 榜单"] == ("2026-11-27 更新的", "t-ok") and ready["面板连接"] == ("已连接", "t-ok")
    assert h["pin_empty"] == "暂未置顶，开局后根据来牌和装备推荐阵容阵容表" and h["table_links"] == ["#comps"]
    assert h["tiers"] == [] and h["fits"] == [] and h["ladder"] == [] and h["augs"] == [] and not h["modal_open"]
    out = r["out"]["home"]
    assert out["blocks"][-2] == "h-last" and "已出局 · 第 2 名" in out["out"] and "赛后对账" in r["out"]["text"]
    assert r["last"]["home"]["blocks"][-2] == "h-last" and r["last"]["home"]["out"] == "第 4 名21:05 结束"
    alpha = next(c for c in home["comps"] if c["key"] == "blitz:alpha")
    assert r["pinned"]["home"]["blocks"] == ["h-pins", "h-finder", "h-ready"] and len(r["pinned"]["home"]["pins"]) == 1 and r["pinned"]["home"]["pin_empty"] is None
    assert r["pinned"]["home"]["tile_titles"] == [] and alpha["name"].split("·")[0].strip() in r["pinned"]["home"]["pins"][0]
    unpin = res["_clicks"][0]
    assert unpin["found"] and unpin["after"]["home"]["modal_open"] and unpin["after"]["home"]["modal_buttons"] == ["取消置顶", "关闭"]
    assert unpin["then_posts"] == [{"url": "/api/plan", "body": {"comps": []}}]


NAV_ITEMS = [["实时教练", "#"], ["阵容", "#comps"], ["弈子", "#/units"], ["装备", "#/items"], ["海克斯", "#/augments"], ["复盘", "/review"]]


def spaced(name):
    """A comp's name as the page spaces it (core.js spaced): 国风·霞 -> 国风 · 霞."""
    return name if " · " in name else name.replace("·", " · ")


def with_metatft(home):
    """/api/home's comps with a MetaTFT comp no Blitz comp links to (home.py metatft_tiered): no letter of its own, put
    in B by its average place 4.52 (after gamma's 4.4), clustered on the hero augment 金币; beta's carry and units. Beta
    needs an emblem (home.py: Blitz's first emblem win condition)."""
    beta = next(c for c in home["comps"] if c["key"] == "blitz:beta")
    home["comps"].append(dict(beta, key="metatft:9", ids=["metatft:9", "9"], card="metatft:9", name="金币 · 单位F", tier="B", tier_from="metatft_avg",
                              avg_place=4.52, top4=None, source="metatft", needs=["AUG_Gold"], emblem=None))
    beta["emblem"] = {"item": "T_Beta_Emblem", "name": "贝塔纹章"}
    return home


@needs_node
def test_out_of_a_game_the_comp_table_shows_the_comps_by_tier_as_portraits_a_cost_tab_filters_and_a_pick_shows_its_card(tmp_path):
    """阵容表 (#comps, the nav's first item): a row of carry portraits per tier (the tier letter and the main trait in the
    corners, 顶 on a pinned one, M on a MetaTFT comp placed by its average place, whose tooltip says so and names the
    augment it needs), 1-5 tabs by the carry's cost; a portrait shows its card under the tiers, 置顶 there pins it."""
    home = with_metatft(home_data())
    names = [c["name"] for c in home["comps"]]  # alpha S, beta A, gamma B, MetaTFT's B
    beta = next(c for c in home["comps"] if c["key"] == "blitz:beta")
    pinned = state(match=None, hud=None, plan=["blitz:gamma"])
    clicks = [{"state": "none", "within": ".h-nav", "cls": "nav-item", "has": "阵容", "then": {"cls": "h-rtile", "nth": 1}, "label": "pick"},
              {"state": "none", "within": ".cc-head", "text": "置顶", "label": "pin"},
              {"state": "none", "cls": "h-costtab", "nth": beta["carry"]["cost"], "label": "cost"}]
    res = run(tmp_path, {"none": state(match=None, hud=None)}, home=home, clicks=clicks)
    pick, pin, cost = res["_clicks"]
    page = pick["after"]["home"]
    assert pick["found"] and page["crows"] == names and "v-comps" in page["view"] and page["title"] == "阵容表"
    assert page["rank_rows"] == ["S 级 1 套", "A 级 1 套", "B 级 2 套"] and page["nav_items"][0] == ["实时教练", "#", False] and page["nav_items"][1] == ["阵容", "#comps", True]
    assert page["rank_sel"] == [names[0]]  # the table opens with its first comp's card, as the reference
    tiles = {t["name"]: t for t in page["tiles"]}
    meta = tiles[names[3]]
    assert [t["tier"] for t in page["tiles"]] == ["S", "A", "B", "B"] and meta["src"] == "M" and tiles[names[2]]["src"] is None
    assert "MetaTFT：没有评级字母，按均名 4.52 排进 B 档" in meta["title"] and "要英雄海克斯「金币」" in meta["title"]
    assert not any(t["mine"] for t in page["tiles"])  # 目标 / 备选 only in a game
    beta_tile = tiles[beta["name"]]  # 转: Blitz counts an emblem among its win conditions
    assert beta_tile["emb"] and beta_tile["src"] == "转" and "要转职：贝塔纹章" in beta_tile["title"] and not meta["emb"]
    assert [t["name"] for t in page["tiles"] if t["emb"]] == [beta["name"]]
    assert pick["then_found"] and pick["then"]["errors"] == [] and pick["then"]["home"]["rank_sel"] == [beta["name"]]
    assert pick["then"]["card"]["name"] == comp_card("blitz:beta", coded(), blitz=blitz(), metatft=bundle())["name"]
    assert pin["found"] and pin["posts"] == [{"url": "/api/plan", "body": {"comps": ["blitz:beta"]}}]
    shown = [c["name"] for c in home["comps"] if c["carry"]["cost"] == beta["carry"]["cost"]]
    assert cost["found"] and cost["after"]["home"]["crows"] == shown and f"{beta['carry']['cost']} 费*" in cost["after"]["home"]["cost_tabs"]
    pins = run(tmp_path, {"pinned": pinned}, home=home, hash="#comps")["_states"]["pinned"]["home"]
    assert [t["pin"] for t in pins["tiles"]] == [False, False, True, False] and pins["rank_sel"] == [names[2]]  # 顶; the first pinned one's card


@needs_node
def test_in_a_game_the_comp_table_is_a_layer_of_portraits_marking_the_target_whose_card_says_this_games_fit_and_locks(tmp_path):
    """In a game 阵容表 on the top bar (or the / key) opens the same portraits over the game page, the target and its
    alternatives marked 目标 / 备选; a portrait closes the layer and shows its card in the middle column (看卡: 回到目标,
    锁定这套), whose line under the head says how it stands in this game (这局：场上 a/b · 可能在手 n · 装备合 a/b ·
    用得上「X」 / 要「X」). Esc closes the layer."""
    st = state()
    st["fit"]["metatft:9"] = {"rank": 4, "on": 2, "maybe": 1, "of": 4, "items": [1, 2], "uses": [], "needs": ["AUG_Gold"], "playable": False}
    home = with_metatft(home_data())
    names = [c["name"] for c in home["comps"]]
    cards = {k: comp_card(k, coded(), blitz=blitz(), metatft=bundle()) for k in ("blitz:alpha", "blitz:beta", "blitz:gamma")}
    cards["metatft:9"] = dict(cards["blitz:beta"], key="metatft:9", name="金币·单位F")
    clicks = [{"state": "mid", "within": ".topbar", "cls": "nav-table", "label": "open"},
              {"state": "mid", "keydown": "/", "label": "key", "then": {"keydown": "Escape"}},
              {"state": "mid", "within": ".topbar", "cls": "nav-table", "label": "show", "then": {"within": ".ct-ov", "cls": "h-rtile", "nth": 0},
               "more": [{"within": ".cc-head", "text": "锁定这套"}]},
              {"state": "mid", "within": ".topbar", "cls": "nav-table", "label": "meta", "then": {"within": ".ct-ov", "cls": "h-rtile", "nth": 3}}]
    res = run(tmp_path, {"mid": st}, home=home, cards=cards, clicks=clicks)
    r = res["_states"]["mid"]
    assert r["table"] is None and r["top_nav"] == [x[0] for x in NAV_ITEMS] and r["fit_line"] is None  # closed until asked; the target's card
    opened, key, show, meta = res["_clicks"]
    t = opened["after"]["table"]
    assert opened["found"] and t["open"] and t["count"].startswith("4 / 4 套") and [x["name"] for x in t["tiles"]] == names
    assert [x["mine"] for x in t["tiles"]] == ["备选", "目标", "备选", None] and t["tiles"][3]["src"] == "M"
    assert [x["emb"] for x in t["tiles"]] == [False, True, False, False]  # 转 in the layer too
    assert not any(x["sel"] for x in t["tiles"]) and opened["after"]["home"] is None  # no card under the tiers: the middle column shows it
    assert key["after"]["table"]["open"] and not key["then"]["table"]["open"]  # / opens it, Esc closes it
    card = show["then"]["card"]
    assert not show["then"]["table"]["open"] and card["alt"] and card["head_buttons"] == ["回到目标", "锁定这套"]
    assert show["then"]["fit_line"].startswith("这局：场上 ") and show["then"]["fit_line"] != "这局："
    assert show["more"][0]["posts"] == [{"url": "/api/plan", "body": {"comps": ["lock:blitz:alpha"]}}]
    assert meta["then"]["fit_line"] in ("这局：场上 2/4 · 可能在手 1 · 装备合 1/2 · 要「金币」", "这局：场上 2/4 · 可能在手 1 · 装备合 1/2 · 要「AUG_Gold」")
    assert all(x["errors"] == [] for x in (opened["after"], show["then"], show["more"][0]["after"], meta["then"]))


@needs_node
def test_a_page_of_the_nav_opens_in_place_of_the_game_and_the_game_comes_back_when_it_moves_on(tmp_path):
    """During a game a page of the nav (here 一图流) opens in place of the game view, its bar starting with 回到对局; the
    fight of the same round keeps it, a new round (or the augment offer, a carousel, the armory) brings the game view
    back by itself, as 回到对局 does."""
    mid = state()
    stage = (mid["view"].get("tempo") or {}).get("stage") or "3-2"
    mid["view"]["tempo"] = dict(mid["view"].get("tempo") or {}, stage=stage)
    fight = json.loads(json.dumps(mid))
    fight["view"]["phase"] = "combat"
    later = json.loads(json.dumps(mid))
    later["view"]["tempo"]["stage"] = stage[:-1] + str(int(stage[-1]) + 1)
    clicks = [{"state": "mid", "within": ".topbar", "cls": "nav-item", "has": "海克斯", "then": {"cls": "app-subnav-item", "has": "效果详表"},
               "label": "open", "more": [{"next": "fight"}, {"next": "later"}]},
              {"state": "mid", "within": ".topbar", "cls": "nav-item", "has": "海克斯", "then": {"cls": "app-subnav-item", "has": "效果详表"},
               "label": "back", "more": [{"within": ".h-nav", "text": "回到对局"}]}]
    res = run(tmp_path, {"mid": mid, "fight": fight, "later": later}, home=home_data(),
              pages={"augments": {"augments": [], "captions": {}}}, clicks=clicks)
    opened, back = res["_clicks"]
    r0 = res["_states"]["mid"]
    assert opened["found"] and opened["after"]["hash"] == "#/augments" and opened["then_found"]
    page = opened["then"]
    assert page["hash"] == "#augments" and "mode-nogame" in page["mode"] and "game-page" in page["mode"]
    assert "v-augments" in page["home"]["view"] and page["home"]["nav_items"][0] == ["回到对局", None, False] and page["home"]["where"].startswith("对局中")
    assert page["home"]["title"] == "海克斯效果详表" and ["海克斯", "#/augments", True] in page["home"]["nav_items"]
    assert page["pnav_where"] == page["home"]["where"] and r0["pnav_where"] == "对局中 · " + stage  # the content pages' bar says it too
    fought, moved = opened["more"]
    assert fought["after"]["hash"] == "#augments" and "game-page" in fought["after"]["mode"]  # the same round's fight: the page stays
    assert moved["after"]["hash"] == "" and "mode-game" in moved["after"]["mode"] and moved["after"]["card"]  # a new round: the game
    assert back["more"][0]["after"]["hash"] == "" and "mode-game" in back["more"][0]["after"]["mode"]
    assert all(x["errors"] == [] for x in (page, fought["after"], moved["after"], back["more"][0]["after"]))


@needs_node
def test_a_unit_on_a_card_of_the_gallery_opens_its_item_tables_over_the_page(tmp_path):
    """Ray 2026-12-07: 一图流的时候我要点开每个弈子都能直接显示他的装备胜率. A unit on a card of 一图流 (its board, 另带 and
    the build column alike) opens the 弈子 page's own tables for it (pages.js T.unitTables, not a copy) in a layer over the
    page: its head with its own average place (what the 名次差 is against), 装备 / 三神装 / 信息差 by kind; 信息差 says
    its rule; Esc closes the layer and the cards stay."""
    item = lambda iid, name, kind="completed": {"id": iid, "name": name, "kind": kind}  # noqa: E731
    stats = {"letter": "S", "avg": 3.2, "diff": -0.9, "top4": 0.8, "win": 0.25, "pick": 0.15}
    build = {"items": [item("I_Blade", "大剑"), item("I_Blade", "大剑"), item("I_Crown", "王冠")], **stats}
    rare = {"items": [item("I_Crown", "王冠"), item("I_Crown", "王冠"), item("I_Blade", "大剑")], **stats, "letter": "A", "pick": 0.01}

    def unit(uid):
        return {"id": uid, "name": "单位" + uid, "cost": 1, "traits": ["阿尔法"], "role": "法系法师", "avg": 4.5, "pick": 0.1, "top4": 0.5, "win": 0.125,
                "items": [{"item": item("I_Blade", "大剑"), **stats}], "builds": [build, rare], "gaps": [rare],
                "rules": {"diff": "名次差 = …", "letter": "评级 …", "gap": "信息差：三件套里评级 S / A …"}}

    clicks = [{"state": "none", "cls": "unit-link", "label": "open", "then": {"within": ".h-unit-layer", "text": "信息差"},
               "more": [{"keydown": "Escape"}]}]
    res = run(tmp_path, {"none": state(match=None, hud=None)}, home=home_data(), hash="#cards",
              pages={"unit": {u: unit(u) for u in "ABCDEFGHIJ"}}, clicks=clicks)
    (opened,) = res["_clicks"]
    assert opened["found"], "no unit on 一图流's cards opens its tables"
    page = opened["after"]["home"]
    assert page["unit_links"] >= 3 and page["modal_open"] is False
    lay = page["unit_layer"]
    assert lay["title"].endswith(" · 装备胜率") and lay["title"].startswith("单位")
    assert "平均排名4.50" in lay["head"] and "登场率10%" in lay["head"] and "1 费" in lay["head"]
    assert lay["tabs"] == ["装备*", "三神装", "信息差"] and lay["rows"] == 1
    gaps = opened["then"]["home"]["unit_layer"]
    assert gaps["tabs"] == ["装备", "三神装", "信息差*"] and gaps["rows"] == 1 and any(n.startswith("信息差：") for n in gaps["notes"])
    assert opened["more"][0]["after"]["home"]["unit_layer"] is None and opened["more"][0]["after"]["home"]["unit_links"] == page["unit_links"]
    assert all(x["errors"] == [] for x in (opened["after"], opened["then"], opened["more"][0]["after"]))
    assert "/api/pages/unit" in res["_fetched"]


@needs_node
def test_a_card_on_my_board_says_so_marks_the_units_placed_since_and_goes_back_to_the_recommended_one(tmp_path):
    """Ray 2026-12-07: 一图流上的弈子我要可以自己挪动位置. A final board on 一图流 can be dragged on (it says how); a comp
    whose board I moved says 我的站位 under it, marks a unit the comp gained since with 新 and names it (on its
    recommended hex), and 恢复推荐站位 drops the save (/api/layout) and draws the card the program answers. (Of the
    synthetic comps only beta has positions: E front, F back.)"""
    from cloudpeak.layouts import apply

    beta = comp_card("blitz:beta", coded(), blitz=blitz(), metatft=bundle())
    assert [(u["id"], u["row"], u["col"]) for u in beta["units"] if u["row"] is not None] == [("E", 0, 0), ("F", 3, 0)]
    mine = apply(beta, {"E": (0, 3), "Gone": (0, 0)})  # saved before the comp had F, with a unit it no longer has
    assert mine["board"]["new"] == ["F"] and mine["board"]["cells"][0][3] == "E" and mine["board"]["cells"][3][0] == "F"
    cards = {k: comp_card(k, coded(), blitz=blitz(), metatft=bundle()) for k in ("blitz:alpha", "blitz:gamma")}
    clicks = [{"state": "none", "text": "恢复推荐站位", "label": "reset"}]
    res = run(tmp_path, {"none": state(match=None, hud=None)}, home=home_data(), hash="#cards", cards={**cards, "blitz:beta": mine},
              layout_reply={"blitz:beta": beta}, clicks=clicks)
    page = res["_states"]["none"]["home"]
    assert page["boards_mine"] == ["我的站位新进阵容：单位F（放在推荐位置）恢复推荐站位"] and page["fresh"] == ["F:新"]
    assert page["can_drag"] == 1 and res["_states"]["none"]["errors"] == []
    (reset,) = res["_clicks"]
    assert reset["found"] and reset["posts"] == [{"url": "/api/layout", "body": {"key": "blitz:beta", "reset": True}}]
    after = reset["after"]["home"]
    assert after["boards_mine"] == ["按住弈子拖到别的格子可调整站位"] and after["fresh"] == [] and after["can_drag"] == 1
    assert reset["after"]["errors"] == []


@needs_node
def test_a_stalled_capture_loop_greys_the_advice_on_both_pages(tmp_path):
    """The stream still pings while the capture loop hangs: capture.tick_at (live's last round) tells. The full view
    says it in one line over the columns, the game page's and the offer page's alike, with since when."""
    import time

    fresh, stuck, offer = state(), state(), state(offer_tracker())
    fresh["capture"]["tick_at"] = time.time()
    stuck["capture"]["tick_at"] = offer["capture"]["tick_at"] = time.time() - 125
    full = run(tmp_path, {"fresh": fresh, "stuck": stuck, "offer": offer})["_states"]
    assert "stale" in full["stuck"]["mode"] and "数据停了" not in full["stuck"]["topbar"]  # no longer a label at the top bar's right end
    # one line over the columns (the child of #app after the top bar): what stopped (the strip's words), since the loop's
    # last round, that what is under it is from before; panel.css dims the columns under it
    since = time.strftime("%H:%M:%S", time.localtime(stuck["capture"]["tick_at"]))
    assert full["stuck"]["stale_banner"] == {"text": "数据停了：截屏循环没在更新 · " + since + " 起，已 2 分钟 · 下面是停之前的建议", "at": 1}
    assert full["offer"]["stale_banner"]["text"].startswith("数据停了：截屏循环没在更新 · ") and "stale" in full["offer"]["mode"]
    assert full["offer"]["offer_cards"] == 3
    assert "数据停了" not in full["fresh"]["text"] and "stale" not in full["fresh"]["mode"] and full["fresh"]["stale_banner"] is None
    strip = run(tmp_path, {"stuck": stuck}, page="strip")["_states"]["stuck"]
    assert strip["text"].startswith("数据停了：截屏循环没在更新") and "起" not in strip["text"]  # the strip says it as before
    # another reason: since the page first got it, or, when the page opened on it, that it was stopped then
    hidden = state()
    hidden["capture"].update(visible=False)
    seen = run(tmp_path, {"fresh": fresh, "hidden": hidden})["_states"]["hidden"]["stale_banner"]["text"]
    assert re.fullmatch(r"数据停了：游戏画面被挡住或最小化 · \d\d:\d\d:\d\d 起 · 下面是停之前的建议", seen), seen
    opened = run(tmp_path, {"hidden": hidden})["_states"]["hidden"]["stale_banner"]["text"]
    assert opened == "数据停了：游戏画面被挡住或最小化 · 打开面板时已经停了 · 下面是停之前的建议"


def home_data():
    """/api/home on the synthetic data, the Blitz comps rated alpha S, beta A, gamma B."""
    from cloudpeak.home import home_payload

    b = blitz()
    for c, tier in zip(b["comps"], (1, 2, 3)):
        c["stats"].update(tier=tier, top4=0.625)
    return json.loads(json.dumps(home_payload(coded(), Sheets(set_key="19"), bundle(), b), ensure_ascii=False))


@needs_node
def test_the_full_view_says_that_the_strip_is_small_on_a_game_window_under_1080_lines(tmp_path):
    """capture.strip_small (live: the strip's smallest text in physical px while the game window is smaller than
    1920 x 1080) is a chip in the full view's top bar during a game, with what to do in its tooltip."""
    small = state()
    small["capture"]["strip_small"] = 7.4
    r = run(tmp_path, {"plain": state(), "small": small})["_states"]
    note = "游戏窗口低于 1080p：游戏条最小字只有 7.4 像素"
    assert note in r["small"]["text"] and "把游戏分辨率调到 1920×1080 或以上" in r["small"]["titles"] and r["small"]["errors"] == []
    assert "游戏窗口低于" not in r["plain"]["text"]  # a strip that is not small says nothing


@needs_node
def test_the_comp_card_is_a_comp_detail_with_its_tier_augments_traits_builds_and_an_early_board(tmp_path):
    """The card as the stats site's comp detail: the tier letter by the name, the copy icon, the recommended augments
    in a row, the trait badges, the carries' builds (the build row, then the other items they hold); the 后期 / 前期
    switch shows a level's lineup on the same board (in a game the level you are at, else the nearest below) and a
    level chip picks another; a comp with no earlier lineups has no switch."""
    st = state()
    cc = st["compcard"]
    cc["stats"]["tier"] = 2
    cc["augments"] = [{"id": "AUG_Beta", "name": "贝塔之力", "rarity": "gold"}, {"id": "AUG_Gold", "name": "金币", "rarity": "silver"}]
    cc["carries"][0]["alternatives"] = [{"id": "C_Belt", "name": "巨人腰带"}, {"id": "C_Rod", "name": "大棒"}, {"id": "C_Bow", "name": "弓"},
                                        {"id": "C_Vest", "name": "锁甲"}]  # a row of three, the fourth alone: no row of one
    empty = [[None] * 7 for _ in range(4)]
    lv2 = [row[:] for row in empty]
    lv2[0][0], lv2[3][2] = "E", "F"
    lv3 = [row[:] for row in lv2]
    lv3[0][1] = "C"
    unit = {u["id"]: {k: u[k] for k in ("id", "name", "cost")} for u in cc["units"]}
    cc["lineups"] = [{"level": 2, "stage": "1-4", "units": [unit["E"], unit["F"]], "cells": lv2, "thin": False},
                     {"level": 3, "stage": "2-1", "units": [unit["E"], unit["F"], unit["C"]], "cells": lv3, "thin": False},
                     {"level": 4, "stage": "2-5", "units": list(unit.values()), "cells": cc["board"]["cells"], "thin": False}]
    clicks = [{"state": "mid", "cls": "cc-switch", "then": {"cls": "cc-lv", "has": "2 级"}}]
    res = run(tmp_path, {"mid": st, "locked": state(plan=["lock:blitz:alpha"])}, clicks=clicks)
    card = res["_states"]["mid"]["card"]
    assert res["_states"]["mid"]["errors"] == []
    assert card["tier"] == "A" and card["copy"] and card["augs"] == ["贝塔之力", "金币"]
    assert card["traits"] == ["st-bronze 贝塔 3"] and card["builds"] == [[1, 3]]
    assert card["hexes"] == 28 and card["filled"] == 2 and "后期" in card["switch"] and card["levels"] == []  # the final board first
    flip = res["_clicks"][0]
    assert flip["found"] and flip["after"]["errors"] == []
    # level 6 in the game: the nearest earlier lineup below the final board's 4 units is level 3 (level 4 is the board itself)
    assert flip["after"]["card"]["filled"] == 3 and flip["after"]["card"]["levels"] == ["2 级 1-4", "3 级 2-1"] and flip["after"]["card"]["hexes"] == 28
    assert flip["then_found"] and flip["then"]["card"]["filled"] == 2
    assert res["_states"]["locked"]["card"]["switch"] is None


@needs_node
def test_a_card_says_what_to_add_at_each_level_past_its_final_board_and_shows_it_on_the_board(tmp_path):
    """升级补人 (compcard.level_ups): past the final board, a level the data has a lineup for says whom it adds and on
    which row, the traits it moves and Blitz's boards; a level with too few boards and one the data lacks say so; TFT
    Academy's 封顶可加 follows. Under 后期 the final board's level and the offered level are chips over the board; picking
    one draws that lineup with the added unit marked 补. In a game the block shows from the final board's level on."""
    st = state()
    cc = st["compcard"]
    n = len(cc["units"])
    unit = {u["id"]: {k: u[k] for k in ("id", "name", "cost")} for u in cc["units"]}
    new = {"id": "Z_New", "name": "新来的", "cost": 4}
    cells = [row[:] for row in cc["board"]["cells"]]
    col = cells[3].index(None)
    cells[3][col] = "Z_New"
    cc["lineups"] = [{"level": n + 1, "stage": "4-2", "units": list(unit.values()) + [new], "cells": cells, "thin": False}]
    cc["level_ups"] = {"final": n, "capped": [{"id": "Y_Cap", "name": "封顶的", "cost": 5}], "note": None, "levels": [
        {"level": n + 1, "stage": "4-2", "missing": False, "thin": False, "boards": 2581, "avg_place": 3.48,
         "adds": [dict(new, icon="", pos=21 + col, row=3, col=col, where="后排")], "drops": [],
         "traits": [{"id": "T_B", "name": "贝塔", "from": 3, "to": 4, "tier_from": 1, "tier_to": 2}]},
        {"level": n + 2, "stage": None, "missing": False, "thin": True, "boards": 4, "avg_place": 3.0, "adds": [], "drops": [], "traits": []},
        {"level": n + 3, "stage": None, "missing": True}]}
    st["view"]["tempo"] = dict(st["view"].get("tempo") or {}, level=n)
    before = json.loads(json.dumps(st))
    before["view"]["tempo"]["level"] = n - 1
    clicks = [{"state": "mid", "cls": "cc-lv", "has": f"{n + 1} 级"}]
    res = run(tmp_path, {"mid": st, "before": before}, clicks=clicks)
    card = res["_states"]["mid"]["card"]
    assert res["_states"]["mid"]["errors"] == []
    assert card["levels"] == [f"{n} 级", f"{n + 1} 级"] and card["added"] == []  # the final board first; thin / missing not offered
    rows = card["levelup"]
    assert len(rows) == 4 and all(x in rows[0] for x in (f"{n + 1} 级", "新来的", "后排", "贝塔 3→4（多一档）", "Blitz 2581 场 · 平均 3.48 名", "约 4-2 到这级"))
    assert rows[1] == f"{n + 2} 级数据里 {n + 2} 级只有 4 场，太少，不给" and rows[2] == f"{n + 3} 级数据里没有 {n + 3} 级的棋盘"
    assert rows[3] == "TFT Academy 封顶可加：封顶的（没分等级，也没给站位）"
    flip = res["_clicks"][0]
    assert flip["found"] and flip["after"]["errors"] == []
    assert flip["after"]["card"]["filled"] == card["filled"] + 1 and flip["after"]["card"]["added"] == ["升级补：新来的"]
    assert res["_states"]["before"]["card"]["levelup"] is None and res["_states"]["before"]["card"]["levels"] == card["levels"]


@needs_node
def test_with_no_comp_chosen_the_game_page_offers_three_comps_with_their_reasons_and_one_click_locks_it(tmp_path):
    """view.choice: the middle shows three cards (the suggestion framed, each its reasons ＋ / －, 选这套 and 看卡) in place
    of the target's card, and the right column no list of alternatives (they are two of the three) - but a card opened in
    its place (看卡) has them there; 选这套 locks that comp for this game; the strip keeps the suggestion's board and names
    the three in its row 阵容 by tier and main carry, unless the line about the target says something (it wins). A locked
    game: the card."""
    built = state(choice=True)
    assert [c["key"] for c in built["view"]["choice"]["comps"]][:1] == [built["target"]["key"]]  # the panel's own: the suggestion first
    st = state()
    t = st["target"]
    alts = [a for a in t.get("alternatives") or []][:2]
    reasons = {"good": [{"key": "coverage", "text": "场上已有 甲、乙"}, {"key": "strength", "text": "强度：均名 3.9"}],
               "bad": [{"key": "contested", "text": "2 个对手在拿它的棋子"}]}
    st["view"]["choice"] = {"comps": [{"key": t["key"], "name": t["name"], "carry_name": "甲", "tier": {"tier": "S"}, "levelling": "速 8",
                                       "avg_place": 3.9, "anchor": None, "suggested": True, "on_board": 2, "of": 8, "reasons": reasons}]
                            + [{"key": a["key"], "name": a["name"], "carry_name": None, "levelling": None, "avg_place": None, "anchor": None,
                                "suggested": False, "on_board": 0, "of": 8, "reasons": {"good": [], "bad": []}} for a in alts]}
    st["view"]["status"] = {"state": "open", "standing": "open", "short": "方向未定", "text": "方向未定：场上只有这套的 2/8 个棋子"}
    clicks = [{"state": "pick", "cls": "pick-btn", "has": "选这套"},
              {"state": "pick", "within": ".pick-choice", "text": "看卡", "nth": 1, "label": "look"}]
    res = run(tmp_path, {"pick": st, "locked": state(plan=["lock:blitz:alpha"])}, clicks=clicks)
    pick = res["_states"]["pick"]
    assert pick["errors"] == [] and pick["card"] is None
    assert pick["text"].count("选这套看卡") == 1 + len(alts) and "还没锁定阵容：选一套" in pick["text"]  # a card's two buttons
    assert "＋ 场上已有 甲、乙" in pick["text"] and "－ 2 个对手在拿它的棋子" in pick["text"] and "这局还没有特别合它的地方" in pick["text"]
    assert "alts" not in pick["columns"]["right"] and "alts" in res["_states"]["locked"]["columns"]["right"]
    # each card laid open (Ray 2026-11-30: UI 留白这么多干啥): the suggestion's card from the state - its tempo and its
    # recommended augments under the reasons, no need for 看卡
    assert "前期" in pick["text"] and "推荐海克斯" in pick["text"]
    post, look = res["_clicks"]
    assert look["found"] and "alts" in look["after"]["columns"]["right"]  # the card took the pick's place: the list is back
    assert post["found"] and any(p["url"] == "/api/plan" and f"lock:{t['key']}" in json.dumps(p["body"]) for p in post["posts"])
    assert res["_states"]["locked"]["card"] is not None and "还没锁定阵容" not in res["_states"]["locked"]["text"]
    said = copy.deepcopy(st)
    said["view"]["status"] = {"state": "close", "standing": "close", "short": "和 乙 那套差不多", "text": "和「乙」差不多"}
    strips = run(tmp_path, {"pick": st, "said": said}, page="strip")["_states"]
    short = lambda n: n.split(" · ", 1)[-1].replace(" · ", "·")  # a comp without a main carry: its name past the trait
    assert "阵容未锁定：S 甲｜" + "｜".join(short(a["name"]) for a in alts) in strips["pick"]["text"] and strips["pick"]["errors"] == []
    assert "和 乙 那套差不多" in strips["said"]["text"] and "未锁定" not in strips["said"]["text"] and strips["said"]["errors"] == []


@needs_node
def test_a_picked_augments_task_is_a_line_under_the_call_and_a_row_of_the_strip_until_it_is_done(tmp_path):
    """view.quests (cloudpeak/quests.py): each task under 现在 - the augment, how far it is or that it cannot be seen, the
    game's own sentence under it; the strip's 任务 row names the first and +N, every one in its tooltip. None: no line."""
    st = state()
    st["view"]["quests"] = [
        {"id": "Q_Slam", "name": "物尽其用", "tier": "gold", "kind": "round", "status": "todo", "progress": "装备栏现在有 1 件装备",
         "text": "在每场玩家对战回合结束时，如果你的备战席没有任何装备(消耗品除外)，获得2经验值。"},
        {"id": "Q_Code", "name": "作弊码", "tier": "silver", "kind": "goal", "status": "unknown", "progress": "进度看不出（读屏和日志里都没有）",
         "text": "当你完成“作弊码”规定的动作序列时，获得1个奖励(每条“作弊码”仅限1次)。"}]
    none = state()
    full = run(tmp_path, {"q": st, "none": none})["_states"]
    assert full["q"]["errors"] == []
    assert "任务物尽其用装备栏现在有 1 件装备在每场玩家对战回合结束时" in full["q"]["text"] and "任务作弊码进度看不出（读屏和日志里都没有）" in full["q"]["text"]
    assert "任务物尽其用" not in full["none"]["text"]
    strip = run(tmp_path, {"q": st}, page="strip")["_states"]["q"]
    assert strip["errors"] == [] and "任务物尽其用：装备栏现在有 1 件装备　+1" in strip["text"]
    assert "作弊码：当你完成" in strip["titles"]


@needs_node
def test_the_card_and_the_strip_draw_the_line_about_the_target_as_the_server_wrote_it(tmp_path):
    """One line about the target, under the card's head and as the strip's 目标 row (view.status), with no control of
    its own (the comp it names is the first alternative, which has them); a target nothing of my board is sunk in is
    labelled 暂定, not 建议; no score anywhere."""
    states = {"mid": state(), "open": state(match=match([{"id": "E", "star": 1, "items": []}]))}
    full = run(tmp_path, states)["_states"]
    strip = run(tmp_path, states, page="strip")["_states"]
    for name, st in states.items():
        s = st["view"]["status"]
        card = full[name]["card"]
        assert card["head_chips"][0] == ("暂定" if s["provisional"] else "建议"), name
        assert (card["status"] or {}).get("text") == s["text"] and (card["status"] or {}).get("buttons", []) == [], name
        # what fixes the target (海克斯定死 / 城邦定死, 2026-11-30) follows the line on the strip
        fx = next((f["text"] for f in (st.get("target") or {}).get("fixed") or [] if f.get("kind") in ("augment", "encounter")), "")
        assert (strip[name]["strip_status"] or {}).get("text") == ("目标" + s["short"] + fx if s["short"] else None), name
        assert "分数比目标高" not in full[name]["text"] and not re.search(r"\d\.\d\d", (card["status"] or {}).get("text") or ""), name
    assert states["open"]["view"]["status"]["provisional"] and states["open"]["view"]["status"]["text"].startswith("方向未定")


def _functions(src):
    """{function name: its source} of a script's top-level ``function NAME(`` blocks (up to the next one)."""
    starts = [(m.start(), m.group(1)) for m in re.finditer(r"^(?:async )?function (\w+)\(", src, flags=re.M)]
    return {name: src[a:(starts[i + 1][0] if i + 1 < len(starts) else len(src))] for i, (a, name) in enumerate(starts)}


def test_only_the_cards_head_the_alternatives_and_the_pick_of_three_lock_a_comp_and_no_score_is_named_on_the_page():
    """One voice: on a game page a comp can be locked from the head of the card on show, from the alternatives' rows
    and, while none is chosen, from the pick of three in the middle (2026-11-30: it takes the alternatives' place) only,
    and opened (看卡) from those (an augment card's 搭配 are that augment's own comps; the comp rows and pins of the
    no-game page are out of a game). Today's page also had 锁定 on 按你的装备 rows and 看卡 on the 九五 rows, the line
    under the card's head and the emblem / Spatula rows."""
    web = ROOT / "cloudpeak" / "web"
    where = {}
    for name in ("app.js", "card.js", "strip.js", "comptable.js"):
        for fn, body in _functions((web / name).read_text(encoding="utf-8")).items():
            for call in re.findall(r"\b(?:actions|a)\.lock\(|\bshowCard\(|\bactions\.show\(", body):
                where.setdefault(call, set()).add(f"{name}:{fn}")
    assert where.get("actions.lock(", set()) | where.get("a.lock(", set()) == {"app.js:altsPanel", "app.js:choiceCard", "card.js:cardHead"}
    # 阵容表's layer (comptable.js) opens a comp's card; its portraits have no lock (锁定这套 is on that card's head)
    assert where.get("showCard(", set()) - {"app.js:showCard"} == {"app.js:altsPanel", "app.js:choiceCard", "app.js:offerCard", "comptable.js:ctPick"}
    # the card's own rows (the line about the target, the emblems) open no other card, but for 同一套的其他配法 (2026-11-30,
    # Ray: 一样的阵容只保留一个 - the copies merged into one entry open from it): card.js variantRows calls the ctx's
    # seeVariant, which the game page's cardArea sets to actions.show
    # and the 合奏 block (2026-12-07, round 34) opens the card of this game's 合奏 group (看合奏阵容卡)
    assert where.get("actions.show(", set()) == {"app.js:cardArea", "app.js:collabPanel"}
    page = "".join((web / n).read_text(encoding="utf-8") for n in ("app.js", "card.js", "strip.js", "comptable.js"))
    assert "总第" not in page and "分数比目标高" not in page


OLD = "程序是旧版本：页面已经更新，正在运行的程序还是旧的。请从托盘「退出」后重新打开（从源代码运行的：关掉 live 再启动）"


@needs_node
def test_a_page_newer_than_the_running_program_says_so_in_one_red_line_under_the_bar(tmp_path):
    """core.js PAGE_API: the state's api number smaller than the page's (none at all: a program from before it), or a
    route the page needs answered with FastAPI's own 404 (no error of the app's), shows one line under the bar - quit
    from the tray and open again - instead of an HTTP 404 or an empty block; the game page and the home page alike."""
    states = {"mid": state(), "none": state(match=None, hud=None)}
    new = run(tmp_path, states, home=home_data(), api=4)["_states"]
    old = run(tmp_path, states, home=home_data(), api=3)["_states"]
    gone = run(tmp_path, {"none": states["none"]}, api=4, gone=["/api/home"])["_states"]["none"]
    assert new["mid"]["old"] is None and new["none"]["home"]["old"] is None and new["none"]["errors"] == []
    assert old["mid"]["old"] == OLD and old["none"]["home"]["old"] == OLD and old["mid"]["errors"] == []
    assert gone["home"]["old"] == OLD and "HTTP 404" not in gone["text"] and gone["errors"] == []


def test_the_pages_expect_the_api_number_the_server_says():
    """The number a page needs of the running program (core.js PAGE_API; the review page, which loads no core.js, its
    own REVIEW_API) is the server's (server.API): bumped together, or a page would call a current program old."""
    from cloudpeak.server import API

    web = ROOT / "cloudpeak" / "web"
    page = re.search(r"^const PAGE_API = (\d+);", (web / "core.js").read_text(encoding="utf-8"), flags=re.M)
    review = re.search(r"^const REVIEW_API = (\d+);", (web / "review.js").read_text(encoding="utf-8"), flags=re.M)
    assert page and review and int(page.group(1)) == int(review.group(1)) == API


@needs_node
def test_the_card_names_the_comps_radiant_picks_the_emblem_it_needs_and_the_units_to_unlock(tmp_path):
    """The comp card: under the builds 光装推荐 (Ray 2026-12-07: 谁带光明装胜率最高; pages.radiant_picks): a table of the
    units that gain most from a radiant item and their best ones - the unit once, the item, 名次差 (the sort, said in the
    head), 登顶率, 前四率, 局数; the rule in its tooltip, each item's numbers in words in its own; none when the server has
    none); 转职 (the emblem Blitz counts among the win conditions, 给 its holder,
    Blitz's difference and how common it is, a plain note on that difference, TFT Academy's sentences as written; on the
    target's card in a game where I stand: 手里有 / 能合 / 这套缺转职); 要解锁 (each unit's condition and the data's level as
    the data says it, the authors' sentences; without the condition, how to get it). In a game the left column's 要解锁
    holds the units not had yet, after 装备 and before 羁绊天梯."""
    st = state()
    cc = st["compcard"]
    blade = {"id": "I_RadiantBlade", "name": "光明版大剑", "kind": "radiant"}
    bow = {"id": "I_RadiantBow", "name": "光明版弓", "kind": "radiant"}
    cc["radiant"] = {"units": [{"id": "F", "name": "单位F", "cost": 2, "items": [
                         {"item": blade, "diff": -0.82, "letter": "S", "games": 3030, "avg": 3.61, "top4": 0.702, "win": 0.127},
                         {"item": bow, "diff": -0.41, "letter": "A", "games": 1340, "avg": 3.9, "top4": 0.65, "win": 0.2}]},
                               {"id": "E", "name": "单位E", "cost": 1, "items": [
                         {"item": bow, "diff": -0.2, "letter": "B", "games": 812, "avg": 4.1, "top4": 0.6, "win": None}]}],
                     "min_games": 500, "rule": "光明装推荐：按名次差排序"}
    cc["emblems_needed"] = [{"item": "T_Beta_Emblem", "name": "贝塔纹章", "trait": "Beta", "trait_name": "贝塔", "holder": {"id": "F", "name": "单位F"},
                             "better": 0.61, "pick_rate": 0.234}]
    cc["emblem_tips"] = ["Play 6 Beta only with emblem."]
    unlock_f = {"id": "F", "name": "单位F", "cost": 2, "text": "仅1个弈子处在战场的前两排。", "level": 8, "tips": ["Position to unlock F."]}
    unlock_e = {"id": "E", "name": "单位E", "cost": 1, "text": None, "level": None, "tips": []}
    cc["unlocks"] = [unlock_f, unlock_e]
    view = st["view"]
    view["unlocks"] = [unlock_f]
    view["emblem_need"] = [dict(cc["emblems_needed"][0], status="缺")]
    view["actions_gear"] = {"lines": [{"kind": "make", "text": "做 大剑 给 单位F"}], "first": "做 大剑 给 单位F"}
    view["situation"] = dict(view.get("situation") or {}, ladder={"augment": "羁绊天梯", "picked": True, "mine": 1, "mine_names": ["贝塔"], "comps": []})
    held = json.loads(json.dumps(st))
    held["view"]["emblem_need"][0]["status"] = "有"
    pan = json.loads(json.dumps(st))
    pan["view"]["emblem_need"][0]["status"] = "能合"
    off = state(offer_tracker())
    off["compcard"]["unlocks"] = [unlock_f, unlock_e]
    r = run(tmp_path, {"mid": st, "held": held, "pan": pan, "off": off, "plain": state()})["_states"]
    card = r["mid"]["card"]
    assert r["mid"]["errors"] == []
    sp = card["special"]
    assert sp["head"] == "光装推荐按名次差排" and sp["title"] == "光明装推荐：按名次差排序" and sp["n"] == 1
    assert sp["rows"] == [["", "光明装", "名次差", "登顶率", "前四率", "局数"],
                          ["单位F单位F", "光明版大剑大剑", "-0.82", "12.7%", "70.2%", "3030"],  # (no icons here: the name stands in)
                          ["", "光明版弓弓", "-0.41", "20%", "65%", "1340"],  # the unit once, on its first item's row
                          ["单位E单位E", "光明版弓弓", "-0.20", "—", "60%", "812"]]  # a rate the data lacks: —
    assert sp["tips"][0] == "单位F 带 光明版大剑：名次差 -0.82（带它的局比这个弈子不带它的局好 0.82 名），评级 S，登顶率 12.7%，前四率 70.2%，平均第 3.61 名，3030 局"
    assert card["emblem"] == ["Blitz：带上平均名次好 0.61 名（出现在 23% 的这套棋盘）", "这个差距有一部分是因为装备多的棋盘本来就在赢",
                              "TFT Academy 攻略原文：Play 6 Beta only with emblem.", "贝塔纹章给单位F单位F这套缺转职"]
    assert [s["text"] for s in card["emblem_status"]] == ["这套缺转职"] and "st-warn" in card["emblem_status"][0]["cls"]
    assert [s["text"] for s in r["held"]["card"]["emblem_status"]] == ["手里有"] and "st-good" in r["held"]["card"]["emblem_status"][0]["cls"]
    assert [s["text"] for s in r["pan"]["card"]["emblem_status"]] == ["能合"]
    f_row = ["单位F单位F", "仅1个弈子处在战场的前两排。（数据标注：8 级）", "英文攻略原文TFT Academy 攻略原文：Position to unlock F."]
    assert card["unlock"] is None  # live target card avoids duplicating the left column's 要解锁 block
    assert r["off"]["card"]["unlock"] == [f_row, ["单位E单位E", "解锁条件要重新取一次数据才显示（托盘「重新取数据」）"]]
    assert r["mid"]["unlock_block"] == [f_row]  # the left column: only the units not had yet
    left = r["mid"]["columns"]["left"]
    assert left.index("gear") < left.index("unlocks") < left.index("ladder")
    plain = r["plain"]  # the server says none: no row, no section, no block
    assert plain["card"]["special"] is None and plain["card"]["emblem"] is None and plain["card"]["unlock"] is None and plain["unlock_block"] is None
    assert plain["errors"] == []


@needs_node
def test_an_augment_is_framed_and_named_in_its_tiers_colour_on_the_offer_the_card_and_the_augment_list(tmp_path):
    """Silver, gold, prismatic (the set data's tier; the game's 银色 / 金色 / 彩色): one set of classes (app.css .tier-* for
    the icon's frame, .tier-text-* for the name, .tier-tag for the tier's name) on the offer's cards (view.offer.cards[].tier),
    the card's 推荐海克斯 row (the augment's rarity) and 海克斯评级 (#augments)."""
    off = state(offer_tracker())
    for slot, tier in (("0", "prismatic"), ("1", "gold"), ("2", "silver")):
        off["view"]["offer"]["cards"][slot]["tier"] = tier
    mid = state()
    mid["compcard"]["augments"] = [{"id": "AUG_Beta", "name": "贝塔之力", "rarity": "prismatic"}, {"id": "AUG_Gold", "name": "金币", "rarity": "silver"}]
    icons = dict(NO_ICONS, augments=["AUG_Beta"])
    r = run(tmp_path, {"offer": off, "mid": mid}, icons=icons)["_states"]
    # an icon on a dark tile, the glyph asked for in its tier's colours (no frame: the game has none; its img keeps its
    # size class), the name in place of an icon not cached in its colour
    assert r["offer"]["offer_tiers"] == [["aug-tile tile-prismatic", "nm tier-text-prismatic"],
                                         ["ico-name tier-gold tier-text-gold", "nm tier-text-gold"], ["ico-name tier-silver tier-text-silver", "nm tier-text-silver"]]
    assert "aug-tile tile-prismatic > ico s72" in r["offer"]["aug_tiles"]
    assert r["offer"]["aug_srcs"][0] == "/api/icon/augments/AUG_Beta?tier=prismatic"
    assert r["mid"]["card"]["aug_classes"] == ["aug-tile tile-prismatic", "cc-aug-txt tier-text-silver"]
    assert "aug-tile tile-prismatic > cc-aug-ico" in r["mid"]["aug_tiles"]
    home = home_data()
    for a in home["augments"]:
        a.update(rarity="gold", rarity_name="黄金") if a["id"] == "AUG_Gold" else None
    rows = run(tmp_path, {"none": state(match=None, hud=None)}, home=home, hash="#augments")["_states"]["none"]["home"]["arows"]
    gold = [x for x in rows if "tier-text-gold" in x["name"]]
    assert len(gold) == 1 and "tier-gold" in gold[0]["ico"].split() and gold[0]["tag"] == "黄金"
    assert all(x["tag"] is None and "tier-text-" not in x["name"] for x in rows if x is not gold[0])  # no tier: no colour


@needs_node
def test_the_units_page_names_each_units_best_radiant_item_and_artifact_and_says_its_items_are_ordinary(tmp_path):
    """弈子 (#/units): 推荐普通装备 (the ordinary items, as before), 最佳三件, and two columns 推荐光装 / 推荐神器 (the item;
    how much better and over how many games in the tooltip; 「—」 when the server has none); an opened unit says both
    above its tables."""
    from test_pages import pages_data

    data = pages_data(tmp_path)
    units = json.loads(json.dumps(data.units(), ensure_ascii=False))
    radiant = {"item": {"id": "I_RadiantBlade", "name": "光明大剑", "kind": "radiant"}, "diff": -0.31, "letter": "B", "games": 812}
    units["units"][0].update(radiant=radiant, artifact=None)
    first = units["units"][0]
    detail = json.loads(json.dumps(data.unit(first["id"]), ensure_ascii=False))
    detail.update(radiant=radiant, artifact=None)
    clicks = [{"state": "none", "cls": "pg-urow", "has": first["name"], "then": {"cls": "pg-urow", "has": first["name"]},
               "more": [{"cls": "pg-urow", "has": first["name"]}]}]  # open (the tables arrive), close, open again
    res = run(tmp_path, {"none": state(match=None, hud=None)}, home=home_data(), hash="#/units", clicks=clicks,
              pages={"units": units, "unit": {first["id"]: detail}})
    pg = res["_states"]["none"]["pages"]
    assert res["_states"]["none"]["errors"] == []
    assert pg["head"][-4:] == ["推荐普通装备", "最佳三件", "推荐光装", "推荐神器"]
    row = next(x for x in pg["rows"] if x["name"] == first["name"])
    assert row["radiant"] == {"text": "光明大剑", "title": "光明大剑：这个弈子带它时平均名次好 0.31 名（812 局），评级 B", "label": "推荐光装"}
    assert row["artifact"] == {"text": "—", "title": "", "label": "推荐神器"} and row["rec_label"] == "推荐普通装备"
    assert all(x["radiant"]["text"] == "—" for x in pg["rows"] if x["name"] != first["name"])
    opened = res["_clicks"][0]["more"][0]["after"]["pages"]
    assert [s["text"] for s in opened["specials"]] == ["推荐光装光明大剑名次好 0.31 · 812 局", "推荐神器—"]


@needs_node
def test_the_augment_rating_page_frames_and_names_each_augment_in_its_tiers_colour(tmp_path):
    """强化评级 (#/augments): each augment's tile has the same tier classes as everywhere else (its icon's frame, its name)."""
    from test_pages import pages_data

    augs = json.loads(json.dumps(pages_data(tmp_path).augments(), ensure_ascii=False))
    for a in augs["augments"]:
        a.update(rarity="silver", rarity_name="白银")  # the page opens on 白银
    res = run(tmp_path, {"none": state(match=None, hud=None)}, home=home_data(), hash="#/augments", pages={"augments": augs})
    pg = res["_states"]["none"]["pages"]
    # the icon (or its name until the icons are read) framed silver, the name silver
    assert res["_states"]["none"]["errors"] == [] and len(pg["tiles"]) == len(augs["augments"]) > 0
    assert all("tier-silver" in t[0].split() and t[1] == "tier-text-silver" for t in pg["tiles"])


@needs_node
def test_the_emblem_a_comp_needs_sits_on_its_holders_hex_and_on_its_portrait_when_the_board_lacks_it(tmp_path):
    """转职 on the board (card.emblems_needed with its holder): the emblem's badge on the holder's hex (tooltip 转职：X纹章 给
    Y; the hex's own tooltip says it too); an early lineup without the holder marks the board column (emb-miss-0) so the
    badge on the holder's portrait in the carries column shows instead (panel.css); the strip's small board has it too."""
    st = state()
    cc = st["compcard"]
    cc["emblems_needed"] = [{"item": "T_Beta_Emblem", "name": "贝塔纹章", "trait": "Beta", "trait_name": "贝塔", "holder": {"id": "F", "name": "单位F"},
                             "better": 0.61, "pick_rate": 0.234}]
    lv2 = [[None] * 7 for _ in range(4)]
    lv2[0][0] = "E"
    unit = {u["id"]: {k: u[k] for k in ("id", "name", "cost")} for u in cc["units"]}
    cc["lineups"] = [{"level": 2, "stage": "1-4", "units": [unit["E"]], "cells": lv2, "thin": False}]
    clicks = [{"state": "mid", "cls": "cc-switch"}]
    res = run(tmp_path, {"mid": st, "plain": state()}, clicks=clicks)
    card = res["_states"]["mid"]["card"]
    assert res["_states"]["mid"]["errors"] == [] and card["hex_emb"] == ["转职：贝塔纹章 给 单位F"] and card["board_marks"] == []
    assert card["carry_emb"] == [{"cls": "cc-emb-badge emb-i0", "title": "转职：贝塔纹章 给 单位F"}]  # there, hidden while the board has it
    early = res["_clicks"][0]["after"]["card"]
    assert early["hex_emb"] == [] and early["board_marks"] == ["emb-miss-0"]  # F is not on the level-2 board: its portrait has it
    assert res["_states"]["plain"]["card"]["hex_emb"] == [] and res["_states"]["plain"]["card"]["carry_emb"] == []
    strip = run(tmp_path, {"mid": st}, page="strip")["_states"]["mid"]
    assert strip["errors"] == [] and strip["card"]["hex_emb"] == ["转职：贝塔纹章 给 单位F"]


@needs_node
def test_the_theme_switch_on_the_bar_posts_the_choice_and_every_window_follows_the_states_theme(tmp_path):
    """跟随系统 / 浅色 / 深色 at the right end of the bar (the nine items stay centred), on the home page and a game page
    alike: a click marks it, sets html[data-theme] and posts /api/theme; every state's ui_theme sets html[data-theme]
    (the full view, and the strip, which has no switch) - app.css forces light / dark by it, auto follows the system."""
    none = state(match=None, hud=None)
    none["ui_theme"] = "auto"  # the server's state always says it (server.py ThemeStore)
    light = json.loads(json.dumps(none))
    light["ui_theme"] = "light"
    mid = state()
    mid["ui_theme"] = "dark"
    clicks = [{"state": "none", "within": ".h-nav", "cls": "theme-opt", "has": "深色", "label": "dark"}]
    res = run(tmp_path, {"none": none, "light": light, "mid": mid}, home=home_data(), clicks=clicks)
    r = res["_states"]
    assert r["none"]["theme_opts"] == ["跟随系统*", "浅色", "深色"] and r["none"]["theme"] == "auto"
    assert r["light"]["theme"] == "light" and r["light"]["theme_opts"] == ["跟随系统", "浅色*", "深色"]
    assert r["mid"]["theme"] == "dark" and r["mid"]["theme_opts"] == ["跟随系统", "浅色", "深色*"]  # the game page's bar has it too
    dark = res["_clicks"][0]
    assert dark["found"] and dark["posts"] == [{"url": "/api/theme", "body": {"theme": "dark"}}]
    assert dark["after"]["theme"] == "dark" and dark["after"]["theme_opts"] == ["跟随系统", "浅色", "深色*"]
    strip = run(tmp_path, {"light": light}, page="strip")["_states"]["light"]
    assert strip["theme"] == "light" and strip["theme_opts"] == [] and strip["errors"] == []

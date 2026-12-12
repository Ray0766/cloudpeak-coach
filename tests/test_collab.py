"""合奏 (cloudpeak.collab; Ray 2026-12-07: 我想要一个根据每局的合奏定制一套合奏阵容的推荐合奏阵容): op.gg's collab page parsed
(a page it cannot read raises, never an empty list), numbered as the list bundled with the program, cached and refreshed as the
other sources; this game's group as the player gives it on the panel (narrowed by the units seen, cleared when the next game
starts); the comp of a group (娑娜 and the group's units most played, 3 or 5 合奏 by op.gg's numbers, Often added, the fill to 9,
the builds through the comp's effect rules); comps holding 3+ of the group's units rank higher. Synthetic set data and page."""

from __future__ import annotations

import json
import math

import pytest
from fastapi.testclient import TestClient

from cloudpeak import collab, comps
from cloudpeak.compcard import comp_card
from cloudpeak.comps import Lookup
from cloudpeak.hub import Hub
from cloudpeak.models import Champion, Item, SetData, Trait
from cloudpeak.panel import PanelInput, collab_hand, pick_reasons
from cloudpeak.plan import PlanStore
from cloudpeak.server import COMP_KEY, create_app

TANK = [comps.TANK_ITEM_TAG]
COLLAB, T1, T2 = "DA_Collab19", "T_One", "T_Two"
SONA = "DA_Sona19"
GROUP1 = ["AA", "BB", "CC", "DD", "EE"]
GROUP2 = ["AA", "FF", "GG", "HH", "II", "JJ"]
CROWN, GARG, STEAD, IE, GB, SPEAR, JG = "T_Crown", "T_Garg", "T_Stead", "D_IE", "D_GB", "D_Spear", "D_JG"


def setdata() -> SetData:
    def ch(i, zh, cost, role, traits, unlock=False):
        return Champion(id=i, names={"zh_cn": zh}, cost=cost, role=role, traits=traits, unlockable=unlock,
                        unlock_text={"zh_cn": "【合奏】弈子在玩家对战期间【灵光一闪】20次。"} if unlock else {})

    return SetData(
        set_key="19",
        champions=[ch(SONA, "娑娜", 7, "DA_Role_MagicSpecialist", [COLLAB], unlock=True),
                   ch("AA", "甲", 4, "DA_Role_MagicCaster", [T1]), ch("BB", "乙", 3, "DA_Role_AttackSpecialist", [T1]),
                   ch("CC", "丙", 2, "DA_Role_MagicTank", [T2]), ch("DD", "丁", 1, "DA_Role_AttackFighter", [T2]),
                   ch("EE", "戊", 5, "DA_Role_MagicCaster", []),
                   ch("FF", "己", 1, "DA_Role_AttackFighter", []), ch("GG", "庚", 2, "DA_Role_AttackFighter", []),
                   ch("HH", "辛", 3, "DA_Role_AttackFighter", []), ch("II", "壬", 4, "DA_Role_AttackFighter", []),
                   ch("JJ", "癸", 5, "DA_Role_AttackFighter", []),
                   ch("OT", "外坦", 4, "DA_Role_AttackTank", [T2]), ch("OC", "外法", 3, "DA_Role_MagicCaster", [T1]),
                   ch("F1", "补一", 4, "DA_Role_MagicCaster", [T1]), ch("F2", "补二", 2, "DA_Role_AttackFighter", [T2]),
                   ch("F3", "补三", 5, "DA_Role_AttackFighter", []), ch("F4", "补四", 1, "DA_Role_AttackFighter", [])],
        traits=[Trait(id=COLLAB, names={"zh_cn": "合奏"}, breakpoints=[3, 5], units=[SONA]),
                Trait(id=T1, names={"zh_cn": "一号"}, breakpoints=[2, 4], units=["AA", "BB", "OC", "F1"]),
                Trait(id=T2, names={"zh_cn": "二号"}, breakpoints=[2, 4], units=["CC", "DD", "OT", "F2"])],
        items=[Item(id=CROWN, names={"zh_cn": "冕卫"}, kind="completed", tags=TANK), Item(id=GARG, names={"zh_cn": "石像鬼"}, kind="completed", tags=TANK),
               Item(id=STEAD, names={"zh_cn": "振奋"}, kind="completed", tags=TANK), Item(id=IE, names={"zh_cn": "无尽"}, kind="completed"),
               Item(id=GB, names={"zh_cn": "鬼索"}, kind="completed"), Item(id=SPEAR, names={"zh_cn": "朔极"}, kind="completed"),
               Item(id=JG, names={"zh_cn": "珠光"}, kind="completed")],
    )


def s(games, avg):
    return {"games": games, "avg_place": avg}


def table():
    """MetaTFT's per-unit table: every unit's average; the carries' 3-item builds (``carry_share``: their boards with one)."""
    units = {u: s(10000, 4.6) for u in ("AA", "BB", "CC", "DD", "EE", "FF", "GG", "HH", "II", "JJ", "OT", "OC", "F4")}
    units.update({"F1": s(10000, 4.0), "F2": s(10000, 4.3), "F3": s(10000, 4.2)})
    return {"units": units, "items": {}, "unit_items": {},
            "unit_builds": {"AA": {"games": 6000, "avg_place": 4.2, "builds": {"|".join(sorted((JG, SPEAR, IE))): s(3000, 4.0)}},
                            "BB": {"games": 2000, "avg_place": 4.4, "builds": {"|".join(sorted((IE, GB, SPEAR))): s(1500, 4.3)}},
                            "CC": {"games": 7000, "avg_place": 4.3, "builds": {"|".join(sorted((CROWN, GARG, STEAD))): s(5000, 4.1)}},
                            "OT": {"games": 1000, "avg_place": 4.5, "builds": {"|".join(sorted((CROWN, GARG, STEAD))): s(900, 4.4)}}}}


def view(vid, boards, avg, top4, members, often=(), sona=0.4):
    return {"viewId": vid, "boards": boards, "share": 0.03, "avg": avg, "top4": top4, "win": 0.15, "grade": "B", "rank": 3,
            "units": [{"unitId": u, "role": "member", "share": sh, "avg": 4.5} for u, sh in members]
            + [{"unitId": SONA, "role": "static", "share": sona, "avg": 3.0}]
            + [{"unitId": u, "role": "outside", "share": sh, "avg": 4.4} for u, sh in often]}


def page_obj(rosters=None, set_=19):
    m1 = [("AA", 0.8), ("CC", 0.7), ("BB", 0.6), ("DD", 0.3), ("EE", 0.2)]
    rosters = rosters if rosters is not None else [
        {"rosterId": "roster.two", "unitIds": GROUP2, "boards": 900, "avg": 4.6,
         "views": [view("tier1", 300, 4.7, 0.48, [(u, 0.5) for u in GROUP2]), view("tier2", 20, 5.0, 0.4, [(u, 0.9) for u in GROUP2])]},
        {"rosterId": "roster.one", "unitIds": GROUP1, "boards": 1200, "avg": 4.5,
         "views": [view("active", 900, 4.4, 0.52, m1),
                   view("tier1", 850, 4.4, 0.53, m1, often=[("OT", 0.5), ("OC", 0.3), ("F4", 0.1)]),
                   view("tier2", 50, 4.6, 0.45, [(u, 0.95) for u in GROUP1])]},
    ]
    return {"trait": {"traitId": COLLAB, "name": "Collab", "staticHolderUnitIds": [SONA], "population": {"fullLobbies": 5000, "resolvedLobbies": 4000},
                      "views": [], "rosters": rosters},
            "champions": {}, "generation": {"artifactVersion": "set19-v40", "runId": "20261207T051259Z", "set": set_, "patch": "19.1b"}}


def page(obj, parts=3):
    """op.gg's page as Next.js writes it: the data split over ``self.__next_f.push([1, "<text>"])`` chunks."""
    text = '0:["$","html"]\n5:' + json.dumps({"x": "y"}) + "\n9:" + json.dumps(obj) + "\n"
    n = math.ceil(len(text) / parts)
    chunks = [text[i:i + n] for i in range(0, len(text), n)]
    return ('<html><body><time dateTime="2026-12-07T05:37:41.826Z"></time>'
            + "".join(f"<script>self.__next_f.push([1,{json.dumps(c)}])</script>" for c in chunks) + "</body></html>")


BUNDLED = {"set_key": "19", "trait": COLLAB, "holders": [SONA],
           "groups": [{"no": 1, "units": GROUP1, "roster": "roster.one"}, {"no": 2, "units": GROUP2, "roster": "roster.two"},
                      {"no": 3, "units": ["FF", "GG", "HH", "II", "JJ"], "roster": "roster.gone"}]}


def groups():
    data = collab.parse_page(page(page_obj()), setdata())
    return collab.group_list("19", {**data, "groups": collab.number(data["groups"], BUNDLED)["groups"]})


# ------------------------------------------------------------------ the page


def test_the_page_is_read_from_its_chunks_and_numbered_as_the_bundled_list():
    data = collab.parse_page(page(page_obj()), setdata())
    assert data["trait"] == COLLAB and data["holders"] == [SONA] and data["patch"] == "19.1b"
    assert data["updated"] == "2026-12-07T05:12:59Z" and data["population"] == {"games": 5000, "resolved": 4000}
    one = next(g for g in data["groups"] if g["roster"] == "roster.one")
    t1 = one["views"]["tier1"]
    assert (t1["boards"], t1["avg"], t1["top4"]) == (850, 4.4, 0.53) and t1["members"]["AA"] == {"share": 0.8, "avg": 4.5}
    assert t1["holder"]["unit"] == SONA and [o["unit"] for o in t1["often"]] == ["OT", "OC", "F4"]
    num = collab.number(data["groups"], BUNDLED)
    assert [g["no"] for g in num["groups"]] == [1, 2] and num["missing"] == [3] and num["added"] == []
    # a group the bundled list does not have takes the next number
    extra = data["groups"] + [{**one, "roster": "roster.new", "units": ["FF", "GG", "HH", "II", "EE"]}]
    num = collab.number(extra, BUNDLED)
    assert [g["no"] for g in num["groups"]] == [1, 2, 4] and num["added"] == [4]


@pytest.mark.parametrize("html, said", [
    ("<html><body>nothing here</body></html>", "没有页面数据"),
    (page({"other": 1}), "没找到合奏组的数据"),
    (page(page_obj(set_=20)), "第 20 赛季的数据，不是第 19 赛季"),
    (page(page_obj(rosters=[])), "一组合奏都没有"),
    (page(page_obj(rosters=[{"rosterId": "r", "unitIds": ["AA", "ZZ"], "views": []}])), "赛季数据里没有的弈子 ['ZZ']"),
    (page(page_obj(rosters=[{"rosterId": "r", "unitIds": ["AA", "BB"], "views": []}])), "没有合奏局的统计"),
    (page(page_obj(rosters=[{"rosterId": "r", "unitIds": ["AA"], "views": [{"viewId": "tier1", "avg": 4}]}])), "没有局数"),
])
def test_a_page_the_parser_cannot_read_raises_and_never_gives_an_empty_list(html, said):
    with pytest.raises(collab.CollabError, match=said.replace("[", r"\[").replace("]", r"\]")):
        collab.parse_page(html, setdata())


def test_a_sync_caches_the_groups_and_a_failed_one_keeps_the_last(tmp_path):
    said = []
    bundle = collab.sync_collab(setdata(), get=lambda url: page(page_obj()), cache_dir=tmp_path, bundled=BUNDLED, log=said.append)
    assert bundle["source"] == "op.gg" and bundle["check"] == {"bundled": 3, "opgg": 2, "missing": [3], "added": []}
    assert "2 组" in said[0] and "自带有、op.gg 没有的 [3]" in said[0]
    on_disk = collab.load_collab("19", tmp_path)
    assert [g["no"] for g in on_disk["groups"]] == [1, 2]
    with pytest.raises(collab.CollabError):
        collab.sync_collab(setdata(), get=lambda url: "<html>changed</html>", cache_dir=tmp_path, bundled=BUNDLED, log=said.append)
    assert collab.load_collab("19", tmp_path) == on_disk  # nothing replaced
    with pytest.raises(collab.CollabError):  # the network: the fetch's own error
        collab.sync_collab(setdata(), get=lambda url: (_ for _ in ()).throw(collab.CollabError("无法访问")), cache_dir=tmp_path, log=said.append)


def test_the_groups_are_op_ggs_else_the_bundled_list():
    got = groups()
    assert got["source"] == "op.gg" and [g["no"] for g in got["groups"]] == [1, 2] and got["updated"] == "2026-12-07T05:12:59Z"
    own = collab.group_list("19", None, BUNDLED)
    assert own["source"] == "bundled" and [g["no"] for g in own["groups"]] == [1, 2, 3] and own["groups"][0]["views"] == {}
    assert collab.group_list("20", None, None) is None or collab.load_bundled("20") is None


def test_the_bundled_list_of_set_19_is_the_40_groups():
    own = collab.load_bundled("19")
    gs = own["groups"]
    assert len(gs) == 40 and [g["no"] for g in gs] == list(range(1, 41)) and own["holders"] == [SONA] and own["trait"] == COLLAB
    assert all(5 <= len(g["units"]) <= 6 and g["roster"].startswith("roster.") for g in gs)
    assert len({frozenset(g["units"]) for g in gs}) == 40 and len({g["roster"] for g in gs}) == 40
    assert gs[7]["units"] == ["DA_Elise19", "DA_Kayn19", "DA_Karthus19", "DA_Malzahar19", "DA_Jhin19"]  # datatft's #8


# ------------------------------------------------------------------ this game's group


def test_the_units_seen_narrow_the_groups_and_one_left_is_chosen():
    gl = groups()
    assert collab.narrow(gl, ["AA"]) == [1, 2] and collab.narrow(gl, [SONA]) == [1, 2] and collab.narrow(gl, ["AA", "CC"]) == [1]
    c = collab.Choice()
    c.new_game("g1")
    v = c.act({"units": ["AA"]}, gl)
    assert v["candidates"] == [1, 2] and v["chosen"] is None
    v = c.act({"units": ["AA", "FF"]}, gl)
    assert v["candidates"] == [2] and v["chosen"] == 2 and v["auto"] and v["key"] == "collab:2"
    v = c.act({"units": ["AA"]}, gl)  # a unit taken back: the group it had chosen goes
    assert v["chosen"] is None and not v["auto"]
    v = c.act({"group": 1}, gl)
    assert v["chosen"] == 1 and not v["auto"]
    v = c.act({"units": ["AA"]}, gl)  # the player's own choice stays
    assert v["chosen"] == 1
    for bad in ({"group": 9}, {"group": "1"}, {"units": ["ZZ"]}, {"units": "AA"}, {}):
        with pytest.raises(ValueError):
            c.act(bad, gl)
    assert c.act({"clear": True}, gl)["chosen"] is None and c.view(gl)["seen"] == []


def test_a_group_chosen_in_a_game_is_cleared_when_the_next_starts_and_one_chosen_between_games_is_the_next_ones():
    gl = groups()
    c = collab.Choice()
    c.new_game("g1")
    c.act({"group": 1}, gl)
    c.new_game(None)  # the game ended: still on show
    assert c.view(gl)["chosen"] == 1
    c.new_game("g2")
    assert c.view(gl)["chosen"] is None and c.view(gl)["seen"] == []
    c.new_game(None)
    c.act({"group": 2}, gl)  # between games
    c.new_game("g3")
    assert c.view(gl)["chosen"] == 2
    c.new_game("g3")  # the same game again: kept
    assert c.view(gl)["chosen"] == 2
    c.new_game("g4")
    assert c.view(gl)["chosen"] is None


# ------------------------------------------------------------------ the comp


def test_five_collab_only_when_its_numbers_beat_three_by_more_than_their_noise():
    def g(n1, a1, n2, a2):
        return {"views": {"tier1": {"boards": n1, "avg": a1}, "tier2": {"boards": n2, "avg": a2}}}

    five = collab.choose_view(g(1000, 4.5, 400, 3.9))
    assert five["view"] == "tier2" and five["label"] == "5 合奏" and five["members"] == 4 and not five["thin"]
    three = collab.choose_view(g(1000, 4.5, 40, 4.2))  # better, but 40 boards: within twice the standard error
    assert three["view"] == "tier1" and three["label"] == "3 合奏" and "不到两倍误差" in three["why"]
    worse = collab.choose_view(g(150, 4.5, 40, 4.9))
    assert worse["view"] == "tier1" and worse["thin"] and "不比 3 合奏 4.50（150 局）好" in worse["why"]
    assert collab.choose_view({"views": {}})["thin"] and "自带的名单" in collab.choose_view({"views": {}})["why"]


def test_the_comp_of_a_group_is_sona_its_most_played_units_often_added_and_the_fill_to_nine():
    lk = Lookup(setdata())
    gl = groups()
    p = collab.plan(collab.group_of(gl, 1), gl, table(), lk)
    assert p["view"]["view"] == "tier1" and p["core"] == [SONA, "AA", "CC", "BB"]  # the three most on its 3 合奏 boards
    assert p["often"] == ["OT", "OC"]  # F4 is on 10 % of them only
    assert len(p["units"]) == collab.BOARD_SIZE and p["fill"][0] == "F1" and "DD" not in p["units"] and "EE" not in p["units"]
    assert set(p["fill"]) <= {"F1", "F2", "F3", "F4", "FF", "GG", "HH", "II", "JJ"}
    # the carries: the damage units holding a full build most often, then the tank
    assert p["carries"] == ["AA", "BB", "CC"] and p["extra_traits"]["AA"] == [COLLAB]


def test_the_card_of_a_group_carries_op_ggs_numbers_and_the_builds_through_the_effect_rules():
    gl = groups()
    card = comp_card("collab:1", setdata(), metatft={"comps": [], "unit_items": table()}, collab=gl)
    assert card["key"] == "collab:1" and card["source"] == "collab" and card["name"] == "合奏 #1 · 甲 · 丙 · 乙"
    assert card["stats"]["avg_place"] == 4.4 and card["stats"]["top4"] == 0.53 and card["stats"]["games"] == 850
    ex = card["collab"]
    assert ex["label"] == "3 合奏" and ex["date"] == "2026-12-07T05:12:59Z" and ex["patch"] == "19.1b" and not ex["thin"]
    assert [u["id"] for u in ex["group"] if u["on"]] == ["AA", "CC", "BB"] and [u["id"] for u in ex["often"] if u["on"]] == ["OT", "OC"]
    assert ex["views"]["tier2"]["boards"] == 50
    assert len(card["units"]) == 9 and all(u["row"] is not None for u in card["units"])
    collab_trait = next(t for t in card["traits"] if t["id"] == COLLAB)
    assert collab_trait["count"] == 4 and collab_trait["tier"] == 1  # 娑娜 and the three
    held = {c["id"]: [i["id"] for i in c["items"]] for c in card["carries"]}
    assert held["AA"] == [JG, SPEAR, IE] or sorted(held["AA"]) == sorted([JG, SPEAR, IE])
    assert sorted(held["CC"]) == sorted([CROWN, GARG, STEAD]) and "tank" in next(c for c in card["carries"] if c["id"] == "CC")
    assert [u["id"] for u in card["unlocks"]] == [SONA]
    assert comp_card("collab:9", setdata(), collab=gl) is None and comp_card("collab:x", setdata(), collab=gl) is None
    # the bundled list only: the comp still, marked as having no numbers
    own = collab.group_list("19", None, BUNDLED)
    bare = comp_card("collab:3", setdata(), metatft={"comps": [], "unit_items": table()}, collab=own)
    assert bare["collab"]["thin"] and bare["stats"]["games"] is None and "没取到 op.gg 的合奏统计" in bare["notes"][0]


# ------------------------------------------------------------------ the comps that share the group


def test_a_comp_holding_three_of_this_games_group_ranks_higher_and_says_why():
    lk = Lookup(setdata())
    gl = groups()
    hand = {"collab": collab_hand(PanelInput(setdata=setdata(), collab_groups=gl, collab={"chosen": 1}))}
    assert hand["collab"] == {"no": 1, "units": GROUP1, "holders": [SONA]}
    assert collab_hand(PanelInput(setdata=setdata(), collab_groups=gl, collab={"chosen": None})) is None

    def comp(*units):
        return {"units": [{"id": u} for u in units]}

    two = comps.collab_term(comp("AA", "BB", "OT"), hand, lk)
    three = comps.collab_term(comp("AA", "BB", SONA, "OT"), hand, lk)
    five = comps.collab_term(comp("AA", "BB", "CC", "DD", SONA), hand, lk)
    assert two["points"] == 0 and two["reasons"] == []
    assert three["points"] == pytest.approx(comps.W_COLLAB) and three["count"] == 3 and "能开 3 合奏" in three["reasons"][0]
    assert five["points"] == pytest.approx(2 * comps.W_COLLAB) and five["tier"] == 2
    assert comps.collab_term(comp("AA"), {}, lk)["points"] == 0
    why = pick_reasons({"breakdown": {"collab": three}})
    assert [g["key"] for g in why["good"]] == ["collab"] and why["good"][0]["text"].startswith("合奏：有这局合奏组的 3 个弈子")


def test_the_panel_block_says_the_choice_and_the_chosen_groups_numbers():
    lk = Lookup(setdata())
    gl = groups()
    c = collab.Choice()
    c.act({"group": 1}, gl)
    b = collab.state_block(gl, c.view(gl), lk)
    assert b["available"] and b["chosen"] == 1 and b["key"] == "collab:1" and b["count"] == 2 and b["source"] == "op.gg"
    assert [u["id"] for u in b["group"]["units"]] == ["DD", "CC", "BB", "AA", "EE"]  # cheapest first
    assert b["group"]["views"]["tier1"]["avg"] == 4.4 and b["group"]["pick"]["label"] == "3 合奏"
    assert collab.state_block(None, None, lk) == {"available": False, "note": "没有合奏名单（这个赛季没有合奏，或 op.gg 没取到且程序没带名单）"}
    lst = collab.list_payload(gl, lk)
    assert [g["no"] for g in lst["groups"]] == [1, 2] and lst["units"][0]["id"] in ("DD", "FF") and len(lst["units"]) == 10


def test_the_routes_list_the_groups_and_take_this_games_group_from_the_panel_only(tmp_path):
    gl = groups()
    c = collab.Choice()
    lk = Lookup(setdata())
    acted = []

    def act(body):
        v = c.act(body, gl)
        acted.append(v)
        return v

    client = TestClient(create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {},
                                   valid_comp_ids=lambda: set(), collab_list=lambda: collab.list_payload(gl, lk), collab_act=act))
    r = client.get("/api/collab")
    assert r.status_code == 200 and [g["no"] for g in r.json()["groups"]] == [1, 2]
    own = {"origin": "http://testserver"}
    r = client.post("/api/collab", json={"units": ["AA", "CC"]}, headers=own)
    assert r.status_code == 200 and r.json()["collab"]["chosen"] == 1 and r.json()["collab"]["auto"]
    assert client.post("/api/collab", json={"group": 7}, headers=own).status_code == 400
    assert client.post("/api/collab", json={"group": 1}, headers={"origin": "http://evil.example"}).status_code == 403
    assert len(acted) == 1
    bare = TestClient(create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan2.json", "19"), get_sheets_payload=lambda: {},
                                 valid_comp_ids=lambda: set()))
    assert bare.get("/api/collab").status_code == 404 and bare.post("/api/collab", json={}, headers=own).status_code == 404


# ------------------------------------------------------------------ 爵士乐 (Ray 2026-12-07: 有转职的时候应该搭配爵士乐尽可能开更多的羁绊)

JAZZ, KDA, PENTA, TA, TB, GUARD, TU = "DA_Jazz19", "DA_KDA19", "DA_Pentakill19", "T_A", "T_B", "T_Guard", "T_U"
JGROUP = ["M1", "M2", "M3", "M4", "M5"]
JAZZ_TEXT = "每拥有1个处于激活状态的羁绊(唯一羁绊除外)，你的队伍就会获得额外生命值和伤害增幅。\n(2)1% ，1%\n(3)1.5% ，1.5%\n(4)2% ，1.75%"


def jazz_setdata() -> SetData:
    def ch(i, cost, traits, role="DA_Role_AttackFighter", unlock=False):
        return Champion(id=i, names={"zh_cn": i}, cost=cost, role=role, traits=traits, unlockable=unlock)

    return SetData(
        set_key="19",
        champions=[ch(SONA, 7, [COLLAB], "DA_Role_MagicSpecialist", unlock=True),
                   ch("M1", 2, [TA]), ch("M2", 3, [TB]), ch("M3", 4, [TB], "DA_Role_MagicCaster"), ch("M4", 1, []), ch("M5", 5, []),
                   ch("J1", 2, [JAZZ, TA]), ch("J2", 3, [JAZZ, KDA]), ch("J3", 4, [JAZZ], "DA_Role_AttackTank"),
                   ch("K1", 1, [KDA]), ch("K2", 4, [KDA, TU]), ch("P1", 3, [PENTA]), ch("P2", 2, [PENTA]),
                   ch("G1", 4, [GUARD], "DA_Role_MagicTank"), ch("G2", 3, [GUARD, TA]), ch("X1", 5, [])],
        traits=[Trait(id=COLLAB, names={"zh_cn": "合奏"}, breakpoints=[3, 5], units=[SONA]),
                Trait(id=JAZZ, names={"zh_cn": "爵士乐"}, breakpoints=[2, 3, 4], units=["J1", "J2", "J3"], desc={"zh_cn": JAZZ_TEXT}),
                # 娑娜 is listed under the bands she can guest (the set data does so for 心之钢, K/DA, ...)
                Trait(id=KDA, names={"zh_cn": "K/DA"}, breakpoints=[3, 5], units=["J2", "K1", "K2", SONA]),
                Trait(id=PENTA, names={"zh_cn": "五杀"}, breakpoints=[3], units=["P1", "P2", SONA]),
                Trait(id=TA, names={"zh_cn": "甲羁绊"}, breakpoints=[2], units=["M1", "J1", "G2"]),
                Trait(id=TB, names={"zh_cn": "乙羁绊"}, breakpoints=[2], units=["M2", "M3"]),
                Trait(id=GUARD, names={"zh_cn": "护卫"}, breakpoints=[2], units=["G1", "G2"]),
                Trait(id=TU, names={"zh_cn": "唯一"}, breakpoints=[1], units=["K2"])],
    )


def jazz_groups():
    v = {"boards": 800, "share": 0.03, "avg": 4.5, "top4": 0.5, "win": 0.12, "grade": "B", "rank": 1,
         "members": {"M1": {"share": 0.8, "avg": 4.4}, "M2": {"share": 0.7, "avg": 4.5}, "M3": {"share": 0.6, "avg": 4.5},
                     "M4": {"share": 0.2, "avg": 4.9}, "M5": {"share": 0.1, "avg": 5.0}},
         "holder": {"unit": SONA, "share": 0.4, "avg": 3.0}, "often": []}
    bundle = {"set_key": "19", "trait": COLLAB, "holders": [SONA], "patch": "19.1b", "updated": "2026-12-07T05:12:59Z",
              "groups": [{"no": 1, "units": JGROUP, "roster": "roster.j", "boards": 900, "avg": 4.5, "views": {"tier1": v}}]}
    return collab.group_list("19", bundle)


def jazz_table(jazz_avg=4.5):
    units = {u: s(10000, 4.5) for u in ("M1", "M2", "M3", "M4", "M5", "K1", "K2", "P1", "P2", "G1", "G2", "X1")}
    units.update({u: s(10000, jazz_avg) for u in ("J1", "J2", "J3")})
    return {"units": units, "items": {}, "unit_items": {}, "unit_builds": {}}


def best_by_hand(slots):
    """The most active traits a board of the core (娑娜, M1-M3) and 5 of the pool can have with one emblem of each slot, at
    least 2 爵士乐: every board tried, counted here on its own (K/DA by stars: 1-3 costs 2; 娑娜 guests K/DA or 五杀 for one
    more; the unique trait does not count)."""
    import itertools

    sd = jazz_setdata()
    ch = {c.id: c for c in sd.champions}
    first = {COLLAB: 3, JAZZ: 2, KDA: 3, PENTA: 3, TA: 2, TB: 2, GUARD: 2}
    core = [SONA, "M1", "M2", "M3"]
    pool = ["J1", "J2", "J3", "K1", "K2", "P1", "P2", "G1", "G2", "X1"]
    best = 0
    for combo in itertools.product(*slots):
        for picked in itertools.combinations(pool, 5):
            n = {t: 0 for t in first}
            for u in core + list(picked):
                for t in ch[u].traits + ([COLLAB] if u in JGROUP else []):
                    if t in n:
                        n[t] += (2 if ch[u].cost <= 3 else 1) if t == KDA else 1
            for t in combo:
                n[t] += 1
            if n[JAZZ] < 2:
                continue
            on = sum(1 for t, k in n.items() if k >= first[t])
            on += 1 if any(n[b] == first[b] - 1 for b in (KDA, PENTA)) else 0
            best = max(best, on)
    return best


def test_the_hands_emblems_are_slots_and_ride_in_the_card_key():
    hand = {"emblems": [{"item": "E_Guard", "trait": GUARD}],
            "craftable": [{"base": "SPAT", "base_slot": "bench:1", "kind": "emblem", "trait": PENTA},
                          {"base": "SPAT", "base_slot": "bench:1", "kind": "emblem", "trait": TA},
                          {"base": "SPAT", "base_slot": "bench:1", "kind": "neutral", "trait": None},
                          {"base": "PAN", "base_slot": "bench:2", "kind": "emblem", "trait": JAZZ}]}
    slots = collab.emblem_slots(hand)
    assert slots == [[GUARD], [PENTA, TA], [JAZZ]] and collab.emblem_slots(None) == []
    lk = Lookup(jazz_setdata())
    key = collab.jazz_key(1, slots)
    assert key == "collab:1:jazz:T_Guard+Pentakill19.T_A+Jazz19"
    assert collab.parse_key(key, lk) == (1, slots) and collab.parse_key("collab:1", lk) == (1, None)
    assert collab.parse_key("collab:1:jazz:Nope+Jazz19", lk) == (1, [[JAZZ]]) and collab.parse_key("blitz:1", lk) is None
    # the key stays within the server's COMP_KEY length: options past it are left out
    long = collab.jazz_key(1, [[f"T_Long{i:02d}" for i in range(30)]])
    assert len(long) <= collab.KEY_MAX and long.startswith("collab:1:jazz:T_Long00.T_Long01")
    # the panel block names the key once a group is chosen and emblems are in hand
    groups = jazz_groups()
    chosen = {"seen": [], "chosen": 1, "auto": False, "candidates": [1], "key": "collab:1"}
    b = collab.state_block(groups, chosen, lk, slots)
    assert b["jazz"]["key"] == key and b["jazz"]["emblems"][1] == [{"trait": PENTA, "name": "五杀"}, {"trait": TA, "name": "甲羁绊"}]
    assert collab.state_block(groups, chosen, lk, [])["jazz"] is None
    assert collab.state_block(groups, {**chosen, "chosen": None, "key": None}, lk, slots)["jazz"] is None


def test_jazz_never_spends_a_component_twice_even_across_different_bases():
    sd = jazz_setdata()
    spat, pan = comps.SPATULA, comps.FRYING_PAN
    sd.items = [Item(id=i, kind="component") for i in (spat, pan, "vest", "rod")]
    for base, partner, trait in [(spat, "vest", PENTA), (pan, "vest", GUARD), (spat, "rod", KDA), (pan, "rod", TA)]:
        sd.items.append(Item(id=trait + "_Emblem", kind="emblem", composition=[base, partner], associated_traits=[trait]))
    lk = Lookup(sd)
    groups = jazz_groups()

    def choices(*items):
        return collab.emblem_slots(comps.hand_context(None, list(items), [], lk))

    shared = choices(spat, pan, "vest")
    assert shared == [[PENTA, GUARD]]
    assert choices(spat, spat, "vest") == [[PENTA]]
    assert choices(spat, spat, "vest", "vest") == [[PENTA], [PENTA]]
    key = collab.jazz_key(1, shared)
    assert len(comp_card(key, sd, collab=groups)["collab"]["jazz"]["emblems"]) == 1

    # Two components give two ways to craft a pair. Mixing the two plans would reuse one component.
    slots = choices(KDA + "_Emblem", spat, pan, "vest", "rod")
    assert isinstance(slots, collab.LinkedEmblems)
    expected = {(KDA, *sorted((PENTA, TA))), (KDA, *sorted((KDA, GUARD)))}
    assert set(slots.combos) == expected
    block = collab.state_block(groups, {"chosen": 1}, lk, slots)["jazz"]
    assert block["linked"] and len(block["emblems"]) == 3
    assert COMP_KEY.fullmatch(block["key"]) and collab.parse_key(block["key"], lk) == (1, slots)
    card = comp_card(block["key"], sd, metatft={"unit_items": jazz_table()}, collab=groups)
    assert tuple(e["trait"] for e in card["collab"]["jazz"]["emblems"]) in expected
    assert collab.parse_key("collab:1:jazz:T_A+T_B:T_A", lk) is None
    assert collab.parse_key("collab:1:jazz:T_A+T_B:T_A+Nope", lk) is None


def test_the_jazz_board_opens_the_most_traits_with_the_emblems_and_sonas_band():
    lk = Lookup(jazz_setdata())
    groups = jazz_groups()
    slots = [[GUARD], [PENTA, TA]]
    p = collab.jazz_plan(groups["groups"][0], groups, jazz_table(), lk, slots)
    j = p["jazz"]
    assert p["units"][:4] == [SONA, "M1", "M2", "M3"] and len(p["units"]) == 9  # the 合奏 core stays
    assert not set(p["units"]) & {"M4", "M5"}  # the group's other units would open 合奏 past the view
    assert j["active"] == best_by_hand(slots) and j["count"] >= collab.JAZZ_MIN
    assert {"J1", "J2", "J3"} & set(p["jazz_units"]) and all(u in p["units"] for u in p["jazz_units"])
    # each emblem on a unit without its trait; 娑娜 guests the band one short; the unique trait never counts
    for e in j["emblems"]:
        assert e["trait"] not in lk.unit_traits(e["unit"]) and e["unit"] in p["units"]
    assert j["band"] in (KDA, PENTA, None) and TU not in {t["trait"] for t in j["traits"]}
    traits = {t["trait"]: t["count"] for t in j["traits"]}
    assert traits[COLLAB] == 4 and len(traits) == j["active"]
    # 爵士乐's bonus by its tier, per active trait, from its text
    rate = {2: (1.0, 1.0), 3: (1.5, 1.5), 4: (2.0, 1.75)}[j["tier"]]
    assert j["rate"] == list(rate) and j["hp"] == pytest.approx(rate[0] * j["active"]) and j["amp"] == pytest.approx(rate[1] * j["active"])
    assert collab.jazz_rates(lk, JAZZ) == {2: (1.0, 1.0), 3: (1.5, 1.5), 4: (2.0, 1.75)}
    assert collab.guest_bands(lk, [SONA]) == [KDA, PENTA] and collab.stars("K1", lk) == 2 and collab.stars("K2", lk) == 1
    # without 爵士乐 in the set there is no such board
    no_jazz = SetData(set_key="19", champions=jazz_setdata().champions, traits=[t for t in jazz_setdata().traits if t.id != JAZZ])
    assert collab.jazz_plan(groups["groups"][0], groups, jazz_table(), Lookup(no_jazz), slots) is None


def test_the_jazz_card_says_what_it_opens_and_whether_the_statistics_put_it_first():
    sd = jazz_setdata()
    groups = jazz_groups()
    key = collab.jazz_key(1, [[GUARD], [PENTA, TA]])
    card = comp_card(key, sd, metatft={"unit_items": jazz_table()}, collab=groups)
    j = card["collab"]["jazz"]
    assert card["key"] == key and card["name"] == "合奏 #1 · 爵士乐多羁绊" and card["source"] == "collab"
    assert j["first"] is True and j["rank"].startswith("首推") and "开 " + str(j["active"]) + " 个羁绊" in j["why"]
    assert "均名相同" in j["rank"] and j["place"] == j["base"]["place"] == 4.5
    assert {u["id"] for u in card["units"] if u["why"] == "jazz"} and card["notes"][0].startswith("爵士乐多羁绊")
    assert all(e["unit_name"] for e in j["emblems"]) and j["base"]["active"] < j["active"]
    # 爵士乐 units placing worse on their own boards: the board is still listed, not first
    bad = comp_card(key, sd, metatft={"unit_items": jazz_table(jazz_avg=5.6)}, collab=groups)["collab"]["jazz"]
    assert bad["first"] is False and bad["rank"].startswith("不是首推") and bad["place"] - bad["base"]["place"] > collab.JAZZ_TIE
    # the plain card of the group has no 爵士乐 part
    assert comp_card("collab:1", sd, metatft={"unit_items": jazz_table()}, collab=groups)["collab"]["jazz"] is None


def test_jazz_needs_measured_unit_averages_to_rank_boards_but_still_explains_the_traits():
    sd, groups = jazz_setdata(), jazz_groups()
    key = collab.jazz_key(1, [[GUARD]])
    partial = jazz_table()
    del partial["units"]["M1"]  # both boards use M1
    for mt in (None, {"unit_items": partial}):
        j = comp_card(key, sd, metatft=mt, collab=groups)["collab"]["jazz"]
        assert j["first"] is None and j["place"] is None and j["base"]["place"] is None
        assert "统计不全" in j["rank"] and "首推" not in j["rank"] and "4.50" not in j["rank"]
        assert j["active"] > 0 and j["hp"] and j["emblems"]

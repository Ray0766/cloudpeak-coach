"""The player-supplied 合奏十七 guide is a snapshot, not a live comp statistic."""

from cloudpeak import layouts
from cloudpeak.featured import featured_card, featured_rows
from cloudpeak.models import Champion, Item, SetData, Trait
from cloudpeak.panel import PanelInput

KEY = "featured:sona17"
BOARD = [
    ("DA_Garen19", "盖伦", 0), ("DA_Swain19", "斯维因", 1), ("DA_KSante19", "奎桑提", 2),
    ("DA_Galio19", "加里奥", 3), ("DA_Leona19", "蕾欧娜", 4), ("DA_DrMundo19", "蒙多医生", 5),
    ("DA_Smeech19", "史密奇", 13), ("DA_19_Ahri", "阿狸", 21), ("DA_Mel19", "梅尔", 25),
    ("DA_Sona19", "娑娜", 27),
]


def sample():
    champions = []
    for uid, name, pos in BOARD:
        level = {"娑娜": 10, "史密奇": 9}.get(name)
        champions.append(Champion(uid, {"zh_cn": name}, cost=7 if level else 4, planner_code=f"{pos + 1:03x}",
                                  unlockable=bool(level), unlock_level=level,
                                  traits=["DA_KDA19"] if name in ("阿狸", "蕾欧娜") else []))
    items = [Item("DA_" + name) for name in ("BlueBuff", "GuinsoosRageblade", "AdaptiveHelm",
                                             "GargoyleStoneplate", "WarmogsArmor", "Crownguard",
                                             "VoidStaff", "RedBuff", "SpearOfShojin")]
    return SetData("19", champions=champions, items=items,
                   traits=[Trait("DA_KDA19", {"zh_cn": "K/DA"}, breakpoints=[3, 5, 7])])


def test_screenshot_is_searchable_but_never_fills_measured_columns():
    sd = sample()
    row, = featured_rows(sd)
    card = featured_card(PanelInput(sd), KEY)
    for entry in (row, card):
        assert entry["key"] == entry["card"] == KEY and entry["ids"] == [KEY]
        assert entry["tier"] == "S" and entry["source"] == "featured"
        assert {"合奏琴女十七", "琴女", "娑娜", "合奏", "十七", "合奏17", "琴女合奏", "Sona"} <= set(entry["tags"])
        assert entry["snapshot"] == "云顶大数据 · S19 截图，时间与样本未知"
        assert entry["snapshot_stats"] == {"avg_place": 3.02, "top4": 0.717, "win": 0.448, "pick_raw": 0.07}
        assert all(entry.get(k) is None for k in ("avg_place", "games", "top4", "win", "pick"))
        assert all(s in "".join(entry["tips"]) for s in ("3 合奏", "10 级", "K/DA", "20 次", "9 级", "史密奇"))
        assert [entry[k]["name"] for k in ("carry", "tank", "secondary")] == ["娑娜", "蒙多医生", "梅尔"]
    assert all(card["stats"][k] is None for k in ("avg_place", "games", "top4", "win", "pick_rate"))
    assert row["traits"] == ["K/DA"]
    assert [(t["name"], t["count"], t["tier"]) for t in card["traits"]] == [("K/DA", 6, 2)]
    assert [(u["name"], u["level"]) for u in card["unlocks"]] == [("史密奇", 9), ("娑娜", 10)]
    assert card["level_ups"]["final"] == 10 and card["planner"]["code"].endswith("TFTSet19")
    assert [(u["build_role"], [i["id"] for i in u["items"]]) for u in card["carries"]] == [
        ("主C", ["DA_BlueBuff", "DA_GuinsoosRageblade", "DA_AdaptiveHelm"]),
        ("主坦", ["DA_GargoyleStoneplate", "DA_WarmogsArmor", "DA_Crownguard"]),
        ("副C", ["DA_VoidStaff", "DA_RedBuff", "DA_SpearOfShojin"]),
    ]


def test_screenshot_positions_and_local_moves_are_shared_by_card_and_planner(monkeypatch):
    sd = sample()
    store = layouts.LayoutStore(None, "19")
    monkeypatch.setattr(layouts, "_ACTIVE", [store])
    card = featured_card(PanelInput(sd), KEY)
    assert layouts.placed_ids(card) == {uid for uid, _, _ in BOARD}
    assert [(u["id"], u["name"], u["pos"]) for u in card["units"]] == BOARD
    assert all(card["board"]["cells"][pos // 7][pos % 7] == uid for uid, _, pos in BOARD)
    store.save(KEY, {"DA_Sona19": (2, 1)})
    for moved in (featured_rows(sd)[0], featured_card(PanelInput(sd), KEY)):
        assert moved["board"]["mine"] and moved["board"]["cells"][2][1] == "DA_Sona19"
        assert moved["carry"]["pos"] == 15
    assert card["carry"]["pos"] == 27
    store.reset(KEY)
    assert featured_rows(sd)[0]["carry"]["pos"] == 27


def test_wrong_key_other_sets_and_incomplete_rosters_cannot_show_the_guide():
    sd = sample()
    assert featured_card(PanelInput(sd), "academy:sona_max_cap") is None
    sd.set_key = "20"
    assert not featured_rows(sd) and featured_card(PanelInput(sd), KEY) is None
    sd.set_key = "19"
    sd.champions.pop()
    assert not featured_rows(sd) and featured_card(PanelInput(sd), KEY) is None

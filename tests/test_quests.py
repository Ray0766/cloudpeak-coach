"""The picked augments that ask something of the player (cloudpeak/quests.py, view.quests). Synthetic set data whose
descriptions use the game's wording (Set 19, 2026-11-30)."""

from cloudpeak.comps import Lookup
from cloudpeak.models import Augment, Champion, Item, SetData, Trait
from cloudpeak.quests import NOT_SEEN, RULES, quests_state, rule_of
from cloudpeak.view import view_state

DESCS = {
    "Q_Slam": "获得3金币。在每场玩家对战回合结束时，如果你的备战席没有任何装备(消耗品除外)，获得2经验值。",
    "Q_Code": "立刻以及每阶段开始时，获得1条新的“作弊码”。当你完成“作弊码”规定的动作序列时，获得1个奖励(每条“作弊码”仅限1次)。",
    "Q_Max": "获得10次免费商店刷新。当你到达9级时，获得3次免费商店刷新和1个【英雄复制器】。",
    "Q_Tour": "获得【甲队】棱彩任务、3个【甲队】弈子和10金币。 【甲队】的弈子总星级达到6！",
    "Q_Pair": "如果你恰好登场了相同英雄的2个弈子，那么他们都会获得30%物理加成和法术加成。",
    "Q_Few": "当你登场1个或更少的【甲队】弈子时，将其加成提升125%。",
    "Q_Exp": "每回合开始时，失去备战席最右侧栏位的弈子。当你通过这种方式失去的弈子总价值达到33金币时，获得1个强力奖励。立刻获得1个3费弈子。",
    "Q_Clear": "如果在一个玩家对战回合结束时你的备战席没有任何弈子，则获得3经验。",
    "Q_Later": "立刻获得3金币，并在4个回合后获得1个随机3费弈子。",  # comes by itself: nothing to do
    "Q_Pilfer": "每回合，获得你在上场战斗中首先击杀的那个弈子的1个1星复制体。当你通过这种方式获得的弈子总价值达到21金币时，获得1个【窃贼手套】。",
}


def setdata():
    return SetData(
        set_key="19",
        champions=[Champion(id="U_A", names={"zh_cn": "阿"}, cost=1, traits=["T_Band"]), Champion(id="U_B", names={"zh_cn": "波"}, cost=2, traits=["T_Band"]),
                   Champion(id="U_C", names={"zh_cn": "次"}, cost=3, traits=[])],
        traits=[Trait(id="T_Band", names={"zh_cn": "甲队"}, breakpoints=[2, 4])],
        items=[Item(id="I_Sword", names={"zh_cn": "剑"}, kind="component"), Item(id="I_Chest", names={"zh_cn": "宝箱"}, kind="other")],
        augments=[Augment(id=k, names={"zh_cn": "名" + k}, tier="gold", desc={"zh_cn": d}) for k, d in DESCS.items()],
    )


def test_the_rules_read_the_wording_and_quote_the_games_own_sentence():
    want = {"Q_Slam": ("bench", "round"), "Q_Code": ("code", "goal"), "Q_Max": ("level", "goal"), "Q_Tour": ("tour", "goal"),
            "Q_Pair": ("pair", "round"), "Q_Few": ("few", "round"), "Q_Exp": ("expedition", "goal"), "Q_Clear": ("bench", "round")}
    for aid, desc in DESCS.items():
        hit = rule_of(desc)
        assert (hit[:2] if hit else None) == want.get(aid), aid
    assert rule_of(DESCS["Q_Slam"])[2] == "在每场玩家对战回合结束时，如果你的备战席没有任何装备(消耗品除外)，获得2经验值。"
    assert rule_of(DESCS["Q_Tour"])[2] == "【甲队】的弈子总星级达到6！"
    # 远征: what happens each round and what it pays, not the unit it hands over at once
    assert rule_of(DESCS["Q_Exp"])[2] == "每回合开始时，失去备战席最右侧栏位的弈子。当你通过这种方式失去的弈子总价值达到33金币时，获得1个强力奖励。"
    assert len({r[0] for r in RULES}) == len(RULES)


def test_progress_comes_from_the_readings_and_says_so_when_it_cannot_be_seen():
    sd = setdata()
    board = [{"id": "U_A", "star": 2}, {"id": "U_B", "star": 3}, {"id": "U_C", "star": 1}, {"id": "U_C", "star": 1}]
    bench = {"value": [{"slot": 1, "empty": False, "id": "I_Sword"}, {"slot": 2, "empty": False, "id": "I_Chest"}, {"slot": 3, "empty": True}]}
    q = quests_state([{"id": k} for k in DESCS] + [{"id": "Q_Slam"}, {"id": "nope"}], sd, Lookup(sd), {"me": {"board": board}}, level=7, bench=bench)
    by = {x["id"]: x for x in q["items"]}
    assert set(by) == {"Q_Slam", "Q_Code", "Q_Max", "Q_Tour", "Q_Pair", "Q_Few", "Q_Exp", "Q_Clear"}  # once each; Later / Pilfer ask nothing
    assert (by["Q_Slam"]["progress"], by["Q_Slam"]["status"]) == ("装备栏现在有 1 件装备", "todo")  # the chest (other) is not counted
    assert (by["Q_Max"]["progress"], by["Q_Max"]["status"]) == ("现在 7 级，到 9 级兑现", "todo")
    assert by["Q_Tour"]["progress"] == "甲队 总星级 5/6（按上回合结算的场上）" and by["Q_Tour"]["status"] == "todo"
    assert (by["Q_Pair"]["progress"], by["Q_Pair"]["status"]) == ("场上正好 2 个：次", "ok")
    assert by["Q_Few"]["status"] == "todo" and by["Q_Few"]["progress"].startswith("甲队 现在 2 个")
    for k in ("Q_Code", "Q_Exp", "Q_Clear"):
        assert (by[k]["progress"], by[k]["status"]) == (NOT_SEEN, "unknown"), k
    done = quests_state([{"id": "Q_Max"}, {"id": "Q_Slam"}], sd, Lookup(sd), {"me": {"board": board}}, level=9,
                        bench={"value": [{"slot": 1, "empty": True}]})
    assert [(x["id"], x["status"]) for x in done["items"]] == [("Q_Max", "done"), ("Q_Slam", "ok")]
    unread = quests_state(["Q_Slam"], sd, Lookup(sd), {"me": {"board": []}}, level=None, bench=None)["items"][0]
    assert unread["status"] == "unknown" and unread["progress"] == NOT_SEEN  # the item bench not read: not "0 件"
    assert quests_state([{"id": "Q_Later"}], sd, Lookup(sd), {"me": {}}) == {"items": []} == quests_state(None, sd, Lookup(sd))


def test_the_view_lists_what_is_left_to_do_and_nothing_once_out():
    items = [{"id": "a", "name": "甲", "tier": "gold", "kind": "goal", "rule": "level", "text": "t", "progress": "p", "status": s}
             for s in ("todo", "unknown", "ok", "done")]
    st = {"match": {"me": {"health": 50}}, "quests": {"items": items}}
    assert [x["status"] for x in view_state(st)["quests"]] == ["todo", "unknown"]
    assert view_state({"match": {"me": {"health": 0}}, "quests": {"items": items}})["quests"] is None
    assert view_state({"match": {"me": {"health": 50}}, "quests": {"items": items[2:]}})["quests"] is None

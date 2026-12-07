"""The situational blocks' conditions and contents (cloudpeak.situation, view.gear_actions / uses_view). Synthetic data."""

from cloudpeak.models import Augment, Champion, SetData, Trait
from cloudpeak.situation import aug_row, carousel_soon, ladder
from cloudpeak.view import gear_actions, uses_view


def test_augment_row_while_a_pick_is_ahead():
    assert aug_row(0, "1-4") and aug_row(2, "4-2") and aug_row(1, None)
    assert not aug_row(3, "3-5") and not aug_row(2, "4-3")


def test_carousel_box_in_the_round_before_and_in_it():
    assert carousel_soon("1-1") and carousel_soon("3-3") and carousel_soon("4-4") and carousel_soon("5-6", "carousel")
    assert not carousel_soon("3-2") and not carousel_soon("1-3") and not carousel_soon(None)


def sd():
    return SetData(set_key="19",
                   champions=[Champion(id=u, names={"zh_cn": u}, cost=1, traits=t) for u, t in
                              {"A": ["T1", "T2"], "B": ["T1", "T3"], "C": ["T2", "T3"], "D": ["T4"], "U": ["TU"]}.items()],
                   traits=[Trait(id=t, names={"zh_cn": "羁" + t}, breakpoints=[2, 4]) for t in ("T1", "T2", "T3", "T4")]
                   + [Trait(id="TU", names={"zh_cn": "独"}, breakpoints=[1])],
                   augments=[Augment(id="DA_TraitLadder", names={"zh_cn": "羁绊天梯"})])


def test_trait_ladder_only_with_its_augment_and_counts_non_unique_traits():
    play = [{"comp": {"key": "k1", "name": "一", "units": [{"id": "D"}, {"id": "U"}]}},
            {"comp": {"key": "k2", "name": "二", "units": [{"id": "A"}, {"id": "B"}, {"id": "C"}]}}]
    assert ladder(play, [{"id": "A"}], [], [], sd()) is None
    lad = ladder(play, [{"id": "A"}, {"id": "B"}, {"id": "U"}], [], ["DA_TraitLadder"], sd())
    assert lad["augment"] == "羁绊天梯" and not lad["picked"] and lad["mine"] == 1  # 羁T1 2; the unique trait does not count
    assert [c["key"] for c in lad["comps"]] == ["k2", "k1"] and lad["comps"][0]["count"] == 3


def test_gear_actions_say_make_move_and_idle():
    gear = {"t": {"assigned": [{"item": "I1", "name": "无尽", "to_name": "甲", "from": "在乙身上", "remover": True},
                               {"item": "I2", "name": "板甲", "to_name": "丙", "from": None}]}}
    held = {"completed": [{"item": "I1", "name": "无尽"}, {"item": "I2", "name": "板甲"}, {"item": "I3", "name": "饮血", "where_text": "装备栏"},
                          {"item": "I3", "name": "饮血", "where_text": "装备栏"}]}
    combine = {"pairs": [{"components": [{"name": "剑"}, {"name": "拳"}], "name": "无尽", "unit_name": "甲"}]}
    out = gear_actions(gear, held, combine, "t")
    assert [l["kind"] for l in out["lines"]] == ["make", "move", "idle"]
    assert out["first"] == "做 无尽（剑+拳）给 甲" and out["lines"][2]["text"] == "饮血 ×2（装备栏）：计划里没人用"
    assert gear_actions({"t": {"assigned": [], "far": "够不着"}}, held, None, "t")["lines"] == [{"kind": "far", "text": "够不着"}]
    assert gear_actions({}, {}, None, "t") is None


def test_the_line_says_what_of_my_hand_the_target_uses():
    t = {"hand": {"augments": {"names": ["我欲成仙"]}, "emblems": {"names": ["国风纹章"]}}}
    assert uses_view(t) == {"text": "用得上：海克斯「我欲成仙」 · 国风纹章", "first": "我欲成仙"}
    assert uses_view({"hand": {"augments": {"names": []}}}) is None and uses_view(None) is None


def test_stop_rows_carry_the_pool_numbers_of_the_gone_units_table():
    from cloudpeak.view import with_pool

    stop = {"go": [{"id": "X", "name": "甲", "star": 3, "text": "甲 3★，还差 4 张"}], "opt": [], "done": []}
    out = with_pool(stop, [{"id": "X", "left": 9, "p": [0.4, 0.55]}])
    assert out["go"][0]["text"] == "甲 3★，还差 4 张（池里最多剩 9 张 · 预算内做到 40–55%）" and out["go"][0]["left"] == 9
    assert with_pool(None, []) is None


def test_a_units_best_radiant_and_artifact_are_the_ones_it_does_best_with():
    from cloudpeak.models import Item
    from cloudpeak.pages import special_items

    sd = SetData(set_key="19", champions=[Champion(id="U", names={"zh_cn": "甲"}, cost=4)],
                 items=[Item(id="R1", names={"zh_cn": "光明一"}, kind="radiant"), Item(id="R2", names={"zh_cn": "光明二"}, kind="radiant"),
                        Item(id="A1", names={"zh_cn": "神器一"}, kind="artifact"), Item(id="C1", names={"zh_cn": "成装"}, kind="completed")])
    table = {"units": {"U": {"games": 10000, "avg_place": 4.5}},
             "unit_items": {"U": {"R1": {"games": 600, "avg_place": 3.9}, "R2": {"games": 600, "avg_place": 3.5},
                                  "R3": {"games": 400, "avg_place": 2.0},  # under pages.RADIANT_MIN_GAMES boards: not named
                                  "A1": {"games": 400, "avg_place": 4.9}, "C1": {"games": 4000, "avg_place": 3.0}}}}
    sd.items.append(Item(id="R3", names={"zh_cn": "光明三"}, kind="radiant"))
    got = special_items("U", table, sd)
    assert got["radiant"]["item"]["id"] == "R2" and got["radiant"]["diff"] < 0 and got["radiant"]["games"] == 600
    assert got["artifact"] is None  # worse with it than without: not recommended
    assert special_items("X", table, sd) == {"radiant": None, "artifact": None}


def test_units_to_unlock_come_from_the_game_text_and_drop_once_had():
    from cloudpeak.compcard import _expert_unlock_tips, unlocks_of
    from cloudpeak.comps import Lookup
    from cloudpeak.models import Comp, Sheets
    from cloudpeak.view import unlocks_view

    sd = SetData(set_key="19", champions=[
        Champion(id="V", names={"zh_cn": "弗拉基米尔", "en_us": "Vladimir"}, cost=5, unlockable=True,
                 unlock_text={"zh_cn": "仅1个弈子处在战场的前两排。"}, unlock_level=8),
        Champion(id="N", names={"zh_cn": "普通", "en_us": "Plain"}, cost=1)])
    sheets = Sheets(set_key="19", comps=[Comp(id="ac", name="x", tempo="Stage 3: hold gold. Position to unlock Vlad on 8.")])
    card = {"source": "academy", "id": "ac", "units": [{"id": "V"}, {"id": "N"}], "carries": [{"id": "V"}]}
    got = unlocks_of(card, sheets, Lookup(sd))
    assert got == [{"id": "V", "name": "弗拉基米尔", "cost": 5, "text": "仅1个弈子处在战场的前两排。", "level": 8,
                    "tips": ["Position to unlock Vlad on 8."]}]
    assert _expert_unlock_tips(None, "Vladimir") == []
    state = {"compcard": {"unlocks": got}, "match": {"me": {"health": 50}}}
    assert unlocks_view(state, [{"id": "V", "have": [0, 0]}]) == got
    assert unlocks_view(state, [{"id": "V", "have": [0, 1]}]) is None  # bought once: unlocked



def test_a_comps_emblem_win_conditions_and_where_i_stand():
    from cloudpeak.compcard import emblems_needed
    from cloudpeak.comps import Lookup
    from cloudpeak.models import Item, Trait
    from cloudpeak.view import emblem_need_view

    sd = SetData(set_key="19", champions=[Champion(id="J", names={"zh_cn": "烬"}, cost=4)],
                 traits=[Trait(id="T_H", names={"zh_cn": "制作人"}, breakpoints=[2, 3])],
                 items=[Item(id="E_H", names={"zh_cn": "制作人纹章"}, kind="emblem", associated_traits=["T_H"])])
    raw = {"win_conditions": [{"type": "unit", "id": "J", "rank": 1},
                              {"type": "item", "subtype": "emblem", "id": "E_H", "rank": 3, "improvement": 1.066, "pick_rate": 0.1235}],
           "items_stats": [{"id": "E_H", "holders": [{"id": "J", "pick_rate": 0.4}]}]}
    got = emblems_needed(raw, Lookup(sd))
    assert got == [{"item": "E_H", "name": "制作人纹章", "trait": "T_H", "trait_name": "制作人", "holder": {"id": "J", "name": "烬"},
                    "better": 1.07, "pick_rate": 0.123}]
    assert emblems_needed(None, Lookup(sd)) == []
    state = {"compcard": {"emblems_needed": got}, "match": {"me": {"health": 40}}}
    assert emblem_need_view(state, None)[0]["status"] == "缺"
    assert emblem_need_view(state, {"emblems": [{"item": "E_H"}]})[0]["status"] == "有"
    assert emblem_need_view(state, {"bases": [{"options": [{"item": "E_H", "ready": True}]}]})[0]["status"] == "能合"


def test_gear_actions_follow_the_component_plan_when_there_is_one():
    from cloudpeak.view import gear_actions

    plan = {"build": [{"item": "I_IE", "name": "无尽之刃", "unit": "X", "unit_name": "霞", "main": True,
                       "components": [{"id": "C_Sword", "name": "大剑", "where": "在锤石身上"}, {"id": "C_Glove", "name": "拳套", "where": "装备栏"}]}],
            "use": [{"item": "I_W", "name": "狂徒", "unit": "Y", "unit_name": "锤石", "components": [{"id": "C_B", "name": "腰带", "where": "装备栏"},
                                                                                                  {"id": "C_B", "name": "腰带", "where": "装备栏"}]}],
            "keep": [{"component": {"id": "C_Tear", "name": "女神之泪", "where": "装备栏"}, "text": "留女神之泪：等大剑合朔极之矛给霞",
                      "instead": {"name": "蓝霸符"}}],
            "spare": [{"component": {"id": "C_Rod", "name": "大棒", "where": "装备栏"}, "text": "大棒：暂时没人用"}],
            "missing": ["装备栏没读到"]}
    combine = {"pairs": [{"components": [{"name": "别的"}], "name": "不该出现", "unit_name": "谁"}]}
    out = gear_actions({}, {}, combine, "t", plan)
    kinds = [ln["kind"] for ln in out["lines"]]
    assert kinds == ["make", "make", "keep", "spare", "note"]
    assert out["lines"][0]["text"] == "做 无尽之刃（大剑+拳套）给 霞（主C）：大剑在锤石身上，把装备栏的拳套拖上去"
    assert out["lines"][0]["parts"] == ["C_Sword", "C_Glove"] and out["lines"][0]["main"] is True
    assert out["lines"][1]["text"] == "做 狂徒（腰带+腰带）给 锤石"
    assert out["lines"][2]["instead"] == "蓝霸符" and all("不该出现" not in ln["text"] for ln in out["lines"])
    assert out["first"].startswith("做 无尽之刃")
    assert gear_actions({}, {}, combine, "t", None)["lines"][0]["text"].startswith("做 不该出现")  # no plan: the bench pairing

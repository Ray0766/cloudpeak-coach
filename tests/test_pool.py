"""Pool remaining, shop odds, hit chances, shop highlight and Team Planner codes (synthetic data only)."""

import json
import math

from cloudpeak.models import Champion, SetData
from cloudpeak.pool import (
    REROLL_COST,
    SHOP_ODDS,
    expected_rolls,
    held_copies,
    hit_within_gold,
    level_odds,
    opponent_copies,
    planner_code,
    planner_info,
    pool_remaining,
    pool_state,
    shop_distribution,
    shop_highlight,
    tier_remaining,
)


def _champ(cid, name, cost, pool, code=None, unlockable=False, pool_tier=None, shop=True):
    return Champion(
        id=cid, names={"zh_cn": name}, cost=cost, pool_count=pool, planner_code=code,
        unlockable=unlockable, pool_tier=pool_tier, shop_unit=shop,
    )


def _setdata():
    return SetData(
        set_key="19",
        champions=[
            _champ("A1", "甲", 1, 30, "3e9"),
            _champ("A2", "乙", 1, 30, "3ea"),
            _champ("A3", "丙", 1, 30, "3eb", unlockable=True),
            _champ("D1", "丁", 4, 10, "401", pool_tier=4),
            _champ("D2", "戊", 4, 10, "402", pool_tier=4),
            _champ("D3", "己", 4, 10, "402", unlockable=True, pool_tier=4),  # shares D2's code
            _champ("X7", "庚", 7, 9, "44f", unlockable=True, pool_tier=5),
            _champ("S0", "召唤物", 5, None, None, shop=False),
        ],
    )


def _match(me_board=(), ledger=None, others=()):
    players = [{"slot": 1, "me": True, "alive": True, "units": list(me_board)}]
    for k, (alive, units) in enumerate(others, start=2):
        players.append({"slot": k, "me": False, "alive": alive, "units": list(units)})
    return {
        "game_id": 1,
        "last_write": {"write": 2, "length_s": 1500, "stage": "4-2", "alive": 7},
        "me": {"slot": 1, "board": list(me_board)},
        "players": players,
        "ledger": {"units": ledger or {}, "copies_is_upper_bound": True},
    }


def _u(uid, star):
    return {"id": uid, "star": star, "items": []}


# ----------------------------------------------------------------- shop model


def test_shop_distribution_matches_exact_small_cases():
    # one slot, tier certain, half the tier is the target
    assert math.isclose(shop_distribution(1.0, 60, 30, slots=1)[1], 0.5)
    # two slots drawn without replacement from 60 copies, 30 of them the target
    dist = shop_distribution(1.0, 60, 30, slots=2)
    assert math.isclose(dist[0], math.comb(30, 2) / math.comb(60, 2))
    assert math.isclose(sum(dist), 1.0)
    # tier odds 0 or no copy left: never shows up
    assert shop_distribution(0.0, 100, 10)[0] == 1.0
    assert shop_distribution(0.5, 100, 0)[0] == 1.0
    # only the target left in the tier and the tier always drawn: all five slots
    assert math.isclose(shop_distribution(1.0, 10, 10)[5], 1.0)


def test_expected_rolls_and_gold_budget():
    # 1 target among 10 copies, 5 slots always of that tier: each refresh shows it with p = 1/2
    assert math.isclose(expected_rolls(1, 1.0, 10, 1), 2.0)
    assert expected_rolls(2, 1.0, 10, 1) is None  # fewer copies left than needed
    assert expected_rolls(1, 0.0, 10, 5) is None  # tier not in the shop at this level
    assert expected_rolls(0, 0.0, 10, 5) == 0.0
    # cost 1: 7 gold = 3 refreshes + the purchase; 6 gold leaves no gold to buy after the 3rd
    assert math.isclose(hit_within_gold(1, 2 * REROLL_COST + 3, 1, 1.0, 10, 1), 0.875)
    assert math.isclose(hit_within_gold(1, 3 * REROLL_COST, 1, 1.0, 10, 1), 0.75)
    assert hit_within_gold(1, REROLL_COST, 1, 1.0, 10, 1) == 0.0
    more = [hit_within_gold(3, g, 4, 0.3, 200, 8) for g in (20, 40, 80)]
    assert more == sorted(more) and 0 < more[0] < more[-1] < 1


def test_level_odds_prefers_a_valid_hud_read():
    hud = level_odds(7, [16, 30, 43, 10, 1])
    assert hud["source"] == "hud" and math.isclose(sum(hud["odds"]), 1.0)
    other = level_odds(8, [16, 30, 43, 10, 1])  # level misread: the bar on screen wins, with a note
    assert other["source"] == "hud" and "不同" in other["note"]
    table = level_odds(8, [16, 30, 43])  # partial read: the table
    assert table["source"] == "rule" and table["percent"] == list(SHOP_ODDS[8]) and table["verified"]
    assert level_odds(10, None)["verified"] is False
    assert level_odds(None, None) is None
    assert all(sum(row) == 100 for row in SHOP_ODDS.values())


# ----------------------------------------------------------------- pool counts


def test_held_copies_keep_board_and_ledger_as_a_range():
    match = _match(me_board=[_u("A1", 2), _u("A1", 1), _u("D1", 1)], ledger={"A1": {"copies": 7}, "A2": {"copies": 2}})
    held = held_copies(match)
    assert held["A1"]["lo"] == 4 and held["A1"]["hi"] == 7 and held["A1"]["board_star"] == 2
    assert held["A2"] == {"lo": 0, "hi": 2, "board_star": None, "source": ["ledger"]}
    assert held["D1"]["lo"] == held["D1"]["hi"] == 1  # on the board, not in the ledger (a carousel unit)
    # holdings alone (no match): the low()/high() form and the older counts/board_star form
    class New:
        board_star = {"D2": 2}
        source = "shop"

        def low(self, uid):
            return {"D2": 3}.get(uid, 0)

        def high(self, uid):
            return {"D2": 5}.get(uid, 0)

        def ids(self):
            return ["D2"]

    assert held_copies(None, New())["D2"] == {"lo": 3, "hi": 5, "board_star": 2, "source": ["shop"]}

    class Old:
        counts = {"A2": 4}
        board_star = {"A2": 1}
        source = "clientlog"

    assert held_copies(None, Old())["A2"]["lo"] == 1 and held_copies(None, Old())["A2"]["hi"] == 4


def test_remaining_takes_off_living_opponents_only():
    sd = _setdata()
    match = _match(
        me_board=[_u("D1", 2)],
        ledger={"D1": {"copies": 4}},
        others=[(True, [_u("D1", 1), _u("D2", 2)]), (False, [_u("D1", 3)]), (None, [_u("D1", 1)])],
    )
    opp, info = opponent_copies(match)
    assert opp == {"D1": 2, "D2": 3} and info["players"] == 2 and info["skipped_dead"] == 1
    assert info["as_of"] == {"write": 2, "stage": "4-2", "length_s": 1500}
    rem = pool_remaining(sd, held_copies(match), opp)
    assert rem["D1"] == {"pool": 10, "mine_lo": 3, "mine_hi": 4, "opp": 2, "max": 5, "low": 4, "tier": 4}
    assert "S0" not in rem  # not a shop unit
    assert rem["X7"]["tier"] == 5  # the 7-cost is drawn as a 5-cost
    # locked unlockables stay out of my tier's denominator until held or seen in my shop
    assert tier_remaining(sd, rem, 4, set()) == (5 + 7, 4 + 7)
    assert tier_remaining(sd, rem, 4, {"D3"}) == (5 + 7 + 10, 4 + 7 + 10)


# ----------------------------------------------------------------- shop and planner


def test_shop_highlight_marks_completions_targets_and_others():
    held = {"A1": {"lo": 2, "hi": 2}, "A2": {"lo": 1, "hi": 2}, "D1": {"lo": 7, "hi": 7}}
    rows = shop_highlight(["A1", "A2", "D1", "D2", None], ["D2"], held, _setdata())
    kinds = [(r["kind"], r["completes"], r["certain"]) for r in rows]
    assert kinds == [
        ("completes", 2, True),  # 2 held on the board + 1 in the shop
        ("completes", 2, False),  # only if the second copy (ledger) is still on the bench
        ("other", None, None),  # 7 + 1 copies: no 3-star yet
        ("target", None, None),
        ("empty", None, None),
    ]
    assert rows[0]["name"] == "甲" and rows[1]["text"].startswith("买下可升 2★")
    two = shop_highlight(["D1", "D1", "A2", "A2", "A2"], [], held, None)
    assert two[0]["completes"] == 3 and two[0]["certain"] and two[2]["completes"] == 2
    assert shop_highlight(None, [], held) is None


def test_planner_code_follows_the_client_format():
    sd = _setdata()
    code = planner_code(["A1", "D1", "S0", "A1", "nope", "X7"], sd)
    assert code == "02" + "3e9" + "401" + "44f" + "000" * 7 + "TFTSet19"
    info = planner_info(["D2"] + [f"x{k}" for k in range(3)], sd)
    assert info["skipped"] == ["x0", "x1", "x2"] and info["ambiguous"] == {"D2": ["D3"]} and "相同" in info["note"]
    many = planner_info(["A1", "A2", "A3", "D1", "D2", "D3", "X7"] * 2, sd)
    assert len(many["units"]) == 7 and many["dropped"] == []
    assert planner_code(["S0"], sd) is None


# ----------------------------------------------------------------- panel


def test_pool_state_panel_shape():
    sd = _setdata()
    match = _match(
        me_board=[_u("D1", 2)],
        ledger={"D1": {"copies": 4}, "A1": {"copies": 1}},
        others=[(True, [_u("D1", 1), _u("D2", 2)])],
    )
    hud = {"level": 8, "gold": 50, "odds": None, "shop": ["D1", "D3", "A1", None, None], "shop_ambiguous": [False, True]}
    state = pool_state(match, hud, sd, ["D1", "D3", "X7", "S0", "zzz"], None)
    json.dumps(state, ensure_ascii=False)
    assert state["odds"]["source"] == "rule" and state["budget"] == 50 and state["budget_source"] == "hud"
    assert state["as_of"]["stage"] == "4-2"
    rows = {u["id"]: u for u in state["units"]}
    d1 = rows["D1"]
    assert d1["held"] == {"lo": 3, "hi": 4, "board_star": 2, "source": "eog+ledger"}
    assert d1["need"]["3"] == {"lo": 5, "hi": 6} and d1["remaining"]["max"] == 6 and d1["in_shop"] == 1
    p = d1["p_next_shop"]
    assert 0 < p["lo"] <= p["hi"] < 1
    star3 = d1["star"]["3"]
    assert 0 <= star3["p_budget"]["lo"] <= star3["p_budget"]["hi"] <= 1 and star3["rolls"]["lo"] > 0
    assert d1["star"]["2"]["done"] and d1["text"].startswith("丁：持有 3–4 张，3★ 还差 5–6")
    assert rows["D3"]["locked"] is False  # it is in my shop, so it is unlocked
    assert rows["X7"]["locked"] is True and "需先解锁" in rows["X7"]["text"]
    assert rows["S0"]["remaining"] is None and rows["S0"]["p_next_shop"] is None
    assert any("zzz" in n for n in state["notes"])
    assert [s["kind"] for s in state["shop"]] == ["target", "target", "other", "empty", "empty"]
    assert state["shop"][1]["ambiguous"] is True
    assert state["planner"]["code"].startswith("02401402")
    # nothing read yet: no level, no gold, no game
    bare = pool_state(None, None, sd, ["A1"], None)
    assert bare["odds"] is None and bare["budget_source"] == "rule" and bare["shop"] is None
    assert len(bare["missing"]) == 2 and "等级未知" in bare["units"][0]["text"]
    assert pool_state(match, hud, None, ["A1"], None) is None


def test_tier_out_of_reach_at_this_level():
    state = pool_state(_match(), {"level": 3, "gold": 30}, _setdata(), ["D1"], None)
    d1 = state["units"][0]
    assert d1["p_next_shop"]["hi"] == 0 and d1["star"]["2"]["p_budget"]["hi"] == 0
    assert d1["star"]["2"]["rolls"]["lo"] is None and "刷不到 4 费" in d1["text"]


def test_star_odds_pair_the_copies_held_with_the_pool_they_leave():
    """Held 3 (board) to 6 (ledger): holding h leaves pool - h, so needing 9 - h goes with pool - h.
    The range must stay inside what h = 3..6 can give (sold copies go back to the pool)."""
    from cloudpeak.pool import level_odds as _odds, unit_progress

    sd = _setdata()
    d1 = sd.champion_by_id()["D1"]
    odds = _odds(8)
    budget = 60

    def at(lo, hi):
        held = {"D1": {"lo": lo, "hi": hi}}
        rem = pool_remaining(sd, held, {})
        tl = tier_remaining(sd, rem, 4, set(), include=["D1"])
        return unit_progress(d1, held["D1"], rem["D1"], tl, odds, budget)["star"]["3"]

    row = at(3, 6)
    each = [at(h, h) for h in range(3, 7)]
    p_each = [s["p_budget"]["lo"] for s in each]
    rolls_each = [s["rolls"]["lo"] for s in each]
    assert row["p_budget"]["hi"] <= max(p_each) + 1e-9 and row["p_budget"]["lo"] >= min(p_each) - 1e-9
    assert row["rolls"]["hi"] is not None and row["rolls"]["lo"] >= min(rolls_each) - 0.05
    assert row["rolls"]["hi"] <= max(rolls_each) + 0.05
    assert not row["done"]

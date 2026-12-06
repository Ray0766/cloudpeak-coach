"""Scout table, board strength, the lobby review and personal stats (all synthetic data)."""

import json
import sqlite3

import pytest

from cloudpeak.models import Champion, Item, SetData
from cloudpeak.personal import (
    MIN_GAMES_FOR_FLAG,
    carry_of,
    classify,
    gap_flag,
    load_field_stats,
    load_my_games,
    personal_state,
)
from cloudpeak.review import build_review, game_rounds, lobby_at, load_snapshots
from cloudpeak.scout import board_changes, board_strength, scout_state, unit_count, unit_power

SD = SetData(
    set_key="19",
    champions=[
        Champion(id="U1", names={"zh_cn": "一费"}, cost=1),
        Champion(id="U2", names={"zh_cn": "二费"}, cost=2),
        Champion(id="U4", names={"zh_cn": "四费"}, cost=4),
        Champion(id="U5", names={"zh_cn": "五费"}, cost=5),
        Champion(id="SUM", names={"zh_cn": "召唤物"}, cost=0, shop_unit=False),
    ],
    items=[
        Item(id="IE", names={"zh_cn": "无尽"}, kind="completed"),
        Item(id="RAD", names={"zh_cn": "光明"}, kind="radiant"),
        Item(id="CMP", names={"zh_cn": "大剑"}, kind="component"),
        Item(id="EMB", names={"zh_cn": "纹章"}, kind="emblem"),
    ],
)


def u(uid, star=1, items=()):
    return {"id": uid, "star": star, "items": list(items)}


def player(slot, hp, units, me=False, standing=None):
    return {"slot": slot, "key": f"k{slot:019d}", "name": f"P{slot}", "me": me, "health": hp, "alive": hp > 0,
            "standing": standing if standing is not None else slot + 1, "units": units}


def match(write, players, game_id=111):
    return {"game_id": game_id, "last_write": {"write": write, "length_s": 600 + write, "stage": "4-1", "alive": sum(p["alive"] for p in players)},
            "players": players}


# ------------------------------------------------------------------ strength


def test_unit_power_follows_cost_star_and_items():
    champs, items = SD.champion_by_id(), SD.item_by_id()
    assert unit_power(u("U1"), champs, items) == pytest.approx(1.0)
    assert unit_power(u("U4", 2), champs, items) == pytest.approx(4 * 1.8)
    assert unit_power(u("U5", 3, ["IE", "RAD"]), champs, items) == pytest.approx(5 * 1.8 ** 2 * (1 + 0.25 + 0.4))
    assert unit_power(u("SUM", 1, ["IE"]), champs, items) == 0.0  # a cost-0 summon takes no slot
    assert unit_power(u("NEW"), champs, items) == pytest.approx(1.0)  # unknown unit counts as 1 cost


def test_board_strength_and_count_skip_summons():
    board = [u("U1", 2), u("U4", 1, ["IE"]), u("SUM")]
    assert board_strength(board, SD) == pytest.approx(round(1.8 + 4 * 1.25, 1))
    assert unit_count(board, SD) == 2
    assert board_strength([], SD) == 0 and board_strength(None, None) == 0


def test_board_changes_sees_star_ups_new_and_gone():
    prev = [u("U1"), u("U1"), u("U2"), u("U4")]
    cur = [u("U1", 2), u("U2"), u("U5")]
    ch = board_changes(prev, cur, SD)
    assert [(x["id"], x["from"], x["to"]) for x in ch["star_ups"]] == [("U1", 1, 2)]
    assert [x["id"] for x in ch["new_units"]] == ["U5"] and [x["id"] for x in ch["gone_units"]] == ["U4"]
    assert ch["copies_delta"] == (3 + 1 + 1) - (1 + 1 + 1 + 1)
    assert ch["rolled"] is True
    assert board_changes(cur, cur, SD)["rolled"] is False


# --------------------------------------------------------------------- scout


def lobby(write, strong_me=False):
    me_units = [u("U5", 2, ["IE", "IE"]), u("U4", 2)] if strong_me else [u("U1")]
    return [
        player(0, 60, me_units, me=True),
        player(1, 80, [u("U4", 2, ["RAD"]), u("U2", 2)]),
        player(2, 20, [u("U1", 3), u("U2")]),
        player(3, 0, [u("U5")], standing=8),  # out: keeps its last board, gets no rank
    ]


def test_scout_state_ranks_alive_players_and_reports_changes():
    prev = match(3, lobby(3))
    cur = match(4, lobby(4, strong_me=True))
    s = scout_state(cur, prev, SD)
    assert s["available"] and s["as_of"] == {"write": 4, "stage": "4-1", "length_s": 604, "alive": 3}
    by_slot = {p["slot"]: p for p in s["players"]}
    assert by_slot[0]["strength_rank"] == 1 and by_slot[0]["hp_rank"] == 2
    assert by_slot[3]["strength_rank"] is None and by_slot[3]["hp_rank"] is None and not by_slot[3]["alive"]
    assert [r["slot"] for r in s["ranking"]["hp"]] == [1, 0, 2]
    assert s["me"]["text"] == "场面 1/3 · 血量 2/3"
    me_changes = by_slot[0]["changes"]
    assert {x["id"] for x in me_changes["new_units"]} == {"U5", "U4"} and me_changes["gone_units"][0]["id"] == "U1"
    assert by_slot[0]["changes_since"] == 3
    assert by_slot[1]["changes"]["rolled"] is False
    assert by_slot[0]["comp"] is None and by_slot[0]["name"] == "P0"
    assert by_slot[0]["units"][0]["name"] == "五费" and by_slot[0]["units"][0]["items"][0]["name"] == "无尽"
    json.dumps(s)  # serialisable


def test_scout_state_without_previous_or_from_another_game():
    cur = match(4, lobby(4))
    for prev in (None, match(3, lobby(3), game_id=222), match(4, lobby(4))):
        s = scout_state(cur, prev, SD)
        assert all(p["changes"] is None for p in s["players"])
        assert "没有更早的一次写入" in s["note"]
    assert scout_state(None, None, SD) is None
    empty = scout_state({"game_id": 1, "players": [], "last_write": None}, None, SD)
    assert empty["available"] is False and empty["players"] == []
    assert scout_state(cur, None, None)["available"]  # no set data: still a table, with a note


def test_scout_state_accepts_a_snapshot_record_as_previous():
    snap = {"game_id": 111, "write": 3, "players": lobby(3)}
    s = scout_state(match(4, lobby(4, strong_me=True)), snap, SD)
    assert s["players"][0]["changes"]["new_units"]


# -------------------------------------------------------------------- review


def snapshots(n=3, t0=1000.0):
    out = []
    for w in range(1, n + 1):
        players = [
            player(0, 100 - 10 * w, [u("U1", min(w, 3))], me=True),
            player(1, 100 - 5 * w, [u("U4", 2, ["IE"])]),
        ]
        out.append({"game_id": 111, "write": w, "mtime": t0 + 100 * w, "length_s": 100 * w, "stage": f"3-{w}", "log_phase": None,
                    "alive": 2, "me_slot": 0, "players": players})
    return out


def test_game_rounds_curves_and_final_boards():
    r = game_rounds(snapshots(), SD)
    assert [w["stage"] for w in r["writes"]] == ["3-1", "3-2", "3-3"]
    me = r["players"][0]
    assert me["me"] and me["hp"] == [90, 80, 70]
    assert me["strength"] == [1.0, 1.8, round(1.8 ** 2, 1)]
    assert r["players"][1]["strength"] == [9.0, 9.0, 9.0]
    assert [b["slot"] for b in r["final_boards"]] == [0, 1]  # ordered by standing
    assert r["final_boards"][1]["units"][0]["items"][0]["name"] == "无尽"
    assert game_rounds([], SD) is None


def test_lobby_at_uses_the_newest_write_before_the_decision():
    snaps = snapshots()
    assert lobby_at(1150.0, snaps, SD)["write"] == 1
    at = lobby_at(1300.0, snaps, SD)
    assert at["write"] == 3 and at["strength_rank"] == 2 and at["hp_rank"] == 2 and at["alive"] == 2
    assert lobby_at(999.0, snaps, SD) is None


def test_build_review_adds_rounds_and_lobby_to_decision_points():
    games = [{"game_id": 111, "placement": None, "placement_range": [1, 2], "placement_note": "还剩 2 人", "ended_at": 1500.0, "length_s": 500, "final": True},
             {"game_id": 222, "placement": 3, "ended_at": 9000.0, "length_s": 600, "final": True}]
    events = [{"ts": 1250.0, "type": "decision", "time": "x", "stage": "3-2",
               "hud": {"stage": "3-2", "gold": 30, "level": 6, "hp": 80}, "call": {"kind": "hold", "text": "存钱"}}]
    snaps = {"111": snapshots(), "222": snapshots(t0=8000.0)}
    data = build_review(events, games, {}, snaps, SD, {"111": {"totals": {"bought": 5, "star2": 1, "star3": 0}, "screens": {}}})
    by_id = {g["id"]: g for g in data["games"]}
    assert set(by_id) == {"111", "222"}  # 222 has no decision points but has writes
    g = by_id["111"]
    assert g["game"]["placement_range"] == [1, 2] and g["ledger"]["totals"]["bought"] == 5
    assert g["points"][0]["lobby"]["write"] == 2
    assert g["rounds"]["players"][0]["hp"] == [90, 80, 70]
    assert by_id["222"]["points"] == [] and by_id["222"]["rounds"]
    # the old call shape still works
    assert build_review(events, games, {})["games"][0]["rounds"] is None


def test_load_snapshots_reads_and_orders_lines(tmp_path):
    snaps = snapshots()
    (tmp_path / "111.snapshots.jsonl").write_text("\n".join(json.dumps(s) for s in reversed(snaps)) + "\nnot json\n", encoding="utf-8")
    assert [s["write"] for s in load_snapshots(111, tmp_path)] == [1, 2, 3]
    assert load_snapshots(999, tmp_path) == []


# ------------------------------------------------------------------ personal

COMPS = [
    {"id": "c1", "units": ["U1", "U2", "U4"], "avg_place": 4.0, "games": 1000, "name_parts": ["U4"]},
    {"id": "c2", "units": ["U5", "U4", "U2", "U1"], "avg_place": 3.5, "games": 500},
]


def test_classify_and_carry():
    comp, ov = classify([u("U1"), u("U2"), u("U4")], COMPS)
    assert comp["id"] == "c1" and ov == 1.0
    assert classify([u("U5")], COMPS)[0] is None  # 1 of 4 shared: below the threshold
    carry = carry_of([u("U1", 2, ["IE", "IE"]), u("U4", 1, ["IE", "RAD"]), u("U5", 1, ["CMP", "CMP"])], SD)
    assert carry["id"] == "U4"  # tie on items goes to the higher cost; components do not count
    assert carry_of([u("U1", 1, ["IE"])], SD) is None


def test_gap_flag_needs_games_and_size():
    assert gap_flag(MIN_GAMES_FOR_FLAG - 1, 3.0)[0] is False
    assert gap_flag(MIN_GAMES_FOR_FLAG, 0.5)[0] is False
    flagged, text = gap_flag(30, 1.2)
    assert flagged and "差" in text
    assert gap_flag(30, -1.2) == (True, "比大盘好 1.20 名")
    assert gap_flag(30, None)[0] is False


def test_personal_state_rows_and_flags():
    games = [{"game_id": str(i), "placement": 6, "units": [u("U1"), u("U2"), u("U4", 2, ["IE", "IE"])]} for i in range(12)]
    games.append({"game_id": "x", "placement": None, "units": [u("U1")]})
    field = {"source": "metatft-pbe", "unit": {"U4": {"games": 9000, "avg_place": 4.1}}, "item": {"IE": {"games": 50000, "avg_place": 4.4}}}
    s = personal_state(games, field, {"comps": COMPS, "source": "metatft-pbe"}, SD)
    assert s["available"] and s["games"] == 12 and s["excluded"] == 1
    comp = s["by_comp"][0]
    assert comp["id"] == "c1" and comp["name"] == "四费" and comp["games"] == 12 and comp["gap"] == 2.0 and comp["flag"]
    assert s["by_carry"][0]["id"] == "U4" and s["by_carry"][0]["field_avg"] == 4.1
    assert s["by_item"][0]["id"] == "IE" and s["by_item"][0]["games"] == 12
    assert s["lp"]["available"] is False
    few = personal_state(games[:3], field, {"comps": COMPS}, SD)
    assert not any(r["flag"] for r in few["by_comp"] + few["by_carry"] + few["by_item"])
    none = personal_state([], None, None, SD)
    assert none["available"] is False and none["missing"]


def test_personal_loaders_read_index_and_db_read_only(tmp_path):
    index = tmp_path / "index.jsonl"
    rows = [
        {"game_id": 1, "placement": 1, "final_board": [{"id": "U1", "star": 1, "items": []}]},  # not final: superseded
        {"game_id": 1, "placement": 2, "final": True, "final_board": [{"id": "RAW1", "star": 2, "items": ["IE"]}]},
        {"game_id": 2, "placement": None, "placement_range": [1, 3], "final": True, "final_board": [{"id": "U4", "star": 1, "items": []}]},
        {"game_id": 3, "placement": None, "final": True, "final_board": []},
    ]
    index.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    db = tmp_path / "stats.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE matches (match_id TEXT, source TEXT, set_key TEXT, queue TEXT, ranked INTEGER, ended_at REAL, length_s REAL, added_at REAL);"
        "CREATE TABLE players (match_id TEXT, player TEXT, placement INTEGER, is_me INTEGER);"
        "CREATE TABLE units (match_id TEXT, player TEXT, slot INTEGER, unit_id TEXT, star INTEGER, items TEXT);"
        "CREATE TABLE ext_stats (source TEXT, set_key TEXT, kind TEXT, key1 TEXT, key2 TEXT, games INTEGER, avg_place REAL, top4 REAL, win REAL, fetched_at REAL);"
    )
    conn.execute("INSERT INTO matches VALUES ('9','eog','19','NORMAL_TFT',0,0,0,0)")
    conn.execute("INSERT INTO players VALUES ('9','h1',4,1)")
    conn.execute("INSERT INTO players VALUES ('9','h2',1,0)")
    conn.execute("INSERT INTO units VALUES ('9','h1',0,'U5',2,'[\"IE\"]')")
    conn.execute("INSERT INTO ext_stats VALUES ('metatft-pbe','19','unit','U5','',100,4.2,0.5,0.1,1.0)")
    conn.execute("INSERT INTO ext_stats VALUES ('metatft-pbe','19','item','IE','',200,4.4,0.5,0.1,2.0)")
    conn.commit()
    conn.close()
    mine = {g["game_id"]: g for g in load_my_games(db, index, {"RAW1": "U1"})}
    assert set(mine) == {"1", "2", "9"}
    assert mine["1"]["placement"] == 2 and mine["1"]["units"][0]["id"] == "U1"
    assert mine["2"]["placement"] is None
    assert mine["9"]["source"] == "stats.db" and mine["9"]["units"] == [{"id": "U5", "star": 2, "items": ["IE"]}]
    field = load_field_stats(db, "19")
    assert field["source"] == "metatft-pbe" and field["unit"]["U5"]["avg_place"] == 4.2 and field["item"]["IE"]["games"] == 200
    assert load_field_stats(tmp_path / "missing.db", "19") is None


def test_personal_games_never_take_placement_minus_one(tmp_path):
    # earlier versions stored the start-of-game write (every placement -1, no units) as a match in stats.db
    index = tmp_path / "index.jsonl"
    rows = [{"game_id": 5, "placement": -1, "alive": 0, "final": True, "source": "eog", "final_board": []},
            {"game_id": 5, "placement": 4, "final": True, "source": "eog", "final_board": [{"id": "U4", "star": 2, "items": []}]}]
    index.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    from cloudpeak.stats import StatsDB

    db = StatsDB(tmp_path / "stats.db")
    for mid in ("5", "6"):
        db.add_match(mid, "eog", [{"puuid": "me", "placement": -1, "is_me": True, "units": []}, {"puuid": "o", "placement": -1, "units": []}])
    db.close()
    mine = {g["game_id"]: g for g in load_my_games(tmp_path / "stats.db", index)}
    assert mine["5"]["placement"] == 4 and mine["5"]["source"] == "index" and mine["5"]["units"][0]["id"] == "U4"
    assert mine["6"]["placement"] is None
    assert personal_state(list(mine.values()), None, None, SD)["games"] == 1


def test_review_snapshots_leave_out_the_start_of_game_write(tmp_path):
    blank = {"game_id": 111, "write": 1, "mtime": 900.0, "length_s": 212, "stage": None, "log_phase": None, "alive": 0, "me_slot": 0,
             "players": [player(0, -1, [], me=True, standing=-1), player(1, -1, [], standing=-1)]}
    rest = [dict(s, write=s["write"] + 1) for s in snapshots()]
    (tmp_path / "111.snapshots.jsonl").write_text("\n".join(json.dumps(s) for s in [blank] + rest), encoding="utf-8")
    snaps = load_snapshots(111, tmp_path)
    assert [s["write"] for s in snaps] == [2, 3, 4]
    assert game_rounds(snaps, SD)["players"][0]["hp"] == [90, 80, 70]
    assert lobby_at(950.0, snaps, SD) is None  # no lobby yet at 212 s


def test_a_log_only_game_without_an_end_time_but_with_writes_sorts_by_its_last_write():
    """A crash game recorded from the log alone (ended_at None) whose writes were kept, among normal games."""
    games = [{"game_id": 111, "placement": None, "ended_at": None, "length_s": None, "final": True, "source": "client-log"},
             {"game_id": 222, "placement": 3, "ended_at": 9000.0, "length_s": 600, "final": True},
             {"game_id": 333, "placement": 5, "ended_at": 500.0, "length_s": 600, "final": True}]
    snaps = {"111": snapshots(t0=1000.0), "222": snapshots(t0=8000.0), "333": snapshots(t0=0.0)}
    events = [{"ts": 99999.0, "type": "decision", "time": "x", "stage": "2-1", "hud": {"stage": "2-1", "gold": 3, "level": 3}}]
    data = build_review(events, games, {}, snaps, SD)
    assert [g["id"] for g in data["games"]] == ["unassigned", "222", "111", "333"]  # 111's last write: 1300

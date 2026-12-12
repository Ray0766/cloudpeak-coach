"""The demo shows the tool in a game: the player of the last recorded game (one that ended, usually with the
player out) is put back into a planning round, and a home without a recorded game gets a made-up one from its comp
data - in both the full view has the target's card, the other comps and the shop row, not 已出局 or the home page."""

import copy

import pytest

import cloudpeak.cli as cli
import cloudpeak.compcard as compcard
import cloudpeak.demo as demo
import cloudpeak.extstats as extstats
from cloudpeak import view
from cloudpeak.augments import AugmentPicks
from cloudpeak.config import DEFAULTS
from cloudpeak.models import Champion, SetData, Trait
from cloudpeak.plan import PlanStore

# sixteen champions U1..U16 whose cost rises with the number (1, 1, 1, 1, 2, 2, 2, 2, 3 ...), and three comps of eight
COSTS = {f"U{n}": (n - 1) // 4 + 1 for n in range(1, 17)}
COMPS = {"c_one": [8, 7, 6, 5, 4, 3, 2, 1], "c_two": [16, 15, 14, 13, 12, 11, 10, 9], "c_three": [1, 3, 5, 7, 9, 11, 13, 15]}


def setdata():
    return SetData(set_key="19", champions=[Champion(id=u, names={"zh_cn": "棋" + u[1:]}, cost=c, traits=["DA_T19"]) for u, c in COSTS.items()],
                   traits=[Trait(id="DA_T19", names={"zh_cn": "羁绊"}, breakpoints=[2, 4, 6])])


def blitz():
    return {"source": "blitz", "query": {"patch": "16.24"}, "fetched_at": 1.0, "comps": [
        {"id": cid, "name_ids": ["DA_T19", f"U{ns[0]}"], "carry_units": [f"U{ns[0]}"],
         "units": [{"id": f"U{n}", "star_level": 2, "items": [], "core": True} for n in ns],
         "stats": {"avg_placement": 4.0 + i / 10, "nb_games": 2000}} for i, (cid, ns) in enumerate(COMPS.items())]}


def dead_match():
    """A game as the demo reads it from a final file: over, in a combat phase, the local player out."""
    m, _ = demo.sample_game(setdata(), None, blitz())
    m["phase"] = "PlanningDeparture"
    m["me"].update(health=-4, alive=False)
    m["players"][0].update(health=-4, alive=False)
    return m


def test_the_player_of_a_game_that_ended_is_put_back_into_a_planning_round():
    dead = dead_match()
    before = copy.deepcopy(dead)
    assert view.phase({"match": dead}) == "out"
    alive = demo.alive_match(dead)
    assert view.phase({"match": alive}) == "planning" and alive["phase"] == "Planning"
    assert (alive["me"]["health"], alive["me"]["alive"]) == (demo.ALIVE_HP, True)
    assert [(p["health"], p["alive"]) for p in alive["players"] if p["me"]] == [(demo.ALIVE_HP, True)]
    assert alive["me"]["board"] == dead["me"]["board"] and alive["players"][1:] == dead["players"][1:]  # the boards stay
    assert dead == before and demo.alive_match(None) is None
    from cloudpeak.perceive import HudState

    logged = HudState(stage="5-3", gold=12, level=8, hp=5)
    assert demo.alive_hud(logged).hp == demo.ALIVE_HP and logged.hp == 5 and demo.alive_hud(logged).stage == "5-3"


def test_a_home_without_a_recorded_game_gets_a_made_up_planning_round_from_its_comp_data():
    match, hud = demo.sample_game(setdata(), None, blitz())
    assert view.phase({"match": match}) == "planning" and match["game_id"] == demo.DEMO_GAME_ID
    assert [p["name"] for p in match["players"]] == [f"P{n}" for n in range(1, 9)] and all(p["alive"] for p in match["players"])
    assert [p["health"] for p in match["players"]] == list(demo.SAMPLE_HP) and match["me"]["health"] == demo.ALIVE_HP
    assert sorted(p["standing"] for p in match["players"]) == list(range(1, 9)) and match["players"][0]["standing"] == 6  # by HP
    # the player's board: the six cheapest of the first comp, a pair of each that costs 1 or 2; the ledger says the same
    assert [(u["id"], u["star"]) for u in match["me"]["board"]] == [(f"U{n}", 2) for n in (4, 3, 2, 1, 8, 7)]
    assert match["ledger"]["units"]["U8"] == {"bought": 3, "star2": 1, "star3": 0, "copies": 3} and match["ledger"]["totals"]["bought"] == 18
    assert [u["id"] for u in match["players"][1]["units"]] == [f"U{n}" for n in (12, 11, 10, 9, 16, 15, 14)]  # the others: seven
    # the HUD of that round, with a shop: the two units of the comp the board lacks, one it has, two of the next comp
    assert (hud.stage, hud.level, hud.gold, hud.hp, hud.xp) == (demo.SAMPLE_STAGE, demo.SAMPLE_LEVEL, demo.SAMPLE_GOLD, demo.ALIVE_HP, [demo.SAMPLE_XP, 36])
    assert hud.shop == ["U6", "U12", "U4", "U5", "U11"]
    assert demo.sample_game(setdata(), None, None) is None  # no comp data: nothing to make one up from


def test_sample_shop_fills_short_or_overlapping_comps_with_units_available_at_the_demo_level():
    sd, data = setdata(), blitz()
    # The first six are already fielded. The only extra costs five, and the next player has the same board.
    data["comps"] = data["comps"][:1]
    data["comps"][0]["units"] = data["comps"][0]["units"][:7]
    sd.champion_by_id()["U8"].cost = 5
    match, hud = demo.sample_game(sd, None, data)
    board = {u["id"] for u in match["me"]["board"]}
    assert len(hud.shop) == len(set(hud.shop)) == 5
    assert set(hud.shop) <= board and "U8" not in hud.shop


@pytest.fixture
def states(tmp_path, monkeypatch):
    """``cli._demo_states`` on the fixture's comp data with no timeline and no frames; ``recorded``: the saved game."""
    def make(recorded, steps=()):
        monkeypatch.setattr(extstats, "load_bundle", lambda key: None)
        monkeypatch.setattr("cloudpeak.blitz.load_blitz", lambda key: blitz())
        monkeypatch.setattr(compcard, "load_blitz_raw", lambda key: None)
        for name, value in (("demo_match", recorded), ("demo_huds", []), ("demo_offer_steps", list(steps)), ("armory_frames", [])):
            monkeypatch.setattr(demo, name, lambda *a, _v=value, **k: _v)
        monkeypatch.setattr(demo, "demo_vision", lambda *a, **k: {})
        return cli._demo_states(DEFAULTS, "19", setdata(), cli.SheetsCache("19"), PlanStore(tmp_path / "plan.json", "19", save=False),
                                AugmentPicks(on_disk=False))

    return make


def test_the_demo_of_a_new_install_shows_a_planning_round_with_the_card_the_other_comps_and_the_shop(states):
    build = states(None)
    assert build.source == "sample" and [p[0] for p in build.phases] == ["planning", "carousel"]  # no selection, no armory to show
    state = build(0)
    v = state["view"]
    assert v["phase"] == "planning" and state["demo_phase"] == "备战" and state["match"]["me"]["alive"]
    assert state["target"]["found"] and state["target"]["key"] == "blitz:c_one" and state["compcard"]["units"]
    assert "blitz:c_three" in {a["key"] for a in state["target"]["alternatives"]}  # the other comp that shares units with the board
    assert [s["id"] for s in v["shop"]] == ["U6", "U12", "U4", "U5", "U11"] and [s["kind"] for s in v["shop"]].count("target") >= 2
    assert not v["errors"] and state["advice"]["hp"] == demo.ALIVE_HP
    assert build(1)["view"]["phase"] == "carousel" and build(1)["demo_phase"] == "选秀"
    assert build(2)["view"]["phase"] == "planning"  # round again


def test_the_demo_of_a_recorded_game_shows_it_with_the_player_alive_and_only_the_phases_it_has_data_for(states):
    from cloudpeak.detect import OfferTracker

    build = states(dead_match(), steps=[OfferTracker()])
    assert build.source == "recorded"
    assert [p[0] for p in build.phases] == ["planning", "carousel", "offer_open", "offer_reroll", "offer_closed"]  # a selection, no armory frame
    state = build(0)
    assert state["view"]["phase"] == "planning" and state["match"]["me"]["health"] == demo.ALIVE_HP and state["target"]["found"]
    assert state["advice"]["hp"] == demo.ALIVE_HP and state["advice"]["stage"] == "3-2"  # no logged HUD: the stand-in one
    assert all(build(i)["view"]["phase"] != "out" for i in range(len(build.phases)))
    assert [p[0] for p in cli.DEMO_PHASES] == ["planning", "carousel", "offer_open", "offer_reroll", "offer_closed", "armory"]
    assert all(seconds > 0 and label for _, label, seconds in cli.DEMO_PHASES)


def recorded_games(games_dir, finals):
    """``logs/games`` with one game per ``finals`` entry, oldest first: (its end-of-game file's players as
    (Riot ID, HP), or a broken file as bytes). The local player is "本人#1" in every index record."""
    import json

    games_dir.mkdir(parents=True)
    index = []
    for n, final in enumerate(finals, start=1):
        gid = 7000 + n
        index.append({"game_id": gid, "source": "eog", "final": True, "riot_id": "本人#1", "ended_at": 1000.0 * n, "placement": 4})
        (games_dir / f"{gid}.ledger.json").write_text(json.dumps({"units": {}, "items_seen": {}}), encoding="utf-8")
        if isinstance(final, bytes):
            (games_dir / f"{gid}.json").write_bytes(final)
            continue
        players = [{"riotIdGameName": rid.split("#")[0], "riotIdTagLine": rid.split("#")[1], "PUUID": f"puuid-{rid}", "health": hp,
                    "ffaStanding": k + 1, "boardPieces": [{"championName": "U1", "starLevel": 2, "itemNames": []}]}
                   for k, (rid, hp) in enumerate(final)]
        (games_dir / f"{gid}.json").write_text(json.dumps({"gameId": gid, "statsBlock": {"gameLengthSeconds": 1800, "players": players}},
                                                          ensure_ascii=False), encoding="utf-8")
    (games_dir / "index.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in index), encoding="utf-8")


def test_demo_never_goes_back_to_the_client_for_an_old_ledger(tmp_path, monkeypatch):
    from cloudpeak import clientlog

    games = tmp_path / "games"
    recorded_games(games, [[("本人#1", -3), ("对手#2", 40)]])
    (games / "7001.ledger.json").write_text('{"units": {}}', encoding="utf-8")
    monkeypatch.setattr(clientlog, "log_files", lambda: pytest.fail("demo opened the game client logs"))
    assert demo.demo_match(setdata(), None, games)["game_id"] == demo.DEMO_GAME_ID


def test_a_recorded_game_whose_final_file_does_not_show_the_player_is_passed_over_for_the_one_before(tmp_path):
    """A final file that was damaged or edited (no players, nobody with the Riot ID the index names, no JSON) has
    nobody to put back into a planning round: the demo shows the newest game that has the player, and with none
    a made-up one, and says why (it used to end with AttributeError, or to say 还没有录过对局)."""
    games = tmp_path / "games"
    good = [("本人#1", -3), ("对手#2", 40)]
    recorded_games(games, [good, [], [("别人#3", -3), ("对手#2", 40)], b'{"gameId": 1, "statsBlock": {"pla'])
    passed = []
    match = demo.demo_match(setdata(), None, games, passed_over=passed)
    assert passed == ["unreadable", "no local player", "no local player"]  # newest first; which games is not said
    assert match["me"]["health"] == -3 and [p["name"] for p in match["players"]] == ["P1", "P2"] and match["game_id"] == demo.DEMO_GAME_ID
    alive = demo.alive_match(match)
    assert view.phase({"match": alive}) == "planning" and alive["me"]["alive"]

    passed = []
    none = tmp_path / "none"
    recorded_games(none, [[], b"\xe6\x9c"])
    assert demo.demo_match(setdata(), None, none, passed_over=passed) is None and passed == ["unreadable", "no local player"]
    assert demo.demo_match(setdata(), None, none) is None  # passed_over is optional

    nobody = dead_match()  # a game without the local player is left as it is, in a planning phase
    nobody["me"] = None
    for p in nobody["players"]:
        p["me"] = False
    assert demo.alive_match(nobody)["phase"] == "Planning" and demo.alive_match(nobody)["players"] == nobody["players"]

    line = cli._demo_game_line
    assert line("recorded", 0).startswith("用本机真实数据（最近一局的结算文件和账本")
    assert "最近 3 局的结算文件读不出来，或在里面找不到你，用的是再早的一局" in line("recorded", 3)
    assert line("sample", 0).startswith("还没有录过对局：") and line("sample", 2).startswith("录过的 2 局，结算文件都读不出来或在里面找不到你：")
    assert "先运行 setup.bat" in line(None, 0) and "还没有录过对局" not in line(None, 1)

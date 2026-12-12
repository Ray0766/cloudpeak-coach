"""Local stats store: ingest end-of-game boards and aggregate by unit and item."""

import json
import sqlite3

import pytest

from cloudpeak.stats import StatsDB, eog_players, ingest_eog_files, open_readonly, player_hash

ME = "5d0c6a3e-7f21-4b9e-9c42-0a1b2c3d4e5f"


def board(puuid, place, hp, units):
    return {"PUUID": puuid, "ffaStanding": place, "health": hp,
            "boardPieces": [{"championName": u, "starLevel": s, "itemNames": items} for u, s, items in units]}


def eog(game_id, players):
    return {"gameId": game_id, "queueType": "RANKED_TFT", "isRanked": True,
            "statsBlock": {"gameLengthSeconds": 2000, "setCoreName": "TFTSet19", "players": players}}


def test_readonly_database_quotes_the_path_and_never_creates_or_writes(tmp_path):
    path = tmp_path / "云顶 #1 %23" / "stats.db"
    path.parent.mkdir()
    with pytest.raises(sqlite3.OperationalError):
        open_readonly(path)
    assert not path.exists()
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE marker AS SELECT 42 AS n")
    conn.close()
    conn = open_readonly(path)
    try:
        assert conn.execute("SELECT n FROM marker").fetchone() == (42,)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM marker")
    finally:
        conn.close()


def test_ingest_and_aggregate(tmp_path):
    db = StatsDB(tmp_path / "s.db")
    g1 = eog(1, [board(ME, 1, 30, [("DA_Ahri19", 2, ["IE", "JG"])]), board("o1", 8, -5, [("DA_Ahri19", 1, ["IE"])])])
    g2 = eog(2, [board(ME, 4, 0, [("DA_Ahri19", 2, ["JG"])]), board("o2", 1, 20, [("DA_Zoe19", 2, [])])])
    files = []
    for g in (g1, g2):
        f = tmp_path / f"{g['gameId']}.json"
        f.write_text(json.dumps(g), encoding="utf-8")
        files.append(f)
    alias = {"DA_Ahri19": "DA_19_Ahri"}
    assert ingest_eog_files(db, files, alias, local_puuid=ME) == 2
    assert ingest_eog_files(db, files, alias, local_puuid=ME) == 0  # idempotent
    c = db.counts()
    assert c["matches"] == 2 and c["boards"] == 4 and c["my_games"] == 2
    stats = dict(db.item_on_unit("DA_19_Ahri"))
    assert stats["IE"].games == 2 and stats["IE"].avg_place == 4.5 and stats["IE"].win == 0.5
    assert stats["JG"].games == 2 and stats["JG"].avg_place == 2.5 and stats["JG"].top4 == 1.0
    assert db.unit_overall("DA_19_Ahri").games == 3
    assert dict(db.item_on_unit("DA_19_Ahri", min_games=3)) == {}


def test_mid_game_snapshot_not_ingested_and_names_not_stored(tmp_path):
    db = StatsDB(tmp_path / "s.db")
    mid = eog(3, [board(ME, 1, 100, []), board("o1", 2, 100, [])])
    f = tmp_path / "3.json"
    f.write_text(json.dumps(mid), encoding="utf-8")
    assert ingest_eog_files(db, [f], {}, local_puuid=ME) == 0
    players = eog_players(eog(4, [dict(board(ME, 1, 1, []), riotIdGameName="secret")]), ME)
    db.add_match("4", "eog", players)
    raw = (tmp_path / "s.db").read_bytes()
    assert b"secret" not in raw and ME.encode() not in raw and player_hash(ME).encode() in raw


def _saved(tmp_path, g, name):
    f = tmp_path / name
    f.write_text(json.dumps(g), encoding="utf-8")
    return f


def _match(db, mid):
    m = db.conn.execute("SELECT length_s FROM matches WHERE match_id = ?", (mid,)).fetchone()
    places = [r[0] for r in db.conn.execute("SELECT placement FROM players WHERE match_id = ? ORDER BY placement", (mid,))]
    n = lambda t: db.conn.execute(f"SELECT COUNT(*) FROM {t} WHERE match_id = ?", (mid,)).fetchone()[0]  # noqa: E731
    return {"length_s": m[0] if m else None, "places": places, "units": n("units"), "unit_items": n("unit_items"), "picks": n("augment_picks")}


def test_a_later_record_of_a_match_replaces_the_stored_one(tmp_path):
    # earlier versions stored the start-of-game write as the match: 212 s, every placement -1, no units
    db = StatsDB(tmp_path / "s.db")
    db.add_match("7", "eog", [{"puuid": p, "placement": -1, "is_me": p == ME, "units": []} for p in (ME, "o1", "o2")],
                 set_key="19", length_s=212)
    db.add_augment_pick("7", ME, "AUG", "2-1")
    first = eog(7, [board(ME, 4, -8, [("DA_Ahri19", 2, ["IE"])]), board("o1", 1, 33, [("DA_Zoe19", 1, [])]), board("o2", 2, 10, [])])
    first["statsBlock"]["gameLengthSeconds"] = 2228
    f = _saved(tmp_path, first, "7.json")
    assert ingest_eog_files(db, [f], {}, local_puuid=ME) == 1
    assert _match(db, "7") == {"length_s": 2228, "places": [1, 2, 4], "units": 2, "unit_items": 1, "picks": 1}  # the pick stays
    assert dict(db.item_on_unit("DA_Ahri19"))["IE"].avg_place == 4
    assert ingest_eog_files(db, [f], {}, local_puuid=ME) == 0  # the same record again: nothing to do
    # a later write of the game (the last two fought it out) replaces it; an earlier one never does
    later = json.loads(json.dumps(first))
    later["statsBlock"]["gameLengthSeconds"] = 2300
    later["statsBlock"]["players"][1]["ffaStanding"], later["statsBlock"]["players"][2]["ffaStanding"] = 2, 1
    later["statsBlock"]["players"][1]["health"] = -2
    assert ingest_eog_files(db, [_saved(tmp_path, later, "later.json")], {}, local_puuid=ME) == 1
    assert ingest_eog_files(db, [f], {}, local_puuid=ME) == 0
    assert _match(db, "7") == {"length_s": 2300, "places": [1, 2, 4], "units": 2, "unit_items": 1, "picks": 1}
    assert db.conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 1


def test_stored_only_ingest_reports_what_it_replaced(tmp_path):
    db = StatsDB(tmp_path / "s.db")
    db.add_match("8", "eog", [{"puuid": ME, "placement": -1, "is_me": True, "units": []}], length_s=107)
    start = eog(9, [board(ME, -1, -1, []), board("o1", -1, -1, [])])  # a start-of-game write is never stored
    done = eog(8, [board(ME, 3, -4, [("DA_Zoe19", 1, [])]), board("o1", 1, 20, [])])
    other = eog(10, [board(ME, 5, -1, []), board("o1", 1, 20, [])])
    files = [_saved(tmp_path, g, f"{g['gameId']}.json") for g in (start, done, other)]
    changes = []
    assert ingest_eog_files(db, files, {}, local_puuid=ME, stored_only=True, changes=changes) == 1
    assert changes == [{"match_id": "8", "action": "replaced", "length_s": 2000, "was_length_s": 107}]
    assert not db.has_match("9") and not db.has_match("10")  # stored_only: a match the store lacks is left out
    assert ingest_eog_files(db, files, {}, local_puuid=ME) == 1 and db.has_match("10") and not db.has_match("9")


def test_aggregates_and_counts_leave_out_boards_without_a_placement(tmp_path):
    db = StatsDB(tmp_path / "s.db")
    unit = [{"id": "U", "star": 1, "items": ["IE"]}]
    db.add_match("1", "eog", [{"puuid": ME, "placement": 2, "is_me": True, "units": unit}])
    db.add_match("2", "eog", [{"puuid": ME, "placement": -1, "is_me": True, "units": unit}, {"puuid": "o", "placement": -1, "units": []}])
    for mid in ("1", "2"):
        db.add_augment_pick(mid, ME, "AUG")
    ie = dict(db.item_on_unit("U"))["IE"]
    assert (ie.games, ie.avg_place) == (1, 2) and db.unit_overall("U").games == 1 and db.augment_stats("AUG").games == 1
    c = db.counts()
    assert (c["matches"], c["boards"], c["my_games"]) == (1, 1, 1)


def test_a_process_that_only_reads_the_home_does_not_give_it_a_salt_file(monkeypatch):
    """The demo and the UI fit check hash the players of a saved game like everything else, and the first hash in
    a home without data/.stats_salt created it (a copy of the data, a home whose salt was removed)."""
    import hashlib

    import cloudpeak.stats as stats

    assert not stats.SALT_PATH.exists()  # the suite's own salt path (conftest), nothing there yet
    stats.salt_for_reading()
    a = player_hash("x")
    assert a == player_hash("x") and a != player_hash("y") and len(a) == 20 and not stats.SALT_PATH.exists()
    # a home that has its salt uses it as ever
    monkeypatch.setattr(stats, "_salt_cache", None)
    stats.SALT_PATH.write_text("s" * 32, encoding="utf-8")
    stats.salt_for_reading()
    assert player_hash("x") == hashlib.sha256(("s" * 32 + "x").encode("utf-8")).hexdigest()[:20]
    # and without the call the first hash still creates it (live, the recorder)
    stats.SALT_PATH.unlink()
    monkeypatch.setattr(stats, "_salt_cache", None)
    player_hash("x")
    assert len(stats.SALT_PATH.read_text(encoding="utf-8")) == 32


def test_ext_stats_round_trip(tmp_path):
    db = StatsDB(tmp_path / "s.db")
    db.put_ext([{"source": "x", "set_key": "19", "kind": "unit_item", "key1": "U", "key2": "I", "games": 900, "avg_place": 3.9, "top4": 0.6, "win": 0.2}])
    assert db.ext("unit_item", "U", "I", "19")[0]["games"] == 900


def test_item_copies_count_once_and_ext_slices_are_replaced(tmp_path):
    db = StatsDB(tmp_path / "s.db")
    g = eog(5, [board(ME, 1, 30, [("DA_Neeko19", 2, ["Spear", "Spear"])]), board("o1", 8, 0, [])])
    f = tmp_path / "5.json"
    f.write_text(json.dumps(g), encoding="utf-8")
    ingest_eog_files(db, [f], {}, local_puuid=ME)
    assert dict(db.item_on_unit("DA_Neeko19"))["Spear"].games == 1  # one board, not two copies
    row = {"source": "m", "set_key": "19", "kind": "unit_item", "key1": "U", "games": 900, "avg_place": 4.0, "top4": 0.5, "win": 0.1}
    db.put_ext([dict(row, key2="OLD")], replace=("m", "19", "unit_item", "U"))
    db.put_ext([dict(row, key2="NEW")], replace=("m", "19", "unit_item", "U"))
    db.put_ext([dict(row, source="pbe", key2="PBE")])
    assert [r["key2"] for r in db.ext_ranked("unit_item", "U", "19", source="m")] == ["NEW"]


def test_item_gains_rank_against_the_units_own_baseline(tmp_path):
    db = StatsDB(tmp_path / "s.db")
    row = lambda kind, k1, k2, games, avg: {"source": "m", "set_key": "19", "kind": kind, "key1": k1, "key2": k2,  # noqa: E731
                                           "games": games, "avg_place": avg, "top4": 0.5, "win": 0.1}
    db.put_ext([row("unit", "U", "", 10000, 4.8), row("unit", "U", "", 50, 2.0) | {"source": "other"}])
    db.put_ext([row("unit_item", "U", "DA_ThiefsGloves", 2000, 4.5), row("unit_item", "U", "IE", 1500, 4.6),
                row("unit_item", "U", "BT", 40, 2.0), row("unit_item", "U", "EM", 500, 3.8)])
    kinds = {"DA_ThiefsGloves": "completed", "IE": "completed", "BT": "completed", "EM": "emblem"}
    res = db.item_gains("U", "19", kinds=kinds)
    assert res["source"] == "m" and res["baseline"] == {"games": 10000, "avg_place": 4.8}  # the bigger source
    order = [(r["item"], r["group"], r["ranked"]) for r in res["items"]]
    # raw order would be BT (40 games), EM, Thief's Gloves, IE; the list starts with IE
    assert order == [("IE", "normal", True), ("BT", "normal", False), ("DA_ThiefsGloves", "special", True), ("EM", "emblem", True)]
    assert db.item_gains("nobody")["baseline"] is None


def _places(n1, rest):
    return [n1] + [rest] * 7


def test_unit_item_table_and_loading_it_from_the_raw_cache(tmp_path):
    from cloudpeak.extstats import load_bundle, load_unit_items, unit_item_table

    units = {"tft_set": "TFTSet19", "updated": 5, "results": [{"unit": "U", "places": _places(10, 10)}]}
    items = {"tft_set": "TFTSet19", "results": [{"itemName": "IE", "places": _places(5, 1)}]}
    ui = {"tft_set": "TFTSet19", "items": [{"itemName": "IE-1", "places": _places(30, 10)}, {"itemName": "IE-2", "places": _places(1, 1)}],
          "builds": [{"buildNames": "IE|BT|GB", "places": _places(20, 10)}, {"buildNames": "WM|IE|GB", "places": _places(30, 10)},
                     {"buildNames": "IE|BT", "places": _places(50, 50)}]}
    old = {"tft_set": "TFTSet18", "items": [{"itemName": "X-1", "places": _places(1, 1)}]}
    t = unit_item_table(units, items, {"U": ui, "V": old}, "19", "metatft-pbe")
    assert t["units"]["U"] == {"games": 80, "avg_place": 4.5, "top4": 0.5, "win": 0.125} and t["updated"] == 5
    # "-2" rows and other sets skipped; the rates kept (a comp's 光明装 picks show them: pages.radiant_picks)
    assert t["unit_items"] == {"U": {"IE": {"games": 100, "avg_place": 3.8, "top4": 0.6, "win": 0.3}}}
    # the unit's three-item builds (tanks.py builds a comp's main tank by them): the totals of all of them (a two-item
    # board is not one), the ones of BUILD_KEEP_GAMES+ boards kept, their item ids sorted
    assert t["unit_builds"] == {"U": {"games": 190, "avg_place": round((90 * round(370 / 90, 4) + 380) / 190, 4),
                                      "builds": {"GB|IE|WM": {"games": 100, "avg_place": 3.8, "top4": 0.6, "win": 0.3}}}}
    assert unit_item_table({"results": []}, items, {}, "19", "m") is None

    for name, doc in (("units-pbe", units), ("items-pbe", items), ("unit-items-pbe-U", ui)):
        (tmp_path / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
    assert load_unit_items("19", tmp_path, "pbe")["unit_items"]["U"]["IE"]["games"] == 100
    (tmp_path / "bundle-19.json").write_text(json.dumps({"source": "metatft-pbe", "comps": []}), encoding="utf-8")
    assert load_bundle("19", tmp_path)["unit_items"]["source"] == "metatft-pbe"  # an old bundle gets the table
    (tmp_path / "bundle-19.json").write_text(json.dumps({"source": "metatft-pbe", "comps": [], "unit_items": None}), encoding="utf-8")
    assert load_bundle("19", tmp_path)["unit_items"] is None  # a bundle that has the key is taken as written
    # one written before the rows kept the rates: read again from the same sync's raw documents (the units document's
    # ``updated`` the same), else as written
    old_rows = {"source": "metatft-pbe", "set_key": "19", "updated": 5, "units": {"U": {"games": 80, "avg_place": 4.5}}, "items": {},
                "unit_items": {"U": {"IE": {"games": 100, "avg_place": 3.8}}}}
    (tmp_path / "bundle-19.json").write_text(json.dumps({"source": "metatft-pbe", "comps": [], "unit_items": old_rows}), encoding="utf-8")
    assert load_bundle("19", tmp_path)["unit_items"]["unit_items"]["U"]["IE"] == {"games": 100, "avg_place": 3.8, "top4": 0.6, "win": 0.3}
    assert load_bundle("19", tmp_path)["unit_items"]["unit_builds"]["U"]["games"] == 190  # and the builds
    (tmp_path / "bundle-19.json").write_text(json.dumps({"source": "metatft-pbe", "comps": [], "unit_items": dict(old_rows, updated=4)}),
                                             encoding="utf-8")
    assert load_bundle("19", tmp_path)["unit_items"]["unit_items"]["U"]["IE"] == {"games": 100, "avg_place": 3.8}  # another sync's


def test_sync_writes_the_unit_item_table_into_the_bundle(tmp_path):
    from cloudpeak.extstats import Fetcher, load_bundle, sync_metatft
    from cloudpeak.models import Champion, Item, SetData

    sd = SetData(set_key="19", channel="pbe", champions=[Champion(id="U")], items=[Item(id="IE", kind="completed")])
    comps = {"tft_set": "TFTSet19", "results": {"data": {"cluster_details": {"1": {
        "Cluster": "1", "units_string": "U", "overall": {"count": 100, "avg": 4.0}, "builds": []}}}}}
    docs = {"/tft-comps-api/comps_data": comps,
            "/tft-stat-api/units": {"tft_set": "TFTSet19", "results": [{"unit": "U", "places": _places(10, 10)}]},
            "/tft-stat-api/items": {"tft_set": "TFTSet19", "results": [{"itemName": "IE", "places": _places(5, 1)}]},
            "/tft-stat-api/unit_detail_items": {"tft_set": "TFTSet19", "items": [{"itemName": "IE-1", "places": _places(30, 10)}]}}
    get = lambda path: next((v for k, v in docs.items() if path.startswith(k)), {})  # noqa: E731
    db = StatsDB(tmp_path / "s.db")
    res = sync_metatft(sd, db, Fetcher(tmp_path / "ext", get=get, pause_s=0), log=lambda m: None)
    assert res["bundle"]["unit_items"]["unit_items"]["U"]["IE"]["games"] == 100
    assert load_bundle("19", tmp_path / "ext")["unit_items"]["units"]["U"]["games"] == 80
    assert db.item_gains("U", "19", kinds={"IE": "completed"})["items"][0]["gain"] == round(3.8 - 4.5, 3)

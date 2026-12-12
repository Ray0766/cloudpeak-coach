"""数据包 (cloudpeak.datapack): what goes into one, that none of the player's own does, and what an import takes."""

from __future__ import annotations

import json
import os
import sqlite3
import zipfile
from pathlib import Path

import pytest

from cloudpeak import datapack as dp
from cloudpeak.stats import StatsDB

OLD = 1_700_000_000.0  # a fetch's time, kept through export and import


def _write(root: Path, name: str, data: bytes | str = b"{}", mtime: float = OLD) -> Path:
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    os.utime(p, (mtime, mtime))
    return p


def _row(source="metatft", set_key="19", kind="unit_item", key1="DA_Ahri19", key2="DA_Item", games=100):
    return (source, set_key, kind, key1, key2, games, 4.1, 0.55, 0.12, OLD)


def _data(root: Path) -> Path:
    """A data folder as the app leaves it: the set's fetched data, the other channel's, and the player's own."""
    _write(root, "sets/19/setdata.json", json.dumps({"set_key": "19", "patch": "19.1"}))
    _write(root, "sets/18/setdata.json", json.dumps({"set_key": "18"}))
    _write(root, "ext/academy/19/augments.yaml", "a: 1\n")
    _write(root, "ext/academy/19/comps.yaml", "c: 1\n")
    _write(root, "ext/academy/19/backup/20261201-000000/comps.yaml", "old\n")
    _write(root, "ext/academy/state-19.json")
    for name in ("comps-1100", "units-1100", "items-1100", "augment-tiers-1100", "comp-augment-tiers-1100", "unit-items-1100-DA_Ahri19",
                 "bundle-19", "comps-pbe", "unit-items-pbe-DA_Ahri19"):
        _write(root, f"ext/metatft/{name}.json")
    _write(root, "ext/metatft/comps-1100.json.x1y2.tmp")
    _write(root, "ext/blitz/bundle-19.json")
    _write(root, "ext/blitz/raw-19.json")
    _write(root, "ext/opgg/collab-19.json")
    _write(root, "ext/opgg/collab-18.json")
    _write(root, "ext/icons/index.json")
    _write(root, "ext/icons/items/DA_Item.png", b"\x89PNG")
    _write(root, "ext/icons/champions/DA_Ahri19.png", b"\x89PNG")
    # the player's own
    _write(root, ".stats_salt", "secret")
    _write(root, "local_identity.json", '{"me": "x"}')
    _write(root, "plan.json")
    _write(root, "ui.json")
    _write(root, "layouts.json", '{"format": 1, "sets": {"19": {"blitz:c1": {"spots": {"DA_Ahri19": [3, 0]}}}}}')
    _write(root, "view-profile/Default/Cookies", b"c")
    db = StatsDB(root / "stats.db")
    db.conn.execute("insert into matches (match_id, source) values ('m1', 'eog')")
    db.conn.execute("insert into players (match_id, player, placement, is_me) values ('m1', 'hash', 3, 1)")
    db.conn.executemany("insert into ext_stats values (?,?,?,?,?,?,?,?,?,?)",
                        [_row(), _row(kind="unit", key2=""), _row(source="metatft-pbe"), _row(set_key="18")])
    db.conn.commit()
    db.close()
    return root


def test_a_pack_holds_the_sets_fetched_data_for_the_channel_and_none_of_the_players_own(tmp_path):
    data = _data(tmp_path / "a")
    res = dp.export_pack(tmp_path / "out" / "p.zip", "19", "latest", data)
    with zipfile.ZipFile(res["path"]) as z:
        names = set(z.namelist())
        manifest = json.loads(z.read(dp.MANIFEST))
        rows = json.loads(z.read(dp.ROWS))
    assert names == {
        "sets/19/setdata.json", "ext/academy/19/augments.yaml", "ext/academy/19/comps.yaml", "ext/academy/state-19.json",
        "ext/metatft/comps-1100.json", "ext/metatft/units-1100.json", "ext/metatft/items-1100.json", "ext/metatft/augment-tiers-1100.json",
        "ext/metatft/comp-augment-tiers-1100.json", "ext/metatft/unit-items-1100-DA_Ahri19.json", "ext/metatft/bundle-19.json",
        "ext/blitz/bundle-19.json", "ext/blitz/raw-19.json", "ext/opgg/collab-19.json", "ext/icons/index.json", "ext/icons/items/DA_Item.png",
        "ext/icons/champions/DA_Ahri19.png", dp.MANIFEST, dp.ROWS}
    assert sorted(map(tuple, rows)) == sorted([_row(), _row(kind="unit", key2="")])  # this set and channel only, no games
    assert manifest["set"] == "19" and manifest["channel"] == "latest" and manifest["format"] == dp.FORMAT and manifest["rows"] == 2
    assert manifest["files"]["ext/metatft/comps-1100.json"] == OLD
    assert res["files"] == 17 and res["rows"] == 2
    assert not list((tmp_path / "out").glob("*.tmp"))
    with pytest.raises(dp.PackError, match="还没有第 20 赛季的数据"):
        dp.export_pack(tmp_path / "out" / "q.zip", "20", "latest", data)


def test_an_import_puts_the_data_in_keeps_each_files_time_and_replaces_only_the_sets_statistics(tmp_path):
    pack = Path(dp.export_pack(tmp_path / "p.zip", "19", "latest", _data(tmp_path / "a"))["path"])
    friend = tmp_path / "b"
    db = StatsDB(friend / "stats.db")  # the friend's own game, and an old row of the set
    db.conn.execute("insert into matches (match_id, source) values ('theirs', 'eog')")
    db.conn.execute("insert into ext_stats values (?,?,?,?,?,?,?,?,?,?)", _row(key1="DA_Gone19"))
    db.conn.execute("insert into ext_stats values (?,?,?,?,?,?,?,?,?,?)", _row(source="metatft-pbe", key1="DA_Pbe19"))
    db.conn.commit()
    db.close()
    res = dp.import_pack(pack, "19", "latest", friend)
    assert res["files"] == 17 and res["rows"] == 2 and res["version"]
    assert json.loads((friend / "sets/19/setdata.json").read_text(encoding="utf-8"))["set_key"] == "19"
    assert (friend / "ext/icons/items/DA_Item.png").read_bytes() == b"\x89PNG"
    assert abs((friend / "ext/metatft/comps-1100.json").stat().st_mtime - OLD) < 1  # as old as the fetch: refreshed when due
    assert not (friend / ".stats_salt").exists() and not (friend / "local_identity.json").exists()
    con = sqlite3.connect(friend / "stats.db")
    assert con.execute("select match_id from matches").fetchall() == [("theirs",)]
    assert sorted(con.execute("select source, key1, kind from ext_stats")) == [
        ("metatft", "DA_Ahri19", "unit"), ("metatft", "DA_Ahri19", "unit_item"), ("metatft-pbe", "DA_Pbe19", "unit_item")]
    con.close()
    assert not list(friend.rglob("*.tmp"))


def _pack_with(tmp_path: Path, extra: dict[str, bytes] | None = None, manifest: dict | None = None, rows=None, drop=()) -> Path:
    path = tmp_path / "bad.zip"
    m = {"format": dp.FORMAT, "app": "cloudpeak-coach", "version": "0.1.0", "set": "19", "channel": "latest", "made_at": OLD, "files": {}}
    m.update(manifest or {})
    files = {"sets/19/setdata.json": json.dumps({"set_key": "19"}).encode(), dp.ROWS: json.dumps(rows if rows is not None else []).encode(),
             dp.MANIFEST: json.dumps(m).encode(), **(extra or {})}
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            if name not in drop:
                z.writestr(name, data)
    return path


@pytest.mark.parametrize("kw, says", [
    ({"extra": {"../../evil.json": b"{}"}}, "不该有的文件"),
    ({"extra": {"stats.db": b"x"}}, "不该有的文件"),
    ({"extra": {".stats_salt": b"x"}}, "不该有的文件"),
    ({"extra": {"ext/metatft/comps-pbe.json": b"{}"}}, "不该有的文件"),
    ({"extra": {"ext/icons/items/x.exe": b"MZ"}}, "不该有的文件"),
    ({"manifest": {"set": "20"}}, "第 20 赛季"),
    ({"manifest": {"channel": "pbe"}}, "通道"),
    ({"manifest": {"format": 99}}, "第 99 版"),
    ({"manifest": {"app": "other"}}, "不是云巅教练的数据包"),
    ({"drop": (dp.MANIFEST,)}, "cloudpeak-pack.json"),
    ({"drop": ("sets/19/setdata.json",)}, "没有第 19 赛季的静态数据"),
    ({"rows": [["metatft", "19", "unit"]]}, "统计行格式不对"),
    ({"rows": [list(_row(source="metatft-pbe"))]}, "统计行格式不对"),
    ({"rows": [list(_row())[:5] + ["1; drop table matches", 1, 1, 1, 1]]}, "统计行格式不对"),
])
def test_an_import_takes_nothing_from_a_pack_that_is_not_exactly_one(tmp_path, kw, says):
    friend = tmp_path / "b"
    with pytest.raises(dp.PackError, match=says):
        dp.import_pack(_pack_with(tmp_path, **kw), "19", "latest", friend)
    assert not friend.exists()  # nothing written


def test_a_file_that_is_not_a_pack_is_said_so(tmp_path):
    junk = _write(tmp_path, "x.zip", b"not a zip")
    with pytest.raises(dp.PackError, match="打不开这个文件"):
        dp.check_pack(junk, "19", "latest")
    with pytest.raises(dp.PackError, match="找不到文件"):
        dp.check_pack(tmp_path / "none.zip", "19", "latest")


def test_the_names_a_pack_may_hold():
    ok = ["sets/19/setdata.json", "ext/metatft/unit-items-1100-DA_Ahri19.json", "ext/icons/hud/gold.png", "ext/blitz/raw-19.json",
          "ext/opgg/collab-19.json", "ext/datatft/rank-19.json"]
    assert not dp.allowed("ext/datatft/rank-19.json", "19", "pbe")
    no = ["ext/datatft/rank-18.json", "ext/datatft/unrelated.json", "sets/18/setdata.json", "ext/opgg/collab-18.json", "ext/opgg/other-19.json", "ext/opgg/collab-19.json.tmp", "ext/metatft/unit-items-pbe-DA_Ahri19.json", "ext/icons/../../x.png", "ext/icons/items/../a.png",
          "ext\\icons\\items\\a.png", "/sets/19/setdata.json", "ext/academy/19/backup/1/comps.yaml", "logs/app.log", "plan.json",
          "layouts.json"]
    assert all(dp.allowed(n, "19", "latest") for n in ok)
    assert not any(dp.allowed(n, "19", "latest") for n in no)
    assert dp.allowed("ext/metatft/comps-pbe.json", "19", "pbe") and not dp.allowed("ext/metatft/comps-1100.json", "19", "pbe")
    assert dp.file_name("19", OLD).startswith("云巅教练数据包-第19赛季-") and dp.file_name("19", OLD).endswith(".zip")

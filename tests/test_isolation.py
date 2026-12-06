"""Where the tool keeps its data: the home folder (config.HOME), the checkout unless CLOUDPEAK_HOME is set;
the suite's own home is a temp folder, and a write under the checkout's data/ or logs/ is refused (tests/conftest.py)."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PATHS = ("import json, cloudpeak.config as c, cloudpeak.stats as s, cloudpeak.games as g, cloudpeak.extstats as e;"
         "print(json.dumps([str(p) for p in (c.HOME, c.DATA_DIR, c.LOGS_DIR, c.CONFIG_PATH, s.DB_PATH, g.GAMES_DIR, e.CACHE_DIR)]))")


def _paths(env_home):
    env = {k: v for k, v in os.environ.items() if k != "CLOUDPEAK_HOME"}
    env.update(PYTHONPATH=str(REPO), PYTHONUTF8="1")
    if env_home is not None:
        env["CLOUDPEAK_HOME"] = str(env_home)
    out = subprocess.run([sys.executable, "-c", PATHS], env=env, capture_output=True, encoding="utf-8", timeout=60, check=True).stdout
    return [Path(p) for p in json.loads(out.strip().splitlines()[-1])]


def test_data_logs_and_config_live_in_the_checkout_unless_the_home_variable_names_a_folder(tmp_path):
    home, data, logs, cfg, db, games, cache = _paths(None)
    assert home == REPO and data == REPO / "data" and logs == REPO / "logs" and cfg == REPO / "config.yaml"
    assert db == REPO / "data" / "stats.db" and games == REPO / "logs" / "games" and cache == REPO / "data" / "ext" / "metatft"
    home, data, logs, cfg, db, games, cache = _paths(tmp_path / "elsewhere")
    there = (tmp_path / "elsewhere").resolve()
    assert home == there and data == there / "data" and logs == there / "logs" and cfg == there / "config.yaml"
    assert db == there / "data" / "stats.db" and games == there / "logs" / "games" and cache == there / "data" / "ext" / "metatft"
    assert not there.exists()  # naming a home creates nothing
    assert _paths("")[0] == REPO  # an empty value is no value


def test_the_suites_home_is_a_temp_folder_outside_the_checkout():
    import cloudpeak.blitz as blitz
    import cloudpeak.config as config
    import cloudpeak.extstats as extstats
    import cloudpeak.importers as importers
    import cloudpeak.review as review
    import cloudpeak.stripwin as stripwin
    import cloudpeak.vision as vision

    home = Path(os.environ["CLOUDPEAK_HOME"]).resolve()
    assert config.HOME == home and config.ROOT == REPO
    assert REPO not in home.parents and home != REPO
    derived = [config.DATA_DIR, config.LOGS_DIR, config.CONFIG_PATH, config.sheets_dir("19"), config.set_dir("19"), config.plan_path(),
               extstats.CACHE_DIR, blitz.CACHE_DIR, importers.STATE_DIR, vision.ICON_DIR, review.TIMELINE_DIR, review.MARKS_PATH,
               stripwin.PROFILE_DIR]
    assert all(home in Path(p).parents for p in derived), derived


def _listing(*dirs):
    return {str(d): (sorted(p.name for p in d.iterdir()) if d.is_dir() else None) for d in dirs}


@pytest.mark.write_guard
def test_a_write_under_the_checkouts_data_or_logs_is_refused_before_it_happens(tmp_path):
    data, logs = REPO / "data", REPO / "logs"
    before = _listing(data, logs, data / "sheets" / "19")
    src = tmp_path / "src.json"
    src.write_text("{}", encoding="utf-8")
    tries = [
        lambda: open(data / "guard-probe.json", "w"),
        lambda: open(logs / "games" / "index.jsonl", "a"),
        lambda: os.open(str(data / "guard-probe.bin"), os.O_WRONLY | os.O_CREAT),
        lambda: (logs / "guard-probe").mkdir(parents=True),
        lambda: os.replace(src, data / "guard-probe.json"),
        lambda: shutil.copyfile(src, data / "guard-probe.json"),
        lambda: sqlite3.connect(data / "stats.db"),
        lambda: (data / "sheets" / "19" / "comps.yaml").unlink(),
        lambda: (REPO / "config.yaml").write_text("x: 1", encoding="utf-8"),
    ]
    for attempt in tries:
        with pytest.raises(RuntimeError, match="must not write the checkout's data"):
            attempt()
    assert src.exists() and before == _listing(data, logs, data / "sheets" / "19")
    # reading stays possible, and so does writing anywhere else
    notes = data / "sheets" / "19" / "comps.yaml"  # the player's own notes, when this checkout has any
    if notes.exists():
        with open(notes, encoding="utf-8") as fh:
            assert fh.read(1)
    (tmp_path / "data").mkdir()
    sqlite3.connect(tmp_path / "data" / "stats.db").close()


def test_a_store_built_without_a_path_lands_in_the_suites_home():
    """What a default-constructed store touches is under the suite's home, never the checkout."""
    from cloudpeak.live import Timeline
    from cloudpeak.stats import StatsDB

    home = Path(os.environ["CLOUDPEAK_HOME"]).resolve()
    db = StatsDB()
    try:
        assert home in Path(db.path).resolve().parents
    finally:
        db.close()
    timeline = Timeline(enabled=True)
    timeline.write("status", message="ok")
    assert home in timeline.path.resolve().parents and timeline.path.exists() and not timeline.failing

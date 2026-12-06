"""`python -m cloudpeak demo --dump` on the real local data: on the checkout as it is (its recorded games), and on a
home that has the same data but no recorded game (a new install after setup.bat). In both the demo starts in a
planning round of a game the player is in, with the target's card and the other comps, and reads its home without
writing to it. The made-up game always has a shop row; a recorded one has it when the timeline has a reading of a
shop (the demo shows a block it has no reading for as missing, as live does), so what this checkout recorded decides
what is asked, not whether the test passes. Runs only where the real local data is present (data/sets, data/ext;
logs/games for the first)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

from test_fit import home_files  # noqa: E402

DATA = any((ROOT / "data" / "sets").glob("*")) and any((ROOT / "data" / "ext").glob("*/bundle-*.json"))
GAMES = any((ROOT / "logs" / "games").glob("*.json"))


def dump(tmp_path: Path, home: Path | None) -> dict:
    """The demo's states with ``home`` as its home (None: the checkout itself), from a process of its own."""
    temp = tmp_path / "temp"
    temp.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "CLOUDPEAK_HOME"}
    env.update(PYTHONPATH=str(ROOT), PYTHONUTF8="1", TEMP=str(temp), TMP=str(temp), **({"CLOUDPEAK_HOME": str(home)} if home else {}))
    out = tmp_path / "states.json"
    proc = subprocess.run([sys.executable, "-m", "cloudpeak", "demo", "--dump", str(out)], capture_output=True, encoding="utf-8",
                          errors="replace", timeout=300, env=env, cwd=str(ROOT))
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]
    assert list(temp.iterdir()) == []  # nothing left in the temp folder either
    return json.loads(out.read_text(encoding="utf-8"))


def in_a_planning_round(state: dict, shop: bool = True) -> None:
    v, me = state["view"], state["match"]["me"]
    assert v["phase"] == "planning" and state["demo_phase"] == "备战" and not v["errors"]
    assert me["alive"] and me["health"] > 0 and me["board"]
    assert state["target"]["found"] and state["compcard"]["units"] and state["target"]["alternatives"]  # the card, the other comps
    if shop:
        assert len(v["shop"]) == 5 and any(s.get("name") for s in v["shop"])  # the shop row
    else:
        assert v["shop"] == []  # no reading of a shop: no shop row, as live shows it
    assert all(not p["name"] or p["name"] in {f"P{n}" for n in range(1, 9)} for p in state["match"]["players"])


def shop_read() -> bool:
    """Whether a HUD reading the demo takes its planning round from (the timeline's newest decision points) has a shop."""
    from cloudpeak import demo

    return any(any(h.shop or []) for h in demo.demo_huds(ROOT / "logs" / "timeline"))  # read by path: the checkout's


@pytest.mark.skipif(not (DATA and GAMES), reason="needs the real local data (data/sets, data/ext) and recorded games (logs/games)")
def test_the_demo_on_the_recorded_games_starts_in_a_planning_round_with_the_player_alive(tmp_path):
    before = home_files()
    states = dump(tmp_path, None)
    assert list(states)[:2] == ["planning", "carousel"] and "out" not in {s["view"]["phase"] for s in states.values()}
    in_a_planning_round(states["planning"], shop=shop_read())
    assert states["carousel"]["view"]["phase"] == "carousel"
    after = home_files()
    assert after == before, sorted(set(after.items()) ^ set(before.items()))[:10]  # the checkout's data is only read


@pytest.mark.skipif(not DATA, reason="needs the real local data (data/sets, data/ext)")
def test_the_demo_of_a_home_without_a_recorded_game_shows_a_made_up_planning_round(tmp_path):
    home = tmp_path / "home"
    for part in ("sets", "sheets", "ext/blitz", "ext/metatft", "ext/academy"):  # what setup.bat fetches, without the icons
        if (ROOT / "data" / part).is_dir():
            shutil.copytree(ROOT / "data" / part, home / "data" / part)
    before = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in home.rglob("*")}
    states = dump(tmp_path, home)
    assert list(states) == ["planning", "carousel"]  # no selection in a timeline, no frame of an armory
    in_a_planning_round(states["planning"])
    shop = states["planning"]["view"]["shop"]
    assert len(states["planning"]["match"]["players"]) == 8 and all(s.get("name") for s in shop) and any(s["kind"] == "target" for s in shop)
    assert {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in home.rglob("*")} == before  # no logs/, no plan, no salt

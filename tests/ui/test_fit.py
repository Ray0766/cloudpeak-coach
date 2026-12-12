"""The fit check (tests/ui/fit_check.py) on a few sizes: the second screen (one screen, folds), a laptop, a phone and
an ultrawide screen's maximised browser (it scrolls), with the stress states (long names, 10 units, long augment
cards, 8 long player names) and the home page (out of a game, with pins); the content pages (pages.js) on a phone,
with a comp opened on each tab and a unit opened. Runs only where Microsoft Edge, Node.js and the real local data
(data/sets, logs/games, as the demo) are present."""

import json
import os
import re
import socket
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import fit_check  # noqa: E402
from fit_check import EDGE, NODE, find  # noqa: E402

HAVE = find(EDGE, "msedge") and find(NODE, "node") and any((ROOT / "data" / "sets").glob("*")) and any((ROOT / "logs" / "games").glob("*.json"))


def real_env(temp: Path) -> dict[str, str]:
    """The fit check's environment: the checkout itself as its home (the real local data), not the suite's temp
    home, and ``temp`` as its temp folder, so that what a run leaves behind can be counted (it must be nothing)."""
    temp.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "CLOUDPEAK_HOME"}
    return dict(env, PYTHONPATH=str(ROOT), PYTHONUTF8="1", TEMP=str(temp), TMP=str(temp))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fit_report(proc: subprocess.CompletedProcess, folder: Path) -> list[dict]:
    """Exit 1 means either a completed layout check with issues or an exception in the runner.
    Show the runner's actual error when it never produced a report."""
    report = folder / "report.json"
    assert proc.returncode in (0, 1) and report.is_file(), (proc.returncode, proc.stdout[-2000:], proc.stderr[-4000:])
    return json.loads(report.read_text(encoding="utf-8"))


def home_files() -> dict[str, tuple[int, int]]:
    """{path: (size, time written)} of every file in the checkout's data/ and logs/, and its config.yaml: the fit
    check runs in another process, where the suite's write guard does not see it, and must leave them as they
    were (it used to create data/.stats_salt in a checkout that had none)."""
    paths = [p for top in ("data", "logs") for p in (ROOT / top).rglob("*") if p.is_file()] + [p for p in [ROOT / "config.yaml"] if p.exists()]
    return {str(p.relative_to(ROOT)): (p.stat().st_size, p.stat().st_mtime_ns) for p in paths}


@pytest.mark.skipif(not HAVE, reason="needs Microsoft Edge, Node.js and the real local data (data/sets, logs/games)")
def test_the_full_view_fits_the_second_screen_a_laptop_a_phone_and_an_ultrawide_screen(tmp_path):
    env = real_env(tmp_path / "temp")
    before = home_files()
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path), "--sizes", "2560x1360,1366x768,390x844,2560x945",
                           "--states", "stress,stress_offer,nogame_pins", "--pages", "full", "--port", str(free_port())],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=600, env=env, cwd=str(ROOT))
    results = fit_report(proc, tmp_path)
    assert len(results) == 12
    assert all("mode-nogame" in r["report"]["mode"] for r in results if r["state"] == "nogame_pins")
    # an ultrawide screen's maximised browser (2560 x 945): the second screen's columns do not fit its height, so the
    # page scrolls (one screen there cut 17 of its 18 game pages and left the card's 转型 line under the window)
    wide = [r for r in results if r["size"] == "2560x945" and r["state"] != "nogame_pins"]
    assert len(wide) == 2 and all(" one" not in r["report"]["mode"] and r["report"]["docH"] > r["report"]["vh"] for r in wide)
    bad = {f"{r['size']} {r['state']}": {k: r["report"][k][:3] for k in ("clipped", "outside", "small") if r["report"][k]}
           | ({"hOverflow": r["report"]["hOverflow"]} if r["report"]["hOverflow"] else {}) for r in results
           if r["report"]["hOverflow"] or r["report"]["clipped"] or r["report"]["outside"] or r["report"]["small"]}
    assert not bad, bad
    assert proc.returncode == 0
    # the run's own scratch folder, Edge's profile and Edge's own temp files are gone
    assert list((tmp_path / "temp").iterdir()) == []
    after = home_files()
    assert after == before, sorted(set(after.items()) ^ set(before.items()))[:10]  # the checkout's data is only read


@pytest.mark.skipif(not HAVE, reason="needs Microsoft Edge, Node.js and the real local data (data/sets, logs/games)")
def test_the_content_pages_fit_a_phone_with_a_comp_and_a_unit_opened(tmp_path):
    env = real_env(tmp_path / "temp")
    before = home_files()
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path), "--sizes", "390x844",
                           "--states", "nogame", "--pages", "pages", "--port", str(free_port())],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=600, env=env, cwd=str(ROOT))
    results = fit_report(proc, tmp_path)
    assert [r["name"] for r in results] == [r["name"] for r in fit_check.PAGE_RUNS]
    bad = {r["name"]: {k: r["report"][k][:3] for k in ("clipped", "outside", "small") if r["report"][k]}
           | ({"hOverflow": r["report"]["hOverflow"]} if r["report"]["hOverflow"] else {}) for r in results
           if r["report"]["hOverflow"] or r["report"]["clipped"] or r["report"]["outside"] or r["report"]["small"]}
    assert not bad, bad
    assert proc.returncode == 0
    assert list((tmp_path / "temp").iterdir()) == []
    after = home_files()
    assert after == before, sorted(set(after.items()) ^ set(before.items()))[:10]


@pytest.mark.skipif(not HAVE, reason="needs Microsoft Edge, Node.js and the real local data (data/sets, logs/games)")
def test_every_game_page_is_one_screen_with_the_first_alternative_whole_and_the_strip_says_the_target_whole(tmp_path):
    """At the panel's own window on a 4K screen (2194 x 1130) and on a 1080p screen (1920 x 1040) every game page of the
    demo states - each phase, the stress states, the readings away, each form of the line about the target - is one
    screen: no taller than the window, nothing cut, nothing outside it (the planning page was 1756 and 1776 px high, the
    stress page 2144, and had to scroll). One voice: the comp the line about the target names is the first alternative,
    its whole row on that screen, beside the card (the demo states before the alternatives moved to the left column: 8 of
    26 game pages, the offer pages only); while no comp is locked or pinned, its card in the pick of three, whole. In the strip window at a 1440p and a 4K game (980 x 438, 490 x 219) the line about
    the target in each of its forms is not cut."""
    import fit_states

    env = real_env(tmp_path / "temp")
    before = home_files()
    states = [n for n in fit_states.NAMES if n not in ("nogame", "nogame_pins", "out")]
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path / "full"), "--sizes", ",".join(fit_check.ONE_VOICE_SIZES),
                           "--states", ",".join(states), "--pages", "full", "--port", str(free_port())],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=900, env=env, cwd=str(ROOT))
    results = fit_report(proc, tmp_path / "full")
    # each state's page, and 搜阵容 open over a game page (fit_check.GAME_RUNS)
    runs = len(states) + len([r for r in fit_check.GAME_RUNS if r["state"] in states])
    assert len(results) == 2 * runs == 2 * (len(fit_states.NAMES) - 3 + len(fit_check.GAME_RUNS))
    # the nav's pages opened during a game (a list, a content page; 一图流 with a unit's item tables over it) scroll as
    # pages do; every other run is the game view
    pages = [r for r in results if r.get("name") in ("game-cards", "game-units", "game-unit")]
    assert len(pages) == 6 and all("mode-nogame" in r["report"]["mode"] or "pg-on" in str(r["report"].get("mode")) or r["report"]["altFirst"] is None for r in pages)
    results = [r for r in results if r not in pages]
    assert all(r["report"]["altFirst"] is not None for r in results)
    assert all(any(m in r["report"]["mode"] for m in ("mode-game", "mode-offer")) for r in results)
    assert all(r["report"]["docH"] <= r["report"]["vh"] for r in results), [(r["size"], r["state"], r["report"]["docH"]) for r in results]
    bad = {f"{r['size']} {r.get('name') or r['state']}": fit_check.voice(r) or fit_check.issues(r["report"]) for r in results + pages if fit_check.issues(r["report"], r)}
    assert not bad, bad
    # what the fold folded is listed (it was open, the page scrolling, before these sizes were one screen): never the
    # call nor the alternatives
    assert all(not {f.split("=")[0] for f in r["report"]["folded"]} & {"call", "alts"} for r in results)
    assert "一屏折叠默认收起的块" in proc.stdout and all(r["state"] in proc.stdout for r in results)
    said = "said_open,said_switched,said_behind,said_close_variant,said_close"
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path / "strip"), "--sizes", "980x438,490x219",
                           "--states", said, "--pages", "stripwin", "--port", str(free_port())],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=600, env=env, cwd=str(ROOT))
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    results = json.loads((tmp_path / "strip" / "report.json").read_text(encoding="utf-8"))
    assert len(results) == 10 and all(r["report"]["stripStatus"] and not r["report"]["stripStatus"]["cut"] for r in results)
    assert list((tmp_path / "temp").iterdir()) == []
    after = home_files()
    assert after == before, sorted(set(after.items()) ^ set(before.items()))[:10]


HAVE_DATA = any((ROOT / "data" / "sets").glob("*")) and any((ROOT / "logs" / "games").glob("*.json"))


NAMED = """
import json, fit_states
from cloudpeak.view import IN_GAME, named_comps
ctx, build = fit_states.load()
out = {}
for name in fit_states.NAMES:
    st = build(name)
    if st["view"].get("phase") in IN_GAME:
        t = st["target"]
        out[name] = {"inside": [t["key"]] + [a["key"] for a in t.get("alternatives") or []], "named": named_comps(st["view"], st)}
print(json.dumps(out, ensure_ascii=False))
"""


SAID = """
import json, re, fit_states
ctx, build = fit_states.load()
out = {}
for name, form in fit_states.SAID.items():
    st = build(name)
    t = st["target"]
    a, vs = t["alternatives"][0], t["lead"]["versus"]
    out[name] = {"one_carry": form[4], "alt": [a["key"], a["same_carry"], a.get("carry_name")], "versus": [vs["key"], vs["same_carry"]],
                 "carry": (t.get("gear") or {}).get("carry_name"), "text": st["view"]["status"]["text"],
                 "lists": [[u["name"] for u in vs[k]] for k in ("both_have", "both_need", "only_target", "only_rival")]}
print(json.dumps(out, ensure_ascii=False))
"""


@pytest.mark.skipif(not HAVE_DATA, reason="needs the real local data (data/sets, logs/games)")
def test_the_demo_states_of_the_line_about_the_target_say_what_their_comps_are(tmp_path):
    """The five forms of the line on the fit check's pages (``fit_states.SAID``) are said of a target and a first
    alternative that are what the line says: around two main carries, two comps with different ones (the line said
    主C 要换成 烬 beside an alternative tagged 同主C, the target being 烬's too), around one, the same; the units it names
    are the panel's own lists for the two comps (it said 这套另要 … 烬 of the carry both have)."""
    proc = subprocess.run([sys.executable, "-c", SAID], capture_output=True, encoding="utf-8", errors="replace", timeout=600,
                          env=real_env(tmp_path / "temp"), cwd=str(HERE))
    assert proc.returncode == 0, proc.stderr[-2000:]
    states = json.loads(proc.stdout.strip().splitlines()[-1])
    assert set(states) == {"said_open", "said_switched", "said_behind", "said_close_variant", "said_close"}
    for name, x in states.items():
        (key, same, carry), (vs_key, vs_same) = x["alt"], x["versus"]
        assert key == vs_key and same == vs_same == x["one_carry"], name
        assert (carry == x["carry"]) == x["one_carry"] and x["carry"], name
        switch = re.search(r"主C 要换成 (\S+)", x["text"] or "")
        assert not switch or (not same and switch.group(1) == carry), name
        assert ("主C 都是" in (x["text"] or "")) <= same, name
        both = set(x["lists"][0] + x["lists"][1])
        assert not (both & set(x["lists"][2] + x["lists"][3])) and not (set(x["lists"][2]) & set(x["lists"][3])), name


@pytest.mark.skipif(not HAVE_DATA, reason="needs the real local data (data/sets, logs/games)")
def test_every_game_page_names_with_a_control_only_the_target_and_its_alternatives(tmp_path):
    """One voice, on the demo states built from the real data (tests/ui/fit_states.py, in a process of its own on the
    checkout's data): every comp a game page puts a 看卡 / 锁定 on (view.named_comps) is the target or one of its
    alternatives, three comps at most can be locked. Before: the 按你的装备 rows, the 九五 rows and the emblem / Spatula
    rows named others (88 of 112 builds of four recorded games)."""
    before = home_files()
    proc = subprocess.run([sys.executable, "-c", NAMED], capture_output=True, encoding="utf-8", errors="replace", timeout=600,
                          env=real_env(tmp_path / "temp"), cwd=str(HERE))
    assert proc.returncode == 0, proc.stderr[-2000:]
    states = json.loads(proc.stdout.strip().splitlines()[-1])
    assert len(states) >= 15, sorted(states)
    for name, x in states.items():
        assert {r["key"] for r in x["named"]} <= set(x["inside"]), (name, x)
        assert len({r["key"] for r in x["named"] if r["lock"]}) <= fit_check.LOCKS_MAX, name
    assert home_files() == before  # the checkout's data is only read


@pytest.mark.skipif(not HAVE, reason="needs Microsoft Edge, Node.js and the real local data")
def test_data_mode_with_isolated_switch_and_planner(tmp_path):
    before = home_files()
    probe = (HERE / "platform_probe.js").read_text(encoding="utf-8-sig")
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path),
                           "--sizes", "1366x768,390x844", "--states", "nogame", "--pages", "lobby",
                           "--port", str(free_port()), "--probe", probe, "--theme", "dark"],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=180,
                          env=real_env(tmp_path / "temp"), cwd=str(ROOT))
    rows = fit_report(proc, tmp_path)
    assert proc.returncode == 0 and len(rows) == 2, proc.stdout[-1500:]
    for row in rows:
        checks = row["report"]["probe"]
        assert checks["ok"] and checks["units"] > 0 and checks["compare"] == 2
        assert checks["live"] is False and not row["report"]["jsErrors"]
    assert home_files() == before


@pytest.mark.skipif(not HAVE or not (ROOT / "data/ext/academy/19/comps.yaml").exists(), reason="needs S19 public boards and Edge")
def test_sona_seventeen_search_screenshot_and_ten_positions(tmp_path):
    probe = (HERE / "sona_probe.js").read_text(encoding="utf-8-sig")
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path),
                           "--sizes", "1366x768,390x844", "--states", "nogame", "--pages", "lobby",
                           "--port", str(free_port()), "--probe", probe, "--theme", "dark"],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=180,
                          env=real_env(tmp_path / "temp"), cwd=str(ROOT))
    rows = fit_report(proc, tmp_path)
    assert proc.returncode == 0 and len(rows) == 2, proc.stdout[-1500:]
    for row in rows:
        result = row["report"]["probe"]
        assert result["terms"] == 8 and "合奏十七" in result["matches"][0]
        assert len(result["slots"]) == 10


@pytest.mark.skipif(not HAVE or not (ROOT / "data/ext/datatft/rank-19.json").exists(), reason="needs public ranking cache and Edge")
def test_rank_paging_and_portrait_wall_follow_the_same_public_order(tmp_path):
    probe = (HERE / "trend_probe.js").read_text(encoding="utf-8-sig")
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path),
                           "--sizes", "1366x768,390x844", "--states", "nogame", "--pages", "lobby",
                           "--port", str(free_port()), "--probe", probe, "--theme", "dark"],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=180,
                          env=real_env(tmp_path / "temp"), cwd=str(ROOT))
    rows = fit_report(proc, tmp_path)
    assert proc.returncode == 0 and len(rows) == 2, proc.stdout[-1500:]
    for row in rows:
        result = row["report"]["probe"]
        assert result["patch"] and result["total"] == sum(result["counts"]) > 0

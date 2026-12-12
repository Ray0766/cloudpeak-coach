"""The strip window's page (/strip?fit=1&win=1) in headless Edge at the sizes the strip window has on a 1080p,
a 1440p and a 4K game at different display scalings and on a 1366 x 768 one (stripwin.game_rect in CSS px): the 560 x 250 design scaled to
fill the window, nothing outside it, the controls inside it and beside the first line, never over it or over the
line below, and the rects the page reported to the panel are where the controls are drawn; and the note that names
missing screen readings, which shares that first line with the controls, is whole at every size. Runs only where
Microsoft Edge, Node.js and the real local data (data/sets, logs/games, as the demo) are present."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import fit_check  # noqa: E402
import cloudpeak.stripwin as S  # noqa: E402
from test_fit import HAVE, free_port  # noqa: E402

# (game size, display scaling %): the smallest and the largest window in CSS px, the design's own size, the
# scalings whose px do not divide evenly, and a laptop's 1366 x 768 game. Its larger type and controls depend
# on physical size: a high-DPI display at the same resolution must get the same layout.
CELLS = (((1920, 1080), 100), ((1920, 1080), 125), ((1920, 1080), 200), ((2560, 1440), 150), ((3840, 2160), 100), ((3840, 2160), 175),
         ((1366, 768), 100), ((1366, 768), 150))
PROBE = """(async () => {
  await new Promise((r) => setTimeout(r, 400));
  const box = (e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  const first = document.querySelector('#strip > :first-child');
  const kids = first ? Array.from(first.children).filter((k) => k.getBoundingClientRect().width > 0) : [];
  const second = first && first.nextElementSibling;
  const frame = document.getElementById('strip-frame');
  const scale = new DOMMatrix(getComputedStyle(frame).transform).a * devicePixelRatio;
  const font = (sel) => scale * parseFloat(getComputedStyle(document.querySelector(sel)).fontSize);
  return { iw: innerWidth, ih: innerHeight, fit: document.documentElement.classList.contains('fit'),
    frame: box(frame), small: frame.classList.contains('small-screen'),
    call: font('.s-call .t, .s-pick .nm'), target: font('.s-name'), button: font('.s-ctl'),
    rail: Array.from(document.querySelectorAll('#strip-rail .s-ctl')).map((b) => [b.textContent, b.dataset.ctl || null].concat(box(b))),
    firstRight: Math.max(0, ...kids.map((k) => k.getBoundingClientRect().right)),
    secondTop: second ? second.getBoundingClientRect().top : null,
    reported: (await (await fetch('/api/strip/controls')).json()).controls };
})()"""


def css_size(game, pct):
    """The strip window on ``game`` at ``pct`` % display scaling, in CSS px, as fit_check's WxH@scale."""
    _, _, w, h = S.game_rect((0, 0, *game))
    return f"{round(w * 100 / pct)}x{round(h * 100 / pct)}@{pct / 100:g}"


@pytest.mark.skipif(not HAVE, reason="needs Microsoft Edge, Node.js and the real local data (data/sets, logs/games)")
def test_the_strip_window_shows_the_whole_design_with_its_controls_at_every_game_size(tmp_path):
    sizes = [css_size(game, pct) for game, pct in CELLS]
    assert sizes == ["490x219@1", "392x175@1.25", "245x110@2", "435x195@1.5", "980x438@1", "560x250@1.75", "348x155@1", "232x103@1.5"]
    # the fit check runs on the checkout's real local data, whatever home the suite itself runs in, and with a
    # temp folder of this test: what Edge and the check leave behind stays out of the user's own temp folder
    temp = tmp_path / "temp"
    temp.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "CLOUDPEAK_HOME"}
    env.update(PYTHONPATH=str(ROOT), PYTHONUTF8="1", TEMP=str(temp), TMP=str(temp))
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path), "--sizes", ",".join(sizes),
                           "--states", "stress,offer_open", "--pages", "stripwin", "--port", str(free_port()), "--probe", PROBE],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=600, env=env, cwd=str(ROOT))
    assert proc.returncode in (0, 1), proc.stderr[-2000:]
    results = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert len(results) == len(sizes) * 2
    if hasattr(fit_check, "remove_folder"):  # a fit check that removes its scratch folder and Edge's profile: nothing is left
        assert list(temp.iterdir()) == []
    for r in results:
        where = f"{r['size']} {r['state']}"
        rep, p = r["report"], r["report"]["probe"]
        assert not rep["hOverflow"] and not rep["outside"] and not rep["small"], (where, rep["hOverflow"], rep["outside"][:3], rep["small"][:3])
        assert p["fit"] and p["frame"] == pytest.approx([0, 0, p["iw"], p["ih"]], abs=0.6), where  # the design fills the window
        assert p["small"] == (r["size"] in {"348x155", "232x103@1.5"}), where
        if p["small"]:
            assert not rep["clipped"] and p["call"] >= 14 and p["target"] >= 12 and p["button"] >= 11, (where, rep["clipped"], p)
        assert [c[1] for c in p["rail"]] == [{"stress": "unlock", "offer_open": "lock"}[r["state"]], "next", "hide"], where
        left = min(c[2] for c in p["rail"])
        assert all(0 <= c[2] < c[4] <= p["iw"] + 0.6 and 0 <= c[3] < c[5] <= p["ih"] for c in p["rail"]), where
        assert p["firstRight"] <= left + 0.6, where  # the first line ends before the controls
        assert p["secondTop"] is None or max(c[5] for c in p["rail"]) <= p["secondTop"] + 0.6, where  # the next line starts below them
        # what the page told the panel is where the controls are (fractions of the window)
        drawn = [[c[1], [c[2] / p["iw"], c[3] / p["ih"], c[4] / p["iw"], c[5] / p["ih"]]] for c in p["rail"]]
        assert [x["id"] for x in p["reported"]] == [d[0] for d in drawn], where
        for told, (_, rect) in zip(p["reported"], drawn):
            assert told["rect"] == pytest.approx(rect, abs=0.001), where


# the armory's 给 <unit> (strip.js give / giveLine): in the first row, or a line of its own under it
ARMORY_PROBE = """(() => { const g = document.querySelector('#strip .s-give, #strip .give');
  return { give: g ? { text: g.textContent, own: g.classList.contains('s-give') } : null }; })()"""


@pytest.mark.skipif(not HAVE, reason="needs Microsoft Edge, Node.js and the real local data (data/sets, logs/games)")
def test_the_armorys_pick_and_its_holder_are_whole_beside_the_rail_at_a_4k_and_a_1080p_game(tmp_path):
    """The armory's first row (军械库 · 首选 <item> · 给 <unit>, here its options with the longest names and the card's unit
    with the longest name as their holder, fit_states.GIVE, and a reading away) has no room for 给 <unit> beside the
    rail in the strip window of a 4K and a 1080p game (980 x 438, 490 x 219): it is a line of its own, <item>：给 <unit>,
    whole, and nothing is cut (the demo's armory has consumables, which name no holder: that line was never drawn)."""
    temp = tmp_path / "temp"
    temp.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "CLOUDPEAK_HOME"}
    env.update(PYTHONPATH=str(ROOT), PYTHONUTF8="1", TEMP=str(temp), TMP=str(temp))
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path), "--sizes", "980x438,490x219",
                           "--states", "armory_unread", "--pages", "stripwin", "--port", str(free_port()), "--probe", ARMORY_PROBE],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=600, env=env, cwd=str(ROOT))
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    results = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert len(results) == 2 and list(temp.iterdir()) == []
    for r in results:
        give = r["report"]["probe"]["give"]
        assert give["own"] and re.fullmatch(r"\S+：给 \S+", give["text"]), (r["size"], give)


# the readings note (.s-read) and the row it is in or under: is anything in that row cut, where is the note
NOTE_PROBE = """(async () => {
  await new Promise((r) => setTimeout(r, 400));
  const box = (e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  const cut = (e) => e.scrollWidth > e.clientWidth + 1;
  const strip = document.getElementById('strip');
  const note = strip.querySelector('.s-read');
  const row = strip.firstElementChild;
  return { iw: innerWidth, ih: innerHeight, note: note && { text: note.textContent, title: note.title, box: box(note), cut: cut(note),
      own: note.parentNode === strip, after: Array.from(strip.children).indexOf(note) },
    row: { cls: row.className, cut: cut(row), box: box(row), cutKids: Array.from(row.children).filter(cut).map((k) => k.textContent) },
    rail: Array.from(document.querySelectorAll('#strip-rail .s-ctl')).map(box) };
})()"""


@pytest.mark.skipif(not HAVE, reason="needs Microsoft Edge, Node.js and the real local data (data/sets, logs/games)")
def test_the_note_that_names_missing_readings_is_whole_beside_the_controls_at_every_game_size(tmp_path):
    """The first row is the only place the strip has for the note, and the controls take 167 of its 538 px: the
    note is never cut and never under a control - it takes a shorter form (fewer names, then the count alone) or,
    where the row has no room at all, a line of its own under the row."""
    from fit_states import UNREAD
    from cloudpeak.readings import READINGS
    from cloudpeak.view import readings_view

    def forms(keys):
        keys = keys or [r.key for r in READINGS if r.announce]
        return readings_view({"readings": {"missing": [{"key": k} for k in keys]}, "match": {"me": {"health": 46, "alive": True}}})["lines"]

    sizes = [css_size(game, pct) for game, pct in (((1920, 1080), 100), ((3840, 2160), 175), ((1366, 768), 100), ((1366, 768), 150))]
    temp = tmp_path / "temp"
    temp.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "CLOUDPEAK_HOME"}
    env.update(PYTHONPATH=str(ROOT), PYTHONUTF8="1", TEMP=str(temp), TMP=str(temp))
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path), "--sizes", ",".join(sizes),
                           "--states", ",".join(UNREAD), "--pages", "stripwin", "--port", str(free_port()), "--probe", NOTE_PROBE],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=600, env=env, cwd=str(ROOT))
    assert proc.returncode in (0, 1), proc.stderr[-2000:]
    results = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert len(results) == len(sizes) * len(UNREAD) and list(temp.iterdir()) == []
    seen = {}
    for r in results:
        where = f"{r['size']} {r['state']}"
        rep, p = r["report"], r["report"]["probe"]
        note, row, lines = p["note"], p["row"], forms(UNREAD[r["state"]][1])
        assert not rep["hOverflow"] and not rep["outside"] and not rep["small"], (where, rep["hOverflow"], rep["outside"][:3], rep["small"][:3])
        assert note and not note["cut"] and not row["cut"], (where, note, row)  # the note is whole and the row holds what is in it
        assert all(m["name"] + "读不到" in note["title"] for m in readings_view(
            {"readings": {"missing": [{"key": k} for k in UNREAD[r["state"]][1] or [x.key for x in READINGS if x.announce]]},
             "match": {"me": {"health": 46, "alive": True}}})["missing"]), where  # every one in the tooltip, whatever the form
        rail_left, rail_bottom = min(c[0] for c in p["rail"]), max(c[3] for c in p["rail"])
        assert 0 <= note["box"][0] and note["box"][2] <= p["iw"] + 0.6 and note["box"][3] <= p["ih"], where
        if note["own"]:  # a line of its own: the whole line, right under the first row and below the controls
            assert note["text"] == lines[0] and note["after"] == 1 and note["box"][1] >= rail_bottom - 0.6, (where, note)
        else:  # in the first row: one of its forms, ending before the controls, and nothing beside it cut for it
            assert note["text"] in lines and note["box"][2] <= rail_left + 0.6 and "has-read" in row["cls"], (where, note)
            assert not row["cutKids"] or note["text"] == lines[-1], (where, row["cutKids"], note["text"])
        small = r["size"] in {"348x155", "232x103@1.5"}
        if small:
            assert not rep["clipped"] and not row["cutKids"], (where, row, rep["clipped"])
        seen.setdefault((r["state"], small), set()).add((note["text"], note["own"]))
    # The small-screen layout can give the note its own line. DPI alone must not change that.
    assert all(len(v) == 1 for v in seen.values()), seen


# what the strip says beside the rail, where it was cut: the carousel's 给 <unit> <item> (and the armory's 给 <unit>), the
# offer's tempo beside the main carries' portraits (the stress offer: three long augment cards, 10 units)
LEFTOVERS = ("carousel_unread", "armory", "stress_offer")
GIVE_PROBE = """(() => { const g = document.querySelector('#strip .s-give, #strip .give');
  const rows = Array.from(document.querySelectorAll('#strip .s-row')).map((r) => r.textContent);
  return { give: g ? { text: g.textContent, own: g.classList.contains('s-give') } : null, rows }; })()"""


@pytest.mark.skipif(not HAVE, reason="needs Microsoft Edge, Node.js and the real local data (data/sets, logs/games)")
def test_beside_the_rail_the_strip_cuts_nothing_at_a_4k_and_a_1080p_game(tmp_path):
    """In the strip window of a 4K and a 1080p game (980 x 438, 490 x 219) nothing the strip says is cut: the carousel's
    给 <unit> <item>, which the rail cut to 给… at the first row's end, is whole (a line of its own under the row); the
    offer's tempo, cut beside the main carries' portraits (6 级 D（3-2） · 现在 8 级，比计…), is a row of its own."""
    temp = tmp_path / "temp"
    temp.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "CLOUDPEAK_HOME"}
    env.update(PYTHONPATH=str(ROOT), PYTHONUTF8="1", TEMP=str(temp), TMP=str(temp))
    proc = subprocess.run([sys.executable, str(HERE / "fit_check.py"), "--out", str(tmp_path), "--sizes", "980x438,490x219",
                           "--states", ",".join(LEFTOVERS), "--pages", "stripwin", "--port", str(free_port()), "--probe", GIVE_PROBE],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=600, env=env, cwd=str(ROOT))
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    results = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert len(results) == 2 * len(LEFTOVERS) and list(temp.iterdir()) == []
    probe = {r["state"]: r["report"]["probe"] for r in results}
    give = probe["carousel_unread"]["give"]
    assert give["own"] and "：给 " in give["text"], give
    rows = probe["stress_offer"]["rows"]  # the main carries' portraits, then the tempo
    carries = next(i for i, x in enumerate(rows) if x.startswith("主C"))
    assert "级 D" not in rows[carries] and rows[carries + 1].startswith("节奏") and "级 D" in rows[carries + 1], rows

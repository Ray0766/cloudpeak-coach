"""What the panel tells the player to do names what he can do in the run he is in: from source the command, in the
packaged app (``config.is_app``: its build adds cloudpeak/_build.py, a checkout has none) the tray's 重新取数据 and
自检 - a player of the installed app has no console and none of the commands. Both runs are tested here: the checkout
as it is, the app with ``config.is_app`` patched (as tests/test_desktop.py does)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cloudpeak import config
from cloudpeak.home import home_payload
from cloudpeak.hub import Hub
from cloudpeak.models import Sheets
from cloudpeak.plan import PlanStore
from cloudpeak.server import create_app
from cloudpeak.state import sheets_payload
from cloudpeak.view import readings_view

from test_hand import setdata

ROOT = Path(__file__).resolve().parents[1]
COMMAND = "python -m cloudpeak"


@pytest.fixture(params=["source", "app"])
def run(request, monkeypatch):
    """The run the test is in: "source" (the checkout as it is) or "app" (config.is_app patched to True)."""
    if request.param == "app":
        monkeypatch.setattr(config, "is_app", lambda: True)
    else:
        assert config.is_app() is False  # a checkout has no cloudpeak/_build.py
    return request.param


def says_the_app_way(text: str) -> bool:
    return COMMAND not in text and "托盘" in text


def test_for_player_picks_the_source_command_or_the_apps_way(run):
    said = config.for_player("运行 python -m cloudpeak setup", config.APP_REFETCH)
    assert said == (config.APP_REFETCH if run == "app" else "运行 python -m cloudpeak setup")
    assert "重新取数据" in config.APP_REFETCH and "自检" in config.APP_SELFTEST


def test_a_missing_readings_tooltip_names_the_self_check_of_the_run(run):
    state = {"match": {"me": {"health": 50}}, "readings": {"missing": [{"key": "level", "since": "1-3"}], "derived": []}}
    title = readings_view(state)["title"]
    assert title.startswith("等级读不到（1-3 起）：没有升级 / 搜牌建议。")
    if run == "app":
        assert says_the_app_way(title) and "重新取数据" in title and "自检" in title
        assert "不逐项查读数" in title  # the app's self-test checks the capture and the OCR, not the level
    else:
        assert title.endswith("。补丁日自检：python -m cloudpeak selfcheck")  # as before


def test_the_comps_tables_say_how_to_get_the_expert_lists_in_the_run(run):
    sd, empty = setdata(), Sheets(set_key="19")
    for payload in (sheets_payload(sd, empty, ("zh_cn",)), home_payload(sd, empty, None, None)):
        hint = payload["refetch"]
        assert (says_the_app_way(hint) and "重新取数据" in hint) if run == "app" else hint == "python -m cloudpeak sheets import"
    # the pages draw the server's words and name no command of their own
    # Both the in-game layer and the pre-game page use the same home.js table.
    web = ROOT / "cloudpeak" / "web"
    text = (web / "home.js").read_text(encoding="utf-8")
    assert ".refetch" in text and "还没有阵容表" in text
    assert "renderHome.compsTable(" in (web / "comptable.js").read_text(encoding="utf-8")
    assert "/api/sheets" not in (web / "app.js").read_text(encoding="utf-8")


def test_the_empty_stats_pages_say_how_to_fetch_the_data_in_the_run(run):
    from cloudpeak import pages

    said = pages.refetch()
    assert (says_the_app_way(said) and "重新取数据" in said) if run == "app" else said == "运行一次 python -m cloudpeak setup"
    text = (ROOT / "cloudpeak" / "web" / "pages.js").read_text(encoding="utf-8")
    assert "先同步一次" not in text and text.count("+ refetchSaid(d)") == 3  # the comps, units and items pages
    assert (ROOT / "cloudpeak" / "pages.py").read_text(encoding="utf-8").count('"refetch": refetch()') == 3


def test_the_missing_icon_cache_is_said_as_the_run_can_fetch_it(run, tmp_path):
    from cloudpeak.cli import icons_missing

    none = icons_missing(tmp_path / "icons")
    (tmp_path / "icons").mkdir()
    (tmp_path / "icons" / "index.json").write_text("{}", encoding="utf-8")
    faces = icons_missing(tmp_path / "icons")
    (tmp_path / "icons" / "champions").mkdir()
    (tmp_path / "icons" / "champions" / "x.png").write_bytes(b"")
    assert icons_missing(tmp_path / "icons") is None
    assert none.startswith("没有图标缓存") and faces.startswith("没有英雄头像缓存")
    for said in (none, faces):
        assert (says_the_app_way(said) and "重新取数据" in said) if run == "app" else "python -m cloudpeak icons sync" in said


def test_the_coach_that_is_off_is_said_as_the_run_can_turn_it_on(run, tmp_path):
    web = TestClient(create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=dict,
                                valid_comp_ids=set, icon_dir=tmp_path / "icons"))
    r = web.post("/api/coach", json={"game_id": "1", "question": "?"})
    assert r.status_code == 404
    said = r.json()["error"]
    assert said == ("AI 教练未启用：安装版不带 AI 教练" if run == "app" else "AI 教练未启用（config.yaml 的 coach.enabled）")


def test_the_review_page_offers_the_coach_only_where_it_can_be_asked(run, tmp_path):
    """The packaged app does not carry the coach: its review page says so instead of drawing the coach's box (a form,
    the key's name, 按次计费, a button per game) that could only answer 安装版不带 AI 教练."""
    def web(coach_ask):
        return TestClient(create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=dict,
                                     valid_comp_ids=set, icon_dir=tmp_path / "icons", coach_ask=coach_ask,
                                     get_review=lambda: {"games": [], "overall_shadow": {}}))

    off = web(None).get("/api/review").json()
    assert off["coach_off"] == ("安装版不带 AI 教练" if run == "app" else "AI 教练未启用（config.yaml 的 coach.enabled）")
    assert off["games"] == [] and "overall_shadow" in off
    assert web(lambda gid, q, history: {}).get("/api/review").json()["coach_off"] is None
    page = (ROOT / "cloudpeak" / "web" / "review.js").read_text(encoding="utf-8")
    assert "showCoachOff(data.coach_off)" in page and "!coachOff" in page  # the box's line, no 问 AI 教练这局 buttons


def test_the_review_pages_lp_line_says_what_the_program_lacks_not_the_authors_key():
    from cloudpeak.personal import lp_state

    note = lp_state()["note"]
    assert "还没接" in note and "现在没有密钥" not in note and "12-1" not in note


def test_every_window_of_the_program_is_titled_with_its_name():
    """The taskbar and Alt+Tab show the page's title: each names the program the README and the Start menu call it
    (they said 云顶参考面板 and 云顶条)."""
    from cloudpeak.desktop import APP_TITLE
    from cloudpeak.stripwin import STRIP_TITLE

    web = ROOT / "cloudpeak" / "web"
    titles = {page: re.search(r"<title>(.*?)</title>", (web / page).read_text(encoding="utf-8")).group(1)
              for page in ("index.html", "strip.html", "review.html", "firstrun.html")}
    assert titles["index.html"] == APP_TITLE == "云巅教练" and titles["strip.html"] == STRIP_TITLE == "云巅教练 · 游戏条"
    assert all(t.startswith(APP_TITLE) for t in titles.values()), titles
    home = (web / "home.js").read_text(encoding="utf-8") + (web / "index.html").read_text(encoding="utf-8")
    assert "云顶参考面板" not in home


def _said_strings(tree: ast.AST) -> list[tuple[int, str, ast.AST | None]]:
    """(line, text, the call it is an argument of) of every string constant that is not a docstring."""
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body
            and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            up = parents.get(node)
            while isinstance(up, (ast.JoinedStr, ast.BinOp, ast.FormattedValue)):
                up = parents.get(up)
            out.append((node.lineno, node.value, up))
    return out


# The modules whose words reach the panel, the strip, the review page or the app's timeline: each command they name
# is the source run's half of a for_player(...). (The command line, doctor, selfcheck, setup and the replay are the
# source run's own; the app's self-test puts its own ways in doctor's hints, cloudpeak.desktop.app_hints.)
PANEL_MODULES = ("view.py", "state.py", "home.py", "server.py", "live.py", "panel.py", "readings.py", "pages.py",
                 "pages_api.py", "stripctl.py", "stripwin.py", "review.py", "coach.py", "compcard.py", "firstrun.py")


def test_every_command_the_panels_words_name_goes_through_for_player():
    bad = []
    for name in PANEL_MODULES:
        path = ROOT / "cloudpeak" / name
        for line, text, up in _said_strings(ast.parse(path.read_text(encoding="utf-8"))):
            if COMMAND in text:
                ok = isinstance(up, ast.Call) and getattr(up.func, "id", getattr(up.func, "attr", None)) == "for_player"
                if not ok:
                    bad.append(f"{name}:{line}: {text[:60]}")
    assert bad == []
    for page in (ROOT / "cloudpeak" / "web").glob("*.*"):
        if page.name in {"summit-dawn.webp", "summit-night.webp"}:
            # Only the two local backgrounds are binary. Do not silently skip arbitrary non-UTF-8 files.
            with page.open("rb") as f:
                header = f.read(12)
            assert header[:4] == b"RIFF" and header[8:] == b"WEBP", page.name
            continue
        text = page.read_text(encoding="utf-8")
        code = re.sub(r"//[^\n]*|/\*.*?\*/|<!--.*?-->", "", text, flags=re.S)  # comments may name it
        assert COMMAND not in code, page.name

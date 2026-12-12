"""The desktop and CLI share the opt-in panel. Never use a real game, grabber or strip here."""

import copy
import gc
import sys
import threading
import time
import weakref
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from cloudpeak import blitz, cli, collab, config, desktop, doctor, extstats, games, importers, live, session, stripwin, winutil
from cloudpeak.config import DEFAULTS
from cloudpeak.models import Comp, SetData, Sheets
from cloudpeak.plan import PlanStore


def forbidden(*args, **kwargs):
    pytest.fail("unexpected game, screen or strip access")


@pytest.fixture
def panel(tmp_path, monkeypatch):
    for name in ("GameRecorder", "ClientLog", "open_capture", "open_autocheck", "ScreenGrabber", "OcrEngine", "find_game_window"):
        monkeypatch.setattr(live, name, forbidden)
    monkeypatch.setattr(games, "GameRecorder", forbidden)
    monkeypatch.setattr(cli, "_strip_for_live", forbidden)
    monkeypatch.setattr(cli, "plan_path", lambda: tmp_path / "plan.json")
    monkeypatch.setattr(cli, "comp_ids_for_plan", lambda *args: {"one", "two"})
    monkeypatch.setattr(session, "recorded_games", lambda: [{"game_id": 42, "ended_at": 111, "placement": 2, "puuid": "private"}])
    instances = []

    def build(cfg=None, host="127.0.0.1", setdata=None):
        obj, app = cli.make_live(cfg or copy.deepcopy(DEFAULTS), "19", setdata or SetData("19", patch="test"),
                                 "127.0.0.1", 8770, say=lambda msg: None)
        instances.append(obj)
        obj.start()
        return obj, TestClient(app, base_url="http://localhost:8770", client=(host, 30000))

    yield build
    for obj in instances:
        obj.stop()


def state(client):
    return client.get("/api/state").json()["state"]


def mode(client, enabled, **kwargs):
    return client.post("/api/mode", json={"enabled": enabled}, **kwargs)


def test_default_serves_data_without_creating_any_monitor(panel, monkeypatch):
    monkeypatch.setattr(live, "LiveMonitor", forbidden)
    PlanStore(cli.plan_path(), "19").set(["one", "lock:two"])
    obj, client = panel()
    st = state(client)
    assert obj.monitor is None and st["live_enabled"] is False and st["live_available"] is True
    assert st["plan"] == ["one"] == PlanStore(cli.plan_path(), "19").get()
    assert st["last_game"]["placement"] == 2 and "puuid" not in st["last_game"]
    assert st["set"]["key"] == "19" and st["set"]["patch"] == "test"
    assert st["match"] is st["advice"] is st["offer"] is None and st["capture"] == {}
    for src in [st["recommend"]["sync"], st["blitz"], st["sheets_sync"], st["collab_sync"]]:
        assert src["state"] == "idle" and src["error"] is None
    assert client.get("/api/state").json()["api"] == 4
    for url in ("/api/home", "/api/review", "/api/sheets", "/api/collab"):
        assert client.get(url).status_code == 200, url
    assert client.get("/strip").status_code == 409
    assert client.post("/api/strip/act", json={"action": "lock", "key": "two"}).status_code == 409
    assert client.post("/api/plan", json={"comps": ["one", "lock:two"]}).json()["comps"] == ["one"]
    assert not mode(client, False).json()["live_enabled"]


def test_only_loopback_and_explicit_boolean_can_enable_live(panel):
    _, client = panel()
    for arg in (None, "true", 1, {}, []):
        assert mode(client, arg).status_code == 400
    for headers in ({"origin": "https://foreign.invalid"}, {"sec-fetch-site": "cross-site"}):
        assert mode(client, True, headers=headers).status_code == 403
    _, remote = panel(host="192.0.2.1")
    for enabled in (False, True):
        assert mode(remote, enabled, headers={"x-forwarded-for": "127.0.0.1"}).status_code == 403
    assert not state(client)["live_enabled"] and not state(remote)["live_enabled"]
    cfg = copy.deepcopy(DEFAULTS)
    cfg["advisor"]["show_live"] = False
    _, disabled = panel(cfg)
    assert not state(disabled)["live_available"]
    assert mode(disabled, True).status_code == 409 and mode(disabled, False).status_code == 200


class FakeMonitor:
    def __init__(self, cfg, feed, setdata, get_sheets, plan, *, strip, public_data):
        self.feed, self.strip, self.plan = feed, strip, plan
        self.timeline = SimpleNamespace(path="fake.jsonl")
        self.running = False

    def start(self):
        self.running = True
        self.republish()

    def stop(self):
        self.running = False
        self.strip.shutdown()

    def republish(self):
        self.feed.publish({"plan": self.plan.get(), "match": {"game_id": 99}, "advice": "old", "capture": {}})


@pytest.mark.parametrize("peer", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_toggle_is_reversible_and_a_closed_feed_cannot_restore_game_data(panel, monkeypatch, peer):
    closed = []
    monkeypatch.setattr(cli, "_strip_for_live", lambda *args: SimpleNamespace(shutdown=lambda: closed.append(True)))
    monkeypatch.setattr(live, "LiveMonitor", FakeMonitor)
    obj, client = panel(host=peer)
    assert mode(client, True, headers={"origin": "http://localhost:8770"}).json()["live_enabled"]
    first = obj.monitor
    assert mode(client, True).is_success and obj.monitor is first
    assert state(client)["match"]["game_id"] == 99 and state(client)["live_enabled"]
    assert client.get("/strip").is_success
    assert client.post("/api/strip/act", json={"action": "hide"}).is_success
    client.post("/api/plan", json={"comps": ["one", "lock:two"]})
    assert state(client)["plan"] == ["one", "lock:two"]
    assert not mode(client, False).json()["live_enabled"]
    assert not first.running and closed == [True] and obj.monitor is None
    first.republish()  # a result queued before stop
    st = state(client)
    assert st["plan"] == ["one"] and st["last_game"]["game_id"] == 42
    assert st["advice"] is st["match"] is None and not st["live_enabled"] and "strip_ui" not in st
    assert mode(client, True).is_success and obj.monitor is not first
    assert "strip_ui" not in state(client)
    obj.stop()
    fresh, other = panel()
    assert fresh.monitor is None and not state(other)["live_enabled"] and state(other)["plan"] == ["one"]
    assert closed == [True, True]


def test_startup_failure_returns_to_data_and_allows_retry(panel, monkeypatch):
    monkeypatch.setattr(cli, "_strip_for_live", lambda *args: SimpleNamespace(shutdown=lambda: None))

    def fail(*args, **kwargs):
        raise OSError("models missing")

    monkeypatch.setattr(live, "LiveMonitor", fail)
    obj, client = panel()
    res = mode(client, True)
    assert res.status_code == 503 and "models missing" in res.json()["error"]
    assert obj.monitor is None and not state(client)["live_enabled"] and "models missing" in state(client)["live_error"]
    monkeypatch.setattr(live, "LiveMonitor", FakeMonitor)
    assert mode(client, True).is_success and state(client)["live_error"] is None
    obj.monitor.feed.publish({"capture": {"message": "启动失败：fake"}})
    obj.monitor.running = False
    deadline = time.monotonic() + 4
    while obj.monitor is not None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert state(client)["live_error"] == "启动失败：fake" and not state(client)["live_enabled"]


def test_shared_public_refresh_works_when_idle_and_keeps_cache_after_failure(panel, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    cfg = copy.deepcopy(DEFAULTS)
    cfg["ext"]["refresh_hours"] = 1
    monkeypatch.setattr(extstats, "load_bundle", lambda key: {"fetched_at": 321, "comps": []})

    def offline(*args, **kwargs):
        entered.set()
        release.wait(4)
        raise extstats.ExtError("offline")

    monkeypatch.setattr(extstats, "sync_metatft", offline)
    obj, client = panel(cfg)
    try:
        assert entered.wait(2)
        assert state(client)["recommend"]["sync"]["state"] == "running"
    finally:
        release.set()
        obj._bundle_thread.join(2)
    rec = state(client)["recommend"]
    assert rec["fetched_at"] == 321 and rec["sync"]["state"] == "error" and rec["sync"]["error"] == "offline"
    assert obj.monitor is None and client.get("/api/home").is_success


def test_rank_updates_the_home_and_exact_card_before_and_after_detail_arrives(panel, monkeypatch, tmp_path):
    from cloudpeak import datatft
    from test_featured import sample

    sd = sample()
    monkeypatch.setattr(datatft, "CACHE_DIR", tmp_path)
    ts = time.time()
    header = {"id": 77, "tier": "A", "carry": "DA_Sona19", "units": [{"id": "DA_Sona19", "items": []}]}
    saved = {"rows": [{**header, "name": "旧榜"}], "fetched_at": ts - 120,
             "set_key": "19", "patch": "19.1b", "updated": "2026-12-01T12:00:00"}
    monkeypatch.setattr(datatft, "load_rank", lambda sd: saved)
    entered, release = threading.Event(), threading.Event()
    obj, client = panel(setdata=sd)
    assert client.get("/api/home").json()["trends"][0]["name"] == "旧榜"

    def sync(sd, publish, force):
        assert force
        row = {**header, "tier": "S", "name": "新榜"}
        new = {**saved, "patch": "19.1c", "rows": [row], "fetched_at": ts}
        publish(new)
        entered.set()
        assert release.wait(5)
        return {**new, "rows": [{**row, "avg_place": 3.21}], "fetched_at": ts + .1}

    monkeypatch.setattr(datatft, "sync_rank", sync)
    try:
        with obj._schedule:
            assert obj._launch("datatft", force=True)
        assert entered.wait(3)
        with obj._schedule:
            assert not obj._launch("datatft", force=True)
        h = client.get("/api/home").json()
        assert h["rank"]["patch"] == "19.1c" and h["trends"][0]["tier"] == "S"
        assert state(client)["rank_sync"]["state"] == "running"
        assert client.get("/api/compcard?key=datatft:77").json()["stats"]["avg_place"] is None
    finally:
        release.set()
        obj._rank_thread.join(3)
    assert state(client)["rank_sync"]["state"] == "ok"
    assert client.get("/api/home").json()["trends"][0]["avg_place"] == 3.21
    assert client.get("/api/compcard?key=datatft:77").json()["stats"]["avg_place"] == 3.21
    assert obj.monitor is None and not state(client)["live_enabled"]


def sync_rows(st):
    return {"metatft": st["recommend"]["sync"], "blitz": st["blitz"],
            "academy": st["sheets_sync"], "opgg": st["collab_sync"]}


def wait_refresh(obj):
    for t in (obj._bundle_thread, obj._blitz_thread, obj._sheets_thread, obj._collab_thread):
        t.join(4)
        assert not t.is_alive()


def test_manual_refresh_works_with_auto_off_and_deduplicates_in_flight_work(panel, monkeypatch):
    calls, waiting = [], threading.Event()
    release = threading.Event()
    stamp = time.time()

    def fetch(src, value):
        def worker(*args, **kw):
            calls.append(src)
            if len(calls) == 4:
                waiting.set()
            if not release.wait(5):
                raise TimeoutError("request did not return while a download was running")
            if src == "metatft":
                assert kw["force"] and args[2].max_age_s == 0
            elif src == "academy":
                assert args[1] == 0
            return value
        return worker

    monkeypatch.setattr(live, "LiveMonitor", forbidden)
    monkeypatch.setattr(extstats, "sync_metatft", fetch("metatft", {"bundle": {"fetched_at": stamp, "comps": []}, "counts": {}}))
    monkeypatch.setattr(blitz, "sync_blitz", fetch("blitz", {"fetched_at": stamp, "comps": [], "query": {"patch": "16.24"}, "note": ""}))
    monkeypatch.setattr(importers, "refresh_academy", fetch("academy", {"changed": False, "academy_updated": "2026-12-12"}))
    monkeypatch.setattr(collab, "sync_collab", fetch("opgg", {"set_key": "19", "groups": [{"no": 1, "units": ["unit"]}],
                                                             "fetched_at": stamp, "patch": "19.1c", "updated": "2026-12-12T11:27:07Z"}))
    obj, client = panel()
    obj._blitz_retry_at = obj._collab_retry_at = stamp + 300  # manual refresh ignores automatic retry delays
    assert not calls
    try:
        before = obj.hub.version
        first = client.post("/api/data/refresh", json={}).json()
        assert waiting.wait(2)
        rows = sync_rows(state(client))
        assert first["ok"] and set(first["started"]) == set(rows) and not first["already_running"]
        assert obj.hub.version > before
        assert all(v["state"] == "running" and v["refresh_hours"] == 0 for v in rows.values())
        assert obj.refresh_now() == {"ok": True, "started": [], "already_running": first["started"]}
        assert not obj.refresh_due() and sorted(calls) == sorted(rows)
    finally:
        release.set()
        wait_refresh(obj)
    after = state(client)
    rows = sync_rows(after)
    assert all(v["state"] == "ok" and v["error"] is None and v["fetched_at"] for v in rows.values())
    assert rows["blitz"]["query"]["patch"] == "16.24" and rows["academy"]["academy_updated"] == "2026-12-12"
    assert rows["opgg"]["patch"] == "19.1c" and rows["opgg"]["updated"] and rows["opgg"]["fetched_at"] == stamp
    assert obj.monitor is None and not after["live_enabled"]


def test_a_same_day_academy_change_only_signals_when_the_cached_sheets_change(panel, monkeypatch):
    day = "2026-12-12"
    current = Sheets("19", meta={"updated": day, "academy_updated": day}, comps=[Comp("test", name="旧")])
    monkeypatch.setattr(cli, "SheetsCache", lambda key: SimpleNamespace(get=lambda: current))
    obj, client = panel()
    old = state(client)
    version = obj.hub.version
    # No mtime or date in the displayed heading changes. Only the cache's actual data differs.
    current = Sheets("19", meta=dict(current.meta), comps=[Comp("test", name="新")])
    deadline = time.monotonic() + 3
    while obj.hub.version == version and time.monotonic() < deadline:
        time.sleep(0.02)
    new = state(client)
    assert new["set"] == old["set"]
    assert old["sheets_sync"]["revision"] != new["sheets_sync"]["revision"]
    assert "新" in client.get("/api/sheets").text


def test_failed_manual_public_downloads_keep_every_good_snapshot_and_never_consult_game_data(panel, monkeypatch):
    fetched = time.time() - 120
    monkeypatch.setattr(extstats, "load_bundle", lambda key: {"fetched_at": fetched, "comps": []})
    monkeypatch.setattr(blitz, "load_blitz", lambda key: {"fetched_at": fetched, "comps": []})
    monkeypatch.setattr(importers, "last_checked", lambda key: fetched)
    monkeypatch.setattr(collab, "load_collab", lambda key: {"set_key": key, "groups": [{"no": 1, "units": ["u"]}], "fetched_at": fetched})
    obj, client = panel()
    saved = (obj.bundle, obj.blitz, obj.collab_groups, obj.get_sheets())

    def fail(*a, **kw):
        raise OSError("offline")

    for mod, name in ((extstats, "sync_metatft"), (blitz, "sync_blitz"), (importers, "refresh_academy"), (collab, "sync_collab")):
        monkeypatch.setattr(mod, name, fail)
    obj.refresh_now()
    wait_refresh(obj)
    assert saved == (obj.bundle, obj.blitz, obj.collab_groups, obj.get_sheets())
    for row in sync_rows(state(client)).values():
        assert row["state"] == "error" and "offline" in row["error"] and row["fetched_at"] == fetched
    assert obj.monitor is None


def test_the_first_usable_blitz_is_relinked_when_metatft_finishes_later(panel, monkeypatch):
    monkeypatch.setattr(extstats, "load_bundle", lambda key: {"source": "metatft-pbe", "fetched_at": time.time(), "comps": []})
    monkeypatch.setattr(blitz, "load_blitz", lambda key: {"fetched_at": time.time(), "comps": [{"units": [{"id": "x"}]}]})
    obj, _ = panel()
    before = obj.blitz
    assert obj.bundle is None and before["comps"][0]["metatft"] is None  # no PBE stats on the live channel
    meta = {"fetched_at": time.time(), "comps": [{"id": "m", "units": ["x"], "games": 100}]}
    monkeypatch.setattr(extstats, "sync_metatft", lambda *a, **kw: {"bundle": meta, "counts": {}})
    obj._refresh_bundle(0)
    assert obj.blitz["metatft_linked"] == 1 and obj.blitz["comps"][0]["metatft"]["id"] == "m"
    assert before["comps"][0]["metatft"] is None  # an in-flight page keeps its original snapshot


def test_off_joins_the_capture_thread_and_closes_the_grabber_and_strip(panel, monkeypatch):
    entered, closed, hidden = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(live, "OcrEngine", lambda **kw: SimpleNamespace(warm_up=lambda: None))
    monkeypatch.setattr(live, "ClientLog", lambda: object())
    monkeypatch.setattr(live, "GameRecorder", lambda **kw: object())
    monkeypatch.setattr(live, "open_capture", lambda *a, **kw: SimpleNamespace(close=closed.set))
    monkeypatch.setattr(live, "open_autocheck", lambda *a, **kw: None)
    monkeypatch.setattr(live.LiveMonitor, "backfill_games", lambda self: None)
    monkeypatch.setattr(live.LiveMonitor, "load_icons", lambda self: None)
    monkeypatch.setattr(cli, "_strip_for_live", lambda *args: SimpleNamespace(shutdown=hidden.set))

    def step(self, grabber):
        entered.set()
        self._stop.wait(3)

    monkeypatch.setattr(live.LiveMonitor, "_step", step)
    obj, client = panel()
    assert mode(client, True).is_success and entered.wait(2)
    monitor = obj.monitor
    assert monitor.running and state(client)["live_enabled"]
    assert mode(client, False).is_success
    assert not monitor.running and closed.is_set() and hidden.is_set() and obj.monitor is None


def test_tray_selftest_does_not_run_game_or_screen_checks(tmp_path, monkeypatch):
    for name in ("check_game", "check_capture", "check_ocr"):
        monkeypatch.setattr(doctor, name, forbidden)
    monkeypatch.setattr(desktop, "strip_check", forbidden)
    monkeypatch.setattr(desktop, "capture_check", forbidden)
    monkeypatch.setattr(desktop, "selftest_port", lambda cfg: (8770, False, ""))
    monkeypatch.setattr(doctor, "check_port", lambda cfg: doctor.Row("面板端口", doctor.OK, ""))
    monkeypatch.setattr(config, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(desktop, "no_ver_command", lambda: None)
    desktop.main(["--selftest", "--no-open"])
    assert "未探测游戏窗口" in (tmp_path / "selftest.txt").read_text(encoding="utf-8-sig")


def test_off_releases_the_strip_exit_hook_and_its_monitor(panel, monkeypatch):
    # Construct a controller only. No show(), worker, window, Edge discovery or game probe.
    monkeypatch.setattr(cli, "_strip_for_live", lambda *args: stripwin.StripController("fake", {}, edge="fake"))
    monkeypatch.setattr(live, "LiveMonitor", FakeMonitor)
    obj, client = panel()
    assert mode(client, True).is_success
    obj.monitor.strip.on_event = obj.monitor.republish
    ref = weakref.ref(obj.monitor)
    assert mode(client, False).is_success
    gc.collect()
    assert ref() is None


@pytest.mark.skipif(sys.platform != "win32", reason="the manual strip is Windows only")
@pytest.mark.parametrize("source", ["demo", "live", "off"])
def test_manual_strip_respects_the_mode_of_its_panel(monkeypatch, source):
    import contextlib
    import io
    import urllib.error
    import urllib.request

    asked = []

    def get(url, timeout):
        asked.append(url)
        if source == "off" or url.endswith("/controls"):
            raise urllib.error.HTTPError(url, 409, "off", {}, None)
        reply = io.BytesIO(b"<")
        reply.headers = {"X-Cloudpeak-Mode": source}
        return contextlib.closing(reply)

    closed = []
    ctl = SimpleNamespace(edge="fake", window=SimpleNamespace(target=(), alive=lambda: source == "live"),
                          small_text=lambda: None, show=lambda *args: None, shutdown=lambda: closed.append(True))
    monkeypatch.setattr(urllib.request, "urlopen", get)
    monkeypatch.setattr(stripwin, "open_strip", forbidden if source == "off" else lambda: None)
    monkeypatch.setattr(winutil, "find_game_window", forbidden if source != "live" else lambda *args: None)
    monkeypatch.setattr(stripwin, "StripController", lambda *a, **kw: ctl)
    monkeypatch.setattr(cli, "load_config", lambda: copy.deepcopy(DEFAULTS))
    args = ["strip", "open", "--seconds", "1"]
    if source == "off":
        with pytest.raises(SystemExit):
            cli.main(args)
        assert not closed
    else:
        cli.main(args)
        assert closed == [True]
        assert any(url.endswith("/controls") for url in asked) is (source == "live")

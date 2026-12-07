"""The suite is offline: conftest's session guard refuses every lookup or connect that leaves this machine, and
the monitors the tests build start none of their background refreshes (refresh_hours 0 = off)."""
import socket
import time
import urllib.request

import pytest


@pytest.mark.network_guard
def test_a_fetch_of_an_outside_host_is_refused_before_any_packet():
    with pytest.raises(RuntimeError, match="must not reach the network"):
        urllib.request.urlopen("https://example.invalid/api", timeout=1)
    with pytest.raises(RuntimeError, match="must not reach the network"):
        socket.create_connection(("192.0.2.1", 443), timeout=1)


@pytest.mark.network_guard
def test_the_sheets_refresh_of_the_live_monitor_cannot_fetch(tmp_path):
    """importers.refresh_academy with its default fetch (what live.check_sheets runs on a timer) fails on the guard
    and writes neither its state file nor the lists."""
    from cloudpeak import importers
    from cloudpeak.models import SetData

    state_dir, sheets_dir, imported = tmp_path / "state", tmp_path / "sheets", tmp_path / "imported"
    setdata = SetData(set_key="99", patch="t")
    with pytest.raises(Exception, match="must not reach the network"):
        importers.refresh_academy(setdata, 0.0, directory=sheets_dir, imported=imported, state_dir=state_dir, log=lambda m: None)
    for folder in (state_dir, sheets_dir, imported):
        assert not folder.exists() or not any(folder.iterdir())


def test_loopback_stays_reachable():
    assert socket.getaddrinfo("127.0.0.1", 80)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=2):
            pass


def test_a_monitor_refreshes_each_source_by_its_refresh_hours_and_never_at_zero(tmp_path, monkeypatch):
    import cloudpeak.blitz as blitz
    import cloudpeak.collab as collab
    import cloudpeak.extstats as ext
    import cloudpeak.importers as importers

    from test_games_live import make_monitor

    calls = []
    monkeypatch.setattr(ext, "load_bundle", lambda set_key, cache_dir=None: None)
    monkeypatch.setattr(ext, "sync_metatft", lambda *a, **k: calls.append("metatft") or {"bundle": {"comps": [], "fetched_at": time.time()}, "counts": {}})
    monkeypatch.setattr(blitz, "load_blitz", lambda set_key, cache_dir=None: None)
    monkeypatch.setattr(blitz, "sync_blitz", lambda *a, **k: calls.append("blitz") or {"comps": [], "query": {}, "metatft_linked": 0, "note": ""})
    monkeypatch.setattr(importers, "last_checked", lambda set_key, state_dir=None: 0.0)
    monkeypatch.setattr(importers, "refresh_academy", lambda *a, **k: calls.append("academy"))
    monkeypatch.setattr(collab, "load_collab", lambda set_key, cache_dir=None: None)
    monkeypatch.setattr(collab, "sync_collab", lambda *a, **k: calls.append("collab") or {"set_key": "19", "groups": [{"no": 1, "units": ["x"]}]})
    mon, _ = make_monitor(tmp_path, monkeypatch)
    assert [mon.cfg[k]["refresh_hours"] for k in ("ext", "blitz", "sheets", "collab")] == [0, 0, 0, 0]  # the suite's defaults (conftest)
    mon.load_stats_bundle(), mon.load_blitz_bundle(), mon.check_sheets(), mon.load_collab_bundle()
    assert mon._bundle_thread is None and mon._blitz_thread is None and mon._sheets_thread is None and mon._collab_thread is None
    assert calls == []
    for source in ("ext", "blitz", "sheets", "collab"):
        mon.cfg[source]["refresh_hours"] = 6
    mon.load_stats_bundle(), mon.load_blitz_bundle(), mon.check_sheets(), mon.load_collab_bundle()
    for thread in (mon._bundle_thread, mon._blitz_thread, mon._sheets_thread, mon._collab_thread):
        thread.join(5)
    assert sorted(calls) == ["academy", "blitz", "collab", "metatft"]
    assert mon._sync["state"] == mon._blitz_sync["state"] == mon._sheets_sync["state"] == mon._collab_sync["state"] == "ok"

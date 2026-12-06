"""Champion portraits in the icon sync. All export paths and files are synthetic."""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

import cloudpeak.vision as V

# Export paths in the shapes the Set 19 PBE export uses (read 2026-11-26), for made-up units.
LISTING = "\n".join([
    "tft/plugins/gamefeatures/set_19/content/champions/alpha/ui/t_19_alpha_teamplanner_portrait.png",
    "tft/plugins/gamefeatures/set_19/content/champions/alpha/ui/t_19_alpha_mobile.png",
    "tft/plugins/gamefeatures/set_19/content/champions/alpha/ui/t_19_alpha_formb_teamplanner_portrait.png",
    "tft/plugins/gamefeatures/set_19/content/champions/beta_kda/ui/t_set19_beta_teamplanner_256x256.png",
    "tft/plugins/gamefeatures/set_19/content/champions/beta_kda/ui/t_set19_beta_portrait_128x128.png",
    "tft/plugins/gamefeatures/set_19/content/champions/gamma_/ui/t_19_gamma_teamplanner_portrait.png",
    "tft/plugins/gamefeatures/set_19/content/champions/delta/ui/t_set19_deltaf2_teamplanner_256x256.png",
    "tft/plugins/gamefeatures/set_19/content/champions/delta/ui/t_set19_deltaf1_teamplanner_256x256.png",
    "assets/characters/tft19_omega/hud/tft19_omega_square.tft_set19.png",
    "tft/plugins/item/component_bfsword/t_component_bfsword.png",
    "tft/plugins/gamefeatures/set_18/content/champions/epsilon/ui/t_18_epsilon_teamplanner_portrait.png",
    "tft/plugins/gamefeatures/ui_shared/content/textures/icons/t_icon_coins.png",
    "tft/plugins/gamefeatures/ui_shared/content/textures/icons/t_icon_swords.png",
])
UNITS = [
    {"apiName": "DA_Alpha19", "name": "Alpha"},
    {"apiName": "DA_BetaKDA19", "name": "Beta"},  # folder beta_kda: matched by the id, not the name
    {"apiName": "DA_19_Gamma", "name": "Gamma"},  # "19_" in front, folder with a trailing "_"
    {"apiName": "DA_Delta19_Indie", "name": "Delta", "assetNames": ["DA_DeltaIndie19"]},  # by name; f1 before f2
    {"apiName": "TFT19_Omega", "characterName": "TFT19_Omega", "name": "Omega"},  # older layout: <character>_square
    {"apiName": "DA_Epsilon19", "name": "Epsilon"},  # only a set 18 portrait: none
    {"apiName": "DA_Summon19", "name": "Summon"},
]


def png(size):
    return cv2.imencode(".png", np.full((size, size, 3), 120, np.uint8))[1].tobytes()


@pytest.fixture(autouse=True)
def _no_proxy_settings(monkeypatch):
    """The machine's own proxy settings do not decide these tests (the sync asks urllib for them)."""
    monkeypatch.setattr(V.urllib.request, "getproxies", lambda: {})


def test_champion_portraits_are_found_by_folder_and_name():
    found, missing = V.champion_portraits(UNITS, LISTING.splitlines(), "19")
    tail = {k: v.rsplit("/", 1)[-1] for k, v in found.items()}
    assert tail == {
        "DA_Alpha19": "t_19_alpha_teamplanner_portrait.png",  # the exact base name beats the form variant
        "DA_BetaKDA19": "t_set19_beta_teamplanner_256x256.png",  # 256 px Team Planner before the 128 px portrait
        "DA_19_Gamma": "t_19_gamma_teamplanner_portrait.png",
        "DA_Delta19_Indie": "t_set19_deltaf1_teamplanner_256x256.png",
        "TFT19_Omega": "tft19_omega_square.tft_set19.png",
    }
    assert missing == ["DA_Epsilon19", "DA_Summon19"]


def test_sync_icons_caches_champion_portraits_small(tmp_path):
    lookup = {"items": [{"apiName": "DA_Component_BFSword", "icon": "T_Component_BFSword"}], "augments": [], "armory_items": [],
              "units": UNITS}
    asked = []

    def get(url):
        asked.append(url)
        if "metatft" in url:
            return json.dumps(lookup).encode()
        if url.endswith("files.exported.txt"):
            return LISTING.encode()
        return png(256 if "256x256" in url else 128)

    logs = []
    idx = V.sync_icons(directory=tmp_path, get=get, log=logs.append)
    assert set(idx["champions"]) == {"DA_Alpha19", "DA_BetaKDA19", "DA_19_Gamma", "DA_Delta19_Indie", "TFT19_Omega"}
    assert idx["champions"]["DA_Alpha19"] == "champions/DA_Alpha19.png" and idx["items"] == {"DA_Component_BFSword": "items/DA_Component_BFSword.png"}
    assert "英雄头像：5 个，导出里没有头像的英雄 2 个" in logs
    stored = cv2.imdecode(np.fromfile(str(tmp_path / "champions" / "DA_BetaKDA19.png"), np.uint8), cv2.IMREAD_UNCHANGED)
    assert stored.shape[:2] == (V.CHAMPION_ICON_PX, V.CHAMPION_ICON_PX)  # 256 px scaled down
    assert json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))["champions"]["TFT19_Omega"] == "champions/TFT19_Omega.png"
    assert V.lacking(idx) == {} and set(idx["missing"]) == set(V.SYNC_KINDS)  # everything the export has was fetched
    n = len(asked)
    V.sync_icons(directory=tmp_path, get=get, log=logs.append)
    assert len(asked) == n + 2  # portraits already there are not fetched again


def test_the_hud_icons_are_fetched_as_they_are_and_one_the_export_lacks_counts_as_not_fetched(tmp_path):
    """The gold coin's template is built from the client's coin icon, which the sync stores unchanged (not
    shrunk like a portrait) under hud/; an export without it leaves the gold unread, so it is said."""
    lookup = {"items": [], "augments": [], "armory_items": [], "units": []}
    icon = cv2.imencode(".png", np.dstack([np.full((128, 128, 3), 255, np.uint8), np.eye(128, dtype=np.uint8) * 255]))[1].tobytes()

    def get_from(listing):
        def get(url):
            if "metatft" in url:
                return json.dumps(lookup).encode()
            if url.endswith("files.exported.txt"):
                return listing.encode()
            assert url.endswith(("/ui_shared/content/textures/icons/t_icon_coins.png", "/ui_shared/content/textures/icons/t_icon_swords.png")), url
            return icon
        return get

    idx = V.sync_icons(directory=tmp_path, get=get_from(LISTING), log=lambda m: None)
    assert idx["hud"] == {"coins": "hud/coins.png", "swords": "hud/swords.png"} and V.lacking(idx) == {}
    assert (tmp_path / "hud" / "coins.png").read_bytes() == icon
    assert V.hud_icon("coins", tmp_path).shape == (128, 128, 4) and V.hud_icon("not_an_icon", tmp_path) is None
    (tmp_path / "hud" / "coins.png").unlink()
    without = "\n".join(p for p in LISTING.splitlines() if "t_icon_coins" not in p)
    logs = []
    idx = V.sync_icons(directory=tmp_path, get=get_from(without), log=logs.append)
    assert idx["hud"] == {"swords": "hud/swords.png"} and V.lacking(idx) == {"hud": 1} and V.lacking_text(V.lacking(idx)) == "界面图标 1"
    assert idx["missing"]["hud"] == ["coins"]
    assert "界面图标：1 个图标，导出里没有的 1 个" in logs


def test_icons_sync_command_reports_champions(monkeypatch, capsys):
    from cloudpeak import cli

    index = {"items": {"a": 1}, "augments": {}, "armory_items": {}, "champions": {"x": 1, "y": 2}}
    monkeypatch.setattr(V, "sync_icons", lambda set_key, channel, log=print: index)
    cli.main(["icons", "sync", "--set", "19", "--channel", "pbe"])
    out = capsys.readouterr().out
    assert "champions 2" in out
    # the opening line names the HUD icons too: without them no gold and no opponent mark are read
    assert "英雄头像和读金币、对手标记用的界面图标" in out.splitlines()[0]
    # files that did not download: said with how many of what, and the command's exit status is 1
    index["missing"] = {"items": ["b", "c", "d"], "augments": [], "armory_items": [], "champions": ["z"]}
    with pytest.raises(SystemExit) as done:
        cli.main(["icons", "sync", "--set", "19", "--channel", "pbe"])
    got = capsys.readouterr()
    assert done.value.code == 1 and "有 4 个图标没下到（装备 3，英雄头像 1）" in got.err and "完成" not in got.out


# ------------------------------------------------------------------ how the files are fetched


class _Site:
    """A loopback HTTP/1.1 site (it keeps connections open) that counts the connections and the requests it gets."""

    def __init__(self, files):
        import http.server
        import threading

        site = self
        self.files, self.connections, self.paths, self.lock = files, 0, [], threading.Lock()

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                with site.lock:
                    site.connections += 1

            def do_GET(self):
                with site.lock:
                    site.paths.append(self.path)
                body = site.files.get(self.path)
                self.send_response(200 if body is not None else 404)
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _site_of(n, monkeypatch, lack=()):
    """A site with ``n`` item icons (those in ``lack`` listed but not served) and the module pointed at it."""
    lookup = {"items": [{"apiName": f"DA_I{i}", "icon": f"T_I{i}"} for i in range(n)], "augments": [], "armory_items": [], "units": []}
    files = {"/lookup-19-pbe.json": json.dumps(lookup).encode(),
             "/tft/pbe/cdragon/files.exported.txt": "\n".join(f"tft/plugins/item/i{i}/t_i{i}.png" for i in range(n)).encode()}
    files.update({f"/tft/pbe/tft/plugins/item/i{i}/t_i{i}.png": png(8) for i in range(n) if i not in lack})
    site = _Site(files)
    monkeypatch.setattr(V, "METATFT_LOOKUP", site.url + "/lookup-{set}-{channel}.json")
    monkeypatch.setattr(V, "CDRAGON_BASE", site.url + "/tft/{channel}/")
    monkeypatch.setattr(V, "CDRAGON_FILES", site.url + "/tft/{channel}/cdragon/files.exported.txt")
    return site


def test_the_sync_fetches_in_parallel_over_connections_it_keeps_open_and_says_how_far_it_is(tmp_path, monkeypatch):
    n = 60
    site = _site_of(n, monkeypatch, lack={7})
    try:
        logs = []
        idx = V.sync_icons(directory=tmp_path, kinds=("items",), log=logs.append, progress_s=0.0)
        assert len(idx["items"]) == n - 1 and "DA_I7" not in idx["items"]  # the one the site does not have: said, not stored
        assert idx["missing"] == {"items": ["DA_I7"]} and V.lacking(idx) == {"items": 1}  # and counted as not fetched
        assert json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))["missing"] == {"items": ["DA_I7"]}
        assert len(site.paths) == n + 2  # the lookup, the listing and one request a file
        # the caller's connection for the two lists and at most one per worker: 62 requests over at most 7 connections
        assert 2 <= site.connections <= V.SYNC_WORKERS + 1
        text = "\n".join(logs)
        assert f"要下载 {n} 个图标文件（已有 0 个），同时 {V.SYNC_WORKERS} 个连接" in text
        assert f"图标 {n}/{n}（1 个没下到）" in text and sum(m.startswith("  图标 ") for m in logs) == n  # a line a file at progress_s 0
        assert any(m.startswith("icon DA_I7: ") and "404" in m for m in logs) and "装备：59 个图标，导出里没有的 0 个" in logs
        assert not list(tmp_path.rglob("*.part")) and len(list((tmp_path / "items").glob("*.png"))) == n - 1
        # again: only what is missing is asked for
        before = len(site.paths)
        V.sync_icons(directory=tmp_path, kinds=("items",), log=logs.append)
        assert len(site.paths) == before + 3 and "要下载 1 个图标文件（已有 59 个）" in "\n".join(logs)
    finally:
        site.close()


def test_a_connection_the_site_dropped_is_opened_again_and_an_error_status_is_an_http_error(monkeypatch):
    import urllib.error

    import pytest

    site = _site_of(2, monkeypatch)
    try:
        get = V.KeepAlive(timeout=5)
        url = site.url + "/tft/pbe/tft/plugins/item/i0/t_i0.png"
        assert get(url) == png(8) and get(url) == png(8) and (get.opened, get.requests, site.connections) == (1, 2, 1)
        get._local.conns[("http", site.url[7:])].sock.close()  # the site hung up while the connection idled
        assert get(url) == png(8) and get.opened == 1 and site.connections == 2
        with pytest.raises(urllib.error.HTTPError) as err:
            get(site.url + "/nowhere.png")
        assert err.value.code == 404
        get.close()
    finally:
        site.close()


def test_where_the_way_out_is_a_proxy_the_files_are_asked_through_urllib_which_uses_it(tmp_path, monkeypatch):
    """The kept-open connections went straight to the host: on a machine that reaches the internet only through
    its proxy the icon step failed while the four steps before it (urllib) worked."""
    site = _site_of(3, monkeypatch)
    try:
        through = []
        plain = V.urllib.request.build_opener(V.urllib.request.ProxyHandler({}))  # urllib's request; no proxy runs in the suite
        monkeypatch.setattr(V, "_get", lambda url, timeout=60.0: through.append(url) or plain.open(url, timeout=timeout).read())
        monkeypatch.setattr(V.urllib.request, "getproxies", lambda: {"http": "http://someone:secret@proxy.example.invalid:7890"})
        exempt = []
        monkeypatch.setattr(V.urllib.request, "proxy_bypass", lambda host: host in exempt)
        keep_alive = V.KeepAlive
        get = keep_alive(timeout=5)
        url = site.url + "/tft/pbe/tft/plugins/item/i0/t_i0.png"
        assert get.proxy_of(url) == "proxy.example.invalid:7890"  # said without the credentials
        assert get(url) == png(8) and through == [url] and get.opened == 0  # urllib's request, no connection of its own
        logs = []
        monkeypatch.setattr(V, "KeepAlive", lambda: get)
        V.sync_icons(directory=tmp_path, kinds=("items",), log=logs.append)
        assert len(through) == 1 + 2 + 3 and get.opened == 0  # the two lists and every file
        assert "要下载 3 个图标文件（已有 0 个），同时 6 个连接，经代理 proxy.example.invalid:7890（每个文件新开一个连接，比直连慢） …" in "\n".join(logs)
        # a host the settings exempt from the proxy (no_proxy, the system's bypass list) is asked directly, connection kept
        exempt.append(site.url[7:])
        direct = keep_alive(timeout=5)
        assert direct.proxy_of(url) is None and direct(url) == png(8) and direct(url) == png(8) and direct.opened == 1 and len(through) == 6
        direct.close()
    finally:
        site.close()


def test_an_id_the_lookup_lists_twice_is_fetched_once_and_a_file_that_cannot_be_written_is_that_icons_alone(tmp_path, monkeypatch):
    """Found on the first real run of the parallel sync: two workers wrote one file and Windows refused the second
    rename, which ended the whole sync."""
    import os

    lookup = {"items": [{"apiName": "DA_Twice", "icon": "T_Twice"}, {"apiName": "DA_Twice", "icon": "T_Twice"},
                        {"apiName": "DA_Held", "icon": "T_Held"}, {"apiName": "DA_Busy", "icon": "T_Busy"}],
              "augments": [], "armory_items": [], "units": []}
    listing = "\n".join(f"tft/plugins/item/x/t_{n}.png" for n in ("twice", "held", "busy"))
    asked = []

    def get(url):
        asked.append(url)
        return json.dumps(lookup).encode() if "metatft" in url else (listing.encode() if url.endswith(".txt") else png(8))

    real, tries = os.replace, []

    def replace(src, dst):
        name = Path(dst).name
        tries.append(name)
        if name == "DA_Held.png" or (name == "DA_Busy.png" and tries.count(name) < 3):
            raise PermissionError(5, "拒绝访问。")  # held for good / let go at the third try
        return real(src, dst)

    monkeypatch.setattr(V.os, "replace", replace)
    monkeypatch.setattr(V.time, "sleep", lambda s: None)
    logs = []
    idx = V.sync_icons(directory=tmp_path, kinds=("items",), get=get, log=logs.append)
    assert sum(u.endswith("t_twice.png") for u in asked) == 1 and "要下载 3 个图标文件（已有 0 个）" in "\n".join(logs)
    assert sorted(idx["items"]) == ["DA_Busy", "DA_Twice"] and tries.count("DA_Busy.png") == 3 and tries.count("DA_Held.png") == 5
    assert any(m.startswith("icon DA_Held: ") for m in logs) and "图标 3/3（1 个没下到）" in "\n".join(logs)
    assert not list(tmp_path.rglob("*.part"))  # the part of the file that could not be put in place is removed


def test_a_sync_whose_every_file_fails_names_the_first_few_and_counts_the_rest(tmp_path):
    """The listing came and then the site could not be reached: every icon failed with the same reason, a line each
    (about 650 on a real sync). The first few are named with their reason, the rest are one line with their number."""
    import urllib.error

    n = 12
    lookup = {"items": [{"apiName": f"DA_I{i}", "icon": f"T_I{i}"} for i in range(n)], "augments": [], "armory_items": [], "units": []}
    listing = "\n".join(f"tft/plugins/item/x/t_i{i}.png" for i in range(n))

    def get(url):
        if "metatft" in url:
            return json.dumps(lookup).encode()
        if url.endswith(".txt"):
            return listing.encode()
        raise urllib.error.URLError("no way out")

    logs = []
    idx = V.sync_icons(directory=tmp_path, kinds=("items",), get=get, log=logs.append)
    named = [m for m in logs if m.startswith("icon DA_I")]
    assert len(named) == V.SYNC_ERRORS_SHOWN == 5 and all("no way out" in m for m in named)
    assert logs.count(f"  另有 {n - 5} 个图标也没下到（原因只列出前 5 个）") == 1
    assert f"图标 {n}/{n}（{n} 个没下到）" in "\n".join(logs) and len(idx["missing"]["items"]) == n and idx["items"] == {}
    # a few failures are all named, with no count line
    few = []
    V.sync_icons(directory=tmp_path / "few", kinds=("items",), log=few.append,
                 get=lambda url: get(url) if "metatft" in url or url.endswith(".txt") or url.endswith(("t_i0.png", "t_i1.png")) else png(8))
    assert sum(m.startswith("icon DA_I") for m in few) == 2 and not any("另有" in m for m in few)


def test_an_interrupted_sync_leaves_whole_files_and_an_index_of_them(tmp_path):
    lookup = {"items": [{"apiName": f"DA_I{i}", "icon": f"T_I{i}"} for i in range(6)], "augments": [], "armory_items": [], "units": []}
    listing = "\n".join(f"tft/plugins/item/i{i}/t_i{i}.png" for i in range(6))

    def get(url):
        if "metatft" in url:
            return json.dumps(lookup).encode()
        if url.endswith("files.exported.txt"):
            return listing.encode()
        if url.endswith("t_i3.png"):
            raise KeyboardInterrupt  # Ctrl+C while the fourth file downloads
        return png(8)

    try:
        V.sync_icons(directory=tmp_path, kinds=("items",), get=get, log=lambda m: None, workers=1)
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("the interrupt was swallowed")
    index = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    on_disk = sorted(p.stem for p in (tmp_path / "items").glob("*.png"))
    # the files before it are there, it is not, and the index lists exactly the files on disk (a file after it may have landed)
    assert {"DA_I0", "DA_I1", "DA_I2"} <= set(on_disk) and "DA_I3" not in on_disk
    assert sorted(index["items"]) == on_disk and not list(tmp_path.rglob("*.part"))
    assert sorted(index["missing"]["items"] + on_disk) == [f"DA_I{i}" for i in range(6)]  # what is still to fetch is known


def test_a_part_file_of_a_sync_that_was_killed_is_removed_by_the_next_one(tmp_path):
    """Part files carry the id of the thread that wrote them: no later sync would write over one."""
    (tmp_path / "items").mkdir()
    stale = [tmp_path / "items" / "DA_Old.png.4242.part", tmp_path / "index.json.4242.part"]
    for path in stale:
        path.write_bytes(b"half a file")
    V.sync_icons(directory=tmp_path, kinds=("items",), get=lambda url: b"{}" if "metatft" in url else b"", log=lambda m: None)
    assert not any(path.exists() for path in stale) and (tmp_path / "index.json").exists()

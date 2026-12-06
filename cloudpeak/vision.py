"""Screen readers beyond the HUD numbers: who you may fight next, the item bench, the augments
you picked, and the armory choice.

Every reader takes one BGR frame of the standalone client (16:9, any size: positions are
fractions of the frame, measured on the zh_CN client at 1080p) and returns
``{"value": ..., "confidence": float 0..1, "source": "screen", ...}``; ``value`` is None when the
thing is not on screen. Readers are pure: icon templates are loaded once by the caller
(``load_icons``) and passed in.

What is on screen (checked on the 1080p frames in logs/frames, one game, 2026-11-21):

* Next opponents: in the player list on the right, every player you may fight in the coming
  round carries a small crossed-swords mark under their HP. Three players with seven others
  alive, fewer as players die, one when one is left, none before a creep round (3-7, 4-7).
  Riot added this in TFT patch 12.4: "Opponents you have yet to fight during your current stage
  will have an icon by their Tactician in the UI indicating they may be your next opponent"
  (https://teamfighttactics.leagueoflegends.com/en-gb/news/game-updates/teamfight-tactics-patch-12-4-notes/,
  read 2026-11-24). The client shows candidates, never the one opponent: neither does this reader.
* Item bench: ten square slots in a column at the left screen edge, top to bottom.
* Picked augments: a dark box above the board's top-left corner with one icon per augment taken.
* Armory: a bottom panel titled "选择一个" with one card per option and the option's name under it.

Icons come from CommunityDragon's export of the TFT client (``sync_icons``), cached under
data/ext/icons (not in git). The same sync also caches the champions' square portraits
(data/ext/icons/champions), which no reader compares with: the panel shows them (server route
``/api/icon/{kind}/{id}``), and the HUD's own icons the HUD readers build their templates from
(data/ext/icons/hud: ``HUD_ICONS``). The repository holds no image taken from the game.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np

from .config import DATA_DIR
from .models import OcrLine

ICON_DIR = DATA_DIR / "ext" / "icons"
CDRAGON_BASE = "https://explore.communitydragon.org/tft/{channel}/"
CDRAGON_FILES = CDRAGON_BASE + "cdragon/files.exported.txt"
METATFT_LOOKUP = "https://data.metatft.com/lookups/TFTSet{set}_{channel}_en_us.json"  # same source as setdata.METATFT_URL
USER_AGENT = "cloudpeak-coach/0.1 (personal reference tool)"
ICON_KINDS = ("items", "augments", "armory_items")  # the ones the screen readers compare with
CHAMPION_KIND = "champions"  # panel-only: square portraits by set-data champion id
# The HUD's own icons, by key -> file name in the export. They are white silhouettes in the client's shared
# UI textures (tft/plugins/gamefeatures/ui_shared/content/textures/icons/, 128 x 128, read 2026-11-27) that the
# game tints and shrinks; the readers turn them into templates (``perceive.coin_template``). Stored as fetched
# under data/ext/icons/hud/<key>.png.
HUD_KIND = "hud"
HUD_ICONS = {
    "coins": "t_icon_coins.png",  # the gold coin beside the gold counter (perceive.HudReader.coin_score)
    "swords": "t_icon_swords.png",  # the next-opponent mark in the player list (read_opponent_marks)
}
HUD_NEEDED_FOR = {"coins": "金币", "swords": "对手标记"}  # the reading that is not made without the icon, as the player reads it
SYNC_KINDS = ICON_KINDS + (CHAMPION_KIND, HUD_KIND)
KIND_NAMES = {"items": "装备", "augments": "海克斯", "armory_items": "军械库", CHAMPION_KIND: "英雄头像", HUD_KIND: "界面图标"}  # as the player reads them
# Square portraits in the export, best first. Set 19 (PBE, export read 2026-11-26) keeps them under
# .../set_19/content/champions/<folder>/ui/: "t_19_nasus_teamplanner_portrait.png" (128x128) for 91
# units, "t_set19_akali_teamplanner_256x256.png" / "..._portrait_128x128.png" for the Akalis,
# Seraphine and Vayne, one misspelt "t_sona19_base_teamplannerportait.png". Older sets keep a
# "<character>_square.tft_set<N>.png" under assets/characters/<character>/hud/.
PORTRAIT_SUFFIXES = ("_teamplanner_portrait.png", "_teamplannerportait.png", "_teamplanner_256x256.png", "_portrait_128x128.png")
# Portraits are stored at most this many pixels a side (larger ones are scaled down): the Team Planner
# portraits are 128 px (measured on t_19_nasus_teamplanner_portrait.png, 2026-11-26), 21 KB each.
CHAMPION_ICON_PX = 128
# Icon files fetched at once, each worker on a connection it keeps open: 6 is what a browser opens to one
# host over HTTP/1.1 (the same load on CommunityDragon as one person browsing its file explorer). The
# sync used to open a new connection for each of ~650 files, one after the other (10 min 48 s, measured
# 2026-11-27 on a fresh clone).
SYNC_WORKERS = 6
SYNC_PROGRESS_S = 2.0  # a progress line at most this often while files download
SOURCE = "screen"


# ------------------------------------------------------------------ icons (I/O, run by the caller)


def _get(url: str, timeout: float = 60.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


class KeepAlive:
    """``get(url) -> bytes`` over connections that stay open: one per calling thread and host, reused
    for every request that thread makes. A connection the server dropped is reopened once; a redirect
    is followed by a plain urllib request. Errors are urllib's (``URLError`` / ``HTTPError``).

    Where the way out is a proxy (the environment's ``*_proxy`` / ``no_proxy``, else the system's proxy
    settings, as urllib reads them) the connections here would go around it and, on a machine that
    reaches the internet only through it, fail while every other download of the tool works: such a
    host is asked through urllib instead, which uses the proxy (a connection a request; slower, but
    it arrives). ``proxy_of`` says which proxy that is."""

    def __init__(self, timeout: float = 60.0) -> None:
        self.timeout = timeout
        self.opened = 0  # connections made
        self.requests = 0  # requests answered
        self._local = threading.local()
        self._all: list[http.client.HTTPConnection] = []
        self._lock = threading.Lock()
        self._proxies: dict[tuple[str, str], str | None] = {}  # (scheme, host[:port]) -> its proxy, None: direct

    def proxy_of(self, url: str) -> str | None:
        """The proxy ("host:port", without any credentials) a request for ``url`` goes through; None: direct."""
        parts = urllib.parse.urlsplit(url)
        key = (parts.scheme, parts.netloc)
        if key not in self._proxies:
            try:
                proxy = urllib.request.getproxies().get(parts.scheme)
                if proxy and urllib.request.proxy_bypass(parts.netloc):
                    proxy = None
            except Exception:  # settings that cannot be read: let urllib decide, it is what worked before
                proxy = "?"
            if proxy and proxy != "?":
                proxy = (urllib.parse.urlsplit(proxy if "//" in proxy else "//" + proxy).netloc or proxy).rsplit("@", 1)[-1]
            self._proxies[key] = proxy or None
        return self._proxies[key]

    def _connection(self, scheme: str, netloc: str) -> http.client.HTTPConnection:
        conns = self._local.__dict__.setdefault("conns", {})
        conn = conns.get((scheme, netloc))
        if conn is None:
            cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
            conn = conns[(scheme, netloc)] = cls(netloc, timeout=self.timeout)
            with self._lock:
                self._all.append(conn)
                self.opened += 1
        return conn

    def __call__(self, url: str) -> bytes:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc or self.proxy_of(url):
            return _get(url, self.timeout)
        target = urllib.parse.quote(parts.path or "/", safe="/%") + ("?" + parts.query if parts.query else "")
        conn = self._connection(parts.scheme, parts.netloc)
        for attempt in (0, 1):
            try:
                conn.request("GET", target, headers={"User-Agent": USER_AGENT})
                response = conn.getresponse()
                body = response.read()
            except (http.client.HTTPException, OSError) as exc:  # an idle connection the server closed, a reset, a timeout
                conn.close()  # the next request on it connects again
                if attempt:
                    raise urllib.error.URLError(exc) from exc
                continue
            with self._lock:
                self.requests += 1
            if response.status == 200:
                return body
            if response.status in (301, 302, 303, 307, 308):
                return _get(url, self.timeout)
            raise urllib.error.HTTPError(url, response.status, response.reason, response.headers, None)
        raise urllib.error.URLError("unreachable")  # pragma: no cover

    def close(self) -> None:
        with self._lock:
            conns, self._all = self._all, []
        for conn in conns:
            conn.close()


def _token(text: Any) -> str:
    """Lower-case letters only ("DA_Akali_TrueDamage19" -> "daakalitruedamage"; use on stripped names)."""
    return re.sub(r"[^a-z]", "", str(text or "").lower())


def _champion_tokens(entry: dict[str, Any]) -> list[str]:
    """Names a lookup unit may be filed under in the export, most specific first: its ids without the
    "DA_" / "TFT19_" prefix and the set number ("DA_AkaliKDA19" -> "akalikda", "DA_19_Ahri" -> "ahri"),
    then its English name ("Kai'Sa" -> "kaisa")."""
    out: list[str] = []
    names = [entry.get("apiName"), entry.get("characterName"), *(entry.get("assetNames") or [])]
    for raw in names:
        if isinstance(raw, str):
            tok = _token(re.sub(r"^(?:DA|TFT\d*)_", "", raw))
            if tok and tok not in out:
                out.append(tok)
    for raw in (entry.get("en_name"), entry.get("name")):
        tok = _token(raw)
        if tok and tok not in out:
            out.append(tok)
    return out


def champion_portraits(units: Iterable[dict[str, Any]], listing: Iterable[str], set_key: str) -> tuple[dict[str, str], list[str]]:
    """Export path of each lookup unit's square portrait: ({apiName: path}, [apiNames without one]).

    Set 19 layout: a file ending in one of ``PORTRAIT_SUFFIXES`` under
    ``set_<N>/content/champions/<folder>/`` where the folder's letters are one of the unit's tokens
    (``_champion_tokens``); in a folder with several (Sona's forms, Seraphine's stages) the file named
    exactly ``t_<N>_<token>_teamplanner_portrait.png`` wins, else the first by suffix rank and name.
    Older sets: ``<apiName or characterName>_square.tft_set<N>.png``. Pure: no I/O."""
    marker = f"/set_{set_key}/content/champions/"
    by_folder: dict[str, list[str]] = {}
    squares: dict[str, str] = {}
    for path in listing:
        low = path.strip().lower()
        if not low.endswith(".png"):
            continue
        name = low.rsplit("/", 1)[-1]
        if name.endswith(f"_square.tft_set{set_key}.png"):
            squares.setdefault(name, path.strip())
        at = low.find(marker)
        if at >= 0 and name.endswith(PORTRAIT_SUFFIXES):
            folder = low[at + len(marker):].split("/", 1)[0]
            by_folder.setdefault(_token(folder), []).append(path.strip())

    def rank(path: str) -> tuple[int, str]:
        name = path.lower().rsplit("/", 1)[-1]
        return (next(i for i, s in enumerate(PORTRAIT_SUFFIXES) if name.endswith(s)), name)

    found: dict[str, str] = {}
    missing: list[str] = []
    for entry in units:
        api = entry.get("apiName") if isinstance(entry, dict) else None
        if not isinstance(api, str) or not api:
            continue
        hit = None
        for raw in (api, entry.get("characterName"), *(entry.get("assetNames") or [])):
            if isinstance(raw, str) and raw and (hit := squares.get(f"{raw.lower()}_square.tft_set{set_key}.png")):
                break
        if hit is None:
            for tok in _champion_tokens(entry):
                paths = by_folder.get(tok)
                if paths:
                    exact = [p for p in paths if p.lower().endswith(f"/t_{set_key}_{tok}_teamplanner_portrait.png")]
                    hit = exact[0] if exact else min(paths, key=rank)
                    break
        if hit is None:
            missing.append(api)
        else:
            found[api] = hit
    return found, missing


def _small_png(data: bytes, px: int = CHAMPION_ICON_PX) -> bytes:
    """``data`` scaled down to at most ``px`` a side (PNG); unchanged when small enough or not decodable."""
    try:
        import cv2

        img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if img is None or max(img.shape[:2]) <= px:
            return data
        scale = px / max(img.shape[:2])
        small = cv2.resize(img, (max(1, round(img.shape[1] * scale)), max(1, round(img.shape[0] * scale))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".png", small)
        return buf.tobytes() if ok else data
    except Exception:  # a portrait kept at full size beats no portrait
        return data


def _write_whole(target: Path, data: bytes) -> None:
    """``data`` as ``target``, never a part of it: a file that exists is complete (a sync killed while
    it writes leaves at most a ``.part`` file, named after its thread, which the next sync removes)."""
    part = target.with_name(f"{target.name}.{threading.get_ident()}.part")
    part.write_bytes(data)
    try:
        for attempt in range(5):
            try:
                os.replace(part, target)
                return
            except PermissionError:  # Windows: a virus scanner or another reader holds one of the two for a moment
                if attempt == 4:
                    raise
                time.sleep(0.2)
    finally:
        part.unlink(missing_ok=True)  # gone after the replace; removed when it failed


# Failed downloads said one by one; the rest are counted in one line. A sync whose every file fails (the site
# cannot be reached after the listing came) printed a line per file, about 650. The number is a matter of taste.
SYNC_ERRORS_SHOWN = 5


def _fetch_to(target: Path, url: str, get: Callable[[str], bytes], log: Callable[[str], None], shrink: bool = False) -> bool:
    """One icon into its file; True when it is there afterwards. A failed download or write is logged and
    is that icon's alone: the rest of the sync goes on."""
    if target.exists():
        return True
    try:
        data = get(url)
        _write_whole(target, _small_png(data) if shrink else data)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log(f"icon {target.stem}: {exc}")
        return target.exists()
    return True


def sync_icons(
    set_key: str = "19",
    channel: str = "pbe",
    directory: Path = ICON_DIR,
    kinds: Iterable[str] = SYNC_KINDS,
    get: Callable[[str], bytes] | None = None,
    log: Callable[[str], None] = print,
    workers: int = SYNC_WORKERS,
    progress_s: float = SYNC_PROGRESS_S,
) -> dict[str, Any]:
    """Download the icon of every item / augment / armory item into ``directory/<kind>/<id>.png``,
    and every champion's square portrait into ``directory/champions/<id>.png``.

    Texture names come from the MetaTFT lookup the set data is built from (``icon``:
    "T_Component_BFSword"); CommunityDragon's export lists where each texture sits
    (".../component_bfsword/t_component_bfsword.png"). Champions have no texture name there:
    ``champion_portraits`` finds theirs in the export by name. Files already present are kept; the
    missing ones are fetched by ``workers`` threads at once, each on a connection it keeps open
    (``KeepAlive``; ``get`` replaces it, e.g. in tests), with a progress line every ``progress_s``.
    Returns the index written to ``directory/index.json``: {kind: {id: relative path}} of the files
    on disk, and under "missing" {kind: [ids]} the icons the export has that are not on disk (a download
    that failed; ``lacking`` counts them) - also written when the sync is interrupted, so what was fetched
    is usable and what was not is known."""
    directory = Path(directory)
    session = KeepAlive() if get is None else None
    get = session if get is None else get
    try:
        lookup = json.loads(get(METATFT_LOOKUP.format(set=set_key, channel=channel)).decode("utf-8"))
        listing = get(CDRAGON_FILES.format(channel=channel)).decode("utf-8", errors="replace").splitlines()
        base = CDRAGON_BASE.format(channel=channel)
        by_name: dict[str, str] = {}
        for path in listing:
            if path.endswith(".png"):
                by_name.setdefault(path.rsplit("/", 1)[-1], path)
        # what to have: (kind, id, file, url, shrink) for every icon the export has, and what it lacks per kind
        wanted: list[tuple[str, str, Path, str, bool]] = []
        absent: dict[str, int] = {}
        unlisted: list[str] = []  # HUD icons the export does not have
        kinds = list(kinds)
        for kind in kinds:
            out = directory / kind
            out.mkdir(parents=True, exist_ok=True)
            for stale in (*out.glob("*.part"), *directory.glob("*.part")):  # of a sync that was killed while it wrote
                stale.unlink(missing_ok=True)
            if kind == CHAMPION_KIND:
                units = [u for u in lookup.get("units") or [] if isinstance(u, dict)]
                paths, missing_ids = champion_portraits(units, listing, set_key)
                wanted += [(kind, api, out / f"{api}.png", base + path, True) for api, path in paths.items()]
                absent[kind] = len(missing_ids)
                continue
            if kind == HUD_KIND:  # by file name: the client keeps them in one shared folder, not by set
                absent[kind] = 0
                for key, name in HUD_ICONS.items():
                    path = by_name.get(name)
                    if path is None:  # a HUD reader cannot work without its icon: counted as not fetched
                        absent[kind] += 1
                        unlisted.append(key)
                    else:
                        wanted.append((kind, key, out / f"{key}.png", base + path, False))
                continue
            absent[kind] = 0
            for entry in lookup.get(kind) or []:
                api, texture = entry.get("apiName"), entry.get("icon")
                if not api or not texture:
                    continue
                path = by_name.get(texture.lower() + ".png")
                if path is None:
                    absent[kind] += 1
                else:
                    wanted.append((kind, api, out / f"{api}.png", base + path, False))
        # one job a file: the lookup lists some ids twice, and two workers writing one file collide on Windows
        todo = list({job[2]: job for job in wanted if not job[2].exists()}.values())
        if todo:
            have = len({job[2] for job in wanted}) - len(todo)
            via = session.proxy_of(base) if session is not None else None
            log(f"  要下载 {len(todo)} 个图标文件（已有 {have} 个），同时 {max(1, workers)} 个连接"
                + (f"，经代理 {via}（每个文件新开一个连接，比直连慢）" if via else "") + " …")
        done = failed = 0
        last = time.monotonic()
        errors: list[str] = []  # a line per download that failed, as ``_fetch_to`` words it
        errors_lock = threading.Lock()

        def failed_one(line: str) -> None:  # on the workers' threads: the first few are said as they happen
            with errors_lock:
                errors.append(line)
                among_first = len(errors) <= SYNC_ERRORS_SHOWN
            if among_first:
                log(line)

        pool = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="cloudpeak-icons")
        try:
            futures = [pool.submit(_fetch_to, target, url, get, failed_one, shrink) for _, _, target, url, shrink in todo]
            for future in as_completed(futures):
                done += 1
                failed += 0 if future.result() else 1
                if done == len(todo) or time.monotonic() - last >= progress_s:
                    last = time.monotonic()
                    log(f"  图标 {done}/{len(todo)}" + (f"（{failed} 个没下到）" if failed else ""))
            if len(errors) > SYNC_ERRORS_SHOWN:
                log(f"  另有 {len(errors) - SYNC_ERRORS_SHOWN} 个图标也没下到（原因只列出前 {SYNC_ERRORS_SHOWN} 个）")
        finally:
            pool.shutdown(wait=True, cancel_futures=True)  # Ctrl+C: the files in flight finish, the rest are dropped
            index: dict[str, Any] = {"source": base, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            index["missing"] = {}
            for kind in kinds:
                index[kind] = {api: f"{kind}/{api}.png" for k, api, target, _, _ in wanted if k == kind and target.exists()}
                index["missing"][kind] = sorted({api for k, api, _, _, _ in wanted if k == kind} - set(index[kind]))
                if kind == HUD_KIND:
                    index["missing"][kind] = sorted(set(index["missing"][kind]) | set(unlisted))
            _write_whole(directory / "index.json", json.dumps(index, ensure_ascii=False, indent=1).encode("utf-8"))
        for kind in kinds:  # as the player reads them (the first-run page shows these lines)
            name = KIND_NAMES.get(kind, kind)
            if kind == CHAMPION_KIND:
                log(f"{name}：{len(index[kind])} 个，导出里没有头像的英雄 {absent[kind]} 个")
            else:
                log(f"{name}：{len(index[kind])} 个图标，导出里没有的 {absent[kind]} 个")
        return index
    finally:
        if session is not None:
            session.close()


def lacking(index: dict[str, Any]) -> dict[str, int]:
    """{kind: how many} of the icons a sync's index says it could not fetch (kinds with none are left out)."""
    missing = index.get("missing") if isinstance(index, dict) else None
    return {kind: len(ids) for kind, ids in (missing or {}).items() if ids}


def lacking_text(counts: dict[str, int]) -> str:
    """``lacking``'s counts as the player reads them: 装备 3，海克斯 12."""
    return "，".join(f"{KIND_NAMES.get(kind, kind)} {n}" for kind, n in counts.items())


def load_icons(kind: str, directory: Path = ICON_DIR) -> dict[str, np.ndarray]:
    """Cached icons of one kind as BGRA arrays, by set-data id ({} when not synced yet)."""
    import cv2

    folder = Path(directory) / kind
    out: dict[str, np.ndarray] = {}
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.png")):
        img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if img is None:
            continue
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
        elif img.shape[2] == 3:
            img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
        out[path.stem] = img
    return out


def hud_icon(key: str, directory: Path | None = None) -> np.ndarray | None:
    """The HUD icon ``key`` of ``HUD_ICONS`` as fetched (BGRA), None when it is not on disk or not an image
    (``icons sync`` / setup fetches it). ``directory`` defaults to ICON_DIR as it is when called."""
    import cv2

    path = Path(directory if directory is not None else ICON_DIR) / HUD_KIND / f"{key}.png"
    try:
        img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    except (OSError, ValueError):
        return None
    if img is None or img.ndim != 3 or img.shape[2] != 4:
        return None  # the silhouette is in the alpha channel
    return img


# ------------------------------------------------------------------ frame geometry

REF_H = 1080  # every pixel constant below is at this frame height; other sizes are scaled to it
# Keep-out zone: the strip window (cloudpeak.stripwin) sits over the top-left of the game screen. Two reasons keep
# it there, told apart: (1) capture - a screen grab (capture.method "screen") has the strip in every frame
# there, so no screen reader may read inside it; a window capture ("window") has the game's own content there
# and the readers could, but none needs to; (2) layout - the strip must not hide game UI the player needs,
# which no capture changes. 1080p 56-546 x 0-219 (first measured as the strip of 560 x 250 logical px at 64, 0
# on 3840x2160 at 175 %: physical 112-1092 x 0-438). Checked on real frames (logs/frames, 2026-11): only arena
# background art under it, and no reader region reaches in. The strip is this zone of the game's client area
# at every resolution and display scaling (stripwin.game_rect; a strip placed by hand, strip.follow_game off,
# never starts left of or above its corner). With the screen grab the live loop also blanks the strip's actual
# rect in each frame (``blank_rect``), whatever its size and scale.
STRIP_RECT = (56 / 1920, 0.0, 546 / 1920, 219 / REF_H)


def _crop(image: np.ndarray, box: tuple[float, float, float, float]) -> tuple[np.ndarray, float, float]:
    """Crop a fractional box and scale it to the 1080-line geometry; returns (crop, x0, y0) in 1080 px."""
    import cv2

    h, w = image.shape[:2]
    x0, y0, x1, y1 = (int(round(box[0] * w)), int(round(box[1] * h)), int(round(box[2] * w)), int(round(box[3] * h)))
    x0, y0 = max(0, x0), max(0, y0)
    crop = image[y0:max(y0 + 1, y1), x0:max(x0 + 1, x1)]
    f = REF_H / float(h)
    if f != 1.0 and crop.size:
        crop = cv2.resize(crop, (max(1, round(crop.shape[1] * f)), max(1, round(crop.shape[0] * f))), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(crop), x0 * f, y0 * f


def _result(value: Any, confidence: float, **extra: Any) -> dict[str, Any]:
    return {"value": value, "confidence": round(float(max(0.0, min(1.0, confidence))), 3), "source": SOURCE, **extra}


# ------------------------------------------------------------------ next opponents (player list marks)

# The crossed-swords mark under a player's HP in the list on the right. Its template is the client's own swords
# silhouette (HUD_ICONS["swords"], fetched by setup / `icons sync`, never in the repository) shrunk to
# MARK_PX at 1080p with MARK_PAD black pixels around (the mark is drawn a little narrower than tall).
MARK_PX = (10, 11)  # width, height: of 9-12 x 9-12 px with 2-4 px around, the one that separates best
MARK_PAD = 3
MARK_STRIP = (0.9479, 0.1389, 0.9719, 0.7685)  # x 1820-1866, y 150-830 at 1080p: the column under the HP boxes
# Best normalised correlation in a row band. Measured on the 267 saved frames (logs/frames, 2026-11-21 to 11-26):
# the 486 marks scored >= 0.863, every row farther than MARK_ROW_GAP_PX from a mark <= 0.619 (the green/red
# win-loss ticks after a fight among them); the threshold is the middle. The screen crop this replaced scored
# >= 0.906 and <= 0.739 at a threshold of 0.85, and both find the same marks at the same rows on every frame.
MARK_MIN = 0.74
MARK_ROW_GAP_PX = 40  # list rows are 80 px apart at 1080p: two marks are never closer than half that
# A mark's HP digits sit 19 px above its centre at 1080p (HP box 428-449, mark centre 457): take the
# digit line whose centre is 5-32 px above the mark.
MARK_HP_DY = (5 / REF_H, 32 / REF_H)
HP_COLUMN_X0 = (0.945, 0.960)  # x0 of the other players' HP digits (perceive.parse_hud)
MARKS_NOTE = "列表里带交叉双剑标记的玩家是下一回合可能的对手（游戏只标出候选，不标唯一对手）；野怪回合前没有标记"


_MARK_CACHE: dict[str, Any] = {}  # {"key": (path, mtime), "tmpl": template}: rebuilt when the icon file changes


def _mark_template() -> np.ndarray | None:
    """The mark's grey template from the swords icon on disk; None when it is not there (no marks are read)."""
    from .perceive import silhouette_template

    path = Path(ICON_DIR) / HUD_KIND / "swords.png"
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return None
    if _MARK_CACHE.get("key") != key:
        icon = hud_icon("swords")
        try:
            tmpl = None if icon is None else silhouette_template(icon, MARK_PX[0], MARK_PAD, MARK_PX[1])
        except ValueError:  # a file with no shape in it
            tmpl = None
        _MARK_CACHE.update(key=key, tmpl=tmpl)
    return _MARK_CACHE["tmpl"]


def _digits(text: str) -> int | None:
    t = text.replace(" ", "").strip()
    return int(t) if t.isdigit() and len(t) <= 3 else None


def read_opponent_marks(image: np.ndarray, right_lines: Iterable[OcrLine] | None = None) -> dict[str, Any]:
    """Players marked as possible next opponents in the player list.

    ``value``: [{"y": centre as a fraction of the frame height, "score", "hp", "name"}] top to bottom,
    [] when no player is marked (a creep round next, or the list is covered). ``hp`` and ``name`` come
    from ``right_lines``, the OCR lines of the list (``HudReader.last_lines["right"]``), when given.
    ``list_visible``: True/False when ``right_lines`` tell whether the list was readable, else None.
    Without the swords icon on disk (``icon_missing``) ``value`` is None: nothing is read, the list still is."""
    import cv2

    h = image.shape[0]
    crop, _, y0 = _crop(image, MARK_STRIP)
    if crop.size == 0:
        return _result(None, 0.0, list_visible=False, note=MARKS_NOTE)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    tmpl = _mark_template()
    if tmpl is not None and (gray.shape[0] < tmpl.shape[0] or gray.shape[1] < tmpl.shape[1]):
        return _result(None, 0.0, list_visible=False, note=MARKS_NOTE)
    prof = cv2.matchTemplate(gray, tmpl, cv2.TM_CCOEFF_NORMED).max(axis=1) if tmpl is not None else np.zeros(0)
    marks: list[tuple[int, float]] = []
    best_other = 0.0
    for y in np.argsort(-prof):
        s = float(prof[y])
        if s < MARK_MIN:
            if all(abs(int(y) - m) > MARK_ROW_GAP_PX for m, _ in marks):
                best_other = s
                break
            continue
        if all(abs(int(y) - m) > MARK_ROW_GAP_PX for m, _ in marks):
            marks.append((int(y), s))
    marks.sort()
    lines = list(right_lines) if right_lines is not None else None
    w_img = image.shape[1]
    hp_lines: list[tuple[float, float, int]] = []  # (centre y frac, x1 frac, hp)
    names: list[tuple[float, float, str]] = []  # (centre y frac, x1 frac, text)
    mine = 0  # the local player's own, larger HP entry: the list is on screen when exactly one shows
    for ln in lines or []:
        x0, y_0, x1, y_1 = ln.box
        cy = (y_0 + y_1) / 2 / h
        hp = _digits(ln.text)
        if hp is not None and HP_COLUMN_X0[0] <= x0 / w_img <= HP_COLUMN_X0[1] and (y_1 - y_0) / h < 0.021:
            hp_lines.append((cy, x1 / w_img, hp))
        elif hp is not None and 0.91 <= x0 / w_img < HP_COLUMN_X0[0] and x1 / w_img <= 0.957 and (y_1 - y_0) / h >= 0.022:
            mine += 1  # same rule as perceive.parse_hud
        elif hp is None and x1 / w_img <= HP_COLUMN_X0[0] + 0.002:
            names.append((cy, x1 / w_img, ln.text.strip()))
    out = []
    for y, s in marks:
        cy = (y0 + y + tmpl.shape[0] / 2) / REF_H
        hp = next((v for c, _, v in hp_lines if MARK_HP_DY[0] <= cy - c <= MARK_HP_DY[1]), None)
        hp_cy = next((c for c, _, v in hp_lines if MARK_HP_DY[0] <= cy - c <= MARK_HP_DY[1]), None)
        name = None
        if hp_cy is not None:
            near = [(abs(c - hp_cy), t) for c, _, t in names if abs(c - hp_cy) <= 0.012]
            name = min(near)[1] if near else None
        out.append({"y": round(cy, 4), "score": round(s, 3), "hp": hp, "name": name})
    visible = None if lines is None else (bool(hp_lines) and mine == 1)
    if tmpl is None:
        return _result(None, 0.0, list_visible=visible, icon_missing=True, note=MARKS_NOTE)
    conf = min(s for _, s in marks) if marks else 1.0 - best_other
    return _result(out, conf, list_visible=visible, count=len(out), note=MARKS_NOTE)


def match_marks_to_players(marks: list[dict[str, Any]] | None, players: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Link marks to ``state["match"]["players"]`` rows: by the OCR'd name, else by a unique HP.

    Returns one entry per mark: {"slot", "name", "hp", "by": "name"|"hp"|None}. The players' HP is from
    the last end-of-game write, so HP links are only a fallback (they go stale between writes)."""
    from .matcher import normalize

    out = []
    rows = [p for p in players or [] if not p.get("me")]
    for m in marks or []:
        hit, by = None, None
        if m.get("name"):
            q = normalize(m["name"])
            same = [p for p in rows if p.get("name") and (normalize(p["name"]) == q or (len(q) >= 4 and q in normalize(p["name"])))]
            if len(same) == 1:
                hit, by = same[0], "name"
        if hit is None and m.get("hp") is not None:
            same = [p for p in rows if p.get("health") == m["hp"]]
            if len(same) == 1:
                hit, by = same[0], "hp"
        out.append({"slot": hit.get("slot") if hit else None, "name": (hit or {}).get("name") or m.get("name"), "hp": m.get("hp"), "by": by})
    return out


# ------------------------------------------------------------------ item bench (left screen edge)

BENCH_SLOTS = 10
# Slot k's inner square at 1080p: x 13-52, y 264 + 54k .. +39 (measured on empty and filled slots).
BENCH_X = 13 / 1920
BENCH_Y0 = 264 / REF_H
BENCH_PITCH = 54 / REF_H
BENCH_PX = 39
# Grey mean + std of an empty slot: 1 on a normal frame, 12 under a dimming overlay; a filled slot
# >= 67 (23 labelled frames, 230 slots). Re-measured 2026-11-29 on the labelled set below: empty slots 1-17
# (1,966), filled slots >= 45 (834).
BENCH_EMPTY_MAX = 30.0
ITEM_ICON_PX = 35  # the icon inside a slot at 1080p
# The labelled set (2026-11-29): every item-bench slot of the 288 saved frames in logs/frames (11-21 to 11-29;
# the saved frames are the owner's 3840 x 2160 game, shrunk to 1920 wide by ``live.save_jpeg``; one frame kept its
# 4K), 834 filled slots on 280 frames with the bench on screen, labelled by eye from enlarged crops beside the
# icon and cross-checked against the end-of-round writes (208 of 209 bench components of the 11-26 / 11-29 games
# show up later on one of my units or inside an item built there; the 209th was on the bench at the game's last
# write). Fit part: the 11-21 sessions and logs/frames/manual (176 frames); held out: the 11-26 and 11-29
# sessions (112 frames, three other games). The labels are not in the repository (the frames show other
# players' names): they are kept beside the frames, logs/frames/bench_labels.json (format and split:
# cloudpeak/bencheval.py), and ``python -m cloudpeak evalbench`` scores the reader on them again (after a patch day).
#
# The stack-count badge: stackable items (item remover, reforger, salvager) carry their count in a gold square at
# the icon's top-left corner. On the fit part's 163 item-remover slots (counts 4-8) the crop differs from the
# icon in rows 0-12, columns 0-15 of the 35-px icon (mean absolute difference 50-160 grey levels there, mostly
# under 30 elsewhere): every slot is matched without that corner (``BADGE_PX``). With it the remover scored
# 0.62-0.65 and a salvager "x2" 0.56-0.57, under the old ITEM_MIN of 0.58: 8 held-out slots went unread.
BADGE_PX = (16, 13)  # width, height of the corner left out, in icon pixels at ITEM_ICON_PX
# Normalised correlation (TM_CCOEFF_NORMED over the three colour channels, the corner left out) of the right
# icon on the fit part: components 0.835-0.917, completed items 0.79-0.956, consumables 0.752-0.85; the best
# icon of another picture on a filled slot <= 0.63 (what an item without an icon in the cache would read as),
# the best icon on a view without the bench (loading / end screens, 79 slots) <= 0.564. Accept >= ITEM_MIN, the
# middle of 0.63 and 0.752; icons scoring within ITEM_TIE of the best are reported as alternatives (a radiant
# item shares its base item's icon file; Heartsteel / K/DA emblems their prismatic quest item's).
# On the held-out part the two overlap: the best icon of another picture reached 0.708 (a Heartsteel emblem slot
# against the Ionic Spark emblem: an emblem without its icon in the cache would be read as another emblem), and the
# Heartsteel selector #1 scored 0.679-0.700 on its 8 slots (the 4 at 0.679-0.681 unread). The right icon still led
# the best other picture by 0.169 or more there (components 0.251, completed items 0.212), but a lead alone does
# not separate either: with the right icon taken out, the item remover's best left (the golden remover) leads the
# next picture by up to 0.238 on the fit part. Partly covered slots (a tooltip, a dragged item) go unread rather
# than misread at this threshold; the "column not on screen" rule below was only tried on fit-part frames (the 8
# views without the bench are all in logs/frames/manual).
ITEM_MIN = 0.69
ITEM_TIE = 0.02
BENCH_NOTE = "装备栏 10 格，从上到下；光明版装备和普通版图标相同，会同时列出"


class ItemBank:
    """Item icons as one matrix for ``read_item_bench``: every icon at ITEM_ICON_PX, alpha over black, the badge
    corner (``BADGE_PX``) left out, each colour channel minus its mean, the whole vector at unit length: a slot's
    score against every icon at every offset is then one matrix product (TM_CCOEFF_NORMED over three channels)."""

    def __init__(self, templates: dict[str, np.ndarray]) -> None:
        self.ids = list(templates)
        keep = np.ones((ITEM_ICON_PX, ITEM_ICON_PX), bool)
        keep[: BADGE_PX[1], : BADGE_PX[0]] = False
        self.keep = np.flatnonzero(keep.ravel())
        rows = [_unit(t.astype(np.float32).reshape(-1, 3)[self.keep][None])[0] for t in templates.values()]
        self.matrix = np.stack(rows) if rows else np.zeros((0, len(self.keep) * 3), np.float32)

    def scores(self, crop: np.ndarray) -> np.ndarray:
        """Best score of each icon (``ids`` order) anywhere in a BENCH_PX crop (BGR uint8)."""
        win = np.lib.stride_tricks.sliding_window_view(crop.astype(np.float32), (ITEM_ICON_PX, ITEM_ICON_PX, 3))
        n = win.shape[0] * win.shape[1]
        flat = np.ascontiguousarray(win).reshape(n, ITEM_ICON_PX * ITEM_ICON_PX, 3)[:, self.keep]
        return (_unit(flat) @ self.matrix.T).max(axis=0)


def _unit(x: np.ndarray) -> np.ndarray:
    """(n, pixels, 3) -> (n, pixels x 3): each channel minus its mean over the pixels, each row at unit length."""
    x = x - x.mean(axis=1, keepdims=True)
    x = x.reshape(x.shape[0], -1)
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-6)


class ItemTemplates(dict):
    """``prepare_item_icons``' result: {id: BGR template}, with its ``ItemBank`` made once on first use."""

    _bank: ItemBank | None = None

    @property
    def bank(self) -> ItemBank:
        if self._bank is None or len(self._bank.ids) != len(self):
            self._bank = ItemBank(self)
        return self._bank


def prepare_item_icons(icons: dict[str, np.ndarray]) -> ItemTemplates:
    """BGRA icons (``load_icons``) -> BGR templates at bench size, alpha over black. Do this once."""
    import cv2

    out = ItemTemplates()
    for k, icon in icons.items():
        a = icon[:, :, 3:4].astype(np.float32) / 255.0
        bgr = (icon[:, :, :3].astype(np.float32) * a).astype(np.uint8)
        out[k] = cv2.resize(bgr, (ITEM_ICON_PX, ITEM_ICON_PX), interpolation=cv2.INTER_AREA)
    return out


def _same_icon_order(i: str) -> tuple[bool, bool]:
    """Of ids sharing one icon, the plain item first: radiant versions and quest items after it."""
    return "Radiant" in i, "Quest" in i


def read_item_bench(image: np.ndarray, templates: dict[str, np.ndarray] | None = None, names: dict[str, str] | None = None) -> dict[str, Any]:
    """The ten bench slots: [{"slot", "empty", "id", "name", "score", "alternatives"}].

    Without ``templates`` (``prepare_item_icons``) only occupancy is read (``id`` None). ``value`` is
    None when the column is not on screen (no slot is empty and none holds a known icon)."""
    import cv2

    names = names or {}
    bank = (templates.bank if isinstance(templates, ItemTemplates) else ItemBank(templates)) if templates else None
    h, w = image.shape[:2]
    slots = []
    scores = []
    for k in range(BENCH_SLOTS):
        y = BENCH_Y0 + k * BENCH_PITCH
        box = (BENCH_X, y, BENCH_X + BENCH_PX * h / REF_H / w, y + BENCH_PX / REF_H)
        crop, _, _ = _crop(image, box)
        if crop.shape[0] != BENCH_PX or crop.shape[1] != BENCH_PX:
            crop = cv2.resize(crop, (BENCH_PX, BENCH_PX), interpolation=cv2.INTER_AREA)
        grey = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32)
        empty = float(grey.mean() + grey.std()) < BENCH_EMPTY_MAX
        slot: dict[str, Any] = {"slot": k + 1, "empty": empty, "id": None, "name": None, "score": None, "alternatives": []}
        if not empty and bank is not None and bank.ids:
            sc = bank.scores(crop)
            order = np.argsort(-sc)[:6]
            best, bid = float(sc[order[0]]), bank.ids[order[0]]
            slot["score"] = round(best, 3)
            if best >= ITEM_MIN:
                tied = [bid] + [bank.ids[j] for j in order[1:] if best - float(sc[j]) <= ITEM_TIE]
                tied.sort(key=_same_icon_order)  # same icon: name the plain item first
                slot["id"], slot["name"] = tied[0], names.get(tied[0], tied[0])
                slot["alternatives"] = tied[1:]
            scores.append(best)
        slots.append(slot)
    filled = [s for s in slots if not s["empty"]]
    unknown = [s for s in filled if s["id"] is None]
    if not any(s["empty"] or s["id"] for s in slots) or (templates and len(unknown) * 2 > len(filled)):
        # slots that are neither empty nor a known icon: the column is not on screen (loading screen,
        # end of game, a full-screen panel). On the frames: 8 such views, every slot or all but one
        # unknown; on game views every filled slot was known.
        return _result(None, 0.0, filled=None, note=BENCH_NOTE)
    conf = min(scores) if scores else 1.0
    return _result(slots, conf, filled=len(filled), note=BENCH_NOTE)


# ------------------------------------------------------------------ picked augments (box above the board)

# The box is centred on (510, 246) at 1080p whatever the number of icons; icons sit 37.7 px apart
# (centres 511 | 492, 529 | 473, 510, 548 measured with 1, 2 and 3 augments taken).
AUG_CENTER = (510 / 1920, 246 / REF_H)
AUG_PITCH_PX = 37.7
AUG_ICON_PX = 42  # a 256-px CommunityDragon augment icon (glyph in its red channel) drawn at 1080p
AUG_SEARCH_PX = 4  # slack around each expected icon centre
AUG_MAX_ICONS = 4
# How many icons: the box is opaque and dark. Sample its two outer rows at each edge: a glyph
# like Late Game Scaling reaches into the next three rows and can hide a one-icon box or make
# three icons look like two. A layout of n icons fits when its margins
# are >= AUG_DARK_FRAC dark and the margin just past at least one of its ends is not.
AUG_MARGIN_ROWS = ((228, 230), (263, 265))
# The box itself: rows 228-264 at 1080p (227 and 265 blend into the background), columns from
# centre -/+ n * pitch / 2. The 42-px template is wider than a 37.7-px icon cell, so what lies around
# the box is blanked to the box's own dark level before matching: a bright background beside an end
# icon cost the right glyph up to a third of its score (real 4-icon frame: first icon 0.58 alone,
# 0.32 with the arena glowing beside it, under AUG_GLYPH_MIN; the whole reading was then dropped).
AUG_BOX_ROWS = (228, 265)
AUG_DARK_V = 55
AUG_DARK_FRAC = 0.85
AUG_EDGE_PX = 6  # width of the band checked past each end
# Which augment: the best glyph correlation. On 57 labelled icons (one game, three augments) the right
# glyph won every time, by 0.10-0.36 over the next one, with scores 0.43-0.79 (the same icon scores
# lower or higher from frame to frame). An icon is named when it wins by >= AUG_ID_MARGIN. With the
# background blanked (AUG_BOX_ROWS) 371 icons on 242 saved frames of three games (2026-11-21, -26)
# scored 0.76-0.89 and won by >= 0.08.
AUG_ID_MARGIN = 0.06
# A position whose best glyph scores below this holds no augment icon: the box is drawn elsewhere (it
# follows the board, so a scouting, planner or combat view shifts it) or is covered. Same frames: right
# icons >= 0.76, a position without its icon (box shifted 13 px) <= 0.50; the threshold sits between.
AUG_GLYPH_MIN = 0.63
# Templates correlating this well with each other are one picture: the screen cannot tell them apart.
AUG_SAME_ICON = 0.95
AUG_NOTE = "从左到右按选择顺序；图标比对 CommunityDragon 的海克斯图标；X 和 X+ 等共用一个图标时一并列出"


def prepare_augment_icons(icons: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """BGRA augment icons -> float32 glyph templates (red channel) at in-game size. Do this once."""
    import cv2

    return {k: cv2.resize(icon[:, :, 2], (AUG_ICON_PX, AUG_ICON_PX), interpolation=cv2.INTER_AREA).astype(np.float32) for k, icon in icons.items()}


def _same_icon(a: np.ndarray, b: np.ndarray) -> bool:
    """Two glyph templates that are the same picture ("X" / "X+", "Capital Gains I" / "II")."""
    import cv2

    return float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED).max()) >= AUG_SAME_ICON


def _ranked_glyphs(win: np.ndarray, templates: dict[str, np.ndarray], ids: Iterable[str]) -> list[tuple[float, str]]:
    import cv2

    out = []
    for i in ids:
        t = templates.get(i)
        if t is not None and win.shape[0] >= t.shape[0] and win.shape[1] >= t.shape[1]:
            out.append((float(cv2.matchTemplate(win, t, cv2.TM_CCOEFF_NORMED).max()), i))
    return sorted(out, reverse=True)


def augment_box_count(v: np.ndarray, cx: float) -> int:
    """Number of icons in the augment box (0 = no box) from a 1080-geometry brightness crop whose box
    centre column is ``cx`` and whose rows are frame rows (crop taken from y = 0)."""
    def dark(x0: float, x1: float) -> float:
        a, b = max(0, int(round(x0))), min(v.shape[1], int(round(x1)))
        if b <= a:
            return 0.0
        band = np.concatenate([v[r0:r1, a:b].ravel() for r0, r1 in AUG_MARGIN_ROWS])
        return float((band < AUG_DARK_V).mean()) if band.size else 0.0

    for n in range(AUG_MAX_ICONS, 0, -1):
        left, right = cx - n * AUG_PITCH_PX / 2, cx + n * AUG_PITCH_PX / 2
        if dark(left + 3, right - 3) < AUG_DARK_FRAC:
            continue
        # On a dimmed board the true box can dominate the average of an
        # oversized span. At least one of its proposed ends must be inside too.
        if max(dark(left + 3, left + 3 + AUG_EDGE_PX), dark(right - 3 - AUG_EDGE_PX, right - 3)) < AUG_DARK_FRAC:
            continue
        past_left = dark(left - AUG_EDGE_PX - 2, left - 2) >= AUG_DARK_FRAC
        past_right = dark(right + 2, right + AUG_EDGE_PX + 2) >= AUG_DARK_FRAC
        if not (past_left and past_right):
            return n
    return 0


def _box_only(v: np.ndarray, cx: float, n: int) -> np.ndarray:
    """The brightness crop with everything outside the n-icon box set to the box's own dark level."""
    a = max(0, int(np.ceil(cx - n * AUG_PITCH_PX / 2)))
    b = min(v.shape[1], int(np.floor(cx + n * AUG_PITCH_PX / 2)) + 1)
    r0, r1 = AUG_BOX_ROWS
    margins = np.concatenate([v[m0:m1, a:b].ravel() for m0, m1 in AUG_MARGIN_ROWS])
    out = np.full_like(v, float(np.median(margins)) if margins.size else 0.0)
    out[r0:r1, a:b] = v[r0:r1, a:b]
    return out


def read_augments(
    image: np.ndarray,
    templates: dict[str, np.ndarray] | None,
    candidates: Iterable[str] | None = None,
    names: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Augments the player has taken, from the icon box above the board, left to right (the order
    they were picked): [{"id", "ids", "name", "score", "margin", "candidates"}]. ``ids`` lists every
    augment drawn with the winning icon ("X" and "X+" share one; ``id`` is set only when it is unique);
    when the best glyph does not win clearly both are empty and ``candidates`` lists the closest ones.
    ``value`` is None when a box is there but its icons are not where they belong (scouting view,
    overlay): keep the last reading.

    ``candidates`` limits the search (e.g. augments already identified plus the ones offered since);
    without it all 364 templates are tried (about 15 ms per icon)."""
    if not templates:
        return _result(None, 0.0, note="没有海克斯图标缓存（vision.sync_icons）")
    names = names or {}
    ids = [i for i in (candidates if candidates is not None else templates) if i in templates]
    h, w = image.shape[:2]
    # crop from the top of the frame so crop rows are frame rows at 1080 geometry
    # The box follows the board, which is centred and scales with frame height.
    # A 1920x1027 window puts it at x=532, not 510 as in the 1920x1080 view.
    px = h / REF_H
    cx = w / 2 + (AUG_CENTER[0] - 0.5) * 1920 * px
    big, bx0, _ = _crop(image, ((cx - 120 * px) / w, 0.0, (cx + 120 * px) / w, AUG_CENTER[1] + 40 / REF_H))
    if big.size == 0:
        return _result(None, 0.0, note=AUG_NOTE)
    v = big.max(axis=2).astype(np.float32)
    cx0 = cx / px - bx0
    cy0 = AUG_CENTER[1] * REF_H
    n = augment_box_count(v, cx0)
    if n == 0:  # no box: none taken yet, or not on screen (carousel, combat on another board) -- the
        return _result(None, 0.0, count=0, note=AUG_NOTE + "；没看到图标框")  # screen cannot tell which
    boxed = _box_only(v, cx0, n)
    half = AUG_ICON_PX / 2 + AUG_SEARCH_PX
    found = []
    for i in range(n):
        cx = cx0 + (i - (n - 1) / 2) * AUG_PITCH_PX
        win = boxed[int(round(cy0 - half)):int(round(cy0 + half)), max(0, int(round(cx - half))):int(round(cx + half))]
        ranked = _ranked_glyphs(win, templates, ids)
        if not ranked or ranked[0][0] < AUG_GLYPH_MIN:
            # a dark box but no icon where one belongs: not the standard view (or covered)
            return _result(None, 0.0, count=n, note=AUG_NOTE + "；图标框不在标准位置或被遮住")
        best, bid = ranked[0]
        # Destiny and Pyramid Scheme have seven and eight identical textures.
        # Count every contender in the confidence margin before looking for a rival.
        same = [bid]
        for sc, k in ranked[1:]:
            if best - sc > AUG_ID_MARGIN:
                break
            if _same_icon(templates[bid], templates[k]):
                same.append(k)
        second = next((sc for sc, k in ranked[1:] if k not in same), 0.0)
        margin = best - second
        sure = margin >= AUG_ID_MARGIN
        found.append({
            "id": bid if sure and len(same) == 1 else None,
            "ids": same if sure else [],
            "name": " / ".join(names.get(k, k) for k in same) if sure else None,
            "score": round(best, 3),
            "margin": round(margin, 3),
            "candidates": [] if sure else [k for _, k in ranked[:3]],
        })
    conf = min(min(1.0, f["margin"] / (2 * AUG_ID_MARGIN)) for f in found)
    return _result(found, conf, count=n, note=AUG_NOTE)


# ------------------------------------------------------------------ armory choice (bottom panel)

# One real armory frame (1080p, after the 4-7 creep round): the title "选择一个" centred at (958, 848),
# four cards with the option's name centred at y 992, x 598 / 839 / 1080 / 1321.
ARMORY_ROI = (0.17, 0.76, 0.83, 0.96)
ARMORY_TITLE = "选择一个"
ARMORY_TITLE_Y = (0.765, 0.805)  # title centre, fraction of frame height
ARMORY_NAME_Y = (0.895, 0.940)  # option-name centres
ARMORY_NOTE = "军械库选项来自画面文字识别；选了哪一个画面不显示，日志也没有"


def read_armory(image: np.ndarray, ocr: Any, matcher: Any, lines: Iterable[OcrLine] | None = None) -> dict[str, Any]:
    """Options on the armory choice panel: [{"text", "ids", "score", "x"}] left to right, None when
    the panel is not on screen. ``matcher`` is a matcher.AugmentMatcher over items + armory items
    (``armory_matcher``); ``lines`` skips the OCR when the caller already read ``ARMORY_ROI``."""
    h, w = image.shape[:2]
    if lines is None:
        lines = ocr.read(image, ARMORY_ROI, REF_H)
    lines = list(lines)
    title = [ln for ln in lines if ARMORY_TITLE in ln.text.replace(" ", "") and ARMORY_TITLE_Y[0] <= (ln.box[1] + ln.box[3]) / 2 / h <= ARMORY_TITLE_Y[1]]
    if not title:
        return _result(None, 1.0, note=ARMORY_NOTE)
    opts = []
    for ln in sorted(lines, key=lambda l: l.box[0]):
        cy = (ln.box[1] + ln.box[3]) / 2 / h
        if not ARMORY_NAME_Y[0] <= cy <= ARMORY_NAME_Y[1]:
            continue
        hit = matcher.match(ln.text)
        opts.append({
            "text": ln.text.strip(),
            "ids": list(hit.ids) if hit else [],
            "score": round(hit.score / 100.0, 3) if hit else 0.0,
            "x": round((ln.box[0] + ln.box[2]) / 2 / w, 4),
        })
    conf = min((o["score"] for o in opts), default=0.0)
    return _result(opts, conf, count=len(opts), note=ARMORY_NOTE)


def armory_matcher(setdata: Any) -> Any:
    """Name matcher over everything the armory can offer: items (components, completed, emblems ...) and armory items."""
    from .matcher import AugmentMatcher

    return AugmentMatcher(list(getattr(setdata, "items", []) or []) + list(getattr(setdata, "armory_items", []) or []), locales=("zh_cn", "en_us"), min_len=2)


# ------------------------------------------------------------------ augment choice: a card's tier from its glyph

# The card frame is the same for all three tiers; the glyph above the name is drawn in its tier's colours: silver
# (blue-grey, unsaturated), gold (saturated yellow), prismatic (iridescent: white with pink, violet and cyan). The
# glyph sits in a 140 x 140 box (1080p) centred on the name's centre, its bottom 45 px above the name's top.
# Measured 2026-11-30 on the 307 cards the offer reader found on the 102 saved offer frames in logs/frames (six
# games, 2026-11-21 to -30), tier by the set data and checked by eye on a contact sheet of the glyphs: 81 silver,
# 184 gold, 39 prismatic (two of them read "成吨的属性！", whose set-data tier was that of the gold namesake the
# reader wrongly chose), 3 not in the set data. Counting only pixels with V >= OFFER_GLYPH_V:
# * gold share (hue 12-35, saturation >= 110): gold 0.95-1.00, silver 0.00, prismatic <= 0.05;
# * pink share (hue 125-175, saturation >= 40): prismatic 0.25-0.48, silver <= 0.05, gold <= 0.05;
# * bright pixels: >= 1095 on every card with its glyph shown; <= 7 on the 6 cards of two frames whose glyphs were
#   still fading in: no tier there. With the thresholds below every other card got its tier and none a wrong one
#   (the 2 unknown cards gold, as on the sheet); the one reading that was no card ("GöN", over the board) got none.
OFFER_GLYPH_BOX = (-70, -185, 70, -45)  # x0, y0, x1, y1 at 1080p from (name centre x, name top y)
OFFER_GLYPH_V = 200
OFFER_GLYPH_MIN_PX = 300  # fewer bright pixels: a glyph fading in or covered, no tier
OFFER_GOLD_HUE, OFFER_GOLD_SAT = (12, 35), 110
OFFER_PINK_HUE, OFFER_PINK_SAT = (125, 175), 40
OFFER_GOLD_MIN = 0.5  # gold share at least this: gold
OFFER_GOLD_MAX_OTHER = 0.2  # gold share below this: silver or prismatic by the pink share
OFFER_PINK_MIN = 0.15  # pink share at least this: prismatic, else silver


def offer_card_tier(image: np.ndarray, box: tuple[float, float, float, float]) -> dict[str, Any]:
    """The tier an augment card's glyph is drawn in, from the box of its name (frame pixels): ``{"tier":
    "silver" | "gold" | "prismatic" | None, "bright": pixels counted, "gold": share, "pink": share}``."""
    import cv2

    h, w = image.shape[:2]
    k = h / REF_H
    cx, top = (box[0] + box[2]) / 2.0, box[1]
    x0, y0, x1, y1 = OFFER_GLYPH_BOX
    xa, xb = max(0, int(round(cx + x0 * k))), min(w, int(round(cx + x1 * k)))
    ya, yb = max(0, int(round(top + y0 * k))), min(h, int(round(top + y1 * k)))
    out: dict[str, Any] = {"tier": None, "bright": 0, "gold": 0.0, "pink": 0.0}
    if xb <= xa or yb <= ya:
        return out
    hsv = cv2.cvtColor(np.ascontiguousarray(image[ya:yb, xa:xb]), cv2.COLOR_BGR2HSV).reshape(-1, 3)
    hue, sat, val = (hsv[:, i].astype(np.int32) for i in range(3))
    bright = val >= OFFER_GLYPH_V
    n = int(bright.sum())
    out["bright"] = round(n / (k * k))
    if out["bright"] < OFFER_GLYPH_MIN_PX:
        return out
    gold = float((bright & (hue >= OFFER_GOLD_HUE[0]) & (hue <= OFFER_GOLD_HUE[1]) & (sat >= OFFER_GOLD_SAT)).sum()) / n
    pink = float((bright & (hue >= OFFER_PINK_HUE[0]) & (hue <= OFFER_PINK_HUE[1]) & (sat >= OFFER_PINK_SAT)).sum()) / n
    out.update(gold=round(gold, 3), pink=round(pink, 3))
    if gold >= OFFER_GOLD_MIN:
        out["tier"] = "gold"
    elif gold < OFFER_GOLD_MAX_OTHER:
        out["tier"] = "prismatic" if pink >= OFFER_PINK_MIN else "silver"
    return out


# ------------------------------------------------------------------ panel block


def perception_state(
    *,
    marks: dict[str, Any] | None = None,
    bench: dict[str, Any] | None = None,
    augments: dict[str, Any] | None = None,
    armory: dict[str, Any] | None = None,
    ledger: dict[str, Any] | None = None,
    match: dict[str, Any] | None = None,
    setdata: Any = None,
) -> dict[str, Any] | None:
    """What the screen readers and the client log add, as one panel block (pure, no I/O).

    Inputs are the readers' latest results (None = not read), ``ledger`` the TFT.log ledger
    (``GameLog.ledger(...)``; needs its "encounter" / "items_seen"), ``match`` the ``state["match"]``
    content (players, to link the marked opponents) and ``setdata`` for names. Every part carries its
    ``source``; a part missing from the output was not read or not on screen."""
    from .clientlog import ITEMS_NOTE, resolve_encounter

    names: dict[str, str] = {}
    if setdata is not None:
        for group in ("items", "armory_items", "augments", "champions"):
            for x in getattr(setdata, group, None) or []:
                names[x.id] = x.name("zh_cn")
    out: dict[str, Any] = {}
    if ledger and ledger.get("encounter"):
        enc = resolve_encounter(ledger["encounter"], setdata) if setdata is not None else None
        out["encounter"] = enc or {**ledger["encounter"], "id": None, "source": "log"}
    if ledger and ledger.get("items_seen"):
        out["items_seen"] = {
            "items": [{"id": k, "name": names.get(k, k), "count": n} for k, n in ledger["items_seen"].items()],
            "source": "log",
            "note": ledger.get("items_note") or ITEMS_NOTE,
        }
    if marks and marks.get("value") is not None:
        players = (match or {}).get("players")
        links = match_marks_to_players(marks["value"], players) if players else [{"slot": None, "name": m.get("name"), "hp": m.get("hp"), "by": None} for m in marks["value"]]
        out["next_opponents"] = {
            "candidates": links,
            "count": len(links),
            "source": "screen",
            "confidence": marks.get("confidence"),
            "note": MARKS_NOTE,
            "as_of": (match or {}).get("last_write"),  # the players' HP / boards are from this write
        }
    if bench and bench.get("value") is not None:
        out["bench"] = {
            "items": [{"slot": s["slot"], "id": s["id"], "name": names.get(s["id"], s["name"]) if s["id"] else None, "alternatives": s["alternatives"]}
                      for s in bench["value"] if not s["empty"]],
            "free": sum(1 for s in bench["value"] if s["empty"]),
            "source": "screen",
            "confidence": bench.get("confidence"),
            "note": BENCH_NOTE,
        }
    if augments and augments.get("value") is not None:
        out["augments"] = {
            "picked": [{"id": a["id"], "ids": a["ids"], "name": " / ".join(names.get(k, k) for k in a["ids"]) or None, "candidates": a["candidates"]} for a in augments["value"]],
            "source": "screen",
            "confidence": augments.get("confidence"),
            "note": AUG_NOTE,
        }
    if armory and armory.get("value") is not None:
        out["armory"] = {
            "options": [{"text": o["text"], "ids": o["ids"], "name": names.get(o["ids"][0], o["text"]) if o["ids"] else o["text"]} for o in armory["value"]],
            "source": "screen",
            "confidence": armory.get("confidence"),
            "note": ARMORY_NOTE,
        }
    return out or None

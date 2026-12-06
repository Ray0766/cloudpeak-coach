"""Is a newer version out? The packaged app's update notice (cloudpeak.desktop): notify only, never download.

One request: GET of ``app.release_api`` in config (GitHub's REST answer for the project's newest release,
https://api.github.com/repos/Ray0766/cloudpeak-coach/releases/latest), with no cookie, no token and nothing about
the player; the answer's ``tag_name`` (``v0.2.0``) is compared with this package's ``__version__``. A newer one
is said in the tray (a notification and a menu entry) with the installer's address, ``DOWNLOAD_URL``: the same
file name in every version, so the README's link is always the newest installer. Nothing is downloaded or
installed by the app itself; a click on the notice opens that address in the default browser, which downloads
the installer there and then (Edge and Chrome do not ask first): the player runs it.

Off with ``app: {update_check: false}`` in config.yaml. Draft and pre-release releases are not offered (GitHub's
``/releases/latest`` leaves them out as well). Any failure (offline, the repository not published yet: 404, the
rate limit: 403) says nothing to the player and is written to the app's log.
"""

from __future__ import annotations

import json
import re
import threading
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from . import __version__

REPOSITORY = "https://github.com/Ray0766/cloudpeak-coach"
INSTALLER = "CloudpeakCoach-Setup.exe"  # the installer's name in every version (tools/build_app.py writes it)
DOWNLOAD_URL = f"{REPOSITORY}/releases/latest/download/{INSTALLER}"
RELEASES_PAGE = f"{REPOSITORY}/releases/latest"
FIRST_AFTER_S = 60.0  # the first check, after the start (a start that is quit at once asks nothing)
EVERY_S = 24 * 3600.0
TIMEOUT_S = 15.0

Fetch = Callable[[str], Any]  # url -> the answer's JSON (raises on any failure)


@dataclass(frozen=True)
class Update:
    version: str  # "0.2.0"
    page: str  # the release's page on GitHub
    download: str = DOWNLOAD_URL


def version_key(text: Any) -> tuple[int, ...] | None:
    """``"v0.2.0"`` / ``"0.2"`` as (0, 2, 0) / (0, 2); None for anything else (a pre-release suffix included)."""
    m = re.fullmatch(r"\s*v?(\d+(?:\.\d+){0,3})\s*", str(text or ""))
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def is_newer(latest: Any, current: str = __version__) -> bool:
    a, b = version_key(latest), version_key(current)
    if a is None or b is None:
        return False
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def fetch_json(url: str) -> Any:
    """The real request (tests inject their own ``fetch``)."""
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": f"cloudpeak-coach/{__version__}"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return json.loads(resp.read().decode("utf-8"))


def check(url: str, fetch: Fetch = fetch_json, current: str = __version__) -> Update | None:
    """The newer release, or None (none newer, a draft or pre-release, an answer without a version). Raises what
    ``fetch`` raises."""
    data = fetch(url)
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    tag = data.get("tag_name")
    if not is_newer(tag, current):
        return None
    version = ".".join(str(n) for n in version_key(tag) or ())
    return Update(version=version, page=str(data.get("html_url") or RELEASES_PAGE))


class UpdateWatch:
    """In the background: ``check`` FIRST_AFTER_S after ``start`` and then every EVERY_S; ``on_update(update)`` once
    for each newer version found; ``log(line)`` hears every result and failure. ``wait(seconds) -> stop asked``
    replaces the clock (tests)."""

    def __init__(self, url: str, on_update: Callable[[Update], Any], *, fetch: Fetch = fetch_json, current: str = __version__,
                 log: Callable[[str], Any] = print, first_after_s: float = FIRST_AFTER_S, every_s: float = EVERY_S,
                 wait: Callable[[float], bool] | None = None) -> None:
        self.url, self.on_update, self.fetch, self.current, self.log = url, on_update, fetch, current, log
        self.first_after_s, self.every_s = first_after_s, every_s
        self._stop = threading.Event()
        self._wait = wait or self._stop.wait
        self.found: Update | None = None
        self.thread: threading.Thread | None = None

    def once(self) -> Update | None:
        """One check: the newer release when there is one (``on_update`` is called the first time it is seen)."""
        try:
            got = check(self.url, self.fetch, self.current)
        except Exception as exc:  # offline, 404 before the repository is published, the rate limit: nothing to say to the player
            self.log(f"[update] 没查到新版本（{type(exc).__name__}: {exc}）")
            return None
        if got is None:
            self.log(f"[update] {self.current} 已是最新")
            return None
        if self.found is None or got.version != self.found.version:
            self.found = got
            self.log(f"[update] 有新版本 {got.version}（现在是 {self.current}）：{got.download}")
            self.on_update(got)
        return got

    def run(self) -> None:
        if self._wait(self.first_after_s):
            return
        while True:
            self.once()
            if self._wait(self.every_s):
                return

    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, name="cloudpeak-update", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()


def update_watch(cfg: dict[str, Any], on_update: Callable[[Update], Any], **kw: Any) -> UpdateWatch | None:
    """The app's watch as config says (``app.update_check``, ``app.release_api``); None when it is off."""
    app = cfg.get("app") or {}
    if not app.get("update_check", True) or not app.get("release_api"):
        return None
    return UpdateWatch(str(app["release_api"]), on_update, **kw)

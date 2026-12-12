"""Refresh public statistics and guides independently of game or screen access."""

from __future__ import annotations

import copy
import math
import threading
import time
from pathlib import Path
from typing import Any, Callable, NamedTuple

from . import datatft, tanks
from .config import DEFAULTS
from .models import SetData

BUNDLE_RECHECK_S = 300.0
BLITZ_BACKOFF_MAX_S = 6 * 3600.0


class _Source(NamedTuple):
    config: str
    status: str
    worker: str
    next_check: str


_SOURCES = {
    "datatft": _Source("datatft", "_rank_sync", "_rank_thread", "_next_rank_check"),
    "metatft": _Source("ext", "_sync", "_bundle_thread", "_next_bundle_check"),
    "blitz": _Source("blitz", "_blitz_sync", "_blitz_thread", "_next_blitz_check"),
    "academy": _Source("sheets", "_sheets_sync", "_sheets_thread", "_next_sheets_check"),
    "opgg": _Source("collab", "_collab_sync", "_collab_thread", "_next_collab_check"),
}


class PublicData:
    """Cached public sources shared by the data panel and each opt-in live session.

    There is one scheduler per panel. Only it starts downloads. The two locks are
    separate so that network waits and notifications never hold the snapshot lock.
    """

    def __init__(self, cfg: dict[str, Any], setdata: SetData, *, stats_path: Path | None = None) -> None:
        self.cfg, self.setdata, self.stats_path = cfg, setdata, stats_path
        self._lock = threading.Lock()
        self._schedule = threading.Lock()
        self.rank_bundle: dict[str, Any] | None = None
        self.bundle: dict[str, Any] | None = None
        self.blitz: dict[str, Any] | None = None
        self.collab_bundle: dict[str, Any] | None = None
        self.collab_groups: dict[str, Any] | None = None
        self._blitz_failures = self._collab_failures = 0
        self._blitz_retry_at = self._collab_retry_at = 0.0
        for name, src in _SOURCES.items():
            setattr(self, src.worker, None)
            setattr(self, src.next_check, 0.0)
            setattr(self, src.status, {"state": "idle", "error": None, "at": None, "fetched_at": None,
                                       "refresh_hours": self._hours(name)})

    def _hours(self, name: str) -> float:
        key = _SOURCES[name].config
        try:
            hours = float((self.cfg.get(key) or {}).get("refresh_hours", DEFAULTS[key]["refresh_hours"]) or 0)
        except (TypeError, ValueError):
            return 0.0
        return hours if math.isfinite(hours) and hours > 0 else 0.0

    def copy_to(self, target: PublicData) -> None:
        """Adopt a consistent snapshot of references. Caller has exclusive access to target."""
        with self._lock:
            target.rank_bundle = self.rank_bundle
            target.bundle, target.blitz = self.bundle, self.blitz
            target.collab_bundle, target.collab_groups = self.collab_bundle, self.collab_groups
            for src in _SOURCES.values():
                setattr(target, src.status, getattr(self, src.status))

    def _running(self, name: str) -> bool:
        thread = getattr(self, _SOURCES[name].worker)
        return bool(thread and thread.is_alive())

    def _set_sync(self, name: str, **fields: Any) -> None:
        """Replace, never mutate, published metadata. Preserve the last successful timestamp on error."""
        attr = _SOURCES[name].status
        with self._lock:
            state = {**getattr(self, attr), "refresh_hours": self._hours(name), **fields}
            if "state" in fields and "retry_at" not in fields:
                state.pop("retry_at", None)
            setattr(self, attr, state)

    def _failed(self, name: str, exc: Exception) -> None:
        now = time.time()
        retry = {}
        if name in ("blitz", "opgg"):
            prefix = "_blitz" if name == "blitz" else "_collab"
            failures = getattr(self, prefix + "_failures") + 1
            until = now + min(BUNDLE_RECHECK_S * 2 ** min(failures - 1, 8), BLITZ_BACKOFF_MAX_S)
            setattr(self, prefix + "_failures", failures)
            setattr(self, prefix + "_retry_at", until)
            retry["retry_at"] = round(until)
        self._set_sync(name, state="error", error=(str(exc) or type(exc).__name__)[:200], at=now, **retry)
        self._data_event("error", where=name, error=repr(exc))

    def _launch(self, name: str, *, force: bool = False) -> bool:
        """Called under the scheduler lock. Zero hours disables automatic checks only."""
        if self._running(name):
            return False
        src = _SOURCES[name]
        work = {"datatft": self._refresh_rank, "metatft": self._refresh_bundle, "blitz": self._refresh_blitz,
                "academy": self._refresh_sheets, "opgg": self._refresh_collab}[name]
        args = (0.0 if force else self._hours(name) * 3600,) if name in ("metatft", "academy", "datatft") else ()
        thread = threading.Thread(target=work, args=args, name=f"cloudpeak-{name}", daemon=True)
        setattr(self, src.worker, thread)
        setattr(self, src.next_check, time.time() + BUNDLE_RECHECK_S)
        self._set_sync(name, state="running", at=time.time(), error=None)
        thread.start()
        return True

    def _refresh_now(self) -> dict[str, Any]:
        """Force public downloads only. Bypass the file TTL and retry delay, never a running request."""
        started, busy = [], []
        with self._schedule:
            for name in _SOURCES:
                if name == "datatft" and not datatft.supported(self.setdata):
                    continue
                try:
                    if self._launch(name, force=True):
                        started.append(name)
                    else:
                        busy.append(name)
                except Exception as exc:
                    self._failed(name, exc)
        return {"ok": True, "started": started, "already_running": busy}

    def refresh_due(self) -> bool:
        checked = False
        with self._schedule:
            now = time.time()
            for name, load in (("datatft", self.load_rank_bundle), ("metatft", self.load_stats_bundle), ("academy", self.check_sheets),
                               ("blitz", self.load_blitz_bundle), ("opgg", self.load_collab_bundle)):
                if now < getattr(self, _SOURCES[name].next_check):
                    continue
                checked = True
                try:
                    load()
                except Exception as exc:
                    self._failed(name, exc)
        return checked

    def _data_event(self, kind: str, **fields: Any) -> None:
        """A standalone monitor records the event on its timeline."""

    def _safe(self, fn: Callable[[], Any], where: str) -> None:
        try:
            fn()
        except Exception as exc:
            self._data_event("error", where=where, error=repr(exc))

    def republish(self) -> None:
        raise NotImplementedError

    def _run_sync(self, name: str, fetch: Callable[[], dict[str, Any]]) -> None:
        self._safe(self.republish, "publish")
        try:
            metadata = fetch()
            self._set_sync(name, state="ok", error=None, at=time.time(), **metadata)
        except Exception as exc:
            self._failed(name, exc)
        self._safe(self.republish, "publish")

    def _adopt_comps(self, *, meta: dict[str, Any] | None = None, blitz: dict[str, Any] | None = None) -> None:
        """A slow MetaTFT sync can finish after Blitz. Bind both to the latest successful copy,
        without modifying the comp objects already in use by readers and cached pages."""
        from .blitz import link_metatft

        with self._lock:
            if meta is None and self.bundle is not None:
                meta = {**self.bundle, "comps": copy.deepcopy(self.bundle["comps"])}
            if blitz is None and self.blitz is not None:
                blitz = {**self.blitz, "comps": copy.deepcopy(self.blitz["comps"])}
            if blitz is not None:
                blitz["metatft_linked"] = link_metatft(blitz["comps"], (meta or {}).get("comps"))
            tanks.apply(meta, blitz, self.setdata)
            self.bundle, self.blitz = meta, blitz

    def _stale(self, name: str, fetched: Any) -> bool:
        try:
            ts = float(fetched)
        except (TypeError, ValueError):
            ts = 0.0
        if not math.isfinite(ts) or ts <= 0 or ts > time.time() + BUNDLE_RECHECK_S:
            ts = 0.0
        self._set_sync(name, fetched_at=ts or None)
        hours = self._hours(name)
        return bool(hours and (not ts or time.time() - ts >= hours * 3600))

    def _new_cache(self, incoming: dict[str, Any] | None, current: dict[str, Any] | None) -> bool:
        """A different set or an older copy on disk cannot displace a good in-memory snapshot."""
        if not incoming or str(incoming.get("set_key", self.setdata.set_key)) != self.setdata.set_key:
            return False
        if current is None:
            return True
        try:
            new, old = float(incoming.get("fetched_at") or 0), float(current.get("fetched_at") or 0)
        except (TypeError, ValueError):
            return False
        return new > old or old > time.time() + BUNDLE_RECHECK_S

    def _accept_rank(self, bundle: dict[str, Any]) -> None:
        with self._lock:
            self.rank_bundle = bundle
            self._rank_sync = {**self._rank_sync, "fetched_at": bundle["fetched_at"], "patch": bundle["patch"],
                               "updated": bundle["updated"], "count": len(bundle["rows"]),
                               "detail_errors": bundle.get("detail_errors", 0)}

    def load_rank_bundle(self) -> None:
        self._next_rank_check = time.time() + BUNDLE_RECHECK_S
        if not datatft.supported(self.setdata) or self._running("datatft"):
            return
        cached = datatft.load_rank(self.setdata)
        if self._new_cache(cached, self.rank_bundle):
            self._accept_rank(cached)
        if self._stale("datatft", (self.rank_bundle or {}).get("fetched_at")):
            self._launch("datatft")

    def _refresh_rank(self, max_age: float) -> None:
        def publish(bundle: dict[str, Any]) -> None:
            self._accept_rank(bundle)
            self._safe(self.republish, "publish")

        def fetch() -> dict[str, Any]:
            self._accept_rank(datatft.sync_rank(self.setdata, publish=publish, force=max_age == 0))
            return {}

        self._run_sync("datatft", fetch)

    def load_stats_bundle(self) -> None:
        from .extstats import load_bundle, source_name

        self._next_bundle_check = time.time() + BUNDLE_RECHECK_S
        if self._running("metatft"):
            return
        meta = load_bundle(self.setdata.set_key)
        # Ranked and PBE cache files have the same name. A different queue must not
        # count as a successful cache hit, even if its download was just minutes ago.
        expected = source_name(self.setdata.channel)
        if meta and meta.get("source", expected) == expected and self._new_cache(meta, self.bundle):
            self._adopt_comps(meta=meta)
        if self._stale("metatft", (self.bundle or {}).get("fetched_at")):
            self._launch("metatft")

    def _refresh_bundle(self, max_age: float) -> None:
        from .extstats import Fetcher, sync_metatft
        from .stats import StatsDB

        def fetch() -> dict[str, Any]:
            db = StatsDB(self.stats_path)
            try:
                result = sync_metatft(self.setdata, db, Fetcher(max_age_s=max_age), force=max_age == 0, log=lambda m: None)
            finally:
                db.close()
            self._adopt_comps(meta=result["bundle"])
            self._data_event("stats_sync", counts=result["counts"])
            return {"fetched_at": result["bundle"].get("fetched_at")}

        self._run_sync("metatft", fetch)

    def load_blitz_bundle(self) -> None:
        from .blitz import load_blitz

        self._next_blitz_check = time.time() + BUNDLE_RECHECK_S
        if self._running("blitz"):
            return
        blitz = load_blitz(self.setdata.set_key)
        if self._new_cache(blitz, self.blitz):
            self._adopt_comps(blitz=blitz)
        if self._stale("blitz", (self.blitz or {}).get("fetched_at")) and time.time() >= self._blitz_retry_at:
            self._launch("blitz")

    def _refresh_blitz(self) -> None:
        from .blitz import sync_blitz

        def fetch() -> dict[str, Any]:
            with self._lock:
                comps = (self.bundle or {}).get("comps")
            blitz = sync_blitz(self.setdata, dict(self.cfg.get("blitz") or {}), metatft_comps=comps, log=lambda m: None)
            self._adopt_comps(blitz=blitz)
            self._data_event("blitz_sync", query=blitz["query"], comps=len(blitz["comps"]),
                             linked=blitz["metatft_linked"], note=blitz["note"])
            self._blitz_failures, self._blitz_retry_at = 0, 0.0
            return {"fetched_at": blitz.get("fetched_at")}

        self._run_sync("blitz", fetch)

    def load_collab_bundle(self) -> None:
        from .collab import group_list, load_collab

        self._next_collab_check = time.time() + BUNDLE_RECHECK_S
        if self._running("opgg"):
            return
        bundle = load_collab(self.setdata.set_key)
        if not self._new_cache(bundle, self.collab_bundle):
            bundle = self.collab_bundle
        if bundle is not self.collab_bundle or self.collab_groups is None:
            groups = group_list(self.setdata.set_key, bundle)
            with self._lock:
                self.collab_bundle, self.collab_groups = bundle, groups
        self._set_sync("opgg", patch=(bundle or {}).get("patch"), updated=(bundle or {}).get("updated"))
        if self._stale("opgg", (bundle or {}).get("fetched_at")) and time.time() >= self._collab_retry_at:
            self._launch("opgg")

    def _refresh_collab(self) -> None:
        from .collab import group_list, sync_collab

        def fetch() -> dict[str, Any]:
            bundle = sync_collab(self.setdata, log=lambda m: None)
            groups = group_list(self.setdata.set_key, bundle)
            with self._lock:
                self.collab_bundle, self.collab_groups = bundle, groups
            self._data_event("collab_sync", groups=len(bundle["groups"]), patch=bundle.get("patch"),
                             updated=bundle.get("updated"), check=bundle.get("check"))
            self._collab_failures, self._collab_retry_at = 0, 0.0
            return {k: bundle.get(k) for k in ("patch", "updated", "fetched_at")}

        self._run_sync("opgg", fetch)

    def check_sheets(self) -> None:
        from .importers import last_checked

        self._next_sheets_check = time.time() + BUNDLE_RECHECK_S
        if not self._running("academy") and self._stale("academy", last_checked(self.setdata.set_key)):
            self._launch("academy")

    def _refresh_sheets(self, max_age: float) -> None:
        from .importers import last_checked, refresh_academy

        def fetch() -> dict[str, Any]:
            result = refresh_academy(self.setdata, max_age, log=lambda m: None)
            status = {"fetched_at": last_checked(self.setdata.set_key) or time.time()}
            if result is not None:
                self._data_event("sheets_sync", **{k: result.get(k) for k in ("changed", "rated", "staged", "comps", "academy_updated")})
                status["academy_updated"] = result.get("academy_updated")
            return status

        self._run_sync("academy", fetch)

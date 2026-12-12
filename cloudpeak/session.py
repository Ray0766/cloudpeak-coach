"""One local panel, with a separate, opt-in lifetime for game observation."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .collab import Choice, state_block
from .comps import Lookup
from .games import recorded_games
from .hub import Hub
from .models import SetData, Sheets
from .plan import PlanStore
from .publicdata import PublicData
from .state import set_info


def _last_game() -> dict[str, Any] | None:
    rows = recorded_games()
    if not rows:
        return None
    latest = max(reversed(rows), key=lambda r: r["ended_at"] if isinstance(r.get("ended_at"), (int, float)) else 0)
    return {k: latest.get(k) for k in ("game_id", "placement", "placement_range", "queue", "ranked", "ended_at_text")}


class _LiveFeed:
    """Only this particular monitor can write through this feed. Closing it is irreversible."""

    def __init__(self, hub: Hub) -> None:
        self._hub = hub
        self._lock = threading.Lock()
        self._closed = False

    def close(self) -> None:
        with self._lock:
            self._closed = True

    def publish(self, state: dict[str, Any]) -> int:
        with self._lock:
            if self._closed:
                return self._hub.version
            return self._hub.publish({**state, "live_enabled": True, "live_available": True, "live_error": None})


class PanelSession(PublicData):
    """The panel owns the public data. Only an explicit mode change constructs a monitor.

    Changes, panel actions and refresh notifications are serialized by _gate. The capture
    loop only needs the separate public-data lock and its feed, so stop can safely join it.
    """

    def __init__(self, cfg: dict[str, Any], setdata: SetData, hub: Hub, plan: PlanStore,
                 get_sheets: Callable[[], Sheets], make_monitor: Callable[..., Any], say: Callable[[str], None]) -> None:
        super().__init__(cfg, setdata)
        self.hub, self.plan, self.get_sheets = hub, plan, get_sheets
        self._make_monitor, self._say = make_monitor, say
        self._gate = threading.RLock()
        self._closed = threading.Event()
        self._worker: threading.Thread | None = None
        self._feed: _LiveFeed | None = None
        self.monitor: Any = None
        self.live_available = bool((cfg.get("advisor") or {}).get("show_live", True))
        self.live_error: str | None = None
        self._choice = Choice()
        self._last_game = _last_game()
        self._loaded_sheets: Sheets | None = None
        self._observe_sheets()
        self._forget_lock()
        self._publish_data()

    def _forget_lock(self) -> None:
        try:
            self.plan.allow_locks(False)
        except OSError as exc:  # the lock was dropped in memory even if the file was not writable
            self._say(f"清除本局锁定时无法保存文件：{exc}")

    def _data_event(self, kind: str, **fields: Any) -> None:
        if kind == "error":
            self._say(f"数据更新失败（{fields.get('where')}）：{fields.get('error')}")

    def start(self) -> None:
        with self._gate:
            if self._worker is not None or self._closed.is_set():
                return
            self.refresh_due()  # cached data now, any network work in the sources' own threads
            self._publish_data()
            self._worker = threading.Thread(target=self._watch, name="cloudpeak-data", daemon=True)
            self._worker.start()

    def _watch(self) -> None:
        while not self._closed.wait(1.0):
            try:
                with self._gate:
                    if self._closed.is_set():
                        return
                    if self.monitor is not None and not self.monitor.running:
                        msg = (self.hub.snapshot()[1].get("capture") or {}).get("message") or ""
                        self._disable(msg if msg.startswith("启动失败") else "实时辅助意外停止，请重新开启")
                checked = self.refresh_due()
                if checked or self.get_sheets() is not self._loaded_sheets:
                    self.republish()
            except Exception as exc:
                self._data_event("error", where="panel", error=repr(exc))

    def stop(self) -> None:
        with self._gate:
            self._closed.set()
            self._disable()
        if self._worker is not None:
            self._worker.join()

    def mode(self) -> dict[str, Any]:
        return {"live_enabled": self.monitor is not None, "live_available": self.live_available, "live_error": self.live_error}

    def refresh_now(self) -> dict[str, Any]:
        """Queue a check of each public source, without constructing or changing a monitor."""
        with self._gate:
            if self._closed.is_set():
                raise RuntimeError("面板正在关闭")
            result = self._refresh_now()
            self.republish()
            if not result["started"] and not result["already_running"]:
                raise RuntimeError("公开资料刷新任务启动失败，请查看来源状态")
            return result

    def _observe_sheets(self) -> None:
        # The YAML files may change twice on the same date, with the same ratings and
        # comp counts. Signal a new revision only once the cache actually serves them.
        sheets = self.get_sheets()
        if sheets is self._loaded_sheets:
            return
        self._loaded_sheets = sheets
        self._set_sync("academy", revision=str(time.time_ns()), academy_updated=str(sheets.meta.get("academy_updated") or "") or None)

    def set_mode(self, enabled: bool) -> dict[str, Any]:
        with self._gate:
            if self._closed.is_set():
                raise RuntimeError("面板正在关闭")
            if enabled and not self.live_available:
                raise ValueError("配置已禁用实时辅助，请将 advisor.show_live 设为 true 后重启")
            if enabled and self.monitor is None:
                self._feed = _LiveFeed(self.hub)
                try:
                    self.live_error = None
                    self.plan.allow_locks(True)
                    self.monitor = self._make_monitor(self._feed, self)
                    self.monitor.collab_choice = self._choice
                    self.monitor._last_game = self._last_game
                    self._publish_data()
                    self.monitor.start()
                except Exception as exc:
                    self._disable(f"实时辅助启动失败：{exc}")
                    raise RuntimeError(self.live_error) from exc
            elif not enabled and (self.monitor is not None or self.live_error):
                self._disable()
                if self.live_error:
                    raise RuntimeError(self.live_error)
            return {"ok": True, **self.mode()}

    def _disable(self, error: str | None = None) -> None:
        if self._feed is not None:
            self._feed.close()
            self._feed = None
        if self.monitor is not None:
            try:
                self.monitor.stop()  # always joins the capture thread, even if the strip fails to close
            except Exception as exc:
                error = f"已停止采集，关闭游戏条时出错：{exc}"
                self._say(error)
            self.monitor = None
            self._last_game = _last_game() or self.hub.snapshot()[1].get("last_game") or self._last_game
        self._choice = Choice()
        self.live_error = error
        self._forget_lock()
        self._publish_data()

    def republish(self) -> None:
        with self._gate:
            if self._closed.is_set():
                return
            self._observe_sheets()
            if self.monitor is not None:
                self.monitor.republish()
            else:
                self._publish_data()

    def _publish_data(self) -> None:
        # Construct afresh. Never merge live contents into the data-only state.
        with self._lock:
            groups = self.collab_groups
            rec = {"fetched_at": (self.bundle or {}).get("fetched_at"), "sync": dict(self._sync)}
            blitz = {**self._blitz_sync, "fetched_at": (self.blitz or {}).get("fetched_at"),
                     "query": (self.blitz or {}).get("query"), "comps": len((self.blitz or {}).get("comps") or [])}
            rank_sync = dict(self._rank_sync)
            sheets_sync = dict(self._sheets_sync)
            collab_sync = {**self._collab_sync, "fetched_at": (self.collab_bundle or {}).get("fetched_at"),
                           "source": (groups or {}).get("source")}
        self.hub.publish({
            **self.mode(), "ts": time.time(), "set": set_info(self.setdata, self.get_sheets()),
            "plan": self.plan.get(), "last_game": self._last_game, "match": None, "offer": None, "last_offer": None,
            "capture": {"message": "启动中"} if self.monitor is not None else {},
            "advice_enabled": self.monitor is not None, "advice": None, "view": {"phase": "none"},
            "recommend": rec, "blitz": blitz, "rank_sync": rank_sync, "sheets_sync": sheets_sync, "collab_sync": collab_sync,
            "collab": state_block(groups, self._choice.view(groups), Lookup(self.setdata)),
        })

    def collab_act(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._gate:
            if self.monitor is not None:
                return self.monitor.collab_act(body)
            choice = self._choice.act(body, self.collab_groups)
            self._publish_data()
            return choice

    def augment_pick(self, aid: str, offer_id: Any, slot: int | None) -> dict[str, Any]:
        with self._gate:
            if self.monitor is None:
                raise ValueError("未开启实时辅助")
            return self.monitor.augment_pick(aid, offer_id, slot)

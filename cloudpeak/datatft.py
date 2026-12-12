"""DataTFT's public season leaderboard. Keep editorial order, carry and board identity intact.

The rank response contains the entire list and its own patch. Its per-guide metrics
have independent timestamps and no sample counts. Never join them by comp name.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .config import DATA_DIR
from .extstats import USER_AGENT, atomic_write_json
from .models import SetData
from .shareboard import parse_board

CACHE_DIR = DATA_DIR / "ext" / "datatft"
API = "https://api.datatft.com/team/"
MAX_BYTES = 2 * 1024 * 1024
DETAIL_TTL = 6 * 3600
Row = dict[str, Any]
Post = Callable[[str, Row], Row]


class RankError(ValueError):
    """The public response could not safely replace the last good board."""


def supported(sd: SetData) -> bool:
    return bool(sd.channel == "latest" and sd.set_key.isdecimal() and sd.champions)


def _post(page: str, params: Row) -> Row:
    request = urllib.request.Request(API + page, data=json.dumps(params).encode(), headers={
        "User-Agent": USER_AGENT, "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=12) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise RankError("云顶大数据返回内容过大")
    doc = json.loads(raw)
    if not isinstance(doc, dict) or doc.get("success") is not True or not isinstance(doc.get("data"), dict):
        raise RankError("云顶大数据未返回有效榜单，保留上次数据")
    return doc["data"]


def patch_key(value: Any) -> tuple[int, int, str] | None:
    m = re.fullmatch(r"(\d{1,3})\.(\d{1,3})([a-z]?)", str(value).strip().lower())
    return (int(m[1]), int(m[2]), m[3]) if m else None


def _valid_date(value: Any) -> bool:
    if not isinstance(value, str) or len(value) < 19 or value[10] not in "T ":
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _stamp(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def metadata(bundle: Row, *references: str | None) -> Row:
    """Only use other live sources as a warning, never overwrite the reported patch."""
    base = patch_key(bundle["patch"])
    newer = [p for value in references if (p := patch_key(value)) and base and p[0] == base[0] and p > base]
    ref = max(newer) if newer else None
    return {"patch": bundle["patch"], "updated": bundle["updated"], "count": len(bundle["rows"]),
            "detail_errors": bundle.get("detail_errors", 0),
            "newer_patch": f"{ref[0]}.{ref[1]}{ref[2]}" if ref else None}


def _number(n: Any, low: float, high: float) -> bool:
    return type(n) in (float, int) and math.isfinite(n) and low <= n <= high


def _check(bundle: Row, sd: SetData) -> None:
    patch = patch_key(bundle["patch"])
    if not patch or str(patch[0]) != sd.set_key or bundle["set_key"] != sd.set_key:
        raise RankError("云顶大数据赛季不匹配")
    if not _valid_date(bundle["updated"]) or not _number(bundle["fetched_at"], 1, time.time() + 300):
        raise RankError("主流榜时间无效")
    rows = bundle["rows"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise RankError("主流榜为空或数量异常")
    champs, items = sd.champion_by_id(), sd.item_by_id()
    ids = set()
    for c in rows:
        if type(c["id"]) is not int or not 0 < c["id"] < 10**10 or c["id"] in ids:
            raise RankError("主流榜存在无效或重复编号")
        ids.add(c["id"])
        if c["tier"] not in ("S", "A", "B", "C", "D") or not isinstance(c["name"], str) or not 0 < len(c["name"]) <= 100:
            raise RankError("主流榜评级或名称缺失")
        units = c["units"]
        names = {u["id"] for u in units}
        if not 1 <= len(units) <= 28 or len(names) != len(units) or c["carry"] not in names or not names <= champs.keys():
            raise RankError(f"阵容 {c['id']} 的弈子与本地赛季不符，请更新赛季资料")
        if any(not isinstance(u["items"], list) or len(u["items"]) > 3 or not set(u["items"]) <= items.keys() for u in units):
            raise RankError(f"阵容 {c['id']} 装备与本地赛季不符，请更新赛季资料")
        if any(u.get("star") is not None and (type(u["star"]) is not int or not 1 <= u["star"] <= 4) for u in units):
            raise RankError("主流榜星级无效")
        if not isinstance(c.get("badge", ""), str) or not isinstance(c.get("style", ""), str):
            raise RankError("主流榜格式有变")
        if any(k in c for k in ("avg_place", "top4", "win", "pick_raw", "detail_updated", "checked")) and not (_number(c["avg_place"], 1, 8) and _number(c["top4"], 0, 1)
                                    and _number(c["win"], 0, c["top4"]) and _number(c["pick_raw"], 0, 100)
                                    and _valid_date(c["detail_updated"]) and _number(c["checked"], 1, time.time() + 300)):
            raise RankError("主流榜明细数据异常")


def parse_rank(data: Row, sd: SetData) -> Row:
    rows = []
    for entry in data["list"]:
        units = [{"id": u["key"], "items": u.get("tftEquips") or [], "star": u.get("stars")} for u in entry["heros"]]
        heroes = {str(u["id"]): u["key"] for u in entry["heros"]}
        if len(heroes) != len(units):
            raise RankError("云顶大数据榜单弈子编号重复")
        carries = [u["key"] for u in entry["heros"] if str(u["id"]) == str(entry["heroId"])]
        if len(carries) != 1:
            raise RankError("云顶大数据榜单主 C 无法对应")
        rows.append({"id": entry["id"], "name": entry["title"].strip(), "tier": entry["tier"], "carry": carries[0],
                     "units": units, "heroes": heroes, "badge": str(entry.get("equipId") or ""), "hero_id": str(entry["heroId"])})
    bundle = {"set_key": sd.set_key, "patch": data["version"], "updated": data["updateTime"],
              "fetched_at": time.time(), "rows": rows}
    _check(bundle, sd)
    return bundle


def _metrics(data: Row, row: Row, sd: SetData) -> Row:
    if data["id"] != row["id"] or str(data["heroId"]) != row["hero_id"] or data["title"].strip() != row["name"]:
        raise RankError("阵容编号、标题或主 C 已变更")
    if not (_number(data["place"], 1, 8) and _number(data["top4"], 0, 100) and _number(data["won"], 0, data["top4"])
            and _number(data["playRate"], 0, 100) and _valid_date(data["updateTime"])):
        raise RankError("明细指标暂不可用")
    tags = data.get("tags") or []
    link = data.get("teamUrl")
    layout_id = hashlib.sha256(link.encode()).hexdigest() if isinstance(link, str) and 0 < len(link) <= 1024 else None
    return {"avg_place": data["place"], "top4": data["top4"] / 100, "win": data["won"] / 100,
            "pick_raw": data["playRate"], "style": " · ".join(t for t in tags if isinstance(t, str))[:50],
            "layout_id": layout_id, "guide": parse_board(link, sd, row["heroes"], layout_id) if layout_id else None,
            "detail_updated": data["updateTime"], "checked": time.time()}


def load_rank(sd: SetData, cache_dir: Path | None = None) -> Row | None:
    if not supported(sd):
        return None
    path = (cache_dir or CACHE_DIR) / f"rank-{sd.set_key}.json"
    try:
        bundle = json.loads(path.read_text("utf-8"))
        _check(bundle, sd)
        return bundle
    except (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError):
        return None


def sync_rank(sd: SetData, *, post: Post = _post, cache_dir: Path | None = None,
              publish: Callable[[Row], None] | None = None, force: bool = False) -> Row:
    """Publish the full rank immediately, then enrich it without holding up the panel.

    A revision/patch change invalidates all attached metrics. With the same revision
    and roster, reuse checked rows for six hours. No partial list replaces a good cache.
    """
    if not supported(sd):
        raise RankError("云顶大数据只提供正式服赛季榜单")
    previous = load_rank(sd, cache_dir)
    bundle = parse_rank(post("rank", {"season": sd.set_key}), sd)
    same = previous and patch_key(previous["patch"]) == patch_key(bundle["patch"])
    if previous and (patch_key(bundle["patch"]) < patch_key(previous["patch"]) or
                     same and _stamp(bundle["updated"]) < _stamp(previous["updated"])):
        raise RankError("来源返回了更旧的主流榜，已保留较新版本")
    if same and len(bundle["rows"]) * 2 < len(previous["rows"]):
        raise RankError("同一版本主流榜缺少过半阵容，暂保留上次完整榜单")
    cached = {c["id"]: c for c in previous["rows"]} if same and previous["updated"] == bundle["updated"] else {}
    pending = set()
    for row in bundle["rows"]:
        old = cached.get(row["id"])
        if old and all(old.get(k) == v for k, v in row.items()) and old.get("checked"):
            row.update(old)
            if not force and time.time() - row["checked"] < DETAIL_TTL:
                continue
        pending.add(row["id"])

    path = (cache_dir or CACHE_DIR) / f"rank-{sd.set_key}.json"
    def commit(current: Row) -> None:
        _check(current, sd)
        atomic_write_json(path, current)

    if pending and publish and (not cached or previous["rows"] != bundle["rows"]):
        commit(bundle)
        publish(bundle)
    rows = [dict(c) for c in bundle["rows"]]
    failed = streak = 0
    for index, row in enumerate(rows):
        if row["id"] not in pending:
            continue
        try:
            extra = _metrics(post("strategy", {"id": row["id"]}), row, sd)
            if row.get("detail_updated") and _stamp(row["detail_updated"]) > _stamp(extra["detail_updated"]):
                raise RankError("来源返回了更早的明细")
            row.update(extra)
            streak = 0
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
            failed += 1
            streak += 1
            if streak >= 3 or isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403, 429):
                failed += sum(c["id"] in pending for c in rows[index + 1:])
                break
    result = {**bundle, "rows": rows, "detail_errors": failed, "fetched_at": time.time()}
    commit(result)
    return result

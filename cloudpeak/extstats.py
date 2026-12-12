"""Import aggregated statistics from MetaTFT's public JSON endpoints into the local stats store.

What is imported (all with sample sizes):
* unit        - every champion's placement distribution            (tft-stat-api/units)
* item        - every item's placement distribution                (tft-stat-api/items)
* unit_item   - per champion: each item it carries                 (tft-stat-api/unit_detail_items)
* unit_build  - per champion: full three-item builds               (same endpoint)
* comps       - comp clusters with average placement and the best
                build per unit inside each comp                    (tft-comps-api/comps_data)
* augment tiers (letters, not statistics), overall and per comp, only when
  the published tier list is for the requested set.

The bundle (data/ext/metatft/bundle-<set>.json) also carries ``unit_items``
(``unit_item_table``): every unit's baseline and its per-item placements, for
in-game item advice (cloudpeak.items) without the database.

Augment win rates / average placements are not imported because no source
publishes them: Riot removed augments from match data in patch 14.23.

Raw responses are cached under data/ext/metatft/ and refreshed after
``refresh_hours``. Requests are few (about one per champion per refresh) and
sent with an honest User-Agent.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence

from .config import DATA_DIR
from .models import SetData
from .stats import StatsDB

BASE = "https://api-hc.metatft.com"
USER_AGENT = "cloudpeak-coach/0.1 (personal use)"
CACHE_DIR = DATA_DIR / "ext" / "metatft"
MAX_BYTES = 20 * 1024 * 1024

Log = Callable[[str], None]


class ExtError(RuntimeError):
    pass


def queue_for(channel: str) -> str:
    """MetaTFT queue parameter: 'pbe' for the PBE set, 1100 (ranked) for live."""
    return "pbe" if channel == "pbe" else "1100"


def source_name(channel: str) -> str:
    return "metatft-pbe" if channel == "pbe" else "metatft"


COMPS_PATH = "/tft-comps-api/comps_data?queue={queue}"  # the sync's first request: its set decides the whole sync


def _get(path: str, timeout: float = 40.0) -> Any:
    req = urllib.request.Request(BASE + path, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise ExtError(f"HTTP {exc.code}：{path}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ExtError(f"无法访问 {BASE}{path}：{exc}") from exc
    if len(raw) > MAX_BYTES:
        raise ExtError(f"响应过大：{path}")
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise ExtError(f"不是合法的 JSON：{path}") from exc


def atomic_write_json(target: Path, data: Any) -> None:
    """Write via a temp file unique to this writer, then replace (safe with a concurrent CLI and live loop)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        for attempt in range(5):
            try:
                os.replace(tmp, target)
                return
            except PermissionError:  # Windows: a reader has the target open for a moment
                if attempt == 4:
                    raise
                time.sleep(0.2)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class Fetcher:
    """GET with an on-disk cache (data/ext/metatft/<name>.json) and a maximum age."""

    def __init__(self, cache_dir: Path | None = None, max_age_s: float = 6 * 3600, get=_get, pause_s: float = 0.3) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else CACHE_DIR
        self.max_age_s = max_age_s
        self._get = get
        self.pause_s = pause_s
        self.requests = 0

    def fetch(self, name: str, path: str, force: bool = False) -> Any:
        target = self.cache_dir / f"{name}.json"
        if not force and target.exists() and time.time() - target.stat().st_mtime < self.max_age_s:
            return json.loads(target.read_text(encoding="utf-8"))
        if self.requests:
            time.sleep(self.pause_s)
        data = self._get(path)
        self.requests += 1
        if not isinstance(data, dict):
            raise ExtError(f"返回的不是 JSON 对象：{path}")  # never cache an error page or a changed shape
        atomic_write_json(target, data)
        return data

    def cached(self, name: str) -> Any | None:
        target = self.cache_dir / f"{name}.json"
        try:
            return json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


# ------------------------------------------------------------------ parsing


def summarize_places(places: Any) -> dict[str, Any] | None:
    """[n1..n8] placement histogram -> games, average placement, top-4 rate, win rate."""
    if not isinstance(places, list) or len(places) != 8:
        return None
    try:
        counts = [max(0, int(c)) for c in places]
    except (TypeError, ValueError):
        return None
    games = sum(counts)
    if games <= 0:
        return None
    return {
        "games": games,
        "avg_place": sum((i + 1) * c for i, c in enumerate(counts)) / games,
        "top4": sum(counts[:4]) / games,
        "win": counts[0] / games,
    }


def _set_of(doc: Any) -> str:
    return str(doc.get("tft_set") or "").replace("TFTSet", "") if isinstance(doc, dict) else ""


def resolved_patch(document: Any) -> dict[str, str] | None:
    """The reporting window of MetaTFT's unit and item statistics, including its hotfix.

    The season lookup, comp clusters and other providers have separate versions. Never
    infer a hotfix from one of those, or from the date a cache was downloaded.
    """
    raw = document.get("resolved_patch") if isinstance(document, dict) else None
    if not isinstance(raw, dict) or not isinstance(raw.get("patch"), str):
        return None
    base = re.fullmatch(r"(\d+\.\d+(?:\.\d+)?)([a-z]?)", raw["patch"].strip().lower())
    suffix = raw.get("b_patch_version") or ""
    if not base or not isinstance(suffix, str):
        return None
    suffix = suffix.strip().lower() or base[2]
    if not re.fullmatch("[a-z]?", suffix) or (base[2] and base[2] != suffix):
        return None
    return {"patch": base[1], "b_patch_version": suffix}


def _same_window(doc: Any, set_key: str, queue: str, patch: dict[str, str] | None = None) -> bool:
    """Leave unmarked legacy documents usable, but reject any explicit conflict."""
    if not isinstance(doc, dict) or _set_of(doc) not in ("", set_key):
        return False
    if doc.get("queue_id") is not None and str(doc["queue_id"]) != queue:
        return False
    return patch is None or doc.get("resolved_patch") is None or resolved_patch(doc) == patch


def filter_stat_docs(docs: dict[str, Any], set_key: str, queue: str) -> dict[str, Any]:
    """Exclude, for example, a previous hotfix's unit files left in the same queue's cache."""
    units = docs.get("units")
    if not _same_window(units, set_key, queue):
        units = None
    patch = resolved_patch(units)
    items = docs.get("items")
    return {
        "units": units,
        "items": items if _same_window(items, set_key, queue, patch) else None,
        "unit_items": {uid: doc for uid, doc in docs["unit_items"].items() if _same_window(doc, set_key, queue, patch)},
    }


def _results_list(doc: Any) -> list:
    r = doc.get("results") if isinstance(doc, dict) else None
    return r if isinstance(r, list) else []


def parse_units(doc: Any, set_key: str, source: str, known: set[str]) -> list[dict[str, Any]]:
    rows = []
    for r in _results_list(doc):
        uid = r.get("unit") if isinstance(r, dict) else None
        st = summarize_places(r.get("places")) if isinstance(r, dict) else None
        if uid in known and st:
            rows.append({"source": source, "set_key": set_key, "kind": "unit", "key1": uid, **st})
    return rows


def parse_items(doc: Any, set_key: str, source: str, known: set[str]) -> list[dict[str, Any]]:
    rows = []
    for r in _results_list(doc):
        iid = r.get("itemName") if isinstance(r, dict) else None
        st = summarize_places(r.get("places")) if isinstance(r, dict) else None
        if iid in known and st:
            rows.append({"source": source, "set_key": set_key, "kind": "item", "key1": iid, **st})
    return rows


def parse_unit_items(doc: Any, unit_id: str, set_key: str, source: str) -> list[dict[str, Any]]:
    rows = []
    if not isinstance(doc, dict):
        return rows
    for r in doc.get("items") if isinstance(doc.get("items"), list) else []:
        if not isinstance(r, dict):
            continue
        name = str(r.get("itemName") or "")
        item, _, copies = name.rpartition("-")
        if not item or copies != "1":  # "-1": carries at least this item; "-2" (two copies) is skipped
            continue
        st = summarize_places(r.get("places"))
        if st:
            rows.append({"source": source, "set_key": set_key, "kind": "unit_item", "key1": unit_id, "key2": item, **st})
    for r in doc.get("builds") if isinstance(doc.get("builds"), list) else []:
        if not isinstance(r, dict) or not r.get("buildNames"):
            continue
        st = summarize_places(r.get("places"))
        if st:
            rows.append({"source": source, "set_key": set_key, "kind": "unit_build", "key1": unit_id, "key2": str(r["buildNames"]), **st})
    return rows


UNIT_ITEMS_KEY = "unit_items"  # the bundle key of ``unit_item_table``


RATE_KEYS = ("top4", "win")  # kept per row since 2026-12-07 (a comp's 光明装 picks show them: pages.radiant_picks)
BUILDS_KEY = "unit_builds"  # since 2026-12-07: every unit's three-item builds (a comp's main tank is built by them: tanks.py)
BUILD_KEEP_GAMES = 100  # a build kept in the bundle from this many boards (tanks.TANK_MIN_GAMES is 500); the totals count all


def _stat(places: Any) -> dict[str, Any] | None:
    st = summarize_places(places)
    return _compact(st) if st else None


def _compact(st: dict[str, Any]) -> dict[str, Any]:
    return {"games": st["games"], "avg_place": round(st["avg_place"], 4), **{k: round(st[k], 4) for k in RATE_KEYS}}


def unit_item_table(
    units_doc: Any, items_doc: Any, unit_docs: dict[str, Any], set_key: str, source: str
) -> dict[str, Any] | None:
    """Per-unit item statistics of one MetaTFT window, compact, for in-game item advice.

    ``units_doc`` / ``items_doc``: tft-stat-api/units and /items; ``unit_docs``: {unit id:
    unit_detail_items document}. Documents of another set are skipped. Returns
    {"source", "set_key", "updated" (ms epoch of the units document), "units": {unit: {games,
    avg_place, top4, win}} (the unit's baseline), "items": {item: {games, avg_place, top4, win}} (item
    overall), "unit_items": {unit: {item: {games, avg_place, top4, win}}} (boards where the unit held
    >= 1 copy), "unit_builds": {unit: {games, avg_place (all its listed three-item boards: the 弈子 page's
    三神装 population), "builds": {"item|item|item" (ids sorted): {games, avg_place, top4, win}} (the builds
    of BUILD_KEEP_GAMES+ boards)}}}, or None when there is no unit baseline at all."""

    queue = "pbe" if source.endswith("-pbe") else "1100"
    if not _same_window(units_doc, set_key, queue):
        return None
    patch = resolved_patch(units_doc)
    units: dict[str, Any] = {}
    for r in _results_list(units_doc):
        st = _stat(r.get("places")) if isinstance(r, dict) else None
        if st and isinstance(r.get("unit"), str):
            units[r["unit"]] = st
    if not units:
        return None
    items: dict[str, Any] = {}
    for r in _results_list(items_doc) if _same_window(items_doc, set_key, queue, patch) else []:
        st = _stat(r.get("places")) if isinstance(r, dict) else None
        if st and isinstance(r.get("itemName"), str):
            items[r["itemName"]] = st
    per_unit: dict[str, dict[str, Any]] = {}
    per_builds: dict[str, dict[str, Any]] = {}
    for uid, doc in unit_docs.items():
        if not _same_window(doc, set_key, queue, patch):
            continue
        rows, builds, n, s = {}, {}, 0, 0.0
        for r in parse_unit_items(doc, uid, set_key, source):
            if r["kind"] == "unit_item":
                rows[r["key2"]] = _compact(r)
            elif r["kind"] == "unit_build":
                names = str(r["key2"]).split("|")
                if len(names) != 3 or not all(names):
                    continue
                n, s = n + r["games"], s + r["games"] * r["avg_place"]
                if r["games"] >= BUILD_KEEP_GAMES:
                    builds["|".join(sorted(names))] = _compact(r)
        if rows:
            per_unit[uid] = rows
        if n:
            per_builds[uid] = {"games": n, "avg_place": round(s / n, 4), "builds": builds}
    updated = units_doc.get("updated") if isinstance(units_doc, dict) else None
    return {"source": source, "set_key": set_key, "updated": updated, "units": units, "items": items, "unit_items": per_unit,
            BUILDS_KEY: per_builds, **({"resolved_patch": patch} if patch else {})}


def load_unit_items(set_key: str, cache_dir: Path | None = None, queue: str = "pbe") -> dict[str, Any] | None:
    """``unit_item_table`` from the raw documents a sync left in the cache (no network)."""
    folder = Path(cache_dir) if cache_dir is not None else CACHE_DIR

    def read(path: Path) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    prefix = f"unit-items-{queue}-"
    docs = {p.stem[len(prefix):]: read(p) for p in sorted(folder.glob(prefix + "*.json"))}
    return unit_item_table(read(folder / f"units-{queue}.json"), read(folder / f"items-{queue}.json"), docs, set_key,
                           source_name("pbe" if queue == "pbe" else "latest"))


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def cluster_augments(c: dict[str, Any], name_parts: Sequence[str]) -> list[str]:
    """The augments a MetaTFT comp cluster is defined by: the ids in its ``name_string`` that are none of its name's
    units / traits ("DA_Renekton19_HeroAugment, DA_Zac19" -> the Renekton hero augment). 10 of the 60 PBE clusters of
    2026-11-27 are clustered on a hero augment: their boards are the boards of players who took it."""
    parts = set(name_parts) | {u.strip() for u in str(c.get("units_string") or "").split(",")} |         {t.strip().split("_")[0] for t in str(c.get("traits_string") or "").split(",")}
    return [t.strip() for t in str(c.get("name_string") or "").split(",") if t.strip() and t.strip() not in parts and "Augment" in t]


def _raw_cluster_augments(folder: Path, queue: str) -> dict[str, list[str]] | None:
    """``{cluster id: cluster_augments}`` from the raw comps document a sync left in the cache (no network); None
    when it is gone."""
    try:
        doc = json.loads((folder / f"comps-{queue}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {c["id"]: c["augments"] for c in parse_comps(doc)}


def parse_comps(doc: Any) -> list[dict[str, Any]]:
    """Comp clusters in a compact form the recommender reads. Entries without numbers are skipped."""
    results = doc.get("results") if isinstance(doc, dict) else None
    data = results.get("data") if isinstance(results, dict) else None
    details = data.get("cluster_details") if isinstance(data, dict) else None
    comps = []
    for cid, c in (details.items() if isinstance(details, dict) else []):
        if not isinstance(c, dict):
            continue
        overall = c.get("overall") if isinstance(c.get("overall"), dict) else {}
        count, avg = _num(overall.get("count")), _num(overall.get("avg"))
        units = [u.strip() for u in str(c.get("units_string") or "").split(",") if u.strip()]
        if not units or not count or avg is None:
            continue
        builds = []
        for b in c.get("builds") or []:
            if not isinstance(b, dict) or not isinstance(b.get("unit"), str) or not isinstance(b.get("buildName"), list):
                continue
            b_avg, b_count = _num(b.get("avg")), _num(b.get("count"))
            if b_avg is None or not b_count:
                continue
            builds.append(
                {
                    "unit": b["unit"],
                    "items": [str(i) for i in b["buildName"] if isinstance(i, str)],
                    "games": int(b_count),
                    "avg_place": b_avg,
                    "place_change": _num(b.get("place_change")),
                }
            )
        name_parts = [n["name"] for n in (c.get("name") or []) if isinstance(n, dict) and isinstance(n.get("name"), str)]
        comps.append(
            {
                "id": str(c.get("Cluster") or cid),
                "units": units,
                "traits": [t.strip() for t in str(c.get("traits_string") or "").split(",") if t.strip()],
                "name_parts": name_parts,
                "augments": cluster_augments(c, name_parts),
                "games": int(count),
                "avg_place": avg,
                "builds": builds,
                "levelling": str(c.get("levelling") or ""),
                "difficulty": c.get("difficulty"),
            }
        )
    comps.sort(key=lambda c: c["avg_place"])
    return comps


def parse_augment_tiers(doc: Any, set_key: str) -> dict[str, str]:
    """{augment id: letter} from the curated list, only when it is for this set."""
    if not isinstance(doc, dict) or str(doc.get("tier_list_set") or "").replace("TFTSet", "") != set_key:
        return {}
    out: dict[str, str] = {}
    outer = doc.get("content") if isinstance(doc.get("content"), dict) else {}
    inner = outer.get("content") if isinstance(outer.get("content"), dict) else {}
    tiers = inner.get("tierList") if isinstance(inner.get("tierList"), list) else []
    for tier in tiers:
        label = str(tier.get("label") or "").strip().upper()[:2] if isinstance(tier, dict) else ""
        for entry in (tier.get("content") or []) if isinstance(tier, dict) else []:
            if isinstance(entry, dict) and entry.get("id") and label:
                out.setdefault(entry["id"], label)
    return out


def parse_comp_augment_tiers(doc: Any, set_key: str) -> dict[str, dict[str, str]]:
    if _set_of(doc) != set_key or not isinstance(doc.get("results"), dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for cid, entry in doc["results"].items():
        augments = entry.get("augments") if isinstance(entry, dict) else None
        for a in augments if isinstance(augments, list) else []:
            if isinstance(a, dict) and a.get("id") and a.get("tier"):
                out.setdefault(str(cid), {})[a["id"]] = str(a["tier"]).upper()
    return out


# ------------------------------------------------------------------- import


def _stamp_patch(bundle: dict[str, Any], patch: dict[str, str] | None) -> None:
    if patch:
        bundle["resolved_patch"] = patch
        bundle["unit_patch"] = patch["patch"] + patch["b_patch_version"]


def sync_metatft(
    setdata: SetData,
    db: StatsDB,
    fetcher: Fetcher | None = None,
    *,
    force: bool = False,
    log: Log = print,
) -> dict[str, Any]:
    """Refresh everything for the set. Returns counts per kind and the comp list."""
    fetcher = fetcher or Fetcher()
    q = queue_for(setdata.channel)
    source = source_name(setdata.channel)
    set_key = setdata.set_key
    champ_ids = {c.id for c in setdata.champions}
    item_ids = {i.id for i in setdata.items}
    counts: dict[str, int] = {}

    def check_set(doc: Any, what: str) -> bool:
        got = _set_of(doc)
        if got and got != set_key:
            log(f"  {what}：数据是第 {got} 赛季，不是第 {set_key} 赛季，跳过")
            return False
        return True

    previous = load_bundle(set_key, fetcher.cache_dir)
    comps_doc = fetcher.fetch(f"comps-{q}", COMPS_PATH.format(queue=q), force)
    comps = parse_comps(comps_doc) if check_set(comps_doc, "阵容") else []
    if not comps:
        # keep the last good data rather than replacing it with nothing for refresh_hours,
        # and drop the cached document so the next retry asks MetaTFT again
        try:
            (fetcher.cache_dir / f"comps-{q}.json").unlink()
        except OSError:
            pass
        raise ExtError("阵容数据为空或赛季不符，保留上一次的数据" + ("" if previous and previous.get("comps") else "（目前没有可用数据）"))

    units = fetcher.fetch(f"units-{q}", f"/tft-stat-api/units?queue={q}&patch=current&days=3&permit_filter_adjustment=true", force)
    items = fetcher.fetch(f"items-{q}", f"/tft-stat-api/items?queue={q}&patch=current&days=3&permit_filter_adjustment=true", force)
    patch = resolved_patch(units)
    if not _same_window(units, set_key, q) or not _same_window(items, set_key, q, patch):
        raise ExtError("MetaTFT 弈子与装备统计的赛季、队列或版本不一致，保留上一次的数据")
    counts["unit"] = db.put_ext(parse_units(units, set_key, source, champ_ids), replace=(source, set_key, "unit"))
    counts["item"] = db.put_ext(parse_items(items, set_key, source, item_ids), replace=(source, set_key, "item"))
    counts["comp"] = db.put_ext(
        ({"source": source, "set_key": set_key, "kind": "comp", "key1": c["id"], "games": c["games"], "avg_place": c["avg_place"]}
         for c in comps),
        replace=(source, set_key, "comp"),
    )

    # per-champion item stats: every champion that appears in a comp, plus every shop champion with unit stats
    wanted = sorted({u for c in comps for u in c["units"] if u in champ_ids} | {r["key1"] for r in parse_units(units, set_key, source, champ_ids)})
    n_ui = 0
    unit_docs: dict[str, Any] = {}
    for i, uid in enumerate(wanted, 1):
        try:
            doc = fetcher.fetch(f"unit-items-{q}-{uid}", f"/tft-stat-api/unit_detail_items?queue={q}&patch=current&days=3&unit={uid}", force)
        except ExtError as exc:
            log(f"  {uid}：{exc}")
            continue
        if not _same_window(doc, set_key, q, patch):
            log(f"  {uid}：装备明细与弈子统计的赛季、队列或版本不符，已跳过")
            continue
        unit_docs[uid] = doc
        rows = parse_unit_items(doc, uid, set_key, source)
        n_ui += db.put_ext([r for r in rows if r["kind"] == "unit_item"], replace=(source, set_key, "unit_item", uid))
        n_ui += db.put_ext([r for r in rows if r["kind"] == "unit_build"], replace=(source, set_key, "unit_build", uid))
        if i % 20 == 0:
            log(f"  棋子装备统计 {i}/{len(wanted)}")
    counts["unit_item+build"] = n_ui

    aug = fetcher.fetch(f"augment-tiers-{q}", f"/tft-stat-api/augments_tiers?queue={q}", force)
    tiers = parse_augment_tiers(aug, set_key)
    comp_aug = fetcher.fetch(f"comp-augment-tiers-{q}", f"/tft-comps-api/comp_augment_tiers?queue={q}", force)
    comp_tiers = parse_comp_augment_tiers(comp_aug, set_key)
    counts["augment_tier"] = len(tiers)
    counts["comp_augment_tier"] = sum(len(v) for v in comp_tiers.values())

    bundle = {
        "set_key": set_key,
        "source": source,
        "fetched_at": time.time(),
        "comps": comps,
        "augment_tiers": tiers,
        "comp_augment_tiers": comp_tiers,
        UNIT_ITEMS_KEY: unit_item_table(units, items, unit_docs, set_key, source),
    }
    _stamp_patch(bundle, patch)
    atomic_write_json(fetcher.cache_dir / f"bundle-{set_key}.json", bundle)
    counts["requests"] = fetcher.requests
    return {"counts": counts, "bundle": bundle}


def queue_set(channel: str, get: Callable[[str], Any] | None = None) -> tuple[str, int]:
    """(set key, comps) of the comp data MetaTFT serves now for ``channel``'s queue: the document ``sync_metatft``
    asks first and judges the same way (another set, or no comp in it: nothing is synced). One request, nothing
    cached or written; raises ExtError when MetaTFT cannot be reached. ``get(path)`` replaces the request."""
    doc = (get or _get)(COMPS_PATH.format(queue=queue_for(channel)))
    return _set_of(doc), len(parse_comps(doc))


def _without_rates(table: Any) -> bool:
    """A unit x item table written before its rows kept ``RATE_KEYS`` or it kept the builds (``BUILDS_KEY``)."""
    if not isinstance(table, dict) or not isinstance(table.get("unit_items"), dict):
        return False
    row = next((r for rows in table["unit_items"].values() if isinstance(rows, dict) for r in rows.values()), None)
    return isinstance(row, dict) and (any(k not in row for k in RATE_KEYS) or BUILDS_KEY not in table)


_RATES_MEMO: dict[tuple[str, int, int, str], Any] = {}  # (bundle path, mtime, size, its table's ``updated``) -> the table with rates


def _with_rates(path: Path, table: dict[str, Any], set_key: str, cache_dir: Path | None, queue: str) -> dict[str, Any]:
    """``table`` read again from the same sync's raw documents with the rates (the units document's ``updated``
    the same); as it is when they are gone or newer. Read once per bundle file (the live loop loads it every few
    minutes)."""
    try:
        st = path.stat()
    except OSError:
        return table
    key = (str(path), st.st_mtime_ns, st.st_size, str(table.get("updated")))
    if key not in _RATES_MEMO:
        _RATES_MEMO.clear()
        fresh = load_unit_items(set_key, cache_dir, queue)
        ok = fresh is not None and fresh.get("updated") == table.get("updated") and not _without_rates(fresh)
        _RATES_MEMO[key] = fresh if ok else None
    return _RATES_MEMO[key] or table


def _bundle_patch(data: dict[str, Any], path: Path, set_key: str, queue: str) -> dict[str, str] | None:
    """Resolve a legacy bundle in memory only. File copy times can be misleading:
    when the bundle identifies its unit snapshot, insist on that exact upstream timestamp."""
    table = data.get(UNIT_ITEMS_KEY)
    patch = resolved_patch(data) or resolved_patch(table)
    if patch:
        return patch
    if data.get("unit_patch"):  # a bundle which persisted the display label alone
        return resolved_patch({"resolved_patch": {"patch": data["unit_patch"]}})
    if UNIT_ITEMS_KEY in data and not isinstance(table, dict):
        return None
    raw = path.parent / f"units-{queue}.json"
    try:
        doc = json.loads(raw.read_bytes())
        if _set_of(doc) != str(set_key) or not _same_window(doc, set_key, queue):
            return None
        expected = (table or {}).get("updated")
        if expected is not None:
            if doc.get("updated") != expected:
                return None
        elif raw.stat().st_mtime_ns > path.stat().st_mtime_ns:
            return None
    except (OSError, ValueError):
        return None
    return resolved_patch(doc)


def load_bundle(set_key: str, cache_dir: Path | None = None) -> dict[str, Any] | None:
    """The cached bundle. One written before ``unit_items`` existed gets that table from the raw
    documents of the same sync, still in the cache (None when they are gone); one written before the
    table's rows kept the top-4 / win rates, or the builds, gets them the same way (``_with_rates``)."""
    path = (Path(cache_dir) if cache_dir is not None else CACHE_DIR) / f"bundle-{set_key}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not (isinstance(data, dict) and isinstance(data.get("comps"), list)):
        return None
    queue = "pbe" if str(data.get("source") or "").endswith("-pbe") else "1100"
    _stamp_patch(data, _bundle_patch(data, path, set_key, queue))
    if UNIT_ITEMS_KEY not in data:
        data[UNIT_ITEMS_KEY] = load_unit_items(set_key, cache_dir, queue)
    elif _without_rates(data[UNIT_ITEMS_KEY]):
        data[UNIT_ITEMS_KEY] = _with_rates(path, data[UNIT_ITEMS_KEY], set_key, cache_dir, queue)
    if any(isinstance(c, dict) and "augments" not in c for c in data["comps"]):  # written before clusters kept their augments
        raw = _raw_cluster_augments(path.parent, queue) or {}
        for c in data["comps"]:
            if isinstance(c, dict) and "augments" not in c:
                c["augments"] = list(raw.get(str(c.get("id")), []))
    return data

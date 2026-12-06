"""Comp guides from Blitz's public data API (``analyzed_comps``), cached under data/ext/blitz/.

What this adds over the MetaTFT comp clusters: per comp, the level each stage is
reached at and the gold rolled per level (``strategy``), the conditions that move
the average placement most (``win_conditions``: e.g. Ziggs 3-star), the items and
who holds them, carousel priority, positions and recommended augments.

The endpoint is undocumented. Facts measured on 2026-11-24:

* a query must name ``region``, ``rank`` and ``mode``; ``patch`` is optional and
  defaults to "latest", which is the live set (Set 18, patch 16.23, on that day)
* the PBE set has its own patch number (Set 19 = 16.24); a patch with no data
  answers 200 with an empty list, so probing the next numbers is cheap
* only ``region=WORLD&rank=ALL`` returned comps, also for the live set (NA, KR,
  OC1, OCE, CHALLENGER, MASTER_PLUS ... all came back empty). The configured
  region / rank are tried first and the import falls back to WORLD / ALL, saying so.

Nothing is sent but these query parameters; the User-Agent is the tool's name.
Ids are mapped onto the synced set data ids; each comp is linked to the MetaTFT
comp with the most units in common when there is one.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .config import DATA_DIR
from .extstats import USER_AGENT, atomic_write_json
from .models import SetData
from .stats import unit_alias_map

URL = "https://data.v2.iesdev.com/api/v1/query_objects/prod/tft/analyzed_comps"
CACHE_DIR = DATA_DIR / "ext" / "blitz"
MAX_BYTES = 30 * 1024 * 1024
DEFAULT_QUERY = {"region": "WORLD", "rank": "ALL", "mode": "NORMAL"}
SET_MATCH_MIN = 0.8  # share of a response's units that must be in the set data for it to be this set
METATFT_LINK_MIN = 0.5  # shared units / larger comp size for a Blitz comp to count as that MetaTFT comp

Get = Callable[[dict[str, str]], Any]
Log = Callable[[str], None]


class BlitzError(RuntimeError):
    pass


def _get(params: dict[str, str], timeout: float = 60.0) -> Any:
    url = URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise BlitzError(f"HTTP {exc.code}：{url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BlitzError(f"无法访问 {url}：{exc}") from exc
    if len(raw) > MAX_BYTES:
        raise BlitzError(f"响应过大：{url}")
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise BlitzError(f"不是合法的 JSON：{url}") from exc


# ------------------------------------------------------------------ parsing


def _num(value: Any, digits: int = 4) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(float(value), digits)


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _stage(value: Any) -> str | None:
    """Blitz writes stages as "3.2"; the HUD and the rest of the code use "3-2"."""
    m = re.fullmatch(r"\s*(\d)\s*[.\-]\s*(\d)\s*", str(value or ""))
    return f"{m.group(1)}-{m.group(2)}" if m else None


def _stage_key(stage: str) -> tuple[int, int]:
    a, _, b = stage.partition("-")
    return (int(a), int(b))


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


class _Ids:
    """Map Blitz unit ids onto set data ids; remember the ones that are not there."""

    def __init__(self, setdata: SetData) -> None:
        self.alias = unit_alias_map(setdata)
        self.champs = {c.id for c in setdata.champions}
        self.unknown: set[str] = set()

    def unit(self, raw: Any) -> str:
        raw = str(raw or "")
        if raw in self.champs:
            return raw
        mapped = self.alias.get(raw)
        if mapped:
            return mapped
        self.unknown.add(raw)
        return raw

    def name_part(self, raw: str) -> str:
        """A comp name token: a unit (mapped like any unit) or a trait id (kept)."""
        return raw if raw in self.champs else self.alias.get(raw, raw)

    @staticmethod
    def star(value: Any) -> int | float | None:
        v = _num(value, 1)
        return int(v) if v is not None and v.is_integer() else v


def _condition(entry: dict[str, Any], ids: _Ids) -> dict[str, Any] | None:
    kind = entry.get("type")
    name = entry.get("name")
    if kind not in ("unit", "item", "trait") or not isinstance(name, str):
        return None
    return {
        "type": kind,
        "id": ids.unit(name) if kind == "unit" else name,
        "star": _int(entry.get("unit_star_level")),
        "subtype": str(entry.get("subtype") or ""),  # unit: star level; trait: unit count; item: other/emblem/ornn/...
        "rank": _int(entry.get("condition_rank")),
        "avg_placement": _num(entry.get("avg_placement")),
        "avg_placement_without": _num(entry.get("avg_placement_without")),
        "improvement": _num(entry.get("avg_placement_improvement")),
        "pick_rate": _num(entry.get("pick_rate")),
        "tier": _int(entry.get("tier")),
        "score": _num(entry.get("score")),
    }


def _gold_by(raw: Any, key: Callable[[str], str | None]) -> dict[str, int]:
    out: dict[str, int] = {}
    for k, v in raw.items() if isinstance(raw, dict) else []:
        kk, vv = key(str(k)), _int(v)
        if kk is not None and vv is not None:
            out[kk] = vv
    return out


def _strategy(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    level = lambda k: k if k.isdigit() else None  # noqa: E731
    level_stage = {}
    for lvl, st in (raw.get("level_stage") or {}).items() if isinstance(raw.get("level_stage"), dict) else []:
        stage = _stage(st)
        if str(lvl).isdigit() and stage:
            level_stage[str(lvl)] = stage
    by_round = {}
    for name in ("round_leveling_gold", "round_rolling_gold"):
        gold = _gold_by(raw.get(name), _stage)
        by_round[name] = {k: gold[k] for k in sorted(gold, key=_stage_key)}
    return {
        "type": str(raw.get("type") or ""),
        "level_stage": dict(sorted(level_stage.items(), key=lambda kv: int(kv[0]))),
        "level_rolling_gold": dict(sorted(_gold_by(raw.get("level_rolling_gold"), level).items(), key=lambda kv: int(kv[0]))),
        **by_round,
    }


def parse_comp(c: dict[str, Any], ids: _Ids) -> dict[str, Any] | None:
    """One ``analyzed_comps`` entry in the compact form kept on disk (None when it has no units)."""
    units = []
    for u in _list(c.get("units")):
        if not isinstance(u, dict) or not u.get("name"):
            continue
        uid = ids.unit(u["name"])
        unit = {
            "id": uid,
            "star_level": ids.star(u.get("star_level")),  # the usual final star level, 2 or 3
            "items": [str(i) for i in _list(u.get("items")) if isinstance(i, str)],
            "core": bool(u.get("core")),
            "avg_items": _num(u.get("avg_nb_items"), 2),
        }
        if uid != u["name"]:
            unit["raw"] = u["name"]
        units.append(unit)
    if not units:
        return None
    stats = c.get("stats") if isinstance(c.get("stats"), dict) else {}
    items_stats = []
    for it in _list(c.get("items_stats")):
        if not isinstance(it, dict) or not isinstance(it.get("name"), str):
            continue
        items_stats.append(
            {
                "id": it["name"],
                "type": str(it.get("item_type") or ""),
                "avg_placement": _num(it.get("avg_placement")),
                "pick_rate": _num(it.get("pick_rate")),
                "nb_games": _int(it.get("nb_games")),
                "holders": [
                    {
                        "id": ids.unit(h["name"]),
                        "avg_placement": _num(h.get("avg_placement")),
                        "pick_rate": _num(h.get("pick_rate")),
                        "top4": _num(h.get("top_4_percent")),
                        "win": _num(h.get("top_1_percent")),
                    }
                    for h in _list(it.get("holders"))
                    if isinstance(h, dict) and isinstance(h.get("name"), str)
                ],
            }
        )
    names = [str(n) for n in str(c.get("name") or "").split() if n]
    return {
        "id": str(c.get("comp_id") or c.get("slug") or ""),
        "slug": str(c.get("slug") or ""),
        "name_ids": [ids.name_part(n) for n in names],  # the trait and unit(s) Blitz names the comp after
        "patch": str(c.get("display_patch") or c.get("patch") or ""),
        "tags": [str(t) for t in _list(c.get("tags")) if t],
        "carry_units": [ids.unit(u) for u in _list(c.get("carry_units")) if isinstance(u, str)],
        "units": units,
        "traits": [
            {"id": t["trait_api_name"], "tier": _int(t.get("tier")), "style": _int(t.get("style")), "pick_rate": _num(t.get("pick_rate"))}
            for t in _list(c.get("traits"))
            if isinstance(t, dict) and isinstance(t.get("trait_api_name"), str)
        ],
        "augments": [str(a) for a in _list(c.get("augments")) if isinstance(a, str)],
        "carousel_priority": [str(i) for i in _list(c.get("carousel_priority")) if isinstance(i, str)],
        "strategy": _strategy(c.get("strategy")),
        "win_conditions": [x for x in (_condition(w, ids) for w in _list(c.get("win_conditions")) if isinstance(w, dict)) if x],
        "play_conditions": [x for x in (_condition(w, ids) for w in _list(c.get("play_conditions")) if isinstance(w, dict)) if x],
        "items_stats": items_stats,
        "units_positions": [
            {"id": ids.unit(p["unit_api_name"]), "position": _int(p.get("board_position"))}
            for p in _list(c.get("units_positions"))
            if isinstance(p, dict) and isinstance(p.get("unit_api_name"), str)
        ],
        "stats": {
            "avg_placement": _num(stats.get("avg_placement")),
            "nb_games": _int(stats.get("nb_games")),
            "nb_boards": _int(stats.get("nb_boards")),
            "pick_rate": _num(stats.get("pick_rate")),
            "tier": _int(stats.get("tier")),
            "top4": _num(stats.get("top_4_percent")),
            "win": _num(stats.get("top_1_percent")),
            "tags": [str(t) for t in _list(stats.get("stats_tags")) if t],
        },
        "metatft": None,
    }


def _entries(doc: Any) -> list[dict[str, Any]]:
    data = doc.get("data") if isinstance(doc, dict) else None
    return [c for c in data if isinstance(c, dict)] if isinstance(data, list) else []


def set_share(entries: list[dict[str, Any]], setdata: SetData) -> float:
    """Share of the unit ids in a response that the set data knows (directly or as an alias)."""
    ids = _Ids(setdata)
    seen = [u.get("name") for c in entries for u in _list(c.get("units")) if isinstance(u, dict) and u.get("name")]
    if not seen:
        return 0.0
    return sum(1 for u in seen if u in ids.champs or u in ids.alias) / len(seen)


# ---------------------------------------------------------- MetaTFT link


def link_metatft(comps: list[dict[str, Any]], metatft_comps: list[dict[str, Any]] | None) -> int:
    """Set ``comp["metatft"]`` to the MetaTFT comp sharing the most units (None when too different).

    Overlap is shared units / the larger comp's size; ties go to the MetaTFT comp with more games.
    Returns how many comps were linked.
    """
    linked = 0
    pool = [(str(m.get("id")), set(m.get("units") or []), m.get("games") or 0) for m in metatft_comps or [] if isinstance(m, dict)]
    for comp in comps:
        mine = {u["id"] for u in comp.get("units") or []}
        best = None
        for mid, units, games in pool:
            if not units or not mine:
                continue
            shared = len(mine & units)
            overlap = shared / max(len(mine), len(units))
            key = (overlap, games)
            if overlap >= METATFT_LINK_MIN and (best is None or key > best[0]):
                best = (key, {"id": mid, "shared": shared, "overlap": round(overlap, 3)})
        comp["metatft"] = best[1] if best else None
        linked += best is not None
    return linked


# ------------------------------------------------------------------ import


def next_patches(patch: str) -> list[str]:
    """Patch numbers that may follow ``patch`` ("16.23" -> 16.24, 16.25, 17.1)."""
    m = re.fullmatch(r"(\d+)\.(\d+)", str(patch or "").strip())
    if not m:
        return []
    major, minor = int(m.group(1)), int(m.group(2))
    return [f"{major}.{minor + 1}", f"{major}.{minor + 2}", f"{major + 1}.1"]


def _patch_of(entries: list[dict[str, Any]]) -> str:
    for c in entries:
        p = str(c.get("display_patch") or c.get("patch") or "")
        if re.fullmatch(r"\d+\.\d+", p):
            return p
    return ""


def find_comps(
    setdata: SetData, cfg: dict[str, Any], get: Get = _get, log: Log = print, previous_patch: str = ""
) -> tuple[list[dict[str, Any]], dict[str, str], str]:
    """Raw comp entries of this set, the query that returned them, and a note (Chinese, may be empty).

    ``cfg["patch"]`` "auto" (default) finds the patch: the live data first ("latest"), else the
    patch numbers after it (where the PBE set sits), else the patch found last time.
    """
    mode = str(cfg.get("mode") or DEFAULT_QUERY["mode"])
    wanted = (str(cfg.get("region") or "WORLD"), str(cfg.get("rank") or "ALL"))
    filters = [wanted] + ([("WORLD", "ALL")] if wanted != ("WORLD", "ALL") else [])

    def query(patch: str) -> tuple[list[dict[str, Any]], dict[str, str]] | None:
        for region, rank in filters:
            params = {"patch": patch, "region": region, "rank": rank, "mode": mode}
            entries = _entries(get(params))
            if entries:
                return entries, params
        return None

    patch_cfg = str(cfg.get("patch") or "auto").strip()
    tried: list[str] = []
    base = ""
    candidates = [patch_cfg] if patch_cfg.lower() != "auto" else ["latest"]
    while candidates:
        patch = candidates.pop(0)
        if patch in tried:
            continue
        tried.append(patch)
        hit = query(patch)
        if hit is not None:
            entries, params = hit
            share = set_share(entries, setdata)
            if share >= SET_MATCH_MIN:
                params = dict(params, patch=_patch_of(entries) or patch)
                note = ""
                if (params["region"], params["rank"]) != wanted:
                    note = f"Blitz 在 {wanted[0]}/{wanted[1]} 下没有数据，已改用 {params['region']}/{params['rank']}"
                return entries, params, note
            log(f"  Blitz {patch}：不是第 {setdata.set_key} 赛季的数据（棋子吻合 {share:.0%}），继续找")
            if patch == "latest":
                base = _patch_of(entries)
        if patch_cfg.lower() == "auto" and patch == "latest":
            candidates += next_patches(base or previous_patch) + ([previous_patch] if previous_patch else [])
    raise BlitzError(f"Blitz 上没有找到第 {setdata.set_key} 赛季的阵容数据（试过 {', '.join(tried)}）")


def sync_blitz(
    setdata: SetData,
    cfg: dict[str, Any] | None = None,
    *,
    metatft_comps: list[dict[str, Any]] | None = None,
    get: Get = _get,
    cache_dir: Path | None = None,
    log: Log = print,
) -> dict[str, Any]:
    """Download, parse and cache the comps; on any failure nothing on disk is replaced."""
    cfg = dict(cfg or {})
    cache = Path(cache_dir) if cache_dir is not None else CACHE_DIR
    previous = load_blitz(setdata.set_key, cache)
    entries, params, note = find_comps(
        setdata, cfg, get, log, previous_patch=str(((previous or {}).get("query") or {}).get("patch") or "")
    )
    ids = _Ids(setdata)
    comps = [c for c in (parse_comp(e, ids) for e in entries) if c]
    if not comps:
        raise BlitzError("Blitz 返回的阵容里没有可用的棋子数据，保留上一次的数据")
    comps.sort(key=lambda c: (c["stats"]["avg_placement"] is None, c["stats"]["avg_placement"] or 0))
    linked = link_metatft(comps, metatft_comps)
    bundle = {
        "set_key": setdata.set_key,
        "source": "blitz",
        "fetched_at": time.time(),
        "query": params,
        "requested": {"region": str(cfg.get("region") or "WORLD"), "rank": str(cfg.get("rank") or "ALL")},
        "note": note,
        "unknown_units": sorted(ids.unknown),
        "metatft_linked": linked,
        "comps": comps,
    }
    atomic_write_json(cache / f"raw-{setdata.set_key}.json", {"query": params, "data": entries})
    atomic_write_json(cache / f"bundle-{setdata.set_key}.json", bundle)
    log(f"  Blitz {params['patch']} {params['region']}/{params['rank']}：{len(comps)} 套阵容，{linked} 套对上了 MetaTFT 阵容")
    return bundle


def load_blitz(set_key: str, cache_dir: Path | None = None) -> dict[str, Any] | None:
    """The cached compact bundle (see :func:`parse_comp` for one comp), or None."""
    path = (Path(cache_dir) if cache_dir is not None else CACHE_DIR) / f"bundle-{set_key}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("comps"), list) else None

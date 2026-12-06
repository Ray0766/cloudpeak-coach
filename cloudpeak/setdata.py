"""Static set data: names, tiers and descriptions of augments, champions, traits, items.

This is reference data published on the web (never read from the game client):

* primary   - MetaTFT's per-set lookup files (community, undocumented; the only
              machine-readable source that already carries a set while it is on PBE)
* official  - Riot Data Dragon, used to fill missing descriptions and as a fallback
              when the primary source is unreachable (it has no augment tiers and
              appears only once a set is live)

Ids are the client's asset names ("DA_AdvancedLoan", "DA_19_Ahri"); they can be
renamed between patches, so everything is rebuilt from scratch on each sync.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Sequence

from .config import setdata_path
from .models import ArmoryItem, Augment, Champion, Encounter, Item, SetData, Trait

USER_AGENT = "cloudpeak-coach/0.1 (personal reference tool)"
MAX_BYTES = 40 * 1024 * 1024
METATFT_URL = "https://data.metatft.com/lookups/TFTSet{set}_{channel}_{locale}.json"
DDRAGON_VERSIONS = "https://ddragon.leagueoflegends.com/api/versions.json"
DDRAGON_FILE = "https://ddragon.leagueoflegends.com/cdn/{version}/data/{locale}/{name}.json"
DDRAGON_LOCALE = {"zh_cn": "zh_CN", "en_us": "en_US", "zh_tw": "zh_TW"}

Fetch = Callable[[str], Any]
Log = Callable[[str], None]


class SyncError(RuntimeError):
    pass


def fetch_json(url: str, timeout: float = 30.0) -> Any:
    """GET a JSON document. The response is treated as untrusted data: parsed, never executed."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise SyncError(f"HTTP {exc.code}：{url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SyncError(f"无法访问 {url}：{exc}") from exc
    if len(raw) > MAX_BYTES:
        raise SyncError(f"响应过大（超过 {MAX_BYTES // (1024 * 1024)} MB）：{url}")
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise SyncError(f"不是合法的 JSON：{url}") from exc


# ----------------------------------------------------------- text clean-up

_CURVE = re.compile(r"<TFTCurveTable\b([^>]*?)/?>", re.I)
_ATTRIBUTE = re.compile(r"<TFTAttribute\b([^>]*?)/?>", re.I)
_BREAK = re.compile(r"<br\s*/?>", re.I)
_TAG = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"[ \t ]+")


def _attr(attrs: str, name: str) -> str | None:
    match = re.search(rf'\b{name}\s*=\s*"([^"]*)"', attrs, re.I)
    return match.group(1) if match else None


def _fmt_number(value: Any, percent: bool) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "?"
    if percent:
        return f"{round(number * 100, 2):g}%"
    return f"{round(number, 4):g}"


def resolve_description(desc: Any, curve_values: Any = None, curve_table: Any = None, attribute_values: Any = None) -> str:
    """Turn a templated description into plain text.

    ``<TFTCurveTable row="X" format="percent"/>`` is replaced by the value(s) of row X
    (several values, e.g. per star level, are joined with "/"; with ``column="N"``, a trait tier's, the value of the
    last pair keyed N or less); ``<TFTAttribute attributeID="X"/>`` (an ability's damage: MetaTFT units[].
    attributeValues) by its 1/2/3-star values; every other tag is dropped.
    """
    if not isinstance(desc, str) or not desc:
        return ""

    def substitute(match: re.Match[str]) -> str:
        attrs = match.group(1)
        row = _attr(attrs, "row")
        percent = (_attr(attrs, "format") or "").lower() == "percent"
        pairs = None
        for table in (curve_values, curve_table):
            if isinstance(table, dict) and row in table:
                pairs = table[row]
                break
        if not isinstance(pairs, list) or not pairs:
            return "?"
        column = _attr(attrs, "column")
        if column and column.isdigit():
            keyed = [p for p in pairs if isinstance(p, (list, tuple)) and len(p) >= 2 and isinstance(p[0], (int, float))]
            upto = [p for p in keyed if p[0] <= int(column)]
            if upto:
                return _fmt_number(upto[-1][1], percent)
        values: list[str] = []
        for pair in pairs:
            raw = pair[1] if isinstance(pair, (list, tuple)) and len(pair) >= 2 else pair
            text = _fmt_number(raw, percent)
            if not values or values[-1] != text:
                values.append(text)
        return "/".join(values)

    def attribute(match: re.Match[str]) -> str:
        vals = attribute_values.get(_attr(match.group(1), "attributeID") or "") if isinstance(attribute_values, dict) else None
        if not isinstance(vals, list) or not vals:
            return "?"
        out: list[str] = []
        for raw in vals[:3]:
            text = _fmt_number(raw, False)
            if not out or out[-1] != text:
                out.append(text)
        return "/".join(out)

    text = _CURVE.sub(substitute, desc)
    text = _ATTRIBUTE.sub(attribute, text)
    text = _BREAK.sub("\n", text)
    text = _TAG.sub("", text)
    lines = [_SPACES.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _names(entry: dict[str, Any], locale: str) -> dict[str, str]:
    names: dict[str, str] = {}
    name = entry.get("name")
    if isinstance(name, str) and name.strip():
        names[locale] = name.strip()
    en = entry.get("en_name")
    if isinstance(en, str) and en.strip():
        names.setdefault("en_us", en.strip())
    return names


def _item_kind(tags: Any) -> str:
    joined = " ".join(str(t) for t in tags) if isinstance(tags, list) else ""
    for needle, kind in (
        ("Component", "component"),
        ("Radiant", "radiant"),
        ("Artifact", "artifact"),
        ("Emblem", "emblem"),
        ("Craftable", "completed"),
    ):
        if needle in joined:
            return kind
    return "other"


def _strs(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


def _breakpoints(effects: Any) -> list[int]:
    """Distinct positive ``minUnits`` of a trait's tiers (some tiers repeat a count for a variant)."""
    counts = {e.get("minUnits") for e in effects if isinstance(e, dict)} if isinstance(effects, list) else set()
    return sorted(c for c in counts if isinstance(c, int) and not isinstance(c, bool) and c > 0)


_PLANNER_CODE = re.compile(r"[0-9a-f]{2,3}")


def _planner_code(entry: dict[str, Any]) -> str | None:
    """The Team Planner code of a lookup unit: ``code`` ("3fd"), else ``codeValue`` (1021) as 3 hex digits.

    MetaTFT's own "Copy Team Code" button pastes ``units[].code`` as is (www.metatft.com
    assets/main-BtWte0_P.js, read 2026-11-24); see ``pool.planner_code`` for the string."""
    code = entry.get("code")
    if isinstance(code, str) and _PLANNER_CODE.fullmatch(code.strip().lower()):
        return code.strip().lower()
    value = entry.get("codeValue")
    if isinstance(value, int) and not isinstance(value, bool) and 0 < value < 0x1000:
        return f"{value:03x}"
    return None


def _positive_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _patch_from_release(release: Any, fallback: str) -> str:
    match = re.search(r"rls-(\d+\.\d+)", str(release or ""))
    return match.group(1) if match else fallback


# ------------------------------------------------------------- MetaTFT path


def parse_metatft(doc: Any, locale: str) -> dict[str, Any]:
    """Extract the parts we use from one MetaTFT lookup file (one locale).

    Units that never appear in the shop (``shopUnit`` false: unlockables such as Cho'Gath,
    summons, Seraphine's later forms) are kept with ``shop_unit=False`` so boards and guides can
    name them; nameless internal entries are dropped.
    """
    if not isinstance(doc, dict) or not isinstance(doc.get("augments"), list):
        raise SyncError("MetaTFT 数据结构不符合预期（缺少 augments 列表）")
    augments: dict[str, Augment] = {}
    for entry in doc["augments"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("apiName"), str):
            continue
        names = _names(entry, locale)
        if not names:
            continue
        rarity = str(entry.get("rarity") or "").lower()
        desc = resolve_description(entry.get("desc"), entry.get("curveValues"), entry.get("curveTable"))
        augments[entry["apiName"]] = Augment(
            id=entry["apiName"],
            names=names,
            tier=rarity if rarity in ("silver", "gold", "prismatic") else None,
            desc={locale: desc} if desc else {},
            rounds=_strs(entry.get("rounds")),
            associated_traits=_strs(entry.get("associatedTraits")),
            incompatible_traits=_strs(entry.get("incompatibleTraits")),
            tags=_strs(entry.get("tags")),
            manual_tags=_strs(entry.get("manual_tags")),
        )
    champions: dict[str, Champion] = {}
    for entry in doc.get("units") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("apiName"), str):
            continue
        shop = bool(entry.get("shopUnit"))
        names = _names(entry, locale)
        if not shop and not names:
            continue
        cost, pool = entry.get("cost"), entry.get("poolCount")
        champions[entry["apiName"]] = Champion(
            id=entry["apiName"],
            names=names,
            cost=cost if isinstance(cost, int) else None,
            traits=_strs(entry.get("traitApiNames")),
            aliases=sorted(
                {
                    a
                    for a in list(entry.get("assetNames") or []) + [entry.get("characterName")]
                    if isinstance(a, str) and a and a != entry["apiName"]
                }
            ),
            pool_count=_positive_int(pool),
            shop_unit=shop,
            planner_code=_planner_code(entry),
            pool_tier=_positive_int(entry.get("poolCost")) if shop else None,
            unlockable=isinstance(entry.get("unlock"), dict),
            unlock_text=_unlock_text(entry.get("unlock"), locale),
            unlock_level=_positive_int((entry.get("unlock") or {}).get("levelRequired")) if isinstance(entry.get("unlock"), dict) else None,
            **_ability(entry, locale),
        )
    traits: dict[str, Trait] = {}
    for entry in doc.get("traits") or []:
        if isinstance(entry, dict) and isinstance(entry.get("apiName"), str):
            traits[entry["apiName"]] = Trait(
                id=entry["apiName"],
                names=_names(entry, locale),
                breakpoints=_breakpoints(entry.get("effects")),
                units=[u["unit"] for u in entry.get("units") or [] if isinstance(u, dict) and isinstance(u.get("unit"), str)],
                desc=_trait_desc(entry, locale),
            )
    items: dict[str, Item] = {}
    for entry in doc.get("items") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("apiName"), str):
            continue
        names = _names(entry, locale)
        if not names:
            continue
        desc = resolve_description(entry.get("desc"), entry.get("curveValues"), entry.get("curveTable"))
        items[entry["apiName"]] = Item(
            id=entry["apiName"],
            names=names,
            kind=_item_kind(entry.get("tags")),
            composition=[c for c in (entry.get("composition") or []) if isinstance(c, str)],
            tags=_strs(entry.get("tags")),
            desc={locale: desc} if desc else {},
            associated_traits=_strs(entry.get("associatedTraits")),
        )
    extras: dict[str, dict[str, Any]] = {"encounters": {}, "armory_items": {}}
    for kind, cls in (("encounters", Encounter), ("armory_items", ArmoryItem)):
        for entry in doc.get(kind) or []:
            if not isinstance(entry, dict) or not isinstance(entry.get("apiName"), str):
                continue
            names = _names(entry, locale)
            if not names:
                continue
            desc = resolve_description(entry.get("desc"), entry.get("curveValues"), entry.get("curveTable"))
            extras[kind][entry["apiName"]] = cls(
                id=entry["apiName"], names=names, desc={locale: desc} if desc else {}, tags=_strs(entry.get("tags"))
            )
    meta = doc.get("_metadata") if isinstance(doc.get("_metadata"), dict) else {}
    return {"augments": augments, "champions": champions, "traits": traits, "items": items, **extras, "meta": meta}


def _ability(entry: dict[str, Any], locale: str) -> dict[str, Any]:
    """A lookup unit's ability name / description (numbers from the unit's curve tables and attribute values, per
    star) and role, as ``Champion`` fields."""
    ab = entry.get("ability") if isinstance(entry.get("ability"), dict) else {}
    name = ab.get("name").strip() if isinstance(ab.get("name"), str) else ""
    desc = resolve_description(ab.get("desc"), entry.get("curveValues"), entry.get("curveTable"),
                               entry.get("attributeValues") or ab.get("attributeValues"))
    role = entry.get("role")
    return {"ability_name": {locale: name} if name else {}, "ability_desc": {locale: desc} if desc else {},
            "role": role if isinstance(role, str) and role else None}


def _trait_desc(entry: dict[str, Any], locale: str) -> dict[str, str]:
    """A lookup trait's description and a line per tier (``effects[].desc``: "(2) ..."), numbers filled in."""
    cv, ct = entry.get("curveValues"), entry.get("curveTable")
    lines = [resolve_description(entry.get("desc"), cv, ct)]
    for e in entry.get("effects") or []:
        if isinstance(e, dict):
            lines.append(resolve_description(e.get("desc"), cv, ct))
    text = "\n".join(line for line in lines if line)
    return {locale: text} if text else {}


def _unlock_text(unlock: Any, locale: str) -> dict[str, str]:
    """{locale: the unlock condition} of a unit's ``unlock`` entry: ``manual_conditions`` (the game's text in the
    document's locale, numbers filled in), and the first condition's ``en_description`` as en_us when it has no
    template tags left; {} without one."""
    if not isinstance(unlock, dict):
        return {}
    out: dict[str, str] = {}
    text = unlock.get("manual_conditions")
    if isinstance(text, str) and text.strip():
        out[locale] = text.strip()
    cond = (unlock.get("conditions") or [{}])[0] if isinstance(unlock.get("conditions"), list) else {}
    en = cond.get("en_description") if isinstance(cond, dict) else None
    if isinstance(en, str) and en.strip() and "<" not in en:
        out.setdefault("en_us", en.strip())
    return out


def _merge_locale(base: dict[str, Any], extra: dict[str, Any]) -> None:
    """Add another locale's names / descriptions onto ``base`` (same ids)."""
    for kind in ("augments", "champions", "traits", "items", "encounters", "armory_items"):
        for key, obj in extra.get(kind, {}).items():
            target = base.setdefault(kind, {}).get(key)
            if target is None:
                base[kind][key] = obj
                continue
            for loc, name in obj.names.items():
                target.names.setdefault(loc, name)
            for loc, text in getattr(obj, "desc", {}).items():
                target.desc.setdefault(loc, text)
            for loc, text in getattr(obj, "unlock_text", {}).items():
                target.unlock_text.setdefault(loc, text)
            for attr in ("ability_name", "ability_desc"):
                for loc, text in getattr(obj, attr, {}).items():
                    getattr(target, attr).setdefault(loc, text)
            if getattr(obj, "role", None) and not getattr(target, "role", None):
                target.role = obj.role


# ------------------------------------------------------------- DDragon path


def _ddragon_version(fetch: Fetch) -> str:
    versions = fetch(DDRAGON_VERSIONS)
    if not isinstance(versions, list) or not versions or not isinstance(versions[0], str):
        raise SyncError("Data Dragon 版本列表格式异常")
    return versions[0]


def _ddragon_data(fetch: Fetch, version: str, locale: str, name: str) -> dict[str, Any]:
    doc = fetch(DDRAGON_FILE.format(version=version, locale=DDRAGON_LOCALE.get(locale, "en_US"), name=name))
    data = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(data, dict):
        raise SyncError(f"Data Dragon {name} 格式异常")
    return data


def fill_descriptions_from_ddragon(augments: dict[str, Augment], locales: Sequence[str], fetch: Fetch, log: Log) -> str | None:
    """Fill augment descriptions that the primary source left empty. Returns the version used."""
    missing = [a for a in augments.values() if not a.desc]
    if not missing:
        return None
    version = _ddragon_version(fetch)
    filled = 0
    for locale in locales:
        if locale not in DDRAGON_LOCALE:
            continue
        data = _ddragon_data(fetch, version, locale, "tft-augments")
        for aug in missing:
            entry = data.get(aug.id)
            if isinstance(entry, dict):
                text = resolve_description(entry.get("description"))
                if text and locale not in aug.desc:
                    aug.desc[locale] = text
                    filled += 1
    log(f"  用 Data Dragon {version} 补了 {filled} 条海克斯描述")
    return version


def sync_from_ddragon(set_key: str, locales: Sequence[str], fetch: Fetch, log: Log) -> SetData:
    """Fallback: official data only. No augment tiers; set membership is approximated."""
    version = _ddragon_version(fetch)
    augments: dict[str, Augment] = {}
    champions: dict[str, Champion] = {}
    traits: dict[str, Trait] = {}
    items: dict[str, Item] = {}
    champ_marker = f"/TFTSet{set_key}/"
    item_marker = f"TFTSet{set_key}/"
    for locale in locales:
        if locale not in DDRAGON_LOCALE:
            continue
        for key, entry in _ddragon_data(fetch, version, locale, "tft-augments").items():
            if not (isinstance(entry, dict) and str(entry.get("id", key)).startswith("DA_")):
                continue
            aug = augments.setdefault(str(entry.get("id", key)), Augment(id=str(entry.get("id", key))))
            if entry.get("name"):
                aug.names[locale] = str(entry["name"]).strip()
            text = resolve_description(entry.get("description"))
            if text:
                aug.desc[locale] = text
        for key, entry in _ddragon_data(fetch, version, locale, "tft-champion").items():
            if champ_marker not in key or not isinstance(entry, dict):
                continue
            cid = str(entry.get("id", key.rsplit("/", 1)[-1]))
            champ = champions.setdefault(cid, Champion(id=cid, cost=entry.get("cost") if isinstance(entry.get("cost"), int) else None))
            if entry.get("name"):
                champ.names[locale] = str(entry["name"]).strip()
        for key, entry in _ddragon_data(fetch, version, locale, "tft-trait").items():
            if not (isinstance(entry, dict) and str(entry.get("id", key)).startswith("DA_")):
                continue
            tid = str(entry.get("id", key))
            trait = traits.setdefault(tid, Trait(id=tid))
            if entry.get("name"):
                trait.names[locale] = str(entry["name"]).strip()
        for key, entry in _ddragon_data(fetch, version, locale, "tft-item").items():
            if not key.startswith(item_marker) or not isinstance(entry, dict):
                continue
            iid = str(entry.get("id", key.rsplit("/", 1)[-1]))
            item = items.setdefault(iid, Item(id=iid))
            if entry.get("name"):
                item.names[locale] = str(entry["name"]).strip()
    if not champions:
        raise SyncError(f"Data Dragon {version} 里还没有第 {set_key} 赛季的数据")
    log("  注意：官方数据不含海克斯品质，且海克斯/羁绊的赛季归属按 DA_ 前缀近似")
    return SetData(
        set_key=str(set_key),
        set_name=f"Set {set_key}",
        patch=version,
        channel="latest",
        source=f"ddragon {version}",
        fetched_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        augments=sorted(augments.values(), key=lambda a: a.id),
        champions=sorted(champions.values(), key=lambda c: (c.cost or 0, c.id)),
        traits=sorted(traits.values(), key=lambda t: t.id),
        items=sorted(items.values(), key=lambda i: i.id),
    )


# --------------------------------------------------------------- public API


def sync_setdata(
    set_key: str,
    channel: str = "pbe",
    locales: Sequence[str] = ("zh_cn", "en_us"),
    fetch: Fetch = fetch_json,
    log: Log = print,
) -> SetData:
    """Download and normalise the static data for one set."""
    if not re.fullmatch(r"\d{1,3}", str(set_key)):
        raise SyncError(f"赛季编号应为数字：{set_key!r}")
    if channel not in ("pbe", "latest"):
        raise SyncError(f"未知通道：{channel!r}")
    # the non-English files also carry English names (en_name), so English needs no request of its own
    wanted = [loc for loc in locales if loc != "en_us"] or ["en_us"]
    merged: dict[str, Any] | None = None
    urls: list[str] = []
    try:
        for locale in wanted:
            url = METATFT_URL.format(set=set_key, channel=channel, locale=locale)
            log(f"  下载 {url}")
            parsed = parse_metatft(fetch(url), locale)
            urls.append(url)
            if merged is None:
                merged = parsed
            else:
                _merge_locale(merged, parsed)
    except SyncError as exc:
        log(f"  主数据源失败（{exc}），改用官方 Data Dragon")
        return sync_from_ddragon(set_key, locales, fetch, log)
    assert merged is not None
    if not merged["augments"]:
        raise SyncError("主数据源里没有任何海克斯")
    try:
        version = fill_descriptions_from_ddragon(merged["augments"], locales, fetch, log)
        if version:
            urls.append(f"ddragon {version} (descriptions)")
    except SyncError as exc:
        log(f"  描述补全失败（不影响识别）：{exc}")
    meta = merged["meta"]
    return SetData(
        set_key=str(set_key),
        set_name=str(meta.get("setName") or f"Set {set_key}"),
        patch=_patch_from_release(meta.get("release"), str(meta.get("patch") or "")),
        channel=channel,
        source=" + ".join(urls),
        fetched_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        augments=sorted(merged["augments"].values(), key=lambda a: a.id),
        # shop units first: alias tables and name look-ups that keep the first hit prefer them
        champions=sorted(merged["champions"].values(), key=lambda c: (not c.shop_unit, c.cost or 0, c.id)),
        traits=sorted(merged["traits"].values(), key=lambda t: t.id),
        items=sorted(merged["items"].values(), key=lambda i: i.id),
        encounters=sorted(merged["encounters"].values(), key=lambda e: e.id),
        armory_items=sorted(merged["armory_items"].values(), key=lambda a: a.id),
    )


def save_setdata(data: SetData):
    path = setdata_path(data.set_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return path


def load_setdata(set_key: str) -> SetData | None:
    path = setdata_path(set_key)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise SyncError(f"静态数据文件损坏：{path}（{exc}）") from exc
    return SetData.from_dict(raw)

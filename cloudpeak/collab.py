"""合奏 (Collab, Set 19): which group of units this game's 合奏 is, op.gg's numbers of every group, and the comp built on one.

Facts of 2026-12-07 (op.gg/tft/collab, jcc.datatft.com/tracker/s19「选择合奏」, the set data):

* The list of groups is fixed: 40 groups of 5-6 units; each game draws one, and its units have the trait 合奏
  (``DA_Collab19``, breakpoints 3 and 5) that game. 娑娜 (``DA_Sona19``, a 7-cost unlocked once 合奏 units are inspired 20
  times in player combat) always has it and counts in every group.
* op.gg's page is server-rendered (Next.js): its data is in the page's ``self.__next_f.push([1, "<text>"])`` chunks, which
  joined hold one JSON object ``{"trait": {traitId, staticHolderUnitIds, population, views, rosters}, "generation": {set,
  patch, runId}, ...}``. A roster is a group: ``{rosterId, unitIds, boards, avg, views: [{viewId: "active" | "tier1" |
  "tier2", boards, share, avg, top4, win, grade, rank, units: [{unitId, role: "member" | "static" | "outside", share,
  avg}]}]}``: "active" = boards with 合奏 on (3+ of its units, 娑娜 counted), "tier1" = 3-4 of them, "tier2" = 5+;
  "static" is 娑娜, "outside" are the units most often added beside the group (op.gg's Often added).
* datatft's list (the numbers #1-#40 here are its order) and op.gg's matched 40 / 40.

The groups op.gg gives are the list; the copy bundled with the program (``cloudpeak/data/collab_groups_<set>.json``: datatft's
order and numbers, op.gg's roster ids) numbers them and stands in when op.gg has never been read. A page the parser cannot read
raises CollabError and nothing on disk is replaced (never an empty list). Nothing is sent but the page's address; the
User-Agent is the tool's name, no cookie, no token.

The comp of a group (``plan``, drawn by ``compcard``): 娑娜 and the group's units most played on op.gg's boards (3 合奏 or 5
合奏 by op.gg's numbers, ``choose_view``), then the units op.gg most often sees added, then the units that open the most
traits with the best average placement (MetaTFT's unit statistics), to 9; its carries by how often each unit holds a full
build (MetaTFT), their builds by their own statistics through the comp's effect rules (``tanks.fit_comp``).

With 转职 emblems in hand (held, or one a Spatula / Frying Pan in hand can make) the group gets a second comp
(``jazz_plan``, Ray 2026-12-07:「有转职的时候应该搭配爵士乐尽可能开更多的羁绊」): the same core, at least two 爵士乐 and as
many active traits as 9 units, the emblems and 娑娜's guest band can open; it is listed beside the plain comp and the
statistics say which of the two comes first.
"""

from __future__ import annotations

import itertools
import json
import math
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .config import DATA_DIR
from .extstats import USER_AGENT, atomic_write_json
from .models import SetData

URL = "https://op.gg/tft/collab"
CACHE_DIR = DATA_DIR / "ext" / "opgg"
BUNDLED_DIR = Path(__file__).resolve().parent / "data"
# Where the bundled list (data/collab_groups_<set>.json) came from: the 40 groups and their order #1-#40 from datatft's
# 「选择合奏」, each group's roster id from op.gg's collab page (checked 2026-12-07: 40 and 40, all the same). The
# URLs live here, not in the data file: a data file naming a data source's host reads as an imported list to
# tools/publish_check.py (third-party-list; docs/augment_plays.md does the same).
BUNDLED_SOURCES = ("https://jcc.datatft.com/tracker/s19", URL)
MAX_BYTES = 8 * 1024 * 1024  # the page was 1.3 MB on 2026-12-07
SOURCE = "op.gg"

# the comp (``plan``); the numbers are this module's heuristics
BOARD_SIZE = 9  # units on the comp's board (level 9)
TIER1_MEMBERS = 3  # 3 合奏: the group's units on the board before 娑娜 (who needs 合奏 on to unlock), 4 with her: still tier 1
TIER2_MEMBERS = 4  # 5 合奏: with 娑娜, 5
PLACE_SD = 2.3  # the standard deviation of a placement (tanks.TANK_MIN_GAMES: the standard error is ~2.3 / sqrt(n))
FIVE_SE = 2.0  # 5 合奏 when its average beats 3 合奏's by more than this many standard errors of the difference
THIN_BOARDS = 200  # fewer boards in the view the comp is built on: marked 样本少 (standard error ~0.16 placement)
OFTEN_MIN = 0.2  # an op.gg Often added unit joins the board when on at least this share of the view's boards
FILL_TRAIT_NEW = 1.0  # the fill: a unit that takes a trait to its next breakpoint ...
FILL_TRAIT_NEAR = 0.4  # ... or to one short of it
FILL_MEAN_PLACE = 4.5  # ... plus how much better than this its average placement is (MetaTFT, all its boards)
VIEW_LABEL = {"tier1": "3 合奏", "tier2": "5 合奏", "active": "合奏"}

Get = Callable[[str], str]
Log = Callable[[str], None]


class CollabError(RuntimeError):
    """op.gg could not be read, or its page did not have the groups where the parser looks; written for the player."""


def _get(url: str = URL, timeout: float = 60.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise CollabError(f"op.gg 合奏页 HTTP {exc.code}：{url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CollabError(f"无法访问 op.gg 合奏页 {url}：{exc}") from exc
    if len(raw) > MAX_BYTES:
        raise CollabError(f"op.gg 合奏页过大（超过 {MAX_BYTES // 1024 // 1024} MB）：{url}")
    return raw.decode("utf-8", "replace")


# ------------------------------------------------------------------ the page

CHUNK = re.compile(r'self\.__next_f\.push\(\[1,\s*"((?:[^"\\]|\\.)*)"\]\)')
CHANGED = "op.gg 的合奏页可能改版了，保留上一次的数据"


def page_text(html: str) -> str:
    """The page's server-rendered data: its ``self.__next_f`` chunks, decoded and joined ("" without any)."""
    out = []
    for c in CHUNK.findall(html or ""):
        try:
            out.append(json.loads('"' + c + '"'))
        except ValueError:
            continue
    return "".join(out)


def find_data(text: str) -> dict[str, Any]:
    """The JSON object holding the groups (``{"trait": {..., "rosters": [...]}, ...}``); CollabError when none is there."""
    dec = json.JSONDecoder()
    for m in re.finditer(r'\{"trait":\s*\{', text):
        try:
            obj, _ = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("trait"), dict) and isinstance(obj["trait"].get("rosters"), list):
            return obj
    raise CollabError(f"op.gg 合奏页里没找到合奏组的数据（trait.rosters）：{CHANGED}")


def _num(v: Any, digits: int = 4) -> float | None:
    return round(float(v), digits) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _count(v: Any) -> int | None:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None


def _view(v: dict[str, Any], champs: set[str], where: str) -> dict[str, Any]:
    boards = _count(v.get("boards"))
    if boards is None:
        raise CollabError(f"op.gg 合奏页 {where} 没有局数（boards）：{CHANGED}")
    members: dict[str, dict[str, Any]] = {}
    holder: dict[str, Any] | None = None
    often: list[dict[str, Any]] = []
    for u in v.get("units") or []:
        if not isinstance(u, dict) or not isinstance(u.get("unitId"), str):
            raise CollabError(f"op.gg 合奏页 {where} 的弈子行不对：{CHANGED}")
        uid = u["unitId"]
        if uid not in champs:
            raise CollabError(f"op.gg 合奏页 {where} 有赛季数据里没有的弈子 {uid}：赛季数据旧了（先同步静态数据）或{CHANGED}")
        row = {"share": _num(u.get("share")), "avg": _num(u.get("avg"), 3)}
        role = u.get("role")
        if role == "member":
            members[uid] = row
        elif role == "static":
            holder = {"unit": uid, **row}
        elif role == "outside":
            often.append({"unit": uid, **row})
    return {"boards": boards, "share": _num(v.get("share")), "avg": _num(v.get("avg"), 3), "top4": _num(v.get("top4")),
            "win": _num(v.get("win")), "grade": v.get("grade") if isinstance(v.get("grade"), str) else None,
            "rank": _count(v.get("rank")), "members": members, "holder": holder,
            "often": sorted(often, key=lambda o: -(o["share"] or 0))}


def parse_data(obj: dict[str, Any], setdata: SetData) -> dict[str, Any]:
    """op.gg's object (``find_data``) checked against the set data: ``{set_key, trait, holders, patch, updated, run,
    population, groups: [{roster, units, boards, avg, views: {active, tier1, tier2: _view}}]}`` (op.gg's order, no numbers
    yet). Raises CollabError for another set, a trait or unit the set data does not have, or no group."""
    gen = obj.get("generation") if isinstance(obj.get("generation"), dict) else {}
    if gen.get("set") is not None and str(gen.get("set")) != str(setdata.set_key):
        raise CollabError(f"op.gg 合奏页现在是第 {gen.get('set')} 赛季的数据，不是第 {setdata.set_key} 赛季，保留上一次的数据")
    tr = obj["trait"]
    traits = {t.id for t in setdata.traits}
    champs = {c.id for c in setdata.champions}
    tid = tr.get("traitId")
    if not isinstance(tid, str) or tid not in traits:
        raise CollabError(f"op.gg 合奏页的羁绊 {tid!r} 不在第 {setdata.set_key} 赛季的赛季数据里：{CHANGED}")
    holders = [h for h in tr.get("staticHolderUnitIds") or [] if isinstance(h, str)]
    groups = []
    for i, r in enumerate(tr["rosters"]):
        if not isinstance(r, dict) or not isinstance(r.get("unitIds"), list) or not r["unitIds"]:
            raise CollabError(f"op.gg 合奏页第 {i + 1} 组没有弈子：{CHANGED}")
        units = [u for u in r["unitIds"] if isinstance(u, str)]
        unknown = [u for u in units if u not in champs]
        if len(units) != len(r["unitIds"]) or unknown:
            raise CollabError(f"op.gg 合奏页第 {i + 1} 组有赛季数据里没有的弈子 {unknown}：赛季数据旧了（先同步静态数据）或{CHANGED}")
        views = {}
        for v in r.get("views") or []:
            if isinstance(v, dict) and v.get("viewId") in VIEW_LABEL:
                views[v["viewId"]] = _view(v, champs, f"第 {i + 1} 组（{v['viewId']}）")
        if "tier1" not in views and "active" not in views:
            raise CollabError(f"op.gg 合奏页第 {i + 1} 组没有合奏局的统计（views）：{CHANGED}")
        groups.append({"roster": str(r.get("rosterId") or ""), "units": units, "boards": _count(r.get("boards")),
                       "avg": _num(r.get("avg"), 3), "views": views})
    if not groups:
        raise CollabError(f"op.gg 合奏页一组合奏都没有：{CHANGED}")
    pop = tr.get("population") if isinstance(tr.get("population"), dict) else {}
    run = str(gen.get("runId") or "")
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z", run)
    return {"set_key": str(setdata.set_key), "trait": tid, "holders": holders, "patch": str(gen.get("patch") or ""),
            "updated": f"{m[1]}-{m[2]}-{m[3]}T{m[4]}:{m[5]}:{m[6]}Z" if m else None, "run": run,
            "population": {"games": _count(pop.get("fullLobbies")), "resolved": _count(pop.get("resolvedLobbies"))},
            "groups": groups}


def parse_page(html: str, setdata: SetData) -> dict[str, Any]:
    """``parse_data`` of op.gg's collab page; CollabError when the page does not hold the groups where they were."""
    text = page_text(html)
    if not text:
        raise CollabError(f"op.gg 合奏页里没有页面数据（self.__next_f）：{CHANGED}")
    data = parse_data(find_data(text), setdata)
    if not data["updated"]:  # the page's "Last updated" (its first <time dateTime>), when the stats run has no time
        m = re.search(r'<time[^>]*dateTime="([^"]+)"', html)
        data["updated"] = m.group(1) if m else None
    return data


# ------------------------------------------------------------------ the list and its numbers


def load_bundled(set_key: str, folder: Path | None = None) -> dict[str, Any] | None:
    """The list bundled with the program (``cloudpeak/data/collab_groups_<set>.json``), None for a set without one."""
    path = (Path(folder) if folder is not None else BUNDLED_DIR) / f"collab_groups_{set_key}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("groups"), list) else None


def number(groups: list[dict[str, Any]], bundled: dict[str, Any] | None) -> dict[str, Any]:
    """op.gg's groups numbered as the bundled list (a group of the same units keeps its number; one the list does not have
    takes the next free one), in that order: ``{groups, missing: [the bundled numbers op.gg has no group of], added: [the
    numbers of op.gg's groups the bundled list does not have]}``."""
    known = {frozenset(g.get("units") or []): int(g["no"]) for g in (bundled or {}).get("groups") or []
             if isinstance(g, dict) and isinstance(g.get("no"), int)}
    nxt = max(known.values(), default=0) + 1
    out, added = [], []
    for g in groups:
        no = known.get(frozenset(g["units"]))
        if no is None or any(o["no"] == no for o in out):
            no, nxt = nxt, nxt + 1
            added.append(no)
        out.append({"no": no, **g})
    have = {o["no"] for o in out}
    out.sort(key=lambda o: o["no"])
    return {"groups": out, "missing": sorted(n for n in known.values() if n not in have), "added": sorted(added)}


def sync_collab(setdata: SetData, *, get: Get = _get, cache_dir: Path | None = None, bundled: dict[str, Any] | None = None,
                log: Log = print) -> dict[str, Any]:
    """Download op.gg's collab page, parse it and cache it (``data/ext/opgg/collab-<set>.json``); on any failure
    (CollabError) nothing on disk is replaced."""
    cache = Path(cache_dir) if cache_dir is not None else CACHE_DIR
    data = parse_page(get(URL), setdata)
    own = bundled if bundled is not None else load_bundled(setdata.set_key)
    numbered = number(data["groups"], own)
    bundle = {**data, "source": SOURCE, "url": URL, "fetched_at": time.time(), "groups": numbered["groups"],
              "check": {"bundled": len((own or {}).get("groups") or []), "opgg": len(numbered["groups"]),
                        "missing": numbered["missing"], "added": numbered["added"]}}
    atomic_write_json(cache / f"collab-{setdata.set_key}.json", bundle)
    c = bundle["check"]
    same = "和自带名单一致" if not c["missing"] and not c["added"] and c["bundled"] == c["opgg"] else (
        f"和自带名单（{c['bundled']} 组）不一致：自带有、op.gg 没有的 {c['missing'] or '无'}，op.gg 新出的编号 {c['added'] or '无'}")
    log(f"  op.gg 合奏（{bundle['patch'] or '版本未知'}，统计于 {bundle['updated'] or '未知'}）：{len(numbered['groups'])} 组，{same}")
    return bundle


def load_collab(set_key: str, cache_dir: Path | None = None) -> dict[str, Any] | None:
    """The cached op.gg bundle (``sync_collab``), or None."""
    path = (Path(cache_dir) if cache_dir is not None else CACHE_DIR) / f"collab-{set_key}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("groups"), list) and data["groups"] else None


def group_list(set_key: str, bundle: dict[str, Any] | None = None, bundled: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The groups the program goes by: op.gg's (``bundle``, numbered at its sync) when there is one, else the bundled
    list without numbers: ``{set_key, source: "op.gg" | "bundled", trait, holders, patch, updated, fetched_at, groups:
    [{no, units, roster, boards, avg, views | {}}]}``; None for a set with neither."""
    if bundle is not None and str(bundle.get("set_key")) == str(set_key) and bundle.get("groups"):
        return {"set_key": str(set_key), "source": SOURCE, "trait": bundle.get("trait"), "holders": list(bundle.get("holders") or []),
                "patch": bundle.get("patch") or "", "updated": bundle.get("updated"), "fetched_at": bundle.get("fetched_at"),
                "games": (bundle.get("population") or {}).get("games"), "groups": bundle["groups"]}
    own = bundled if bundled is not None else load_bundled(str(set_key))
    if own is None:
        return None
    return {"set_key": str(set_key), "source": "bundled", "trait": own.get("trait"), "holders": list(own.get("holders") or []),
            "patch": "", "updated": None, "fetched_at": None, "games": None,
            "groups": [{"no": g["no"], "units": list(g.get("units") or []), "roster": g.get("roster"), "boards": None, "avg": None, "views": {}}
                       for g in own.get("groups") or [] if isinstance(g, dict) and isinstance(g.get("no"), int)]}


def group_of(groups: dict[str, Any] | None, no: Any) -> dict[str, Any] | None:
    return next((g for g in (groups or {}).get("groups") or [] if g.get("no") == no), None)


def narrow(groups: dict[str, Any] | None, seen: Iterable[str]) -> list[int]:
    """The numbers of the groups holding every unit in ``seen`` (娑娜 and units no group has do not narrow)."""
    holders = set((groups or {}).get("holders") or [])
    want = {u for u in seen if u not in holders}
    return [g["no"] for g in (groups or {}).get("groups") or [] if want <= set(g["units"])]


def collab_units(groups: dict[str, Any] | None) -> list[str]:
    """Every unit some group has, once (the picker's units)."""
    return list(dict.fromkeys(u for g in (groups or {}).get("groups") or [] for u in g["units"]))


# ------------------------------------------------------------------ this game's group


class Choice:
    """This game's group as the player gave it on the panel (Ray 2026-12-07: 选中的组本局有效，下一局清空): the 合奏 units
    they saw (``seen``) and the group (``chosen``: theirs, or the one group left by what they saw, ``auto``). A choice made
    in a game is cleared when the next one starts; one made between games is the next game's."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.current: Any = None  # the game on now (None between games)
        self.game: Any = None  # the game the choice belongs to (None: made between games)
        self.seen: list[str] = []
        self.chosen: int | None = None
        self.auto = False

    def new_game(self, game_id: Any) -> None:
        with self._lock:
            self.current = game_id
            if game_id is None:
                return  # the game ended: its group stays on show until the next one starts
            if self.game is not None and self.game != game_id:
                self.seen, self.chosen, self.auto = [], None, False
            self.game = game_id if (self.seen or self.chosen is not None or self.game is not None) else None

    def act(self, body: dict[str, Any], groups: dict[str, Any] | None) -> dict[str, Any]:
        """One panel action: ``{"units": [unit ids]}`` (the 合奏 units seen: narrows; one group left is chosen),
        ``{"group": n}`` (that group), ``{"clear": true}``. Raises ValueError for anything else."""
        nos = {g["no"] for g in (groups or {}).get("groups") or []}
        with self._lock:
            if body.get("clear") is True:
                self.seen, self.chosen, self.auto = [], None, False
            elif "group" in body:
                no = body.get("group")
                if no is None:
                    self.chosen, self.auto = None, False
                elif isinstance(no, bool) or not isinstance(no, int) or no not in nos:
                    raise ValueError("没有这一组合奏")
                else:
                    self.chosen, self.auto = no, False
            elif "units" in body:
                units = body.get("units")
                known = set(collab_units(groups)) | set((groups or {}).get("holders") or [])
                if not isinstance(units, list) or len(units) > 12 or any(not isinstance(u, str) or u not in known for u in units):
                    raise ValueError("弈子不对：只能是合奏组里的弈子")
                self.seen = list(dict.fromkeys(units))
                left = narrow(groups, self.seen)
                if len(left) == 1 and self.seen:
                    self.chosen, self.auto = left[0], True
                elif self.auto:  # what was seen no longer leaves one group: the group it had chosen goes
                    self.chosen, self.auto = None, False
            else:
                raise ValueError("要给 units、group 或 clear")
            self.game = self.current
        return self.view(groups)

    def view(self, groups: dict[str, Any] | None) -> dict[str, Any]:
        """``{seen, chosen, auto, candidates (the numbers ``seen`` leaves), key ("collab:<n>" | None)}``."""
        with self._lock:
            seen, chosen, auto = list(self.seen), self.chosen, self.auto
        if chosen is not None and group_of(groups, chosen) is None:  # the list changed under it
            chosen, auto = None, False
        return {"seen": seen, "chosen": chosen, "auto": auto, "candidates": narrow(groups, seen),
                "key": f"collab:{chosen}" if chosen is not None else None}


def state_block(groups: dict[str, Any] | None, choice: dict[str, Any] | None, lk: Any,
                slots: EmblemSlots | None = None) -> dict[str, Any]:
    """The panel's ``collab`` block: this game's choice and, for the chosen group, its units and numbers (the list itself:
    ``GET /api/collab``, ``list_payload``); with the hand's emblems (``emblem_slots``) and a chosen group, ``jazz``: the
    key of its 爵士乐 card (``jazz_key``) and the emblems it counts, else None."""
    if groups is None:  # not an error of the block: a set without 合奏
        return {"available": False, "note": "没有合奏名单（这个赛季没有合奏，或 op.gg 没取到且程序没带名单）"}
    ch = choice or {"seen": [], "chosen": None, "auto": False, "candidates": [g["no"] for g in groups["groups"]], "key": None}
    g = group_of(groups, ch.get("chosen"))
    jazz = None
    if g is not None and slots and JAZZ.get(str(groups.get("set_key") or "")) in lk.traits:
        key = jazz_key(g["no"], slots)
        # Only show choices that fit in the card key. With shared components the options are linked across columns.
        parsed = parse_key(key, lk)
        shown = parsed[1] if parsed else None
        if shown:
            jazz = {"key": key, "linked": isinstance(shown, LinkedEmblems),
                    "emblems": [[{"trait": t, "name": lk.trait_name(t)} for t in s] for s in _columns(shown)]}
    return {"available": True, "source": groups["source"], "updated": groups.get("updated"), "patch": groups.get("patch"),
            "count": len(groups["groups"]), **ch,
            "group": group_payload(g, groups, lk) if g is not None else None, "jazz": jazz}


def _units(ids: Sequence[str], lk: Any) -> list[dict[str, Any]]:
    from .compcard import _unit_base

    return [_unit_base(u, lk) for u in ids]


def group_payload(g: dict[str, Any], groups: dict[str, Any], lk: Any) -> dict[str, Any]:
    """One group as the panel draws it: ``{no, units (cheapest first), holder, name, views: {tier1, tier2: {boards, avg,
    top4, win}}, pick: choose_view's}``."""
    units = sorted(g["units"], key=lambda u: (lk.cost(u), lk.unit_name(u)))
    views = {k: {x: v.get(x) for x in ("boards", "avg", "top4", "win", "grade")} for k, v in (g.get("views") or {}).items() if k != "active"}
    pick = choose_view(g)
    return {"no": g["no"], "units": _units(units, lk), "holders": _units(groups.get("holders") or [], lk),
            "name": " · ".join(lk.unit_name(u) for u in units), "views": views, "boards": g.get("boards"),
            "pick": {k: pick[k] for k in ("view", "label", "thin", "why")}}


def list_payload(groups: dict[str, Any] | None, lk: Any) -> dict[str, Any]:
    """``GET /api/collab``: every group (``group_payload``) and the picker's units (cheapest first), the list's source and
    date."""
    if groups is None:
        return {"available": False, "groups": [], "units": []}
    units = sorted(collab_units(groups), key=lambda u: (lk.cost(u), lk.unit_name(u)))
    return {"available": True, "source": groups["source"], "updated": groups.get("updated"), "patch": groups.get("patch"),
            "games": groups.get("games"), "groups": [group_payload(g, groups, lk) for g in groups["groups"]],
            "units": _units(units, lk), "holders": _units(groups.get("holders") or [], lk)}


# ------------------------------------------------------------------ the comp of a group


def _se(n: Any) -> float | None:
    return PLACE_SD / math.sqrt(n) if isinstance(n, (int, float)) and n > 0 else None


def choose_view(g: dict[str, Any]) -> dict[str, Any]:
    """3 合奏 or 5 合奏 for a group, by op.gg's boards of each: 5 when its average placement beats 3's by more than
    FIVE_SE standard errors of the difference (a placement's standard deviation PLACE_SD), else 3. ``{view, label, members
    (how many of the group's units beside 娑娜), thin (the view has fewer than THIN_BOARDS boards), why}``."""
    views = g.get("views") or {}
    t1, t2 = views.get("tier1") or views.get("active"), views.get("tier2")
    base = {"view": "tier1", "label": VIEW_LABEL["tier1"], "members": TIER1_MEMBERS}
    if not t1:
        return {**base, "thin": True, "why": "没有 op.gg 的这组统计（用的是程序自带的名单），按 3 合奏"}
    a1, n1 = t1.get("avg"), t1.get("boards")
    a2, n2 = (t2 or {}).get("avg"), (t2 or {}).get("boards")
    if isinstance(a1, (int, float)) and isinstance(a2, (int, float)) and _se(n1) and _se(n2):
        se = math.sqrt(_se(n1) ** 2 + _se(n2) ** 2)
        if a1 - a2 > FIVE_SE * se:
            return {"view": "tier2", "label": VIEW_LABEL["tier2"], "members": TIER2_MEMBERS, "thin": (n2 or 0) < THIN_BOARDS,
                    "why": f"5 合奏均名 {a2:.2f}（{n2} 局）比 3 合奏 {a1:.2f}（{n1} 局）好 {a1 - a2:.2f}，超过两倍误差（{FIVE_SE * se:.2f}）"}
        if a2 < a1:
            why = f"5 合奏均名 {a2:.2f} 只有 {n2} 局，比 3 合奏 {a1:.2f}（{n1} 局）好 {a1 - a2:.2f}，不到两倍误差（{FIVE_SE * se:.2f}），按 3 合奏"
        else:
            why = f"5 合奏均名 {a2:.2f}（{n2} 局）不比 3 合奏 {a1:.2f}（{n1} 局）好，按 3 合奏"
    else:
        why = f"5 合奏没有够用的统计（{n2 or 0} 局），按 3 合奏"
    return {**base, "thin": (n1 or 0) < THIN_BOARDS, "why": why}


def _unit_avg(uid: str, unit_items: dict[str, Any] | None) -> float | None:
    s = ((unit_items or {}).get("units") or {}).get(uid)
    avg = s.get("avg_place") if isinstance(s, dict) else None
    return float(avg) if type(avg) in (int, float) and 1 <= avg <= 8 else None


def carry_share(uid: str, unit_items: dict[str, Any] | None) -> float:
    """How often the unit holds a full build: its boards with a 3-item build over all its boards (MetaTFT; 0 without)."""
    games = (((unit_items or {}).get("units") or {}).get(uid) or {}).get("games")
    built = (((unit_items or {}).get("unit_builds") or {}).get(uid) or {}).get("games")
    return float(built) / float(games) if isinstance(games, (int, float)) and games > 0 and isinstance(built, (int, float)) else 0.0


def _trait_gain(uid: str, counts: dict[str, int], lk: Any, skip: set[str]) -> float:
    gain = 0.0
    for t in lk.unit_traits(uid):
        tr = lk.traits.get(t)
        bps = list(getattr(tr, "breakpoints", None) or [])
        if t in skip or not bps or len(getattr(tr, "units", None) or []) <= 1:  # a unique trait opens itself
            continue
        n = counts.get(t, 0) + 1
        nxt = next((b for b in bps if b >= n), None)
        if nxt == n:
            gain += FILL_TRAIT_NEW
        elif nxt is not None and nxt - n == 1 and n > 1:
            gain += FILL_TRAIT_NEAR
    return gain


def _count_traits(units: Iterable[str], lk: Any, extra: dict[str, list[str]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for u in dict.fromkeys(units):
        for t in dict.fromkeys(lk.unit_traits(u) + extra.get(u, [])):
            counts[t] = counts.get(t, 0) + 1
    return counts


def plan(g: dict[str, Any], groups: dict[str, Any], unit_items: dict[str, Any] | None, lk: Any) -> dict[str, Any]:
    """The comp of group ``g``: ``{view (choose_view), core: [娑娜, the group's units most on the view's boards], often:
    [op.gg's Often added on the board], fill: [the units the fill added], units (the board, 9), extra_traits ({unit: [the
    合奏 trait]} for the group's units), carries: [main carry, second carry, main tank], unseen (op.gg had no numbers)}``."""
    from .comps import unlock_only

    pick = choose_view(g)
    views = g.get("views") or {}
    v = views.get(pick["view"]) or views.get("active") or {}
    holders = [h for h in groups.get("holders") or [] if h in lk.champs]
    share = {u: float((v.get("members") or {}).get(u, {}).get("share") or 0.0) for u in g["units"]}
    members = sorted(g["units"], key=lambda u: (-share[u], -lk.cost(u), u))[: pick["members"]]
    core = holders + members
    board = list(core)
    often = [o["unit"] for o in v.get("often") or [] if (o.get("share") or 0) >= OFTEN_MIN and o["unit"] in lk.champs
             and o["unit"] not in board]
    often = often[: max(0, BOARD_SIZE - len(board))]
    board += often
    trait = groups.get("trait")
    extra = {u: [trait] for u in g["units"]} if trait else {}
    fill = []
    pool = [c.id for c in lk.setdata.champions if c.shop_unit and isinstance(c.cost, int) and c.cost > 0 and not unlock_only(c.id, lk)]
    while len(board) < BOARD_SIZE:
        counts = _count_traits(board, lk, extra)
        best, key = None, None
        for uid in pool:
            if uid in board or uid in g["units"]:  # the group's other units: not here, they would open 合奏 past the view
                continue
            avg = _unit_avg(uid, unit_items)
            if avg is None:
                continue
            k = (_trait_gain(uid, counts, lk, {trait} if trait else set()) + (FILL_MEAN_PLACE - avg), lk.cost(uid), uid)
            if key is None or k > key:
                best, key = uid, k
        if best is None:
            break
        board.append(best)
        fill.append(best)
    return {"view": pick, "core": core, "members": members, "often": often, "fill": fill, "units": board, "extra_traits": extra,
            "carries": _carries(board, holders, unit_items, lk), "holders": holders, "unseen": not views}


def _carries(board: list[str], holders: list[str], unit_items: dict[str, Any] | None, lk: Any) -> list[str]:
    """[main carry, second carry, main tank]: the two non-tanks and the tank that most often hold a full build (``carry_share``)."""
    on = [u for u in board if u not in holders]  # 娑娜 does not attack (her ability's text): no item holder
    tank = [u for u in on if _is_tank(u, lk)]
    dmg = [u for u in on if u not in tank]
    rank = lambda u: (-carry_share(u, unit_items), -lk.cost(u), u)  # noqa: E731
    dmg.sort(key=rank)
    tank.sort(key=rank)
    return dmg[:2] + tank[:1]


# ------------------------------------------------------------------ 爵士乐: the most active traits 9 units can hold

# Ray 2026-12-07:「有转职的时候应该搭配爵士乐尽可能开更多的羁绊」. 爵士乐 gives the team health and damage amplification for
# every active trait that is not a unique one (its set-data text, read by ``jazz_rates``: (2) 1% / 1%, (3) 1.5% / 1.5%, (4)
# 2% / 1.75%), and an emblem is the cheapest way to open one more trait; 合奏 itself and the band 娑娜 guests count too.
JAZZ = {"19": "DA_Jazz19"}
# The bands 娑娜 can guest (音乐总监:「在娑娜登场时，选择一支要客串的乐队，从而获得该乐队的羁绊」) are the traits whose units the
# set data lists her under besides her own (``guest_bands``): K/DA, 离子火花, 真实伤害, 心之钢, 五杀乐队 - the five datatft's S19
# trait tracker keeps as hers (its seasonRules chunk, conditionalTraits, read 2026-12-07).
# K/DA counts its units' stars (「【K/DA】弈子会基于其总星级发布新歌」, breakpoints 3 to 21): a unit costing up to
# TWO_STAR_MAX_COST counts as 2 stars, a dearer one as 1 - what datatft's tracker counts (its best board for #8 with 护卫 and
# 爵士乐 emblems, 2026-12-07: 妮蔻 and 蕾欧娜 make「3 K/DA」).
STAR_TRAITS = {"19": ("DA_KDA19",)}
TWO_STAR_MAX_COST = 3
JAZZ_MIN = 2  # 爵士乐 on the board (units and 爵士乐 emblems): its first breakpoint
# the 爵士乐 board comes first (首推) when its statistics are at most this many placements worse than the plain board's: a
# trait count is not a statistic, but the 爵士乐 bonus the statistics of single units do not see breaks a near tie
JAZZ_TIE = 0.1
JAZZ_BEAM = 120  # boards kept at each step of the search (a beam: a heuristic, not every board of 9)
JAZZ_COMBOS = 8  # emblem choices tried (a Spatula in hand makes one of several emblems)
JAZZ_CLIMB = 3  # the beam's best boards improved by swapping units (``jazz_plan``'s climb)
JAZZ_SWAPS = 6  # swap rounds a board gets at most
JAZZ_RATE = re.compile(r"\((\d+)\)\s*([\d.]+)\s*%\s*[，,]\s*([\d.]+)\s*%")
KEY_MAX = 120  # server.COMP_KEY's length


def jazz_rates(lk: Any, jazz: str) -> dict[int, tuple[float, float]]:
    """爵士乐's bonus per active trait at each breakpoint, from its set-data text: {2: (health %, damage amp %), ...}."""
    desc = getattr(lk.traits.get(jazz), "desc", None) or {}
    text = desc.get("zh_cn") or next(iter(desc.values()), "") if isinstance(desc, dict) else str(desc)
    return {int(m.group(1)): (float(m.group(2)), float(m.group(3))) for m in JAZZ_RATE.finditer(text or "")}


def counted_traits(lk: Any, collab_trait: str | None) -> dict[str, int]:
    """{trait: its first breakpoint} for every trait 爵士乐 counts once active: one with breakpoints and more than one unit
    (a unique trait does not count); 合奏 counts though the set data lists only 娑娜 under it."""
    out = {}
    for tid, tr in lk.traits.items():
        bps = [b for b in getattr(tr, "breakpoints", None) or [] if isinstance(b, int) and b > 0]
        if bps and (tid == collab_trait or len(getattr(tr, "units", None) or []) > 1):
            out[tid] = min(bps)
    return out


def guest_bands(lk: Any, holders: Sequence[str]) -> list[str]:
    """The traits a holder (娑娜) can guest: those whose units the set data lists her under, not among her own traits."""
    out: list[str] = []
    for h in holders:
        own = set(lk.unit_traits(h))
        out += [tid for tid, tr in lk.traits.items() if h in (getattr(tr, "units", None) or []) and tid not in own and tid not in out]
    return out


def stars(uid: str, lk: Any) -> int:
    """The stars a unit is counted with where a trait counts stars (STAR_TRAITS): 2 up to TWO_STAR_MAX_COST, else 1."""
    cost = lk.cost(uid)
    return 2 if isinstance(cost, int) and 0 < cost <= TWO_STAR_MAX_COST else 1


@dataclass(frozen=True)
class LinkedEmblems:
    """Complete, mutually exclusive sets of emblems when two bases compete for the same component."""

    combos: tuple[tuple[str, ...], ...]


EmblemSlots = list[list[str]] | LinkedEmblems


def _columns(slots: EmblemSlots) -> list[list[str]]:
    """The picker shows one column per emblem. The search must use the complete combinations for linked slots."""
    if isinstance(slots, LinkedEmblems):
        return [list(dict.fromkeys(column)) for column in zip(*slots.combos)]
    return slots


def emblem_slots(hand: dict[str, Any] | None) -> EmblemSlots:
    """Held emblems and the maximum number craftable together. Reserve each physical half of a recipe once."""
    slots = [[e["trait"]] for e in (hand or {}).get("emblems") or [] if isinstance(e, dict) and e.get("trait")]
    recipes = [(c.get("base_slot"), c.get("partner_slot", ("recipe", i)), c["trait"])
               for i, c in enumerate((hand or {}).get("craftable") or [])
               if isinstance(c, dict) and c.get("kind") == "emblem" and c.get("trait")]
    bases = list(dict.fromkeys(b for b, _, _ in recipes))
    partners = list(dict.fromkeys(p for _, p, _ in recipes))
    if len(partners) == len(recipes):  # no component is shared, including the ordinary one-base case
        return slots + [list(dict.fromkeys(t for b, _, t in recipes if b == base)) for base in bases]

    # A bipartite matching of physical slots. Walk the larger side once, tracking used copies on the smaller
    # side. All paths with the same used copies have the same remaining options, so keep at most the search
    # budget of distinct trait sets per state. Two copies of the same component may make two identical emblems.
    if len(partners) < len(bases):
        recipes = [(p, b, t) for b, p, t in recipes]
    rows: dict[Any, list[tuple[Any, str]]] = {}
    for column, row, trait in recipes:
        rows.setdefault(row, []).append((column, trait))
    states: dict[frozenset, dict[tuple[str, ...], None]] = {frozenset(): {(): None}}
    for options in rows.values():
        nxt = {used: dict(paths) for used, paths in states.items()}  # skip this copy
        for used, paths in states.items():
            for column, trait in options:
                if column in used:
                    continue
                out = nxt.setdefault(used | {column}, {})
                for path in paths:
                    if len(out) >= JAZZ_COMBOS:
                        break
                    out[tuple(sorted((*path, trait)))] = None
        states = nxt
    n = max(map(len, states))
    choices = dict.fromkeys(path for used, paths in states.items() if len(used) == n for path in paths)
    if n == 1:  # one partner for several bases: the recipes are alternatives in a single slot
        return slots + [[choice[0] for choice in choices]]
    if len(choices) == 1:
        return slots + [[t] for t in next(iter(choices))]
    held = tuple(s[0] for s in slots)
    return LinkedEmblems(tuple(held + choice for choice in itertools.islice(choices, JAZZ_COMBOS)))


def _token(tid: str) -> str:
    return tid[3:] if tid.startswith("DA_") else tid


def jazz_key(no: int, slots: EmblemSlots) -> str:
    """The card key of group ``no``'s 爵士乐 board with these emblem slots: ``collab:<no>:jazz:<slot>+<slot>``, a slot its
    traits joined by "." (without the "DA_"). Linked slots list whole combinations separated by ":"; options
    past ``KEY_MAX`` characters are left out."""
    key = f"collab:{no}:jazz:"
    parts: list[str] = []
    if isinstance(slots, LinkedEmblems):
        for combo in slots.combos:
            part = "+".join(map(_token, combo))
            if len(key + ":".join(parts + [part])) > KEY_MAX:
                break
            parts.append(part)
        if parts:
            return key + ":".join(parts)
        slots = [[t] for t in slots.combos[0]]  # even one set overflows: keep a feasible subset
    for s in slots:
        opts: list[str] = []
        for t in s:
            if len(key + "+".join(parts + [".".join(opts + [_token(t)])])) > KEY_MAX:
                break
            opts.append(_token(t))
        if not opts:
            break
        parts.append(".".join(opts))
    return key + "+".join(parts)


def parse_key(key: str, lk: Any) -> tuple[int, EmblemSlots | None] | None:
    """(group number, emblem slots) or None for an invalid key. Skip unknown independent options but reject
    incomplete combinations, which cannot be mixed with other rows."""
    parts = str(key or "").split(":", 3)
    if len(parts) < 2 or parts[0] != "collab":
        return None
    try:
        no = int(parts[1])
    except ValueError:
        return None
    if len(parts) == 2:
        return no, None
    if parts[2] != "jazz":
        return None

    def expand(token: str) -> str:
        return "DA_" + token if "DA_" + token in lk.traits else token

    payload = parts[3] if len(parts) > 3 else ""
    if ":" in payload:
        combos = tuple(tuple(map(expand, row.split("+"))) for row in payload.split(":"))
        if len(combos) > JAZZ_COMBOS or any(len(row) != len(combos[0]) or any(t not in lk.traits for t in row) for row in combos):
            return None
        return no, LinkedEmblems(combos)
    slots = []
    for s in payload.split("+"):
        opts = [t for t in map(expand, s.split(".")) if t in lk.traits]
        if opts:
            slots.append(opts)
    return no, slots


def board_place(units: Sequence[str], holders: Iterable[str], unit_items: dict[str, Any] | None) -> float | None:
    """Compare complete boards only, with measured MetaTFT placements for every unit except 娑娜. The fallback
    in the search and op.gg averages conditional on playing 合奏 are not unit statistics for this comparison."""
    if len(units) != BOARD_SIZE:
        return None
    skip = set(holders)
    vals = []
    for u in units:
        if u in skip:
            continue
        avg = _unit_avg(u, unit_items)
        if avg is None:
            return None
        vals.append(avg)
    return round(sum(vals) / len(vals), 3) if vals else None


def _place_emblems(board: list[str], combo: Sequence[str], traits: dict[str, list[str]], holders: list[str], carries: list[str],
                   lk: Any) -> list[tuple[str, str]] | None:
    """(emblem trait, holder) for each emblem: a unit without that trait that holds no emblem yet, a non-carry first, the
    cheapest first, 娑娜 last; None when one has no such unit."""
    taken: set[str] = set()
    out = []
    for t in combo:
        cands = [u for u in board if t not in traits[u] and u not in taken]
        if not cands:
            return None
        u = min(cands, key=lambda u: (u in holders, u in carries, lk.cost(u), u))
        taken.add(u)
        traits[u] = traits[u] + [t]
        out.append((t, u))
    return out


def jazz_plan(g: dict[str, Any], groups: dict[str, Any], unit_items: dict[str, Any] | None, lk: Any,
              slots: EmblemSlots) -> dict[str, Any] | None:
    """Group ``g``'s 爵士乐 board: ``plan``'s core (娑娜 and the group's units of the view), at least JAZZ_MIN 爵士乐, then
    the units of the shop (not the group's others, not the unlock-only ones) that make the most active traits
    (``counted_traits``) with one emblem of each slot on a unit without its trait and 娑娜 guesting the band that opens one
    more; ties by the larger 爵士乐 bonus, then the better statistics (``board_place``). A beam search (JAZZ_BEAM boards a
    step). ``plan``'s fields (often empty; ``jazz_units`` the 爵士乐 the search added) and ``jazz: {active, traits, count,
    tier, rate, hp, amp, band, emblems, place, base}``; None when the set has no 爵士乐 or no board reaches JAZZ_MIN."""
    from .comps import unlock_only

    set_key = str(groups.get("set_key") or "")
    jazz = JAZZ.get(set_key)
    if not jazz or jazz not in lk.traits:
        return None
    base = plan(g, groups, unit_items, lk)
    trait = groups.get("trait")
    first = counted_traits(lk, trait)
    names = list(first)
    idx = {t: i for i, t in enumerate(names)}
    need = [first[t] for t in names]
    ji = idx.get(jazz)
    if ji is None:
        return None
    holders0 = [h for h in groups.get("holders") or [] if h in lk.champs]
    bands = [idx[b] for b in guest_bands(lk, holders0) if b in idx]
    starry = {idx[s] for s in STAR_TRAITS.get(set_key, ()) if s in idx}
    holders, core = base["holders"], list(base["core"])
    extra = {u: [trait] for u in g["units"]} if trait else {}
    pool = [c.id for c in lk.setdata.champions if c.shop_unit and isinstance(c.cost, int) and c.cost > 0 and not unlock_only(c.id, lk)
            and c.id not in core and c.id not in g["units"]]
    own = {u: list(dict.fromkeys(lk.unit_traits(u) + extra.get(u, []))) for u in core + pool}
    ut = {u: [i for t in own[u] if t in idx for i in [idx[t]] * (stars(u, lk) if idx[t] in starry else 1)] for u in own}
    # Missing data stays neutral while exploring boards. Never publish this estimate as a measured placement.
    pl = {u: _unit_avg(u, unit_items) or FILL_MEAN_PLACE for u in own}
    core_places = [pl[u] for u in core if u not in holders]
    core_total = sum(core_places)
    rates = jazz_rates(lk, jazz)
    free = BOARD_SIZE - len(core)

    def band_gain(c: list[int]) -> int:
        return 1 if any(c[b] == need[b] - 1 for b in bands) else 0

    def active(c: list[int]) -> int:
        return sum(1 for n, k in zip(c, need) if n >= k)

    def value(key: Sequence[str], c: list[int]) -> tuple[float, ...] | None:
        """The board's rank: (active traits, 爵士乐's health bonus, -its statistics); None below JAZZ_MIN 爵士乐."""
        if c[ji] < JAZZ_MIN:
            return None
        n = active(c) + band_gain(c)
        tier = max((b for b in rates if b <= c[ji]), default=None)
        hp = rates[tier][0] * n if tier is not None else 0.0
        mean = (core_total + sum(pl[u] for u in key)) / (len(core_places) + len(key))
        return (n, hp, -round(mean, 3))

    def swap(c: list[int], out: Sequence[str], into: Sequence[str]) -> list[int]:
        c = c[:]
        for u in out:
            for i in ut[u]:
                c[i] -= 1
        for u in into:
            for i in ut[u]:
                c[i] += 1
        return c

    def climb(key: tuple[str, ...], c: list[int], v: tuple[float, ...]) -> tuple[tuple[str, ...], list[int], tuple[float, ...]]:
        """Swap one, then two of the added units for others of the pool while the board ranks higher (JAZZ_SWAPS rounds)."""
        cur = list(key)
        for _ in range(JAZZ_SWAPS):
            better = None
            rest = [u for u in pool if u not in cur]
            for k in (1, 2):
                for out in itertools.combinations(cur, k):
                    for into in itertools.combinations(rest, k):
                        c2 = swap(c, out, into)
                        nk = [u for u in cur if u not in out] + list(into)
                        v2 = value(nk, c2)
                        if v2 is not None and v2 > v and (better is None or v2 > better[2]):
                            better = (nk, c2, v2)
                if better is not None:
                    break
            if better is None:
                break
            cur, c, v = better
        return tuple(sorted(cur)), c, v

    found: list[tuple[tuple[float, ...], tuple[str, ...], tuple[str, ...], list[int]]] = []
    combos = slots.combos if isinstance(slots, LinkedEmblems) else itertools.product(*slots)
    for combo in itertools.islice(combos, JAZZ_COMBOS):
        start = [0] * len(names)
        for u in core:
            for i in ut[u]:
                start[i] += 1
        for t in combo:
            if t in idx:
                start[idx[t]] += 1
        beam: list[tuple[tuple[str, ...], list[int]]] = [((), start)]
        for step in range(free):
            left = free - step - 1
            nxt: dict[tuple[str, ...], list[int]] = {}
            for chosen, counts in beam:
                for u in pool:
                    if u in chosen:
                        continue
                    key = tuple(sorted(chosen + (u,)))
                    if key in nxt:
                        continue
                    c = counts[:]
                    for i in ut[u]:
                        c[i] += 1
                    if c[ji] + left < JAZZ_MIN:
                        continue
                    nxt[key] = c
            scored = []
            for key, c in nxt.items():
                on = near = 0
                for n, k in zip(c, need):
                    if n >= k:
                        on += 1
                    elif n == k - 1:
                        near += 1
                scored.append(((on + band_gain(c), near, -sum(pl[u] for u in key) / len(key)), key, c))
            scored.sort(key=lambda s: s[0], reverse=True)
            beam = [(key, c) for _, key, c in scored[:JAZZ_BEAM]]
        for key, c in beam:
            v = value(key, c)
            if v is not None:
                found.append((v, combo, key, c))
    if not found:
        return None
    # the search's best few boards, each improved by swapping units (the beam misses some boards a swap or two reaches)
    found.sort(key=lambda f: f[0], reverse=True)
    best = None
    for v, combo, key, c in found[:JAZZ_CLIMB]:
        key, c, v = climb(key, c, v)
        if best is None or v > best[0]:
            best = (v, combo, key, c)
    assert best is not None
    _, combo, key, counts = best
    added = sorted(key, key=lambda u: (jazz not in own[u], -lk.cost(u), u))
    board = core + added
    carries = _carries(board, holders, unit_items, lk)
    traits = {u: list(own[u]) for u in board}
    placed = _place_emblems(board, combo, traits, holders, carries, lk) or []
    band = next((names[b] for b in bands if counts[b] == need[b] - 1), None)
    extra2: dict[str, list[str]] = {u: [t for t in traits[u] if t not in lk.unit_traits(u)] for u in board}
    for h in holders[:1]:
        if band:
            extra2[h] = extra2.get(h, []) + [band]
    extra2 = {u: ts for u, ts in extra2.items() if ts}

    def tally(units: Sequence[str], more: dict[str, list[str]]) -> list[int]:
        c = [0] * len(names)
        for u in dict.fromkeys(units):
            for tid in dict.fromkeys(lk.unit_traits(u) + more.get(u, [])):
                if tid in idx:
                    c[idx[tid]] += stars(u, lk) if idx[tid] in starry else 1
        return c

    final = tally(board, extra2)
    on = sorted(((names[i], n) for i, n in enumerate(final) if n >= need[i]), key=lambda x: (-x[1], x[0]))
    jc = final[ji]
    tier = max((b for b in rates if b <= jc), default=None)
    rate = rates.get(tier) if tier is not None else None
    base_c = tally(base["units"], base["extra_traits"])
    base_on = active(base_c) + band_gain(base_c)  # the plain comp: no emblem, 娑娜 guesting as well
    me = board_place(board, holders, unit_items)
    them = board_place(base["units"], holders, unit_items)
    first = None if me is None or them is None else round(me - them, 3) <= JAZZ_TIE
    return {**base, "often": [], "fill": [u for u in added if jazz not in own[u]], "jazz_units": [u for u in added if jazz in own[u]],
            "units": board, "extra_traits": extra2, "carries": carries,
            "jazz": {"trait": jazz, "active": len(on), "traits": [{"trait": t, "count": k} for t, k in on], "count": jc, "tier": tier,
                     "rate": list(rate) if rate else None, "hp": round(rate[0] * len(on), 2) if rate else None,
                     "amp": round(rate[1] * len(on), 2) if rate else None, "band": band,
                     "emblems": [{"trait": t, "unit": u} for t, u in placed], "slots": _columns(slots),
                     "place": me, "base": {"active": base_on, "place": them},
                     "first": first}}



def _is_tank(uid: str, lk: Any) -> bool:
    from .tanks import tank_role

    return tank_role(uid, lk)


_CURRENT: dict[str, Any] = {}


def current(set_key: str, cache_dir: Path | None = None) -> dict[str, Any] | None:
    """``group_list`` of what is on disk (op.gg's cached groups, else the bundled list), read again only when the cached
    file changed: for the panel's routes outside the live loop (the demo, the card route of a panel without live)."""
    path = (Path(cache_dir) if cache_dir is not None else CACHE_DIR) / f"collab-{set_key}.json"
    try:
        stamp: Any = path.stat().st_mtime_ns
    except OSError:
        stamp = None
    key = (str(set_key), str(path), stamp)
    if _CURRENT.get("key") != key:
        _CURRENT.update(key=key, groups=group_list(str(set_key), load_collab(str(set_key), cache_dir)))
    return _CURRENT["groups"]

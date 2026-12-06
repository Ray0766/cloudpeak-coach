"""Post-game review data: the whole lobby round by round, the final boards, and the decision points.

Sources (all local): the live timeline (``logs/timeline/*.jsonl``: decision,
offer and game_end events), the game index from :mod:`cloudpeak.games`, the
marks the player sets on the review page (``logs/reviews/marks.json``), every
end-of-game write of a game (``logs/games/<id>.snapshots.jsonl``: eight
players' health and boards per write) and the purchase ledger
(``logs/games/<id>.ledger.json``).

Per game the payload has the eight players' health and board-strength curves
over the writes (strength is :func:`cloudpeak.scout.board_strength`, a
heuristic), the final eight boards side by side, and each decision point with
where the player stood in the lobby at that moment (the newest write before it:
the client writes when combat starts, so a planning-phase decision sees the
boards of the combat before). Games whose snapshots file is missing fall back
to the saved final file ``logs/games/<id>.json`` (one write).

:func:`build_review` is pure; :func:`load_review` reads the files and calls it.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable

from .advisor import Call, agrees, infer_action
from .config import LOGS_DIR
from .models import SetData
from .perceive import HudState
from .scout import board_strength, lobby_ranks, unit_count, unit_view

TIMELINE_DIR = LOGS_DIR / "timeline"
GAMES_DIR = LOGS_DIR / "games"  # same folder as games.GAMES_DIR (not imported: games pulls in the client-log reader)
MARKS_PATH = LOGS_DIR / "reviews" / "marks.json"
VERDICTS = ("advice", "me", "unclear")
DEFAULT_GAME_S = 2400


def load_events(timeline_dir: Path = TIMELINE_DIR) -> list[dict[str, Any]]:
    from .games import read_lines

    events: list[dict[str, Any]] = []
    for path in sorted(Path(timeline_dir).glob("live-*.jsonl")):
        try:
            lines = read_lines(path)
        except OSError:
            continue
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and isinstance(event.get("ts"), (int, float)):
                events.append(event)
    events.sort(key=lambda e: e["ts"])
    return events


def load_marks(path: Path = MARKS_PATH) -> dict[str, str]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items() if v in VERDICTS} if isinstance(data, dict) else {}


def save_mark(key: str, verdict: str | None, path: Path = MARKS_PATH) -> dict[str, str]:
    if verdict is not None and verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS} or null")
    marks = load_marks(path)
    if verdict is None:
        marks.pop(key, None)
    else:
        marks[key] = verdict
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(marks, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return marks


def blank_snapshot(snap: dict[str, Any]) -> bool:
    """A kept start-of-game write (``games.is_blank``): nobody alive, with a standing 1-8 or a unit."""
    from .games import valid_placement

    return not any(
        isinstance(p, dict) and (p.get("alive") or valid_placement(p.get("standing")) is not None or p.get("units"))
        for p in snap.get("players") or []
    )


def load_snapshots(game_id: Any, games_dir: Path = GAMES_DIR) -> list[dict[str, Any]]:
    """Every end-of-game write kept for a game (``games.make_snapshot`` records), oldest first, but the
    start-of-game write (every health and standing -1, no units: no lobby to show)."""
    from .games import read_lines

    try:
        lines = read_lines(Path(games_dir) / f"{game_id}.snapshots.jsonl")
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            snap = json.loads(line)
        except ValueError:
            continue
        if isinstance(snap, dict) and isinstance(snap.get("players"), list) and not blank_snapshot(snap):
            out.append(snap)
    out.sort(key=lambda s: (s.get("write") or 0, s.get("mtime") or 0))
    return out


def final_file_snapshot(game: dict[str, Any], games_dir: Path = GAMES_DIR, alias: dict[str, str] | None = None) -> dict[str, Any] | None:
    """One snapshot from the saved final file ``<id>.json`` (games recorded before snapshots were kept).

    The local player is the one whose Riot ID equals the index record's ``riot_id``."""
    from .games import make_snapshot, riot_tag

    path = Path(games_dir) / f"{game.get('game_id')}.json"
    try:
        eog = json.loads(path.read_text(encoding="utf-8"))
        mtime = path.stat().st_mtime
    except (OSError, ValueError):
        return None
    players = (eog.get("statsBlock") or {}).get("players") if isinstance(eog, dict) else None
    if not isinstance(players, list):
        return None
    me = next((p for p in players if isinstance(p, dict) and game.get("riot_id") and riot_tag(p) == game.get("riot_id")), None)
    snap = make_snapshot(eog, mtime, me.get("PUUID") if me else None, write=0, alias=alias)
    snap["from_final_file"] = True
    return snap


def load_ledger(game_id: Any, games_dir: Path = GAMES_DIR, alias: dict[str, str] | None = None) -> dict[str, Any] | None:
    """A game's saved ledger; with ``alias`` (stats.unit_alias_map) unit ids still in client asset
    names are mapped to set-data ids (``games.remap_ledger``)."""
    try:
        data = json.loads((Path(games_dir) / f"{game_id}.ledger.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if alias:
        from .games import remap_ledger

        data = remap_ledger(data, alias)
    return data


def _pkey(p: dict[str, Any]) -> str:
    return str(p.get("key") or f"slot{p.get('slot')}")


def _slot_order(v: Any) -> int:
    return v if isinstance(v, int) else 9


def game_rounds(snapshots: list[dict[str, Any]], setdata: SetData | None) -> dict[str, Any] | None:
    """Health and strength of all eight players at every write, and the final boards side by side."""
    snaps = [s for s in snapshots or [] if isinstance(s, dict) and s.get("players")]
    if not snaps:
        return None
    writes = [
        {"write": s.get("write"), "length_s": s.get("length_s"), "stage": s.get("stage"), "alive": s.get("alive"), "mtime": s.get("mtime")}
        for s in snaps
    ]
    series: dict[str, dict[str, Any]] = {}
    for i, s in enumerate(snaps):
        for p in s["players"]:
            if not isinstance(p, dict):
                continue
            row = series.setdefault(
                _pkey(p),
                {"slot": p.get("slot"), "name": p.get("name") or "", "me": bool(p.get("me")),
                 "hp": [None] * len(snaps), "strength": [None] * len(snaps)},
            )
            row["me"] = row["me"] or bool(p.get("me"))
            row["hp"][i] = p.get("health")
            row["strength"][i] = board_strength(p.get("units"), setdata)
    champs = setdata.champion_by_id() if setdata is not None else {}
    items = setdata.item_by_id() if setdata is not None else {}
    last = snaps[-1]
    last_players = [p for p in last["players"] if isinstance(p, dict)]
    ranks = lobby_ranks(last_players, setdata)
    final = []
    for p in last_players:
        units = [u for u in p.get("units") or [] if isinstance(u, dict)]
        final.append(
            {
                "slot": p.get("slot"),
                "name": p.get("name") or "",
                "me": bool(p.get("me")),
                "standing": p.get("standing"),
                "alive": bool(p.get("alive")),
                "health": p.get("health"),
                "strength": ranks[p.get("slot")]["strength"],
                "unit_count": unit_count(units, setdata),
                "units": sorted((unit_view(u, champs, items) for u in units), key=lambda v: (-(v["cost"] or 0), -v["star"], v["name"])),
            }
        )
    final.sort(key=lambda b: (b["standing"] if isinstance(b["standing"], int) else 9, _slot_order(b["slot"])))
    players = sorted(series.values(), key=lambda r: (not r["me"], _slot_order(r["slot"])))
    return {
        "writes": writes,
        "players": players,
        "final_boards": final,
        "final_alive": last.get("alive"),
        "from_final_file": bool(last.get("from_final_file")),
        "source": "eog",
        "strength_source": "rule",
        "note": "每次结算文件写入一个点（客户端在开战和有人出局时写）；强度是启发式（费用×星级×装备），不是胜率"
        + ("；这局只存了最后一次写入" if len(snaps) == 1 else ""),
    }


def lobby_at(ts: float, snapshots: list[dict[str, Any]], setdata: SetData | None) -> dict[str, Any] | None:
    """Where the local player stood in the newest write at or before ``ts`` (None when no write is that old)."""
    before = [s for s in snapshots or [] if isinstance(s.get("mtime"), (int, float)) and s["mtime"] <= ts and s.get("players")]
    if not before:
        return None
    snap = before[-1]
    players = [p for p in snap["players"] if isinstance(p, dict)]
    me = next((p for p in players if p.get("me")), None)
    if me is None:
        return None
    r = lobby_ranks(players, setdata)[me.get("slot")]
    return {
        "write": snap.get("write"),
        "stage": snap.get("stage"),
        "alive": sum(1 for p in players if p.get("alive")),
        "health": me.get("health"),
        "strength": r["strength"],
        "strength_rank": r["strength_rank"],
        "hp_rank": r["hp_rank"],
    }


def _hud(d: dict[str, Any] | None) -> HudState | None:
    if not isinstance(d, dict):
        return None
    fields = ("stage", "gold", "level", "xp", "hp", "shop", "shop_text", "streak", "odds", "others_hp")
    known = {k: d.get(k) for k in fields if k in d}
    return HudState(**known)


def _summary(points: list[dict[str, Any]]) -> dict[str, Any]:
    compared = [p for p in points if p["agree"] is not None]
    disagree = [p for p in compared if p["agree"] is False]
    marked = [p for p in disagree if p.get("mark")]
    advice = sum(1 for p in marked if p["mark"] == "advice")
    me = sum(1 for p in marked if p["mark"] == "me")
    return {
        "points": len(points),
        "compared": len(compared),
        "agree": len(compared) - len(disagree),
        "disagree": len(disagree),
        "marked": len(marked),
        "advice_right": advice,
        "me_right": me,
        "unclear": sum(1 for p in marked if p["mark"] == "unclear"),
        "advice_share": round(advice / (advice + me), 3) if advice + me else None,
    }


def _sort_time(g: dict[str, Any], snaps: list[dict[str, Any]]) -> float:
    """When a game ended, for the newest-first order: its end time, else (a log-only record of a game
    whose log stopped mid-game) its last kept write, else 0."""
    end = g.get("ended_at")
    if isinstance(end, (int, float)):
        return float(end)
    times = [s["mtime"] for s in snaps if isinstance(s.get("mtime"), (int, float))]
    return max(times) if times else 0.0


def build_review(
    events: Iterable[dict[str, Any]],
    games: list[dict[str, Any]],
    marks: dict[str, str],
    snapshots: dict[str, list[dict[str, Any]]] | None = None,
    setdata: SetData | None = None,
    ledgers: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Group decision points by game and add the lobby view per game.

    ``snapshots``: game id (str) -> that game's writes (``load_snapshots``); ``ledgers``: game id -> ledger.
    Both optional: without them the payload is the decision reconciliation alone."""
    events = list(events)
    snapshots = snapshots or {}
    ledgers = ledgers or {}
    windows = []
    for g in games:
        end = g.get("ended_at")
        if not isinstance(end, (int, float)):
            continue
        length = g.get("length_s") if isinstance(g.get("length_s"), (int, float)) else DEFAULT_GAME_S
        windows.append((end - length - 120, end + 5, g))

    def game_of(ts: float) -> dict[str, Any] | None:
        for start, end, g in windows:
            if start <= ts <= end:
                return g
        return None

    groups: dict[str, dict[str, Any]] = {}

    def group(g: dict[str, Any] | None) -> dict[str, Any]:
        key = str(g["game_id"]) if g else "unassigned"
        if key not in groups:
            groups[key] = {"game": g, "points": [], "offers": []}
        return groups[key]

    decisions = [e for e in events if e.get("type") == "decision"]
    for e in decisions:
        group(game_of(e["ts"]))["points"].append(e)
    for e in events:
        if e.get("type") in ("offer_open", "offer_change"):
            group(game_of(e["ts"]))["offers"].append(
                {"time": e.get("time"), "options": [o.get("name") or o.get("ocr_text") for o in e.get("options") or []], "frame": e.get("frame")}
            )
    for g in games:  # games with the lobby's writes get a block even without decision points
        if snapshots.get(str(g.get("game_id"))):
            group(g)

    out_games = []
    for key, grp in groups.items():
        raw = grp["points"]
        points = []
        for i, e in enumerate(raw):
            before = _hud(e.get("hud"))
            after = _hud(raw[i + 1].get("hud")) if i + 1 < len(raw) else None
            call = Call(**{k: v for k, v in (e.get("call") or {}).items() if k in ("kind", "text", "reasons", "source", "plan")}) if e.get("call") else Call("none", "")
            action = infer_action(before, after) if before else "未知"
            mark_key = f"{e['ts']:.3f}"
            points.append(
                {
                    "key": mark_key,
                    "time": e.get("time"),
                    "stage": e.get("stage"),
                    "gold": before.gold if before else None,
                    "level": before.level if before else None,
                    "hp": before.hp if before else None,
                    "call": call.text,
                    "call_kind": call.kind,
                    "call_source": call.source,  # "blitz" | "metatft": the target comp's tempo; "rule": the generic table
                    "call_plan": call.plan,
                    "reasons": call.reasons,
                    "action": action,
                    "agree": agrees(call, action),
                    "mark": marks.get(mark_key),
                    "frame": e.get("frame"),
                    "shown": bool(e.get("shown", False)),  # the call was on screen during the match
                    "lobby": lobby_at(e["ts"], snapshots.get(key) or [], setdata),
                }
            )
        g = grp["game"]
        ledger = ledgers.get(key)
        out_games.append(
            {
                "id": key,
                "game": g and {
                    k: g.get(k)
                    for k in ("game_id", "placement", "placement_range", "placement_note", "queue", "ranked", "ended_at_text", "length_s")
                },
                "points": points,
                "offers": grp["offers"],
                "summary": _summary(points),
                "rounds": game_rounds(snapshots.get(key) or [], setdata),
                "ledger": {k: ledger.get(k) for k in ("totals", "screens", "copies_note")} if ledger else None,
                "sort": _sort_time(g, snapshots.get(key) or []) if g else float("inf"),
            }
        )
    out_games.sort(key=lambda x: x.pop("sort"), reverse=True)
    for g in out_games:
        g["advice_shown"] = any(p["shown"] for p in g["points"])
    all_points = [p for g in out_games for p in g["points"]]
    return {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "games": out_games,
        "overall": _summary(all_points),
        # kept apart: once the call is on screen, agreeing with it is no longer an independent judgement
        "overall_shadow": _summary([p for p in all_points if not p["shown"]]),
        "overall_shown": _summary([p for p in all_points if p["shown"]]),
    }


def load_review(
    setdata: SetData | None = None,
    *,
    timeline_dir: Path = TIMELINE_DIR,
    games_dir: Path = GAMES_DIR,
    marks_path: Path = MARKS_PATH,
    alias: dict[str, str] | None = None,
    bundle: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Read the timeline, the game index, marks, snapshots and ledgers, and build the review payload.

    With ``db_path`` (stats.db, opened read-only) and/or ``bundle`` (MetaTFT) it also adds ``personal``
    (:func:`cloudpeak.personal.personal_state`)."""
    from .games import GameRecorder

    games = GameRecorder(out_dir=Path(games_dir)).games()
    snaps: dict[str, list[dict[str, Any]]] = {}
    ledgers: dict[str, dict[str, Any]] = {}
    for g in games:
        gid = str(g.get("game_id"))
        got = load_snapshots(gid, games_dir)
        if not got and g.get("final_board"):
            one = final_file_snapshot(g, games_dir, alias)
            got = [one] if one else []
        if got:
            snaps[gid] = got
        led = load_ledger(gid, games_dir, alias)
        if led:
            ledgers[gid] = led
    out = build_review(load_events(timeline_dir), games, load_marks(marks_path), snaps, setdata, ledgers)
    if bundle is not None or db_path is not None:
        try:
            from .personal import load_field_stats, load_my_games, personal_state

            mine = load_my_games(db_path, Path(games_dir) / "index.jsonl", alias)
            field = load_field_stats(db_path, setdata.set_key if setdata else None) if db_path else None
            out["personal"] = personal_state(mine, field, bundle, setdata)
        except Exception as exc:  # the personal table is an extra: never let it break the review page
            out["personal"] = {"available": False, "note": f"个人统计出错：{type(exc).__name__}: {exc}"[:200]}
    return out

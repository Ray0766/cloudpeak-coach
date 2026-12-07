"""Replay a recorded game through the panel, one build per end-of-game write, the way live judges it.

``python -m cloudpeak replaygame [last | all | <game id> ...]`` reads what the live monitor kept of a game in
``logs/games`` (``<id>.snapshots.jsonl``: every end-of-game write with the eight boards; ``<id>.ledger.json``: the
client log's purchases and star-ups with their times; ``<id>.augments.json``: the augment picks; ``index.jsonl``:
the placement and the final board) and in ``logs/timeline`` (the HUD at each round's decision point, restarts of
the monitor), and builds ``panel.Panel`` with today's code and today's comp data:

* once before the game's first write (live publishes from the moment the client log shows the game), and
* once per write, in order, with what ``LiveMonitor.republish`` hands ``Panel.build`` at the first publish after
  that write. That publish is the round's one judgement of the target (``panel.hold_target`` judges when
  ``panel.round_clock`` changes: at every write, the ones whose stage the HUD did not give included). Live also
  publishes about once a second between writes; those builds never change the target, only what a purchase moves
  (scores, the alternatives), and are not replayed.

A write made while no monitor ran (``late`` in the record: live was started during the game, or closed for a
round) was first shown by the monitor started after it, on a new panel, with everything the log held by then:
that is the build listed for it, at the timeline's ``session_start`` (``replay``).

``INPUTS`` says, for every field of ``panel.PanelInput``, where the replay takes it from: rebuilt from the
recording with the code live uses, absent from the recording and stood in for, or today's data. A test keeps
that table in step with ``PanelInput``; others play synthetic games through the real ``LiveMonitor`` and require
the replay of its record to show the same target, lead and line about the target after every write
(tests/test_replaygame.py).

What the command prints per game (``measure``): the target comps in order and how often the target changed, how
many of the target's units at 3-2 / 4-1 / 4-5 stood on the final board, the score gap between the first and the
second comp, and what the screen said (``voice_measure``). Next to it, labelled: the same game counted
only at the writes that carry a stage (``stage_only``: how the 2026-11-27 review first counted; not what live
does), the target the timeline says live showed at each decision point (``live_shown``, games recorded since the
decision points log it), and whether purchases logged right after a write, in the time live takes to see one
(``look_delay``), would have changed a target had live counted them for that write (``edge_events``).

And what the screen said and what it was judged from (``voice_measure``): the changes of the target by what they
left, whether the comp that took over had led for more than one round, what the one line about the target said, the
comps a page named with a control besides the target and its alternatives, the units counted as maybe in hand without
being on the board, and where each write's round came from.

What a recording does not hold limits the replay (``INPUTS``): above all the comp data of the day (the bundles
are synced again every few hours and the scores move with them, so numbers are comparable only between runs on
the same bundles: every output names them) and the screen reads (the item bench).

Nothing here writes a file or opens a connection; the same recording, code and data give the same output.
"""

from __future__ import annotations

import json
import statistics
import time
import unicodedata
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Sequence

from .config import LOGS_DIR

GAMES_DIR = LOGS_DIR / "games"  # games.GAMES_DIR
TIMELINE_DIR = LOGS_DIR / "timeline"  # review.TIMELINE_DIR
# The rounds whose target is compared with the final board: the three the 2026-11-27 review tabled (3-2: the
# second augment; 4-1: comps.ITEM_RAMP[0], where the rolling starts; 4-5: after the stage-4 carousel).
CHECKPOINTS = ("3-2", "4-1", "4-5")
BENCH_SLOTS = 9  # game rule: the bench holds nine units; more "maybe on the bench" units than that cannot all be there
STAGE_GROUPS = ("1-2", "3", "4+", "?")  # the stages a build's status line is counted under ("?": its round is not known)
PERF_EVERY_S = 300.0  # live.PERF_EVERY_S: a timeline "perf" record sums up the looks of this long before it
START = "开局"  # the label of the build before the first write and of the start-of-game write
NOT_REACHED, ROUND_UNKNOWN = "没打到", "回合未知"  # a checkpoint the game ended before / of which that cannot be told
INFERRED = "~"  # after a round the write did not carry (``label_rounds``)
WHY = {"beaten": "连续落后", "no_units": "没有共同棋子", "augment": "海克斯定死", None: ""}

# PanelInput field -> (source, what the replay hands the panel). Sources: "data" (the files on disk today, not
# the game's), "rebuilt" (from the recording, with live's code), "stand-in" (not in the recording).
INPUTS: dict[str, tuple[str, str]] = {
    "setdata": ("data", "今天磁盘上的赛季数据（data/sets）；录像里没有当时的版本"),
    "sheets": ("data", "今天的赛前笔记（data/sheets 里手写的，合并上 data/ext/academy 里导入的专家榜单，和面板读的一样）；"
                       "只影响海克斯评分和阵容卡，不影响目标"),
    "bundle": ("data", "今天的 MetaTFT 数据包（data/ext/metatft，或 --ext-dir 给的那份拷贝）；录像里没有当时那一份，"
                       "数据包每隔几小时重新同步，分数会跟着变"),
    "blitz": ("data", "今天的 Blitz 数据包（data/ext/blitz），同上"),
    "comp_guides": ("data", "今天的 MetaTFT 阵容攻略缓存，同上"),
    "blitz_raw": ("data", "今天的 Blitz 原始阵容（只给阵容卡用）"),
    "match": ("rebuilt", "那次写入的 8 个棋盘（snapshots.jsonl 原样）+ 账本里时间不晚于写入的事件重算的买入 / 升星"
                         "（live 最多晚一个循环间隔加一轮看屏和发布的时间看到写入，那一小段里的买入回放算到下一次构建；有这种买入时输出里会写明用的是几秒，并说算进去目标变不变）。"
                         "live 没开着时写下的那一次，按 live 之后启动的那一刻算"),
    "holdings": ("rebuilt", "同一份棋盘和账本经 MatchState.holdings 得出；当时日志读不到的局没有账本，只算场上的"),
    "hud": ("stand-in", "阶段 = 写入记下的阶段（写入时 HUD 不新鲜就没有，live 那一刻也没有）；等级 / 金币 / 血量 / 商店取时间线里"
                        "同一回合决策点记下的那次读数（比写入早一个备战阶段），没有决策点时只有阶段和写入里的血量"),
    "offer_hud": ("stand-in", "同 hud"),
    "plan": ("stand-in", "空（不置顶、不锁定）：回放看的是工具自己会建议什么；--plan 可以给"),
    "offer": ("stand-in", "没有（写入那一刻的三选一没有录；只影响海克斯评分）"),
    "scout_prev": ("rebuilt", "上一次写入时的对局内容，规则同 live._scout_previous"),
    "vision": ("stand-in", "全部没读到：装备栏、已选海克斯图标、军械库、对手标记的读屏结果都没有录。"
                           "装备只算场上棋子身上的（面板自己会写「装备栏没读到」），备战席上的成装和散件不计"),
    "screens": ("rebuilt", "账本里的选秀 / 军械库界面事件，按 config 的时间窗"),
    "picks": ("rebuilt", "augments.json 里时间不晚于写入的选择信号，经 AugmentPicks.pick 重放"),
    "collab_groups": ("stand-in", "没有：回放不读合奏名单（op.gg 合奏统计），合奏块空着"),
    "collab": ("stand-in", "没有：局内点选的合奏组（时间线的 collab_pick）回放还不读，阵容分数里没有合奏那一项"),
    "gold": ("rebuilt", "时间线里 live 记下的金币读数（每次变化、停读后的第一次、不变时每 5 秒一次，带商店刷新没有、经验条涨了多少）和账本里时间不晚于写入的事件，"
                        "经同一套规则确认买入、找出卖出；这之前录的局（含 2026-11-30 那一局）没有金币读数，买入不经确认、卖出看不到，和以前一样算"),
}
SOURCE_TEXT = {"data": "今天的数据", "rebuilt": "按录像重算", "stand-in": "录像里没有"}


# ------------------------------------------------------------------ the recording


@dataclass
class Recording:
    """What is on disk of one game."""

    game_id: str
    snaps: list[dict[str, Any]]  # every kept write, oldest first (the start-of-game write included)
    ledger: dict[str, Any] | None = None  # <id>.ledger.json with its events (None: the client log was not readable)
    augments: dict[str, Any] | None = None  # <id>.augments.json
    index: dict[str, Any] | None = None  # the game's record in index.jsonl (placement, final board)
    events: list[dict[str, Any]] = field(default_factory=list)  # timeline records inside the game (decision, session_start)
    perf: list[dict[str, Any]] = field(default_factory=list)  # the timeline's "perf" records that cover the game's writes
    notes: list[str] = field(default_factory=list)  # what is missing, for the reader
    # the HUD's gold records live kept of the game (handgold.GoldWatch; None: the timeline has none, recorded before)
    gold: list[dict[str, Any]] | None = None


def _read_jsonl(path: Path) -> tuple[list[dict[str, Any]], int]:
    """(the JSON objects of the file's lines, how many non-empty lines are not one); ([], 0) when it cannot be read."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return [], 0
    out, bad = [], 0
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if isinstance(row, dict):
            out.append(row)
        else:
            bad += 1
    return out, bad


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return _read_jsonl(path)[0]


def _read_json(path: Path) -> tuple[dict[str, Any] | None, bool]:
    """(the JSON object in the file, False); (None, False) when there is no such file; (None, True) when the file
    is there and is not one (cut short, damaged)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, False
    except (OSError, ValueError):
        return None, True
    return (data, False) if isinstance(data, dict) else (None, True)


# what ``clientlog.GameLog.ledger`` reads of an event of each kind (besides its time): an event without it cannot be counted
EVENT_NEEDS = {"purchase": ("unit",), "star_up": ("unit",), "encounter": ("unit",), "ui": ("screen",), "item_drop": ("item", "onto")}


def _usable_event(e: Any) -> bool:
    """A ledger event the replay can count: a time, a kind, and what that kind needs (``EVENT_NEEDS``)."""
    return (isinstance(e, dict) and isinstance(e.get("ts"), (int, float)) and not isinstance(e["ts"], bool) and isinstance(e.get("kind"), str)
            and bool(e["kind"]) and all(isinstance(e.get(k), str) and e[k] for k in EVENT_NEEDS.get(e["kind"], ())))


def recorded_games(games_dir: Path = GAMES_DIR) -> list[str]:
    """The ids of the games with kept writes (a ``<id>.snapshots.jsonl``), oldest first."""
    found = []
    for path in Path(games_dir).glob("*.snapshots.jsonl"):
        rows = _jsonl(path)
        if rows:
            found.append((min(r.get("mtime") or 0 for r in rows), path.name[: -len(".snapshots.jsonl")]))
    return [gid for _, gid in sorted(found)]


def load_recording(game_id: Any, games_dir: Path = GAMES_DIR, timeline_dir: Path | None = TIMELINE_DIR) -> Recording | None:
    """One game's files; None when it has no kept write."""
    from .games import latest_records

    gid, games_dir = str(game_id), Path(games_dir)
    snaps, bad_lines = _read_jsonl(games_dir / f"{gid}.snapshots.jsonl")
    snaps = sorted(snaps, key=lambda s: (s.get("write") or 0, s.get("mtime") or 0))
    if not snaps:
        return None
    (ledger, ledger_bad), (augments, augments_bad) = _read_json(games_dir / f"{gid}.ledger.json"), _read_json(games_dir / f"{gid}.augments.json")
    rec = Recording(game_id=gid, snaps=snaps, ledger=ledger, augments=augments)
    try:
        rows = latest_records((games_dir / "index.jsonl").read_text(encoding="utf-8").splitlines())
    except (OSError, ValueError):
        rows = []
    rec.index = next((r for r in rows if str(r.get("game_id")) == gid), None)
    if bad_lines:
        rec.notes.append(f"snapshots.jsonl 里有 {bad_lines} 行读不了，已跳过：少了这几次写入，之后的目标可能和 live 不同")
    if ledger_bad:
        rec.notes.append("账本读不了（ledger.json 不是完整的 JSON，可能被截断）：按没有账本算，只按场上棋子算持有")
    elif rec.ledger is None:
        rec.notes.append("没有账本（ledger.json）：只按场上棋子算持有")
    else:  # an event the ledger cannot count (no unit, no time) is left out, and said
        events = rec.ledger.get("events") if isinstance(rec.ledger.get("events"), list) else []
        usable = [e for e in events if _usable_event(e)]
        rec.ledger = {**rec.ledger, "events": usable}
        if len(usable) != len(events):
            rec.notes.append(f"账本里有 {len(events) - len(usable)} 条事件缺字段（时间、种类或棋子名），已跳过：买入和升星可能少算")
    if augments_bad:
        rec.notes.append("海克斯记录读不了（augments.json 不是完整的 JSON）：按一个都没选算")
    if rec.index is None:
        rec.notes.append("index.jsonl 里没有这一局：名次未知，终局棋盘取最后一次有棋盘的写入")
    first, last = snaps[0].get("mtime") or 0.0, snaps[-1].get("mtime") or 0.0
    lo = float((rec.ledger or {}).get("started_at") or first)
    # a monitor started after the last write but before the game ended showed that write: its start counts too
    end = max([last] + [float(x["ended_at"]) for x in (rec.ledger, rec.index) if x and isinstance(x.get("ended_at"), (int, float))])
    if timeline_dir is not None:
        from .review import load_events

        timeline = load_events(Path(timeline_dir))
        rec.events = [e for e in timeline
                      if (e.get("type") == "decision" and min(lo, first) <= e["ts"] <= last)
                      or (e.get("type") == "session_start" and min(lo, first) <= e["ts"] <= end)]
        rec.perf = [e for e in timeline if e.get("type") == "perf" and first < e["ts"] <= last + PERF_EVERY_S]
        from .handgold import records_from

        rec.gold = records_from(timeline, min(lo, first), end)
    if not any(e.get("type") == "decision" for e in rec.events):
        rec.notes.append("时间线里没有这一局的决策点：HUD 只有写入记下的阶段，等级和金币没有")
    return rec


# ------------------------------------------------------------------ the data live would have loaded


@dataclass
class Data:
    """The static and comp data of a replay: what ``LiveMonitor`` loads when it starts."""

    cfg: dict[str, Any]
    setdata: Any
    sheets: Any = None
    bundle: dict[str, Any] | None = None
    blitz: dict[str, Any] | None = None
    guides: dict[str, Any] | None = None
    blitz_raw: dict[str, Any] | None = None
    alias: dict[str, str] = field(default_factory=dict)
    ext_dir: str | None = None  # where the bundles were read from when not data/ext (``load_data``)
    # read the item bench from the frames live saved at the decision points (``--bench``; ``bench_read``)
    bench: bool = False
    _cands: list[dict[str, Any]] | None = field(default=None, repr=False)
    _benches: dict[str, Any] = field(default_factory=dict, repr=False)
    _item_tm: Any = field(default=None, repr=False)

    def bench_read(self, frame: Any) -> dict[str, Any] | None:
        """``vision.read_item_bench`` on a frame live saved (a decision point's ``frame``) with today's icons, as live
        read the bench then; None when the file is gone, the icons are not synced or the bench is not on it. Each
        frame is read once."""
        if not frame:
            return None
        key = str(frame)
        if key not in self._benches:
            import cv2
            import numpy as np

            from . import vision

            if self._item_tm is None:
                self._item_tm = vision.prepare_item_icons({**vision.load_icons("items"), **vision.load_icons("armory_items")})
            try:
                img = cv2.imdecode(np.fromfile(key, dtype=np.uint8), cv2.IMREAD_COLOR)
            except (OSError, ValueError):
                img = None
            res = vision.read_item_bench(img, self._item_tm) if img is not None and self._item_tm else None
            self._benches[key] = res if res is not None and res.get("value") is not None else None
        return self._benches[key]

    def candidates(self) -> list[dict[str, Any]]:
        """The comps the panel scores on this data (``Panel.candidates``; [] when it cannot make them)."""
        if self._cands is None:
            from .panel import Panel

            try:
                self._cands = list(Panel().candidates(self.setdata, self.bundle, self.blitz, self.guides)[0])
            except Exception:  # bad comp data: every build says so itself
                self._cands = []
        return self._cands


def load_data(cfg: dict[str, Any], setdata: Any, ext_dir: Path | None = None) -> Data:
    """The files on disk, as live reads them (no network): the bundles of the last sync, linked. ``ext_dir``: a
    kept copy of data/ext (its ``metatft`` and ``blitz`` folders) to read the comp data from instead: the sync
    rewrites data/ext every few hours, a copy keeps a replay's numbers reproducible."""
    from .augments import load_comp_guides
    from .blitz import link_metatft, load_blitz
    from .compcard import load_blitz_raw
    from .extstats import load_bundle, queue_for
    from . import tanks
    from .sheets import load_sheets
    from .stats import unit_alias_map

    set_key = setdata.set_key
    meta_dir, blitz_dir = (Path(ext_dir) / "metatft", Path(ext_dir) / "blitz") if ext_dir is not None else (None, None)
    bundle, blitz = load_bundle(set_key, meta_dir), load_blitz(set_key, blitz_dir)
    if blitz is not None:
        link_metatft(blitz["comps"], (bundle or {}).get("comps"))
    tanks.apply(bundle, blitz, setdata)  # main tanks built by their statistics, as live
    try:
        sheets = load_sheets(set_key)
    except Exception:  # the sheets only feed the augment scores and the comp card
        sheets = None
    return Data(cfg=cfg, setdata=setdata, sheets=sheets, bundle=bundle, blitz=blitz,
                guides=load_comp_guides(meta_dir, queue=queue_for(setdata.channel)) if bundle is not None else None,
                blitz_raw=load_blitz_raw(set_key, blitz_dir), alias=unit_alias_map(setdata), ext_dir=str(ext_dir) if ext_dir is not None else None)


def _clock(ts: Any) -> str | None:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts))) if isinstance(ts, (int, float)) and ts > 0 else None


def data_identity(data: Data) -> dict[str, Any]:
    """Which data and settings a replay ran on: the numbers are only comparable between runs that agree here."""
    from .config import DEFAULTS

    b, z, sd = data.bundle or {}, data.blitz or {}, data.setdata
    target = {**DEFAULTS["target"], **(data.cfg.get("target") or {})}
    return {
        "set": getattr(sd, "set_key", None), "channel": getattr(sd, "channel", None), "patch": getattr(sd, "patch", None),
        "metatft": {"fetched_at": b.get("fetched_at"), "fetched": _clock(b.get("fetched_at")), "comps": len(b.get("comps") or [])} if data.bundle else None,
        "blitz": {"fetched_at": z.get("fetched_at"), "fetched": _clock(z.get("fetched_at")), "comps": len(z.get("comps") or []),
                  "query": z.get("query")} if data.blitz else None,
        "switch_margin": float(target["switch_margin"]), "switch_rounds": int(target["switch_rounds"]),
        "ext_dir": data.ext_dir, "bench": data.bench,
    }


# ------------------------------------------------------------------ rounds


def _stage(text: Any) -> tuple[int, int] | None:
    from .econ import parse_stage

    return parse_stage(text) if text else None


def label_rounds(snaps: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The round of each write, for the tables only (the panel gets the recorded stage, never this):
    ``[{round, inferred}]``. A write carries the stage the HUD showed when the monitor saw it, or none (the HUD
    was not fresh). A run of writes without one between two stages gets the combat rounds between them
    (``econ.next_round``: no write at a carousel) when there are exactly as many; otherwise they stay unnamed.
    The start-of-game write is ``START``."""
    from .econ import next_round, stage_text
    from .review import blank_snapshot

    out = [{"round": (START if blank_snapshot(s) else s.get("stage") or None), "inferred": False} for s in snaps]
    n, i = len(out), 0
    while i < n:
        if out[i]["round"]:
            i += 1
            continue
        j = i
        while j < n and not out[j]["round"]:
            j += 1
        before = next((_stage(out[k]["round"]) for k in range(i - 1, -1, -1) if _stage(out[k]["round"])), None) or (1, 1)
        after = _stage(out[j]["round"]) if j < n else None
        if after is not None:
            between, r = [], next_round(before)
            while r < after and len(between) <= j - i:
                between.append(r)
                r = next_round(r)
            if len(between) == j - i:
                for k, r in enumerate(between):
                    out[i + k] = {"round": stage_text(r), "inferred": True}
        i = j
    return out


# ------------------------------------------------------------------ one build, as live makes it


def _ledger_at(rec: Recording, until: float, alias: dict[str, str]) -> tuple[dict[str, Any] | None, str | None]:
    """(``GameLog.ledger`` of the saved events up to ``until``, the log phase then); (None, None) without a ledger.
    The item sample's actor ids are not saved, so ``items_seen`` counts 1 per item here (only the perception
    block shows it)."""
    from .clientlog import GameLog

    if rec.ledger is None:
        return None, None
    game = GameLog(game_id=rec.ledger.get("game_id"), started_at=rec.ledger.get("started_at"))
    for e in rec.ledger.get("events") or []:
        if _usable_event(e) and e["ts"] <= until:  # ``load_recording`` left the others out and said so
            game.events.append(dict(e))
            if e["kind"] == "phase":
                game.phase = e.get("phase")
    return game.ledger(alias, events=False), game.phase


def _gold_at(rec: Recording, until: float) -> dict[str, Any] | None:
    """``PanelInput.gold`` as live handed it at ``until`` (``LiveMonitor._gold_input``): the gold records made by then
    and the ledger's events stamped by then; None without a ledger (live had no readable log)."""
    if rec.ledger is None:
        return None
    return {"records": [r for r in rec.gold or [] if r["at"] <= until],
            "events": [dict(e) for e in rec.ledger.get("events") or [] if _usable_event(e) and e["ts"] <= until], "now": until}


def ledger_rebuilds(rec: Recording, alias: dict[str, str]) -> bool | None:
    """The saved events give the saved ledger's units and totals again (None without a ledger)."""
    if rec.ledger is None:
        return None
    led, _ = _ledger_at(rec, float("inf"), alias)
    return led is not None and led["units"] == rec.ledger.get("units") and led["totals"] == rec.ledger.get("totals")


def _picks_at(rec: Recording, until: float, setdata: Any) -> list[dict[str, Any]]:
    """``AugmentPicks.view(game)["picks"]`` as it stood at ``until``: the saved signals up to then, through
    ``AugmentPicks.pick`` (its priority rule), nothing written."""
    from .augments import AugmentPicks, GamePicks

    class Memory(AugmentPicks):
        def save(self, game_id: Any) -> Path:  # the replay never writes
            return self.path(game_id)

    aug = rec.augments or {}
    store = Memory(out_dir=Path("."), now=lambda: until)
    store._games[rec.game_id] = GamePicks(
        game_id=rec.game_id, offers=[dict(o) for o in aug.get("offers") or [] if isinstance(o, dict) and (o.get("opened_at") or 0) <= until])
    signals = [s for p in aug.get("picks") or [] if isinstance(p, dict) for s in (p.get("signals") or [p])  # none kept: the pick itself
               if isinstance(s, dict) and s.get("augment_id") and (s.get("ts") or 0) <= until]
    for s in sorted(signals, key=lambda s: s.get("ts") or 0):
        store.pick(rec.game_id, s.get("stage"), s["augment_id"], str(s.get("source")), offer_id=s.get("offer_id"), slot=s.get("slot"), ts=s.get("ts"))
    return store.view(rec.game_id, setdata)["picks"]


def _hud_for(snap: dict[str, Any], health: Any, decisions: dict[str, dict[str, Any]]) -> tuple[Any, str | None]:
    """(the HudState the panel gets with this write, where it came from): None when the write carries no stage
    (the HUD was not fresh then, so live's publish had none either); the timeline's decision point of that stage
    ("decision"), else the stage and my health in the write ("write")."""
    from dataclasses import replace

    from .perceive import HudState

    stage = snap.get("stage")
    if not stage:
        return None, None
    hp = int(health) if isinstance(health, (int, float)) and not isinstance(health, bool) and health > 0 else None
    logged = (decisions.get(str(stage)) or {}).get("hud")
    if isinstance(logged, dict):
        names = {f.name for f in fields(HudState)}
        hud = HudState(**{k: v for k, v in logged.items() if k in names and v is not None})
        return replace(hud, stage=str(stage), hp=hud.hp if hud.hp is not None else hp), "decision"
    return HudState(stage=str(stage), hp=hp), "write"


def _screens_at(rec: Recording, until: float, cfg: dict[str, Any]) -> dict[str, bool]:
    """``LiveMonitor._screens`` at ``until`` from the ledger's screen events."""
    vision = cfg.get("vision") or {}
    windows = {"carousel": float(vision.get("carousel_window_s", 45.0)), "armory": float(vision.get("armory_window_s", 30.0))}
    last: dict[str, float] = {}
    for e in (rec.ledger or {}).get("events") or []:
        if isinstance(e, dict) and e.get("kind") == "ui" and e.get("screen") in windows and isinstance(e.get("ts"), (int, float)) and e["ts"] <= until:
            last[e["screen"]] = e["ts"]
    return {k: (k in last and 0 <= until - last[k] <= w) for k, w in windows.items()}


def _name_key(name: Any) -> str:
    """A comp name for comparing (``panel._same_name``: two sources' copies of one comp are one comp)."""
    return "".join(str(name or "").split())


def _judged(panel: Any, key: Any, margin: float) -> dict[str, Any] | None:
    """What the panel judged this build with, for the measures, from what it keeps of a build (``Panel.last``: every
    comp's score and my holdings; ``Panel.hold``): ``{clock, pool (comps in play), carry (the target's main carry),
    ahead (the comps in play a margin above the target: the ones the hold counts a round for), maybe (the target's
    units counted without being on my board), reach / late (the target's own item term: do my items count for it),
    off_board (every unit counted as maybe in hand without being on my board), trailed (consecutive judged rounds
    the target has trailed, whoever led), led (the most consecutive judged rounds one comp has been a margin above
    the target: ``TargetHold.ahead``; a hold without those counts gives ``trailed``)}``. None for a panel that keeps
    nothing (a stand-in)."""
    last = getattr(panel, "last", None)
    if not isinstance(last, dict) or not last.get("scored"):
        return None
    from .comps import main_carry
    from .panel import _same_name, _values, in_play

    scored, held, clock = last["scored"], last.get("held"), last.get("clock")
    vals, order = _values(scored, last.get("board_star") or {}, margin)
    play = in_play(order)
    hold = getattr(panel, "hold", None)
    out: dict[str, Any] = {"clock": list(clock) if isinstance(clock, tuple) else clock, "pool": len(play), "carry": None, "ahead": [],
                           "maybe": None, "reach": None, "late": None,
                           "off_board": len(held.off_board()) if held is not None else None,
                           # which they are, and those of them the gold may have shown sold (handgold: unsure)
                           "off_board_ids": held.off_board() if held is not None else None,
                           "unsure": sorted(getattr(held, "unsure", None) or ()) if held is not None else None,
                           "trailed": len(hold.beaten) if hold is not None and getattr(hold, "key", None) == key else 0}
    counts = getattr(hold, "ahead", None) if hold is not None and getattr(hold, "key", None) == key else {}
    out["led"] = max(counts.values(), default=0) if isinstance(counts, dict) else out["trailed"]
    mine = next((x for x in scored if x["comp"]["key"] == key), None)
    if mine is not None:
        name, bd = _same_name(mine["comp"].get("name")), mine.get("breakdown") or {}
        out["carry"] = main_carry(mine["comp"])
        out["ahead"] = [x["comp"]["key"] for x in play if x["comp"]["key"] != key and _same_name(x["comp"].get("name")) != name
                        and round(vals[x["comp"]["key"]] - vals[key], 3) >= margin]
        out["maybe"] = sum(1 for o in (bd.get("coverage") or {}).get("owned") or [] if o.get("where") != "board")
        out["reach"], out["late"] = (bd.get("items") or {}).get("reach"), (bd.get("items") or {}).get("late")
    return out


def _most_made(wants: Sequence[tuple[Any, ...]], bench: Sequence[str]) -> int:
    """The most of ``wants`` (``(unit, item, main, a, b, components on that unit)``) the held components make at once,
    each copy used once: both halves from the item bench, or one on that unit and the other from the bench (two on two
    units never meet: game rule). Exhaustive (a build has a handful of wants)."""
    from collections import Counter

    def go(k: int, free: Counter, used_on: frozenset) -> int:
        if k == len(wants):
            return 0
        unit, _item, _main, a, b, on_it = wants[k]
        best = go(k + 1, free, used_on)
        if free[a] >= 1 and free[b] >= (2 if a == b else 1):
            left = free.copy()
            left[a] -= 1
            left[b] -= 1
            best = max(best, 1 + go(k + 1, left, used_on))
        for x, y in ((a, b), (b, a)):
            if x in on_it and (unit, x) not in used_on and free[y] >= 1:
                left = free.copy()
                left[y] -= 1
                best = max(best, 1 + go(k + 1, left, used_on | {(unit, x)}))
        return best

    return go(0, Counter(bench), frozenset())


def _craft_read(blocks: dict[str, Any]) -> dict[str, Any] | None:
    """What one build said about the components in hand (``items.craft["components"]``, ``items.component_plan``),
    against what they allow, counted here on their own: ``makeable``: the most of the target holders' build items still
    missing (``wants``) the held components make at once (``_most_made``; ``main_makeable``: of the main carry's);
    ``named``: the wants the plan builds now for their unit; ``named_old``: the makeable build items the bench pairing the
    page showed before (``items.combine["plan"]``, the 做 lines) names, for any unit. None without a component in hand."""
    items = blocks.get("items") if isinstance(blocks.get("items"), dict) else {}
    plan = (items.get("craft") or {}).get("components") if isinstance(items.get("craft"), dict) else None
    if not isinstance(plan, dict) or not plan.get("available"):
        return None
    held = [c for c in plan.get("held") or [] if isinstance(c, dict)]
    bench = [c["id"] for c in held if c.get("where") == "bench"]
    parts = plan.get("parts") or {}
    wants = []  # (unit, item, main, a, b, the components on that unit)
    for h in plan.get("holders") or []:
        on_it = tuple(c["id"] for c in held if c.get("where") != "bench" and c.get("on") == h.get("unit"))
        for want in h.get("wants") or []:
            a, b = (list(parts.get(want) or []) + [None, None])[:2]
            if a is not None and b is not None:
                wants.append((h.get("unit"), want, bool(h.get("main")), a, b, on_it))
    built = {(r.get("unit"), r.get("item")) for r in plan.get("build") or [] if isinstance(r, dict)}
    old = {p.get("item") for p in ((items.get("combine") or {}).get("plan") or {}).get("pairs") or [] if isinstance(p, dict)}
    main = [w for w in wants if w[2]]
    # utility items (``items.UTILITY_GROUPS``) the advice makes: one of a group already in hand (a completed copy, or a row
    # before it) is a duplicate; one for the main carry is a utility item on the main carry (not a 护甲击碎 one:
    # ``items.UTILITY_ON_MAIN``, a physical main carry's 最后的轻语, 2026-12-07); any item for a fielded unit outside the
    # target comp's board goes to a filler unit (挂件)
    from .items import UTILITY_ON_MAIN, utility_group

    rows = ([r for r in plan.get("build") or [] if isinstance(r, dict)] + [r for r in plan.get("use") or [] if isinstance(r, dict)]
            + [r for r in plan.get("keep") or [] if isinstance(r, dict) and r.get("item")]
            + [r["instead"] for r in plan.get("keep") or [] if isinstance(r, dict) and isinstance(r.get("instead"), dict)])
    seen = {utility_group(c.get("id")) for c in plan.get("completed") or [] if isinstance(c, dict)} - {None}
    dupe = main_utility = 0
    for r in rows:
        g = utility_group(r.get("item"))
        if g is None:
            continue
        dupe += g in seen
        seen.add(g)
        main_utility += bool(plan.get("carry")) and r.get("unit") == plan.get("carry") and g not in UTILITY_ON_MAIN
    units = set(((plan.get("target") or {}).get("units")) or []) if isinstance(plan.get("target"), dict) else None
    craft = items.get("craft") if isinstance(items.get("craft"), dict) else {}
    holders = ([_get_unit(r) for r in rows] + [_get_unit((b.get("now") or {}).get("holder")) for b in craft.get("bases") or [] if isinstance(b, dict)]
               + [_get_unit(e.get("holder")) for e in craft.get("emblems") or [] if isinstance(e, dict)])
    off_comp = sum(1 for uid in holders if uid and units is not None and uid not in units)
    return {"held": len(held), "bench": len(bench), "makeable": _most_made(wants, bench), "main_makeable": _most_made(main, bench),
            "named": sum(1 for w in wants if (w[0], w[1]) in built), "main_named": sum(1 for w in main if (w[0], w[1]) in built),
            "named_old": len({w[1] for w in wants if w[1] in old and _most_made([w], bench)}),
            "build": len(plan.get("build") or []), "keep": len(plan.get("keep") or []), "use": len(plan.get("use") or []),
            "spare": sum(1 for s in plan.get("spare") or [] if isinstance(s, dict) and not s.get("on_unit")),
            "stuck": sum(1 for s in plan.get("spare") or [] if isinstance(s, dict) and s.get("on_unit")),
            "dupe": dupe, "main_utility": main_utility, "off_comp": off_comp}


def _get_unit(r: Any) -> str | None:
    """The unit a plan row, an ``instead`` or an emblem holder gives its item to (``unit``), None for none."""
    return r.get("unit") if isinstance(r, dict) and isinstance(r.get("unit"), str) else None


def _read_build(blocks: dict[str, Any], board: list[dict[str, Any]], errors: list[str], panel: Any = None) -> dict[str, Any]:
    """What the measures need of one ``Panel.build`` result, taken from the blocks the page gets and, for what the
    page does not get (the other comps' scores), from what ``panel`` keeps of the build (``_judged``)."""
    from .view import named_comps

    blocks.pop("_ms", None)
    t = blocks.get("target") if isinstance(blocks.get("target"), dict) and blocks["target"].get("found") else None
    comps = blocks.get("comps") if isinstance(blocks.get("comps"), dict) else {}
    ranked = [r for r in comps.get("ranked") or [] if isinstance(r, dict)]
    view = blocks.get("view") if isinstance(blocks.get("view"), dict) else {}
    said = {e.split(":", 1)[0] for e in errors}  # Panel.build reports what it guards through on_error: each failure once
    for name, block in blocks.items():
        if isinstance(block, dict) and block.get("error") and name not in said:
            errors.append(f"{name}: {block['error']}")
    if "view" not in said:
        errors.extend(f"view: {e}" for e in view.get("errors") or [])
    target = None
    if t is not None:
        lead = t.get("lead") if isinstance(t.get("lead"), dict) else {}
        ch = lead.get("challenger") if isinstance(lead.get("challenger"), dict) else {}
        units = list(t.get("units") or [])
        # the target's units I hold, on the board or bought this game (the pool block lists the target's units)
        pool = blocks.get("pool") if isinstance(blocks.get("pool"), dict) else {}
        mine = [u for u in pool.get("units") or [] if isinstance(u, dict)] if (pool.get("target") or {}).get("key") == t.get("key") else None
        target = {"key": t.get("key"), "family": t.get("family"), "name": t.get("name"), "units": units, "pinned": bool(t.get("pinned")),
                  "on_board": len({u.get("id") for u in board} & set(units)), "score": t.get("score"),
                  "held": None if mine is None else sum(1 for u in mine if ((u.get("held") or {}).get("hi") or 0) > 0),
                  "lead": lead.get("state"), "lead_gap": lead.get("gap"), "why": lead.get("why"), "previous": lead.get("previous"),
                  "challenger": ch.get("name"), "challenger_rounds": ch.get("rounds"), "commit": t.get("commit"),
                  # its own item term: do my items count for it (False from 4-1 out of their reach)
                  "reach": (t.get("gear") or {}).get("reach") if isinstance(t.get("gear"), dict) else None,
                  "alts": [a.get("key") for a in t.get("alternatives") or [] if isinstance(a, dict)],
                  "items_better": sum(1 for a in t.get("alternatives") or [] if isinstance(a, dict) and a.get("items_better"))}
    status = view.get("status") if isinstance(view.get("status"), dict) else None
    try:
        named = named_comps(view, blocks)
    except Exception as exc:  # a view the page could not draw either: said with the build's other errors
        named = []
        errors.append(f"named_comps: {type(exc).__name__}: {exc}"[:200])
    # the first and the second of every scored comp: the second is the best variant of the first's family
    # (rank_comps lists them under it) or the next comp listed, whichever scores higher
    first = ranked[0].get("score") if ranked else None
    listed = ranked[1].get("score") if len(ranked) > 1 else None
    seconds = [s for s in [listed] + [v.get("score") for v in (ranked[0].get("variants") or [] if ranked else [])] if isinstance(s, (int, float))]
    return {
        "target": target,
        "top": [{"key": r.get("key"), "name": r.get("name"), "score": r.get("score")} for r in ranked[:2]],
        "gap12": round(first - max(seconds), 3) if isinstance(first, (int, float)) and seconds else None,
        "gap12_listed": round(first - listed, 3) if isinstance(first, (int, float)) and isinstance(listed, (int, float)) else None,
        # the one line about the target: view.status; a page of before it had view.lead (a line only when a rival is ahead)
        "status": {"state": status.get("state"), "standing": status.get("standing"), "said": bool(status.get("text"))} if status is not None
        else {"state": None, "standing": None, "said": bool(view.get("lead"))},
        "named": named,
        "judged": _judged(panel, target.get("key"), float(getattr(panel, "switch_margin", 0.0) or 0.0)) if target is not None else None,
        "craft": _craft_read(blocks),
        "errors": errors,
    }


def replay(rec: Recording, data: Data, plan: Sequence[str] = (), stage_only: bool = False,
           panel_factory: Callable[[], Any] | None = None, ledger_slack: float = 0.0,
           extra_picks: Sequence[tuple[str, str]] = ()) -> list[dict[str, Any]]:
    """The builds of one game, in live's order: ``[{kind ("start" | "write"), write, stage (as recorded), round,
    inferred, mtime, late, seen_at, health, out, board, hud, picks, target, top, gap12, gap12_listed, status, named,
    judged, errors}]`` (``_read_build``). ``seen_at``: when live first showed the build
    (the write's time; None before the first write).

    ``stage_only``: no build before the first write nor at writes without a stage (the secondary way of
    counting). ``panel_factory``: what makes the panel (``panel.Panel`` with the config's target settings). A
    monitor restarted during the game (a timeline ``session_start`` between two writes) starts a new panel
    there, as live did: its first publish, of the write already on disk, is built but not listed. A ``late``
    write (made while no monitor ran) is listed as the monitor started after it showed it: a new panel at the
    first ``session_start`` between it and the next write, with the log up to then (``seen_at`` is that start;
    live's first look came a warm-up later and its HUD then is not recorded: none is handed over). Without such
    a start in the timeline it is built at its own time on the panel before it, which live never showed
    (``seen_at`` == ``mtime``; ``late_notes`` says so). ``plan``: pinned comp ids / "lock:<key>" (empty: the
    suggestion). ``ledger_slack``: log events up to this many seconds after a build's ``seen_at`` count for it
    (live sees a write up to ``look_delay`` late; 0: none do). ``extra_picks``: (augment id, round) the player is taken to
    have picked as well, from the first build of that round on ("what if": ``--pick``; the units and items the card hands
    over count as the panel counts them, ``comps.hand_context``; the boards stay the recorded ones)."""
    from .match import MatchState
    from .panel import Panel, PanelInput, player_out
    from .recommend import PurchaseTracker
    from .review import blank_snapshot

    make = panel_factory or (lambda: Panel(target_cfg=data.cfg.get("target")))
    panel = make()
    gid: Any = rec.snaps[0].get("game_id", rec.game_id)
    costs = {c.id: c.cost or 1 for c in data.setdata.shop_champions()}
    decisions = {str(e.get("stage")): e for e in rec.events if e.get("type") == "decision" and e.get("stage")}
    restarts = sorted(e["ts"] for e in rec.events if e.get("type") == "session_start")
    labels = label_rounds(rec.snaps)
    scout_prev = scout_cur = None
    scout_write: Any = None
    builds: list[dict[str, Any]] = []
    # the frames live saved at its decision points (``Data.bench``): the item bench a build's page had is the one of
    # the planning phase after its write, before the next one (live joins the write's boards with the bench it reads now)
    looks = sorted((float(e["ts"]), str(e["frame"])) for e in rec.events
                   if e.get("type") == "decision" and e.get("frame") and isinstance(e.get("ts"), (int, float)))

    def build(snap: dict[str, Any] | None, index: int, seen_at: float, listed: bool = True) -> None:
        nonlocal scout_prev, scout_cur, scout_write
        until = seen_at + (ledger_slack if listed and snap is not None else 0.0)
        ledger, phase = _ledger_at(rec, until, data.alias)
        writes = [{k: s.get(k) for k in ("write", "length_s", "stage", "mtime")} | {"late": bool(s.get("late"))} for s in rec.snaps[: index + 1]]
        state = MatchState(game_id=gid, in_game=True, log_available=rec.ledger is not None,
                           phase=snap.get("log_phase") if snap is not None else phase,
                           snapshot=None if snap is None or blank_snapshot(snap) else snap, ledger=ledger, writes=writes)
        match = state.content() or {}
        write = (match.get("last_write") or {}).get("write")
        if write != scout_write:  # LiveMonitor._scout_previous
            scout_prev, scout_cur, scout_write = scout_cur, match, write
        if snap is not None and stage_only and not snap.get("stage"):
            return
        me = match.get("me") or {}
        board = list(me.get("board") or [])
        hud, hud_source = _hud_for(snap, me.get("health"), decisions) if snap is not None else (None, None)
        picks = _picks_at(rec, until, data.setdata)
        label = labels[index] if snap is not None else {"round": START, "inferred": False}
        now = _stage(label["round"])
        for aid, at in extra_picks:
            if now is not None and _stage(at) is not None and now >= _stage(at) and all(p.get("id") != aid for p in picks):
                picks = picks + [{"id": aid, "extra": True}]
        errors: list[str] = []
        bench = None
        if data.bench and snap is not None:
            until_next = float(rec.snaps[index + 1].get("mtime") or 0.0) if index + 1 < len(rec.snaps) else float("inf")
            bench = data.bench_read(next((f for ts, f in looks if seen_at < ts < until_next), None))
        inp = PanelInput(
            setdata=data.setdata, sheets=data.sheets, bundle=data.bundle, blitz=data.blitz, match=match,
            holdings=state.holdings(PurchaseTracker(costs)), hud=hud, offer_hud=hud, plan=list(plan), offer=None,
            scout_prev=scout_prev if scout_prev and str(scout_prev.get("game_id")) == str(match.get("game_id")) else None,
            vision={"marks": None, "bench": bench, "augments": None, "armory": None},
            screens=_screens_at(rec, until, data.cfg), picks=picks, comp_guides=data.guides, blitz_raw=data.blitz_raw,
            gold=_gold_at(rec, until))
        blocks = panel.build(inp, on_error=lambda where, exc: errors.append(f"{where}: {type(exc).__name__}: {exc}"[:200]))
        if not listed:
            return
        builds.append({
            "kind": "write" if snap is not None else "start", "write": snap.get("write") if snap is not None else None,
            "stage": snap.get("stage") if snap is not None else None, "round": label["round"], "inferred": label["inferred"],
            "mtime": snap.get("mtime") if snap is not None else None,
            "late": bool(snap.get("late")) if snap is not None else False, "seen_at": seen_at if snap is not None else None,
            "health": me.get("health"), "out": player_out(match),
            "board": [{"id": u.get("id"), "star": u.get("star")} for u in board],
            "hud": {"stage": getattr(hud, "stage", None), "level": getattr(hud, "level", None), "gold": getattr(hud, "gold", None),
                    "hp": getattr(hud, "hp", None), "source": hud_source},
            "picks": [p.get("id") for p in picks],
            "bench_read": bench is not None,
            # where the write's round came from: the HUD's stage when the monitor saw it, else the log's count of fights
            "round_source": ((match.get("last_write") or {}).get("round_source") or ("hud" if snap.get("stage") else None)) if snap is not None else None,
            **_read_build(blocks, board, errors, panel),
        })

    first = rec.snaps[0]
    if not stage_only and not first.get("late"):  # the monitor ran before the first write: it published without one
        build(None, -1, (first.get("mtime") or 0.0) - 0.001)
    previous = None
    for i, snap in enumerate(rec.snaps):
        mtime = float(snap.get("mtime") or 0.0)
        if snap.get("late"):  # nobody looked when it was written: the monitor started after it showed it first
            before = float(rec.snaps[i + 1].get("mtime") or 0.0) if i + 1 < len(rec.snaps) else float("inf")
            started = next((ts for ts in restarts if mtime < ts < before), None)
            if started is not None:
                panel, scout_prev, scout_cur, scout_write = make(), None, None, None
                build(snap, i, started)
                previous = started
                continue
        again = [ts for ts in restarts if previous is not None and previous < ts <= mtime]
        if again:  # a restarted monitor starts afresh, from the write on disk
            panel, scout_prev, scout_cur, scout_write = make(), None, None, None
            build(rec.snaps[i - 1], i - 1, again[-1], listed=False)
        build(snap, i, mtime)
        previous = mtime
    return builds


# ------------------------------------------------------------------ the measures


def _round_order(builds: Sequence[dict[str, Any]]) -> list[tuple[int, int]]:
    """Per build the round it belongs to as (stage, round): its label, else the last labelled one before it."""
    out, last = [], (1, 1)
    for b in builds:
        last = _stage(b.get("round")) or last
        out.append(last)
    return out


def _known_round(b: dict[str, Any]) -> tuple[int, int] | None:
    """The round a build is known to be of: the start of the game, the stage its write carried or the one inferred
    for it (``label_rounds``); None for a write whose stage was not read and could not be inferred."""
    if b.get("kind") == "start" or b.get("round") == START:
        return (1, 1)
    return _stage(b.get("round"))


def _from_round(builds: Sequence[dict[str, Any]], at: tuple[int, int]) -> list[bool | None]:
    """Per build whether it is of round ``at`` or a later one: True once a build at or before it is known to be,
    False while a build at or after it is known to be earlier, None when neither is known (the writes come in
    order; a game whose writes carry no stage has no known round after its start)."""
    known = [_known_round(b) for b in builds]
    out: list[bool | None] = []
    for i in range(len(builds)):
        before = next((k for k in reversed(known[: i + 1]) if k is not None), None)
        after = next((k for k in known[i:] if k is not None), None)
        out.append(True if before is not None and before >= at else False if after is not None and after < at else None)
    return out


def _reached(row: dict[str, Any] | None) -> bool:
    """A checkpoint of ``measure`` the game is known to have reached (it has a target and its units)."""
    return row is not None and not row.get("unknown")


def _key(b: dict[str, Any]) -> Any:
    """The target's comp: its family (``comps.same_comps``; a variant of one comp is not a switch), else its key."""
    t = b.get("target") or {}
    return t.get("family") or t.get("key")


def _label(b: dict[str, Any]) -> str:
    if b.get("round"):
        return f"{b['round']}{INFERRED if b.get('inferred') else ''}"
    return f"第{b.get('write')}次写入"


def final_board(rec: Recording) -> list[str]:
    """My final board's unit ids: the index record's, else my board in the last write that has one."""
    board = (rec.index or {}).get("final_board") or []
    if not board:
        for snap in reversed(rec.snaps):
            me = next((p for p in snap.get("players") or [] if isinstance(p, dict) and p.get("me")), None)
            if me and me.get("units"):
                board = me["units"]
                break
    return list(dict.fromkeys(u["id"] for u in board if isinstance(u, dict) and u.get("id")))


def _stage_group(b: dict[str, Any]) -> str:
    at = _known_round(b)
    return STAGE_GROUPS[3] if at is None else STAGE_GROUPS[0] if at[0] <= 2 else STAGE_GROUPS[1] if at[0] == 3 else STAGE_GROUPS[2]


def _state_label(b: dict[str, Any]) -> str:
    """What the page's one line about the target said at a build: view.status's state, else (a page of before it)
    whether it said anything."""
    s = b.get("status") or {}
    return str(s["state"]) if s.get("state") else ("说了" if s.get("said") else "没说")


def voice_measure(builds: Sequence[dict[str, Any]], margin: float, rounds: int, late: Sequence[bool | None]) -> dict[str, Any]:
    """What the screen said and what it was judged from, counted over one game's builds (sums and lists only, so
    ``merge_voice`` adds games up). The builds that advise (my board on it, still in the game) unless said:

    * ``kinds`` / ``kinds_late`` (from ``CHECKPOINTS[1]`` on): every change of the target by what it left: opening (the
      pick made before I had a board), open (a target the board had nothing sunk in, ``target.commit`` of the build
      before), variant (the same main carry), direction (another carry);
    * ``heir``: the changes made because the target trailed (``beaten``), and those of them whose new target was not a
      margin above the old one at the judged round before (``unproven``: it led for one round only; ``unknown``: no
      such round to look at);
    * ``waiting``: builds whose target one comp had been a margin above in ``rounds`` judged rounds or more in a row,
      still the target, counted here from each judged round's scores (``judged.ahead``, a round's first build) and not
      from the hold's own counts (``judged.led``: below ``rounds`` by construction, a hold that stopped taking over
      would not show there); ``trailed_only``: builds whose target had trailed ``rounds`` judged rounds or more,
      whoever led, still the target, with no comp above it in all of them;
    * ``states``: the one line about the target per stage group (``STAGE_GROUPS``); ``near``: builds with the target and
      its first rival closer than ``margin``, and those where the page said nothing of it (``silent``); ``changed``:
      builds at which the target changed, and those where the line did not say so (``unsaid``);
    * ``named``: builds where a comp with a control was neither the target nor an alternative (``outside_builds``),
      the rows per block (``rows``), and per build the comps a control locks (``lockable_each``);
    * ``holdings``: per build the units counted as maybe in hand without being on my board (``off_board_each``; ``over_bench``:
      builds with more than ``BENCH_SLOTS``), and builds where the target has no fewer such units than units on the
      board (``maybe_ge_board``);
    * ``late`` (builds from ``CHECKPOINTS[1]`` on): the target with fewer than ``comps.CLASSIFY_MIN_SHARED`` units on my
      board (``under3``), and the target my items do not count for, by its own item term (``out_of_reach``);
    * ``round_source``: where each write's round came from (every write: hud | log | none);
    * ``items_better``: builds with an alternative tagged as suiting my items better."""
    from .comps import CLASSIFY_MIN_SHARED

    kinds = {k: 0 for k in ("opening", "open", "variant", "direction")}
    out: dict[str, Any] = {
        "playing": 0, "kinds": dict(kinds), "kinds_late": dict(kinds), "heir": {"beaten": 0, "unproven": 0, "unknown": 0}, "waiting": 0, "trailed_only": 0,
        "states": {g: {} for g in STAGE_GROUPS}, "near": {"n": 0, "silent": 0}, "changed": {"n": 0, "unsaid": 0},
        "named": {"outside_builds": 0, "rows": {}, "lockable_each": []},
        "holdings": {"off_board_each": [], "over_bench": 0, "maybe_ge_board": 0},
        "late": {"n": 0, "under3": 0, "out_of_reach": 0}, "round_source": {"hud": 0, "log": 0, "none": 0}, "items_better": {"builds": 0}}
    judged_at: int | None = None  # the newest build that was a round's first (the one the hold judged) before this one
    streak: dict[str, int] = {}  # per comp, the judged rounds in a row it was a margin above the target (by the scores)
    streak_of: Any = None  # the target they count against
    for i, b in enumerate(builds):
        t, j = b.get("target") or {}, b.get("judged") or {}
        if b.get("kind") == "write":
            out["round_source"][b.get("round_source") or "none"] += 1
        first_of_round = i == 0 or j.get("clock") != (builds[i - 1].get("judged") or {}).get("clock")
        if first_of_round:
            if _key(b) != streak_of:  # a new target: the round it took over is its first judged round
                streak, streak_of = {}, _key(b)
            streak = {k: streak.get(k, 0) + 1 for k in j.get("ahead") or []}
        if i and _key(b) != _key(builds[i - 1]):
            prev = builds[i - 1]
            pt, pj = prev.get("target") or {}, prev.get("judged") or {}
            kind = ("opening" if not prev.get("board") else "open" if not (pt.get("commit") or {}).get("held", True)
                    else "variant" if j.get("carry") and j.get("carry") == pj.get("carry") else "direction")
            out["kinds"][kind] += 1
            if late[i]:
                out["kinds_late"][kind] += 1
            out["changed"]["n"] += 1
            out["changed"]["unsaid"] += (b.get("status") or {}).get("state") != "switched"
            if t.get("why") == "beaten":
                out["heir"]["beaten"] += 1
                before = builds[judged_at].get("judged") if judged_at is not None else None
                if not before or _key(builds[judged_at]) != _key(prev):
                    out["heir"]["unknown"] += 1
                elif t.get("key") not in (before.get("ahead") or []):  # ahead lists comp keys (the heir's own)
                    out["heir"]["unproven"] += 1
        if first_of_round:
            judged_at = i
        if not (b.get("board") and not b.get("out")) or not t:
            continue
        out["playing"] += 1
        group = out["states"][_stage_group(b)]
        group[_state_label(b)] = group.get(_state_label(b), 0) + 1
        gap = t.get("lead_gap")
        if isinstance(gap, (int, float)) and abs(gap) < margin:
            out["near"]["n"] += 1
            out["near"]["silent"] += not (b.get("status") or {}).get("said")
        led = max(streak.values(), default=0) if _key(b) == streak_of else 0
        out["waiting"] += led >= rounds and not t.get("pinned")
        out["trailed_only"] += (j.get("trailed") or 0) >= rounds and led < rounds and not t.get("pinned")
        inside = {t.get("key")} | set(t.get("alts") or [])
        outside = [n for n in b.get("named") or [] if n.get("key") not in inside]
        out["named"]["outside_builds"] += bool(outside)
        for n in outside:
            out["named"]["rows"][n["block"]] = out["named"]["rows"].get(n["block"], 0) + 1
        out["named"]["lockable_each"].append(len({n["key"] for n in b.get("named") or [] if n.get("lock")}))
        if j.get("off_board") is not None:
            out["holdings"]["off_board_each"].append(j["off_board"])
            out["holdings"]["over_bench"] += j["off_board"] > BENCH_SLOTS
        out["holdings"]["maybe_ge_board"] += bool(j.get("maybe")) and j["maybe"] >= (t.get("on_board") or 0)
        out["items_better"]["builds"] += bool(t.get("items_better"))
        if late[i]:
            out["late"]["n"] += 1
            out["late"]["under3"] += (t.get("on_board") or 0) < CLASSIFY_MIN_SHARED
            out["late"]["out_of_reach"] += j.get("reach") is False
    return out


def merge_voice(parts: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """``voice_measure`` of several games as one: counts added, lists joined."""
    def add(a: Any, b: Any) -> Any:
        if isinstance(a, dict) or isinstance(b, dict):
            a, b = a or {}, b or {}
            return {k: add(a.get(k), b.get(k)) for k in list(a) + [k for k in b if k not in a]}
        if isinstance(a, list) or isinstance(b, list):
            return list(a or []) + list(b or [])
        return int(a or 0) + int(b or 0)

    out: dict[str, Any] = {}
    for p in parts:
        out = add(out, p)
    return out


def _mid(xs: Sequence[float]) -> str:
    return "-" if not xs else f"{statistics.median(xs):g}"


def render_voice(v: dict[str, Any], margin: float, rounds: int) -> list[str]:
    """``voice_measure`` (or ``merge_voice``) as lines."""
    def kinds(d: dict[str, int]) -> str:
        return f"开局让位 {d['opening']} · 离开没成形的目标 {d['open']} · 同主C 换配法 {d['variant']} · 换方向 {d['direction']}"

    def counts(d: dict[str, int]) -> str:
        return "、".join(f"{k} {n}" for k, n in sorted(d.items(), key=lambda kv: -kv[1])) or "-"

    h, n, hd, lt, rs = v["heir"], v["named"], v["holdings"], v["late"], v["round_source"]
    rows = "、".join(f"{k} {c} 行" for k, c in sorted(n["rows"].items(), key=lambda kv: -kv[1]))
    states = "；".join(f"{'回合未知' if g == '?' else g + ' 阶段' + ('起' if g.endswith('+') else '')}：{counts(v['states'][g])}"
                      for g in STAGE_GROUPS if v["states"].get(g))
    return [
        f"切换按离开的目标分：{kinds(v['kinds'])}（{CHECKPOINTS[1]} 起：{kinds(v['kinds_late'])}）",
        f"接班者的证据：「连续落后」的切换 {h['beaten']} 次，新目标在前一个判定回合没有高出旧目标一个门槛（{margin:g}）的 {h['unproven']} 次"
        + (f"，前一个判定回合对不上的 {h['unknown']} 次" if h["unknown"] else "")
        + f"；有一套连续 {rounds} 回合以上高出目标一个门槛、目标却没换的构建 {v['waiting']} 次"
        + f"（目标连续落后 {rounds} 回合以上、但领先的每回合不是同一套的构建 {v.get('trailed_only', 0)} 次）",
        f"目标那一句话（有棋盘、未出局的 {v['playing']} 次构建）：{states or '-'}",
        f"目标和头号对手差不到门槛的 {v['near']['n']} 次构建里页面一个字没说的 {v['near']['silent']} 次；换目标的 {v['changed']['n']} 次构建里没说从哪套换来的 {v['changed']['unsaid']} 次",
        f"带控件点名、却不在目标和备选里的阵容：{n['outside_builds']}/{v['playing']} 次构建" + (f"（{rows}）" if rows else "")
        + f"；每页可锁定的阵容中位 {_mid(n['lockable_each'])} 套、最多 {max(n['lockable_each'], default=0)} 套",
        f"算在手、不在场的棋子：中位 {_mid(hd['off_board_each'])} 个、最多 {max(hd['off_board_each'], default=0)} 个，超过 {BENCH_SLOTS} 个（备战席格数）的构建 "
        f"{hd['over_bench']}/{len(hd['off_board_each'])}；目标「可能在手」的棋子不少于在场的构建 {hd['maybe_ge_board']} 次",
        f"{CHECKPOINTS[1]} 起（{lt['n']} 次构建）：目标场上不到 3 个 {lt['under3']} 次，目标够不着你的装备（它自己的装备项）{lt['out_of_reach']} 次",
        f"写入的回合来自：HUD {rs['hud']} 次 · 日志 {rs['log']} 次 · 没有 {rs['none']} 次；备选带「装备更合」的构建 {v['items_better']['builds']} 次",
    ]


def measure(rec: Recording, builds: Sequence[dict[str, Any]], margin: float, cands: Sequence[dict[str, Any]] | None = None,
            rounds: int = 2) -> dict[str, Any]:
    """The numbers of one replayed game (``voice``: ``voice_measure``, with ``rounds`` the hold's switch_rounds).

    ``sequence``: the targets in order ``[{round, write, key, name, why}]``; ``switches``: where the target's key
    changed between two builds in a row (``late``: from ``CHECKPOINTS[1]`` on, None when the round is not known;
    ``same_name``: to another source's copy of the same comp; ``opening``: away from the pick made before I had a
    board, on strength alone, which the first board replaces). ``checkpoints``: per round of ``CHECKPOINTS`` the
    target after the first write of that round (else after the last write before it, ``exact`` False) and how many
    of its units are on my final board (``shared`` of ``units``); None when the game ended before it,
    ``{"unknown": True}`` when that cannot be told (no write is known to be of that round or a later one, and
    writes without a known round follow the last known one: the HUD's stage was not read). ``rounds``: the writes
    without a known round (``unnamed``) and the builds of which it is not known whether they are from
    ``CHECKPOINTS[1]`` on (``late_unknown``; the advising ones among them: ``late_unknown_playing``); the counts
    "from ``CHECKPOINTS[1]`` on" (``switch_late``, ``target.out_of_reach``) hold the known ones only, and
    ``switch_late_unknown`` the switches left out. ``gap12``: the score of the first comp
    minus the second's over every scored comp (``median``, ``below``: builds under ``margin``), and ``lead``: the
    target against its first rival, the comparison the hold makes (``behind``: builds where it trails,
    ``within``: builds where they are closer than ``margin``), both over the builds with my board on it and me
    still in the game (``gap12_all``: over every build, the opening and the ones after I am out included).
    ``target``: advising builds whose target has none of my units, on the board or bought (``no_units``), and those
    from ``CHECKPOINTS[1]`` on whose target my items do not count for (``out_of_reach``: its own item term says so). ``final``: my final board, the comps of
    ``cands`` (``Panel.candidates``) with the most units on it (``closest``: every comp tied at that count) and the
    first round one of them, or a comp of their name, was the target."""
    order = _round_order(builds)
    known = [_known_round(b) for b in builds]
    last_known = max((i for i, k in enumerate(known) if k is not None), default=-1)
    # writes after the last one whose round is known: how far the game went is then not known
    open_end = any(b.get("kind") == "write" and known[i] is None for i, b in enumerate(builds) if i > last_known)
    late = _from_round(builds, _stage(CHECKPOINTS[1]) or (4, 1))
    sequence, switches = [], []
    for i, b in enumerate(builds):
        t = b.get("target") or {}
        if i == 0 or _key(b) != _key(builds[i - 1]):
            sequence.append({"round": _label(b), "write": b.get("write"), "key": t.get("key"), "name": t.get("name"), "why": t.get("why") if i else None})
            if i:
                prev = builds[i - 1].get("target") or {}
                switches.append({"round": _label(b), "write": b.get("write"), "from": prev.get("name"), "to": t.get("name"), "why": t.get("why"),
                                 "late": late[i], "same_name": _name_key(prev.get("name")) == _name_key(t.get("name")),
                                 "opening": not builds[i - 1].get("board")})
    final = final_board(rec)
    fset = set(final)
    checkpoints: dict[str, Any] = {}
    for cp in CHECKPOINTS:
        at = _stage(cp)
        exact = next((i for i, b in enumerate(builds) if b.get("kind") == "write" and _stage(b.get("round")) == at), None)
        reached = at is not None and any(k is not None and k >= at for k in known)
        i = exact if exact is not None else (max((k for k in range(len(builds)) if order[k] <= at), default=None) if reached else None)
        if i is None:
            checkpoints[cp] = {"unknown": True} if open_end else None
            continue
        t = builds[i].get("target") or {}
        units = list(t.get("units") or [])
        checkpoints[cp] = {"round": _label(builds[i]), "write": builds[i].get("write"), "exact": exact is not None, "key": t.get("key"),
                           "name": t.get("name"), "shared": len(fset & set(units)), "units": len(units), "health": builds[i].get("health")}
    playing = [b for b in builds if b.get("board") and not b.get("out")]  # the builds that advise: a board of mine, still in the game
    gaps = [b["gap12"] for b in playing if isinstance(b.get("gap12"), (int, float))]
    every = [b["gap12"] for b in builds if isinstance(b.get("gap12"), (int, float))]
    leads = [b["target"]["lead_gap"] for b in playing if b.get("target") and isinstance(b["target"].get("lead_gap"), (int, float))]
    closest = None
    shared = [(len(fset & {u["id"] for u in c.get("units") or []}), c) for c in cands or []]
    most = max((k for k, _ in shared), default=0)
    if final and most > 0:
        ties = [c for k, c in shared if k == most]
        keys, names = {c["key"] for c in ties}, {_name_key(c.get("name")) for c in ties}
        hit = next((b for b in builds if b.get("target") and (_key(b) in keys or _name_key(b["target"].get("name")) in names)), None)
        closest = {"shared": most, "of": len(final), "names": list(dict.fromkeys(str(c.get("name")) for c in ties)), "keys": sorted(keys),
                   "first_target": _label(hit) if hit is not None else None, "health_then": hit.get("health") if hit is not None else None}
    return {
        "builds": len(builds),
        "errors": sum(len(b.get("errors") or []) for b in builds),
        "sequence": sequence,
        "switches": switches,
        "switch_count": len(switches),
        "switch_late": sum(1 for s in switches if s["late"]),
        "switch_late_unknown": sum(1 for s in switches if s["late"] is None),
        "switch_same_name": sum(1 for s in switches if s["same_name"]),
        "switch_opening": sum(1 for s in switches if s["opening"]),
        "checkpoints": checkpoints,
        "rounds": {"unnamed": sum(1 for b, k in zip(builds, known) if b.get("kind") == "write" and k is None),
                   "late_unknown": sum(1 for x in late if x is None),
                   "late_unknown_playing": sum(1 for b, x in zip(builds, late) if x is None and b.get("board") and not b.get("out"))},
        "playing": len(playing),
        "gap12": {"n": len(gaps), "median": round(statistics.median(gaps), 3) if gaps else None, "below": sum(1 for g in gaps if g < margin),
                  "min": min(gaps) if gaps else None, "max": max(gaps) if gaps else None},
        "gap12_all": {"n": len(every), "median": round(statistics.median(every), 3) if every else None, "below": sum(1 for g in every if g < margin)},
        "lead": {"n": len(leads), "behind": sum(1 for g in leads if g < 0), "within": sum(1 for g in leads if abs(g) < margin)},
        "target": {"no_units": sum(1 for b in playing if (b.get("target") or {}).get("held") == 0),
                   "out_of_reach": sum(1 for b, x in zip(builds, late) if b.get("board") and not b.get("out") and x
                                       and (b.get("target") or {}).get("reach") is False)},
        "final": {"board": final, "placement": (rec.index or {}).get("placement"), "closest": closest},
        "voice": voice_measure(builds, margin, rounds, late),
        "craft": craft_measure(playing),
    }


CRAFT_KEYS = ("makeable", "main_makeable", "named", "main_named", "named_old", "build", "keep", "use", "spare", "stuck",
              "dupe", "main_utility", "off_comp")


def craft_measure(playing: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The components in hand over the advising builds (``_craft_read``): ``builds`` with a component in hand, ``bench``
    of them with the item bench read, the sums of ``CRAFT_KEYS``, and ``spare_builds``: builds with a component the
    plan has no use for."""
    rows = [b["craft"] for b in playing if b.get("craft")]
    out = {"builds": len(rows), "bench": sum(1 for b in playing if b.get("craft") and b.get("bench_read")),
           "spare_builds": sum(1 for r in rows if r["spare"])}
    out.update({k: sum(r[k] for r in rows) for k in CRAFT_KEYS})
    return out


def render_craft(c: dict[str, Any] | None) -> str | None:
    """``craft_measure`` in one line (None without a component in hand)."""
    if not c or not c.get("builds"):
        return None
    return (f"散件（{c['builds']} 次构建手里有散件，其中 {c['bench']} 次读到装备栏）：目标出装棋子缺的装备、手里两件散件就能合的 "
            f"{c['makeable']} 件（主C {c['main_makeable']} 件），新的合成建议点名 {c['named']} 件（主C {c['main_named']} 件），"
            f"原来的「做」（装备栏两两配对）点名 {c['named_old']} 件；建议现在合 {c['build']}、留着等另一半 {c['keep']}、"
            f"用掉 {c['use']} 件，装备栏上没人用的 {c['spare']} 件（{c['spare_builds']} 次构建），棋子身上没配上的 {c['stuck']} 件；"
            f"重复推荐同类辅助装 {c.get('dupe', 0)} 次，给主C 推荐辅助装 {c.get('main_utility', 0)} 次，"
            f"给目标阵容外的棋子（挂件）推荐装备 {c.get('off_comp', 0)} 次")


def live_shown(rec: Recording, builds: Sequence[dict[str, Any]], within: float = 0.0) -> dict[str, Any] | None:
    """The replay's target against the one live showed, where the timeline has it (a decision point logs the
    target since 2026-11-26; games recorded before have none: None): ``{points, same, pinned, timing, diff}``.
    Each point is compared with the last build live could have shown before it (``seen_at``); points where a
    comp was pinned or locked are counted apart (the replay runs unpinned unless told).

    ``timing``: the loop logs a decision point in its look at the screen, before it reads the end-of-game file
    (``LiveMonitor._step``), so a point logged within ``within`` seconds (``look_delay``) after a write may carry
    the target of the publish before that write. A point there that names the replay's target before the write,
    not the one after it, is listed here, not as a difference: ``[{stage, write, after_s, live, replay}]``.
    ``diff``: every other point that names another comp: the code or the comp data changed since the game, or a
    live input the recording lacks (``INPUTS``) mattered."""
    points = [e for e in rec.events if e.get("type") == "decision" and isinstance(e.get("target"), dict)]
    if not points:
        return None
    same, pinned = 0, 0
    timing: list[dict[str, Any]] = []
    diff: list[dict[str, Any]] = []
    for e in points:
        before = [b for b in builds if (b.get("seen_at") or 0.0) <= e["ts"]]
        if not before:
            continue
        shown, mine = e["target"], before[-1].get("target") or {}
        if shown.get("pinned") and not mine.get("pinned"):
            pinned += 1
        elif shown.get("key") == mine.get("key"):
            same += 1
        else:
            row = {"stage": e.get("stage"), "live": shown.get("name"), "replay": mine.get("name")}
            after = e["ts"] - float(before[-1].get("seen_at") or 0.0)
            earlier = (before[-2].get("target") or {}) if len(before) > 1 and before[-1].get("kind") == "write" else None
            if earlier is not None and after <= within and shown.get("key") == earlier.get("key"):
                timing.append({"stage": e.get("stage"), "write": before[-1].get("write"), "after_s": round(after, 1), **row})
            else:
                diff.append(row)
    return {"points": len(points), "same": same, "pinned": pinned, "timing": timing, "diff": diff}


def look_delay(rec: Recording, cfg: dict[str, Any]) -> dict[str, Any]:
    """How late live may have seen a write of this game: ``{seconds, interval_s, look_s, measured}``.

    The loop looks at the screen, then reads the end-of-game file, publishes, and rests what is left of
    ``capture.interval_s`` (a whole interval after a round that overran it: ``live.rest_after``). A write made
    just after the file was read waits for the publish, the rest and the next look: at most the interval plus
    one look and one publish. ``look_s``: the longest look plus the longest publish in the timeline's "perf"
    records that cover the game's writes (2026-11-26, four games: looks of 0.4-1.2 s on average, 1.1-7.6 s at
    most, where the interval is 1 s), rounded up to 0.1 s. Without such a record (``measured`` False) a look is
    taken to last no longer than the interval: twice the interval."""
    import math

    interval = float((cfg.get("capture") or {}).get("interval_s", 1.0))

    def longest(part: str) -> float | None:
        ms = [e[part]["max_ms"] for e in rec.perf if isinstance(e.get(part), dict) and isinstance(e[part].get("max_ms"), (int, float))]
        return max(ms) if ms else None

    tick, publish = longest("tick"), longest("republish")
    if tick is None:
        return {"seconds": round(2 * interval, 1), "interval_s": interval, "look_s": None, "measured": False}
    look = math.ceil((tick + (publish or 0.0)) / 100.0) / 10.0
    return {"seconds": round(interval + look, 1), "interval_s": interval, "look_s": look, "measured": True}


def edge_events(rec: Recording, builds: Sequence[dict[str, Any]], within: float) -> int:
    """Purchases and star-ups logged within ``within`` seconds after live could first see a write (``seen_at`` of
    its build): live may have counted them in that write's build (it sees a write up to ``look_delay`` late), the
    replay counts them in the next."""
    times = [float(b["seen_at"]) for b in builds if b.get("kind") == "write" and isinstance(b.get("seen_at"), (int, float))]
    return sum(1 for e in (rec.ledger or {}).get("events") or []
               if isinstance(e, dict) and e.get("kind") in ("purchase", "star_up") and isinstance(e.get("ts"), (int, float))
               and any(0 < e["ts"] - t <= within for t in times))


def data_newer(rec: Recording, data: Data) -> list[str]:
    """The comp bundles fetched after the game's first write ("MetaTFT", "Blitz"): live had an older fetch for at
    least part of the game, so the replay's scores are not the ones it showed. A bundle fetched before the game
    is the one live had (it reads the file on disk again every few minutes)."""
    first = float(rec.snaps[0].get("mtime") or 0.0)
    return [name for name, b in (("MetaTFT", data.bundle), ("Blitz", data.blitz))
            if isinstance((b or {}).get("fetched_at"), (int, float)) and b["fetched_at"] > first]  # type: ignore[index]


def late_notes(rec: Recording, builds: Sequence[dict[str, Any]]) -> list[str]:
    """What the reader must know about the writes made while no monitor ran (``late``): which rows are the first
    publish of the monitor started after them, and which could only be built at the write's own time."""
    def numbers(rows: Sequence[dict[str, Any]]) -> str:
        return "、".join(str(b.get("write")) for b in rows)

    late = [b for b in builds if b.get("late")]
    shown = [b for b in late if b.get("seen_at") != b.get("mtime")]
    blind = [b for b in late if b.get("seen_at") == b.get("mtime")]
    out = []
    if rec.snaps[0].get("late"):
        out.append("live 是这局打到一半才开的（或对局结束后才补记的）：第一次写入之前没有构建，更早的回合没有录")
    if shown:
        out.append(f"第 {numbers(shown)} 次写入是 live 没开着的时候写的：那一行按 live 之后启动的那一刻算（新面板、到那时为止的买入和升星）；"
                   "live 那一刻的 HUD 没有记，按没读到算")
    if blind:
        out.append(f"第 {numbers(blind)} 次写入是 live 没开着的时候写的，时间线里又没有它之后、下一次写入之前的启动记录："
                   "那一行只能按写入时刻算，不是 live 显示过的")
    return out


def round_notes(summary: dict[str, Any]) -> list[str]:
    """What the reader must know when the round of some writes is not known (the HUD's stage was not read when
    they were made and the writes around them do not settle it): which numbers leave them out. Nothing when no
    number does (unnamed writes after the last checkpoint: they are from ``CHECKPOINTS[1]`` on whatever they are)."""
    rounds = summary["rounds"]
    if not (rounds["late_unknown"] or any((row or {}).get("unknown") for row in summary["checkpoints"].values())):
        return []
    return [f"{rounds['unnamed']} 次写入的回合不知道（写入时没读到阶段，前后的回合也补不出来）：按回合算的数（{' / '.join(CHECKPOINTS)} 的目标、"
            f"「{CHECKPOINTS[1]} 起」）只算回合已知的，算不出的写「{ROUND_UNKNOWN}」"]


def replay_game(rec: Recording, data: Data, plan: Sequence[str] = (), panel_factory: Callable[[], Any] | None = None,
                extra_picks: Sequence[tuple[str, str]] = ()) -> dict[str, Any]:
    """One game replayed live's way with its measures, the stage-only way next to it, and the checks:
    ``{game_id, started, placement, writes, staged_writes, notes, data_newer, ledger_rebuilds, edge: {events, within_s,
    interval_s, look_s, measured, differs}, builds, summary, stage_only: {summary, differs, of}, live_shown}``
    (``edge``: the purchases logged within ``look_delay`` after a write, and at how many builds the target differs
    when they count for that write)."""
    margin, rounds = data_identity(data)["switch_margin"], data_identity(data)["switch_rounds"]
    cands = data.candidates()
    builds = replay(rec, data, plan, panel_factory=panel_factory, extra_picks=extra_picks)
    staged = replay(rec, data, plan, stage_only=True, panel_factory=panel_factory, extra_picks=extra_picks)
    by_write = {b["write"]: _key(b) for b in builds if b["kind"] == "write"}
    delay = look_delay(rec, data.cfg)
    edge = edge_events(rec, builds, delay["seconds"])
    counted = replay(rec, data, plan, panel_factory=panel_factory, ledger_slack=delay["seconds"], extra_picks=extra_picks) if edge else builds
    summary = measure(rec, builds, margin, cands, rounds)
    return {
        "game_id": rec.game_id,
        "started": _clock(rec.snaps[0].get("mtime")),
        "placement": (rec.index or {}).get("placement"),
        "writes": len(rec.snaps),
        "staged_writes": sum(1 for s in rec.snaps if s.get("stage")),
        "notes": list(rec.notes) + late_notes(rec, builds) + round_notes(summary),
        "data_newer": data_newer(rec, data),
        "ledger_rebuilds": ledger_rebuilds(rec, data.alias),
        "edge": {"events": edge, "within_s": delay["seconds"], "interval_s": delay["interval_s"], "look_s": delay["look_s"],
                 "measured": delay["measured"], "differs": sum(1 for a, b in zip(builds, counted) if _key(a) != _key(b))},
        "builds": builds,
        "summary": summary,
        "stage_only": {"summary": measure(rec, staged, margin, cands, rounds), "of": len(staged),
                       "differs": sum(1 for b in staged if by_write.get(b["write"]) != _key(b))},
        "live_shown": live_shown(rec, builds, delay["seconds"]),
    }


def totals(games: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The summary over several replayed games (sums; the gap's median is over the advising builds of every game)."""
    live = [g["summary"] for g in games]
    staged = [g["stage_only"]["summary"] for g in games]

    def add(rows: Sequence[dict[str, Any]], *path: str) -> int:
        total = 0
        for row in rows:
            for key in path:
                row = row[key]
            total += int(row or 0)  # type: ignore[call-overload]
        return total

    gaps = [b["gap12"] for g in games for b in g["builds"] if b.get("board") and not b.get("out") and isinstance(b.get("gap12"), (int, float))]
    reached = {cp: [s["checkpoints"][cp] for s in live if _reached(s["checkpoints"].get(cp))] for cp in CHECKPOINTS}
    return {
        "games": len(games), "builds": add(live, "builds"), "playing": add(live, "playing"), "errors": add(live, "errors"),
        "data_newer": sum(1 for g in games if g.get("data_newer")),  # games older than the comp data they were replayed on
        "switch_count": add(live, "switch_count"), "switch_late": add(live, "switch_late"), "switch_opening": add(live, "switch_opening"),
        "switch_late_unknown": add(live, "switch_late_unknown"),
        "rounds": {key: add(live, "rounds", key) for key in ("unnamed", "late_unknown", "late_unknown_playing")},
        "gap12": {"n": len(gaps), "median": round(statistics.median(gaps), 3) if gaps else None, "below": add(live, "gap12", "below")},
        "gap12_all": {"n": add(live, "gap12_all", "n"), "below": add(live, "gap12_all", "below")},
        "lead": {"n": add(live, "lead", "n"), "behind": add(live, "lead", "behind"), "within": add(live, "lead", "within")},
        "target": {"no_units": add(live, "target", "no_units"), "out_of_reach": add(live, "target", "out_of_reach")},
        # games whose target at the checkpoint had more than half its units on the final board
        "checkpoint_half": {cp: {"games": sum(1 for row in rows if 2 * row["shared"] > row["units"]), "of": len(rows)} for cp, rows in reached.items()},
        # games of which it is not known whether they reached the checkpoint (the rounds of their last writes were not read)
        "checkpoint_unknown": {cp: sum(1 for s in live if (s["checkpoints"].get(cp) or {}).get("unknown")) for cp in CHECKPOINTS},
        "voice": merge_voice([s["voice"] for s in live if s.get("voice")]),
        "craft": {k: add(live, "craft", k) for k in ("builds", "bench", "spare_builds") + CRAFT_KEYS},
        "stage_only": {"builds": add(staged, "builds"), "switch_count": add(staged, "switch_count"), "switch_late": add(staged, "switch_late"),
                       "gap12": {"n": add(staged, "gap12", "n"), "below": add(staged, "gap12", "below")},
                       "gap12_all": {"n": add(staged, "gap12_all", "n"), "below": add(staged, "gap12_all", "below")},
                       "differs": sum(g["stage_only"]["differs"] for g in games), "of": sum(g["stage_only"]["of"] for g in games)},
    }


# ------------------------------------------------------------------ text


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _pad(text: Any, width: int, right: bool = False) -> str:
    s = "-" if text is None else str(text)
    fill = " " * max(0, width - _width(s))
    return fill + s if right else s + fill


def _table(header: Sequence[str], rows: Sequence[Sequence[Any]], right: Sequence[int] = ()) -> list[str]:
    cells = [[("-" if c is None else str(c)) for c in row] for row in [list(header)] + [list(r) for r in rows]]
    widths = [max(_width(row[i]) for row in cells) for i in range(len(header))]
    return ["  ".join(_pad(c, widths[i], i in right) for i, c in enumerate(row)).rstrip() for row in cells]


def _num(x: Any, digits: int = 3) -> str:
    return "-" if not isinstance(x, (int, float)) else f"{x:.{digits}f}"


def _share(cp: dict[str, Any] | None) -> str:
    if cp is None:
        return NOT_REACHED
    if cp.get("unknown"):
        return ROUND_UNKNOWN
    return f"{cp['shared']}/{cp['units']}" + ("" if cp["exact"] else f"（用{cp['round']}）")


def _late_switches(s: dict[str, Any]) -> str:
    """The switches from ``CHECKPOINTS[1]`` on, with the ones whose round is not known next to them when there are any."""
    return f"{s['switch_late']}" + (f"，{s['switch_late_unknown']}未知" if s.get("switch_late_unknown") else "")


def _delay_text(edge: dict[str, Any]) -> str:
    """Where the window after a write comes from (``look_delay``)."""
    if edge.get("measured"):
        return (f"live 最多晚这么久看到一次写入：循环间隔 {edge['interval_s']:g} 秒 + 这一局时间线里最长的一轮看屏和发布 {edge['look_s']:g} 秒")
    return f"live 最多晚大约这么久看到一次写入：循环间隔 {edge['interval_s']:g} 秒的两倍，时间线里没有这一局的耗时记录"


def _points(rows: Sequence[dict[str, Any]], most: int = 6) -> str:
    """Decision points where live and the replay name different comps, the first ``most`` of them."""
    text = "，".join(f"{d['stage']} live「{d['live']}」回放「{d['replay']}」" for d in rows[:most])
    return text + (f" 等 {len(rows)} 个" if len(rows) > most else "")


def render_data(identity: dict[str, Any]) -> str:
    m, z = identity.get("metatft"), identity.get("blitz")
    parts = [f"赛季 {identity.get('set')}（{'，'.join(str(x) for x in (identity.get('channel'), identity.get('patch')) if x)}）",
             f"MetaTFT {m['fetched']} 取的 {m['comps']} 套" if m else "没有 MetaTFT 数据包",
             f"Blitz {z['fetched']} 取的 {z['comps']} 套" if z else "没有 Blitz 数据包",
             f"换目标：落后 {identity['switch_margin']:g} 分、连续 {identity['switch_rounds']} 回合"]
    if identity.get("ext_dir"):
        parts.append(f"阵容数据读自 {identity['ext_dir']}")
    if identity.get("bench"):
        parts.append("装备栏读自 live 存下的决策点截图（--bench）")
    return "数据和设置：" + " · ".join(parts)


# The vision row with ``--bench`` (``Data.bench``): the item bench is read again from the saved frames.
VISION_BENCH = ("rebuilt", "装备栏：写入之后、下一次写入之前 live 在决策点存下的那张截图（logs/frames，存图缩到 1920 宽），用今天的读法和图标再读一遍"
                           "（没有截图的回合当没读到）；已选海克斯图标、军械库、对手标记的读屏结果仍然没有录")


def inputs_table(plan: Sequence[str] = (), bench: bool = False) -> dict[str, tuple[str, str]]:
    """``INPUTS`` for one run: with a ``plan`` given, the plan's row says which one; with ``bench`` (``--bench``) the
    vision row says where the item bench comes from."""
    out = dict(INPUTS)
    if bench:
        out["vision"] = VISION_BENCH
    if plan:
        out["plan"] = ("stand-in", f"--plan 给的 {'、'.join(str(x) for x in plan)}，整局都按它置顶 / 锁定（live 当时置顶 / 锁定了什么没有录）")
    return out


def render_inputs(plan: Sequence[str] = (), bench: bool = False) -> list[str]:
    """Where each panel input comes from, the stand-ins first."""
    rank = {"stand-in": 0, "data": 1, "rebuilt": 2}
    rows = sorted(inputs_table(plan, bench).items(), key=lambda kv: rank[kv[1][0]])
    return ["回放给面板的输入（和 live 的差别）："] + [f"  [{SOURCE_TEXT[src]}] {name}：{text}" for name, (src, text) in rows]


def render_game(game: dict[str, Any], label: str, margin: float, rounds: bool = True, switch_rounds: int = 2) -> list[str]:
    s, so = game["summary"], game["stage_only"]
    place = f"第 {game['placement']} 名" if game.get("placement") else "名次未知"
    out = [f"== {label}　{game['game_id']}　{game.get('started') or ''}　{place} =="]
    out.append(f"写入 {game['writes']} 次（带阶段 {game['staged_writes']} 次）；构建 {s['builds']} 次"
               f"（开局 {sum(1 for b in game['builds'] if b['kind'] == 'start')} + 每次写入 1），报错 {s['errors']} 处")
    for note in game["notes"]:
        out.append(f"注意：{note}")
    if game.get("data_newer"):
        out.append(f"注意：{'、'.join(game['data_newer'])} 的数据包是这局开打之后才取的：分数不是 live 当时的那一份，目标可能和当时显示的不同")
    if game.get("ledger_rebuilds") is False:
        out.append("注意：账本里的事件重算不出它自己存的买入合计，持有可能不准")
    edge = game["edge"]
    if edge["events"]:
        same = "目标一样" if not edge["differs"] else f"有 {edge['differs']} 次构建的目标不同"
        out.append(f"注意：写入后 {edge['within_s']:g} 秒内的买入 / 升星 {edge['events']} 条（{_delay_text(edge)}；"
                   f"这些 live 可能已算进那一回合，回放算在下一回合）；把它们算进那一回合再放一遍，{same}")
    if rounds:
        rows = []
        for i, b in enumerate(game["builds"]):
            t = b.get("target") or {}
            changed = i > 0 and _key(b) != _key(game["builds"][i - 1])
            health = b["health"] if isinstance(b.get("health"), int) and b["health"] > 0 else ("出局" if b.get("out") else None)
            rows.append([b.get("write"), _label(b) if b["kind"] == "write" else START, health,
                         (t.get("name") or "-") + (f"　← 换（{WHY.get(t.get('why'), t.get('why'))}）" if changed else ""),
                         f"{t.get('on_board')}/{len(t.get('units') or [])}" if t else None, _num(b.get("gap12")), _num(t.get("lead_gap")),
                         _state_label(b) if t else "-"])
        out += _table(["写入", "回合", "血量", "目标", "场上", "一二名", "领先", "那一句"], rows, right=(0, 2, 5, 6))
        out.append(f"（回合带 {INFERRED}：写入时没读到阶段，按回合顺序补的，只用来标注；一二名 = 分数第 1 减第 2；领先 = 目标减它的头号对手，负数是落后）")
    seq = " → ".join(f"{x['round']} {x['name'] or '-'}" + (f"（{WHY.get(x['why'], x['why'])}）" if x.get("why") else "") for x in s["sequence"])
    out.append(f"目标序列：{seq}")
    out.append(f"切换 {s['switch_count']} 次（{CHECKPOINTS[1]} 起 {s['switch_late']} 次"
               + (f"，另有 {s['switch_late_unknown']} 次{ROUND_UNKNOWN}" if s["switch_late_unknown"] else "")
               + (f"；含开局没有棋子时按强度给的那套让位 {s['switch_opening']} 次" if s["switch_opening"] else "")
               + (f"；其中 {s['switch_same_name']} 次是同名阵容换数据源" if s["switch_same_name"] else "") + "）")
    cps = []
    for cp in CHECKPOINTS:
        row = s["checkpoints"][cp]
        cps.append(f"{cp} {row['name'] or '-'} {_share(row)}" if _reached(row) else f"{cp} {_share(row)}")
    out.append("目标的棋子在终局场上的个数：" + "；".join(cps))
    c = s["final"]["closest"]
    if c:
        when = f"{c['first_target']} 第一次成为目标（那时血量 {c['health_then']}）" if c["first_target"] else "从来不是目标"
        names = "、".join(c["names"][:3]) + (f" 等 {len(c['names'])} 套" if len(c["names"]) > 3 else "")
        out.append(f"终局场上 {c['of']} 个棋子，和它相同最多的阵容：{names}（{c['shared']} 个）；{when}")
    g, ld = s["gap12"], s["lead"]
    out.append(f"一二名分差（有棋盘、未出局的 {s['playing']} 次构建）：中位 {_num(g['median'])}，{g['below']}/{g['n']} 次小于门槛 {margin:g}；"
               f"目标和头号对手差不到门槛的 {ld['within']}/{ld['n']} 次，目标落后的 {ld['behind']}/{ld['n']} 次")
    out.append(f"目标一个你的棋子都没有（场上和本局买过的都算）：{s['target']['no_units']}/{s['playing']} 次；"
               f"{CHECKPOINTS[1]} 起目标够不着你的装备（装备不算进它的分数）：{s['target']['out_of_reach']} 次"
               + (f"（另有 {s['rounds']['late_unknown_playing']} 次构建{ROUND_UNKNOWN}，没算在内）" if s["rounds"]["late_unknown_playing"] else ""))
    if s.get("voice"):
        out += render_voice(s["voice"], margin, switch_rounds)
    craft = render_craft(s.get("craft"))
    if craft:
        out.append(craft)
    ss = so["summary"]
    out.append(f"次要口径（只在带阶段的写入上判，live 不是这样）：构建 {ss['builds']} 次，切换 {ss['switch_count']} 次（{CHECKPOINTS[1]} 起 {ss['switch_late']} 次），"
               f"和上面同一次写入目标不同的 {so['differs']}/{so['of']} 次")
    shown = game.get("live_shown")
    if shown is None:
        out.append("和 live 当时显示的目标对照：时间线里没有记（这一局是决策点开始记目标之前录的）")
    else:
        text = f"和 live 当时显示的目标对照：{shown['same']}/{shown['points'] - shown['pinned']} 个决策点相同"
        if shown["pinned"]:
            text += f"，另有 {shown['pinned']} 个当时锁定 / 置顶了阵容"
        if shown["timing"]:
            text += (f"；{len(shown['timing'])} 个差一次写入（记在一次写入之后 {game['edge']['within_s']:g} 秒内，live 多半还没看到那次写入，"
                     "记的是那之前的目标，和回放的上一行相同）：" + _points(shown["timing"]))
        if shown["diff"]:
            text += "；不同：" + _points(shown["diff"])
        out.append(text)
    return out


def _outside(v: dict[str, Any] | None) -> str:
    """The summary's 点名在外 column: builds where a page named a comp with a control besides the target and its
    alternatives, of the advising builds (``voice_measure``)."""
    return f"{v['named']['outside_builds']}/{v['playing']}" if v else "-"


def render_summary(games: Sequence[dict[str, Any]], labels: Sequence[str], total: dict[str, Any], margin: float, switch_rounds: int = 2) -> list[str]:
    rows = []
    for label, g in zip(labels, games):
        s, ss = g["summary"], g["stage_only"]["summary"]
        rows.append([label, g.get("started"), g.get("placement"), s["builds"], f"{s['switch_count']}（{_late_switches(s)}）",
                     *[_share(s["checkpoints"][cp]) for cp in CHECKPOINTS], _num(s["gap12"]["median"]), f"{s['gap12']['below']}/{s['gap12']['n']}",
                     _outside(s.get("voice")), f"{ss['switch_count']}（{ss['switch_late']}）"])
    rows.append(["合计", None, None, total["builds"], f"{total['switch_count']}（{_late_switches(total)}）", *[None for _ in CHECKPOINTS],
                 _num(total["gap12"]["median"]), f"{total['gap12']['below']}/{total['gap12']['n']}",
                 _outside(total.get("voice")), f"{total['stage_only']['switch_count']}（{total['stage_only']['switch_late']}）"])
    out = ["== 汇总（live 的判法：开局一次 + 每次写入一次）=="]
    out += _table(["局", "开始", "名次", "构建", f"切换（{CHECKPOINTS[1]}起）", *[f"{cp}目标在终局" for cp in CHECKPOINTS], "分差中位",
                   f"分差<{margin:g}", "点名在外", "次要口径切换"], rows, right=(2, 3))
    half = total["checkpoint_half"]
    out.append("目标的棋子过半在终局场上的局数：" + "，".join(f"{cp} {half[cp]['games']}/{half[cp]['of']}" for cp in CHECKPOINTS))
    ld, so = total["lead"], total["stage_only"]
    out.append(f"切换合计 {total['switch_count']} 次里，{total['switch_opening']} 次是开局没有棋子时按强度给的那套让位；"
               f"分差和领先只算有棋盘、未出局的 {total['playing']} 次构建（全部 {total['builds']} 次构建里分差<{margin:g} 的是 "
               f"{total['gap12_all']['below']}/{total['gap12_all']['n']}）")
    out.append(f"目标和头号对手差不到门槛 {margin:g} 的构建：{ld['within']}/{ld['n']}；目标落后的：{ld['behind']}/{ld['n']}")
    out.append(f"目标一个你的棋子都没有的构建：{total['target']['no_units']}/{total['playing']}；{CHECKPOINTS[1]} 起目标够不着你的装备的构建："
               f"{total['target']['out_of_reach']}")
    if total["rounds"]["late_unknown"] or any(total["checkpoint_unknown"].values()):
        unknown = "，".join(f"{cp} {n} 局" for cp, n in total["checkpoint_unknown"].items() if n)
        out.append(f"注意：{total['rounds']['unnamed']} 次写入的回合不知道（写入时没读到阶段，前后的回合也补不出来）：「{CHECKPOINTS[1]} 起」的数只算了回合已知的构建"
                   f"（{total['rounds']['late_unknown_playing']} 次有棋盘的构建没算在内）" + (f"；打没打到不知道的：{unknown}" if unknown else ""))
    out.append(f"次要口径（只在带阶段的写入上判，live 不是这样）：构建 {so['builds']} 次，切换 {so['switch_count']} 次，分差<{margin:g} 的 "
               f"{so['gap12']['below']}/{so['gap12']['n']}（连出局后的构建一起算 {so['gap12_all']['below']}/{so['gap12_all']['n']}）；"
               f"和 live 判法同一次写入目标不同的 {so['differs']}/{so['of']} 次")
    if total.get("voice"):
        out += render_voice(total["voice"], margin, switch_rounds)
    craft = render_craft(total.get("craft"))
    if craft:
        out.append("合计" + craft)
    if total.get("data_newer"):
        out.append(f"注意：{total['data_newer']}/{total['games']} 局的数据包是开打之后才取的，分数不是 live 当时的那一份")
    if total["errors"]:
        out.append(f"构建报错 {total['errors']} 处（--json 里每次构建的 errors）")
    return out


# ------------------------------------------------------------------ the command


def select_games(wanted: Sequence[str], games_dir: Path) -> tuple[list[str], str | None]:
    """(the game ids to replay, an error for the reader): "last" (the default) the newest recorded game, "all"
    every one, else the ids given (either word next to anything else is refused: which games is then unclear)."""
    have = recorded_games(games_dir)
    if not have:
        return [], f"{games_dir} 里没有带逐回合记录的对局（<id>.snapshots.jsonl）：开着 live 打一局就有"
    wanted = [str(w) for w in wanted] or ["last"]
    if wanted == ["all"]:
        return have, None
    if wanted == ["last"]:
        return have[-1:], None
    if any(w in ("all", "last") for w in wanted):
        return [], ("all、last 和对局 id 不能一起给：all = 每一局，last = 最近一局（什么都不写就是它），"
                    f"否则只写对局 id（可以多个）。有记录的：{'、'.join(have)}")
    missing = [w for w in wanted if w not in have]
    if missing:
        return [], f"没有这几局的逐回合记录：{'、'.join(missing)}。有记录的：{'、'.join(have)}"
    return [g for g in have if g in wanted], None


def plan_unknown(data: Data, plan: Sequence[str]) -> list[str]:
    """The entries of ``plan`` that name no comp of any source on this data: the panel would pass over them and
    suggest on its own (``panel.pick_target``), so a replay "pinned" to one would be the unpinned replay."""
    from .panel import PanelInput, pick_target

    cands = data.candidates()
    unknown = []
    for entry in plan:
        inp = PanelInput(setdata=data.setdata, sheets=data.sheets, bundle=data.bundle, blitz=data.blitz, plan=[str(entry)])
        try:
            target = pick_target(inp, None, None, cands)
        except Exception:
            target = None
        if not (isinstance(target, dict) and target.get("pinned")):
            unknown.append(str(entry))
    return unknown


def parse_extra_picks(entries: Sequence[str], setdata: Any) -> tuple[list[tuple[str, str]], list[str]]:
    """``--pick`` entries "<augment>[@<round>]" (the augment's id, or its zh_cn name; round default 2-1) as (id, round), and
    the entries that name no augment of the set data or give no round like 3-2."""
    by_name = {a.name("zh_cn"): a.id for a in setdata.augments}
    ids = {a.id for a in setdata.augments}
    out, bad = [], []
    for e in entries:
        name, _, at = str(e).partition("@")
        aid = name if name in ids else by_name.get(name) or (("DA_" + name) if ("DA_" + name) in ids else None)
        at = at or "2-1"
        if aid is None or _stage(at) is None:
            bad.append(str(e))
        else:
            out.append((aid, at))
    return out, bad


def run(wanted: Sequence[str], data: Data, games_dir: Path = GAMES_DIR, timeline_dir: Path | None = TIMELINE_DIR,
        plan: Sequence[str] = (), progress: Callable[[str], None] | None = None,
        extra_picks: Sequence[tuple[str, str]] = ()) -> tuple[dict[str, Any] | None, str | None]:
    """(the result ``{data, plan, inputs, games, failed, total}``, None) or (None, an error for the reader).
    ``failed``: the games whose replay raised (a damaged recording), ``[{game_id, error}]``: the other games'
    numbers stand without them. Every game carries its ``label``: "G<n>", the n-th recorded game of the folder by
    its first write, the same whether it is replayed alone or with the others. ``progress`` gets one line per
    game when several are replayed (a game takes a few seconds)."""
    ids, error = select_games(wanted, Path(games_dir))
    if error:
        return None, error
    label = {gid: f"G{n + 1}" for n, gid in enumerate(recorded_games(Path(games_dir)))}
    unknown = plan_unknown(data, plan)
    if unknown:
        return None, (f"--plan 给的阵容在这份数据里找不到：{'、'.join(unknown)}。要的是阵容的 key（--json 输出里 builds[].top[].key，"
                      "如 metatft:<id>、blitz:<id>）或它在数据源里的 id，锁定写成 lock:<key>")
    games, failed = [], []
    for n, gid in enumerate(ids):
        if progress is not None and len(ids) > 1:
            progress(f"回放 {label[gid]}（{n + 1}/{len(ids)}）…")
        try:
            rec = load_recording(gid, Path(games_dir), timeline_dir)
            if rec is not None:
                games.append({"label": label[gid], **replay_game(rec, data, plan, extra_picks=extra_picks)})
        except Exception as exc:  # one game's files, whatever is wrong with them, must not cost the other games their numbers
            failed.append({"label": label[gid], "game_id": gid, "error": f"{type(exc).__name__}: {exc}"[:200]})
    return {"data": data_identity(data), "plan": list(plan), "extra_picks": [list(x) for x in extra_picks],
            "inputs": {name: {"source": src, "text": text} for name, (src, text) in inputs_table(plan, data.bench).items()},
            "games": games, "failed": failed, "total": totals(games)}, None


def render(result: dict[str, Any], rounds: bool | None = None, inputs: bool = True) -> list[str]:
    """The result as text: each game (its round table too when ``rounds``, by default only for one game), the
    summary table for more than one, and where the inputs came from."""
    games, margin, switch_rounds = result["games"], result["data"]["switch_margin"], result["data"].get("switch_rounds", 2)
    labels = [g.get("label") or f"G{i + 1}" for i, g in enumerate(games)]
    show = len(games) == 1 if rounds is None else rounds
    out = [render_data(result["data"])]
    if not result["data"].get("metatft") and not result["data"].get("blitz"):
        out.append("没有阵容数据，目标都是空的。先运行：python -m cloudpeak stats --sync 和 python -m cloudpeak blitz")
    if result.get("plan"):
        out.append("置顶 / 锁定：" + "、".join(result["plan"]))
    for label, g in zip(labels, games):
        out.append("")
        out += render_game(g, label, margin, rounds=show, switch_rounds=switch_rounds)
    if len(games) > 1:
        out.append("")
        out += render_summary(games, labels, result["total"], margin, switch_rounds)
    if result.get("failed"):
        out.append("")
        out.append(f"回放不了的对局 {len(result['failed'])} 局（上面的数没有算它们；它们在 logs/games 里的记录读出来不对）：")
        out += [f"  {f.get('label') or '-'}　{f['game_id']}：{f['error']}" for f in result["failed"]]
    if inputs:
        out.append("")
        out += render_inputs(result.get("plan") or (), bool((result.get("data") or {}).get("bench")))
    return out

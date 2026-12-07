"""First-run setup: ``python -m cloudpeak setup`` takes a fresh install to a panel with data.

It runs, in order and with progress output, what used to be five separate commands spread over the
README (two of them not mentioned among the install steps at all):

  1. the set's static data                    (``sync``)             names, costs, traits, items, augments
  2. TFT Academy's tier lists                  (``sheets import``)    expert letters, comps and their augments
  3. MetaTFT statistics                        (``stats --sync``)     comps, unit / item placements
  4. Blitz comp guides                         (``blitz``)            level-up stages, rolling gold, positions
  5. op.gg's 合奏 statistics                    (``collab``)           the 合奏 groups, each one's placements
  6. item / augment icons and champion portraits (``icons sync``)     what the screen readers compare with

Every step leaves what is on disk untouched when it fails, says so, names the command that retries it
alone, and the next step still runs (all but the first need only the static data). A step that got only
a part (some icon files did not download) has not succeeded either. Running it again
refreshes: files already there are kept (icons) or replaced by a newer copy (everything else).
The exit status is 0 when every step succeeded.

``python -m cloudpeak setup --check-channel`` fetches none of this: it asks MetaTFT which set its ranked queue
and its PBE queue serve now and says which channel (``set.channel`` / ``--channel``) that means for the set
(``check_channel``). A new set is on the PBE queue first; the ranked queue changes to it some time after the
set goes live, not on a date known beforehand.
"""

from __future__ import annotations

import argparse
import time
from dataclasses import dataclass, field
from typing import Any, Callable

Say = Callable[[str], None]
PYTHON = ".venv\\Scripts\\python.exe"  # how the README and the .bat files run the tool: shown in every hint


@dataclass
class Context:
    cfg: dict[str, Any]
    set_key: str
    channel: str
    force: bool = False
    say: Say = print
    setdata: Any = None  # the static data: synced by the first step, else what is on disk
    metatft_comps: list[dict[str, Any]] | None = None  # for linking the Blitz comps

    def sub(self, msg: str) -> None:
        """A line of a step's own progress, under the step's heading."""
        self.say("    " + str(msg).strip())


@dataclass
class Step:
    key: str
    title: str
    run: Callable[[Context], str]  # returns one line saying what is now on disk
    retry: str  # the command that runs this step alone
    needs_setdata: bool = True


@dataclass
class Result:
    key: str
    title: str
    ok: bool
    seconds: float
    text: str
    retry: str = ""
    skipped: bool = field(default=False)


def _setdata(ctx: Context) -> str:
    from .setdata import save_setdata, sync_setdata

    data = sync_setdata(ctx.set_key, channel=ctx.channel, locales=tuple(ctx.cfg["set"]["locales"]), log=ctx.sub)
    save_setdata(data)
    ctx.setdata = data
    return (f"第 {data.set_key} 赛季 {data.set_name}（{data.patch}）：{len(data.champions)} 个棋子，{len(data.augments)} 个海克斯，"
            f"{len(data.items)} 件装备，{len(data.traits)} 个羁绊")


def _sheets(ctx: Context) -> str:
    from .importers import import_academy, mark_checked

    res = import_academy(ctx.setdata, log=ctx.sub)
    mark_checked(ctx.set_key, res)  # live's periodic refresh counts from now
    return f"阵容 {res['comps']} 套，海克斯评级 {res['rated']} 个（TFT Academy 更新于 {res['academy_updated'] or '未知'}）"


def _metatft(ctx: Context) -> str:
    from .extstats import Fetcher, sync_metatft
    from .stats import StatsDB

    db = StatsDB()
    try:
        res = sync_metatft(ctx.setdata, db, Fetcher(max_age_s=float(ctx.cfg["ext"]["refresh_hours"] or 6) * 3600), force=ctx.force, log=ctx.sub)
    finally:
        db.close()
    ctx.metatft_comps = res["bundle"]["comps"]
    counts = res["counts"]
    return f"阵容 {counts.get('comp', 0)} 套，棋子 {counts.get('unit', 0)} 行，装备 {counts.get('item', 0)} 行（这次发了 {counts.get('requests', 0)} 个请求）"


def _blitz(ctx: Context) -> str:
    from .blitz import sync_blitz
    from .extstats import load_bundle

    comps = ctx.metatft_comps if ctx.metatft_comps is not None else (load_bundle(ctx.set_key) or {}).get("comps")
    bundle = sync_blitz(ctx.setdata, ctx.cfg.get("blitz") or {}, metatft_comps=comps, log=ctx.sub)
    return f"阵容 {len(bundle['comps'])} 套（{bundle['query'].get('patch')}），{bundle['metatft_linked']} 套对上了 MetaTFT 阵容"


def _collab(ctx: Context) -> str:
    from .collab import sync_collab

    bundle = sync_collab(ctx.setdata, log=ctx.sub)
    c = bundle.get("check") or {}
    same = "，和自带名单一致" if not c.get("missing") and not c.get("added") else f"，和自带名单不一致（少 {c.get('missing')}，多 {c.get('added')}）"
    return f"合奏 {len(bundle['groups'])} 组（{bundle.get('patch') or '版本未知'}，op.gg 统计于 {bundle.get('updated') or '未知'}）{same}"


class Incomplete(Exception):
    """A step that fetched only a part of what it should have; the message is written for the player."""


def _icons(ctx: Context) -> str:
    from .vision import SYNC_KINDS, lacking, lacking_text, sync_icons

    index = sync_icons(ctx.set_key, ctx.channel, log=ctx.sub)
    have = "，".join(f"{kind} {len(index.get(kind) or {})}" for kind in SYNC_KINDS)
    short = lacking(index)
    if short:  # the listing answered, some files did not: not "done", and the retry fetches only those
        raise Incomplete(f"有 {sum(short.values())} 个图标没下到（{lacking_text(short)}），下到的：{have}。重试只补没下到的")
    return have


STEPS: tuple[Step, ...] = (
    Step("setdata", "赛季静态数据（棋子、羁绊、装备、海克斯的名字和数值）", _setdata, "sync", needs_setdata=False),
    Step("sheets", "TFT Academy 专家榜单（海克斯评级、阵容）", _sheets, "sheets import"),
    Step("metatft", "MetaTFT 统计（热门阵容、棋子和装备的名次；每个棋子一个请求，约两三分钟）", _metatft, "stats --sync"),
    Step("blitz", "Blitz 阵容攻略（升级节奏、搜牌金币、站位）", _blitz, "blitz"),
    Step("collab", "op.gg 合奏统计（每局合奏组的名次、常带的弈子）", _collab, "collab"),
    Step("icons", "装备 / 海克斯图标和英雄头像（读屏比对和面板显示用，约 20 MB）", _icons, "icons sync"),
)


def _why(exc: BaseException) -> str:
    from .blitz import BlitzError
    from .collab import CollabError
    from .extstats import ExtError
    from .setdata import SyncError

    if isinstance(exc, (SyncError, ExtError, BlitzError, CollabError, Incomplete)):  # written for the player already
        return str(exc)
    import sqlite3

    if isinstance(exc, sqlite3.OperationalError):  # a running panel is writing data/stats.db
        return f"统计库被占用（面板正在运行并写入？）稍后再试：{exc}"
    return f"{type(exc).__name__}: {exc}"


def run_setup(cfg: dict[str, Any], set_key: str, channel: str, *, force: bool = False, say: Say = print,
              steps: tuple[Step, ...] = STEPS, setdata: Any = None) -> list[Result]:
    """Run every step; never raises for a failed step (Ctrl+C still ends it). Returns one Result a step.
    ``setdata``: the static data the steps start with (the app's retry of the steps that failed, without the first
    one, passes the copy on disk); the first step replaces it."""
    ctx = Context(cfg=cfg, set_key=str(set_key), channel=channel, force=force, say=say, setdata=setdata)
    results: list[Result] = []
    for i, step in enumerate(steps, 1):
        retry = f"{PYTHON} -m cloudpeak {step.retry} --set {set_key}"
        say(f"[{i}/{len(steps)}] {step.title} …")
        if step.needs_setdata and ctx.setdata is None:
            results.append(Result(step.key, step.title, False, 0.0, "没有静态数据，这一步没做", retry, skipped=True))
            say("    跳过：没有静态数据（第 1 步没成功，本机也没有上一次的）")
            continue
        t0 = time.monotonic()
        try:
            text, ok = step.run(ctx), True
        except Exception as exc:  # the network, a source that changed shape, a locked file: say it and go on
            text, ok = _why(exc), False
        secs = time.monotonic() - t0
        results.append(Result(step.key, step.title, ok, secs, text, "" if ok else retry))
        say(f"    {'完成' if ok else '没成功'}（{secs:.0f} 秒）：{text}")
        if not ok:
            if step.key == "setdata":
                from .setdata import load_setdata

                try:
                    ctx.setdata = load_setdata(ctx.set_key)
                except Exception:
                    ctx.setdata = None
                if ctx.setdata is not None:
                    say(f"    沿用本机已有的静态数据（{ctx.setdata.patch}）")
            say(f"    之后可以单独重试：{retry}")
    return results


def summary(results: list[Result], seconds: float) -> list[str]:
    """The closing lines: what is ready, what is not and how to retry it, and what to do next."""
    bad = [r for r in results if not r.ok]
    lines = [""]
    if not bad:
        lines.append(f"都取好了（{seconds:.0f} 秒）。下一步：")
        lines.append(f"  开面板：双击 start-panel.bat（等同于 {PYTHON} -m cloudpeak live），进游戏后游戏条会自己出现在游戏上")
        lines.append(f"  不开游戏先看看：{PYTHON} -m cloudpeak demo")
        lines.append(f"  哪里不对：{PYTHON} -m cloudpeak doctor")
    else:
        lines.append(f"{len(results) - len(bad)}/{len(results)} 步完成（{seconds:.0f} 秒），没完成的：")
        for r in bad:
            lines.append(f"  {r.title.split('（')[0]}：{r.text}")
            lines.append(f"    重试：{r.retry}")
        lines.append("面板缺这些数据也能开，对应的那几块会是空的；网络好了再跑一次 setup 即可（已有的图标不会重下）。")
    return lines


QUEUES = (("latest", "排位队列"), ("pbe", "PBE 队列"))  # MetaTFT's two queues, each under the channel that reads it


def check_channel(set_key: str, channel: str, say: Say = print, get: Callable[[str], Any] | None = None) -> int:
    """``setup --check-channel``: the set of the comp data MetaTFT serves now on each of its two queues, and what
    that means for ``channel`` (the one setup would use). It asks what the MetaTFT step asks first and judges it
    the same way (``extstats.queue_set``): a queue serves the set when its comp data is for it and holds a comp.
    Two requests, nothing written. Returns the exit status: 0 when ``channel``'s queue serves ``set_key``, 1 when
    it does not or MetaTFT could not be asked. ``get(path)`` replaces the request (tests)."""
    from .extstats import ExtError, queue_set

    set_key = str(set_key)
    if channel not in dict(QUEUES):
        say(f"通道只能是 pbe 或 latest，现在是 {channel!r}（--channel，或 config.yaml 的 set.channel）。")
        return 1
    say(f"MetaTFT 现在每个队列的阵容数据是第几赛季（要的是第 {set_key} 赛季，现在的通道是 {channel}）：")
    serves: dict[str, bool | None] = {}  # None: could not ask
    for name, label in QUEUES:
        try:
            got, comps = queue_set(name, get)
        except ExtError as exc:
            serves[name] = None
            say(f"  {label}（通道 {name}）：没查到（{exc}）")
            continue
        serves[name] = got in ("", set_key) and comps > 0  # sync_metatft's own rule
        say(f"  {label}（通道 {name}）：{f'第 {got} 赛季' if got else '没写是第几赛季'}，{comps} 套阵容")
    switch = f"在 config.yaml 写 set: {{channel: %s}}，再运行 setup.bat（或 {PYTHON} -m cloudpeak setup）"
    if serves[channel] is None:
        say(f"结论：通道 {channel} 的队列没查到，稍后再试。")
        return 1
    if serves[channel]:
        say(f"结论：通道 {channel} 的队列有第 {set_key} 赛季的数据，现在的设置不用改。")
        if channel == "pbe" and serves["latest"]:
            say(f"  排位队列也已经是第 {set_key} 赛季了：打正式服的话，{switch % 'latest'}。")
        elif channel == "pbe" and serves["latest"] is False:
            say(f"  排位队列还不是第 {set_key} 赛季：它那一行变成第 {set_key} 赛季之后，再把通道换成 latest。")
        return 0
    other = "pbe" if channel == "latest" else "latest"
    if serves[other]:
        say(f"结论：通道 {channel} 的队列没有第 {set_key} 赛季的数据（MetaTFT 统计会同步不到），通道 {other} 的队列有：{switch % other}。")
    elif serves[other] is None:
        say(f"结论：通道 {channel} 的队列没有第 {set_key} 赛季的数据，另一个队列没查到，稍后再试。")
    else:
        say(f"结论：两个队列都没有第 {set_key} 赛季的阵容数据。赛季编号对吗（--set，或 config.yaml 的 set.key）？")
    return 1


def cmd_setup(args: argparse.Namespace) -> None:
    from .cli import _say, _set_key
    from .config import load_config

    cfg = load_config()
    set_key = _set_key(args, cfg)
    channel = args.channel or cfg["set"]["channel"]
    if args.check_channel:
        raise SystemExit(check_channel(set_key, channel, _say))
    _say(f"准备第 {set_key} 赛季的数据（通道 {channel}）：静态数据、专家榜单、MetaTFT 统计、Blitz 阵容、op.gg 合奏统计、图标。"
         "只读取这几个站点的公开数据，不上传任何东西。")
    t0 = time.monotonic()
    results = run_setup(cfg, set_key, channel, force=bool(args.force), say=_say)
    for line in summary(results, time.monotonic() - t0):
        _say(line)
    if any(not r.ok for r in results):
        raise SystemExit(1)


def register(sub: Any, add_set: Callable[[argparse.ArgumentParser], None]) -> None:
    """The ``setup`` sub-command on the CLI's parser."""
    p = sub.add_parser("setup", help="首次安装：一条命令取齐静态数据、专家榜单、MetaTFT / Blitz 阵容、op.gg 合奏统计和图标（可重复运行）")
    add_set(p)
    p.add_argument("--channel", choices=["pbe", "latest"], help="数据通道，默认取 config.yaml")
    p.add_argument("--force", action="store_true", help="MetaTFT 统计忽略缓存，全部重新下载")
    p.add_argument("--check-channel", action="store_true",
                   help="只查 MetaTFT 的排位队列和 PBE 队列现在各是第几赛季、通道该用哪个；不取数据，不写文件")
    p.set_defaults(func=cmd_setup)

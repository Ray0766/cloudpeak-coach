"""Post-game AI coach: answer a question about one finished game with Claude.

The model gets a compact, anonymised summary of the game built from local files
only: the index record (queue, length, placement), every end-of-game write
(eight players' health, a strength number, boards), the purchase / star-up
ledger, and the review's decision points (the shadow call, what the player did,
where they stood in the lobby). Players are "slot N"; no names, no PUUIDs or
their hashes, no Riot IDs, no game id, no file paths.

The API key comes only from the environment variable ``Thesis_ANTHROPIC_API_KEY``
(machine-level, deliberately not the SDK's standard name so it never shadows
other tools' logins) and is passed as ``api_key=``; ``ANTHROPIC_API_KEY`` is
never read or set. The base URL is pinned so a proxy set in ``ANTHROPIC_BASE_URL``
for other tools never receives this key.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .models import SetData
from .scout import board_changes, board_strength, lobby_ranks

KEY_ENV = "Thesis_ANTHROPIC_API_KEY"
# Claude Opus 5.5 (the claude-api skill's default model, read 2026-11-24).
MODEL = "claude-opus-5-5"
# Opus 5.5 defaults to "medium" effort; stated explicitly. A review question over a few thousand tokens of
# game data is a short analysis: "high" would add latency and thinking tokens for little gain. Raise per call.
EFFORT = "medium"
# Non-streaming request: the skill's default ceiling for non-streaming calls (stays under the SDK's HTTP timeout).
MAX_TOKENS = 16000
API_BASE = "https://api.anthropic.com"
# Server-side refusal fallback, on by default for Opus 5.5 per the claude-api skill: a declined request is
# re-run on a fallback model chosen by refusal category, inside the same call.
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = """你是云顶之弈（TFT）教练，帮一位目标大师以上的玩家复盘他打完的一局。用户消息里先给这局的本地记录（JSON），再给问题。

数据口径：
- me_slot 是玩家本人；其他人只用 "slot N" 称呼。
- writes 是客户端结算文件的每次写入：大约在开战和有人出局时写，记录当时场上的棋子、星级、装备和血量；看不到备战席、站位、等级和金币。
- strength 是本工具的启发式数字（费用 × 1.8^(星级-1) × (1+装备加成) 相加），用来排先后，不是胜率。
- ledger 来自客户端日志：买入和升星次数；没有卖出记录，所以份数是上限。
- decisions 是本工具在每回合准备阶段给出的影子建议（规则生成，不一定对）、玩家实际的动作（从 HUD 推断）和玩家自己的标注；lobby 是那一刻玩家在全场的场面/血量名次。

回答要求：
- 只根据数据回答。数据里没有的（对手的海克斯、站位、备战席、具体金币）直接说没有，不要编。
- 用中文，简短直接：先给结论，再给 2–4 条依据（引用阶段、血量、强度名次等具体数字），最后给下一局能照做的一两条建议。
- 面板按纯文本显示：不要用 Markdown 符号（星号、井号、表格），分点用「1.」「-」开头的普通行。
- 不要复述整份数据。"""


class CoachError(RuntimeError):
    pass


# ------------------------------------------------------------------ context


def _unit_text(u: dict[str, Any], champs: dict[str, Any], items: dict[str, Any]) -> str:
    ch = champs.get(u.get("id"))
    name = ch.name() if ch is not None else str(u.get("id"))
    star = u.get("star") if isinstance(u.get("star"), int) else 1
    its = [items[i].name() if i in items else str(i) for i in u.get("items") or []]
    return f"{name}{star}★" + (f"[{'/'.join(its)}]" if its else "")


def _board(units: Any, champs: dict[str, Any], items: dict[str, Any]) -> list[str]:
    return [_unit_text(u, champs, items) for u in units or [] if isinstance(u, dict)]


def build_context(
    game: dict[str, Any] | None,
    snapshots: list[dict[str, Any]] | None,
    ledger: dict[str, Any] | None,
    points: list[dict[str, Any]] | None,
    setdata: SetData | None,
    offers: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A compact, anonymised summary of one game for the model.

    ``game``: the index record (``GameRecorder.games()`` row); ``snapshots``: ``review.load_snapshots`` records;
    ``ledger``: ``review.load_ledger``; ``points``: the review payload's decision points for this game
    (``build_review(...)["games"][i]["points"]``); ``offers``: that game's augment offers."""
    champs = setdata.champion_by_id() if setdata is not None else {}
    items = setdata.item_by_id() if setdata is not None else {}
    game = game or {}
    snaps = [s for s in snapshots or [] if isinstance(s, dict) and isinstance(s.get("players"), list)]

    def label(slot: Any) -> str:
        return f"slot {slot}"

    me_slot = None
    for s in snaps:
        me = next((p for p in s["players"] if isinstance(p, dict) and p.get("me")), None)
        if me is not None:
            me_slot = me.get("slot")
    writes = []
    prev_by_slot: dict[Any, list[dict[str, Any]]] = {}
    for s in snaps:
        players = [p for p in s["players"] if isinstance(p, dict)]
        ranks = lobby_ranks(players, setdata)
        row: dict[str, Any] = {
            "stage": s.get("stage"),
            "game_time_s": s.get("length_s"),
            "alive": s.get("alive"),
            "hp": {label(p.get("slot")): p.get("health") for p in players},
            "strength": {label(p.get("slot")): ranks[p.get("slot")]["strength"] for p in players},
        }
        me = next((p for p in players if p.get("me")), None)
        if me is not None:
            r = ranks[me.get("slot")]
            row["me_rank"] = {"strength": r["strength_rank"], "hp": r["hp_rank"], "of": sum(1 for p in players if p.get("alive"))}
            row["my_board"] = _board(me.get("units"), champs, items)
        rolled = {}
        for p in players:
            prev = prev_by_slot.get(p.get("slot"))
            if prev is not None:
                ch = board_changes(prev, p.get("units"), setdata)
                ups = [f"{x['name']}{x['from']}→{x['to']}★" for x in ch["star_ups"]]
                if ups:
                    rolled[label(p.get("slot"))] = ups
            prev_by_slot[p.get("slot")] = [u for u in p.get("units") or [] if isinstance(u, dict)]
        if rolled:
            row["star_ups_since_last_write"] = rolled
        writes.append(row)
    final = []
    if snaps:
        last_players = [p for p in snaps[-1]["players"] if isinstance(p, dict)]
        for p in sorted(last_players, key=lambda p: p.get("standing") if isinstance(p.get("standing"), int) else 9):
            final.append(
                {
                    "slot": label(p.get("slot")),
                    "standing": p.get("standing"),
                    "alive": bool(p.get("alive")),
                    "hp": p.get("health"),
                    "strength": board_strength(p.get("units"), setdata),
                    "board": _board(p.get("units"), champs, items),
                }
            )
    led = None
    if ledger:
        units = ledger.get("units") or {}
        led = {
            "totals": ledger.get("totals"),
            "screens": ledger.get("screens"),
            "units": {
                (champs[u].name() if u in champs else u): {k: v for k, v in (c or {}).items() if k in ("bought", "star2", "star3")}
                for u, c in sorted(units.items(), key=lambda kv: -int((kv[1] or {}).get("bought") or 0))
            },
        }
    decisions = []
    for p in points or []:
        d = {k: p.get(k) for k in ("stage", "gold", "level", "hp", "call", "reasons", "action", "agree", "mark", "shown")}
        if p.get("lobby"):
            d["lobby"] = {k: p["lobby"].get(k) for k in ("alive", "strength_rank", "hp_rank", "health")}
        decisions.append({k: v for k, v in d.items() if v not in (None, [], "")})
    ctx: dict[str, Any] = {
        "game": {
            k: game.get(k)
            for k in ("queue", "ranked", "set", "length_s", "placement", "placement_range", "placement_note", "players")
            if game.get(k) is not None
        },
        "me_slot": label(me_slot) if me_slot is not None else None,
        "writes": writes,
        "final_boards": final,
        "ledger": led,
        "decisions": decisions,
        "augment_offers": [[str(o) for o in (x.get("options") or []) if o] for x in offers or [] if isinstance(x, dict)],
        "missing": [
            m
            for m, gone in (
                ("没有结算文件写入（看不到其他人的棋盘和血量）", not snaps),
                ("没有买入/升星账本", not ledger),
                ("没有决策点记录（live 没开或没读到 HUD）", not points),
            )
            if gone
        ],
    }
    check_anonymous(ctx, game, snaps)
    return ctx


_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def check_anonymous(ctx: dict[str, Any], game: dict[str, Any] | None, snapshots: list[dict[str, Any]] | None) -> None:
    """Raise CoachError if the context carries the game id, a Riot ID, a player key or a PUUID.

    Player names are kept out by construction (no name field is ever copied); they are not searched for
    here because a game name can equal a unit or item name."""
    text = context_text(ctx)
    bad = []
    if _UUID.search(text):
        bad.append("PUUID")
    gid = str((game or {}).get("game_id") or "")
    if len(gid) >= 6 and gid in text:
        bad.append("game id")
    rid = str((game or {}).get("riot_id") or "")
    if rid and rid in text:
        bad.append("Riot ID")
    for s in snapshots or []:
        for p in s.get("players") or []:
            key = str((p or {}).get("key") or "")
            if len(key) >= 8 and key in text:
                bad.append("player key")
                break
    if bad:
        raise CoachError("上下文里混进了身份信息：" + "、".join(sorted(set(bad))))


def context_text(ctx: dict[str, Any]) -> str:
    """Deterministic JSON (sorted keys) so repeated questions about one game hit the prompt cache."""
    return json.dumps(ctx, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def context_for_game(
    game_id: Any,
    setdata: SetData | None,
    *,
    games_dir: Path | None = None,
    timeline_dir: Path | None = None,
    marks_path: Path | None = None,
    alias: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Loader: read one game's files (index, snapshots or the final file, ledger, review points) and build the context."""
    from . import review

    games_dir = Path(games_dir) if games_dir is not None else review.GAMES_DIR
    data = review.load_review(
        setdata,
        timeline_dir=Path(timeline_dir) if timeline_dir is not None else review.TIMELINE_DIR,
        games_dir=games_dir,
        marks_path=Path(marks_path) if marks_path is not None else review.MARKS_PATH,
        alias=alias,
    )
    from .games import GameRecorder

    record = next((g for g in GameRecorder(out_dir=games_dir).games() if str(g.get("game_id")) == str(game_id)), None)
    if record is None:
        raise CoachError("找不到这局的记录")
    block = next((g for g in data["games"] if g["id"] == str(game_id)), None)
    snaps = review.load_snapshots(game_id, games_dir)
    if not snaps and record.get("final_board"):
        one = review.final_file_snapshot(record, games_dir, alias)
        snaps = [one] if one else []
    return build_context(
        record,
        snaps,
        review.load_ledger(game_id, games_dir, alias),
        block["points"] if block else [],
        setdata,
        block["offers"] if block else [],
    )


# --------------------------------------------------------------------- ask


NO_SDK = ("没有安装 anthropic 这个包：AI 教练是可选功能，面板的其余部分不需要它。要用的话运行 "
          r".venv\Scripts\python.exe -m pip install -r requirements-coach.txt 后重启面板")


def _sdk() -> Any:
    """The ``anthropic`` package, or None when it is not installed (it is an optional extra: only this
    module uses it, and only when a question is asked)."""
    try:
        import anthropic
    except ImportError:
        return None
    return anthropic


def _client() -> Any:
    key = os.environ.get(KEY_ENV)
    if not key:
        return None
    return _sdk().Anthropic(api_key=key, base_url=API_BASE)


def ask(
    question: str,
    context: dict[str, Any],
    *,
    client: Any = None,
    history: list[tuple[str, str]] | None = None,
    model: str = MODEL,
    effort: str = EFFORT,
    max_tokens: int = MAX_TOKENS,
) -> dict[str, Any]:
    """Answer one question about the game in ``context``.

    Returns {ok: True, answer, model, stop_reason, truncated, usage} or {ok: False, error (Chinese)}.
    ``history``: earlier (question, answer) pairs of the same conversation. ``client``: an Anthropic
    client (tests pass a fake); by default one is built from ``Thesis_ANTHROPIC_API_KEY``."""
    question = (question or "").strip()
    if not question:
        return {"ok": False, "error": "问题是空的"}
    anthropic = _sdk()
    if anthropic is None:
        return {"ok": False, "error": NO_SDK}
    if client is None:
        client = _client()
        if client is None:
            return {
                "ok": False,
                "error": f"没有找到环境变量 {KEY_ENV}：AI 教练要用你自己的 Anthropic API 密钥。"
                "把它设成机器级环境变量后重启面板（不会去读 ANTHROPIC_API_KEY）",
            }

    turns = list(history or []) + [(question, None)]
    messages: list[dict[str, Any]] = []
    for i, (q, a) in enumerate(turns):
        content: list[dict[str, Any]] = []
        if i == 0:
            # the game data is the same for every question about this game: cache it
            content.append({"type": "text", "text": "这一局的记录：\n" + context_text(context), "cache_control": {"type": "ephemeral"}})
        content.append({"type": "text", "text": "问题：" + q})
        messages.append({"role": "user", "content": content})
        if a is not None:
            messages.append({"role": "assistant", "content": a})
    try:
        resp = client.beta.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=SYSTEM_PROMPT,
            messages=messages,
            output_config={"effort": effort},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
    except anthropic.AuthenticationError:
        return {"ok": False, "error": f"API 密钥无效或已停用（{KEY_ENV}）"}
    except anthropic.PermissionDeniedError:
        return {"ok": False, "error": f"这个密钥没有权限使用 {model}"}
    except anthropic.NotFoundError:
        return {"ok": False, "error": f"模型 {model} 不存在或这个账号用不了"}
    except anthropic.RateLimitError:
        return {"ok": False, "error": "请求太频繁或额度用完了，稍后再试"}
    except anthropic.BadRequestError as exc:
        return {"ok": False, "error": f"请求被拒：{str(getattr(exc, 'message', exc))[:200]}"}
    except anthropic.APIStatusError as exc:
        return {"ok": False, "error": f"Anthropic 服务出错（HTTP {exc.status_code}），稍后再试"}
    except anthropic.APIConnectionError:
        return {"ok": False, "error": "连不上 Anthropic（网络或代理问题）"}
    stop = getattr(resp, "stop_reason", None)
    if stop == "refusal":
        return {"ok": False, "error": "模型拒绝回答这个问题（安全策略），换个问法试试", "model": getattr(resp, "model", model)}
    text = "".join(getattr(b, "text", "") for b in getattr(resp, "content", None) or [] if getattr(b, "type", None) == "text").strip()
    usage = getattr(resp, "usage", None)
    return {
        "ok": bool(text),
        "answer": text,
        "error": None if text else "模型没有给出文字回答",
        "model": getattr(resp, "model", model),
        "stop_reason": stop,
        "truncated": stop == "max_tokens",
        "usage": {
            k: getattr(usage, k, None)
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        }
        if usage is not None
        else None,
    }

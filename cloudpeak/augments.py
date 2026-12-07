"""Advice for the augment selection screen, and the record of which card was taken.

``augments_state`` (the panel function, pure) turns the offer on screen into:

* the TFT Academy letter for THIS augment round (2-1 / 3-2 / 4-2), falling back to the
  overall letter, plus the round's rarity;
* a composite score per card: the letter folded into an expected-placement offset
  (``LETTER_OFFSET``) plus comp-fit terms (the augment's trait in the target comp or on the
  board, the target comp's own augment lists and MetaTFT in-comp letters checked against the
  guide's title, hero augment unit in the comp or its carry), plus a standing term: each card
  has a strength class from the set data (``classify_augment``: tempo / greed / mixed ...) and
  the player's standing (``strength_state``: HP and losses left, board strength rank in the
  lobby, streak) shifts tempo and greed cards (``STRENGTH_TABLE``, a heuristic). Lower is
  better. The best card is flagged as the pick with a one-line reason;
* per-slot reroll advice: each card against the average score of a random card of the same
  rarity that can show up at this round (``Augment.rounds``), with the rerolls left per slot
  from ``detect.OfferSlots``;
* hero augments (``*_HeroAugment``): the unit, the comps that carry it and its items.

Scores are not measured placements: no free source publishes augment placements since Riot
removed augments from match data in patch 14.23 (see extstats.py:13-14). Every number names
where it comes from.

``AugmentPicks`` keeps, per game, which card of which selection the player took (fed by a
log/screen signal or a panel click) in logs/games/<game_id>.augments.json and hands the picks
to ``StatsDB.add_augment_pick`` when the game ends.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .config import DATA_DIR, LOGS_DIR
from .detect import REROLLS_PER_SLOT
from .models import Augment, AugmentMatch, AugmentNote, Offer, SetData, Sheets

# ----------------------------------------------------------------- constants

# Letter -> expected placement offset (negative = better). The fixed mapping MetaTFT's Augment
# Assistant uses: the numbers are written into its site's code (read 2026-11-24). It stands in for measured
# placements per augment, which no free source publishes (Riot's match data has had no augments since
# patch 14.23); approved by the player.
LETTER_OFFSET = {"S": -0.3, "A": -0.15, "B": 0.0, "C": 0.15, "D": 0.3}
# Augment rounds when the set data has no ``rounds`` at all (Set 19 setdata.json: every round
# listed is one of these three).
AUGMENT_STAGES = ("2-1", "3-2", "4-2")
TIER_NAMES = {"silver": "白银", "gold": "黄金", "prismatic": "棱彩"}  # display only

# Comp fit. One letter step is 0.15, so a fit term moves a card by about one letter:
# a letter is an average over every player who takes the augment; one whose trait / unit is in
# the comp you are playing is worth more to you than that average, one that is not worth less.
FIT_TRAIT_IN_TARGET = -0.15  # an associated trait of the augment is active in the target comp
FIT_TRAIT_ON_BOARD = -0.10  # no target comp; the trait is active on your board (smaller: the board can still change)
FIT_TRAIT_MISSING = 0.15  # target comp set; the trait is neither in it nor active on the board
# MetaTFT in-comp letter, at full weight (was 0.5). The letters come from MetaTFT's comp guides
# (data/ext/metatft/comp-augment-tiers-pbe.json: each cluster carries the guide's ``source_title``, e.g.
# "EZREAL > Encore > Lvl 6 reroll", and S/A letters for a few augments). They are the same kind of
# evidence as the general letter (an editor's letter), only about the comp you are playing, so they
# are not discounted below it. A guide counts only when its title names the comp's carry or trait
# (``guide_fit``): on 2026-11-26, 2 of 14 guides were hung on a comp they do not name
# (cluster 429032 "Illbeats / Draven" carries "KAI'SA > K/DA").
COMP_TIER_WEIGHT = 1.0
BLITZ_LIST_BONUS = -0.10  # listed among the target comp's top augments on Blitz (Blitz does not say if they are
#                            ranked by pick count or by placement, so less than a letter step)
ACADEMY_LIST_BONUS = -0.10  # listed in the target comp's augments in TFT Academy's comp guide (comps.yaml)
# a comp locked or pinned (the player chose it): its listed augments, any round's version, more than a letter step and
# less than two (Ray 2026-11-30: 根据定阵也得推荐对应海克斯 - a listed B above a generic A, not above an S)
CHOSEN_LIST_BONUS = -0.20
# one augment's versions across the rounds share a family: 英勇福袋 / + / ++ (DA_HeroicGrabBag, ...Plus, ...PlusPlus),
# 天神祝福 I / II / III - the id without its trailing Plus / roman numeral (matcher.family_key keeps "+" apart, for OCR)
AUG_FAMILY_RE = re.compile(r"(?:Plus)+$|_?(?:IV|I{1,3})$")


def augment_family(aid: Any) -> str:
    """An augment's family across the rounds' versions (``AUG_FAMILY_RE``)."""
    return AUG_FAMILY_RE.sub("", str(aid or ""))


def listed_in(aid: Any, listed: Iterable[Any]) -> Any:
    """The id of ``listed`` that is ``aid`` or another round's version of it (``augment_family``), None for none."""
    ids = [str(x) for x in listed or []]
    if str(aid) in ids:
        return str(aid)
    fam = augment_family(aid)
    return next((x for x in ids if augment_family(x) == fam), None)
HERO_IN_TARGET = -0.15  # hero augment whose unit is in the target comp (not its carry)
# Hero augment whose unit is a carry of the target (Blitz carry_units, a champion in the MetaTFT name, an
# Academy unit with role carry): two letter steps, as a comp-guide S. A hero augment is built around its
# unit; on the comp's own carry it is the most comp-specific upgrade there is. Hand-set (no placement data).
HERO_CARRY_IN_TARGET = -0.30
HERO_ON_BOARD = -0.05  # hero augment whose unit is on your board (the augment also changes the unit's role)
# All fit terms together move a card by at most three letter steps (was two). Basis: the letter scale
# is S..D = -0.3..+0.3. The fit sources are correlated (all say "this augment belongs to this comp"), so
# they are capped; the cap lets the strongest comp signal (an in-comp S = two steps, plus one more source
# agreeing = one step) turn a B card above a generic S (-0.45 < -0.30) and a C card level with it, never a
# D card. The letter stays the base; a single weak source (a Blitz listing) moves less than one step.
FIT_CAP = 0.45

# Stage tilt by MetaTFT's manual tag (econ / items / combat ...), applied only when a card has no
# letter for this round and falls back to the overall letter. Measured, not assumed: the mean of
# (stage letter offset - overall letter offset) per tag and round over TFT Academy's own letters.
# On 2026-11-24 every tag/round mean was within +-0.015 (n = 3..75), so no tilt is applied today;
# it switches on by itself only if Academy's letters start to move a category by this much:
TILT_MIN = 0.05  # |mean shift| needed (a third of a letter step)
TILT_MIN_SAMPLES = 20  # letters needed for that tag at that round

# Reroll: advise a reroll when the card scores worse than the average random card of its rarity
# at this round by more than this (two thirds of a letter step: smaller gaps are within the noise
# of the letters themselves, most cards are A).
REROLL_MARGIN = 0.10
# A card that is not the pick can be rerolled for free: rerolls are per card and unused ones do
# not carry over (the 3-2 selection of 2026-11-21 closed with 1 left on two cards, the 4-2 one
# opened with 2 on every card), and the pick stays on screen. Such a card is marked "free" when
# the expected improvement of the screen's best score from one reroll is at least this much.
FREE_GAIN_MIN = 0.01
PICK_CLOSE = 0.05  # a pick ahead of the runner-up by less than this is called close

# ----------------------------------------------------- strength classes (heuristic)
# What an augment pays with, from the set data alone (client tags, MetaTFT's manual tags, the
# zh_cn description), so the player's standing can tilt the choice (see ``strength_state``):
#   tempo  - power now: combat stats from the next fight, items / units / XP granted now
#   econ   - only resources now (gold, rerolls, item removers / reforgers, a dice roll or coin flip that
#            pays them): the power depends on how they are spent (no strength term)
#   greed  - the payoff comes later: interest, "after N rounds", "at level 9", every round for the
#            rest of the game, growth over time (MetaTFT "scaling"); also with resources now beside it
#   mixed  - a real grant now (not resources only) and a payoff later
#   trait / hero / random - judged by the comp fit, not by standing (no strength term)
#   other  - nothing above recognised (no strength term)
# Description markers of a delayed payoff (each one seen in Set 19 descriptions on 2026-11-26):
DELAYED_RE = re.compile(
    r"利息|\d+\s*(?:个|场)?\s*(?:玩家对战|玩家战斗|战斗)?\s*回合\s*之?后|\d+\s*场\s*玩家对战\s*之?后|在(?:阶段)?\s*\d-\d"
    r"|阶段开始时|每回合|每个回合|剩余游戏|持续至本局|到达\s*\d+\s*级|升级时|接下来的\s*\d+\s*个回合|每过"
    r"|下\s*\d+\s*次|接下来\s*\d+\s*次|淘汰后|每当|每场\s*玩家(?:对战|战斗)"
)
# "现在" marks a grant now only as 现在以及 / 现在获得 ("你现在赢得或输掉对战后，..." is a standing rule);
# 永久变形为 changes the board's units when the card is taken (变形重组器)
IMMEDIATE_RE = re.compile(r"立刻|立即|现在(?:以及|获得)|永久变形为")
# A sentence starting so grants or rolls now, unconditionally: a grant, a shop, a roll, a coin's outcome
# (the coin is flipped now), a choice of items ("从5件光明武器中选择1件", "选择一个生成金币的神器").
IMMEDIATE_START_RE = re.compile(r"^(?:获得|开启|投掷|抛掷|如果硬币(?:正面|反面)朝上|(?:(?:从|在)\s*\d+\s*(?:件|个)\S*?中)?选择)")
# Resources granted now (each seen in Set 19 descriptions on 2026-11-26): gold, rerolls, item removers and
# reforgers, a gold-making artifact, a dice roll or coin flip and its points. A now-sentence that holds
# nothing else (after these, the delayed markers and the filler words are taken out) is a resource grant.
RESOURCE_RE = re.compile(
    r"\d+\s*金币|与点数相等的金币|\d+\s*次(?:免费)?(?:商店)?刷新|\d+\s*个【[^】]*(?:拆卸器|重铸器)】|生成金币的神器"
    r"|(?:投掷|抛掷)\s*\S{0,3}?(?:骰子|硬币)|基于\S*?点数获得奖励"
)
FILLER_RE = re.compile(r"[，、,\s]|立刻|立即|现在|以及|然后|并且|并|和|额外|再|又|获得|提供|选择|一个|在|每个?|时间内|开始时|时"
                       r"|如果硬币(?:正面|反面)朝上")
# Not a payoff: giving up interest (a cost) and the client's definition of interest
COST_RE = re.compile(r"你?不再获得利息[，,]?(?:但)?|^利息是.*")
# "...并在1个回合后再获得1件" lands next round, before the board is tested much: a delay of this many
# rounds or fewer still counts as now (the smith augments: one item now, one the next round).
NEAR_ROUNDS = 1
NEAR_RE = re.compile(r"(\d+)\s*个?回合后")
# A grant of this much gold or less beside a delayed effect is a sweetener (two rerolls), not what the
# augment is for: in Set 19 the gold added to delayed augments is 1-5 (资本利得 1/3, 花到上头 3, 物尽其用 3/4).
SWEETENER_GOLD = 5
CAPTION_RE = re.compile(r"(19|20)\d\d\s*【|全球总决赛|公开赛")  # the esports caption some cards carry
CLASS_NAMES = {"tempo": "即战力", "greed": "后期收益", "mixed": "即战力+后期", "econ": "经济", "trait": "羁绊", "hero": "英雄",
               "random": "随机", "other": "其他"}

# Standing -> score shift per class (heuristic, hand-set; ``strength_state`` decides the standing).
# STRENGTH_STEP is half a letter step. In danger (econ.pressure all-in: two losses or fewer left) a
# delayed payoff may never arrive, so tempo and greed move one full letter each way (a two-letter
# swing between them: an A tempo card then beats an S greed card); tight moves them half a letter
# each way; ahead (HP safe and a top board or a streak) lets greed gain half a letter and leaves tempo
# alone. A mixed card is half tempo, half greed: the average of the two. Classes without a shift
# (trait, hero, random, other) are left to the comp fit. These do not count toward FIT_CAP.
STRENGTH_STEP = 0.075


def strength_table(step: float) -> dict[str, dict[str, float]]:
    """The standing shifts for one step size (``STRENGTH_STEP``; config.yaml weights.augments can set it)."""
    return {
        "danger": {"tempo": -2 * step, "greed": 2 * step, "mixed": 0.0},
        "tight": {"tempo": -step, "greed": step, "mixed": 0.0},
        "normal": {},
        "ahead": {"greed": -step, "mixed": -step / 2},
    }


STRENGTH_TABLE = strength_table(STRENGTH_STEP)
STREAK_RUN = 3  # a streak this long pays streak gold (econ.STREAK_GOLD starts at 3)
# The board's lobby rank counts only from this round on, both ways: a bottom board makes you "tight", a top
# board "ahead". Stage-2 boards are 3-4 units and change every round (a weak one at full HP is a lose-streak
# start); a top one counted at 2-1 made a test game of 2026-11-26 "ahead" with 3 units and 8 players at 100.
STRENGTH_WEAK_FROM = (3, 1)
# Never "ahead" with the HP of the lobby's bottom this-many living players (the lead's rule, heuristic: a
# lose streak at the lobby's lowest HP read as ahead in a real game, which then went 71 -> out at 4-5)
AHEAD_HP_BOTTOM = 2
STATE_NAMES = {"danger": "危险", "tight": "吃紧", "normal": "正常", "ahead": "有余裕"}
STATE_HINT = {
    "danger": "优先即战力，后期收益类可能来不及兑现",
    "tight": "即战力略优先，少拿后期收益类",
    "normal": "不按局势调整，看字母和阵容契合",
    "ahead": "血量和场面允许贪：后期收益类略加分",
}
def strength_table_text(table: dict[str, dict[str, float]]) -> list[dict[str, Any]]:
    return [{"state": s, "name": STATE_NAMES[s], "hint": STATE_HINT[s],
             "shift": {CLASS_NAMES[c]: round(v, 3) for c, v in table[s].items() if v}}
            for s in ("danger", "tight", "normal", "ahead")]


STRENGTH_TABLE_TEXT = strength_table_text(STRENGTH_TABLE)


def set_strength_step(step: float) -> None:
    """Use another ``STRENGTH_STEP`` (``config.apply_weights``): the table and its text follow."""
    global STRENGTH_STEP, STRENGTH_TABLE, STRENGTH_TABLE_TEXT
    STRENGTH_STEP = float(step)
    STRENGTH_TABLE = strength_table(STRENGTH_STEP)
    STRENGTH_TABLE_TEXT = strength_table_text(STRENGTH_TABLE)
STRENGTH_NOTE = "局势调整是启发式（手定规则，不是统计）：危险/吃紧时即战力加分、后期收益减分，有余裕时后期收益加分；只给金币、刷新、拆卸器、骰子的经济类不调整；海克斯分类按客户端标签、MetaTFT 分类和描述关键词"
LINK_MIN = 0.5  # shared units / larger comp size to treat two comps as the same (as blitz.METATFT_LINK_MIN, blitz.py:44)
HERO_COMPS_MAX = 3  # comps listed per source on a hero augment card
HERO_MIN_BUILD_GAMES = 200  # MetaTFT build sample needed to show it (as recommend.comp_view's min_build_games)

# Who says which card was taken. A higher number wins when two signals disagree for one selection.
PICK_PRIORITY = {"log": 3, "panel": 2, "screen": 1}
PICKS_DIR = LOGS_DIR / "games"

NOTE_OFFSET = "合成分是名次偏移的估计（负数更好），由字母和契合项相加，不是实测均名"


# ------------------------------------------------------------------- helpers


def _stage_key(stage: str | None) -> tuple[int, int] | None:
    m = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", str(stage or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def augment_stages(setdata: SetData) -> list[str]:
    """The rounds augments are offered at, from the set data (fallback ``AUGMENT_STAGES``)."""
    found = {r for a in setdata.augments for r in a.rounds if _stage_key(r)}
    return sorted(found or AUGMENT_STAGES, key=lambda s: _stage_key(s) or (99, 99))


def _hud_stage(hud: Any) -> str | None:
    if hud is None:
        return None
    stage = hud.get("stage") if isinstance(hud, dict) else getattr(hud, "stage", None)
    return str(stage) if stage else None


def offer_stage(hud_stage: str | None, card_ids: Iterable[str], setdata: SetData) -> dict[str, Any]:
    """Which augment round this selection is.

    Two independent hints: the HUD stage (read before the screen opened, so usually the round
    before: 3-1 for the 3-2 selection, see logs/timeline/live-20261121-025200.jsonl) mapped to the
    next augment round, and the rounds every card shown can appear at (their intersection).
    """
    augs = setdata.augment_by_id()
    stages = augment_stages(setdata)
    cand: set[str] | None = None
    for aid in card_ids:
        a = augs.get(aid)
        if a is None or not a.rounds:
            continue
        cand = set(a.rounds) if cand is None else cand & set(a.rounds)
    candidates = sorted(cand or [], key=lambda s: _stage_key(s) or (99, 99))
    hk = _stage_key(hud_stage)
    hud_next = next((s for s in stages if hk is not None and (_stage_key(s) or (0, 0)) >= hk), None)
    out = {"value": None, "source": None, "hud": hud_stage, "candidates": candidates, "note": ""}
    if hud_next and (not candidates or hud_next in candidates):
        out.update(value=hud_next, source="hud+rounds" if candidates else "hud")
        if hud_stage != hud_next:
            out["note"] = f"HUD 最后读到 {hud_stage}，取其后的海克斯回合 {hud_next}"
    elif len(candidates) == 1:
        out.update(value=candidates[0], source="rounds", note="按卡面能出现的回合推断" + (f"（HUD 读到 {hud_stage}，对不上）" if hud_stage else ""))
    elif candidates:
        out["note"] = "阶段不确定：卡面可在 " + " / ".join(candidates) + " 出现" + ("，HUD 没读到" if not hud_stage else "")
    else:
        out["note"] = "阶段未知"
    return out


def stage_letter(augment_id: str, stage: str | None, sheets: Sheets | None) -> dict[str, Any]:
    """The TFT Academy letter for this round (``AugmentNote.stages``), else the overall rating."""
    note: AugmentNote | None = sheets.augment_notes.get(augment_id) if sheets else None
    base = {"value": None, "stage": None, "overall": None, "source": None, "fallback": False, "note": ""}
    if note is None:
        return {**base, "note": "TFT Academy 没有这张的评级"}
    src = "academy" if note.source != "user" else "user"
    overall = note.rating if note.rating in LETTER_OFFSET else None
    st = note.stages.get(stage) if stage else None
    if st in LETTER_OFFSET:
        return {**base, "value": st, "stage": stage, "overall": overall, "source": src}
    if overall:
        why = f"没有 {stage} 阶段字母，用总评" if stage else "阶段未知，用总评"
        return {**base, "value": overall, "overall": overall, "source": src, "fallback": True, "note": why}
    return {**base, "note": "TFT Academy 还没评级"}


def stage_tilts(setdata: SetData, sheets: Sheets | None) -> dict[tuple[str, str], float]:
    """Systematic stage shift of TFT Academy's letters per manual tag, only where it is large
    enough (``TILT_MIN``, ``TILT_MIN_SAMPLES``). Used for cards without a letter for the round."""
    if not sheets:
        return {}
    augs = setdata.augment_by_id()
    acc: dict[tuple[str, str], list[float]] = {}
    for aid, note in sheets.augment_notes.items():
        a = augs.get(aid)
        if a is None or note.rating not in LETTER_OFFSET:
            continue
        for st, letter in note.stages.items():
            if letter not in LETTER_OFFSET:
                continue
            for tag in a.manual_tags:
                acc.setdefault((tag, st), []).append(LETTER_OFFSET[letter] - LETTER_OFFSET[note.rating])
    out = {}
    for key, vals in acc.items():
        mean = sum(vals) / len(vals)
        if len(vals) >= TILT_MIN_SAMPLES and abs(mean) >= TILT_MIN:
            out[key] = round(mean, 3)
    return out


def board_traits(units: Iterable[dict[str, Any]] | None, setdata: SetData) -> dict[str, dict[str, int]]:
    """{trait id: {count, tier}} from a board of Units: distinct units per trait, tier = breakpoints reached."""
    champs = setdata.champion_by_id()
    traits = setdata.trait_by_id()
    seen: dict[str, set[str]] = {}
    for u in units or []:
        ch = champs.get(str(u.get("id")))
        if ch is None:
            continue
        for t in ch.traits:
            seen.setdefault(t, set()).add(ch.id)
    out = {}
    for t, ids in seen.items():
        bps = traits[t].breakpoints if t in traits else []
        out[t] = {"count": len(ids), "tier": sum(1 for b in bps if len(ids) >= b) if bps else (1 if ids else 0)}
    return out


def _name_part(key: str, setdata: SetData) -> str:
    return setdata.name_part(key) or key


def comp_title(name_ids: Sequence[str], setdata: SetData, fallback: str = "") -> str:
    """The comp's name from its name ids (units, traits, a hero augment), an id with no name left out (SetData.name_part)."""
    parts = [p for p in (setdata.name_part(k) for k in name_ids or [] if k) if p]
    return " · ".join(parts) or fallback


def _overlap(a: Iterable[str], b: Iterable[str]) -> float:
    sa, sb = set(a), set(b)
    return len(sa & sb) / max(len(sa), len(sb)) if sa and sb else 0.0


def _metatft_trait(entry: str) -> tuple[str, int]:
    """MetaTFT trait strings carry the tier: "DA_Arcanist19_1" -> ("DA_Arcanist19", 1)."""
    head, _, tail = str(entry).rpartition("_")
    return (head, int(tail)) if head and tail.isdigit() else (str(entry), 1)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z]", "", str(text or "").casefold())


def _same_name(a: str, b: str) -> bool:
    """'renata' ~ 'renataglasc', 'bodyguards' ~ 'bodyguard', 'kda' ~ 'kda' (3+ letters, one a prefix of the other)."""
    return len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a))


def parse_comp_guides(doc: Any) -> dict[str, dict[str, Any]]:
    """MetaTFT's comp_augment_tiers document -> {cluster id: {title, distance, tiers {augment id: letter}}}.

    Unlike ``extstats.parse_comp_augment_tiers`` this keeps the guide's title and its distance to the
    cluster, which say whether the guide is really about that comp (``guide_fit``)."""
    out: dict[str, dict[str, Any]] = {}
    results = doc.get("results") if isinstance(doc, dict) else None
    for cid, entry in (results.items() if isinstance(results, dict) else []):
        if not isinstance(entry, dict):
            continue
        tiers = {str(a["id"]): str(a["tier"]).upper() for a in entry.get("augments") or []
                 if isinstance(a, dict) and a.get("id") and a.get("tier")}
        if tiers:
            dist = entry.get("distance")
            out[str(cid)] = {"title": str(entry.get("source_title") or ""), "tiers": tiers,
                             "distance": round(float(dist), 3) if isinstance(dist, (int, float)) else None}
    return out


def load_comp_guides(cache_dir: Path | None = None, queue: str = "pbe") -> dict[str, dict[str, Any]] | None:
    """``parse_comp_guides`` of the cached MetaTFT document (data/ext/metatft/comp-augment-tiers-<queue>.json,
    written by ``extstats.sync_metatft``); None when it is missing or unreadable."""
    base = Path(cache_dir) if cache_dir is not None else DATA_DIR / "ext" / "metatft"
    try:
        doc = json.loads((base / f"comp-augment-tiers-{queue}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return parse_comp_guides(doc) or None


def guide_fit(guide: dict[str, Any], comp: dict[str, Any] | None, setdata: SetData) -> dict[str, Any]:
    """Whether a MetaTFT comp guide is about this MetaTFT comp: its title ("CARRY > Trait > plan") names
    a champion or trait in the comp's name (``name_parts``).

    ``fit``: "named" (counts), "loose" (the guide names a unit that is only somewhere in the comp, or
    nothing in it: MetaTFT hung it on the nearest cluster, it does not count)."""
    title = str(guide.get("title") or "")
    segs = [_norm(s) for s in title.split(">") if _norm(s)]
    named = set((comp or {}).get("name_parts") or [])
    units = set((comp or {}).get("units") or [])
    hits_named, hits_unit = [], []
    for c in setdata.champions:
        en = _norm(c.names.get("en_us", ""))
        if segs and _same_name(segs[0], en):
            (hits_named if c.id in named else hits_unit if c.id in units else []).append(c.name())
    for t in setdata.traits:
        en = _norm(t.names.get("en_us", ""))
        if any(_same_name(s, en) for s in segs[:2]) and t.id in named:
            hits_named.append(t.name())
    fit = "named" if hits_named else "loose"
    if hits_named:
        note = "攻略标题点名了这套的" + "、".join(dict.fromkeys(hits_named))
    elif hits_unit:
        note = "攻略的主C（" + "、".join(dict.fromkeys(hits_unit)) + "）只是这套里的一个棋子，不是阵容名里的：不计"
    else:
        note = "攻略标题点的棋子和羁绊都不在这套阵容名里：不计"
    return {"fit": fit, "title": title, "distance": guide.get("distance"), "note": note}


def comp_letters(mid: Any, bundle: dict[str, Any] | None, comp_guides: dict[str, dict[str, Any]] | None, setdata: SetData,
                 comp: dict[str, Any] | None = None) -> tuple[dict[str, str], dict[str, Any] | None]:
    """MetaTFT's in-comp augment letters of cluster ``mid`` that count, and its guide's ``guide_fit``.

    With ``comp_guides`` (``load_comp_guides``) holding a guide for the cluster: the guide's letters when
    its title names the comp ("named"), none when it does not ("loose": MetaTFT hung another comp's
    guide on the nearest cluster). Otherwise the bundle's ``comp_augment_tiers`` unchecked (fit None).
    ``comp``: the bundle's MetaTFT comp ``mid`` when the caller has it. The comp ranking, the comp card
    and the recommend block take their letters from here, as ``augments_state`` does."""
    if mid is None:
        return {}, None
    mid = str(mid)
    tiers = ((bundle or {}).get("comp_augment_tiers") or {}).get(mid)
    tiers = {str(k): str(v) for k, v in tiers.items()} if isinstance(tiers, dict) else {}
    raw = (comp_guides or {}).get(mid)
    if not raw:
        return tiers, None
    if comp is None:
        comp = next((c for c in (bundle or {}).get("comps") or [] if isinstance(c, dict) and str(c.get("id")) == mid), None)
    fit = guide_fit(raw, comp, setdata)
    return (dict(raw.get("tiers") or tiers) if fit["fit"] == "named" else {}), fit


def _best_overlap(units: Sequence[str], comps: Sequence[dict[str, Any]], get_units: Callable[[dict[str, Any]], Iterable[str]]) -> dict[str, Any] | None:
    if not units or not comps:
        return None
    best = max(comps, key=lambda c: _overlap(units, list(get_units(c))))
    return best if _overlap(units, list(get_units(best))) >= LINK_MIN else None


def target_carries(target: dict[str, Any] | None, setdata: SetData) -> set[str]:
    """Carry units of a resolved target: Blitz ``carry_units``, champions in the MetaTFT comp name,
    TFT Academy units with role carry."""
    if not target or not target.get("found"):
        return set()
    champs = setdata.champion_by_id()
    out = {u for u in (target.get("blitz") or {}).get("carry_units") or [] if isinstance(u, str)}
    out |= {u for u in (target.get("metatft") or {}).get("name_parts") or [] if u in champs}
    a = target.get("academy")
    if a is not None:
        out |= {u.id for u in a.units if u.role == "carry"}
    return out


def resolve_target(
    target_comp_id: str | None,
    bundle: dict[str, Any] | None,
    blitz: dict[str, Any] | None,
    sheets: Sheets | None,
    setdata: SetData,
) -> dict[str, Any] | None:
    """The target comp from any of the three id spaces (Blitz comp id / slug, MetaTFT cluster id,
    TFT Academy comp id), linked to the others where they share units.

    Returns {id, found, source, name, units[], traits{trait id: tier}, blitz, metatft, academy,
    metatft_via} (blitz / metatft / academy are the linked comps or None; ``metatft_via`` says how
    the MetaTFT comp was found: "id", "link" (Blitz's link), "overlap" (shared units), None)."""
    if not target_comp_id:
        return None
    tid = str(target_comp_id)
    b_comps = [c for c in (blitz or {}).get("comps") or [] if isinstance(c, dict)]
    m_comps = [c for c in (bundle or {}).get("comps") or [] if isinstance(c, dict)]
    a_comps = list(sheets.comps) if sheets else []
    b = next((c for c in b_comps if str(c.get("id")) == tid or str(c.get("slug")) == tid), None)
    m = next((c for c in m_comps if str(c.get("id")) == tid), None)
    a = next((c for c in a_comps if c.id == tid), None)
    source = "blitz" if b else "metatft" if m else "academy" if a else None
    if source is None:
        return {"id": tid, "found": False, "source": None, "name": tid, "units": [], "traits": {},
                "blitz": None, "metatft": None, "academy": None, "metatft_via": None}

    def b_units(c: dict[str, Any]) -> list[str]:
        return [u.get("id") for u in c.get("units") or [] if isinstance(u, dict)]

    primary_units = b_units(b) if source == "blitz" else list(m.get("units") or []) if source == "metatft" else [u.id for u in a.units]
    metatft_via = "id" if source == "metatft" else None
    if b is not None and m is None and isinstance(b.get("metatft"), dict):
        m = next((c for c in m_comps if str(c.get("id")) == str(b["metatft"].get("id"))), None)
        metatft_via = "link" if m is not None else None
    if b is not None and m is None:
        # Blitz's link is by MetaTFT cluster id, and MetaTFT renumbers its clusters on a refresh
        # (2026-11-26: every Blitz link said 427xxx while the MetaTFT cache had 429xxx): by shared units then
        m = _best_overlap(b_units(b), m_comps, lambda c: c.get("units") or [])
        metatft_via = "overlap" if m is not None else None
    if m is not None and b is None:
        linked = [c for c in b_comps if isinstance(c.get("metatft"), dict) and str(c["metatft"].get("id")) == str(m.get("id"))]
        b = max(linked, key=lambda c: c["metatft"].get("overlap") or 0, default=None)
        if b is None and source == "metatft":
            b = _best_overlap(primary_units, b_comps, b_units)
    if a is None and a_comps:
        best = max(a_comps, key=lambda c: _overlap(primary_units, [u.id for u in c.units]))
        if _overlap(primary_units, [u.id for u in best.units]) >= LINK_MIN:
            a = best
    if a is not None and source == "academy":
        au = [u.id for u in a.units]
        if b is None and b_comps:
            best_b = max(b_comps, key=lambda c: _overlap(au, [u.get("id") for u in c.get("units") or []]))
            if _overlap(au, [u.get("id") for u in best_b.get("units") or []]) >= LINK_MIN:
                b = best_b
        if m is None and m_comps:
            best_m = max(m_comps, key=lambda c: _overlap(au, c.get("units") or []))
            if _overlap(au, best_m.get("units") or []) >= LINK_MIN:
                m = best_m
                metatft_via = "overlap"
    traits: dict[str, int] = {}
    if b is not None:
        for t in b.get("traits") or []:
            if isinstance(t, dict) and t.get("id") and (t.get("tier") or 0) >= 1:
                traits[t["id"]] = max(traits.get(t["id"], 0), int(t["tier"]))
    if m is not None:
        for entry in m.get("traits") or []:
            tr, tier = _metatft_trait(entry)
            if tier >= 1:
                traits[tr] = max(traits.get(tr, 0), tier)
    for tr, v in board_traits([{"id": u} for u in primary_units], setdata).items():
        if v["tier"] >= 1:
            traits[tr] = max(traits.get(tr, 0), v["tier"])
    if source == "blitz":
        name = comp_title(b.get("name_ids") or [], setdata, str(b.get("slug") or tid))
    elif source == "metatft":
        name = comp_title(m.get("name_parts") or [], setdata, tid)
    else:
        name = a.name or tid
    return {
        "id": tid,
        "found": True,
        "source": source,
        "name": name,
        "units": [u for u in primary_units if u],
        "traits": traits,
        "blitz": b,
        "metatft": m,
        "academy": a,
        "metatft_via": metatft_via if m is not None else None,
    }


def hero_unit(aug: Augment, setdata: SetData) -> str | None:
    """The unit a hero augment is about: DA_Olaf19_HeroAugment -> DA_Olaf19 (else the first
    【name】 in the zh_cn description that names a champion)."""
    is_hero = aug.id.endswith("_HeroAugment") or "Augment.Category.Hero" in aug.tags
    if not is_hero:
        return None
    champs = setdata.champion_by_id()
    base = aug.id[: -len("_HeroAugment")] if aug.id.endswith("_HeroAugment") else ""
    if base in champs:
        return base
    for c in setdata.champions:
        if base and base in c.aliases:
            return c.id
    by_name = {c.name("zh_cn"): c.id for c in setdata.champions if c.shop_unit}
    for name in re.findall(r"【([^】]+)】", aug.desc.get("zh_cn", "")):
        if name in by_name:
            return by_name[name]
    return None


# What a card hands over when it is taken (``augment_grants``): "获得1个【法师纹章】、1个【女神之泪】和1个2星【奇亚娜】",
# "获得3个【离子火花】弈子". A count, an optional star and a bracketed name; 弈子 after a trait's name is that many units
# of the trait, drawn at random (no unit to count).
GRANT_RE = re.compile(r"(?:(\d+)\s*(?:个|件|名)\s*)?(?:(\d)\s*星\s*)?【([^】]+)】\s*(弈子|棱彩任务|任务)?")
GRANT_SPLIT_RE = re.compile(r"[。！!\n]")  # 赶海: "…发掘一些战利品！获得1个【塔里克】…"
# "...的【(7)心之钢】" / "激活【(5)真实伤害】": the trait count a quest card asks for
TRAIT_NEED_RE = re.compile(r"【?\((\d+)\)\s*([^】\s，,。]+)】?")


def augment_grants(aug: Augment, setdata: SetData) -> dict[str, Any]:
    """What taking ``aug`` hands over at once, read off its zh_cn description (the game's own text): ``{units: [{id,
    star, count}], emblems: [{item, trait, count}], items: [{id, count}], trait_units: [{trait, count}] (random units
    of a trait), needs: {trait: count} (the trait count a quest card asks for)}``.

    Only sentences that grant now count (``IMMEDIATE_START_RE``, no ``DELAYED_RE`` marker beyond ``NEAR_ROUNDS``): "在4个
    回合后，获得1个【蕾欧娜】" (股东大会) and "收集到40金币后，获得…" (生涯规划) hand nothing at the pick. A name that is no
    champion, emblem, item or trait (a quest's name, a buff) is left out."""
    zh = aug.desc.get("zh_cn", "") or ""
    champs: dict[str, str] = {}
    for c in setdata.champions:
        champs.setdefault(c.name("zh_cn"), c.id)
    items = {i.name("zh_cn"): i for i in setdata.items}
    traits = {t.name("zh_cn"): t.id for t in setdata.traits}
    emblem_of = {}
    for i in setdata.items:
        if i.kind == "emblem" and i.associated_traits:
            emblem_of.setdefault(i.associated_traits[0], i.id)
    out: dict[str, Any] = {"units": [], "emblems": [], "items": [], "trait_units": [], "needs": {}}
    for m in TRAIT_NEED_RE.finditer(zh):
        tid = traits.get(m.group(2))
        if tid:
            out["needs"][tid] = max(int(m.group(1)), out["needs"].get(tid, 0))
    for s in (x.strip() for x in GRANT_SPLIT_RE.split(zh)):
        s = COST_RE.sub("", s).strip()
        if not s or CAPTION_RE.search(s) or not IMMEDIATE_START_RE.match(s) or DELAYED_RE.search(_near_removed(s)):
            continue
        for m in GRANT_RE.finditer(s):
            count, star, name, after = int(m.group(1) or 1), int(m.group(2) or 1), m.group(3).strip(), m.group(4) or ""
            if name.startswith("(") or "任务" in after:
                continue  # 【(7)心之钢】: a breakpoint; 【心之钢】棱彩任务: the quest's name
            prefixed = [cid for n, cid in champs.items() if len(name) >= 2 and n.startswith(name)]
            if name in champs and not after:
                out["units"].append({"id": champs[name], "star": star, "count": count})
            elif name.endswith("纹章") and name[:-2] in traits:
                tid = traits[name[:-2]]
                item = next((i.id for i in setdata.items if i.name("zh_cn") == name), None) or emblem_of.get(tid)
                out["emblems"].append({"item": item, "trait": tid, "count": count})
            elif name in items and not after:  # 【离子火花】 alone is the item (离子火花之冕), with 弈子 the trait's units
                out["items"].append({"id": items[name].id, "count": count})
            elif name in traits:
                out["trait_units"].append({"trait": traits[name], "count": count})
            elif len(prefixed) == 1:  # 【烈娜塔】 for 烈娜塔·戈拉斯克
                out["units"].append({"id": prefixed[0], "star": star, "count": count})
    return out


def _sentences(desc: str) -> list[str]:
    out = []
    for s in re.split(r"[。\n]", desc or ""):
        s = s.strip()
        if s and not s.startswith("{") and not CAPTION_RE.search(s):
            out.append(s)
    return out


def _near_removed(sentence: str) -> str:
    """The sentence without delays of ``NEAR_ROUNDS`` rounds or fewer ("在1个回合后" counts as now)."""
    return NEAR_RE.sub(lambda m: "" if int(m.group(1)) <= NEAR_ROUNDS else m.group(0), sentence)


def _small_gold_only(sentence: str) -> bool:
    m = re.fullmatch(r"(?:立刻|立即)?获得\s*(\d+)\s*金币", sentence)
    return bool(m) and int(m.group(1)) <= SWEETENER_GOLD


def classify_augment(aug: Augment) -> dict[str, Any]:
    """The augment's strength class (see the table above ``SWEETENER_GOLD``), with the evidence.

    Order: hero, random, trait with a named trait (``associated_traits``: comp fit decides those);
    then the description sentence by sentence (also for trait-tagged cards without a named trait,
    e.g. "获得2个随机纹章": what they give is judged like any grant), a cost or definition of interest
    taken out (``COST_RE``): a sentence with a delayed marker (``DELAYED_RE``) is a later payoff, one
    that says 立刻 / 立即 / 现在以及 or starts with ``IMMEDIATE_START_RE`` (an unconditional grant) is a
    payoff now, except a lone grant of ``SWEETENER_GOLD`` gold or less; a payoff now that is only
    resources (``RESOURCE_RE``: gold, rerolls, removers, dice) is kept apart (``resource``): with no
    power now and no later payoff the card is "econ". MetaTFT's manual tags fill in: "scaling" is later,
    "combat" without "scaling" is now (stats work from the next fight). Without any marker or resource,
    "econ" counts as later and "combat" / "items" as now."""
    tags, manual = set(aug.tags), set(aug.manual_tags)
    base = {"class": "other", "now": [], "later": [], "resource": [], "source": "setdata"}
    if aug.id.endswith("_HeroAugment") or "Augment.Category.Hero" in tags:
        return {**base, "class": "hero", "why": "英雄海克斯"}
    if "Augment.Category.RandomAugment" in tags:
        return {**base, "class": "random", "why": "给一个随机海克斯"}
    if aug.associated_traits:
        return {**base, "class": "trait", "why": "羁绊海克斯"}
    now: list[str] = []
    later: list[str] = []
    resource: list[str] = []
    for s in _sentences(aug.desc.get("zh_cn", "")):
        s = COST_RE.sub("", s).strip()
        if not s:
            continue
        delayed = DELAYED_RE.search(_near_removed(s))
        immediate = IMMEDIATE_RE.search(s) or IMMEDIATE_START_RE.search(s)
        if delayed:
            later.append(s)
        if immediate and not _small_gold_only(s) and not (delayed and not IMMEDIATE_RE.search(s)):
            (resource if _resource_only(s) else now).append(s)
    if "scaling" in manual and not later:
        later.append("MetaTFT 标为成长类（scaling）")
    if "combat" in manual and "scaling" not in manual and not now:
        now.append("MetaTFT 标为战斗类（combat），下一场战斗起生效")
    if not now and not later and not resource:
        if "econ" in manual:
            later.append("MetaTFT 标为经济类（econ），描述里没有立刻生效的部分")
        elif manual & {"combat", "items"}:
            now.append("MetaTFT 标为" + ("战斗类" if "combat" in manual else "装备类") + "，描述里没有延后生效的部分")
    cls = "mixed" if now and later else "tempo" if now else "greed" if later else "econ" if resource else "other"
    why = {"tempo": "现在就加战力", "greed": "收益在后面", "mixed": "现在给一部分，后面再给",
           "econ": "现在给的是金币、刷新、拆卸器或骰子这类资源，不直接加战力：不按局势调整", "other": "没认出收益时点"}[cls]
    return {**base, "class": cls, "now": now, "later": later, "resource": resource, "why": why}


def _resource_only(sentence: str) -> bool:
    """The sentence grants resources (``RESOURCE_RE``) and nothing else (delays and filler words aside)."""
    rest = RESOURCE_RE.sub("", sentence)
    return rest != sentence and not FILLER_RE.sub("", DELAYED_RE.sub("", rest))


def _items(ids: Iterable[str], setdata: SetData) -> list[dict[str, str]]:
    items = setdata.item_by_id()
    return [{"id": i, "name": items[i].name() if i in items else i} for i in ids]


def hero_info(
    aug: Augment,
    setdata: SetData,
    bundle: dict[str, Any] | None,
    blitz: dict[str, Any] | None,
    board_ids: set[str] | None,
    target: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """For a hero augment: its unit, the comps that carry it (Blitz carry_units, MetaTFT comps
    with a build for it) with their average placement, and its best items."""
    uid = hero_unit(aug, setdata)
    if uid is None:
        return None
    champ = setdata.champion_by_id().get(uid)
    out: dict[str, Any] = {
        "unit": {"id": uid, "name": champ.name() if champ else uid, "cost": champ.cost if champ else None},
        "on_board": (uid in board_ids) if board_ids is not None else None,
        "in_target": (uid in (target or {}).get("units", [])) if target and target.get("found") else None,
        "comps": [],
        "items": [],
        "missing": [],
        "note": "英雄海克斯会改变该棋子的定位；下面的阵容和出装统计不区分拿没拿这张海克斯，只作方向参考。TFT Academy 没给英雄海克斯评级",
    }
    blitz_rows = []
    for c in (blitz or {}).get("comps") or []:
        if not isinstance(c, dict):
            continue
        lists_this = aug.id in (c.get("augments") or [])
        if uid not in (c.get("carry_units") or []) and not lists_this:
            continue
        st = c.get("stats") or {}
        unit = next((u for u in c.get("units") or [] if isinstance(u, dict) and u.get("id") == uid), None)
        blitz_rows.append(
            {
                "source": "blitz",
                "id": c.get("id"),
                "name": comp_title(c.get("name_ids") or [], setdata, str(c.get("slug") or c.get("id"))),
                "avg_placement": st.get("avg_placement"),
                "games": st.get("nb_games"),
                "carry": uid in (c.get("carry_units") or []),
                "lists_this": lists_this,
                "items": _items((unit or {}).get("items") or [], setdata),
                "note": "Blitz 该阵容的平均名次（全段位）",
            }
        )
    # carries first (the cards' purpose), comps that take this hero augment first among them
    blitz_rows.sort(key=lambda r: (not r["carry"], not r["lists_this"], r["avg_placement"] if isinstance(r["avg_placement"], (int, float)) else 9))
    meta_rows = []
    best_build = None
    for c in (bundle or {}).get("comps") or []:
        if not isinstance(c, dict):
            continue
        named = uid in (c.get("name_parts") or [])  # MetaTFT names a comp after its carry
        builds = [b for b in c.get("builds") or [] if b.get("unit") == uid and (b.get("games") or 0) >= HERO_MIN_BUILD_GAMES
                  and isinstance(b.get("avg_place"), (int, float))]  # a main tank's build put in by tanks.py has no comp average
        if not builds and not named:
            continue
        bb = min(builds, key=lambda b: b.get("avg_place") or 9) if builds else None
        meta_rows.append(
            {
                "source": "metatft",
                "id": c.get("id"),
                "name": comp_title(c.get("name_parts") or [], setdata, str(c.get("id"))),
                "avg_placement": round(float(c.get("avg_place") or 0), 2),
                "games": c.get("games"),
                "carry": named,
                "lists_this": False,
                "items": _items((bb or {}).get("items") or [], setdata),
                "note": "MetaTFT 该阵容的平均名次；出装是该棋子在这套里名次最好的一套"
                + ("" if named else "；它在这套里带装备，但不是阵容名里的主C"),
            }
        )
        if bb is not None and (best_build is None or (bb.get("avg_place") or 9) < (best_build[0].get("avg_place") or 9)):
            best_build = (bb, c)
    meta_rows.sort(key=lambda r: (not r["carry"], r["avg_placement"]))
    out["comps"] = blitz_rows[:HERO_COMPS_MAX] + meta_rows[:HERO_COMPS_MAX]
    if best_build is not None:
        bb, c = best_build
        out["items"].append(
            {
                "source": "metatft",
                "items": _items(bb.get("items") or [], setdata),
                "avg_placement": round(float(bb.get("avg_place") or 0), 2),
                "games": bb.get("games"),
                "comp": comp_title(c.get("name_parts") or [], setdata, str(c.get("id"))),
                "note": f"MetaTFT 该棋子名次最好的整套出装（至少 {HERO_MIN_BUILD_GAMES} 局）",
            }
        )
    carry_b = next((r for r in blitz_rows if r["carry"] and r["items"]), None)
    if carry_b is not None:
        out["items"].append(
            {
                "source": "blitz",
                "items": carry_b["items"],
                "avg_placement": carry_b["avg_placement"],
                "games": carry_b["games"],
                "comp": carry_b["name"],
                "note": "Blitz 阵容攻略里该棋子的出装",
            }
        )
    if blitz is None:
        out["missing"].append("没有 Blitz 数据")
    if bundle is None:
        out["missing"].append("没有 MetaTFT 数据")
    if not out["comps"]:
        out["missing"].append("没有以它为核心的阵容")
    return out


# ------------------------------------------------------------- standing (heuristic)


def _get(obj: Any, name: str) -> Any:
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def strength_state(
    hud: Any,
    match: dict[str, Any] | None,
    setdata: SetData | None,
    stage: str | None = None,
    lobby_ranks: dict[Any, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Where the player stands for this augment round, as one of ``STRENGTH_TABLE``'s states.

    Inputs: HP and streak from the HUD (HP from the end-of-game file when the HUD has none), the
    augment round (``stage``; else the HUD stage), and the lobby: board strength rank among the
    living players (``scout.lobby_ranks`` of ``match["players"]``, or ``lobby_ranks`` when the panel
    already has them). Losses left come from ``econ.pressure`` (damage grows with the stage; a
    bottom-``econ.WEAK_RANK`` board or a win streak shifts its thresholds by one loss).

    danger: econ.pressure says all-in; tight: pressure medium, or a bottom-WEAK_RANK board from stage 3 on
    (in stage 2 a weak board at safe HP is the start of a lose streak) without a lose streak of
    STREAK_RUN; ahead: pressure low and a top-WEAK_RANK board from stage 3 on (``STRENGTH_WEAK_FROM``, as
    the weak side) or a win or lose streak of STREAK_RUN or more (the streak pays gold, the HP covers a
    delayed payoff), but never with the HP of the lobby's bottom ``AHEAD_HP_BOTTOM`` living players (HP
    rank of the same write, ``hp_rank``); else normal."""
    from . import econ
    from .scout import lobby_ranks as scout_ranks

    stage_s = stage or _get(hud, "stage")
    s = econ.parse_stage(stage_s)
    hp = _get(hud, "hp")
    me = (match or {}).get("me") if isinstance((match or {}).get("me"), dict) else None
    hp_source = "hud"
    if not isinstance(hp, int) and me and isinstance(me.get("health"), int):
        hp, hp_source = me["health"], "eog"
    streak = _get(hud, "streak")
    gold = _get(hud, "gold")
    players = [p for p in (match or {}).get("players") or [] if isinstance(p, dict)]
    ranks = lobby_ranks if lobby_ranks is not None else (scout_ranks(players, setdata) if players else {})
    alive = [p for p in players if p.get("alive", True) and (p.get("health") or 0) > 0]
    my_slot = next((p.get("slot") for p in players if p.get("me")), (me or {}).get("slot"))
    mine = ranks.get(my_slot) if my_slot is not None else None
    rank = (mine or {}).get("strength_rank")
    hp_rank = (mine or {}).get("hp_rank")
    n_alive = len(alive) or None
    lobby = [{"health": p.get("health"), "strength": (ranks.get(p.get("slot")) or {}).get("strength"), "me": bool(p.get("me")),
              "board": len(p.get("units") or [])} for p in alive] or None
    out: dict[str, Any] = {
        "state": "normal", "name": STATE_NAMES["normal"], "hp": hp, "hp_source": hp_source if hp is not None else None,
        "streak": streak, "stage": econ.stage_text(s) if s else stage_s, "strength_rank": rank, "hp_rank": hp_rank, "alive": n_alive,
        "losses_left": None, "pressure": None, "reasons": [], "table": STRENGTH_TABLE_TEXT, "source": "rule",
        "note": STRENGTH_NOTE,
    }
    if s is None or hp is None:
        out["reasons"].append("阶段或血量没读到：不按局势调整")
        out["text"] = "局势未知：不调整"
        return out
    press = econ.pressure(hp, s, gold, lobby, streak)
    if press is None:
        out["reasons"].append("开局阶段：不按局势调整")
        out["text"] = "开局：不调整"
        return out
    n_left = press["losses_left"]["expected"]
    out.update(losses_left=n_left, pressure=press["level"])
    ranked = rank is not None and s >= STRENGTH_WEAK_FROM  # the board rank says nothing in stage 2
    weak = ranked and n_alive is not None and rank > n_alive - econ.WEAK_RANK
    strong = ranked and rank <= econ.WEAK_RANK
    win_run = streak is not None and streak >= STREAK_RUN
    lose_run = streak is not None and streak <= -STREAK_RUN
    low_hp = isinstance(hp_rank, int) and n_alive is not None and hp_rank > n_alive - AHEAD_HP_BOTTOM
    reasons = [f"{hp} 血，按 {out['stage']} 的伤害还能输约 {n_left} 场"]
    if isinstance(hp_rank, int) and n_alive:
        reasons.append(f"血量第 {hp_rank}/{n_alive}（最近一次结算文件写入）")
    if rank is not None and n_alive:
        reasons.append(f"场面强度第 {rank}/{n_alive}（最近一次结算文件写入）")
    if streak:
        reasons.append(f"{'连胜' if streak > 0 else '连败'} {abs(streak)}")
    if press["all_in"]:
        state = "danger"
        reasons.append("可输场数到了梭哈线")
    elif press["level"] == "medium":
        state = "tight"
        reasons.append("可输场数到了别贪利息的线")
    elif weak and not lose_run:
        state = "tight"
        reasons.append(f"场面在大厅倒数 {econ.WEAK_RANK} 名，又不是在连败运营")
    elif (strong or win_run or lose_run) and low_hp:
        state = "normal"
        reasons.append(f"血量在大厅倒数 {AHEAD_HP_BOTTOM} 名（第 {hp_rank}/{n_alive}）：不算有余裕（规则：手定）")
    elif strong or win_run or lose_run:
        state = "ahead"
        reasons.append("血量安全，" + ("场面在大厅前 %d 名" % econ.WEAK_RANK if strong else "连胜中" if win_run else "连败攒钱中") + "：后期收益来得及兑现")
    else:
        state = "normal"
    out.update(state=state, name=STATE_NAMES[state], reasons=reasons,
               text=f"局势{STATE_NAMES[state]}：" + STATE_HINT[state])
    return out


def strength_term(cls: str, state: dict[str, Any] | None) -> dict[str, Any] | None:
    """The breakdown part for an augment of class ``cls`` in ``state`` (None: no shift)."""
    if not state:
        return None
    value = STRENGTH_TABLE.get(state.get("state"), {}).get(cls)
    if not value:
        return None
    return {"key": "strength", "label": f"局势{state['name']}，{CLASS_NAMES.get(cls, cls)}类", "value": value, "source": "rule",
            "note": STRENGTH_NOTE}


# ------------------------------------------------------------------- scoring


@dataclass
class ScoreContext:
    """Everything the score of one augment depends on besides the augment itself."""

    stage: str | None
    sheets: Sheets | None
    board_traits: dict[str, dict[str, int]] | None  # None = no board known
    board_ids: set[str] | None
    target: dict[str, Any] | None  # resolve_target(), found only
    comp_tiers: dict[str, str] = field(default_factory=dict)  # MetaTFT in-comp letters of the target comp
    tilts: dict[tuple[str, str], float] = field(default_factory=dict)
    trait_names: dict[str, str] = field(default_factory=dict)
    heroes: dict[str, str] = field(default_factory=dict)  # hero augment id -> unit id
    carries: set[str] = field(default_factory=set)  # target_carries()
    guide: dict[str, Any] | None = None  # guide_fit() of the target's MetaTFT comp guide (None: not checked)
    chosen: bool = False  # the target is locked or pinned (CHOSEN_LIST_BONUS for its listed augments)
    strength: dict[str, Any] | None = None  # strength_state()
    classes: dict[str, dict[str, Any]] = field(default_factory=dict)  # augment id -> classify_augment() (cache)


def score_augment(aug: Augment, ctx: ScoreContext) -> tuple[float, list[dict[str, Any]], dict[str, Any]]:
    """(total, breakdown, letter) for one augment. Lower total = better expected placement."""
    letter = stage_letter(aug.id, ctx.stage, ctx.sheets)
    parts: list[dict[str, Any]] = []
    if letter["value"]:
        label = (f"{letter['stage']} 阶段字母 {letter['value']}" if letter["stage"] else f"总评 {letter['value']}")
        parts.append({"key": "letter", "label": label, "value": LETTER_OFFSET[letter["value"]], "source": letter["source"],
                      "note": "字母折算的名次偏移：S −0.3 / A −0.15 / B 0 / C +0.15 / D +0.3" + (f"；{letter['note']}" if letter["note"] else "")})
    else:
        parts.append({"key": "letter", "label": "未评级", "value": 0.0, "source": "rule", "note": letter["note"] + "，按 B（0）计"})
    if (letter["fallback"] or not letter["value"]) and ctx.stage:
        for tag in aug.manual_tags:
            tilt = ctx.tilts.get((tag, ctx.stage))
            if tilt:
                parts.append({"key": "stage_tilt", "label": f"{ctx.stage} 时 {tag} 类整体偏移", "value": tilt, "source": "academy",
                              "note": "TFT Academy 同类海克斯在该阶段字母相对总评的平均变化"})

    fit: list[dict[str, Any]] = []
    target = ctx.target if ctx.target and ctx.target.get("found") else None
    trait_terms = []
    for tr in aug.associated_traits:
        name = ctx.trait_names.get(tr, tr)
        on_board = (ctx.board_traits or {}).get(tr, {})
        if target is not None and tr in target["traits"]:
            trait_terms.append({"key": "trait_target", "label": f"目标阵容有{name}", "value": FIT_TRAIT_IN_TARGET, "source": target["source"],
                                "note": "海克斯关联羁绊在目标阵容里激活"})
        elif target is not None and on_board.get("tier", 0) >= 1:
            trait_terms.append({"key": "trait_board_only", "label": f"场上有{name}（{on_board['count']}），目标阵容没有", "value": 0.0,
                                "source": "eog", "note": "过渡用得上，终局用不上，不加不减"})
        elif target is not None:
            trait_terms.append({"key": "trait_missing", "label": f"目标阵容和场上都没有{name}", "value": FIT_TRAIT_MISSING,
                                "source": target["source"], "note": "关联羁绊不在你的方向上"})
        elif on_board.get("tier", 0) >= 1:
            trait_terms.append({"key": "trait_board", "label": f"场上{name}已激活（{on_board['count']}）", "value": FIT_TRAIT_ON_BOARD,
                                "source": "eog", "note": "棋盘来自最近一次结算文件写入，可能是旧的"})
    if trait_terms:
        fit.append(min(trait_terms, key=lambda p: p["value"]))  # several traits: the best one counts
    if target is not None:
        letter_in_comp = ctx.comp_tiers.get(aug.id)
        guide = ctx.guide
        if letter_in_comp in LETTER_OFFSET and guide is not None and guide.get("fit") != "named":
            fit.append({"key": "comp_tier_loose", "label": f"MetaTFT 攻略「{guide.get('title')}」给 {letter_in_comp}，但不是这套的攻略",
                        "value": 0.0, "source": "metatft", "note": guide.get("note") or ""})
        elif letter_in_comp in LETTER_OFFSET:
            title = f"「{guide['title']}」" if guide and guide.get("title") else ""
            fit.append({"key": "comp_tier", "label": f"MetaTFT 目标阵容攻略{title}内 {letter_in_comp}",
                        "value": round(COMP_TIER_WEIGHT * LETTER_OFFSET[letter_in_comp], 3), "source": "metatft",
                        "note": "MetaTFT 阵容攻略里的海克斯字母，按字母全额折算" + (f"；{guide['note']}" if guide else "；攻略标题没核对（没有攻略原文件）")})
        b = target.get("blitz")
        hit = listed_in(aug.id, (b or {}).get("augments") or []) if b else None
        chosen = "（定了这套阵容）" if ctx.chosen else ""
        other = f"（同一张的另一个版本「{hit}」）" if hit and hit != aug.id else ""
        if hit:
            fit.append({"key": "comp_list_blitz", "label": "Blitz 目标阵容推荐" + chosen, "value": CHOSEN_LIST_BONUS if ctx.chosen else BLITZ_LIST_BONUS,
                        "source": "blitz", "listed": hit,
                        "note": "Blitz 阵容攻略列出的前几个海克斯（没写是按选取次数还是名次排）" + other})
        a = target.get("academy")
        hit = listed_in(aug.id, a.augments) if a is not None else None
        if hit:
            fit.append({"key": "comp_list_academy", "label": "TFT Academy 目标阵容推荐" + chosen, "value": CHOSEN_LIST_BONUS if ctx.chosen else ACADEMY_LIST_BONUS,
                        "source": "academy", "listed": hit, "note": "TFT Academy 阵容攻略列出的海克斯" + (f"（同一张的另一个版本「{hit}」）" if hit != aug.id else "")})
    unit = ctx.heroes.get(aug.id)
    if unit:
        if target is not None and unit in ctx.carries:
            fit.append({"key": "hero_carry", "label": "英雄棋子是目标阵容的主C", "value": HERO_CARRY_IN_TARGET, "source": target["source"],
                        "note": "主C = Blitz 的 carry、MetaTFT 阵容名里的棋子或 TFT Academy 标的 carry；手定两档字母"})
        elif target is not None and unit in target["units"]:
            fit.append({"key": "hero_target", "label": "英雄棋子在目标阵容里", "value": HERO_IN_TARGET, "source": target["source"],
                        "note": "不是主C：英雄海克斯会改变它的定位"})
        elif ctx.board_ids and unit in ctx.board_ids:
            fit.append({"key": "hero_board", "label": "英雄棋子在场上", "value": HERO_ON_BOARD, "source": "eog", "note": "棋盘可能是旧的"})
    fit_sum = sum(p["value"] for p in fit)
    if abs(fit_sum) > FIT_CAP:
        clip = (FIT_CAP if fit_sum > 0 else -FIT_CAP) - fit_sum
        fit.append({"key": "fit_cap", "label": "契合项封顶", "value": round(clip, 3), "source": "rule", "note": f"契合项合计最多 ±{FIT_CAP}"})
    parts.extend(fit)
    if ctx.strength is not None:
        cls = ctx.classes.get(aug.id) or classify_augment(aug)
        ctx.classes[aug.id] = cls
        term = strength_term(cls["class"], ctx.strength)
        if term is not None:
            parts.append(term)
    total = round(sum(p["value"] for p in parts), 3)
    return total, parts, letter


def eligible_pool(setdata: SetData, tier: str | None, stage: str | None, candidates: Sequence[str] = (), exclude: Iterable[str] = ()) -> list[Augment]:
    """Augments a reroll can turn up: same rarity, offered at this round (``Augment.rounds``),
    not already on this screen. Without a known round, any of ``candidates`` (or any round)."""
    if not tier:
        return []
    skip = set(exclude)
    rounds = {stage} if stage else set(candidates)
    out = []
    for a in setdata.augments:
        if a.tier != tier or not a.rounds or a.id in skip or "Augment.ExcludeFromCatalog" in a.tags:
            continue
        if rounds and not (rounds & set(a.rounds)):
            continue
        out.append(a)
    return out


def reroll_advice(
    card_total: float,
    best_total: float,
    others_best: float,
    pool_totals: Sequence[float],
    rerolls_left: int | None,
    is_pick: bool = False,
) -> dict[str, Any]:
    """Per-slot reroll call against the pool of random cards (uniform: the real odds are not published).

    advice: "reroll" (worse than a random card by more than ``REROLL_MARGIN``), "free" (not the
    pick: a reroll costs nothing and may beat the pick, ``FREE_GAIN_MIN``), "keep", "none_left".
    ``gain`` is the expected improvement of the screen's best score after rerolling this slot
    once (>= 0 for a card that is not the pick; negative when rerolling the pick loses it)."""
    if not pool_totals:
        return {"advice": "unknown", "rerolls_left": rerolls_left, "expected": None, "pool": 0, "delta": None, "gain": None,
                "p_beats_pick": None, "margin": REROLL_MARGIN, "text": "没有可比的卡池", "source": "rule",
                "note": "稀有度或阶段未知"}
    n = len(pool_totals)
    expected = sum(pool_totals) / n
    delta = card_total - expected
    after = sum(min(others_best, y) for y in pool_totals) / n
    gain = best_total - after
    p_beats = sum(1 for y in pool_totals if y < best_total) / n
    if rerolls_left == 0:
        advice, text = "none_left", "这张没有刷新次数了"
    elif delta > REROLL_MARGIN:
        advice, text = "reroll", f"比随机一张差 {delta:.2f}，建议刷"
    elif not is_pick and gain >= FREE_GAIN_MIN:
        advice, text = "free", f"不是首选，刷了不亏：{p_beats:.0%} 机会刷出比首选好的"
    else:
        advice, text = "keep", ("不比随机一张差，留着" if delta <= 0 else f"只比随机一张差 {delta:.2f}，不必刷")
    return {
        "advice": advice,
        "rerolls_left": rerolls_left,
        "expected": round(expected, 3),
        "pool": n,
        "delta": round(delta, 3),
        "gain": round(gain, 3),
        "p_beats_pick": round(p_beats, 2),
        "margin": REROLL_MARGIN,
        "text": text,
        "source": "rule",
        "note": f"期望值 = 同稀有度、本回合能出现的 {n} 张海克斯合成分的平均（按均匀概率估计，真实出现概率未公开）",
    }


# --------------------------------------------------------------- panel state


def _cards_from_event(offer_event: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalise an offer: a tracker snapshot / event dict, an ``Offer``, or a timeline record."""
    meta: dict[str, Any] = {"offer_id": None, "seq": None, "state": None, "slots_known": False}
    if offer_event is None:
        return [], meta
    if isinstance(offer_event, Offer):
        options: Any = offer_event.options
        slots = None
    elif isinstance(offer_event, dict):
        state = offer_event.get("state")
        if state is None and offer_event.get("type"):
            state = "closed" if offer_event["type"] == "offer_close" else "active"
        meta.update(offer_id=offer_event.get("offer_id"), seq=offer_event.get("seq"), state=state)
        slots = offer_event.get("slots")
        off = offer_event.get("offer")
        options = off.options if isinstance(off, Offer) else offer_event.get("options") or []
    else:
        return [], meta
    cards = []
    if slots:
        meta["slots_known"] = True
        for s in slots:
            cards.append({"slot": int(s.get("slot", len(cards))), "id": str(s.get("id") or ""), "ocr_text": str(s.get("ocr_text") or ""),
                          "score": None, "shown": [t for t in s.get("shown") or []], "rerolls": int(s.get("rerolls") or 0),
                          "rerolls_left": s.get("rerolls_left"), "rerolls_left_min": s.get("rerolls_left_min")})
        return cards, meta
    for i, m in enumerate(options):
        if isinstance(m, AugmentMatch):
            aid, text, score = m.augment_id, m.ocr_text, m.score
        elif isinstance(m, dict):
            aid, text, score = str(m.get("id") or m.get("augment_id") or ""), str(m.get("ocr_text") or ""), m.get("score")
        else:
            continue
        cards.append({"slot": i, "id": aid, "ocr_text": text, "score": score, "shown": [aid] if aid else [], "rerolls": 0, "rerolls_left": None})
    return cards, meta


def _shown_name(token: Any, augs: dict[str, Augment]) -> str:
    """A ``Slot.shown`` token for the panel: the augment's name, or the text read ("??": maybe not a card)."""
    t = str(token)
    if t in augs:
        return augs[t].name()
    return t[2:] + "（可能是挡住名字的文字）" if t.startswith("??") else t.lstrip("?")


def _as_of(match: dict[str, Any] | None) -> dict[str, Any] | None:
    lw = (match or {}).get("last_write")
    if not isinstance(lw, dict):
        return None
    return {"write": lw.get("write"), "stage": lw.get("stage"), "length_s": lw.get("length_s")}


def _offer_tier(cards: list[dict[str, Any]], augs: dict[str, Augment]) -> str | None:
    tiers = [augs[c["id"]].tier for c in cards if c["id"] in augs and augs[c["id"]].tier]
    return max(set(tiers), key=tiers.count) if tiers else None


SOURCE_NAMES = {"academy": "TFT Academy", "user": "你的表"}


def _pick_reason(card: dict[str, Any], runner: dict[str, Any] | None) -> str:
    """One line: the letter, up to two fit terms that helped, and the gap to the runner-up."""
    bits = []
    letter = next((p for p in card["breakdown"] if p["key"] == "letter"), None)
    if letter is not None:
        who = SOURCE_NAMES.get(letter["source"])
        bits.append(letter["label"] + (f"（{who}）" if who else ""))
    goods = [p["label"] for p in card["breakdown"] if p["key"] not in ("letter", "fit_cap") and p["value"] < 0]
    if goods:
        bits.append("、".join(goods[:2]))
    text = f"选「{card['name']}」：" + "；".join(bits)
    if runner is not None:
        margin = runner["total"] - card["total"]
        text += f"（与「{runner['name']}」很接近）" if margin < PICK_CLOSE else f"，比「{runner['name']}」好 {margin:.2f}"
    return text


def augments_state(
    offer_event: Any,
    hud: Any,
    match: dict[str, Any] | None,
    setdata: SetData,
    sheets: Sheets | None,
    bundle: dict[str, Any] | None,
    blitz: dict[str, Any] | None,
    target_comp_id: str | None,
    comp_guides: dict[str, dict[str, Any]] | None = None,
    lobby_ranks: dict[Any, dict[str, Any]] | None = None,
    chosen: bool = False,
) -> dict[str, Any] | None:
    """The augment block of the panel for the selection on screen (None when there is none). ``chosen``: the target
    is locked or pinned (its listed augments weigh ``CHOSEN_LIST_BONUS``).

    ``offer_event``: ``OfferTracker.snapshot()`` (preferred: carries the per-slot rerolls), a
    tracker event, an ``Offer``, or a timeline record with ``options``. ``hud``: HudState or its
    dict (stage, hp, gold, streak). ``match``: ``state["match"]`` (your board, and all players for the
    standing). ``target_comp_id``: a Blitz, MetaTFT or TFT Academy comp id. ``comp_guides``:
    ``load_comp_guides()`` (lets the MetaTFT in-comp letters be checked against the guide's title;
    without it the bundle's letters count unchecked). ``lobby_ranks``: ``scout.lobby_ranks`` by slot
    when the caller has them (else computed from ``match["players"]``).
    """
    cards_in, meta = _cards_from_event(offer_event)
    if not cards_in:
        return None
    augs = setdata.augment_by_id()
    missing: list[str] = []
    seen = []
    for c in cards_in:
        for t in c["shown"] or ([c["id"]] if c["id"] else []):
            if t and not str(t).startswith("?") and t not in seen:
                seen.append(t)
    stage = offer_stage(_hud_stage(hud), seen, setdata)
    if stage["source"] in (None, "rounds"):
        missing.append("HUD 阶段没用上：" + (stage["note"] or "未知"))
    tier = _offer_tier(cards_in, augs)

    me = (match or {}).get("me") if isinstance(match, dict) else None
    board = [u for u in (me or {}).get("board") or [] if isinstance(u, dict)] if me else None
    if not board:
        board = None
        missing.append("没有你的棋盘（结算文件还没写入）")
    btraits = board_traits(board, setdata) if board else None
    board_ids = {str(u.get("id")) for u in board} if board else None

    target = resolve_target(target_comp_id, bundle, blitz, sheets, setdata)
    if target is None:
        missing.append("没有目标阵容：契合项只看场上羁绊")
    elif not target["found"]:
        missing.append(f"目标阵容 {target['id']} 在 Blitz / MetaTFT / TFT Academy 里都找不到")
    comp_tiers: dict[str, str] = {}
    guide = None
    if target and target["found"] and target.get("metatft"):
        mid = str(target["metatft"].get("id"))
        comp_tiers = ((bundle or {}).get("comp_augment_tiers") or {}).get(mid) or {}
        raw_guide = (comp_guides or {}).get(mid)
        if raw_guide:
            guide = guide_fit(raw_guide, target["metatft"], setdata)
            comp_tiers = dict(raw_guide.get("tiers") or comp_tiers)
            if guide["fit"] != "named":
                missing.append(f"MetaTFT 挂在目标阵容上的攻略「{guide['title']}」不是这套的：它的阵容内字母不计")
        elif comp_tiers and comp_guides is None:
            missing.append("没有 MetaTFT 攻略原文件：阵容内字母没核对攻略标题")
    elif target and target["found"]:
        missing.append("目标阵容在 MetaTFT 里没有对应的阵容：没有阵容内字母")
    if target and target["found"] and not ((bundle or {}).get("comp_augment_tiers") or comp_guides):
        missing.append("MetaTFT 阵容内海克斯字母为空")
    if not sheets or not sheets.augment_notes:
        missing.append("没有 TFT Academy 海克斯字母")

    trait_names = {t.id: t.name() for t in setdata.traits}
    heroes = {a.id: u for a in setdata.augments if (u := hero_unit(a, setdata))}
    found = target if target and target["found"] else None
    carries = target_carries(found, setdata)
    strength = strength_state(hud, match, setdata, stage["value"], lobby_ranks)
    if strength.get("losses_left") is None:
        missing.append("局势不明：" + "；".join(strength["reasons"]))
    ctx = ScoreContext(
        stage=stage["value"], sheets=sheets, board_traits=btraits, board_ids=board_ids,
        target=found, comp_tiers=comp_tiers,
        tilts=stage_tilts(setdata, sheets), trait_names=trait_names, heroes=heroes,
        carries=carries, guide=guide, strength=strength, chosen=chosen,
    )

    cards = []
    for c in cards_in:
        aug = augs.get(c["id"]) if c["id"] else None
        base = {"slot": c["slot"], "id": c["id"], "ocr_text": c["ocr_text"], "recognized": aug is not None,
                "shown": [_shown_name(t, augs) for t in c["shown"]], "rerolls": c["rerolls"]}
        if aug is None:
            cards.append({**base, "name": c["ocr_text"], "tier": None, "tier_name": None, "letter": None, "total": None,
                          "breakdown": [], "pick": False, "rank": None, "reroll": None, "hero": None,
                          "note": "没认出这张卡，不打分"})
            continue
        total, parts, letter = score_augment(aug, ctx)
        cls = ctx.classes.get(aug.id) or classify_augment(aug)
        cards.append({**base, "name": aug.name("zh_cn"), "tier": aug.tier, "tier_name": TIER_NAMES.get(aug.tier or ""),
                      "tags": list(aug.manual_tags), "letter": letter, "total": total, "breakdown": parts,
                      "strength_class": {"class": cls["class"], "name": CLASS_NAMES.get(cls["class"], cls["class"]), "why": cls["why"],
                                         "now": cls["now"][:2], "later": cls["later"][:2], "resource": cls["resource"][:2],
                                         "source": "setdata"},
                      "source": "rule", "note": NOTE_OFFSET, "pick": False, "rank": None,
                      "rerolls_left": c["rerolls_left"] if meta["slots_known"] else None,
                      "rerolls_left_min": c.get("rerolls_left_min") if meta["slots_known"] else None,
                      "hero": hero_info(aug, setdata, bundle, blitz, board_ids, ctx.target) if aug.id in heroes else None})

    scored = sorted((c for c in cards if c["total"] is not None), key=lambda c: (c["total"], c["slot"]))
    for rank, c in enumerate(scored, 1):
        c["rank"] = rank
    pick = None
    if scored:
        best = scored[0]
        best["pick"] = True
        runner = scored[1] if len(scored) > 1 else None
        pick = {"slot": best["slot"], "id": best["id"], "name": best["name"], "total": best["total"],
                "margin": round(runner["total"] - best["total"], 3) if runner else None,
                "reason": _pick_reason(best, runner), "source": "rule", "note": NOTE_OFFSET}

    pool_info = None
    if tier:
        # Cards already shown in this selection are left out. One selection never shows the same
        # card twice; whether a rerolled-away card can come back is not published (assumed not).
        pool = eligible_pool(setdata, tier, stage["value"], stage["candidates"], exclude=seen)
        totals = [score_augment(a, ctx)[0] for a in pool]
        pool_info = {"tier": tier, "tier_name": TIER_NAMES.get(tier), "stage": stage["value"], "size": len(totals),
                     "expected": round(sum(totals) / len(totals), 3) if totals else None, "source": "rule",
                     "note": "同稀有度、本回合能出现、本次没见过的海克斯，按均匀概率取平均"}
        best_total = scored[0]["total"] if scored else 0.0
        for c in cards:
            if c["total"] is None:
                continue
            others = [o["total"] for o in scored if o is not c]
            c["reroll"] = reroll_advice(c["total"], best_total, min(others) if others else float("inf"), totals, c.get("rerolls_left"), c["pick"])
            if not meta["slots_known"]:
                c["reroll"]["note"] += "；刷新次数未知（没有逐张跟踪）"
            elif isinstance(c["rerolls_left_min"], int) and c["rerolls_left_min"] < (c["rerolls_left"] or 0):
                c["reroll"]["note"] += f"；刷新次数按少的算：也可能只剩 {c['rerolls_left_min']} 次（按钮灰了就是没有了）"
    else:
        missing.append("稀有度未知：不给刷新建议")

    return {
        "available": True,
        "offer_id": meta["offer_id"],
        "seq": meta["seq"],
        "state": meta["state"],
        "stage": stage,
        "rarity": {"tier": tier, "name": TIER_NAMES.get(tier or ""), "source": "setdata"} if tier else None,
        "target": ({"id": target["id"], "found": target["found"], "name": target["name"], "source": target["source"],
                    "linked": {"blitz": (target["blitz"] or {}).get("id"), "metatft": (target["metatft"] or {}).get("id"),
                               "academy": target["academy"].id if target["academy"] is not None else None,
                               "metatft_via": target.get("metatft_via")},
                    "traits": [{"id": t, "name": trait_names.get(t, t), "tier": v} for t, v in sorted(target["traits"].items())],
                    "carries": [{"id": u, "name": _name_part(u, setdata)} for u in sorted(carries)],
                    "guide": guide,
                    "comp_letters": [{"id": a, "name": augs[a].name() if a in augs else a, "letter": v} for a, v in sorted(comp_tiers.items())]}
                   if target else None),
        "strength": strength,
        "board": ({"units": len(board), "as_of": _as_of(match), "source": "eog",
                   "traits": [{"id": t, "name": trait_names.get(t, t), **v} for t, v in sorted(btraits.items()) if v["tier"] >= 1],
                   "note": "最近一次结算文件写入时的棋盘，可能不是当前回合"} if board else None),
        "cards": cards,
        "pick": pick,
        "pool": pool_info,
        "rerolls_per_slot": REROLLS_PER_SLOT,
        "missing": missing,
    }


# -------------------------------------------------------------- pick record


@dataclass
class GamePicks:
    """One game's selections and picks (the content of logs/games/<game_id>.augments.json)."""

    game_id: Any
    offers: list[dict[str, Any]] = field(default_factory=list)  # {offer_id, stage, opened_at, updated_at, cards, seen, rerolls, closed}
    picks: list[dict[str, Any]] = field(default_factory=list)  # {augment_id, stage, offer_id, slot, source, ts, signals, conflict}
    stats: dict[str, Any] | None = None  # {added, at[, note]} once handed to the stats store
    updated_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"game_id": self.game_id, "offers": self.offers, "picks": self.picks, "stats": self.stats, "updated_at": self.updated_at}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GamePicks":
        return cls(
            game_id=data.get("game_id"),
            offers=[o for o in data.get("offers") or [] if isinstance(o, dict)],
            picks=[p for p in data.get("picks") or [] if isinstance(p, dict)],
            stats=data.get("stats") if isinstance(data.get("stats"), dict) else None,
            updated_at=data.get("updated_at"),
        )


def _same_round(p: dict[str, Any], offer_id: Any, stage: str | None) -> bool:
    if offer_id is not None and p.get("offer_id") is not None:
        return p["offer_id"] == offer_id
    return stage is not None and p.get("stage") == stage


class AugmentPicks:
    """Which card of which selection the player took, per game.

    Feed it ``offer(game_id, event, stage)`` with each tracker event (or snapshot) so a pick can
    be tied to its selection and slot, and ``pick(game_id, stage, augment_id, source)`` from any
    signal: "log" (client log), "panel" (a click on the panel), "screen" (icon match). For one
    selection the signal with the higher ``PICK_PRIORITY`` wins; every signal is kept. Each change
    is written to ``<out_dir>/<game_id>.augments.json``; ``finish`` hands the picks to the stats
    store at the end of the game. ``on_disk=False`` keeps everything in memory: nothing is read
    or written (the demo, whose clicks are nobody's game)."""

    def __init__(self, out_dir: Path | None = None, now: Callable[[], float] = time.time, on_disk: bool = True) -> None:
        self.out_dir = Path(out_dir) if out_dir is not None else PICKS_DIR
        self.on_disk = on_disk
        self._now = now
        self._games: dict[str, GamePicks] = {}

    def path(self, game_id: Any) -> Path:
        return self.out_dir / f"{game_id}.augments.json"

    def game(self, game_id: Any) -> GamePicks:
        """The record of one game (loaded from disk the first time; empty when there is none)."""
        key = str(game_id)
        rec = self._games.get(key)
        if rec is None:
            try:
                if not self.on_disk:
                    raise OSError("kept in memory")
                rec = GamePicks.from_dict(json.loads(self.path(key).read_text(encoding="utf-8")))
                rec.game_id = game_id
            except (OSError, ValueError, AttributeError):
                rec = GamePicks(game_id=game_id)
            self._games[key] = rec
        return rec

    def save(self, game_id: Any) -> Path:
        from .extstats import atomic_write_json

        rec = self.game(game_id)
        rec.updated_at = self._now()
        target = self.path(game_id)
        if self.on_disk:
            atomic_write_json(target, rec.to_dict())
        return target

    def offer(self, game_id: Any, event: dict[str, Any] | None, stage: str | None = None) -> dict[str, Any] | None:
        """Record or refresh the selection in a tracker event / snapshot (needs its ``offer_id``)."""
        if not isinstance(event, dict) or event.get("offer_id") is None:
            return None
        rec = self.game(game_id)
        slots = [s for s in event.get("slots") or [] if isinstance(s, dict)]
        seen: list[str] = []
        for s in slots:
            for t in s.get("shown") or []:
                if t and not str(t).startswith("?") and t not in seen:
                    seen.append(t)
        entry = next((o for o in rec.offers if o.get("offer_id") == event["offer_id"]), None)
        new = {
            "offer_id": event["offer_id"],
            "stage": stage if stage is not None else (entry or {}).get("stage"),
            "opened_at": (entry or {}).get("opened_at") or event.get("since") or self._now(),
            "cards": [str(s.get("id") or "") for s in slots],
            "seen": seen,
            "rerolls": [int(s.get("rerolls") or 0) for s in slots],
            "closed": event.get("type") == "offer_close" or event.get("state") == "closed",
        }
        if entry is not None and {k: entry.get(k) for k in new} == new:
            return entry
        if entry is None:
            rec.offers.append(new)
            entry = new
        else:
            entry.update(new)
        entry["updated_at"] = self._now()
        self.save(game_id)
        return entry

    def pick(
        self,
        game_id: Any,
        stage: str | None,
        augment_id: str,
        source: str,
        *,
        offer_id: Any = None,
        slot: int | None = None,
        ts: float | None = None,
    ) -> dict[str, Any]:
        """Record that ``augment_id`` was taken. Returns the stored pick of that selection."""
        aid = str(augment_id or "").strip()
        if not aid:
            raise ValueError("augment_id is empty")
        rec = self.game(game_id)
        ts = self._now() if ts is None else ts
        off = None
        if offer_id is not None:
            off = next((o for o in rec.offers if o.get("offer_id") == offer_id), None)
        else:
            off = next((o for o in reversed(rec.offers) if aid in (o.get("cards") or [])), None) or next(
                (o for o in reversed(rec.offers) if aid in (o.get("seen") or [])), None
            )
        if off is not None:
            offer_id = off.get("offer_id")
            stage = stage or off.get("stage")
            if slot is None and aid in (off.get("cards") or []):
                slot = off["cards"].index(aid)
        signal = {"augment_id": aid, "source": str(source), "ts": ts, "stage": stage, "offer_id": offer_id, "slot": slot}
        existing = next((p for p in rec.picks if _same_round(p, offer_id, stage)), None)
        if existing is None:
            existing = {"augment_id": aid, "stage": stage, "offer_id": offer_id, "slot": slot, "source": str(source), "ts": ts,
                        "in_offer": off is not None, "signals": [signal], "conflict": False}
            rec.picks.append(existing)
        else:
            existing["signals"].append(signal)
            if PICK_PRIORITY.get(str(source), 0) >= PICK_PRIORITY.get(str(existing.get("source")), 0):
                existing.update(augment_id=aid, source=str(source), ts=ts, slot=slot, in_offer=off is not None)
                existing["stage"] = stage or existing.get("stage")
                if offer_id is not None:
                    existing["offer_id"] = offer_id
            existing["conflict"] = len({s["augment_id"] for s in existing["signals"]}) > 1
        self.save(game_id)
        return dict(existing)

    def picks(self, game_id: Any) -> list[dict[str, Any]]:
        return [dict(p) for p in self.game(game_id).picks]

    def view(self, game_id: Any, setdata: SetData) -> dict[str, Any]:
        """Panel-friendly list of this game's picks with names."""
        augs = setdata.augment_by_id()
        return {
            "game_id": game_id,
            "picks": [
                {"stage": p.get("stage"), "id": p["augment_id"], "name": augs[p["augment_id"]].name() if p["augment_id"] in augs else p["augment_id"],
                 "source": p.get("source"), "conflict": bool(p.get("conflict"))}
                for p in self.game(game_id).picks
            ],
        }

    def finish(self, game_id: Any, db: Any, puuid: str | None) -> int:
        """Hand this game's picks to ``StatsDB.add_augment_pick`` (stats.py:184). Returns how many."""
        rec = self.game(game_id)
        if not puuid:
            rec.stats = {"added": 0, "at": self._now(), "note": "不知道本机玩家，没写进统计库"}
            self.save(game_id)
            return 0
        n = 0
        for p in rec.picks:
            db.add_augment_pick(str(game_id), puuid, p["augment_id"], p.get("stage"))
            n += 1
        rec.stats = {"added": n, "at": self._now()}
        self.save(game_id)
        return n

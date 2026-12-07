"""Comp ranking v2 and what can be read off the eight boards around it (the panel's ``comps`` block).

Inputs are plain data and any of them may be missing: ``state["match"]``
content (the eight boards of the newest end-of-game write and the TFT.log
ledger, see ``match.MatchState.content``), a ``HudState`` (level, shop), the
``SetData``, the MetaTFT bundle (``extstats.load_bundle``), the Blitz bundle
(``blitz.load_blitz``) and the player's ``recommend.Holdings``.

Candidates (``candidates``): every Blitz comp, plus every MetaTFT comp that no
Blitz comp links to (``blitz.link_metatft``). A linked MetaTFT comp is not
listed again: it lends its builds and sample size to its Blitz entries. Copies
of one comp (``same_comps``: one name, or one main carry and main trait with
most units shared) form a family; every list keeps one entry of each family
and lists the others as its variants.

Score (``score_comp``), in "units of a full comp" (1.0 = owning every unit):

* coverage  share of the comp's unit weight I hold (cost- and core-weighted)
* stars     my 2-star / 3-star core units count extra
* items     my items assigned to the comp's four item holders (``item_match``: each item once, three per holder,
            the holder's own build in full, else by how often it carries the item, less on a holder other than
            the main carry; tank items to tanks, alike for every comp), weighed more while units are cheap and two
            or more completed items other than tank items are held (``items_weight``); from 4-1 only for comps
            sharing three units with my board (``item_reach``, the "按你的装备" list's rule too)
* contested opponents whose boards hold the comp's core units (subtracted)
* strength  the comp's average placement against the middle of the lobby

With ``hand`` (``hand_context``: what I hold besides units) three more terms:

* augments  my picked augments: a hero augment's unit in the comp, an augment's trait the comp
            plays, the comp's guide listing the augment (Blitz top augments, MetaTFT in-comp S/A)
* emblems   emblems I hold (on units or on the bench) whose trait the comp plays, and emblems I
            can make now (a Spatula / Frying Pan plus a component in hand), at half credit;
            the items term then leaves emblems out (they are counted here)
* carry     the comp's main carry not held (board, ledger, hero augment) by mid-game: the comp's
            other credit is discounted, from nothing at 3-1 to ``CARRY_DISCOUNT`` at 4-1

Every term is returned with its inputs so the panel can show why. ``emblem_comps`` answers the
other way round: for an emblem held or craftable, the comps that play its trait.

Freshness: the boards come from the newest end-of-game file write, which may be
a round or more old; the bench is never in it. Every block says so.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Callable, Iterable, Sequence

from .handgold import NOTE_UNSURE
from .models import SetData
from .recommend import Holdings, comp_name, holdings as make_holdings

# ------------------------------------------------------------------ constants

# Unit weight = (cost + COST_OFFSET) x CORE_WEIGHT if core. A 5-cost (6) counts 3x a 1-cost (2):
# expensive units are rarer and say more about which comp a board is, but a lone 5-cost
# does not outweigh three cheap units of another comp.
COST_OFFSET = 1
CORE_WEIGHT = 1.5  # Blitz flags the units most boards of a comp field as "core"; flex slots say less
DEFAULT_COST = 1  # units without a cost (non-shop forms, unknown ids) weigh as a 1-cost
# A comp listed with fewer units is padded to a level-8 board, so a short unit list cannot win on
# a small denominator (MetaTFT lists 7-9 units, Blitz 7-10, measured on the 2026-11-24 bundles).
TARGET_UNITS = 8
# A unit in the ledger but not on the board may sit on the bench or may have been sold: half credit.
LEDGER_ONLY_WEIGHT = 0.5

W_COVER = 1.0  # owning the whole comp = 1 point
STAR_UNIT_BONUS = 0.5  # per star above 1 on a core unit: a 2-star counts as 1.5 units, a 3-star as 2 (copies sunk)
W_ITEMS = 0.3  # every item fitting the comp's carriers ~ 2.4 units of an 8-unit comp
ITEM_FIT_FLOOR = 3  # divide by at least 3 items, so one lucky item is not a full fit
COMPONENT_FIT = 0.5  # a component counts half when it builds into an item the comp uses
# Item match (``item_match``): my completed items assigned to the comp's item holders. Game rule: a unit holds
# three items. A built item cannot be sold and commits the board more than a unit while units are cheap to
# change, so the item term weighs W_ITEMS_EARLY up to ITEM_RAMP[0] and falls linearly to W_ITEMS by ITEM_RAMP[1]
# once ITEM_COMMIT_MIN completed items other than tank items are held. Basis of the ramp, Blitz round_rolling_gold
# summed over its 45 comps (bundle of 2026-11-26): 17% of the comps' rolling gold is spent by 4-1 (their units are
# mostly still to buy), 51% by 4-6 (from then the units bought are the bigger investment). ITEM_COMMIT_MIN:
# items.CARRY_MIN_ITEMS (two finished items are a deliberate investment, one may be a dump); tank items
# (TANK_ITEM_TAG) do not count toward it: every comp's frontline wears them, so they commit to no comp.
# W_ITEMS_EARLY = 2 x W_ITEMS is hand-set (heuristic, no data): a full match early is worth ~5 units of an 8-unit
# comp, whose units at that stage are 1-3 costs that sell back for about what they cost.
ITEM_SLOTS = 3
W_ITEMS_EARLY = 0.6
ITEM_RAMP = ("4-1", "4-6")
ITEM_COMMIT_MIN = 2
ITEM_MISSING_TOP = 2  # items of the main carry's build still to make, listed per comp (at most its open slots)
# An alternative my items suit better than the target (its 装备更合 tag, ``panel``): the completed items it is credited
# with, tank items left out (they suit every comp's frontline), at least this many more than the target's (0 for a
# target out of my items' reach). Half an item (heuristic): a smaller difference is one item fitting partly (a
# pick-rate fit, a side holder) instead of fully.
ITEM_MATCH_STEP = 0.5
# Reach (``item_reach``), the rule for the item term of the score: from ITEM_RAMP[0] on (the
# rolling starts, see ITEM_RAMP) my items count only for comps sharing ITEMS_REACH_SHARED of their units with my
# board, a unit only in the ledger counting LEDGER_ONLY_WEIGHT (heuristic): classify_board's minimum for "the board
# is this comp" (CLASSIFY_MIN_SHARED). Before it every comp is in reach (units are still cheap to change).
ITEMS_REACH_SHARED = 3
# Item holders per comp (``item_carriers``): MetaTFT lists 4 build units for each of its 30 comps (bundle of
# 2026-11-26); a Blitz comp's guide, linked MetaTFT builds and item rows name 4-8. Every comp keeps its first
# ITEM_HOLDERS_MAX (the main carry, its other carries, the units with a build, then units only in the item rows),
# so a comp does not take more of my items because its source names more units.
ITEM_HOLDERS_MAX = 4
# A holder's role scales an item on it (heuristic, hand-set, no data): the main carry 1.0, another carry or a unit
# with a recommended build ITEM_ROLE_SECOND, a unit only seen carrying items in the comp's Blitz rows
# ITEM_ROLE_PICK. A comp whose main carry takes my items ranks above one whose side units do. A tank item on a
# tank holder counts ITEM_ROLE_SECOND whatever its build or pick rate says: every comp's frontline wears tank
# items, so they do not tell comps apart (a pick-rate fit of 0.4 in one variant and a build item in another did).
ITEM_ROLE_SECOND = 0.7
ITEM_ROLE_PICK = 0.4
# Moving an item off a unit costs a 拆卸器 (it takes all three items off) or selling the unit, so an item already on
# one of the comp's holders stays there unless another holder's fit is ITEM_MOVE_MIN higher (heuristic, hand-set: the
# list's own step, ITEM_MATCH_STEP; four real games of 2026-11-26: 65 assignments moved an item off a holder that kept
# its other items, e.g. 朔极之矛 from 霞 to 迦娜 every round from 4-3 while 霞 kept 死亡之刃 and 鬼索).
ITEM_MOVE_MIN = 0.5
# Components: a pair in hand that makes an item a holder uses is that item, one slot, COMPONENT_FIT x its fit per
# component; a component whose recipe partner is not in hand counts COMPONENT_LONE of that (heuristic: the module's
# half for a "maybe", as LEDGER_ONLY_WEIGHT). A holder takes a build item in as many copies as one of its builds
# lists (死亡之刃 x2), any other item once.
COMPONENT_LONE = 0.5
# Blitz items_stats: an item in a recommended build (Blitz units[].items, MetaTFT builds) fits fully;
# otherwise its fit grows with its pick rate (share of the comp's boards carrying it): none below
# 10% (the bottom ~15% of all items_stats rows, 2026-11-24), full from 30% (about the median).
ITEM_PICK_MIN = 0.10
ITEM_PICK_FULL = 0.30
# A unit counts as a holder of an item when it holds >= 25% of the comp's copies of it (Blitz holders[].pick_rate).
HOLDER_MIN = 0.25
# Item kinds that fit any carrier (artifacts) or are not combat items: left out of item fit.
ITEM_NEUTRAL_KINDS = ("artifact", "other")
W_CONTEST = 0.3  # per opponent holding the comp's whole core (partial cores scale down): ~2.4 units
CONTEST_MIN_SHARED = 2  # an opponent must hold >= 2 core units to count: one 1-cost is on every board
CONTEST_PLAYS_SHARE = 0.5  # holding half the core weight (or the comp being their nearest) reads as playing it
# Strength: points per place better than MEAN_PLACE. One extra owned unit of an 8-unit comp
# (~0.125) outweighs ~1.5 places, so placement mostly separates comps I am equally close to.
W_STRENGTH = 0.08
# The main carry's core item (``core_item``): the completed item of its build it holds on the most of the comp's boards,
# when that is a majority of them (CORE_ITEM_SHARE: "most boards", as Blitz's own core flag on units). Not held and not
# craftable from the components in hand (``core_item_term``), it costs what the comp's own boards say: boards without it
# place f x (without - with) worse than the comp's average (f: the share of boards with it), shrunk by PRIOR_GAMES
# pseudo-games of the boards without it, at W_STRENGTH a place - the strength term with the comp's average taken from its
# boards without the item. Blitz 2026-11-30, 主宰 · 奥拉夫 (567 games): 羊刀 on 奥拉夫 in 72% of the boards, the boards
# without it 0.13 places worse: 0.092 places for the comp once shrunk, 0.007 points.
CORE_ITEM_SHARE = 0.5
MEAN_PLACE = 4.5  # the mean placement of an 8-player lobby
# Shrink a comp's average toward MEAN_PLACE by this many pseudo-games: placement variance inside a
# comp ~5.25 (uniform 1..8) over the spread between comps ~0.65^2 (sd of the Blitz 16.24 and MetaTFT
# PBE comp averages, measured 2026-11-24) ~ 12.
PRIOR_GAMES = 12

# What I hold besides units (``hand_context``; ``score_comp`` with ``hand``). Every weight is in the
# same unit as coverage: 1/TARGET_UNITS = one owned unit of an 8-unit comp.
SPATULA = "DA_Component_Spatula"
FRYING_PAN = "DA_Component_FryingPan"
EMBLEM_BASES = (SPATULA, FRYING_PAN)  # the components every craftable emblem is made from (Set 19 set data)
# An emblem adds one member to its trait, as one more fielded unit of that trait does: one unit.
W_EMBLEM = 1.0 / TARGET_UNITS
# A Spatula / Frying Pan plus a component in hand is one of several emblems until it is made (and it
# spends the component): half credit, the module's rule for "maybe" (as LEDGER_ONLY_WEIGHT).
CRAFTABLE_WEIGHT = 0.5
# An emblem whose Blitz row in the comp says boards with it did worse (heuristic, hand-set): the row places
# worse than the comp's average (as the reason shows it) and its value on the craft cards' scale
# (``emblem_row_value``: placements better than an average item of the comp) is -EMBLEM_WORSE or lower.
# Then the emblem keeps EMBLEM_WORSE_KEEP of its points: it still adds a member, the data says the players
# who added it did not do better. EMBLEM_WORSE: about one standard error of a 100-game average placement
# (2.3 / sqrt(100) = 0.23, stats.GAIN_MIN_GAMES); the keep is the module's half for a "maybe".
EMBLEM_WORSE = 0.25
EMBLEM_WORSE_KEEP = 0.5
W_AUG_HERO = 1.0 / TARGET_UNITS  # a hero augment hands you its unit and builds it up: one owned unit of the comp
W_AUG_TRAIT = 1.0 / TARGET_UNITS  # an augment built on a trait the comp plays: about one more member of it
# a comp that plays the augment's trait only beside its main one (Ray 2026-11-30: K/DA 的专属强化推荐玩护卫 - 莉莉娅 is
# K/DA and 护卫): half the credit, and it does not fix the comp (``_hand_terms``); below its first breakpoint: none
AUG_TRAIT_MINOR = 0.5
# a unit a picked augment makes 3-star for certain (augment_units: 金色星光秀's random unit), by its role in a comp
# (augplay.comps_with_unit; the hc-augplay agent's numbers, 2026-11-30: an S and a C comp's strength terms differ by less
# than 0.1, so 0.5 puts the comp built on it above any tier): its main carry PROMISE_MAIN up to PROMISE_RAMP[0], down to
# PROMISE_MAIN_LATE at PROMISE_RAMP[1]; a carry, a core unit; else (flex) as a hero augment's unit
PROMISE_MAIN, PROMISE_MAIN_LATE, PROMISE_CARRY, PROMISE_CORE = 0.5, 0.25, 0.35, 0.2
PROMISE_RAMP = ("4-1", "4-6")
W_ENCOUNTER_GIFT = W_AUG_HERO  # the unit the lobby's encounter handed me (城邦送的, encounter_gift): one owned unit of the comp, as a hero augment's
# this game's 合奏 group (collab.py; the player gives it on the panel): a comp holding COLLAB_MIN+ of its units (娑娜 counted, as
# the game counts her) turns 合奏 on in this game - as a trait augment of a trait it plays; COLLAB_TWO+ (its second
# breakpoint): twice that (Ray 2026-12-07: 现有阵容推荐里，如果某套阵容和这局的合奏组重合多，可以排前一点)
W_COLLAB = W_AUG_TRAIT
COLLAB_MIN, COLLAB_TWO = 3, 5
# The comp's own guide lists the augment (Blitz top augments, MetaTFT in-comp letter of a guide whose title
# names the comp: augments.comp_letters): half a unit. A listing says the augment is played in the comp, not
# that it adds a member (hero / trait do): the module's half for a second-hand "maybe" (as LEDGER_ONLY_WEIGHT,
# CRAFTABLE_WEIGHT). Not tied to augments.COMP_TIER_WEIGHT (an offset on another scale, 1.0 since the fit check).
W_AUG_LISTED = 0.5 / TARGET_UNITS
AUG_LISTED_LETTERS = ("S", "A")  # MetaTFT in-comp letters that count as listed (the 2026-11-26 data has only S and A)
# Missing main carry: the comp's credit (coverage + stars + items + positive strength) is discounted by
# CARRY_DISCOUNT x ramp when its main carry is held nowhere (board, hero augment), by (1 - LEDGER_ONLY_WEIGHT)
# of that when the ledger alone has it (bought, never on the board: maybe sold). The ramp runs
# from CARRY_RAMP[0] (0) to CARRY_RAMP[1] (1) by round. Basis, Blitz round_rolling_gold over its 45 comps
# (bundle of 2026-11-26): nothing is rolled before 3-1 (mean 0.4 gold at 3-1), 4-1 is the first round with
# >= 2 gold rolled (2.9) and only 17% of the comps' rolling gold is spent by then: at 4-1 a comp is being
# built, but most of its carry search is still ahead, so the carry is discounted, not ruled out.
CARRY_DISCOUNT = 0.5
CARRY_RAMP = ("3-1", "4-1")
# Before this round (the first one anything is rolled in, CARRY_RAMP's basis) my units count for a comp only from
# CLASSIFY_MIN_SHARED of them (``score_comp``): an early board is what the shop gave, not a choice.
UNITS_COUNT_FROM = CARRY_RAMP[0]
ROUNDS_PER_STAGE = 7  # stage-round ordinals for the ramp: 3-1 = 15, 4-1 = 22

# The client's item category tag of frontline items (Set 19 set data: 12 of the 40 completed items; the others
# are Attack 15 / Magic 13): a MetaTFT build of mostly these is a tank's, not the main carry's (``build_carries``).
TANK_ITEM_TAG = "Item.Equippable.Category.Tank"
# The client's tag part of consumables (Set 19: 幸运装备宝箱, 杰作升级, 打捞术, and 光明版幸运装备宝箱 whose kind is "radiant").
CONSUMABLE_TAG = "Consumable"

CLASSIFY_MIN_OVERLAP = 0.3  # weighted Jaccard below this: the board is not clearly any comp yet
CLASSIFY_MIN_SHARED = 3  # nor with fewer than 3 shared units

STAR_MIN_GAIN = 0.25  # a star condition improving the comp's average placement by less is not worth chasing
STAR_COMMON_PICK = 0.25  # reached by >= 25% of the comp's boards: a standard target; rarer ones are luxuries
# Game rule: three copies combine into the next star (1 / 3 / 9 copies for 1 / 2 / 3 stars).
COPIES_FOR_STAR = {1: 1, 2: 3, 3: 9}

# Fielding heuristics (no data behind them; they only order units, the panel shows the reasons).
# Unit stats grow about x1.8 per star (health and attack damage); NOT verified for Set 19.
STAR_POWER = {1: 1.0, 2: 1.8, 3: 3.24}
TRAIT_TIER_POINTS = 1.5  # one more active trait tier ~ a 1-cost 2-star's worth of power
ALIGN_POINTS = 2.0  # each unit of the top comp fielded: it is where the board is going
SWAP_PASSES = 2

LEVELLING_NAMES = {  # Blitz strategy types (decorative wording)
    "fast_8": "速 8",
    "fast_9": "速 9",
    "fast_10": "速 10",
    "roll_5": "5 级 D 牌",
    "roll_6": "6 级 D 牌",
    "roll_7": "7 级 D 牌",
    "standard": "标准运营",
}

NOTE_BOARDS = "8 人棋盘来自最近一次结算文件写入，可能落后一回合以上；备战席看不到"
NOTE_BENCH = ("备战席看不到：只用了场上的棋子，和不在场上、上回合在场或这之后买的棋子（买入要金币对上；金币显示卖掉的不算）："
              "可能在备战席，也可能已卖掉")
NOTE_STARS = "Blitz 统计的是终局棋盘：做到某星级的棋盘名次更好，部分是因为赢的人本来就更强，不全是因果"


# ------------------------------------------------------------------ lookups


class Lookup:
    """Set-data lookups built once per panel call (names, costs, item kinds, emblem traits)."""

    def __init__(self, setdata: SetData) -> None:
        self.setdata = setdata
        self.champs = setdata.champion_by_id()
        self.traits = setdata.trait_by_id()
        self.augs = setdata.augment_by_id()
        self.items = setdata.item_by_id()
        self.emblems = emblem_traits(setdata)
        self._recipes: dict[tuple[str, str], str] | None = None
        self._builds_into: dict[str, list[str]] | None = None
        self._memo: dict[tuple[str, str], Any] = {}  # (helper, item id) -> answer: the item helpers run per comp and copy

    @property
    def recipes(self) -> dict[tuple[str, str], str]:
        """(component, component) sorted -> the item they make (as ``items.recipes``)."""
        if self._recipes is None:
            self._recipes = {}
            for it in self.setdata.items:
                if len(it.composition) == 2:
                    self._recipes.setdefault(tuple(sorted(it.composition)), it.id)  # type: ignore[arg-type]
        return self._recipes

    def unit_name(self, uid: str) -> str:
        c = self.champs.get(uid)
        return c.name() if c else uid

    def cost(self, uid: str) -> int:
        c = self.champs.get(uid)
        return c.cost if c and isinstance(c.cost, int) and c.cost > 0 else DEFAULT_COST

    def weight(self, uid: str, core: bool = True) -> float:
        return (self.cost(uid) + COST_OFFSET) * (CORE_WEIGHT if core else 1.0)

    def unit_traits(self, uid: str) -> list[str]:
        c = self.champs.get(uid)
        return list(c.traits) if c else []

    def trait_name(self, tid: str) -> str:
        t = self.traits.get(tid)
        return t.name() if t else tid

    def name_part(self, key: str) -> str | None:
        """A part of a comp's name: a unit, a trait or an augment (a hero augment Blitz names the comp after), as
        SetData.name_part; None for an id with no name (the name leaves it out)."""
        for by in (self.champs, self.traits, self.augs):
            x = by.get(key)
            if x is not None:
                n = x.name()
                return n if n and n != key else None
        return None

    def item_name(self, iid: str) -> str:
        i = self.items.get(iid)
        return i.name() if i else iid

    def item_kind(self, iid: str) -> str:
        i = self.items.get(iid)
        return i.kind if i else "other"

    def base_item(self, iid: str) -> str:
        """A radiant item's normal version ("DA_InfinityEdgeRadiant" / "..._Radiant" -> "DA_InfinityEdge")."""
        hit = self._memo.get(("base", iid))
        if hit is None:
            hit = next((iid[: -len(s)] for s in ("_Radiant", "Radiant") if iid.endswith(s) and iid[: -len(s)] in self.items), iid)
            self._memo[("base", iid)] = hit
        return hit

    def tank_item(self, iid: str) -> bool:
        """The item (or its normal version) carries the client's tank category tag (``TANK_ITEM_TAG``)."""
        hit = self._memo.get(("tank", iid))
        if hit is None:
            i = self.items.get(self.base_item(iid))
            hit = self._memo[("tank", iid)] = bool(i) and TANK_ITEM_TAG in (i.tags or [])
        return hit

    def composition(self, iid: str) -> list[str]:
        i = self.items.get(iid)
        return list(i.composition) if i else []

    def match_kind(self, iid: str) -> str | None:
        """What ``item_match`` makes of an item: "completed" (completed and radiant items), "component" (Spatula
        and Frying Pan excluded: they make emblems), "emblem", or None for what suits anyone or is not a build
        choice (artifacts, support and other items: ``ITEM_NEUTRAL_KINDS``; Thief's Gloves and the crowns:
        ``stats.SPECIAL_ITEMS``)."""
        if ("kind", iid) in self._memo:
            return self._memo[("kind", iid)]
        out = self._match_kind(iid)
        self._memo[("kind", iid)] = out
        return out

    def _match_kind(self, iid: str) -> str | None:
        from .stats import SPECIAL_ITEMS

        kind = self.item_kind(iid)
        if kind in ITEM_NEUTRAL_KINDS or iid in SPECIAL_ITEMS or self.base_item(iid) in SPECIAL_ITEMS:
            return None
        i = self.items.get(iid)
        if i is not None and any(CONSUMABLE_TAG in t for t in i.tags or []):
            return None  # 光明版幸运装备宝箱 is kind "radiant" but opens into items: not a build choice
        if kind in ("completed", "radiant"):
            return "completed"
        if kind == "component":
            return None if iid in EMBLEM_BASES else "component"
        return "emblem" if kind == "emblem" else None

    @property
    def builds_into(self) -> dict[str, list[str]]:
        """component -> the completed items it is part of (``recipes``; no emblems, no special items)."""
        if self._builds_into is None:
            out: dict[str, list[str]] = {}
            for pair, item in self.recipes.items():
                if self.match_kind(item) != "completed":
                    continue
                for part in set(pair):
                    out.setdefault(part, []).append(item)
            self._builds_into = out
        return self._builds_into


def _lk(setdata: "SetData | Lookup") -> Lookup:
    return setdata if isinstance(setdata, Lookup) else Lookup(setdata)


def emblem_traits(setdata: SetData) -> dict[str, str]:
    """{emblem item id: trait id}: by id ("DA_Arcanist19_Emblem" -> "DA_Arcanist19", case-insensitive),
    else by name ("天才纹章" -> the trait named "天才"; some emblem ids are placeholders)."""
    by_lower = {t.id.lower(): t.id for t in setdata.traits}
    by_name = {t.name(): t.id for t in setdata.traits}
    out: dict[str, str] = {}
    for item in setdata.items:
        if item.kind != "emblem":
            continue
        stem = item.id[: -len("_Emblem")] if item.id.endswith("_Emblem") else ""
        tid = by_lower.get(stem.lower()) if stem else None
        if tid is None:
            name = item.name()
            tid = by_name.get(name[: -len("纹章")]) if name.endswith("纹章") else None
        if tid:
            out[item.id] = tid
    return out


def _hud_get(hud: Any, name: str) -> Any:
    if hud is None:
        return None
    if isinstance(hud, dict):
        return hud.get(name)
    return getattr(hud, name, None)


def _r(x: float | None, n: int = 3) -> float | None:
    return round(float(x), n) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


# ------------------------------------------------------------------ candidates


def _trait_id(raw: str) -> str:
    """MetaTFT writes traits as "DA_Arcanist19_1" (trait + tier); Blitz as the bare id."""
    head, _, tail = raw.rpartition("_")
    return head if head and tail.isdigit() else raw


def _trait_tier(raw: str) -> int | None:
    """The tier in a MetaTFT trait entry ("DA_Arcanist19_2" -> 2), None for a bare id."""
    head, _, tail = raw.rpartition("_")
    return int(tail) if head and tail.isdigit() else None


def _emblem_stats(b: dict[str, Any], lk: Lookup) -> tuple[dict[str, dict[str, Any]], float | None]:
    """Blitz items_stats rows of emblems ({emblem: {avg_place, games, pick_rate, gain, holders}}) and the
    comp's mean item-row gain (rows weighted n / (n + GAIN_SHRINK_GAMES), as stats.unit_prior_gain):
    every row of a comp is better than the comp's average (end-of-game holding bias), so an emblem row is
    judged against that mean, not against 0."""
    from .stats import GAIN_SHRINK_GAMES

    comp_avg = ((b.get("stats") or {}) if isinstance(b.get("stats"), dict) else {}).get("avg_placement")
    if not isinstance(comp_avg, (int, float)):
        return {}, None
    out: dict[str, dict[str, Any]] = {}
    wsum = gsum = 0.0
    for it in b.get("items_stats") or []:
        if not isinstance(it, dict) or not isinstance(it.get("avg_placement"), (int, float)):
            continue
        n = float(it.get("nb_games") or 0)
        gain = float(it["avg_placement"]) - float(comp_avg)
        w = n / (n + GAIN_SHRINK_GAMES) if n > 0 else 0.0
        wsum, gsum = wsum + w, gsum + w * gain
        if it.get("id") in lk.emblems or it.get("type") == "emblem":
            out[str(it["id"])] = {
                "avg_place": round(float(it["avg_placement"]), 3), "comp_avg": round(float(comp_avg), 3), "gain": round(gain, 3),
                "games": int(n), "pick_rate": it.get("pick_rate"),
                "holders": [{"id": h["id"], "avg_place": _r(h.get("avg_placement")), "pick_rate": _r(h.get("pick_rate"))}
                            for h in sorted((h for h in it.get("holders") or [] if isinstance(h, dict) and h.get("id")),
                                            key=lambda h: -(h.get("pick_rate") or 0))],
            }
    return out, (round(gsum / wsum, 3) if wsum else None)


def _blitz_name(comp: dict[str, Any], lk: Lookup) -> str:
    parts = [p for p in (lk.name_part(k) for k in comp.get("name_ids") or [] if isinstance(k, str)) if p]
    return " · ".join(parts) or str(comp.get("slug") or comp.get("id"))


def _signature(name_ids: Any, lk: Lookup) -> list[str]:
    """The champions in a comp's name (Blitz ``name_ids`` / MetaTFT ``name_parts``): the unit the comp
    is built around, which tells its variants apart (大触打击乐 · 德莱文 / 大触打击乐 · 悠米)."""
    return [k for k in name_ids or [] if isinstance(k, str) and k in lk.champs]


def _add_holder(holders: dict[str, list[str]], item: str, unit: str) -> None:
    lst = holders.setdefault(item, [])
    if unit not in lst:
        lst.append(unit)


def _build_items(builds: dict[str, list[list[str]]]) -> tuple[dict[str, list[str]], dict[str, float]]:
    """Holders ({item: [unit]}) and fit ({item: 1.0}) from recommended builds."""
    holders: dict[str, list[str]] = {}
    fit: dict[str, float] = {}
    for unit, sets in builds.items():
        for s in sets:
            for i in s:
                _add_holder(holders, i, unit)
                fit[i] = 1.0
    return holders, fit


def _left_out(items: list[str], uid: str, rules: dict[str, Any], taken: dict[str, Any], lk: Lookup) -> bool:
    """A build the comp's effect rules leave an item out of (``items.build_reasons``; another unit's items taken)."""
    from .items import build_reasons

    return bool(build_reasons(items, uid, rules, lk, {g: t for g, t in taken.items() if t[0] != uid})[1])


def _from_blitz(b: dict[str, Any], m: dict[str, Any] | None, lk: Lookup) -> dict[str, Any]:
    units, seen = [], set()
    for u in b.get("units") or []:
        uid = u.get("id") if isinstance(u, dict) else None
        if not uid or uid in seen:
            continue
        seen.add(uid)
        star = u.get("star_level")
        units.append({"id": uid, "core": bool(u.get("core")), "star": star if isinstance(star, int) else None,
                      "items": [i for i in u.get("items") or [] if isinstance(i, str)]})
    if units and not any(u["core"] for u in units):
        for u in units:  # no core flags at all: every unit is core
            u["core"] = True
    builds: dict[str, list[list[str]]] = {}
    for u in units:
        if u["items"]:
            builds.setdefault(u["id"], []).append(u["items"])
    # the comp's effect rules (items.effect_reason, set at the load: tanks.py): a linked MetaTFT build they leave an item out
    # of (that comp's own main carry and damage may differ) adds nothing
    rules = b.get("effects") if isinstance(b.get("effects"), dict) else None
    taken = (rules or {}).get("taken") or {}
    for bd in (m or {}).get("builds") or []:
        if isinstance(bd, dict) and bd.get("unit") and isinstance(bd.get("items"), list):
            items = [str(i) for i in bd["items"]]
            if rules and _left_out(items, bd["unit"], rules, taken, lk):
                continue
            builds.setdefault(bd["unit"], []).append(items)
    # the comp's main tanks (tanks.py, set at the load): their one build is the one by their statistics, the linked
    # MetaTFT comp's builds of them do not add to it
    main_tanks = [u["id"] for u in sorted((u for u in b.get("units") or [] if isinstance(u, dict) and isinstance(u.get("tank"), dict)),
                                          key=lambda u: u["tank"].get("rank") or 0)]
    for uid in main_tanks:
        builds[uid] = builds.get(uid, [])[:1]
    holders, fit = _build_items(builds)
    unit_picks: dict[str, dict[str, float]] = {}  # {unit: {item: share of the comp's boards where this unit carries it}}
    for it in b.get("items_stats") or []:
        if not isinstance(it, dict) or not it.get("id"):
            continue
        pick = it.get("pick_rate") if isinstance(it.get("pick_rate"), (int, float)) else 0.0
        if pick >= ITEM_PICK_MIN:
            fit[it["id"]] = max(fit.get(it["id"], 0.0), round(min(1.0, pick / ITEM_PICK_FULL), 3))
        hs = [h for h in it.get("holders") or [] if isinstance(h, dict) and h.get("id")]
        for h in sorted(hs, key=lambda h: -(h.get("pick_rate") or 0)):
            share = h.get("pick_rate") if isinstance(h.get("pick_rate"), (int, float)) else 0.0
            if share >= HOLDER_MIN:
                _add_holder(holders, it["id"], h["id"])
            if pick * share >= ITEM_PICK_MIN:
                unit_picks.setdefault(h["id"], {})[it["id"]] = round(pick * share, 4)
    link = b.get("metatft") if isinstance(b.get("metatft"), dict) else None
    mid = str(link["id"]) if link and link.get("id") is not None else None
    stats = b.get("stats") if isinstance(b.get("stats"), dict) else {}
    strategy = b.get("strategy") if isinstance(b.get("strategy"), dict) else {}
    kind = strategy.get("type") or next((t for t in b.get("tags") or [] if t in LEVELLING_NAMES), "")
    carries = [u for u in b.get("carry_units") or [] if isinstance(u, str)] or [u["id"] for u in units if u["items"]]
    conditions = [dict(c, kind="win") for c in b.get("win_conditions") or [] if isinstance(c, dict)]
    conditions += [dict(c, kind="play") for c in b.get("play_conditions") or [] if isinstance(c, dict)]
    key = "blitz:" + str(b.get("id"))
    emblems, item_prior = _emblem_stats(b, lk)
    trait_tiers = {t["id"]: t["tier"] for t in b.get("traits") or [] if isinstance(t, dict) and t.get("id") and isinstance(t.get("tier"), int)}
    for raw in (m or {}).get("traits") or []:
        if isinstance(raw, str) and _trait_tier(raw) is not None:
            trait_tiers.setdefault(_trait_id(raw), _trait_tier(raw))  # type: ignore[arg-type]
    return {
        "key": key,
        "source": "blitz",
        "id": str(b.get("id")),
        "blitz_id": str(b.get("id")),
        "metatft_id": mid,
        "name": _blitz_name(b, lk),
        "signature": _signature(b.get("name_ids"), lk),
        "name_traits": [k for k in b.get("name_ids") or [] if isinstance(k, str) and k in lk.traits],
        "units": units,
        "carries": carries,
        "builds": builds,
        "main_tanks": main_tanks,
        "effects": rules,  # items.effect_rules of the comp (tanks.py)
        "holders": holders,
        "item_fit": fit,
        "traits": [t["id"] for t in b.get("traits") or [] if isinstance(t, dict) and t.get("id")],
        "avg_place": _r(stats.get("avg_placement"), 4),
        "games": stats.get("nb_games") if isinstance(stats.get("nb_games"), int) else None,
        "place_source": "blitz",
        "metatft_avg_place": _r((m or {}).get("avg_place"), 4),
        "metatft_games": (m or {}).get("games"),
        "levelling": LEVELLING_NAMES.get(kind, kind or ""),
        # the comp's tier by statistics: Blitz's own (1-5 as S-D); a MetaTFT comp gets one from its average (candidates)
        "tier": BLITZ_TIER.get(stats.get("tier")) if isinstance(stats.get("tier"), int) else None,
        "tier_source": "blitz" if isinstance(stats.get("tier"), int) else None,
        "conditions": conditions,
        "tags": [str(t) for t in stats.get("tags") or []],
        "family": ("metatft:" + mid) if mid else key,
        "trait_tiers": trait_tiers,
        "augments": [a for a in b.get("augments") or [] if isinstance(a, str)],
        "needs_augments": [],  # a Blitz guide is played without any one augment
        "augment_tiers": {},
        "emblem_stats": emblems,
        "item_prior": item_prior,
        "unit_picks": unit_picks,
        # each item's share of the comp's boards (any holder) and their average placement: the core item's cost (core_item)
        "item_stats": {it["id"]: {"share": it["pick_rate"], "avg": it["avg_placement"]} for it in b.get("items_stats") or []
                       if isinstance(it, dict) and it.get("id") and isinstance(it.get("pick_rate"), (int, float))
                       and isinstance(it.get("avg_placement"), (int, float))},
    }


def build_carries(builds: Iterable[dict[str, Any]] | None, signature: Sequence[str], lk: Lookup) -> list[str]:
    """The units of MetaTFT item builds (``[{unit, items, games}]``), main carry first: units whose
    builds are mostly damage items before frontline units (more than half their items, by games,
    tank-tagged: ``TANK_ITEM_TAG``), the comp's signature units (in its name) first within each, then
    most build games. Build games alone put a tank first (大触打击乐 · 德莱文: 布隆 760 games, 德莱文 630)."""
    games: dict[str, int] = {}
    tank: dict[str, float] = {}
    total: dict[str, float] = {}
    for bd in builds or []:
        if not isinstance(bd, dict) or not bd.get("unit") or not isinstance(bd.get("items"), list):
            continue
        uid, n = str(bd["unit"]), int(bd.get("games") or 0)
        w = max(n, 1)
        games[uid] = games.get(uid, 0) + n
        items = [str(i) for i in bd["items"] if i]
        tank[uid] = tank.get(uid, 0.0) + w * sum(1 for i in items if lk.tank_item(i))
        total[uid] = total.get(uid, 0.0) + w * len(items)
    sig = list(signature or [])
    return sorted(games, key=lambda u: (total[u] > 0 and tank[u] / total[u] > 0.5, u not in sig, -games[u]))


def _from_metatft(m: dict[str, Any], lk: Lookup) -> dict[str, Any]:
    units, seen = [], set()
    for uid in m.get("units") or []:
        if isinstance(uid, str) and uid not in seen:
            seen.add(uid)
            units.append({"id": uid, "core": True, "star": None, "items": []})
    builds: dict[str, list[list[str]]] = {}
    for bd in m.get("builds") or []:
        if not isinstance(bd, dict) or not bd.get("unit") or not isinstance(bd.get("items"), list):
            continue
        builds.setdefault(bd["unit"], []).append([str(i) for i in bd["items"]])
        if bd["unit"] not in seen:  # flex: only in the builds
            seen.add(bd["unit"])
            units.append({"id": bd["unit"], "core": False, "star": None, "items": []})
    holders, fit = _build_items(builds)
    mid = str(m.get("id"))
    key = "metatft:" + mid
    return {
        "key": key,
        "source": "metatft",
        "id": mid,
        "blitz_id": None,
        "metatft_id": mid,
        "name": comp_name(m, lk.setdata),
        "signature": _signature(m.get("name_parts"), lk),
        "name_traits": [k for k in m.get("name_parts") or [] if isinstance(k, str) and k in lk.traits],
        "units": units,
        "carries": build_carries(m.get("builds"), _signature(m.get("name_parts"), lk), lk),
        "builds": builds,
        "main_tanks": [bd["unit"] for bd in sorted((bd for bd in m.get("builds") or [] if isinstance(bd, dict) and isinstance(bd.get("tank"), dict)),
                                                   key=lambda bd: bd["tank"].get("rank") or 0)],  # tanks.py
        "effects": m.get("effects") if isinstance(m.get("effects"), dict) else None,  # items.effect_rules (tanks.py)
        "holders": holders,
        "item_fit": fit,
        "traits": [_trait_id(t) for t in m.get("traits") or [] if isinstance(t, str)],
        "avg_place": _r(m.get("avg_place"), 4),
        "games": int(m["games"]) if isinstance(m.get("games"), (int, float)) else None,
        "place_source": "metatft",
        "metatft_avg_place": _r(m.get("avg_place"), 4),
        "metatft_games": m.get("games"),
        "levelling": str(m.get("levelling") or ""),
        "conditions": [],
        "tags": [],
        "family": key,
        "trait_tiers": {_trait_id(t): _trait_tier(t) for t in m.get("traits") or [] if isinstance(t, str) and _trait_tier(t) is not None},
        "augments": [],
        # the augments MetaTFT clustered this comp on (``extstats.cluster_augments``: a hero augment): played only by whoever took it
        "needs_augments": [a for a in m.get("augments") or [] if isinstance(a, str)],
        "augment_tiers": {},
        "emblem_stats": {},
        "item_prior": None,
        "unit_picks": {},
        # MetaTFT's builds with their games and average placement: the core item's share and cost (core_item)
        "build_stats": [{"unit": str(bd["unit"]), "items": [str(i) for i in bd["items"]], "games": bd.get("games"), "avg": bd.get("avg_place")}
                        for bd in m.get("builds") or [] if isinstance(bd, dict) and bd.get("unit") and isinstance(bd.get("items"), list)
                        and isinstance(bd.get("games"), (int, float)) and isinstance(bd.get("avg_place"), (int, float))],
    }


def candidates(bundle: dict[str, Any] | None, blitz: dict[str, Any] | None, setdata: "SetData | Lookup",
               comp_guides: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Every Blitz comp plus the MetaTFT comps no Blitz comp links to, in one normalised shape:

    ``{key, source, id, blitz_id, metatft_id, name, signature (champion ids in the name), units:
    [{id, core, star, items}], carries,
    builds: {unit: [[item]]}, holders: {item: [unit]}, item_fit: {item: 0..1}, traits,
    avg_place, games, place_source, metatft_avg_place, metatft_games, levelling, conditions
    (Blitz win/play conditions with ``kind``), tags, family, trait_tiers ({trait: tier the comp plays}),
    augments (Blitz top augments), augment_tiers ({augment: MetaTFT in-comp letter}), guide (the MetaTFT
    guide's ``augments.guide_fit``, None when unchecked), emblem_stats (Blitz emblem rows: {emblem:
    {avg_place, comp_avg, gain, games, pick_rate, holders}}), item_prior (the comp's mean Blitz item-row
    gain), unit_picks ({unit: {item: share of the comp's Blitz boards where the unit carries it}}), carriers
    (``item_carriers``: the comp's item holders for ``item_match``), utility_fills (missing effects; each carrier
    has its own subset and shown_build), utility_fill (the wound entry, also on its carrier as fill)}``. ``comp_guides``
    (``augments.load_comp_guides``): the in-comp letters count only from a guide whose title names the
    comp (``augments.comp_letters``); without it the bundle's letters count unchecked."""
    lk = _lk(setdata)
    meta = {str(c.get("id")): c for c in (bundle or {}).get("comps") or [] if isinstance(c, dict) and c.get("units")}
    out, linked = [], set()
    for b in (blitz or {}).get("comps") or []:
        if not isinstance(b, dict) or not b.get("units"):
            continue
        link = b.get("metatft") if isinstance(b.get("metatft"), dict) else None
        m = meta.get(str(link.get("id"))) if link else None
        if m is not None:
            linked.add(str(link.get("id")))
        out.append(_from_blitz(b, m, lk))
    for mid, m in meta.items():
        if mid not in linked:
            out.append(_from_metatft(m, lk))
    from .augments import comp_letters
    from .items import utility_builds

    played = unit_item_fits((bundle or {}).get("unit_items"))
    for c in out:
        mid = c.get("metatft_id")
        c["augment_tiers"], c["guide"] = comp_letters(mid, bundle, comp_guides, lk.setdata, meta.get(str(mid))) if mid is not None else ({}, None)
        c["main_carry"] = pick_main_carry(c, played, lk)
        c["carriers"] = item_carriers(c, played, lk)
        fills, shown = utility_builds(c, lk, bundle, blitz)
        c["utility_fills"] = fills
        c["utility_fill"] = next((f for f in fills if f["group"] == "wound"), None)
        for h in c["carriers"]:
            h["shown_build"] = shown[h["id"]]
            h["utility_fills"] = [f for f in fills if f["unit"] == h["id"]]
            if c["utility_fill"] and c["utility_fill"]["unit"] == h["id"]:
                h["fill"] = c["utility_fill"]
        c["core_item"] = core_item(c, lk)
    # a MetaTFT comp has no letter: the tier whose Blitz comps place like it (the 阵容表's rule, home.metatft_tiered)
    cuts = tier_cutoffs([{"tier": c.get("tier"), "avg_place": c.get("avg_place")} for c in out if c.get("tier_source") == "blitz"])
    for c in out:
        if c.get("tier") is None and isinstance(c.get("avg_place"), (int, float)) and cuts:
            c["tier"] = next((t for t, hi in cuts if float(c["avg_place"]) <= hi), None)
            c["tier_source"] = "metatft_avg" if c["tier"] else None
    same_comps(out, lk)
    return out


SAME_COMP_MIN = 0.6  # shared units / the larger comp's units: "most of the core units overlap" (Ray 2026-11-30, same_comps)


def main_traits(comp: dict[str, Any], setdata: "SetData | Lookup") -> set[str]:
    """The traits a comp is built on: its active traits (a trait of one unit aside) with the most units, all of them on
    a tie (爵士乐 3 · 离子火花 3 · 主唱 2 → both)."""
    from .augments import board_traits

    lk = _lk(setdata)
    one = {t.id for t in lk.setdata.traits if list(t.breakpoints or []) == [1]}
    counts = {t: v["count"] for t, v in board_traits(comp.get("units") or [], lk.setdata).items() if v["tier"] >= 1 and t not in one}
    top = max(counts.values(), default=0)
    return {t for t, n in counts.items() if n == top} if top else set()


def same_comp(a: dict[str, Any], b: dict[str, Any], setdata: "SetData | Lookup", _traits: dict[str, set[str]] | None = None) -> bool:
    """Two candidates are one comp (Ray 2026-11-30: 一样的阵容只保留一个): one display name (two sources' copies), or one
    main carry and a main trait in common (``main_traits``) with most of their units shared (``SAME_COMP_MIN`` of the
    larger comp: the flex unit or two differ - 离子火花 · 金克丝 · 格温 / · 安妮 / · 伊莉丝); 爵士乐 · 金克丝 (3 of its 9
    units in 离子火花 · 金克丝) is another comp, and so is any comp of another main carry."""
    if _same_name(a.get("name")) and _same_name(a.get("name")) == _same_name(b.get("name")):
        return True
    ca, cb = main_carry(a), main_carry(b)
    if not ca or ca != cb:
        return False
    ua, ub = {u["id"] for u in a.get("units") or []}, {u["id"] for u in b.get("units") or []}
    if not ua or not ub or len(ua & ub) < SAME_COMP_MIN * max(len(ua), len(ub)):
        return False
    ta = _traits[a["key"]] if _traits is not None else main_traits(a, setdata)
    tb = _traits[b["key"]] if _traits is not None else main_traits(b, setdata)
    return bool(ta & tb)


def _family_order(c: dict[str, Any]) -> tuple[Any, ...]:
    """Which copy of one comp stands for it out of a game: the better tier, then the better average place, then more
    games (the 阵容表's order)."""
    avg = c.get("avg_place")
    return (TIER_ORDER.get(str(c.get("tier") or ""), 9), float(avg) if isinstance(avg, (int, float)) else 9.0,
            -(c.get("games") or 0), str(c.get("key")))


def same_comps(cands: list[dict[str, Any]], setdata: "SetData | Lookup") -> None:
    """Sets every candidate's ``family`` (in place): the key of the copy that stands for its comp, so each list shows
    one entry per family and the others are its variants (``variants_of``). In ``_family_order`` each comp joins the
    first family whose head (its first copy) it is ``same_comp`` with, else heads one of its own: every copy is like
    the head itself - not by a chain (国风 · 霞 · 加里奥 ~ · 经纪人 ~ · 厄运小姐 ~ · 艾克 put 艾克's board, 4 of 9 units
    of 加里奥's, under it in a transitive first version). Replaces the old family (Blitz variants of one MetaTFT comp),
    which could join two main carries."""
    order = sorted(cands, key=_family_order)
    traits = {c["key"]: main_traits(c, setdata) for c in order}
    heads: list[dict[str, Any]] = []
    named: dict[str, str] = {}  # a display name -> the family a comp of that name is in: one name, one entry
    for c in order:
        n = _same_name(c.get("name"))
        fam = named.get(n) if n else None
        if fam is None:
            head = next((h for h in heads if same_comp(h, c, setdata, traits)), None)
            if head is None:
                heads.append(c)
            fam = (head or c)["key"]
        c["family"] = fam
        if n:
            named.setdefault(n, fam)


def variants_of(comp: dict[str, Any] | None, cands: Sequence[dict[str, Any]], lk: Any = None) -> list[dict[str, Any]]:
    """The other copies of ``comp``'s comp (its family, ``same_comps``), best first by ``_family_order``: ``[{key, name,
    source, tier, avg_place, games, plus (unit names it has and ``comp`` has not), minus (the other way)}]``."""
    if not comp:
        return []
    fam = comp.get("family") or comp.get("key")
    mine = [u["id"] for u in comp.get("units") or []]
    name = (lambda u: lk.unit_name(u)) if lk is not None else (lambda u: u)
    out = []
    for c in sorted((c for c in cands if (c.get("family") or c.get("key")) == fam and c.get("key") != comp.get("key")), key=_family_order):
        theirs = [u["id"] for u in c.get("units") or []]
        out.append({"key": c["key"], "name": c.get("name"), "source": c.get("source"), "tier": c.get("tier"),
                    "avg_place": c.get("avg_place"), "games": c.get("games"),
                    "plus": [name(u) for u in theirs if u not in mine], "minus": [name(u) for u in mine if u not in theirs]})
    return out


BLITZ_TIER = {1: "S", 2: "A", 3: "B", 4: "C", 5: "D"}  # Blitz's tier number as the letter the 阵容表 shows
TIER_ORDER = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}


def tier_cutoffs(rows: list[dict[str, Any]]) -> list[tuple[str, float]]:
    """(tier, highest average place of it) from rated rows: the median average place of each tier present, the cut
    between two neighbouring tiers half way between their medians; the last tier takes everything worse."""
    by: dict[str, list[float]] = {}
    for r in rows:
        if r.get("tier") in TIER_ORDER and isinstance(r.get("avg_place"), (int, float)):
            by.setdefault(r["tier"], []).append(float(r["avg_place"]))
    tiers = sorted(by, key=lambda t: TIER_ORDER[t])
    meds = [sorted(by[t])[len(by[t]) // 2] if len(by[t]) % 2 else sum(sorted(by[t])[len(by[t]) // 2 - 1:len(by[t]) // 2 + 1]) / 2 for t in tiers]
    return [(t, (meds[i] + meds[i + 1]) / 2 if i + 1 < len(tiers) else 99.0) for i, t in enumerate(tiers)]


def core_item(comp: dict[str, Any], setdata: "SetData | Lookup") -> dict[str, Any] | None:
    """The main carry's core item and what missing it costs (CORE_ITEM_SHARE): ``{unit, item, name, parts, share (of
    the comp's boards with it on the carry), with, without (their average placements), games_without, loss (places,
    shrunk), source}``, None without one. From the comp's own boards: Blitz items_stats (share on the carry = the item's
    pick rate x the carry's share of its copies; with / without from the item's boards and the comp's average), else
    MetaTFT's builds of the carry (games and average placement per three-item build)."""
    lk = _lk(setdata)
    carry = main_carry(comp)
    if not carry:
        return None
    build = {lk.base_item(i) for s in (comp.get("builds") or {}).get(carry) or [] for i in s or [] if lk.match_kind(i) == "completed"}
    rows: list[tuple[float, str, float, float, float, float, str]] = []  # (share on the carry, item, f, with, without, n without, source)
    stats, picks = comp.get("item_stats") or {}, (comp.get("unit_picks") or {}).get(carry) or {}
    avg, games = comp.get("avg_place"), comp.get("games")
    if stats and isinstance(avg, (int, float)) and isinstance(games, int) and games > 0:
        for iid, st in stats.items():
            base = lk.base_item(iid)
            f, a = float(st["share"]), float(st["avg"])
            if base in build and 0 < f < 1 and base not in {r[1] for r in rows}:
                rows.append((float(picks.get(iid, 0.0)), base, f, a, (avg - f * a) / (1 - f), (1 - f) * games, "blitz"))
    else:
        bs = [b for b in comp.get("build_stats") or [] if b.get("unit") == carry and b.get("games")]
        total = sum(float(b["games"]) for b in bs)
        for base in build:
            on = [b for b in bs if base in {lk.base_item(i) for i in b["items"]}]
            n = sum(float(b["games"]) for b in on)
            if total <= 0 or n <= 0 or n >= total:
                continue
            a = sum(float(b["games"]) * float(b["avg"]) for b in on) / n
            w = sum(float(b["games"]) * float(b["avg"]) for b in bs if b not in on) / (total - n)
            rows.append((n / total, base, n / total, a, w, total - n, "metatft"))
    if not rows:
        return None
    share, iid, f, a, w, n_w, src = max(rows, key=lambda r: (r[0], r[1]))
    if share < CORE_ITEM_SHARE:
        return None
    loss = max(0.0, f * (w - a)) * n_w / (n_w + PRIOR_GAMES)
    item = lk.items.get(iid)
    return {"unit": carry, "item": iid, "name": lk.item_name(iid), "parts": list(getattr(item, "composition", None) or []),
            "share": round(share, 3), "with": round(a, 3), "without": round(w, 3), "games_without": int(round(n_w)),
            "loss": round(loss, 3), "source": src}


def core_item_term(core: dict[str, Any] | None, mine: dict[str, Any], setdata: "SetData | Lookup") -> dict[str, Any]:
    """The score term of the main carry's core item (``core_item``) against my items (``held_items``): ``{points, item,
    name, unit, unit_name, held, craftable, have (its components in hand), need (the ones still missing), loss}``; 0 points
    when there is no core item, when a copy is held (board or bench, a radiant one too) or its two components are in hand,
    else -W_STRENGTH x its loss."""
    lk = _lk(setdata)
    if not core:
        return {"points": 0.0, "item": None}
    held = any(lk.base_item(str(r.get("id"))) == core["item"] for r in mine.get("completed") or [])
    comps_in_hand = [str(r.get("id")) for r in mine.get("components") or []]
    have, need, pool = [], [], list(comps_in_hand)
    for p in core.get("parts") or []:
        if p in pool:
            pool.remove(p)
            have.append(p)
        else:
            need.append(p)
    craftable = bool(core.get("parts")) and not need
    pts = 0.0 if held or craftable else -round(W_STRENGTH * float(core.get("loss") or 0.0), 3)
    return {"points": pts, "item": core["item"], "name": core["name"], "unit": core["unit"], "unit_name": lk.unit_name(core["unit"]),
            "held": held, "craftable": craftable, "have": [lk.item_name(p) for p in have], "need": [lk.item_name(p) for p in need],
            "loss": core.get("loss"), "share": core.get("share"), "source": core.get("source")}


def _pick_fit(share: float) -> float:
    """A share of boards carrying an item as a fit: 0 below ITEM_PICK_MIN, share / ITEM_PICK_FULL up to 1."""
    return round(min(1.0, share / ITEM_PICK_FULL), 3) if share >= ITEM_PICK_MIN else 0.0


def unit_item_fits(table: dict[str, Any] | None) -> dict[str, dict[str, float]]:
    """{unit: {item: fit}} from the MetaTFT unit-item table (``bundle["unit_items"]``): the share of the unit's
    games in which it held the item, as a fit (``_pick_fit``, the scale of Blitz pick rates: the share of boards
    carrying it). Empty without the table."""
    if not isinstance(table, dict) or not isinstance(table.get("units"), dict):
        return {}
    out: dict[str, dict[str, float]] = {}
    for uid, rows in (table.get("unit_items") or {}).items():
        n = (table["units"].get(uid) or {}).get("games")
        if not isinstance(n, (int, float)) or n <= 0 or not isinstance(rows, dict):
            continue
        fits = {iid: _pick_fit(float(r.get("games") or 0) / n) for iid, r in rows.items() if isinstance(r, dict)}
        out[uid] = {k: v for k, v in fits.items() if v > 0}
    return out


def _tank_share(weights: dict[str, float], lk: Lookup) -> float | None:
    total = sum(weights.values())
    return sum(w for i, w in weights.items() if lk.tank_item(i)) / total if total > 0 else None


def main_carry(comp: dict[str, Any]) -> str | None:
    """The comp's main carry: ``pick_main_carry``'s answer stored on the candidate (``candidates``), else its first
    carry (Blitz carry_units, MetaTFT build order), else its first signature unit (in its name); None for a comp
    with neither. One definition for the missing-carry term, the item holders and the target hold
    (``panel.hold_target`` counts rivals around one main carry as one challenger)."""
    if comp.get("main_carry"):
        return comp["main_carry"]
    return next(iter(comp.get("carries") or []), None) or next(iter(comp.get("signature") or []), None)


def _unit_tank(uid: str, comp: dict[str, Any], played: dict[str, dict[str, float]] | None, lk: Lookup) -> bool:
    """A unit is a tank in the comp when more than half its build items carry TANK_ITEM_TAG (else of the items it
    carries in the comp's Blitz rows, else of its played items, by fit): the rule ``item_carriers`` marks holders by."""
    sets = [s for s in (comp.get("builds") or {}).get(uid) or [] if s]
    counts: dict[str, float] = {}
    for s in sets:
        for i in s:
            if lk.match_kind(i) == "completed":
                counts[lk.base_item(i)] = counts.get(lk.base_item(i), 0.0) + 1.0
    share = _tank_share(counts, lk)
    if share is None:
        share = _tank_share({lk.base_item(i): v for i, v in ((comp.get("unit_picks") or {}).get(uid) or {}).items()}, lk)
    if share is None:
        share = _tank_share({lk.base_item(i): v for i, v in ((played or {}).get(uid) or {}).items() if lk.match_kind(i) == "completed"}, lk)
    return bool(share is not None and share > 0.5)


def pick_main_carry(comp: dict[str, Any], played: dict[str, dict[str, float]] | None, setdata: "SetData | Lookup") -> str | None:
    """The comp's main carry: its first carry (Blitz carry_units, MetaTFT build order) that is not a tank
    (``_unit_tank``), else its first carry, else its first signature unit. Blitz lists a tank first in some comps
    (古典乐 · 锤石: carry_units starts with 锤石, whose build is tank items): counted as the main carry, the damage
    carry 烬 took my damage items at the side holders' share only."""
    lk = _lk(setdata)
    carries = [u for u in comp.get("carries") or [] if u]
    first = next((u for u in carries if not _unit_tank(u, comp, played, lk)), None)
    return first or next(iter(carries), None) or next(iter(comp.get("signature") or []), None)


# An unlockable unit costing more than the shop's top tier (Set 19's 7-costs 纳什男爵, 洛, 史密奇, 娑娜, drawn as 5-costs
# once unlocked) is no item holder while I do not have it: its unlock comes late if at all, and four real games of
# 2026-11-26 credited 74 items to 纳什男爵 / 史密奇 nobody had (古典乐 · 烬 at 10/10 with 饮血剑 and 泰坦的坚决 "for"
# 史密奇). The other 28 unlockables (1-5 costs: 金克丝, 迦娜, 格温, 锤石 ...) are main carries of many comps and stay.
UNLOCK_ONLY_COST = 6


def unlock_only(uid: str, setdata: "SetData | Lookup") -> bool:
    """An unlockable unit costing UNLOCK_ONLY_COST or more (Set 19's 7-costs such as 纳什男爵, 史密奇)."""
    c = _lk(setdata).champs.get(uid)
    return bool(c is not None and c.unlockable and isinstance(c.cost, int) and c.cost >= UNLOCK_ONLY_COST)


def item_carriers(comp: dict[str, Any], played: dict[str, dict[str, float]] | None, setdata: "SetData | Lookup") -> list[dict[str, Any]]:
    """The comp's item holders for ``item_match``, the main carry first: ``[{id, main, role, tank, unlockable, build,
    core, copies, fit}]``, the first ITEM_HOLDERS_MAX, an unlock-only unit (``unlock_only``: 纳什男爵, 史密奇) not
    counted among them (``item_match`` leaves it out while I do not have it, and the next holder takes its place).

    Holders: the comp's carries (Blitz carry_units, MetaTFT build order: ``carries``), the units of its
    recommended builds, and units carrying an item on ITEM_PICK_MIN+ of the comp's Blitz boards (``unit_picks``).
    ``main``: the comp's ``main_carry`` (the unit the missing-carry term calls the main carry).
    ``role``: "main", "second" (another carry or a unit with a build), "pick" (only in ``unit_picks``).
    ``build``: its first recommended build (the Blitz guide's, else MetaTFT's); ``core``: every item of its builds
    (radiants as their normal version); ``copies``: {core item: the most copies one of its builds lists} (死亡之刃 x2
    -> 2). ``fit``: {item: [fit, source]} for the other items: the share of the
    comp's Blitz boards where this unit carries it ("blitz"), else the share of the unit's MetaTFT games with it
    ("metatft", ``played``: ``unit_item_fits``), as a fit (``_pick_fit``). ``tank``: ``_unit_tank``."""
    lk = _lk(setdata)
    played = played or {}
    builds = comp.get("builds") or {}
    picks = comp.get("unit_picks") or {}
    main = main_carry(comp)
    order: list[str] = []
    for uid in [main] + list(comp.get("carries") or []) + list(builds) + sorted(picks, key=lambda u: -sum(picks[u].values())):
        if uid and uid not in order:
            order.append(uid)
    out = []
    carries = set(comp.get("carries") or [])
    taken, regular = [], 0
    for uid in order:  # an unlock-only unit is kept but not counted: item_match drops it while I do not have it
        if regular >= int(ITEM_HOLDERS_MAX):
            break
        taken.append(uid)
        regular += 0 if unlock_only(uid, lk) else 1
    for uid in taken:
        sets = [s for s in builds.get(uid) or [] if s]
        core = sorted({lk.base_item(i) for s in sets for i in s if lk.match_kind(i) == "completed"})
        fit: dict[str, list[Any]] = {}
        for iid, v in (played.get(uid) or {}).items():
            fit[lk.base_item(iid)] = [v, "metatft"]
        for iid, share in (picks.get(uid) or {}).items():
            v = _pick_fit(share)
            if v > 0 and v >= (fit.get(lk.base_item(iid)) or [0.0])[0]:
                fit[lk.base_item(iid)] = [v, "blitz"]
        copies: dict[str, int] = {}
        for s in sets:
            per: dict[str, int] = {}
            for i in s:
                if lk.match_kind(i) == "completed":
                    per[lk.base_item(i)] = per.get(lk.base_item(i), 0) + 1
            for b, n in per.items():
                copies[b] = max(copies.get(b, 0), n)
        role = "main" if uid == main else "second" if uid in carries or uid in builds else "pick"
        out.append({"id": uid, "main": uid == main, "role": role, "tank": _unit_tank(uid, comp, played, lk), "unlockable": unlock_only(uid, lk),
                    "build": [i for i in (sets[0] if sets else []) if lk.match_kind(i) == "completed"], "core": core,
                    "copies": copies, "fit": {k: v for k, v in fit.items() if k not in core}})
    return out


def as_candidate(comp: dict[str, Any], setdata: "SetData | Lookup") -> dict[str, Any]:
    """A normalised candidate from a candidate, a raw Blitz comp or a raw MetaTFT comp."""
    if "key" in comp and "family" in comp:
        return comp
    lk = _lk(setdata)
    units = comp.get("units") or []
    if units and isinstance(units[0], dict):
        return _from_blitz(comp, None, lk)
    return _from_metatft(comp, lk)


# ------------------------------------------------------------------ the player


def holdings_from_match(match: dict[str, Any] | None) -> Holdings:
    """Holdings from ``state["match"]`` alone (board = lower bound, ledger = upper bound)."""
    if not match:
        return make_holdings(None, None)
    me = match.get("me") or {}
    return make_holdings(match.get("ledger"), me.get("board") or [], None, bool(match.get("log", True)))


def _board_ids(board: Iterable[dict[str, Any]] | None) -> list[str]:
    seen: list[str] = []
    for u in board or []:
        uid = u.get("id") if isinstance(u, dict) else None
        if uid and uid not in seen:
            seen.append(uid)
    return seen


def opponents(match: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Living players other than me (an eliminated player's units are back in the pool)."""
    return [p for p in (match or {}).get("players") or [] if isinstance(p, dict) and not p.get("me") and p.get("alive", True)]


def as_of(match: dict[str, Any] | None) -> dict[str, Any] | None:
    last = (match or {}).get("last_write")
    if not last:
        return None
    return {"write": last.get("write"), "stage": last.get("stage"), "length_s": last.get("length_s")}


# ------------------------------------------------------------------ the hand (augments, emblems, Spatula / Pan)

NOTE_HAND = ("海克斯来自本局记录的选择；成装、纹章和散件来自结算文件里你场上棋子身上的装备，加上屏幕读到的装备栏"
             "（装备栏没读到时只有场上的）；可合成 = 金铲铲/金锅锅 + 手里的散件，还没合")


def bench_items(bench: Any) -> list[str] | None:
    """Item ids on the item bench: the screen reader's result (``vision.read_item_bench``, the panel's
    ``vision["bench"]``) or its ``value`` list; every non-empty slot with a recognised id (components,
    emblems, completed items, consumables). None when the bench was not read (column not on screen)."""
    slots = bench.get("value") if isinstance(bench, dict) else bench
    if not isinstance(slots, list):
        return None
    return [str(s["id"]) for s in slots if isinstance(s, dict) and not s.get("empty") and s.get("id")]


def _stage_ord(stage: Any) -> int | None:
    """"3-2" -> (3 - 1) x 7 + 2 = 16 (a round's position in the game), None when unreadable."""
    try:
        a, b = str(stage or "").split("-")
        return (int(a) - 1) * ROUNDS_PER_STAGE + int(b)
    except ValueError:
        return None


def carry_ramp(stage: Any) -> float | None:
    """How far into the missing-carry discount a round is: 0 up to CARRY_RAMP[0], 1 from CARRY_RAMP[1],
    linear between; None when the stage is unknown."""
    now, lo, hi = _stage_ord(stage), _stage_ord(CARRY_RAMP[0]), _stage_ord(CARRY_RAMP[1])
    if now is None or lo is None or hi is None:
        return None
    return round(min(1.0, max(0.0, (now - lo) / max(1, hi - lo))), 3)


def _pick_id(p: Any) -> str | None:
    if isinstance(p, str):
        return p or None
    if isinstance(p, dict):
        v = p.get("id") or p.get("augment_id")
        return str(v) if v else None
    return None


def _units(board: Sequence[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [u for u in board or [] if isinstance(u, dict) and u.get("id")]


def _last_seen(board: Sequence[dict[str, Any]] | None, prev_board: Sequence[dict[str, Any]] | None,
               seen: Sequence[str]) -> list[dict[str, Any]]:
    """Item copies on units of ``prev_board`` that left the board since (fewer copies of the unit now), minus the
    copies of each item ``seen`` now (board and item bench): ``[{id, where: "last_seen", on, slot}]``. Of several
    copies of one unit the ones with the most items count as gone."""
    from collections import Counter

    prev = _units(prev_board)
    gone = Counter(u["id"] for u in prev) - Counter(u["id"] for u in _units(board))
    if not gone:
        return []
    left = Counter(str(i) for u in prev for i in u.get("items") or [] if i) - Counter(seen)
    out = []
    for k, u in sorted(enumerate(prev), key=lambda ku: -len(ku[1].get("items") or [])):
        if gone.get(u["id"], 0) <= 0:
            continue
        gone[u["id"]] -= 1
        for j, iid in enumerate(u.get("items") or []):
            if iid and left.get(str(iid), 0) > 0:
                left[str(iid)] -= 1
                out.append({"id": str(iid), "where": "last_seen", "on": u["id"], "slot": f"prev:{k}:{j}"})
    return out


def _gifts_unseen(gifts: Sequence[tuple[str, str, str, int]], held: Sequence[dict[str, Any]], lk: Lookup) -> list[dict[str, Any]]:
    """The item copies picked augments handed over (``augments.augment_grants``: an emblem, a component, a completed
    item) that nothing read shows: on the item bench, where the game puts them, while the bench was not read or the
    copy sits on a unit off the board. A copy read anywhere (board, bench, the round before) is that one; a component
    also counts as read once a read completed item is built from it (it went into that item)."""
    seen: dict[str, int] = {}
    for h in held:
        seen[h["id"]] = seen.get(h["id"], 0) + 1
        for part in lk.composition(h["id"]):
            seen[part] = seen.get(part, 0) + 1
    out = []
    for k, (aid, name, iid, copies) in enumerate(gifts):
        for j in range(copies):
            if seen.get(iid, 0) > 0:
                seen[iid] -= 1
                continue
            out.append({"id": iid, "where": "bench", "on": None, "slot": f"aug:{k}:{j}", "augment": aid, "augment_name": name})
    return out


def with_granted(held: Holdings, hand: dict[str, Any] | None) -> Holdings:
    """``held`` with the units picked augments handed over (``hand["granted_units"]``) counted as maybe on the bench
    (``Holdings.maybe``, half credit, as a unit bought and not fielded) for the rest of the game while not on the board:
    the card put them on the bench, and a hero augment's unit is what the card is for (the missing-carry term counts it
    as held all game, ``hero_units``). Unchanged without such units."""
    from dataclasses import replace

    units = [u for u in (hand or {}).get("granted_units") or [] if u.get("id")]
    if not units:
        return held
    ledger = dict(held.ledger_counts)
    for u in units:
        ledger[u["id"]] = max(ledger.get(u["id"], 0), held.low(u["id"]) + 3 ** (max(1, int(u.get("star") or 1)) - 1) * int(u.get("count") or 1))
    near = None if held.near is None else frozenset(held.near | {u["id"] for u in units})
    return replace(held, ledger_counts=ledger, near=near)


def hand_context(
    picks: Iterable[Any] | None,
    bench: Any,
    board: Sequence[dict[str, Any]] | None,
    setdata: "SetData | Lookup",
    *,
    stage: Any = None,
    prev_board: Sequence[dict[str, Any]] | None = None,
    gift: dict[str, Any] | None = None,
    promised: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """What I hold besides units, for ``score_comp`` / ``emblem_comps`` / ``items.craft_advice``.

    ``picks``: the augments taken this game (``AugmentPicks.view(game, setdata)["picks"]``: dicts with
    ``id``; ``AugmentPicks.picks`` dicts with ``augment_id``; or plain ids). ``bench``: the item-bench
    ids (``bench_items``), the reader's result, or None when the bench was not read. ``board``: my units
    from the end-of-game write (``match["me"]["board"]``, [{id, star, items}]). ``stage``: the HUD stage,
    else ``match["last_write"]["stage"]`` (for the missing-carry ramp). ``prev_board``: my units in the write
    before (same game): the write has no bench, so a unit moved there takes its items out of sight; the items of
    a unit gone from the board since that write count for this write (``where`` "last_seen", ``on`` the unit),
    those that now show on the board or the item bench excepted (a sold unit's items land on the item bench).
    ``gift``: the unit the lobby's encounter handed me (``encounter_gift``): kept as ``encounter_gift`` and counted
    among ``granted_units`` (on the bench until fielded, ``with_granted``). ``promised``: the units picked augments
    hand over or promise (``augment_units``: 金色星光秀's random unit, 3-star at 3-1), kept as ``augment_units`` and
    counted among ``granted_units`` at their star now.

    Returns (JSON-able) ``{stage, ramp, augments: [{id, name, traits, trait_names, hero, hero_name,
    grants_emblem}], emblems: [{item, name, trait, trait_name, where, on, on_name, slot}], bases:
    [{id, name, where, on, on_name, slot}] (Spatula / Frying Pan), components: [{id, name, where, on,
    on_name, slot}] (other components), completed: [{id, name, where, on, on_name, slot}] (completed and
    radiant items, for ``item_match``), craftable: [{base, base_name, base_slot, partner, partner_name,
    partner_slot, item, name, trait, trait_name, kind, on, on_name}] (every recipe of a base with a
    component or another base in hand: kind "emblem" or "neutral" for the crowns), hero_units, kept_units (units gone from the board since
    the write before whose items count, ``where`` "last_seen"), board,
    bench_read, missing, note}``. ``slot`` names one held copy ("bench:3", "board:2:1") so a copy is
    used once."""
    from .augments import augment_grants, hero_unit

    lk = _lk(setdata)
    augs = lk.setdata.augment_by_id()
    out_augs, heroes, granted_units = [], [], []
    seen_aug: set[str] = set()
    gifts: list[tuple[str, str, str, int]] = []  # (augment id, augment name, item id, copies) handed over by a pick
    for p in picks or []:
        aid = _pick_id(p)
        if not aid or aid in seen_aug:
            continue
        seen_aug.add(aid)
        a = augs.get(aid)
        traits = [t for t in (a.associated_traits if a else []) if t in lk.traits]
        hero = hero_unit(a, lk.setdata) if a else None
        desc = (a.desc.get("zh_cn") or "") if a else ""
        grants = next((t for t in traits if f"【{lk.trait_name(t)}纹章】" in desc), None)
        g = augment_grants(a, lk.setdata) if a else {"units": [], "emblems": [], "items": [], "trait_units": [], "needs": {}}
        if hero:
            heroes.append(hero)
        name = a.name() if a else aid
        # a unit the card hands over that counts only for a comp built on a trait (巨星能量's 莉莉娅 / 妮蔻: K/DA's; 莉莉娅
        # is 护卫 too and must not pull toward 护卫 · 贾克斯): augplay's play table
        need = _grants_need_trait(aid, lk)
        for u in g["units"]:
            granted_units.append({"id": u["id"], "name": lk.unit_name(u["id"]), "star": u["star"], "count": u["count"], "augment": aid, "augment_name": name,
                                  "need_trait": need})
        gifts += [(aid, name, e["item"], e["count"]) for e in g["emblems"] if e.get("item")]
        gifts += [(aid, name, i["id"], i["count"]) for i in g["items"]]
        out_augs.append({"id": aid, "name": name, "traits": traits, "trait_names": [lk.trait_name(t) for t in traits],
                         "hero": hero, "hero_name": lk.unit_name(hero) if hero else None, "grants_emblem": grants,
                         "grants": {"units": [u["id"] for u in g["units"]], "emblems": [e["trait"] for e in g["emblems"]],
                                    "items": [i["id"] for i in g["items"]], "trait_units": [t["trait"] for t in g["trait_units"]]},
                         "needs": dict(g["needs"])})
    held: list[dict[str, Any]] = []  # every item copy: {id, where, on, slot}
    for k, u in enumerate(board or []):
        if not isinstance(u, dict) or not u.get("id"):
            continue
        for j, iid in enumerate(u.get("items") or []):
            if iid:
                held.append({"id": str(iid), "where": "board", "on": u["id"], "slot": f"board:{k}:{j}"})
    bench_ids = bench_items(bench) if isinstance(bench, dict) else (list(bench) if isinstance(bench, (list, tuple)) else None)
    if bench_ids is not None and bench_ids and isinstance(bench_ids[0], dict):
        bench_ids = bench_items(bench_ids)
    for k, iid in enumerate(bench_ids or []):
        held.append({"id": str(iid), "where": "bench", "on": None, "slot": f"bench:{k}"})
    held += _last_seen(board, prev_board, [h["id"] for h in held])
    held += _gifts_unseen(gifts, held, lk)

    def view(h: dict[str, Any]) -> dict[str, Any]:
        return {"id": h["id"], "name": lk.item_name(h["id"]), "where": h["where"], "on": h["on"],
                "on_name": lk.unit_name(h["on"]) if h["on"] else None, "slot": h["slot"], "from_augment": h.get("augment_name")}

    emblems, bases, comps_, completed = [], [], [], []
    for h in held:
        kind = lk.item_kind(h["id"])
        if kind in ("completed", "radiant"):
            completed.append(view(h))
        elif kind == "emblem":
            tid = lk.emblems.get(h["id"])
            emblems.append({"item": h["id"], "name": lk.item_name(h["id"]), "trait": tid, "trait_name": lk.trait_name(tid) if tid else None,
                            "where": h["where"], "on": h["on"], "on_name": lk.unit_name(h["on"]) if h["on"] else None, "slot": h["slot"],
                            "from_augment": h.get("augment_name")})
        elif h["id"] in EMBLEM_BASES:
            bases.append(view(h))
        elif kind == "component":
            comps_.append(view(h))
    craftable = []
    for b in bases:
        for p in bases + comps_:
            if p["slot"] == b["slot"] or (p["id"] in EMBLEM_BASES and p["slot"] < b["slot"]):
                continue  # one base with itself; a base pair once
            if b["on"] and p["on"]:
                continue  # both already on units: they do not meet without a remover
            item = lk.recipes.get(tuple(sorted((b["id"], p["id"]))))  # type: ignore[arg-type]
            if not item:
                continue
            kind = lk.item_kind(item)
            tid = lk.emblems.get(item) if kind == "emblem" else None
            on = b["on"] or p["on"]
            craftable.append({"base": b["id"], "base_name": b["name"], "base_slot": b["slot"], "partner": p["id"], "partner_name": p["name"],
                              "partner_slot": p["slot"], "item": item, "name": lk.item_name(item), "trait": tid,
                              "trait_name": lk.trait_name(tid) if tid else None, "kind": "emblem" if kind == "emblem" else "neutral",
                              "on": on, "on_name": lk.unit_name(on) if on else None})
    promised_units = [dict(p) for p in promised or [] if isinstance(p, dict) and p.get("unit")]
    for p in promised_units:
        granted_units.append({"id": p["unit"], "name": p.get("name") or lk.unit_name(p["unit"]), "star": int(p.get("star_now") or 1), "count": 1,
                              "augment": p.get("augment"), "augment_name": p.get("augment_name")})
    if gift and gift.get("unit"):
        granted_units.append({"id": gift["unit"], "name": gift.get("name") or lk.unit_name(gift["unit"]), "star": 1, "count": 1,
                              "encounter": gift.get("encounter"), "encounter_name": gift.get("encounter_name"), "until": gift.get("until")})
    missing = []
    if bench_ids is None:
        given = sorted({h["augment_name"] for h in held if h.get("augment_name")})
        missing.append("装备栏没读到：只算了场上棋子身上的成装、纹章和散件" + (f"，和海克斯「{'」「'.join(given)}」给的" if given else ""))
    if stage is None or _stage_ord(stage) is None:
        missing.append("不知道当前阶段：主C缺失不打折")
    return {
        "stage": str(stage) if stage else None,
        "ramp": carry_ramp(stage),
        "augments": out_augs,
        "emblems": emblems,
        "bases": bases,
        "components": comps_,
        "completed": completed,
        "craftable": craftable,
        "hero_units": heroes,
        # units a picked augment handed over (``augments.augment_grants``): held, on the bench until fielded (``with_granted``)
        "granted_units": granted_units,
        # the unit the lobby's encounter handed me (encounter_gift), None without one
        "encounter_gift": dict(gift) if gift and gift.get("unit") else None,
        # the units picked augments hand over or promise (augment_units): [{augment, augment_name, unit, name, star_now, star_final, final_by, certain}]
        "augment_units": promised_units,
        # the traits a picked trait augment makes the comp's vertical (augplay.comp_constraints' require_traits: 巨星能量,
        # K/DA之环 -> K/DA; Ray 2026-11-30: 专属强化只可能玩对应阵容)
        "vertical_traits": _vertical_traits(picks, lk),
        # units gone from the board since the write before whose items still count (most likely on the bench): the
        # missing-carry term counts them as held for that write too, as the items term counts their items
        "kept_units": sorted({h["on"] for h in held if h["where"] == "last_seen" and h.get("on")}),
        "board": [{"id": u["id"], "star": u.get("star"), "items": list(u.get("items") or [])} for u in board or [] if isinstance(u, dict) and u.get("id")],
        "bench_read": bench_ids is not None,
        "missing": missing,
        "note": NOTE_HAND,
    }


def comp_traits(comp: dict[str, Any], setdata: "SetData | Lookup") -> dict[str, dict[str, Any]]:
    """The traits a comp plays: ``{trait: {name, count (comp units carrying it), breakpoints, tier (by
    count), listed_tier (Blitz / MetaTFT), key (in the comp's name, or listed at tier 2+)}}``. A trait the
    data lists counts even with fewer units (the comp adds an emblem); unique traits are left out."""
    lk = _lk(setdata)
    listed = set(comp.get("traits") or []) | set((comp.get("trait_tiers") or {}).keys())
    counts: dict[str, int] = {}
    for u in comp.get("units") or []:
        for t in lk.unit_traits(u["id"]):
            counts[t] = counts.get(t, 0) + 1
    out = {}
    for tid in listed | {t for t in counts if t in lk.traits}:
        info = trait_info(comp, tid, lk, counts)
        if info["breakpoints"] == [1]:
            continue  # unique trait: no emblem, comes with the unit
        if tid not in listed and (not info["breakpoints"] or info["count"] < info["breakpoints"][0]):
            continue  # a stray trait of one or two units, not part of the comp's plan
        out[tid] = info
    return out


def trait_info(comp: dict[str, Any], tid: str, setdata: "SetData | Lookup", counts: dict[str, int] | None = None) -> dict[str, Any]:
    """One trait in a comp (played or not): ``{name, count, breakpoints, tier, listed_tier, key,
    from_emblems}`` as ``comp_traits``. ``from_emblems``: the data lists the trait for the comp while
    none of its units has it (only emblems give it); such a listed tier does not make it a key trait
    (only its name does). Fewer units than a listed tier's breakpoint is not flagged: on 2026-11-26
    MetaTFT listed K/DA at tier 6 for comps of 8 K/DA units (breakpoints 3/5/7/10/13/15/21), so the
    tier is not always a breakpoint index."""
    lk = _lk(setdata)
    if counts is None:
        n = sum(1 for u in comp.get("units") or [] if tid in lk.unit_traits(u["id"]))
    else:
        n = counts.get(tid, 0)
    t = lk.traits.get(tid)
    bps = list(t.breakpoints) if t else []
    lt = (comp.get("trait_tiers") or {}).get(tid)
    listed = isinstance(lt, int) and not isinstance(lt, bool) and lt >= 1
    from_emblems = bool(listed and n == 0)
    return {"name": lk.trait_name(tid), "count": n, "breakpoints": bps, "tier": _tier(n, bps), "listed_tier": lt,
            "key": tid in set(comp.get("name_traits") or []) or (listed and lt >= 2 and n > 0),  # type: ignore[operator]
            "from_emblems": from_emblems}


def emblem_info(comp: dict[str, Any], emblem: str, tid: str | None, setdata: "SetData | Lookup",
                traits: dict[str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The comp's use for an emblem of ``tid``: its ``trait_info`` when the comp plays the trait
    (``comp_traits``) or Blitz has a row of that emblem in the comp (players add the trait with it),
    else None. ``traits``: ``comp_traits(comp)`` when the caller has it."""
    if not tid:
        return None
    lk = _lk(setdata)
    traits = traits if traits is not None else comp_traits(comp, lk)
    if tid in traits:
        return traits[tid]
    if emblem in (comp.get("emblem_stats") or {}):
        return trait_info(comp, tid, lk)
    return None


def _emblem_gain_text(row: dict[str, Any] | None) -> str:
    if not row:
        return ""
    return f"；Blitz：带它的该阵容棋盘均名 {row['avg_place']:.2f}（阵容平均 {row['comp_avg']:.2f}，{row['games']} 局）"


def emblem_row_value(row: dict[str, Any] | None, prior: float | None) -> float | None:
    """A Blitz emblem row (``emblem_stats``) as "placements better than an average item of this comp":
    the row's gain over the comp's average, shrunk toward the comp's mean item-row gain (``item_prior``),
    minus that mean (every row of a comp beats the comp's average: end-of-game holding bias). None
    without a row."""
    from .stats import shrink_gain

    if not row:
        return None
    p = prior or 0.0
    return round(-(shrink_gain(row["gain"], row["games"], prior=p) - p), 3)


def emblem_data_worse(row: dict[str, Any] | None, comp: dict[str, Any]) -> bool:
    """The comp's Blitz row of an emblem says boards with it did worse (``EMBLEM_WORSE``)."""
    value = emblem_row_value(row, comp.get("item_prior"))
    return value is not None and row["gain"] > 0 and value <= -EMBLEM_WORSE  # type: ignore[index]


def _worse_text(worse: bool) -> str:
    return (f"：数据显示带它更差，这项只算 {EMBLEM_WORSE_KEEP:.0%}（启发式：均名比阵容平均差，"
            f"且比该阵容一件普通装备差 {EMBLEM_WORSE} 名以上）") if worse else ""


def emblem_effect(tid: str, info: dict[str, Any]) -> tuple[bool, str]:
    """(raises the comp's tier, text) for one more member of ``tid`` in a comp; the text says when the
    data's tier of the trait in the comp comes from emblems (``trait_info`` ``from_emblems``)."""
    n, bps = info["count"], info["breakpoints"]
    src = f"（这套没有{info['name']}棋子：数据里这套的{info['name']}来自纹章）" if info.get("from_emblems") else ""
    if not bps:
        return False, f"{info['name']} {n}→{n + 1}（没有档位数据）{src}"
    up = _tier(n + 1, bps) > _tier(n, bps)
    nxt = next((b for b in bps if b > n), None)
    if up:
        return True, f"{info['name']} {n}→{n + 1}，升到 {n + 1} 人档{src}"
    return False, f"{info['name']} {n}→{n + 1}" + (f"（下一档 {nxt} 人）" if nxt else "（已满档）") + f"，可少放一个该羁绊棋子{src}"


def _trait_short(needs: dict[str, int], traits: dict[str, dict[str, Any]]) -> str | None:
    """The trait count a quest augment asks for (``augments.augment_grants`` ``needs``: "【(7)心之钢】") that the comp
    does not reach - its units of the trait, or the tier the data lists it at - as "(7)心之钢，这套最多 3 个"; None when it
    reaches every one (or the card asks none). A comp below the count cannot finish the quest: the trait part is 0."""
    for tid, need in needs.items():
        info = traits.get(tid)
        if info is None:
            continue
        bps, lt = info.get("breakpoints") or [], info.get("listed_tier")
        listed = bps[lt - 1] if isinstance(lt, int) and not isinstance(lt, bool) and 1 <= lt <= len(bps) else 0
        reach = max(int(info.get("count") or 0), listed)
        if reach < need:
            return f"({need}){info['name']}，这套最多 {reach} 个"
    return None


def augments_early(stage: Any) -> float:
    """The factor on the augments term: an augment, like a built item, is kept for the game and commits the board more
    than units while they are cheap to change, so it is weighed as the item term is (``items_weight``): W_ITEMS_EARLY /
    W_ITEMS up to ITEM_RAMP[0], falling linearly to 1 by ITEM_RAMP[1] (the Blitz rolling-gold basis of ITEM_RAMP); 1 when
    the stage is unknown. Unlike items no ITEM_COMMIT_MIN: one augment is already taken for good."""
    ramp = item_ramp(stage)
    if ramp is None:
        return 1.0
    return round(1.0 + (W_ITEMS_EARLY / W_ITEMS - 1.0) * (1.0 - ramp), 3)


def augments_early_note(stage: Any, early: float) -> str:
    if early <= 1.0:
        return "海克斯按原值算" if stage else "不知道当前阶段：海克斯按原值算"
    return (f"海克斯和做好的装备一样换不掉：{ITEM_RAMP[0]} 前按 {W_ITEMS_EARLY / W_ITEMS:g} 倍算（棋子还便宜、能换），"
            f"到 {ITEM_RAMP[1]} 逐步降到 1 倍；现在 {early:g} 倍")


def _hand_terms(comp: dict[str, Any], held: Holdings, hand: dict[str, Any], base_points: float, lk: Lookup) -> dict[str, dict[str, Any]]:
    """The augments / emblems / carry terms of ``score_comp`` (see the module docstring)."""
    traits = comp_traits(comp, lk)
    unit_ids = {u["id"] for u in comp["units"]}
    # augments: weighed like built items early (``augments_early``)
    rows, aug_pts = [], 0.0
    early = augments_early(hand.get("stage"))
    emblem_traits_held = {e["trait"] for e in hand.get("emblems") or [] if e.get("trait")}
    promised_by: dict[str, list[dict[str, Any]]] = {}
    for p in hand.get("augment_units") or []:
        promised_by.setdefault(str(p.get("augment")), []).append(p)
    picked = list(hand.get("augments") or [])
    picked += [{"id": aid, "name": ps[0].get("augment_name") or aid, "traits": [], "hero": None} for aid, ps in promised_by.items()
               if aid not in {a.get("id") for a in picked}]  # a promise of an augment the picks have not got (read later)
    signature = {main_carry(comp)} | set(comp.get("carries") or []) | set(comp.get("signature") or [])
    mains = main_traits(comp, lk) if picked else set()
    for a in picked:
        parts = []
        for p in promised_by.get(str(a.get("id")), []):
            # Ray 2026-11-30: 一定会给一个3星的海克斯，都应该有对应的带这个3星的弈子的阵容 - its unit in the comp counts one
            # owned unit, twice as its carry or named unit; certain to be 3-star there: the augment fixes the comp
            if p["unit"] not in unit_ids:
                continue
            role = _unit_role(p["unit"], comp, lk)
            lead = p["unit"] in signature or role in ("main_carry", "carry")
            star = int(p.get("star_final") or p.get("star_now") or 1)
            sure = star >= 3 and bool(p.get("certain"))
            # fixed only where it carries: before 3-1 the fixed comps are ranked by tier, and an S comp that merely holds it
            # as a core unit must not go above the comp built on it
            fixes = sure and role in ("main_carry", "carry")
            pts = _promise_points(role, hand.get("stage")) if sure else W_AUG_HERO * (2 if lead else 1)
            when = f"（{p['final_by']} 三星）" if star >= 3 and p.get("final_by") else ""
            what = {"main_carry": "是这套的主C", "carry": "是这套的输出", "core": "是这套的核心棋子"}.get(role or "", "在这套阵容里")
            parts.append({"key": "promised", "points": round(pts, 4), "fixes": fixes, "unit": p["unit"], "star": star, "role": role,
                          "text": f"「{a['name']}」{'必出' if p.get('certain') else '给的'}{star}星{p.get('name') or lk.unit_name(p['unit'])}{what}{when}"})
        if a.get("hero") and a["hero"] in unit_ids:
            parts.append({"key": "hero", "points": W_AUG_HERO, "text": f"英雄海克斯「{a['name']}」的{a['hero_name']}在这套阵容里"})
        tr = [t for t in a.get("traits") or [] if t in traits]
        short = _trait_short(a.get("needs") or {}, traits)
        if tr and short:
            parts.append({"key": "trait", "points": 0.0, "text": f"「{a['name']}」要 {short}"})
        elif tr:
            if a.get("grants_emblem") in tr and a["grants_emblem"] in emblem_traits_held:
                parts.append({"key": "trait", "points": 0.0,
                              "text": f"「{a['name']}」给的{lk.trait_name(a['grants_emblem'])}纹章已在手里，按纹章算，不重复加"})
            else:
                # the comp built on the trait (its main trait, ``main_traits``) is what the augment asks for: full credit,
                # and it fixes the comp (``fixed_reasons``); the trait active beside another main one: half; below its
                # first breakpoint (a unit or two that carry it): none
                t0 = next((t for t in tr if t in mains), tr[0])
                name = traits[t0]["name"]
                if t0 in mains:
                    parts.append({"key": "trait", "points": W_AUG_TRAIT, "fixes": True, "text": f"「{a['name']}」关联的{name}是这套阵容的主羁绊"})
                elif (traits[t0].get("tier") or 0) >= 1:
                    parts.append({"key": "trait", "points": W_AUG_TRAIT * AUG_TRAIT_MINOR, "fixes": False,
                                  "text": f"「{a['name']}」关联的{name}在这套阵容里只是副羁绊"})
        letter = (comp.get("augment_tiers") or {}).get(a["id"])
        if a["id"] in (comp.get("needs_augments") or []):
            parts.append({"key": "listed", "points": W_AUG_LISTED, "text": f"MetaTFT 这套阵容是拿了「{a['name']}」的玩家的棋盘"})
        elif a["id"] in (comp.get("augments") or []):
            parts.append({"key": "listed", "points": W_AUG_LISTED, "text": f"Blitz 这套阵容的推荐海克斯里有「{a['name']}」"})
        elif letter in AUG_LISTED_LETTERS:
            parts.append({"key": "listed", "points": W_AUG_LISTED, "text": f"MetaTFT 这套阵容里「{a['name']}」是 {letter}"})
        if parts:
            for p in parts:
                if p["key"] != "promised":  # a certain 3-star is weighed by its own stage ramp (_promise_points)
                    p["points"] = round(p["points"] * early, 4)
            pts = sum(p["points"] for p in parts)
            aug_pts += pts
            rows.append({"id": a["id"], "name": a["name"], "points": round(pts, 3), "parts": parts})
    augments = {"points": round(aug_pts, 3), "augments": rows, "reasons": [p["text"] for r in rows for p in r["parts"]],
                "source": "picks+" + comp["source"], "weights": {"hero": W_AUG_HERO, "trait": W_AUG_TRAIT, "listed": W_AUG_LISTED},
                "early": early, "note": augments_early_note(hand.get("stage"), early)}
    # emblems: held, then craftable now (each base and each partner copy once)
    em_rows, em_pts = [], 0.0
    stats = comp.get("emblem_stats") or {}
    for e in hand.get("emblems") or []:
        info = emblem_info(comp, e["item"], e.get("trait"), lk, traits)
        if info is None:
            continue
        up, effect = emblem_effect(e["trait"], info)
        where = f"在{e['on_name']}身上" if e.get("on") else "在装备栏"
        worse = emblem_data_worse(stats.get(e["item"]), comp)
        pts = W_EMBLEM * (EMBLEM_WORSE_KEEP if worse else 1.0)
        if e.get("on") and e["trait"] in lk.unit_traits(e["on"]):
            pts, up, worse, effect = 0.0, False, False, f"{e['on_name']}本来就有{info['name']}，这个纹章不加人数（要拆下来换人才有用）"
        em_pts += pts
        em_rows.append({"item": e["item"], "name": e["name"], "trait": e["trait"], "status": "held", "where": e["where"], "on": e.get("on"),
                        "points": round(pts, 3), "tier_up": up, "blitz": stats.get(e["item"]), "data_worse": worse,
                        "text": f"{e['name']}（{where}）：{effect}{_emblem_gain_text(stats.get(e['item']))}{_worse_text(worse)}"})
    used: set[str] = set()
    infos = {c["item"]: emblem_info(comp, c["item"], c.get("trait"), lk, traits) for c in hand.get("craftable") or [] if c.get("kind") == "emblem"}
    options = [c for c in hand.get("craftable") or [] if infos.get(c["item"]) is not None]
    options.sort(key=lambda c: (not emblem_effect(c["trait"], infos[c["item"]])[0], -(stats.get(c["item"]) or {}).get("games", 0)))
    for c in options:
        if c["base_slot"] in used or c["partner_slot"] in used:
            continue
        used.update((c["base_slot"], c["partner_slot"]))
        up, effect = emblem_effect(c["trait"], infos[c["item"]])
        worse = emblem_data_worse(stats.get(c["item"]), comp)
        pts = W_EMBLEM * CRAFTABLE_WEIGHT * (EMBLEM_WORSE_KEEP if worse else 1.0)
        em_pts += pts
        em_rows.append({"item": c["item"], "name": c["name"], "trait": c["trait"], "status": "craftable", "from": [c["base"], c["partner"]],
                        "on": c.get("on"), "points": round(pts, 3), "tier_up": up, "blitz": stats.get(c["item"]), "data_worse": worse,
                        "text": f"可合成{c['name']}（{c['base_name']}+{c['partner_name']}）：{effect}{_emblem_gain_text(stats.get(c['item']))}"
                                f"{_worse_text(worse)}"})
    emblems = {"points": round(em_pts, 3), "emblems": em_rows, "reasons": [r["text"] for r in em_rows], "source": "eog+screen+" + comp["source"],
               "weights": {"held": W_EMBLEM, "craftable": round(W_EMBLEM * CRAFTABLE_WEIGHT, 4), "data_worse_keep": EMBLEM_WORSE_KEEP}}
    # carry
    carry = main_carry(comp)
    ramp = hand.get("ramp")
    # on the board, handed over by a hero augment, or on the board in the round before with its items still counted
    # (``kept_units``: moved to the bench for this write): held; maybe on the bench (``Holdings.maybe``: bought since
    # the round before began, or on the board in it; on the bench or sold) counts LEDGER_ONLY_WEIGHT of held, as such
    # a unit's coverage does
    gift = hand.get("encounter_gift") or {}
    have = bool(carry) and (held.low(carry) > 0 or carry in (hand.get("hero_units") or []) or carry in (hand.get("kept_units") or [])
                            or carry == gift.get("unit") or carry in {p.get("unit") for p in hand.get("augment_units") or []})
    ledger_only = bool(carry) and not have and held.maybe(carry)
    share = (1.0 - LEDGER_ONLY_WEIGHT) if ledger_only else 1.0
    pts, reasons = 0.0, []
    if carry and not have and ramp:
        cut = CARRY_DISCOUNT * ramp * share
        pts = -cut * max(0.0, base_points)
        why = ("可能在备战席（上回合在场或刚买；也可能已卖掉），按一半算在手" if ledger_only else "不在手（场上、刚买的、英雄海克斯都没有）")
        reasons.append(f"主C {lk.unit_name(carry)} {why}：{hand.get('stage')} 时这套的得分减 "
                       f"{cut:.0%}（{CARRY_RAMP[0]} 起逐步加到 {CARRY_RAMP[1]} 的 {CARRY_DISCOUNT * share:.0%}）")
    note = ("不知道当前阶段，不减分" if ramp is None else
            f"主C 不在手时按阶段减分：{CARRY_RAMP[0]} 前不减，{CARRY_RAMP[1]} 起减 {CARRY_DISCOUNT:.0%}；可能在备战席（上回合在场或刚买）的减一半；"
            "减的是阵容覆盖、星级、装备和正的强度分之和")
    carry_term = {"points": round(pts, 3), "carry": carry, "carry_name": lk.unit_name(carry) if carry else None, "held": have,
                  "ledger_only": ledger_only, "ramp": ramp, "discount": CARRY_DISCOUNT, "base": round(base_points, 3), "reasons": reasons,
                  "source": "eog+ledger+picks", "note": note}
    # the unit the lobby's encounter handed me (Ray 2026-11-30: 城邦送个5费的，最好后期能用上): a comp it is in uses it
    uses = bool(gift.get("unit")) and gift["unit"] in unit_ids
    until = f"（{gift['until']} 起才能上场）" if gift.get("until") else ""
    encounter = {"points": round(W_ENCOUNTER_GIFT if uses else 0.0, 3), "unit": gift.get("unit"), "name": gift.get("name"), "until": gift.get("until"),
                 "encounter": gift.get("encounter_name"), "main_carry": bool(uses and gift["unit"] == carry),
                 "reasons": [f"用得上城邦送的 {gift.get('name')}{until}"] if uses else [], "weight": W_ENCOUNTER_GIFT, "source": "clientlog"}
    out = {"augments": augments, "emblems": emblems, "carry": carry_term, "encounter": encounter}
    if isinstance(hand.get("collab"), dict):  # the 合奏 term only once the game's group is chosen (panel.collab_hand)
        out["collab"] = collab_term(comp, hand, lk)
    return out


def collab_term(comp: dict[str, Any], hand: dict[str, Any], lk: Lookup) -> dict[str, Any]:
    """The comp against this game's 合奏 group (``hand["collab"]``: {no, units, holders}, ``panel.hand_of``): how many of
    the group's units (and 娑娜) it holds; W_COLLAB from COLLAB_MIN of them (合奏 on), twice from COLLAB_TWO."""
    group = hand.get("collab") if isinstance(hand.get("collab"), dict) else None
    if not group:
        return {"points": 0.0, "group": None, "units": [], "count": 0, "tier": 0, "reasons": [], "weight": W_COLLAB, "source": "panel"}
    mine = set(group.get("units") or []) | set(group.get("holders") or [])
    have = [u["id"] for u in comp["units"] if u["id"] in mine]
    have = list(dict.fromkeys(have))
    tier = 2 if len(have) >= COLLAB_TWO else 1 if len(have) >= COLLAB_MIN else 0
    names = [lk.unit_name(u) for u in have]
    reasons = [f"这局的合奏组有它的 {len(have)} 个弈子（{'、'.join(names)}），能开 {COLLAB_TWO if tier == 2 else COLLAB_MIN} 合奏"] if tier else []
    return {"points": round(W_COLLAB * tier, 3), "group": group.get("no"), "units": [{"id": u, "name": n} for u, n in zip(have, names)],
            "count": len(have), "tier": tier, "reasons": reasons, "weight": W_COLLAB, "source": "panel"}


def encounter_gift(match: dict[str, Any] | None, setdata: "SetData | Lookup") -> dict[str, Any] | None:
    """The unit the lobby's encounter handed me (城邦送的; 顶流明星: a 5-cost unit with an item, not fielded before 4-6):
    ``{unit, name, cost, items: [ids], until, encounter, encounter_name}`` from the client-log ledger's ``encounter_gift``
    (``{unit, items?, until?, encounter?}``: which purchase was the gift is the ledger's to say - the hc-sells branch),
    None without it. ``until``: the field's, else the stage the encounter's description says it cannot be fielded before
    (「在4-6回合前无法登场」); the encounter: the field's id, else the log's announcer (``clientlog.resolve_encounter``)."""
    lk = _lk(setdata)
    led = (match or {}).get("ledger") or {}
    g = led.get("encounter_gift") if isinstance(led, dict) else None
    if not isinstance(g, dict) or not g.get("unit") or g["unit"] not in lk.champs:
        return None
    encs = {e.id: e for e in getattr(lk.setdata, "encounters", None) or []}
    enc_id = g.get("encounter")
    if enc_id not in encs:
        from .clientlog import resolve_encounter

        enc_id = (resolve_encounter(led.get("encounter"), lk.setdata) or {}).get("id")
    enc = encs.get(enc_id)
    desc = (enc.desc.get("zh_cn") or "") if enc is not None and isinstance(enc.desc, dict) else ""
    m = re.search(r"(\d-\d)\s*回合前无法登场", desc)
    until = g.get("until") or (m.group(1) if m else None)
    return {"unit": g["unit"], "name": lk.unit_name(g["unit"]), "cost": lk.champs[g["unit"]].cost,
            "items": [i for i in g.get("items") or [] if isinstance(i, str)], "until": str(until) if until else None,
            "encounter": enc_id, "encounter_name": enc.name("zh_cn") if enc is not None else None}


def _grants_need_trait(aid: str, lk: Lookup) -> str | None:
    """The trait a card's handed-over units count for only (augplay's ``grants_need_trait``), None for none."""
    from .augplay import play_of

    try:
        play = play_of(aid, str(lk.setdata.set_key))
    except Exception:  # no play table for this set: no gate
        return None
    return (play or {}).get("grants_need_trait")


def _vertical_traits(picks: Iterable[Any] | None, lk: Lookup) -> list[str]:
    """The traits the picked augments require as the comp's vertical (augplay.comp_constraints: a trait augment's
    trait); [] without one or without the play table."""
    from .augplay import comp_constraints

    try:
        return list(comp_constraints([{"id": _pick_id(p)} for p in picks or [] if _pick_id(p)], lk.setdata).get("require_traits") or [])
    except Exception:  # no play table for this set
        return []


def _plays_vertical(comp: dict[str, Any], trait: str, lk: Lookup) -> bool:
    """The comp is built on ``trait`` (augplay.comp_plays, vertical)."""
    from .augplay import comp_plays

    return comp_plays(comp, trait, lk.setdata, vertical=True)


def _unit_role(unit: str, comp: dict[str, Any], lk: Lookup) -> str | None:
    """``unit``'s role in ``comp`` (augplay.comps_with_unit: main_carry / carry / core / flex), None without it."""
    from .augplay import comps_with_unit

    rows = comps_with_unit(unit, [comp], lk.setdata)
    return rows[0]["role"] if rows else None


def _promise_points(role: str | None, stage: Any) -> float:
    """A certain 3-star unit's credit in a comp by its role there (``PROMISE_*``): as the main carry PROMISE_MAIN, from
    PROMISE_RAMP[0] down to PROMISE_MAIN_LATE at PROMISE_RAMP[1] (an unknown stage: the full)."""
    if role == "main_carry":
        now, lo, hi = _stage_ord(stage), _stage_ord(PROMISE_RAMP[0]), _stage_ord(PROMISE_RAMP[1])
        f = 0.0 if now is None or lo is None or hi is None else min(1.0, max(0.0, (now - lo) / max(1, hi - lo)))
        return PROMISE_MAIN + (PROMISE_MAIN_LATE - PROMISE_MAIN) * f
    return {"carry": PROMISE_CARRY, "core": PROMISE_CORE}.get(role or "", W_AUG_HERO)


def augment_units(match: dict[str, Any] | None, setdata: "SetData | Lookup") -> list[dict[str, Any]]:
    """The units picked augments hand over or promise, which the augment text cannot name (金色星光秀: a random 1-cost
    unit at 2 stars, six more copies at 3-1; 值得等待: a random unit, a copy every round): ``[{augment, augment_name, unit,
    name, star_now, star_final, final_by, certain}]`` from the client-log ledger's ``augment_units`` (the same keys
    but the names; which unit it was is the ledger's to say - the hc-augplay branch), [] without it."""
    lk = _lk(setdata)
    led = (match or {}).get("ledger") or {}
    rows = led.get("augment_units") if isinstance(led, dict) else None
    augs = lk.setdata.augment_by_id()
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or r.get("unit") not in lk.champs:
            continue
        a = augs.get(str(r.get("augment")))
        star_now = int(r["star_now"]) if isinstance(r.get("star_now"), int) else 1
        star_final = int(r["star_final"]) if isinstance(r.get("star_final"), int) else star_now
        out.append({"augment": r.get("augment"), "augment_name": a.name() if a else r.get("augment"), "unit": r["unit"],
                    "name": lk.unit_name(r["unit"]), "star_now": star_now, "star_final": star_final,
                    "final_by": str(r["final_by"]) if r.get("final_by") else None, "certain": bool(r.get("certain"))})
    return out


def gift_held_back(hand: dict[str, Any] | None) -> dict[str, str]:
    """{unit: stage} for the encounter's gift while it cannot be fielded yet (the hand's stage before its ``until``):
    the 上场 advice leaves it out until then."""
    g = (hand or {}).get("encounter_gift") or {}
    now, until = _stage_ord((hand or {}).get("stage")), _stage_ord(g.get("until"))
    if not g.get("unit") or until is None or (now is not None and now >= until):
        return {}
    return {g["unit"]: g["until"]}


# ------------------------------------------------------------------ scoring


def _comp_weights(comp: dict[str, Any], lk: Lookup) -> tuple[dict[str, float], float]:
    weights = {u["id"]: lk.weight(u["id"], u["core"]) for u in comp["units"]}
    total = sum(weights.values()) * max(1.0, TARGET_UNITS / max(1, len(weights)))
    return weights, total


def _core_ids(comp: dict[str, Any]) -> list[str]:
    core = [u["id"] for u in comp["units"] if u["core"]]
    return core or [u["id"] for u in comp["units"]]


def item_fit(comp: dict[str, Any], board: Iterable[dict[str, Any]], setdata: "SetData | Lookup", emblems: bool = True) -> dict[str, Any]:
    """How well my board's items suit the comp: ``{value (0..1), fits: [...], misfits: [...], counted}``.

    A completed / radiant item scores the comp's ``item_fit`` for it (1.0 in a recommended build,
    else by its Blitz pick rate); a component scores ``COMPONENT_FIT`` when it builds into an item
    the comp uses; an emblem 1.0 when the comp plays its trait (left out with ``emblems=False``: the
    hand's emblem term counts them). Artifacts and other special items are left out (they suit
    anyone). Each entry: {item, name, on, on_name, fit, fits, holders}."""
    lk = _lk(setdata)
    fit_of = comp.get("item_fit") or {}
    used_parts = {p for i, v in fit_of.items() if v > 0 for p in lk.composition(i)}
    traits = set(comp.get("traits") or [])
    holders = comp.get("holders") or {}
    fits, misfits, total, counted = [], [], 0.0, 0
    for u in board or []:
        for iid in u.get("items") or []:
            kind = lk.item_kind(iid)
            if kind in ITEM_NEUTRAL_KINDS or (kind == "emblem" and not emblems):
                continue
            counted += 1
            base = lk.base_item(iid)
            entry: dict[str, Any] = {"item": iid, "name": lk.item_name(iid), "on": u.get("id"),
                                     "on_name": lk.unit_name(u.get("id", "")), "holders": []}
            if kind == "emblem":
                tid = lk.emblems.get(iid)
                value = 1.0 if tid and tid in traits else 0.0
                entry.update(trait=tid, trait_name=lk.trait_name(tid) if tid else None)
            elif kind == "component":
                value = COMPONENT_FIT if iid in used_parts else 0.0
            else:
                value = float(fit_of.get(base, 0.0))
                entry["holders"] = [lk.unit_name(h) for h in holders.get(base, [])][:3]
            total += value
            entry["fit"] = round(value, 3)
            entry["fits"] = value > 0
            (fits if value > 0 else misfits).append(entry)
    return {"value": round(total / max(counted, ITEM_FIT_FLOOR), 3) if counted else 0.0, "fits": fits,
            "misfits": misfits, "counted": counted}


def _items_note() -> str:
    """How the item term counts, one line of Chinese (the tunables as they are now)."""
    return ("成装来自结算文件里你场上棋子身上的装备（棋子刚挪到备战席时，它身上的装备多算一次结算）和屏幕读到的装备栏；"
            f"每套阵容看前 {int(ITEM_HOLDERS_MAX)} 个出装棋子，每件只算一次、每个棋子最多 {ITEM_SLOTS} 件；"
            "攻略出装里有的算满（攻略写几件同名的就算几件），其他按这套阵容（Blitz）或这个棋子（MetaTFT）带它的比例、只算一件；"
            f"给主C 的按全额，给其他出装棋子的按 {ITEM_ROLE_SECOND:g}；坦克装备给坦克、一律按 {ITEM_ROLE_SECOND:g}（哪套的前排都用得上）；"
            "散件在有空位时按配方配对：两件能合成这套用的装备算一件，另一半不在手的算一半")


def _reach_text(shared: float) -> str:
    return (f"{ITEM_RAMP[0]} 起开始搜牌：这套和你场上只有 {shared:g} 个相同棋子（不到 {ITEMS_REACH_SHARED:g} 个，"
            f"可能在备战席的算 {LEDGER_ONLY_WEIGHT:g} 个），装备不加分")


def held_items(board: Sequence[dict[str, Any]] | None, hand: dict[str, Any] | None, setdata: "SetData | Lookup",
               emblems: bool = False) -> dict[str, Any]:
    """My item copies for ``item_match``: ``{completed: [{id, name, where, on, on_name, slot}], components: [...],
    emblems: [...], bench_read}``. With ``hand`` (``hand_context``): its completed items and components, on
    the board (newest end-of-game write) and on the item bench (screen; ``bench_read`` False when it was not
    read). Without: the board's items (``bench_read`` None). Emblems only with ``emblems`` (without a hand: the
    hand's emblem term counts them otherwise). Neutral items (``Lookup.match_kind`` None) are left out."""
    lk = _lk(setdata)
    rows: list[dict[str, Any]] = []
    if hand is not None and "completed" in hand:
        rows = [dict(h) for h in list(hand.get("completed") or []) + list(hand.get("components") or [])]
    else:
        src = (hand or {}).get("board") if hand is not None else board
        for k, u in enumerate(src or []):
            if not isinstance(u, dict) or not u.get("id"):
                continue
            for j, iid in enumerate(u.get("items") or []):
                if iid:
                    rows.append({"id": str(iid), "name": lk.item_name(str(iid)), "where": "board", "on": u["id"],
                                 "on_name": lk.unit_name(u["id"]), "slot": f"board:{k}:{j}"})
    out: dict[str, Any] = {"completed": [], "components": [], "emblems": [],
                           "bench_read": bool(hand.get("bench_read")) if hand is not None else None}
    for r in rows:
        kind = lk.match_kind(r["id"])
        if kind == "completed":
            out["completed"].append(r)
        elif kind == "component":
            out["components"].append(r)
        elif kind == "emblem" and emblems:
            out["emblems"].append(r)
    return out


Option = tuple[float, bool, int, str, int]  # (fit, core, carrier index, source, copies the carrier takes at this fit)


def _role_share(c: dict[str, Any]) -> float:
    """What an item is worth on a holder of this role (ITEM_ROLE_SECOND / ITEM_ROLE_PICK; the main carry 1.0)."""
    role = c.get("role") or ("main" if c.get("main") else "second")
    return 1.0 if role == "main" else ITEM_ROLE_PICK if role == "pick" else ITEM_ROLE_SECOND


def _item_options(base: str, carriers: Sequence[dict[str, Any]], lk: Lookup) -> list[Option]:
    """``Option`` rows for one completed item: 1.0 in a carrier's own build, in as many copies as one of its builds
    lists (``copies``), else its ``fit`` for one copy, times the carrier's role share (``_role_share``). A tank item
    (TANK_ITEM_TAG) goes to any tank carrier at ITEM_ROLE_SECOND (source "tank" unless its build has it), and to
    another carrier only when that carrier's build has it."""
    tank = lk.tank_item(base)
    out = []
    for ci, c in enumerate(carriers):
        r = _role_share(c)
        if tank and c["tank"]:
            core = base in c["core"]
            copies = int((c.get("copies") or {}).get(base, 1)) if core else 1
            out.append((round(ITEM_ROLE_SECOND, 3), core, ci, "build" if core else "tank", max(1, copies)))
            continue
        if base in c["core"]:
            out.append((round(r, 3), True, ci, "build", max(1, int((c.get("copies") or {}).get(base, 1)))))
            continue
        f = c["fit"].get(base)
        if f and f[0] > 0 and not tank:
            out.append((round(float(f[0]) * r, 3), False, ci, str(f[1]), 1))
    return out


def _assign(opts: list[list[Option]], bases: list[str], stays: list[int | None], slots: int, main: int | None = None) -> list[int | None]:
    """Each item to at most one carrier, each carrier at most ``slots`` items and at most its option's copies of one
    item (``bases``: each item's normal version), the sum of fits as high as this finds (heuristic, not proven
    optimal): greedy by fit (on ties: core, the main carry ``main``, the unit already holding it, the carrier order),
    then moves that free a full carrier's slot (move one of its items to another carrier with room, or drop it)
    while they raise the sum. An item on the carrier that holds it now (``stays``) counts ITEM_MOVE_MIN more there
    while assigning (moving it costs a remover or the unit): it moves only to a fit that much higher."""
    n = len(opts)
    fit = [{o[2]: o[0] + (ITEM_MOVE_MIN if o[2] == stays[k] else 0.0) for o in row} for k, row in enumerate(opts)]
    cap = {(o[2], bases[k]): o[4] for k, row in enumerate(opts) for o in row}
    assign: list[int | None] = [None] * n
    load: dict[int, int] = {}
    cnt: dict[tuple[int, str], int] = {}
    pairs = sorted(((fit[k][o[2]], o[1], o[2] == main, o[2] == stays[k], o[2], k) for k, row in enumerate(opts) for o in row),
                   key=lambda p: (-p[0], not p[1], not p[2], not p[3], p[4], p[5]))
    for f, _, _, _, ci, k in pairs:
        if assign[k] is None and load.get(ci, 0) < slots and cnt.get((ci, bases[k]), 0) < cap[(ci, bases[k])]:
            assign[k], load[ci] = ci, load.get(ci, 0) + 1
            cnt[(ci, bases[k])] = cnt.get((ci, bases[k]), 0) + 1
    for _ in range(3 * n):
        best: tuple[float, Any] = (1e-9, None)
        for z in range(n):
            cur_ci, bz = assign[z], bases[z]
            cur = fit[z][cur_ci] if cur_ci is not None else 0.0
            for a, fa in fit[z].items():
                if a == cur_ci or fa <= cur + 1e-9 or cnt.get((a, bz), 0) >= cap[(a, bz)]:
                    continue  # a full copy count: moving out a copy of the same item gains nothing
                if load.get(a, 0) < slots:
                    if fa - cur > best[0]:
                        best = (fa - cur, (z, a, None, None))
                    continue
                for y in range(n):
                    if assign[y] != a:
                        continue
                    by = bases[y]
                    room = [b for b in fit[y] if b != a and load.get(b, 0) - (1 if b == cur_ci else 0) < slots
                            and cnt.get((b, by), 0) - (1 if b == cur_ci and by == bz else 0) < cap[(b, by)]]
                    to = max(room, key=lambda b: fit[y][b], default=None)
                    gain = fa - cur - fit[y][a] + (fit[y][to] if to is not None else 0.0)
                    if gain > best[0]:
                        best = (gain, (z, a, y, to))
        if best[1] is None:
            break
        z, a, y, to = best[1]
        if assign[z] is not None:
            load[assign[z]] -= 1
            cnt[(assign[z], bases[z])] -= 1
        if y is not None:
            load[a] -= 1
            cnt[(a, bases[y])] -= 1
            assign[y] = to
            if to is not None:
                load[to] = load.get(to, 0) + 1
                cnt[(to, bases[y])] = cnt.get((to, bases[y]), 0) + 1
        assign[z], load[a] = a, load.get(a, 0) + 1
        cnt[(a, bases[z])] = cnt.get((a, bases[z]), 0) + 1
    return assign


def item_match(comp: dict[str, Any], items: dict[str, Any], setdata: "SetData | Lookup",
               have: Callable[[str], bool] | None = None) -> dict[str, Any]:
    """My items against one comp's item holders (``items``: ``held_items``; the holders: the comp's ``carriers``).

    Each completed item goes to at most one holder and each holder takes at most ITEM_SLOTS (``_assign``); an
    item's fit on a holder is 1.0 in its own recommended build (``core``, in as many copies as one of its builds
    lists), else the share of boards where that unit carries it (``item_carriers``, one copy), times the holder's
    role share (the main carry 1.0, ITEM_ROLE_SECOND / ITEM_ROLE_PICK); a tank item goes to a tank holder at
    ITEM_ROLE_SECOND. Then components, on holders with a slot still open: two in hand that make an item a holder
    uses are that item (one slot, COMPONENT_FIT x its fit each), a component whose partner is not in hand counts
    COMPONENT_LONE of that. An emblem (only in ``items`` without a hand) counts 1.0 when the comp plays its trait.
    ``have`` (unit id -> on my board or bought): an unlock-only holder I do not have is left out (the next holder takes
    its place; the shop never offers it); without ``have`` every holder counts. An item on a holder stays there
    unless another holder fits it ITEM_MOVE_MIN better (``_assign``).

    Returns ``{value, assigned: [{item, name, to_unit, to_name, fit, core, source, where, on, on_name, stays}],
    components: [{item, name, to_unit, to_name, makes, makes_name, fit, where, with, with_name (the pair's other
    component, None alone)}], emblems: [...], unused: [{item, name, where, on, on_name}], missing: [{item, name,
    count, parts, have: [component names]}], carry, carry_name, held, held_commit, matched, matched_commit, counted,
    fit_sum, completed_sum, commit_sum, component_sum, pairs}``: ``value`` = ``fit_sum`` (what was credited;
    ``completed_sum`` of it from completed items, ``commit_sum`` from those other than tank items, ``component_sum``
    from components) / max(completed + COMPONENT_FIT x components + emblems, ITEM_FIT_FLOOR), 1.0 = everything I hold
    used at its best on the main carry; ``missing``: the main carry's first build items not on it yet, as many as its
    slots my completed items leave open (ITEM_MISSING_TOP rows at most, copies as ``count``), ``have`` naming the
    held components that go into one (a held copy named for the first missing item it goes into only); ``held`` / ``matched``: completed items held / assigned; ``held_commit`` /
    ``matched_commit``: the same without tank items (``items_weight``, the 装备更合 tag); ``pairs``: items my
    component pairs make for the comp's holders."""
    lk = _lk(setdata)
    carriers = comp.get("carriers")
    if carriers is None:
        carriers = item_carriers(comp, None, lk)
    carriers = [c for c in carriers if not c.get("unlockable") or have is None or have(c["id"])][: int(ITEM_HOLDERS_MAX)]
    completed = list(items.get("completed") or [])
    components = list(items.get("components") or [])
    emblem_rows = list(items.get("emblems") or [])
    cache: dict[str, list[Option]] = {}

    def options(base: str) -> list[Option]:
        if base not in cache:
            cache[base] = _item_options(base, carriers, lk)
        return cache[base]

    bases = [lk.base_item(h["id"]) for h in completed]
    opts = [options(b) for b in bases]
    stays = [next((ci for ci, c in enumerate(carriers) if c["id"] == h.get("on")), None) for h in completed]
    assign = _assign(opts, bases, stays, ITEM_SLOTS, main=next((ci for ci, c in enumerate(carriers) if c["main"]), None))
    assigned, unused, load, on_main = [], [], [0] * len(carriers), []
    copies: dict[tuple[int, str], int] = {}  # (carrier, item) -> copies credited there (``Option`` copies)
    total = 0.0
    for k, h in enumerate(completed):
        ci = assign[k]
        row = {"item": h["id"], "name": lk.item_name(h["id"]), "where": h.get("where"), "on": h.get("on"),
               "on_name": lk.unit_name(h["on"]) if h.get("on") else None}
        if ci is None:
            unused.append(row)
            continue
        f, core, _, src, _ = next(o for o in opts[k] if o[2] == ci)
        c = carriers[ci]
        load[ci] += 1
        copies[(ci, bases[k])] = copies.get((ci, bases[k]), 0) + 1
        total += f
        if c["main"]:
            on_main.append(lk.base_item(h["id"]))
        assigned.append(dict(row, to_unit=c["id"], to_name=lk.unit_name(c["id"]), fit=round(f, 3), core=core, source=src,
                             stays=h.get("on") == c["id"]))
    completed_sum = total
    comp_rows: list[dict[str, Any]] = []
    taken: set[int] = set()
    has = {(a["to_unit"], lk.base_item(a["item"])) for a in assigned}
    caps: dict[tuple[int, str], int] = {}

    def seats(made: str) -> list[Option]:
        rows = options(made)
        for o in rows:
            caps[(o[2], made)] = o[4]
        return rows

    def credit_parts(credit: float, ci: int, made: str, parts: list[tuple[int, int | None]]) -> None:
        nonlocal total
        load[ci] += 1
        copies[(ci, made)] = copies.get((ci, made), 0) + 1
        for k, other in parts:
            taken.add(k)
            total += credit
            h = components[k]
            comp_rows.append({"item": h["id"], "name": lk.item_name(h["id"]), "where": h.get("where"), "to_unit": carriers[ci]["id"],
                              "to_name": lk.unit_name(carriers[ci]["id"]), "makes": made, "makes_name": lk.item_name(made),
                              "fit": round(credit, 3), "with": components[other]["id"] if other is not None else None,
                              "with_name": lk.item_name(components[other]["id"]) if other is not None else None})

    def free(ci: int, made: str) -> bool:
        return load[ci] < ITEM_SLOTS and copies.get((ci, made), 0) < caps[(ci, made)]

    # pairs first: two components in hand that make an item a holder uses are that item (one slot); on ties an
    # item the holder does not have yet, the main carry, the first copies
    pairs = []
    for k1 in range(len(components)):
        for k2 in range(k1 + 1, len(components)):
            made = lk.recipes.get(tuple(sorted((components[k1]["id"], components[k2]["id"]))))  # type: ignore[arg-type]
            if made and lk.match_kind(made) == "completed":
                pairs += [(COMPONENT_FIT * f, (carriers[ci]["id"], made) in has, ci, k1, k2, made) for f, _, ci, _, _ in seats(made)]
    for credit, _, ci, k1, k2, made in sorted(pairs, key=lambda t: (-t[0], t[1], t[2], t[3], t[4], t[5])):
        if k1 not in taken and k2 not in taken and free(ci, made):
            credit_parts(credit, ci, made, [(k1, k2), (k2, k1)])
    # then a component whose partner is not in hand (used by a pair, or none): COMPONENT_LONE of a pair's credit
    lone = [(COMPONENT_FIT * COMPONENT_LONE * f, (carriers[ci]["id"], made) in has, ci, k, made)
            for k, h in enumerate(components) if k not in taken for made in lk.builds_into.get(h["id"], []) for f, _, ci, _, _ in seats(made)]
    for credit, _, ci, k, made in sorted(lone, key=lambda t: (-t[0], t[1], t[2], t[3], t[4])):
        if k not in taken and free(ci, made):
            credit_parts(credit, ci, made, [(k, None)])
    traits = set(comp.get("traits") or [])
    em_out = []
    for h in emblem_rows:
        tid = lk.emblems.get(h["id"])
        ok = bool(tid and tid in traits)
        total += 1.0 if ok else 0.0
        em_out.append({"item": h["id"], "name": lk.item_name(h["id"]), "trait": tid, "fit": 1.0 if ok else 0.0, "where": h.get("where")})
    main = next((c for c in carriers if c["main"]), None)
    missing: list[dict[str, Any]] = []
    if main is not None:
        left = list(on_main)
        open_slots = ITEM_SLOTS - len(on_main)  # my completed items on it: only what still fits is missing
        from collections import Counter

        pool = Counter(h["id"] for h in components)  # each held component named for one missing item only
        for iid in main["build"]:
            base = lk.base_item(iid)
            if base in left:
                left.remove(base)
                continue
            if sum(m["count"] for m in missing) >= open_slots:
                break
            twin = next((m for m in missing if m["item"] == base), None)
            if twin is not None:  # a build with two copies (死亡之刃 x2): one row
                twin["count"] += 1
                continue
            parts = lk.composition(base)
            have = []
            for part in parts:
                if pool[part] > 0:
                    pool[part] -= 1
                    have.append(part)
            missing.append({"item": base, "name": lk.item_name(base), "count": 1, "parts": parts,
                            "have": [lk.item_name(x) for x in dict.fromkeys(have)]})
    denom = len(completed) + COMPONENT_FIT * len(components) + len(emblem_rows)
    return {
        "value": round(total / max(denom, ITEM_FIT_FLOOR), 3) if denom else 0.0, "fit_sum": round(total, 3),
        "completed_sum": round(completed_sum, 3), "component_sum": round(total - completed_sum - sum(e["fit"] for e in em_out), 3),
        "pairs": sum(1 for r in comp_rows if r["with"] is not None) // 2,
        "commit_sum": round(sum(a["fit"] for a in assigned if not lk.tank_item(a["item"])), 3),
        "matched_commit": sum(1 for a in assigned if not lk.tank_item(a["item"])),
        "assigned": assigned, "components": comp_rows, "emblems": em_out, "unused": unused, "missing": missing[:ITEM_MISSING_TOP],
        "carry": main["id"] if main else None, "carry_name": lk.unit_name(main["id"]) if main else None,
        "held": len(completed), "held_commit": held_commit(completed, lk), "matched": len(assigned),
        "counted": len(completed) + len(components) + len(emblem_rows),
    }


def held_commit(completed: Sequence[dict[str, Any]], setdata: "SetData | Lookup") -> int:
    """Completed items that commit the board to comps (``items_weight``): every completed copy but tank items."""
    lk = _lk(setdata)
    return sum(1 for h in completed if not lk.tank_item(h["id"]))


def item_reach(comp: dict[str, Any], held: Holdings, stage: Any) -> dict[str, Any]:
    """Whether my items count for the comp, one rule for the item term of the score and the "按你的装备" list:
    ``{reach, shared, late}``. ``shared``: the comp's units on my board (1 each) or maybe on the bench (``Holdings.maybe``)
    (LEDGER_ONLY_WEIGHT each); ``late``: the stage is ITEM_RAMP[0] or later; ``reach``: not late (or the stage is
    unknown), or ``shared`` reaches ITEMS_REACH_SHARED."""
    now, start = _stage_ord(stage), _stage_ord(ITEM_RAMP[0])
    late = now is not None and start is not None and now >= start
    shared = sum(1.0 if held.on_board(u["id"]) else LEDGER_ONLY_WEIGHT if held.maybe(u["id"]) else 0.0 for u in comp["units"])
    return {"reach": not late or shared >= ITEMS_REACH_SHARED, "shared": round(shared, 2), "late": late}


def item_ramp(stage: Any) -> float | None:
    """How far a round is from the early item weight to the late one: 0 up to ITEM_RAMP[0], 1 from ITEM_RAMP[1],
    linear between; None when the stage is unknown."""
    now, lo, hi = _stage_ord(stage), _stage_ord(ITEM_RAMP[0]), _stage_ord(ITEM_RAMP[1])
    if now is None or lo is None or hi is None:
        return None
    return round(min(1.0, max(0.0, (now - lo) / max(1, hi - lo))), 3)


def items_weight(stage: Any, held: int) -> dict[str, Any]:
    """The item term's weight: W_ITEMS_EARLY up to ITEM_RAMP[0], falling linearly to W_ITEMS by ITEM_RAMP[1],
    once ``held`` (completed items held other than tank items: ``held_commit``) reaches ITEM_COMMIT_MIN; W_ITEMS
    otherwise and when the stage is unknown. ``{weight, ramp, early (the early weight applies in part), note}``."""
    ramp = item_ramp(stage)
    early = held >= ITEM_COMMIT_MIN and ramp is not None and ramp < 1.0
    weight = W_ITEMS + (W_ITEMS_EARLY - W_ITEMS) * (1.0 - ramp) if early else W_ITEMS  # type: ignore[operator]
    if ramp is None:
        note = f"不知道当前阶段：装备按 {W_ITEMS} 算"
    elif held < ITEM_COMMIT_MIN:
        note = f"坦克装以外的成装不到 {ITEM_COMMIT_MIN:g} 件：装备按 {W_ITEMS} 算"
    else:
        note = (f"已有 {held} 件坦克装以外的成装：{ITEM_RAMP[0]} 前装备按 {W_ITEMS_EARLY} 算（棋子还便宜、能换，做好的装备换不掉），"
                f"到 {ITEM_RAMP[1]} 逐步降到 {W_ITEMS}；现在 {weight:.2f}")
    return {"weight": round(weight, 3), "ramp": ramp, "early": early, "note": note}


def _shrunk(avg: float | None, games: int | None) -> float | None:
    if avg is None:
        return None
    n = games if isinstance(games, int) and games > 0 else 0
    return (avg * n + MEAN_PLACE * PRIOR_GAMES) / (n + PRIOR_GAMES)


def _contest_entries(comp: dict[str, Any], opponents: Sequence[dict[str, Any]], lk: Lookup) -> list[dict[str, Any]]:
    core = _core_ids(comp)
    cw = {u: lk.weight(u) for u in core}
    total = sum(cw.values()) or 1.0
    out = []
    for p in opponents:
        stars = {}
        for u in p.get("units") or []:
            if isinstance(u, dict) and u.get("id"):
                stars[u["id"]] = max(stars.get(u["id"], 0), int(u.get("star") or 1))
        shared = [u for u in core if u in stars]
        if len(shared) < CONTEST_MIN_SHARED:
            continue
        share = sum(cw[u] for u in shared) / total
        out.append({
            "slot": p.get("slot"),
            "name": p.get("name") or "",
            "health": p.get("health"),
            "share": round(share, 3),
            "shared": [{"id": u, "name": lk.unit_name(u), "star": stars[u]} for u in shared],
            "carries": [{"id": u, "name": lk.unit_name(u), "star": stars[u]} for u in comp.get("carries") or [] if u in stars],
        })
    out.sort(key=lambda e: -e["share"])
    return out


def score_comp(
    comp: dict[str, Any],
    held: Holdings,
    board: Sequence[dict[str, Any]] | None,
    opponents: Sequence[dict[str, Any]] | None,
    setdata: "SetData | Lookup",
    hand: dict[str, Any] | None = None,
    items: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score one candidate: ``{score, why, breakdown: {coverage, stars, items, contested, strength}}``,
    plus ``augments``, ``emblems`` and ``carry`` when ``hand`` (``hand_context``) is given.

    Each breakdown term has ``points`` (added to the score) plus what it was computed from; the hand's
    terms also carry ``reasons`` (Chinese, one line each). The items term is ``item_match`` x
    ``items_weight`` (the hand's stage); ``items``: ``held_items(board, hand)`` when the caller has it."""
    lk = _lk(setdata)
    weights, total = _comp_weights(comp, lk)
    got, owned, missing = 0.0, [], []
    heroes = set((hand or {}).get("hero_units") or [])  # a hero augment's unit: held, as the missing-carry term counts it
    # a unit a card handed over that counts only where its trait is the comp's vertical (granted_units' need_trait)
    gated = {g["id"]: g["need_trait"] for g in (hand or {}).get("granted_units") or [] if g.get("need_trait") and not held.on_board(g["id"])}
    for u in comp["units"]:
        uid = u["id"]
        if held.on_board(uid):
            credit, where = 1.0, "board"
        elif uid in heroes:
            credit, where = 1.0, "augment"
        elif held.maybe(uid) and not (uid in gated and not _plays_vertical(comp, gated[uid], lk)):
            credit, where = LEDGER_ONLY_WEIGHT, "ledger"
        else:
            missing.append(uid)
            continue
        got += weights[uid] * credit
        owned.append({"id": uid, "name": lk.unit_name(uid), "where": where, "min": held.low(uid), "max": held.high(uid)})
    coverage = got / total if total else 0.0
    star_w, starred = 0.0, []
    for u in comp["units"]:
        s = held.board_star.get(u["id"]) or 0
        if u["core"] and s >= 2:
            star_w += (s - 1) * STAR_UNIT_BONUS * weights[u["id"]]
            starred.append({"id": u["id"], "name": lk.unit_name(u["id"]), "star": s})
    stars = star_w / total if total else 0.0
    mine = items if items is not None else held_items(board, hand, lk, emblems=hand is None)
    match = item_match(comp, mine, lk, have=held.in_hand)
    iw = items_weight((hand or {}).get("stage"), match["held_commit"])
    reach = item_reach(comp, held, (hand or {}).get("stage"))
    contest = _contest_entries(comp, opponents or [], lk)
    contest_sum = sum(e["share"] for e in contest)
    avg = comp.get("avg_place")
    shrunk = _shrunk(avg, comp.get("games"))
    strength = (MEAN_PLACE - shrunk) * W_STRENGTH if shrunk is not None else 0.0
    # Before UNITS_COUNT_FROM a board is this comp only from CLASSIFY_MIN_SHARED of its units on it (a unit maybe on the
    # bench: LEDGER_ONLY_WEIGHT), the rule classify_board and the item reach use: below it the units it shares count nothing
    # yet - nobody rolls before it, an early board is what the shop gave, and one or two cheap units are on every one
    # (主宰 · 奥拉夫 was the target from 1-2 of 2026-11-30's game on 奥拉夫 alone). With the stage unknown, a board of fewer
    # than CLASSIFY_MIN_SHARED units is early too (a player fields as many units as their level: below 3, stage 1; that
    # 1-2 write had no stage read). From it every shared unit counts, as before: a board turning to another comp keeps
    # its target by the hold's rounds.
    shared = sum(LEDGER_ONLY_WEIGHT if o["where"] == "ledger" else 1.0 for o in owned)
    now, since = _stage_ord((hand or {}).get("stage")), _stage_ord(UNITS_COUNT_FROM)
    fielded = len([u for u in board or [] if isinstance(u, dict) and u.get("id")])
    early = (now < since) if now is not None and since is not None else fielded < CLASSIFY_MIN_SHARED
    counts = not early or shared >= min(CLASSIFY_MIN_SHARED, len(comp["units"]))  # a comp listing fewer units (synthetic): all
    breakdown = {
        "coverage": {"points": round(W_COVER * coverage, 3) if counts else 0.0, "value": round(coverage, 3), "owned": owned,
                     "missing": [{"id": u, "name": lk.unit_name(u)} for u in missing], "source": "eog+ledger",
                     "shared": round(shared, 2), "gated": not counts,
                     "note": "按费用和核心加权；可能在备战席（上回合在场或刚买）、不在场上的棋子算一半"
                             + ("" if counts else f"；和这套共有的棋子不到 {CLASSIFY_MIN_SHARED} 个，先不按棋子算")},
        "stars": {"points": round(W_COVER * stars, 3) if counts else 0.0, "units": starred, "source": "eog"},
        "items": {"points": round(iw["weight"] * match["value"], 3) if reach["reach"] else 0.0, **match, "weight": iw["weight"],
                  "ramp": iw["ramp"], "early": iw["early"], **reach, "bench_read": mine.get("bench_read"),
                  "source": "eog" + ("+screen" if mine.get("bench_read") else "") + "+" + comp["source"],
                  "note": _items_note() + "；" + iw["note"] + ("" if reach["reach"] else "；" + _reach_text(reach["shared"]))},
        "contested": {"points": round(-W_CONTEST * contest_sum, 3), "players": contest, "source": "eog",
                      "note": NOTE_BOARDS},
        "strength": {"points": round(strength, 3), "avg_place": avg, "games": comp.get("games"),
                     "shrunk": _r(shrunk), "source": comp.get("place_source"),
                     "note": f"均名按 {PRIOR_GAMES} 局的先验向 {MEAN_PLACE} 收缩" if shrunk is not None else "没有均名数据"},
        "core_item": core_item_term(comp.get("core_item"), mine, lk),
    }
    if hand is not None:
        base = sum(breakdown[k]["points"] for k in ("coverage", "stars", "items")) + max(0.0, breakdown["strength"]["points"])
        breakdown.update(_hand_terms(comp, held, hand, base, lk))
    score = sum(t["points"] for t in breakdown.values())
    why = _why(comp, owned, starred, match, contest, avg)
    if breakdown["core_item"]["points"] < 0:
        why += f" · 缺核心装 {breakdown['core_item']['name']}"
    if hand is not None:
        why += _why_hand(breakdown)
    return {"score": round(score, 3), "why": why, "breakdown": breakdown, "early": early,
            "fixed": fixed_reasons(comp, held, breakdown, owned, fielded, lk)}


def fixed_reasons(comp: dict[str, Any], held: Holdings, breakdown: dict[str, Any], owned: Sequence[dict[str, Any]],
                  fielded: int, lk: Lookup) -> list[dict[str, str]]:
    """What can put a comp ahead of a better tier (the panel ranks tier first early, ``panel._values``), as Ray put it -
    "unless it is a lucky start or an augment has fixed what to play": ``[{kind, text}]``, empty for neither.

    * lucky (特别胡): its main carry on my board at 2 stars or more, its core item held or craftable (or it has none:
      ``core_item_term`` costs nothing), and my board is this comp - CLASSIFY_MIN_SHARED of its units on it, more than
      half of the units I field.
    * encounter (城邦定死): the lobby's encounter handed me this comp's main carry (``encounter_gift``).
    * augment (海克斯定死): a picked augment that is this comp's hero (its unit is in the comp) or built on its main trait
      (``main_traits``; a trait it only plays beside another does not fix it, Ray 2026-11-30); formerly: built on a trait it
      plays (the hand's hero / trait parts, ``_hand_terms``)."""
    out = []
    carry = main_carry(comp)
    star = int(held.board_star.get(carry) or 0) if carry else 0
    on = sum(1 for o in owned if o["where"] in ("board", "augment"))
    core = breakdown.get("core_item") or {}
    if carry and star >= 2 and float(core.get("points") or 0.0) == 0.0 and on >= CLASSIFY_MIN_SHARED and on * 2 > fielded:
        has = ("、核心装 " + core["name"] + ("已有" if core.get("held") else "能合")) if core.get("item") else ""
        out.append({"kind": "lucky", "text": f"特别胡：主C {lk.unit_name(carry)} {star}★{has}、场上 {on}/{fielded} 是这套"})
    rows = (breakdown.get("augments") or {}).get("augments") or []
    for r in rows:  # an augment certain to make a unit 3-star that this comp is built on (the promised part's ``fixes``)
        for p in r.get("parts") or []:
            if p.get("key") == "promised" and p.get("fixes"):
                out.append({"kind": "augment", "promised": True, "text": f"海克斯定死：「{r['name']}」必出三星 {lk.unit_name(p['unit'])}"})
    names = [r["name"] for r in rows if not any(p.get("key") == "promised" and p.get("fixes") for p in r.get("parts") or [])
             and any((p.get("key") == "hero" or (p.get("key") == "trait" and p.get("fixes"))) and (p.get("points") or 0) > 0
                     for p in r.get("parts") or [])]
    if names:
        out.append({"kind": "augment", "text": "海克斯定死：" + "、".join(f"「{n}」" for n in names)})
    enc = breakdown.get("encounter") or {}
    if enc.get("main_carry"):  # the encounter handed me this comp's main carry: as an augment that fixes the comp
        out.append({"kind": "encounter", "text": f"城邦定死：送的 {enc['name']} 是这套的主C"})
    return out


def _why_hand(bd: dict[str, Any]) -> str:
    parts = []
    if bd["augments"]["points"]:
        parts.append("海克斯契合 " + "、".join(r["name"] for r in bd["augments"]["augments"] if r["points"]))
    held = [r["name"] for r in bd["emblems"]["emblems"] if r["status"] == "held" and r["points"]]
    made = [r["name"] for r in bd["emblems"]["emblems"] if r["status"] == "craftable"]
    if held:
        parts.append("纹章 " + "、".join(held))
    if made:
        parts.append("可合 " + "、".join(made))
    if bd["carry"]["points"]:
        parts.append(f"主C {bd['carry']['carry_name']} 不在手（{bd['carry']['points']:+.2f}）")
    if (bd.get("encounter") or {}).get("points"):
        parts.append(f"城邦送的 {bd['encounter']['name']}")
    if (bd.get("collab") or {}).get("points"):
        parts.append(f"合奏 {bd['collab']['count']} 个")
    return "".join(" · " + p for p in parts)


def _why(comp, owned, starred, items, contest, avg) -> str:
    on_board = sum(1 for o in owned if o["where"] == "board")
    text = f"场上有 {on_board}/{len(comp['units'])}"
    if len(owned) > on_board:
        text += f"（另 {len(owned) - on_board} 个可能在备战席）"
    parts = [text]
    if starred:
        parts.append("核心 " + "、".join(f"{s['name']}{s['star']}★" for s in starred[:3]))
    if items["held"]:
        parts.append(f"装备合 {items['matched']}/{items['held']}")  # completed items this comp's holders take / held
    if contest:
        parts.append(f"{len(contest)} 人在争")
    if avg is not None:
        src = "Blitz" if comp.get("place_source") == "blitz" else "MetaTFT"
        parts.append(f"均名 {avg:.2f}（{src} {comp.get('games') or 0} 局）")
    return " · ".join(parts)


def score_all(
    cands: Sequence[dict[str, Any]],
    held: Holdings,
    board: Sequence[dict[str, Any]] | None,
    opponents: Sequence[dict[str, Any]] | None,
    setdata: "SetData | Lookup",
    hand: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Every candidate scored, best first (score, then average placement, then key):
    ``[{comp, score, why, breakdown, share, needs}]``. ``needs``: the augments the comp is clustered on that I have not
    picked (``needs_augments``): such a comp is listed but not suggested (``panel.in_play``). ``share`` is the plain owned share of the comp's
    units (upper bound > 0). The panel scores once and hands the list to ``rank_comps`` /
    ``comps_state`` and to the target choice. ``hand``: ``hand_context`` (augments, emblems,
    missing carry); None scores units, items and data only, as before."""
    lk = _lk(setdata)
    mine = held_items(board, hand, lk, emblems=hand is None)
    picked = {a.get("id") for a in (hand or {}).get("augments") or []}
    scored = []
    for c in cands:
        s = score_comp(c, held, board, opponents, lk, hand=hand, items=mine)
        n = len(c["units"]) or 1
        share = sum(1 for u in c["units"] if held.in_hand(u["id"])) / n
        avg = c.get("avg_place") if c.get("avg_place") is not None else 9.0
        needs = [a for a in c.get("needs_augments") or [] if a not in picked]
        # a comp not built on a trait a picked trait augment asks for (hand's vertical_traits): its names; the panel
        # suggests only comps without (panel.in_play) while any is left
        off = [lk.trait_name(t) for t in (hand or {}).get("vertical_traits") or [] if not _plays_vertical(c, t, lk)]
        scored.append(({"comp": c, **s, "share": round(share, 3), "needs": needs, "off_trait": off}, (-s["score"], avg, c["key"])))
    scored.sort(key=lambda x: x[1])
    return [x for x, _ in scored]


def rank_comps(
    cands: Sequence[dict[str, Any]],
    held: Holdings,
    board: Sequence[dict[str, Any]] | None,
    opponents: Sequence[dict[str, Any]] | None,
    setdata: "SetData | Lookup",
    top: int = 3,
    dedupe: bool = True,
    scored: Sequence[dict[str, Any]] | None = None,
    hand: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Candidates by score, best first: ``[{comp, score, why, breakdown, share, variants: [{key, name, score}]}]``.

    With ``dedupe`` the best entry of each family stands for it and for every comp with its display name (two
    sources' copies, or two variants the page cannot tell apart; as ``panel.rivals``), the others are listed as
    its variants. ``scored``: ``score_all``'s list for these inputs (not changed), else scored here (with ``hand``)."""
    if scored is None:
        scored = score_all(cands, held, board, opponents, setdata, hand=hand)
    out: list[dict[str, Any]] = []
    families: dict[str, dict[str, Any]] = {}
    names: dict[str, dict[str, Any]] = {}
    for x in scored:
        fam, name = x["comp"]["family"], _same_name(x["comp"].get("name"))
        head = families.get(fam) or names.get(name)
        if dedupe and head is not None:
            head["variants"].append({"key": x["comp"]["key"], "name": x["comp"]["name"], "score": x["score"]})
            families.setdefault(fam, head)
            continue
        y = dict(x, variants=[])
        families[fam] = y
        names.setdefault(name, y)
        out.append(y)
    return out[:top] if top else out


# ------------------------------------------------------------------ items -> comps ("按你的装备")


def _held_view(rows: Sequence[dict[str, Any]], lk: Lookup) -> list[dict[str, Any]]:
    return [{"item": h["id"], "name": lk.item_name(h["id"]), "where": h.get("where"),
             "on_name": lk.unit_name(h["on"]) if h.get("on") else None} for h in rows]


def gear_held(board: Sequence[dict[str, Any]] | None, hand: dict[str, Any] | None, setdata: "SetData | Lookup") -> dict[str, Any]:
    """What my items are, for the target card's 装备 section (the item term of every score is matched from the same
    ``held_items``): ``{held: {completed, components}, bench_read, stage, weight (``items_weight``), missing}``,
    ``missing``: one line each for what the items were not read from (the item bench) or why they do not point at a
    comp (no completed item, only tank items)."""
    lk = _lk(setdata)
    mine = held_items(board, hand, lk, emblems=False)
    stage = (hand or {}).get("stage")
    commit = held_commit(mine["completed"], lk)
    missing = []
    if mine["bench_read"] is False:
        missing.append("装备栏没读到：只算了场上棋子身上的装备")
    elif mine["bench_read"] is None:
        missing.append("没有对局中的装备栏读数：只算了场上棋子身上的装备")
    if not mine["completed"]:
        missing.append("还没有成装：散件还能合成别的，不按散件推荐阵容")
    elif not commit:
        missing.append("只有坦克装：哪套阵容的前排都用得上，不按它推荐阵容")
    return {"held": {"completed": _held_view(mine["completed"], lk), "components": _held_view(mine["components"], lk)},
            "bench_read": mine["bench_read"], "stage": str(stage) if stage else None, "weight": items_weight(stage, commit), "missing": missing}


# ------------------------------------------------------------------ emblems -> comps ("有转职玩什么")

EMBLEM_COMPS_TOP = 3  # comps listed per emblem trait


def _same_name(name: Any) -> str:
    """A comp name for comparing (as ``panel._same_name``): two comps with one display name are one comp."""
    return "".join(str(name or "").split())


def emblem_comps(
    hand: dict[str, Any] | None,
    cands: Sequence[dict[str, Any]],
    setdata: "SetData | Lookup",
    scored: Sequence[dict[str, Any]] | None = None,
    top: int = EMBLEM_COMPS_TOP,
) -> list[dict[str, Any]]:
    """For each emblem trait in hand (held, or craftable now from a Spatula / Frying Pan and a component),
    the comps that play the trait, one per family and one per name (two sources' copies of one comp):

    ``[{trait, trait_name, emblems: [{item, name, status (held|craftable), where, on_name, from}],
    comps: [{key, name, score, avg_place, games, place_source, key_trait, count, after, breakpoints,
    tier_up, effect, blitz}]}]``. Comps are ordered by their score in ``scored`` (``score_all`` with the
    same ``hand``: the emblem already counts there), else by average placement; a comp where the trait
    is key (in its name, or listed at tier 2+) comes first. ``blitz``: the Blitz row of that emblem in
    that comp ({avg_place, comp_avg, gain, games, pick_rate, holders})."""
    if not hand:
        return []
    lk = _lk(setdata)
    by_trait: dict[str, list[dict[str, Any]]] = {}
    for e in hand.get("emblems") or []:
        if e.get("trait"):
            by_trait.setdefault(e["trait"], []).append({"item": e["item"], "name": e["name"], "status": "held", "where": e["where"],
                                                        "on_name": e.get("on_name"), "from": None})
    for c in hand.get("craftable") or []:
        if c.get("kind") == "emblem" and c.get("trait"):
            rows = by_trait.setdefault(c["trait"], [])
            if not any(r["item"] == c["item"] and r["status"] == "craftable" for r in rows):
                rows.append({"item": c["item"], "name": c["name"], "status": "craftable", "where": None, "on_name": c.get("on_name"),
                             "from": [c["base_name"], c["partner_name"]]})
    score_of = {x["comp"]["key"]: x["score"] for x in scored or []}
    order = [x["comp"] for x in scored] if scored else sorted(cands, key=lambda c: (c.get("avg_place") or 9.0, c["key"]))
    out = []
    traits_of: dict[str, dict[str, dict[str, Any]]] = {}  # comp key -> comp_traits, computed once per call
    for tid, ems in by_trait.items():
        rows, fams, names = [], set(), set()
        for c in order:
            if c["family"] in fams or _same_name(c.get("name")) in names:
                continue
            tr = traits_of.get(c["key"])
            if tr is None:
                tr = traits_of[c["key"]] = comp_traits(c, lk)
            info = next((i for i in (emblem_info(c, e["item"], tid, lk, tr) for e in ems) if i is not None), None)
            if info is None:
                continue
            fams.add(c["family"])
            names.add(_same_name(c.get("name")))
            up, effect = emblem_effect(tid, info)
            stat = next(((c.get("emblem_stats") or {}).get(e["item"]) for e in ems if (c.get("emblem_stats") or {}).get(e["item"])), None)
            rows.append({"key": c["key"], "name": c["name"], "score": score_of.get(c["key"]), "avg_place": c.get("avg_place"),
                         "games": c.get("games"), "place_source": c.get("place_source"), "key_trait": info["key"], "count": info["count"],
                         "after": info["count"] + 1, "breakpoints": info["breakpoints"], "tier_up": up, "effect": effect, "blitz": stat})
        rows.sort(key=lambda r: not r["key_trait"])  # stable: score order inside each group
        out.append({"trait": tid, "trait_name": lk.trait_name(tid), "emblems": ems, "comps": rows[:top] if top else rows,
                    "note": "按阵容得分排（纹章已算进得分），羁绊是阵容核心的排前面；可合成的纹章还没合"})
    out.sort(key=lambda r: (not any(e["status"] == "held" for e in r["emblems"]), r["trait_name"]))
    return out


# ------------------------------------------------------------------ boards


def classify_board(
    units: Iterable[Any] | None, comps: Sequence[dict[str, Any]], setdata: "SetData | Lookup"
) -> dict[str, Any] | None:
    """The comp a board is closest to: ``{key, id, name, family, overlap, shared: [{id, name, star}],
    confident}`` or None for an empty board / no comps.

    ``overlap`` is the weighted Jaccard of the board's units and the comp's units (cost- and
    core-weighted): units of the board outside the comp count against it, as do comp units missing
    from the board. ``confident`` needs ``CLASSIFY_MIN_OVERLAP`` and ``CLASSIFY_MIN_SHARED``."""
    lk = _lk(setdata)
    stars: dict[str, int] = {}
    for u in units or []:
        uid = u.get("id") if isinstance(u, dict) else u
        if isinstance(uid, str) and uid:
            star = u.get("star") if isinstance(u, dict) else 1
            stars[uid] = max(stars.get(uid, 0), int(star or 1))
    if not stars or not comps:
        return None
    best = None
    for raw in comps:
        c = as_candidate(raw, lk)
        cw = {u["id"]: lk.weight(u["id"], u["core"]) for u in c["units"]}
        inter = sum(w for u, w in cw.items() if u in stars)
        union = sum(cw.values()) + sum(lk.weight(u, False) for u in stars if u not in cw)
        overlap = inter / union if union else 0.0
        avg = c.get("avg_place") if c.get("avg_place") is not None else 9.0
        k = (overlap, -avg)
        if best is None or k > best[0]:
            best = (k, c, [u for u in cw if u in stars])
    (overlap, _), c, shared = best
    return {
        "key": c["key"],
        "id": c["id"],
        "name": c["name"],
        "family": c["family"],
        "overlap": round(overlap, 3),
        "shared": [{"id": u, "name": lk.unit_name(u), "star": stars[u]} for u in shared],
        "confident": overlap >= CLASSIFY_MIN_OVERLAP and len(shared) >= CLASSIFY_MIN_SHARED,
    }


def contested(
    match: dict[str, Any] | None,
    comps: Sequence[dict[str, Any]],
    setdata: "SetData | Lookup",
    pool: Sequence[dict[str, Any]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Per comp key, the living opponents that hold >= ``CONTEST_MIN_SHARED`` of its core units:
    ``[{slot, name, health, share, shared: [{id, name, star}], carries, nearest, plays_it}]``.

    ``share`` is the cost-weighted share of the comp's core on their board; ``plays_it`` is true when
    their board's nearest comp (among ``pool``, default ``comps``) is of the same family, or the share
    reaches ``CONTEST_PLAYS_SHARE``. Names are the in-game names from the match file."""
    lk = _lk(setdata)
    cands = [as_candidate(c, lk) for c in comps]
    pool_c = [as_candidate(c, lk) for c in pool] if pool else cands
    opps = opponents(match)
    nearest = {p.get("slot"): classify_board(p.get("units"), pool_c, lk) for p in opps}
    out: dict[str, list[dict[str, Any]]] = {}
    for c in cands:
        rows = []
        for e in _contest_entries(c, opps, lk):
            n = nearest.get(e["slot"])
            same = bool(n and n["family"] == c["family"] and n["confident"])
            rows.append(dict(e, nearest=n["name"] if n else None, plays_it=same or e["share"] >= CONTEST_PLAYS_SHARE))
        out[c["key"]] = rows
    return out


# ------------------------------------------------------------------ stars


def _copies_text(missing: list[int]) -> str:
    a, b = missing
    return f"{a} 张" if a == b else f"{a}–{b} 张"


def star_advice(comp: dict[str, Any], held: Holdings, setdata: "SetData | Lookup") -> dict[str, Any]:
    """'D 到哪停' for one comp from its Blitz win/play conditions on unit stars.

    Returns ``{key, name, available, rows: [{id, name, star, kind, avg_place, avg_place_without, gain,
    pick_rate, my_star, copies: [low, high], need, missing: [fewest, most], met, maybe}], advice: [str],
    stop: bool, source, note}``. ``maybe``: enough copies acquired (ledger) but the star is not on the
    board, so it may be on the bench or the copies were sold."""
    lk = _lk(setdata)
    comp = as_candidate(comp, lk)
    best: dict[tuple[str, int], dict[str, Any]] = {}
    for c in comp.get("conditions") or []:
        star = c.get("star")
        if c.get("type") != "unit" or star not in (2, 3) or not c.get("id"):
            continue
        k = (c["id"], star)
        if k not in best or (c.get("improvement") or 0) > (best[k].get("improvement") or 0):
            best[k] = c
    base = {"key": comp["key"], "name": comp["name"], "source": "blitz", "note": NOTE_STARS}
    if not best:
        return dict(base, available=False, rows=[], advice=[], stop=None,
                    note="这套阵容没有 Blitz 的星级条件数据")
    rows = []
    for (uid, star), c in best.items():
        need = COPIES_FOR_STAR[star]
        lo, hi = held.low(uid), held.high(uid)
        my_star = held.board_star.get(uid)
        met = bool(my_star and my_star >= star)
        rows.append({
            "id": uid, "name": lk.unit_name(uid), "star": star, "kind": c.get("kind", "win"),
            "avg_place": c.get("avg_placement"), "avg_place_without": c.get("avg_placement_without"),
            "gain": c.get("improvement"), "pick_rate": c.get("pick_rate"),
            "my_star": my_star, "copies": [lo, hi], "need": need,
            "missing": [0, 0] if met else [max(0, need - hi), max(0, need - lo)],
            "met": met, "maybe": (not met) and hi >= need,
        })
    rows.sort(key=lambda r: -(r["gain"] or 0))
    worth = [r for r in rows if (r["gain"] or 0) >= STAR_MIN_GAIN]
    standard = [r for r in worth if (r["pick_rate"] or 0) >= STAR_COMMON_PICK]
    todo = [r for r in standard if not r["met"]]
    luxury = [r for r in worth if not r["met"] and (r["pick_rate"] or 0) < STAR_COMMON_PICK]
    advice = []
    for r in todo[:2]:
        tail = "日志里张数可能已够，看看备战席" if r["maybe"] else "还差 " + _copies_text(r["missing"])
        advice.append(f"继续 D：{r['name']} {r['star']}★ 均名 {r['avg_place']:.2f}（没有时 {r['avg_place_without']:.2f}，"
                      f"{(r['pick_rate'] or 0):.0%} 的该阵容棋盘做到），{tail}")
    if not todo:
        done = [f"{r['name']}{r['star']}★" for r in standard if r["met"]]
        advice.append("可以停 D：" + ("、".join(done[:3]) + " 已到" if done else "这套阵容没有多数棋盘都做到的星级目标"))
    for r in luxury[:2]:
        tail = "日志里张数可能已够，看看备战席" if r["maybe"] else "还差 " + _copies_text(r["missing"])
        advice.append(f"可选：{r['name']} {r['star']}★ 均名 {r['avg_place']:.2f}（没有时 {r['avg_place_without']:.2f}），"
                      f"只有 {(r['pick_rate'] or 0):.0%} 的棋盘做到，{tail}；看金币和血量决定")
    return dict(base, available=True, rows=rows, advice=advice, stop=not todo)


def star_twin(comp: dict[str, Any], cands: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """For a comp without Blitz star conditions (a MetaTFT comp), the Blitz comp with conditions around the same
    main carry (``main_carry``) sharing the most units with it, else None. Matched by the carry, not by the name:
    大触打击乐 · 德莱文 (MetaTFT) and 大触打击乐 · 花式射手 · 德莱文 (Blitz) are one carry's comps."""
    carry = main_carry(comp)
    if not carry or comp.get("conditions"):
        return None
    mine = {u["id"] for u in comp.get("units") or []}
    pool = [c for c in cands if c.get("source") == "blitz" and c.get("conditions") and main_carry(c) == carry]
    return max(pool, key=lambda c: (len(mine & {u["id"] for u in c.get("units") or []}), -(c.get("avg_place") or 9.0)), default=None)


def stars_for(comp: dict[str, Any], cands: Sequence[dict[str, Any]], held: Holdings, setdata: "SetData | Lookup") -> dict[str, Any] | None:
    """``star_advice`` for a comp with Blitz star conditions; for one without, the conditions of its ``star_twin``
    under its own key (``twin``: the Blitz comp's name); None when neither has any."""
    if comp.get("conditions"):
        return star_advice(comp, held, setdata)
    twin = star_twin(comp, cands)
    if twin is None:
        return None
    out = star_advice(dict(comp, conditions=twin["conditions"]), held, setdata)
    out["twin"] = {"key": twin["key"], "name": twin["name"]}
    out["note"] = f"这套没有 Blitz 星级数据：用主C 相同的「{twin['name']}」的星级条件；" + str(out.get("note") or "")
    return out


# ------------------------------------------------------------------ transitions


def transition(
    comp: dict[str, Any],
    board: Sequence[dict[str, Any]] | None,
    held: Holdings,
    setdata: "SetData | Lookup",
    others: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Going from my board to ``comp``: ``{key, name, add, keep, sell, items, summary}``.

    ``add``: comp units not on the board ({id, name, cost, core, star, maybe_bench, copies}), core
    first, cheap first; ``sell``: board units the comp does not use ({id, name, star, items,
    used_by: names of ``others`` that do}); ``items``: each item on my board with ``fits`` and
    ``to`` (the comp's units that carry it)."""
    lk = _lk(setdata)
    comp = as_candidate(comp, lk)
    comp_ids = [u["id"] for u in comp["units"]]
    on_board = _board_ids(board)
    add = []
    for u in comp["units"]:
        if u["id"] in on_board:
            continue
        add.append({"id": u["id"], "name": lk.unit_name(u["id"]), "cost": lk.cost(u["id"]), "core": u["core"],
                    "star": u["star"], "maybe_bench": held.maybe(u["id"]),
                    "copies": [held.low(u["id"]), held.high(u["id"])]})
    add.sort(key=lambda a: (not a["core"], a["cost"], a["name"]))
    keep = [{"id": u, "name": lk.unit_name(u), "star": held.board_star.get(u)} for u in on_board if u in comp_ids]
    sell = []
    for u in on_board:
        if u in comp_ids:
            continue
        items = [lk.item_name(i) for b in board or [] if b.get("id") == u for i in b.get("items") or []]
        used_by = [as_candidate(o, lk)["name"] for o in others if u in {x["id"] for x in as_candidate(o, lk)["units"]}]
        sell.append({"id": u, "name": lk.unit_name(u), "star": held.board_star.get(u), "items": items, "used_by": used_by})
    fit = item_fit(comp, board or [], lk)
    items = []
    holders = comp.get("holders") or {}
    for e in fit["fits"] + fit["misfits"]:
        to = holders.get(lk.base_item(e["item"]), []) if lk.item_kind(e["item"]) not in ("emblem", "component") else []
        items.append({"item": e["item"], "name": e["name"], "on": e["on_name"], "fits": e["fits"],
                      "stays": e["on"] in to, "to": [lk.unit_name(h) for h in to[:3]]})
    n_fit = sum(1 for i in items if i["fits"])
    summary = f"补 {len(add)} 个（核心 {sum(1 for a in add if a['core'])}）· 卖 {len(sell)} 个"
    if items:
        summary += f" · 装备 {n_fit}/{len(items)} 能用"
    return {"key": comp["key"], "name": comp["name"], "add": add, "keep": keep, "sell": sell, "items": items,
            "summary": summary, "note": "只看得到场上的棋子和身上的装备；备战席和装备栏里的散件看不到"}


# ------------------------------------------------------------------ traits


def _trait_members(pieces: Iterable[dict[str, Any]], lk: Lookup) -> dict[str, set[str]]:
    """Trait id -> unit ids carrying it (each champion counted once; emblems add their trait to the holder)."""
    members: dict[str, set[str]] = {}
    for u in pieces:
        uid = u.get("id") if isinstance(u, dict) else None
        if not uid:
            continue
        for t in lk.unit_traits(uid):
            members.setdefault(t, set()).add(uid)
        for iid in u.get("items") or []:
            t = lk.emblems.get(iid)
            if t:
                members.setdefault(t, set()).add(uid)
    return members


def _tier(count: int, bps: list[int]) -> int:
    return sum(1 for b in bps if count >= b)


def trait_progress(
    units: Sequence[dict[str, Any]] | None, setdata: "SetData | Lookup", shop: Sequence[str | None] | None = None
) -> dict[str, Any]:
    """My board's traits against their breakpoints, and which shop units would raise one a tier.

    ``{traits: [{id, name, count, tier, breakpoints, active, next, need, units}], shop: [{slot, id, name,
    on_board, raises: [{id, name, from, to}]}], note}``. Each champion counts once per trait (a second
    copy adds nothing); an emblem adds its trait to its holder. Single-unit (unique) traits are not
    marked on shop units: they come with the unit itself."""
    lk = _lk(setdata)
    members = _trait_members(units or [], lk)
    rows = []
    for tid, us in members.items():
        t = lk.traits.get(tid)
        bps = list(t.breakpoints) if t else []
        count = len(us)
        nxt = next((b for b in bps if b > count), None)
        rows.append({"id": tid, "name": lk.trait_name(tid), "count": count, "tier": _tier(count, bps),
                     "breakpoints": bps, "active": bool(bps) and count >= bps[0], "next": nxt,
                     "need": (nxt - count) if nxt else None, "units": sorted(lk.unit_name(u) for u in us)})
    rows.sort(key=lambda r: (not r["active"], -r["tier"], -r["count"], r["name"]))
    on_board = set(_board_ids(units))
    marks = []
    for slot, sid in enumerate(shop or []):
        if not sid:
            continue
        raises = []
        if sid not in on_board:
            for tid in lk.unit_traits(sid):
                t = lk.traits.get(tid)
                if not t or not t.breakpoints or t.breakpoints == [1]:
                    continue
                n = len(members.get(tid, ()))
                if _tier(n + 1, t.breakpoints) > _tier(n, t.breakpoints):
                    raises.append({"id": tid, "name": lk.trait_name(tid), "from": n, "to": n + 1})
        marks.append({"slot": slot, "id": sid, "name": lk.unit_name(sid), "on_board": sid in on_board, "raises": raises})
    return {"traits": rows, "shop": marks, "source": "eog+setdata",
            "note": "按结算文件里的场上棋子算；只算纹章，其他给羁绊的道具没有数据。商店卡要上场才加羁绊"}


# ------------------------------------------------------------------ fielding


def _piece_power(p: dict[str, Any], lk: Lookup) -> float:
    power = lk.cost(p["id"]) * STAR_POWER.get(int(p.get("star") or 1), 1.0)
    return power if p["certain"] else power * LEDGER_ONLY_WEIGHT


def _field_value(sel: Sequence[dict[str, Any]], comp_ids: set[str], lk: Lookup) -> float:
    members = _trait_members(sel, lk)
    tiers = 0
    for tid, us in members.items():
        t = lk.traits.get(tid)
        tiers += _tier(len(us), list(t.breakpoints) if t else [])
    ids = {p["id"] for p in sel}
    return sum(_piece_power(p, lk) for p in sel) + TRAIT_TIER_POINTS * tiers + ALIGN_POINTS * len(ids & comp_ids)


def fielding(
    board: Sequence[dict[str, Any]] | None,
    held: Holdings,
    level: int | None,
    comp: dict[str, Any] | None,
    setdata: "SetData | Lookup",
    held_back: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Which known units to field at ``level`` (greedy, then single swaps), favouring active trait tiers
    and the top comp. Known units: the board (certain) and the units maybe on the bench (``Holdings.off_board``:
    bought since the round before began, or fielded in it; maybe sold: weighed down). The bench itself is invisible.
    ``held_back``: {unit: stage} units that cannot be fielded before that stage (``gift_held_back``: the encounter's
    gift, Ray 2026-11-30): left out, and the note says so.

    ``{slots, level, level_source, field: [{id, name, star, from, reason}], bench: [...], up, down,
    traits: [{name, count, tier}], note}``."""
    lk = _lk(setdata)
    comp_c = as_candidate(comp, lk) if comp else None
    comp_ids = {u["id"] for u in comp_c["units"]} if comp_c else set()
    sold = Counter(getattr(held, "sold", None) or ())  # pieces of the board the HUD's gold showed sold since the write
    pieces = []
    for k, u in enumerate(board or []):
        if not (isinstance(u, dict) and u.get("id")):
            continue
        piece = (u["id"], int(u.get("star") or 1))
        if sold[piece] > 0:
            sold[piece] -= 1
            continue
        pieces.append({"id": u["id"], "star": piece[1], "items": list(u.get("items") or []), "certain": True, "i": k})
    on_board = {p["id"] for p in pieces}
    back = dict(held_back or {})
    unsure = getattr(held, "unsure", None) or frozenset()
    for k, uid in enumerate(held.off_board()):  # maybe on the bench: on my board the round before, or bought (and not sold) since
        if uid not in on_board and uid in lk.champs and uid not in back:
            pieces.append({"id": uid, "star": 1, "items": [], "certain": False, "unsure": uid in unsure, "i": len(board or []) + k})
    if level:
        slots, level_source = int(level), "hud"
    else:
        slots, level_source = len(board or []), "board"
    sel: list[dict[str, Any]] = []
    rest = list(pieces)
    while rest and len(sel) < slots:
        base = _field_value(sel, comp_ids, lk)
        gains = [(_field_value(sel + [p], comp_ids, lk) - base, -p["i"], p) for p in rest]
        _, _, pick = max(gains, key=lambda g: (g[0], g[1]))
        sel.append(pick)
        rest.remove(pick)
    for _ in range(SWAP_PASSES):
        improved = False
        for s in list(sel):
            cur = _field_value(sel, comp_ids, lk)
            best = None
            for p in rest:
                trial = [x for x in sel if x is not s] + [p]
                v = _field_value(trial, comp_ids, lk)
                if v > cur + 1e-9 and (best is None or v > best[0]):
                    best = (v, p)
            if best:
                sel = [x for x in sel if x is not s] + [best[1]]
                rest = [x for x in rest if x is not best[1]] + [s]
                improved = True
        if not improved:
            break

    def view(p: dict[str, Any]) -> dict[str, Any]:
        reasons = []
        if p["id"] in comp_ids:
            reasons.append("目标阵容")
        if not p["certain"]:
            reasons.append("日志买过、不在场上：可能在备战席，也可能已卖掉")
        if p.get("unsure"):
            reasons.append(NOTE_UNSURE)
        return {"id": p["id"], "name": lk.unit_name(p["id"]), "star": p["star"] if p["certain"] else None,
                "from": "board" if p["certain"] else "ledger", "reason": "；".join(reasons), "unsure": bool(p.get("unsure"))}

    sel.sort(key=lambda p: p["i"])
    members = _trait_members(sel, lk)
    active = []
    for tid, us in members.items():
        t = lk.traits.get(tid)
        tier = _tier(len(us), list(t.breakpoints) if t else [])
        if tier and t and t.breakpoints != [1]:
            active.append({"id": tid, "name": lk.trait_name(tid), "count": len(us), "tier": tier})
    active.sort(key=lambda a: (-a["tier"], -a["count"], a["name"]))
    return {
        "slots": slots,
        "level": level,
        "level_source": level_source,
        "field": [view(p) for p in sel],
        "bench": [view(p) for p in sorted(rest, key=lambda p: p["i"]) if p["certain"]],
        "up": [view(p) for p in sel if not p["certain"]],
        "down": [view(p) for p in rest if p["certain"]],
        "traits": active,
        "source": "eog+ledger" + ("+hud" if level_source == "hud" else ""),
        "note": NOTE_BENCH + ("" if level_source == "hud" else "；没读到等级，按场上棋子数算格子")
        + "".join(f"；城邦送的 {lk.unit_name(u)} {st} 前不能上场，没算进来" for u, st in back.items()),
        "held_back": [{"id": u, "name": lk.unit_name(u), "until": st} for u, st in back.items()],
    }


# ------------------------------------------------------------------ panel


def _unit_rows(comp: dict[str, Any], held: Holdings, lk: Lookup) -> list[dict[str, Any]]:
    rows = [{"id": u["id"], "name": lk.unit_name(u["id"]), "cost": lk.cost(u["id"]), "core": u["core"],
             "target_star": u["star"], "min": held.low(u["id"]), "max": held.high(u["id"]),
             "board_star": held.board_star.get(u["id"])} for u in comp["units"]]
    rows.sort(key=lambda r: (not r["core"], r["cost"], r["name"]))
    return rows


def _target_comp(target: Any, cands: list[dict[str, Any]], lk: Lookup) -> dict[str, Any] | None:
    """The candidate of a pinned target (by key); a target no candidate carries (an Academy comp) as a
    candidate of its units. None when there is no target."""
    if not target:
        return None
    key = str(target.get("key") if isinstance(target, dict) else target)
    c = next((c for c in cands if c["key"] == key), None)
    if c is None and isinstance(target, dict) and target.get("units"):
        c = _from_metatft({"id": target.get("id"), "units": list(target["units"])}, lk)
        c.update(key=key, family=key, name=target.get("name") or key, source=target.get("comp_source") or "plan")
    return c


def target_candidate(target: Any, cands: list[dict[str, Any]], setdata: "SetData | Lookup") -> dict[str, Any] | None:
    """The target comp (a candidate key, or the panel's target dict) as a candidate, for
    ``items.craft_advice`` / ``items_state(target_comp=...)``: the candidate with that key, else (an
    Academy comp) a candidate of its units; None without a target."""
    return _target_comp(target, cands, _lk(setdata))


def comps_state(
    match: dict[str, Any] | None,
    hud: Any,
    setdata: SetData | None,
    bundle: dict[str, Any] | None,
    blitz: dict[str, Any] | None,
    holdings: Holdings | None = None,
    top: int = 3,
    target: Any = None,
    scored: Sequence[dict[str, Any]] | None = None,
    hand: dict[str, Any] | None = None,
    comp_guides: dict[str, dict[str, Any]] | None = None,
    cands: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """The panel's ``comps`` block (None without set data). See the module docstring for the score.

    ``match`` is ``state["match"]`` (None between games), ``hud`` a ``HudState`` (or its dict),
    ``holdings`` the player's ``Holdings`` (derived from ``match`` when None). ``target``: the pinned
    target comp (a candidate key, or the panel's target dict): fielding aims at it and it leads the
    stars and transitions (added when outside the top); None = the first ranked comp. ``ranked`` is
    the score order either way. ``scored``: ``score_all``'s list for the same inputs (the panel
    scores once, with the same ``hand``), else scored here. ``hand``: ``hand_context``; adds the
    ``hand`` block (what it holds) and ``emblem_comps`` (the comps each emblem trait in hand suits).
    ``gear_held`` (in a game): what my items are (``gear_held``). ``cands``: the
    ``candidates`` of these bundles when the caller has them (``Panel.candidates``; not changed), else built here."""
    if setdata is None:
        return None
    lk = Lookup(setdata)
    missing = []
    if not (bundle or {}).get("comps"):
        missing.append("没有 MetaTFT 阵容数据")
    if not (blitz or {}).get("comps"):
        missing.append("没有 Blitz 阵容数据：没有星级条件和核心标记")
    if match is None:
        missing.append("不在对局中：没有棋盘，按阵容强度列出")
    elif not match.get("me"):
        missing.append("结算文件里还没有你的棋盘（本局还没写入过）")
    if not match or not match.get("players"):
        missing.append("没有对手棋盘：不算被争")
    level = _hud_get(hud, "level")
    if level is None:
        missing.append("没读到等级")
    shop = _hud_get(hud, "shop")
    cands = list(cands) if cands is not None else candidates(bundle, blitz, lk, comp_guides)
    held = holdings if holdings is not None else holdings_from_match(match)
    board = list(((match or {}).get("me") or {}).get("board") or [])
    opps = opponents(match)
    if scored is None:
        scored = score_all(cands, held, board, opps, lk, hand=hand)
    ranked = rank_comps(cands, held, board, opps, lk, top=top, scored=scored)
    top_comps = [r["comp"] for r in ranked]
    contest = contested(match, top_comps, lk, pool=cands) if opps else {}
    aim = _target_comp(target, cands, lk)
    lead = ([aim] + [c for c in top_comps if c["key"] != aim["key"]]) if aim is not None else top_comps
    out_ranked = []
    for r in ranked:
        c = r["comp"]
        out_ranked.append({
            "key": c["key"], "id": c["id"], "source": c["source"], "blitz_id": c["blitz_id"], "metatft_id": c["metatft_id"],
            "name": c["name"], "score": r["score"], "why": r["why"], "breakdown": r["breakdown"],
            "avg_place": c["avg_place"], "games": c["games"], "place_source": c["place_source"],
            "metatft_avg_place": c["metatft_avg_place"], "metatft_games": c["metatft_games"],
            "levelling": c["levelling"], "tags": c["tags"], "share": r["share"],
            "units": _unit_rows(c, held, lk), "variants": r["variants"],
            "contested": contest.get(c["key"], []),
        })
    return {
        "available": bool(cands),
        "in_game": match is not None,
        "as_of": as_of(match),
        "sources": {
            "metatft": {"fetched_at": bundle.get("fetched_at"), "source": bundle.get("source"),
                        "comps": len(bundle.get("comps") or [])} if bundle else None,
            "blitz": {"fetched_at": blitz.get("fetched_at"), "query": blitz.get("query"), "note": blitz.get("note", ""),
                      "comps": len(blitz.get("comps") or [])} if blitz else None,
        },
        "missing": missing,
        "owned_source": held.source,
        "owned_note": held.note,
        "ranked": out_ranked,
        "board_comp": classify_board(board, cands, lk),
        "stars": [s for s in (stars_for(c, cands, held, lk) for c in lead) if s is not None],
        "transitions": [transition(c, board, held, lk, others=[o for o in lead if o is not c]) for c in lead],
        "fielding": fielding(board, held, level, lead[0] if lead else None, lk, gift_held_back(hand)) if (board or held.ids()) else None,
        "traits": trait_progress(board, lk, shop),
        "hand": hand_view(hand) if hand is not None else None,
        "emblem_comps": emblem_comps(hand, cands, lk, scored=scored) if hand is not None else None,
        "gear_held": gear_held(board, hand, lk) if match is not None else None,
        "notes": [NOTE_BOARDS],
    }


def hand_view(hand: dict[str, Any]) -> dict[str, Any]:
    """The hand for display (``hand_context`` without its copy of the board)."""
    return {k: v for k, v in hand.items() if k != "board"}

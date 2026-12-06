"""Match the player's game to comps from aggregated statistics.

What the player owns comes from two sources that are kept side by side
(``Holdings``), never collapsed into one number:

* the player's board in the latest end-of-game write (``board_counts``): an
  n-star unit there holds at least 3^(n-1) copies and is certainly owned. It is
  the LOWER bound: the bench is invisible;
* the client log's ledger (``ledger_counts``, ``clientlog.GameLog.ledger``):
  every purchase and star-up is logged with the unit's id; copies = max(bought,
  3 x 2-star-ups, 9 x 3-star-ups), cumulative copies ever acquired. Sales are
  not logged, so it is the UPPER bound for what was bought; units from
  carousels or augments appear only once they star up or reach the board, so
  the upper bound shown is the ledger raised to the board count.

Only when TFT.log cannot be read does the shop inference below stand in for
the ledger: within one round, a shop slot that empties while gold drops by
exactly that champion's cost (or cost + 4 when experience was bought in the
same instant) is a purchase. Units from carousels, augments or loot are not
seen, and sales are not tracked; the panel says so.

Comps come from the MetaTFT bundle (``extstats.load_bundle``) and, when given,
the Blitz bundle (``blitz.load_blitz``); ``recommend_state`` ranks them with
``comps.rank_comps`` (coverage, stars, items, contested players, strength).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from .models import SetData
from .perceive import HudState

XP_COST = 4
REROLL_COST = 2
NOTE_LOG = (
    "份数是一个范围：下限 = 最近一次结算文件里你场上的份数（备战席看不到）；"
    "上限 = 客户端日志累计获得的份数（买入 + 升星，没有卖出记录，卖掉的也算在内）。"
    "选秀、海克斯给的棋子要上场或升星后才看得到"
)
NOTE_SHOP = (
    "读不到客户端日志，上限改用商店推断的买入（选秀、海克斯给的棋子记不到，卖掉的不扣）；"
    "下限仍是结算文件里你场上的份数"
)


class PurchaseTracker:
    """Champions bought this game, inferred from the shop and gold only.

    A purchase is credited only when the slot reads empty by OCR *and* its pixels
    look like an empty slot (a tooltip over the shop is not blank), the gold drop
    accounts for it exactly (optionally + 4 for experience), and the champion's
    name is not shared with another champion. When a reroll happened between two
    frames, a purchase is credited only if exactly one champion of the old shop
    explains the drop (cost + 2 per reroll) and every slot of both shops is
    known (the new shop full, the old one named or truly empty).
    """

    def __init__(self, costs: dict[str, int]) -> None:
        self.costs = costs
        self.owned: Counter[str] = Counter()
        self.prev: HudState | None = None
        self.last_stage: str | None = None

    def reset(self) -> None:
        self.owned = Counter()
        self.prev = None
        self.last_stage = None

    def update(self, hud: HudState) -> list[str]:
        """Feed one frame's HUD; returns the champions credited since the previous frame."""
        if hud.stage:
            if hud.stage.startswith("1-") and self.last_stage and not self.last_stage.startswith("1-"):
                self.reset()  # a new game started
            self.last_stage = hud.stage
        if hud.gold is None or not hud.stage or (not any(hud.shop) and not (self.prev and any(self.prev.shop))):
            return []
        prev, self.prev = self.prev, hud
        if prev is None or prev.gold is None or prev.stage != hud.stage:
            return []  # nothing to compare, or a new round (free shop refresh, income)
        drop = prev.gold - hud.gold
        if drop <= 0:
            return []
        changed = sum(1 for a, b in zip(prev.shop, hud.shop) if a and b and a != b)
        if changed >= 2:
            return self._after_reroll(prev, hud, drop)
        ambiguous = list(getattr(prev, "shop_ambiguous", None) or [False] * len(prev.shop))
        blank = list(getattr(hud, "shop_blank", None) or [False] * len(hud.shop))
        vanished = [
            a for k, (a, b) in enumerate(zip(prev.shop, hud.shop))
            if a and b is None and k < len(blank) and blank[k] and not (k < len(ambiguous) and ambiguous[k])
        ]
        if not vanished:
            return []
        cost = sum(self.costs.get(u, 0) for u in vanished)
        if cost <= 0 or drop not in (cost, cost + XP_COST):
            return []  # a sale, experience only, or something else: do not guess
        self.owned.update(vanished)
        return vanished

    def _after_reroll(self, prev: HudState, hud: HudState, drop: int) -> list[str]:
        """A purchase hidden in a reroll, credited only when nothing else explains the gold drop.

        Rerolls (2 each) and experience (4) alone explain any even drop, so a
        2- or 4-cost unit is never credited here: two rerolls with nothing
        bought (-4) look exactly like one reroll plus a 2-cost. An odd drop
        needs an odd-cost unit, and exactly one unit of the old shop must fit.

        Every unit that could have been bought must be known for "exactly one
        fits" to mean anything. A reroll fills all five slots, so a slot of the
        new shop that reads empty (or cannot be read) may be a unit bought
        after the reroll, which was never in the old shop: reroll, buy a
        1-cost from the new shop (-3) would otherwise credit the old shop's
        only 1-cost. Likewise an old slot that is unread or ambiguous may be
        the one that was bought."""
        if drop % 2 == 0:
            return []  # rerolls (and maybe experience) alone can explain it: do not guess a purchase
        if any(u is None for u in hud.shop):
            return []  # possibly bought from the new shop: that unit was never seen
        ambiguous = list(getattr(prev, "shop_ambiguous", None) or [False] * len(prev.shop))
        blank = list(getattr(prev, "shop_blank", None) or [False] * len(prev.shop))
        for k, u in enumerate(prev.shop):
            if (u is None and not (k < len(blank) and blank[k])) or (u and k < len(ambiguous) and ambiguous[k]):
                return []  # an old slot we cannot name (or price) may be the purchase
        candidates = [u for u in prev.shop if u]
        spends = {REROLL_COST * r + xp for r in (1, 2, 3) for xp in (0, XP_COST)}
        fits = {u for u in candidates for spent in spends if self.costs.get(u) == drop - spent}
        if len(fits) != 1:
            return []
        unit = fits.pop()
        self.owned.update([unit])
        return [unit]


@dataclass
class Holdings:
    """Units the player owns this game, as a range of copies per set-data unit id.

    ``board_counts`` is the lower bound (copies on the board in the newest
    end-of-game write; the bench is invisible), ``ledger_counts`` the copies
    acquired so far by the ledger (``source == "clientlog"``) or by the shop
    inference (``source == "shop"``); with no sale events it bounds from above
    what was bought. ``high()`` is that ledger count raised to the board count
    (a carousel unit is on the board but was never bought), so low <= high.

    ``near``: the units that may be on the bench, when the caller bounds them (``Panel``: on my board the round
    before, or acquired since its start - a purchase only once the HUD's gold confirmed it, and not what the gold
    shows sold since, ``handgold``); ``maybe`` / ``in_hand`` are what the scores count as held. None: not
    bounded, every unit acquired this game may be (callers that do not go through the panel)."""

    board_counts: dict[str, int] = field(default_factory=dict)  # unit id -> copies on the board (lower bound)
    ledger_counts: dict[str, int] = field(default_factory=dict)  # unit id -> copies acquired (ledger / shop inference)
    board_star: dict[str, int] = field(default_factory=dict)  # unit id -> highest star on the board
    source: str = "none"  # where ledger_counts came from: "clientlog" | "shop" | "none"
    note: str = ""
    near: frozenset[str] | None = None  # units that may be on the bench (see the class docstring); None: unbounded
    # maybe sold: a rise of the gold that was the sell value of more than one unit in hand, or that a pickup
    # of dropped gold could have made (``handgold.attribute``); off the board they stay ``maybe``, marked
    unsure: frozenset[str] = frozenset()
    sold: tuple[tuple[str, int], ...] = ()  # pieces (unit id, star) of my board in the newest write sold since (the gold)

    def low(self, uid: str) -> int:
        """Copies certainly held: what the board shows."""
        return int(self.board_counts.get(uid, 0))

    def high(self, uid: str) -> int:
        """Copies possibly held: everything acquired, at least what the board shows."""
        return max(int(self.ledger_counts.get(uid, 0)), self.low(uid))

    def ids(self) -> list[str]:
        """Every unit seen this game (on the board or in the ledger), sorted by id."""
        return sorted(u for u in set(self.board_counts) | set(self.ledger_counts) if self.high(u) > 0)

    def on_board(self, uid: str) -> bool:
        return self.low(uid) > 0

    def maybe(self, uid: str) -> bool:
        """Possibly held off the board (on the bench, or sold: no sale is logged): not on the board, and in ``near``
        (acquired or not: a carousel unit leaves no purchase), or acquired this game while ``near`` is None."""
        if self.on_board(uid):
            return False
        return self.high(uid) > 0 if self.near is None else uid in self.near

    def in_hand(self, uid: str) -> bool:
        """On the board, or ``maybe`` off it: what the scores count as held."""
        return self.on_board(uid) or self.maybe(uid)

    def off_board(self) -> list[str]:
        """The ``maybe`` units, sorted by id."""
        return sorted(u for u in set(self.board_counts) | set(self.ledger_counts) | set(self.near or ()) if self.maybe(u))

    @property
    def counts(self) -> dict[str, int]:
        """UPPER bound per unit (``high``), for callers that want one number; prefer ``low``/``high``."""
        return {u: self.high(u) for u in self.ids()}


def board_copies(units: Iterable[dict[str, Any]] | None) -> tuple[dict[str, int], dict[str, int]]:
    """Copies held on the board ({unit: sum of 3^(star-1)}) and the highest star per unit."""
    copies: dict[str, int] = {}
    stars: dict[str, int] = {}
    for u in units or []:
        uid, star = u.get("id"), u.get("star")
        if not uid or not isinstance(star, int) or star < 1:
            continue
        copies[uid] = copies.get(uid, 0) + 3 ** (star - 1)
        stars[uid] = max(stars.get(uid, 0), star)
    return copies, stars


def holdings(
    ledger: dict[str, Any] | None,
    board: Iterable[dict[str, Any]] | None,
    tracker: PurchaseTracker | None = None,
    log_available: bool = True,
) -> Holdings:
    """The player's board (lower bound) next to the log ledger (upper bound); the shop inference
    stands in for the ledger only when the log is unreadable.

    ``ledger`` is ``GameLog.ledger()`` (its ``units[id]["copies"]``), ``board`` the
    player's units from the latest end-of-game snapshot ([{id, star, items}])."""
    if log_available:
        acquired = {u: int(c.get("copies") or 0) for u, c in ((ledger or {}).get("units") or {}).items()}
        source, note = "clientlog", NOTE_LOG
    elif tracker is not None:
        acquired, source, note = dict(tracker.owned), "shop", NOTE_SHOP
    else:
        acquired, source, note = {}, "none", ""
    on_board, stars = board_copies(board)
    return Holdings(
        board_counts={u: n for u, n in on_board.items() if n > 0},
        ledger_counts={u: n for u, n in acquired.items() if n > 0},
        board_star=stars,
        source=source,
        note=note,
    )


def comp_unit_ids(comp: dict[str, Any]) -> list[str]:
    """Core units plus flex units that only appear in the comp's builds."""
    units = list(comp.get("units") or [])
    for b in comp.get("builds") or []:
        u = b.get("unit")
        if u and u not in units:
            units.append(u)
    return units


def match_comps(
    owned: Counter[str] | dict[str, int], comps: Sequence[dict[str, Any]], costs: dict[str, int] | None = None, top: int = 3
) -> list[tuple[dict[str, Any], float]]:
    """Comps ranked by how many of their units the player owns, then by average placement.

    The v1 ranking, kept for callers that only have unit counts; ``recommend_state`` now
    ranks with ``comps.rank_comps`` (cost/core-weighted coverage padded to a full board,
    stars, items, contested players, strength).

    Counting units (not cost-weighted shares) keeps a single expensive unit or a
    short unit list from outranking comps the player is clearly building, and the
    placement tie-break keeps strong comps ahead of weak ones at equal overlap.
    Returns (comp, owned share of its units).
    """
    scored = []
    for comp in comps:
        units = comp_unit_ids(comp)
        hits = sum(1 for u in units if owned.get(u, 0) > 0)
        scored.append((comp, hits, len(units)))
    scored.sort(key=lambda x: (-x[1], x[0].get("avg_place", 9)))
    return [(c, (n / m) if m else 0.0) for c, n, m in scored[:top]]


TIER_ORDER = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}


def comp_name(comp: dict[str, Any], setdata: SetData) -> str:
    champs, traits = setdata.champion_by_id(), setdata.trait_by_id()
    parts = []
    for key in comp.get("name_parts") or []:
        if key in champs:
            parts.append(champs[key].name())
        elif key in traits:
            parts.append(traits[key].name())
    if not parts:
        parts = [champs[u].name() for u in (comp.get("units") or [])[:2] if u in champs]
    return " · ".join(parts) or str(comp.get("id"))


def comp_view(
    comp: dict[str, Any],
    match: float,
    owned: dict[str, int],
    setdata: SetData,
    aug_tiers: dict[str, str] | None = None,
    min_build_games: int = 200,
    low: dict[str, int] | None = None,
    bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One MetaTFT comp for the panel. ``owned``: upper bound of copies per unit (shown as ×n);
    ``low``: lower bound (board copies), shown as ``owned_min`` when given. With ``bundle`` each
    carry also lists ``best_items``: the unit's top completed items by shrunk gain over its baseline
    (``items.unit_item_ranking``), with their sample sizes."""
    from .items import unit_item_ranking  # items does not import this module
    champs, items, augs = setdata.champion_by_id(), setdata.item_by_id(), setdata.augment_by_id()
    core = set(comp.get("units") or [])
    builds = [b for b in comp.get("builds") or [] if b.get("games", 0) >= min_build_games]
    # MetaTFT picks a few builds per comp; show them all, the biggest placement gain first.
    builds.sort(key=lambda b: (b.get("place_change") if isinstance(b.get("place_change"), (int, float)) else 0.0))
    carries = []
    for b in builds:
        pc = b.get("place_change")
        carry = {
            "unit": champs[b["unit"]].name() if b["unit"] in champs else b["unit"],
            "unit_id": b["unit"],
            "items": [items[i].name() if i in items else i for i in b["items"]],
            "avg_place": round(b["avg_place"], 2),
            "place_change": round(pc, 2) if isinstance(pc, (int, float)) else None,
            "games": b["games"],
        }
        if bundle is not None:
            carry["best_items"] = [{k: r[k] for k in ("item", "name", "games", "gain", "value")}
                                   for r in unit_item_ranking(b["unit"], bundle, setdata, top=3)]
        carries.append(carry)
    units = []
    for u in comp_unit_ids(comp):
        ch = champs.get(u)
        units.append({"id": u, "name": ch.name() if ch else u, "cost": ch.cost if ch else None,
                      "owned": owned.get(u, 0), "owned_min": (low or {}).get(u, 0), "flex": u not in core})
    units.sort(key=lambda x: (x["flex"], x["cost"] or 0, x["name"]))
    tiers = sorted((aug_tiers or {}).items(), key=lambda kv: (TIER_ORDER.get(kv[1], 9), kv[0]))
    return {
        "id": comp.get("id"),
        "name": comp_name(comp, setdata),
        "avg_place": round(float(comp.get("avg_place") or 0), 2),
        "games": int(comp.get("games") or 0),
        "match": round(match, 2),
        "owned_units": sum(1 for u in units if u["owned"]),
        "total_units": len(units),
        "levelling": comp.get("levelling") or "",
        "units": units,
        "carries": carries,
        "builds_note": "" if carries else f"出装样本不足（每套不到 {min_build_games} 局）",
        "augment_tiers": [{"id": a, "name": augs[a].name() if a in augs else a, "tier": tier} for a, tier in tiers],
    }


def _range_text(lo: int, hi: int) -> str:
    return str(hi) if lo == hi else f"{lo}–{hi}"


def recommend_state(
    owned_by: PurchaseTracker | Holdings,
    bundle: dict[str, Any] | None,
    setdata: SetData,
    top: int = 3,
    *,
    blitz: dict[str, Any] | None = None,
    match: dict[str, Any] | None = None,
    comp_guides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The panel's comp-matching block (``owned_by``: ``Holdings``, or a bare shop tracker).
    ``comp_guides``: MetaTFT's guides (``augments.load_comp_guides``): a comp's in-comp letters are
    shown only from a guide whose title names it (``augments.comp_letters``).

    Comps are ranked by ``comps.rank_comps`` (v2: coverage, stars, items, contested, strength).
    ``blitz`` adds the Blitz comps (preferred over the MetaTFT comp they link to); ``match``
    (``state["match"]``) adds my board's items and the opponents' boards. Without them the
    ranking uses what ``owned_by`` knows.

    ``owned[i]``: ``count`` is the UPPER bound (``max``, kept for the panel's ×n), ``min`` the
    lower bound (board copies), ``range`` their text ("3–7")."""
    from . import comps as comps_mod  # comps imports this module

    champs = setdata.champion_by_id()
    if isinstance(owned_by, Holdings):
        held = owned_by
    else:
        held = Holdings(ledger_counts={u: n for u, n in owned_by.owned.items() if n > 0}, source="shop", note=NOTE_SHOP)
    owned = {u: held.high(u) for u in held.ids()}
    low = {u: held.low(u) for u in held.ids()}
    out: dict[str, Any] = {
        "available": bool((bundle and bundle.get("comps")) or (blitz and blitz.get("comps"))),
        "source": (bundle or {}).get("source"),
        "fetched_at": (bundle or {}).get("fetched_at"),
        "blitz": {"fetched_at": blitz.get("fetched_at"), "query": blitz.get("query")} if blitz else None,
        "owned": [
            {
                "id": u,
                "name": champs[u].name() if u in champs else u,
                "count": n,
                "min": low[u],
                "max": n,
                "range": _range_text(low[u], n),
                "board_star": held.board_star.get(u),
            }
            for u, n in sorted(owned.items(), key=lambda kv: (-kv[1], -low[kv[0]], kv[0]))
        ],
        "owned_counts": "count/max = 上限（日志累计获得，至少为场上份数）；min = 下限（场上份数）",
        "owned_source": held.source,
        "owned_note": held.note,
        "comps": [],
        "basis": "owned" if owned else "overall",
    }
    if not out["available"]:
        return out
    lk = comps_mod.Lookup(setdata)
    cands = comps_mod.candidates(bundle, blitz, lk, comp_guides)
    me = (match or {}).get("me") or {}
    board = list(me.get("board") or [])
    if not board:  # no match content: the board is still known as ids and stars
        board = [{"id": u, "star": s, "items": []} for u, s in held.board_star.items()]
    ranked = comps_mod.rank_comps(cands, held, board, comps_mod.opponents(match), lk, top=top)
    meta = {str(c.get("id")): c for c in (bundle or {}).get("comps") or [] if isinstance(c, dict)}
    for r in ranked:
        cand = r["comp"]
        m = meta.get(str(cand.get("metatft_id"))) if cand.get("metatft_id") is not None else None
        tiers = cand.get("augment_tiers")  # comps.candidates: the letters of a guide about this comp
        if cand["source"] == "metatft" and m is not None:
            view = comp_view(m, r["share"], owned, setdata, tiers, low=low, bundle=bundle)
        else:
            view = _blitz_view(cand, m, r["share"], owned, low, setdata, tiers, bundle)
        view.update(key=cand["key"], comp_source=cand["source"], blitz_id=cand["blitz_id"],
                    score=r["score"], why=r["why"], breakdown=r["breakdown"],
                    variants=r["variants"])
        out["comps"].append(view)
    return out


def _blitz_view(
    cand: dict[str, Any],
    m: dict[str, Any] | None,
    share: float,
    owned: dict[str, int],
    low: dict[str, int],
    setdata: SetData,
    tiers: dict[str, str] | None,
    bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A Blitz candidate in ``comp_view``'s shape (carries and augment tiers from its MetaTFT comp)."""
    champs, items = setdata.champion_by_id(), setdata.item_by_id()
    base = comp_view(m, share, owned, setdata, tiers, low=low, bundle=bundle) if m is not None else {"carries": [], "augment_tiers": []}
    units = []
    for u in cand["units"]:
        ch = champs.get(u["id"])
        units.append({"id": u["id"], "name": ch.name() if ch else u["id"], "cost": ch.cost if ch else None,
                      "owned": owned.get(u["id"], 0), "owned_min": low.get(u["id"], 0), "flex": not u["core"],
                      "star": u["star"]})
    units.sort(key=lambda x: (x["flex"], x["cost"] or 0, x["name"]))
    recs = []
    for u in cand["units"]:
        if u["items"]:
            name = champs[u["id"]].name() if u["id"] in champs else u["id"]
            recs.append(name + " " + "/".join(items[i].name() if i in items else i for i in u["items"]))
    note = ("Blitz 推荐出装：" + "；".join(recs[:3])) if recs else ""
    if not base["carries"] and not note:
        note = "没有出装数据"
    return {
        "id": cand["metatft_id"] if cand["metatft_id"] is not None else cand["id"],
        "name": cand["name"],
        "avg_place": round(float(cand.get("avg_place") or 0), 2),
        "games": int(cand.get("games") or 0),
        "match": round(share, 2),
        "owned_units": sum(1 for u in units if u["owned"]),
        "total_units": len(units),
        "levelling": cand.get("levelling") or "",
        "units": units,
        "carries": base["carries"],
        "builds_note": note if not base["carries"] else (base.get("builds_note") or note),
        "augment_tiers": base["augment_tiers"],
    }


def augment_badges(augment_ids: Iterable[str], bundle: dict[str, Any] | None, comp_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """Tier letters per offered augment: overall, and inside each currently recommended comp.

    ``list_published`` tells the panel whether a missing letter means "not in the list"
    or "no list yet"."""
    if not bundle:
        return {}
    overall = bundle.get("augment_tiers") or {}
    per_comp = bundle.get("comp_augment_tiers") or {}
    out = {}
    for aid in augment_ids:
        if not aid:
            continue
        out[aid] = {
            "list_published": bool(overall),
            "overall": overall.get(aid),
            "in_comps": [{"comp": cid, "tier": per_comp.get(str(cid), {}).get(aid)} for cid in comp_ids],
        }
    return out

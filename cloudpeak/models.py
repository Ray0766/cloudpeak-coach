"""Shared data models.

Every module exchanges these types, so this file has no third-party imports
and no I/O. Locale keys are lower-case with an underscore ("zh_cn", "en_us",
"zh_tw") everywhere in the code base.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any, TypeVar

DEFAULT_LOCALE = "zh_cn"
FALLBACK_LOCALE = "en_us"

AUGMENT_TIERS = ("silver", "gold", "prismatic")
# Ratings a pre-game sheet may give an augment or a comp. "?" = not rated yet.
RATINGS = ("S", "A", "B", "C", "D", "?")


def pick_name(names: dict[str, str], locale: str = DEFAULT_LOCALE) -> str:
    """Best available localized string: requested locale, then English, then any."""
    if not names:
        return ""
    for key in (locale, FALLBACK_LOCALE):
        value = names.get(key)
        if value:
            return value
    for value in names.values():
        if value:
            return value
    return ""


# --------------------------------------------------------------------------
# Static set data (synced from public static-data sources, never from the game)
# --------------------------------------------------------------------------


@dataclass
class Augment:
    id: str  # canonical api name, e.g. "TFT19_Augment_Example"
    names: dict[str, str] = field(default_factory=dict)  # locale -> display name
    tier: str | None = None  # one of AUGMENT_TIERS, or None when unknown
    desc: dict[str, str] = field(default_factory=dict)  # locale -> plain-text description
    icon: str | None = None  # absolute URL, or None
    rounds: list[str] = field(default_factory=list)  # stages it can be offered at, e.g. ["3-2", "4-2"]
    associated_traits: list[str] = field(default_factory=list)  # trait ids it builds on (emblems, crowns ...)
    incompatible_traits: list[str] = field(default_factory=list)  # trait ids it is never offered with
    tags: list[str] = field(default_factory=list)  # the client's tags, e.g. "Augment.Category.Economic"
    manual_tags: list[str] = field(default_factory=list)  # MetaTFT's hand categories: econ / items / combat / trait / scaling / misc

    def name(self, locale: str = DEFAULT_LOCALE) -> str:
        return pick_name(self.names, locale) or self.id


@dataclass
class Champion:
    id: str
    names: dict[str, str] = field(default_factory=dict)
    cost: int | None = None
    traits: list[str] = field(default_factory=list)  # trait ids
    icon: str | None = None
    aliases: list[str] = field(default_factory=list)  # other ids for the same unit (client asset names)
    pool_count: int | None = None  # copies of each shop unit in the shared pool (per cost); None when unknown
    # False for units that never appear in the shop (unlockables, summons, alternate forms): kept so
    # boards and guides can name them, but the shop reader matches shop units only
    shop_unit: bool = True
    # the client's Team Planner code for the unit, lower-case hex ("3fd"); MetaTFT lookup units[].code
    planner_code: str | None = None
    # cost tier whose shop odds and pool the unit is drawn from (MetaTFT units[].poolCost): Set 19's
    # 7-cost units are drawn as 5-costs. None when unknown (older files): use ``shop_tier`` below
    pool_tier: int | None = None
    # True for units a player must unlock before they show up in that player's shop (Set 19: 32 units)
    unlockable: bool = False
    # how to unlock it, as the game says (MetaTFT lookup units[].unlock.manual_conditions, per locale), and the player
    # level the data gives with it (unlock.levelRequired); empty / None in files synced before 2026-11-29 (sync again)
    unlock_text: dict[str, str] = field(default_factory=dict)
    unlock_level: int | None = None
    # its ability, as the game words it (MetaTFT lookup units[].ability: name, desc with the numbers filled in, 1/2/3-star
    # values joined by "/"), per locale; its role (units[].role, e.g. "DA_Role_MagicCaster"). Empty / None in files
    # synced before 2026-11-30 (sync again)
    ability_name: dict[str, str] = field(default_factory=dict)
    ability_desc: dict[str, str] = field(default_factory=dict)
    role: str | None = None

    def name(self, locale: str = DEFAULT_LOCALE) -> str:
        return pick_name(self.names, locale) or self.id

    @property
    def shop_tier(self) -> int | None:
        """Shop tier (1..5) used for odds and the shared pool: ``pool_tier``, else the cost capped at 5."""
        if self.pool_tier:
            return self.pool_tier
        return min(self.cost, 5) if isinstance(self.cost, int) and self.cost > 0 else None


@dataclass
class Trait:
    id: str
    names: dict[str, str] = field(default_factory=dict)
    icon: str | None = None
    breakpoints: list[int] = field(default_factory=list)  # unit counts at which a tier activates, ascending
    units: list[str] = field(default_factory=list)  # champion ids that carry the trait
    # what it does, as the game words it: its description, then a line per tier ("(2) ..."), numbers filled in
    # (MetaTFT lookup traits[].desc / effects[].desc), per locale; empty in files synced before 2026-11-30 (sync again)
    desc: dict[str, str] = field(default_factory=dict)

    def name(self, locale: str = DEFAULT_LOCALE) -> str:
        return pick_name(self.names, locale) or self.id


@dataclass
class Item:
    id: str
    names: dict[str, str] = field(default_factory=dict)
    kind: str = "other"  # "component" | "completed" | "emblem" | "artifact" | "radiant" | "other"
    composition: list[str] = field(default_factory=list)  # component item ids
    icon: str | None = None
    tags: list[str] = field(default_factory=list)  # client tags, e.g. "Item.Equippable.Category.Attack", "Item.Burn"
    desc: dict[str, str] = field(default_factory=dict)  # locale -> plain-text description
    associated_traits: list[str] = field(default_factory=list)  # trait ids (an emblem's trait)

    def name(self, locale: str = DEFAULT_LOCALE) -> str:
        return pick_name(self.names, locale) or self.id


@dataclass
class Encounter:
    """A lobby-wide encounter announced at the start of a game (Set 19: "Encounter.Round.Early")."""

    id: str
    names: dict[str, str] = field(default_factory=dict)
    desc: dict[str, str] = field(default_factory=dict)  # locale -> plain-text description
    tags: list[str] = field(default_factory=list)
    icon: str | None = None

    def name(self, locale: str = DEFAULT_LOCALE) -> str:
        return pick_name(self.names, locale) or self.id


@dataclass
class ArmoryItem:
    """An item the armory can offer (consumables, duplicators, removers, set-specific boosts)."""

    id: str
    names: dict[str, str] = field(default_factory=dict)
    desc: dict[str, str] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    icon: str | None = None

    def name(self, locale: str = DEFAULT_LOCALE) -> str:
        return pick_name(self.names, locale) or self.id


_T = TypeVar("_T")


def _from(cls: type[_T], data: dict[str, Any]) -> _T:
    """Build a dataclass from a dict, ignoring keys it does not know (files written by a newer version)."""
    known = {f.name for f in fields(cls)}  # type: ignore[arg-type]
    return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class SetData:
    set_key: str  # "18", "19", ...
    set_name: str = ""
    patch: str = ""  # version string reported by the source
    channel: str = "latest"  # "latest" | "pbe"
    source: str = ""  # URL(s) the data came from
    fetched_at: str = ""  # ISO-8601 UTC
    augments: list[Augment] = field(default_factory=list)
    champions: list[Champion] = field(default_factory=list)
    traits: list[Trait] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    encounters: list[Encounter] = field(default_factory=list)
    armory_items: list[ArmoryItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SetData":
        return cls(
            set_key=str(data.get("set_key", "")),
            set_name=data.get("set_name", ""),
            patch=data.get("patch", ""),
            channel=data.get("channel", "latest"),
            source=data.get("source", ""),
            fetched_at=data.get("fetched_at", ""),
            augments=[_from(Augment, a) for a in data.get("augments", [])],
            champions=[_from(Champion, c) for c in data.get("champions", [])],
            traits=[_from(Trait, t) for t in data.get("traits", [])],
            items=[_from(Item, i) for i in data.get("items", [])],
            encounters=[_from(Encounter, e) for e in data.get("encounters", [])],
            armory_items=[_from(ArmoryItem, a) for a in data.get("armory_items", [])],
        )

    def augment_by_id(self) -> dict[str, Augment]:
        return {a.id: a for a in self.augments}

    def name_part(self, key: str) -> str | None:
        """A part of a comp's name (Blitz ``name_ids``, MetaTFT ``name_parts``): a unit's, a trait's or an augment's
        display name (Blitz names some comps after a hero augment, DA_Renekton19_HeroAugment); None when the set data has
        no name for it, so the name leaves it out instead of showing a raw id."""
        for by_id in (self.champion_by_id, self.trait_by_id, self.augment_by_id):
            x = by_id().get(key)
            if x is not None:
                n = x.name()
                return n if n and n != key else None
        return None

    def champion_by_id(self) -> dict[str, Champion]:
        return {c.id: c for c in self.champions}

    def shop_champions(self) -> list[Champion]:
        """Units that can show up in the shop (what the shop reader and pool counts use)."""
        return [c for c in self.champions if c.shop_unit]

    def trait_by_id(self) -> dict[str, Trait]:
        return {t.id: t for t in self.traits}

    def item_by_id(self) -> dict[str, Item]:
        return {i.id: i for i in self.items}


# --------------------------------------------------------------------------
# Pre-game sheets (imported tier lists, hand-edited by the player)
# --------------------------------------------------------------------------


@dataclass
class AugmentNote:
    rating: str = "?"  # one of RATINGS
    summary: str = ""  # one line
    tags: list[str] = field(default_factory=list)
    comps: list[str] = field(default_factory=list)  # comp ids this augment pairs with
    note: str = ""  # longer free text
    source: str = "draft"  # "draft" (generated pre-game) | "user" (hand-edited, never overwritten)
    stages: dict[str, str] = field(default_factory=dict)  # rating per offer stage, e.g. {"2-1": "A", "3-2": "S"}


@dataclass
class CompUnit:
    id: str  # champion id
    role: str = ""  # "carry" | "tank" | "support" | ""
    items: list[str] = field(default_factory=list)  # item ids
    star: int | None = None  # target star level if it matters


@dataclass
class Comp:
    id: str
    name: str = ""
    tier: str = "?"  # one of RATINGS
    style: str = ""  # e.g. "标准运营", "三星赌狗"
    units: list[CompUnit] = field(default_factory=list)  # final board
    early: list[str] = field(default_factory=list)  # champion ids for the early game
    traits: list[str] = field(default_factory=list)  # free-text trait summary, e.g. "6 斗士"
    augments: list[str] = field(default_factory=list)  # augment ids that suit it
    tempo: str = ""  # levelling / rolling plan, free text
    when: str = ""  # static "when to play" conditions, free text
    notes: str = ""
    difficulty: int | None = None  # 1 easy .. 3 hard
    source: str = "draft"


@dataclass
class Sheets:
    set_key: str
    meta: dict[str, Any] = field(default_factory=dict)  # patch, updated, sources, status ...
    augment_notes: dict[str, AugmentNote] = field(default_factory=dict)  # augment id -> note
    comps: list[Comp] = field(default_factory=list)

    def comp_by_id(self) -> dict[str, Comp]:
        return {c.id: c for c in self.comps}


# --------------------------------------------------------------------------
# Live perception (only what is needed to notice an augment offer)
# --------------------------------------------------------------------------


@dataclass
class OcrLine:
    text: str
    conf: float  # 0..1
    box: tuple[float, float, float, float]  # x0, y0, x1, y1 in frame pixels

    @property
    def cx(self) -> float:
        return (self.box[0] + self.box[2]) / 2.0

    @property
    def cy(self) -> float:
        return (self.box[1] + self.box[3]) / 2.0

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


@dataclass
class AugmentMatch:
    augment_id: str
    score: float  # 0..100 fuzzy-match score
    ocr_text: str
    box: tuple[float, float, float, float]
    alternatives: list[str] = field(default_factory=list)  # other ids that matched about as well


@dataclass
class Offer:
    """One augment-selection screen: the offered options, left to right."""

    options: list[AugmentMatch] = field(default_factory=list)
    tier: str | None = None  # the tier all its cards share (detect.settle_tier), None when not known
    tier_source: str | None = None  # "screen" (the glyphs' colours) | "names" (the set data's tiers of the names read)

    @property
    def key(self) -> tuple[str, ...]:
        return tuple(m.augment_id for m in self.options)

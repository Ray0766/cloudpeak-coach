"""In-game item advice from the end-of-game boards, MetaTFT item statistics and Blitz comp guides.

What it answers (``items_state`` is the panel block, the rest are pure helpers):

* next items per carry: for each of my carries (the target comp's carries, plus fielded units
  already holding several items) the next completed items, scored by the MetaTFT gain of the
  item on that unit (``stats.rank_item_gains``: average placement with the item minus the
  unit's own average, shrunk toward the unit's mean item gain for small samples) with a bonus when the target comp's
  Blitz guide lists it for that unit;
* who should hold a completed item: my fielded units ranked by the same gain (emblems by
  whether the trait reaches a new tier);
* opponents' items: AD / AP / tank counts, anti-heal and other key effects, and items my
  carries want that an opponent already holds (on the same carry = the same line);
* components -> completed items they make, ranked by value for my carries, with the best
  pairing; carousel priority; armory picks;
* Spatula / Frying Pan in hand -> which emblem to make for the target comp, for whom, the trait
  tier it reaches and the Blitz / MetaTFT data, and the best emblem if the target changes
  (``craft_advice``, from ``comps.hand_context``);
* the other components in hand (item bench and my units) -> which of the target's build items to
  make now and for whom (missing wound first, then the main carry), which component to keep for a build item whose
  other half is missing, and what the rest becomes so that none sits idle (``component_plan``).

Every number carries its source and sample size. ``value`` is always "placements better than
the unit's average" (positive = better); ``gain`` is the raw placement difference (negative =
better). Gains are end-of-game holding statistics: boards that finish an item are already
stronger, so the gain over the unit's baseline lessens that bias but does not remove it.

Item roles and effects come from the explicit table ``ITEM_CLASS``, with the client tags the
set data keeps since 2026-11-24 (``Item.tags``) as the fallback for items the table lacks. The table was built from the MetaTFT Set 19 PBE lookup
(https://data.metatft.com/lookups/TFTSet19_pbe_en_us.json, read 2026-11-24: tags
``Item.Equippable.Category.Attack/Magic/Tank`` and ``Item.Burn``, and the descriptions).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable, Sequence

from .models import SetData
from .stats import (
    GAIN_MIN_GAMES,
    GAIN_SHRINK_GAMES,
    ITEM_GROUP_NOTES,
    SPECIAL_ITEMS,
    item_group,
    rank_item_gains,
    shrink_gain,
    unit_prior_gain,
)

if TYPE_CHECKING:
    from .comps import Lookup

# A Blitz guide listing the item for this unit in the target comp counts as one tau (the spread
# of true item gains, 0.26 placements, see stats.GAIN_SHRINK_GAMES) of measured gain: enough to
# break near-ties toward the guide, not enough to override an item measured clearly better.
BIS_BONUS = 0.25
# A fielded unit holding this many completed items is treated as one of my carries even when
# no target comp names it: two finished items is a deliberate investment, one may be a dump.
CARRY_MIN_ITEMS = 2
ITEM_SLOTS = 3  # items a unit can hold
NEXT_TOP = 3  # next items shown per carry
HOLDERS_TOP = 3  # holders shown per item
COMPLETES_TOP = 2  # a carousel component "completes" one of a carry's best this-many next items
# Pairing search (combine plan) tries every pairing up to this many components (10 -> 945
# complete pairings, well under a millisecond each); beyond it a greedy pass is used.
MAX_PLAN_COMPONENTS = 10
# An opponent leans physical (magic) when its AD (AP) item count is at least this many times
# the other; otherwise mixed. A plain-language cut, not a fitted number.
LEAN_RATIO = 1.5

COMPONENTS = (
    "DA_Component_BFSword",
    "DA_Component_RecurveBow",
    "DA_Component_NeedlesslyLargeRod",
    "DA_Component_TearOfTheGoddess",
    "DA_Component_ChainVest",
    "DA_Component_NegatronCloak",
    "DA_Component_GiantsBelt",
    "DA_Component_SparringGloves",
    "DA_Component_Spatula",
    "DA_Component_FryingPan",
)

# id -> (roles, flags). roles: "ad" / "ap" / "tank" (an item with two categories counts for
# both); flags: antiheal (Wound), shred (magic resist), sunder (armor), cc_immune, sustain
# (heals / omnivamp), wound_immune. Completed and support items follow the lookup's category
# tags; artifacts have no category tag and are classed from their descriptions (my reading,
# 2026-11-24). Radiant items use their base item's entry.
ITEM_CLASS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "DA_AdaptiveHelm": (("ap", "tank"), ()),
    "DA_ArchangelsStaff": (("ap",), ()),
    "DA_Bloodthirster": (("ad",), ("sustain",)),
    "DA_BlueBuff": (("ap",), ()),
    "DA_BrambleVest": (("tank",), ()),
    "DA_Crownguard": (("tank",), ()),
    "DA_Deathblade": (("ad",), ()),
    "DA_DragonsClaw": (("tank",), ("sustain",)),
    "DA_EdgeOfNight": (("ad",), ()),
    "DA_Evenshroud": (("tank",), ("sunder",)),
    "DA_GargoyleStoneplate": (("tank",), ()),
    "DA_GiantSlayer": (("ad", "ap"), ()),
    "DA_GuinsoosRageblade": (("ad",), ()),
    "DA_HandOfJustice": (("ad", "ap"), ("sustain",)),
    "DA_HextechGunblade": (("ap",), ("sustain",)),
    "DA_InfinityEdge": (("ad",), ()),
    "DA_IonicSpark": (("tank",), ("shred",)),
    "DA_JeweledGauntlet": (("ap",), ()),
    "DA_KrakensFury": (("ad",), ()),
    "DA_LastWhisper": (("ad",), ("sunder",)),
    "DA_Morellonomicon": (("ap",), ("antiheal",)),
    "DA_NashorsTooth": (("ap",), ()),
    "DA_ProtectorsVow": (("tank",), ()),
    "DA_Quicksilver": (("ad",), ("cc_immune",)),
    "DA_RabadonsDeathcap": (("ap",), ()),
    "DA_RedBuff": (("ad",), ("antiheal",)),
    "DA_SpearOfShojin": (("ad", "ap"), ()),
    "DA_SpiritVisage": (("tank",), ("sustain",)),
    "DA_SteadfastHeart": (("tank",), ()),
    "DA_SteraksGage": (("ad",), ()),
    "DA_StrikersFlail": (("ad", "ap"), ()),
    "DA_SunfireCape": (("tank",), ("antiheal",)),
    "DA_TitansResolve": (("ad",), ()),
    "DA_VoidStaff": (("ap",), ("shred",)),
    "DA_WarmogsArmor": (("tank",), ()),
    # support items
    "DA_ChaliceOfPower": (("ap",), ()),
    "DA_RanduinsOmen": (("tank",), ()),
    "DA_ZekesHerald": (("ad",), ()),
    "DA_ZZRotPortal": ((), ()),
    # artifacts (from descriptions)
    "DA_Artifact_AegisOfDawn": (("tank",), ("sustain",)),
    "DA_Artifact_AegisOfDusk": (("tank",), ("shred",)),
    "DA_Artifact_BlightingJewel": (("ap",), ("shred",)),
    "DA_Artifact_CappaJuice": (("ad", "ap"), ()),
    "DA_Artifact_Dawncore": (("ap",), ()),
    "DA_Artifact_DeathsDefiance": (("tank",), ()),
    "DA_Artifact_EternalPact": (("ap",), ()),
    "DA_Artifact_Fishbones": (("ad",), ()),
    "DA_Artifact_ForbiddenIdol": (("tank",), ()),
    "DA_Artifact_GamblersBlade": (("ad",), ()),
    "DA_Artifact_GoldCollector": (("ad",), ()),
    "DA_Artifact_HellfireHatchet": (("ad",), ()),
    "DA_Artifact_HorizonFocus": (("ap",), ()),
    "DA_Artifact_Hullcrusher": (("ad", "ap"), ()),
    "DA_Artifact_InfinityForce": (("ad", "ap", "tank"), ()),
    "DA_Artifact_LichBane": (("ap",), ()),
    "DA_Artifact_LightshieldCrest": (("tank",), ()),
    "DA_Artifact_LudensTempest": (("ap",), ()),
    "DA_Artifact_Manazane": (("ap",), ()),
    "DA_Artifact_Mittens": ((), ("wound_immune",)),
    "DA_Artifact_MogulsMail": (("tank",), ()),
    "DA_Artifact_NavoriFlickerblade": (("ad", "ap"), ()),
    "DA_Artifact_RapidFireCannon": (("ad",), ()),
    "DA_Artifact_SeekersArmguard": (("tank", "ap"), ()),
    "DA_Artifact_SilvermereDawn": (("ad",), ("cc_immune",)),
    "DA_Artifact_SnipersFocus": (("ad", "ap"), ()),
    "DA_Artifact_StatikkShiv": (("ap",), ()),
    "DA_Item_Artifact_TalismanOfAscension": (("tank",), ()),
    "DA_Artifact_TheIndomitable": (("tank",), ("cc_immune",)),
    "DA_Artifact_TitanicHydra": (("ad",), ()),
    "DA_Artifact_VoidGauntlet": (("tank",), ()),
    "DA_Artifact_WitsEnd": (("ad",), ("sustain",)),
    "DA_Artifact_ZhonyasParadox": (("tank",), ()),
}
# Emblems whose id is not "<trait id>_Emblem" (lookup associatedTraits, 2026-11-24); the rest
# match their trait case-insensitively (DA_IllBeats19_Emblem -> DA_Illbeats19).
EMBLEM_TRAIT_OVERRIDES = {"TFT_Emblem_CHANGEME": "DA_Prodigy19"}

ROLE_NAMES = {"ad": "物理", "ap": "法术", "tank": "坦克"}
FLAG_NAMES = {
    "antiheal": "重伤",
    "shred": "减魔抗",
    "sunder": "减护甲",
    "cc_immune": "免控",
    "sustain": "回复/吸血",
    "wound_immune": "免疫重伤",
}

# Utility items that do the same thing (owner, 2026-11-30: "红霸符、鬼书、日炎；或者是轻语和薄暮；这种功能一样的装备如果是
# 有了一个就先不考虑再做了"): grouped by the effect their Set 19 set data description names (data/sets/19/setdata.json,
# items[].desc.zh_cn, read 2026-11-30; the radiant versions name the same effect and count as their base item):
# * "wound" 重伤 / 灼烧: 红霸符 DA_RedBuff, 莫雷洛秘典 (鬼书) DA_Morellonomicon, 日炎斗篷 DA_SunfireCape - each "造成持续 5 / 10 秒的
#   1%灼烧效果和33%重伤效果" (红霸符 and 秘典 through attacks and abilities, 日炎 on one enemy within 2 hexes every 2 s);
# * "sunder" 护甲击碎: 最后的轻语 DA_LastWhisper ("对目标施加持续3秒的30%护甲击碎", its target only), 薄暮法袍 DA_Evenshroud ("2格内的
#   敌人们会被施加30%护甲击碎");
# * "shred" 魔抗击碎: 虚空之杖 DA_VoidStaff ("对目标施加持续5秒的30%魔抗击碎", its target only), 离子火花 DA_IonicSpark ("对2格内的
#   敌人们施加30%魔抗击碎").
# No other completed, support or radiant item's description names 重伤, 灼烧 or 击碎 (连指手套 makes its holder immune to them).
UTILITY_GROUPS: dict[str, tuple[str, tuple[str, ...]]] = {
    "wound": ("重伤", ("DA_RedBuff", "DA_Morellonomicon", "DA_SunfireCape")),
    "sunder": ("护甲击碎", ("DA_LastWhisper", "DA_Evenshroud")),
    "shred": ("魔抗击碎", ("DA_VoidStaff", "DA_IonicSpark")),
}
_UTILITY_OF = {i: g for g, (_n, ids) in UTILITY_GROUPS.items() for i in ids}
# Owner, 2026-12-05: "一个阵容里没有自带重伤的弈子，一定要优先做功能装，推荐装备要推荐功能装".
# Make the first missing wound item before the main carry's items. Sunder and shred follow the main carry.
# Blitz's 49 Set 19 comps (data/ext/blitz/bundle-19.json, fetched 2026-11-30) carry a 重伤 item in 49, a 护甲击碎 one in 44 and a 魔抗击碎 one
# in 35 of them (items_stats rows); weighted by games those rows place 0.35 / 0.21 / 0.37 better than their comp's
# average, against 0.22 for all completed-item rows (end-of-game holdings: stronger boards finish more items).
# They go to a side carry or a tank, not the main carry (owner: "一般都是给能大范围挂减益效果的副C或者副T"). The data
# disagrees for the two single-target items: MetaTFT's unit table (data/ext/metatft/bundle-19.json, 2026-11-30) has 最后的轻语 on 51% of 烬's and 39% of
# 金克丝's games and 虚空之杖 on 43% of 萨勒芬妮's, all main carries; 莫雷洛秘典 sits on casters (萨勒芬妮 28%, 弗拉基米尔 25%,
# 梅尔 19%), 日炎 / 薄暮 / 离子火花 on tanks. Kept as the owner's rule; False lets the main carry take them again. One of the
# comp's effect rules since 2026-12-07 (``effect_reason`` "main"): the cards leave them out of the main carry's build too.
UTILITY_OFF_MAIN = True
# Groups the rule above leaves to the main carry (Ray 2026-12-07, 「按建议定」 on the lead's suggestion: 减护甲类装备（最后的
# 轻语这类护甲击碎）不受「主C 不带功能装」这条限制，物理主C 照常可以带轻语；法伤阵容的主C 由「伤害类型不对」那条排除). The
# data above agrees: 最后的轻语 is on 51% of 烬's and 39% of 金克丝's games. A magic comp's main carry still drops it by the
# damage rule (``DAMAGE_OF_GROUP``); 重伤 and 魔抗击碎 stay off the main carry.
UTILITY_ON_MAIN = ("sunder",)


# Units whose own ability (or unique trait) applies a utility group's effect: a comp that fields one needs no item of
# that group (owner, 2026-11-30: "马尔扎哈的技能是自带减抗的，那么这个阵容就不用做魔法减抗了（除非消化不掉）；比如卡牌的技能
# 自带减疗，那么有卡牌的阵容就不需要特意先做减疗；因为相对来说功能性装备除去功能效果后是不如别的装备的"). Read from the
# ability / trait descriptions of MetaTFT's set 19 lookup (data.metatft.com/lookups/TFTSet19_pbe_zh_cn.json, 2026-11-30),
# every unit and trait whose text names 重伤, 护甲击碎 or 魔抗击碎:
# * 安妮 DA_Annie19: "释放一道锥形火焰，造成…魔法伤害和持续4秒的…灼烧和…重伤";
# * 玛尔扎哈 DA_Malzahar19: "对…格范围内的敌人施加持续…秒的…魔抗击碎";
# * 弗拉基米尔 DA_Vladimir19: the chandelier hits every enemy with "灼烧、重伤、魔抗击碎、护甲击碎、破法、弱化、缓速、易损";
# * 崔斯特 DA_TwistedFate19 (his unique trait 探戈): "他们的伤害会对敌人们造成持续…秒的…灼烧效果和…重伤效果".
# An item of a covered group is then made only from components nothing else uses (a spare row says why). The live
# table comes from the set data's ability texts (``unit_utility``); this one is what they gave on 2026-11-30, used for a
# set data file synced before it kept the abilities.
UNIT_UTILITY: dict[str, tuple[str, ...]] = {
    "DA_Annie19": ("wound",),
    "DA_Malzahar19": ("shred",),
    "DA_Vladimir19": ("wound", "sunder", "shred"),
    "DA_TwistedFate19": ("wound",),
}


_UTILITY_WORDS = {"wound": "重伤", "sunder": "护甲击碎", "shred": "魔抗击碎"}


def unit_utility(setdata: SetData | None) -> dict[str, tuple[str, ...]]:
    """{unit id: the utility groups its ability or its own trait applies}, read from the set data's ability and trait
    descriptions (``Champion.ability_desc``, ``Trait.desc`` of a trait only it carries: the words of
    ``_UTILITY_WORDS``); ``UNIT_UTILITY`` when the set data has no ability text (files synced before 2026-11-30)."""
    champs = list(getattr(setdata, "champions", None) or [])
    if not any(getattr(c, "ability_desc", None) for c in champs):
        return dict(UNIT_UTILITY)
    own = {}
    for t in getattr(setdata, "traits", None) or []:
        if len(t.units or []) == 1 and t.desc:
            own.setdefault(t.units[0], []).append(" ".join(t.desc.values()))
    out: dict[str, tuple[str, ...]] = {}
    for c in champs:
        text = " ".join(list((c.ability_desc or {}).values()) + own.get(c.id, []))
        groups = tuple(g for g, word in _UTILITY_WORDS.items() if word in text)
        if groups:
            out[c.id] = groups
    return out


def utility_group(item_id: Any) -> str | None:
    """The ``UTILITY_GROUPS`` key of a utility item (a radiant one as its base item), else None."""
    return _UTILITY_OF.get(base_item(item_id)) if isinstance(item_id, str) else None


# ------------------------------------------------------------------ the comp's effect rules
#
# One rule set for the utility items of every recommendation (Ray 2026-12-07, on 天才 · 玛尔扎哈 · 艾克: 很显然这个蚂蚱是自带
# 减魔抗的，这个阵容不需要出减法抗装备；而且主C是法伤，主T为什么要带薄暮). Before the best build by the statistics is
# picked, a utility item (``UTILITY_GROUPS``) is left out of a unit's build when (``effect_reason``, in this order):
# * "main": the unit is the comp's main carry (``UTILITY_OFF_MAIN``, the owner's rule of 2026-11-30, folded in here), but
#   for a 护甲击碎 item (``UTILITY_ON_MAIN``: a physical main carry takes 最后的轻语; a magic one drops it by "damage");
# * "damage": its group lowers a resistance the comp's damage does not meet (``DAMAGE_OF_GROUP``: 护甲击碎 only meets
#   physical damage, 魔抗击碎 only magic; the comp's damage is its main carry's, ``unit_damage``);
# * "ability": a unit of the comp applies the effect with its ability or own trait (``unit_utility``: 玛尔扎哈's 禁忌魔音
#   "对1格范围内的敌人施加持续4秒的30%魔抗击碎", set data 2026-12-07);
# * "item": another unit's build in the comp, or an earlier item of the same build, has an item of the group already.
# The three effects do not stack (each item's set data text names one 30% 击碎 or 33% 重伤; 虚空之杖: "这个效果不会叠加"),
# so a second source is an item that gives nothing of what it is for. The builds are walked main carry, the guide's other
# carries, the main tanks (their builds picked by the statistics after the filter, tanks.py), then the rest, so the
# guide's carries keep their items and a build picked from statistics gives way. 重伤 meets any damage.
DAMAGE_OF_GROUP = {"sunder": "physical", "shred": "magic"}
DAMAGE_NAMES = {"physical": "物理伤害", "magic": "魔法伤害"}
# the client's role ids (set data 2026-12-07, 128 units): DA_Role_Attack* (Fighter, Tank, Caster, Marksman, Assassin,
# Specialist) are built with attack damage items and deal physical damage, DA_Role_Magic* magic; the rest (HybridSpecialist,
# HybridTank, DA_MysticalInstrumentRole, none) go by their ability text
_ROLE_DAMAGE = (("DA_Role_Attack", "physical"), ("DA_Role_Magic", "magic"))
_DAMAGE_WORDS = {"physical": "物理伤害", "magic": "魔法伤害"}
RULE_EFFECTS = ("功能装按阵容过滤，过滤之后再按统计挑：护甲击碎装只给主C打物理伤害的阵容，魔抗击碎装只给打魔法伤害的阵容"
                "（看主C的职业，职业不分物理魔法时看技能写的伤害）；弈子技能自带、或阵容里别的弈子已经带了的同类效果"
                "（重伤 / 护甲击碎 / 魔抗击碎，效果不叠加）不再多带一件；重伤、魔抗击碎装不给主C，物理主C 照常带护甲击碎装（最后的轻语）")
WHY_NAMES = {"main": "功能装不给主C", "damage": "伤害类型不对", "ability": "技能已有", "item": "已有同类"}


def _champ(setdata: Any, uid: str | None) -> Any:
    champs = getattr(setdata, "champs", None)
    if isinstance(champs, dict):
        return champs.get(uid)
    return next((c for c in getattr(setdata, "champions", None) or [] if c.id == uid), None)


def unit_damage(uid: str | None, setdata: Any) -> str | None:
    """The damage a unit deals, "physical" / "magic": by its client role (``_ROLE_DAMAGE``), else by its ability text
    (the more often named of 物理伤害 / 魔法伤害), else None (both as often, or no text: the damage rule does not apply)."""
    c = _champ(setdata, uid)
    if c is None:
        return None
    role = str(getattr(c, "role", "") or "")
    for prefix, kind in _ROLE_DAMAGE:
        if role.startswith(prefix):
            return kind
    text = " ".join((getattr(c, "ability_desc", None) or {}).values())
    n = {k: text.count(w) for k, w in _DAMAGE_WORDS.items()}
    return None if n["physical"] == n["magic"] else max(n, key=n.get)


def _ability_pct(uid: str, g: str, setdata: Any) -> str:
    """The strength the unit's ability text gives the effect ("30%"), "" when it names none."""
    import re

    c = _champ(setdata, uid)
    text = " ".join((getattr(c, "ability_desc", None) or {}).values()) if c is not None else ""
    m = re.search(r"(\d+)%\s*" + _UTILITY_WORDS[g], text)
    return m.group(1) + "%" if m else ""


def effect_rules(unit_ids: Iterable[str], main: str | None, setdata: Any) -> dict[str, Any]:
    """A comp's effect rules (the section's rule) from its units and its main carry: ``{main, damage, damage_name,
    abilities: {group: [unit, its strength text]}, rule}`` (stored on a comp as ``effects``)."""
    sd = getattr(setdata, "setdata", setdata)
    covers = unit_utility(sd)
    abilities: dict[str, list[str]] = {}
    for uid in unit_ids:
        for g in covers.get(uid, ()):
            abilities.setdefault(g, [uid, _ability_pct(uid, g, sd)])
    damage = unit_damage(main, setdata)
    return {"main": main, "damage": damage, "damage_name": DAMAGE_NAMES.get(damage or ""), "abilities": abilities, "rule": RULE_EFFECTS}


def effect_reason(item: str, uid: str, rules: dict[str, Any] | None, lk: Any,
                  taken: dict[str, tuple[str, str]] | None = None) -> dict[str, Any] | None:
    """Why ``item`` is left out of ``uid``'s build in the comp of ``rules`` (``effect_rules``; the section's rule), None
    when it stays: ``{item, name, group, why ("main" / "damage" / "ability" / "item"), text}``. ``taken``: {group: (unit,
    item)} the builds walked before have (the same item on the same unit is no second source)."""
    g = utility_group(item)
    if not g or not rules:
        return None
    name, gname = lk.item_name(item), UTILITY_GROUPS[g][0]

    def out(why: str, text: str) -> dict[str, Any]:
        return {"item": item, "name": name, "group": g, "why": why, "text": f"{name}：{text}"}

    if UTILITY_OFF_MAIN and uid == rules.get("main") and g not in UTILITY_ON_MAIN:
        return out("main", f"{gname}装不给主C")
    need, dmg = DAMAGE_OF_GROUP.get(g), rules.get("damage")
    if need and dmg and dmg != need:
        return out("damage", f"{gname}只对{DAMAGE_NAMES[need]}有用，本阵容主C打{DAMAGE_NAMES[dmg]}")
    by = (rules.get("abilities") or {}).get(g)
    if by:
        pct = by[1] if len(by) > 1 and by[1] else ""
        return out("ability", f"{lk.unit_name(by[0])}的技能已有{f' {pct} ' if pct else ''}{gname}，效果不叠加")
    t = (taken or {}).get(g)
    if t and tuple(t) != (uid, base_item(item)):
        return out("item", f"{lk.unit_name(t[0])}已带{lk.item_name(t[1])}（{gname}），效果不叠加")
    return None


def build_reasons(items: Iterable[str], uid: str, rules: dict[str, Any] | None, lk: Any,
                  taken: dict[str, tuple[str, str]] | None = None) -> tuple[list[str], list[dict[str, Any]]]:
    """``items`` of ``uid``'s build split by ``effect_reason`` (an earlier item of the build counts as taken): (the items
    that stay, the reasons of those left out)."""
    seen = dict(taken or {})
    keep, out = [], []
    for i in items:
        r = effect_reason(i, uid, rules, lk, seen)
        if r is None:
            keep.append(i)
            g = utility_group(i)
            if g and g not in seen:
                seen[g] = (uid, base_item(i))
        else:
            out.append(r)
    return keep, out


def take_build(items: Iterable[str], uid: str, taken: dict[str, tuple[str, str]]) -> None:
    """``taken`` (``effect_reason``) with the utility items of ``uid``'s build."""
    for i in items:
        g = utility_group(i)
        if g and g not in taken:
            taken[g] = (uid, base_item(i))


def comp_rules(comp: dict[str, Any] | None, lk: Any, main: str | None = None) -> dict[str, Any] | None:
    """The effect rules of a candidate (``comps``): those set at the load (``effects``, tanks.py), else from its units and
    main carry; ``main``: the main carry the caller holds to (the rules follow it)."""
    if not comp:
        return None
    from .comps import main_carry

    rules = comp.get("effects") if isinstance(comp.get("effects"), dict) else None
    main = main or main_carry(comp)
    if rules is None or rules.get("main") != main:
        units = [u.get("id") if isinstance(u, dict) else u for u in comp.get("units") or []]
        rules = effect_rules([u for u in units if u], main, lk)
    return rules


def group_ok(g: str, rules: dict[str, Any] | None) -> bool:
    """The group's effect meets the comp's damage (``DAMAGE_OF_GROUP``; any group without rules or a known damage)."""
    need, dmg = DAMAGE_OF_GROUP.get(g), (rules or {}).get("damage")
    return not (need and dmg and dmg != need)


# Armory consumables (setdata.armory_items), rules from their lookup descriptions (2026-11-24):
# duplicators copy a unit as a 1-star on the bench, up to a cost limit (None = any cost).
DUPLICATOR_MAX_COST = {
    "DA_Consumable_ChampionDuplicator": None,
    "DA_Consumable_LesserChampionDuplicator": 3,
    "TFT_Consumable_ChampionDuplicator_I": 1,
    "DA_IonicSpark19_GreaterEncore": None,  # Ionic Spark units only
    "DA_IonicSpark19_LesserEncore": 3,  # Ionic Spark units only
}
IONIC_SPARK_TRAIT = "DA_IonicSpark19"
NO_HOLDER_TEXT = "场上没有合适的棋子：都满 3 件、已有这件，或 MetaTFT 里很少有人给这些棋子做这件（纹章：羁绊已有）"

# Craft advice (``craft_advice``): what each Spatula / Frying Pan in hand should become.
CRAFT_TOP = 4  # options listed per Spatula / Frying Pan (each makes 8 emblems in Set 19, plus the crowns)
CRAFT_ALT_COMPS = 5  # other comps (``others``, best first) searched for the alternative if the target changes
NOTE_CRAFT = ("按目标阵容排：先看它打不打这个纹章的羁绊、能不能升档，再看 Blitz 该阵容带这个纹章的均名"
              "（对比该阵容各装备的平均表现，小样本向它收缩）；冠冕（+1 人口）哪套都有用，单列不打分")


# ------------------------------------------------------------------ classification


def base_item(item_id: str) -> str:
    """A radiant item's ordinary version (DA_BlueBuffRadiant -> DA_BlueBuff); other ids unchanged."""
    for suffix in ("_Radiant", "Radiant"):
        if item_id.endswith(suffix) and len(item_id) > len(suffix) + 3:
            return item_id[: -len(suffix)]
    return item_id


def emblem_trait(item_id: str, setdata: SetData) -> str | None:
    """The trait an emblem grants, or None: the lookup's associated trait when the set data keeps it
    (synced after 2026-11-24), else the override table, else the id ("<trait>_Emblem")."""
    it = next((i for i in setdata.items if i.id == item_id), None)
    known = {t.id for t in setdata.traits}
    linked = [t for t in getattr(it, "associated_traits", None) or [] if t in known]
    if it is not None and it.kind == "emblem" and len(linked) == 1:
        return linked[0]
    if item_id in EMBLEM_TRAIT_OVERRIDES:
        return EMBLEM_TRAIT_OVERRIDES[item_id]
    if not item_id.endswith("_Emblem"):
        return None
    want = item_id[: -len("_Emblem")].lower()
    return next((t.id for t in setdata.traits if t.id.lower() == want), None)


def _class_from_tags(tags: Iterable[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Roles and flags from client tags, for items missing from ITEM_CLASS (if set data ever keeps tags)."""
    joined = " ".join(tags)
    roles = tuple(r for r, needle in (("ad", "Category.Attack"), ("ap", "Category.Magic"), ("tank", "Category.Tank")) if needle in joined)
    flags = ("antiheal",) if "Item.Burn" in joined else ()
    return roles, flags


def classify(item_id: str, setdata: SetData, items: dict[str, Any] | None = None) -> dict[str, Any]:
    """{id, name, kind, group, roles, flags[, base][, trait]} for any item id (unknown ids: kind "other").
    ``items``: ``setdata.item_by_id()`` when the caller already has it."""
    items = items if items is not None else setdata.item_by_id()
    it = items.get(item_id)
    kind = it.kind if it else ("armory" if any(a.id == item_id for a in setdata.armory_items) else "other")
    base = base_item(item_id) if kind == "radiant" else item_id
    tags = list(getattr(it, "tags", None) or [])
    if not tags and base != item_id:  # a radiant item without tags of its own: its base item's
        tags = list(getattr(items.get(base), "tags", None) or [])
    # the hand-made table wins (checked against the lookup's tags and descriptions); the tags cover
    # items it lacks, e.g. a new set's items once the set data is synced with tags
    roles, flags = ITEM_CLASS.get(base) or _class_from_tags(tags)
    out: dict[str, Any] = {"id": item_id, "name": it.name() if it else _item_name(item_id, setdata), "kind": kind,
                           "group": "armory" if kind == "armory" else item_group(item_id, kind),
                           "roles": list(roles), "flags": list(flags)}
    if base != item_id:
        out["base"] = base
    if kind == "emblem":
        out["trait"] = emblem_trait(item_id, setdata)
    return out


def recipes(setdata: SetData) -> dict[tuple[str, str], str]:
    """(component, component) sorted -> the item they make (completed items, emblems, Thief's Gloves, crowns)."""
    out: dict[tuple[str, str], str] = {}
    for it in setdata.items:
        if len(it.composition) == 2:
            out.setdefault(tuple(sorted(it.composition)), it.id)  # type: ignore[arg-type]
    return out


# ------------------------------------------------------------------ names


def _item_name(item_id: str, setdata: SetData) -> str:
    it = setdata.item_by_id().get(item_id)
    if it:
        return it.name()
    arm = next((a for a in setdata.armory_items if a.id == item_id), None)
    return arm.name() if arm else item_id


class _Ctx:
    """Everything one call needs, looked up once (pure: built from the arguments only)."""

    def __init__(self, match: dict[str, Any] | None, setdata: SetData, bundle: dict[str, Any] | None,
                 blitz: dict[str, Any] | None, target_comp_id: Any) -> None:
        self.setdata = setdata
        self.items = setdata.item_by_id()
        self.champs = setdata.champion_by_id()
        self.traits = setdata.trait_by_id()
        self.armory = {a.id: a for a in setdata.armory_items}
        self.recipes = recipes(setdata)
        table = (bundle or {}).get("unit_items")
        self.table = table if isinstance(table, dict) and isinstance(table.get("units"), dict) else None
        self.match = match if isinstance(match, dict) else None
        self.blitz_comp, self.meta_comp = resolve_target(target_comp_id, bundle, blitz)
        self.board = my_board(self.match)
        self.kinds = {i.id: i.kind for i in setdata.items}
        self._priors: dict[str, float] = {}
        self._carries: list[dict[str, Any]] | None = None
        self._lk: Any = None
        self.missing: list[str] = []
        if self.match is None:
            self.missing.append("不在对局中，或还没有读到结算文件：没有你的棋盘和对手的装备")
        elif not self.board:
            self.missing.append("结算文件里你的棋盘为空（或还没有写入）")
        if self.table is None:
            self.missing.append("缺少 MetaTFT 的棋子装备统计：只能按 Blitz 攻略给建议")
        if target_comp_id in (None, ""):
            self.missing.append("没有选目标阵容：主C只按你场上带装备的棋子判断")
        elif self.blitz_comp is None and self.meta_comp is None:
            self.missing.append(f"找不到目标阵容 {target_comp_id}")
        elif self.blitz_comp is None:
            self.missing.append("目标阵容没有对应的 Blitz 攻略：没有选秀顺序和攻略出装")

    def unit_name(self, uid: str) -> str:
        ch = self.champs.get(uid)
        return ch.name() if ch else uid

    def item_name(self, iid: str) -> str:
        it = self.items.get(iid)
        if it:
            return it.name()
        arm = self.armory.get(iid)
        return arm.name() if arm else iid

    def kind(self, iid: str) -> str:
        it = self.items.get(iid)
        return it.kind if it else ("armory" if iid in self.armory else "other")

    def gain(self, unit_id: str, item_id: str) -> dict[str, Any] | None:
        """MetaTFT gain of ``item_id`` on ``unit_id``: {games, avg_place, gain, score[, proxy]}.
        A radiant item without its own row uses its ordinary version's (``proxy``)."""
        if self.table is None:
            return None
        base = self.table["units"].get(unit_id)
        rows = (self.table.get("unit_items") or {}).get(unit_id) or {}
        row, proxy = rows.get(item_id), None
        if row is None and self.kind(item_id) == "radiant" and base_item(item_id) in rows:
            row, proxy = rows[base_item(item_id)], base_item(item_id)
        if not base or not row:
            return None
        gain = float(row["avg_place"]) - float(base["avg_place"])
        prior = self.prior(unit_id)
        out = {"games": int(row["games"]), "avg_place": round(float(row["avg_place"]), 2), "gain": round(gain, 2),
               "score": round(shrink_gain(gain, row["games"], prior=prior), 3), "prior": round(prior, 3),
               "base_avg": round(float(base["avg_place"]), 2)}
        if proxy:
            out["proxy"] = proxy
        return out

    def radiant(self, unit_id: str, item_id: str) -> dict[str, Any] | None:
        """A radiant item on a unit by the comp card's 光明装 rule (pages.radiant_row: the item's own row of at least
        RADIANT_MIN_GAMES boards, its 名次差 against the unit's boards without it, shrunk), so the strip's radiant choice
        and the card's 光明装 picks are one answer (2026-12-07); None without such a row (``gain`` then, as before)."""
        if self.table is None or self.kind(item_id) != "radiant":
            return None
        from .comps import Lookup
        from .pages import radiant_row

        if self._lk is None:
            self._lk = Lookup(self.setdata)
        return radiant_row(unit_id, item_id, self.table, self._lk)

    def comp_units(self) -> set[str]:
        """The target comp's units (its Blitz guide's, else MetaTFT's: the card's, whose 光明装 picks rank them)."""
        if self.blitz_comp is not None:
            return {u["id"] for u in self.blitz_comp.get("units") or [] if isinstance(u, dict) and u.get("id")}
        return {u for u in (self.meta_comp or {}).get("units") or [] if isinstance(u, str)}

    def prior(self, unit_id: str) -> float:
        """The unit's mean item gain (``stats.unit_prior_gain``): small samples shrink toward it."""
        if unit_id not in self._priors:
            rows = [{"item": k, **v} for k, v in ((self.table or {}).get("unit_items") or {}).get(unit_id, {}).items()]
            self._priors[unit_id] = unit_prior_gain((self.table or {}).get("units", {}).get(unit_id), rows, self.kinds)
        return self._priors[unit_id]

    def bis(self, unit_id: str) -> tuple[list[str], str | None]:
        """The target comp's items for this unit: Blitz guide first, else MetaTFT's most played build."""
        for u in (self.blitz_comp or {}).get("units") or []:
            if u.get("id") == unit_id and u.get("items"):
                return list(u["items"]), "blitz"
        builds = [b for b in (self.meta_comp or {}).get("builds") or [] if b.get("unit") == unit_id and b.get("items")]
        if builds:
            best = max(builds, key=lambda b: b.get("games") or 0)
            return list(best["items"]), "metatft"
        return [], None

    def effects(self) -> dict[str, Any] | None:
        """The target comp's effect rules (``effect_rules``, set at the load: tanks.py), None without them."""
        for c in (self.blitz_comp, self.meta_comp):
            if isinstance((c or {}).get("effects"), dict):
                return c["effects"]
        return None

    def comp_holder(self, unit_id: str, item_id: str) -> dict[str, Any] | None:
        """Blitz: the item on this unit inside the target comp vs the comp's average."""
        comp = self.blitz_comp or {}
        comp_avg = (comp.get("stats") or {}).get("avg_placement")
        for s in comp.get("items_stats") or []:
            if s.get("id") != item_id:
                continue
            for h in s.get("holders") or []:
                if h.get("id") == unit_id and isinstance(h.get("avg_placement"), (int, float)) and isinstance(comp_avg, (int, float)):
                    games = round((s.get("nb_games") or 0) * (h.get("pick_rate") or 0))
                    return {"avg_place": round(h["avg_placement"], 2), "comp_avg": round(comp_avg, 2),
                            "gain": round(h["avg_placement"] - comp_avg, 2), "games": games, "source": "blitz",
                            "note": "攻略阵容内这件装备在这个棋子上的平均名次，对比阵容平均；局数是估算（装备局数×持有率）"}
        return None

    def comp_item(self, item_id: str) -> dict[str, Any] | None:
        """Blitz: the item anywhere in the target comp vs the comp's average (artifacts, radiants, emblems ...)."""
        comp = self.blitz_comp or {}
        comp_avg = (comp.get("stats") or {}).get("avg_placement")
        for s in comp.get("items_stats") or []:
            if s.get("id") == item_id and isinstance(s.get("avg_placement"), (int, float)) and isinstance(comp_avg, (int, float)):
                return {"avg_place": round(s["avg_placement"], 2), "comp_avg": round(comp_avg, 2),
                        "gain": round(s["avg_placement"] - comp_avg, 2), "games": int(s.get("nb_games") or 0),
                        "type": s.get("type"), "source": "blitz"}
        return None


# ------------------------------------------------------------------ inputs


def resolve_target(target_comp_id: Any, bundle: dict[str, Any] | None, blitz: dict[str, Any] | None
                   ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(Blitz comp, MetaTFT comp) for a target id that may be either's (Blitz comps carry their MetaTFT link)."""
    if target_comp_id in (None, ""):
        return None, None
    tid = str(target_comp_id)
    bz_comps = [c for c in (blitz or {}).get("comps") or [] if isinstance(c, dict)]
    mt_comps = [c for c in (bundle or {}).get("comps") or [] if isinstance(c, dict)]
    bz = next((c for c in bz_comps if str(c.get("id")) == tid), None)
    mt = next((c for c in mt_comps if str(c.get("id")) == tid), None)
    if bz is None and mt is not None:
        bz = next((c for c in bz_comps if str((c.get("metatft") or {}).get("id")) == str(mt.get("id"))), None)
    if mt is None and bz is not None and (bz.get("metatft") or {}).get("id") is not None:
        mid = str(bz["metatft"]["id"])
        mt = next((c for c in mt_comps if str(c.get("id")) == mid), None)
    return bz, mt


def my_board(match: dict[str, Any] | None) -> list[dict[str, Any]]:
    """My units from ``state["match"]`` (``me.board``, else the player flagged ``me``)."""
    if not isinstance(match, dict):
        return []
    me = match.get("me")
    if isinstance(me, dict) and isinstance(me.get("board"), list):
        return [u for u in me["board"] if isinstance(u, dict) and u.get("id")]
    for p in match.get("players") or []:
        if isinstance(p, dict) and p.get("me"):
            return [u for u in p.get("units") or [] if isinstance(u, dict) and u.get("id")]
    return []


def as_of(match: dict[str, Any] | None) -> dict[str, Any] | None:
    """How old the boards are: the last end-of-game write ({write, stage, length_s})."""
    last = (match or {}).get("last_write") if isinstance(match, dict) else None
    return {k: last.get(k) for k in ("write", "stage", "length_s")} if isinstance(last, dict) else None


def _fielded(board: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """One entry per unit id: the copy with the most items, then the highest star."""
    out: dict[str, dict[str, Any]] = {}
    for u in board:
        cur = out.get(u["id"])
        key = (len(u.get("items") or []), u.get("star") or 0)
        if cur is None or key > (len(cur.get("items") or []), cur.get("star") or 0):
            out[u["id"]] = u
    return out


def _completed(items: Iterable[str], ctx: _Ctx) -> list[str]:
    return [i for i in items if ctx.kind(i) not in ("component", "other", "armory")]


def board_traits(board: Sequence[dict[str, Any]], setdata: SetData) -> dict[str, int]:
    """Active trait counts: distinct units per trait, emblems held on a unit included."""
    champs = setdata.champion_by_id()
    have: dict[str, set[str]] = {}
    for uid, u in _fielded(board).items():
        traits = set(champs[uid].traits) if uid in champs else set()
        for i in u.get("items") or []:
            t = emblem_trait(i, setdata)
            if t:
                traits.add(t)
        for t in traits:
            have.setdefault(t, set()).add(uid)
    return {t: len(units) for t, units in have.items()}


def emblem_fit(emblem_id: str, unit: dict[str, Any], board: Sequence[dict[str, Any]], setdata: SetData) -> dict[str, Any]:
    """Would this emblem on this unit raise the trait's tier? {trait, name, now, after, breakpoints, activates, valid, note}."""
    trait = emblem_trait(emblem_id, setdata)
    t = setdata.trait_by_id().get(trait or "")
    champ = setdata.champion_by_id().get(unit.get("id"))
    own = set(champ.traits if champ else []) | {emblem_trait(i, setdata) for i in unit.get("items") or []}
    now = board_traits(board, setdata).get(trait or "", 0)
    out: dict[str, Any] = {"trait": trait, "name": t.name() if t else trait, "now": now, "breakpoints": list(t.breakpoints) if t else []}
    if trait is None:
        return out | {"valid": False, "activates": False, "after": now, "note": "不认识这个纹章对应的羁绊"}
    if trait in own:
        return out | {"valid": False, "activates": False, "after": now, "note": "这个棋子已经有该羁绊，纹章无效"}
    after = now + 1
    nxt = next((b for b in out["breakpoints"] if b > now), None)
    activates = after in out["breakpoints"]
    if not out["breakpoints"]:
        note = f"{out['name']} {now}→{after}（没有档位数据）"
    elif activates:
        note = f"{out['name']} {now}→{after}，升到 {after} 人档"
    else:
        note = f"{out['name']} {now}→{after}" + (f"，离下一档 {nxt} 人还差 {nxt - after}" if nxt else "，已过最高档")
    return out | {"valid": True, "activates": activates, "after": after, "next": nxt, "note": note}


# ------------------------------------------------------------------ carries and next items


def my_carries(ctx: _Ctx) -> list[dict[str, Any]]:
    """My carries, most important first: the target comp's carries (fielded or not), units the
    comp gives a full build, then fielded units holding CARRY_MIN_ITEMS+ completed items.
    Computed once per context; callers get copies."""
    if ctx._carries is None:
        ctx._carries = _find_carries(ctx)
    return [dict(c) for c in ctx._carries]


def _find_carries(ctx: _Ctx) -> list[dict[str, Any]]:
    fielded = _fielded(ctx.board)
    order: list[tuple[str, str]] = []

    def add(uid: str, why: str) -> None:
        if uid and uid not in [u for u, _ in order]:
            order.append((uid, why))

    bz = ctx.blitz_comp or {}
    for uid in bz.get("carry_units") or []:  # Blitz names three item holders per comp (tanks included)
        add(uid, "目标阵容的出装棋子（Blitz）")
    for u in bz.get("units") or []:
        if len(u.get("items") or []) >= 2:
            add(u.get("id"), "目标阵容里带整套装备（Blitz）")
    for b in sorted((ctx.meta_comp or {}).get("builds") or [], key=lambda b: -(b.get("games") or 0)):
        add(b.get("unit"), "目标阵容出装里的棋子（MetaTFT）")
    held = sorted(fielded.values(), key=lambda u: (-len(_completed(u.get("items") or [], ctx)), -(ctx.champs[u["id"]].cost or 0) if u["id"] in ctx.champs else 0))
    for u in held:
        if len(_completed(u.get("items") or [], ctx)) >= CARRY_MIN_ITEMS:
            add(u["id"], f"场上已带 {len(_completed(u.get('items') or [], ctx))} 件成装")
    if not order:  # no comp, nobody with two items: whoever holds anything
        for u in held:
            if _completed(u.get("items") or [], ctx):
                add(u["id"], "场上带装备的棋子")
    out = []
    for uid, why in order:
        u = fielded.get(uid)
        bis, bis_src = ctx.bis(uid)
        out.append({"unit": uid, "name": ctx.unit_name(uid), "cost": ctx.champs[uid].cost if uid in ctx.champs else None,
                    "on_board": u is not None, "star": (u or {}).get("star"), "items": list((u or {}).get("items") or []),
                    "why": why, "bis": bis, "bis_source": bis_src})
    return out


def _value(stat: dict[str, Any] | None, bis: bool) -> float:
    return round((-(stat["score"]) if stat else 0.0) + (BIS_BONUS if bis else 0.0), 3)


def _stat_text(stat: dict[str, Any] | None) -> str:
    if not stat:
        return "MetaTFT 无数据"
    better = stat["gain"] < 0
    return (f"MetaTFT {stat['games']:,} 局，平均第 {stat['avg_place']:.2f} 名，比该棋子平均"
            f"{'好' if better else '差'} {abs(stat['gain']):.2f} 名" + ("（光明版无数据，用普通版）" if stat.get("proxy") else ""))


def _radiant_text(rad: dict[str, Any]) -> str:
    """A radiant item on a unit as the comp card's 光明装 picks put it (``_Ctx.radiant``)."""
    d = rad["diff"]
    rates = "".join(f"，{name} {rad[k] * 100:.1f}%" for k, name in (("win", "登顶率"), ("top4", "前四率")) if isinstance(rad.get(k), (int, float)))
    return (f"MetaTFT {rad['games']:,} 局，名次差 {d:+.2f}（比这个弈子不带它{'好' if d < 0 else '差'} {abs(d):.2f} 名）{rates}"
            "（和阵容卡的光明装推荐同一口径）")


def next_items(unit_id: str, held: Sequence[str], ctx: _Ctx, top: int = NEXT_TOP) -> list[dict[str, Any]]:
    """The next completed items for one carry: ordinary craftable items not yet held, by value
    (shrunk MetaTFT gain on this unit, + BIS_BONUS when the comp guide lists it). Items without
    enough games are left out unless the guide lists them. A unit with all slots used can still
    finish a component it holds: then only items built from that component are listed."""
    held_components = [i for i in held if ctx.kind(i) == "component"]
    full = len(held) >= ITEM_SLOTS
    if (full and not held_components) or "DA_ThiefsGloves" in held:
        return []
    bis, bis_src = ctx.bis(unit_id)
    rules = ctx.effects()  # a utility item the target comp's effect rules leave out for this unit is no next item
    taken = (rules or {}).get("taken") or {}
    held_left = list(held)
    bis_left = []
    for i in bis:  # guide items not yet held (copies counted)
        if i in held_left:
            held_left.remove(i)
        else:
            bis_left.append(i)
    out = []
    for it in ctx.setdata.items:
        if it.kind != "completed" or it.id in SPECIAL_ITEMS or len(it.composition) != 2:
            continue
        in_bis = it.id in bis_left
        if it.id in held and not in_bis:
            continue
        if utility_group(it.id) and effect_reason(it.id, unit_id, rules, ctx, taken) is not None:
            continue
        if full and not any(c in held_components for c in it.composition):
            continue
        stat = ctx.gain(unit_id, it.id)
        if not in_bis and (stat is None or stat["games"] < GAIN_MIN_GAMES):
            continue
        entry = {"item": it.id, "name": it.name(), "value": _value(stat, in_bis), "bis": in_bis,
                 "components": list(it.composition), "uses_held_component": any(c in held_components for c in it.composition),
                 "metatft": stat, "blitz": ctx.comp_holder(unit_id, it.id),
                 "source": [s for s, ok in (("metatft", stat), (bis_src or "blitz", in_bis)) if ok]}
        entry["text"] = ("攻略推荐；" if in_bis else "") + _stat_text(stat)
        out.append(entry)
    out.sort(key=lambda e: (-e["value"], -((e["metatft"] or {}).get("games") or 0)))
    return out[:top]


def held_check(unit_id: str, held: Sequence[str], ctx: _Ctx) -> list[dict[str, Any]]:
    """The items a unit already holds, with their gain on it (so a poor fit shows)."""
    bis, _ = ctx.bis(unit_id)
    out = []
    for i in held:
        stat = ctx.gain(unit_id, i)
        out.append({"item": i, "name": ctx.item_name(i), "kind": ctx.kind(i), "group": item_group(i, ctx.kind(i)),
                    "bis": i in bis, "value": _value(stat, False) if stat else None, "metatft": stat, "text": _stat_text(stat)})
    return out


def unit_item_ranking(unit_id: str, bundle: dict[str, Any] | None, setdata: SetData, top: int | None = 3,
                      group: str | None = "normal") -> list[dict[str, Any]]:
    """MetaTFT items on one unit ranked by shrunk gain over the unit's baseline (``stats.rank_item_gains``),
    with names. ``group``: only that group (None = all groups); ``top``: ranked rows of it (None = all rows)."""
    table = (bundle or {}).get("unit_items")
    if not isinstance(table, dict) or not isinstance(table.get("units"), dict):
        return []
    kinds = {i.id: i.kind for i in setdata.items}
    rows = [{"item": k, **v} for k, v in ((table.get("unit_items") or {}).get(unit_id) or {}).items()]
    ranked = rank_item_gains(table["units"].get(unit_id), rows, kinds)
    names = setdata.item_by_id()
    out = []
    for r in ranked:
        if group is not None and r["group"] != group:
            continue
        if top is not None and not r["ranked"]:
            continue
        out.append(r | {"name": names[r["item"]].name() if r["item"] in names else r["item"], "value": -r["score"] if r["score"] is not None else None})
    return out if top is None else out[:top]


# ------------------------------------------------------------------ who should hold an item


def who_gains(item_id: str, ctx: _Ctx, top: int = HOLDERS_TOP, include_planned: bool = False) -> list[dict[str, Any]]:
    """My fielded units ranked by how much they gain from ``item_id``: my carries (``my_carries``)
    before other units, then by value. Gains are measured against each unit's own baseline, so a
    unit that rarely holds items (a 2-star frontliner in this comp) can show a large gain from any
    item; keeping the comp's item holders first stops that from pulling items off the carries.
    A unit is a candidate when it has a free slot, does not hold the item already, and either
    MetaTFT has GAIN_MIN_GAMES+ games of the item on it or the comp guide lists it there.
    Emblems: any unit without the trait, those whose trait reaches a new tier first.
    ``include_planned`` adds the target comp's carries not fielded yet."""
    kind = ctx.kind(item_id)
    fielded = _fielded(ctx.board)
    carry_ids = [c["unit"] for c in my_carries(ctx)]
    cands: list[dict[str, Any]] = list(fielded.values())
    if include_planned:
        for c in my_carries(ctx):
            if not c["on_board"]:
                cands.append({"id": c["unit"], "star": None, "items": [], "planned": True})
    out = []
    for u in cands:
        held = list(u.get("items") or [])
        if item_id == "DA_ThiefsGloves" and held:
            continue  # needs an empty unit
        if len(held) >= ITEM_SLOTS or "DA_ThiefsGloves" in held:
            continue
        bis, _ = ctx.bis(u["id"])
        in_bis = bis.count(item_id) > held.count(item_id)
        if item_id in held and not in_bis:
            continue  # MetaTFT counts boards with at least one copy: a second copy is not what it measured
        stat = ctx.gain(u["id"], item_id)
        if kind != "emblem" and not in_bis and (stat is None or stat["games"] < GAIN_MIN_GAMES):
            continue  # (almost) nobody builds it on this unit: no evidence, and usually a poor fit
        entry: dict[str, Any] = {"unit": u["id"], "name": ctx.unit_name(u["id"]), "star": u.get("star"),
                                 "on_board": not u.get("planned"), "carry": u["id"] in carry_ids, "value": _value(stat, in_bis),
                                 "bis": in_bis, "metatft": stat, "text": ("攻略推荐；" if in_bis else "") + _stat_text(stat)}
        rad = ctx.radiant(u["id"], item_id) if kind == "radiant" else None
        if rad is not None:  # the comp card's 光明装 rule (its own row, enough boards): the card and the strip agree
            entry["value"] = round(-rad["_key"] + (BIS_BONUS if in_bis else 0.0), 3)
            entry["radiant"] = {k: v for k, v in rad.items() if not k.startswith("_")}
            entry["text"] = ("攻略推荐；" if in_bis else "") + _radiant_text(rad)
        if kind == "emblem":
            fit = emblem_fit(item_id, u, ctx.board, ctx.setdata)
            if not fit["valid"]:
                continue
            entry["trait"] = fit
            entry["text"] = fit["note"] + "；" + entry["text"]
            if not fit["activates"]:
                # an emblem that does not lift its trait to a new tier is mostly a stat stick: its
                # MetaTFT gain comes from boards that did use the trait, so it is not counted
                entry["value"] = 0.0
                entry["text"] += "（不升档，按 0 计）"
        out.append(entry)
    rank = {u: k for k, u in enumerate(carry_ids)}
    if kind == "emblem":
        out.sort(key=lambda e: (not e["trait"]["activates"], not e["carry"], -e["value"]))
    elif kind == "radiant":
        # the comp card's 光明装 rule first (its own row: ``radiant``), the target's units before others, carry or not -
        # the card ranks the comp's units so (pages.radiant_picks) and the strip is to give its answer; then as before
        comp = ctx.comp_units()
        out.sort(key=lambda e: ("radiant" not in e, "radiant" in e and e["unit"] not in comp, "radiant" not in e and not e["carry"],
                                -e["value"], rank.get(e["unit"], 99), not e["on_board"]))
    else:
        out.sort(key=lambda e: (not e["carry"], -e["value"], rank.get(e["unit"], 99), not e["on_board"]))
    return out[:top]


# ------------------------------------------------------------------ opponents


def opponent_items(match: dict[str, Any] | None, setdata: SetData, carries: Sequence[dict[str, Any]] | None = None
                   ) -> list[dict[str, Any]]:
    """Per opponent: AD / AP / tank counts of finished items (an item with two roles counts for
    both), components, emblems / artifacts / radiants, key effects, the unit with most items,
    and items my carries hold or want that this opponent holds (``contested``)."""
    if not isinstance(match, dict):
        return []
    items_by_id = setdata.item_by_id()
    want: dict[str, list[str]] = {}  # item -> my carries that hold or want it
    for c in carries or []:
        for i in list(c.get("items") or []) + list(c.get("bis") or []):
            if i in items_by_id and items_by_id[i].kind != "component":
                if c["unit"] not in want.setdefault(i, []):
                    want[i].append(c["unit"])
    champs = setdata.champion_by_id()
    seen: dict[str, dict[str, Any]] = {}
    out = []
    for p in match.get("players") or []:
        if not isinstance(p, dict) or p.get("me"):
            continue
        counts = {"ad": 0, "ap": 0, "tank": 0, "completed": 0, "component": 0, "emblem": 0, "artifact": 0, "radiant": 0, "support": 0}
        flags: dict[str, list[str]] = {}
        contested = []
        carry = None
        for u in p.get("units") or []:
            if not isinstance(u, dict):
                continue
            items = [str(i) for i in u.get("items") or [] if i]
            if items and (carry is None or len(items) > len(carry["items"])):
                carry = {"unit": u.get("id"), "name": champs[u["id"]].name() if u.get("id") in champs else u.get("id"),
                         "star": u.get("star"), "items": items}
            for i in items:
                cl = seen.get(i) or seen.setdefault(i, classify(i, setdata, items_by_id))
                if cl["kind"] == "component":
                    counts["component"] += 1
                    continue
                if cl["kind"] in ("emblem", "artifact", "radiant"):
                    counts[cl["kind"]] += 1
                if cl["group"] == "support":
                    counts["support"] += 1
                if cl["kind"] in ("completed", "radiant", "artifact") or cl["group"] == "support":
                    counts["completed"] += 1
                    for r in cl["roles"]:
                        counts[r] += 1
                for f in cl["flags"]:
                    flags.setdefault(f, []).append(cl["name"])
                mine = want.get(i) or []
                if mine:
                    contested.append({"item": i, "name": cl["name"], "unit": u.get("id"),
                                      "unit_name": champs[u["id"]].name() if u.get("id") in champs else u.get("id"),
                                      "my_units": list(mine), "my_unit_names": [champs[m].name() if m in champs else m for m in mine],
                                      "same_unit": u.get("id") in mine})
        contested.sort(key=lambda c: not c["same_unit"])
        lean = ("物理" if counts["ad"] >= LEAN_RATIO * max(counts["ap"], 1) and counts["ad"] else
                "法术" if counts["ap"] >= LEAN_RATIO * max(counts["ad"], 1) and counts["ap"] else
                "混合" if counts["ad"] or counts["ap"] else "—")
        out.append({"slot": p.get("slot"), "key": p.get("key"), "name": p.get("name"), "alive": p.get("alive"),
                    "health": p.get("health"), "counts": counts, "lean": lean,
                    "flags": [{"flag": f, "name": FLAG_NAMES.get(f, f), "items": v} for f, v in flags.items()],
                    "carry": carry, "contested": contested,
                    "same_carry": sorted({c["unit_name"] for c in contested if c["same_unit"]})})
    return out


def lobby_summary(opponents: Sequence[dict[str, Any]]) -> dict[str, Any]:
    alive = [o for o in opponents if o.get("alive") is not False]
    n = {k: sum(1 for o in alive if o["lean"] == k) for k in ("物理", "法术", "混合")}
    anti = [o for o in alive if any(f["flag"] == "antiheal" for f in o["flags"])]
    same = [o for o in alive if o["same_carry"]]
    parts = [f"活着的对手 {len(alive)} 家：偏物理 {n['物理']}、偏法术 {n['法术']}、混合 {n['混合']}",
             f"{len(anti)} 家有重伤装备"]
    if same:
        parts.append(f"{len(same)} 家在你的主C上做同样的装备")
    return {"alive": len(alive), "lean": n, "antiheal": len(anti), "same_carry": len(same), "text": "；".join(parts),
            "source": "eog", "note": f"按成装的类别计数，物理/法术件数相差 {LEAN_RATIO} 倍以上才算偏向；双属性装备两边都算。"
                                     "装备不共享卡池：对手在同一个棋子上做你主C的装备，说明在走同一条线，选秀会抢同样的散件"}


# ------------------------------------------------------------------ components


def _valid_components(components: Iterable[Any] | None, ctx: _Ctx) -> tuple[list[str], list[str]]:
    good, bad = [], []
    for c in components or []:
        (good if isinstance(c, str) and ctx.kind(c) == "component" else bad).append(str(c))
    return good, bad


def _best_for(item_id: str, ctx: _Ctx) -> dict[str, Any] | None:
    """Best holder among my fielded units and the target comp's carries (planned ones too)."""
    hs = who_gains(item_id, ctx, top=1, include_planned=True)
    return hs[0] if hs else None


def _on_unit_value(unit_id: str, item_id: str, ctx: _Ctx) -> tuple[float, dict[str, Any] | None, bool, str]:
    """A finished item on one unit: (value, MetaTFT stat, guide item, group). A special item is worth 0
    there as in ``_item_option`` (its gain mostly marks rich boards): shown, never chosen by data."""
    stat = ctx.gain(unit_id, item_id)
    bis, _ = ctx.bis(unit_id)
    group = item_group(item_id, ctx.kind(item_id))
    return (0.0 if group == "special" else _value(stat, item_id in bis)), stat, item_id in bis, group


def _item_option(item_id: str, pair: Sequence[str], ctx: _Ctx) -> dict[str, Any]:
    group = item_group(item_id, ctx.kind(item_id))
    best = _best_for(item_id, ctx)
    value = best["value"] if best else 0.0
    note = ITEM_GROUP_NOTES.get(group, "") if group != "normal" else ""
    if group == "special":
        value = 0.0  # Thief's Gloves / crowns: their gain mostly marks rich boards; shown, never paired by data
    return {"item": item_id, "name": ctx.item_name(item_id), "kind": ctx.kind(item_id), "group": group, "components": list(pair),
            "value": value, "best": best, "note": note,
            "text": (f"给{best['name']}：" + best["text"]) if best else NO_HOLDER_TEXT}


def _best_pairing(comps: list[str], values: dict[tuple[str, str], float]) -> tuple[float, list[tuple[str, str]]]:
    """Disjoint component pairs with the largest total value (only pairs worth > 0 are made)."""
    if len(comps) > MAX_PLAN_COMPONENTS:  # greedy beyond the exhaustive size
        left, plan, total = list(comps), [], 0.0
        for pair, v in sorted(values.items(), key=lambda kv: -kv[1]):
            a, b = pair
            if v <= 0:
                break
            if a in left and b in left and (a != b or left.count(a) >= 2):
                left.remove(a)
                left.remove(b)
                plan.append(pair)
                total += v
        return total, plan
    best: tuple[float, list[tuple[str, str]]] = (0.0, [])

    def walk(rest: list[str], total: float, plan: list[tuple[str, str]]) -> None:
        nonlocal best
        if total > best[0]:
            best = (total, list(plan))
        if len(rest) < 2:
            return
        first, others = rest[0], rest[1:]
        walk(others, total, plan)  # leave the first component unpaired
        seen = set()
        for k, other in enumerate(others):
            if other in seen:
                continue
            seen.add(other)
            pair = tuple(sorted((first, other)))
            v = values.get(pair)  # type: ignore[arg-type]
            if v is not None and v > 0:
                walk(others[:k] + others[k + 1:], total + v, plan + [pair])  # type: ignore[list-item]

    walk(sorted(comps), 0.0, [])
    return best


def _pair_options(comps: Sequence[str], ctx: _Ctx) -> dict[tuple[str, str], dict[str, Any]]:
    options: dict[tuple[str, str], dict[str, Any]] = {}
    for i in range(len(comps)):
        for j in range(i + 1, len(comps)):
            pair = tuple(sorted((comps[i], comps[j])))
            item = ctx.recipes.get(pair)  # type: ignore[arg-type]
            if item and pair not in options:
                options[pair] = _item_option(item, pair, ctx)  # type: ignore[index]
    return options


def combine_options(components: Iterable[Any] | None, ctx: _Ctx) -> dict[str, Any]:
    """What the given components (bench) make, ranked by value for my carries; what they make
    with components already on my fielded units; and the best pairing of the bench components."""
    comps, bad = _valid_components(components, ctx)
    options = _pair_options(comps, ctx)
    attached = []
    for u in _fielded(ctx.board).values():
        for c in [i for i in u.get("items") or [] if ctx.kind(i) == "component"]:
            for d in sorted(set(comps)):
                item = ctx.recipes.get(tuple(sorted((c, d))))  # type: ignore[arg-type]
                if not item:
                    continue
                value, stat, in_bis, group = _on_unit_value(u["id"], item, ctx)
                attached.append({"unit": u["id"], "unit_name": ctx.unit_name(u["id"]), "on_unit": c, "add": d, "item": item,
                                 "name": ctx.item_name(item), "group": group, "value": value, "bis": in_bis, "metatft": stat,
                                 "text": ("攻略推荐；" if in_bis else "") + _stat_text(stat) + ("；不按数据推荐" if group == "special" else ""),
                                 "note": ITEM_GROUP_NOTES.get(group, "") if group != "normal" else ""})
    attached.sort(key=lambda a: -a["value"])
    ranked = sorted(options.values(), key=lambda o: (o["group"] != "normal", -o["value"]))
    total, plan = _best_pairing(comps, {k: v["value"] for k, v in options.items()})
    return {"components": [{"id": c, "name": ctx.item_name(c)} for c in comps], "unknown": bad,
            "options": ranked, "attached": attached,
            "plan": {"pairs": [{"components": list(p), "item": options[p]["item"], "name": options[p]["name"],
                                "unit": (options[p]["best"] or {}).get("unit"), "unit_name": (options[p]["best"] or {}).get("name"),
                                "value": options[p]["value"]} for p in plan],
                     "value": round(total, 3),
                     "note": "按每件装备给最合适的棋子、总增益最大来配对；不考虑同一个棋子装不下多件，也不回答现在合还是留散件"},
            "source": ["metatft", "blitz", "rule"]}


# ------------------------------------------------------------------ carousel


def _held_components(components: Iterable[Any] | None, ctx: _Ctx) -> list[str]:
    comps, _ = _valid_components(components, ctx)
    for u in _fielded(ctx.board).values():
        comps += [i for i in u.get("items") or [] if ctx.kind(i) == "component"]
    return comps


def _carousel(ctx: _Ctx, components: Iterable[Any] | None) -> dict[str, Any]:
    guide = [c for c in (ctx.blitz_comp or {}).get("carousel_priority") or [] if isinstance(c, str)]
    bench, _ = _valid_components(components, ctx)
    held = _held_components(components, ctx)
    wants: list[tuple[int, dict[str, Any], dict[str, Any]]] = []  # (carry rank, carry, next item)
    for k, c in enumerate(my_carries(ctx)):
        for e in next_items(c["unit"], c["items"], ctx, top=COMPLETES_TOP):
            wants.append((k, c, e))
    rows = []
    for comp in COMPONENTS:
        completes, starts = [], []
        for k, c, e in wants:
            parts = list(e["components"])
            if comp not in parts:
                continue
            parts.remove(comp)
            partner = parts[0]
            # a partner counts when it is on the bench or already on this carry (one stuck on another unit does not)
            have = bench.count(partner) + list(c["items"]).count(partner)
            entry = {"item": e["item"], "name": e["name"], "unit": c["unit"], "unit_name": c["name"], "carry_rank": k, "with": partner,
                     "with_name": ctx.item_name(partner)}
            (completes if have >= 1 else starts).append(entry)
        rank = guide.index(comp) + 1 if comp in guide else None
        why = []
        if completes:
            why.append("和你手里的散件合成" + "、".join(f"{x['unit_name']}的{x['name']}" for x in completes[:2]))
        if rank:
            why.append(f"攻略选秀第 {rank} 优先")
        if starts and not completes:
            why.append("是" + "、".join(f"{x['unit_name']}的{x['name']}" for x in starts[:2]) + "的散件")
        rows.append({"component": comp, "name": ctx.item_name(comp), "guide_rank": rank, "completes": completes, "starts": starts,
                     "text": "；".join(why) or "目标阵容用不上"})
    rows.sort(key=lambda r: (0 if r["completes"] else 1 if r["guide_rank"] else 2 if r["starts"] else 3,
                             min((x["carry_rank"] for x in r["completes"]), default=99),
                             r["guide_rank"] or 99))
    return {"order": rows, "guide": [{"component": c, "name": ctx.item_name(c), "rank": k + 1} for k, c in enumerate(guide)],
            "held": held, "source": "blitz" if guide else "metatft",
            "note": "先拿能和手里散件合成主C下一件装备的散件，其次按 Blitz 攻略的选秀顺序；手里的散件 = 输入的散件 + 已挂在该主C身上的散件"}


def carousel_priority(blitz: dict[str, Any] | None, target_comp_id: Any, setdata: SetData, bundle: dict[str, Any] | None = None,
                      match: dict[str, Any] | None = None, components: Iterable[Any] | None = None) -> dict[str, Any]:
    """Components to take at the carousel: those completing my carries' best next items first, then the guide's order."""
    ctx = _Ctx(match, setdata, bundle, blitz, target_comp_id)
    return _carousel(ctx, components) | {"missing": ctx.missing}


# ------------------------------------------------------------------ armory


def _consumable(item_id: str, ctx: _Ctx) -> dict[str, Any]:
    arm = ctx.armory.get(item_id)
    tags = " ".join(arm.tags if arm else [])
    fielded = _fielded(ctx.board)
    out: dict[str, Any] = {"value": None, "source": "rule"}
    if item_id in DUPLICATOR_MAX_COST:
        cap = DUPLICATOR_MAX_COST[item_id]
        ionic = item_id.startswith("DA_IonicSpark19_")
        targets = {}
        for u in (ctx.blitz_comp or {}).get("units") or []:
            targets[u.get("id")] = u.get("star_level") or 2
        cands = []
        for uid, u in fielded.items():
            ch = ctx.champs.get(uid)
            if ch is None or (cap is not None and (ch.cost or 99) > cap) or (ionic and IONIC_SPARK_TRAIT not in ch.traits):
                continue
            want = targets.get(uid)
            if want and (u.get("star") or 1) < want:
                cands.append((-(ch.cost or 0), ch.name(), u.get("star") or 1, want))
        cands.sort()
        limit = "任意费用" if cap is None else f"{cap} 费及以下"
        out["text"] = (f"复制一个棋子（{limit}" + ("，只能用在离子火花棋子上" if ionic else "") + "）："
                       + ("建议复制 " + "、".join(f"{n}（{s}★，目标 {w}★）" for _, n, s, w in cands[:3]) if cands
                          else "场上没有目标阵容里还没升到目标星级的可用棋子"))
    elif "Remover" in tags or "Reforger" in tags:
        out["text"] = "拆卸/重铸装备：只在主C拿错装备或要转移装备时有用"
    elif "StatBoost" in tags:
        out["text"] = "永久小幅属性，给主C"
    elif "IonicSparkBoost" in tags:
        ok = any(IONIC_SPARK_TRAIT in (ctx.champs[u].traits if u in ctx.champs else []) for u in fielded)
        out["text"] = "只能用在离子火花棋子上" + ("" if ok else "：你场上没有离子火花棋子")
    else:
        out["text"] = "消耗品：按游戏内说明"
    return out


def _armory_option(item_id: str, ctx: _Ctx, components: Iterable[Any] | None) -> dict[str, Any]:
    cl = classify(item_id, ctx.setdata)
    out: dict[str, Any] = {"id": item_id, "name": cl["name"], "kind": cl["kind"], "group": cl["group"]}
    if cl["kind"] == "armory":
        return out | _consumable(item_id, ctx)
    if cl["kind"] == "component":
        # what the component adds: the best pairing of my components with it, minus without it
        held, _ = _valid_components(components, ctx)
        with_opts = _pair_options(held + [item_id], ctx)
        with_total, with_plan = _best_pairing(held + [item_id], {k: v["value"] for k, v in with_opts.items()})
        without_total, _ = _best_pairing(held, {k: v["value"] for k, v in _pair_options(held, ctx).items()})
        made = [with_opts[p] for p in with_plan if item_id in p]
        # or finished on a fielded unit with a component it holds (as combine_options' attached);
        # the component is used once: the better of the two, not their sum
        on_unit, special = None, None  # a special item it finishes is named, not scored (as on the bench)
        for u in _fielded(ctx.board).values():
            for c in [i for i in u.get("items") or [] if ctx.kind(i) == "component"]:
                item = ctx.recipes.get(tuple(sorted((c, item_id))))  # type: ignore[arg-type]
                if not item:
                    continue
                v, stat, in_bis, group = _on_unit_value(u["id"], item, ctx)
                if group == "special":
                    special = special or (u, c, item)
                elif on_unit is None or v > on_unit[0]:
                    on_unit = (v, u, c, item, stat, in_bis)
        bench_value = round(with_total - without_total, 3) if made else None
        if on_unit is not None and on_unit[0] > 0 and (bench_value is None or on_unit[0] > bench_value):
            v, u, c, item, stat, in_bis = on_unit
            name = ctx.unit_name(u["id"])
            best = {"unit": u["id"], "name": name, "star": u.get("star"), "on_board": True, "value": v, "bis": in_bis, "metatft": stat,
                    "text": ("攻略推荐；" if in_bis else "") + _stat_text(stat)}
            return out | {"value": v, "best": best, "makes": item, "makes_name": ctx.item_name(item), "with_on_unit": c,
                          "text": f"和{name}身上的{ctx.item_name(c)}合成{ctx.item_name(item)}；" + best["text"], "source": "metatft",
                          "note": "value 是这件装备在该棋子上的增益（和棋子身上已有的散件合成）"}
        if made:
            o = made[0]
            return out | {"value": bench_value, "best": o["best"], "makes": o["item"], "makes_name": o["name"],
                          "text": f"和手里的散件合成{o['name']}；" + o["text"], "source": "metatft",
                          "note": "value 是加上这个散件后最佳合成方案多出的增益"}
        text = "散件：和手里的散件、场上棋子身上的散件都合不出更好的装备（或没输入散件）"
        if special is not None:
            u, c, item = special
            text = (f"散件：可和{ctx.unit_name(u['id'])}身上的{ctx.item_name(c)}合成{ctx.item_name(item)}，不按数据推荐"
                    f"（{ITEM_GROUP_NOTES['special']}）")
        return out | {"value": 0.0, "text": text, "source": "rule"}
    best = _best_for(item_id, ctx)
    comp = ctx.comp_item(item_id)
    value = best["value"] if best and best.get("metatft") else None
    text = (f"给{best['name']}：" + best["text"]) if best else NO_HOLDER_TEXT
    source = "metatft" if value is not None else None
    if value is None and comp:  # no unit data: the comp-wide stat from Blitz, shrunk the same way
        value = round(-shrink_gain(comp["gain"], comp["games"]), 3) + (best["value"] if best else 0.0)
        source = "blitz"
    if comp:
        text += f"；攻略阵容里带这件的平均第 {comp['avg_place']:.2f} 名（阵容平均 {comp['comp_avg']:.2f}，{comp['games']} 局）"
    if value is None and best and best.get("bis"):
        value, source = best["value"], "blitz"
    if value is None and best:
        text += "；没有这件装备在你主C上的统计，不打分"
    note = ITEM_GROUP_NOTES.get(cl["group"], "") if cl["group"] != "normal" else ""
    if cl["group"] == "special":  # measured gain mostly marks rich boards: shown, not scored
        value, source = None, "rule"
    return out | {"value": value, "best": best, "blitz": comp, "text": text, "note": note, "source": source,
                  "roles": cl["roles"], "flags": cl["flags"]}


def armory_choice(offered: Iterable[Any], match: dict[str, Any] | None, setdata: SetData, bundle: dict[str, Any] | None,
                  blitz: dict[str, Any] | None, target_comp_id: Any, components: Iterable[Any] | None = None) -> dict[str, Any]:
    """Score each offered armory id by its fit to my carries; the best first (consumables, scored by rule only, last)."""
    ctx = _Ctx(match, setdata, bundle, blitz, target_comp_id)
    opts = [_armory_option(str(i), ctx, components) for i in offered or [] if i]
    opts.sort(key=lambda o: (o.get("value") is None, -(o.get("value") or 0.0)))
    # among the scored radiant items, the ones the comp card's 光明装 rule scores (its own row on the holder: ``who_gains``)
    # before the ones scored by their ordinary version, which the card leaves out: the strip gives the card's answer.
    # They keep the places radiant items had, so the order against the other kinds is the values' as before.
    at = [k for k, o in enumerate(opts) if o.get("kind") == "radiant" and o.get("value") is not None]
    for k, o in zip(at, sorted((opts[k] for k in at), key=lambda o: ("radiant" not in (o.get("best") or {}), -o["value"]))):
        opts[k] = o
    return {"options": opts, "pick": opts[0]["id"] if opts and opts[0].get("value") is not None else None,
            "as_of": as_of(match), "missing": ctx.missing,
            "note": "value = 估计比该棋子平均多赢的名次（MetaTFT 终局持有统计，小样本向该棋子装备的平均增益收缩；攻略推荐加 "
                    f"{BIS_BONUS}）；消耗品只按规则说明，不打分"}


# ------------------------------------------------------------------ components in hand: build now, keep, use up

# What the components in hand become, for the target comp (``component_plan``), in the owner's order (2026-11-29:
# "根据现有的散件推荐应该合成的装备"; "高分局每个装备都要有人消化"): the item holders of the target in the order its item
# term counts them (``comps.item_carriers``: the main carry first, then its other carries and the units with a build),
# each holder's first recommended build in its own order after the missing wound item. A build item two
# held components make is built now, then a component of a build item whose other half is not in hand is kept for it
# (before a later holder's build can take it); the rest is made into the item a holder
# (else a fielded unit, by MetaTFT) uses best, so that no component sits idle. Where a component is decides what it
# can meet (game rule): two on the item bench meet there (one dragged onto the other); one on a unit meets one
# dragged onto that unit from the bench and the item lands on that unit; two on two units never meet without a
# remover, and a component on a unit merges with the next component dropped on it.
PLAN_NOTE = ("阵容没有自带重伤的弈子、手里也没有重伤装时，能合就先给副C 或副T 做一件。接下来做主C 的出装；主C 的装备只差一件时那件散件留着等；"
             "剩下的也合成有人用得上的装备，不让散件闲着。装备栏上的两件可以直接合，棋子身上的散件只能和从装备栏拖上去的合。"
             "金铲铲 / 金锅锅那一栏「现在合」的纹章要用的散件先留给纹章；它要是和手里另一件散件就能合主C 缺的装备，两样都写出来，二选一。"
             "功能装（重伤：红霸符 / 莫雷洛秘典 / 日炎斗篷；护甲击碎：最后的轻语 / 薄暮法袍；魔抗击碎：虚空之杖 / 离子火花）同一组只做一件："
             "已有同组装备或弈子自带该效果时跳过。主C 的出装之后，副C、副T 先做缺的护甲击碎和魔抗击碎，再做自己的其他装备。"
             "装备只给目标阵容的主C、副C、副T；只是凑羁绊、迟早要卖的棋子（挂件）不给，散件宁可留着")
ROLE_NAMES = {"main": "主C", "second": "出装棋子", "pick": "常带装备的棋子"}
# Whose build items a lone half is kept for (``comps.item_carriers`` roles). Only the main carry's: replayed on the
# five recorded games with the decision frames' item bench (``replaygame all --bench``, 2026-11-29: 71 builds with a
# component in hand, 53 with the bench read), a first version keeping halves for all four holders kept 55 components
# and made 10 items, nearly every component waiting for some holder's third item; keeping for the main carry only
# (and setting apart the emblem halves of the Spatula cards): 31 kept (the emblem halves included), 12 made now, 9
# more made into an item somebody uses.
# A choice, not a measured optimum: chosen on the same five games its replay numbers come from, and those numbers
# count what the target's builds lack, which is what this plan aims at (the bench pairing it replaced aimed at
# MetaTFT gains), so they show the plan does what it means to, not that its advice is better.
KEEP_ROLES = ("main",)


def _plan_copy(p: dict[str, Any]) -> dict[str, Any]:
    return {k: p.get(k) for k in ("id", "name", "where", "on", "on_name", "slot")}


def _where_text(p: dict[str, Any]) -> str:
    if p.get("where") == "bench":
        return "装备栏"
    return f"{p.get('on_name') or p.get('on')}身上" + ("（不在场上）" if p.get("where") == "last_seen" else "")


def _instead(x: dict[str, Any], pool: list[dict[str, Any]], holders: list[dict[str, Any]], lk: Any) -> dict[str, Any] | None:
    """What a component set apart for a craft card's emblem (``x``) would make now instead for a holder whose halves
    are kept (``KEEP_ROLES``: the main carry): a build item the plan does not make for it (``still``) whose other half
    is a held copy no build row takes, where the two can meet (game rule: both on the item bench, or one on that
    holder and the other from the bench; one on another unit would make the item there). Which is worth more, the
    emblem or the item, is not judged: both are said. ``{item, name, with: copy, with_use, unit, unit_name, role}``
    (``with_use``: what the plan does with that copy now: keep / use / spare), None when there is none."""
    for h in holders:
        if h["role"] not in KEEP_ROLES:
            continue
        loose_on_it = sum(1 for p in pool if p["where"] != "bench" and p["on"] == h["unit"] and p["used"] not in ("build", "use"))
        for want in h["still"]:
            parts = lk.composition(want)
            if len(parts) != 2 or x["id"] not in parts:
                continue
            other = parts[1] if parts[0] == x["id"] else parts[0]
            for p in sorted(pool, key=lambda p: p["used"] == "use"):  # a copy kept or left over before one already used up
                if p["id"] != other or p["slot"] == x["slot"] or p["used"] in ("build", "emblem"):
                    continue
                on_units = [c for c in (x, p) if c["where"] != "bench"]
                if len(on_units) > 1 or any(c["on"] != h["unit"] for c in on_units):
                    continue
                if not on_units and h["room"] - loose_on_it <= 0:  # both on the bench: the item needs a free slot on it
                    continue
                return {"item": want, "name": lk.item_name(want), "with": _plan_copy(p), "with_use": p["used"],
                        "unit": h["unit"], "unit_name": h["name"], "role": h["role"]}
    return None


def component_plan(hand: dict[str, Any] | None, setdata: SetData, bundle: dict[str, Any] | None = None,
                   target: dict[str, Any] | None = None, blitz: dict[str, Any] | None = None,
                   emblems: dict[str, tuple[str, str]] | None = None) -> dict[str, Any]:
    """What the components I hold (``hand``: ``comps.hand_context``: the item bench as read, my units' items from the
    newest end-of-game write) become for the target comp (``target``: a ``comps`` candidate; None: nothing is made,
    there are no holders to make it for). ``emblems``: {held copy's slot: (Spatula / Frying Pan name, emblem name)} for the
    copies a craft card's "now" makes an emblem with (``craft_advice``): they are kept for it (a ``keep`` row without
    ``item``), not used twice.

    Items go to the target's holders only (``comps.item_carriers``: its main carry, side carries, tanks); a fielded
    unit outside them is a filler (挂件) and gets nothing. Utility items (``UTILITY_GROUPS``): one per group, none
    while one of its group is in hand (a completed copy anywhere) or planned, and none the comp's effect rules leave out
    (``effect_reason``: never for the main carry, a resistance shred the comp's damage does not meet, an effect a unit's
    ability applies). Missing wound comes before the main carry, missing sunder and shred immediately after.
    The side holder is chosen by ``_first_of_kind_rank``.

    Returns ``{available, target: {key, name, units} | None, carry, carry_name, holders: [{unit, name, role, role_name,
    main, tank, on_board, build, shown_build, wants, still, skipped: [{item, name, why ("main" / "damage" / "item": the main carry's
    build has its group / "same_kind"), group, have, text}],
    room, utility_fills, fill}], utility_fills, utility_fill,
    parts: {build item: its two components}, held: [component copy], completed: [completed copy in hand], utility:
    {group: {name, items: [{id, name}], have: {item, name, where, planned} | None}}, build: [row], keep: [row],
    use: [row], spare: [row], every_used, bench_read, missing, note, source}``. A component copy is ``{id, name, where (bench /
    board / last_seen), on, on_name, slot}``. ``wants``: the holder's build items it lacks (my completed items count
    as ``comps.item_match`` hands them out), as many as its open slots; ``still``: those the plan does not build.
    ``utility_fills``: the missing effects added to this hand's recommendations, also listed on the receiving holders.
    ``utility_fill``: the wound entry or None. ``build``: items to make in order: ``{item, name, components: [copy, copy], unit,
    unit_name, role, main, core, lands_on, on_board, utility: {group, name} | None, text}``, a group's first utility
    item also ``first_of_kind: True, fit, source``, and ``priority: "wound"`` for wound (``lands_on``: the unit it is made on, None: made
    on the item bench and handed over); ``keep``: a component waiting for its other half: ``{component: copy, item,
    name, unit, unit_name, role, main, needs, needs_name, text}`` (the half of a craft card's emblem: ``item`` None,
    ``needs_name`` the Spatula / Frying Pan, and ``instead``: the main carry's build item it would make now with a
    held copy, ``_instead``, or None); ``use``: the other pairs, made so that nothing
    sits idle: ``{item, name, components, unit, unit_name, lands_on, fit, source ("build" / "tank" / "blitz" /
    "metatft"), utility, text}``; ``spare``: a component the plan has no use for: ``{component, on_unit, on_filler,
    could: [{item, name, with, with_name, unit, unit_name}], same_kind, text}`` (``on_unit``: it sits on a unit, which
    it belongs to until a remover: the next component dropped there makes the item; ``on_filler``: that unit is no
    holder of the target; ``same_kind``: ``{item, name, group, group_name, have, have_name, have_where, planned}`` when
    it and another leftover would make a utility item whose group is in hand or planned); ``every_used``: no spare on
    the item bench."""
    from collections import Counter

    from . import comps as comps_mod

    lk = comps_mod.Lookup(setdata)
    hand = hand or {}
    comp = comps_mod.as_candidate(target, lk) if target else None
    board = [u for u in hand.get("board") or [] if isinstance(u, dict) and u.get("id")]
    fielded = _fielded(board)
    held = comps_mod.held_items(None, hand, lk)
    pool = [dict(_plan_copy(r), used=None) for r in held["components"]]
    missing = []
    if not hand.get("bench_read"):
        missing.append("装备栏没读到：只算了棋子身上的散件，它们只能和装备栏上的合，所以这里不建议现在合什么")
    if comp is None:
        missing.append("没有目标阵容：不知道哪些棋子是阵容的装备位，散件先不合（装备只推荐给目标阵容的主C、副C、副T）")
    carriers: list[dict[str, Any]] = []
    holders: list[dict[str, Any]] = []
    # the utility groups in hand (``UTILITY_GROUPS``): a completed copy anywhere (on a unit, on the item bench, on a unit
    # gone to the bench, handed over by an augment), then each one this plan makes
    have: dict[str, dict[str, Any]] = {}
    for c in held["completed"]:
        g = utility_group(c["id"])
        if g and g not in have:
            have[g] = {"item": c["id"], "name": c["name"], "where": _where_text(c), "copy": _plan_copy(c), "planned": False}
    if comp is not None:  # a unit of the comp whose ability applies the group's effect covers it (``unit_utility``)
        covers = unit_utility(setdata)
        for u in comp.get("units") or []:
            uid = u.get("id") if isinstance(u, dict) else None
            for g in covers.get(uid, ()) if uid else ():
                if g not in have:
                    have[g] = {"item": None, "name": f"{lk.unit_name(uid)}的技能", "where": f"自带{UTILITY_GROUPS[g][0]}",
                               "copy": None, "planned": False, "by_unit": uid}
    if comp is not None:
        carriers = comp.get("carriers")
        if carriers is None:
            carriers = comps_mod.item_carriers(comp, comps_mod.unit_item_fits((bundle or {}).get("unit_items")), lk)
            comp = dict(comp, carriers=carriers)
        # the holders are the comp's own units (its final board, the comp card's 主C / 副C / 副T): a linked build or an
        # item row may name a unit the comp does not field (崔斯特, 斯维因 on the 2026-11-30 replays), a filler there
        board_ids = {u.get("id") for u in comp.get("units") or [] if isinstance(u, dict)}
        carriers = [c for c in carriers if (not c.get("unlockable") or c["id"] in fielded) and (not board_ids or c["id"] in board_ids)
                    ][: int(comps_mod.ITEM_HOLDERS_MAX)]
        match = comps_mod.item_match(dict(comp, carriers=carriers), held, lk, have=lambda uid: uid in fielded)
        for c in carriers:
            uid = c["id"]
            on = [str(i) for i in (fielded.get(uid) or {}).get("items") or [] if i]
            assigned = [a for a in match["assigned"] if a["to_unit"] == uid]
            staying = sum(1 for a in assigned if a.get("stays"))
            others = sum(1 for i in on if lk.item_kind(i) != "component") - staying  # on it, wanted elsewhere or by nobody
            room = max(0, ITEM_SLOTS - len(assigned) - max(0, others))  # a component on it holds the slot its item takes
            role = c.get("role") or ("main" if c.get("main") else "second")
            holders.append({"unit": uid, "name": lk.unit_name(uid), "role": role, "role_name": ROLE_NAMES.get(role, role),
                            "main": bool(c.get("main")), "tank": bool(c.get("tank")), "on_board": uid in fielded,
                            "build": [lk.base_item(i) for i in c.get("build") or []], "wants": [], "still": [], "fill": None,
                            "skipped": [], "room": room, "made": Counter(lk.base_item(a["item"]) for a in assigned)})
    ctx = _Ctx({"me": {"board": [dict(u) for u in fielded.values()]}}, setdata, bundle, blitz,
               (comp.get("blitz_id") or comp.get("metatft_id") or comp.get("id")) if comp else None)
    rules = comp_rules(comp, lk)  # the comp's effect rules (the main carry, its damage, the abilities)
    # the main carry's utility items the rules leave him (``UTILITY_ON_MAIN``: a physical one's 最后的轻语) are the comp's
    # effect of their group, made or still wanted: no other holder's item of it is made (``tanks.fit_comp`` walks the main
    # carry first; a comp loaded through ``tanks.apply`` has those items out of the other builds already)
    main_taken: dict[str, tuple[str, str]] = {}
    for h in holders:
        if h["main"]:
            take_build([i for i in h["build"] if effect_reason(i, h["unit"], rules, lk) is None], h["unit"], main_taken)

    def free(cid: str, where: str = "bench", unit: str | None = None, but: str | None = None) -> dict[str, Any] | None:
        for p in pool:
            if p["used"] is None and p["id"] == cid and p["slot"] != but and (
                    p["where"] == "bench" if where == "bench" else (p["where"] != "bench" and p["on"] == unit)):
                return p
        return None

    def stuck(uid: str) -> list[dict[str, Any]]:
        return [p for p in pool if p["used"] is None and p["where"] != "bench" and p["on"] == uid]

    def take(p: dict[str, Any], why: str) -> dict[str, Any]:
        p["used"] = why
        return _plan_copy(p)

    def meet(item: str, h: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str | None] | None:
        """Two free copies that make ``item`` for holder ``h`` (game rule): one on it and one from the bench (made on
        it), else both on the bench while it has a free slot (made there, handed over); None when there are none."""
        a, b = (lk.composition(item) + [None, None])[:2]
        if a is None or b is None:
            return None
        for x, y in ((a, b), (b, a)):  # a component already on the holder: the item is made there
            on_it = free(x, "unit", h["unit"])
            partner = free(y) if on_it else None
            if on_it and partner:
                return on_it, partner, h["unit"]
        if h["room"] - len(stuck(h["unit"])) > 0:  # both on the item bench: made there, handed over
            p1 = free(a)
            p2 = free(b, but=p1["slot"]) if p1 else None
            if p1 and p2:
                return p1, p2, None
        return None

    def how_text(h: dict[str, Any], c1: dict[str, Any], c2: dict[str, Any], lands: str | None) -> str:
        return (f"{h['name']}身上有{c1['name']}，把装备栏的{c2['name']}拖上去" if lands else
                "两件都在装备栏" + ("" if h["on_board"] else f"，{h['name']}还没上场：先合好放在装备栏"))

    build: list[dict[str, Any]] = []
    keep: list[dict[str, Any]] = []
    for p in pool:  # the other half of an emblem a craft card makes now
        if p["slot"] in (emblems or {}):
            base, emblem = emblems[p["slot"]]
            copy = take(p, "emblem")
            keep.append({"component": copy, "item": None, "name": emblem, "unit": None, "unit_name": None, "role": None, "main": False,
                         "needs": None, "needs_name": base, "text": f"留着{copy['name']}（{_where_text(copy)}）：和{base}合{emblem}（见{base}那一栏）"})

    def serve(h: dict[str, Any]) -> None:
        """One holder: its build items two held components make now, then (the main carry) the halves that wait."""
        for want in list(h["wants"]):  # 1. its build items two held components make
            g = utility_group(want)
            if g and g in have:  # one of its group was made for an earlier holder (or by the first-of-kind pass)
                h["wants"].remove(want)
                h["skipped"].append({"item": want, "name": lk.item_name(want), "why": "same_kind", "group": g, "have": have[g]["name"]})
                continue
            pick = meet(want, h)
            if pick is None:
                continue
            c1, c2, lands = take(pick[0], "build"), take(pick[1], "build"), pick[2]
            h["wants"].remove(want)
            h["room"] -= 1
            h["made"][want] += 1
            row = {"item": want, "name": lk.item_name(want), "components": [c1, c2], "unit": h["unit"], "unit_name": h["name"],
                   "role": h["role"], "main": h["main"], "core": True, "lands_on": lands, "on_board": h["on_board"],
                   "utility": _utility_tag(want),
                   "text": f"合{lk.item_name(want)}（{c1['name']}+{c2['name']}）给{h['name']}（{h['role_name']}）：{how_text(h, c1, c2, lands)}"}
            build.append(row)
            if g:
                have[g] = {"item": want, "name": row["name"], "where": f"给{h['name']}", "copy": None, "planned": True}
        # 2. the main carry's build item with one half in hand: that half waits for the other, before another holder's
        # build takes it; another holder's halves are not held back from being used (KEEP_ROLES)
        for want in h["wants"] if h["role"] in KEEP_ROLES else ():
            parts = lk.composition(want)
            if len(parts) != 2:
                continue
            got = None
            for x in parts:
                p = free(x, "unit", h["unit"]) or None
                if p:
                    got = p
                    break
            if got is None:
                got = next((p for p in (free(x) for x in parts) if p), None)
            if got is None:
                continue
            needs = parts[1] if got["id"] == parts[0] else parts[0]
            copy = take(got, "keep")
            keep.append({"component": copy, "item": want, "name": lk.item_name(want), "unit": h["unit"], "unit_name": h["name"],
                         "role": h["role"], "main": h["main"], "needs": needs, "needs_name": lk.item_name(needs),
                         "text": f"留着{copy['name']}（{_where_text(copy)}）：再来一件{lk.item_name(needs)}就是{h['name']}"
                                 f"（{h['role_name']}）的{lk.item_name(want)}"})

    def first_of_kind(groups: Sequence[str]) -> None:
        """Make the best feasible side-holder item for each missing group. A group the main carry's build has is not
        missing (``main_taken``: a physical main carry's 最后的轻语 is the comp's 护甲击碎, a side holder's would not stack)."""
        for _, g, item, ci, fit, src, copies in _utility_options(
                (g for g in groups if g not in have and g not in main_taken and group_ok(g, rules)), carriers, lk, ctx):
            h = holders[ci]
            if g in have or h["room"] <= 0 or h["made"][item] >= copies:
                continue
            pick = meet(item, h)
            if pick is None:
                continue
            c1, c2, lands = take(pick[0], "build"), take(pick[1], "build"), pick[2]
            h["room"] -= 1
            h["made"][item] += 1
            gname, ids = UTILITY_GROUPS[g]
            names = " / ".join(lk.item_name(i) for i in ids)
            why = {"build": "它的出装里有", "tank": "坦克装给前排", "blitz": "这套阵容里它常带", "metatft": "MetaTFT 里它常带",
                   "role": f"按副位和可用散件补{gname}"}.get(src, "")
            row_stat = ctx.comp_item(item)
            if row_stat:
                why += f"；Blitz 该阵容带{lk.item_name(item)}均名 {row_stat['avg_place']:.2f}（阵容平均 {row_stat['comp_avg']:.2f}，{row_stat['games']} 局）"
            reason = "阵容里没有自带重伤的弈子" if g == "wound" else f"手里还没有{gname}装"
            row = {"item": item, "name": lk.item_name(item), "components": [c1, c2], "unit": h["unit"], "unit_name": h["name"],
                   "role": h["role"], "main": False, "core": item in h["build"], "lands_on": lands, "on_board": h["on_board"],
                   "utility": _utility_tag(item), "first_of_kind": True, "fit": round(float(fit), 3), "source": src,
                   "text": f"合{lk.item_name(item)}（{c1['name']}+{c2['name']}）给{h['name']}（{h['role_name']}）：{how_text(h, c1, c2, lands)}；"
                           f"{reason}，先做{names}之一，给能大范围挂减益的副C 或副T（{why}）"}
            if g == "wound":
                row["priority"] = "wound"
            build.append(row)
            have[g] = {"item": item, "name": row["name"], "where": f"给{h['name']}", "copy": None, "planned": True}

    def set_wants(h: dict[str, Any], wanted: Sequence[str]) -> None:
        has = h["made"].copy()
        for iid in wanted:
            item = lk.base_item(iid)
            g = utility_group(item)
            # the comp's effect rules (an ability: ``have``; another holder's item: the main carry's, ``main_taken``)
            off = effect_reason(item, h["unit"], rules, lk, None if h["main"] else main_taken) if g else None
            if has[item] > 0:
                has[item] -= 1
            elif off is not None and off["why"] in ("main", "damage", "item"):
                h["skipped"].append({"item": item, "name": lk.item_name(item), "why": off["why"], "group": g, "have": None, "text": off["text"]})
            elif g and g in have:
                h["skipped"].append({"item": item, "name": lk.item_name(item), "why": "same_kind", "group": g, "have": have[g]["name"]})
            else:
                h["wants"].append(item)
        h["wants"] = h["wants"][:h["room"]]

    covered = set(have)
    first_of_kind(("wound",))
    for h in holders:
        if h["main"]:
            set_wants(h, h["build"])
            serve(h)
    first_of_kind(("sunder", "shred"))
    fills, shown = _utility_builds(comp, carriers, covered, lk, ctx, build, comp.get("utility_fills", ()), rules) if comp else ([], {})
    fill = next((f for f in fills if f["group"] == "wound"), None)
    for h in holders:
        uid = h["unit"]
        h["shown_build"] = shown[uid]
        h["utility_fills"] = [f for f in fills if f["unit"] == uid]
        h["fill"] = fill if fill and fill["unit"] == uid else None
        if not h["main"]:
            set_wants(h, h["shown_build"])
            serve(h)
    for h in holders:
        for want in list(h["wants"]):  # what an item made later in the plan covers is not missing any more
            g = utility_group(want)
            if g and g in have:
                h["wants"].remove(want)
                h["skipped"].append({"item": want, "name": lk.item_name(want), "why": "same_kind", "group": g, "have": have[g]["name"]})
        h["still"] = list(h["wants"])
        h["wants"] = [b["item"] for b in build if b["unit"] == h["unit"]] + list(h["wants"])
    use = _use_up(pool, holders, carriers, lk, ctx, have, free, stuck, take,
                  dict(rules, taken={**main_taken, **(rules.get("taken") or {})}) if rules else rules)
    spare = []
    for p in pool:  # 4. what is left: what it could become for the target, and that nobody is planned to use it
        if p["used"] is not None:
            continue
        copy = take(p, "spare")
        could = []
        for h in holders:  # a build item still missing that it is part of: another copy waits for it already
            for iid in h["still"]:
                parts = lk.composition(iid)
                if copy["id"] in parts:
                    other = parts[1] if parts[0] == copy["id"] else parts[0]
                    could.append({"item": iid, "name": lk.item_name(iid), "with": other, "with_name": lk.item_name(other),
                                  "unit": h["unit"], "unit_name": h["name"]})
        on = copy["where"] != "bench"
        if on:  # on a unit: it is that unit's, the next component dropped on it makes the item there
            text = (f"{copy['name']}（{_where_text(copy)}）：装备栏没有能和它合成、目标又用得上的散件；下一件拖给"
                    f"{copy['on_name'] or copy['on']}的散件会和它合成，要留给出装棋子得用拆卸器")
        elif could and any(k["item"] == could[0]["item"] and k["unit"] == could[0]["unit"] for k in keep):
            c = could[0]
            text = (f"{copy['name']}（{_where_text(copy)}）：{c['unit_name']}的{c['name']}已经留了一件在等，这件暂时没人用："
                    "留着配选秀 / 军械库拿到的散件")
        elif could:
            c = could[0]
            h = next(h for h in holders if h["unit"] == c["unit"])
            text = (f"{copy['name']}（{_where_text(copy)}）：配上{c['with_name']}就是{c['unit_name']}（{h['role_name']}）的{c['name']}；"
                    "装备栏里现在没有能和它合成、目标用得上的散件")
        else:
            text = (f"{copy['name']}（{_where_text(copy)}）：目标阵容的出装里用不上（或那几件已经有了），场上也没人合适："
                    "留着配选秀 / 军械库拿到的散件")
        spare.append({"component": copy, "on_unit": on, "could": could[:2], "text": text, "same_kind": None,
                      "on_filler": bool(on and comp is not None and copy["on"] not in {h["unit"] for h in holders})})
    for s in spare:  # a pair of leftovers that would make a utility item of a group already in hand or planned: said
        c = s["component"]
        for t in spare:
            o = t["component"]
            if o["slot"] == c["slot"] or (c["where"] != "bench" and o["where"] != "bench"):
                continue
            item = lk.recipes.get(tuple(sorted((c["id"], o["id"]))))
            g = utility_group(item) if item else None
            if g and g in have:
                s["same_kind"] = {"item": item, "name": lk.item_name(item), "group": g, "group_name": UTILITY_GROUPS[g][0],
                                  "have": have[g]["item"], "have_name": have[g]["name"], "have_where": have[g]["where"],
                                  "planned": have[g]["planned"]}
                s["text"] += (f"；配上{o['name']}是{lk.item_name(item)}，但已有同类：{have[g]['name']}（{have[g]['where']}），"
                              f"{UTILITY_GROUPS[g][0]}装一件就够")
                break
    for k in keep:  # 5. an emblem's half that would make the main carry's missing build item now: said, one or the other
        if k["item"] is None:
            k["instead"] = _instead(k["component"], pool, holders, lk)
            if k["instead"]:
                i = k["instead"]
                k["text"] += (f"；或者：{k['component']['name']}+{i['with']['name']}（{_where_text(i['with'])}）现在就能合"
                              f"{i['unit_name']}（{ROLE_NAMES.get(i['role'], i['role'])}）的{i['name']}，和纹章二选一")
    for h in holders:
        h.pop("made", None)
    main = next((h for h in holders if h["main"]), None)
    parts = {iid: lk.composition(iid) for h in holders for iid in h["build"]}
    parts.update({iid: lk.composition(iid) for h in holders for iid in h["wants"] if iid not in parts})
    return {"available": bool(pool), "target": {"key": comp.get("key"), "name": comp.get("name"),
                                                "units": [u["id"] for u in comp.get("units") or [] if isinstance(u, dict) and u.get("id")]}
            if comp else None,
            "carry": main["unit"] if main else None, "carry_name": main["name"] if main else None, "holders": holders,
            "utility_fills": fills, "utility_fill": fill, "parts": parts,
            "held": [_plan_copy(p) for p in pool], "completed": [_plan_copy(c) for c in held["completed"]],
            "utility": {g: {"name": n, "items": [{"id": i, "name": lk.item_name(i)} for i in ids],
                            "have": ({k: have[g][k] for k in ("item", "name", "where", "planned")} if g in have else None)}
                        for g, (n, ids) in UTILITY_GROUPS.items()},
            "build": build, "keep": keep, "use": use, "spare": spare,
            "every_used": not any(not s["on_unit"] for s in spare), "bench_read": bool(hand.get("bench_read")), "missing": missing, "note": PLAN_NOTE,
            "source": ["blitz", "metatft", "eog", "screen"]}


def _use_up(pool: list[dict[str, Any]], holders: list[dict[str, Any]], carriers: list[dict[str, Any]], lk: Any, ctx: _Ctx,
            have: dict[str, dict[str, Any]], free: Any, stuck: Any, take: Any, rules: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """``component_plan``'s last making pass: the components no build item takes nor waits for, made into items a
    target holder wears. A pair is worth, in this order: a holder with a free slot that takes the item (its ``fit`` as
    the comp's item term counts it: ``comps._item_options``, a tank item for a tank holder included), else the holder
    MetaTFT says gains most from it (``who_gains``). Only the target's holders (its main carry, side carries and tanks):
    a fielded unit outside them is a filler that will be sold (owner, 2026-11-30: "瑟提是一个挂件要卖掉的"), so nothing
    is made for it, nor with a component stuck on it. A utility item (``UTILITY_GROUPS``) is not made when one of its
    group is in hand or planned (``have``), nor for a holder the comp's effect rules leave it out for (``effect_reason``:
    the main carry, a resistance shred the comp's damage does not meet, an effect another unit's build has). A component
    on a unit makes its item on that unit. Pairs nobody is measured to want are not made (``spare``)."""
    from . import comps as comps_mod

    by_unit = {h["unit"]: (k, h) for k, h in enumerate(holders)}
    taken = (rules or {}).get("taken") or {}

    def ruled_out(item: str, uid: str) -> bool:
        return bool(utility_group(item)) and effect_reason(item, uid, rules, lk, taken) is not None
    options_cache: dict[str, list[Any]] = {}

    def holder_fit(item: str, unit: str | None, from_bench: bool) -> tuple[float, str, str | None]:
        """(fit, source, holder) of the best target holder that can take ``item`` (``unit``: only that one)."""
        if item not in options_cache:
            options_cache[item] = comps_mod._item_options(item, carriers, lk) if carriers else []
        best = (0.0, "", None)
        for fit, _core, ci, src, copies in options_cache[item]:
            uid = carriers[ci]["id"]
            if unit is not None and uid != unit:
                continue
            k_h = by_unit.get(uid)
            if k_h is None:
                continue
            h = k_h[1]
            room = h["room"] - (len(stuck(uid)) if from_bench else 0)
            if room <= 0 or h["made"][item] >= copies or ruled_out(item, uid):
                continue
            if fit > best[0]:
                best = (float(fit), src, uid)
        return best

    def unit_gain(item: str, unit: str | None, from_bench: bool) -> tuple[float, str | None, dict[str, Any] | None]:
        """(value, unit, who_gains row) of the fielded holder with room MetaTFT measures gaining most from ``item``."""
        rows = who_gains(item, ctx, top=8)
        for r in rows:
            h = (by_unit.get(r["unit"]) or (None, None))[1]
            if h is None or h["room"] - (len(stuck(h["unit"])) if from_bench else 0) <= 0:
                continue  # not one of the target's holders (a filler), or no slot left on it
            if ruled_out(item, h["unit"]):
                continue
            if (unit is None or r["unit"] == unit) and r.get("metatft") and r["value"] > 0:
                return float(r["value"]), r["unit"], r
        return 0.0, None, None

    def blocked(item: str) -> bool:
        g = utility_group(item)
        return bool(g and g in have)

    out: list[dict[str, Any]] = []
    while True:
        cands = []
        loose = [p for p in pool if p["used"] is None]
        bench = [p for p in loose if p["where"] == "bench"]
        for i, p in enumerate(bench):  # two on the bench: made there, handed to a holder or a fielded unit
            for q in bench[i + 1:]:
                item = lk.recipes.get(tuple(sorted((p["id"], q["id"]))))
                if not item or lk.match_kind(item) != "completed" or blocked(item):
                    continue
                fit, src, uid = holder_fit(item, None, True)
                gain, gunit, row = unit_gain(item, None, True) if uid is None else (0.0, None, None)
                if uid or gunit:
                    cands.append(((1 if uid else 0, fit, gain), p, q, item, uid or gunit, None, src if uid else "metatft", row))
        for s in loose:  # one on a unit: made there with one from the bench
            if s["where"] == "bench":
                continue
            for q in bench:
                item = lk.recipes.get(tuple(sorted((s["id"], q["id"]))))
                if not item or lk.match_kind(item) != "completed" or blocked(item):
                    continue
                fit, src, uid = holder_fit(item, s["on"], False)
                gain, gunit, row = unit_gain(item, s["on"], False) if uid is None else (0.0, None, None)
                if uid or gunit:
                    cands.append(((1 if uid else 0, fit, gain), s, q, item, uid or gunit, s["on"], src if uid else "metatft", row))
        if not cands:
            break
        cands.sort(key=lambda c: c[0], reverse=True)
        (_tier, fit, gain), p, q, item, unit, lands, src, row = cands[0]
        c1, c2 = take(p, "use"), take(q, "use")
        k_h = by_unit.get(unit)
        if k_h is not None:
            k_h[1]["room"] -= 1
            k_h[1]["made"][item] += 1
        name = lk.unit_name(unit)
        why = {"build": "它的出装里有", "tank": "坦克装给前排", "blitz": "这套阵容里它常带", "metatft": "它常带"}.get(src, "")
        if src == "metatft" and row is not None:
            why = _stat_text(row.get("metatft"))
        where = f"{name}身上有{c1['name']}，把装备栏的{c2['name']}拖上去" if lands else "两件都在装备栏"
        out.append({"item": item, "name": lk.item_name(item), "components": [c1, c2], "unit": unit, "unit_name": name, "lands_on": lands,
                    "fit": round(fit, 3) if src in ("build", "tank", "blitz") else None, "source": src, "utility": _utility_tag(item),
                    "text": f"合{lk.item_name(item)}（{c1['name']}+{c2['name']}）给{name}：{where}" + (f"；{why}" if why else "")})
        g = utility_group(item)
        if g:
            have[g] = {"item": item, "name": lk.item_name(item), "where": f"给{name}", "copy": None, "planned": True}
    return out


def _utility_tag(item_id: str) -> dict[str, Any] | None:
    """``{group, name}`` of a utility item (``UTILITY_GROUPS``: "重伤", "护甲击碎", "魔抗击碎"), None for other items."""
    g = utility_group(item_id)
    return {"group": g, "name": UTILITY_GROUPS[g][0]} if g else None


def _first_of_kind_rank(fit: float, item: str, unit: str, ctx: _Ctx) -> tuple[float, float, float]:
    """Which (item, side holder) a utility group's first item is: the holder's fit for it first (``comps._item_options``:
    1 x its role share in its own build, else the share of the comp's Blitz boards, else of the unit's MetaTFT games,
    with it), then the item's Blitz row in the target comp (average placement with it minus the comp's: lower is
    better; no row counts 0), then its MetaTFT gain on that unit (shrunk; no data counts 0). Lower sorts first."""
    row = ctx.comp_item(item)
    stat = ctx.gain(unit, item)
    return (-round(float(fit), 3), float(row["gain"]) if row else 0.0, float(stat["score"]) if stat else 0.0)


def _utility_options(groups: Iterable[str], carriers: Sequence[dict[str, Any]], lk: Lookup, ctx: _Ctx
                     ) -> list[tuple[tuple[float, float, float], str, str, int, float, str, int]]:
    """Shared (item, side holder) order for the build recommendation and the component plan."""
    from .comps import _item_options

    options = []
    for g in groups:
        for item in UTILITY_GROUPS[g][1]:
            if not lk.composition(item) or lk.item_kind(item) == "other":
                continue
            measured = set()
            for fit, _, ci, src, copies in _item_options(item, carriers, lk):
                if carriers[ci]["main"] or fit <= 0:
                    continue
                measured.add(ci)
                rank = _first_of_kind_rank(fit, item, carriers[ci]["id"], ctx)
                options.append((rank, g, item, ci, fit, src, copies))
            for ci, c in enumerate(carriers):
                if c["main"] or ci in measured:
                    continue
                # All three groups list their frontline aura last and a damage item first.
                damage, *_, aura = UTILITY_GROUPS[g][1]
                if g == "wound":
                    tags = [tag for iid in c["build"] for tag in getattr(lk.items.get(iid), "tags", ())]
                    if tags.count("Item.Equippable.Category.Attack") <= tags.count("Item.Equippable.Category.Magic"):
                        damage = "DA_Morellonomicon"
                order = 0 if c["tank"] and item == aura else 1 if not c["tank"] and item == damage else 2
                options.append(((0, order, ci), g, item, ci, 0.0, "role", 1))
    return sorted(options, key=lambda opt: opt[0])


def _fill_row(g: str, uid: str, item: str, replaces: str | None, ctx: _Ctx) -> dict[str, Any]:
    name = UTILITY_GROUPS[g][0]
    text = f"阵容里没有自带{name}的弈子，给{ctx.unit_name(uid)}补{ctx.item_name(item)}"
    if replaces:
        text += f"，替换{ctx.item_name(replaces)}"
    return {"group": g, "group_name": name, "unit": uid, "unit_name": ctx.unit_name(uid), "item": item, "item_name": ctx.item_name(item),
            "replaces": replaces, "replaces_name": ctx.item_name(replaces) if replaces else None, "tag": f"补{name}", "text": text}


def _utility_builds(comp: dict[str, Any], carriers: Sequence[dict[str, Any]], covered: set[str], lk: Lookup, ctx: _Ctx,
                    crafted: Sequence[dict[str, Any]] = (), suggested: Sequence[dict[str, Any]] = (),
                    rules: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    """Fill missing effects and order side builds. Only copies of the scoring builds are edited. A group whose effect the
    comp's damage does not meet is no missing effect (``group_ok``: no 护甲击碎 fill for a magic comp).

    A hand can restrict the carriers and choose different craftable items. An existing recommendation
    anywhere in the comp still suppresses a fill, even when its holder is currently unavailable.
    """
    listed = {utility_group(i) for c in comp["carriers"] for i in c["build"]}
    units = {u["id"] for u in comp["units"]}
    # not the comp's main tanks: their builds are by their own statistics (tanks.py, Ray 2026-12-07: 主坦肯定是优先带他胜率
    # 最高的那几件装备), a fill does not take one of those items' place
    stat_built = set(comp.get("main_tanks") or [])
    sides = [c for c in carriers if not c["main"] and c["id"] in units and c["id"] not in stat_built]
    side_ids = {c["id"] for c in sides}
    made = {r["utility"]["group"]: (r["unit"], r["item"]) for r in crafted if r.get("first_of_kind")}
    saved = {f["group"]: f for f in suggested if f["unit"] in side_ids}
    first = {c["id"]: {} for c in carriers}
    rest = {c["id"]: [] for c in carriers}
    for c in carriers:
        uid = c["id"]
        for item in c["build"]:
            g = utility_group(item)
            if uid in side_ids and g and g not in covered and g not in first[uid] and (
                    g not in made or made[g] == (uid, lk.base_item(item))):
                first[uid][g] = item
            else:
                rest[uid].append(item)

    fills = []
    for g in UTILITY_GROUPS:
        if g in covered or not sides or not group_ok(g, rules):
            continue
        prior = saved.get(g) or {}
        if g in made:
            uid, item = made[g]
            if g in first[uid]:
                continue
        elif g in listed:
            continue
        elif prior:
            uid, item = prior["unit"], prior["item"]
        else:
            options = _utility_options((g,), sides, lk, ctx)
            if not options:
                continue
            _, _, item, ci, _, _, _ = options[0]
            uid = sides[ci]["id"]
        tail = rest[uid]
        # If the hand makes a different variant of an existing effect, it takes that one's place.
        slot = next((idx for idx, i in enumerate(tail) if utility_group(i) == g), None)
        if slot is None and len(tail) + len(first[uid]) >= ITEM_SLOTS:
            # Placement minus comp average: the largest gain is the weakest item. Preserve earlier
            # slots on ties and reuse the candidate's measured replacement if the raw data is absent.
            measured = [(row["gain"], idx) for idx, i in enumerate(tail) if (row := ctx.comp_item(i))]
            slot = max(measured)[1] if measured else len(tail) - 1
            if not measured and prior.get("unit") == uid and prior.get("replaces") in tail:
                slot = max(idx for idx, i in enumerate(tail) if i == prior["replaces"])
        replaces = tail.pop(slot) if slot is not None else None
        first[uid][g] = item
        if g not in listed:
            fills.append(_fill_row(g, uid, item, replaces, ctx))

    # Within the leading utility slots use wound first, then the hand's craft order for the two resistance effects.
    order = dict.fromkeys(["wound", *made, *UTILITY_GROUPS])
    shown = {uid: [by_group[g] for g in order if g in by_group] + rest[uid] for uid, by_group in first.items()}
    return fills, shown


def utility_builds(comp: dict[str, Any], setdata: SetData | Lookup, bundle: dict[str, Any] | None = None,
                   blitz: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    """Candidate utility fills and shown builds by unit. The owner (2026-12-05): “副C、副T就是先做功能装”."""
    from .comps import _lk

    lk = _lk(setdata)
    covers = unit_utility(lk.setdata)
    covered = {g for u in comp["units"] for g in covers.get(u["id"], ())}
    ctx = _Ctx(None, lk.setdata, bundle, blitz, comp.get("blitz_id") or comp.get("metatft_id") or comp.get("id"))
    return _utility_builds(comp, comp["carriers"], covered, lk, ctx, rules=comp_rules(comp, lk))


def wound_fill(comp: dict[str, Any], setdata: SetData | Lookup, bundle: dict[str, Any] | None = None,
               blitz: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The wound recommendation alone, retained for callers of the original field."""
    fills, _ = utility_builds(comp, setdata, bundle, blitz)
    return next((f for f in fills if f["group"] == "wound"), None)


# ------------------------------------------------------------------ Spatula / Frying Pan: what to craft


def _emblem_row_value(row: dict[str, Any] | None, prior: float | None) -> float | None:
    """A Blitz emblem row as "placements better than an average item of this comp" (``comps.emblem_row_value``,
    the scale the comp score's emblem term judges a worse row on)."""
    from .comps import emblem_row_value

    return emblem_row_value(row, prior)


def _emblem_holder(item_id: str, trait: str, target: dict[str, Any] | None, ctx: _Ctx, lk: Any,
                   lands_on: str | None = None, ref: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Who should hold an emblem: ``lands_on`` when the recipe's other half sits on that unit, else the best of
    the target comp's units without the trait (the Blitz holder share of the emblem in the target comp first, then
    fielded, then MetaTFT gain). A fielded unit outside the comp is a filler (挂件, owner 2026-11-30) and is not
    named; without a target the units of ``ref`` (the comp the plan's holders come from), else my fielded units."""
    fielded = _fielded(ctx.board)
    comp_units = [u["id"] for u in (target or {}).get("units") or []]
    row = ((target or {}).get("emblem_stats") or {}).get(item_id) or {}
    blitz_share = {h["id"]: h for h in row.get("holders") or []}
    scope = [u["id"] for u in (target or ref or {}).get("units") or []] if (target or ref) else list(fielded)
    pool = [lands_on] if lands_on else list(dict.fromkeys(scope))
    out = []
    for uid in pool:
        u = fielded.get(uid) or {"id": uid, "star": None, "items": []}
        held = list(u.get("items") or [])
        native = trait in lk.unit_traits(uid)
        if not lands_on and (native or item_id in held or len(held) >= ITEM_SLOTS):
            continue
        stat = ctx.gain(uid, item_id)
        h = blitz_share.get(uid)
        entry = {"unit": uid, "name": ctx.unit_name(uid), "on_board": uid in fielded, "in_target": uid in comp_units,
                 "valid": not native, "blitz": {"pick_rate": h.get("pick_rate"), "avg_place": h.get("avg_place")} if h else None,
                 "metatft": stat, "value": _value(stat, False) if stat else None}
        if uid in fielded and not native:
            fit = emblem_fit(item_id, u, ctx.board, ctx.setdata)
            entry["board"] = {"now": fit["now"], "after": fit["after"], "activates": fit["activates"], "note": fit["note"]}
        parts = []
        if native:
            parts.append(f"{entry['name']}本来就有这个羁绊，纹章在它身上不加人数")
        if entry["in_target"]:
            parts.append("目标阵容的棋子" + ("" if entry["on_board"] else "（还没上场）"))
        if h:
            parts.append(f"Blitz 该阵容里 {(h.get('pick_rate') or 0):.0%} 的这枚纹章在它身上")
        if entry.get("board"):
            parts.append("场上 " + entry["board"]["note"])
        if stat:
            parts.append(_stat_text(stat))
        entry["text"] = "；".join(parts)
        out.append(entry)
    out.sort(key=lambda e: (not e["valid"], not e["in_target"], -((e["blitz"] or {}).get("pick_rate") or 0), not e["on_board"],
                            -(e["value"] or 0.0)))
    return out[0] if out else None


def _craft_option(base: dict[str, Any], item_id: str, partner: str, hand: dict[str, Any], comp: dict[str, Any] | None,
                  ctx: _Ctx, lk: Any, reserved: dict[str, str] | None = None, label: str = "目标阵容",
                  ref: dict[str, Any] | None = None) -> dict[str, Any]:
    """One recipe of a Spatula / Frying Pan, judged for ``comp`` (a ``comps`` candidate or None).

    ``reserved``: held copies (slot -> the base's name) an earlier card's "now" already uses: a recipe
    whose partner copies are all reserved is not makeable here (``shared_with`` names that base: one
    component makes one emblem). ``label``: how the texts call ``comp`` ("目标阵容", "该阵容")."""
    from . import comps as comps_mod

    reserved = reserved or {}
    copies = [c for c in (hand.get("components") or []) + (hand.get("bases") or [])
              if c["id"] == partner and c["slot"] != base["slot"] and not (base["on"] and c["on"])]
    free = [c for c in copies if c["slot"] not in reserved]
    copy = next((c for c in free if not c["on"]), None) or (free[0] if free else None)
    # every copy taken: the one an earlier card took (picked by the same rule), so "二选一" means that copy and
    # the emblem lands where it does on that card (one holder and one value for one emblem)
    taken = (next((c for c in copies if not c["on"]), None) or copies[0]) if copies and copy is None else None
    shared = reserved.get(taken["slot"]) if taken else None
    lands_on = base["on"] or (copy or taken or {}).get("on")
    kind = lk.item_kind(item_id)
    out: dict[str, Any] = {"item": item_id, "name": lk.item_name(item_id), "kind": "emblem" if kind == "emblem" else "neutral",
                           "partner": partner, "partner_name": lk.item_name(partner), "partner_held": copy is not None,
                           "partner_where": (copy or {}).get("where"), "partner_slot": (copy or {}).get("slot"), "shared_with": shared,
                           "lands_on": lands_on, "lands_on_name": lk.unit_name(lands_on) if lands_on else None}
    # the Spatula / Frying Pan or its other half sits on a unit outside the comp (a filler, sold later): the emblem
    # would land on that unit, so it is not made now there (owner, 2026-11-30: no item for a filler)
    scope = comp if comp is not None else ref
    units = {u.get("id") for u in (scope or {}).get("units") or [] if isinstance(u, dict)}
    out["lands_on_filler"] = bool(lands_on and units and lands_on not in units)
    if out["kind"] != "emblem":
        it = lk.items.get(item_id)
        first = next(iter(((it.desc.get("zh_cn") if it else "") or "").splitlines()), "")
        out.update(trait=None, in_target=False, tier_up=False, key=False, value=None,
                   text=f"{base['name']}+{out['partner_name']}→{out['name']}" + (f"：{first}" if first else "") +
                   f"（{ITEM_GROUP_NOTES['special']}）")
        return out
    trait = lk.emblems.get(item_id)
    info = comps_mod.emblem_info(comp, item_id, trait, lk) if comp else None
    up, effect = comps_mod.emblem_effect(trait, info) if info else (False, "")
    row = ((comp or {}).get("emblem_stats") or {}).get(item_id)
    holder = _emblem_holder(item_id, trait or "", comp, ctx, lk, lands_on, ref) if trait else None
    # one scale for every option: placements better than an average item (of the comp from its Blitz emblem
    # row, else of the holder from its MetaTFT rows: shrunk gain minus the unit's mean item gain)
    value, value_source = _emblem_row_value(row, (comp or {}).get("item_prior")), "blitz"
    if value is None and holder and holder.get("metatft"):
        stat = holder["metatft"]
        value, value_source = round(-(stat["score"] - stat["prior"]), 3), "metatft"
    out.update(trait=trait, trait_name=lk.trait_name(trait) if trait else None, in_target=info is not None, tier_up=up,
               key=bool(info and info["key"]), count=(info or {}).get("count"), breakpoints=(info or {}).get("breakpoints"),
               effect=effect, blitz=row, holder=holder, value=value if info is not None else None,
               value_source=value_source if info is not None and value is not None else None)
    parts = [f"{base['name']}+{out['partner_name']}→{out['name']}"]
    if info is not None:
        parts.append(f"{label}{effect}")
        if row:
            parts.append(f"Blitz 该阵容带它均名 {row['avg_place']:.2f}（阵容平均 {row['comp_avg']:.2f}，{row['games']} 局）")
    elif comp:
        parts.append(f"{label}不打{lk.trait_name(trait)}")
    if holder:
        parts.append(f"给{holder['name']}" + (f"（{holder['text']}）" if holder["text"] else ""))
    if not out["partner_held"] and shared:
        parts.append(f"{out['partner_name']}已算给上面的{shared}，和它二选一")
    elif not out["partner_held"]:
        parts.append(f"还差{out['partner_name']}")
    elif out["lands_on_filler"]:
        parts.append(f"{base['name'] if base['on'] else out['partner_name']}在{out['lands_on_name']}身上，它不在{label}里（挂件），"
                     "合成后纹章会落在它身上：先别合")
    elif lands_on and not base["on"]:
        parts.append(f"{out['partner_name']}在{out['lands_on_name']}身上，合成后纹章在它身上")
    out["text"] = "；".join(parts)
    return out


def _craft_rank(o: dict[str, Any]) -> tuple[Any, ...]:
    return (not o["in_target"], not o["tier_up"], -(o["value"] or 0.0), not o["partner_held"], o["name"])


def craft_advice(
    hand: dict[str, Any] | None,
    setdata: SetData,
    bundle: dict[str, Any] | None = None,
    blitz: dict[str, Any] | None = None,
    target: dict[str, Any] | None = None,
    others: Sequence[dict[str, Any]] = (),
    top: int = CRAFT_TOP,
    lead: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """What each Spatula / Frying Pan in hand should become ("有铲子或者有金锅锅应该合成什么").

    ``hand``: ``comps.hand_context``. ``target``: the target comp as a ``comps.candidates`` entry (a raw
    Blitz / MetaTFT comp is converted), None without one. ``others``: other candidates, best first (the
    comps block's ranking): the alternative if the target changes is the best option among the first
    ``CRAFT_ALT_COMPS`` of them, one per family and one per name, none with the target's family or name
    (a comp with the target's name is the target, as ``panel.rivals``). ``lead``: the target block's
    lead (``panel.target_view``): a suggested target that leads narrowly or is challenged is not settled,
    so a makeable emblem is held back ("目标未定，暂缓": an emblem cannot be taken apart).

    The cards share the components in hand: each card's ``now`` reserves its other half, and a later
    card whose recipe needs that copy shows it as taken (``shared_with``: one component makes one
    emblem); a base used as an earlier card's other half says so (``consumed_by``).

    Returns ``{available, target: {key, name} | None, wait, bases: [{id, name, where, on, on_name, slot,
    options: [{item, name, kind, partner, partner_name, partner_held, partner_where, partner_slot,
    shared_with, lands_on, lands_on_name, lands_on_filler, trait, trait_name, in_target, tier_up, key, count, breakpoints,
    effect, blitz, holder, value, value_source, text}], best, now, wait, consumed_by, advice, alternative:
    {comp: {key, name}, option} | None, instead: the main carry's build item ``now``'s other half would make
    instead (``component_plan``'s keep row, also said in ``advice``) | None}], neutral: [option] (crowns from two bases), emblems: [{item,
    name, trait, trait_name, where, on, on_name, in_target, effect, holder, text}] (emblems already in
    hand: who should hold them), components (``component_plan``: what the other components in hand become for the
    target: build now, keep, use up), note, missing, source}``. ``best``: the top option for the target;
    ``now``: the top one whose other half is free in hand and that the target uses (without a target:
    any). ``value``: placements better than an average item, of the target comp from its Blitz emblem
    row (``value_source`` "blitz"), else of the holder from MetaTFT (shrunk gain minus the unit's mean
    item gain, "metatft")."""
    from . import comps as comps_mod

    lk = comps_mod.Lookup(setdata)
    comp = comps_mod.as_candidate(target, lk) if target else None
    tid = (comp.get("blitz_id") or comp.get("metatft_id") or comp.get("id")) if comp else None
    ctx = _Ctx({"me": {"board": list((hand or {}).get("board") or [])}}, setdata, bundle, blitz, tid)
    missing = list((hand or {}).get("missing") or [])
    # whose units may be given items (owner, 2026-11-30: a fielded unit outside the target is a filler that will be
    # sold): the target's; without one, the first of the other comps (the comps block's ranking, best first: the
    # first recommendation card), said in ``missing``
    ref = comp if comp is not None else (comps_mod.as_candidate(others[0], lk) if others else None)
    if comp is None:
        missing.append("没有目标阵容：只列出每个纹章能合成什么" +
                       (f"；装备只推荐给排第一的推荐阵容「{ref.get('name')}」里的棋子" if ref is not None else ""))

    def same_name(c: dict[str, Any]) -> str:
        return "".join(str(c.get("name") or "").split())

    fams = {comp.get("family") or comp["key"]} if comp else set()
    names = {same_name(comp)} if comp else set()
    alt_pool = []
    for o in (comps_mod.as_candidate(x, lk) for x in others):
        if len(alt_pool) >= CRAFT_ALT_COMPS:
            break
        fam, n = o.get("family") or o["key"], same_name(o)
        if fam in fams or n in names:
            continue
        fams.add(fam)
        names.add(n)
        alt_pool.append(o)
    wait = None
    if comp is not None and isinstance(lead, dict) and lead.get("state") != "locked":
        ch = lead.get("challenger") or {}
        if lead.get("state") == "challenged" and ch.get("name"):
            wait = f"目标正被「{ch['name']}」挑战"
        elif lead.get("narrow"):
            wait = "目标领先不多"
    bases_out, neutral, seen_neutral = [], [], set()
    reserved: dict[str, str] = {}  # held copy slot -> the base whose "now" uses it
    alt_reserved: dict[str, str] = {}  # held copy slot -> the base whose alternative ("如果改玩…") uses it
    for b in (hand or {}).get("bases") or []:
        consumed = reserved.get(b["slot"])
        recipes = sorted({(item, next(x for x in pair if x != b["id"]) if pair[0] != pair[1] else b["id"])
                          for pair, item in lk.recipes.items() if b["id"] in pair})
        opts = []
        for item, partner in recipes:
            o = _craft_option(b, item, partner, hand or {}, comp, ctx, lk, reserved, ref=ref)
            if o["kind"] == "neutral":
                if o["partner_held"] and item not in seen_neutral and not consumed:
                    seen_neutral.add(item)
                    neutral.append(o)
                continue
            opts.append(o)
        opts.sort(key=_craft_rank)
        best = opts[0] if opts else None
        now = None if consumed else next((o for o in opts if o["partner_held"] and not o.get("lands_on_filler")
                                          and (comp is None or o["in_target"])), None)
        if consumed:
            advice = f"这个{b['name']}已算作上面{consumed}「现在合」的另一半：两个只能合一个"
        elif comp is None:
            makeable = [o for o in opts if o["partner_held"]]
            advice = ((f"{b['name']}能合：" + "、".join(f"{o['name']}（+{o['partner_name']}）" for o in makeable)) if makeable
                      else f"{b['name']}：手里没有能和它合成的散件")
        elif best is None or not best["in_target"]:
            advice = f"目标阵容不打{b['name']}能合出的任何纹章的羁绊：留着它，或看下面换阵容的建议"
        elif best["partner_held"] and not best.get("lands_on_filler"):
            advice = (f"目标未定，暂缓（{wait}，纹章合了拆不掉）：锁定目标或领先拉开后再合；按现在的目标是 {best['text']}"
                      if wait else f"现在合：{best['text']}")
        else:
            why = (f"合了会落在挂件{best['lands_on_name']}身上" if best["partner_held"] else
                   f"{best['partner_name']}已算给上面的{best['shared_with']}，二选一" if best.get("shared_with")
                   else f"还差{best['partner_name']}")
            advice = f"最适合目标阵容的是{best['name']}（{why}）"
            if now and wait:
                advice += f"；手里现在能合、目标阵容也用得上的是{now['name']}，但目标未定（{wait}），先别合"
            elif now:
                advice += f"；手里现在能合、目标阵容也用得上的是{now['name']}：{now['text']}"
            else:
                advice += "；手里的散件合不出目标阵容用得上的纹章，先留着"
        alternative = None
        taken = {**reserved, **alt_reserved}  # an earlier card's "now" or alternative already uses these copies
        for o_comp in alt_pool:
            cand = sorted((_craft_option(b, item, partner, hand or {}, o_comp, ctx, lk, taken, label="该阵容") for item, partner in recipes),
                          key=lambda o: (not o["in_target"], not o["partner_held"], not o["tier_up"], not o["key"], -(o["value"] or 0.0)))
            pick = next((o for o in cand if o["kind"] == "emblem" and o["in_target"]), None)
            if pick is None or (best is not None and pick["item"] == best["item"] and best["in_target"]):
                continue
            if alternative is None or (pick["partner_held"], pick["tier_up"]) > (alternative["option"]["partner_held"], alternative["option"]["tier_up"]):
                alternative = {"comp": {"key": o_comp["key"], "name": o_comp["name"]}, "option": pick,
                               "text": f"如果改玩{o_comp['name']}：{pick['text']}"}
        if now is not None and now.get("partner_slot"):
            reserved[now["partner_slot"]] = b["name"]
        if alternative is not None and alternative["option"].get("partner_slot"):
            alt_reserved.setdefault(alternative["option"]["partner_slot"], f"{b['name']}的备选")
        bases_out.append({k: b[k] for k in ("id", "name", "where", "on", "on_name", "slot")} |
                         {"options": opts[:top] if top else opts, "best": best, "now": now, "wait": wait if now is not None else None,
                          "consumed_by": consumed, "advice": advice, "alternative": alternative})
    emblems = []
    for e in (hand or {}).get("emblems") or []:
        info = comps_mod.emblem_info(comp, e["item"], e.get("trait"), lk) if comp else None
        holder = _emblem_holder(e["item"], e.get("trait") or "", comp, ctx, lk, None, ref) if e.get("trait") and not e.get("on") else None
        effect = comps_mod.emblem_effect(e["trait"], info)[1] if info else ""
        if e.get("on"):
            native = (e.get("trait") or "") in lk.unit_traits(e["on"])
            text = f"在{e['on_name']}身上" + ("：它本来就有这个羁绊，纹章不加人数（用拆卸器换给别人）" if native else "")
        else:
            text = f"在装备栏：给{holder['name']}（{holder['text']}）" if holder else "在装备栏：没有合适的棋子"
        if comp is not None:
            text += f"；目标阵容{effect}" if info else f"；目标阵容不打{e.get('trait_name')}"
        emblems.append({k: e.get(k) for k in ("item", "name", "trait", "trait_name", "where", "on", "on_name")} |
                       {"in_target": info is not None, "effect": effect, "holder": holder, "text": text})
    # the components the cards' "now" makes emblems with are theirs: the component plan does not use them again
    for_emblems = {b["now"]["partner_slot"]: (b["name"], b["now"]["name"]) for b in bases_out if b["now"] and b["now"].get("partner_slot")}
    plan = component_plan(hand, setdata, bundle, ref, blitz, for_emblems)
    for b in bases_out:  # the card says it too when its emblem's half would make the main carry's item now instead
        now = b.get("now") or {}
        i = next((k.get("instead") for k in plan["keep"] if k.get("instead") and k["component"]["slot"] == now.get("partner_slot")), None)
        b["instead"] = i
        if i:
            b["advice"] += (f"；或者不合纹章：{now.get('partner_name')}+{i['with']['name']}现在就能合{i['unit_name']}"
                            f"（{ROLE_NAMES.get(i['role'], i['role'])}）的{i['name']}，两个只能选一个")
    return {"available": bool(bases_out or emblems or plan["available"]), "target": {"key": comp["key"], "name": comp["name"]} if comp else None,
            "wait": wait, "bases": bases_out, "neutral": neutral, "emblems": emblems, "components": plan, "note": NOTE_CRAFT,
            "missing": missing, "source": ["blitz", "metatft", "setdata", "eog", "screen"]}


# ------------------------------------------------------------------ panel


def items_state(match: dict[str, Any] | None, setdata: SetData, bundle: dict[str, Any] | None, blitz: dict[str, Any] | None,
                target_comp_id: Any, components: Iterable[Any] | None = None, *, hand: dict[str, Any] | None = None,
                target_comp: dict[str, Any] | None = None, others: Sequence[dict[str, Any]] = (),
                lead: dict[str, Any] | None = None) -> dict[str, Any]:
    """The panel's item block: my carries with their next items, who should hold what the
    components make, opponents' items, component combines and carousel priority. With ``hand``
    (``comps.hand_context``) also ``craft`` (``craft_advice`` for ``target_comp``, the target as a
    ``comps`` candidate, ``others``, the other ranked candidates, and ``lead``, the target block's lead:
    an unsettled suggestion holds the craft back); else ``craft`` is None."""
    ctx = _Ctx(match, setdata, bundle, blitz, target_comp_id)
    carries = my_carries(ctx)
    for c in carries:
        c["held"] = held_check(c["unit"], c["items"], ctx)
        c["next"] = next_items(c["unit"], c["items"], ctx)
        c["bis_names"] = [ctx.item_name(i) for i in c["bis"]]
        c["full"] = len(c["items"]) >= ITEM_SLOTS
    opponents = opponent_items(ctx.match, setdata, carries)
    comps = list(components or [])
    combine = combine_options(comps, ctx) if comps else None
    target = None
    if ctx.blitz_comp or ctx.meta_comp:
        target = {"id": str(target_comp_id), "blitz_id": (ctx.blitz_comp or {}).get("id"), "metatft_id": (ctx.meta_comp or {}).get("id"),
                  "name": " · ".join(ctx.unit_name(i) if i in ctx.champs else (ctx.traits[i].name() if i in ctx.traits else i)
                                     for i in (ctx.blitz_comp or {}).get("name_ids") or [])}
    table = ctx.table or {}
    return {
        "available": bool(ctx.board or carries),
        "as_of": as_of(ctx.match),
        "target": target,
        "carries": carries,
        "opponents": opponents,
        "lobby": lobby_summary(opponents) if opponents else None,
        "combine": combine,
        "carousel": _carousel(ctx, comps),
        "craft": craft_advice(hand, setdata, bundle, blitz, target_comp, others, lead=lead) if hand is not None else None,
        "missing": ctx.missing,
        "method": {"value": "估计比该棋子平均多赢的名次 = −[先验 + (增益 − 先验) × 局数/(局数+"
                            f"{GAIN_SHRINK_GAMES})]，增益 = 带这件时的平均名次 − 棋子平均名次，先验 = 这个棋子各件成装的平均增益；"
                            f"攻略推荐再加 {BIS_BONUS}",
                   "min_games": GAIN_MIN_GAMES, "shrink_games": GAIN_SHRINK_GAMES, "bis_bonus": BIS_BONUS,
                   "note": "MetaTFT 统计的是终局时持有的装备：凑齐装备的本来就多是强势局，按棋子基线比较能减轻、不能消除这个偏差"},
        "sources": {"metatft": {"source": table.get("source"), "updated": table.get("updated")} if table else None,
                    "blitz": {"patch": ((blitz or {}).get("query") or {}).get("patch"), "fetched_at": (blitz or {}).get("fetched_at")} if blitz else None,
                    "boards": "eog"},
    }

"""Match OCR text against the closed vocabulary of augment names.

OCR output is noisy (one wrong glyph in a four-character name is common, e.g.
a traditional-form variant of a simplified character), so matching allows a
small, length-dependent number of edits. A wrapped card title may also match
a long, unambiguous prefix. Description substrings are never searched.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from rapidfuzz import process
from rapidfuzz.distance import Levenshtein

from .models import Augment

_KEEP = {"+"}
_TRAILING_NUMERAL = re.compile(r"[il1|]+(?=\+*$)")
_TRAILING_I = re.compile(r"i+(?=\+*$)")
_OCR_FORMS = str.maketrans("疊弒搖黃強ニ", "叠弑摇黄强二")
# The Chinese client wraps Annie's full title and the OCR drops the decorative
# characters in High Rolling. Keep these spellings local to their vocabulary entry.
_CARD_SPELLINGS = {"我看不到舞台": "举高点，提伯斯！我看不到舞台", "丶掷骰犭王人灬": "掷骰王人"}
_MIN_PREFIX = 8


def normalize(text: str) -> str:
    """Canonical form used on both sides of a comparison.

    NFKC folds full-width forms and roman-numeral code points (``Ⅱ`` -> ``II``);
    case is folded; everything except letters, digits and ``+`` is dropped; a
    trailing run of I / l / 1 / | (how OCR renders roman numerals) becomes the
    same number of ``i``.
    """
    folded = unicodedata.normalize("NFKC", text or "").casefold().translate(_OCR_FORMS)
    out: list[str] = []
    for ch in folded:
        if ch in _KEEP or ch == "|":
            out.append(ch)
            continue
        if unicodedata.category(ch)[0] in ("L", "N"):
            out.append(ch)
    joined = "".join(out)
    joined = _TRAILING_NUMERAL.sub(lambda m: "i" * len(m.group(0)), joined)
    return joined.replace("|", "")


def family_key(text: str) -> str:
    """What names of one family share: the normalized name without its trailing roman numeral (``星界赐福``,
    ``星界赐福 II`` and ``星界赐福 III``; ``成吨的属性`` and ``成吨的属性！`` normalize alike). ``X+`` is not ``X``'s:
    the ``+`` is read reliably."""
    return _TRAILING_I.sub("", normalize(text))


def allowed_edits(length: int) -> int:
    """How many character edits a name of this (normalized) length may be off by."""
    if length <= 2:
        return 0
    if length <= 5:
        return 1
    if length <= 10:
        return 2
    return min(4, length // 4)


@dataclass
class NameMatch:
    ids: list[str]  # augment ids sharing the matched name (usually one)
    score: float  # 0..100
    distance: int
    name: str  # normalized vocabulary entry that matched
    alternatives: list[str] = field(default_factory=list)  # ids of equally close other names

    @property
    def exact(self) -> bool:
        return self.distance == 0


class AugmentMatcher:
    def __init__(self, augments: Iterable[Augment], locales: Sequence[str] = ("zh_cn", "en_us"), min_len: int = 2) -> None:
        self.min_len = max(1, int(min_len))  # shortest query that may match (1 = allow exact one-character names)
        entries: dict[str, list[str]] = {}
        families: dict[str, list[str]] = {}
        self._tiers: dict[str, str | None] = {}
        self._keys: dict[str, set[str]] = {}
        card_names: set[str] = set()
        for aug in augments:
            self._tiers[aug.id] = getattr(aug, "tier", None)
            for locale in locales:
                name = aug.names.get(locale, "")
                norm = normalize(name)
                if not norm:
                    continue
                variants = [norm]
                if isinstance(aug, Augment) and locale == "zh_cn" and name in _CARD_SPELLINGS:
                    variants.append(normalize(_CARD_SPELLINGS[name]))
                for variant in variants:
                    if isinstance(aug, Augment):
                        card_names.add(variant)
                    ids = entries.setdefault(variant, [])
                    if aug.id not in ids:
                        ids.append(aug.id)
                key = family_key(name)
                if len(key) >= 2:
                    self._keys.setdefault(aug.id, set()).add(key)
                    fam = families.setdefault(key, [])
                    if aug.id not in fam:
                        fam.append(aug.id)
        self._entries = entries
        self._names = list(entries)
        self._families = families
        self._numbered = {family_key(n) for n in entries if _TRAILING_I.search(n)}
        self._by_pluses: dict[int, list[str]] = {}
        self._prefixes: dict[str, str | None] = {}
        for name, ids in entries.items():
            self._by_pluses.setdefault(len(name) - len(name.rstrip("+")), []).append(name)
            if name in card_names:
                for end in range(_MIN_PREFIX, len(name)):
                    prefix = name[:end]
                    self._prefixes[prefix] = name if prefix not in self._prefixes and len(ids) == 1 else None
        self._card_names = card_names

    def numeral_at_tier(self, text: str, tier: str) -> str | None:
        """Resolve a damaged terminal numeral only for an exact stem and a unique id of the measured tier."""
        query = normalize(text)
        if not _TRAILING_I.search(query):
            return None
        stem = _TRAILING_I.sub("", query)
        if stem not in self._numbered:
            return None
        ids = [i for i in self._families.get(stem, ()) if self.tier(i) == tier]
        return ids[0] if len(ids) == 1 else None

    def __len__(self) -> int:
        return len(self._names)

    def tier(self, aug_id: str) -> str | None:
        """The entry's tier (augments: silver / gold / prismatic), None when it has none or is unknown."""
        return self._tiers.get(aug_id)

    def family(self, aug_id: str) -> list[str]:
        """Ids whose name differs from this one's at most by a trailing roman numeral (``family_key``), itself
        included: the names an OCR misreading of the numeral turns into each other."""
        out: list[str] = []
        for key in sorted(self._keys.get(aug_id, ())):
            out.extend(i for i in self._families.get(key, ()) if i not in out)
        return out or ([aug_id] if aug_id in self._tiers else [])

    def score(self, text: str, aug_id: str) -> tuple[float, int]:
        """(score 0..100, edits) of ``text`` against the nearest of ``aug_id``'s names, as ``match`` scores a hit."""
        query = normalize(text)
        best: tuple[float, int] = (0.0, max(1, len(query)))
        for name, ids in self._entries.items():
            if aug_id not in ids:
                continue
            dist = int(Levenshtein.distance(query, name))
            sc = 100.0 * (1.0 - dist / max(len(query), len(name), 1))
            if sc > best[0] or (sc == best[0] and dist < best[1]):
                best = (sc, dist)
        return best

    def match(self, text: str) -> NameMatch | None:
        query = normalize(text)
        if len(query) < self.min_len or not self._names:
            return None
        if query in self._entries:
            return NameMatch(ids=list(self._entries[query]), score=100.0, distance=0, name=query)
        names = self._by_pluses.get(len(query) - len(query.rstrip("+")), [])
        if query in self._prefixes:
            name = self._prefixes[query]
            if name is None or name not in names:
                return None
            return NameMatch(list(self._entries[name]), 100 * len(query) / len(name), len(name) - len(query), name)
        budget = allowed_edits(len(query))
        if budget == 0:
            return None
        hits = process.extract(
            query, names, scorer=Levenshtein.distance, score_cutoff=budget, limit=4
        )
        if not hits:
            return None
        hits = sorted(hits, key=lambda h: h[1])
        best_name, best_dist, _ = hits[0]
        if best_name in self._card_names and best_name.startswith(query) and best_name[len(query):].strip("i"):
            return None  # only the long, unique card-title prefixes above qualify
        if best_dist > allowed_edits(len(best_name)):
            # the vocabulary entry itself is too short to tolerate this many edits
            return None
        ids = list(self._entries[best_name])
        alternatives: list[str] = []
        for name, dist, _ in hits[1:]:
            if dist == best_dist:
                alternatives.extend(i for i in self._entries[name] if i not in ids and i not in alternatives)
        score = 100.0 * (1.0 - best_dist / max(len(query), len(best_name)))
        return NameMatch(ids=ids, score=score, distance=int(best_dist), name=best_name, alternatives=alternatives)

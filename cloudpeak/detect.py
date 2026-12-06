"""Notice an augment-selection screen from OCR lines.

This module only answers one question: "are several augment NAMES lined up
side by side on screen right now, and which ones?". It never looks at the
board, the shop, gold, items, health or opponents.

``find_offer`` is stateless (one frame in, one optional Offer out).
``OfferTracker`` debounces across frames and reports open / change / close.
``OfferSlots`` (kept by the tracker) follows the three cards separately, so a
single-card reroll stays the same offer and each slot counts its own rerolls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from rapidfuzz.distance import Levenshtein

from .econ import next_round, parse_stage
from .matcher import AugmentMatcher, allowed_edits, family_key, normalize
from .models import AugmentMatch, Offer, OcrLine

STRONG_SCORE = 95.0
# Rerolls each card has in one selection (Set 19 PBE). Each card has its own button. Seen on
# logs/frames/20261121-025200/offer-01..05 (3-2, 2026-11-21): at open all three buttons show "2";
# a card rerolled once shows the icon without a digit; the third card, rerolled twice, has a
# greyed-out button. The 4-2 offer of the same game (logs/frames/20261121-025837/offer-01..03)
# opened with "2" on all three as well. Not confirmed from patch notes (searched 2026-11-24, none
# found for this set); augments or encounters that grant extra rerolls are not modelled.
REROLLS_PER_SLOT = 2
# A close followed by an open showing one of the same cards within this many seconds is the same
# selection flickering (2026-11-21 4-2: closed at 03:01:03, reopened unchanged at 03:01:04, closed
# for good at 03:01:07; logs/timeline/live-20261121-025837.jsonl). Augment rounds are minutes apart.
REOPEN_S = 6.0
# Besides that, the selection is the same one when it reopens with one of its cards while the HUD
# stage is at most one planning round past the stage known when it opened: hiding the cards to look
# at the board can take longer than REOPEN_S, and an unpicked selection ends with its planning round.


@dataclass
class _Candidate:
    line: OcrLine
    match: AugmentMatch
    exact: bool


def _to_candidate(line: OcrLine, matcher: AugmentMatcher) -> _Candidate | None:
    hit = matcher.match(line.text)
    if hit is None:
        return None
    alternatives = list(hit.ids[1:]) + list(hit.alternatives)
    return _Candidate(
        line=line,
        match=AugmentMatch(
            augment_id=hit.ids[0],
            score=round(hit.score, 1),
            ocr_text=line.text,
            box=line.box,
            alternatives=alternatives,
        ),
        exact=hit.exact,
    )


def _rows(cands: list[_Candidate], tol_px: float) -> list[list[_Candidate]]:
    """Cluster candidates whose vertical centres lie within ``tol_px`` of the row mean."""
    rows: list[list[_Candidate]] = []
    for cand in sorted(cands, key=lambda c: c.line.cy):
        if rows:
            row = rows[-1]
            mean = sum(c.line.cy for c in row) / len(row)
            if abs(cand.line.cy - mean) <= tol_px:
                row.append(cand)
                continue
        rows.append([cand])
    return rows


def _spread(row: list[_Candidate], min_dx: float) -> list[_Candidate]:
    """Keep candidates that are at least ``min_dx`` apart horizontally (one per card).

    When two are closer than that, the better-scoring one stays.
    """
    kept: list[_Candidate] = []
    for cand in sorted(row, key=lambda c: c.line.cx):
        if kept and cand.line.cx - kept[-1].line.cx < min_dx:
            if cand.match.score > kept[-1].match.score:
                kept[-1] = cand
            continue
        kept.append(cand)
    return kept


def find_offer(
    lines: Sequence[OcrLine],
    matcher: AugmentMatcher,
    frame_w: int,
    frame_h: int,
    *,
    min_options: int = 2,
    row_tolerance: float = 0.035,
    min_spacing: float = 0.08,
) -> Offer | None:
    """Return the offer visible in this frame, or None.

    An offer is a horizontal row of at least ``min_options`` text lines that
    each match an augment name. A row of exactly two is accepted only when both
    are exact matches. Other text on the same row with a similar glyph height
    and card-like spacing is reported as an unrecognised option (``augment_id``
    empty), which is what a brand-new augment missing from the static data
    looks like.
    """
    cands = [c for c in (_to_candidate(line, matcher) for line in lines) if c is not None]
    if len(cands) < min_options:
        return None
    tol_px = row_tolerance * frame_h
    min_dx = min_spacing * frame_w

    best: list[_Candidate] | None = None
    for row in _rows(cands, tol_px):
        row = _spread(row, min_dx)
        if len(row) < min_options:
            continue
        if len(row) < 3 and not all(c.exact for c in row):
            continue
        if len({c.match.augment_id for c in row}) < len(row):
            continue  # the same name twice on one row is not an offer
        key = (len(row), sum(c.match.score for c in row))
        if best is None or key > (len(best), sum(c.match.score for c in best)):
            best = row
    if best is None:
        return None

    options = [c.match for c in best]
    if len(options) == 3:
        # All three slots are occupied. A player notification alongside the
        # titles (e.g. a level-up) cannot be a fourth card.
        return Offer(options=options)
    row_cy = sum(c.line.cy for c in best) / len(best)
    row_h = sum(c.line.height for c in best) / len(best)
    # Three evenly spaced titles are centred on the frame. With two recognised,
    # their missing neighbour is known even when the middle card is the unknown.
    missing_cx = 1.5 * frame_w - sum(c.line.cx for c in best) if len(best) == 2 else None
    matched_lines = {id(c.line) for c in best}
    for line in lines:
        if id(line) in matched_lines:
            continue
        if missing_cx is not None and abs(line.cx - missing_cx) > min_dx:
            continue
        if abs(line.cy - row_cy) > tol_px:
            continue
        if row_h <= 0 or not (0.65 <= line.height / row_h <= 1.5):
            continue
        if any(abs(line.cx - (m.box[0] + m.box[2]) / 2.0) < min_dx for m in options):
            continue
        if len(line.text.strip()) < 2:
            continue
        options.append(AugmentMatch(augment_id="", score=0.0, ocr_text=line.text, box=line.box))
    options.sort(key=lambda m: m.box[0])
    return Offer(options=options)


def _one_tier(tiers: Sequence[str | None]) -> str | None:
    """The tier ``tiers`` agree on: all that are known, or at least two of them and more than any other."""
    known = [t for t in tiers if t]
    if not known:
        return None
    ranked = sorted({t: known.count(t) for t in known}.items(), key=lambda kv: -kv[1])
    if len(ranked) == 1:
        return ranked[0][0]
    if ranked[0][1] >= 2 and ranked[0][1] > ranked[1][1]:
        return ranked[0][0]
    return None


def offer_tier(offer: Offer, card_tiers: Sequence[str | None], matcher: AugmentMatcher) -> tuple[str | None, str | None]:
    """The tier of a selection, whose cards all share one: (tier, "screen" | "names" | None).

    From the colours the cards' glyphs are drawn in (``card_tiers``, one per option, None where not
    measured: ``vision.offer_card_tier``); without any, from the set data's tiers of the names read whose
    family (``AugmentMatcher.family``: the name with another roman numeral) is all of one tier, so that
    the numeral read does not decide it."""
    tier = _one_tier(card_tiers)
    if tier is not None:
        return tier, "screen"
    named = []
    for m in offer.options:
        if not m.augment_id:
            continue
        tiers = {matcher.tier(i) for i in matcher.family(m.augment_id)}
        if len(tiers) == 1:
            named.append(tiers.pop())
    tier = _one_tier(named)
    return (tier, "names") if tier is not None else (None, None)


def settle_tier(offer: Offer, card_tiers: Sequence[str | None], matcher: AugmentMatcher) -> Offer:
    """Hold every card of ``offer`` to the selection's one tier (``offer_tier``): a card read as a name of
    another tier becomes the name of its family with that tier (the OCR reads the "II" of "星界赐福 II" as
    "ⅡI" now and then, an exact "星界赐福 III"; "成吨的属性！" normalizes to the gold one's name). Its score is
    then the reading's against the name chosen. Sets ``offer.tier`` and ``offer.tier_source``."""
    tier, source = offer_tier(offer, card_tiers, matcher)
    offer.tier, offer.tier_source = tier, source
    if tier is None:
        return offer
    for n, m in enumerate(offer.options):
        if not m.augment_id:
            # A repeated III can exceed the edit budget for every member. Only
            # restore it with a measured colour and an unambiguous family stem.
            restored = matcher.numeral_at_tier(m.ocr_text, tier) if source == "screen" else None
            if restored:
                score, _ = matcher.score(m.ocr_text, restored)
                offer.options[n] = AugmentMatch(restored, round(score, 1), m.ocr_text, m.box)
            continue
        if matcher.tier(m.augment_id) in (tier, None):
            continue
        fits = [i for i in matcher.family(m.augment_id) if matcher.tier(i) == tier]
        if not fits:
            continue
        scored = sorted(((matcher.score(m.ocr_text, i), k, i) for k, i in enumerate(fits)), key=lambda x: (-x[0][0], x[1]))
        (score, _), _, aug_id = scored[0]
        others = [i for i in [m.augment_id, *m.alternatives] if i != aug_id]
        offer.options[n] = AugmentMatch(augment_id=aug_id, score=round(score, 1), ocr_text=m.ocr_text, box=m.box, alternatives=others)
    return offer


def is_strong(offer: Offer) -> bool:
    """Three or more recognised options, all near-exact: trustworthy from a single frame."""
    known = [m for m in offer.options if m.augment_id]
    return len(known) >= 3 and all(m.score >= STRONG_SCORE for m in known)


def _token(m: AugmentMatch) -> str:
    """What a card shows: its augment id, or its OCR text when the name was not recognised."""
    return m.augment_id or ("?" + "".join(m.ocr_text.split()))


def _cx(m: AugmentMatch) -> float:
    return (m.box[0] + m.box[2]) / 2.0


def _part_of(reading: str, name: str) -> bool:
    """``reading`` is a piece of ``name`` (the rest under the cursor or a tooltip), read with the
    matcher's tolerance for its length: some run of ``name``'s characters is within that many edits."""
    r, n = normalize(reading), normalize(name)
    if not r or not n:
        return False
    budget = allowed_edits(len(r))
    return any(Levenshtein.distance(r, n[i:j]) <= budget for i in range(len(n)) for j in range(i + 1, len(n) + 1))


@dataclass
class Slot:
    """One card position of a selection screen, left to right."""

    index: int
    augment_id: str  # "" when the current name is not recognised
    ocr_text: str
    cx: float  # horizontal centre of the card name, frame pixels
    shown: list[str] = field(default_factory=list)  # every card this slot showed, oldest first (tokens)
    rerolls: int = 0  # changes seen in this slot (each confirmed change = one reroll); the lower end
    # rerolls that may or may not have happened: a counted unrecognised reading ("??" in shown) followed by
    # another known card was a card the matcher does not know (two rerolls) or text over the name (one)
    unsure: int = 0

    @property
    def rerolls_left(self) -> int:
        """Rerolls left at the lenient end: over-counting would advise against a reroll the button still has."""
        return max(0, REROLLS_PER_SLOT - self.rerolls)

    @property
    def rerolls_left_min(self) -> int:
        return max(0, REROLLS_PER_SLOT - self.rerolls - self.unsure)

    def to_dict(self) -> dict[str, Any]:
        note = "按画面变化推算（每张卡 2 次），按钮上的数字没有读"
        if self.rerolls_left_min < self.rerolls_left:
            note += (f"；可能还剩 {self.rerolls_left} 次，也可能只剩 {self.rerolls_left_min} 次"
                     "（有一次认不出的读数分不清是刷出的新卡还是挡住名字的文字）")
        return {
            "slot": self.index,
            "id": self.augment_id,
            "ocr_text": self.ocr_text,
            "shown": list(self.shown),
            "rerolls": self.rerolls,
            "rerolls_max": self.rerolls + self.unsure,
            "rerolls_left": self.rerolls_left,
            "rerolls_left_min": self.rerolls_left_min,
            "rerolls_note": note,
        }


class OfferSlots:
    """The cards of one augment selection followed per slot, across single-card rerolls.

    ``apply`` matches each detected card to the slot whose name centre is nearest (the
    cards do not move when one is rerolled) and counts a reroll in every slot whose card
    changed. Two unrecognised readings in a row are not counted: OCR noise on a name the
    static data does not know must not look like a reroll.
    """

    def __init__(self, offer_id: int, offer: Offer, ts: float, stage: str | None = None) -> None:
        self.offer_id = offer_id
        self.opened_at = ts
        self.updated_at = ts
        self.stage = stage  # the HUD stage known when it opened (may be the round before)
        self.slots: list[Slot] = []
        for m in sorted(offer.options, key=_cx):
            self._add(m)

    def _add(self, m: AugmentMatch) -> Slot:
        slot = Slot(index=len(self.slots), augment_id=m.augment_id, ocr_text=m.ocr_text, cx=_cx(m), shown=[_token(m)])
        self.slots.append(slot)
        return slot

    def _tolerance(self) -> float:
        """Half the smallest gap between slot centres: farther than that is another card."""
        xs = sorted(s.cx for s in self.slots)
        gaps = [b - a for a, b in zip(xs, xs[1:]) if b > a]
        return min(gaps) / 2.0 if gaps else float("inf")

    def apply(self, offer: Offer, ts: float) -> list[int]:
        """Take a newly confirmed reading of the same screen. Returns the slots whose card changed."""
        self.updated_at = ts
        tol = self._tolerance()
        pairs = sorted(
            (abs(_cx(m) - s.cx), i, s.index) for i, m in enumerate(offer.options) for s in self.slots
        )
        used_opt: set[int] = set()
        used_slot: set[int] = set()
        assigned: dict[int, AugmentMatch] = {}
        for dist, i, j in pairs:
            if i in used_opt or j in used_slot or dist > tol:
                continue
            used_opt.add(i)
            used_slot.add(j)
            assigned[j] = offer.options[i]
        for i, m in enumerate(offer.options):
            if i not in used_opt:  # a card the first reading missed
                assigned[self._add(m).index] = m
        if len(self.slots) > 1 and any(a.cx > b.cx for a, b in zip(self.slots, self.slots[1:])):
            self.slots.sort(key=lambda s: s.cx)
            remap = {}
            for n, s in enumerate(self.slots):
                remap[s.index] = n
                s.index = n
            assigned = {remap[j]: m for j, m in assigned.items()}
        changed: list[int] = []
        moved = {j for j, m in assigned.items() if m.augment_id and _token(m) != self.slots[j].shown[-1]}
        for j, m in sorted(assigned.items()):
            slot = self.slots[j]
            new = _token(m)
            if new == slot.shown[-1]:
                continue
            if not slot.augment_id:
                if m.augment_id and len(slot.shown) > 1:  # unrecognised since a counted reroll
                    if new == slot.shown[-2]:
                        # the card it showed before is back: its name was hidden, not rerolled
                        # (a rerolled-away card does not come back, see augments_state's pool)
                        slot.shown.pop()
                        slot.rerolls = max(0, slot.rerolls - 1)
                        slot.augment_id, slot.ocr_text = m.augment_id, m.ocr_text
                        continue
                    if not _part_of(slot.ocr_text, m.ocr_text):
                        # the unrecognised reading was not a piece or misread of this name: a card the matcher
                        # does not know and another reroll, or text over the old name (its count stands for
                        # this reroll): one more maybe, and that reading maybe not a card
                        slot.unsure += 1
                        slot.shown[-1] = "?" + slot.shown[-1]
                        changed.append(j)
                        slot.shown.append(new)
                        slot.augment_id, slot.ocr_text = m.augment_id, m.ocr_text
                        continue
                # the name was not recognised before: a better reading of the same card, not a reroll
                slot.shown[-1] = new
                slot.augment_id, slot.ocr_text = m.augment_id, m.ocr_text
                continue
            if not m.augment_id and (moved - {j} or _part_of(m.ocr_text, slot.ocr_text)):
                # a known card unreadable in a frame where another card changed (later frames decide),
                # or read in part (the rest of its name hidden): the same card
                continue
            if m.augment_id and family_key(m.ocr_text) == family_key(slot.ocr_text):
                # the same name with another roman numeral (the OCR reads "星界赐福 II" as "ⅡI" now and then): one card
                # read two ways, not a reroll - the names of one family are of different tiers, and a reroll keeps the tier
                slot.shown[-1] = new
                slot.augment_id, slot.ocr_text = m.augment_id, m.ocr_text
                continue
            slot.rerolls += 1
            changed.append(j)
            slot.shown.append(new)
            slot.augment_id, slot.ocr_text = m.augment_id, m.ocr_text
        return changed

    def ids(self) -> list[str]:
        return [s.augment_id for s in self.slots]

    def seen(self) -> list[str]:
        """Every recognised augment this selection showed, in any slot."""
        out: list[str] = []
        for s in self.slots:
            for t in s.shown:
                if not t.startswith("?") and t not in out:
                    out.append(t)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "offer_id": self.offer_id,
            "opened_at": self.opened_at,
            "updated_at": self.updated_at,
            "rerolls_per_slot": REROLLS_PER_SLOT,
            "slots": [s.to_dict() for s in self.slots],
        }


class OfferTracker:
    """Debounce per-frame detections into open / change / close events.

    Besides the whole-offer events it keeps ``slots`` (an ``OfferSlots``) for the open
    selection: ``offer_id`` stays the same across single-card rerolls and across a brief
    close-and-reopen of the same cards (``reopen_s``)."""

    def __init__(self, confirm_frames: int = 2, release_s: float = 2.5, reopen_s: float = REOPEN_S) -> None:
        self.confirm_frames = max(1, int(confirm_frames))
        self.release_s = float(release_s)
        self.reopen_s = float(reopen_s)
        self.active: Offer | None = None
        self.active_since: float | None = None
        self.last_closed: Offer | None = None
        self.last_closed_at: float | None = None
        self.last_closed_seq = 0
        self.seq = 0
        self.offer_id = 0  # one per selection screen (opening time in ms); seq counts every confirmed change
        self.slots: OfferSlots | None = None  # the open selection, per slot
        self.last_slots: OfferSlots | None = None  # the last closed selection
        self._pending: Offer | None = None
        self._pending_challenged: tuple[str, ...] = ()
        self._pending_count = 0
        self._last_seen: float | None = None

    @staticmethod
    def _known(offer: Offer) -> set[str]:
        return {m.augment_id for m in offer.options if m.augment_id}

    def _challenged(self, offer: Offer) -> tuple[str, ...]:
        """Unrecognised readings at a slot that shows a recognised card: a reroll to a card the
        matcher does not know (or a misread), not a hidden name. A piece of that card's name (the
        rest under the cursor or a tooltip) is not one. Slot index + reading, per reading."""
        slots = self.slots
        if slots is None or not slots.slots:
            return ()
        tol = slots._tolerance()
        out = []
        for m in offer.options:
            if m.augment_id:
                continue
            near = min(slots.slots, key=lambda sl: abs(_cx(m) - sl.cx))
            if abs(_cx(m) - near.cx) <= tol and near.augment_id and not _part_of(m.ocr_text, near.ocr_text):
                out.append(f"{near.index}{_token(m)}")
        return tuple(out)

    @staticmethod
    def _same_round(last: OfferSlots, stage: str | None) -> bool:
        a, b = parse_stage(last.stage), parse_stage(stage)
        return a is not None and b is not None and a <= b <= next_round(a)

    def snapshot(self) -> dict[str, Any] | None:
        """The selection to advise on now: the open one, else the last closed one.

        {"state": "active"|"closed", "seq", "offer_id", "offer": Offer, "since"|"closed_at",
        "slots": [Slot.to_dict()]} - everything but ``offer`` is JSON-friendly."""
        if self.active is not None:
            return {
                "state": "active",
                "seq": self.seq,
                "offer_id": self.slots.offer_id if self.slots else None,
                "offer": self.active,
                "since": self.active_since,
                "slots": [s.to_dict() for s in self.slots.slots] if self.slots else None,
            }
        if self.last_closed is not None:
            return {
                "state": "closed",
                "seq": self.last_closed_seq,
                "offer_id": self.last_slots.offer_id if self.last_slots else None,
                "offer": self.last_closed,
                "closed_at": self.last_closed_at,
                "slots": [s.to_dict() for s in self.last_slots.slots] if self.last_slots else None,
            }
        return None

    def _slot_fields(self, rerolled: list[int], resumed: bool = False) -> dict[str, Any]:
        slots = self.slots
        return {
            "offer_id": slots.offer_id if slots else None,
            "slots": [s.to_dict() for s in slots.slots] if slots else [],
            "rerolled": rerolled,
            "resumed": resumed,
        }

    def update(self, offer: Offer | None, ts: float, stage: str | None = None) -> dict[str, Any] | None:
        """Feed one frame's result. Returns an event dict when something changed, else None.

        ``stage``: the HUD stage known now (None when not fresh); it lets a selection hidden for
        longer than ``reopen_s`` resume within its planning round.

        Events: {"type": "offer_open" | "offer_change" | "offer_close", "seq": int, "offer": Offer,
        "offer_id": int, "slots": [Slot.to_dict()], "rerolled": [slot index], "resumed": bool}.
        ``rerolled`` lists the slots whose card changed in this event; ``resumed`` marks an open
        that continues the selection closed less than ``reopen_s`` ago, or in its planning round
        (same ``offer_id``).
        """
        if offer is None:
            self._pending = None
            self._pending_count = 0
            if self.active is not None and self._last_seen is not None and ts - self._last_seen >= self.release_s:
                closed = self.active
                self.last_closed = closed
                self.last_closed_at = ts
                self.last_closed_seq = self.seq
                self.active = None
                self.active_since = None
                event = {"type": "offer_close", "seq": self.seq, "offer": closed, **self._slot_fields([])}
                self.last_slots, self.slots = self.slots, None
                return event
            return None

        challenged = self._challenged(offer) if self.active is not None else ()
        if self.active is not None:
            new, cur = self._known(offer), self._known(self.active)
            if new and new <= cur and not challenged:
                # same screen, possibly with one name hidden by a tooltip or the cursor
                self._last_seen = ts
                self._pending = None
                self._pending_count = 0
                return None

        if self._pending is not None and offer.key == self._pending.key and challenged == self._pending_challenged:
            self._pending_count += 1
        else:
            self._pending = offer
            self._pending_challenged = challenged
            self._pending_count = 1

        if self._pending_count >= self.confirm_frames or is_strong(offer):
            event_type = "offer_open" if self.active is None else "offer_change"
            self.seq += 1
            self.active = offer
            resumed = False
            rerolled: list[int] = []
            if event_type == "offer_open":
                self.active_since = ts
                last = self.last_slots
                if (
                    last is not None
                    and self.last_closed_at is not None
                    and (ts - self.last_closed_at <= self.reopen_s or self._same_round(last, stage))
                    and set(last.ids()) & self._known(offer)
                ):
                    self.slots, resumed = last, True  # the same selection flickered closed, or was hidden
                    rerolled = self.slots.apply(offer, ts)
                else:
                    # milliseconds of the opening frame: unique across live restarts within a game
                    # (the 2026-11-21 game was watched by two sessions), still increasing
                    self.offer_id = max(self.offer_id + 1, int(ts * 1000))
                    self.slots = OfferSlots(self.offer_id, offer, ts, stage)
            elif self.slots is not None:
                rerolled = self.slots.apply(offer, ts)
            self._last_seen = ts
            self._pending = None
            self._pending_count = 0
            return {"type": event_type, "seq": self.seq, "offer": offer, **self._slot_fields(rerolled, resumed)}

        if self.active is not None:
            # something augment-like is still on screen; do not let the current offer time out
            self._last_seen = ts
        return None

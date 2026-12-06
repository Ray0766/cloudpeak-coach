"""Read the HUD numbers and the shop from a frame: stage, gold, level, XP, own HP, shop,
win/loss streak, shop odds and the other players' HP.

Everything here is text on the standard 16:9 HUD of the standalone client,
read with the same OCR engine and assigned to a field by where it sits
(fractions of the frame). Positions were measured on real 1080p/4K frames of
the zh_CN client (Set 19 PBE). The board itself (own units, stars, items) has
no text and is not read here.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Iterable

import numpy as np

from .matcher import AugmentMatcher
from .models import Champion, OcrLine
from .ocr import OcrEngine
from .pool import SHOP_ODDS

TOP_ROI = (0.33, 0.0, 0.50, 0.045)
BOTTOM_ROI = (0.15, 0.80, 0.86, 1.0)
RIGHT_ROI = (0.86, 0.08, 1.0, 0.86)
GOLD_ROI = (0.524, 0.805, 0.575, 0.858)  # retried alone, upscaled, when the band read misses it
LEVEL_ROI = (0.165, 0.805, 0.238, 0.858)  # the level badge without the XP numbers (from x 0.240), retried the same way
# The coin icon left of the gold digits. When a tooltip or popup covers it, the gold is not on
# screen and whatever OCR finds there belongs to the popup. The icon is found by template
# matching inside a small window (robust to brightness and to a popup edge brushing past).
# The template is the client's own coin silhouette (vision.HUD_ICONS["coins"], fetched by setup /
# `icons sync` into data/ext/icons/hud, never in the repository) shrunk to the coin's width on a
# 1080p screen, on black (``coin_template``).
GOLD_COIN_WINDOW = (0.500, 0.808, 0.545, 0.860)
GOLD_COIN_PX = 17  # the coin's width at 1080p: of 15-20 px, the one that separates covered from visible best
# Measured on the 267 saved frames (logs/frames, 2026-11-21 to 11-26, 266 at 1080p and one 4K): visible >= 0.928,
# covered <= 0.609 (the screen crop this replaced: >= 0.913 and <= 0.605, the same verdict on every frame).
GOLD_COIN_MIN = 0.80
# An empty shop slot is a dark, nearly flat panel; a slot under a tooltip or popup is not.
# Grey mean + std of the card area at 1080p: empty <= 45 (only when the whole shop is hidden),
# filled >= 46.5 except one dim card at 38.4, covered slot 51.8 (600 labelled slots). Conservative.
SHOP_BLANK_MAX = 40.0

# Streak: a flame icon right of the gold counter with the streak length beside it. The flame is
# orange on a win streak and blue on a loss streak (checked against the HP lost between rounds
# on 23 real 1080p round frames). The digit is read alone, upscaled: in the band read a lone "1"
# is missed in about half the frames, the tight read got all 23.
STREAK_ICON = (0.574, 0.810, 0.592, 0.842)
STREAK_ROI = (0.588, 0.805, 0.620, 0.845)
# Fraction of the icon box that must be saturated orange or blue. Measured: the icon covers
# 9-56 % of the box (dim during a transition at the low end), the other colour 0 %.
STREAK_MIN_FRAC = 0.03

SHOP_LEFT = 0.283
SHOP_STEP = 0.1053
SHOP_SLOTS = 5

# Where each number sits inside the bands (x0, y0, x1, y1 as fractions of the frame). A line of text is
# taken for a box when its centre is inside it; the odds bar and the shop names go by their left edge too
# (see parse_hud). ``cloudpeak.selfcheck`` reports and draws the same boxes.
STAGE_BOX = (0.34, TOP_ROI[1], 0.49, TOP_ROI[3])  # "2-1" in the top bar
HUD_ROW_Y = (0.80, 0.865)  # the row with the level, the XP, the odds bar, the gold and the streak
LEVEL_BOX = (0.16, HUD_ROW_Y[0], 0.235, HUD_ROW_Y[1])  # "Lvl. 7": x 0.176-0.213 on 183 real reads (2026-11-21..26)
XP_BOX = (0.235, HUD_ROW_Y[0], 0.285, HUD_ROW_Y[1])  # "16/60", right-aligned: x 0.240-0.266 on the same reads
ODDS_BOX = (0.28, HUD_ROW_Y[0], 0.45, HUD_ROW_Y[1])  # "16% 30% 43% 10% 1%"
GOLD_BOX = (0.505, HUD_ROW_Y[0], 0.575, HUD_ROW_Y[1])  # the digits right of the coin
SHOP_NAME_Y = (0.955, 0.999)  # the champion names under the five shop cards
SHOP_BOX = (SHOP_LEFT - 0.01, SHOP_NAME_Y[0], SHOP_LEFT + SHOP_SLOTS * SHOP_STEP, SHOP_NAME_Y[1])
# The player list: the others' HP is small text in one column, the local player's is larger, left of it.
HP_OTHERS_X0 = (0.945, 0.96)
HP_OTHERS_MAX_H = 0.021
HP_OWN_X0 = (0.91, 0.945)
HP_OWN_MAX_X1 = 0.957
HP_OWN_MIN_H = 0.022
HP_BOX = (HP_OWN_X0[0], RIGHT_ROI[1], 0.975, RIGHT_ROI[3])
# The list's rows: the first row's HP digits start at y 0.174-0.176 (saved frames, 2026-11-21..26) and rows are
# 80 px apart at 1080p. A local HP of one digit is often not returned by the band read (8 saved frames have the
# others' HP and no local one, all of them with a one-digit HP: one game of 2026-11-26 showed 18 from 4-7 to 5-7 while it
# was 7): the row it must be in is then read again alone, upscaled.
HP_ROW_Y0 = 0.175
HP_ROW_PITCH = 80 / 1080
HP_ROWS = 8
HP_RETRY_ROWS = 3  # at most this many rows are read again in one look (~15 ms each)
# A lone digit read that way is 0.0204-0.0222 of the frame tall (three saved frames): under HP_OWN_MIN_H, which
# was set on entries of two and three digits. Its row holds no other player's HP, so this floor only keeps
# smaller text out; the other guards: digits only, 1..HP_MAX, in order with the rows around it, one row only.
HP_ALONE_MIN_H = 0.018
HP_MAX = 100

_STAGE = re.compile(r"([1-9])\s*[-－–—_]\s*([1-9])")
_XP = re.compile(r"(\d{1,3})\s*/\s*(\d{1,3})")
# The level badge: read by where it is and what it must be, not by its label. Until 2026-11-26 the only reader
# was the regex "Lvl <number>"; two games after a client update (6028987 -> 6037882) had no level all game.
LEVEL_MAX = max(SHOP_ODDS)  # the highest level the shop has odds for
BADGE_SOURCES = ("badge", "badge?")  # HudState.level_source of a level read at the badge ("badge?": unchecked)
LEVEL_LABEL_MAX = 9  # characters around the number: "Lvl." has 4; a longer word ("Niveau", "Уровень") still fits
_LEVEL_WORD = re.compile(r"lv|level|等级|等級|级|級", re.IGNORECASE)  # a number beside one of these is labelled
# label, number, label: letters of any script and one punctuation mark; no "%", "+", "/" (a tooltip's numbers)
_LEVEL_TEXT = re.compile(r"^([^\W\d_]*[.:·]?)(\d{1,2})([^\W\d_]*[.!]?)$")
# "Lvl" whose last letter was read as a digit or a bar ("Lv1.7", "LvI.7"): no level when a number follows it
_LVL_TAIL = re.compile(r"^(lv)[1il|!](?=[.:·]?\d)", re.IGNORECASE)
# "Lvl." alone, its last letter read as a digit and the number not read at all ("Lv1.", "Lv1"): no level. A real
# level 1 is never under the bottom bar (the bar comes up in 1-3, at level 2), and a real badge with its digit
# painted over read exactly this at level 5 (one of 40 saved frames treated so).
_LVL_ALONE = re.compile(r"^lv[1il|!][.:·]?$", re.IGNORECASE)
_NUMBER = re.compile(r"^[^\d%]{0,2}(\d{1,3})$")
_PERCENT = re.compile(r"(\d{1,3})\s*%")


@dataclass
class HudState:
    stage: str | None = None
    gold: int | None = None
    level: int | None = None
    # where the level came from (econ.resolve_level): "badge" (the number in the level badge), "badge?" (a bare
    # number there that nothing checked), or the bars that gave it when the badge did not: "odds", "xp", "odds+xp"
    level_source: str | None = None
    level_text: str | None = None  # what OCR read where the badge is ("Lvl.7"), also when no level came of it
    # the badge's number and the levels the bars allow when a bar excludes it (econ.level_conflict), whichever
    # side the level was taken from: {"badge": 9, "odds": [1, 2], "xp": [2]}
    level_conflict: dict | None = None
    xp: list[int] | None = None  # [current, needed]
    hp: int | None = None
    shop: list[str | None] = field(default_factory=lambda: [None] * SHOP_SLOTS)  # champion ids
    shop_text: list[str] = field(default_factory=lambda: [""] * SHOP_SLOTS)  # raw OCR per slot
    shop_blank: list[bool] = field(default_factory=lambda: [False] * SHOP_SLOTS)  # slot pixels look like an empty slot
    shop_ambiguous: list[bool] = field(default_factory=lambda: [False] * SHOP_SLOTS)  # name shared by several champions
    streak: int | None = None  # > 0 win streak, < 0 loss streak (length); None = not on screen / not read
    odds: list[int] | None = None  # shop odds at the current level, percent for 1..5 cost
    others_hp: list[int] | None = None  # the other living players' HP, top to bottom (the list is sorted by HP)
    # numbers read in the other players' HP column, whether or not the local HP was read too: the player list is
    # in view (a unit's info panel or the team planner covers it while the bottom bar stays up)
    others_seen: int = 0

    @property
    def visible(self) -> bool:
        """True when the planning HUD is on screen (level or gold or a shop name was read)."""
        return self.level is not None or self.gold is not None or any(self.shop)

    def bar(self) -> dict[str, bool]:
        """Which of the bottom bar's five readings this frame gave: the gold, the level badge, the XP, the odds
        bar, a shop name. Each is read on its own, so one that was read shows the bar is on screen: a carousel,
        the 1-2 round and an augment offer show the stage alone (71 of 267 saved frames, none with one of these).
        A level worked out from the odds or the XP is not the badge, and a bare number nothing checked ("badge?")
        is no witness that the bar is up."""
        return {"gold": self.gold is not None, "level": self.level is not None and self.level_source in (None, "badge"),
                "xp": self.xp is not None, "odds": self.odds is not None, "shop": any(self.shop)}

    def to_dict(self) -> dict:
        return asdict(self)


def _rel(line: OcrLine, w: int, h: int) -> tuple[float, float, float, float, float]:
    x0, y0, x1, y1 = line.box
    return x0 / w, y0 / h, (x0 + x1) / 2 / w, (y0 + y1) / 2 / h, (y1 - y0) / h


def _clean(text: str) -> str:
    return text.replace(" ", "").replace("，", ",").strip()


def split_badge_xp(text: str) -> tuple[str, list[int] | None]:
    """(the badge's text, [xp, needed] or None) of a line where the level badge is: OCR may join the XP numbers
    to it ("Lvl.7 16/60"), also without the space ("Lvl.716/60": the XP is less than its need, so the leading
    digits in excess are the badge's)."""
    text = re.sub(r"[|Il](?=\d{1,2}\s*/)", "1", text or "")  # "7|6/60": the XP's leading 1 read as a bar
    m = _XP.search(text)
    if not m:
        return text, None
    cur, need, lead = m.group(1), int(m.group(2)), ""
    while len(cur) > 1 and int(cur) >= need:
        lead, cur = lead + cur[0], cur[1:]
    return text[:m.start()] + lead, ([int(cur), need] if int(cur) < need else None)


def parse_level(text: str) -> tuple[int | None, bool]:
    """(the level, labelled) from the text in the level badge, whatever its label: "Lvl. 7", "等级 7", "7级",
    "Lv7", a bare "7", a word of another language and a number. ``labelled``: the text has a known level word.
    (None, labelled) when the text is not a label and one number from 1 to LEVEL_MAX: a sentence, a
    percentage, two numbers. XP numbers that OCR joined to the badge are left out first (``split_badge_xp``)."""
    t = "".join(unicodedata.normalize("NFKC", split_badge_xp(text)[0]).split()).strip("•●·|'`")  # OCR's stray marks
    labelled = bool(_LEVEL_WORD.search(t))
    t = re.sub(r"(?<=\d)[Oo]", "0", t)  # "1O"
    if _LVL_ALONE.match(t):
        return None, True
    for cand in dict.fromkeys((_LVL_TAIL.sub(r"\1", t), t)):  # "Lv17" is "Lvl 7"; "Lv10" stays 10
        m = _LEVEL_TEXT.match(cand)
        if m and len(m.group(1)) + len(m.group(3)) <= LEVEL_LABEL_MAX and 1 <= int(m.group(2)) <= LEVEL_MAX:
            return int(m.group(2)), labelled
    return None, labelled


def find_badge(lines: Iterable[OcrLine], w: int, h: int) -> tuple[int | None, bool, str | None]:
    """(level, labelled, text) of the level badge among OCR lines (full-frame pixel boxes): the first line in
    the badge's place that ``parse_level`` reads, else the text of the first line there (level None). The
    badge's text starts at the bar's left end and stops before the XP numbers' right end."""
    text = None
    for line in lines:
        x0, _, cx, cy, _ = _rel(line, w, h)
        if not (HUD_ROW_Y[0] <= cy <= HUD_ROW_Y[1] and LEVEL_BOX[0] <= cx <= LEVEL_BOX[2] and x0 >= LEVEL_BOX[0] and line.box[2] / w <= XP_BOX[2]):
            continue
        level, labelled = parse_level(line.text)
        if level is not None:
            return level, labelled, line.text.strip()
        text = text if text is not None else line.text.strip()
    return None, False, text


def parse_hud(
    top: Iterable[OcrLine],
    bottom: Iterable[OcrLine],
    right: Iterable[OcrLine],
    w: int,
    h: int,
    champions: AugmentMatcher,
) -> HudState:
    state = HudState()
    bottom = list(bottom)
    badge = find_badge(bottom, w, h)
    state.level_text = badge[2]
    for line in top:
        _, _, cx, _, _ = _rel(line, w, h)
        m = _STAGE.search(line.text)
        if m and STAGE_BOX[0] <= cx <= STAGE_BOX[2] and state.stage is None:
            state.stage = f"{m.group(1)}-{m.group(2)}"

    slot_lines: list[list[tuple[float, str]]] = [[] for _ in range(SHOP_SLOTS)]
    odds_parts: list[tuple[float, str]] = []
    for line in bottom:
        x0, _, cx, cy, _ = _rel(line, w, h)
        text = _clean(line.text)
        if HUD_ROW_Y[0] <= cy <= HUD_ROW_Y[1]:
            if ODDS_BOX[0] <= x0 and cx <= ODDS_BOX[2]:
                odds_parts.append((x0, text))  # the odds bar, often split into two or more lines
            elif LEVEL_BOX[0] <= cx <= LEVEL_BOX[2]:
                joined = split_badge_xp(line.text)[1]  # one line for the badge and the XP: OCR joined them
                if joined and state.xp is None:
                    state.xp = joined
            elif XP_BOX[0] < cx <= XP_BOX[2] and state.xp is None:
                m = _XP.search(text)
                if m:
                    state.xp = [int(m.group(1)), int(m.group(2))]
            elif GOLD_BOX[0] <= cx <= GOLD_BOX[2] and state.gold is None:
                m = _NUMBER.match(text)
                if m:
                    state.gold = int(m.group(1))
        elif SHOP_NAME_Y[0] <= cy <= SHOP_NAME_Y[1]:
            k = int((x0 - SHOP_LEFT + 0.01) // SHOP_STEP)
            if 0 <= k < SHOP_SLOTS and not text.isdigit():
                slot_lines[k].append((x0, line.text))
    for k, cands in enumerate(slot_lines):
        if not cands:
            continue
        x0, text = min(cands)  # the name is left-aligned in its slot; the cost sits on the right
        state.shop_text[k] = text
        hit = champions.match(text)
        if hit is not None:
            state.shop[k] = hit.ids[0]
            state.shop_ambiguous[k] = len(hit.ids) > 1 or bool(hit.alternatives)
    state.odds = parse_odds("".join(t for _, t in sorted(odds_parts)))
    # the badge's number, checked against the two bars that depend on the level; without it, what they tell
    set_level(state, badge[0], badge[1])

    # Player list: every other player's HP is small text in one column (x0 ~0.951); the local
    # player's entry is drawn larger, just left of that column. A unit tooltip covers the list,
    # so the local HP is only trusted when the column of the others is visible too.
    # Dead players stay in the list with a greyed "0" that OCR reads only now and then, so zeros are
    # left out: others_hp holds the living players that were read (a row under an animation can be
    # missed, so its length is a lower bound on the others alive).
    others, mine = list_hp(right, w, h)
    state.others_seen = len(others)
    if len(others) >= 3 and len(mine) == 1:
        state.hp = mine[0]
    if others and len(mine) == 1:  # late in a game two others may be all that is left
        alive = [hp for _, hp in sorted(others) if hp > 0]
        state.others_hp = alive or None
    return state


def set_level(state: HudState, badge: int | None, labelled: bool) -> None:
    """The level of a HUD read from the badge's number and the two bars read into ``state``
    (``econ.resolve_level``), and whether they disagreed (``econ.level_conflict``)."""
    from .econ import level_conflict, resolve_level  # econ imports this module

    state.level, state.level_source = resolve_level(badge, labelled, state.odds, state.xp)
    state.level_conflict = level_conflict(badge, state.odds, state.xp)


def list_hp(right: Iterable[OcrLine], w: int, h: int, own_min_h: float = HP_OWN_MIN_H) -> tuple[list[tuple[float, int]], list[int]]:
    """The HP numbers among the player list's OCR lines: ([(top as a fraction of the frame, HP)] of the other
    players' entries (small digits in their column), [HP] of the local entry's candidates (larger digits left
    of that column, at least ``own_min_h`` of the frame tall))."""
    others: list[tuple[float, int]] = []
    mine: list[int] = []
    for line in right:
        x0 = line.box[0] / w
        x1 = line.box[2] / w
        height = (line.box[3] - line.box[1]) / h
        text = _clean(line.text)
        if not text.isdigit() or len(text) > 3:
            continue
        if HP_OTHERS_X0[0] <= x0 <= HP_OTHERS_X0[1] and height < HP_OTHERS_MAX_H:
            others.append((line.box[1] / h, int(text)))
        elif HP_OWN_X0[0] <= x0 <= HP_OWN_X0[1] and x1 <= HP_OWN_MAX_X1 and height >= own_min_h:
            mine.append(int(text))
    return others, mine


def own_hp_rows(others: list[tuple[float, int]]) -> list[tuple[int, tuple[float, float, float, float]]]:
    """Where the local player's HP can be when the others' HP was read (three or more) and the local one was
    not: [(row, box)] for the list rows, down to one past the lowest one read, that hold no other player's HP.
    The list is sorted by HP, one row per player, so the local entry is in one of them. [] when that is more
    than HP_RETRY_ROWS rows (too much of the list is unread to tell)."""
    if len(others) < 3:
        return []
    taken = {round((y - HP_ROW_Y0) / HP_ROW_PITCH) for y, _ in others}
    free = [k for k in range(0, min(HP_ROWS, max(taken) + 2)) if k not in taken]
    if len(free) > HP_RETRY_ROWS:
        return []
    return [(k, (HP_OWN_X0[0], HP_ROW_Y0 + k * HP_ROW_PITCH - 0.012, HP_OWN_MAX_X1, HP_ROW_Y0 + k * HP_ROW_PITCH + 0.040)) for k in free]


def hp_fits_row(hp: int, row: int, others: list[tuple[float, int]]) -> bool:
    """The list is sorted by HP, highest first: an HP in ``row`` is no more than the one read in the row above
    it and no less than the one read in the row below (dead players' rows are not read)."""
    by_row = {round((y - HP_ROW_Y0) / HP_ROW_PITCH): v for y, v in others}
    above, below = by_row.get(row - 1), by_row.get(row + 1)
    return (above is None or hp <= above) and (below is None or hp >= below)


def parse_odds(text: str) -> list[int] | None:
    """Five percentages (1..5 cost) that add up to 100, else None.

    The bar is drawn with coloured dots and a triangle between the numbers; OCR returns it as
    one or several lines ("45%33%20%2%" + "0%", " 30%  40% ▲ 25%  5%  0%"), joined left to right.
    """
    values = [int(v) for v in _PERCENT.findall(text.replace("O", "0").replace("o", "0"))]
    if len(values) != 5 or not 98 <= sum(values) <= 102:
        return None
    return values


def parse_streak(lines: Iterable[OcrLine], sign: int | None) -> int | None:
    """Signed streak from the digits read beside the flame icon and the icon's colour."""
    if sign is None:
        return None
    for line in sorted(lines, key=lambda ln: ln.box[0]):
        text = _clean(line.text)
        if text.isdigit() and 1 <= len(text) <= 2 and int(text) > 0:
            return sign * int(text)
    return None


def streak_sign(image: np.ndarray) -> int | None:
    """+1 when the streak flame is orange (wins), -1 when blue (losses), None when neither shows."""
    import cv2

    h, w = image.shape[:2]
    x0, y0, x1, y1 = STREAK_ICON
    patch = image[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
    if patch.size == 0:
        return None
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV).reshape(-1, 3)
    lit = hsv[(hsv[:, 1] >= 80) & (hsv[:, 2] >= 60), 0]
    warm = int(((lit <= 25) | (lit >= 170)).sum())
    cool = int(((lit >= 85) & (lit <= 130)).sum())
    need = STREAK_MIN_FRAC * hsv.shape[0]
    if warm >= need and cool < warm / 4:
        return 1
    if cool >= need and warm < cool / 4:
        return -1
    return None


def silhouette_template(icon: np.ndarray, width: int, pad: int, height: int | None = None) -> np.ndarray:
    """A grey template from a white-silhouette icon (BGRA): the alpha channel cut to the shape's bounding box,
    shrunk to ``width`` x ``height`` pixels (height in proportion when not given; area averaging), with ``pad``
    black pixels around. The game draws such icons tinted on its dark HUD; correlation (TM_CCOEFF_NORMED)
    ignores the tint and the brightness, so the shape on black is what is matched."""
    import cv2

    alpha = icon[:, :, 3] if icon.ndim == 3 and icon.shape[2] == 4 else icon
    ys, xs = np.nonzero(alpha > 0)
    if not len(xs):
        raise ValueError("the icon has no opaque pixel")
    shape = alpha[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)
    height = height or max(1, round(shape.shape[0] * width / shape.shape[1]))
    small = cv2.resize(shape, (width, height), interpolation=cv2.INTER_AREA)
    small = cv2.copyMakeBorder(small, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0)
    return np.clip(small + 0.5, 0, 255).astype(np.uint8)


def coin_template(icon: np.ndarray) -> np.ndarray:
    """The gold coin's template from the client's coin icon (``vision.HUD_ICONS["coins"]``): 17 x 15 at 1080p, 1 px
    of black around it."""
    return silhouette_template(icon, GOLD_COIN_PX, 1)


class HudReader:
    def __init__(self, ocr: OcrEngine, champions: Iterable[Champion], locales=("zh_cn", "en_us")) -> None:
        self.ocr = ocr
        # only units that can be in the shop: an unlockable or a summon shares names with shop units
        self.matcher = AugmentMatcher([c for c in champions if c.shop_unit], locales=locales, min_len=1)
        self._coin: np.ndarray | None = None
        # OCR lines of the last read, by band ("top" / "bottom" / "right"): vision.read_opponent_marks
        # takes the right band to name the marked players without a second OCR pass.
        self.last_lines: dict[str, list[OcrLine]] = {}

    def _read_upscaled(self, image: np.ndarray, roi, factor: float = 3.0) -> list[OcrLine]:
        import cv2

        h, w = image.shape[:2]
        x0, y0, x1, y1 = int(roi[0] * w), int(roi[1] * h), int(roi[2] * w), int(roi[3] * h)
        crop = image[y0:y1, x0:x1]
        if crop.size == 0:
            return []
        f = factor * 1080.0 / h
        crop = cv2.resize(crop, (max(1, int(crop.shape[1] * f)), max(1, int(crop.shape[0] * f))), interpolation=cv2.INTER_CUBIC)
        lines = self.ocr.read(np.ascontiguousarray(crop), (0.0, 0.0, 1.0, 1.0), 0)
        out = []
        for ln in lines:
            bx0, by0, bx1, by1 = ln.box
            out.append(OcrLine(text=ln.text, conf=ln.conf, box=(x0 + bx0 / f, y0 + by0 / f, x0 + bx1 / f, y0 + by1 / f)))
        return out

    def shop_blank(self, image: np.ndarray) -> list[bool]:
        import cv2

        h, w = image.shape[:2]
        out = []
        for k in range(SHOP_SLOTS):
            x0 = int((SHOP_LEFT + k * SHOP_STEP + 0.004) * w)
            x1 = int((SHOP_LEFT + k * SHOP_STEP + 0.096) * w)
            patch = image[int(0.900 * h):int(0.995 * h), x0:x1]
            if patch.size == 0:
                out.append(False)
                continue
            if h != 1080:
                patch = cv2.resize(patch, (max(1, round(patch.shape[1] * 1080 / h)), max(1, round(patch.shape[0] * 1080 / h))), interpolation=cv2.INTER_AREA)
            grey = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY).astype(np.float32)
            out.append(float(grey.mean() + grey.std()) < SHOP_BLANK_MAX)
        return out

    def coin_ready(self) -> bool:
        """The coin template could be built: the client's coin icon is on disk (setup / `icons sync`)."""
        if self._coin is None:
            from .vision import hud_icon

            icon = hud_icon("coins")
            self._coin = coin_template(icon) if icon is not None else None
        return self._coin is not None

    def coin_score(self, image: np.ndarray) -> float | None:
        """Best template match (0..1) of the coin icon near the gold counter, at 1080p scale; 0.0 when the
        frame is too small to hold it; None without the coin icon (``coin_ready``: then the gold is not read)."""
        import cv2

        if not self.coin_ready():
            return None
        h, w = image.shape[:2]
        x0, y0, x1, y1 = GOLD_COIN_WINDOW
        window = image[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
        if window.size == 0:
            return 0.0
        scale = 1080.0 / h
        if scale != 1.0:
            window = cv2.resize(window, (max(1, round(window.shape[1] * scale)), max(1, round(window.shape[0] * scale))), interpolation=cv2.INTER_AREA)
        th, tw = self._coin.shape[:2]
        if window.shape[0] < th or window.shape[1] < tw:
            return 0.0
        grey = cv2.cvtColor(window, cv2.COLOR_BGR2GRAY) if window.ndim == 3 else window
        return float(cv2.matchTemplate(grey, self._coin, cv2.TM_CCOEFF_NORMED).max())

    def gold_visible(self, image: np.ndarray) -> bool:
        """The coin icon is on screen beside the gold counter (``coin_score`` >= GOLD_COIN_MIN). False without the
        coin icon: whatever OCR finds there could be a popup's, so no gold is read (doctor and selfcheck say why)."""
        score = self.coin_score(image)
        return score is not None and score >= GOLD_COIN_MIN

    def _own_hp(self, image: np.ndarray, state: HudState, right: list[OcrLine]) -> None:
        """The local HP when the band read gave the other players' HP but not the local one (a lone digit is
        often missed there): the list rows it can be in (``own_hp_rows``) read again alone, upscaled. Taken when
        exactly one of them holds a number drawn as the local entry's and in order with its neighbours."""
        h, w = image.shape[:2]
        others, mine = list_hp(right, w, h)
        if mine:
            return  # two candidates in the band read: unclear, as before
        found = []
        for row, box in own_hp_rows(others):
            _, again = list_hp(self._read_upscaled(image, box), w, h, own_min_h=HP_ALONE_MIN_H)
            found += [hp for hp in again if 0 < hp <= HP_MAX and hp_fits_row(hp, row, others)]
        if len(found) == 1:
            state.hp = found[0]
            state.others_hp = [hp for _, hp in sorted(others) if hp > 0] or None

    def read(self, image: np.ndarray) -> HudState:
        h, w = image.shape[:2]
        top = self.ocr.read(image, TOP_ROI, 1080)
        bottom = self.ocr.read(image, BOTTOM_ROI, 1080)
        right = self.ocr.read(image, RIGHT_ROI, 1080)
        self.last_lines = {"top": top, "bottom": bottom, "right": right}
        state = parse_hud(top, bottom, right, w, h, self.matcher)
        state.shop_blank = self.shop_blank(image)
        if state.level_source not in BADGE_SOURCES and any(state.bar().values()):
            # The bar is up but the band read gave no badge: the badge alone, upscaled (~15 ms). A lone digit is
            # often missed in the band read (as the streak's), so a badge that is a bare number needs this.
            level, labelled, text = find_badge(self._read_upscaled(image, LEVEL_ROI), w, h)
            if level is not None:
                state.level_text = text
                set_level(state, level, labelled)
            elif state.level_text is None:
                state.level_text = text
        if state.hp is None:
            self._own_hp(image, state, right)
        if state.visible:
            sign = streak_sign(image)
            if sign is not None:  # one small upscaled read (~15 ms) only when the icon is there
                state.streak = parse_streak(self._read_upscaled(image, STREAK_ROI), sign)
        if not self.gold_visible(image):
            state.gold = None
        elif state.gold is None and (state.level is not None or any(state.shop)):
            retry = parse_hud([], self._read_upscaled(image, GOLD_ROI), [], w, h, self.matcher)
            state.gold = retry.gold
        return state

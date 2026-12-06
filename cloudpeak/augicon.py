"""An augment's icon in its tier's colours, the way the game draws it (server.py serves it as
``/api/icon/augments/<id>?tier=silver|gold|prismatic``).

The icon cache (``data/ext/icons/augments/<id>.png``, filled by ``icons sync``) holds the game's own textures, and for
augments those are masks packed into the colour channels that the game colours in a shader: red is the glyph, green the
lines inside it, blue the soft glow round it. Shown as they are, every augment reads magenta on blue. ``tint`` colours
them like the augment-choice cards in a game. The colours were measured on saved offer frames (``logs/frames``
20261129-015710 offer-05 and offer-01, 20261126-144328 offer-06: three augments a tier, each aligned to its texture):

- silver: a cool steel, light at the top and darker toward the bottom;
- gold: a warm yellow that turns amber toward the bottom, its inner lines paler;
- prismatic: a pearly white-lilac with an ice-blue / pink / mint sheen;

each with a faint glow of its colour round the glyph. The result is a PNG with a transparent ground (glyph and glow
only) for the page's dark tile (app.css ``.aug-tile``, the card's colour in the game). No tier (or one this module does
not know): a neutral light grey. An icon that is not packed this way (an ordinary coloured picture: a few are) comes
back unchanged. The screen readers keep using the cached textures as they are; nothing here writes to the cache.
"""

from __future__ import annotations

import functools
from pathlib import Path

import cv2
import numpy as np

TIERS = ("silver", "gold", "prismatic")
PLAIN = "plain"
VERSION = 1  # part of the served ETag: bump it when the colours change, so browsers fetch the new ones

# A tier's look: ``fill`` the glyph's colour down the icon (stops at heights 0 top .. 1 bottom, RGB), ``line`` the colour
# its inner lines lean to and ``line_k`` how far, ``glow`` the glow's colour and ``glow_k`` its strength (the glow's
# opacity where the texture's glow is full). Prismatic's fill is ``fill`` under a sheen (``_sheen``).
LOOKS: dict[str, dict] = {
    "silver": {
        "fill": ((0.0, (198, 214, 236)), (0.35, (168, 188, 212)), (0.55, (148, 167, 193)), (0.75, (108, 126, 149)),
                 (1.0, (82, 96, 118))),
        "line": (214, 228, 246), "line_k": 0.25, "glow": (126, 172, 232), "glow_k": 0.17,
    },
    "gold": {
        "fill": ((0.0, (246, 208, 72)), (0.45, (234, 191, 38)), (0.65, (224, 160, 20)), (1.0, (212, 138, 12))),
        "line": (246, 214, 138), "line_k": 0.5, "glow": (236, 176, 40), "glow_k": 0.14,
    },
    "prismatic": {
        "fill": ((0.0, (170, 176, 224)), (0.45, (194, 182, 234)), (1.0, (212, 178, 220))),
        "line": (252, 250, 255), "line_k": 0.45, "glow": (150, 92, 255), "glow_k": 0.22,
    },
    PLAIN: {
        "fill": ((0.0, (226, 230, 238)), (1.0, (156, 162, 176))),
        "line": (245, 246, 250), "line_k": 0.25, "glow": (190, 198, 216), "glow_k": 0.18,
    },
}

# prismatic's sheen: pastel bands along a diagonal, round the cycle and back (pink, lilac, ice blue, mint, cream)
SHEEN = ((255, 168, 222), (196, 166, 255), (148, 212, 255), (168, 240, 208), (255, 230, 168))
SHEEN_K = 0.5  # how much of the sheen shows over the fill


def is_packed(bgr: np.ndarray) -> bool:
    """Whether a texture is the packed kind: the glyph (red) inside its glow (blue), its lines (green) only on the glyph.
    Measured on the 367 cached augment icons: the packed ones break this on no pixel (at most 1 in 65536), the one
    ordinary picture on 4%; anything over 0.5% is a picture."""
    if bgr.ndim != 3 or bgr.shape[2] < 3:
        return False
    b, g, r = (bgr[..., i].astype(np.int16) for i in range(3))
    return float(((r > b + 30) | (g > r + 30)).mean()) <= 0.005


def _ramp(stops, t: np.ndarray) -> np.ndarray:
    """``stops`` ((at, rgb), ...) read at ``t`` (any shape, 0..1): RGB 0..1, shape t.shape + (3,)."""
    at = np.array([s[0] for s in stops], np.float32)
    rgb = np.array([s[1] for s in stops], np.float32) / 255
    return np.stack([np.interp(t, at, rgb[:, i]) for i in range(3)], -1)


def _sheen(h: int, w: int) -> np.ndarray:
    """Prismatic's pastel bands over an h x w icon, RGB 0..1: two rounds of ``SHEEN`` along the diagonal, gently waved."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    yy /= max(1, h - 1)
    xx /= max(1, w - 1)
    t = (0.55 * xx + 0.45 * yy) * 2 + 0.06 * np.sin(yy * 9 + xx * 5)
    n = len(SHEEN)
    stops = [(i / n, c) for i, c in enumerate(SHEEN)] + [(1.0, SHEEN[0])]
    return _ramp(stops, t % 1.0)


def tint_array(bgr: np.ndarray, tier: str | None) -> np.ndarray:
    """A packed texture (BGR uint8) in ``tier``'s colours: BGRA uint8, transparent where there is neither glyph nor glow."""
    look = LOOKS.get(tier or "", LOOKS[PLAIN])
    h, w = bgr.shape[:2]
    src = bgr[..., :3].astype(np.float32) / 255
    glyph, lines, glow = src[..., 2], src[..., 1], src[..., 0]
    down = np.repeat(np.linspace(0, 1, h, dtype=np.float32)[:, None], w, 1)
    fill = _ramp(look["fill"], down)
    if tier == "prismatic":
        fill = fill * (1 - SHEEN_K) + _sheen(h, w) * SHEEN_K
    line = np.array(look["line"], np.float32) / 255
    k = (lines * look["line_k"])[..., None]
    colour = fill * (1 - k) + line * k
    halo = np.clip(glow * (1 - glyph), 0, 1) * look["glow_k"]
    alpha = glyph + halo * (1 - glyph)
    glow_rgb = np.array(look["glow"], np.float32) / 255
    rgb = colour * glyph[..., None] + glow_rgb * (halo * (1 - glyph))[..., None]
    rgb = np.where(alpha[..., None] > 1e-4, rgb / np.maximum(alpha, 1e-4)[..., None], 0)
    out = np.concatenate([rgb[..., ::-1], alpha[..., None]], -1)
    return np.clip(np.round(out * 255), 0, 255).astype(np.uint8)


def tint_png(data: bytes, tier: str | None) -> bytes:
    """A cached augment icon's PNG bytes in ``tier``'s colours (a PNG with alpha); an unreadable file or an ordinary
    picture: the bytes as they were."""
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None or not is_packed(img):
        return data
    ok, enc = cv2.imencode(".png", tint_array(img, tier))
    return enc.tobytes() if ok else data


def tier_of(value: str | None) -> str:
    """A ``?tier=`` value as one this module knows: one of ``TIERS``, else ``PLAIN``."""
    return value if value in TIERS else PLAIN


@functools.lru_cache(maxsize=512)
def _tinted(path: str, mtime_ns: int, size: int, tier: str) -> bytes:
    return tint_png(Path(path).read_bytes(), tier)


def tinted_file(path: Path, tier: str) -> bytes:
    """``path``'s icon in ``tier``'s colours, remembered per file version (path, mtime, size) and tier; the server
    asks for each once a day at most (its Cache-Control), so a few hundred stay in memory (~20 KB each)."""
    st = path.stat()
    return _tinted(str(path), st.st_mtime_ns, st.st_size, tier)

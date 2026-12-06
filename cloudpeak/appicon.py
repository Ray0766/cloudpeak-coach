"""The app's mark, drawn by code: the tray icon (cloudpeak.tray), and the .ico the build gives the program and
the installer (tools/build_app.py). No image file is kept in the repository (tools/publish_check.py lets none go
out), so the picture is these few shapes - a decorative choice of the project, changed here alone:

云之巅, the character 云 in a rounded square of the panel's background colour (#12151c, panel.css's --bg; the corner
0.22 of the side). Its first stroke, the short 横, is a gold summit with a left shoulder (``SUMMIT``); the other three,
the long 横 and the 撇折 and 点 of 厶, are cream strokes with round ends and joins (``STROKES``, ``STROKE`` wide).
Simple geometry of the project's own: no mark, emblem or art of the game's.

The shapes are on a grid of 16 units to the side (x right, y down). At 16, 32, 48, 64 and 256 px it is drawn as it
is; at the other sizes (``_snapped``) the strokes are a whole number of pixels wide (at least 2), the two long
strokes' edges and the summit's flat base move onto pixel boundaries and the summit keeps at least 1 px of the
square between it and the 横 - at 20 px (the tray at 125 %) a 2.5 px stroke would be a blur.

Standard library and numpy only. ``draw(size)`` is one size as RGBA; ``ico_bytes()`` a whole .ico file (each size a
32-bit image; 256 px as PNG, as Windows expects); ``icon_image(size)`` one size of it as .ico image data (what
CreateIconFromResourceEx takes).

The same shapes as SVG text, written from these numbers (``svg_files``; tests/test_desktop.py holds the committed
files to them): web/logo.svg, the pages' favicon and the mark in their headers, and the README's wordmark,
docs/wordmark-light.svg and docs/wordmark-dark.svg (the mark, 云巅教练 and CLOUDPEAK COACH in the reader's own
system font: no font file). After a change here: ``python -m cloudpeak.appicon`` writes them again.
"""

from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path

import numpy as np

BACKGROUND = (0x12, 0x15, 0x1C)  # the panel's --bg #12151c
GOLD = (0xE8, 0xB1, 0x4A)  # the summit
SNOW = (0xF4, 0xF1, 0xE8)  # the other strokes of 云
SIZES = (16, 20, 24, 32, 40, 48, 64, 256)
_SUPER = 4  # samples per pixel and axis (anti-aliasing)

# the shapes on a 16-unit grid (x right, y down)
GRID = 16
RADIUS = 3.52  # the square's corner (0.22 of the side)
SUMMIT = ((3.75, 5.0), (6.0, 3.1), (6.75, 3.6), (9.0, 1.25), (12.25, 5.0))  # the 1st stroke: a peak with a left shoulder
STROKE = 2.0  # the width of the other three
HENG = ((3.0, 7.0), (13.0, 7.0))  # the 2nd, the long 横: the sea of cloud under the summit
PIE_ZHE = ((7.25, 9.75), (3.75, 13.0), (12.75, 13.0))  # the 3rd, the 撇折 of 厶
DIAN = ((10.5, 9.75), (12.25, 11.1))  # the 4th, its 点
STROKES = (HENG, PIE_ZHE, DIAN)
_BASE_Y, _HENG_Y, _FOOT_Y = 5.0, 7.0, 13.0  # the rows _snapped moves: the summit's base, the 横, the 撇折's foot

Point = tuple[float, float]


def _snapped(size: int) -> tuple[tuple[Point, ...], float, tuple[tuple[Point, ...], ...]]:
    """(summit, stroke width, strokes) for ``size`` px, in grid units: the strokes ``w`` = max(2, round(2u)) px wide
    (u = size / 16 px a unit), the 横's and the foot's centres where both their edges are whole pixels, the summit's
    base on a pixel row at least 1 px above the 横. Unchanged where the grid already falls on pixels."""
    u = size / GRID
    w = max(2, math.floor(STROKE * u + 0.5))

    def centre(y: float) -> float:
        c = y * u
        return (math.floor(c) + 0.5) if w % 2 else math.floor(c + 0.5)

    heng, foot = centre(_HENG_Y), centre(_FOOT_Y)
    base = min(math.floor(_BASE_Y * u + 0.5), heng - w / 2 - 1)
    summit = tuple((x, base / u if y == _BASE_Y else y) for x, y in SUMMIT)
    heng_pts = tuple((x, heng / u) for x, _ in HENG)
    pie_zhe = tuple((x, foot / u if y == _FOOT_Y else y) for x, y in PIE_ZHE)
    return summit, w / u, (heng_pts, pie_zhe, DIAN)


def _inside(poly: tuple[Point, ...], x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Even-odd point-in-polygon test of every sample."""
    out = np.zeros(x.shape, dtype=bool)
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        crosses = (y1 > y) != (y2 > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            at = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
        out ^= crosses & (x < at)
    return out


def _stroke(pts: tuple[Point, ...], w: float, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Every sample within w/2 of the polyline ``pts``: a stroke with round ends and joins."""
    out = np.zeros(x.shape, dtype=bool)
    for (ax, ay), (bx, by) in zip(pts[:-1], pts[1:]):
        dx, dy = bx - ax, by - ay
        t = np.clip(((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy), 0.0, 1.0)
        out |= (x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2 <= (w / 2) ** 2
    return out


def draw(size: int) -> np.ndarray:
    """The icon at ``size`` px: an RGBA uint8 array (size, size, 4)."""
    n = size * _SUPER
    c = (np.arange(n) + 0.5) / n * GRID  # the samples' centres in grid units
    x, y = np.meshgrid(c, c)
    r = RADIUS
    dx = np.maximum(np.maximum(r - x, x - (GRID - r)), 0)
    dy = np.maximum(np.maximum(r - y, y - (GRID - r)), 0)
    square = dx * dx + dy * dy <= r * r
    summit, w, strokes = _snapped(size)
    rgb = np.zeros((n, n, 3), dtype=float)
    rgb[:] = BACKGROUND
    rgb[_inside(summit, x, y)] = GOLD
    for pts in strokes:
        rgb[_stroke(pts, w, x, y)] = SNOW
    alpha = square.astype(float)
    rgb *= alpha[..., None]
    # average each _SUPER x _SUPER block (premultiplied), then un-premultiply
    a = alpha.reshape(size, _SUPER, size, _SUPER).mean(axis=(1, 3))
    rgb = rgb.reshape(size, _SUPER, size, _SUPER, 3).mean(axis=(1, 3))
    with np.errstate(divide="ignore", invalid="ignore"):
        rgb = np.where(a[..., None] > 0, rgb / np.maximum(a[..., None], 1e-9), 0)
    out = np.zeros((size, size, 4), dtype=np.uint8)
    out[..., :3] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(np.rint(a * 255), 0, 255).astype(np.uint8)
    return out


def _png(rgba: np.ndarray) -> bytes:
    h, w = rgba.shape[:2]
    raw = b"".join(b"\x00" + rgba[row].tobytes() for row in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _dib(rgba: np.ndarray) -> bytes:
    """A 32-bit BGRA DIB as an .ico entry holds it: bottom-up rows, the height doubled, an AND mask after."""
    h, w = rgba.shape[:2]
    bgra = rgba[::-1, :, [2, 1, 0, 3]]
    header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
    mask_row = ((w + 31) // 32) * 4
    return header + bgra.tobytes() + b"\x00" * (mask_row * h)


def icon_image(size: int) -> bytes:
    """One size as .ico image data: PNG for 256 px, a DIB below."""
    rgba = draw(size)
    return _png(rgba) if size >= 256 else _dib(rgba)


def ico_bytes(sizes: tuple[int, ...] = SIZES) -> bytes:
    """A whole .ico file with ``sizes``."""
    images = [icon_image(s) for s in sizes]
    out = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    for s, img in zip(sizes, images):
        out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
    return out + b"".join(images)


# ------------------------------------------------------------------ the same shapes as SVG text

SVG_SIDE = 256  # the viewBox: 16 px a grid unit
MARK_SVG = "cloudpeak/web/logo.svg"  # served at /static/logo.svg
WORDMARK_SVGS = {"docs/wordmark-light.svg": False, "docs/wordmark-dark.svg": True}  # the README's, for a light / dark page
FONT_CJK = ("'Microsoft YaHei UI','Microsoft YaHei','PingFang SC','Hiragino Sans GB','Noto Sans CJK SC',"
            "'Noto Sans SC','Source Han Sans SC','WenQuanYi Micro Hei',sans-serif")
FONT_LATIN = "'Segoe UI','Helvetica Neue',Helvetica,Arial,sans-serif"


def _hex(colour: tuple[int, int, int]) -> str:
    return "#%02x%02x%02x" % colour


def _n(v: float) -> str:
    """A grid length in viewBox units, without trailing zeros."""
    s = f"{v * SVG_SIDE / GRID:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _points(pts: tuple[Point, ...]) -> str:
    return " ".join(f"{_n(x)},{_n(y)}" for x, y in pts)


def svg_body(indent: str = "  ") -> list[str]:
    """The mark's elements (the grid's shapes as they are, no snap): the square, the summit, the three strokes."""
    i = indent
    return [f'{i}<rect width="{SVG_SIDE}" height="{SVG_SIDE}" rx="{_n(RADIUS)}" fill="{_hex(BACKGROUND)}"/>',
            f'{i}<polygon points="{_points(SUMMIT)}" fill="{_hex(GOLD)}"/>',
            f'{i}<g fill="none" stroke="{_hex(SNOW)}" stroke-width="{_n(STROKE)}" stroke-linecap="round" stroke-linejoin="round">',
            *(f'{i}  <polyline points="{_points(pts)}"/>' for pts in STROKES),
            f'{i}</g>']


def svg() -> str:
    """The mark as an SVG file."""
    return "\n".join([f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {SVG_SIDE} {SVG_SIDE}" width="{SVG_SIDE}" '
                      f'height="{SVG_SIDE}" role="img" aria-label="云巅教练">', "  <title>云巅教练</title>", *svg_body(),
                      "</svg>", ""])


def wordmark_svg(dark: bool) -> str:
    """The mark, 云巅教练 and CLOUDPEAK COACH on a transparent ground, 480 x 160; ``dark`` for a dark page (GitHub's
    #0d1117), else for a light one. The text is the reader's system font (the stacks above; no font file, no text
    turned into paths), held to its width by textLength whichever font it falls back to."""
    title, sub = ("#f4f1e8", "#9aa3b5") if dark else ("#12151c", "#5b6578")
    return "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 160" width="480" height="160" role="img" '
        'aria-label="云巅教练 cloudpeak-coach" xml:lang="zh-CN">',
        "  <title>云巅教练 cloudpeak-coach</title>",
        '  <g transform="translate(16 16) scale(0.5)">',
        *svg_body("    "),
        "  </g>",
        f'  <text x="168" y="93" font-family="{FONT_CJK}" font-size="72" font-weight="700" fill="{title}" '
        'textLength="288" lengthAdjust="spacingAndGlyphs">云巅教练</text>',
        f'  <text x="170" y="131" font-family="{FONT_LATIN}" font-size="21" font-weight="600" letter-spacing="6.5" '
        f'fill="{sub}" textLength="294" lengthAdjust="spacing">CLOUDPEAK COACH</text>',
        "</svg>", ""])


def svg_files() -> dict[str, str]:
    """{path in the checkout: its text}: the SVG files these numbers make."""
    return {MARK_SVG: svg(), **{path: wordmark_svg(dark) for path, dark in WORDMARK_SVGS.items()}}


def write_svgs(root: Path) -> list[Path]:
    """Write ``svg_files()`` under ``root`` (UTF-8, LF); the paths written."""
    out = []
    for rel, text in svg_files().items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        out.append(path)
    return out


if __name__ == "__main__":  # python -m cloudpeak.appicon: the SVG files again, after a change of the numbers above
    for written in write_svgs(Path(__file__).resolve().parent.parent):
        print(written, file=sys.stderr)

"""Cloudpeak's vector mark, shared by the panel, wordmarks, tray and Windows ICO.

Coordinates use the SVG viewBox. Each outline starts with a move, then straight
segments or cubic Beziers. The tiny Windows sizes get a heavier highlight and a
simplified silhouette, keeping the cloud separate from the ridge.
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

import numpy as np

SIZES = (16, 20, 24, 32, 40, 48, 64, 256)
SVG_SIDE = 256
RADIUS = 58
_SUPER = 4
# Paint name -> (first row, last row, start and end colours in sRGB).
PAINTS = {
    "edge": (0, 256, "#ffdf98", "#9e662b"),
    "night": (0, 256, "#174063", "#061122"),
    "light": (55, 172, "#fff3ba", "#f5ac3d"),
    "shade": (68, 151, "#ffce6b", "#bf6016"),
    "snow": (113, 214, "#ffffff", "#bce6ff"),
    "mist": (162, 232, "#87daf7", "#398acf"),
    "star": (15, 65, "#fffbd4", "#ffd26b"),
}

# Mountains and a single cloud curling back across them.
PathSpec = tuple[tuple[int, ...], ...]
STAR = ((128, 15), (132, 29, 135, 32, 150, 36), (135, 40, 132, 43, 128, 57),
        (124, 43, 121, 40, 106, 36), (121, 32, 124, 29, 128, 15))
LEFT = ((31, 136), (76, 78), (93, 100), (80, 116), (75, 104), (64, 123),
        (50, 122, 41, 127, 31, 136))
PEAK = ((75, 136), (128, 65), (180, 132), (166, 137, 156, 145, 149, 148),
        (127, 113), (105, 147), (111, 131), (87, 161), (87, 150, 83, 142, 75, 136))
FACET = ((128, 65), (180, 132), (166, 137, 156, 145, 149, 148), (127, 113), (114, 120))
RIGHT = ((163, 99), (181, 77), (225, 134), (213, 129, 203, 127, 193, 128),
         (181, 104), (176, 115))
CLOUD = ((23, 178), (19, 154, 39, 132, 61, 136), (78, 138, 84, 155, 75, 166),
         (69, 173, 58, 170, 57, 163), (62, 166, 68, 160, 64, 155),
         (57, 147, 42, 155, 43, 168), (45, 185, 76, 187, 107, 177),
         (152, 162, 187, 123, 235, 148), (193, 145, 177, 172, 132, 194),
         (89, 215, 29, 217, 23, 178))
TAIL = ((78, 221), (135, 219, 164, 174, 213, 166),
        (188, 177, 188, 202, 145, 220), (120, 231, 94, 228, 78, 221))
LAYERS = (("star", STAR), ("light", LEFT), ("light", RIGHT), ("light", PEAK),
          ("shade", FACET), ("snow", CLOUD), ("mist", TAIL))
SMALL = (
    ("star", ((128, 9), (138, 26), (156, 32), (138, 40), (128, 54), (118, 40), (100, 32), (118, 26))),
    ("light", ((18, 151), (73, 75), (95, 103), (128, 66), (164, 102), (182, 76),
               (229, 136), (199, 130), (182, 115), (160, 141), (128, 104), (82, 163),
               (64, 137), (76, 124), (72, 115), (53, 137))),
    ("snow", ((20, 174), (24, 140, 57, 135, 68, 162), (44, 156, 43, 185, 77, 179),
              (140, 173, 185, 110, 241, 150), (183, 146, 154, 215, 75, 214), (40, 214, 20, 199, 20, 174))),
    ("mist", ((83, 228), (142, 218, 156, 187, 215, 173), (181, 201, 158, 247, 83, 228))),
)


def _edges(path: PathSpec):
    """Flatten a cubic to subpixel steps, retaining exact joins between paths."""
    a = path[0]
    for segment in (*path[1:], path[0]):
        if len(segment) == 2:
            yield a, segment
            a = segment
            continue
        x, y = a
        cx, cy, dx, dy, ex, ey = segment
        for i in range(1, 33):
            t = i / 32
            s = 1 - t
            b = (x*s**3 + 3*cx*s*s*t + 3*dx*s*t*t + ex*t**3, y*s**3 + 3*cy*s*s*t + 3*dy*s*t*t + ey*t**3)
            yield a, b
            a = b


def _inside(path: PathSpec, coords: np.ndarray) -> np.ndarray:
    mask = np.zeros((len(coords), len(coords)), dtype=bool)
    for (x, y), (xx, yy) in _edges(path):
        if y == yy:
            continue
        start, stop = np.searchsorted(coords, sorted((y, yy)))
        edge = x + (coords[start:stop] - y) * (xx - x) / (yy - y)
        mask[start:stop] ^= coords < edge[:, None]
    return mask


def draw(size: int) -> np.ndarray:
    """Antialiased RGBA using the same paints and outlines as the SVG."""
    n = size * _SUPER
    c = (np.arange(n) + .5) / n * SVG_SIDE
    d = np.maximum(np.abs(c - 128) - (128 - RADIUS), 0) ** 2
    distance = d[:, None] + d
    alpha = distance <= RADIUS**2
    rgb = np.zeros((n, n, 3), dtype=np.float32)

    def paint(name, mask):
        start, stop, a, b = PAINTS[name]
        first, last = [np.array(list(bytes.fromhex(h[1:])), dtype=np.float32) for h in (a, b)]
        values = first + np.clip((c - start) / (stop - start), 0, 1)[:, None] * (last - first)
        np.copyto(rgb, values[:, None, :], where=mask[:, :, None], casting="unsafe")

    paint("edge", alpha)
    paint("night", distance <= (RADIUS - (7 if size <= 24 else 4))**2)
    for colour, path in SMALL if size <= 20 else LAYERS:
        paint(colour, _inside(path, c))
    a = alpha.reshape(size, _SUPER, size, _SUPER).mean(axis=(1, 3))
    rgb = rgb.reshape(size, _SUPER, size, _SUPER, 3).mean(axis=(1, 3))
    out = np.zeros((size, size, 4), dtype=np.uint8)
    out[..., :3] = np.clip(np.rint(rgb / np.maximum(a[..., None], 1e-9)), 0, 255).astype(np.uint8)
    out[..., 3] = np.rint(a * 255).astype(np.uint8)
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

MARK_SVG = "cloudpeak/web/logo.svg"  # served at /static/logo.svg
WORDMARK_SVGS = {"docs/wordmark-light.svg": False, "docs/wordmark-dark.svg": True}  # the README's, for a light / dark page
FONT_CJK = ("'Microsoft YaHei UI','Microsoft YaHei','PingFang SC','Hiragino Sans GB','Noto Sans CJK SC',"
            "'Noto Sans SC','Source Han Sans SC','WenQuanYi Micro Hei',sans-serif")
FONT_LATIN = "'Segoe UI','Helvetica Neue',Helvetica,Arial,sans-serif"


def _outline(path: PathSpec) -> str:
    return " ".join(("M" if i == 0 else "C" if len(p) == 6 else "L") + " ".join(map(str, p))
                    for i, p in enumerate(path)) + " Z"


def svg_body(indent: str = "  ") -> list[str]:
    elements = ["<defs>"]
    for name, (y1, y2, start, end) in PAINTS.items():
        elements.extend([
            f'  <linearGradient id="{name}" gradientUnits="userSpaceOnUse" x1="0" x2="0" y1="{y1}" y2="{y2}">',
            f'    <stop stop-color="{start}"/><stop offset="1" stop-color="{end}"/>',
            '  </linearGradient>',
        ])
    elements.extend([
        '</defs>',
        f'<rect width="256" height="256" rx="{RADIUS}" fill="url(#edge)"/>',
        f'<rect x="4" y="4" width="248" height="248" rx="{RADIUS-4}" fill="url(#night)"/>',
    ])
    elements.extend(f'<path d="{_outline(path)}" fill="url(#{paint})"/>' for paint, path in LAYERS)
    return [indent + line for line in elements]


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

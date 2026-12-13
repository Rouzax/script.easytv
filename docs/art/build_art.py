#!/usr/bin/env python3
"""Render EasyTV's promotional art: the add-on fanart, the docs banner and the
GitHub social preview.

Run from the repository root:

    python3 docs/art/build_art.py [--posters DIR] [--fonts DIR]

Writes fanart.jpg (1920x1080, the size Kodi's add-on rules ask for),
docs/assets/banner.png (1600x400, the docs and forum banner) and
docs/assets/social-preview.png (1280x640; GitHub has no API for it, so upload
it by hand under Settings > General > Social preview).

All three show the same picture: a wall of show posters running off to the
right, dimmed, with a few lit up in amber and tagged with the episode EasyTV
would play next, beside the icon and the tagline. The fanart dims the wall
further than the banner, because Kodi draws the add-on's details over it.

Inputs that are not in the repository:

- Posters (--posters, default _temp/art-posters): show posters, any JPEG or
  PNG, at least about 300 px wide so the nearest ones stay sharp. They come
  from a Kodi library (VideoLibrary.GetTVShows art.poster, fetched through
  Kodi's /image/ endpoint) and are not committed: they are other people's
  artwork.
- Fonts (--fonts, default _temp/icon-assets/fonts): BebasNeue-Regular.ttf and
  BarlowCondensed-Bold.ttf, the icon's fonts, both under the SIL Open Font
  License. The text is rendered into the images, so no font ships.

Needs Pillow. This folder is under docs/, which mkdocs.yml excludes from the
site and the release zip leaves out, so none of it ships with the add-on.
"""
from __future__ import annotations

import argparse
import glob
import os
import random
from collections.abc import Sequence

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ASSETS = os.path.join(ROOT, "docs", "assets")

AMBER = (245, 166, 35)
INK = (20, 14, 4)
BACKDROP = (10, 10, 13)
WHITE = (246, 246, 248)
GREY = (150, 150, 158)
TAGLINE = ("NO SCROLLING.", "NO DECIDING.", "JUST WATCHING.")
SUBLINE = "THE NEXT EPISODE OF EVERY SHOW, READY TO PLAY"

# The tags name what EasyTV picks: the next episode, a premiere, a new season.
FANART_PICKS = {(6, 1): "S02E05", (9, 3): "S01E01", (12, 0): "S04E03",
                (11, 2): "NEW SEASON", (8, 4): "S03E08"}
SOCIAL_PICKS = {(5, 1): "S02E05", (8, 2): "NEW SEASON", (7, 3): "S01E01"}
WIDE_PICKS = {(9, 1): "S02E05", (11, 2): "S01E01", (14, 1): "S04E03", (16, 2): "NEW SEASON"}


class Fonts:
    def __init__(self, folder: str) -> None:
        self.display = os.path.join(folder, "BebasNeue-Regular.ttf")
        self.condensed = os.path.join(folder, "BarlowCondensed-Bold.ttf")
        for path in (self.display, self.condensed):
            if not os.path.isfile(path):
                raise SystemExit(f"font not found: {path}")

    def big(self, size: int) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(self.display, size)

    def small(self, size: int) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(self.condensed, size)


def _solve(rows: list[list[float]], rhs: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting; Pillow's perspective
    transform needs the eight coefficients and numpy is not a dependency."""
    n = len(rhs)
    m = [row[:] + [rhs[i]] for i, row in enumerate(rows)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[pivot] = m[pivot], m[col]
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                m[r] = [a - f * b for a, b in zip(m[r], m[col])]
    return [m[i][n] / m[i][i] for i in range(n)]


def _perspective(src: Sequence[tuple[float, float]], dst: Sequence[tuple[float, float]]) -> list[float]:
    """Coefficients mapping output points (dst) back to input points (src)."""
    rows: list[list[float]] = []
    rhs: list[float] = []
    for (x, y), (u, v) in zip(dst, src):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rhs.append(u)
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        rhs.append(v)
    return _solve(rows, rhs)


def _wall(posters: list[str], fonts: Fonts, cols: int, rows: int, width: int,
          picks: dict[tuple[int, int], str], dim: float) -> Image.Image:
    height = int(width * 1.5)
    gap = max(4, width // 14)
    wall = Image.new("RGB", (cols * (width + gap), rows * (height + gap)), BACKDROP)
    draw = ImageDraw.Draw(wall)
    tag_font = fonts.small(int(width * 0.2))
    order = posters[:]
    random.Random(3).shuffle(order)
    for r in range(rows):
        for c in range(cols):
            poster = Image.open(order[(r * cols + c) % len(order)]).convert("RGB")
            poster = poster.resize((width, height), Image.Resampling.LANCZOS)
            x, y = c * (width + gap), r * (height + gap)
            tag = picks.get((c, r))
            if tag is None:
                poster = ImageEnhance.Color(poster).enhance(0.55)
                poster = ImageEnhance.Brightness(poster).enhance(dim)
            wall.paste(poster, (x, y))
            if tag is not None:
                draw.rectangle([x - 3, y - 3, x + width + 2, y + height + 2], outline=AMBER, width=5)
                bar = int(tag_font.size * 1.25)
                draw.rectangle([x, y + height - bar, x + width, y + height], fill=AMBER)
                draw.text((x + width // 2, y + height - bar // 2), tag, font=tag_font, fill=INK, anchor="mm")
    return wall


def _scene(size: tuple[int, int], wall: Image.Image, quad: list[tuple[float, float]],
           fade: tuple[float, float]) -> Image.Image:
    """The wall in perspective, its lit posters glowing, faded out to the left
    where the text goes and at the top and bottom edges."""
    w, h = size
    src = [(0, 0), (wall.width, 0), (wall.width, wall.height), (0, wall.height)]
    dst = [(x * w, y * h) for x, y in quad]
    scene = wall.transform(size, Image.Transform.PERSPECTIVE, _perspective(src, dst),
                           Image.Resampling.BICUBIC, fillcolor=BACKDROP)
    lift = [max(0, v - 120) * 2 for v in range(256)] * 3
    glow = scene.point(lift).filter(ImageFilter.GaussianBlur(w / 60))
    scene = ImageChops.add(scene, glow)
    ramp = Image.new("L", (w, 1))
    for x in range(w):
        t = max(0.0, min(1.0, (x / w - fade[0]) / fade[1]))
        ramp.putpixel((x, 0), int(255 * t ** 1.4))
    plain = Image.new("RGB", size, BACKDROP)
    scene = Image.composite(scene, plain, ramp.resize(size))
    edges = Image.new("L", size, 0)
    ImageDraw.Draw(edges).rectangle([0, int(h * 0.06), w, int(h * 0.94)], fill=255)
    return Image.composite(scene, plain, edges.filter(ImageFilter.GaussianBlur(h / 12)))


def _icon(canvas: Image.Image, size: int, x: int, y: int) -> None:
    """Lighten keeps the icon's glow and drops its black background into the canvas."""
    icon = Image.open(os.path.join(ROOT, "icon.png")).convert("RGB")
    icon = icon.resize((size, size), Image.Resampling.LANCZOS)
    canvas.paste(ImageChops.lighter(canvas.crop((x, y, x + size, y + size)), icon), (x, y))


def _stacked(canvas: Image.Image, fonts: Fonts, x: int, y: int, size: int, icon: int) -> None:
    """Icon above the tagline, one phrase per line: the fanart and social preview."""
    draw = ImageDraw.Draw(canvas)
    _icon(canvas, icon, x - int(icon * 0.1), y)
    y += int(icon * 0.95)
    font = fonts.big(size)
    for i, line in enumerate(TAGLINE):
        draw.text((x, y), line, font=font, fill=AMBER if i == len(TAGLINE) - 1 else WHITE, anchor="lt")
        y += int(size * (0.92 if i < len(TAGLINE) - 1 else 1.08))
    draw.text((x + 2, y), SUBLINE, font=fonts.small(int(size * 0.3)), fill=GREY, anchor="lt")


def fanart(posters: list[str], fonts: Fonts) -> None:
    wall = _wall(posters, fonts, 16, 6, 150, FANART_PICKS, dim=0.25)
    canvas = _scene((1920, 1080), wall, [(0.30, 0.02), (1.15, -0.22), (1.15, 1.22), (0.30, 0.98)], (0.24, 0.38))
    _stacked(canvas, fonts, 120, 150, 150, 220)
    canvas.save(os.path.join(ROOT, "fanart.jpg"), "JPEG", quality=88, optimize=True)


def social_preview(posters: list[str], fonts: Fonts) -> None:
    wall = _wall(posters, fonts, 14, 5, 110, SOCIAL_PICKS, dim=0.26)
    canvas = _scene((1280, 640), wall, [(0.36, 0.0), (1.18, -0.25), (1.18, 1.25), (0.36, 1.0)], (0.36, 0.30))
    _stacked(canvas, fonts, 70, 70, 100, 150)
    canvas.save(os.path.join(ASSETS, "social-preview.png"), optimize=True)


def banner(posters: list[str], fonts: Fonts) -> None:
    wall = _wall(posters, fonts, 18, 4, 92, WIDE_PICKS, dim=0.32)
    canvas = _scene((1600, 400), wall, [(0.50, -0.05), (1.10, -0.42), (1.10, 1.42), (0.50, 1.05)], (0.50, 0.22))
    draw = ImageDraw.Draw(canvas)
    _icon(canvas, 230, 40, 85)
    font = fonts.big(86)
    draw.text((290, 92), " ".join(TAGLINE[:2]), font=font, fill=WHITE)
    draw.text((290, 180), TAGLINE[2], font=font, fill=AMBER)
    draw.text((293, 282), SUBLINE, font=fonts.small(28), fill=GREY)
    canvas.save(os.path.join(ASSETS, "banner.png"), optimize=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Render EasyTV's fanart, docs banner and social preview.")
    parser.add_argument("--posters", default=os.path.join(ROOT, "_temp", "art-posters"))
    parser.add_argument("--fonts", default=os.path.join(ROOT, "_temp", "icon-assets", "fonts"))
    args = parser.parse_args()
    posters = sorted(glob.glob(os.path.join(args.posters, "*.jpg")) + glob.glob(os.path.join(args.posters, "*.png")))
    if len(posters) < 40:
        raise SystemExit(f"need at least 40 posters in {args.posters}, found {len(posters)}")
    fonts = Fonts(args.fonts)
    fanart(posters, fonts)
    banner(posters, fonts)
    social_preview(posters, fonts)


if __name__ == "__main__":
    main()

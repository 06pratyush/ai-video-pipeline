#!/usr/bin/env python
"""Draw the Windows installer's artwork from the app's own icon and colours.

    python build/installer-art.py

Run from app/frontend; needs Pillow. Writes installerSidebar.bmp and installerHeader.bmp,
which electron-builder picks up by name. Both are twice the size Windows asks for, so they
stay sharp on a scaled screen. The wizard draws its own text, so there is none in here.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).parent
SCALE = 2
NIGHT, DEEP, ARCTIC = (16, 23, 34), (23, 43, 66), (38, 112, 173)   # src/index.css
ICE = [(185, 221, 247), (120, 189, 242), (229, 242, 252)]          # the logo's facets


def icon(size: int) -> Image.Image:
    return Image.open(HERE / "icon.png").convert("RGBA").resize((size, size), Image.LANCZOS)


def blend(a, b, t: float) -> tuple:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def facets(draw: ImageDraw.ImageDraw, x: float, y: float, size: float, alpha: int) -> None:
    """The logo's play button, cut into three pieces of ice."""
    tip, top, foot, middle = (x + size, y), (x, y - size * .58), (x, y + size * .58), (x + size / 3, y)
    for colour, shape in zip(ICE, ([top, tip, middle], [tip, foot, middle], [foot, top, middle])):
        draw.polygon(shape, fill=colour + (alpha,))


def sidebar() -> Image.Image:
    """The tall picture beside the first and last pages."""
    w, h = 164 * SCALE, 314 * SCALE
    art = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(art)
    for row in range(h):
        t = row / h
        draw.line([(0, row), (w, row)], fill=blend(NIGHT, DEEP, t * 2) if t < .5 else blend(DEEP, ARCTIC, t * 2 - 1))

    glow = Image.new("RGBA", (w, h))
    ImageDraw.Draw(glow).ellipse([-w * .3, h * .72, w * 1.3, h * 1.25], fill=(120, 189, 242, 120))
    art.paste(glow := glow.filter(ImageFilter.GaussianBlur(60)), (0, 0), glow)

    ice = Image.new("RGBA", (w, h))
    pen = ImageDraw.Draw(ice)
    facets(pen, w * .12, h * .80, w * .95, 46)
    facets(pen, -w * .20, h * .97, w * .75, 60)
    art.paste(ice, (0, 0), ice)

    tile = icon(84 * SCALE)
    art.paste(tile, ((w - tile.width) // 2, round(h * .16)), tile)
    return art


def header() -> Image.Image:
    """The strip at the top of every other page, which Windows draws on white."""
    w, h = 150 * SCALE, 57 * SCALE
    art = Image.new("RGB", (w, h), (255, 255, 255))
    wash = Image.new("RGBA", (w, h))
    pen = ImageDraw.Draw(wash)
    for x in range(w):
        pen.line([(x, 0), (x, h)], fill=(185, 221, 247, round(150 * (x / w) ** 2)))
    art.paste(wash, (0, 0), wash)
    tile = icon(41 * SCALE)
    art.paste(tile, (w - tile.width - 10 * SCALE, (h - tile.height) // 2), tile)
    return art


if __name__ == "__main__":
    for name, art in (("installerSidebar", sidebar()), ("installerHeader", header())):
        art.save(HERE / f"{name}.bmp")
        print(f"{name}.bmp  {art.width}x{art.height}")

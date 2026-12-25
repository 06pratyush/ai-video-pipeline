#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Render the GitHub social preview card for AI Video Studio (1280x640)."""
import os
import sys
from PIL import Image, ImageDraw, ImageFont

W, H = 1280, 640
BG = (16, 23, 34)            # the app's dark theme, src/index.css
DEEP = (23, 43, 66)          # #172B42  - the logo tile, dark corner
ARCTIC = (38, 112, 173)      # #2670AD  - the logo tile, light corner
ICE = (120, 189, 242)        # #78BDF2  - the logo's middle facet
WHITE = (255, 255, 255)
GREY = (178, 194, 211)
GREY_DIM = (128, 148, 170)

# The app's own icon, so the card cannot drift away from it.
LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "..", "app", "frontend", "build", "icon.png")

FONTDIR = r"C:\Windows\Fonts"


def font(names, size):
    """First available font from `names`, else PIL's default."""
    for n in names:
        p = os.path.join(FONTDIR, n)
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


BOLD = ["segoeuib.ttf", "arialbd.ttf", "calibrib.ttf"]
SEMI = ["seguisb.ttf", "segoeuib.ttf", "arialbd.ttf"]
REG = ["segoeui.ttf", "arial.ttf", "calibri.ttf"]
MONO = ["consola.ttf", "cour.ttf", "arial.ttf"]

f_eyebrow = font(SEMI, 25)
f_title = font(BOLD, 100)
f_sub = font(REG, 38)
f_sub2 = font(REG, 30)
f_chip = font(SEMI, 23)
f_url = font(MONO, 25)

img = Image.new("RGB", (W, H), BG)


# ---------------------------------------------------------------- glow
def glow(center, radius, colour, strength):
    """Soft radial wash.

    PIL's radial_gradient is 0 at the centre, about 181 at the middle of each
    side and 255 in the corners, so the fade has to end at 181. A linear
    inversion leaves a small but non-zero alpha along the paste box border,
    which shows up as a hard rectangular seam against a near-black
    background. Raising the falloff to a power drives alpha to exactly 0
    at the boundary, so the box edge is invisible.
    """
    size = radius * 2
    g = Image.radial_gradient("L").resize((size, size), Image.BICUBIC)

    lut = []
    for v in range(256):
        t = 1.0 - (v / 178.0)                 # 1 at centre -> 0 just inside the edge
        lut.append(0 if t <= 0 else int(255 * strength * (t ** 2.2)))
    g = g.point(lut)

    layer = Image.new("RGB", (size, size), colour)
    img.paste(layer, (center[0] - radius, center[1] - radius), g)


glow((1070, 300), 520, ARCTIC, 0.60)
glow((140, 590), 420, ARCTIC, 0.22)

d = ImageDraw.Draw(img, "RGBA")

# Top accent rule
d.rectangle([0, 0, W, 5], fill=ICE)


# ------------------------------------------------------- right-hand logo
LOGO_SIZE, CX, CY = 330, 1070, 300
logo = Image.open(LOGO).convert("RGBA").resize((LOGO_SIZE, LOGO_SIZE), Image.LANCZOS)
img.paste(logo, (CX - LOGO_SIZE // 2, CY - LOGO_SIZE // 2), logo)


# ----------------------------------------------------------- left column
def tracked(xy, text, fnt, fill, track):
    """Draw text with extra letter-spacing."""
    x, y = xy
    for ch in text:
        d.text((x, y), ch, font=fnt, fill=fill)
        x += d.textlength(ch, font=fnt) + track
    return x


X = 84

# eyebrow, with a short rule before it
ey = 96
d.rounded_rectangle([X, ey + 6, X + 5, ey + 26], radius=2, fill=WHITE)
tracked((X + 22, ey), "OPEN SOURCE  \u00b7  MIT  \u00b7  NO API KEYS",
        f_eyebrow, ICE, 1.6)

# title
d.text((X - 4, 142), "AI Video Studio", font=f_title, fill=WHITE)

# subtitle
d.text((X, 272), "Local AI video generator", font=f_sub, fill=ICE)
d.text((X, 326), "A text script becomes a narrated, subtitled,", font=f_sub2, fill=GREY)
d.text((X, 364), "colour-graded MP4 \u2014 entirely on your own GPU.",
       font=f_sub2, fill=GREY)

# model chips
# The v2 lineup, in pipeline order. Two rows at this font size; the wrap
# below keeps them clear of the logo.
chips = ["Gemma", "FLUX.1", "Wan2.2", "RIFE", "Kokoro TTS",
         "faster-whisper", "ACE-Step", "FFmpeg"]
cx, cy = X, 444
for c in chips:
    w = int(d.textlength(c, font=f_chip)) + 30
    if cx + w > 790:                      # wraps 5 + 3, clear of the logo
        cx, cy = X, cy + 46
    d.rounded_rectangle([cx, cy, cx + w, cy + 38], radius=19,
                        fill=DEEP + (255,), outline=(62, 92, 124, 255), width=1)
    d.text((cx + 15, cy + 7), c, font=f_chip, fill=GREY)
    cx += w + 10

# footer
d.rectangle([X, 560, X + 560, 561], fill=(44, 64, 88))
d.text((X, 580), "github.com/06pratyush/ai-video-pipeline", font=f_url, fill=GREY_DIM)

out = sys.argv[1]
img.save(out, "PNG", optimize=True)

# ---- report geometry so collisions are checked, not eyeballed -------------
tw = d.textlength("AI Video Studio", font=f_title)
title_right = X - 4 + tw
motif_left = CX - LOGO_SIZE // 2
print("wrote %s  %dx%d  %.0f KB" % (out, img.width, img.height,
                                    os.path.getsize(out) / 1024.0))
print("title right edge : %.0f" % title_right)
print("motif left edge  : %d" % motif_left)
print("horizontal gap   : %.0f px %s" % (motif_left - title_right,
                                         "OK" if motif_left - title_right > 20
                                         else "** COLLISION **"))

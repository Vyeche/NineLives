#!/usr/bin/env python3
"""social_preview.py — build the GitHub social preview image (1280x640, shown when the repo link is
shared) from a real sidebar still recorded on the hidden test kitty.

    python3 tools/social_preview.py [OUT.png]        default: docs/images/social-preview.png

Upload it under the repository's Settings → General → Social preview → Edit."""
import os
import sys

import cairo

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
STILL = os.path.join(REPO, "docs", "images", "steps", "4-needs-you.png")   # amber block, ⚠1, Nine pointing
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(REPO, "docs", "images", "social-preview.png")

W, H = 1280, 640
BG = (0x17 / 255, 0x14 / 255, 0x1F / 255)          # COSMIC dark background
FG = (0xEB / 255, 0xE7 / 255, 0xF2 / 255)          # foreground
MUTED = (0xC8 / 255, 0xC3 / 255, 0xD2 / 255)       # palette colour 7
ACCENT = (0xE6 / 255, 0x7E / 255, 0x00 / 255)      # COSMIC orange (the active tab)
AMBER = (0xCF / 255, 0xAE / 255, 0x7C / 255)       # "needs you"


def text(cr, x, y, s, size, colour, bold=False, mono=False):
    cr.select_font_face("DejaVu Sans Mono" if mono else "DejaVu Sans", cairo.FONT_SLANT_NORMAL,
                        cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(size)
    cr.set_source_rgb(*colour)
    cr.move_to(x, y)
    cr.show_text(s)


def used_height(img) -> int:
    """The still's height down to a little below its last drawn row: the sidebar's empty floor
    (Nine has climbed up to the waiting tab) is left out."""
    data, stride, w, h = bytes(img.get_data()), img.get_stride(), img.get_width(), img.get_height()
    floor = data[(h - 1) * stride:(h - 1) * stride + 4]
    last = h - 1
    while last > 0 and all(data[last * stride + x * 4:last * stride + x * 4 + 4] == floor for x in range(0, w, 2)):
        last -= 1
    return min(h, last + 40)


def main():
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    cr = cairo.Context(surface)
    cr.set_source_rgb(*BG)
    cr.paint()

    # the real sidebar in a frame: scaled up with nearest-neighbour so the terminal text stays crisp,
    # scaled down smoothly (the still is a 2x picture, taller than the card)
    still = cairo.ImageSurface.create_from_png(STILL)
    sw, sh = still.get_width(), used_height(still)
    scale = 540 / sh
    x0, y0 = 60, (H - sh * scale) / 2
    cr.save()
    cr.translate(x0, y0)
    cr.scale(scale, scale)
    pattern = cairo.SurfacePattern(still)
    pattern.set_filter(cairo.FILTER_NEAREST if scale >= 1 else cairo.FILTER_BEST)
    cr.set_source(pattern)
    cr.rectangle(0, 0, sw, sh)
    cr.fill()
    cr.restore()
    cr.set_source_rgb(*ACCENT)
    cr.set_line_width(3)
    cr.rectangle(x0 - 1.5, y0 - 1.5, sw * scale + 3, sh * scale + 3)
    cr.stroke()

    # the words
    tx = x0 + sw * scale + 70
    text(cr, tx, 200, "NineLives", 92, ACCENT, bold=True)
    text(cr, tx, 262, "Every AI coding session.", 36, FG, bold=True)
    text(cr, tx, 308, "One kitty window.", 36, FG, bold=True)
    lines = ["Live tab status · quiet sounds",
             "Nine, a cat that points at the tab that needs you",
             "Tab search · restarts keep every tab and split",
             "Quests that teach kitty as you go"]
    for i, s in enumerate(lines):
        text(cr, tx, 372 + i * 38, s, 23, MUTED)
    text(cr, tx, 560, "github.com/Vyeche/NineLives", 24, FG, mono=True)

    surface.write_to_png(OUT)
    print(OUT)


if __name__ == "__main__":
    main()

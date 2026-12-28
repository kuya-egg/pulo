#!/usr/bin/env python3
"""Draws the layers of the app's icon into apps/mac/Pulo.icon/Assets: an island, one for every agent.

The layers are flat on purpose. macOS adds the depth, and makes the dark and tinted versions from them."""
import math
import os

OUT = os.path.join(os.path.dirname(__file__), "..", "apps", "mac", "Pulo.icon", "Assets")


def svg(name, *shapes):
    with open(os.path.join(OUT, name + ".svg"), "w") as f:
        f.write('<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">\n  %s\n</svg>\n' % "\n  ".join(shapes))


def path(d, fill):
    return '<path fill="%s" d="%s"/>' % (fill, d)


def frond(x, y, angle, length, droop, width):
    """A leaf from the crown at (x, y): it leaves at `angle` degrees and its tip hangs `droop` lower."""
    a = math.radians(angle)
    dx, dy = math.cos(a), -math.sin(a)
    ex, ey = x + dx * length, y + dy * length + droop
    mx, my = x + dx * length * 0.52, y + dy * length * 0.95 - droop * 0.12
    # Sideways from the leaf's own direction, so one that stands up is as full as one that lies down.
    nx, ny = (ey - y) / length, -(ex - x) / length
    if ny > 0:
        nx, ny = -nx, -ny
    return "M%.0f %.0f Q%.0f %.0f %.0f %.0f Q%.0f %.0f %.0f %.0f Z" % (
        x, y, mx + nx * width, my + ny * width, ex, ey, mx - nx * width * 0.45, my - ny * width * 0.45, x, y)


CROWN = (566, 372)
leaves = [(20, 330, 200, 104), (58, 250, 70, 88), (112, 255, 60, 88), (156, 335, 205, 104)]
svg("palm",
    # The trunk leans, and is wider at its foot.
    path("M432 806 C458 620 492 470 540 356 L594 376 C552 500 534 640 532 806 Z", "#FFFFFF"),
    *[path(frond(*CROWN, *leaf), "#FFFFFF") for leaf in leaves],
    '<circle fill="#FFFFFF" cx="%d" cy="%d" r="36"/>' % CROWN)
svg("island", path("M150 800 C262 612 390 560 512 560 C634 560 762 612 874 800 Z", "#FFDD8F"))
# From edge to edge, so that it is the icon's own ground. In front of the palm and the sand.
svg("sea", path("M0 742 q128 -84 256 0 t256 0 t256 0 t256 0 V1024 H0 Z", "#0B5C66"))

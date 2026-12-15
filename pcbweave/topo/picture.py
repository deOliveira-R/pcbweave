"""A picture of one layer as the router knows it: the mesh, the copper, the wires as drawn and where room is short.

    text = svg(sketch, lines, window=(x0, y0, x1, y1), short=shortfalls(...))      # SVG, for any browser

The mathematical board and the drawn one in one frame: the thin lines are the mesh, whose sides a wire is a list of; a dot
is a crossing where the sketch puts it (the side shared out evenly among its wires), the band is the copper the drawing
made of it. Held over a thing, the pointer shows its name. Nothing here decides anything.
"""
from __future__ import annotations

import html
import zlib

from .layer import COPPER

# Drawing constants (chosen for legibility; none of them is a board rule)
WIDE = 1400                     # pixels: the picture's width
MARGIN = 0.5                    # mm round the board when no window is given
HAIR = 1.0 / WIDE               # share of the window's width: the thinnest line
PAPER, MESH, WALL, RIM, SHORT = "#101014", "#4a4a55", "#b8b8c0", "#33333c", "#ff2020"
WIRE_OPACITY = 0.55
HUES = 360


def colour(net):
    """A net's colour: the same in every picture and every run."""
    return "hsl(%d,75%%,60%%)" % (zlib.crc32(str(net).encode()) % HUES)


def svg(sketch, lines=None, window=None, short=()):
    """lines: {wire id: points} (`draw.draw`); window in mm, the whole layer if None; short: `check.shortfalls`'s list,
    or any (wire id, (x, y), mm)."""
    L, M = sketch.layer, sketch.mesh
    if window is None:
        ps = [p for rim in L.rims for p in rim.polygon]
        window = (min(p[0] for p in ps) - MARGIN, min(p[1] for p in ps) - MARGIN,
                  max(p[0] for p in ps) + MARGIN, max(p[1] for p in ps) + MARGIN)
    x0, y0, x1, y1 = window
    hair = (x1 - x0) * HAIR

    def seen(points):
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        return min(xs) <= x1 and max(xs) >= x0 and min(ys) <= y1 and max(ys) >= y0
    text = lambda points: " ".join("%.5f,%.5f" % p for p in points)
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="%.5f %.5f %.5f %.5f">'
           % (WIDE, WIDE * (y1 - y0) / (x1 - x0), x0, y0, x1 - x0, y1 - y0),
           '<rect x="%.5f" y="%.5f" width="%.5f" height="%.5f" fill="%s"/>' % (x0, y0, x1 - x0, y1 - y0, PAPER)]
    for t in M.triangles():
        tri = [L.xy[v] for v in t]
        if any(M.is_helper(v) for v in t) or not seen(tri):
            continue
        obs = [L.obstacles[k] for k in L.solid.get(t, ()) if k >= 0]
        land = [ob for ob in obs if ob.kind == COPPER]
        fill = colour(land[0].net) if land else RIM if t in L.solid else "none"
        name = ", ".join("%s %s" % (ob.net, ob.key) for ob in obs)
        out.append('<polygon points="%s" fill="%s" fill-opacity="0.35" stroke="%s" stroke-width="%.6f"><title>%s</title></polygon>'
                   % (text(tri), fill, MESH, hair, html.escape(name or "triangle %s" % (t,))))
    for u, v in sorted(M.constrained):
        if seen([L.xy[u], L.xy[v]]):
            out.append('<polyline points="%s" stroke="%s" stroke-width="%.6f"/>' % (text([L.xy[u], L.xy[v]]), WALL, 2 * hair))
    for wid, line in sorted((lines or {}).items()):
        w = sketch.wires[wid]
        if seen(line):
            about = html.escape("wire %d: %s, %g mm wide, clearance %g" % (wid, w.net, w.width, w.clearance))
            for wide, see in ((w.width, WIRE_OPACITY), (1.5 * hair, 1.0)):
                out.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="%.5f" stroke-opacity="%.2f" '
                           'stroke-linecap="round" stroke-linejoin="round"><title>%s</title></polyline>'
                           % (text(line), colour(w.net), wide, see, about))
    for (u, v), xs in sorted(sketch.cross.items()):
        if not seen([L.xy[u], L.xy[v]]):
            continue
        for n, (wid, i) in enumerate(xs):
            p = sketch._point(u, v, n, len(xs) - 1)
            out.append('<circle cx="%.5f" cy="%.5f" r="%.5f" fill="%s"><title>%s</title></circle>'
                       % (*p, 3 * hair, colour(sketch.wires[wid].net), html.escape("wire %d, its side %d" % (wid, i))))
    for wid, at, mm in short:
        if seen([at]):
            out.append('<circle cx="%.5f" cy="%.5f" r="%.5f" fill="none" stroke="%s" stroke-width="%.5f"><title>%s</title></circle>'
                       % (*at, 12 * hair, SHORT, 2 * hair, "wire %d is %.4f mm short" % (wid, mm)))
    return "\n".join(out + ["</svg>"])

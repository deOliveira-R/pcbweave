"""A picture of a snapshot: pads, tracks, vias and keep-outs of chosen layers, with the nets to look at marked.

    python -m pcbweave.view SNAPSHOT.json -o OUT.svg [--window X0,Y0,X1,Y1] [--layers F.Cu,In2.Cu] [--mark NET,NET]
                                                    [--unrouted]

It exists to diagnose: a campaign names the nets the router left open, and the picture shows what stands between
their pads. Marked nets are drawn in MARK and labelled at their pads; --unrouted marks the nets the snapshot lists as
unrouted. Nothing here decides anything.
"""
from __future__ import annotations

import argparse
import html
import json

from . import snapshot as S

SUMMARY = "A picture of a snapshot: pads, tracks, vias and keep-outs of chosen layers, with nets marked."
# Drawing constants (chosen for legibility at SCALE; none of them is a board rule).
SCALE = 40.0                  # pixels per mm
LAYER_COLOURS = {"F.Cu": "#c83232", "In1.Cu": "#3c9a3c", "In2.Cu": "#c8a020", "B.Cu": "#3264c8"}
OTHER_LAYER = "#888888"
MARK = "#ff00ff"              # the nets to look at
PAPER = "#101014"
OUTLINE = "#e0e0e0"
KEEPOUT = "#ffffff"
VIA = "#d0d0d0"
REF_TEXT = "#b0b0b0"
PAD_OPACITY = 0.75
TRACK_OPACITY = 0.8
KEEPOUT_OPACITY = 0.12
REF_SIZE = 0.6                # mm
LABEL_SIZE = 0.45             # mm
MARGIN = 1.0                  # mm round the board when no window is given
MARK_GROW = 0.12              # mm: a marked pad's outline is drawn this much wider


def _points(polygon):
    return " ".join("%.3f,%.3f" % (x, y) for x, y in polygon)


def _pad_polygon(part, pad):
    """The pad's outline on the board (its local outline moved with the part), or a square of its size."""
    if pad.get("outline"):
        return [S.to_board(part, p) for p in pad["outline"]]
    w, h = pad["size"]
    return [(pad["x"] + dx * w / 2, pad["y"] + dy * h / 2) for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def svg(snapshot, window=None, layers=None, mark=()):
    """The picture as SVG text. window: (x0, y0, x1, y1) in mm; layers: names to draw (all copper layers if None);
    mark: net names to highlight."""
    names = [layer["name"] for layer in snapshot["layers"]]
    layers = [n for n in names if layers is None or n in layers]
    mark = set(mark)
    xs = [p[0] for p in snapshot["outline"]]
    ys = [p[1] for p in snapshot["outline"]]
    x0, y0, x1, y1 = window or (min(xs) - MARGIN, min(ys) - MARGIN, max(xs) + MARGIN, max(ys) + MARGIN)
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="%.3f %.3f %.3f %.3f">'
           % ((x1 - x0) * SCALE, (y1 - y0) * SCALE, x0, y0, x1 - x0, y1 - y0),
           '<rect x="%.3f" y="%.3f" width="%.3f" height="%.3f" fill="%s"/>' % (x0, y0, x1 - x0, y1 - y0, PAPER),
           '<polygon points="%s" fill="none" stroke="%s" stroke-width="0.08"/>' % (_points(snapshot["outline"]),
                                                                                    OUTLINE)]
    colour = lambda layer: LAYER_COLOURS.get(layer, OTHER_LAYER)
    for k in snapshot["keepouts"]:
        if set(k["layers"]) & set(layers):
            out.append('<polygon points="%s" fill="%s" fill-opacity="%.2f" stroke="%s" stroke-width="0.03"/>'
                       % (_points(k["polygon"]), KEEPOUT, KEEPOUT_OPACITY, KEEPOUT))
    labels = []
    for layer in reversed(layers):                                   # the first layer named is drawn on top
        for t in snapshot["tracks"]:
            if t["layer"] == layer:
                out.append('<line x1="%.3f" y1="%.3f" x2="%.3f" y2="%.3f" stroke="%s" stroke-width="%.3f" '
                           'stroke-linecap="round" stroke-opacity="%.2f"/>'
                           % (*t["start"], *t["end"], MARK if t["net"] in mark else colour(layer), t["width"],
                              TRACK_OPACITY))
        for ref, part in snapshot["parts"].items():
            for pad in part["pads"]:
                if layer not in pad["layers"]:
                    continue
                marked = pad["net"] in mark
                out.append('<polygon points="%s" fill="%s" fill-opacity="%.2f"%s/>'
                           % (_points(_pad_polygon(part, pad)), colour(layer), PAD_OPACITY,
                              ' stroke="%s" stroke-width="%.2f"' % (MARK, MARK_GROW) if marked else ""))
                if marked:
                    labels.append((pad["x"], pad["y"], "%s.%s %s" % (ref, pad["number"], pad["net"])))
    for v in snapshot["vias"]:
        if set(v["layers"]) & set(layers) or len(layers) == len(names):
            out.append('<circle cx="%.3f" cy="%.3f" r="%.3f" fill="%s" stroke="%s" stroke-width="0.04"/>'
                       % (*v["at"], v["diameter"] / 2, PAPER, MARK if v["net"] in mark else VIA))
    for ref, part in snapshot["parts"].items():
        if any(set(pad["layers"]) & set(layers) for pad in part["pads"]):
            out.append('<text x="%.3f" y="%.3f" font-size="%.2f" fill="%s" text-anchor="middle">%s</text>'
                       % (part["x"], part["y"], REF_SIZE, REF_TEXT, html.escape(ref)))
    for x, y, text in labels:
        out.append('<text x="%.3f" y="%.3f" font-size="%.2f" fill="%s">%s</text>'
                   % (x, y, LABEL_SIZE, MARK, html.escape(text)))
    return "\n".join(out + ["</svg>"])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pcbweave.view", description=SUMMARY)
    ap.add_argument("snapshot")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--window", help="X0,Y0,X1,Y1 in mm")
    ap.add_argument("--layers", help="layer names, the first drawn on top (default: every copper layer)")
    ap.add_argument("--mark", default="", help="nets to highlight")
    ap.add_argument("--unrouted", action="store_true", help="highlight the nets the snapshot lists as unrouted")
    a = ap.parse_args(argv)
    with open(a.snapshot) as f:
        snap = json.load(f)
    mark = {n for n in a.mark.split(",") if n} | (set(snap.get("unrouted") or ()) if a.unrouted else set())
    text = svg(snap, window=tuple(float(v) for v in a.window.split(",")) if a.window else None,
               layers=a.layers.split(",") if a.layers else None, mark=mark)
    with open(a.out, "w") as f:
        f.write(text)
    print("wrote %s (%d nets marked)" % (a.out, len(mark)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

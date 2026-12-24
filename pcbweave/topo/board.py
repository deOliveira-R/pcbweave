"""A snapshot's layers as sketch layers: every obstacle of the geometry kernel as a polygon.

    layers = build(kernel)            # {layer name: Layer} for the signal layers

The kernel's items are cores grown by a radius (a point, a segment or a polygon: vias, tracks and oval pads, rounded
pads). A round outline becomes a polygon with ARC_SIDES sides round the full circle, drawn *outside* the true
shape, so that copper drawn clear of the polygon is clear of the shape; the excess is at most the radius times
(1 / cos(pi / ARC_SIDES) - 1): 2.2 um on a 0.5 mm via.

A drilled pad or via is copper with a hole in it: another net keeps the larger of its clearance from the copper
and the hole's clearance less the ring of copper round the hole (`_ring`: the narrowest, whatever the pad's shape). A via keeps
so much, too, that its hole is far enough from another via's.
"""
from __future__ import annotations

import math

from ..geometry import Kernel
from ..geometry.items import STRICT, VIA
from ..geometry.primitives import core_distance, point_in_polygon, point_polygon_edges
from .layer import COPPER, VOID, Layer, Obstacle

ARC_SIDES = 24                  # sides of the polygon round a full circle (chosen: 2.2 um of excess on a 0.5 mm via)
SAME = 1e-9                     # mm: outline points closer than this are one point


def kernel(snapshot, pad_clearance=None, rule_set="drc"):
    """The board as the router plans on it: with all the copper the snapshot has, and every shape at least as large as it is."""
    return Kernel(snapshot, copper="all", rule_set=rule_set, pad_clearance=pad_clearance, outer=True)


def polygon(core_kind, core, radius):
    """The outline of a kernel item (a convex core grown by a radius) as a polygon."""
    pts = [core] if core_kind == "point" else list(core)
    if radius <= 0.0:
        return [tuple(p) for p in pts]
    r = radius / math.cos(math.pi / ARC_SIDES)
    out = []
    for k in range(ARC_SIDES):
        dx, dy = math.cos(2 * math.pi * k / ARC_SIDES), math.sin(2 * math.pi * k / ARC_SIDES)
        # the core's furthest points this way: one corner, or the two ends of a side square to the direction, taken
        # in the order the outline runs (anticlockwise as the directions turn)
        far = max(p[0] * dx + p[1] * dy for p in pts)
        for sx, sy in sorted((p for p in pts if p[0] * dx + p[1] * dy >= far - SAME), key=lambda p: -p[0] * dy + p[1] * dx):
            p = (sx + r * dx, sy + r * dy)
            if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > SAME:
                out.append(p)
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= SAME:
        out.pop()
    return out


def grown(outline, by):
    """An outline of any simple shape with every side moved out by `by`."""
    n = len(outline)
    turn = 1.0 if sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(outline, outline[1:] + outline[:1])) > 0 else -1.0
    out = []
    for k, (x, y) in enumerate(outline):
        a, b = outline[k - 1], outline[(k + 1) % n]
        # the outward normals of the two sides that meet here: the moved sides meet along their sum
        l, m = math.dist(a, (x, y)), math.dist((x, y), b)
        ux, uy = turn * (y - a[1]) / l, -turn * (x - a[0]) / l
        vx, vy = turn * (b[1] - y) / m, -turn * (b[0] - x) / m
        f = by / (1.0 + ux * vx + uy * vy)
        out.append((x + f * (ux + vx), y + f * (uy + vy)))
    return out


def _ring(it, hole):
    """The narrowest copper between a hole and the outline of the pad or via it is drilled in (negative: the hole
    reaches outside). Both are cores grown by a radius; the copper's core is convex, so the narrowest place is at
    an end of the hole's core."""
    ends = [hole.core] if hole.core_kind == "point" else list(hole.core)

    def inside(p):                      # how far inside the copper's core p lies (negative: outside it)
        if it.core_kind == "polygon" and point_in_polygon(p[0], p[1], it.core):
            return point_polygon_edges(p[0], p[1], it.core)
        return -core_distance("point", p, it.core_kind, it.core)
    return min(inside(p) for p in ends) + it.radius - hole.radius


def obstacles(kernel, layer):
    """The layer's obstacles: copper (pads, tracks, vias), holes that stand alone, keep-outs that forbid tracks."""
    b, R = kernel.board, kernel.rules
    out, copper_keys = [], set()
    holes = {h.key: h for h in b.holes if layer in h.layers}
    for it in b.copper:
        if layer in it.layers:
            clearance = it.against(layer)
            h = holes.get(it.key)
            if h is not None:
                ring = max(_ring(it, h), 0.0)
                clearance = max(clearance, R.hole_clearance - ring)
                if it.kind == VIA:              # (two new vias know each other as copper only: `Ground` has the holes that stand)
                    clearance = max(clearance, R.holes_apart(ring))
            shape = grown(it.core, it.radius) if it.traced else polygon(it.core_kind, it.core, it.radius)
            out.append(Obstacle(shape, it.net, clearance, COPPER, it.key,
                                core=[it.core] if it.core_kind == "point" else it.core, grow=it.radius))
            copper_keys.add(it.key)
    for h in b.holes:
        if layer in h.layers and h.key not in copper_keys:
            out.append(Obstacle(polygon(h.core_kind, h.core, h.radius), None, h.clearance, VOID, ("hole",) + tuple(h.key)))
    for z in b.keepouts:
        if "tracks" in z.info and layer in z.layers:
            out.append(Obstacle(polygon(z.core_kind, z.core, 0.0), None, STRICT, VOID, z.key))
    return out


def build(kernel, layers=None):
    """The rules as they are, with nothing added: copper may stand exactly at a clearance (`check.SLACK`)."""
    b = kernel.board
    names = layers or [l for l in b.layers if b.layer_role[l] == "signal"]
    out = {}
    for l in names:
        out[l] = Layer(obstacles(kernel, l), b.outline, b.cutouts, kernel.rules.edge)
    return out


def problem(kernel, layer, connections):
    """One layer of `replay.split`'s problems as a sketch layer and `route_all`'s connections (obstacle indices in
    place of item keys)."""
    L = build(kernel, [layer])[layer]
    index = {ob.key: i for i, ob in enumerate(L.obstacles)}
    return L, {name: (net, width, clearance, [index[k] for k in src], [index[k] for k in dst])
               for name, (net, width, clearance, src, dst) in connections.items()}

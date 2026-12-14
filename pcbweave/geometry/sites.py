"""Candidate via sites: every legal place for a via, on a grid, around a pad or inside a region.

The grid is the caller's: `step` (mm) names its pitch, and sites lie on multiples of it from the board origin
(x = i * step, y = j * step), so two calls with the same step give sites that line up. A site is legal when
Kernel.via says so for that net and via type, under the kernel's rule set (use rule_set "plan" for sites a step will
place: it adds the router's edge strip and keeps plain vias out of pads and paste).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..snapshot import r6
from .kernel import GEOM_EPS
from .primitives import core_distance, point_polygon


@dataclass(frozen=True)
class Site:
    at: tuple          # (x, y) on the board
    distance: float    # around a pad: the gap between the via's copper and the pad's (0 when they touch); in a region: 0
    margin: float      # the via's clearance margin there (Kernel.via)


def _grid_points(box, step):
    i0, i1 = math.ceil(box[0] / step), math.floor(box[2] / step)
    j0, j1 = math.ceil(box[1] / step), math.floor(box[3] / step)
    for j in range(j0, j1 + 1):
        for i in range(i0, i1 + 1):
            yield (r6(i * step), r6(j * step))


def around_pad(kernel, ref, index, via_type, step, reach, net=None):
    """Legal sites for a via serving pad `index` of part `ref`: grid points whose via copper lies within `reach` mm of
    the pad's copper edge (the via may touch the pad), nearest first. net: the via's net (default: the pad's)."""
    pad = kernel.board.snapshot["parts"][ref]["pads"][index]
    net = pad["net"] if net is None else net
    item = kernel.board.pad_items[(ref, index)]
    r = kernel.board.via_geometry(via_type)[0]
    out = []
    g = item.radius + r + reach
    box = (item.bbox[0] - r - reach, item.bbox[1] - r - reach, item.bbox[2] + r + reach, item.bbox[3] + r + reach)
    for p in _grid_points(box, step):
        d = core_distance("point", p, item.core_kind, item.core)
        if d > g:
            continue
        v = kernel.via(p, via_type, net)
        if v.legal:
            # the distance to the coordinates' resolution, as margins are: ties then hold wherever the pad lies
            out.append(Site(p, r6(max(d - item.radius - r, 0.0)), v.margin))
    out.sort(key=lambda s: (s.distance, -s.margin, s.at))
    return out


def in_region(kernel, region, via_type, net, step):
    """Legal sites for a via of `net` whose centre is inside `region` or on its boundary (a polygon, or a box [x0, y0, x1, y1]), in
    grid order (rows of increasing y, each of increasing x). Site.distance is 0 for every one of them."""
    if len(region) == 4 and not isinstance(region[0], (list, tuple)):
        x0, y0, x1, y1 = region
        poly = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    else:
        poly = [tuple(p) for p in region]
    box = (min(p[0] for p in poly), min(p[1] for p in poly), max(p[0] for p in poly), max(p[1] for p in poly))
    out = []
    for p in _grid_points(box, step):
        if point_polygon(p[0], p[1], poly) <= GEOM_EPS:
            v = kernel.via(p, via_type, net)
            if v.legal:
                out.append(Site(p, 0.0, v.margin))
    return out

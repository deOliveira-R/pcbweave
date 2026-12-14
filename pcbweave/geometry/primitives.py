"""Distances between the simple shapes every copper item is built from.

Every piece of copper, hole or area on a board is described here as a CORE grown by a RADIUS:
- a round via or circular pad: a point grown by its radius;
- a track or an oval pad: a straight segment grown by half its width;
- a rectangular pad: a polygon (radius 0); a rounded rectangle: a smaller rectangle grown by its corner radius;
- an area (keep-out) or any other pad shape: a polygon.

The gap between two such items is (distance between their cores) - (radius of one) - (radius of the other). So the
whole kernel needs only distances between points, segments and polygons. A polygon is solid: a point inside it is at
distance 0.

Two versions of each distance: scalar ones (plain Python, for single queries) and vectorised ones (numpy, from one
shape to many points at once, for rasters).
"""
from __future__ import annotations

import math

import numpy as np


# ---------------------------------------------------------------------------------------------------- scalar versions

def point_segment(px, py, ax, ay, bx, by):
    """Distance from point P to segment AB."""
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 == 0.0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / L2
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _orient(ax, ay, bx, by, cx, cy):
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def segments_cross(a, b, c, d):
    """Do segments AB and CD cross properly (each one's ends strictly on both sides of the other)? Touching ends and
    collinear overlaps are found by segment_segment's end-point distances instead."""
    d1 = _orient(c[0], c[1], d[0], d[1], a[0], a[1])
    d2 = _orient(c[0], c[1], d[0], d[1], b[0], b[1])
    d3 = _orient(a[0], a[1], b[0], b[1], c[0], c[1])
    d4 = _orient(a[0], a[1], b[0], b[1], d[0], d[1])
    return d1 * d2 < 0.0 and d3 * d4 < 0.0


def segment_segment(a, b, c, d):
    """Distance between segments AB and CD (0 when they touch or cross)."""
    if segments_cross(a, b, c, d):
        return 0.0
    return min(point_segment(a[0], a[1], c[0], c[1], d[0], d[1]), point_segment(b[0], b[1], c[0], c[1], d[0], d[1]),
               point_segment(c[0], c[1], a[0], a[1], b[0], b[1]), point_segment(d[0], d[1], a[0], a[1], b[0], b[1]))


def point_in_polygon(px, py, poly):
    """Even-odd rule; poly is a list of (x, y), closed implicitly."""
    inside = False
    n = len(poly)
    ax, ay = poly[n - 1]
    for bx, by in poly:
        if (ay > py) != (by > py) and px < (ax - bx) * (py - by) / (ay - by) + bx:
            inside = not inside
        ax, ay = bx, by
    return inside


def point_polygon_edges(px, py, poly):
    """Distance from P to the polygon's boundary (not 0 inside)."""
    best = math.inf
    n = len(poly)
    ax, ay = poly[n - 1]
    for bx, by in poly:
        d = point_segment(px, py, ax, ay, bx, by)
        if d < best:
            best = d
        ax, ay = bx, by
    return best


def point_polygon(px, py, poly):
    """Distance from P to a solid polygon: 0 inside."""
    if point_in_polygon(px, py, poly):
        return 0.0
    return point_polygon_edges(px, py, poly)


def segment_polygon(a, b, poly):
    """Distance from segment AB to a solid polygon: 0 when it enters or touches it."""
    if point_in_polygon(a[0], a[1], poly) or point_in_polygon(b[0], b[1], poly):
        return 0.0
    best = math.inf
    p = poly[-1]
    for q in poly:
        d = segment_segment(a, b, p, q)
        if d < best:
            best = d
            if d == 0.0:
                return 0.0
        p = q
    return best


def core_distance(kind_a, a, kind_b, b):
    """Distance between two cores: kind is 'point' ((x, y)), 'segment' (((x, y), (x, y))) or 'polygon' ([(x, y)...]).
    The first core must be a point or a segment (a query); the second may be any kind."""
    if kind_a == "point":
        if kind_b == "point":
            return math.hypot(a[0] - b[0], a[1] - b[1])
        if kind_b == "segment":
            return point_segment(a[0], a[1], b[0][0], b[0][1], b[1][0], b[1][1])
        return point_polygon(a[0], a[1], b)
    if kind_b == "point":
        return point_segment(b[0], b[1], a[0][0], a[0][1], a[1][0], a[1][1])
    if kind_b == "segment":
        return segment_segment(a[0], a[1], b[0], b[1])
    return segment_polygon(a[0], a[1], b)


# ----------------------------------------------------------------------------------------- vectorised (many points)

def points_segment(px, py, ax, ay, bx, by):
    """Distance from each point (arrays px, py) to segment AB."""
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 == 0.0:
        return np.hypot(px - ax, py - ay)
    t = np.clip(((px - ax) * dx + (py - ay) * dy) / L2, 0.0, 1.0)
    return np.hypot(px - (ax + t * dx), py - (ay + t * dy))


def points_in_polygon(px, py, poly):
    """Even-odd rule for each point."""
    inside = np.zeros(np.shape(px), dtype=bool)
    ax, ay = poly[-1]
    for bx, by in poly:
        if ay != by:
            cross = ((ay > py) != (by > py)) & (px < (ax - bx) * (py - by) / (ay - by) + bx)
            inside ^= cross
        ax, ay = bx, by
    return inside


def points_polygon(px, py, poly):
    """Distance from each point to a solid polygon (0 inside)."""
    best = np.full(np.shape(px), np.inf)
    ax, ay = poly[-1]
    for bx, by in poly:
        np.minimum(best, points_segment(px, py, ax, ay, bx, by), out=best)
        ax, ay = bx, by
    best[points_in_polygon(px, py, poly)] = 0.0
    return best


def points_core(px, py, kind, core):
    """Distance from each point to a core of any kind."""
    if kind == "point":
        return np.hypot(px - core[0], py - core[1])
    if kind == "segment":
        return points_segment(px, py, core[0][0], core[0][1], core[1][0], core[1][1])
    return points_polygon(px, py, core)


def arc_points(start, mid, end, max_error):
    """A circular arc through start, mid and end as a polyline whose chords stay within max_error of the arc."""
    (x1, y1), (x2, y2), (x3, y3) = start, mid, end
    d = 2.0 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if d == 0.0:                       # the three points are in line: the "arc" is straight
        return [tuple(start), tuple(end)]
    s1, s2, s3 = x1 * x1 + y1 * y1, x2 * x2 + y2 * y2, x3 * x3 + y3 * y3
    cx = (s1 * (y2 - y3) + s2 * (y3 - y1) + s3 * (y1 - y2)) / d
    cy = (s1 * (x3 - x2) + s2 * (x1 - x3) + s3 * (x2 - x1)) / d
    r = math.hypot(x1 - cx, y1 - cy)
    a1, a2, a3 = (math.atan2(y - cy, x - cx) for x, y in (start, mid, end))
    sweep = (a3 - a1) % (2 * math.pi)
    if (a2 - a1) % (2 * math.pi) > sweep:          # the arc goes the other way round
        sweep -= 2 * math.pi
    step = 2.0 * math.acos(max(-1.0, 1.0 - max_error / r)) if r > max_error else math.pi
    n = max(1, int(math.ceil(abs(sweep) / step)))
    pts = [(cx + r * math.cos(a1 + sweep * k / n), cy + r * math.sin(a1 + sweep * k / n)) for k in range(n + 1)]
    pts[0], pts[-1] = tuple(start), tuple(end)
    return pts

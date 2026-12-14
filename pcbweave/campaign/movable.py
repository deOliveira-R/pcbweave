"""Which parts a part_shift may move: parts whose pads have room to move, and no copper attached to them.

A part_shift moves each free part by up to settings.PART_SHIFT_MM along x and y, so a pad can end up
PART_SHIFT_MM * sqrt(2) (the "reach") away from where it was, in any direction. A part is held in place when:

- it is fixed (snapshot `fixed`: a hand-placed or mechanical part);
- any copper of the board (a track or a via, locked or not, of any net) on one of its pads' layers comes within the
  technology's copper clearance plus the reach of one of its pads. That covers copper ending on the pad, copper
  passing across it (moving the pad would leave the copper behind) and copper of another net just outside it
  (moving the pad could break the clearance);
- another part's pad on a shared layer is within the clearance plus twice the reach (both parts may move);
- a pad is within the technology's copper-to-edge clearance plus the reach of the board's outline or a cut-out;
- a pad is within the reach of a rule area that forbids pads or footprints on its layer (one the part carries
  itself moves with it and does not count).

Copper zones (planes and pours) do not hold a part: they are refilled after the shift. The check is plain geometry
on the snapshot: polygons and segments, distances in mm. An arc track is taken as its two chords (start-mid,
mid-end); the arc bulges past them by its sagitta, which a reach measured in hundredths of a millimetre does not
cover for a large arc, so a board with arcs near free parts should be checked after the shift (the campaign's DRC
of each run's round-0 board does that).
"""
from __future__ import annotations

import math

from .. import snapshot as S
from ..schemas import technology as T
from .settings import PART_SHIFT_MM

# Rule areas that a moved pad must not enter (snapshot keepouts' `forbids`); tracks, vias and zone fills are the
# router's and the filler's business, not a placed part's.
PAD_KEEPOUTS = ("pads", "footprints")


def reach(limit=PART_SHIFT_MM):
    """The furthest a pad moves when x and y each move by at most `limit`: the diagonal."""
    return limit * math.sqrt(2)


def copper_clearance(tech):
    """The largest copper-to-copper clearance the technology names (its rule and every net class): a moved pad keeps
    at least this from any copper, whatever the nets' classes."""
    return max([tech["rules"]["min_clearance"]] + [c["clearance"] for c in tech["classes"].values()])


# ---------------------------------------------------------------- plane geometry


def _point_segment(p, a, b):
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _segments_cross(a, b, c, d):
    """True if segment ab and segment cd cross at a point inside both (a touch is found by the distances)."""
    d1, d2, d3, d4 = _cross(c, d, a), _cross(c, d, b), _cross(a, b, c), _cross(a, b, d)
    return d1 * d2 < 0 and d3 * d4 < 0


def segment_distance(a, b, c, d):
    """Shortest distance between segment ab and segment cd (0 when they touch or cross)."""
    if _segments_cross(a, b, c, d):
        return 0.0
    return min(_point_segment(a, c, d), _point_segment(b, c, d), _point_segment(c, a, b), _point_segment(d, a, b))


def _edges(polygon):
    return list(zip(polygon, polygon[1:] + polygon[:1]))


def polygon_segment(polygon, a, b):
    """Shortest distance from a closed polygon (its inside included) to segment ab."""
    if S.inside(a, polygon) or S.inside(b, polygon):
        return 0.0
    return min(segment_distance(p, q, a, b) for p, q in _edges(polygon))


def polygon_distance(one, other):
    """Shortest distance between two closed polygons (0 when they overlap or one holds the other)."""
    if S.inside(one[0], other) or S.inside(other[0], one):
        return 0.0
    return min(polygon_segment(one, p, q) for p, q in _edges(other))


def outline_distance(polygon, outline):
    """Shortest distance from a polygon to the edges of an outline (the polygon may lie inside the outline)."""
    return min(polygon_segment(polygon, p, q) for p, q in _edges(outline))


def _box(points, grow=0.0):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs) - grow, min(ys) - grow, max(xs) + grow, max(ys) + grow


def _boxes_meet(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


# ---------------------------------------------------------------- the board's obstacles


def _copper(snapshot):
    """[(label, set of layers, [segments] or point, half width)] of every track and via on the board."""
    out = []
    for t in snapshot["tracks"]:
        points = [t["start"], t["mid"], t["end"]] if "mid" in t else [t["start"], t["end"]]
        out.append(("track of net %s on %s" % (t["net"], t["layer"]), {t["layer"]}, list(zip(points, points[1:])),
                    t["width"] / 2))
    for v in snapshot["vias"]:
        out.append(("via of net %s" % v["net"], set(S.via_span(snapshot, v)), [(v["at"], v["at"])], v["diameter"] / 2))
    return out


def _pads(snapshot):
    """[(ref, pad number, set of layers, board-frame outline)] of every pad that has an outline."""
    return [(ref, q["number"], set(q["layers"]), S.pad_outline(p, q))
            for ref, p in sorted(snapshot["parts"].items()) for q in p["pads"] if q["outline"]]


def _face_layer(snapshot, face):
    return next(l["name"] for l in snapshot["layers"] if l["face"] == face)


def held_parts(snapshot, limit=PART_SHIFT_MM, tech=None):
    """{ref: why} of every part that is not fixed but may not move by `limit` (module docstring). tech: the
    resolved technology (default: the snapshot's own, from the technology files)."""
    tech = tech or T.resolve(snapshot["technology"])
    r, clearance, edge = reach(limit), copper_clearance(tech), tech["rules"]["copper_edge_clearance"]
    copper, pads = _copper(snapshot), _pads(snapshot)
    edges = [("the board outline", snapshot["outline"])] + [("a cut-out", c) for c in snapshot["cutouts"]]
    keepouts = [k for k in snapshot["keepouts"] if set(k["forbids"]) & set(PAD_KEEPOUTS)]
    held = {}
    for ref, number, layers, outline in pads:
        part = snapshot["parts"][ref]
        if part["fixed"] or ref in held:
            continue
        near = _box(outline, clearance + 2 * r + max([c[3] for c in copper], default=0.0))
        why = None
        for label, on, segments, half in copper:
            if why is None and on & layers and _boxes_meet(near, _box([p for s in segments for p in s])):
                gap = min(polygon_segment(outline, a, b) for a, b in segments) - half
                if gap < clearance + r:
                    why = "%s is %.3f mm from pad %s" % (label, max(gap, 0.0), number)
        for other, other_number, on, other_outline in pads:
            if why is None and other != ref and on & layers and _boxes_meet(near, _box(other_outline)):
                gap = polygon_distance(outline, other_outline)
                if gap < clearance + 2 * r:
                    why = "pad %s of %s is %.3f mm from pad %s" % (other_number, other, gap, number)
        for label, polygon in edges:
            if why is None and outline_distance(outline, polygon) < edge + r:
                why = "pad %s is within %.3f mm of %s" % (number, edge + r, label)
        face_layer = _face_layer(snapshot, part["face"])
        for k in keepouts:
            if why is None and k["part"] != ref and (
                    ("pads" in k["forbids"] and layers & set(k["layers"]) and polygon_distance(outline, k["polygon"]) < r)
                    or ("footprints" in k["forbids"] and face_layer in k["layers"]
                        and polygon_distance(S.courtyard(part), k["polygon"]) < r)):
                why = "part is within %.3f mm of rule area '%s'" % (r, k["name"])
        if why is not None:
            held[ref] = why
    return dict(sorted(held.items()))


def free_parts(snapshot, limit=PART_SHIFT_MM, tech=None, held=None):
    """The parts a part_shift may move, sorted: not fixed and not held (held: held_parts' answer, if already known)."""
    held = held_parts(snapshot, limit, tech) if held is None else held
    return sorted(ref for ref, p in snapshot["parts"].items() if not p["fixed"] and ref not in held)

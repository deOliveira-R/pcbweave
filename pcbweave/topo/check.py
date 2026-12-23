"""Is a drawing legal copper? Every drawn piece against the layer's obstacles and the other nets' pieces.

    bad = shortfalls(sketch, lines, slack)      # [(wire id, (x, y), mm short)]

A piece keeps half its width and a clearance from an obstacle of another net (the larger of the two clearances;
an obstacle that is no copper: its own), and from a piece of another net. An obstacle is its true shape (its core
grown by a radius), not the polygon the mesh was cut from, which stands a little outside it. `slack`: how far short
a piece may fall (the router's own: SLACK). The point returned is the middle of the piece. This is the sketch's own
test of a drawing; the board's rules proper are the geometry kernel's and KiCad's.
"""
from __future__ import annotations

import math

from ..geometry.items import DRC_EPSILON, UNIT
from .layer import COPPER, GONE, _inside

BUCKET = 1.0            # mm: side of a bucket of the index (chosen: about one small part)
# mm by which a drawing may stand nearer than a rule asks: what KiCad lets pass, less what writing two coppers in whole
# units may bring them nearer. The plan keeps the rules exactly, so all that can fall short is how an arc is drawn
# (`draw.ARC_SAG`)
SLACK = DRC_EPSILON - math.sqrt(2) * UNIT


def point_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    d2 = dx * dx + dy * dy
    t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / d2))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def segment_gap(a, b, c, d):
    """Distance between segments a-b and c-d (0 when they cross)."""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
        return 0.0
    return min(point_segment(a, c, d), point_segment(b, c, d), point_segment(c, a, b), point_segment(d, a, b))


def nearest_on(a, b, p, q):
    """(distance, the point of segment p-q nearest to segment a-b)."""
    def foot(x, u, v):
        dx, dy = v[0] - u[0], v[1] - u[1]
        d2 = dx * dx + dy * dy
        t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((x[0] - u[0]) * dx + (x[1] - u[1]) * dy) / d2))
        f = (u[0] + t * dx, u[1] + t * dy)
        return math.hypot(x[0] - f[0], x[1] - f[1]), f
    return min(foot(a, p, q), foot(b, p, q), (foot(p, a, b)[0], p), (foot(q, a, b)[0], q))


class Walls:
    """A layer's walls (`_walls`) apart by what may change: its first obstacles' and its rims', which never do, and
    the planted vias, which come and go."""

    def __init__(self, layer):
        self.first, self.rims = _walls(layer.obstacles[:layer.first]), _walls(layer.rims)
        self.most = max([ob.clearance for ob in layer.obstacles[:layer.first] + layer.rims] + [0.0])


def obstacle_hits(sketch, lines, slack=0.0, walls=None, kept=None):
    """[(wire id, piece index, the nearest point of the obstacle's wall, the distance the piece's middle line must
    keep from it)] for every piece nearer an obstacle of another net than it may be (`_walls`: the true shape).
    walls: the layer's `Walls`, when it is asked more than once. kept: {a line and the planted vias near it: its
    hits}, what was answered before (and is here)."""
    L = sketch.layer
    walls, kept = walls or Walls(L), {} if kept is None else kept
    planted = [ob for ob in L.obstacles[L.first:] if ob.kind != GONE]
    most = max([walls.most] + [ob.clearance for ob in planted])
    values = [(tuple(ob.core or ()), ob.grow, tuple(ob.polygon), ob.clearance, ob.kind, ob.net, ob.also) for ob in planted]
    out = []
    for wid, line in lines.items():
        w = sketch.wires[wid]
        reach = w.width / 2.0 + max(most, w.clearance)
        far = reach + abs(slack)
        xs, ys = [p[0] for p in line], [p[1] for p in line]
        x0, y0, x1, y1 = min(xs) - far, min(ys) - far, max(xs) + far, max(ys) + far
        near = [k for k, ob in enumerate(planted)
                if ob.bbox[0] <= x1 and ob.bbox[2] >= x0 and ob.bbox[1] <= y1 and ob.bbox[3] >= y0]
        ask = (tuple(line), w.net, w.width, w.clearance, reach, slack, tuple([values[k] for k in near]))
        hits = kept.get(ask)
        if hits is None:
            # (first the layer's own, then the vias, then the rims: the order of `Layer.standing`)
            hits = kept[ask] = _hits(w, line, reach, slack, (walls.first, _walls([planted[k] for k in near]), walls.rims))
        out += [(wid,) + hit for hit in hits]
    return out


def _hits(w, line, reach, slack, indexes):
    """One line's hits (`obstacle_hits`) on the walls of these indexes."""
    out = []
    for k, (a, b) in enumerate(zip(line, line[1:])):
        seen = set()
        for cell in cells(a, b, reach):
            for walls in indexes:
                for ob, p, q, grow in walls.get(cell, ()):
                    if (id(ob), p, q) in seen or ob.same(w.net):
                        continue
                    seen.add((id(ob), p, q))
                    need = grow + w.width / 2.0 + (max(w.clearance, ob.clearance) if ob.kind == COPPER else ob.clearance)
                    gap, at = nearest_on(a, b, p, q)
                    if gap < need - slack:
                        out.append((k, at, need))
    return out


def _walls(obstacles):
    """cell -> [(obstacle, a, b, grow)]: the obstacle's true shape is everything within `grow` of its walls a-b (the
    sides of its core, or of its outline where nothing is grown; a point core is a wall of no length)."""
    walls = {}
    for ob in obstacles:
        if ob.core and ob.grow > 0.0:
            c, grow = ob.core, ob.grow
            sides = [(c[0], c[0])] if len(c) == 1 else [(c[0], c[1])] if len(c) == 2 else list(zip(c, c[1:] + c[:1]))
        else:
            sides, grow = list(zip(ob.polygon, ob.polygon[1:] + ob.polygon[:1])), 0.0
        for a, b in sides:
            for cell in cells(a, b, grow):
                walls.setdefault(cell, []).append((ob, a, b, grow))
    return walls


def cells(a, b, reach):
    x0, x1 = min(a[0], b[0]) - reach, max(a[0], b[0]) + reach
    y0, y1 = min(a[1], b[1]) - reach, max(a[1], b[1]) + reach
    return [(i, j) for i in range(int(x0 // BUCKET), int(x1 // BUCKET) + 1)
            for j in range(int(y0 // BUCKET), int(y1 // BUCKET) + 1)]


RIM_STEP = 0.05         # mm between the points of a copper's outline tried in `leaves` (chosen: well under any
                        # clearance, so a place to leave by is not stepped over)


def leaves(L, ob, width, clearance, slack=0.0, walls=None):
    """Can a wire of this width and clearance leave the layer's copper `ob` at all: is there a point of its
    outline where the wire's end, standing there, keeps its distance from everything of another net, as
    `shortfalls` asks of a drawn piece? Where there is none, no way from this copper is legal at that width,
    whatever else is on the board. walls: `_walls(L.standing())`, when many are asked."""
    walls = _walls(L.standing()) if walls is None else walls
    most = max([o.clearance for o in L.standing()] + [clearance])
    sides = list(zip(ob.polygon, ob.polygon[1:] + ob.polygon[:1]))
    for a, b in sides:
        n = max(1, math.ceil(math.hypot(b[0] - a[0], b[1] - a[1]) / RIM_STEP))
        for i in range(n):
            at = (a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
            clear = True
            for cell in cells(at, at, width / 2.0 + most):
                for other, p, q, grow in walls.get(cell, ()):
                    if other is ob or (other.kind == COPPER and other.net == ob.net):
                        continue
                    need = grow + width / 2.0 + (max(clearance, other.clearance) if other.kind == COPPER
                                                 else other.clearance)
                    if need - slack - point_segment(at, p, q) > 0.0:
                        clear = False
                        break
                if not clear:
                    break
            if clear:
                return True
    return False


def _beyond(L, w, v, a, b):
    """The part of piece a-b of wire w that is outside the copper that both it and wire v are the same as (two
    wires that keep apart and end on one pad meet inside it, and there both are that pad), or None when no part
    is. The whole piece where there is no such copper."""
    for ob in L.standing():
        if not (ob.same(w.net) and ob.same(v.net)) or ob.bbox[0] > max(a[0], b[0]) or ob.bbox[2] < min(a[0], b[0]) \
                or ob.bbox[1] > max(a[1], b[1]) or ob.bbox[3] < min(a[1], b[1]):
            continue
        ins = [_inside(ob.polygon, *p) for p in (a, b)]
        if all(ins):
            return None
        if any(ins):
            # where the piece crosses the outline, farthest from the end that is inside
            dx, dy = b[0] - a[0], b[1] - a[1]
            ts = []
            for p, q in zip(ob.polygon, ob.polygon[1:] + ob.polygon[:1]):
                ex, ey = q[0] - p[0], q[1] - p[1]
                den = dx * ey - dy * ex
                if den:
                    t = ((p[0] - a[0]) * ey - (p[1] - a[1]) * ex) / den
                    s = ((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / den
                    if 0.0 <= t <= 1.0 and 0.0 <= s <= 1.0:
                        ts.append(t)
            if ts:
                t = max(ts) if ins[0] else min(ts)
                at = (a[0] + t * dx, a[1] + t * dy)
                a, b = (at, b) if ins[0] else (a, at)
    return a, b


def shortfalls(sketch, lines, slack=0.0):
    L = sketch.layer
    walls = _walls(L.standing())
    pieces = [(sketch.wires[wid], a, b) for wid, line in lines.items() for a, b in zip(line, line[1:])]
    most = max([w.width / 2.0 + w.clearance for w, _, _ in pieces] + [ob.clearance for ob in L.standing()] + [0.0])
    near = {}                       # cell -> [piece index]
    for k, (w, a, b) in enumerate(pieces):
        for cell in cells(a, b, 0.0):
            near.setdefault(cell, []).append(k)
    bad = []
    for k, (w, a, b) in enumerate(pieces):
        worst = 0.0
        seen_walls, seen = set(), set()
        for cell in cells(a, b, w.width / 2.0 + most):
            for ob, p, q, grow in walls.get(cell, ()):
                if (id(ob), p, q) in seen_walls or ob.same(w.net):
                    continue
                seen_walls.add((id(ob), p, q))
                need = grow + w.width / 2.0 + (max(w.clearance, ob.clearance) if ob.kind == COPPER else ob.clearance)
                worst = max(worst, need - slack - segment_gap(a, b, p, q))
            for j in near.get(cell, ()):
                v, c, d = pieces[j]
                if j in seen or v.net == w.net:
                    continue
                seen.add(j)
                need = w.width / 2.0 + v.width / 2.0 + max(w.clearance, v.clearance)
                short = need - slack - segment_gap(a, b, c, d)
                if short > worst:
                    mine, theirs = _beyond(L, w, v, a, b), _beyond(L, v, w, c, d)
                    if mine and theirs:
                        worst = max(worst, need - slack - segment_gap(*mine, *theirs))
        if worst > 0.0:
            bad.append((w.id, ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0), worst))
    return bad

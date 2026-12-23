"""Copper from a sketch: every wire pulled tight, like a rubber band, round the mesh points it passes.

    lines, tight = draw(sketch)        # {wire id: [(x, y), ...]}, and the places where a wire had no room

The sketch's order gives every wire, on every side it crosses, a distance it keeps from each end of the side: the
clearance to the copper at that point, then the widths and clearances of the wires between, then half its own
width (the rules of `Sketch._need`: neighbours of one net lie on each other, a wire may lie on its own net's
copper). The two distances fit on the side exactly when `side_short` is zero, and no wire's distances depend on
where another wire is drawn: wires round one point come out as arcs one pitch apart.

So each mesh point a wire passes is a disc the wire stays out of, on a known hand: the point is to the wire's left
or to its right, by the direction it crosses the side. The wire is the shortest line from its start to its end
that passes every disc on the right hand: straight pieces tangent to discs, joined by arcs round them (Dai, Dayan
and Staepelaere's rubber-band sketch, 1991). A first pull through the crossed sides alone, each narrowed to the
wire's limits (the funnel algorithm), says which points the line bends round and in which order; then, until
nothing changes, the disc a straight piece cuts deepest is added and a disc the line no longer bends round is
dropped.

An arc is drawn as straight pieces, their corners outside the arc so that no piece cuts into the disc, and at
most ARC_SAG outside it. A wire starts and ends inside its own copper: half its width in from the outline
where the copper is that big, else at the copper's core.

What this does not check is a cut the sketch does not check either: two discs too near each other that are not
the two ends of one mesh side. Such a place is returned in `tight`; it is a missing room rule in the sketch, not
something to mend here. The drawn copper is tested against the true shapes (the geometry kernel, KiCad).
"""
from __future__ import annotations

import math

from .check import SLACK, Walls, cells, obstacle_hits, point_segment
from .layer import COPPER

ARC_SAG = SLACK / 2                # mm: the corners of an arc's straight pieces lie at most this far outside the
                                   # arc (half of what a drawing may fall short: two arcs that face each other may both
                                   # stick out, so what has room is never short for the way an arc is drawn)
ARC_STEP = math.radians(15.0)      # the largest turn of one straight piece, however small the arc
END_INSET = 0.5                    # the first pull lets a wire out of its copper at least this share of its width
                                   # from the ends of the side (chosen: half a width)
WALL_HALVINGS = 30                 # steps in the search for the stretch of a copper's side too near a board edge
                                   # (chosen: each step keeps 2/3 or 1/2 of the stretch, so to well under 1 nm)
INSET_HALVINGS = 12                # halvings in the search for how far inside a copper narrower than a track its
                                   # end can lie (chosen: to 1/4096 of the half width)
SAME = 1e-6                        # mm: points closer than this are one point
PINNED = 1e-5                      # mm: a wire's distance from its own copper that moves less than this has settled
FIT = 1e-6                         # mm: a disc cut by less than this is not cut
STRAIGHT = 1e-9                    # radians: a turn smaller than this the wrong way is no turn
SWEEP_SLOP = math.radians(30.0)    # a wire may turn this much further round a shape than from the first side it
                                   # crosses there to the last (chosen: one corner's step of a via's polygon, 15
                                   # degrees, at each end)
PASSES = 12                        # drawings at most, each with the last one's distances and pushes
KEPT_LINES = 20_000                # lines remembered for one layer before they are forgotten (chosen: a layer of a
                                   # hundred wires, two hundred times over; some tens of MB)
CHANGES = 6                        # discs added or dropped per disc of a wire before the pull gives up


def _unit(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    return (dx / n, dy / n), n


def _offsets(wires, first):
    """Distance of each wire's centre from a point, the wires in order from it; first(w): the distance of the
    first wire's centre (its clearance and half its width, or nothing on its own copper). Neighbours of one net
    lie on each other, one track there: they share a centre and take the room of the widest of them, as
    `Sketch._need` counts it."""
    runs = []                       # [the wires of one net that lie on each other]
    for w in wires:
        if runs and runs[-1][0].net == w.net:
            runs[-1].append(w)
        else:
            runs.append([w])
    out, last = [], None
    for run in runs:
        wide = max(run, key=lambda w: w.width)
        # (from the point: as far as the one of them that must stand farthest; on their own copper only the
        # first has a drawn distance, `draw`'s `apart`)
        at = max(first(w) for w in run) if last is None else \
            out[-1] + last.width / 2.0 + max(last.clearance, wide.clearance) + wide.width / 2.0
        out += [at] * len(run)
        last = wide
    return out


def _funnel(start, end, portals):
    """The shortest line from start to end through the portals [(left point, right point)], in order (left: to the
    left of the wire as it passes). Returns its corners [(point, portal index, "L" or "R")]: the funnel algorithm
    (Lee and Preparata 1984; this form after Mononen's)."""
    def turn(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def same(a, b):
        return abs(a[0] - b[0]) < SAME and abs(a[1] - b[1]) < SAME
    ps = list(portals) + [(end, end)]
    out = []
    apex = left = right = start
    li = ri = -1
    i = 0
    while i < len(ps):
        nl, nr = ps[i]
        if turn(apex, right, nr) >= 0.0:                    # the right edge of the funnel moves in
            if same(apex, right) or turn(apex, left, nr) <= 0.0:    # (a point on the funnel's edge is in it)
                right, ri = nr, i
            else:                                           # ... past the left edge: the left point is a corner
                out.append((left, li, "L"))
                apex = right = left
                i = ri = li
                i += 1
                continue
        if turn(apex, left, nl) <= 0.0:
            if same(apex, left) or turn(apex, right, nl) >= 0.0:
                left, li = nl, i
            else:
                out.append((right, ri, "R"))
                apex = left = right
                i = li = ri
                i += 1
                continue
        i += 1
    return out


def _tangent(a, b):
    """The straight piece from disc a to disc b, each (centre, radius, hand: +1 when the centre is to the left of
    the wire): (point leaving a, point reaching b, direction), or None when the discs are too near for one."""
    (ca, ra, sa), (cb, rb, sb) = a, b
    dx, dy = cb[0] - ca[0], cb[1] - ca[1]
    k = sb * rb - sa * ra
    d2 = dx * dx + dy * dy
    if d2 == 0.0 or d2 < k * k - FIT * FIT:
        return None
    run = math.sqrt(max(0.0, d2 - k * k))
    d = ((run * dx + k * dy) / d2, (run * dy - k * dx) / d2)
    n = (-d[1], d[0])                                   # the wire's left
    return ((ca[0] - sa * ra * n[0], ca[1] - sa * ra * n[1]), (cb[0] - sb * rb * n[0], cb[1] - sb * rb * n[1]), d)


def _turn(din, dout, hand):
    return hand * math.atan2(din[0] * dout[1] - din[1] * dout[0], din[0] * dout[0] + din[1] * dout[1])


def _band(start, end, last, discs, on):
    """The shortest line from start to end past the discs (first, last, centre, radius, hand, sweep): first, last
    are the crossings where the wire passes that point; sweep: how far round the disc's middle the sketch takes
    the wire in all (radians, the bending way positive), which tells a turn of 270 degrees from one of 90 the
    other way. `on`: [(disc index, crossing)] the line is known to bend round, in order (from the first pull);
    `last`: the wire's last crossing. Discs the line cuts are added, discs it bends away from dropped, until
    nothing changes. Discs next to each other in `on` that are one circle (the corners of a via) are one bend.
    Returns (points, [(disc or None, mm missing)], the arcs [(centre, radius, hand, first angle, turn,
    crossing)], and each point's crossing)."""
    point = lambda p: (p, 0.0, 1)
    on, tight, gone = list(on), [], set()

    def bends_of():
        """[first, last] index in `on` of each bend: a run of discs that are one circle."""
        out = []
        for j, (k, _) in enumerate(on):
            if out and discs[on[out[-1][1]][0]][2:5] == discs[k][2:5] and discs[k][3] > 0.0:
                out[-1][1] = j
            else:
                out.append([j, j])
        return out

    def pieces_of(bends):
        chain = [point(start)] + [discs[on[a][0]][2:5] for a, _ in bends] + [point(end)]
        return [_tangent(a, b) for a, b in zip(chain, chain[1:])]

    def turn_at(pieces, g, bends):
        """The turn of the g-th bend. The directions give it up to a whole turn: a turn the wrong way is the long
        way round (more than half a turn the right way) when the sketch takes the wire that far round the
        circle's middle, and a circle the line bends away from when it does not."""
        d = discs[on[bends[g][0]][0]]
        turn = _turn(pieces[g][2], pieces[g + 1][2], d[4])
        if turn < 0.0 and turn + 2.0 * math.pi <= d[5] + SWEEP_SLOP:
            turn += 2.0 * math.pi
        return turn

    def drop(bend):
        for k, _ in on[bend[0]:bend[1] + 1]:
            gone.add(k)
        del on[bend[0]:bend[1] + 1]

    for _ in range(CHANGES * (len(discs) + 1)):
        bends = bends_of()
        pieces = pieces_of(bends)
        if any(p is None for p in pieces):
            # two discs overlap: the smaller of the pair is left out, and reported
            j = next(j for j, p in enumerate(pieces) if p is None)
            pair = [x for x in (j - 1, j) if 0 <= x < len(bends)]
            if not pair:                                # the wire starts and ends at one point
                return [start, end], tight, [], [0, last]
            x = min(pair, key=lambda x: discs[on[bends[x][0]][0]][3])
            d = discs[on[bends[x][0]][0]]
            tight.append((d, d[3]))
            drop(bends[x])
            continue
        # a circle the line bends away from is not needed
        worst, away = -STRAIGHT, None
        for g in range(len(bends)):
            turn = turn_at(pieces, g, bends)
            if turn < worst:
                worst, away = turn, g
        if away is not None:
            drop(bends[away])
            continue
        # the disc a straight piece cuts deepest joins (among those the wire passes along that piece)
        deepest, add = FIT, None
        used = {k for k, _ in on} | gone
        for j, (p, q, d) in enumerate(pieces):
            lo = on[bends[j - 1][1]][1] if j > 0 else 0
            hi = on[bends[j][0]][1] if j < len(bends) else last
            reach = math.hypot(q[0] - p[0], q[1] - p[1])
            for k, (f, l, c, r, s, _) in enumerate(discs):
                if k in used or l < lo or f > hi:
                    continue
                along = (c[0] - p[0]) * d[0] + (c[1] - p[1]) * d[1]
                if 0.0 < along < reach:
                    cut = r - s * (d[0] * (c[1] - p[1]) - d[1] * (c[0] - p[0]))
                    if cut > deepest:
                        deepest, add = cut, (bends[j - 1][1] + 1 if j > 0 else 0, k, min(max((f + l) / 2.0, lo), hi))
        if add is None:
            break
        on.insert(add[0], (add[1], add[2]))
    else:
        tight.append((None, 0.0))
    bends = bends_of()
    pieces = pieces_of(bends)
    if any(p is None for p in pieces):
        return [start, end], tight + [(None, 0.0)], [], [0, last]
    pts, marks, arcs = [start], [0], []
    for g, (a, b) in enumerate(bends):
        c, r, s = discs[on[a][0]][2:5]
        turn = max(0.0, turn_at(pieces, g, bends))
        if r == 0.0 or turn == 0.0:
            pts.append(pieces[g][1])
            marks.append(on[a][1])
            continue
        step = min(ARC_STEP, 2.0 * math.acos(r / (r + ARC_SAG)))
        m = max(1, math.ceil(turn / step - 1e-9))
        a0 = math.atan2(pieces[g][1][1] - c[1], pieces[g][1][0] - c[0])
        out = r / math.cos(turn / m / 2.0)
        for i in range(m):
            ang = a0 + s * turn * (i + 0.5) / m
            pts.append((c[0] + out * math.cos(ang), c[1] + out * math.sin(ang)))
            marks.append(on[a][1] + (on[b][1] - on[a][1]) * (i + 0.5) / m)
        arcs.append((c, r, s, a0, turn, on[a][1]))
    pts.append(end)
    marks.append(last)
    return pts, tight, arcs, marks


def _to_line(c, line):
    best = math.inf
    for a, b in zip(line, line[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        d2 = dx * dx + dy * dy
        t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((c[0] - a[0]) * dx + (c[1] - a[1]) * dy) / d2))
        best = min(best, math.hypot(c[0] - a[0] - t * dx, c[1] - a[1] - t * dy))
    return best


def _nearest(c, line):
    """(distance, piece index, the point) of the line's nearest point to c."""
    best = (math.inf, 0, line[0])
    for k, (a, b) in enumerate(zip(line, line[1:])):
        dx, dy = b[0] - a[0], b[1] - a[1]
        d2 = dx * dx + dy * dy
        t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((c[0] - a[0]) * dx + (c[1] - a[1]) * dy) / d2))
        q = (a[0] + t * dx, a[1] + t * dy)
        d = math.hypot(c[0] - q[0], c[1] - q[1])
        if d < best[0]:
            best = (d, k, q)
    return best


def _inset(poly, by):
    """A convex polygon with every side moved in by `by`; None when nothing is left."""
    n = len(poly)
    area = sum(poly[k][0] * poly[(k + 1) % n][1] - poly[(k + 1) % n][0] * poly[k][1] for k in range(n))
    turn = 1.0 if area > 0.0 else -1.0
    lines = []
    for k in range(n):
        (ax, ay), (bx, by_) = poly[k], poly[(k + 1) % n]
        (dx, dy), _ = _unit((ax, ay), (bx, by_))
        nx, ny = -dy * turn, dx * turn                      # into the polygon
        lines.append(((ax + nx * by, ay + ny * by), (dx, dy)))
    out = []
    for k in range(n):
        (p, d), (q, e) = lines[k - 1], lines[k]
        den = d[0] * e[1] - d[1] * e[0]
        if abs(den) < 1e-12:
            out.append(q)
            continue
        t = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den
        out.append((p[0] + t * d[0], p[1] + t * d[1]))
    # a side that now runs the other way has been squeezed out
    for k in range(n):
        ox, oy = poly[(k + 1) % n][0] - poly[k][0], poly[(k + 1) % n][1] - poly[k][1]
        if (out[(k + 1) % n][0] - out[k][0]) * ox + (out[(k + 1) % n][1] - out[k][1]) * oy < 0.0:
            return None
    return out


def _edges_by(L, ob, width):
    """[(p, q, need)]: the sides of what no wire enters (the board's edges, holes, areas without tracks:
    `Layer.closed`) that reach the obstacle, and how far the middle line of a track of this width keeps from them."""
    xs, ys = [p[0] for p in ob.polygon], [p[1] for p in ob.polygon]
    out = []
    for rim in L.closed:
        need = rim.clearance + width / 2.0
        box = (min(xs) - need, min(ys) - need, max(xs) + need, max(ys) + need)
        n = len(rim.polygon)
        for k in range(n):
            p, q = rim.polygon[k], rim.polygon[(k + 1) % n]
            if max(p[0], q[0]) >= box[0] and min(p[0], q[0]) <= box[2] and max(p[1], q[1]) >= box[1] \
                    and min(p[1], q[1]) <= box[3]:
                out.append((p, q, need))
    return out


def _anchor(ob, q, width, walls=()):
    """Where a track of this width that comes out of the copper at q should end: the nearest point that is half a
    width inside the copper's outline, where the copper is that big; else the nearest point as far inside as the
    copper goes (of its core, where that is a point or a line; the middle of its outline when it has none).
    walls: [(p, q, need)], lines the end keeps `need` from and has none of between it and q (what no wire enters
    may cut into the copper: a slotted pad, a pad at the board's edge, one that a strip without tracks crosses).
    Where no point as far inside does, the nearest of the copper's outline that does (a track that ends there is
    joined to it: `check.leaves` asks the same); where none does, the nearest as if there were no walls."""
    core = ob.core
    if not core:
        return sum(p[0] for p in ob.polygon) / len(ob.polygon), sum(p[1] for p in ob.polygon) / len(ob.polygon)
    if len(core) > 2 and width / 2.0 > ob.grow:
        by = width / 2.0 - ob.grow
        inner = _inset(core, by)
        if inner is None:
            # the copper is narrower than the track: as far inside as there is copper, and there the point nearest
            # q (its middle may lie beyond other copper from q: a long pad entered at one end)
            least, most = 0.0, by
            for _ in range(INSET_HALVINGS):
                mid = (least + most) / 2.0
                least, most = (least, mid) if _inset(core, mid) is None else (mid, most)
            inner = _inset(core, least)
        core = inner or core
    best, legal = _nearest_end(core, q, walls)
    return legal or _nearest_end(ob.polygon, q, walls)[1] or best


def _nearest_end(corners, q, walls):
    """(the point nearest q of a point, a line or a polygon's sides, given by its corners; the nearest that a track
    from q may end at, `_anchor`'s walls regarded, or None)."""
    best, legal = (math.inf, corners[0]), (math.inf, None)
    for a, b in zip(corners, corners[1:] + corners[:1]) if len(corners) > 2 else [(corners[0], corners[-1])]:
        dx, dy = b[0] - a[0], b[1] - a[1]
        d2 = dx * dx + dy * dy
        at = lambda t: (a[0] + t * dx, a[1] + t * dy)
        t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / d2))
        p = at(t)
        best = min(best, (math.hypot(q[0] - p[0], q[1] - p[1]), p))
        # the stretches of this side too near a wall (the distance to a wall along a line has one lowest point,
        # and rises on both sides of it): the point nearest q is t itself, or the end of the stretch t lies in
        shut = [x for x in (_too_near(at, wall) for wall in walls) if x]
        for u in [t] + [x for lo, hi in shut for x in (lo, hi)]:
            if 0.0 <= u <= 1.0 and not any(lo < u < hi for lo, hi in shut) \
                    and not any(_cross(q, at(u), p1, p2) for p1, p2, _ in walls):
                legal = min(legal, (math.hypot(q[0] - at(u)[0], q[1] - at(u)[1]), at(u)))
    return best[1], legal[1]


def _too_near(at, wall):
    """(lo, hi): the stretch of the line `at(t)`, t in 0..1 and a little beyond, nearer than `need` to the wall
    (p, q, need); None when no point of it is."""
    p, r, need = wall
    far = lambda t: point_segment(at(t), p, r)
    lo, hi = 0.0, 1.0
    for _ in range(WALL_HALVINGS):                # the nearest point: the distance falls, then rises
        m1, m2 = lo + (hi - lo) / 3.0, hi - (hi - lo) / 3.0
        lo, hi = (lo, m2) if far(m1) < far(m2) else (m1, hi)
    low = (lo + hi) / 2.0
    if far(low) >= need:
        return None
    ends = []
    for out in (0.0, 1.0):
        if far(out) < need:
            ends.append(out - 1.0 if out == 0.0 else out + 1.0)     # shut to the end of the side, and past it
            continue
        inside, outside = low, out
        for _ in range(WALL_HALVINGS):
            mid = (inside + outside) / 2.0
            inside, outside = (mid, outside) if far(mid) < need else (inside, mid)
        ends.append(outside)
    return ends[0], ends[1]


def _bearing(c, radius, v, q):
    """The direction, seen from c, of the point where the circle of that radius about c cuts the side v-q (v
    inside the circle): where a wire that goes round c at that radius crosses the side. A side that ends inside
    the circle: the direction of its end q."""
    dx, dy = q[0] - v[0], q[1] - v[1]
    fx, fy = v[0] - c[0], v[1] - c[1]
    a, b, k = dx * dx + dy * dy, 2.0 * (fx * dx + fy * dy), fx * fx + fy * fy - radius * radius
    disc = b * b - 4.0 * a * k
    t = 1.0 if a == 0.0 or disc < 0.0 else min(1.0, max(0.0, (-b + math.sqrt(disc)) / (2.0 * a)))
    return math.atan2(fy + t * dy, fx + t * dx)


def _cross(p, q, a, b):
    """Where the piece p-q crosses the side a-b; None when it does not."""
    rx, ry, sx, sy = q[0] - p[0], q[1] - p[1], b[0] - a[0], b[1] - a[1]
    den = rx * sy - ry * sx
    if abs(den) < 1e-15:
        return None
    t = ((a[0] - p[0]) * sy - (a[1] - p[1]) * sx) / den
    u = ((a[0] - p[0]) * ry - (a[1] - p[1]) * rx) / den
    if -1e-9 <= t <= 1.0 + 1e-9 and -1e-9 <= u <= 1.0 + 1e-9:
        return p[0] + t * rx, p[1] + t * ry
    return None


class Drawn:
    """What drawing one layer has worked out so far, by all that it was worked out from: a wire's line by the sides
    it crosses and what it keeps from their ends (`_pull`), the wires' places on a side by the wires (`_stand`), a line's hits by the line and the copper near it
    (`check.obstacle_hits`). The same question has the same answer, so a drawing made with it is the drawing made
    without: most wires of a layer are not touched when one of them is tried another way. For one layer (its first
    obstacles and its rims are not part of the question), and kept by whoever draws that layer again."""

    def __init__(self):
        self.pulls, self.stands, self.hits, self.walls = {}, {}, {}, None

    def room(self, layer):
        """Make room when full, and the layer's walls where they are not known yet."""
        for kept in (self.pulls, self.stands, self.hits):
            if len(kept) >= KEPT_LINES:
                kept.clear()
        if self.walls is None:
            self.walls = Walls(layer)


def draw(sketch, drawn=None):
    """drawn: the layer's `Drawn`, when it is drawn more than once.

    The drawing is repeated (PASSES times at most) until two things settle:

    - A wire next to a point of its own copper has no distance to keep from it, and the wires beyond are placed as
      if it lay on the point. It need not; so each such wire's drawn distance from the point takes the place of
      nothing.
    - A wire's arc round a point reaches beyond the triangles at that point, to wires that cross no side there
      and so have no disc for it. Such a wire, when it comes nearer the arc than the two may be, gets the disc:
      the arc's point, the arc's radius and their pitch (a wire pushes the next one out, as rubber bands do).
      The points where a wire comes out of its copper and where it ends push in the same way, and so does copper of
      another net at the point a piece comes too near it. Whether there is room for a push is a cut the sketch does not
      check yet."""
    L = sketch.layer
    apart = {}                          # (wire id, point) -> the wire's drawn distance from its own copper's point
    pushed = {}                         # wire id -> {point: (first crossing, last, centre, radius, hand)}: discs from
                                        # other wires, for the stretch of the wire between those crossings: the piece
                                        # or pieces that came too near (where on it the next line passes the disc is not known)
    joins = sketch.joins()
    drawn = drawn or Drawn()
    for _ in range(PASSES):
        drawn.room(L)
        lines, tight, arcs, marks, outside = _draw(sketch, joins, apart, pushed, drawn)
        new = {}
        for e, xs in sketch.cross.items():
            for v, x in ((e[0], xs[:1]), (e[1], xs[-1:])):
                if len(xs) > 1 and L.is_own(v, sketch.wires[x[0][0]].net):
                    wid = x[0][0]
                    new[(wid, v)] = _to_line(L.xy[v], outside[_bearer(joins, *x[0])])
        changed = any(abs(d - apart.get(k, 0.0)) > PINNED for k, d in new.items())
        apart = new
        index = {}                      # cell -> [(wire id, piece index)]
        for wid, ln in lines.items():
            for k, (p0, p1) in enumerate(zip(ln, ln[1:])):
                for cell in cells(p0, p1, 0.0):
                    index.setdefault(cell, []).append((wid, k))
        widest = max((w.width / 2.0 + w.clearance for w in sketch.wires.values()), default=0.0)
        for a, found in arcs.items():
            wa = sketch.wires[a]
            for c, r, s, a0, turn, _ in found:
                # points along the arc (its point itself, where a wire comes out of its copper)
                m = max(1, math.ceil(turn / ARC_STEP)) if r > 0.0 else 0
                along = [(c[0] + r * math.cos(a0 + s * turn * i / m), c[1] + r * math.sin(a0 + s * turn * i / m))
                         for i in range(m + 1)] if m else [c]
                seen = set()
                for at in along:
                    for cell in cells(at, at, wa.width / 2.0 + wa.clearance + widest):
                        for b, k in index.get(cell, ()):
                            wb = sketch.wires[b]
                            if wb.net == wa.net or (b, k) in seen:
                                continue
                            pitch = wa.width / 2.0 + max(wa.clearance, wb.clearance) + wb.width / 2.0
                            p0, p1 = lines[b][k], lines[b][k + 1]
                            d, _, q = _nearest(at, [p0, p1])
                            # too near the arc, and beyond it (a wire inside the arc is there by the order)
                            if d >= pitch - FIT or math.hypot(q[0] - c[0], q[1] - c[1]) <= r:
                                continue
                            seen.add((b, k))
                            hand = 1 if (p1[0] - p0[0]) * (c[1] - p0[1]) - (p1[1] - p0[1]) * (c[0] - p0[0]) > 0.0 else -1
                            old = pushed.setdefault(b, {}).get(c)
                            if old is None or old[3] < r + pitch - FIT:
                                pushed[b][c] = (marks[b][k], marks[b][k + 1], c, r + pitch, hand)
                                changed = True
                            elif marks[b][k] < old[0] or marks[b][k + 1] > old[1]:
                                # (another piece than the one the push was made for: it is for that one too)
                                pushed[b][c] = (min(old[0], marks[b][k]), max(old[1], marks[b][k + 1]), *old[2:])
                                changed = True
        # copper of another net pushes too: the point of it a piece comes too near is a disc for that wire
        for b, k, at, need in obstacle_hits(sketch, lines, -FIT, drawn.walls, drawn.hits):
            at = (round(at[0], 6), round(at[1], 6))
            p0, p1 = lines[b][k], lines[b][k + 1]
            hand = 1 if (p1[0] - p0[0]) * (at[1] - p0[1]) - (p1[1] - p0[1]) * (at[0] - p0[0]) > 0.0 else -1
            old = pushed.setdefault(b, {}).get(at)
            if old is None or old[3] < need - FIT:
                pushed[b][at] = (marks[b][k], marks[b][k + 1], at, need, hand)
                changed = True
        if not changed:
            break
    else:
        tight.append((("passes", PASSES), 0.0))
    return lines, tight


def _closest(p, q, a, b):
    """(distance, the point of segment p-q) nearest segment a-b, of the ends of the two."""
    def foot(x, u, v):
        dx, dy = v[0] - u[0], v[1] - u[1]
        t = max(0.0, min(1.0, ((x[0] - u[0]) * dx + (x[1] - u[1]) * dy) / ((dx * dx + dy * dy) or 1.0)))
        return u[0] + t * dx, u[1] + t * dy
    return min((math.dist(x, y), x) for x, y in ((p, foot(p, a, b)), (q, foot(q, a, b)), (foot(a, p, q), a), (foot(b, p, q), b)))


def _bearer(joins, wid, i):
    """The wire whose line is the copper of crossing i of wire `wid`: the wire itself on its own part, else the
    wire it lies on there (`Sketch.joins`), and so on."""
    while True:
        base, top, a, b = joins[wid]
        if base <= i <= top:
            return wid
        wid, i = a if i < base else b       # (the trunk's crossing where they part; beyond it the two go side by
                                            # side, so the trunk bears this crossing if it bears that one, or its
                                            # own trunk does, which then runs the same way from there)


def _stand(sketch, e, ws, own):
    """([(distance from e[0], distance from e[1]) of each wire's middle], [(the middle of the rounds at that end, how
    far the end is from it) at each end]) for the wires `ws` that cross side e, in order from e[0]. own: for each, its
    drawn distance from either end where that is a point of its own copper (`draw`'s `apart`)."""
    L = sketch.layer

    def at_point(v, dist):
        return lambda w: dist[w.id] if L.is_own(v, w.net) else L.clearance_at(v, w.net, w.clearance) + w.width / 2.0
    near = _offsets(ws, at_point(e[0], {w.id: d[0] for w, d in zip(ws, own)}))
    far = _offsets(ws[::-1], at_point(e[1], {w.id: d[1] for w, d in zip(ws, own)}))[::-1]
    # (the wires the point is the same copper as keep nothing from it themselves, those of them that lie on
    # each other: `apart` is for the wires beyond)
    for v, offs, order in ((e[0], near, range(len(ws))), (e[1], far, range(len(ws) - 1, -1, -1))):
        for k in order:
            if not L.is_own(v, ws[k].net) or ws[k].net != ws[order[0]].net:
                break
            offs[k] = 0.0
    row = sketch.row(e)
    if row is not None:
        # a side of copper that wires end through which keep apart from others of its net (a star's middle):
        # each has its own point of the side, where the sketch counts it
        near, far = row, [L.length(*e) - a for a in row]
    # the middle of the rounds at each end: the true copper's core point, when the nearest wire keeps a
    # clearance from the point (its own net's wire lies on the point itself)
    return list(zip(near, far)), [(L.xy[v], 0.0) if L.is_own(v, first.net) else L.hub_at(v, first.net, first.clearance)
                                  for v, first in ((e[0], ws[0]), (e[1], ws[-1]))]


def _draw(sketch, joins, apart, pushed, drawn):
    L = sketch.layer
    tight = []

    # every crossing's distance from the two ends of its side, and the middle of the rounds at each end
    reach, hubs = {}, {}
    for e, xs in sketch.cross.items():
        ws = [sketch.wires[x[0]] for x in xs]
        own = tuple([(apart.get((w.id, e[0]), 0.0), apart.get((w.id, e[1]), 0.0)) for w in ws])
        ask = (e, own, tuple([(w.net, w.width, w.clearance) for w in ws]))
        stood = drawn.stands.get(ask)
        if stood is None:
            stood = _stand(sketch, e, ws, own)
            if e[0] < L.mesh.n and e[1] < L.mesh.n:     # (a planted via's points are other points the next time)
                drawn.stands[ask] = stood
        for x, at in zip(xs, stood[0]):
            reach[(e, x)] = at
        hubs[(e, e[0])], hubs[(e, e[1])] = stood[1]

    lines, arcs, every, outside = {}, {}, {}, {}
    for wid in sorted(sketch.wires):            # (a branch after the wire it lies on: `Sketch.joins`)
        w = sketch.wires[wid]
        # the wire's own copper: its sides from `base` on, and at an end where it joins another wire of its net,
        # the point where that wire's line crosses the side they part at (a tee)
        base, top, *trunks = joins[wid]
        path = w.path[base:top + 1]
        last = len(path) - 1
        tees = []
        for e, trunk in zip((path[0], path[last]), trunks):
            at = None
            if trunk is not None:
                ln = lines[_bearer(joins, *trunk)]
                at = next((x for x in (_cross(p, q, L.xy[e[0]], L.xy[e[1]]) for p, q in zip(ln, ln[1:])) if x), None)
                if at is None:
                    # (the trunk's line does not cross that side: beside its copper a line comes out where it
                    # will, and it may pass a side's end exactly. Then where it is nearest the side)
                    at = min((_closest(p, q, L.xy[e[0]], L.xy[e[1]]) for p, q in zip(ln, ln[1:])), key=lambda x: x[0])[1]
            tees.append(at)
        sides = tuple([(e, L.xy[e[0]], L.xy[e[1]], reach.get((e, (w.id, base + i)), (0.0, 0.0)), hubs.get((e, e[0])),
                        hubs.get((e, e[1]))) for i, e in enumerate(path)])
        ask = (w.width, sides, tuple(tees),
               tuple([None if tee is not None else _Shape(_copper_at(L, e, w.net)) for e, tee in zip((path[0], path[last]), tees)]),
               tuple(pushed.get(w.id, {}).values()))
        pulled = drawn.pulls.get(ask)
        if pulled is None:
            pulled = drawn.pulls[ask] = _pull(L, *ask)
        line, short, found, along, outs, between = pulled
        tight += short
        # where the wire comes out of its copper, and where it ends in it (its round end stands out of copper that
        # is narrower than the wire), it pushes like an arc of no radius, all the way round
        outside[w.id] = [outs[0], *between, outs[1]]               # the part of the wire off its own copper
        arcs[w.id] = found + [(p, 0.0, 1, 0.0, 2.0 * math.pi, i) for p, i in
                              ((outs[0], 0), (outs[1], last), (line[0], 0), (line[-1], last))]
        lines[w.id] = list(line)
        every[w.id] = along
    return lines, tight, arcs, every, outside


class _Shape:
    """A copper's shape alone, equal to any other of the same shape (a planted via is another object each time)."""
    __slots__ = ("polygon", "core", "grow", "_value")

    def __init__(self, ob):
        self.polygon, self.core, self.grow = ob.polygon, ob.core, ob.grow
        self._value = (tuple(ob.polygon), tuple(ob.core or ()), ob.grow)

    def __eq__(self, other):
        return self._value == other._value

    def __hash__(self):
        return hash(self._value)


def _copper_at(L, e, net):
    """The copper of `net` behind side e of the mesh."""
    return next(L.obstacles[k] for u, v in (e, e[::-1]) for k in L.solid.get(L.mesh.side.get((u, v)), ())
                if k >= 0 and L.obstacles[k].same(net))


def _pull(L, width, sides, tees, shapes, pushes):
    """One wire pulled tight, from all that its line depends on (and the layer's rims, which never change): its width;
    sides: the sides it crosses, each (its key, its two ends' places, what the wire's middle keeps from each end, the
    middle of the round at each end and how far the end is from it); tees: where each end joins another wire, or
    None; shapes: the copper (`_Shape`) at each end that is no tee; pushes: the discs other wires and copper push
    it with. Returns (the line, the places with no room, its arcs, the crossing of each point of the line, where it
    comes out of its copper at either end, the points between those)."""
    path, last = [side[0] for side in sides], len(sides) - 1
    tight = []
    gates, hands = [], []
    for i, (e, o, far, reach, _, _) in enumerate(sides):
        d, n = _unit(o, far)
        tee = tees[0] if i == 0 else tees[1] if i == last else None
        if tee is not None:
            lo = hi = min(n, max(0.0, (tee[0] - o[0]) * d[0] + (tee[1] - o[1]) * d[1]))
        elif i in (0, last):
            # (on the side of its copper: beside whatever else ends through that side and keeps apart from it)
            inset = min(END_INSET * width, n / 2.0)
            lo, hi = (max(inset, x) for x in reach)
            hi = n - hi
            if lo > hi:
                lo = hi = (lo + hi) / 2.0
        else:
            lo, hi = reach
            hi = n - hi
            if lo > hi + FIT:
                tight.append((("side", e), lo - hi))
            if lo > hi:
                lo = hi = (lo + hi) / 2.0
        gates.append((o, d, lo, hi))
        # the hand of the side's first end: the wire leaves the triangle whose third corner is `back`, and an
        # end of the side is to its left when the turn from it (seen from the side's middle) to `back` is
        # anticlockwise (on its first side the wire has only the triangle ahead: the other way round)
        _, u, v = sides[i - 1 if i else 1][:3]
        back = v if sides[i - 1 if i else 1][0][0] in e else u
        mid, c = (o[0] + d[0] * n / 2.0, o[1] + d[1] * n / 2.0), o
        hand = 1 if (c[0] - mid[0]) * (back[1] - mid[1]) - (c[1] - mid[1]) * (back[0] - mid[0]) > 0.0 else -1
        hands.append(hand if i > 0 else -hand)
    # the wire runs from the middle of the copper it starts on to the middle of the copper it ends on
    anchors = []
    for shape, g, tee in ((shapes[0], gates[0], tees[0]), (shapes[1], gates[last], tees[1])):
        if tee is not None:
            anchors.append(tee)
            continue
        m = (g[2] + g[3]) / 2.0
        anchors.append(_anchor(shape, (g[0][0] + m * g[1][0], g[0][1] + m * g[1][1]), width,
                               _edges_by(L, shape, width)))
    # a first pull through the sides alone, each narrowed to the wire's limits on it: its corners are the
    # points the wire bends round, in order, and it says where the wire comes out of its copper
    portals = []
    for (o, d, lo, hi), hand in zip(gates, hands):
        a, b = (o[0] + lo * d[0], o[1] + lo * d[1]), (o[0] + hi * d[0], o[1] + hi * d[1])
        portals.append((a, b) if hand == 1 else (b, a))
    corners = _funnel(anchors[0], anchors[1], portals)
    first = [anchors[0]] + [c[0] for c in corners] + [anchors[1]]
    start = next((x for x in (_cross(p, q, sides[0][1], sides[0][2]) for p, q in zip(first, first[1:])) if x), portals[0][0])
    end = next((x for x in (_cross(p, q, sides[last][1], sides[last][2]) for p, q in zip(first[::-1], first[-2::-1])) if x), portals[last][0])
    # the discs: each end of each crossed side, with the hand it is on; a point passed over a run of sides is
    # one disc, of the largest radius it has along the run. The corners of one round shape (a via's polygon)
    # are discs about its middle, all one circle: `_band` draws them as one arc
    runs = {1: [], -1: []}
    rounds = {1: None, -1: None}     # per hand, the round being gone about: [centre, last side, bearing, [sweep]]
    for i in range(last + 1):
        e, *ends, reach, hub, hub2 = sides[i]
        for k, r, hand in zip((0, 1), reach, (hands[i], -hands[i])):
            if i in (0, last) and (r == 0.0 or tees[i and 1] is not None):
                continue        # (on the side of its copper a wire is held only to its point of a side it
                                # shares with wires it keeps apart from)
            run = runs[hand]
            v, (c, more) = e[k], (hub, hub2)[k]
            # how far round a round shape's middle the wire goes, side by side: it may go most of the way
            # round a via, which the directions it comes and goes by do not tell from the short way
            at = _bearing(c, r + more, ends[k], ends[1 - k]) if more > 0.0 else 0.0
            rnd = rounds[hand]
            if more > 0.0 and rnd and rnd[1] >= i - 1 and math.hypot(c[0] - rnd[0][0], c[1] - rnd[0][1]) <= SAME:
                rnd[3][0] += hand * math.remainder(at - rnd[2], 2.0 * math.pi)
                rnd[1], rnd[2] = i, at
            else:
                rnd = rounds[hand] = [c, i, at, [0.0]]
            if run and run[-1][5] == v and run[-1][1] == i - 1:
                run[-1][1], run[-1][3] = i, max(run[-1][3], r + more)
            else:
                run.append([i, i, c, r + more, hand, v, rnd[3]])
    discs = sorted([tuple(d[:6]) + (d[6][0],) for run in runs.values() for d in run]
                   + [(g, h, c, r, hand, None, 0.0) for g, h, c, r, hand in pushes], key=lambda d: d[:5])
    on = []
    for _, i, side in corners:
        if 0 < i < last:
            v = path[i][0] if (side == "L") == (hands[i] == 1) else path[i][1]
            k = next((k for k, d in enumerate(discs) if d[5] == v and d[0] <= i <= d[1]), None)
            if k is not None and all(k != x for x, _ in on):
                on.append((k, i))
    # (the points of its own copper that it passes on its first and last sides keep it on the right hand of
    # them; which side of that copper it comes out through is then free)
    pts, bad, found, marks = _band(anchors[0], anchors[1], last, [d[:5] + (d[6],) for d in discs], on)
    outs = [_cross(pts[0], pts[1], sides[0][1], sides[0][2]) or start,
            _cross(pts[-1], pts[-2], sides[last][1], sides[last][2]) or end]
    tight += [(("disc", d[2] if d else None), short) for d, short in bad]
    clean, kept = [pts[0]], [marks[0]]
    for q, m in zip(pts[1:], marks[1:]):
        if math.hypot(q[0] - clean[-1][0], q[1] - clean[-1][1]) > SAME:
            clean.append(q)
            kept.append(m)
    return tuple(clean), tight, found, kept, outs, pts[1:-1]

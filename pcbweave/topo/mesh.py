"""A constrained Delaunay triangulation, exact: the plane of one copper layer cut into triangles whose corners are the
corners of the obstacles and whose sides include every obstacle side.

Coordinates are integers (the snapshot's 1 nm), and every test (which side of a line, inside a circle) is done in
Python's whole numbers, so no answer depends on rounding: three pads in a row are exactly in a row.

    points, segments = planarize(points, segments)     # no two segments cross, no point lies inside a segment
    m = Mesh(points)                                   # Delaunay triangulation of the points
    m.constrain(u, v)                                  # make u-v a side (flips the sides that cross it)

A triangle is a tuple (a, b, c) of point indices, anticlockwise in a frame with y up (the board's y points down:
the mesh does not care, as long as one convention is kept), and always named with its smallest index first, so a
triangle is one dictionary key wherever it is met. `side[(u, v)]` is the triangle that has the directed
side u -> v, so the triangle across a side (u, v) is `side.get((v, u))`.

A mesh can change after it is built: `add_point` and `split` (or `split_side`) put a point inside a triangle
(or a side), `flip` turns the side
between two triangles, `merge` takes a point with three sides out again. These are the three moves by which a point
(a via) comes and goes; the sketch moves its wires with each (`remesh`).

The triangulation is Delaunay before constraints are applied (Bowyer-Watson: a new point removes the triangles
whose circumcircle holds it and is joined to the rim of the hole). Constraints are then forced in by flipping the
sides that cross them (Sloan 1993); the result is a constrained triangulation, not re-optimised: the sketch needs
the obstacle sides to be there, not well-shaped triangles.
"""
from __future__ import annotations

# how far outside the points' box the three helper corners lie, in box sizes (chosen: far enough that no real
# point's circumcircle test is disturbed by the helper triangle's shape)
SUPER_REACH = 20
BUCKET = 1_000_000          # nm: side of a bucket of planarize's spatial index (chosen: about one small part)


def orient(a, b, c):
    """> 0 when a, b, c turn anticlockwise (y up), < 0 clockwise, 0 in a line. Exact for integer points."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def in_circle(a, b, c, d):
    """> 0 when d lies inside the circle through a, b, c (anticlockwise), 0 on it. Exact for integer points."""
    ax, ay = a[0] - d[0], a[1] - d[1]
    bx, by = b[0] - d[0], b[1] - d[1]
    cx, cy = c[0] - d[0], c[1] - d[1]
    return ((ax * ax + ay * ay) * (bx * cy - by * cx) - (bx * bx + by * by) * (ax * cy - ay * cx)
            + (cx * cx + cy * cy) * (ax * by - ay * bx))


def crosses(a, b, c, d):
    """Do the open segments a-b and c-d cross at one point inside both?"""
    o1, o2 = orient(a, b, c), orient(a, b, d)
    if (o1 > 0) == (o2 > 0) or o1 == 0 or o2 == 0:
        return False
    o3, o4 = orient(c, d, a), orient(c, d, b)
    return (o3 > 0) != (o4 > 0) and o3 != 0 and o4 != 0


def _inside(a, b, p):
    """Is p on the segment a-b, strictly between its ends?"""
    if orient(a, b, p) != 0:
        return False
    if a[0] != b[0]:
        return min(a[0], b[0]) < p[0] < max(a[0], b[0])
    return min(a[1], b[1]) < p[1] < max(a[1], b[1])


def _buckets(box):
    for i in range(box[0] // BUCKET, box[2] // BUCKET + 1):
        for j in range(box[1] // BUCKET, box[3] // BUCKET + 1):
            yield i, j


def planarize(points, segments):
    """(points, segments) with every crossing made a shared point and every point that lies inside a segment made
    one of its ends, so the segments can all be sides of one triangulation. points: integer (x, y); segments: pairs
    of point indices. Equal points are merged; a crossing point is rounded to the integer grid, and the pass repeats
    until nothing is left to cut (a rounded point bends its two segments by under a unit, which can make a new cut)."""
    index, pts = {}, []

    def point(p):
        p = (int(p[0]), int(p[1]))
        if p not in index:
            index[p] = len(pts)
            pts.append(p)
        return index[p]

    segs = set()
    for u, v in segments:
        a, b = point(points[u]), point(points[v])
        if a != b:
            segs.add((min(a, b), max(a, b)))
    for p in points:
        point(p)
    while True:
        seg_list = sorted(segs)
        grid, pgrid = {}, {}
        for k, (u, v) in enumerate(seg_list):
            a, b = pts[u], pts[v]
            for cell in _buckets((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))):
                grid.setdefault(cell, []).append(k)
        for i, p in enumerate(pts):
            pgrid.setdefault((p[0] // BUCKET, p[1] // BUCKET), []).append(i)
        cuts = {}
        for cell, ks in grid.items():
            for k in ks:
                u, v = seg_list[k]
                for i in pgrid.get(cell, ()):
                    if i != u and i != v and _inside(pts[u], pts[v], pts[i]):
                        cuts.setdefault(k, set()).add(i)
            for x in range(len(ks)):
                for y in range(x):
                    k, j = ks[x], ks[y]
                    (a, b), (c, d) = seg_list[k], seg_list[j]
                    if len({a, b, c, d}) == 4 and crosses(pts[a], pts[b], pts[c], pts[d]):
                        pa, pb, pc, pd = pts[a], pts[b], pts[c], pts[d]
                        den = (pb[0] - pa[0]) * (pd[1] - pc[1]) - (pb[1] - pa[1]) * (pd[0] - pc[0])
                        num = (pc[0] - pa[0]) * (pd[1] - pc[1]) - (pc[1] - pa[1]) * (pd[0] - pc[0])
                        # the crossing point, rounded to the nearest unit (whole-number arithmetic throughout)
                        x0 = pa[0] + _round_div((pb[0] - pa[0]) * num, den)
                        y0 = pa[1] + _round_div((pb[1] - pa[1]) * num, den)
                        i = point((x0, y0))
                        for s, (e, f) in ((k, (a, b)), (j, (c, d))):
                            if i != e and i != f:
                                cuts.setdefault(s, set()).add(i)
        if not cuts:
            return pts, seg_list
        for k, on in cuts.items():
            u, v = seg_list[k]
            segs.discard((u, v))
            a = pts[u]
            chain = [u] + sorted(on, key=lambda i: ((pts[i][0] - a[0]) ** 2 + (pts[i][1] - a[1]) ** 2, i)) + [v]
            for p, q in zip(chain, chain[1:]):
                if p != q:
                    segs.add((min(p, q), max(p, q)))


def _round_div(n, d):
    """n / d rounded to the nearest whole number (halves away from zero), in whole numbers."""
    if d < 0:
        n, d = -n, -d
    return (2 * n + d) // (2 * d) if n >= 0 else -((-2 * n + d) // (2 * d))


class Mesh:
    """The triangulation of a set of integer points (module docstring). `points` holds three helper corners at the
    end (indices n, n+1, n+2), far outside: every real point is inside the helper triangle, and triangles that touch
    a helper corner lie outside the points' hull."""

    def __init__(self, points):
        self.points = [(int(x), int(y)) for x, y in points]
        self.n = n = len(self.points)
        if len(set(self.points)) != n:
            raise ValueError("Mesh: equal points (planarize merges them)")
        xs, ys = [p[0] for p in self.points], [p[1] for p in self.points]
        cx, cy = (min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2
        r = SUPER_REACH * max(max(xs) - min(xs), max(ys) - min(ys), 1)
        self.points += [(cx - 2 * r, cy - r), (cx + 2 * r, cy - r), (cx, cy + 2 * r)]
        self.side = {}                 # (u, v) -> the triangle (a, b, c) holding the directed side u -> v
        self.constrained = set()       # (min(u, v), max(u, v)) of every forced side
        self._spoke = {}               # point -> a point it was last joined to (`around` starts there if it still is)
        self._add((n, n + 1, n + 2))
        self._last = (n, n + 1, n + 2)
        for i in range(n):
            self._insert(i)

    # ---------------------------------------------------------------------------------------------- triangles

    def _add(self, t):
        k = t.index(min(t))
        t = a, b, c = t[k:] + t[:k]             # one name per triangle: its smallest index first
        self.side[(a, b)] = self.side[(b, c)] = self.side[(c, a)] = t
        self._spoke[a], self._spoke[b], self._spoke[c] = b, c, a

    def _drop(self, t):
        a, b, c = t
        for e in ((a, b), (b, c), (c, a)):
            if self.side.get(e) is not None and set(self.side[e]) == set(t):
                del self.side[e]

    def triangles(self):
        """Every triangle once, each as (a, b, c) with a its smallest index (as `side` holds it)."""
        return sorted(set(self.side.values()))

    def across(self, u, v):
        """The triangle on the other side of the directed side u -> v (None at the helper triangle's rim)."""
        return self.side.get((v, u))

    def is_helper(self, i):
        return self.n <= i < self.n + 3         # (points added later come after the helper corners)

    def locate(self, p):
        """A triangle that holds point p (inside or on its rim)."""
        P, t = self.points, self._last
        if self.side.get((t[0], t[1])) != t:
            t = next(iter(self.side.values()))
        for _ in range(len(self.side) + 3):
            for k in range(3):
                u, v = t[k], t[(k + 1) % 3]
                if orient(P[u], P[v], p) < 0:
                    t = self.side[(v, u)]
                    break
            else:
                self._last = t
                return t
        for t in self.side.values():           # a walk can circle on a triangulation that is not Delaunay
            if all(orient(P[t[k]], P[t[(k + 1) % 3]], p) >= 0 for k in range(3)):
                return t
        raise ValueError("locate: %s is outside the triangulation" % (p,))

    def _insert(self, i):
        """Bowyer-Watson: remove the triangles whose circumcircle holds point i, join i to the rim of the hole."""
        P, p = self.points, self.points[i]
        first = self.locate(p)
        hole, stack = {first}, [first]
        while stack:
            t = stack.pop()
            for k in range(3):
                nb = self.side.get((t[(k + 1) % 3], t[k]))
                if nb is not None and nb not in hole and in_circle(P[nb[0]], P[nb[1]], P[nb[2]], p) > 0:
                    hole.add(nb)
                    stack.append(nb)
        hole = sorted(hole)             # (an order that is the mesh's own: what is joined first is remembered, `_spoke`)
        rim = [(t[k], t[(k + 1) % 3]) for t in hole for k in range(3)
               if self.side.get((t[(k + 1) % 3], t[k])) not in hole]
        for t in hole:
            self._drop(t)
        for u, v in rim:
            if orient(P[u], P[v], p) > 0:          # a rim side in line with p (p on the hull of the hole) gives none
                self._add((u, v, i))
        self._last = self.side[next((u, v) for u, v in rim if orient(P[u], P[v], p) > 0)]

    # ---------------------------------------------------------------------------------------------- constraints

    def has_side(self, u, v):
        return (u, v) in self.side or (v, u) in self.side

    def constrain(self, u, v):
        """Make u-v a side of the triangulation and mark it forced. The points must be planarized: no point inside
        the segment, no forced side across it."""
        key = (min(u, v), max(u, v))
        if not self.has_side(u, v):
            P = self.points
            queue = self._crossed(u, v)
            guard = 0
            while queue:
                a, b = queue.pop(0)
                t1, t2 = self.side.get((a, b)), self.side.get((b, a))
                c = next(x for x in t1 if x != a and x != b)
                d = next(x for x in t2 if x != a and x != b)
                if (min(a, b), max(a, b)) in self.constrained:
                    raise ValueError("constrain: %s-%s crosses the forced side %s-%s" % (u, v, a, b))
                if orient(P[c], P[d], P[a]) * orient(P[c], P[d], P[b]) < 0:      # the two triangles form a convex
                    self._drop(t1)                                               # four-sided shape: flip a-b to c-d
                    self._drop(t2)
                    self._add((a, d, c))
                    self._add((d, b, c))
                    if {c, d} != {u, v} and crosses(P[u], P[v], P[c], P[d]):
                        queue.append((c, d))
                    guard = 0
                else:
                    queue.append((a, b))
                    guard += 1
                    if guard > len(queue) + 1:
                        raise ValueError("constrain: cannot force %s-%s (a point lies on it?)" % (u, v))
            if not self.has_side(u, v):
                raise ValueError("constrain: %s-%s was not made a side" % (u, v))
        self.constrained.add(key)

    def _crossed(self, u, v):
        """The sides that the segment u-v crosses, in order from u, each as (a, b) with a on the right of u -> v."""
        P = self.points
        pu, pv = P[u], P[v]
        start = None
        try:
            ring = self.around(u)
        except KeyError:                            # (u on the mesh's outline: its triangles close no ring)
            ring = [b for a, b in self.side if a == u]
        for b in ring:
            t = self.side.get((u, b))               # t = (u, b, c): does u -> v leave through the side b-c?
            if t is None:
                continue
            c = next(x for x in t if x != u and x != b)
            ob, oc = orient(pu, pv, P[b]), orient(pu, pv, P[c])
            if ob == 0 or oc == 0:
                on = b if ob == 0 else c
                if on != v and _inside(pu, pv, P[on]):
                    raise ValueError("constrain: point %s lies on %s-%s" % (on, u, v))
            if ob < 0 < oc:
                start = (b, c)
                break
        if start is None:
            raise ValueError("constrain: no triangle at %s faces %s" % (u, v))
        out = [start]
        while True:
            a, b = out[-1]                          # a right of the line, b left; the next triangle is across a-b
            t = self.side[(b, a)]
            w = next(x for x in t if x != a and x != b)
            if w == v:
                return out
            o = orient(pu, pv, P[w])
            if o == 0:
                raise ValueError("constrain: point %s lies on %s-%s" % (w, u, v))
            out.append((a, w) if o > 0 else (w, b))

    # ---------------------------------------------------------------------------------------------- changes

    def add_point(self, p):
        """A new point's index (the point is in no triangle until `split`)."""
        self.points.append((int(p[0]), int(p[1])))
        return len(self.points) - 1

    def split(self, t, i):
        """Put point i, strictly inside triangle t, in the mesh: t becomes three triangles round i."""
        P = self.points
        a, b, c = t
        if self.side.get((a, b)) != t or any(orient(P[u], P[v], P[i]) <= 0 for u, v in ((a, b), (b, c), (c, a))):
            raise ValueError("split: point %s is not strictly inside triangle %s" % (i, t))
        self._drop(t)
        for u, v in ((a, b), (b, c), (c, a)):
            self._add((u, v, i))

    def split_side(self, u, v, i):
        """Put point i, strictly inside the side u-v (not a forced one), in the mesh: the two triangles of the
        side become four."""
        P = self.points
        if (min(u, v), max(u, v)) in self.constrained or not _inside(P[u], P[v], P[i]) \
                or (u, v) not in self.side or (v, u) not in self.side:
            raise ValueError("split_side: point %s is not strictly inside a free side %s-%s" % (i, u, v))
        x, y = self.opposite(u, v)
        self._drop(self.side[(u, v)])
        self._drop(self.side[(v, u)])
        for t in ((u, i, x), (i, v, x), (v, i, y), (i, u, y)):
            self._add(t)

    def opposite(self, u, v):
        """(c, d): the corners facing the side u-v, c left of u -> v and d right of it."""
        t1, t2 = self.side[(u, v)], self.side[(v, u)]
        return next(x for x in t1 if x != u and x != v), next(x for x in t2 if x != u and x != v)

    def can_flip(self, u, v):
        """May the side u-v be turned? Not a forced side, and its two triangles form a strictly convex shape."""
        if (min(u, v), max(u, v)) in self.constrained or (u, v) not in self.side or (v, u) not in self.side:
            return False
        P = self.points
        c, d = self.opposite(u, v)
        return orient(P[c], P[d], P[u]) * orient(P[c], P[d], P[v]) < 0

    def flip(self, u, v):
        """Turn the side u-v into the side between the two corners that face it; returns them (c, d)."""
        if not self.can_flip(u, v):
            raise ValueError("flip: side %s-%s cannot be turned" % (u, v))
        c, d = self.opposite(u, v)
        self._drop(self.side[(u, v)])
        self._drop(self.side[(v, u)])
        self._add((u, d, c))
        self._add((d, v, c))
        return c, d

    def around(self, i):
        """The points joined to point i, anticlockwise (i is inside the mesh: its triangles close a ring)."""
        first = self._spoke.get(i)
        if (i, first) not in self.side:         # (that side has gone since: any side there is)
            first = self._spoke[i] = next(v for (u, v) in self.side if u == i)
        ring, v = [], first
        while True:
            ring.append(v)
            t = self.side[(i, v)]
            v = next(x for x in t if x != i and x != v)
            if v == first:
                return ring

    def merge(self, i):
        """Take point i, which has three sides, out: its three triangles become one, which is returned. The point
        keeps its index (and is in no triangle)."""
        ring = self.around(i)
        if len(ring) != 3:
            raise ValueError("merge: point %s has %d sides, not three" % (i, len(ring)))
        for v in ring:
            self._drop(self.side[(i, v)])
        self._add(tuple(ring))
        return self.side[(ring[0], ring[1])]

    def on_side(self, i):
        """(u, v) when point i has four sides and lies in line between the two opposite ones u and v, else None."""
        ring = self.around(i)
        if len(ring) == 4:
            for u, v in ((ring[0], ring[2]), (ring[1], ring[3])):
                if _inside(self.points[u], self.points[v], self.points[i]):
                    return u, v
        return None

    def merge_side(self, i):
        """Take point i, which lies on the line between two of its four neighbours (`on_side`), out: its four
        triangles become the two of that side."""
        u, v = self.on_side(i)
        ring = self.around(i)
        k = ring.index(u)
        x, y = ring[(k + 1) % 4], ring[(k + 3) % 4]
        for a in ring:
            self._drop(self.side[(i, a)])
        self._add((u, x, v))
        self._add((v, y, u))

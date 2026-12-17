"""The mesh changed under the wires: a point put in, a side turned, a point taken out.

    v = split(sketch, t, region, (x, y))      # a new point in that region of triangle t
    v = split_side(sketch, a, b, slot, (x, y))    # or on the side a-b, in that slot among the side's wires
    tidy(sketch, v)                           # turn the sides round it that a better-shaped mesh would not have
    erase(sketch, v)                          # the point out again
    planted = plant(sketch, obstacle, region) # a round obstacle (a via) among the wires; None where it cannot stand
    uproot(sketch, planted)

A wire is the mesh sides it crosses, so when the mesh changes inside some patch (a triangle, the two triangles of
a side, the triangles round a point) every wire that passes through the patch crosses other sides afterwards. What
does not change is the wire itself: where it enters and leaves the patch, and its order among the others there.
Each move works out, for every pass of a wire through the patch, the new sides between the entry and the exit,
and the order of the passes on every new side.

A new point stands in one *region* of its triangle (`sketch`: a band round a corner, or the centre). The region
says which wires pass between the point and each corner, which is all the topology there is to choose: a wire
round corner X that is nearer X than the point crosses the new side from the point to X; one that is farther
crosses the point's two other sides instead.

**An obstacle** is planted from its middle outward. Its centre goes in as a point, in a region. Each corner of
its outline then goes in where no wire comes between it and the centre: next to the centre in the centre's own
triangle (the wires that passed the centre there go outside the corner), or, beyond that triangle, where a wire
laid straight from the centre would arrive (`_put`). Then the outline's sides are forced,
by turning the sides that cross them: a wire that still dipped between two corners comes out of the turns outside
the outline, since a turn never moves a wire across a point. What the region chose for the centre is thus chosen
for the whole obstacle, and no wire is cut.
"""
from __future__ import annotations

from .layer import NM_PER_MM
from .mesh import crosses, in_circle, orient
from .sketch import CENTRE, Wire, _stamps, key, via_name


def _rewire(sk, dead, passes, orders):
    """Give the wires their new paths.

    dead: the sides that are gone. passes: [(wire id, i0, i1, inner)]: the wire's crossings i0 < i1 stay (they are
    on the rim of the patch), and what its path holds between them is replaced by the sides `inner`.
    orders: {new side: [(index in passes, index in that pass's inner)]}, from the side's smaller-index end."""
    by_wire = {}
    for n, (wid, i0, i1, inner) in enumerate(passes):
        by_wire.setdefault(wid, []).append((i0, i1, inner, n))
    moved, at = {}, {}                      # wire id -> {old crossing index: new}; (pass, k) -> new crossing index
    olds = {e for wid in by_wire for e in sk.wires[wid].path}
    for wid, mine in by_wire.items():
        w = sk.wires[wid]
        path, new, i = [], {}, 0
        for i0, i1, inner, n in sorted(mine):
            if i0 < i or i1 <= i0:
                raise AssertionError("remesh: passes of wire %s overlap" % wid)
            for j in range(i, i0 + 1):
                new[j] = len(path)
                path.append(w.path[j])
            for k, e in enumerate(inner):
                at[(n, k)] = len(path)
                path.append(e)
            i = i1
        for j in range(i, len(w.path)):
            new[j] = len(path)
            path.append(w.path[j])
        moved[wid] = new
        # (a new object: what `keep` holds of the wire as it was stays as it was)
        sk.wires[wid] = Wire(wid, w.net, w.conn, w.width, w.clearance, path)
    for e in dead:
        sk.cross.pop(e, None)
    for e in olds:
        if e in sk.cross:                   # (a crossing that is in no new path is gone)
            left = [(wid, moved[wid][i]) if wid in moved else (wid, i) for wid, i in sk.cross[e]
                    if wid not in moved or i in moved[wid]]
            if left:
                sk.cross[e] = left
            else:
                del sk.cross[e]
    for e, seq in orders.items():
        if seq:
            sk.cross[e] = [(passes[n][0], at[(n, k)]) for n, k in seq]


def _nm(xy):
    return round(xy[0] * NM_PER_MM), round(xy[1] * NM_PER_MM)


def _holds(M, t, p):
    """Is p (the mesh's whole numbers) strictly inside triangle t?"""
    P = M.points
    return all(orient(P[t[k]], P[t[(k + 1) % 3]], p) > 0 for k in range(3))


def _pass(sk, t, x):
    """(wire id, i0, i1, does the wire go from x to its mate) for crossing x of triangle t and the crossing where
    its wire leaves (or entered) t."""
    m = sk._mate(t, x)
    if m is None or abs(m[1] - x[1]) != 1:
        raise AssertionError("remesh: crossing %s does not pass through triangle %s" % (x, t))
    return x[0], min(x[1], m[1]), max(x[1], m[1]), x[1] < m[1]


def split(sk, t, region, xy):
    """Put a new point at xy (mm, strictly inside free triangle t) in `region` of t; returns its index."""
    L, M = sk.layer, sk.mesh
    if not _holds(M, t, _nm(xy)):
        raise ValueError("split: %s is not strictly inside triangle %s" % (xy, t))
    bands = sk.bands(t)
    v = L.add_point(*xy)
    M.split(t, v)
    passes, orders = [], {key(v, t[c]): [] for c in range(3)}
    far = {}                                # corner -> its passes that go beyond the point, nearest the corner first
    for c in range(3):
        near = len(bands[c]) if region[0] != c else region[1]
        for k, x in enumerate(bands[c]):
            wid, i0, i1, forward = _pass(sk, t, x)      # x is on the side from corner c to the next corner
            if k < near:
                orders[key(v, t[c])].append((len(passes), 0))
                passes.append((wid, i0, i1, [key(v, t[c])]))
            else:
                inner = [key(v, t[(c + 1) % 3]), key(v, t[(c + 2) % 3])]
                far.setdefault(c, []).append((len(passes), forward))
                passes.append((wid, i0, i1, inner if forward else inner[::-1]))
    for c, mine in far.items():
        # on the side from the point to another corner, counted from that corner: its own wires, then these,
        # the farthest from corner c first
        for n, forward in reversed(mine):
            orders[key(v, t[(c + 1) % 3])].append((n, 0 if forward else 1))
            orders[key(v, t[(c + 2) % 3])].append((n, 1 if forward else 0))
    _rewire(sk, [], passes, orders)
    return v


def split_side(sk, u, v, slot, xy):
    """Put a new point at xy (mm, strictly inside the side u-v between two free triangles) in that slot of the
    side: `slot` of the side's wires, counted from u, cross it between u and the point, the others between the
    point and v. Returns its index."""
    L, M = sk.layer, sk.mesh
    e = key(u, v)
    if e in M.constrained or (u, v) not in M.side or (v, u) not in M.side \
            or not (L.is_free(M.side[(u, v)]) and L.is_free(M.side[(v, u)])) \
            or orient(M.points[u], M.points[v], _nm(xy)) != 0:
        raise ValueError("split_side: %s is not on a side %s-%s between free triangles" % (xy, u, v))
    on = sk.on(u, v)
    place = {x: k for k, x in enumerate(on)}
    t1, t2 = M.side[(u, v)], M.side[(v, u)]
    apex = M.opposite(u, v)                 # (x left of u -> v, y right of it)
    round_apex = [[_pass(sk, t, x) for x in sk.bands(t)[t.index(a)]] for t, a in zip((t1, t2), apex)]
    i = L.add_point(*xy)
    M.split_side(u, v, i)
    half = lambda k: key(u, i) if k < slot else key(i, v)
    passes = []
    orders = {key(u, i): [], key(i, v): [], key(i, apex[0]): [], key(i, apex[1]): []}
    family = [[], []]                       # per triangle: (place on u-v, pass, index in its inner) of the wires
                                            # that cross the point's side to that triangle's far corner
    for x in on:
        w, j = sk.wires[x[0]], x[1]
        inner = [half(place[x])]
        for at, n in ((0, w.path[j - 1]), (1, w.path[j + 1])):          # its side before, and after
            side = next(k for k in (0, 1) if n in (key(u, apex[k]), key(v, apex[k])))
            rounds_u = n == key(u, apex[side])
            if rounds_u != (place[x] < slot):                           # it passes the point on the far side
                inner.insert(0 if at == 0 else len(inner), key(i, apex[side]))
                family[side].append((place[x], len(passes), None if at == 0 else -1))
        orders[half(place[x])].append((len(passes), inner.index(half(place[x]))))
        passes.append((x[0], j - 1, j + 1, inner))
    orders[key(i, v)].reverse()             # (stored from v, the smaller index)
    for side in (0, 1):
        # from the far corner: the wires round it, nearest first; then the others, the nearest the point last
        seq = []
        for wid, i0, i1, _ in round_apex[side]:
            seq.append((len(passes), 0))
            passes.append((wid, i0, i1, [key(i, apex[side])]))
        mine = sorted(family[side], reverse=any(k >= slot for k, _, _ in family[side]))
        for _, n, at in mine:
            seq.append((n, 0 if at is None else len(passes[n][3]) - 1))
        orders[key(i, apex[side])] = seq
    _rewire(sk, [e], passes, orders)
    return i


def flip(sk, u, v):
    """Turn the side u-v between two free triangles; returns the new side's ends (c, d)."""
    M = sk.mesh
    t1, t2 = M.side[(u, v)], M.side[(v, u)]
    if not (sk.layer.is_free(t1) and sk.layer.is_free(t2)):
        raise ValueError("flip: side %s-%s is not between two free triangles" % (u, v))
    old = key(u, v)
    c, d = M.opposite(u, v)                 # the four-sided shape, anticlockwise: u, d, v, c
    new = key(c, d)
    b1, b2 = sk.bands(t1), sk.bands(t2)
    round_c = [_pass(sk, t1, x) for x in b1[t1.index(c)]]          # these do not cross u-v; they will cross c-d
    round_d = [_pass(sk, t2, x) for x in b2[t2.index(d)]]
    passes = [(wid, i0, i1, [new]) for wid, i0, i1, _ in round_c]
    order = [(n, 0) for n in range(len(passes))]                   # from c: the wires round c, nearest first
    through = []
    rim1, rim2 = (key(u, c), key(c, v)), (key(v, d), key(d, u))
    for x in sk.cross.get(old, ()):
        w = sk.wires[x[0]]
        i = x[1]
        before, after = w.path[i - 1], w.path[i + 1]
        if i == 0 or i == len(w.path) - 1 or {before in rim1, after in rim1} != {True, False}:
            raise AssertionError("flip: crossing %s of side %s-%s does not pass from one triangle to the other" % (x, u, v))
        a1 = before if before in rim1 else after                   # the side it has in t1, and in t2
        a2 = after if before in rim1 else before
        # round u or round v (its two sides meet there): it no longer crosses the diagonal. Else straight through.
        straight = (a1 == key(u, c)) != (a2 == key(d, u))
        if straight:
            through.append((len(passes), a1, x))
        passes.append((x[0], i - 1, i + 1, [new] if straight else []))
    if through:
        # from c: by where they cross their side of t1, counted from c (all cross the same one, or they would cross
        # each other)
        a1 = through[0][1]
        if any(s != a1 for _, s, _ in through):
            raise AssertionError("flip: wires cross inside the triangles of side %s-%s" % (u, v))
        far_end = a1[0] if a1[1] == c else a1[1]
        rank = {y: k for k, y in enumerate(sk.on(c, far_end))}
        nbr = {n: (x[0], x[1] - 1 if sk.wires[x[0]].path[x[1] - 1] == a1 else x[1] + 1) for n, _, x in through}
        order += [(n, 0) for n in sorted(nbr, key=lambda n: rank[nbr[n]])]
    base = len(passes)
    passes += [(wid, i0, i1, [new]) for wid, i0, i1, _ in round_d]
    order += [(n, 0) for n in reversed(range(base, len(passes)))]  # then the wires round d, the farthest first
    M.flip(u, v)
    _rewire(sk, [old], passes, {new: order if c < d else order[::-1]})
    return c, d


def tidy(sk, v):
    """Turn sides round point v until no triangle at v has a point inside its circle (Lawson's flips, from the
    sides that face v outward): the mesh is as well shaped round the new point as the forced sides allow."""
    M, P, L = sk.mesh, sk.mesh.points, sk.layer
    ring = M.around(v)
    stack = list(zip(ring, ring[1:] + ring[:1]))
    while stack:
        a, b = stack.pop()
        t = M.side.get((v, a))
        if t is None or b not in t or not M.can_flip(a, b):
            continue
        d = M.opposite(a, b)[1]
        if not (L.is_free(M.side[(a, b)]) and L.is_free(M.side[(b, a)])) or in_circle(P[v], P[a], P[b], P[d]) <= 0:
            continue
        flip(sk, a, b)
        stack += [(a, d), (d, b)]


def erase(sk, v):
    """Take point v out (no wire ends on it): its sides are turned away until three are left, or four with the
    point in line between two of them; then its triangles become one, or the two of that line. The wires that
    passed round it pass where it was."""
    M = sk.mesh
    while True:
        ring = M.around(v)
        line = M.on_side(v)
        if len(ring) == 3 or line:
            break
        for x in ring:
            if M.can_flip(v, x):
                flip(sk, v, x)
                break
        else:
            raise ValueError("erase: no side of point %s can be turned" % v)
    spokes = {key(v, x) for x in ring}
    back = key(*line) if line else None
    hand = {}                               # a rim side of the four triangles -> which side of the line it is on
    if line:
        k = ring.index(line[0])
        for far, h in ((ring[(k + 1) % 4], 0), (ring[(k + 3) % 4], 1)):
            hand[key(line[0], far)] = hand[key(line[1], far)] = h
    passes, across = [], []
    for wid in sorted({wid for e in spokes for wid, _ in sk.cross.get(e, ())}):
        # With the point gone the wire no longer crosses its sides, and where it then goes back through the side it
        # just came by (it went round the point and back, maybe a long way side by side with itself, maybe past the
        # point more than once) it does not go there at all. What is left: [(side, its crossing, or the one of the
        # halves of the line that a crossing of the whole line stands for)].
        path, left, i = sk.wires[wid].path, [], 0
        while i < len(path):
            j = i
            while j < len(path) and path[j] in spokes:
                j += 1
            if j == i:
                now, i = (path[i], i), i + 1
            elif i == 0 or j == len(path):
                raise AssertionError("erase: wire %s ends at point %s" % (wid, v))
            else:
                halves = [n for n in range(i, j) if path[n] in (key(v, line[0]), key(v, line[1]))] if line else []
                over, i = line and hand[path[i - 1]] != hand[path[j]], j     # from one side of the line to the other?
                if not over:
                    continue
                if len(halves) != 1:
                    raise AssertionError("erase: wire %s winds round point %s" % (wid, v))
                now = (back, halves[0])
            if left and left[-1][0] == now[0]:
                left.pop()
            else:
                left.append(now)
        if not left or left[0][1] != 0 or left[-1][1] != len(path) - 1:
            raise AssertionError("erase: wire %s ends at point %s" % (wid, v))
        i0, inner = 0, []
        for e, i in left[1:]:
            if e == back:
                inner.append(back)
                # where it crosses the line, counted from line[0]: on the near half, or beyond all of that half
                near = key(v, line[0])
                across.append((sk.on(line[0], v).index((wid, i)) if path[i] == near
                               else len(sk.cross.get(near, ())) + sk.on(v, line[1]).index((wid, i)), len(passes)))
                continue
            if inner or i != i0 + 1:
                passes.append((wid, i0, i, inner))
            i0, inner = i, []
    orders = {}
    if line:
        seq = [(n, 0) for _, n in sorted(across)]
        orders[back] = seq if line[0] < line[1] else seq[::-1]
        M.merge_side(v)
    else:
        M.merge(v)
    _rewire(sk, spokes, passes, orders)


def force(sk, u, v):
    """Make u-v a forced side of the mesh, turning the sides that cross it (`Mesh.constrain`, with the wires)."""
    M, P = sk.mesh, sk.mesh.points
    if not M.has_side(u, v):
        queue, guard = M._crossed(u, v), 0
        while queue:
            a, b = queue.pop(0)
            if M.can_flip(a, b) and sk.layer.is_free(M.side[(a, b)]) and sk.layer.is_free(M.side[(b, a)]):
                c, d = flip(sk, a, b)
                if {c, d} != {u, v} and crosses(P[u], P[v], P[c], P[d]):
                    queue.append((c, d))
                guard = 0
            else:
                queue.append((a, b))
                guard += 1
                if guard > len(queue) + 1:
                    raise ValueError("force: cannot make %s-%s a side" % (u, v))
    M.constrained.add(key(u, v))


def _put(sk, c, xy):
    """Put a new point at xy where no wire comes between it and point c; returns its index. The straight line
    from c to the place is followed from triangle to triangle as a wire would be laid, each side crossed in the
    slot the region touches; the point goes in the triangle, or on the side, where the line ends. Raises
    ValueError where that cannot be: a mesh point on the line, copper on the way, or wires across the way that
    the place does not share a triangle with."""
    M, P, L = sk.mesh, sk.mesh.points, sk.layer
    p = _nm(xy)
    for _ in range(len(M.side)):
        ring = M.around(c)
        for a in ring:                          # on a side at c: next to c on it (the side's wires pass beyond)
            if orient(P[c], P[a], p) == 0 and (P[a][0] - P[c][0]) * (p[0] - P[c][0]) + (P[a][1] - P[c][1]) * (p[1] - P[c][1]) > 0:
                return split_side(sk, c, a, 0, xy)
        for u, v in zip(ring, ring[1:] + ring[:1]):         # u on the right of the way from c to p, v on the left
            if orient(P[c], P[u], p) > 0 and orient(P[v], P[c], p) > 0:
                break
        else:
            raise ValueError("no triangle at point %s faces %s" % (c, p))
        t = M.side[(c, u)]
        bands = sk.bands(t)
        beyond = orient(P[u], P[v], p)
        if beyond > 0:
            return split(sk, t, (t.index(c), 0), xy)        # next to c: the wires round c there go outside
        if not bands[t.index(c)]:
            break
        # wires pass between c and the side the place lies on or beyond: with that side turned, c's triangle
        # reaches further
        if beyond == 0 or not (M.can_flip(u, v) and L.is_free(M.side[(u, v)]) and L.is_free(M.side[(v, u)])):
            raise ValueError("wires stand between point %s and %s" % (c, p))
        flip(sk, u, v)
    region = (CENTRE, 0)
    while True:
        i = t.index(u)
        q = sk._slot(t, i, region, bands)
        if q is None:
            raise ValueError("wires stand between point %s and %s" % (c, p))
        if orient(P[u], P[v], p) == 0:
            return split_side(sk, u, v, q, xy)
        t2 = M.side.get((v, u))
        if t2 is None or not L.is_free(t2):
            raise ValueError("copper stands between point %s and %s" % (c, p))
        total = len(sk.cross.get(key(u, v), ()))
        i2 = t2.index(v)
        t, bands = t2, sk.bands(t2)
        region = sk._region(t, i2, total - q, bands)
        w = t[(i2 + 2) % 3]
        o1, o2, side = orient(P[u], P[w], p), orient(P[w], P[v], p), orient(P[c], p, P[w])
        if o1 > 0 and o2 > 0:
            return split(sk, t, region, xy)
        if side == 0 and o1 * o2 != 0:
            raise ValueError("mesh point %s is on the way from point %s to %s" % (w, c, p))
        u, v = (u, w) if (o1 == 0 if o1 * o2 == 0 else side > 0) else (w, v)


def plant(sk, ob, region, t=None):
    """Put the obstacle `ob` (a `layer.Obstacle` whose core is one point: a via) in the layer, its centre in
    `region` of the free triangle t that holds it (found when not given). Returns (obstacle index, centre point,
    corner points) for `uproot`, or None when it cannot stand there: its centre on a mesh side or in copper, or
    its outline across a point or a forced side. The wires are then the wires they were (the mesh may have had
    sides turned)."""
    L, M = sk.layer, sk.mesh
    centre = ob.core[0]
    if t is None:
        t = M.locate(_nm(centre))
    elif M.side.get((t[0], t[1])) != t:
        raise ValueError("plant: %s is not a triangle of the mesh (any more)" % (t,))
    if not L.is_free(t) or not _holds(M, t, _nm(centre)):
        return None
    sk.stamp = next(_stamps)
    c = split(sk, t, region, centre)
    tidy(sk, c)
    corners, forced = [], []
    try:
        for xy in ob.polygon:
            q = _put(sk, c, xy)
            corners.append(q)
            if not M.has_side(c, q):            # (it went in beyond the centre's triangles)
                force(sk, c, q)
                M.constrained.discard(key(c, q))
        for u, v in zip(corners, corners[1:] + corners[:1]):
            force(sk, u, v)
            forced.append(key(u, v))
        if set(M.around(c)) != set(corners) or any(sk.cross.get(e) for e in forced) \
                or any(sk.cross.get(key(c, q)) for q in corners):
            raise ValueError("the outline does not close round its centre free of wires")
    except ValueError:
        for e in forced:
            M.constrained.discard(e)
        for q in reversed(corners):
            erase(sk, q)
        erase(sk, c)
        return None
    for q in corners:
        sk.names[q] = via_name(centre)
    return L.adopt(ob, c, corners), c, corners


def uproot(sk, planted):
    """Take a planted obstacle out again (no wire ends on it)."""
    k, c, corners = planted
    L, M = sk.layer, sk.mesh
    sides = [key(u, v) for u, v in zip(corners, corners[1:] + corners[:1])]
    if any(sk.outs.get(e) for e in sides):
        raise ValueError("uproot: a wire ends on obstacle %s" % k)
    sk.stamp = next(_stamps)
    L.disown(k, c, corners)
    for q in corners:
        del sk.names[q]
    for e in sides:
        M.constrained.discard(e)
    for q in corners:
        erase(sk, q)
    erase(sk, c)

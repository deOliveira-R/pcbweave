"""A wire laid along a line that is already drawn: the sides a track's middle line crosses, in order.

    left, meet = follow(sketch, connections, ways)

puts each connection in the sketch as the wire that runs where `ways[name]` runs (a list of points, from copper of
the connection's sources to copper of its targets) and returns the names it could not lay so, which `route_all`
can then search for, and the names whose two coppers' outlines already meet, which need no wire (the line itself,
drawn as it is, is their copper). A finished board is taken over this way with nothing left to decide: its wires go round
every obstacle on the side its tracks did.

**No point on a line.** A track's middle line starts at a pad's centre, which lies on the diagonal the mesh cut the
pad by, and leaves a square pad through its corner. The walk reads the whole line as moved by a step too small to
measure, (e, e * e) with e as small as needed: then no point of the line lies on a mesh side and no mesh point on
the line, and every test has a strict answer, found exactly in whole numbers (`_turn`). The move changes nothing
that matters: between copper of other nets the line is a clearance away from every mesh point.

**Which wire.** The walk gives every side crossed, through copper and free space alike. A side crossed twice in a
row is no crossing (the line came back). The wire is the stretch from the last time the line leaves its sources'
copper to the first time it then enters its targets'. Its place among the wires that already start or end on its
first side is not computed: each place is tried, and only the right one lets the wire reach its end without
crossing another (two wires that leave one side part somewhere, and the wrong order makes them cross there).
"""
from __future__ import annotations

from .layer import NM_PER_MM
from .mesh import orient
from .sketch import SelfCrossing, key


def _turn(a, b, c, moved):
    """The sign of orient(a, b, c) with the points flagged in `moved` (three flags) displaced by (e, e * e), e as
    small as needed: never 0 when a != b and the flags differ."""
    s = orient(a, b, c)
    if s:
        return 1 if s > 0 else -1
    # orient is linear in each point: the first-order term in e, then the second-order one
    ma, mb, mc = moved
    de = (mb - ma) * (c[1] - a[1]) - (b[1] - a[1]) * (mc - ma)
    if de:
        return 1 if de > 0 else -1
    de2 = (b[0] - a[0]) * (mc - ma) - (mb - ma) * (c[0] - a[0])
    return 1 if de2 > 0 else -1


def crossings(mesh, points):
    """(the triangle the moved line starts in, [(side key, triangle entered)]) for a line of integer points."""
    P = mesh.points
    pts = [p for k, p in enumerate(points) if k == 0 or p != points[k - 1]]
    t = mesh.locate(pts[0])
    for _ in range(len(mesh.side) + 3):                     # the triangle that holds the moved start strictly
        for k in range(3):
            u, v = t[k], t[(k + 1) % 3]
            if _turn(P[u], P[v], pts[0], (0, 0, 1)) < 0:
                t = mesh.side[(v, u)]
                break
        else:
            break
    start, out = t, []
    for p, q in zip(pts, pts[1:]):
        for _ in range(len(mesh.side) + 3):
            left = [_turn(p, q, P[t[k]], (1, 1, 0)) > 0 for k in range(3)]
            k = next(k for k in range(3) if not left[k] and left[(k + 1) % 3])      # the side the line leaves by
            u, v = t[k], t[(k + 1) % 3]
            if _turn(P[u], P[v], q, (0, 0, 1)) > 0:
                break                                       # q is before that side: this piece ends in t
            t = mesh.side[(v, u)]
            out.append((key(u, v), t))
        else:
            raise ValueError("crossings: the walk does not end")
    return start, out


def sides(layer, way, sources, targets):
    """The side keys of the wire that runs along `way` (points in mm) from copper of `sources` to copper of
    `targets` (obstacle indices), or None when the line is not such a wire (it starts outside its sources' copper,
    or meets other copper first). [] when the line goes from the one copper straight into the other: their
    outlines meet (a via a micrometre from a pad, its polygon drawn a little outside it), and no wire is needed
    between them."""
    start, steps = crossings(layer.mesh, [(round(x * NM_PER_MM), round(y * NM_PER_MM)) for x, y in way])
    kept = []
    for e, t in steps:
        if kept and kept[-1][0] == e:
            kept.pop()
        else:
            kept.append((e, t))
    src, dst = set(sources), set(targets)
    holds = lambda t, which: any(k in which for k in layer.solid.get(t, ()))
    first, before = None, start
    for i, (e, t) in enumerate(kept):
        if first is None and holds(before, src) and holds(t, dst):
            return []                   # the two coppers' outlines meet: the line never comes out into free space
        if layer.is_free(t):
            if holds(before, src):
                first = i
        elif first is not None:
            if holds(t, dst):
                return [x[0] for x in kept[first:i + 1]]
            if not holds(t, src):
                return None
            first = None
        before = t
    return None


def follow(sketch, connections, ways):
    """Module docstring. connections: as for `route_all`; ways: {name: [(x, y), ...]}."""
    left, meet = [], []
    for name in sorted(connections):
        net, width, clearance, src, dst = connections[name]
        path = sides(sketch.layer, ways[name], src, dst) if ways.get(name) else None
        if path == []:
            meet.append(name)
            continue
        for slot in range(len(sketch.cross.get(path[0], ())) + 1) if path else ():
            try:
                sketch.add(net, name, width, clearance, path, slot)
                break
            except (SelfCrossing, KeyError):
                continue
        else:
            left.append(name)
    return left, meet

"""What the mathematical board and the drawn one owe each other (docs/BOARD_MODEL.md, "The laws"), as questions.

    strays(sketch, lines)       # law 1: {wire id: mesh points of other copper its line passes on the wrong side}
    again(sketch, lines, give)  # laws 2 and 4: the sketch that the drawn lines make when they are taken over as they are
    state(weave)                # law 5: everything a decision can read, as plain values to compare

**The same way.** A wire and a line run the same way when no copper lies between them. Between them is what the loop
goes round that follows the wire from side to side and comes back along the line. The wire's own net does not count: a wire
may lie on its own copper, and where it leaves the pad it starts on is for the drawing to say. (A loop that goes
round a point once each way counts as not round it, so this test can miss a line that winds about two coppers and back;
it raises no false alarm.)
"""
from __future__ import annotations

import math

from .follow import follow
from .sketch import Sketch

MEMORIES = {"stamp", "_also", "_board", "_drawings", "_lines_drawn"}    # what is remembered of work done, and the
                                                                        # stamps it is found by: no decision reads them
OUTSIDE = {"connections", "drill", "log", "rank"}                       # given to a weave, never changed by it


def whole_lines(sketch, lines):
    """The lines of a drawing (`draw.draw`) with every branch led on along the wire it joins, to the copper both
    reach: {wire id: points}."""
    joins, out = sketch.joins(), {}

    def along(trunk, point):
        """The trunk's whole line from its start to `point`, which lies on it, and from there to its end."""
        line = whole(trunk)
        k = min(range(len(line) - 1), key=lambda i: _off(point, line[i], line[i + 1]))
        return line[:k + 1] + [point], [point] + line[k + 1:]

    def whole(wid):
        if wid not in out:
            line, (_, _, a, b) = list(lines[wid]), joins[wid]
            if a is not None:
                head, tail = along(a[0], line[0])
                at_start = sketch.wires[a[0]].path[0] == sketch.wires[wid].path[0]
                line = (head if at_start else tail[::-1]) + line[1:]
            if b is not None:
                head, tail = along(b[0], line[-1])
                at_end = sketch.wires[b[0]].path[-1] == sketch.wires[wid].path[-1]
                line = line[:-1] + (tail if at_end else head[::-1])
            out[wid] = line
        return out[wid]
    for wid in sketch.wires:
        whole(wid)
    return out


def _off(p, a, b):
    """Distance from point p to the segment a-b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    d2 = dx * dx + dy * dy
    t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / d2))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _rounds(loop, x, y):
    """How many times the closed line goes round (x, y), one way less the other."""
    n = 0
    for (ax, ay), (bx, by) in zip(loop, loop[1:] + loop[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            n += 1 if by > ay else -1
    return n


def strays(sketch, lines):
    """{wire id: the mesh points of copper not its own (or of a rim) that lie between the wire and its line}, for the
    wires that have any: none, when `lines` is a drawing of the sketch."""
    L, M = sketch.layer, sketch.mesh
    points = sorted({u for u, _ in M.side if not M.is_helper(u)})
    out = {}
    for wid, line in whole_lines(sketch, lines).items():
        w = sketch.wires[wid]
        middles = [((L.xy[u][0] + L.xy[v][0]) / 2.0, (L.xy[u][1] + L.xy[v][1]) / 2.0) for u, v in w.path]
        loop = middles + list(line)[::-1]
        x0, x1 = min(p[0] for p in loop), max(p[0] for p in loop)
        y0, y1 = min(p[1] for p in loop), max(p[1] for p in loop)
        wrong = [v for v in points if x0 <= L.xy[v][0] <= x1 and y0 <= L.xy[v][1] <= y1
                 and not L.is_own(v, w.net) and _rounds(loop, *L.xy[v])]
        if wrong:
            out[wid] = wrong
    return out


def again(sketch, lines, give=0.0):
    """A new sketch on the same layer with the same straight cuts, in which every wire is the one that `follow` reads
    from its line, under the wire's id as its name; `give`: mm of clearance each wire asks less than it was drawn with
    (a drawing may fall that short of it). The layer is shared, nothing in it changes."""
    L, new, conns, ways = sketch.layer, Sketch(sketch.layer), {}, {}
    for wid, line in whole_lines(sketch, lines).items():
        w = sketch.wires[wid]
        on = [[k for k in L.owners[u] if k in L.owners[v] and L.obstacles[k].same(w.net)] for u, v in (w.path[0], w.path[-1])]
        conns[wid], ways[wid] = (w.net, w.width, w.clearance - give, *on), line
    left, meet = follow(new, conns, ways)
    if left or meet:
        raise ValueError("lines that make no wire: %s" % (left + meet))
    for u, v in sketch.live_cuts():
        new.cut(u, v)
    return new


def _plain(x):
    """A value as tuples and plain values, exactly, the order of every dict with it. A set's own order is left out: no
    decision may read it."""
    if isinstance(x, float):
        return x.hex()
    if x is None or isinstance(x, (int, str)):
        return x
    if isinstance(x, dict):
        return ("dict",) + tuple((_plain(k), _plain(v)) for k, v in x.items())
    if isinstance(x, (set, frozenset)):
        return ("set",) + tuple(sorted(map(repr, map(_plain, x))))
    if isinstance(x, (list, tuple)):
        return (type(x).__name__,) + tuple(map(_plain, x))
    return (type(x).__name__,) + tuple((n, _plain(v)) for n, v in fields(x))


def fields(x):
    names = getattr(x, "__dict__", None) or {n for c in type(x).__mro__ for n in getattr(c, "__slots__", ())}
    return [(n, getattr(x, n)) for n in sorted(names) if n not in MEMORIES]


def state(weave):
    """{name: value} of everything in the weave that a decision can read: the meshes, the obstacles, the wires and
    their order, the vias, the prices."""
    return {n: _plain(v) for n, v in fields(weave) if n not in OUTSIDE}

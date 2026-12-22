"""The sketch on small made-up layers whose answers are known."""
import math
import random

import pytest

from pcbweave.topo.layer import Layer, Obstacle
from pcbweave.topo.sketch import ROOM_EPS, Sketch, Wire, route_all, search

W, C = 0.2, 0.2              # track width and clearance of every test net (mm)
BOARD = [(0, 0), (10, 0), (10, 10), (0, 10)]


def pad(x, y, net, half=0.3):
    return Obstacle([(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half)], net, C)


def routed(obstacles, pairs, outline=BOARD):
    """Route net -> (source obstacle index, target obstacle index); returns (sketch, failed, overfull)."""
    sk = Sketch(Layer(obstacles, outline, edge_clearance=C))
    conns = {net: (net, W, C, [a], [b]) for net, (a, b) in pairs.items()}
    failed, over = route_all(sk, conns)
    sk.check()
    return sk, failed, over


def test_one_wire_between_two_pads():
    sk, failed, over = routed([pad(2, 5, "A"), pad(8, 5, "A")], {"A": (0, 1)})
    assert not failed and not over and len(sk.wires) == 1


def test_a_wire_goes_round_a_pad_in_its_way():
    sk, failed, over = routed([pad(2, 5, "A"), pad(8, 5, "A"), pad(5, 5, "B", half=1.0)], {"A": (0, 1)})
    assert not failed and not over


def test_two_nets_that_must_cross_do_not_both_fit():
    # four pads against the rim (0.1 mm from it: no track passes behind them), A left and right, B top and
    # bottom: on one layer the two cannot both be drawn
    obs = [pad(0.4, 5, "A"), pad(9.6, 5, "A"), pad(5, 0.4, "B"), pad(5, 9.6, "B")]
    sk, failed, over = routed(obs, {"A": (0, 1), "B": (2, 3)})
    assert failed or over
    sk, failed, over = routed(obs, {"A": (0, 1)})
    assert not failed and not over


def channel(gap, n):
    """Two walls across the board leaving one gap; n nets cross it, each from a pad below to a pad above."""
    obs = [Obstacle([(-1, 4), (4, 4), (4, 6), (-1, 6)], "WALL", C), Obstacle([(4 + gap, 4), (11, 4), (11, 6), (4 + gap, 6)], "WALL", C)]
    pairs = {}
    for k in range(n):
        x = 1.5 + k * 1.5
        obs += [pad(x, 1.5, "N%d" % k), pad(x, 8.5, "N%d" % k)]
        pairs["N%d" % k] = (len(obs) - 2, len(obs) - 1)
    return obs, pairs


def test_a_channel_holds_what_fits_across_it():
    gap = 3 * W + 4 * C                        # three tracks and the four clearances beside them
    sk, failed, over = routed(*channel(gap, 3))
    assert not failed and not over
    sk, failed, over = routed(*channel(gap, 4))
    assert failed or over
    sk, failed, over = routed(*channel(gap - 0.01, 3))
    assert failed or over


@pytest.mark.parametrize("seed", range(12))
def test_random_nets_keep_the_order_consistent(seed):
    rng = random.Random(seed)
    # pads 2 mm apart and 2 mm from the rim: three tracks fit between two pads, so any eight nets can be drawn
    spots = [(x, y) for x in range(2, 9, 2) for y in range(2, 9, 2)]
    rng.shuffle(spots)
    obs, pairs = [], {}
    for k in range(8):
        (x1, y1), (x2, y2) = spots[2 * k], spots[2 * k + 1]
        obs += [pad(x1, y1, "N%d" % k, half=0.2), pad(x2, y2, "N%d" % k, half=0.2)]
        pairs["N%d" % k] = (2 * k, 2 * k + 1)
    sk, failed, over = routed(obs, pairs)
    assert not failed and not over and len(sk.wires) == 8


def test_wires_of_one_net_share_a_track():
    # the channel fits three tracks; four wires cross it when two of them are one net
    gap = 3 * W + 4 * C
    obs, pairs = channel(gap, 4)
    for k in (4, 5):                               # the third net's pads become the second net's
        obs[k] = pad(obs[k].polygon[0][0] + 0.3, obs[k].polygon[0][1] + 0.3, "N0")
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    conns = {name: ("N0" if name == "N1" else name, W, C, [a], [b]) for name, (a, b) in pairs.items()}
    failed, over = route_all(sk, conns)
    sk.check()
    assert not failed and not over


def test_a_wire_does_not_pass_one_gap_twice_where_two_of_it_do_not_fit():
    # a wall across the board with three gaps. Y, a wide track that fits the middle gap only, comes down
    # through it to a bar that reaches the lower rim, and X has a pad each side of that bar. X's short way
    # without crossing Y is up through the middle gap beside Y, round Y's pad, and down through the same gap on
    # Y's other side: the gap has room for Y and one X, not two. X's legal way is by the two outer gaps.
    def bar(x0, y0, x1, y1, net="W"):
        return Obstacle([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], net, C)
    wide = 3 * W
    outer = W + 2 * C + 0.1                         # (chosen: X and 0.1 mm; Y does not fit)
    gap = wide + W + 3 * C + 0.1                    # (chosen: Y, one X and 0.1 mm; a second X does not fit)
    mid = 4.6
    obs = [pad(mid, 8, "Y"), bar(mid - 0.1, 0.1, mid + 0.1, 4.4, "Y"), pad(3, 4, "X"), pad(6.2, 4, "X"),
           bar(outer, 4.9, mid - gap / 2, 5.1), bar(mid + gap / 2, 4.9, 10 - outer, 5.1)]
    sk = Sketch(Layer(obs, BOARD))
    failed, over = route_all(sk, {"X": ("X", W, C, [2], [3]), "Y": ("Y", wide, C, [0], [1])})
    sk.check()
    assert not failed and not over
    x = next(w for w in sk.wires.values() if w.net == "X")
    assert len(set(x.path)) == len(x.path)          # no side is crossed twice


def test_a_wire_that_comes_out_of_a_pad_is_no_wall_to_the_wires_that_pass_in_front_of_it():
    # B's wide pad lies against the bottom rim; a wall X stands above it to the top rim, and the passage between
    # them holds one track and its clearances, with 0.05 mm to spare. A has to pass there. B's end is just above
    # its wide pad, so B's short way comes out of the pad's top side, and its track stands in front of that side:
    # then the passage is 0.05 mm short for A. That is B's wire taking room, not the passage being closed: A is
    # sought through it, the place ends too full, and B, which pays for the room it takes there, starts from its
    # other copper instead.
    gap = W + 2 * C + 0.05
    obs = [Obstacle([(0.1, 0.1), (9.9, 0.1), (9.9, 2.0), (0.1, 2.0)], "B", C),
           Obstacle([(4.0, 2.0 + gap), (6.0, 2.0 + gap), (6.0, 9.9), (4.0, 9.9)], "X", C),
           pad(1.5, 3.2, "B"), pad(1.5, 6.0, "A"), pad(8.5, 6.0, "A"), pad(1.5, 8.5, "B")]
    conns = {"B": ("B", W, C, [0, 5], [2]), "A": ("A", W, C, [3], [4])}
    for order in (("B", "A"), ("A", "B")):
        sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
        failed, over = route_all(sk, {name: conns[name] for name in order})
        sk.check()
        assert not failed and not over
    # the room of the passage itself, and with B's track in front of the pad
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    route_all(sk, {"B": ("B", W, C, [0], [2])})
    L, probe = sk.layer, Wire(-1, "A", None, W, C, [])
    at = lambda v: (round(L.xy[v][0], 6), round(L.xy[v][1], 6))
    t, c = next((t, c) for t in sk.mesh.triangles() if L.is_free(t) for c in range(3)
                if at(t[c]) == (4.0, round(2.0 + gap, 6)) and {at(t[c - 1]), at(t[c - 2])} == {(0.1, 2.0), (9.9, 2.0)})
    assert sk.corner_short(t, c, [probe]) == pytest.approx(0.05)
    assert sk.corner_short(t, c, [probe], exits=False) == 0.0
    assert sk.find("A", W, C, [3], [4]) is not None


def _passes(p, q, line):
    """Does the drawn line pass between points p and q (cross the segment an odd number of times)?"""
    n = 0
    for a, b in zip(line, line[1:]):
        r, s = (q[0] - p[0], q[1] - p[1]), (b[0] - a[0], b[1] - a[1])
        den = r[0] * s[1] - r[1] * s[0]
        if abs(den) > 1e-12:
            t = ((a[0] - p[0]) * s[1] - (a[1] - p[1]) * s[0]) / den
            u = ((a[0] - p[0]) * r[1] - (a[1] - p[1]) * r[0]) / den
            n += 0.0 < t < 1.0 and 0.0 <= u <= 1.0
    return n % 2 == 1


def test_the_wires_across_a_straight_cut_no_mesh_side_joins_are_the_wires_drawn_across_it():
    # three wires run left to right between pads above and below them; the mesh joins only some of those pads'
    # corners to each other, and the sketch has to know what passes between any two of them
    from pcbweave.topo.draw import draw
    obs = [pad(1, 2, "A"), pad(9, 2, "A"), pad(1, 3, "B"), pad(9, 3, "B"), pad(1, 4, "C"), pad(9, 4, "C"),
           pad(5, 1.0, "X"), pad(5, 5.2, "Y"), pad(3.5, 5.6, "Z"), pad(6.5, 0.5, "Z2")]
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    failed, over = route_all(sk, {n: (n, W, C, [i], [i + 1]) for n, i in (("A", 0), ("B", 2), ("C", 4))})
    assert not failed and not over
    L, lines = sk.layer, draw(sk)[0]
    pts = [v for v in range(len(L.xy)) if L.owners[v] and all(k >= 0 for k in L.owners[v])]
    cuts = [(u, v) for i, u in enumerate(pts) for v in pts[i + 1:]
            if not set(L.owners[u]) & set(L.owners[v]) and sk.strip(u, v) is not None]
    assert any(len(sk.across(u, v)) == 3 for u, v in cuts)
    for u, v in cuts:
        assert len(sk.across(u, v)) == sum(_passes(L.xy[u], L.xy[v], line) for line in lines.values())
    # such a cut as a place: its wires, in order from its first point; too full when they do not fit
    u, v = next(c for c in cuts if len(sk.across(*c)) == 3)
    sk.cut(u, v)
    assert sk.live_cuts() == [(u, v)] and not sk.overfull()
    nets = [sk.wires[wid].net for wid in sk.at(("cut", (u, v)))]
    assert nets in (["A", "B", "C"], ["C", "B", "A"])
    fat = Wire(-1, "F", None, L.length(u, v), C, [])
    assert sk.cut_short(u, v, [fat]) == pytest.approx(2 * C)


def walls(sk):
    """The straight cuts from a mesh point to the inside of a wall, past what one triangle has."""
    L = sk.layer
    return [(u, e) for e in sorted(sk.mesh.constrained) for u in range(sk.mesh.n)
            if L.owners[u] and not set(L.owners[u]) & set(L.owners[e[0]]) & set(L.owners[e[1]]) and sk.strip(u, e) is not None]


def test_the_wires_across_a_cut_to_a_wall_are_the_wires_drawn_across_it():
    # A runs along the board's lower edge, past pads that stand between it and the edge or over it: the edge is one
    # long side with no mesh point on it, so what passes between a pad and the edge crosses long sides, which have
    # room, and only the cut to the edge says how much there is
    from pcbweave.topo.draw import draw
    obs = [pad(0.6, 1, "A"), pad(9.4, 1, "A"), pad(1, 3, "B"), pad(9, 3, "B"), pad(2.5, 1.4, "X"), pad(4.1, 1.5, "Y"), pad(6.2, 1.3, "Z")]
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    failed, over = route_all(sk, {n: (n, W, C, [i], [i + 1]) for n, i in (("A", 0), ("B", 2))})
    assert not failed and not over
    L, lines, cuts = sk.layer, draw(sk)[0], walls(sk)
    counts = set()
    for u, e in cuts:
        # (a wire may leave its own copper by another side than the sketch names: the board model's first law)
        others = {wid: line for wid, line in lines.items() if not L.is_own(u, sk.wires[wid].net) and not L.is_own(e[0], sk.wires[wid].net)}
        crossed = [x[0] for x in sk.across(u, e) if x[0] in others]
        assert len(crossed) == sum(_passes(L.xy[u], sk._far(u, e), line) for line in others.values())
        counts.add(len(crossed))
    assert counts == {0, 1}
    # as a place: the room is the way from the point to the wall, less what each asks to be kept from it
    u, e = next(c for c in cuts if len(sk.across(*c)) == 1 and L.owners[c[1][0]] == [-1])
    sk.cut(u, e)
    assert sk.live_cuts() == [(u, e)] and not sk.overfull() and len(sk.at(("cut", (u, e)))) == 1
    fat = Wire(-1, "F", None, math.dist(L.xy[u], sk._far(u, e)), C, [])
    assert sk.cut_short(u, e, [fat]) == pytest.approx(2 * C)


@pytest.mark.parametrize("seed", [28, 47, 101, 110, 125, 194, 224])
def test_a_way_that_joins_a_wire_of_its_net_pays_for_the_cuts_it_passes_from_there_on(seed):
    # a way comes into a cut's strip, joins there a wire of its net that starts inside the strip, and goes on with it
    # past the cut: neither the way before nor that wire crosses the cut, the two together do (the seeds: boards
    # where such a way was the cheapest, through a gap it did not fit)
    rng = random.Random(seed)
    spots = [(1 + i * 1.0 + 0.07 * rng.random(), y) for i in range(9) for y in (rng.choice((0.45, 0.7)), 1.6, 2.7, 4.2)]
    rng.shuffle(spots)
    sk = Sketch(Layer([pad(*s, n) for s, n in zip(spots, "AAABBCCDEFGHIJKLMN")], [(0, 0), (10, 0), (10, 6), (0, 6)], edge_clearance=C))
    failed, _ = route_all(sk, {"trunk": ("A", W, C, [0], [1]), "B": ("B", W, C, [3], [4])})
    assert not failed
    for u, e in walls(sk):
        sk.cut(u, e)
    found = search([sk], "A", W, C, [(0, 2)], [(0, 0), (0, 1)], rip=False)
    if found is not None:
        steps = found[0][0][1]
        wid = sk.add("A", "branch", W, C, [e for e, _ in steps], steps[0][1])
        assert not [c for c in sk.live_cuts() if wid in sk.at(("cut", c)) and sk.cut_short(*c, [sk.wires[wid]]) > ROOM_EPS]


def test_the_wires_between_a_point_inside_a_triangle_and_copper_beyond_it_are_those_of_the_cut_from_its_corner():
    # a via site stands inside a triangle; what passes between it and a pad that is no corner of that triangle
    # is what passes between the corner it stands at and that pad, less the wires it stands beyond
    obs = [pad(1, 2, "A"), pad(9, 2, "A"), pad(1, 3, "B"), pad(9, 3, "B"), pad(1, 4, "C"), pad(9, 4, "C"),
           pad(5, 1.0, "X"), pad(5, 5.2, "Y"), pad(3.5, 5.6, "Z"), pad(6.5, 0.5, "Z2")]
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    failed, over = route_all(sk, {n: (n, W, C, [i], [i + 1]) for n, i in (("A", 0), ("B", 2), ("C", 4))})
    assert not failed and not over
    L, M = sk.layer, sk.mesh
    pts = [v for v in range(len(L.xy)) if L.owners[v] and all(k >= 0 for k in L.owners[v])]
    checked = behind = 0
    for t in M.triangles():
        if not L.is_free(t) or not any(sk.bands(t)):
            continue
        bands = sk.bands(t)
        mid = [sum(L.xy[i][k] for i in t) / 3.0 for k in (0, 1)]
        for c in range(3):
            u = t[c]
            at = tuple(L.xy[u][k] + 1e-4 * (mid[k] - L.xy[u][k]) for k in (0, 1))
            for v in pts:
                strip = sk.strip(u, v) if v not in t else None
                if strip is None or strip[0][0] != t:
                    continue
                found = sk.beyond(t, at, v, bands)
                if found is None:                           # (from a hair inside, the way grazes a mesh point)
                    continue
                first, rest = found
                want = sorted(x[0] for x in sk.across(u, v))
                for k in range(len(bands[c]) + 1):          # standing beyond k wires of the corner's band
                    got = sorted([x[0] for cc, i, x, near in first if (cc == c and i >= k) == near]
                                 + [x[0] for x in rest])
                    lost = sorted(x[0] for x in bands[c][:k] if x[0] in want)
                    assert sorted(got + lost) == want
                    checked += 1
                    behind += bool(lost)
    assert checked > 100 and behind > 10

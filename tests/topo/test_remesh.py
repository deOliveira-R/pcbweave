"""A point put into a sketch, sides turned, the point taken out: the wires stay the wires they were."""
import math
import random

import pytest

from pcbweave.topo import board as topo_board
from pcbweave.topo import remesh
from pcbweave.topo.check import shortfalls
from pcbweave.topo.draw import draw
from pcbweave.topo.follow import follow, sides
from pcbweave.topo.layer import Layer, Obstacle
from pcbweave.topo.sketch import CENTRE, Sketch, route_all

W, C = 0.2, 0.2              # track width and clearance of every test net (mm)
BOARD = [(0, 0), (10, 0), (10, 10), (0, 10)]
SEEDS = range(8)             # random boards tried per property
LENGTH_TOL = 1e-6            # mm: two drawings of one wire are the same length within this
VIA = 0.25                   # mm: radius of the test via (the board's small via)


def pad(x, y, net, half=0.2):
    return Obstacle([(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half)], net, C)


def board(seed):
    """Eight nets between pads on a 2 mm grid, routed: a sketch with wires side by side in many triangles."""
    rng = random.Random(seed)
    spots = [(x, y) for x in range(2, 9, 2) for y in range(2, 9, 2)]
    rng.shuffle(spots)
    obs, conns = [], {}
    for k in range(8):
        (x1, y1), (x2, y2) = spots[2 * k], spots[2 * k + 1]
        obs += [pad(x1, y1, "N%d" % k), pad(x2, y2, "N%d" % k)]
        conns["N%d" % k] = ("N%d" % k, W, C, [2 * k], [2 * k + 1])
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    failed, over = route_all(sk, conns)
    assert not failed and not over
    return sk, rng


def busy(sk):
    """The free triangles some wire passes through, in a fixed order."""
    out = set()
    for w in sk.wires.values():
        for a, b in zip(w.path, w.path[1:]):
            out.add(sk._triangle(a, b))
    return sorted(out)


def regions(sk, t):
    bands = sk.bands(t)
    return [(c, k) for c in range(3) for k in range(len(bands[c]))] + [(CENTRE, 0)]


def inside(sk, t, rng):
    """A point strictly inside triangle t, away from its sides."""
    f = [rng.uniform(0.2, 1.0) for _ in range(3)]
    return tuple(sum(f[i] * sk.layer.xy[t[i]][k] for i in range(3)) / sum(f) for k in range(2))


def state(sk):
    return {w.conn: list(w.path) for w in sk.wires.values()}, {e: list(x) for e, x in sk.cross.items()}


def lengths(sk):
    """{connection: the length of its drawn line}."""
    lines = draw(sk)[0]
    return {sk.wires[wid].conn: sum(math.dist(a, b) for a, b in zip(line, line[1:])) for wid, line in lines.items()}


@pytest.mark.parametrize("seed", SEEDS)
def test_a_point_put_in_and_taken_out_leaves_the_sketch_as_it_was(seed):
    sk, rng = board(seed)
    was = state(sk)
    for t in busy(sk):
        for region in regions(sk, t):
            v = remesh.split(sk, t, region, inside(sk, t, rng))
            sk.check()
            assert state(sk) != was
            remesh.erase(sk, v)
            sk.check()
            assert state(sk) == was


@pytest.mark.parametrize("seed", SEEDS)
def test_the_region_says_which_wires_pass_between_the_point_and_each_corner(seed):
    sk, rng = board(seed)
    for t in busy(sk):
        bands = sk.bands(t)
        for region in regions(sk, t):
            v = remesh.split(sk, t, region, inside(sk, t, rng))
            for c in range(3):
                near = len(bands[c]) if region[0] != c else region[1]
                mine = [sk.wires[x[0]].conn for x in bands[c][:near]]
                got = [sk.wires[x[0]].conn for x in sk.on(t[c], v)]
                assert got[:len(mine)] == mine
                if region[0] == c:              # the wires beyond the point do not come between it and the corner
                    assert len(got) == near
            remesh.erase(sk, v)


@pytest.mark.parametrize("seed", SEEDS)
def test_a_point_put_on_a_side_and_taken_out_leaves_the_sketch_as_it_was(seed):
    sk, rng = board(seed)
    M, xy = sk.mesh, sk.layer.xy
    was, tried = state(sk), 0
    free = lambda u, v: sk.layer.is_free(M.side[(u, v)]) and sk.layer.is_free(M.side[(v, u)])
    for u, v in sorted(e for e in sk.cross if e not in M.constrained and free(*e)):
        # a point of the side on the mesh's whole numbers: its middle, where both ends' sums are even
        if (M.points[u][0] + M.points[v][0]) % 2 or (M.points[u][1] + M.points[v][1]) % 2:
            continue
        mid = ((xy[u][0] + xy[v][0]) / 2, (xy[u][1] + xy[v][1]) / 2)
        for slot in range(len(sk.cross[(u, v)]) + 1):
            crossing = [sk.wires[x[0]].conn for x in sk.on(u, v)]
            p = remesh.split_side(sk, u, v, slot, mid)
            sk.check()
            assert [sk.wires[x[0]].conn for x in sk.on(u, p)] == crossing[:slot]
            assert [sk.wires[x[0]].conn for x in sk.on(p, v)] == crossing[slot:]
            line = M.on_side(p)
            remesh.erase(sk, p)
            sk.check()
            if set(line) != {u, v}:             # (the point was also in line with the two far corners: the
                remesh.flip(sk, *line)          # triangles were joined along that line instead)
            assert state(sk) == was
            tried += 1
    assert tried


@pytest.mark.parametrize("seed", SEEDS)
def test_turning_sides_keeps_the_wires_in_order(seed):
    sk, rng = board(seed)
    M = sk.mesh
    turned = 0
    for _ in range(200):
        sides = sorted(e for e in {(min(u, v), max(u, v)) for u, v in M.side} if M.can_flip(*e)
                       and sk.layer.is_free(M.side[e]) and sk.layer.is_free(M.side[(e[1], e[0])]))
        u, v = rng.choice(sides)
        remesh.flip(sk, u, v)
        turned += 1
    sk.check()
    assert len(sk.wires) == 8 and turned == 200


@pytest.mark.parametrize("seed", SEEDS)
def test_points_stay_in_through_tidying_and_come_out_in_any_order(seed):
    sk, rng = board(seed)
    n_sides = len(sk.mesh.side)
    drawn = lengths(sk)
    points = []
    for _ in range(12):
        t = rng.choice(busy(sk))
        v = remesh.split(sk, t, rng.choice(regions(sk, t)), inside(sk, t, rng))
        remesh.tidy(sk, v)
        sk.check()
        points.append(v)
    rng.shuffle(points)
    for v in points:
        remesh.erase(sk, v)
        sk.check()
    assert len(sk.mesh.side) == n_sides and len(sk.wires) == 8
    # the mesh is another one than at the start, the wires are not: pulled tight they are the lines they were
    now = lengths(sk)
    assert all(abs(now[c] - drawn[c]) <= LENGTH_TOL for c in drawn)
    assert not sk.overfull()


def via(x, y, net="V"):
    return Obstacle(topo_board.polygon("point", (x, y), VIA), net, C, core=[(x, y)], grow=VIA)


@pytest.mark.parametrize("seed", SEEDS)
def test_a_via_planted_among_the_wires_cuts_none_and_comes_out_again(seed):
    sk, rng = board(seed)
    drawn = lengths(sk)
    n_sides, n_obstacles, stood = len(sk.mesh.side), len(sk.layer.obstacles), 0
    for _ in range(10):
        t = rng.choice(busy(sk))                # (the mesh is another one after each via)
        x, y = inside(sk, t, rng)
        planted = remesh.plant(sk, via(x, y), rng.choice(regions(sk, t)), t)
        sk.check()
        assert len(sk.wires) == 8
        if planted is None:
            continue
        stood += 1
        k, c, corners = planted
        # the outline is the obstacle's: forced sides, solid inside, a place for a wire of its net to end on each
        assert len(sk.layer.ends[k]) == len(corners) == topo_board.ARC_SIDES
        assert all(sk.layer.owners[q] == [k] for q in corners)
        remesh.uproot(sk, planted)
        sk.check()
    assert stood and len(sk.mesh.side) == n_sides and len(sk.layer.obstacles) == n_obstacles
    now = lengths(sk)
    assert all(abs(now[conn] - drawn[conn]) <= LENGTH_TOL for conn in drawn)


def test_wires_go_round_a_planted_via_on_the_side_its_region_says():
    # one wire across the board; a via planted in the middle of the largest triangle the wire passes through, once
    # in each region of it: the wire is drawn clear of the via, on one side of it and on the other
    def fresh():
        sk = Sketch(Layer([pad(2, 5, "A"), pad(8, 5, "A")], BOARD, edge_clearance=C))
        assert route_all(sk, {"A": ("A", W, C, [0], [1])}) == (set(), {})
        xy = sk.layer.xy
        area = lambda t: abs((xy[t[1]][0] - xy[t[0]][0]) * (xy[t[2]][1] - xy[t[0]][1])
                             - (xy[t[1]][1] - xy[t[0]][1]) * (xy[t[2]][0] - xy[t[0]][0]))
        t = max(busy(sk), key=area)
        return sk, t, tuple(sum(xy[i][k] for i in t) / 3.0 for k in range(2))

    sk, t, at = fresh()
    seen = set()
    for k in range(len(regions(sk, t))):
        sk, t, at = fresh()
        wid = next(iter(sk.wires))
        planted = remesh.plant(sk, via(*at), regions(sk, t)[k], t)
        assert planted is not None
        sk.check()
        line = draw(sk)[0][wid]
        assert not shortfalls(sk, {wid: line}, LENGTH_TOL)
        # the side of the wire's line the via stands on, by the piece of the line nearest it
        a, b = min(zip(line, line[1:]), key=lambda ab: math.dist(at, ((ab[0][0] + ab[1][0]) / 2, (ab[0][1] + ab[1][1]) / 2)))
        seen.add((b[0] - a[0]) * (at[1] - a[1]) - (b[1] - a[1]) * (at[0] - a[0]) > 0)
    assert seen == {True, False}


@pytest.mark.parametrize("at", [(4.2, 5.9), (5.1, 6.1), (5.7, 6.1), (4.8, 6.8)])
def test_a_wire_that_goes_past_a_point_to_come_round_it_is_pulled_in_when_the_point_goes(at):
    """The wire goes out close past a point, round another pad, round the point, and back beside itself: without the
    point it has no cause to go out at all. Its way out and its way back pass the point too, and go with the rest."""
    sk = Sketch(Layer([pad(1, 5, "A"), pad(2, 8.5, "A"), pad(7, 7, "B")], BOARD, edge_clearance=C))
    x, y = at
    v = remesh.split(sk, sk.mesh.locate(remesh._nm(at)), (CENTRE, 0), at)
    out = [(1, 5), (3, 5.2), (x, y - 0.3), (8.8, 5.2), (8.8, 8.8), (3.5, 8.8), (3.5, y - 0.1), (x + 0.1, y - 0.1)]
    home = [(x + 0.1, y + 0.1), (3.6, y + 0.1), (3.6, 8.4), (8.4, 8.4), (8.4, 5.5), (x, y - 0.2), (3, 5.5), (2, 8.5)]
    assert follow(sk, {"A": ("A", W, C, [0], [1])}, {"A": out + home}) == ([], [])
    sk.check()
    (wid,) = sk.wires
    assert len(sk.wires[wid].path) > 20
    remesh.erase(sk, v)
    sk.check()
    assert sk.wires[wid].path == sides(sk.layer, [(1, 5), (2.5, 5.5), (2, 8.5)], [0], [1])

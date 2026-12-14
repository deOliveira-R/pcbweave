"""A wire laid along a drawn line: the walk through the mesh, and the wire it gives."""
import pytest

from pcbweave.topo.draw import draw
from pcbweave.topo.follow import _turn, crossings, follow, sides
from pcbweave.topo.layer import NM_PER_MM, Layer, Obstacle
from pcbweave.topo.mesh import orient
from pcbweave.topo.sketch import Sketch, route_all

W, C = 0.2, 0.2              # track width and clearance of every test net (mm)
BOARD = [(0, 0), (10, 0), (10, 10), (0, 10)]
HALF = 0.3                   # mm: half the side of a test pad


def pad(x, y, net):
    return Obstacle([(x - HALF, y - HALF), (x + HALF, y - HALF), (x + HALF, y + HALF), (x - HALF, y + HALF)], net, C)


def test_a_moved_point_is_never_on_a_line():
    a, b = (0, 0), (4, 4)
    assert orient(a, b, (2, 2)) == 0
    # the point moved by (e, e * e) falls right of the line going up at 45 degrees; the line moved leaves it left
    assert _turn(a, b, (2, 2), (0, 0, 1)) == -1
    assert _turn(a, b, (2, 2), (1, 1, 0)) == 1
    # a level line: only the second-order step tells
    assert _turn((0, 0), (4, 0), (2, 0), (0, 0, 1)) == 1
    assert _turn((0, 0), (4, 0), (2, 0), (1, 1, 0)) == -1
    assert _turn(a, b, (0, 3), (0, 0, 1)) == 1 and _turn(a, b, (3, 0), (1, 1, 0)) == -1      # off the line: as orient


def layer():
    #  a . m . b      net "n" from a to b; m is another net's pad in the straight way
    return Layer([pad(2, 5, "n"), pad(8, 5, "n"), pad(5, 5, "m")], BOARD, edge_clearance=C)


def test_the_walk_starts_on_a_pads_diagonal_and_leaves_by_its_corner():
    L = layer()
    # from the middle of pad a (on the diagonal the mesh cut it by) out through its corner, exactly
    start, steps = crossings(L.mesh, [(2 * NM_PER_MM, 5 * NM_PER_MM), (3 * NM_PER_MM, 6 * NM_PER_MM)])
    assert L.solid.get(start) == [0]
    assert not L.is_free(start) and L.is_free(steps[-1][1])
    assert sum(1 for e, _ in steps if e in L.mesh.constrained) == 1


@pytest.mark.parametrize("above", [True, False])
def test_a_wire_follows_its_line_round_the_side_it_went(above):
    L = layer()
    y = 5 + (3 * HALF if above else -3 * HALF)
    way = [(2, 5), (3.5, y), (6.5, y), (8, 5)]
    sk = Sketch(L)
    assert follow(sk, {"n": ("n", W, C, [0], [1])}, {"n": way}) == ([], [])
    sk.check()
    (w,) = sk.wires.values()
    assert w.path == sides(L, way, [0], [1])
    assert w.path[0] in L.mesh.constrained and w.path[-1] in L.mesh.constrained
    # drawn, the wire passes pad m on the side its line did
    (line,) = draw(sk)[0].values()
    over_m = [p[1] + (q[1] - p[1]) * (5 - p[0]) / (q[0] - p[0]) for p, q in zip(line, line[1:]) if p[0] < 5 <= q[0]]
    assert len(over_m) == 1 and ((over_m[0] > 5 + HALF) if above else (over_m[0] < 5 - HALF))
    other = Sketch(L)
    follow(other, {"n": ("n", W, C, [0], [1])}, {"n": [(x, 10 - yy) for x, yy in way]})
    assert next(iter(other.wires.values())).path != w.path


def test_a_line_that_comes_back_through_a_side_does_not_cross_it():
    L = layer()
    straight = [(2, 5), (3.5, 6), (6.5, 6), (8, 5)]
    wiggle = [(2, 5), (3.5, 6), (4.0, 7.5), (4.2, 6), (6.5, 6), (8, 5)]
    a, b = sides(L, straight, [0], [1]), sides(L, wiggle, [0], [1])
    assert b is not None and all(x != y for x, y in zip(b, b[1:]))
    assert a[0] == b[0] and a[-1] == b[-1]


def test_a_line_that_starts_outside_its_copper_or_meets_other_copper_is_no_wire():
    L = layer()
    assert sides(L, [(3.5, 6), (8, 5)], [0], [1]) is None           # starts in free space
    assert sides(L, [(2, 5), (8, 5)], [0], [1]) is None             # straight through pad m
    sk = Sketch(L)
    assert follow(sk, {"n": ("n", W, C, [0], [1])}, {"n": [(2, 5), (8, 5)]}) == (["n"], [])
    assert not sk.wires


def test_two_wires_from_one_pad_take_the_order_their_lines_have():
    #  b1          two wires leave pad a's right side for b1 (up) and b2 (down): whichever is laid first, the
    #  a           sketch is the same and passes its own check
    #  b2
    obs = [pad(2, 5, "n"), pad(8, 8, "n"), pad(8, 2, "n")]
    ways = {"up": [(2, 5), (4, 5.1), (8, 8)], "down": [(2, 5), (4, 4.9), (8, 2)]}
    conns = {"up": ("n", W, C, [0], [1]), "down": ("n", W, C, [0], [2])}
    orders = []
    for names in (["up", "down"], ["down", "up"]):
        sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
        for n in names:
            assert follow(sk, {n: conns[n]}, ways) == ([], [])
        sk.check()
        first = next(iter(sk.wires.values())).path[0]
        orders.append([sk.wires[x[0]].conn for x in sk.cross[first]] if all(w.path[0] == first for w in sk.wires.values()) else None)
    assert orders[0] == orders[1]


def test_followed_wires_are_kept_by_the_search_that_comes_after():
    L = layer()
    sk = Sketch(L)
    conns = {"n": ("n", W, C, [0], [1])}
    follow(sk, conns, {"n": [(2, 5), (3.5, 6), (6.5, 6), (8, 5)]})
    path = list(next(iter(sk.wires.values())).path)
    failed, over = route_all(sk, conns)
    assert not failed and not over and [w.path for w in sk.wires.values()] == [path]


def test_coppers_whose_outlines_meet_need_no_wire():
    # two pads of one net that overlap by a hair, given as separate ends
    L = Layer([pad(2, 5, "n"), pad(2 + 2 * HALF - 0.001, 5, "n")], BOARD, edge_clearance=C)
    sk = Sketch(L)
    assert follow(sk, {"n": ("n", W, C, [0], [1])}, {"n": [(2, 5), (2 + 2 * HALF, 5)]}) == ([], ["n"])
    assert not sk.wires

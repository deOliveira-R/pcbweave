"""Round copper: the mesh cuts a via as a polygon drawn outside it, the room rule, the drawing and its test use
the true circle."""
import math
from types import SimpleNamespace

from pcbweave.topo import board, check, replay
from pcbweave.topo.draw import draw
from pcbweave.topo.follow import follow
from pcbweave.topo.layer import Layer, Obstacle
from pcbweave.topo.sketch import Sketch, route_all

from .test_sketch import BOARD, C, W, pad

R = 0.3                      # mm: radius of the test vias (chosen: the half side of the test pads)
TOL = 1e-9                   # mm: two computed lengths this near are equal
GRID = 4e-6                  # mm: lengths between mesh points are this exact (each point is rounded to 1 nm)
NOISE = 1e-6                 # mm a drawn track may fall short: float rounding only, not the arcs' sag (which lies
                             # outside the arc)


def via(x, y, net, r=R):
    return Obstacle(board.polygon("point", (x, y), r), net, C, core=[(x, y)], grow=r)


def test_a_vias_corners_stand_proud_of_it_and_owe_that_much_less():
    L = Layer([via(5, 5, "a")], BOARD, edge_clearance=C)
    proud = R / math.cos(math.pi / board.ARC_SIDES) - R
    corners = [v for v in range(L.mesh.n) if 0 in L.owners[v]]
    assert len(corners) == board.ARC_SIDES
    for v in corners:
        assert abs(L.proud[v][0] - proud) < GRID
        assert abs(L.clearance_at(v, "b", C) - (C - proud)) < GRID
        assert L.clearance_at(v, "a", C) == 0.0
        hub, far = L.hub_at(v, "b", C)
        assert hub == (5.0, 5.0) and abs(far - (R + proud)) < GRID


def test_a_pad_with_no_core_is_its_own_outline():
    L = Layer([pad(5, 5, "a")], BOARD, edge_clearance=C)
    v = next(v for v in range(L.mesh.n) if 0 in L.owners[v])
    assert L.proud[v] == [0.0] and L.hub_at(v, "b", C) == (L.xy[v], 0.0) and L.clearance_at(v, "b", C) == C


def gap_layer(room):
    """Two vias of other nets, `room` apart (copper to copper) across the straight way from pad a to pad b."""
    half = room / 2 + R
    return Layer([pad(2, 5, "n"), pad(8, 5, "n"), via(5, 5 - half, "x"), via(5, 5 + half, "y")], BOARD, edge_clearance=C)


def test_a_track_just_fits_between_two_vias_and_is_drawn_legal():
    L = gap_layer(W + 2 * C + GRID)             # the polygons' corners are nearer than that
    sk = Sketch(L)
    failed, over = route_all(sk, {"n": ("n", W, C, [0], [1])})
    assert not failed and not over
    (w,) = sk.wires.values()
    assert any(all(any(k in (2, 3) for k in L.owners[v]) for v in e) for e in w.path)      # it took the gap
    lines, tight = draw(sk)
    assert not tight and not check.shortfalls(sk, lines, slack=NOISE)


def test_a_track_does_not_fit_in_a_gap_a_hair_too_small():
    L = gap_layer(W + 2 * C - 0.001)
    sk = Sketch(L)
    route_all(sk, {"n": ("n", W, C, [0], [1])})
    (w,) = sk.wires.values()
    assert not any(all(any(k in (2, 3) for k in L.owners[v]) for v in e) for e in w.path)  # it went round


def test_the_test_of_a_drawing_measures_to_the_circle_not_the_polygon():
    L = Layer([pad(2, 5, "n"), pad(8, 5, "n"), via(5, 5, "x")], BOARD, edge_clearance=C)
    sk = Sketch(L)
    route_all(sk, {"n": ("n", W, C, [0], [1])})
    (wid,) = sk.wires
    y = 5 + R + C + W / 2                       # a level track exactly one clearance from the circle
    line = lambda yy: {wid: [(2, 5), (2, yy), (8, yy), (8, 5)]}
    assert not check.shortfalls(sk, line(y), slack=TOL)
    bad = check.shortfalls(sk, line(y - 0.01))
    assert bad and abs(max(b[2] for b in bad) - 0.01) < TOL
    hits = check.obstacle_hits(sk, line(y - 0.01))
    assert hits and all(h[2] == (5.0, 5.0) and abs(h[3] - (R + C + W / 2)) < TOL for h in hits)


def test_a_wire_goes_the_long_way_round_a_via_another_wire_comes_out_of():
    #        b1            wire a leaves the via eastwards; wire b starts above it, north-east of the via, and ends
    #   (via)----a2        below it: it cannot cross a, so it goes round the via's west side, more than half a turn
    #        b2
    obs = [via(5, 5, "a"), pad(9, 5, "a"), pad(6.5, 3.5, "b"), pad(7.5, 6.6, "b")]
    L = Layer(obs, BOARD, edge_clearance=C)
    sk = Sketch(L)
    out = R + C + W / 2 + 0.3
    ways = {"a": [(5, 5), (9, 5)],
            "b": [(6.5, 3.5), (5, 5 - out), (5 - out, 5), (5, 5 + out), (7.5, 6.6)]}
    conns = {"a": ("a", W, C, [0], [1]), "b": ("b", W, C, [2], [3])}
    assert follow(sk, conns, ways) == ([], [])
    sk.check()
    lines, tight = draw(sk)
    assert not check.shortfalls(sk, lines, slack=NOISE)
    b = lines[next(w.id for w in sk.wires.values() if w.net == "b")]
    assert min(x for x, _ in b) < 5 - R - C                         # it passes west of the via
    # and hugs it: an arc about the via's middle at one clearance and half a width
    west = [p for p in b if p[0] < 5 - R]
    assert west and all(math.hypot(x - 5, y - 5) < R + C + W / 2 + 0.002 for x, y in west)


def test_the_ring_round_a_hole_is_the_narrowest_copper_whatever_the_pads_shape():
    item = lambda kind, core, r: SimpleNamespace(core_kind=kind, core=core, radius=r)
    square = [(0, 0), (1.5, 0), (1.5, 1.5), (0, 1.5)]
    assert abs(board._ring(item("polygon", square, 0.0), item("point", (0.75, 0.75), 0.4)) - 0.35) < TOL
    assert abs(board._ring(item("polygon", square, 0.1), item("point", (0.5, 0.75), 0.4)) - 0.2) < TOL      # off centre
    assert abs(board._ring(item("point", (0, 0), 0.25), item("point", (0, 0), 0.125)) - 0.125) < TOL
    # a slot in an oval pad: the copper's core is the slot's own middle line
    assert abs(board._ring(item("segment", ((0, 0), (1, 0)), 0.5), item("segment", ((0, 0), (1, 0)), 0.3)) - 0.2) < TOL
    assert board._ring(item("polygon", square, 0.0), item("point", (0.2, 0.75), 0.4)) < 0                 # it breaks out


def test_of_two_pieces_one_track_runs_over_the_nearer_comes_first():
    square = lambda x: SimpleNamespace(core_kind="polygon", core=[(x - 0.3, -0.3), (x + 0.3, -0.3), (x + 0.3, 0.3), (x - 0.3, 0.3)],
                                       radius=0.0, bbox=(x - 0.3, -0.3, x + 0.3, 0.3))
    p0, mid, p1 = square(0), SimpleNamespace(core_kind="point", core=(3, 0), radius=0.25, bbox=(2.75, -0.25, 3.25, 0.25)), square(6)
    track = SimpleNamespace(core_kind="segment", core=((0, 0), (6, 0)), radius=0.1, bbox=(-0.1, -0.1, 6.1, 0.1))
    here = [p1, mid, p0, track]                                     # the far piece is listed first
    piece, pts = replay._chain(here, [False, False, False, True], {0: [3], 1: [3], 2: [3], 3: [0, 1, 2]},
                               {id(p1): 2, id(mid): 1, id(p0): 0}, {0})
    assert piece == 1
    assert pts[0] == (3.0, 0.0) and pts[-1] == (0.0, 0.0)           # from the via's middle to the first pad's

"""The sketch's own test of a drawing, the funnel, and the loop that re-routes what falls short."""
import math

from pcbweave.topo import check
from pcbweave.topo.draw import _funnel
from pcbweave.topo.layer import Layer
from pcbweave.topo.sketch import Sketch, settle

from .test_sketch import BOARD, C, W, channel, pad, routed

TOL = 1e-9                   # mm: two computed lengths this near are equal
SLACK = 0.004                # mm a drawn track may fall short (as in test_draw: the arcs' straight pieces)


def test_segment_gap_of_crossing_parallel_and_end_to_end_segments():
    assert check.segment_gap((0, 0), (2, 2), (0, 2), (2, 0)) == 0.0
    assert abs(check.segment_gap((0, 0), (4, 0), (1, 1), (3, 1)) - 1.0) < TOL
    assert abs(check.segment_gap((0, 0), (1, 0), (4, 4), (5, 4)) - 5.0) < TOL          # (1, 0) to (4, 4)


def test_nearest_on_gives_the_obstacle_point():
    gap, at = check.nearest_on((0, 0), (4, 0), (2, 1), (2, 3))
    assert abs(gap - 1.0) < TOL and at == (2, 1)


def one_wire():
    """A to A straight past a pad of B that is clear of the straight line."""
    sk, failed, over = routed([pad(2, 5, "A"), pad(8, 5, "A"), pad(5, 7, "B")], {"A": (0, 1)})
    assert not failed and not over
    (wid,) = sk.wires
    return sk, wid


def test_a_straight_track_clear_of_everything_is_legal():
    sk, wid = one_wire()
    assert not check.shortfalls(sk, {wid: [(2, 5), (8, 5)]})


def test_a_track_too_near_a_pad_falls_short_by_what_is_missing():
    sk, wid = one_wire()
    # the pad of B spans y 6.7 to 7.3: a track at y = 6.4 has its edge 0.2 from it, exactly its clearance
    assert not check.shortfalls(sk, {wid: [(2, 5), (2, 6.4), (8, 6.4), (8, 5)]}, slack=TOL)
    bad = check.shortfalls(sk, {wid: [(2, 5), (2, 6.45), (8, 6.45), (8, 5)]})
    assert [b[0] for b in bad] == [wid] and abs(bad[0][2] - 0.05) < TOL
    assert not check.shortfalls(sk, {wid: [(2, 5), (2, 6.45), (8, 6.45), (8, 5)]}, slack=0.05 + TOL)
    hits = check.obstacle_hits(sk, {wid: [(2, 5), (2, 6.45), (8, 6.45), (8, 5)]})
    # one hit for each side of the pad the piece is too near: all on the piece that passes it, at the pad's near side
    assert hits and {(h[0], h[1]) for h in hits} == {(wid, 1)}
    assert all(abs(h[3] - (W / 2 + C)) < TOL and abs(h[2][1] - 6.7) < TOL for h in hits)


def test_two_tracks_of_different_nets_keep_their_clearance_and_one_net_does_not():
    obs = [pad(2, 3, "A"), pad(8, 3, "A"), pad(2, 7, "B"), pad(8, 7, "B")]
    sk, failed, over = routed(obs, {"A": (0, 1), "B": (2, 3)})
    a, b = (next(w.id for w in sk.wires.values() if w.net == n) for n in "AB")
    pitch = W + C
    ok = {a: [(2, 3), (2, 5), (8, 5), (8, 3)], b: [(2, 7), (2, 5 + pitch), (8, 5 + pitch), (8, 7)]}
    assert not check.shortfalls(sk, ok, slack=TOL)
    near = {a: ok[a], b: [(2, 7), (2, 5 + pitch - 0.03), (8, 5 + pitch - 0.03), (8, 7)]}
    bad = check.shortfalls(sk, near)
    assert {x[0] for x in bad} == {a, b} and all(abs(x[2] - 0.03) < TOL for x in bad)
    sk.wires[b].net = "A"                                 # the same copper: no clearance between them
    assert not [x for x in check.shortfalls(sk, near) if 4 < x[1][1] < 6]      # the two long pieces


def test_a_wire_inside_copper_of_its_net_still_keeps_its_clearance_from_another_nets_wire():
    # a wide pad of A in the middle, which A's wire runs across; B's wire comes over that pad too near A's wire
    obs = [pad(2, 5, "A"), pad(8, 5, "A"), pad(5, 5, "A", half=1.0), pad(3, 8, "B"), pad(7, 8, "B")]
    sk, failed, over = routed(obs, {"A": (0, 1), "B": (3, 4)})
    a, b = (next(w.id for w in sk.wires.values() if w.net == n) for n in "AB")
    # A's piece (4.5, 5)-(5.5, 5) is wholly inside the wide pad; B's tip is 0.3 from it, 0.4 owed (W + C), and more
    # than that from A's pieces outside the pad
    lines = {a: [(2, 5), (4.5, 5), (5.5, 5), (8, 5)], b: [(3, 8), (5, 5.3), (7, 8)]}
    bad = check.shortfalls(sk, lines)
    assert a in {x[0] for x in bad}           # (inside its pad A's wire is that pad, but B's wire is not)
    # two wires of A that end on the wide pad do meet inside it
    sk.wires[b].net = "A"
    assert a not in {x[0] for x in check.shortfalls(sk, lines)}


def test_the_rim_keeps_its_clearance():
    sk, wid = one_wire()
    bad = check.shortfalls(sk, {wid: [(2, 5), (2, 0.25), (8, 0.25), (8, 5)]})   # edge 0.15 from the rim, 0.2 owed
    assert bad and abs(max(b[2] for b in bad) - 0.05) < TOL


def test_funnel_is_straight_through_wide_gates_and_turns_at_a_corner():
    wide = [((x, 5.0), (x, -5.0)) for x in (1.0, 2.0, 3.0)]            # left of a wire going +x is +y
    assert _funnel((0.0, 0.0), (4.0, 0.0), wide) == []
    # the second gate lies wholly above the straight line: the line turns at its right (lower) point
    gates = [((1.0, 5.0), (1.0, -5.0)), ((2.0, 6.0), (2.0, 3.0)), ((3.0, 5.0), (3.0, -5.0))]
    assert _funnel((0.0, 0.0), (4.0, 0.0), gates) == [((2.0, 3.0), 1, "R")]
    gates[1] = ((2.0, -3.0), (2.0, -6.0))
    assert _funnel((0.0, 0.0), (4.0, 0.0), gates) == [((2.0, -3.0), 1, "L")]


def test_funnel_line_is_the_shortest_through_a_zigzag():
    gates = [((1.0, 4.0), (1.0, 2.0)), ((2.0, -2.0), (2.0, -4.0)), ((3.0, 4.0), (3.0, 2.0))]
    corners = [c[0] for c in _funnel((0.0, 0.0), (4.0, 0.0), gates)]
    assert corners == [(1.0, 2.0), (2.0, -2.0), (3.0, 2.0)]


def test_settle_gives_a_legal_drawing_of_a_full_channel():
    obs, pairs = channel(3 * W + 4 * C, 3)
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    conns = {net: (net, W, C, [a], [b]) for net, (a, b) in pairs.items()}
    failed, over, lines, bad = settle(sk, conns, slack=SLACK)
    assert not failed and not over and not bad and len(lines) == 3
    sk.check()
    for wid, line in lines.items():
        assert math.dist(line[0], line[-1]) > 6.0          # from the pad below the walls to the pad above


def test_settle_reports_what_it_could_not_make_legal():
    obs, pairs = channel(3 * W + 4 * C, 4)                 # one net too many for the gap
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    conns = {net: (net, W, C, [a], [b]) for net, (a, b) in pairs.items()}
    failed, over, lines, bad = settle(sk, conns, slack=SLACK)
    assert failed or over or bad


def round_a_pad():
    obs = [pad(2, 5, "A"), pad(8, 5, "A"), pad(5, 5, "B", half=1.0)]
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    return sk, {"A": ("A", W, C, [0], [1])}


def side_of_pad(line):
    """+1 when the line passes the middle pad on the side of larger y, -1 on the other."""
    return 1 if max(line, key=lambda p: abs(p[1] - 5.0))[1] > 5.0 else -1


def test_settle_moves_a_wire_whose_drawing_falls_short(monkeypatch):
    sk, conns = round_a_pad()
    real, calls = check.shortfalls, []

    def first_drawing_is_short(sketch, lines, slack=0.0):
        calls.append({wid: side_of_pad(line) for wid, line in lines.items()})
        if len(calls) == 1:                                # where the wire passes the pad, wherever that is
            (wid, line), = lines.items()
            return [(wid, max(line, key=lambda p: abs(p[1] - 5.0)), 0.05)]
        return real(sketch, lines, slack)
    monkeypatch.setattr(check, "shortfalls", first_drawing_is_short)
    failed, over, lines, bad = settle(sk, conns, slack=SLACK)
    assert not failed and not over and not bad and len(calls) == 2
    (before,), (after,) = calls[0].values(), calls[1].values()
    assert after == -before                                # charged where it fell short, it went round the other way
    assert sk.blocked and all(net == "A" for net, _ in sk.blocked)
    sk.check()
    assert set(lines) == set(sk.wires) and side_of_pad(next(iter(lines.values()))) == after


def test_settle_leaves_the_sketch_at_the_best_drawing(monkeypatch):
    sk, conns = round_a_pad()
    short = iter([0.05, 0.01, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08])      # mm short at each drawing: the second is best
    seen = []

    def always_short(sketch, lines, slack=0.0):
        (wid, line), = lines.items()
        seen.append((wid, list(line)))
        return [(wid, line[len(line) // 2], next(short))]
    monkeypatch.setattr(check, "shortfalls", always_short)
    failed, over, lines, bad = settle(sk, conns)
    assert len(seen) == 8 and [b[2] for b in bad] == [0.01]
    assert lines == {seen[1][0]: seen[1][1]}
    assert set(sk.wires) == {seen[1][0]}                   # the sketch holds the wire of that drawing again
    sk.check()


def test_a_wire_too_wide_to_stand_anywhere_on_a_pads_outline_cannot_leave_it():
    # a pad between two long neighbours 0.2 away: the roomiest point of its outline is the middle of an end,
    # 0.5 from either neighbour, so a wire leaves it only if half its width and the clearance fit in that
    from pcbweave.topo.layer import Obstacle
    tall = lambda x, net: Obstacle([(x - 0.3, 3.5), (x + 0.3, 3.5), (x + 0.3, 6.5), (x - 0.3, 6.5)], net, C)
    L = Layer([tall(4.2, "A"), pad(5.0, 5.0, "B"), tall(5.8, "C")], BOARD, edge_clearance=C)
    widest = 2.0 * (0.5 - C)
    assert check.leaves(L, L.obstacles[1], widest - 0.02, C)
    assert not check.leaves(L, L.obstacles[1], widest + 0.02, C)
    assert check.leaves(L, L.obstacles[0], widest + 0.02, C)         # (an outer one has its far side free)

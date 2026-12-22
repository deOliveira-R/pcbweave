"""The drawing of a sketch that fits is legal copper: checked here against the layer's own polygons."""
import math
import random

import pytest

from pcbweave.topo import check
from pcbweave.topo.draw import draw

from .test_sketch import BOARD, C, W, channel, pad, routed

SLACK = 0.004                # mm a drawn track may fall short of a clearance (the straight pieces round a corner
                             # lie up to 0.14 % of the radius off the arc; a channel filled exactly has no spare)


def shortfalls(sk, lines):
    return check.shortfalls(sk, lines, SLACK)


def drawn(obstacles, pairs):
    sk, failed, over = routed(obstacles, pairs)
    assert not failed and not over
    lines, tight = draw(sk)
    assert not tight
    return sk, lines


def test_a_wire_is_drawn_round_a_pad():
    sk, lines = drawn([pad(2, 5, "A"), pad(8, 5, "A"), pad(5, 5, "B", half=1.0)], {"A": (0, 1)})
    assert not shortfalls(sk, lines)
    (line,) = lines.values()
    length = sum(math.dist(a, b) for a, b in zip(line, line[1:]))
    assert length < 5.4 + 2 * 1.2 + 1.0          # pad to pad, round the corner of the pad between, and no further


def test_a_full_channel_is_drawn():
    sk, lines = drawn(*channel(3 * W + 4 * C, 3))
    assert not shortfalls(sk, lines)


@pytest.mark.parametrize("seed", range(12))
def test_random_nets_are_drawn(seed):
    rng = random.Random(seed)
    spots = [(x, y) for x in range(2, 9, 2) for y in range(2, 9, 2)]
    rng.shuffle(spots)
    obs, pairs = [], {}
    for k in range(8):
        (x1, y1), (x2, y2) = spots[2 * k], spots[2 * k + 1]
        obs += [pad(x1, y1, "N%d" % k, half=0.2), pad(x2, y2, "N%d" % k, half=0.2)]
        pairs["N%d" % k] = (2 * k, 2 * k + 1)
    sk, lines = drawn(obs, pairs)
    assert not shortfalls(sk, lines)


def test_a_track_wider_than_its_pad_ends_at_the_end_of_the_pad_it_comes_in_by():
    # a long narrow pad entered at its west end by a track twice its width: the track ends as far inside as the pad
    # goes, at that end, and not at the pad's middle (from where the pull went round the wrong end of the pad
    # beside it, board1's M_101 at U101)
    from pcbweave.topo.draw import _anchor
    from pcbweave.topo.layer import Obstacle
    core = [(1.0, -0.05), (-1.0, -0.05), (-1.0, 0.05), (1.0, 0.05)]
    pad = Obstacle([(1.1, -0.15), (-1.1, -0.15), (-1.1, 0.15), (1.1, 0.15)], "A", 0.2, core=core, grow=0.1)
    x, y = _anchor(pad, (-1.2, 0.0), 0.5)
    assert x < -0.9 and abs(y) < 0.05 + 1e-9
    x, y = _anchor(pad, (-1.2, 0.0), 0.25)                  # (one that fits: half a width in from the outline)
    assert abs(x + 0.975) < 1e-9 and abs(y) < 0.025 + 1e-9


def test_a_track_ends_clear_of_a_board_edge_that_cuts_into_its_pad():
    # a 4 mm square pad with a slot down its middle (a power jack's): a track that comes in over the slot's end
    # ends on the copper beside the slot, as far from the slot as a track keeps from a board edge
    import math
    from pcbweave.topo.draw import _anchor, _edges_by
    from pcbweave.topo.layer import Layer, Obstacle
    square = [(-2.0, -2.0), (2.0, -2.0), (2.0, 2.0), (-2.0, 2.0)]
    slot = [(-0.5, -1.75), (0.5, -1.75), (0.5, 1.75), (-0.5, 1.75)]
    pad = Obstacle(square, "A", 0.2, core=square)
    edge, width = 0.3, 0.25
    L = Layer([pad], [(-10.0, -10.0), (10.0, -10.0), (10.0, 10.0), (-10.0, 10.0)], [slot], edge)
    assert _anchor(pad, (0.0, -2.0), width) == (0.0, -2.0 + width / 2.0)         # (with no edge known: over the slot)
    x, y = _anchor(pad, (0.0, -2.0), width, _edges_by(L, pad, width))
    assert y == -2.0 + width / 2.0
    corner = min(slot, key=lambda p: math.hypot(p[0] - x, p[1] - y))
    assert math.hypot(corner[0] - x, corner[1] - y) == pytest.approx(edge + width / 2.0, abs=1e-6)
    # a pad the edges leave no room on: the end it had before
    assert _anchor(pad, (0.0, -2.0), width, [((-3.0, 0.0), (3.0, 0.0), 5.0)]) == (0.0, -2.0 + width / 2.0)


def lip():
    """A round pad that a strip without tracks crosses, off its middle: the copper beyond the strip is a lip 0.4 mm deep.
    A second pad of the net lies on the lip's side."""
    from pcbweave.topo.board import polygon
    from pcbweave.topo.layer import VOID, Obstacle
    middle, radius = (5.0, 5.0), 1.75
    round_pad = Obstacle(polygon("point", middle, radius), "A", C, core=[middle], grow=radius)
    strip = Obstacle([(1.0, 6.0), (9.0, 6.0), (9.0, 6.35), (1.0, 6.35)], None, 0.0, VOID)
    return round_pad, strip, pad(5, 9, "A")


def test_a_track_ends_on_the_part_of_its_pad_it_comes_to():
    # (it went on to the pad's middle, across the strip, whatever its way was: no price could mend it)
    round_pad, strip, other = lip()
    sk, lines = drawn([round_pad, strip, other], {"A": (0, 2)})
    assert not check.shortfalls(sk, lines, SLACK)
    (line,) = lines.values()
    x, y = min((line[0], line[-1]), key=lambda p: p[1])
    assert y > 6.35 + W / 2.0 - SLACK and math.dist((x, y), (5.0, 5.0)) <= 1.75 / math.cos(math.pi / 24) + 1e-9


def test_wires_of_one_net_that_lie_on_each_other_take_the_room_of_the_widest_of_them():
    # a wide and a narrow wire of one net are one track where they run together: the next net's wire keeps its
    # clearance from the wide one's edge, whichever of the two the order puts beside it
    from pcbweave.topo.draw import _offsets
    from pcbweave.topo.sketch import Wire
    wide, thin, other = Wire(0, "G", None, 0.30, 0.15, []), Wire(1, "G", None, 0.20, 0.15, []), Wire(2, "S", None, 0.10, 0.15, [])
    first = lambda w: 0.15 + w.width / 2.0
    for pair in ([wide, thin], [thin, wide]):
        at = _offsets(pair + [other], first)
        assert at[0] == at[1] == pytest.approx(0.15 + 0.15)
        assert at[2] == pytest.approx(at[0] + 0.15 + 0.15 + 0.05)


def test_a_wire_passes_the_round_end_of_a_wider_wire_that_stands_out_of_its_copper():
    """A wire wider than the stub it ends on: its round end is copper beyond the stub's, and the wire of another net
    that passes the stub's tip keeps its distance from that."""
    from pcbweave.topo.board import polygon
    from pcbweave.topo.follow import follow
    from pcbweave.topo.layer import Layer, Obstacle
    from pcbweave.topo.sketch import Sketch
    wide, narrow, tip = 0.5, 0.2, (4.0, 5.0)
    stub = Obstacle(polygon("segment", (tip, (2.0, 5.0)), narrow / 2.0), "n", C, core=[tip, (2.0, 5.0)],
                    grow=narrow / 2.0)
    # n leaves the tip downwards; m comes over the stub and turns down round its tip, outside n
    obs = [stub, pad(4.0, 1.5, "n"), pad(2.0, 6.2, "m"), pad(7.0, 3.0, "m")]
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    conns = {"n": ("n", wide, C, [0], [1]), "m": ("m", W, C, [2], [3])}
    ways = {"n": [tip, (4.0, 1.5)], "m": [(2.0, 6.2), (4.6, 6.0), (7.0, 3.0)]}
    assert follow(sk, conns, ways) == ([], [])
    assert not sk.overfull()
    assert shortfalls(sk, draw(sk)[0]) == []


def test_a_push_holds_for_every_piece_that_comes_too_near():
    """A wide wire ends on a small round pad and another bends round that end: the pieces of the bend come too near the
    same point one after the other, as the line moves, and the push is for all of them."""
    from pcbweave.topo.board import polygon
    from pcbweave.topo.follow import follow
    from pcbweave.topo.layer import Layer, Obstacle
    from pcbweave.topo.sketch import Sketch
    at, radius = (5.0, 5.0), 0.15
    obs = [Obstacle(polygon("point", at, radius), "n", C, core=[at], grow=radius), pad(4.6, 2.2, "n"), pad(1.4, 7.1, "m"),
           pad(5.7, 2.1, "m")]
    sk = Sketch(Layer(obs, BOARD, edge_clearance=C))
    conns = {"n": ("n", 0.5, C, [0], [1]), "m": ("m", 0.5, C, [2], [3])}
    assert follow(sk, conns, {"n": [at, (4.6, 2.2)], "m": [(1.4, 7.1), (6.0, 6.0), (5.7, 2.1)]}) == ([], [])
    assert not sk.overfull()
    assert shortfalls(sk, draw(sk)[0]) == []

"""Which pieces of one net's copper touch: the question every replayed connection starts from."""
import math
from types import SimpleNamespace

from pcbweave.geometry.primitives import core_distance
from pcbweave.topo import replay

SIDE = 1.0                   # mm: side of the test pads (chosen: a round number)
GAP = 0.25                   # mm: room between two pads that do not touch (chosen: a fine-pitch pad gap)


def square(x, y, side=SIDE):
    pts = [(x, y), (x + side, y), (x + side, y + side), (x, y + side)]
    return SimpleNamespace(core_kind="polygon", core=pts, radius=0.0, bbox=(x, y, x + side, y + side))


def track(a, b, width):
    return SimpleNamespace(core_kind="segment", core=(a, b), radius=width / 2,
                           bbox=(min(a[0], b[0]) - width / 2, min(a[1], b[1]) - width / 2,
                                 max(a[0], b[0]) + width / 2, max(a[1], b[1]) + width / 2))


def groups(items):
    return sorted(sorted(g) for g in replay._groups(items, None).values())


def test_pads_that_overlap_are_one_piece_whichever_side_meets():
    # the second pad overlaps the first by its far side: neither pad's first side is near the other
    assert groups([square(0, 0), square(SIDE / 2, SIDE / 2)]) == [[0, 1]]
    assert groups([square(SIDE / 2, SIDE / 2), square(0, 0)]) == [[0, 1]]


def test_a_pad_inside_another_is_one_piece_with_it():
    assert groups([square(0, 0, 3 * SIDE), square(SIDE, SIDE)]) == [[0, 1]]
    assert groups([square(SIDE, SIDE), square(0, 0, 3 * SIDE)]) == [[0, 1]]


def test_pads_apart_are_two_pieces():
    assert groups([square(0, 0), square(SIDE + GAP, 0)]) == [[0], [1]]


def test_a_track_joins_the_pads_it_ends_in_in_either_order():
    t = track((SIDE / 2, SIDE / 2), (SIDE + GAP + SIDE / 2, SIDE / 2), GAP)
    assert groups([square(0, 0), square(SIDE + GAP, 0), t]) == [[0, 1, 2]]
    assert groups([t, square(0, 0), square(SIDE + GAP, 0)]) == [[0, 1, 2]]


def way(items):
    """The middle line `_chain` gives from the first item's piece (a pad) to the last's, the rest being tracks."""
    ends = (0, len(items) - 1)
    adj = {i: [j for j in range(len(items)) if j != i and replay._touch(items[i], items[j])] for i in range(len(items))}
    return replay._chain(items, [i not in ends for i in range(len(items))], adj, {id(items[i]): i for i in ends}, {0})[1]


def off_copper(line, items):
    """mm by which a line leaves the copper of the items at most, looked at every STEP mm."""
    STEP = 0.01              # mm (chosen: a tenth of the tracks' width here)
    worst = 0.0
    for p, q in zip(line, line[1:]):
        n = max(1, math.ceil(math.dist(p, q) / STEP))
        for k in range(n + 1):
            at = tuple(a + (b - a) * k / n for a, b in zip(p, q))
            worst = max(worst, min(core_distance("point", at, it.core_kind, it.core) - it.radius for it in items))
    return worst


def test_a_way_stays_on_the_copper_over_a_jog_shorter_than_the_tracks_are_wide():
    # a wide track down to a jog, the jog, and a narrow track along to the second pad: the two long tracks' copper
    # touches, so the shortest chain leaves the jog out, and their middle lines do not meet
    wide, narrow, jog = 0.2, 0.15, 0.165
    top, low = (2.0, 2.0 + jog), (2.0, 2.0)
    items = [square(0, 3.5), track((0.5, 4.0), top, wide), track(top, low, wide), track(low, (6.0, 2.0), narrow),
             square(5.5, 1.5)]
    assert replay._touch(items[1], items[3])
    assert off_copper(way(items), items) <= replay.TOUCH
    assert off_copper(way(items[::-1]), items) <= replay.TOUCH


def test_a_way_stays_on_the_copper_where_a_track_only_touches_the_copper_it_ends_on():
    # the piece at one end is a track that stays (locked), the new one beside its end; the middle of the one to the
    # end of the other is no line on the two
    stays, beside = track((0.0, 0.0), (4.0, 0.0), 0.2), track((3.9, 0.15), (3.9, 3.0), 0.2)
    items = [stays, beside, square(3.4, 2.5)]
    assert replay._touch(stays, beside)
    assert off_copper(way(items), items) <= replay.TOUCH
    assert off_copper(way(items[::-1]), items) <= replay.TOUCH

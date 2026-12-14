"""Which pieces of one net's copper touch: the question every replayed connection starts from."""
from types import SimpleNamespace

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

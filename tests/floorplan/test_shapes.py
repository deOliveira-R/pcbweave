"""The cell-set-to-outline step (pcbweave.floorplan.shapes) on hand-drawn masks."""
import numpy as np

from pcbweave.floorplan import shapes


def m(rows):
    return np.array([[c == "#" for c in r] for r in rows])


def test_square_outline_is_four_corners_clockwise():
    poly = shapes.outline(m(["##", "##"]), (1.0, 2.0), 0.5)
    assert poly == [[1.0, 2.0], [2.0, 2.0], [2.0, 3.0], [1.0, 3.0]]


def test_l_shape_has_six_corners():
    poly = shapes.outline(m(["#.", "##"]), (0.0, 0.0), 1.0)
    assert len(poly) == 6
    area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2
    assert area == 3.0


def test_pinch_is_removed_and_outline_is_one_loop():
    mask = m(["##.", "#.#", ".##"])      # (0,1) and (1,2) touch only at a corner, as do (1,0) and (2,1)
    assert shapes.depinch(mask)
    a, b, c, d = mask[:-1, :-1], mask[:-1, 1:], mask[1:, :-1], mask[1:, 1:]
    assert not (a & d & ~b & ~c).any() and not (b & c & ~a & ~d).any()
    out = shapes.clean(mask, lambda lab: int(lab[0, 0]))
    assert len(shapes.outline(out, (0.0, 0.0), 1.0)) >= 4


def test_hole_is_opened_by_a_corridor():
    mask = m(["#####", "#####", "##.##", "#####", "#####"])
    assert shapes.euler(mask) == 0        # one piece, one hole
    keep = lambda lab: int(lab.max())
    out = shapes.clean(mask, keep)
    assert shapes.euler(out) == 1
    assert out.sum() == mask.sum() - 2    # the corridor took the two cells above the hole
    poly = shapes.outline(out, (0.0, 0.0), 1.0)
    area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2
    assert area == out.sum()


def test_clean_keeps_the_chosen_piece():
    mask = m(["##..#", "##..#"])
    out = shapes.clean(mask, lambda lab: int(lab[0, 4]))
    assert out.sum() == 2 and out[0, 4] and out[1, 4]

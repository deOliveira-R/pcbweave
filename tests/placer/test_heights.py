"""Height limits by area (`height_limits`): forbidden ground for the parts that are too tall for it, and for no other."""
import copy
import random

import numpy as np
import pytest

from pcbweave import compiled
from pcbweave.placement import fit
from pcbweave.placer import pipeline, search
from pcbweave.placer.__main__ import main
from pcbweave.placer.board import Board
from pcbweave.placer.ground import Low
from pcbweave.placer.legalize import nearest_legal
from pcbweave.placer.plot import placement_svg
from pcbweave.placer.problem import ProblemError, save, validate
from tests.placer.test_search import part, problem

SIZE = (12.0, 9.0)
LOW, HIGH = 2.0, 5.0            # mm: the limit over the left half; the one over a strip across all of the board
LEFT = {"face": "F", "limit": LOW, "rects": [[0.0, 0.0, 6.0, 9.0]]}


def board(height, areas=(LEFT,), side="F", other=None):
    """Two free parts on one net with a fixed one in the lower left: the wires pull them into the left half."""
    pads = [(-0.5, 0.0), (0.5, 0.0)]
    parts = {"J1": part(1.0, 1.0, 1.5, 1.5, pads, ["N", None], fixed=True)}
    for k, x in enumerate((3.0, 9.0)):
        parts["U%d" % k] = dict(part(2.0, 1.0, x, 4.0, pads, ["N", None], side=side), height=height)
        if other is not None:
            parts["U%d" % k]["height_other_face"] = other
    prob = problem(parts, "low", SIZE)
    prob["height_limits"] = copy.deepcopy(list(areas))
    return Board(validate(prob))


def left(b, ref):
    """How far a part's courtyard reaches to the left."""
    return b.box(b.idx[ref])[0]


@pytest.mark.parametrize("side, height, other, area, barred", [
    ("F", LOW, None, LEFT, False),                              # exactly as tall as the limit
    ("F", LOW + 0.1, None, LEFT, True),
    ("F", LOW + 0.1, None, dict(LEFT, face="B"), False),        # nothing of it stands out of B
    ("F", 0.5, LOW + 0.1, dict(LEFT, face="B"), True),          # its pins do
    ("F", 0.5, LOW + 0.1, LEFT, False),
    ("B", LOW + 0.1, None, dict(LEFT, face="B"), True),
    ("F", 0.1, None, dict(LEFT, limit=0.0), True)])
def test_an_area_is_forbidden_to_what_is_taller_on_its_face(side, height, other, area, barred):
    b = board(height, [area], side, other)
    i, right = b.idx["U0"], b.idx["U1"]
    assert (b.forbidden(i) > 0) == barred and b.forbidden(right) == 0
    assert b.forbidden(i, 7.0, 4.0, 0) == 0                     # its courtyard ends where the area does


@pytest.mark.parametrize("reach, barred", [(-0.05, False), (0.0, False), (0.02, True), (0.2, True)])
def test_a_courtyard_may_touch_an_area_and_not_reach_into_it_by_less_than_a_cell(reach, barred):
    b = board(LOW + 0.1, [dict(LEFT, rects=[[0.0, 0.0, 6.0 + reach, 9.0]])])
    assert (b.forbidden(b.idx["U0"], 7.0, 4.0, 0) > 0) == barred


def test_every_shape_is_measured_as_it_is():
    """Against points: a box is free of a shape where no point of a fine grid over the box lies in the shape."""
    rng, xs, ys = random.Random(3), np.arange(0.0, 9.0, 0.7), np.arange(0.0, 7.0, 0.7)
    fine = 0.02
    for k in range(24):
        ax, ay, bx, by, r = (rng.uniform(1, 9), rng.uniform(1, 7), rng.uniform(1, 9), rng.uniform(1, 7), rng.uniform(0.2, 1.5))
        if k % 3 == 1:
            bx = ax                             # (a line along an axis too)
        circle = k % 3 == 0
        low = Low({}, [dict(rects=[], circles=[[ax, ay, r]] if circle else [], capsules=[] if circle else [[ax, ay, bx, by, r]])])
        box = (-0.6, -0.4, 0.8, 0.5)
        found = low.free(box, xs, ys)
        px, py = np.meshgrid(np.arange(box[0], box[2] + fine / 2, fine), np.arange(box[1], box[3] + fine / 2, fine))
        for i, y in enumerate(ys):
            for j, x in enumerate(xs):
                ux, uy = (0.0, 0.0) if circle else (bx - ax, by - ay)
                t = np.clip(((px + x - ax) * ux + (py + y - ay) * uy) / ((ux * ux + uy * uy) or 1.0), 0.0, 1.0)
                deep = r - np.hypot(px + x - ax - t * ux, py + y - ay - t * uy).min()
                if abs(deep) > fine:            # (nearer than that the points cannot tell)
                    assert found[i, j] == (deep < 0), (k, x, y)
                assert found[i, j] == (low.cost((x + box[0], y + box[1], x + box[2], y + box[3])) == 0)


def test_where_areas_overlap_the_lowest_limit_rules():
    strip = {"face": "F", "limit": HIGH, "rects": [[0.0, 0.0, 12.0, 3.0]]}
    middling, tall = board((LOW + HIGH) / 2, [LEFT, strip]), board(HIGH + 1.0, [LEFT, strip])
    at = lambda b, x, y: b.forbidden(b.idx["U0"], x, y, 0) > 0
    assert [at(middling, 3.0, 6.0), at(middling, 3.0, 1.5), at(middling, 9.0, 1.5)] == [True, True, False]
    assert [at(tall, 3.0, 6.0), at(tall, 9.0, 1.5), at(tall, 9.0, 6.0)] == [True, True, False]


@pytest.mark.skipif(not compiled.there(), reason="the compiled core is not built (cargo build --release in core/)")
def test_the_search_and_the_legalisation_keep_tall_parts_out_and_let_low_ones_in():
    low, tall = board(LOW), board(LOW + 0.1)
    for b in (low, tall):
        search.run(b, seed=1, work=2e6)
        assert b.illegal_total() == 0
    assert min(left(low, "U0"), left(low, "U1")) < 6.0 <= min(left(tall, "U0"), left(tall, "U1"))
    moved = board(LOW + 0.1)
    x, y, rot = nearest_legal(moved, moved.idx["U0"])
    assert moved.forbidden(moved.idx["U0"], x, y, rot) == 0 and x >= 6.5


@pytest.mark.parametrize("engine", [0.0, pytest.param(0.1, marks=pytest.mark.skipif(not compiled.there(), reason="the compiled core is not built"))])
def test_a_tall_part_that_stands_under_a_lid_at_the_start_comes_out_or_is_named(engine):
    """An earlier placement refined after the housing changed, by the stages and by the search."""
    recipe = dict(start="placed", search=engine, temps=10, per_part=10)
    b = board(LOW + 0.1)
    assert left(b, "U0") < 6.0
    out = pipeline.run(b.prob, recipe, seed=1)
    b.load_placement(out["placement"])
    assert out["illegal"] == [] and b.illegal_total() == 0 and left(b, "U0") >= 6.0
    everywhere = board(LOW + 0.1, [dict(LEFT, rects=[[0.0, 0.0, 12.0, 9.0]])])
    assert sorted(pipeline.run(everywhere.prob, recipe, seed=1)["illegal"]) == ["U0", "U1"]


def test_the_picture_and_the_check_show_the_limits(tmp_path, capsys):
    round_it = [dict(LEFT, circles=[[9.0, 3.0, 1.0]], capsules=[[7.0, 7.0, 9.0, 8.0, 0.5]])]
    b = board(LOW + 0.1, round_it)
    assert placement_svg(b).count("#a33") == 3 and "#a33" not in placement_svg(b, side="B")
    save(b.prob, tmp_path / "low.json")
    main(["check", str(tmp_path / "low.json")])
    assert "too tall for some area: {'U0': [2.0], 'U1': [2.0]}" in capsys.readouterr().out


def test_the_fit_measure_counts_only_room_that_is_high_enough():
    room = lambda b: fit.measure(b.prob)["usable"]
    assert room(board(LOW)) == room(board(LOW, [])) > 1.8 * room(board(LOW + 0.1))
    assert fit.measure(board(LOW + 0.1, [dict(LEFT, rects=[[0.0, 0.0, 12.0, 9.0]])]).prob)["nowhere"] == ["U0", "U1"]


def test_a_free_part_without_a_height_is_an_error_once_there_is_a_limit():
    prob = board(LOW).prob
    del prob["parts"]["U1"]["height"]
    with pytest.raises(ProblemError, match="U1.*height"):
        validate(prob)
    del prob["height_limits"]
    assert "height_limits" not in validate(prob)                # (a problem without them is written as it was)


@pytest.mark.parametrize("area", [
    {"face": "F", "limit": 1.0}, dict(LEFT, face="X"), dict(LEFT, limit=-1.0), {"face": "F", "rects": [[0, 0, 1, 1]]},
    dict(LEFT, rects=[[6.0, 0.0, 0.0, 9.0]]), dict(LEFT, circles=[[1.0, 1.0, -2.0]]), dict(LEFT, capsules=[[0.0, 0.0, 1.0, 1.0]])])
def test_an_area_that_says_too_little_is_refused(area):
    with pytest.raises(ProblemError, match="height_limits"):
        board(LOW, [area])

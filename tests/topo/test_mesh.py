"""The triangulation: Delaunay before constraints, every forced side present, the plane exactly covered."""
import random

import pytest

from pcbweave.topo.mesh import Mesh, crosses, in_circle, orient, planarize

SEEDS = range(6)             # random point sets tried per property (chosen: enough to hit rows and equal circles)
POINTS = 60                  # points per random set
SPAN = 40                    # random coordinates lie in 0..SPAN: a small range forces points in a line and on a circle


def cloud(seed, n=POINTS):
    rng = random.Random(seed)
    return sorted({(rng.randrange(SPAN), rng.randrange(SPAN)) for _ in range(n)})


def area2(m, t):
    return orient(*(m.points[i] for i in t))


def check_cover(m):
    """Triangles are anticlockwise, their sides pair up, and together they cover the helper triangle exactly."""
    tris = m.triangles()
    assert all(area2(m, t) > 0 for t in tris)
    assert sum(area2(m, t) for t in tris) == area2(m, (m.n, m.n + 1, m.n + 2))
    for (u, v), t in m.side.items():
        assert u in t and v in t
        if not (m.is_helper(u) and m.is_helper(v)):
            assert (v, u) in m.side


@pytest.mark.parametrize("seed", SEEDS)
def test_delaunay_has_no_point_inside_a_circumcircle(seed):
    m = Mesh(cloud(seed))
    check_cover(m)
    for t in m.triangles():
        if any(m.is_helper(i) for i in t):
            continue
        a, b, c = (m.points[i] for i in t)
        assert all(in_circle(a, b, c, m.points[i]) <= 0 for i in range(m.n))


def test_points_in_a_row_and_on_a_grid():
    m = Mesh([(x, y) for x in range(6) for y in range(4)])
    check_cover(m)
    assert all(m.has_side(i, i + 1) for i in range(0, 3))          # neighbours in a column are joined


def test_equal_points_are_refused():
    with pytest.raises(ValueError):
        Mesh([(0, 0), (1, 0), (0, 0)])


@pytest.mark.parametrize("seed", SEEDS)
def test_forced_sides_are_sides(seed):
    pts = cloud(seed)
    rng = random.Random(seed)
    raw = [(rng.randrange(len(pts)), rng.randrange(len(pts))) for _ in range(25)]
    points, segments = planarize(pts, raw)
    m = Mesh(points)
    for u, v in segments:
        m.constrain(u, v)
    check_cover(m)
    assert all(m.has_side(u, v) for u, v in segments)
    assert m.constrained == set(segments)


@pytest.mark.parametrize("seed", SEEDS)
def test_planarize_leaves_no_crossing_and_no_point_inside_a_segment(seed):
    pts = cloud(seed)
    rng = random.Random(100 + seed)
    raw = [(rng.randrange(len(pts)), rng.randrange(len(pts))) for _ in range(30)]
    points, segments = planarize(pts, raw)
    assert len(set(points)) == len(points)
    for k, (a, b) in enumerate(segments):
        for c, d in segments[:k]:
            assert not crosses(points[a], points[b], points[c], points[d])
        for i, p in enumerate(points):
            if i not in (a, b) and orient(points[a], points[b], p) == 0:
                lo, hi = sorted((points[a], points[b]))
                assert not lo < p < hi


def test_planarize_cuts_a_cross_and_a_tee():
    points, segments = planarize([(0, 0), (10, 10), (0, 10), (10, 0), (5, 0), (5, 5)], [(0, 1), (2, 3), (4, 5)])
    assert (5, 5) in points
    mid = points.index((5, 5))
    assert sum(1 for s in segments if mid in s) == 5              # four arms of the cross and the tee's stem


def test_a_forced_side_across_another_is_refused():
    m = Mesh([(0, 0), (10, 10), (0, 10), (10, 0)])
    m.constrain(0, 1)
    with pytest.raises(ValueError):
        m.constrain(2, 3)

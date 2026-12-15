"""The order in which the places for a via are tried (`via._by_detour`)."""
import random
from types import SimpleNamespace

import numpy as np

from pcbweave.geometry.primitives import points_core
from pcbweave.topo import via

ITEMS = {
    "point": SimpleNamespace(core_kind="point", core=(3.1, 4.2), radius=0.4),
    "segment": SimpleNamespace(core_kind="segment", core=((1.0, 1.0), (4.3, 2.7)), radius=0.125),
    "upright segment": SimpleNamespace(core_kind="segment", core=((6.0, 1.0), (6.0, 5.0)), radius=0.1),
    "segment of no length": SimpleNamespace(core_kind="segment", core=((2.0, 7.0), (2.0, 7.0)), radius=0.1),
    "polygon": SimpleNamespace(core_kind="polygon", core=[(5.0, 5.0), (8.0, 5.0), (8.0, 7.5), (5.5, 8.0)], radius=0.0),
}
GRID = [(i * 0.25, j * 0.25) for j in range(41) for i in range(41)]


def test_places_come_in_the_order_of_their_exact_detours():
    """Equal detours too (the grid and these items make many): by the coordinates, as a sort of all would."""
    rng = random.Random(1)
    for _ in range(20):
        some = rng.sample(list(ITEMS.values()), 4)
        source, targets = some[:1], some[1:]
        whole = [p for _, p in sorted((via._gap(p, source) + via._gap(p, targets), p) for p in GRID)]
        assert list(via._by_detour(GRID, source, targets)) == whole


def test_the_detours_in_arrays_are_the_exact_ones_to_within_rough():
    """Inside a shape, on its sides and corners, and far from it."""
    far = [(x + 400.0, y - 300.0) for x, y in GRID]
    on = [(5.0 + 3.0 * k / 7.0, 5.0) for k in range(8)] + [(5.5 + 2.5 * k / 7.0, 8.0 - 0.5 * k / 7.0) for k in range(8)]
    points = GRID + far + on
    px, py = np.array([p[0] for p in points]), np.array([p[1] for p in points])
    for name, it in ITEMS.items():
        rough = np.maximum(0.0, points_core(px, py, it.core_kind, it.core) - it.radius)
        # (two gaps make a detour: each may be off by half of ROUGH at most)
        assert all(abs(a - via._gap(p, [it])) <= via.ROUGH / 2.0 for a, p in zip(rough, points)), name


def test_a_caller_that_stops_early_pays_for_the_places_it_saw(monkeypatch):
    asked, exact = [0], via._gap

    def counted(at, items):
        asked[0] += 1
        return exact(at, items)
    monkeypatch.setattr(via, "_gap", counted)
    places = via._by_detour(GRID, [ITEMS["point"]], [ITEMS["segment"]])
    for _ in range(10):
        next(places)
    assert asked[0] < len(GRID) / 4             # (the sort of all of them asked 2 * len(GRID) times)

"""The order in which the places for a via are tried (`via._by_detour`)."""
import math
import random
from types import SimpleNamespace

import numpy as np
import pytest

from pcbweave.geometry.primitives import points_core
from pcbweave.topo import core, via
from tests.geometry.conftest import track
from tests.geometry.conftest import via as drilled
from tests.topo.test_complete import board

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


def test_the_order_is_the_same_when_only_a_few_places_are_sorted_at_a_time(monkeypatch):
    values = np.array([random.Random(2).choice(range(50)) / 7.0 for _ in range(1000)])        # (many equal ones)
    assert [values[i] for i in via._ascending(values, 7)] == sorted(values.tolist())
    assert sorted(via._ascending(values, 7)) == list(range(1000))
    few = via._ascending
    monkeypatch.setattr(via, "_ascending", lambda values: few(values, 7))
    test_places_come_in_the_order_of_their_exact_detours()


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


def test_a_place_ruled_out_in_arrays_is_one_the_kernel_refuses():
    """Never a place the kernel allows, on a board with pads, tracks and vias of its own net and another's."""
    b = board([track("A", "F.Cu", (4, 5), (16, 9)), track("B", "F.Cu", (4, 15), (16, 12))], {},
              A1=(4, 5, "A"), A2=(16, 9, "A"), B1=(4, 15, "B"), B2=(16, 12, "B"), A3=(10, 14, "A"))
    b["vias"] = [drilled("A", (10, 4)), drilled("B", (6, 10))]
    ground = via.Ground(b)
    kernel = ground.kernel
    via_type = kernel.rules.classes[kernel.rules.net_class("B")]["via_type"]
    grid = ground.grid
    shut = {p for p, no in zip(grid, ground.shut(via_type, "B")) if no}
    said = {p: kernel.via(p, via_type, "B") for p in grid}
    near = {p for p, v in said.items() if any(x.rule == "clearance" and x.margin < -2.0 * via.SURELY for x in v.violations)}
    assert near and near <= shut <= {p for p, v in said.items() if not v.legal}


@pytest.mark.parametrize("compiled", [True, False])
def test_the_places_are_the_ones_the_plain_rule_picks(compiled, monkeypatch):
    """What is worked out once for many connections (`via.Ground`) changes no answer: the points of the grid by their
    exact detour, each taken when the kernel allows it and it stands clear of those taken before."""
    b = board([track("A", "F.Cu", (4, 5), (16, 9)), track("B", "F.Cu", (4, 15), (16, 12))], {},
              A1=(4, 5, "A"), A2=(16, 9, "A"), B1=(4, 15, "B"), B2=(16, 12, "B"), A3=(10, 14, "A"))
    if not compiled:
        monkeypatch.setenv(core.SWITCH, core.OFF)
    elif not core.there():
        pytest.skip("the compiled core is not built")
    ground = via.Ground(b)
    kernel, R = ground.kernel, ground.kernel.rules
    pads = {net: [it for it in kernel.board.copper if it.net == net and it.kind == "pad"] for net in "AB"}
    for net, source, targets in (("A", pads["A"][:1], pads["A"][1:]), ("A", pads["A"][1:2], pads["A"][:1]), ("B", pads["B"][:1], pads["B"][1:])):
        via_type, got = ground.sites(net, source, targets)
        apart = 2.0 * kernel.board.via_geometry(via_type)[0] + R.clearance(net)
        want = []
        for _, p in sorted((via._gap(p, source) + via._gap(p, targets), p) for p in ground.grid):
            if len(want) < via.SITE_COUNT and all(math.dist(p, q) >= apart for q in want) and kernel.via_legal(p, via_type, net):
                want.append(p)
        assert got == want and len(got) > 10


def test_a_via_s_obstacle_is_the_one_the_whole_board_gives():
    """`via.obstacles` asks a board without its parts (nothing of them is in a via's obstacle, and they are most of the
    work): the obstacle is the one the whole board's kernel makes."""
    from pcbweave.geometry import Kernel
    from pcbweave.topo import board as topo_board
    b = board([track("A", "F.Cu", (4, 5), (16, 9))], {}, A1=(4, 5, "A"), A2=(16, 9, "A"), B1=(4, 15, "B"), B2=(16, 12, "B"))
    names = [l["name"] for l in b["layers"] if l["role"] == "signal"]
    new = drilled("A", (0.0, 0.0))
    whole = Kernel(dict(b, tracks=[], vias=[new]), copper="all")
    got = via.obstacles(b, [new], names)[0]
    assert set(got) == set(names) and b["parts"]
    for name in names:
        want = next(ob for ob in topo_board.obstacles(whole, name) if ob.key[0] == "via")
        assert (got[name].polygon, got[name].net, got[name].core, got[name].grow, got[name].kind) == (want.polygon, want.net, want.core, want.grow, want.kind)
        assert got[name].clearance == want.clearance + topo_board.SURPLUS

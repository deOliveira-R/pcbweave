"""RUDY demand worked by hand, prices.json, candidate via sites, and the speed of the queries."""
import random

import numpy as np
import pytest

from pcbweave import schemas, snapshot as S
from pcbweave.geometry import Kernel, raster, rudy, sites
from pcbweave.geometry.primitives import core_distance, point_polygon
from pcbweave.geometry.raster import Grid

from .conftest import TECH, box, keepout, make_board, make_pad, make_part, track

SEED = 11
QUERIES = 2000            # via and track queries each in the speed test
QUERY_SHARE = 0.02        # of the board's copper items: what a query may look at on average. Measured 0.0077 on
                          # board1 (15 of 1995 items a query, 2026-12-14); without the spatial index it is 1 per layer
STEP = 0.05               # mm: the site grid of these tests
REACH = 0.5               # mm: how far from a pad's copper its sites may lie in these tests


def two_pad_board(a=(1.0, 1.0), b=(3.0, 2.0), net="N"):
    pa = make_pad("1", net, "rect", (0.2, 0.2))
    pb = make_pad("1", net, "rect", (0.2, 0.2))
    return make_board({"P1": make_part("F", a[0], a[1], 0.0, [pa]), "P2": make_part("F", b[0], b[1], 0.0, [pb])},
                      size=(5.0, 5.0))


def test_rudy_by_hand():
    g = Grid((0.0, 0.0), 0.5, (10, 10))
    d = rudy.rudy(two_pad_board(), g)
    # box 2 x 1 mm: (2 + 1) / (2 * 1) = 1.5 mm of wire per mm2; a whole 0.5 mm cell holds 0.375 mm: 0.75 tracks
    assert d[3, 3] == pytest.approx(0.75)
    assert d[0, 0] == 0.0 and d[5, 5] == 0.0
    assert d.sum() == pytest.approx((2.0 + 1.0) / 0.5)      # the whole half perimeter, in cells crossed


def test_rudy_skips_plane_nets_and_lone_pads_and_widens_flat_boxes():
    g = Grid((0.0, 0.0), 0.5, (10, 10))
    assert rudy.rudy(two_pad_board(net="GND"), g).sum() == 0.0          # GND is the test board's plane net
    flat = rudy.rudy(two_pad_board(b=(3.0, 1.0)), g)                     # pads in line: a box 0 mm high
    assert np.isfinite(flat).all() and flat.sum() == pytest.approx((2.0 + 0.5) / 0.5)


def test_rudy_of_a_candidate_placement():
    snap = two_pad_board()
    g = Grid((0.0, 0.0), 0.5, (10, 10))
    moved = rudy.rudy(snap, g, placement={"P2": [4.0, 4.0, 0.0]})
    assert moved.sum() == pytest.approx((3.0 + 3.0) / 0.5)
    assert snap["parts"]["P2"]["x"] == 3.0                     # the snapshot itself is untouched


def test_prices_document_validates(board1):
    k = Kernel(board1, copper="locked")
    g = Grid.over_board(k)
    cap = raster.capacity(k, g, layers=["F.Cu", "In2.Cu", "B.Cu"])
    d = rudy.rudy(board1, g)
    doc = rudy.prices_document(g, d, cap)
    schemas.validate("prices", doc)
    for name, layer in doc["layers"].items():
        dem, c, price = (np.array(layer[x]) for x in ("demand", "capacity", "price"))
        assert (price[dem <= c] == 0).all() and (price[dem > c + 1e-6] > 0).all()
    total = sum(np.array(layer["demand"]) for layer in doc["layers"].values())
    assert total == pytest.approx(d, abs=1e-5)                 # the demand is shared out, not created


def test_sites_around_a_pad_are_legal_on_grid_and_complete():
    pad = make_pad("1", "A", "rect", (1.0, 0.5))
    other = make_pad("2", "B", "rect", (1.0, 0.5), at=(0.0, 1.2))
    zone = keepout(box(10.4, 8.0, 12.0, 10.0), ["vias"])
    k = Kernel(make_board({"P1": make_part("F", 10.0, 10.0, 0.0, [pad, other])}, keepouts=[zone]), TECH,
               rule_set="plan")
    found = sites.around_pad(k, "P1", 0, "through_050", STEP, REACH)
    assert found and all(k.via(s.at, "through_050", "A").legal for s in found)
    assert all(abs(c / STEP - round(c / STEP)) < 1e-6 for s in found for c in s.at)
    assert [s.distance for s in found] == sorted(s.distance for s in found)
    assert all(s.distance <= REACH + 1e-9 for s in found)
    # every legal grid point within reach is found
    item = k.board.pad_items[("P1", 0)]
    want = set()
    for i in range(int(8.0 / STEP), int(12.0 / STEP) + 1):
        for j in range(int(8.0 / STEP), int(12.0 / STEP) + 1):
            p = (S.r6(i * STEP), S.r6(j * STEP))
            if core_distance("point", p, item.core_kind, item.core) <= item.radius + 0.25 + REACH and \
                    k.via(p, "through_050", "A").legal:
                want.add(p)
    assert {s.at for s in found} == want
    assert all(point_polygon(s.at[0], s.at[1], zone["polygon"]) >= 0.25 for s in found)   # none in the keep-out
    assert any(s.at[0] > 10.4 for s in found)                  # the right side is still open below the keep-out


def test_sites_in_a_region():
    k = Kernel(make_board(size=(10.0, 10.0)), TECH)
    found = sites.in_region(k, [2.0, 2.0, 3.0, 3.0], "through_060", "A", 0.5)
    assert [s.at for s in found] == [(x, y) for y in (2.0, 2.5, 3.0) for x in (2.0, 2.5, 3.0)]
    near_edge = sites.in_region(k, [0.0, 0.0, 1.0, 1.0], "through_060", "A", 0.5)
    assert [s.at for s in near_edge] == [(1.0, 1.0)]          # 0.6 from the edge needs at least 0.3 + 0.3


def test_a_query_looks_at_a_small_share_of_the_board(board1):
    """The kernel's speed, measured as work (items its indexes hand out) and not by a clock, which a busy machine
    slows."""
    k = Kernel(board1)
    rng = random.Random(SEED)
    xs = [p[0] for p in board1["outline"]]
    ys = [p[1] for p in board1["outline"]]
    nets = sorted(board1["nets"])
    pts = [(rng.uniform(min(xs), max(xs)), rng.uniform(min(ys), max(ys)), rng.choice(nets)) for _ in range(QUERIES)]
    before = k.looked()
    for x, y, n in pts:
        k.via((x, y), "through_050", n)
        k.track((x, y), (x + 0.5, y + 0.3), 0.2, "B.Cu", n)
    share = (k.looked() - before) / (2 * QUERIES) / len(k.board.copper)
    print("\n%d via and %d track queries on board1 look at %.4f of its copper items each" % (QUERIES, QUERIES, share))
    assert share < QUERY_SHARE


@pytest.mark.parametrize("dx", [0.3, 1.7, 13.1])
def test_sites_around_a_pad_do_not_depend_on_where_the_part_lies(dx):
    """Moving the part, its neighbours and a track together by a multiple of the site step gives the same sites, in
    the same order, with the same margins and distances."""
    step = 2 * STEP                     # coarser than STEP: the shifts below are multiples of it

    def sites_at(shift):
        pads = [make_pad("1", "A", "rect", (1.0, 0.6)), make_pad("2", "B", "rect", (1.0, 0.6), at=(0.0, 1.0)),
                make_pad("3", "C", "roundrect", (0.8, 0.5), at=(1.2, 0.0), r=0.1)]
        snap = make_board({"U1": make_part("F", 8.0 + shift, 8.0, 0.0, pads)},
                          tracks=[track("D", "F.Cu", (5.0 + shift, 6.5), (11.0 + shift, 6.5))])
        out = sites.around_pad(Kernel(snap, TECH), "U1", 0, "through_050", step, 2 * REACH)
        return [(S.r6(s.at[0] - shift), s.at[1], s.margin, s.distance) for s in out]
    here = sites_at(0.0)
    assert here and sites_at(dx) == here

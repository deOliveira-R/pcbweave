"""Grids: the free raster equals the kernel cell by cell, regions are labelled right, walls cut nets off, and
capacity follows the technology."""
import collections
import random

import numpy as np
import pytest

from pcbweave.geometry import GEOM_EPS, Kernel
from pcbweave.geometry import raster
from pcbweave.geometry.raster import Grid, Walls, capacity, free_mask, label_regions

from .conftest import FIXTURES, BOARD1_PAD_CLEARANCE, TECH, box, keepout, make_board, make_pad, make_part, read, track, via

SEED = 7
STEP = 0.1              # mm: raster step of these tests (a coarser one than WALL_STEP keeps them quick)
SAMPLED_CELLS = 3000    # cells of board1 compared one by one with the kernel
CL = TECH["rules"]["min_clearance"]
THIN = 1e-6             # mm: thickness of a keep-out "line" wall
ROOM = 4 * raster.WALL_STEP   # mm: extra width that gives a slot slack beyond a cell's half diagonal
NARROW = 2 * raster.WALL_STEP  # mm: how much too narrow a slot must be for `connected` to see it closed
FIELD_NETS = 3          # nets per layer whose Walls field is compared with the kernel on board1
WALL_W = 0.2            # mm: the track width of the slot tests
PITCH = 0.5             # mm: pad pitch of the fine-pitch row


def test_grid_follows_prices_convention():
    g = Grid((2.0, 1.0), 0.5, (10, 10))
    assert g.cell_of(3.3, 2.1) == (2, 2)                   # CONTRACTS section 7's worked example
    assert g.centre(2, 2) == (3.25, 2.25)
    b = Grid.over((0.2, 0.3, 20.0, 10.1), 0.5)
    assert b.origin == (0.0, 0.0) and b.shape == (21, 40)


def _small_board():
    pads = [make_pad("1", "A", "rect", (1.0, 0.6), at=(-1.0, 0.0)), make_pad("2", "B", "roundrect", (1.0, 0.6),
                                                                              at=(1.0, 0.0), rotation=30, r=0.15)]
    return make_board({"P1": make_part("F", 5.0, 5.0, 0.0, pads)},
                      tracks=[track("C", "F.Cu", (1.0, 8.0), (9.0, 8.0))], vias=[via("C", (7.0, 2.0))],
                      keepouts=[keepout(box(2, 2, 3, 3), ["tracks"])], cutouts=[box(7.5, 5.0, 8.5, 6.0)],
                      size=(10.0, 10.0))


@pytest.mark.parametrize("net", [None, "A", "C"])
def test_free_raster_equals_kernel_dot_queries(net):
    k = Kernel(_small_board(), TECH)
    g = Grid.over_board(k, STEP)
    free = free_mask(k, "F.Cu", g, net)
    mismatches = 0
    for i in range(g.shape[0]):
        for j in range(g.shape[1]):
            p = g.centre(i, j)
            v = k.track(p, p, k.rules.track_width(net), "F.Cu", net)
            if v.legal != bool(free[i, j]) and abs(v.margin) > GEOM_EPS:
                mismatches += 1
    assert mismatches == 0
    assert 0 < free.sum() < free.size


def test_free_raster_on_board1_sampled(board1):
    k = Kernel(board1, pad_clearance=BOARD1_PAD_CLEARANCE)
    g = Grid.over_board(k, raster.WALL_STEP)
    rng = random.Random(SEED)
    nets = sorted(board1["nets"])
    for layer in ("F.Cu", "In2.Cu", "B.Cu"):
        net = rng.choice(nets)
        free = free_mask(k, layer, g, net)
        bad = 0
        for _ in range(SAMPLED_CELLS // 3):
            i, j = rng.randrange(g.shape[0]), rng.randrange(g.shape[1])
            p = g.centre(i, j)
            v = k.track(p, p, k.rules.track_width(net), layer, net)
            bad += v.legal != bool(free[i, j]) and abs(v.margin) > GEOM_EPS
        assert bad == 0, (layer, net, bad)


def _bfs_labels(free):
    """Reference labelling: plain breadth-first search, side neighbours only."""
    seen = np.zeros(free.shape, dtype=bool)
    groups = []
    for start in zip(*np.nonzero(free)):
        if seen[start]:
            continue
        q, comp = collections.deque([start]), set()
        seen[start] = True
        while q:
            i, j = q.popleft()
            comp.add((i, j))
            for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                a, b = i + di, j + dj
                if 0 <= a < free.shape[0] and 0 <= b < free.shape[1] and free[a, b] and not seen[a, b]:
                    seen[a, b] = True
                    q.append((a, b))
        groups.append(frozenset(comp))
    return set(groups)


@pytest.mark.parametrize("fill", [0.45, 0.6, 0.75])
def test_region_labels_match_breadth_first_search(fill):
    rng = np.random.default_rng(SEED)
    free = rng.random((60, 80)) < fill
    labels = label_regions(free)
    groups = collections.defaultdict(set)
    for i, j in zip(*np.nonzero(labels)):
        groups[labels[i, j]].add((i, j))
    assert set(frozenset(g) for g in groups.values()) == _bfs_labels(free)
    assert ((labels > 0) == free).all()


def test_locked_wall_cuts_the_signal_off():
    snap = read(FIXTURES / "synthetic/locked_wall.json")
    k = Kernel(snap, copper="locked")
    sig_in, sig_out = ("R1", 1), ("R2", 0)              # SIG: inside the ring, and the far resistor
    assert not Walls(k, "SIG", "B.Cu").connected(sig_in, sig_out)
    assert Walls(k, "VCC", "B.Cu").connected(("R1", 0), ("R3", 0))
    # without the ring, SIG gets through
    open_board = dict(snap, tracks=[])
    assert Walls(Kernel(open_board), "SIG", "B.Cu").connected(sig_in, sig_out)
    # the pads are on B: on F the net has no end at all
    assert not Walls(k, "SIG", "F.Cu").connected(sig_in, sig_out)


def test_walls_between_points_and_keepouts():
    wall = keepout(box(4.9, 0.0, 5.1, 10.0), ["tracks"], layers=["F.Cu"])
    k = Kernel(make_board(keepouts=[wall], size=(10.0, 10.0)), TECH)
    assert not Walls(k, "A", "F.Cu").connected((2.0, 5.0), (8.0, 5.0))
    assert Walls(k, "A", "B.Cu").connected((2.0, 5.0), (8.0, 5.0))
    # a wall of zero thickness (an edge-to-edge line of keep-out) still cuts: the cell is finer than the track
    line = keepout([[5.0, 0.0], [5.0, 10.0], [5.0 + THIN, 10.0], [5.0 + THIN, 0.0]], ["tracks"], layers=["F.Cu"])
    assert not Walls(Kernel(make_board(keepouts=[line], size=(10.0, 10.0)), TECH), "A", "F.Cu").connected(
        (2.0, 5.0), (8.0, 5.0))


def test_walls_refuse_a_cell_too_coarse_for_the_track():
    k = Kernel(make_board(size=(10.0, 10.0)), TECH)
    w = TECH["rules"]["min_track_width"]
    with pytest.raises(ValueError):
        Walls(k, "A", "F.Cu", step=w)


def _slot(gap):
    """Two other-net tracks across a 10 x 10 board leaving a slot of `gap` mm of copper-free room at x = 5."""
    half = WALL_W / 2                      # the wall tracks are WALL_W wide: their copper ends half a width past their end
    walls = [track("B", "F.Cu", (0.5, 5.0), (5.0 - gap / 2 - half, 5.0), width=WALL_W),
             track("B", "F.Cu", (5.0 + gap / 2 + half, 5.0), (9.5, 5.0), width=WALL_W)]
    return Kernel(make_board(tracks=walls, size=(10.0, 10.0)), TECH)


def test_walls_pass_a_slot_at_exactly_the_clearance_and_bound_the_answer():
    """A slot as wide as a track plus its clearance on both sides is passable at zero slack: `connected` says so
    whatever the grid, `surely_connected` only once there is slack beyond the cell. A slot narrower by more than a
    cell is cut (narrower by less, `connected` may still say yes: that is the band `surely_connected` reports)."""
    w = WALL_W
    need = w + 2 * CL                     # clearance from each wall track
    a, b = (5.0, 2.0), (5.0, 8.0)
    exact = Walls(_slot(need), "A", "F.Cu", width=w)
    assert exact.connected(a, b) and not exact.surely_connected(a, b)
    assert not Walls(_slot(need - NARROW), "A", "F.Cu", width=w).connected(a, b)
    roomy = Walls(_slot(need + ROOM), "A", "F.Cu", width=w)
    assert roomy.connected(a, b) and roomy.surely_connected(a, b)


def test_walls_default_to_the_thinnest_track():
    """By default Walls asks about the technology's thinnest track (a router necks a wide net down to leave a
    fine-pitch pad); the middle pad of a 0.5 mm pitch row is reached."""
    pads = [make_pad(str(n + 1), net, "rect", (1.45, 0.3), at=(0.0, PITCH * (n - 1)))
            for n, net in enumerate(("C", "A", "D"))]
    k = Kernel(make_board({"U1": make_part("F", 5.0, 3.0, 0.0, pads)}, size=(10.0, 10.0)), TECH)
    w = Walls(k, "A", "F.Cu")
    assert w.width == TECH["rules"]["min_track_width"]
    assert w.regions_at(("U1", 1)) and w.surely_connected(("U1", 1), (5.0, 8.0))


def test_walls_field_is_the_kernel_margin_below_its_slack(board1):
    """Both of Walls' answers rest on its field: wherever the kernel's track-dot margin is below `slack`, the field
    holds exactly that margin (-inf outside the board), and nowhere else is it below `slack`."""
    k = Kernel(board1, pad_clearance=BOARD1_PAD_CLEARANCE)
    g = Grid.over_board(k, raster.WALL_STEP)
    rng = random.Random(SEED)
    bad = checked = 0
    for layer in ("F.Cu", "In2.Cu", "B.Cu"):
        for net in rng.sample(sorted(board1["nets"]), FIELD_NETS):
            w = Walls(k, net, layer, grid=g)
            for _ in range(SAMPLED_CELLS // (3 * FIELD_NETS)):
                i, j = rng.randrange(g.shape[0]), rng.randrange(g.shape[1])
                p = g.centre(i, j)
                m, f = k.track(p, p, w.width, layer, net).margin, w.field[i, j]
                if m < w.slack:
                    checked += 1
                    bad += not (abs(f - m) <= GEOM_EPS or (f == -np.inf and m < 0))
                else:
                    bad += f < w.slack - GEOM_EPS
    assert checked and bad == 0, (checked, bad)

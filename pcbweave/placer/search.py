"""A placement found by the compiled core (`core/src/place/`): parts come off the board and go back where they cost
least, by chance while it is warm, and the placement is legal at every moment.

    found = search.run(board, seed, work)       # the board then holds the placement

The core knows no rule by its name: what each part keeps to itself, where it may stand, and what a net, a spring, a group, a
distance or a crossing costs is asked of the `Board` here, so that both mean the same by legal and by dear. One thing
differs: an airwire is as long there as it is straight, in `Board` as it runs at 45 degrees (`geometry.octile`); the
router draws at any angle."""
from __future__ import annotations

import math

import numpy as np

from .. import compiled
from .geometry import ROTS
from .terms import CROSSING_CHARGE

WORD = 64                       # places a number of the map holds (as `core/src/place/places.rs`)
# How much work one run is, for each pad on a net that a free part has: the middle of what runs of a second a free part took on
# 28 boards (half of them 1.0e7 to 2.2e7). 3.2 times as much is worth 2 points, the best of so many runs more than that:
# docs/PLACER_NOTES.md.
WORK_PER_PAD = 1.6e7


def places(b, i, rot):
    """Where free part i may stand in this rotation as far as nothing that moves is in its way: whole steps of the grid
    at which the ground under it costs nothing (`Board.ground_cost`), as the core reads them. None: nowhere."""
    ground, box, g = b.ground[i], b.geom[i][rot][0], b.grid
    # (the steps at which its courtyard lies on the map)
    x = np.arange(math.ceil((ground.x0 - box[0]) / g), math.floor((ground.x0 + ground.nx * g - box[2]) / g) + 1)
    y = np.arange(math.ceil((ground.y0 - box[1]) / g), math.floor((ground.y0 + ground.ny * g - box[3]) / g) + 1)
    if not len(x) or not len(y):
        return None
    ok = np.logical_and.reduce([on.free(k, x * g, y * g) for on, k in b.stands_on(i, rot)])
    rows, columns = np.flatnonzero(ok.any(1)), np.flatnonzero(ok.any(0))
    if not len(rows):
        return None
    ok = ok[rows[0]:rows[-1] + 1, columns[0]:columns[-1] + 1]
    ny, nx = ok.shape
    bits = np.zeros((ny, -(-nx // WORD) * WORD), np.uint8)
    bits[:, :nx] = ok
    return dict(x=int(x[columns[0]]), y=int(y[rows[0]]), nx=nx, ny=ny, free=np.packbits(bits, axis=1, bitorder="little").view("<u8").ravel().tolist())


def problem(b):
    """The board as the core is told it (`core/src/place/problem.rs`)."""
    if b.res.active or b.prices.weight or b.wire_prices.weight:
        raise ValueError("search: reserved sites and congestion prices are not known to the core yet")
    nets = [[-1] * len(p["pad_nets"]) for p in b.P]
    for n, (_, _, pins) in enumerate(b.nets):
        for i, q in pins:
            nets[i][q] = n

    def turn(i, rot):
        box, pads = b.geom[i][rot]
        if b.fixed[i]:              # (it is forbidden ground for the others)
            return dict(keeps=[[], []], courtyard=box, pads=pads)
        h = b.gap / 2
        own = (box[0] - h, box[1] - h, box[2] + h, box[3] + h)
        return dict(keeps=[[own] if face in b.sides[i] else [] for face in "FB"], courtyard=box, pads=pads, places=places(b, i, rot))
    parts = []
    for i, fixed in enumerate(b.fixed):
        turns = [turn(i, b.rot[i]), None, None, None] if fixed else [turn(i, rot) if rot in b.geom[i] else None for rot in ROTS]
        parts.append(dict(fixed=fixed, at=(b.x[i], b.y[i]), turn=0 if fixed else ROTS.index(b.rot[i]), turns=turns, nets=nets[i]))
    xs, ys = zip(*b.prob["outline"])
    return dict(grid=b.grid, parts=parts, nets=[w for _, w, _ in b.nets], crossing=b.cross.weight * CROSSING_CHARGE, springs=b.springs,
                groups=[dict(parts=members, pads=pads) for _, members, pads in b.bands.groups], group_weight=b.bands.weight,
                apart=[(i, j, far) for (i, j), far in b.sep.pairs.items()], apart_weight=b.sep.weight,
                middle=((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2))


def one_run(b):
    """The work of one run on this board, so that it takes about as long a part on any of them."""
    return WORK_PER_PAD * sum(not b.fixed[i] for _, _, pins in b.nets for i, _ in pins)


def run(b, seed, work, placed=False, hot=None, cold=None):
    """Search from nothing, or (placed) from where the parts stand, for so much `work` (lengths compared: the same on every
    machine), and put the parts where the search left them. hot, cold: the first and the last temperature (mm) in place of
    the core's laws; hot 0: only what costs less stands. Returns the core's answer (`core/src/place/run.rs`); `off`: the
    parts it found no legal place for, which are left where they were."""
    if not compiled.there():
        raise compiled.CoreError("search: only the compiled core searches for a placement, and it is not installed or is switched off")
    found = compiled.ask("place_run", dict(problem=problem(b), ask=dict(from_nothing=not placed, seed=seed, work=int(work), hot=hot, cold=cold)))
    for i in set(b.movable) - set(found["off"]):
        b.x[i], b.y[i], turn = found["places"][i]
        b.rot[i] = ROTS[turn]
    b.refresh()
    return found

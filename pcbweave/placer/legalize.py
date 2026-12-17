"""Legalisation: parts still overlapping or on forbidden ground go to the nearest legal spot."""
from __future__ import annotations

from functools import lru_cache
import math

import numpy as np

# a part covering less than this (mm^2) of others, forbidden ground and reserved sites is legal: float noise only
LEGAL_TOL = 1e-9


# grid steps: the spots this near the centre are one table, kept; those beyond come in rings each twice as wide, listed when a
# search gets there (chosen: most searches end near, and a table of 64 steps holds 13 000 spots, listed in a few ms)
NEAR = 64


def _ring(inner, outer, window):
    """Grid offsets (dx, dy) in steps more than `inner` (-1: the centre too) and at most `outer` steps from the centre, inside the
    window (least dx, most dx, least dy, most dy), nearest first, equal ones by dx and dy, as (squared distance, dx, dy)."""
    x0, x1, y0, y1 = window
    dx, dy = np.arange(max(x0, -outer), min(x1, outer) + 1), np.arange(max(y0, -outer), min(y1, outer) + 1)
    d = (dx * dx)[:, None] + (dy * dy)[None, :]
    i, j = np.nonzero((d <= outer * outer) & (d > (inner * inner if inner >= 0 else -1)))
    order = np.argsort(d[i, j], kind="stable")              # (they come by dx, then dy)
    i, j = i[order], j[order]
    return list(zip(d[i, j].tolist(), dx[i].tolist(), dy[j].tolist()))


@lru_cache(maxsize=1)
def _near():
    return _ring(-1, NEAR, (-NEAR, NEAR, -NEAR, NEAR))


def _offsets(n, window):
    """All the offsets up to n steps from the centre, nearest first: those far off only inside the window, and not kept (a
    board's whole ground may hold millions)."""
    for at in _near():
        if at[0] > n * n:
            return
        yield at
    inner = NEAR
    while inner < n:
        yield from _ring(inner, min(2 * inner, n), window)
        inner *= 2


def reach(b, i):
    """The farthest any spot of part i's ground lies from its centre (mm): a search this wide sees the whole ground."""
    G = b.ground[i]
    cx, cy = b.centre(i)
    x0, y0, x1, y1 = G.x0, G.y0, G.x0 + G.nx * G.g, G.y0 + G.ny * G.g
    return math.hypot(max(abs(cx - x0), abs(cx - x1)), max(abs(cy - y0), abs(cy - y1)))


def nearest_legal(b, i, radius=None, others=True, rots=None, among=None):
    """The nearest grid spot (centre distance) where part i covers no forbidden ground and no reserved site (and,
    with others, overlaps no other free part, or none of `among` when given, and has none of its own reserved sites
    under one), trying each rotation it may take; ties go to the shorter wiring. radius: how far to look (mm; None:
    the whole ground). Returns (x, y, rot) or None."""
    cx, cy = b.centre(i)
    g = b.grid
    n = int((reach(b, i) if radius is None else radius) / g)
    G = b.ground[i]
    x0, y0, x1, y1 = G.x0, G.y0, G.x0 + G.nx * G.g, G.y0 + G.ny * G.g      # a legal centre lies on the ground's map
    rots = rots or [b.rot[i]] + [r for r in b.rots[i] if r != b.rot[i]]
    best = None
    # (the window is a step wider than the ground, for rounding: the test below is the one that counts)
    window = [math.floor((x0 - cx) / g) - 1, math.ceil((x1 - cx) / g) + 1, math.floor((y0 - cy) / g) - 1, math.ceil((y1 - cy) / g) + 1]
    for d, dx, dy in _offsets(n, window):
        if best and d > best[0]:
            break
        px, py = cx + dx * g, cy + dy * g
        if not (x0 < px < x1 and y0 < py < y1):
            continue
        for r in rots:
            x, y = b.at_centre(i, px, py, r)
            if b.forbidden(i, x, y, r) > 0:
                continue
            if others:
                gi = b.grown(i, x, y, r)
                if any(b.pair_overlap(i, j, gi) > 0 for j in (b.movable if among is None else among) if j != i):
                    continue
                if b.res.covered(b, i, (x, y, r)) > 0:
                    continue
            e = sum(b.nets[n_][1] * b.net_length(n_, {i: b.pads(i, x, y, r)}) for n_ in b.nets_of[i])
            if best is None or e < best[1]:
                best = (d, e, (x, y, r))
    return best[2] if best else None


def onto_ground(b):
    """Every free part on forbidden ground (outside the outline, on a keep-out, a fixed part or a reserved site) goes
    to the nearest spot of its ground, however far, other parts ignored: a start the annealer can work from, whatever
    the given positions."""
    for i in b.movable:
        if b.forbidden(i) > 0:
            spot = nearest_legal(b, i, others=False)
            if spot:
                b.x[i], b.y[i], b.rot[i] = spot
    b.refresh()


def illegal(b):
    return [i for i in b.movable if b.violation(i) > LEGAL_TOL]


def repack(b):
    """Every free part placed again, largest courtyard first, each at the legal spot nearest to where it stands
    among the parts already placed again: room is made for the large parts before the small ones fill the gaps. Kept
    only if it leaves fewer parts illegal than before."""
    before = {i: (b.x[i], b.y[i], b.rot[i]) for i in b.movable}
    was = len(illegal(b))
    area = lambda i: (lambda r: (r[2] - r[0]) * (r[3] - r[1]))(b.grown(i))  # noqa: E731
    done = []
    for i in sorted(b.movable, key=lambda i: (-area(i), b.refs[i])):
        spot = nearest_legal(b, i, among=done)
        if spot:
            b.set(i, *spot)
            done.append(i)
    if len(illegal(b)) >= was:
        for i, m in before.items():
            b.x[i], b.y[i], b.rot[i] = m
        b.refresh()


def legalize(b, passes=3):
    """Parts still overlapping or on forbidden ground go to the nearest legal spot (worst first); if some find none,
    every part is placed again, largest first (repack); then a zero-temperature polish of small shifts and rotations
    that keep everything legal. Returns the parts left illegal."""
    for _ in range(passes):
        bad = sorted(illegal(b), key=b.violation, reverse=True)
        if not bad:
            break
        for i in bad:
            if b.violation(i) <= LEGAL_TOL:
                continue
            spot = nearest_legal(b, i)
            if spot:
                b.set(i, *spot)
    if illegal(b):
        repack(b)
    b.lam = 1e6
    g = b.grid
    for _ in range(4):
        improved = False
        for i in b.movable:
            if b.violation(i) > LEGAL_TOL:
                continue
            steps = [(g, 0, None), (-g, 0, None), (0, g, None), (0, -g, None)] + [(0, 0, r) for r in b.rots[i]]
            for dx, dy, r in steps:
                if r is None:
                    mv = {i: (b.x[i] + dx, b.y[i] + dy, b.rot[i])}
                else:
                    if r == b.rot[i]:
                        continue
                    cx, cy = b.centre(i)
                    mv = {i: (*b.at_centre(i, cx, cy, r), r)}
                dE, cache = b.delta(mv)
                if dE < -1e-6:
                    b.commit(cache)
                    improved = True
        if not improved:
            break
    b.refresh()
    return [b.refs[i] for i in illegal(b)]

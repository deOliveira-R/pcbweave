"""Legalisation: parts still overlapping or on forbidden ground go to the nearest legal spot."""
from __future__ import annotations

from functools import lru_cache
import math

# a part covering less than this (mm^2) of others, forbidden ground and reserved sites is legal: float noise only
LEGAL_TOL = 1e-9


# grid steps: ring tables are built for searches rounded up to a multiple of this, so a few tables serve every reach
# (chosen: a table of 64 steps holds 13 000 offsets, built in a few ms)
RING_BLOCK = 64


@lru_cache(maxsize=None)
def _rings(n):
    """Grid offsets (dx, dy) in steps within n steps of the centre, nearest first, as (squared distance, dx, dy)."""
    return sorted((dx * dx + dy * dy, dx, dy) for dx in range(-n, n + 1) for dy in range(-n, n + 1)
                  if dx * dx + dy * dy <= n * n)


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
    for d, dx, dy in _rings(-(-n // RING_BLOCK) * RING_BLOCK):
        if d > n * n or (best and d > best[0]):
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

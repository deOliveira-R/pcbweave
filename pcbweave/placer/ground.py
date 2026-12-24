"""What a part may not cover on one face, as a raster with a summed-area table: the covered area of any box in O(1).

Forbidden: outside the outline, within the edge margin, the keep-out shapes (circles, rects, capsules) and the fixed
parts' courtyards (grown by the gap). By cells a box may reach up to one of them into what is forbidden; `Low`, for what a
housing leaves too little room over, measures exactly.
"""
from __future__ import annotations

import functools
import math

import numpy as np


class Ground:
    """Forbidden cells on one face for one edge margin, as a summed-area table: covered area of any box in O(1)."""

    def __init__(self, prob, side, margin, copper_only=False):
        """side: the face; margin: the courtyard-to-edge distance; copper_only: for copper reaching the other face
        (exposed-pad vias), which only has to stay outside the anchors' outlines, not a gap away."""
        g = self.g = prob["grid"]
        poly = prob["outline"]
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        self.x0, self.y0 = min(xs) - 2, min(ys) - 2
        self.nx = int((max(xs) + 2 - self.x0) / g) + 1
        self.ny = int((max(ys) + 2 - self.y0) / g) + 1
        bad = [[True] * self.nx for _ in range(self.ny)]
        # inside the outline (scanline crossings per cell row)
        n = len(poly)
        for iy in range(self.ny):
            y = self.y0 + (iy + 0.5) * g
            xc = []
            for i in range(n):
                ax, ay = poly[i]
                bx, by = poly[(i + 1) % n]
                if (ay > y) != (by > y):
                    xc.append(ax + (y - ay) * (bx - ax) / (by - ay))
            xc.sort()
            for a, b in zip(xc[::2], xc[1::2]):
                for ix in range(max(0, math.ceil((a - self.x0) / g - 0.5)), min(self.nx, math.floor((b - self.x0) / g - 0.5) + 1)):
                    bad[iy][ix] = False
        # the edge margin, the keep-outs (circles and capsules exact, rects grown by the gap), fixed parts on this face
        for i in range(n):                       # every edge, sampled at the cell pitch
            ax, ay = poly[i]
            bx, by = poly[(i + 1) % n]
            steps = max(1, int(math.hypot(bx - ax, by - ay) / g))
            for k in range(steps):
                self._disc(bad, ax + (bx - ax) * k / steps, ay + (by - ay) * k / steps, margin)
        obs = prob["obstacles"][side]
        for cx, cy, r in obs["circles"]:
            self._disc(bad, cx, cy, r)
        for ax, ay, bx, by, r in obs["capsules"]:     # a line r wide each side: discs at the cell pitch
            steps = max(1, int(math.hypot(bx - ax, by - ay) / g))
            for k in range(steps + 1):
                self._disc(bad, ax + (bx - ax) * k / steps, ay + (by - ay) * k / steps, r)
        gap = 0.0 if copper_only else prob["gap"]     # other-face copper: outside the anchors' outlines suffices
        rects = [(a - gap, b - gap, c + gap, d + gap) for a, b, c, d in obs["rects"]]
        for p in prob["parts"].values():
            if p["fixed"] and (p["side"] == side or p["both_faces"]):
                bx0, by0, bx1, by1 = p["geom"][str(p["rot"])]["box"]
                rects.append((p["x"] + bx0 - gap, p["y"] + by0 - gap, p["x"] + bx1 + gap, p["y"] + by1 + gap))
        for r in rects:
            ix0, iy0, ix1, iy1 = self._span(r)
            for iy in range(max(iy0, 0), min(iy1, self.ny - 1) + 1):
                row = bad[iy]
                for ix in range(max(ix0, 0), min(ix1, self.nx - 1) + 1):
                    row[ix] = True
        self.bad = bad
        # summed-area table, one row and column of zeros in front
        S = [[0] * (self.nx + 1) for _ in range(self.ny + 1)]
        for iy in range(self.ny):
            acc = 0
            row, prev, cur = bad[iy], S[iy], S[iy + 1]
            for ix in range(self.nx):
                acc += row[ix]
                cur[ix + 1] = prev[ix + 1] + acc
        self.S = S

    def _disc(self, bad, cx, cy, r):
        g = self.g
        for iy in range(max(0, int((cy - r - self.y0) / g) - 1), min(self.ny, int((cy + r - self.y0) / g) + 2)):
            y = self.y0 + (iy + 0.5) * g
            for ix in range(max(0, int((cx - r - self.x0) / g) - 1), min(self.nx, int((cx + r - self.x0) / g) + 2)):
                x = self.x0 + (ix + 0.5) * g
                if (x - cx) ** 2 + (y - cy) ** 2 < r * r:
                    bad[iy][ix] = True

    def _span(self, r):
        """Cells whose centres lie inside the box (inclusive index range)."""
        g = self.g
        return (math.ceil((r[0] - self.x0) / g - 0.5), math.ceil((r[1] - self.y0) / g - 0.5),
                math.floor((r[2] - self.x0) / g - 0.5), math.floor((r[3] - self.y0) / g - 0.5))

    @functools.cached_property
    def _sums(self):
        return np.array(self.S, dtype=np.int64)

    def free(self, box, xs, ys):
        """Where `cost` is 0, for many places at once: a table of truth, a row a y of `ys`, for the box as seen from the place."""
        g = self.g

        def cells(at, low, high, origin, n):
            first, end = np.ceil((at + low - origin) / g - 0.5).astype(int), np.floor((at + high - origin) / g - 0.5).astype(int) + 1
            return np.clip(first, 0, n), np.clip(end, 0, n), (first >= 0) & (end <= n), first >= end
        x0, x1, in_x, none_x = cells(xs, box[0], box[2], self.x0, self.nx)
        y0, y1, in_y, none_y = cells(ys, box[1], box[3], self.y0, self.ny)
        S = self._sums
        covered = S[np.ix_(y1, x1)] - S[np.ix_(y0, x1)] - S[np.ix_(y1, x0)] + S[np.ix_(y0, x0)]
        return (covered == 0) & in_x[None, :] & in_y[:, None] | none_x[None, :] | none_y[:, None]

    def cost(self, r):
        """Forbidden area (mm^2) under the box; cells beyond the map count as forbidden."""
        ix0, iy0, ix1, iy1 = self._span(r)
        if ix1 < ix0 or iy1 < iy0:
            return 0.0
        total = (ix1 - ix0 + 1) * (iy1 - iy0 + 1)
        a0, b0 = max(ix0, 0), max(iy0, 0)
        a1, b1 = min(ix1, self.nx - 1), min(iy1, self.ny - 1)
        inside = 0
        bad = 0
        if a1 >= a0 and b1 >= b0:
            S = self.S
            inside = (a1 - a0 + 1) * (b1 - b0 + 1)
            bad = S[b1 + 1][a1 + 1] - S[b0][a1 + 1] - S[b1 + 1][a0] + S[b0][a0]
        return (bad + total - inside) * self.g * self.g


TOUCHING = 1e-6             # mm: a box no further in an area than this only touches it (the unit of KiCad's coordinates)


class Low:
    """Areas that a part is too tall for, on one face: asked as a `Ground` is, but by their true shapes. A courtyard that reaches a
    tenth of a mm under a lid does not fit under it."""

    def __init__(self, prob, areas):
        self.rects, self.circles, self.capsules = ([s for a in areas for s in a[k]] for k in ("rects", "circles", "capsules"))
        self._prob = prob
        # the box round each shape and, for a round one, the line it lies round and how far
        self._lines = [(x, y, x, y, r) for x, y, r in self.circles] + [tuple(c) for c in self.capsules]
        self._boxes = [(tuple(q), None) for q in self.rects] \
            + [((min(a, c) - r, min(b, d) - r, max(a, c) + r, max(b, d) + r), (a, b, c, d, r)) for a, b, c, d, r in self._lines]

    @functools.cached_property
    def bad(self):
        """The same as cells, for what counts room and not places."""
        shapes = dict(rects=self.rects, circles=self.circles, capsules=self.capsules)
        return Ground(dict(grid=self._prob["grid"], gap=0.0, outline=self._prob["outline"], parts={}, obstacles={"F": shapes}), "F", 0.0).bad

    def free(self, box, xs, ys):
        """Where `cost` is 0, for many places at once, as `Ground.free`."""
        x0, x1 = (xs + box[0])[None, :], (xs + box[2])[None, :]
        y0, y1 = (ys + box[1])[:, None], (ys + box[3])[:, None]
        out = np.ones((len(ys), len(xs)), dtype=bool)
        for a, b, c, d in self.rects:
            out &= ~((np.minimum(x1, c) - np.maximum(x0, a) > TOUCHING) & (np.minimum(y1, d) - np.maximum(y0, b) > TOUCHING))
        for ax, ay, bx, by, r in self._lines:
            out &= _from_line(x0, y0, x1, y1, ax, ay, bx, by) >= r - TOUCHING
        return out

    def cost(self, r):
        """0 where the box covers none of the areas, else mm^2: what it shares with the box round each shape that it reaches into."""
        total = 0.0
        for (a, b, c, d), line in self._boxes:
            w, h = min(r[2], c) - max(r[0], a), min(r[3], d) - max(r[1], b)
            if w > TOUCHING and h > TOUCHING and (line is None or _from_line(*r, *line[:4]) < line[4] - TOUCHING):
                total += w * h
        return total


def _from_line(x0, y0, x1, y1, ax, ay, bx, by):
    """The distance between boxes (arrays) and the line from a to b: 0 where they meet, else from an end of the line to the box or
    from a corner of the box to the line."""
    ux, uy = bx - ax, by - ay
    along = ux * ux + uy * uy
    best = np.inf
    for px, py in ((ax, ay), (bx, by)):
        best = np.minimum(best, np.hypot(np.maximum(np.maximum(x0 - px, px - x1), 0.0), np.maximum(np.maximum(y0 - py, py - y1), 0.0)))
    if not along:
        return best
    for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        t = np.clip(((px - ax) * ux + (py - ay) * uy) / along, 0.0, 1.0)
        best = np.minimum(best, np.hypot(px - ax - t * ux, py - ay - t * uy))
    # the stretch of the line that lies in the box's two strips: where there is one, they meet
    first, last = 0.0, 1.0
    for low, high, a, u in ((x0, x1, ax, ux), (y0, y1, ay, uy)):
        if u:
            first = np.maximum(first, np.minimum((low - a) / u, (high - a) / u))
            last = np.minimum(last, np.maximum((low - a) / u, (high - a) / u))
        else:
            last = np.where((low <= a) & (a <= high), last, -1.0)
    return np.where(first <= last, 0.0, best)

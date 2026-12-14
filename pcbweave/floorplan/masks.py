"""The board seen from one face, as a raster of square cells on the placer's own grid (its pitch, [placement] grid,
and its origin: pcbweave.geometry.standing), in the geometry kernel's grid convention (pcbweave.geometry.raster.Grid:
cell [i][j] spans x origin + j*cell ... and y likewise with i). A zone's lines therefore run between the placer's
cells, and a cell is in a zone's placer problem exactly when it is in the zone.

Two layers of information per cell:
- `may`  (bool): a zone may include this cell. The whole cell lies inside the board at least the board's edge margin
  from the edge, and clear of everything no part may stand on, on this face: keep-outs that forbid footprints
  (the snapshot's rule areas and board.toml's part keep-outs), cut-outs (also with the edge margin) and escape bands
  around fixed parts. A zone drawn on these cells is therefore on the board and clear of every keep-out.
- `free` (bool): a free part may cover it by the placer's rules (the ground: inputs.Problem). A zone's usable area
  is the free cells some part of its islands can stand on (search.make_leaf); `room` (mm2 per free cell, else 0),
  its upper bound, places the cuts.
"""
from __future__ import annotations

import math

import numpy as np

from ..geometry.primitives import points_in_polygon, points_polygon, points_segment
from ..geometry.raster import Grid
from .shapes import depinch


def _edge_distance(px, py, poly):
    """Distance from each point to the polygon's boundary."""
    best = np.full(np.shape(px), np.inf)
    a = poly[-1]
    for b in poly:
        np.minimum(best, points_segment(px, py, a[0], a[1], b[0], b[1]), out=best)
        a = b
    return best


class FaceRaster:
    def __init__(self, problem, face):
        outline = [tuple(p) for p in problem.snapshot["outline"]]
        self.face = face
        bad, origin, cell = problem.ground[face]
        self.grid = g = Grid(origin, cell, bad.shape)
        half_diag = cell * math.sqrt(2.0) / 2.0      # every point of a cell lies within this of its centre
        X, Y = np.meshgrid(g.xs(), g.ys())
        may = points_in_polygon(X, Y, outline) & (_edge_distance(X, Y, outline) >= problem.edge_margin + half_diag)
        for poly, grow, _ in problem.keepclear[face]:
            reach = grow + half_diag
            b = _box(poly)
            si, sj = g.window((b[0] - reach, b[1] - reach, b[2] + reach, b[3] + reach))
            if si.start < si.stop and sj.start < sj.stop:
                may[si, sj] &= points_polygon(X[si, sj], Y[si, sj], [tuple(p) for p in poly]) >= reach
        depinch(may)
        self.may = may
        self.free = may & ~bad
        self.room = np.where(self.free, cell * cell, 0.0)
        self.prefix = np.zeros((g.shape[0] + 1, g.shape[1] + 1))
        self.prefix[1:, 1:] = self.room.cumsum(0).cumsum(1)
        rows, cols = np.nonzero(self.may)
        self.root = ((int(rows.min()), int(rows.max()) + 1, int(cols.min()), int(cols.max()) + 1)
                     if len(rows) else None)

    def room_of(self, rect):
        r0, r1, c0, c1 = rect
        P = self.prefix
        return float(P[r1, c1] - P[r0, c1] - P[r1, c0] + P[r0, c0])

    def profile(self, rect, direction):
        """Running room along a cut direction: element k = room of the first k + 1 columns ("V": cut between columns)
        or rows ("H") of rect."""
        r0, r1, c0, c1 = rect
        P = self.prefix
        if direction == "V":
            run = (P[r1, c0 + 1:c1 + 1] - P[r0, c0 + 1:c1 + 1]) - (P[r1, c0] - P[r0, c0])
        else:
            run = (P[r0 + 1:r1 + 1, c1] - P[r0 + 1:r1 + 1, c0]) - (P[r0, c1] - P[r0, c0])
        return run

    def x_at(self, j):
        return self.grid.origin[0] + j * self.grid.cell

    def y_at(self, i):
        return self.grid.origin[1] + i * self.grid.cell


def _box(poly):
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return (min(xs), min(ys), max(xs), max(ys))

"""From a set of raster cells to one zone outline.

A zone is drawn as the cells it may use. Its outline must be one simple polygon (zones.json holds one point list per
zone), so the cell set is first made "polygon-friendly":
- one piece: cells joined side to side (4-connected);
- no pinch: two cells that touch only at a corner would make the outline touch itself there; one of them is dropped;
- no hole: an obstacle inside the zone (a keep-out box) would need a second, inner outline. Instead a corridor one
  cell wide is cut from the hole to the outside, so the hole becomes a notch. The zone loses that corridor's cells.
Then the outline is traced along the cell edges: a rectilinear polygon whose corners lie on the raster grid.
"""
from __future__ import annotations

import numpy as np

from ..geometry.raster import label_regions
from ..snapshot import r6


def depinch(mask):
    """Drop one cell of every corner-only contact (in place) until none is left; returns whether it dropped any."""
    changed = False
    while True:
        a, b, c, d = mask[:-1, :-1], mask[:-1, 1:], mask[1:, :-1], mask[1:, 1:]
        down = a & d & ~b & ~c          # cells touching at a corner along the falling diagonal
        up = b & c & ~a & ~d            # and along the rising one
        if not down.any() and not up.any():
            return changed
        changed = True
        ii, jj = np.nonzero(down)
        mask[ii + 1, jj + 1] = False    # drop the lower cell of the pair
        ii, jj = np.nonzero(up)
        mask[ii + 1, jj] = False


def euler(mask):
    """Pieces less holes of a pinch-free mask, from its 2 x 2 windows (Gray's count: windows holding one cell less
    windows holding three, over 4). Without pinches, side and corner contacts join the same cells, so it is exact."""
    m = np.pad(mask, 1).astype(np.int8)
    n = m[:-1, :-1] + m[:-1, 1:] + m[1:, :-1] + m[1:, 1:]
    return (int((n == 1).sum()) - int((n == 3).sum())) // 4


def holes(mask):
    """Labels of the background regions enclosed by the mask (not reaching the border of the array): (labels array of
    the background, sorted hole labels)."""
    full = label_regions(np.pad(~mask, 1, constant_values=True))
    lab, outside = full[1:-1, 1:-1], int(full[0, 0])
    found = sorted(set(int(v) for v in np.unique(lab)) - {0, outside})
    return lab, found


def carve_holes(mask):
    """Open every hole of a one-piece, pinch-free mask to the outside (in place): from the hole's top row, at its
    leftmost cell, a corridor one cell wide goes straight up until it meets background. Repeats until the mask has no
    hole; returns whether it cut any."""
    changed = False
    while True:
        if euler(mask) == 1:            # one piece, no hole
            return changed
        lab, found = holes(mask)
        if not found:
            return changed
        changed = True
        ii, jj = np.nonzero(lab == found[0])
        top = ii.min()
        col = jj[ii == top].min()
        i = top - 1
        while i >= 0 and mask[i, col]:
            mask[i, col] = False
            i -= 1


def one_piece(mask, keep, lab=None):
    """The 4-connected piece of the mask chosen by keep(labels) -> label (0: none), as a new mask. lab: the mask's
    labels when already known."""
    lab = label_regions(mask) if lab is None else lab
    k = keep(lab)
    return lab == k if k else np.zeros_like(mask)


def clean(mask, keep, lab=None):
    """The chosen piece of a cell mask, without pinches and without holes (see the module docstring). keep(labels)
    picks the piece by its label; it is asked again after each change, since cutting may split a piece. lab: the
    mask's labels when already known."""
    m = one_piece(mask, keep, lab)
    while True:
        cut = depinch(m)
        if not carve_holes(m) and not cut:
            return m
        m = one_piece(m, keep)


def outline(mask, origin, cell):
    """The outline of a 4-connected, pinch-free, hole-free cell mask as a polygon [[x, y], ...]: corners on the grid
    (cell [i][j] spans x origin[0] + j*cell ... + (j+1)*cell, y likewise with i), clockwise on screen (y down), no
    repeated or collinear vertex, starting at the corner of smallest (y, x)."""
    m = np.pad(mask, 1)
    edges = {}
    # vertex (row, column) on the grid lines; walking each boundary edge with the cell on the right-hand side seen on
    # a y-down screen gives a clockwise loop: top edges left to right, right edges downwards, and so on
    for (di, dj), (a, b) in (((-1, 0), ((0, 0), (0, 1))), ((0, 1), ((0, 1), (1, 1))),
                             ((1, 0), ((1, 1), (1, 0))), ((0, -1), ((1, 0), (0, 0)))):
        nb = m[1 + di:m.shape[0] - 1 + di, 1 + dj:m.shape[1] - 1 + dj]
        for i, j in zip(*np.nonzero(mask & ~nb)):
            start, end = (int(i) + a[0], int(j) + a[1]), (int(i) + b[0], int(j) + b[1])
            if start in edges:
                raise ValueError("outline: a vertex with two outgoing edges (the mask has a pinch)")
            edges[start] = end
    if not edges:
        raise ValueError("outline: empty mask")
    first = min(edges)
    loop, v = [first], edges[first]
    while v != first:
        loop.append(v)
        v = edges[v]
    if len(loop) != len(edges):
        raise ValueError("outline: the mask has %d boundary edges but the loop from %s holds %d (several pieces or a "
                         "hole)" % (len(edges), first, len(loop)))
    corners = [p for k, p in enumerate(loop)
               if not _collinear(loop[k - 1], p, loop[(k + 1) % len(loop)])]
    return [[r6(origin[0] + j * cell), r6(origin[1] + i * cell)] for i, j in corners]


def _collinear(a, b, c):
    return (b[0] - a[0]) * (c[1] - b[1]) == (b[1] - a[1]) * (c[0] - b[0])

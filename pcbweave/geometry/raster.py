"""Grids over the board: where a track may run, whether a net can still get through, and routing capacity per cell.

A Grid follows prices.json's convention (docs/CONTRACTS.md section 7): `origin` (x, y), square `cell` (mm), `shape`
[rows, columns]; cell [i][j] covers x from origin[0] + j*cell to origin[0] + (j+1)*cell and y from origin[1] + i*cell
to origin[1] + (i+1)*cell. A raster samples each cell at its centre.

**Free raster** (`free_mask`): a cell is free when a track of the given width, centred on the cell's centre, is legal
there for the given net: exactly Kernel.track(centre, centre, ...). Everything that would make it illegal is a wall:
other nets' copper grown by its clearance, other nets' holes, keep-outs that forbid tracks, the edge.

**Connectivity with walls** (`Walls`): on one layer, can net N get from A to B when all other copper and keep-outs
are walls? The raster holds each cell centre's margin (as a free raster does). A track's margin changes by at most the
distance it moves, so a cell holds a legal point only if its centre's margin is at least -slack (half the cell's
diagonal), and every point of it is legal when the centre's margin is at least +slack. Two rasters follow:
- possible: cells with margin >= -slack. A legal path, however tight (even one at exactly the clearance), crosses
  only such cells, side to side or through a shared corner, which all four cells hold. So when A and B share no
  region of side-joined possible cells, the net is certainly cut (`connected` is False);
- sure: cells with margin >= +slack. A and B in one region of these are certainly joined (`surely_connected`).
Between the two lies a passage within `slack` of the rule: connected, but not surely. A wall must be wide enough to
hold a row of impossible cells, or `connected` would see through it: the thinnest wall blocks a band one track wide,
so Walls refuses a cell of WALL_CELLS_PER_TRACK or more per track width.

**Capacity** (`capacity`): tracks that fit across each cell, per layer: (cell / track pitch) x (share of the cell
where such a track may run). Plane layers carry no routing: 0.
"""
from __future__ import annotations

import math

import numpy as np

from .items import STRICT
from .kernel import GEOM_EPS
from .primitives import points_core, points_in_polygon

# mm: default cell of a connectivity raster (chosen, to be tuned: it is the resolution of the answer, not a technology
# value: a passage within half its diagonal, 0.028 mm, of the rule is "connected" without being "surely connected").
# Walls checks it against the track width asked about (WALL_CELLS_PER_TRACK) and refuses it for tracks under
# 0.0966 mm: a technology with finer tracks then needs a finer `step` passed in
WALL_STEP = 0.04
# the least track width, in cells, of a Walls query: the thinnest wall (a keep-out line, which blocks a band one track
# wide) must hold a whole cell whose centre is more than half a diagonal inside the band: width > cell * (1 + sqrt 2)
WALL_CELLS_PER_TRACK = 1.0 + math.sqrt(2.0)
# samples per cell side when a capacity grid measures how much of each cell is free (chosen: 5 x 5 per 0.5 mm cell,
# i.e. 0.1 mm, below one clearance)
CAPACITY_SAMPLES = 5
# mm: the congestion grid's cell (chosen: RUDY on a 0.5 mm grid)
CELL = 0.5


class Grid:
    def __init__(self, origin, cell, shape):
        self.origin = (float(origin[0]), float(origin[1]))
        self.cell = float(cell)
        self.shape = (int(shape[0]), int(shape[1]))
        self._xs = self.origin[0] + (np.arange(self.shape[1]) + 0.5) * self.cell
        self._ys = self.origin[1] + (np.arange(self.shape[0]) + 0.5) * self.cell

    @classmethod
    def over(cls, box, cell):
        """The grid of this cell size covering box (x0, y0, x1, y1), its origin on a multiple of the cell."""
        ox, oy = math.floor(box[0] / cell) * cell, math.floor(box[1] / cell) * cell
        return cls((ox, oy), cell, (max(1, math.ceil((box[3] - oy) / cell - GEOM_EPS)),
                                    max(1, math.ceil((box[2] - ox) / cell - GEOM_EPS))))

    @classmethod
    def over_board(cls, kernel_or_board, cell=CELL):
        b = getattr(kernel_or_board, "board", kernel_or_board)
        return cls.over(b.extent, cell)

    def refined(self, samples):
        """The same area with each cell split in samples x samples."""
        return Grid(self.origin, self.cell / samples, (self.shape[0] * samples, self.shape[1] * samples))

    def cell_of(self, x, y):
        """(row, column) of the cell holding point (x, y)."""
        return int(math.floor((y - self.origin[1]) / self.cell)), int(math.floor((x - self.origin[0]) / self.cell))

    def centre(self, i, j):
        return self.origin[0] + (j + 0.5) * self.cell, self.origin[1] + (i + 0.5) * self.cell

    def xs(self):
        """x of every column's cell centres."""
        return self._xs

    def ys(self):
        """y of every row's cell centres."""
        return self._ys

    def window(self, box):
        """Row and column slices of the cells whose centres may lie in box."""
        c, (ox, oy) = self.cell, self.origin
        j0 = max(0, int(math.floor((box[0] - ox) / c - 0.5)))
        j1 = min(self.shape[1], int(math.ceil((box[2] - ox) / c - 0.5)) + 1)
        i0 = max(0, int(math.floor((box[1] - oy) / c - 0.5)))
        i1 = min(self.shape[0], int(math.ceil((box[3] - oy) / c - 0.5)) + 1)
        return slice(i0, max(i0, i1)), slice(j0, max(j0, j1))

    def __repr__(self):
        return "Grid(origin=%s, cell=%s, shape=%s)" % (self.origin, self.cell, self.shape)


def inside_board(kernel, grid):
    """Cells whose centre is inside the outline and outside every cut-out (computed once per grid and kernel)."""
    key = (grid.origin, grid.cell, grid.shape)
    if key not in kernel.board_masks:
        b = kernel.board
        X, Y = np.meshgrid(grid.xs(), grid.ys())
        ok = points_in_polygon(X, Y, b.outline)
        for c in b.cutouts:
            ok &= ~points_in_polygon(X, Y, c)
        kernel.board_masks[key] = ok
    return kernel.board_masks[key]


def _lower(field, grid, item, grow, beyond):
    """Lower the margin field to (distance from the item's core) - item radius - grow in the cells near the item:
    every cell whose value could end below `beyond`."""
    reach = item.radius + grow
    pad = grow + beyond
    box = (item.bbox[0] - pad, item.bbox[1] - pad, item.bbox[2] + pad, item.bbox[3] + pad)
    si, sj = grid.window(box)
    if si.start >= si.stop or sj.start >= sj.stop:
        return
    X, Y = np.meshgrid(grid.xs()[sj], grid.ys()[si])
    np.minimum(field[si, sj], points_core(X, Y, item.core_kind, item.core) - reach, out=field[si, sj])


def margin_field(kernel, layer, grid, net=None, width=None, clearance=None, beyond=0.0):
    """The margin of a track dot (a track of zero length) of `net`, `width` wide (default: the net's class width), at
    each cell centre of `layer`: what Kernel.track(centre, centre, ...).margin gives wherever it is below `beyond`
    (values above it may be larger than the kernel's, or +inf). A centre outside the board is -inf. net None: every
    copper item is a wall. clearance: the track's own (default: its net class's), paired with each obstacle's as
    Kernel.track pairs them."""
    b, R = kernel.board, kernel.rules
    w = R.track_width(net) if width is None else width
    cq = R.clearance(net) if clearance is None else clearance
    half = w / 2.0
    field = np.where(inside_board(kernel, grid), np.inf, -np.inf)
    for it in b.copper:
        if layer in it.layers and not (net is not None and it.net == net):
            _lower(field, grid, it, half + R.pair(cq, it.against(layer)), beyond)
    for h in b.holes:
        if layer in h.layers and (net is None or h.net != net):
            _lower(field, grid, h, half + R.hole_clearance, beyond)
    for z in b.keepouts:
        if "tracks" in z.info and layer in z.layers:
            _lower(field, grid, z, half + STRICT, beyond)
    for e in b.edges:
        _lower(field, grid, e, half + R.edge, beyond)
    return field


def free_mask(kernel, layer, grid, net=None, width=None, clearance=None):
    """Free raster (module docstring) of `layer` on `grid`: cells where a track dot of `net`, `width` wide, is legal.
    Arguments as margin_field."""
    return margin_field(kernel, layer, grid, net, width, clearance) >= -GEOM_EPS


def label_regions(free):
    """Regions of free cells joined side to side: an int array, 0 for walls, 1.. for regions. Rows are cut into runs
    of free cells; runs of neighbouring rows that share a column are joined (union-find), so the work grows with the
    number of runs, not of cells."""
    rows, cols = free.shape
    runs = []                          # (row, first column, last column + 1)
    by_row = []
    for i in range(rows):
        d = np.diff(np.concatenate(([0], free[i].astype(np.int8), [0])))
        starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
        by_row.append(list(range(len(runs), len(runs) + len(starts))))
        runs.extend((i, int(s), int(e)) for s, e in zip(starts, ends))
    parent = list(range(len(runs)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for i in range(1, rows):
        above, here = by_row[i - 1], by_row[i]
        p = q = 0
        while p < len(above) and q < len(here):
            a, c = runs[above[p]], runs[here[q]]
            if a[1] < c[2] and c[1] < a[2]:          # the two runs share a column
                ra, rc = find(above[p]), find(here[q])
                if ra != rc:
                    parent[rc] = ra
            if a[2] <= c[2]:
                p += 1
            else:
                q += 1
    labels = np.zeros(free.shape, dtype=np.int32)
    ids = {}
    for k, (i, s, e) in enumerate(runs):
        labels[i, s:e] = ids.setdefault(find(k), len(ids) + 1)
    return labels


class Walls:
    """Connectivity of one net on one layer, all other copper and keep-outs as walls (module docstring).

    width: the track width asked about. Default: the technology's min_track_width, so "cut" means that no legal track
    at all gets through (a router necks a wide net down to leave a fine-pitch pad: on the routed boards so far, 0.5 mm
    nets leave their IC pads at 0.2 mm). Pass the class width to ask about full-width routing."""

    def __init__(self, kernel, net, layer, width=None, step=WALL_STEP, grid=None):
        self.kernel, self.net, self.layer = kernel, net, layer
        self.grid = grid or Grid.over_board(kernel, step)
        self.width = kernel.rules.min_track_width if width is None else width
        # every point of a cell is within `slack` of its centre (half the cell's diagonal)
        self.slack = self.grid.cell * math.sqrt(2.0) / 2.0
        if self.grid.cell * WALL_CELLS_PER_TRACK >= self.width:
            # the thinnest wall could then leak through the possible raster: a finer grid is needed
            raise ValueError("Walls: cell %.4g mm is too coarse for a %.4g mm track (needs cell < width / %.4g)"
                             % (self.grid.cell, self.width, WALL_CELLS_PER_TRACK))
        self.field = margin_field(kernel, layer, self.grid, net, self.width, beyond=self.slack)
        self.labels = label_regions(self.field >= -self.slack - GEOM_EPS)
        self._sure_labels = None

    def _pad_cells(self, ref, index, within):
        """Row and column indices of the cells whose centre lies within `within` of the pad's copper on this layer."""
        it = self.kernel.board.pad_items[(ref, index)]
        if self.layer not in it.layers:
            return np.zeros(0, dtype=int), np.zeros(0, dtype=int)
        g = self.grid
        box = (it.bbox[0] - within, it.bbox[1] - within, it.bbox[2] + within, it.bbox[3] + within)
        si, sj = g.window(box)
        X, Y = np.meshgrid(g.xs()[sj], g.ys()[si])
        ii, jj = np.nonzero(points_core(X, Y, it.core_kind, it.core) <= it.radius + within)
        return ii + si.start, jj + sj.start

    def _regions(self, labels, end, pad_within):
        g = self.grid
        if isinstance(end[0], str):
            ii, jj = self._pad_cells(end[0], end[1], pad_within)
            lab = labels[ii, jj]
            return set(int(v) for v in lab[lab > 0])
        i, j = g.cell_of(end[0], end[1])
        if not (0 <= i < g.shape[0] and 0 <= j < g.shape[1]) or labels[i, j] == 0:
            return set()
        return {int(labels[i, j])}

    def regions_at(self, end):
        """The possible-raster regions an end touches. end: a point (x, y), where a track's centre line must reach,
        or a pad (ref, index): any cell from which a track of this width could overlap the pad's copper."""
        return self._regions(self.labels, end, self.width / 2.0 + self.slack)

    def connected(self, a, b):
        """Can the net get from end a to end b on this layer? False is certain: no legal track of this width joins
        them. True means a path of cells whose every one holds a point where such a track is legal; along a passage
        within `slack` of the rule it may still be impossible (surely_connected tells)."""
        return bool(self.regions_at(a) & self.regions_at(b))

    def surely_connected(self, a, b):
        """True only when a legal track of this width certainly joins a and b: through cells legal at every point,
        from a point end's own cell or from a cell centred on a pad's copper."""
        if self._sure_labels is None:
            self._sure_labels = label_regions(self.field >= self.slack)
        return bool(self._regions(self._sure_labels, a, 0.0) & self._regions(self._sure_labels, b, 0.0))


def capacity(kernel, grid, net_class=None, samples=CAPACITY_SAMPLES, layers=None):
    """{layer: array of grid.shape}: tracks of `net_class` (default: the technology's default class) that fit across
    each cell. A cell's share of free room is sampled samples x samples times (free_mask with every copper item a
    wall); plane layers get 0."""
    R, b = kernel.rules, kernel.board
    net_class = net_class or R.default_class
    width, clear = R.classes[net_class]["track_width"], R.class_clearance(net_class)
    per_cell = grid.cell / (width + clear)
    fine = grid.refined(samples)
    out = {}
    for name in layers or b.layers:
        if b.layer_role[name] == "plane":
            out[name] = np.zeros(grid.shape)
            continue
        free = free_mask(kernel, name, fine, None, width, clear)
        share = free.reshape(grid.shape[0], samples, grid.shape[1], samples).mean(axis=(1, 3))
        out[name] = per_cell * share
    return out

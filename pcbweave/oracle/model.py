"""The routing problem the oracle solves, built from a snapshot: a graph of places a track can be, the limits on how
many tracks and vias fit, where vias fit, and each net's pads and existing copper.

Everything geometric comes from the geometry kernel (pcbweave.geometry): which points of the board are free for a track
(raster.margin_field), which free points join up (raster.label_regions), and whether a via is legal at a point
(Kernel.via). This module arranges those answers in the flat lists the search in route.py walks quickly.

**Why a cell is split.** The grid is the geometry kernel's 0.5 mm grid. A cell is coarser than a clearance, so one cell
can hold free room on both sides of a thin wall (a locked track 0.35 mm from a pad, say). Counting only "how much room"
per cell, a route would step through such a wall for free. So each cell is split by the free regions it holds: the
board's free points (for a track of the default class, every copper item a wall) are sampled finely enough that the
thinnest wall shows (as the kernel's Walls does) and joined into regions; a cell gets one node per region it touches,
and a step between neighbouring cells stays in one region. Where a cell also holds blocked points it gets a *wall* node,
which holds no track: a route may still cross it, at the price of overflow, so a walled-in net is not just "unroutable"
but shows the cells that block it.

**Nodes.** One node per (signal layer, cell, region) and per (signal layer, cell) wall.

**How many tracks fit: limits across a cut.** Tracks side by side across a free gap: n tracks of width w at clearance
c need n w + (n - 1) c, so a gap W wide holds (W + c) / (w + c) of them. In terms of where a track's centre may lie
(the free points: E = W - w wide) that is E / pitch + 1, with pitch = w + c. A wider track or a via takes
(its width + c) / pitch of it (the same sum, exact for any mix). The "+1" means that room does not add up cell by
cell: two neighbouring cells together hold less than each counted alone. So the oracle sets limits on *windows*:
- each region of a cell: E is the narrower of the region's free extents across x and across y in that cell, and of
  its free area / cell side (a band crossing the cell at a slant spans every column and row of it, but its area
  still shows how wide it is);
- each two neighbouring cells of one region (side by side, stacked or corner to corner): E is the narrowest of their
  free extents together, measured over both cells' free samples, across every cut a track crossing from one cell to
  the other may cross (straight and diagonal: PAIRS); tracks running along the pair are held by each cell's own
  window.
A net counts once in a window however many of its nodes lie there, and a node is priced at its dearest window. With
windows of one and two cells, a run of k free cells holds about E/pitch + 1 tracks whichever way they are spread
over the cells (the cut bound), not one per cell. Free extents are measured on the fine samples, with the margin
field giving where the room ends between two samples (_extents). A wall node is a limit of its own that holds
nothing.

**Vias.** A via fits only at the points where the kernel says so; the oracle keeps one point per cell and via type
(the legal sample nearest the cell's centre). A via takes its room in the windows of every signal layer it spans
(at most what each window holds: the kernel has already found that it fits there),
and two via sites closer than the two vias' copper plus clearance form a *via pair* limit that holds one via: two nets
cannot both place a via there (a pair, not a cell count, so two vias on either side of a free site do not collide).

**A net's own copper.** The wall nodes of cells where a net's pads, locked tracks and locked vias take room are that
net's own: walking through them costs only their length and takes nobody's room. Plated holes and vias join their
layers there for free. Own copper is left only into the regions it touches (its *exits*: free points within one
track and clearance of it) or into a wall (overflow). Own copper that touches is one *terminal*; a net is routed by
joining its terminals. Copper of a net closer together than the narrowest track of any class and its two clearances
is one terminal too: nothing else can pass between, so it is bridged where it lies, taking nobody's room (two
neighbouring pins of one net). A pad whose copper takes no room on the routable board (inside a cut-out, beyond the edge) is
a terminal with no place, which the net can never reach.

**Locked copper of the decisions.** The oracle judges the planned board (pcbweave.snapshot.planned): the assigned via
sites of access.json (with their stubs) and the tracks and vias of preroutes.json are already locked copper on it, so
they take room like the board's own.
"""
from __future__ import annotations

import hashlib
import json
import math

import numpy as np

from .. import snapshot as S
from ..geometry import Kernel, pad_clearances, raster
from ..geometry.items import DEFAULT_CLASS
from ..geometry.kernel import GEOM_EPS
from ..geometry.primitives import core_distance, points_core
from . import settings as K

WALL = 0      # the region label of a wall node (label_regions numbers regions from 1)
DIGEST_PREFIX = "sha256:"     # oracle.json `digest`: the hash's name, then its hex value

# the kinds of limit (what a blocking place is, in the oracle's answer)
REGION, WALL_LIMIT, PAIR, VIA_PAIR = "cell", "wall", "two cells", "via pair"
# The windows of two neighbouring cells: (rows on, columns on, the cuts measured over both cells). A cut is named by
# the coordinate tracks are spread along when they cross it: x (column) for tracks running along rows' normal, i.e.
# up and down; y (row) for tracks running left and right; u (column - row) for tracks running corner to corner down
# and right; v (column + row) for tracks running down and left. Tracks running along the pair pass through both
# cells and are held by each cell's own window, so each pair leaves out that one cut: y for two side by side, x for
# two stacked, u for two corner to corner down and right, v for two down and left.
PAIRS = ((0, 1, ("x", "u", "v")), (1, 0, ("y", "u", "v")), (1, 1, ("x", "y", "v")), (1, -1, ("x", "y", "u")))


def routed_nets(snapshot):
    """The nets the oracle routes, sorted: every net with two pads or more that is not a plane net."""
    plane = set(snapshot["plane_nets"])
    return sorted(n for n, net in snapshot["nets"].items() if n not in plane and len(net["pads"]) >= 2)


# ------------------------------------------------------------------------------------------------ what was judged

def judged_rules(board):
    """The board.toml rules the oracle reads: [rules] class_layers and pad_clearance (empty without a board)."""
    rules = (board or {}).get("rules", {})
    return {"class_layers": rules.get("class_layers", {}), "pad_clearance": pad_clearances(board)}


def digest(snapshot, board=None):
    """What a verdict was made on, as one string: the SHA-256 of the planned board (less its `source`, a file name)
    and the board.toml rules the oracle reads (judged_rules). The oracle records it in oracle.json; the oracle check
    compares it with the board it judges, so a verdict made with another pin map, placement, access or pre-routes is
    known as stale."""
    board_part = {k: v for k, v in snapshot.items() if k != "source"}
    text = json.dumps({"board": board_part, "rules": judged_rules(board)}, sort_keys=True)
    return DIGEST_PREFIX + hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------------ the model

class Net:
    """One net to route: its weight (room its track takes across a cut, in default-class tracks), its via (type,
    cost, demand, the signal layers it spans), the layers it may use, its own nodes, its exits, its terminals and how
    many of its terminals have no place on the routable board (`unplaced`)."""
    __slots__ = ("name", "net_class", "weight", "via_type", "via_cost", "via_demand", "via_layers", "layer_ok", "own",
                 "own_via", "own_layers", "exits", "terminals", "points", "unplaced")

    def __repr__(self):
        return "Net(%s, %d terminals)" % (self.name, len(self.terminals))


class ViaSites:
    """Where vias of one type fit: `radius`, `layers` (signal layer indices it spans), `cells` (cell ids, in order),
    `point` {cell: (x, y)}, `nodes` {cell: {layer index: region node}}, `index` {cell: k}, `pairs` {cell: [via pair
    limits]}; the limits each site's via takes room in as int matrices, one row per site, padded with the model's
    no-limit index: `region_limits` (the limits of its region nodes) and `pair_limits` (its via pairs)."""

    def __init__(self, radius, layers):
        self.radius, self.layers = radius, tuple(layers)
        self.cells, self.point, self.nodes, self.index, self.pairs = [], {}, {}, {}, {}
        self.region_limits = self.pair_limits = None


class Model:
    """The graph, its limits, the vias and the nets (module docstring).

    snapshot: the planned board (pcbweave.snapshot.planned: decisions' copper already locked on it); board: the
    optional board.toml, for [rules] class_layers (the layers each class may use) and pad_clearance.

    Nodes are numbered 0..n_nodes-1; node_layer, node_cell (row x columns + column of the grid) and node_label
    (WALL or a region) describe each, `adjacent[n]` lists (neighbour, step length in mm). Limits are numbered
    0..n_limits-1: `limit_cap` (tracks, in default-class tracks), `limit_kind`, `limit_layers` (layer indices),
    `limit_cells` (cell ids) and `limit_at` (a point to name it by); `node_limits[n]` lists a node's limits and
    `node_limit_matrix` is the same as an int matrix padded with `no_limit` (= n_limits, a limit that never fills).
    `cell_capacity[layer, row, column]`: tracks across the whole cell (all its regions), for prices.json."""

    def __init__(self, snapshot, board=None):
        from ..schemas import technology as T
        tech = T.resolve(snapshot["technology"])
        rules = judged_rules(board)
        pad_clearance = rules["pad_clearance"]
        self.snapshot = snap = snapshot
        self.kernel = kernel = Kernel(snap, tech, copper="locked", rule_set=K.RULE_SET, pad_clearance=pad_clearance)
        b = kernel.board
        self.rules = R = kernel.rules
        self.layers = [name for name in b.layers if b.layer_role[name] == "signal"]
        self.layer_index = {name: k for k, name in enumerate(self.layers)}
        self.grid = grid = raster.Grid.over_board(kernel, K.CELL)
        self.rows, self.cols = grid.shape

        default = R.classes[R.default_class]
        self.track_width = default["track_width"]
        self.clearance = R.class_clearance(R.default_class)
        self.pitch = self.track_width + self.clearance
        # samples per cell side: fine enough that the thinnest wall (one track wide) holds a whole impossible sample
        # (the geometry kernel's rule, raster.WALL_CELLS_PER_TRACK)
        self.samples = int(math.floor(grid.cell * raster.WALL_CELLS_PER_TRACK / self.track_width)) + 1
        self.fine = grid.refined(self.samples)
        self.slack = self.fine.cell * math.sqrt(2.0) / 2.0
        # the narrowest gap between two pieces of copper another net's track can pass through: the narrowest class's
        # track and its clearance on both sides
        self.narrowest_passage = min(c["track_width"] + 2.0 * R.class_clearance(name)
                                     for name, c in R.classes.items())

        self.node_layer, self.node_cell, self.node_label, self.node_limits = [], [], [], []
        self.nodes_at = {}           # (layer, cell) -> {label: node}
        self.labels = []             # per layer: the fine raster's region labels (0 = impossible)
        self.limit_cap, self.limit_kind, self.limit_layers, self.limit_cells, self.limit_at = [], [], [], [], []
        self.cell_capacity = np.zeros((len(self.layers), self.rows, self.cols))
        on_board = raster.inside_board(kernel, self.fine)
        for k, name in enumerate(self.layers):
            self._layer_nodes(k, name, on_board)
        self.n_nodes = len(self.node_layer)
        self.adjacent = self._adjacency()

        net_class = {n: R.net_class(n) for n in snap["nets"]}
        self.via_sites = {}
        for vt in sorted({R.classes[c]["via_type"] for c in set(net_class.values()) | {DEFAULT_CLASS}}):
            self.via_sites[vt] = self._vias(vt)
        self._via_pairs()
        self.n_limits = len(self.limit_cap)
        self.no_limit = self.n_limits
        self.node_limit_matrix = _padded(self.node_limits, self.no_limit)
        for sites in self.via_sites.values():
            sites.region_limits = _padded([sorted({x for node in sites.nodes[c].values() for x in self.node_limits[node]})
                                           for c in sites.cells], self.no_limit)
            sites.pair_limits = _padded([sites.pairs.get(c, []) for c in sites.cells], self.no_limit)

        class_layers = rules["class_layers"]
        self.nets = []
        owned = self._own_items()
        for name in routed_nets(snap):
            self.nets.append(self._net(name, net_class[name], class_layers, owned.get(name, [])))

    # ------------------------------------------------------------------------------------------ limits

    def _limit(self, cap, kind, layers, cells, at):
        self.limit_cap.append(cap)
        self.limit_kind.append(kind)
        self.limit_layers.append(tuple(layers))
        self.limit_cells.append(tuple(cells))
        self.limit_at.append(at)
        return len(self.limit_cap) - 1

    def _tracks_across(self, extent):
        """Tracks (default class) that fit across a free extent (mm of track-centre room): E / pitch + 1 (module
        docstring), written (E + pitch) / pitch."""
        return (extent + self.pitch) / self.pitch

    # ------------------------------------------------------------------------------------------ nodes and edges

    def _blocks(self, a):
        """A fine raster as (cells, samples per cell): row k is cell k's samples."""
        s = self.samples
        return a.reshape(self.rows, s, self.cols, s).transpose(0, 2, 1, 3).reshape(self.rows * self.cols, s * s)

    def _extents(self, keys, along, span, spacing, margin):
        """{key: free extent in mm} of a cell's free samples across one direction. `along` numbers each sample's line
        square to that direction within its cell (0..span-1: its column for x, row for y, or diagonal), `spacing`
        is the distance between neighbouring lines, `margin` each sample's margin (how far it is inside the free
        room). The extent is the free lines' count less one, times the spacing, plus at each end how far the room
        goes on past that line: its largest margin, at most half a spacing (beyond, the next line would be free and
        counted). Exact for a wall square to the direction, and never more than the room there is."""
        code = keys * span + along
        order = np.lexsort((-margin, code))
        code, margin = code[order], margin[order]
        first = np.r_[True, code[1:] != code[:-1]]
        line = code[first]
        line_end = np.clip(margin[first], 0.0, spacing / 2.0)        # the line's largest margin, capped
        key = line // span
        start = np.r_[True, key[1:] != key[:-1]]
        stop = np.r_[key[1:] != key[:-1], True]
        count = np.diff(np.r_[np.flatnonzero(start), len(key)])
        extent = (count - 1) * spacing + line_end[start] + line_end[stop]
        return dict(zip(key[start].tolist(), extent.tolist()))

    def _layer_nodes(self, k, name, on_board):
        field = raster.margin_field(self.kernel, name, self.fine, None, self.track_width, self.clearance,
                                    beyond=self.slack)
        possible = field >= -self.slack - GEOM_EPS
        labels = raster.label_regions(possible)
        self.labels.append(labels)
        s, cols = self.samples, self.cols
        lab = self._blocks(labels)
        margin = self._blocks(field)
        free = (margin >= -GEOM_EPS) & (lab > 0)
        blocked = self._blocks(on_board & ~possible).any(axis=1)
        top = int(labels.max()) + 1
        n_cells = self.rows * cols
        cell_ids = np.repeat(np.arange(n_cells), s * s).reshape(lab.shape)
        col_in = np.broadcast_to(np.arange(s * s) % s, lab.shape)
        row_in = np.broadcast_to(np.arange(s * s) // s, lab.shape)
        keys = cell_ids * top + lab
        fk, fm, fc = keys[free], margin[free], cell_ids[free]
        f, diag = self.fine.cell, self.fine.cell / math.sqrt(2.0)
        # the lines a sample lies on, square to each direction of a cut: x (its column), y (its row), and the two
        # diagonals (u: along x - y, v: along x + y; neighbouring diagonal lines are a sample spacing / sqrt 2 apart)
        lines = {"x": (col_in[free], s, f), "y": (row_in[free], s, f),
                 "u": (col_in[free] - row_in[free] + s - 1, 2 * s - 1, diag),
                 "v": (col_in[free] + row_in[free], 2 * s - 1, diag)}
        across = {d: self._extents(fk, a, span, sp, fm) for d, (a, span, sp) in lines.items()}
        whole_x = self._extents(fc, lines["x"][0], s, f, fm)
        whole_y = self._extents(fc, lines["y"][0], s, f, fm)
        # free area / cell side: the width of a straight band of that area running across the cell, which bounds
        # the extents of a band running at a slant (its free columns and rows then span the whole cell)
        sample_area = self.fine.cell ** 2 / self.grid.cell
        ka, kn = np.unique(fk, return_counts=True)
        band = dict(zip(ka.tolist(), (kn * sample_area).tolist()))
        ca, cn = np.unique(fc, return_counts=True)
        whole_band = dict(zip(ca.tolist(), (cn * sample_area).tolist()))
        layer_nodes = []
        for key in np.unique(keys[lab > 0]).tolist():
            cell, label = divmod(key, top)
            e = {d: across[d].get(key, 0.0) for d in across}
            e["band"] = band.get(key, 0.0)
            n = self._add(k, cell, label)
            self.node_limits[n].append(self._limit(self._tracks_across(min(e.values())), REGION, (k,), (cell,),
                                                   self.grid.centre(*divmod(cell, cols))))
            layer_nodes.append((n, cell, label, e))
            i, j = divmod(cell, cols)
            self.cell_capacity[k, i, j] = self._tracks_across(min(whole_x.get(cell, 0.0), whole_y.get(cell, 0.0),
                                                                  whole_band.get(cell, 0.0)))
        for cell in np.flatnonzero(blocked).tolist():
            n = self._add(k, cell, WALL)
            self.node_limits[n].append(self._limit(0.0, WALL_LIMIT, (k,), (cell,),
                                                   self.grid.centre(*divmod(cell, cols))))
        free_cell, free_label = fc, lab[free]
        for di, dj, cuts in PAIRS:
            window = self._pair_extents(di, dj, cuts, free_cell, free_label, row_in[free], col_in[free], fm, top)
            for n, cell, label, _ in layer_nodes:
                i, j = divmod(cell, cols)
                ii, jj = i + di, j + dj
                if not (ii < self.rows and 0 <= jj < cols):
                    continue
                m = self.nodes_at.get((k, ii * cols + jj), {}).get(label)
                if m is None:
                    continue
                (ax, ay), (bx, by) = self.grid.centre(i, j), self.grid.centre(ii, jj)
                limit = self._limit(self._tracks_across(window.get(cell * top + label, 0.0)), PAIR, (k,),
                                    (cell, ii * cols + jj), ((ax + bx) / 2.0, (ay + by) / 2.0))
                self.node_limits[n].append(limit)
                self.node_limits[m].append(limit)

    def _pair_extents(self, di, dj, cuts, cell, label, row, col, margin, top):
        """{first cell x top + label: free extent} of every window of two neighbouring cells (the second one di
        rows and dj columns on) for one region: the narrowest of its free extents across the `cuts` directions,
        measured over both cells' free samples together. Arguments are per free sample (its cell, region, row and
        column in its cell, margin)."""
        s, cols, f = self.samples, self.cols, self.fine.cell
        ci, cj = np.divmod(cell, cols)
        keys, rows_w, cols_w, margins = [], [], [], []
        for t in (0, 1):                       # each sample is in the window it starts and in the one it ends
            i0, j0 = ci - t * di, cj - t * dj
            ok = (i0 >= 0) & (i0 < self.rows) & (j0 >= 0) & (j0 < cols)
            keys.append(((i0 * cols + j0) * top + label)[ok])
            rows_w.append((row + t * di * s)[ok])
            cols_w.append((col + t * dj * s)[ok])
            margins.append(margin[ok])
        keys, r, c, margin = (np.concatenate(a) for a in (keys, rows_w, cols_w, margins))
        # line numbers within a window, shifted to run from 0 to under `span` (columns and rows run from -s to under
        # 2s, column - row from -3s to under 2s, column + row from -s to under 4s)
        lines = {"x": (c + s, 3 * s, f), "y": (r + s, 3 * s, f),
                 "u": (c - r + 3 * s, 5 * s, f / math.sqrt(2.0)), "v": (c + r + s, 5 * s, f / math.sqrt(2.0))}
        out = None
        for d in cuts:
            along, span, spacing = lines[d]
            e = self._extents(keys, along, span, spacing, margin)
            out = e if out is None else {key: min(v, e[key]) for key, v in out.items()}
        return out

    def _add(self, layer, cell, label):
        n = len(self.node_layer)
        self.node_layer.append(layer)
        self.node_cell.append(cell)
        self.node_label.append(label)
        self.node_limits.append([])
        self.nodes_at.setdefault((layer, cell), {})[label] = n
        return n

    def wall(self, layer, cell):
        """The wall node of a cell on a layer, or None where the cell has no blocked point on the board."""
        return self.nodes_at.get((layer, cell), {}).get(WALL)

    def _adjacency(self):
        """Steps between nodes of neighbouring cells on one layer (8 directions): within one region, into a wall,
        or out of a wall into anything."""
        rows, cols, cell = self.rows, self.cols, self.grid.cell
        steps = [(di, dj, cell * (K.DIAGONAL if di and dj else 1.0))
                 for di in (-1, 0, 1) for dj in (-1, 0, 1) if di or dj]
        adj = [[] for _ in range(len(self.node_layer))]
        for (layer, c), here in self.nodes_at.items():
            i, j = divmod(c, cols)
            for di, dj, length in steps:
                ii, jj = i + di, j + dj
                if not (0 <= ii < rows and 0 <= jj < cols):
                    continue
                there = self.nodes_at.get((layer, ii * cols + jj))
                if not there:
                    continue
                for label, n in here.items():
                    if label == WALL:
                        adj[n].extend((m, length) for m in there.values())
                    else:
                        if label in there:
                            adj[n].append((there[label], length))
                        if WALL in there:
                            adj[n].append((there[WALL], length))
        for n in adj:
            n.sort()
        return adj

    def _region_node(self, layer, x, y):
        """The region node holding the point (x, y) on a layer, or None if the point is not free there."""
        fi, fj = self.fine.cell_of(x, y)
        if not (0 <= fi < self.fine.shape[0] and 0 <= fj < self.fine.shape[1]):
            return None
        label = int(self.labels[layer][fi, fj])
        if label == WALL:
            return None
        return self.nodes_at[(layer, (fi // self.samples) * self.cols + fj // self.samples)].get(label)

    # ------------------------------------------------------------------------------------------ vias

    def _vias(self, via_type):
        """The sites of one via type: every cell where a via fits at one of its sample points (for a net with no
        copper of its own nearby: every copper item is an obstacle), at the legal point nearest the cell's centre,
        joining the regions that point lies in on each signal layer it spans. The cheap vectorised copper clearance of
        each point rules most out; the exact kernel judges the rest."""
        kernel, grid = self.kernel, self.grid
        radius, _, span, _ = kernel.board.via_geometry(via_type)
        fine = grid.refined(K.VIA_SAMPLES)
        maybe = raster.inside_board(kernel, fine).copy()
        for name in span:
            maybe &= raster.margin_field(kernel, name, fine, None, 2.0 * radius, self.rules.clearance(None)) >= -GEOM_EPS
        s = K.VIA_SAMPLES
        order = sorted(((a, c) for a in range(s) for c in range(s)),
                       key=lambda ac: ((ac[0] - (s - 1) / 2.0) ** 2 + (ac[1] - (s - 1) / 2.0) ** 2, ac))
        xs, ys = fine.xs(), fine.ys()
        layers = [self.layer_index[name] for name in span if name in self.layer_index]
        out = ViaSites(radius, layers)
        for i, j in zip(*np.nonzero(maybe.reshape(self.rows, s, self.cols, s).any(axis=(1, 3)))):
            for a, c in order:
                fi, fj = i * s + a, j * s + c
                if not maybe[fi, fj]:
                    continue
                x, y = float(xs[fj]), float(ys[fi])
                if kernel.via((x, y), via_type, None).legal:
                    nodes = {k: self._region_node(k, x, y) for k in layers}
                    if all(v is not None for v in nodes.values()):
                        cell = int(i) * self.cols + int(j)
                        out.index[cell] = len(out.cells)
                        out.cells.append(cell)
                        out.point[cell] = (x, y)
                        out.nodes[cell] = nodes
                    break
        return out

    def _via_pairs(self):
        """A via pair limit for every two sites (of any types) closer than their vias' radii plus the clearance:
        copper of two nets there would short. Sites are bucketed by cell; only cells near enough are compared."""
        clearance = self.rules.clearance(None)
        sites = [(vt, c, s.point[c], s.radius, s) for vt, s in sorted(self.via_sites.items()) for c in s.cells]
        reach = max((2.0 * r + clearance for _, _, _, r, _ in sites), default=0.0)
        span = int(math.ceil(reach / self.grid.cell))
        bucket = {}
        for k, (_, c, _, _, _) in enumerate(sites):
            bucket.setdefault(c, []).append(k)
        cols = self.cols
        for a, (vt_a, ca, pa, ra, sa) in enumerate(sites):
            i, j = divmod(ca, cols)
            near = sorted(b for di in range(-span, span + 1) for dj in range(-span, span + 1)
                          if 0 <= i + di < self.rows and 0 <= j + dj < cols
                          for b in bucket.get((i + di) * cols + j + dj, ()) if b > a)
            for b in near:
                _, cb, pb, rb, sb = sites[b]
                if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) >= ra + rb + clearance - GEOM_EPS:
                    continue
                at = ((pa[0] + pb[0]) / 2.0, (pa[1] + pb[1]) / 2.0)
                limit = self._limit(K.VIAS_PER_CONFLICT, VIA_PAIR, sorted(set(sa.layers) | set(sb.layers)),
                                    (ca, cb), at)
                sa.pairs.setdefault(ca, []).append(limit)
                sb.pairs.setdefault(cb, []).append(limit)

    # ------------------------------------------------------------------------------------------ own copper

    def _item_cells(self, item):
        """Cells of an item's copper: every cell whose centre it covers, and every cell holding a point of its core
        (so a thin track or a small pad still marks the cells it runs through)."""
        g = self.grid
        si, sj = g.window(item.bbox)
        cells = set()
        if si.start < si.stop and sj.start < sj.stop:
            X, Y = np.meshgrid(g.xs()[sj], g.ys()[si])
            ii, jj = np.nonzero(points_core(X, Y, item.core_kind, item.core) <= item.radius)
            cells.update(((ii + si.start) * self.cols + jj + sj.start).tolist())
        if item.core_kind == "point":
            pts = [item.core]
        elif item.core_kind == "segment":
            (ax, ay), (bx, by) = item.core
            steps = max(1, int(math.ceil(math.hypot(bx - ax, by - ay) * K.TRACK_POINTS_PER_CELL / g.cell)))
            pts = [(ax + (bx - ax) * k / steps, ay + (by - ay) * k / steps) for k in range(steps + 1)]
        else:
            pts = list(item.core) + [_core_centre(item)]
        for x, y in pts:
            i, j = g.cell_of(x, y)
            if 0 <= i < self.rows and 0 <= j < self.cols:
                cells.add(i * self.cols + j)
        return cells

    def _item_exits(self, item, layer):
        """Region nodes an item's copper touches on a layer: free points within one track of the default class and
        its clearance of the copper, plus settings.EXIT_SLACK_SAMPLES half-diagonals of a sample."""
        f = self.fine
        reach = item.radius + self.track_width / 2.0 + self.rules.pair(self.clearance, item.against(layer)) \
            + K.EXIT_SLACK_SAMPLES * self.slack
        box = (item.bbox[0] - reach + item.radius, item.bbox[1] - reach + item.radius,
               item.bbox[2] + reach - item.radius, item.bbox[3] + reach - item.radius)
        si, sj = f.window(box)
        if si.start >= si.stop or sj.start >= sj.stop:
            return set()
        X, Y = np.meshgrid(f.xs()[sj], f.ys()[si])
        near = points_core(X, Y, item.core_kind, item.core) <= reach
        lab = self.labels[layer][si, sj]
        ii, jj = np.nonzero(near & (lab > 0))
        out = set()
        s = self.samples
        for a, c, label in zip((ii + si.start).tolist(), (jj + sj.start).tolist(), lab[ii, jj].tolist()):
            n = self.nodes_at[(layer, (a // s) * self.cols + c // s)].get(label)
            if n is not None:
                out.add(n)
        return out

    def _own_items(self):
        """{net: [(item, signal layer indices, cells)]} for every copper item of a net."""
        out = {}
        for it in self.kernel.board.copper:
            if it.net is None:
                continue
            layers = [self.layer_index[name] for name in it.layers if name in self.layer_index]
            if layers:
                out.setdefault(it.net, []).append((it, layers, self._item_cells(it)))
        return out

    def _net(self, name, net_class, class_layers, items):
        R = self.rules
        cls = R.classes[net_class]
        clearance = R.class_clearance(net_class)
        n = Net()
        n.name, n.net_class = name, net_class
        # the room a track or via takes across a cut: its width plus clearance, in default pitches (module docstring)
        n.weight = (cls["track_width"] + clearance) / self.pitch
        n.via_type = cls["via_type"]
        vt = R.via_type(n.via_type)
        n.via_cost = K.VIA_COST_MM * vt["relative_cost"]
        n.via_demand = (vt["diameter"] + clearance) / self.pitch
        span = S.via_span(self.snapshot, vt["layers"])
        n.via_layers = tuple(self.layer_index[x] for x in span if x in self.layer_index)
        allowed = set(class_layers.get(net_class, self.layers))
        n.layer_ok = [x in allowed for x in self.layers]

        parent = list(range(len(items)))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a
        node_items, own_via, item_nodes = {}, {}, []
        for k, (it, layers, cells) in enumerate(items):
            nodes = set()
            for c in cells:
                # the walls this copper makes in the cell: none on a layer where it takes no room on the routable
                # board (the cell's copper lies beyond the edge or in a cut-out)
                here = [(layer, self.wall(layer, c)) for layer in layers]
                here = [(layer, w) for layer, w in here if w is not None]
                for _, w in here:
                    nodes.add(w)
                    node_items.setdefault(w, []).append(k)
                if len(here) > 1:          # a plated hole or via: its layers join here
                    own_via[c] = tuple(sorted(set(own_via.get(c, ())) | {layer for layer, _ in here}))
            item_nodes.append(nodes)
        def join(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
        for ks in node_items.values():
            for k in ks[1:]:
                join(ks[0], k)
        # copper of the net closer together than any other net's track can pass: bridged where it is, in room no
        # other net can use (two neighbouring pins of one net, say)
        for a in range(len(items)):
            for b in range(a + 1, len(items)):
                if set(items[a][1]) & set(items[b][1]) and find(a) != find(b) \
                        and _copper_gap(items[a][0], items[b][0]) < self.narrowest_passage:
                    join(a, b)
        n.own = set(node_items)
        n.own_via = own_via
        n.own_layers = sorted({layer for it, layers, _ in items for layer in layers})
        groups = {}
        for k in range(len(items)):
            groups.setdefault(find(k), []).append(k)
        n.terminals, n.points, n.exits, n.unplaced = [], [], set(), 0
        for root in sorted(groups):
            ks = groups[root]
            if not any(items[k][0].kind == "pad" for k in ks):
                continue          # copper of the net that joins no pad: free to use, but nothing to reach
            nodes = set()
            for k in ks:
                nodes |= item_nodes[k]
                for layer in items[k][1]:
                    ex = self._item_exits(items[k][0], layer)
                    nodes |= ex
                    n.exits |= ex
            if not nodes:
                n.unplaced += 1
                continue
            n.terminals.append(nodes)
            n.points.append(sorted(_core_centre(items[k][0]) for k in ks if items[k][0].kind == "pad"))
        return n


def _padded(rows, pad):
    """Lists of ints as an int matrix, short rows padded with `pad` (at least one column)."""
    width = max([len(r) for r in rows] + [1])
    out = np.full((len(rows), width), pad, dtype=np.int64)
    for k, r in enumerate(rows):
        out[k, :len(r)] = r
    return out


def _copper_gap(a, b):
    """The gap between two copper items: the distance between their cores less both radii (0 if they touch)."""
    if a.core_kind == "polygon":
        a, b = b, a
    if a.core_kind == "polygon":
        pts = a.core
        d = min(core_distance("segment", (p, q), b.core_kind, b.core) for p, q in zip(pts, pts[1:] + pts[:1]))
    else:
        d = core_distance(a.core_kind, a.core, b.core_kind, b.core)
    return max(d - a.radius - b.radius, 0.0)


def _core_centre(item):
    """A representative point of an item's copper (its core's centre), for the spanning tree's distances."""
    if item.core_kind == "point":
        return tuple(item.core)
    pts = item.core
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))

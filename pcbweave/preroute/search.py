"""A small maze search for one net: from a pad to a goal (another pad, a via, a point), on a fixed sequence of layers,
with straight runs at multiples of 45 degrees and a via at each layer change.

How it works, in plain words:
- A fine square grid is laid over the area around the two ends, with the START point exactly on a cell centre.
- For each layer the search may use, a cell is OPEN when a track of this net and width, centred on the cell's centre,
  keeps every clearance with SLACK to spare (the geometry kernel's margin field, pcbweave.geometry.raster). SLACK is
  half a cell diagonal: the margin of a track changes by at most the distance it moves, so a straight move between
  two open neighbouring cells (sideways or diagonal) is legal along its whole length.
- A* search (Dijkstra with a distance-to-goal estimate) walks from open cell to open cell in 8 directions. A move
  costs its length; each 45-degree turn adds BEND_COST, so straight runs win ties and the result has few corners.
- A layer change is a via, allowed where the kernel says a via of the net's type is legal (planning rules: not in a
  pad, not in paste, clear of the edge strip) and costing VIA_COST. Layers are used in the order given, never going
  back. Two vias of one run keep the technology's hole-to-hole distance apart, measured centre to centre (the kernel
  does not see the run's own vias). A cell reached on one layer and heading keeps only its cheapest run's last via,
  so a dearer run whose next via would have fitted can be missed: never an illegal one taken.
- The goal is reached when the track's centre lies inside the goal's copper (a pad or a via) on a layer it has.
  The last leg then runs straight to the goal's centre when that leg is legal (inside a pad it always touches the
  same copper), so the track ends where a router expects it.

Everything is deterministic: same input, same path (ties are broken by insertion order).
The search looks inside a window around the ends first, then a wider one (SEARCH_MARGINS), and gives up after
that: a pre-route that needs a long detour is a sign that the intent or the placement is wrong.
"""
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

import numpy as np

from ..geometry.kernel import GEOM_EPS
from ..geometry.primitives import points_core
from ..geometry.raster import Grid, margin_field
from ..snapshot import r6

# mm: the grid pitch of the search (chosen, to be tuned: a third of the narrowest class clearance of the first
# board's technology (0.15 mm); its SLACK, half a diagonal = 0.035 mm, is what a found path gives away to the exact
# rule, and halving it makes each search about four times slower)
STEP = 0.05
# mm: windows tried in turn around the two ends' bounding box (chosen: 3 mm holds every local link of the first board; 10 mm
# allows a detour around a part or a slot's end; beyond that the intent is questioned rather than searched)
SEARCH_MARGINS = (3.0, 10.0)
# mm of length that one 45-degree turn costs (chosen, to be tuned: small against any real detour, large enough that
# of two paths of equal length the one with fewer corners wins)
BEND_COST = 0.1
# mm of length that one via costs, times the via type's relative_cost (chosen, to be tuned: a via blocks every layer
# it spans, so a few mm of track on one layer are preferred to it)
VIA_COST = 3.0
# with a cost field (a pair's coupling, a price near protected pads) moves cost up to a few times their length, so the
# plain distance estimate is loose and the search floods its window. The estimate is then multiplied by this, which
# finds a path at most this many times dearer than the cheapest, in a fraction of the time (chosen, to be tuned: on
# the synthetic QFN board's coupled pair, 1 took 31 s, 1.5 took 9 s, 2 took 0.4 s and gave the cheapest pair)
COST_HEURISTIC_WEIGHT = 2.0
# the 8 directions as (row step, column step), turning by 45 degrees from one to the next; NO_DIR: a state that has
# not moved yet (at the start or just after a via), from which any direction is free of a turn cost
DIRS = ((0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1))
NO_DIR = len(DIRS)
SQRT2 = math.sqrt(2.0)


@dataclass
class Goal:
    """Where a search may end: the copper of a pad or via (`core_kind`, `core` grown by `radius`, as the kernel
    describes items) on `layers`; `centre` is where the track should end, reached by a last straight leg."""
    layers: frozenset
    core_kind: str
    core: object
    radius: float
    centre: tuple
    name: tuple = ()          # what it is, for the caller: ("pad", (ref, index)) or ("via", ...) or ("point", ...)

    def box(self):
        pts = [self.core] if self.core_kind == "point" else list(self.core)
        r = self.radius
        return (min(p[0] for p in pts) - r, min(p[1] for p in pts) - r,
                max(p[0] for p in pts) + r, max(p[1] for p in pts) + r)


@dataclass
class Route:
    """A found path: `tracks` [(layer, [points])], `vias` [(x, y)] at the layer changes, the layer index it ends
    on, and the goal reached."""
    tracks: list
    vias: list
    end_layer: int
    goal: Goal


def pad_goal(kernel, ref, index):
    """The goal "inside the copper of pad `index` of part `ref`"."""
    it = kernel.board.pad_items[(ref, index)]
    q = kernel.board.snapshot["parts"][ref]["pads"][index]
    return Goal(it.layers, it.core_kind, it.core, it.radius, (q["x"], q["y"]), ("pad", (ref, index)))


def via_goal(kernel, at, via_type, name):
    """The goal "inside the copper of a via of this type at `at`" (e.g. an access site that serves the end pad)."""
    r, _, span, _ = kernel.board.via_geometry(via_type)
    return Goal(frozenset(span), "point", (float(at[0]), float(at[1])), r, (float(at[0]), float(at[1])), name)


def _grid(start, box, step):
    """A grid of pitch `step` covering box with `start` exactly on a cell centre; returns it and the start cell."""
    sx, sy = start
    j0 = max(0, math.ceil((sx - box[0]) / step - 0.5))
    i0 = max(0, math.ceil((sy - box[1]) / step - 0.5))
    j1 = max(0, math.ceil((box[2] - sx) / step - 0.5))
    i1 = max(0, math.ceil((box[3] - sy) / step - 0.5))
    origin = (sx - (j0 + 0.5) * step, sy - (i0 + 0.5) * step)
    return Grid(origin, step, (i0 + i1 + 1, j0 + j1 + 1)), (i0, j0)


def _octile_to_box(X, Y, box):
    dx = np.maximum(np.maximum(box[0] - X, X - box[2]), 0.0)
    dy = np.maximum(np.maximum(box[1] - Y, Y - box[3]), 0.0)
    return np.maximum(dx, dy) + (SQRT2 - 1.0) * np.minimum(dx, dy)


def _simplify(points):
    """Drop the middle point of every three in a straight line (moves on the grid are 45-degree multiples)."""
    out = [points[0]]
    for k in range(1, len(points) - 1):
        a, b, c = out[-1], points[k], points[k + 1]
        if abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) > GEOM_EPS:
            out.append(b)
    out.append(points[-1])
    return out


def search(kernel, net, layers, start, goals, width, via_type, start_layer=0, final_layer=None, cost=None,
           margins=SEARCH_MARGINS, step=STEP, weights=None):
    """Find a path for `net` from point `start` (on layers[start_layer]) to any of `goals`.

    layers: the layer names in the order the path may use them; final_layer: the index it must end on (None: any).
    width: track width; via_type: the technology via type of a layer change. cost: optional function
    (layer name, grid, X, Y) -> array of factors >= 1 on the length of a move into each cell (a pair's coupling).
    weights: optional factor >= 1 per entry of `layers` on the length of every move on it (a path's access layers);
    unlike `cost` it leaves the distance estimate a true lower bound, so the cheapest path is still the one found.
    Returns a Route, or None when no window of `margins` holds a path."""
    box0 = [start[0], start[1], start[0], start[1]]
    for g in goals:
        b = g.box()
        box0 = [min(box0[0], b[0]), min(box0[1], b[1]), max(box0[2], b[2]), max(box0[3], b[3])]
    ext = kernel.board.extent
    for m in margins:
        box = (max(box0[0] - m, ext[0]), max(box0[1] - m, ext[1]), min(box0[2] + m, ext[2]), min(box0[3] + m, ext[3]))
        found = _search_in(kernel, net, layers, start, goals, width, via_type, start_layer, final_layer, cost, box, step,
                           weights)
        if found is not None:
            return found
    return None


def _search_in(kernel, net, layers, start, goals, width, via_type, start_layer, final_layer, cost, box, step,
               weights=None):
    grid, (si, sj) = _grid(start, box, step)
    rows, cols = grid.shape
    X, Y = np.meshgrid(grid.xs(), grid.ys())
    slack = step * SQRT2 / 2.0
    nl = len(layers)
    fields = {}
    for name in set(layers[start_layer:]):
        fields[name] = margin_field(kernel, name, grid, net, width, beyond=slack) >= slack - GEOM_EPS
    ok = [fields[layers[li]] if li >= start_layer else None for li in range(nl)]
    for li in range(start_layer, nl):
        ok[li] = ok[li].copy()
    ok[start_layer][si, sj] = True          # the start is the pad's own centre: the move out of it is verified after
    vt = kernel.rules.via_type(via_type)
    via_cost = VIA_COST * vt["relative_cost"]
    ends = [[g for g in goals if layers[li] in g.layers and (final_layer is None or li == final_layer)]
            for li in range(nl)]
    goal_mask, heur = [None] * nl, [None] * nl
    for li in range(start_layer, nl):
        m = np.zeros(grid.shape, dtype=bool)
        for g in ends[li]:
            m |= points_core(X, Y, g.core_kind, g.core) <= g.radius
        goal_mask[li] = m & ok[li]
        # the estimate never exceeds the true cost: the straight 45-degree distance to a goal on this layer or a
        # later one, plus one via per layer change needed to get there (inf: no goal can be reached from here)
        h = np.full(grid.shape, np.inf)
        for k in range(li, nl):
            for g in ends[k]:
                h = np.minimum(h, _octile_to_box(X, Y, g.box()) + (k - li) * via_cost)
        heur[li] = h if cost is None else h * COST_HEURISTIC_WEIGHT
    mult = [None] * nl
    if cost is not None:
        for li in range(start_layer, nl):
            mult[li] = cost(layers[li], grid, X, Y)
    # centre to centre between two vias of this run: their holes keep the technology's hole-to-hole distance
    spacing = vt["drill"] + kernel.rules.hole_to_hole
    via_ok = {}
    start_state = (start_layer, NO_DIR, si, sj)
    g_cost = {start_state: 0.0}
    parent = {start_state: None}
    last_via = {start_state: None}        # where the run to each state last changed layer (None: not yet)
    heap = [(float(heur[start_layer][si, sj]), 0, 0.0, start_state)]
    count = 1
    while heap:
        _, _, gs, state = heapq.heappop(heap)
        if gs > g_cost[state] + GEOM_EPS:
            continue                                   # a stale entry: a cheaper way here was found later
        li, d, i, j = state
        if goal_mask[li][i, j] and state != start_state:
            return _route(kernel, net, layers, start, grid, parent, state, goals, width)
        okl = ok[li]
        for nd, (di, dj) in enumerate(DIRS):
            ni, nj = i + di, j + dj
            if not (0 <= ni < rows and 0 <= nj < cols) or not okl[ni, nj]:
                continue
            length = step * (SQRT2 if di and dj else 1.0) * (weights[li] if weights else 1.0)
            if mult[li] is not None:
                length *= mult[li][ni, nj]
            turns = 0 if d == NO_DIR else min((nd - d) % 8, (d - nd) % 8)
            ns = (li, nd, ni, nj)
            ng = gs + length + BEND_COST * turns
            h = heur[li][ni, nj]
            if h < math.inf and ng < g_cost.get(ns, math.inf) - GEOM_EPS:
                g_cost[ns], parent[ns], last_via[ns] = ng, state, last_via[state]
                heapq.heappush(heap, (ng + h, count, ng, ns))
                count += 1
        if li + 1 < nl and ok[li + 1][i, j]:
            here = grid.centre(i, j)
            prev = last_via[state]
            if (i, j) not in via_ok:
                via_ok[(i, j)] = kernel.via(here, via_type, net).legal
            if via_ok[(i, j)] and (prev is None or math.dist(prev, here) >= spacing - GEOM_EPS):
                ns = (li + 1, NO_DIR, i, j)
                ng = gs + via_cost
                h = heur[li + 1][i, j]
                if h < math.inf and ng < g_cost.get(ns, math.inf) - GEOM_EPS:
                    g_cost[ns], parent[ns], last_via[ns] = ng, state, here
                    heapq.heappush(heap, (ng + h, count, ng, ns))
                    count += 1
    return None


def _route(kernel, net, layers, start, grid, parent, state, goals, width):
    """The path that ends in `state`, as tracks per layer (straight runs merged) and vias at the layer changes."""
    chain = []
    while state is not None:
        chain.append(state)
        state = parent[state]
    chain.reverse()
    tracks, vias = [], []
    pts, cur = [], chain[0][0]
    for k, (li, _, i, j) in enumerate(chain):
        p = tuple(start) if k == 0 else grid.centre(i, j)
        p = (r6(p[0]), r6(p[1]))
        if li != cur:
            tracks.append((layers[cur], pts))
            vias.append(pts[-1])
            pts, cur = [pts[-1]], li
            continue
        pts.append(p)
    end = pts[-1]
    goal = next(g for g in goals if layers[cur] in g.layers
                and points_core(np.array(end[0]), np.array(end[1]), g.core_kind, g.core) <= g.radius + GEOM_EPS)
    c = (r6(goal.centre[0]), r6(goal.centre[1]))
    if c != end and kernel.track(end, c, width, layers[cur], net).legal:
        pts.append(c)
    tracks.append((layers[cur], pts))
    tracks = [(lay, _simplify(p)) for lay, p in tracks if len(p) > 1]
    return Route(tracks, vias, cur, goal)

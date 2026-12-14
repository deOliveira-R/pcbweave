"""The arrangement search: every slicing floor plan of the zoned islands, pruned by branch and bound.

**Slicing.** A face's free area (its bounding rectangle) is cut in two by a straight line, each side again, until each
piece holds one island. A plan is a tree of such cuts. Each cut is "V" (a vertical line: left | right) or "H" (a
horizontal line: top / bottom). The search tries, for every piece, every way of splitting its islands in two ordered
groups and both directions. Trees that differ only by grouping (A | (B | C) and (A | B) | C) are both tried: the
place of each line depends on the groups it separates (see below), so they give different lines.

**Where a cut goes.** Not at a fixed ratio of length but by area: running sums of the room each cell leaves for
parts (masks.FaceRaster.room) give, for every position of the line, how much room each side gets. A position is
allowed when each side gets at least its islands' need and when no fixed part of an island on one side lies on
the other side (fixed parts pin their islands). Among the allowed positions the line takes a few places: where
the room is shared in proportion to the needs (every zone the same share of slack), and settings.CUT_LINES places
from the first to the last allowed position (at the ends one side is at its need, or as near as fixed parts allow,
the free room going to the other side), evenly spaced in the room they give the first side. So the slack can go where
it costs least: a dense column beside a roomy one, or anything between. The relaxed run (no needs) takes the shared
line only.

**A piece becomes a zone.** The piece's cells where a zone may lie are reduced to one simple outline (shapes.clean):
the piece holding the island's fixed parts, else the largest. Its usable area is what the placer could use there
(pcbweave.geometry.standing): the cells some free part of the island covers standing wholly on free cells of the zone,
less the placer's zone margin. The zone is then checked: its usable area must hold the island's demand at its target
fill, every free part must stand somewhere in it, it may not be a strip (settings.MAX_ZONE_ASPECT), and each of its
fixed parts' centres must lie on it.

**Score** (lower is better), from settings' weights:
- wire: for each net, the half-perimeter of the box around its ends, times the net's weight (inputs.py). A fixed
  part's end is its pad. A zone's end is a box round the centre of its usable area, as long as the stretch its pins of
  that net are expected to cover: the placer spreads an island over the zone it is given (its **extent**: the sides
  of the zone's bounding box; settings.SPREAD gives the measurements), and k pins spread uniformly over a length
  cover (k - 1) / (k + 1) of it, scaled by settings.SPREAD (connected parts stay closer than uniform). One pin is a
  point at the centre. So a net with several pins in one zone is counted too: an island torn along a long or
  oversized zone pays for it in its own nets;
- separation: how much each dirty-fragile pair of board.toml [[separation]] comes closer than its range;
- overflow: demand above target fill, only in the relaxed search run when nothing fits (then reported infeasible).

**Bound.** For a partial plan each island not yet a zone lies somewhere in its piece, its zone at least its need in
area (strict run), so its extent along one axis is at least its need over the piece's other side. Each net's
half-perimeter is then at least the spread that the pieces' extents force: a pending end reaches at least half its
least stretch beyond the piece's near side, and its own stretch is a span by itself. Separation is counted only
between finished zones. These are true lower bounds, so a branch whose bound is not below the best plan found
cannot hold a better one and is skipped. A side of a cut that holds one island becomes its zone at once (a zone is
fixed by its piece), so the bound sees its true centre and extent. Children are tried best bound first.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from . import settings
from .masks import FaceRaster
from ..geometry import standing
from ..geometry.raster import label_regions
from ..snapshot import FACES
from .shapes import clean

DIRECTIONS = ("V", "H")


@dataclass
class Leaf:
    island: str
    face: str
    rect: tuple            # (r0, r1, c0, c1) cells of its piece
    cells: np.ndarray      # bool, the piece's shape: the zone's cells
    area: float            # mm2 usable (zones.json "area")
    demand: float          # mm2: free parts' courtyards + their reserved sites + escape bands
    overflow: float        # mm2 of demand above target fill (0 when it fits)
    centre: tuple          # (x, y): centre of its usable area
    box: tuple             # (x0, y0, x1, y1) of its cells
    extent: tuple          # (dx, dy) mm: its bounding box's sides, over which its parts spread


def pin_spread(pins):
    """Share of a zone's extent that a net's pins in it cover: k points spread uniformly over a length span
    (k - 1) / (k + 1) of it on average, scaled by settings.SPREAD."""
    return settings.SPREAD * (pins - 1) / (pins + 1)


def box_gap(a, b):
    return math.hypot(max(0.0, a[0] - b[2], b[0] - a[2]), max(0.0, a[1] - b[3], b[1] - a[3]))


def make_leaf(R, it, rect, cells, margin):
    """The zone of island `it` on `cells` (bool, within rect (r0, r1, c0, c1) of face raster R), and the reasons it
    is not admissible besides its fill (empty when it is): no usable area, a bounding box longer than
    settings.MAX_ZONE_ASPECT times its width (a strip puts the island's parts in a row), a free part that stands
    nowhere in it, a fixed part's centre off its cells. The search refuses such a zone; judging a given plan
    (floorplan.score) reports them. Its overflow says whether it holds its demand at the target fill.
    margin: the placer's zone margin (its courtyards keep this far inside the zone's line): the cells whose centre
    lies nearer the line than that are no room."""
    r0, r1, c0, c1 = rect
    why = []
    g = R.grid.cell
    free = cells & R.free[r0:r1, c0:c1]
    depth = math.ceil(margin / g - 0.5)            # layers of cells whose centres lie within the margin of the line
    if depth > 0:
        free &= standing.windows(np.pad(cells, depth), 2 * depth + 1, 2 * depth + 1)[:cells.shape[0], :cells.shape[1]] \
            == (2 * depth + 1) ** 2
    usable, lost = standing.stand(free, it.windows)
    a = float(usable.sum()) * g * g
    if a <= settings.AREA_EPS:
        return None, ["no usable area"]
    for x, y in it.anchors:
        i, j = R.grid.cell_of(x, y)
        if not (r0 <= i < r1 and c0 <= j < c1 and cells[i - r0, j - c0]):
            why.append("fixed part off its zone")
            break
    ii, jj = np.nonzero(cells)
    box = (R.x_at(c0 + jj.min()), R.y_at(r0 + ii.min()), R.x_at(c0 + jj.max() + 1), R.y_at(r0 + ii.max() + 1))
    if max(box[2] - box[0], box[3] - box[1]) > settings.MAX_ZONE_ASPECT * min(box[2] - box[0], box[3] - box[1]):
        why.append("a strip: longer than %g times its width" % settings.MAX_ZONE_ASPECT)
    if lost:
        why.append("a part does not fit the zone's shape")
    demand = it.parts_area + it.reserved + it.band
    overflow = max(0.0, demand - it.target * a)
    ui, uj = np.nonzero(usable)
    cx = float(R.grid.xs()[c0 + uj].mean())
    cy = float(R.grid.ys()[r0 + ui].mean())
    return Leaf(it.name, R.face, rect, cells, a, demand, overflow, (cx, cy), box,
                (box[2] - box[0], box[3] - box[1])), why


class Scorer:
    """The score of a plan, finished or partial. Each island's end is given as a **reach**: (ux, uy, lx, ly, hx,
    hy): on a net whose pins in that island cover f of its extent (pin_spread), its pins reach up to at least
    u + f * h and down to at most l - f * h, and they span 2 * f * h by themselves. A zone: u = l = its centre, h =
    half its extent (exact). An island still in a piece: u = the piece's low side, l = its high side, h = half the
    least extent of its zone (a lower bound)."""

    def __init__(self, problem, relaxed=False):
        self.p = problem
        self.nets = problem.nets
        self.relaxed = relaxed
        self.index = {n: k for k, n in enumerate(problem.zoned)}
        inc = [(k, self.index[i], pin_spread(c)) for k, n in enumerate(self.nets) for i, c in zip(n.islands, n.pins)]
        self.inc_net = np.array([e[0] for e in inc], np.int64)
        self.inc_island = np.array([e[1] for e in inc], np.int64)
        self.inc_spread = np.array([e[2] for e in inc])
        self.starts = np.flatnonzero(np.diff(self.inc_net, prepend=-1))       # every net has an island
        self.weight = np.array([n.weight for n in self.nets])
        # the fixed pads' own reach (none: no bound)
        self.fixed_hi = np.full((len(self.nets), 2), -math.inf)
        self.fixed_lo = np.full((len(self.nets), 2), math.inf)
        for k, n in enumerate(self.nets):
            if len(n.points):
                self.fixed_lo[k], self.fixed_hi[k] = n.points.min(0), n.points.max(0)

    def least_extent(self, island, piece):
        """A lower bound of the extent of the island's zone cut from piece (x0, y0, x1, y1): its area is at least its
        need (strict run) and at most dx * dy, with dy at most the piece's height, so dx is at least need / the
        piece's height, and likewise dy."""
        if self.relaxed:
            return 0.0, 0.0
        need = self.p.islands[island].need
        return need / (piece[3] - piece[1]), need / (piece[2] - piece[0])

    def terms(self, ends, gaps, done, per_net=None):
        """Score terms. ends: island -> its reach (see the class); gaps: island -> box for separation (a zone's cells,
        or its piece); done: islands already zones. per_net: a list to receive (net, wire) per net."""
        nets = np.zeros(len(self.nets))
        if len(self.nets):
            reach = np.array([ends[i] for i in self.p.zoned])[self.inc_island]        # (incidences, 6)
            stretch = self.inc_spread[:, None] * reach[:, 4:6]
            up = np.maximum(np.maximum.reduceat(reach[:, 0:2] + stretch, self.starts), self.fixed_hi)
            down = np.minimum(np.minimum.reduceat(reach[:, 2:4] - stretch, self.starts), self.fixed_lo)
            own = np.maximum.reduceat(2.0 * stretch, self.starts)
            nets = self.weight * np.maximum(np.maximum(up - down, own), 0.0).sum(1)
        if per_net is not None:
            per_net.extend(zip((n.name for n in self.nets), nets.tolist()))
        sep = 0.0
        for d, f, rng in self.p.separation:
            a, b = self._sep_boxes(d, gaps, done), self._sep_boxes(f, gaps, done)
            if a and b:
                sep += max(0.0, rng - min(box_gap(x, y) for x in a for y in b))
        return {"wire": float(nets.sum()), "separation": sep}

    def _sep_boxes(self, island, gaps, done):
        if island in done:
            return [gaps[island]]
        if island in gaps:            # a zone not cut yet: no lower bound beyond 0
            return None
        return self.p.islands[island].pins or None

    @staticmethod
    def total(t, overflow):
        return t["wire"] + settings.SEPARATION_WEIGHT * t["separation"] + settings.OVERFLOW_WEIGHT * overflow


class Search:
    """One branch-and-bound run. relaxed: cuts ignore the needs and zones may be over-full (scored by overflow):
    the best effort when no arrangement fits."""

    def __init__(self, problem, rasters, relaxed=False, budget=settings.NODE_BUDGET):
        self.p, self.rasters, self.relaxed, self.budget = problem, rasters, relaxed, budget
        self.scorer = Scorer(problem, relaxed)
        self.leaf_cache = {}
        self.label_cache = {}         # (face, rect) -> labels of the piece's free cells, shared by its islands
        self.cut_cache = {}           # task -> (its cuts, the reasons of the refused ones)
        self.pruned = {}
        self.nodes = 0
        self.best = None              # (score, leaves, terms)
        self.exhausted = False
        self.pins = {}
        for f, r in rasters.items():
            if r.root is None:
                continue
            rx0, rx1 = r.x_at(r.root[2]), r.x_at(r.root[3])
            ry0, ry1 = r.y_at(r.root[0]), r.y_at(r.root[1])
            for n in problem.zoned:
                it = problem.islands[n]
                if it.face == f:      # pins kept within the face's free area (the cut search never reaches beyond)
                    self.pins[n] = [(max(b[0], rx0), max(b[1], ry0), min(b[2], rx1), min(b[3], ry1)) for b in it.pins]

    def _prune(self, why):
        self.pruned[why] = self.pruned.get(why, 0) + 1

    # ---------------------------------------------------------------------------------------------------- leaf
    def leaf(self, face, rect, island):
        key = (face, rect, island)
        if key not in self.leaf_cache:
            self.leaf_cache[key] = self._leaf(face, rect, island)
        return self.leaf_cache[key]

    def _leaf(self, face, rect, island):
        R, it = self.rasters[face], self.p.islands[island]
        r0, r1, c0, c1 = rect
        may, area = R.may[r0:r1, c0:c1], R.room[r0:r1, c0:c1]
        anchors = []
        for x, y in it.anchors:
            i, j = R.grid.cell_of(x, y)
            if not (r0 <= i < r1 and c0 <= j < c1):
                return "anchor outside its piece"
            anchors.append((i - r0, j - c0))

        def keep(lab):
            if anchors:
                ids = {int(lab[a]) for a in anchors}
                return ids.pop() if len(ids) == 1 and 0 not in ids else 0
            if lab.max() == 0:
                return 0
            sums = np.bincount(lab.ravel(), weights=area.ravel())
            sums[0] = -1.0
            return int(np.argmax(sums))
        lkey = (face, rect)
        if lkey not in self.label_cache:
            self.label_cache[lkey] = label_regions(may)
        cells = clean(may, keep, self.label_cache[lkey])
        if not cells.any():
            return "fixed part off its zone" if anchors else "no free cell"
        lf, why = make_leaf(R, it, rect, cells, self.p.zone_margin)
        if why:
            return why[0]
        if lf.overflow > settings.AREA_EPS and not self.relaxed:
            return "over target fill"
        return lf

    # ---------------------------------------------------------------------------------------------------- cuts
    def cuts(self, task):
        """Every allowed cut of a piece: (direction, left/top task, right/bottom task). A piece's cuts depend on the
        piece alone: they are worked out once and the reasons for the refused ones counted at every visit."""
        if task not in self.cut_cache:
            islands = task[2]
            n = len(islands)
            out, why = [], []
            for mask in range(1, (1 << n) - 1):
                L = tuple(islands[k] for k in range(n) if mask >> k & 1)
                Rt = tuple(islands[k] for k in range(n) if not mask >> k & 1)
                for d in DIRECTIONS:
                    c = self.cut(task, L, Rt, d)
                    if isinstance(c, str):
                        why.append(c)
                    else:
                        out.extend(c)
            self.cut_cache[task] = (out, why)
        out, why = self.cut_cache[task]
        for w in why:
            self._prune(w)
        return out

    def cut(self, task, L, Rt, d):
        """The cuts of a piece in direction d with islands L left/top and Rt right/bottom, one per line position (see
        "Where a cut goes"; the same line once): [(d, left task, right task)], or why there is none."""
        face, rect, islands = task
        R = self.rasters[face]
        r0, r1, c0, c1 = rect
        nl, nr = sum(self.p.islands[i].need for i in L), sum(self.p.islands[i].need for i in Rt)
        if d == "V":
            lo_edge, size, origin = c0, c1 - c0, R.grid.origin[0]
            hi_l = max((b[2] for i in L for b in self.pins[i]), default=None)
            lo_r = min((b[0] for i in Rt for b in self.pins[i]), default=None)
        else:
            lo_edge, size, origin = r0, r1 - r0, R.grid.origin[1]
            hi_l = max((b[3] for i in L for b in self.pins[i]), default=None)
            lo_r = min((b[1] for i in Rt for b in self.pins[i]), default=None)
        if size < 2:
            return "piece too small to cut"
        cell = R.grid.cell
        k = np.arange(1, size)        # the line after the first k cells
        ok = np.ones(size - 1, bool)
        if hi_l is not None:          # left/top pins must end before the line
            ok &= origin + (lo_edge + k) * cell >= hi_l - settings.AREA_EPS
        if lo_r is not None:          # right/bottom pins must start after it
            ok &= origin + (lo_edge + k) * cell <= lo_r + settings.AREA_EPS
        if not ok.any():
            return "fixed parts on both sides of every cut"
        run = R.profile(rect, d)[:-1]
        total = R.room_of(rect)
        if not self.relaxed:
            ok &= (run >= nl - settings.AREA_EPS) & (total - run >= nr - settings.AREA_EPS)
            if not ok.any():
                return "no cut gives both sides their need"
        cand = np.nonzero(ok)[0]
        share = total * nl / (nl + nr)
        picks = [int(k[cand[np.argmin(np.abs(run[cand] - share))]])]
        if not self.relaxed:          # without needs, a side "at its need" means nothing
            lines = np.linspace(run[cand[0]], run[cand[-1]], settings.CUT_LINES)
            picks += [int(k[cand[np.argmin(np.abs(run[cand] - room))]]) for room in lines]
        out = []
        for pick in dict.fromkeys(picks):
            if d == "V":
                a, b = (r0, r1, c0, c0 + pick), (r0, r1, c0 + pick, c1)
            else:
                a, b = (r0, r0 + pick, c0, c1), (r0 + pick, r1, c0, c1)
            out.append((d, (face, a, L), (face, b, Rt)))
        return out

    # ---------------------------------------------------------------------------------------------- the search
    def _boxes(self, pending, leaves):
        ends, gaps = {}, {}
        for i, lf in leaves.items():
            ends[i] = lf.centre + lf.centre + (lf.extent[0] / 2, lf.extent[1] / 2)
            gaps[i] = lf.box
        for face, rect, islands in pending:
            R = self.rasters[face]
            b = (R.x_at(rect[2]), R.y_at(rect[0]), R.x_at(rect[3]), R.y_at(rect[1]))
            for i in islands:
                dx, dy = self.scorer.least_extent(i, b)
                ends[i] = (b[0], b[1], b[2], b[3], dx / 2, dy / 2)
                gaps[i] = b
        return ends, gaps

    def bound(self, pending, leaves):
        ends, gaps = self._boxes(pending, leaves)
        t = self.scorer.terms(ends, gaps, leaves)
        return self.scorer.total(t, sum(lf.overflow for lf in leaves.values())), t

    def run(self, tasks):
        self._dfs(tuple(tasks), {})
        self.exhausted = self.nodes < self.budget
        return self.best

    def _dfs(self, pending, leaves):
        if self.nodes >= self.budget:
            return
        self.nodes += 1
        if not pending:
            score, t = self.bound(pending, leaves)
            if self.best is None or score < self.best[0]:
                self.best = (score, dict(leaves), t)
            return
        task, rest = pending[-1], pending[:-1]
        face, rect, islands = task
        if len(islands) == 1:
            lf = self.leaf(face, rect, islands[0])
            if isinstance(lf, str):
                self._prune(lf)
                return
            leaves = dict(leaves)
            leaves[islands[0]] = lf
            if self.best is not None and self.bound(rest, leaves)[0] >= self.best[0]:
                self._prune("bound")
                return
            self._dfs(rest, leaves)
            return
        children = []
        for order, (d, a, b) in enumerate(self.cuts(task)):
            nxt, got = list(rest), dict(leaves)
            for t in (a, b):          # a side holding one island is its zone already: settled now, for a tighter bound
                if len(t[2]) > 1:
                    nxt.append(t)
                    continue
                lf = self.leaf(t[0], t[1], t[2][0])
                if isinstance(lf, str):
                    self._prune(lf)
                    break
                got[t[2][0]] = lf
            else:
                children.append((self.bound(nxt, got)[0], order, tuple(nxt), got))
        children.sort(key=lambda c: (c[0], c[1]))
        for bnd, _, nxt, got in children:
            if self.best is not None and bnd >= self.best[0]:
                self._prune("bound")
                break
            self._dfs(nxt, got)


def rasters_for(problem):
    """One FaceRaster per face (on the placer's grid, shared by both faces)."""
    return {f: FaceRaster(problem, f) for f in FACES}

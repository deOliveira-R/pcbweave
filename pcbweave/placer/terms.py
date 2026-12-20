"""The energy's cost terms. Each keeps its own cache and updates it move by move:

- refresh(b): recompute from scratch;
- total(b): the term's energy (weight included);
- delta(b, moves, ctx, dE): add the energy change of `moves` ({part: (x, y, rot)}) to dE; returns (dE, cache);
- commit(b, cache): accept the move.

ctx holds what several terms share: the moved parts' new pad positions ("pads") and boxes ("boxes").
The legality penalties (overlap, forbidden ground, reserved sites) are not weighted terms: the Board keeps them, under
the rising weight lam. Reservations (below) computes the reserved-site part of them, with the same move-by-move
protocol, in mm^2 (the Board multiplies by lam).
"""
from __future__ import annotations

import bisect
import math

from .geometry import box_gap, disc_box_area, mst_edges, mst_length, overlap, segments_cross


class Wirelength:
    """Airwires: each net's minimum spanning tree over its pads (45-degree length), times the net's weight."""
    name = "wirelength"

    def __init__(self, b):
        self.length = []

    def net_length(self, b, n, override=None):
        pts = []
        for i, q in b.nets[n][2]:
            pp = override.get(i) if override else None
            pts.append((pp or b.padpos[i])[q])
        return mst_length(pts)

    def refresh(self, b):
        self.length = [self.net_length(b, n) for n in range(len(b.nets))]

    def total(self, b, weights=None):
        if weights is not None:
            return sum(w * l for w, l in zip(weights, self.length))
        return sum(w * l for (_, w, _), l in zip(b.nets, self.length))

    def delta(self, b, moves, ctx, dE):
        nets = set()
        for i in moves:
            nets.update(b.nets_of[i])
        new = {}
        for n in nets:
            l = self.net_length(b, n, ctx["pads"])
            new[n] = l
            dE += b.nets[n][1] * (l - self.length[n])
        return dE, new

    def commit(self, b, cache):
        for n, l in cache.items():
            self.length[n] = l


# mm of airwire that one pair of crossing airwires is worth (measured: airwire length + 2 mm a crossing ranks
# placements of one board by their routed cost better than length or crossings alone, and 2 was the charge chosen on
# every ten of eleven boards for the eleventh: docs/ROUTER_NOTES.md, order and the price of an ideal board)
CROSSING_CHARGE = 2.0


class Crossings:
    """Pairs of airwires of two nets that cross: each is a place where one of the two wires must change layer or go
    round. An airwire is an edge of its net's minimum spanning tree (as `Wirelength`). Weight 0 (the default): the
    term is off and does no work."""
    name = "crossings"

    def __init__(self, b):
        self.weight = 0.0
        self.segs = []          # per net: [(box, p, q)], its airwires
        self.count = 0          # crossing pairs on the board
        self.tests = 0          # pairs of airwires compared (the work done, for the tests)

    def net_segments(self, b, n, override=None):
        pts = []
        for i, q in b.nets[n][2]:
            pp = override.get(i) if override else None
            pts.append((pp or b.padpos[i])[q])
        out = []
        for a, c in mst_edges(pts):
            p, q = pts[a], pts[c]
            if p != q:
                out.append(((min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])), p, q))
        return out

    def pairs(self, mine, others):
        """Crossing pairs between the airwires `mine` and the airwires of each list of `others`."""
        count = 0
        for ba, pa, qa in mine:
            for segs in others:
                for bc, pc, qc in segs:
                    self.tests += 1
                    if ba[2] < bc[0] or bc[2] < ba[0] or ba[3] < bc[1] or bc[3] < ba[1]:
                        continue
                    if segments_cross(pa, qa, pc, qc):
                        count += 1
        return count

    def among(self, segs):
        """Crossing pairs among the nets whose airwires `segs` lists, one list a net."""
        return sum(self.pairs(segs[k], segs[k + 1:]) for k in range(len(segs)))

    def counted(self, b):
        """The board's crossing pairs, counted from nothing."""
        return self.among([self.net_segments(b, n) for n in range(len(b.nets))])

    def refresh(self, b):
        if self.weight:
            self.segs = [self.net_segments(b, n) for n in range(len(b.nets))]
            self.count = self.among(self.segs)

    def total(self, b):
        return self.weight * CROSSING_CHARGE * self.count

    def delta(self, b, moves, ctx, dE):
        if not self.weight:
            return dE, None
        nets = set()
        for i in moves:
            nets.update(b.nets_of[i])
        nets = sorted(nets)
        rest = [s for n, s in enumerate(self.segs) if n not in nets]
        old = [self.segs[n] for n in nets]
        new = [self.net_segments(b, n, ctx["pads"]) for n in nets]
        change = (self.among(new) + sum(self.pairs(s, rest) for s in new)
                  - self.among(old) - sum(self.pairs(s, rest) for s in old))
        return dE + self.weight * CROSSING_CHARGE * change, (nets, new, change)

    def commit(self, b, cache):
        if cache:
            nets, new, change = cache
            for n, s in zip(nets, new):
                self.segs[n] = s
            self.count += change


class Springs:
    """A part held at a pin (a decoupling cap at the pin it serves): weight x distance, pad to pad."""
    name = "springs"

    def __init__(self, b):
        self.length = []

    def spring_length(self, b, s, override=None):
        a, qa, c, qc, _ = b.springs[s]
        pa = (override.get(a) if override else None) or b.padpos[a]
        pc = (override.get(c) if override else None) or b.padpos[c]
        return math.hypot(pa[qa][0] - pc[qc][0], pa[qa][1] - pc[qc][1])

    def refresh(self, b):
        self.length = [self.spring_length(b, s) for s in range(len(b.springs))]

    def total(self, b):
        return sum(s[4] * l for s, l in zip(b.springs, self.length))

    def delta(self, b, moves, ctx, dE):
        springs = set()
        for i in moves:
            springs.update(b.springs_of[i])
        new = {}
        for s in springs:
            l = self.spring_length(b, s, ctx["pads"])
            new[s] = l
            dE += b.springs[s][4] * (l - self.length[s])
        return dE, new

    def commit(self, b, cache):
        for s, l in cache.items():
            self.length[s] = l


class Bands:
    """Groups as rubber bands: each group's free members (and its fixed pads, see the `pad_groups` rule) pay
    weight x half the perimeter of the box around them, so a group pays for spreading out. weight 0: off."""
    name = "bands"

    def __init__(self, b):
        self.weight = 0.0
        self.level = ""
        self.groups = []
        self.groups_of = [[] for _ in b.P]
        self.length = []

    def configure(self, b, weight, level):
        self.weight = weight
        self.level = level
        pins = {}
        for (ref, q), lab in b.pad_labels.items():
            p = b.prob["parts"][ref]
            px, py = p["geom"][str(p["rot"])]["pads"][q]
            pins.setdefault(lab, []).append((p["x"] + px, p["y"] + py))
        groups = {}
        for i in b.movable:
            lab = b.label(i, level)
            if lab:
                groups.setdefault(lab, []).append(i)
        self.groups = [(lab, mem, pins.get(lab, [])) for lab, mem in sorted(groups.items())
                       if len(mem) + len(pins.get(lab, [])) > 1]
        self.groups_of = [[] for _ in b.P]
        for g, (_, mem, _) in enumerate(self.groups):
            for i in mem:
                self.groups_of[i].append(g)

    def group_length(self, b, g, override=None):
        _, mem, fixed = self.groups[g]
        xs, ys = [p[0] for p in fixed], [p[1] for p in fixed]
        for i in mem:
            bx = (override.get(i) if override else None) or b.box(i)
            xs += (bx[0], bx[2])
            ys += (bx[1], bx[3])
        return (max(xs) - min(xs)) + (max(ys) - min(ys))

    def refresh(self, b):
        self.length = [self.group_length(b, g) for g in range(len(self.groups))]

    def total(self, b):
        return self.weight * sum(self.length)

    def delta(self, b, moves, ctx, dE):
        new = {}
        if not self.weight:
            return dE, new
        for g in {g for i in moves for g in self.groups_of[i]}:
            l = self.group_length(b, g, ctx["boxes"])
            new[g] = l
            dE += self.weight * (l - self.length[g])
        return dE, new

    def commit(self, b, cache):
        for g, l in cache.items():
            self.length[g] = l


class Separation:
    """Dirty and fragile parts repel (the `separation` rules): each pair closer than its range pays
    weight x (range - gap) per mm, courtyard to courtyard. weight 0: off."""
    name = "separation"

    def __init__(self, b):
        self.weight = 0.0
        self.pairs = {}
        self.of = [[] for _ in b.P]

    def configure(self, b, weight, rules):
        self.weight = weight
        rng = {}
        for r in rules:
            D = [i for i in b.movable if b.label(i, r["level"]) == r["dirty"]]
            fl = r.get("fragile_level", r["level"])
            F = [j for j in b.movable if b.label(j, fl) in r["fragile"]]
            for i in D:
                for j in F:
                    k = (min(i, j), max(i, j))
                    rng[k] = max(rng.get(k, 0.0), r["range"])
        self.pairs = rng
        self.of = [[] for _ in b.P]
        for (i, j), R in rng.items():
            self.of[i].append((j, R))
            self.of[j].append((i, R))

    def intrusion(self, b):
        """Intrusion summed over the pairs (mm); 0 = every pair keeps its range."""
        return sum(max(0.0, R - box_gap(b.box(i), b.box(j))) for (i, j), R in self.pairs.items())

    def refresh(self, b):
        pass                                  # computed from the boxes on demand

    def total(self, b):
        return self.weight * self.intrusion(b) if self.weight else 0.0

    def delta(self, b, moves, ctx, dE):
        if not self.weight:
            return dE, None
        nb = ctx["boxes"]
        ds = 0.0
        for i in moves:
            bi_new, bi_old = nb[i], b.box(i)
            for j, R in self.of[i]:
                if j in moves and j < i:        # a pair of moved parts counts once
                    continue
                bj_new = nb.get(j) or b.box(j)
                ds += max(0.0, R - box_gap(bi_new, bj_new)) - max(0.0, R - box_gap(bi_old, b.box(j)))
        dE += self.weight * ds
        return dE, None

    def commit(self, b, cache):
        pass


class WirePrices:
    """Congestion prices on wires: a grid of extra cost per mm of wire (the problem's `prices`, `wires`); each net
    pays wire_price_weight x the prices along the wire it is expected to need. That wire is RUDY's estimate
    (Spindler and Johannes, DATE 2007): as long as the half perimeter of the box round the net's pads (w + h), spread
    evenly over that box, (w + h) / (w x h) mm of wire per mm^2, each side counted as at least one cell (a net whose
    pads line up still crosses the cells it runs through). So a net pays its half perimeter x the mean price over its
    box: it lowers its cost by keeping its box off priced cells, which is what lowers the demand there. No `wires`
    grid: off."""
    name = "wire_prices"

    def __init__(self, b):
        pr = b.prob.get("prices")
        self.grid = PriceGrid(pr, pr["wires"]) if pr and pr.get("wires") is not None else None
        self.weight = b.rules["wire_price_weight"] if self.grid else 0.0
        self.cost = []

    def net_cost(self, b, n, override=None):
        pts = [((override.get(i) if override else None) or b.padpos[i])[q] for i, q in b.nets[n][2]]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        c = self.grid.cell
        w, h = max(max(xs) - min(xs), c), max(max(ys) - min(ys), c)
        cx, cy = (max(xs) + min(xs)) / 2.0, (max(ys) + min(ys)) / 2.0
        return (w + h) / (w * h) * self.grid.integral((cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0))

    def refresh(self, b):
        self.cost = [self.net_cost(b, n) for n in range(len(b.nets))] if self.weight else []

    def total(self, b):
        return self.weight * sum(self.cost)

    def delta(self, b, moves, ctx, dE):
        new = {}
        if not self.weight:
            return dE, new
        for n in {n for i in moves for n in b.nets_of[i]}:
            c = self.net_cost(b, n, ctx["pads"])
            new[n] = c
            dE += self.weight * (c - self.cost[n])
        return dE, new

    def commit(self, b, cache):
        for n, c in cache.items():
            self.cost[n] = c


def face_boxes(b, i, x, y, rot):
    """[(face, box)] that part i covers at (x, y, rot): its courtyard on its own face and, for a part on both faces,
    on the other face its `copper_other_face` box (or its courtyard when it has none)."""
    p = b.P[i]
    bx = b.box(i, x, y, rot)
    out = [(p["side"], bx)]
    if p["both_faces"]:
        k = p["geom"][str(rot)].get("copper_other_face")
        other = "B" if p["side"] == "F" else "F"
        out.append((other, (x + k[0], y + k[1], x + k[2], y + k[3]) if k else bx))
    return out


class PriceGrid:
    """One grid of prices (the problem's `prices`: origin, cell, shape) as a summed-area table of price x cell area:
    the integral over any box is exact for the piecewise-constant grid, read at fractional positions (inside one cell
    the running integral is bilinear). Prices are 0 off the grid."""

    def __init__(self, pr, grid):
        self.ox, self.oy = pr["origin"]
        self.cell = pr["cell"]
        self.rows, self.cols = pr["shape"]
        a = self.cell * self.cell
        S = [[0.0] * (self.cols + 1) for _ in range(self.rows + 1)]
        for r in range(self.rows):
            acc = 0.0
            row, prev, cur = grid[r], S[r], S[r + 1]
            for c in range(self.cols):
                acc += row[c] * a
                cur[c + 1] = prev[c + 1] + acc
        self.S = S

    def _running(self, x, y):
        """Integral of the prices over [origin, (x, y)]."""
        S = self.S
        u = min(max((x - self.ox) / self.cell, 0.0), self.cols)
        v = min(max((y - self.oy) / self.cell, 0.0), self.rows)
        j, i = min(int(u), self.cols - 1), min(int(v), self.rows - 1)
        fu, fv = u - j, v - i
        s00, s01, s10, s11 = S[i][j], S[i][j + 1], S[i + 1][j], S[i + 1][j + 1]
        return s00 + fu * (s01 - s00) + fv * (s10 - s00) + fu * fv * (s11 - s10 - s01 + s00)

    def integral(self, box):
        """The prices integrated over a box (price x mm^2)."""
        x0, y0, x1, y1 = box
        f = self._running
        return f(x1, y1) - f(x0, y1) - f(x1, y0) + f(x0, y0)


class Prices:
    """Congestion prices under courtyards: a grid of cost per mm^2 per face (the problem's `prices`, `F` and `B`);
    each free part pays price_weight x the integral of its face's prices over the boxes it covers (face_boxes). No
    prices for a face: none there."""
    name = "prices"

    def __init__(self, b):
        pr = b.prob.get("prices")
        self.table = {f: PriceGrid(pr, pr[f]) for f in ("F", "B") if pr and pr.get(f) is not None}
        self.weight = b.rules["price_weight"] if self.table else 0.0
        self.cost = [0.0] * len(b.P)

    def integral(self, face, box):
        """The prices of one face integrated over a box (price x mm^2)."""
        g = self.table.get(face)
        return g.integral(box) if g else 0.0

    def part_cost(self, b, i, x=None, y=None, rot=None):
        x = b.x[i] if x is None else x
        y = b.y[i] if y is None else y
        rot = b.rot[i] if rot is None else rot
        return sum(self.integral(face, box) for face, box in face_boxes(b, i, x, y, rot))

    def refresh(self, b):
        self.cost = [self.part_cost(b, i) if self.weight and not b.fixed[i] else 0.0 for i in range(len(b.P))]

    def total(self, b):
        return self.weight * sum(self.cost)

    def delta(self, b, moves, ctx, dE):
        new = {}
        if not self.weight:
            return dE, new
        for i, m in moves.items():
            c = self.part_cost(b, i, *m)
            new[i] = c
            dE += self.weight * (c - self.cost[i])
        return dE, new

    def commit(self, b, cache):
        for i, c in cache.items():
            self.cost[i] = c


def shape_box_area(shape, box):
    """Area (mm^2) a reserved shape shares with a box: a disc (x, y, r) or a box (x0, y0, x1, y1)."""
    if len(shape) == 3:
        return disc_box_area(shape[0], shape[1], shape[2], box)
    return overlap(shape, box)


class Reservations:
    """Reserved areas (the problem's `reserved`, and each part's `geom[rot]["reserved"]` and
    `geom[rot]["reserved_boxes"]`), per face, that no courtyard may cover, e.g. via sites held for a part's pins
    before it is placed, or a connector's mating side. Legality, not preference: the area a part covers counts with
    overlap and forbidden ground under lam, in violation() and in legalisation.

    - A board disc [x, y, r] is fixed; [x, y, r, ref] names the part it serves, whose own courtyard may cover it.
    - A part's own discs [dx, dy, r] and boxes [dx0, dy0, dx1, dy1] move and turn with it (geom per rotation, like its
      pads) and never count against that part.
    A free part pays for every shape it covers; a fixed part pays only for shapes carried by free parts (a fixed part
    over a fixed shape is the problem's own state, the same whatever the placement)."""

    def __init__(self, b):
        n = len(b.P)
        res = b.prob.get("reserved") or {}
        self.fixed = {}
        self.fixed_x = {}
        self.fixed_boxes = {}
        for face in ("F", "B"):
            discs = [(d[0], d[1], d[2], b.idx[d[3]] if len(d) > 3 else -1) for d in res.get(face, ())]
            boxes = []
            for i, p in enumerate(b.P):        # a fixed part's own shapes stand where it stands
                if p["fixed"]:
                    g = p["geom"][str(p["rot"])]
                    discs += [(p["x"] + dx, p["y"] + dy, r, i) for dx, dy, r in g.get("reserved", {}).get(face, ())]
                    boxes += [((p["x"] + x0, p["y"] + y0, p["x"] + x1, p["y"] + y1), i)
                              for x0, y0, x1, y1 in g.get("reserved_boxes", {}).get(face, ())]
            discs.sort()
            self.fixed[face] = discs
            self.fixed_x[face] = [d[0] for d in discs]
            self.fixed_boxes[face] = boxes
        self.rmax = max([d[2] for ds in self.fixed.values() for d in ds] or [0.0])
        self.carried = [None] * n
        for i, p in enumerate(b.P):
            if not p["fixed"] and any(g.get("reserved") or g.get("reserved_boxes") for g in p["geom"].values()):
                self.carried[i] = {int(k): {f: [tuple(d) for d in g.get("reserved", {}).get(f, ())]
                                            + [tuple(q) for q in g.get("reserved_boxes", {}).get(f, ())]
                                            for f in ("F", "B")}
                                   for k, g in p["geom"].items()}
        self.carriers = [i for i in range(n) if self.carried[i]]
        self.active = bool(self.carriers or any(self.fixed.values()) or any(self.fixed_boxes.values()))
        self.cost = [0.0] * n

    def shapes_of(self, b, j, pos=None):
        """{face: [disc (x, y, r) or box (x0, y0, x1, y1)]} carried by part j, at its position or at pos (x, y, rot)."""
        x, y, rot = pos or (b.x[j], b.y[j], b.rot[j])
        return {f: [(x + s[0], y + s[1], s[2]) if len(s) == 3 else (x + s[0], y + s[1], x + s[2], y + s[3])
                    for s in ss]
                for f, ss in self.carried[j][rot].items()}

    def _fixed_near(self, face, box):
        xs = self.fixed_x[face]
        lo = bisect.bisect_left(xs, box[0] - self.rmax)
        hi = bisect.bisect_right(xs, box[2] + self.rmax)
        return self.fixed[face][lo:hi]

    def part_cost(self, b, i, override=None):
        """Reserved area (mm^2) part i covers. override: {part: (x, y, rot)} of moved parts."""
        override = override or {}
        pos = override.get(i) or (b.x[i], b.y[i], b.rot[i])
        boxes = face_boxes(b, i, *pos)
        area = 0.0
        if not b.fixed[i]:
            for face, box in boxes:
                for cx, cy, r, owner in self._fixed_near(face, box):
                    if owner != i:
                        area += disc_box_area(cx, cy, r, box)
                for shape, owner in self.fixed_boxes[face]:
                    if owner != i:
                        area += overlap(shape, box)
        for j in self.carriers:
            if j == i:
                continue
            shapes = self.shapes_of(b, j, override.get(j))
            for face, box in boxes:
                for shape in shapes[face]:
                    area += shape_box_area(shape, box)
        return area

    def covered(self, b, j, pos=None):
        """Area (mm^2) of carrier j's shapes (at pos) that other parts cover where they stand."""
        if not self.carried[j]:
            return 0.0
        shapes = self.shapes_of(b, j, pos)
        area = 0.0
        for k in range(len(b.P)):
            if k == j:
                continue
            for face, box in face_boxes(b, k, b.x[k], b.y[k], b.rot[k]):
                for shape in shapes[face]:
                    area += shape_box_area(shape, box)
        return area

    def refresh(self, b):
        self.cost = [self.part_cost(b, i) for i in range(len(b.P))] if self.active else [0.0] * len(b.P)

    def total(self):
        return sum(self.cost)

    def delta(self, b, moves):
        """(change of the reserved area covered, cache): every moved part, and, when a carrier moves, every part
        that may lie under its discs before or after."""
        if not self.active:
            return 0.0, {}
        affected = set(moves)
        for j in moves:
            if self.carried[j]:
                affected.update(range(len(b.P)))
        new = {}
        d = 0.0
        for k in affected:
            c = self.part_cost(b, k, moves)
            new[k] = c
            d += c - self.cost[k]
        return d, new

    def commit(self, b, cache):
        for k, c in cache.items():
            self.cost[k] = c

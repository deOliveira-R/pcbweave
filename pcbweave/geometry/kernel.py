"""Clearance queries: is a via of type T, or a track segment of width w, legal at this place for net N?

    from pcbweave.geometry import Kernel
    k = Kernel(snapshot)                                   # rules from the snapshot's technology
    v = k.via((12.0, 7.5), "through_050", "SOME_NET")      # a Verdict
    v.legal, v.margin, v.violations
    k.track((1, 1), (3, 1), 0.2, "B.Cu", "SOME_NET").legal

A Verdict says whether the item is legal, its MARGIN (the smallest "distance minus what the rule requires" over every
rule that applies, in mm: negative = a violation, +inf = nothing within reach) and each violation with its rule and
the obstacle. An obstacle counts when its gap to the item (copper to copper, or to the hole, area or edge) is at most
the rules' reach (Rules.reach, the farthest any rule looks) plus MARGIN_HORIZON: so every margin below MARGIN_HORIZON
is exact, "nothing within reach" means nothing within that gap, and the margin does not depend on how obstacles are
indexed. The rules are those of items.Rules ("drc": what KiCad's DRC checks; "plan": ours on top).

Speed: obstacles are kept in a bucket grid per copper layer (a spatial index), so a query looks only at what lies
within reach of it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..snapshot import DECIMALS, via_span
from .items import DRC_EPSILON, PAD, STRICT, SURFACE_KINDS, TRACK, VIA, Board, track_pieces
from .primitives import core_distance, point_in_polygon, point_polygon_edges

# mm: a margin below -GEOM_EPS is a violation. Coordinates are stored to 1 nm (snapshot DECIMALS), so a margin of
# 0 is legal; half a nanometre absorbs the floating-point noise
GEOM_EPS = 5e-7
# mm: margins up to this are exact (an obstacle further than the rules' reach plus this is ignored) (chosen: 0.5 mm,
# above every slack a planner compares; to be tuned)
MARGIN_HORIZON = 0.5
# mm: side of a spatial-index bucket (chosen: about two clearances plus a via, so a query touches a few buckets and
# a bucket holds a few items on a dense board)
BUCKET = 1.0


@dataclass(frozen=True)
class Violation:
    rule: str          # clearance, hole_clearance, hole_to_hole, edge_clearance, outside_board, keepout, in_pad, paste
    obstacle: tuple    # the obstacle's key: ("pad", (ref, i)), ("track", k), ("via", k), ("keepout", k), ("edge", k) ...
    layer: str | None  # the layer where it happens (None for rules that are not per layer)
    margin: float      # distance less what the rule requires (negative)


@dataclass(frozen=True)
class Verdict:
    legal: bool
    margin: float
    violations: tuple = field(default=())


class BucketIndex:
    """Items by the buckets their box touches."""

    def __init__(self, size=BUCKET):
        self.size, self.cells = size, {}
        self.looked = 0                 # items near() has handed out: what the index's queries cost, with no clock in it

    def _span(self, box):
        s = self.size
        return range(math.floor(box[0] / s), math.floor(box[2] / s) + 1), \
            range(math.floor(box[1] / s), math.floor(box[3] / s) + 1)

    def add(self, item):
        xs, ys = self._span(item.bbox)
        for i in xs:
            for j in ys:
                self.cells.setdefault((i, j), []).append(item)

    def near(self, box):
        """Every item whose box may meet `box` (each once)."""
        xs, ys = self._span(box)
        seen, out = set(), []
        for i in xs:
            for j in ys:
                for it in self.cells.get((i, j), ()):
                    if id(it) not in seen:
                        seen.add(id(it))
                        out.append(it)
        self.looked += len(out)
        return out


class Kernel:
    """Clearance queries on one board. See items.Board for `copper`, `rule_set` and `pad_clearance`."""

    def __init__(self, snapshot, technology=None, copper="all", rule_set="drc", pad_clearance=None, outer=False):
        self.board = b = Board(snapshot, technology, copper, rule_set, pad_clearance, outer)
        self.rules = b.rules
        self.copper = {name: BucketIndex() for name in b.layers}
        for it in b.copper:
            for name in it.layers:
                self.copper[name].add(it)
        # rasters that depend on the board alone (which cells lie on it), kept per grid by raster.py
        self.board_masks = {}
        self.holes, self.keepouts, self.edges, self.paste = BucketIndex(), BucketIndex(), BucketIndex(), BucketIndex()
        for idx, items in ((self.holes, b.holes), (self.keepouts, b.keepouts), (self.edges, b.edges),
                           (self.paste, b.paste)):
            for it in items:
                idx.add(it)

    # ---------------------------------------------------------------------------------------------- queries

    def looked(self):
        """How many items the queries so far have looked at (the indexes' own counts): the kernel's measure of work."""
        return sum(i.looked for i in (*self.copper.values(), self.holes, self.keepouts, self.edges, self.paste))

    def via(self, at, via_type, net, ignore=None):
        """A via of technology type `via_type` for `net` centred at `at`. ignore: a key (("via", k)) to leave out,
        to judge an item already on the board against the rest."""
        r, rh, span, in_pad = self.board.via_geometry(via_type)
        at = (float(at[0]), float(at[1]))
        return self._judge("point", at, r, span, net, ignore, hole=rh, via_in_pad=in_pad)

    def track(self, start, end, width, layer, net, ignore=None):
        """A straight track from start to end, `width` wide, on `layer`, for `net`."""
        seg = ((float(start[0]), float(start[1])), (float(end[0]), float(end[1])))
        return self._judge("segment", seg, width / 2.0, [layer], net, ignore)

    def via_legal(self, at, via_type, net):
        return self.via(at, via_type, net).legal

    def track_legal(self, start, end, width, layer, net):
        return self.track(start, end, width, layer, net).legal

    def existing_via(self, k):
        """The snapshot's via k judged against everything else (copper "all" or "locked" as built), as a via of its
        technology type."""
        v = self.board.snapshot["vias"][k]
        r, rh = v["diameter"] / 2.0, v["drill"] / 2.0
        # a via that matches no type of the technology is a plain via (no type allows it in a pad)
        in_pad = v["via_type"] is not None and self.rules.via_type(v["via_type"])["in_pad"]
        return self._judge("point", tuple(v["at"]), r, via_span(self.board.snapshot, v), v["net"], (VIA, k), hole=rh,
                           via_in_pad=in_pad, lets_pass=DRC_EPSILON)

    def existing_track(self, k):
        """The snapshot's track k (every piece of an arc) judged against everything else."""
        t = self.board.snapshot["tracks"][k]
        verdicts = [self._judge("segment", seg, t["width"] / 2.0, [t["layer"]], t["net"], (TRACK, k), lets_pass=DRC_EPSILON)
                    for seg in track_pieces(t)]
        worst = min(verdicts, key=lambda v: v.margin)
        return Verdict(all(v.legal for v in verdicts), worst.margin,
                       tuple(x for v in verdicts for x in v.violations))

    # ---------------------------------------------------------------------------------------------- the rules

    def _judge(self, kind, core, r, layers, net, ignore, hole=None, via_in_pad=True, lets_pass=GEOM_EPS):
        """lets_pass: how much nearer than a rule asks is still legal: nothing for what is planned, DRC_EPSILON for
        copper that is there (how it is drawn may cost so much)."""
        R, b = self.rules, self.board
        is_via = hole is not None
        cq = R.clearance(net)
        pts = [core] if kind == "point" else list(core)
        horizon = R.reach + MARGIN_HORIZON
        reach = r + horizon
        box = (min(p[0] for p in pts) - reach, min(p[1] for p in pts) - reach,
               max(p[0] for p in pts) + reach, max(p[1] for p in pts) + reach)
        worst, bad = math.inf, []

        def note(rule, key, layer, margin):
            nonlocal worst
            # reported to the coordinates' own resolution (1 nm): finer digits are floating-point noise, which would
            # make one geometry's margin depend on where it lies on the board
            margin = round(margin, DECIMALS)
            if margin < worst:
                worst = margin
            if margin < -lets_pass:
                bad.append(Violation(rule, key, layer, margin))

        # copper of other nets, on each layer the item occupies (a multi-layer obstacle is judged once: its distance
        # is the same on every layer)
        seen = set()
        for layer in layers:
            for it in self.copper[layer].near(box):
                if it.key == ignore or id(it) in seen:
                    continue
                seen.add(id(it))
                d = core_distance(kind, core, it.core_kind, it.core)
                if d - r - it.radius > horizon:
                    continue
                if net is not None and it.net == net:
                    # same net: no clearance; the planning rules still keep a plain via out of surface pads
                    if is_via and R.plan and not via_in_pad and it.kind == PAD and it.info in SURFACE_KINDS:
                        note("in_pad", it.key, layer, d - r - it.radius)
                    continue
                need = R.pair(cq, it.against(layer, is_via))
                note("clearance", it.key, layer, d - r - it.radius - need)
                if is_via:             # the new hole against this copper of another net
                    note("hole_clearance", it.key, layer, d - hole - it.radius - R.hole_clearance)
        # holes: other nets' holes against the new copper; every hole against a new hole
        span = set(layers)
        for h in self.holes.near(box):
            if h.key == ignore or not (h.layers & span):
                continue
            d = core_distance(kind, core, h.core_kind, h.core)
            if d - r - h.radius > horizon:     # the new copper covers the new hole, so no hole rule reaches further
                continue
            if net is None or h.net != net:
                note("hole_clearance", h.key, None, d - r - h.radius - R.hole_clearance)
            if is_via:
                note("hole_to_hole", h.key, None, d - hole - h.radius - R.hole_to_hole)
        # keep-outs that forbid this kind of item on a layer it occupies
        forbid, need = ("vias", 0.0) if is_via else ("tracks", STRICT)
        for z in self.keepouts.near(box):
            if forbid in z.info and (z.layers & span):
                gap = core_distance(kind, core, "polygon", z.core) - r
                if gap <= horizon:
                    note("keepout", z.key, None, gap - need)
        # paste openings (planning rules, plain vias only)
        if is_via and R.plan and not via_in_pad:
            for p in self.paste.near(box):
                if p.layers & span:
                    gap = core_distance(kind, core, "polygon", p.core) - r
                    if gap <= horizon:
                        note("paste", p.key, next(iter(p.layers)), gap)
        # the board edge: inside the outline, outside every cut-out, and the edge clearance from both
        # (edge k: 0 the outline, k >= 1 cut-out k - 1, as items.Board numbers them)
        crossed = [0] if not all(point_in_polygon(p[0], p[1], b.outline) for p in pts) else \
            [k + 1 for k, c in enumerate(b.cutouts) if any(point_in_polygon(p[0], p[1], c) for p in pts)]
        polys = [b.outline] + b.cutouts
        for k in crossed:
            d = min(point_polygon_edges(p[0], p[1], polys[k]) for p in pts)
            note("outside_board", ("edge", k), None, -(d + r + R.edge))
        for e in self.edges.near(box):
            gap = core_distance(kind, core, e.core_kind, e.core) - r
            if gap <= horizon:
                note("edge_clearance", e.key, None, gap - R.edge)
        return Verdict(not bad, worst, tuple(bad))

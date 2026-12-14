"""The options of each plane pad: where its via could stand, of which type, the stub that joins them, and the cost.

An OPTION serves one pad, or two neighbouring pads of the same net on the same layer:
- single:  pad -> via                  (stub [pad, via]; none when the via stands in the pad, a type with `in_pad`)
- shared:  pad A -> via <- pad B       (stub [A, via, B]: one via for two pads)
- chained: pad A -> pad B -> via       (stub [A, B, via]: A reaches the via through B)
access.json gives a site ONE stub polyline, which is why an option serves at most two pads and all its pads lie on
one layer.

Where sites come from: the geometry kernel (pcbweave.geometry), rule set "plan": a via legal for the pad's net at a grid
point near the pad (sites.around_pad), and its stub legal on the pad's own layer (Kernel.track). A via of the pad's
net that STANDS on the board already as another step's assigned site (a via in a pad, a row beside a regulator) and
joins the pad's layer to a plane is a site too, with no via to pay for: the pad only needs its stub (measured
on the first board: a capacitor over the MCU, every new site further than 3.2 mm, stood 1.4 mm from the via in the MCU's
ground pad). The site this step writes for it is a join (access.json: a stub alone, no via) `onto` the standing
site: the via stays its owner's, judged by its owner's rules. The stub is a
straight track from the pad's centre. Its width is the net class's track width, narrowed to the pad's narrow side (a
stub wider than its pad would spill onto the neighbours), and if that does not fit, the next narrower width the
technology's classes use: a thinner stub costs more per millimetre (COST: length x preferred width / width used).

Which via types: the pad's net class's via type, and each type that offers what that one lacks (allowed in a pad,
or other layers), when it joins the pad's layer to a plane layer of its net. So the options of the board house are
tried by swapping the technology file: `via_in_pad` adds a via inside the pad (no stub), `blind_f_in1` a blind via
from F down to the plane that leaves the other layers free.

Cost of an option, in millimetres of stub (COST_SCALE turns it into the solver's integers):
  stub length (weighted by width, above)
  + VIA_COST_MM x the via type's relative_cost (an extra via costs as much as this much stub; nothing for a via
    that stands already)
  + PRICE_WEIGHT x the prices.json price of the cells the via and stub take, per layer (congestion, optional; the
    stub's alone for a standing via)
  + RESERVED_PENALTY_MM for each reserved site of another step (an escape via or lane held for a pin) it would
    block.
"""
from __future__ import annotations

import math
import dataclasses
from dataclasses import dataclass, field

from .. import snapshot as S
from ..geometry import sites as SI
from ..geometry.primitives import core_distance
from ..snapshot import r6

# mm: pitch of the grid of candidate via sites (chosen: a fifth of the smallest via in use, 0.5 mm; measured on
# the first board: 0.1 mm finds a site for every pad, options built in about a minute; to be tuned)
SITE_STEP = 0.1
# mm: how far from a pad's copper its via may stand (1.5 mm: the reach of the greedy ground fan-out it replaces,
# which the two boards were laid with)
SITE_REACH = 1.5
# mm: the WIDE reach: for a pad that has no option within SITE_REACH (e.g. a capacitor above a part on the other
# face, whose pads take every through-via site nearby), and for every pad of a group the first solve leaves a pad
# uncovered in (plan.py) (chosen: half of a 7 mm QFN, so a stub can leave its shadow)
SITE_REACH_FAR = 3.5
# options kept per pad (and per pair of pads), best first, in the first solve (chosen: enough choice to resolve
# conflicts between neighbours, small enough for an exact solve in seconds; to be tuned). A WIDE pad keeps every
# option OPTION_SPACING apart (measured: without that thinning the four-pad walled room of tests/plane_review takes
# over two minutes instead of eight seconds).
OPTIONS_PER_PAD = 24
# mm: two options of one pad kept for the solver stand at least this far apart (chosen: half the smallest via
# diameter; options closer than that block the same neighbours and add nothing to the choice)
OPTION_SPACING = 0.25
# mm: two pads further apart than this (centre to centre) are not joined in one option (as the greedy ground fan-out
# it replaces: a bridge to a neighbouring pad within 3.0 mm)
PAIR_REACH = 3.0
# mm of stub that one via of relative_cost 1 is worth (chosen: one via costs as much as 1 mm of stub, so two pads
# share a via when that saves more than 1 mm of separate vias' worth; to be tuned)
VIA_COST_MM = 1.0
# mm added for each reserved site of another step an option would block (chosen: more than any stub within
# SITE_REACH_FAR, so a reservation is taken only when nothing else serves the pad)
RESERVED_PENALTY_MM = 10.0
# weight of prices.json's price (extra cost per mm of route in a cell) against stub length (chosen: 1, the price's
# own unit; to be tuned)
PRICE_WEIGHT = 1.0
# a stub is sampled for its price this many times per prices.json cell (chosen: twice per cell, Nyquist)
PRICE_SAMPLES_PER_CELL = 2


@dataclass(frozen=True)
class Option:
    key: int
    net: str
    at: tuple                  # the via's centre, board frame
    via_type: str
    pads: tuple                # the pads it serves, ((ref, index), ...)
    layer: str | None          # the stub's layer (the pads' layer), None when there is no stub
    points: tuple | None       # the stub polyline, board frame
    width: float | None
    cost: float                # mm (module docstring)
    terms: dict = field(default_factory=dict, compare=False, hash=False)   # cost by term, for people
    standing: str | None = None   # the id of another step's site whose via stands at `at`: the stub alone is new

    @property
    def site(self):
        """Where the via stands: options with the same site cannot both be chosen (one via, one stub). A via that
        stands already takes a stub from each pad that joins it: those are sites of their own."""
        return (self.net, self.at, self.pads) if self.standing else (self.net, self.at)


def pad_layer(pad):
    """The one copper layer of a surface pad."""
    return pad["layers"][0]


def via_types_for(tech, snapshot, pad, planes, rules):
    """The via types tried for a pad, in name order: its net class's via type, and every other type of the
    technology that offers what that one lacks (it may stand in a pad, or it spans other layers, e.g. a blind via);
    each only if it joins the pad's layer to one of `planes`. A plain through via of another size is the class's
    business, not this step's."""
    base = rules.classes[rules.net_class(pad["net"])]["via_type"]
    out = []
    for name, vt in sorted(tech["via_types"].items()):
        if name != base and not vt["in_pad"] and vt["layers"] == tech["via_types"][base]["layers"]:
            continue
        span = S.via_span(snapshot, vt["layers"])
        if pad_layer(pad) in span and set(planes) & set(span):
            out.append(name)
    return out


def stub_widths(rules, net, pad):
    """Stub widths to try, widest first: the class's track width cut to the pad's narrow side, then each narrower
    width some class of the technology uses."""
    first = min(rules.track_width(net), min(pad["size"]))
    narrower = sorted({c["track_width"] for c in rules.classes.values() if c["track_width"] < first}, reverse=True)
    return [first] + narrower


def price_at(prices, layer, x, y):
    """prices.json's price at a point on a layer (0 outside the grid or on a layer it does not price)."""
    grid = prices["layers"].get(layer)
    if grid is None:
        return 0.0
    j = math.floor((x - prices["origin"][0]) / prices["cell"])
    i = math.floor((y - prices["origin"][1]) / prices["cell"])
    rows, cols = prices["shape"]
    return grid["price"][i][j] if 0 <= i < rows and 0 <= j < cols else 0.0


def price_along(prices, layer, a, b):
    """The price integrated along segment ab on a layer (price per mm x mm)."""
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    n = max(1, math.ceil(length * PRICE_SAMPLES_PER_CELL / prices["cell"]))
    return sum(price_at(prices, layer, a[0] + (b[0] - a[0]) * (k + 0.5) / n, a[1] + (b[1] - a[1]) * (k + 0.5) / n)
               for k in range(n)) * length / n


@dataclass
class Reach:
    """One pad's legal (via type, site) pairs: {(via_type, at): (stub width or None, preferred width)}; `standing`:
    {(via_type, at): site id} for those of them where another step's via of the pad's net stands already."""
    pad: tuple
    sites: dict
    standing: dict = field(default_factory=dict)


class Builder:
    """Makes the options of a set of plane pads on one kernel (rule set "plan")."""

    def __init__(self, kernel, snapshot, tech, reserved=(), prices=None, step=SITE_STEP, reach=SITE_REACH,
                 reach_far=SITE_REACH_FAR, per_pad=OPTIONS_PER_PAD, standing=()):
        """standing: the other steps' assigned access sites (their vias are on `snapshot`): a pad may join one."""
        self.k, self.snapshot, self.tech = kernel, snapshot, tech
        self.standing = [(s["id"], s["net"], s["via_type"], tuple(r6(v) for v in S.site_on_board(snapshot, s)[0]))
                         for s in standing if s["status"] == S.ASSIGNED and not S.is_lane(s)]
        self.rules = kernel.rules
        self.reserved, self.prices = list(reserved), prices
        self.step, self.reach, self.reach_far, self.per_pad = step, reach, reach_far, per_pad
        self._reaches = {}           # (pad, reach) -> Reach: the kernel's answers, kept across rounds

    # ------------------------------------------------------------------------------------------ one pad

    def pad(self, pad_id):
        ref, i = pad_id
        return self.snapshot["parts"][ref]["pads"][i]

    def centre(self, pad_id):
        p = self.pad(pad_id)
        return (p["x"], p["y"])

    def stub_width(self, net, layer, a, b, widths):
        """The widest of `widths` at which a straight track a -> b is legal, or None."""
        for w in widths:
            if self.k.track(a, b, w, layer, net).legal:
                return w
        return None

    def reach_of(self, pad_id, planes, reach):
        """Every legal (via type, site) of one pad within `reach`."""
        key = (pad_id, reach)
        if key not in self._reaches:
            self._reaches[key] = self._reach_of(pad_id, planes, reach)
        return self._reaches[key]

    def _reach_of(self, pad_id, planes, reach):
        ref, i = pad_id
        part = self.snapshot["parts"][ref]
        pad = part["pads"][i]
        net, layer, c = pad["net"], pad_layer(pad), (pad["x"], pad["y"])
        widths = stub_widths(self.rules, net, pad)
        outline = S.pad_outline(part, pad)
        out = {}
        for vt in via_types_for(self.tech, self.snapshot, pad, planes, self.rules):
            in_pad = self.tech["via_types"][vt]["in_pad"]
            for site in SI.around_pad(self.k, ref, i, vt, self.step, reach, net):
                if in_pad and S.inside(site.at, outline):
                    out[(vt, site.at)] = (None, widths[0])
                    continue
                w = self.stub_width(net, layer, c, site.at, widths)
                if w is not None:
                    out[(vt, site.at)] = (w, widths[0])
        standing = {}
        item = self.k.board.pad_items[pad_id]
        for sid, its_net, vt, at in self.standing:
            if its_net != net:
                continue
            via = self.tech["via_types"][vt]
            span = S.via_span(self.snapshot, via["layers"])
            if layer not in span or not set(planes) & set(span):
                continue
            if core_distance("point", at, item.core_kind, item.core) > item.radius + via["diameter"] / 2.0 + reach:
                continue                                  # the same reach as a new site's (sites.around_pad)
            w = self.stub_width(net, layer, c, at, widths)
            if w is not None:
                out[(vt, at)] = (w, widths[0])
                standing[(vt, at)] = sid
        return Reach(pad_id, out, standing)

    # ------------------------------------------------------------------------------------------ costs

    def via_terms(self, net, at, via_type):
        vt = self.tech["via_types"][via_type]
        terms = {"via": VIA_COST_MM * vt["relative_cost"]}
        span = S.via_span(self.snapshot, vt["layers"])
        if self.prices:
            terms["price"] = PRICE_WEIGHT * sum(price_at(self.prices, l, at[0], at[1]) for l in span) * vt["diameter"]
        return terms, span, vt

    def blocks(self, net, at, vt, span, layer, points, width):
        """How many reserved sites of other nets (vias or lanes) this via (and stub) would block."""
        n = 0
        R = self.rules
        for r in self.reserved:
            if r.net is not None and r.net == net:
                continue
            need = max(R.clearance(net), R.clearance(r.net))
            if r.lane is None:
                hit = False
                if set(span) & set(r.span):
                    d = math.hypot(at[0] - r.at[0], at[1] - r.at[1])
                    hit = d < vt["diameter"] / 2.0 + r.radius + need or \
                        d < vt["drill"] / 2.0 + r.hole + R.hole_to_hole
                if not hit and points and layer in r.span:
                    hit = any(core_distance("segment", (a, b), "point", r.at) < width / 2.0 + r.radius + need
                              for a, b in zip(points, points[1:]))
            else:
                pieces = list(zip(r.lane, r.lane[1:]))
                hit = bool(set(span) & set(r.span)) and any(
                    core_distance("segment", piece, "point", at) < vt["diameter"] / 2.0 + r.radius + need
                    for piece in pieces)
                if not hit and points and layer in r.span:
                    hit = any(core_distance("segment", (a, b), "segment", piece) < width / 2.0 + r.radius + need
                              for a, b in zip(points, points[1:]) for piece in pieces)
            n += hit
        return n

    def make(self, net, at, via_type, pads, layer, points, width, preferred, standing=None):
        """One option. standing: the site whose via is on the board already at `at`; that via costs and blocks
        nothing: the stub alone does."""
        terms, span, vt = self.via_terms(net, at, via_type)
        if standing:
            terms, span = {}, ()
        if points:
            terms["stub"] = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])) \
                * preferred / width
            if self.prices:
                terms["price"] = terms.get("price", 0.0) + PRICE_WEIGHT * sum(
                    price_along(self.prices, layer, a, b) for a, b in zip(points, points[1:]))
        blocked = self.blocks(net, at, vt, span, layer, points, width)
        if blocked:
            terms["reserved"] = RESERVED_PENALTY_MM * blocked
        cost = sum(terms.values())
        return Option(-1, net, at, via_type, tuple(pads), layer if points else None,
                      tuple(tuple(p) for p in points) if points else None, width if points else None, cost,
                      {k: r6(v) for k, v in terms.items()}, standing)

    # ------------------------------------------------------------------------------------------ options

    def single(self, reach):
        pad_id = reach.pad
        pad = self.pad(pad_id)
        c = self.centre(pad_id)
        out = []
        for (vt, at), (w, pref) in reach.sites.items():
            pts = None if w is None else [c, at]
            out.append(self.make(pad["net"], at, vt, [pad_id], pad_layer(pad), pts, w, pref,
                                 reach.standing.get((vt, at))))
        return out

    def pairs(self, ra, rb):
        """Options serving both pads of ra and rb (same net, same layer)."""
        a, b = ra.pad, rb.pad
        pa, pb = self.pad(a), self.pad(b)
        net, layer = pa["net"], pad_layer(pa)
        ca, cb = self.centre(a), self.centre(b)
        out = []
        # shared: one via both pads reach
        for key in sorted(set(ra.sites) & set(rb.sites)):
            vt, at = key
            if key in ra.standing:
                continue                                  # each pad joins a standing via by a stub of its own
            (wa, pfa), (wb, pfb) = ra.sites[key], rb.sites[key]
            if wa is None and wb is None:
                continue                                  # in both pads at once: they overlap, one pad already
            if wa is None:
                pts, w = [cb, at], wb
            elif wb is None:
                pts, w = [ca, at], wa
            else:
                pts, w = [ca, at, cb], min(wa, wb)
            out.append(self.make(net, at, vt, [a, b], layer, pts, w, max(pfa, pfb)))
        # chained: A -> B -> via of B (and B -> A -> via of A)
        for (p, cp, q, cq, rq) in ((a, ca, b, cb, rb), (b, cb, a, ca, ra)):
            widths = stub_widths(self.rules, net, self.pad(p))
            w_link = self.stub_width(net, layer, cp, cq, widths)
            if w_link is None:
                continue
            for (vt, at), (w, pref) in rq.sites.items():
                if w is None:
                    continue                              # q's via is in q: that is the shared option [p, via]
                out.append(self.make(net, at, vt, [p, q], layer, [cp, cq, at], min(w, w_link), max(pref, widths[0]),
                                     rq.standing.get((vt, at))))
        return out

    def keep_best(self, options, limit):
        """The best `limit` options (all of them when limit is None), each at least OPTION_SPACING from every better
        kept option of the same via type (the best one always kept)."""
        kept, cells = [], {}
        for o in sorted(options, key=lambda o: (o.cost, o.via_type, o.at)):
            if limit is not None and len(kept) >= limit:
                break
            # an option within OPTION_SPACING lies in this cell of side OPTION_SPACING or one of its 8 neighbours
            cx, cy = math.floor(o.at[0] / OPTION_SPACING), math.floor(o.at[1] / OPTION_SPACING)
            near = (k for dx in (-1, 0, 1) for dy in (-1, 0, 1) for k in cells.get((o.via_type, cx + dx, cy + dy), ()))
            if all(math.hypot(o.at[0] - k.at[0], o.at[1] - k.at[1]) >= OPTION_SPACING for k in near):
                kept.append(o)
                cells.setdefault((o.via_type, cx, cy), []).append(o)
        return kept

    def build(self, pads, planes, wide=frozenset()):
        """Options for the given pads (all of one net, `planes` its plane layers). A pad in `wide` looks for sites
        within reach_far and keeps every option (and so does a pair with a wide pad); any other pad looks within
        reach (reach_far when nothing is nearer) and keeps its per_pad best."""
        reaches = {}
        for p in pads:
            r = self.reach_of(p, planes, self.reach_far if p in wide else self.reach)
            if not r.sites:
                r = self.reach_of(p, planes, self.reach_far)
            reaches[p] = r
        options = []
        for p in pads:
            options += self.keep_best(self.single(reaches[p]), None if p in wide else self.per_pad)
        for n, a in enumerate(pads):
            for b in pads[n + 1:]:
                pa, pb = self.pad(a), self.pad(b)
                if pad_layer(pa) != pad_layer(pb):
                    continue
                if math.hypot(pa["x"] - pb["x"], pa["y"] - pb["y"]) > PAIR_REACH:
                    continue
                limit = None if a in wide or b in wide else self.per_pad
                options += self.keep_best(self.pairs(reaches[a], reaches[b]), limit)
        return options


def number(options):
    """The options with their keys set to their position."""
    return [dataclasses.replace(o, key=k) for k, o in enumerate(options)]

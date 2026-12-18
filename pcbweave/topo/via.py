"""Where an open connection changes layer: the vias to drill, where each stands among the wires, and the
single-layer connections they leave.

    found = plan(snapshot, net, layers, pad_clearance, barred)

A via is copper of its net on every layer it spans, so a connection through a via is single-layer connections from
copper to copper, which is what a sketch routes. What is left to decide is where the via stands.

1. **Sites.** Grid points where a via of the net's class is legal against the copper that does not move (pads,
   locked tracks, the vias there are; the kernel's verdict, under the rules our steps promise), taken in order of
   the detour through them: SITE_COUNT of them, each in a free triangle of every layer. The router's tracks do
   not count: wires move.
2. **The way.** One search through the live sketches of all the layers (`sketch.search`) joins one part of the net
   to the others. It may stop at a site in one layer and go on from it in another, paying VIA_COST and, on every
   layer, for the room the via would lack among the wires there; it pays for the wires it would push as any
   search does.
3. The sites on the cheapest way are the vias, each with the region it stands in on every layer; each piece of
   the way between copper and copper is a leg. `complete` plants the vias (`remesh.plant`) and negotiates the
   legs, and decides whether the result is legal copper.
"""
from __future__ import annotations

import heapq
import math

import numpy as np

from ..geometry import Kernel
from ..geometry.items import VIA
from ..geometry.primitives import core_distance, points_core
from ..snapshot import r6, via_span
from . import board, core, remesh, replay
from .sketch import search

SITE_STEP = 0.25                # mm: pitch of the grid sites lie on (chosen: half the smallest via's diameter)
SITE_COUNT = 64                 # sites offered to one search (chosen: a site costs the search a price, not a
                                # mesh, so several times the two dozen that fit when each was an obstacle; the
                                # nearest are tried first and `barred` moves on)
ROUGH = 1e-9                    # mm: more than a detour reckoned in arrays can differ from `_gap`'s (rounding of
                                # coordinates of some hundred mm: about 1e-13)
NEAREST = 4096                  # grid points put in order at a time (chosen: several times what a search for SITE_COUNT
                                # sites looks at on the benchmark's boards, and far fewer than a grid's points)
SURELY = 1e-5                   # mm: a via this much too near copper is too near for the kernel as well (which rounds a
                                # margin to 1e-6 mm and lets GEOM_EPS pass)


def _gap(at, items):
    """From a point to the nearest copper of `items`."""
    return min(max(0.0, core_distance("point", at, it.core_kind, it.core) - it.radius) for it in items)


def _ascending(values, first=NEAREST):
    """The indices of `values` from the least value up (equal ones in any order), one at a time. Only as many as are
    asked for are put in order: the `first` least, then twice as many of the rest, and so on."""
    left = np.arange(len(values))
    while len(left):
        if first < len(left):
            split = np.argpartition(values[left], first)
            head, left = left[split[:first]], left[split[first:]]
        else:
            head, left = left, left[:0]
        yield from head[np.argsort(values[head])].tolist()
        first *= 2


def _by_detour(grid, source, targets, rough=None, no=lambda i: False):
    """The grid's points by the detour through them (`_gap` from the source and `_gap` to the targets; equal ones by
    their coordinates), one at a time: a caller that stops early has paid for the points it saw. All the detours are
    reckoned at once in arrays, which may differ from `_gap`'s in the last digits: they only say how far `_gap` itself
    must have been asked before the next point is certain. rough: those detours, where the caller has them; no(i):
    point i is not wanted (any more), so nothing is worked out for it."""
    if rough is None:
        px, py = np.array([p[0] for p in grid]), np.array([p[1] for p in grid])
        rough = sum(np.minimum.reduce([_gaps(px, py, it) for it in items]) for items in (source, targets))
    order = _ascending(rough)
    ready, i = [], next(order, None)
    while True:
        while i is not None and (not ready or rough[i] - ROUGH <= ready[0][0]):
            if not no(i):
                heapq.heappush(ready, (_gap(grid[i], source) + _gap(grid[i], targets), grid[i]))
            i = next(order, None)
        if not ready:
            return
        yield heapq.heappop(ready)[1]


def _gaps(px, py, it):
    """`_gap` from many points to one item, in arrays."""
    return np.maximum(0.0, points_core(px, py, it.core_kind, it.core) - it.radius)


class Ground:
    """A board's copper that does not move, and the grid points of it where a via may stand (`sites`). What many
    connections ask of it is worked out once: the grid, the points shut to a net, the kernel's verdict on a point."""

    def __init__(self, snapshot, pad_clearance=None):
        # (the rules our steps promise; the copper that does not move)
        self.kernel = Kernel(dict(snapshot, tracks=[t for t in snapshot["tracks"] if t["locked"]]), copper="all", rule_set="plan",
                             pad_clearance=pad_clearance)
        xs, ys = [p[0] for p in snapshot["outline"]], [p[1] for p in snapshot["outline"]]
        axis = lambda v: [r6(i * SITE_STEP) for i in range(math.ceil(min(v) / SITE_STEP), math.floor(max(v) / SITE_STEP) + 1)]
        self.xs, self.ys = np.array(axis(xs)), np.array(axis(ys))
        self.grid = [(x, y) for y in self.ys.tolist() for x in self.xs.tolist()]        # row by row
        self.px, self.py = np.tile(self.xs, len(self.ys)), np.repeat(self.ys, len(self.xs))
        self._shut, self._legal = {}, {}
        self._far = (None, {})          # (a net, {id of an item of it: every point's distance from it})
        self._core = None               # (`core.Ground`, when there is a compiled core)

    def shut(self, via_type, net):
        """For each grid point: does a via of `net` there certainly break its clearance to copper of another net? All
        reckoned at once in arrays, SURELY on the safe side. The kernel judges every other point (`Kernel.via_legal`
        is the rule; this only saves asking it where the answer is no doubt)."""
        if (via_type, net) not in self._shut:
            board, R = self.kernel.board, self.kernel.rules
            r, _, span, _ = board.via_geometry(via_type)
            out = np.zeros((len(self.ys), len(self.xs)), dtype=bool)
            for it in board.copper:
                on = [name for name in span if name in it.layers]
                if not on or it.net == net:
                    continue
                reach = r + it.radius + min(R.pair(R.clearance(net), it.against(name, True)) for name in on) - SURELY
                x0, y0, x1, y1 = it.bbox            # (of the copper, its radius included)
                i0, i1 = np.searchsorted(self.xs, (x0 - reach, x1 + reach))
                j0, j1 = np.searchsorted(self.ys, (y0 - reach, y1 + reach))
                if i0 < i1 and j0 < j1:
                    px, py = np.tile(self.xs[i0:i1], j1 - j0), np.repeat(self.ys[j0:j1], i1 - i0)
                    out[j0:j1, i0:i1] |= (points_core(px, py, it.core_kind, it.core) < reach).reshape(j1 - j0, i1 - i0)
            self._shut[(via_type, net)] = out.reshape(-1)
        return self._shut[(via_type, net)]

    def legal(self, at, via_type, net):
        ask = (at, via_type, net)
        if ask not in self._legal:
            self._legal[ask] = self.kernel.via_legal(at, via_type, net)
        return self._legal[ask]

    def detours(self, net, source, targets):
        """Every grid point's detour from the copper `source` through it to the copper `targets` (both of `net`), as
        reckoned in arrays."""
        if self._far[0] != net:
            self._far = (net, {})
        far = self._far[1]
        for it in source + targets:
            if id(it) not in far:
                far[id(it)] = _gaps(self.px, self.py, it)
        return sum(np.minimum.reduce([far[id(it)] for it in items]) for items in (source, targets))

    def sites(self, net, source, targets, barred=(), others=()):
        """(the net's via type, [(x, y), ...]): up to SITE_COUNT places where a via of `net` is legal against the copper
        that does not move, by the detour from the copper `source` through the place to the copper `targets`, no two
        nearer than a via and its clearance (nor that near a barred one). others: copper of the net that the via keeps
        its clearance from as from another net's (the net's wires keep apart: `topo.route`)."""
        R = self.kernel.rules
        via_type = R.classes[R.net_class(net)]["via_type"]
        radius = self.kernel.board.via_geometry(via_type)[0]
        apart = 2.0 * radius + R.clearance(net)
        if core.there():                # (the same places, found by the compiled core)
            if self._core is None:
                self._core = core.Ground(self.kernel, self.xs.tolist(), self.ys.tolist())
            return via_type, self._core.sites(via_type, net, apart, source, targets, barred, others, SITE_COUNT)
        no = self.shut(via_type, net).copy()
        rows = no.reshape(len(self.ys), len(self.xs))       # (the same points, row by row)

        def take(at):                   # (a point surely too near a place taken is not looked at again)
            out.append(at)
            i0, i1 = np.searchsorted(self.xs, (at[0] - apart, at[0] + apart))       # (no other point can be that near)
            j0, j1 = np.searchsorted(self.ys, (at[1] - apart, at[1] + apart))
            rows[j0:j1, i0:i1] |= np.hypot(self.xs[i0:i1] - at[0], (self.ys[j0:j1] - at[1])[:, None]) < apart - SURELY
        out = []
        for p in barred:
            take(tuple(p))
        n = len(out)
        for at in _by_detour(self.grid, source, targets, self.detours(net, source, targets), no.__getitem__):
            if len(out) - n == SITE_COUNT:
                break
            if all(math.dist(at, q) >= apart for q in out) and self.legal(at, via_type, net) \
                    and (not others or _gap(at, others) >= apart - radius):
                take(at)
        return via_type, out[n:]


def obstacles(snapshot, vias, names, pad_clearance=None):
    """[{layer name: the via as that layer's obstacle}] for new vias (as the snapshot's), as `board.problem`
    would make them were they the snapshot's next vias."""
    n0 = len(snapshot["vias"])
    # (a via's obstacle is its own copper, hole and class: the board's parts and keep-outs are left out of the asking)
    kernel = Kernel(dict(snapshot, tracks=[], vias=list(vias), parts={}, keepouts=[]), copper="all", pad_clearance=pad_clearance)
    out = [{} for _ in vias]
    for name in names:
        for ob in board.obstacles(kernel, name):
            if ob.key[0] == VIA:
                ob.clearance += board.SURPLUS
                ob.key = (VIA, n0 + ob.key[1])
                out[ob.key[1] - n0][name] = ob
    return out


def plan(snapshot, net, layers, pad_clearance=None, barred=()):
    """One open connection of `net` through at least one new via. layers: [(name, Layer, Sketch)], the live sketch
    of every signal layer over `replay.split`'s fixed copper, the router's wires laid.

    Returns (vias, stands, legs, sites) or None when no such way is found. vias: as the snapshot's, to go at the
    end of its own; stands: [{layer name: the region the via stands in}], one per via; legs: [(layer name, source,
    target)], a source or target being item keys over `split`'s fixed snapshot or the number of one of the new
    vias; sites: the places used. barred: sites not to offer again."""
    full, found, key = replay.parts(snapshot, pad_clearance)
    R = full.rules
    ps = found.get(net, [])
    if len(ps) < 2:
        return None
    source = min(ps, key=len)                       # the smallest part (a lone pad, as a rule) to any of the others
    targets = [it for p in ps if p is not source for it in p]
    via_type, at = Ground(snapshot, pad_clearance).sites(net, source, targets, barred)
    vt = R.via_type(via_type)
    names = [name for name, _, _ in layers]
    if not set(names) <= set(via_span(snapshot, vt["layers"])):     # (a via that is not on every layer: not planned yet)
        return None
    drills = {}
    for j, p in enumerate(at):
        where = [L.mesh.locate(remesh._nm(p)) for _, L, _ in layers]
        if all(L.is_free(t) and remesh._holds(L.mesh, t, remesh._nm(p)) for (_, L, _), t in zip(layers, where)):
            drills[j] = (p, where)
    if not drills:
        return None
    index = [{ob.key: i for i, ob in enumerate(L.obstacles)} for _, L, _ in layers]
    on = lambda items: [(li, index[li][key(it)]) for li, name in enumerate(names) for it in items if name in it.layers]
    clearance = R.clearance(net) + board.SURPLUS
    got = search([sk for _, _, sk in layers], net, R.track_width(net), clearance, on(source), on(targets), drills,
                 (vt["diameter"] / 2.0, clearance), must_drill=True)
    if got is None:
        return None
    segments, drilled, _, _ = got
    make = lambda p: {"net": net, "at": [p[0], p[1]], "diameter": vt["diameter"], "drill": vt["drill"],
                      "layers": list(vt["layers"]), "via_type": via_type, "locked": False}
    legs = []
    for i, (li, _) in enumerate(segments):
        legs.append((names[li],
                     [key(it) for it in source if names[li] in it.layers] if i == 0 else i - 1,
                     [key(it) for it in targets if names[li] in it.layers] if i == len(segments) - 1 else i))
    return ([make(at[site]) for site, _ in drilled], [dict(zip(names, stands)) for _, stands in drilled], legs,
            [at[site] for site, _ in drilled])

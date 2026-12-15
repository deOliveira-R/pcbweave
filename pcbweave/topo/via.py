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
from . import board, remesh, replay
from .sketch import search

SITE_STEP = 0.25                # mm: pitch of the grid sites lie on (chosen: half the smallest via's diameter)
SITE_COUNT = 64                 # sites offered to one search (chosen: a site costs the search a price, not a
                                # mesh, so several times the two dozen that fit when each was an obstacle; the
                                # nearest are tried first and `barred` moves on)
ROUGH = 1e-9                    # mm: more than a detour reckoned in arrays can differ from `_gap`'s (rounding of
                                # coordinates of some hundred mm: about 1e-13)
SURELY = 1e-5                   # mm: a via this much too near copper is too near for the kernel as well (which rounds a
                                # margin to 1e-6 mm and lets GEOM_EPS pass)


def _gap(at, items):
    """From a point to the nearest copper of `items`."""
    return min(max(0.0, core_distance("point", at, it.core_kind, it.core) - it.radius) for it in items)


def _by_detour(grid, source, targets):
    """The grid's points by the detour through them (`_gap` from the source and `_gap` to the targets; equal ones by
    their coordinates), one at a time: a caller that stops early has paid for the points it saw. All the detours are
    reckoned at once in arrays, which may differ from `_gap`'s in the last digits: they only say how far `_gap` itself
    must have been asked before the next point is certain."""
    px, py = np.array([p[0] for p in grid]), np.array([p[1] for p in grid])
    rough = sum(np.minimum.reduce([np.maximum(0.0, points_core(px, py, it.core_kind, it.core) - it.radius)
                                   for it in items]) for items in (source, targets))
    order = np.argsort(rough)
    ready, n = [], 0
    while ready or n < len(order):
        while n < len(order) and (not ready or rough[order[n]] - ROUGH <= ready[0][0]):
            p = grid[order[n]]
            heapq.heappush(ready, (_gap(p, source) + _gap(p, targets), p))
            n += 1
        yield heapq.heappop(ready)[1]


def _shut(kernel, grid, via_type, net):
    """The grid's points where a via of `net` certainly breaks its clearance to copper of another net: all of them
    reckoned at once in arrays, SURELY on the safe side. The kernel judges every other point (`Kernel.via_legal` is
    the rule; this only saves asking it where the answer is no doubt)."""
    R = kernel.rules
    r, _, span, _ = kernel.board.via_geometry(via_type)
    px, py = np.array([p[0] for p in grid]), np.array([p[1] for p in grid])
    shut = np.zeros(len(grid), dtype=bool)
    for it in kernel.board.copper:
        on = [name for name in span if name in it.layers]
        if not on or it.net == net:
            continue
        reach = r + it.radius + min(R.pair(R.clearance(net), it.against(name, True)) for name in on) - SURELY
        x0, y0, x1, y1 = it.bbox            # (of the copper, its radius included)
        near = np.flatnonzero((px > x0 - reach) & (px < x1 + reach) & (py > y0 - reach) & (py < y1 + reach))
        shut[near] |= points_core(px[near], py[near], it.core_kind, it.core) < reach
    return {p for p, no in zip(grid, shut) if no}


def still(snapshot, pad_clearance=None):
    """The kernel `sites` judges a via by: the copper that does not move, under the rules our steps promise."""
    return Kernel(dict(snapshot, tracks=[t for t in snapshot["tracks"] if t["locked"]]), copper="all", rule_set="plan",
                  pad_clearance=pad_clearance)


def sites(snapshot, net, source, targets, pad_clearance=None, barred=(), kernel=None, others=()):
    """(the net's via type, [(x, y), ...]): up to SITE_COUNT places where a via of `net` is legal against the copper
    that does not move, by the detour from the copper `source` through the place to the copper `targets`, no two
    nearer than a via and its clearance (nor that near a barred one). kernel: `still`'s, where the caller has it.
    others: copper of the net that the via keeps its clearance from as from another net's (the net's wires keep
    apart: `topo.route`)."""
    kernel = kernel or still(snapshot, pad_clearance)
    R = kernel.rules
    via_type = R.classes[R.net_class(net)]["via_type"]
    radius = kernel.board.via_geometry(via_type)[0]
    apart = 2.0 * radius + R.clearance(net)
    xs, ys = [p[0] for p in snapshot["outline"]], [p[1] for p in snapshot["outline"]]
    grid = [(r6(i * SITE_STEP), r6(j * SITE_STEP))
            for j in range(math.ceil(min(ys) / SITE_STEP), math.floor(max(ys) / SITE_STEP) + 1)
            for i in range(math.ceil(min(xs) / SITE_STEP), math.floor(max(xs) / SITE_STEP) + 1)]
    out = [tuple(p) for p in barred]
    n = len(out)
    shut = _shut(kernel, grid, via_type, net)
    for at in _by_detour([p for p in grid if p not in shut], source, targets):
        if len(out) - n == SITE_COUNT:
            break
        if all(math.dist(at, q) >= apart for q in out) and kernel.via_legal(at, via_type, net) \
                and (not others or _gap(at, others) >= apart - radius):
            out.append(at)
    return via_type, out[n:]


def obstacles(snapshot, vias, names, pad_clearance=None):
    """[{layer name: the via as that layer's obstacle}] for new vias (as the snapshot's), as `board.problem`
    would make them were they the snapshot's next vias."""
    n0 = len(snapshot["vias"])
    kernel = Kernel(dict(snapshot, tracks=[], vias=list(vias)), copper="all", pad_clearance=pad_clearance)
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
    via_type, at = sites(snapshot, net, source, targets, pad_clearance, barred)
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

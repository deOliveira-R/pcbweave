"""The oracle's answer as data: oracle.json, its prices.json, the cells that block each net and the one-line verdict
(docs/CONTRACTS.md section 7)."""
from __future__ import annotations

import numpy as np

from . import settings as K
from .model import REGION, WALL_LIMIT

ORACLE_SCHEMA = "pcbweave-oracle/1"
PRICES_SCHEMA = "pcbweave-prices/1"
PRICES_SOURCE = "oracle"


def _round(v):
    return round(float(v), K.DECIMALS)


def _limit_place(m, limit):
    """What a limit is and where, for a person: {"kind", "layer" (layer names, joined by "+" for a via pair that spans
    several), "cell": [row, column] (its first cell), "cells" (all its cells), "at": [x, y]}."""
    cells = [list(divmod(c, m.cols)) for c in m.limit_cells[limit]]
    x, y = m.limit_at[limit]
    return {"kind": m.limit_kind[limit], "layer": "+".join(m.layers[k] for k in m.limit_layers[limit]),
            "cell": cells[0], "cells": cells, "at": [_round(x), _round(y)]}


def blocked(router):
    """{net: [{"kind", "layer", "cell", "cells", "at", "overflow"}]}: the over-full limits each net's global route
    takes room in (the places that block it: a cell, two neighbouring cells, a wall or a via pair), in limit order.
    A net whose only trouble is a connection with no path at all lists none (see no_path)."""
    m = router.m
    over = router.overflow_nodes()
    out = {}
    for net in m.nets:
        places = []
        for limit in sorted(router.usage.get(net.name, {})):
            if limit in over:
                place = _limit_place(m, limit)
                place["overflow"] = _round(over[limit])
                places.append(place)
        if places or net.name in router.no_path:
            out[net.name] = places
    return out


def unreached(router, net):
    """Tracks of a net that find no room at all: settings.UNREACHED_TRACKS whole tracks of its class per connection
    with no path."""
    return router.no_path.get(net.name, 0) * K.UNREACHED_TRACKS * net.weight


def oracle_document(router, source, seconds, digest, prices_path="prices.json"):
    """oracle.json: every routed net's layers (top to bottom), length, vias and overflow (its share of the over-full
    limits it takes room in, plus its tracks with no path at all); the nets that do not fit; the score (the total
    of both, so a board with connections that cannot be made never scores 0); the digest of what it judged
    (model.digest)."""
    m = router.m
    over = router.overflow_nodes()
    occ = router.occupancy
    nets, unfittable, lost = {}, [], 0.0
    for net in m.nets:
        used = router.usage.get(net.name, {})
        missing = unreached(router, net)
        share = sum(over[x] * amount / occ[x] for x, amount in used.items() if x in over) + missing
        lost += missing
        # the layers its route uses; a net with no route at all (already joined, or nothing reachable) is on the
        # layers of its own copper
        layers = sorted({m.node_layer[n] for path in router.paths.get(net.name, []) for n in path}) or net.own_layers
        nets[net.name] = {"layers": [m.layers[k] for k in layers], "length": _round(router.length.get(net.name, 0.0)),
                          "vias": len(router.vias.get(net.name, [])), "overflow": _round(share)}
        if share > K.OVERFLOW_EPS:
            unfittable.append(net.name)
    return {"schema": ORACLE_SCHEMA, "source": source, "digest": digest, "seconds": _round(seconds),
            "iterations": router.iterations,
            "score": _round(sum(over.values()) + lost), "prices": prices_path, "nets": nets, "unfittable": unfittable}


def prices_document(router):
    """prices.json (source "oracle") on the oracle's grid, per signal layer: `demand` (tracks the global routes put in
    the cell's regions and walls), `capacity` (tracks that fit across the whole cell: model.cell_capacity) and
    `price`: the lasting price PathFinder learnt for over-use of the limits that cover the cell (their history: the
    Lagrange multipliers of the capacity limits) plus what is still over-full after the last round, the dearest of
    them. 0 where nothing was ever over-full."""
    m = router.m
    over = router.overflow_nodes()
    shape = (m.rows, m.cols)
    demand = np.zeros((len(m.layers),) + shape)
    price = np.zeros_like(demand)
    occ, hist = router.occupancy, router.history
    for limit in np.flatnonzero((occ[:-1] > 0.0) | (hist[:-1] > 0.0)).tolist():
        p = hist[limit] + over.get(limit, 0.0)
        single = m.limit_kind[limit] in (REGION, WALL_LIMIT)
        for c in m.limit_cells[limit]:
            i, j = divmod(c, m.cols)
            for k in m.limit_layers[limit]:
                price[k, i, j] = max(price[k, i, j], p)
                if single:
                    demand[k, i, j] += occ[limit]
    layers = {}
    for k, name in enumerate(m.layers):
        layers[name] = {"price": price[k].round(K.DECIMALS).tolist(),
                        "demand": demand[k].round(K.DECIMALS).tolist(),
                        "capacity": m.cell_capacity[k].round(K.DECIMALS).tolist()}
    return {"schema": PRICES_SCHEMA, "source": PRICES_SOURCE, "iteration": router.iterations,
            "origin": [_round(m.grid.origin[0]), _round(m.grid.origin[1])], "cell": m.grid.cell,
            "shape": list(shape), "layers": layers}


def verdict(oracle):
    """The one-line verdict."""
    n, bad = len(oracle["nets"]), oracle["unfittable"]
    tail = "%d rounds, %.1f s" % (oracle["iterations"], oracle["seconds"])
    if not bad:
        return "oracle: all %d nets fit (%s)" % (n, tail)
    return "oracle: %d of %d nets do not fit: %s (%.2f tracks find no room; %s)" % (
        len(bad), n, ", ".join(bad), oracle["score"], tail)

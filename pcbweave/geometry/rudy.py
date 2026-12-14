"""RUDY: wiring demand per cell from the nets' bounding boxes, and the prices.json it feeds.

RUDY ("Rectangular Uniform wire DensitY", Spindler and Johannes, DATE 2007) guesses where wires will go before any
routing. Each net's wire is assumed to be about as long as the half perimeter of the box around its pads (w + h),
spread evenly over that box. Its wire density is then (w + h) / (w * h) mm of wire per mm² of board. A cell of side c
overlapping the box by area A receives (w + h) / (w * h) * A mm of wire; divided by c, that is the number of tracks
crossing the cell. Summed over nets: the demand, in the same unit as raster.capacity (tracks across a cell).

A net whose pads line up has a box of zero width; its sides are taken as at least one cell (it still crosses the
cells it runs through). Nets with one pad, and plane nets (they reach their plane through vias, not across the
board), have no demand.
"""
from __future__ import annotations

import numpy as np

from .. import snapshot as S

PRICES_SCHEMA = "pcbweave-prices/1"
# price of a cell = its overflow (demand above capacity, in tracks) per track of capacity, with the capacity counted
# as at least this many tracks so a blocked cell gets a finite price (chosen, to be tuned with placement's
# congestion loop)
CAPACITY_FLOOR = 1.0


def net_boxes(snapshot, placement=None, faces=None, skip=None):
    """{net: (x0, y0, x1, y1)} of every net with two pads or more, its pads where `placement` ({ref: [x, y,
    rotation]}, placement.json) and `faces` ({ref: face}) put them (default: where the snapshot has them). skip:
    nets to leave out (default: the plane nets)."""
    snap = S.apply_placement(snapshot, placement or {}, faces) if (placement or faces) else snapshot
    skip = set(snapshot["plane_nets"] if skip is None else skip)
    boxes = {}
    for net, n in snap["nets"].items():
        if net in skip or len(n["pads"]) < 2:
            continue
        pts = [(snap["parts"][ref]["pads"][i]["x"], snap["parts"][ref]["pads"][i]["y"]) for ref, i in n["pads"]]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        boxes[net] = (min(xs), min(ys), max(xs), max(ys))
    return boxes


def _overlap(lo, hi, edges):
    """Length of [lo, hi] inside each interval [edges[k], edges[k+1]]."""
    return np.clip(np.minimum(hi, edges[1:]) - np.maximum(lo, edges[:-1]), 0.0, None)


def demand(grid, boxes):
    """RUDY demand (tracks across each cell), an array of grid.shape, from {net: box}."""
    c = grid.cell
    xe = grid.origin[0] + np.arange(grid.shape[1] + 1) * c
    ye = grid.origin[1] + np.arange(grid.shape[0] + 1) * c
    out = np.zeros(grid.shape)
    for x0, y0, x1, y1 in boxes.values():
        w, h = max(x1 - x0, c), max(y1 - y0, c)
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        ox = _overlap(cx - w / 2.0, cx + w / 2.0, xe)
        oy = _overlap(cy - h / 2.0, cy + h / 2.0, ye)
        out += np.outer(oy, ox) * ((w + h) / (w * h) / c)
    return out


def rudy(snapshot, grid, placement=None, faces=None, skip=None):
    """RUDY demand of a snapshot, or of a candidate placement of it (net_boxes)."""
    return demand(grid, net_boxes(snapshot, placement, faces, skip))


def prices_document(grid, total_demand, capacity, source="rudy", iteration=0):
    """A prices.json (CONTRACTS section 7) from a total demand (RUDY: one array for all layers) and capacity per
    layer ({layer: array}, raster.capacity). The demand is shared among the layers in proportion to their capacity in
    each cell (a cell with no capacity on any layer shares it equally, so it shows as over-full on each). Pass the
    routing layers only (a plane layer has no capacity and would take a share of such cells).
    price = max(0, demand - capacity) / max(capacity, CAPACITY_FLOOR)."""
    total_cap = sum(capacity.values())
    layers = {}
    for name, cap in capacity.items():
        share = np.divide(cap, total_cap, out=np.full_like(cap, 1.0 / len(capacity)), where=total_cap > 0)
        d = total_demand * share
        price = np.maximum(d - cap, 0.0) / np.maximum(cap, CAPACITY_FLOOR)
        layers[name] = {"price": price.round(S.DECIMALS).tolist(), "demand": d.round(S.DECIMALS).tolist(),
                        "capacity": cap.round(S.DECIMALS).tolist()}
    return {"schema": PRICES_SCHEMA, "source": source, "iteration": iteration, "origin": list(grid.origin),
            "cell": grid.cell, "shape": list(grid.shape), "layers": layers}

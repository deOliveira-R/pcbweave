"""Congestion: where do more wires want to cross than there is room for?

Before any routing, RUDY (pcbweave.geometry.rudy) guesses where each net's wire will go: spread evenly over the box
around its pads. Summed over the nets that is the demand per cell of a 0.5 mm grid, in tracks across the cell.
The capacity (pcbweave.geometry.raster.capacity) is how many tracks of the default class fit across the cell on all
routing layers together, less what locked copper, pads, holes, keep-outs and the edge take. Where demand exceeds
capacity the cell is over-full: the router will have to detour or fail there.

Wires go round a pad, so a single cell with no room (a through-hole pad fills it) is not a failure by itself.
Demand and capacity are therefore averaged over the cells within SMOOTH_CELLS of each cell, counting only cells on
the board, before they are compared: a cell is over-full when the neighbourhood is.

The check lists the hot spots (regions of touching over-full cells), the worst first, with the nets that add the
most demand at the worst cell of each. It is a proxy: a proxy must be checked against campaign
results before a decision rests on it, which has not been done yet. Its failure line below is therefore a
deliberate, tunable choice and not a measured limit.
"""
from __future__ import annotations

import numpy as np

from ..geometry import Kernel
from ..geometry import rudy
from ..geometry.raster import Grid, capacity, inside_board, label_regions
from . import finding

OWNER = "D"
ABOUT = 'A guess, before routing, of where more wires want to cross than there is room for.'
NEEDS = ()
USES = ()

# cells each way over which demand and capacity are averaged (chosen: 2, so a 2.5 mm square on the 0.5 mm grid, about
# the size of a part; to be tuned against campaign results)
SMOOTH_CELLS = 2
# the check fails when some neighbourhood is over-full by more than this many tracks (chosen: half a track; to be
# tuned against campaign results, as every proxy)
FAIL_OVERFLOW = 0.5
# the number of hot spots listed, worst first (chosen: enough to see the pattern, few enough to read)
WORST_SPOTS = 10
# the nets named for each hot spot (chosen)
NETS_PER_SPOT = 3
BOX_DECIMALS = 2
VALUE_DECIMALS = 3


def neighbourhood_mean(values, on_board, radius):
    """The mean of `values` over the on-board cells within `radius` cells (a square), at every cell."""
    def box_sum(a):
        padded = np.pad(a, radius + 1)
        c = padded.cumsum(0).cumsum(1)
        k = 2 * radius + 1
        return c[k:, k:][:a.shape[0], :a.shape[1]] - c[:-k, k:][:a.shape[0], :a.shape[1]] \
            - c[k:, :-k][:a.shape[0], :a.shape[1]] + c[:-k, :-k][:a.shape[0], :a.shape[1]]
    n = box_sum(on_board.astype(float))
    return np.divide(box_sum(np.where(on_board, values, 0.0)), n, out=np.zeros(values.shape), where=n > 0)


def run(snapshot, decisions):
    kernel = Kernel(snapshot, copper="locked")
    grid = Grid.over_board(kernel)
    routing = [l["name"] for l in snapshot["layers"] if l["role"] != "plane"]
    cap = sum(capacity(kernel, grid, layers=routing).values())
    boxes = rudy.net_boxes(snapshot)
    dem = rudy.demand(grid, boxes)
    on_board = inside_board(kernel, grid)
    dem = neighbourhood_mean(dem, on_board, SMOOTH_CELLS)
    cap = neighbourhood_mean(cap, on_board, SMOOTH_CELLS)
    over = np.where(on_board, np.maximum(dem - cap, 0.0), 0.0)      # off the board nothing is routed
    labels = label_regions(over > 0.0)
    spots = []
    for k in range(1, int(labels.max()) + 1):
        cells = np.argwhere(labels == k)
        total = float(over[labels == k].sum())
        i, j = max(cells, key=lambda c: over[c[0], c[1]])
        spots.append((total, int(i), int(j), cells))
    spots.sort(key=lambda s: -s[0])
    findings = []
    for total, i, j, cells in spots[:WORST_SPOTS]:
        peak = float(over[i, j])
        x0, y0 = grid.origin[0] + cells[:, 1].min() * grid.cell, grid.origin[1] + cells[:, 0].min() * grid.cell
        x1, y1 = grid.origin[0] + (cells[:, 1].max() + 1) * grid.cell, grid.origin[1] + (cells[:, 0].max() + 1) * grid.cell
        contribution = {n: float(neighbourhood_mean(rudy.demand(grid, {n: b}), on_board, SMOOTH_CELLS)[i, j])
                        for n, b in boxes.items()}
        main = [n for n, v in sorted(contribution.items(), key=lambda kv: -kv[1])[:NETS_PER_SPOT] if v > 0]
        cx, cy = grid.centre(i, j)
        findings.append(finding(
            "warning", "congestion.hot_spot",
            "%d over-full cells (%.1f x %.1f mm); worst at (%.1f, %.1f): %.2f tracks wanted, room for %.2f. Most "
            "demand there: %s"
            % (len(cells), x1 - x0, y1 - y0, cx, cy, dem[i, j], cap[i, j], ", ".join(main) or "none"),
            at=[round(cx, BOX_DECIMALS), round(cy, BOX_DECIMALS)], cell=[i, j],
            box=[round(float(v), BOX_DECIMALS) for v in (x0, y0, x1, y1)]))
    peak_all = float(over.max()) if over.size else 0.0
    failing = peak_all > FAIL_OVERFLOW
    if failing:
        findings.insert(0, finding("error", "congestion.over_limit",
                                   "the worst cell is over-full by %.2f tracks, above the %.2f this check accepts"
                                   % (peak_all, FAIL_OVERFLOW)))
    return {"status": "fail" if failing else "pass",
            "summary": ("%d over-full cells in %d hot spots; worst by %.2f tracks (a proxy, not yet validated against "
                        "campaigns)" % (int((over > 0).sum()), len(spots), peak_all)),
            "metrics": {"cells_over_capacity": int((over > 0).sum()), "hot_spots": len(spots),
                        "peak_overflow_tracks": round(peak_all, VALUE_DECIMALS),
                        "total_overflow_tracks": round(float(over.sum()), VALUE_DECIMALS)},
            "findings": findings}

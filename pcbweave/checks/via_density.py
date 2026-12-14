"""Via density per region: where do vias crowd out the routing?

A via is a hole through every layer. Its pad and the clearance round it are copper-free room on all layers, so a
crowd of vias cuts the board into islands that tracks cannot cross, on the inner layers as well as the outer ones. The
check measures, per region, how much of the region's area the vias take: each via counts as a disc of its pad plus
the clearance of its net class (the room a track cannot use). Discs that overlap are counted once, and only the
part inside the region counts; the share is that area over the region's area on the board.

Regions: the floor-plan zones when zones.json is given (the regions a person plans in), else squares of REGION_SIZE
across the board. A square that is only partly on the board counts only its on-board part.
"""
from __future__ import annotations

import math

import numpy as np

from .. import snapshot as S
from ..geometry import Kernel
from ..geometry.primitives import points_in_polygon
from ..geometry.raster import Grid, inside_board
from . import finding

OWNER = "D"
ABOUT = 'Vias cut through every layer, so a crowd of them leaves wires no way across.'
NEEDS = ()
USES = ("zones",)

# mm: side of a square region when there are no zones (chosen: about the room two ICs take, so a crowd of vias shows
# up as one dense region)
REGION_SIZE = 5.0
# mm: the grid on which a region's on-board area is counted (chosen: 0.1 mm, below one clearance)
AREA_GRID = 0.1
# the check fails when vias take more than this share of a region (chosen: 0.3; to be tuned against campaign
# results, as every proxy. A region at a third is no longer crossable at the fine pitches in use)
MAX_VIA_SHARE = 0.3
# a region with a smaller area on the board than this is not judged (chosen: a quarter of a 5 mm square, so a sliver
# along the edge cannot show a large share from one via)
MIN_REGION_AREA = 6.0
# per cm2: the density is reported in vias per square centimetre
CM2_IN_MM2 = 100.0
VALUE_DECIMALS = 3


def run(snapshot, decisions):
    kernel = Kernel(snapshot)
    rules = kernel.rules
    grid = Grid.over_board(kernel, AREA_GRID)
    on_board = inside_board(kernel, grid)
    X, Y = np.meshgrid(grid.xs(), grid.ys())
    from_zones = bool(decisions.get("zones"))
    if from_zones:
        regions = [(z["name"], points_in_polygon(X, Y, [tuple(p) for p in z["polygon"]]) & on_board,
                    [tuple(p) for p in z["polygon"]]) for z in decisions["zones"]["zones"]]
    else:
        regions = []
        x0, y0, x1, y1 = kernel.board.extent
        nx, ny = math.ceil((x1 - x0) / REGION_SIZE), math.ceil((y1 - y0) / REGION_SIZE)
        for r in range(ny):
            for c in range(nx):
                box = (x0 + c * REGION_SIZE, y0 + r * REGION_SIZE, x0 + (c + 1) * REGION_SIZE,
                       y0 + (r + 1) * REGION_SIZE)
                m = (X >= box[0]) & (X < box[2]) & (Y >= box[1]) & (Y < box[3]) & on_board
                regions.append(("%.0f,%.0f" % (box[0], box[1]), m, [(box[0], box[1]), (box[2], box[1]),
                                                                   (box[2], box[3]), (box[0], box[3])]))
    vias = [tuple(v["at"]) for v in snapshot["vias"]]
    room = np.zeros(on_board.shape, bool)
    for v in snapshot["vias"]:
        r = v["diameter"] / 2.0 + rules.clearance(v["net"])
        i0, j0 = grid.cell_of(v["at"][0] - r, v["at"][1] - r)
        i1, j1 = grid.cell_of(v["at"][0] + r, v["at"][1] + r)
        i0, j0 = max(i0, 0), max(j0, 0)
        window = ((X[i0:i1 + 1, j0:j1 + 1] - v["at"][0]) ** 2 + (Y[i0:i1 + 1, j0:j1 + 1] - v["at"][1]) ** 2) <= r * r
        room[i0:i1 + 1, j0:j1 + 1] |= window
    findings, over, shares, densities, judged = [], 0, [], [], 0
    for name, mask, poly in regions:
        area = float(mask.sum()) * AREA_GRID * AREA_GRID
        if area < MIN_REGION_AREA:
            continue
        judged += 1
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        inside = [at for at in vias if S.inside(at, poly)]
        taken = float((room & mask).sum()) * AREA_GRID * AREA_GRID
        share, density = taken / area, len(inside) / area * CM2_IN_MM2
        shares.append(share)
        densities.append(density)
        if share > MAX_VIA_SHARE:
            over += 1
            findings.append(finding(
                "error", "via_density.crowded",
                "region %s: %d vias take %.0f%% of its %.0f mm2 (%.0f vias per cm2); the limit is %.0f%%"
                % (name, len(inside), share * 100, area, density, MAX_VIA_SHARE * 100),
                box=[round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)],
                **({"zone": name} if from_zones else {})))
    return {"status": "fail" if over else "pass",
            "summary": ("%d of %d regions crowded with vias (above %.0f%% of their area)" % (over, judged, MAX_VIA_SHARE * 100)
                        if over else "no region above %.0f%% via share (fullest %.0f%%)"
                        % (MAX_VIA_SHARE * 100, max(shares, default=0.0) * 100)),
            "metrics": {"regions": judged, "regions_over_limit": over,
                        "max_via_share": round(max(shares, default=0.0), VALUE_DECIMALS),
                        "max_vias_per_cm2": round(max(densities, default=0.0), 1), "vias": len(vias)},
            "findings": findings}

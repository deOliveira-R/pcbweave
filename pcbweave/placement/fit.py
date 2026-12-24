"""Whether a zone's parts can fit in it, and the floor plan's feedback when they did not (an island
that never fits gets a lower target fill).

The floor plan sizes a zone by its parts' courtyards over its free area (zones.json `fill`), but the placer needs
more: the routing gap between courtyards ([placement] gap) and round every fixed part and keep-out, and room a part
can actually stand in (a strip narrower than every courtyard holds none). So a zone at its target fill may not hold
its parts. Measured here on the zone's placer problem:
- usable: mm^2 of the zone that some free part can stand on at all, alone, at some rotation it may take (its
  courtyard off the outline's margin, the keep-outs, the fixed parts with their gap and the reserved sites at known
  places: pcbweave.geometry.standing, the definition the floor plan's room shares);
- courtyards: mm^2 of the free parts' courtyards; with_gap: the same, each grown by half the gap on every side (the
  room each needs among the others);
- cells: mm^2 of the grid cells the courtyards cover at the least (a box w wide holds at least ceil(w / grid) - 1
  cell centres strictly inside it across, at any position); cells_with_gap: the same for the courtyards grown by half the gap;
- reach: mm^2 of the cells within half the gap (in whole cells) of usable ones.

Legality is judged on the placer's grid (the placer's ground: the cells whose centres a courtyard covers; between
free parts, their boxes grown by half the gap may not overlap at all). Three verdicts are then certain, whatever a
placer does: a part that fits nowhere alone; cells above usable (courtyards cover different cells, each inside
usable); and cells_with_gap above reach (grown boxes cover different cells, each within half the gap of a cell its
courtyard covers). Usable is counted generously (a part's other-face copper is left out, and a reserved site that
names a moving part as the one it serves counts as room for every part), so no verdict is claimed when it is not
true; courtyards above usable is not enough, since a courtyard covers fewer
whole cells than its area. Otherwise a zone whose placement kept illegal parts is reported as "no legal placement
found": a placer's failure, likely but not proven to be the zone's size.

The feedback, for every island of a zone that kept illegal parts: a target fill under which the floor plan's next
zone gives the parts room, target = fill x PACKING x usable / with_gap (the zone's fill scaled by how far its parts'
need is over what the placer packs legally), never above the target in force.
"""
from __future__ import annotations

import math

import numpy as np

from pcbweave.placer.board import Board

from ..geometry import standing

# the share of a zone's usable area that the placer fills legally with courtyards grown by half the gap (with_gap /
# usable): the fullest zone of the first board's floor plan that placed with no illegal part (10 seeds)
# was at 0.89; the two that did not were at 1.39 and 1.71, both certainly too small (chosen from that one board, to be
# tuned by campaigns)
PACKING = 0.89
# the share of its fill a zone that kept an illegal part gives up at the least (chosen: a zone measured at 0.87 of its
# usable room, under PACKING, still left a part unplaced and was handed back unchanged; a tenth more room
# each time reaches a placeable fill in the two re-plans the flow allows)
RELIEF = 0.1


def _least(length, g):
    """The fewest grid points (pitch g) strictly inside an interval of this length, wherever it lies: two boxes that
    only touch never share one."""
    return max(0, math.ceil(length / g) - 1)


def measure(prob):
    """{"usable", "courtyards", "with_gap", "cells", "cells_with_gap", "reach" (mm^2), "nowhere": [free parts that
    fit nowhere alone]} of a placer problem (module docstring)."""
    b = Board(prob)
    half = prob["gap"] / 2.0
    grounds = {}                  # (face, margin) -> [free cells, pitch, windows of its parts, their references]
    courtyards, with_gap, cells, cells_gap = 0.0, 0.0, 0.0, 0.0
    for i in b.movable:
        p = b.P[i]
        key = (p["side"], p["edge_margin"], *map(id, b.low_ground[i]))
        if key not in grounds:
            bad, _, g = standing.forbidden(prob, *key[:2])
            for low in b.low_ground[i]:         # (where it is too tall to stand: the same outline and grid, so the same cells)
                bad = bad | np.array(low.bad, dtype=bool)
            grounds[key] = [~bad, g, [], []]
        free, g, wins, refs = grounds[key]
        x0, y0, x1, y1 = b.geom[i][b.rot[i]][0]
        courtyards += (x1 - x0) * (y1 - y0)
        with_gap += (x1 - x0 + 2 * half) * (y1 - y0 + 2 * half)
        cells += _least(x1 - x0, g) * _least(y1 - y0, g) * g * g
        cells_gap += _least(x1 - x0 + 2 * half, g) * _least(y1 - y0 + 2 * half, g) * g * g
        boxes = [b.geom[i][r][0] for r in b.rots[i]]
        wins.append(sorted({standing.cells_of(bx[2] - bx[0], bx[3] - bx[1], g) for bx in boxes}))
        refs.append(b.refs[i])
    area = reach = 0.0
    nowhere = []
    for free, g, wins, refs in grounds.values():
        cover, lost = standing.stand(free, wins)
        nowhere += [refs[k] for k in lost]
        area += int(cover.sum()) * g * g
        k = math.ceil(half / g)
        grown = standing.windows(np.pad(cover, k), 2 * k + 1, 2 * k + 1)[:cover.shape[0], :cover.shape[1]] > 0
        reach += int(grown.sum()) * g * g
    return {"usable": round(area, 2), "courtyards": round(courtyards, 2), "with_gap": round(with_gap, 2),
            "cells": round(cells, 2), "cells_with_gap": round(cells_gap, 2), "reach": round(reach, 2),
            "nowhere": sorted(nowhere)}


def verdict(fit, illegal):
    """A sentence on whether the zone's parts fit (fit: measure()), given the parts its placement left illegal."""
    if fit["nowhere"]:
        return "does not fit: %s fits nowhere in the zone, even alone" % ", ".join(fit["nowhere"])
    if fit["cells"] > fit["usable"]:
        return ("does not fit by %.2f mm2: its courtyards cover at least %.2f mm2 of grid cells and only %.2f mm2 of "
                "the zone can hold any of its parts" % (fit["cells"] - fit["usable"], fit["cells"], fit["usable"]))
    if fit["cells_with_gap"] > fit["reach"]:
        return ("does not fit by %.2f mm2: its courtyards with half the gap round each cover at least %.2f mm2 of grid "
                "cells and only %.2f mm2 lie within half the gap of where its parts can stand"
                % (fit["cells_with_gap"] - fit["reach"], fit["cells_with_gap"], fit["reach"]))
    if illegal:
        return ("no legal placement found: its courtyards with the gap need %.1f mm2 of %.1f mm2 usable (%.2f; the "
                "placer packs %.2f)" % (fit["with_gap"], fit["usable"], fit["with_gap"] / fit["usable"], PACKING))
    return "fits"


def feedback(zone, fit, illegal, target_fill):
    """{island: {"target_fill", "why"}} for every island of a zones.json zone whose placement kept illegal parts
    (none when it placed legally). target_fill: the target in force when the zone does not state its own (board.toml
    [placement] target_fill); a zone that does not state its fill is taken at that target."""
    if not illegal and not fit["nowhere"]:
        return {}
    now = zone.get("target_fill", target_fill)
    scale = PACKING * fit["usable"] / fit["with_gap"] if fit["with_gap"] else 1.0
    filled = zone.get("fill", now)
    # a zone that did not place at this fill gets less, whatever the measure says it could hold
    target = round(min(now, filled * scale, filled * (1.0 - RELIEF)), 3)
    why = verdict(fit, illegal)
    return {isl: {"target_fill": target, "why": why} for isl in zone["islands"]}

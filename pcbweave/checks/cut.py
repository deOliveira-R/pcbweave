"""Check: locked copper walls no pad in (owned by the pre-routes, pcbweave.preroute).

On the first board routed by this method a locked serial line cut a row of status LEDs off: their lines had no way
out between it and the parts around them, and nothing noticed until the router failed. This check asks, for every
surface pad: with ALL locked copper (tracks, vias, through vias on every layer they pass) as walls, along with the
other nets' pads, the keep-outs and the board edge, can its net still get out?

For a pad on a signal layer, the free area around it is found with the geometry kernel's connectivity raster
(pcbweave.geometry.raster.Walls, the thinnest legal track: a router necks down to leave a pad), first in a small
window around the pad. The pad has a way out when that free area holds
- a place where a via of the net's class is legal (planning rules: not in a pad or its paste), or a locked via or a
  through-hole pad of its net: a way to the other layers, or
- every pad of its net, all on this layer: the whole net can join here.
Another pad of the net in the same area is NOT a way out by itself: two pads walled in together are still cut off
from the rest of their net.
When the area has no way out and is closed inside the window, the pad is walled in. When it runs on to the window's
edge, the window is grown (WINDOW_GROWTH) and the pad looked at again, up to the whole board, where the edge strip
closes every area. So an enclosure of any size is found; a pad with a via place close by is settled in the first,
small window.

A walled-in pad is reported (error `cut.walled_in`, naming the pad, its net, the layer and the locked copper around
the enclosure) when locked copper of another net takes part in the walls. An enclosure made of pads and keep-outs
alone is the placement's matter (the pin access check), not locked copper's: it is counted, not reported.

A pad with a drilled hole reaches every layer through it and is never walled in; plane layers carry no tracks and are
not looked at. A layer with no locked copper of another net cannot wall a pad in, so its pads are not examined.
A via place counts as a way out without following the via onto the other layers: an area closed on every layer at
the same spot is not seen.
"""
from __future__ import annotations

import numpy as np

from ..geometry import Kernel, pad_clearances
from ..geometry.items import PAD, SURFACE_KINDS
from ..geometry.primitives import core_distance, point_in_polygon, points_core
from ..geometry.raster import WALL_STEP, Grid, Walls
from ..schemas import technology as T
from . import finding

OWNER = "G"
NEEDS = ()
USES = ("board",)
# mm: the first window looked at around a pad, beyond its copper (chosen, to be tuned: the enclosures found on the
# first board, MCU pins between escape vias and pre-routes, lie within about 1.5 mm of the pad, and most pads find a
# via place this close)
FIRST_WINDOW = 2.0
# how much the window's margin grows each time the pad's free area runs on past it (chosen: doubling reaches the
# whole of a 75 mm board from 2 mm in 6 steps)
WINDOW_GROWTH = 2.0
# cells between two via positions tried inside an area, along rows and columns (chosen: 2 cells of WALL_STEP =
# 0.08 mm, finer than any clearance, so a via that fits is not missed by more than that)
VIA_STRIDE = 2
# via positions tried per batch, nearest the pad first (chosen: most pads find a legal via place in the first batch,
# so the keep-outs and paste openings are looked up only around it)
VIA_BATCH = 256


def _box(it, grow):
    b = it.bbox
    return (b[0] - grow, b[1] - grow, b[2] + grow, b[3] + grow)


def _clip(box, extent):
    return (max(box[0], extent[0]), max(box[1], extent[1]), min(box[2], extent[2]), min(box[3], extent[3]))


def _grid(kernel, window):
    """The window's raster grid. A window that no edge of the outline or of a cut-out crosses, with its centre on the
    board, lies wholly on the board: its board mask (geometry.raster.inside_board) is then all True, and is put in
    the kernel's per-grid cache directly instead of being tested cell by cell against the outline."""
    grid = Grid.over(window, WALL_STEP)
    b = kernel.board
    x0, y0, x1, y1 = window
    square = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    mid = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    if all(core_distance(e.core_kind, e.core, "polygon", square) > 0.0 for e in kernel.edges.near(window)) and \
            point_in_polygon(mid[0], mid[1], b.outline) and not any(point_in_polygon(mid[0], mid[1], c)
                                                                   for c in b.cutouts):
        kernel.board_masks[(grid.origin, grid.cell, grid.shape)] = np.ones(grid.shape, dtype=bool)
    return grid


def _border_labels(labels):
    edge = np.concatenate((labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]))
    return set(int(v) for v in edge[edge > 0])


def _no_via_cells(kernel, grid, ii, jj, via_type):
    """Of cells (ii, jj), those where a via of this type is certainly illegal without asking the kernel: its centre
    within its radius of a keep-out that forbids vias, or (a plain via, planning rules) of a paste opening, on a layer
    it spans. Both are rules of Kernel.via; the kernel judges every other cell."""
    r, _, span, in_pad = kernel.board.via_geometry(via_type)
    span = set(span)
    X, Y = grid.xs()[jj], grid.ys()[ii]
    bad = np.zeros(len(ii), dtype=bool)
    box = (X.min() - r, Y.min() - r, X.max() + r, Y.max() + r)
    blocks = [z for z in kernel.keepouts.near(box) if "vias" in z.info and z.layers & span]
    if kernel.rules.plan and not in_pad:
        blocks += [p for p in kernel.paste.near(box) if p.layers & span]
    for z in blocks:
        bad |= points_core(X, Y, z.core_kind, z.core) < r
    return bad


def _exits(kernel, walls, region, net, pid, layer, via_type):
    """Is there a way out of this free area (module docstring): every pad of the net in it, a through-hole pad or a
    locked via of the net in it, or a legal via place?"""
    b = kernel.board
    g = walls.grid
    pads = b.snapshot["nets"][net]["pads"]
    in_area = [walls.regions_at(tuple(p)) & region for p in pads]
    if all(in_area):
        return True
    for p, inside in zip(pads, in_area):
        if inside and b.snapshot["parts"][p[0]]["pads"][p[1]]["kind"] not in SURFACE_KINDS:
            return True
    lo, hi = g.origin, (g.origin[0] + g.shape[1] * g.cell, g.origin[1] + g.shape[0] * g.cell)
    for it in kernel.copper[layer].near((lo[0], lo[1], hi[0], hi[1])):
        if it.kind == "via" and it.net == net and walls.regions_at(it.core) & region:
            return True
    ii, jj = np.nonzero(np.isin(walls.labels[::VIA_STRIDE, ::VIA_STRIDE], list(region)))
    ii, jj = ii * VIA_STRIDE, jj * VIA_STRIDE
    q = b.snapshot["parts"][pid[0]]["pads"][pid[1]]
    order = np.argsort((g.xs()[jj] - q["x"]) ** 2 + (g.ys()[ii] - q["y"]) ** 2, kind="stable")
    ii, jj = ii[order], jj[order]
    for k in range(0, len(ii), VIA_BATCH):
        bi, bj = ii[k:k + VIA_BATCH], jj[k:k + VIA_BATCH]
        keep = ~_no_via_cells(kernel, g, bi, bj, via_type)
        for i, j in zip(bi[keep], bj[keep]):
            if kernel.via(g.centre(int(i), int(j)), via_type, net).legal:
                return True
    return False


def _walls_of(kernel, walls, region, net, layer):
    """The nets of the locked tracks and vias (not pads) of other nets that border this free area."""
    ii, jj = np.nonzero(np.isin(walls.labels, list(region)))
    g = walls.grid
    reach = kernel.rules.reach + walls.width + walls.slack
    box = (g.xs()[jj].min() - reach, g.ys()[ii].min() - reach, g.xs()[jj].max() + reach, g.ys()[ii].max() + reach)
    return sorted({it.net or "no net" for it in kernel.copper[layer].near(box)
                   if it.kind != PAD and it.net != net})


def _look(kernel, pid, net, layer, via_type):
    """(walled in?, nets of the locked copper around its enclosure, window margin last used) for one pad."""
    b = kernel.board
    it = b.pad_items[pid]
    ext = b.extent
    grow = FIRST_WINDOW
    while True:
        box = _clip(_box(it, grow), ext)
        whole = box == tuple(ext)
        walls = Walls(kernel, net, layer, grid=_grid(kernel, box))
        region = walls.regions_at(pid)
        if region and _exits(kernel, walls, region, net, pid, layer, via_type):
            return False, [], grow
        if not region or whole or not (region & _border_labels(walls.labels)):
            return True, (_walls_of(kernel, walls, region, net, layer) if region else []), grow
        grow *= WINDOW_GROWTH


def walled_pads(kernel, pids=None):
    """(walled, metrics) among pads `pids` (default: every pad) of the kernel's board, its locked copper as walls.
    walled: [((ref, index), [nets of the locked copper around the enclosure])], only enclosures that locked copper
    takes part in; metrics: pads examined, pads enclosed by pads and keep-outs alone, the largest window margin
    needed (module docstring)."""
    b = kernel.board
    snap = b.snapshot
    locked_nets = {layer: set() for layer in b.layers}
    for o in b.copper:
        if o.kind != PAD:
            for layer in o.layers:
                locked_nets[layer].add(o.net)
    walled, examined, by_pads, widest = [], 0, 0, 0.0
    for pid in sorted(b.pad_items if pids is None else pids):
        q = snap["parts"][pid[0]]["pads"][pid[1]]
        net = q["net"]
        if net is None or q["kind"] not in SURFACE_KINDS or len(snap["nets"][net]["pads"]) < 2:
            continue
        layer, = q["layers"]
        if b.layer_role[layer] != "signal" or not (locked_nets[layer] - {net}):
            continue
        examined += 1
        via_type = b.tech["classes"][kernel.rules.net_class(net)]["via_type"]
        shut, nets, grow = _look(kernel, pid, net, layer, via_type)
        widest = max(widest, grow)
        if not shut:
            continue
        if nets:
            walled.append((pid, nets))
        else:
            by_pads += 1
    return walled, {"pads_examined": examined, "pads_enclosed_without_locked_copper": by_pads,
                    "widest_window_mm": widest}


def run(snapshot, decisions):
    tech = T.resolve(snapshot["technology"])
    kernel = Kernel(snapshot, tech, copper="locked", rule_set="plan",
                    pad_clearance=pad_clearances(decisions.get("board")))
    walled, metrics = walled_pads(kernel)
    findings = []
    for (ref, i), nets in walled:
        q = snapshot["parts"][ref]["pads"][i]
        findings.append(finding(
            "error", "cut.walled_in",
            "%s.%s (%s) on %s is walled in: no track gets out past the locked copper of %s and no via fits"
            % (ref, q["number"], q["net"], q["layers"][0], ", ".join(nets)),
            part=ref, pad=[ref, i], net=q["net"], layer=q["layers"][0], at=[q["x"], q["y"]]))
    return {"status": "fail" if findings else "pass",
            "summary": ("%d pads walled in by locked copper" % len(findings)) if findings else
                       "locked copper walls no pad in (%d pads examined)" % metrics["pads_examined"],
            "metrics": dict(metrics, pads_walled_in=len(findings)),
            "findings": findings}

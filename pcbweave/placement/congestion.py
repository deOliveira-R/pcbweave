"""The congestion loop: place, estimate congestion, price the over-full cells, place again.

Convergence criterion: the kept placement's (illegal parts, zone overflow) never rises from one pass to the next,
because every pass after the first starts from the kept placement and replaces it only when it lowers that pair; the
loop stops when the zone overflow is 0 or after PASSES passes.

One pass:
1. place the zone's parts (the placer, several seeds, the best kept: fewest illegal parts, then lowest energy with
   prices). The first pass starts from scratch (the spring guess, RECIPE); every later one starts from the kept
   placement (WARM: a cool anneal that refines it), so what changes between passes is the prices, not the seed's
   whole new layout;
2. put the placement on the snapshot and estimate congestion on the routing grid: RUDY wiring demand (the geometry
   kernel's geometry.rudy) against the tracks that fit across each cell (geometry.raster.capacity, with only locked copper as
   blockage, since the router's own tracks do not exist yet);
3. accept the pass if it lowers (illegal parts, zone overflow) below the kept placement's; while the zone overflow is
   above 0, raise the prices of the cells that carry it and go again.

The zone overflow is the congestion this zone's placement adds, and so can change. Over the cells of the zone where
some track fits (capacity above 0): every net's overflow (demand above capacity) less the baseline, the overflow the
other nets (no pad on a part that moves) would have with the zone's parts absent (their pads and keep-outs taking no
capacity). Neither the other nets' demand nor the locked copper depends on this zone's placement, so the baseline is
measured once, and what is above it comes from the zone's nets wanting room and the zone's parts taking it. Measured
on the first board: one zone's peak demand / capacity of 3.8 sat on cells that locked copper nearly fills
and other nets cross, and no pass moved it; on another, counting only the zone's nets' demand let a pass put pads
on cells the other nets already over-fill, raising every net's overflow from 21.2 to 26.3 while the zone's count
fell.

Prices accumulate (a Lagrange multiplier on each cell's capacity, as in negotiated-congestion routing): after each
pass, every cell adds PRICE_RAISE x its zone overflow in the kept placement per track of capacity (at least
rudy.CAPACITY_FLOOR) to its price on every routing layer, so a cell the kept placement over-fills costs more each pass
until a pass moves the demand off it. Blocked cells (no capacity at all) get no price: no placement frees them.
A price is extra mm of route per mm (CONTRACTS prices.json), so the placer charges it where the demand comes from:
along each net's expected wire (RUDY's: its half perimeter spread over its box), and under the courtyards. Under the
courtyards alone it did not work: on the first board the courtyard prices cost at most 2.5 of an energy
of about 2000 mm and moved no zone's overflow, because the over-full cells are where a zone's wires run, not where
its courtyards stand.

Every pass is reported, with the congestion of the zone (cells whose centre is inside it):
- overflow: the zone overflow (above); overfull: cells where it is above 0;
- peak: the largest demand / capacity of a cell where some track fits, every net counted (above 1 exactly when such a
  cell is over-full); overflow_all: every net's tracks above capacity, summed;
- blocked: cells where no track fits that still have demand (RUDY spreads a net over its whole box), left out of the
  rest.
Capacity counts only locked copper, less the copper the placement problem left out as stale (problem.stale_copper:
joined to a part that moves, laid again after placement).
"""
from __future__ import annotations

import copy
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from . import problem as P, search
from .. import snapshot as S
from ..geometry import Kernel, raster, rudy
from ..geometry.primitives import points_in_polygon
from pcbweave.placer.pipeline import run

# at most this many passes: an island is placed again at most 3 times (chosen)
PASSES = 3
# price added per pass to a cell, per unit of its zone overflow per track of capacity (chosen, to be tuned by
# campaigns: with problem.WIRE_PRICE_WEIGHT 1, a wire through a cell twice over-full then costs twice its length
# there; larger moves wires off faster and disturbs the placement more)
PRICE_RAISE = 1.0
# seeds per pass; the best result is kept (chosen: one per core of a 10-core machine, since
# the seeds run in parallel; the spread between seeds on the first board was as large as the effect of a pass's prices)
SEEDS = 10
# the annealing recipe that placed the first board's zones before this loop existed: island springs x4, start accepting 40 % of
# uphill moves, island bands weight 1, 120 temperatures x 40 moves per part
RECIPE = dict(start="springs", island=4.0, accept0=0.4, bands=1.0, temps=120, per_part=40)
# a zone with one island has no other island to stay compact against: no bands, flat springs
ONE_ISLAND = dict(bands=0.0, island=1.0)
# the passes after the first refine the kept placement: the placer's cool start (README: 5 % of uphill moves accepted,
# a first shift reach of about 2 mm), so the prices move parts locally instead of the whole layout being drawn again
WARM = dict(start="placed", accept0=0.05, window=2.0)
SIGNAL = "signal"           # a snapshot layer role that carries tracks (a plane layer has no routing capacity)


def routing_layers(snapshot):
    return [l["name"] for l in snapshot["layers"] if l["role"] == SIGNAL]


def grid_for(snapshot, prices=None):
    """The congestion grid: that of the prices given, else raster.CELL over the outline."""
    if prices is not None:
        return raster.Grid(prices["origin"], prices["cell"], prices["shape"])
    xs = [p[0] for p in snapshot["outline"]]
    ys = [p[1] for p in snapshot["outline"]]
    return raster.Grid.over((min(xs), min(ys), max(xs), max(ys)), raster.CELL)


def window_mask(grid, polygon):
    """Cells whose centre is inside the polygon (every cell for None)."""
    if polygon is None:
        return np.ones(grid.shape, dtype=bool)
    px, py = np.meshgrid(grid.xs(), grid.ys())
    return points_in_polygon(px, py, polygon)


def without_stale(snapshot, moving):
    """The snapshot with its locked copper that joins a pad of a moving part unlocked (problem.stale_copper's rule,
    on the snapshot's own locked tracks and vias), so a Kernel(copper="locked") no longer counts it."""
    found = [("tracks", k, ("track", t["net"], [], (t["start"], t["end"], t["width"] / 2.0), []))
             for k, t in enumerate(snapshot["tracks"]) if t["locked"]]
    found += [("vias", k, ("via", v["net"], [], (v["at"], v["diameter"] / 2.0), []))
              for k, v in enumerate(snapshot["vias"]) if v["locked"]]
    stale = P.stale_copper(snapshot, [item for _, _, item in found], set(moving))
    out = copy.deepcopy(snapshot)
    for n in stale:
        kind, k, _ = found[n]
        out[kind][k]["locked"] = False
    return out


def zone_nets(snapshot, moving):
    """The nets with a pad on a part that moves."""
    moving = set(moving)
    return {n for n, v in snapshot["nets"].items() if any(ref in moving for ref, _ in v["pads"])}


def baseline(snapshot, grid, moving):
    """Per cell, the overflow of the nets with no pad on a moving part, with the moving parts absent (their pads and
    the keep-outs they own take no capacity): what no placement of them changes."""
    moving = set(moving)
    out = copy.deepcopy(snapshot)
    for ref in moving:
        out["parts"][ref]["pads"] = []
    out["keepouts"] = [z for z in out["keepouts"] if z["part"] not in moving]
    out["copper_zones"] = [z for z in out["copper_zones"] if z["part"] not in moving]
    cap = sum(raster.capacity(Kernel(out, copper="locked"), grid, layers=routing_layers(out)).values())
    nets = zone_nets(snapshot, moving)
    others = {n: b for n, b in rudy.net_boxes(snapshot).items() if n not in nets}
    return np.maximum(rudy.demand(grid, others) - cap, 0.0)


def measure(snapshot, grid, polygon=None, base=None, iteration=0):
    """Congestion of a placed snapshot (module docstring), over the cells whose centre is inside the polygon (every
    cell for None); base: baseline() (default none: every net is the zone's). Returns {"peak", "blocked", "overflow"
    (the zone overflow), "overfull", "overflow_all", "raise" (per cell: zone overflow per track of capacity, 0 off
    the window), "prices" (a prices.json of the measurement, every net counted)}."""
    kernel = Kernel(snapshot, copper="locked")
    cap = raster.capacity(kernel, grid, layers=routing_layers(snapshot))
    demand = rudy.demand(grid, rudy.net_boxes(snapshot))
    total = sum(cap.values())
    mask = window_mask(grid, polygon)
    if not mask.any():
        raise ValueError("the window holds no cell centre of the %g mm grid" % grid.cell)
    open_cells = mask & (total > 0)
    ratio = np.divide(demand, total, out=np.zeros(grid.shape), where=open_cells)
    over = np.maximum(demand - total, 0.0)
    added = over if base is None else np.maximum(over - base, 0.0)
    zone_over = np.where(open_cells, added, 0.0)
    return {"peak": float(ratio.max()), "blocked": int((mask & (total == 0) & (demand > 0)).sum()),
            "overflow": float(zone_over.sum()), "overfull": int((zone_over > 0).sum()),
            "overflow_all": float(over[open_cells].sum()),
            "raise": zone_over / np.maximum(total, rudy.CAPACITY_FLOOR),
            "prices": rudy.prices_document(grid, demand, cap, source="rudy", iteration=iteration)}


def prices_doc(grid, layers, iteration):
    """A prices.json holding the placer's prices ({layer: array})."""
    return {"schema": rudy.PRICES_SCHEMA, "source": "placement", "iteration": iteration, "origin": list(grid.origin),
            "cell": grid.cell, "shape": list(grid.shape),
            "layers": {l: {"price": a.round(S.DECIMALS).tolist()} for l, a in layers.items()}}


def _place_one(args):
    prob, recipe, blocks, rows, seed = args
    r = run(prob, recipe, seed)
    found = search.refine(prob, r["placement"], blocks, rows)
    return seed, dict(found, seed=seed)


def place(prob, blocks=None, rows=(), seeds=SEEDS, recipe=None, jobs=None, first_seed=0):
    """Place a problem with each seed from first_seed on (the placer, then search.refine: the blocks' orders, the
    key parts' turns, no member of `rows` turned); the best result: fewest illegal parts, then lowest energy with
    prices. recipe: RECIPE's keys to change."""
    recipe = {**RECIPE, **(recipe or {}), **({} if prob["rules"]["group_levels"] else ONE_ISLAND)}
    jobs_args = [(prob, recipe, blocks or {}, list(rows), s) for s in range(first_seed, first_seed + seeds)]
    with ProcessPoolExecutor(max_workers=jobs) as ex:
        results = list(ex.map(_place_one, jobs_args))
    key = lambda sr: (len(sr[1]["illegal"]), sr[1]["score"]["energy"] + sr[1]["score"].get("prices", 0.0))  # noqa: E731
    return min(results, key=key)[1]


def _key(p):
    """What a pass is judged by: illegal parts, then the zone overflow."""
    return len(p["illegal"]), p["overflow"]


def loop(snapshot, board, zones=None, access=None, preroutes=None, prices=None, zone=None, passes=PASSES,
         seeds=SEEDS, recipe=None, jobs=None, first_seed=0):
    """The congestion loop on one zone (or, zone None, the whole board). recipe: RECIPE's keys to change (every
    pass; the passes after the first add WARM). Returns {"passes": [per pass: iteration, seed, accepted, illegal,
    energy, peak, blocked, overflow, overfull, overflow_all, placement, faces, prices_in, measured], "kept": index of
    the kept pass, "problem": the last pass's placer problem}."""
    if passes < 1 or seeds < 1:
        raise ValueError("passes (%d) and seeds (%d) must be at least 1" % (passes, seeds))
    grid = grid_for(snapshot, prices)
    current = {l: (np.array(prices["layers"][l]["price"], dtype=float)
                   if prices is not None and l in prices["layers"] else np.zeros(grid.shape))
               for l in routing_layers(snapshot)}
    the_zone = P.find_zone(zones, zone)
    polygon = the_zone["polygon"] if the_zone else None
    if not window_mask(grid, polygon).any():
        raise ValueError("zone %r holds no cell centre of the %g mm congestion grid" % (zone, grid.cell))
    history, kept = [], None
    unlocked = base = None      # the free parts are the same every pass
    for k in range(passes):
        doc = prices_doc(grid, current, k)
        orders = history[kept]["rows"] if kept is not None else None
        built = P.build(snapshot, board, zones, access, preroutes, prices=doc, zone=zone, row_orders=orders)
        prob = built["problem"]
        rec = dict(recipe or {})
        if kept is not None:    # a warm start from the kept placement
            P.start_at(prob, built, history[kept]["placement"])
            rec.update(WARM)
        best = place(prob, built["blocks"], board.get("rows", ()), seeds=seeds, recipe=rec, jobs=jobs,
                     first_seed=first_seed)
        moved = {r: best["placement"][r] for r in built["free"]}
        if unlocked is None:
            unlocked = without_stale(snapshot, built["free"])
            base = baseline(unlocked, grid, built["free"])
        m = measure(S.apply_placement(unlocked, moved, built["faces"]), grid, polygon, base, k)
        p = {"iteration": k, "seed": best["seed"], "illegal": best["illegal"], "rows": best["rows"],
             "rows_not_searched": best["rows_not_searched"], "rows_not_formed": built["rows_not_formed"],
             "turned": best["turned"],
             "energy": best["score"]["energy"], "price_cost": best["score"].get("prices", 0.0),
             "peak": m["peak"], "blocked": m["blocked"], "overflow": m["overflow"], "overfull": m["overfull"],
             "overflow_all": m["overflow_all"],
             "placement": moved, "faces": built["faces"], "prices_in": doc, "measured": m["prices"]}
        p["accepted"] = kept is None or _key(p) < _key(history[kept])
        history.append(p)
        if p["accepted"]:
            kept, raise_ = k, m["raise"]
        if history[kept]["overflow"] == 0:
            break
        for f in current:
            current[f] = current[f] + PRICE_RAISE * raise_
    return {"passes": history, "kept": kept, "problem": prob}


def settled(snapshot, placement, faces, zones, names, prices=None):
    """Each named zone's congestion once every zone stands where it was placed (a zone is measured while the zones
    after it still stand at their centres, problem.park): {zone: {"overflow", "overfull", "overflow_all", "peak",
    "blocked"}}. snapshot: before placement; placement, faces: what placement moved (placement.json, faces)."""
    grid = grid_for(snapshot, prices)
    placed = S.apply_placement(without_stale(snapshot, set(placement) | set(faces)), placement, faces)
    out = {}
    for name in names:
        z = P.find_zone(zones, name)
        moving = [r for r, p in snapshot["parts"].items() if not p["fixed"] and p["island"] in z["islands"]]
        m = measure(placed, grid, z["polygon"], baseline(placed, grid, moving))
        out[name] = {k: m[k] for k in ("overflow", "overfull", "overflow_all", "peak", "blocked")}
    return out


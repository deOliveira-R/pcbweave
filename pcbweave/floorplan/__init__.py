"""The floor plan, the first step: one zone per island, sized from what the island needs and
arranged by searching every slicing arrangement.

    from pcbweave import floorplan
    result = floorplan.plan(snapshot, board, access=None, previous=None, preroutes=None)
    result.zones        # zones.json (schema pcbweave-zones/1), validated
    result.breakdown    # the score, each island's numbers, each net's share, what the search pruned
    result.fits         # False: no arrangement holds every island at its target fill (the breakdown says why)
    floorplan.score(snapshot, board, zones, access=None, previous=None, preroutes=None)
                        # a given zones.json under the same objective: the breakdown, plus "notes" (the search's
                        # rules each zone breaks) and "space" (whether the search could have built it, judge.py)

    pcbweave floorplan SNAPSHOT --board BOARD.toml [--access access.json]
        [--preroutes preroutes.json] [--previous zones.json] -o zones.json [--breakdown floorplan.json]
    pcbweave floorplan SNAPSHOT --board BOARD.toml --score A.json [--score B.json ...]

In plain words:
1. **Need.** Each island with free parts needs room: the courtyards of its free parts, plus the access sites reserved
   for them, divided by its target fill (board.toml; a previous zones.json may have lowered it, see CONTRACTS.md
   zones.json). An island whose parts are all fixed gets no zone: nothing of it is placed.
2. **Room.** Each face is a raster on the placer's own grid (masks.py). A zone may only use cells fully on the board,
   the edge margin away from the edge, and clear of keep-outs. Its usable area is the placer's room
   (pcbweave.geometry.standing, the definition placement's fit measure uses): cells some free part of the island can
   stand on by the placer's rules, clear of fixed parts and keep-outs grown by the placer's gap, of locked copper
   (preroutes.json, assigned sites) and of the sites reserved at known places (access.json).
3. **Arrangement.** Every slicing arrangement is tried with branch and bound (search.py), both faces together because
   nets cross from face to face. Fixed parts pin their islands: a cut never separates an island from them. The score
   is the estimated length of the nets (search.py): a zone's end of a net is its centre, stretched by how far its
   pins of that net spread over the zone, so a zone that tears its island apart pays in the island's own nets.
   No zone may be a strip (settings.MAX_ZONE_ASPECT). "proven_optimal" in the breakdown means the search visited every
   slicing tree (every grouping of the islands, both directions of every line, each line at each of its places:
   room shared by need, and settings.CUT_LINES places from one side at its need to the other, search.py) within its node budget, so it is the best of those trees
   under this score, not of every possible floor plan (score() says whether a given plan is one of those trees).
4. **Outline.** Each zone's cells become one rectilinear polygon (shapes.py).
5. **Not enough room.** When no arrangement fits, the reasons are counted, each face's room is compared with its
   islands' need, and the search runs again allowing over-full zones, to show the least-bad plan with its numbers.
"""
from __future__ import annotations

from dataclasses import dataclass

from .. import schemas
from ..snapshot import FACES
from . import settings
from .inputs import Problem
from .judge import given_leaves, space
from .search import Search, rasters_for
from .shapes import outline

__all__ = ["plan", "score", "Result", "Problem"]


@dataclass
class Result:
    zones: dict
    breakdown: dict
    fits: bool


def _r(v, d=settings.SCORE_DECIMALS):
    return round(float(v), d)


def plan(snapshot, board, access=None, previous=None, preroutes=None, budget=settings.NODE_BUDGET):
    p = Problem(snapshot, board, access, previous, preroutes)
    rasters = rasters_for(p)
    faces, problems = {}, []
    for f in FACES:
        zoned = [n for n in p.zoned if p.islands[n].face == f]
        if not zoned:
            continue
        R = rasters[f]
        room = R.room_of(R.root) if R.root else 0.0
        need = sum(p.islands[n].need for n in zoned)
        faces[f] = {"islands": zoned, "room": _r(room), "need": _r(need)}
        if need > room + settings.AREA_EPS:
            problems.append("face %s: its zones need %.2f mm2 at their target fills, it offers %.2f mm2 (%.2f short): %s"
                            % (f, need, room, need - room, ", ".join("%s %.2f" % (n, p.islands[n].need) for n in zoned)))
    tasks = [(f, rasters[f].root, tuple(faces[f]["islands"])) for f in faces]
    search = Search(p, rasters, relaxed=False, budget=budget)
    best = search.run(tasks) if not problems else None
    strict = search
    if best is None:
        if not problems and not strict.exhausted:
            problems.append("no arrangement found within the search budget of %d nodes (the search did not finish)"
                            % budget)
        elif not problems:
            problems.append("no slicing arrangement holds every zone at its target fill (pruned: %s)"
                            % ", ".join("%s %d" % kv for kv in sorted(strict.pruned.items())))
        search = Search(p, rasters, relaxed=True, budget=budget)
        best = search.run(tasks)
    fits = not problems
    zones = _zones_doc(p, rasters, best[1] if best else {}, fits)
    breakdown = _breakdown(p, search, strict, best, faces, problems, fits)
    return Result(zones, breakdown, fits)


def _zones_doc(p, rasters, leaves, fits):
    out = []
    for name in sorted(leaves, key=lambda n: (FACES.index(leaves[n].face), n)):
        lf, it = leaves[name], p.islands[name]
        R = rasters[lf.face]
        poly = outline(lf.cells, (R.x_at(lf.rect[2]), R.y_at(lf.rect[0])), R.grid.cell)
        area = round(lf.area, settings.AREA_DECIMALS)
        parts = round(it.parts_area, settings.AREA_DECIMALS)
        res = round(it.reserved, settings.AREA_DECIMALS)
        out.append({"name": name, "face": lf.face, "polygon": poly, "islands": [name], "target_fill": it.target,
                    "area": area, "demand": {"parts": parts, "reservations": res},
                    "fill": round((parts + res) / area, settings.FILL_DECIMALS)})
    doc = {"schema": "pcbweave-zones/1",
           "source": "pcbweave.floorplan (zones sized from need, slicing arrangement by branch and bound)%s"
                     % ("" if fits else "; INFEASIBLE: best effort with over-full zones"),
           "island_target_fill": dict(sorted(p.island_target_fill.items())), "zones": out}
    return schemas.validate("zones", doc)


def score(snapshot, board, zones, access=None, previous=None, preroutes=None):
    """A given zones.json judged by the floor plan's own objective (the breakdown plan() writes, without the search's
    counts), with "notes": {zone: [rules of the search it breaks]} and "space": whether the search could have built
    it (judge.py). Answers "why is plan A better than plan B" term by term and net by net."""
    p = Problem(snapshot, board, access, previous, preroutes)
    rasters = rasters_for(p)
    search = Search(p, rasters, relaxed=True)      # relaxed: an over-full zone is scored (overflow), not refused
    leaves, notes = given_leaves(p, rasters, zones)
    doc = {"source": zones.get("source", "")}
    doc.update(_scored(p, search, leaves))
    doc["notes"] = notes
    doc["space"] = space(Search(p, rasters), leaves, notes)
    return doc


def _scored(p, search, leaves):
    """The score of finished zones, per term, per net and per island."""
    per_net = []
    ends, gaps = search._boxes((), leaves)
    t = search.scorer.terms(ends, gaps, leaves, per_net)
    overflow = sum(lf.overflow for lf in leaves.values())
    doc = {"weights": {"spread": settings.SPREAD, "separation": settings.SEPARATION_WEIGHT,
                       "overflow": settings.OVERFLOW_WEIGHT},
           "score": {"total": _r(search.scorer.total(t, overflow)), "wire": _r(t["wire"]),
                     "separation": _r(t["separation"]), "overflow": _r(overflow)},
           "nets": [{"net": n.name, "weight": _r(n.weight), "islands": dict(zip(n.islands, n.pins)), "wire": _r(w)}
                    for n, (_, w) in sorted(zip(p.nets, per_net), key=lambda e: (-e[1][1], e[0].name)) if w > 0],
           "separation": [{"dirty": d, "fragile": f, "range": rng} for d, f, rng in p.separation]}
    doc["islands"] = _islands(p, leaves)
    return doc


def _islands(p, leaves):
    isl = {}
    for name, it in sorted(p.islands.items()):
        e = {"face": it.face, "zone": name in leaves, "free_parts": len(it.free), "fixed_parts": len(it.fixed),
             "target_fill": it.target}
        if it.free:
            e.update(parts_area=_r(it.parts_area), reserved=_r(it.reserved), escape_band=_r(it.band), need=_r(it.need))
        if name in leaves:
            lf = leaves[name]
            e.update(area=_r(lf.area), fill=_r(lf.demand / lf.area, settings.FILL_DECIMALS),
                     overflow=_r(lf.overflow), centre=[_r(v) for v in lf.centre], box=[_r(v) for v in lf.box],
                     extent=[_r(v) for v in lf.extent])
        isl[name] = e
    return isl


def _breakdown(p, search, strict, best, faces, problems, fits):
    doc = {"status": "fits" if fits else "infeasible", "problems": problems,
           "proven_optimal": bool(best) and search.exhausted,
           "nodes": search.nodes + (strict.nodes if strict is not search else 0),
           "pruned": dict(sorted(strict.pruned.items())), "faces": faces}
    if best:
        doc.update(_scored(p, search, best[1]))
    else:
        doc["islands"] = _islands(p, {})
    return doc

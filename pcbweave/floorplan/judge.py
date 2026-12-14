"""A given floor plan (any zones.json: a hand plan, an earlier run's) seen by the floor plan's own model: its zones as
the search would score them, and whether the search could have built it at all.

- **Zones.** Each zone becomes the cells of its face's raster (masks.py) whose centre lies inside its polygon and on
  which a zone may lie; each island with free parts in it is then judged as the search judges a zone
  (search.make_leaf): usable area, fill against its target, its parts fitting the shape, its fixed parts on it.
- **Space.** The search builds slicing plans only, a few line positions per grouping (search.Search.cut). The given
  zones of each face are split recursively by a straight line that no zone crosses; for each such cut the lines the
  search would draw for the same grouping (search.py, "Where a cut goes") are compared with the given gap between
  the zones, or the reason the
  search has no such cut is given. A group of zones that no straight line separates is named: the plan is then not
  a slicing plan. A plan is inside the search's space when it is a slicing plan, every line lies where the search
  would draw it, and no zone breaks a rule of the search.
"""
from __future__ import annotations

import numpy as np

from ..geometry.primitives import points_in_polygon
from ..snapshot import FACES
from . import settings
from .search import DIRECTIONS, make_leaf


def given_leaves(p, rasters, zones):
    """(leaves {island: Leaf}, notes {zone: [reasons it breaks the search's rules]}) of a zones.json. Every island
    with free parts must have a zone (ValueError otherwise: its nets could not be scored)."""
    leaves, notes, masks = {}, {}, {}
    for z in zones["zones"]:
        R = rasters[z["face"]]
        if z["face"] not in masks:
            masks[z["face"]] = np.meshgrid(R.grid.xs(), R.grid.ys())
        X, Y = masks[z["face"]]
        cells = R.may & points_in_polygon(X, Y, [tuple(q) for q in z["polygon"]])
        why = notes.setdefault(z["name"], [])
        zoned = [i for i in z["islands"] if i in p.zoned]
        if len(zoned) > 1:
            why.append("holds several islands with free parts (%s): the search gives each its own zone; each is "
                       "judged on the whole zone" % ", ".join(zoned))
        if not cells.any():
            why.append("no cell a zone may take")
            continue
        rows, cols = np.nonzero(cells)
        rect = (int(rows.min()), int(rows.max()) + 1, int(cols.min()), int(cols.max()) + 1)
        piece = cells[rect[0]:rect[1], rect[2]:rect[3]]
        for i in zoned:
            if p.islands[i].face != z["face"]:
                why.append("%s: its free parts are on face %s" % (i, p.islands[i].face))
            lf, bad = make_leaf(R, p.islands[i], rect, piece, p.zone_margin)
            why.extend("%s: %s" % (i, b) for b in bad)
            if lf is None:
                continue
            if lf.overflow > settings.AREA_EPS:
                why.append("%s: over its target fill %.2f (fill %.3f)" % (i, p.islands[i].target, lf.demand / lf.area))
            leaves[i] = lf
    missing = sorted(set(p.zoned) - set(leaves))
    if missing:
        raise ValueError("the plan has no usable zone for islands with free parts: %s" % ", ".join(missing))
    return leaves, {k: v for k, v in notes.items() if v}


def space(search, leaves, notes):
    """Whether the search could build this plan: per face, its cuts (see the module docstring), and no zone breaking
    one of the search's rules (notes, from given_leaves). Returns {"slicing": bool, "in_space": bool, "faces": {face:
    {"slicing", "cuts": [...], "interlocked": [[islands], ...]}}}: "interlocked" names each group of zones that no
    straight line separates, below the cuts that do separate them from the rest."""
    p, rasters = search.p, search.rasters
    out = {}
    for f in FACES:
        R = rasters[f]
        zoned = tuple(n for n in p.zoned if p.islands[n].face == f)
        if not zoned or R.root is None:
            continue
        # each zone of the face once (several islands may share one), as the cell ranges of its cells
        groups = {}
        for i in zoned:
            lf = leaves[i]
            r0, c0 = lf.rect[0], lf.rect[2]
            ii, jj = np.nonzero(lf.cells)
            span = (r0 + int(ii.min()), r0 + int(ii.max()) + 1, c0 + int(jj.min()), c0 + int(jj.max()) + 1)
            groups.setdefault(span, []).append(i)
        cuts, interlocked = _split(search, (f, R.root, zoned), [(s, tuple(g)) for s, g in groups.items()])
        out[f] = {"slicing": not interlocked, "cuts": cuts, "interlocked": interlocked}
    slicing = all(v["slicing"] for v in out.values())
    return {"slicing": slicing,
            "in_space": slicing and not notes and all(c["same"] for v in out.values() for c in v["cuts"]),
            "faces": out}


def _split(search, task, zones):
    """(cuts, interlocked) of a slicing tree of the zones of task's piece: each cut compared with the search's line for
    the same grouping (see the module docstring); interlocked: the groups of zones no straight line separates. Of the
    trees the zones allow (one per order of their cuts), the one with the fewest interlocked groups, then the fewest
    cuts unlike the search's."""
    if len(zones) < 2:
        return [], []
    f, rect, islands = task
    R = search.rasters[f]
    best = None
    for d in DIRECTIONS:
        lo, hi = (2, 3) if d == "V" else (0, 1)
        at = R.x_at if d == "V" else R.y_at
        order = sorted(zones, key=lambda z: (z[0][lo], z[0][hi]))
        reach = order[0][0][hi]
        for k in range(1, len(order)):
            if order[k][0][lo] >= reach:          # every zone before k ends before zone k starts: a gap
                left = {i for _, g in order[:k] for i in g}
                L = tuple(i for i in islands if i in left)
                Rt = tuple(i for i in islands if i not in left)
                gap = (reach, order[k][0][lo])
                c = search.cut(task, L, Rt, d)
                entry = {"direction": d, "left": list(L), "right": list(Rt),
                         "gap": [round(at(gap[0]), settings.SCORE_DECIMALS), round(at(gap[1]), settings.SCORE_DECIMALS)]}
                if isinstance(c, str):
                    entry.update(same=False, search=None, why=c)
                    line = gap[0]
                else:
                    lines = [cc[1][1][3] if d == "V" else cc[1][1][1] for cc in c]
                    inside = [v for v in lines if gap[0] <= v <= gap[1]]
                    entry.update(same=bool(inside), search=[round(at(v), settings.SCORE_DECIMALS) for v in lines])
                    line = inside[0] if inside else min(max(lines[0], gap[0]), gap[1])
                r0, r1, c0, c1 = rect
                if d == "V":
                    a, b = (r0, r1, c0, line), (r0, r1, line, c1)
                else:
                    a, b = (r0, line, c0, c1), (line, r1, c0, c1)
                lc, li = _split(search, (f, a, L), order[:k])
                rc, ri = _split(search, (f, b, Rt), order[k:])
                cuts, interlocked = [entry] + lc + rc, li + ri
                rank = (len(interlocked), sum(not c["same"] for c in cuts))
                if best is None or rank < best[0]:
                    best = (rank, cuts, interlocked)
            reach = max(reach, order[k][0][hi])
    if best is None:
        return [], [[i for i in islands]]
    return best[1], best[2]

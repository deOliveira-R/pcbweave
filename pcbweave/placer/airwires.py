"""Airwires: the straight lines a placement is judged by before anything is routed. A net's airwires are the edges of
the minimum spanning tree over its pads; two airwires of different nets that cross mark a place where one of the two
wires must change layer or go round. One definition, for the energy (`terms.Crossings`), the score and the plots."""
from __future__ import annotations

from .geometry import mst_edges, segments_cross


def net_airwires(pts):
    """The airwires of a net with pads at `pts`: [(box, p, q)], box = (x0, y0, x1, y1) round the segment p-q. Pads
    on one spot have no airwire between them."""
    out = []
    for a, c in mst_edges(pts):
        p, q = pts[a], pts[c]
        if p != q:
            out.append(((min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])), p, q))
    return out


def crossing_pairs(mine, others):
    """(crossing pairs, pairs compared) between the airwires `mine` and those of each net of `others` (one list of
    airwires a net). The second number is the work done."""
    count = compared = 0
    for ba, pa, qa in mine:
        for net in others:
            for bc, pc, qc in net:
                compared += 1
                if ba[2] < bc[0] or bc[2] < ba[0] or ba[3] < bc[1] or bc[3] < ba[1]:
                    continue
                if segments_cross(pa, qa, pc, qc):
                    count += 1
    return count, compared


def crossings_among(nets):
    """(crossing pairs, pairs compared) among the nets of `nets`, one list of airwires a net."""
    count = compared = 0
    for k, mine in enumerate(nets):
        c, w = crossing_pairs(mine, nets[k + 1:])
        count += c
        compared += w
    return count, compared

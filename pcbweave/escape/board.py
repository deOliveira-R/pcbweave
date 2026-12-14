"""What the escape planner and the pin_access check read off a board: which signals change face, which nets have a
plane, where each signal is going, and the package's own body. Plain geometry on the snapshot (docs/CONTRACTS.md section 3); nothing here
solves anything. (A pin map is put on a board by pcbweave.snapshot.planned.)
"""
from __future__ import annotations

import heapq
import math

from .. import snapshot as S
from ..geometry.primitives import segment_polygon
from ..schemas import OUTER_LAYER


# the stage of a board.toml pour that is a plane (docs/CONTRACTS.md section 5): the pre-routes lay it on its plane layer
def own_layer(part):
    """The outer copper layer of the part's face: where its surface pads are."""
    return OUTER_LAYER[part["face"]]


def changes_face(snapshot, ref, net):
    """Does this net, leaving part `ref`, have to change face? It does when some other pad of the net has copper only
    on the opposite outer layer (a through-hole pad reaches both faces and does not count): the package is in the way
    on its own face, so the pin needs a via next to it."""
    part = snapshot["parts"][ref]
    mine = own_layer(part)
    other = OUTER_LAYER[S.other_face(part["face"])]
    for r, i in snapshot["nets"][net]["pads"]:
        if r == ref:
            continue
        layers = snapshot["parts"][r]["pads"][i]["layers"]
        if other in layers and mine not in layers:
            return True
    return False


def polygon_centre(poly):
    """The centroid (centre of area) of a simple polygon."""
    a = cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        c = x0 * y1 - x1 * y0
        a += c
        cx += (x0 + x1) * c
        cy += (y0 + y1) * c
    if a == 0.0:
        raise ValueError("a zone polygon has no area")
    return (cx / (3.0 * a), cy / (3.0 * a))


def destinations(snapshot, ref, net, zones=None):
    """Where a net leaving part `ref` is going: one point per other pad of the net. With a placement (zones None):
    the pads themselves. Before placement (zones: a zones.json document): a fixed part's pads where they stand, a free
    part's at the centre of the zone that holds its island."""
    centre = {}
    if zones is not None:
        for z in zones["zones"]:
            c = polygon_centre([tuple(p) for p in z["polygon"]])
            for isl in z["islands"]:
                centre[isl] = c
    out = []
    for r, i in snapshot["nets"][net]["pads"]:
        if r == ref:
            continue
        part = snapshot["parts"][r]
        if zones is None or part["fixed"]:
            q = part["pads"][i]
            out.append((q["x"], q["y"]))
        elif part["island"] in centre:
            out.append(centre[part["island"]])
        else:
            raise ValueError("part %s (net %s): its island %s is in no zone of the floor plan" % (r, net, part["island"]))
    return out


class Body:
    """The package as an obstacle on its own face: a track on that face goes around it, not across it. `inner`: the
    box through the pin pads' centres (a track crossing it would cross pads); `corners`: the corners of the box round
    the pads' outer ends, the turning points of a path around the package. Both in the board frame. pads: the
    indices of the package's pins."""

    def __init__(self, part, pads):
        lib = [part["pads"][i] for i in pads]
        xs, ys = [p["at"][0] for p in lib], [p["at"][1] for p in lib]
        inner = [(min(xs), min(ys)), (max(xs), min(ys)), (max(xs), max(ys)), (min(xs), max(ys))]
        lib_part = dict(part, face="F", x=0.0, y=0.0, rotation=0.0)
        pts = [q for p in lib for q in S.pad_outline(lib_part, dict(p, x=p["at"][0], y=p["at"][1]))]
        ox, oy = [q[0] for q in pts], [q[1] for q in pts]
        outer = [(min(ox), min(oy)), (max(ox), min(oy)), (max(ox), max(oy)), (min(ox), max(oy))]
        self.inner = [tuple(S.to_board(part, p)) for p in inner]
        self.corners = [tuple(S.to_board(part, p)) for p in outer]

    def blocked(self, a, b):
        return segment_polygon(a, b, self.inner) == 0.0

    def path_length(self, a, b):
        """The shortest path from a to b that does not cross the package (through its corners when needed). A point
        inside the package's box (before placement, the centre of the package's own zone) stands for "round the
        package": the straight distance."""
        if S.inside(a, self.inner) or S.inside(b, self.inner) or not self.blocked(a, b):
            return math.dist(a, b)
        nodes = [a, b] + self.corners
        best, todo, done = {0: 0.0}, [(0.0, 0)], set()
        while todo:
            d, i = heapq.heappop(todo)
            if i in done:
                continue
            if i == 1:
                return d
            done.add(i)
            for j in range(len(nodes)):
                if j not in done and not self.blocked(nodes[i], nodes[j]):
                    nd = d + math.dist(nodes[i], nodes[j])
                    if nd < best.get(j, math.inf):
                        best[j] = nd
                        heapq.heappush(todo, (nd, j))
        raise ValueError("no path around the package from %s to %s" % (a, b))


def fixed_pads(part, route):
    """The pads a part whose pins are fixed (no [mcu.<ref>]) escapes by its board.toml escape `route`: the route's
    `pads`, else every numbered copper pad with a net. Pad numbers, in the part's order."""
    if "pads" in route:
        return list(route["pads"])
    used = (q["number"] for q in part["pads"] if q["net"] is not None and q["layers"] and q["number"])
    return list(dict.fromkeys(used))

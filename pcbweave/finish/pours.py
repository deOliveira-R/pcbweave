"""The finish pours and what their fill covers.

The pours are the preroutes.json zones of stage `finish` (board.toml `pour` intents with `stage = "finish"`, derived
by the pre-routes like every other zone). They go on the routed board through the writer, as a pre-routes document
holding only them (the writer only adds: the rest of preroutes.json is on the board already).

Fills: the filled copper KiCad computed for each zone (kicad_finish.py fills), which a snapshot does not hold.
"""
from __future__ import annotations

from ..geometry.primitives import point_in_polygon, point_polygon_edges
from ..preroute.derive import PREROUTES_SCHEMA

STAGE = "finish"       # the zone stage laid after routing (CONTRACTS section 7, preroutes.json)


def finish_zones(preroutes):
    """A pre-routes document with only the `finish` zones of `preroutes`."""
    return {"schema": PREROUTES_SCHEMA, "source": "the finish zones of %s" % preroutes.get("source", "preroutes.json"),
            "tracks": [], "vias": [], "zones": [z for z in preroutes.get("zones", []) if z["stage"] == STAGE]}


class Fills:
    """Filled copper by (net, layer), from kicad_finish.py fills."""

    def __init__(self, doc):
        self.by = {}
        for z in doc["zones"]:
            self.by.setdefault((z["net"], z["layer"]), []).extend(z["polygons"])

    def distance(self, net, layer, p):
        """Distance from p to the fill of `net` on `layer`: 0 inside it, inf when there is none."""
        best = float("inf")
        for piece in self.by.get((net, layer), ()):
            hole = next((h for h in piece["holes"] if point_in_polygon(p[0], p[1], h)), None)
            if hole is not None:
                d = point_polygon_edges(p[0], p[1], hole)
            elif point_in_polygon(p[0], p[1], piece["outline"]):
                return 0.0
            else:
                d = point_polygon_edges(p[0], p[1], piece["outline"])
            best = min(best, d)
        return best

    def depth(self, net, layer, p):
        """How far inside the fill of `net` on `layer` p lies (the distance to its nearest edge, a hole's included),
        or 0 when the fill does not hold it."""
        for piece in self.by.get((net, layer), ()):
            if point_in_polygon(p[0], p[1], piece["outline"]) and \
                    not any(point_in_polygon(p[0], p[1], h) for h in piece["holes"]):
                return min([point_polygon_edges(p[0], p[1], piece["outline"])] +
                           [point_polygon_edges(p[0], p[1], h) for h in piece["holes"]])
        return 0.0

    def layers_holding(self, net, p, radius):
        """The layers whose fill of `net` holds the whole disc of this radius around p."""
        return sorted({layer for (n, layer) in self.by if n == net and self.depth(net, layer, p) >= radius})

    def other_nets(self, net):
        """Every (net, layer) with a fill of a net other than `net`."""
        return [key for key in self.by if key[0] != net]

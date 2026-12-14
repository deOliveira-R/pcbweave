"""Stitching vias: a board.toml `stitching` intent (net, pitch, via_type?) becomes vias of that net on a grid, joining
its pours to its plane, wherever a via is legal and does its job.

A grid point (sites.in_region over the outline, the grid at multiples of `pitch`) gets a via when:
- the geometry kernel finds the via legal under the planning rules, on the board as it stands after the pours (the
  router's copper and the pre-routes are obstacles; zones are not, the kernel never counts them);
- the net's fill holds the via's whole disc on an outer layer (a via there joins that face's pour) and on at least
  trim.VIA_MIN_LAYERS layers in all (else KiCad reports it dangling). The whole disc, not only the centre KiCad's
  connection rule needs: a centre on the fill's very edge would join or not by a rounding. The fill is KiCad's, read after the pours were
  filled (kicad_finish.py fills), so islands the filler removed and the fill's clearances count;
- no other net's fill comes within the via's reach (its radius and the larger of the zone's and the via's
  clearance) on a layer it spans: the kernel does not see zones, and a via there would cut a hole in that net's copper
  when the zones are refilled.

- its centre lies COURTYARD_MARGIN or more outside every part's courtyard, on either face: the old hand pipeline
  kept stitching from under parts, and the kernel does not.

The old hand pipeline's stitching also kept 1.5 mm from the edge and 0.5 mm plus a via from every via. Those are
left out: the edge is the kernel's (router strip) and the pour's own clearance; the kernel keeps holes apart, and a
stitching via beside another via of its net only adds copper.
"""
from __future__ import annotations

from .. import snapshot as S
from ..geometry import Kernel, pad_clearances
from ..geometry.primitives import point_polygon
from ..geometry.sites import in_region
from .trim import VIA_MIN_LAYERS

KIND = "stitching"     # the board.toml route kind
# mm: a stitching via's centre keeps this far outside every courtyard (as the old hand pipeline: no via within 0.3 mm
# of a part's box; on the first flow board 10 of 14 grid vias stood under a part without it)
COURTYARD_MARGIN = 0.3


def routes(board):
    return [r for r in (board or {}).get("routes", []) if r["kind"] == KIND]


def via_type(route, tech, snapshot):
    """The intent's via type, else its net's class's."""
    return route.get("via_type") or tech["classes"][snapshot["nets"][route["net"]]["class"]]["via_type"]


def plan(snapshot, fills, board, technology=None):
    """The stitching vias of every `stitching` intent of board.toml on a snapshot of the poured board.

    fills: pours.Fills of that board. Returns (vias, record): vias as preroutes.json vias (intent = the route id),
    record per intent {"route", "net", "via_type", "pitch", "legal", "placed", "under_part", "no_fill",
    "other_net"}: grid points where a via is legal, those given a via, those left under a part, for want of the net's
    fill, or too near another net's fill."""
    tech = technology
    if tech is None:
        from ..schemas.technology import resolve
        tech = resolve(snapshot["technology"])
    kernel = Kernel(snapshot, tech, copper="all", rule_set="plan", pad_clearance=pad_clearances(board))
    layers = S.layer_names(snapshot)
    outer = {layers[0], layers[-1]}
    courtyards = [S.courtyard(p) for p in snapshot["parts"].values()]
    zone_clearance = {}
    for z in snapshot["copper_zones"]:
        for layer in z["layers"]:
            key = (z["net"], layer)
            zone_clearance[key] = max(zone_clearance.get(key, 0.0), z["clearance"])
    vias, record = [], []
    for r in routes(board):
        net, vt = r["net"], via_type(r, tech, snapshot)
        radius, hole, span, _ = kernel.board.via_geometry(vt)
        own = kernel.rules.clearance(net)
        if r["pitch"] < 2 * hole + kernel.rules.hole_to_hole:     # the kernel does not see the vias placed here
            raise ValueError("stitching %s: pitch %s mm puts the holes of two %s vias closer than the hole-to-hole "
                             "rule" % (r["id"], r["pitch"], vt))
        sites = in_region(kernel, snapshot["outline"], vt, net, r["pitch"])
        counts = {"under_part": 0, "no_fill": 0, "other_net": 0}
        placed = 0
        for site in sites:
            if any(point_polygon(site.at[0], site.at[1], c) < COURTYARD_MARGIN for c in courtyards):
                counts["under_part"] += 1
                continue
            held = fills.layers_holding(net, site.at, radius)
            if len(held) < VIA_MIN_LAYERS or not outer & set(held):
                counts["no_fill"] += 1
                continue
            if any(layer in span and fills.distance(other, layer, site.at) < radius + max(own, zone_clearance.get(
                    (other, layer), 0.0)) for other, layer in fills.other_nets(net)):
                counts["other_net"] += 1
                continue
            vias.append({"intent": r["id"], "net": net, "at": [S.r6(site.at[0]), S.r6(site.at[1])], "via_type": vt})
            placed += 1
        record.append({"route": r["id"], "net": net, "via_type": vt, "pitch": r["pitch"], "legal": len(sites),
                       "placed": placed, **counts})
    return vias, record

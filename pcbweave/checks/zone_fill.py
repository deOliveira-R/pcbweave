"""Zone fill: is each floor-plan zone big enough for the parts that must go in it?

A zone (zones.json) is a region of one face given to one or more islands. The parts need room (their courtyards, the
area each part reserves around itself), the access sites that are reserved need room (a via each), and a placer
cannot fill a zone to the last square millimetre: it needs slack to move parts, to leave channels for tracks, to
keep things apart. The target fill is the share of the zone's usable area that the demand may take. A zone above its
target will force parts out of it, onto the connectors or into the neighbours: the failure seen on
the first board, traced back to zones sized by hand at capacity.

Measured here, never read from the file (the stored area and fill may be stale after parts moved):
- usable area: the polygon on the board (inside the outline, outside the cut-outs) less what no part may take on its face (keep-outs that forbid footprints on the face's
  copper layer, courtyards of fixed parts standing on that face or through it);
- demand: the room of the free parts of the zone's islands (islands as the snapshot's parts name them; a part's room
  is its courtyard with one routing channel round it, pcbweave.geometry.room) plus, for
  each reserved access site inside the polygon, its copper: a disc of the via's diameter, or a lane's stub;
- fill = demand / usable area, against the zone's target (or the lowest of its islands' in `island_target_fill`).
A zone with no target anywhere is reported as an error finding: this check does not invent one.
"""
from __future__ import annotations

import numpy as np

from .. import snapshot as S
from ..geometry import Kernel, room
from ..geometry.primitives import points_in_polygon
from ..geometry.raster import Grid, inside_board
from ..schemas import OUTER_LAYER, technology
from . import finding

OWNER = "D"
ABOUT = 'Each floor-plan zone must be big enough for its parts, with slack to move them and room for wires.'
NEEDS = ("zones",)
USES = ("access",)

# mm: a zone's usable area is counted on this grid (chosen: under 1 % error for zones of 60 mm2 and up)
AREA_GRID = 0.05
# a stored fill that differs from the measured one by more than this is reported as stale (chosen: 0.02, a fifth of
# the spread between today's zones; the stored value is rounded to 4 decimals, so it is far above that rounding)
STALE_FILL_TOLERANCE = 0.02
BOX_DECIMALS = 2        # a finding's box is given to 0.01 mm
FILL_DECIMALS = 4


def polygon_area(poly):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2.0


def usable_area(snapshot, kernel, zone):
    """mm2 inside the zone's polygon that a free part may take on the zone's face."""
    P = np.asarray(zone["polygon"], float)
    grid = Grid.over((*P.min(0), *P.max(0)), AREA_GRID)
    X, Y = np.meshgrid(grid.xs(), grid.ys())
    m = points_in_polygon(X, Y, [tuple(p) for p in zone["polygon"]]) & inside_board(kernel, grid)
    layer = OUTER_LAYER[zone["face"]]
    for k in snapshot["keepouts"]:
        if layer in k["layers"] and "footprints" in k["forbids"]:
            m &= ~points_in_polygon(X, Y, [tuple(p) for p in k["polygon"]])
    for p in snapshot["parts"].values():
        if p["fixed"] and (p["face"] == zone["face"] or p["through_hole"]):
            m &= ~points_in_polygon(X, Y, [tuple(q) for q in S.courtyard(p)])
    return float(m.sum()) * AREA_GRID * AREA_GRID


def reserved_area(snapshot, tech, access, zone):
    """mm2 of the reserved access sites standing inside the zone (their `at`: a via's centre, a lane's end): each its
    copper's area (pcbweave.snapshot.site_area: a disc of the via's diameter, or a lane's stub)."""
    total = 0.0
    for site in (access or {}).get("sites", []):
        if site["status"] != "reserved":
            continue
        at, _ = S.site_on_board(snapshot, site)
        if S.inside(at, zone["polygon"]):
            total += S.site_area(tech, site)
    return total


def target_of(zone, island_targets):
    """The zone's own target, else the lowest of its islands' in force; None when there is none."""
    if "target_fill" in zone:
        return zone["target_fill"]
    known = [island_targets[i] for i in zone["islands"] if i in island_targets]
    return min(known) if known else None


def run(snapshot, decisions):
    zones_doc = decisions["zones"]
    tech = technology.resolve(snapshot["technology"])
    access = decisions.get("access")
    kernel = Kernel(snapshot)
    island_targets = zones_doc.get("island_target_fill", {})
    findings, over, fills = [], 0, []
    for zone in zones_doc["zones"]:
        name = zone["name"]
        area = usable_area(snapshot, kernel, zone)
        free = [r for r, p in sorted(snapshot["parts"].items()) if p["island"] in zone["islands"] and not p["fixed"]]
        parts = sum(room.part_room(snapshot["parts"][r], tech) for r in free)
        reservations = reserved_area(snapshot, tech, access, zone)
        demand = parts + reservations
        target = target_of(zone, island_targets)
        where = {"zone": name, "box": [round(v, BOX_DECIMALS) for v in
                                       (min(p[0] for p in zone["polygon"]), min(p[1] for p in zone["polygon"]),
                                        max(p[0] for p in zone["polygon"]), max(p[1] for p in zone["polygon"]))]}
        if area <= 0:
            over += 1
            findings.append(finding("error", "zone_fill.no_room",
                                    "zone %s has no usable area on face %s (it is off the board, or keep-outs and fixed parts cover it all) "
                                    "but %.1f mm2 of demand" % (name, zone["face"], demand), **where))
            continue
        fill = demand / area
        fills.append(fill)
        if target is None:
            findings.append(finding("error", "zone_fill.no_target",
                                    "zone %s has no target fill: neither the zone nor any of its islands %s names one"
                                    % (name, zone["islands"]), **where))
            continue
        if fill > target:
            over += 1
            need = demand / target
            findings.append(finding(
                "error", "zone_fill.over_target",
                "zone %s on face %s holds %.1f mm2 of parts%s in %.1f mm2 of usable room: fill %.2f, above its target "
                "%.2f. It needs about %.0f mm2 (%.0f more) to stay at target."
                % (name, zone["face"], parts, " and %.1f mm2 of reserved vias" % reservations if reservations else "",
                   area, fill, target, need, need - area), **where))
        if "fill" in zone and abs(zone["fill"] - fill) > STALE_FILL_TOLERANCE:
            findings.append(finding(
                "warning", "zone_fill.stale",
                "zone %s: zones.json says fill %.2f but the board as it stands measures %.2f; the file is out of date"
                % (name, zone["fill"], fill), **where))
    worst = max(fills) if fills else 0.0
    return {"status": "fail" if any(f["severity"] == "error" for f in findings) else "pass",
            "summary": ("%d of %d zones above their target fill" % (over, len(zones_doc["zones"])) if over else
                        "no zone above its target fill (fullest %.2f)" % worst),
            "metrics": {"zones": len(zones_doc["zones"]), "zones_over_target_fill": over,
                        "max_fill": round(worst, FILL_DECIMALS)},
            "findings": findings}

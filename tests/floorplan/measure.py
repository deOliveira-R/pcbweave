"""An independent measure of a zones.json, for the floor plan's tests: each zone's area, demand and fill as the placer
sees them. Each zone becomes the placer problem that placement builds for it (pcbweave.placement.problem.build, the
other zones' free parts parked at their zones' centres as the flow places them, pcbweave.placement.problem.park), and
its area is placement's own fit measure of it (pcbweave.placement.fit.measure, `usable`): code of the placer's side,
not the floor plan's rasters.

docs/CONTRACTS.md, zones.json:
- area: mm2 of the zone some free part of its islands can stand on by the placer's rules;
- parts: the room of the free parts of the zone's islands (the snapshot's `island`): each courtyard's box with one
  routing channel round it (computed here from the technology's numbers, not through pcbweave.geometry.room);
- reservations: reserved access sites on those free parts (they move with them), a circle of the via's diameter each;
- fill = (parts + reservations) / area.
"""
from __future__ import annotations

import math

from pcbweave import snapshot as S
from pcbweave.placement import fit, problem
from pcbweave.schemas import technology as T


def _room(part, tech):
    cls, rules = tech["classes"]["Default"], tech["rules"]
    channel = cls["track_width"] + 2.0 * cls["clearance"] + 2.0 * rules["router_slack"]
    xs, ys = zip(*part["courtyard"])
    return (max(xs) - min(xs) + channel) * (max(ys) - min(ys) + channel)


def usable(snapshot, board, zones, zone, access=None, preroutes=None):
    """The placer's usable area of one zone (by name), the other zones' free parts parked."""
    names = [z["name"] for z in zones["zones"] if z["name"] != zone]
    staged = problem.park(snapshot, zones, names)
    return fit.measure(problem.build(staged, board, zones, access, preroutes, None, zone)["problem"])["usable"]


def measure(snapshot, board, zones, access=None, preroutes=None):
    """[{zone, area, parts, reservations, fill, target_fill}] for every zone."""
    tech = T.resolve(snapshot["technology"])
    parts = snapshot["parts"]
    zone_of_island = {i: z["name"] for z in zones["zones"] for i in z["islands"]}
    sites = {z["name"]: 0.0 for z in zones["zones"]}
    for site in (access or {}).get("sites", []):
        owner = parts.get(site["frame"])
        if site["status"] == "reserved" and owner is not None and not owner["fixed"]:
            z = zone_of_island.get(owner["island"])
            if z is not None:
                sites[z] += S.site_area(tech, site)
    out = []
    for z in zones["zones"]:
        a = usable(snapshot, board, zones, z["name"], access, preroutes)
        free = sum(_room(p, tech) for p in parts.values() if not p["fixed"] and p["island"] in z["islands"])
        fill = (free + sites[z["name"]]) / a if a > 0 else math.inf
        out.append({"zone": z["name"], "area": a, "parts": free, "reservations": sites[z["name"]], "fill": fill,
                    "target_fill": z.get("target_fill")})
    return out


def over_target(rows):
    """The rows whose fill is above their target."""
    return [r for r in rows if r["target_fill"] is not None and r["fill"] > r["target_fill"]]

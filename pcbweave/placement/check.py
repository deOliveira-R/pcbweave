"""Reserved access sites that a placed part covers (the `reserved_sites_covered` metric, CONTRACTS section 8).

Measured on the snapshot itself, with exact shapes and independently of the placer: a reserved site (access.json
`reserved`) is covered when a part's courtyard polygon, on a face the site's copper reaches (its via's ends, or a
lane's layer), comes closer to that copper than its net's clearance (problem.net_clearance): to the via's pad, or to
a lane's stub (exactly; the placer itself is given the discs of problem.site_discs, which hold a little more). On
the other face a part counts by its copper there (plated holes, pads the footprint puts on that face), not by its
courtyard. The part the site serves (problem.site_owner) may cover it.

A fixed part near a site that does not move either (its frame is the board or a fixed part) is not a covering: the
part stood there when the site was chosen, the escape plan chose the site by the part's copper (the kernel's rules),
and no placement can change either. The placer's reservations count the same way. (A hand-fixed resistor 0.25 mm
inside a lane's reach failed this check on every plan of the first board.)

The report's check is pcbweave/checks/reserved_sites.py.
"""
from __future__ import annotations

from . import problem as P
from .. import snapshot as S
from ..geometry.primitives import core_distance
from ..schemas import technology as T

COVER_TOL = 1e-6        # mm: a courtyard this close to a site's circle only touches it (the snapshot's 1 nm, x1000)


def _shapes(part, face):
    """The polygons a part puts on a face: its courtyard on its own face, its other-face copper on the other."""
    if part["face"] == face:
        return [S.courtyard(part)]
    return [S.pad_outline(part, part["pads"][k]) for k in P.other_face_pads(part)]


def _copper(tech, snap, site):
    """A site's copper on the board as cores [(kind, core, radius)]: its via's pad, or its lane's stub pieces."""
    at, stub = S.site_on_board(snap, site)
    if S.is_lane(site):
        return [("segment", (tuple(a), tuple(b)), site["stub"]["width"] / 2.0) for a, b in S.segments(stub)]
    return [("point", tuple(at), tech["via_types"][site["via_type"]]["diameter"] / 2.0)]


def covered_sites(snap, access):
    """[(site id, part, face, how far inside its reach in mm)] for every reserved site a part covers, on the board
    as the snapshot has its parts (give the planned board when a placement is to be judged)."""
    tech = T.resolve(snap["technology"])
    out = []
    for site in access["sites"]:
        if site["status"] != "reserved":
            continue
        cores = _copper(tech, snap, site)
        grow = P.net_clearance(tech, snap, site["net"])
        owner = P.site_owner(site)
        stays = site["frame"] not in snap["parts"] or snap["parts"][site["frame"]]["fixed"]
        for face in S.site_faces(tech, site):
            for ref, part in sorted(snap["parts"].items()):
                if ref == owner or (stays and part["fixed"]):
                    continue
                shapes = _shapes(part, face)
                if not shapes:
                    continue
                depth = max(r + grow - min(core_distance(kind, core, "polygon", poly) for poly in shapes)
                            for kind, core, r in cores)
                if depth > COVER_TOL:
                    out.append((site["id"], ref, face, round(depth, S.DECIMALS)))
    return out

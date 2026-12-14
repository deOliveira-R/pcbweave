"""The reserved sites of other steps, as plane access sees them.

Everything that will be copper (the other owners' `assigned` sites with their stubs, the pre-routes) is on the
planned board (pcbweave.snapshot.planned): a hard obstacle like the board's own copper. A `reserved` site is a promise
to another step (the escape planner holds it for a pin: a via, or a lane): not copper yet, so not an obstacle, but a
site that would take it pays a penalty (candidates.RESERVED_PENALTY_MM).
"""
from __future__ import annotations

from dataclasses import dataclass

from .. import snapshot as S


@dataclass(frozen=True)
class Reserved:
    """A reserved site of another step, in the board frame: a via (`lane` None), or a lane (its stub alone)."""
    id: str
    net: str | None
    at: tuple
    radius: float          # its via's copper radius; a lane's half width
    hole: float | None     # its via's hole radius; None for a lane
    span: tuple            # the layers its via will pass; a lane's layer
    lane: tuple | None = None    # a lane's polyline


def reserved(snapshot, tech, access=None):
    """[Reserved] for every `reserved` site of access.json, on the board as the snapshot has its parts."""
    out = []
    for site in (access or {}).get("sites", ()):
        if site["status"] != "reserved":
            continue
        at, stub = S.site_on_board(snapshot, site)
        if S.is_lane(site):
            out.append(Reserved(site["id"], site["net"], (at[0], at[1]), site["stub"]["width"] / 2.0, None,
                                (site["stub"]["layer"],), tuple(tuple(p) for p in stub)))
            continue
        vt = tech["via_types"][site["via_type"]]
        out.append(Reserved(site["id"], site["net"], (at[0], at[1]), vt["diameter"] / 2.0, vt["drill"] / 2.0,
                            tuple(S.via_span(snapshot, vt["layers"]))))
    return out

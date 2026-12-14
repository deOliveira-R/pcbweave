"""Plane access (the step after the pre-routes and the second escape pass): every surface pad of a plane net gets its way down to the plane.

A plane net (the ground, on most boards) owns a whole inner copper layer. Each of its surface pads needs a via (with a short
track, the "stub", from the pad to it) or must share one with a neighbouring pad of the same net. The via sites are
a scarce, shared resource: two vias too close together conflict, and a greedy pad-by-pad search lets the first pads
take the sites the later ones needed. So the sites are assigned jointly, by an exact solver (CP-SAT), for the whole
board at once.

    from pcbweave.plane import plan
    result = plan(snapshot, access=access_doc, preroutes=preroutes_doc, prices=prices_doc, board=board_intent)
    result.access          # access.json with this step's sites (owner "plane", status "assigned") replaced
    result.uncovered       # pads left without a way down, each with the reason

Modules:
- coverage: which plane pads already reach the plane through locked copper (also used by the plane_access check);
- obstacles: the other steps' reserved sites (their assigned sites and the pre-routes are copper on the planned
  board, pcbweave.snapshot.planned);
- candidates: the options of each pad: a via site, its type, its stub, and their cost;
- solve: the joint assignment (CP-SAT);
- plan: the whole step, and its command line (python -m pcbweave.plane).
"""
from .plan import Result, plan

__all__ = ["plan", "Result"]

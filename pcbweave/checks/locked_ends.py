"""Check: every end of a locked track lands where it should (owned by the pre-routes, pcbweave.preroute).

Locked copper is laid before the router runs (pre-routes, escape stubs, plane access) and the router may not move it.
If a part moves after its copper was laid, or a pin changes net, a locked track can be left
- ending on ANOTHER net's pad: a short the router cannot see as a mistake (error `locked_ends.foreign_pad`), or
- ending in mid-air, touching nothing of its own net: a dangling end that leads nowhere
  (error `locked_ends.open_end`). On a routed board the router's own (unlocked) copper counts: an end it continues
  from leads somewhere.

"Ends on" follows KiCad's connection rule: the track's end point lies inside the other copper (a pad's shape, a via's
disc, another track's width), on the track's layer.

One kind of open end is meant, a track out of a pad whose far end is left to the router: a `stub` intent of
board.toml. An open end is accepted when its track's other end lies on the pad a stub intent names (that needs the
`board` decision); without it, every open end is reported.

Locked copper is the planned board's: its own locked tracks and vias, the pre-routes and the assigned access sites
with their stubs (pcbweave.snapshot.planned). A finding names the route or the site a track came from when those
decisions are given (pcbweave.snapshot.origins), else its index in the snapshot's tracks.
"""
from __future__ import annotations

from .. import snapshot as S
from ..geometry import Kernel, pad_clearances
from ..geometry.kernel import GEOM_EPS
from ..geometry.items import PAD, TRACK, VIA
from ..geometry.primitives import core_distance
from ..preroute.derive import pads_of
from ..schemas import technology as T
from . import finding

OWNER = "G"
NEEDS = ()
USES = ("preroutes", "access", "board")


def _where(origin, at, layer, net):
    w = {"at": [at[0], at[1]], "layer": layer, "net": net}
    if origin["from"] == "snapshot":
        w["track"] = origin["index"]
    elif origin["from"] == "preroutes" and origin["route"]:
        w["route"] = origin["route"]
    elif origin["from"] == "access":
        w["site"] = origin["site"]
    return w


def _stub_pads(snapshot, board):
    """The pads that board.toml's stub intents leave from: {(ref, index)}."""
    out = set()
    for r in (board or {}).get("routes", []):
        if r["kind"] == "stub" and r["pad"].partition(".")[0] in snapshot["parts"]:
            out.update(pads_of(snapshot, r["pad"]))
    return out


def run(snapshot, decisions):
    tech = T.resolve(snapshot["technology"])
    origins = S.origins(snapshot, decisions.get("access"), decisions.get("preroutes"), tech)
    kernel = Kernel(snapshot, tech, copper="all", pad_clearance=pad_clearances(decisions.get("board")))
    stub_pads = _stub_pads(snapshot, decisions.get("board"))
    findings, foreign, open_ends = [], 0, 0
    locked = [k for k, t in enumerate(snapshot["tracks"]) if t["locked"]]
    for k in locked:
        t = snapshot["tracks"][k]
        ends = (tuple(t["start"]), tuple(t["end"]))
        for n, end in enumerate(ends):
            touched, hit_foreign = False, []
            box = (end[0] - GEOM_EPS, end[1] - GEOM_EPS, end[0] + GEOM_EPS, end[1] + GEOM_EPS)
            for it in kernel.copper[t["layer"]].near(box):
                if it.key == (TRACK, k) or core_distance("point", end, it.core_kind, it.core) - it.radius > GEOM_EPS:
                    continue
                if it.net == t["net"] and it.kind in (PAD, TRACK, VIA):
                    touched = True
                elif it.kind == PAD:
                    hit_foreign.append(it)
            for it in hit_foreign:
                ref, i = it.key[1]
                q = snapshot["parts"][ref]["pads"][i]
                foreign += 1
                findings.append(finding(
                    "error", "locked_ends.foreign_pad",
                    "a locked %s track ends on %s.%s, a pad of %s" % (t["net"], ref, q["number"], q["net"] or "no net"),
                    part=ref, pad=[ref, i], **_where(origins["tracks"][k], end, t["layer"], t["net"])))
            if touched or hit_foreign:
                continue
            other = ends[1 - n]
            if any(core_distance("point", other, kernel.board.pad_items[p].core_kind, kernel.board.pad_items[p].core)
                   - kernel.board.pad_items[p].radius <= GEOM_EPS for p in stub_pads
                   if t["layer"] in kernel.board.pad_items[p].layers):
                continue
            open_ends += 1
            findings.append(finding(
                "error", "locked_ends.open_end",
                "a locked %s track ends at (%.3f, %.3f) on %s touching nothing of its net" % (
                    t["net"], end[0], end[1], t["layer"]),
                **_where(origins["tracks"][k], end, t["layer"], t["net"])))
    status = "fail" if findings else "pass"
    summary = ("%d locked track ends on another net's pad, %d leading nowhere" % (foreign, open_ends)
               if findings else "every locked track end lands on its own net's copper")
    return {"status": status, "summary": summary,
            "metrics": {"locked_tracks": len(locked), "foreign_pad_ends": foreign, "open_ends": open_ends},
            "findings": findings}

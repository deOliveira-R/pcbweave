"""Trim what the router left dangling (part of the finish), decided on the routed board's snapshot.

What dangles is what KiCad's DRC calls `track_dangling` and `via_dangling` (copper.py has its connection rule):
- a track end that lies in no other copper of its net on its layer;
- a via joined to other copper on fewer than VIA_MIN_LAYERS of its layers.

What is done, repeated until nothing changes (a removal can leave its neighbour dangling):
- a dangling via is removed;
- a track with a dangling end keeps the stretch between its outermost JOINTS and loses the rest. Its joints are its
  ends that lie in other copper and the anchors of other items lying on it (track ends, via and pad centres: the
  router drops vias and joins tracks mid-segment). A track joined at most at one point does nothing and is removed.
  So a segment joined in its middle is shortened, never cut.

Locked copper (laid by a step before routing) is touched only when it is an unused way out: an access site of an
owner in REMOVABLE_OWNERS that the router did not use (its via, then its stub; a lane, a site with no via, is its
stub alone, trimmed back to what the router joined). Every other locked item that
dangles (a pre-route, an access site of the pre-routes such as a via in a pad or a row of vias beside one, locked
copper no decision names) is left as it is and reported: it is the plan's copper, and a dangling piece of it is a
fault of the plan, which the finish must show, not hide. Arcs are never edited (the router lays none); a dangling arc
is reported.

plan() returns the edits (for kicad_finish.py trim) and the record of what was done and left.
"""
from __future__ import annotations

from .. import snapshot as S
from .copper import Copper

# A via joined on fewer layers than this does nothing: KiCad's via_dangling ("not connected or connected on only one
# layer")
VIA_MIN_LAYERS = 2
# access.json owners whose sites are ways out the router may or may not take (CONTRACTS section 7: escape planner,
# plane access). The pre-routes' own sites ('preroute': a via in a pad, a row beside pads) are intent copper
REMOVABLE_OWNERS = ("escape", "plane")


def _xy(p):
    return [S.r6(p[0]), S.r6(p[1])]


def _along(t, p):
    """How far along track t (0 at start, 1 at end) the foot of point p lies."""
    (ax, ay), (bx, by) = t.start, t.end
    dx, dy = bx - ax, by - ay
    n = dx * dx + dy * dy
    return 0.0 if n == 0 else ((p[0] - ax) * dx + (p[1] - ay) * dy) / n


def _origin_text(origin, owners):
    if origin["from"] == "preroutes":
        return "pre-route of %s" % (origin["route"] or "no route")
    if origin["from"] == "access":
        return "access site %s (owner %s)" % (origin["site"], owners[origin["site"]])
    return "locked copper no decision names"


def plan(snapshot, access=None, preroutes=None, technology=None):
    """The trim of a routed snapshot. access, preroutes: the decisions the board was made from (they say which locked
    copper is what; without access no access site is known, so no locked copper is removed).

    Returns (edits, record): edits {"remove_tracks", "remove_vias", "shorten"} with each item as the snapshot has it,
    and the record {"removed_vias", "removed_tracks", "shortened", "left": [...]} for the report."""
    origins = S.origins(snapshot, access, preroutes, technology)
    owners = {s["id"]: s["owner"] for s in (access or {}).get("sites", ())}

    def removable(kind, k):
        item = snapshot[kind][k]
        if not item["locked"]:
            return True
        o = origins[kind][k]
        return o["from"] == "access" and owners[o["site"]] in REMOVABLE_OWNERS

    def why(kind, k):
        o = origins[kind][k]
        return "router" if not snapshot[kind][k]["locked"] else _origin_text(o, owners)

    cu = Copper(snapshot, technology)
    removed_vias, removed_tracks, shortened, left = [], [], {}, {}
    changed = True
    while changed:
        changed = False
        for net in sorted(cu.vias):
            for v in list(cu.vias[net].values()):
                if len(cu.via_layers(v)) >= VIA_MIN_LAYERS:
                    continue
                if removable("vias", v.k):
                    cu.drop("via", net, v.k)
                    removed_vias.append({"net": net, "at": _xy(v.at), "was": why("vias", v.k)})
                    changed = True
                else:
                    left[("via", v.k)] = {"kind": "via", "net": net, "at": _xy(v.at), "why": why("vias", v.k)}
        for net in sorted(cu.tracks):
            for t in list(cu.tracks[net].values()):
                ends = cu.open_ends(t)
                if not any(ends):
                    continue
                at = t.start if ends[0] else t.end
                if t.arc or not removable("tracks", t.k):
                    left[("track", t.k)] = {"kind": "track", "net": net, "layer": t.layer, "at": _xy(at),
                                            "why": "an arc" if t.arc else why("tracks", t.k)}
                    continue
                keep = [p for p, open_ in zip((t.start, t.end), ends) if not open_] + \
                    [a for a in cu.anchors(net, t.layer, but=t) if t.holds(a)]
                keep = sorted(set(keep), key=lambda p: _along(t, p))
                if len(keep) < 2 or keep[0] == keep[-1]:
                    cu.drop("track", net, t.k)
                    shortened.pop(t.k, None)
                    removed_tracks.append({"net": net, "layer": t.layer, "at": _xy(at), "was": why("tracks", t.k)})
                elif (keep[0], keep[-1]) != (t.start, t.end):
                    t.start, t.end = keep[0], keep[-1]
                    shortened[t.k] = t
                else:           # its open end is another item's anchor lying outside that item's copper
                    left[("track", t.k)] = {"kind": "track", "net": net, "layer": t.layer, "at": _xy(at),
                                            "why": "its open end is an anchor of another item"}
                    continue
                changed = True
    edits = {"remove_vias": [], "remove_tracks": [], "shorten": []}
    alive = {k for net in cu.tracks for k in cu.tracks[net]}
    for k, t in enumerate(snapshot["tracks"]):
        if t["net"] and k not in alive:
            edits["remove_tracks"].append(_track_ref(t))
    alive_v = {k for net in cu.vias for k in cu.vias[net]}
    for k, v in enumerate(snapshot["vias"]):
        if v["net"] and k not in alive_v:
            edits["remove_vias"].append({"net": v["net"], "at": v["at"]})
    for k, t in sorted(shortened.items()):
        if k in alive:
            edits["shorten"].append(dict(_track_ref(snapshot["tracks"][k]), to_start=_xy(t.start), to_end=_xy(t.end)))
    record = {"removed_vias": removed_vias, "removed_tracks": removed_tracks,
              "shortened": len(edits["shorten"]), "left": [left[key] for key in sorted(left)]}
    return edits, record


def _track_ref(t):
    return {"net": t["net"], "layer": t["layer"], "start": t["start"], "end": t["end"]}

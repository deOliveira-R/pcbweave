"""Which pads of a plane net already reach their plane (docs/CONTRACTS.md section 11, "plane-access baseline").

A plane net (usually the ground) has a whole copper layer of its own (the plane). A surface pad of that net touches only
its own outer layer, so it needs something that goes down to the plane: a via, or a plated hole. A pad is COVERED when
its locked copper reaches one: pads of one part that overlap, locked tracks and vias joined end to end or ending in a
pad, on layers they share. Anything else is UNCOVERED: only the router could take it to the plane.

This is the count the contracts define (tests/contracts/test_additions.py plane_pads_uncovered), with two precisions:
- a via counts only if it passes through a plane layer of the net (a blind via that stops short does not reach it);
- surface pads are both kinds without a hole: "smd" and "connector" (an SMD contact without paste, e.g. a test-probe
  contact), since either needs a way down.

The copper is the board's locked tracks and vias. On the planned board (pcbweave.snapshot.planned) that includes the
`assigned` sites of access.json (via and stub) and preroutes.json's tracks and vias.
"""
from __future__ import annotations

import math

from .. import snapshot as S
from ..geometry.items import SURFACE_KINDS
from ..geometry.primitives import point_segment

# mm: a track end this close to another track's centreline joins it (the contracts' reference count uses the same)
JOIN_TOL = 1e-3
PLATED_KIND = "pth"          # the pad kind whose hole is plated: it reaches every layer it lists


def plane_layers(snapshot):
    """{net: [plane layer names]} for every plane net of the snapshot."""
    out = {}
    for layer in snapshot["layers"]:
        if layer["role"] == S.PLANE_ROLE and layer["plane_net"] is not None:
            out.setdefault(layer["plane_net"], []).append(layer["name"])
    return out


def surface_pads(snapshot, net):
    """[(ref, index)] of every surface pad (no hole) of `net`, in reference then index order."""
    return [(ref, i) for ref, part in sorted(snapshot["parts"].items()) for i, pad in enumerate(part["pads"])
            if pad["net"] == net and pad["kind"] in SURFACE_KINDS]


def pad_name(snapshot, pad_id):
    """'REF.NUMBER' of a pad, as people name it."""
    ref, i = pad_id
    return "%s.%s" % (ref, snapshot["parts"][ref]["pads"][i]["number"])


def copper_of(snapshot):
    """Every locked track segment and via of the board, as plain records: tracks [{"net", "layer", "a", "b"}], vias
    [{"net", "at", "radius", "span"}]."""
    tracks = [{"net": t["net"], "layer": t["layer"], "a": tuple(t["start"]), "b": tuple(t["end"])}
              for t in snapshot["tracks"] if t["locked"]]
    vias = [{"net": v["net"], "at": tuple(v["at"]), "radius": v["diameter"] / 2.0, "span": S.via_span(snapshot, v)}
            for v in snapshot["vias"] if v["locked"]]
    return tracks, vias


class _Groups:
    """Union-find over item numbers."""

    def __init__(self, n):
        self.up = list(range(n))

    def root(self, i):
        while self.up[i] != i:
            self.up[i] = self.up[self.up[i]]
            i = self.up[i]
        return i

    def join(self, i, j):
        self.up[self.root(i)] = self.root(j)


def covered_pads(snapshot, net, planes, tracks, vias):
    """{(ref, index): True/False} for every surface pad of `net`: does its locked copper reach a plane layer?"""
    pads = [((ref, i), q, S.pad_outline(p, q)) for ref, p in snapshot["parts"].items()
            for i, q in enumerate(p["pads"]) if q["net"] == net]
    my_tracks = [t for t in tracks if t["net"] == net]
    my_vias = [v for v in vias if v["net"] == net]
    items = [("pad", x) for x in pads] + [("track", t) for t in my_tracks] + [("via", v) for v in my_vias]
    g = _Groups(len(items))

    def layers(kind, x):
        return set(x[1]["layers"]) if kind == "pad" else {x["layer"]} if kind == "track" else set(x["span"])

    def ends(kind, x):
        return (x["a"], x["b"]) if kind == "track" else (x["at"],)

    def joined(a, b):
        (ka, xa), (kb, xb) = a, b
        if not layers(ka, xa) & layers(kb, xb):
            return False
        if ka == "pad" and kb == "pad":
            return xa[0][0] == xb[0][0] and (S.inside([xb[1]["x"], xb[1]["y"]], xa[2])
                                             or S.inside([xa[1]["x"], xa[1]["y"]], xb[2]))
        if ka == "pad":
            a, b = b, a
            (ka, xa), (kb, xb) = a, b
        if kb == "pad":
            return any(S.inside(e, xb[2]) for e in ends(ka, xa))
        if kb == "track":
            return any(point_segment(e[0], e[1], *xb["a"], *xb["b"]) < JOIN_TOL for e in ends(ka, xa)) or \
                (ka == "track" and any(point_segment(e[0], e[1], *xa["a"], *xa["b"]) < JOIN_TOL for e in ends(kb, xb)))
        if ka == "track":
            return any(math.hypot(e[0] - xb["at"][0], e[1] - xb["at"][1]) < xb["radius"] for e in ends(ka, xa))
        return math.hypot(xa["at"][0] - xb["at"][0], xa["at"][1] - xb["at"][1]) < xa["radius"] + xb["radius"]

    for i in range(len(items)):
        for j in range(i):
            if g.root(i) != g.root(j) and joined(items[i], items[j]):
                g.join(i, j)
    plane_set = set(planes)
    reach = set()
    for i, (kind, x) in enumerate(items):
        if kind == "via" and plane_set & set(x["span"]):
            reach.add(g.root(i))
        elif kind == "pad" and x[1]["kind"] == PLATED_KIND and plane_set & set(x[1]["layers"]):
            reach.add(g.root(i))
    return {x[0]: g.root(i) in reach for i, (kind, x) in enumerate(items)
            if kind == "pad" and x[1]["kind"] in SURFACE_KINDS}


def uncovered(snapshot):
    """{net: [(ref, index), ...]} of the surface pads of every plane net that reach no plane, sorted, on the board as
    the snapshot has it (give the planned board: its locked copper includes the decisions')."""
    tracks, vias = copper_of(snapshot)
    out = {}
    for net, planes in sorted(plane_layers(snapshot).items()):
        cov = covered_pads(snapshot, net, planes, tracks, vias)
        out[net] = sorted(p for p, ok in cov.items() if not ok)
    return out

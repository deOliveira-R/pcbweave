"""Track widths of the nets that carry current: every track of a net in CHECKED_CLASSES at its class's width, except
neck-downs into pads (the port of the old hand pipeline's tools/track_widths.py, with the rule it left to the eye
made explicit).

A NARROW RUN is a set of tracks of one net on one layer, each narrower than the class's width, joined to each other
end to end (KiCad's connection rule, copper.py) where no pad or via stands: a pad or via ends a run, so two stubs
out of two pads to one via are two runs. It is a NECK-DOWN when one of its track ends lies in a pad of its net and it
is at most NECK_MAX_LENGTH long in all: the router narrows a track to enter a pad smaller or tighter than its width,
and a planned stub leaves a fine-pitch pad the same way. Every other narrow run is a finding.

Every other net answers to the board's least track width (the technology's rules.min_track_width) only, and with no
neck-down allowed: the router now and then lays a track at a fraction of its class's width (seen on 2026-12-05:
0.09 and 0.075 mm on a 0.15 mm class, in 15 of 148 runs), which the maker cannot etch.
"""
from __future__ import annotations

import math

from ..schemas import technology as T
from .copper import Copper

# the technology classes whose nets carry current: the Power class of board.toml [rules.classes], whose every track's
# width is checked
CHECKED_CLASSES = ("Power",)
# mm: a track this much narrower than its class's width is still at it (KiCad stores widths to 1 nm; the router writes
# some as 0.3998 for 0.4, which are narrower by far more than this and so count as narrow)
WIDTH_TOL = 1e-6
# mm: the longest a neck-down may be in all (chosen: above the longest planned stub out of a fine-pitch pad on the
# first flow board, 4.2 mm from a QFN ground pin to its plane via; an earlier hand pipeline kept every narrow
# track ending at a pad whatever its length; to be tuned)
NECK_MAX_LENGTH = 5.0


def _length(t):
    return sum(math.dist(a, b) for a, b in t.pieces)


def _runs(snapshot, cu, net, below):
    """The runs of the net's tracks narrower than `below`: per run {"layer", "widths", "length", "into_pad", "at",
    "locked", "tracks", "indices"}."""
    out = []
    thin = [t for t in cu.tracks.get(net, {}).values() if t.width < below - WIDTH_TOL]
    for layer in sorted({t.layer for t in thin}):
        on = [t for t in thin if t.layer == layer]
        group = list(range(len(on)))

        def root(i):
            while group[i] != i:
                group[i] = group[group[i]]
                i = group[i]
            return i
        for i, a in enumerate(on):
            for j in range(i):
                b = on[j]
                joints = [p for p in (a.start, a.end) if b.holds(p)] + [p for p in (b.start, b.end) if a.holds(p)]
                if any(not cu.on_pad(net, layer, p) and not cu.at_via(net, layer, p) for p in joints):
                    group[root(i)] = root(j)
        runs = {}
        for i, t in enumerate(on):
            runs.setdefault(root(i), []).append(t)
        for run in runs.values():
            first = min(run, key=lambda t: t.k)
            out.append({"layer": layer, "widths": sorted({t.width for t in run}),
                        "length": round(sum(_length(t) for t in run), 3),
                        "into_pad": any(cu.on_pad(net, layer, p) for t in run for p in (t.start, t.end)),
                        "at": [first.start[0], first.start[1]],
                        "locked": sum(snapshot["tracks"][t.k]["locked"] for t in run), "tracks": len(run),
                        "indices": sorted(t.k for t in run)})
    return out


def _nets(snapshot, tech):
    """(class width per net, the nets that carry current)."""
    width = {name: tech["classes"][n["class"]]["track_width"] for name, n in snapshot["nets"].items()}
    return width, {name for name, n in snapshot["nets"].items() if n["class"] in CHECKED_CLASSES}


def check(snapshot, technology=None):
    """{"necks", "narrow", "longest_neck", "findings": [...]} for a snapshot: necks and narrow are counts of runs,
    findings one per narrow run that is no neck-down ({"net", "layer", "class_width", "least": the width its tracks
    must have (the class's on a current-carrying net, else the board's least), "widths", "length", "into_pad",
    "at", "locked", "tracks", "indices": the run's tracks in the snapshot})."""
    tech = technology or T.resolve(snapshot["technology"])
    cu = Copper(snapshot, tech)
    width, current = _nets(snapshot, tech)
    necks, findings, longest = 0, [], 0.0
    for net in sorted(width):
        least = width[net] if net in current else tech["rules"]["min_track_width"]
        for run in _runs(snapshot, cu, net, least):
            if net in current and run["into_pad"] and run["length"] <= NECK_MAX_LENGTH:
                necks += 1
                longest = max(longest, run["length"])
                continue
            findings.append(dict({"net": net, "class_width": width[net], "least": least}, **run))
    return {"classes": list(CHECKED_CLASSES), "necks": necks, "narrow": len(findings),
            "longest_neck": round(longest, 3), "findings": findings}


def shrunk(snapshot, technology=None):
    """The router's runs below their class's width on the nets that carry no current, as check()'s findings: the
    router lays a track at a fraction of its width to pass a tight place. Legal down to the board's least width
    (check), and still less copper than the class asks for: widen.py gives it back where there is room. A run
    with locked copper is the plan's and is left out."""
    tech = technology or T.resolve(snapshot["technology"])
    cu = Copper(snapshot, tech)
    width, current = _nets(snapshot, tech)
    return [dict({"net": net, "class_width": width[net], "least": tech["rules"]["min_track_width"]}, **run)
            for net in sorted(set(width) - current) for run in _runs(snapshot, cu, net, width[net])
            if not run["locked"]]

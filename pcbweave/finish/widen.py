"""Widen the router's narrow runs, after the trim and before the pours.

On a CHECKED_CLASSES net every narrow run that widths.check reports (narrower than its class's width and no
neck-down into a pad), on any other net every run the router laid below its class's width (widths.shrunk), is
widened as a whole, every one of its tracks to one width, so no step is left inside it. The
width is the class's when the geometry kernel finds every piece of the run legal at it under KiCad's own rules (rule
set "drc", the board's pad clearances included), against everything else on the board; the run's own net is no
obstacle (the kernel never judges copper against its own net). Else the widest legal width of the ladder below the
class's width, in steps of technology.LADDER_STEP down to just above the run's widest track; else the run stays as it is. The
record says, per run, what it was, what it became and what stands in the way of the class's width.

The kernel sees the board as it was, so runs are widened one after another and each is also judged against the runs
of other nets widened before it, at their new width.

The pours come later and are no obstacle here: KiCad refills them around the wider copper.
"""
from __future__ import annotations

from .. import snapshot as S
from ..geometry import Kernel, pad_clearances
from ..geometry.items import track_pieces
from ..geometry.kernel import GEOM_EPS, Violation
from ..geometry.primitives import core_distance
from ..schemas import technology as T
from . import widths

RULE_SET = "drc"            # KiCad's own clearances: the finished board answers to its DRC, not to the router's slack
def _obstacle(snapshot, key):
    """A kernel obstacle in words."""
    kind, what = key
    if kind == "pad":
        ref, i = what
        q = snapshot["parts"][ref]["pads"][i]
        return "pad %s.%s (%s)" % (ref, q["number"], q["net"] or "no net")
    if kind in ("track", "via"):
        return "%s of %s" % (kind, snapshot[kind + "s"][what]["net"] or "no net")
    return "%s %s" % (kind, what)


def plan(snapshot, board=None, technology=None):
    """The widening of a snapshot's narrow runs. board: the loaded board.toml (its pad clearances).

    Returns (edits, record): edits {"set_width": [...]} for kicad_finish.py edit (each track as the snapshot has it,
    with its new width), and per run {"net", "layer", "length", "was" (its widths), "became" (the width it got, or
    null), "class_width", "least" (the width it must have, widths.check), "blocked_by" (what makes the class's width illegal: [{"rule", "obstacle", "layer",
    "margin"}], empty when the run got it)}."""
    tech = technology or T.resolve(snapshot["technology"])
    kernel = Kernel(snapshot, tech, copper="all", rule_set=RULE_SET, pad_clearance=pad_clearances(board))
    edits, record = {"set_width": []}, []

    widened = {}        # track index -> its new width, for the runs widened so far

    def verdicts(run, width):
        """Every violation of the run's tracks at this width: against the board, and against the other nets' runs
        widened before it."""
        out = []
        for k in run:
            t = snapshot["tracks"][k]
            for a, b in track_pieces(t):
                out += kernel.track(a, b, width, t["layer"], t["net"], ignore=("track", k)).violations
                for j, w in widened.items():
                    u = snapshot["tracks"][j]
                    if u["layer"] != t["layer"] or u["net"] == t["net"]:
                        continue
                    need = kernel.rules.pair(kernel.rules.clearance(t["net"]), kernel.rules.clearance(u["net"]))
                    for c, d in track_pieces(u):
                        margin = core_distance("segment", (a, b), "segment", (c, d)) - (width + w) / 2.0 - need
                        if margin < -GEOM_EPS:
                            out.append(Violation("clearance", ("track", j), t["layer"], S.r6(margin)))
        return out

    current = [f for f in widths.check(snapshot, tech)["findings"] if f["least"] == f["class_width"]]
    for f in current + widths.shrunk(snapshot, tech):
        became, blocked = None, []
        for w in T.width_ladder(f["class_width"], max(f["widths"])):
            bad = verdicts(f["indices"], w)
            if not bad:
                became = w
                break
            if not blocked:
                blocked = bad
        if became is not None:
            widened.update({k: became for k in f["indices"]})
            edits["set_width"] += [{"net": snapshot["tracks"][k]["net"], "layer": snapshot["tracks"][k]["layer"],
                                    "start": snapshot["tracks"][k]["start"], "end": snapshot["tracks"][k]["end"],
                                    "width": became} for k in f["indices"]]
        seen, why = set(), []
        for v in blocked:
            name = _obstacle(snapshot, v.obstacle)
            if (v.rule, name) not in seen:
                seen.add((v.rule, name))
                why.append({"rule": v.rule, "obstacle": name, "layer": v.layer, "margin": v.margin})
        record.append({"net": f["net"], "layer": f["layer"], "at": f["at"], "length": f["length"], "was": f["widths"],
                       "became": became, "class_width": f["class_width"], "least": f["least"],
                       "blocked_by": why})
    return edits, record

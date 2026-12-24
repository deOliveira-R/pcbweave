"""What a placement costs once it is routed: a study's judge when its file has a [route] table (docs/placer/study-format.md).

Airwires and crossings, which the placer makes small, are a guess at the wiring; the topological router says what it is.
Among placements of nearly the same energy the two often disagree (docs/PLACER_NOTES.md).
"""
from __future__ import annotations

import json
import math

from .. import snapshot as S
from ..placement.problem import QUARTER
from ..topo.route import pads_apart, route
from ..topo.sketch import VIA_COST

SAME_PLACE = 1e-3               # mm (placements are written to 1e-4 mm, snapshots to the nanometre: any more is another board)
KEYS = "snapshot", "intent", "pad_clearance"


def judge(cfg, base):
    """The [route] table, its paths taken from the study's folder and made plain."""
    unknown = set(cfg) - set(KEYS)
    if unknown or "snapshot" not in cfg:
        raise ValueError("[route]: unknown keys %s" % sorted(unknown) if unknown else "[route] needs a snapshot")
    return {k: v if k == "pad_clearance" else str((base / v).resolve()) for k, v in cfg.items()}


def bare_board(judge, prob):
    """The judge's snapshot, if it is the problem's board without the copper a router would lay."""
    with open(judge["snapshot"]) as f:
        board = json.load(f)
    if any(not c["locked"] for c in board["tracks"] + board["vias"]):
        raise ValueError("[route]: the snapshot has copper that is not locked: every placement needs a board not yet routed")
    missing = sorted(set(prob["parts"]) - set(board["parts"]))
    if missing:
        raise ValueError("[route]: parts of the problem that the snapshot has not: %s" % ", ".join(missing))
    for ref, p in prob["parts"].items():
        q = board["parts"][ref]
        turned = 0 if q["rotation"] % QUARTER else p["rot"] - q["rotation"]     # (a problem knows quarter turns only: it writes 0 for others)
        if p["fixed"] and (math.dist((p["x"], p["y"]), (q["x"], q["y"])) > SAME_PLACE or turned % 360 or p["side"] != q["face"]):
            raise ValueError("[route]: %s is fixed and lies elsewhere in the snapshot" % ref)
    return board


def cost(done):
    """What a routed board (`topo.route`) costs: (connections left open, mm of track + VIA_COST a via + the mm of track
    below its class's width once more), as the router's own move weighs them, but nothing makes up for an open one."""
    mm = sum(math.dist(t["start"], t["end"]) for t in done["added"])
    return sum(map(len, done["open"].values())), mm + VIA_COST * len(done["added_vias"]) + done["thin"]


def score(judge, prob, placement):
    """The free parts of a placement put on the board, and the board routed: {open, cost, mm, vias}."""
    free = [ref for ref, p in prob["parts"].items() if not p["fixed"]]
    board = S.apply_placement(bare_board(judge, prob), {r: placement[r] for r in free}, {r: prob["parts"][r]["side"] for r in free})
    done = route(board, pads_apart(board, judge.get("intent"), judge.get("pad_clearance")))
    left, number = cost(done)
    return dict(open=left, cost=round(number, 1), mm=round(sum(math.dist(t["start"], t["end"]) for t in done["added"]), 1), vias=len(done["added_vias"]))

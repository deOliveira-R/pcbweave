"""Plane access, the whole step: read the board and the other steps' decisions, give every uncovered plane pad a
via site jointly, check the result with the geometry kernel, and write the sites into access.json.

    .venv/bin/python -m pcbweave.plane SNAPSHOT -o ACCESS_OUT [--access ACCESS_IN] [--preroutes PREROUTES]
                                       [--prices PRICES] [--board BOARD_TOML]

access.json is shared (docs/CONTRACTS.md section 7): this step owns the sites with owner "plane" and nothing else.
It reads the file, drops its own previous sites, keeps every other site unchanged (as obstacles, or as a reach to
the plane when they already serve a plane pad) and adds its new sites as `assigned` vias with their stubs, in the
board frame.

The candidates come in rounds. The first round looks for sites within SITE_REACH of each pad (SITE_REACH_FAR when
nothing is nearer) and keeps each pad's OPTIONS_PER_PAD best. When the solve leaves a pad uncovered, every pad of its
group (the pads whose options touch it, directly or through others) is made WIDE: sites within SITE_REACH_FAR, every
option OPTION_SPACING apart kept. The board is solved again, until no group with an uncovered pad has a pad left to widen.

A pad that is still uncovered then comes with the reason: no legal site and stub within SITE_REACH_FAR (and what
blocks them), or the solver's proof (status OPTIMAL) that no choice among its group's wide options serves more pads.
Both hold for the candidates this step tries: a grid of SITE_STEP, sites at least OPTION_SPACING apart per via type,
straight stubs, and two-pad shared or chained stubs.

A board with an intent (the snapshot's `intent` names its board.toml) needs that board.toml: its pad clearances are
rules the sites must keep, so planning without them would place sites the plane_access check then rejects.
"""
from __future__ import annotations

import collections
import math
import time
from dataclasses import dataclass, field

from .. import snapshot as S
from ..geometry import Kernel, pad_clearances
from ..schemas import technology as T
from . import candidates as C
from . import coverage, obstacles, solve

OWNER = "plane"                 # this step's owner name in access.json
SCHEMA = "pcbweave-access/1"
RULE_SET = "plan"               # the kernel's rules for copper a step places (edge strip, no plain via in a pad)
# how many of the most frequent blockers a reason names (chosen: enough to see the cause, short enough to read)
REASONS_NAMED = 3


@dataclass
class Result:
    access: dict                 # access.json with this step's sites
    sites: list                  # the new sites (also in access)
    uncovered: list              # [{"pad": [ref, index], "name": "REF.NUMBER", "net", "reason"}]
    illegal: list                # [{"site": id, "violations": [...]}]: chosen copper the kernel rejects (must be empty)
    stats: dict = field(default_factory=dict)


class MissingBoard(ValueError):
    """The snapshot names a board.toml (its intent) that was not given, or a different one was."""


def board_rules(snapshot, board):
    """{part: clearance}: the pad clearances of the snapshot's board.toml. A snapshot with an intent must come with
    the board.toml of that name; one without an intent has no board rules."""
    intent = snapshot.get("intent")
    if intent is None:
        return pad_clearances(board)
    if board is None:
        raise MissingBoard("the snapshot was annotated by board.toml %r: pass it (--board), its pad clearances are "
                           "rules the sites must keep" % intent)
    if board["name"] != intent:
        raise MissingBoard("board.toml %r given, the snapshot was annotated by %r" % (board["name"], intent))
    return pad_clearances(board)


def _describe(snapshot, key):
    """An obstacle key of the kernel in words."""
    kind, what = key
    if kind == "pad":
        ref, i = what
        pad = snapshot["parts"][ref]["pads"][i]
        return "pad %s.%s (%s)" % (ref, pad["number"], pad["net"] or "no net")
    if kind == "track":
        return "track of %s" % snapshot["tracks"][what]["net"]
    if kind == "via":
        return "via of %s" % snapshot["vias"][what]["net"]
    if kind == "keepout":
        name = snapshot["keepouts"][what]["name"]
        return "keep-out %r" % name if name else "keep-out %d" % what
    if kind == "paste":
        return "solder paste of %s" % what[0]
    if kind == "edge":
        return "board edge" if what == 0 else "cut-out %d" % (what - 1)
    return "%s %s" % (kind, what)


def _tally(snapshot, verdicts):
    c = collections.Counter()
    for v in verdicts:
        for x in v.violations:
            c["%s to %s" % (x.rule.replace("_", " "), _describe(snapshot, x.obstacle))] += 1
    return ", ".join("%s (%d)" % kv for kv in c.most_common(REASONS_NAMED))


def why_no_site(builder, kernel, snapshot, pad_id, planes):
    """In words: why a pad has no legal via site and stub within reach."""
    ref, i = pad_id
    part = snapshot["parts"][ref]
    pad = part["pads"][i]
    types = C.via_types_for(builder.tech, snapshot, pad, planes, kernel.rules)
    if not types:
        return "no via type of the technology joins %s to a plane layer (%s)" % (C.pad_layer(pad), ", ".join(planes))
    item = kernel.board.pad_items[pad_id]
    box = item.bbox
    reach = builder.reach_far
    step = builder.step
    blocked, legal = [], []
    for vt in types:
        r = kernel.board.via_geometry(vt)[0]
        # the grid of sites.around_pad: multiples of step from the board origin
        i0, i1 = math.ceil((box[0] - r - reach) / step), math.floor((box[2] + r + reach) / step)
        j0, j1 = math.ceil((box[1] - r - reach) / step), math.floor((box[3] + r + reach) / step)
        for a in range(i0, i1 + 1):
            for b in range(j0, j1 + 1):
                at = (S.r6(a * step), S.r6(b * step))
                v = kernel.via(at, vt, pad["net"])
                (legal if v.legal else blocked).append((at, v))
    text = "no legal site within %.2f mm (grid %.2f mm, via types %s): vias blocked by %s" % (
        reach, step, ", ".join(types), _tally(snapshot, [v for _, v in blocked]) or "nothing")
    if legal:
        widths = C.stub_widths(kernel.rules, pad["net"], pad)
        stubs = [kernel.track((pad["x"], pad["y"]), at, widths[-1], C.pad_layer(pad), pad["net"]) for at, _ in legal]
        text += "; %d via sites are legal but every stub (even %.2f mm wide) is blocked by %s" % (
            len(legal), widths[-1], _tally(snapshot, stubs))
    return text


def _site(snapshot, option):
    ref, i = option.pads[0]
    site = {"id": "%s.%s.%d" % (OWNER, ref, i), "owner": OWNER, "status": "assigned", "frame": "board",
            "at": [S.r6(option.at[0]), S.r6(option.at[1])], "via_type": option.via_type, "net": option.net,
            "serves": [[r, k] for r, k in option.pads], "stub": None, "intent": None}
    if option.standing:                                     # a join onto another step's via: no via of its own
        site.update(via_type=None, onto=option.standing)
    if option.points:
        site["stub"] = {"layer": option.layer, "width": option.width,
                        "points": [[S.r6(p[0]), S.r6(p[1])] for p in option.points]}
    return site


def verify(snapshot, tech, sites, pad_clearance):
    """Every site's via and stub judged by the kernel against the whole board, all the new sites included:
    [{"site": id, "violations": [...]}] for those that break a rule. snapshot: the planned board (the sites may be
    on it already: they are not laid twice)."""
    doc = {"sites": sites}
    judged = S.planned(snapshot, access=doc, technology=tech)
    where = S.origins(judged, doc, technology=tech)["sites"]
    k = Kernel(judged, tech, copper="locked", rule_set=RULE_SET, pad_clearance=pad_clearance)
    bad = {}
    for sid, w in sorted(where.items()):
        via = [] if w["via"] is None else list(k.existing_via(w["via"]).violations)     # a join lays no via
        vs = via + [x for n in w["tracks"] for x in k.existing_track(n).violations]
        if vs:
            bad[sid] = ["%s to %s on %s (%.4f mm)" % (v.rule, _describe(judged, v.obstacle), v.layer, v.margin)
                        for v in vs]
    return [{"site": sid, "violations": vs} for sid, vs in bad.items()]


def plan(snapshot, access=None, preroutes=None, prices=None, board=None, **tuning):
    """Plane access for every plane net of the snapshot. snapshot: the board with the pin map and placement on it
    (pcbweave.snapshot.planned) but not yet the copper of access and preroutes: this step lays the other owners'
    sites and the pre-routes itself, since it replaces its own sites. tuning: Builder's step, reach, reach_far,
    per_pad."""
    t0 = time.perf_counter()
    tech = T.resolve(snapshot["technology"])
    others = {"schema": SCHEMA, "sites": [s for s in (access or {}).get("sites", ()) if s["owner"] != OWNER]}
    planned = S.planned(snapshot, access=others, preroutes=preroutes, technology=tech)
    pad_clearance = board_rules(snapshot, board)
    kernel = Kernel(planned, tech, copper="locked", rule_set=RULE_SET, pad_clearance=pad_clearance)
    builder = C.Builder(kernel, planned, tech, obstacles.reserved(planned, tech, others), prices,
                        standing=others["sites"], **tuning)
    todo = coverage.uncovered(planned)
    planes = coverage.plane_layers(planned)
    pads = [p for net in sorted(todo) for p in todo[net]]
    wide, rounds, t_options, t_solve = set(), 0, 0.0, 0.0
    while True:
        rounds += 1
        t = time.perf_counter()
        options = C.number([o for net in sorted(todo) for o in builder.build(todo[net], planes[net], wide)])
        t_options += time.perf_counter() - t
        sol = solve.solve(pads, options, kernel.rules, tech, planned)
        t_solve += sol.seconds
        left = set(sol.uncovered)
        grow = {p for g in sol.groups if left & set(g) for p in g} - wide
        if not grow:
            break
        wide |= grow
    sites = [_site(snapshot, o) for o in sol.chosen]
    illegal = verify(planned, tech, sites, pad_clearance)
    uncovered = []
    net_of = {p: snapshot["parts"][p[0]]["pads"][p[1]]["net"] for p in pads}
    for p in sol.uncovered:
        net = net_of[p]
        mine = [o for o in options if p in o.pads]
        if not mine:
            reason = why_no_site(builder, kernel, planned, p, planes[net])
        elif sol.group_status[p] == "OPTIMAL":
            group = next(g for g in sol.groups if p in g)
            reason = ("proven (solver OPTIMAL) over the candidates (sites within %.2f mm on a %.2f mm grid, at "
                      "least %.2f mm apart per via type; straight or two-pad stubs): its group of %d pads cannot all "
                      "be served; each of its %d options takes a via site or the space that another pad's chosen "
                      "option needs" % (builder.reach_far, builder.step, C.OPTION_SPACING, len(group), len(mine)))
        else:
            reason = ("not proven: the solver stopped at its time limit (%s) with this pad uncovered among its %d "
                      "options" % (sol.group_status[p], len(mine)))
        uncovered.append({"pad": list(p), "name": coverage.pad_name(snapshot, p), "net": net, "reason": reason})
    doc = {"schema": SCHEMA, "technology": snapshot["technology"], "sites": others["sites"] + sites}
    stats = {"plane_pads": sum(len(coverage.surface_pads(snapshot, n)) for n in planes),
             "to_serve": len(pads), "options": len(options), "sites": len(sites),
             "shared_sites": sum(1 for o in sol.chosen if len(o.pads) > 1), "uncovered": len(sol.uncovered),
             "cost_mm": round(sol.cost, 3), "solver": sol.status, "groups": len(sol.groups),
             "rounds": rounds, "wide_pads": len(wide),
             "seconds_options": round(t_options, 2), "seconds_solve": round(t_solve, 2),
             "seconds": round(time.perf_counter() - t0, 2)}
    return Result(doc, sites, uncovered, illegal, stats)

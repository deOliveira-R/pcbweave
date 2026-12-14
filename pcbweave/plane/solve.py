"""The joint assignment: choose at most one option per pad so that every pad that can be served is served, no two
chosen vias conflict, and the total cost is least. Exact (CP-SAT), not greedy.

The model, in plain words:
- one yes/no variable per option ("this via, with this stub, is built") and one per pad ("this pad is left
  uncovered");
- each pad: the options that serve it, plus its "uncovered" variable, add up to exactly 1;
- each via place: at most one option (one via, one stub polyline per site in access.json);
- two vias too close (their holes closer than the technology's hole-to-hole rule, or, for different nets, their
  copper closer than the clearance) are never both built; nor stubs and vias of different nets that would touch;
- the cost: the options' costs, plus for each uncovered pad a penalty larger than all option costs together. The
  optimum therefore first leaves as few pads uncovered as possible, then is the cheapest way to do so; the solver's
  OPTIMAL status proves both.

The pads split into independent groups (no shared option and no conflict between groups); each group is solved
alone, which keeps every model small. When every option is alone (no sharing, no conflict), this is plain min-cost
matching, which the same model solves.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from ortools.sat.python import cp_model

from .. import snapshot as S
from ..geometry.kernel import BucketIndex
from ..geometry.primitives import core_distance

# integer cost units per mm (chosen: 1 µm, finer than any difference between two grid sites)
COST_SCALE = 1000
# seconds the solver may spend on one group of pads (chosen: far above the measured time on the first board,
# well under a second per group; a group that hits it is reported as FEASIBLE, not OPTIMAL)
SOLVER_SECONDS = 60.0
# one search worker with a fixed seed: the same input always gives the same assignment
SOLVER_WORKERS = 1
SOLVER_SEED = 0


@dataclass
class Solution:
    chosen: list            # the options built
    uncovered: list         # pads left without an option chosen
    status: str             # "OPTIMAL" when every group was solved to optimality, else "FEASIBLE"
    cost: float             # mm, the chosen options' total cost
    groups: list            # the independent groups of pads, each a list of pads
    group_status: dict      # pad -> its group's solver status ("OPTIMAL", "FEASIBLE"; "OPTIMAL" for no options)
    seconds: float


def _via(o, tech, snapshot):
    vt = tech["via_types"][o.via_type]
    return vt["diameter"] / 2.0, vt["drill"] / 2.0, set(S.via_span(snapshot, vt["layers"]))


def _segments(o):
    return list(zip(o.points, o.points[1:])) if o.points else []


def clash(a, b, rules, tech, snapshot):
    """Can options a and b (at different places) not both be built? Same net: only their holes' spacing matters
    (copper of one net may touch). Different nets: copper clearance and hole rules between vias and stubs. A via
    that stands already (an option's `standing`) is board copper every option was judged against by the kernel: only
    the stub of such an option is new."""
    ra, ha, sa = _via(a, tech, snapshot)
    rb, hb, sb = _via(b, tech, snapshot)
    both = not a.standing and not b.standing            # two new vias
    d = math.hypot(a.at[0] - b.at[0], a.at[1] - b.at[1])
    if both and sa & sb and d < ha + hb + rules.hole_to_hole:
        return True
    if a.net == b.net:
        return False
    need = max(rules.clearance(a.net), rules.clearance(b.net))
    if both and sa & sb and d < ra + rb + need:
        return True
    if both and (sa & sb) and (d < ha + rb + rules.hole_clearance or d < hb + ra + rules.hole_clearance):
        return True
    for (p, q) in ((a, b), (b, a)):
        if q.standing:
            continue
        rq, hq, sq = _via(q, tech, snapshot)
        if p.layer in sq:
            for seg in _segments(p):
                g = core_distance("segment", seg, "point", q.at)
                if g < p.width / 2.0 + rq + need or g < p.width / 2.0 + hq + rules.hole_clearance:
                    return True
    if a.layer is not None and a.layer == b.layer:
        for s1 in _segments(a):
            for s2 in _segments(b):
                if core_distance("segment", s1, "segment", s2) < a.width / 2.0 + b.width / 2.0 + need:
                    return True
    return False


class _Extent:
    """An option's box (via and stub) grown by the farthest any rule reaches, for the spatial index."""
    __slots__ = ("option", "bbox")

    def __init__(self, option, grow):
        self.option = option
        pts = [option.at] + list(option.points or ())
        self.bbox = (min(p[0] for p in pts) - grow, min(p[1] for p in pts) - grow,
                     max(p[0] for p in pts) + grow, max(p[1] for p in pts) + grow)


def conflicts(options, rules, tech, snapshot):
    """Pairs (i, j), i < j, of options at different places that cannot both be built."""
    widest = max([tech["via_types"][o.via_type]["diameter"] / 2.0 for o in options] +
                 [o.width / 2.0 for o in options if o.width], default=0.0)
    index = BucketIndex()
    extents = [_Extent(o, widest + rules.reach) for o in options]
    for e in extents:
        index.add(e)
    out = set()
    for e in extents:
        a = e.option
        for f in index.near(e.bbox):
            b = f.option
            if a.key < b.key and a.site != b.site and clash(a, b, rules, tech, snapshot):
                out.add((a.key, b.key))
    return sorted(out)


def _groups(pads, options, pairs):
    """Independent groups of pads: joined when one option serves both, or two of their options conflict."""
    up = {p: p for p in pads}

    def root(p):
        while up[p] != p:
            up[p] = up[up[p]]
            p = up[p]
        return p

    def join(p, q):
        up[root(p)] = root(q)

    by_key = {o.key: o for o in options}
    for o in options:
        for q in o.pads[1:]:
            join(o.pads[0], q)
    sites = {}
    for o in options:
        sites.setdefault(o.site, []).append(o)
    for same in sites.values():
        for o in same[1:]:
            join(same[0].pads[0], o.pads[0])
    for i, j in pairs:
        join(by_key[i].pads[0], by_key[j].pads[0])
    out = {}
    for p in pads:
        out.setdefault(root(p), []).append(p)
    return sorted(out.values())


def _solve_group(pads, options, pairs):
    m = cp_model.CpModel()
    x = {o.key: m.NewBoolVar("o%d" % o.key) for o in options}
    u = {p: m.NewBoolVar("u%s.%d" % p) for p in pads}
    serving = {p: [] for p in pads}
    for o in options:
        for p in o.pads:
            serving[p].append(o)
    for p in pads:
        m.Add(sum(x[o.key] for o in serving[p]) + u[p] == 1)
    sites = {}
    for o in options:
        sites.setdefault(o.site, []).append(x[o.key])
    for lits in sites.values():
        if len(lits) > 1:
            m.AddAtMostOne(lits)
    for i, j in pairs:
        m.AddBoolOr([x[i].Not(), x[j].Not()])
    cost = {o.key: round(o.cost * COST_SCALE) for o in options}
    # leaving a pad uncovered costs more than every option of the group together: fewest uncovered pads first
    penalty = 1 + sum(cost.values())
    m.Minimize(sum(cost[k] * x[k] for k in x) + penalty * sum(u.values()))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = SOLVER_SECONDS
    solver.parameters.num_search_workers = SOLVER_WORKERS
    solver.parameters.random_seed = SOLVER_SEED
    status = solver.Solve(m)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError("plane access: the solver found no assignment (%s); leaving every pad uncovered is "
                           "always one, so the model is wrong" % solver.StatusName(status))
    chosen = [o for o in options if solver.Value(x[o.key])]
    left = [p for p in pads if solver.Value(u[p])]
    return chosen, left, solver.StatusName(status)


def solve(pads, options, rules, tech, snapshot):
    """The least-cost assignment of options to `pads` (each option's key must be its index in `options`)."""
    t = time.perf_counter()
    pairs = conflicts(options, rules, tech, snapshot)
    groups = _groups(pads, options, pairs)
    of_pad = {}
    for o in options:
        of_pad.setdefault(o.pads[0], []).append(o)
    chosen, left, group_status = [], [], {}
    for g in groups:
        opts = [o for p in g for o in of_pad.get(p, ())]
        keys = {o.key for o in opts}
        if not opts:
            left += g
            group_status.update((p, "OPTIMAL") for p in g)
            continue
        c, l, st = _solve_group(g, opts, [(i, j) for i, j in pairs if i in keys and j in keys])
        chosen += c
        left += l
        group_status.update((p, st) for p in g)
    status = "OPTIMAL" if all(s == "OPTIMAL" for s in group_status.values()) else "FEASIBLE"
    return Solution(sorted(chosen, key=lambda o: o.key), sorted(left), status, sum(o.cost for o in chosen),
                    groups, group_status, time.perf_counter() - t)

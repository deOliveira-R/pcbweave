"""The joint assignment is exact: it equals brute-force enumeration over the same options, and beats pad-by-pad
greedy where neighbours compete for one site."""
from pcbweave import snapshot as S
from pcbweave.geometry import Kernel
from pcbweave.plane import candidates as C, coverage, plan, solve
from pcbweave.plane.candidates import Option
from pcbweave.schemas import technology as T


def brute_force(pads, options, pairs):
    """(uncovered count, least scaled cost) over every assignment: each pad served by one option or none."""
    clash = set(pairs)
    best = [None]

    def ok(o, chosen):
        return all(o.site != c.site and (min(o.key, c.key), max(o.key, c.key)) not in clash for c in chosen)

    def go(k, covered, chosen, left, cost):
        if k == len(pads):
            v = (left, cost)
            if best[0] is None or v < best[0]:
                best[0] = v
            return
        p = pads[k]
        if p in covered:
            return go(k + 1, covered, chosen, left, cost)
        go(k + 1, covered, chosen, left + 1, cost)
        for o in options:
            if p in o.pads and not (set(o.pads) & covered) and ok(o, chosen):
                go(k + 1, covered | set(o.pads), chosen + [o], left, cost + round(o.cost * solve.COST_SCALE))
    go(0, frozenset(), [], 0, 0)
    return best[0]


def scaled(sol):
    return len(sol.uncovered), sum(round(o.cost * solve.COST_SCALE) for o in sol.chosen)


def synthetic_options(s, per_pad):
    tech = T.resolve(s["technology"])
    k = Kernel(s, tech, copper="locked", rule_set="plan")
    pads = coverage.surface_pads(s, "GND")
    b = C.Builder(k, s, tech, per_pad=per_pad)
    opts = b.build(pads, coverage.plane_layers(s)["GND"])
    return pads, C.number(opts), k.rules, tech


def test_synthetic_plane_case(plane_pads):
    r = plan(plane_pads)
    assert r.uncovered == [] and r.illegal == []
    assert r.stats["solver"] == "OPTIMAL" and r.stats["sites"] == 6
    assert coverage.uncovered(S.planned(plane_pads, access=r.access)) == {"GND": []}
    # C6 sits in a no-via keep-out: its via stands outside it, on a stub
    c6 = next(x for x in r.sites if x["serves"] == [["C6", 1]])
    keep = plane_pads["keepouts"][0]["polygon"]
    xs, ys = [p[0] for p in keep], [p[1] for p in keep]
    assert not (min(xs) < c6["at"][0] < max(xs) and min(ys) < c6["at"][1] < max(ys))
    assert c6["stub"]["layer"] == "B.Cu"


def test_synthetic_optimum_equals_brute_force(plane_pads):
    pads, opts, rules, tech = synthetic_options(plane_pads, per_pad=3)
    sol = solve.solve(pads, opts, rules, tech, plane_pads)
    assert sol.status == "OPTIMAL"
    assert scaled(sol) == brute_force(pads, opts, solve.conflicts(opts, rules, tech, plane_pads))


def test_contended_site_joint_beats_greedy(plane_pads):
    """Pad A's cheapest site blocks pad B's only site. Greedy (A first, cheapest) leaves B uncovered; the joint
    assignment moves A to its second site and serves both, and brute force agrees."""
    tech = T.resolve(plane_pads["technology"])
    rules = Kernel(plane_pads, tech, rule_set="plan").rules
    a, b = ("C1", 1), ("C2", 1)
    opts = [Option(0, "GND", (10.0, 10.0), "through_060", (a,), None, None, None, 1.0),
            Option(1, "GND", (12.0, 10.0), "through_060", (a,), None, None, None, 2.0),
            Option(2, "GND", (10.2, 10.0), "through_060", (b,), None, None, None, 1.0)]
    pairs = solve.conflicts(opts, rules, tech, plane_pads)
    assert pairs == [(0, 2)]
    sol = solve.solve([a, b], opts, rules, tech, plane_pads)
    assert [o.key for o in sol.chosen] == [1, 2] and sol.uncovered == []
    assert scaled(sol) == brute_force([a, b], opts, pairs) == (0, 3000)


def test_shared_via_beats_two(plane_pads):
    """Two pads whose single options would cost two vias share one when the stubs are short."""
    tech = T.resolve(plane_pads["technology"])
    rules = Kernel(plane_pads, tech, rule_set="plan").rules
    a, b = ("C1", 1), ("C2", 1)
    opts = [Option(0, "GND", (10.0, 10.0), "through_060", (a,), "F.Cu", ((9.5, 10.0), (10.0, 10.0)), 0.2, 1.5),
            Option(1, "GND", (11.0, 10.0), "through_060", (b,), "F.Cu", ((11.5, 10.0), (11.0, 10.0)), 0.2, 1.5),
            Option(2, "GND", (10.5, 11.0), "through_060", (a, b), "F.Cu",
                   ((9.5, 10.0), (10.5, 11.0), (11.5, 10.0)), 0.2, 3.0 - 0.1)]
    sol = solve.solve([a, b], opts, rules, tech, plane_pads)
    assert [o.key for o in sol.chosen] == [2]

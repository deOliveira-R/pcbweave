"""The escape plan: which pin carries which signal, and how each pin leaves the
package, chosen together as ONE exact problem and solved with OR-Tools CP-SAT.

Why one problem: which pin a signal takes decides whether that pin needs a via (a signal whose other end is on the
far face does), and neighbouring vias compete for the same few sites. Choosing the pins first and the vias after
inherits the first choice's mistakes; the greedy tools did exactly that and left pins with no way out.

The choices. For every signal s, every pin p it may take (rules.allowed_pins) and every way o out of p that the
fan-out template offers, one yes/no variable t[s, p, o]:
- a signal that changes face (board.changes_face) may only use via options (o = "via at site k");
- a signal that stays on its face uses the pin's own-layer lane, or a via when that pays: it then needs a second via
  to come back to its face near its destination, and pays for both (RETURN_VIAS);
- a plane pin (a pin that keeps its role, whose net has a plane: the snapshot's plane_nets) is a signal of its own, on its
  own pin: its way to the plane is a via option, or the template's join into the inner pad (the exposed pad) when
  that pad carries its net (the inner pad's own vias, a via_in_pad route, then take it to the plane).
Each chosen way out becomes an access.json site (a lane or join is a site with no via, its stub alone,
docs/CONTRACTS.md section 7). A via with its stub and a join are copper the plan lays (`assigned` after placement).
An open lane is room the plan holds free: its site stays `reserved`, the steps after it keep off it (plane access by
a penalty, placement by its reservations) and the router lays the copper. Locked on the board, lanes made the router
worse (measured on the first board: 8 connections open after one round with 15 lanes locked, 3 without, on two inputs).
The rules (each a constraint):
- every signal gets exactly one (pin, option); every pin carries at most one signal;
- the pin file's functions (rules.py), FDCAN rx/tx on one pair, no two interrupt signals on one EXTI line;
- every site holds at most one via; the template's conflicts hold (two vias too close, a stub, lane or join passing
  too near another pin's via or lane);
- pins that keep their role (supply pins with no plane) and leave on their own layer hold their lane;
- an option the geometry kernel finds illegal for that signal's net (its via, stub or lane hitting another net's pad,
  a keep-out, the edge, locked copper) does not exist. A lane is judged as it would be laid, at each length it may
  have (_Legality): it may end where it first meets copper of its own net (often the destination pad standing in
  front of the pin; a pin whose pad already touches such copper needs no lane copper), or at a stop past a ring of
  via sites (the template's `stops`) when another net's copper stands farther out; each legal length is a choice;
- the turn rule: a lane that ends at its farthest legal stop because another net's copper stands beyond it (it is
  boxed) is left by a track that turns aside at its end, so no pin beside it may lay copper reaching farther out.
The objective: total length from each pin to its signal's destination, with named weights: the stub (pin to its via,
or its join; for a lane, the whole lane's corridor, which it takes in the ring whatever length of copper it lays) and
the onward distance (from the via straight on, since other layers pass under the package; from a lane's end around
the package; none for a plane pin). So of a lane's legal lengths the one nearest its destination wins: the longest,
unless the destination lies behind it. Destinations: zone centres before placement, real pads after (board.py).
With a pin map to stay close to (`stay`, the previous pass's), every signal moved to another pin costs W_MOVE more:
a changed pin map sends the islands it touches back to placement (the flow's second escape pass), so a move must earn its keep.
With `keep` no signal may move at all: that pass only plans the ways out, and ends that loop.

The pin map is one input, free or fixed. Free (the part has a `[mcu.<ref>]` table): each signal is a net that may
take any pin the rules allow, as above, and the plan writes the pin map. Fixed (no such table: a connector, a debug
footprint): the board's nets stay on their pads, and each pad to escape (the escape route's `pads`, else every pad
with a net) is one signal of its own net on its own pin only; pads of one net (several ground pads) are separate
signals, each with its own way out. The rest of the model is the same; there is no pin file, so no function, FDCAN
or EXTI rule, no kept or plane pins and no moves, and no pin map is written (Result.pinmap is None). A pin whose
template options are all vias (the template offers no own-layer lane, e.g. a pad field the board's pad clearance
closes) takes a via even when its signal stays on its face.

Two passes: one before placement, one after it. Before placement (`placed=False`): only fixed parts and locked copper are
obstacles, destinations are zone centres, sites are written `reserved` for placement to keep clear. After placement
(`placed=True`): every part is an obstacle, destinations are pads, sites are written `assigned` (copper the writer
puts on the board). Either pass can be warm-started from a pin map (the previous pass's, or the board's own); the
second pass is normally also told to stay close to the first (`stay`).
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from .. import snapshot as S
from ..geometry import Kernel, pad_clearances
from ..geometry.kernel import GEOM_EPS
from ..geometry.primitives import core_distance
from ..oracle.settings import VIA_COST_MM
from ..schemas.technology import resolve
from . import rules as R
from .board import Body, changes_face, destinations, fixed_pads, own_layer

# --- objective weights (chosen, to be tuned against route campaigns)
W_STUB = 2.0          # per mm of stub or lane: room in the crowded ring round the package is the scarcest there is
W_ONWARD = 1.0        # per mm from the via or the lane's end to the signal's nearest destination
W_MOVE = 10.0         # mm-equivalent per signal on another pin than in the `stay` pin map (chosen, to be tuned: a
                      # move must save more length than this to be worth re-placing the islands it touches)
W_MISSING = 1000.0    # per signal left without a legal way out; used only by the diagnostic relaxation
# a signal that stays on its face but leaves by a via goes down at the pin and comes back up near its destination:
# it pays for these vias (geometry), each priced as the oracle prices a via (oracle.settings.VIA_COST_MM, mm of track
# per via times its type's relative_cost), so the objective weighs them against the way round the package
RETURN_VIAS = 2
COST_PER_MM = 1000    # the objective is integer: 1 unit = 1 µm of weighted length
# --- solver
SOLVE_WORK = 100.0    # the solver's limit, in its own deterministic time (not seconds: a wall-clock limit made the
                      # plan depend on what else the machine was doing, and timed out under load). The first board's
                      # plan takes about 20 (2 s on an idle machine, 16 s beside two placements); a plan
                      # stopped by the limit is still legal, only not proven best (pinmap score proven_optimal 0)
WORKERS = 8           # chosen: CP-SAT's 8-worker portfolio includes the max_lp worker, which proved the optimum of
                      # the first board's plan in 1 to 3 s; with 4 or 1 workers the bound stalled 8 % below it in 30 s
                      # (measured)
REPAIR_HINT = True    # the solver repairs the hint instead of only trying it. Chosen for what it avoids: with a hint,
                      # interleaved workers and a model with no solution, OR-tools 9.15 aborts the whole process
                      # ("Check failed: heuristics.fixed_search != nullptr" in QuickSolveWithHint; met when a
                      # plan was solved again). With the repair the same model returns INFEASIBLE
SEED = 0              # chosen: a fixed seed
INTERLEAVE = True     # the workers take turns in a fixed order, so the same input gives the same plan. Without it
                      # three runs returned three different equal-cost pin maps; with it three identical ones, in
                      # 2.1 s instead of 1.4 s (measured). A plan stopped by SOLVE_WORK is the same every time too
OWNER = "escape"      # access.json owner of the sites this step writes (docs/CONTRACTS.md section 7)


class Infeasible(Exception):
    """No escape plan obeys every rule. `missing` names the signals the relaxation could not give a way out."""

    def __init__(self, message, missing=()):
        super().__init__(message)
        self.missing = list(missing)


class TimedOut(Exception):
    """The solver found no plan within its time limit: nothing is proven either way."""


@dataclass
class Result:
    pinmap: dict
    access: dict
    status: str                  # OPTIMAL or FEASIBLE (CP-SAT's word)
    objective_mm: float
    bound_mm: float
    seconds: float               # the whole plan: inputs, legality, model, solve
    solve_seconds: float
    choices: dict = field(default_factory=dict)    # signal -> (pin, way id: an option id, a lane's with its length)
    stats: dict = field(default_factory=dict)


def escape_route(board, ref):
    """The board.toml escape route of this part ({"id", "template"}), or None."""
    for r in board.get("routes", []):
        if r["kind"] == "escape" and r["part"] == ref:
            return r
    return None


def own_site(site, ref):
    """Is this access.json site one the escape plan of part `ref` wrote (and replaces)? The escape sites of other
    parts are obstacles like any other copper."""
    return site["owner"] == OWNER and any(r == ref for r, _ in site["serves"])


def _obstacle_snapshot(snapshot, ref, assignable, placed, access, preroutes, tech):
    """The snapshot the kernel judges against: the planned board with every other site and the pre-routes as
    locked copper (this part's escape sites are what the plan replaces), this part's assignable pads carrying no net
    (the plan chooses them), and before placement only the fixed parts standing."""
    others = dict(access, sites=[s for s in access["sites"] if not own_site(s, ref)]) if access else None
    snap = S.planned(snapshot, access=others, preroutes=preroutes, technology=tech)
    for i in assignable:
        snap["parts"][ref]["pads"][i]["net"] = None
    if not placed:
        gone = {r for r, p in snap["parts"].items() if not p["fixed"] and r != ref}
        snap["parts"] = {r: p for r, p in snap["parts"].items() if r not in gone}
        snap["keepouts"] = [k for k in snap["keepouts"] if k["part"] not in gone]
    return snap


def option_kind(option):
    """What a template option lays: "via" (a via at its site, with its stub), "join" (a stub into an inner pad) or
    "lane" (a stub straight out on the pin's own layer)."""
    if option["site"] is not None:
        return "via"
    return "join" if "joins" in option else "lane"


def _along(points, length):
    """The polyline from its start to `length` mm along it."""
    out, left = [points[0]], length
    for a, b in zip(points, points[1:]):
        d = math.dist(a, b)
        if d >= left:
            f = left / d if d > 0 else 0.0
            out.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
            return out
        out.append(b)
        left -= d
    return out


def _point(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def _crossing(a, b, item):
    """(entry, exit) as fractions of segment ab where its centreline runs on the item's copper, or None. The item is
    convex (a pad, a track's capsule, a via's disc), so the centreline is on it along one stretch, found by bisection
    to within GEOM_EPS of length: the entry is where the stretch from a first reaches the copper, the exit the last
    point on it."""
    seg = math.dist(a, b)

    def reaches(t):            # does the centreline from a to t touch the copper? (false, then true, along ab)
        return core_distance("segment", (a, _point(a, b, t)), item.core_kind, item.core) - item.radius <= 0.0

    def on(t):                 # is the centreline's point at t on the copper? (true on [entry, exit] only)
        return core_distance("point", _point(a, b, t), item.core_kind, item.core) - item.radius <= 0.0

    if not reaches(1.0):
        return None
    lo, hi = 0.0, 1.0
    if on(0.0):
        hi = 0.0
    while (hi - lo) * seg > GEOM_EPS:
        mid = (lo + hi) / 2.0
        lo, hi = (lo, mid) if reaches(mid) else (mid, hi)
    entry = hi
    lo, hi = entry, 1.0
    if on(1.0):
        return entry, 1.0
    while (hi - lo) * seg > GEOM_EPS:
        mid = (lo + hi) / 2.0
        lo, hi = (mid, hi) if on(mid) else (lo, mid)
    return entry, lo


class _Legality:
    """Is a way out (a via option with its stub, a lane, a join) legal for a net? Judged by the geometry kernel with
    the planning rules, against other nets' pads, the keep-outs, the edge and locked copper.

    A lane is judged as it would be laid. A part often stands in front of the pin: when that is the signal's own
    destination (or other copper of its net lies across the lane, a pre-route from the pin), its pads are no
    obstacle, and the lane ends where its centreline first runs onto that copper (halfway across it, so the end lies
    in it); when the pin's own pad already touches such copper, no lane copper is needed at all. Other nets' copper
    in the way shortens the lane to the farthest of its stops (past a ring of via sites, fan-out template) it can
    legally reach; the rings beyond are then the obstacle's, and no via of another pin can stand there either. With
    no stop legal the lane is illegal, and the signal takes another pin or a via.

    Speed: options share their vias (a site serves several pins) and their first stub piece, so each piece (a via at
    a site, a stub segment of a pin) is judged once with no net, every obstacle then counting as another net's at the
    default class's clearance. That verdict is exact for a net whose class needs the same clearance unless a
    violation was against copper of that very net; only then is the piece judged again with its net."""

    def __init__(self, kernel, obstacles, ref, pad_index, layer, template, part):
        self.k, self.obstacles, self.ref, self.pad_index, self.layer = kernel, obstacles, ref, pad_index, layer
        self.sites = {s["id"]: s for s in template["sites"]}
        self.part = part
        self.cache = {}
        self.lane_ways = {}
        self.default_clearance = kernel.rules.clearance(None)

    def _net_of(self, key):
        kind, k = key
        if kind == "pad":
            return self.obstacles["parts"][k[0]]["pads"][k[1]]["net"]
        if kind in ("track", "via"):
            return self.obstacles[kind + "s"][k]["net"]
        return None

    def _piece(self, key, net, judge):
        if (key, None) not in self.cache:
            self.cache[key, None] = judge(None)
        v = self.cache[key, None]
        same_clearance = self.k.rules.clearance(net) == self.default_clearance
        if same_clearance and (v.legal or all(self._net_of(x.obstacle) != net for x in v.violations)):
            return v.legal
        if (key, net) not in self.cache:
            self.cache[key, net] = judge(net)
        return self.cache[key, net].legal

    def _stub(self, pin, points, width, net):
        own = ("pad", (self.ref, self.pad_index[pin]))
        for a, b in zip(points, points[1:]):
            if not self._piece(("stub", pin, a, b, width), net,
                               lambda n: self.k.track(a, b, width, self.layer, n, ignore=own)):
                return False
        return True

    def via(self, pin, option, net):
        """Is this via option (its via and stub) legal for the net?"""
        s = self.sites[option["site"]]
        at = S.to_board(self.part, s["at"])
        # the template keeps every site clear of all the package's pads, so a via needs no exemption for its own pad
        if not self._piece(("via", s["id"]), net, lambda n: self.k.via(at, s["via_type"], n)):
            return False
        return self._stub(pin, [tuple(S.to_board(self.part, p)) for p in option["stub"]], option["width"], net)

    def _own_reach(self, pin, points, net):
        """How far along the lane (mm) it first runs onto copper of its own net, halfway across that copper: 0.0 when
        the pin's pad already touches it, None when it meets none."""
        if net is None:
            return None
        own_key = ("pad", (self.ref, self.pad_index[pin]))
        own = self.k.board.pad_items[(self.ref, self.pad_index[pin])]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        box = (min(xs), min(ys), max(xs), max(ys))
        mine = [it for it in self.k.copper[self.layer].near(box) if it.net == net and it.key != own_key]
        start, done = 0.0, 0.0              # mm along the lane: where it leaves its pad; where the segment begins
        for a, b in zip(points, points[1:]):
            seg = math.dist(a, b)
            if done == 0.0:
                leave = _crossing(a, b, own)
                start = leave[1] * seg if leave else 0.0
            hits = [c for c in (_crossing(a, b, it) for it in mine) if c is not None]
            if hits:
                entry, out = min(hits)
                return 0.0 if done + entry * seg <= start + GEOM_EPS else done + (entry + out) / 2.0 * seg
            done += seg
        return None

    def lanes(self, pin, option, net):
        """The legal ways to lay a lane or join option for the net: [(suffix, board polyline or None for no copper,
        boxed)]: suffix "" (the option as drawn), "@<stop index>", "@own" (to its net's copper) or "@none" (no
        copper). A join is laid whole. A lane (module text) may end where it runs onto copper of its net, or at any of
        its stops (the template's `stops`, its whole stub without them) short of that; `boxed` marks the farthest
        legal stop when the next one is not legal: beyond it stands another net's copper, so a track leaving there
        must turn aside (the turn rule in plan())."""
        key = (pin, option["id"], net)
        if key in self.lane_ways:
            return self.lane_ways[key]
        points = [tuple(S.to_board(self.part, p)) for p in option["stub"]]
        width = option["width"]
        if option_kind(option) == "join":
            self.lane_ways[key] = [("", points, False)] if self._stub(pin, points, width, net) else []
            return self.lane_ways[key]
        whole = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
        reach = self._own_reach(pin, points, net)
        if reach == 0.0:
            self.lane_ways[key] = [("@none", None, False)]
            return self.lane_ways[key]
        ends = [x for x in option.get("stops", [whole]) if reach is None or x < reach]
        ends += [reach] if reach is not None else []
        out = []
        for k, end in enumerate(ends):        # a longer lane holds every shorter one: legal ends are a prefix
            cut = _along(points, end)
            if not self._stub(pin, cut, width, net):
                if out:
                    out[-1] = (out[-1][0], out[-1][1], True)
                break
            out.append(("@own" if end == reach else "@%d" % k, cut, False))
        self.lane_ways[key] = out
        return out


def _sides(template):
    """({pin: outward unit vector}, {pin: [the pins beside it]}) for the pins with an own-layer lane, in the
    template's library frame: a lane runs straight out, so it gives its pin's side; the pins beside a pin are its
    nearest neighbours along that side, one each way."""
    outward, rows = {}, {}
    for pin, opts in template["pins"].items():
        lane = next((o for o in opts if option_kind(o) == "lane"), None)
        if lane is None:
            continue
        (ax, ay), (bx, by) = lane["stub"][0], lane["stub"][-1]
        d = math.hypot(bx - ax, by - ay)
        u = ((bx - ax) / d, (by - ay) / d)
        outward[pin] = u
        side = (S.r6(u[0]), S.r6(u[1]))
        rows.setdefault(side, []).append((ax * -u[1] + ay * u[0], pin))
    beside = {}
    for row in rows.values():
        row.sort()
        for k, (_, pin) in enumerate(row):
            beside[pin] = [row[j][1] for j in (k - 1, k + 1) if 0 <= j < len(row)]
    return outward, beside


def _hint(m, assignments, t, cost, xv, edges, blocked, takes):
    """Warm start from a pin map: each hinted signal on its hinted pin, with the cheapest way out that does not
    conflict with those already taken (in pin order). takes: {way id: the "used" items it takes (itself, its
    option, its site)}. A complete hint lets the solver start from a full plan; where the greedy completion finds no
    way out, only the pin is hinted."""
    hinted = {a["net"]: a["pin"] for a in assignments}
    adj = {}
    for a, b in edges:
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    options = {}
    for (net, pin, oid) in t:
        options.setdefault((net, pin), []).append((cost[net, pin, oid], oid))
    taken, pick = set(), {}
    for net in sorted(hinted, key=lambda n: (int(hinted[n]), n)):
        for _, oid in sorted(options.get((net, hinted[net]), [])):
            items = takes[oid]
            if items & (blocked | taken) or any(adj.get(i, set()) & taken for i in items):
                continue
            taken |= items
            pick[net] = (hinted[net], oid)
            break
    for (net, pin, oid), v in t.items():
        if net in pick:
            m.AddHint(v, 1 if (pin, oid) == pick[net] else 0)
    for (net, pin), v in xv.items():
        if net in hinted:
            m.AddHint(v, 1 if hinted[net] == pin else 0)


def _clique_cover(edges):
    """Groups of mutually conflicting items that together cover every conflict (pair) once at least: "at most one of
    this group" is the same rule as its pairs, and much tighter for the solver's bound. Greedy and deterministic:
    each uncovered pair grows into a clique by the common neighbour of highest degree, then the next."""
    adj = {}
    for a, b in edges:
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    rank = {v: i for i, v in enumerate(sorted(adj, key=lambda v: (-len(adj[v]), v)))}
    covered, out = set(), []
    for a, b in sorted(edges, key=lambda e: (rank[e[0]] + rank[e[1]], e)):
        if (a, b) in covered:
            continue
        clique, cand = [a, b], adj[a] & adj[b]
        while cand:
            v = min(cand, key=rank.get)
            clique.append(v)
            cand &= adj[v]
        for i, x in enumerate(clique):
            for y in clique[i + 1:]:
                covered.add((min(x, y), max(x, y)))
        out.append(clique)
    return out


def _pad_index(part, template):
    """{pad number: pad index} for the template's pins: each must be exactly one copper pad of the part."""
    out = {}
    for n in template["pins"]:
        found = [i for i, q in enumerate(part["pads"]) if q["number"] == n and q["layers"]]
        if len(found) != 1:
            raise ValueError("template %s: pin %s is %d copper pads of the part, not one" % (template["name"], n,
                                                                                         len(found)))
        out[n] = found[0]
    return out


def _pin_order(pin):
    """Pad numbers in their natural order (numbers by value, names after shorter ones)."""
    return (len(pin), pin)


def _free_signals(snapshot, board, ref, part, pad_index, template):
    """A free pin map (the part's [mcu.<ref>]): {signal: (net, allowed pins)} with each signal named by its net and
    each plane pin by REF.pin, and (mcu, pin file, signals by net, the I/O pins, the assignable pins, the kept pins
    {pin: net}, the plane pins' keys)."""
    mcu = board["mcu"][ref]
    pin_file = S.load_pin_file(mcu["pin_file"])
    signals = {s["net"]: s for s in mcu["signals"]}
    for net in signals:
        if net not in snapshot["nets"]:
            raise ValueError("signal %s of [mcu.%s] is not a net of the board" % (net, ref))
    forgotten = S.unlisted(part, pin_file, set(signals))
    if forgotten:
        raise ValueError("[mcu.%s] does not list these nets the board has on its I/O pins: %s" % (
            ref, ", ".join("%s (pin %s)" % x for x in forgotten)))
    io = S.io_pins(pin_file) & set(pad_index)
    fixed_pins = {s["pin"] for s in signals.values() if "pin" in s}
    assignable = sorted(io | (fixed_pins & set(pad_index)), key=int)
    # pins that keep their role, with their snapshot net: a plane pin (its net has a plane) is a signal of its own
    # that needs its way down; every other one holds its lane
    planes = set(snapshot["plane_nets"])
    kept, wants = {}, {}
    for n in sorted(pad_index, key=_pin_order):
        net = part["pads"][pad_index[n]]["net"]
        if n in assignable or net is None:
            continue
        if net in planes:
            wants["%s.%s" % (ref, n)] = (net, [n])
        else:
            kept[n] = net
    plane = set(wants)
    for net, s in signals.items():
        allowed = R.allowed_pins(pin_file, mcu, s)
        for pin in allowed:
            if pin not in pad_index:
                raise ValueError("signal %s: pin %s is not a pin of %s's fan-out template" % (net, pin,
                                                                                            template["name"]))
        wants[net] = (net, allowed)
    return wants, (mcu, pin_file, signals, io, assignable, kept, plane)


def _fixed_signals(board, ref, part, pad_index, template):
    """A fixed pin map: {signal: (net, [its pad])}, one signal per pad to escape (the escape route's `pads`, else
    every copper pad with a net), named ref.pad."""
    route = escape_route(board, ref)
    if route is None:
        raise ValueError("%s has neither an [mcu.%s] table nor an escape route" % (ref, ref))
    wants = {}
    for n in sorted(set(fixed_pads(part, route)), key=_pin_order):
        if n not in pad_index:
            raise ValueError("route %s: pad %s of %s has no way out in template %s" % (route["id"], n, ref,
                                                                                    template["name"]))
        net = part["pads"][pad_index[n]]["net"]
        if net is None:
            raise ValueError("route %s: pad %s of %s carries no net" % (route["id"], n, ref))
        wants["%s.%s" % (ref, n)] = (net, [n])
    return wants


def plan(snapshot, board, ref, template, *, placed, zones=None, access=None, preroutes=None, hint=None, stay=None,
         keep=False, allow_missing=False, work=SOLVE_WORK, source=None):
    """Solve the escape plan of part `ref`. snapshot: pcbweave/1; board: the loaded board.toml (its `mcu.<ref>`, or
    for a part with a fixed pin map its escape route, and routes); template: a loaded fan-out template for the
    part's footprint; placed: see the module text; zones: the floor plan (needed before placement); access: an
    existing access.json (sites of other owners and other parts are kept and are obstacles); preroutes: pre-routed
    copper (obstacles); hint: a pin map to start from; stay: a pin map to stay close to (each signal moved off its
    pin there costs W_MOVE); keep: no signal of `stay` may leave its pin (only the ways out are planned: the pass
    that ends a settling loop). allow_missing: solve the relaxation in which any signal or plane pin may go without
    a way out (at W_MISSING each), to name the ones that cannot have one."""
    t0 = time.perf_counter()
    part = snapshot["parts"][ref]
    if part["footprint"] not in template["footprints"]:
        raise ValueError("template %s does not fit %s's footprint %s" % (template["name"], ref, part["footprint"]))
    if not placed and zones is None:
        raise ValueError("before placement the escape plan needs the floor plan (zones.json) for its destinations")
    tech = resolve(snapshot["technology"])
    pad_index = _pad_index(part, template)          # pad number -> pad index
    layer = own_layer(part)
    free = ref in board.get("mcu", {})
    if free:
        wants, (mcu, pin_file, signals, io, assignable, kept, plane) = _free_signals(snapshot, board, ref, part,
                                                                                   pad_index, template)
    else:
        wants = _fixed_signals(board, ref, part, pad_index, template)
        mcu, pin_file, signals, io, assignable, kept, plane = None, None, {}, set(), [], {}, set()

    obstacles = _obstacle_snapshot(snapshot, ref, [pad_index[n] for n in assignable], placed, access, preroutes, tech)
    pad_clearance = pad_clearances(board)
    kernel = Kernel(obstacles, tech, copper="locked", rule_set="plan", pad_clearance=pad_clearance)
    legal = _Legality(kernel, obstacles, ref, pad_index, layer, template, part)
    body = Body(part, pad_index.values())
    site_of = {s["id"]: s for s in template["sites"]}
    inner_net = {q["number"]: q["net"] for i, q in enumerate(part["pads"]) if i not in pad_index.values()}
    return_via = {vt: RETURN_VIAS * VIA_COST_MM * spec["relative_cost"] for vt, spec in tech["via_types"].items()}

    def length(points):
        return sum(math.dist(a, b) for a, b in zip(points, points[1:])) if points else 0.0

    # each pin's side (outward unit vector, library frame), from its lane: radial() is how far out a library point of
    # that side lies, and the pins beside a pin are its nearest on its side, one each way (the turn rule)
    via_radius = {vt: spec["diameter"] / 2.0 for vt, spec in tech["via_types"].items()}
    outward, beside = _sides(template)

    def radial(pin, p):
        u = outward[pin]
        return p[0] * u[0] + p[1] * u[1]

    # ------------------------------------------------------------------------------------- the choices
    # A signal that changes face takes a via; one that stays takes the pin's lane, or a via and the way back; a
    # plane pin takes a via or its join into the inner pad of its net. A choice is a way out (a template option, or
    # one of a lane's legal lengths: its id with a suffix); its copper in the board frame (None: no copper) is kept
    # for the output, and how far out it reaches for the turn rule.
    m = cp_model.CpModel()
    t = {}                       # (signal, pin, way id) -> var
    cost, laid = {}, {}
    base = {}                    # way id -> its template option id
    boxed, reach = set(), {}     # (signal, pin, way id): the boxed lane ends; how far out each choice reaches
    far = {key: key not in plane and changes_face(snapshot, ref, net) for key, (net, _) in wants.items()}
    for key, (net, pins) in wants.items():
        dest = [] if key in plane else destinations(snapshot, ref, net, zones=None if placed else zones)
        if key not in plane and not dest:
            raise ValueError("signal %s has no other pad on the board" % key)
        for pin in pins:
            for o in template["pins"][pin]:
                kind = option_kind(o)
                if key in plane:
                    if kind == "lane" or (kind == "join" and inner_net.get(o["joins"]) != net):
                        continue
                elif kind == "join" or (kind == "lane" and far[key]):
                    continue
                ways = []                   # (way id, copper, stub cost length, onward, the way back, boxed)
                if kind == "via":
                    if not legal.via(pin, o, net):
                        continue
                    points = [tuple(S.to_board(part, p)) for p in o["stub"]]
                    site = site_of[o["site"]]
                    e = tuple(S.to_board(part, site["at"]))
                    back = return_via[site["via_type"]] if key not in plane and not far[key] else 0.0
                    ways.append((o["id"], points, length(points), min((math.dist(e, d) for d in dest), default=0.0),
                                 back, False))
                else:
                    # a lane takes its whole corridor in the ring (its conflicts are the whole lane's), however much
                    # copper it lays; with no copper the pin's pad already touches copper of its net, which goes on,
                    # and it takes nothing
                    corridor = length([tuple(S.to_board(part, p)) for p in o["stub"]])
                    for suffix, points, shut in legal.lanes(pin, o, net):
                        wid = o["id"] + suffix
                        if points is None:
                            ways.append((wid, None, 0.0, 0.0, 0.0, shut))
                        else:
                            ways.append((wid, points, corridor if kind == "lane" else length(points),
                                         min((body.path_length(points[-1], d) for d in dest), default=0.0), 0.0, shut))
                for wid, points, stub_mm, onward, back, shut in ways:
                    base[wid] = o["id"]
                    t[key, pin, wid] = m.NewBoolVar("t[%s,%s,%s]" % (key, pin, wid))
                    cost[key, pin, wid] = W_STUB * stub_mm + W_ONWARD * onward + back
                    laid[key, pin, wid] = points
                    if shut:
                        boxed.add((key, pin, wid))
                    if pin in outward:           # copper's farthest point out, a via's whole pad included
                        far_out = [radial(pin, S.to_local(part, p)) for p in points] if points else \
                            [radial(pin, o["stub"][0])]
                        if o["site"] is not None:
                            far_out.append(radial(pin, site_of[o["site"]]["at"]) +
                                           via_radius[site_of[o["site"]]["via_type"]])
                        reach[key, pin, wid] = max(far_out)

    by_signal, by_pin, by_option = {}, {}, {}
    for (key, pin, wid), v in t.items():
        by_signal.setdefault(key, []).append(v)
        by_pin.setdefault(pin, []).append(v)
        if laid[key, pin, wid] is not None:     # a lane with no copper takes no room: it has no conflicts
            by_option.setdefault(base[wid], []).append(v)
    missing = {}
    for key in wants:
        if allow_missing:
            missing[key] = m.NewBoolVar("missing[%s]" % key)
            m.AddExactlyOne(by_signal.get(key, []) + [missing[key]])
        elif key not in by_signal:
            raise Infeasible("signal %s has no legal pin and way out at all" % key, [key])
        else:
            m.AddExactlyOne(by_signal[key])
    for pin, vs in by_pin.items():
        m.AddAtMostOne(vs)

    x = {}                       # (signal, pin) -> var: the signal sits on the pin
    for (key, pin, _), v in t.items():
        x.setdefault((key, pin), []).append(v)
    xv = {}
    for k, vs in x.items():
        xv[k] = m.NewBoolVar("x[%s,%s]" % k)
        m.Add(xv[k] == sum(vs))

    # one "used" literal per option and per site that some choice can use
    option_site = {o["id"]: o["site"] for opts in template["pins"].values() for o in opts}
    option_pin = {o["id"]: pin for pin, opts in template["pins"].items() for o in opts}
    use, site_users = {}, {}
    for oid, vs in sorted(by_option.items()):
        use[oid] = m.NewBoolVar("use[%s]" % oid)
        m.Add(use[oid] == sum(vs))
        if option_site[oid] is not None:
            site_users.setdefault(option_site[oid], []).append(use[oid])
    for sid, us in sorted(site_users.items()):
        use[sid] = m.NewBoolVar("use[%s]" % sid)
        m.Add(use[sid] == sum(us))          # a boolean: at most one via per site
    # kept pins hold their lane: whatever conflicts with it is not used
    held = {next(o["id"] for o in template["pins"][n] if option_kind(o) == "lane") for n in kept}
    edges, blocked = set(), set()
    for a, b in template.get("conflicts", []):
        if a in held and b in held:
            raise Infeasible("two kept pins' lanes conflict in template %s: %s, %s" % (template["name"], a, b))
        if a in held or b in held:
            other = b if a in held else a
            blocked.add(other)
            if other in use:
                m.Add(use[other] == 0)
        elif a in use and b in use:
            edges.add((min(a, b), max(a, b)))
    by_pin_option = {}
    for oid in use:
        if oid in option_pin:
            by_pin_option.setdefault(option_pin[oid], []).append(oid)
    for opts in by_pin_option.values():          # a pin takes one option: its options all conflict
        opts.sort()
        edges.update((x, y) for i, x in enumerate(opts) for y in opts[i + 1:])
    n_conflicts = len(edges)
    for clique in _clique_cover(edges):
        m.AddAtMostOne([use[v] for v in clique])
    # the turn rule: a boxed lane (another net's copper stands beyond its end) is left by a track that turns aside
    # at its end, so no pin beside it may lay copper that reaches farther out than that end
    on_pin = {}
    for k in t:
        on_pin.setdefault(k[1], []).append(k)
    n_turns = 0
    for k in sorted(boxed):
        farther = [t[x] for q in beside.get(k[1], ()) for x in sorted(on_pin.get(q, ()))
                   if reach[x] > reach[k] + GEOM_EPS]
        if farther:
            m.Add(sum(farther) == 0).OnlyEnforceIf(t[k])
            n_turns += len(farther)

    # FDCAN: rx and tx of one pair
    for net, s in signals.items():
        if s["function"] != "fdcan_rx":
            continue
        mate = s["pair"]
        if signals[mate]["function"] != "fdcan_tx":
            raise ValueError("signal %s: its pair %s is not an fdcan_tx signal" % (net, mate))
        # b: the pair in use. Each side sits on that pair's pin, unless the relaxation leaves that side without a
        # pin (then only the other side decides the pair). Each side's pins are pair pins only (rules.allowed_pins)
        # and it takes exactly one pin unless missing, so one pair is in use whenever a side has a pin.
        choice = []
        for rx, tx in pin_file["fdcan_pairs"]:
            b = m.NewBoolVar("pair[%s,%s]" % (rx, tx))
            for side, pin in ((net, str(rx)), (mate, str(tx))):
                on = xv.get((side, pin), 0)
                m.Add(on <= b)
                m.Add(on + missing.get(side, 0) >= b)
            choice.append(b)
        m.AddAtMostOne(choice)

    # one interrupt signal per EXTI line
    per_line = {}
    for (net, pin), v in xv.items():
        if net in signals and "exti" in R.functions(signals[net]):
            per_line.setdefault(R.exti_line(pin_file, pin), []).append(v)
    for vs in per_line.values():
        m.AddAtMostOne(vs)

    stay_pin = {a["net"]: a["pin"] for a in (stay or {}).get("parts", {}).get(ref, {}).get("assignments", [])}
    moved = {k: v for k, v in xv.items() if k[0] in stay_pin and k[1] != stay_pin[k[0]]}
    if keep:
        for v in moved.values():
            m.Add(v == 0)
    m.Minimize(sum(int(round(COST_PER_MM * c)) * t[k] for k, c in cost.items())
               + sum(int(round(COST_PER_MM * W_MOVE)) * v for v in moved.values())
               + sum(int(round(COST_PER_MM * W_MISSING)) * v for v in missing.values()))

    if hint is not None and free:
        takes = {wid: {base[wid]} | ({option_site[base[wid]]} if option_site[base[wid]] is not None else set())
                 for (_, _, wid) in t}
        _hint(m, hint.get("parts", {}).get(ref, {}).get("assignments", []), t, cost, xv, edges, blocked, takes)

    solver = cp_model.CpSolver()
    solver.parameters.max_deterministic_time = work
    solver.parameters.num_workers = WORKERS
    solver.parameters.random_seed = SEED
    solver.parameters.interleave_search = INTERLEAVE
    solver.parameters.repair_hint = REPAIR_HINT
    ts = time.perf_counter()
    status = solver.Solve(m)
    solve_seconds = time.perf_counter() - ts
    if status == cp_model.UNKNOWN:
        raise TimedOut("no escape plan found within the solver's limit of %.0f (not a proof that none exists)" % work)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        if allow_missing:
            raise Infeasible("the relaxation has no solution (status %s)" % solver.StatusName(status))
        raise Infeasible("no escape plan obeys every rule (status %s); run with allow_missing to name the signals"
                         % solver.StatusName(status))

    choices = {}
    for (key, pin, oid), v in t.items():
        if solver.Value(v):
            choices[key] = (pin, oid)
    left_out = sorted(n for n, v in missing.items() if solver.Value(v))
    route = escape_route(board, ref)
    options = {o["id"]: o for opts in template["pins"].values() for o in opts}
    status_word = "assigned" if placed else "reserved"
    sites, assignments = [], []
    for key, (net, _) in wants.items():
        if key not in choices:
            continue
        pin, wid = choices[key]
        o = options[base[wid]]
        points = laid[key, pin, wid]
        escape = None
        if points is not None:
            escape = "%s.%s" % (ref, pin)
            full = [tuple(S.to_board(part, p)) for p in o["stub"]]
            local = o["stub"] if points == full else [S.to_local(part, p) for p in points]
            site = site_of[o["site"]] if o["site"] is not None else None
            serves = [[ref, pad_index[pin]]] + [[ref, i] for i, q in enumerate(part["pads"])
                                                if option_kind(o) == "join" and q["number"] == o["joins"]]
            # an open lane is never copper of ours: it stays reserved (room held free), and the router lays it
            held = option_kind(o) == "lane"
            sites.append({"id": escape, "owner": OWNER, "status": "reserved" if held else status_word, "frame": ref,
                          "at": list(site["at"] if site else local[-1]),
                          "via_type": site["via_type"] if site else None, "net": net, "serves": serves,
                          "stub": {"layer": layer, "width": o["width"], "points": [list(p) for p in local]},
                          "template": {"name": template["name"], "option": o["id"], "site": o["site"]},
                          "intent": route["id"] if route else None})
        if key in signals:
            assignments.append({"net": net, "pin": pin, "function": signals[key]["function"],
                                "fixed": "pin" in signals[key], "escape": escape})
    assignments.sort(key=lambda a: int(a["pin"]))
    taken = {a["pin"] for a in assignments}
    moved_nets = sorted(net for (net, pin), v in moved.items() if solver.Value(v))
    stub_mm = sum(length(laid[key, pin, oid]) for key, (pin, oid) in choices.items())
    took = {key: option_kind(options[base[wid]]) for key, (pin, wid) in choices.items()
            if laid[key, pin, wid] is not None}
    objective = solver.ObjectiveValue() / COST_PER_MM
    pinmap = None
    if free:
        pinmap = {"schema": "pcbweave-pinmap/1", "source": source or "pcbweave.escape",
                  "parts": {ref: {"pin_file": mcu["pin_file"], "assignments": assignments,
                                  "unused": sorted((n for n in io if n not in taken), key=int),
                                  "score": {"objective": round(objective, 3), "stub_length": round(stub_mm, 3),
                                            "bound": round(solver.BestObjectiveBound() / COST_PER_MM, 3),
                                            "missing": len(left_out),
                                            "moved": len(moved_nets),
                                            "proven_optimal": 1.0 if status == cp_model.OPTIMAL else 0.0}}}}
    kept_sites = [s for s in (access or {}).get("sites", []) if not own_site(s, ref)]
    access_doc = {"schema": "pcbweave-access/1", "technology": snapshot["technology"],
                  "sites": kept_sites + sorted(sites, key=lambda s: _pin_order(s["id"][len(ref) + 1:]))}
    result = Result(pinmap, access_doc, solver.StatusName(status), objective,
                    solver.BestObjectiveBound() / COST_PER_MM, time.perf_counter() - t0, solve_seconds, choices,
                    {"variables": len(t), "conflicts": n_conflicts, "turns": n_turns,
                     "solver_work": solver.ResponseProto().deterministic_time,    # in the unit of SOLVE_WORK
                     "kept_pins": sorted(kept, key=int), "plane_pins": sorted(plane), "face_changing": sorted(k for k in wants if far[k]),
                     "missing": left_out, "moved": moved_nets,
                     "sites": sum(1 for x in sites if not S.is_lane(x)),
                     "plane_vias": sum(1 for k, kind in took.items() if k in plane and kind == "via"),
                     "lanes": sum(1 for k, kind in took.items() if kind == "lane"),
                     "joins": sum(1 for k, kind in took.items() if kind == "join"),
                     "no_copper": sorted(k for k, (pin, oid) in choices.items() if laid[k, pin, oid] is None)})
    return result

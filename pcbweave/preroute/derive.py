"""Routing intents (board.toml [[routes]]) -> pre-routes: the step after placement.

The board's intent names nets, pads, parts, layers and widths; it never holds a copper coordinate. This module reads
the PLACED board (a snapshot) and derives the copper each intent asks for, so when a part moves, its pre-routes move
with it on the next run. Where each kind of intent lands (docs/CONTRACTS.md section 5):

| kind            | how it is derived                                                    | written to                        |
|-----------------|----------------------------------------------------------------------|-----------------------------------|
| `path`          | a maze search (search.py) from pad to pad, on the given layers in order | preroutes.json tracks, vias    |
| `pair`          | each net as a path through the `via` parts; the second hugs the first | preroutes.json tracks, vias       |
| `link`          | a search on the first part's face, ending in a straight `approach` leg | preroutes.json tracks            |
| `stub`          | a straight leg out of the pad, away from the part's centre           | preroutes.json tracks             |
| `via_in_pad`    | a via at each named pad's centre                                     | access.json site (owner preroute) |
| `vias_beside`   | a row of `count` vias along the pads' nearest free side, joined      | access.json sites (stub: the leg  |
|                 |                                                                      | to the pad); the row track: tracks|
| `keepout_under` | each part's courtyard, grown by `margin`                             | preroutes.json keepouts           |
| `copper_area`   | the box of the covered pads and of their parts' via sites of that net, grown by `margin`, one zone per layer | preroutes.json zones (`finish`) |
| `pour`          | the board outline, one zone per layer                                | preroutes.json zones              |
| `escape`        | not here: the escape planner (access.json owner `escape`)            | -                                 |
| `stitching`     | not here: laid after routing by pcbweave.finish                       | -                                 |

Copper intents are derived one after another; each one sees all copper laid before it (the snapshot's locked copper,
the other owners' assigned access sites, and the earlier pre-routes) as obstacles. The order is by freedom, the least
free first: the keep-outs of `keepout_under` intents, then the intents whose copper has one place only (RIGID_KINDS: a
stub, a via in a pad), then those a search can bend round what stands (in board.toml's order within each group). So an
intent with no choice is never shut out by one that had a choice (measured on the first board: a pair's track laid first took
the room of the via in the ESD array's ground pad, and its ground stayed open in every run). Every track and via is judged by the geometry kernel under the
planning rules (KiCad's clearances, plus the router's edge strip and no plain via in a pad or its paste). A via
standing in a pad (`via_in_pad`) is judged by KiCad's own rules, since standing in the pad is its purpose.

An intent's free words (`avoid`, `why`) are for people; nothing here reads them.
"""
from __future__ import annotations

import math

import numpy as np

from .. import snapshot as S
from ..geometry import Kernel, pad_clearances
from ..geometry.primitives import points_segment
from ..schemas import technology as T
from ..checks.cut import FIRST_WINDOW, walled_pads
from ..geometry.primitives import points_core
from .search import STEP, Goal, pad_goal, search, via_goal

PREROUTES_SCHEMA = "pcbweave-preroutes/1"
ACCESS_SCHEMA = "pcbweave-access/1"
OWNER = "preroute"            # this step's owner name in access.json (CONTRACTS section 7)
COPPER_KINDS = ("path", "pair", "link", "stub", "via_in_pad", "vias_beside")
# the copper kinds whose geometry follows from the pad alone (no search): they are derived before the others
RIGID_KINDS = ("stub", "via_in_pad")
AREA_KINDS = ("keepout_under", "copper_area", "pour")
# kinds whose copper is via sites at the pads they name: on a fixed part they are known before placement
SITE_KINDS = ("via_in_pad", "vias_beside")
ELSEWHERE = {"escape": "derived by the escape planner into access.json, owner 'escape'",
             "stitching": "laid after routing by the finish (pcbweave.finish), where the pours' fill holds a via"}
# how much a step off the partner's ideal spacing costs, as a factor on a pair's second net's move length: 1 + this
# at a pitch or more off (chosen, to be tuned: strong enough to keep the two nets side by side, weak enough that a
# detour around an obstacle is still taken)
PAIR_COUPLING = 1.0
# a path, pair or link that walls in another net's pad (checks/cut.py) is searched again up to this many times, with
# a price on passing within one via's room (PROTECT_CLEARANCES) of the pads it walled in (chosen: each round adds the
# pads the last one walled; 3 rounds settle every case of the first board)
PROTECT_ROUNDS = 3
SEARCHED_KINDS = ("path", "pair", "link")
# around a protected pad, the room kept for one via of its net beside it: this many clearances of its net class on top
# of the via's diameter (technology file) (chosen: a clearance on each side of the via, one to the pad and one to
# the path passing it)
PROTECT_CLEARANCES = 2.0
# extra cost factor on a move within that room of a protected pad (chosen, to be tuned: passing there costs five
# times its length, so a detour of a few mm is preferred, while a path that must pass still can)
PROTECT_WEIGHT = 4.0
# extra cost factor on a move on the first or last layer of a path that names a layer between them (access_weights).
# Chosen: a mm there costs two, enough that the run changes layer where it first can, little enough that it does not
# squeeze its vias against the pads. Measured on the first board: without it a power feed laid before
# placement crossed its zone's face for 6 mm before going down; the parts that serve the pins of the chip beside it
# had to stand round it, and four fifths of what the router then left open lay at that chip, over a campaign)
ACCESS_WEIGHT = 1.0
# KiCad zone priority of a power copper area (copper_area): above the board-wide pours (POUR_PRIORITY), so they keep
# clear of it (as the hand-drawn power copper of the first board was)
POWER_AREA_PRIORITY = 1
POUR_PRIORITY = 0
# how a power area meets its pads: fully (current flows through it); a pour meets them by thermal spokes (soldering)
POWER_AREA_PAD_CONNECTION = "solid"
POUR_PAD_CONNECTION = "thermal"
# a margin the intent leaves out: none (the area is exactly the courtyard or the pads' box)
DEFAULT_MARGIN = 0.0
# farthest a row of vias_beside may stand from the pads' copper, in via pitches (one via diameter plus the net's
# clearance, from the technology file) (chosen: beyond two pitches the vias no longer sit "beside" the pads)
VIAS_BESIDE_REACH_PITCHES = 2.0
# the four sides a row of vias_beside may take, tried in this order on ties: +x, -x, +y, -y (board frame)
SIDES = ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))
# the 8 directions a link's last leg may come from, as unit vectors (45-degree multiples)
APPROACH_DIRS = tuple((math.cos(k * math.pi / 4.0), math.sin(k * math.pi / 4.0)) for k in range(8))


class IntentError(Exception):
    """An intent that cannot be derived on this board: the message says why."""


# ------------------------------------------------------------------------------------------------- reading names

def pads_of(snapshot, name):
    """'REF.NUMBER' -> [(ref, index)]: every pad with that number (they carry one net)."""
    ref, _, number = name.partition(".")
    part = snapshot["parts"].get(ref)
    if part is None:
        raise IntentError("no part %s on the board" % ref)
    found = [(ref, i) for i in S.pads_numbered(part, number)]
    if not found:
        raise IntentError("part %s has no pad %s" % (ref, number))
    return found


def pad(snapshot, pid):
    return snapshot["parts"][pid[0]]["pads"][pid[1]]


def pads_on_net(snapshot, ref, net):
    part = snapshot["parts"].get(ref)
    if part is None:
        raise IntentError("no part %s on the board" % ref)
    found = [(ref, i) for i, q in enumerate(part["pads"]) if q["net"] == net]
    if not found:
        raise IntentError("part %s has no pad on net %s" % (ref, net))
    return found


def name_of(snapshot, pid):
    return "%s.%s" % (pid[0], pad(snapshot, pid)["number"])


def centre(snapshot, pid):
    q = pad(snapshot, pid)
    return (q["x"], q["y"])


def nearest(snapshot, pids, point):
    """The pad of pids whose centre is nearest point (ties: the first)."""
    return min(pids, key=lambda p: (math.dist(centre(snapshot, p), point), p))


def mean_point(snapshot, pids):
    pts = [centre(snapshot, p) for p in pids]
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def check_net(snapshot, pids, net):
    for p in pids:
        if pad(snapshot, p)["net"] != net:
            raise IntentError("pad %s carries net %s, not %s" % (name_of(snapshot, p), pad(snapshot, p)["net"], net))


# ------------------------------------------------------------------------------------------------- the context

class Context:
    """The board as one intent sees it: the snapshot plus everything already laid (`laid`: pre-routes so far,
    `sites`: access sites), and the kernels judging new copper against it."""

    def __init__(self, snapshot, board, tech, laid, sites, protect=()):
        self.snapshot, self.board, self.tech, self.laid, self.sites = snapshot, board, tech, laid, sites
        self.protect = list(protect)
        work = S.planned(snapshot, access={"sites": sites}, preroutes=laid, technology=tech)
        pc = pad_clearances(board)
        self.kernel = Kernel(work, tech, copper="locked", rule_set="plan", pad_clearance=pc)
        self.drc = Kernel(work, tech, copper="locked", rule_set="drc", pad_clearance=pc)

    def plus(self, tracks=(), vias=(), sites=()):
        """The same board with more copper laid."""
        laid = dict(self.laid, tracks=self.laid["tracks"] + list(tracks), vias=self.laid["vias"] + list(vias))
        return Context(self.snapshot, self.board, self.tech, laid, self.sites + list(sites), self.protect)

    def protecting(self, pids):
        """The same board, with a price on paths passing near these pads (to keep them a way out)."""
        return Context(self.snapshot, self.board, self.tech, self.laid, self.sites, pids)

    def cost(self, *more):
        """The cost factor function of a search: the protection of `protect` times any of `more` (None: no factor)."""
        fns = [f for f in more if f is not None] + ([protection(self.kernel, self.protect)] if self.protect else [])
        if not fns:
            return None

        def cost(layer, grid, X, Y):
            f = np.ones(X.shape)
            for fn in fns:
                f = f * fn(layer, grid, X, Y)
            return f
        return cost

    def width(self, net, given=None):
        return given if given is not None else self.kernel.rules.track_width(net)

    def via_type(self, net):
        return self.tech["classes"][self.kernel.rules.net_class(net)]["via_type"]

    def goals(self, pids):
        """Where a run may end at these pads: their copper, and any assigned via site that serves one of them (it
        reaches the pad from every layer it spans; a lane, a site with no via, reaches it on the pad's layer only,
        where the pad is the goal already)."""
        out = [pad_goal(self.kernel, *p) for p in pids]
        for s in self.sites:
            if s["status"] == "assigned" and not S.is_lane(s) and any(tuple(x) in pids for x in s["serves"]):
                at, _ = S.site_on_board(self.snapshot, s)
                out.append(via_goal(self.kernel, at, s["via_type"], ("site", s["id"])))
        return out


def _track(route_id, net, layer, width, points):
    return {"intent": route_id, "net": net, "layer": layer, "width": S.r6(width),
            "points": [[S.r6(p[0]), S.r6(p[1])] for p in points]}


def _via(route_id, net, at, via_type):
    return {"intent": route_id, "net": net, "at": [S.r6(at[0]), S.r6(at[1])], "via_type": via_type}


def _site(route_id, k, net, at, via_type, serves, stub=None):
    """An assigned access site of this step. stub: None, or (layer, width, points) of the locked track from the pad
    centre to the via (CONTRACTS section 7)."""
    return {"id": "%s.%d" % (route_id, k), "owner": OWNER, "status": "assigned", "frame": "board",
            "at": [S.r6(at[0]), S.r6(at[1])], "via_type": via_type, "net": net, "serves": [list(p) for p in serves],
            "stub": None if stub is None else {"layer": stub[0], "width": S.r6(stub[1]),
                                               "points": [[S.r6(p[0]), S.r6(p[1])] for p in stub[2]]},
            "intent": route_id}


# ------------------------------------------------------------------------------------------------- copper kinds

def _run(ctx, route_id, net, groups, layers, width, cost=None, weights=None):
    """A run of `net` through pad groups in order, on `layers` in order: (tracks, vias). weights: search's."""
    snap = ctx.snapshot
    for g in groups:
        check_net(snap, g, net)
    via_type = ctx.via_type(net)
    tracks, vias = [], []
    here = nearest(snap, groups[0], mean_point(snap, groups[1]))
    if layers[0] not in pad(snap, here)["layers"]:
        raise IntentError("pad %s is not on %s, the first layer" % (name_of(snap, here), layers[0]))
    start, li, name = centre(snap, here), 0, name_of(snap, here)
    for k, target in enumerate(groups[1:], start=1):
        last = k == len(groups) - 1
        route = search(ctx.kernel, net, layers, start, ctx.goals(target), width, via_type,
                       start_layer=li, final_layer=len(layers) - 1 if last else None, cost=ctx.cost(cost),
                       weights=weights)
        if route is None:
            raise IntentError("no legal path from %s to %s on %s%s" % (
                name, "/".join(name_of(snap, p) for p in target), " then ".join(layers[li:]),
                _unreachable_end(ctx, target, layers[-1] if last else None)))
        _judge(ctx, net, width, route.tracks, "the run from %s" % name)
        leg = ([_track(route_id, net, lay, width, pts) for lay, pts in route.tracks],
               [_via(route_id, net, v, via_type) for v in route.vias])
        tracks, vias = tracks + leg[0], vias + leg[1]
        start, li, name = _next_start(ctx, layers, route, target)
        ctx = ctx.plus(*leg)                    # the next leg's vias keep their holes apart from this one's
    return tracks, vias


def _next_start(ctx, layers, route, target):
    """Where a run goes on after reaching `target`: (point, layer index, name). Reached in a pad's copper: from the
    pad's centre on the layer reached. Reached at an access site's via that serves one of the pads: from that pad's
    centre on the pad's own layer when the run may still use it (the site's stub joins pad and via), else from the
    via's centre on the layer reached (the via spans every layer)."""
    snap = ctx.snapshot
    kind, what = route.goal.name
    li = route.end_layer
    if kind == "pad":
        return centre(snap, what), li, name_of(snap, what)
    site = next(s for s in ctx.sites if s["id"] == what)
    served = [tuple(p) for p in site["serves"] if tuple(p) in target]
    for p in served:
        own = [k for k in range(li, len(layers)) if layers[k] in pad(snap, p)["layers"]]
        if own:
            return centre(snap, p), own[0], name_of(snap, p)
    return route.goal.centre, li, "site %s" % what


def _unreachable_end(ctx, target, final):
    """Why a run cannot end at `target` on layer `final` whatever the search does: the pads are not on that layer
    and no assigned via site serves them."""
    if final is None or any(final in pad(ctx.snapshot, p)["layers"] for p in target) or \
            any(g.name[0] == "site" for g in ctx.goals(target)):
        return ""
    return ": %s is not on %s and no assigned via site serves it" % (
        "/".join(name_of(ctx.snapshot, p) for p in target), final)


def access_weights(layers):
    """The length factors of a path's layers (search's `weights`). A path that names a layer between its first and
    last travels on the layers between; the first and last only take it off its pads and back onto them (their
    ground is the parts'), so a move on those costs 1 + ACCESS_WEIGHT. None for a path of one or two layers: it has
    no layer to travel on but its pads' own."""
    if len(layers) < 3:
        return None
    return [1.0 + ACCESS_WEIGHT if k in (0, len(layers) - 1) else 1.0 for k in range(len(layers))]


def derive_path(ctx, r):
    groups = [pads_of(ctx.snapshot, n) for n in r["through"]]
    tracks, vias = _run(ctx, r["id"], r["net"], groups, r["layers"], ctx.width(r["net"], r.get("width")),
                        weights=access_weights(r["layers"]))
    return {"tracks": tracks, "vias": vias}


def coupling(partner_tracks, pitch):
    """A pair's cost factor field for its second net: 1 where a cell's centre lies at `pitch` from the first net's
    centre line on the same layer, rising to 1 + PAIR_COUPLING a pitch or more off it."""
    def cost(layer, grid, X, Y):
        d = np.full(X.shape, np.inf)
        for t in partner_tracks:
            if t["layer"] == layer:
                for a, b in zip(t["points"], t["points"][1:]):
                    np.minimum(d, points_segment(X, Y, a[0], a[1], b[0], b[1]), out=d)
        return 1.0 + PAIR_COUPLING * np.minimum(1.0, np.abs(d - pitch) / pitch)
    return cost


def derive_pair(ctx, r):
    """Each net of the pair as a run from its `from` pad, through its pads on the `via` parts, to its `to` pad. The
    first net is laid, then the second one with the first as an obstacle and a cost that keeps it at the pair's
    pitch (width + gap, centre to centre) beside it."""
    snap = ctx.snapshot
    cls = ctx.tech["classes"][ctx.kernel.rules.net_class(r["nets"][0])]
    width = r.get("width", cls["diff_pair_width"])
    gap = r.get("gap", cls["diff_pair_gap"])
    tracks, vias = [], []
    for k, net in enumerate(r["nets"]):
        groups = [pads_of(snap, r["from"][k])] + [pads_on_net(snap, ref, net) for ref in r.get("via", [])] + \
                 [pads_of(snap, r["to"][k])]
        t, v = _run(ctx, r["id"], net, groups, r["layers"], width, coupling(tracks, width + gap) if tracks else None)
        tracks, vias = tracks + t, vias + v
        ctx = ctx.plus(t, v)
    return {"tracks": tracks, "vias": vias}


def derive_link(ctx, r):
    """Out of the first part's pad of the net, on that pad's layer, into the second part's pad over a straight last
    leg `approach` long, from whichever of the 8 directions is legal and shortest overall."""
    snap, net = ctx.snapshot, r["net"]
    b = nearest(snap, pads_on_net(snap, r["to"], net), mean_point(snap, pads_on_net(snap, r["from"], net)))
    a = nearest(snap, pads_on_net(snap, r["from"], net), centre(snap, b))
    layer = one_face(snap, a, "link from")
    width = ctx.width(net, r.get("width"))
    bx, by = centre(snap, b)
    reach = STEP * math.sqrt(2.0) / 2.0         # the grid cell holding the approach point has its centre this close
    goals = []
    for ux, uy in APPROACH_DIRS:
        p = (bx + r["approach"] * ux, by + r["approach"] * uy)
        if ctx.kernel.track(p, (bx, by), width, layer, net).legal:
            goals.append(Goal(frozenset([layer]), "point", p, reach, (bx, by), ("approach", (ux, uy))))
    if not goals:
        raise IntentError("no legal straight approach of %s mm into %s" % (r["approach"], name_of(snap, b)))
    route = search(ctx.kernel, net, [layer], centre(snap, a), goals, width, ctx.via_type(net), cost=ctx.cost())
    if route is None:
        raise IntentError("no legal path from %s to %s on %s" % (name_of(snap, a), name_of(snap, b), layer))
    _judge(ctx, net, width, route.tracks, "the link out of %s" % name_of(snap, a))
    lay, pts = route.tracks[-1]
    if tuple(pts[-1]) != (S.r6(bx), S.r6(by)):
        raise IntentError("the approach leg into %s is not legal from where the path arrives" % name_of(snap, b))
    return {"tracks": [_track(r["id"], net, lay, width, p) for lay, p in route.tracks], "vias": []}


def body_centre(part):
    """The centre of a part's body in its library frame: the middle of its pads' extent (a footprint's origin is
    not always the body's centre: on headers and many connectors it is pin 1)."""
    xs = [q["at"][0] for q in part["pads"]]
    ys = [q["at"][1] for q in part["pads"]]
    return ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)


def one_face(snapshot, pid, what):
    """The single copper layer of a surface pad; a pad with a hole is on every layer and has no face to work on."""
    layers = pad(snapshot, pid)["layers"]
    if len(layers) != 1:
        raise IntentError("%s %s: the pad is on %d layers (it has a hole), not one face"
                          % (what, name_of(snapshot, pid), len(layers)))
    return layers[0]


def stub_local(part, i, length):
    """A stub out of the part's pad i, in the part's library frame: (start, end, unit). It points away from the
    body's centre along whichever of the part's own axes the pad lies furthest out on (so it leaves a row of pins
    sideways). None when the pad is at the body's centre: "away" has no direction there."""
    q = part["pads"][i]
    cx, cy = body_centre(part)
    ax, ay = q["at"][0] - cx, q["at"][1] - cy
    if ax == 0.0 and ay == 0.0:
        return None
    unit = (math.copysign(1.0, ax), 0.0) if abs(ax) >= abs(ay) else (0.0, math.copysign(1.0, ay))
    return tuple(q["at"]), (q["at"][0] + length * unit[0], q["at"][1] + length * unit[1]), unit


def derive_stub(ctx, r):
    """A straight stub out of the pad, `length` long, on the pad's layer, pointing away from the body's centre
    (stub_local)."""
    snap = ctx.snapshot
    (ref, i), *more = pads_of(snap, r["pad"])
    if more:
        raise IntentError("stub at %s: the number names %d pads" % (r["pad"], 1 + len(more)))
    layer = one_face(snap, (ref, i), "stub at")
    part, q = snap["parts"][ref], snap["parts"][ref]["pads"][i]
    local = stub_local(part, i, r["length"])
    if local is None:
        raise IntentError("stub at %s: the pad is at the body's centre, so 'away from the body' has no direction"
                          % r["pad"])
    o, u = S.to_board(part, (0.0, 0.0)), S.to_board(part, local[2])
    start = (q["x"], q["y"])
    end = (start[0] + r["length"] * (u[0] - o[0]), start[1] + r["length"] * (u[1] - o[1]))
    v = ctx.kernel.track(start, end, r["width"], layer, q["net"])
    if not v.legal:
        raise IntentError("the stub out of %s is not legal: %s" % (r["pad"], _why(v)))
    return {"tracks": [_track(r["id"], q["net"], layer, r["width"], [start, end])], "vias": []}


def in_pad_type(ctx, layer):
    """The cheapest technology via type allowed in a pad whose span reaches `layer`, or None."""
    hits = sorted((t["relative_cost"], vid) for vid, t in ctx.tech["via_types"].items()
                  if t["in_pad"] and layer in S.via_span(ctx.snapshot, t["layers"]))
    return hits[0][1] if hits else None


def derive_via_in_pad(ctx, r):
    """A via at the centre of each pad the name gives. Its type: one the technology allows in pads, else the net
    class's own (then the board house must plug it, which the intent's `why` should say: CONTRACTS section 5)."""
    snap = ctx.snapshot
    sites = []
    for k, pid in enumerate(pads_of(snap, r["pad"])):
        q = pad(snap, pid)
        layer = one_face(snap, pid, "a via in")
        vt = in_pad_type(ctx, layer) or ctx.via_type(q["net"])
        at = (q["x"], q["y"])
        v = ctx.drc.via(at, vt, q["net"])
        if not v.legal:
            raise IntentError("a via in %s is not legal: %s" % (r["pad"], _why(v)))
        sites.append(_site(r["id"], k, q["net"], at, vt, [pid]))
    return {"tracks": [], "vias": [], "sites": sites}


def derive_vias_beside(ctx, r):
    """`count` vias in a row beside the pads, outside their copper and paste, at a pitch of one via plus one
    clearance, joined by a track of `width` along the row, with a leg from each via to its nearest pad. The row takes
    the side of the pads' bounding box where it can stand closest to them (sides tried in SIDES order on ties).
    Each via is an access site whose stub is its leg (pad centre to via); the row track joining them serves no pad of
    its own and goes in preroutes.json (CONTRACTS section 5)."""
    snap = ctx.snapshot
    pids = [p for n in r["pads"] for p in pads_of(snap, n)]
    net = pad(snap, pids[0])["net"]
    check_net(snap, pids, net)
    faces = {one_face(snap, p, "vias beside") for p in pids}
    if len(faces) != 1:
        raise IntentError("vias beside %s: the pads are on %s, not one face" % (", ".join(r["pads"]),
                                                                              " and ".join(sorted(faces))))
    layer, = faces
    vt = ctx.via_type(net)
    t = ctx.tech["via_types"][vt]
    span = S.via_span(snap, t["layers"])
    for need in list(r["to_layers"]) + [layer]:
        if need not in span:
            raise IntentError("the %s via of net %s does not reach %s" % (vt, net, need))
    width = ctx.width(net, r.get("width"))
    pitch = t["diameter"] + ctx.kernel.rules.clearance(net)
    reach = VIAS_BESIDE_REACH_PITCHES * pitch
    items = [ctx.kernel.board.pad_items[p] for p in pids]
    box = (min(i.bbox[0] for i in items), min(i.bbox[1] for i in items),
           max(i.bbox[2] for i in items), max(i.bbox[3] for i in items))
    mid = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
    radius = t["diameter"] / 2.0
    steps = int(round(reach / STEP))
    best = None
    for side_no, (sx, sy) in enumerate(SIDES):
        edge = box[2] if sx > 0 else box[0] if sx < 0 else box[3] if sy > 0 else box[1]
        for n in range(steps + 1):
            out = radius + n * STEP
            row = []
            for k in range(r["count"]):
                along = (k - (r["count"] - 1) / 2.0) * pitch
                row.append((S.r6(edge + sx * out), S.r6(mid[1] + along)) if sx else
                           (S.r6(mid[0] + along), S.r6(edge + sy * out)))
            if not all(ctx.kernel.via(p, vt, net).legal for p in row):
                continue
            joins = [row] if len(row) > 1 else []
            legs = []
            for p in row:
                q = min(pids, key=lambda x: (math.dist(centre(snap, x), p), x))
                legs.append((q, [centre(snap, q), p]))
            if all(ctx.kernel.track(a, b, width, layer, net).legal
                   for pts in joins + [leg for _, leg in legs] for a, b in zip(pts, pts[1:])):
                if best is None or out < best[0]:
                    best = (out, side_no, row, joins, legs)
                break
    if best is None:
        raise IntentError("no row of %d legal vias within %.2f mm of %s" % (r["count"], reach, ", ".join(r["pads"])))
    _, _, row, joins, legs = best
    return {"tracks": [_track(r["id"], net, layer, width, pts) for pts in joins], "vias": [],
            "sites": [_site(r["id"], k, net, p, vt, [q], (layer, width, leg))
                      for k, (p, (q, leg)) in enumerate(zip(row, legs))]}


# ------------------------------------------------------------------------------------------------- area kinds

def grow(polygon, margin):
    """A polygon grown outward by `margin`: its convex hull with every edge pushed out by margin (corners mitred).
    For margin 0 the polygon itself."""
    if margin <= 0.0:
        return [list(p) for p in polygon]
    hull = _hull(polygon)
    out = []
    n = len(hull)
    for k in range(n):
        a, b, c = hull[k - 1], hull[k], hull[(k + 1) % n]
        n1, n2 = _normal(a, b), _normal(b, c)
        bis = (n1[0] + n2[0], n1[1] + n2[1])
        scale = margin / (1.0 + n1[0] * n2[0] + n1[1] * n2[1])   # mitre: margin / cos(half the turn), squared form
        out.append([S.r6(b[0] + bis[0] * scale), S.r6(b[1] + bis[1] * scale)])
    return out


def _hull(points):
    """Convex hull, counter-clockwise in a y-up frame (Andrew's monotone chain)."""
    pts = sorted(set((float(p[0]), float(p[1])) for p in points))

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0.0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0.0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _normal(a, b):
    """Unit normal of edge a->b pointing out of a hull that _hull returns."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    return (dy / L, -dx / L)


def derive_keepout_under(ctx, r):
    snap = ctx.snapshot
    margin = r.get("margin", DEFAULT_MARGIN)
    out = []
    for ref in r["parts"]:
        if ref not in snap["parts"]:
            raise IntentError("no part %s on the board" % ref)
        poly = S.canonical(grow(S.courtyard(snap["parts"][ref]), margin))
        out.append({"intent": r["id"], "name": "%s %s" % (r["id"], ref), "layers": list(r["layers"]),
                    "polygon": poly, "forbids": list(r["forbids"])})
    return {"keepouts": out}


def derive_copper_area(ctx, r):
    """The box of the covered pads and of the via sites already laid for the covered parts' pads of this net (the
    vias that join the area's layers must stand in its copper; a lane joins none), grown by `margin`. It is laid after routing, over the tracks the router gave
    the net: given to the router as a conduction area it kept the net from routing (the first board:
    the area's net open in every run of three campaigns with the area, in one run of eight without)."""
    snap = ctx.snapshot
    pids = [p for n in r["covers"] for p in pads_of(snap, n)]
    check_net(snap, pids, r["net"])
    m = r.get("margin", DEFAULT_MARGIN)
    boxes = [ctx.kernel.board.pad_items[p].bbox for p in pids]
    parts = {ref for ref, _ in pids}
    for s in ctx.sites:
        if s["net"] == r["net"] and s["frame"] == "board" and not S.is_lane(s) and \
                any(ref in parts for ref, _ in s["serves"]):
            reach = ctx.kernel.board.via_geometry(s["via_type"])[0]
            boxes.append((s["at"][0] - reach, s["at"][1] - reach, s["at"][0] + reach, s["at"][1] + reach))
            half = s["stub"]["width"] / 2 if s["stub"] else 0.0
            boxes += [(x - half, y - half, x + half, y + half) for x, y in (s["stub"] or {}).get("points", [])]
    x0, y0 = min(b[0] for b in boxes) - m, min(b[1] for b in boxes) - m
    x1, y1 = max(b[2] for b in boxes) + m, max(b[3] for b in boxes) + m
    poly = S.canonical([[S.r6(x0), S.r6(y0)], [S.r6(x1), S.r6(y0)], [S.r6(x1), S.r6(y1)], [S.r6(x0), S.r6(y1)]])
    return {"zones": [{"intent": r["id"], "name": r["id"], "net": r["net"], "layers": [layer], "polygon": poly,
                       "priority": POWER_AREA_PRIORITY, "pad_connection": POWER_AREA_PAD_CONNECTION, "stage": "finish",
                       "clearance": ctx.tech["rules"]["plane_clearance"]}
                      for layer in r["layers"]]}


def derive_pour(ctx, r):
    return {"zones": [{"intent": r["id"], "name": r["id"], "net": r["net"], "layers": [layer],
                       "polygon": [list(p) for p in ctx.snapshot["outline"]], "priority": POUR_PRIORITY,
                       "pad_connection": POUR_PAD_CONNECTION, "stage": r["stage"]} for layer in r["layers"]]}


DERIVE = {"path": derive_path, "pair": derive_pair, "link": derive_link, "stub": derive_stub,
          "via_in_pad": derive_via_in_pad, "vias_beside": derive_vias_beside, "keepout_under": derive_keepout_under,
          "copper_area": derive_copper_area, "pour": derive_pour}


def _judge(ctx, net, width, tracks, what):
    """Every segment of a found path, judged exactly by the kernel. The search keeps every move legal; this also
    covers the first move out of the start pad's centre and the last leg into the goal's (search.py)."""
    for layer, pts in tracks:
        for a, b in zip(pts, pts[1:]):
            v = ctx.kernel.track(a, b, width, layer, net)
            if not v.legal:
                raise IntentError("%s is not legal at %s-%s on %s: %s" % (what, a, b, layer, _why(v)))


def _why(verdict):
    return "; ".join("%s against %s by %.3f mm" % (v.rule, v.obstacle, -v.margin) for v in verdict.violations[:3])


# ------------------------------------------------------------------------------------------------- keeping exits

def _new_walls(ctx, got):
    """Pads of other nets near the copper in `got` (within the cut check's first window) that it walls in
    (checks/cut.py), which were not walled in before it. This only steers the search away from pads it shuts in; the
    verdict on the finished pre-routes is the whole cut check (the command line runs it)."""
    if not got.get("tracks") and not got.get("vias") and not got.get("sites"):
        return []
    after = ctx.plus(got.get("tracks", []), got.get("vias", []), got.get("sites", []))
    nets = {t["net"] for t in got.get("tracks", [])} | {v["net"] for v in got.get("vias", [])} | \
        {x["net"] for x in got.get("sites", [])}
    pts = [p for t in got.get("tracks", []) for p in t["points"]] + [v["at"] for v in got.get("vias", [])] + \
        [x["at"] for x in got.get("sites", [])]
    reach = FIRST_WINDOW + max([t["width"] for t in got.get("tracks", [])] + [0.0])
    box = (min(p[0] for p in pts) - reach, min(p[1] for p in pts) - reach,
           max(p[0] for p in pts) + reach, max(p[1] for p in pts) + reach)
    near = [pid for pid, it in ctx.kernel.board.pad_items.items() if it.net not in nets
            and it.bbox[0] <= box[2] and it.bbox[2] >= box[0] and it.bbox[1] <= box[3] and it.bbox[3] >= box[1]]
    before = {pid for pid, _ in walled_pads(ctx.kernel, near)[0]}
    return sorted(pid for pid, _ in walled_pads(after.kernel, near)[0] if pid not in before)


def protection(kernel, pids):
    """A cost factor field keeping a path away from these pads: 1 + PROTECT_WEIGHT within the room of one via of the
    pad's net (its class's via diameter plus PROTECT_CLEARANCES clearances) of their copper, on the pad's own layer."""
    R, tech = kernel.rules, kernel.board.tech
    items = []
    for p in pids:
        it = kernel.board.pad_items[p]
        vt = tech["classes"][R.net_class(it.net)]["via_type"]
        items.append((it, tech["via_types"][vt]["diameter"] + PROTECT_CLEARANCES * R.clearance(it.net)))

    def cost(layer, grid, X, Y):
        f = np.ones(X.shape)
        for it, room in items:
            if layer in it.layers:
                f[points_core(X, Y, it.core_kind, it.core) - it.radius <= room] *= 1.0 + PROTECT_WEIGHT
        return f
    return cost


def _derive_keeping_exits(ctx, r):
    """Derive one intent; if its copper walls in a pad of another net, derive it again with those pads protected
    (a price on passing near them), up to PROTECT_ROUNDS times. Copper that still walls a pad in is not laid: the
    intent fails (IntentError) and the message names the pads."""
    got = DERIVE[r["kind"]](ctx, r)
    walls = _new_walls(ctx, got)
    protected = []
    for _ in range(PROTECT_ROUNDS if r["kind"] in SEARCHED_KINDS else 0):
        if not walls:
            break
        protected = sorted(set(protected) | set(walls))
        again = DERIVE[r["kind"]](ctx.protecting(protected), r)
        again_walls = _new_walls(ctx, again)
        if len(again_walls) < len(walls):
            got, walls = again, again_walls
    if walls:
        raise IntentError("its copper walls in %s (no way out left for their nets)"
                          % ", ".join(name_of(ctx.snapshot, p) for p in walls))
    return got


# ------------------------------------------------------------------------------------------------- the whole board

def derive(snapshot, board, access=None, technology=None, only=None):
    """All routing intents of `board` (a loaded board.toml) on the placed `snapshot`.

    access: the current access.json (other owners' sites are kept and are obstacles; this step's own are replaced).
    only: route ids to derive (default: all). Returns (preroutes, access, log): the two decision files and one
    entry per intent {"route", "kind", "status": "ok" | "failed" | "elsewhere", "note"}. A failed intent lays no
    copper, among them one whose copper would wall in a pad of another net."""
    tech = technology or T.resolve(snapshot["technology"])
    access = access or {"schema": ACCESS_SCHEMA, "technology": snapshot["technology"], "sites": []}
    kept = [s for s in access["sites"] if s["owner"] != OWNER]
    laid = {"schema": PREROUTES_SCHEMA, "source": "pcbweave.preroute from %s" % snapshot["source"]["board"],
            "tracks": [], "vias": [], "keepouts": [], "zones": []}
    own, log = [], []
    routes = [r for r in board.get("routes", []) if only is None or r["id"] in only]
    # keep-outs first (later copper must respect them), then copper (the rigid kinds, then the searched ones, each in
    # board.toml's order), then the zones
    copper = [r for r in routes if r["kind"] in COPPER_KINDS]
    order = [r for r in routes if r["kind"] == "keepout_under"] + \
        [r for r in copper if r["kind"] in RIGID_KINDS] + [r for r in copper if r["kind"] not in RIGID_KINDS] + \
        [r for r in routes if r["kind"] in AREA_KINDS and r["kind"] != "keepout_under"] + \
        [r for r in routes if r["kind"] in ELSEWHERE]
    for r in order:
        if r["kind"] in ELSEWHERE:
            log.append({"route": r["id"], "kind": r["kind"], "status": "elsewhere", "note": ELSEWHERE[r["kind"]]})
            continue
        ctx = Context(snapshot, board, tech, laid, kept + own)       # the board with everything laid so far
        try:
            got = _derive_keeping_exits(ctx, r)
        except IntentError as ex:
            log.append({"route": r["id"], "kind": r["kind"], "status": "failed", "note": str(ex)})
            continue
        for key in ("tracks", "vias", "keepouts", "zones"):
            laid[key] += got.get(key, [])
        own += got.get("sites", [])
        log.append({"route": r["id"], "kind": r["kind"], "status": "ok", "note": _summary(got)})
    out_access = dict(access, sites=kept + own)
    return laid, out_access, log


def _summary(got):
    parts = []
    for key in ("tracks", "vias", "sites", "keepouts", "zones"):
        if got.get(key):
            parts.append("%d %s" % (len(got[key]), key))
    length = sum(math.dist(a, b) for t in got.get("tracks", []) for a, b in zip(t["points"], t["points"][1:]))
    if length:
        parts.append("%.2f mm of track" % length)
    return ", ".join(parts)


def verify(snapshot, preroutes, access, board=None, technology=None):
    """Judge every pre-route track and via, and every site of this step, against everything else on the board
    (planning rules; KiCad's rules for a via standing in a pad, which is its purpose). Returns a list of
    (what, verdict) for the illegal ones: empty when every item is legal."""
    tech = technology or T.resolve(snapshot["technology"])
    work = S.planned(snapshot, access=access, preroutes=preroutes, technology=tech)
    origins = S.origins(work, access, preroutes, tech)
    pc = pad_clearances(board)
    plan = Kernel(work, tech, copper="locked", rule_set="plan", pad_clearance=pc)
    drc = Kernel(work, tech, copper="locked", rule_set="drc", pad_clearance=pc)
    in_pad = {s["id"] for s in access["sites"] if s.get("intent") and
              any(r["id"] == s["intent"] and r["kind"] == "via_in_pad" for r in (board or {}).get("routes", []))}
    bad = []
    for k, o in enumerate(origins["tracks"]):
        if o["from"] == "preroutes" or (o["from"] == "access" and _own(access, o["site"])):
            v = plan.existing_track(k)
            if not v.legal:
                bad.append((o, v))
    for k, o in enumerate(origins["vias"]):
        if o["from"] == "preroutes" or (o["from"] == "access" and _own(access, o["site"])):
            v = (drc if o.get("site") in in_pad else plan).existing_via(k)
            if not v.legal:
                bad.append((o, v))
    return bad


def _own(access, site_id):
    return any(s["id"] == site_id and s["owner"] == OWNER for s in access["sites"])

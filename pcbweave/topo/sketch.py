"""The sketch of one layer: every wire as the list of mesh sides it crosses, every side with its wires in order.

A wire has no coordinates. It starts by crossing a side of a copper obstacle of its net, crosses free sides, and ends
by crossing a side of another obstacle of its net. Two wires of a layer never cross: on every side the wires are
kept in order from one end to the other, and the orders agree in every triangle.

**Inside a triangle.** A wire enters by one side and leaves by another, so it passes round the corner the two sides
share. The wires round a corner are nested (the first is nearest the corner), which fixes the order on both sides:
on side A-B, counted from A, come first the wires round A, nearest first, then the wires round B, farthest first.
What is left in the middle is the triangle's central region. So the free space of a triangle is cut into *regions*:
band k round corner X (between its wires k-1 and k, band 0 touching the corner), and the centre. A wire being
added moves from region to region: through a side into the next triangle (the slot on the side says which region it
arrives in), or across a wire into the next band, which rips that wire up.

**Room.** A side u-v holds its wires when their widths and clearances, with the clearance each end wire owes the
obstacles at u and v, fit in its length. The wires round a corner must also fit between the corner and the side
opposite (the triangle's height there), which a side alone does not test. Both are tested for every side and corner
a wire uses; the search prices a lack of room instead of forbidding it, and `overfull` lists what is left.
A sketch that passes is a claim, not a proof: the copper drawn from it is what proves it (materialise).
"""
from __future__ import annotations

import heapq
import itertools
import math

# mm of wire a search pays to rip one wire up: RIP_COST times (1 + times that connection was ripped before) squared,
# so two wires that keep pushing each other out soon find a detour, or a place that is too full, cheaper (chosen:
# the first rip costs about one detour round a small part). A too-full place is priced below, and that price
# grows each round: the search weighs the two itself.
RIP_COST = 4.0
# Negotiated congestion (PathFinder, McMurchie and Ebeling 1995; schedule after VPR's): a wire that does not fit in a
# place pays PRESENT mm per track of missing room, PRESENT growing by GROWTH each round up to PRESENT_MAX, times one
# more than the place's history, which gains HISTORY each round the place ends overfull. Early rounds let wires share a place
# cheaply, so each finds its short way; later rounds make sharing dearer than any detour.
PRESENT = 3.0
GROWTH = 1.5
PRESENT_MAX = 1000.0
HISTORY = 1.0
CUT_REACH = 1.5                 # mm: how far from a piece that falls short the ends of the cut it lies on are looked
                                # for (chosen: the cuts found too full on the benchmark's densest board are under
                                # 1.3 mm long)
ROOM_EPS = 1e-6                 # mm: room short by less than this is not short (floating point)
MAX_ROUNDS = 30                 # rounds of rip-up and re-route before `route_all` gives up
MAX_RIPS = 5000                 # rips in one `route_all` (chosen: far above what a board of 100 nets needs)
COST_MAX = 10 * PRESENT_MAX     # mm: a way that costs more is no way. Two wires that can only cross keep ripping each
                                # other up, each rip dearer (RIP_COST's square law), until neither is worth it:
                                # about 50 rips each (chosen: ten places too full at the dearest price)
MAX_TRIES = 20                  # searches for one connection before it is given up (each rips something up)
DRAW_ROUNDS = 8                 # drawings `settle` tests before it gives up
BLOCK = 5.0                     # mm a net pays to cross a side where its drawing fell short, per time (chosen: more
                                # than the detour round a small part, so the wire looks elsewhere first)
BLOCK_REACH = 0.5               # mm from the place that fell short to the sides that are charged (chosen: the sides
                                # of the triangles round one pad)
VIA_COST = 5.0                  # mm of wire a change of layer at a site costs a search (chosen: a via is taken
                                # when it saves more than the detour round a small part on each of its layers)
CENTRE = 3                      # the region index of a triangle's centre (corners are 0, 1, 2)
SOFT = "soft"                   # in `search`'s ripped: ((SOFT, connection)) in place of a wire id


_stamps = itertools.count(1)     # `Sketch.stamp`: no two states of any sketches share one


def via_name(at):
    """What the prices call the outline of a via planted at `at` (`Sketch.named`)."""
    return ("via", float(at[0]), float(at[1]))


VIA = "a via"                   # in a place's name: any via, wherever it stands (`beside`)


def beside(names):
    """The points of a place as its price knows them, in their order. A via's outline against copper that does
    not move is called a via, not that via: the room that is short there is the room beside the copper, and a via
    moved one site along (or another connection's) is short of the same room. Between vias only, each keeps its
    site's name."""
    vias = [isinstance(x, tuple) and x[:1] == ("via",) for x in names]
    return list(names) if all(vias) else [VIA if v else x for x, v in zip(names, vias)]


def key(u, v):
    return (u, v) if u < v else (v, u)


class Wire:
    __slots__ = ("id", "net", "conn", "width", "clearance", "path")

    def __init__(self, wid, net, conn, width, clearance, path):
        self.id, self.net, self.conn, self.width, self.clearance = wid, net, conn, width, clearance
        self.path = list(path)          # side keys, from the start obstacle to the end obstacle; a wire that goes
                                        # round the back of an obstacle crosses a side more than once


class SelfCrossing(ValueError):
    """A path that would cross its own wire."""


class Sketch:
    def __init__(self, layer):
        self.layer, self.mesh = layer, layer.mesh
        self.cross = {}                 # side key -> crossings in order from its smaller-index end; a crossing is
                                        # (wire id, index in the wire's path)
        self.wires = {}
        self._next = 0
        self.history = {}               # place -> price added by past rounds; a place: ("side", key) or ("corner", t, i)
        self.rip_history = {}           # connection -> times it was ripped
        self.stamp = next(_stamps)      # changes whenever a wire or a planted obstacle does (`add`, `remove`,
                                        # `restore`, `remesh.plant`, `remesh.uproot`): what was drawn for one
                                        # stamp is the drawing while the sketch still has it
        self.names = {}                 # mesh point of a planted via's outline -> via_name: what prices call it
        self.present = PRESENT          # this round's price of a track that does not fit
        self.blocked = {}               # (net, side) -> mm a wire of that net pays to cross the side: where a drawing
                                        # of it would not come out legal (see `settle`)
        self.outs = {}                  # side of copper -> {wire id: (net, half width)}: the wires that end on it
        self.cuts = {}                  # (u, v) -> which of the two are points of a planted via's outline: the
                                        # straight cuts no mesh side is that a drawing found too full (`cut`);
                                        # places as the sides are, while their points stand. A cut runs from mesh
                                        # point u to the *far end* v: another mesh point (then u < v), or the inside
                                        # of a wall, a forced side (a, b), at the point nearest u

    # ------------------------------------------------------------------------------------------ the order of wires

    def on(self, u, v):
        """Crossings on side u-v, in order from u."""
        ws = self.cross.get(key(u, v), ())
        return list(ws) if u < v else list(reversed(ws))

    def _corner(self, t, x):
        """The corner index (in t) that crossing x's wire passes round inside triangle t; None when the wire does
        not continue in t from there (it ends on that side, or is still being put in)."""
        w, i = self.wires[x[0]], x[1]
        sides = [key(t[0], t[1]), key(t[1], t[2]), key(t[2], t[0])]
        e = w.path[i]
        for j in (i - 1, i + 1):
            if 0 <= j < len(w.path) and w.path[j] != e and w.path[j] in sides:
                a, b = sides.index(e), sides.index(w.path[j])
                return {(0, 1): 1, (1, 2): 2, (0, 2): 0}[(min(a, b), max(a, b))]
        return None

    def bands(self, t, skip=None):
        """[crossings round corner 0, round corner 1, round corner 2] of triangle t, each nearest the corner first
        and named by its crossing of the side that follows the corner. skip: a crossing to leave out (the end of
        a wire being put in)."""
        out = []
        for c in range(3):
            band = []
            for x in self.on(t[c], t[(c + 1) % 3]):
                if x == skip:
                    continue
                if self._corner(t, x) != c:
                    break
                band.append(x)
            out.append(band)
        return out

    def check(self):
        """Raise unless the orders on the sides of every free triangle describe wires that do not cross."""
        for t in self.mesh.triangles():
            if not self.layer.is_free(t):
                continue
            bands = self.bands(t)
            for c in range(3):
                a, b, z = t[c], t[(c + 1) % 3], t[(c + 2) % 3]
                seq = self.on(a, b)
                corners = [self._corner(t, x) for x in seq]
                want = [c] * len(bands[c]) + [(c + 1) % 3] * len(bands[(c + 1) % 3])
                if corners != want:
                    raise AssertionError("triangle %s side %s-%s: wires round corners %s, expected %s" % (t, a, b, corners, want))
                # the same wires, in the same order, on the corner's other side (each named by its crossing there)
                other = self.on(a, z)[:len(bands[c])]
                mate = [self._mate(t, x) for x in bands[c]]
                if other != mate:
                    raise AssertionError("triangle %s corner %s: the two sides disagree on the order" % (t, a))
        for w in self.wires.values():
            for i, e in enumerate(w.path):
                if self.cross.get(e, ()).count((w.id, i)) != 1:
                    raise AssertionError("wire %s crossing %d is not once on side %s" % (w.id, i, e))

    def _mate(self, t, x):
        """The crossing where x's wire leaves (or entered) triangle t."""
        w, i = self.wires[x[0]], x[1]
        sides = (key(t[0], t[1]), key(t[1], t[2]), key(t[2], t[0]))
        for j in (i - 1, i + 1):
            if 0 <= j < len(w.path) and w.path[j] != w.path[i] and w.path[j] in sides:
                return (w.id, j)
        return None

    # ------------------------------------------------------------------------------------------ room

    def _need(self, wids, net_u, cl_u, net_v, cl_v):
        """Width the wires need side by side, between an obstacle of net_u at one end and net_v at the other
        (cl_*: the clearance function of that end, or None for no obstacle there)."""
        if not wids:
            return 0.0
        ws = []
        for w in (w if isinstance(w, Wire) else self.wires[w[0]] for w in wids):
            # neighbours of one net may lie on each other (one track there, a tee where they part): they take the
            # room of the wider one
            if ws and ws[-1].net == w.net:
                if w.width > ws[-1].width:
                    ws[-1] = w
            else:
                ws.append(w)
        need = sum(w.width for w in ws)
        need += sum(0.0 if a.net == b.net else max(a.clearance, b.clearance) for a, b in zip(ws, ws[1:]))
        if cl_u is not None:
            need += cl_u(ws[0])
        if cl_v is not None:
            need += cl_v(ws[-1])
        return need

    def side_short(self, e, wids=None):
        """Room missing on side e for its wires (or for the list given), in mm; 0 when they fit."""
        u, v = e
        ws = self.cross.get(e, ()) if wids is None else wids
        L = self.layer
        need = self._need(ws, None, lambda w: L.clearance_at(u, w.net, w.clearance),
                          None, lambda w: L.clearance_at(v, w.net, w.clearance))
        if ws:                      # an end wire of the net of the copper at that end may lie half on it
            first, last = self._wire(ws[0]), self._wire(ws[-1])
            need -= (first.width / 2.0 if L.is_own(u, first.net) else 0.0) + (last.width / 2.0 if L.is_own(v, last.net) else 0.0)
        return max(0.0, need - L.length(u, v), self.ends_short(e, wids))

    def row(self, e, wids=None):
        """Where the wires that end through side e of copper stand on it (or the list given), when some of them
        keep apart from the other wires of the copper's net (a name of their own that the copper answers to,
        `Obstacle.also`): the distance of each from e[0], a row in the middle of the side, a track and a clearance
        between two of different names. None for any other side: there a wire comes out where its line takes it."""
        if e not in self.mesh.constrained:
            return None
        ws = [w if isinstance(w, Wire) else self.wires[w[0]] for w in (self.cross.get(e, ()) if wids is None else wids)]
        L = self.layer
        behind = [L.obstacles[k] for u, v in (e, e[::-1]) for k in L.solid.get(self.mesh.side.get((u, v)), ()) if k >= 0]
        if not any(w.net in ob.also for w in ws for ob in behind):
            return None
        at = [0.0]
        for a, b in zip(ws, ws[1:]):
            at.append(at[-1] + (0.0 if a.net == b.net else self._pitch(a, b)))
        first = (L.length(*e) - at[-1]) / 2.0
        return [first + x for x in at]

    @staticmethod
    def _pitch(a, b):
        """Between the middle lines of two wires that keep apart."""
        return a.width / 2.0 + max(a.clearance, b.clearance) + b.width / 2.0

    def _answering(self, name):
        """The obstacles that answer to a connection's own name (`Obstacle.also`), kept while no obstacle is added."""
        obs = self.layer.obstacles
        if getattr(self, "_also", (None,))[0] != len(obs):
            index = {}
            for k, ob in enumerate(obs):
                for n in ob.also:
                    index.setdefault(n, []).append(k)
            self._also = (len(obs), index)
        return self._also[1].get(name, ())

    def ends_short(self, e, wids=None):
        """mm by which a wire of the row on copper side e (`row`) stands too near a wire it keeps apart from that
        ends through another side of the same copper: round a pad's corner, on the next short side of a round
        outline. 0 for a side with no row."""
        row = self.row(e, wids)
        if row is None:
            return 0.0
        L = self.layer
        along = lambda s, t: tuple(a + (b - a) * t / L.length(*s) for a, b in zip(L.xy[s[0]], L.xy[s[1]]))
        ws = [w if isinstance(w, Wire) else self.wires[w[0]] for w in (self.cross.get(e, ()) if wids is None else wids)]
        mine = [(w, along(e, t)) for w, t in zip(ws, row)]
        short = 0.0
        for k in sorted({k for w in ws for k in self._answering(w.net)}):
            for e2 in L.ends.get(k, ()):
                row2 = None if e2 == e else self.row(e2)
                for x, t in zip(self.cross.get(e2, ()), row2 or ()):
                    v, p = self.wires[x[0]], along(e2, t)
                    short = max([short] + [self._pitch(w, v) - math.dist(p, q) for w, q in mine if w.net != v.net])
        return short

    def _wire(self, x):
        return x if isinstance(x, Wire) else self.wires[x[0]]

    def corner_short(self, t, c, wids=None, exits=True, leaving=None):
        """Room missing for the wires round corner c of triangle t between the corner and the side opposite, when
        that side is an obstacle's (the cut from a point to a facing wall; a free side is no wall: the wires only
        have to pass the triangle's other two sides, which `side_short` tests). A wire that ends on the wall is
        not one of them: it turns round one of the wall's own ends; but its track stands in front of the wall and
        takes room of the cut. exits False: without those tracks, which is the cut's own room (what the copper
        that does not move leaves): a wire that comes out of the wall is a wire, and can be moved. leaving: a
        wire that would come out of the wall too (a search's, at the end of its way or at its start)."""
        a, b, z = t[c], t[(c + 1) % 3], t[(c + 2) % 3]
        if key(b, z) not in self.mesh.constrained:
            return 0.0
        out = list(self.outs.get(key(b, z), {}).values()) if exits else []
        if leaving is not None:
            out.append((leaving.net, leaving.width / 2.0))
        return self._wall_short(a, b, z, self.bands(t)[c] if wids is None else wids, out)

    def _wall_short(self, a, b, z, ws, out=()):
        """Room missing for the wires `ws` between mesh point a and the wall b-z (the free side of it to the left of
        b -> z). out: [(net, half width)] of the tracks that stand in front of the wall."""
        if not ws:
            return 0.0
        L = self.layer
        owners = L.solid.get(self.mesh.across(b, z), ())

        def far(w):
            need = 0.0
            for k in owners:
                ob = L.owner(k)
                if ob.kind != "copper":
                    need = max(need, ob.clearance)
                elif not ob.same(w.net):
                    need = max(need, w.clearance, ob.clearance)
            # a track of another net that comes out of the wall stands half its width in front of it
            return need + max((half for net, half in out if net != w.net), default=0.0)
        need = self._need(ws, None, lambda w: L.clearance_at(a, w.net, w.clearance), None, far)
        first, last = self._wire(ws[0]), self._wire(ws[-1])
        if L.is_own(a, first.net):
            need -= first.width / 2.0
        if any(k >= 0 and L.obstacles[k].same(last.net) for k in owners):
            need -= last.width / 2.0
        return max(0.0, need - L.gap(a, b, z, owners))

    # ------------------------------------------------------------------------------------------ straight cuts

    def strip(self, u, v):
        """The straight cut from mesh point u to the far end v (`cuts`) as the mesh has it: (the triangles the segment
        passes, the sides of those triangles it does not cross that lie to its left in order from u, those to its
        right), each side as (the end nearer u along the strip, the other). None when the segment meets copper or
        another mesh point on its way (then it is no cut: the cuts are the ones to what it meets), and where the
        mesh has the cut as a place of its own: a side u-v (`side_short`), a wall in a triangle with u
        (`corner_short`)."""
        M, L = self.mesh, self.layer
        (ux, uy), to = L.xy[u], self._far(u, v)
        if to is None:
            return None
        vx, vy = to

        def hand(i):                    # > 0: mesh point i is to the left of u -> v
            return (vx - ux) * (L.xy[i][1] - uy) - (vy - uy) * (L.xy[i][0] - ux)
        if v not in M.constrained and M.has_side(u, v):
            return None
        first = None
        for x in M.around(u):
            t = M.side.get((u, x))
            if t is None or not L.is_free(t):
                continue
            y = next(i for i in t if i != u and i != x)
            if hand(x) < 0.0 < hand(y):                 # (u, x, y) counter-clockwise: x to the right, y to the left
                first = (t, x, y)
                break
        if first is None:
            return None
        t, right, left = first
        rest = None if key(left, right) == v else self._walk(hand, left, right, v)
        if rest is None:
            return None
        return [t] + rest[0], [(u, left)] + rest[1], [(u, right)] + rest[2]

    def _far(self, u, v):
        """Where the cut from mesh point u meets its far end v; None for a wall whose nearest point is an end of it
        (that cut is the one to the point)."""
        xy = self.layer.xy
        if v not in self.mesh.constrained:
            return xy[v]
        (ux, uy), (ax, ay), (bx, by) = xy[u], xy[v[0]], xy[v[1]]
        dx, dy = bx - ax, by - ay
        s = ((ux - ax) * dx + (uy - ay) * dy) / (dx * dx + dy * dy)
        return (ax + s * dx, ay + s * dy) if 0.0 < s < 1.0 else None

    def _walk(self, hand, left, right, v):
        """A strip from its side right -> left on to the far end v (`strip`): (the triangles, the sides to the left,
        those to the right), or None. hand(i) > 0: mesh point i is to the left of the straight way."""
        M, L = self.mesh, self.layer
        tris, lefts, rights = [], [], []
        while True:
            if key(left, right) in M.constrained:
                return (tris, lefts, rights) if key(left, right) == v else None
            t = M.side.get((left, right))               # the triangle beyond side right -> left
            if t is None or not L.is_free(t):
                return None
            z = next(i for i in t if i != left and i != right)
            tris.append(t)
            if z == v:
                lefts.append((left, v))
                rights.append((right, v))
                return tris, lefts, rights
            h = hand(z)
            if h == 0.0:
                return None
            if h > 0.0:
                lefts.append((left, z))
                left = z
            else:
                rights.append((right, z))
                right = z

    def across(self, u, v):
        """The crossings of the wires that pass between the two ends of a cut, in order from u: every stretch of a
        wire inside the strip of the cut that comes in through a side on one hand of it and leaves through a side
        on the other (the strip holds no copper, so such a stretch crosses the segment once and any other need
        not), named by its crossing of the left side. None where `strip` is."""
        found = self.strip(u, v)
        if found is None:
            return None
        tris, lefts, rights = found
        inside = set(tris)
        chain = {key(a, b): 0 for a, b in lefts}
        chain.update({key(a, b): 1 for a, b in rights})
        out = []
        for a, b in lefts:
            for x in self.on(a, b):
                w, i = self.wires[x[0]], x[1]
                for step in (-1, 1):                    # the stretch that goes on into the strip from here
                    j = i
                    while 0 <= j + step < len(w.path) and w.path[j + step] != w.path[j] \
                            and self._inside(w.path[j], w.path[j + step], inside):
                        j += step
                        if w.path[j] in chain:
                            break
                    if j != i and chain.get(w.path[j]) == 1:
                        out.append(x)
        return out

    def _onward(self, x, step, inside, chain):
        """The hand of the strip's side that the wire of crossing x comes to, going on by `step` along its path
        inside the strip's triangles: 0 left, 1 right, None when it leaves the strip otherwise or ends."""
        w, j = self.wires[x[0]], x[1]
        while 0 <= j + step < len(w.path) and w.path[j + step] != w.path[j] \
                and self._inside(w.path[j], w.path[j + step], inside):
            j += step
            if w.path[j] in chain:
                return chain[w.path[j]]
        return None

    def beyond(self, t, at, v, bands=None):
        """The wires that pass between a point `at` inside free triangle t and mesh point v, no corner of t, as
        `across` has them between two mesh points: (first, rest). rest: the crossings of the wires that pass
        between them wherever in t the point stands. first: [(c, i, x, near)] for the wires of t that pass between
        them or not by where the point stands: crossing x, the i-th of the band round corner c of t (`bands`),
        passes between them if the point stands on the corner's side of that wire (near) or if it stands on the
        other (not near). Both in order from `at`, first before rest. None where the straight way from `at` to v
        meets copper or another mesh point."""
        L = self.layer
        (ux, uy), (vx, vy) = at, L.xy[v]

        def hand(i):                    # > 0: mesh point i is to the left of at -> v
            return (vx - ux) * (L.xy[i][1] - uy) - (vy - uy) * (L.xy[i][0] - ux)

        def off(a, b, p):               # > 0: p is to the left of a -> b
            return (L.xy[b][0] - L.xy[a][0]) * (p[1] - L.xy[a][1]) - (L.xy[b][1] - L.xy[a][1]) * (p[0] - L.xy[a][0])
        hs = [hand(i) for i in t]
        if 0.0 in hs:
            return None
        out = [(cl, cr) for cl in range(3) for cr in range(3) if hs[cl] > 0.0 > hs[cr]
               and off(t[cl], t[cr], at) * off(t[cl], t[cr], L.xy[v]) < 0.0]      # the side the way leaves t by
        if len(out) != 1:
            return None
        cl, cr = out[0]
        cw = 3 - cl - cr
        left, right = t[cl], t[cr]
        found = self._walk(hand, left, right, v)
        if found is None:
            return None
        tris, lefts, rights = found
        inside = set(tris)
        chain = {key(a, b): 0 for a, b in lefts}
        chain.update({key(a, b): 1 for a, b in rights})
        door = key(left, right)
        bands = self.bands(t) if bands is None else bands
        # a wire round the corner behind passes between them when the point stands on the corner's side of it
        first = [(cw, i, x, True) for i, x in enumerate(bands[cw])]
        for c, mine in ((cl, 0), (cr, 1)):
            # a wire round a corner of the door goes on through the door, into the strip: it came in on that
            # corner's hand if the point stands beyond it, on the other hand if the point stands on the corner's
            # side of it; it passes between them if it comes to a side of the strip of the other hand
            for i, x in enumerate(bands[c]):
                w = self.wires[x[0]]
                y = x if w.path[x[1]] == door else self._mate(t, x)
                z = self._mate(t, x) if y == x else x
                to = self._onward(y, y[1] - z[1], inside, chain)
                if to is not None:
                    first.append((c, i, x, to == mine))
        rest = []
        for a, b in lefts:
            for x in self.on(a, b):
                if any(self._onward(x, step, inside, chain) == 1 for step in (-1, 1)):
                    rest.append(x)
        return first, rest

    def _inside(self, e1, e2, tris):
        try:
            return self._triangle(e1, e2) in tris
        except KeyError:
            return False

    def cut(self, u, v):
        """The straight cut between u and v (`cuts`) is a place from now on: `overfull` tests it and a search pays for
        the room its way takes of it."""
        self.cuts[(u, v)] = (u in self.names, v in self.names)

    def live_cuts(self):
        """The cuts whose points still stand (a via's outline goes when the via is taken out; the cut with it)."""
        dead = [e for e, (a, b) in self.cuts.items() if (a and e[0] not in self.names) or (b and e[1] not in self.names)]
        for e in dead:
            del self.cuts[e]
        return list(self.cuts)

    def cut_short(self, u, v, wids=None):
        """Room missing between the two ends of a cut for the wires that pass between them (or for the list given),
        as `side_short` on a side of the mesh or `corner_short` before a wall (without the tracks that come out of the
        wall: a wall is long, and they may do so far from the cut); 0 where `strip` is None."""
        ws = self.across(u, v) if wids is None else wids
        if not ws:
            return 0.0
        L = self.layer
        if v in self.mesh.constrained:
            a, b = v if L.is_free(self.mesh.side[v]) else v[::-1]
            return self._wall_short(u, a, b, ws)
        need = self._need(ws, None, lambda w: L.clearance_at(u, w.net, w.clearance),
                          None, lambda w: L.clearance_at(v, w.net, w.clearance))
        first, last = self._wire(ws[0]), self._wire(ws[-1])
        need -= (first.width / 2.0 if L.is_own(u, first.net) else 0.0) + (last.width / 2.0 if L.is_own(v, last.net) else 0.0)
        return max(0.0, need - L.length(u, v))

    def joins(self):
        """{wire id: (first, last, trunk at its start, trunk at its end)} for every wire: the part of its path that
        is its own copper (path[first] to path[last]), and at each end where that is not the whole way, the wire
        it lies on from there, as (wire id, index in that wire's path) at that side; None at an end it reaches
        itself. Two wires of one net that cross the same sides next to each other, all the way to one side of
        copper they both end on, are one track there (`_need`): the later wire is a branch of the earlier, a tee
        where they part."""
        out = {}
        for wid in sorted(self.wires):
            w = self.wires[wid]
            n = len(w.path)
            ends = []
            for step in (1, -1):                # from its first side on, from its last side back
                at, best = (0 if step == 1 else n - 1), (0, None)
                for x in self.cross.get(w.path[at], ()):
                    v = self.wires[x[0]]
                    if x[0] >= wid or v.net != w.net or x[1] not in (0, len(v.path) - 1):
                        continue
                    way = 1 if x[1] == 0 else -1
                    m = 0
                    while m < n and 0 <= x[1] + way * m < len(v.path) and v.path[x[1] + way * m] == w.path[at + step * m] \
                            and self._beside(w.path[at + step * m], (wid, at + step * m), (x[0], x[1] + way * m)):
                        m += 1
                    if m > best[0]:
                        best = (m, (x[0], x[1] + way * (m - 1)))
                ends.append(best)
            (lead, a), (tail, b) = ends
            if lead < 2 or lead >= n:
                lead, a = 1, None
            if tail < 2 or lead - 1 >= n - tail:
                tail, b = 1, None
            out[wid] = (lead - 1, n - tail, a, b)
        return out

    def _beside(self, e, x, y):
        """Do crossings x and y of side e lie on each other: only wires of their net between them?"""
        xs = self.cross[e]
        i, j = sorted((xs.index(x), xs.index(y)))
        net = self.wires[x[0]].net
        return all(self.wires[z[0]].net == net for z in xs[i:j + 1])

    def at(self, place):
        """The ids of the wires that take room at a place of `overfull`: the wires that cross a side; round a
        corner, the wires of its band and the wires of other nets that come out of the wall it faces."""
        if place[0] == "side":
            return [x[0] for x in self.cross.get(place[1], ())]
        if place[0] == "cut":
            return [x[0] for x in self.across(*place[1]) or ()]
        t, c = place[1], place[2]
        band = [x[0] for x in self.bands(t)[c]]
        if not band:
            return []
        last = self.wires[band[-1]].net
        wall = self.outs.get(key(t[(c + 1) % 3], t[(c + 2) % 3]), {})
        return band + [wid for wid, (net, _) in wall.items() if net != last]

    def named(self, place):
        """A place as the prices know it. The points of a planted via's outline are new points each time it is
        planted; a price kept under them would be lost whenever its connection is taken out and put back, so
        every place at a via is known by the via's site instead (all the points of its outline as one)."""
        n = self.names
        if place[0] == "cut":                   # (a wall is never a planted via's: `Weave._cuts`)
            return ("cut", tuple(sorted(beside([n.get(x, x) for x in place[1]]), key=repr)))
        if place[0] == "side":
            u, v = place[1]
            if u not in n and v not in n:
                return place
            return ("side", tuple(sorted(beside([n.get(u, u), n.get(v, v)]), key=repr)))
        t, c = place[1], place[2]
        if t[0] not in n and t[1] not in n and t[2] not in n:
            return place
        m = beside([n.get(x, x) for x in t])
        return ("corner", m[c], tuple(sorted((m[c - 2], m[c - 1]), key=repr)))

    def block_key(self, net, e):
        """`blocked`'s key for a net at side e (a side at a via: as `named`)."""
        n = self.names
        return (net, e) if e[0] not in n and e[1] not in n else (net, self.named(("side", e))[1])

    def overfull(self):
        """{place: mm short} for every side, corner and cut whose wires do not fit."""
        out = {}
        for u, v in self.live_cuts():
            s = self.cut_short(u, v)
            if s > ROOM_EPS:
                out[("cut", (u, v))] = s
        for e, ws in self.cross.items():        # (a side of copper too: the wires that end through it)
            if ws:
                s = self.side_short(e)
                if s > ROOM_EPS:
                    out[("side", e)] = s
        seen = set()
        for w in self.wires.values():
            for a, b in zip(w.path, w.path[1:]):
                t = self._triangle(a, b)
                if t in seen:
                    continue
                seen.add(t)
                for c in range(3):
                    s = self.corner_short(t, c)
                    if s > ROOM_EPS:
                        out[("corner", t, c)] = s
        return out

    def _triangle(self, e1, e2, entered=None):
        """The free triangle that has both sides (two sides that share a corner belong to one triangle only)."""
        for u, v in (e1, (e1[1], e1[0])):
            t = self.mesh.side.get((u, v))
            if t is not None and self.layer.is_free(t) and all(x in t for x in e2):
                return t
        raise KeyError("no free triangle has sides %s and %s" % (e1, e2))

    # ------------------------------------------------------------------------------------------ wires in and out

    def add(self, net, conn, width, clearance, sides, slot):
        """Put a wire in: `sides` are the side keys it crosses in order, `slot` its place on the first one (counted
        from that side's smaller-index end among the crossings there now). Its place on every later side follows
        from the triangle it is in: the region it entered leads to one slot of the side it leaves by. Raises
        SelfCrossing (and leaves the sketch as it was) when the path would cross the wire itself."""
        self.stamp = next(_stamps)
        w = Wire(self._next, net, conn, width, clearance, [])
        self.wires[w.id] = w
        try:
            w.path.append(sides[0])
            self.cross.setdefault(sides[0], []).insert(slot, (w.id, 0))
            for i in range(1, len(sides)):
                e0, e1 = sides[i - 1], sides[i]
                t = self._triangle(e0, e1, entered=(w.id, i - 1))
                a = next(j for j in range(3) if key(t[j], t[(j + 1) % 3]) == e0)
                b = next(j for j in range(3) if key(t[j], t[(j + 1) % 3]) == e1)
                last = (w.id, i - 1)
                bands = self.bands(t, skip=last)
                q = [x for x in self.on(t[a], t[(a + 1) % 3]) if x != last and self._before(t, a, x, last)]
                region = self._region(t, a, len(q), bands)
                out = self._slot(t, b, region, bands)
                if out is None:
                    raise SelfCrossing("wire of %s would cross itself" % conn)
                total = len(self.cross.get(e1, ()))
                w.path.append(e1)
                self.cross.setdefault(e1, []).insert(out if t[b] < t[(b + 1) % 3] else total - out, (w.id, i))
        except Exception:
            self.remove(w.id)
            raise
        for e in (w.path[0], w.path[-1]):
            self.outs.setdefault(e, {})[w.id] = (net, width / 2.0)
        self._next += 1
        return w.id

    def widen(self, wid, width):
        """Give a wire another width, where it lies (the room it then lacks shows in `overfull` and in its drawing)."""
        w = self.wires[wid]
        w.width = width
        for e in (w.path[0], w.path[-1]):
            self.outs[e][wid] = (w.net, width / 2.0)
        self.stamp = next(_stamps)

    def _before(self, t, a, x, last):
        """Is crossing x before crossing `last` on side a of t, counted from corner a?"""
        seq = self.on(t[a], t[(a + 1) % 3])
        return seq.index(x) < seq.index(last)

    def keep(self):
        """The wires, their order and the prices as they are now, to `restore` later: a trial that is taken back
        leaves no trace, so the next trial does not pay for it."""
        return ({e: list(x) for e, x in self.cross.items()}, dict(self.wires),
                {e: dict(x) for e, x in self.outs.items()}, self._next,
                dict(self.history), dict(self.rip_history), dict(self.blocked), self.present)

    def restore(self, kept):
        cross, wires, outs, self._next, history, rips, blocked, self.present = kept
        self.stamp = next(_stamps)
        self.cross = {e: list(x) for e, x in cross.items()}
        self.wires = dict(wires)
        self.outs = {e: dict(x) for e, x in outs.items()}
        self.history, self.rip_history, self.blocked = dict(history), dict(rips), dict(blocked)

    def remove(self, wid):
        w = self.wires.pop(wid)
        self.stamp = next(_stamps)
        for e in set(w.path):
            if self.outs.get(e, {}).pop(wid, None) is not None and not self.outs[e]:
                del self.outs[e]
        for e in set(w.path):
            left = [x for x in self.cross.get(e, ()) if x[0] != wid]
            if left:
                self.cross[e] = left
            else:
                self.cross.pop(e, None)
        return w

    # ------------------------------------------------------------------------------------------ the search

    def _region(self, t, i, q, bands):
        """The region of triangle t that slot q of its side i (counted from corner i) opens on: (corner, band) or
        (CENTRE, 0)."""
        n0, n1 = len(bands[i]), len(bands[(i + 1) % 3])
        if q < n0:
            return (i, q)
        if q > n0:
            return ((i + 1) % 3, n0 + n1 - q)
        return (CENTRE, 0)

    def _slot(self, t, i, region, bands):
        """The slot (counted from corner i) of side i of t that the region touches, or None."""
        c, k = region
        if c == CENTRE:
            return len(bands[i])
        if c == i:
            return k
        if c == (i + 1) % 3:
            return len(bands[i]) + len(bands[c]) - k
        return None

    def _point(self, u, v, slot_from_u, n):
        """Where a new wire in that slot of side u-v (n wires there now) would cross it."""
        f = (slot_from_u + 1.0) / (n + 2.0)
        (ux, uy), (vx, vy) = self.layer.xy[u], self.layer.xy[v]
        return ux + f * (vx - ux), uy + f * (vy - uy)

    def find(self, net, width, clearance, sources, targets, rip=True, soft=None):
        """The cheapest way to join an obstacle of `sources` to one of `targets` (obstacle indices of one net):
        (steps for `add`, wires it rips up, cost), or None. rip False: no wire is crossed."""
        got = search([self], net, width, clearance, [(0, k) for k in sources], [(0, k) for k in targets], rip=rip,
                     soft=[soft] if soft else None)
        if got is None:
            return None
        segments, _, ripped, cost = got
        return segments[0][1], {wid for _, wid in ripped}, cost


def _both(ws, probe, slots):
    """The wires of a side with the probe put in at each of `slots` (places among the wires that are there)."""
    out = list(ws)
    for q in sorted(slots, reverse=True):
        out.insert(q, probe)
    return out


def search(sketches, net, width, clearance, sources, targets, *args, **kw):
    """`_search`, made again until its way pays for the room it takes from itself. A search prices a side by the
    wires that cross it; a way that crosses one side twice (through a gap and back, round another wire's end) is
    two tracks there, which no state of the search knows. Such sides are then watched: a way that comes to one
    is followed back to where it set out, and a second crossing pays for both. (The states do not tell ways by
    the watched sides they crossed: a state for every set of them is a search that does not end, 1000 s for one
    wire with 23 sides watched. So the way to a state is the cheapest before this price, and a way that would
    have been cheaper with it may be missed; the way returned has paid for every place it makes too full.)"""
    probe = Wire(-1, net, None, width, clearance, [])
    watch = set()
    while True:
        got = _search(sketches, net, width, clearance, sources, targets, *args, watch=frozenset(watch), **kw)
        if got is None:
            return None
        more = set()
        for li, steps in got[0]:
            sk, slots = sketches[li], {}
            for e, stored in steps:
                if stored is not None:                      # (not the sides of a wire it joined: one track there)
                    slots.setdefault(e, []).append(stored)
            for e, qs in slots.items():
                if len(qs) > 1 and (li, e) not in watch and e not in sk.mesh.constrained \
                        and sk.side_short(e, _both(sk.cross.get(e, ()), probe, qs)) > ROOM_EPS:
                    more.add((li, e))
        if not more:
            return got
        watch |= more


def _search(sketches, net, width, clearance, sources, targets, drills=None, via=None, rip=True, must_drill=False,
            dear=None, soft=None, watch=frozenset()):
    """The cheapest way to join copper of `sources` to copper of `targets` through the layers `sketches`.

    sources, targets: [(layer index, obstacle index)], obstacles of one net. drills: {site: ((x, y), [the free
    triangle of each layer that holds that point])}: places where a via may be drilled; via: (radius, clearance)
    of that via. A way may stop in a triangle at a site and go on from the same place in another layer: that
    costs VIA_COST, and on every layer the price of the room the via would lack between it and the triangle's
    corners, given the region it stands in (the wires between it and each corner: `remesh.split`). must_drill:
    only a way that changes layer is wanted. dear: {site: a price added to a via there} (a negotiation's memory
    of the sites that ended too full). soft: per layer, {obstacle index: the connection it belongs to} for
    the obstacles a way may pass through at the price of ripping that connection (a negotiation's own vias).

    Returns (segments, drilled, ripped, cost) or None. segments: [(layer index, steps for `Sketch.add`)], one
    piece of the way each; a piece that stops at a site or sets out from one is a guide only (the via is not
    there yet: `remesh.plant` puts it in, and the wire is then found between real copper). drilled: [(site,
    [the region of each layer's triangle the via stands in])], in order; ripped: {(layer index, wire id)} the
    way crosses, and {(layer index, (SOFT, connection))} for the soft obstacles it passes through (such a way
    is no wire: what it rips is taken out and the search made again). rip False: nothing is crossed.

    A way may also end beside a wire of the net that ends on target copper (`joined`): its last piece then goes
    on over that wire's sides to that end, as steps (side, None), at no length.

    A state is a region of a triangle of one layer with the side it was entered by ("in"; no side for a wire
    that sets out from a site), a side of target copper ("end"), or a site reached in one layer ("drill"). An
    "in" state also says whether its way has changed layer yet: False, True, or (site,) while it is still in
    the triangle it came up in (two sites in one triangle are two places; once the way has crossed a side the
    site is not kept: a way that drills one site twice is never the cheapest, and a state per site is a search
    per site). watch: {(layer index, side)}, the sides whose earlier crossings by the same way are counted
    (`search`)."""
    drills, dear = drills or {}, dear or {}
    soft = soft or [{} for _ in sketches]

    def soft_owner(li, t):
        """The connection a solid triangle belongs to if a way may pass through it."""
        for k in sketches[li].layer.solid.get(t, ()):
            if k in soft[li]:
                return soft[li][k]
        return None
    probe = Wire(-1, net, None, width, clearance, [])
    pitch = width + clearance
    goal = [set() for _ in sketches]
    for li, k in targets:
        goal[li] |= set(sketches[li].layer.ends.get(k, ()))
    sites_in = [{} for _ in sketches]
    for site, (_, where) in drills.items():
        for li, t in enumerate(where):
            sites_in[li].setdefault(t, []).append(site)
    caches = [{} for _ in sketches]

    def bands_of(li, t):
        if t not in caches[li]:
            caches[li][t] = sketches[li].bands(t)
        return caches[li][t]

    def exit_price(li, e, stored):
        """What the way pays to come out of copper through its side e, at place `stored` among the wires that end
        through it: its track stands in front of that side, in the room of the wires that pass between it and
        the corner facing it; and on the side itself beside the wires there that keep apart from it."""
        sk = sketches[li]
        t = sk.layer.outside(e)
        c = next(j for j in range(3) if t[j] not in e)
        return price(sk, ("corner", t, c), sk.corner_short(t, c, bands_of(li, t)[c], leaving=probe)) \
            + price(sk, ("side", e), sk.side_short(e, _both(sk.cross.get(e, ()), probe, [stored])))

    def price(sk, place, short):
        if short <= ROOM_EPS:
            return 0.0
        # (history multiplies: once the price of room has reached PRESENT_MAX a place that stays too full must
        # still grow dearer than any other way there is, a rip of a wire often ripped among them)
        return sk.present * math.ceil(short / pitch - ROOM_EPS) * (1.0 + sk.history.get(sk.named(place), 0.0))

    def fixed(sk, points):
        """Is a place between these mesh points one between copper that does not move? Where a way has no room even
        alone there, no price buys any. A planted via moves: the place is too full, and its connection a taker."""
        return not any(p in sk.names for p in points)

    def regions(li, t):
        bands = bands_of(li, t)
        return [(c, k) for c in range(3) for k in range(len(bands[c]))] + [(CENTRE, 0)]

    squeezes = {}

    around = {}

    def beyond_of(li, site):
        """The copper near a site on layer li that is no corner of the site's triangle: {mesh point: the wires
        between it and the site (`Sketch.beyond`)}, the points within CUT_REACH of the site."""
        if (li, site) not in around:
            sk, (at, where) = sketches[li], drills[site]
            L, M, t = sk.layer, sk.mesh, where[li]
            seen, front, found = set(t), [x for c in t for x in M.around(c)], {}
            while front:
                x = front.pop()
                if x in seen or M.is_helper(x) or math.hypot(at[0] - L.xy[x][0], at[1] - L.xy[x][1]) > CUT_REACH:
                    continue
                seen.add(x)
                front += M.around(x)
                if L.owners[x]:
                    between = sk.beyond(t, at, x, bands_of(li, t))
                    if between is not None and (between[0] or between[1]):
                        found[x] = between
            around[(li, site)] = found
        return around[(li, site)]

    def squeeze(li, site, region):
        """The price of the room a via at the site would lack on layer li, standing in that region: between it and
        each copper near it, for the wires that pass between them. A copper of many points (a via's outline) is
        one place, priced where it lacks the most."""
        if (li, site, region) not in squeezes:
            sk, (at, where) = sketches[li], drills[site]
            L, t = sk.layer, where[li]
            bands = bands_of(li, t)
            shorts = {}

            def lacks(x, near):                 # near: the wires between x and the site, nearest x first
                if not near:
                    return
                need = sk._need(near, None, lambda w: L.clearance_at(x, w.net, w.clearance),
                                None, lambda w: 0.0 if w.net == net else via[0] + max(w.clearance, via[1]))
                if L.is_own(x, sk._wire(near[0]).net):
                    need -= sk._wire(near[0]).width / 2.0
                # (the place the via and x will have between them once it is planted)
                place = ("side", tuple(sorted(beside([via_name(at), sk.names.get(x, x)]), key=repr)))
                shorts[place] = max(shorts.get(place, 0.0),
                                    need - math.hypot(at[0] - L.xy[x][0], at[1] - L.xy[x][1]))
            for c in range(3):
                lacks(t[c], bands[c] if region[0] != c else bands[c][:region[1]])
            for x, (first, rest) in beyond_of(li, site).items():
                lacks(x, [y for y in reversed(rest)]
                      + [y for c, i, y, near in reversed(first) if (region[0] == c and i >= region[1]) == near])
            squeezes[(li, site, region)] = sum(price(sk, place, short) for place, short in shorts.items())
        return squeezes[(li, site, region)]

    cuts_in = []                    # per layer: {triangle of a cut's strip: [(the cut, its sides' hands, its wires)]}
    for sk in sketches:
        found = {}
        for u, v in sk.live_cuts():
            strip = sk.strip(u, v)
            if strip is None:
                continue
            hands = {key(a, b): 0 for a, b in strip[1]}
            hands.update({key(a, b): 1 for a, b in strip[2]})
            for t in strip[0]:
                found.setdefault(t, []).append(((u, v), hands, sk.across(u, v)))
        cuts_in.append(found)

    def cut_price(li, state, gone, t, e):
        """What the way to `state`, and from there on over the sides `gone` into triangle t, pays to leave t by side
        e, for the cuts it then has passed: a way that came into a cut's strip through a side on one hand of the cut and leaves it through a side on the
        other passes between the cut's two coppers (`Sketch.across`). The way is followed back to where it came
        in, as `crossed` follows it. None: it does not fit there even alone."""
        sk, total = sketches[li], 0.0
        for (u, v), hands, ws in cuts_in[li].get(t, ()):
            if e not in hands:
                continue
            came = next((g for g in reversed(gone) if g in hands), None)
            s = state if came is None else None
            while s is not None and s[0] == "in" and s[1] == li and s[4] is not None:
                came = key(s[2][s[4]], s[2][(s[4] + 1) % 3])
                if came in hands:
                    break
                came, s = None, back[s][0]
            if came is None or hands[came] == hands[e]:
                continue
            short = min(sk.cut_short(u, v, ws[:k] + [probe] + ws[k:]) for k in range(len(ws) + 1))
            if short > ROOM_EPS and fixed(sk, (u, v)) and sk.cut_short(u, v, [probe]) > ROOM_EPS:
                return None
            total += price(sk, ("cut", (u, v)), short)
        return total

    stood = {}

    def stand(li, site):
        """(the cheapest region for a via at the site on a layer its wire does not use, that price)."""
        if (li, site) not in stood:
            stood[(li, site)] = min(((squeeze(li, site, r), r) for r in regions(li, drills[site][1][li])),
                                    key=lambda x: x[0])[::-1]
        return stood[(li, site)]

    # a lower bound on what is left: the straight distance to the box round the target obstacles' sides (a change
    # of layer moves nothing, so the bound holds through every layer)
    # a wire of the net that ends on target copper is target copper too: a way that comes to lie beside it goes
    # on with it to that end (`joined`), and the bound reaches to it as to the copper
    trunks = [{wid: (w.path[0] in goal[li], w.path[-1] in goal[li]) for wid, w in sk.wires.items()
               if w.net == net and (w.path[0] in goal[li] or w.path[-1] in goal[li])}
              for li, sk in enumerate(sketches)]
    reach_of = [set(goal[li]) | {e for wid in trunks[li] for e in sketches[li].wires[wid].path}
                for li in range(len(sketches))]
    gx = [sketches[li].layer.xy[v][0] for li in range(len(sketches)) for e in reach_of[li] for v in e]
    gy = [sketches[li].layer.xy[v][1] for li in range(len(sketches)) for e in reach_of[li] for v in e]
    if not gx:
        return None
    box = (min(gx), min(gy), max(gx), max(gy))

    def ahead(pt):
        return math.hypot(max(box[0] - pt[0], 0.0, pt[0] - box[2]), max(box[1] - pt[1], 0.0, pt[1] - box[3]))

    heap, best, back, n = [], {}, {}, 0

    def useless(state, cost):
        """Is a way to this state of no use once it costs this much: is one known that costs no more? Asked before
        the room on the way is priced: prices only add. (That a whole way is known for less is no reason to drop
        one: a state may be reached at more than one point, so the cheaper way to it can be the one farther from the
        end, and dropping that one lets in another that it stood in front of.)"""
        return cost >= best.get(state, math.inf)

    def joined(li, state, e, stored, t2):
        """The ways on from `state` over side e, crossed at `stored` into triangle t2, with a wire of the net that
        crosses e next to it and ends on target copper: [(the sides that wire crosses from there to that end, the
        price of the room the way lacks on them lying on it, and of the cuts it passes: it may have come into a
        cut's strip before it joined a wire that starts inside it)]. Wires of one net lie on each other (`Sketch._need`), so
        such a way is the way's own from there on, at no length."""
        sk, out = sketches[li], []
        ws = sk.cross.get(e, ())
        for at in (stored - 1, stored):
            if not 0 <= at < len(ws) or ws[at][0] not in trunks[li]:
                continue
            wid, idx = ws[at]
            path = sk.wires[wid].path
            first, last = trunks[li][wid]
            sides2 = {key(t2[j], t2[(j + 1) % 3]) for j in range(3)}
            if last and idx + 1 < len(path) and path[idx + 1] in sides2:
                tail, ids = path[idx + 1:], range(idx + 1, len(path))
            elif first and idx > 0 and path[idx - 1] in sides2:
                tail, ids = path[:idx][::-1], range(idx - 1, -1, -1)
            else:
                continue
            more, gone = 0.0, [e]
            for e2, i2 in zip(tail, ids):
                past = cut_price(li, state, gone, sk._triangle(gone[-1], e2), e2) if cuts_in[li] else 0.0
                if past is None:
                    break
                more += past
                gone.append(e2)
                if e2 != tail[-1]:
                    on = list(sk.cross.get(e2, ()))
                    on.insert(on.index((wid, i2)), probe)
                    more += price(sk, ("side", e2), sk.side_short(e2, on))
            else:
                out.append((tail, more))
        return out

    def crossed(state, li, e):
        """The slots at which the way to `state` (a state taken from the heap: its way is settled) has crossed
        side e of layer li."""
        slots = []
        while state is not None:
            prev, step, _, _ = back[state]
            if step is not None and step[0] == e and state[1] == li:
                slots.append(step[1])
            state = prev
        return slots

    def reach(state, cost, record):
        nonlocal n
        if not useless(state, cost):
            best[state] = cost
            back[state] = record
            n += 1
            heapq.heappush(heap, (cost + ahead(record[3]), n, state, cost))

    for li, k in sources:                                   # start on a source: every slot of every side
        sk = sketches[li]
        for e in sk.layer.ends.get(k, ()):
            t = sk.layer.outside(e)
            i = next(j for j in range(3) if key(t[j], t[(j + 1) % 3]) == e)
            total = len(sk.cross.get(e, ()))
            for q in range(total + 1):
                stored = q if t[i] < t[(i + 1) % 3] else total - q
                reach(("in", li, t, sk._region(t, i, q, bands_of(li, t)), i, False), exit_price(li, e, stored),
                      (None, (e, stored), None, sk._point(t[i], t[(i + 1) % 3], q, total)))
    end = None
    while heap:
        _, _, state, d = heapq.heappop(heap)
        if d > best.get(state, math.inf):
            continue
        if d > COST_MAX:
            break
        if state[0] == "end":
            end = state
            break
        if state[0] == "drill":                             # go on from the site in each other layer
            _, site, came = state
            at, where = drills[site]
            for li in range(len(sketches)):
                if li == came:
                    continue
                open_ = [region for region in regions(li, where[li])
                         if not useless(("in", li, where[li], region, None, (site,)), d)]
                if not open_:
                    continue
                rest = sum(stand(lk, site)[1] for lk in range(len(sketches)) if lk != came and lk != li)
                for region in open_:
                    reach(("in", li, where[li], region, None, (site,)), d + rest + squeeze(li, site, region),
                          (state, None, None, at))
            continue
        _, li, t, region, entry, drilled_yet = state
        sk = sketches[li]
        L, M = sk.layer, sk.mesh
        bands = bands_of(li, t)
        here = back[state][3]
        inside = not L.is_free(t)                           # (in a soft obstacle: no wire here, no room to pay for)
        for site in sites_in[li].get(t, ()):                # stop here and drill
            if drilled_yet != (site,):                      # (not straight back down the hole it came up by)
                at = drills[site][0]
                cost = d + math.hypot(at[0] - here[0], at[1] - here[1]) + VIA_COST + dear.get(site, 0.0)
                if not useless(("drill", site, li), cost):
                    reach(("drill", site, li), cost + squeeze(li, site, region), (state, None, None, at))
        for x in range(3):                                  # leave through side x
            if x == entry:
                continue
            q = 0 if inside else sk._slot(t, x, region, bands)      # (inside: such a way is no wire, any slot)
            if q is None:
                continue
            u, v = t[x], t[(x + 1) % 3]
            e = key(u, v)
            total = len(sk.cross.get(e, ()))
            stored = q if u < v else total - q
            pt = sk._point(u, v, q, total)
            cost = d + math.hypot(pt[0] - here[0], pt[1] - here[1]) + sk.blocked.get(sk.block_key(net, e), 0.0)
            t2, pushed = M.side.get((v, u)), None
            ends_here = e in M.constrained and e in goal[li] and not inside
            if ends_here:
                nxt = ("end", li, e, stored)
            elif t2 is None:
                continue
            else:
                i2 = next(j for j in range(3) if t2[j] == v and t2[(j + 1) % 3] == u)
                region2 = sk._region(t2, i2, total - q, bands_of(li, t2)) if L.is_free(t2) else (CENTRE, 0)
                nxt = ("in", li, t2, region2, i2, bool(drilled_yet))
            # (beside a wire of the net that goes on to target copper the way may end from here: `joined`)
            if useless(nxt, cost) and (ends_here or not trunks[li]):
                continue
            if entry is not None and not inside:
                # the corner this wire passes round here, and its place among the wires round it
                c = {(0, 1): 1, (1, 2): 2, (0, 2): 0}[(min(entry, x), max(entry, x))]
                kband = region[1] if region[0] == c else len(bands[c])
                short = 0.0 if key(t[(c + 1) % 3], t[(c + 2) % 3]) not in M.constrained else sk.corner_short(t, c, bands[c][:kband] + [probe] + bands[c][kband:])
                if short > ROOM_EPS and fixed(sk, t) and sk.corner_short(t, c, [probe], exits=False) > ROOM_EPS:
                    continue                                # (no room for it even alone, between the copper that
                                                            # does not move: no price buys that)
                cost += price(sk, ("corner", t, c), short)
            if not inside and t in cuts_in[li]:
                more = cut_price(li, state, (), t, e)
                if more is None:
                    continue
                cost += more
            if ends_here:
                if must_drill and not drilled_yet:
                    continue
                cost += exit_price(li, e, stored)
            else:
                if inside or not L.is_free(t2):
                    # into, through or out of a soft obstacle: its connection is ripped (paid on the way in)
                    owner = soft_owner(li, t2) if not L.is_free(t2) else None
                    if not L.is_free(t2) and (owner is None or not rip):
                        continue
                    if not inside:
                        cost += RIP_COST * (1 + sk.rip_history.get(owner, 0)) ** 2
                        pushed = (SOFT, owner)
                elif e in M.constrained:
                    continue
                else:
                    before = crossed(state, li, e) if (li, e) in watch else []
                    short = sk.side_short(e, _both(sk.cross.get(e, ()), probe, before + [stored]))
                    if short > ROOM_EPS and fixed(sk, e) and sk.side_short(e, [probe]) > ROOM_EPS:
                        continue                            # (as at a corner: not a place too full, no place)
                    cost += price(sk, ("side", e), short)
                if L.is_free(t2) and not inside and not (must_drill and not drilled_yet):
                    for tail, more in joined(li, state, e, stored, t2):
                        reach(("end", li, e, stored, tuple(tail)), cost + more, (state, (e, stored), pushed, pt))
            reach(nxt, cost, (state, (e, stored), pushed, pt))
        if rip and not inside:                              # cross a wire into the next region
            c, k = region
            moves = []
            if c == CENTRE:
                moves = [((x, len(bands[x]) - 1), bands[x][-1]) for x in range(3) if bands[x]]
            else:
                if k + 1 <= len(bands[c]):
                    moves.append(((c, k + 1) if k + 1 < len(bands[c]) else (CENTRE, 0), bands[c][k]))
                if k > 0:
                    moves.append(((c, k - 1), bands[c][k - 1]))
            for region2, x in moves:
                wid = x[0]
                conn = sk.wires[wid].conn
                reach(("in", li, t, region2, entry, drilled_yet), d + RIP_COST * (1 + sk.rip_history.get(conn, 0)) ** 2,
                      (state, None, wid, here))
    if end is None:
        return None
    chain, state = [], end
    while state is not None:
        prev, step, wid, _ = back[state]
        chain.append((state, step, wid))
        state = prev
    chain.reverse()
    segments, drilled, ripped, wire = [], [], set(), None
    for k, (state, step, wid) in enumerate(chain):
        if state[0] == "drill":
            _, site, came = state
            stands = [stand(li, site)[0] for li in range(len(sketches))]
            stands[came] = chain[k - 1][0][3]               # the region its wire came in by, and goes on in
            stands[chain[k + 1][0][1]] = chain[k + 1][0][3]
            drilled.append((site, stands))
            wire = None
            continue
        if wid is not None:
            ripped.add((state[1], wid))
        if wire is None:                                    # (a piece from site to site in one triangle has no step)
            wire = (state[1], [])
            segments.append(wire)
        if step is not None:
            wire[1].append(step)
    if len(end) > 4:                                        # the rest of the way: the wire it joined, to its end
        wire[1].extend((e, None) for e in end[4])
    return segments, drilled, ripped, best[end]


def route_all(sketch, connections, log=None):
    """Put every connection in the sketch, ripping up and re-routing until all fit or MAX_ROUNDS pass.

    connections: {name: (net, width, clearance, source obstacle indices, target obstacle indices)}.
    Returns (failed names, overfull places). The sketch holds one wire per routed connection (wire.conn is its
    name)."""
    by_conn = {w.conn: w.id for w in sketch.wires.values()}     # (a sketch that holds wires already is carried on)
    failed = set()
    rips = 0

    def rip_out(wids):
        nonlocal rips
        out = []
        for wid in wids:
            w = sketch.remove(wid)
            sketch.rip_history[w.conn] = sketch.rip_history.get(w.conn, 0) + 1
            del by_conn[w.conn]
            out.append(w.conn)
            rips += 1
        return out

    def place(name):
        """Put one connection in; returns the connections it ripped up."""
        net, width, clearance, src, dst = connections[name]
        out = []
        for _ in range(MAX_TRIES):
            got = sketch.find(net, width, clearance, src, dst, rip=True)
            if got is None:
                break
            steps, ripped, cost = got
            if ripped:
                out += rip_out(ripped)
                continue
            try:
                by_conn[name] = sketch.add(net, name, width, clearance, [e for e, _ in steps], steps[0][1])
            except SelfCrossing:
                break
            failed.discard(name)
            return out
        # MAX_TRIES ways each ripped another wire up: the wire goes in where it does not fit instead, and the next
        # rounds' prices move the wires there apart
        got = sketch.find(net, width, clearance, src, dst, rip=False)
        if got is not None:
            try:
                by_conn[name] = sketch.add(net, name, width, clearance, [e for e, _ in got[0]], got[0][0][1])
                failed.discard(name)
                return out
            except SelfCrossing:
                pass
        failed.add(name)
        return out

    queue = sorted(c for c in connections if c not in by_conn)
    for rnd in range(MAX_ROUNDS):
        sketch.present = min(PRESENT * GROWTH ** rnd, PRESENT_MAX)
        while queue and rips < MAX_RIPS:
            name = queue.pop(0)
            if name in by_conn:
                continue
            queue += place(name)
        over = sketch.overfull()
        if log:
            log("round %d: %d wires, %d failed, %d places overfull, %d rips" % (rnd, len(by_conn), len(failed), len(over), rips))
        # (no stop for rounds that gain nothing: on the benchmark ladder one negotiation in five that ends legal first
        # waits five rounds or more for a place whose price has to grow, the longest fifteen)
        if not (over or failed) or rips >= MAX_RIPS or rnd == MAX_ROUNDS - 1:
            return failed | {c for c in connections if c not in by_conn}, over      # (and what MAX_RIPS left waiting)
        queue += sorted(failed)
        again = set()
        for place_ in over:
            sketch.history[sketch.named(place_)] = sketch.history.get(sketch.named(place_), 0.0) + HISTORY
            again |= {sketch.wires[wid].conn for wid in sketch.at(place_)}
        # each wire of an overfull place is taken out and put back at once, against all the others in place
        for name in sorted(again):
            if name in by_conn:
                sketch.remove(by_conn.pop(name))
                queue += place(name)


def slip(sketch, name, connection, slack=0.0):
    """Put one connection in if its cheapest way changes no other wire's way: the search may cross wires at their
    price, as in the negotiation, and a way that crosses none is kept if every place still holds its wires and
    the drawing is legal copper. Returns whether it is in. The wires beside it give way in the drawing only, as
    rubber bands do; a way that would move one is left to `settle`."""
    from .check import shortfalls
    from .draw import draw
    net, width, clearance, src, dst = connection
    present, sketch.present = sketch.present, PRESENT_MAX       # room that is short is dearer than any detour
    got = sketch.find(net, width, clearance, src, dst)
    sketch.present = present
    if got is None or got[1]:
        return False
    try:
        wid = sketch.add(net, name, width, clearance, [e for e, _ in got[0]], got[0][0][1])
    except SelfCrossing:
        return False
    if sketch.overfull() or shortfalls(sketch, draw(sketch)[0], slack):
        sketch.remove(wid)
        return False
    return True


def settle(sketch, connections, slack=0.0, log=None):
    """`route_all`, then draw and test the drawing, until it is legal copper or DRAW_ROUNDS pass: a wire whose
    drawing falls short somewhere pays BLOCK mm more (each time) to cross the sides within BLOCK_REACH of that
    place, is taken out, and the negotiation goes on. The drawing is the test of what the sketch's room rules do
    not see: cuts between points that share no mesh side, the way a track lands on its pad.

    The sketch is left at the best drawing met (fewest connections failed or overfull places, then fewest wires
    short, then the least total shortfall), which is what is returned:
    (failed names, overfull places, lines, shortfalls)."""
    from .check import shortfalls
    from .draw import draw
    L = sketch.layer
    best = None
    for rnd in range(DRAW_ROUNDS):
        failed, over = route_all(sketch, connections, log)
        lines, _ = draw(sketch)
        bad = shortfalls(sketch, lines, slack)
        if log:
            log("drawing %d: %d pieces fall short, on %d wires" % (rnd, len(bad), len({b[0] for b in bad})))
        score = (len(failed) + len(over), len({b[0] for b in bad}), sum(b[2] for b in bad))
        if best is None or score < best[0]:
            best = (score, sketch.keep(), (failed, over, lines, bad))
        if not bad or failed or over:           # (charging sides moves a drawing; it makes no room in the sketch)
            break
        for wid, at, _ in bad:
            w = sketch.wires[wid]
            for e in set(w.path):
                (ax, ay), (bx, by) = L.xy[e[0]], L.xy[e[1]]
                dx, dy = bx - ax, by - ay
                d2 = dx * dx + dy * dy
                t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((at[0] - ax) * dx + (at[1] - ay) * dy) / d2))
                if math.hypot(at[0] - ax - t * dx, at[1] - ay - t * dy) <= BLOCK_REACH:
                    sketch.blocked[sketch.block_key(w.net, e)] = sketch.blocked.get(sketch.block_key(w.net, e), 0.0) + BLOCK
        for wid in {b[0] for b in bad}:
            w = sketch.remove(wid)
            sketch.rip_history[w.conn] = sketch.rip_history.get(w.conn, 0) + 1
    sketch.restore(best[1])
    return best[2]

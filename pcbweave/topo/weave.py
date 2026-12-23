"""All the connections of a board negotiated together, through all its layers.

    w = Weave(sketches, connections, drill)
    came_out = w.fill(slack)                    # w.wires, w.vias: {name: ...}; w.missing(): what is still wanted

`sketch.route_all` negotiates the wires of one layer. Here a connection is a way through the board: wires on one
or more layers and the vias between them, and all of it is one thing to the negotiation.

- A search (`sketch.search`) may cross a wire on any layer: the connection that owns it is taken out whole, its
  vias with it, and put back afterwards.
- It may change layer at a site: the via is planted in every layer's sketch (`remesh.plant`), the wire is laid
  to it between real copper, and the search goes on from the via in the other layers. A way through several
  vias is found one via at a time, each on the sketches as they then are.
- What ends a round too full, on any layer, costs more the next round (as in `route_all`), and every connection
  with a wire there is taken out and put back. A via is copper that takes room too: a place too full at a via's
  outline takes the via's connection out, and a via at that site costs more from then on: the price a wire
  pays that round for a track of room it lacks.
- The drawing is the last judge, as in `sketch.settle`: a connection whose drawing falls short on some layer
  pays to pass there again and is taken out, and the negotiation goes on.

So which layer a wire is on, and where its vias stand, are not decided before the negotiation: they are what it
finds.

A wire may join another wire of its net (a tee): it goes on beside that wire to the copper it ends on, the two
one track there (`sketch._search`, `Sketch.joins`). So a branch is a whole wire of its own, and stays one when the
wire it lay on is taken out.

Wires of one net that must not share copper (a star, a chain: `topo.route`) are wires of different names here,
each the same copper as its own two ends alone. They keep apart as wires of two nets do, on the side of a pad they
both end through as well, where each has its own point (`draw`).

Not here: a wire that ends on a via of its net, or lies on a wire of its net through that wire's via (a via shared
by two connections). Two wires that keep apart and end through two sides of one pad next to its corner are not kept
apart round that corner: the drawing test finds them short there, and one comes out.
"""
from __future__ import annotations

import hashlib
import math
import pickle

from . import remesh
from .check import point_segment, shortfalls
from .draw import Drawn, draw
from .sketch import (BLOCK, BLOCK_REACH, CUT_REACH, DRAW_ROUNDS, GROWTH, HISTORY, MAX_RIPS, MAX_ROUNDS, MAX_TRIES, PRESENT,
                     PRESENT_MAX, ROOM_EPS, SOFT, VIA_COST, SelfCrossing, key, search)

KEPT_DRAWINGS = 2               # drawings kept for one layer: before a trial and after it (`widen`; in the core every try)
MAX_VIAS = 4                    # vias in one connection (chosen: down and up again twice; a way that needs more
                                # is a way round)


class Drill:
    """Where one connection may drill, and the via it would drill.

    sites: [(x, y)]; radius, clearance: the via's (the search's prices, and how near another via may stand);
    make(xy) -> [the via as an obstacle of each layer]."""

    def __init__(self, sites, radius, clearance, make):
        self.sites, self.radius, self.clearance, self.make = list(sites), radius, clearance, make


class Order:
    """The order the negotiation takes connections in wherever it needs some order: by name (seed None), or by a
    shuffle of the names that a seed fixes. The order means nothing, so how much a result changes with the seed is
    how much of it is chance: versions are compared over several seeds, not on one."""

    def __init__(self, seed=None):
        self.seed = seed

    def __call__(self, name):
        if self.seed is None:
            return name
        return hashlib.sha256(("%s:%s" % (self.seed, name)).encode()).hexdigest()

    def number(self):
        """A number of 64 bits that the seed fixes, for what draws random ones (`core.Weave.improve`)."""
        return int.from_bytes(hashlib.sha256(str(self.seed).encode()).digest()[:8], "big")


class Weave:
    def __init__(self, sketches, connections, drill=None, log=None, rank=None):
        """connections: {name: (net, width, clearance, sources, targets)}, sources and targets [(layer index,
        obstacle index)]. net: the name of the copper the connection's wires are the same as (`Obstacle.same`):
        its net's, or a name of its own that only its ends answer to, where the net's wires keep apart. A wire already in a sketch belongs to the connection it is named for (`Wire.conn`,
        which must be one of `connections`) and is negotiated with the rest. drill: {name: Drill} for the
        connections that may change layer. rank: the order of connections where one is needed (`Order`)."""
        self.sketches, self.connections, self.drill, self.log = sketches, connections, drill or {}, log
        self.rank = rank or Order()
        self.wires = {}                         # name -> [(layer index, wire id)]
        self.planted = {}                       # name -> [((x, y), radius, [planted, one per layer])]
        self.at_via = [{} for _ in sketches]    # per layer: mesh point of a via's outline -> (name, (x, y))
        self.soft = [{} for _ in sketches]      # per layer: obstacle index of a via -> name (`search`'s soft)
        self.dear = {}                          # (x, y) -> price added to a via there
        self.rips = 0
        self._lines_drawn = [Drawn() for _ in sketches]     # what drawing each layer has worked out so far
        self._drawings = {}                     # `_drawn`'s: layer index -> {sketch stamp: its drawing}
        self.rounds = 0                         # rounds negotiated so far: the price of room only grows
        for li, sk in enumerate(sketches):
            for w in sk.wires.values():
                if w.conn not in connections:
                    raise ValueError("weave: wire %s of layer %d belongs to no connection" % (w.conn, li))
                self.wires.setdefault(w.conn, []).append((li, w.id))

    @property
    def vias(self):
        return {name: [at for at, _, _ in vs] for name, vs in self.planted.items()}

    def missing(self):
        """The connections the board still lacks."""
        return self.out()

    def out(self):
        return sorted((c for c in self.connections if c not in self.wires), key=self.rank)

    def take_out(self, name, pushed=False):
        """pushed: by another connection's search (counted against MAX_RIPS; a round's own turn is not)."""
        for li, wid in self.wires.pop(name, []):
            self.sketches[li].remove(wid)
        for _, _, planted in self.planted.pop(name, []):
            for li, (sk, p) in enumerate(zip(self.sketches, planted)):
                for q in p[2]:
                    del self.at_via[li][q]
                del self.soft[li][p[0]]
                remesh.uproot(sk, p)
        if pushed:
            for sk in self.sketches:
                sk.rip_history[name] = sk.rip_history.get(name, 0) + 1
            self.rips += 1

    def _sites(self, name, barred):
        """The connection's sites that stand in a free triangle of every layer, clear of the vias there are:
        (`search`'s drills, its prices)."""
        d = self.drill.get(name)
        if d is None or len(self.planted.get(name, ())) >= MAX_VIAS:
            return {}, {}
        there = [(at, r) for vs in self.planted.values() for at, r, _ in vs]
        out, price = {}, {}
        for j, p in enumerate(d.sites):
            if j in barred or any(math.dist(p, q) < d.radius + r + d.clearance for q, r in there):
                continue
            nm = remesh._nm(p)
            where = [sk.mesh.locate(nm) for sk in self.sketches]
            if all(sk.layer.is_free(t) and remesh._holds(sk.mesh, t, nm) for sk, t in zip(self.sketches, where)):
                out[j] = (p, where)
                if p in self.dear:
                    price[j] = self.dear[p]
        return out, price

    def _soft(self, name):
        """The vias a search for `name` may pass through: the other connections'."""
        return [{k: c for k, c in layer.items() if c != name} for layer in self.soft]

    def _owner(self, li, wid):
        """The connection of something a search ripped: a wire, or a via it passed through."""
        return wid[1] if isinstance(wid, tuple) and wid[0] == SOFT else self.sketches[li].wires[wid].conn

    def _vias_at(self, li, place):
        """The planted vias that stand at a place of layer li: [(the via's connection, its site)]. The place ends
        on points of their outlines (a corner: the point the wires go round)."""
        points = place[1] if place[0] != "corner" else (place[1][place[2]],)
        return [self.at_via[li][q] for q in points if q in self.at_via[li]]

    def _takers(self, li, place):
        """The connections that take room at a place of layer li: those of its wires (`Sketch.at`), and those of
        the vias that stand at it, which take room there as a wire does."""
        sk = self.sketches[li]
        return {sk.wires[wid].conn for wid in sk.at(place)} | {owner for owner, _ in self._vias_at(li, place)}

    def _push(self, name, others, out):
        for other in sorted(others, key=self.rank):
            if other == name:
                return False
            self.take_out(other, True)
            out.append(other)
        return True

    def _into(self, name, li, src, via_ob, out, rip=True):
        """The wire of `name` on layer li from its copper `src` to the via just planted; pushes out what is in
        its way."""
        net, width, clearance = self.connections[name][:3]
        sk = self.sketches[li]
        for _ in range(MAX_TRIES):
            got = sk.find(net, width, clearance, src, [via_ob], rip=rip, soft=self._soft(name)[li])
            if got is None:
                return False
            steps, ripped, _ = got
            if ripped:
                if not self._push(name, {self._owner(li, wid) for wid in ripped}, out):
                    return False
                continue
            try:
                wid = sk.add(net, name, width, clearance, [e for e, _ in steps], steps[0][1])
            except SelfCrossing:
                return False
            self.wires.setdefault(name, []).append((li, wid))
            return True
        return False

    def _crowd(self, name, planted):
        """The price of the room a via just planted lacks, as the search prices room: every place at its outline
        that is too full, on every layer (the places of one gap, from the points of the outline to one point
        beside it, are one place: `Sketch.named`)."""
        pitch = sum(self.connections[name][1:3])
        total = 0.0
        for sk, (_, centre, corners) in zip(self.sketches, planted):
            M, L = sk.mesh, sk.layer
            own, short = set(corners) | {centre}, {}

            def note(place, mm):
                if mm > ROOM_EPS:
                    short[sk.named(place)] = max(mm, short.get(sk.named(place), 0.0))
            for q, first in zip(corners, corners[1:] + corners[:1]):
                v = first
                while True:                     # round q, triangle by triangle
                    t = M.side[(q, v)]
                    if L.is_free(t):
                        if v not in own and sk.cross.get(key(q, v)):
                            note(("side", key(q, v)), sk.side_short(key(q, v)))
                        for c in range(3):
                            note(("corner", t, c), sk.corner_short(t, c))
                    v = next(x for x in t if x != q and x != v)
                    if v == first:
                        break
            total += sum(sk.present * math.ceil(mm / pitch - ROOM_EPS) * (1.0 + sk.history.get(place, 0.0))
                         for place, mm in short.items())
        return total

    def place(self, name, rip=True):
        """Put one connection in; returns the connections it pushed out. It is in `wires` if it went in.
        rip False: only a way that pushes nothing out."""
        sketches = self.sketches
        net, width, clearance, src, dst = self.connections[name]
        d = self.drill.get(name)
        out, barred = [], set()
        crowd = {}                              # site -> what a via planted there was found to lack (this call)
        for _ in range(MAX_TRIES * (MAX_VIAS + 1)):
            sites, price = self._sites(name, barred)
            for j, mm in crowd.items():
                if j in sites:
                    price[j] = price.get(j, 0.0) + mm
            got = search(sketches, net, width, clearance, src, dst, sites, (d.radius, d.clearance) if d else None,
                         rip=rip, dear=price, soft=self._soft(name))
            if got is None:
                break
            segments, drilled, ripped, _ = got
            if ripped:
                if not self._push(name, {self._owner(li, wid) for li, wid in ripped}, out):
                    break
                continue
            li, steps = segments[0]
            if not drilled:                     # the rest of the way is on one layer
                try:
                    wid = sketches[li].add(net, name, width, clearance, [e for e, _ in steps], steps[0][1])
                except SelfCrossing:
                    break
                self.wires.setdefault(name, []).append((li, wid))
                return out
            # the first via of the way, in the region the search found for it on every layer; the wire to it;
            # and the search goes on from the via
            site, stands = drilled[0]
            at = d.sites[site]
            planted = []
            for sk, ob, region in zip(sketches, d.make(at), stands):
                p = remesh.plant(sk, ob, region)
                if p is None:
                    break
                planted.append(p)
            if len(planted) < len(sketches):
                for sk, p in zip(sketches, planted):
                    remesh.uproot(sk, p)
                barred.add(site)
                continue
            # the search prices a via's room by the wires round the corners of its triangle only; what the via
            # lacks once it stands is known here. The first time, that is added to the site's price and the way
            # sought again: it comes back to the site only if no other way is cheaper at the true price.
            if site not in crowd:
                crowd[site] = self._crowd(name, planted)
                if crowd[site] > 0.0:
                    for sk, p in zip(sketches, planted):
                        remesh.uproot(sk, p)
                    continue
            self.planted.setdefault(name, []).append((at, d.radius, planted))
            for lk, p in enumerate(planted):
                self.soft[lk][p[0]] = name
                for q in p[2]:
                    self.at_via[lk][q] = (name, at)
            if not self._into(name, li, [k for l, k in src if l == li], planted[li][0], out, rip):
                # (what is in is taken out whole and the way sought again without this site)
                self.take_out(name)
                barred.add(site)
                src = self.connections[name][3]
                continue
            src = [(lk, p[0]) for lk, p in enumerate(planted) if lk != li]
        self.take_out(name)
        return out

    def _cuts(self, li, at):
        """The straight cuts too full near a place where a drawing fell short (`Sketch.cuts`): between two mesh points
        of different coppers, both within CUT_REACH of the place; where there is none, from such a point to the
        inside of a wall that comes as near (a wall of copper that stays: a planted via's sides are short, and its
        points say as much)."""
        sk = self.sketches[li]
        M, L = sk.mesh, sk.layer
        seen, front = set(), list(M.locate(remesh._nm(at)))
        while front:
            i = front.pop()
            if i in seen or M.is_helper(i) or math.dist(L.xy[i], at) > CUT_REACH:
                continue
            seen.add(i)
            front += M.around(i)
        pts = sorted(i for i in seen if L.owners[i])
        full = lambda u, v, *ends: not set(L.owners[u]) & set.intersection(*(set(L.owners[x]) for x in ends)) \
            and sk.cut_short(u, v) > ROOM_EPS
        walls = lambda: sorted(e for e in M.constrained if not (e[0] in sk.names or e[1] in sk.names)
                               and point_segment(at, L.xy[e[0]], L.xy[e[1]]) <= CUT_REACH)
        return [(u, v) for k, u in enumerate(pts) for v in pts[k + 1:] if full(u, v, v)] \
            or [(u, e) for e in walls() for u in pts if full(u, e, *e)]

    def negotiate(self, rounds=MAX_ROUNDS):
        """Rounds of putting in what is out and taking out what is too full, until every connection is in and no
        place is too full (or `rounds`, or MAX_RIPS, or a round with no place too full that puts nothing in and
        moves nothing): (the names not in, {layer index: overfull places}). The price of room goes on from where
        the last call left it."""
        sketches, log = self.sketches, self.log
        queue = self.out()
        over = {}
        for rnd in range(rounds):
            for sk in sketches:
                sk.present = min(PRESENT * GROWTH ** self.rounds, PRESENT_MAX)
            self.rounds += 1
            before = (self.out(), self.rips)
            while queue and self.rips < MAX_RIPS:
                name = queue.pop(0)
                if name not in self.wires:
                    queue += self.place(name)
            failed = self.out()
            over = {li: sk.overfull() for li, sk in enumerate(sketches)}
            n_over = sum(len(o) for o in over.values())
            if log:
                at_vias = sum(1 for li, o in over.items() for pl in o if self._vias_at(li, pl))
                log("round %d: %d connections in, %d not, %d places overfull (%d at new vias), %d vias, %d rips"
                    % (rnd, len(self.wires), len(failed), n_over, at_vias,
                       sum(len(v) for v in self.planted.values()), self.rips))
            if not (n_over or failed) or self.rips >= MAX_RIPS or rnd == rounds - 1:
                break
            if not n_over and (failed, self.rips) == before:
                break                           # nothing went in and nothing moved: a dearer round finds no more
            again, crowded = set(), set()
            for li, sk in enumerate(sketches):
                for place_ in over[li]:
                    sk.history[sk.named(place_)] = sk.history.get(sk.named(place_), 0.0) + HISTORY
                    again |= self._takers(li, place_)
                    crowded |= {at for _, at in self._vias_at(li, place_)}
            for at in crowded:                  # as a place's history: HISTORY for each round it ends too full
                self.dear[at] = self.dear.get(at, 0.0) + HISTORY
            # each connection of a place too full is taken out and put back at once, against all the others
            queue = list(failed)
            for name in sorted(again, key=self.rank):
                if name in self.wires:
                    self.take_out(name)
                    queue += self.place(name)
        return self.out(), {li: o for li, o in over.items() if o}

    def _drawn(self, li, slack):
        """(layer li as drawn, its length in mm, its shortfalls at `slack` when one is given): made once for each
        state of the layer's sketch (`Sketch.stamp`), the last KEPT_DRAWINGS states kept (a trial leaves most layers as
        they were, and a trial taken back returns to the state before it)."""
        sk = self.sketches[li]
        cache = self._drawings.setdefault(li, {})
        if sk.stamp not in cache:
            while len(cache) >= KEPT_DRAWINGS:
                del cache[next(iter(cache))]
            lines = draw(sk, self._lines_drawn[li])[0]
            cache[sk.stamp] = [lines, sum(math.dist(p, q) for line in lines.values() for p, q in zip(line, line[1:])), {}]
        lines, length, short = cache[sk.stamp]
        if slack is not None and slack not in short:
            short[slack] = shortfalls(sk, lines, slack)
        return lines, length, short.get(slack)

    def energy(self):
        """What the negotiation is to make small: the length of every wire as drawn, mm, and VIA_COST for each
        new via. Returns (the sum, mm of wire, vias)."""
        length = sum(self._drawn(li, None)[1] for li in range(len(self.sketches)))
        n = sum(len(v) for v in self.planted.values())
        return length + VIA_COST * n, length, n

    def _keep(self):
        # (pickled: several times quicker than copy.deepcopy, and read back only when a move is refused)
        return pickle.dumps((self.sketches, self.wires, self.planted, self.at_via, self.soft), pickle.HIGHEST_PROTOCOL)

    def _restore(self, kept):
        sketches, self.wires, self.planted, self.at_via, self.soft = pickle.loads(kept)
        self.sketches[:] = sketches             # (the caller's list of sketches is this one)

    def legal(self, slack=0.0):
        return not any(sk.overfull() or self._drawn(li, slack)[2] for li, sk in enumerate(self.sketches))

    def _learn(self, lines, bad):
        """What a drawing that fell short teaches: (`lines`: the layers as drawn, `bad`: {layer index: shortfalls}).
        Returns the connections to seek again."""
        again, named, unnamed = set(), 0, 0
        for li, short in bad.items():
            sk = self.sketches[li]
            L = sk.layer
            for at in dict.fromkeys(b[1] for b in short):       # (each place once, in the order the pieces were drawn)
                # a piece falls short where a straight cut between two coppers is too full, one the mesh has
                # no side for: from now on that cut is a place, as the sides are
                found = self._cuts(li, at)
                for u, v in found:
                    sk.cut(u, v)
                    again |= self._takers(li, ("cut", (u, v)))
                if found:
                    named += 1
                    continue
                unnamed += 1
                # the place is too full for the wires drawn through it, whichever of them falls short
                for wid, line in lines[li].items():
                    if min(point_segment(at, p, q) for p, q in zip(line, line[1:])) > BLOCK_REACH:
                        continue
                    w = sk.wires[wid]
                    again.add(w.conn)
                    for e in set(w.path):
                        if point_segment(at, L.xy[e[0]], L.xy[e[1]]) <= BLOCK_REACH:
                            sk.blocked[sk.block_key(w.net, e)] = sk.blocked.get(sk.block_key(w.net, e), 0.0) + BLOCK
        if self.log:
            self.log("  %d short pieces at cuts too full (%d cuts are places now), %d at none"
                     % (named, sum(len(sk.cuts) for sk in self.sketches), unnamed))
        return again

    def in_the_way(self, name):
        """Whose room a connection that is out wants: it is put in through whatever is in its way, on the board as
        it stands with the negotiation's prices forgotten (with them the answer is "nobody": they forbid every
        push). Returns the connections it pushed out and the takers of the places then too full; the board and the
        prices are left as they were."""
        before, rips, dear = self._keep(), self.rips, self.dear
        self.dear = {}
        for sk in self.sketches:
            sk.present, sk.history, sk.rip_history, sk.blocked = PRESENT, {}, {}, {}
        who = set(self.place(name))
        if name in self.wires:
            who |= {c for li, sk in enumerate(self.sketches) for pl in sk.overfull() for c in self._takers(li, pl)}
        self._restore(before)
        self.rips, self.dear = rips, dear
        return sorted(who - {name}, key=self.rank)

    def set_width(self, name, width):
        """How wide a connection is put in from now on. Its wires that lie stay as they are (`widen` changes those)."""
        self.connections[name] = (self.connections[name][0], width) + tuple(self.connections[name][2:])

    def widen(self, name, width, slack=0.0):
        """A connection that is in made so wide where it lies. Returns whether it stays so: if the board is then legal;
        if not, all is as it was."""
        before, was = self.connections[name][1], [(li, wid, self.sketches[li].wires[wid].width) for li, wid in self.wires[name]]
        self.set_width(name, width)
        for li, wid, _ in was:
            self.sketches[li].widen(wid, width)
        if self.legal(slack):
            return True
        self.set_width(name, before)
        for li, wid, mm in was:
            self.sketches[li].widen(wid, mm)
        return False

    def settle(self, slack=0.0, rounds=DRAW_ROUNDS):
        """`negotiate`, then draw every layer and test the drawings, until they are legal copper or `rounds`
        pass: every connection drawn within BLOCK_REACH of a place where a drawing falls short pays BLOCK mm more
        (each time) to cross the sides there on that layer, and is taken out. Returns (the names not in, {layer index:
        overfull places}, {layer index: shortfalls})."""
        failed, over, bad = [], {}, {}
        for rnd in range(rounds):
            failed, over = self.negotiate()
            bad = {}
            lines = [draw(sk, drawn)[0] for sk, drawn in zip(self.sketches, self._lines_drawn)]
            for li, sk in enumerate(self.sketches):
                short = shortfalls(sk, lines[li], slack)
                if short:
                    bad[li] = short
            if self.log:
                self.log("drawing %d: %d pieces fall short, on %d connections" % (
                    rnd, sum(len(b) for b in bad.values()),
                    len({self.sketches[li].wires[b[0]].conn for li, bs in bad.items() for b in bs})))
            if not bad or over or rnd == rounds - 1:    # (a connection with no way does not end the drawing rounds)
                break
            again = self._learn(lines, bad)
            for name in sorted(again, key=self.rank):
                self.take_out(name, True)
        return failed, over, bad

    def fill(self, slack=0.0):
        """`settle`, and then what is not legal comes out, until the board is legal: those that were out when it began
        (what was in was legal without them), and where none of them is at fault whoever is. Returns who came out."""
        new, taken = set(self.out()), []
        _, over, bad = self.settle(slack)
        while over or bad:
            at = {c for li, places in over.items() for place in places for c in self._takers(li, place)}
            at |= {self.sketches[li].wires[b[0]].conn for li, short in bad.items() for b in short}
            who = sorted(at & new or at, key=self.rank)
            for name in who:
                self.take_out(name)
            taken += who
            over = {li: o for li, o in ((li, sk.overfull()) for li, sk in enumerate(self.sketches)) if o}
            bad = {li: b for li, b in ((li, shortfalls(sk, draw(sk)[0], slack)) for li, sk in enumerate(self.sketches)) if b}
        return taken

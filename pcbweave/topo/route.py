"""A board's open connections routed together through all its layers, the router's wires with them.

    done = route(snapshot, pad_clearance)       # as `complete.complete`'s result

`complete` closes one connection at a time on a board that is nearly done. Here everything that moves is one
negotiation (`weave`): each open connection of a net, the wires of whatever router copper is there, on every
signal layer, with new vias wherever a search drills. What does not move: pads, locked tracks, the vias there
are.

1. The layers as sketches, the router's wires laid along its tracks (`complete.lay`).
2. The open connections (`replay.parts`): a net's parts in the order a spanning tree takes them from its largest
   part, each to any part before it, at the net class's width, from and to whatever layer the parts have copper
   on. Each may drill at `via.Ground.sites` (legal against the copper that does not move), and so may each of the
   router's wires. A class may give its nets a shape (`_shape`): then each connection goes to one part, and its
   wire is the same copper as its two ends alone: from the net's other wires and pads it keeps the clearance it
   keeps from another net's.
3. `Weave.settle`. A connection that is still short in a drawing, or stands in a place too full, when the
   negotiation ends is taken out: what is left is legal to the sketch. Whatever is then not in (an open
   connection, or a wire of the router's that came out) is sought again one step of the technology's width ladder
   narrower at a time, down to the board's least track width, and with it whoever is in its way
   (`Weave.in_the_way`). Then `Weave.descend`: the energy (mm of wire, and VIA_COST a via) made smaller move by
   move. Then every connection that is narrower than it started is made as wide again, where it lies, as the board
   stays legal (`Weave.widen`); one that stays below its class's width is named so in the notes.
4. The copper: every wire as the sketch draws it (the router's tracks are all drawn anew), the planted vias as
   vias of the board.
5. TEMPORARY: a board that is not whole is routed once more, every open connection from the board's least width
   (`route`). A wire has one width here; copper has one at every place it passes. When a wire has that too, this
   goes.
6. With `improve` or `tries`: after the first fill (`Weave.settle` and the narrower widths of point 3) the one move
   (`core.Weave.improve`) in place of the passes that follow it there and of point 5. In the compiled router only.
"""
from __future__ import annotations

import math
from collections import Counter

from ..geometry import Kernel
from ..geometry.primitives import core_distance
from ..schemas.technology import TREE_CHAIN, TREE_FREE, TREE_STAR, width_ladder
from ..snapshot import via_span
from . import board, core, replay, via
from .complete import _pieces, lay
from .check import _walls, leaves
from .draw import draw
from .layer import Obstacle
from .weave import Drill, Order, Weave

NEW_VIA = "new via"             # the kind of a planted via's obstacle key


def _apart(p, q):
    """Between the copper of two parts."""
    return min(max(0.0, core_distance(a.core_kind, a.core, b.core_kind, b.core) - a.radius - b.radius) for a in p for b in q)


def _tree(ps, apart=_apart):
    """The parts in the order a spanning tree takes them, nearest first, from the largest."""
    order = [max(range(len(ps)), key=lambda i: len(ps[i]))]
    while len(order) < len(ps):
        order.append(min((i for i in range(len(ps)) if i not in order),
                         key=lambda i: min(apart(ps[i], ps[j]) for j in order)))
    return [ps[i] for i in order]


def _shape(ps, tree, apart=_apart):
    """[(part, the parts its connection may end on)] for a net's parts, by the shape its class gives its copper.
    Free: `_tree`'s order, each to any part before it. Star: each to the first of that order (the largest part).
    Chain: from the largest part, the part nearest either end of the chain so far joins it at that end."""
    if tree == TREE_CHAIN:
        left = sorted(range(len(ps)), key=lambda i: -len(ps[i]))
        ends, out = [left[0], left[0]], []
        left = left[1:]
        while left:
            i, k = min(((i, k) for i in left for k in (0, 1)), key=lambda ik: apart(ps[ik[0]], ps[ends[ik[1]]]))
            out.append((ps[i], [ps[ends[k]]]))
            ends[k] = i
            left.remove(i)
        return out
    ps = _tree(ps, apart)
    return [(ps[i], ps[:1] if tree == TREE_STAR else ps[:i]) for i in range(1, len(ps))]


class _Make:
    """`Drill.make`: a net's via at xy as an obstacle of each layer, from its shape at the board's origin (a class
    and no closure, so that a Weave can be pickled)."""

    def __init__(self, net, shapes, serial):
        self.net, self.shapes, self.serial = net, shapes, serial

    def __call__(self, xy):
        self.serial[0] += 1
        return [Obstacle([(x + xy[0], y + xy[1]) for x, y in ob.polygon], self.net, ob.clearance, ob.kind,
                         (NEW_VIA, self.serial[0]), core=[tuple(xy)], grow=ob.grow) for ob in self.shapes]


def route(snapshot, pad_clearance=None, log=None, watch=None, order=None, improve=None, tries=None):
    """The board routed; where that leaves a connection out, routed again with every open connection sought at the
    board's least width first and made wider where it then lies. Of the two the one that leaves fewer out is kept, and
    the first where they leave as many: its wires are as wide as their classes ask wherever they can be.
    TEMPORARY (the module's point 5): narrow wires close boards that wide ones do not, at the price of tracks below
    their class's width (`thin`), and a board that is whole at first is never touched by it.

    improve, tries: the one move instead (point 6), for so many seconds of processor time or so many tries, whichever
    is over first (None: that one does not end it)."""
    moves = None if improve is None and tries is None else (improve, tries)
    if moves and not core.there():
        raise core.CoreError("route: only the compiled router makes the one move, and it is not installed or is switched off")
    done, missing, wide = _route(snapshot, pad_clearance, log, watch, order, moves)
    if missing and wide and not moves:
        if log:
            log("%d connections out: the board again, every open connection from the least width" % missing)
        again, still, _ = _route(snapshot, pad_clearance, log, watch, order, narrow=True)
        if log:
            log("from the least width %d are out: the %s board is kept" % (still, "second" if still < missing else "first"))
        if still < missing:
            return again
    return done


def _route(snapshot, pad_clearance, log, watch, order, moves=None, narrow=False):
    """One routing of the board: (what `route` returns, how many connections are out, whether any open one was sought
    wider than the board's least width first). moves: (seconds, tries) of the one move, or None. narrow: none is."""
    fixed, problems, ways, clusters = replay.split(snapshot, pad_clearance)
    kernel = Kernel(fixed, copper="all", pad_clearance=pad_clearance)
    R = kernel.rules
    names = list(problems)
    sketches, conns, notes, ends = [], {}, {}, {}
    for li, name in enumerate(names):
        L, _, sk, base, wrong = lay(kernel, name, problems[name], ways[name])
        if wrong:
            raise ValueError("route: %s is %s" % (name, wrong))
        sketches.append(sk)
        for c, (net, width, clearance, src, dst) in base.items():
            conns[c] = (net, width, clearance, [(li, k) for k in src], [(li, k) for k in dst])
            ends[c] = [[sk.layer.obstacles[k].key for k in ks] for ks in (src, dst)]
    index = [{ob.key: i for i, ob in enumerate(sk.layer.obstacles)} for sk in sketches]
    full, found, key = replay.parts(snapshot, pad_clearance)
    on = lambda items, key=key: [(li, index[li][key(it)]) for li, name in enumerate(names) for it in items if name in it.layers]
    ground = via.Ground(snapshot, pad_clearance)
    drill, opens, shape, serial = {}, {}, {}, [0]

    def may_drill(c, net, clearance, source, targets, others=()):
        """The connection may change layer at `via.Ground.sites` between its two ends (others: copper of its net that
        its via keeps apart from)."""
        via_type, at = ground.sites(net, source, targets, others=others)
        vt = R.via_type(via_type)
        if not set(names) <= set(via_span(snapshot, vt["layers"])):     # (a via that is not on every layer)
            return
        if (net, via_type) not in shape:    # the via as each layer's obstacle, once, at the board's origin
            one = {"net": net, "at": [0.0, 0.0], "diameter": vt["diameter"], "drill": vt["drill"],
                   "layers": list(vt["layers"]), "via_type": via_type, "locked": False}
            shape[(net, via_type)] = (one, via.obstacles(snapshot, [one], names, pad_clearance)[0])
        one, obs = shape[(net, via_type)]

        drill[c] = Drill(at, vt["diameter"] / 2.0, clearance, _Make(conns[c][0], [obs[name] for name in names], serial))
        drill[c].via = one
    for net, ps in found.items():
        if len(ps) < 2:
            continue
        tree = R.tree(net)
        clearance = R.clearance(net) + board.SURPLUS
        for i, (part, to) in enumerate(_shape(ps, tree), 1):
            c = "%s/open/%d" % (net, i)
            targets = [it for p in to for it in p]
            # the copper the connection's wire is the same as: its net's, or (a net whose wires keep apart) its
            # own two ends and nothing else, under the connection's own name
            same = net if tree == TREE_FREE else c
            conns[c] = (same, R.track_width(net), clearance, on(part), on(targets))
            opens[c] = net
            others = []
            if tree != TREE_FREE:
                for li, k in conns[c][3] + conns[c][4]:
                    ob = sketches[li].layer.obstacles[k]
                    ob.also = ob.also | {c}
                others = [it for p in ps if p is not part and all(p is not q for q in to) for it in p]
            may_drill(c, net, clearance, part, targets, others)
    # an open connection starts at the widest width of its ladder at which a wire can leave copper at both its
    # ends at all (`check.leaves`): a class's wide track does not come out of a fine-pitch pad, and that is the
    # board's geometry, not something for the negotiation to find out
    walls, can = [_walls(sk.layer.standing()) for sk in sketches], {}

    def out_of(items, width, clearance):
        for li, k in items:
            if (li, k, width, clearance) not in can:
                can[(li, k, width, clearance)] = leaves(sketches[li].layer, sketches[li].layer.obstacles[k], width,
                                                        clearance, board.SURPLUS, walls[li])
            if can[(li, k, width, clearance)]:
                return True
        return False
    for c in opens:
        net, width, clearance, src, dst = conns[c]
        fits = next((x for x in width_ladder(width, R.min_track_width)
                     if out_of(src, x, clearance) and out_of(dst, x, clearance)), R.min_track_width)
        if fits < width:
            conns[c] = (net, fits, clearance, src, dst)
            notes.setdefault(opens[c], []).append("%s: sought at %.2f mm (no wider wire leaves its copper)" % (c, fits))
    widest = {c: conns[c][1] for c in conns}        # (as wide as each connection starts: what it gets back if it fits)
    wide = any(widest[c] > R.min_track_width for c in opens)
    if narrow:
        for c in opens:
            conns[c] = (conns[c][0], min(conns[c][1], R.min_track_width)) + conns[c][2:]
    elif log and any(conns[c][1] < R.track_width(opens[c]) for c in opens):
        log("%d connections start narrower than their class: no wider wire leaves their copper"
            % sum(conns[c][1] < R.track_width(opens[c]) for c in opens))
    # the router's wires too: one that stands where a new connection has to pass may go under it
    item = {key(it): it for ps in found.values() for p in ps for it in p}
    for c, (src, dst) in ends.items():
        if all(k in item for k in src + dst):
            may_drill(c, conns[c][0], conns[c][2], [item[k] for k in src], [item[k] for k in dst])

    def movable():
        """What `core.Weave.improve` may move: [(connections, parts, widths)]. All connections of a net, the router's wires
        too, over the parts of its copper that stands: each may join any of them. Where a class gives its nets a shape
        each connection is alone with its own two ends."""
        of = {}
        for c in conns:
            of.setdefault(opens.get(c, conns[c][0]), []).append(c)
        _, standing, its_key = replay.parts(fixed, pad_clearance)
        out, least = [], R.min_track_width
        for net, cs in ((net, of[net]) for net in standing if net in of):
            together, alone = [(cs, [on(p, its_key) for p in standing[net]])], [([c], conns[c][3:5]) for c in cs]
            for whose, ps in together if R.tree(net) == TREE_FREE else alone:
                most = max(conns[c][1] for c in whose)
                out.append((whose, ps, width_ladder(most, least) + [min(most, least)]))
        return out
    if log:
        log("%d connections, %d open; %d may drill" % (len(conns), len(opens), len(drill)))
    if log:
        log("with the compiled router" if core.there() else "with the Python router (slow: the compiled one is not installed, or is switched off)")
    if core.there():
        w = core.Weave(sketches, conns, drill, log, Order(order), watched=watch is not None, nets=movable() if moves else ())
    else:
        w = Weave(sketches, conns, drill, log, Order(order))
    if watch:                           # (every step the Weave reports is shown to the watcher: `topo.watch`)
        def step(message):
            if log:
                log(message)
            watch(w, message)
        w.log = step

    def settle():
        """`Weave.settle`; then what is not legal when the negotiation ends comes out, until the sketches are."""
        failed, over, bad = w.settle(board.SURPLUS)
        while over or bad:
            out = set()
            for li, places in over.items():
                sk = sketches[li]
                for place in places:
                    out |= {sk.wires[wid].conn for wid in sk.at(place)}
            for li, short in bad.items():
                out |= {sketches[li].wires[b[0]].conn for b in short}
            if not out:
                break
            # (the new connections first: the router's wires were legal before them)
            for c in sorted(out & set(opens), key=w.rank) or sorted(out, key=w.rank):
                w.take_out(c)
                notes.setdefault(opens.get(c, conns[c][0]), []).append(
                    "%s: taken out at %.2f mm (not legal when the negotiation ended)" % (c, conns[c][1]))
            over = {li: o for li, o in ((li, sk.overfull()) for li, sk in enumerate(sketches)) if o}
            bad = {li: b for li, b in ((li, check(sk)) for li, sk in enumerate(sketches)) if b}
    settle()
    if any(c not in opens for c in w.out()):
        # a wire of the router's that came out was laid along its tracks and never sought: first as wide as it was
        if log:
            log("%d connections sought again as wide as they were" % len(w.out()))
        settle()
    # what is not in (an open connection with no way at its class's width, a wire of the router's taken out) is
    # sought again one step of the width ladder narrower, down to the board's least: a wide track does not enter a
    # fine-pitch pad, and a wire has one width (`finish.widths` allows the neck-down; `finish.widen` leaves a
    # neck-down as it is, so the width found here is the width the board keeps). What is at the least width already
    # is sought again as it is, in the room the others' leaving made.
    least = R.min_track_width
    steps = sorted({x for c in conns for x in width_ladder(conns[c][1], least)[1:]} | {least}, reverse=True)
    for width in steps:
        out = w.out()
        if not out:
            break
        thin = [c for c in out if conns[c][1] > width]
        if not thin and width > least:
            continue
        # and with it whoever is in its way: the one that is left out is the one shut out, and a narrower wire of
        # its own does not open a way that another connection's wide wire shuts (measured: ROUTER_NOTES, prices and
        # widths). They are taken out and sought again as narrow; `widen` below gives back what fits wider.
        give = [c for c in sorted({c for name in out for c in w.in_the_way(name)}, key=w.rank)
                if c in opens and c not in out and conns[c][1] > width]
        for c in give:
            w.take_out(c)
        for c in thin + give:
            w.set_width(c, width)
        if log:
            log("%d connections sought again, %d of them at %.2f mm, and %d in their way"
                % (len(out), len(thin), width, len(give)))
        settle()
    legal = w.legal(board.SURPLUS)      # (with what was not legal taken out, where anything was)
    if legal and moves:
        w.improve(w.rank.number(), *moves, slack=board.SURPLUS)
    elif legal:
        w.descend(board.SURPLUS, news=w.news)   # (a router's wire with nothing new near it stays as it is)
        # what is still out is tried on the board the descent left, which has room the negotiation's did not;
        # what goes in is news to the descent
        while w.out():
            closed = w.close(board.SURPLUS)
            if not closed:
                break
            w.descend(board.SURPLUS, news=closed)
    # a connection that ended narrower than it started is made wider where it lies, as wide as the board then
    # stays legal: it was narrowed to find a way, or to let another in, and the room it lacked may be there now
    if w.legal(board.SURPLUS):
        back = 0
        for c in sorted((c for c in widest if c in w.wires and conns[c][1] < widest[c]), key=w.rank):
            back += any(w.widen(c, width, board.SURPLUS) for width in width_ladder(widest[c], conns[c][1]))
        if log and back:
            log("%d connections made wider again where they lie" % back)
    tracks = [t for t in snapshot["tracks"] if t["locked"]]
    for name, sk in zip(names, sketches):
        for wid, line in draw(sk)[0].items():
            tracks += [dict(t, net=opens.get(sk.wires[wid].conn, t["net"])) for t in _pieces(sk.wires[wid], name, line)]
    added_vias = []
    for c, at in sorted(w.vias.items()):
        added_vias += [dict(drill[c].via, at=[p[0], p[1]]) for p in at]
    missing = set(w.missing())
    for c, net in opens.items():
        if c in w.wires:
            below = " (below its class's %.2f mm)" % R.track_width(net) if conns[c][1] < R.track_width(net) else ""
            notes.setdefault(net, []).append("%s: in at %.2f mm%s, %s" % (c, conns[c][1], below, ", ".join(
                ["%s" % names[li] for li, _ in w.wires[c]] + ["via (%.2f, %.2f)" % p for p in w.vias.get(c, [])])))
        elif c in missing:
            notes.setdefault(net, []).append("%s: no way found" % c)
        else:
            notes.setdefault(net, []).append("%s: not needed, its net hangs together without it" % c)
    laid = [c for c in conns if c not in opens]
    for c in laid:
        if c not in w.wires:
            notes.setdefault(conns[c][0], []).append("%s: the router's wire is out, and the net %s" % (
                c, "open there" if c in missing else "hangs together without it"))
        elif c in widest and conns[c][1] < widest[c]:
            notes.setdefault(conns[c][0], []).append("%s: the router's wire is %.2f mm wide, and was %.2f mm" % (c, conns[c][1], widest[c]))
    # what is open is open whoever laid it: a net's connections stand in for each other, and one that was open may be in
    # where a wire of the router's was, and that one out
    left = {}
    for c in [*opens, *laid]:
        if c in missing:
            left.setdefault(opens.get(c, conns[c][0]), []).append(c)
    closed = Counter(opens.values())
    closed.subtract({net: len(cs) for net, cs in left.items()})
    closed = {net: n for net, n in closed.items() if n > 0}
    was = [t for t in snapshot["tracks"] if not t["locked"]]
    added = tracks[len(snapshot["tracks"]) - len(was):]
    thin = sum(math.dist(t["start"], t["end"]) for t in added if t["width"] < R.track_width(t["net"]))
    return {"tracks": tracks, "removed": was, "added": added,
            "vias": snapshot["vias"] + added_vias, "added_vias": added_vias, "closed": closed, "open": left, "notes": notes,
            "thin": thin,               # (mm of the router's track below its class's width)
            "layers": {name: {"base": "legal"} for name in names}}, len(missing), wide


def check(sk):
    from .check import shortfalls
    return shortfalls(sk, draw(sk)[0], board.SURPLUS)

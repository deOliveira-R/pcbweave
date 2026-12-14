"""Complete a routed board: close what its router left open, and keep the router's own copper wherever it can stay.

    done = complete(snapshot, pad_clearance)
    done["tracks"]      # the board's tracks afterwards (the snapshot's own where nothing changed)
    done["removed"]     # the snapshot's tracks that are no longer there; done["added"]: the tracks in their place
    done["vias"]        # the board's vias afterwards; done["added_vias"]: the new ones among them
    done["closed"]      # {net: connections closed}
    done["notes"]       # {net: what was tried, in order}
    done["layers"]      # {layer: what happened to it}

First what can be closed on one layer, layer by layer (the vias stay where they are, so layers do not affect
each other):

1. The router's wires are laid in a sketch along its own tracks (`follow`). A layer whose router's copper the
   sketch does not find legal is left alone: nothing is offered on a base that is not understood.
2. Each open connection with both ends on the layer (`replay.opens`) is offered alone, at its net class's width
   and then at the narrowest the router used for the net: alone where its cheapest way moves no other wire
   (`slip`), else in a negotiation with all of them (`settle`), and kept only if the whole layer stays legal.
   A trial that fails is taken back whole.
3. The copper. The router's tracks come in clusters (`replay.split`). A cluster stays as the router drew it
   unless one of its wires changed its way, or its tracks come too near the new copper (the kernel's verdict):
   then the sketch's drawing of that cluster takes its place, and the test is made again until nothing changes.
   A stub of the router's that joins nothing and stands in the way is dropped. A cluster drawn anew is given
   its class's width where the layer stays legal with it.
4. If the kernel still finds a fault, the layer goes back to the router's copper and its closures are withdrawn.

Then what is still open changes layer, one connection at a time, on live sketches of all the layers:

5. `via.plan` chooses where new vias stand: places legal against the copper that does not move, on the cheapest
   way through all the layers, with the region each stands in among the wires of every layer.
6. The vias are planted in every layer's sketch (`remesh.plant`: no wire is cut, the wires that passed there now
   pass on the side the region says), and the legs they leave are offered as in step 2. A layer the vias made
   too full is negotiated again, with or without a leg.
7. The copper, as in step 3; a wire the via pushed aside counts as changed, and so does a track of the router's
   that the kernel finds too near the via. The vias are taken only if every layer comes out legal; if not,
   nothing of the trial stays, their sites are barred and the plan is made again, VIA_TRIES times.

A redrawn cluster has one width: its class's, or where that does not fit the narrowest its router used in it (see
`replay.split`). `layers[..]["narrow"]` names the nets drawn below their class's width, new wires and redrawn
clusters alike; the flow's own judge of that is `finish.widths`, and `finish.widen` gives back what fits.
"""
from __future__ import annotations

import collections

from ..geometry import Kernel
from . import board, remesh, replay, via
from .check import shortfalls
from .draw import draw
from .follow import follow
from .sketch import Sketch, route_all, settle, slip

DECIMALS = 6                    # decimals of a millimetre in a drawn track's ends (1 nm: the snapshot's own)
VIA_TRIES = 3                   # plans tried for one connection that changes layer (chosen: each costs a sketch
                                # of every layer; a third set of sites is rarely nearer than a way round)
SAME_LINE = 1e-6                # mm: two drawings of a wire whose points differ by less are one drawing


def _pieces(wire, layer, line):
    return [{"net": wire.net, "layer": layer, "width": wire.width, "start": [round(a[0], DECIMALS), round(a[1], DECIMALS)],
             "end": [round(b[0], DECIMALS), round(b[1], DECIMALS)], "locked": False}
            for a, b in zip(line, line[1:]) if a != b]


def _copper(snapshot, fixed, pad_clearance, layer, groups, drawn, fresh, moved, new_vias=0):
    """Step 3 on one layer: (indices of the router's tracks kept, the tracks drawn in place of the others,
    clusters redrawn, stubs dropped, kernel faults left). new_vias: how many of `fixed`'s last vias are new
    (the router's tracks were not laid with them there)."""
    tracks = snapshot["tracks"]
    mine = [i for i, t in enumerate(tracks) if not t["locked"] and t["layer"] == layer]
    cluster_of = {c: g for g, (names, _) in enumerate(groups) for c in names}
    of_track = {i: g for g, (_, idx) in enumerate(groups) for i in idx}
    gone, dropped, stuck = {cluster_of[c] for c in moved}, set(), 0
    n0 = len(fixed["tracks"])
    while True:
        keep = [i for i in mine if of_track.get(i) not in gone and i not in dropped]
        ours = [t for c in sorted(drawn) if c in fresh or cluster_of.get(c) in gone for t in drawn[c]]
        done = dict(fixed, tracks=fixed["tracks"] + [tracks[i] for i in keep] + ours)
        kernel = Kernel(done, copper="all", pad_clearance=pad_clearance)
        more, drop, stuck = set(), set(), 0
        faults = [f for j in range(n0 + len(keep), len(done["tracks"])) for f in kernel.existing_track(j).violations]
        for j in range(len(done["vias"]) - new_vias, len(done["vias"])):
            faults += [f for f in kernel.existing_via(j).violations if f.layer == layer]
        for fault in faults:
            hit = fault.obstacle[1] - n0 if fault.obstacle[0] == "track" else -1
            if not 0 <= hit < len(keep):
                stuck += 1                      # against fixed copper or our own: no cluster to redraw
            elif keep[hit] not in of_track:
                drop.add(keep[hit])
            elif all(c in drawn for c in groups[of_track[keep[hit]]][0]):
                more.add(of_track[keep[hit]])
            else:
                stuck += 1                      # a cluster the sketch holds no drawing of
        if stuck or not (more or drop):
            return keep, ours, gone, dropped, stuck
        gone |= more
        dropped |= drop


def lay(kernel, layer, problems, ways, offers=None):
    """Step 1 on one layer: (the sketch layer, the connections as `route_all`'s, the sketch with the router's
    wires laid along its own tracks, those connections, what is wrong with that base or None)."""
    L, conns = board.problem(kernel, layer, dict(problems, **(offers or {})))
    base = {c: conns[c] for c in problems}
    sk = Sketch(L)
    not_laid, meet = follow(sk, base, ways)
    for c in meet:                              # the router's own stub between two touching pieces: it stays
        del base[c]
    if not_laid:                                # (a track that crosses another of its net: the search lays it)
        not_laid = sorted(route_all(sk, base)[0])
    lines, _ = draw(sk)
    state = (len(not_laid), len(sk.overfull()), len(shortfalls(sk, lines, board.SURPLUS)))
    wrong = None if state == (0, 0, 0) else "not legal to the sketch (not laid %d, overfull %d, short pieces %d)" % state
    return L, conns, sk, base, wrong


def _offer(sk, base, c, offer, widths, layer, log):
    """Step 2 for one connection `c` (`offer`: its net, a width, and the rest as `route_all`'s), at each of
    `widths` in turn: (the width it went in at or None, the notes). On success it is in `base` and the sketch is
    legal; on failure the sketch is as it was."""
    notes = []
    for width in widths:
        kept = sk.keep()
        mine = (offer[0], width) + tuple(offer[2:])
        # if its cheapest way moves no other wire, that way alone; else the negotiation with all of them
        quiet = slip(sk, c, mine, board.SURPLUS)
        if not quiet:
            failed, over, _, bad = settle(sk, dict(base, **{c: mine}), slack=board.SURPLUS, log=log)
        if quiet or not (failed or over or bad):
            base[c] = mine
            notes.append("%s: a way at %.2f mm%s" % (layer, width, "" if quiet else ", other wires moved"))
            return width, notes
        sk.restore(kept)
        notes.append("%s at %.2f mm: %s" % (layer, width, "no way found" if c in failed else "a way, but not legal"))
    return None, notes


def _redraw(snapshot, fixed, pad_clearance, layer, sk, groups, fresh, moved, rules, new_vias=0):
    """Step 3 on one layer's sketch: `_copper`, and each cluster that is drawn anew at its class's width where
    the layer stays legal so. fresh: the new connections; moved: the router's connections that changed."""
    wires_of = {g: [w.id for w in sk.wires.values() if w.conn in names] for g, (names, _) in enumerate(groups)}
    tried = set()
    while True:
        lines, _ = draw(sk)
        drawn = {sk.wires[wid].conn: _pieces(sk.wires[wid], layer, line) for wid, line in lines.items()}
        keep, ours, gone, dropped, stuck = _copper(snapshot, fixed, pad_clearance, layer, groups, drawn, fresh, moved,
                                                   new_vias)
        # a cluster that is drawn anew was laid at the narrowest width its router used in it: at its class's
        # width instead where the layer stays legal so (each cluster alone, once)
        again = False
        for g in sorted(gone - tried):
            tried.add(g)
            was = {wid: sk.wires[wid].width for wid in wires_of[g]}
            wider = {wid: rules.track_width(sk.wires[wid].net) for wid in was}
            if stuck or all(wider[wid] <= was[wid] for wid in was):
                continue
            for wid in was:
                sk.widen(wid, max(was[wid], wider[wid]))
            if sk.overfull() or shortfalls(sk, draw(sk)[0], board.SURPLUS):
                for wid in was:
                    sk.widen(wid, was[wid])
            else:
                again = True
        if not again:
            return keep, ours, gone, dropped, stuck


def _close(snapshot, offers, left, pad_clearance, log):
    """Steps 1 to 4 for the connections `offers` ({layer: {name: connection}} over `split`'s fixed copper), at
    most left[net] of each net: (the board's tracks afterwards, {net: closed}, {net: notes}, {layer: report})."""
    fixed, problems, ways, clusters = replay.split(snapshot, pad_clearance)
    kernel = Kernel(fixed, copper="all", pad_clearance=pad_clearance)
    rules = kernel.rules
    closed, notes, layers = collections.Counter(), collections.defaultdict(list), {}
    replaced = {}                               # layer -> (router's tracks kept, tracks in place of the others)
    for name in problems:
        report = layers[name] = {"base": "legal", "closed": [], "redrawn": 0, "dropped": 0, "narrow": []}
        mine = offers.get(name, {})
        wanted = [c for c in sorted(mine) if mine[c][0] in left]
        if not wanted:
            continue
        L, conns, sk, base, wrong = lay(kernel, name, problems[name], ways[name], mine)
        if wrong:
            report["base"] = wrong
            for c in wanted:
                notes[conns[c][0]].append("%s: not tried (%s)" % (name, report["base"]))
            continue
        before = {w.conn: list(w.path) for w in sk.wires.values()}
        fresh = {}                              # connection -> net, of those closed here
        for c in wanted:
            net = conns[c][0]
            if closed[net] + sum(1 for n in fresh.values() if n == net) >= left[net]:
                continue
            # at its net class's width first; the narrowest the router used for the net only if that does not fit
            width, said = _offer(sk, base, c, conns[c], sorted({rules.track_width(net), conns[c][1]}, reverse=True),
                                 name, log)
            notes[net] += said
            if width is not None:
                fresh[c] = net
        if not fresh:
            continue
        moved = {w.conn for w in sk.wires.values() if w.conn not in fresh and before.get(w.conn) != w.path}
        keep, ours, gone, dropped, stuck = _redraw(snapshot, fixed, pad_clearance, name, sk, clusters[name], fresh,
                                                   moved, rules)
        if stuck:
            for net in fresh.values():
                notes[net].append("%s: withdrawn (the drawn copper has %d faults the kernel finds)" % (name, stuck))
            continue
        replaced[name] = (set(keep), ours)
        report.update(closed=sorted(fresh.values()), redrawn=len(gone), dropped=len(dropped),
                      narrow=sorted({t["net"] for t in ours if t["width"] < rules.track_width(t["net"])}))
        for net in fresh.values():
            closed[net] += 1
            notes[net].append("%s: closed" % name)
    tracks = [t for i, t in enumerate(snapshot["tracks"])
              if t["locked"] or t["layer"] not in replaced or i in replaced[t["layer"]][0]]
    for name in replaced:
        tracks += replaced[name][1]
    return tracks, closed, notes, layers


def _same(a, b):
    return len(a) == len(b) and all(abs(p[0] - q[0]) <= SAME_LINE and abs(p[1] - q[1]) <= SAME_LINE for p, q in zip(a, b))


def _through(snapshot, net, pad_clearance, barred, log):
    """Steps 5 to 7 for one open connection of `net`: (tracks, vias, notes, {layer: report}, sites). vias is None
    when no way through a new via is found (sites empty) or the vias were not taken (their sites, to bar); the
    board is then as it was."""
    fixed, problems, ways, clusters = replay.split(snapshot, pad_clearance)
    kernel = Kernel(fixed, copper="all", pad_clearance=pad_clearance)
    rules = kernel.rules
    bench = {}                                  # layer -> (Layer, sketch, the router's connections)
    for name in problems:
        L, _, sk, base, wrong = lay(kernel, name, problems[name], ways[name])
        if wrong:                               # (a via stands on every layer: each must be understood)
            return None, None, ["no new via: %s is %s" % (name, wrong)], {}, []
        bench[name] = (L, sk, base)
    plan = via.plan(snapshot, net, [(name, L, sk) for name, (L, sk, _) in bench.items()], pad_clearance, barred)
    if plan is None:
        return None, None, ["no way through a new via"], {}, []
    vias, stands, legs, at = plan
    where = ", ".join("(%.2f, %.2f)" % tuple(p) for p in at)
    shapes = via.obstacles(snapshot, vias, list(bench), pad_clearance)
    before, pushed, planted = {}, {}, {name: [] for name in bench}
    for name, (L, sk, base) in bench.items():
        was = {sk.wires[wid].conn: line for wid, line in draw(sk)[0].items()}
        for j in range(len(vias)):
            got = remesh.plant(sk, shapes[j][name], stands[j][name])
            if got is None:
                return None, None, ["vias at %s: not taken (no room to stand on %s)" % (where, name)], {}, at
            planted[name].append(got[0])
        now = {sk.wires[wid].conn: line for wid, line in draw(sk)[0].items()}
        pushed[name] = {c for c in was if not _same(was[c], now[c])}
        before[name] = {w.conn: list(w.path) for w in sk.wires.values()}
    said, fresh = [], {name: {} for name in bench}
    laid = [t["width"] for t in snapshot["tracks"] if not t["locked"] and t["net"] == net]
    widths = sorted({rules.track_width(net), min(laid) if laid else rules.track_width(net)}, reverse=True)
    for i, (name, src, dst) in enumerate(legs):
        L, sk, base = bench[name]
        index = {ob.key: k for k, ob in enumerate(L.obstacles)}
        ends = [[planted[name][x]] if isinstance(x, int) else [index[k] for k in x] for x in (src, dst)]
        c = "%s/%s/via/%d" % (net, name, i)
        width, notes = _offer(sk, base, c, (net, widths[0], rules.clearance(net) + board.SURPLUS, ends[0], ends[1]),
                              widths, name, log)
        said += notes
        if width is None:
            return None, None, ["vias at %s: not taken (%s)" % (where, "; ".join(said))], {}, at
        fresh[name][c] = net
    replaced, reports = {}, {}
    fixed = dict(fixed, vias=fixed["vias"] + vias)
    for name, (L, sk, base) in bench.items():
        if not fresh[name] and (sk.overfull() or shortfalls(sk, draw(sk)[0], board.SURPLUS)):
            failed, over, _, bad = settle(sk, base, slack=board.SURPLUS, log=log)      # the via alone made it too full
            if failed or over or bad:
                return None, None, ["vias at %s: not taken (%s; %s: no room round the via)"
                                    % (where, "; ".join(said), name)], {}, at
        moved = pushed[name] | {w.conn for w in sk.wires.values()
                                if w.conn not in fresh[name] and before[name].get(w.conn) != w.path}
        keep, ours, gone, dropped, stuck = _redraw(snapshot, fixed, pad_clearance, name, sk, clusters[name],
                                                   fresh[name], moved, rules, len(vias))
        if stuck:
            return None, None, ["vias at %s: not taken (%s; %s: the drawn copper has %d faults the kernel finds)"
                                % (where, "; ".join(said), name, stuck)], {}, at
        replaced[name] = (set(keep), ours)
        reports[name] = {"closed": bool(fresh[name]), "redrawn": len(gone), "dropped": len(dropped),
                         "narrow": sorted({t["net"] for t in ours if t["width"] < rules.track_width(t["net"])})}
        if fresh[name]:
            said.append("%s: closed" % name)
    tracks = [t for i, t in enumerate(snapshot["tracks"])
              if t["locked"] or t["layer"] not in replaced or i in replaced[t["layer"]][0]]
    for name in replaced:
        tracks += replaced[name][1]
    return tracks, vias, ["vias at %s: closed (%s)" % (where, "; ".join(said))], reports, at


def complete(snapshot, pad_clearance=None, log=None):
    left = dict(snapshot.get("unrouted") or {})
    tracks, closed, notes, layers = _close(snapshot, replay.opens(snapshot, pad_clearance), left, pad_clearance, log)
    now = dict(snapshot, tracks=tracks)
    for net in sorted(left):
        barred = []
        for _ in range(VIA_TRIES * (left[net] - closed[net])):
            if closed[net] == left[net]:
                break
            tracks, vias, said, reports, at = _through(now, net, pad_clearance, barred, log)
            notes[net] += said
            if vias is None:
                if not at:
                    break
                barred += at
                continue
            now = dict(now, tracks=tracks, vias=now["vias"] + vias)
            closed[net] += 1
            for name, r in reports.items():
                mine = layers[name]
                mine["closed"] = sorted(mine["closed"] + ([net] if r["closed"] else []))
                mine["redrawn"] += r["redrawn"]
                mine["dropped"] += r["dropped"]
                mine["narrow"] = sorted(set(mine["narrow"]) | set(r["narrow"]))
    was, are = {id(t) for t in snapshot["tracks"]}, {id(t) for t in now["tracks"]}
    return {"tracks": now["tracks"], "removed": [t for t in snapshot["tracks"] if id(t) not in are],
            "added": [t for t in now["tracks"] if id(t) not in was],
            "vias": now["vias"], "added_vias": now["vias"][len(snapshot["vias"]):],
            "closed": {n: c for n, c in closed.items() if c}, "notes": dict(notes), "layers": layers}

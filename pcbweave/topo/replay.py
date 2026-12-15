"""A routed board as single-layer problems with known answers: what its router's tracks joined on each layer.

    fixed, problems, ways, clusters = split(snapshot, pad_clearance)

`fixed` is the snapshot without the router's own tracks (pads, locked copper and every via stay). `problems` is
{layer: {name: (net, width, clearance, source item keys, target item keys)}}: on that layer the router's tracks
joined these pieces of fixed copper, so a single-layer sketch over `fixed` that joins them again exists. The vias
stay where the router put them, so no layer change is left to decide. `ways` is {layer: {name: [(x, y), ...]}}:
the middle line of the router's own tracks from the connection's source piece to a target piece, which
`follow.follow` turns into the same wire in a sketch. `clusters` is {layer: [(names, track indices)]}: the
connections that stand for one cluster of the router's tracks, and those tracks (indices in the snapshot), so that
a finisher can keep the router's copper for every cluster it does not move.

Per net and layer, the fixed copper falls into pieces (items that touch). The router's tracks join some pieces into
a cluster; a cluster of m pieces gives m - 1 connections: starting from one piece, the piece that the shortest
chain of router tracks reaches next is joined to the pieces before it, along that chain.
A router's track may join three pieces at a tee in open space; here that is two wires from piece to piece, side by
side from the tee on, which need no more room than the tee did (wires of one net may lie on each other). The width
of a connection is the narrowest track of its cluster.
"""
from __future__ import annotations

import collections
import heapq
import math

from ..geometry import Kernel
from ..geometry.items import TRACK
from ..geometry.primitives import core_distance, point_in_polygon

TOUCH = 1e-4          # mm: copper of one net closer than this is joined


def _core_gap(p, q):
    """Distance between two items' cores, of any kinds (core_distance wants a point or a segment first: a polygon
    goes side by side, and one that lies whole inside the other is found by its first corner)."""
    if p.core_kind != "polygon":
        return core_distance(p.core_kind, p.core, q.core_kind, q.core)
    if q.core_kind != "polygon":
        return core_distance(q.core_kind, q.core, p.core_kind, p.core)
    sides = lambda c: zip(c, c[1:] + c[:1])
    return min(min(core_distance("segment", s, "polygon", q.core) for s in sides(list(p.core))),
               core_distance("point", q.core[0], "polygon", p.core))


def _groups(items, layer):
    """Union-find over items of one net that touch on `layer`: {root index: [indices]}."""
    par = list(range(len(items)))

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a
    for a in range(len(items)):
        for c in range(a):
            if _touch(items[a], items[c]):
                par[find(a)] = find(c)
    out = collections.defaultdict(list)
    for a in range(len(items)):
        out[find(a)].append(a)
    return out


def _touch(p, q):
    return p.bbox[0] <= q.bbox[2] + TOUCH and q.bbox[0] <= p.bbox[2] + TOUCH and p.bbox[1] <= q.bbox[3] + TOUCH \
        and q.bbox[1] <= p.bbox[3] + TOUCH and _core_gap(p, q) <= p.radius + q.radius + TOUCH


def _meet(track, other):
    """The point of a track's middle line that is nearest another item's core: where the two join."""
    a, b = track.core
    lines = {"point": [], "segment": [tuple(other.core)], "polygon": list(zip(other.core, list(other.core[1:]) + list(other.core[:1])))}[other.core_kind]
    ends = [other.core] if other.core_kind == "point" else [p for l in lines for p in l]
    dx, dy = b[0] - a[0], b[1] - a[1]
    d2 = dx * dx + dy * dy
    cands = [tuple(a), tuple(b)]
    for px, py in ends:                                         # the other's corners, dropped onto the track
        t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((px - a[0]) * dx + (py - a[1]) * dy) / d2))
        cands.append((a[0] + t * dx, a[1] + t * dy))
    for (cx, cy), (ex, ey) in lines:                            # where the track crosses one of the other's lines
        den = dx * (ey - cy) - dy * (ex - cx)
        if den != 0.0:
            t = ((cx - a[0]) * (ey - cy) - (cy - a[1]) * (ex - cx)) / den
            u = ((cx - a[0]) * dy - (cy - a[1]) * dx) / den
            if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
                cands.append((a[0] + t * dx, a[1] + t * dy))
    return min(cands, key=lambda p: core_distance("point", p, other.core_kind, other.core))


def _onto(item, p):
    """The point of an item's core nearest point p: where a way that comes from the copper beside it at p goes on.
    Copper that touches need not have cores that meet (two tracks with a jog between them shorter than they are
    wide, a track that ends on a pad's rim): the way then steps from the one core to the other by the shortest way,
    inside the copper of the two."""
    if item.core_kind == "point":
        return tuple(item.core)
    if item.core_kind == "polygon" and point_in_polygon(p[0], p[1], item.core):
        return tuple(p)
    core = list(item.core)
    best = None
    for (ax, ay), (bx, by) in zip(core, core[1:] + (core[:1] if item.core_kind == "polygon" else [])):
        dx, dy = bx - ax, by - ay
        d2 = dx * dx + dy * dy
        t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / d2))
        q = (ax + t * dx, ay + t * dy)
        if best is None or math.dist(p, q) < math.dist(p, best):
            best = q
    return best


def _middle(item):
    pts = [item.core] if item.core_kind == "point" else list(item.core)
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def _chain(here, is_loose, adj, piece_of, done):
    """The shortest chain of router tracks from a piece of `done` to any other piece: (that piece, the chain's
    middle line from the middle of that piece's item to the middle of the item of `done` it reaches). Length is
    counted along the tracks."""
    heap = [(0.0, n, i, None, None) for n, i in enumerate(i for i in adj if not is_loose[i] and piece_of[id(here[i])] in done)]
    n = len(heap)                       # a serial number: equal lengths come out in the order they went in
    back = {}
    while heap:
        d, _, i, prev, at = heapq.heappop(heap)
        if i in back:
            continue
        back[i] = prev
        if not is_loose[i]:
            if piece_of[id(here[i])] not in done:
                chain = [i]
                while back[chain[-1]] is not None:
                    chain.append(back[chain[-1]])
                its = [here[j] for j in chain]                  # the new piece's item, tracks, the done piece's item
                pts = [_meet(its[1], its[0])]
                pts.insert(0, _onto(its[0], pts[0]))
                for a, b in zip(its[1:], its[2:]):              # along track a to where b joins it, and onto b
                    pts.append(_meet(a, b))
                    pts.append(_onto(b, pts[-1]))
                # a track may stop at the rim of the copper it joins: the line runs on to the middle of both ends
                return piece_of[id(here[i])], [_middle(its[0])] + pts + [_middle(its[-1])]
            if prev is not None:
                continue
        for j in adj[i]:
            if j not in back and (is_loose[j] or is_loose[i]):
                # along track i from where the chain came onto it (`at`) to where j joins it: of two pieces one
                # track runs over, the nearer comes first
                to = _meet(here[i], here[j]) if is_loose[i] else None
                n += 1
                on = None if not is_loose[j] else _onto(here[j], to) if to else _meet(here[j], here[i])
                heapq.heappush(heap, (d + (math.dist(at, to) if to else 0.0), n, j, i, on))
    return None, None


def split(snapshot, pad_clearance=None):
    full = Kernel(snapshot, copper="all", pad_clearance=pad_clearance)
    b, R = full.board, full.rules
    loose = {k for k, t in enumerate(snapshot["tracks"]) if not t["locked"]}
    fixed = dict(snapshot, tracks=[t for t in snapshot["tracks"] if t["locked"]])
    # the kernel of `fixed` numbers the kept tracks anew: old track index -> new
    renum, n = {}, 0
    for k, t in enumerate(snapshot["tracks"]):
        if t["locked"]:
            renum[k] = n
            n += 1
    by_net = collections.defaultdict(list)
    for it in b.copper:
        if it.net:
            by_net[it.net].append(it)
    problems, ways, clusters = {}, {}, {}
    key = lambda it: (it.key[0], renum[it.key[1]]) if it.kind == TRACK else it.key
    for layer in (l for l in b.layers if b.layer_role[l] == "signal"):
        conns, lines, groups = {}, {}, []
        for net, items in sorted(by_net.items()):
            here = [it for it in items if layer in it.layers]
            is_loose = [it.kind == TRACK and it.key[1] in loose for it in here]
            solid = [it for it, lo in zip(here, is_loose) if not lo]
            pieces = [[solid[i] for i in g] for g in _groups(solid, layer).values()]
            piece_of = {id(it): k for k, p in enumerate(pieces) for it in p}
            for cluster in _groups(here, layer).values():
                ks = sorted({piece_of[id(here[i])] for i in cluster if not is_loose[i]})
                if len(ks) < 2:
                    continue
                # a wire has one width: the narrowest the router used in the cluster (it narrows a track into a
                # fine pad; a wire that narrow is known to fit, a wire of the net's full width is not)
                width = min(2.0 * here[i].radius for i in cluster if is_loose[i])
                adj = {i: [j for j in cluster if j != i and _touch(here[i], here[j])] for i in cluster}
                done, names = [ks[0]], []
                while len(done) < len(ks):
                    k, pts = _chain(here, is_loose, adj, piece_of, set(done))
                    name = "%s/%s/%d" % (net, layer, len(conns))
                    conns[name] = (net, width, R.clearance(net), [key(it) for it in pieces[k]],
                                   [key(it) for d in done for it in pieces[d]])
                    lines[name] = pts
                    names.append(name)
                    done.append(k)
                groups.append((names, sorted(here[i].key[1] for i in cluster if is_loose[i])))
        problems[layer], ways[layer], clusters[layer] = conns, lines, groups
    return fixed, problems, ways, clusters


def parts(snapshot, pad_clearance=None):
    """Each net's copper as the parts that nothing joins: (the kernel's board, {net: [part, ...]}, the item key
    over `split`'s `fixed`). A part is the list of its fixed items (pads, vias, locked tracks); the router's
    tracks join items but are not listed. Nets joined by a plane are left out."""
    full = Kernel(snapshot, copper="all", pad_clearance=pad_clearance)
    b = full.board
    loose = {k for k, t in enumerate(snapshot["tracks"]) if not t["locked"]}
    renum, n = {}, 0
    for k, t in enumerate(snapshot["tracks"]):
        if t["locked"]:
            renum[k] = n
            n += 1
    key = lambda it: (it.key[0], renum[it.key[1]]) if it.kind == TRACK else it.key
    by_net = collections.defaultdict(list)
    for it in b.copper:
        if it.net:
            by_net[it.net].append(it)
    planes = set(snapshot.get("plane_nets", ()))            # joined by their plane, not by tracks
    out = {}
    for net, items in sorted(by_net.items()):
        if net in planes:
            continue
        par = list(range(len(items)))

        def find(a):
            while par[a] != a:
                par[a] = par[par[a]]
                a = par[a]
            return a
        for layer in b.layers:
            here = [k for k, it in enumerate(items) if layer in it.layers]
            for group in _groups([items[k] for k in here], layer).values():
                for i in group[1:]:
                    par[find(here[i])] = find(here[group[0]])
        found = collections.defaultdict(list)
        for k, it in enumerate(items):
            if not (it.kind == TRACK and it.key[1] in loose):
                found[find(k)].append(it)
        out[net] = [p for _, p in sorted(found.items())]
    return full, out, key


def unjoined(snapshot, pad_clearance=None):
    """{net: connections still missing} (its parts less one), for the nets that are not in one part."""
    return {net: len(ps) - 1 for net, ps in parts(snapshot, pad_clearance)[1].items() if len(ps) > 1}


def opens(snapshot, pad_clearance=None):
    """What the router left open, as single-layer connections to try: {layer: {name: (net, width, clearance,
    source item keys, target item keys)}} over the same `fixed` snapshot as `split`.

    A net's copper (the router's tracks with it) falls into parts that nothing joins (`parts`). Where two parts
    both have fixed copper on one layer, a wire on that layer could join them: each part there, in order, to any
    part before it. One open connection may so be offered on several layers; it needs only one. The width is the
    narrowest the router used for the net (the net's own where it laid none)."""
    full, found, key = parts(snapshot, pad_clearance)
    b, R = full.board, full.rules
    layers = [l for l in b.layers if b.layer_role[l] == "signal"]
    out = {l: {} for l in layers}
    used = collections.defaultdict(list)
    for t in snapshot["tracks"]:
        if not t["locked"]:
            used[t["net"]].append(t["width"])
    for net, ps in found.items():
        if len(ps) < 2:
            continue
        width = min(used[net]) if used[net] else R.track_width(net)
        for layer in layers:
            there = [[it for it in p if layer in it.layers] for p in ps]
            there = [p for p in there if p]
            for k in range(1, len(there)):
                out[layer]["%s/%s/open/%d" % (net, layer, k)] = (
                    net, width, R.clearance(net), [key(it) for it in there[k]], [key(it) for d in there[:k] for it in d])
    return out

"""Negotiated-congestion global routing (PathFinder) on the oracle's model.

**One net.** Its terminals (pads and the copper already joining them) are linked by a minimum spanning tree on the
distance between their pads (Prim's algorithm, from the first terminal). Each link is one two-pin connection, routed
by A* from everything the net has reached so far to the next terminal, so a later connection may branch off an
earlier one. A terminal with no place on the routable board (model.py) is a connection with no path.

**What the net takes.** Every limit (model.py: a region of a cell, two neighbouring cells, a wall, a via pair) its
route touches, counted once per net however often the route passes: its track's weight in the track limits, its
via's demand in the limits of every layer the via spans (at most what each holds: the kernel has already found that
the via fits there, the limits only judge what else fits beside it), and one via in each via pair of a via site it
uses. In the
regions right beside its own copper (its exits) a track lies partly on that copper, whose room the free extents do
not count, and may neck down to leave the pad, so there it takes at most what each limit holds (a 0.5 mm track
leaving its own pad through a gap a 0.2 mm track fits fills the gap; it does not overflow it).

**One step's cost**, in mm: its length x the node's price, the dearest of its limits, each (1 + history) x (1 +
present factor x shortfall), where the shortfall is the room the net would need beyond what is left (0 when it fits).
Own copper costs only its length. A layer change costs the via's price, at the dearest of the limits the via takes,
and is allowed only at a via site (or in the net's own plated hole or via). Prices change only between nets, so they
are worked out once per net (vectorised) before its search. A* is guided by the 8-direction distance to the target's
box, which never over-estimates, so each connection gets its cheapest path.

**Negotiation.** Round 1 routes every net. Then each round adds every over-full limit's overflow to its history and
makes sharing dearer (the present factor grows). Walls get history too, so a wall never becomes cheaper than a
congested region; the price of that is that a net which must cross a wall moves along it from round to round (to the
wall cells not yet priced), so the wall cell it finally names is one of several equivalent ones. Each round then
routes again only the nets that use an over-full limit, after taking them off the board. It stops when no limit is
over-full or after MAX_ITERATIONS rounds. Every order is fixed (nets by name, ties by node number), so two runs on one
input give the same answer. A net that must cross a wall keeps a limit over-full, so such a board always runs all
MAX_ITERATIONS rounds.
"""
from __future__ import annotations

import heapq
import math

import numpy as np

from . import settings as K
from .model import WALL

INF = math.inf


class Router:
    """PathFinder over a model.Model. After run(): `usage` {net: {limit: room taken}}, `vias` {net: [cells]},
    `paths` {net: [node lists]}, `length` {net: mm}, `no_path` {net: connections with no path}, `occupancy` and
    `history` (per limit, numpy, the last entry the model's no-limit), `present` (the last present factor),
    `iterations`."""

    def __init__(self, model):
        self.m = model
        self.capacity = np.array(model.limit_cap + [INF])
        self.occupancy = np.zeros(model.n_limits + 1)
        self.history = np.zeros(model.n_limits + 1)
        self.present = K.PRESENT_FACTOR_START
        self.usage, self.vias, self.paths, self.no_path, self.length = {}, {}, {}, {}, {}
        self.iterations = 0
        # the 8-direction distance between two cells: (straight + diagonal steps) as cells
        self._diag_extra = (K.DIAGONAL - 2.0) * model.grid.cell

    # ------------------------------------------------------------------------------------------ the loop

    def run(self):
        nets = self.m.nets
        todo = list(nets)
        for it in range(1, K.MAX_ITERATIONS + 1):
            self.iterations = it
            for net in todo:
                self._rip_up(net)
                self._route(net)
            over = self.overflow_nodes()
            if not over or it == K.MAX_ITERATIONS:
                break
            for limit, amount in over.items():
                self.history[limit] += K.HISTORY_FACTOR * amount
            self.present *= K.PRESENT_FACTOR_GROWTH
            todo = [net for net in nets if any(limit in over for limit in self.usage[net.name])]
        return self

    def overflow_nodes(self):
        """{limit: tracks above capacity} for every over-full limit (PathFinder's over-used resource nodes)."""
        over = self.occupancy[:-1] - self.capacity[:-1]
        idx = np.flatnonzero(over > K.OVERFLOW_EPS)
        return dict(zip(idx.tolist(), over[idx].tolist()))

    def factors(self, need):
        """Cost factor of every limit for a net needing `need` there (a number, or one per limit): (1 + history) x
        (1 + present x shortfall)."""
        short = need - (self.capacity - self.occupancy)
        return (1.0 + self.history) * np.where(short > 0.0, 1.0 + self.present * np.maximum(short, 0.0), 1.0)

    # ------------------------------------------------------------------------------------------ one net

    def _rip_up(self, net):
        used = self.usage.pop(net.name, None)
        if used:
            idx = np.fromiter(used.keys(), dtype=np.int64)
            self.occupancy[idx] -= np.fromiter(used.values(), dtype=float)

    def _route(self, net):
        m = self.m
        sites = m.via_sites[net.via_type]
        node_price = self.factors(net.weight)[m.node_limit_matrix].max(axis=1).tolist()
        # beside its own copper a track lies partly on that copper: there it takes at most what a limit holds
        exits = sorted(net.exits)
        exit_need = np.minimum(net.weight, self.capacity)
        for n, p in zip(exits, self.factors(exit_need)[m.node_limit_matrix[exits]].max(axis=1).tolist()):
            node_price[n] = p
        via_need = np.minimum(net.via_demand, self.capacity)
        site_price = np.maximum(self.factors(via_need)[sites.region_limits].max(axis=1),
                                self.factors(K.VIAS_PER_CONFLICT)[sites.pair_limits].max(axis=1)).tolist()
        usage, vias, paths, failed, length = {}, [], [], net.unplaced, 0.0
        node_limits, capacity = m.node_limits, m.limit_cap

        def take(limits, amount):
            for x in limits:
                if usage.get(x, 0.0) < amount:
                    usage[x] = amount

        tree = set(net.terminals[0]) if net.terminals else set()
        cell_of, layer_of, cols, cell = m.node_cell, m.node_layer, m.cols, m.grid.cell
        for a, b in _spanning_tree(net.points):
            path = self._astar(net, tree, net.terminals[b], node_price, site_price)
            if path is None:
                failed += 1
                continue
            paths.append(path)
            tree.update(path)
            tree.update(net.terminals[b])
            for p, q in zip(path, path[1:]):
                if layer_of[p] != layer_of[q]:
                    c = cell_of[p]
                    if p in net.own and q in net.own:
                        continue          # the net's own plated hole or via
                    vias.append(c)
                    for node in sites.nodes[c].values():
                        for x in node_limits[node]:
                            take((x,), min(net.via_demand, capacity[x]))
                    take(sites.pairs.get(c, ()), K.VIAS_PER_CONFLICT)
                else:
                    (pi, pj), (qi, qj) = divmod(cell_of[p], cols), divmod(cell_of[q], cols)
                    length += cell * (K.DIAGONAL if (pi != qi and pj != qj) else 1.0)
            for node in path:
                if node in net.exits:
                    for x in node_limits[node]:
                        take((x,), min(net.weight, capacity[x]))
                elif node not in net.own:
                    take(node_limits[node], net.weight)
        if usage:
            idx = np.fromiter(usage.keys(), dtype=np.int64)
            self.occupancy[idx] += np.fromiter(usage.values(), dtype=float)
        self.usage[net.name], self.vias[net.name], self.paths[net.name] = usage, vias, paths
        self.length[net.name] = length
        if failed:
            self.no_path[net.name] = failed
        else:
            self.no_path.pop(net.name, None)

    def _astar(self, net, sources, targets, price, site_price):
        """Cheapest path (a node list, source first) from any source node to any target node, or None. price: each
        node's cost factor for this net; site_price: each via site's (index of the net's via type's sites)."""
        m = self.m
        cols, cell = m.cols, m.grid.cell
        adjacent = m.adjacent
        node_cell, node_layer, node_label = m.node_cell, m.node_layer, m.node_label
        own, own_via, exits, layer_ok = net.own, net.own_via, net.exits, net.layer_ok
        sites = m.via_sites[net.via_type]
        site_nodes, site_index = sites.nodes, sites.index
        via_layers, via_cost = net.via_layers, net.via_cost
        diag_extra = self._diag_extra

        cells = [divmod(node_cell[t], cols) for t in targets]
        ti0, ti1 = min(c[0] for c in cells), max(c[0] for c in cells)
        tj0, tj1 = min(c[1] for c in cells), max(c[1] for c in cells)

        def guess(n):
            i, j = divmod(node_cell[n], cols)
            di = ti0 - i if i < ti0 else (i - ti1 if i > ti1 else 0)
            dj = tj0 - j if j < tj0 else (j - tj1 if j > tj1 else 0)
            return (di + dj) * cell + diag_extra * (di if di < dj else dj)

        best, came, heap = {}, {}, []
        push, pop = heapq.heappush, heapq.heappop
        for s in sorted(sources):
            best[s] = 0.0
            push(heap, (guess(s), 0.0, s))

        def reach(nxt, ng, frm):
            if ng < best.get(nxt, INF):
                best[nxt] = ng
                came[nxt] = frm
                push(heap, (ng + guess(nxt), ng, nxt))

        while heap:
            _, g, n = pop(heap)
            if g > best[n]:
                continue
            if n in targets:
                path = [n]
                while n in came:
                    n = came[n]
                    path.append(n)
                path.reverse()
                return path
            n_own = n in own
            # own copper is entered and left only through its exits or a wall
            n_door = n_own or node_label[n] == WALL or n in exits
            for nxt, step in adjacent[n]:
                if nxt in own:
                    if not n_door:
                        continue
                    reach(nxt, g + step, n)
                    continue
                if n_own and node_label[nxt] != WALL and nxt not in exits:
                    continue
                if not layer_ok[node_layer[nxt]]:
                    continue
                reach(nxt, g + step * price[nxt], n)
            layer, c = node_layer[n], node_cell[n]
            if n_own:
                free = own_via.get(c)
                if free and layer in free:
                    for other in free:
                        if other != layer:
                            reach(m.wall(other, c), g, n)
                continue
            here = site_nodes.get(c)
            if here is None or here.get(layer) != n or not layer_ok[layer]:
                continue
            ng = g + via_cost * site_price[site_index[c]]
            for other in via_layers:
                if other != layer and layer_ok[other]:
                    reach(here[other], ng, n)
        return None


def _spanning_tree(points):
    """Prim's minimum spanning tree over terminals, each a list of pad centres; the distance between two terminals is
    that of their closest pads. Returns the links [(a, b)] in the order Prim adds them, from terminal 0 (ties broken
    by terminal index, so the order is fixed)."""
    n = len(points)
    if n < 2:
        return []

    def dist(a, b):
        return min(math.hypot(p[0] - q[0], p[1] - q[1]) for p in points[a] for q in points[b])
    best = {k: (dist(0, k), 0) for k in range(1, n)}
    out = []
    while best:
        k = min(best, key=lambda t: (best[t][0], t))
        out.append((best[k][1], k))
        del best[k]
        for t in best:
            d = dist(k, t)
            if d < best[t][0]:
                best[t] = (d, k)
    return out

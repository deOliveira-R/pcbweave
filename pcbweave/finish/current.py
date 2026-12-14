"""The current paths of a board: pads that carry amperes, joined by copper wide enough for them.

board.toml declares them under [[rules.current_paths]]: a net, the pads between which the current flows, and the
least width of the copper that joins them. A net's class gives the router one width for every connection of the net,
the milliampere taps to chip pins too; a wide class at a 0.5 mm-pitch pin costs the router that connection (measured
in a campaign on the first board: a supply net was open in 18 of 24 runs in its wide class and in 7 of 24 at
signal width, with its current path laid by intents). So a net whose current path the intents lay stays out of the wide class, and this check
is what keeps a thin track from ever being that path: the declared pads must be one piece when only copper of the
net at least `width` wide is counted.

What counts: tracks at least `width` wide, vias (a via is as good as its type; the intent chooses it), pads, and zone
copper inside its outline (copper.py: a zone's fill reaches its own net's copper). Items join by KiCad's rule: on a
shared layer, an anchor of one inside the copper of the other; and two pads whose copper overlaps are one land.

The check runs twice on the same declaration: on the plan, with the pours the intents will make counted as zones
(`zones`), so a path the intents do not lay is a problem before the router is asked; and on the finished board.
"""
from __future__ import annotations

import copy

from ..geometry.kernel import GEOM_EPS
from ..geometry.primitives import core_distance, point_in_polygon
from .copper import Copper, covers
from .widths import WIDTH_TOL


def _with_zones(snapshot, zones):
    if not zones:
        return snapshot
    out = dict(snapshot)
    out["copper_zones"] = list(snapshot["copper_zones"]) + [
        {"name": z["name"], "net": z["net"], "layers": list(z["layers"]), "polygon": copy.deepcopy(z["polygon"])}
        for z in zones]
    return out


def _apart(kind_a, a, kind_b, b):
    """core_distance for any two cores (its first core must be a point or a segment): a polygon goes second, and two
    polygons are apart by the least distance of one's edges to the other."""
    if kind_a != "polygon":
        return core_distance(kind_a, a, kind_b, b)
    if kind_b != "polygon":
        return core_distance(kind_b, b, kind_a, a)
    return min(core_distance("segment", (a[k], a[(k + 1) % len(a)]), "polygon", b) for k in range(len(a)))


def pieces(cu, net, width):
    """The pads of `net` grouped by what copper at least `width` wide joins: a list of sorted lists of pad names
    ("R1.1"; a pad number that several lands of a part share appears once per land)."""
    nodes = []          # (kind, object, layers, anchors)
    for (it, centre), name in zip(cu.pads.get(net, ()), cu.pad_names.get(net, ())):
        nodes.append(("pad", (it, name), set(it.layers), [centre]))
    for t in cu.tracks.get(net, {}).values():
        if t.width >= width - WIDTH_TOL:
            nodes.append(("track", t, {t.layer}, [t.start, t.end]))
    for v in cu.vias.get(net, {}).values():
        nodes.append(("via", v, set(v.layers), [v.at]))
    for (zone_net, layer), polygons in sorted(cu.zones.items()):
        if zone_net == net:
            nodes += [("zone", (layer, poly), {layer}, []) for poly in polygons]
    group = list(range(len(nodes)))

    def root(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    def holds(node, p):
        kind, obj, layers, _ = node
        if kind == "pad":
            return covers(obj[0].core_kind, obj[0].core, obj[0].radius, p)
        if kind == "zone":
            return point_in_polygon(p[0], p[1], obj[1]) and cu.zone_holds(net, obj[0], p)
        return obj.holds(p)

    def lands(a, b):
        """Two pads whose copper overlaps are one land (a power package's tab and the pins that stand on it)."""
        if a[0] != "pad" or b[0] != "pad":
            return False
        x, y = a[1][0], b[1][0]
        return _apart(x.core_kind, x.core, y.core_kind, y.core) - x.radius - y.radius <= GEOM_EPS

    for i, a in enumerate(nodes):
        for j in range(i):
            b = nodes[j]
            if a[2] & b[2] and (any(holds(a, p) for p in b[3]) or any(holds(b, p) for p in a[3]) or lands(a, b)):
                group[root(i)] = root(j)
    out = {}
    for i, node in enumerate(nodes):
        if node[0] == "pad":
            out.setdefault(root(i), []).append(node[1][1])
    return sorted((sorted(g) for g in out.values()), key=lambda g: (-len(g), g))


def check(snapshot, paths, technology=None, zones=()):
    """{"paths": [...], "open": count} for the declared current paths (board.toml [[rules.current_paths]]). Per path:
    {"net", "width", "pads", "joined", "pieces": the declared pads grouped by what wide copper joins (one group when
    joined; a pad the board does not have is a group of its own named "missing")}. zones: zones still to be poured
    (preroutes.json zones), counted as copper."""
    snap = _with_zones(snapshot, zones)
    cu = Copper(snap, technology)
    out = []
    for path in paths:
        wanted = set(path["pads"])
        groups = [sorted(set(g) & wanted) for g in pieces(cu, path["net"], path["width"])]
        groups = [g for g in groups if g]
        missing = sorted(wanted - {name for g in groups for name in g})
        out.append({"net": path["net"], "width": path["width"], "pads": sorted(wanted),
                    "pieces": groups + [["missing " + name] for name in missing],
                    "joined": len(groups) == 1 and not missing})
    return {"paths": out, "open": sum(not p["joined"] for p in out)}


def problems(result):
    """One line per current path that is not one piece of wide copper."""
    return ["current path of %s is not one piece of copper at least %s mm wide: %s"
            % (p["net"], p["width"], " | ".join(", ".join(g) for g in p["pieces"]))
            for p in result["paths"] if not p["joined"]]

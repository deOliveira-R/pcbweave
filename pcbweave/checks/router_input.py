"""The router's own view of the board: does the file we hand it say what our rules say?

A router (Freerouting) reads a Specctra DSN and nothing else. It does not know our technology file, our net classes
or which of our keep-out areas allow tracks. Whatever the DSN says is what it will respect, and when its picture of
the board is stricter than ours it objects to copper we placed ourselves ("pre-existing clearance violations") and
cannot move it, because that copper is fixed. This check reads the DSN (pcbweave.report.dsn) and reports:

1. Rules that differ from the technology: the clearance, track width and via types the router gives each net, against
   what the technology says for the net's class; the layers; the board outline.
2. Keep-out areas that differ from the board's: each DSN area is matched to the snapshot's area of the same shape.
   The router may forbid more than we do (an area that only forbids parts and pads, but which the router takes as
   closed to tracks and vias) or less (a keep-out it does not know).
3. Our locked copper in the router's eyes: every locked via and track must be in the DSN and marked fixed, and none
   may stand closer to a keep-out area or to other copper than the router's clearance. The router keeps its clearance
   around a keep-out area, while our own rules (and KiCad's) ask only that copper stay outside it: copper can be
   legal for us and a violation for the router. The router cannot fix a violation in fixed copper, so each one is an
   error here, and each one is counted the way the router counts them: one per item and per keep-out area per layer.

What is NOT known here: how the router counts internally. Its log gives a total and names five of them, so the count
below is ours, by this method, and can differ from the router's.
"""
from __future__ import annotations

import copy
import math

from .. import snapshot as S
from ..geometry import Kernel
from ..geometry.kernel import GEOM_EPS
from ..geometry.primitives import core_distance, point_polygon_edges
from ..report import dsn as dsn_reader
from ..schemas import technology
from . import finding
from .zone_fill import polygon_area

OWNER = "D"
ABOUT = 'The router reads only its own copy of the board. This compares that copy with our rules and our locked copper.'
NEEDS = ("dsn",)
USES = ()

# mm: two positions (a via, the end of a track, a keep-out's corner) are the same item when they agree this closely
# (chosen: 1 µm; the DSN is written to 0.1 µm and the snapshot to 1 nm, so rounding stays far below it)
MATCH_TOL = 1e-3
# a drawn board outline differs from ours when the areas differ by more than this share (chosen: 0.1 %)
OUTLINE_AREA_TOL = 1e-3
# findings of one code that are listed one by one; the rest are summed in one line (chosen: enough to see the pattern)
LISTED_PER_CODE = 30
DECIMALS = 3


# --------------------------------------------------------------------------------------------------- small helpers

def _bbox(poly):
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


def _same_shape(a, b):
    """Two polygons with the same corners (to MATCH_TOL), whichever corner each starts at."""
    if len(a) != len(b):
        return False
    return all(any(math.hypot(p[0] - q[0], p[1] - q[1]) <= MATCH_TOL for q in b) for p in a) and \
        all(any(math.hypot(p[0] - q[0], p[1] - q[1]) <= MATCH_TOL for q in a) for p in b)


def _blocks(forbids):
    return "tracks" in forbids, "vias" in forbids


def _words(tracks, vias):
    return " and ".join([w for w, on in (("tracks", tracks), ("vias", vias)) if on]) or "neither tracks nor vias"


def _at(p):
    return "(%.2f, %.2f)" % (p[0], p[1])


class Findings:
    """Findings with a cap per code: the first LISTED_PER_CODE are kept, the rest are counted into one line."""

    def __init__(self):
        self.items, self.counts = [], {}

    def add(self, severity, code, message, **where):
        n = self.counts.get(code, 0)
        self.counts[code] = n + 1
        if n < LISTED_PER_CODE:
            self.items.append(finding(severity, code, message, **where))

    def result(self):
        out = list(self.items)
        for code, n in self.counts.items():
            if n > LISTED_PER_CODE:
                out.append(finding("info", code, "%d more findings of this kind are not listed" % (n - LISTED_PER_CODE)))
        return out


# --------------------------------------------------------------------------------------------- 1. rules and layers

def _compare_rules(snapshot, tech, dsn, out):
    layers = tech["stackup"]["copper_layers"]
    if dsn.layer_names() != layers:
        out.add("error", "router_input.layers",
                "the router has layers %s, the technology has %s" % (dsn.layer_names(), layers))
    else:
        roles = {l["name"]: l["role"] for l in snapshot["layers"]}
        for name, kind in dsn.layers:
            plane = roles[name] == "plane"
            if plane != (kind == "power"):
                out.add("warning", "router_input.layer_role",
                        "layer %s is %s here but typed %r for the router" % (name, "a plane" if plane else "a signal layer", kind),
                        layer=name)
    if dsn.boundary:
        mine, theirs = polygon_area([tuple(p) for p in snapshot["outline"]]), polygon_area(dsn.boundary)
        if abs(mine - theirs) > OUTLINE_AREA_TOL * mine:
            out.add("error", "router_input.outline",
                    "the router's board outline covers %.1f mm2, ours %.1f mm2" % (theirs, mine))
    min_clearance = tech["rules"]["min_clearance"]
    if dsn.default_clearance is None:
        out.add("error", "router_input.no_default_clearance",
                "the router's file names no default clearance: how close it may route is unknown, so clearances to "
                "keep-out areas and between copper are judged at 0 mm")
    if dsn.default_clearance is not None and abs(dsn.default_clearance - min_clearance) > GEOM_EPS:
        out.add("warning" if dsn.default_clearance > min_clearance else "error", "router_input.default_clearance",
                "the router's default clearance is %.3g mm, the technology's smallest is %.3g mm"
                % (dsn.default_clearance, min_clearance))
    smd = dsn.clearance_by_type.get("smd_smd")
    if smd is not None and smd < min_clearance - GEOM_EPS:
        out.add("info", "router_input.smd_clearance",
                "the router lets SMD pads of different nets stand %.3g mm apart; the technology's smallest clearance "
                "is %.3g mm" % (smd, min_clearance))
    # the vias the router may place, against the technology's via types
    offered = {round(t["diameter"], DECIMALS) for t in tech["via_types"].values()}
    for name in dsn.via_names:
        d = dsn.via_diameters.get(name)
        if d is None or round(d, DECIMALS) not in offered:
            out.add("error", "router_input.via_unknown",
                    "the router may place via %s (%s mm) but the technology has no via type of that size"
                    % (name, "unknown size" if d is None else "%.3g" % d))
    by_net = dsn.class_of_net()
    groups = {}
    for net, n in snapshot["nets"].items():
        if len(n["pads"]) < 2:
            continue
        groups.setdefault((by_net[net].name if net in by_net else None, n["class"]), []).append(net)
    for (router_class, tech_class), nets in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        t = tech["classes"][tech_class]
        who = "%d nets of class %s" % (len(nets), tech_class)
        if router_class is None:
            out.add("error", "router_input.net_without_class",
                    "%s (%s) are in none of the router's net classes" % (who, ", ".join(nets[:5]) + (", ..." if len(nets) > 5 else "")))
            continue
        rc = next(c for c in dsn.classes if c.name == router_class)
        clearance = rc.clearance if rc.clearance is not None else dsn.default_clearance
        width = rc.width if rc.width is not None else dsn.default_width
        if clearance is not None and abs(clearance - t["clearance"]) > GEOM_EPS:
            out.add("warning" if clearance > t["clearance"] else "error", "router_input.class_clearance",
                    "%s: the router keeps %.3g mm clearance (its class %s), the technology says %.3g mm"
                    % (who, clearance, router_class, t["clearance"]))
        if width is not None and abs(width - t["track_width"]) > GEOM_EPS:
            out.add("error" if width < t["track_width"] else "warning", "router_input.class_width",
                    "%s: the router routes them %.3g mm wide (its class %s), the technology says %.3g mm"
                    % (who, width, router_class, t["track_width"]))
        want = tech["via_types"][t["via_type"]]
        allowed = rc.use_via or dsn.via_names
        sizes = sorted({round(dsn.via_diameters.get(v, 0.0), DECIMALS) for v in allowed})
        if round(want["diameter"], DECIMALS) not in sizes:
            out.add("warning", "router_input.via_type",
                    "%s: the technology gives them the %.3g/%.3g mm via (%s); the router may only add vias of %s mm"
                    % (who, want["diameter"], want["drill"], t["via_type"], ", ".join("%.3g" % s for s in sizes)))
    return by_net


# --------------------------------------------------------------------------------------------- 2. keep-out areas

class KeepoutMap:
    """Each DSN keep-out area matched to the snapshot's area of the same shape (or to the hole it surrounds)."""

    def __init__(self, snapshot, tech, dsn, out):
        self.snapshot, self.tech, self.twin, self.hole = snapshot, tech, {}, {}
        self.layers = dsn.layer_names()
        boxes = [_bbox(z["polygon"]) for z in snapshot["keepouts"]]
        stricter, missing = {}, []
        found = {i: {} for i in range(len(snapshot["keepouts"]))}      # snapshot keepout -> layer -> [dsn keepouts]
        for k in dsn.keepouts:
            if k.circle is not None:
                self._note_hole(k)
                continue
            kb = _bbox(k.polygon)
            for i, z in enumerate(snapshot["keepouts"]):
                if k.layer in z["layers"] and k.owner == z["part"] and \
                        all(abs(a - b) <= MATCH_TOL for a, b in zip(kb, boxes[i])) and \
                        _same_shape(k.polygon, [tuple(p) for p in z["polygon"]]):
                    self.twin[id(k)] = z
                    found[i].setdefault(k.layer, []).append(k)
                    break
            else:
                self._note_hole(k)
                if id(k) not in self.hole:
                    out.add("warning", "router_input.keepout_unknown",
                            "the router has a %s on %s %s that the board has no area for" % (k.kind, k.layer, _at(kb[:2])),
                            layer=k.layer, box=[round(v, DECIMALS) for v in kb], **({"part": k.owner} if k.owner else {}))
        for i, z in enumerate(snapshot["keepouts"]):
            want_t, want_v = _blocks(z["forbids"])
            for layer in z["layers"]:
                got = found[i].get(layer, [])
                got_t, got_v = any(k.blocks_tracks for k in got), any(k.blocks_vias for k in got)
                if (want_t and not got_t) or (want_v and not got_v):
                    missing.append((z, layer, want_t and not got_t, want_v and not got_v))
                if (got_t and not want_t) or (got_v and not want_v):
                    stricter.setdefault(i, []).append((layer, got_t and not want_t, got_v and not want_v))
        for i, items in stricter.items():
            z = snapshot["keepouts"][i]
            layers = [l for l, _, _ in items]
            extra_t, extra_v = any(t for _, t, _ in items), any(v for _, _, v in items)
            out.add("warning", "router_input.keepout_stricter",
                    "%s on %s: the router treats it as closed to %s; the board's own rule forbids only %s there"
                    % (self.describe_area(z), ", ".join(layers), _words(extra_t, extra_v),
                       ", ".join(z["forbids"]) or "nothing"),
                    layer=layers[0], box=[round(v, DECIMALS) for v in _bbox(z["polygon"])],
                    **({"part": z["part"]} if z["part"] else {}))
        for z, layer, no_t, no_v in missing:
            out.add("error", "router_input.keepout_missing",
                    "%s on %s: the board forbids %s but the router's file does not"
                    % (self.describe_area(z), layer, _words(no_t, no_v)),
                    layer=layer, box=[round(v, DECIMALS) for v in _bbox(z["polygon"])],
                    **({"part": z["part"]} if z["part"] else {}))

    def _note_hole(self, k):
        """Remember that a part's keep-out surrounds one of its drilled pads (the keep-out KiCad draws round a hole)."""
        if k.owner is None or k.owner not in self.snapshot["parts"]:
            return
        part = self.snapshot["parts"][k.owner]
        for i, pad in enumerate(part["pads"]):
            if pad["drill"] and S.inside(S.hole_at(part, pad), k.polygon):
                self.hole[id(k)] = (i, pad)
                return

    def describe_area(self, z):
        """Words for a snapshot keep-out area: the strip along the board edge, or its name (if any), part and corner."""
        reach = self.tech["rules"]["router_edge_keepout"] + MATCH_TOL
        outline = [tuple(p) for p in self.snapshot["outline"]]
        if not z["part"] and all(point_polygon_edges(p[0], p[1], outline) <= reach for p in z["polygon"]):
            return "the strip along the board edge (the technology's router_edge_keepout) at %s" % _at(_bbox(z["polygon"])[:2])
        what = ("the keep-out area '%s'" % z["name"]) if z["name"] else "an unnamed keep-out area"
        if z["part"]:
            what += " of part %s" % z["part"]
        return "%s at %s (forbids %s)" % (what, _at(_bbox(z["polygon"])[:2]), ", ".join(z["forbids"]) or "nothing")

    def describe(self, k):
        """Words for a DSN keep-out area, as the item it came from."""
        if id(k) in self.hole:
            i, pad = self.hole[id(k)]
            drill = max(pad["drill"]["size"])
            grown = ""
            if k.circle is not None:
                grown = (", the hole is %.3g mm and KiCad already grows its keep-out to %.3g mm"
                         % (drill, k.circle[1]))
            name = "pad %s" % pad["number"] if pad["number"] else "the unnumbered pad (index %d)" % i
            return "the hole of %s of part %s%s" % (name, k.owner, grown)
        z = self.twin.get(id(k))
        if z is not None:
            return self.describe_area(z)
        return "a keep-out the board does not have"


# -------------------------------------------------------------------------------- 3. locked copper in the router's eyes

def _router_clearance(dsn, by_net, net):
    c = by_net.get(net)
    if c is not None and c.clearance is not None:
        return c.clearance
    return dsn.default_clearance if dsn.default_clearance is not None else 0.0


def _find_via(snapshot, at, net):
    for i, v in enumerate(snapshot["vias"]):
        if v["net"] == net and math.hypot(v["at"][0] - at[0], v["at"][1] - at[1]) <= MATCH_TOL:
            return i
    return None


def _find_track(snapshot, layer, net, a, b):
    for i, t in enumerate(snapshot["tracks"]):
        if t["layer"] != layer or t["net"] != net or "mid" in t:
            continue
        s, e = t["start"], t["end"]
        near = lambda p, q: math.hypot(p[0] - q[0], p[1] - q[1]) <= MATCH_TOL
        if (near(s, a) and near(e, b)) or (near(s, b) and near(e, a)):
            return i
    return None


def _locked_in_file(snapshot, dsn, out):
    """Every locked via and straight track must be in the DSN, fixed and of the same size. Arcs are not compared."""
    arcs = sum(1 for t in snapshot["tracks"] if t["locked"] and "mid" in t)
    if arcs or dsn.unread_wires:
        out.add("warning", "router_input.arcs_not_compared",
                "%d locked arc tracks in the board and %d arc wires in the router's file are not compared or "
                "checked against keep-outs: only straight tracks are" % (arcs, dsn.unread_wires))
    for i, v in enumerate(snapshot["vias"]):
        if not v["locked"]:
            continue
        hit = next((d for d in dsn.vias if d.net == v["net"] and
                    math.hypot(d.at[0] - v["at"][0], d.at[1] - v["at"][1]) <= MATCH_TOL), None)
        where = {"via": i, "at": [round(c, DECIMALS) for c in v["at"]], **({"net": v["net"]} if v["net"] else {})}
        if hit is None:
            out.add("error", "router_input.locked_via_missing",
                    "the locked via %s at %s is not in the router's file" % (v["net"], _at(v["at"])), **where)
        elif not hit.fixed:
            out.add("error", "router_input.locked_not_fixed",
                    "the locked via %s at %s is not marked fixed: the router may move or remove it" % (v["net"], _at(v["at"])),
                    **where)
        elif hit.diameter is not None and abs(hit.diameter - v["diameter"]) > MATCH_TOL:
            out.add("error", "router_input.locked_size",
                    "the locked via %s at %s is %.3g mm here, %.3g mm in the router's file"
                    % (v["net"], _at(v["at"]), v["diameter"], hit.diameter), **where)
    segments = [(w, a, b) for w in dsn.wires for a, b in zip(w.points, w.points[1:])]
    for i, t in enumerate(snapshot["tracks"]):
        if not t["locked"] or "mid" in t:       # an arc is not written as a straight wire: not compared here
            continue
        hit = next((w for w, a, b in segments if w.layer == t["layer"] and w.net == t["net"] and
                    ((math.hypot(a[0] - t["start"][0], a[1] - t["start"][1]) <= MATCH_TOL and
                      math.hypot(b[0] - t["end"][0], b[1] - t["end"][1]) <= MATCH_TOL) or
                     (math.hypot(b[0] - t["start"][0], b[1] - t["start"][1]) <= MATCH_TOL and
                      math.hypot(a[0] - t["end"][0], a[1] - t["end"][1]) <= MATCH_TOL))), None)
        where = {"track": i, "layer": t["layer"], "at": [round(c, DECIMALS) for c in t["start"]],
                 **({"net": t["net"]} if t["net"] else {})}
        if hit is None:
            out.add("error", "router_input.locked_track_missing",
                    "the locked track %s on %s from %s is not in the router's file" % (t["net"], t["layer"], _at(t["start"])),
                    **where)
        elif not hit.fixed:
            out.add("error", "router_input.locked_not_fixed",
                    "the locked track %s on %s from %s is not marked fixed" % (t["net"], t["layer"], _at(t["start"])), **where)
        elif abs(hit.width - t["width"]) > MATCH_TOL:
            out.add("error", "router_input.locked_size",
                    "the locked track %s on %s from %s is %.3g mm wide here, %.3g mm in the router's file"
                    % (t["net"], t["layer"], _at(t["start"]), t["width"], hit.width), **where)


def _keepout_pairs(snapshot, dsn, by_net, kmap, out):
    """Fixed vias and wires closer to a keep-out area than the router's clearance: (pairs, vias, wires, inside)."""
    pairs = inside = 0
    vias = wires = 0
    for v in dsn.vias:
        if not v.fixed or v.diameter is None:
            continue
        need = _router_clearance(dsn, by_net, v.net)
        hits = []
        for k in dsn.keepouts:
            if k.blocks_vias:
                gap = core_distance("point", v.at, "polygon", k.polygon) - v.diameter / 2.0
                if gap < need - GEOM_EPS:
                    hits.append((gap, k))
        if hits:
            vias += 1
            pairs += len(hits)
            inside += sum(1 for g, _ in hits if g < -GEOM_EPS)
            _report(out, snapshot, kmap, "via", v.net, v.at, need, hits, _find_via(snapshot, v.at, v.net), None)
    for w in dsn.wires:
        if not w.fixed:
            continue
        need = _router_clearance(dsn, by_net, w.net)
        hits, first = [], None
        for a, b in zip(w.points, w.points[1:]):
            for k in dsn.keepouts:
                if k.blocks_tracks and k.layer == w.layer:
                    gap = core_distance("segment", (a, b), "polygon", k.polygon) - w.width / 2.0
                    if gap < need - GEOM_EPS:
                        hits.append((gap, k))
                        first = first if first is not None else (a, b)
        if hits:
            wires += 1
            pairs += len(hits)
            inside += sum(1 for g, _ in hits if g < -GEOM_EPS)
            _report(out, snapshot, kmap, "track", w.net, first[0], need, hits, None,
                    _find_track(snapshot, w.layer, w.net, first[0], first[1]), w.layer)
    return pairs, vias, wires, inside


def _report(out, snapshot, kmap, kind, net, at, need, hits, via_index, track_index, layer=None):
    by_area = {}
    for gap, k in hits:
        key = kmap.describe(k)
        by_area.setdefault(key, []).append((gap, k))
    parts = []
    for text, items in by_area.items():
        gap = min(g for g, _ in items)
        layers = sorted({k.layer for _, k in items})
        parts.append("%.3g mm from %s%s" % (max(gap, 0.0), text, "" if layer else
                                            (" (on every layer)" if layers == sorted(kmap.layers) else " (on %s)" % "/".join(layers))))
        if gap < -GEOM_EPS:
            parts[-1] = "inside %s" % text
    where = {"at": [round(at[0], DECIMALS), round(at[1], DECIMALS)]}
    if net:
        where["net"] = net
    if via_index is not None:
        where["via"] = via_index
    if track_index is not None:
        where["track"] = track_index
    if layer:
        where["layer"] = layer
    owner = next((k.owner for _, k in hits if k.owner), None)
    if owner:
        where["part"] = owner
    out.add("error", "router_input.keepout_violation",
            "locked %s %s at %s: %s; the router wants %.3g mm and cannot move fixed copper" % (kind, net or "(no net)", _at(at), "; ".join(parts), need), **where)


def _router_technology(tech, dsn, by_net, snapshot):
    """The technology with every class's clearance as the router has it, to judge locked copper by the router's rules."""
    t = copy.deepcopy(tech)
    default = dsn.default_clearance if dsn.default_clearance is not None else tech["rules"]["min_clearance"]
    seen = {}
    for net, n in snapshot["nets"].items():
        seen.setdefault(n["class"], set()).add(_router_clearance(dsn, by_net, net))
    for name, c in t["classes"].items():
        c["clearance"] = max(seen.get(name, {default}))
    t["rules"]["min_clearance"] = min([default] + [c["clearance"] for c in t["classes"].values()])
    return t


def _copper_pairs(snapshot, tech, dsn, by_net, out):
    """Unordered pairs of locked copper (and pads) of different nets closer than the router's clearance."""
    kernel = Kernel(snapshot, _router_technology(tech, dsn, by_net, snapshot), copper="locked")
    pairs = {}
    for i, v in enumerate(snapshot["vias"]):
        if v["locked"]:
            for x in kernel.existing_via(i).violations:
                if x.rule == "clearance":
                    pairs.setdefault(frozenset((("via", i), x.obstacle)), (x, "via", i, v["net"], v["at"]))
    for i, t in enumerate(snapshot["tracks"]):
        if t["locked"]:
            for x in kernel.existing_track(i).violations:
                if x.rule == "clearance":
                    pairs.setdefault(frozenset((("track", i), x.obstacle)), (x, "track", i, t["net"], t["start"]))
    for x, kind, i, net, at in pairs.values():
        need = kernel.rules.clearance(net)
        out.add("error", "router_input.copper_clearance",
                "locked %s %s at %s is %.3g mm short of the router's %.3g mm clearance to other copper on %s (%s %s)"
                % (kind, net or "(no net)", _at(at), -x.margin, need, x.layer or "its layer", x.obstacle[0],
                   x.obstacle[1]),
                **{kind: i, "at": [round(at[0], DECIMALS), round(at[1], DECIMALS)], **({"net": net} if net else {}),
                   **({"layer": x.layer} if x.layer else {})})
    return len(pairs)


# ------------------------------------------------------------------------------------------------------------- run

def run(snapshot, decisions):
    dsn = dsn_reader.load(decisions["dsn"])
    tech = technology.resolve(snapshot["technology"])
    out = Findings()
    by_net = _compare_rules(snapshot, tech, dsn, out)
    kmap = KeepoutMap(snapshot, tech, dsn, out)
    rules_findings = len(out.items)
    _locked_in_file(snapshot, dsn, out)
    pairs, vias, wires, inside = _keepout_pairs(snapshot, dsn, by_net, kmap, out)
    copper = _copper_pairs(snapshot, tech, dsn, by_net, out)
    findings = out.result()
    errors = sum(1 for f in findings if f["severity"] == "error")
    return {"status": "fail" if errors else "pass",
            "summary": ("%d fixed vias and %d fixed wires break the router's clearance to keep-out areas (%d pairs, as "
                        "counted here) and %d pairs of locked copper are too close; %d rule or area differences"
                        % (vias, wires, pairs, copper, rules_findings)),
            "metrics": {"router_violation_pairs": pairs + copper, "router_keepout_pairs": pairs,
                        "router_copper_pairs": copper, "router_pairs_inside_keepout": inside,
                        "router_violating_vias": vias, "router_violating_wires": wires,
                        "rule_differences": rules_findings},
            "findings": findings}

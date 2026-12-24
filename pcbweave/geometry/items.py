"""The board as the geometry kernel sees it: rules from the technology, and every obstacle as a core grown by a radius.

Read once from a snapshot (docs/CONTRACTS.md section 3) and its technology (section 4). Nothing here knows any board:
the numbers come from the technology file, and the few of this module's own are named below with their origin.

Which items count:
- copper: pads (on the layers their `layers` list names, never their part's face), tracks, vias, and what is drawn on copper
  layers (text, logos: the snapshot's `drawings`);
- holes: drilled pads (plated or not) and vias, on every layer the hole passes;
- keep-outs: KiCad rule areas, with what each forbids;
- the board edge: the outline and the cut-outs, as segments;
- solder paste openings (used only by the planning rules: a via must not sit in paste).
Copper zones (pours and planes) are NOT obstacles: KiCad refills them around new copper, so they never make a via or
a track illegal. The snapshot holds only their outlines, not the fill.
"""
from __future__ import annotations

import math

from .. import snapshot as S
from ..schemas import technology as T
from .primitives import arc_points, core_distance, point_in_polygon

# mm: a track arc is cut into chords that stay this close to the true arc (chosen: 1 µm, the order of KiCad's own
# 1 nm unit times the rounding of a flattened arc; far below any clearance)
ARC_MAX_ERROR = 1e-3
# mm: how far the pieces that KiCad gives for a round outline (a pad of a free shape, the board's edge) may lie inside the
# true one: its maximum error, 5 µm unless a board changes it (a snapshot does not say). Temporary: a snapshot with arcs as
# arcs would need none of it, and until then the straight sides are kept so much further off too
OUTLINE_ERROR = 5e-3
# mm: a rounded-rectangle pad's straight edge ends at an outline vertex lying on the pad's side; that vertex is found
# within this distance of the side (chosen: 5 times the 2 nm rounding of a turned outline, schemas.FRAME_TOL)
OUTLINE_SIDE_TOL = 1e-5
# mm: KiCad's unit. Copper is written in whole units, so each end of a track moves by up to half a unit each way
UNIT = 1e-6
# mm: how much nearer than a rule asks KiCad's own check lets copper stand (its DRC epsilon; asked of KiCad 10 with a
# made-up board, rule by rule: clearance, hole clearance, hole to hole, the edge, a via at a keep-out)
DRC_EPSILON = 5e-4
# mm: what is asked on top where KiCad lets nothing pass (copper at another net's solder-mask opening, a track at a
# keep-out: no air is an error or not by its rounding, one unit never is). So every rule here asks for a distance that
# copper may fall short of by DRC_EPSILON
STRICT = DRC_EPSILON + UNIT
# Rule sets (see Rules): "drc" is exactly what KiCad's DRC checks; "plan" adds what our own steps promise on top
RULE_SETS = ("drc", "plan")
REACH = 2 * OUTLINE_ERROR      # mm: a pad that lies in a mask opening by no more only touches it (each of the two outlines may be off by one)
EXACT_SHAPES = ("circle", "oval", "roundrect", "rect")   # pad shapes known from their size; of any other, the outline
COPPER_SETS = ("all", "locked")     # which tracks and vias are obstacles: every one, or only locked (fixed) copper
# copper item kinds
PAD, TRACK, VIA, DRAWING = "pad", "track", "via", "drawing"
SURFACE_KINDS = ("smd", "connector")   # pad kinds whose copper is on one face only (no hole)
DEFAULT_CLASS = "Default"   # the class of every net no rule names (KiCad's name; docs/CONTRACTS.md, board.toml [rules])


def pad_clearances(board):
    """{part: clearance}: board.toml's [[rules.pad_clearance]] (a loaded board.toml, or None for none), the Rules'
    and Kernel's `pad_clearance`."""
    return {r["part"]: r["clearance"] for r in (board or {}).get("rules", {}).get("pad_clearance", [])}


class Rules:
    """The clearances in force, from the technology (resolved) and the snapshot's net classes.

    rule_set "drc": copper clearance (per net class, never below rules.min_clearance), hole clearance, hole to hole,
    copper to board edge (rules.copper_edge_clearance) and keep-outs: what KiCad's DRC checks.
    rule_set "plan": the same, and what our steps promise beyond KiCad: every copper clearance is rules.router_slack
    larger (the router does not use an exact fit, and reports copper standing exactly one clearance apart), copper
    keeps rules.router_edge_keepout from the edge (the strip given to the router), and a via whose type is not allowed in pads (`in_pad` false) touches no
    surface pad's copper (of any net) and no paste opening.

    pad_clearance: {part reference: clearance} for a part whose pads need more room from tracks than the class gives
    (board.toml [[rules.pad_clearance]]; on the boards so far it is implemented by a .kicad_dru rule between that
    part's pads and tracks of other nets, so it applies to tracks only, as KiCad applies it).

    outer: `Board`'s."""

    def __init__(self, tech, nets, rule_set="drc", pad_clearance=None, outer=False):
        if rule_set not in RULE_SETS:
            raise ValueError("rule_set must be one of %s" % (RULE_SETS,))
        self.tech, self.rule_set = tech, rule_set
        self.plan = rule_set == "plan"
        r = tech["rules"]
        self.slack = r["router_slack"] if self.plan else 0.0
        self.min_clearance = r["min_clearance"]
        self.min_track_width = r["min_track_width"]
        self.hole_clearance = r["min_hole_clearance"]
        self.hole_to_hole = r["min_hole_to_hole"]
        self.edge = (max(r["copper_edge_clearance"], r["router_edge_keepout"]) if self.plan else r["copper_edge_clearance"]) \
            + (OUTLINE_ERROR if outer else 0.0)
        self.classes = tech["classes"]
        if DEFAULT_CLASS not in self.classes:
            raise ValueError("technology %s has no %r net class" % (tech.get("name"), DEFAULT_CLASS))
        self.default_class = DEFAULT_CLASS
        self.class_of = {name: n["class"] for name, n in nets.items()}
        self.pad_clearance = dict(pad_clearance or {})
        self.max_clearance = max([self.min_clearance] + [c["clearance"] for c in self.classes.values()]
                                 + list(self.pad_clearance.values())) + self.slack
        # the farthest any rule reaches beyond two items' copper: bounds every index search
        self.reach = max(self.max_clearance, self.hole_clearance, self.hole_to_hole, self.edge)

    def net_class(self, net):
        """The class of a net; a pad without a net, or a net the snapshot does not list, is in the default class."""
        return self.class_of.get(net, self.default_class)

    def class_clearance(self, net_class):
        """The copper clearance of a net class under this rule set."""
        return max(self.classes[net_class]["clearance"], self.min_clearance) + self.slack

    def clearance(self, net):
        return self.class_clearance(self.net_class(net))

    def track_width(self, net):
        return self.classes[self.net_class(net)]["track_width"]

    def tree(self, net):
        """The shape the net's copper may have (`schemas.technology`: TREE_FREE where its class does not say)."""
        return self.classes[self.net_class(net)].get("tree", T.TREE_FREE)

    def via_type(self, via_type):
        return self.tech["via_types"][via_type]

    def holes_apart(self, ring):
        """The copper clearance at which the hole of a via with this ring of copper round it is far enough from the hole of any via
        of the technology (0 or less: the holes ask nothing on top)."""
        return self.hole_to_hole - ring - min((v["diameter"] - v["drill"]) / 2.0 for v in self.tech["via_types"].values())

    def widen(self, room):
        """A pad's mask opening reaches `room` beyond its copper: the searches look that far."""
        self.max_clearance = max(self.max_clearance, room)
        self.reach = max(self.reach, room)

    def pair(self, a, b):
        """Copper clearance between two items of different nets with clearances a and b: the larger one."""
        return a if a > b else b


NO_OPENING = {}        # an item with no solder-mask opening (every item but a pad under one)


class Item:
    """One obstacle: `kind` (pad, track, via, drawing, hole, keepout, edge, paste), `key` (its identity: ("pad", (ref, i)),
    ("track", k), ("via", k), ...), `net`, `layers` (frozenset), the core (`core_kind`: point, segment, polygon) and
    its `radius`, `clearance` (its net class's; a hole's: what other nets' copper keeps from it), `track_clearance` (against tracks: raised by pad_clearance),
    `opening` ({layer: how far a pad's solder-mask opening reaches beyond its copper, and what is asked on top
    (STRICT, or the plan's slack)}: other nets' copper stays out),
    `bbox` (core box grown by the radius), `info` (pad kind for pads, forbids for keep-outs, else None) and `traced`
    (a pad of a free shape: its core is the outline KiCad gives, which lies up to KiCad's maximum error inside it)."""
    __slots__ = ("kind", "key", "net", "layers", "core_kind", "core", "radius", "clearance", "track_clearance", "bbox",
                 "info", "opening", "traced")

    def __init__(self, kind, key, net, layers, core_kind, core, radius, clearance=0.0, track_clearance=None, info=None,
                 opening=None, traced=False):
        self.kind, self.key, self.net, self.layers = kind, key, net, frozenset(layers)
        self.core_kind, self.core, self.radius = core_kind, core, radius
        self.clearance = clearance
        self.track_clearance = clearance if track_clearance is None else track_clearance
        self.info, self.traced = info, traced
        self.opening = opening or NO_OPENING
        pts = [core] if core_kind == "point" else list(core)
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        self.bbox = (min(xs) - radius, min(ys) - radius, max(xs) + radius, max(ys) + radius)

    def against(self, layer, via=False):
        """The room this item needs on a layer from another net's track (or via): its clearance, and for a pad no
        less than its mask opening there."""
        own = self.clearance if via else self.track_clearance
        mask = self.opening.get(layer, 0.0)
        return own if own > mask else mask

    def __repr__(self):
        return "Item(%s %s net=%s)" % (self.kind, self.key, self.net)


def _pad_frame(cx, cy, angle):
    """A function putting a point of the pad's own frame (u along its size[0], v along size[1]) on the board."""
    return lambda u, v: S.local_to_board((u, v), cx, cy, angle, "F")


def corner_radius(pad):
    """A rounded-rectangle pad's corner radius, read from its outline (the snapshot stores the shape, not the ratio):
    each straight side ends at a vertex lying on that side, so radius = half height - the largest |v| of the vertices
    on the side u = +-w/2."""
    hw, hh = pad["size"][0] / 2.0, pad["size"][1] / 2.0
    vs = []
    for p in pad["outline"]:
        u, v = S.board_to_local(p, pad["at"][0], pad["at"][1], pad["rotation"], "F")
        if abs(abs(u) - hw) <= OUTLINE_SIDE_TOL:
            vs.append(abs(v))
    if not vs:
        raise ValueError("rounded-rectangle pad %s: no outline vertex on its side" % pad["number"])
    return min(max(hh - max(vs), 0.0), hw, hh)


def pad_core(part, pad):
    """(core kind, core, radius) of a pad's copper on the board, exact for circle, oval, rect and roundrect (from
    their size), and from the outline polygon for every other shape."""
    w, h = pad["size"]
    cx, cy = pad["x"], pad["y"]
    put = _pad_frame(cx, cy, S.pad_angle(part, pad))
    shape = pad["shape"]
    if shape == "circle":
        return "point", (cx, cy), w / 2.0
    if shape in ("oval", "roundrect"):
        r = min(w, h) / 2.0 if shape == "oval" else corner_radius(pad)
        hw, hh = w / 2.0 - r, h / 2.0 - r
        if hw <= 0.0 and hh <= 0.0:
            return "point", (cx, cy), r
        if hh <= 0.0:
            return "segment", (put(-hw, 0.0), put(hw, 0.0)), r
        if hw <= 0.0:
            return "segment", (put(0.0, -hh), put(0.0, hh)), r
        return "polygon", [put(-hw, -hh), put(hw, -hh), put(hw, hh), put(-hw, hh)], r
    if shape == "rect":
        hw, hh = w / 2.0, h / 2.0
        return "polygon", [put(-hw, -hh), put(hw, -hh), put(hw, hh), put(-hw, hh)], 0.0
    return "polygon", [tuple(p) for p in S.pad_outline(part, pad)], 0.0


def hole_core(part, pad):
    """(core kind, core, radius) of a pad's drilled hole."""
    w, h = pad["drill"]["size"]
    cx, cy = S.hole_at(part, pad)
    if pad["drill"]["shape"] == "circle" or w == h:
        return "point", (cx, cy), min(w, h) / 2.0
    put = _pad_frame(cx, cy, S.pad_angle(part, pad))
    r = min(w, h) / 2.0
    if w > h:
        return "segment", (put(-(w / 2.0 - r), 0.0), put(w / 2.0 - r, 0.0)), r
    return "segment", (put(0.0, -(h / 2.0 - r)), put(0.0, h / 2.0 - r)), r


def _reaches_into(it, polygon):
    """Does a pad's shape reach into this polygon, further than REACH?"""
    c = [it.core] if it.core_kind == "point" else list(it.core)
    if it.core_kind == "polygon":           # (its corners drawn in towards its middle by REACH: one that only touches lies clear)
        mx, my = sum(p[0] for p in c) / len(c), sum(p[1] for p in c) / len(c)
        c = [(x + (mx - x) * REACH / d, y + (my - y) * REACH / d) for x, y in c if (d := math.dist((x, y), (mx, my))) > REACH]
        if point_in_polygon(*polygon[0], c):
            return True
    sides = [(c[0], c[0])] if len(c) == 1 else [tuple(c)] if len(c) == 2 else list(zip(c, c[1:] + c[:1]))
    least = max(it.radius - REACH, 0.0)
    return any(core_distance("segment", s, "polygon", polygon) <= least for s in sides)


def track_pieces(track):
    """A track as straight pieces [(a, b), ...]: one for a line, chords for an arc (ARC_MAX_ERROR)."""
    if "mid" in track:
        pts = arc_points(track["start"], track["mid"], track["end"], ARC_MAX_ERROR)
        return list(zip(pts, pts[1:]))
    return [(tuple(track["start"]), tuple(track["end"]))]


class Board:
    """Every obstacle of a snapshot, as Items, and the rules. copper: "all" (every track and via, e.g. a routed board
    judged as it stands) or "locked" (only locked copper: what a step treats as fixed, CONTRACTS section 3).
    outer: what is known only as straight pieces, which may lie inside the true shape, is taken so much larger: a pad of a
    free shape and the board's edge (OUTLINE_ERROR), an arc of a track (ARC_MAX_ERROR). For what plans new copper, which
    then keeps the rule from the true shape; copper that is there is judged without."""

    def __init__(self, snapshot, technology=None, copper="all", rule_set="drc", pad_clearance=None, outer=False):
        if copper not in COPPER_SETS:
            raise ValueError("copper must be one of %s" % (COPPER_SETS,))
        self.snapshot = snapshot
        self.tech = technology or T.resolve(snapshot["technology"])
        self.rules = Rules(self.tech, snapshot["nets"], rule_set, pad_clearance, outer)
        self.layers = S.layer_names(snapshot)
        self.layer_role = {l["name"]: l["role"] for l in snapshot["layers"]}
        all_layers = frozenset(self.layers)
        R = self.rules
        self.copper, self.holes, self.keepouts, self.edges, self.paste = [], [], [], [], []
        self.pad_items = {}            # (ref, index) -> the pad's copper Item
        for ref, part in snapshot["parts"].items():
            extra = R.pad_clearance.get(ref, 0.0)
            for i, pad in enumerate(part["pads"]):
                key = (PAD, (ref, i))
                # KiCad takes a pad's own clearance in place of its class's; here it never makes the clearance smaller
                own = pad["clearance"] + R.slack if "clearance" in pad else 0.0
                R.widen(own)
                if pad["layers"]:
                    kind, core, r = pad_core(part, pad)
                    traced = pad["shape"] not in EXACT_SHAPES
                    cl = max(R.clearance(pad["net"]), own)
                    opening = {l: o + max(STRICT, R.slack) for l, o in pad.get("mask_opening", {}).items() if o > 0.0}
                    R.widen(max(opening.values(), default=0.0))
                    it = Item(PAD, key, pad["net"], pad["layers"], kind, core, r + OUTLINE_ERROR * (outer and traced), cl, max(cl, extra),
                              info=pad["kind"], opening=opening, traced=traced)
                    self.copper.append(it)
                    self.pad_items[(ref, i)] = it
                if pad["drill"]:
                    kind, core, r = hole_core(part, pad)
                    # (round copper the pad's own clearance counts from the copper; an unplated hole has none)
                    self.holes.append(Item("hole", key, pad["net"], all_layers, kind, core, r,
                                           max(R.hole_clearance, 0.0 if pad["layers"] else own), info=pad["kind"]))
            face_layer = self.layers[0] if part["face"] == "F" else self.layers[-1]
            for j, poly in enumerate(part["paste"]):
                self.paste.append(Item("paste", ("paste", (ref, j)), None, [face_layer], "polygon",
                                       [tuple(S.to_board(part, p)) for p in poly], 0.0))
        for k, t in enumerate(snapshot["tracks"]):
            if copper == "locked" and not t["locked"]:
                continue
            cl, r = R.clearance(t["net"]), t["width"] / 2.0 + ARC_MAX_ERROR * (outer and "mid" in t)
            for a, b in track_pieces(t):
                self.copper.append(Item(TRACK, (TRACK, k), t["net"], [t["layer"]], "segment", (a, b), r, cl))
        for k, v in enumerate(snapshot["vias"]):
            if copper == "locked" and not v["locked"]:
                continue
            at = tuple(v["at"])
            span = S.via_span(snapshot, v)
            self.copper.append(Item(VIA, (VIA, k), v["net"], span, "point", at, v["diameter"] / 2.0,
                                    R.clearance(v["net"])))
            self.holes.append(Item("hole", (VIA, k), v["net"], span, "point", at, v["drill"] / 2.0,
                                   R.hole_clearance, info="via"))
        for k, d in enumerate(snapshot.get("drawings", ())):       # (none in a snapshot from before December 2026)
            if d["net_tie"]:
                # Copper of several nets at once, which an Item cannot say: KiCad lets the tracks of all of them cross it. Its pads,
                # which it lies between, keep the others away. TEMPORARY: a tie so long that a track fits between its pads needs
                # an Item of several nets, in both engines.
                continue
            self.copper.append(Item(DRAWING, (DRAWING, k), d["net"], d["layers"], "polygon", [tuple(p) for p in d["polygon"]], 0.0,
                                    R.clearance(d["net"])))
        for k, z in enumerate(snapshot["keepouts"]):
            self.keepouts.append(Item("keepout", ("keepout", k), None, z["layers"], "polygon",
                                      [tuple(p) for p in z["polygon"]], 0.0, info=frozenset(z["forbids"])))
        # KiCad lets a drawn opening of the mask expose copper of one net. Where no pad reaches into it that is a pour's, or none:
        # closed to tracks and vias. TEMPORARY: one that pads reach into should be closed to every net but theirs, and closes
        # nothing, as an obstacle here is closed to all or is copper of one net (docs/ROUTER_NOTES.md, item 20).
        for k, z in enumerate(snapshot.get("mask_openings", ())):
            it = Item("keepout", ("mask_opening", k), None, z["layers"], "polygon", [tuple(p) for p in z["polygon"]], 0.0,
                      info=frozenset(("tracks", "vias")))
            if not any(p.layers & it.layers and _reaches_into(p, it.core) for p in self.pad_items.values()):
                self.keepouts.append(it)
        self.outline = [tuple(p) for p in snapshot["outline"]]
        self.cutouts = [[tuple(p) for p in c] for c in snapshot["cutouts"]]
        for k, poly in enumerate([self.outline] + self.cutouts):
            for a, b in zip(poly, poly[1:] + poly[:1]):
                self.edges.append(Item("edge", ("edge", k), None, all_layers, "segment", (a, b), 0.0))
        xs = [p[0] for p in self.outline]
        ys = [p[1] for p in self.outline]
        self.extent = (min(xs), min(ys), max(xs), max(ys))

    def via_geometry(self, via_type):
        """(radius, hole radius, layers spanned, allowed in pads) of a technology via type."""
        t = self.rules.via_type(via_type)
        return t["diameter"] / 2.0, t["drill"] / 2.0, S.via_span(self.snapshot, t["layers"]), t["in_pad"]

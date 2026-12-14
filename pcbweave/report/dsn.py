"""Read a Specctra DSN file: the board as the router is given it.

KiCad writes a DSN to hand a board to an autorouter (Freerouting). The router knows nothing else about the board, so
what is in this file is what it will respect, whatever our own rules say. This module reads the parts of it that the
router-input check compares with the snapshot and the technology: layers, keep-out areas, the default rule, the net
classes with their rules and allowed via types, the via shapes, and the copper already placed (fixed wires and vias).

Everything is returned in the snapshot's frame: millimetres, x to the right, y DOWN (docs/CONTRACTS.md section 1).
A DSN has y UP, so every y is negated; the origin is the board's own (the snapshot's outline starts at the same numbers,
see the test that reads both).

Standard library only. The grammar is the Specctra "s-expression": words, numbers, "quoted strings" and brackets.
"""
from __future__ import annotations

import math
import re

# mm per DSN length unit, by the `(unit ...)` word of the file
MM_PER_UNIT = {"um": 0.001, "mm": 1.0, "cm": 10.0, "mil": 0.0254, "inch": 25.4}
# the one unit the file is read in when it names none: Specctra's own default (the specification says mil)
DEFAULT_UNIT = "mil"
# Keep-out kinds of Specctra and what each blocks, as (tracks, vias)
KEEPOUT_BLOCKS = {"keepout": (True, True), "wire_keepout": (True, False), "via_keepout": (False, True)}
# a circle drawn as a polygon has this many sides (chosen: a keep-out circle is a hole or a window; 0.1 mm of
# error on a 2.5 mm circle at 64 sides is 0.001 mm)
CIRCLE_SIDES = 64
ALL_LAYERS = ("pcb", "signal")   # the Specctra words for "every layer" in a keep-out
BACK = "back"       # the side word of a part placed on the back face


class DsnError(ValueError):
    pass


# a lone quote mark right before a closing bracket is the file's own `(string_quote ")` declaration, a word
TOKEN = re.compile(r'\s*(?:(?P<open>\()|(?P<close>\))|(?P<word>"(?=\)))|"(?P<quoted>[^"]*)"|(?P<word2>[^\s()"]+))')


def tokens(text):
    pos = 0
    n = len(text)
    while pos < n:
        m = TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip():
                raise DsnError("cannot read the DSN near character %d" % pos)
            return
        pos = m.end()
        if m.group("open"):
            yield "("
        elif m.group("close"):
            yield ")"
        elif m.group("quoted") is not None:
            yield ("str", m.group("quoted"))
        else:
            yield m.group("word") or m.group("word2")


def parse_tree(text):
    """The file as nested lists: a bracket is a list whose first item is its word. Quoted strings stay strings;
    words stay strings too (a number is read by the caller that expects one)."""
    stack = [[]]
    for t in tokens(text):
        if t == "(":
            stack.append([])
        elif t == ")":
            if len(stack) < 2:
                raise DsnError("a closing bracket with no opening one")
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(t[1] if isinstance(t, tuple) else t)
    if len(stack) != 1 or len(stack[0]) != 1:
        raise DsnError("the DSN does not hold exactly one top-level bracket")
    return stack[0][0]


def kids(node, word):
    """The child brackets of `node` whose word is `word`."""
    return [c for c in node if isinstance(c, list) and c and c[0] == word]


def kid(node, word):
    found = kids(node, word)
    return found[0] if found else None


def atoms(node):
    """The children that are not brackets (words, numbers, strings)."""
    return [c for c in node if not isinstance(c, list)]


class Keepout:
    """A keep-out area on one layer: kind (keepout / wire_keepout / via_keepout), layer, polygon (mm), owner (the
    placed part's reference, or None for the board's own), `circle` ((centre, diameter) in mm when the file drew it as
    a circle, else None: the keep-out KiCad puts around a drilled hole) and whether it blocks tracks and vias."""
    __slots__ = ("kind", "layer", "polygon", "owner", "circle", "blocks_tracks", "blocks_vias")

    def __init__(self, kind, layer, polygon, owner=None, circle=None):
        self.kind, self.layer, self.polygon, self.owner, self.circle = kind, layer, polygon, owner, circle
        self.blocks_tracks, self.blocks_vias = KEEPOUT_BLOCKS[kind]


class Wire:
    __slots__ = ("net", "layer", "width", "points", "fixed")

    def __init__(self, net, layer, width, points, fixed):
        self.net, self.layer, self.width, self.points, self.fixed = net, layer, width, points, fixed


class Via:
    __slots__ = ("name", "at", "net", "fixed", "diameter")

    def __init__(self, name, at, net, fixed, diameter):
        self.name, self.at, self.net, self.fixed, self.diameter = name, at, net, fixed, diameter


class NetClass:
    """A net class: name, nets, the via names its circuit may use, and its rule (width, clearance in mm)."""
    __slots__ = ("name", "nets", "use_via", "width", "clearance")

    def __init__(self, name, nets, use_via, width, clearance):
        self.name, self.nets, self.use_via, self.width, self.clearance = name, nets, use_via, width, clearance


class Dsn:
    """What the router is given. Lengths in mm, board frame."""

    def __init__(self, tree):
        if not tree or tree[0] != "pcb":
            raise DsnError("not a Specctra DSN: it does not start with (pcb ...)")
        unit = kid(tree, "unit")
        self.unit = unit[1] if unit and len(unit) > 1 else DEFAULT_UNIT
        if self.unit not in MM_PER_UNIT:
            raise DsnError("unknown length unit %r" % self.unit)
        self.scale = MM_PER_UNIT[self.unit]
        structure = kid(tree, "structure") or []
        self.layers = [(l[1], (kid(l, "type") or [None, None])[1]) for l in kids(structure, "layer")]
        self.boundary = self._polygon_of(kid(structure, "boundary"))
        rule = kid(structure, "rule")
        self.default_width, self.default_clearance, self.clearance_by_type = self._rule(rule)
        self.via_names = list((kid(structure, "via") or [])[1:])
        self.via_diameters = {}
        library = kid(tree, "library") or []
        for ps in kids(library, "padstack"):
            circles = [s for s in kids(ps, "shape") if s[1] and isinstance(s[1], list) and s[1][0] == "circle"]
            if circles:
                self.via_diameters[ps[1]] = max(float(c[1][2]) for c in circles) * self.scale
        self.keepouts = [Keepout(k, layer, poly, None, circle) for k, layer, poly, circle in self._keepouts_of(structure)]
        self.classes = []
        network = kid(tree, "network") or []
        for c in kids(network, "class"):
            circuit = kid(c, "circuit")
            use = [x for x in (kid(circuit, "use_via") or [])[1:]] if circuit else []
            width, clearance, _ = self._rule(kid(c, "rule"))
            nets = [a for a in atoms(c)[2:]]
            self.classes.append(NetClass(c[1], nets, use, width, clearance))
        wiring = kid(tree, "wiring") or []
        self.wires, self.vias = [], []
        self.unread_wires = 0       # wires that are not straight paths (arcs): not read, counted
        for w in kids(wiring, "wire"):
            path = kid(w, "path")
            if path is None:
                self.unread_wires += 1
                continue
            nums = [float(x) for x in path[3:]]
            pts = [self._pt(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
            net = (kid(w, "net") or [None, None])[1]
            self.wires.append(Wire(net, path[1], float(path[2]) * self.scale, pts, self._is_fixed(w)))
        for v in kids(wiring, "via"):
            net = (kid(v, "net") or [None, None])[1]
            self.vias.append(Via(v[1], self._pt(float(v[2]), float(v[3])), net, self._is_fixed(v),
                                 self.via_diameters.get(v[1])))
        self.keepouts += self._part_keepouts(tree, library)
        names = self.layer_names()
        self.keepouts = [Keepout(k.kind, name, k.polygon, k.owner, k.circle) for k in self.keepouts
                         for name in (names if k.layer in ALL_LAYERS else [k.layer])]

    # ------------------------------------------------------------------------------------------------- helpers

    def _pt(self, x, y):
        return (x * self.scale, -y * self.scale)

    def _length(self, text):
        return float(text) * self.scale

    @staticmethod
    def _is_fixed(node):
        t = kid(node, "type")
        return bool(t) and t[1] == "fix"

    def _rule(self, rule):
        """(width, clearance, {type: clearance}) of a (rule ...) bracket, each None when it names none."""
        width = clearance = None
        by_type = {}
        for r in kids(rule or [], "width"):
            width = self._length(r[1])
        for r in kids(rule or [], "clearance"):
            t = kid(r, "type")
            if t:
                by_type[t[1]] = self._length(r[1])
            else:
                clearance = self._length(r[1])
        return width, clearance, by_type

    def _polygon_of(self, node):
        """The polygon of a (boundary (path ...)) or (polygon ...) bracket, in mm, board frame."""
        if node is None:
            return []
        shape = node if node[0] in ("path", "polygon") else next((c for c in node if isinstance(c, list)), None)
        if shape is None:
            return []
        nums = [float(x) for x in shape[3:]]
        pts = [self._pt(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        return pts

    def _circle_polygon(self, circle):
        """A (circle layer diameter [x y]) bracket as a polygon in mm, board frame."""
        r = float(circle[2]) * self.scale / 2.0
        cx, cy = (self._pt(float(circle[3]), float(circle[4])) if len(circle) >= 5 else (0.0, 0.0))
        return [(cx + r * math.cos(2 * math.pi * k / CIRCLE_SIDES), cy + r * math.sin(2 * math.pi * k / CIRCLE_SIDES))
                for k in range(CIRCLE_SIDES)]

    def _keepouts_of(self, parent):
        out = []
        for kind in KEEPOUT_BLOCKS:
            for k in kids(parent, kind):
                for shape in (c for c in k if isinstance(c, list)):
                    if shape[0] == "polygon":
                        out.append((kind, shape[1], self._polygon_of(shape), None))
                    elif shape[0] == "circle":
                        centre = self._pt(float(shape[3]), float(shape[4])) if len(shape) >= 5 else (0.0, 0.0)
                        out.append((kind, shape[1], self._circle_polygon(shape), (centre, float(shape[2]) * self.scale)))
        return out

    def _part_keepouts(self, tree, library):
        """The keep-outs a placed part's image carries, put where the part stands. A part on the back is mirrored (its
        x negated) and its outer layers swapped, then turned by its rotation, counter-clockwise on the DSN's own
        y-up page."""
        outer = [l for l, _ in self.layers]
        swap = {outer[0]: outer[-1], outer[-1]: outer[0]} if outer else {}
        images = {}
        for im in kids(library, "image"):
            found = self._keepouts_of(im)
            if found:
                images[im[1]] = found
        placed = []
        for comp in kids(kid(tree, "placement") or [], "component"):
            if comp[1] not in images:
                continue
            for pl in kids(comp, "place"):
                ref, x, y, side, rot = pl[1], float(pl[2]), float(pl[3]), pl[4], float(pl[5])
                for kind, layer, poly, circle in images[comp[1]]:
                    at_back = side == BACK
                    placed.append(Keepout(kind, swap.get(layer, layer) if at_back else layer,
                                          self._put(poly, x, y, at_back, rot), ref,
                                          None if circle is None else (self._put([circle[0]], x, y, at_back, rot)[0],
                                                                       circle[1])))
        return placed

    def _put(self, poly, x, y, mirrored, rotation):
        """A polygon of an image (mm, board frame) at the place (x, y) of the DSN's own units and page."""
        a = math.radians(rotation)
        out = []
        for px, py in poly:
            ux, uy = px / self.scale, -py / self.scale          # back to the DSN's own units and y-up page
            if mirrored:
                ux = -ux
            rx, ry = ux * math.cos(a) - uy * math.sin(a), ux * math.sin(a) + uy * math.cos(a)
            out.append(self._pt(x + rx, y + ry))
        return out

    # ---------------------------------------------------------------------------------------------- queries

    def layer_names(self):
        return [name for name, _ in self.layers]

    def class_of_net(self):
        """{net: NetClass}: the router's class of each net."""
        return {n: c for c in self.classes for n in c.nets}


def load(path):
    with open(path, encoding="utf-8") as f:
        return Dsn(parse_tree(f.read()))

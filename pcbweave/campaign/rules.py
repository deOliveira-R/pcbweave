"""The router's rules, written into its input from the technology file.

KiCad's DSN export takes the net classes from the board's project file when that project is loaded with the board,
and falls back to one class `kicad_default` with KiCad's built-in width and clearance when it is not (seen on
2026-12-02: a board saved and exported in one script run). The router's rules are a decision of the method, so they
are written here from the technology file whatever KiCad exported:

- one class per technology class, holding the snapshot's nets of that class, with its track width, clearance (and
  ARC_MARGIN more) and via;
- the layers each class may use (`[rules] class_layers` of board.toml), as the router's `use_layer`;
- the board's default width and clearance in the structure rule;
- a padstack for every via type a class uses;
- a keep-out strip along the board edge and every cut-out, `router_edge_keepout` wide on each side of the line, on
  every copper layer: the DSN carries no edge clearance, and the router otherwise runs copper up to the edge;
- a keep-out (tracks and vias) round every pad of a part with a board pad clearance (board.toml
  `[[rules.pad_clearance]]`), on the pad's copper layers, reaching `clearance` beyond the pad's copper: the DSN has
  no such rule (KiCad checks it through a custom rule the router never sees), and the router ran tracks through the
  Tag-Connect's pad field (seen on 2026-12-03, 12 or more clearance errors per run). The keep-out closes the pad to
  its own net too, so such a part has an escape route (validated with board.toml): each pad leaves by a locked lane.

Everything else in the file (parts, pads, keep-outs, locked copper) is KiCad's and is left as it is.

The router's answer (the session file) is taken as it is. The router now and then places another class's via (seen
on 2026-12-03: one default via on a Power net in a round out of five), where the class's own does not fit: it is
legal as placed and stays (giving it the class's diameter afterwards put it too near its neighbours, 75 clearance
errors in 148 runs, 2026-12-05). KiCad imports such a via with the session's diameter and the net class's drill, a
via of no type; the import gives it the drill of the technology's via type of that diameter (kicad_route.py).
"""
from __future__ import annotations

import math
import re

from ..geometry.items import pad_core
from .variation import QUOTE, _block_end, _children, _tokens

DEFAULT_CLASS = "Default"       # KiCad's and the technology files' name of the class of every unnamed net
UM_PER_MM = 1000                # the DSN states (unit um)
INDENT = "    "
BARE = re.compile(r"[A-Za-z0-9_.+~/-]+")      # a name KiCad writes without quotes
EDGE_STRIP = "board_edge"       # the name of the edge keep-outs in the DSN
# mm: what the router's clearances are above KiCad's. The DSN gives a pad with rounded copper as a polygon inside its
# outline (KiCad's arc approximation, at most 0.005 mm off), so the router ran tracks up to 0.0026 mm too near a
# solder jumper's rounded pads (8 clearance errors in 148 runs, 2026-12-05). Less than the technology's
# router_slack, which the plan leaves on every channel, so a planned channel still fits.
ARC_MARGIN = 0.005
PAD_STRIP = "pad_clearance"     # the name of the pad clearance keep-outs in the DSN
MIN_SIDES = 8                   # the fewest sides of the polygon round a pad's rounded copper (chosen: an octagon at
                                # least, however loose the tolerance)
PAD_ARC_TOLERANCE = 0.005       # mm: how much farther than `clearance` the polygon round a pad's rounded copper may
                                # reach (chosen: a twentieth of the baseline's min_track_width, 0.1 mm; the polygon
                                # never reaches less far than `clearance`)
WORD = re.compile(r'"[^"]*"|[^\s()]+')     # one DSN token: a quoted string or a bare word


def _um(mm):
    """A length as the DSN writes it: micrometres, without a trailing '.0'."""
    return "%g" % round(mm * UM_PER_MM, 3)


def _name(text):
    """A DSN token: a bare word when it is plain, quoted otherwise (as KiCad writes names with brackets or spaces)."""
    return text if BARE.fullmatch(text) else QUOTE + text + QUOTE


def _section(text, word):
    """(start, end) of the top-level block (word ...) of the DSN."""
    pcb = text.index("(")
    for a, b in _children(text, pcb + 1, _block_end(text, pcb) - 1):
        if _tokens(text[a:b], 1) == [word]:
            return a, b
    raise ValueError("DSN: no %s section" % word)


def _blocks(text, section, word):
    """(start, end) of each (word ...) block directly inside a section."""
    a, b = section
    return [(c, d) for c, d in _children(text, a + 1 + len(_tokens(text[a:b], 1)[0]), b - 1)
            if _tokens(text[c:d], 1) == [word]]


def _first_child(text, start, end):
    """Index of the first bracket between start and end that is not inside a quoted name (KiCad's names of
    unconnected pads hold brackets), or `end`."""
    quoted = False
    for k in range(start, end):
        if text[k] == QUOTE:
            quoted = not quoted
        elif text[k] == "(" and not quoted:
            return k
    return end


def padstack_name(technology, via_type):
    """KiCad's name for a via's padstack: Via[top-bottom]_diameter:drill_um, the layers by their place in the stack."""
    v = technology["via_types"][via_type]
    stack = technology["stackup"]["copper_layers"]
    return "Via[%d-%d]_%s:%s_um" % (stack.index(v["layers"][0]), stack.index(v["layers"][1]), _um(v["diameter"]),
                                    _um(v["drill"]))


def _padstack(technology, via_type):
    v = technology["via_types"][via_type]
    stack = technology["stackup"]["copper_layers"]
    span = stack[stack.index(v["layers"][0]):stack.index(v["layers"][1]) + 1]
    shapes = "".join("\n%s  (shape (circle %s %s))" % (INDENT, layer, _um(v["diameter"])) for layer in span)
    return "%s(padstack %s%s\n%s  (attach off)\n%s)\n" % (INDENT, _name(padstack_name(technology, via_type)), shapes,
                                                          INDENT, INDENT)


def _class(name, nets, cls, technology, layers):
    """One (class ...) block. layers: the copper layers the class may use, or None for all."""
    words = " ".join(_name(n) for n in nets)
    circuit = "\n%s    (use_via %s)" % (INDENT, _name(padstack_name(technology, cls["via_type"])))
    if layers:
        circuit += "\n%s    (use_layer %s)" % (INDENT, " ".join(layers))
    return ("%s(class %s %s\n%s  (circuit%s\n%s  )\n%s  (rule\n%s    (width %s)\n%s    (clearance %s)\n%s  )\n%s)\n"
            % (INDENT, _name(name), words, INDENT, circuit, INDENT, INDENT, INDENT, _um(cls["track_width"]), INDENT,
               _um(cls["clearance"] + ARC_MARGIN), INDENT, INDENT))


def edge_strips(snapshot, technology):
    """The keep-out strips along the outline and the cut-outs, as DSN text: one four-cornered strip per edge
    segment and copper layer, reaching `router_edge_keepout` to each side of the line."""
    reach = technology["rules"]["router_edge_keepout"]
    out = []
    for poly in [snapshot["outline"]] + list(snapshot["cutouts"]):
        for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
            length = math.hypot(x1 - x0, y1 - y0)
            if length == 0.0:
                continue
            nx, ny = -(y1 - y0) / length * reach, (x1 - x0) / length * reach
            corners = [(x0 - nx, y0 - ny), (x1 - nx, y1 - ny), (x1 + nx, y1 + ny), (x0 + nx, y0 + ny)]
            ring = "  ".join("%s %s" % (_um(x), _um(-y)) for x, y in corners + corners[:1])     # the DSN's y points up
            for layer in technology["stackup"]["copper_layers"]:
                out.append("%s(keepout %s (polygon %s 0  %s))\n" % (INDENT, _name(EDGE_STRIP), layer, ring))
    return "".join(out)


def _convex_hull(points):
    """The convex hull of points, counter-clockwise (Andrew's monotone chain)."""
    pts = sorted(set(points))

    def half(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0.0:
                out.pop()
            out.append(p)
        return out
    lower, upper = half(pts), half(reversed(pts))
    return lower[:-1] + upper[:-1]


def grown_pad(part, pad, clearance):
    """A polygon holding every point within `clearance` of the pad's copper, reaching at most PAD_ARC_TOLERANCE
    farther: the hull of the pad's core (pcbweave.geometry pad_core) grown by a circumscribed polygon of radius
    (pad radius + clearance). Exact hull for the convex pads of the libraries; a concave custom pad is covered by its
    hull (the keep-out is then larger, never smaller)."""
    kind, core, r = pad_core(part, pad)
    reach = r + clearance
    sides = max(MIN_SIDES, math.ceil(math.pi / math.acos(reach / (reach + PAD_ARC_TOLERANCE))))
    out_r = reach / math.cos(math.pi / sides)
    centres = [core] if kind == "point" else list(core)
    return _convex_hull([(x + out_r * math.cos(2 * math.pi * k / sides), y + out_r * math.sin(2 * math.pi * k / sides))
                         for x, y in centres for k in range(sides)])


def pad_keepouts(snapshot, pad_clearance):
    """The keep-outs round the pads of the parts with a pad clearance ({part: clearance}), as DSN text: one polygon
    per pad and copper layer of the pad."""
    out = []
    for ref in sorted(pad_clearance or {}):
        part = snapshot["parts"][ref]
        for pad in part["pads"]:
            if not pad["layers"]:
                continue
            ring = grown_pad(part, pad, pad_clearance[ref])
            text = "  ".join("%s %s" % (_um(x), _um(-y)) for x, y in ring + ring[:1])     # the DSN's y points up
            for layer in pad["layers"]:
                out.append("%s(keepout %s (polygon %s 0  %s))\n" % (INDENT, _name(PAD_STRIP), layer, text))
    return "".join(out)


def _replace(text, spans, new):
    """The text with each (start, end) span removed and `new` put where the first one was. White space between two
    removed spans goes with them."""
    spans = sorted(spans)
    out, k = [], 0
    for n, (a, b) in enumerate(spans):
        between = text[k:a]
        out.append(new if n == 0 else "")
        out.insert(len(out) - 1, between if n == 0 or between.strip() else "")
        k = b
    out.append(text[k:])
    return "".join(out)


def class_nets(text, snapshot):
    """{class: [net names as the DSN has them]}: every net the DSN's classes list goes to its snapshot class; a name
    the snapshot does not know (KiCad's `unconnected-...` nets of single pads) goes to the default class."""
    listed = []
    for a, b in _blocks(text, _section(text, "network"), "class"):
        words = WORD.findall(text[a + 1:_first_child(text, a + 1, b)])
        listed += [w.strip(QUOTE) for w in words[2:]]
    by_class = {}
    for name in listed:
        cls = snapshot["nets"][name]["class"] if name in snapshot["nets"] else DEFAULT_CLASS
        by_class.setdefault(cls, []).append(name)
    return by_class


def with_rules(text, snapshot, technology, class_layers=None, pad_clearance=None):
    """The DSN `text` with the technology's classes, default rule, via padstacks, edge strips and pad keep-outs
    (module text). snapshot: the board the DSN was exported from (its nets' classes, its outline, its pads);
    technology: resolved; class_layers: board.toml's `[rules] class_layers` ({class: [layers]}) or None;
    pad_clearance: board.toml's pad clearances ({part: clearance}, pcbweave.geometry.pad_clearances) or None."""
    nets = class_nets(text, snapshot)
    unknown = sorted(set(nets) - set(technology["classes"]))
    if unknown:
        raise ValueError("the snapshot's net classes %s are not in technology %s" % (unknown, technology["name"]))
    order = [DEFAULT_CLASS] + sorted(c for c in nets if c != DEFAULT_CLASS)
    classes = "".join(_class(c, nets[c], technology["classes"][c], technology, (class_layers or {}).get(c))
                      for c in order if c in nets)
    text = _replace(text, _blocks(text, _section(text, "network"), "class"), classes.strip())

    default = technology["classes"][DEFAULT_CLASS]
    structure = _section(text, "structure")
    (rule,) = _blocks(text, structure, "rule")
    block = text[rule[0]:rule[1]]
    typed = [block[c:d] for c, d in _children(block, 1, len(block) - 1) if _children(block[c:d], 1, d - c - 1)]
    kept = "".join("\n%s  %s" % (INDENT, line) for line in typed)     # e.g. (clearance 50 (type smd_smd)): KiCad's
    new_rule = "(rule\n%s  (width %s)\n%s  (clearance %s)%s\n%s)" % (INDENT, _um(default["track_width"]), INDENT,
                                                                   _um(default["clearance"] + ARC_MARGIN), kept, INDENT)
    text = text[:rule[0]] + new_rule + text[rule[1]:]

    old = [(a, b) for a, b in _blocks(text, _section(text, "structure"), "keepout")
           if _tokens(text[a:b], 2)[1] in (EDGE_STRIP, PAD_STRIP)]
    for a, b in reversed(old):                 # each strip with the white space after it, up to the next block
        text = text[:a] + text[b:].lstrip()
    used = sorted({technology["classes"][c]["via_type"] for c in nets})
    (via,) = _blocks(text, _section(text, "structure"), "via")
    vias = "(via %s)" % " ".join(_name(padstack_name(technology, v)) for v in used)
    ours = edge_strips(snapshot, technology) + pad_keepouts(snapshot, pad_clearance)
    text = text[:via[0]] + ours.lstrip() + INDENT + vias + text[via[1]:]

    library = _section(text, "library")
    have = {_tokens(text[a:b], 2)[1] for a, b in _blocks(text, library, "padstack")}
    missing = "".join(_padstack(technology, v) for v in used if padstack_name(technology, v) not in have)
    if missing:
        end = library[1] - 1
        text = text[:end].rstrip() + "\n" + missing + "  " + text[end:]
    return text

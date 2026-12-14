"""A KiCad 5 board file's own rules, read as text: its net classes, copper layers and minimum track width, as a
technology file and as the KiCad project today's KiCad needs beside the upgraded board.

KiCad 5 kept the net classes in the board file; later versions keep them in the project file, and upgrading the
board alone loses them. Public collections of routed boards are mostly in that format."""
import re

from ..kicad import recipe
from ..schemas import technology as T
from ..topo.board import SURPLUS

BASE = "baseline_4layer"              # the technology file whose process rules a benchmark board inherits
NAME = "bench"                        # the name of the technology a job's board is given
# what KiCad 5 gave a net class that states no value of its own
CLASS_CLEARANCE, CLASS_TRACK, CLASS_VIA, CLASS_DRILL = 0.2, 0.25, 0.8, 0.4
PROJECT_VERSION, NET_SETTINGS_VERSION = 3, 4      # as pcbweave/kicad/create.py (which needs pcbnew to import)
FRONT, BACK = "F.Cu", "B.Cu"


def _block(text, start):
    """The parenthesised expression that opens at `start`."""
    depth = 0
    for j in range(start, len(text)):
        depth += (text[j] == "(") - (text[j] == ")")
        if depth == 0:
            return text[start:j + 1]
    raise ValueError("unclosed expression at character %d" % start)


def classes(text):
    """({class: {clearance, track_width, via: (diameter, drill)}}, {class: [net, ...]}) of a KiCad 5 board file."""
    found, nets = {}, {}
    for m in re.finditer(r"\(net_class\s+(\"[^\"]*\"|\S+)", text):
        block, name = _block(text, m.start()), m.group(1).strip('"')
        num = lambda key, default: float((re.search(r"\(%s\s+([\d.]+)\)" % key, block) or [None, default])[1])
        found[name] = {"clearance": num("clearance", CLASS_CLEARANCE), "track_width": num("trace_width", CLASS_TRACK),
                       "via": (num("via_dia", CLASS_VIA), num("via_drill", CLASS_DRILL))}
        nets[name] = [n.strip('"') for n in re.findall(r"\(add_net\s+(\"[^\"]*\"|[^\s)]+)\)", block)]
    return found, nets


def copper_layers(text):
    """The board's copper layers, front to back."""
    order = lambda n: (0, 0) if n == FRONT else (2, 0) if n == BACK else (1, int(n[2:-3]))
    return sorted(set(re.findall(r"\(\d+\s+\"?([FB]\.Cu|In\d+\.Cu)\"?\s+\w+", text)), key=order)


def technology(text, margins="board"):
    """The board's own rules as a technology: its net classes and their vias on the base technology's process rules.

    margins: "board" gives the router the board's own edge clearance and only the surplus our router adds to every
    clearance; "base" keeps the base technology's margins (measured for another router's via shape and edge strip).
    The designers of such boards pack copper at exactly the minimum clearance, so the base's margins refuse much of
    the reference's own copper."""
    found, _ = classes(text)
    if not found:
        raise ValueError("the board file carries no net class: not a KiCad 5 board file")
    copper = copper_layers(text)
    tech = T.load_file(BASE, T.PACKAGE_TECH_DIR)
    tech.update(name=NAME, description="a benchmark board's own net classes on the baseline's process rules")
    tech["stackup"]["copper_layers"] = copper
    tech["via_types"], tech["classes"] = {}, {}
    for name, c in found.items():
        vid = "through_%03d_%03d" % (round(c["via"][0] * 100), round(c["via"][1] * 100))
        tech["via_types"][vid] = {"kind": "through", "diameter": c["via"][0], "drill": c["via"][1],
                                  "layers": [copper[0], copper[-1]], "in_pad": False, "relative_cost": 1.0}
        tech["classes"][name] = {"clearance": c["clearance"], "track_width": c["track_width"], "via_type": vid,
                                 "diff_pair_width": c["track_width"], "diff_pair_gap": c["clearance"]}
    r = tech["rules"]
    r["min_clearance"] = min([r["min_clearance"]] + [c["clearance"] for c in found.values()])
    # the board's own minimum track width (KiCad 5 setup: trace_min), never above its narrowest class; a board that
    # declares none gets its narrowest class
    declared = re.search(r"\(trace_min\s+([\d.]+)\)", text)
    narrowest = min(c["track_width"] for c in found.values())
    r["min_track_width"] = min(narrowest, float(declared.group(1))) if declared and float(declared.group(1)) > 0 else narrowest
    if margins == "board":
        r["router_slack"], r["router_edge_keepout"] = SURPLUS, r["copper_edge_clearance"]
    return tech


def project(text, tech, filename):
    """The .kicad_pro document of the upgraded board: the technology's rules and the file's own class lists."""
    _, nets = classes(text)
    p = recipe.project(tech, {"rules": {"classes": {k: v for k, v in nets.items() if k != recipe.DEFAULT_CLASS}}})
    return {"meta": {"filename": filename, "version": PROJECT_VERSION},
            "board": {"design_settings": {"rules": p["rules"]}},
            "net_settings": {"classes": p["classes"], "meta": {"version": NET_SETTINGS_VERSION},
                             "netclass_patterns": p["patterns"]}}


def mask_opening(text):
    """How far a pad's solder-mask opening reaches beyond the pad (the board's pad_to_mask_clearance), 0 if none."""
    m = re.search(r"\(pad_to_mask_clearance ([0-9.]+)\)", text)
    return float(m.group(1)) if m else 0.0


def copper_totals(text):
    """(track length in mm, vias) of a board file's own routing."""
    segs = re.findall(r"\(segment\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\)", text)
    length = sum(((float(a) - float(c)) ** 2 + (float(b) - float(d)) ** 2) ** 0.5 for a, b, c, d in segs)
    return length, len(re.findall(r"\(via\s", text))

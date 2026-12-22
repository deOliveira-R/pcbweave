"""A KiCad 5 board file's own rules, read as text: its net classes and minimum track width, and the KiCad project
today's KiCad needs beside the upgraded board.

KiCad 5 kept the net classes in the board file; later versions keep them in the project file, and upgrading the
board alone loses them. Public collections of routed boards are mostly in that format."""
import re

from ..kicad import recipe
from .rules import Rules

# what KiCad 5 gave a net class that states no value of its own
CLASS_CLEARANCE, CLASS_TRACK, CLASS_VIA, CLASS_DRILL = 0.2, 0.25, 0.8, 0.4
PROJECT_VERSION, NET_SETTINGS_VERSION = 3, 4      # as pcbweave/kicad/create.py (which needs pcbnew to import)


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


def rules(text):
    """The rules of a KiCad 5 board file (`rules.Rules`): its classes and its setup's minimum track width."""
    found, _ = classes(text)
    if not found:
        raise ValueError("the board file carries no net class and no project file lies beside it")
    declared = re.search(r"\(trace_min\s+([\d.]+)\)", text)
    return Rules(found, {"min_track_width": float(declared.group(1))} if declared and float(declared.group(1)) > 0 else {})


def project(text, tech, filename):
    """The .kicad_pro document of the upgraded board: the technology's rules and the file's own class lists."""
    _, nets = classes(text)
    p = recipe.project(tech, {"rules": {"classes": {k: v for k, v in nets.items() if k != recipe.DEFAULT_CLASS}}})
    return {"meta": {"filename": filename, "version": PROJECT_VERSION},
            "board": {"design_settings": {"rules": p["rules"]}},
            "net_settings": {"classes": p["classes"], "meta": {"version": NET_SETTINGS_VERSION},
                             "netclass_patterns": p["patterns"]}}

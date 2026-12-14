"""Technology files (pcbweave/tech/<name>.json, shipped with the package): find, combine a base with its options,
match a via to a type.

Standard library only (the KiCad-side exporter uses it on Python 3.9). A board's technology is a base file plus option
files applied in order: an option adds via types and overrides values; dictionaries merge key by key, anything else
is replaced. The result's "name" is "base+option+...".
"""
from __future__ import annotations

import copy
import json
import os
import pathlib

PACKAGE_TECH_DIR = pathlib.Path(__file__).resolve().parents[1] / "tech"     # the package's own technology files
# where technology files are looked up: the package's own, unless the environment variable PCBWEAVE_TECH_DIR names another
TECH_DIR = pathlib.Path(os.environ.get("PCBWEAVE_TECH_DIR", str(PACKAGE_TECH_DIR)))
MATCH_TOL = 1e-6        # mm: a via matches a type when diameter and drill agree to 1 nm (the snapshot's precision)

# mm: the steps of the ladder below a class's width (chosen: fine enough to keep most of what fits, coarse enough for
# a few tries per run of track; the classes' widths themselves differ by 0.05 mm and more; to be tuned)
LADDER_STEP = 0.05


# The shapes a net class may give its nets' copper (a class's "tree"; TREE_FREE where it says none):
TREE_FREE = "free"      # any tree: a wire may join another wire of its net anywhere (a tee)
TREE_STAR = "star"      # every wire from one piece of the net's copper (the largest that is there), and the wires
                        # apart from each other all the way: no two share copper but that piece (a supply's loads
                        # do not see each other's current)
TREE_CHAIN = "chain"    # a line from pad to pad, no pad with more than two wires and the wires apart from each
                        # other: no stubs (a bus)


def width_ladder(class_width, now):
    """The widths to try for a track of a class, widest first: the class's, then LADDER_STEP less each, all wider
    than `now` (`finish.widen` gives a narrow run the widest that is legal; `topo.route` seeks a connection that
    does not go in at the widest that does)."""
    out, k = [], 0
    while class_width - k * LADDER_STEP > now + MATCH_TOL:
        out.append(round(class_width - k * LADDER_STEP, 6) + 0.0)
        k += 1
    return out


def parse_ref(text):
    """'base,option,...' -> {"base": ..., "options": [...]} (the snapshot's 'technology' field)."""
    names = [n.strip() for n in text.split(",") if n.strip()]
    if not names:
        raise ValueError("empty technology reference")
    return {"base": names[0], "options": names[1:]}


def load_file(name, tech_dir=None):
    path = pathlib.Path(tech_dir or TECH_DIR) / (name + ".json")
    with open(path) as f:
        return json.load(f)


def _merge(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            _merge(a[k], v)
        else:
            a[k] = copy.deepcopy(v)
    return a


def resolve(ref, tech_dir=None):
    """The technology in force: ref is {"base", "options"} or 'base,option,...'."""
    if isinstance(ref, str):
        ref = parse_ref(ref)
    tech = load_file(ref["base"], tech_dir)
    if tech.get("kind") != "base":
        raise ValueError("%s is not a base technology" % ref["base"])
    for name in ref["options"]:
        opt = load_file(name, tech_dir)
        if opt.get("kind") != "option":
            raise ValueError("%s is not a technology option" % name)
        _merge(tech, {k: v for k, v in opt.items() if k not in ("schema", "name", "kind", "description")})
    tech["name"] = "+".join([ref["base"]] + list(ref["options"]))
    tech["kind"] = "resolved"
    return tech


def via_type_for(tech, diameter, drill, layers):
    """The id of the via type with this size and span ([top, bottom] layer names), or None. A type allowed in pads
    is chosen only when no plain type matches (a via's size does not say where it stands)."""
    hits = [(t.get("in_pad", False), vid) for vid, t in sorted(tech["via_types"].items())
            if abs(t["diameter"] - diameter) <= MATCH_TOL and abs(t["drill"] - drill) <= MATCH_TOL
            and list(t["layers"]) == list(layers)]
    return min(hits)[1] if hits else None

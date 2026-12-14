"""A new board's recipe: everything KiCad needs to build an empty board from the intent, as one JSON document.

board.toml names a netlist (which parts, which footprints, which pad on which net), the mechanics (outline,
keep-outs), the parts whose position is mechanical or by hand, and each island's face. `recipe()` gathers that with
the technology into a plain dictionary; `pcbweave/kicad/create.py` (KiCad's Python, which reads no TOML) turns it into
a board file with its project rules. No copper and no zone is in it: those are decisions, written later.
"""
from __future__ import annotations

import json
import pathlib
import re

from ..schemas import OUTER_LAYER
from ..schemas.technology import resolve

# KiCad's own footprint libraries (macOS install); a library the project's fp-lib-table does not name is looked up here.
STOCK_FOOTPRINTS = pathlib.Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints")
PROJECT_VARIABLE = "${KIPRJMOD}"                               # KiCad's name for the project's own directory
MECHANICAL_NAME = "mechanical: %s"                             # a rule area's name: where it comes from
DEFAULT_CLASS = "Default"                                      # KiCad's class of every net no pattern names
# KiCad gives a net the matching class of lowest priority number and keeps Default last with this value (its own).
DEFAULT_PRIORITY = 2147483647
# Fields of a KiCad net class that the technology does not decide, at KiCad's own defaults. A class must state them
# all: one that leaves a field out takes it from Default, and KiCad then names the net's class "Power,Default".
KICAD_CLASS_FIELDS = {"microvia_diameter": 0.3, "microvia_drill": 0.1, "line_style": 0, "wire_width": 6,
                      "bus_width": 12, "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"}
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\(|\)|[^\s()"]+')


def _tree(text):
    """A KiCad s-expression as nested lists (quoted strings without their quotes)."""
    stack, cur = [], []
    for t in TOKEN.findall(text):
        if t == "(":
            stack.append(cur)
            cur = []
        elif t == ")":
            done, cur = cur, stack.pop()
            cur.append(done)
        else:
            cur.append(t[1:-1] if t.startswith('"') else t)
    return cur


def _kids(node, word):
    return [c for c in node if isinstance(c, list) and c and c[0] == word]


def read_netlist(path):
    """A KiCad netlist -> ({reference: {"footprint": "lib:name", "value"}}, {(reference, pad number): net name}).
    A net's name is its last path element (a sheet path is not part of it)."""
    root = _tree(pathlib.Path(path).read_text())[0]
    parts = {}
    for c in _kids(_kids(root, "components")[0], "comp"):
        parts[_kids(c, "ref")[0][1]] = {"footprint": _kids(c, "footprint")[0][1], "value": _kids(c, "value")[0][1]}
    nets = {}
    for n in _kids(_kids(root, "nets")[0], "net"):
        name = _kids(n, "name")[0][1].split("/")[-1]
        for node in _kids(n, "node"):
            nets[(_kids(node, "ref")[0][1], _kids(node, "pin")[0][1])] = name
    return parts, nets


def libraries(project_dir):
    """{library name: directory} from the project's fp-lib-table."""
    table = pathlib.Path(project_dir) / "fp-lib-table"
    out = {}
    if table.exists():
        for lib in _kids(_tree(table.read_text())[0], "lib"):
            uri = _kids(lib, "uri")[0][1].replace(PROJECT_VARIABLE, str(project_dir))
            out[_kids(lib, "name")[0][1]] = str(pathlib.Path(uri).resolve())
    return out


def to_board_frame(transform, point):
    """A point of the mechanical model in the board frame (board.toml [mechanics] transform)."""
    x, y = (point[1], point[0]) if transform["swap_xy"] else point
    return [round(x + transform["offset"][0], 6), round(y + transform["offset"][1], 6)]


def _box(order, transform, raw):
    """A mechanical keep-out box as [x0, y0, x1, y1] in the board frame (CONTRACTS section 5, `order`)."""
    if order == "board":
        box = raw
    elif order == "board_yx":
        box = [raw[1], raw[0], raw[3], raw[2]]
    else:
        (xa, ya), (xb, yb) = to_board_frame(transform, raw[:2]), to_board_frame(transform, raw[2:])
        box = [xa, ya, xb, yb]
    return [min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3])]


def less(box, hole):
    """`box` without `hole` (both [x0, y0, x1, y1]): up to four boxes that together cover exactly the rest."""
    x0, y0, x1, y1 = box
    hx0, hy0, hx1, hy1 = max(hole[0], x0), max(hole[1], y0), min(hole[2], x1), min(hole[3], y1)
    if hx0 >= hx1 or hy0 >= hy1:
        return [box]
    pieces = [[x0, y0, hx0, y1], [hx1, y0, x1, y1], [hx0, y0, hx1, hy0], [hx0, hy1, hx1, y1]]
    return [p for p in pieces if p[0] < p[2] and p[1] < p[3]]


def keepouts(board, mech):
    """The mechanical keep-outs as rule areas. Where a part's own mechanical keep-out (a connector's room) overlaps
    one on a shared face, the part's wins: that part belongs there, so the overlap is cut out of the rule area."""
    m = board["mechanics"]
    own = []
    for k in board.get("keepouts", []):
        if k["kind"] == "mechanical" and k["part"] in board.get("positions", {}):
            p = board["positions"][k["part"]]
            own.append((set(k["faces"]), [k["box"][0] + p["x"], k["box"][1] + p["y"], k["box"][2] + p["x"],
                                          k["box"][3] + p["y"]]))
    out = []
    for k in m.get("keepouts", []):
        for raw in mech[k["key"]]:
            boxes = [_box(k["order"], m["transform"], raw)]
            for faces, hole in own:
                if faces & set(k["faces"]):
                    boxes = [piece for b in boxes for piece in less(b, hole)]
            for x0, y0, x1, y1 in boxes:
                out.append({"name": MECHANICAL_NAME % k["key"], "layers": [OUTER_LAYER[f] for f in k["faces"]],
                            "polygon": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], "forbids": list(k["forbids"])})
    return out


def _centre(polygon):
    xs, ys = [p[0] for p in polygon], [p[1] for p in polygon]
    return [round((min(xs) + max(xs)) / 2, 6), round((min(ys) + max(ys)) / 2, 6)]


def project(technology, board):
    """The board's KiCad project settings (its .kicad_pro design rules and net classes), from the technology file
    and board.toml's class lists."""
    r, vias = technology["rules"], technology["via_types"]
    classes = []
    named = sorted(n for n in technology["classes"] if n != DEFAULT_CLASS)
    for name, c in technology["classes"].items():
        v = vias[c["via_type"]]
        classes.append({"name": name, "priority": DEFAULT_PRIORITY if name == DEFAULT_CLASS else named.index(name), "clearance": c["clearance"], "track_width": c["track_width"],
                        "via_diameter": v["diameter"], "via_drill": v["drill"],
                        "diff_pair_width": c["diff_pair_width"], "diff_pair_gap": c["diff_pair_gap"],
                        **KICAD_CLASS_FIELDS})
    rules = {"min_clearance": r["min_clearance"], "min_track_width": r["min_track_width"],
             "min_via_diameter": r["min_via_diameter"], "min_via_annular_width": r["min_via_annular_width"],
             "min_through_hole_diameter": r["min_drill"], "min_hole_clearance": r["min_hole_clearance"],
             "min_hole_to_hole": r["min_hole_to_hole"], "min_copper_edge_clearance": r["copper_edge_clearance"]}
    patterns = [{"netclass": cls, "pattern": net}
                for cls, nets in sorted(board.get("rules", {}).get("classes", {}).items()) for net in sorted(nets)]
    custom = ['(rule "plane spokes"\n  (constraint min_resolved_spokes %d))' % r["min_thermal_spokes"]]
    for k, pc in enumerate(board.get("rules", {}).get("pad_clearance", [])):
        custom.append('(rule "pad clearance %d"\n  (condition "A.Type == \'Pad\' && A.memberOfFootprint(\'%s\') && '
                      'B.Type == \'Track\' && A.Net != B.Net")\n  (constraint clearance (min %gmm)))'
                      % (k + 1, pc["part"], pc["clearance"]))
    return {"rules": rules, "classes": classes, "patterns": patterns, "custom_rules": custom}


def recipe(board):
    """The recipe of the board that `board` (a board.toml read by schemas.load_board, its paths found from its
    folder) describes. Every part of the netlist is in it: a part with a position stands there; any other stands at
    the outline's centre, on its island's face, until placed."""
    technology = resolve(board["technology"])
    parts, nets = read_netlist(board["netlist"])
    mech = json.loads(pathlib.Path(board["mechanics"]["source"]).read_text())
    outline = [to_board_frame(board["mechanics"]["transform"], p) for p in mech[board["mechanics"]["outline"]]]
    island_face = {ref: isl["face"] for isl in board["islands"].values() for ref in isl["parts"]}
    missing = sorted(set(parts) - set(island_face))
    if missing:
        raise ValueError("parts of the netlist in no island of board.toml: %s" % ", ".join(missing))
    home = _centre(outline)
    placed = {}
    for ref, p in sorted(parts.items()):
        pos = board.get("positions", {}).get(ref)
        placed[ref] = {"footprint": p["footprint"], "value": p["value"],
                       "x": pos["x"] if pos else home[0], "y": pos["y"] if pos else home[1],
                       "rotation": pos["rotation"] if pos else 0.0, "face": pos["face"] if pos else island_face[ref],
                       "pad_nets": {pad: net for (r, pad), net in sorted(nets.items()) if r == ref}}
    plane_layers = sorted({l for r in board.get("routes", []) if r["kind"] == "pour" and r["stage"] == "plane"
                           for l in r["layers"]})
    return {"name": board["name"], "technology": technology, "outline": outline, "parts": placed,
            "nets": sorted(set(nets.values())), "keepouts": keepouts(board, mech), "plane_layers": plane_layers,
            "libraries": libraries(pathlib.Path(board["kicad_board"]).parent), "stock_footprints": str(STOCK_FOOTPRINTS),
            "project": project(technology, board)}

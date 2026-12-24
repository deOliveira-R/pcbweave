"""The placement problem: a JSON file (format: docs/problem-format.md), loaded as a plain dict and checked.

A problem holds the board (outline, keep-outs, and optionally reserved sites and congestion prices), the parts
(geometry at each rotation it may take, pads, nets, a starting position), and the rules the energy reads (net weights,
groups, separations, the prices' weight). Everything project-specific lives in
the file, so the engine knows no part names.
"""
from __future__ import annotations

import json

from .geometry import ROTS

SCHEMA = "pcbweave-placer/1"
FACES = ("F", "B")
SHAPES = ("circles", "rects", "capsules")       # what an area is made of (docs/placer/problem-format.md, `obstacles`)

PART_KEYS = ("side", "x", "y", "rot", "fixed", "both_faces", "edge_margin", "groups", "pad_numbers", "pad_nets", "geom")
# price_weight: energy per (price x mm^2) of courtyard on priced cells; 1 makes a price of 1 under 1 mm^2 cost as much
# as 1 mm of airwire (chosen; a problem with prices sets its own). wire_price_weight: energy per (price x mm) of
# expected wire on priced cells; 1 reads a wire price as extra mm of wire per mm, the unit of a router's prices
DEFAULT_RULES = dict(spring_weight=2.0, net_weights=[], pad_groups=[], separation=[], group_levels=[], price_weight=1.0,
                     wire_price_weight=1.0)


class ProblemError(ValueError):
    pass


def load(path):
    with open(path) as f:
        prob = json.load(f)
    validate(prob)
    return prob


def save(prob, path):
    validate(prob)
    with open(path, "w") as f:
        json.dump(prob, f, indent=1)


def validate(prob):
    """Check the structure and fill the defaults (rules, empty obstacle lists). Raises ProblemError."""
    if prob.get("schema") != SCHEMA:
        raise ProblemError(f"schema is {prob.get('schema')!r}, expected {SCHEMA!r}")
    for k in ("grid", "gap", "outline", "parts", "nets"):
        if k not in prob:
            raise ProblemError(f"missing {k!r}")
    if len(prob["outline"]) < 3:
        raise ProblemError("the outline needs at least 3 points")
    obs = prob.setdefault("obstacles", {})
    for face in FACES:
        o = obs.setdefault(face, {})
        for k in SHAPES:
            o.setdefault(k, [])
    _check_heights(prob)
    prob.setdefault("plane_nets", [])
    prob.setdefault("springs", [])
    rules = prob.setdefault("rules", {})
    for k, v in DEFAULT_RULES.items():
        rules.setdefault(k, v)
    for ref, p in prob["parts"].items():
        missing = [k for k in PART_KEYS + (("height",) if prob.get("height_limits") and not p.get("fixed") else ()) if k not in p]
        if missing:
            raise ProblemError(f"part {ref}: missing {missing}")
        if p["side"] not in FACES:
            raise ProblemError(f"part {ref}: side {p['side']!r}")
        if not p["geom"] or not set(p["geom"]) <= {str(r) for r in ROTS} or str(p["rot"]) not in p["geom"]:
            raise ProblemError(f"part {ref}: geom needs its rotation {p['rot']} and only rotations of 0, 90, 180, 270")
        for rot, g in p["geom"].items():
            if len(g["pads"]) != len(p["pad_nets"]):
                raise ProblemError(f"part {ref} rot {rot}: {len(g['pads'])} pads, {len(p['pad_nets'])} pad nets")
            _check_discs(g.get("reserved", {}), f"part {ref} rot {rot} reserved", 3, prob)
            _check_boxes(g.get("reserved_boxes", {}), f"part {ref} rot {rot} reserved_boxes")
            if "room" in g:
                if "room" not in prob:
                    raise ProblemError(f"part {ref} rot {rot}: a room box needs the problem's `room`")
                _check_boxes({p["side"]: [g["room"]]}, f"part {ref} rot {rot} room")
    for name, pins in prob["nets"].items():
        for ref, q in pins:
            if ref not in prob["parts"] or not 0 <= q < len(prob["parts"][ref]["pad_nets"]):
                raise ProblemError(f"net {name}: no pad {ref}[{q}]")
    if "reserved" in prob:
        _check_discs(prob["reserved"], "reserved", 4, prob)
    if "prices" in prob:
        _check_prices(prob["prices"])
    if "room" in prob:
        room = prob["room"]
        if len(room.get("outline", ())) < 3 or not room.get("margin", -1.0) >= 0:
            raise ProblemError("room: needs an outline (a polygon) and a margin >= 0")
    for a, qa, b, qb in prob["springs"]:
        if a not in prob["parts"] or b not in prob["parts"]:
            raise ProblemError(f"spring {a}-{b}: unknown part")
    for ref, q, _ in rules["pad_groups"]:
        if ref not in prob["parts"]:
            raise ProblemError(f"pad group: unknown part {ref}")
    for s in rules["separation"]:
        for k in ("level", "dirty", "fragile", "range"):
            if k not in s:
                raise ProblemError(f"separation rule {s}: missing {k!r}")
    return prob


def _check_heights(prob):
    """height_limits: [{face, limit, and shapes as an obstacle's}], every limit and every part's heights finite and >= 0."""
    fine = lambda v: isinstance(v, (int, float)) and 0 <= v < float("inf")
    for k, area in enumerate(prob.get("height_limits", ())):
        if area.get("face") not in FACES or not fine(area.get("limit")):
            raise ProblemError(f"height_limits[{k}]: needs a face (F or B) and a limit in mm, 0 or more")
        if not any([area.setdefault(shape, []) for shape in SHAPES]):
            raise ProblemError(f"height_limits[{k}]: has no shape ({', '.join(SHAPES)})")
        # (a shape turned inside out would close nothing, and what does not fit would be read as fitting)
        _check_boxes({area["face"]: area["rects"]}, f"height_limits[{k}] rects")
        _check_discs({area["face"]: area["circles"]}, f"height_limits[{k}] circles", 3, prob)
        for c in area["capsules"]:
            if len(c) != 5 or not c[4] > 0:
                raise ProblemError(f"height_limits[{k}] capsules: {c} is not [x0, y0, x1, y1, r] with r > 0")
    for ref, p in prob["parts"].items():
        for name in ("height", "height_other_face"):
            if name in p and not fine(p[name]):
                raise ProblemError(f"part {ref}: {name} {p[name]!r} is not a height in mm")


def too_low(prob, ref):
    """{face: [the areas whose height limit this part exceeds there]}: its height on its own face, what stands proud of the board
    on the other one (`height_other_face`) there."""
    p = prob["parts"][ref]
    tall = {f: p.get("height" if f == p["side"] else "height_other_face", 0.0) for f in FACES}
    return {f: [a for a in prob.get("height_limits", ()) if a["face"] == f and a["limit"] < tall[f]] for f in FACES}


def _check_discs(discs, what, most, prob):
    """{face: [[x, y, r] or (most 4) [x, y, r, part]]} with r > 0 and a known part."""
    for face, ds in discs.items():
        if face not in FACES:
            raise ProblemError(f"{what}: face {face!r}")
        for d in ds:
            if not 3 <= len(d) <= most or not d[2] > 0:
                raise ProblemError(f"{what} {face}: {d} is not [x, y, r{', part' if most > 3 else ''}] with r > 0")
            if len(d) == 4 and d[3] not in prob["parts"]:
                raise ProblemError(f"{what} {face}: unknown part {d[3]!r}")


def _check_boxes(boxes, what):
    """{face: [[x0, y0, x1, y1]]} with x0 < x1 and y0 < y1."""
    for face, bs in boxes.items():
        if face not in FACES:
            raise ProblemError(f"{what}: face {face!r}")
        for q in bs:
            if len(q) != 4 or not (q[0] < q[2] and q[1] < q[3]):
                raise ProblemError(f"{what} {face}: {q} is not [x0, y0, x1, y1] with x0 < x1 and y0 < y1")


def _check_prices(pr):
    """{origin: [x, y], cell, shape: [rows, columns], F?, B?, wires?: rows x columns}, every price finite and >= 0."""
    for k in ("origin", "cell", "shape"):
        if k not in pr:
            raise ProblemError(f"prices: missing {k!r}")
    rows, cols = pr["shape"]
    if not pr["cell"] > 0 or rows < 1 or cols < 1:
        raise ProblemError(f"prices: cell {pr['cell']} and shape {pr['shape']} must be positive")
    for face in FACES + ("wires",):
        grid = pr.get(face)
        if grid is None:
            continue
        if len(grid) != rows or any(len(row) != cols for row in grid):
            raise ProblemError(f"prices {face}: not {rows} x {cols}")
        if any(not 0 <= v < float("inf") for row in grid for v in row):
            raise ProblemError(f"prices {face}: every price must be finite and >= 0")


def label(prob, ref, level):
    """A part's group label at a level ('' = none)."""
    return prob["parts"][ref]["groups"].get(level, "")


def pad_labels(prob):
    """{(ref, pad index): label} for fixed pads that belong to a group (e.g. a connector pin and the circuit that
    serves it): bands include the pad, and island springs and weights treat it as a member."""
    return {(ref, q): lab for ref, q, lab in prob["rules"]["pad_groups"]}


def net_weights(prob, island=1.0, level=None):
    """Airwire weight per net, from the rules: each `net_weights` rule multiplies the weight of the nets that touch
    any of its parts (e.g. nets that leave the board, kept short until their protection). island > 1: a net whose
    labelled pins all share one label at `level` weighs that much more (unlabelled pins don't count)."""
    rules = prob["rules"]
    level = level or (rules["group_levels"] or [""])[0]
    plabel = pad_labels(prob)
    out = {}
    plane = set(prob["plane_nets"])
    for name, pins in prob["nets"].items():
        if name in plane:
            continue
        w = 1.0
        refs = {r for r, _ in pins}
        for rule in rules["net_weights"]:
            if refs & set(rule["touching"]):
                w *= rule["factor"]
        if island != 1.0:
            labs = {plabel.get((r, q)) or label(prob, r, level) for r, q in pins} - {""}
            if len(labs) == 1:
                w *= island
        out[name] = w
    return out

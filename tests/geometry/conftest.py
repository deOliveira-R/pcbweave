"""Helpers for the geometry kernel's tests: fixture loading and a tiny hand-built board with pads of every shape."""
import copy
import json
import math
import pathlib

import pytest

from pcbweave import schemas, snapshot as S
from pcbweave.schemas import technology as T

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
FIXTURES = ROOT / "fixtures"
BOARD1 = FIXTURES / "board1_rev_c/snapshot.json"
BOARD1_INTENT = ROOT / "fixtures/board1/board.toml"
# parts whose pads need more room from tracks than their class gives ([[rules.pad_clearance]]; on board1 the
# Tag-Connect footprint, also in the board's .kicad_dru)
BOARD1_PAD_CLEARANCE = {r["part"]: r["clearance"]
                      for r in schemas.load_board(BOARD1_INTENT)["rules"].get("pad_clearance", [])}
TECH = T.resolve({"base": "baseline_4layer", "options": ["small_via_050", "blind_f_in1"]})
SIDES_PER_QUARTER = 8          # segments per quarter circle when a test flattens a rounded corner or circle


def read(path):
    return json.loads(pathlib.Path(path).read_text())


@pytest.fixture(scope="session")
def board1():
    return read(BOARD1)


def tech_with(**classes):
    """The test technology with extra or changed net classes: name={"clearance": .., "track_width": ..}."""
    t = copy.deepcopy(TECH)
    for name, c in classes.items():
        base = dict(t["classes"]["Default"])
        base.update(c)
        t["classes"][name] = base
    return t


def rounded_rect(w, h, r, cx=0.0, cy=0.0):
    """A rounded rectangle's outline as KiCad flattens it: each corner arc from its tangent point to the next."""
    pts = []
    for (sx, sy, a0) in ((1, 1, 0), (-1, 1, 90), (-1, -1, 180), (1, -1, 270)):
        ox, oy = cx + sx * (w / 2 - r), cy + sy * (h / 2 - r)
        for k in range(SIDES_PER_QUARTER + 1):
            a = math.radians(a0 + 90.0 * k / SIDES_PER_QUARTER)
            pts.append([ox + r * math.cos(a), oy + r * math.sin(a)])
    return pts


def outline_for(shape, size, r=0.0):
    w, h = size
    if shape == "rect":
        return [[-w / 2, -h / 2], [w / 2, -h / 2], [w / 2, h / 2], [-w / 2, h / 2]]
    if shape == "roundrect":
        return rounded_rect(w, h, r)
    if shape in ("circle", "oval"):
        return rounded_rect(w, h, min(w, h) / 2)
    raise ValueError(shape)


def make_pad(number, net, shape, size, at=(0.0, 0.0), rotation=0.0, kind="smd", drill=None, r=0.0, outline=None):
    """A pad in its part's library frame (layers and board position are filled by make_part)."""
    base = outline or outline_for(shape, size, r)
    # put the pad's own outline (centred, unturned) at `at`, turned by `rotation` (the snapshot's convention)
    pts = [S.local_to_board(p, at[0], at[1], rotation, "F") for p in base]
    return {"number": number, "net": net, "kind": kind, "shape": shape, "size": list(size), "rotation": rotation,
            "at": list(at), "x": 0.0, "y": 0.0, "layers": [], "drill": drill, "outline": [list(p) for p in pts],
            "other_face": False}


def make_part(face, x, y, rotation, pads, paste=None, layers=None):
    p = {"footprint": "test", "value": "", "face": face, "x": x, "y": y, "rotation": rotation, "fixed": False,
         "fixed_reason": None, "island": None, "courtyard": [[-1, -1], [1, -1], [1, 1], [-1, 1]],
         "courtyard_source": "courtyard", "through_hole": any(q["drill"] for q in pads), "pads": pads,
         "paste": paste or []}
    for q in pads:
        if q["kind"] == "npth":
            q["layers"] = []
        elif q["kind"] == "pth":
            q["layers"] = list(TECH["stackup"]["copper_layers"])
        else:
            q["layers"] = layers or [S.FRONT_COPPER if face == "F" else S.BACK_COPPER]
        q["x"], q["y"] = S.to_board(p, q["at"])
    return p


def make_board(parts=None, tracks=(), vias=(), keepouts=(), cutouts=(), size=(30.0, 30.0), classes=None):
    """A snapshot (not validated: the kernel does not need it to be) of a size[0] x size[1] board."""
    parts = parts or {}
    nets = {}
    for ref, p in parts.items():
        for i, q in enumerate(p["pads"]):
            if q["net"] is not None:
                nets.setdefault(q["net"], {"class": (classes or {}).get(q["net"], "Default"), "pads": []})
                nets[q["net"]]["pads"].append([ref, i])
    for item in list(tracks) + list(vias):
        nets.setdefault(item["net"], {"class": (classes or {}).get(item["net"], "Default"), "pads": []})
    layers = TECH["stackup"]["copper_layers"]
    return {"schema": "pcbweave/1", "units": "mm", "source": {"board": "test", "kicad_version": "none"},
            "technology": {"base": "baseline_4layer", "options": ["small_via_050", "blind_f_in1"]}, "intent": None,
            "outline": [[0.0, 0.0], [size[0], 0.0], [size[0], size[1]], [0.0, size[1]]],
            "cutouts": [list(map(list, c)) for c in cutouts],
            "layers": [{"name": n, "face": "F" if k == 0 else ("B" if k == len(layers) - 1 else None),
                        "role": "plane" if n == "In1.Cu" else "signal", "plane_net": "GND" if n == "In1.Cu" else None}
                       for k, n in enumerate(layers)],
            "keepouts": [dict(k) for k in keepouts], "copper_zones": [], "parts": parts, "nets": nets,
            "plane_nets": ["GND"], "tracks": [dict(t) for t in tracks], "vias": [dict(v) for v in vias],
            "unrouted": {}}


def track(net, layer, start, end, width=0.2, locked=True, mid=None):
    t = {"net": net, "layer": layer, "width": width, "start": list(start), "end": list(end), "locked": locked}
    if mid is not None:
        t["mid"] = list(mid)
    return t


def via(net, at, diameter=0.6, drill=0.3, layers=("F.Cu", "B.Cu"), locked=True):
    return {"net": net, "at": list(at), "diameter": diameter, "drill": drill, "layers": list(layers),
            "via_type": T.via_type_for(TECH, diameter, drill, list(layers)), "locked": locked}


def keepout(polygon, forbids, layers=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")):
    return {"name": "", "layers": list(layers), "polygon": [list(p) for p in polygon], "forbids": list(forbids),
            "part": None, "local": None}


def box(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]

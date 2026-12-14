"""Helpers for the pre-route tests: fixtures, a small intent for the synthetic QFN board, and geometry checks."""
import copy
import json
import math
import pathlib

import pytest

from pcbweave import schemas
from pcbweave.geometry import Kernel
from pcbweave.geometry.kernel import GEOM_EPS
from pcbweave.geometry.primitives import core_distance

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
FIXTURES = ROOT / "fixtures"
BOARD1_INTENT = ROOT / "fixtures/board1/board.toml"
ANGLE_TOL = 1e-6          # degrees: a run on the 45-degree grid is exactly on it, up to float noise


def read(path):
    return json.loads(pathlib.Path(path).read_text())


@pytest.fixture
def qfn():
    return read(FIXTURES / "synthetic/qfn16_lower_face.json")


@pytest.fixture
def locked_wall():
    return read(FIXTURES / "synthetic/locked_wall.json")


@pytest.fixture
def plane_pads():
    return read(FIXTURES / "synthetic/plane_pads.json")


def qfn_pin(snap, net):
    """The QFN's pad number carrying a net."""
    return next(q["number"] for q in snap["parts"]["U1"]["pads"] if q["net"] == net)


def qfn_intent(snap):
    """One intent of every derivable kind on the synthetic QFN board (U1 on B, resistors on both faces)."""
    return {"routes": [
        {"id": "a1_cross", "kind": "path", "net": "A1", "through": ["U1.%s" % qfn_pin(snap, "A1"), "R1.1"],
         "layers": ["B.Cu", "F.Cu"], "why": "a face change: one via"},
        {"id": "b1_down", "kind": "path", "net": "B1", "through": ["U1.%s" % qfn_pin(snap, "B1"), "R4.1"],
         "layers": ["B.Cu"], "width": 0.15, "why": "same face"},
        {"id": "d_pair", "kind": "pair", "nets": ["D1", "D2"],
         "from": ["U1.%s" % qfn_pin(snap, "D1"), "U1.%s" % qfn_pin(snap, "D2")], "to": ["R11.1", "R12.1"],
         "layers": ["B.Cu", "F.Cu"], "why": "a pair changing face"},
        {"id": "b3_stub", "kind": "stub", "pad": "R6.1", "length": 0.8, "width": 0.2, "why": "a stub"},
        {"id": "c3_link", "kind": "link", "net": "C3", "from": "U1", "to": "R9", "width": 0.15, "approach": 0.5,
         "why": "a link"},
        {"id": "c1_gnd", "kind": "via_in_pad", "pad": "C1.2", "why": "a via in a pad (plugged)"},
        {"id": "vcc_vias", "kind": "vias_beside", "pads": ["C1.1"], "count": 2, "width": 0.4, "to_layers": ["F.Cu"],
         "why": "a row of vias"},
        {"id": "quiet", "kind": "keepout_under", "parts": ["R11", "R12"], "margin": 0.2, "layers": ["In2.Cu"],
         "forbids": ["tracks"], "why": "a keep-out"},
        {"id": "vcc_area", "kind": "copper_area", "net": "VCC", "covers": ["C1.1"], "margin": 0.3,
         "layers": ["B.Cu"], "why": "an area"},
        {"id": "plane", "kind": "pour", "net": "GND", "layers": ["In1.Cu"], "stage": "plane", "why": "the plane"},
        {"id": "u1_escape", "kind": "escape", "part": "U1", "template": "qfn16", "why": "the escape planner's"},
    ]}


def angle_on_grid(a, b):
    """Is segment a-b at a multiple of 45 degrees?"""
    ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 45.0
    return min(ang, 45.0 - ang) <= ANGLE_TOL


def inside_pad_of(snap, point, net, layer):
    """Is the point inside the copper of a pad of `net` on `layer`?"""
    k = Kernel(snap)
    for (ref, i), it in k.board.pad_items.items():
        if it.net == net and layer in it.layers and \
                core_distance("point", tuple(point), it.core_kind, it.core) - it.radius <= GEOM_EPS:
            return True
    return False


def deep(x):
    return copy.deepcopy(x)


def board1_board():
    return schemas.load_board(BOARD1_INTENT)


def board1_board_of_the_fixtures():
    """board1's intent as it was when the fixture boards were laid: with the thin stubs out of the solenoid driver's
    supply and switch-node pins, which board.toml dropped when V_149 and C_017 left the Power class. The fixtures'
    copper still has them."""
    board = board1_board()
    board["routes"] += [{"id": "u301_vin_stub", "kind": "stub", "pad": "U301.2", "length": 1.0, "width": 0.2,
                         "why": "the fixtures' stub (see the docstring)"},
                        {"id": "u301_coil_p_stub", "kind": "stub", "pad": "U301.13", "length": 1.1, "width": 0.2,
                         "why": "the fixtures' stub (see the docstring)"}]
    return board

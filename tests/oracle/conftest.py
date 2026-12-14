"""Helpers for the oracle's tests: fixture loading and tiny boards built with the synthetic fixtures' own builder."""
import copy
import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
FIXTURES = ROOT / "fixtures"
SYNTHETIC = FIXTURES / "synthetic"

_spec = importlib.util.spec_from_file_location("synthetic_build", SYNTHETIC / "build.py")
BUILD = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(BUILD)

ALL_LAYERS = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
# The channel board: a wall across the middle of the 20 x 20 mm board (a keep-out forbidding tracks and vias on every
# layer, WALL_X wide), open only in a slot of one 0.5 mm grid cell (rows 9.5 to 10.0 mm), where one 0.2 mm track
# passes per layer (a 0.3 mm band of legal track centres)
WALL_X = (9.5, 10.5)
SLOT_Y = (9.5, 10.0)
LEFT_X, RIGHT_X = 3.0, 17.0      # the resistors on each side, on F
ROW_PITCH = 2.5                  # mm between the resistors of one side


def read(path):
    return json.loads(pathlib.Path(path).read_text())


def synthetic(name):
    return read(SYNTHETIC / ("%s.json" % name))


def channel_board(n_nets, slot=SLOT_Y):
    """n_nets nets, each from a resistor left of the wall to one right of it; all must pass the slot (by default
    SLOT_Y, one cell)."""
    parts = {}
    for k in range(n_nets):
        y = BUILD.SIZE / 2.0 + (k - (n_nets - 1) / 2.0) * ROW_PITCH
        parts["RL%d" % k] = BUILD.r0603("F", LEFT_X, y, 0.0, "GND", "S%d" % k)
        parts["RR%d" % k] = BUILD.r0603("F", RIGHT_X, y, 0.0, "S%d" % k, "GND")
    w = WALL_X[1] - WALL_X[0]
    keep = [{"name": "wall above the slot", "layers": ALL_LAYERS, "forbids": ["tracks", "vias"],
             "polygon": BUILD.rect(w, slot[0], sum(WALL_X) / 2.0, slot[0] / 2.0)},
            {"name": "wall below the slot", "layers": ALL_LAYERS, "forbids": ["tracks", "vias"],
             "polygon": BUILD.rect(w, BUILD.SIZE - slot[1], sum(WALL_X) / 2.0, (BUILD.SIZE + slot[1]) / 2.0)}]
    return BUILD.board("channel", parts, {"GND": "Power"}, keepouts=keep)


def without_tracks(snapshot):
    s = copy.deepcopy(snapshot)
    s["tracks"] = []
    return s

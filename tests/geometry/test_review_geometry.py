"""Adversarial tests for the geometry kernel (pcbweave.geometry): each states what the kernel promises and fails
while the kernel breaks that promise. They run without KiCad, on the routed board1 fixture and a one-pad board."""
import copy
import json
import pathlib

import pytest

from pcbweave import schemas, snapshot as S
from pcbweave.geometry import Kernel, raster

ROOT = pathlib.Path(__file__).resolve().parents[2]
BOARD1 = ROOT / "fixtures/board1_rev_c/snapshot.json"
BOARD1_INTENT = ROOT / "fixtures/board1/board.toml"


@pytest.fixture(scope="module")
def board1():
    snap = json.loads(BOARD1.read_text())
    pad_clearance = {r["part"]: r["clearance"]
                     for r in schemas.load_board(BOARD1_INTENT)["rules"].get("pad_clearance", [])}
    return snap, pad_clearance


def test_walls_keep_every_routed_track_connected(board1):
    """raster.py: Walls answers "can net N get from A to B on this layer". Every track of the routed board is legal
    (test_existing_copper_is_legal), so its own two ends are joined by a legal path of its own width: Walls must say
    connected for each. The kernel's own WALL_STEP comment promises that a channel just wide enough for a track is
    not lost between samples."""
    snap, pad_clearance = board1
    k = Kernel(snap, pad_clearance=pad_clearance)
    grid = raster.Grid.over_board(k, raster.WALL_STEP)
    walls, cut = {}, []
    for i, t in enumerate(snap["tracks"]):
        key = (t["net"], t["layer"], t["width"])
        if key not in walls:
            walls[key] = raster.Walls(k, t["net"], t["layer"], width=t["width"], grid=grid)
        if not walls[key].connected(tuple(t["start"]), tuple(t["end"])):
            cut.append((i, t["net"], t["layer"], round(k.existing_track(i).margin, 4)))
    assert cut == [], "%d legal routed tracks reported cut: %s" % (len(cut), cut[:8])


def test_walls_reach_every_signal_pad_of_its_net(board1):
    """raster.Walls.regions_at(pad): the pad is an end the net can leave from. With only locked copper as walls (what
    the cut check uses), a signal pad of the routed board is reachable on its own layer; one that never is would be
    reported cut on every board."""
    snap, pad_clearance = board1
    k = Kernel(snap, copper="locked", pad_clearance=pad_clearance)
    grid = raster.Grid.over_board(k, raster.WALL_STEP)
    walls, never = {}, []
    for ref, part in snap["parts"].items():
        for i, pad in enumerate(part["pads"]):
            if not pad["net"] or pad["net"] in snap["plane_nets"] or pad["kind"] not in ("smd", "connector"):
                continue
            key = (pad["net"], pad["layers"][0])
            if key not in walls:
                walls[key] = raster.Walls(k, pad["net"], pad["layers"][0], grid=grid)
            if not walls[key].regions_at((ref, i)):
                never.append((ref, pad["number"], pad["net"], k.rules.net_class(pad["net"])))
    assert never == [], "signal pads no free cell ever reaches: %s" % never


def test_margin_does_not_depend_on_where_the_spatial_index_buckets_fall():
    """kernel.py: a Verdict's margin is the smallest (distance - required) over the rules, +inf when nothing is within
    reach. Moving a pad and a via together (same offset) must not change it; around_pad sorts sites on it."""
    snap = {"schema": "pcbweave/1", "units": "mm", "source": {"board": "review", "kicad_version": "none"},
            "technology": {"base": "baseline_4layer", "options": ["small_via_050"]}, "intent": None,
            "outline": [[0.0, 0.0], [30.0, 0.0], [30.0, 30.0], [0.0, 30.0]], "cutouts": [],
            "layers": [{"name": n, "face": f, "role": "signal", "plane_net": None}
                       for n, f in (("F.Cu", "F"), ("In1.Cu", None), ("In2.Cu", None), ("B.Cu", "B"))],
            "keepouts": [], "copper_zones": [], "parts": {}, "nets": {"A": {"class": "Default", "pads": [["R1", 0]]}},
            "plane_nets": [], "tracks": [], "vias": [], "unrouted": {}}
    outline = [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]]
    margins = []
    for x0 in (5.0, 5.3):
        s = copy.deepcopy(snap)
        part = {"footprint": "review", "value": "", "face": "F", "x": x0, "y": 10.0, "rotation": 0.0, "fixed": False,
                "fixed_reason": None, "island": None, "courtyard": outline, "courtyard_source": "courtyard",
                "through_hole": False, "paste": [],
                "pads": [{"number": "1", "net": "A", "kind": "smd", "shape": "rect", "size": [1.0, 1.0],
                          "rotation": 0.0, "at": [0.0, 0.0], "x": x0, "y": 10.0, "layers": ["F.Cu"], "drill": None,
                          "outline": outline, "other_face": False}]}
        s["parts"]["R1"] = part
        margins.append(Kernel(s).via((x0 + 1.4, 10.0), "through_060", "X").margin)
    assert margins[0] == margins[1], "same geometry, margins %s" % margins

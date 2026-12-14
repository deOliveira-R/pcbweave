"""The floor plan on board1 (fixtures/board1_rev_c and fixtures/board1/board.toml): the floor
plan's acceptance. Every number is measured by code of its own (conftest's sampling, and measure.py: the placer's
own fit measure of each zone's problem), not read back from the floor plan's rasters."""
import json
import os
import subprocess
import sys


from pcbweave import floorplan, schemas, snapshot as S
from pcbweave.geometry.primitives import points_in_polygon

from . import measure
from .conftest import (BOARD1, BOARD1_HAND_ZONES, BOARD1_INTENT, ROOT, courtyard_centre, off_limits, read,
                       zone_of, zone_samples)

# mm2: the floor plan's area and the placer's usable area are both counted on the placer's grid and stored to
# 0.01 mm2, so they agree to their rounding
AREA_TOL = 0.011


def test_zones_validate(board1_plan):
    schemas.validate("zones", board1_plan.zones)
    assert board1_plan.fits and board1_plan.breakdown["status"] == "fits" and board1_plan.breakdown["problems"] == []


def test_area_is_the_placers_usable_room_and_no_zone_is_above_target(board1, board1_board, board1_plan):
    """Each zone's area is what the placer can use in it (placement's fit measure on the zone's own problem), so a
    zone at its target fill holds its parts by the placer's own count."""
    rows = measure.measure(board1, board1_board, board1_plan.zones)
    stored = {z["name"]: z for z in board1_plan.zones["zones"]}
    for r in rows:
        assert abs(r["area"] - stored[r["zone"]]["area"]) <= AREA_TOL, (r["zone"], r["area"], stored[r["zone"]]["area"])
    over = [(r["zone"], round(r["fill"], 4), r["target_fill"]) for r in measure.over_target(rows)]
    assert not over, over


def test_with_the_flows_decisions_every_zone_holds_its_need_in_the_placers_room(planned, board1_board, planned_plan):
    """The flow's board after its first escape pass (fixtures/board1_planned: sites reserved round the MCU and the
    Tag-Connect, the intents between fixed parts laid): every zone's area is the placer's usable room measured on the
    same decisions, and no zone's need (its demand at its target fill) is more than that room."""
    snap, access, preroutes = planned
    assert planned_plan.fits
    stored = {z["name"]: z for z in planned_plan.zones["zones"]}
    rows = measure.measure(snap, board1_board, planned_plan.zones, access, preroutes)
    for r in rows:
        assert abs(r["area"] - stored[r["zone"]]["area"]) <= AREA_TOL, (r["zone"], r["area"], stored[r["zone"]]["area"])
    assert not measure.over_target(rows), measure.over_target(rows)


def test_decisions_take_room(planned, board1_board, planned_plan):
    """The same zones without the decisions offer more room: reserved sites and locked copper are no room."""
    snap, access, preroutes = planned
    bare = floorplan.score(snap, board1_board, planned_plan.zones)["islands"]
    judged = floorplan.score(snap, board1_board, planned_plan.zones, access, None, preroutes)["islands"]
    assert all(judged[i]["area"] <= bare[i]["area"] for i in judged if judged[i]["zone"])
    assert sum(i["area"] for i in judged.values() if i["zone"]) < sum(i["area"] for i in bare.values() if i["zone"])


def test_zones_lie_on_the_board_clear_of_keepouts(board1, board1_board, board1_plan):
    assert all(outside == 0 and on == 0 for _, outside, on in off_limits(board1, board1_board, board1_plan.zones)), \
        off_limits(board1, board1_board, board1_plan.zones)


def test_zones_keep_the_edge_margin(board1, board1_board, board1_plan):
    from pcbweave.floorplan.masks import _edge_distance
    margin = board1_board["placement"]["edge_margin"]
    for z in board1_plan.zones["zones"]:
        X, Y = zone_samples(z)
        assert _edge_distance(X, Y, [tuple(p) for p in board1["outline"]]).min() >= margin


def test_zones_of_one_face_do_not_overlap(board1_plan):
    zones = board1_plan.zones["zones"]
    for i, a in enumerate(zones):
        X, Y = zone_samples(a)
        for b in zones[i + 1:]:
            if a["face"] == b["face"]:
                assert not points_in_polygon(X, Y, [tuple(p) for p in b["polygon"]]).any(), (a["name"], b["name"])


def test_every_island_with_free_parts_has_a_zone_and_holds_its_fixed_parts(board1, board1_board, board1_plan):
    for name, isl in board1_board["islands"].items():
        free = [r for r in isl["parts"] if not board1["parts"][r]["fixed"]]
        z = zone_of(board1_plan.zones, name)
        assert (z is not None) == bool(free), name
        if z is None:
            continue
        assert z["face"] == isl["face"]
        for r in isl["parts"]:
            if board1["parts"][r]["fixed"]:     # its whole courtyard, sampled, lies in the zone
                X, Y = zone_samples({"polygon": S.courtyard(board1["parts"][r])})
                assert points_in_polygon(X, Y, [tuple(p) for p in z["polygon"]]).all(), (name, r)
                assert S.inside(courtyard_centre(board1["parts"][r]), z["polygon"]), (name, r)


def test_search_is_complete(board1_plan):
    b = board1_plan.breakdown
    assert b["proven_optimal"] and b["score"]["overflow"] == 0.0
    assert abs(b["score"]["total"] - (b["score"]["wire"] + b["weights"]["separation"] * b["score"]["separation"])) < 0.01


def test_deterministic_across_processes(tmp_path, board1_plan):
    """Two runs of the command line with different hash seeds write the same bytes, and the same zones as in-process."""
    outs = []
    for seed in ("1", "2"):
        out = tmp_path / seed
        out.mkdir()
        env = dict(os.environ, PYTHONHASHSEED=seed)
        subprocess.run([sys.executable, "-m", "pcbweave.floorplan", str(BOARD1), "--board", str(BOARD1_INTENT),
                        "-o", str(out / "zones.json")], check=True, cwd=ROOT, env=env, capture_output=True)
        outs.append(((out / "zones.json").read_bytes(), (out / "floorplan.json").read_bytes()))
    assert outs[0] == outs[1]
    assert json.loads(outs[0][0]) == json.loads(json.dumps(board1_plan.zones))

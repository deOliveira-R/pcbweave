"""The floor plan on the 20 x 20 mm synthetic boards: the over-full case resolved, a truly infeasible case reported
with its numbers, fixed parts pinning their islands, separation, reservations, feedback of a lowered target fill,
determinism and the command line."""
import json
import math

import pytest

from pcbweave import floorplan, schemas, snapshot as S
from pcbweave.schemas import technology as T
from pcbweave.floorplan import __main__ as cli
from pcbweave.floorplan import search

from . import measure
from .conftest import (OVERFULL, OVERFULL_ZONES, board, courtyard_centre, off_limits, read, with_islands, zone_of)

PARTS = ["R%d" % k for k in range(1, 11)]          # the synthetic board's ten 0603 resistors, chained by nets N1..N9
VIA = "through_060"                                 # the baseline technology's via


@pytest.fixture(scope="module")
def overfull():
    return read(OVERFULL)


@pytest.fixture(scope="module")
def given_target():
    """The target fill the over-full fixture's hand zone was given."""
    return read(OVERFULL_ZONES)["zones"][0]["target_fill"]


def shoelace(poly):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2


def parts_area(snap, refs):
    return sum(shoelace(S.courtyard(snap["parts"][r])) for r in refs)


def site(id_, frame, at, net=None, status="reserved", serves=()):
    return {"id": id_, "owner": "escape", "status": status, "frame": frame, "at": at, "via_type": VIA,
            "net": net, "serves": [list(x) for x in serves], "stub": None}


def site_area(snap):
    """mm2 of one reserved site: a circle of the via's diameter (docs/CONTRACTS.md zones.json)."""
    return math.pi * (T.resolve(snap["technology"])["via_types"][VIA]["diameter"] / 2) ** 2


def test_the_hand_zone_is_over_full(overfull, given_target):
    """The fixture's 4 x 4 mm zone holds 2.7 times what its target allows: the case the floor plan must resolve."""
    brd = board({"crowd": {"face": "F", "parts": PARTS}}, given_target)
    row = measure.measure(overfull, brd, read(OVERFULL_ZONES))[0]
    assert row["fill"] > 2.5 * given_target


def test_overfull_case_is_resolved(overfull, given_target):
    brd = board({"crowd": {"face": "F", "parts": PARTS}}, given_target)
    r = floorplan.plan(overfull, brd)
    assert r.fits and r.breakdown["status"] == "fits" and r.breakdown["proven_optimal"]
    (row,) = measure.measure(overfull, brd, r.zones)
    assert row["fill"] <= given_target
    assert abs(row["area"] - r.zones["zones"][0]["area"]) < 0.011
    assert off_limits(overfull, brd, r.zones) == [("crowd", 0, 0)]
    assert measure.over_target([row]) == []


def test_truly_infeasible_case_is_reported_with_numbers(overfull, tmp_path):
    """A target so low that the island needs twice the board: reported, with the need and the room, and the least-bad
    plan still written (valid zones.json, its zone over target)."""
    board_area = shoelace(overfull["outline"])
    target = parts_area(overfull, PARTS) / (2 * board_area)
    brd = board({"crowd": {"face": "F", "parts": PARTS}}, target)
    r = floorplan.plan(overfull, brd)
    assert not r.fits and r.breakdown["status"] == "infeasible"
    (problem,) = r.breakdown["problems"]
    face = r.breakdown["faces"]["F"]
    assert face["need"] > 2 * face["room"] * 0.95 and "short" in problem and "%.2f" % face["room"] in problem
    schemas.validate("zones", r.zones)
    assert r.zones["zones"][0]["fill"] > target
    assert r.breakdown["score"]["overflow"] > 0
    assert len(measure.over_target(measure.measure(overfull, brd, r.zones))) == 1
    # the command line says so too
    snap_path, board_path = tmp_path / "s.json", tmp_path / "b.toml"
    snap_path.write_text(json.dumps(overfull))
    board_path.write_text(_toml(brd))
    code = cli.main([str(snap_path), "--board", str(board_path), "-o", str(tmp_path / "zones.json")])
    assert code == cli.EXIT_INFEASIBLE
    assert read(tmp_path / "floorplan.json")["status"] == "infeasible"


def test_interleaved_fixed_parts_are_infeasible(overfull):
    """Island a's fixed parts on both sides of island b's, in x and in y: no straight cut separates them."""
    a, b = PARTS[:2] + PARTS[9:], PARTS[2:9]
    snap = with_islands(overfull, {"a": a, "b": b}, fixed=["R1", "R10", "R3"])
    brd = board({"a": {"face": "F", "parts": a}, "b": {"face": "F", "parts": b}}, 0.5)
    r = floorplan.plan(snap, brd)
    assert not r.fits and r.zones["zones"] == []
    assert "fixed parts on both sides of every cut" in r.breakdown["problems"][0]


def test_fixed_parts_pin_their_islands(overfull):
    a, b = PARTS[:5], PARTS[5:]
    snap = with_islands(overfull, {"a": a, "b": b}, fixed=["R1", "R10"])
    brd = board({"a": {"face": "F", "parts": a}, "b": {"face": "F", "parts": b}}, 0.5)
    r = floorplan.plan(snap, brd)
    assert r.fits
    for ref, island in (("R1", "a"), ("R10", "b")):
        assert S.inside(courtyard_centre(snap["parts"][ref]), zone_of(r.zones, island)["polygon"])
    for row in measure.measure(snap, brd, r.zones):
        assert row["fill"] <= row["target_fill"]


def test_zones_on_both_faces(overfull):
    a, b = PARTS[:5], PARTS[5:]
    snap = with_islands(overfull, {"a": a, "b": b})
    brd = board({"a": {"face": "F", "parts": a}, "b": {"face": "B", "parts": b}}, 0.5)
    r = floorplan.plan(snap, brd)
    assert r.fits and {z["face"] for z in r.zones["zones"]} == {"F", "B"}


def test_separation_keeps_dirty_and_fragile_apart(overfull):
    """Three islands in a chain of nets dirty - fragile - neutral. Without a rule the dirty and fragile zones touch;
    with a range they are put at the two ends, the neutral one between."""
    d, f, n = PARTS[:3], PARTS[3:6], PARTS[6:]
    snap = with_islands(overfull, {"d": d, "f": f, "n": n})
    islands = {"d": {"face": "F", "parts": d, "role": "dirty"}, "f": {"face": "F", "parts": f, "role": "fragile"},
               "n": {"face": "F", "parts": n}}
    free = floorplan.plan(snap, board(islands, 0.5))
    gap = lambda r: search.box_gap(_box(zone_of(r.zones, "d")), _box(zone_of(r.zones, "f")))
    assert gap(free) == 0.0
    rng = 3.0
    apart = floorplan.plan(snap, board(islands, 0.5, separation=[{"dirty": ["d"], "fragile": ["f"], "range": rng}]))
    assert apart.fits and gap(apart) >= rng and apart.breakdown["score"]["separation"] == 0.0


def test_reservations_count_in_their_zone(overfull):
    """A site reserved at a known place is no room: the placer's ground keeps parts off it, so the zone around it
    loses area. A site on a free part moves with it and counts in that part's island's demand. The independent
    measure (the placer's) agrees with zones.json."""
    a, b = PARTS[:5], PARTS[5:]
    snap = with_islands(overfull, {"a": a, "b": b}, fixed=["R1", "R10"])
    near_r1 = [snap["parts"]["R1"]["x"], snap["parts"]["R1"]["y"] + 1.5]
    access = schemas.validate("access", {"schema": "pcbweave-access/1", "technology": snap["technology"], "sites": [
        site("s1", "board", near_r1), site("s2", "R7", [0.0, 1.0], serves=[("R7", 0)]),
        site("s3", "R8", [0.0, 1.0], net=snap["parts"]["R8"]["pads"][0]["net"], status="assigned",
             serves=[("R8", 0)])]})
    one = site_area(snap)
    brd = board({"a": {"face": "F", "parts": a}, "b": {"face": "F", "parts": b}}, 0.5)
    r = floorplan.plan(snap, brd, access=access)
    assert r.fits
    za, zb = zone_of(r.zones, "a"), zone_of(r.zones, "b")
    assert S.inside(near_r1, za["polygon"])
    assert za["demand"]["reservations"] == 0.0 and zb["demand"]["reservations"] == round(one, 2)
    without = floorplan.score(snap, brd, r.zones)["islands"]["a"]["area"]
    assert za["area"] < without
    for row, z in zip(measure.measure(snap, brd, r.zones, access), r.zones["zones"]):
        assert abs(row["area"] - z["area"]) < 0.011 and abs(row["reservations"] - z["demand"]["reservations"]) < 0.01
        assert abs(row["fill"] - z["fill"]) < 1e-3 and row["fill"] <= z["target_fill"]


def test_a_site_on_a_keepout_is_in_no_zone(overfull):
    """A reserved site standing on a keep-out lies in no zone, so it books no zone's room."""
    snap = with_islands(overfull, {"crowd": PARTS})
    centre = [snap["parts"]["R1"]["x"], snap["parts"]["R1"]["y"]]
    keepout = {"part": "R1", "box": [-1.5, -1.0, 1.5, 1.0], "faces": ["F", "B"], "forbids": ["footprints"]}
    brd = board({"crowd": {"face": "F", "parts": PARTS}}, 0.5, keepouts=[keepout])
    access = schemas.validate("access", {"schema": "pcbweave-access/1", "technology": snap["technology"],
                                         "sites": [site("s1", "board", centre)]})
    r = floorplan.plan(snap, brd, access=access)
    assert r.fits and r.zones["zones"][0]["demand"]["reservations"] == 0.0
    assert off_limits(snap, brd, r.zones) == [("crowd", 0, 0)]


def test_lowered_target_fill_is_kept(overfull, given_target):
    """Feedback from placement to the floor plan: a previous zones.json that lowered an island's target fill wins over
    board.toml."""
    brd = board({"crowd": {"face": "F", "parts": PARTS}}, given_target)
    lowered = round(given_target / 2, 4)
    previous = {"schema": "pcbweave-zones/1", "island_target_fill": {"crowd": lowered}, "zones": []}
    r = floorplan.plan(overfull, brd, previous=previous)
    assert r.zones["island_target_fill"] == {"crowd": lowered}
    assert r.zones["zones"][0]["target_fill"] == lowered and r.zones["zones"][0]["fill"] <= lowered


def test_search_budget_is_reported(overfull):
    """A search stopped by its node budget says so: not proven optimal, or no arrangement found within the budget."""
    a, b = PARTS[:5], PARTS[5:]
    snap = with_islands(overfull, {"a": a, "b": b})
    brd = board({"a": {"face": "F", "parts": a}, "b": {"face": "F", "parts": b}}, 0.5)
    full = floorplan.plan(snap, brd)
    assert full.breakdown["proven_optimal"]
    cut = floorplan.plan(snap, brd, budget=full.breakdown["nodes"] - 1)
    assert not cut.breakdown["proven_optimal"] or "budget" in " ".join(cut.breakdown["problems"])


def test_deterministic(overfull):
    a, b = PARTS[:5], PARTS[5:]
    snap = with_islands(overfull, {"a": a, "b": b}, fixed=["R1", "R10"])
    brd = board({"a": {"face": "F", "parts": a}, "b": {"face": "B", "parts": b}}, 0.5)
    one, two = floorplan.plan(snap, brd), floorplan.plan(snap, brd)
    assert json.dumps(one.zones) == json.dumps(two.zones)
    assert json.dumps(one.breakdown) == json.dumps(two.breakdown)


def _box(zone):
    xs, ys = [p[0] for p in zone["polygon"]], [p[1] for p in zone["polygon"]]
    return (min(xs), min(ys), max(xs), max(ys))


def _toml(d, prefix=""):
    """A board dict as TOML, for the command-line test (only the shapes this test file builds)."""
    def val(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, str):
            return json.dumps(v)
        if isinstance(v, list):
            return "[" + ", ".join(val(x) for x in v) + "]"
        if isinstance(v, dict):
            return "{" + ", ".join("%s = %s" % (k, val(x)) for k, x in v.items()) + "}"
        return repr(v)
    lines = []
    for k, v in d.items():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            continue
        if isinstance(v, list) and not v and k in ("keepouts", "separation", "routes"):
            lines.append("%s = []" % k)
            continue
        lines.append("%s = %s" % (k, val(v)))
    return "\n".join(lines) + "\n"


def test_an_island_part_missing_from_the_snapshot_is_an_error(overfull, given_target):
    """A typo or a stale board.toml must not shrink an island's need without a word."""
    brd = board({"crowd": {"face": "F", "parts": PARTS + ["GHOST"]}}, given_target)
    with pytest.raises(ValueError, match="GHOST"):
        floorplan.plan(overfull, brd)


def test_a_previous_target_for_an_unknown_island_is_an_error(overfull, given_target):
    brd = board({"crowd": {"face": "F", "parts": PARTS}}, given_target)
    previous = {"island_target_fill": {"crowd": given_target, "gone": given_target}}
    with pytest.raises(ValueError, match="gone"):
        floorplan.plan(overfull, brd, previous=previous)

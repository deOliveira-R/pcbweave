"""zone_fill: measured against the hand floor plan's recorded fills, and the over-full synthetic zone."""
import copy

import pytest

from pcbweave.checks import zone_fill


def test_overfull_zone_is_flagged(overfull):
    snap, zones = overfull
    r = zone_fill.run(snap, {"zones": zones})
    assert r["status"] == "fail" and r["metrics"]["zones_over_target_fill"] == 1
    (f,) = r["findings"]
    assert f["code"] == "zone_fill.over_target" and f["where"]["zone"] == "crowd" and f["severity"] == "error"
    assert r["metrics"]["max_fill"] > 1.0          # more courtyard than floor: the zone cannot hold its parts


def test_a_zone_enlarged_to_its_need_passes(overfull):
    snap, zones = overfull
    zones = copy.deepcopy(zones)
    zones["zones"][0]["polygon"] = [[0, 0], [19, 0], [19, 19], [0, 19]]
    assert zone_fill.run(snap, {"zones": zones})["status"] == "pass"


def test_measured_fill_follows_the_recorded_one_on_the_real_board(board1, board1_zones):
    """The fixtures' builder measured these fills with the same method: they agree to the grid's accuracy."""
    r = zone_fill.run(board1, {"zones": board1_zones})
    over = {f["where"]["zone"] for f in r["findings"] if f["code"] == "zone_fill.over_target"}
    assert over == {z["name"] for z in board1_zones["zones"] if z["fill"] > z["target_fill"]} == {"switches", "supply"}
    assert r["metrics"]["max_fill"] == pytest.approx(max(z["fill"] for z in board1_zones["zones"]), abs=0.005)
    assert not [f for f in r["findings"] if f["code"] == "zone_fill.stale"]


def test_stale_stored_fill_is_reported(overfull):
    snap, zones = overfull
    zones = copy.deepcopy(zones)
    zones["zones"][0]["fill"] = 0.1
    assert "zone_fill.stale" in {f["code"] for f in zone_fill.run(snap, {"zones": zones})["findings"]}


def test_no_target_anywhere_is_an_error_not_a_default(overfull):
    snap, zones = overfull
    zones = copy.deepcopy(zones)
    del zones["zones"][0]["target_fill"]
    r = zone_fill.run(snap, {"zones": zones})
    assert r["status"] == "fail" and [f["code"] for f in r["findings"]] == ["zone_fill.no_target"]


def test_target_comes_from_the_islands_when_the_zone_has_none(overfull):
    snap, zones = overfull
    zones = copy.deepcopy(zones)
    del zones["zones"][0]["target_fill"]
    zones["island_target_fill"] = {"crowd": 0.4}
    assert zone_fill.run(snap, {"zones": zones})["findings"][0]["code"] == "zone_fill.over_target"


def test_reserved_sites_count_as_demand(overfull):
    snap, zones = overfull
    base = zone_fill.run(snap, {"zones": zones})
    zones = copy.deepcopy(zones)
    zones["zones"][0]["polygon"] = [[0, 0], [19, 0], [19, 19], [0, 19]]
    quiet = zone_fill.run(snap, {"zones": zones})["metrics"]["max_fill"]
    site = {"id": "s", "owner": "escape", "status": "reserved", "frame": "board", "at": [10.0, 10.0],
            "via_type": "through_060", "net": None, "serves": [], "stub": None}
    reserved = zone_fill.run(snap, {"zones": zones, "access": {"sites": [site]}})["metrics"]["max_fill"]
    assert reserved > quiet and base["metrics"]["max_fill"] > quiet

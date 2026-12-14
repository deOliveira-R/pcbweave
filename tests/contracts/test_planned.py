"""The planned board (pcbweave.snapshot.planned): the decisions taken so far put on a snapshot, once, in one place."""
import copy

import pytest

from pcbweave import checks, schemas, snapshot as S

from .conftest import FIXTURES, FREED, SWAPPED, mcu, moved_pinmap, read

@pytest.fixture(scope="module")
def placed():
    return read(FIXTURES / "board1_placed/snapshot.json")


@pytest.fixture(scope="module")
def decisions():
    return {k: read(FIXTURES / "board1_rev_c" / ("%s.json" % k)) for k in ("pinmap", "access", "preroutes")}


def net_on(snapshot, ref, pin):
    return {snapshot["parts"][ref]["pads"][i]["net"] for i in S.pads_numbered(snapshot["parts"][ref], pin)}


def test_everything_on_and_valid(placed, decisions):
    p = S.planned(placed, **decisions)
    schemas.validate("snapshot", p)
    assert p["unrouted"] is None and placed["unrouted"] is not None
    assigned = [s for s in decisions["access"]["sites"] if s["status"] == "assigned"]
    assert sum(v["locked"] for v in p["vias"]) >= len(assigned)
    zones = decisions["preroutes"]["zones"]
    finish = {z["name"] for z in zones if z["stage"] not in S.PLANNED_STAGES}
    assert finish and not finish & {z["name"] for z in p["copper_zones"]}, "finish pours come after routing"
    # the stripped board kept its zones: the plane zones are those, under KiCad's names, not drawn twice
    assert len(p["copper_zones"]) == len(placed["copper_zones"])
    assert len(p["keepouts"]) == len(placed["keepouts"])
    assert placed == read(FIXTURES / "board1_placed/snapshot.json"), "the input is never changed"


def test_planning_twice_changes_nothing(placed, decisions):
    p = S.planned(placed, **decisions)
    assert S.planned(p, **decisions) == p


def test_copper_already_on_the_board_is_not_doubled(decisions):
    """rev_c's own board carries the copper its decision files were migrated from."""
    routed = read(FIXTURES / "board1_rev_c/snapshot.json")
    p = S.planned(routed, **decisions)
    assert (len(p["tracks"]), len(p["vias"]), len(p["copper_zones"])) == \
        (len(routed["tracks"]), len(routed["vias"]), len(routed["copper_zones"]))


def test_origins_name_each_site_and_route(placed, decisions):
    p = S.planned(placed, **decisions)
    o = S.origins(p, decisions["access"], decisions["preroutes"])
    assert len(o["tracks"]) == len(p["tracks"]) and len(o["vias"]) == len(p["vias"])
    for site in decisions["access"]["sites"]:
        w = o["sites"][site["id"]]
        assert o["vias"][w["via"]] == {"from": "access", "site": site["id"]}
        assert p["vias"][w["via"]]["net"] == site["net"] and p["vias"][w["via"]]["locked"]
        assert all(p["tracks"][k]["net"] == site["net"] for k in w["tracks"])
    routes = {t["intent"] for t in decisions["preroutes"]["tracks"]}
    assert routes <= {x.get("route") for x in o["tracks"]}


def test_reserved_sites_are_not_copper(placed, decisions):
    site = dict(decisions["access"]["sites"][0], status="reserved")
    held = {"schema": "pcbweave-access/1", "sites": [site]}
    assert S.planned(placed, access=held)["vias"] == placed["vias"]
    laid = S.planned(placed, access={"schema": "pcbweave-access/1", "sites": [dict(site, status="assigned")]})
    assert len(laid["vias"]) == len(placed["vias"]) + 1


def test_the_pin_map_moves_nets_and_frees_pins(placed, decisions):
    pinmap = moved_pinmap(decisions["pinmap"])
    ref, mapped = mcu(pinmap)
    a = {x["net"]: x["pin"] for x in mapped["assignments"]}
    p = S.planned(placed, pinmap=pinmap)
    schemas.validate("snapshot", p)
    for net in SWAPPED + (FREED,):
        assert net_on(p, ref, a[net]) == {net}
    assert net_on(p, ref, mapped["unused"][-1]) == {None}
    for net in SWAPPED + (FREED,):           # the nets' pad lists follow, in the exporter's order
        assert p["nets"][net]["pads"] == sorted(p["nets"][net]["pads"])
        assert [ref, S.pads_numbered(p["parts"][ref], a[net])[0]] in p["nets"][net]["pads"]


def test_a_pin_map_that_cuts_a_net_off_is_refused(placed, decisions):
    pinmap = copy.deepcopy(decisions["pinmap"])
    _, mapped = mcu(pinmap)
    mapped["assignments"] = [x for x in mapped["assignments"] if x["net"] != FREED]
    with pytest.raises(ValueError, match="no pin to %s" % FREED):
        S.planned(placed, pinmap=pinmap)
    [e] = checks.run_all(placed, {"pinmap": pinmap}, only=["congestion"])
    assert e["status"] == "error" and FREED in e["summary"]


def test_a_pin_map_naming_an_unknown_net_is_refused(placed, decisions):
    pinmap = copy.deepcopy(decisions["pinmap"])
    _, mapped = mcu(pinmap)
    a = {x["net"]: x for x in mapped["assignments"]}
    a[FREED]["pin"] = mapped["unused"][0]
    mapped["assignments"].append({"net": "NOT_A_NET", "pin": mapped["unused"][1], "function": "gpio", "fixed": False,
                                  "escape": None})
    with pytest.raises(ValueError, match="NOT_A_NET"):
        S.planned(placed, pinmap=pinmap)


def test_sites_follow_the_placement(placed, decisions):
    """A site in a part's frame is laid where the placement puts the part, not where the snapshot had it."""
    ref, _ = mcu(decisions["pinmap"])
    part = placed["parts"][ref]
    pad = part["pads"][0]
    site = {"id": "held", "owner": "escape", "status": "assigned", "frame": ref, "at": pad["at"],
            "via_type": "through_060", "net": pad["net"], "serves": [[ref, 0]], "stub": None}
    access = {"schema": "pcbweave-access/1", "sites": [site]}
    shift = 1.0
    p = S.planned(placed, placement={ref: [part["x"] + shift, part["y"], part["rotation"]]}, access=access)
    assert p["vias"][-1]["at"] == [S.r6(pad["x"] + shift), pad["y"]]


def test_the_checks_and_the_report_judge_the_planned_board(placed, decisions):
    """congestion, via_density and the report's quality figures read the decisions' copper: on the stripped board
    with rev_c's decisions they see the vias and tracks the bare board does not have."""
    from pcbweave.report import build
    full_board = S.planned(placed, **decisions)
    names = ["congestion", "via_density"]
    bare = {e["check"]: e for e in checks.run_all(placed, {}, only=names)}
    full = {e["check"]: e for e in checks.run_all(placed, decisions, only=names)}
    assert bare["via_density"]["metrics"]["vias"] == len(placed["vias"])
    assert full["via_density"]["metrics"]["vias"] == len(full_board["vias"]) > len(placed["vias"])
    # locked copper takes routing room: the congestion map of the planned board is fuller than the bare board's
    assert full["congestion"]["metrics"]["total_overflow_tracks"] > bare["congestion"]["metrics"]["total_overflow_tracks"]
    quality = build(placed, decisions, only=names)["quality"]
    assert quality["via_count"] == len(full_board["vias"]) > len(placed["vias"])
    assert quality["track_length_mm"] > build(placed, {}, only=names)["quality"]["track_length_mm"]

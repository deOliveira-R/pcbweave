"""Zones not placed yet stand at their centre (park), whether a zone's parts fit (fit), and board.toml rows as blocks
through the problem builder, warm starts included."""
import copy

import pytest

from pcbweave import snapshot as S
from pcbweave.geometry.primitives import point_in_polygon
from pcbweave.placement import congestion, fit, problem as P, rows as R

from .conftest import QUICK, intent, read

L_SHAPE = [[2, 2], [18, 2], [18, 6], [6, 6], [6, 18], [2, 18]]     # not convex: its centroid lies outside it


def zones_of(*zs):
    return {"schema": "pcbweave-zones/1", "source": "test", "zones": list(zs)}


def zone(name, polygon, islands, face="F", **extra):
    return dict(name=name, face=face, polygon=polygon, islands=islands, **extra)


def test_zone_centre_is_inside_even_when_not_convex():
    x, y = P.zone_centre(L_SHAPE)
    assert point_in_polygon(x, y, L_SHAPE)
    assert P.zone_centre([[0, 0], [10, 0], [10, 4], [0, 4]]) == pytest.approx((5.0, 2.0), abs=P.CENTRE_STEP)


def test_park_puts_a_zones_parts_at_its_centre_on_its_face():
    snap = read("overfull_zone.json")
    z = zone("crowd", L_SHAPE, ["crowd"], face="B")
    parked = P.park(snap, zones_of(z), ["crowd"])
    cx, cy = P.zone_centre(L_SHAPE)
    for ref, p in parked["parts"].items():
        box = P._box(S.courtyard(p))
        assert p["face"] == "B" and p["rotation"] == snap["parts"][ref]["rotation"]
        assert ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) == pytest.approx((cx, cy))
    assert P.park(snap, zones_of(z), []) == snap


def test_fit_measures_usable_room():
    """overfull_zone: ten 0603 courtyards (43 mm^2) in a 4 x 4 mm zone: certainly too many. The same parts in the
    whole 20 x 20 mm board fit, and a zone narrower than any courtyard holds none of them."""
    snap = read("overfull_zone.json")
    crowd = read("overfull_zone.zones.json")
    m = fit.measure(P.build(snap, intent(), crowd, zone="crowd")["problem"])
    assert m["usable"] <= 16.0 and m["courtyards"] == pytest.approx(10 * 2.96 * 1.46, abs=0.1)
    assert m["with_gap"] > m["courtyards"] and m["nowhere"] == []
    assert m["cells"] == pytest.approx(10 * 11 * 5 * 0.25 ** 2, abs=0.01)  # 2.96 x 1.46 holds at least 11 x 5 centres
    assert fit.verdict(m, []).startswith("does not fit by %.2f mm2" % (m["cells"] - m["usable"]))
    near = dict(m, usable=m["cells"] + 0.01, reach=m["cells_with_gap"] + 0.01)    # courtyards above usable: no proof
    assert near["courtyards"] > near["usable"] and fit.verdict(near, ["R1"]).startswith("no legal placement")
    gapped = dict(near, reach=m["cells_with_gap"] - 1.0)            # the gaps do not fit round them
    assert fit.verdict(gapped, ["R1"]).startswith("does not fit by 1.00 mm2: its courtyards with half the gap")
    wide = zones_of(zone("crowd", [[0, 0], [20, 0], [20, 20], [0, 20]], ["crowd"]))
    roomy = fit.measure(P.build(snap, intent(), wide, zone="crowd")["problem"])
    assert roomy["usable"] > roomy["with_gap"] and fit.verdict(roomy, []) == "fits"
    assert fit.verdict(roomy, ["R1"]).startswith("no legal placement found")
    slot = zones_of(zone("crowd", [[2, 2], [18, 2], [18, 3], [2, 3]], ["crowd"]))
    none = fit.measure(P.build(snap, intent(), slot, zone="crowd")["problem"])
    assert none["usable"] == 0 and len(none["nowhere"]) == 10
    assert fit.verdict(none, []).startswith("does not fit: R1, R10")


def test_feedback_lowers_the_target_of_a_zone_that_kept_illegal_parts():
    m = {"usable": 20.0, "courtyards": 25.0, "with_gap": 40.0, "cells": 19.0, "cells_with_gap": 30.0, "reach": 31.0,
         "nowhere": []}
    z = zone("crowd", L_SHAPE, ["a", "b"], target_fill=0.5, fill=0.45)
    back = fit.feedback(z, m, ["R1"], 0.6)
    want = round(min(0.5, 0.45 * fit.PACKING * 20.0 / 40.0), 3)
    assert back == {"a": {"target_fill": want, "why": fit.verdict(m, ["R1"])},
                    "b": {"target_fill": want, "why": fit.verdict(m, ["R1"])}}
    assert fit.feedback(z, dict(m, usable=60.0), [], 0.6) == {}


def row_board(order=None):
    """overfull_zone's ten resistors in the whole board, R1..R4 a row along -y at a 2 mm pitch."""
    snap = read("overfull_zone.json")
    zs = zones_of(zone("crowd", [[0, 0], [20, 0], [20, 20], [0, 20]], ["crowd"]))
    row = {"name": "status", "parts": ["R1", "R2", "R3", "R4"], "axis": "-y", "pitch": 2.0, "kind": "hand"}
    return snap, zs, intent(rows=[row]), row


def test_build_places_a_row_as_one_block():
    snap, zs, board, row = row_board()
    built = P.build(snap, board, zs, zone="crowd")
    prob, ref = built["problem"], R.block_ref(row)
    assert set(built["blocks"]) == {ref} and built["rows_not_formed"] == []
    assert not set(row["parts"]) & set(prob["parts"]) and list(prob["parts"][ref]["geom"]) == [str(R.BLOCK_ROT)]
    assert set(built["free"]) == set(snap["parts"])              # free names the members, never the block
    info = built["blocks"][ref]
    for n, pins in prob["nets"].items():                       # every member pad now on the block, same net
        for part, k in pins:
            assert prob["parts"][part]["pad_nets"][k] == n
    assert sum(len(p) for p in prob["nets"].values()) == sum(len(v["pads"]) for v in snap["nets"].values())
    # R1 fixed: the row cannot be formed, R2..R4 move alone
    fixed = copy.deepcopy(snap)
    fixed["parts"]["R1"]["fixed"] = True
    built = P.build(fixed, board, zs, zone="crowd")
    assert built["blocks"] == {} and built["rows_not_formed"] == ["status"]
    assert info["members"] == row["parts"]


def test_warm_start_puts_a_block_where_its_members_are():
    snap, zs, board, row = row_board()
    built = P.build(snap, board, zs, zone="crowd")
    best = congestion.place(built["problem"], built["blocks"], board["rows"], seeds=1, recipe=QUICK)
    order = best["rows"]["status"]
    again = P.build(snap, board, zs, zone="crowd", row_orders={"status": order})
    P.start_at(again["problem"], again, best["placement"])
    expanded = R.expand({r: [p["x"], p["y"], p["rot"]] for r, p in again["problem"]["parts"].items()},
                        again["blocks"], {"status": order})
    for r in snap["parts"]:
        assert expanded[r] == pytest.approx(best["placement"][r]), r

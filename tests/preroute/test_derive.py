"""Pre-routes derived from intents on the synthetic QFN board: every kind, legal, on the 45-degree grid,
deterministic, and following a part that moves."""
import math

import pytest

from pcbweave import schemas
from pcbweave import snapshot as S
from pcbweave.geometry.kernel import GEOM_EPS
from pcbweave.preroute import derive as D
from pcbweave.preroute.derive import OWNER, derive, grow, verify
from pcbweave.schemas import technology as T

from .conftest import FIXTURES, angle_on_grid, deep, inside_pad_of, qfn_intent, qfn_pin, read


@pytest.fixture(scope="module")
def derived():
    snap = read(FIXTURES / "synthetic/qfn16_lower_face.json")
    board = qfn_intent(snap)
    pre, acc, log = derive(snap, board)
    return snap, board, pre, acc, log


def test_every_kind_is_derived_and_valid(derived):
    snap, board, pre, acc, log = derived
    status = {e["route"]: e["status"] for e in log}
    assert status == {r["id"]: ("elsewhere" if r["kind"] == "escape" else "ok") for r in board["routes"]}, log
    schemas.validate("preroutes", pre)
    schemas.validate("access", acc)


def test_every_item_is_legal(derived):
    snap, board, pre, acc, log = derived
    assert verify(snap, pre, acc, board) == []


def test_paths_run_at_45_degrees_and_end_on_their_pads(derived):
    snap, board, pre, acc, log = derived
    for t in pre["tracks"]:
        if t["intent"] not in ("a1_cross", "b1_down", "d_pair"):
            continue
        pts = t["points"]
        for a, b in zip(pts[:-2], pts[1:-1]):
            assert angle_on_grid(a, b), (t, a, b)
        # the last leg is on the grid, or lies inside the pad it ends on (the straight run to the pad's centre)
        a, b = pts[-2], pts[-1]
        assert angle_on_grid(a, b) or (inside_pad_of(snap, a, t["net"], t["layer"]) and
                                       inside_pad_of(snap, b, t["net"], t["layer"])), t


def test_a_face_change_is_one_via_and_joins_both_pads(derived):
    snap, board, pre, acc, log = derived
    tracks = [t for t in pre["tracks"] if t["intent"] == "a1_cross"]
    vias = [v for v in pre["vias"] if v["intent"] == "a1_cross"]
    assert len(vias) == 1 and {t["layer"] for t in tracks} == {"B.Cu", "F.Cu"}
    b = next(t for t in tracks if t["layer"] == "B.Cu")
    f = next(t for t in tracks if t["layer"] == "F.Cu")
    assert b["points"][-1] == vias[0]["at"] == f["points"][0]
    u1 = snap["parts"]["U1"]
    start = next(q for q in u1["pads"] if q["net"] == "A1")
    assert b["points"][0] == [start["x"], start["y"]]
    r1 = snap["parts"]["R1"]["pads"][0]
    assert f["points"][-1] == [r1["x"], r1["y"]]
    assert vias[0]["via_type"] == "through_060"          # the Default class's via in baseline_4layer


def test_derivation_is_deterministic(qfn):
    board = qfn_intent(qfn)
    assert derive(deep(qfn), board) == derive(deep(qfn), board)


def test_stub_points_away_from_the_part(derived):
    snap, board, pre, acc, log = derived
    t, = [t for t in pre["tracks"] if t["intent"] == "b3_stub"]
    part = snap["parts"]["R6"]
    pad = part["pads"][0]
    (x0, y0), (x1, y1) = t["points"]
    assert (x0, y0) == (pad["x"], pad["y"])
    assert math.isclose(math.dist((x0, y0), (x1, y1)), 0.8, abs_tol=1e-6)
    assert math.dist((x1, y1), (part["x"], part["y"])) > math.dist((x0, y0), (part["x"], part["y"]))


def test_link_ends_with_its_approach_leg(derived):
    snap, board, pre, acc, log = derived
    t, = [t for t in pre["tracks"] if t["intent"] == "c3_link"]
    r9 = next(q for q in snap["parts"]["R9"]["pads"] if q["net"] == "C3")
    assert t["points"][-1] == [r9["x"], r9["y"]]
    # the last leg is the approach: about `approach` long (within a grid cell's half diagonal)
    assert abs(math.dist(t["points"][-2], t["points"][-1]) - 0.5) <= 0.05


def test_via_sites_belong_to_this_step(derived):
    snap, board, pre, acc, log = derived
    own = [s for s in acc["sites"] if s["intent"] == "c1_gnd"]
    assert len(own) == 1 and own[0]["owner"] == OWNER and own[0]["status"] == "assigned"
    c1 = snap["parts"]["C1"]["pads"][1]
    assert own[0]["at"] == [c1["x"], c1["y"]] and own[0]["serves"] == [["C1", 1]]
    row = [s for s in acc["sites"] if s["intent"] == "vcc_vias"]
    assert len(row) == 2 and all(s["net"] == "VCC" for s in row)
    vcc = snap["parts"]["C1"]["pads"][0]
    for s in row:       # each via carries its leg from the pad centre as its stub (CONTRACTS section 7)
        assert s["serves"] == [["C1", 0]] and s["stub"]["width"] == 0.4
        assert s["stub"]["points"] == [[vcc["x"], vcc["y"]], s["at"]]
    # only the row track joining the two vias, which serves no pad, is a pre-route
    t, = [t for t in pre["tracks"] if t["intent"] == "vcc_vias"]
    assert t["width"] == 0.4 and t["points"] == [s["at"] for s in row]


def test_other_owners_sites_are_kept(qfn):
    board = qfn_intent(qfn)
    other = {"id": "kept", "owner": "plane", "status": "assigned", "frame": "board", "at": [2.0, 18.0],
             "via_type": "through_060", "net": "GND", "serves": [], "stub": None}
    stale = dict(other, id="stale", owner=OWNER)
    access = {"schema": "pcbweave-access/1", "technology": qfn["technology"], "sites": [other, stale]}
    _, acc, _ = derive(qfn, board, access)
    ids = [s["id"] for s in acc["sites"]]
    assert "kept" in ids and "stale" not in ids


def test_areas(derived):
    snap, board, pre, acc, log = derived
    ko = [k for k in pre["keepouts"] if k["intent"] == "quiet"]
    assert len(ko) == 2 and all(k["layers"] == ["In2.Cu"] and k["forbids"] == ["tracks"] for k in ko)
    for k in ko:
        ref = k["name"].split()[-1]
        court = S.courtyard(snap["parts"][ref])
        # every courtyard corner lies inside the grown keep-out, at least the margin from its edge
        xs, ys = [p[0] for p in k["polygon"]], [p[1] for p in k["polygon"]]
        assert all(min(xs) + 0.2 - 1e-6 <= p[0] <= max(xs) - 0.2 + 1e-6 and
                   min(ys) + 0.2 - 1e-6 <= p[1] <= max(ys) - 0.2 + 1e-6 for p in court)
    area, = [z for z in pre["zones"] if z["intent"] == "vcc_area"]
    assert area["stage"] == "finish" and area["net"] == "VCC" and area["layers"] == ["B.Cu"]
    plane, = [z for z in pre["zones"] if z["intent"] == "plane"]
    assert plane["stage"] == "plane" and plane["polygon"] == snap["outline"]


def test_grow_square():
    sq = [[0, 0], [1, 0], [1, 1], [0, 1]]
    g = grow(sq, 0.5)
    assert sorted(map(tuple, g)) == sorted([(-0.5, -0.5), (1.5, -0.5), (1.5, 1.5), (-0.5, 1.5)])


def test_pre_route_follows_a_moved_part(qfn):
    """Move the end part by 1 mm: the pre-route is derived again from the new pads and ends on them."""
    board = {"routes": [r for r in qfn_intent(qfn)["routes"] if r["id"] == "b1_down"]}
    pre0, _, _ = derive(qfn, board)
    moved = deep(qfn)
    r4 = moved["parts"]["R4"]
    S.place_part(moved, "R4", r4["x"] + 1.0, r4["y"], r4["rotation"])
    pre1, acc1, log1 = derive(moved, board)
    assert log1[0]["status"] == "ok"
    old, new = qfn["parts"]["R4"]["pads"][0], moved["parts"]["R4"]["pads"][0]
    assert pre0["tracks"][-1]["points"][-1] == [old["x"], old["y"]]
    assert pre1["tracks"][-1]["points"][-1] == [new["x"], new["y"]]
    assert new["x"] - old["x"] == pytest.approx(1.0)
    assert verify(moved, pre1, acc1, board) == []


def test_a_wrong_net_is_refused(qfn):
    board = {"routes": [{"id": "bad", "kind": "path", "net": "A2", "through": ["R1.1", "R2.1"],
                         "layers": ["F.Cu"], "why": "R1.1 is A1"}]}
    _, _, log = derive(qfn, board)
    assert log[0]["status"] == "failed" and "carries net A1" in log[0]["note"]


def test_a_stub_leaves_away_from_the_body_whatever_the_footprint_origin(qfn):
    """A footprint whose origin is its pin 1 (as on headers and many connectors): the stub still points away from
    the body's centre, the same way as when the origin is the body's centre."""
    board = {"routes": [{"id": "st", "kind": "stub", "pad": "R6.1", "length": 0.8, "width": 0.2, "why": "a stub"}]}
    pre0, _, log0 = derive(qfn, board)
    shifted = deep(qfn)
    first = shifted["parts"]["R6"]["pads"][0]["at"][0]
    for q in shifted["parts"]["R6"]["pads"]:          # same copper on the board, origin moved onto pad 1
        q["at"] = [q["at"][0] - first, q["at"][1]]
    pre1, _, log1 = derive(shifted, board)
    assert log0[0]["status"] == log1[0]["status"] == "ok", (log0, log1)
    assert pre0["tracks"] == pre1["tracks"]


def test_the_vias_of_one_run_keep_their_holes_apart(qfn):
    """A run over three layers changes layer twice: its two vias keep the technology's hole-to-hole distance
    (the kernel does not see a run's own vias, so the search keeps them apart itself)."""
    tech = T.resolve(qfn["technology"])
    board = {"routes": [{"id": "three", "kind": "path", "net": "A1", "through": ["U1.%s" % qfn_pin(qfn, "A1"), "R1.1"],
                         "layers": ["B.Cu", "In2.Cu", "F.Cu"], "why": "two layer changes"}]}
    pre, acc, log = derive(qfn, board)
    assert log[0]["status"] == "ok", log
    vias = pre["vias"]
    assert len(vias) == 2
    vt = tech["via_types"][vias[0]["via_type"]]
    assert math.dist(vias[0]["at"], vias[1]["at"]) >= vt["drill"] + tech["rules"]["min_hole_to_hole"] - GEOM_EPS
    assert verify(qfn, pre, acc, board) == []


def test_copper_that_still_walls_a_pad_in_is_not_laid(qfn, monkeypatch):
    """When every re-search still walls a pad in, the intent fails and lays nothing. (The walled-in verdict is forced
    here, so this tests what derive() does with it; the cut check's own verdicts are tested in test_checks.py.)"""
    from pcbweave.preroute import derive as D
    board = {"routes": [r for r in qfn_intent(qfn)["routes"] if r["id"] == "a1_cross"]}
    monkeypatch.setattr(D, "_new_walls", lambda ctx, got: [("R2", 0)])
    pre, _, log = derive(qfn, board)
    assert log[0]["status"] == "failed" and "walls in R2.1" in log[0]["note"]
    assert pre["tracks"] == [] and pre["vias"] == []


def test_a_path_that_names_a_travel_layer_leaves_its_pads_face_at_once(qfn, monkeypatch):
    """Three layers: the path travels on the middle one; the first and last only take it off its pads and back
    (derive.access_weights). Without that price the run stays on the face as long as its length allows."""
    route = {"id": "b1_under", "kind": "path", "net": "B1", "through": ["U1.%s" % qfn_pin(qfn, "B1"), "R4.1"],
             "layers": ["B.Cu", "In2.Cu", "B.Cu"], "width": 0.15, "why": "travels on the inner layer"}

    def on_face():
        pre, _, log = D.derive(qfn, {"routes": [route]})
        assert [e["status"] for e in log] == ["ok"], log
        assert len(pre["vias"]) == 2 and [t["layer"] for t in pre["tracks"]] == ["B.Cu", "In2.Cu", "B.Cu"]
        return sum(math.dist(a, b) for t in pre["tracks"] if t["layer"] == "B.Cu"
                   for a, b in zip(t["points"], t["points"][1:]))
    priced = on_face()
    monkeypatch.setattr(D, "ACCESS_WEIGHT", 0.0)
    assert priced < on_face()
    assert D.access_weights(["B.Cu"]) is None and D.access_weights(["B.Cu", "F.Cu"]) is None


def test_copper_with_one_place_only_is_derived_before_copper_a_search_can_bend(derived):
    """A stub and a via in a pad have no choice of place, a path has: the first are laid first (each group in
    board.toml's order), so a searched track never takes the only place of a rigid one."""
    _, board, _, _, log = derived
    kinds = {r["id"]: r["kind"] for r in board["routes"]}
    copper = [e["route"] for e in log if e["kind"] in D.COPPER_KINDS]
    rigid = [r["id"] for r in board["routes"] if r["kind"] in D.RIGID_KINDS]
    searched = [r["id"] for r in board["routes"] if r["kind"] in D.COPPER_KINDS and r["kind"] not in D.RIGID_KINDS]
    assert rigid and searched and board["routes"].index(next(r for r in board["routes"] if r["id"] == searched[0])) \
        < board["routes"].index(next(r for r in board["routes"] if r["id"] == rigid[0]))   # the intent lists a path first
    assert copper == rigid + searched and all(kinds[i] in D.RIGID_KINDS for i in copper[:len(rigid)])

"""The trim's pure core on the synthetic QFN board (U1 on B, resistors on both faces, a GND plane on In1), with
router and planned copper added by hand."""
import copy

from pcbweave import schemas
from pcbweave.finish import trim
from pcbweave.finish.copper import Copper

from .conftest import TECH, pad_at, track, via

PRE = "pcbweave-preroutes/1"


def access_doc(*sites):
    doc = {"schema": "pcbweave-access/1", "technology": {"base": "baseline_4layer", "options": []}, "sites": list(sites)}
    return schemas.validate("access", doc)


def site(id_, owner, net, at, stub_from, serves):
    return {"id": id_, "owner": owner, "status": "assigned", "frame": "board", "at": list(at), "via_type": "through_060",
            "net": net, "serves": [list(serves)], "stub": {"layer": "B.Cu", "width": 0.2, "points": [list(stub_from),
                                                                                                    list(at)]}}


def applied(snap, edits):
    """The snapshot with the edits made (as kicad_finish.py trim makes them on the board)."""
    out = copy.deepcopy(snap)
    same = lambda t, e: (t["net"], t["layer"]) == (e["net"], e["layer"]) and \
        sorted(map(tuple, (t["start"], t["end"]))) == sorted(map(tuple, (e["start"], e["end"])))  # noqa: E731
    for e in edits["shorten"]:
        t = next(t for t in out["tracks"] if same(t, e))
        t["start"], t["end"] = e["to_start"], e["to_end"]
    for e in edits["remove_tracks"]:
        out["tracks"].remove(next(t for t in out["tracks"] if same(t, e)))
    for e in edits["remove_vias"]:
        out["vias"].remove(next(v for v in out["vias"] if v["net"] == e["net"] and v["at"] == e["at"]))
    return out


def test_a_stub_is_shortened_to_its_last_joint(qfn):
    a = pad_at(qfn, "R1", "1")
    track(qfn, "A1", "F.Cu", a, (1.0, a[1]))                   # runs past the joint and ends on nothing
    track(qfn, "A1", "F.Cu", (2.5, a[1]), (2.5, 12.0))          # joins it in its middle
    via(qfn, "A1", (2.5, 12.0))
    track(qfn, "A1", "B.Cu", (2.5, 12.0), pad_at(qfn, "U1", "1"))
    edits, rec = trim.plan(qfn, technology=TECH)
    assert edits["remove_tracks"] == [] and edits["remove_vias"] == []
    assert edits["shorten"] == [{"net": "A1", "layer": "F.Cu", "start": list(a), "end": [1.0, a[1]],
                                 "to_start": list(a), "to_end": [2.5, a[1]]}]
    assert rec["shortened"] == 1 and rec["left"] == []


def test_a_via_on_one_layer_goes_and_then_its_track(qfn):
    a = pad_at(qfn, "R2", "1")
    track(qfn, "A2", "F.Cu", a, (6.5, a[1]))
    via(qfn, "A2", (6.5, a[1]))
    edits, rec = trim.plan(qfn, technology=TECH)
    assert edits["remove_vias"] == [{"net": "A2", "at": [6.5, a[1]]}]
    assert [e["net"] for e in edits["remove_tracks"]] == ["A2"]
    assert [x["was"] for x in rec["removed_vias"] + rec["removed_tracks"]] == ["router", "router"]


def test_a_segment_joined_in_its_middle_keeps_the_stretch_between_its_joints(qfn):
    track(qfn, "GND", "B.Cu", (13.0, 3.0), (17.0, 3.0))       # both ends on nothing, two plane vias on it
    via(qfn, "GND", (14.0, 3.0))
    via(qfn, "GND", (16.0, 3.0))
    track(qfn, "GND", "B.Cu", (13.0, 1.5), (17.0, 1.5))       # one via on it only: does nothing
    via(qfn, "GND", (15.0, 1.5))
    edits, rec = trim.plan(qfn, technology=TECH)
    assert [(e["to_start"], e["to_end"]) for e in edits["shorten"]] == [([14.0, 3.0], [16.0, 3.0])]
    assert [e["start"] for e in edits["remove_tracks"]] == [[13.0, 1.5]]
    # without its track the via joins the plane alone: one layer
    assert edits["remove_vias"] == [{"net": "GND", "at": [15.0, 1.5]}]


def test_an_unused_way_out_goes_and_plan_copper_stays(qfn):
    b2, c2 = pad_at(qfn, "U1", "6"), pad_at(qfn, "U1", "10")
    escape = site("U1.6", "escape", "B2", (7.0, b2[1]), b2, ("U1", 5))
    planned = site("c2_row.0", "preroute", "C2", (c2[0], 7.0), c2, ("U1", 9))
    for s in (escape, planned):
        via(qfn, s["net"], s["at"], locked=True)
        track(qfn, s["net"], "B.Cu", s["stub"]["points"][0], s["at"], locked=True)
    b3 = pad_at(qfn, "R6", "1")
    track(qfn, "B3", "F.Cu", b3, (b3[0], 18.0), locked=True)
    pre = {"schema": PRE, "tracks": [{"intent": "b3_stub", "net": "B3", "layer": "F.Cu", "width": 0.2,
                                      "points": [list(b3), [b3[0], 18.0]]}], "vias": []}
    edits, rec = trim.plan(qfn, access_doc(escape, planned), pre, TECH)
    assert edits["remove_vias"] == [{"net": "B2", "at": [7.0, b2[1]]}]
    assert [e["net"] for e in edits["remove_tracks"]] == ["B2"]
    assert rec["removed_vias"][0]["was"] == "access site U1.6 (owner escape)"
    assert sorted(x["why"] for x in rec["left"]) == ["access site c2_row.0 (owner preroute)", "pre-route of b3_stub"]
    # without access.json no locked copper is known to be a way out: nothing locked is touched
    edits, rec = trim.plan(qfn, None, pre, TECH)
    assert edits == {"remove_vias": [], "remove_tracks": [], "shorten": []}
    assert {x["why"] for x in rec["left"]} == {"locked copper no decision names", "pre-route of b3_stub"}


def test_the_trim_is_a_fixpoint(qfn):
    a = pad_at(qfn, "R1", "1")
    track(qfn, "A1", "F.Cu", a, (1.0, a[1]))
    track(qfn, "A1", "F.Cu", (2.5, a[1]), (2.5, 12.0))
    via(qfn, "A1", (2.5, 12.0))                                # joins F only
    edits, _ = trim.plan(qfn, technology=TECH)
    after = applied(qfn, edits)
    assert trim.plan(after, technology=TECH)[0] == {"remove_vias": [], "remove_tracks": [], "shorten": []}
    # the via went, then the track to it, then the stub from the pad that led only there
    assert after["tracks"] == [] and after["vias"] == []


def test_a_plane_and_a_pad_join_a_via(qfn):
    g = pad_at(qfn, "R1", "2")
    track(qfn, "GND", "F.Cu", g, (2.0, g[1]))
    via(qfn, "GND", (2.0, g[1]))                               # F track and the In1 plane: two layers
    cu = Copper(qfn, TECH)
    [v] = cu.vias["GND"].values()
    assert cu.via_layers(v) == ["F.Cu", "In1.Cu"]
    assert trim.plan(qfn, technology=TECH)[0]["remove_vias"] == []

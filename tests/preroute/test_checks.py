"""The two checks on locked copper: cut (no pad walled in) and locked_ends (every end on its own net)."""
from pcbweave import checks
from pcbweave.checks import cut, locked_ends
from pcbweave.preroute.derive import derive

from .conftest import deep, qfn_intent


def run(module, snap, **decisions):
    return checks.run_all(snap, decisions, only=[module.__name__.rsplit(".", 1)[-1]])[0]


def test_the_walled_in_net_is_caught(locked_wall):
    """The synthetic ring of locked VCC copper on B.Cu around R1's SIG pad: SIG cannot leave on B.Cu and no via fits
    inside the ring."""
    e = run(cut, locked_wall)
    assert e["status"] == "fail"
    f, = e["findings"]
    assert f["code"] == "cut.walled_in" and f["where"]["pad"] == ["R1", 1] and f["where"]["net"] == "SIG"
    assert f["where"]["layer"] == "B.Cu" and e["metrics"]["pads_walled_in"] == 1


def test_an_opening_in_the_wall_is_a_way_out(locked_wall):
    """Remove one side of the ring: SIG gets out on B.Cu."""
    snap = deep(locked_wall)
    snap["tracks"] = snap["tracks"][:-1]
    assert run(cut, snap)["status"] == "pass"


def test_unlocked_copper_is_not_a_wall(locked_wall):
    snap = deep(locked_wall)
    for t in snap["tracks"]:
        t["locked"] = False
    e = run(cut, snap)
    assert e["status"] == "pass" and e["metrics"]["pads_examined"] == 0       # no locked copper: nothing to wall in


def test_a_wall_given_as_pre_routes_is_caught(locked_wall):
    """The same ring, given as preroutes.json instead of the snapshot's own copper."""
    snap = deep(locked_wall)
    ring = snap["tracks"]
    snap["tracks"] = []
    pre = {"schema": "pcbweave-preroutes/1", "vias": [],
           "tracks": [{"intent": "ring", "net": t["net"], "layer": t["layer"], "width": t["width"],
                       "points": [t["start"], t["end"]]} for t in ring]}
    assert run(cut, snap)["status"] == "pass"
    assert run(cut, snap, preroutes=pre)["findings"][0]["where"]["pad"] == ["R1", 1]


def test_a_stale_track_on_a_foreign_pad_is_caught(locked_wall):
    """A locked track left from R3's VCC pad to where a GND pad now stands (its part moved): a short."""
    snap = deep(locked_wall)
    snap["tracks"] = []
    vcc, gnd = snap["parts"]["R3"]["pads"]
    snap["tracks"].append({"net": "VCC", "layer": "B.Cu", "width": 0.2, "start": [vcc["x"], vcc["y"] - 2.0],
                           "end": [vcc["x"], vcc["y"]], "locked": True})
    assert run(locked_ends, snap)["status"] == "fail"          # its far end leads nowhere
    snap["tracks"][0]["start"] = [gnd["x"], gnd["y"]]
    e = run(locked_ends, snap)
    assert e["status"] == "fail" and e["metrics"]["foreign_pad_ends"] == 1 and e["metrics"]["open_ends"] == 0
    f, = e["findings"]
    assert f["code"] == "locked_ends.foreign_pad" and f["where"]["pad"] == ["R3", 1] and f["where"]["track"] == 0


def test_the_synthetic_ring_has_clean_ends(locked_wall):
    """The ring's ends: one on its own VCC pad, the rest joined to each other."""
    e = run(locked_ends, locked_wall)
    assert e["status"] == "pass", e["findings"]


def test_a_stub_may_end_in_the_air_only_when_an_intent_says_so(qfn):
    board = {"routes": [r for r in qfn_intent(qfn)["routes"] if r["kind"] == "stub"]}
    pre, acc, _ = derive(qfn, board)
    assert run(locked_ends, qfn, preroutes=pre, board=board)["status"] == "pass"
    e = run(locked_ends, qfn, preroutes=pre)
    assert e["status"] == "fail" and e["findings"][0]["code"] == "locked_ends.open_end"
    assert e["findings"][0]["where"]["route"] == "b3_stub"


def test_derived_pre_routes_pass_both_checks(qfn):
    board = qfn_intent(qfn)
    pre, acc, _ = derive(qfn, board)
    for module in (cut, locked_ends):
        e = run(module, qfn, preroutes=pre, access=acc, board=board)
        assert e["status"] == "pass", (module.__name__, e["findings"])


def test_checks_are_discovered_with_their_owner():
    found = checks.discover()
    assert found["cut"].OWNER == "G" and found["locked_ends"].OWNER == "G"

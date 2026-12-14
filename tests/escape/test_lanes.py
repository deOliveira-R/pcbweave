"""Lanes, joins and the way back, on the synthetic QFN-16 (U1 on the lower face): a signal that stays on its face
leaves by a lane the plan judges and lays as copper; another net's copper shortens or forbids it; copper of its own
net ends it; a boxed lane keeps its neighbours' copper short; a lane that cannot be laid gives way to a via; the
ground pin joins its exposed pad, or takes a via when it cannot."""
import copy
import math

import pytest

from pcbweave import checks
from pcbweave import snapshot as S
from pcbweave.escape import plan
from pcbweave.escape import template as T
from pcbweave.escape.board import changes_face
from pcbweave.plane import coverage
from pcbweave.plane.plan import plan as plan_plane
from pcbweave.schemas.technology import resolve

from .conftest import QFN16, qfn16_intent

PIN = "7"               # B1's pin in the free plan: the lower side, a lane straight out (library +y)
NET = "B1"              # its signal, which stays on the lower face (R4 is there)
OTHER = "A1"            # a net of another pin, for copper in the way
GROUND_PIN = "3"        # VSS beside the exposed pad (17, GND)
WIDTH = 0.2             # mm: the obstacle tracks' width (the Default class's)
SPAN = 0.3              # mm: an obstacle track reaches this far either side of the lane, past no other pin


@pytest.fixture(scope="module")
def tmpl(qfn16):
    return T.build(qfn16["parts"][QFN16], qfn16["technology"], "qfn16_lanes", "Default")


def pinned(net=NET, pin=PIN):
    """The QFN-16 intent with `net` fixed to `pin`."""
    intent = qfn16_intent()
    for s in intent["mcu"][QFN16]["signals"]:
        if s["net"] == net:
            s.update(pin=pin, fixed="hand")
    return intent


def lane_of(tmpl, pin):
    return next(o for o in tmpl["pins"][pin] if o["site"] is None and "joins" not in o)


def across(qfn16, tmpl, pin, length, net, span=SPAN):
    """A pre-route of `net` crossing the pin's lane at `length` mm from the pad centre, `span` either side."""
    lane = lane_of(tmpl, pin)
    (ax, ay), (bx, by) = lane["stub"]
    d = math.dist((ax, ay), (bx, by))
    ux, uy = (bx - ax) / d, (by - ay) / d
    cx, cy = ax + ux * length, ay + uy * length
    part = qfn16["parts"][QFN16]
    a = S.to_board(part, (cx - uy * span, cy + ux * span))
    b = S.to_board(part, (cx + uy * span, cy - ux * span))
    return {"intent": None, "net": net, "layer": "B.Cu", "width": WIDTH, "points": [list(a), list(b)]}


def preroutes(*tracks):
    return {"schema": "pcbweave-preroutes/1", "tracks": list(tracks), "vias": []}


def site(result, pin):
    return next((s for s in result.access["sites"] if s["id"] == "%s.%s" % (QFN16, pin)), None)


def radial(point):
    """How far out a library point of the lower side lies (its lanes run along +y)."""
    return point[1]


def test_a_lane_is_room_held_free_not_copper(qfn16, tmpl):
    """An open lane stays reserved after placement: the planned board carries no copper for it (the router lays
    it), and no via."""
    r = plan(qfn16, qfn16_intent(), QFN16, tmpl, placed=True)
    s = site(r, PIN)
    assert not changes_face(qfn16, QFN16, NET)
    assert S.is_lane(s) and s["net"] == NET and s["status"] == "reserved" and s["template"]["option"].startswith(
        "p%s-lane" % PIN)
    assert s["stub"]["points"] == lane_of(tmpl, PIN)["stub"] and s["at"] == s["stub"]["points"][-1]
    board = S.planned(qfn16, access=r.access)
    assert s["id"] not in S.origins(board, r.access)["sites"]
    assert not [t for t in board["tracks"] if t["net"] == NET and t["locked"]]
    assert len(board["vias"]) == len(qfn16["vias"]) + r.stats["sites"]       # the lanes laid no via
    done = {c["check"]: c for c in checks.run_all(board, {"access": r.access, "pinmap": r.pinmap},
                                                  only=["locked_ends", "cut", "pin_access"])}
    assert done["locked_ends"]["status"] == "pass", done["locked_ends"]["findings"]
    assert done["cut"]["status"] == "pass" and done["pin_access"]["status"] == "pass"


def test_another_nets_copper_shortens_the_lane_to_a_stop(qfn16, tmpl):
    """Copper of another net across the lane at its second stop: the lane ends at its first, and it is boxed, so the
    pins beside it lay nothing farther out than its end (the turn rule)."""
    stops = lane_of(tmpl, PIN)["stops"]
    only = copy.deepcopy(tmpl)              # the pin offers its lane alone, so the signal cannot leave by a via
    only["pins"][PIN] = [lane_of(tmpl, PIN)]
    r = plan(qfn16, pinned(), QFN16, only, placed=True,
             preroutes=preroutes(across(qfn16, tmpl, PIN, stops[1], OTHER)))
    s = site(r, PIN)
    assert S.is_lane(s)
    end = s["stub"]["points"][-1]
    start = s["stub"]["points"][0]
    assert math.dist(start, end) == pytest.approx(stops[0], abs=S.SAME_TOL)
    beside = [str(int(PIN) - 1), str(int(PIN) + 1)]
    via_radius = {vt: t["diameter"] / 2.0 for vt, t in resolve(qfn16["technology"])["via_types"].items()}
    checked = 0
    for q in beside:
        x = site(r, q)
        if x is None:
            continue
        checked += 1
        reach = max(radial(p) for p in x["stub"]["points"])
        if not S.is_lane(x):
            reach = max(reach, radial(x["at"]) + via_radius[x["via_type"]])
        assert reach <= radial(end) + S.SAME_TOL, q
    assert checked                          # a pin beside it lays copper: the rule had something to hold


def test_own_net_copper_ends_the_lane_in_it(qfn16, tmpl):
    """Copper of its own net across the lane: the lane ends in it, halfway across, short of its whole length."""
    stops = lane_of(tmpl, PIN)["stops"]
    mid = (stops[0] + stops[1]) / 2.0
    r = plan(qfn16, pinned(), QFN16, tmpl, placed=True, preroutes=preroutes(across(qfn16, tmpl, PIN, mid, NET)))
    s = site(r, PIN)
    assert S.is_lane(s)
    assert math.dist(s["stub"]["points"][0], s["stub"]["points"][-1]) == pytest.approx(mid, abs=1e-5)


def test_a_pin_already_touching_its_nets_copper_needs_no_lane(qfn16, tmpl):
    """A pre-route of the net leaving from the pin itself: the pin needs no copper of the plan, and its lane holds no
    room in the ring."""
    lane = lane_of(tmpl, PIN)
    part = qfn16["parts"][QFN16]
    out = {"intent": None, "net": NET, "layer": "B.Cu", "width": WIDTH,
           "points": [list(S.to_board(part, p)) for p in lane["stub"]]}
    r = plan(qfn16, pinned(), QFN16, tmpl, placed=True, preroutes=preroutes(out))
    assert site(r, PIN) is None and NET in r.stats["no_copper"]
    assert next(a for a in r.pinmap["parts"][QFN16]["assignments"] if a["net"] == NET)["escape"] is None


def test_a_boxed_in_signal_takes_a_via_and_the_way_back(qfn16, tmpl):
    """Another net's copper so close in front that no stop of the lane is legal, but a via straight in front of the
    pin still fits: the signal that stays on its face leaves by that via (and pays for coming back)."""
    stops = lane_of(tmpl, PIN)["stops"]
    pad = lane_of(tmpl, PIN)["stub"][0]
    ring0 = next(radial(s["at"]) for s in tmpl["sites"] if s["ring"] == 0 and s["at"][0] == pad[0]
                 and radial(s["at"]) > radial(pad))           # the ring-0 site straight in front of the pin
    sp = T.Spacing.of(resolve(qfn16["technology"]), "Default")
    # the track's centreline halfway between where the ring-0 via in front leaves room for it and where the lane's
    # first stop would
    via_room = ring0 + sp.via_radius + sp.track_copper
    lane_room = radial(pad) + stops[0] + sp.track_track
    at = (via_room + lane_room) / 2.0 - radial(pad)
    r = plan(qfn16, pinned(), QFN16, tmpl, placed=True, preroutes=preroutes(across(qfn16, tmpl, PIN, at, OTHER)))
    s = site(r, PIN)
    assert s is not None and not S.is_lane(s) and s["net"] == NET
    board = S.planned(qfn16, preroutes=preroutes(across(qfn16, tmpl, PIN, at, OTHER)))
    done = checks.run_all(board, {"access": r.access, "pinmap": r.pinmap}, only=["pin_access"])[0]
    assert done["status"] == "pass", done["findings"]


def test_the_ground_pin_joins_its_exposed_pad(qfn16, tmpl):
    """VSS beside the grounded exposed pad: a stub into the pad, no via, no ring room; with the exposed pad's own via
    to the plane, the pin reaches the plane and plane access leaves it alone."""
    r = plan(qfn16, qfn16_intent(), QFN16, tmpl, placed=True)
    s = site(r, GROUND_PIN)
    part = qfn16["parts"][QFN16]
    ep = next(i for i, q in enumerate(part["pads"]) if q["number"] == "17")
    pin = next(i for i, q in enumerate(part["pads"]) if q["number"] == GROUND_PIN)
    assert S.is_lane(s) and s["net"] == "GND" and s["serves"] == [[QFN16, pin], [QFN16, ep]]
    assert s["template"]["option"] == "p%s-join" % GROUND_PIN
    assert r.stats["joins"] == 1 and r.stats["plane_vias"] == 0 and r.stats["plane_pins"] == ["%s.%s" % (QFN16,
                                                                                                         GROUND_PIN)]
    snap = copy.deepcopy(qfn16)            # the exposed pad's via to the plane (as a via_in_pad route lays it)
    vt, t = next(iter(resolve(snap["technology"])["via_types"].items()))
    snap["vias"].append({"net": "GND", "at": [part["x"], part["y"]], "diameter": t["diameter"], "drill": t["drill"],
                         "layers": list(t["layers"]), "via_type": vt, "locked": True})
    board = S.planned(snap, access=r.access)
    planes = coverage.plane_layers(board)
    tracks, vias = coverage.copper_of(board)
    assert coverage.covered_pads(board, "GND", planes["GND"], tracks, vias)[(QFN16, pin)]
    served = {tuple(p) for x in plan_plane(snap, access=r.access).sites for p in x["serves"]}
    assert (QFN16, pin) not in served and (QFN16, ep) not in served


def test_a_ground_pin_without_its_join_takes_a_via(qfn16, tmpl):
    """Tracks forbidden between the pin and the exposed pad: the ground pin goes down by a via of its own."""
    snap = copy.deepcopy(qfn16)
    part = snap["parts"][QFN16]
    join = next(o for o in tmpl["pins"][GROUND_PIN] if "joins" in o)
    (ax, ay), (bx, by) = join["stub"]
    # a thin rule area across the join's far half, under the package: it touches no pin's outward stub or lane
    x0, x1 = (ax + bx) / 2.0, max(ax, bx)
    h = WIDTH / 2.0
    box = [S.to_board(part, p) for p in ((x0, ay - h), (x1, ay - h), (x1, ay + h), (x0, ay + h))]
    snap["keepouts"].append({"name": "no join", "layers": ["B.Cu"], "polygon": [list(p) for p in box],
                             "forbids": ["tracks"], "part": None, "local": None})
    r = plan(snap, qfn16_intent(), QFN16, tmpl, placed=True)
    s = site(r, GROUND_PIN)
    assert s is not None and not S.is_lane(s) and s["net"] == "GND" and r.stats["plane_vias"] == 1
    board = S.planned(snap, access=r.access)
    planes = coverage.plane_layers(board)
    tracks, vias = coverage.copper_of(board)
    pin = next(i for i, q in enumerate(part["pads"]) if q["number"] == GROUND_PIN)
    assert coverage.covered_pads(board, "GND", planes["GND"], tracks, vias)[(QFN16, pin)]


def test_the_plan_is_repeatable(qfn16, tmpl):
    stops = lane_of(tmpl, PIN)["stops"]
    pre = preroutes(across(qfn16, tmpl, PIN, stops[1], OTHER))
    one = plan(qfn16, pinned(), QFN16, tmpl, placed=True, preroutes=pre)
    two = plan(qfn16, pinned(), QFN16, tmpl, placed=True, preroutes=pre)
    assert one.status == two.status == "OPTIMAL"
    assert one.access == two.access and one.pinmap == two.pinmap


def test_pin_access_judges_the_lanes(qfn16, tmpl):
    """Another net's locked copper laid across a planned lane afterwards: pin_access names the lane."""
    r = plan(qfn16, pinned(), QFN16, tmpl, placed=True)
    snap = copy.deepcopy(qfn16)
    t = across(qfn16, tmpl, PIN, lane_of(tmpl, PIN)["stops"][0], OTHER)
    snap["tracks"].append({"net": OTHER, "layer": "B.Cu", "width": WIDTH, "start": t["points"][0],
                           "end": t["points"][1], "locked": True})
    done = checks.run_all(snap, {"access": r.access, "pinmap": r.pinmap}, only=["pin_access"])[0]
    bad = {f["where"]["site"] for f in done["findings"] if f["code"] == "pin_access.illegal_site"}
    assert done["status"] == "fail" and "%s.%s" % (QFN16, PIN) in bad
    assert done["metrics"]["sites_illegal"] == len(bad)

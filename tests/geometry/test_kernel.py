"""Exact clearance queries on hand-built boards: every pad shape, turned and on both faces, every rule and its limit.

Each test puts an item exactly DELTA inside or outside a limit worked out by hand, so a wrong shape or rule shows."""
import copy
import math

import pytest

from pcbweave import snapshot as S
from pcbweave.geometry import DRC_EPSILON, Kernel, kernel
from pcbweave.geometry.items import STRICT, UNIT

from .conftest import TECH, box, keepout, make_board, make_pad, make_part, tech_with, track, via

DELTA = 1e-3           # mm: how far inside or outside a limit the test items sit
EXACT = 1e-5           # mm: a margin must equal the hand-worked one to this (coordinates are rounded to 1 nm)
V060 = ("through_060", 0.3, 0.15)          # via type, copper radius, hole radius
V050 = ("through_050", 0.25, 0.125)
CL = TECH["rules"]["min_clearance"]        # 0.15: every class of the baseline
HOLE_CL = TECH["rules"]["min_hole_clearance"]
HOLE_HOLE = TECH["rules"]["min_hole_to_hole"]
EDGE = TECH["rules"]["copper_edge_clearance"]
ROUTER_EDGE = TECH["rules"]["router_edge_keepout"]


def axis(angle, u, v):
    """A pad-frame vector (u, v) as a board vector, for a pad at `angle` on the board (y down, angles CCW)."""
    p = S.local_to_board((u, v), 0.0, 0.0, angle, "F")
    return p[0], p[1]


def at(centre, vec, scale=1.0):
    return centre[0] + vec[0] * scale, centre[1] + vec[1] * scale


def unit(v):
    n = math.hypot(*v)
    return v[0] / n, v[1] / n


def board_with(pad, face="F", x=10.0, y=10.0, rotation=0.0, **kw):
    return make_board({"P1": make_part(face, x, y, rotation, [pad])}, **kw)


def check(verdict, expected_margin, legal):
    assert verdict.legal is legal, verdict
    assert verdict.margin == pytest.approx(expected_margin, abs=EXACT), verdict


@pytest.mark.parametrize("sign", [1, -1])
def test_rect_pad_turned_side_and_corner(sign):
    pad = make_pad("1", "A", "rect", (1.0, 0.5), rotation=30.0)
    k = Kernel(board_with(pad, rotation=15.0), TECH)
    angle = 45.0                              # part 15 + pad 30 on F
    c = (10.0, 10.0)
    vt, r, _ = V060
    side = at(c, axis(angle, 1, 0), 0.5 + r + CL + sign * DELTA)
    check(k.via(side, vt, "B"), sign * DELTA, sign > 0)
    corner = at(c, axis(angle, 0.5, 0.25))
    diag = unit(axis(angle, 1, 1))
    check(k.via(at(corner, diag, r + CL + sign * DELTA), vt, "B"), sign * DELTA, sign > 0)


@pytest.mark.parametrize("sign", [1, -1])
def test_roundrect_on_back_face_corner(sign):
    rr = 0.125
    pad = make_pad("1", "A", "roundrect", (1.0, 0.5), rotation=20.0, r=rr)
    k = Kernel(board_with(pad, face="B", rotation=90.0), TECH)
    part = k.board.snapshot["parts"]["P1"]
    angle = S.pad_angle(part, part["pads"][0])
    assert angle == pytest.approx(70.0)
    c = (part["pads"][0]["x"], part["pads"][0]["y"])
    vt, r, _ = V050
    inner = at(c, axis(angle, 0.5 - rr, 0.25 - rr))
    diag = unit(axis(angle, 1, 1))
    check(k.via(at(inner, diag, rr + r + CL + sign * DELTA), vt, "B"), sign * DELTA, sign > 0)
    # the radius came from the outline, not a ratio
    from pcbweave.geometry.items import corner_radius
    assert corner_radius(part["pads"][0]) == pytest.approx(rr, abs=EXACT)


@pytest.mark.parametrize("sign", [1, -1])
def test_circle_and_oval(sign):
    circ = make_pad("1", "A", "circle", (0.8, 0.8), at=(-2.0, 0.0))
    oval = make_pad("2", "C", "oval", (1.2, 0.6), at=(2.0, 0.0), rotation=45.0)
    k = Kernel(make_board({"P1": make_part("F", 10.0, 10.0, 0.0, [circ, oval])}), TECH)
    vt, r, _ = V060
    check(k.via((8.0 + 0.4 + r + CL + sign * DELTA, 10.0), vt, "B"), sign * DELTA, sign > 0)
    c = (12.0, 10.0)
    check(k.via(at(c, axis(45.0, 1, 0), 0.6 + r + CL + sign * DELTA), vt, "B"), sign * DELTA, sign > 0)
    check(k.via(at(c, axis(45.0, 0, 1), 0.3 + r + CL + sign * DELTA), vt, "B"), sign * DELTA, sign > 0)
    # the end of the oval's straight part, out at 45 degrees from its axis: a circle of radius 0.3 there
    end = at(c, axis(45.0, 0.3, 0))
    check(k.via(at(end, unit(axis(45.0, 1, 1)), 0.3 + r + CL + sign * DELTA), vt, "B"), sign * DELTA, sign > 0)


def test_a_hole_may_stand_off_the_middle_of_the_copper():
    pad = make_pad("1", "A", "rect", (1.0, 0.5), at=(0.4, -0.3), rotation=20.0, kind="pth",
                   drill={"shape": "circle", "size": [0.3, 0.3], "at": [0.1, -0.2]})
    k = Kernel(board_with(pad, face="B", rotation=90.0), TECH)
    part = k.board.snapshot["parts"]["P1"]
    hole, = k.board.holes
    assert hole.core == pytest.approx(S.to_board(part, (0.1, -0.2)))
    x0, y0, x1, y1 = k.board.pad_items[("P1", 0)].bbox
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx(S.to_board(part, (0.4, -0.3)))


def test_custom_shape_uses_its_outline():
    tri = [[0.0, -0.5], [0.6, 0.5], [-0.6, 0.5]]
    pad = make_pad("1", "A", "custom", (1.2, 1.0), outline=tri)
    k = Kernel(board_with(pad), TECH)
    vt, r, _ = V060
    # below the flat side y = 10.5
    check(k.via((10.0, 10.5 + r + CL + DELTA), vt, "B"), DELTA, True)
    check(k.via((10.0, 10.5 + r + CL - DELTA), vt, "B"), -DELTA, False)
    # beside a slanted side, inside the box around the triangle: a 0.1 mm track dot needs 0.2 from the side
    dot = lambda p: k.track(p, p, 0.1, "F.Cu", "B").legal
    assert dot((10.55, 9.55)) and dot((10.3, 9.6)) and not dot((10.25, 9.6))


def test_track_beside_pad_and_layers():
    pad = make_pad("1", "A", "rect", (1.0, 0.5))
    k = Kernel(board_with(pad), TECH)
    w = 0.2
    y = 10.25 + w / 2 + CL
    check(k.track((9.0, y + DELTA), (11.0, y + DELTA), w, "F.Cu", "B"), DELTA, True)
    check(k.track((9.0, y - DELTA), (11.0, y - DELTA), w, "F.Cu", "B"), -DELTA, False)
    # the same track on another layer: the SMD pad is on F.Cu only
    assert k.track((9.0, 10.0), (11.0, 10.0), w, "B.Cu", "B").legal
    # a track crossing the pad without an end inside it
    v = k.track((10.0, 8.0), (10.0, 12.0), w, "F.Cu", "B")
    assert not v.legal and v.violations[0].rule == "clearance" and v.violations[0].obstacle == ("pad", ("P1", 0))


def test_class_clearances_pair_to_the_larger():
    pad = make_pad("1", "A", "rect", (1.0, 0.5))
    tech = tech_with(Wide={"clearance": 0.3})
    k = Kernel(board_with(pad, classes={"A": "Default"}), tech)
    k.board.rules.class_of["W"] = "Wide"
    vt, r, _ = V060
    x = 10.5 + r + 0.3
    check(k.via((x + DELTA, 10.0), vt, "W"), DELTA, True)
    check(k.via((x - DELTA, 10.0), vt, "W"), -DELTA, False)
    assert k.via((10.5 + r + CL + DELTA, 10.0), vt, "B").legal       # a Default net needs only 0.15


def test_pads_without_net_clear_everything():
    pad = make_pad("1", None, "rect", (1.0, 0.5))
    k = Kernel(board_with(pad), TECH)
    vt, r, _ = V060
    x = 10.5 + r + CL
    assert not k.via((x - DELTA, 10.0), vt, None).legal
    assert k.via((x + DELTA, 10.0), vt, None).legal


def test_same_net_via_in_pad_drc_and_plan():
    pad = make_pad("1", "A", "rect", (1.0, 0.5))
    snap = board_with(pad)
    drc, plan = Kernel(snap, TECH), Kernel(snap, TECH, rule_set="plan")
    assert drc.via((10.0, 10.0), "through_060", "A").legal                    # KiCad: same net, no clearance
    v = plan.via((10.0, 10.0), "through_060", "A")
    assert not v.legal and {x.rule for x in v.violations} == {"in_pad"}
    assert plan.via((10.0, 10.0), "blind_f_in1", "A").legal                    # a type allowed in pads
    # just off the pad: copper not touching
    assert plan.via((10.5 + 0.3 + DELTA, 10.0), "through_060", "A").legal
    assert not plan.via((10.5 + 0.3 - DELTA, 10.0), "through_060", "A").legal


def test_paste_under_planning_rules():
    pad = make_pad("1", "A", "rect", (1.0, 0.5))
    window = [[0.8, -0.3], [1.6, -0.3], [1.6, 0.3], [0.8, 0.3]]      # a paste opening beside the pad
    snap = make_board({"P1": make_part("F", 10.0, 10.0, 0.0, [pad], paste=[window])})
    plan, drc = Kernel(snap, TECH, rule_set="plan"), Kernel(snap, TECH)
    v = plan.via((11.2, 10.0), "through_050", "A")
    assert not v.legal and {x.rule for x in v.violations} == {"paste"}
    assert drc.via((11.2, 10.0), "through_050", "A").legal


@pytest.mark.parametrize("sign", [1, -1])
def test_holes(sign):
    npth = make_pad("", None, "circle", (2.0, 2.0), kind="npth", drill={"shape": "circle", "size": [2.0, 2.0]})
    snap = board_with(npth, x=15.0, y=15.0, vias=[via("A", (5.0, 5.0))])
    k = Kernel(snap, TECH)
    vt, r, hr = V060
    # via copper against a hole with no copper: hole clearance
    v = k.via((15.0 + 1.0 + r + HOLE_CL + sign * DELTA, 15.0), vt, "B")
    check(v, sign * DELTA, sign > 0)
    if sign < 0:
        assert {x.rule for x in v.violations} == {"hole_clearance"}
    # a track against it
    w = 0.2
    check(k.track((15.0, 15.0 + 1.0 + w / 2 + HOLE_CL + sign * DELTA), (18.0, 17.0), w, "In2.Cu", "B"),
          sign * DELTA, sign > 0)
    # two vias of one net: only hole to hole applies
    d = 2 * hr + HOLE_HOLE + sign * DELTA
    v = k.via((5.0 + d, 5.0), vt, "A")
    check(v, sign * DELTA, sign > 0)
    if sign < 0:
        assert {x.rule for x in v.violations} == {"hole_to_hole"}


def test_keepouts_respect_what_they_forbid():
    zones = [keepout(box(2, 2, 4, 4), ["tracks"]), keepout(box(6, 2, 8, 4), ["vias"]),
             keepout(box(10, 2, 12, 4), ["footprints", "pads", "zone_fills"]),
             keepout(box(14, 2, 16, 4), ["vias", "tracks"], layers=["F.Cu"])]
    k = Kernel(make_board(keepouts=zones), TECH)
    vt = "through_060"
    assert k.via((3, 3), vt, "A").legal and not k.track((2.5, 3), (3.5, 3), 0.2, "F.Cu", "A").legal
    assert not k.via((7, 3), vt, "A").legal and k.track((6.5, 3), (7.5, 3), 0.2, "F.Cu", "A").legal
    assert k.via((11, 3), vt, "A").legal and k.track((10.5, 3), (11.5, 3), 0.2, "F.Cu", "A").legal
    assert k.track((14.5, 3), (15.5, 3), 0.2, "B.Cu", "A").legal                # keep-out on F only
    assert not k.via((15, 3), vt, "A").legal                                     # a through via reaches F
    # touching the boundary is allowed, entering it is not
    check(k.via((7.0, 4.0 + 0.3), vt, "A"), 0.0, True)
    check(k.via((7.0, 4.0 + 0.3 - DELTA), vt, "A"), -DELTA, False)
    # a track touching it is an error of KiCad's or not by its rounding: a plan keeps STRICT from it
    check(k.track((2.0, 4.0 + 0.1 + STRICT), (4.0, 4.0 + 0.1 + STRICT), 0.2, "F.Cu", "A"), 0.0, True)
    check(k.track((2.0, 4.0 + 0.1), (4.0, 4.0 + 0.1), 0.2, "F.Cu", "A"), -STRICT, False)


def test_blind_via_only_on_its_span():
    pad_b = make_pad("1", "A", "rect", (1.0, 1.0))
    k = Kernel(make_board({"P1": make_part("B", 10.0, 10.0, 0.0, [pad_b])}), TECH)
    assert k.via((10.0, 10.0), "blind_f_in1", "B").legal                        # F to In1: never meets B.Cu
    assert not k.via((10.0, 10.0), "through_050", "B").legal


def test_edge_and_cutouts():
    snap = make_board(cutouts=[box(10, 10, 12, 12)])
    drc, plan = Kernel(snap, TECH), Kernel(snap, TECH, rule_set="plan")
    vt, r, _ = V060
    check(drc.via((r + EDGE + DELTA, 5.0), vt, "A"), DELTA, True)
    check(drc.via((r + EDGE - DELTA, 5.0), vt, "A"), -DELTA, False)
    check(plan.via((r + ROUTER_EDGE + DELTA, 5.0), vt, "A"), DELTA, True)
    assert not plan.via((r + EDGE + DELTA, 5.0), vt, "A").legal
    check(drc.via((12.0 + r + EDGE + DELTA, 11.0), vt, "A"), DELTA, True)       # beside the cut-out
    v = drc.via((11.0, 11.0), vt, "A")                                          # inside the cut-out
    assert not v.legal and ("outside_board", ("edge", 1)) in {(x.rule, x.obstacle) for x in v.violations}
    v = drc.via((-1.0, 5.0), vt, "A")                                           # beyond the outline
    assert not v.legal and ("outside_board", ("edge", 0)) in {(x.rule, x.obstacle) for x in v.violations}
    w = 0.2
    check(drc.track((5.0, w / 2 + EDGE + DELTA), (9.0, w / 2 + EDGE + DELTA), w, "B.Cu", "A"), DELTA, True)


def test_arc_tracks_are_obstacles():
    c, rad = (10.0, 10.0), 3.0
    arc = track("A", "F.Cu", (13.0, 10.0), (10.0, 7.0), mid=(10.0 + rad * math.cos(math.pi / 4),
                                                            10.0 - rad * math.sin(math.pi / 4)))
    k = Kernel(make_board(tracks=[arc]), TECH)
    vt, r, _ = V060
    limit = rad + 0.1 + r + CL
    d = math.pi / 4
    tol = 1e-3           # the arc is cut into chords within items.ARC_MAX_ERROR of it
    assert k.via((c[0] + (limit + 2 * tol) * math.cos(d), c[1] - (limit + 2 * tol) * math.sin(d)), vt, "B").legal
    assert not k.via((c[0] + (limit - 2 * tol) * math.cos(d), c[1] - (limit - 2 * tol) * math.sin(d)), vt, "B").legal
    # the other side of the circle: no arc there
    assert k.via((c[0] - rad, c[1]), vt, "B").legal


def test_pad_clearance_override_applies_to_tracks_only():
    pad = make_pad("1", "A", "rect", (1.0, 0.5))
    k = Kernel(board_with(pad), TECH, pad_clearance={"P1": 0.5})
    w = 0.2
    y = 10.25 + w / 2 + 0.5
    check(k.track((9.0, y + DELTA), (11.0, y + DELTA), w, "F.Cu", "B"), DELTA, True)
    assert not k.track((9.0, y - 0.2), (11.0, y - 0.2), w, "F.Cu", "B").legal
    check(k.via((10.5 + 0.3 + CL + DELTA, 10.0), "through_060", "B"), DELTA, True)


def test_a_pads_mask_opening_keeps_other_nets_copper_out_on_its_layer_only():
    opening = 0.5                                            # wider than the class clearance
    pad = make_pad("1", "A", "circle", (1.0, 1.0), kind="pth", drill={"shape": "circle", "size": [0.4, 0.4]})
    snap = board_with(pad)
    snap["parts"]["P1"]["pads"][0]["mask_opening"] = {"F.Cu": opening}
    k = Kernel(snap, TECH)
    w = 0.2
    y = 10.5 + w / 2 + opening
    check(k.track((9.0, y + DELTA), (11.0, y + DELTA), w, "F.Cu", "B"), DELTA - STRICT, True)      # (KiCad lets nothing pass there)
    assert not k.track((9.0, y - DELTA), (11.0, y - DELTA), w, "F.Cu", "B").legal
    assert k.track((9.0, y - DELTA), (11.0, y - DELTA), w, "B.Cu", "B").legal        # no opening on the far face
    assert k.track((9.0, 10.0), (11.0, 10.0), w, "F.Cu", "A").legal                  # its own net's track may enter
    vt = "through_060"
    r = TECH["via_types"][vt]["diameter"] / 2.0
    assert k.via((10.5 + r + opening + DELTA, 10.0), vt, "B").legal
    assert not k.via((10.5 + r + opening - DELTA, 10.0), vt, "B").legal


def test_existing_items_and_locked_copper():
    # A (locked) at y 5 and B (the router's) at y 5.3: 0.1 mm between their copper
    tracks = [track("A", "F.Cu", (5, 5), (8, 5), locked=True), track("B", "F.Cu", (6.5, 5.3), (8, 5.3), locked=False)]
    snap = make_board(tracks=tracks, vias=[via("A", (5, 5))])
    k = Kernel(snap, TECH)
    assert k.existing_via(0).legal                           # on its own net's track: judged without itself
    assert not k.existing_track(0).legal and not k.existing_track(1).legal
    locked = Kernel(snap, TECH, copper="locked")
    assert locked.existing_track(0).legal                    # the router's track is not an obstacle
    assert not locked.track((6, 5.3), (7, 5.3), 0.2, "F.Cu", "C").legal       # the locked one is
    assert locked.track((6, 5.6), (7, 5.6), 0.2, "F.Cu", "C").legal
    assert not k.track((6, 5.6), (7, 5.6), 0.2, "F.Cu", "C").legal


@pytest.mark.parametrize("what, passes", [("clearance", DRC_EPSILON), ("opening", 0.0), ("keepout", 0.0)])
def test_copper_that_is_there_may_be_nearer_by_what_kicad_lets_pass_and_no_more(what, passes):
    # a track beside another net's track, its mask opening (0.3 beyond a pad 1 wide) and a keep-out, `gap` nearer or
    # farther than the rule says: planned it must keep the rule, there it may use what KiCad lets pass (UNIT: KiCad's own)
    w, edge = 0.2, {"clearance": 5.1 + CL, "opening": 5.5 + 0.3, "keepout": 5.5}[what]
    pad = dict(make_pad("1", "A", "rect", (1.0, 1.0)), mask_opening={"F.Cu": 0.3})
    for gap, there in ((-passes - 0.1 * DRC_EPSILON, False), (-passes + UNIT, True), (0.0, passes > 0.0), (UNIT, True)):
        y = S.r6(edge + w / 2 + gap)
        snap = make_board({"P1": make_part("F", 5.0, 5.0, 0.0, [pad])} if what == "opening" else {},
                          tracks=[track("B", "F.Cu", (4, y), (6, y), w)] + [track("A", "F.Cu", (4, 5), (6, 5), w)] * (what == "clearance"),
                          keepouts=[keepout(box(4.5, 4.5, 5.5, 5.5), ["tracks"])] * (what == "keepout"))
        k = Kernel(snap, TECH)
        assert k.existing_track(0).legal is there, (what, gap, k.existing_track(0))
        planned = k.track((4, y), (6, y), w, "F.Cu", "B", ignore=("track", 0)).legal
        assert planned is (gap >= 0.0 and passes > 0.0), (what, gap)


def test_margin_has_a_fixed_horizon_and_no_noise():
    """A margin up to MARGIN_HORIZON is exact wherever the geometry lies (not where index buckets fall); an obstacle
    further than the rules' reach plus the horizon is ignored, so the margin is +inf."""
    side, slack = 1.0, 0.25                 # mm: a square pad, and a via that much beyond its clearance
    pad = make_pad("1", "A", "rect", (side, side))
    vt, r, _ = V060
    horizon = Kernel(make_board(), TECH).rules.reach + kernel.MARGIN_HORIZON
    for x0 in (5.0, 5.3, 5.77, 6.01):
        k = Kernel(board_with(pad, x=x0), TECH)
        near = k.via((x0 + side / 2 + r + CL + slack, 10.0), vt, "B")
        far = k.via((x0 + side / 2 + r + horizon + DELTA, 10.0), vt, "B")
        assert near.margin == slack and far.margin == math.inf, (x0, near, far)


def test_technology_needs_a_default_class():
    t = copy.deepcopy(TECH)
    t["classes"]["Other"] = t["classes"].pop("Default")
    with pytest.raises(ValueError):
        Kernel(make_board(), t)


def test_unknown_rule_set_or_copper_set():
    with pytest.raises(ValueError):
        Kernel(make_board(), TECH, rule_set="loose")
    with pytest.raises(ValueError):
        Kernel(make_board(), TECH, copper="some")


def test_existing_via_judged_as_its_type():
    pad = make_pad("1", "A", "rect", (1.0, 0.5))
    in_pad = via("A", (10.0, 10.0), 0.6, 0.3)                       # through_060: not allowed in pads
    untyped = via("A", (10.2, 10.0), 0.55, 0.3)                     # no type of the technology has this size
    laser = via("A", (9.7, 10.0), 0.3, 0.1, layers=("F.Cu", "In1.Cu"))   # blind_f_in1: allowed in pads
    assert untyped["via_type"] is None and laser["via_type"] == "blind_f_in1"
    snap = board_with(pad, vias=[in_pad, untyped, laser])
    drc, plan = Kernel(snap, TECH), Kernel(snap, TECH, rule_set="plan")
    assert drc.existing_via(0).legal is False                       # hole to hole with its neighbours
    assert {x.rule for x in plan.existing_via(0).violations} >= {"in_pad"}
    assert "in_pad" in {x.rule for x in plan.existing_via(1).violations}
    assert "in_pad" not in {x.rule for x in plan.existing_via(2).violations}
    assert "in_pad" not in {x.rule for x in drc.existing_via(0).violations}

"""The board as the router's layers see it (`topo.board`): the polygon of an obstacle contains its shape, and what is known less
exactly, or judged more strictly, is kept from by as much more."""
import copy
import math

import pytest

from pcbweave.geometry import DRC_EPSILON, Kernel
from pcbweave.geometry.items import ARC_MAX_ERROR, OUTLINE_ERROR, STRICT, UNIT
from pcbweave.geometry.primitives import point_in_polygon, segment_polygon
from pcbweave.topo import board as topo_board
from pcbweave.topo.check import SLACK
from pcbweave.topo.route import route
from tests.geometry.conftest import TECH, box, keepout, make_board, make_pad, make_part, track
from tests.topo.test_complete import FRONT, board

CLEARANCE = TECH["classes"]["Default"]["clearance"]
EDGE = TECH["rules"]["copper_edge_clearance"]
EXACT = 1e-9                                                            # mm: rounding of the sums here
AN_L = [(0.0, 0.0), (2.0, 0.0), (2.0, 0.7), (0.7, 0.7), (0.7, 2.0), (0.0, 2.0)]
A_NOTCH = [(0.0, 0.0), (3.0, 0.0), (3.0, 2.0), (1.6, 2.0), (1.5, 0.5), (1.4, 2.0), (0.0, 2.0)]


@pytest.mark.parametrize("outline", [AN_L, AN_L[::-1], A_NOTCH, box(1, 1, 2, 3)])
def test_every_side_of_a_grown_outline_lies_as_far_outside_the_old_one(outline):
    by, out = 0.005, topo_board.grown(outline, 0.005)
    turn = math.copysign(1.0, sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(outline, outline[1:] + outline[:1])))
    assert len(out) == len(outline)
    for k, (a, b) in enumerate(zip(outline, outline[1:] + outline[:1])):
        length = math.dist(a, b)
        nx, ny = turn * (b[1] - a[1]) / length, -turn * (b[0] - a[0]) / length
        for p in (out[k], out[(k + 1) % len(out)]):
            assert (p[0] - a[0]) * nx + (p[1] - a[1]) * ny == pytest.approx(by, abs=EXACT)
        middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        inside, outside = ((middle[0] + f * by * nx, middle[1] + f * by * ny) for f in (0.99, 1.01))
        assert point_in_polygon(*inside, out) and not point_in_polygon(*outside, out)


def test_the_routers_kernels_keep_more_from_a_pad_of_a_free_shape_and_from_the_boards_edge_and_from_nothing_else():
    # KiCad gives both as polygons that may lie OUTLINE_ERROR inside the true shape: its check measures to that one
    w, more = 0.2, OUTLINE_ERROR
    pads = {"free": make_pad("1", "A", "custom", (2.0, 2.0), outline=AN_L), "plain": make_pad("1", "A", "rect", (2.0, 2.0))}
    for shape, pad in pads.items():
        b = make_board({"P": make_part("F", 10.0, 10.0, 0.0, [pad])})
        top = min(y for _, y in b["parts"]["P"]["pads"][0]["outline"]) + 10.0
        beside = lambda k: k.track((10.2, top - 1.0), (10.2, top - w / 2 - CLEARANCE), w, FRONT, "B").margin
        plain, routers = Kernel(b), topo_board.kernel(b)
        assert beside(plain) == pytest.approx(0.0, abs=UNIT)
        assert beside(routers) == pytest.approx(-more if shape == "free" else 0.0, abs=UNIT)
        at_the_edge = lambda k: k.track((3.0, EDGE + w / 2), (5.0, EDGE + w / 2), w, FRONT, "B").margin
        assert at_the_edge(plain) == pytest.approx(0.0, abs=UNIT) and at_the_edge(routers) == pytest.approx(-more, abs=UNIT)
        # (the router's layers likewise: the pad's polygon has grown, and so has the distance to the board's edge)
        L = topo_board.build(routers)[FRONT]
        assert L.rims[0].clearance == pytest.approx(EDGE + more)
        assert min(y for _, y in L.obstacles[0].polygon) == pytest.approx(top - (more if shape == "free" else 0.0))


@pytest.mark.parametrize("holes", [0.1, 0.9])
def test_two_vias_whose_copper_keeps_its_clearance_have_their_holes_as_far_apart_as_the_board_asks(holes):
    tech = copy.deepcopy(TECH)
    tech["rules"]["min_hole_to_hole"] = holes
    name, t = min(tech["via_types"].items(), key=lambda kv: kv[1]["diameter"] - kv[1]["drill"])
    tech["via_types"] = {name: t}
    for c in tech["classes"].values():
        c["via_type"] = name
    b = make_board({})
    b["vias"] = [{"net": "A", "at": [10.0, 10.0], "diameter": t["diameter"], "drill": t["drill"], "layers": list(t["layers"]),
                  "via_type": name, "locked": True}]
    ob, = topo_board.obstacles(Kernel(b, tech, outer=True), FRONT)
    assert t["diameter"] + ob.clearance - t["drill"] >= holes - EXACT
    if holes < CLEARANCE:                       # (where the copper keeps them apart already, nothing is added)
        ring = (t["diameter"] - t["drill"]) / 2
        assert ob.clearance == pytest.approx(max(CLEARANCE, tech["rules"]["min_hole_clearance"] - ring))


@pytest.mark.parametrize("shape", ["rect", "oval", "custom"])
@pytest.mark.parametrize("over, closed", [(0.0, True), (0.004, True), (0.3, False)])
def test_an_opening_that_pads_only_touch_is_closed_and_one_they_reach_into_is_not(shape, over, closed):
    # the strip between the halves of a solder jumper: their copper ends at its edges
    more = {"outline": box(-0.5, -0.75, 0.5, 0.75)} if shape == "custom" else {}
    pads = [make_pad(str(k), n, shape, (1.0, 1.5), at=(x, 0.0), **more) for k, n, x in ((1, "A", -0.65), (2, "B", 0.65))]
    b = make_board({"J": make_part("F", 10.0, 10.0, 0.0, pads)})
    b["mask_openings"] = [{"layers": [FRONT], "polygon": box(9.85 - over, 9.25, 10.15 + over, 10.75), "part": None, "local": None}]
    assert bool(Kernel(b).board.keepouts) == closed


def test_the_routers_kernels_keep_the_rule_from_the_true_arc_of_a_track():
    # a half circle of track, and tracks that end the clearance away from it, all round its outer side: its pieces lie inside
    # it, so that a kernel that measures to them finds up to ARC_MAX_ERROR too much room
    middle, bend, w = (10.0, 10.0), 4.0, 0.2
    at = lambda a, r: (middle[0] + r * math.cos(a), middle[1] + r * math.sin(a))
    b = make_board(tracks=[track("A", FRONT, at(0.0, bend), at(math.pi, bend), w, mid=at(math.pi / 2, bend))])
    room = {False: [], True: []}
    for k in range(200):
        a, near = math.pi * (k + 0.5) / 200, bend + w + CLEARANCE
        for routers, kernel in ((False, Kernel(b)), (True, topo_board.kernel(b))):
            room[routers].append(kernel.track(at(a, near), at(a, near + 1.0), w, FRONT, "B").margin)
    assert DRC_EPSILON < max(room[False]) < ARC_MAX_ERROR + UNIT
    assert -ARC_MAX_ERROR - UNIT < min(room[True]) and max(room[True]) < UNIT


@pytest.mark.parametrize("what", ["opening", "keepout"])
def test_a_wire_that_goes_round_what_kicad_lets_nothing_touch_does_not_touch_it_as_written(what):
    # A's straight line runs through the mask opening of B's pad, or through an area without tracks: the shortest wire hugs
    # the corners, and is written in whole nanometres
    square, beyond = box(9.5, 9.6, 10.5, 10.6), {"opening": 0.5, "keepout": 0.0}[what]
    b = board([], {"A": 1}, A1=(5, 10.03, "A"), A2=(15, 9.98, "A"))
    if what == "opening":
        pad = make_pad("1", "B", "rect", (1.0, 1.0))
        b["parts"]["B1"], b["nets"]["B"] = make_part("F", 10.0, 10.1, 0.0, [pad]), {"class": "Default", "pads": [["B1", 0]]}
        pad["mask_opening"] = {FRONT: beyond}
    else:
        b["keepouts"].append(keepout(square, ["tracks"]))
    for order in range(3):
        done = route(b, order=order)
        assert not done["open"] and not done["added_vias"]
        near = min(segment_polygon(t["start"], t["end"], square) - t["width"] / 2 for t in done["tracks"]) - beyond
        assert STRICT - SLACK - 2 * UNIT < near < STRICT + DRC_EPSILON and near > 0.0

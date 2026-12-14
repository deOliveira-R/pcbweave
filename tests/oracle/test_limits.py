"""The oracle's limits: room is counted across a cut (not one track per cell, straight or slanting), vias of
different nets keep their distance, a pad with no place on the board is an unreachable connection that counts in the
score, a net's layers are the layers its route uses, a wide track may leave its own pad through a narrow gap, pads of
one net too close for anything to pass between are joined, and the check refuses a verdict made for another board."""
import math

from pcbweave import checks, oracle
from pcbweave.checks import oracle as oracle_check
from pcbweave.geometry.kernel import GEOM_EPS
from pcbweave.oracle import settings as K
from pcbweave.oracle.model import VIA_PAIR, Model

from .conftest import ALL_LAYERS, BUILD, channel_board, synthetic

F_ONLY = {"rules": {"class_layers": {"Default": ["F.Cu"]}}}
# a 1.0 mm opening across two grid cells: Default tracks are 0.2 mm at 0.15 mm clearance, so it holds
# floor((1.0 + 0.15) / 0.35) = 3 of them side by side
OPENING = (9.5, 10.5)


def test_an_opening_holds_the_tracks_that_fit_across_it():
    assert oracle.run(channel_board(3, OPENING), board=F_ONLY).oracle["unfittable"] == []
    assert oracle.run(channel_board(4, OPENING), board=F_ONLY).oracle["unfittable"]


def test_a_one_cell_slot_holds_one_track_per_layer():
    """0.5 mm: two 0.2 mm tracks need 0.55 mm, so the second does not fit on one layer."""
    assert oracle.run(channel_board(1), board=F_ONLY).oracle["unfittable"] == []
    assert oracle.run(channel_board(2), board=F_ONLY).oracle["unfittable"]


def test_every_two_via_sites_too_close_for_two_vias_share_a_via_pair_limit():
    m = Model(synthetic("qfn16_lower_face"))
    clearance = m.rules.clearance(None)
    sites = [(s, c) for _, s in sorted(m.via_sites.items()) for c in s.cells]
    pairs = {frozenset(m.limit_cells[x]) for x in range(m.n_limits) if m.limit_kind[x] == VIA_PAIR}
    assert pairs, "the board has neighbouring via sites"
    for a in range(len(sites)):
        for b in range(a + 1, len(sites)):
            (sa, ca), (sb, cb) = sites[a], sites[b]
            (xa, ya), (xb, yb) = sa.point[ca], sb.point[cb]
            close = math.hypot(xa - xb, ya - yb) < sa.radius + sb.radius + clearance - GEOM_EPS
            if ca != cb:
                assert close == (frozenset((ca, cb)) in pairs), (ca, cb)


def test_a_pad_in_a_cutout_is_an_unreachable_connection_and_scores():
    parts = {"R1": BUILD.r0603("F", 15.0, 10.0, 0.0, "A", "B"), "R2": BUILD.r0603("F", 5.0, 10.0, 0.0, "A", "B")}
    r = oracle.run(BUILD.board("in_cutout", parts, cutouts=[BUILD.rect(3.0, 2.0, 15.0, 10.0)]))
    assert r.oracle["unfittable"] == ["A", "B"]
    assert r.no_path == {"A": 1, "B": 1}
    assert r.oracle["score"] >= 2 * K.UNREACHED_TRACKS
    assert "find no room" in r.verdict


def test_a_pad_overhanging_a_cutout_is_still_reached():
    parts = {"R1": BUILD.r0603("F", 15.0, 10.0, 0.0, "A", "B"), "R2": BUILD.r0603("F", 5.0, 10.0, 0.0, "A", "B")}
    r = oracle.run(BUILD.board("overhang", parts, cutouts=[BUILD.rect(2.0, 2.0, 17.0, 10.0)]))
    assert r.no_path == {}


def test_a_board_cut_in_two_never_scores_zero():
    parts = {"R1": BUILD.r0603("F", 5.0, 5.0, 0.0, "A", "B"), "R2": BUILD.r0603("F", 5.0, 15.0, 0.0, "A", "B")}
    r = oracle.run(BUILD.board("cut", parts, cutouts=[BUILD.rect(BUILD.SIZE, 2.0, BUILD.SIZE / 2.0,
                                                                 BUILD.SIZE / 2.0)]))
    assert r.oracle["unfittable"] == ["A", "B"]
    assert r.oracle["score"] > 0


def test_layers_of_a_net_are_the_layers_its_route_uses():
    """A plated through-hole pad joined to an SMD pad on F, straight on F: the net is on F.Cu alone."""
    r1 = BUILD.r0603("F", 5.0, 10.0, 0.0, "GND", "A")
    r1["pads"][1].update(kind="pth", shape="circle", size=[0.9, 0.9], drill={"shape": "circle", "size": [0.4, 0.4]},
                         layers=list(ALL_LAYERS))
    parts = {"R1": r1, "R2": BUILD.r0603("F", 15.0, 10.0, 0.0, "A", "GND")}
    net = oracle.run(BUILD.board("pth", parts, {"GND": "Power"})).oracle["nets"]["A"]
    assert net["vias"] == 0 and net["layers"] == ["F.Cu"], net


def test_check_refuses_a_verdict_on_another_board():
    verdict = oracle.run(synthetic("locked_wall")).oracle
    e = checks.run_check("oracle", oracle_check, synthetic("qfn16_lower_face"), {"oracle": verdict})
    assert e["status"] == "fail"
    assert [f["code"] for f in e["findings"]] == ["oracle.stale"]


# ---------------------------------------------------------------------------------------------- a net's own copper

POWER_F_ONLY = {"rules": {"class_layers": {"Power": ["F.Cu"]}}}
# a gap of 0.45 mm between two keep-outs: room for a 0.2 mm Default track, not for a 0.5 mm Power one
NARROW_GAP = 0.45
GAP_LENGTH = 0.3          # mm along the track: short enough to lie wholly beside the pad when it starts at the pad
FAR_FROM_PAD = 3.0        # mm: a gap this far from the pad is no longer beside it


def power_through_gap(start):
    """A Power net P from R1 to R2 on F, past a NARROW_GAP gap `start` mm right of R1's P pad."""
    x0 = 5.0 + BUILD.R0603_AT + BUILD.R0603_PAD[0] / 2.0 + start
    half = (BUILD.SIZE - NARROW_GAP) / 2.0
    keep = [{"name": side, "layers": ALL_LAYERS, "forbids": ["tracks", "vias"],
             "polygon": BUILD.rect(GAP_LENGTH, half, x0 + GAP_LENGTH / 2.0, cy)}
            for side, cy in (("above", half / 2.0), ("below", BUILD.SIZE - half / 2.0))]
    parts = {"R1": BUILD.r0603("F", 5.0, 10.0, 0.0, "GND", "P"), "R2": BUILD.r0603("F", 15.0, 10.0, 0.0, "P", "GND")}
    return BUILD.board("power_gap", parts, {"GND": "Power", "P": "Power"}, keepouts=keep)


def test_a_wide_track_leaves_its_own_pad_through_a_gap_beside_it():
    """Beside its own pad a wide track lies partly on the pad and may neck down: it fits a gap a Default track fits.
    The same gap away from the pad does not take it."""
    assert oracle.run(power_through_gap(0.0), board=POWER_F_ONLY).oracle["unfittable"] == []
    assert oracle.run(power_through_gap(FAR_FROM_PAD), board=POWER_F_ONLY).oracle["unfittable"] == ["P"]


def two_pads_of_one_net(gap):
    """R1's pad 2 and R2's pad 1 (net A) `gap` mm apart, edge to edge."""
    x2 = 5.0 + 2.0 * (BUILD.R0603_AT + BUILD.R0603_PAD[0] / 2.0) + gap
    parts = {"R1": BUILD.r0603("F", 5.0, 10.0, 0.0, "GND", "A"), "R2": BUILD.r0603("F", x2, 10.0, 0.0, "A", "GND")}
    return BUILD.board("neighbours", parts, {"GND": "Power"})


def test_pads_of_one_net_closer_than_any_track_can_pass_are_joined_where_they_are():
    m = Model(two_pads_of_one_net(0.3))       # under 0.15 + 2 x 0.15 (Fine class): nothing else passes between
    assert len(next(n for n in m.nets if n.name == "A").terminals) == 1
    r = oracle.run(two_pads_of_one_net(0.3))
    assert r.oracle["nets"]["A"]["length"] == 0 and r.oracle["unfittable"] == []
    assert len(next(n for n in Model(two_pads_of_one_net(1.0)).nets if n.name == "A").terminals) == 2


# ---------------------------------------------------------------------------------------------- a slanting channel

SLANT_WALL_X = (8.0, 12.0)      # a 4 mm band of keep-out across the board, with a 45 degree slot through it


def slanting_slot(n_nets, width):
    """n_nets Default nets from left to right; the only way is a 45 degree slot `width` mm wide (square to it)."""
    rise = width * math.sqrt(2.0)          # the slot's height along y
    (x0, x1), c, run = SLANT_WALL_X, BUILD.SIZE / 2.0, (SLANT_WALL_X[1] - SLANT_WALL_X[0]) / 2.0
    above = [[x0, 0.0], [x1, 0.0], [x1, c + run - rise / 2.0], [x0, c - run - rise / 2.0]]
    below = [[x0, c - run + rise / 2.0], [x1, c + run + rise / 2.0], [x1, BUILD.SIZE], [x0, BUILD.SIZE]]
    keep = [{"name": name, "layers": ALL_LAYERS, "forbids": ["tracks", "vias"], "polygon": poly}
            for name, poly in (("above", above), ("below", below))]
    parts = {}
    for k in range(n_nets):
        y = c + (k - (n_nets - 1) / 2.0) * 2.5
        parts["RL%d" % k] = BUILD.r0603("F", 3.0, y, 0.0, "GND", "S%d" % k)
        parts["RR%d" % k] = BUILD.r0603("F", 17.0, y, 0.0, "S%d" % k, "GND")
    return BUILD.board("slant", parts, {"GND": "Power"}, keepouts=keep)


def test_a_slanting_slot_holds_the_tracks_that_fit_across_it():
    """0.5 mm square to the slot holds one 0.2 mm track (two need 0.55 mm); 0.8 mm holds two. (That 0.8 mm does
    not hold three is not caught: README, limits.)"""
    assert oracle.run(slanting_slot(1, 0.5), board=F_ONLY).oracle["unfittable"] == []
    assert oracle.run(slanting_slot(2, 0.5), board=F_ONLY).oracle["unfittable"]
    assert oracle.run(slanting_slot(2, 0.8), board=F_ONLY).oracle["unfittable"] == []

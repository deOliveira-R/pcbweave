"""Review of the oracle (pcbweave.oracle): inputs on which it gives a wrong answer or crashes. Each test states what the
right answer is; a failing test here is a defect found by the review, not a broken test."""
import importlib.util
import pathlib

from pcbweave import oracle
from pcbweave.geometry import Kernel
from pcbweave.schemas import technology as T

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("synthetic_build_review", ROOT / "fixtures/synthetic/build.py")
BUILD = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(BUILD)

ALL_LAYERS = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
WALL_X = (9.5, 10.5)        # a 1 mm wall of keep-out across the board, forbidding tracks and vias on every layer
GAP = (9.5, 10.5)           # a 1.0 mm opening in it
LEFT_X, RIGHT_X = 3.0, 17.0
ROW_PITCH = 2.5
F_ONLY = {"rules": {"class_layers": {"Default": ["F.Cu"]}}}


def gap_board(n_nets):
    parts = {}
    for k in range(n_nets):
        y = sum(GAP) / 2.0 + (k - (n_nets - 1) / 2.0) * ROW_PITCH
        parts["RL%d" % k] = BUILD.r0603("F", LEFT_X, y, 0.0, "GND", "S%d" % k)
        parts["RR%d" % k] = BUILD.r0603("F", RIGHT_X, y, 0.0, "S%d" % k, "GND")
    w, cx = WALL_X[1] - WALL_X[0], sum(WALL_X) / 2.0
    keep = [{"name": "wall above", "layers": ALL_LAYERS, "forbids": ["tracks", "vias"],
             "polygon": BUILD.rect(w, GAP[0], cx, GAP[0] / 2.0)},
            {"name": "wall below", "layers": ALL_LAYERS, "forbids": ["tracks", "vias"],
             "polygon": BUILD.rect(w, BUILD.SIZE - GAP[1], cx, (BUILD.SIZE + GAP[1]) / 2.0)}]
    return BUILD.board("gap", parts, {"GND": "Power"}, keepouts=keep)


def test_a_1mm_opening_holding_three_default_tracks_is_judged_to_hold_three():
    """Default class: 0.2 mm track, 0.15 mm clearance, pitch 0.35 mm. Three tracks through the 1.0 mm opening, at
    y = 9.6, 9.95, 10.3, are each legal (kernel) and 0.35 mm apart (clear of each other). The oracle counts one track
    per 0.5 mm cell region (capacity 1.43 against an integer demand of 1 per net) and calls one net unfittable."""
    snap = gap_board(3)
    tech = T.resolve(snap["technology"])
    k = Kernel(snap, tech, copper="locked", rule_set="plan")
    default = tech["classes"]["Default"]
    pitch = default["track_width"] + default["clearance"]
    ys = [GAP[0] + default["track_width"] / 2.0 + i * pitch for i in range(3)]
    for y in ys:
        assert k.track_legal((WALL_X[0] - 1.0, y), (WALL_X[1] + 1.0, y), default["track_width"], "F.Cu", None), y
    r = oracle.run(snap, board=F_ONLY)
    assert r.oracle["unfittable"] == [], r.verdict


def test_a_pad_overlapping_a_cutout_is_reported_not_a_crash():
    """R1's right pad (x 15.43..16.23) overlaps a cut-out whose edge is at x = 16.0: a design error the oracle should
    report (or reject with a clear message), not die on with KeyError in Model.wall."""
    parts = {"R1": BUILD.r0603("F", 15.0, 10.0, 0.0, "A", "B"), "R2": BUILD.r0603("F", 5.0, 10.0, 0.0, "A", "B")}
    snap = BUILD.board("cut", parts, cutouts=[BUILD.rect(2.0, 2.0, 17.0, 10.0)])
    oracle.run(snap)


def test_layers_of_a_net_are_the_layers_its_route_uses():
    """CONTRACTS section 7: nets[n].layers is 'the layers its global route uses', the basis of a class_layers
    restriction. A net from a plated through-hole pad to an SMD pad on F, routed straight on F with no via, is
    reported on F.Cu, In2.Cu and B.Cu, because every layer of its own plated pad is counted."""
    r1 = BUILD.r0603("F", 5.0, 10.0, 0.0, "GND", "A")
    pth = r1["pads"][1]
    pth.update(kind="pth", shape="circle", size=[0.9, 0.9], drill={"shape": "circle", "size": [0.4, 0.4]},
               layers=list(ALL_LAYERS))
    parts = {"R1": r1, "R2": BUILD.r0603("F", 15.0, 10.0, 0.0, "A", "GND")}
    r = oracle.run(BUILD.board("pth", parts, {"GND": "Power"}))
    net = r.oracle["nets"]["A"]
    assert net["vias"] == 0
    assert net["layers"] == ["F.Cu"], net


def test_vias_of_different_nets_in_neighbouring_cells_are_not_both_free():
    """A via takes room only in its own 0.5 mm cell, so two nets may put vias in neighbouring cells. On the stripped
    board1 (judged 'all 89 nets fit', no overflow) the oracle's own via points (the first legal sample of each cell, as
    Model._vias picks it) include pairs closer than via diameter + clearance: copper that would short. This is the
    neighbouring-escape-via conflict seen on board1, which the oracle then cannot see."""
    import json
    import math
    from pcbweave.oracle import settings as K
    from pcbweave.oracle.model import Model
    from pcbweave.oracle.route import Router
    snap = json.loads((ROOT / "fixtures/board1_placed/snapshot.json").read_text())
    m = Model(snap)
    r = Router(m).run()      # (with the router's slack one node of this board is over-full by 0.04 tracks)
    s = K.VIA_SAMPLES
    fine = m.grid.refined(s)
    xs, ys = fine.xs(), fine.ys()
    order = sorted(((a, c) for a in range(s) for c in range(s)),
                   key=lambda ac: ((ac[0] - (s - 1) / 2.0) ** 2 + (ac[1] - (s - 1) / 2.0) ** 2, ac))
    nets = {n.name: n for n in m.nets}

    def point(net, cell):
        i, j = divmod(cell, m.cols)
        for a, c in order:
            x, y = float(xs[j * s + c]), float(ys[i * s + a])
            if m.kernel.via((x, y), nets[net].via_type, None).legal:
                return x, y
    placed = [(net, point(net, c), nets[net].via_type) for net, cells in sorted(r.vias.items()) for c in cells]
    conflicts = []
    for a in range(len(placed)):
        for b in range(a + 1, len(placed)):
            (na, pa, va), (nb, pb, vb) = placed[a], placed[b]
            if na == nb:
                continue
            need = (m.rules.via_type(va)["diameter"] + m.rules.via_type(vb)["diameter"]) / 2.0 \
                + m.rules.clearance(None)
            d = math.hypot(pa[0] - pb[0], pa[1] - pb[1])
            if d < need - 1e-9:
                conflicts.append((na, nb, round(d, 3), need))
    assert conflicts == [], conflicts

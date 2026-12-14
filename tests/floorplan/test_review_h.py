"""Cases an adversarial review found: a part that fits the zone's box but not its shape, and a search that
claimed optimality over trees it did not build."""
import copy
import math

from pcbweave.floorplan import Problem
from pcbweave.floorplan.search import Search, rasters_for
from pcbweave import floorplan

from .conftest import board, with_islands, read, FIXTURES

QFN = FIXTURES / "synthetic/qfn16_lower_face.json"


def test_part_must_fit_the_zone_shape_not_its_bounding_box():
    """An L-shaped room with 5.3 mm arms is reported as fitting a 7 x 7 mm part: only the bounding box is checked."""
    t = copy.deepcopy(read(QFN))
    t["parts"]["R1"]["courtyard"] = [[-3.5, -3.5], [3.5, -3.5], [3.5, 3.5], [-3.5, 3.5]]
    t["keepouts"] = [{"name": "blk", "part": None, "layers": ["F.Cu"], "forbids": ["footprints"],
                      "polygon": [[6, 6], [20, 6], [20, 20], [6, 20]], "local": None}]
    fp = [r for r, p in t["parts"].items() if p["face"] == "F"]
    t = with_islands(t, {}, fixed=fp[1:])
    b = board({"a": {"face": "F", "parts": ["R1"]}, "rest": {"face": "F", "parts": fp[1:]},
               "bb": {"face": "B", "parts": [r for r, p in t["parts"].items() if p["face"] == "B"]}}, 0.5)
    r = floorplan.plan(t, b)
    assert not r.fits, "the L zone is 5.3 mm wide everywhere: a 7 x 7 mm part cannot stand in it"


def test_proven_optimal_is_not_beaten_by_another_slicing_grouping():
    """The search reports 'proven optimal' over every slicing tree it builds. A brute force over the same trees with
    the bound turned off must not find a better plan: neither another grouping of the same islands (A | (B | C)
    against (A | B) | C, which place their lines differently) nor a branch the bound cut."""
    snap = with_islands(read(QFN), {}, fixed=["U1"])
    fp = [r for r, p in snap["parts"].items() if p["face"] == "F"]
    bp = [r for r, p in snap["parts"].items() if p["face"] == "B" and r != "U1"]
    isl = {"f%d" % k: {"face": "F", "parts": fp[2 * k:2 * k + 2]} for k in range(4)}
    isl["f0"]["parts"] += fp[8:]
    isl["b0"] = {"face": "B", "parts": bp[:3]}
    isl["b1"] = {"face": "B", "parts": bp[3:]}
    isl["u"] = {"face": "B", "parts": ["U1"]}
    p = Problem(snap, board(isl, 0.5))
    R = rasters_for(p)
    tasks = [(f, R[f].root, tuple(n for n in p.zoned if p.islands[n].face == f)) for f in "FB"]
    s = Search(p, R)
    best = s.run(tasks)

    class BruteForce(Search):
        def bound(self, pending, leaves):
            if pending:
                return -math.inf, None
            return super().bound(pending, leaves)
    s2 = BruteForce(p, R)
    best2 = s2.run(tasks)
    assert s.exhausted and s2.exhausted
    assert best2[0] >= best[0] - 1e-9, "a plan scoring %.2f beats the 'proven optimal' %.2f" % (best2[0], best[0])

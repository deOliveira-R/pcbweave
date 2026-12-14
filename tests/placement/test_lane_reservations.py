"""A reserved lane (a site with no via, its stub alone) in placement: the placer is given discs along it on its
layer's face only, carried by its part when that part moves; the check measures exactly how near a courtyard comes."""
import pytest

from pcbweave import snapshot as S
from pcbweave.placement import check, problem as P
from pcbweave.schemas.technology import resolve

from .conftest import intent

LANE = [[0.25, 1.475], [0.25, 4.0]]      # out of U1's pin 7, library frame (the QFN-16 is on the lower face)
WIDTH = 0.2


def access(snapshot):
    site = {"id": "U1.7", "owner": "escape", "status": "reserved", "frame": "U1", "at": list(LANE[-1]),
            "via_type": None, "net": None, "serves": [["U1", 6]],
            "stub": {"layer": "B.Cu", "width": WIDTH, "points": [list(p) for p in LANE]}}
    return {"schema": "pcbweave-access/1", "technology": snapshot["technology"], "sites": [site]}


def test_a_reserved_lane_becomes_discs_on_its_face(qfn16):
    doc = access(qfn16)
    tech = resolve(qfn16["technology"])
    discs = P.site_discs(tech, qfn16, doc["sites"][0])
    assert len(discs) > 2
    qfn16["parts"]["U1"]["fixed"] = True
    prob = P.build(qfn16, intent(), access=doc)["problem"]
    assert prob["reserved"]["F"] == [] and len(prob["reserved"]["B"]) == len(discs)
    part = qfn16["parts"]["U1"]
    for (x, y, r, owner), (at, radius) in zip(prob["reserved"]["B"], discs):
        assert owner == "U1" and (x, y) == pytest.approx(tuple(S.to_board(part, at))) and r == radius
    qfn16["parts"]["U1"]["fixed"] = False          # a moving U1 carries them, turned with it
    prob = P.build(qfn16, intent(), access=doc)["problem"]
    g = prob["parts"]["U1"]["geom"]
    assert g["90"]["reserved"]["F"] == [] and len(g["90"]["reserved"]["B"]) == len(discs)
    dx, dy, _ = g["90"]["reserved"]["B"][0]
    assert (dx, dy) == pytest.approx(S.local_to_board(discs[0][0], 0, 0, 90, "B"))


def test_the_check_measures_a_lane_exactly(qfn16):
    """A courtyard beside the lane: covered when nearer than the clearance to its stub, not when farther, though
    the placer's discs reach a little beyond the clearance."""
    doc = access(qfn16)
    tech = resolve(qfn16["technology"])
    clearance = P.net_clearance(tech, qfn16, None)
    part = qfn16["parts"]["U1"]
    mid = S.to_board(part, (LANE[0][0], (LANE[0][1] + LANE[1][1]) / 2.0))
    start, aside = S.to_board(part, LANE[0]), S.to_board(part, (LANE[0][0] + 1.0, LANE[0][1]))
    side = (aside[0] - start[0], aside[1] - start[1])           # a unit step across the lane, on the board
    r4 = qfn16["parts"]["R4"]                                   # a part on the lane's face, its courtyard centred
    assert r4["face"] == "B"
    near = min(abs((p[0] - r4["x"]) * side[0] + (p[1] - r4["y"]) * side[1]) for p in S.courtyard(r4))

    def put(gap):
        d = WIDTH / 2.0 + gap + near
        return S.apply_placement(qfn16, {"R4": [mid[0] + side[0] * d, mid[1] + side[1] * d, r4["rotation"]]})

    margin = clearance / 10.0
    assert [h[:3] for h in check.covered_sites(put(clearance - margin), doc)] == [("U1.7", "R4", "B")]
    assert check.covered_sites(put(clearance + margin), doc) == []

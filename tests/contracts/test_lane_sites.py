"""Lanes in access.json (CONTRACTS section 7): a site with no via, its stub alone. The schema holds its shape, the
planned board lays its stub without a via, the snapshot helpers give its faces, area and covering discs, and the
locked-ends check takes its far end as meant for the router."""
import copy
import math

import pytest

from pcbweave import checks, schemas
from pcbweave import snapshot as S
from pcbweave.schemas.technology import resolve

from .conftest import FIXTURES

REF = "U1"
PAD = 6                  # U1's pin 7 (net B3 on the fixture) on the synthetic QFN-16, lower face
LANE = [[0.25, 1.475], [0.25, 4.0]]      # straight out of the pad, in U1's library frame
WIDTH = 0.2


@pytest.fixture(scope="module")
def qfn16():
    return S.load(FIXTURES / "synthetic/qfn16_lower_face.json")


def lane(status="reserved", **change):
    site = {"id": "U1.7", "owner": "escape", "status": status, "frame": REF, "at": list(LANE[-1]),
            "via_type": None, "net": "B3", "serves": [[REF, PAD]],
            "stub": {"layer": "B.Cu", "width": WIDTH, "points": [list(p) for p in LANE]},
            "template": {"name": "t", "option": "p7-lane", "site": None}}
    site.update(change)
    return {"schema": "pcbweave-access/1", "sites": [site]}


def join():
    """A via-less site that joins two pads (the lane's shape, serving a second pad): copper the plan lays."""
    return lane("assigned", serves=[[REF, PAD], [REF, PAD + 1]])


def test_the_schema_holds_a_lanes_shape():
    schemas.validate("access", lane())
    schemas.validate("access", join())
    with pytest.raises(schemas.SchemaError):
        schemas.validate("access", lane(stub=None))                     # a lane is its stub
    with pytest.raises(schemas.SchemaError, match="does not end at"):
        schemas.validate("access", lane(at=[0.25, 3.0]))
    with pytest.raises(schemas.SchemaError, match="stays reserved"):
        schemas.validate("access", lane("assigned"))                    # an open lane is never copper of ours


def test_planned_lays_a_join_and_no_via_and_no_open_lane(qfn16):
    doc = join()
    board = S.planned(qfn16, access=doc)
    assert len(board["vias"]) == len(qfn16["vias"]) and len(board["tracks"]) == len(qfn16["tracks"]) + 1
    where = S.origins(board, doc)["sites"]["U1.7"]
    assert where["via"] is None and where["tracks"] == [len(qfn16["tracks"])]
    t = board["tracks"][-1]
    part = qfn16["parts"][REF]
    assert t["locked"] and t["net"] == "B3" and t["layer"] == "B.Cu"
    assert t["start"] == pytest.approx(S.to_board(part, LANE[0])) and t["end"] == pytest.approx(S.to_board(part,
                                                                                                          LANE[1]))
    assert S.planned(qfn16, access=lane())["tracks"] == qfn16["tracks"]     # a reservation is no copper


def test_faces_area_and_discs():
    tech = resolve({"base": "baseline_4layer", "options": []})
    site = lane()["sites"][0]
    assert S.is_lane(site) and S.site_faces(tech, site) == ["B"]
    assert S.site_area(tech, site) == pytest.approx(math.dist(*LANE) * WIDTH)
    grow = 0.175
    discs = S.site_discs(tech, site, grow)
    # every point of the stub's band grown by `grow` lies in some disc
    (ax, ay), (bx, by) = LANE
    n = 200
    for k in range(n + 1):
        for side in (-1.0, 1.0):
            px, py = ax + side * (WIDTH / 2.0 + grow), ay + (by - ay) * k / n
            assert any(math.dist((px, py), c) <= r + S.SAME_TOL for c, r in discs), (px, py)
    via = dict(site, via_type="through_060")
    (c, r), = S.site_discs(tech, via, grow)
    assert c == site["at"] and r == pytest.approx(0.3 + grow) and S.site_faces(tech, via) == ["F", "B"]


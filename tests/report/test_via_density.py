"""via_density: a crowd of vias is flagged, the real board's spread is not."""
import copy

from pcbweave.checks import via_density

from .conftest import FIXTURES, read


def _vias(points):
    return [{"net": "GND", "at": list(p), "diameter": 0.6, "drill": 0.3, "layers": ["F.Cu", "B.Cu"],
             "via_type": "through_060", "locked": True} for p in points]


def test_a_crowd_is_flagged():
    snap = copy.deepcopy(read(FIXTURES / "synthetic/plane_pads.json"))
    snap["vias"] = _vias([(6 + 0.9 * i, 6 + 0.9 * j) for i in range(4) for j in range(4)])
    r = via_density.run(snap, {})
    assert r["status"] == "fail"
    (f,) = r["findings"]
    assert f["code"] == "via_density.crowded" and f["where"]["box"] == [5.0, 5.0, 10.0, 10.0]
    assert r["metrics"]["regions_over_limit"] == 1 and r["metrics"]["max_via_share"] > via_density.MAX_VIA_SHARE


def test_the_same_vias_spread_out_pass():
    snap = copy.deepcopy(read(FIXTURES / "synthetic/plane_pads.json"))
    snap["vias"] = _vias([(1 + 4.5 * i, 1 + 4.5 * j) for i in range(4) for j in range(4)])
    assert via_density.run(snap, {})["status"] == "pass"


def test_zones_are_the_regions_when_given(board1, board1_zones):
    r = via_density.run(board1, {"zones": board1_zones})
    assert r["metrics"]["regions"] == len(board1_zones["zones"]) and r["status"] == "pass"


def test_real_board_is_not_crowded(board1):
    r = via_density.run(board1, {})
    assert r["status"] == "pass" and r["metrics"]["vias"] == len(board1["vias"])
    assert 0 < r["metrics"]["max_via_share"] < via_density.MAX_VIA_SHARE

"""The plane_access check: counts uncovered pads, rejects illegal and misfit plane sites."""
import copy

from pcbweave import checks, schemas, snapshot as S
from pcbweave.plane import plan

from .conftest import FIXTURES, read


def entry(s, **decisions):
    return checks.run_all(s, only=["plane_access"], decisions=decisions)[0]


def test_reference_boards():
    e = entry(read(FIXTURES / "router/snapshot.json"))
    assert e["status"] == "fail" and e["metrics"]["plane_pads_uncovered"] == 6
    assert sorted(f["where"]["pad"][0] for f in e["findings"]) == ["C105", "C214", "C231", "D103", "Q303", "R315"]
    assert entry(read(FIXTURES / "board1_rev_b/snapshot.json"))["metrics"]["plane_pads_uncovered"] == 26


def test_planned_synthetic_passes(plane_pads):
    r = plan(plane_pads)
    schemas.validate("access", r.access)
    e = entry(plane_pads, access=r.access)
    assert e["status"] == "pass", e
    assert e["metrics"]["plane_pads_uncovered"] == 0 and e["metrics"]["plane_sites"] == 6


def test_illegal_and_misfit_sites_are_found(plane_pads):
    r = plan(plane_pads)
    bad = copy.deepcopy(r.access)
    c1 = next(x for x in bad["sites"] if x["serves"] == [["C1", 1]])
    vcc = plane_pads["parts"]["C1"]["pads"][0]
    c1["at"] = [vcc["x"], vcc["y"]]                       # onto the other pad of the part
    c1["stub"]["points"][-1] = c1["at"]
    c2 = next(x for x in bad["sites"] if x["serves"] == [["C2", 1]])
    c2["stub"]["layer"] = "B.Cu"                          # C2's pad is on F.Cu
    e = entry(plane_pads, access=bad)
    codes = sorted({f["code"] for f in e["findings"]})
    assert e["status"] == "fail"
    assert "plane_access.illegal_site" in codes and "plane_access.misfit" in codes
    assert e["metrics"]["plane_sites_misfit"] == 1


def test_uncovered_without_access(plane_pads):
    e = entry(plane_pads)
    assert e["status"] == "fail" and e["metrics"]["plane_pads_uncovered"] == 6


def test_check_after_the_writer(plane_pads):
    """The board after the writer carries the plane vias and stubs, and access.json still lists them: the same
    copper in both is judged once, and the check passes."""
    s = copy.deepcopy(plane_pads)
    s["technology"] = {"base": "baseline_4layer", "options": ["via_in_pad"]}
    r = plan(s)
    assert any(x["via_type"] == "through_060_in_pad" for x in r.sites)
    board = S.planned(s, access=r.access)
    for v in board["vias"]:                # as exported: a via is named by the first type of its size
        v["via_type"] = "through_060"
    e = entry(board, access=r.access)
    assert e["status"] == "pass", e
    assert entry(board)["metrics"]["plane_pads_uncovered"] == 0

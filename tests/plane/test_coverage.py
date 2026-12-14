"""coverage agrees with the contracts' reference count (tests/contracts/test_additions.py plane_pads_uncovered)."""
from pcbweave import snapshot as S
from pcbweave.plane import coverage

from .conftest import FIXTURES, board1_decisions_without_plane_access, read


def names(s, pads):
    return [coverage.pad_name(s, p) for p in pads]


def test_reference_counts():
    before = read(FIXTURES / "board1_rev_b/snapshot.json")
    now = read(FIXTURES / "router/snapshot.json")
    assert len(coverage.uncovered(before)["GND"]) == 26
    assert names(now, coverage.uncovered(now)["GND"]) == ["C105.2", "C214.2", "C231.2", "D103.1", "Q303.1", "R315.2"]


def test_decisions_count_like_the_board():
    """The stripped board with rev_c's decisions as files counts the same pads as rev_c's own copper."""
    placed = read(FIXTURES / "board1_placed/snapshot.json")
    access = read(FIXTURES / "board1_rev_c/access.json")
    pre = read(FIXTURES / "board1_rev_c/preroutes.json")
    assert names(placed, coverage.uncovered(S.planned(placed, access=access, preroutes=pre))["GND"]) == \
        ["C105.2", "C214.2", "C231.2", "D103.1", "Q303.1", "R315.2"]
    # without the old plane-access copper, every pad not served by a route's via is uncovered again
    a, p = board1_decisions_without_plane_access()
    assert len(coverage.uncovered(S.planned(placed, access=a, preroutes=p))["GND"]) == 74
    assert len(coverage.uncovered(placed)["GND"]) == 80


def test_blind_via_that_misses_the_plane_does_not_count(plane_pads):
    s = plane_pads
    ref, i = coverage.surface_pads(s, "GND")[0]
    pad = s["parts"][ref]["pads"][i]
    via = {"net": "GND", "at": [pad["x"], pad["y"]], "radius": 0.3, "span": ["In2.Cu", "B.Cu"]}
    tracks = []
    assert coverage.covered_pads(s, "GND", ["In1.Cu"], tracks, [via])[(ref, i)] is False
    via["span"] = ["F.Cu", "In1.Cu"] if pad["layers"] == ["F.Cu"] else ["In1.Cu", "B.Cu"]
    assert coverage.covered_pads(s, "GND", ["In1.Cu"], tracks, [via])[(ref, i)] is True

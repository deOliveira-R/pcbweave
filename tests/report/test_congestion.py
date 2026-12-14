"""congestion: the smoothing, and what the check says on boards that are, and are not, crowded."""
import numpy as np
import pytest

from pcbweave.checks import congestion

from .conftest import FIXTURES, read

NETS = 60       # nets in the crowded board: many more wires than the strip they all want can hold


def test_neighbourhood_mean_is_the_mean_of_the_on_board_neighbours():
    rng = np.random.default_rng(1)
    values = rng.random((7, 9))
    on = rng.random((7, 9)) > 0.2
    got = congestion.neighbourhood_mean(values, on, 2)
    for i in range(7):
        for j in range(9):
            win = (slice(max(0, i - 2), i + 3), slice(max(0, j - 2), j + 3))
            m = on[win]
            want = values[win][m].mean() if m.any() else 0.0
            assert got[i, j] == pytest.approx(want)


def test_real_board_lists_its_hot_spots_worst_first(board1):
    r = congestion.run(board1, {})
    spots = [f for f in r["findings"] if f["code"] == "congestion.hot_spot"]
    assert spots and r["metrics"]["hot_spots"] >= len(spots)
    assert len(spots) <= congestion.WORST_SPOTS
    for f in spots:
        assert len(f["where"]["cell"]) == 2 and len(f["where"]["box"]) == 4
    assert r["metrics"]["peak_overflow_tracks"] > 0


def test_an_empty_board_has_no_congestion():
    snap = read(FIXTURES / "synthetic/plane_pads.json")
    r = congestion.run(snap, {})
    assert r["status"] == "pass" and r["metrics"]["cells_over_capacity"] == 0 and not r["findings"]


def test_many_nets_across_a_small_board_fail():
    """Many nets (NETS) whose pads sit at the two ends of a 20 mm row, all wanting the same strip."""
    snap = read(FIXTURES / "synthetic/overfull_zone.json")
    pad = snap["parts"]["R1"]["pads"][0]
    parts, nets = {}, {}
    for k in range(NETS):
        for end, x in (("a", 2.0), ("b", 18.0)):
            ref = "T%d%s" % (k, end)
            p = {**snap["parts"]["R1"], "pads": [{**pad, "number": "1", "net": "N%d" % k, "x": x, "y": 10.0 + 0.02 * k,
                                                  "layers": ["F.Cu"]}], "paste": []}
            parts[ref] = p
        nets["N%d" % k] = {"class": "Default", "pads": [["T%da" % k, 0], ["T%db" % k, 0]]}
    snap = {**snap, "parts": parts, "nets": nets, "plane_nets": [], "tracks": [], "vias": []}
    r = congestion.run(snap, {})
    assert r["status"] == "fail" and r["findings"][0]["code"] == "congestion.over_limit"

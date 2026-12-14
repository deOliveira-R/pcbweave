"""Adversarial review of the campaign tool: each test below failed before the review's fixes and guards against its
defect."""
import copy

from pcbweave.campaign import variation
from pcbweave.campaign import run as R

from .conftest import SYNTHETIC, read
from .test_run import FakeTools, go

SNAP = read(SYNTHETIC / "qfn16_lower_face.json")
NETS = ["A1", "A2", "GND"]


def test_consecutive_campaign_seeds_repeat_variants():
    """Seed s run k+1 and seed s+1 run k are the same variant: two campaigns with neighbouring seeds repeat runs
    (the router is repeatable on identical input, so the repeat measures nothing)."""
    a = variation.make_variant(SNAP, NETS, 1000, 1, ["net_order", "part_shift"])
    b = variation.make_variant(SNAP, NETS, 1001, 0, ["net_order", "part_shift"])
    assert (a["net_order"], a["part_shift"]) != (b["net_order"], b["part_shift"])


def test_unlocked_copper_on_a_pad_does_not_anchor_the_part():
    """A part with an unlocked track ending on its pad is called free and is shifted, leaving the track behind."""
    snap = copy.deepcopy(SNAP)
    pad = snap["parts"]["R2"]["pads"][0]
    snap["tracks"].append({"net": pad["net"], "layer": pad["layers"][0], "width": 0.2, "start": [pad["x"], pad["y"]],
                           "end": [pad["x"] + 1, pad["y"]], "locked": False})
    assert "R2" not in variation.free_parts(snap)


def test_locked_track_running_through_a_pad_does_not_anchor_the_part():
    """Only the END of a locked track counts; one that passes across the pad's middle does not anchor the part."""
    snap = copy.deepcopy(SNAP)
    pad = snap["parts"]["R2"]["pads"][0]
    snap["tracks"].append({"net": pad["net"], "layer": pad["layers"][0], "width": 0.2,
                           "start": [pad["x"] - 2, pad["y"]], "end": [pad["x"] + 2, pad["y"]], "locked": True})
    assert "R2" not in variation.free_parts(snap)


def test_timed_out_run_is_not_in_the_statistics(tmp_path):
    """A run that times out is dropped from median/minimum/complete share: the statistics condition on finishing."""
    doc, _ = go(tmp_path, FakeTools(timeout_runs=[0, 1]), n=4, rounds=1)
    assert doc["stats"]["runs"] == 4

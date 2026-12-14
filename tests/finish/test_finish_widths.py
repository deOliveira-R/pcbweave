"""The track-width check on the synthetic plane_pads board (GND and VCC in the Power class, 0.5 mm)."""
from pcbweave.finish import widths

from .conftest import TECH, pad_at, track, via

FULL = TECH["classes"]["Power"]["track_width"]
THIN = 0.3


def test_full_width_and_neck_downs_pass(plane_pads):
    a = pad_at(plane_pads, "C1", "1")
    track(plane_pads, "VCC", "F.Cu", a, (a[0], 2.0), width=THIN)           # a neck out of the pad ...
    track(plane_pads, "VCC", "F.Cu", (a[0], 2.0), (8.0, 2.0), width=FULL)  # ... then the class width
    g1, g2 = pad_at(plane_pads, "C5", "2"), pad_at(plane_pads, "C2", "2")
    via(plane_pads, "GND", (17.0, 17.0))
    track(plane_pads, "GND", "F.Cu", g1, (17.0, 17.0), width=THIN)         # two necks from two pads to one via:
    track(plane_pads, "GND", "F.Cu", (g2[0] + 3.0, g2[1]), (17.0, 17.0), width=THIN)   # two runs
    track(plane_pads, "GND", "F.Cu", g2, (g2[0] + 3.0, g2[1]), width=THIN)
    r = widths.check(plane_pads, TECH)
    assert r["narrow"] == 1 and r["necks"] == 2, r                         # the via splits; the 2nd run is too long
    [f] = r["findings"]
    assert f["net"] == "GND" and f["into_pad"] and f["length"] > widths.NECK_MAX_LENGTH and f["tracks"] == 2


def test_a_narrow_stretch_away_from_pads_is_reported(plane_pads):
    a = pad_at(plane_pads, "C1", "1")
    track(plane_pads, "VCC", "F.Cu", a, (a[0], 2.0), width=FULL)
    track(plane_pads, "VCC", "F.Cu", (a[0], 2.0), (6.0, 2.0), width=THIN)
    track(plane_pads, "VCC", "F.Cu", (6.0, 2.0), (8.0, 2.0), width=FULL)
    r = widths.check(plane_pads, TECH)
    assert r["necks"] == 0 and [(f["net"], f["into_pad"], f["widths"]) for f in r["findings"]] == [
        ("VCC", False, [THIN])]


def test_other_classes_answer_to_the_boards_least_width_only(qfn):
    least = TECH["rules"]["min_track_width"]
    a = pad_at(qfn, "R1", "1")
    track(qfn, "A1", "F.Cu", a, (1.0, a[1]), width=least)                  # a Default-class signal, below its class
    assert widths.check(qfn, TECH)["findings"] == []
    track(qfn, "A1", "F.Cu", (1.0, a[1]), (1.0, a[1] + 1.0), width=least - 0.01)   # what no maker etches
    [f] = widths.check(qfn, TECH)["findings"]
    assert (f["net"], f["least"], f["widths"]) == ("A1", least, [least - 0.01])
    assert f["class_width"] == TECH["classes"]["Default"]["track_width"]

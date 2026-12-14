"""Adversarial tests for the report (pcbweave.report): each test fails while the flaw stands."""
import copy
import json
import pathlib

from pcbweave.checks import via_density, zone_fill

FIX = pathlib.Path(__file__).resolve().parents[2] / "fixtures" / "synthetic"


def _load():
    return (json.loads((FIX / "overfull_zone.json").read_text()),
            json.loads((FIX / "overfull_zone.zones.json").read_text()))


def test_zone_fill_does_not_count_room_off_the_board():
    snap, zones = _load()          # the board is 20 x 20 mm, the ten parts need 43 mm2
    zones["zones"][0]["polygon"] = [[30, 30], [50, 30], [50, 50], [30, 50]]     # wholly off the board
    r = zone_fill.run(snap, {"zones": zones})
    assert r["status"] == "fail", "a zone standing outside the outline was given 400 mm2 of usable room"


def test_zone_fill_does_not_count_a_cutout_as_room():
    snap, zones = _load()
    snap = copy.deepcopy(snap)
    snap["cutouts"] = [[[3, 3], [17, 3], [17, 17], [3, 17]]]
    zones["zones"][0]["polygon"] = [[4, 4], [16, 4], [16, 16], [4, 16]]         # entirely over the hole
    r = zone_fill.run(snap, {"zones": zones})
    assert r["status"] == "fail", "a zone entirely over a cut-out was given its whole area as room"


def test_via_density_does_not_count_stacked_vias_twice():
    snap, zones = _load()
    snap = copy.deepcopy(snap)
    one = {"at": [6.0, 6.0], "net": "N0", "diameter": 0.5, "drill": 0.25, "locked": False,
           "layers": ["F.Cu", "B.Cu"]}
    snap["vias"] = [one]
    single = via_density.run(snap, {"zones": zones})["metrics"]["max_via_share"]
    snap["vias"] = [one, dict(one)]
    double = via_density.run(snap, {"zones": zones})["metrics"]["max_via_share"]
    assert double == single, "two vias at one point take twice the area of one"

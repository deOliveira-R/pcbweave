"""Stitching on the synthetic plane_pads board (20 x 20 mm, a GND plane on In1, a no-via keep-out, a cut-out), with
fills given by hand as kicad_finish.py fills writes them."""
import pytest

from pcbweave import snapshot as S
from pcbweave.finish import pours, stitch
from pcbweave.geometry import Kernel
from pcbweave.geometry.primitives import point_polygon

from .conftest import TECH

PITCH = 2.0
HOLE = [[2.0, 12.0], [8.0, 12.0], [8.0, 18.0], [2.0, 18.0]]      # a hole in the F.Cu pour (where other copper was)
VCC_BOX = [[12.0, 12.0], [20.0, 12.0], [20.0, 20.0], [12.0, 20.0]]
WHOLE = [[0.0, 0.0], [20.0, 0.0], [20.0, 20.0], [0.0, 20.0]]


def intent(pitch=PITCH, **extra):
    return {"routes": [dict({"id": "stitch", "kind": "stitching", "net": "GND", "pitch": pitch, "why": "test"}, **extra)]}


def fills(gnd_f=True):
    zones = [{"name": "plane", "net": "GND", "layer": "In1.Cu", "polygons": [{"outline": WHOLE, "holes": []}]},
             {"name": "vcc", "net": "VCC", "layer": "B.Cu", "polygons": [{"outline": VCC_BOX, "holes": []}]}]
    if gnd_f:
        zones.append({"name": "pour", "net": "GND", "layer": "F.Cu", "polygons": [{"outline": WHOLE, "holes": [HOLE]}]})
    return pours.Fills({"zones": zones})


def test_vias_stand_where_the_pour_holds_them_and_are_legal(plane_pads):
    vias, [rec] = stitch.plan(plane_pads, fills(), intent(), TECH)
    assert rec["placed"] == len(vias) > 0
    assert rec["legal"] == rec["placed"] + rec["under_part"] + rec["no_fill"] + rec["other_net"]
    k, f = Kernel(plane_pads, TECH, rule_set="plan"), fills()
    reach = TECH["via_types"]["through_060"]["diameter"] / 2 + k.rules.clearance("GND")
    for v in vias:
        assert v["via_type"] == "through_060" and v["intent"] == "stitch" and v["net"] == "GND"
        assert k.via(v["at"], "through_060", "GND").legal
        assert f.depth("GND", "F.Cu", v["at"]) >= 0.3                 # wholly in the pour (in the hole: it would dangle)
        assert f.distance("VCC", "B.Cu", v["at"]) >= reach             # it would cut the VCC copper
        assert v["at"][0] % PITCH == 0 and v["at"][1] % PITCH == 0
        assert all(point_polygon(*v["at"], S.courtyard(p)) >= stitch.COURTYARD_MARGIN
                   for p in plane_pads["parts"].values())
    assert rec["no_fill"] > 0 and rec["other_net"] > 0 and rec["under_part"] > 0


def test_no_outer_pour_no_via(plane_pads):
    vias, [rec] = stitch.plan(plane_pads, fills(gnd_f=False), intent(), TECH)
    assert vias == [] and rec["under_part"] + rec["no_fill"] + rec["other_net"] == rec["legal"]


def test_the_intent_names_the_via_type_or_the_class_gives_it(plane_pads):
    _, [rec] = stitch.plan(plane_pads, fills(), intent(), TECH)
    assert rec["via_type"] == TECH["classes"]["Power"]["via_type"]
    with pytest.raises(ValueError, match="hole-to-hole"):
        stitch.plan(plane_pads, fills(), intent(pitch=0.5), TECH)


def test_fill_distance_counts_holes():
    f = fills()
    assert f.distance("GND", "F.Cu", (1.0, 1.0)) == 0.0
    assert f.distance("GND", "F.Cu", (5.0, 15.0)) == pytest.approx(3.0)    # 3 mm from the hole's edge
    assert f.distance("GND", "B.Cu", (1.0, 1.0)) == float("inf")
    assert f.depth("GND", "F.Cu", (1.0, 1.0)) == pytest.approx(1.0) and f.depth("GND", "F.Cu", (5.0, 15.0)) == 0.0
    assert f.layers_holding("GND", (5.0, 15.0), 0.3) == ["In1.Cu"]
    assert f.layers_holding("GND", (1.0, 1.0), 0.3) == ["F.Cu", "In1.Cu"]
    assert f.layers_holding("GND", (2.0, 11.8), 0.3) == ["In1.Cu"]           # 0.2 mm from the hole: half a via


def test_finish_zones_are_only_the_finish_stage():
    pre = {"schema": "pcbweave-preroutes/1", "tracks": [{"intent": "x"}], "vias": [{"intent": "x"}],
           "zones": [{"stage": "plane", "name": "p"}, {"stage": "finish", "name": "f"}]}
    doc = pours.finish_zones(pre)
    assert doc["tracks"] == [] and doc["vias"] == [] and [z["name"] for z in doc["zones"]] == ["f"]

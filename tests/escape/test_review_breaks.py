"""Guards against defects an adversarial review found in the escape planner (pcbweave.escape):

1-2. pin_access counts a site only when copper joins the pin to the via: a stub that stops short, or one on a layer
     the pad is not on, joins nothing.
3.   The diagnostic relaxation (allow_missing) names the signals when only one side of an FDCAN pair changes face
     and that side cannot get a via.
4.   A net the board has on an MCU I/O pin that board.toml's signals forget is refused, not silently disconnected.
5.   An exposed pad split in several pads that share its number is not taken for peripheral pins.
"""
import copy

import pytest

from pcbweave import checks, snapshot as S
from pcbweave.escape import Infeasible, plan
from pcbweave.escape import template as T

from .conftest import QFN16, qfn16_intent


@pytest.fixture(scope="module")
def tmpl(qfn16):
    return T.build(qfn16["parts"][QFN16], qfn16["technology"], "qfn16_review", "Default")


@pytest.fixture(scope="module")
def good(qfn16, tmpl):
    return plan(qfn16, qfn16_intent(), QFN16, tmpl, placed=True)


def _check(snapshot, pinmap, access, intent=None):
    e = checks.run_all(snapshot, {"pinmap": pinmap, "access": access, "board": intent or qfn16_intent()},
                       only=["pin_access"])[0]
    assert e["status"] in ("pass", "fail"), e["summary"]
    return e


def test_pin_access_rejects_a_stub_that_stops_short_of_its_via(qfn16, good):
    """The first escape site's stub cut to 10 um long: it leaves the pad but never reaches the via."""
    access = copy.deepcopy(good.access)
    points = access["sites"][0]["stub"]["points"]
    points[1:] = [[points[0][0] + 0.01, points[0][1]]]
    e = _check(qfn16, good.pinmap, access)
    assert e["metrics"]["pin_access_missing"] == 1, e["metrics"]


def test_pin_access_rejects_a_stub_on_the_far_layer(qfn16, good):
    """The stub of a lower-face pin drawn on F.Cu: it cannot leave the pad, which is on B.Cu only."""
    access = copy.deepcopy(good.access)
    access["sites"][0]["stub"]["layer"] = "F.Cu"
    e = _check(qfn16, good.pinmap, access)
    assert e["metrics"]["pin_access_missing"] == 1, e["metrics"]


def test_relaxation_names_signals_when_one_fdcan_side_stays_on_face(qfn16, tmpl):
    snap = copy.deepcopy(qfn16)
    S.place_part(snap, "R11", 10.0, 3.0, 0.0, face="B")      # D1 (fdcan_rx) now stays on the MCU's face; D2 still changes
    snap["keepouts"].append({"name": "no vias", "layers": ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
                             "polygon": snap["outline"], "forbids": ["vias"], "part": None, "local": None})
    try:
        r = plan(snap, qfn16_intent(), QFN16, tmpl, placed=True, allow_missing=True)
    except Infeasible as e:
        pytest.fail("the relaxation should name the signals without a via, it raised: %s" % e)
    assert "D2" in r.stats["missing"]


def test_a_net_the_intent_forgets_is_not_silently_dropped(qfn16, tmpl):
    intent = qfn16_intent()
    intent["mcu"][QFN16]["signals"] = [s for s in intent["mcu"][QFN16]["signals"] if s["net"] != "C4"]
    try:
        r = plan(qfn16, intent, QFN16, tmpl, placed=True)
    except ValueError:
        return                                     # refusing the input is a correct answer
    e = _check(qfn16, r.pinmap, r.access, intent)
    assert e["status"] == "fail", "net C4 (on I/O pin 12 of the board) vanished from the pin map, and pin_access passed"


def test_a_split_exposed_pad_is_not_a_pin(qfn16):
    """The exposed pad split in four SMD pads sharing number 17 (docs/CONTRACTS.md section 1 allows it), none of
    which covers the package centre: they are not peripheral pins."""
    part = copy.deepcopy(qfn16["parts"][QFN16])
    ep = next(p for p in part["pads"] if p["number"] == "17")
    part["pads"].remove(ep)
    h = 0.4                                   # half side of each quarter (the 1.7 mm pad, a 0.1 mm gap between)
    for cx, cy in ((-0.45, -0.45), (0.45, -0.45), (0.45, 0.45), (-0.45, 0.45)):
        part["pads"].append(dict(copy.deepcopy(ep), size=[2 * h, 2 * h], at=[cx, cy],
                                 outline=[[cx - h, cy - h], [cx + h, cy - h], [cx + h, cy + h], [cx - h, cy + h]]))
    pins = T.package_pins(part)
    assert sorted(pins, key=int) == [str(n) for n in range(1, 17)]

"""The current-path check on the synthetic plane_pads board: declared pads must be one piece of wide copper."""
from pcbweave.finish import current

from .conftest import TECH, pad_at, track, via

WIDE = TECH["classes"]["Power"]["track_width"]
THIN = TECH["classes"]["Default"]["track_width"]
PATH = {"net": "VCC", "pads": ["C1.1", "C2.1"], "width": WIDE, "why": "test"}


def ends(snap):
    return pad_at(snap, "C1", "1"), pad_at(snap, "C2", "1")


def test_a_wide_track_joins_the_path_and_a_thin_one_does_not(plane_pads):
    a, b = ends(plane_pads)
    k = track(plane_pads, "VCC", "F.Cu", a, b, width=THIN)
    r = current.check(plane_pads, [PATH], TECH)
    assert r["open"] == 1 and r["paths"][0]["pieces"] == [["C1.1"], ["C2.1"]]
    assert "C1.1 | C2.1" in current.problems(r)[0]
    plane_pads["tracks"][k]["width"] = WIDE
    r = current.check(plane_pads, [PATH], TECH)
    assert r["open"] == 0 and r["paths"][0]["joined"] and current.problems(r) == []


def test_one_thin_stretch_in_a_wide_run_opens_the_path(plane_pads):
    a, b = ends(plane_pads)
    m1, m2 = (a[0], a[1] - 2.0), (b[0], a[1] - 2.0)
    track(plane_pads, "VCC", "F.Cu", a, m1, width=WIDE)
    track(plane_pads, "VCC", "F.Cu", m1, m2, width=THIN)
    track(plane_pads, "VCC", "F.Cu", m2, b, width=WIDE)
    assert current.check(plane_pads, [PATH], TECH)["open"] == 1


def test_vias_and_another_layer_carry_the_path(plane_pads):
    a, b = ends(plane_pads)
    m1, m2 = (a[0], a[1] - 2.0), (b[0], a[1] - 2.0)
    track(plane_pads, "VCC", "F.Cu", a, m1, width=WIDE)
    via(plane_pads, "VCC", m1)
    track(plane_pads, "VCC", "B.Cu", m1, m2, width=WIDE)
    track(plane_pads, "VCC", "F.Cu", m2, b, width=WIDE)
    assert current.check(plane_pads, [PATH], TECH)["open"] == 1          # no via at the far end yet
    via(plane_pads, "VCC", m2)
    assert current.check(plane_pads, [PATH], TECH)["open"] == 0


def test_a_pour_still_to_be_made_counts_on_the_plan(plane_pads):
    a, b = ends(plane_pads)
    x0, x1 = min(a[0], b[0]) - 0.1, max(a[0], b[0]) + 0.1
    y0, y1 = min(a[1], b[1]) - 0.1, max(a[1], b[1]) + 0.1
    zone = {"name": "pour", "net": "VCC", "layers": ["F.Cu"], "polygon": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]}
    assert current.check(plane_pads, [PATH], TECH)["open"] == 1
    assert current.check(plane_pads, [PATH], TECH, zones=[zone])["open"] == 0
    assert current.check(plane_pads, [PATH], TECH, zones=[dict(zone, net="GND")])["open"] == 1


def test_a_declared_pad_the_board_does_not_have_is_reported(plane_pads):
    a, b = ends(plane_pads)
    track(plane_pads, "VCC", "F.Cu", a, b, width=WIDE)
    r = current.check(plane_pads, [dict(PATH, pads=PATH["pads"] + ["C9.7"])], TECH)
    assert r["open"] == 1 and ["missing C9.7"] in r["paths"][0]["pieces"]


def test_pads_whose_copper_overlaps_are_one_land(plane_pads):
    """A power package's tab and the pins on it carry one number and no track: they are one piece as they stand."""
    c1 = plane_pads["parts"]["C1"]["pads"]
    a = pad_at(plane_pads, "C1", "1")
    twin = dict(c1[0], x=a[0], y=a[1] + c1[0]["size"][1] / 2.0)             # half over the first pad
    c1.append(twin)
    plane_pads["nets"]["VCC"]["pads"].append(["C1", len(c1) - 1])
    r = current.check(plane_pads, [dict(PATH, pads=["C1.1"])], TECH)
    assert r["paths"][0]["pieces"] == [["C1.1"]] and r["open"] == 0
    twin["y"] = a[1] + 3.0 * c1[0]["size"][1]                               # well apart: two lands of one number
    assert current.check(plane_pads, [dict(PATH, pads=["C1.1"])], TECH)["open"] == 1

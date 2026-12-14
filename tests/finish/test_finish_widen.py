"""Widening the narrow runs, on the synthetic plane_pads board (GND and VCC in the Power class, 0.5 mm wide,
0.15 mm clearance), with tracks laid by hand clear of every pad."""
import pytest

from pcbweave.finish import widen, widths
from pcbweave.schemas import technology as T

from .conftest import TECH, pad_at, track

FULL = TECH["classes"]["Power"]["track_width"]
THIN = 0.3
Y = 2.0                    # the narrow VCC run lies along this line, from X0 to X1
X0, X1 = 3.0, 8.0


def narrow_run(snap):
    track(snap, "VCC", "F.Cu", (X0, Y), (6.0, Y), width=THIN)
    track(snap, "VCC", "F.Cu", (6.0, Y), (X1, Y), width=THIN)


def test_a_run_with_room_gets_its_class_width(plane_pads):
    narrow_run(plane_pads)
    edits, [r] = widen.plan(plane_pads, technology=TECH)
    assert r["became"] == FULL and r["blocked_by"] == [] and r["was"] == [THIN]
    assert [e["width"] for e in edits["set_width"]] == [FULL, FULL]         # the whole run, never one track


@pytest.mark.parametrize("gap, became", [(0.62, 0.4), (0.55, None)])
def test_a_crowded_run_takes_the_widest_legal_step_or_stays(plane_pads, gap, became):
    narrow_run(plane_pads)
    track(plane_pads, "GND", "F.Cu", (X0, Y + gap), (X1, Y + gap), width=FULL)
    edits, [r] = widen.plan(plane_pads, technology=TECH)
    assert r["became"] == became
    assert [e["width"] for e in edits["set_width"]] == ([] if became is None else [became, became])
    assert {(b["rule"], b["obstacle"]) for b in r["blocked_by"]} == {("clearance", "track of GND")}


def test_runs_of_two_nets_are_judged_against_each_others_new_width(plane_pads):
    narrow_run(plane_pads)
    track(plane_pads, "GND", "F.Cu", (X0, Y + 0.62), (X1, Y + 0.62), width=THIN)
    _, rec = widen.plan(plane_pads, technology=TECH)
    # GND first (nets in order) takes the class width; VCC beside it then has room for 0.4 only
    assert [(r["net"], r["became"]) for r in rec] == [("GND", FULL), ("VCC", 0.4)]


def test_the_ladder():
    assert T.width_ladder(0.5, 0.3) == [0.5, 0.45, 0.4, 0.35]
    assert T.width_ladder(0.5, 0.375) == [0.5, 0.45, 0.4]


def test_a_shrunk_signal_run_gets_its_class_width_back(qfn):
    """The router lays a signal at a fraction of its width to pass a tight place: legal, and given back where
    there is room."""
    full = TECH["classes"]["Default"]["track_width"]
    a = pad_at(qfn, "R1", "1")
    track(qfn, "A1", "F.Cu", a, (1.0, a[1]), width=full * 0.75)
    assert widths.check(qfn, TECH)["findings"] == []
    edits, [r] = widen.plan(qfn, technology=TECH)
    assert (r["net"], r["became"], r["least"]) == ("A1", full, TECH["rules"]["min_track_width"])
    assert [e["width"] for e in edits["set_width"]] == [full]

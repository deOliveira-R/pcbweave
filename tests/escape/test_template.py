"""Fan-out templates: drawn from the footprint and the technology, every spacing obeyed, and board1's committed
template reproduced."""
import copy
import math

import pytest

from pcbweave import schemas
from pcbweave import snapshot as S
from pcbweave.snapshot import SAME_TOL
from pcbweave.escape import template as T
from pcbweave.geometry.items import pad_core
from pcbweave.geometry.kernel import GEOM_EPS
from pcbweave.geometry.primitives import core_distance, point_in_polygon, point_polygon_edges
from pcbweave.schemas.technology import resolve

from .conftest import BOARD1_MCU, BOARD1_TEMPLATE, QFN16


def library_cores(part):
    lib = dict(part, face="F", x=0.0, y=0.0, rotation=0.0)
    return [pad_core(lib, dict(p, x=p["at"][0], y=p["at"][1])) for p in part["pads"] if p["layers"]]


def test_committed_board1_template_is_reproduced(board1_placed, board1_template):
    """pcbweave/templates/qfn48_7x7_p05.json is what the template generator (`pcbweave.escape template`) draws from the
    footprint and technology."""
    again = T.build(board1_placed["parts"][BOARD1_MCU], board1_placed["technology"], BOARD1_TEMPLATE, "Default")
    assert again == board1_template


@pytest.mark.parametrize("which", ["board1", "qfn16"])
def test_spacings_hold(which, board1_placed, qfn16, board1_template):
    snap, ref = (board1_placed, BOARD1_MCU) if which == "board1" else (qfn16, QFN16)
    part = snap["parts"][ref]
    t = board1_template if which == "board1" else T.build(part, snap["technology"], "qfn16_test", "Default")
    schemas.validate("fanout", t)
    sp = T.Spacing.of(resolve(snap["technology"]), "Default")
    cores = library_cores(part)
    for s in t["sites"]:     # every site clears every pad of the package
        assert min(core_distance("point", tuple(s["at"]), k, c) - r for k, c, r in cores) >= sp.via_copper - GEOM_EPS
    listed = {frozenset(c) for c in t["conflicts"]}
    for i, a in enumerate(t["sites"]):      # every pair of sites closer than the via-to-via spacing is a conflict
        for b in t["sites"][i + 1:]:
            if math.dist(a["at"], b["at"]) < sp.via_via - GEOM_EPS:
                assert frozenset((a["id"], b["id"])) in listed
    pins = T.package_pins(part)
    assert set(t["pins"]) == set(pins)
    for number, opts in t["pins"].items():
        lanes = [o for o in opts if o["site"] is None and "joins" not in o]
        assert len(lanes) == 1, number                                  # one own-layer lane
        assert any(o["site"] for o in opts), number                     # and some via
        for o in opts:
            assert o["stub"][0] == part["pads"][pins[number][0]]["at"]
            if o["site"]:
                assert o["stub"][-1] == next(s["at"] for s in t["sites"] if s["id"] == o["site"])
        lane = lanes[0]                 # it may end past each ring by the via-to-track spacing, the last its whole stub
        assert len(lane["stops"]) == T.RINGS and lane["stops"] == sorted(lane["stops"])
        assert lane["stops"][-1] == pytest.approx(math.dist(*lane["stub"]), abs=SAME_TOL)
        u = [(b - a) / lane["stops"][-1] for a, b in zip(*lane["stub"])]
        rings = sorted({s["ring"] for s in t["sites"]})
        for k, stop in zip(rings, lane["stops"]):
            outer = max(abs(x * u[0] + y * u[1]) for x, y in (s["at"] for s in t["sites"] if s["ring"] == k
                                                               and abs((s["at"][0] - lane["stub"][0][0]) * u[1]
                                                                       - (s["at"][1] - lane["stub"][0][1]) * u[0])
                                                               <= GEOM_EPS))
            start = lane["stub"][0][0] * u[0] + lane["stub"][0][1] * u[1]
            assert start + stop == pytest.approx(outer + sp.via_track, abs=SAME_TOL), (number, k)


@pytest.mark.parametrize("which", ["board1", "qfn16"])
def test_ground_pins_may_join_the_exposed_pad(which, board1_placed, qfn16, board1_template):
    """A pin facing the exposed pad gets a join: a straight stub in, ending one half width inside it, clear of every
    other pad by the track-to-copper spacing. A corner pin, whose stub would pass too near the next side's first pin,
    gets none (on board1's QFN-48, the first and last pin of every side; the QFN-16's corners have room)."""
    snap, ref = (board1_placed, BOARD1_MCU) if which == "board1" else (qfn16, QFN16)
    part = snap["parts"][ref]
    t = board1_template if which == "board1" else T.build(part, snap["technology"], "qfn16_test", "Default")
    sp = T.Spacing.of(resolve(snap["technology"]), "Default")
    lib = dict(part, face="F", x=0.0, y=0.0, rotation=0.0)
    pins = T.package_pins(part)
    inner = [p for i, p in enumerate(part["pads"]) if p["layers"] and i not in {k for k, _ in pins.values()}]
    alone = set()
    for number, opts in t["pins"].items():
        joins = [o for o in opts if "joins" in o]
        assert len(joins) <= 1
        if not joins:
            alone.add(number)
            continue
        o = joins[0]
        assert o["site"] is None and o["joins"] in {p["number"] for p in inner}
        ep = next(p for p in inner if p["number"] == o["joins"])
        end = tuple(o["stub"][-1])
        outline = [tuple(q) for q in S.pad_outline(lib, dict(ep, x=ep["at"][0], y=ep["at"][1]))]
        assert point_in_polygon(end[0], end[1], outline)
        assert point_polygon_edges(end[0], end[1], outline) == pytest.approx(sp.width / 2.0, abs=SAME_TOL)
        for i, p in enumerate(part["pads"]):
            if not p["layers"] or i == pins[number][0] or p["number"] == o["joins"]:
                continue
            k, c, r = pad_core(lib, dict(p, x=p["at"][0], y=p["at"][1]))
            assert core_distance("segment", tuple(map(tuple, o["stub"])), k, c) - r >= sp.track_copper - GEOM_EPS
    corners = {"1", "12", "13", "24", "25", "36", "37", "48"} if which == "board1" else set()
    assert alone == corners


def test_staggered_rings(board1_placed):
    """At 0.5 mm pitch two 0.5 mm vias cannot stand one pitch apart in one ring; neighbouring rings are spaced so
    that they can, one pitch apart along the side."""
    sp = T.Spacing.of(resolve(board1_placed["technology"]), "Default")
    pitch = 0.5
    assert sp.via_via > pitch
    t = T.build(board1_placed["parts"][BOARD1_MCU], board1_placed["technology"], "x", "Default")
    assert {s["ring"] for s in t["sites"]} == set(range(T.RINGS))
    ring_step = math.sqrt(sp.via_via ** 2 - pitch ** 2)
    staggered = 0
    for a in t["sites"]:
        for b in t["sites"]:
            d = (abs(b["at"][0] - a["at"][0]), abs(b["at"][1] - a["at"][1]))
            radial = [k for k in (0, 1) if abs(d[k] - ring_step) <= SAME_TOL]
            if b["ring"] != a["ring"] + 1 or not radial:     # neighbouring rings of one side
                continue
            along = d[1 - radial[0]]                 # sides are axis-aligned in the library frame
            if abs(along - pitch) <= GEOM_EPS:
                assert math.dist(a["at"], b["at"]) >= sp.via_via - GEOM_EPS
                staggered += 1
            elif along <= GEOM_EPS:                  # straight behind: too close, a listed conflict
                assert frozenset((a["id"], b["id"])) in {frozenset(c) for c in t["conflicts"]}
    assert staggered > 0


def _inner_pad(part, number, size, at):
    """A small square pad like the exposed pad (number 17), in the library frame."""
    ep = next(p for p in part["pads"] if p["number"] == "17")
    h = size / 2.0
    return dict(copy.deepcopy(ep), number=number, size=[size, size], at=list(at),
                outline=[[at[0] - h, at[1] - h], [at[0] + h, at[1] - h], [at[0] + h, at[1] + h], [at[0] - h, at[1] + h]])


def test_a_pad_inside_the_exposed_pad_is_not_a_pin(qfn16):
    """A thermal pad of its own number, off the centre, inside the exposed pad: not a pin, and the lattice is
    unchanged."""
    part = copy.deepcopy(qfn16["parts"][QFN16])
    before = T.build(part, qfn16["technology"], "qfn16_plain", "Default")
    part["pads"].append(_inner_pad(part, "18", 0.3, (0.5, 0.5)))
    assert sorted(T.package_pins(part), key=int) == [str(n) for n in range(1, 17)]
    after = T.build(part, qfn16["technology"], "qfn16_thermal", "Default")
    assert len(after["sites"]) == len(before["sites"])


def test_a_pad_reaching_in_among_the_pins_is_an_error(qfn16):
    """A pad short of the edge but reaching in among the pin rows (as a shortened pin would): refused, not dropped."""
    part = copy.deepcopy(qfn16["parts"][QFN16])
    pin1 = next(p for p in part["pads"] if p["number"] == "1")
    part["pads"].append(_inner_pad(part, "18", 0.2, (pin1["at"][0] * 0.9, 0.0)))
    with pytest.raises(ValueError, match="neither a pin"):
        T.package_pins(part)

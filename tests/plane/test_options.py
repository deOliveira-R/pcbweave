"""Via types come from the technology file; reserved sites and priced cells are avoided."""
import copy

from pcbweave.geometry import Kernel
from pcbweave.plane import candidates as C, coverage, plan
from pcbweave.schemas import technology as T


def with_tech(s, *options):
    s = copy.deepcopy(s)
    s["technology"] = {"base": s["technology"]["base"], "options": list(options)}
    return s


def best_site(s, pad):
    return next(x for x in plan(s).sites if [pad[0], pad[1]] in x["serves"])


def test_via_in_pad_option_puts_vias_in_pads(plane_pads):
    s = with_tech(plane_pads, "via_in_pad")
    r = plan(s)
    assert r.uncovered == [] and r.illegal == []
    inside = [x for x in r.sites if x["stub"] is None]
    assert inside and all(x["via_type"] == "through_060_in_pad" for x in inside)


def test_blind_option_only_for_the_face_it_reaches(plane_pads):
    s = with_tech(plane_pads, "blind_f_in1")
    tech = T.resolve(s["technology"])
    planes = coverage.plane_layers(s)["GND"]
    rules = Kernel(s, tech, rule_set="plan").rules
    for ref, i in coverage.surface_pads(s, "GND"):
        pad = s["parts"][ref]["pads"][i]
        types = C.via_types_for(tech, s, pad, planes, rules)
        assert ("blind_f_in1" in types) == (pad["layers"] == ["F.Cu"])
    r = plan(s)
    assert r.uncovered == [] and r.illegal == []


def test_class_via_type_not_other_sizes(plane_pads):
    """small_via_050 adds a smaller plain through via for the Default class; the ground (Power class) keeps its own
    type, while via_in_pad's type is offered too (it adds the in-pad choice)."""
    s = with_tech(plane_pads, "small_via_050", "via_in_pad")
    tech = T.resolve(s["technology"])
    rules = Kernel(s, tech, rule_set="plan").rules
    pad = s["parts"]["C1"]["pads"][1]
    assert C.via_types_for(tech, s, pad, ["In1.Cu"], rules) == ["through_060", "through_060_in_pad"]


def test_reserved_site_is_avoided(plane_pads):
    s = plane_pads
    free = best_site(s, ("C1", 1))
    held = {"id": "esc.1", "owner": "escape", "status": "reserved", "frame": "board", "at": free["at"],
            "via_type": "through_060", "net": None, "serves": [], "stub": None}
    r = plan(s, access={"schema": "pcbweave-access/1", "sites": [held]})
    assert r.uncovered == [] and r.illegal == []
    moved = next(x for x in r.sites if x["serves"] == [["C1", 1]])
    assert moved["at"] != free["at"]
    assert held in r.access["sites"]           # another owner's site is kept unchanged


def test_priced_cell_is_avoided(plane_pads):
    s = plane_pads
    free = best_site(s, ("C1", 1))
    cell, n = 0.5, 40
    price = [[0.0] * n for _ in range(n)]
    i, j = int(free["at"][1] / cell), int(free["at"][0] / cell)
    price[i][j] = 100.0
    prices = {"schema": "pcbweave-prices/1", "source": "test", "iteration": 0, "origin": [0.0, 0.0], "cell": cell,
              "shape": [n, n], "layers": {l: {"price": price} for l in ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")}}
    r = plan(s, prices=prices)
    moved = next(x for x in r.sites if x["serves"] == [["C1", 1]])
    assert (int(moved["at"][1] / cell), int(moved["at"][0] / cell)) != (i, j)


def test_rerun_replaces_its_own_sites(plane_pads):
    first = plan(plane_pads)
    again = plan(plane_pads, access=first.access)
    assert again.access["sites"] == first.access["sites"]


def test_reserved_lane_is_avoided(plane_pads):
    """A lane another step holds (a reserved site with no via, its stub alone) across the best site: plane access
    pays for blocking it and goes elsewhere."""
    s = plane_pads
    free = best_site(s, ("C1", 1))
    x, y = free["at"]
    half = 0.2           # mm: a short lane, so that the pad's other sites and stubs stay clear of it
    lane = {"id": "esc.lane", "owner": "escape", "status": "reserved", "frame": "board", "at": [x + half, y],
            "via_type": None, "net": None, "serves": [],
            "stub": {"layer": "F.Cu", "width": 0.2, "points": [[x - half, y], [x + half, y]]}}
    r = plan(s, access={"schema": "pcbweave-access/1", "sites": [lane]})
    assert r.uncovered == [] and r.illegal == []
    moved = next(x for x in r.sites if x["serves"] == [["C1", 1]])
    assert moved["at"] != free["at"]
    assert lane in r.access["sites"]

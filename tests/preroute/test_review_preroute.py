"""Review of the pre-route step (pcbweave.preroute): inputs on which the step or its checks give a wrong answer. Each
test states the right behaviour, so it fails until the step is fixed."""
import copy
import json
import pathlib

from pcbweave import checks, snapshot as S
from pcbweave.checks import cut
from pcbweave.preroute.__main__ import main as preroute_cli
from pcbweave.preroute.derive import derive, verify

ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures"
BOARD1_INTENT = ROOT / "fixtures/board1/board.toml"
ALL_LAYERS = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]


def read(name):
    return json.loads((FIXTURES / name).read_text())


def edge_to_edge(y):
    """A locked VCC track across the whole 20 mm synthetic board on B.Cu: closer to each edge than any track may
    pass."""
    return {"net": "VCC", "layer": "B.Cu", "width": 0.2, "start": [0.45, y], "end": [19.55, y], "locked": True}


def test_cut_sees_an_enclosure_larger_than_its_window():
    """R1's SIG pad sits in a band between two edge-to-edge locked VCC tracks, with no via allowed in the band; SIG's
    other pad (R2) is outside. SIG has no path on B.Cu and no via: the pad is walled in. The check looks only 2 mm
    around the pad, sees the band run on past that, and passes (a case seen on board1, at its status LEDs)."""
    s = read("synthetic/locked_wall.json")
    S.place_part(s, "R2", 14.0, 16.0, 0.0)
    S.place_part(s, "R3", 14.0, 4.0, 0.0)
    s["tracks"] = [edge_to_edge(8.6), edge_to_edge(11.4)]
    s["keepouts"].append({"name": "no vias in the band", "layers": ALL_LAYERS,
                          "polygon": [[0, 8.6], [20, 8.6], [20, 11.4], [0, 11.4]], "forbids": ["vias"],
                          "part": None, "local": None})
    e = cut.run(s, {})
    assert e["status"] == "fail", e["summary"]


def test_cut_does_not_take_a_second_enclosed_pad_as_a_way_out():
    """The fixture's ring, stretched to enclose R1's SIG pad and a second SIG pad (R4), while SIG's third pad (R2)
    stays outside, and no via allowed inside: SIG is cut in two. The check accepts 'another pad of the net inside' as
    an exit and passes. (With R4's pad on VCC instead, the same board fails: the pad is the only exit taken.)"""
    s = read("synthetic/locked_wall.json")
    s["parts"]["R4"] = copy.deepcopy(s["parts"]["R1"])
    S.place_part(s, "R4", 6.0, 11.6, 0.0)
    s["parts"]["R4"]["pads"][1]["net"] = "SIG"
    s["nets"]["SIG"]["pads"].append(["R4", 1])
    s["nets"]["VCC"]["pads"].append(["R4", 0])
    x0, y0, x1, y1 = 6.075, 9.175, 7.575, 12.425
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    s["tracks"] = [{"net": "VCC", "layer": "B.Cu", "width": 0.2, "start": list(pts[k]), "end": list(pts[(k + 1) % 4]),
                    "locked": True} for k in range(4)]
    s["keepouts"].append({"name": "no vias in the ring", "layers": ALL_LAYERS,
                          "polygon": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], "forbids": ["vias"],
                          "part": None, "local": None})
    e = cut.run(s, {})
    assert e["status"] == "fail", e["summary"]


def test_a_path_through_a_pad_reached_by_its_site_continues_from_that_pads_layer():
    """A path U1 (B) -> R1.1 (F) -> R2.1 (F) where an assigned escape site serves R1.1. The first leg ends at the
    site's via on B.Cu; the second leg then starts at R1.1's centre on B.Cu, under an F.Cu pad, touching nothing.
    derive() says ok and verify() finds nothing illegal, but the copper is not connected."""
    s = read("synthetic/qfn16_lower_face.json")
    s["parts"]["R2"]["pads"][0]["net"] = "A1"
    s["nets"]["A1"]["pads"].append(["R2", 0])
    s["nets"]["A2"]["pads"].remove(["R2", 0])
    u = next(q for q in s["parts"]["U1"]["pads"] if q["net"] == "A1")
    r1 = s["parts"]["R1"]["pads"][0]
    at = [r1["x"] + 1.2, r1["y"]]
    site = {"id": "e1", "owner": "escape", "status": "assigned", "frame": "board", "at": at,
            "via_type": "through_060", "net": "A1", "serves": [["R1", 0]],
            "stub": {"layer": "F.Cu", "width": 0.2, "points": [[r1["x"], r1["y"]], at]}, "intent": None}
    access = {"schema": "pcbweave-access/1", "technology": s["technology"], "sites": [site]}
    board = {"routes": [{"id": "a1_3", "kind": "path", "net": "A1", "through": ["U1.%s" % u["number"], "R1.1", "R2.1"],
                         "layers": ["B.Cu", "F.Cu"], "why": "three pads, the middle one served by a site"}]}
    pre, acc, log = derive(s, board, access)
    assert log[0]["status"] == "ok" and verify(s, pre, acc, board) == []
    [e] = checks.run_all(s, {"preroutes": pre, "access": acc, "board": board}, only=["locked_ends"])
    assert e["status"] == "pass", e["findings"]


def test_the_cli_does_not_drop_the_sites_it_derived(tmp_path):
    """Without --access the command derives via_in_pad and vias_beside sites, writes only preroutes.json (the
    joining tracks without their vias) and exits 0."""
    out = tmp_path / "pre.json"
    code = preroute_cli([str(FIXTURES / "board1_placed/snapshot.json"), str(BOARD1_INTENT), "-o", str(out),
                         "--only", "q101_drain_vias", "d201_ground"])
    written = list(tmp_path.iterdir())
    assert code != 0 or len(written) == 2, (code, written)


def test_a_stub_on_a_through_hole_pad_is_reported_not_raised():
    """A stub intent naming a through-hole pad (several layers): derive_stub unpacks one layer and raises ValueError,
    which derive() does not catch, so one bad intent aborts every other intent instead of being logged as failed."""
    s = read("board2_placed/snapshot.json")
    board = {"routes": [{"id": "st", "kind": "stub", "pad": "J201.2", "length": 1.0, "width": 0.2, "why": "pth"}]}
    _, _, log = derive(s, board)
    assert log[0]["status"] == "failed"

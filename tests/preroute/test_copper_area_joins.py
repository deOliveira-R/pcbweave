"""A copper area on two layers is one conductor only if the vias that join its layers stand in it (seen on board1: the
V_149 area was the covered pads' box, the vias beside Q101's drain stood 0.3 mm outside it, and every routed board
had the two faces of the area unconnected)."""
from pcbweave.preroute.derive import derive

from .conftest import FIXTURES, board1_board, read


def test_the_area_holds_the_vias_of_its_parts():
    snap = read(FIXTURES / "board1_placed/snapshot.json")
    access = {"schema": "pcbweave-access/1", "technology": snap["technology"], "sites": []}
    pre, access, log = derive(snap, board1_board(), access, only=["q101_drain_vias", "vin_copper"])
    assert [e["status"] for e in log] == ["ok", "ok"]
    sites = [s for s in access["sites"] if s["intent"] == "q101_drain_vias"]
    assert sites
    for zone in pre["zones"]:
        xs, ys = [p[0] for p in zone["polygon"]], [p[1] for p in zone["polygon"]]
        for s in sites:
            assert min(xs) < s["at"][0] < max(xs) and min(ys) < s["at"][1] < max(ys)

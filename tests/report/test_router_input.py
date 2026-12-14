"""router_input: on the recorded router input, and on small DSNs where the right answer is known by hand."""
import collections

import pytest

from pcbweave.campaign import routerlog
from pcbweave.checks import router_input

from .conftest import FIXTURES, ROUTER, read, tiny_dsn, tiny_snapshot


@pytest.fixture(scope="module")
def recorded(router_snapshot):
    return router_input.run(router_snapshot, {"dsn": str(ROUTER / "board1_unrouted.dsn")})


def by_code(result):
    out = collections.defaultdict(list)
    for f in result["findings"]:
        out[f["code"]].append(f)
    return out


# ------------------------------------------------------------------------------------ the recorded router input

def test_the_router_log_and_our_count_side_by_side(recorded):
    """The router said 124. We count 57 pairs of fixed vias and wires against keep-out areas, and 6 pairs of locked
    copper: not 124. The gap is not explained (the router's log names only five), so the test pins what we know:
    the count is ours, and it is below the router's."""
    said = routerlog.parse((ROUTER / "freerouting.log").read_text())["violations"]
    assert said == 124
    m = recorded["metrics"]
    assert m["router_keepout_pairs"] == 57 and m["router_copper_pairs"] == 6
    assert 0 < m["router_violation_pairs"] < said


def test_the_vias_the_log_names_are_found_with_four_areas_each(recorded):
    """The log's first lines: one via of a net against four areas, another via of another net against four more. A via
    passes through all four layers, and each layer has its own copy of the area, so each is four pairs."""
    f = by_code(recorded)["router_input.keepout_violation"]
    vias = {(x["where"]["net"], tuple(x["where"]["at"])): x for x in f if "via" in x["where"]}
    assert len(vias) == recorded["metrics"]["router_violating_vias"] == 9
    for net in ("N_107", "T_142"):
        (hit,) = [x for (n, _), x in vias.items() if n == net]
        assert hit["where"]["part"] == "J202" and "on every layer" in hit["message"]


def test_every_violation_is_legal_for_us_but_two_tracks(recorded):
    """With a clearance of zero (our own rule: stay outside the area) only copper inside an area breaks it."""
    assert recorded["metrics"]["router_pairs_inside_keepout"] == 2


def test_cause_is_named_the_edge_strip_and_the_holes_of_the_probe_footprint(recorded):
    texts = [f["message"] for f in by_code(recorded)["router_input.keepout_violation"]]
    assert sum("strip along the board edge" in t for t in texts) >= 5
    assert sum("KiCad already grows its keep-out" in t for t in texts) >= 8
    assert not [t for t in texts if "a keep-out the board does not have" in t]


def test_areas_that_allow_tracks_are_closed_to_them_for_the_router(recorded):
    stricter = by_code(recorded)["router_input.keepout_stricter"]
    assert len(stricter) == 5 and all("tracks and vias" in f["message"] for f in stricter)


def test_rules_that_differ_from_the_technology(recorded):
    codes = by_code(recorded)
    assert [f["message"] for f in codes["router_input.default_clearance"]] == \
        ["the router's default clearance is 0.2 mm, the technology's smallest is 0.15 mm"]
    widths = {f["message"].split(":")[0]: f["severity"] for f in codes["router_input.class_width"]}
    assert widths == {"8 nets of class Power": "error", "2 nets of class Fine": "warning"}
    assert {f["message"].split(":")[0] for f in codes["router_input.via_type"]} == {"80 nets of class Default",
                                                                                     "2 nets of class Fine"}


def test_all_locked_copper_is_in_the_file_and_fixed(recorded):
    assert not [c for c in by_code(recorded) if c.startswith("router_input.locked")]


def test_runs_in_seconds(router_snapshot):
    import time
    t = time.perf_counter()
    router_input.run(router_snapshot, {"dsn": str(ROUTER / "board1_unrouted.dsn")})
    assert time.perf_counter() - t < 10


# ------------------------------------------------------------------------------------------ small boards by hand

BASE = read(FIXTURES / "synthetic/locked_wall.json")
AREA = (5.0, 5.0, 8.0, 8.0)          # a keep-out area, mm
ALL = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]


def tiny(tmp_path, via_x, clearance=200, dsn_kind="keepout", forbids=("tracks", "vias")):
    snap = tiny_snapshot(BASE, [("SIG", via_x, 6.0)], [(list(forbids), ALL, AREA)])
    dsn = tiny_dsn(tmp_path, [(dsn_kind, l, AREA) for l in ALL], [("SIG", via_x, 6.0)], clearance=clearance)
    return router_input.run(snap, {"dsn": dsn})


def test_a_via_inside_the_router_clearance_of_an_area_is_a_violation(tmp_path):
    # the via (0.6 mm) at x = 8.4 has its edge 0.1 mm from the area at x = 8; the router wants 0.2: four layers, four pairs
    r = tiny(tmp_path, 8.4)
    assert r["status"] == "fail" and r["metrics"]["router_keepout_pairs"] == 4
    assert r["metrics"]["router_pairs_inside_keepout"] == 0
    (f,) = by_code(r)["router_input.keepout_violation"]
    assert f["where"]["via"] == 0 and f["where"]["net"] == "SIG" and "0.1 mm" in f["message"]


def test_a_via_outside_the_clearance_is_clean(tmp_path):
    r = tiny(tmp_path, 8.6)         # edge 0.3 mm from the area
    assert r["metrics"]["router_keepout_pairs"] == 0 and "router_input.keepout_violation" not in by_code(r)


def test_the_same_via_passes_when_the_router_clearance_is_ours(tmp_path):
    assert tiny(tmp_path, 8.4, clearance=100)["metrics"]["router_keepout_pairs"] == 0


def test_a_via_inside_an_area_is_counted_as_ours_too(tmp_path):
    r = tiny(tmp_path, 7.0)
    assert r["metrics"]["router_pairs_inside_keepout"] == 4


def test_an_area_that_only_forbids_vias_is_a_via_keepout_for_the_router(tmp_path):
    """The router forbids nothing more than the board: no finding."""
    r = tiny(tmp_path, 9.5, dsn_kind="via_keepout", forbids=("vias",))
    assert "router_input.keepout_stricter" not in by_code(r) and "router_input.keepout_missing" not in by_code(r)


def test_a_keepout_the_router_does_not_know_is_an_error(tmp_path):
    snap = tiny_snapshot(BASE, [], [(["tracks", "vias"], ALL, AREA)])
    r = router_input.run(snap, {"dsn": tiny_dsn(tmp_path, [])})
    assert {f["where"]["layer"] for f in by_code(r)["router_input.keepout_missing"]} == set(ALL)


def test_a_keepout_that_is_stricter_is_a_warning(tmp_path):
    r = tiny(tmp_path, 9.5, forbids=("pads", "footprints"))
    (f,) = by_code(r)["router_input.keepout_stricter"]
    assert f["severity"] == "warning" and "tracks and vias" in f["message"]


def test_a_locked_via_the_file_lacks_is_an_error(tmp_path):
    snap = tiny_snapshot(BASE, [("SIG", 12.0, 12.0)], [])
    r = router_input.run(snap, {"dsn": tiny_dsn(tmp_path, [], [])})
    assert [f["code"] for f in r["findings"] if f["code"].startswith("router_input.locked")] == \
        ["router_input.locked_via_missing"]


def test_a_via_the_file_does_not_fix_is_an_error(tmp_path):
    snap = tiny_snapshot(BASE, [("SIG", 12.0, 12.0)], [])
    path = tiny_dsn(tmp_path, [], [("SIG", 12.0, 12.0)])
    text = open(path).read().replace("(type fix)", "(type route)")
    open(path, "w").write(text)
    r = router_input.run(snap, {"dsn": path})
    assert "router_input.locked_not_fixed" in by_code(r)


def test_a_clearance_below_ours_is_an_error(tmp_path):
    r = tiny(tmp_path, 12.0, clearance=100)
    clear = [f for f in r["findings"] if f["code"] == "router_input.class_clearance"]
    assert clear and all(f["severity"] == "error" for f in clear)

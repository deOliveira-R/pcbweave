"""Part-owned keep-outs, paste, the unrouted count, pad and layer consistency, areas in preroutes.json, route ids on
migrated copper, target fill, the campaign, targets and oracle formats, and the fixtures' baselines."""
import copy
import math
import re

import pytest

from pcbweave import schemas, snapshot as S

from .conftest import FIXTURES, INTENT, read

SYN = read(FIXTURES / "synthetic/qfn16_lower_face.json")
PLANE = read(FIXTURES / "synthetic/plane_pads.json")


def rejects(kind, doc, words):
    with pytest.raises(schemas.SchemaError) as e:
        schemas.validate(kind, doc)
    assert words in str(e.value), str(e.value)


def mutate(doc, fn):
    d = copy.deepcopy(doc)
    fn(d)
    return d


def b_pad(d):
    return d["parts"]["U1"]["pads"][0]           # U1 is on face B


@pytest.mark.parametrize("fn,words", [
    (lambda d: d["vias"].append({"net": "A1", "at": [5.0, 5.0], "diameter": 0.6, "drill": 0.3, "layers": ["B.Cu", "F.Cu"],
                                 "via_type": None, "locked": True}), "is not [top, bottom]"),
    (lambda d: d["vias"].append({"net": "A1", "at": [5.0, 5.0], "diameter": 0.6, "drill": 0.3, "layers": ["F.Cu", "In2.Cu"],
                                 "via_type": "through_060", "locked": True}), "does not match its size"),
    (lambda d: b_pad(d).update(layers=["F.Cu"]), "other_face False has copper on B.Cu only"),
    (lambda d: b_pad(d).update(layers=["F.Cu", "B.Cu"]), "has copper on B.Cu only"),
    (lambda d: b_pad(d).update(other_face=True), "has copper on F.Cu only"),
    (lambda d: b_pad(d).update(drill={"shape": "circle", "size": [0.3, 0.3]}), "pad has no drill"),
    (lambda d: b_pad(d).update(kind="pth"), "a pth pad has a drill"),
    (lambda d: d["parts"]["U1"].update(through_hole=True), "through_hole"),
    (lambda d: d["parts"]["U1"].update(fixed=True), "fixed is True but fixed_reason is None"),
    (lambda d: d["layers"][1].update(plane_net=None), "plane_net"),
    (lambda d: d["layers"][0].update(face=None), "face None"),
    (lambda d: b_pad(d).update(net=""), "net"),
    (lambda d: d["unrouted"].update(NOPE=1), "unrouted: NOPE is not a net"),
    (lambda d: d["parts"]["U1"]["paste"][0].reverse(), "paste opening is not in canonical form"),
])
def test_snapshot_rejects(fn, words):
    rejects("snapshot", mutate(SYN, fn), words)


def test_a_plane_layer_may_wait_for_its_plane():
    """A plane layer whose zone is not on the board yet has plane_net null, or the net its intent gives it
    (snapshot.annotate), and plane_nets says the same; once a zone is on it, its net."""
    bare = mutate(SYN, lambda d: (d.update(copper_zones=[], plane_nets=[]), d["layers"][1].update(plane_net=None)))
    schemas.validate("snapshot", bare)
    known = mutate(bare, lambda d: (d["layers"][1].update(plane_net="GND"), d.update(plane_nets=["GND"])))
    schemas.validate("snapshot", known)
    rejects("snapshot", mutate(bare, lambda d: d["layers"][1].update(plane_net="GND")), "differ from the plane layers")
    rejects("snapshot", mutate(SYN, lambda d: d["layers"][1].update(plane_net="VCC")), "the net of its copper zones")


def test_a_cutout_fixture_exists():
    assert PLANE["cutouts"] and all(S.inside(p, PLANE["outline"]) for p in PLANE["cutouts"][0])


def test_unrouted_is_kicads_count(board1):
    assert board1["unrouted"] == {"A_005": 2, "A_006": 1, "S_113": 2}      # rev_c: "routed with 5 left"
    assert sum(read(FIXTURES / "board1_rev_b/snapshot.json")["unrouted"].values()) == 8     # rev_b: "8 connections left"


def test_part_keepout_follows_its_part(board1):
    [k] = [k for k in board1["keepouts"] if k["part"] == "J202"]
    assert k["layers"] == ["B.Cu"] and set(k["forbids"]) == {"vias", "footprints", "zone_fills"}
    j = board1["parts"]["J202"]
    moved = S.apply_placement(board1, {"J202": [j["x"] + 2.0, j["y"], 45.0]}, {"J202": "F"})
    [m] = [k for k in moved["keepouts"] if k["part"] == "J202"]
    assert m["layers"] == ["F.Cu"] and m["local"] == k["local"]
    assert m["polygon"] == [list(S.to_board(moved["parts"]["J202"], p)) for p in k["local"]]
    schemas.validate("snapshot", moved)
    stale = copy.deepcopy(board1)
    S.move_part(stale["parts"]["J202"], j["x"] + 2.0, j["y"], 45.0)       # the part alone: its keep-out stays behind
    rejects("snapshot", stale, "moved without place_part()")


def test_apply_placement_names_only_parts():
    with pytest.raises(KeyError):
        S.apply_placement(SYN, {"NOPE": [0.0, 0.0, 0.0]})


def test_paste_includes_openings_drawn_as_pads(board1):
    q101 = board1["parts"]["Q101"]
    assert len(q101["paste"]) > len([q for q in q101["pads"] if q["kind"] == "smd"])   # the drain land's paste windows


def test_pads_on_the_far_face_are_marked(board1):
    far = sorted({ref for ref, p in board1["parts"].items() for q in p["pads"] if q["other_face"]})
    assert far == ["J205"]                       # the solenoid connector's solder tabs on the lower face
    assert all(q["layers"] == ["B.Cu"] for q in board1["parts"]["J205"]["pads"] if q["kind"] == "smd")


def test_blind_via_serves_only_pads_on_its_layers():
    d = mutate(SYN, lambda d: d.update(technology={"base": "baseline_4layer", "options": ["blind_f_in1"]}))
    part = d["parts"]["R1"]                      # R1 is on F: a blind F.Cu-In1.Cu via in its pad does serve it
    q = part["pads"][0]
    d["vias"].append({"net": q["net"], "at": [q["x"], q["y"]], "diameter": 0.3, "drill": 0.1, "layers": ["F.Cu", "In1.Cu"],
                      "via_type": "blind_f_in1", "locked": True})
    access, _ = S.locked_copper(d)
    assert [s["serves"] for s in access["sites"]] == [[["R1", 0]]]


def test_canonical_start_ignores_rounding_noise():
    square = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
    noisy = [[1.0, 1.0], [-0.000001, 1.0], [0.0, 0.000001], [1.000001, 0.0]]
    assert S.same_polygon(S.canonical(square), S.canonical(noisy))
    assert not S.same_polygon(S.canonical(square), S.canonical([[0.0, 0.0], [2.0, 0.0], [2.0, 1.0], [0.0, 1.0]]))


def test_preroutes_carry_areas():
    box = [[1.0, 1.0], [2.0, 1.0], [2.0, 2.0], [1.0, 2.0]]
    doc = {"schema": "pcbweave-preroutes/1", "tracks": [], "vias": [],
           "keepouts": [{"intent": "quiet", "name": "quiet", "layers": ["In2.Cu"], "polygon": box, "forbids": ["tracks"]}],
           "zones": [{"intent": "area", "name": "area", "net": "V_149", "layers": ["F.Cu", "B.Cu"], "polygon": box,
                      "priority": 1, "pad_connection": "solid", "stage": "finish"}]}
    schemas.validate("preroutes", doc)
    rejects("preroutes", mutate(doc, lambda d: d["zones"][0].update(stage="later")), "stage")
    rejects("preroutes", mutate(doc, lambda d: d["keepouts"][0].update(forbids=[])), "forbids")


REMOVED_ROUTES = {"uart_tx", "u301_vin_stub", "u301_coil_p_stub"}     # routes of the hand layout board.toml no longer has (the migrated fixture keeps them)


def test_migrated_copper_names_its_route():
    """Every route of board1's board.toml has reference copper or areas in the migrated decision files; what stays
    unnamed is GND plane access (pcbweave.plane's, which no route describes). Two routes have no reference copper:
    they are intents the hand layout did not have, the via in the MCU's ground pad and the CAN-low termination tap,
    which the hand layout left to the router. The migrated copper of route uart_tx names a route board.toml no longer
    has: a hand fix for an old placement, not needed once the Tag-Connect's pads got their escapes from a template.
    u301_vin_stub and u301_coil_p_stub left board.toml when V_149 and C_017 left the Power class; vin_feed and
    coil_p_source took their place, copper the hand layout left to the router."""
    pre = read(FIXTURES / "board1_rev_c/preroutes.json")
    access = read(FIXTURES / "board1_rev_c/access.json")
    routes = {r["id"]: r for r in schemas.load_board(INTENT)["routes"]}
    copper = pre["tracks"] + pre["vias"] + access["sites"]
    named = {x["intent"] for x in copper + pre["keepouts"] + pre["zones"]} - {None} - REMOVED_ROUTES
    copper = [x for x in copper if x["intent"] not in REMOVED_ROUTES]
    after_routing = {rid for rid, r in routes.items() if r["kind"] == "stitching"}     # pcbweave.finish lays them
    assert set(routes) - named - after_routing == {"mcu_pad_ground", "can_termination_low", "vin_feed", "coil_p_source"} and named <= set(routes)
    assert {x["net"] for x in copper if x["intent"] is None} == {"GND"}
    areas = {"keepout_under", "copper_area", "pour"}
    assert all(routes[x["intent"]]["kind"] not in areas for x in copper if x["intent"])
    assert all(routes[x["intent"]]["kind"] in areas for x in pre["keepouts"] + pre["zones"])
    by = lambda rid: [x for x in copper if x["intent"] == rid]
    assert by("can_termination") and by("sense_filter_link") and by("q101_drain_vias") and by("coil_n_clamp")
    assert {z["stage"] for z in pre["zones"] if z["intent"] == "gnd_pours"} == {"finish"}


def test_zones_fixture_has_measured_fill():
    z = read(FIXTURES / "board1_rev_c/zones.json")
    intent = schemas.load_board(INTENT)
    # the target in force when the hand plan was measured (board.toml's default then; the default has moved since,
    # with the measure of a zone's area, docs/CONTRACTS.md zones.json): one value for every island and zone
    (given,) = set(z["island_target_fill"].values())
    assert set(z["island_target_fill"]) == set(intent["islands"])
    for x in z["zones"]:
        assert 0 < x["fill"] < 1 and x["area"] > 0 and x["target_fill"] == given
    rejects("zones", mutate(z, lambda d: d["zones"][0].update(fill=0.99)), "is not (parts + reservations) / area")
    rejects("zones", mutate(z, lambda d: d["zones"][0].update(target_fill=0.9)), "is not the lowest of its islands'")


def test_board_checks():
    intent = schemas.load_board(INTENT)
    rejects("board", mutate(intent, lambda d: d["placement"]["origins"].pop("target_fill")), "no origin for target_fill")
    rejects("board", mutate(intent, lambda d: d["placement"].pop("target_fill")), "target_fill")
    rejects("board", mutate(intent, lambda d: d["rules"].update(class_layers={"Wide": ["In2.Cu"]})), "Wide is not a class")
    rejects("board", mutate(intent, lambda d: d["placement"]["external_parts"].append("X9")), "X9 is in no island")
    schemas.validate("board", mutate(intent, lambda d: d["rules"].update(class_layers={"Fine": ["B.Cu", "In2.Cu"]})))


def test_fanout_conflicts_may_name_options():
    t = read(FIXTURES / "synthetic/qfn16.fanout.json")
    schemas.validate("fanout", mutate(t, lambda d: d["conflicts"].append(["own1", "s2"])))
    rejects("fanout", mutate(t, lambda d: d["conflicts"].append(["own99", "s2"])), "unknown site or option")
    rejects("fanout", mutate(t, lambda d: d["pins"]["2"][1].update(id="own1")), "id repeats")


def test_new_kinds_validate_their_fixtures():
    schemas.load("targets", FIXTURES / "targets.toml")
    schemas.load("campaign", FIXTURES / "synthetic/campaign.json")
    schemas.load("oracle", FIXTURES / "synthetic/oracle.json")


def test_campaign_stats_are_recomputed():
    c = read(FIXTURES / "synthetic/campaign.json")
    assert c["stats"]["net_failure_share"]["SIG"] == 1.0 and c["stats"]["median_unrouted"] == 1
    rejects("campaign", mutate(c, lambda d: d["stats"].update(min_unrouted=0)), "stats are not those of the runs")
    rejects("campaign", mutate(c, lambda d: d["runs"][0].update(unrouted=0)), "its result is not its completion's")
    rejects("campaign", mutate(c, lambda d: d["runs"][0]["rounds"][0].update(unrouted=7)), "not the sum over its nets")


def test_targets_and_oracle_rules():
    t = schemas.load("targets", FIXTURES / "targets.toml")
    rejects("targets", mutate(t, lambda d: d["targets"][0].update(baseline="first")), "names a baseline")
    rejects("targets", mutate(t, lambda d: d["targets"][0].update(metric="looks_nice")), "metric")
    o = read(FIXTURES / "synthetic/oracle.json")
    rejects("oracle", mutate(o, lambda d: d["unfittable"].append("NOPE")), "unfittable nets not in nets")


def test_router_fixture_is_the_recorded_input():
    log = (FIXTURES / "router/freerouting.log").read_text()
    assert "Board has 124 pre-existing clearance violation(s)" in log
    dsn = (FIXTURES / "router/board1_unrouted.dsn").read_text()
    assert dsn.startswith("(pcb board1_unrouted.dsn\n")
    snap = read(FIXTURES / "router/snapshot.json")
    assert sum(t["locked"] for t in snap["tracks"]) == len(snap["tracks"]) == 183 and len(snap["vias"]) == 99
    assert S.placement_of(snap) == S.placement_of(read(FIXTURES / "board1_rev_c/snapshot.json"))


# ---------------------------------------------------------------- the plane-access baseline (CONTRACTS section 11)

def _segment_distance(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = 0.0 if n == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n))
    return math.hypot(a[0] + t * dx - p[0], a[1] + t * dy - p[1])


JOIN_TOL = 1e-3      # mm: a track end on another track's centreline joins it


def plane_pads_uncovered(s, net):
    """The reference count for 'plane pads without access' (CONTRACTS.md section 11): SMD pads of a plane net whose
    locked copper (pads of one part that overlap, locked tracks and vias joined end to end or ending in a pad) holds
    no via and no plated hole, so nothing but the router can take them to the plane."""
    pads = [("pad", (ref, p, q, S.pad_outline(p, q))) for ref, p in s["parts"].items() for q in p["pads"] if q["net"] == net]
    items = pads + [("track", t) for t in s["tracks"] if t["locked"] and t["net"] == net]
    items += [("via", v) for v in s["vias"] if v["locked"] and v["net"] == net]
    group = list(range(len(items)))

    def root(i):
        while group[i] != i:
            i = group[i]
        return i

    def ends(kind, x):
        return [x["start"], x["end"]] if kind == "track" else [x["at"]]

    def layers(kind, x):
        return set(x[2]["layers"]) if kind == "pad" else {x["layer"]} if kind == "track" else set(S.via_span(s, x))

    def joined(a, b):
        (ka, xa), (kb, xb) = a, b
        if not layers(ka, xa) & layers(kb, xb):
            return False
        if ka == kb == "pad":
            return xa[0] == xb[0] and (S.inside([xb[2]["x"], xb[2]["y"]], xa[3]) or S.inside([xa[2]["x"], xa[2]["y"]], xb[3]))
        if ka == "pad":
            return joined(b, a)
        if kb == "pad":
            return any(S.inside(e, xb[3]) for e in ends(ka, xa))
        if kb == "track":
            return any(_segment_distance(e, xb["start"], xb["end"]) < JOIN_TOL for e in ends(ka, xa)) or \
                (ka == "track" and any(_segment_distance(e, xa["start"], xa["end"]) < JOIN_TOL for e in ends(kb, xb)))
        return any(math.hypot(e[0] - xb["at"][0], e[1] - xb["at"][1]) < xb["diameter"] / 2 for e in ends(ka, xa))

    for i in range(len(items)):
        for j in range(i):
            if joined(items[i], items[j]):
                group[root(i)] = root(j)
    reach = {root(i) for i, (k, x) in enumerate(items) if k == "via" or (k == "pad" and x[2]["kind"] == "pth")}
    return sorted("%s.%s" % (x[0], x[2]["number"]) for i, (k, x) in enumerate(items)
                  if k == "pad" and x[2]["kind"] == "smd" and root(i) not in reach)


def test_plane_access_baseline():
    """The commit messages say 27 GND pads were left to the router at rev_b and 5 at rev_c. This count, on the
    locked copper of the routed rev_b board and on the recorded router input of rev_c, gives 26 and 6."""
    before = plane_pads_uncovered(read(FIXTURES / "board1_rev_b/snapshot.json"), "GND")
    now = plane_pads_uncovered(read(FIXTURES / "router/snapshot.json"), "GND")
    assert len(before) == 26
    assert now == ["C105.2", "C214.2", "C231.2", "D103.1", "Q303.1", "R315.2"]
    assert all(re.match(r"^[A-Z]+\d+\.\d+$", n) for n in now)

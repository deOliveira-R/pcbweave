"""The mapping from a snapshot to a placer problem (CONTRACTS section 10)."""
import pytest

from pcbweave import schemas, snapshot as S
from pcbweave.placement import problem as P
from pcbweave.placer.board import Board

from .conftest import intent, read, reserved_access


def test_geometry_matches_the_snapshot(qfn16):
    """Every pad of every part, put where the placer puts it, is where the snapshot has it; the box holds the
    courtyard."""
    prob = P.build(qfn16, intent())["problem"]
    for ref, part in qfn16["parts"].items():
        q = prob["parts"][ref]
        g = q["geom"][str(q["rot"])]
        for (dx, dy), pad in zip(g["pads"], part["pads"]):
            assert (q["x"] + dx, q["y"] + dy) == pytest.approx((pad["x"], pad["y"]), abs=1e-6)
        x0, y0, x1, y1 = g["box"]
        for cx, cy in S.courtyard(part):
            assert q["x"] + x0 - 1e-6 <= cx <= q["x"] + x1 + 1e-6
            assert q["y"] + y0 - 1e-6 <= cy <= q["y"] + y1 + 1e-6
    assert prob["plane_nets"] == ["GND"]
    assert prob["parts"]["U1"]["groups"] == {"island": "core"} and prob["parts"]["R1"]["groups"] == {}


def test_cutouts_and_keepouts():
    snap = read("plane_pads.json")
    obs = P.build(snap, intent())["problem"]["obstacles"]
    assert [14.0, 9.25, 16.0, 10.75] in obs["F"]["rects"] and [14.0, 9.25, 16.0, 10.75] in obs["B"]["rects"]
    # the keep-out forbids vias only: parts may stand on it
    assert len(obs["F"]["rects"]) == 1
    part_box = intent(keepouts=[{"part": "C1", "box": [-1, -1, 1, 1], "faces": ["B"], "forbids": ["footprints"],
                                 "kind": "mechanical", "why": "test"}])
    # C1 is free: it carries its keep-out (on its other face), turned with it, and leaves no obstacle behind
    prob = P.build(snap, part_box)["problem"]
    assert prob["obstacles"]["B"]["rects"] == [[14.0, 9.25, 16.0, 10.75]]
    assert prob["parts"]["C1"]["geom"]["0"]["reserved_boxes"] == {"F": [], "B": [[-1.0, -1.0, 1.0, 1.0]]}
    # C1 fixed: the keep-out is an obstacle where C1 stands
    snap["parts"]["C1"]["fixed"] = True
    obs = P.build(snap, part_box)["problem"]["obstacles"]
    assert [4.0, 4.0, 6.0, 6.0] in obs["B"]["rects"] and len(obs["F"]["rects"]) == 1


def test_locked_copper_is_an_obstacle_unless_it_joins_a_moving_part():
    """locked_wall: a VCC ring round R1's SIG pad (joined to nothing), plus a two-piece run out of R1's VCC pad."""
    snap = read("locked_wall.json")
    access, preroutes = S.locked_copper(snap)
    vcc = snap["parts"]["R1"]["pads"][0]
    start = [vcc["x"], vcc["y"]]
    run = [{"intent": None, "net": "VCC", "layer": "B.Cu", "width": 0.2, "points": [start, [start[0], 13.0]]},
           {"intent": None, "net": "VCC", "layer": "B.Cu", "width": 0.2, "points": [[start[0], 13.0], [3.0, 13.0]]}]
    preroutes["tracks"] += run
    ring = len(preroutes["tracks"]) - len(run)
    zones = {"schema": "pcbweave-zones/1", "source": "test", "zones": [
        {"name": "z", "face": "B", "polygon": [[0, 0], [20, 0], [20, 20], [0, 20]], "islands": ["moving"]}]}
    # R2 moves: all locked copper stands, as capsules on B grown by half the width and the clearance
    snap["parts"]["R2"]["island"] = "moving"
    built = P.build(snap, intent(), zones, access, preroutes, zone="z")
    assert built["free"] == ["R2"] and built["stale_copper"] == 0
    caps = built["problem"]["obstacles"]["B"]["capsules"]
    assert len(caps) == ring + len(run) and caps[0][4] == pytest.approx(0.1 + 0.2)
    assert built["problem"]["obstacles"]["F"]["capsules"] == []
    # R1 moves: the run out of its pad was laid for where R1 stood and is left out, all of it; the ring stays
    snap["parts"]["R1"]["island"] = "moving"
    built = P.build(snap, intent(), zones, access, preroutes, zone="z")
    assert built["stale_copper"] == len(run)
    assert len(built["problem"]["obstacles"]["B"]["capsules"]) == ring


def test_zone_problem_moves_only_its_islands_on_its_face(qfn16):
    zones = {"schema": "pcbweave-zones/1", "source": "test", "zones": [
        {"name": "core", "face": "F", "polygon": [[6, 6], [14, 6], [14, 14], [6, 14]], "islands": ["core"]}]}
    built = P.build(qfn16, intent(), zones, zone="core")
    prob = built["problem"]
    assert built["free"] == ["U1"] and built["faces"] == {"U1": "F"}
    assert prob["parts"]["U1"]["side"] == "F" and not prob["parts"]["U1"]["fixed"]
    assert all(prob["parts"][r]["fixed"] for r in qfn16["parts"] if r != "U1")
    assert prob["outline"] == [[6, 6], [14, 6], [14, 14], [6, 14]]
    assert prob["parts"]["U1"]["edge_margin"] == intent()["placement"]["zone_margin"]
    # on F the pads are mirrored back: pad 1 of the library at (-1.475, -0.75), turned 90
    g = prob["parts"]["U1"]["geom"]["90"]
    assert tuple(g["pads"][0]) == pytest.approx(S.local_to_board(qfn16["parts"]["U1"]["pads"][0]["at"], 0, 0, 90, "F"))


def test_reserved_sites(qfn16, template):
    access = reserved_access(qfn16, template)
    tech_r = 0.6 / 2  # through_060's diameter / 2
    # U1 fixed: its sites are discs on the board, on both faces (through vias), served by U1
    qfn16["parts"]["U1"]["fixed"] = True
    prob = P.build(qfn16, intent(), access=access)["problem"]
    assert len(prob["reserved"]["F"]) == len(prob["reserved"]["B"]) == len(template["sites"])
    x, y, r, owner = prob["reserved"]["F"][0]
    assert owner == "U1" and r > tech_r
    assert (x, y) == pytest.approx(tuple(S.to_board(qfn16["parts"]["U1"], template["sites"][0]["at"])))
    # U1 free: it carries them, turned with it
    qfn16["parts"]["U1"]["fixed"] = False
    prob = P.build(qfn16, intent(), access=access)["problem"]
    assert "reserved" not in prob
    g = prob["parts"]["U1"]["geom"]
    assert len(g["0"]["reserved"]["F"]) == len(template["sites"])
    dx, dy, _ = g["90"]["reserved"]["B"][0]
    assert (dx, dy) == pytest.approx(S.local_to_board(template["sites"][0]["at"], 0, 0, 90, "B"))


def test_prices_reach_the_problem(qfn16):
    prices = read("prices.json")
    prob = P.build(qfn16, intent(), prices=prices)["problem"]
    assert prob["prices"]["F"] == prices["layers"]["F.Cu"]["price"]
    assert prob["prices"]["shape"] == prices["shape"] and prob["rules"]["price_weight"] == P.PRICE_WEIGHT


def test_rules_from_the_intent(qfn16):
    b = intent(serves=[{"part": "C1", "pin": "U1.16", "why": "test"}],
               separation=[{"dirty": ["core"], "fragile": ["other"], "range": 5.0, "why": "test"}])
    b["placement"]["external_parts"] = ["R1"]
    prob = P.build(qfn16, b)["problem"]
    pin = S.pads_numbered(qfn16["parts"]["U1"], "16")[0]
    net = qfn16["parts"]["U1"]["pads"][pin]["net"]
    held = [k for k, q in enumerate(qfn16["parts"]["C1"]["pads"]) if q["net"] == net]
    assert prob["springs"] == [["C1", held[0] if held else 0, "U1", pin]]
    assert prob["rules"]["separation"] == [{"level": "island", "dirty": "core", "fragile": ["other"], "range": 5.0}]
    assert prob["rules"]["net_weights"] == [{"touching": ["R1"], "factor": 4.0}]


def test_board_intent_of_board1_builds():
    """The real board's intent and decisions build a valid problem for every zone (structure only, no placing)."""
    snap = S.load(P.S.PACKAGE_ROOT / "fixtures/board1_rev_c/snapshot.json")
    board = schemas.load_board(P.S.PACKAGE_ROOT / "fixtures/board1/board.toml")
    dec = {k: schemas.load(k, P.S.PACKAGE_ROOT / ("fixtures/board1_rev_c/%s.json" % k))
           for k in ("zones", "access", "preroutes")}
    for z in dec["zones"]["zones"]:
        built = P.build(snap, board, dec["zones"], dec["access"], dec["preroutes"], zone=z["name"])
        assert built["free"] and all(snap["parts"][r]["island"] in z["islands"] for r in built["free"])


def test_a_carried_keepout_follows_its_part():
    """A free part's keep-out moves and turns with it: another part may not stand on it at the part's new place, and
    may stand where it was."""
    from pcbweave.placer.board import Board
    snap = read("plane_pads.json")
    keep = intent(keepouts=[{"part": "C1", "box": [1, -1, 3, 1], "faces": ["F"], "forbids": ["footprints"],
                             "kind": "mechanical", "why": "test"}])
    b = Board(P.build(snap, keep)["problem"])
    c1, c5 = b.idx["C1"], b.idx["C5"]
    b.set(c1, 10.0, 15.0, 90)        # turned a quarter: the box [1, 3] x [-1, 1] lies at x -1..1, y -3..-1 of C1
    b.set(c5, 10.0, 13.0, 0)
    assert b.violation(c5) > 0 and b.violation(c1) > 0
    b.set(c5, 7.0, 5.0, 0)           # where the keep-out stood before C1 moved
    assert b.violation(c5) == 0 and b.violation(c1) == 0


def test_a_part_is_placed_with_the_room_of_its_stubs(qfn16):
    """A stub intent out of a pad makes the part's box hold the stub and its clearance, on the pad's side only, at
    every turn: the placer then keeps that room on the ground and clear of other parts."""
    plain = P.build(qfn16, intent())["problem"]["parts"]["U1"]["geom"]
    stub = {"id": "s", "kind": "stub", "pad": "U1.1", "length": 1.0, "width": 0.2, "why": "a stub"}
    with_stub = P.build(qfn16, intent(routes=[stub]))["problem"]["parts"]["U1"]["geom"]
    for rot in plain:
        a, b = plain[rot]["box"], with_stub[rot]["box"]
        grown = [abs(q - p) for p, q in zip(a, b)]
        assert sum(g > 0 for g in grown) == 1 and max(grown) > 0.5, (rot, a, b)
        assert b[0] <= a[0] and b[1] <= a[1] and b[2] >= a[2] and b[3] >= a[3]
    others = P.build(qfn16, intent(routes=[stub]))["problem"]["parts"]
    assert all(others[r]["geom"] == P.build(qfn16, intent())["problem"]["parts"][r]["geom"] for r in others if r != "U1")


def test_a_footprint_with_no_courtyard_takes_the_room_of_its_copper(qfn16):
    """A fixed part whose footprint draws no courtyard is no box on either face: each of its pads is an obstacle on
    the pad's own faces, and nothing else of it is. Free, it cannot be placed."""
    snap = S.annotate(qfn16, intent())
    ref = next(r for r, p in snap["parts"].items() if r != "U1" and not p["through_hole"])
    part = snap["parts"][ref]
    part["fixed"], part["fixed_reason"], part["courtyard_source"] = True, "mechanical", S.COURTYARD_BODY
    with_box = dict(part, courtyard_source=S.COURTYARD_DRAWN)
    plain = P.build(dict(snap, parts=dict(snap["parts"], **{ref: with_box})), intent())["problem"]
    prob = P.build(snap, intent())["problem"]
    q = prob["parts"][ref]
    x0, y0, x1, y1 = q["geom"][str(q["rot"])]["box"]
    assert (x0, y0) == (x1, y1) and not q["both_faces"] and q["side"] == part["face"]
    pads = [[round(v, 6) for v in P._box(S.pad_outline(part, pad))] for pad in part["pads"]]
    new = [r for r in prob["obstacles"][part["face"]]["rects"] if r not in plain["obstacles"][part["face"]]["rects"]]
    assert sorted(new) == sorted(pads)
    assert prob["obstacles"][S.other_face(part["face"])] == plain["obstacles"][S.other_face(part["face"])]
    part["fixed"], part["fixed_reason"] = False, None
    with pytest.raises(ValueError, match="no courtyard"):
        P.build(snap, intent())


def test_a_fixed_part_closes_the_other_face_by_its_pads_only(qfn16):
    """A fixed part with plated holes: its courtyard box on its own face (the placer's own), and on the other face
    one obstacle per pad with a hole, not its courtyard."""
    snap = S.annotate(qfn16, intent())
    ref, part = next((r, p) for r, p in sorted(snap["parts"].items()) if r != "U1")
    part["through_hole"] = True
    part["pads"][0].update(kind="pth", drill={"shape": "circle", "size": [0.3, 0.3]},
                           layers=[layer["name"] for layer in snap["layers"]])
    free = P.build(snap, intent())["problem"]
    part["fixed"], part["fixed_reason"] = True, "hand"
    prob = P.build(snap, intent())["problem"]
    q, other = prob["parts"][ref], S.other_face(part["face"])
    assert q["fixed"] and not q["both_faces"] and free["parts"][ref]["both_faces"]
    holes = [[round(v, 6) for v in P._box(S.pad_outline(part, pad))] for pad in part["pads"] if pad["drill"]]
    new = [r for r in prob["obstacles"][other]["rects"] if r not in free["obstacles"][other]["rects"]]
    assert holes and sorted(new) == sorted(holes)
    assert prob["obstacles"][part["face"]] == free["obstacles"][part["face"]]

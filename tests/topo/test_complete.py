"""Completing a routed board: what the router left open is closed, and its own copper stays where it can."""
from pcbweave.geometry import Kernel
from pcbweave.topo.complete import complete, lay
from pcbweave.topo.replay import split, unjoined
from pcbweave.topo.via import plan
from pcbweave.topo.sketch import Sketch, route_all
from pcbweave.topo.layer import Layer, Obstacle
from tests.geometry.conftest import TECH, make_board, make_pad, make_part, track

PAD = (0.6, 0.6)             # mm: the test pads (chosen: a small passive's pad)
FRONT = "F.Cu"


def part(x, y, net):
    return make_part("F", x, y, 0.0, [make_pad("1", net, "rect", PAD)])


def board(tracks, unrouted, **parts):
    b = make_board({ref: part(*at) for ref, at in parts.items()}, tracks=tracks, size=(20.0, 20.0))
    b["unrouted"] = unrouted
    return b


def fine_pitch(net, spare=0.0):
    """Three pads in a row, the middle one of `net`, so close together that a wire of the least width that leaves it has the
    clearance on both sides and `spare` mm more."""
    least = TECH["rules"]["min_track_width"]
    pitch = least + TECH["classes"]["Default"]["clearance"] + spare
    return [make_pad(str(k), n, "rect", (least, 1.0), at=(pitch * (k - 1), 0.0)) for k, n in enumerate((net + "left", net, net + "right"))]


def legal(done, snapshot):
    k = Kernel(dict(snapshot, tracks=done["tracks"]), copper="all")
    return all(k.existing_track(j).legal for j in range(len(done["tracks"])))


def test_an_open_connection_is_closed_and_the_routers_track_stays():
    theirs = track("A", FRONT, (4, 4), (16, 4), locked=False)
    b = board([theirs], {"B": 1}, A1=(4, 4, "A"), A2=(16, 4, "A"), B1=(4, 10, "B"), B2=(16, 10, "B"))
    done = complete(b)
    assert done["closed"] == {"B": 1}
    assert theirs in done["tracks"]
    assert done["layers"][FRONT]["redrawn"] == 0
    assert done["notes"]["B"][0] == "F.Cu: a way at 0.20 mm"        # its cheapest way moved no wire: no negotiation
    assert any(t["net"] == "B" for t in done["tracks"]) and legal(done, b)


def test_a_track_in_the_way_is_redrawn_round_the_new_wire():
    # the router's A track runs straight across the line between B's pads, with room to pass round one of them
    theirs = track("A", FRONT, (10, 4), (10, 16), locked=False)
    b = board([theirs], {"B": 1}, A1=(10, 4, "A"), A2=(10, 16, "A"), B1=(8, 10, "B"), B2=(12, 10, "B"))
    done = complete(b)
    assert done["closed"] == {"B": 1}
    assert theirs not in done["tracks"] and done["layers"][FRONT]["redrawn"] == 1
    assert done["notes"]["B"][0] == "F.Cu: a way at 0.20 mm, other wires moved"
    assert {t["net"] for t in done["tracks"]} == {"A", "B"} and legal(done, b)


def walled(half):
    """B's second pad inside a locked square ring of A's copper, `half` mm from the pad's middle to the ring's."""
    lo, hi = 10 - half, 10 + half
    ring = [track("A", FRONT, p, q) for p, q in zip([(lo, lo), (hi, lo), (hi, hi), (lo, hi)], [(hi, lo), (hi, hi), (lo, hi), (lo, lo)])]
    theirs = track("A", FRONT, (4, 4), (lo, lo), locked=False)
    return board(ring + [theirs], {"B": 1}, A1=(4, 4, "A"), B1=(4, 16, "B"), B2=(10, 10, "B"))


def test_a_walled_in_pad_is_reached_through_new_vias():
    b = walled(2.0)                 # (chosen: room for a via between the pad and the ring)
    done = complete(b)
    assert done["closed"] == {"B": 1} and len(done["added_vias"]) == 2
    assert {t["layer"] for t in done["added"]} == {FRONT, "In2.Cu"}
    after = dict(b, tracks=done["tracks"], vias=done["vias"])
    k = Kernel(after, copper="all")
    assert legal(done, after) and all(k.existing_via(j).legal for j in range(len(after["vias"])))
    assert unjoined(after) == {}
    assert all(t in done["tracks"] for t in b["tracks"])


def test_a_connection_with_no_way_leaves_the_board_as_it_was():
    b = walled(0.8)                 # (chosen: the pad fits inside the ring, a via beside it does not)
    done = complete(b)
    assert done["closed"] == {} and done["tracks"] == b["tracks"] and done["vias"] == b["vias"]
    assert any("no way found" in n for n in done["notes"]["B"])
    assert "no way through a new via" in done["notes"]["B"]


def test_a_trial_taken_back_leaves_no_trace_in_the_prices():
    half = PAD[0] / 2
    sq = lambda x, y, net: Obstacle([(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half)], net, 0.2)
    sk = Sketch(Layer([sq(2, 5, "A"), sq(8, 5, "A")], [(0, 0), (10, 0), (10, 10), (0, 10)], edge_clearance=0.2))
    kept = sk.keep()
    state = (dict(sk.history), dict(sk.rip_history), dict(sk.blocked), sk.present, len(sk.wires))
    route_all(sk, {"A": ("A", 0.2, 0.2, [0], [1])})
    sk.history[("x", "y")] = 1.0
    sk.blocked[("A", ("x", "y"))] = 1.0
    sk.rip_history["A"] = 3
    sk.restore(kept)
    assert (dict(sk.history), dict(sk.rip_history), dict(sk.blocked), sk.present, len(sk.wires)) == state


def test_a_redrawn_cluster_gets_its_class_width_where_it_fits():
    narrow = 0.15            # mm: below the Default class's 0.2 (the router narrows a track now and then)
    theirs = track("A", FRONT, (10, 4), (10, 16), width=narrow, locked=False)
    b = board([theirs], {"B": 1}, A1=(10, 4, "A"), A2=(10, 16, "A"), B1=(8, 10, "B"), B2=(12, 10, "B"))
    done = complete(b)
    assert done["closed"] == {"B": 1} and done["layers"][FRONT]["narrow"] == []
    assert {t["width"] for t in done["tracks"] if t["net"] == "A"} == {0.2} and legal(done, b)


def test_a_way_through_a_via_leaves_it_on_another_layer():
    # B's pads have a free way on the front; a way that must change layer goes down, across and up again: it
    # does not come back out of its first via on the layer it came in by
    b = board([], {"B": 1}, B1=(4, 10, "B"), B2=(16, 10, "B"))
    fixed, problems, ways, _ = split(b)
    kernel = Kernel(fixed, copper="all")
    layers = [(name,) + lay(kernel, name, problems[name], ways[name])[0:3:2] for name in problems]
    vias, stands, legs, at = plan(b, "B", layers)
    assert len(vias) == 2 and [name for name, _, _ in legs] == [FRONT, "In2.Cu", FRONT]
    assert [(src, dst) for _, src, dst in legs][1] == (0, 1)        # the middle leg: from the first via to the second
    assert all(set(s) == set(problems) for s in stands)             # each via has its place on every layer


def test_a_via_stands_where_a_track_has_to_move():
    # B's second pad is in a box of locked A copper with one gap, one track wide, and the router's C track comes
    # in by it to C's pad in the box. B cannot leave on the front, and every place a via fits inside the box is
    # within a clearance of C's track: the via goes in, and the track is redrawn round it.
    x0, x1, y0, y1 = 7.8, 11.0, 9.0, 11.0
    gap = (9.0, 9.8)                # (chosen: one 0.2 mm track and its clearances between the wall's round ends)
    wall = [track("A", FRONT, p, q) for p, q in [((x0, y0), (x0, y1)), ((x1, y0), (x1, y1)), ((x0, y0), (x1, y0)),
                                                 ((x0, y1), (gap[0], y1)), ((gap[1], y1), (x1, y1))]]
    theirs = [track("C", FRONT, (9.4, 13.0), (9.4, 10.0), locked=False), track("C", FRONT, (9.4, 10.0), (10.3, 10.0), locked=False)]
    b = board(wall + theirs, {"B": 1}, B1=(4, 16, "B"), B2=(8.6, 10, "B"), C1=(9.4, 13, "C"), C2=(10.3, 10, "C"))
    done = complete(b)
    after = dict(b, tracks=done["tracks"], vias=done["vias"])
    k = Kernel(after, copper="all")
    assert done["closed"] == {"B": 1} and unjoined(after) == {}
    assert legal(done, after) and all(k.existing_via(j).legal for j in range(len(after["vias"])))
    assert any(x0 < v["at"][0] < x1 and y0 < v["at"][1] < y1 for v in done["added_vias"])
    assert not any(t in done["tracks"] for t in theirs) and done["layers"][FRONT]["redrawn"] == 1

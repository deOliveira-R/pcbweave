"""A board's open connections routed with the router's wires, through all the layers (`topo.route`)."""
import math

import pytest

from pcbweave.geometry import Kernel
from pcbweave.geometry.items import Rules
from pcbweave.schemas.technology import TREE_CHAIN, TREE_FREE, TREE_STAR
from pcbweave.topo import core, weave
from pcbweave.topo import route as topo_route
from pcbweave.topo.replay import unjoined
from pcbweave.topo.route import _shape, route
from tests.geometry.conftest import make_board, track
from tests.topo.test_complete import FRONT, board, part, walled


@pytest.fixture(params=["python", "core"], autouse=True)
def weaving(request, monkeypatch):
    """Every test here with the Python router and with the compiled core: the class whose steps `route` takes."""
    if request.param == "python":
        monkeypatch.setenv(core.SWITCH, core.OFF)
        return weave.Weave
    if not core.there():
        pytest.skip("the compiled core is not built (cargo build --release in core/)")
    return core.Weave


def after(done, b):
    return dict(b, tracks=done["tracks"], vias=done["vias"])


def legal(done, b):
    k = Kernel(after(done, b), copper="all")
    return all(k.existing_track(j).legal for j in range(len(done["tracks"]))) \
        and all(k.existing_via(j).legal for j in range(len(done["vias"])))


def test_an_open_connection_with_room_is_closed_on_its_layer():
    theirs = track("A", FRONT, (4, 4), (16, 4), locked=False)
    b = board([theirs], {"B": 1}, A1=(4, 4, "A"), A2=(16, 4, "A"), B1=(4, 10, "B"), B2=(16, 10, "B"))
    done = route(b)
    assert done["closed"] == {"B": 1} and not done["added_vias"]
    assert {t["layer"] for t in done["tracks"]} == {FRONT}
    assert legal(done, b) and unjoined(after(done, b)) == {}


def test_the_routers_track_across_the_way_moves_and_no_via_is_drilled():
    theirs = track("A", FRONT, (10, 4), (10, 16), locked=False)
    b = board([theirs], {"B": 1}, A1=(10, 4, "A"), A2=(10, 16, "A"), B1=(8, 10, "B"), B2=(12, 10, "B"))
    done = route(b)
    assert done["closed"] == {"B": 1} and not done["added_vias"]
    assert theirs in done["removed"] and theirs not in done["tracks"]
    assert legal(done, b) and unjoined(after(done, b)) == {}


def test_a_walled_in_pad_is_reached_through_new_vias():
    b = walled(2.0)
    done = route(b)
    assert done["closed"] == {"B": 1} and len(done["added_vias"]) == 2
    assert all(t in done["tracks"] for t in b["tracks"] if t["locked"])
    assert legal(done, b) and unjoined(after(done, b)) == {}


def test_a_connection_with_no_way_is_left_open_and_the_rest_is_legal():
    b = walled(0.7)                 # (as test_complete: no room for a via inside the ring)
    done = route(b)
    assert done["closed"] == {} and not done["added_vias"]
    assert [len(v) for v in done["open"].values()] == [1] and any("no way found" in n for n in done["notes"]["B"])
    assert legal(done, b) and unjoined(after(done, b)) == {"B": 1}


def test_a_connection_too_wide_for_a_gap_goes_in_at_the_widest_step_that_passes():
    # B (Power, 0.5 mm) has a pad inside a ring of A's locked copper with no room for a via; the ring has one gap
    # 0.68 mm wide: with 0.15 mm clearance each side, room for 0.35 mm and not for 0.4 mm
    half, gap, a_width = 0.7, 0.68, 0.2
    lo, hi, h = 10 - half, 10 + half, (gap + a_width) / 2
    ring = [track("A", FRONT, p, q) for p, q in [((lo, lo), (hi, lo)), ((hi, lo), (hi, hi)), ((hi, hi), (lo, hi)),
                                                 ((lo, hi), (lo, 10 + h)), ((lo, 10 - h), (lo, lo))]]
    b = make_board({ref: part(*at) for ref, at in dict(B1=(4, 10, "B"), B2=(10, 10, "B")).items()},
                   tracks=ring, size=(20.0, 20.0), classes={"B": "Power"})
    b["unrouted"] = {"B": 1}
    done = route(b)
    assert done["closed"] == {"B": 1} and not done["added_vias"]
    assert {t["width"] for t in done["tracks"] if t["net"] == "B"} == {0.35}
    assert done["thin"] == pytest.approx(sum(math.dist(t["start"], t["end"]) for t in done["tracks"] if t["net"] == "B"))
    assert legal(done, b) and unjoined(after(done, b)) == {}


@pytest.mark.parametrize("out, kept, runs", [((0, 0), 0, 1), ((2, 1), 1, 2), ((2, 0), 1, 2), ((1, 1), 0, 2), ((1, 2), 0, 2)])
def test_a_board_that_is_not_whole_is_routed_again_from_the_least_width_and_the_one_with_fewer_out_kept(out, kept, runs, monkeypatch):
    asked = []

    def once(*a, narrow=False):
        asked.append(narrow)
        return {"run": len(asked) - 1}, out[len(asked) - 1], True
    monkeypatch.setattr(topo_route, "_route", once)
    assert route({}) == {"run": kept} and asked == [False, True][:runs]


def test_a_board_whose_connections_all_start_at_the_least_width_is_not_routed_twice(monkeypatch):
    asked = []
    monkeypatch.setattr(topo_route, "_route", lambda *a, narrow=False: asked.append(narrow) or ({}, 1, False))
    route({})
    assert asked == [False]


def test_a_board_routed_from_the_least_width_gets_its_classes_widths_where_they_fit():
    # nothing is in the way of B (Power, 0.5 mm): sought at the least width, it ends as wide as its class
    b = make_board({ref: part(*at) for ref, at in dict(B1=(4, 10, "B"), B2=(16, 10, "B")).items()}, size=(20.0, 20.0),
                   classes={"B": "Power"})
    b["unrouted"] = {"B": 1}
    done, missing, wide = topo_route._route(b, None, None, None, None, narrow=True)
    assert not missing and wide and done["thin"] == 0.0
    assert {t["width"] for t in done["tracks"]} == {0.5} and legal(done, b)


def test_a_wire_of_the_routers_taken_out_is_sought_again(weaving, monkeypatch):
    # the first drawing is said to fall short on the router's wire (A): it comes out, and has to be back in the end
    theirs = track("A", FRONT, (4, 4), (16, 4), locked=False)
    b = board([theirs], {"B": 1}, A1=(4, 4, "A"), A2=(16, 4, "A"), B1=(4, 10, "B"), B2=(16, 10, "B"))
    real, calls = weaving.settle, []

    def settle(self, *a, **k):
        failed, over, bad = real(self, *a, **k)
        calls.append(self.out())
        if len(calls) == 1:
            li, wid = next((li, wid) for c, ws in self.wires.items() if "open" not in c for li, wid in ws)
            bad = {li: [(wid, (10.0, 4.0))]}
        return failed, over, bad
    monkeypatch.setattr(weaving, "settle", settle)
    done = route(b)
    assert len(calls) == 2 and calls[1] == []
    assert done["closed"] == {"B": 1} and unjoined(after(done, b)) == {}
    assert {t["width"] for t in done["tracks"] if t["net"] == "A"} == {theirs["width"]}
    assert any("taken out" in n for n in done["notes"]["A"]) and not any("is out" in n for n in done["notes"]["A"])


def test_a_wire_of_the_routers_that_was_narrowed_gets_its_width_back_where_it_fits(weaving, monkeypatch):
    # every drawing is said to fall short on the router's wire (A) as wide as it is: it goes in narrower, and lies free
    theirs = track("A", FRONT, (4, 4), (16, 4), locked=False)
    b = board([theirs], {"B": 1}, A1=(4, 4, "A"), A2=(16, 4, "A"), B1=(4, 10, "B"), B2=(16, 10, "B"))
    real, narrow = weaving.settle, []

    def settle(self, *a, **k):
        failed, over, bad = real(self, *a, **k)
        for li, wid in (x for c, ws in self.wires.items() if "open" not in c for x in ws):
            if self.sketches[li].wires[wid].width == theirs["width"]:
                bad.setdefault(li, []).append((wid, (10.0, 4.0)))
            else:
                narrow.append(wid)
        return failed, over, bad
    monkeypatch.setattr(weaving, "settle", settle)
    done = route(b)
    assert narrow and {t["width"] for t in done["tracks"] if t["net"] == "A"} == {theirs["width"]}
    assert legal(done, b) and unjoined(after(done, b)) == {}


def test_a_connection_taken_out_that_stays_out_is_said_open_in_the_end(weaving, monkeypatch):
    # every drawing is said to fall short on the open connection (B): it is taken out each time, and never in
    b = board([], {"B": 1}, B1=(4, 10, "B"), B2=(16, 10, "B"))
    real = weaving.settle

    def settle(self, *a, **k):
        failed, over, bad = real(self, *a, **k)
        for c, ws in self.wires.items():
            for li, wid in ws:
                bad.setdefault(li, []).append((wid, (10.0, 10.0)))
        return failed, over, bad
    monkeypatch.setattr(weaving, "settle", settle)
    monkeypatch.setattr(weaving, "close", lambda self, *a, **k: [])     # (and the last try finds nothing)
    done = route(b)
    assert done["closed"] == {} and [len(v) for v in done["open"].values()] == [1]
    assert any("taken out" in n for n in done["notes"]["B"]) and "no way found" in done["notes"]["B"][-1]


def test_a_connection_the_negotiation_left_out_goes_in_at_the_end_where_the_board_has_room_for_it(weaving, monkeypatch):
    # the negotiation's drawings are said to fall short on the open connection, so it ends out; the board as it
    # stands at the end has room for it, and the last try puts it in
    b = board([], {"B": 1}, B1=(4, 10, "B"), B2=(16, 10, "B"))
    real = weaving.settle

    def settle(self, *a, **k):
        failed, over, bad = real(self, *a, **k)
        for c, ws in self.wires.items():
            for li, wid in ws:
                bad.setdefault(li, []).append((wid, (10.0, 10.0)))
        return failed, over, bad
    monkeypatch.setattr(weaving, "settle", settle)
    done = route(b)
    assert done["closed"] == {"B": 1} and legal(done, b) and unjoined(after(done, b)) == {}


def test_a_wire_goes_round_another_nets_mask_opening():
    import copy
    plain = board([], {"B": 1}, B1=(4, 10, "B"), B2=(16, 10, "B"), C1=(10, 11.2, "C"))
    b = copy.deepcopy(plain)
    b["parts"]["C1"]["pads"][0]["mask_opening"] = {FRONT: 1.0}       # far wider than the clearance
    straight, done = route(plain), route(b)
    assert legal(straight, plain) and not legal(straight, b)         # the way it takes with no opening crosses it
    assert done["closed"] == {"B": 1} and legal(done, b) and unjoined(after(done, b)) == {}


def test_the_shape_of_a_class_says_which_parts_a_connection_may_end_on():
    # parts on a line (a part: the places of its copper), the largest in the middle
    hub, a, b, c = [0.0, 0.1], [1.0], [-1.0], [2.5]
    apart = lambda p, q: min(abs(x - y) for x in p for y in q)
    assert _shape([a, hub, b, c], TREE_FREE, apart) == [(a, [hub]), (b, [hub, a]), (c, [hub, a, b])]
    assert _shape([a, hub, b, c], TREE_STAR, apart) == [(a, [hub]), (b, [hub]), (c, [hub])]
    # a chain grows at its two ends: c joins a, the end it is nearest, and not the middle
    assert _shape([a, hub, b, c], TREE_CHAIN, apart) == [(a, [hub]), (b, [hub]), (c, [a])]


def shaped(monkeypatch, tree, tracks, **parts):
    """The board routed with its net N in a class of that shape: (the result, mm of track added)."""
    monkeypatch.setattr(Rules, "tree", lambda self, net: tree if net == "N" else TREE_FREE)
    b = board(tracks, {"N": len(parts) - 1}, **parts)
    done = route(b)
    assert done["closed"] == {"N": len(parts) - 1} and not done["added_vias"]
    assert legal(done, b) and unjoined(after(done, b)) == {}
    assert {t["net"] for t in done["added"]} == {"N"}       # (the copper is the net's, whatever the wires were called)
    return done, sum(math.dist(t["start"], t["end"]) for t in done["added"])


def test_a_star_takes_every_wire_to_the_largest_piece_of_its_net(monkeypatch):
    # H has a track on it, so it is the largest piece; A and B are 8 mm from each other and 12.6 mm from H
    stub = [track("N", FRONT, (4, 10), (5, 10))]
    parts = dict(H=(4, 10, "N"), A=(16, 6, "N"), B=(16, 14, "N"))
    _, free = shaped(monkeypatch, TREE_FREE, stub, **parts)
    _, star = shaped(monkeypatch, TREE_STAR, stub, **parts)
    # free: one wire to H and the other pad onto it, 20 mm at most; a star: both wires all the way, 22 mm and more
    assert free < 20.0 and star > 22.0


def test_a_chain_goes_from_pad_to_pad_and_no_pad_has_three_wires(monkeypatch):
    # H in the middle, three pads 6 mm from it: free, three wires meet at H (under 18 mm); as a chain two of them
    # do, and the third goes the 8.5 mm to the end of one of those
    stub = [track("N", FRONT, (10, 10), (10, 9.5))]
    parts = dict(H=(10, 10, "N"), A=(4, 10, "N"), B=(16, 10, "N"), D=(10, 16, "N"))
    _, free = shaped(monkeypatch, TREE_FREE, stub, **parts)
    done, chain = shaped(monkeypatch, TREE_CHAIN, stub, **parts)
    assert free < 18.0 and chain > 19.0
    # (a wire's end: a point only one piece of track has)
    points = [tuple(p) for t in done["added"] for p in (t["start"], t["end"])]
    ends = [p for p in points if points.count(p) == 1]
    on = lambda at: sum(max(abs(p[0] - at[0]), abs(p[1] - at[1])) < 0.31 for p in ends)
    assert sorted(on(at) for at in ((10, 10), (4, 10), (16, 10), (10, 16))) == [1, 1, 2, 2]


def test_a_shuffled_order_of_connections_routes_the_board_too():
    # three nets side by side: whatever order they are taken in, all close and the copper is legal; the order by
    # name is the default, and a seed is a fixed shuffle (the same seed, the same copper)
    from pcbweave.topo.weave import Order
    b = board([], {"B": 1, "C": 1, "D": 1}, B1=(4, 6, "B"), B2=(16, 6, "B"), C1=(4, 10, "C"), C2=(16, 10, "C"),
              D1=(4, 14, "D"), D2=(16, 14, "D"))
    names = ["B/open/1", "C/open/1", "D/open/1"]
    assert sorted(names, key=Order()) == names
    assert any(sorted(names, key=Order(seed)) != names for seed in "123")
    first = route(b, order="1")
    assert first["closed"] == {"B": 1, "C": 1, "D": 1} and legal(first, b) and unjoined(after(first, b)) == {}
    assert route(b, order="1")["tracks"] == first["tracks"]
    assert route(b)["closed"] == first["closed"]


@pytest.mark.parametrize("options, given", [
    ([], (None, None, None)), (["--order", "7"], ("7", None, None)), (["--improve", "2.5"], (None, 2.5, None)),
    (["--order", "7", "--tries", "40"], ("7", None, 40))])
def test_the_command_says_the_order_and_how_long_the_move_is_made(options, given, tmp_path, monkeypatch):
    import json

    from pcbweave.topo import __main__ as command
    (tmp_path / "s.json").write_text(json.dumps({"parts": {}}))
    asked = []
    monkeypatch.setattr(command, "route", lambda snapshot, pads, log, watch, *rest: asked.append(rest) or {
        "tracks": [], "added_vias": [], "closed": {}, "open": {"B": ["B/open/1"]}, "notes": {}, "thin": 0.0})
    assert command.main([str(tmp_path / "s.json"), "-o", str(tmp_path / "o.json"), *options]) == 1      # (one is open)
    assert asked == [given]


def test_the_command_takes_the_pad_clearances_of_the_boards_description(tmp_path, monkeypatch):
    import json
    from pathlib import Path

    from pcbweave import schemas
    from pcbweave.geometry import pad_clearances
    from pcbweave.topo import __main__ as command

    intent = Path(__file__).resolve().parents[2] / "fixtures" / "board1" / "board.toml"
    (ref, own), = pad_clearances(schemas.load_board(intent)).items()
    less, more = own / 2, own * 2
    (tmp_path / "s.json").write_text(json.dumps({"parts": {ref: {}, "other": {}}}))
    given = []
    monkeypatch.setattr(command, "route", lambda snapshot, pads, *rest: given.append(pads) or {
        "tracks": [], "added_vias": [], "closed": {}, "open": {}, "notes": {}, "thin": 0.0})

    def run(*options):
        assert command.main([str(tmp_path / "s.json"), "-o", str(tmp_path / "o.json"), *options]) == 0
        return given[-1]
    assert run() is None
    assert run("--intent", str(intent)) == {ref: own}
    assert run("--intent", str(intent), "--pad-clearance", str(less)) == {ref: own, "other": less}
    assert run("--intent", str(intent), "--pad-clearance", str(more)) == {ref: more, "other": more}

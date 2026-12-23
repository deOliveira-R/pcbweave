"""The one move (`core.Weave.improve`): laws that hold after every try, held against Python's own drawing, check and
kernel, which know nothing of the move. Counted in tries, never by a clock."""
import json
import math
import random
from itertools import pairwise

import pytest

from pcbweave.geometry import Kernel
from pcbweave.geometry.items import Rules
from pcbweave.schemas.technology import TREE_CHAIN, TREE_STAR
from pcbweave.topo import core, watch
from pcbweave.topo.board import SURPLUS
from pcbweave.topo.check import shortfalls
from pcbweave.topo.draw import draw
from pcbweave.topo.replay import unjoined
from pcbweave.topo.route import route
from pcbweave.topo.sketch import VIA_COST
from pcbweave.topo.weave import Order
from tests.geometry.conftest import TECH, make_pad, make_part, track, via
from tests.topo.test_complete import FRONT, board
from tests.topo.test_core import EASY, ENDS_NARROW, IN_THE_WAY, MANY_ROUNDS, NO_ROOM, crowded, seen

pytestmark = pytest.mark.skipif(not core.there(), reason="the compiled core is not built (cargo build --release in core/)")

TRIES = 60          # (enough for gains on every board here; a try of theirs takes some ms)
CHEAPER_NOT_WHOLE = (9, 14, 2, 1.0, 6.0, 11.0)      # a board of `crowded` on which a negotiation is kept and something stays open
ANOTHER_DUE = (37, 12, 2, 0.99, 7.0, 11.0)          # and one on which a sweep brings nothing before the next negotiation is due
OPEN_COST, THIN_COST, LEAST_OF_A_SWEEP = 1000.0, 1.0, 1e-3      # (as core/src/moves.rs)
BACK = "B.Cu"
NO_VIAS = [track("V%d" % j, BACK, (0.5, 1 + 0.8 * j), (19.5, 1 + 0.8 * j)) for j in range(23)]       # (the other layer is full)


def filled(b, order, monkeypatch):
    """The Weave of a board as the first fill leaves it, and the widths `improve` may use, by connection."""
    got, nets = [], []
    with monkeypatch.context() as m:
        m.setattr(core.Weave, "improve", lambda self, *a, **k: got.append(self))
        made = core.Weave.__init__

        def init(self, *a, **k):
            nets.extend(k["nets"])
            made(self, *a, **k)
        m.setattr(core.Weave, "__init__", init)
        route(b, order=order)
    return got[0], {c: widths for cs, _, widths in nets for c in cs}


def half_done(bare, order):
    """A routed board of whose nets one in three is locked as it is, one in three may move, and one in three is open again."""
    done = route(bare, order=order)
    nets = sorted(bare["unrouted"])
    locked, opened = set(nets[0::3]), set(nets[2::3])
    stay = lambda items: [dict(x, locked=x["net"] in locked) for x in items if x["net"] not in opened]
    return dict(bare, tracks=stay(done["tracks"]), vias=stay(done["vias"]), unrouted={n: bare["unrouted"][n] for n in opened})


def one(w, n, seed=1):
    """Try n and no other: what the core says of it. The sketches are as the board then is."""
    got = w._call("improve", slack=SURPLUS, seed=seed, first=n, most=1)
    w._take(w._call("state"))
    assert got["made"] == 1
    return got


def cost(w, widths):
    """What the board costs, from the copper as Python draws it."""
    energy, _, _ = w.energy()
    thin = 0.0
    for sk in w.sketches:
        for wid, line in draw(sk)[0].items():
            wire = sk.wires[wid]
            if wire.width < widths[wire.conn][0]:
                thin += sum(math.dist(p, q) for p, q in zip(line, line[1:]))
    return energy + OPEN_COST * len(w.missing()) + THIN_COST * thin


def after(done, b):
    return dict(b, tracks=done["tracks"], vias=done["vias"])


def right(done, b):
    """The copper is legal by the kernel's rules, and what is said to be open is what is."""
    k = Kernel(after(done, b), copper="all")
    return all(k.existing_track(j).legal for j in range(len(done["tracks"]))) and all(k.existing_via(j).legal for j in range(len(done["vias"]))) \
        and unjoined(after(done, b)) == {net: len(cs) for net, cs in done["open"].items()}


def on_anothers_via(w):
    """How many wires end on a via that another connection drilled."""
    n = 0
    for li, sk in enumerate(w.sketches):
        for k, whose in w.soft[li].items():
            n += sum(w_.conn != whose for w_ in sk.wires.values() if {w_.path[0], w_.path[-1]} & set(sk.layer.ends.get(k, ())))
    return n


@pytest.mark.parametrize("which, done", [(EASY, False), (MANY_ROUNDS, False), (NO_ROOM, False), (IN_THE_WAY, False), (ENDS_NARROW, False), (MANY_ROUNDS, True)])
def test_after_every_try_the_board_is_legal_and_costs_what_is_said_and_never_more(which, done, monkeypatch):
    b = crowded(*which)
    w, widths = filled(half_done(b, which[0]) if done else b, which[0], monkeypatch)
    w._call("improve", slack=SURPLUS, most=0)       # (the negotiation's prices are forgotten)
    w._take(w._call("state"))
    before, start, gains, shared = cost(w, widths), len(w.missing()), 0, 0
    for n in range(TRIES):
        was = seen(w)
        got = one(w, n)
        now = cost(w, widths)
        assert now == pytest.approx(got["cost"], abs=1e-6) and got["wanted"] == len(w.missing()) <= start
        for sk in w.sketches:               # (with the gaps that a try refused left known: the board that stands has room there)
            assert not sk.overfull() and not shortfalls(sk, draw(sk)[0], SURPLUS)
        if got["kept"]:
            assert now < before
            gains += 1
        else:                               # (as it was, but for the gaps now known to be full)
            is_now = seen(w)
            for layers in was["layers"], is_now["layers"]:
                for layer in layers:
                    layer.pop("cuts")
            assert is_now == was and now == before
        before, shared = now, max(shared, on_anothers_via(w))
    assert gains
    assert shared or which is not MANY_ROUNDS or done       # (the laws were tried on wires that share a via)


@pytest.mark.parametrize("which", [MANY_ROUNDS, NO_ROOM, IN_THE_WAY])
def test_the_copper_is_right_by_the_kernel_and_what_is_open_is_said(which):
    b = crowded(*which)
    done = route(b, order=which[0], tries=TRIES)
    assert right(done, b)
    assert sum(done["closed"].values()) + sum(map(len, done["open"].values())) == sum(b["unrouted"].values())


def test_a_seed_and_a_number_of_tries_fix_the_board_however_the_calls_are_cut(monkeypatch):
    b = crowded(*MANY_ROUNDS)
    first = route(b, order=5, tries=TRIES)
    monkeypatch.setattr(core, "TRIES_A_CALL", 7)
    assert route(b, order=5, tries=TRIES) == first
    assert route(b, order=5, tries=TRIES, watch=lambda w, m: None) == first
    assert route(b, order=6, tries=TRIES)["tracks"] != first["tracks"]


@pytest.mark.parametrize("spec", [EASY, MANY_ROUNDS, CHEAPER_NOT_WHOLE, ANOTHER_DUE])
def test_a_run_is_over_with_the_first_sweep_that_brings_next_to_nothing(spec, monkeypatch):
    """A sweep: as many tries as there are connections. While something is open the run is not over before a negotiation has
    been refused on the board that stands."""
    b, seed = crowded(*spec), Order(spec[0]).number()
    w, _ = filled(b, spec[0], monkeypatch)
    sweep, said, asked, over, waited, n = len(w.connections), [], False, False, 0, 0
    w.log = said.append
    began = w._call("improve", slack=SURPLUS, most=0)["cost"]
    while not over:
        said.clear()
        got = one(w, n, seed)
        n += 1
        asked = not got["kept"] and (asked or any(m.startswith("round 0") for m in said))
        if n % sweep == 0:
            quiet = began - got["cost"] < LEAST_OF_A_SWEEP * (got["cost"] - OPEN_COST * got["wanted"])
            over = quiet and (asked or not got["wanted"])
            waited += quiet and not over
            began = got["cost"]
        assert got["over"] == over
    assert n > sweep and bool(waited) == (spec is ANOTHER_DUE)
    assert filled(b, spec[0], monkeypatch)[0].improve(seed, slack=SURPLUS) == n


def test_route_ends_where_the_run_is_over_unless_it_is_told_where(monkeypatch):
    b, said = crowded(*EASY), []
    done = route(b, order=EASY[0], log=said.append)
    w, _ = filled(b, EASY[0], monkeypatch)
    seed, sweep = Order(EASY[0]).number(), len(w.connections)
    n = w.improve(seed, slack=SURPLUS)
    assert "%d tries made" % n in said and done == route(b, order=EASY[0], tries=n)
    assert filled(b, EASY[0], monkeypatch)[0].improve(seed, tries=n + sweep, slack=SURPLUS) == n + sweep


def test_the_tries_end_with_the_time_they_were_given(monkeypatch):
    w, _ = filled(crowded(*EASY), EASY[0], monkeypatch)
    now, a_look = [0.0], 1.0            # (a clock that goes on by a second at each look)
    monkeypatch.setattr(core.time, "process_time", lambda: now.__setitem__(0, now[0] + a_look) or now[0])
    monkeypatch.setattr(core, "TRIES_A_CALL", 1)
    assert w.improve(seed=1, seconds=5.0) == 4 and w.improve(seed=1, seconds=5.0, tries=2) == 2


def test_the_routers_track_across_the_way_moves_and_no_via_is_drilled():
    # (the first fill goes under it, through two vias)
    theirs = track("A", FRONT, (10, 4), (10, 16), locked=False)
    b = board([theirs], {"B": 1}, A1=(10, 4, "A"), A2=(10, 16, "A"), B1=(8, 10, "B"), B2=(12, 10, "B"))
    done = route(b)
    assert done["closed"] == {"B": 1} and not done["added_vias"] and route(b, tries=0)["added_vias"]
    assert theirs in done["removed"] and theirs not in done["tracks"] and right(done, b)


def test_a_board_with_copper_on_it_keeps_what_is_locked_and_moves_the_rest():
    b = half_done(crowded(*MANY_ROUNDS), 3)
    again = route(b, order=3, tries=TRIES)
    assert all(t in again["tracks"] for t in b["tracks"] if t["locked"]) and all(v in again["vias"] for v in b["vias"])
    assert right(again, b)


def corridor(way_out, niche, tracks, unrouted, **pads):
    """The plane's pad reaches its via by a wire of the router's, through a corridor of W's copper. That has one way out in its
    middle, `way_out` mm to each side, and opposite to it a niche, `niche` mm to each side: a pad in there gets out only across
    the plane's wire, and no via fits."""
    around = [(10 - way_out, 10.4), (6.6, 10.4), (6.6, 10.6), (5.4, 10.6), (5.4, 9.4), (6.6, 9.4), (6.6, 9.6), (10 - niche, 9.6),
              (10 - niche, 8.6), (10 + niche, 8.6), (10 + niche, 9.6), (13.4, 9.6)]
    walls = [track("W", FRONT, p, q) for p, q in [*pairwise(around), ((10 + way_out, 10.4), (13.4, 10.4))]]
    b = board([*walls, track("GND", FRONT, (6, 10), (14, 10), locked=False), *tracks], unrouted, G=(6, 10, "GND"), **pads)
    return dict(b, vias=[via("GND", (14, 10))])


def one_in_the_niche():
    """A pad of A. The way out is for one wire, so A's connection or the plane's stays open."""
    return corridor(0.4, 0.6, [track("A", FRONT, (10, 14), (16, 14), locked=False)], {"A": 1}, A1=(10, 14, "A"), A2=(10, 9.2, "A"), A3=(16, 14, "A"))


def two_in_the_niche():
    """A pad of A and one of B. The way out is for two wires: those two, or one of them and the plane's."""
    no_vias = [track("V%d" % j, BACK, (7.0 + 0.8 * j, 1), (7.0 + 0.8 * j, 19)) for j in range(8)]
    return corridor(0.5, 1.1, no_vias, {"A": 1, "B": 1}, A1=(9, 14, "A"), A2=(9.55, 9.2, "A"), B1=(11, 14, "B"), B2=(10.45, 9.2, "B"))


@pytest.mark.parametrize("order, said", [(1, "the router's wire is out, and the net open there"),
                                         (2, "the router's wire is out, and the net open there"), (5, "no way found")])
def test_a_wire_that_may_not_move_is_not_pushed_out_and_what_is_open_is_said_whoever_laid_it(order, said):
    # the move has no net to put the plane's wire back for. With it out and A in, the board costs less: the wire is long
    b = one_in_the_niche()
    done = route(b, order=order, tries=TRIES)
    assert sum(math.dist(t["start"], t["end"]) for t in done["tracks"] if t["net"] == "GND") > 7.5
    # (either of A's two connections may be the one that is in, between A1 and A3, and the net lacks the other)
    assert done["open"].keys() == {"A"} and "A" not in done["closed"] and right(done, b)
    assert any(said in n for n in done["notes"]["A"])


def test_a_wire_that_may_not_move_is_not_traded_for_two_that_are_wanted():
    b = two_in_the_niche()                      # (in this order the first fill leaves the plane's wire in, and A and B open)
    done = route(b, order=2, tries=TRIES)
    assert "GND" not in done["open"] and {"A", "B"} & done["open"].keys() and right(done, b)


def test_a_wire_of_the_routers_that_the_negotiation_leaves_out_is_said_to_be_open():
    done = route(one_in_the_niche(), order=4)
    assert done["open"].keys() == {"GND"} and done["closed"]["A"] == 1


@pytest.mark.parametrize("walled_in", [False, True])
def test_what_is_wanted_goes_in_where_everything_has_to_move_on_by_one(walled_in, monkeypatch):
    # a wall with 14 slots of one wire each, and no via anywhere. 13 wires go straight through the first 13, from edge to edge
    # of the board. One more, left of them all, can only take the first slot. (Tries in which nothing gives way do not find
    # that: 600 of them did not for a row of six.)
    # walled_in: beside them the middle pin of three, so close that a wire of the least width has the clearance on both sides
    # and nothing to spare: no way that is drawn for it is legal. It stays out, and does not cost the other its way.
    n, step, slot, half, y = 13, 1.1, 0.55, 0.1, 10.0
    at = [3.0 + step * k for k in range(n + 1)]
    ends = [0.5, *(x + side * (slot / 2 + half) for x in at for side in (-1, 1)), 19.5]
    wall = [track("W%d" % j, FRONT, (p, y), (q, y)) for j, (p, q) in enumerate(zip(ends[::2], ends[1::2]))]
    pads = {"%s%s" % (net, end): (x, y + dy, net) for net, x in [("Z", 1.5), *(("N%d_" % k, at[k]) for k in range(n))] for end, dy in (("1", 9.4), ("2", -9.4))}
    b = board(wall + NO_VIAS, {net: 1 for _, _, net in pads.values()}, **pads)
    if walled_in:
        least, clearance = TECH["rules"]["min_track_width"], TECH["classes"]["Default"]["clearance"]
        pins = [make_pad(str(k), net, "rect", (least, 1.0), at=((least + clearance) * (k - 1), 0.0)) for k, net in enumerate(("G", "H", "I"))]
        b["parts"].update(U=make_part("F", 18.8, 4.0, 0.0, pins), P=make_part("F", 18.8, 7.0, 0.0, [make_pad("1", "H", "rect", (0.5, 0.5))]))
        b["unrouted"]["H"] = 1
        b["nets"]["H"] = {"class": "Default", "pads": [["U", 1], ["P", 0]]}
    w, _ = filled(b, 1, monkeypatch)
    for c in list(w.wires):
        w.take_out(c)
    for k in range(n):
        w.place("N%d_/open/1" % k)
    assert sorted(w.missing()) == [*["H/open/1"][:walled_in], "Z/open/1"] and w.legal(SURPLUS)
    assert one(w, 0)["wanted"] == walled_in and w.legal(SURPLUS)
    assert w.missing() == ["H/open/1"][:walled_in]


def test_of_two_that_a_negotiation_takes_out_together_the_one_that_fits_alone_goes_in_again(monkeypatch):
    # two pads side by side, narrower than a wire, in a cup that is open at one end. A wire may leave either of them, but two
    # that leave come too near each other, which only the drawing finds out: both are taken out, though each has a way alone
    pitch = TECH["rules"]["min_track_width"] + TECH["classes"]["Default"]["clearance"] - 0.02
    cup = [(8.8, 8.0), (8.8, 5.5), (11.2, 5.5), (11.2, 8.0)]
    b = board([track("W", FRONT, p, q) for p, q in zip(cup, cup[1:])] + NO_VIAS, {"P": 1, "Q": 1}, P2=(8, 16, "P"), Q2=(12, 16, "Q"))
    b["parts"]["U"] = make_part("F", 10.0, 6.0, 0.0, [make_pad(n, n, "rect", (0.04, 0.6), at=(side * pitch / 2, 0.0)) for n, side in (("P", -1), ("Q", 1))])
    for k, net in enumerate("PQ"):
        b["nets"][net]["pads"].append(["U", k])
    w, _ = filled(b, 1, monkeypatch)
    for c in list(w.wires):
        w.take_out(c)
    assert len(w.missing()) == 2
    assert one(w, 0)["wanted"] == 1 and w.legal(SURPLUS)


@pytest.mark.parametrize("spec", [NO_ROOM, CHEAPER_NOT_WHOLE])
def test_after_a_negotiation_the_other_tries_get_as_much_work_whether_it_was_kept_or_not(spec, monkeypatch):
    w, _ = filled(crowded(*spec), spec[0], monkeypatch)
    said, looked, owed, negotiations, kept = [], w._call("state")["work"][1], 0, 0, 0
    w.log = said.append
    for n in range(TRIES):
        said.clear()
        got = one(w, n)
        assert got["wanted"]                    # (this board has no room for all)
        now = w._call("state")["work"][1]
        work, looked = now - looked, now
        negotiated = any(m.startswith("round 0") for m in said)
        assert negotiated == (owed == 0)
        owed = work if negotiated else max(0, owed - work)
        negotiations += negotiated
        kept += negotiated and got["kept"]
    assert 1 < negotiations < TRIES / 2 and bool(kept) == (spec is CHEAPER_NOT_WHOLE)


def test_a_board_on_which_nothing_may_move_takes_no_tries(monkeypatch):
    done = route(crowded(*EASY), order=1)
    locked = {k: [dict(x, locked=True) for x in done[k]] for k in ("tracks", "vias")}
    w, widths = filled(dict(crowded(*EASY), unrouted={}, **locked), 1, monkeypatch)
    assert not widths and w.improve(seed=1, tries=TRIES) == 0


def test_a_wire_that_closes_a_loop_goes():
    ends = [via("A", (4, 10)), via("A", (16, 10))]
    twice = [track("A", layer, (4, 10), (16, 10), locked=False) for layer in (FRONT, BACK)]
    b = dict(board(twice, {}, A1=(4, 10, "A"), A2=(16, 10, "A")), vias=ends)
    done = route(b, tries=TRIES)
    assert len({t["layer"] for t in done["tracks"]}) == 1 and right(done, b)
    assert any("hangs together without it" in n for n in done["notes"]["A"])


@pytest.mark.parametrize("tree", [TREE_STAR, TREE_CHAIN])
def test_a_class_that_gives_its_nets_a_shape_keeps_it(tree, monkeypatch):
    monkeypatch.setattr(Rules, "tree", lambda self, net: tree)
    b = crowded(10, 6, 4, 2.0, 3.0, 17.0)
    w, _ = filled(b, 10, monkeypatch)
    joins = {c: (set(x[3]), set(x[4])) for c, x in w.connections.items()}
    assert any(one(w, n)["kept"] for n in range(TRIES))
    for c, wires in w.wires.items():
        on = set()
        for li, wid in wires:
            sk = w.sketches[li]
            path = sk.wires[wid].path
            on |= {(li, k) for k, sides in sk.layer.ends.items() if {path[0], path[-1]} & set(sides)}
        assert on & joins[c][0] and on & joins[c][1]
        assert not any(w.soft[li].get(k, c) != c for li, k in on)       # (and no other's via)


@pytest.mark.parametrize("field, saved", [(5, 0.9), (60, 0.4), (103, 0.8)])
def test_a_connection_alone_finds_the_same_way_from_every_seed_and_a_shorter_one_than_the_first_fill(field, saved):
    """One wire through a field of other nets' pads: nothing but its length is in play. The first fill measures it through
    the middles of the mesh's sides, the move as the line pulled tight (core/src/length.rs)."""
    spots = random.Random(field).sample([(x, y) for x in range(5, 16) for y in range(5, 16)], 22)
    b = board([], {"A": 1}, A1=(3, 10, "A"), A2=(17, 10, "A"), **{"P%d" % i: (*at, "P%d" % i) for i, at in enumerate(spots)})
    mm = lambda done: sum(math.dist(t["start"], t["end"]) for t in done["added"]) + VIA_COST * len(done["added_vias"])
    found = {round(mm(route(b, order=seed, tries=3)), 6) for seed in range(4)}
    assert len(found) == 1 and found.pop() < mm(route(b, order=0, tries=0)) - saved


def test_every_gain_is_a_step_for_whoever_watches(tmp_path):
    said = []
    route(crowded(*EASY), order=EASY[0], tries=TRIES, log=said.append, watch=watch.Trace(tmp_path / "trace.jsonl"))
    steps = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text().splitlines()]
    gains = [s["energy"] for s in steps if s["what"].startswith("move")]
    assert len(gains) == sum(m.startswith("move") for m in said) > 1
    assert gains == sorted(gains, reverse=True)         # (every wire of this board is as wide as its class asks: the energy is the cost)


def test_only_the_compiled_router_makes_the_move(monkeypatch):
    b, said = crowded(*EASY), []
    first = route(b, order=EASY[0], tries=0)
    monkeypatch.setenv(core.SWITCH, core.OFF)
    for asked in {"tries": 1}, {"improve": 1.0}:
        with pytest.raises(core.CoreError, match="one move"):
            route(b, **asked)
    assert route(b, order=EASY[0], log=said.append) == first and any("what the first fill makes it" in m for m in said)

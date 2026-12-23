"""The one move (`core.Weave.improve`): laws that hold after every try, held against Python's own drawing, check and
kernel, which know nothing of the move. Counted in tries, never by a clock."""
import json
import math
import random

import pytest

from pcbweave.geometry import Kernel
from pcbweave.geometry.items import Rules
from pcbweave.schemas.technology import TREE_CHAIN, TREE_STAR
from pcbweave.topo import core
from pcbweave.topo import route as topo_route
from pcbweave.topo import watch
from pcbweave.topo.board import SURPLUS
from pcbweave.topo.check import shortfalls
from pcbweave.topo.draw import draw
from pcbweave.topo.replay import unjoined
from pcbweave.topo.route import route
from pcbweave.topo.sketch import VIA_COST
from tests.geometry.conftest import track, via
from tests.topo.test_complete import FRONT, board
from tests.topo.test_core import EASY, ENDS_NARROW, IN_THE_WAY, MANY_ROUNDS, NO_ROOM, crowded, seen

pytestmark = pytest.mark.skipif(not core.there(), reason="the compiled core is not built (cargo build --release in core/)")

TRIES = 60          # (enough for gains on every board here; a try of theirs takes some ms)
OPEN_COST, THIN_COST = 1000.0, 1.0      # (as core/src/moves.rs)
BACK = "B.Cu"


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
        route(b, order=order, tries=0)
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
        if got["kept"]:
            assert now < before
            gains += 1
            for sk in w.sketches:
                assert not sk.overfull() and not shortfalls(sk, draw(sk)[0], SURPLUS)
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


def test_a_board_with_copper_on_it_keeps_what_is_locked_and_moves_the_rest():
    b = half_done(crowded(*MANY_ROUNDS), 3)
    again = route(b, order=3, tries=TRIES)
    assert all(t in again["tracks"] for t in b["tracks"] if t["locked"]) and all(v in again["vias"] for v in b["vias"])
    assert right(again, b)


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


def test_a_board_the_move_leaves_open_is_not_routed_a_second_time(monkeypatch):
    asked = []
    monkeypatch.setattr(topo_route, "_route", lambda *a, narrow=False: asked.append((a[-1], narrow)) or ({}, 1, True))
    route({}, tries=9)
    assert asked == [((None, 9), False)]


def test_only_the_compiled_router_makes_the_move(monkeypatch):
    monkeypatch.setenv(core.SWITCH, core.OFF)
    with pytest.raises(core.CoreError, match="one move"):
        route(crowded(*EASY), tries=1)

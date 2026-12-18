"""The compiled core does what the Python router does (`topo.core`): the same steps, the same board after every one of
them, the same copper to the last bit."""
import random

import pytest

from pcbweave.geometry.items import Rules
from pcbweave.schemas.technology import TREE_CHAIN, TREE_STAR
from pcbweave.topo import core
from pcbweave.topo.route import route
from tests.topo.test_complete import board

pytestmark = pytest.mark.skipif(not core.there(), reason="the compiled core is not built (cargo build --release in core/)")


def crowded(seed, nets, pads, pitch, low, high):
    """A board whose pads lie at random places (a seed, a board) of a grid: `pitch` mm apart, from `low` to `high`."""
    rng = random.Random(seed)
    line = [low + i * pitch for i in range(int((high - low) / pitch) + 1)]
    spots = rng.sample([(x, y) for x in line for y in line], nets * pads)
    names = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[:nets]
    parts = {"%s%d" % (n, i): (*spots[k * pads + i], n) for k, n in enumerate(names) for i in range(pads)}
    return board([], {n: pads - 1 for n in names}, **parts)


# boards that bring the negotiation to what it is for (chosen by counting it on many): (seed, nets, pads, pitch, low, high)
EASY = (0, 9, 3, 2.0, 3.0, 17.0)            # one round, vias
CLOSED_SIDES = (1, 16, 3, 2.0, 3.0, 17.0)   # cuts that are short and sides that are closed
MANY_ROUNDS = (3, 6, 4, 1.0, 6.0, 11.0)     # several rounds with prices that rise, and short cuts
NO_ROOM = (0, 20, 2, 1.0, 7.0, 13.0)        # connections that stay open


def seen(w):
    """The whole state of a Weave, as Python holds it."""
    layers = []
    for sk in w.sketches:
        L, M = sk.layer, sk.mesh
        layers.append({"sides": dict(M.side), "forced": set(M.constrained), "points": list(M.points), "solid": {t: list(k) for t, k in L.solid.items()},
                       "owners": [list(k) for k in L.owners], "roots": [list(r) for r in L.roots], "proud": [list(p) for p in L.proud],
                       "ends": {k: list(e) for k, e in L.ends.items()}, "cross": [(e, list(x)) for e, x in sk.cross.items()],
                       "wires": {i: (x.net, x.conn, x.width, x.clearance, list(x.path)) for i, x in sk.wires.items()},
                       "outs": {e: dict(o) for e, o in sk.outs.items()}, "history": dict(sk.history), "blocked": dict(sk.blocked), "names": dict(sk.names),
                       "rips": dict(sk.rip_history), "present": sk.present, "cuts": dict(sk.cuts), "next": sk._next,
                       "coppers": [(ob.kind, ob.net, ob.polygon, ob.core, ob.grow, ob.clearance) for ob in L.obstacles]})
    return {"layers": layers, "wires": {c: list(x) for c, x in w.wires.items()}, "vias": w.vias, "dear": dict(w.dear), "news": set(w.news),
            "rips": w.rips, "at_via": [dict(x) for x in w.at_via], "soft": [dict(x) for x in w.soft]}


def both(b, order, monkeypatch):
    """The steps of the two routers ([(message, the state)]) and what they return."""
    out = []
    for switch in (core.OFF, None):
        if switch:
            monkeypatch.setenv(core.SWITCH, switch)
        else:
            monkeypatch.delenv(core.SWITCH)
        steps = []
        done = route(b, order=order, watch=lambda w, m: steps.append((m, seen(w))))
        out.append((steps, done))
    return out


def same(b, order, monkeypatch):
    (plain, a), (compiled, c) = both(b, order, monkeypatch)
    assert [m for m, _ in plain] == [m for m, _ in compiled]
    for (m, x), (_, y) in zip(plain, compiled):
        for what in x:
            if what != "layers":
                assert x[what] == y[what], (m, what)
        for li, (p, q) in enumerate(zip(x["layers"], y["layers"])):
            for what in p:
                assert p[what] == q[what], (m, li, what)
    assert a == c
    return plain, a


def most(steps, what):
    """The most entries the layers had together in one of their tables, at any step."""
    return max(sum(len(layer[what]) for layer in state["layers"]) for _, state in steps)


@pytest.mark.parametrize("which", [EASY, CLOSED_SIDES, MANY_ROUNDS, NO_ROOM])
def test_a_board_is_routed_the_same_step_by_step(which, monkeypatch):
    steps, done = same(crowded(*which), which[0], monkeypatch)
    # (the boards are what they are named for: a change of the router that makes them easy needs others here)
    if which is CLOSED_SIDES:
        assert most(steps, "cuts") and most(steps, "blocked")
    if which is MANY_ROUNDS:
        assert most(steps, "cuts") and most(steps, "history") and sum("round" in m for m, _ in steps) > 5
    assert bool(done["open"]) == (which is NO_ROOM)


@pytest.mark.parametrize("which", [CLOSED_SIDES, MANY_ROUNDS])
def test_a_board_with_copper_on_it_is_routed_the_same(which, monkeypatch):
    """As boards come from a person or an earlier run: of the nets of a routed board one in three is locked as it is, one in
    three is the router's and may move, and one in three is taken off and open again."""
    bare = crowded(*which)
    done = route(bare, order=which[0])
    nets = sorted(bare["unrouted"])
    locked, moving, opened = (set(nets[k::3]) for k in range(3))
    stay = lambda items: [dict(x, locked=x["net"] in locked) for x in items if x["net"] not in opened]
    b = dict(bare, tracks=stay(done["tracks"]), vias=stay(done["vias"]), unrouted={n: bare["unrouted"][n] for n in opened})
    assert {x["locked"] for x in b["tracks"]} == {True, False} and b["vias"]
    steps, again = same(b, which[0], monkeypatch)
    assert steps and {x["net"] for x in again["added"]} >= opened
    assert all(x in again["tracks"] for x in b["tracks"] if x["locked"])


@pytest.mark.parametrize("tree", [TREE_STAR, TREE_CHAIN])
def test_the_shapes_whose_wires_keep_apart_are_routed_the_same(tree, monkeypatch):
    monkeypatch.setattr(Rules, "tree", lambda self, net: tree)
    same(crowded(10, 6, 4, 2.0, 3.0, 17.0), 10, monkeypatch)


def test_what_the_core_cannot_do_is_said_and_not_crashed_on(monkeypatch):
    held = []
    route(crowded(*EASY), watch=lambda w, m: held.append(w))
    with pytest.raises(core.CoreError):
        held[0]._call("no such call")


def test_an_error_of_whoever_watches_is_not_lost():
    def watch(w, message):
        raise RuntimeError("seen: " + message)
    with pytest.raises(RuntimeError, match="seen: "):
        route(crowded(*EASY), watch=watch)


# ---------------------------------------------------------------------------------- which library is taken for the core

BUILT = pytest.mark.skipif(not core.PLACES[1].exists(), reason="no core built in the source tree")


@BUILT
def test_a_core_not_built_from_the_sources_beside_it_is_refused(monkeypatch):
    monkeypatch.delenv(core.SWITCH, raising=False)
    monkeypatch.setattr(core, "PLACES", core.PLACES[1:] * 2)
    monkeypatch.setattr(core, "_lib", None)
    assert core.there()                                          # as built: the stamp is the hash of the sources
    monkeypatch.setattr(core, "_lib", None)
    monkeypatch.setattr(core, "_sources", lambda folder: 0)      # the sources changed since
    with pytest.raises(core.CoreError, match="not built from the sources"):
        core.there()


@BUILT
def test_a_core_that_was_named_is_taken_whatever_the_sources_are(monkeypatch):
    monkeypatch.setenv(core.SWITCH, str(core.PLACES[1]))
    monkeypatch.setattr(core, "_lib", None)
    monkeypatch.setattr(core, "_sources", lambda folder: 0)
    assert core.there()


def test_a_core_that_speaks_another_border_is_refused(monkeypatch):
    monkeypatch.setattr(core, "_lib", None)
    monkeypatch.setattr(core, "PROTOCOL", core.PROTOCOL + 1)
    with pytest.raises(core.CoreError, match="speaks border"):
        core.there()

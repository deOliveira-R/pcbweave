"""The compiled core does what the Python router does (`topo.core`): the same steps, the same board after every one of
them, the same copper to the last bit."""
import random

import pytest

from pcbweave.geometry.items import Rules
from pcbweave.schemas.technology import TREE_CHAIN, TREE_STAR
from pcbweave.topo import core
from pcbweave.topo.board import SURPLUS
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
IN_THE_WAY = (11, 12, 2, 1.0, 7.0, 11.0)    # a connection left out with another in its way, and one made wider again
WALLS = (6, 10, 3, 1.3, 1.5, 9.0)           # cuts from a pad to the inside of a wall
ENDS_NARROW = (1, 14, 2, 1.0, 7.0, 12.0)    # a connection that goes in only below its class's width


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


@pytest.mark.parametrize("which", [EASY, CLOSED_SIDES, MANY_ROUNDS, NO_ROOM, IN_THE_WAY, WALLS])
def test_a_board_is_routed_the_same_step_by_step(which, monkeypatch):
    steps, done = same(crowded(*which), which[0], monkeypatch)
    # (the boards are what they are named for: a change of the router that makes them easy needs others here)
    if which is CLOSED_SIDES:
        assert most(steps, "cuts") and most(steps, "blocked")
    if which is WALLS:
        assert any(isinstance(far, tuple) for _, state in steps for layer in state["layers"] for _, far in layer["cuts"])
    if which is MANY_ROUNDS:
        assert most(steps, "cuts") and most(steps, "history") and sum("round" in m for m, _ in steps) > 5
    assert bool(done["open"]) == (which in (NO_ROOM, IN_THE_WAY))
    if which is IN_THE_WAY:
        said = []
        route(crowded(*which), order=which[0], log=said.append)
        assert any("and 1 in their way" in m for m in said) and any("made wider again" in m for m in said)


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


# ------------------------------------------------------------------------------------------------ where a via may stand

@pytest.mark.parametrize("name", ["board1_placed", "board2_placed"])
def test_the_core_s_verdict_on_a_via_is_the_kernel_s(name):
    """On real boards (pads with openings, holes, keep-outs, paste, the edge): every net's via at places over the whole
    board, and near every kind of copper."""
    import json
    import random
    from pathlib import Path
    from pcbweave.topo import via
    snap = json.loads((Path(__file__).resolve().parents[2] / "fixtures" / name / "snapshot.json").read_text())
    ground = via.Ground(snap)
    asked = core.Ground(ground.kernel, ground.xs.tolist(), ground.ys.tolist())
    R, rng, seen = ground.kernel.rules, random.Random(3), set()
    for net in rng.sample(sorted(snap["nets"]), 12):
        via_type = R.classes[R.net_class(net)]["via_type"]
        points = rng.sample(ground.grid, 400) + [(x + rng.uniform(-1, 1), y + rng.uniform(-1, 1)) for x, y in rng.sample(ground.grid, 100)]
        want = [ground.kernel.via_legal(p, via_type, net) for p in points]
        assert asked.legal(points, via_type, net) == want
        seen |= set(want)
    assert seen == {True, False}


def test_the_core_s_places_for_a_via_are_python_s(monkeypatch):
    import json
    from pathlib import Path
    from pcbweave.topo import replay, via
    snap = json.loads((Path(__file__).resolve().parents[2] / "fixtures" / "board1_placed" / "snapshot.json").read_text())
    _, found, _ = replay.parts(snap, None)
    nets = [net for net, ps in sorted(found.items()) if len(ps) >= 2][:6]
    asks = [(net, found[net][0], [it for p in found[net][1:] for it in p], barred, others)
            for net in nets for barred, others in (((), ()), ([(60.0, 60.0)], found[net][1]))]
    got = {}
    for switch in (None, core.OFF):
        if switch:
            monkeypatch.setenv(core.SWITCH, switch)
        ground = via.Ground(snap)
        got[switch] = [ground.sites(net, source, targets, barred, others) for net, source, targets, barred, others in asks]
        assert (ground._core is None) == bool(switch)
    assert got[None] == got[core.OFF] and all(len(at) > 10 for _, at in got[None])


# ------------------------------------------------------------------------------------------------------ a layer is built

def _built(L):
    m = L.mesh
    return {"points": m.points, "n": m.n, "sides": list(m.side.items()), "forced": sorted(m.constrained), "spoke": list(m._spoke.items()),
            "last": m._last, "xy": L.xy, "owners": L.owners, "roots": L.roots, "proud": L.proud, "solid": list(L.solid.items()),
            "ends": list(L.ends.items())}


def _layers(snap, monkeypatch):
    """Every signal layer of a board, built by the core and by Python."""
    from pcbweave.geometry import Kernel
    from pcbweave.topo import board as topo_board
    out = []
    for switch in (None, core.OFF):
        if switch:
            monkeypatch.setenv(core.SWITCH, switch)
        out.append({name: _built(L) for name, L in topo_board.build(Kernel(snap), surplus=topo_board.SURPLUS).items()})
    return out


@pytest.mark.parametrize("name", ["board1_placed", "board2_placed"])
def test_the_core_builds_a_layer_as_python_does(name, monkeypatch):
    """The mesh, the owners of its points, the solid triangles and the sides where wires end, each in Python's own
    order (the order of the sides is the order in which a wire's ends are tried)."""
    import json
    from pathlib import Path
    snap = json.loads((Path(__file__).resolve().parents[2] / "fixtures" / name / "snapshot.json").read_text())
    got, want = _layers(snap, monkeypatch)
    assert got.keys() == want.keys() and len(got) >= 2
    for layer in want:
        for field in want[layer]:
            assert got[layer][field] == want[layer][field], (layer, field)


def test_a_layer_far_from_the_origin_is_built_the_same(monkeypatch):
    """The mesh's helper corners lie twenty board sizes out, and the test of a point in a circle multiplies four such
    lengths: on a board of half a metre the product does not fit 128 bits."""
    from pcbweave.topo.board import polygon
    from pcbweave.topo.layer import Layer, Obstacle
    far, rng = 500.0, random.Random(5)
    spots = [(rng.uniform(5, far - 5), rng.uniform(5, far - 5)) for _ in range(60)] + [(3.0 + i, 3.0) for i in range(0, 40, 2)]
    obstacles = lambda: [Obstacle(polygon("point", at, 0.4), "N%d" % k, 0.2, core=[at], grow=0.4) for k, at in enumerate(spots)]
    outline = [(0.0, 0.0), (far, 0.0), (far, far), (0.0, far)]
    got = _built(Layer(obstacles(), outline, [[(200.0, 200.0), (210.0, 200.0), (210.0, 210.0)]], 0.3))
    monkeypatch.setenv(core.SWITCH, core.OFF)
    want = _built(Layer(obstacles(), outline, [[(200.0, 200.0), (210.0, 200.0), (210.0, 210.0)]], 0.3))
    assert got == want and len(want["ends"]) == len(spots)


def test_the_core_tells_only_what_changed_since_it_last_told():
    """A board that stands is told as layers without a field; a change is told once, and only the fields it touched."""
    held = []
    route(crowded(*EASY), order=1, watch=lambda w, m: held.append(w))
    w = held[-1]
    w._take(w._call("state"))
    assert all(layer == {} for layer in w._call("state")["layers"])
    w._call("take_out", name=w._number[next(c for c in w.wires if c not in w.planted)])
    told = w._call("state")["layers"]
    assert any("wires" in layer for layer in told) and not any("points" in layer for layer in told)     # no via went: the mesh stands
    assert all(layer == {} for layer in w._call("state")["layers"])


def test_a_line_is_held_against_the_standing_walls_once():
    """A descent draws each layer many times, and most lines of a drawing were lines of the one before: the walls that
    stand through the routing are asked about a line when it is first pulled, not in every drawing it is part of."""
    held = []
    route(crowded(*CLOSED_SIDES), order=1, watch=lambda w, m: held.append(w))
    searches, _, copies, pulled, asked = held[-1].work
    assert copies > 20              # a descent with many trials, each of them a drawing of the layers it changed
    assert asked <= pulled          # (a line is asked about again only if what may stand near it has changed)


def test_a_connection_that_stays_narrow_is_named_in_the_notes():
    done = route(crowded(*ENDS_NARROW), order=ENDS_NARROW[0])
    lines = [n for notes in done["notes"].values() for n in notes if ": in at " in n]
    narrow = {t["net"] for t in done["added"] if t["width"] < 0.2 - 1e-9}
    assert narrow and {n.split("/")[0] for n in lines if "below its class's 0.20 mm" in n} == narrow


TOO_WIDE = 3.0      # mm: a track no board of these tests has room for


@pytest.mark.parametrize("switch", [core.OFF, None])
def test_asking_who_is_in_the_way_and_a_widening_that_fails_leave_the_board_as_it_was(switch, monkeypatch):
    if switch:
        monkeypatch.setenv(core.SWITCH, switch)
    else:
        monkeypatch.delenv(core.SWITCH, raising=False)
    held = []
    route(crowded(*IN_THE_WAY), order=IN_THE_WAY[0], watch=lambda w, m: held.append(w))
    w = held[-1]
    before, legal = seen(w), w.legal(SURPLUS)
    out = [c for c in w.connections if c not in w.wires]
    assert out and any(w.in_the_way(c) for c in out)
    assert seen(w) == before
    for c in sorted(w.wires, key=w.rank):
        was = w.connections[c]
        w.connections[c] = (was[0], TOO_WIDE) + was[2:]
        assert not w.widen(c, SURPLUS)
        w.connections[c] = was
    assert seen(w) == before and legal and w.legal(SURPLUS)

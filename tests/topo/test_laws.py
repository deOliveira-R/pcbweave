"""The laws between the mathematical board and the drawn one (docs/BOARD_MODEL.md), on made-up boards."""
import random

import pytest

from pcbweave.topo.draw import draw
from pcbweave.topo.check import shortfalls
from pcbweave.topo.laws import again, state, strays, whole_lines
from pcbweave.topo.weave import Weave
from tests.topo.test_weave import C, TOL, length, pairs, star, tee


@pytest.mark.parametrize("seed", range(6))
def test_a_drawing_passes_all_other_copper_on_the_side_its_wire_does(seed):
    sketches, conns, drills = pairs(seed)
    w = Weave(sketches, conns, drills)
    w.settle(TOL)
    assert any(sk.wires for sk in w.sketches)
    for sk in w.sketches:
        assert strays(sk, draw(sk)[0]) == {}


@pytest.mark.parametrize("build", [tee, lambda: star(2), lambda: star(3)], ids=["tee", "star of two", "star of three"])
def test_so_does_a_branch_with_the_wire_it_joins(build):
    sketches, conns = build()
    w = Weave(sketches, conns)
    w.settle(TOL)
    assert strays(sketches[0], draw(sketches[0])[0]) == {}


@pytest.mark.parametrize("seed", range(8))
def test_legal_copper_has_room_and_drawn_again_is_legal_and_no_longer(seed):
    sketches, conns, drills = pairs(seed)
    w = Weave(sketches, conns, drills)
    w.settle(TOL)
    crowded = 0
    for sk in w.sketches:
        lines = draw(sk)[0]
        assert not shortfalls(sk, lines, TOL)
        new = again(sk, lines, TOL)
        assert new.overfull() == {}                                             # law 4
        redrawn = draw(new)[0]
        assert not shortfalls(new, redrawn, TOL)                                # law 2
        old, now = whole_lines(sk, lines), whole_lines(new, redrawn)
        for wid, wire in new.wires.items():
            assert length(now[wid]) <= length(old[wire.conn]) + TOL
        crowded += bool(again(sk, lines, -C).overfull())
    assert crowded                          # (the same copper asked for twice the clearance is refused: the test can fail)


def test_a_line_on_the_wrong_side_of_a_pad_is_found():
    from tests.topo.test_follow import BOARD, C, W, pad
    from pcbweave.topo.follow import follow
    from pcbweave.topo.layer import Layer
    from pcbweave.topo.sketch import Sketch
    sk = Sketch(Layer([pad(2, 5, "n"), pad(8, 5, "n"), pad(5, 5, "m")], BOARD, edge_clearance=C))
    over = [(2, 5), (3.5, 6), (6.5, 6), (8, 5)]
    assert follow(sk, {"n": ("n", W, C, [0], [1])}, {"n": over}) == ([], [])
    (wid,) = sk.wires
    assert strays(sk, {wid: over}) == {}
    wrong = strays(sk, {wid: [(x, 10 - y) for x, y in over]})
    assert {k for v in wrong[wid] for k in sk.layer.owners[v]} == {2}       # pad m, and nothing else


@pytest.mark.parametrize("seed", range(4))
def test_a_refused_trial_leaves_nothing(seed, monkeypatch):
    """Everything a decision can read is as it was before the trial, bit for bit and in the same order."""
    sketches, conns, drills = pairs(seed)
    w = Weave(sketches, conns, drills)
    w.settle(TOL)
    refused, move = [0], Weave._move

    def watched(self, *args):
        before = state(self)
        got = move(self, *args)
        if got is None:
            refused[0] += 1
            after = state(self)
            assert [n for n in before if before[n] != after[n]] == []
        return got
    monkeypatch.setattr(Weave, "_move", watched)
    rng = random.Random(seed)
    for _ in range(3):                      # (a settled board has little to try: some connections put back anew)
        w.take_out(rng.choice(sorted(w.wires)))
        for name in w.out():
            w.place(name)
        if not w.out():
            w.descend(TOL)
    assert refused[0]


def test_the_state_tells_a_changed_price_and_a_changed_order():
    sketches, conns, drills = pairs(0)
    w = Weave(sketches, conns, drills)
    w.settle(TOL)
    before = state(w)
    assert state(w) == before
    w.sketches[0].history[("side", (0, 1))] = 1.0
    assert state(w) != before
    del w.sketches[0].history[("side", (0, 1))]
    assert state(w) == before
    e = next(iter(w.sketches[0].cross))
    w.sketches[0].cross[e] = w.sketches[0].cross.pop(e)     # the same sides, met in another order
    assert state(w) != before

"""What a drawing remembers (`draw.Drawn`) changes nothing in it, and saves drawing the wires nothing happened to."""
import random

import pytest

from pcbweave.topo import draw as D
from pcbweave.topo.weave import Weave
from tests.topo.test_weave import TOL, pairs, star, tee


@pytest.mark.parametrize("seed", range(4))
def test_a_drawing_made_with_what_earlier_ones_worked_out_is_the_drawing_made_without(seed):
    """While connections go out and in again, vias with them, and boards are put back as they were."""
    sketches, conns, drills = pairs(seed)
    w = Weave(sketches, conns, drills)
    w.settle(TOL)
    rng, drawn = random.Random(seed), [D.Drawn() for _ in sketches]
    for k in range(12):
        kept = w._keep()
        w.take_out(rng.choice(sorted(w.wires)))
        for _ in range(2):
            for sk, d in zip(w.sketches, drawn):
                assert D.draw(sk, d) == D.draw(sk)
            for name in w.out():
                w.place(name, rip=bool(k % 2))
        if k % 3 == 0:
            w._restore(kept)


@pytest.mark.parametrize("build", [tee, lambda: star(2), lambda: star(3)], ids=["tee", "star of two", "star of three"])
def test_branches_and_wires_that_keep_apart_are_remembered_as_they_are_drawn(build):
    """A branch is drawn from the line it ends on, and wires that share a side of a pad from each other."""
    sketches, conns = build()
    w = Weave(sketches, conns)
    for c in sorted(conns):
        w.place(c)
    rng, drawn = random.Random(1), D.Drawn()
    for _ in range(12):
        assert D.draw(sketches[0], drawn) == D.draw(sketches[0])
        name = rng.choice(sorted(w.wires))
        w.take_out(name)
        assert D.draw(sketches[0], drawn) == D.draw(sketches[0])
        w.place(name)


def test_a_wire_nothing_happened_to_is_not_pulled_tight_again(monkeypatch):
    sketches, conns, drills = pairs(0)
    w = Weave(sketches, conns, drills)
    w.settle(TOL)
    pulled, pull = [0], D._pull

    def counted(*args):
        pulled[0] += 1
        return pull(*args)
    monkeypatch.setattr(D, "_pull", counted)
    drawn = [D.Drawn() for _ in sketches]
    for sk, d in zip(sketches, drawn):
        D.draw(sk, d)
    first, pulled[0] = pulled[0], 0
    for sk, d in zip(sketches, drawn):
        D.draw(sk, d)
    assert first >= sum(len(sk.wires) for sk in sketches) and pulled[0] == 0

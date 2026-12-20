"""The charge on crossing airwires (`terms.Crossings`): the count the energy keeps move by move is the count made from
nothing, a move compares only the moved parts' nets, and a placer that is not asked for it places as before."""
import random

from pcbweave.placer import metrics
from pcbweave.placer.anneal import anneal, random_start
from pcbweave.placer.board import Board
from pcbweave.placer.geometry import segments_cross
from pcbweave.placer.pipeline import run
from pcbweave.placer.terms import CROSSING_CHARGE
from tests.placer.fixtures import two_group_problem

FAST = dict(temps=6, per_part=6)            # a short schedule: the tests ask what is counted, not how good it gets


def test_segments_that_cross_and_segments_that_only_touch():
    assert segments_cross((0, 0), (2, 2), (0, 2), (2, 0))
    assert not segments_cross((0, 0), (2, 2), (2, 2), (4, 0))          # a shared end
    assert not segments_cross((0, 0), (2, 0), (1, 0), (1, 2))          # an end on the other
    assert not segments_cross((0, 0), (1, 0), (2, 1), (2, -1))         # apart


def test_switching_the_charge_on_or_off_leaves_the_count_right_and_scoring_adds_no_work_to_it():
    b = Board(two_group_problem())
    random_start(b, seed=2)
    assert metrics.crossings(b) > 0 and b.cross.count == 0 and b.cross.compared == 0
    b.set_crossings(1.0)                                               # no refresh asked of the caller
    work = b.cross.compared
    assert b.cross.count == metrics.crossings(b) and b.cross.compared == work > 0
    assert len(metrics.airwires(b)) == sum(len(a) for a in b.cross.nets)
    b.set_crossings(0.0)
    assert b.cross.total(b) == 0.0 and b.cross.count == 0 and b.cross.nets == []


def test_the_count_kept_move_by_move_is_the_count_made_from_nothing():
    b = Board(two_group_problem())
    b.set_crossings(1.0)
    random_start(b, seed=3)
    anneal(b, seed=3, **FAST)
    assert b.cross.count == metrics.crossings(b)
    assert b.cross.total(b) == CROSSING_CHARGE * b.cross.count


def test_a_move_changes_the_energy_by_the_charge_on_the_crossings_it_makes():
    b = Board(two_group_problem())
    b.set_crossings(1.0)
    random_start(b, seed=5)
    rng, seen = random.Random(5), set()
    for _ in range(200):
        i = rng.choice(b.movable)
        move = {i: (b.x[i] + rng.uniform(-8, 8), b.y[i] + rng.uniform(-8, 8), b.rot[i])}
        before, count = b.energy(), b.cross.count
        dE, cache = b.delta(move)
        b.commit(cache)
        assert abs(b.energy() - before - dE) < 1e-6
        assert b.cross.count == metrics.crossings(b)
        seen.add(b.cross.count - count)
    assert len(seen) > 2                                               # (the moves did make and undo crossings)


def test_a_move_compares_only_the_airwires_of_the_moved_part_s_nets():
    b = Board(two_group_problem())
    b.set_crossings(1.0)
    random_start(b, seed=1)
    i = min(b.movable, key=lambda j: len(b.nets_of[j]))
    mine = sum(len(b.cross.nets[n]) for n in b.nets_of[i])
    every = sum(len(s) for s in b.cross.nets)
    b.cross.compared = 0
    b.delta({i: (b.x[i] + 1.0, b.y[i], b.rot[i])})
    # the old airwires and the new ones of those nets, each against every airwire at most
    assert 0 < b.cross.compared <= 2 * (mine + len(b.nets_of[i])) * every < every * every


def test_a_placer_not_asked_for_the_charge_does_no_work_for_it_and_one_asked_has_fewer_crossings():
    prob = two_group_problem()
    plain = [run(prob, dict(start="random", **FAST), seed=k) for k in range(4)]
    again = [run(prob, dict(start="random", crossings=0.0, **FAST), seed=k) for k in range(4)]
    assert [r["placement"] for r in plain] == [r["placement"] for r in again]
    b = Board(prob)
    random_start(b, seed=0)
    anneal(b, seed=0, **FAST)
    assert b.cross.compared == 0
    charged = [run(prob, dict(start="random", crossings=1.0, **FAST), seed=k) for k in range(4)]
    assert sum(r["score"]["crossings"] for r in charged) < sum(r["score"]["crossings"] for r in plain)

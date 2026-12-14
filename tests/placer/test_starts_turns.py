"""Starts that do not matter, a warm start, parts that may not turn, and reshaping a part.

python -m unittest discover -s tests (from the repository root)."""
from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from fixtures import copy_problem, rect_part, square_problem, two_group_problem  # noqa: E402
from pcbweave.placer import problem  # noqa: E402
from pcbweave.placer.board import Board  # noqa: E402
from pcbweave.placer.legalize import nearest_legal, onto_ground  # noqa: E402
from pcbweave.placer.pipeline import run  # noqa: E402

QUICK = dict(temps=30, per_part=15)       # a short schedule: enough for these small boards


def far_pull_problem(start=(60.0, 60.0)):
    """A 10 x 10 mm board whose eight free 2 x 1 mm parts are all wired to an anchor 30 mm to the right of it, off
    the board: the springs' balance lies 25 mm or more outside the outline, and the parts start farther still."""
    parts = {"K": rect_part(2, 1, 40.0, 5.0, fixed=True, nets=("N0", "N1"))}
    nets = {"N0": [["K", 0]], "N1": [["K", 1]]}
    for k in range(8):
        ref = "P%d" % k
        parts[ref] = rect_part(2, 1, start[0] + k, start[1], nets=("N%d" % (k % 2), None), margin=0.5)
        nets["N%d" % (k % 2)].append([ref, 0])
    return problem.validate({"schema": problem.SCHEMA, "name": "far pull", "gap": 0.4, "grid": 0.25,
                             "outline": [[0, 0], [10, 0], [10, 10], [0, 10]], "parts": parts, "nets": nets})


class Starts(unittest.TestCase):
    def test_far_starts_and_a_far_pull_end_legal(self):
        """Parts that start 50 mm away, pulled towards a point 30 mm off the board, all end on it, legal."""
        for seed in range(3):
            r = run(far_pull_problem(), QUICK, seed=seed)
            self.assertEqual(r["illegal"], [], seed)

    def test_onto_ground_puts_every_part_on_its_ground(self):
        b = Board(far_pull_problem())
        self.assertTrue(all(b.forbidden(i) > 0 for i in b.movable))
        onto_ground(b)
        self.assertTrue(all(b.forbidden(i) == 0 for i in b.movable))

    def test_nearest_legal_sees_the_whole_ground(self):
        b = Board(far_pull_problem())
        i = b.idx["P0"]
        self.assertIsNone(nearest_legal(b, i, radius=10.0, others=False))     # the board is 50 mm away
        x, y, rot = nearest_legal(b, i, others=False)
        self.assertEqual(b.forbidden(i, x, y, rot), 0)

    def test_placed_start_keeps_a_legal_placement_close(self):
        """A warm start ("placed") refines the given placement: parts stay near where they were."""
        prob = square_problem()
        first = run(prob, QUICK, seed=0)
        warm = copy_problem(prob)
        for ref, (x, y, rot) in first["placement"].items():
            warm["parts"][ref].update(x=x, y=y, rot=rot)
        again = run(warm, dict(QUICK, start="placed", accept0=0.05, window=2.0), seed=1)
        self.assertEqual(again["illegal"], [])
        for ref, (x, y, _) in again["placement"].items():
            x0, y0, _ = first["placement"][ref]
            self.assertLess(abs(x - x0) + abs(y - y0), 5.0, ref)


class Turns(unittest.TestCase):
    def one_turn(self):
        """two_group_problem with P1 allowed only rotation 90 (its geom lists only that)."""
        p = copy_problem(two_group_problem())
        p["parts"]["P1"]["geom"] = {"90": p["parts"]["P1"]["geom"]["90"]}
        p["parts"]["P1"]["rot"] = 90
        return problem.validate(p)

    def test_a_part_turns_only_to_its_rotations(self):
        for seed in range(3):
            r = run(self.one_turn(), dict(QUICK, start="random" if seed == 2 else "springs"), seed=seed)
            self.assertEqual(r["placement"]["P1"][2], 90)

    def test_validation_of_rotations(self):
        p = self.one_turn()
        p["parts"]["P1"]["rot"] = 0
        with self.assertRaises(problem.ProblemError):
            problem.validate(p)
        p = self.one_turn()
        p["parts"]["P1"]["geom"]["45"] = p["parts"]["P1"]["geom"]["90"]
        with self.assertRaises(problem.ProblemError):
            problem.validate(p)


class Reshape(unittest.TestCase):
    def test_delta_of_a_new_shape(self):
        """reshape then a move to where the part stands: delta is the energy change of the new shape."""
        b = Board(two_group_problem())
        i = b.idx["S1"]
        box, pads = b.geom[i][b.rot[i]]
        e0 = b.energy()
        b.reshape(i, b.rot[i], box, [(x + 1.0, y) for x, y in pads])
        dE, cache = b.delta({i: (b.x[i], b.y[i], b.rot[i])})
        b.commit(cache)
        self.assertAlmostEqual(b.energy() - e0, dE, places=6)
        cached = b.energy()
        b.refresh()
        self.assertAlmostEqual(b.energy(), cached, places=6)


if __name__ == "__main__":
    unittest.main()

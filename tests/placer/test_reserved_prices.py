"""The optional inputs: reserved sites (legality) and congestion prices (weighted terms, on courtyards and on wires).

python -m unittest discover -s tests (from the repository root)."""
from __future__ import annotations

import math
import pathlib
import random
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from fixtures import copy_problem, rect_part, square_problem, two_group_problem  # noqa: E402
from pcbweave.placer import metrics, problem  # noqa: E402
from pcbweave.placer.board import Board  # noqa: E402
from pcbweave.placer.geometry import ROTS, disc_box_area  # noqa: E402
from pcbweave.placer.pipeline import run  # noqa: E402
from pcbweave.placer.terms import face_boxes  # noqa: E402

QUICK = dict(temps=30, per_part=15)       # a short schedule: enough for these small boards
LONGER = dict(temps=60, per_part=30)      # long enough to carry a part 6 mm out of a priced square
SAMPLES = 200                             # points per side when a test measures an area by counting


def sampled_area(cx, cy, r, box):
    x0, y0, x1, y1 = box
    hits = 0
    for a in range(SAMPLES):
        x = x0 + (a + 0.5) * (x1 - x0) / SAMPLES
        for c in range(SAMPLES):
            y = y0 + (c + 0.5) * (y1 - y0) / SAMPLES
            hits += (x - cx) ** 2 + (y - cy) ** 2 < r * r
    return hits * (x1 - x0) * (y1 - y0) / SAMPLES ** 2


def covers(box, disc):
    """Independent check: does the box reach strictly inside the disc?"""
    cx, cy, r = disc[:3]
    return math.hypot(max(box[0] - cx, 0.0, cx - box[2]), max(box[1] - cy, 0.0, cy - box[3])) < r - 1e-9


def with_carried(prob, ref, face, offsets):
    """Give part ref discs it carries, [dx, dy, r] at rotation 0, turned with it like its pads (y down, +90 turns
    (1, 0) to (0, -1))."""
    turn = {0: lambda x, y: (x, y), 90: lambda x, y: (y, -x), 180: lambda x, y: (-x, -y), 270: lambda x, y: (-y, x)}
    for rot in ROTS:
        g = prob["parts"][ref]["geom"][str(rot)]
        g["reserved"] = {face: [[*turn[rot](dx, dy), r] for dx, dy, r in offsets]}
    return problem.validate(prob)


def with_carried_boxes(prob, ref, face, boxes):
    """Give part ref boxes it carries, [dx0, dy0, dx1, dy1] at rotation 0, turned with it like its pads."""
    turn = {0: lambda x, y: (x, y), 90: lambda x, y: (y, -x), 180: lambda x, y: (-x, -y), 270: lambda x, y: (-y, x)}
    for rot in ROTS:
        g = prob["parts"][ref]["geom"][str(rot)]
        out = []
        for x0, y0, x1, y1 in boxes:
            a, c = turn[rot](x0, y0), turn[rot](x1, y1)
            out.append([min(a[0], c[0]), min(a[1], c[1]), max(a[0], c[0]), max(a[1], c[1])])
        g["reserved_boxes"] = {face: out}
    return problem.validate(prob)


def box_overlaps(a, c):
    """Independent check: do two boxes share area (more than touching)?"""
    return min(a[2], c[2]) - max(a[0], c[0]) > 1e-9 and min(a[3], c[3]) - max(a[1], c[1]) > 1e-9


class DiscArea(unittest.TestCase):
    def test_exact_against_counting(self):
        rng = random.Random(5)
        for _ in range(25):
            cx, cy, r = rng.uniform(-2, 2), rng.uniform(-2, 2), rng.uniform(0.2, 1.5)
            x0, y0 = rng.uniform(-3, 2), rng.uniform(-3, 2)
            box = (x0, y0, x0 + rng.uniform(0.1, 3), y0 + rng.uniform(0.1, 3))
            self.assertAlmostEqual(disc_box_area(cx, cy, r, box), sampled_area(cx, cy, r, box), delta=2e-3)

    def test_whole_disc_and_touching(self):
        self.assertAlmostEqual(disc_box_area(0, 0, 1, (-5, -5, 5, 5)), math.pi)
        self.assertAlmostEqual(disc_box_area(0, 0, 1, (0, 0, 5, 5)), math.pi / 4)
        self.assertEqual(disc_box_area(0, 0, 1, (1, -1, 2, 1)), 0.0)          # touches only


class Validation(unittest.TestCase):
    def test_bad_inputs(self):
        for bad in ({"reserved": {"X": [[1, 1, 0.5]]}}, {"reserved": {"F": [[1, 1, 0]]}},
                    {"reserved": {"F": [[1, 1, 0.5, "NOPE"]]}},
                    {"prices": {"origin": [0, 0], "cell": 1, "shape": [2, 2], "F": [[0, 1], [0]]}},
                    {"prices": {"origin": [0, 0], "cell": 1, "shape": [1, 1], "F": [[-1]]}},
                    {"prices": {"origin": [0, 0], "cell": 1, "shape": [1, 1], "F": [[float("nan")]]}}):
            p = copy_problem(square_problem())
            p.update(bad)
            with self.assertRaises(problem.ProblemError):
                problem.validate(p)
        for bad in ([[1, 1, 0, 2]], [[1, 1, 2]]):
            p = copy_problem(square_problem())
            p["parts"]["A"]["geom"]["0"]["reserved_boxes"] = {"F": bad}
            with self.assertRaises(problem.ProblemError):
                problem.validate(p)

    def test_absent_and_empty_change_nothing(self):
        """Empty reservations and zero prices place exactly as a problem without them."""
        p = square_problem()
        q = copy_problem(p)
        q["reserved"] = {"F": [], "B": []}
        q["prices"] = {"origin": [0, 0], "cell": 1.0, "shape": [20, 20], "F": [[0.0] * 20 for _ in range(20)]}
        problem.validate(q)
        a, b = run(p, QUICK, seed=3), run(q, QUICK, seed=3)
        self.assertEqual(a["placement"], b["placement"])


class Reservations(unittest.TestCase):
    def problem(self):
        """square_problem with discs where the parts would gather (round the anchor's pad), one served by A."""
        p = copy_problem(square_problem())
        p["reserved"] = {"F": [[8.0, 4.0, 0.6], [10.0, 4.5, 0.6], [12.0, 4.0, 0.6], [9.0, 2.0, 0.5, "A"]],
                         "B": [[10.0, 10.0, 0.6]]}
        return problem.validate(p)

    def test_cost_is_the_covered_area(self):
        p = self.problem()
        b = Board(p)
        i = b.idx["B"]
        b.set(i, 8.0, 4.0, 0)
        self.assertAlmostEqual(b.res.cost[i], disc_box_area(8.0, 4.0, 0.6, b.box(i)))
        self.assertGreater(b.violation(i), 0.0)
        b.set(i, 8.0, 10.0, 0)              # the B disc is on the other face
        self.assertEqual(b.res.cost[i], 0.0)
        a = b.idx["A"]
        b.set(a, 9.0, 2.0, 0)               # A may cover the site that serves it
        self.assertEqual(b.res.cost[a], 0.0)

    def check_moves(self, b, n=300, seed=2):
        rng = random.Random(seed)
        for _ in range(n):
            i, j = rng.sample(b.movable, 2)
            u = rng.random()
            if u < 0.5:
                mv = {i: (b.x[i] + rng.uniform(-3, 3), b.y[i] + rng.uniform(-3, 3), rng.choice(ROTS))}
            else:
                mv = {i: (b.x[j], b.y[j], b.rot[i]), j: (b.x[i], b.y[i], b.rot[j])}
            e0 = b.energy()
            dE, cache = b.delta(mv)
            b.commit(cache)
            cached = [t.total(b) for t in b.terms] + [b.res.total()]
            b.refresh()
            fresh = [t.total(b) for t in b.terms] + [b.res.total()]
            for c, f in zip(cached, fresh):
                self.assertAlmostEqual(c, f, places=6)
            self.assertAlmostEqual(b.energy() - e0, dE, places=6)

    def test_delta_fixed_discs(self):
        self.check_moves(Board(self.problem()))

    def test_delta_carried_discs(self):
        p = with_carried(self.problem(), "A", "F", [(1.5, 0.0, 0.5), (0.0, 1.2, 0.4)])
        self.check_moves(Board(p))

    def test_delta_carried_boxes(self):
        p = with_carried_boxes(self.problem(), "A", "F", [(1.0, -0.5, 3.0, 0.5)])
        self.check_moves(Board(p))

    def test_placed_parts_keep_clear(self):
        p = self.problem()
        for seed in range(3):
            r = run(p, QUICK, seed=seed)
            self.assertEqual(r["illegal"], [])
            self.assertEqual(r["score"]["reserved"], 0.0)
            b = Board(p)
            b.load_placement(r["placement"])
            for i in b.movable:
                for face, box in face_boxes(b, i, b.x[i], b.y[i], b.rot[i]):
                    for d in p["reserved"][face]:
                        if len(d) == 4 and d[3] == b.refs[i]:
                            continue
                        self.assertFalse(covers(box, d), (b.refs[i], d))

    def test_carried_discs_move_with_their_part(self):
        """A free part carrying discs: placed, no other courtyard covers them where the carrier ends up."""
        p = copy_problem(two_group_problem())
        p = with_carried(p, "S2", "F", [(1.8, 0.0, 0.6), (-1.8, 0.0, 0.6), (0.0, 1.4, 0.6)])
        r = run(p, QUICK, seed=1)
        self.assertEqual(r["illegal"], [])
        b = Board(p)
        b.load_placement(r["placement"])
        j = b.idx["S2"]
        discs = b.res.shapes_of(b, j)
        for k in range(len(b.P)):
            if k == j:
                continue
            for face, box in face_boxes(b, k, b.x[k], b.y[k], b.rot[k]):
                for d in discs[face]:
                    self.assertFalse(covers(box, d), (b.refs[k], d))


    def test_carried_boxes_move_with_their_part(self):
        """A free part carrying a box beyond its courtyard (a mating side): placed, no other courtyard covers it,
        and the box is turned with the part."""
        p = copy_problem(two_group_problem())
        p = with_carried_boxes(p, "S2", "F", [(1.0, -1.0, 3.5, 1.0)])
        r = run(p, QUICK, seed=1)
        self.assertEqual(r["illegal"], [])
        b = Board(p)
        b.load_placement(r["placement"])
        j = b.idx["S2"]
        (box,) = b.res.shapes_of(b, j)["F"]
        g = p["parts"]["S2"]["geom"][str(b.rot[j])]["reserved_boxes"]["F"][0]
        self.assertEqual(box, (b.x[j] + g[0], b.y[j] + g[1], b.x[j] + g[2], b.y[j] + g[3]))
        for k in range(len(b.P)):
            if k != j:
                for face, kb in face_boxes(b, k, b.x[k], b.y[k], b.rot[k]):
                    if face == "F":
                        self.assertFalse(box_overlaps(kb, box), b.refs[k])

    def test_carried_box_area_counts(self):
        p = with_carried_boxes(self.problem(), "A", "F", [(1.0, -0.5, 3.0, 0.5)])
        b = Board(p)
        a, i = b.idx["A"], b.idx["B"]
        b.set(a, 2.0, 12.0, 0)
        b.set(i, 4.5, 12.0, 0)
        want = sum(max(0.0, min(q[2], c[2]) - max(q[0], c[0])) * max(0.0, min(q[3], c[3]) - max(q[1], c[1]))
                   for q in [b.box(i)] for c in [(3.0, 11.5, 5.0, 12.5)])
        self.assertGreater(want, 0.0)
        self.assertAlmostEqual(b.res.cost[i], want)
        self.assertEqual(b.res.cost[a], 0.0)       # never against the carrier itself


class Prices(unittest.TestCase):
    def priced(self, value, square=(4, 0, 16, 8)):
        """square_problem with a price on F over a square of 1 mm cells (columns 4..15, rows 0..7)."""
        p = copy_problem(square_problem())
        grid = [[value if square[0] <= c < square[2] and square[1] <= r < square[3] else 0.0 for c in range(20)]
                for r in range(20)]
        p["prices"] = {"origin": [0.0, 0.0], "cell": 1.0, "shape": [20, 20], "F": grid}
        return problem.validate(p)

    def test_integral_is_exact(self):
        b = Board(self.priced(2.0))
        self.assertAlmostEqual(b.prices.integral("F", (3.5, 1.0, 4.5, 2.0)), 1.0)    # half a mm^2 at 2
        self.assertAlmostEqual(b.prices.integral("F", (-5, -5, 30, 30)), 2.0 * 12 * 8)
        self.assertEqual(b.prices.integral("B", (0, 0, 20, 20)), 0.0)                # no prices on B
        i = b.idx["A"]
        b.set(i, 10.0, 5.0, 0)
        self.assertAlmostEqual(b.prices.total(b), b.rules["price_weight"] * 2.0 * 2.0)   # 2 x 1 mm courtyard

    def test_delta(self):
        Reservations.check_moves(self, Board(self.priced(3.0)))

    def test_prices_push_parts_away(self):
        """The parts gather at the anchor (10, 2); a heavy price round it moves them out of the priced square."""
        free = run(square_problem(), LONGER, seed=0)
        heavy = self.priced(50.0)
        priced = run(heavy, LONGER, seed=0)
        b0, b1 = Board(heavy), Board(heavy)
        b0.load_placement(free["placement"])
        b1.load_placement(priced["placement"])
        self.assertGreater(b0.prices.total(b0), 0.0)
        self.assertEqual(b1.prices.total(b1), 0.0)
        self.assertIn("prices", priced["score"])
        self.assertNotIn("prices", free["score"])


class WirePrices(unittest.TestCase):
    def priced(self, value, square=(4, 0, 16, 8)):
        """square_problem with a wire price over a square of 1 mm cells (columns 4..15, rows 0..7)."""
        p = copy_problem(square_problem())
        grid = [[value if square[0] <= c < square[2] and square[1] <= r < square[3] else 0.0 for c in range(20)]
                for r in range(20)]
        p["prices"] = {"origin": [0.0, 0.0], "cell": 1.0, "shape": [20, 20], "wires": grid}
        return problem.validate(p)

    def test_a_net_pays_its_half_perimeter_times_the_mean_price(self):
        b = Board(self.priced(2.0))
        b.set(b.idx["A"], 6.0, 2.0, 0)
        b.set(b.idx["B"], 14.0, 6.0, 0)
        pts = [b.padpos[i][q] for i, q in b.nets[0][2]]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        # the box lies inside the priced square (x 4..16, y 0..8): mean price 2
        self.assertAlmostEqual(b.wire_prices.total(b), b.rules["wire_price_weight"] * (w + h) * 2.0)
        self.assertEqual(b.prices.total(b), 0.0)                 # no courtyard prices given

    def test_delta(self):
        Reservations.check_moves(self, Board(self.priced(3.0)))

    def test_bad_grid(self):
        p = self.priced(1.0)
        p["prices"]["wires"][0][0] = -1.0
        with self.assertRaises(problem.ProblemError):
            problem.validate(p)

    def test_wire_prices_move_the_wiring(self):
        """P joins K1 (3, 10) to K2 (17, 10): unpriced, it stands on the line between them. A wire price on a band
        across that line (x 6..14, y 8..12) moves it off the line, so its nets' boxes leave the band."""
        def band(price=None):
            parts = {"K1": rect_part(2, 1, 3, 10, fixed=True, nets=("N", None)),
                     "K2": rect_part(2, 1, 17, 10, fixed=True, nets=(None, "M")),
                     "P": rect_part(2, 1, 10, 4, nets=("N", "M"))}
            p = {"schema": problem.SCHEMA, "name": "band", "gap": 0.4, "grid": 0.25,
                 "outline": [[0, 0], [20, 0], [20, 20], [0, 20]], "parts": parts,
                 "nets": {"N": [["K1", 0], ["P", 0]], "M": [["P", 1], ["K2", 1]]}}
            if price is not None:
                p["prices"] = {"origin": [0.0, 0.0], "cell": 1.0, "shape": [20, 20],
                               "wires": [[price if 6 <= c < 14 and 8 <= r < 12 else 0.0 for c in range(20)]
                                         for r in range(20)]}
            return problem.validate(p)
        free = run(band(), LONGER, seed=0)
        priced = run(band(2.0), LONGER, seed=0)
        self.assertEqual(free["placement"]["P"][1], 10.0)
        self.assertNotEqual(priced["placement"]["P"][1], 10.0)
        b0, b1 = Board(band(2.0)), Board(band(2.0))
        b0.load_placement(free["placement"])
        b1.load_placement(priced["placement"])
        self.assertLess(b1.wire_prices.total(b1), b0.wire_prices.total(b0))
        self.assertEqual(priced["illegal"], [])


class Room(unittest.TestCase):
    """A part's `room`: board it needs beyond its courtyard, closed only where the board ends."""
    DEPTH = 2.0             # mm of room beyond one long side of part A (the side that faces -y at rotation 0)
    MARGIN = 0.5            # mm: the room's distance to the board's lines

    def problem(self, window=None):
        """The square board; A needs DEPTH of room beyond its -y side at rotation 0, turned with it. window: the
        problem's outline when it is smaller than the board (the room outline stays the board's)."""
        p = copy_problem(square_problem())
        p["room"] = {"outline": [list(q) for q in p["outline"]], "margin": self.MARGIN}
        if window:
            p["outline"] = window
        turn = {0: lambda x, y: (x, y), 90: lambda x, y: (y, -x), 180: lambda x, y: (-x, -y), 270: lambda x, y: (-y, x)}
        for rot in ROTS:
            (ax, ay), (bx, by) = turn[rot](-1.0, -0.5 - self.DEPTH), turn[rot](1.0, -0.5)
            p["parts"]["A"]["geom"][str(rot)]["room"] = [min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)]
        return problem.validate(p)

    def test_bad_inputs(self):
        p = copy_problem(square_problem())
        p["parts"]["A"]["geom"]["0"]["room"] = [-1.0, -2.5, 1.0, -0.5]
        with self.assertRaises(problem.ProblemError):        # a room box without the problem's room
            problem.validate(p)
        for bad in ({"outline": [[0, 0], [1, 1]], "margin": 0.5}, {"outline": [[0, 0], [20, 0], [20, 20]], "margin": -1}):
            q = copy_problem(square_problem())
            q["room"] = bad
            with self.assertRaises(problem.ProblemError):
                problem.validate(q)

    def test_room_beyond_the_edge_is_forbidden_ground(self):
        b = Board(self.problem())
        i = b.idx["A"]
        self.assertEqual(b.ground_cost(i, 10.0, 10.0, 0), 0.0)
        # courtyard legal (1.5 mm from the edge, margin 1), room 2 mm deep: it crosses the edge
        self.assertGreater(b.ground_cost(i, 5.0, 2.0, 0), 0.0)
        # turned half way round, the room points into the board: legal at the same spot
        self.assertEqual(b.ground_cost(i, 5.0, 2.0, 180), 0.0)

    def test_another_part_may_stand_in_the_room(self):
        b = Board(self.problem())
        i, j = b.idx["A"], b.idx["B"]
        b.x[j], b.y[j] = 10.0, 8.5          # B inside A's room (A at 10, 10: room y 7.5 to 9.5)
        b.refresh()
        self.assertEqual(b.forbidden(i, 10.0, 10.0, 0), 0.0)
        self.assertEqual(b.pair_overlap(i, j, b.grown(i, 10.0, 10.0, 0)), 0.0)

    def test_a_window_line_is_no_wall(self):
        """The problem's outline a window of the board: the room may cross the window's line, not the board's."""
        b = Board(self.problem(window=[[0, 6], [20, 6], [20, 20], [0, 20]]))
        i = b.idx["A"]
        self.assertEqual(b.ground_cost(i, 10.0, 8.0, 0), 0.0)        # room y 5.5 to 7.5: over the window's line

    def test_placed_parts_keep_their_room_on_the_board(self):
        p = self.problem()
        p["parts"]["K"]["y"] = 1.0           # the anchor at the edge pulls A toward it
        for seed in range(3):
            r = run(p, QUICK, seed=seed)
            self.assertEqual(r["illegal"], [])
            x, y, rot = r["placement"]["A"][:3]
            x0, y0, x1, y1 = p["parts"]["A"]["geom"][str(rot)]["room"]
            for v in (x + x0, y + y0):
                self.assertGreaterEqual(v, self.MARGIN - p["grid"])
            for v in (x + x1, y + y1):
                self.assertLessEqual(v, 20 - self.MARGIN + p["grid"])


if __name__ == "__main__":
    unittest.main()

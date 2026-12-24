"""The search in the compiled core (`placer.search`, `core/src/place/`) against what this file reckons itself: every
legal place of a part tried one by one, and the number of a placement added up from its pads."""
from __future__ import annotations

import itertools
import math
import random

import numpy as np
import pytest

from pcbweave import compiled
from pcbweave.placer import search
from pcbweave.placer.board import Board
from pcbweave.placer.geometry import ROTS, box_gap, segments_cross
from pcbweave.placer.ground import Ground
from pcbweave.placer.pipeline import run
from pcbweave.placer.problem import SCHEMA, net_weights, validate
from pcbweave.placer.terms import CROSSING_CHARGE

DUST = 1e-9                                                     # mm^2: parts that touch overlap by the rounding of a coordinate

pytestmark = pytest.mark.skipif(not compiled.there(), reason="the compiled core is not built (cargo build --release in core/)")


def part(w, h, x, y, pads, nets, fixed=False, side="F", groups=None, margin=0.5):
    """A w x h part with its pads where they are given for rotation 0, turned as KiCad turns it: x, y go to y, -x."""
    geom = {}
    for k, rot in enumerate(ROTS):
        at = [tuple(p) for p in pads]
        for _ in range(k):
            at = [(q, -p) for p, q in at]
        a, b = (w, h) if k % 2 == 0 else (h, w)
        geom[str(rot)] = dict(box=[-a / 2, -b / 2, a / 2, b / 2], pads=[list(p) for p in at])
    return dict(side=side, x=x, y=y, rot=0, fixed=fixed, both_faces=False, edge_margin=margin, groups=groups or {}, pad_numbers=[str(k) for k in range(len(pads))],
                pad_nets=list(nets), geom=geom)


def problem(parts, name, size, springs=(), rules=None):
    """The parts on a board of this size, as a problem file says it."""
    on = {}
    for ref, p in parts.items():
        for q, n in enumerate(p["pad_nets"]):
            if n:
                on.setdefault(n, []).append([ref, q])
    return validate(dict(schema=SCHEMA, name=name, gap=0.2, grid=0.25, outline=[[0, 0], [size[0], 0], list(size), [0, size[1]]], parts=parts, nets=on,
                         springs=list(springs), rules=rules or dict(group_levels=[], net_weights=[], pad_groups=[], separation=[])))


def board(seed, free, fixed=8, size=(12.0, 9.0), nets=6):
    """A board of small parts at random, `free` of them free; three groups, one kept apart from another, two springs."""
    rng = random.Random(seed)
    parts, spots = {}, [(1.5 + 2.5 * k, 1.5 + 2.0 * m) for k in range(4) for m in range(4)]
    for k, (x, y) in enumerate(rng.sample(spots, free + fixed)):
        w, h = rng.choice([(1.6, 0.8), (1.0, 0.5), (2.0, 1.2)])
        pads = [(-0.4 * w, 0.0), (0.4 * w, 0.0), (0.1, 0.3 * h)]
        parts["P%d" % k] = part(w, h, x, y, pads, [rng.choice(["N%d" % n for n in range(nets)] + [None]) for _ in pads], fixed=k >= free,
                                side=rng.choice("FFB"), groups={"kind": rng.choice(["a", "b", "c"])})
    return problem(parts, "random", size, springs=[["P0", 0, "P%d" % free, 1], ["P0", 2, "P%d" % (free + 1), 0]],
                   rules=dict(group_levels=["kind"], net_weights=[dict(touching=["P%d" % free], factor=2.5)], pad_groups=[["P%d" % free, 0, "a"]],
                              separation=[dict(level="kind", dirty="a", fragile=["b"], range=3.0)]))


def ready(prob, crossings=1.0, rules=1.0):
    b = Board(prob, net_weights(prob))
    b.set_crossings(crossings)
    b.set_bands(rules)
    b.set_separation(rules)
    return b


def tree(points):
    """The least tree of the points, straight lines: its edges."""
    far = lambda a, c: math.hypot(a[0] - c[0], a[1] - c[1])      # noqa: E731
    inside, edges = [points[0]], []
    outside = list(points[1:])
    while outside:
        a, c = min(itertools.product(inside, outside), key=lambda e: far(*e))
        edges.append((a, c))
        inside.append(c)
        outside.remove(c)
    return edges


def number(b):
    """What the placement on the board costs, from its pads and boxes alone."""
    long = lambda es: sum(math.hypot(p[0] - q[0], p[1] - q[1]) for p, q in es)      # noqa: E731
    pads = lambda i: b.pads(i)      # noqa: E731
    trees = [tree([pads(i)[q] for i, q in pins]) for _, _, pins in b.nets]
    crossed = sum(segments_cross(*e, *f) for s, t in itertools.combinations(trees, 2) for e in s for f in t)
    cost = sum(w * long(t) for (_, w, _), t in zip(b.nets, trees)) + b.cross.weight * CROSSING_CHARGE * crossed
    cost += sum(w * long([(pads(i)[p], pads(j)[q])]) for i, p, j, q, w in b.springs)
    for _, members, fixed in b.bands.groups:
        boxes = [b.box(i) for i in members] + [(x, y, x, y) for x, y in fixed]
        cost += b.bands.weight * (max(q[2] for q in boxes) - min(q[0] for q in boxes) + max(q[3] for q in boxes) - min(q[1] for q in boxes))
    return cost + b.sep.weight * sum(max(0.0, far - box_gap(b.box(i), b.box(j))) for (i, j), far in b.sep.pairs.items())


def every_place(b, i):
    """What the board costs with part i at each of its legal places."""
    found, was, g = {}, (b.x[i], b.y[i], b.rot[i]), b.grid
    for rot in b.rots[i]:
        for gx, gy in itertools.product(range(int(12 / g) + 1), range(int(9 / g) + 1)):
            b.x[i], b.y[i], b.rot[i] = gx * g, gy * g, rot
            if b.forbidden(i) == 0:
                found[gx, gy, rot] = number(b)
    b.x[i], b.y[i], b.rot[i] = was
    return found


# ------------------------------------------------------------------------------------------------------- one part, every place

ONE = [(seed, crossings, rules) for seed, (crossings, rules) in enumerate([(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)] * 4)]


@pytest.fixture(scope="module")
def alone():
    """Boards with one free part, and what each of its places costs."""
    out = []
    for seed, crossings, rules in ONE:
        b = ready(board(seed, free=1), crossings, rules)
        out.append((b, every_place(b, b.movable[0])))
    return out


def test_a_part_goes_to_its_best_legal_place(alone):
    over = {}
    for b, costs in alone:
        search.run(b, seed=1, work=1, hot=0)                     # (nothing but the first fill: the one part goes back once)
        i, g = b.movable[0], b.grid
        at = (round(b.x[i] / g), round(b.y[i] / g), b.rot[i])
        assert at in costs                                      # legal by `Board`
        over.setdefault(b.cross.weight, []).append(costs[at] - min(costs.values()))
    assert max(over[0.0]) < 1e-3                                # (places as good as each other: the one nearer the middle)
    # Where crossings have a price a place may be missed if a least tree changes near it (`core/src/place/seat.rs`): on 4 of 24 boards
    # as tangled as these, on none of these eight.
    assert sum(o > 1e-3 for o in over[1.0]) <= 1, over[1.0]


@pytest.mark.parametrize("temperature", [0.5, 3.0])
def test_a_warm_part_is_drawn_from_its_heat_bath(alone, temperature):
    for b, costs in alone:
        told = search.run(b, seed=2, work=4e6, hot=temperature, cold=temperature)["told"]
        means = np.array([mean for _, t, mean, *_ in told if t == temperature])
        e = np.array(list(costs.values()))
        weight = np.exp(-(e - e.min()) / temperature)
        exact = (e * weight).sum() / weight.sum()
        # (Where crossings have a price a place may be missed if a least tree changes near it, `core/src/place/seat.rs`: boards as
        # tangled as these show it, one of the eight by a quarter of the temperature.)
        off = max(3.5 * means.std() / math.sqrt(len(means)), 0.3 * temperature if b.cross.weight else 0.0)
        assert len(means) > 90 and abs(means.mean() - exact) < off, (means.mean(), exact)


# --------------------------------------------------------------------------------------------------------------- whole boards

def test_the_number_is_that_of_the_placement_and_the_placement_is_legal():
    for seed in range(6):
        b = ready(board(seed, free=9, fixed=3), crossings=seed % 2, rules=1.0)
        found = search.run(b, seed=seed, work=2e6)
        assert found["off"] == [] and b.illegal_total() < DUST
        assert found["number"] == pytest.approx(number(b), abs=1e-6)
        assert found["number"] <= found["began"] and found["work"] >= 2e6
        assert all(b.x[i] % b.grid == b.y[i] % b.grid == 0.0 for i in b.movable)


def test_the_same_seed_makes_the_same_placement():
    places = {}
    for seed in (1, 1, 2):
        b = ready(board(3, free=8, fixed=3))
        search.run(b, seed, work=1e6)
        places.setdefault(seed, []).append(b.placement())
    assert places[1][0] == places[1][1] != places[2][0]


def test_a_cold_search_from_a_placement_only_makes_it_better():
    b = ready(board(4, free=8, fixed=3))
    search.run(b, seed=1, work=2e5)
    good = number(b)
    for i in b.movable:                                         # a little off the grid: every part goes to the place next to it
        b.x[i] += 0.03
    b.refresh()
    found = search.run(b, seed=2, work=1e6, placed=True, hot=0)
    assert found["began"] == pytest.approx(good, abs=1e-6) and found["number"] <= found["began"] and b.illegal_total() < DUST


def test_a_part_without_a_legal_place_is_named_and_left_where_it_was():
    prob = board(5, free=4, fixed=4)
    prob["parts"]["P1"] = part(20.0, 20.0, 6.0, 4.0, [(0, 0), (1, 0), (0, 1)], prob["parts"]["P1"]["pad_nets"])
    b = ready(validate(prob))
    found = search.run(b, seed=1, work=1e5)
    assert [b.refs[i] for i in found["off"]] == ["P1"] and (b.x[b.idx["P1"]], b.y[b.idx["P1"]]) == (6.0, 4.0)


@pytest.mark.parametrize("placed", [False, True])
@pytest.mark.parametrize("size, nets, off", [
    (20.0, ["N", "M"], 2),                      # neither has a place
    (6.5, ["N", "M"], 1),                       # each has one, but not beside the other
    (1.0, [None, None], 0)])                    # no wires at all
def test_a_search_with_no_wire_to_compare_comes_to_an_end(size, nets, off, placed):
    """The length of a run is counted in wires compared: without any it would never be over."""
    parts = {"P%d" % k: part(size, size, 3.0 + 6 * k, 4.0, [(0.0, 0.0), (0.1, 0.1)], nets) for k in range(2)}
    found = search.run(ready(problem(parts, "idle", (12.0, 9.0))), seed=1, work=1e6, placed=placed)
    assert len(found["off"]) == off and found["work"] < 1e6


def tight(seed):
    """A large part with eight nets, each with an end held in a corner, and twelve small ones: together they fill four fifths of it."""
    rng, w, h, nets = random.Random(seed), 8.0, 7.0, ["N%d" % n for n in range(8)]
    corners = [(x, y) for x in (0.5, w - 0.5) for y in (0.5, h - 0.5)]
    parts = {"J%d" % k: part(0.5, 0.5, x, y, [(0, 0)], [nets[k]], fixed=True, margin=0.1) for k, (x, y) in enumerate(corners)}
    parts["LARGE"] = part(4.6, 3.4, 4.0, 3.5, [(1.3 * (k % 4) - 2.0, 2.4 * (k // 4) - 1.2) for k in range(8)], nets, margin=0.1)
    for k in range(12):
        a, c = [(2.0, 1.2), (1.6, 0.8), (1.6, 0.8)][k % 3]
        parts["S%d" % k] = part(a, c, 4.0, 3.5, [(-0.4 * a, 0), (0.4 * a, 0)], rng.sample(nets, 2), margin=0.1)
    return problem(parts, "tight", (w, h))


def test_a_tight_board_is_not_left_without_its_large_part():
    # The wires of a part cost nothing while it is off: did every part that is off cost the same, the cheapest board without one of
    # its parts would be the one without the part of most wires. Seven of these eight runs ended so.
    off = []
    for seed in range(8):
        b = ready(tight(seed), rules=0.0)
        off.append([b.refs[i] for i in search.run(b, seed, work=1e6)["off"]])
    assert "LARGE" not in sum(off, []) and off.count([]) >= 5, off


def test_what_the_core_does_not_know_is_refused():
    prob = board(6, free=4)
    prob["reserved"] = {"F": [[5.0, 5.0, 0.5]]}
    with pytest.raises(ValueError, match="not known to the core"):
        search.run(ready(validate(prob)), seed=1, work=1)


# ------------------------------------------------------------------------------------------------- as one run of the pipeline

SHORT = dict(search=0.02, crossings=1.0, bands=1.0, separation=1.0)     # (a fiftieth of a run: enough for eight parts)


def test_a_recipe_may_ask_for_the_search_in_place_of_the_stages():
    prob = board(3, free=8, fixed=3)
    stages, found = run(prob, dict(temps=5, per_part=5), seed=1), run(prob, SHORT, seed=1)
    assert set(found) == set(stages) and found["illegal"] == [] and found["score"]["overlap"] < DUST
    b = ready(prob)
    itself = search.run(b, seed=1, work=SHORT["search"] * search.one_run(b))
    assert found["placement"] == b.placement()
    tries, numbers = zip(*found["trace"])
    assert list(tries) == sorted(tries) and tries[-1] <= itself["tries"] and min(numbers) == pytest.approx(itself["number"], abs=0.06)      # (told to 0.1)


def test_without_the_core_a_search_is_refused_and_not_replaced_by_the_stages(monkeypatch):
    monkeypatch.setenv(compiled.SWITCH, compiled.OFF)
    with pytest.raises(compiled.CoreError, match="only the compiled core"):
        run(board(3, free=8, fixed=3), SHORT, seed=1)


def test_from_a_placement_the_pipelines_search_only_makes_it_better():
    prob = board(4, free=8, fixed=3)
    first = run(prob, dict(temps=5, per_part=5, crossings=1.0, bands=1.0, separation=1.0), seed=0)
    assert first["illegal"] == []
    for ref, (x, y, rot) in first["placement"].items():
        prob["parts"][ref].update(x=round(x * 4) / 4, y=round(y * 4) / 4, rot=rot)
    before, after = ready(prob), ready(prob)
    after.load_placement(run(prob, dict(SHORT, start="placed"), seed=1)["placement"])
    assert before.illegal_total() < DUST and number(after) <= number(before)


def test_a_part_the_pipelines_search_finds_no_place_for_is_named():
    prob = board(5, free=4, fixed=4)
    prob["parts"]["P1"] = part(20.0, 20.0, 6.0, 4.0, [(0, 0), (1, 0), (0, 1)], prob["parts"]["P1"]["pad_nets"])
    assert run(validate(prob), SHORT, seed=1)["illegal"] == ["P1"]


# ------------------------------------------------------------------------------------------------------------------ the ground

def test_the_ground_answers_for_many_places_as_for_one():
    prob = board(7, free=2)
    prob["obstacles"]["F"]["circles"].append([4.0, 4.0, 1.3])
    ground, rng = Ground(prob, "F", 0.5), random.Random(0)
    for _ in range(20):
        w, h = rng.uniform(0.05, 4), rng.uniform(0.05, 4)
        box = (-w * rng.random(), -h * rng.random(), w, h)
        xs, ys = (np.arange(-12, 62) * 0.25 + rng.choice([0, 0.1]) for _ in range(2))
        truth = [[ground.cost((x + box[0], y + box[1], x + box[2], y + box[3])) == 0 for x in xs] for y in ys]
        assert (ground.free(box, xs, ys) == np.array(truth)).all()

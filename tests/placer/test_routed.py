"""A study that routes its runs (`placer.routed`): what it takes for the best, and which boards it refuses."""
import json

import pytest

from pcbweave.placer import routed, study
from tests.placer.test_search import part, problem
from tests.topo.test_complete import board

PAD_AT = (0.0, 0.0)
SIZE = (20.0, 20.0)
SPOTS = {"A1": (4, 4, "A"), "A2": (16, 4, "A"), "B1": (4, 10, "B"), "B2": (16, 10, "B")}


def pair(tmp_path, **moved):
    """A board of four parts of one pad (B2 is free) and its problem, as files; moved: where the snapshot has a part instead."""
    b = board([], {"A": 1, "B": 1}, **{**SPOTS, **moved})
    parts = {r: part(1.0, 1.0, x, y, [PAD_AT], [n], fixed=r != "B2") for r, (x, y, n) in SPOTS.items()}
    p = problem(parts, "pair", SIZE)
    (tmp_path / "b.json").write_text(json.dumps(b))
    (tmp_path / "p.json").write_text(json.dumps(p))
    return p, routed.judge({"snapshot": "b.json"}, tmp_path)


def test_a_placement_costs_the_copper_of_its_board(tmp_path):
    p, judge = pair(tmp_path)
    near, far = (routed.score(judge, p, {"B2": [x, 10.0, 0]}) for x in (8.0, 16.0))
    assert near["open"] == far["open"] == near["vias"] == far["vias"] == 0
    assert far["cost"] - near["cost"] == pytest.approx(8.0, abs=0.2)         # (written to 0.1 mm)


def test_a_board_that_is_not_the_problems_is_refused(tmp_path):
    p, judge = pair(tmp_path, A1=(4, 5, "A"))
    with pytest.raises(ValueError, match="A1 is fixed and lies elsewhere"):
        routed.bare_board(judge, p)
    p["parts"]["X9"] = p["parts"]["A2"]
    with pytest.raises(ValueError, match="X9"):
        routed.bare_board(judge, p)
    with pytest.raises(ValueError, match="needs a snapshot"):
        routed.judge({}, tmp_path)


def test_a_fixed_part_may_stand_at_an_angle_a_problem_cannot_say(tmp_path):
    p, judge = pair(tmp_path)
    b = json.loads((tmp_path / "b.json").read_text())
    for rotation, fits in ((45.0, True), (90.0, False)):
        b["parts"]["A1"]["rotation"] = rotation
        (tmp_path / "b.json").write_text(json.dumps(b))
        if fits:
            routed.bare_board(judge, p)
        else:
            with pytest.raises(ValueError, match="A1 is fixed"):
                routed.bare_board(judge, p)


def test_the_best_run_is_the_one_that_routes_best():
    run = lambda energy, left, cost, illegal=(): dict(score={"energy": energy}, illegal=list(illegal), **({} if illegal else {"routed": {"open": left, "cost": cost}}))
    runs = [run(1.0, 1, 50.0), run(2.0, 0, 90.0), run(3.0, 0, 80.0), run(0.5, 0, 0.0, illegal=["U1"])]
    assert study.best_run(runs) is runs[2]
    for r in runs:
        r.pop("routed", None)
    assert study.best_run(runs) is runs[0]


def test_a_study_routes_its_runs(tmp_path):
    pair(tmp_path)
    (tmp_path / "s.toml").write_text('problem = "p.json"\nseeds = 2\n[conditions.a]\ntemps = 10\nper_part = 10\n[route]\nsnapshot = "b.json"\n')
    done = study.main(tmp_path / "s.toml", jobs=2)
    assert all(r["routed"]["open"] == 0 for r in done["runs"])
    assert "routed cost" in (tmp_path / "results" / "summary.md").read_text()

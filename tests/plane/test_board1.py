"""Acceptance on board1 (stripped fixture board1_placed): every GND surface pad gets a way to the In1 plane, every chosen
site passes the geometry kernel, and the plane_access check agrees. Takes about a minute per board variant."""
import pytest

from pcbweave import checks, schemas, snapshot as S
from pcbweave.plane import coverage, plan

from .conftest import FIXTURES, board1_board, board1_decisions_without_plane_access, read


@pytest.fixture(scope="module")
def placed():
    return read(FIXTURES / "board1_placed/snapshot.json")


def accept(s, access, pre, board):
    r = plan(s, access, pre, board=board)
    assert r.uncovered == [], r.uncovered
    assert r.illegal == []
    assert r.stats["solver"] == "OPTIMAL"
    schemas.validate("access", r.access)
    assert coverage.uncovered(S.planned(s, access=r.access, preroutes=pre)) == {"GND": []}
    e = checks.run_all(s, only=["plane_access"], decisions={"access": r.access, "preroutes": pre, "board": board})[0]
    assert e["status"] == "pass", e["summary"]
    return r


def test_stripped_board_alone(placed):
    r = accept(placed, None, None, board1_board())
    assert r.stats["to_serve"] == 80


def test_stripped_board_with_the_other_steps_copper(placed):
    """With rev_c's escapes, route vias and pre-routes as obstacles (its old plane-access copper left out)."""
    access, pre = board1_decisions_without_plane_access()
    r = accept(placed, access, pre, board1_board())
    assert r.stats["to_serve"] == 74
    kept = [x for x in r.access["sites"] if x["owner"] != "plane"]
    assert kept == access["sites"]

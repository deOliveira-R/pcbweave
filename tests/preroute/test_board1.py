"""Acceptance of the pre-route step on the first real board: every routing intent of its board.toml derived on the
stripped fixture (board1_placed: rev_c's placement, no tracks, no vias), legal, passing both checks; a moved end part
takes its pre-route with it. No coordinate is typed: the intents name pads and parts (board.toml has no field for
one)."""
import math

import pytest

from pcbweave import checks, schemas
from pcbweave import snapshot as S
from pcbweave.checks import cut, locked_ends
from pcbweave.preroute.derive import ELSEWHERE, derive, pads_of, verify

from .conftest import FIXTURES, deep, board1_board, board1_board_of_the_fixtures, read


@pytest.fixture(scope="module")
def board1():
    snap = read(FIXTURES / "board1_placed/snapshot.json")
    board = board1_board()
    pre, acc, log = derive(snap, board)
    return snap, board, pre, acc, log


def test_every_intent_is_derived(board1):
    snap, board, pre, acc, log = board1
    assert {e["route"]: e["status"] for e in log} == \
        {r["id"]: "elsewhere" if r["kind"] in ELSEWHERE else "ok" for r in board["routes"]}, \
        [e for e in log if e["status"] != "ok"]
    schemas.validate("preroutes", pre)
    schemas.validate("access", acc)
    every = {r["id"] for r in board["routes"] if r["kind"] not in ELSEWHERE}
    made = {x["intent"] for key in ("tracks", "vias", "keepouts", "zones") for x in pre[key]} | \
        {s["intent"] for s in acc["sites"] if s["owner"] == "preroute"}
    assert made == every


def test_every_item_is_legal(board1):
    snap, board, pre, acc, log = board1
    assert verify(snap, pre, acc, board) == []


def test_no_pre_route_walls_a_pad_in_and_every_end_lands(board1):
    snap, board, pre, acc, log = board1
    for e in checks.run_all(snap, {"preroutes": pre, "access": acc, "board": board}, only=["cut", "locked_ends"]):
        assert e["status"] == "pass", e["findings"]


def test_a_moved_end_part_takes_its_pre_route_along():
    """Move the status row's resistor 1 mm: the run from the MCU pin ends on the resistor's pad where it now is."""
    snap = read(FIXTURES / "board1_placed/snapshot.json")
    board = board1_board()
    pre0, _, _ = derive(snap, board, only={"st_fault"})
    moved = deep(snap)
    p = moved["parts"]["R256"]
    S.place_part(moved, "R256", p["x"] + 1.0, p["y"], p["rotation"])
    pre1, acc1, log1 = derive(moved, board, only={"st_fault"})
    assert log1[0]["status"] == "ok" and verify(moved, pre1, acc1, board) == []
    (ref, i), = pads_of(snap, "R256.2")
    old, new = snap["parts"][ref]["pads"][i], moved["parts"][ref]["pads"][i]
    assert pre0["tracks"][-1]["points"][-1] == [old["x"], old["y"]]
    assert pre1["tracks"][-1]["points"][-1] == [new["x"], new["y"]]
    assert math.isclose(new["x"] - old["x"], 1.0, abs_tol=1e-6)
    assert pre0["tracks"][0]["points"][0] == pre1["tracks"][0]["points"][0]      # the MCU end stays


def test_a_stale_pre_route_is_caught_when_its_part_moves():
    """The same move without deriving again: the old run now ends in the air where the pad was."""
    snap = read(FIXTURES / "board1_placed/snapshot.json")
    board = board1_board()
    pre, acc, _ = derive(snap, board, only={"st_fault"})
    assert checks.run_all(snap, {"preroutes": pre, "board": board}, only=["locked_ends"])[0]["status"] == "pass"
    moved = deep(snap)
    p = moved["parts"]["R256"]
    S.place_part(moved, "R256", p["x"] + 1.0, p["y"], p["rotation"])
    [e] = checks.run_all(moved, {"preroutes": pre, "board": board}, only=["locked_ends"])
    assert e["status"] == "fail" and {f["where"].get("route") for f in e["findings"]} == {"st_fault"}


def test_the_routed_boards_locked_copper_has_clean_ends():
    """No false alarm on the real boards: their locked copper (with the router's copper joining it) is clean. board1's
    stubs end in the air on purpose, which its board.toml says; without it they are reported."""
    then = board1_board_of_the_fixtures()
    for name, board in (("board1_rev_c", then), ("board1_rev_b", then), ("router", then), ("board2", None)):
        e = locked_ends.run(read(FIXTURES / name / "snapshot.json"), {"board": board} if board else {})
        assert e["status"] == "pass", (name, e["findings"])
    e = locked_ends.run(read(FIXTURES / "router/snapshot.json"), {})
    assert e["metrics"]["open_ends"] == 3 and e["metrics"]["foreign_pad_ends"] == 0      # the three stub intents


def test_the_cut_check_names_the_pins_that_failed_on_the_recorded_router_input():
    """On the board the router was given (rev_c's code), S_113 and A_006 (two of the three nets left unrouted
    in every run of the recorded router input) are walled in by locked copper."""
    e = cut.run(read(FIXTURES / "router/snapshot.json"), {"board": board1_board()})
    assert {f["where"]["net"] for f in e["findings"]} == {"S_113", "A_006"}

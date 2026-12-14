"""The floor plan's objective and its judge: plane nets known from the intent, net weights from the room of their
class, an island's spread over its zone, the bound staying a true lower bound, and score() of a given plan (its terms,
the search's rules it breaks, whether the search could have built it)."""
import copy
import json
import math

import numpy as np
import pytest

from pcbweave import snapshot as S

from pcbweave import floorplan
from pcbweave.floorplan import Problem, settings
from pcbweave.floorplan import __main__ as cli
from pcbweave.floorplan.search import Search, rasters_for
from pcbweave.geometry.items import DEFAULT_CLASS
from pcbweave.schemas import technology as T

from .conftest import OVERFULL, BOARD1, BOARD1_HAND_ZONES, BOARD1_INTENT, board, read, with_islands

CHAIN = ["R%d" % k for k in range(1, 11)]          # the over-full board's resistors, chained by nets N1..N9
SCORE_TOL = 1e-3                                    # the breakdown's rounding (settings.SCORE_DECIMALS)


def rect(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def test_plane_nets_come_from_the_intent_too(board1, board1_board):
    """Before the pre-routes lay the plane, the board has no zone on its plane layer; the snapshot still knows the
    plane's net from board.toml's pour of stage "plane" (snapshot.annotate), so it is not a net between zones."""
    bare = copy.deepcopy(board1)
    bare["plane_nets"], bare["copper_zones"] = [], []
    for layer in bare["layers"]:
        layer["plane_net"] = None
    plane = sorted({r["net"] for r in board1_board["routes"] if r["kind"] == "pour" and r["stage"] == "plane"})
    known = S.annotate(bare, board1_board)
    assert known["plane_nets"] == plane and not set(plane) & {n.name for n in Problem(known, board1_board).nets}
    no_pour = copy.deepcopy(board1_board)
    no_pour["routes"] = [r for r in no_pour["routes"] if r["kind"] != "pour"]
    unknown = S.annotate(bare, no_pour)
    assert unknown["plane_nets"] == [] and set(plane) <= {n.name for n in Problem(unknown, no_pour).nets}


def test_net_weight_is_the_room_of_its_class(board1, board1_board):
    tech = T.resolve(board1["technology"])["classes"]
    room = lambda c: tech[c]["track_width"] + tech[c]["clearance"]
    nets = {n.name: n for n in Problem(board1, board1_board).nets}
    power = room("Power") / room(DEFAULT_CLASS)
    assert nets["V_150"].weight == pytest.approx(power)                       # Power, on no connector
    assert nets["C_017"].weight == pytest.approx(power * board1_board["placement"]["external_net_weight"])
    assert nets["M_090"].weight == pytest.approx(1.0)


def test_a_stretched_zone_costs_its_island_more():
    """One island of ten chained resistors in a square or in a strip of the same area: the strip spreads the
    island's own nets further, and only nets inside one zone tell them apart."""
    snap = with_islands(read(OVERFULL), {"chain": CHAIN})
    brd = board({"chain": {"face": "F", "parts": CHAIN}}, 0.8)     # the square holds the chain's room at 0.74
    side = 10.0
    long_side = 19.0
    square = {"zones": [{"name": "chain", "face": "F", "islands": ["chain"], "polygon": rect(0.5, 0.5, 0.5 + side,
                                                                                            0.5 + side)}]}
    strip = {"zones": [{"name": "chain", "face": "F", "islands": ["chain"],
                        "polygon": rect(0.5, 0.5, 0.5 + long_side, 0.5 + side * side / long_side)}]}
    a, b = floorplan.score(snap, brd, square), floorplan.score(snap, brd, strip)
    assert a["islands"]["chain"]["area"] == pytest.approx(b["islands"]["chain"]["area"], rel=0.05)
    assert b["score"]["wire"] > a["score"]["wire"] > 0.0
    # and the strip is longer than a zone may be: the search would not build it
    assert any("a strip" in w for w in b["notes"]["chain"]) and "chain" not in a["notes"]
    assert {n["net"] for n in a["nets"]} >= {"N%d" % k for k in range(1, 10)}


def test_a_cut_line_shares_the_room_or_goes_from_one_sides_need_to_the_others():
    groups = {"a": CHAIN[:3], "b": CHAIN[3:]}     # unlike needs: the shared line is not the middle one
    p = Problem(with_islands(read(OVERFULL), groups), board({n: {"face": "F", "parts": g} for n, g in groups.items()},
                                                           0.5))
    R = rasters_for(p)
    s = Search(p, R)
    task = ("F", R["F"].root, ("a", "b"))
    cuts = s.cut(task, ("a",), ("b",), "V")
    rooms = [(R["F"].room_of(c[1][1]), R["F"].room_of(c[2][1])) for c in cuts]
    need_a, need_b = p.islands["a"].need, p.islands["b"].need
    column = float(np.diff(R["F"].profile(task[1], "V")).max())                     # the room of one column
    assert len(cuts) == 1 + settings.CUT_LINES
    assert rooms[0][0] / need_a == pytest.approx(rooms[0][1] / need_b, rel=0.05)      # slack shared by need
    assert need_a <= rooms[1][0] <= need_a + column                                   # a at its need
    assert need_b <= rooms[-1][1] <= need_b + column                                  # b at its need
    steps = np.diff([a for a, _ in rooms[1:]])                                        # the lines between: even in room
    assert (steps > 0).all() and steps.max() - steps.min() <= 2 * column


def test_bound_is_a_lower_bound_with_spread_nets():
    """Islands sharing chained nets, several pins of a net in one island: the branch and bound finds the same best
    plan as a search with the bound turned off."""
    groups = {"a": CHAIN[:3], "b": CHAIN[3:5], "c": CHAIN[5:7], "d": CHAIN[7:]}
    snap = with_islands(read(OVERFULL), groups)
    p = Problem(snap, board({n: {"face": "B" if n == "d" else "F", "parts": g} for n, g in groups.items()}, 0.5))
    assert any(max(n.pins) > 1 for n in p.nets) and any(len(n.islands) > 1 for n in p.nets)
    R = rasters_for(p)
    tasks = [(f, R[f].root, tuple(n for n in p.zoned if p.islands[n].face == f)) for f in "FB"]

    class BruteForce(Search):
        plans = 0                 # complete plans scored

        def bound(self, pending, leaves):
            if pending:
                return -math.inf, None
            self.plans += 1
            return super().bound(pending, leaves)
    s, s2 = Search(p, R), BruteForce(p, R)
    best, best2 = s.run(tasks), s2.run(tasks)
    assert s.exhausted and s2.exhausted and s2.plans > 1
    assert best2[0] >= best[0] - 1e-9


def test_a_plans_own_zones_score_as_planned_and_lie_in_the_space(board1, board1_board, board1_plan):
    d = floorplan.score(board1, board1_board, board1_plan.zones)
    assert d["score"]["total"] == pytest.approx(board1_plan.breakdown["score"]["total"], abs=SCORE_TOL)
    assert d["notes"] == {} and d["space"]["in_space"] and d["space"]["slicing"]


def test_the_hand_plan_is_judged_with_the_rules_it_breaks(board1, board1_board):
    d = floorplan.score(board1, board1_board, read(BOARD1_HAND_ZONES))
    assert any("over its target fill" in w for w in d["notes"]["supply"])
    assert any("over its target fill" in w for w in d["notes"]["switches"])
    assert not d["space"]["in_space"] and d["score"]["overflow"] > 0.0
    assert d["weights"]["spread"] == settings.SPREAD
    # the lower face: led and mcu_adc interlock; supply and solenoid_c are split where the search would not draw the
    # line: the hand line leaves supply less than its need at the target fill, so every line of the search lies
    # further into the tail, or none gives both sides their need
    lower = d["space"]["faces"]["B"]
    assert lower["interlocked"] == [["led", "mcu_adc"]]
    (cut,) = [c for c in lower["cuts"] if c["left"] == ["supply"] and c["right"] == ["solenoid_c"]]
    assert cut["direction"] == "V" and not cut["same"]
    assert cut["search"] is None or min(cut["search"]) > cut["gap"][1]


def test_command_line_compares_plans(tmp_path, capsys, board1_plan):
    mine = tmp_path / "zones.json"
    mine.write_text(json.dumps(board1_plan.zones))
    out = tmp_path / "scores.json"
    assert cli.main([str(BOARD1), "--board", str(BOARD1_INTENT), "--score", str(mine), "--score", str(BOARD1_HAND_ZONES),
                     "--breakdown", str(out)]) == 0
    docs = json.loads(out.read_text())
    assert set(docs) == {str(mine), str(BOARD1_HAND_ZONES)}
    assert "nets against" in capsys.readouterr().out

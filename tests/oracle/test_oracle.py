"""The oracle (pcbweave.oracle): it reports a walled-in net with the cells that block it, spreads nets over layers
when a slot is shared, obeys a per-class layer set, is deterministic, writes valid oracle.json and prices.json, and
judges board1 within its target of 60 s."""
import time

import pytest

from pcbweave import checks, oracle, schemas, snapshot as S
from pcbweave.checks import oracle as oracle_check
from pcbweave.oracle import settings as K

from .conftest import FIXTURES, WALL_X, channel_board, read, synthetic, without_tracks

# The oracle's target (fixtures/targets.toml): under 60 s. Measured as CPU time of this process: the oracle runs on
# one core, so that is its run time on an idle machine, while wall time also counts whatever else the machine is doing.
ORACLE_SECONDS_TARGET = 60.0


def same_but_time(a, b):
    a, b = dict(a), dict(b)
    a.pop("seconds")
    b.pop("seconds")
    return a == b


# ---------------------------------------------------------------------------------------------- walled-in net

def test_walled_in_net_is_reported_with_the_wall_cells():
    snap = synthetic("locked_wall")
    r = oracle.run(snap)
    assert r.oracle["unfittable"] == ["SIG"]
    assert r.oracle["score"] > 0
    cells = r.blocked["SIG"]
    assert cells, "the blocked net names the cells that block it"
    # every blocking cell lies on the ring of locked VCC copper around R1's SIG pad, on B.Cu
    ring = [t for t in snap["tracks"] if t["net"] == "VCC"]
    xs = [p[0] for t in ring for p in (t["start"], t["end"])]
    ys = [p[1] for t in ring for p in (t["start"], t["end"])]
    for c in cells:
        assert c["layer"] == "B.Cu"
        assert min(xs) - K.CELL <= c["at"][0] <= max(xs) + K.CELL
        assert min(ys) - K.CELL <= c["at"][1] <= max(ys) + K.CELL
    assert "SIG" in r.verdict and "do not fit" in r.verdict


def test_without_the_wall_every_net_fits():
    r = oracle.run(without_tracks(synthetic("locked_wall")))
    assert r.oracle["unfittable"] == [] and r.oracle["score"] == 0
    assert r.blocked == {}
    assert r.verdict.startswith("oracle: all")


# ---------------------------------------------------------------------------------------------- negotiation

def test_three_nets_share_a_one_track_slot_by_taking_one_layer_each():
    r = oracle.run(channel_board(3))
    assert r.oracle["unfittable"] == []
    # each net crosses the slot on its own layer: together they use all three signal layers
    layers = [tuple(r.oracle["nets"]["S%d" % k]["layers"]) for k in range(3)]
    assert set(sum(layers, ())) == {"F.Cu", "In2.Cu", "B.Cu"}
    assert sum(r.oracle["nets"]["S%d" % k]["vias"] for k in range(3)) >= 4    # two nets leave F and come back


def test_four_nets_do_not_fit_a_slot_for_three_and_the_wall_is_named():
    """The net left over must cross the wall. Every wall cell costs the same overflow and the history moves it along
    the wall from round to round, so which wall cell it names is one of many equivalent ones (route.py): what is
    tested is that the cells named are the wall's, and the same in two runs."""
    r = oracle.run(channel_board(4))
    assert r.oracle["unfittable"], "one track per layer through the slot: the fourth net cannot fit"
    assert r.oracle["iterations"] == K.MAX_ITERATIONS
    for net in r.oracle["unfittable"]:
        assert r.blocked[net]
        for c in r.blocked[net]:
            assert WALL_X[0] - K.CELL <= c["at"][0] <= WALL_X[1] + K.CELL
    assert oracle.run(channel_board(4)).blocked == r.blocked


# ---------------------------------------------------------------------------------------------- layer sets

def restricted(layers):
    return {"rules": {"class_layers": {"Default": layers}}}


def test_a_layer_set_without_the_pads_layer_gives_no_path():
    """As Freerouting does (README): nets limited to In2 alone, with pads on F, get no route at all."""
    r = oracle.run(channel_board(1), board=restricted(["In2.Cu"]))
    assert r.oracle["unfittable"] == ["S0"]
    assert "S0" in r.no_path


def test_a_layer_set_with_the_pads_layer_is_obeyed():
    r = oracle.run(channel_board(2), board=restricted(["F.Cu", "In2.Cu"]))
    assert r.oracle["unfittable"] == []
    for k in range(2):
        assert set(r.oracle["nets"]["S%d" % k]["layers"]) <= {"F.Cu", "In2.Cu"}


def test_a_layer_set_lowers_what_fits():
    """Two layers through the slot hold two nets: a third does not fit."""
    r = oracle.run(channel_board(3), board=restricted(["F.Cu", "In2.Cu"]))
    assert r.oracle["unfittable"]


# ---------------------------------------------------------------------------------------------- decisions as copper

def ring_as_preroutes(snap):
    """locked_wall's ring of locked tracks as a preroutes.json."""
    return {"schema": "pcbweave-preroutes/1",
            "tracks": [{"intent": None, "net": t["net"], "layer": t["layer"], "width": t["width"],
                        "points": [t["start"], t["end"]]} for t in snap["tracks"]], "vias": []}


def test_preroute_copper_takes_room_like_board_copper():
    """locked_wall's ring given as preroutes.json on a board without it: the same verdict."""
    snap = synthetic("locked_wall")
    r = oracle.run(S.planned(without_tracks(snap), preroutes=ring_as_preroutes(snap)))
    assert r.oracle["unfittable"] == ["SIG"]


# ---------------------------------------------------------------------------------------------- formats, determinism

@pytest.mark.parametrize("name", ["locked_wall", "qfn16_lower_face", "plane_pads", "overfull_zone"])
def test_documents_validate_and_two_runs_agree(name):
    snap = synthetic(name)
    a, b = oracle.run(snap), oracle.run(snap)
    schemas.validate("oracle", a.oracle)
    schemas.validate("prices", a.prices)
    assert a.prices["source"] == "oracle"
    assert set(a.prices["layers"]) == {l["name"] for l in snap["layers"] if l["role"] == "signal"}
    assert same_but_time(a.oracle, b.oracle)
    assert a.prices == b.prices and a.blocked == b.blocked
    assert not set(a.oracle["nets"]) & set(snap["plane_nets"]), "plane nets are not routed"


def test_prices_mark_the_cells_that_were_over_full():
    r = oracle.run(synthetic("locked_wall"))
    c = r.blocked["SIG"][0]
    i, j = c["cell"]
    assert r.prices["layers"][c["layer"]]["price"][i][j] > 0


# ---------------------------------------------------------------------------------------------- the check

def test_check_reports_the_oracle_verdict():
    r = oracle.run(synthetic("locked_wall"))
    e = checks.run_check("oracle", oracle_check, synthetic("locked_wall"), {"oracle": r.oracle})
    assert e["status"] == "fail"
    assert e["metrics"]["oracle_unfittable"] == 1 and e["metrics"]["oracle_score"] == r.oracle["score"]
    assert [(f["code"], f["where"]["net"]) for f in e["findings"]] == [("oracle.unfittable", "SIG")]
    assert e["summary"] == r.verdict


def test_check_passes_a_board_where_everything_fits():
    snap = without_tracks(synthetic("locked_wall"))
    e = checks.run_check("oracle", oracle_check, snap, {"oracle": oracle.run(snap).oracle})
    assert e["status"] == "pass" and e["findings"] == []


def test_a_verdict_made_with_other_decisions_is_stale():
    """Every net the same, other copper: a verdict made with the ring as pre-routes is not a verdict on the board
    without them; given the same pre-routes, the report's planned board is the one judged."""
    snap = synthetic("locked_wall")
    pre, bare = ring_as_preroutes(snap), without_tracks(snap)
    verdict = oracle.run(S.planned(bare, preroutes=pre)).oracle
    [e] = checks.run_all(bare, {"oracle": verdict}, only=["oracle"])
    assert e["status"] == "fail" and [f["code"] for f in e["findings"]] == ["oracle.stale"]
    [e] = checks.run_all(bare, {"oracle": verdict, "preroutes": pre}, only=["oracle"])
    assert [f["code"] for f in e["findings"]] == ["oracle.unfittable"]


def test_check_is_skipped_without_a_verdict():
    """The report runs in seconds: the check never runs the oracle itself."""
    e = checks.run_check("oracle", oracle_check, synthetic("locked_wall"), {})
    assert e["status"] == "skipped"


# ---------------------------------------------------------------------------------------------- board1

def test_board1_stripped_is_judged_within_60_s_and_repeatably():
    snap = read(FIXTURES / "board1_placed/snapshot.json")
    t = time.process_time()
    a = oracle.run(snap)
    seconds = time.process_time() - t
    b = oracle.run(snap)
    assert seconds < ORACLE_SECONDS_TARGET
    assert same_but_time(a.oracle, b.oracle) and a.prices == b.prices
    schemas.validate("oracle", a.oracle)
    print("\n", a.verdict)


def test_board1_router_input_is_judged_within_60_s():
    snap = read(FIXTURES / "router/snapshot.json")
    t = time.process_time()
    r = oracle.run(snap)
    assert time.process_time() - t < ORACLE_SECONDS_TARGET
    print("\n", r.verdict)

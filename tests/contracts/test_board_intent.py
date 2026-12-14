"""board1's board.toml: valid, consistent with the board, and free of copper coordinates."""
import copy

import pytest

from pcbweave import schemas, snapshot as S

from .conftest import FIXTURES, INTENT, read

COPPER_FIELDS = ("x", "y", "at", "points", "polygon", "start", "end", "box")


@pytest.fixture(scope="module")
def intent():
    return schemas.load_board(INTENT)


def pads(snap, name):
    ref, number = name.split(".")
    return [q for q in snap["parts"][ref]["pads"] if q["number"] == number]


def test_islands_cover_every_part_once(intent, board1):
    refs = [r for isl in intent["islands"].values() for r in isl["parts"]]
    assert sorted(refs) == sorted(board1["parts"])


def test_positions_are_where_the_board_has_them(intent, board1):
    for ref, p in intent["positions"].items():
        q = board1["parts"][ref]
        assert (q["x"], q["y"], q["rotation"], q["face"]) == (p["x"], p["y"], float(p["rotation"]), p["face"]), ref


def test_snapshot_was_annotated(intent, board1):
    assert board1["intent"] == intent["name"]
    for ref, p in intent["positions"].items():
        assert board1["parts"][ref]["fixed"] and board1["parts"][ref]["fixed_reason"] == p["kind"]
    island = {r: n for n, i in intent["islands"].items() for r in i["parts"]}
    assert all(p["island"] == island[r] for r, p in board1["parts"].items())


def test_route_pads_exist_on_their_nets(intent, board1):
    for r in intent["routes"]:
        if r["kind"] == "path":
            for name in r["through"]:
                assert pads(board1, name) and all(q["net"] == r["net"] for q in pads(board1, name)), (r["id"], name)
        if r["kind"] == "pair":
            for k, net in enumerate(r["nets"]):
                for name in (r["from"][k], r["to"][k]):
                    assert all(q["net"] == net for q in pads(board1, name)), (r["id"], name)
        for name in [r.get("pad")] + r.get("pads", []) + r.get("covers", []):
            if name:
                assert pads(board1, name), (r["id"], name)


def test_mcu_signals_match_the_netlist(intent, board1):
    for ref, m in intent["mcu"].items():
        nets = {q["net"] for q in board1["parts"][ref]["pads"] if q["net"]}
        signals = {s["net"] for s in m["signals"]}
        assert signals <= nets
        assert S.pin_file_path(m["pin_file"]).exists()
        for s in m["signals"]:
            if "pin" in s:
                assert [q["net"] for q in pads(board1, "%s.%s" % (ref, s["pin"]))] == [s["net"]]


def test_routes_cannot_carry_copper_coordinates(intent):
    for field in COPPER_FIELDS:
        bad = copy.deepcopy(intent)
        bad["routes"][0][field] = [[1.0, 2.0], [3.0, 4.0]]
        with pytest.raises(schemas.SchemaError):
            schemas.validate("board", bad)


def test_the_typed_route_fixture_is_rejected():
    with pytest.raises(schemas.SchemaError) as e:
        schemas.load_board(FIXTURES / "invalid/board_copper_coordinates.toml")
    assert "routes/0" in str(e.value)


def test_an_island_listed_twice_is_rejected(intent):
    bad = copy.deepcopy(intent)
    bad["islands"]["can"]["parts"].append("U201")
    with pytest.raises(schemas.SchemaError, match="U201 is in islands"):
        schemas.validate("board", bad)


def test_an_mcu_signal_listed_twice_is_rejected(intent):
    """[mcu.REF] is keyed by part: each part's signals are checked."""
    bad = copy.deepcopy(intent)
    [ref] = bad["mcu"]
    signals = bad["mcu"][ref]["signals"]
    signals.append(dict(signals[0]))
    with pytest.raises(schemas.SchemaError, match="mcu.%s.signals lists a net twice" % ref):
        schemas.validate("board", bad)


def test_two_signals_fixed_on_one_pin_are_rejected(intent):
    bad = copy.deepcopy(intent)
    [ref] = bad["mcu"]
    fixed = [s for s in bad["mcu"][ref]["signals"] if "pin" in s]
    fixed[1]["pin"] = fixed[0]["pin"]
    with pytest.raises(schemas.SchemaError, match="mcu.%s.signals fixes two signals on one pin" % ref):
        schemas.validate("board", bad)


def test_a_pad_clearance_needs_an_escape_route(intent):
    """The router keeps every track and via off a pad-clearance part's pads, the pads' own nets too: without an
    escape route (a locked way out of each pad) the part could not be routed at all."""
    bad = copy.deepcopy(intent)
    [rule] = bad["rules"]["pad_clearance"]
    bad["routes"] = [r for r in bad["routes"] if not (r["kind"] == "escape" and r["part"] == rule["part"])]
    with pytest.raises(schemas.SchemaError, match="rules.pad_clearance: %s has no escape route" % rule["part"]):
        schemas.validate("board", bad)

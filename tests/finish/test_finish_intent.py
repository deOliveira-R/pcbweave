"""The `stitching` route kind of board.toml."""
import copy

import pytest

from pcbweave import schemas

from .conftest import ROOT

INTENT = ROOT / "fixtures/board1/board.toml"


def with_route(board, **route):
    b = copy.deepcopy(board)
    b["routes"].append(dict({"id": "extra", "kind": "stitching", "net": "GND", "pitch": 3.0, "why": "test"}, **route))
    return b


def test_the_board_states_its_stitching():
    board = schemas.load_board(INTENT)
    [r] = [r for r in board["routes"] if r["kind"] == "stitching"]
    assert r["pitch"] > 0 and "via_type" not in r
    schemas.validate("board", with_route(board, via_type="through_050"))


@pytest.mark.parametrize("change, message", [
    ({"via_type": "through_999"}, "not offered by the technology"),
    ({"pitch": 0}, "pitch"),
    ({"at": [1.0, 2.0]}, "at"),                     # a coordinate is no intent
])
def test_a_bad_stitching_intent_is_refused(change, message):
    with pytest.raises(schemas.SchemaError, match=message):
        schemas.validate("board", with_route(schemas.load_board(INTENT), **change))

"""Helpers for plane access tests: fixtures, and the board1 decisions without their old plane-access copper."""
import copy
import json
import pathlib

import pytest

from pcbweave import schemas

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
FIXTURES = ROOT / "fixtures"
BOARD1_INTENT = ROOT / "fixtures/board1/board.toml"


def read(path):
    return json.loads(pathlib.Path(path).read_text())


@pytest.fixture(scope="session")
def plane_pads():
    return read(FIXTURES / "synthetic/plane_pads.json")


def board1_decisions_without_plane_access():
    """rev_c's access.json and preroutes.json less the copper of the old greedy plane access: the items no
    board.toml route describes (intent null; CONTRACTS section 7: "Unnamed: only GND copper of plane access")."""
    access = read(FIXTURES / "board1_rev_c/access.json")
    pre = read(FIXTURES / "board1_rev_c/preroutes.json")
    access["sites"] = [s for s in access["sites"] if s.get("intent") is not None]
    pre["tracks"] = [t for t in pre["tracks"] if t["intent"] is not None]
    pre["vias"] = [v for v in pre["vias"] if v["intent"] is not None]
    return access, pre


def board1_board():
    return schemas.load_board(BOARD1_INTENT)


def deep(x):
    return copy.deepcopy(x)

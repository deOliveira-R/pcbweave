import copy
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
FIXTURES = ROOT / "fixtures"
INTENT = FIXTURES / "board1/board.toml"
REAL_SNAPSHOTS = ["board1_rev_c", "board1_rev_b", "board1_rev_a", "board1_placed", "board2", "board2_placed", "router"]
SYNTHETIC_SNAPSHOTS = ["qfn16_lower_face", "plane_pads", "locked_wall", "overfull_zone"]
SWAPPED = ("A_005", "A_006")       # two signals of board1's MCU whose pins a test pin map swaps
FREED = "I_053"                     # a signal a test pin map moves to a pin the board leaves unused


def read(path):
    return json.loads(pathlib.Path(path).read_text())


def mcu(pinmap):
    """The one part of a pin map: (ref, its entry)."""
    [(ref, mapped)] = pinmap["parts"].items()
    return ref, mapped


def moved_pinmap(pinmap):
    """A pin map with two signals swapped and one moved onto a free pin (its old pin left unused)."""
    out = copy.deepcopy(pinmap)
    _, mapped = mcu(out)
    a = {x["net"]: x for x in mapped["assignments"]}
    a[SWAPPED[0]]["pin"], a[SWAPPED[1]]["pin"] = a[SWAPPED[1]]["pin"], a[SWAPPED[0]]["pin"]
    old, new = a[FREED]["pin"], mapped["unused"][0]
    a[FREED]["pin"] = new
    mapped["unused"] = [p for p in mapped["unused"] if p != new] + [old]
    return out


@pytest.fixture(scope="session")
def board1():
    return read(FIXTURES / "board1_rev_c/snapshot.json")

"""The command line, end to end on a synthetic board (its intent stands in for a board.toml)."""
import json

import pytest

from pcbweave import schemas
from pcbweave.placement import __main__ as cli, congestion

from .conftest import QUICK, SYNTHETIC, intent


@pytest.fixture
def board_file(tmp_path, monkeypatch):
    """schemas.load_board needs a full board.toml; the synthetic board has none, so the loader returns the intent."""
    monkeypatch.setattr(schemas, "load_board", lambda path: intent())
    monkeypatch.setattr(congestion, "RECIPE", QUICK)
    return tmp_path / "board.toml"


def test_place_writes_valid_files(tmp_path, board_file):
    out = tmp_path / "out"
    cli.main(["place", str(SYNTHETIC / "overfull_zone.json"), "--board", str(board_file),
              "--zones", str(SYNTHETIC / "overfull_zone.zones.json"), "--zone", "crowd", "--seeds", "1",
              "--passes", "2", "-o", str(out)])
    placement = json.loads((out / "placement.json").read_text())
    schemas.validate("placement", placement)
    schemas.validate("prices", json.loads((out / "prices.json").read_text()))
    schemas.load("snapshot", out / "snapshot.json")
    log = json.loads((out / "congestion.json").read_text())
    crowd = log["zones"][0]
    assert crowd["zone"] == "crowd" and 1 <= len(crowd["passes"]) <= 2
    # ten 0603 courtyards (43 mm^2) in a 4 x 4 mm zone: a certain "does not fit", handed back to the floor plan
    assert crowd["fit"]["verdict"].startswith("does not fit by")
    assert set(log["feedback"]) == {"crowd"} and 0 < log["feedback"]["crowd"]["target_fill"] < 0.6
    assert set(placement) == {"R%d" % k for k in range(1, 11)}


def test_problem_writes_a_placer_file(tmp_path, board_file):
    out = tmp_path / "problem.json"
    cli.main(["problem", str(SYNTHETIC / "qfn16_lower_face.json"), "--board", str(board_file), "-o", str(out)])
    assert json.loads(out.read_text())["schema"] == "pcbweave-placer/1"

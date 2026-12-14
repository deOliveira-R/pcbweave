"""A board built from its intent alone (pcbweave.kicad.create) is the board the hand pipeline built."""
import pathlib

import pytest

from pcbweave import kicad, schemas
from pcbweave import snapshot as S
from pcbweave.kicad import recipe

ROOT = pathlib.Path(__file__).resolve().parents[2]
INTENT = ROOT / "fixtures/board1/board.toml"


def test_a_box_less_a_hole_covers_exactly_the_rest():
    area = lambda b: (b[2] - b[0]) * (b[3] - b[1])          # noqa: E731
    box, hole = [0.0, 0.0, 10.0, 4.0], [8.0, -1.0, 12.0, 1.0]
    pieces = recipe.less(box, hole)
    assert sum(map(area, pieces)) == pytest.approx(area(box) - 2.0 * 1.0)
    assert recipe.less(box, [20.0, 20.0, 21.0, 21.0]) == [box]
    assert recipe.less(box, [-1.0, -1.0, 11.0, 5.0]) == []


@pytest.mark.kicad
@pytest.mark.skipif(not kicad.available(), reason="needs KiCad's Python")
def test_board1_from_its_intent(tmp_path):
    board = schemas.load_board(INTENT)
    made = kicad.create(board, tmp_path / "board1.kicad_pcb")
    new = S.export(made["board"], tmp_path / "snapshot.json", "baseline_4layer,small_via_050", intent=INTENT)
    old = schemas.load("snapshot", ROOT / "fixtures" / "board1_placed" / "snapshot.json")
    assert set(new["parts"]) == set(old["parts"])
    # the hand board had these in the Power class; the intent lays their current paths itself (rules.current_paths)
    assert {n: (v["class"], old["nets"][n]["class"]) for n, v in new["nets"].items()
            if v["class"] != old["nets"][n]["class"]} == {n: ("Default", "Power") for n in ("V_149", "C_017", "M_086")} and set(new["nets"]) == set(old["nets"])
    for ref, p in old["parts"].items():
        q = new["parts"][ref]
        assert [x["net"] for x in q["pads"]] == [x["net"] for x in p["pads"]], ref
        assert q["footprint"] == p["footprint"] and S.same_polygon(q["courtyard"], p["courtyard"]), ref
        assert (q["face"], q["fixed"]) == (p["face"], p["fixed"]), ref
        if p["fixed"]:
            assert [(x["x"], x["y"], x["layers"]) for x in q["pads"]] == [(x["x"], x["y"], x["layers"]) for x in p["pads"]], ref
    assert not new["tracks"] and not new["vias"] and not new["copper_zones"]
    assert [l["role"] for l in new["layers"]] == [l["role"] for l in old["layers"]]

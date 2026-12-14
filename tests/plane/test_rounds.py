"""Rounds of candidates: a pad left uncovered widens its group's options and the board is solved again; a pad that
is still uncovered then carries a proof (solver OPTIMAL over the wide options) or the reason no site exists. And a
snapshot that names its board.toml cannot be planned or judged without it."""
import copy
import json

import pytest

from pcbweave import checks
from pcbweave.plane import plan
from pcbweave.plane.plan import MissingBoard

ALL_LAYERS = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
# the room (synthetic board, mm): walls forbidding vias from X0..X1, Y0..Y1, with one window of half side H at W
X0, Y0, X1, Y1 = 3.0, 1.5, 10.6, 8.5
WX, WY, H = 6.8, 5.0, 0.3
# three more GND pads of C1 around the window (C1.2 is the fourth)
EXTRA_PADS = ((6.8, 3.9), (6.8, 6.1), (8.0, 5.0))
# a reach that ends inside the walls: the window is the only via site any of the four pads can use
SHORT_REACH = 1.0


def wall(x0, y0, x1, y1):
    return {"name": "wall", "layers": ALL_LAYERS, "polygon": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            "forbids": ["vias"], "part": None, "local": None}


def room(plane_pads):
    s = copy.deepcopy(plane_pads)
    pads = s["parts"]["C1"]["pads"]
    for k, (x, y) in enumerate(EXTRA_PADS):
        q = copy.deepcopy(pads[1])
        q["x"], q["y"], q["number"] = x, y, "g%d" % k
        pads.append(q)
    s["keepouts"] += [wall(X0, Y0, X1, WY - H), wall(X0, WY + H, X1, Y1),
                      wall(X0, WY - H, WX - H, WY + H), wall(WX + H, WY - H, X1, WY + H)]
    return s


def test_crowded_pads_are_widened_and_served(plane_pads):
    r = plan(room(plane_pads))
    assert r.uncovered == [] and r.illegal == []
    assert r.stats["rounds"] == 2 and r.stats["wide_pads"] == 4 and r.stats["solver"] == "OPTIMAL"


def test_remaining_pads_carry_a_proof(plane_pads):
    r = plan(room(plane_pads), reach=SHORT_REACH, reach_far=SHORT_REACH)
    why = {u["name"]: u["reason"] for u in r.uncovered}
    assert sorted(why) == ["C1.g1", "C1.g2", "C3.2"]
    assert why["C1.g1"].startswith("proven (solver OPTIMAL) over the candidates")
    assert why["C1.g2"].startswith("proven (solver OPTIMAL) over the candidates")
    assert "its group of 4 pads cannot all be served" in why["C1.g1"]
    assert why["C3.2"].startswith("no legal site within 1.00 mm")
    window = [x for x in r.sites if x["at"] == [WX, WY]]
    assert len(window) == 1 and len(window[0]["serves"]) == 2
    assert r.illegal == []


def test_board_is_required_when_the_snapshot_names_one(plane_pads, tmp_path):
    s = copy.deepcopy(plane_pads)
    s["intent"] = "some board"
    with pytest.raises(MissingBoard):
        plan(s)
    with pytest.raises(MissingBoard):
        plan(s, board={"name": "another board", "rules": {}})
    first = plan(s, board={"name": "some board", "rules": {}})
    e = checks.run_all(s, only=["plane_access"], decisions={"access": first.access})[0]
    assert e["status"] == "fail" and [f["code"] for f in e["findings"]] == ["plane_access.no_board"]
    from pcbweave.plane.__main__ import main
    src = tmp_path / "snapshot.json"
    src.write_text(json.dumps(s))
    with pytest.raises(SystemExit):
        main([str(src), "-o", str(tmp_path / "access.json")])

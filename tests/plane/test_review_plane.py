"""Review of plane access (pcbweave.plane): cases where the claims do not hold. Each test states what is claimed."""
import copy
import json
import pathlib

from pcbweave.plane import plan

ROOT = pathlib.Path(__file__).resolve().parents[2]
PLANE_PADS = ROOT / "fixtures/synthetic/plane_pads.json"
ALL_LAYERS = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]


def wall(x0, y0, x1, y1):
    return {"name": "wall", "layers": ALL_LAYERS, "polygon": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            "forbids": ["vias"], "part": None, "local": None}


def walled_room():
    """Four GND pads around one 0.6 mm window; everything else within 2.5 mm of them forbids vias. One via site
    exists inside SITE_REACH, many outside the walls (inside SITE_REACH_FAR)."""
    s = json.loads(PLANE_PADS.read_text())
    pads = s["parts"]["C1"]["pads"]
    base = copy.deepcopy(pads[1])
    for k, (x, y) in enumerate(((6.8, 3.9), (6.8, 6.1), (8.0, 5.0))):
        q = copy.deepcopy(base)
        q["x"], q["y"], q["number"] = x, y, "g%d" % k
        pads.append(q)
    x0, y0, x1, y1, wx, wy, h = 3.0, 1.5, 10.6, 8.5, 6.8, 5.0, 0.3
    s["keepouts"] += [wall(x0, y0, x1, wy - h), wall(x0, wy + h, x1, y1),
                      wall(x0, wy - h, wx - h, wy + h), wall(wx + h, wy - h, x1, wy + h)]
    return s


def test_uncovered_pad_is_not_proven_infeasible_when_near_options_exist_but_far_ones_were_never_tried():
    """CLAIM (brief: 'each remaining one is proven infeasible with the reason'; plan.py: 'its N options all conflict
    with the sites chosen for other pads'): the reach fallback (SITE_REACH_FAR) applies only to a pad with NO site
    inside SITE_REACH. A pad whose few near sites are taken by its neighbours stays uncovered and is reported as
    infeasible, although a legal site exists a little further away: the same step finds it when the reach is
    widened."""
    s = walled_room()
    r = plan(s)
    assert r.stats["uncovered"] == 0, "uncovered %s: %s" % ([u["name"] for u in r.uncovered],
                                                          [u["reason"] for u in r.uncovered])


def test_board_toml_is_required_when_the_snapshot_names_one():
    """CLAIM (every chosen site passes the kernel, board.toml's pad clearances included): a snapshot that names its
    board.toml (its intent) cannot be planned without it, the check does not judge plane sites without it, and with
    it plan() and the check agree. About 40 s."""
    import pytest
    from pcbweave import checks
    from pcbweave.plane.plan import MissingBoard, board_rules
    from pcbweave import schemas
    snap = json.loads((ROOT / "fixtures/board1_placed/snapshot.json").read_text())
    board = schemas.load_board(ROOT / "fixtures/board1/board.toml")
    assert board_rules(snap, board)
    with pytest.raises(MissingBoard):
        plan(snap)
    r = plan(snap, board=board)
    assert r.illegal == []
    e = checks.run_all(snap, only=["plane_access"], decisions={"access": r.access, "board": board})[0]
    assert e["status"] == "pass", e["summary"]
    e = checks.run_all(snap, only=["plane_access"], decisions={"access": r.access})[0]
    assert e["status"] == "fail" and [f["code"] for f in e["findings"]] == ["plane_access.no_board"]

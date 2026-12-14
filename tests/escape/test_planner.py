"""The escape planner on board1 (stripped: no tracks, no vias) and on the synthetic QFN-16.

Acceptance of the escape planner: every face-changing MCU pin of board1 has a legal site (the greedy
layout.fanout reached 12 of 15), every pin rule holds, the plan takes under 10 s, and the synthetic QFN-16 case is
solved to proven optimality.
"""
import copy
import json

import pytest

from pcbweave import checks, schemas, snapshot as S, templates
from pcbweave.escape import Infeasible, plan
from pcbweave.escape import rules as R
from pcbweave.escape import template as T

from .conftest import FIXTURES, BOARD1_INTENT, BOARD1_MCU, PLAN_WORK, QFN16, qfn16_intent, read
from .independent import assert_pin_rules

TAG = "J202"                # board1's Tag-Connect: its pins fixed, its escape route in board.toml
BOARD1_FACE_CHANGING = 15     # MCU signals of board1 whose other end is only on the far face (fixtures/README.md)


def far_nets(snapshot, ref, board):
    """Face-changing signals, counted here from the pads alone: another pad of the net on the far outer layer only."""
    signals = {s["net"] for s in board["mcu"][ref]["signals"]}
    part = snapshot["parts"][ref]
    mine, other = ("B.Cu", "F.Cu") if part["face"] == "B" else ("F.Cu", "B.Cu")
    out = set()
    for net, n in snapshot["nets"].items():
        if net not in signals or not any(r == ref for r, _ in n["pads"]):
            continue
        for r, i in n["pads"]:
            layers = snapshot["parts"][r]["pads"][i]["layers"]
            if r != ref and other in layers and mine not in layers:
                out.add(net)
    return out


def pin_access(snapshot, board, result):
    """The pin_access check on the whole board: the MCU's plan, and the escapes of the parts whose pins are fixed
    (board1's Tag-Connect) planned on top of it: the check asks for every escape route's sites."""
    access = result.access
    for route in board["routes"]:
        if route["kind"] == "escape" and route["part"] not in board["mcu"]:
            access = plan(snapshot, board, route["part"], templates.available()[route["template"]], placed=True,
                          access=access).access
    entry = checks.run_all(snapshot, {"pinmap": result.pinmap, "access": access, "board": board},
                           only=["pin_access"])[0]
    assert entry["status"] in ("pass", "fail"), entry["summary"]
    return entry


# ------------------------------------------------------------------------------------------------- board1

@pytest.fixture(scope="module")
def board1_placed_plan(board1_placed, board1_board, board1_template):
    hint = read(FIXTURES / "board1_rev_c/pinmap.json")
    return plan(board1_placed, board1_board, BOARD1_MCU, board1_template, placed=True, hint=hint)


@pytest.fixture(scope="module")
def board1_first_pass(board1_placed, board1_board, board1_template):
    zones = schemas.load("zones", FIXTURES / "board1_rev_c/zones.json")
    hint = read(FIXTURES / "board1_rev_c/pinmap.json")
    return plan(board1_placed, board1_board, BOARD1_MCU, board1_template, placed=False, zones=zones, hint=hint)


def test_board1_every_face_changing_pin_has_a_legal_site(board1_placed, board1_board, board1_placed_plan):
    r = board1_placed_plan
    schemas.validate("pinmap", r.pinmap)
    schemas.validate("access", r.access)
    far = far_nets(board1_placed, BOARD1_MCU, board1_board)
    assert len(far) == BOARD1_FACE_CHANGING
    signals = {s["net"] for s in board1_board["mcu"][BOARD1_MCU]["signals"]}
    assert far <= signals
    by_net = {a["net"]: a for a in r.pinmap["parts"][BOARD1_MCU]["assignments"]}
    sites = {s["id"]: s for s in r.access["sites"]}
    for net in far:
        a = by_net[net]
        assert a["escape"] in sites, net
        s = sites[a["escape"]]
        pad = board1_placed["parts"][BOARD1_MCU]["pads"][s["serves"][0][1]]
        assert (s["net"], s["status"], s["frame"], pad["number"]) == (net, "assigned", BOARD1_MCU, a["pin"])
        assert s["stub"]["layer"] == pad["layers"][0]
    for net in signals - far:           # a signal that stays on its face: its lane (or a via that pays), laid
        a = by_net[net]
        if a["escape"] is None:         # its pad already touches copper of its net
            assert net in [k for k in r.stats["no_copper"]], net
            continue
        s = sites[a["escape"]]
        pad = board1_placed["parts"][BOARD1_MCU]["pads"][s["serves"][0][1]]
        # an open lane is room held free (reserved); a via or a join is copper the plan lays (assigned)
        held = S.is_lane(s) and len(s["serves"]) == 1
        assert (s["net"], s["status"], pad["number"]) == (net, "reserved" if held else "assigned", a["pin"])
        assert s["stub"]["layer"] == pad["layers"][0] and s["stub"]["points"][0] == pad["at"]
        if S.is_lane(s):
            assert s["stub"]["points"][-1] == s["at"]
    assert r.stats["lanes"] > 0
    entry = pin_access(board1_placed, board1_board, r)
    assert entry["status"] == "pass", entry["findings"]
    assert entry["metrics"]["pin_access_missing"] == 0
    assert entry["metrics"]["face_changing"] == BOARD1_FACE_CHANGING


def test_board1_pin_rules_hold(board1_board, board1_placed_plan):
    mcu = board1_board["mcu"][BOARD1_MCU]
    pin_file = S.load_pin_file(mcu["pin_file"])
    assert assert_pin_rules(pin_file, mcu, board1_placed_plan.pinmap["parts"][BOARD1_MCU]["assignments"]) > 0
    unused = board1_placed_plan.pinmap["parts"][BOARD1_MCU]["unused"]
    assert "30" in unused                    # the avoided pin stays free


def test_board1_plan_is_found_well_inside_the_solvers_limit(board1_placed_plan):
    """The planner's speed as the solver's own measure of work, not seconds (a busy machine stretches those)."""
    print("\nsolver work of board1's plan: %.3f" % board1_placed_plan.stats["solver_work"])
    assert board1_placed_plan.stats["solver_work"] < PLAN_WORK


def test_board1_first_pass_reserves_sites_before_placement(board1_placed, board1_board, board1_first_pass):
    """Before placement every way out is reserved: a via for each face-changing signal, a lane (or a via that pays)
    for each signal that stays, and the ground pin's join into the exposed pad."""
    r = board1_first_pass
    escapes = [s for s in r.access["sites"] if s["owner"] == "escape"]
    assert all(s["status"] == "reserved" and s["frame"] == BOARD1_MCU for s in escapes)
    vias = [s for s in escapes if not S.is_lane(s)]
    assert len(vias) == r.stats["sites"] >= BOARD1_FACE_CHANGING
    assert r.stats["lanes"] + r.stats["joins"] == len(escapes) - len(vias) > 0
    signals = {s["net"] for s in board1_board["mcu"][BOARD1_MCU]["signals"]}
    assert {s["net"] for s in escapes if s["net"] in signals} | set(r.stats["no_copper"]) == signals
    mcu = board1_board["mcu"][BOARD1_MCU]
    assert_pin_rules(S.load_pin_file(mcu["pin_file"]), mcu, r.pinmap["parts"][BOARD1_MCU]["assignments"])


def test_board1_second_pass_warm_started_from_the_first(board1_placed, board1_board, board1_template, board1_first_pass):
    r = plan(board1_placed, board1_board, BOARD1_MCU, board1_template, placed=True, hint=board1_first_pass.pinmap)
    assert pin_access(board1_placed, board1_board, r)["status"] == "pass"


def test_board1_second_pass_stays_close_to_the_first(board1_placed, board1_board, board1_template, board1_first_pass):
    """The second escape pass: a changed pin map sends islands back to placement. Told to stay close to the first pass,
    the second moves fewer signals than without, and reports exactly the ones it moved."""
    def pins(r):
        return {a["net"]: a["pin"] for a in r.pinmap["parts"][BOARD1_MCU]["assignments"]}

    def moved(r):
        return sorted(n for n, p in pins(r).items() if pins(board1_first_pass)[n] != p)

    free = plan(board1_placed, board1_board, BOARD1_MCU, board1_template, placed=True, hint=board1_first_pass.pinmap)
    kept = plan(board1_placed, board1_board, BOARD1_MCU, board1_template, placed=True, hint=board1_first_pass.pinmap,
                stay=board1_first_pass.pinmap)
    assert kept.stats["moved"] == moved(kept)
    assert kept.pinmap["parts"][BOARD1_MCU]["score"]["moved"] == len(moved(kept))
    assert len(moved(kept)) < len(moved(free)), (moved(kept), moved(free))
    assert pin_access(board1_placed, board1_board, kept)["status"] == "pass"


def test_board1_other_owners_sites_are_kept_and_avoided(board1_placed, board1_board, board1_template, board1_placed_plan):
    """A plane-access via standing on the best site of a planned escape: kept as it is, and the escape moves."""
    taken = next(s for s in board1_placed_plan.access["sites"] if s["owner"] == "escape")
    at, _ = S.site_on_board(board1_placed, taken)
    plane = {"id": "gnd1", "owner": "plane", "status": "assigned", "frame": "board", "at": at,
             "via_type": taken["via_type"], "net": "GND", "serves": [], "stub": None}
    access = {"schema": "pcbweave-access/1", "sites": [plane]}
    r = plan(board1_placed, board1_board, BOARD1_MCU, board1_template, placed=True, access=access,
             hint=board1_placed_plan.pinmap)
    assert r.access["sites"][0] == plane
    entry = pin_access(board1_placed, board1_board, r)
    assert entry["status"] == "pass", entry["findings"]


def with_preroutes(snapshot, preroutes):
    """The snapshot with pre-routed copper on it, locked (as the writer would put it)."""
    from pcbweave.schemas.technology import resolve
    snap = copy.deepcopy(snapshot)
    tech = resolve(snap["technology"])
    for t in preroutes["tracks"]:
        for a, b in zip(t["points"], t["points"][1:]):
            snap["tracks"].append({"net": t["net"], "layer": t["layer"], "width": t["width"], "start": a, "end": b,
                                   "locked": True})
    for v in preroutes["vias"]:
        vt = tech["via_types"][v["via_type"]]
        snap["vias"].append({"net": v["net"], "at": v["at"], "diameter": vt["diameter"], "drill": vt["drill"],
                             "layers": list(vt["layers"]), "via_type": v["via_type"], "locked": True})
    return snap


def test_board1_with_its_preroutes_and_other_vias(board1_placed, board1_board, board1_template):
    """The greedy fan-out's situation: board1's pre-routes and its 64 locked vias that serve other parts' pads (plane
    access and pre-routes; the Tag-Connect's 8 hand escapes give way to its own plan) stand on the board first.
    Every face-changing pin still gets a legal site."""
    pre = read(FIXTURES / "board1_rev_c/preroutes.json")
    others = [dict(s, owner="plane" if s["net"] == "GND" else "preroute")
              for s in read(FIXTURES / "board1_rev_c/access.json")["sites"]
              if not any(r in (BOARD1_MCU, TAG) for r, _ in s["serves"])]     # the hand escapes are replaced
    access = {"schema": "pcbweave-access/1", "sites": others}
    r = plan(board1_placed, board1_board, BOARD1_MCU, board1_template, placed=True, access=access, preroutes=pre,
             hint=read(FIXTURES / "board1_rev_c/pinmap.json"))
    print("\nsolver work of the plan beside the others' sites: %.3f" % r.stats["solver_work"])
    assert r.stats["solver_work"] < PLAN_WORK
    entry = pin_access(with_preroutes(board1_placed, pre), board1_board, r)
    assert entry["status"] == "pass", entry["findings"]
    assert entry["metrics"]["pin_access_missing"] == 0 and entry["metrics"]["face_changing"] == BOARD1_FACE_CHANGING


# ------------------------------------------------------------------------------------------------- QFN-16

@pytest.fixture(scope="module")
def qfn16_template(qfn16):
    return T.build(qfn16["parts"][QFN16], qfn16["technology"], "qfn16_test", "Default")


def test_qfn16_solved_to_proven_optimality(qfn16, qfn16_template):
    intent = qfn16_intent()
    r = plan(qfn16, intent, QFN16, qfn16_template, placed=True)
    assert r.status == "OPTIMAL"
    assert r.objective_mm == pytest.approx(r.bound_mm)
    assert r.pinmap["parts"][QFN16]["score"]["proven_optimal"] == 1.0
    mcu = intent["mcu"][QFN16]
    assert_pin_rules(S.load_pin_file(mcu["pin_file"]), mcu, r.pinmap["parts"][QFN16]["assignments"])
    far = far_nets(qfn16, QFN16, qfn16_intent())
    assert len(far) == 9
    sites = {x["id"]: x for x in r.access["sites"]}
    ways = {a["net"]: sites.get(a["escape"]) for a in r.pinmap["parts"][QFN16]["assignments"]}
    assert {n for n, x in ways.items() if x is not None and not S.is_lane(x)} == far   # nothing else pays for vias
    assert all(x is not None and S.is_lane(x) for n, x in ways.items() if n not in far)
    assert "16" not in r.pinmap["parts"][QFN16]["unused"]     # the fixed signal took the spare pin
    entry = pin_access(qfn16, intent, r)
    assert entry["status"] == "pass", entry["findings"]


def test_qfn16_no_room_names_the_signals(qfn16, qfn16_template):
    """A keep-out forbidding vias over the whole board: no plan exists, and the relaxation names every
    face-changing signal."""
    snap = copy.deepcopy(qfn16)
    snap["keepouts"].append({"name": "no vias", "layers": ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
                             "polygon": snap["outline"], "forbids": ["vias"], "part": None, "local": None})
    with pytest.raises(Infeasible):
        plan(snap, qfn16_intent(), QFN16, qfn16_template, placed=True)
    r = plan(snap, qfn16_intent(), QFN16, qfn16_template, placed=True, allow_missing=True)
    assert set(r.stats["missing"]) == far_nets(qfn16, QFN16, qfn16_intent())
    assert r.pinmap["parts"][QFN16]["score"]["missing"] == len(far_nets(qfn16, QFN16, qfn16_intent()))


def test_a_signal_not_on_the_board_is_named(qfn16, qfn16_template):
    intent = qfn16_intent()
    intent["mcu"][QFN16]["signals"].append({"net": "NOT_A_NET", "function": "gpio", "why": "test"})
    with pytest.raises(ValueError, match="NOT_A_NET"):
        plan(qfn16, intent, QFN16, qfn16_template, placed=True)


def test_a_forgotten_net_is_named(qfn16, qfn16_template):
    intent = qfn16_intent()
    intent["mcu"][QFN16]["signals"] = [s for s in intent["mcu"][QFN16]["signals"] if s["net"] != "C4"]
    with pytest.raises(ValueError, match=r"C4 \(pin 12\)"):
        plan(qfn16, intent, QFN16, qfn16_template, placed=True)


def test_template_must_fit_the_footprint(qfn16, board1_template):
    with pytest.raises(ValueError):
        plan(qfn16, qfn16_intent(), QFN16, board1_template, placed=True)


def test_before_placement_needs_the_floor_plan(qfn16, qfn16_template):
    with pytest.raises(ValueError):
        plan(qfn16, qfn16_intent(), QFN16, qfn16_template, placed=False)


def test_command_line_writes_valid_files(tmp_path, board1_template):
    from pcbweave.escape.__main__ import main
    out = tmp_path / "plan"
    snap = FIXTURES / "board1_placed/snapshot.json"
    assert main(["plan", "--snapshot", str(snap), "--board", str(BOARD1_INTENT), "--part", BOARD1_MCU, "--placed",
                 "-o", str(out)]) == 0
    schemas.load("pinmap", out / "pinmap.json")
    schemas.load("access", out / "access.json")
    assert json.loads((out / "access.json").read_text())["sites"][0]["template"]["name"] == board1_template["name"]

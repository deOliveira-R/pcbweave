"""The pin_access check, on board1 as routed at rev_c (the baseline) and on broken inputs."""
import copy

import pytest

from pcbweave import checks, snapshot as S

from .conftest import FIXTURES, BOARD1_MCU, read

BASELINE_MISSING = {"I_053", "A_005", "A_006", "S_113"}   # fixtures/README.md: no locked via serves these pins
# The Tag-Connect's pads (escape route tag_escapes, pins fixed) the hand layout gave no via of their own: pad 6's lane
# stopped at a corner where its serial line's track went on (the old `join`), pad 7's via is not migrated as serving it
BASELINE_TAG_MISSING = {"6", "7"}


@pytest.fixture(scope="module")
def rev_c():
    return S.load(FIXTURES / "board1_rev_c/snapshot.json")


@pytest.fixture(scope="module")
def decisions(board1_board):
    return {"pinmap": read(FIXTURES / "board1_rev_c/pinmap.json"), "access": read(FIXTURES / "board1_rev_c/access.json"),
            "board": board1_board}


def run(snapshot, decisions):
    e = checks.run_all(snapshot, decisions, only=["pin_access"])[0]
    assert e["status"] in ("pass", "fail"), e["summary"]
    return e


def test_baseline_names_the_four_pins_without_a_via(rev_c, decisions):
    e = run(rev_c, decisions)
    assert e["status"] == "fail"
    assert e["metrics"]["pin_access_missing"] == len(BASELINE_MISSING) + len(BASELINE_TAG_MISSING)
    assert e["metrics"]["face_changing"] == 15
    assert e["metrics"]["pin_rules_broken"] == 0
    no_site = [f["where"] for f in e["findings"] if f["code"] == "pin_access.no_site"]
    assert {w["net"] for w in no_site if w["part"] == BOARD1_MCU} == BASELINE_MISSING
    assert {w["pin"] for w in no_site if w["part"] == "J202"} == BASELINE_TAG_MISSING


def test_a_broken_pin_rule_fails(rev_c, decisions):
    d = copy.deepcopy(decisions)
    a = {x["net"]: x for x in d["pinmap"]["parts"][BOARD1_MCU]["assignments"]}
    a["A_005"]["pin"], a["S_116"]["pin"] = a["S_116"]["pin"], a["A_005"]["pin"]    # ADC signal onto a pin with no ADC
    e = run(rev_c, d)
    assert e["metrics"]["pin_rules_broken"] >= 2
    assert any(f["code"] == "pin_access.rule" and f["where"]["net"] == "A_005" for f in e["findings"])


def test_a_site_on_a_neighbours_pad_is_illegal(rev_c, decisions):
    """Move I_052's escape via onto the pad of the pin beside it: the site no longer counts."""
    d = copy.deepcopy(decisions)
    a = {x["net"]: x for x in d["pinmap"]["parts"][BOARD1_MCU]["assignments"]}
    site = next(s for s in d["access"]["sites"] if s["id"] == a["I_052"]["escape"])
    pads = rev_c["parts"][BOARD1_MCU]["pads"]
    neighbour = next(p for p in pads if p["number"] == str(int(a["I_052"]["pin"]) + 1))
    site["at"], site["stub"] = [neighbour["x"], neighbour["y"]], None
    e = run(rev_c, d)
    assert any(f["code"] == "pin_access.illegal_site" and f["where"]["net"] == "I_052" for f in e["findings"])
    assert e["metrics"]["pin_access_missing"] == len(BASELINE_MISSING) + len(BASELINE_TAG_MISSING) + 1


def dropped(entry):
    """The check could not run because the pin map cuts A_005 off its pin: no planned board exists to judge."""
    return entry["status"] == "error" and "no pin to A_005" in entry["summary"] and "lose its connection" in entry["summary"]


def test_a_net_left_out_of_the_pin_map_fails(rev_c, decisions):
    """The pin map drops A_005 (and the intent with it, so no other rule notices): the board's A_005 on its pin would
    lose its connection, so the pin map cannot be put on the board and the report says why."""
    d = copy.deepcopy(decisions)
    d["pinmap"]["parts"][BOARD1_MCU]["assignments"] = [a for a in d["pinmap"]["parts"][BOARD1_MCU]["assignments"]
                                                     if a["net"] != "A_005"]
    d["board"]["mcu"][BOARD1_MCU]["signals"] = [s for s in d["board"]["mcu"][BOARD1_MCU]["signals"] if s["net"] != "A_005"]
    assert dropped(checks.run_all(rev_c, d, only=["pin_access"])[0])


def test_without_board_toml_only_access_is_judged(rev_c, decisions):
    """A board with no intent (the held-out board): the access is still judged, the rules are said to be unchecked."""
    d = dict(decisions, board=None)
    e = run(rev_c, d)
    assert e["metrics"]["pin_access_missing"] == len(BASELINE_MISSING)
    assert e["metrics"]["pin_rules_broken"] is None
    assert any(f["code"] == "pin_access.rules_unchecked" for f in e["findings"])


def test_a_net_left_out_of_the_pin_map_fails_without_board_toml(rev_c, decisions):
    d = copy.deepcopy(dict(decisions, board=None))
    d["pinmap"]["parts"][BOARD1_MCU]["assignments"] = [a for a in d["pinmap"]["parts"][BOARD1_MCU]["assignments"]
                                                     if a["net"] != "A_005"]
    assert dropped(checks.run_all(rev_c, d, only=["pin_access"])[0])

"""The escape plan of a part whose pins are fixed (an escape route, no [mcu.<ref>]): board1's Tag-Connect J202, whose
board pad clearance closes its pad field to the router, takes every used pad out by its template's lane to a via."""
import copy

import pytest

from pcbweave import checks, schemas, templates
from pcbweave import snapshot as S
from pcbweave.escape import plan
from pcbweave.escape.planner import own_site

from .conftest import FIXTURES, BOARD1_MCU, read

TAG = "J202"
TAG_TEMPLATE = "tc2050_legged"
TAG_PADS = [str(n) for n in range(1, 11)]       # every contact pad of board1's Tag-Connect carries a net
TAG_GROUND_PADS = ["3", "5", "9"]               # one net on three pads: three ways out


@pytest.fixture(scope="module")
def tag_template():
    return templates.available()[TAG_TEMPLATE]


@pytest.fixture(scope="module")
def mcu_plan(board1_placed, board1_board, board1_template):
    return plan(board1_placed, board1_board, BOARD1_MCU, board1_template, placed=True,
                hint=read(FIXTURES / "board1_rev_c/pinmap.json"))


@pytest.fixture(scope="module")
def both(board1_placed, board1_board, tag_template, mcu_plan):
    """J202 planned after U201, on the board with U201's sites."""
    return plan(board1_placed, board1_board, TAG, tag_template, placed=True, access=mcu_plan.access)


def tag_sites(result):
    return [s for s in result.access["sites"] if own_site(s, TAG)]


def test_every_used_pad_leaves_by_its_own_via(board1_placed, both):
    assert both.pinmap is None
    sites = tag_sites(both)
    pads = board1_placed["parts"][TAG]["pads"]
    assert [s["id"] for s in sites] == ["%s.%s" % (TAG, n) for n in TAG_PADS]
    for s in sites:
        (ref, i), = s["serves"]
        assert ref == TAG and s["net"] == pads[i]["net"] and s["status"] == "assigned" and s["frame"] == TAG
        assert s["intent"] == "tag_escapes" and s["template"]["name"] == TAG_TEMPLATE
        assert s["stub"]["points"][0] == pads[i]["at"]          # the lane starts at its pad's centre
    ground = {s["id"]: s["net"] for s in sites if s["id"].split(".")[1] in TAG_GROUND_PADS}
    assert len(set(ground.values())) == 1 and len(ground) == len(TAG_GROUND_PADS)
    schemas.validate("access", both.access)


def test_the_other_parts_escape_sites_are_kept_both_ways(board1_placed, board1_board, board1_template, mcu_plan, both):
    """Each part's plan replaces only its own escape sites; the other part's stay as they were, as obstacles."""
    mcu_sites = [s for s in mcu_plan.access["sites"] if own_site(s, BOARD1_MCU)]
    assert [s for s in both.access["sites"] if own_site(s, BOARD1_MCU)] == mcu_sites
    again = plan(board1_placed, board1_board, BOARD1_MCU, board1_template, placed=True, access=both.access,
                 hint=mcu_plan.pinmap, stay=mcu_plan.pinmap)
    assert tag_sites(again) == tag_sites(both)
    assert len([s for s in again.access["sites"] if own_site(s, BOARD1_MCU)]) == len(mcu_sites)


def test_pin_access_judges_the_fixed_pads(board1_placed, board1_board, mcu_plan, both):
    def check(access):
        return checks.run_all(board1_placed, {"pinmap": mcu_plan.pinmap, "access": access, "board": board1_board},
                              only=["pin_access"])[0]
    entry = check(both.access)
    assert entry["status"] == "pass", entry["findings"]
    assert entry["metrics"]["pin_access_missing"] == 0
    # pad 6's lane cut short: its via no longer joins the pad; then no Tag-Connect site at all
    cut = copy.deepcopy(both.access)
    site = next(s for s in cut["sites"] if s["id"] == "%s.6" % TAG)
    site["stub"]["points"] = site["stub"]["points"][:2]
    entry = check(cut)
    assert entry["metrics"]["pin_access_missing"] == 1 and entry["metrics"]["sites_unjoined"] == 1
    assert any(f["code"] == "pin_access.no_site" and f["where"].get("pin") == "6" for f in entry["findings"])
    entry = check(mcu_plan.access)
    assert entry["metrics"]["pin_access_missing"] == len(TAG_PADS)


def test_before_placement_the_sites_are_reserved(board1_placed, board1_board, tag_template):
    zones = schemas.load("zones", FIXTURES / "board1_rev_c/zones.json")
    r = plan(board1_placed, board1_board, TAG, tag_template, placed=False, zones=zones)
    assert r.pinmap is None
    assert [s["status"] for s in tag_sites(r)] == ["reserved"] * len(TAG_PADS)


def test_the_route_pads_choose_which_pads_escape(board1_placed, board1_board, tag_template):
    board = copy.deepcopy(board1_board)
    route = next(r for r in board["routes"] if r["kind"] == "escape" and r["part"] == TAG)
    route["pads"] = ["6", "8"]
    r = plan(board1_placed, board, TAG, tag_template, placed=True)
    assert [s["id"] for s in tag_sites(r)] == ["%s.6" % TAG, "%s.8" % TAG]


def test_a_pad_no_template_option_reaches_is_named(board1_placed, board1_board, tag_template):
    template = copy.deepcopy(tag_template)
    del template["pins"]["6"]
    with pytest.raises(ValueError, match="pad 6 of %s has no way out in template" % TAG):
        plan(board1_placed, board1_board, TAG, template, placed=True)


def test_a_pad_takes_its_other_way_out_when_the_first_is_taken(board1_placed, board1_board, tag_template, both):
    """Pad 6's farther via stands on C218 in this placement: it takes the nearer one. Another net's via just beyond
    pad 5's nearer via site (clear of its lane, too close to its via): pad 5 takes its farther one."""
    sites = {s["id"]: s["template"]["site"] for s in tag_sites(both)}
    assert (sites["%s.5" % TAG], sites["%s.6" % TAG]) == ("v5a", "v6a")
    v5a = next(s["at"] for s in tag_template["sites"] if s["id"] == "v5a")
    at = S.to_board(board1_placed["parts"][TAG], [v5a[0], v5a[1] + BEYOND])
    other = {"id": "other", "owner": "plane", "status": "assigned", "frame": "board", "at": list(at),
             "via_type": "through_050", "net": "U_146", "serves": [], "stub": None}
    r = plan(board1_placed, board1_board, TAG, tag_template, placed=True,
             access={"schema": "pcbweave-access/1", "sites": [other]})
    assert next(s for s in tag_sites(r) if s["id"] == "%s.5" % TAG)["template"]["site"] == "v5b"


BEYOND = 0.5    # mm, outwards from pad 5's nearer via site: closer than via to via (0.65), farther than via to the
                # lane's track (0.475), for the Fine class with its 0.5 mm vias

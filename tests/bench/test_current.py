"""A board whose rules lie in the project file beside it (KiCad 6 and later), and copper that is not straight."""
import copy
import math

import pytest

from pcbweave.bench import current, rules
from pcbweave.schemas import technology as T

PROJECT = {
    "board": {"design_settings": {"rules": {"min_clearance": 0.15, "min_track_width": 0.12, "min_hole_to_hole": 0.0,
                                            "min_through_hole_diameter": 0.25, "min_copper_edge_clearance": 0.4}}},
    "net_settings": {"classes": [
        {"name": "Default", "clearance": 0.1, "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3},
        {"name": "Power", "clearance": 0.25, "track_width": 0.5, "nets": ["VCC"]}]}}
BOARD = """(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal) (4 "In1.Cu" power) (2 "B.Cu" signal))
  (segment (start 0 0) (end 3 4) (width 0.2) (layer "F.Cu") (net 2))
  (arc (start 1 0) (mid 0 1) (end -1 0) (width 0.2) (layer "F.Cu") (net 2))
  (gr_arc (start 1 0) (mid 0 1) (end -1 0) (stroke (width 0.2)))
)"""


def test_a_class_takes_from_the_default_what_it_does_not_state_and_never_less_than_the_boards_minimums():
    own = current.rules(PROJECT)
    assert own.classes["Default"] == {"clearance": 0.15, "track_width": 0.2, "via": (0.6, 0.3)}
    assert own.classes["Power"] == {"clearance": 0.25, "track_width": 0.5, "via": (0.6, 0.3)}
    wider = copy.deepcopy(PROJECT)
    wider["board"]["design_settings"]["rules"].update(min_track_width=0.3, min_via_diameter=0.7)
    found = current.rules(wider).classes
    assert [found[c]["track_width"] for c in ("Default", "Power")] == [0.3, 0.5]
    assert found["Default"]["via"] == (0.7, 0.3)


def test_a_length_is_the_whole_nanometres_kicad_keeps_however_the_file_writes_it():
    """A class as wide as the board's least track is not 3e-17 mm wider: its tracks would all count as too narrow."""
    written = copy.deepcopy(PROJECT)
    written["board"]["design_settings"]["rules"].update(min_track_width=0.19999999999999998, min_clearance=0.15000000000000002)
    own = current.rules(written)
    assert own.classes["Default"]["track_width"] == own.minimums["min_track_width"] == 0.2
    assert own.classes["Default"]["clearance"] == 0.15


def test_the_boards_own_minimums_stand_in_the_technology_and_a_minimum_of_0_is_the_bases():
    base = T.load_file(rules.BASE, T.PACKAGE_TECH_DIR)["rules"]
    r = rules.technology(current.rules(PROJECT), rules.copper_layers(BOARD))["rules"]
    assert (r["min_track_width"], r["min_drill"], r["copper_edge_clearance"]) == (0.12, 0.25, 0.4)
    assert r["router_edge_keepout"] == 0.4
    assert r["min_hole_to_hole"] == base["min_hole_to_hole"]


def test_the_layers_come_front_to_back_whatever_their_numbers():
    assert rules.copper_layers(BOARD) == ["F.Cu", "In1.Cu", "B.Cu"]


def test_an_arc_of_track_counts_with_its_length_and_a_drawn_one_does_not():
    assert rules.copper_totals(BOARD) == (pytest.approx(5 + math.pi), 0)


def test_reading_the_rules_leaves_the_project_as_it_was():
    before = copy.deepcopy(PROJECT)
    current.rules(PROJECT)
    assert PROJECT == before

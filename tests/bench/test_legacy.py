"""A KiCad 5 board file's own rules read as text, and the comparison with the reference."""
import pytest

from pcbweave.bench import beyond, legacy, prepare, rules
from pcbweave.schemas import technology as T

BOARD = """(kicad_pcb (version 4) (host pcbnew 5.1)
  (layers
    (0 F.Cu signal)
    (1 In1.Cu power)
    (31 B.Cu signal)
    (36 B.SilkS user))
  (setup (trace_min 0.15) (pad_to_mask_clearance 0.05))
  (net 0 "") (net 1 GND) (net 2 "Net-(R1-Pad1)")
  (net_class Default "the default"
    (clearance 0.18) (trace_width 0.2) (via_dia 0.6) (via_drill 0.3)
    (add_net "Net-(R1-Pad1)"))
  (net_class Power ""
    (clearance 0.25) (trace_width 0.5)
    (add_net GND))
  (segment (start 0 0) (end 3 4) (width 0.2) (layer F.Cu) (net 2))
  (segment (start 3 4) (end 3 10) (width 0.2) (layer F.Cu) (net 2))
  (via (at 3 10) (size 0.6) (drill 0.3) (layers F.Cu B.Cu) (net 2))
)"""


def technology(text, margins="board"):
    return rules.technology(legacy.rules(text), rules.copper_layers(text), margins)


def test_the_classes_and_their_nets_are_read():
    found, nets = legacy.classes(BOARD)
    assert found["Default"] == {"clearance": 0.18, "track_width": 0.2, "via": (0.6, 0.3)}
    assert nets == {"Default": ["Net-(R1-Pad1)"], "Power": ["GND"]}


def test_a_class_that_states_no_via_gets_the_old_default():
    found, _ = legacy.classes(BOARD)
    assert found["Power"]["via"] == (legacy.CLASS_VIA, legacy.CLASS_DRILL)


def test_the_copper_layers_come_front_to_back():
    assert rules.copper_layers(BOARD) == ["F.Cu", "In1.Cu", "B.Cu"]


def test_the_technology_is_the_boards_own_rules_on_the_base():
    tech = technology(BOARD)
    base = T.load_file(rules.BASE, T.PACKAGE_TECH_DIR)
    assert tech["name"] == rules.NAME
    assert tech["stackup"]["copper_layers"] == ["F.Cu", "In1.Cu", "B.Cu"]
    assert tech["classes"]["Default"]["via_type"] == "through_060_030"
    assert tech["via_types"]["through_060_030"]["layers"] == ["F.Cu", "B.Cu"]
    assert tech["rules"]["min_clearance"] == min(0.18, base["rules"]["min_clearance"])
    assert tech["rules"]["min_track_width"] == 0.15                 # the declared minimum, below the narrowest class
    assert tech["rules"]["router_slack"] == 0.0                     # the rule and nothing on top of it
    assert tech["rules"]["router_edge_keepout"] == tech["rules"]["copper_edge_clearance"]


def test_the_base_margins_can_be_kept():
    base = T.load_file(rules.BASE, T.PACKAGE_TECH_DIR)["rules"]
    kept = technology(BOARD, margins="base")["rules"]
    assert (kept["router_slack"], kept["router_edge_keepout"]) == (base["router_slack"], base["router_edge_keepout"])


def test_a_declared_minimum_above_the_narrowest_class_gives_way_to_the_class():
    assert technology(BOARD.replace("(trace_min 0.15)", "(trace_min 0.4)"))["rules"]["min_track_width"] == 0.2


def test_a_file_with_no_net_class_is_refused():
    with pytest.raises(ValueError):
        technology("(kicad_pcb (version 20240108))")


def test_the_project_lists_the_named_classes_nets():
    pro = legacy.project(BOARD, technology(BOARD), "ref.kicad_pro")
    assert pro["meta"]["filename"] == "ref.kicad_pro"
    assert {c["name"] for c in pro["net_settings"]["classes"]} == {"Default", "Power"}
    assert [p["pattern"] for p in pro["net_settings"]["netclass_patterns"]] == ["GND"]


def test_the_mask_opening_and_the_copper_totals():
    assert rules.mask_opening(BOARD) == 0.05
    assert rules.mask_opening("(kicad_pcb)") == 0.0
    assert rules.copper_totals(BOARD) == (11.0, 1)


def test_only_errors_beyond_the_references_own_count():
    assert beyond({"clearance": 3, "courtyards_overlap": 2, "shorting_items": 1}, {"clearance": 1, "courtyards_overlap": 2}) \
        == {"clearance": 2, "shorting_items": 1}


def test_a_refused_file_leaves_no_job_folder(tmp_path):
    board = tmp_path / "new_format.kicad_pcb"
    board.write_text("(kicad_pcb (version 20240108))")
    with pytest.raises(ValueError):
        prepare(board, tmp_path / "job")
    assert not (tmp_path / "job").exists()

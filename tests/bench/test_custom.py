"""A board's own rule file: which of its distances the technology takes."""
from pcbweave.bench import custom
from pcbweave.bench.rules import Rules

FILE = """(version 1)
# (rule "one that is off" (constraint hole_clearance (min 9mm)))
(rule "hole to track"
  (condition "A.isPlated() && B.Type == 'track' && A.Net != B.Net")
  (constraint hole_clearance (min 0.33mm)))
(rule "hole to via" (constraint hole_clearance (min 10mil)))
(rule "edge" (condition "A.Type == 'track'") (constraint edge_clearance (min 0.3mm)))
(rule "drill" (constraint hole_size (min 0.2mm) (max 6.3mm)))
(rule "legend" (layer "?.Silkscreen") (constraint edge_clearance (min 2mm)))
(rule "tracks" (layer outer) (condition "A.Type == 'track' && B.Type == A.Type") (constraint clearance (min 5mil)))
(rule "a pad that keeps more" (condition "A.memberOfFootprint('X1')") (constraint clearance (min 0.5mm)))
"""


def test_the_largest_distance_of_each_kind_is_taken_and_what_is_not_taken_is_named():
    found, left = custom.rules(FILE)
    assert found == {"min_hole_clearance": 0.33, "copper_edge_clearance": 0.3, "clearance": 0.127}
    assert left == ["a pad that keeps more"]


def test_a_rule_raises_a_minimum_and_never_lowers_it():
    own = Rules({"fine": {"clearance": 0.1}, "wide": {"clearance": 0.2}}, {"min_hole_clearance": 0.25, "copper_edge_clearance": 0.5})
    now = own.at_least(custom.rules(FILE)[0])
    assert now.minimums == {"min_hole_clearance": 0.33, "copper_edge_clearance": 0.5}
    assert {name: c["clearance"] for name, c in now.classes.items()} == {"fine": 0.127, "wide": 0.2}


def test_a_file_without_rules_asks_nothing():
    assert custom.rules("(version 1)\n") == ({}, [])

"""Adversarial tests for the contracts (snapshot, schemas, KiCad bridge): each one states what CONTRACTS.md promises
and fails while the code breaks that promise. Runs without KiCad, on the fixtures."""
import copy
import json
import pathlib
import sys
import textwrap

import pytest

from pcbweave import checks, schemas
from pcbweave import snapshot as S

ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures"


def read(path):
    return json.loads(pathlib.Path(path).read_text())


@pytest.fixture
def qfn():
    return read(FIXTURES / "synthetic/qfn16_lower_face.json")


def rejected(kind, doc):
    try:
        schemas.validate(kind, doc)
    except schemas.SchemaError:
        return True
    return False


def test_nets_must_list_exactly_the_pads_of_each_net(qfn):
    """CONTRACTS section 3: 'nets lists exactly the pads that carry each net'. One pad listed twice and another
    left out keeps the count equal, and the validator accepts it."""
    name = next(n for n, v in qfn["nets"].items() if len(v["pads"]) >= 2)
    qfn["nets"][name]["pads"][1] = qfn["nets"][name]["pads"][0]
    assert rejected("snapshot", qfn)


def test_via_type_must_match_the_via_span(qfn):
    """via_type is 'the technology's type of that size AND span'; a 0.6/0.3 via spanning F.Cu-In1.Cu typed
    through_060 (F.Cu-B.Cu) is accepted because only the size is compared."""
    net = next(iter(qfn["nets"]))
    qfn["vias"].append({"net": net, "at": [5.0, 5.0], "diameter": 0.6, "drill": 0.3, "layers": ["F.Cu", "In1.Cu"],
                        "via_type": "through_060", "locked": True})
    assert rejected("snapshot", qfn)


def test_smd_pad_copper_is_on_its_parts_face(qfn):
    """move_part swaps F.Cu/B.Cu on a face change, so every reader trusts that an SMD pad of a B part is on B.Cu.
    A B-face part with an SMD pad on F.Cu is accepted."""
    ref, part = next((r, p) for r, p in qfn["parts"].items() if p["face"] == "B")
    pad = next(q for q in part["pads"] if q["kind"] == "smd")
    pad["layers"] = ["F.Cu"]
    assert rejected("snapshot", qfn)


def test_locked_blind_via_does_not_serve_a_pad_on_a_layer_it_does_not_reach(qfn):
    """locked_copper() decides which pads a locked via serves by position and net only (pads_at(..., layer=None)).
    A blind F.Cu-In1.Cu via inside a B.Cu pad is migrated as serving that pad."""
    qfn["technology"] = {"base": "baseline_4layer", "options": ["blind_f_in1"]}
    ref, part = next((r, p) for r, p in qfn["parts"].items() if p["face"] == "B")
    i, pad = next((i, q) for i, q in enumerate(part["pads"]) if q["net"] and q["layers"] == ["B.Cu"])
    qfn["vias"].append({"net": pad["net"], "at": [pad["x"], pad["y"]], "diameter": 0.3, "drill": 0.1,
                        "layers": ["F.Cu", "In1.Cu"], "via_type": "blind_f_in1", "locked": True})
    access, pre = S.locked_copper(qfn)
    served = [s for site in access["sites"] for s in site["serves"]]
    assert [ref, i] not in served


def test_a_face_change_without_a_new_position_is_not_silently_dropped(qfn):
    """apply_placement(snapshot, placement, faces=...) applies faces only to parts named in placement: a face for
    any other part is ignored without a word (write.py's --faces behaves the same)."""
    ref, part = next((r, p) for r, p in qfn["parts"].items() if p["face"] == "B")
    out = S.apply_placement(qfn, {}, faces={ref: "F"})
    assert out["parts"][ref]["face"] == "F", "the face change asked for was dropped silently"


def test_a_broken_check_module_does_not_stop_the_report(tmp_path, monkeypatch, qfn):
    """CONTRACTS section 8: a check that fails is reported 'error' and 'neither stops the report'. A check module
    that fails to import (one builder's syntax error) makes discover() raise and run_all() returns nothing."""
    (tmp_path / "zz_review_ok.py").write_text(textwrap.dedent("""
        OWNER = "T"
        NEEDS = ()
        def run(snapshot, decisions):
            return {"status": "pass", "summary": "", "metrics": {}, "findings": []}
    """))
    (tmp_path / "zz_review_broken.py").write_text("OWNER = 'T'\ndef broken(:\n")
    monkeypatch.setattr(checks, "__path__", list(checks.__path__) + [str(tmp_path)])
    try:
        entries = checks.run_all(qfn, {})
        by = {e["check"]: e for e in entries}
        assert by["zz_review_ok"]["status"] == "pass"
        assert by["zz_review_broken"]["status"] == "error"
    finally:
        for n in ("zz_review_ok", "zz_review_broken"):
            sys.modules.pop("pcbweave.checks." + n, None)


def test_footprint_rule_areas_are_exported():
    """The snapshot has 'keep-outs per layer with what each forbids'. board1's J202 footprint carries a rule area
    (B.Cu, no vias, no footprints, no fills, 1.27 x 5.08 mm, seen with pcbnew FOOTPRINT.Zones()); export.py reads
    only board-level zones, so no keep-out of the snapshot lies on J202."""
    s = read(FIXTURES / "board1_rev_c/snapshot.json")
    j = s["parts"]["J202"]
    cy = S.courtyard(j)
    on_part = [k for k in s["keepouts"] if "vias" in k["forbids"] and "B.Cu" in k["layers"]
               and "footprints" in k["forbids"] and any(S.inside(p, cy) for p in k["polygon"])]
    assert on_part, "J202's own keep-out is missing from the snapshot"


def test_canonical_form_makes_equal_shapes_compare_equal():
    """CONTRACTS section 1: canonical form 'so equal shapes compare equal'. The same rectangle with KiCad's 1 nm
    rounding noise (as exported after a non-quarter-turn rotation) starts at a different vertex."""
    a = [[-2.295, -1.145], [2.295, -1.145], [2.295, 1.145], [-2.295, 1.145]]
    b = [[-2.295002, 1.145], [-2.295, -1.145001], [2.295, -1.145], [2.294999, 1.145001]]
    ca, cb = S.canonical(a), S.canonical(b)
    assert all(abs(p[0] - q[0]) < 1e-5 and abs(p[1] - q[1]) < 1e-5 for p, q in zip(ca, cb))

"""Every format: its fixtures validate, and a broken copy of each is rejected for the right reason."""
import copy
import json
import pathlib

import pytest

from pcbweave import schemas
from pcbweave.schemas import technology as TECH

from .conftest import FIXTURES, REAL_SNAPSHOTS, SYNTHETIC_SNAPSHOTS, read

TECH_FILES = ["baseline_4layer", "small_via_050", "via_in_pad", "blind_f_in1"]
DECISIONS = [("placement", "board1_rev_c/placement.json"), ("access", "board1_rev_c/access.json"),
             ("preroutes", "board1_rev_c/preroutes.json"), ("pinmap", "board1_rev_c/pinmap.json"),
             ("zones", "board1_rev_c/zones.json"), ("zones", "synthetic/overfull_zone.zones.json"),
             ("fanout", "synthetic/qfn16.fanout.json"), ("prices", "synthetic/prices.json"),
             ("report", "synthetic/report.json")]


@pytest.mark.parametrize("name", REAL_SNAPSHOTS)
def test_real_snapshot_validates(name):
    schemas.load("snapshot", FIXTURES / name / "snapshot.json")


@pytest.mark.parametrize("name", SYNTHETIC_SNAPSHOTS)
def test_synthetic_snapshot_validates(name):
    schemas.load("snapshot", FIXTURES / "synthetic" / (name + ".json"))


@pytest.mark.parametrize("kind,path", DECISIONS)
def test_decision_file_validates(kind, path):
    schemas.load(kind, FIXTURES / path)


@pytest.mark.parametrize("name", TECH_FILES)
def test_technology_file_validates(name):
    schemas.validate("technology", TECH.load_file(name))


@pytest.mark.parametrize("options", [[], ["small_via_050"], ["via_in_pad"], ["blind_f_in1"],
                                     ["small_via_050", "via_in_pad", "blind_f_in1"]])
def test_technology_resolves(options):
    t = TECH.resolve({"base": "baseline_4layer", "options": options})
    schemas.validate("technology", t)
    assert t["name"] == "+".join(["baseline_4layer"] + options)


def test_baseline_offers_only_the_060_via():
    assert set(TECH.resolve("baseline_4layer")["via_types"]) == {"through_060"}


def test_via_type_match():
    t = TECH.resolve("baseline_4layer,small_via_050,via_in_pad")
    assert TECH.via_type_for(t, 0.6, 0.3, ["F.Cu", "B.Cu"]) == "through_060"      # the plain type before the in-pad one
    assert TECH.via_type_for(t, 0.5, 0.25, ["F.Cu", "B.Cu"]) == "through_050"
    assert TECH.via_type_for(t, 0.45, 0.2, ["F.Cu", "B.Cu"]) is None


def rejects(kind, doc, words):
    with pytest.raises(schemas.SchemaError) as e:
        schemas.validate(kind, doc)
    assert words in str(e.value), str(e.value)


def mutate(doc, fn):
    d = copy.deepcopy(doc)
    fn(d)
    return d


SYN = read(FIXTURES / "synthetic/qfn16_lower_face.json")
WALL = read(FIXTURES / "synthetic/locked_wall.json")


@pytest.mark.parametrize("fn,words", [
    (lambda d: d["parts"]["U1"]["pads"][0].update(x=d["parts"]["U1"]["pads"][0]["x"] + 0.01), "is not the frame rule's"),
    (lambda d: d["parts"]["U1"].update(rotation=360.0), "rotation"),
    (lambda d: d["parts"]["U1"].update(face="top"), "face"),
    (lambda d: d["nets"]["A1"]["pads"].append(["U1", 2]), "lists pads"),
    (lambda d: d["nets"]["A1"].update({"class": "Wide"}), "class Wide is not in the technology"),
    (lambda d: d.update(plane_nets=[]), "plane_nets"),
    (lambda d: d["parts"]["U1"]["pads"][0].update(layers=["Top"]), "layers"),
    (lambda d: d.update(technology={"base": "baseline_4layer", "options": ["no_such_option"]}), "technology"),
    (lambda d: d.pop("vias"), "'vias' is a required property"),
    (lambda d: d["parts"]["U1"]["courtyard"].reverse(), "courtyard not in canonical form"),
    (lambda d: d["parts"]["U1"]["pads"][0].update(outline=[[x + 0.3, y] for x, y in d["parts"]["U1"]["pads"][0]["outline"]]),
     "the middle of its copper is"),
])
def test_snapshot_rejects(fn, words):
    rejects("snapshot", mutate(SYN, fn), words)


def test_snapshot_rejects_unknown_via_type():
    d = mutate(WALL, lambda d: d["vias"].append({"net": "SIG", "at": [1.0, 1.0], "diameter": 0.5, "drill": 0.25,
                                                 "layers": ["F.Cu", "B.Cu"], "via_type": "through_050", "locked": True}))
    rejects("snapshot", d, "via_type through_050 does not match")


def test_technology_needs_an_origin_for_every_value():
    t = TECH.load_file("baseline_4layer")
    rejects("technology", mutate(t, lambda d: d["origins"].pop("rules.min_clearance")), "rules.min_clearance has no origin")
    rejects("technology", mutate(t, lambda d: d["classes"]["Default"].update(via_type="missing")), "is not offered")


@pytest.mark.parametrize("kind,path,fn,words", [
    ("placement", "board1_rev_c/placement.json", lambda d: d.update(U201=[1.0, 2.0]), "U201"),
    ("access", "board1_rev_c/access.json", lambda d: d["sites"][0].update(net=None), "assigned without a net"),
    ("access", "board1_rev_c/access.json", lambda d: d["sites"][0].update(status="maybe"), "status"),
    ("preroutes", "board1_rev_c/preroutes.json", lambda d: d["tracks"][0].update(points=[[0.0, 0.0]]), "points"),
    ("pinmap", "board1_rev_c/pinmap.json", lambda d: d["parts"]["U201"]["assignments"][1].update(
        pin=d["parts"]["U201"]["assignments"][0]["pin"]), "a pin carries two nets"),
    ("zones", "board1_rev_c/zones.json", lambda d: d["zones"][1].update(islands=d["zones"][0]["islands"]), "is in zones"),
    ("fanout", "synthetic/qfn16.fanout.json", lambda d: d["pins"]["1"][0].update(site="nowhere"), "unknown site"),
    ("prices", "synthetic/prices.json", lambda d: d["layers"]["F.Cu"]["price"].pop(), "is not 40 rows of 40"),
    ("prices", "synthetic/prices.json", lambda d: d["layers"]["F.Cu"]["price"][0].__setitem__(0, -1.0), "negative"),
    ("report", "synthetic/report.json", lambda d: d["checks"][0].update(status="pass"), "passes with an error finding"),
    ("report", "synthetic/report.json", lambda d: d["checks"][0]["findings"][0].update(code="Bad Code"), "code"),
])
def test_decision_file_rejects(kind, path, fn, words):
    rejects(kind, mutate(read(FIXTURES / path), fn), words)


def test_every_kind_has_a_schema_file():
    for kind in schemas.KINDS:
        s = schemas.schema(kind)
        assert s["$id"] == "urn:pcbweave:" + kind

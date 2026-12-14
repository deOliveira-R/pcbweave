"""Helpers for the finish tests: the synthetic boards with copper added by hand."""
import copy
import json
import pathlib

import pytest

from pcbweave.schemas import technology as T

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
FIXTURES = ROOT / "fixtures"
TECH = T.resolve({"base": "baseline_4layer", "options": []})


def read(path):
    return json.loads(pathlib.Path(path).read_text())


@pytest.fixture
def qfn():
    return copy.deepcopy(read(FIXTURES / "synthetic/qfn16_lower_face.json"))


@pytest.fixture
def plane_pads():
    return copy.deepcopy(read(FIXTURES / "synthetic/plane_pads.json"))


def track(snap, net, layer, a, b, width=0.2, locked=False):
    snap["tracks"].append({"net": net, "layer": layer, "width": width, "start": list(a), "end": list(b),
                           "locked": locked})
    return len(snap["tracks"]) - 1


def via(snap, net, at, via_type="through_060", locked=False):
    t = TECH["via_types"][via_type]
    snap["vias"].append({"net": net, "at": list(at), "diameter": t["diameter"], "drill": t["drill"],
                         "layers": list(t["layers"]), "via_type": via_type, "locked": locked})
    return len(snap["vias"]) - 1


def pad_at(snap, ref, number):
    q = next(q for q in snap["parts"][ref]["pads"] if q["number"] == number)
    return (q["x"], q["y"])

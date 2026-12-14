"""Helpers for the placement tests: the synthetic snapshots, a small board intent for them, and quick settings."""
import copy
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
SYNTHETIC = ROOT / "fixtures" / "synthetic"
# The synthetic boards have no board.toml: these [placement] values are board1's (fixtures/board1/board.toml,
# where each has its origin), with no external parts.
INTENT = {"placement": {"grid": 0.25, "gap": 0.4, "edge_margin": 0.5, "zone_margin": 0.1, "external_net_weight": 4.0,
                        "external_parts": [], "spring_weight": 2.0, "preroute_clearance": 0.2, "target_fill": 0.5}}
# a short annealing schedule for the small boards (the full one, congestion.RECIPE, is for real islands)
QUICK = dict(start="springs", island=1.0, accept0=0.4, bands=0.0, temps=40, per_part=20)


def read(name):
    return json.loads((SYNTHETIC / name).read_text())


def intent(**extra):
    b = copy.deepcopy(INTENT)
    b.update(extra)
    return b


@pytest.fixture
def qfn16():
    return read("qfn16_lower_face.json")


@pytest.fixture
def template():
    return read("qfn16.fanout.json")


def reserved_access(snapshot, template, frame="U1", net=None):
    """access.json holding every site of the template as reserved for the part `frame`, in its frame."""
    sites = [{"id": "%s.%s" % (frame, s["id"]), "owner": "escape", "status": "reserved", "frame": frame,
              "at": s["at"], "via_type": s["via_type"], "net": net, "serves": [], "stub": None}
             for s in template["sites"]]
    return {"schema": "pcbweave-access/1", "technology": snapshot["technology"], "sites": sites}

"""Fan-out templates (schema pcbweave-fanout/1): candidate via sites around a package and each pin's way to them, in
the footprint's library frame. One JSON file per template in this directory, named <template name>.json; the escape
planner (pcbweave.escape) writes them. Format: docs/CONTRACTS.md, "Fan-out template".
"""
from __future__ import annotations

import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent


def load(path):
    """One template file, validated."""
    from ..schemas import validate
    with open(path) as f:
        return validate("fanout", json.load(f))


def available(directory=HERE):
    """{name: template} for every template file in the directory."""
    return {t["name"]: t for t in (load(p) for p in sorted(pathlib.Path(directory).glob("*.json")))}


def for_footprint(footprint, technology, directory=HERE):
    """Templates that fit this footprint (library name) and use only via types the technology offers (a resolved
    technology, pcbweave.schemas.technology.resolve)."""
    offered = set(technology["via_types"])
    return [t for t in available(directory).values() if footprint in t["footprints"] and set(t["via_types"]) <= offered]

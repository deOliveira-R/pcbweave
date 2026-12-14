"""The KiCad side: export.py (board -> snapshot), write.py (decisions -> a copy of the board), strip.py (remove one
kind of copper from a copy). Those three run in KiCad's Python 3.9; the functions here run them from the package's
Python as subprocesses. KiCad's interpreter: pcbweave.snapshot.KICAD_PYTHON (environment PCBWEAVE_KICAD_PYTHON).
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
NOISE = ("swig/python detected a memory leak",)     # KiCad's bindings print this at exit after a Remove(); harmless


def available():
    """True if KiCad's Python is installed (tests that need pcbnew skip otherwise)."""
    from ..snapshot import KICAD_PYTHON
    return os.path.exists(KICAD_PYTHON)


def run(script, *args):
    """Run a script in KiCad's Python (a name in this directory, or a path); return its last output line."""
    from ..snapshot import KICAD_PYTHON
    r = subprocess.run([KICAD_PYTHON, str(HERE / script), *map(str, args)], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("%s failed:\n%s%s" % (script, r.stdout[-2000:], r.stderr[-3000:]))
    lines = [l for l in r.stdout.splitlines() if l.strip() and not l.startswith(NOISE)]
    return lines[-1] if lines else ""


def write(src, dst, technology, placement=None, faces=None, access=None, preroutes=None, stages=None, pinmap=None):
    """Decision files (dicts) -> a new board at dst. faces: a snapshot dict whose parts' faces apply. stages: the
    pre-route zone stages to write (default: write.py's plane and route). pinmap: the mapped parts' pads take its
    nets."""
    with tempfile.TemporaryDirectory() as tmp:
        args = [src, dst, "--technology", technology] + (["--stages", ",".join(stages)] if stages else [])
        for flag, doc in (("--pinmap", pinmap), ("--placement", placement), ("--faces", faces), ("--access", access),
                          ("--preroutes", preroutes)):
            if doc is not None:
                path = pathlib.Path(tmp) / (flag[2:] + ".json")
                path.write_text(json.dumps(doc))
                args += [flag, path]
        return run("write.py", *args)


def strip(src, dst, kind):
    """A copy of src without one kind of item: tracks, unlocked, pours or rule_areas."""
    return run("strip.py", src, dst, kind)


def create(board, dst):
    """A new, empty board at dst from a loaded board.toml: its netlist's parts and nets, outline, mechanical
    keep-outs and project rules (recipe.py, create.py). No copper, no zones."""
    from .recipe import recipe
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "recipe.json"
        path.write_text(json.dumps(recipe(board)))
        return json.loads(run("create.py", path, dst))

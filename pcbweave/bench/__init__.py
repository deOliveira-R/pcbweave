"""A board someone routed, made into a routing job, routed again by our router and judged by KiCad beside the
designer's own routing. Command line: __main__.py.

A job is a folder, and each step adds to it:

  prepare   ref.kicad_pcb (.kicad_pro, .kicad_dru)   the reference: the designer's board in today's KiCad format
            ref.json                                 KiCad's check of the reference
            tech/bench.json                          the board's own rules as a technology file
            bare.kicad_pcb, bare.snapshot.json       the board without tracks and vias, and its snapshot
            job.json                                 what the preparation measured
  route     out.json, route.log                      the router's copper, and what it said
  judge     routed.kicad_pcb, routed.json            that copper on the bare board, and KiCad's check of it
            verdict.json                             the comparison

prepare and judge need KiCad. route needs only bare.snapshot.json, tech/bench.json and job.json, so a job folder
can be routed on a machine without KiCad. Nothing is overwritten: a step refuses to run where its output exists.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys

from .. import kicad
from ..campaign import settings
from ..campaign.run import DRC_SEVERITIES, drc_counts
from . import current, custom, legacy, rules

HERE = pathlib.Path(__file__).resolve().parent
TECH_ENV = "PCBWEAVE_TECH_DIR"          # where a step looks technology files up (pcbweave.schemas.technology)
PROJECT, CUSTOM_RULES = ".kicad_pro", ".kicad_dru"      # what KiCad reads beside a board of the same name
REFILL = "--refill-zones"               # KiCad fills every zone before it checks: the fills follow the copper judged


def _fresh(path):
    if path.exists():
        raise FileExistsError("%s exists: a job is never overwritten" % path)
    return path


def _step(job, *argv, log=None):
    """One step of the tool run as a program, with the job's own technology folder."""
    env = dict(os.environ, **{TECH_ENV: str(job / "tech")})
    cmd = [sys.executable, "-u", "-m", "pcbweave", *map(str, argv)]
    if log is None:
        return subprocess.run(cmd, env=env, capture_output=True, text=True)
    with open(log, "w") as f:
        return subprocess.run(cmd, env=env, stdout=f, stderr=subprocess.STDOUT, text=True)


def check(board, out):
    """KiCad's check of a board, its zones filled first: the counts by kind, written in full to `out`."""
    subprocess.run([settings.KICAD_CLI, "pcb", "drc", "--format", "json", *DRC_SEVERITIES, REFILL, "-o", str(out),
                    str(board)], capture_output=True, text=True, check=True)
    return drc_counts(json.loads(pathlib.Path(out).read_text()))


def prepare(reference, job, margins="board"):
    """A routed board file -> a new job folder. Its rules are read from the project file (.kicad_pro) beside it, or,
    without one, from the board file itself (KiCad 5 format: it carries its net classes). Returns job.json's content:
    the reference's check and copper, and the mask opening of its pads."""
    reference, job = pathlib.Path(reference), _fresh(pathlib.Path(job))
    text = reference.read_text(errors="replace")
    beside = {s: reference.with_suffix(s) for s in (PROJECT, CUSTOM_RULES) if reference.with_suffix(s).exists()}
    project = json.loads(beside[PROJECT].read_text()) if PROJECT in beside else None
    # (a file whose rules cannot be read is refused here, before any folder is made)
    own = current.rules(project) if project else legacy.rules(text)
    asked, not_taken = custom.rules(beside[CUSTOM_RULES].read_text()) if CUSTOM_RULES in beside else ({}, [])
    own = own.at_least(asked)
    tech = rules.technology(own, rules.copper_layers(text), margins)
    job.mkdir(parents=True)
    ref, bare = job / "ref.kicad_pcb", job / "bare.kicad_pcb"
    shutil.copyfile(reference, ref)
    subprocess.run([settings.KICAD_CLI, "pcb", "upgrade", str(ref)], capture_output=True, text=True, check=True)
    renamed = int(kicad.run(HERE / "kicad_refs.py", ref).rsplit(" ", 1)[1])
    (job / "tech").mkdir()
    (job / "tech" / (rules.NAME + ".json")).write_text(json.dumps(tech, indent=1))
    if project is None:
        project = legacy.project(text, tech, ref.with_suffix(PROJECT).name)
    ref.with_suffix(PROJECT).write_text(json.dumps(project, indent=2) + "\n")
    ref.with_suffix(CUSTOM_RULES).write_text(beside[CUSTOM_RULES].read_text() if CUSTOM_RULES in beside else "(version 1)\n")
    reference_check = check(ref, job / "ref.json")
    kicad.strip(ref, bare, "tracks")
    made = _step(job, "snapshot", "export", bare, "-o", job / "bare.snapshot.json", "--technology", rules.NAME,
                 "--source", bare.name)           # the job folder names nothing outside itself: it can be moved
    if made.returncode:
        raise RuntimeError("the bare board gives no snapshot:\n%s%s" % (made.stdout[-2000:], made.stderr[-3000:]))
    length, vias = rules.copper_totals(text)
    doc = {"reference": {"check": reference_check, "track_length": round(length, 1), "vias": vias},
           "references_renamed": renamed, "margins": margins,
           "mask_opening": rules.mask_opening(bare.read_text(errors="replace")),
           "min_track_width": tech["rules"]["min_track_width"], "custom_rules_not_taken": not_taken}
    (job / "job.json").write_text(json.dumps(doc, indent=1) + "\n")
    return doc


def route(job, mask=False, watch=False, order=None, improve=None, tries=None):
    """The job's bare snapshot routed whole: out.json and route.log. mask: other nets' copper also keeps out of
    every pad's solder-mask opening where that is wider than the clearance (KiCad's solder_mask_bridge check).
    watch: the run's records too, trace.jsonl and ledger.jsonl (`topo.watch`). order: a seed for the order the
    connections are taken in (`topo.weave.Order`). improve, tries: the one move for so many seconds or tries
    (`topo.route`).
    Returns the router's exit code: 0 when every connection closed."""
    job = pathlib.Path(job)
    out = _fresh(job / "out.json")
    more = ["--trace", _fresh(job / "trace.jsonl"), "--ledger", _fresh(job / "ledger.jsonl")] if watch else []
    for option, value in (("--order", order), ("--improve", improve), ("--tries", tries)):
        more += [option, value] if value is not None else []
    if mask:
        opening = json.loads((job / "job.json").read_text())["mask_opening"]
        more += ["--pad-clearance", opening] if opening > 0 else []
    return _step(job, "route", job / "bare.snapshot.json", "-o", out, *more, log=_fresh(job / "route.log")).returncode


def judge(job):
    """The routed copper on the bare board, checked by KiCad and set beside the reference. Returns verdict.json's
    content: the routed board's check, and its errors beyond the reference's own, by kind."""
    job = pathlib.Path(job)
    routed = _fresh(job / "routed.kicad_pcb")
    kicad.run(HERE / "kicad_copper.py", job / "bare.kicad_pcb", routed, job / "out.json")
    found = check(routed, job / "routed.json")
    reference = json.loads((job / "job.json").read_text())["reference"]["check"]
    out = json.loads((job / "out.json").read_text())
    doc = {"check": found, "beyond_reference": beyond(found["errors"], reference["errors"]),
           "closed": sum(out["closed"].values()), "open": sum(len(v) for v in out["open"].values()),
           "track_length": round(sum(((t["end"][0] - t["start"][0]) ** 2 + (t["end"][1] - t["start"][1]) ** 2) ** 0.5
                                     for t in out["tracks"]), 1), "vias": len(out["vias"])}
    (job / "verdict.json").write_text(json.dumps(doc, indent=1) + "\n")
    return doc


def beyond(errors, reference):
    """{kind: how many more errors than the reference has}, for the kinds with more."""
    return {k: n - reference.get(k, 0) for k, n in sorted(errors.items()) if n > reference.get(k, 0)}

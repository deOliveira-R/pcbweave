"""The flow: the method's steps in order, from a board's intent to a board ready for the router.

The steps are ordered so that each hands the next a problem with slack. This module
is that order and nothing more: each step reads the planned board (the base snapshot with every decision taken so
far applied, pcbweave.snapshot.planned) and writes its own decision files (docs/CONTRACTS.md section 7).

    floorplan   zones sized from need and arranged                                -> zones.json
    reserve     the intents between fixed parts, derived before anything is
                placed: their tracks are pre-routes from here on, their via sites
                are held so placement keeps both faces clear of them              -> preroutes.json, access.json
    escape      pin assignment and escape sites, towards the zones and around
                those pre-routes                                                  -> pinmap.json, access.json
    place       each zone placed, sites kept clear, congestion priced; a zone
                that cannot hold its parts sends the floor plan a lower target
                fill and everything is placed again (REPLAN_ROUNDS)               -> placement.json, zones.json
    preroute    routing intents as locked copper: the critical nets choose first  -> preroutes.json, access.json
    settle      the escape plan again, towards the placed pads and around the
                pre-routes; if a signal changes pin, the zones it touches are
                placed again and the pre-routes derived again (SETTLE_ROUNDS)     -> pinmap.json, access.json
    plane       a via for every pad of a plane net                                -> access.json
    oracle      the global router's verdict and its congestion prices             -> oracle.json, prices.json
    report      every check on the planned board                                  -> report.json, report.md

A work directory holds the base snapshot, every decision file, notes/ (what steps measured on the way) and flow.json: one record per step run (status, seconds,
a one-line summary, its problems). A step never edits another step's decision; feedback travels as data (a lowered
target fill, prices) to the step that owns the decision.

**Given decisions.** A decision file can be handed to the flow instead of being computed (`given={"placement":
"hand/placement.json"}`): a step whose every output is given does not run. That is how one step at a time is
switched from a hand layout to the method, and how a board with a hand placement is
planned. A given access.json should hold only the sites of the steps that do not run.
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
import time

from .. import schemas
from .. import snapshot as S

# Rounds of "escape plan again, then place the touched zones again" (the settle step: at most 2).
SETTLE_ROUNDS = 2
# Times the floor plan is planned again with the target fills placement handed back (feedback:
# "an island that never fits gets a lower target fill"). Chosen: the second plan already has the measured need.
REPLAN_ROUNDS = 2
# The decision kinds a work directory can hold, in the order the steps first write them.
KINDS = ("zones", "pinmap", "access", "placement", "preroutes", "prices", "oracle")
FLOW_LOG = "flow.json"
NOTES = "notes"


class StepFailed(Exception):
    """A step could not produce its decision at all (as opposed to producing one with problems, which is recorded
    and reported, and judged by the report and the campaign)."""


@dataclasses.dataclass
class Flow:
    """One board on its way through the steps. base: the snapshot with parts and nets but no decision applied (every
    part already on its island's face: pcbweave.kicad.create builds such a board); board: the loaded board.toml;
    work: the directory of its decision files."""
    base: dict
    board: dict
    work: pathlib.Path
    decisions: dict = dataclasses.field(default_factory=dict)
    given: frozenset = frozenset()
    log: list = dataclasses.field(default_factory=list)
    memo: dict = dataclasses.field(default_factory=dict)      # what a step derived once and may need again
    draw: int = 0     # which draw of the plan: placement anneals from other seeds (same problem, another placement)

    def planned(self, *without):
        """The base snapshot with the decisions so far applied, less the kinds named."""
        return S.planned(self.base, **{k: self.decisions.get(k) for k in S.PLANNED_KINDS if k not in without})

    def get(self, kind):
        return self.decisions.get(kind)

    def put(self, kind, doc):
        """Record a step's decision and save it. A given decision is never overwritten, except access.json, which
        several steps share (each replaces only its own sites)."""
        if kind in self.given and kind != "access":
            return
        schemas.validate(kind, doc)
        self.decisions[kind] = doc
        self.save(kind)

    def save(self, kind):
        with open(self.work / (kind + ".json"), "w") as f:
            json.dump(self.decisions[kind], f, indent=1)
            f.write("\n")

    def forget(self, standing, coming):
        """Void what only the steps still to come write, so a plan taken up at a later step stands where a plan run
        in one go stood there: the decision kinds no earlier step writes, and the access sites of owners no earlier
        step writes. (Two resumed plans stopped in the settle step with "no way out" for an MCU signal: the plane's
        vias of their earlier run stood in the way, and the plane step read the earlier run's prices.)
        standing: the steps whose work stands (the earlier ones, and those that do not run because their outputs
        are given); coming: the steps that will run. A given decision is kept."""
        kept_kinds = {k for s in standing for k in s.writes} | self.given
        kept_sites = {o for s in standing for o in s.sites}
        void_sites = {o for s in coming for o in s.sites} - kept_sites
        for kind in {k for s in coming for k in s.writes} - kept_kinds:
            if self.decisions.pop(kind, None) is not None:
                (self.work / (kind + ".json")).unlink()
        access = self.decisions.get("access")
        if access and any(s["owner"] in void_sites for s in access["sites"]):
            self.decisions["access"] = dict(access, sites=[s for s in access["sites"] if s["owner"] not in void_sites])
            self.save("access")

    def note(self, name, entry):
        """Append what a step measured on the way (each placement's passes and fit, say) to notes/<name>.json: not a
        decision, but what explains one afterwards."""
        path = self.work / NOTES / (name + ".json")
        path.parent.mkdir(exist_ok=True)
        entries = json.loads(path.read_text()) if path.exists() else []
        entries.append(dict(entry, after_step=self.log[-1]["step"] if self.log else None))
        with open(path, "w") as f:
            json.dump(entries, f, indent=1)
            f.write("\n")

    def record(self, step, status, seconds, summary, problems=()):
        self.log.append({"step": step, "status": status, "seconds": round(seconds, 2), "summary": summary,
                         "problems": list(problems)})
        with open(self.work / FLOW_LOG, "w") as f:
            json.dump(self.log, f, indent=1)
            f.write("\n")


def start(base, board, work, given=None, resume=False, draw=0):
    """A flow on `base` (a snapshot) and `board` (a loaded board.toml), its files in `work`. given: {kind: path}.
    resume: take up the decisions and the log an earlier run left in `work` (to run its later steps again; run()
    then voids what those steps wrote before, Flow.forget).
    draw: which draw of the plan (Flow.draw)."""
    work = pathlib.Path(work)
    work.mkdir(parents=True, exist_ok=True)
    flow = Flow(base, board, work, given=frozenset(given or ()), draw=draw)
    S.save(base, work / "snapshot.json")
    if resume:
        for kind in KINDS:
            if (work / (kind + ".json")).exists():
                flow.decisions[kind] = schemas.load(kind, work / (kind + ".json"))
        if (work / FLOW_LOG).exists():
            flow.log = json.loads((work / FLOW_LOG).read_text())
    for kind, path in (given or {}).items():
        if kind not in KINDS:
            raise ValueError("%r is not a decision kind (%s)" % (kind, ", ".join(KINDS)))
        flow.decisions[kind] = schemas.load(kind, path)
        flow.save(kind)
    return flow


def run(flow, first=None, until=None, say=print):
    """Run the steps in order (pcbweave.flow.steps.ORDER) from `first` to `until` (default: all). A step whose outputs
    are all given is recorded as given. Returns the flow; a StepFailed stops it and is recorded."""
    from .steps import ORDER
    names = [s.name for s in ORDER]
    for name in (first, until):
        if name is not None and name not in names:
            raise ValueError("%r is not a step (%s)" % (name, ", ".join(names)))
    start_at = names.index(first) if first else 0
    todo = ORDER[start_at:]
    runs = lambda step: not (step.writes and all(k in flow.given for k in step.writes))      # noqa: E731
    flow.forget(ORDER[:start_at] + tuple(s for s in todo if not runs(s)), [s for s in todo if runs(s)])
    for step in todo:
        if not runs(step):
            flow.record(step.name, "given", 0.0, "taken from the given %s" % ", ".join(step.writes))
            say("%-9s given" % step.name)
        else:
            t = time.perf_counter()
            try:
                summary, problems = step.run(flow)
            except StepFailed as e:
                flow.record(step.name, "failed", time.perf_counter() - t, str(e))
                say("%-9s FAILED: %s" % (step.name, e))
                break
            status = "problems" if problems else "ok"
            flow.record(step.name, status, time.perf_counter() - t, summary, problems)
            say("%-9s %s (%.1f s)" % (step.name, summary, flow.log[-1]["seconds"]))
            for p in problems:
                say("          problem: %s" % p)
        if step.name == until:
            break
    return flow

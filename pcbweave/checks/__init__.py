"""The check interface. Every module in this package (except names starting with '_') is a check, found
automatically: adding a check is adding a file, with no list to edit.

A check module defines these names:

    OWNER = "E"                       # the part of the tool that owns it (each check has exactly one owner)
    NEEDS = ("pinmap", "access")      # decision files it cannot run without (kinds, see below)
    USES = ("prices",)                # optional: decision files it reads when they are given
    def run(snapshot, decisions):     # snapshot: the PLANNED board (pcbweave/1); decisions: {kind: ...}, every NEEDS
                                      # present, each USES present only if given
        return {"status": "pass" | "fail", "summary": "one line", "metrics": {name: number}, "findings": [...]}

The snapshot a check receives is the planned board (planned_board below, pcbweave.snapshot.planned): the exported
snapshot with the pin map, the placement, the assigned access sites and the pre-routes of the decisions given already
on it. A check reads its copper and its pads' nets from it and never applies a decision itself; it reads a decision
only for what the board does not hold (which copper came from which site or route, reserved sites, zones, rules).

OWNER is a letter: D the report (pcbweave.report), E the escape planner (pcbweave.escape), F plane access
(pcbweave.plane), G the pre-routes (pcbweave.preroute), I placement (pcbweave.placement), J the oracle
(pcbweave.oracle).

Findings are made with finding() below and follow report.json's format. The report (pcbweave.report) calls run_all() and
puts the returned entries in report.json's "checks" list. A check that raises is reported with status "error" and
the exception as its summary, and so is a module that does not import; a check whose NEEDS are not all given is
reported "skipped". Decisions that cannot be put on the snapshot (a pin map that cuts a net off its pin, a part that
is not on the board) leave no board to judge: every check is then reported "error" with that reason. None of these
stops the report.

Decision kinds: board (the loaded board.toml), pinmap, access, zones, placement, preroutes, prices, oracle, fanout
({template name: template}), dsn (the path of a Specctra DSN file: the router's input), each a loaded document
unless said otherwise.
"""
from __future__ import annotations

import importlib
import pkgutil
import time
import traceback

STATUSES_A_CHECK_RETURNS = ("pass", "fail")
SECONDS_DECIMALS = 4      # a check's run time is reported to 0.1 ms


class Unloadable:
    """Stands for a check module that failed to import (a syntax error, a missing dependency): run_all() reports it
    as an error entry, and the other checks still run."""
    OWNER = "?"

    def __init__(self, error):
        self.error = error


def discover():
    """{name: module} for every check module in this package, in name order. A module that fails to import is an
    Unloadable holding the error, never an exception here."""
    names = sorted(m.name for m in pkgutil.iter_modules(__path__) if not m.name.startswith("_"))
    out = {}
    for n in names:
        try:
            out[n] = importlib.import_module("%s.%s" % (__name__, n))
        except Exception as ex:      # one builder's broken module must not take the whole report down
            out[n] = Unloadable(traceback.format_exception_only(type(ex), ex)[-1].strip())
    return out


def finding(severity, code, message, **where):
    """One finding. severity: error | warning | info; code: dotted lower-case, stable (e.g. 'pin_access.no_site');
    where: any of at, box, layer, part, pad, net, site, zone, track, via (report.schema.json); one given as None is
    not known and is left out (a signal with no pin at all)."""
    return {"severity": severity, "code": code, "message": message,
            "where": {k: v for k, v in where.items() if v is not None}}


def _entry(name, module, status, seconds, summary, metrics=None, findings=None):
    return {"check": name, "owner": getattr(module, "OWNER", "?"), "status": status,
            "seconds": round(seconds, SECONDS_DECIMALS), "summary": summary, "metrics": metrics or {}, "findings": findings or []}


def run_check(name, module, snapshot, decisions):
    """Run one check on a planned board (planned_board); always returns a report entry (validated against
    report.json's check format)."""
    from ..schemas import validate
    if isinstance(module, Unloadable):
        return _entry(name, module, "error", 0.0, "the check module does not import: " + module.error)
    missing = [k for k in getattr(module, "NEEDS", ()) if decisions.get(k) is None]
    if missing:
        return _entry(name, module, "skipped", 0.0, "missing input: " + ", ".join(missing))
    t = time.perf_counter()
    try:
        wanted = tuple(getattr(module, "NEEDS", ())) + tuple(getattr(module, "USES", ()))
        out = module.run(snapshot, {k: decisions[k] for k in wanted if decisions.get(k) is not None})
        if out.get("status") not in STATUSES_A_CHECK_RETURNS:
            raise ValueError("a check returns status pass or fail, not %r" % out.get("status"))
        e = _entry(name, module, out["status"], time.perf_counter() - t, out.get("summary", ""), out.get("metrics"),
                   out.get("findings"))
        validate("report", {"schema": "pcbweave-report/1", "board": "", "checks": [e]})
        return e
    except Exception as ex:   # a broken check is a reported error, never a stopped report
        tb = traceback.format_exception_only(type(ex), ex)[-1].strip()
        return _entry(name, module, "error", time.perf_counter() - t, tb)


def planned_board(snapshot, decisions):
    """The board the checks judge: the snapshot with the decisions' pin map, placement, assigned sites and pre-routes
    on it (pcbweave.snapshot.planned). Raises ValueError or KeyError for decisions that do not apply to it."""
    from .. import snapshot as S
    return S.planned(snapshot, **{k: decisions.get(k) for k in S.PLANNED_KINDS})


def run_planned(planned, decisions, only=None):
    """Every discovered check (or those named in only), in name order, on a board already planned from these
    decisions (planned_board)."""
    return [run_check(n, m, planned, decisions) for n, m in discover().items() if only is None or n in only]


def unplannable(error, only=None):
    """The entries when the decisions cannot be put on the snapshot: every check (or those named) in error."""
    return [_entry(n, m, "error", 0.0, "the decisions do not apply to this snapshot, so there is no planned board to "
                   "judge: %s" % error) for n, m in discover().items() if only is None or n in only]


def run_all(snapshot, decisions, only=None):
    """Plan the board once from the decisions, then run every discovered check (or those named in only) on it."""
    try:
        planned = planned_board(snapshot, decisions)
    except (ValueError, KeyError) as ex:
        return unplannable(ex, only)
    return run_planned(planned, decisions, only)

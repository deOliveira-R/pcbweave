"""The routability report: run every check on a board and say, in plain language, what is wrong with it.

    from pcbweave.report import build, write
    report = build(snapshot, decisions)               # report.json's content (pcbweave-report/1)
    write(report, "out/")                              # out/report.json and out/report.md

    python -m pcbweave.report SNAPSHOT [--zones F] [--access F] [--dsn F] ... [--out DIR]

The report knows no check by name. It calls pcbweave.checks.run_all, which finds every module in pcbweave/checks, so a
check that another package adds shows up here with no edit. A check module may carry `ABOUT`, one plain sentence on
what it looks for, which the readable report prints under the check's name; it is optional.

The checks the report owns (zone_fill, congestion, via_density, router_input) are in pcbweave/checks; dsn.py reads
the router's input file.
"""
from .build import build, write

__all__ = ["build", "write"]

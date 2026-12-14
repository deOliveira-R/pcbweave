"""python -m pcbweave.report SNAPSHOT [--KIND FILE ...] [--out DIR]: run every check and write report.json, report.md.

Each decision file is given by its kind (--zones zones.json); --decisions-dir DIR picks up DIR/<kind>.json for every
kind that has one. --dsn is the router's input file. The exit status is 1 when any check failed or broke.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

from .. import schemas
from .build import build, write

FILE_KINDS = ("board", "pinmap", "access", "zones", "placement", "preroutes", "prices", "oracle")
DEFAULT_OUT = "report"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pcbweave.report", description=__doc__)
    ap.add_argument("snapshot")
    for k in FILE_KINDS:
        ap.add_argument("--" + k, help="%s file" % k)
    ap.add_argument("--fanout", action="append", default=[], help="a fan-out template file (repeat for several)")
    ap.add_argument("--dsn", help="the router's input file (Specctra DSN)")
    ap.add_argument("--decisions-dir", help="a directory holding <kind>.json for the kinds above")
    ap.add_argument("--only", action="append", help="run only this check (repeat for several)")
    ap.add_argument("--out", default=DEFAULT_OUT, help="output directory (default %(default)s)")
    a = ap.parse_args(argv)
    snapshot = schemas.load("snapshot", a.snapshot)
    paths = {}
    for k in FILE_KINDS:
        given = getattr(a, k)
        if given is None and a.decisions_dir:
            found = pathlib.Path(a.decisions_dir) / ("%s.%s" % (k, "toml" if k == "board" else "json"))
            given = str(found) if found.exists() else None
        if given:
            paths[k] = given
    if a.dsn:
        paths["dsn"] = a.dsn
    decisions = {k: schemas.load_board(p) if k == "board" else schemas.load(k, p) for k, p in paths.items() if k != "dsn"}
    if a.dsn:
        decisions["dsn"] = a.dsn
    if a.fanout:
        templates = [schemas.load("fanout", f) for f in a.fanout]
        decisions["fanout"] = {t["name"]: t for t in templates}
        paths["fanout"] = ",".join(a.fanout)
    report = build(snapshot, decisions, paths, a.only)
    js, md = write(report, a.out)
    bad = [e["check"] for e in report["checks"] if e["status"] in ("fail", "error")]
    print("%s and %s written in %.1f s; %d of %d checks failed or broke%s"
          % (js, md, report["seconds"], len(bad), len(report["checks"]), (": " + ", ".join(bad)) if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

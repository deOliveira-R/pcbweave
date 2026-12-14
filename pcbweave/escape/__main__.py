"""Command line of the escape planner.

    .venv/bin/python -m pcbweave.escape template --snapshot snapshot.json --part REF --name NAME [--net-class CLASS]
        [-o pcbweave/templates/NAME.json]
    .venv/bin/python -m pcbweave.escape plan --snapshot snapshot.json --board board.toml --part REF -o OUTDIR
        [--zones zones.json | --placed] [--access access.json] [--preroutes preroutes.json] [--hint pinmap.json]
        [--stay pinmap.json] [--template template.json]

`template` draws a fan-out template from the part's footprint and the snapshot's technology. `plan` solves the
escape plan and writes OUTDIR/pinmap.json (for a part with an [mcu.<ref>] table, whose pin map is free) and
OUTDIR/access.json. Before placement give the floor plan (--zones);
after placement give --placed. Without --template, the template named by the part's escape route in board.toml is
taken from pcbweave/templates. When no plan obeys every rule, the planner solves the relaxation and names the
signals (and plane pins) that cannot get a way out, and exits with status 1. In the second pass (step 6) give the first
pass's pin map as --hint and --stay: moving a signal to another pin then has to pay for the re-placement it causes.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

from .. import snapshot as S
from .. import schemas, templates
from ..schemas.technology import resolve
from .planner import Infeasible, TimedOut, escape_route, plan
from . import template as T

DEFAULT_CLASS = "Default"      # KiCad's name of the class every unnamed net is in


def _write(doc, path, kind):
    schemas.validate(kind, doc)
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")
    return path


def find_template(snapshot, board, ref):
    """The template named by the part's escape route, from pcbweave/templates, checked against the part's footprint
    and the board's technology."""
    route = escape_route(board, ref)
    if route is None:
        raise SystemExit("board.toml has no escape route for %s: give --template" % ref)
    fits = {t["name"]: t for t in templates.for_footprint(snapshot["parts"][ref]["footprint"],
                                                          resolve(snapshot["technology"]))}
    if route["template"] not in fits:
        raise SystemExit("template %s (route %s) is not in pcbweave/templates for this footprint and technology: draw it "
                         "with `python -m pcbweave.escape template`" % (route["template"], route["id"]))
    return fits[route["template"]]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pcbweave.escape", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("template", help="draw a fan-out template")
    t.add_argument("--snapshot", required=True)
    t.add_argument("--part", required=True)
    t.add_argument("--name", required=True)
    t.add_argument("--net-class", default=DEFAULT_CLASS)
    t.add_argument("-o", "--out")
    p = sub.add_parser("plan", help="solve the escape plan")
    p.add_argument("--snapshot", required=True)
    p.add_argument("--board", required=True)
    p.add_argument("--part", required=True)
    p.add_argument("-o", "--out", required=True)
    when = p.add_mutually_exclusive_group(required=True)
    when.add_argument("--zones", help="before placement: the floor plan")
    when.add_argument("--placed", action="store_true", help="after placement")
    p.add_argument("--access")
    p.add_argument("--preroutes")
    p.add_argument("--hint", help="a pin map to start the solver from")
    p.add_argument("--stay", help="a pin map to stay close to: each signal moved off its pin costs W_MOVE")
    p.add_argument("--template")
    a = ap.parse_args(argv)

    snap = S.load(a.snapshot)
    if a.cmd == "template":
        doc = T.build(snap["parts"][a.part], snap["technology"], a.name, a.net_class)
        out = _write(doc, a.out or templates.HERE / (a.name + ".json"), "fanout")
        print("%s: %d sites, %d options, %d conflicts" % (out, len(doc["sites"]),
                                                         sum(len(v) for v in doc["pins"].values()),
                                                         len(doc["conflicts"])))
        return 0

    board = schemas.load_board(a.board)
    template = templates.load(a.template) if a.template else find_template(snap, board, a.part)
    kw = dict(placed=a.placed, zones=schemas.load("zones", a.zones) if a.zones else None,
              access=schemas.load("access", a.access) if a.access else None,
              preroutes=schemas.load("preroutes", a.preroutes) if a.preroutes else None,
              hint=schemas.load("pinmap", a.hint) if a.hint else None,
              stay=schemas.load("pinmap", a.stay) if a.stay else None, source=a.snapshot)
    try:
        r = plan(snap, board, a.part, template, **kw)
    except TimedOut as e:
        print(e)
        return 1
    except Infeasible as e:
        print("no escape plan obeys every rule: %s" % e)
        try:
            r = plan(snap, board, a.part, template, allow_missing=True, **kw)
            print("signals without a way out: %s" % ", ".join(r.stats["missing"]))
        except (Infeasible, TimedOut) as e2:
            print("the relaxation fails too: %s" % e2)
        return 1
    out = pathlib.Path(a.out)
    if r.pinmap is not None:
        _write(r.pinmap, out / "pinmap.json", "pinmap")
    _write(r.access, out / "access.json", "access")
    print("%s: %s, objective %.3f mm (bound %.3f), %d face-changing signals, %d vias (%d to the plane), %d lanes, "
          "%d joins; %d moved; %.2f s (solve %.2f s)"
          % (a.part, r.status, r.objective_mm, r.bound_mm, len(r.stats["face_changing"]), r.stats["sites"],
             r.stats["plane_vias"], r.stats["lanes"], r.stats["joins"], len(r.stats["moved"]), r.seconds,
             r.solve_seconds))
    return 0


if __name__ == "__main__":
    sys.exit(main())

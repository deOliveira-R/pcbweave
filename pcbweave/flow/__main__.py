"""Command line of the flow.

    .venv/bin/python -m pcbweave.flow plan BOARD.toml -o WORK [--given KIND=FILE ...] [--from STEP] [--until STEP]
                                         [--draw N]
    .venv/bin/python -m pcbweave.flow board WORK -o OUT.kicad_pcb

`plan` builds the empty board from the intent (WORK/base.kicad_pcb), exports its snapshot and runs the steps; WORK
then holds every decision file, flow.json and the report. `board` writes the planned board as a KiCad file, ready
for the router (python -m pcbweave.campaign run OUT.kicad_pcb ...).

A plan is repeatable: the same intent and code give the same files. `--draw N` plans the same intent with other
placement seeds (draw 0 by default): how far two draws differ after routing is the noise any comparison of two
plans has to beat.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

from .. import kicad, schemas
from .. import snapshot as S
from . import KINDS, run, start

BASE_BOARD = "base.kicad_pcb"


def _technology(board):
    t = board["technology"]
    return ",".join([t["base"]] + list(t.get("options", [])))


def plan(a):
    work = pathlib.Path(a.out)
    work.mkdir(parents=True, exist_ok=True)
    board = schemas.load_board(a.board)
    base = work / BASE_BOARD
    if not base.exists():
        kicad.create(board, base)
    snap = S.export(base, work / "snapshot.json", _technology(board), intent=a.board, source=board["name"])
    given = dict(g.split("=", 1) for g in a.given)
    flow = start(snap, board, work, given, resume=a.first is not None, draw=a.draw)
    before = len(flow.log)
    run(flow, first=a.first, until=a.until)
    return 1 if any(e["status"] == "failed" for e in flow.log[before:]) else 0      # a failed step of this run


def write_board(a):
    work = pathlib.Path(a.work)
    snap = S.load(work / "snapshot.json")
    docs = {k: schemas.load(k, work / (k + ".json")) for k in S.PLANNED_KINDS if (work / (k + ".json")).exists()}
    tech = snap["technology"]
    print(kicad.write(work / BASE_BOARD, a.out, ",".join([tech["base"]] + list(tech.get("options", []))), **docs))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pcbweave.flow", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="run the steps on a board's intent")
    p.add_argument("board", help="board.toml")
    p.add_argument("-o", "--out", required=True, help="the work directory")
    p.add_argument("--given", action="append", default=[], metavar="KIND=FILE",
                   help="a decision taken from a file instead of computed (%s)" % ", ".join(KINDS))
    p.add_argument("--from", dest="first", help="start at this step, on the decisions WORK already holds")
    p.add_argument("--until", help="stop after this step")
    p.add_argument("--draw", type=int, default=0, help="which draw of the plan: other placement seeds (default 0)")
    b = sub.add_parser("board", help="write the planned board as a KiCad file")
    b.add_argument("work")
    b.add_argument("-o", "--out", required=True)
    a = ap.parse_args(argv)
    return plan(a) if a.cmd == "plan" else write_board(a)


if __name__ == "__main__":
    sys.exit(main())

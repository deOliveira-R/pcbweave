"""Command line: judge a board with the oracle and write oracle.json and prices.json.

    .venv/bin/python -m pcbweave.oracle SNAPSHOT -o DIR [--pinmap M] [--placement L] [--access A] [--preroutes P]
        [--board BOARD_TOML]

The board judged is the snapshot planned with the decisions given (pcbweave.snapshot.planned). Prints the one-line
verdict, then each net that does not fit with the places that block it.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

from .. import schemas
from .. import snapshot as S
from . import run


def _write(doc, path):
    with open(path, "w") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pcbweave.oracle", description=__doc__.splitlines()[0])
    ap.add_argument("snapshot")
    ap.add_argument("-o", "--out", required=True, help="directory for oracle.json and prices.json")
    ap.add_argument("--pinmap", help="pinmap.json: the MCU pins carry its nets")
    ap.add_argument("--placement", help="placement.json: the parts stand there")
    ap.add_argument("--access", help="access.json: its assigned sites are locked copper")
    ap.add_argument("--preroutes", help="preroutes.json: its tracks and vias are locked copper")
    ap.add_argument("--board", help="board.toml: [rules] class_layers restrict each class's layers")
    a = ap.parse_args(argv)
    decisions = {k: schemas.load(k, getattr(a, k)) for k in S.PLANNED_KINDS if getattr(a, k)}
    snap = S.planned(S.load(a.snapshot), **decisions)
    board = schemas.load_board(a.board) if a.board else None
    given = [a.snapshot] + [getattr(a, k) for k in S.PLANNED_KINDS] + [a.board]
    source = "oracle on %s" % ", ".join(p for p in given if p)
    result = run(snap, board, source=source)
    schemas.validate("oracle", result.oracle)
    schemas.validate("prices", result.prices)
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    _write(result.oracle, out / "oracle.json")
    _write(result.prices, out / result.oracle["prices"])
    print(result.verdict)
    for net, places in result.blocked.items():
        where = "; ".join("%s %s %s at (%.2f, %.2f) over by %.2f" % (c["layer"], c["kind"], c["cells"], c["at"][0],
                                                                    c["at"][1], c["overflow"]) for c in places)
        if net in result.no_path:
            where = (where + "; " if where else "") + "%d connection(s) with no path" % result.no_path[net]
        print("  %s: %s" % (net, where))
    return 0


if __name__ == "__main__":
    sys.exit(main())

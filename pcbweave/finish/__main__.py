"""Command line of the finish:

    .venv/bin/python -m pcbweave.finish ROUTED.kicad_pcb -o OUT.kicad_pcb --preroutes preroutes.json \
        --board board.toml [--access access.json] [--technology baseline_4layer,small_via_050]

ROUTED is read, never written; OUT and its report (OUT's name with .finish.json) must not exist. --access says which
locked copper is a way out the router may leave unused (without it no locked copper is trimmed). Prints the report
in one screen; exits 0 when the board is done, 1 when it is not.
"""
from __future__ import annotations

import argparse
import sys

from .. import schemas
from . import finish, summary


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pcbweave.finish", description=__doc__.split("\n\n")[0])
    ap.add_argument("routed", help="the routed board (.kicad_pcb, its .kicad_pro and .kicad_dru beside it)")
    ap.add_argument("-o", "--out", required=True, help="the finished board (must not exist)")
    ap.add_argument("--preroutes", required=True, help="preroutes.json the board was made from")
    ap.add_argument("--board", required=True, help="board.toml: the intent (stitching, rules, technology)")
    ap.add_argument("--access", help="access.json the board was made from")
    ap.add_argument("--technology", help="base[,option...] (default: board.toml's)")
    a = ap.parse_args(argv)
    rec = finish(a.routed, a.out, schemas.load("preroutes", a.preroutes), a.board,
                 access=schemas.load("access", a.access) if a.access else None, technology=a.technology)
    print(summary(rec))
    return 0 if rec["done"] else 1


if __name__ == "__main__":
    sys.exit(main())

"""python -m pcbweave.plane: plane access on a snapshot (see plan.py)."""
import argparse
import json
import pathlib
import sys

from .. import schemas
from .. import snapshot as S
from .plan import MissingBoard, plan


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pcbweave.plane", description=__doc__)
    ap.add_argument("snapshot")
    ap.add_argument("-o", "--out", required=True, help="access.json to write (may be the same as --access)")
    ap.add_argument("--pinmap", help="pinmap.json: the MCU pins carry its nets")
    ap.add_argument("--placement", help="placement.json: the parts stand there")
    ap.add_argument("--access", help="access.json of the other steps (their sites are kept unchanged)")
    ap.add_argument("--preroutes", help="preroutes.json (copper that is an obstacle)")
    ap.add_argument("--prices", help="prices.json (congestion: priced cells cost more)")
    ap.add_argument("--board", help="board.toml (its pad clearances); required when the snapshot names one (its intent)")
    a = ap.parse_args(argv)
    load = lambda kind, path: schemas.load(kind, path) if path else None
    snap = S.planned(schemas.load("snapshot", a.snapshot), pinmap=load("pinmap", a.pinmap),
                     placement=load("placement", a.placement))
    board = schemas.load_board(a.board) if a.board else None
    try:
        r = plan(snap, load("access", a.access), load("preroutes", a.preroutes), load("prices", a.prices), board)
    except MissingBoard as e:
        ap.error(str(e))
    schemas.validate("access", r.access)
    pathlib.Path(a.out).write_text(json.dumps(r.access, indent=1) + "\n")
    print(json.dumps(r.stats))
    for u in r.uncovered:
        print("uncovered %s (%s): %s" % (u["name"], u["net"], u["reason"]))
    for bad in r.illegal:
        print("illegal site %s: %s" % (bad["site"], "; ".join(bad["violations"])))
    if r.stats["solver"] != "OPTIMAL":
        print("not proven optimal: a group of pads reached the solver's time limit (%s)" % r.stats["solver"])
    return 1 if r.uncovered or r.illegal or r.stats["solver"] != "OPTIMAL" else 0


if __name__ == "__main__":
    sys.exit(main())

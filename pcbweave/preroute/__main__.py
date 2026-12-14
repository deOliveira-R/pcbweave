"""Command line: derive a board's pre-routes from its intents and write preroutes.json (and access.json).

It exits non-zero when an intent fails, when an item is illegal, when the finished pre-routes wall a pad in or leave
a locked end on a foreign pad or in the air (checks cut and locked_ends), and when it derived via sites but was given
no access.json to write them to (writing only preroutes.json would leave the tracks that join them without vias)."""
from __future__ import annotations

import argparse
import json
import sys

from .. import checks
from .. import schemas
from .. import snapshot as S
from .derive import OWNER, derive, verify

CHECKS = ("cut", "locked_ends")       # the checks on the finished pre-routes (this step's own)

# exit codes: an intent, an item or a check failed; the command was asked for something it cannot do safely
FAILED, REFUSED = 1, 2


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pcbweave.preroute", description=__doc__)
    ap.add_argument("snapshot", help="the board (snapshot.json)")
    ap.add_argument("board", help="its intent (board.toml)")
    ap.add_argument("-o", "--out", required=True, help="preroutes.json to write")
    ap.add_argument("--pinmap", help="pinmap.json: the MCU pins carry its nets")
    ap.add_argument("--placement", help="placement.json: the parts stand there")
    ap.add_argument("--access", help="the current access.json: other owners' sites are kept and are obstacles")
    ap.add_argument("--access-out", help="where to write access.json with this step's sites (default: --access)")
    ap.add_argument("--only", nargs="*", help="route ids to derive (default: all)")
    a = ap.parse_args(argv)
    base = S.load(a.snapshot)
    placed = {k: schemas.load(k, getattr(a, k)) for k in ("pinmap", "placement") if getattr(a, k)}
    snap = S.planned(base, **placed)
    board = schemas.load_board(a.board)
    access = schemas.load("access", a.access) if a.access else None
    pre, acc, log = derive(snap, board, access, only=set(a.only) if a.only else None)
    schemas.validate("preroutes", pre)
    schemas.validate("access", acc)
    for e in log:
        print("%-9s %-20s %-14s %s" % (e["status"], e["route"], e["kind"], e["note"]))
    access_out = a.access_out or a.access
    own = [s for s in acc["sites"] if s["owner"] == OWNER]
    if own and not access_out:
        print("REFUSED: %d via sites were derived and there is no access.json to write them to (give --access or "
              "--access-out); nothing written" % len(own))
        return REFUSED
    bad = verify(snap, pre, acc, board)
    for what, v in bad:
        print("ILLEGAL", what, v.violations[:3])
    for path, doc in ((a.out, pre), (access_out, acc)):
        if path:
            with open(path, "w") as f:
                json.dump(doc, f, indent=1)
                f.write("\n")
    decisions = dict(placed, preroutes=pre, access=acc, board=board)
    verdicts = checks.run_all(base, decisions, only=CHECKS)
    for e in verdicts:
        print("check %-12s %s: %s" % (e["check"], e["status"], e["summary"]))
        for f in e["findings"]:
            print("  %s %s" % (f["code"], f["message"]))
    failed = [e for e in log if e["status"] == "failed"]
    print("%d intents derived, %d failed, %d elsewhere; %d illegal items"
          % (sum(e["status"] == "ok" for e in log), len(failed), sum(e["status"] == "elsewhere" for e in log), len(bad)))
    return FAILED if failed or bad or any(e["status"] != "pass" for e in verdicts) else 0


if __name__ == "__main__":
    sys.exit(main())

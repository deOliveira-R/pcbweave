"""Command line: write zones.json and the score breakdown, or judge given zones.json files.

    .venv/bin/python -m pcbweave.floorplan SNAPSHOT --board BOARD.toml [--access access.json] [--preroutes ...]
        [--previous zones.json] -o zones.json [--breakdown floorplan.json]
    .venv/bin/python -m pcbweave.floorplan SNAPSHOT --board BOARD.toml [--access ...] [--previous ...]
        --score A.json [--score B.json ...] [--breakdown scores.json]

Planning: exit status 0 when every zone fits its target fill, 2 when no arrangement does (zones.json then holds the
least-bad plan with its over-full zones, and the breakdown's "problems" give the numbers).
Judging (--score): each plan's terms, the rules of the search it breaks, whether the search could have built it, and,
for two or more plans, the nets whose estimated length differs most from the first plan's. --breakdown writes
{path: floorplan.score(...)}. Exit status 0.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

from .. import schemas
from . import plan, score

EXIT_INFEASIBLE = 2
# nets listed per plan when comparing plans (the rest are in the --breakdown file)
SHOWN_NETS = 15


def _write(doc, path):
    with open(path, "w") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pcbweave.floorplan", description=__doc__.splitlines()[0])
    ap.add_argument("snapshot")
    ap.add_argument("--board", required=True, help="board.toml")
    ap.add_argument("--access", help="access.json: its reserved sites add to the zones' demand")
    ap.add_argument("--preroutes", help="preroutes.json: its locked copper is no room")
    ap.add_argument("--previous", help="a previous zones.json: its island_target_fill (lowered by feedback) is kept")
    ap.add_argument("-o", "--out", help="zones.json to write (planning)")
    ap.add_argument("--score", action="append", metavar="ZONES", help="judge this zones.json instead of planning "
                    "(repeat to compare plans)")
    ap.add_argument("--breakdown", help="where to write the score breakdown (default when planning: beside -o, "
                    "floorplan.json)")
    a = ap.parse_args(argv)
    if bool(a.out) == bool(a.score):
        ap.error("give either -o (plan) or --score (judge given plans)")
    snap = schemas.load("snapshot", a.snapshot)
    board = schemas.load_board(a.board)
    access = schemas.load("access", a.access) if a.access else None
    previous = schemas.load("zones", a.previous) if a.previous else None
    preroutes = schemas.load("preroutes", a.preroutes) if a.preroutes else None
    if a.score:
        return _judge(a, snap, board, access, previous, preroutes)
    t0 = time.monotonic()
    r = plan(snap, board, access, previous, preroutes)
    seconds = time.monotonic() - t0
    _write(r.zones, a.out)
    breakdown = a.breakdown or str(pathlib.Path(a.out).with_name("floorplan.json"))
    _write(r.breakdown, breakdown)
    b = r.breakdown
    print("%s: %d zones, score %s, %d search nodes%s, %.1f s" % (
        b["status"], len(r.zones["zones"]), b.get("score", {}).get("total"), b["nodes"],
        "" if b["proven_optimal"] else " (not proven optimal)", seconds))
    for z in r.zones["zones"]:
        print("  %-12s %s  area %7.2f  fill %.3f / %.3f" % (z["name"], z["face"], z["area"], z["fill"], z["target_fill"]))
    for p in b["problems"]:
        print("  problem:", p)
    print("wrote", a.out, "and", breakdown)
    return 0 if r.fits else EXIT_INFEASIBLE


def _judge(a, snap, board, access, previous, preroutes):
    docs = {path: score(snap, board, schemas.load("zones", path), access, previous, preroutes) for path in a.score}
    first = docs[a.score[0]]
    base = {n["net"]: n["wire"] for n in first["nets"]}
    for path, d in docs.items():
        s, sp = d["score"], d["space"]
        print("%s: total %.1f = wire %.1f + separation %.1f x %g + overflow %.1f x %g" % (
            path, s["total"], s["wire"], s["separation"], d["weights"]["separation"], s["overflow"],
            d["weights"]["overflow"]))
        print("  search space: %s" % ("inside" if sp["in_space"] else "outside"
                                       + ("" if sp["slicing"] else " (not a slicing plan)")))
        for f, face in sp["faces"].items():
            for group in face["interlocked"]:
                print("    %s: no straight line separates the zones of %s" % (f, ", ".join(group)))
            for c in face["cuts"]:
                if not c["same"]:
                    print("    %s %s cut %s | %s: the plan's line lies in %s, the search's at %s" % (
                        f, c["direction"], "+".join(c["left"]), "+".join(c["right"]), c["gap"],
                        c["search"] if c["search"] is not None else "none (%s)" % c["why"]))
        for zone, why in d["notes"].items():
            print("  zone %s: %s" % (zone, "; ".join(why)))
        if d is first:
            continue
        mine = {n["net"]: n["wire"] for n in d["nets"]}
        diff = sorted(set(mine) | set(base), key=lambda n: -abs(mine.get(n, 0.0) - base.get(n, 0.0)))
        print("  nets against %s (weighted mm):" % a.score[0])
        for n in diff[:SHOWN_NETS]:
            print("    %-12s %8.1f %8.1f  %+8.1f" % (n, base.get(n, 0.0), mine.get(n, 0.0),
                                                   mine.get(n, 0.0) - base.get(n, 0.0)))
    if a.breakdown:
        _write(docs, a.breakdown)
        print("wrote", a.breakdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())

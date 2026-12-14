"""Command line.

  python -m pcbweave.placement problem SNAPSHOT --board BOARD.toml [decisions] [--zone NAME] -o problem.json
  python -m pcbweave.placement place SNAPSHOT --board BOARD.toml [decisions] [--zone NAME ...] -o OUTDIR
      [--passes N] [--seeds N] [--jobs N]

decisions: --zones zones.json --access access.json --preroutes preroutes.json --prices prices.json (each optional).

`place` runs the congestion loop on each zone named (in that order, each placed on the result of the one before; no
zone: the whole board at once) and writes into OUTDIR:
- placement.json: the parts it moved (the placer's format, CONTRACTS section 7);
- snapshot.json: the snapshot with the placement and the zones' faces applied (the writer's --faces input);
- prices.json: the congestion measured on the kept placement of the last zone (RUDY against capacity);
- congestion.json: {"zones": per zone, every pass (seed, kept or not, illegal parts, energy, zone overflow, over-full
  cells, every net's overflow, peak, blocked cells, the rows ordered, the key parts turned), the pass kept, the
  seconds it took and whether its parts fit (fit.measure, fit.verdict); "feedback": {island: {"target_fill", "why"}}
  for the islands of zones that kept illegal parts (fit.feedback), the lowered target fills a driver gives the floor
  plan (its --previous zones.json, island_target_fill) before placing again}.

The sequence itself is whole.place_zones.
"""
from __future__ import annotations

import argparse
import json
import pathlib

from . import check, congestion, problem, whole
from .. import schemas, snapshot as S
from pcbweave.placer.problem import save

DECISIONS = ("zones", "access", "preroutes", "prices")


def _inputs(a):
    snap = S.load(a.snapshot)
    board = schemas.load_board(a.board)
    dec = {k: schemas.load(k, getattr(a, k)) if getattr(a, k) else None for k in DECISIONS}
    return snap, board, dec


def _dump(doc, path):
    pathlib.Path(path).write_text(json.dumps(doc, indent=1) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pcbweave.placement")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, helptext in (("problem", "write the placer's problem"), ("place", "place with the congestion loop")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("snapshot")
        s.add_argument("--board", required=True)
        for k in DECISIONS:
            s.add_argument("--" + k)
        s.add_argument("-o", "--out", required=True)
    sub.choices["problem"].add_argument("--zone")
    pl = sub.choices["place"]
    pl.add_argument("--zone", action="append", default=[])
    pl.add_argument("--passes", type=int, default=congestion.PASSES)
    pl.add_argument("--seeds", type=int, default=congestion.SEEDS)
    pl.add_argument("--jobs", type=int)
    a = ap.parse_args(argv)
    snap, board, dec = _inputs(a)
    if a.cmd == "problem":
        built = problem.build(snap, board, dec["zones"], dec["access"], dec["preroutes"], dec["prices"], a.zone)
        save(built["problem"], a.out)
        print("%d free parts, %d change face, %d locked copper items left out (joined to moving parts)"
              % (len(built["free"]), len(built["faces"]), built["stale_copper"]))
        return
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    r = whole.place_zones(snap, board, dec, a.zone or [None], a.passes, a.seeds, a.jobs, say=print)
    placement, snap, measured, zones_log, feedback = r.placement, r.snapshot, r.prices, r.log, r.feedback
    schemas.validate("placement", placement)
    _dump(placement, out / "placement.json")
    S.save(snap, out / "snapshot.json")
    schemas.validate("prices", measured)
    _dump(measured, out / "prices.json")
    _dump({"zones": zones_log, "feedback": feedback}, out / "congestion.json")
    if dec["access"]:
        print("reserved sites covered:", len({s for s, _, _, _ in check.covered_sites(snap, dec["access"])}))


if __name__ == "__main__":
    main()

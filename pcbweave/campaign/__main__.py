r"""Command line of the route campaign:

    python -m pcbweave.campaign run BOARD.kicad_pcb --seed 1000 --technology baseline_4layer,small_via_050 \
        --archive DIR [--runs 8] [--rounds 3] [--passes 80] [--intent board.toml] [--decision KIND=PATH ...] \
        [--vary net_order,part_shift] [--part-shift MM] [--workers N] [--run-timeout S] [--board-name NAME] \
        [--commit SHA] --targets targets.toml
    python -m pcbweave.campaign stats CAMPAIGN.json --targets targets.toml

`run` waits for any other campaign on this machine to finish first. `stats` checks a campaign.json against its
format and prints its statistics with the structural/noise split.
"""
import argparse
import json
import sys

from .. import schemas
from . import settings, stats
from .run import COMPLETERS, campaign


def _decisions(items):
    out = {}
    for item in items:
        kind, sep, path = item.partition("=")
        if not sep or kind not in schemas.KINDS:
            raise SystemExit("--decision takes KIND=PATH with KIND one of %s, not %r" % (", ".join(schemas.KINDS), item))
        out[kind] = path
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pcbweave.campaign", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="route seeded variants of a prepared board and archive the campaign")
    r.add_argument("board", help="the prepared KiCad board (placed, locked copper on it, not routed)")
    r.add_argument("--seed", type=int, required=True, help="the campaign seed; run k's seed is a hash of (seed, k)")
    r.add_argument("--technology", required=True, help="base[,option...], as in the board's snapshot")
    r.add_argument("--archive", required=True, help="archive root, outside any git working tree")
    r.add_argument("--runs", type=int, default=settings.DEFAULT_RUNS)
    r.add_argument("--rounds", type=int, default=settings.DEFAULT_ROUNDS)
    r.add_argument("--passes", type=int, default=settings.DEFAULT_PASSES, help="router passes per round at most")
    r.add_argument("--intent", help="the board's board.toml")
    r.add_argument("--decision", action="append", default=[], metavar="KIND=PATH",
                   help="a decision file the board was made from, archived with it (repeatable)")
    r.add_argument("--vary", default=",".join(settings.DEFAULT_KINDS), help="net_order,part_shift or none")
    r.add_argument("--part-shift", type=float, default=settings.PART_SHIFT_MM, help="largest part shift, mm")
    r.add_argument("--workers", type=int, help="runs at once (default: what Docker's memory holds, at most %d)"
                   % settings.MAX_WORKERS)
    r.add_argument("--run-timeout", type=float, help="seconds per run (default %d per round)" % settings.ROUND_TIMEOUT_S)
    r.add_argument("--board-name", dest="board_name", help="name to file it under (default: the intent's name)")
    r.add_argument("--commit", help="the git commit of the board and the code that prepared it")
    r.add_argument("--targets", required=True, help="the targets.toml of the board's project")
    r.add_argument("--complete", choices=sorted(COMPLETERS) + ["none"], default=settings.COMPLETE or "none",
                   help="what closes the connections a run's router leaves open (pcbweave.topo; none: the run stays "
                        "as its router left it; default %(default)s)")
    s = sub.add_parser("stats", help="check a campaign.json and print its statistics")
    s.add_argument("campaign")
    s.add_argument("--targets", required=True, help="the targets.toml of the board's project")
    a = ap.parse_args(argv)
    if a.command == "run":
        doc, home = campaign(a.board, a.runs, a.seed, a.rounds, a.passes, archive=a.archive, technology=a.technology,
                             intent=a.intent, decisions=_decisions(a.decision),
                             kinds=tuple(k for k in a.vary.split(",") if k), part_shift=a.part_shift,
                             workers=a.workers, run_timeout=a.run_timeout, board=a.board_name, commit=a.commit,
                             targets=a.targets, complete=None if a.complete == "none" else a.complete)
        print((home / "campaign.md").read_text())
        print("archived in", home)
    else:
        doc = schemas.load("campaign", a.campaign)
        threshold = stats.load_threshold(a.targets, doc["board"])
        out = dict(doc["stats"], threshold=threshold, min_runs_for_split=stats.min_runs_for_split(threshold))
        if doc["stats"]["runs"] >= out["min_runs_for_split"]:
            out.update(stats.split_nets(doc["stats"]["net_failure_share"], threshold))
        json.dump(out, sys.stdout, indent=1)
        print()


if __name__ == "__main__":
    main()

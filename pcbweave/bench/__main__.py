"""Command line of the benchmark: a routed board as a routing job (see the package's own description).

    pcbweave bench prepare REFERENCE.kicad_pcb JOB     needs KiCad; REFERENCE in KiCad 5 format; JOB a new folder
    pcbweave bench route JOB [--mask] [--watch] [--order SEED]     anywhere
    pcbweave bench judge JOB                           needs KiCad
"""
import argparse
import json
import sys

from . import judge, prepare, route


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pcbweave bench", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="a routed board -> a job folder")
    p.add_argument("reference")
    p.add_argument("job")
    p.add_argument("--margins", choices=("board", "base"), default="board",
                   help="the router's margins: the board's own (default) or the base technology's")
    r = sub.add_parser("route", help="route the job's bare board")
    r.add_argument("job")
    r.add_argument("--mask", action="store_true", help="keep other nets' copper out of the pads' mask openings")
    r.add_argument("--order", metavar="SEED", help="take the connections in a shuffled order that SEED fixes")
    r.add_argument("--improve", type=float, metavar="SECONDS", help="the one move for so many seconds of processor time "
                                                                    "(default: until it brings next to nothing)")
    r.add_argument("--tries", type=int, metavar="N", help="the one move for N tries at most (0: the first fill alone)")
    r.add_argument("--watch", action="store_true", help="the run's records too: trace.jsonl and ledger.jsonl")
    j = sub.add_parser("judge", help="KiCad's check of the routed board beside the reference's")
    j.add_argument("job")
    a = ap.parse_args(argv)
    if a.cmd == "route":
        return route(a.job, a.mask, a.watch, a.order, a.improve, a.tries)
    print(json.dumps(prepare(a.reference, a.job, a.margins) if a.cmd == "prepare" else judge(a.job), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

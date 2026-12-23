"""Command line of the router: the open connections of a snapshot, routed.

    pcbweave route SNAPSHOT.json -o OUT.json [--intent BOARD.toml] [--pad-clearance MM] [--order SEED]
                                               [--improve SECONDS] [--tries N]
                                               [--trace TRACE.jsonl] [--ledger LEDGER.jsonl] [--frames FOLDER]

OUT.json: {"tracks": the tracks laid, "vias": the vias laid, "closed": connections closed per net, "open": the
connections left open per net, "notes": what the router says of a net}. Progress goes to standard output.
--intent gives the parts whose pads need more than the class clearance ([[rules.pad_clearance]]), --pad-clearance
one value for every part; a part that has both keeps the larger.
--order shuffles the order the connections are taken in (it means nothing: the spread over seeds is the chance
in a result). --improve finishes the board by the one move (`topo.route`) for so many seconds of processor time.
Where that stops is a matter of the machine; the same --order with --tries, the number in the last line that
begins with "move", makes the same board again on any machine. --trace and --ledger write what the board is at
each step of the run, to diagnose it (`topo.watch`), and --frames the board itself at each step,
to be played in ParaView (`topo.frames`)."""
import argparse
import json
import sys
import time

from .. import schemas
from ..geometry import pad_clearances
from . import frames, watch
from .route import route


def _pads(snapshot, intent=None, everywhere=None):
    """{part: how far other nets' copper keeps from its pads}: the board description's, and `everywhere` for every
    part where it is more (None when there is neither)."""
    pads = pad_clearances(schemas.load_board(intent)) if intent else {}
    if everywhere:
        pads.update({ref: max(everywhere, pads.get(ref, 0.0)) for ref in snapshot["parts"]})
    return pads or None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pcbweave route", description=__doc__.split("\n\n")[0])
    ap.add_argument("snapshot")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--intent", metavar="BOARD.toml", help="the board's description: its pad clearances, part by part")
    ap.add_argument("--pad-clearance", type=float, metavar="MM",
                    help="other nets' copper keeps this far from every pad where the class clearance is less "
                         "(a solder-mask opening wider than the clearance)")
    ap.add_argument("--order", metavar="SEED", help="take the connections in a shuffled order that SEED fixes "
                                                    "(default: by name)")
    ap.add_argument("--improve", type=float, metavar="SECONDS",
                    help="after the first fill take a few connections out and put them in again, over and over, for so many "
                         "seconds of processor time, in place of the finishing passes (needs the compiled router)")
    ap.add_argument("--tries", type=int, metavar="N", help="the same for N tries at most: with the same --order the same "
                                                           "board on any machine")
    ap.add_argument("--trace", metavar="FILE", help="a line a step: how far from legal, what changed, states met again")
    ap.add_argument("--ledger", metavar="FILE", help="a line a negotiation round: each net's cost and the price it pays")
    ap.add_argument("--frames", metavar="FOLDER", help="the board at each step, in this new folder, for ParaView (`topo.frames`)")
    a = ap.parse_args(argv)
    with open(a.snapshot) as f:
        snapshot = json.load(f)
    start = time.time()
    pads = _pads(snapshot, a.intent, a.pad_clearance)
    watching = watch.both(a.trace and watch.Trace(a.trace), a.ledger and watch.Ledger(a.ledger),
                          a.frames and frames.Frames(a.frames))
    done = route(snapshot, pads, lambda m: print("%7.0f s %s" % (time.time() - start, m), flush=True), watching, a.order, a.improve, a.tries)
    with open(a.out, "w") as f:
        json.dump({"tracks": [t for t in done["tracks"] if not t["locked"]], "vias": done["added_vias"],
                   "closed": done["closed"], "open": done.get("open", {}), "notes": done["notes"],
                   "thin": round(done["thin"], 3)}, f)
    left = sum(len(v) for v in done.get("open", {}).values())
    print("closed %d connections, %d left open, %.0f mm of track below its class's width"
          % (sum(done["closed"].values()), left, done["thin"]))
    return 0 if not left else 1


if __name__ == "__main__":
    sys.exit(main())

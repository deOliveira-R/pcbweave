"""Command line of the router: the open connections of a snapshot, routed.

    pcbweave route SNAPSHOT.json -o OUT.json [--pad-clearance MM]

OUT.json: {"tracks": the tracks laid, "vias": the vias laid, "closed": connections closed per net, "open": the
connections left open per net, "notes": what the router says of a net}. Progress goes to standard output."""
import argparse
import json
import sys
import time

from .route import route


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pcbweave route", description=__doc__.split("\n\n")[0])
    ap.add_argument("snapshot")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--pad-clearance", type=float, metavar="MM",
                    help="other nets' copper keeps this far from every pad where the class clearance is less "
                         "(a solder-mask opening wider than the clearance)")
    a = ap.parse_args(argv)
    with open(a.snapshot) as f:
        snapshot = json.load(f)
    start = time.time()
    pads = {ref: a.pad_clearance for ref in snapshot["parts"]} if a.pad_clearance else None
    done = route(snapshot, pads, lambda m: print("%7.0f s %s" % (time.time() - start, m), flush=True))
    with open(a.out, "w") as f:
        json.dump({"tracks": [t for t in done["tracks"] if not t["locked"]], "vias": done["added_vias"],
                   "closed": done["closed"], "open": done.get("open", {}), "notes": done["notes"]}, f)
    left = sum(len(v) for v in done.get("open", {}).values())
    print("closed %d connections, %d left open" % (sum(done["closed"].values()), left))
    return 0 if not left else 1


if __name__ == "__main__":
    sys.exit(main())

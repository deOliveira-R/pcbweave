"""What the router's board is at each step it reports: two records for diagnosing a run, written a line a step.

A watcher is called with the `Weave` and the router's message at every step the `Weave` reports (`route(...,
watch=...)`). It only reads.

    Trace:   at every round, drawing, descent pass and closing: how far the board is from legal, what it costs, which
             connections changed since the step before, and whether the board was in this very state before (a
             negotiation that cycles shows as states met again).
    Ledger:  after every negotiation round, who pays: each net's true cost (mm as drawn and VIA_COST a via), the price
             of room it is charged where it stands at places too full, and how many places carry a remembered price
             though they are no longer too full.

    pcbweave route SNAPSHOT.json -o OUT.json --trace TRACE.jsonl --ledger LEDGER.jsonl
    python -m pcbweave.topo.watch trace TRACE.jsonl
    python -m pcbweave.topo.watch ledger LEDGER.jsonl [NET,NET...]     (the named nets' sums beside the others')"""
import collections
import hashlib
import json
import math
import sys
import time

from .draw import draw
from .sketch import ROOM_EPS, VIA_COST

TRACED = ("round", "drawing", "descent", "closing", "move")     # the first word of the messages a Trace records
LEGAL_STEPS = ("drawing", "descent", "move")            # steps after which a board with no place too full has an energy
ROUND = "round"                                         # the first word of the message that ends a negotiation round
NAMES_KEPT = 40                 # changed connections named in a trace record (chosen: enough to see who cycles; the
#                                 count is always whole)
STATE_KEY_LENGTH = 12           # hex digits of a board state's key (chosen: 48 bits, no two states of a run alike)
MOST_CHANGED = 8                # connections named under a shown trace (chosen: one line)
CONNECTION_OF_NET = "/open/"    # an open connection's name is its net's, this, and a number (`topo.route`)


def kind(message):
    """The first word of a router message, without its colon: what step it reports."""
    return message.split()[0].rstrip(":") if message.split() else ""


def net_of(connection):
    return connection.rsplit(CONNECTION_OF_NET, 1)[0]


def state(w):
    """Where every connection that is in stands: its wires' paths, layer by layer, and its vias."""
    return {c: (tuple((li, tuple(w.sketches[li].wires[wid].path)) for li, wid in ws),
                tuple(sorted(at for at, _, _ in w.planted.get(c, ()))))
            for c, ws in w.wires.items()}


class Routings:
    """Which routing of the board a step belongs to: `route` may do a board twice, each time with a `Weave` of its own,
    and what a watcher remembers of the first says nothing about the second."""

    def __init__(self):
        self.count, self.weave = 0, None

    def new(self, w):
        """Is this the first step of a routing?"""
        if w is self.weave:
            return False
        self.count, self.weave = self.count + 1, w
        return True


class _Lines:
    """A watcher that writes one JSON record a line to a file, flushed at once (a run that is stopped keeps them)."""

    def __init__(self, path):
        self.file, self.start, self.routings = open(path, "w"), time.time(), Routings()

    def write(self, record):
        self.file.write(json.dumps(record) + "\n")
        self.file.flush()


class Trace(_Lines):
    def __init__(self, path):
        super().__init__(path)
        self.last, self.seen, self.step = {}, {}, 0

    def __call__(self, w, message):
        what = kind(message)
        if what not in TRACED:
            return
        if self.routings.new(w):
            self.last, self.seen = {}, {}
        now = state(w)
        changed = sorted(c for c in set(now) | set(self.last) if now.get(c) != self.last.get(c))
        key = hashlib.sha1(repr(sorted(now.items())).encode()).hexdigest()[:STATE_KEY_LENGTH]
        overfull = sum(len(sk.overfull()) for sk in w.sketches)
        record = {"step": self.step, "routing": self.routings.count, "s": round(time.time() - self.start, 1), "what": message.split(":")[0].strip(),
                  "in": len(now), "out": len(w.out()), "overfull": overfull,
                  "vias": sum(len(v) for v in w.planted.values()),
                  "sides": sum(len(path) for wires, _ in now.values() for _, path in wires),
                  "cuts": sum(len(sk.cuts) for sk in w.sketches), "rips": w.rips,
                  "changed": len(changed), "changed_names": changed[:NAMES_KEPT], "state": key,
                  "seen_at": self.seen.get(key)}
        if not overfull and what in LEGAL_STEPS:
            record["energy"], record["mm"] = (round(x, 1) for x in w.energy()[:2])
        self.seen.setdefault(key, self.step)
        self.last, self.step = now, self.step + 1
        self.write(record)


class Ledger(_Lines):
    def __init__(self, path):
        super().__init__(path)
        self.last = {}

    def __call__(self, w, message):
        if kind(message) != ROUND:
            return
        if self.routings.new(w):
            self.last = {}
        cost, paid, vias = collections.Counter(), collections.Counter(), collections.Counter()
        for c, planted in w.planted.items():
            vias[net_of(c)] += len(planted)
            cost[net_of(c)] += VIA_COST * len(planted)
        overfull = remembered = idle = 0
        remembered_sum = 0.0
        for li, sk in enumerate(w.sketches):
            for wid, line in draw(sk)[0].items():
                cost[net_of(sk.wires[wid].conn)] += sum(math.dist(p, q) for p, q in zip(line, line[1:]))
            full = set()
            for place, short in sk.overfull().items():
                overfull += 1
                full.add(sk.named(place))
                for c in w._takers(li, place):      # (as the search prices room: `sketch.search`)
                    pitch = sum(w.connections[c][1:3])
                    paid[net_of(c)] += sk.present * math.ceil(short / pitch - ROOM_EPS) \
                        * (1.0 + sk.history.get(sk.named(place), 0.0))
            for place, price in sk.history.items():
                if price > 0:
                    remembered, remembered_sum, idle = remembered + 1, remembered_sum + price, idle + (place not in full)
        now = state(w)
        moved = collections.Counter(net_of(c) for c in now if now[c] != self.last.get(c))
        self.last = now
        self.write({"s": round(time.time() - self.start), "routing": self.routings.count, "what": message.split(":")[0].strip(),
                    "present": w.sketches[0].present, "overfull": overfull,
                    "cost": {n: round(v, 1) for n, v in cost.items()}, "paid": {n: round(v, 1) for n, v in paid.items()},
                    "vias": dict(vias), "moved": dict(moved), "remembered": remembered, "remembered_idle": idle,
                    "remembered_sum": round(remembered_sum, 1)})


def both(*watchers):
    """One watcher of several (None where there is none to call)."""
    watchers = [x for x in watchers if x]
    return (lambda w, message: [x(w, message) for x in watchers] and None) if watchers else None


def read(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def show_trace(records):
    lines = ["%4s %6s %-12s %3s %3s %5s %4s %5s %5s %5s %4s %7s  %s" % (
        "step", "s", "what", "in", "out", "over", "vias", "sides", "cuts", "rips", "chg", "energy", "state met at")]
    routing = 1
    for r in records:
        if r.get("routing", routing) != routing:
            routing = r["routing"]
            lines.append("routing %d of the board, from the least width" % routing)
        lines.append("%4d %6.0f %-12s %3d %3d %5d %4d %5d %5d %5d %4d %7s  %s" % (
            r["step"], r["s"], r["what"][:12], r["in"], r["out"], r["overfull"], r["vias"], r["sides"], r["cuts"],
            r["rips"], r["changed"], r.get("energy", ""), "" if r["seen_at"] is None else "step %d" % r["seen_at"]))
    often = collections.Counter(n for r in records for n in r["changed_names"])
    lines.append("most often changed: " + ", ".join("%s x%d" % nk for nk in often.most_common(MOST_CHANGED)))
    return lines


def show_ledger(records, nets=()):
    """A line a round: the named nets' sums and the others' (cost, price paid, vias, connections moved), then the
    remembered prices (places, of them no longer too full, sum)."""
    def total(d, named):
        return sum(v for n, v in d.items() if (n in nets) == named)
    lines = ["%-10s %7s %5s | %-28s | %-28s | %s" % ("round", "present", "over", "named:  cost   paid vias moved",
                                                    "others: cost   paid vias moved", "remembered: places idle sum")]
    for r in records:
        lines.append("%-10s %7.0f %5d | %12.0f %6.0f %4d %5d | %12.0f %6.0f %4d %5d | %18d %4d %6.0f" % (
            r["what"][:10], r["present"], r["overfull"],
            *(total(r[k], True) for k in ("cost", "paid", "vias", "moved")),
            *(total(r[k], False) for k in ("cost", "paid", "vias", "moved")),
            r["remembered"], r["remembered_idle"], r["remembered_sum"]))
    return lines


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) >= 2 and argv[0] == "trace":
        print("\n".join(show_trace(read(argv[1]))))
    elif len(argv) >= 2 and argv[0] == "ledger":
        print("\n".join(show_ledger(read(argv[1]), tuple(argv[2].split(",")) if len(argv) > 2 else ())))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

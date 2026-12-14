"""The whole board, zone after zone: what the command line and the flow both run.

Before each zone is placed, the free parts of the zones still to come, and of the zones before it that kept illegal
parts, stand at their zone's centre (problem.park): where the snapshot has them they would block the zone's ground
and its congestion cells. A zone is measured while the later zones stand there; once all are placed, each is measured
again where everything stands (congestion.settled).

**Sweeps.** The first time round, a zone is placed against piles: the parts of the later zones at their zones'
centres, so the parts that talk to them are drawn to a centre and not to where their partners end up. Once every
zone is placed, each is placed again on the board as it stands (SWEEPS times at most), and the new placement is
kept only if it is better than the standing one by the placer's own measure on the same problem: fewer illegal
parts, then lower energy. So the board's energy never rises, and a sweep that replaces nothing ends them. (On
the first board, one sweep took the nets' spanning length from 1504 to 1441 mm, the hand layout's being 1401; a
further sweep that kept whatever it drew went back to 1473.)
"""
from __future__ import annotations

import dataclasses
import time

from .. import snapshot as S
from . import congestion, fit, problem
from pcbweave.placer import metrics
from pcbweave.placer.board import Board
from pcbweave.placer.legalize import LEGAL_TOL
from pcbweave.placer.problem import net_weights

# times every zone is placed again on the board as it stands (chosen: the first sweep gave the gain measured above;
# a second settles what the first moved; a sweep costs one placement of every zone)
SWEEPS = 2
ENERGY_TOL = 1e-6       # mm of weighted wire: a new placement must beat the standing one by more than rounding


@dataclasses.dataclass
class Placed:
    placement: dict       # placement.json: the parts moved
    snapshot: dict        # the snapshot with them (and the zones' faces) applied
    prices: dict          # prices.json measured on the last zone's kept placement
    log: list             # per zone: the passes, the pass kept, seconds, fit, settled
    feedback: dict        # {island: {"target_fill", "why"}} for zones that kept illegal parts
    illegal: dict         # {zone: [references not legally placed]}


def standing(snapshot, board, dec, zone):
    """(illegal parts, energy) of a zone's parts where the snapshot has them, on the zone's own placement problem:
    what a new placement of the zone has to beat."""
    prob = problem.build(snapshot, board, dec["zones"], dec["access"], dec["preroutes"], zone=zone)["problem"]
    b = Board(prob, net_weights(prob))
    return sum(b.violation(i) > LEGAL_TOL for i in b.movable), metrics.score(b)["energy"]


def place_zones(snapshot, board, decisions, names, passes=congestion.PASSES, seeds=congestion.SEEDS, jobs=None,
                say=lambda line: None, first_seed=0, sweeps=SWEEPS):
    """Place the named zones in order, each on the board the one before left (names [None]: the whole board as one
    problem). decisions: {"zones", "access", "preroutes", "prices"} (documents or None). first_seed: the first of
    each pass's seeds (another value draws another placement of the same problem)."""
    dec = {k: decisions.get(k) for k in ("zones", "access", "preroutes", "prices")}
    placement, faces, log, feedback, illegal, measured, failed = {}, {}, [], {}, {}, None, []
    snap = snapshot
    for k, zone in enumerate(names):
        t = time.monotonic()
        staged = problem.park(snap, dec["zones"], names[k:] + failed) if zone else snap
        res = congestion.loop(staged, board, dec["zones"], dec["access"], dec["preroutes"], dec["prices"], zone,
                              passes, seeds, jobs=jobs, first_seed=first_seed)
        kept = res["passes"][res["kept"]]
        placement.update(kept["placement"])
        faces.update(kept["faces"])
        snap = S.apply_placement(snap, kept["placement"], kept["faces"])
        measured = kept["measured"]
        measure = fit.measure(res["problem"])
        if zone:
            feedback.update(fit.feedback(problem.find_zone(dec["zones"], zone), measure, kept["illegal"],
                                         board["placement"]["target_fill"]))
            if kept["illegal"]:
                failed.append(zone)
                illegal[zone] = sorted(kept["illegal"])
        log.append({"zone": zone, "kept": res["kept"], "seconds": round(time.monotonic() - t, 1),
                    "fit": dict(measure, verdict=fit.verdict(measure, kept["illegal"])),
                    "passes": [{k: v for k, v in p.items() if k not in ("prices_in", "measured", "placement")}
                               for p in res["passes"]]})
        for p in log[-1]["passes"]:
            say("%s pass %d%s: overflow %.2f in %d cells (all nets: %.2f, peak %.3f, %d blocked), illegal %s"
                % (zone or "board", p["iteration"], "" if p["accepted"] else " (not kept)", p["overflow"],
                   p["overfull"], p["overflow_all"], p["peak"], p["blocked"], p["illegal"] or "none"))
        say("%s: %s, %.0f s" % (zone or "board", log[-1]["fit"]["verdict"], log[-1]["seconds"]))
    for sweep in range(1, sweeps + 1 if len(names) > 1 else 1):
        replaced = 0
        for zone in names:
            t = time.monotonic()
            was = standing(snap, board, dec, zone)
            res = congestion.loop(snap, board, dec["zones"], dec["access"], dec["preroutes"], dec["prices"], zone,
                                  passes, seeds, jobs=jobs, first_seed=first_seed)
            kept = res["passes"][res["kept"]]
            now = (len(kept["illegal"]), kept["energy"])
            better = now[0] < was[0] or (now[0] == was[0] and now[1] < was[1] - ENERGY_TOL)
            if better:
                replaced += 1
                placement.update(kept["placement"])
                snap = S.apply_placement(snap, kept["placement"], kept["faces"])
                measured = kept["measured"]
                measure = fit.measure(res["problem"])
                z = problem.find_zone(dec["zones"], zone)
                for isl in z["islands"]:
                    feedback.pop(isl, None)
                feedback.update(fit.feedback(z, measure, kept["illegal"], board["placement"]["target_fill"]))
                illegal.pop(zone, None)
                if kept["illegal"]:
                    illegal[zone] = sorted(kept["illegal"])
                entry = next(e for e in log if e["zone"] == zone)
                entry["fit"] = dict(measure, verdict=fit.verdict(measure, kept["illegal"]))
            next(e for e in log if e["zone"] == zone).setdefault("sweeps", []).append(
                {"sweep": sweep, "kept": better, "illegal": [was[0], now[0]],
                 "energy": [round(was[1], 1), round(now[1], 1)], "seconds": round(time.monotonic() - t, 1)})
            say("%s sweep %d: energy %.1f -> %.1f, illegal %d -> %d%s"
                % (zone, sweep, was[1], now[1], was[0], now[0], "" if better else " (not kept)"))
        if not replaced:
            break
    if names != [None]:
        for z, m in zip(log, congestion.settled(snapshot, placement, faces, dec["zones"], names, dec["prices"]).values()):
            z["settled"] = m
            say("%s settled: overflow %.2f in %d cells (all nets: %.2f, peak %.3f)"
                % (z["zone"], m["overflow"], m["overfull"], m["overflow_all"], m["peak"]))
    return Placed(placement, snap, measured, log, feedback, illegal)

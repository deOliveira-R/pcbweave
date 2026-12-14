"""The oracle check: does every net fit the board's routing room, as judged by the global router of
pcbweave.oracle?

It reports a verdict already computed (the `oracle` decision: an oracle.json written by `python -m pcbweave.oracle`),
because the oracle itself takes seconds to tens of seconds on a full board and the report must run in seconds. Each
net that does not fit is a finding; the places that block it are printed by `python -m pcbweave.oracle` (oracle.json
has no field for them yet). oracle.json records a digest of what it judged (pcbweave.oracle.model.digest: the planned
board and the board.toml rules it read). A verdict whose digest is not that of the planned board given here was made
on another board, or with another pin map, placement, access, pre-routes or board rules: the check fails on it
rather than pass it off as this board's.

Metrics: oracle_score (tracks that find no room), oracle_unfittable (nets that do not fit), oracle_iterations,
oracle_seconds (the oracle's own run time; its target is in targets.toml).
"""
from __future__ import annotations

from pcbweave.checks import finding

OWNER = "J"
NEEDS = ("oracle",)
USES = ("board",)


# How many net names a stale-verdict finding lists (chosen: enough to recognise which board the verdict was for).
NAMES_SHOWN = 5


def run(snapshot, decisions):
    from pcbweave.oracle.model import digest, routed_nets
    from pcbweave.oracle.output import verdict
    doc = decisions["oracle"]
    metrics = {"oracle_score": doc["score"], "oracle_unfittable": len(doc["unfittable"]),
               "oracle_iterations": doc["iterations"], "oracle_seconds": doc["seconds"]}
    if doc["digest"] != digest(snapshot, decisions.get("board")):
        expected, judged = set(routed_nets(snapshot)), set(doc["nets"])
        missing, extra = sorted(expected - judged), sorted(judged - expected)
        why = ("it judged other nets than this board's: %d of its nets missing (%s), %d not on the board (%s)"
               % (len(missing), ", ".join(missing[:NAMES_SHOWN]), len(extra), ", ".join(extra[:NAMES_SHOWN]))
               if missing or extra else "it was made on another planned board (pin map, placement, access, "
               "pre-routes) or with other board.toml rules than the ones given here")
        return {"status": "fail", "summary": "oracle.json is not a verdict on this board", "metrics": metrics,
                "findings": [finding("error", "oracle.stale", "oracle.json is stale: %s" % why)]}
    findings = [finding("error", "oracle.unfittable", "%s does not fit: %.2f tracks of it find no room"
                        % (net, doc["nets"][net]["overflow"]), net=net) for net in doc["unfittable"]]
    return {"status": "fail" if doc["unfittable"] else "pass", "summary": verdict(doc), "metrics": metrics,
            "findings": findings}

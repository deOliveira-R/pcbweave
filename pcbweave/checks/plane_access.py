"""Plane access (pcbweave.plane): does every surface pad of a plane net reach its plane, and is every plane-access site
legal?

- plane_pads_uncovered: surface pads of a plane net whose locked copper on the planned board (its own, the assigned
  access.json sites, the pre-routes) reaches no via into the plane and no plated hole (pcbweave.plane.coverage;
  docs/CONTRACTS.md section 11).
  Each is an error finding.
- plane_sites_illegal: sites with owner "plane" whose via or stub the geometry kernel rejects (rule set "plan"),
  judged with every other site and pre-route on the planned board. Each is an error finding.
- plane_sites_misfit: plane sites whose via does not reach the plane from the layer of a pad it serves, or whose
  stub is not on that pad's layer. Each is an error finding. (A site with no via is a join onto another step's via: whether
  that reaches the plane is what plane_pads_uncovered counts.)
A snapshot that names a board.toml (its intent) is judged with that board's pad clearances: without the board the
check fails (plane_access.no_board) instead of judging the sites against fewer rules than they must keep.
"""
from __future__ import annotations

from pcbweave import snapshot as S
from pcbweave.checks import finding
from pcbweave.plane import coverage
from pcbweave.plane.plan import OWNER as SITE_OWNER, MissingBoard, board_rules, verify
from pcbweave.schemas import technology as T

OWNER = "F"
NEEDS = ()
USES = ("access", "board")


def run(snapshot, decisions):
    access = decisions.get("access")
    tech = T.resolve(snapshot["technology"])
    planes = coverage.plane_layers(snapshot)
    findings = []
    missing = coverage.uncovered(snapshot)
    for net, pads in missing.items():
        for p in pads:
            ref, i = p
            pad = snapshot["parts"][ref]["pads"][i]
            findings.append(finding("error", "plane_access.uncovered",
                                    "%s (%s) does not reach the %s plane: no via or plated hole on its copper"
                                    % (coverage.pad_name(snapshot, p), net, "/".join(planes[net])),
                                    part=ref, pad=[ref, i], pin=pad["number"], net=net, at=[pad["x"], pad["y"]],
                                    layer=pad["layers"][0]))
    mine = [s for s in (access or {}).get("sites", ()) if s["owner"] == SITE_OWNER]
    misfit = 0
    for s in mine:
        span = None if S.is_lane(s) else S.via_span(snapshot, tech["via_types"][s["via_type"]]["layers"])
        for ref, i in s["serves"]:
            pad = snapshot["parts"][ref]["pads"][i]
            layer = pad["layers"][0]
            wrong = []
            if span is not None and (layer not in span or not set(planes.get(s["net"], ())) & set(span)):
                wrong.append("its via %s does not join %s to the plane" % (s["via_type"], layer))
            if s["stub"] and s["stub"]["layer"] != layer:
                wrong.append("its stub is on %s, the pad on %s" % (s["stub"]["layer"], layer))
            if wrong:
                misfit += 1
                findings.append(finding("error", "plane_access.misfit", "site %s for %s: %s" % (
                    s["id"], coverage.pad_name(snapshot, (ref, i)), "; ".join(wrong)), site=s["id"], part=ref,
                    pad=[ref, i]))
    illegal, judged = [], True
    if mine:
        try:
            pad_clearance = board_rules(snapshot, decisions.get("board"))
        except MissingBoard as e:
            judged = False
            findings.append(finding("error", "plane_access.no_board", "plane sites not judged: %s" % e))
    if mine and judged:
        illegal = verify(snapshot, tech, mine, pad_clearance)
        at = {s["id"]: s for s in mine}
        for bad in illegal:
            findings.append(finding("error", "plane_access.illegal_site", "site %s breaks a rule: %s" % (
                bad["site"], "; ".join(bad["violations"])), site=bad["site"],
                at=S.site_on_board(snapshot, at[bad["site"]])[0]))
    n_missing = sum(len(v) for v in missing.values())
    metrics = {"plane_pads": sum(len(coverage.surface_pads(snapshot, n)) for n in planes),
               "plane_pads_uncovered": n_missing, "plane_sites": len(mine), "plane_sites_illegal": len(illegal),
               "plane_sites_misfit": misfit}
    ok = not findings
    summary = ("every plane pad reaches its plane; %d plane sites, all legal" % len(mine) if ok else
               "%d plane pads uncovered, %d illegal and %d misfit plane sites%s" % (
                   n_missing, len(illegal), misfit, "" if judged else
                   ", sites not judged (board.toml %r not given)" % snapshot["intent"]))
    return {"status": "pass" if ok else "fail", "summary": summary, "metrics": metrics, "findings": findings}

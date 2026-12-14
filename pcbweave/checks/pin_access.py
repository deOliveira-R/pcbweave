"""Pin access: does every MCU signal that must change face have a legal via next to its pin, and does the pin map
obey every pin rule? (The escape planner's check, pcbweave.escape.)

It verifies a pin map and its access sites independently of how they were made, on the planned board (the pin map
and every other decision already on it, pcbweave.snapshot.planned; a pin map that would cut a board net off its pin
cannot be planned at all, and the report says so in place of every check):
- with board.toml given, the pin rules of the part's pin file and the intent are checked one by one
  (pcbweave.escape.rules.violations): function, FDCAN pair, EXTI line, fixed and avoided pins. Without board.toml the
  rules are not checked (a warning says so) and only the access is judged;
- a signal changes face when another pad of its net has copper only on the opposite outer layer; such a signal
  needs an access site (any owner) that serves its pad with its net;
- with board.toml given, a part with an escape route and no `[mcu.<ref>]` (its pins fixed, a connector or debug
  footprint) needs such a site for every pad its route escapes (the route's `pads`, else every pad with a net),
  whatever face the net goes to: the escape route says the pad leaves by a via;
- every access site, reserved ones included (as the copper they will become), is judged with its stub by the
  geometry kernel with the planning rules against all locked copper, the other sites included: a site that breaks a
  rule does not count. Every escape site of a part the check looks at (its lanes and plane vias included) that
  breaks a rule is reported, whatever its pad needs;
- a site counts for a face-changing pad only when it has a via (a lane, docs/CONTRACTS.md section 7, changes no
  face) and copper of its net joins the pad to that via: the stub (on a layer of the pad, from the pad to the via),
  the via standing in the pad, or locked tracks of the net (a pre-route the site joins). A stub that stops short, or
  lies on a layer the pad is not on, joins nothing.

Metrics: `pin_access_missing` (face-changing signals and fixed parts' pads to escape with no legal, joined site,
targets.toml), `pin_rules_broken` (rules of the pin file and intent; null when board.toml is not given),
`face_changing`, `sites_illegal` (escape sites, vias and lanes, of any part with a pin map or a fixed part's escape
route, that break a rule), `sites_unjoined` (escape via sites whose via is not joined to the pin they serve).
"""
from __future__ import annotations

from ..checks import finding
from ..escape import rules as R
from ..escape.board import changes_face, fixed_pads
from ..escape.planner import OWNER as ESCAPE_OWNER
from ..geometry import Kernel, pad_clearances
from ..geometry.kernel import GEOM_EPS
from ..geometry.primitives import core_distance
from ..schemas.technology import resolve
from ..snapshot import is_lane, load_pin_file, origins, planned

OWNER = "E"
NEEDS = ("pinmap", "access")
USES = ("board",)
SHOWN_VIOLATIONS = 3        # a finding about an illegal site names this many of its violations


def _as_laid(access):
    """access.json with every site laid: the check judges reserved sites as the vias they will become."""
    return dict(access, sites=[dict(x, status="assigned") for x in access["sites"]])


def _touch(a, b):
    """Do two copper items (geometry Items) of one net touch on a layer they share?"""
    if not (a.layers & b.layers):
        return False
    if a.core_kind == "polygon":
        a, b = b, a
    return core_distance(a.core_kind, a.core, b.core_kind, b.core) - a.radius - b.radius <= GEOM_EPS


def _joined(board, net, pad, via):
    """Is the via (its key) joined to the pad ((ref, index)) by copper of the net: tracks and vias only, from the pad
    outwards (a search over the net's locked copper)?"""
    items = [it for it in board.copper if it.net == net and it.kind in ("track", "via")]
    todo, seen = [board.pad_items[pad]], set()
    while todo:
        a = todo.pop()
        for n, b in enumerate(items):
            if n not in seen and _touch(a, b):
                if b.key == via:
                    return True
                seen.add(n)
                todo.append(b)
    return False


def run(snapshot, decisions):
    pinmap, access, board = decisions["pinmap"], decisions["access"], decisions.get("board")
    findings = []
    pin_files = {ref: load_pin_file(m["pin_file"]) for ref, m in pinmap["parts"].items()}
    tech = resolve(snapshot["technology"])
    laid = _as_laid(access)
    judged = planned(snapshot, access=laid, technology=tech)
    where = origins(judged, laid, technology=tech)["sites"]
    kernel = Kernel(judged, tech, copper="locked", rule_set="plan", pad_clearance=pad_clearances(board))

    verdict = {}
    for site in access["sites"]:
        w = where[site["id"]]
        vs = ([] if w["via"] is None else [kernel.existing_via(w["via"])]) + \
            [kernel.existing_track(n) for n in w["tracks"]]
        verdict[site["id"]] = [x for v in vs for x in v.violations]

    counts = dict(missing=0, illegal=0, unjoined=0)
    reported = set()

    def judged(s, ref, net, pin):
        """Record a finding (once) when site s breaks a rule; is it legal?"""
        if verdict[s["id"]] and s["id"] not in reported:
            reported.add(s["id"])
            if s["owner"] == ESCAPE_OWNER:
                counts["illegal"] += 1
            shown = "; ".join("%s against %s (%.3f mm)" % (x.rule, x.obstacle, x.margin)
                              for x in verdict[s["id"]][:SHOWN_VIOLATIONS])
            findings.append(finding("error", "pin_access.illegal_site", "%s: site %s breaks a rule: %s"
                                    % (net, s["id"], shown), part=ref, net=net, pin=pin, site=s["id"]))
        return not verdict[s["id"]]

    def served(ref, net, pin, pads):
        """Does a legal via site, joined to one of these pads by copper of the net, serve them? Records a finding
        for every via site serving them that is illegal or not joined, and one when no site is good."""
        serving = [s for s in access["sites"] if s["net"] == net and not is_lane(s)
                   and any([ref, i] in s["serves"] for i in pads)]
        joined = {s["id"]: any(_joined(kernel.board, net, (ref, i), ("via", where[s["id"]]["via"]))
                               for i in pads if [ref, i] in s["serves"]) for s in serving}
        good = [s for s in serving if judged(s, ref, net, pin) and joined[s["id"]]]
        for s in serving:
            if not joined[s["id"]]:
                if s["owner"] == ESCAPE_OWNER:
                    counts["unjoined"] += 1
                findings.append(finding("error", "pin_access.unjoined_site", "%s: the via of site %s is not joined "
                                        "to pin %s by copper of the net (its stub stops short or is on another "
                                        "layer)" % (net, s["id"], pin), part=ref, net=net, pin=pin, site=s["id"]))
        if not good:
            counts["missing"] += 1
        return bool(good)

    broken = changing = 0
    for ref, m in pinmap["parts"].items():
        assignment = {a["net"]: a["pin"] for a in m["assignments"]}
        mcu = None if board is None else board["mcu"].get(ref)
        if board is None:
            findings.append(finding("warning", "pin_access.rules_unchecked", "no board.toml: %s's pin rules are not "
                                    "checked" % ref, part=ref))
        elif mcu is None:
            findings.append(finding("error", "pin_access.no_intent", "%s has a pin map but no [mcu.%s] in board.toml"
                                    % (ref, ref), part=ref))
            broken += 1
        else:
            for net, message in R.violations(pin_files[ref], mcu, assignment):
                findings.append(finding("error", "pin_access.rule", "%s %s" % (net, message), part=ref, net=net,
                                        pin=assignment.get(net)))
                broken += 1
        part = snapshot["parts"][ref]
        ids = {s["id"] for s in access["sites"]}
        for a in m["assignments"]:
            if a["escape"] is not None and a["escape"] not in ids:
                findings.append(finding("error", "pin_access.unknown_site", "%s: its escape %s is not in access.json"
                                        % (a["net"], a["escape"]), part=ref, net=a["net"], site=a["escape"]))
            pads = [i for i, q in enumerate(part["pads"]) if q["number"] == a["pin"]]
            if not pads or not changes_face(snapshot, ref, a["net"]):
                continue
            changing += 1
            if not served(ref, a["net"], a["pin"], pads):
                findings.append(finding("error", "pin_access.no_site", "%s (pin %s) changes face and has no legal "
                                        "via site" % (a["net"], a["pin"]), part=ref, net=a["net"], pin=a["pin"],
                                        pad=[ref, pads[0]]))

    # parts whose pins are fixed (an escape route, no [mcu.<ref>]): every pad to escape needs its via
    fixed = [r for r in (board or {}).get("routes", []) if r["kind"] == "escape"
             and r["part"] not in pinmap["parts"] and r["part"] not in board.get("mcu", {})]
    escaped = 0
    for route in fixed:
        ref, part = route["part"], snapshot["parts"][route["part"]]
        for n in fixed_pads(part, route):
            pads = [i for i, q in enumerate(part["pads"]) if q["number"] == n and q["layers"]]
            net = part["pads"][pads[0]]["net"] if pads else None
            escaped += 1
            if not pads or not served(ref, net, n, pads):
                findings.append(finding("error", "pin_access.no_site", "%s pad %s (%s) has no legal via site of "
                                        "its escape route %s" % (ref, n, net, route["id"]), part=ref, net=net, pin=n))
    # every other escape site of the parts looked at: the lanes, the plane pins' ways down, the vias of pins that
    # stay on their face
    looked = set(pinmap["parts"]) | {r["part"] for r in fixed}
    for s in access["sites"]:
        if s["owner"] == ESCAPE_OWNER and s["serves"] and s["serves"][0][0] in looked:
            ref, i = s["serves"][0]
            judged(s, ref, s["net"], snapshot["parts"][ref]["pads"][i]["number"])
    missing, illegal, unjoined = counts["missing"], counts["illegal"], counts["unjoined"]
    status = "fail" if any(f["severity"] == "error" for f in findings) else "pass"
    return {"status": status,
            "summary": "%d of %d face-changing signals and fixed pads to escape without a legal via site; %s"
                       % (missing, changing + escaped, "%d pin rules broken" % broken if board is not None
                          else "pin rules not checked (no board.toml)"),
            "metrics": {"pin_access_missing": missing, "pin_rules_broken": broken if board is not None else None,
                        "face_changing": changing, "sites_illegal": illegal, "sites_unjoined": unjoined},
            "findings": findings}

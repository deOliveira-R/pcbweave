"""The steps of the flow, in the method's order. Each is a function of the flow: it reads the planned board and the
decisions it needs, writes its own decisions with `flow.put`, and returns (a one-line summary, its problems).

A problem is something the step could not do within its rules (an intent with no legal path, a pad with no via site,
a zone that does not fit). It is recorded, not hidden: the report and the campaign judge the board that results.
"""
from __future__ import annotations

import dataclasses

from .. import floorplan, oracle, templates
from .. import snapshot as S
from ..escape import planner
from ..finish import current
from ..placement import congestion, whole
from ..plane.plan import OWNER as PLANE_OWNER
from ..plane.plan import plan as plan_plane
from ..preroute import derive as preroute
from ..report.build import build as build_report
from ..report.build import write as write_report
from ..schemas.technology import resolve
from . import REPLAN_ROUNDS, SETTLE_ROUNDS, StepFailed


@dataclasses.dataclass(frozen=True)
class Step:
    """One step: the decision kinds it writes, and the owners of the access sites it writes (access.json is shared:
    each step replaces only the sites of its own owners)."""
    name: str
    writes: tuple
    run: object
    sites: tuple = ()


def _floorplan(flow, lowered=None):
    """lowered: {island: target fill} handed back by placement; the plan keeps every value lowered before."""
    previous = flow.get("zones")
    if lowered:
        previous = dict(previous, island_target_fill=dict(previous.get("island_target_fill", {}), **lowered))
    r = floorplan.plan(flow.planned(), flow.board, flow.get("access"), previous, flow.get("preroutes"))
    flow.put("zones", r.zones)
    fullest = max(r.zones["zones"], key=lambda z: z["fill"] / z["target_fill"])
    return ("%d zones, fullest %s at %.2f of its target %.2f"
            % (len(r.zones["zones"]), fullest["name"], fullest["fill"], fullest["target_fill"]),
            r.breakdown["problems"])


def _escape_parts(flow):
    """The parts with an escape route in board.toml, with its template from pcbweave/templates: the MCUs (their pin
    map free, [mcu.<ref>]) and the parts whose pins are fixed."""
    snap, tech = flow.base, resolve(flow.base["technology"])
    out = []
    for route in flow.board.get("routes", []):
        if route["kind"] != "escape":
            continue
        fits = {t["name"]: t for t in templates.for_footprint(snap["parts"][route["part"]]["footprint"], tech)}
        if route["template"] not in fits:
            raise StepFailed("route %s: template %s does not fit %s on this technology"
                             % (route["id"], route["template"], route["part"]))
        out.append((route["part"], fits[route["template"]]))
    return out


def _escape(flow, placed, keep=False):
    """One pass of the escape plan for every part that has one. keep: the pin map is final, only the ways out are
    planned. A part with a fixed pin map plans its ways out on the board with the pin map applied (its signals'
    destinations are where the pin map put them) and writes no pin map. Returns (summary, problems, signals
    moved)."""
    notes, problems, moved = [], [], []
    before = flow.get("pinmap")
    for ref, template in _escape_parts(flow):
        kw = dict(placed=placed, zones=None if placed else flow.get("zones"), access=flow.get("access"),
                  preroutes=flow.get("preroutes"), hint=before, stay=before if placed else None, keep=keep)
        free = ref in flow.board.get("mcu", {})
        view = flow.planned("pinmap", "access", "preroutes") if free else flow.planned("access", "preroutes")
        try:
            r = planner.plan(view, flow.board, ref, template, **kw)
        except planner.Infeasible as e:      # no plan: the relaxed plan only names the signals with no way out
            try:
                r = planner.plan(view, flow.board, ref, template, allow_missing=True, **kw)
            except (planner.Infeasible, planner.TimedOut) as e2:
                raise StepFailed("%s: no escape plan (%s; relaxed: %s)" % (ref, e, e2))
            raise StepFailed("%s: no way out for %s (%s)" % (ref, ", ".join(r.stats["missing"]), e))
        except planner.TimedOut as e:
            raise StepFailed("%s: %s" % (ref, e))
        if free:
            flow.put("pinmap", r.pinmap)
        flow.put("access", r.access)
        moved += r.stats["moved"]
        notes.append("%s: %d face-changing signals, %d vias (%d to the plane), %d lanes, %d joins, %.1f mm, %s"
                     % (ref, len(r.stats["face_changing"]), r.stats["sites"], r.stats["plane_vias"], r.stats["lanes"],
                        r.stats["joins"], r.objective_mm, r.status) if free else
                     "%s: %d pads to vias, %.1f mm, %s" % (ref, r.stats["sites"], r.objective_mm, r.status))
    return "; ".join(notes) or "no part has an escape route", problems, moved


def _escape_first(flow):
    summary, problems, _ = _escape(flow, placed=False)
    return summary, problems


PAD_FIELDS = ("through", "pad", "pads", "from", "to", "covers")      # the fields of a route that name pads (REF.PAD)


def _route_parts(route):
    """The parts a routing intent names: those of its pads, and its `parts`."""
    names = []
    for key in PAD_FIELDS:
        value = route.get(key, [])
        names += [value] if isinstance(value, str) else list(value)
    return {n.split(".")[0] for n in names} | set(route.get("parts", []))


def _fixed_intents(flow):
    """The routing intents whose parts are all fixed, derived on the board with no free part placed: (preroutes,
    their via sites held as reserved sites, the log). It is the copper decided before placement, and what any
    placement plans around. Derived once per pin map (a fixed part's pins can carry other signals after it moves)."""
    pinmap = flow.get("pinmap") or {"parts": {}}
    key = sorted((ref, a["net"], a["pin"]) for ref, part in pinmap["parts"].items() for a in part["assignments"])
    if flow.memo.get("fixed_intents", (None, None))[0] != key:
        snap = flow.base
        kinds = preroute.COPPER_KINDS + ("keepout_under",)
        routes = [r for r in flow.board.get("routes", []) if r["kind"] in kinds and _route_parts(r) and
                  all(ref in snap["parts"] and snap["parts"][ref]["fixed"] for ref in _route_parts(r))]
        without = ("access", "preroutes") + (() if "placement" in flow.given else ("placement",))
        empty = {"schema": preroute.ACCESS_SCHEMA, "technology": snap["technology"], "sites": []}
        pre, mine, log = preroute.derive(flow.planned(*without), flow.board, empty, only=[r["id"] for r in routes])
        flow.memo["fixed_intents"] = (key, (pre, [dict(s, status="reserved") for s in mine["sites"]], log))
    return flow.memo["fixed_intents"][1]


def _before_placement(flow):
    """Put the board's copper back to what was decided before placement: the fixed parts' intents and the escape
    plan's sites. Everything a step derived on a placement (the pre-routes on the placed board, their sites, the
    plane's sites) is void once parts move, and is derived again after."""
    pre, held, _ = _fixed_intents(flow)
    access = flow.get("access") or {"schema": preroute.ACCESS_SCHEMA, "technology": flow.base["technology"],
                                    "sites": []}
    kept = [s for s in access["sites"] if s["owner"] not in (preroute.OWNER, PLANE_OWNER)]
    flow.put("preroutes", pre)
    flow.put("access", dict(access, sites=kept + held))


def _reserve(flow):
    """What the intents decide before placement: every routing intent whose parts are all fixed (a crystal's pair to
    its fixed crystal, a via in a fixed part's exposed pad, vias beside a fixed power pad) is derived now. Its
    tracks are pre-routes from here on, so the first escape pass plans around them; its via sites are held as
    reserved sites, so placement keeps both faces clear of them. (Planned after the escape pass, the crystal's
    pre-route cut the lane reserved for the reset pin.) The pre-route step derives every intent again on
    the placed board. An intent that cannot be derived yet (its pin's signal may still move) is left for then."""
    _before_placement(flow)
    pre, held, log = _fixed_intents(flow)
    done = sum(e["status"] == "ok" for e in log)
    return ("%d of %d intents between fixed parts derived, %d sites reserved" % (done, len(log), len(held)), [])


def _zones_in_order(flow):
    """The zones with a free part, fullest first: the tightest zone chooses its places before its neighbours."""
    free = {p["island"] for p in flow.base["parts"].values() if not p["fixed"]}
    zones = [z for z in flow.get("zones")["zones"] if free & set(z["islands"])]
    return [z["name"] for z in sorted(zones, key=lambda z: -z["fill"] / z["target_fill"])]


def _place_zones(flow, zones):
    """Place these zones in order on the board as it stands; the other zones keep their places. Returns the problems
    and the placement feedback ({island: {"target_fill", "why"}} for the zones that kept illegal parts). A given
    placement is never placed again."""
    if "placement" in flow.given:
        return [], {}
    # the placer plans around what was decided before placement, never around copper shaped by an earlier placement:
    # left standing, such copper was an obstacle no part could be placed over (a chip with 11 plane vias of the other
    # face's parts under its zone "fitted nowhere, even alone"; pre-routes laid round the chip's old place did the
    # same each time its zone was placed again)
    _before_placement(flow)
    view = flow.planned("access", "preroutes")
    r = whole.place_zones(view, flow.board, flow.decisions, zones, first_seed=flow.draw * congestion.SEEDS)
    flow.put("placement", dict(flow.get("placement") or {}, **r.placement))
    flow.note("placement", {"zones": list(zones), "draw": flow.draw, "log": r.log, "illegal": r.illegal, "feedback": r.feedback})
    problems = ["zone %s: %s not legally placed (%s)" % (z["zone"], ", ".join(r.illegal[z["zone"]]), z["fit"]["verdict"])
                for z in r.log if z["zone"] in r.illegal]
    return problems, r.feedback


def _place_legally(flow, zones):
    """Place these zones; while one of them keeps a part it could not place legally, its islands hand the floor plan a
    lower target fill, the floor plan is planned again and every zone is placed again (at most REPLAN_ROUNDS
    times). A board with a part left where it may not stand is no plan at all: the step fails. Returns
    (problems, re-plans)."""
    problems, feedback = _place_zones(flow, zones)
    rounds = 0
    while feedback and rounds < REPLAN_ROUNDS and "zones" not in flow.given:
        rounds += 1
        _floorplan(flow, {island: f["target_fill"] for island, f in feedback.items()})
        problems, feedback = _place_zones(flow, _zones_in_order(flow))
    if feedback:
        raise StepFailed("; ".join(problems) or "a zone kept a part it could not place")
    return problems, rounds


def _place(flow):
    """Place every zone (see _place_legally for a zone that cannot hold its parts)."""
    problems, rounds = _place_legally(flow, _zones_in_order(flow))
    return "%d zones placed, floor plan revised %d time(s)" % (len(_zones_in_order(flow)), rounds), problems


def _preroute(flow):
    """The routing intents on the placed board. They choose before the via sites that follow placement (plane
    access plans around the pre-routes afterwards), but not before the escape plan's ways out: those were chosen
    before placement, placement kept them clear, and a pin often has no other (a pre-route across the MCU's ring
    left an analogue input no legal via on either of its two pins, and the plan stopped in the settle step).
    So the intents are derived with every way out of the escape plan standing as copper of its net,
    held ones too."""
    access = flow.get("access") or {"schema": preroute.ACCESS_SCHEMA, "technology": flow.base["technology"], "sites": []}
    others = [s for s in access["sites"] if s["owner"] != preroute.OWNER]
    ways_out = [dict(s, status=S.ASSIGNED) for s in others if s["owner"] == planner.OWNER]
    view = S.planned(flow.planned("access", "preroutes"), access=dict(access, sites=ways_out))
    mine = dict(access, sites=[s for s in access["sites"] if s["owner"] == preroute.OWNER])
    pre, mine, log = preroute.derive(view, flow.board, mine)
    flow.put("preroutes", pre)
    flow.put("access", dict(mine, sites=others + mine["sites"]))
    problems = ["%s (%s): %s" % (e["route"], e["kind"], e["note"]) for e in log if e["status"] == "failed"]
    problems += ["illegal %s: %s" % (what, v.violations[:3])
                 for what, v in preroute.verify(view, pre, mine, flow.board)]
    failed = len(problems)
    # a current path the intents do not lay would be left to the router, at its net's (signal) width
    problems += current.problems(current.check(flow.planned(), flow.board.get("rules", {}).get("current_paths", []),
                                               zones=pre.get("zones", ())))
    return ("%d intents laid, %d failed" % (sum(e["status"] == "ok" for e in log), failed), problems)


def _settle(flow):
    """The escape plan again, now towards the placed pads and around the pre-routes. A signal that moves to another
    pin changes the nets of the zones it runs to: those zones are placed again, the pre-routes are derived again on
    the new placement, and the plan is checked once more. The step always ends on an escape pass, so the ways out
    are planned on the final board: when the rounds are used up, that pass keeps the pin map as it is."""
    later = []          # problems of the placement and pre-routes of the last round
    for rounds in range(1, SETTLE_ROUNDS + 1):
        summary, problems, moved = _escape(flow, placed=True)
        if not moved:
            return "%s; settled in %d round(s)" % (summary, rounds), problems + later
        islands = {flow.base["parts"][ref]["island"] for net in moved for ref, _ in flow.base["nets"][net]["pads"]
                   if not flow.base["parts"][ref]["fixed"]}
        by_name = {z["name"]: z for z in flow.get("zones")["zones"]}
        later = _place_legally(flow, [z for z in _zones_in_order(flow) if islands & set(by_name[z]["islands"])])[0]
        later = later + _preroute(flow)[1]
    summary, problems, _ = _escape(flow, placed=True, keep=True)
    return "%s; pin map kept after %d round(s)" % (summary, SETTLE_ROUNDS), problems + later


def _plane(flow):
    r = plan_plane(flow.planned("access", "preroutes"), flow.get("access"), flow.get("preroutes"), flow.get("prices"),
                   flow.board)
    flow.put("access", r.access)
    problems = ["%s (%s): %s" % (u["name"], u["net"], u["reason"]) for u in r.uncovered]
    problems += ["illegal site %s: %s" % (i["site"], i["violations"][:3]) for i in r.illegal]
    return "%d plane pads to serve, %d sites, %d uncovered" % (r.stats["to_serve"], r.stats["sites"],
                                                              r.stats["uncovered"]), problems


def _oracle(flow):
    r = oracle.run(flow.planned(), flow.board)
    flow.put("prices", r.prices)
    flow.put("oracle", r.oracle)
    return r.verdict, ["%s does not fit" % n for n in r.oracle["unfittable"]]


def _report(flow):
    decisions = dict({k: v for k, v in flow.decisions.items()}, board=flow.board)
    doc = build_report(flow.base, decisions, {k: flow.work / (k + ".json") for k in flow.decisions})
    write_report(doc, flow.work)
    failed = [c for c in doc["checks"] if c["status"] in ("fail", "error")]
    return ("%d checks, %d failed" % (len(doc["checks"]), len(failed)),
            ["%s: %s" % (c["check"], c["summary"]) for c in failed])


ORDER = (Step("floorplan", ("zones",), _floorplan),
         Step("reserve", ("preroutes", "access"), _reserve, (preroute.OWNER,)),
         Step("escape", ("pinmap", "access"), _escape_first, (planner.OWNER,)),
         Step("place", ("placement",), _place),
         Step("preroute", ("preroutes", "access"), _preroute, (preroute.OWNER,)),
         Step("settle", ("pinmap", "access", "placement", "preroutes"), _settle, (planner.OWNER, preroute.OWNER)),
         Step("plane", ("access",), _plane, (PLANE_OWNER,)),
         Step("oracle", ("oracle", "prices"), _oracle),
         Step("report", (), _report))

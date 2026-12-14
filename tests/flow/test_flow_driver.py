"""The flow driver (pcbweave.flow): the order of the steps, what is recorded, given decisions, and the settle loop.
The steps themselves are tested in their own packages; here they are stand-ins, so these tests take no time."""
import json
import pathlib

import pytest

from pcbweave import flow as F
from pcbweave.flow import steps

FIXTURES = pathlib.Path(__file__).resolve().parents[2] / "fixtures"


def read(path):
    return json.loads(pathlib.Path(path).read_text())


@pytest.fixture
def base():
    return read(FIXTURES / "board1_placed/snapshot.json")


def stand_ins(monkeypatch, calls, fail=None):
    def make(step):
        def run(flow):
            calls.append(step.name)
            if step.name == fail:
                raise F.StepFailed("no way")
            return "did " + step.name, (["a problem"] if step.name == "plane" else [])
        return steps.Step(step.name, step.writes, run)
    monkeypatch.setattr(steps, "ORDER", tuple(make(s) for s in steps.ORDER))


def test_steps_run_in_order_and_are_recorded(base, tmp_path, monkeypatch):
    calls = []
    stand_ins(monkeypatch, calls)
    flow = F.run(F.start(base, {}, tmp_path), say=lambda *_: None)
    assert calls == ["floorplan", "reserve", "escape", "place", "preroute", "settle", "plane", "oracle", "report"]
    log = json.loads((tmp_path / F.FLOW_LOG).read_text())
    assert log == flow.log and [e["step"] for e in log] == calls
    assert {e["step"]: e["status"] for e in log}["plane"] == "problems"
    assert all(e["status"] == "ok" for e in log if e["step"] != "plane")


def test_a_part_of_the_order(base, tmp_path, monkeypatch):
    calls = []
    stand_ins(monkeypatch, calls)
    F.run(F.start(base, {}, tmp_path), first="place", until="settle", say=lambda *_: None)
    assert calls == ["place", "preroute", "settle"]
    with pytest.raises(ValueError):
        F.run(F.start(base, {}, tmp_path), first="route")


def test_a_failed_step_stops_the_flow(base, tmp_path, monkeypatch):
    calls = []
    stand_ins(monkeypatch, calls, fail="place")
    flow = F.run(F.start(base, {}, tmp_path), say=lambda *_: None)
    assert calls == ["floorplan", "reserve", "escape", "place"]
    assert flow.log[-1]["status"] == "failed" and flow.log[-1]["summary"] == "no way"


def test_a_step_whose_outputs_are_given_does_not_run(base, tmp_path, monkeypatch):
    calls = []
    stand_ins(monkeypatch, calls)
    given = {"placement": FIXTURES / "board1_rev_c/placement.json"}
    flow = F.run(F.start(base, {}, tmp_path, given=given), until="place", say=lambda *_: None)
    assert calls == ["floorplan", "reserve", "escape"] and flow.log[-1]["status"] == "given"
    before = json.loads(json.dumps(flow.get("placement")))
    flow.put("placement", {})                       # a given decision is never overwritten
    assert flow.get("placement") == before
    with pytest.raises(ValueError):
        F.start(base, {}, tmp_path, given={"board": "x.json"})


def test_a_resumed_flow_has_the_earlier_decisions(base, tmp_path, monkeypatch):
    calls = []
    stand_ins(monkeypatch, calls)
    first = F.start(base, {}, tmp_path, given={"placement": FIXTURES / "board1_rev_c/placement.json"})
    F.run(first, until="escape", say=lambda *_: None)
    again = F.start(base, {}, tmp_path, resume=True)
    assert again.get("placement") == first.get("placement") and again.log == first.log


def test_a_plan_taken_up_at_a_later_step_forgets_what_the_later_steps_wrote(base, tmp_path, monkeypatch):
    """Resumed from the pre-route step, the flow stands where a plan run in one go stood there: no prices, no
    oracle, no site of the plane; the escape plan's sites and the earlier decisions stay. A given decision stays."""
    site = lambda owner: {"id": owner, "owner": owner, "status": "assigned", "frame": "board", "at": [1.0, 1.0],  # noqa: E731
                          "via_type": "through_050", "net": "GND", "serves": [], "stub": None, "intent": None}
    seen = {}

    def make(step):
        def run(flow):
            if step.name == "preroute":
                seen.update(kinds=sorted(flow.decisions), owners=sorted(s["owner"] for s in flow.get("access")["sites"]))
            return "did " + step.name, []
        return steps.Step(step.name, step.writes, run, step.sites)
    monkeypatch.setattr(steps, "ORDER", tuple(make(s) for s in steps.ORDER))
    flow = F.start(base, {}, tmp_path, given={"placement": FIXTURES / "board1_rev_c/placement.json"})
    flow.decisions.update(access={"schema": steps.preroute.ACCESS_SCHEMA, "technology": base["technology"],
                                  "sites": [site(steps.planner.OWNER), site(steps.PLANE_OWNER)]},
                          prices={"stale": True}, oracle={"stale": True}, zones={"zones": []})
    (tmp_path / "oracle.json").write_text("{}")
    (tmp_path / "prices.json").write_text("{}")
    F.run(flow, first="preroute", until="preroute", say=lambda *_: None)
    assert seen == {"kinds": ["access", "placement", "zones"], "owners": [steps.planner.OWNER]}
    assert not (tmp_path / "prices.json").exists()


class Settling:
    """Stand-ins for what the settle step calls: `moves` says, per escape pass, whether a signal changed pin."""

    def __init__(self, monkeypatch, base, moves):
        self.moves, self.calls = list(moves), []
        net = next(n for n, d in sorted(base["nets"].items()) if any(not base["parts"][r]["fixed"] for r, _ in d["pads"]))
        self.net = net
        monkeypatch.setattr(steps, "_escape", self.escape)
        monkeypatch.setattr(steps, "_place_zones", lambda flow, zones: (self.calls.append("place") or ["unplaced"], {}))
        monkeypatch.setattr(steps, "_preroute", lambda flow: (self.calls.append("preroute") or "", ["no path"]))
        monkeypatch.setattr(steps, "_zones_in_order", lambda flow: [])

    def escape(self, flow, placed, keep=False):
        self.calls.append("escape keep" if keep else "escape")
        return "planned", [], ([] if keep or not self.moves.pop(0) else [self.net])


def settle(base, tmp_path):
    flow = F.start(base, {}, tmp_path)
    flow.decisions["zones"] = {"zones": []}
    return steps._settle(flow)


def test_settle_stops_when_no_signal_moves(base, tmp_path, monkeypatch):
    s = Settling(monkeypatch, base, [False])
    summary, problems = settle(base, tmp_path)
    assert s.calls == ["escape"] and problems == [] and "settled in 1 round" in summary


def test_settle_keeps_the_problems_of_the_last_placement(base, tmp_path, monkeypatch):
    s = Settling(monkeypatch, base, [True, False])
    summary, problems = settle(base, tmp_path)
    assert s.calls == ["escape", "place", "preroute", "escape"]
    assert problems == ["unplaced", "no path"] and "settled in 2 round" in summary


def test_settle_always_ends_on_an_escape_pass(base, tmp_path, monkeypatch):
    """A pin map that keeps moving (seen on board1): the rounds are used up after a placement and pre-routes the
    via sites have not seen. The last pass plans the ways out again with the pin map kept."""
    s = Settling(monkeypatch, base, [True] * F.SETTLE_ROUNDS)
    summary, problems = settle(base, tmp_path)
    assert s.calls == ["escape", "place", "preroute"] * F.SETTLE_ROUNDS + ["escape keep"]
    assert "pin map kept" in summary and problems == ["unplaced", "no path"]


def test_a_zone_that_keeps_an_illegal_part_sends_the_floor_plan_back(base, tmp_path, monkeypatch):
    """A placement that leaves a part where it may not stand is never passed on: the floor plan gets the lower
    target fill and everything is placed again; when that does not help, the step fails."""
    calls, lowered = [], []
    outcomes = [(["zone z: Q1 not legally placed"], {"a": {"target_fill": 0.4, "why": "x"}}), ([], {})]
    monkeypatch.setattr(steps, "_place_zones", lambda flow, zones: (calls.append(list(zones)) or outcomes.pop(0)))
    monkeypatch.setattr(steps, "_floorplan", lambda flow, fills=None: lowered.append(fills))
    monkeypatch.setattr(steps, "_zones_in_order", lambda flow: ["z", "y"])
    flow = F.start(base, {}, tmp_path)
    assert steps._place_legally(flow, ["z"]) == ([], 1)
    assert calls == [["z"], ["z", "y"]] and lowered == [{"a": 0.4}]
    stuck = (["zone z: Q1 not legally placed"], {"a": {"target_fill": 0.3, "why": "x"}})
    monkeypatch.setattr(steps, "_place_zones", lambda flow, zones: stuck)
    with pytest.raises(F.StepFailed, match="Q1 not legally placed"):
        steps._place_legally(flow, ["z"])
    assert len(lowered) == 1 + F.REPLAN_ROUNDS


def test_a_draw_places_with_other_seeds(base, tmp_path, monkeypatch):
    """Draw n of a plan gives placement the seeds after those of draw n - 1; nothing else changes."""
    seen = []

    def place_zones(view, board, decisions, zones, first_seed=0):
        seen.append(first_seed)
        return steps.whole.Placed({}, view, None, [], {}, {})
    monkeypatch.setattr(steps.whole, "place_zones", place_zones)
    monkeypatch.setattr(steps, "_before_placement", lambda flow: None)
    for draw in (0, 2):
        steps._place_zones(F.start(base, {}, tmp_path / str(draw), draw=draw), ["z"])
    assert seen == [0, 2 * steps.congestion.SEEDS]


def test_intents_are_derived_with_the_escape_plans_ways_out_standing(base, tmp_path, monkeypatch):
    """The pre-route step hands the derivation a board on which every way out of the escape plan is copper of its
    net, a held one too; the sites of the other steps are set aside."""
    net = sorted(n for n in base["nets"] if n not in base["plane_nets"])[0]
    site = lambda owner, at, status: {"id": owner + status, "owner": owner, "status": status, "frame": "board",  # noqa: E731
                                      "at": at, "via_type": "through_050", "net": net, "serves": [], "stub": None,
                                      "intent": None}
    held, taken, plane = [1.0, 1.0], [2.0, 1.0], [3.0, 1.0]
    flow = F.start(base, {}, tmp_path)
    flow.decisions["access"] = {"schema": steps.preroute.ACCESS_SCHEMA, "technology": base["technology"],
                                "sites": [site(steps.planner.OWNER, held, "reserved"),
                                          site(steps.planner.OWNER, taken, "assigned"),
                                          site(steps.PLANE_OWNER, plane, "assigned")]}
    seen = {}

    def derive(view, board, mine):
        seen["vias"] = sorted(v["at"] for v in view["vias"] if v["net"] == net and v["at"] in (held, taken, plane))
        return {"schema": "pcbweave-preroutes/1", "tracks": [], "vias": []}, mine, []
    monkeypatch.setattr(steps.preroute, "derive", derive)
    monkeypatch.setattr(steps.preroute, "verify", lambda *a: [])
    monkeypatch.setattr(F.Flow, "put", lambda self, kind, doc: self.decisions.__setitem__(kind, doc))
    steps._preroute(flow)
    assert seen["vias"] == [held, taken]
    assert len(flow.get("access")["sites"]) == 3

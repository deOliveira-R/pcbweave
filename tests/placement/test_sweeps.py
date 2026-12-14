"""The sweeps of whole.place_zones: once every zone is placed, each is placed again on the board as it stands and the
new placement is kept only if it beats the standing one. The placer is a stand-in here (scripted energies), so the
rule is tested and not the annealer."""
import pytest

from pcbweave.placement import congestion, fit, problem, whole

from .conftest import intent


class Script:
    """congestion.loop and whole.standing as stand-ins. `draws`: the (illegal count, energy) each placement comes
    out with, in the order zones are placed; `stands`: what whole.standing answers, in the order it is asked (once
    per zone and sweep)."""

    def __init__(self, monkeypatch, snapshot, draws, stands=()):
        self.draws, self.stands, self.placed = list(draws), list(stands), []
        self.ref = sorted(r for r, p in snapshot["parts"].items() if not p["fixed"])[0]
        part = snapshot["parts"][self.ref]
        self.at = [part["x"], part["y"], int(part["rotation"])]
        monkeypatch.setattr(problem, "park", lambda snap, zones, names: snap)
        monkeypatch.setattr(problem, "find_zone", lambda zones, name: {"name": name, "islands": [name]})
        monkeypatch.setattr(congestion, "loop", self.loop)
        monkeypatch.setattr(congestion, "settled", lambda *a, **k: {})
        monkeypatch.setattr(whole, "standing", lambda snap, board, dec, zone: self.stands.pop(0))
        monkeypatch.setattr(fit, "measure", lambda prob: {"nowhere": []})
        monkeypatch.setattr(fit, "verdict", lambda measure, illegal: "stand-in")
        monkeypatch.setattr(fit, "feedback", lambda zone, measure, illegal, target:
                            {zone["name"]: {"target_fill": 0.1, "why": "x"}} if illegal else {})

    def loop(self, snap, board, zones, access, preroutes, prices, zone, passes, seeds, jobs=None, first_seed=0):
        bad, energy = self.draws.pop(0)
        self.placed.append(zone)
        return {"kept": 0, "problem": None, "passes": [{
            "iteration": 0, "accepted": True, "illegal": [self.ref] * bad, "energy": energy, "overflow": 0.0,
            "overfull": 0, "overflow_all": 0.0, "peak": 0.0, "blocked": 0, "faces": {}, "measured": None,
            "placement": {self.ref: self.at}}]}


def run(monkeypatch, qfn16, draws, stands, sweeps=whole.SWEEPS):
    s = Script(monkeypatch, qfn16, draws, stands)
    return s, whole.place_zones(qfn16, intent(), {}, ["a", "b"], sweeps=sweeps)


def test_a_sweep_keeps_only_what_is_better(qfn16, monkeypatch):
    # first time round: a 10, b 20. Sweep 1: a draws 12 (worse), b draws 15 (better). Sweep 2: nothing better.
    s, r = run(monkeypatch, qfn16, [(0, 10.0), (0, 20.0), (0, 12.0), (0, 15.0), (0, 10.0), (0, 15.0)],
               [(0, 10.0), (0, 20.0), (0, 10.0), (0, 15.0)])
    assert s.placed == ["a", "b"] * 3
    a, b = r.log
    assert [x["kept"] for x in a["sweeps"]] == [False, False] and [x["kept"] for x in b["sweeps"]] == [True, False]
    assert b["sweeps"][0]["energy"] == [20.0, 15.0]


def test_sweeps_end_when_one_replaces_nothing(qfn16, monkeypatch):
    s, r = run(monkeypatch, qfn16, [(0, 10.0), (0, 20.0), (0, 11.0), (0, 21.0)], [(0, 10.0), (0, 20.0)])
    assert s.placed == ["a", "b"] * 2 and all(len(z["sweeps"]) == 1 for z in r.log)


def test_a_legal_placement_beats_an_illegal_one_whatever_its_energy(qfn16, monkeypatch):
    s, r = run(monkeypatch, qfn16, [(1, 10.0), (0, 20.0), (0, 30.0), (0, 25.0)], [(1, 10.0), (0, 20.0)], sweeps=1)
    assert r.log[0]["sweeps"][0]["kept"] and r.illegal == {} and r.feedback == {}


def test_one_zone_or_the_whole_board_is_not_swept(qfn16, monkeypatch):
    s = Script(monkeypatch, qfn16, [(0, 10.0)])
    whole.place_zones(qfn16, intent(), {}, ["a"])
    assert s.placed == ["a"]

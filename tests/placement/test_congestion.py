"""The congestion loop: the zone overflow, the convergence criterion, prices that accumulate, the zone's window."""
import numpy as np
import pytest

from pcbweave import schemas
from pcbweave.geometry import Kernel, raster, rudy
from pcbweave.placement import congestion

from .conftest import QUICK, intent, read

SEEDS = 2


@pytest.mark.parametrize("name", ["qfn16_lower_face.json", "plane_pads.json"])     # plane_pads has blocked cells
def test_measure_matches_the_kernel(name):
    snap = read(name)
    grid = congestion.grid_for(snap)
    m = congestion.measure(snap, grid)
    cap = raster.capacity(Kernel(snap, copper="locked"), grid, layers=congestion.routing_layers(snap))
    total = sum(cap.values())
    demand = rudy.rudy(snap, grid)
    open_cells = total > 0
    assert m["peak"] == pytest.approx(float((demand[open_cells] / total[open_cells]).max()))
    assert m["blocked"] == int(((total == 0) & (demand > 0)).sum())
    assert (m["peak"] > 1) == (m["overfull"] > 0)           # the peak is above 1 exactly when a cell is over-full
    over = np.maximum(demand - total, 0)[open_cells].sum()
    assert m["overflow"] == m["overflow_all"] == pytest.approx(float(over))     # every net is the zone's
    assert m["overfull"] == int(((demand > total) & open_cells).sum())
    assert m["raise"] == pytest.approx(np.where(open_cells, np.maximum(demand - total, 0), 0)
                                       / np.maximum(total, rudy.CAPACITY_FLOOR))
    schemas.validate("prices", m["prices"])
    assert set(m["prices"]["layers"]) == set(congestion.routing_layers(snap))   # a plane layer carries no routing


@pytest.mark.parametrize("name", ["qfn16_lower_face.json", "plane_pads.json"])
def test_zone_overflow_is_what_the_zone_adds(name):
    """The zone overflow is every net's overflow less the baseline (the other nets, the zone's parts absent): none
    when nothing moves, all of it without a baseline, and never more than every net's overflow."""
    snap = read(name)
    grid = congestion.grid_for(snap)
    nothing = congestion.measure(snap, grid, base=congestion.baseline(snap, grid, []))
    assert nothing["overflow"] == 0 and nothing["overfull"] == 0 and not nothing["raise"].any()
    moving = [r for r, p in snap["parts"].items() if not p["fixed"]][:3]
    some = congestion.measure(snap, grid, base=congestion.baseline(snap, grid, moving))
    assert 0 <= some["overflow"] <= some["overflow_all"] + 1e-9
    assert some["peak"] == nothing["peak"] and some["overflow_all"] == nothing["overflow_all"]
    base = congestion.baseline(snap, grid, moving)
    assert (base >= 0).all()


def test_window_counts_only_the_zone(qfn16):
    grid = congestion.grid_for(qfn16)
    whole = congestion.measure(qfn16, grid)
    corner = congestion.measure(qfn16, grid, [[0, 0], [1, 0], [1, 1], [0, 1]])
    assert corner["overfull"] <= whole["overfull"] and corner["peak"] <= whole["peak"]
    assert congestion.window_mask(grid, [[0, 0], [1, 0], [1, 1], [0, 1]]).sum() == 4     # 0.5 mm cells


class Scripted:
    """Stand-ins for congestion.place and congestion.measure: each pass's result (illegal parts, zone overflow) comes
    from a script, and what the loop hands the placer is recorded."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def place(self, prob, blocks=None, rows=(), seeds=1, recipe=None, jobs=None, first_seed=0):
        k = len(self.calls)
        self.calls.append({"recipe": recipe, "start": {r: (p["x"], p["y"], p["rot"]) for r, p in prob["parts"].items()
                                                       if not p["fixed"]}, "prices": prob.get("prices")})
        placement = {r: [p["x"] + k + 1.0, p["y"], p["rot"]] for r, p in prob["parts"].items()}
        illegal = ["R1"] * self.script[k][0]
        return {"placement": placement, "illegal": illegal, "rows": {}, "rows_not_searched": [], "turned": {},
                "score": {"energy": 1.0}, "seed": 0}

    def measure(self, snapshot, grid, polygon=None, base=None, iteration=0):
        overflow = self.script[iteration][1]
        raise_ = np.full(grid.shape, overflow)
        return {"peak": 1.0, "blocked": 0, "overflow": overflow, "overfull": int(overflow > 0),
                "overflow_all": overflow, "raise": raise_,
                "prices": rudy.prices_document(grid, np.zeros(grid.shape), {"F.Cu": np.ones(grid.shape)})}


@pytest.mark.parametrize("script", [
    [(0, 3.0), (0, 5.0), (0, 1.0)],          # a worse pass is not kept, a better one is
    [(2, 0.0), (0, 4.0), (0, 4.5)],          # legality first, then the overflow
    [(0, 2.0), (0, 2.0), (0, 1.0)],          # a tie does not replace the kept placement
    [(0, 2.0), (0, 0.0), (0, 9.0)],          # overflow 0: the loop stops
])
def test_loop_converges(monkeypatch, script):
    """The module's convergence criterion: the kept (illegal parts, zone overflow) never rises from pass to pass;
    every pass after the first starts warm from the kept placement; prices accumulate the kept placement's raise; the
    loop stops at overflow 0."""
    snap = read("overfull_zone.json")
    zones = read("overfull_zone.zones.json")
    fake = Scripted(script)
    monkeypatch.setattr(congestion, "place", fake.place)
    monkeypatch.setattr(congestion, "measure", fake.measure)
    out = congestion.loop(snap, intent(), zones, zone="crowd", seeds=1, recipe=QUICK)
    passes = out["passes"]
    key = lambda p: (len(p["illegal"]), p["overflow"])  # noqa: E731
    kept = [0]
    for k, p in enumerate(passes):
        assert p["iteration"] == k
        assert p["accepted"] == (k == 0 or key(p) < key(passes[kept[-1]]))
        kept.append(k if p["accepted"] else kept[-1])
    kept = kept[1:]
    assert all(key(passes[b]) <= key(passes[a]) for a, b in zip(kept, kept[1:]))       # never rises
    assert out["kept"] == kept[-1] and key(passes[out["kept"]]) == min(map(key, passes))
    for k in range(1, len(passes)):
        start = fake.calls[k]["start"]
        assert start == {r: tuple(v) for r, v in passes[kept[k - 1]]["placement"].items()}    # warm, from the kept
        assert fake.calls[k]["recipe"]["start"] == "placed" and fake.calls[0]["recipe"]["start"] == "springs"
        before = np.array(passes[k - 1]["prices_in"]["layers"]["F.Cu"]["price"])
        after = np.array(passes[k]["prices_in"]["layers"]["F.Cu"]["price"])
        raised = congestion.PRICE_RAISE * passes[kept[k - 1]]["overflow"]
        assert after == pytest.approx(before + raised)                                  # the kept's raise, added
    stops = [k for k, p in enumerate(passes) if passes[kept[k]]["overflow"] == 0]
    assert len(passes) == (stops[0] + 1 if stops else congestion.PASSES)


def test_loop_runs_on_a_board():
    """The real placer and measurement: the passes are reported and the kept one is the best of them."""
    snap = read("overfull_zone.json")
    zones = read("overfull_zone.zones.json")
    out = congestion.loop(snap, intent(), zones, zone="crowd", seeds=SEEDS, recipe=QUICK)
    passes = out["passes"]
    assert 1 <= len(passes) <= congestion.PASSES and passes[0]["accepted"]
    for p in passes:
        schemas.validate("prices", p["prices_in"])
        assert set(p["placement"]) == set(snap["parts"])
    best = min((len(p["illegal"]), p["overflow"]) for p in passes)
    assert (len(passes[out["kept"]]["illegal"]), passes[out["kept"]]["overflow"]) == best


def test_stale_copper_is_not_capacity_blockage():
    """locked_wall: a locked VCC ring joined to no pad, plus (added here) a locked track out of R1's VCC pad. With R1
    moving that track is unlocked for the measurement and the ring stays locked; with R2 moving all stays locked."""
    snap = read("locked_wall.json")
    vcc = snap["parts"]["R1"]["pads"][0]
    ring = len(snap["tracks"])
    snap["tracks"].append({"net": "VCC", "layer": "B.Cu", "width": 0.2, "start": [vcc["x"], vcc["y"]],
                           "end": [vcc["x"], 13.0], "locked": True})
    assert congestion.without_stale(snap, ["R2"]) == snap
    out = congestion.without_stale(snap, ["R1"])
    assert [t["locked"] for t in out["tracks"]] == [True] * ring + [False]


def test_bad_inputs_fail_with_named_errors():
    snap = read("overfull_zone.json")
    zones = read("overfull_zone.zones.json")
    def run(**change):
        args = dict(zones=zones, zone="crowd", seeds=1, recipe=QUICK, passes=1)
        args.update(change)
        return congestion.loop(snap, intent(), **args)
    with pytest.raises(ValueError, match="no zone 'nope'"):
        run(zone="nope")
    with pytest.raises(ValueError, match="no zones.json"):
        run(zones=None)
    with pytest.raises(ValueError, match="at least 1"):
        run(passes=0)
    with pytest.raises(ValueError, match="at least 1"):
        run(seeds=0)
    tiny = {**zones, "zones": [dict(zones["zones"][0], polygon=[[4, 4], [4.2, 4], [4.2, 4.2], [4, 4.2]])]}
    with pytest.raises(ValueError, match="no cell centre"):
        run(zones=tiny)
    empty = {**zones, "zones": [dict(zones["zones"][0], islands=["nothing"])]}
    with pytest.raises(ValueError, match="no free part"):
        run(zones=empty)

"""The campaign statistics on synthetic run records (no router, no KiCad)."""
import pytest

from pcbweave import schemas
from pcbweave.campaign import stats

from .conftest import TARGETS


def rnd(k, nets, passes=5):
    return {"round": k, "passes": passes, "unrouted": sum(nets.values()), "unrouted_nets": nets, "seconds": 1.0}


def run(k, *rounds):
    last = rounds[-1]
    return {"run": k, "seed": 100 + k, "rounds": list(rounds), "unrouted": last["unrouted"],
            "unrouted_nets": last["unrouted_nets"], "complete": last["unrouted"] == 0, "seconds": 2.0}


# Five runs of two rounds. Finals: 3, 0, 1, 2, 0 -> median 1, minimum 0, 2 of 5 complete.
# A_005 ends unrouted in runs 0, 2, 3 (3/5 = 0.6: structural); SOL in run 0 (0.2: noise); HSE only in a first round.
RUNS = [
    run(0, rnd(1, {"A_005": 4, "HSE": 1}), rnd(2, {"A_005": 2, "SOL": 1})),
    run(1, rnd(1, {"A_005": 1}), rnd(2, {})),
    run(2, rnd(1, {"A_005": 6}), rnd(2, {"A_005": 1})),
    run(3, rnd(1, {"A_005": 2, "SOL": 2}), rnd(2, {"A_005": 2})),
    run(4, rnd(1, {"SOL": 3}), rnd(2, {})),
]


def test_median_minimum_and_complete_share():
    st = stats.stats(RUNS)
    assert st["runs"] == 5
    assert st["median_unrouted"] == 1          # finals 0, 0, 1, 2, 3
    assert st["min_unrouted"] == 0
    assert st["complete_share"] == 0.4


def test_median_of_an_even_count_is_the_mean_of_the_middle_two():
    assert stats.stats(RUNS[:4])["median_unrouted"] == 1.5      # finals 0, 1, 2, 3


def test_net_failure_share_counts_runs_not_connections_and_only_final_rounds():
    share = stats.stats(RUNS)["net_failure_share"]
    assert share == {"A_005": 0.6, "SOL": 0.2}   # HSE failed only in a first round; A_005's 2 connections count once


def test_by_round_uses_every_run_never_best_of():
    by = stats.stats(RUNS)["by_round"]
    assert by == [{"round": 1, "median_unrouted": 4.0, "min_unrouted": 1},     # 5, 1, 6, 4, 3
                  {"round": 2, "median_unrouted": 1.0, "min_unrouted": 0}]


def test_a_run_without_a_later_round_is_left_out_of_that_round():
    short = RUNS + [run(5, rnd(1, {}))]
    by = stats.stats(short)["by_round"]
    assert by[1]["round"] == 2 and by[0]["min_unrouted"] == 0
    assert stats.stats(short)["runs"] == 6


def test_split_at_the_threshold_is_strictly_above():
    split = stats.split_nets({"A": 0.6, "B": 0.25, "C": 0.2, "D": 0.2500001}, 0.25)
    assert split == {"structural": {"A": 0.6, "D": 0.2500001}, "noise": {"B": 0.25, "C": 0.2}}


def test_threshold_comes_from_targets_toml():
    assert stats.load_threshold(TARGETS, "board1") == 0.25          # target: no net fails in over a quarter of runs
    own = {"targets": [{"metric": "max_net_failure_share", "board": "*", "value": 0.25},
                       {"metric": "max_net_failure_share", "board": "other", "value": 0.1}]}
    assert stats.structural_threshold(own, "other") == 0.1
    assert stats.structural_threshold(own, "board1") == 0.25
    with pytest.raises(KeyError):
        stats.structural_threshold({"targets": []}, "board1")


def side(k, status="done", errors=None, rounds=1, unrouted=0):
    """A results/run<k>.json as far as the summary reads it."""
    drc = {"errors": errors or {}, "warnings": {}, "unconnected": unrouted}
    return {"run": k, "seed": 100 + k, "status": status, "error": None if status == "done" else "stopped",
            "round0": {"drc": {"errors": {}, "warnings": {}, "unrouted": 9}},
            "rounds": [{"round": r + 1, "unrouted": unrouted, "passes": [], "warnings": []} for r in range(rounds)],
            "final_drc": drc}


def test_note_and_markdown_name_the_split():
    st = stats.stats(RUNS)
    note = stats.note(st, 0.25, [side(7, "timeout")])
    assert "A_005 0.60" in note.splitlines()[0] and "SOL 0.20" in note.splitlines()[1]
    assert "run 7 after round 1: timeout" in note
    doc = {"id": "x", "board": "b", "created": "t", "router": {"name": "freerouting", "version": "2.5.0",
                                                            "settings": {"rounds": 2, "passes": 5}},
           "variation": {"seed": 100, "kinds": ["net_order"]}, "runs": RUNS, "stats": st}
    md = stats.markdown(doc, 0.25, [])
    assert "structural (fail in more than 0.25 of 5 runs): A_005 0.60" in md and "| 1 | 0 | 40% | ? |" in md


def test_too_few_runs_are_not_split():
    """With 2 runs a net that fails once has a share of 0.5: the split would call every failing net structural."""
    assert stats.min_runs_for_split(0.25) == 4 and stats.min_runs_for_split(0.3) == 4
    st = stats.stats(RUNS[:2])
    note = stats.note(st, 0.25, [])
    assert "not split, 2 run(s)" in note and "at least 4 runs" in note and "structural (" not in note
    assert "not split" not in stats.note(stats.stats(RUNS[:4]), 0.25, [])


def test_clean_share_needs_no_drc_error_as_well_as_nothing_unconnected():
    sides = [side(0), side(1, errors={"clearance": 7}), side(2, unrouted=3), side(3)]
    assert stats.clean_share(sides) == 0.5
    assert stats.clean_share(sides + [dict(side(4), final_drc=None)]) == 0.4      # unchecked: not clean
    assert stats.clean_share([]) is None
    assert "fully routed with no DRC error: 0.50" in stats.note(stats.stats(RUNS), 0.25, sides)


def test_stats_validate_as_a_campaign():
    doc = {"schema": "pcbweave-campaign/1", "id": "synthetic", "board": "b", "created": "2026-12-03T00:00:00+00:00",
           "router": {"name": "freerouting", "version": "2.5.0", "settings": {}},
           "input": {"snapshot": "snapshot.json", "technology": {"base": "baseline_4layer", "options": []},
                     "decisions": {}},
           "variation": {"seed": 100, "kinds": ["net_order"]}, "runs": RUNS, "stats": stats.stats(RUNS)}
    schemas.validate("campaign", doc)

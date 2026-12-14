"""What a Freerouting 2.5.0 log says, read from the recorded log of the router input fixture (fixtures/router)."""
from pcbweave.campaign import routerlog

from .conftest import ROUTER_LOG

LOG = routerlog.parse(ROUTER_LOG.read_text())


def test_version_threads_and_violations_before_routing():
    assert LOG["version"] == "2.5.0"
    assert LOG["violations"] == 124             # "Board has 124 pre-existing clearance violation(s)"
    assert LOG["optimizer_threads"] == 9        # that run used the default; a campaign asks for 1


def test_every_pass_is_kept():
    assert len(LOG["passes"]) == 22
    assert LOG["passes"][0] == {"pass": 1, "seconds": 39.63, "score": 735.49, "unrouted": 59, "violations": 124}
    counts = [p["unrouted"] for p in LOG["passes"]]
    assert min(counts) == 57 and max(counts) == 82          # the unrouted count swings between 57 and 82
    assert len(LOG["fanout"]) == 8
    assert LOG["final"] == {"unrouted": 57, "violations": 124}
    assert LOG["saved"]


def test_warnings_are_verbatim_with_their_continuation_lines():
    design = [w for w in LOG["warnings"] if "pre-existing clearance violation" in w]
    assert len(design) == 1
    assert "FixedVia#1583 [net N_107] <-> ObstacleArea#1018" in design[0] and "... and 119 more" in design[0]
    assert any("oscillating" in w and "'GND'" in w for w in LOG["warnings"])
    assert all(w.split()[2] in routerlog.WARNING_LEVELS for w in LOG["warnings"])


def test_a_clean_log_has_no_violations_and_no_result():
    out = routerlog.parse("2026-12-03 05:51:10.136 INFO   Freerouting v2.5.0 (build-date: 2026-10-05)\n")
    assert out["violations"] == 0 and out["passes"] == [] and out["final"] is None and not out["saved"]


def test_how_the_job_ended_is_kept():
    assert LOG["state"] == "COMPLETED"
    stopped = ("2026-12-06 02:45:27.628 INFO   [E5186D\\06F4CC] Job 'E5186D\\06F4CC' finished with state: TIMED_OUT "
               "(elapsed: 8 minutes 3.64 seconds, finished at UTC: 2026-12-06T02:45:27.627358883Z).\n"
               "2026-12-06 02:45:27.715 INFO   Successfully saved output file '/work/round1.ses' (91463 bytes).\n")
    said = routerlog.parse(stopped)             # Freerouting 2.5.0 at its own job limit: it still writes the session
    assert said["state"] == "TIMED_OUT" and said["saved"]
    assert routerlog.parse("")["state"] is None

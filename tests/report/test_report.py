"""The report: it runs whatever checks exist, validates, orders by badness, and stays inside its time budget."""
import json
import sys
import textwrap
import time

import pytest

from pcbweave import checks, schemas
from pcbweave.report import __main__ as cli, build, write
from pcbweave.report.markdown import render

from .conftest import FIXTURES, ROUTER, read

MINE = ("zone_fill", "congestion", "via_density", "router_input")
REPORT_SECONDS = 10         # the report's target (fixtures/targets.toml): it runs after every placement


@pytest.fixture
def dropped(tmp_path, monkeypatch):
    """A check that this package knows nothing about, dropped into pcbweave/checks (the pattern of tests/contracts)."""
    (tmp_path / "zz_late_arrival.py").write_text(textwrap.dedent("""
        OWNER = "T"
        NEEDS = ()
        ABOUT = "A check from a package that does not exist yet."
        def run(snapshot, decisions):
            from pcbweave.checks import finding
            return {"status": "fail", "summary": "one problem", "metrics": {"n": 1},
                    "findings": [finding("warning", "zz.small", "small"), finding("error", "zz.big", "big", net="X")]}
    """))
    monkeypatch.setattr(checks, "__path__", list(checks.__path__) + [str(tmp_path)])
    yield
    sys.modules.pop("pcbweave.checks.zz_late_arrival", None)


def test_the_report_picks_up_a_new_check_with_no_edit(dropped, overfull):
    snap, zones = overfull
    report = build(snap, {"zones": zones}, only=set(MINE) | {"zz_late_arrival"})
    names = {e["check"] for e in report["checks"]}
    assert "zz_late_arrival" in names and set(MINE) <= names
    schemas.validate("report", report)
    text = render(report, checks.discover())
    assert "A check from a package that does not exist yet." in text and "zz late arrival" in text
    assert text.index("**error** big") < text.index("**warning** small")


def test_worst_first(overfull):
    snap, zones = overfull
    text = render(build(snap, {"zones": zones}, only=set(MINE)), checks.discover())
    order = [l for l in text.splitlines() if l.startswith("## ")]
    ranks = {"the check itself broke": 0, "problems found": 1, "not run": 2, "no problems": 3}
    got = [next(v for k, v in ranks.items() if k in l) for l in order]
    assert got == sorted(got) and got[0] <= 1
    assert "zone fill: problems found" in text and "above its target" in text


def test_a_broken_check_does_not_stop_the_report(overfull):
    snap, _ = overfull
    report = build(snap, {"dsn": "/nonexistent/file.dsn"}, only={"router_input", "via_density"})
    status = {e["check"]: e["status"] for e in report["checks"]}
    assert status == {"router_input": "error", "via_density": "pass"}


def test_report_files(tmp_path, overfull):
    snap, zones = overfull
    js, md = write(build(snap, {"zones": zones}, {"zones": "z.json"}), tmp_path / "out")
    doc = json.loads(js.read_text())
    schemas.validate("report", doc)
    assert doc["decisions"] == {"zones": "z.json"} and doc["quality"]["via_count"] == 0
    assert md.read_text().startswith("# Routability report")


def test_the_four_checks_on_the_router_input_are_fast_enough():
    snap = read(ROUTER / "snapshot.json")
    t = time.perf_counter()
    report = build(snap, {"dsn": str(ROUTER / "board1_unrouted.dsn")}, only=set(MINE))
    elapsed = time.perf_counter() - t
    assert elapsed < REPORT_SECONDS and report["seconds"] < REPORT_SECONDS
    status = {e["check"]: e["status"] for e in report["checks"]}
    assert status["router_input"] == "fail" and status["zone_fill"] == "skipped"


def test_command_line(tmp_path, capsys):
    code = cli.main([str(FIXTURES / "synthetic/overfull_zone.json"), "--zones",
                     str(FIXTURES / "synthetic/overfull_zone.zones.json"), "--only", "zone_fill",
                     "--out", str(tmp_path)])
    assert code == 1 and (tmp_path / "report.json").exists() and (tmp_path / "report.md").exists()
    assert "zone_fill" in capsys.readouterr().out

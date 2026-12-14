"""The check interface: discovery by dropping a module in, and the report entry for every outcome."""
import pathlib
import sys
import textwrap

import pytest

from pcbweave import checks, schemas

from .conftest import FIXTURES, read

MODULES = {
    "zz_passes": """
        OWNER = "T"
        NEEDS = ()
        def run(snapshot, decisions):
            return {"status": "pass", "summary": "%d parts" % len(snapshot["parts"]), "metrics": {"parts": len(snapshot["parts"])},
                    "findings": []}
    """,
    "zz_needs_access": """
        OWNER = "T"
        NEEDS = ("access",)
        def run(snapshot, decisions):
            from pcbweave.checks import finding
            return {"status": "fail", "summary": "", "metrics": {},
                    "findings": [finding("error", "zz.site", "a site", site=decisions["access"]["sites"][0]["id"])]}
    """,
    "zz_uses_prices": """
        OWNER = "T"
        NEEDS = ()
        USES = ("prices",)
        def run(snapshot, decisions):
            return {"status": "pass", "summary": "prices given" if "prices" in decisions else "no prices",
                    "metrics": {}, "findings": []}
    """,
    "zz_raises": """
        OWNER = "T"
        NEEDS = ()
        def run(snapshot, decisions):
            raise ZeroDivisionError("boom")
    """,
    "zz_bad_status": """
        OWNER = "T"
        NEEDS = ()
        def run(snapshot, decisions):
            return {"status": "ok"}
    """,
}


@pytest.fixture
def dropped(tmp_path, monkeypatch):
    for name, src in MODULES.items():
        (tmp_path / (name + ".py")).write_text(textwrap.dedent(src))
    monkeypatch.setattr(checks, "__path__", list(checks.__path__) + [str(tmp_path)])
    yield
    for name in MODULES:
        sys.modules.pop("pcbweave.checks." + name, None)


def test_dropped_modules_are_found(dropped):
    assert set(MODULES) <= set(checks.discover())


def test_outcomes(dropped):
    snap = read(FIXTURES / "synthetic/plane_pads.json")
    by = {e["check"]: e for e in checks.run_all(snap, {}, only=set(MODULES))}
    assert by["zz_passes"]["status"] == "pass" and by["zz_passes"]["metrics"] == {"parts": 6}
    assert by["zz_needs_access"]["status"] == "skipped" and "access" in by["zz_needs_access"]["summary"]
    assert by["zz_raises"]["status"] == "error" and "boom" in by["zz_raises"]["summary"]
    assert by["zz_bad_status"]["status"] == "error"
    report = {"schema": "pcbweave-report/1", "board": snap["source"]["board"], "checks": list(by.values())}
    schemas.validate("report", report)


def test_needs_given(dropped):
    snap = read(FIXTURES / "synthetic/plane_pads.json")
    site = {"id": "s1", "owner": "plane", "status": "reserved", "frame": "board", "at": [5.0, 5.0],
            "via_type": "through_060", "net": None, "serves": [], "stub": None}
    access = {"schema": "pcbweave-access/1", "sites": [site]}
    [e] = checks.run_all(snap, {"access": access}, only={"zz_needs_access"})
    assert e["status"] == "fail" and e["findings"][0]["where"]["site"] == access["sites"][0]["id"]


def test_optional_inputs_are_passed_when_given(dropped):
    snap = read(FIXTURES / "synthetic/plane_pads.json")
    [without] = checks.run_all(snap, {}, only={"zz_uses_prices"})
    [given] = checks.run_all(snap, {"prices": read(FIXTURES / "synthetic/prices.json")}, only={"zz_uses_prices"})
    assert (without["status"], without["summary"]) == ("pass", "no prices")
    assert (given["status"], given["summary"]) == ("pass", "prices given")


def test_decisions_that_do_not_fit_the_board_leave_no_board_to_judge(dropped):
    """board1's access sites on a synthetic board: their nets are not its nets, so no planned board exists and every
    check says so, in place of a verdict on a board the decisions do not describe."""
    snap = read(FIXTURES / "synthetic/plane_pads.json")
    entries = checks.run_all(snap, {"access": read(FIXTURES / "board1_rev_c/access.json")}, only=set(MODULES))
    assert {e["status"] for e in entries} == {"error"}
    assert all("no planned board" in e["summary"] for e in entries)

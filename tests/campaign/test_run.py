"""campaign() end to end with a stand-in for KiCad and Docker: every round logged, statistics, archive, failures."""
import json
import random
import shutil

import pytest

from pcbweave import schemas
from pcbweave.campaign import run as R
from pcbweave.campaign import variation

from .conftest import SYNTHETIC, TARGETS, dsn_text, read, session_text

SNAP_FILE = SYNTHETIC / "qfn16_lower_face.json"
NETS = sorted(read(SNAP_FILE)["nets"])
LOG_LINES = (
    "2026-12-03 05:51:10.136 INFO   Freerouting v2.5.0 (build-date: 2026-10-05)\n"
    "2026-12-03 05:51:11.000 INFO   [J] Pipeline thread limits: autorouter pass is single-threaded, optimizer.max_threads=1.\n"
    "2026-12-03 05:51:13.207 WARN   Design Warning: Board has 3 pre-existing clearance violation(s) in the loaded design (before routing):\n"
    "  - 3 unfixable violation(s) (cannot be resolved by Freerouting):\n"
    "%s"
    "2026-12-03 06:15:59.484 INFO   [J] Auto-routing stage completed: started with 9 unrouted nets, completed in 9.0 seconds, final score: 1.0 (%d unrouted and 3 violations), using 1 total CPU seconds\n"
    "2026-12-03 06:15:59.879 INFO   Successfully saved output file '/work/x.ses' (1 bytes).\n")
PASS_LINE = ("2026-12-03 05:52:18.423 INFO   [J] Auto-routing pass #%d on board 'b' was completed in 1.00 seconds with "
             "score 1.00 (%d unrouted and 3 violations), using 1 CPU seconds\n")


class FakeTools:
    """KiCad and Docker stand-ins. A 'board' is a JSON file {"run": k, "round": r}; the router 'routes' by leaving a
    seeded, shrinking set of nets unrouted, so the counts are known in advance."""

    def __init__(self, timeout_runs=(), broken_runs=(), unsaved_runs=(), drc_error_runs=()):
        self.timeout_runs, self.broken_runs = set(timeout_runs), set(broken_runs)
        self.unsaved_runs, self.drc_error_runs = set(unsaved_runs), set(drc_error_runs)
        self.routed = []
        self.stopped = False

    def identity(self):
        return {"jar": "fake.jar", "jar_sha256": "0" * 64, "image": "fake", "image_id": "sha256:0",
                "java_heap_mb": 1, "network": "none"}

    def memory_mb(self):
        return 10 ** 6

    def snapshot(self, board, out, technology, intent=None, source=None):
        snap = read(SNAP_FILE)
        shutil.copyfile(SNAP_FILE, out)        # like the real exporter, it does not make the folder
        return snap

    def prepare(self, src, dst, dsn, shifts_file):
        shifts = json.loads(shifts_file.read_text())
        run = int(dst.parent.name[len("run"):])
        dst.write_text(json.dumps({"run": run, "round": 0, "shifts": len(shifts)}))
        dsn.write_text(dsn_text(NETS))
        nets = self.left(run, 0)
        return {"board": str(dst), "dsn": str(dsn), "moved": len(shifts), "unconnected": sum(nets.values()),
                "unrouted_nets": nets}

    def dsn(self, src, out):
        out.write_text(dsn_text(NETS))

    @staticmethod
    def left(run, round_):
        rng = random.Random("%d/%d" % (run, round_))
        return {n: 1 for n in rng.sample(NETS, max(0, 3 - round_ - run % 3) if round_ else len(NETS))}

    def route(self, name, workdir, dsn, ses, passes, threads, log, timeout):
        run, round_ = int(workdir.name[len("run"):]), int(dsn[len("round"):-len(".dsn")])
        self.routed.append((name, threads, (workdir / dsn).read_text()))
        with open(log, "a") as f:          # as router.run does: the command first, whatever happens next
            f.write("$ docker run --name %s\n" % name)
        if run in self.timeout_runs:
            return timeout, True, None
        if run in self.broken_runs:
            return 1.0, False, 1
        left = sum(self.left(run, round_).values())
        text = LOG_LINES % ("".join(PASS_LINE % (p, left + 2 - p) for p in (1, 2)), left)
        if run in self.unsaved_runs:           # a session file, but the router never said it saved it
            text = text.replace("Successfully saved output file", "Could not finish")
        with open(log, "a") as f:
            f.write(text)
        (workdir / ses).write_text(session_text())
        return 1.0, False, 0

    def import_ses(self, src, ses, dst, via_types):
        board = json.loads(src.read_text())
        run, round_ = board["run"], board["round"] + 1
        dst.write_text(json.dumps({"run": run, "round": round_}))
        nets = self.left(run, round_)
        return {"board": str(dst), "unconnected": sum(nets.values()), "unrouted_nets": nets}

    def drc(self, board, out):
        run = json.loads(board.read_text())["run"]
        errors = {"clearance": 7} if run in self.drc_error_runs else {}
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"violations": [], "unconnected_items": []}))
        return {"errors": errors, "warnings": {}, "unconnected": 0}

    def stop_all(self):
        self.stopped = True


def rounds_of(run, most):
    """The rounds the fake router's run takes: to its first complete round, `most` at most."""
    return next((r for r in range(1, most + 1) if not FakeTools.left(run, r)), most)


def go(tmp_path, tools, n=4, rounds=2, **kw):
    board = tmp_path / "in" / "prepared.kicad_pcb"
    board.parent.mkdir()
    board.write_text("{}")
    return R.campaign(board, n, 1000, rounds, 3, archive=tmp_path / "archive", technology="baseline_4layer",
                      tools=tools, lock_path=tmp_path / "campaign.lock", targets=TARGETS, board="synthetic",
                      say=lambda *a: None, **kw)


def test_campaign_logs_every_round_and_validates(tmp_path):
    tools = FakeTools()
    doc, home = go(tmp_path, tools)
    schemas.validate("campaign", doc)
    assert schemas.load("campaign", home / "campaign.json") == doc
    assert len(doc["runs"]) == 4 and all(len(r["rounds"]) == rounds_of(r["run"], 2) for r in doc["runs"])
    for r in doc["runs"]:
        for x in r["rounds"]:
            assert x["unrouted_nets"] == FakeTools.left(r["run"], x["round"])
            assert x["passes"] == 2 and x["violations"] == 3
            assert any("pre-existing clearance violation" in w for w in x["warnings"])
    assert doc["stats"] == schemas.campaign_stats(doc["runs"])
    assert doc["router"]["version"] == "2.5.0" and doc["router"]["settings"]["optimizer_threads"] == 1
    assert all(threads == 1 for _, threads, _ in tools.routed)


def test_a_run_ends_at_its_first_complete_round_with_no_rule_broken(tmp_path):
    doc, home = go(tmp_path, FakeTools(drc_error_runs={5}), n=6, rounds=3)
    took = {r["run"]: len(r["rounds"]) for r in doc["runs"]}
    # runs 2 and 5 are complete after one round, 1 and 4 after two, 0 and 3 after three; run 5 breaks a rule in
    # every round, so it is not finished and goes on to the last
    assert took == {0: 3, 1: 2, 2: 1, 3: 3, 4: 2, 5: 3}
    assert all(r["complete"] for r in doc["runs"])
    for k, n in took.items():
        assert not (home / "boards" / ("run%d" % k) / ("round%d.kicad_pcb" % (n + 1))).exists()


def test_sidecar_keeps_per_pass_counts_and_kicad_count(tmp_path):
    doc, home = go(tmp_path, FakeTools())
    side = json.loads((home / "results" / "run0.json").read_text())
    assert side["status"] == "done" and len(side["rounds"]) == 2
    first = side["rounds"][0]
    assert [p["pass"] for p in first["passes"]] == [1, 2]
    assert first["kicad_unconnected"] == first["unrouted"]
    assert first["router_final"]["unrouted"] == first["unrouted"]
    assert first["optimizer_threads"] == 1


def test_archive_holds_inputs_variants_and_results(tmp_path):
    doc, home = go(tmp_path, FakeTools(), decisions={"prices": SYNTHETIC / "prices.json"})
    for name in ("campaign.json", "campaign.md", "snapshot.json", "input.dsn", "decisions/prices.json",
                 "variants/run0.json", "variants/run3.json", "router/run0/round1.dsn", "router/run0/round2.ses",
                 "logs/run0.log", "results/run0.json", "results/run0.snapshot.json"):
        assert (home / name).exists(), name
    assert doc["input"]["decisions"] == {"prices": "decisions/prices.json"}
    assert home.parent.name == "synthetic" and home.parent.parent == (tmp_path / "archive").resolve()
    bdir = home / "boards" / "run0"
    assert sorted(p.name for p in bdir.iterdir()) == ["round0.kicad_pcb", "round2.kicad_pcb", "shifts.json"]


def test_variants_are_reproducible_and_applied(tmp_path):
    tools = FakeTools()
    doc, home = go(tmp_path, tools)
    snap = read(SNAP_FILE)
    for k in range(4):
        saved = json.loads((home / "variants" / ("run%d.json" % k)).read_text())
        assert saved == json.loads(json.dumps(variation.make_variant(snap, NETS, 1000, k, ["net_order", "part_shift"])))
        for r in range(1, rounds_of(k, 2) + 1):            # in every round the run had, not only the first
            dsn = (home / "router" / ("run%d" % k) / ("round%d.dsn" % r)).read_text()
            assert [n for n, _, _ in variation.network_nets(dsn)] == saved["net_order"]
    first_rounds = {text for name, _, text in tools.routed if name.endswith("round1")}
    assert len(first_rounds) == 4            # every run gave the router a different input


def test_runs_that_end_early_stay_in_the_statistics_with_the_board_they_had(tmp_path):
    """Run 1 times out in round 1, run 2's router exits with 1, run 3's router writes a session but never says it
    saved it: each ends with the board it had (round 0's count) and is counted, not dropped."""
    tools = FakeTools(timeout_runs={1}, broken_runs={2}, unsaved_runs={3})
    doc, home = go(tmp_path, tools)
    assert [r["run"] for r in doc["runs"]] == [0, 1, 2, 3] and doc["stats"]["runs"] == 4
    round0 = sum(FakeTools.left(0, 0).values())
    for k in (1, 2, 3):
        r = doc["runs"][k]
        assert len(r["rounds"]) == 1 and r["unrouted"] == round0 and not r["complete"]
    side = json.loads((home / "results" / "run1.json").read_text())
    assert side["status"] == "timeout" and "round 1" in side["error"] and side["round0"]["unrouted"] == round0
    for k in (2, 3):
        side = json.loads((home / "results" / ("run%d.json" % k)).read_text())
        assert side["status"] == "router_failed" and "ses" not in side["rounds"][0]
    assert not (home / "boards" / "run3" / "round1.kicad_pcb").exists()      # the unsaved session was not imported
    assert "run 1 after round 1: timeout" in doc["note"] and "run 2 after round 1: router_failed" in doc["note"]
    assert "Runs that ended early" in (home / "campaign.md").read_text()
    assert doc["stats"] == schemas.campaign_stats(doc["runs"])


def test_a_tool_error_in_a_round_ends_the_run_with_its_board(tmp_path):
    class ImportBreaks(FakeTools):
        def import_ses(self, src, ses, dst, via_types):
            if json.loads(src.read_text())["run"] == 0:
                raise RuntimeError("KiCad could not import the session")
            return super().import_ses(src, ses, dst, via_types)
    doc, home = go(tmp_path, ImportBreaks())
    assert doc["stats"]["runs"] == 4 and doc["runs"][0]["unrouted"] == sum(FakeTools.left(0, 0).values())
    side = json.loads((home / "results" / "run0.json").read_text())
    assert side["status"] == "error" and "could not import" in side["error"]


def test_a_run_without_any_counted_board_stops_the_statistics(tmp_path):
    class PrepareBreaks(FakeTools):
        def prepare(self, src, dst, dsn, shifts_file):
            if dst.parent.name == "run1":
                raise RuntimeError("KiCad could not load the board")
            return super().prepare(src, dst, dsn, shifts_file)
    with pytest.raises(RuntimeError, match="never had a board"):
        go(tmp_path, PrepareBreaks(), n=2)
    home = next((tmp_path / "archive").rglob("campaign.md")).parent
    assert "run 1: error" in (home / "campaign.md").read_text() and not (home / "campaign.json").exists()
    assert json.loads((home / "results" / "run0.json").read_text())["status"] == "done"


def test_drc_of_every_board_and_the_clean_share(tmp_path):
    doc, home = go(tmp_path, FakeTools(drc_error_runs={0}), n=4, rounds=3)
    side = json.loads((home / "results" / "run0.json").read_text())
    assert side["final_drc"]["errors"] == {"clearance": 7}
    assert all(x["drc"] is not None for x in side["rounds"]) and side["round0"]["drc"] is not None
    assert (home / "drc" / "run0" / "round0.json").exists() and (home / "drc" / "run0" / "round3.json").exists()
    complete = [r["run"] for r in doc["runs"] if r["complete"]]
    assert 0 in complete                    # complete in the schema's sense: nothing unconnected
    clean = (len(complete) - 1) / 4         # but run 0 breaks the rules
    assert "fully routed with no DRC error: %.2f" % clean in doc["note"]


def test_variation_none_with_several_runs_is_refused(tmp_path):
    with pytest.raises(ValueError, match="same result"):
        go(tmp_path, FakeTools(), n=2, kinds=("none",))


def test_an_interrupted_campaign_stops_its_containers(tmp_path):
    class Interrupted(FakeTools):
        def route(self, *args):
            raise KeyboardInterrupt
    tools = Interrupted()
    with pytest.raises(KeyboardInterrupt):
        go(tmp_path, tools, n=2)
    assert tools.stopped


def test_archive_inside_a_git_working_tree_is_refused(tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    board = tmp_path / "prepared.kicad_pcb"
    board.write_text("{}")
    with pytest.raises(ValueError, match="git working tree"):
        R.campaign(board, 1, 1, 1, 1, archive=tmp_path / "repo" / "campaigns", technology="baseline_4layer",
                   tools=FakeTools(), lock_path=tmp_path / "l", targets=TARGETS, say=lambda *a: None)


def test_workers_follow_docker_memory():
    class Small(FakeTools):
        def memory_mb(self):
            return 5000
    assert R._workers(None, 8, Small()) == 2            # 5000 MB / (1536 + 512) MB per run
    assert R._workers(None, 3, FakeTools()) == 3        # never more than the runs
    assert R._workers(None, 20, FakeTools()) == 8       # eight at most
    assert R._workers(5, 20, Small()) == 5              # asked for


class CompletingTools(FakeTools):
    """The stand-in with the completion's two KiCad steps: an edit makes a board marked `edited`, a recount of it
    counts `left_after` (the nets the completion leaves open)."""

    def __init__(self, left_after=None, drc_errors_after=None, **kw):
        super().__init__(**kw)
        self.left_after, self.drc_errors_after = left_after or {}, drc_errors_after or {}

    def edit(self, src, edits_file, dst):
        dst.write_text(json.dumps(dict(json.loads(src.read_text()), edited=json.loads(edits_file.read_text()))))
        return {"board": str(dst)}

    def recount(self, src, dst):
        dst.write_text(json.dumps(dict(json.loads(src.read_text()), completed=True)))
        return {"board": str(dst), "unconnected": sum(self.left_after.values()), "unrouted_nets": dict(self.left_after)}

    def drc(self, board, out):
        got = super().drc(board, out)
        if json.loads(board.read_text()).get("completed"):
            got["errors"] = dict(self.drc_errors_after)
        return got


def closes_all(snapshot, pad_clearance=None):
    return {"tracks": [], "removed": [], "added": [{"net": "N", "layer": "F.Cu", "width": 0.2, "start": [0, 0],
                                                    "end": [1, 0], "locked": False}],
            "vias": [], "added_vias": [],
            "closed": {"N": 1}, "notes": {"N": ["F.Cu: closed"]}, "layers": {}}


def incomplete(doc_or_sides, rounds):
    return [k for k in range(6) if FakeTools.left(k, rounds_of(k, rounds))]


def test_a_run_its_router_leaves_incomplete_takes_the_completed_board(tmp_path, monkeypatch):
    monkeypatch.setitem(R.COMPLETERS, "complete", closes_all)
    doc, home = go(tmp_path, CompletingTools(), n=6, rounds=1)
    schemas.validate("campaign", doc)
    open_runs = incomplete(doc, 1)
    assert open_runs and len(open_runs) < 6
    for r in doc["runs"]:
        side = read(home / "results" / ("run%d.json" % r["run"]))
        if r["run"] in open_runs:
            assert r["complete"] and r["unrouted"] == 0 and r["completion"]["closed"] == {"N": 1}
            assert r["rounds"][-1]["unrouted"] > 0             # the router's count stays the round's
            assert side["completion"]["status"] == "completed" and side["completion"]["before"] > 0
            assert (home / "boards" / ("run%d" % r["run"]) / "completed.kicad_pcb").exists()
            assert not (home / "boards" / ("run%d" % r["run"]) / "completion_edit.kicad_pcb").exists()
        else:
            assert "completion" not in r and "completion" not in side
    assert doc["stats"]["complete_share"] == 1.0
    assert "fully routed with no DRC error: 1.00" in doc["note"]


def test_a_completed_board_that_is_no_better_is_not_taken(tmp_path, monkeypatch):
    monkeypatch.setitem(R.COMPLETERS, "complete", closes_all)
    doc, home = go(tmp_path, CompletingTools(drc_errors_after={"clearance": 1}), n=6, rounds=1)
    schemas.validate("campaign", doc)
    for r in doc["runs"]:
        if r["run"] in incomplete(doc, 1):
            side = read(home / "results" / ("run%d.json" % r["run"]))
            assert not r["complete"] and "completion" not in r and r["unrouted"] == r["rounds"][-1]["unrouted"]
            assert side["completion"]["status"].startswith("not taken: DRC errors")
            assert not (home / "boards" / ("run%d" % r["run"]) / "completed.kicad_pcb").exists()


def test_without_the_completion_a_run_ends_as_its_router_left_it(tmp_path, monkeypatch):
    monkeypatch.setitem(R.COMPLETERS, "complete", closes_all)
    doc, home = go(tmp_path, CompletingTools(), n=6, rounds=1, complete=None)
    assert all("completion" not in r and r["unrouted"] == r["rounds"][-1]["unrouted"] for r in doc["runs"])
    assert doc["stats"]["complete_share"] < 1.0


def test_a_completion_that_breaks_leaves_the_run_its_routers_board(tmp_path, monkeypatch):
    def breaks(snapshot, pad_clearance=None):
        raise ValueError("no mesh")
    monkeypatch.setitem(R.COMPLETERS, "complete", breaks)
    doc, home = go(tmp_path, CompletingTools(), n=6, rounds=1)
    schemas.validate("campaign", doc)
    k = incomplete(doc, 1)[0]
    assert read(home / "results" / ("run%d.json" % k))["completion"]["status"].startswith("error: ValueError: no mesh")
    assert not doc["runs"][k]["complete"]

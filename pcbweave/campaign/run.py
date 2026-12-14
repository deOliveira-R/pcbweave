"""campaign(): route N seeded variants of one prepared board, log every round, compute the statistics, archive it all.

A *prepared board* is a KiCad board ready for the router: parts placed, locked copper (escapes, vias, pre-routes)
and planes on it, nothing else routed. For each run k:

1. its variant (variation.py, seed = a hash of campaign seed and k) is recorded in variants/run<k>.json;
2. a copy of the board gets the variant's part shifts and becomes round 0's board (boards/run<k>/);
3. each round exports the board's router input (DSN), puts the nets in the variant's order, routes it in its own
   Docker container (router/run<k>/round<r>.dsn -> .ses, output appended to logs/run<k>.log), imports the session
   into a new copy of the board and counts what is still unconnected. The next round starts from that board;
4. every round is recorded (never only the best): KiCad's count after the import, per net; the router's own count
   after every pass; its warnings verbatim; the clearance violations it found before routing; KiCad's design rules
   check of the routed board; the wall time;
5. a round that gives no session (time limit, router failure, a tool error) ends the run with the board it had, and
   is recorded with that board's count. Every run is in the statistics with the board it ended with: leaving out
   the runs that time out would make a hard board look easier. A run that never had a board KiCad counted (its
   copy could not be made) stops the campaign without statistics.

Runs go in parallel, up to settings.MAX_WORKERS. Only one campaign runs on the machine at a time (lock.py).

The archive (CONTRACTS.md section 7), one directory per campaign, `<archive>/<board>/<id>/`:

    campaign.json  campaign.md        the record (schema pcbweave-campaign/1) and its short summary
    snapshot.json  input.dsn          the prepared board, and its router input before any variation
    decisions/<kind>.json             the decision files the board was made from, as given
    variants/run<k>.json              what run k changed: its seed, net order and part shifts
    router/run<k>/round<r>.dsn .ses   what the router got and gave, every round
    logs/run<k>.log                   the router's output, every round
    results/run<k>.json               every round in full (per-pass counts, KiCad's own count, DRC, timings, status)
    drc/run<k>/round<r>.json          KiCad's design rules check of each board the run had (round 0: before routing)
    results/run<k>.snapshot.json      the routed board of the last round, as a snapshot
    boards/run<k>/                    the variant board (round0) and the routed board of the last round (KiCad)

The archive holds KiCad boards, so it must not be inside a git working tree: a step's boards are outputs, not
sources.
"""
from __future__ import annotations

import concurrent.futures
import datetime
import hashlib
import json
import pathlib
import re
import subprocess
import threading
import time
import traceback

from .. import kicad, schemas
from .. import snapshot as S
from ..geometry import pad_clearances
from ..schemas.technology import resolve as resolve_technology
from ..topo.complete import complete as complete_board
from ..topo.route import route as route_board
from . import lock, router, routerlog, rules, settings, stats, variation

KICAD_SCRIPT = pathlib.Path(__file__).resolve().parent / "kicad_route.py"
EDIT_SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "finish" / "kicad_finish.py"
SCHEMA = "pcbweave-campaign/1"
ROUTER_NAME = "freerouting"
INPUT_DSN = "input.dsn"
VIA_TYPES = "via_types.json"      # the technology's via types [[diameter, drill], ...] for kicad_route.py import
JSON_INDENT = 1                 # CONTRACTS.md: every file is written with json.dump(..., indent=1)
SECONDS_DECIMALS = 1            # wall times are kept to a tenth of a second
TRACEBACK_TAIL = 2000           # characters of a failed run's traceback kept in its record
BOARD_COMPANIONS = (".kicad_pro", ".kicad_dru", ".kicad_prl")    # files KiCad keeps beside a saved board
SLUG = re.compile(r"[^A-Za-z0-9_.-]")      # campaign ids and archive directories use only these (the schema's id)
READ_CHUNK = 1 << 20            # bytes per read when hashing the router's JAR
DRC_SEVERITIES = ("--severity-error", "--severity-warning")      # what the DRC of each board reports


def slug(text):
    return SLUG.sub("_", text)


def _dump(doc, path):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(doc, f, indent=JSON_INDENT)
        f.write("\n")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(READ_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def in_git_work_tree(path):
    """True if the path, or the nearest folder of it that exists, lies inside a git working tree."""
    p = pathlib.Path(path).resolve()
    return any((q / ".git").exists() for q in [p, *p.parents])


class Tools:
    """The real KiCad and Docker side of a campaign. Tests give campaign() a stand-in with the same methods."""

    def __init__(self, jar=settings.FREEROUTING_JAR, image=settings.DOCKER_IMAGE, heap_mb=settings.JAVA_HEAP_MB):
        self.jar, self.image, self.heap_mb = pathlib.Path(jar), image, heap_mb
        self.running = router.Running()

    def identity(self):
        """What identifies the router beyond its version: the JAR's hash and the Java image's id."""
        r = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", self.image],
                           capture_output=True, text=True, check=True)
        return {"jar": str(self.jar), "jar_sha256": _sha256(self.jar), "image": self.image,
                "image_id": r.stdout.strip(), "java_heap_mb": self.heap_mb, "network": "none"}

    def memory_mb(self):
        return router.docker_memory_mb()

    def snapshot(self, board, out, technology, intent=None, source=None):
        return S.export(board, out, technology, intent=intent, source=source)

    def prepare(self, src, dst, dsn, shifts_file):
        return json.loads(kicad.run(KICAD_SCRIPT, "prepare", src, dst, dsn, "--shifts", shifts_file))

    def dsn(self, src, out):
        return json.loads(kicad.run(KICAD_SCRIPT, "dsn", src, out))

    def import_ses(self, src, ses, dst, via_types):
        return json.loads(kicad.run(KICAD_SCRIPT, "import", src, ses, dst, via_types))

    def edit(self, src, edits_file, dst):
        """A copy of a board with tracks removed and tracks and vias added (finish/kicad_finish.py edit); its zones
        are not refilled."""
        return json.loads(kicad.run(EDIT_SCRIPT, "edit", src, edits_file, dst))

    def recount(self, src, dst):
        return json.loads(kicad.run(KICAD_SCRIPT, "recount", src, dst))

    def route(self, name, workdir, dsn, ses, passes, threads, log, timeout):
        """The router stops itself ROUTER_SAVE_S before the round's time is up and writes what it has; only a router
        that does not obey is stopped from outside, at `timeout`."""
        own = timeout - settings.ROUTER_SAVE_S
        cmd = router.command(name, workdir, dsn, ses, passes, threads, self.jar, self.image, self.heap_mb,
                             job_seconds=own if own > 0 else None)
        return router.run(cmd, name, log, timeout, self.running)

    def drc(self, board, out):
        """KiCad's design rules check of a board, its JSON report written to out; returns drc_counts of it."""
        out = pathlib.Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([settings.KICAD_CLI, "pcb", "drc", "--format", "json", *DRC_SEVERITIES, "-o", str(out),
                        str(board)], capture_output=True, text=True, check=True)
        return drc_counts(json.loads(out.read_text()))

    def stop_all(self):
        self.running.stop_all()


def drc_counts(report):
    """{"errors": {type: n}, "warnings": {type: n}, "unconnected": n} of a kicad-cli DRC report (JSON)."""
    out = {"errors": {}, "warnings": {}, "unconnected": len(report["unconnected_items"])}
    for v in report["violations"]:
        kind = out["errors" if v["severity"] == "error" else "warnings"]
        kind[v["type"]] = kind.get(v["type"], 0) + 1
    return {k: dict(sorted(v.items())) if isinstance(v, dict) else v for k, v in out.items()}


def _remove_board(path):
    """Delete one intermediate board and the files KiCad keeps beside it, each by name."""
    for f in [path] + [path.with_suffix(ext) for ext in BOARD_COMPANIONS]:
        if f.exists():
            f.unlink()


def _read_from(path, offset):
    with open(path, "rb") as f:
        f.seek(offset)
        return f.read().decode("utf-8", "replace")


def _state(got):
    """What KiCad counted on a board: the run's state while it has that board."""
    nets = dict(sorted(got["unrouted_nets"].items()))
    return {"unrouted": sum(nets.values()), "unrouted_nets": nets, "kicad_unconnected": got["unconnected"]}


# what closes the connections a run's router left open, by name (settings.COMPLETE): (snapshot, pad clearances) ->
# {"closed", "notes", "layers", "removed", "added", "added_vias"}
COMPLETERS = {"complete": complete_board, "route": route_board}


class _Campaign:
    """The state one campaign's runs share."""

    def __init__(self, cid, home, prepared, technology, rounds, passes, timeout, tools, router_rules, via_types,
                 complete=settings.COMPLETE, pad_clearance=None):
        self.complete, self.pad_clearance = complete, pad_clearance
        self.cid, self.home, self.prepared, self.technology = cid, home, prepared, technology
        self.router_rules = router_rules       # text -> text: the technology's classes written into a DSN (rules.py)
        self.via_types = via_types             # the file of the technology's via types, for the session's import
        self.rounds, self.passes, self.timeout, self.tools = rounds, passes, timeout, tools
        self.round_timeout = min(timeout, settings.ROUND_TIMEOUT_S)
        self.stopping = threading.Event()      # set when the campaign is interrupted: no run starts a new round

    def rel(self, path):
        return str(pathlib.Path(path).relative_to(self.home))

    def drc(self, board, k, r):
        return self.tools.drc(board, self.home / "drc" / ("run%d" % k) / ("round%d.json" % r))

    def one_round(self, k, r, variant, board, state, deadline):
        """Route one round. Returns (board, state, record, detail, status, error): the board the run has after it
        and KiCad's count on that board, the round as campaign.json records it, the round in full for
        results/run<k>.json, and how it ended ("done", "timeout", "router_failed" or "error"). A round that gives
        no session leaves the run with the board it had, and is recorded with that board's count."""
        t0 = time.monotonic()
        rdir, bdir = self.home / "router" / ("run%d" % k), self.home / "boards" / ("run%d" % k)
        log = self.home / "logs" / ("run%d.log" % k)
        dsn, ses = rdir / ("round%d.dsn" % r), rdir / ("round%d.ses" % r)
        name = router.container_name(self.cid, k, r)
        detail = {"round": r, "container": name, "dsn": self.rel(dsn)}
        said, status, error = routerlog.parse(""), "done", None
        try:
            if r > 1:
                self.tools.dsn(board, dsn)
            text = self.router_rules(dsn.read_text())
            if variant["net_order"] is not None:
                text = variation.reorder_nets(text, variant["net_order"])
            dsn.write_text(text)
            offset = log.stat().st_size if log.exists() else 0
            seconds, timed_out, code = self.tools.route(name, rdir, dsn.name, ses.name, self.passes,
                                                        settings.OPTIMIZER_THREADS, log,
                                                        min(deadline - time.monotonic(), self.round_timeout))
            said = routerlog.parse(_read_from(log, offset))
            detail.update(router_seconds=round(seconds, SECONDS_DECIMALS), exit_code=code,
                          router_version=said["version"], optimizer_threads=said["optimizer_threads"],
                          fanout=said["fanout"], passes=said["passes"], router_final=said["final"],
                          router_saved=said["saved"], router_state=said["state"])
            if timed_out:
                status, error = "timeout", ("round %d stopped after %.0f s (round budget %d s, run budget %d s)"
                                            % (r, seconds, self.round_timeout, self.timeout))
            elif code != 0 or not said["saved"] or not ses.exists():
                status, error = "router_failed", ("round %d: the router exited with %s, %s its session and %s"
                                                  % (r, code, "said it saved" if said["saved"] else "did not say it saved",
                                                     "a session file is there" if ses.exists() else "wrote none"))
            else:
                routed = bdir / ("round%d.kicad_pcb" % r)
                got = self.tools.import_ses(board, ses, routed, self.via_types)
                detail["vias_typed"] = got.get("vias_typed", 0)
                if r > 1:
                    _remove_board(board)
                board, state = routed, dict(_state(got), drc=None)
                detail["ses"] = self.rel(ses)
                state["drc"] = self.drc(board, k, r)
        except Exception as e:      # the round is recorded with the board the run has, and the run ends
            status, error = "error", "round %d: %s: %s\n%s" % (r, type(e).__name__, e,
                                                             traceback.format_exc()[-TRACEBACK_TAIL:])
        wall = round(time.monotonic() - t0, SECONDS_DECIMALS)
        record = {"round": r, "passes": len(said["passes"]), "unrouted": state["unrouted"],
                  "unrouted_nets": state["unrouted_nets"], "seconds": wall, "violations": said["violations"],
                  "warnings": said["warnings"]}
        detail.update(status=status, seconds=wall, unrouted=state["unrouted"],
                      kicad_unconnected=state["kicad_unconnected"], unrouted_nets=state["unrouted_nets"],
                      drc=state["drc"], violations=said["violations"], warnings=said["warnings"])
        return board, state, record, detail, status, error

    def completion(self, k, board, state):
        """Hand the board a run's router left incomplete to the sketch (COMPLETERS[self.complete]). Returns (board, state,
        record): the completed board and KiCad's count on it when that is better (fewer connections open, no DRC
        error the router's board did not have), else the router's board and state as they were. The record says
        what was closed, what was tried, and why a completed board was not taken."""
        t0 = time.monotonic()
        bdir, rdir = self.home / "boards" / ("run%d" % k), self.home / "router" / ("run%d" % k)
        record = {"status": "nothing closed", "before": state["unrouted"], "closed": {}, "notes": {}, "layers": {}}
        try:
            snap = self.tools.snapshot(board, self.home / "results" / ("run%d.router.snapshot.json" % k),
                                       self.technology, source="%s run %d, as its router left it" % (self.cid, k))
            done = COMPLETERS[self.complete](snap, self.pad_clearance)
            record.update(closed=done["closed"], notes=done["notes"], layers=done["layers"])
            if done["closed"]:
                edits, raw, final = rdir / "completion.json", bdir / "completion_edit.kicad_pcb", bdir / "completed.kicad_pcb"
                _dump({"remove_tracks": done["removed"], "add_tracks": done["added"], "add_vias": done["added_vias"]}, edits)
                self.tools.edit(board, edits, raw)
                got = self.tools.recount(raw, final)
                _remove_board(raw)
                new = dict(_state(got), drc=None)
                new["drc"] = self.tools.drc(final, self.home / "drc" / ("run%d" % k) / "completed.json")
                was = (state["drc"] or {}).get("errors", {})
                worse = {t: n for t, n in new["drc"]["errors"].items() if n > was.get(t, 0)}
                record.update(unrouted=new["unrouted"], kicad_unconnected=new["kicad_unconnected"], drc=new["drc"])
                if new["unrouted"] < state["unrouted"] and not worse:
                    record["status"] = "completed" if _finished(new) else "closed some"
                    board, state = final, new
                else:
                    _remove_board(final)
                    record["status"] = "not taken: %s" % ("DRC errors the router's board did not have: %s" % worse
                                                           if worse else "KiCad counts no fewer connections open")
        except Exception as e:      # the run keeps its router's board
            record["status"] = "error: %s: %s\n%s" % (type(e).__name__, e, traceback.format_exc()[-TRACEBACK_TAIL:])
        record["seconds"] = round(time.monotonic() - t0, SECONDS_DECIMALS)
        return board, state, record

    def run_one(self, variant):
        """Run k from its variant to its last round. Returns (results/run<k>.json, campaign.json's run record or None
        when the run never had a board KiCad counted)."""
        k = variant["run"]
        bdir = self.home / "boards" / ("run%d" % k)
        for d in (self.home / "router" / ("run%d" % k), bdir, self.home / "logs", self.home / "results",
                  self.home / "drc" / ("run%d" % k)):
            d.mkdir(parents=True, exist_ok=True)
        side = {"run": k, "seed": variant["seed"], "status": "done", "error": None, "round0": None, "rounds": []}
        rounds, state = [], None
        start = time.monotonic()
        deadline = start + self.timeout
        try:
            shifts = bdir / "shifts.json"
            _dump(variant["part_shift"], shifts)
            board = bdir / "round0.kicad_pcb"
            state = dict(_state(self.tools.prepare(self.prepared, board, self.home / "router" / ("run%d" % k) /
                                                   "round1.dsn", shifts)), drc=None)
            state["drc"] = self.drc(board, k, 0)
            side["round0"] = dict(state)
            for r in range(1, self.rounds + 1):
                if self.stopping.is_set():
                    side["status"], side["error"] = "stopped", "the campaign was interrupted before round %d" % r
                    break
                board, state, record, detail, status, error = self.one_round(k, r, variant, board, state, deadline)
                rounds.append(record)
                side["rounds"].append(detail)
                if status != "done":
                    side["status"], side["error"] = status, error
                    break
                if _finished(state):
                    break
            if self.complete and rounds and state["unrouted"] > 0 and side["status"] != "stopped":
                board, state, side["completion"] = self.completion(k, board, state)
            result = self.home / "results" / ("run%d.snapshot.json" % k)
            self.tools.snapshot(board, result, self.technology, source="%s run %d" % (self.cid, k))
            side["result"] = self.rel(result)
        except Exception as e:      # a run that breaks outside a round is recorded, and the others go on
            side["status"], side["error"] = "error", "%s: %s\n%s" % (type(e).__name__, e,
                                                                     traceback.format_exc()[-TRACEBACK_TAIL:])
        side["seconds"] = round(time.monotonic() - start, SECONDS_DECIMALS)
        side["final_drc"] = state["drc"] if state else None
        _dump(side, self.home / "results" / ("run%d.json" % k))
        if not rounds:
            return side, None
        record = {"run": k, "seed": variant["seed"],
                  "variation": variation.summary(variant, "variants/run%d.json" % k), "rounds": rounds,
                  "unrouted": state["unrouted"], "unrouted_nets": state["unrouted_nets"],
                  "complete": state["unrouted"] == 0, "seconds": side["seconds"], "log": "logs/run%d.log" % k}
        taken = side.get("completion", {}).get("status") in stats.TAKEN
        if taken:                   # the run's result is the completed board's, not its last round's
            record["completion"] = {"unrouted": state["unrouted"], "unrouted_nets": state["unrouted_nets"],
                                    "closed": side["completion"]["closed"], "seconds": side["completion"]["seconds"]}
        if "result" in side:
            record["result"] = side["result"]
        return side, record


def _finished(state):
    """Is the board a round left complete: nothing open by the router's count or KiCad's, and no rule broken? A
    run ends there. A further round hands the router a finished board to take apart and lay again: with
    Freerouting 2.6.0, 3 runs of 32 that were complete after a round came back from the next with 1 or 2
    connections open (one campaign of 32 runs on the first board)."""
    drc = state["drc"]
    return state["unrouted"] == 0 and drc is not None and drc["unconnected"] == 0 and not drc["errors"]


def _workers(requested, n, tools):
    if requested:
        return requested
    per_run = settings.JAVA_HEAP_MB + settings.JVM_OVERHEAD_MB
    return max(1, min(settings.MAX_WORKERS, n, tools.memory_mb() // per_run))


def campaign(prepared_board, n=settings.DEFAULT_RUNS, seed=0, rounds=settings.DEFAULT_ROUNDS,
             passes=settings.DEFAULT_PASSES, *, archive, technology, intent=None, decisions=None,
             kinds=settings.DEFAULT_KINDS, part_shift=settings.PART_SHIFT_MM, workers=None, run_timeout=None,
             board=None, commit=None, targets, tools=None, lock_path=None, say=print,
             complete=settings.COMPLETE):
    """Route n seeded variants of a prepared board; return (campaign.json as a dict, its archive directory).

    technology: 'base[,option...]' as in the snapshot. intent: the board's board.toml (names the board and fixes
    its hand and mechanical parts, which part_shift then leaves alone). decisions: {kind: path} of the decision
    files the board was made from, archived with it. kinds: what varies (variation.KINDS). run_timeout: seconds a
    run may take (default ROUND_TIMEOUT_S per round). board: the name to file it under (default the intent's name,
    else the board file's). targets: the targets.toml that names the structural threshold.
    """
    prepared = pathlib.Path(prepared_board).resolve()
    tools = tools or Tools()
    intent_doc = schemas.load_board(intent) if intent else None
    name = board or (intent_doc["name"] if intent_doc else prepared.stem)
    threshold = stats.load_threshold(targets, name)
    loaded = {kind: schemas.load(kind, path) for kind, path in sorted((decisions or {}).items())}
    variation.check_kinds(kinds)
    root = pathlib.Path(archive).resolve()
    if in_git_work_tree(root):
        raise ValueError("archive %s is inside a git working tree; campaigns archive KiCad boards, which the "
                         "repository never receives from a step: choose a directory outside it" % root)
    timeout = run_timeout or settings.ROUND_TIMEOUT_S * rounds
    with lock.machine_queue("%s seed %d" % (name, seed), lock_path, say=say):
        created = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
        cid = slug("%s_%s_seed%d" % (created.strftime("%Y-%m-%dT%H%M%S"), name, seed))
        home = root / slug(name) / cid
        home.mkdir(parents=True)        # raises if it exists: nothing in an archive is rewritten
        identity = tools.identity()
        snap = tools.snapshot(prepared, home / "snapshot.json", technology, intent=intent, source=str(prepared))
        tools.dsn(prepared, home / INPUT_DSN)
        class_layers = (intent_doc or {}).get("rules", {}).get("class_layers")
        pad_clearance = pad_clearances(intent_doc)
        resolved = resolve_technology(snap["technology"])
        router_rules = lambda text: rules.with_rules(text, snap, resolved, class_layers, pad_clearance)  # noqa: E731
        (home / INPUT_DSN).write_text(router_rules((home / INPUT_DSN).read_text()))
        nets = [net for net, _, _ in variation.network_nets((home / INPUT_DSN).read_text())]
        for kind, doc in loaded.items():
            _dump(doc, home / "decisions" / ("%s.json" % kind))
        held = variation.held_parts(snap, part_shift) if "part_shift" in kinds else {}
        variants = [variation.make_variant(snap, nets, seed, k, kinds, part_shift, held) for k in range(n)]
        variation.check_distinct(variants)
        for v in variants:
            _dump(v, home / "variants" / ("run%d.json" % v["run"]))
        count = _workers(workers, n, tools)
        say("campaign %s: %d runs, %d at a time, archive %s" % (cid, n, count, home))
        _dump(sorted([v["diameter"], v["drill"]] for v in resolved["via_types"].values()), home / VIA_TYPES)
        state = _Campaign(cid, home, prepared, technology, rounds, passes, timeout, tools, router_rules,
                          home / VIA_TYPES, complete, pad_clearance)
        with concurrent.futures.ThreadPoolExecutor(max_workers=count) as pool:
            try:
                done = list(pool.map(state.run_one, variants))
            except BaseException:
                state.stopping.set()
                pool.shutdown(wait=False, cancel_futures=True)
                tools.stop_all()
                raise
        sidecars = [side for side, _ in done]
        runs = [record for _, record in done if record is not None]
        for side in sidecars:
            say("  run %d: %s%s%s" % (side["run"], " / ".join(str(x["unrouted"]) for x in side["rounds"]) or "-",
                                      " unrouted" if side["status"] == "done" else " unrouted, then " + side["status"],
                                      "; completion: %s" % side["completion"]["status"].splitlines()[0]
                                      if "completion" in side else ""))
        uncounted = [side for side in sidecars if not side["rounds"]]
        if uncounted:
            (home / "campaign.md").write_text(
                "# Campaign %s\n\nNo statistics: these runs never had a board KiCad counted, and statistics over "
                "the others would count only the runs that worked. Fix the cause and run the campaign again; every "
                "run's record is in results/.\n\n%s\n" % (cid, "\n".join(
                    "- run %d: %s: %s" % (f["run"], f["status"], f["error"]) for f in uncounted)))
            raise RuntimeError("campaign %s: %d run(s) never had a board KiCad counted (see %s)"
                               % (cid, len(uncounted), home / "campaign.md"))
        version = next((r["router_version"] for s in sidecars for r in s["rounds"] if r.get("router_version")),
                       "unknown")
        st = stats.stats(runs)
        variation_doc = {"seed": seed, "kinds": list(kinds),
                         "why": "the router is repeatable on identical input, so each run "
                                "varies the input in a seeded way"}
        if "part_shift" in kinds:
            variation_doc["part_shift"] = part_shift
        doc = {"schema": SCHEMA, "id": cid, "board": name, "created": created.isoformat(),
               "router": {"name": ROUTER_NAME, "version": version,
                          "settings": dict(identity, rounds=rounds, passes=passes,
                                           optimizer_threads=settings.OPTIMIZER_THREADS, workers=count,
                                           run_timeout_s=timeout)},
               "input": {"snapshot": "snapshot.json", "technology": snap["technology"],
                         "decisions": {kind: "decisions/%s.json" % kind for kind in loaded}, "dsn": INPUT_DSN},
               "variation": variation_doc, "runs": runs, "stats": st,
               "note": stats.note(st, threshold, sidecars)}
        if commit:
            doc["commit"] = commit
        schemas.validate("campaign", doc)
        _dump(doc, home / "campaign.json")
        (home / "campaign.md").write_text(stats.markdown(doc, threshold, sidecars))
        return doc, home

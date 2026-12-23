"""Every tunable number of the route campaign, in one place, each with where it comes from.

A campaign routes N slightly different copies of one board and counts what
the router leaves unconnected. The values below decide how different the copies are, how long the router may work
and how many copies run at once.
"""
import os
import pathlib

PACKAGE_ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder

# ---- the variation: how each run's copy of the board differs from the input

# mm: the largest shift, along x and along y separately, of a free part. Chosen, to be tuned: small enough that it
# changes no design decision (well under the smallest clearance of the technology files in use and the gap the placer
# leaves between courtyards), large enough that the router sees different numbers in its input, which is all it
# takes to change its result (the router is repeatable on identical input and very sensitive to small changes).
PART_SHIFT_MM = 0.02
# What a campaign varies unless told otherwise: both kinds of variation.py.
DEFAULT_KINDS = ("net_order", "part_shift")
# Runs per campaign unless told otherwise: eight in parallel make one campaign of about an hour.
DEFAULT_RUNS = 8

# ---- the router

# The router's version the method is measured with. 2.6.0 against 2.5.0 on the same four placements and seeds:
# 27 of 32 runs complete against 3 of 32 (the first board), at 19 to 48 min a first round against 3 to 10.
FREEROUTING_VERSION = "2.6.0"
FREEROUTING_JAR = pathlib.Path(os.environ.get("PCBWEAVE_FREEROUTING_JAR", str(
    pathlib.Path.home() / ".pcbweave" / ("freerouting-%s.jar" % FREEROUTING_VERSION))))
# Freerouting needs Java 25; the host may have an older one, so it runs in this image.
DOCKER_IMAGE = "eclipse-temurin:25-jre"
# The most rounds per run; a run ends at the first round that leaves the board complete (run._finished). With
# Freerouting 2.5.0 the second and third rounds, which restart from the routed board, did most of the closing (one
# round left 42 open, three left 8 or 9). With 2.6.0 the first round does: of 32 runs on the first board, 26 were complete
# after it, a later round completed 1 more and took connections out of 3.
DEFAULT_ROUNDS = 3
# A run its router leaves incomplete is handed to the topological sketch (pcbweave.topo.complete), which closes what
# it can on one layer and keeps the router's copper elsewhere. Measured on twelve incomplete runs of two
# campaigns on the first board: 13 of 15 open connections closed, 11 boards complete to KiCad, 3 to 8 s a board for ten of them
# (pcbweave/topo/README.md).
# COMPLETE names which of run.COMPLETERS does it (None: a run stays as its router left it): "complete" as above;
# "route" (pcbweave.topo.route) negotiates the open connections with the router's wires through all the layers, with
# new vias, and then lowers the board's wire length and via count (slower: every wire that is not locked may move).
COMPLETE = "complete"
# Router passes per round (Freerouting -mp): the value the hand-layout scripts used before this tool. The router
# stops by itself when its score stops improving (22 passes in the measured round), so this is a ceiling, not the
# usual count.
DEFAULT_PASSES = 80
# The optimiser's threads (router.THREADS_OPTION): one, so parallel runs do not compete for cores. Whether the result
# depends on it is not known: "one and nine threads gave byte-identical results" was measured with -mt, which
# Freerouting 2.5.0 ignores (router.THREADS_OPTION), and its optimiser only runs on a fully routed board.
OPTIMIZER_THREADS = 1
# Java heap per run, MB (-Xmx). The measured round peaked at 427 MB of heap (fixtures/router/freerouting.log);
# chosen about 3.5 times that, so later rounds on a routed board have room.
JAVA_HEAP_MB = 1536
# MB a run takes from Docker's memory beyond its heap (the JVM's own code, threads and buffers). Chosen, to be tuned.
JVM_OVERHEAD_MB = 512
# The most runs at once: eight in parallel, as a campaign was measured. Fewer when Docker's memory holds fewer runs
# (JAVA_HEAP_MB + JVM_OVERHEAD_MB each), and never more than the campaign has runs.
MAX_WORKERS = 8
# Seconds one round may take before its container is stopped: the hand-layout scripts' timeout (3000 s). The slowest of
# 69 measured rounds took 1692 s (median 329 s), so this is under twice the slowest. A run's budget is this times its
# rounds, and no round gets more than this: one router run in 32 hung in its first round (2026-12-03) and would
# otherwise hold the machine for the whole run's budget.
ROUND_TIMEOUT_S = 3000
# Seconds the router keeps, of a round's time, to write its session after its own job limit (router.JOB_LIMIT_OPTION)
# stops it. Measured 2026-12-05 on the round that had hung (its optimiser stalled on one net with every connection
# routed): stopped by its own limit, Freerouting wrote the session within a second. Chosen with room for a loaded machine.
ROUTER_SAVE_S = 120
# Seconds `docker stop` gives the router to exit before Docker kills it: Docker's own default.
STOP_GRACE_S = 10

# KiCad's command line, for the design rules check of every board a run makes (KiCad 10's macOS install).
KICAD_CLI = os.environ.get("PCBWEAVE_KICAD_CLI", "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")

# ---- the machine-wide queue and the statistics

# One lock file per machine: two campaigns never run at once (campaigns share one machine).
LOCK_PATH = pathlib.Path(os.environ.get("PCBWEAVE_CAMPAIGN_LOCK",
                                        str(pathlib.Path.home() / ".pcbweave" / "campaign.lock")))

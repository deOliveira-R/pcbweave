"""Run Freerouting in Docker on one DSN file, with a time limit that really stops it.

Each round runs in its own container, named, so that it can be stopped by name: when the time limit passes (or the
campaign is interrupted), `docker stop NAME` ends the router. Killing only the `docker run` client would leave the
container routing in the background.

The router's directory is mounted by its absolute path (Docker needs one), read-write; the JAR read-only. The
container has no network: nothing from the board leaves the machine, and the router's update check has nothing to
call.
"""
from __future__ import annotations

import pathlib
import re
import subprocess
import threading
import time

from . import settings

CONTAINER_DIR = "/work"                 # where the round's directory appears inside the container
CONTAINER_JAR = "/app/freerouting.jar"
NAME_CHARACTERS = re.compile(r"[^A-Za-z0-9_.-]")   # Docker container names allow only these
BYTES_PER_MB = 1024 * 1024
# The optimiser's thread limit. Freerouting 2.5.0 ignores -mt (it sets router.max_threads; its log still reports
# optimizer.max_threads=9); this option is the one it obeys (probed 2026-12-03: its log then says max_threads=1).
THREADS_OPTION = "--router.optimizer.max_threads"
# Freerouting's own time limit for a job, as HH:MM:SS. At the limit it stops the stage it is in and still writes its
# session ("finished with state: TIMED_OUT"); a container stopped from outside writes nothing. Probed 2026-12-05 on
# Freerouting 2.5.0.
JOB_LIMIT_OPTION = "--router.job_timeout"


def container_name(campaign_id, run, round_):
    return NAME_CHARACTERS.sub("_", "pcbweave_%s_run%d_round%d" % (campaign_id, run, round_))


def clock(seconds):
    """Whole seconds as HH:MM:SS."""
    minutes, s = divmod(int(seconds), 60)
    return "%02d:%02d:%02d" % (*divmod(minutes, 60), s)


def command(name, workdir, dsn, ses, passes, threads=settings.OPTIMIZER_THREADS, jar=settings.FREEROUTING_JAR,
            image=settings.DOCKER_IMAGE, heap_mb=settings.JAVA_HEAP_MB, job_seconds=None):
    """The docker command for one round: DSN and SES are file names inside workdir. job_seconds: the router's own
    limit for the job (JOB_LIMIT_OPTION); None gives it none."""
    workdir, jar = pathlib.Path(workdir).resolve(), pathlib.Path(jar).resolve()
    return ["docker", "run", "--rm", "--name", name, "--network", "none",
            "-v", "%s:%s:ro" % (jar, CONTAINER_JAR), "-v", "%s:%s" % (workdir, CONTAINER_DIR),
            image, "java", "-Xmx%dm" % heap_mb, "-jar", CONTAINER_JAR,
            "-de", "%s/%s" % (CONTAINER_DIR, dsn), "-do", "%s/%s" % (CONTAINER_DIR, ses),
            "--gui.enabled=false", "-mp", str(passes), "%s=%d" % (THREADS_OPTION, threads)] + (
                [] if job_seconds is None else ["%s=%s" % (JOB_LIMIT_OPTION, clock(job_seconds))])


def stop(name):
    """Stop a container by name (nothing happens if it has already gone)."""
    subprocess.run(["docker", "stop", "--time", str(settings.STOP_GRACE_S), name], capture_output=True, text=True)


class Running:
    """The containers of a campaign that are routing now, so an interrupted campaign can stop them all."""

    def __init__(self):
        self._names, self._lock = set(), threading.Lock()

    def add(self, name):
        with self._lock:
            self._names.add(name)

    def discard(self, name):
        with self._lock:
            self._names.discard(name)

    def stop_all(self):
        with self._lock:
            names = sorted(self._names)
        for name in names:
            stop(name)


def run(cmd, name, log, timeout, running=None):
    """Run one round's container, appending its output to `log`. Returns (seconds, timed_out, exit code). After
    `timeout` seconds the container is stopped by name; it is also stopped if anything interrupts the wait."""
    running = running or Running()
    start = time.monotonic()
    timed_out = False
    with open(log, "a") as out:
        out.write("$ %s\n" % " ".join(cmd))
        out.flush()
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT)
        running.add(name)
        try:
            proc.wait(timeout=max(timeout, 0))
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            if proc.poll() is None:
                stop(name)
                proc.wait()
            running.discard(name)
    return time.monotonic() - start, timed_out, proc.returncode


def docker_memory_mb():
    """The memory Docker's machine has, MB (Docker Desktop runs containers in a virtual machine of fixed size)."""
    r = subprocess.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True, text=True, check=True)
    return int(r.stdout.strip()) // BYTES_PER_MB

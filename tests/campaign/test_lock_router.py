"""The machine-wide queue and the Docker command (no Docker needed)."""
import pathlib
import subprocess
import sys
import time

import pytest

from pcbweave.campaign import lock, router, settings


def test_a_second_campaign_cannot_take_the_queue(tmp_path):
    path = tmp_path / "campaign.lock"
    with lock.machine_queue("first", path):
        assert "first" in path.read_text()
        with pytest.raises(lock.Busy):
            with lock.machine_queue("second", path, wait=False):
                pass
        other = subprocess.run([sys.executable, "-c",
                                "from pcbweave.campaign import lock\n"
                                "try:\n"
                                "    with lock.machine_queue('third', %r, wait=False): print('took it')\n"
                                "except lock.Busy: print('busy')" % str(path)], capture_output=True, text=True)
        assert other.stdout.strip() == "busy"
    with lock.machine_queue("second", path, wait=False):
        assert "second" in path.read_text()


def test_a_waiting_campaign_says_who_holds_the_queue(tmp_path):
    path = tmp_path / "campaign.lock"
    holder = subprocess.Popen([sys.executable, "-c",
                               "import time\nfrom pcbweave.campaign import lock\n"
                               "with lock.machine_queue('holder', %r):\n    print('in', flush=True)\n"
                               "    time.sleep(1.5)" % str(path)], stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "in"
    said = []
    start = time.monotonic()
    with lock.machine_queue("waiter", path, say=said.append):
        waited = time.monotonic() - start
    holder.wait()
    assert said and "holder" in said[0] and waited > 0.5


def test_command_mounts_absolute_paths_one_thread_and_no_network(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "w").mkdir()
    cmd = router.command("pcbweave_x_run0_round1", "w", "round1.dsn", "round1.ses", 3, jar="fr.jar")
    assert not any(c.startswith(router.JOB_LIMIT_OPTION) for c in cmd)
    limited = router.command("pcbweave_x_run0_round1", "w", "round1.dsn", "round1.ses", 3, jar="fr.jar", job_seconds=2880)
    assert limited == cmd + ["--router.job_timeout=00:48:00"]
    mounts = [cmd[k + 1] for k, c in enumerate(cmd) if c == "-v"]
    assert all(pathlib.Path(m.split(":")[0]).is_absolute() for m in mounts)
    assert mounts[1] == "%s:/work" % (tmp_path / "w").resolve()
    assert "--router.optimizer.max_threads=1" in cmd and settings.OPTIMIZER_THREADS == 1
    assert cmd[cmd.index("-mp") + 1] == "3"
    assert cmd[cmd.index("--name") + 1] == "pcbweave_x_run0_round1"
    assert cmd[cmd.index("--network") + 1] == "none"
    assert "-Xmx%dm" % settings.JAVA_HEAP_MB in cmd


def test_container_names_are_docker_safe():
    assert router.container_name("2026-12-03T010203_my board:1", 2, 3) == "pcbweave_2026-12-03T010203_my_board_1_run2_round3"


def test_timeout_stops_the_container_by_name(tmp_path, monkeypatch):
    stopped = []

    def fake_stop(name):          # stands in for `docker stop NAME`: ends the stand-in container
        stopped.append(name)
        subprocess.run(["pkill", "-f", "campaign-test-%s" % name])
    monkeypatch.setattr(router, "stop", fake_stop)
    log = tmp_path / "run.log"
    start = time.monotonic()
    seconds, timed_out, code = router.run(["sh", "-c", "sleep 30; : campaign-test-ctr1"], "ctr1", log, 0.5)
    assert timed_out and stopped == ["ctr1"] and time.monotonic() - start < 10
    assert log.read_text().startswith("$ sh -c")


def test_a_finished_container_is_not_stopped(tmp_path, monkeypatch):
    stopped = []
    monkeypatch.setattr(router, "stop", stopped.append)
    seconds, timed_out, code = router.run(["sh", "-c", "echo routed"], "ctr2", tmp_path / "run.log", 10)
    assert not timed_out and code == 0 and stopped == [] and "routed" in (tmp_path / "run.log").read_text()

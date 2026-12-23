"""What the benchmark asks of the router, without running it."""
import json
from types import SimpleNamespace

import pytest

from pcbweave import bench
from pcbweave.bench import __main__ as command


@pytest.mark.parametrize("options, asked", [
    ([], []), (["--order", "3"], ["--order", "3"]), (["--improve", "300"], ["--improve", 300.0]),
    (["--order", "3", "--tries", "40"], ["--order", "3", "--tries", 40]), (["--mask"], ["--pad-clearance", 0.05])])
def test_the_routers_options_reach_it(options, asked, tmp_path, monkeypatch):
    (tmp_path / "job.json").write_text(json.dumps({"mask_opening": 0.05}))
    given = []
    monkeypatch.setattr(bench, "_step", lambda job, *argv, log: given.append(argv) or SimpleNamespace(returncode=0))
    assert command.main(["route", str(tmp_path), *options]) == 0
    assert given == [("route", tmp_path / "bare.snapshot.json", "-o", tmp_path / "out.json", *asked)]

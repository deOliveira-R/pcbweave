"""The parts of the package the README promises to scripts run by KiCad's own Python import there, with nothing but
the package's folder added to the path (as `pcbweave --where` gives it)."""
import subprocess

import pytest

from pcbweave import kicad
from pcbweave.__main__ import where
from pcbweave.snapshot import KICAD_PYTHON

PROMISED = ("pcbweave.snapshot", "pcbweave.kicad", "pcbweave.placer.kicad.export", "pcbweave.placer.kicad.route",
            "pcbweave.placer.geometry", "pcbweave.placer.problem")


@pytest.mark.skipif(not kicad.available(), reason="needs KiCad's Python")
def test_the_promised_modules_import_under_kicads_python():
    code = "import sys; sys.path.append(%r); import %s" % (where(), ", ".join(PROMISED))
    done = subprocess.run([KICAD_PYTHON, "-I", "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-2000:]

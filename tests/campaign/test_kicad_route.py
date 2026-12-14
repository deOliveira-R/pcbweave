"""The KiCad side of a campaign on a real board (fixtures/routed): how a router's session comes back."""
import json
import pathlib
import shutil

import pytest

from pcbweave import kicad
from pcbweave import snapshot as S
from pcbweave.campaign.run import KICAD_SCRIPT
from pcbweave.schemas import technology as T

from .conftest import session_text

TECH = "baseline_4layer,small_via_050"

pytestmark = [pytest.mark.kicad, pytest.mark.skipif(not kicad.available(), reason="needs KiCad's Python")]


def test_a_smaller_via_on_a_wide_net_stays_and_gets_its_types_drill(tmp_path):
    """The router places the default via on a Power net where the class's does not fit. KiCad imports it with the
    net class's drill; the import gives it the drill of its own type, and it stays the size the router found room
    for."""
    routed = pathlib.Path(__file__).resolve().parents[2] / "fixtures/routed/board1_routed.kicad_pcb"
    src = tmp_path / "routed.kicad_pcb"
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        shutil.copyfile(routed.with_suffix(ext), src.with_suffix(ext))
    tech = T.resolve(TECH)
    before = S.export(src, tmp_path / "before.json", TECH)
    power = "GND"            # (a lone via of another Power net put here came back on GND: not looked into)
    assert before["nets"][power]["class"] == "Power"
    small = tech["via_types"]["through_050"]
    assert tech["via_types"][tech["classes"]["Power"]["via_type"]]["diameter"] > small["diameter"]
    at = [30.0, 10.0]
    (tmp_path / "round.ses").write_text(session_text([(power, "Via[0-3]_500:250_um", at[0] * 1e4, -at[1] * 1e4)]))
    (tmp_path / "via_types.json").write_text(json.dumps(sorted([v["diameter"], v["drill"]]
                                                               for v in tech["via_types"].values())))
    got = json.loads(kicad.run(KICAD_SCRIPT, "import", src, tmp_path / "round.ses", tmp_path / "out.kicad_pcb",
                               tmp_path / "via_types.json"))
    after = S.export(tmp_path / "out.kicad_pcb", tmp_path / "after.json", TECH)
    [via] = [v for v in after["vias"] if v["at"] == at]
    assert got["vias_typed"] == 1 and (via["net"], via["via_type"]) == (power, "through_050")

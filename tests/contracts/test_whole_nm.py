"""Every length that goes to KiCad goes through `pcbweave.kicad.write.nm`, which rounds to the nanometre. pcbnew's own
FromMM cuts: a width of 0.2 mm that a file holds as 0.19999999999999998 becomes 199999 nm, under the board's least."""
from .conftest import ROOT

CUTS = "pcbnew." + "FromMM("


def test_no_length_is_cut_to_whole_nanometres():
    assert not [str(f) for f in sorted((ROOT / "pcbweave").rglob("*.py")) if CUTS in f.read_text() or "= " + CUTS[:-1] in f.read_text()]

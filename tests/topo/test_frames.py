"""A run as a film: one readable file a step, the board in it whole, and the run as it would have been."""
import xml.etree.ElementTree as ET

from pcbweave.topo import frames, watch
from pcbweave.topo.route import route
from tests.topo.test_complete import walled


def test_a_filmed_run_lays_the_same_copper_and_every_step_is_a_grid(tmp_path):
    b, said = walled(2.0), []
    film = frames.Frames(tmp_path / "film")
    done, plain = route(b, None, said.append, film), route(b)
    assert (done["tracks"], done["added_vias"]) == (plain["tracks"], plain["added_vias"])
    names = [d.get("file") for d in ET.parse(tmp_path / "film" / "run.pvd").iter("DataSet")]
    assert len(names) == sum(watch.kind(m) in watch.TRACED for m in said) > 1
    for name in names:
        (piece,) = ET.parse(tmp_path / "film" / name).iter("Piece")
        arrays = {a.get("Name"): a.text.split() for a in piece.iter("DataArray")}
        n = int(piece.get("NumberOfCells"))
        assert len(arrays["Points"]) == 3 * int(piece.get("NumberOfPoints")) and len(arrays["types"]) == n
        assert all(len(arrays[v]) == n for v in frames.VALUES)
        assert int(arrays["offsets"][-1]) == len(arrays["connectivity"])
    kinds = [float(k) for k in arrays["kind"]]                  # the last step: routed, with its vias, nothing short
    assert kinds.count(frames.VIA) == len(plain["added_vias"]) and frames.WIRE in kinds and frames.SHORT not in kinds

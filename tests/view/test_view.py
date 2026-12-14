"""The diagnostic picture: every pad of the layers drawn, marked nets labelled, a window honoured."""
import json
import pathlib
import xml.etree.ElementTree as ET

from pcbweave import view

FIXTURES = pathlib.Path(__file__).resolve().parents[2] / "fixtures"
SVG = "{http://www.w3.org/2000/svg}"


def test_picture_draws_the_layers_asked_and_marks_nets(tmp_path):
    snap = json.loads((FIXTURES / "synthetic/qfn16_lower_face.json").read_text())
    net = next(q["net"] for q in snap["parts"]["U1"]["pads"] if q["net"])
    root = ET.fromstring(view.svg(snap, layers=["B.Cu"], mark=[net]))
    on_layer = sum("B.Cu" in q["layers"] for p in snap["parts"].values() for q in p["pads"])
    pads = [e for e in root.iter(SVG + "polygon") if e.get("fill") == view.LAYER_COLOURS["B.Cu"]]
    assert len(pads) == on_layer
    marked = [e for e in pads if e.get("stroke") == view.MARK]
    labels = [e.text for e in root.iter(SVG + "text") if e.get("fill") == view.MARK]
    assert marked and len(labels) == len(marked) and all(t.endswith(net) for t in labels)
    out = tmp_path / "board.svg"
    assert view.main([str(FIXTURES / "synthetic/qfn16_lower_face.json"), "-o", str(out), "--window", "0,0,5,4"]) == 0
    assert ET.fromstring(out.read_text()).get("viewBox").split() == ["0.000", "0.000", "5.000", "4.000"]

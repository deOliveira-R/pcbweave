"""The picture of a layer: everything in the window is in it, and it is a file a browser can open."""
import xml.etree.ElementTree as ET

from pcbweave.topo.draw import draw
from pcbweave.topo.follow import follow
from pcbweave.topo.layer import Layer
from pcbweave.topo.picture import svg
from pcbweave.topo.sketch import Sketch
from tests.topo.test_follow import BOARD, C, W, pad

NS = "{http://www.w3.org/2000/svg}"


def board():
    sk = Sketch(Layer([pad(2, 5, "a<b"), pad(8, 5, "a<b"), pad(5, 5, "m")], BOARD, edge_clearance=C))
    follow(sk, {"n": ("a<b", W, C, [0], [1])}, {"n": [(2, 5), (3.5, 6), (6.5, 6), (8, 5)]})
    return sk


def test_the_whole_layer_is_drawn_with_its_wire_and_what_is_short():
    sk = board()
    (wid,), lines = sk.wires, draw(sk)[0]
    root = ET.fromstring(svg(sk, lines, short=[(wid, (5.0, 6.0), 0.01)]))
    tris = [t for t in sk.mesh.triangles() if not any(sk.mesh.is_helper(v) for v in t)]
    assert len(root.findall(NS + "polygon")) == len(tris)
    crossings = sum(len(x) for x in sk.cross.values())
    assert len(root.findall(NS + "circle")) == crossings + 1                # and the ring round the short place
    names = [t.text for t in root.iter(NS + "title")]
    assert any(n.startswith("wire %d: a<b" % wid) for n in names) and "wire %d is 0.0100 mm short" % wid in names


def test_what_is_outside_the_window_is_left_out():
    sk = board()
    root = ET.fromstring(svg(sk, draw(sk)[0], window=(0.1, 0.1, 0.5, 0.5)))
    assert not root.findall(NS + "circle")
    assert len(root.findall(NS + "polygon")) < len(sk.mesh.triangles())

"""The DSN reader, against the recorded router input and small texts."""
import math

import pytest

from pcbweave.report import dsn

from .conftest import ROUTER


@pytest.fixture(scope="module")
def d():
    return dsn.load(ROUTER / "board1_unrouted.dsn")


def test_reads_the_whole_file(d, router_snapshot):
    assert d.unit == "um"
    assert d.layer_names() == [l["name"] for l in router_snapshot["layers"]]
    assert len(d.vias) == len(router_snapshot["vias"]) == 99
    assert len(d.wires) == 163
    assert all(v.fixed for v in d.vias) and all(w.fixed for w in d.wires)
    assert d.default_clearance == pytest.approx(0.2) and d.clearance_by_type == {"smd_smd": pytest.approx(0.05)}
    assert d.via_diameters["Via[0-3]_600:300_um"] == pytest.approx(0.6)
    (c,) = d.classes
    assert c.use_via == ["Via[0-3]_600:300_um"] and c.clearance == pytest.approx(0.2)


def test_frame_is_the_snapshots(d, router_snapshot):
    """The DSN's y points up: after the reader's flip its outline is the snapshot's."""
    ours = sorted((round(x, 2), round(y, 2)) for x, y in router_snapshot["outline"])
    theirs = sorted((round(x, 2), round(y, 2)) for x, y in d.boundary)
    assert ours == theirs
    for v in router_snapshot["vias"]:
        assert any(w.net == v["net"] and math.hypot(w.at[0] - v["at"][0], w.at[1] - v["at"][1]) < 1e-3 for w in d.vias)


def test_holes_of_a_back_side_part_land_on_its_drilled_pads(d, router_snapshot):
    """A part on the back is mirrored and turned by the reader; each round keep-out of the file must then be centred on
    a drilled pad of that part, which a wrong mirror or turn would miss."""
    circles = [k for k in d.keepouts if k.owner and k.circle is not None and k.layer == "F.Cu"]
    assert len(circles) == 9
    for k in circles:
        pads = [p for p in router_snapshot["parts"][k.owner]["pads"] if p["drill"]]
        assert any(math.hypot(p["x"] - k.circle[0][0], p["y"] - k.circle[0][1]) < 1e-3 for p in pads), (k.owner, k.circle)


def test_a_rule_area_inside_a_back_side_part_lands_where_the_snapshot_has_it(d, router_snapshot):
    (twin,) = [z for z in router_snapshot["keepouts"] if z["part"]]
    (k,) = [k for k in d.keepouts if k.owner == twin["part"] and k.kind == "via_keepout"]
    assert k.layer in twin["layers"] and k.blocks_vias and not k.blocks_tracks
    assert sorted(round(x, 2) for p in k.polygon for x in p) == sorted(round(x, 2) for p in twin["polygon"] for x in p)


def test_a_lone_quote_declaration_does_not_break_the_reader():
    tree = dsn.parse_tree('(pcb x (parser (string_quote ") (host_cad "a b")) (unit um))')
    assert dsn.kid(tree, "unit") == ["unit", "um"] and dsn.kid(tree, "parser")[2] == ["host_cad", "a b"]


@pytest.mark.parametrize("text", ["(notpcb x)", "(pcb x", "(pcb x))", "(pcb x) (pcb y)"])
def test_rejects_what_is_not_a_dsn(text):
    with pytest.raises(dsn.DsnError):
        dsn.Dsn(dsn.parse_tree(text))


def test_a_wire_it_cannot_read_is_counted_not_hidden():
    text = '(pcb x (unit um) (wiring (wire (qarc F.Cu 200 0 0 100 100 0 100)(net A)(type fix))))'
    d = dsn.Dsn(dsn.parse_tree(text))
    assert d.unread_wires == 1 and d.wires == []


def test_a_keepout_on_every_layer_is_put_on_each_layer():
    text = ('(pcb x (unit um) (structure (layer F.Cu (type signal)) (layer B.Cu (type signal))'
            ' (keepout "" (polygon pcb 0 0 0 1000 0 1000 1000))))')
    d = dsn.Dsn(dsn.parse_tree(text))
    assert sorted(k.layer for k in d.keepouts) == ["B.Cu", "F.Cu"]

"""The router's rules come from the technology file (pcbweave.campaign.rules), on the recorded router input."""
import pathlib

import pytest

from pcbweave import schemas
from pcbweave.campaign import rules
from pcbweave.report import dsn
from pcbweave.schemas.technology import resolve


FIXTURE = pathlib.Path(__file__).resolve().parents[2] / "fixtures" / "router"


@pytest.fixture(scope="module")
def case():
    snap = schemas.load("snapshot", FIXTURE / "snapshot.json")
    return (FIXTURE / "board1_unrouted.dsn").read_text(), snap, resolve(snap["technology"])


def _classes(text, tmp_path):
    path = tmp_path / "out.dsn"
    path.write_text(text)
    return {c.name: c for c in dsn.load(path).classes}


def test_every_class_has_the_technology_rules(case, tmp_path):
    text, snap, tech = case
    got = _classes(rules.with_rules(text, snap, tech), tmp_path)
    assert set(got) == {n["class"] for n in snap["nets"].values()}
    for name, c in got.items():
        want = tech["classes"][name]
        assert (c.width, c.clearance) == (want["track_width"], round(want["clearance"] + rules.ARC_MARGIN, 6))
        assert c.use_via == [rules.padstack_name(tech, want["via_type"])]
        assert {n for n in c.nets if n in snap["nets"]} == {n for n, v in snap["nets"].items() if v["class"] == name}


def test_the_recorded_input_had_one_class(case, tmp_path):
    text, _, _ = case
    assert list(_classes(text, tmp_path)) == ["kicad_default"]


def test_nothing_but_the_rules_changes(case):
    text, snap, tech = case
    out = rules.with_rules(text, snap, tech)
    for word in ("placement", "wiring"):
        a, b = rules._section(text, word)
        c, d = rules._section(out, word)
        assert text[a:b] == out[c:d]
    assert rules.with_rules(out, snap, tech) == out


def test_class_layers_become_use_layer(case):
    text, snap, tech = case
    out = rules.with_rules(text, snap, tech, {"Fine": ["B.Cu", "In2.Cu"]})
    block = out[out.index("(class Fine"):]
    assert "(use_layer B.Cu In2.Cu)" in block[:block.index("(rule")]


def test_a_via_type_not_on_the_board_gets_a_padstack(case):
    text, snap, tech = case
    tech = resolve({"base": tech["name"].split("+")[0], "options": ["small_via_050", "blind_f_in1"]})
    tech["classes"]["Fine"] = dict(tech["classes"]["Fine"], via_type="blind_f_in1")
    out = rules.with_rules(text, snap, tech)
    name = rules.padstack_name(tech, "blind_f_in1")
    library = out[slice(*rules._section(out, "library"))]
    assert '(padstack "%s"' % name in library and "(shape (circle In1.Cu" in library.split(name)[1][:200]


def test_the_edge_gets_a_strip_on_every_layer(case, tmp_path):
    text, snap, tech = case
    out = rules.with_rules(text, snap, tech)
    strips = out.count("(keepout %s " % rules.EDGE_STRIP)
    segments = sum(1 for poly in [snap["outline"]] + snap["cutouts"] for a, b in zip(poly, poly[1:] + poly[:1]) if a != b)
    assert strips == segments * len(tech["stackup"]["copper_layers"])
    path = tmp_path / "edge.dsn"
    path.write_text(out)
    dsn.load(path)                                   # still a DSN the report's reader takes
    assert rules.with_rules(out, snap, tech) == out


def _distance_to_edge(point, polygon):
    """The shortest distance from a point inside a polygon to its boundary."""
    out = []
    for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]):
        dx, dy = x1 - x0, y1 - y0
        t = max(0.0, min(1.0, ((point[0] - x0) * dx + (point[1] - y0) * dy) / (dx * dx + dy * dy)))
        out.append(((x0 + t * dx - point[0]) ** 2 + (y0 + t * dy - point[1]) ** 2) ** 0.5)
    return min(out)


def test_a_pad_clearance_becomes_a_keep_out_round_every_pad(case, tmp_path):
    """The Tag-Connect's pads (board.toml: nothing within 0.5 mm of them) each get a keep-out for tracks and vias on
    their layer, reaching the clearance beyond the pad and at most PAD_ARC_TOLERANCE farther (without it the router
    had run tracks through the pad field)."""
    text, snap, tech = case
    ref, clearance = "J202", 0.5
    out = rules.with_rules(text, snap, tech, pad_clearance={ref: clearance})
    path = tmp_path / "pads.dsn"
    path.write_text(out)
    found = [k for k in dsn.load(path).keepouts if k.owner is None and k.kind == "keepout"]
    pads = [p for p in snap["parts"][ref]["pads"] if p["layers"]]
    assert out.count("(keepout %s " % rules.PAD_STRIP) == sum(len(p["layers"]) for p in pads) == 10
    for p in pads:
        r = p["size"][0] / 2.0              # the Tag-Connect's contact pads are circles
        mine = [k for k in found if k.layer in p["layers"] and _inside((p["x"], p["y"]), k.polygon)]
        assert len(mine) == 1 and mine[0].blocks_tracks and mine[0].blocks_vias
        poly = mine[0].polygon
        reach = [((x - p["x"]) ** 2 + (y - p["y"]) ** 2) ** 0.5 for x, y in poly]
        assert _distance_to_edge((p["x"], p["y"]), poly) >= r + clearance - DSN_ROUNDING
        assert max(reach) <= r + clearance + rules.PAD_ARC_TOLERANCE + DSN_ROUNDING
    assert rules.with_rules(out, snap, tech, pad_clearance={ref: clearance}) == out
    assert rules.with_rules(out, snap, tech) == rules.with_rules(text, snap, tech)     # removed when no longer asked


DSN_ROUNDING = 0.001        # mm: the DSN states micrometres to three decimals; the reader's polygon is that close


def _inside(point, polygon):
    x, y = point
    hit = False
    for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit

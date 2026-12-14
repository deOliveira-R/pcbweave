"""Helpers for the report's tests: fixtures, and a small Specctra DSN written by hand for the router-input check."""
import copy
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
FIXTURES = ROOT / "fixtures"
ROUTER = FIXTURES / "router"


def read(path):
    return json.loads(pathlib.Path(path).read_text())


@pytest.fixture(scope="session")
def router_snapshot():
    return read(ROUTER / "snapshot.json")


@pytest.fixture(scope="session")
def board1():
    return read(FIXTURES / "board1_rev_c/snapshot.json")


@pytest.fixture(scope="session")
def board1_zones():
    return read(FIXTURES / "board1_rev_c/zones.json")


@pytest.fixture
def overfull():
    return read(FIXTURES / "synthetic/overfull_zone.json"), read(FIXTURES / "synthetic/overfull_zone.zones.json")


# A 20 x 20 mm DSN in micrometres with the technology's four layers. The DSN's y axis points up, so a board point (x, y)
# is written as (x, -y).
DSN_TEMPLATE = """(pcb tiny.dsn
  (parser (string_quote ") (space_in_quoted_tokens on) (host_cad "test") (host_version "0"))
  (resolution um 10)
  (unit um)
  (structure
    (layer F.Cu (type signal) (property (index 0)))
    (layer In1.Cu (type power) (property (index 1)))
    (layer In2.Cu (type signal) (property (index 2)))
    (layer B.Cu (type signal) (property (index 3)))
    (boundary (path pcb 0  0 0  20000 0  20000 -20000  0 -20000  0 0))
{keepouts}
    (via "Via[0-3]_600:300_um")
    (rule (width {width}) (clearance {clearance}) (clearance 50 (type smd_smd)))
  )
  (placement)
  (library
    (padstack "Via[0-3]_600:300_um"
      (shape (circle F.Cu 600)) (shape (circle In1.Cu 600)) (shape (circle In2.Cu 600)) (shape (circle B.Cu 600))
      (attach off)))
  (network
    (net SIG (pins))
    (class kicad_default SIG VCC GND (circuit (use_via "Via[0-3]_600:300_um")) (rule (width {width}) (clearance {clearance}))))
  (wiring
{wiring}
  )
)
"""


def keepout_text(kind, layer, box):
    x0, y0, x1, y1 = [round(v * 1000) for v in box]
    return '    (%s "" (polygon %s 0  %d %d  %d %d  %d %d  %d %d  %d %d))' % (
        kind, layer, x0, -y0, x1, -y0, x1, -y1, x0, -y1, x0, -y0)


def tiny_dsn(tmp_path, keepouts=(), vias=(), clearance=150, width=200):
    """A DSN with these keep-outs [(kind, layer, box)] and fixed vias [(net, x, y)]; returns its path."""
    wiring = "\n".join('    (via "Via[0-3]_600:300_um"  %d %d (net %s)(type fix))' % (round(x * 1000), -round(y * 1000), n)
                       for n, x, y in vias)
    text = DSN_TEMPLATE.format(keepouts="\n".join(keepout_text(*k) for k in keepouts), wiring=wiring,
                               clearance=clearance, width=width)
    path = tmp_path / "tiny.dsn"
    path.write_text(text)
    return str(path)


def tiny_snapshot(base, vias=(), keepouts=()):
    """A synthetic snapshot with these locked vias [(net, x, y)] and keep-out boxes [(forbids, layers, box)]."""
    s = copy.deepcopy(base)
    s["vias"] = [{"net": n, "at": [x, y], "diameter": 0.6, "drill": 0.3, "layers": ["F.Cu", "B.Cu"],
                  "via_type": "through_060", "locked": True} for n, x, y in vias]
    s["tracks"] = []
    s["keepouts"] = [{"name": "test area", "layers": layers, "polygon": [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]],
                                                                          [b[0], b[3]]],
                      "forbids": forbids, "part": None, "local": None} for forbids, layers, b in keepouts]
    return s

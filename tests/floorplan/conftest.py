"""Helpers for the floor plan's tests: fixtures, a minimal board.toml built as a dict for the synthetic boards, and
independent geometric checks of a zones.json (sampled points, not the floor plan's own rasters)."""
import copy
import json
import pathlib

import numpy as np
import pytest

from pcbweave import floorplan, schemas, snapshot as S
from pcbweave.geometry.primitives import points_in_polygon

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
FIXTURES = ROOT / "fixtures"
BOARD1 = FIXTURES / "board1_rev_c/snapshot.json"
BOARD1_INTENT = ROOT / "fixtures/board1/board.toml"
BOARD1_HAND_ZONES = FIXTURES / "board1_rev_c/zones.json"
BOARD1_PLANNED = FIXTURES / "board1_planned"         # the flow's board before placement, with its first decisions
OVERFULL = FIXTURES / "synthetic/overfull_zone.json"
OVERFULL_ZONES = FIXTURES / "synthetic/overfull_zone.zones.json"
SAMPLE = 0.05          # mm: sampling step of the independent geometric checks (the contract's area grid)


def read(path):
    return json.loads(pathlib.Path(path).read_text())


def board(islands, target_fill, edge_margin=0.5, zone_margin=0.1, keepouts=(), separation=(), external_parts=()):
    """A minimal valid board.toml (as a dict) for a synthetic snapshot. islands: {name: {face, parts, role?,
    target_fill?}}."""
    b = {"schema": "pcbweave-board/1", "name": "synthetic", "description": "floor plan test board",
         "kicad_board": "none", "technology": {"base": "baseline_4layer", "options": []},
         "faces": {"F": "upper", "B": "lower"},
         "mechanics": {"source": "none", "transform": {"swap_xy": False, "offset": [0.0, 0.0]}, "keepouts": []},
         "placement": {"grid": 0.25, "gap": 0.4, "edge_margin": edge_margin, "zone_margin": zone_margin,
                       "external_net_weight": 4.0, "external_parts": list(external_parts), "target_fill": target_fill,
                       "spring_weight": 2.0, "preroute_clearance": 0.2,
                       "origins": {k: "test" for k in ("grid", "gap", "edge_margin", "zone_margin",
                                                       "external_net_weight", "external_parts", "target_fill",
                                                       "spring_weight", "preroute_clearance")}},
         "positions": {}, "islands": {n: dict(v, why="test") for n, v in islands.items()},
         "keepouts": [dict(k, why="test") for k in keepouts],
         "separation": [dict(s, why="test") for s in separation], "mcu": {}, "routes": []}
    return schemas.validate("board", b)


def with_islands(snap, islands, fixed=()):
    """A copy of a snapshot whose parts carry these islands ({name: [refs]}) and with these parts fixed."""
    s = copy.deepcopy(snap)
    for name, refs in islands.items():
        for r in refs:
            s["parts"][r]["island"] = name
    for r in fixed:
        s["parts"][r]["fixed"], s["parts"][r]["fixed_reason"] = True, "hand"
    return schemas.validate_snapshot(s)


@pytest.fixture(scope="session")
def board1():
    return read(BOARD1)


@pytest.fixture(scope="session")
def board1_board():
    return schemas.load_board(BOARD1_INTENT)


@pytest.fixture(scope="session")
def planned():
    """(snapshot with its pin map, access.json, preroutes.json) of fixtures/board1_planned: what the flow's floor plan
    and placement read after its first escape pass."""
    snap = S.planned(read(BOARD1_PLANNED / "snapshot.json"), pinmap=read(BOARD1_PLANNED / "pinmap.json"))
    return snap, read(BOARD1_PLANNED / "access.json"), read(BOARD1_PLANNED / "preroutes.json")


@pytest.fixture(scope="session")
def planned_plan(planned, board1_board):
    snap, access, preroutes = planned
    return floorplan.plan(snap, board1_board, access, None, preroutes)


@pytest.fixture(scope="session")
def board1_plan(board1, board1_board):
    return floorplan.plan(board1, board1_board)


def zone_samples(zone, step=SAMPLE):
    """Sample points inside a zone polygon (centres of a step grid)."""
    P = np.asarray(zone["polygon"], float)
    (x0, y0), (x1, y1) = P.min(0), P.max(0)
    X, Y = np.meshgrid(np.arange(x0 + step / 2, x1, step), np.arange(y0 + step / 2, y1, step))
    m = points_in_polygon(X, Y, [tuple(p) for p in zone["polygon"]])
    return X[m], Y[m]


def keepout_polygons(snap, brd, face):
    """Every area no part may stand on, on this face: the snapshot's rule areas that forbid footprints, its cut-outs,
    and board.toml's part keep-out boxes at their part's place."""
    layer = schemas.OUTER_LAYER[face]
    out = [k["polygon"] for k in snap["keepouts"] if layer in k["layers"] and "footprints" in k["forbids"]]
    out += snap["cutouts"]
    for k in brd.get("keepouts", []):
        if face in k["faces"] and "footprints" in k["forbids"]:
            p = snap["parts"][k["part"]]
            x0, y0, x1, y1 = p["x"] + k["box"][0], p["y"] + k["box"][1], p["x"] + k["box"][2], p["y"] + k["box"][3]
            out.append([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
    return out


def off_limits(snap, brd, zones):
    """[(zone, samples outside the board, samples on a keep-out)] for every zone."""
    rows = []
    for z in zones["zones"]:
        X, Y = zone_samples(z)
        outside = int((~points_in_polygon(X, Y, [tuple(p) for p in snap["outline"]])).sum())
        on = np.zeros(X.shape, bool)
        for poly in keepout_polygons(snap, brd, z["face"]):
            on |= points_in_polygon(X, Y, [tuple(p) for p in poly])
        rows.append((z["name"], outside, int(on.sum())))
    return rows


def zone_of(zones, island):
    return next((z for z in zones["zones"] if island in z["islands"]), None)


def courtyard_centre(part):
    c = S.courtyard(part)
    xs, ys = [p[0] for p in c], [p[1] for p in c]
    return ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)

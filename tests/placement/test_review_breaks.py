"""Adversarial probes of placement (pcbweave.placement): geometry of every quarter turn on both faces, against the
snapshot's own transform."""
import json
import pathlib

import pytest

from pcbweave import snapshot as S
from pcbweave.placement import problem as P
from pcbweave.placer.geometry import ROTS

from .conftest import intent, read

FIX = pathlib.Path(__file__).resolve().parents[2] / "fixtures"


def _box(poly):
    xs = [p[0] for p in poly]; ys = [p[1] for p in poly]
    return [min(xs), min(ys), max(xs), max(ys)]


@pytest.mark.parametrize("src", ["synthetic/qfn16_lower_face.json", "board1_rev_c/snapshot.json"])
@pytest.mark.parametrize("face", ["F", "B"])
def test_every_turn_and_face_matches_snapshot(src, face):
    snap = json.loads((FIX / src).read_text())
    for ref, part in snap["parts"].items():
        if part["rotation"] % 90:
            continue
        geom = P.part_geom(part, face)
        for rot in ROTS:
            moved = S.apply_placement(snap, {ref: (10.0, 20.0, rot)}, {ref: face})["parts"][ref]
            want = _box(S.courtyard(moved))
            g = geom[rot]
            got = [10.0 + g["box"][0], 20.0 + g["box"][1], 10.0 + g["box"][2], 20.0 + g["box"][3]]
            assert got == pytest.approx(want, abs=1e-3), (ref, face, rot)
            for (dx, dy), pad in zip(g["pads"], moved["pads"]):
                assert (10.0 + dx, 20.0 + dy) == pytest.approx((pad["x"], pad["y"]), abs=1e-3), (ref, face, rot)


@pytest.mark.parametrize("face", ["F", "B"])
def test_carried_discs_follow_the_part_at_every_turn(face):
    """A free part's reserved sites (frame = the part) must sit where site_on_board puts them after the part is
    placed at any quarter turn on either face."""
    from .conftest import reserved_access
    snap = read("qfn16_lower_face.json")
    tpl = read("qfn16.fanout.json")
    access = reserved_access(snap, tpl)
    zones = {"schema": "pcbweave-zones/1", "source": "t", "zones": [
        {"name": "core", "face": face, "polygon": [[2, 2], [18, 2], [18, 18], [2, 18]], "islands": ["core"]}]}
    prob = P.build(snap, intent(), zones, access, zone="core")["problem"]
    g = prob["parts"]["U1"]["geom"]
    for rot in ROTS:
        moved = S.apply_placement(snap, {"U1": (7.0, 9.0, rot)}, {"U1": face})
        for f in "FB":
            want = sorted(tuple(round(c, 3) for c in S.site_on_board(moved, s)[0])
                          for s in access["sites"] if f in P.via_faces(
                              __import__("pcbweave.schemas.technology", fromlist=["x"]).resolve(snap["technology"]),
                              s["via_type"]))
            got = sorted((round(7.0 + dx, 3), round(9.0 + dy, 3)) for dx, dy, _ in g[str(rot)]["reserved"][f])
            assert got == want, (face, rot, f)


def test_key_part_in_a_mechanical_row_is_not_turned():
    """A mechanical row keeps its parts as the housing fixes them; refine() must not turn one of its members."""
    from pcbweave.placement import search
    from pcbweave.placer.board import Board
    from .test_search import TURN, part, problem
    pads = [(-1.5, 0.0), (1.5, 0.0), (0.0, 1.0)]
    anchors = {"K%d" % k: part(15 + x, 10 + y, [(0, 0)], ["N%d" % k], half=(0.3, 0.3), fixed=True)
               for k, (x, y) in enumerate(TURN[180](px * 3, py * 3) for px, py in pads)}
    parts = dict(anchors, T=part(15, 10, pads, ["N0", "N1", "N2"], half=(2.0, 1.5)))
    prob = problem(parts)
    row = {"name": "hdr", "parts": ["T"], "axis": "x", "kind": "mechanical"}
    out = search.refine(prob, Board(prob).placement(), rows=[row])
    assert out["turned"] == {}, out["turned"]


def test_keepout_of_a_free_part_does_not_stay_behind():
    """A keep-out a part carries moves with it; for a free part it must not be a fixed obstacle at its old place."""
    snap = read("plane_pads.json")
    ref = next(r for r, p in snap["parts"].items() if not p["fixed"] and p["face"] == "F")
    zones = {"schema": "pcbweave-zones/1", "source": "t", "zones": [
        {"name": "z", "face": "F", "polygon": [[0, 0], [30, 0], [30, 20], [0, 20]],
         "islands": [snap["parts"][ref]["island"]]}]}
    if snap["parts"][ref]["island"] is None:
        snap["parts"][ref]["island"] = "i"
        zones["zones"][0]["islands"] = ["i"]
    kp = intent(keepouts=[{"part": ref, "box": [-1, -1, 1, 1], "faces": ["F"], "forbids": ["footprints"],
                           "kind": "mechanical", "why": "test"}])
    built = P.build(snap, kp, zones, zone="z")
    assert ref in built["free"]
    p = snap["parts"][ref]
    stale = [p["x"] - 1, p["y"] - 1, p["x"] + 1, p["y"] + 1]
    assert stale not in built["problem"]["obstacles"]["F"]["rects"]

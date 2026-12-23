"""board -> snapshot -> board copy changes nothing; the frame rule is KiCad's. Needs KiCad (skipped without it).
The board is board1 at rev_c (fixtures/board1_rev_c, beside its snapshot and pin map).

The round trip is the strong form: every part is moved, turned and (one in three) flipped on a stripped copy, then
the writer puts back the original placement, the locked vias (as access.json) and the locked tracks (as
preroutes.json), and a fresh export must equal the original in parts, pads, nets and locked copper. A pin map written
by the writer gives the board exactly the pad nets pcbweave.snapshot.planned gives the snapshot."""
import collections
import copy
import pathlib
import shutil

import pytest

from pcbweave import kicad as K, schemas, snapshot as S
from pcbweave.kicad.recipe import STOCK_FOOTPRINTS

from .conftest import FIXTURES, moved_pinmap, read

pytestmark = [pytest.mark.kicad, pytest.mark.skipif(not K.available(), reason="KiCad's Python not installed")]
TECH = "baseline_4layer,small_via_050"
BOARD = FIXTURES / "board1_rev_c/board1_rev_c.kicad_pcb"
BOARD2 = FIXTURES / "board2/board2.kicad_pcb"          # a second board, with footprints board1 lacks
PROJECT_FILES = (".kicad_pcb", ".kicad_pro", ".kicad_dru")
OWN_FOOTPRINTS = FIXTURES / "footprints/custom.pretty"     # the custom footprints these boards use
GRID_TOL = schemas.FRAME_TOL     # mm: KiCad's 1 nm grid, rounded once each way
SCRAMBLE = (1.0, -0.5, 90.0)        # mm, mm, degrees added to every part before the original placement is written back
FLIP_EVERY = 3
SHIFT = (0.3, -0.1)                 # mm in the pad's own frame: how far its copper is shifted
ESCAPE = 1.15                       # mm from a QFN pad's centre straight out of the row: clear of the neighbouring pads


def board_copy(dest, board=BOARD):
    """A copy of a fixture board with its project files: the tests never write beside the fixture."""
    dest.mkdir(parents=True, exist_ok=True)
    for ext in PROJECT_FILES:
        shutil.copyfile(board.with_suffix(ext), (dest / board.name).with_suffix(ext))
    return dest / board.name


@pytest.fixture(scope="module")
def work(tmp_path_factory):
    d = tmp_path_factory.mktemp("roundtrip")
    src = board_copy(d / "src")
    a = S.export(src, d / "a.json", TECH)
    K.strip(src, d / "stripped.kicad_pcb", "tracks")
    return d, src, a


def close(a, b):
    return abs(a - b) <= GRID_TOL


def locked(s):
    tk = collections.Counter((t["net"], t["layer"], t["width"], tuple(t["start"]), tuple(t["end"])) for t in s["tracks"] if t["locked"])
    vk = collections.Counter((v["net"], tuple(v["at"]), v["diameter"], v["drill"], tuple(v["layers"])) for v in s["vias"] if v["locked"])
    return tk, vk


def test_round_trip_changes_nothing(work):
    d, src, a = work
    pl = S.placement_of(a)
    scrambled = {r: [x + SCRAMBLE[0], y + SCRAMBLE[1], (rot + SCRAMBLE[2]) % 360] for r, (x, y, rot) in pl.items()}
    other = copy.deepcopy(a)
    for k, r in enumerate(sorted(pl)):
        if k % FLIP_EVERY == 0:
            other["parts"][r]["face"] = S.other_face(a["parts"][r]["face"])
    K.write(d / "stripped.kicad_pcb", d / "scrambled.kicad_pcb", TECH, placement=scrambled, faces=other)
    access, pre = S.locked_copper(a)
    K.write(d / "scrambled.kicad_pcb", d / "back.kicad_pcb", TECH, placement=pl, faces=a, access=access, preroutes=pre)
    b = S.export(d / "back.kicad_pcb", d / "b.json", TECH)
    assert b["parts"] == a["parts"]
    assert b["nets"] == a["nets"]
    assert b["keepouts"] == a["keepouts"] and b["copper_zones"] == a["copper_zones"]
    assert [k for k in a["keepouts"] if k["part"]], "the footprint keep-outs (J202's) take part in the round trip"
    ta, va = locked(a)
    tb, vb = locked(b)
    assert sum(ta.values()) > 0 and sum(va.values()) > 0
    assert (tb, vb) == (ta, va)
    assert not [t for t in b["tracks"] + b["vias"] if not t["locked"]]


def test_a_moved_part_lands_where_the_frame_rule_says(work):
    d, src, a = work
    u = a["parts"]["U201"]
    j = a["parts"]["J202"]                                      # carries a rule area of its own (B.Cu, no vias)
    move = {"U201": [u["x"] + 1.0, u["y"] - 2.0, (u["rotation"] + 90) % 360], "R253": [30.0, 10.0, 45.0],   # 45: off the quarter turns
            "J202": [j["x"] + 3.0, j["y"] - 4.0, 30.0],
            "J205": [a["parts"]["J205"]["x"], a["parts"]["J205"]["y"] - 3.0, 37.0]}   # J205: no courtyard, its body box
    faces = {"R253": S.other_face(a["parts"]["R253"]["face"]), "J202": S.other_face(j["face"]),
             "C105": S.other_face(a["parts"]["C105"]["face"])}  # C105: a face change with no new position
    predicted = S.apply_placement(a, move, faces)
    snap_faces = copy.deepcopy(a)
    for ref, face in faces.items():
        snap_faces["parts"][ref]["face"] = face
    K.write(d / "stripped.kicad_pcb", d / "moved.kicad_pcb", TECH, placement=move, faces=snap_faces)
    b = S.export(d / "moved.kicad_pcb", d / "moved.json", TECH)
    [kb] = [k for k in b["keepouts"] if k["part"] == "J202"]
    [kp] = [k for k in predicted["keepouts"] if k["part"] == "J202"]
    assert kb["layers"] == kp["layers"] == ["F.Cu"] and kb["local"] == kp["local"]
    assert S.same_polygon(S.canonical(kb["polygon"]), S.canonical(kp["polygon"]), GRID_TOL)
    for ref in list(move) + ["C105"]:
        got, want = b["parts"][ref], predicted["parts"][ref]
        assert (got["face"], got["x"], got["y"], got["rotation"]) == (want["face"], want["x"], want["y"], want["rotation"])
        # library-frame shapes do not depend on where the part stands (a box courtyard included)
        assert S.same_polygon(got["courtyard"], want["courtyard"], GRID_TOL)
        assert len(got["paste"]) == len(want["paste"])
        assert all(S.same_polygon(g, w, GRID_TOL) for g, w in zip(got["paste"], want["paste"]))
        for g, w in zip(got["pads"], want["pads"]):
            # KiCad keeps positions on a 1 nm grid: at 45 degrees a pad lands up to a nanometre or two off the exact rule
            assert g["layers"] == w["layers"] and close(g["x"], w["x"]) and close(g["y"], w["y"])
            assert close(g["at"][0], w["at"][0]) and close(g["at"][1], w["at"][1])


def test_a_pad_is_where_its_copper_is(work):
    """A footprint may shift a pad's copper from the pad's position (KiCad's pad offset): 'at' goes with the copper, the
    hole stays, and nothing else of the snapshot changes."""
    d, src, a = work
    out = board_copy(d / "shifted")
    K.run(pathlib.Path(__file__).with_name("kicad_shift_pads.py"), src, out, *SHIFT)
    b = S.export(out, d / "shifted.json", TECH)                 # (the export validates: the copper's middle is at 'at')
    seen = collections.Counter()
    for ref, part in a["parts"].items():
        for i, (old, new) in enumerate(zip(part["pads"], b["parts"][ref]["pads"], strict=True)):
            if new == old:
                continue
            seen[part["face"], old["kind"]] += 1
            want = S.local_to_board(SHIFT, old["x"], old["y"], S.pad_angle(part, old), "F")
            assert close(new["x"], want[0]) and close(new["y"], want[1]), (ref, i)
            if new["drill"]:
                hole = S.hole_at(part, new)
                assert close(hole[0], old["x"]) and close(hole[1], old["y"]), (ref, i)
            same = dict(new, at=old["at"], x=old["x"], y=old["y"], outline=old["outline"], drill=old["drill"])
            assert same == old, (ref, i)
    assert {("F", "smd"), ("B", "smd"), ("F", "pth")} <= set(seen), seen


@pytest.mark.parametrize("fixture_board", [BOARD, BOARD2], ids=["board1", "board2"])
def test_frame_rule_against_library_footprints(tmp_path, fixture_board):
    board = board_copy(tmp_path, fixture_board)
    libraries = [OWN_FOOTPRINTS] + sorted(STOCK_FOOTPRINTS.glob("*.pretty"))
    out = K.run(pathlib.Path(__file__).with_name("kicad_frame_probe.py"), board, *libraries)
    n, bad = int(out.split()[1]), int(out.split()[3])
    assert n > 400 and bad == 0, out


def test_writer_site_frames_reservations_and_blind_vias(work):
    d, src, a = work
    tech = TECH + ",blind_f_in1"
    u = a["parts"]["U201"]
    [k] = S.pads_numbered(u, "17")                              # A_005, on the package's bottom row in the library frame
    px, py = u["pads"][k]["at"]
    out = [px, S.r6(py + ESCAPE)]
    anchored = {"id": "anchored", "owner": "escape", "status": "assigned", "frame": "U201", "at": out,
                "via_type": "through_050", "net": "A_005", "serves": [["U201", k]],
                "stub": {"layer": "B.Cu", "width": 0.15, "points": [[px, py], out]}}
    reserved = dict(anchored, id="held", status="reserved", at=[px - 1.0, out[1]], stub=None)
    blind = {"id": "blind", "owner": "plane", "status": "assigned", "frame": "board", "at": [30.0, 5.0],
             "via_type": "blind_f_in1", "net": "GND", "serves": [], "stub": None}
    access = {"schema": "pcbweave-access/1", "sites": [anchored, reserved, blind]}
    K.write(d / "stripped.kicad_pcb", d / "sites.kicad_pcb", tech, access=access)
    b = S.export(d / "sites.kicad_pcb", d / "sites.json", tech)
    at, stub = S.site_on_board(a, anchored)
    vias = {tuple(v["at"]): v for v in b["vias"]}
    assert len(vias) == 2                                       # the reserved site is not on the board
    assert vias[tuple(at)]["via_type"] == "through_050" and vias[tuple(at)]["net"] == "A_005"
    assert vias[(30.0, 5.0)]["layers"] == ["F.Cu", "In1.Cu"] and vias[(30.0, 5.0)]["via_type"] == "blind_f_in1"
    [t] = b["tracks"]
    assert (t["start"], t["end"], t["layer"], t["locked"]) == (stub[0], stub[1], "B.Cu", True)
    assert u["face"] == "B" and at == list(S.local_to_board(out, u["x"], u["y"], u["rotation"], "B"))


def test_writer_puts_preroute_areas_on_the_board(work):
    """preroutes.json keep-outs become rule areas, its zones of the stages asked for become copper zones; a finish
    pour is left for after routing."""
    d, src, a = work
    box = [[30.0, 4.0], [33.0, 4.0], [33.0, 6.0], [30.0, 6.0]]
    pre = {"schema": "pcbweave-preroutes/1", "tracks": [], "vias": [],
           "keepouts": [{"intent": "quiet", "name": "quiet", "layers": ["In2.Cu"], "polygon": box, "forbids": ["tracks"]}],
           "zones": [{"intent": "area", "name": "area", "net": "V_149", "layers": ["B.Cu"], "polygon": box, "priority": 2,
                      "pad_connection": "solid", "stage": "plane"},
                     {"intent": "pour", "name": "pour", "net": "GND", "layers": ["F.Cu"], "polygon": a["outline"],
                      "priority": 0, "pad_connection": "thermal", "stage": "finish"}]}
    schemas.validate("preroutes", pre)
    K.write(d / "stripped.kicad_pcb", d / "areas.kicad_pcb", TECH, preroutes=pre)
    b = S.export(d / "areas.kicad_pcb", d / "areas.json", TECH)
    [k] = [k for k in b["keepouts"] if k["name"] == "quiet"]
    assert (k["layers"], k["forbids"], k["part"]) == (["In2.Cu"], ["tracks"], None)
    assert S.same_polygon(S.canonical(k["polygon"]), S.canonical(box))
    [z] = [z for z in b["copper_zones"] if z["name"] == "area"]
    tech = schemas.technology.resolve(TECH)
    assert (z["net"], z["layers"], z["priority"], z["pad_connection"], z["clearance"]) == \
        ("V_149", ["B.Cu"], 2, "solid", tech["rules"]["plane_clearance"])
    assert not [z for z in b["copper_zones"] if z["name"] == "pour"]


def test_writer_puts_the_pin_map_on_the_board(work):
    """Two signals swapped and one moved to a free pin, written on the stripped copy (so no track can hand a
    re-netted pad its old net): the export is planned(export of the copy, pinmap=...) in every field but `source`
    (the file's name) and `unrouted` (KiCad's count; null on a planned snapshot)."""
    d, src, a = work
    pinmap = moved_pinmap(read(FIXTURES / "board1_rev_c/pinmap.json"))
    c = S.export(d / "stripped.kicad_pcb", d / "stripped.json", TECH)
    K.write(d / "stripped.kicad_pcb", d / "pinned.kicad_pcb", TECH, pinmap=pinmap)
    b = S.export(d / "pinned.kicad_pcb", d / "pinned.json", TECH)
    want = S.planned(c, pinmap=pinmap)
    assert want["parts"] != c["parts"], "the pin map changes the board"
    measured = ("source", "unrouted")
    assert {k: v for k, v in b.items() if k not in measured} == {k: v for k, v in want.items() if k not in measured}


def test_writer_refuses_a_pin_map_net_the_board_lacks(work):
    d, src, a = work
    pinmap = moved_pinmap(read(FIXTURES / "board1_rev_c/pinmap.json"))
    [(ref, mapped)] = pinmap["parts"].items()
    mapped["assignments"].append({"net": "NOT_A_NET", "pin": mapped["unused"][0], "function": "gpio", "fixed": False,
                                  "escape": None})
    with pytest.raises(RuntimeError, match="NOT_A_NET"):
        K.write(d / "stripped.kicad_pcb", d / "unknown_net.kicad_pcb", TECH, pinmap=pinmap)

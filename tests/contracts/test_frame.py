"""The coordinate frame: one transform, its inverse, and moving parts."""
import copy
import math

from pcbweave import snapshot as S

from .conftest import FIXTURES, read

# Worked example of docs/CONTRACTS.md, measured on board1: the crystal Y201 on the lower face (B) at (18.0, 2.75),
# rotation 90; its pad 1 in the library footprint (Crystal_SMD_3225-4Pin_3.2x2.5mm) at (-1.1, 0.85).
Y201 = {"x": 18.0, "y": 2.75, "rotation": 90.0, "face": "B"}
Y201_PAD1_LOCAL, Y201_PAD1_BOARD = (-1.1, 0.85), (17.15, 3.85)


def test_worked_example():
    assert S.to_board(Y201, Y201_PAD1_LOCAL) == Y201_PAD1_BOARD
    assert S.to_local(Y201, Y201_PAD1_BOARD) == Y201_PAD1_LOCAL


def test_worked_example_is_the_fixture(board1):
    p = board1["parts"]["Y201"]
    assert {k: p[k] for k in Y201} == Y201
    q = p["pads"][S.pads_numbered(p, "1")[0]]
    assert tuple(q["at"]) == Y201_PAD1_LOCAL and (q["x"], q["y"]) == Y201_PAD1_BOARD


def test_front_face_has_no_mirror():
    part = {"x": 1.0, "y": 2.0, "rotation": 90.0, "face": "F"}
    # a point to the right of the origin, turned 90 counter-clockwise on screen (y down), lands above it
    assert S.to_board(part, (1.0, 0.0)) == (1.0, 1.0)


def test_inverse_on_every_rotation_and_face():
    for face in S.FACES:
        for rot in (0.0, 30.0, 90.0, 180.0, 270.0, 333.3):
            part = {"x": 3.25, "y": -7.5, "rotation": rot, "face": face}
            for p in ((0.0, 0.0), (1.234567, -0.5), (-2.0, 3.0)):
                back = S.to_local(part, S.to_board(part, p))
                assert math.isclose(back[0], p[0], abs_tol=2e-6) and math.isclose(back[1], p[1], abs_tol=2e-6)


def test_pad_angle_mirrors_on_the_back():
    part = {"rotation": 90.0, "face": "B"}
    assert S.pad_angle(part, {"rotation": 30.0}) == 60.0
    assert S.pad_angle(dict(part, face="F"), {"rotation": 30.0}) == 120.0


def test_apply_placement_moves_pads_and_flips_layers():
    s = read(FIXTURES / "synthetic/qfn16_lower_face.json")
    moved = S.apply_placement(s, {"U1": [12.0, 8.0, 0.0]}, faces={"U1": "F"})
    u0, u1 = s["parts"]["U1"], moved["parts"]["U1"]
    assert u1["face"] == "F" and all(q["layers"] == ["F.Cu"] for q in u1["pads"])
    for q in u1["pads"]:
        assert (q["x"], q["y"]) == S.local_to_board(q["at"], 12.0, 8.0, 0.0, "F")
    assert s["parts"]["U1"] == u0 and u0 is not u1          # the input snapshot is not changed


def test_placement_of_round_trips():
    s = read(FIXTURES / "synthetic/plane_pads.json")
    again = S.apply_placement(copy.deepcopy(s), S.placement_of(s))
    assert again["parts"] == s["parts"]


def test_synthetic_courtyards_do_not_overlap_on_a_face():
    from .conftest import SYNTHETIC_SNAPSHOTS
    for name in SYNTHETIC_SNAPSHOTS:
        s = read(FIXTURES / "synthetic" / (name + ".json"))
        boxes = []
        for ref, p in s["parts"].items():
            c = S.courtyard(p)
            xs, ys = [x for x, _ in c], [y for _, y in c]
            boxes.append((ref, p["face"], min(xs), min(ys), max(xs), max(ys)))
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                if a[1] == b[1]:
                    assert a[4] <= b[2] or b[4] <= a[2] or a[5] <= b[3] or b[5] <= a[3], (name, a[0], b[0])

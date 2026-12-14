"""Exhaustive searches: a row's order and the quarter turns of key parts, on small placer problems."""
from pcbweave.placement import rows as R, search
from pcbweave.placer.board import Board
from pcbweave.placer.problem import SCHEMA, validate

TURN = {0: lambda x, y: (x, y), 90: lambda x, y: (y, -x), 180: lambda x, y: (-x, -y), 270: lambda x, y: (-y, x)}


def part(x, y, pads, nets, half=(1.0, 0.5), fixed=False, rot=0):
    """A part with a box of half-sides `half` and pads at `pads` (rotation 0), turned like KiCad's (y down)."""
    geom = {}
    for r, t in TURN.items():
        corners = [t(sx * half[0], sy * half[1]) for sx in (-1, 1) for sy in (-1, 1)]
        geom[str(r)] = {"box": [min(c[0] for c in corners), min(c[1] for c in corners),
                                max(c[0] for c in corners), max(c[1] for c in corners)],
                        "pads": [list(t(*p)) for p in pads]}
    return {"side": "F", "x": x, "y": y, "rot": rot, "fixed": fixed, "both_faces": False, "edge_margin": 0.5,
            "groups": {}, "pad_numbers": [str(k + 1) for k in range(len(pads))], "pad_nets": list(nets),
            "geom": geom}


def problem(parts):
    nets = {}
    for ref, p in parts.items():
        for k, n in enumerate(p["pad_nets"]):
            if n:
                nets.setdefault(n, []).append([ref, k])
    return validate({"schema": SCHEMA, "name": "search", "grid": 0.25, "gap": 0.4,
                     "outline": [[0, 0], [30, 0], [30, 20], [0, 20]], "parts": parts, "nets": nets})


def row_problem():
    """Anchors A, B, C left to right along y = 3; P1, P2, P3 on y = 12 in the wrong order (P1 serves C, P3 A)."""
    parts = {"KA": part(5, 3, [(0, 0)], ["A"], fixed=True), "KB": part(15, 3, [(0, 0)], ["B"], fixed=True),
             "KC": part(25, 3, [(0, 0)], ["C"], fixed=True),
             "P1": part(5, 12, [(-0.6, 0), (0.6, 0)], ["C", None]),
             "P2": part(15, 12, [(-0.6, 0), (0.6, 0)], ["B", None]),
             "P3": part(25, 12, [(-0.6, 0), (0.6, 0)], ["A", None])}
    return problem(parts)


ROW = {"name": "r", "parts": ["P1", "P2", "P3"], "axis": "x", "kind": "hand"}


def blocked(row=ROW, prob=None):
    """row_problem with the row as its block: (problem, block ref, info)."""
    prob = prob or row_problem()
    blocks, _ = R.blockify(prob, [row], set(row["parts"]))
    validate(prob)
    ref = R.block_ref(row)
    return prob, ref, blocks[ref]


def test_row_order_found():
    prob, ref, info = blocked()
    b = Board(prob)
    dE, order = search.order_row(b, ref, info)
    assert order == ["P3", "P2", "P1"] and dE < 0
    assert b.violation(b.idx[ref]) == 0


def test_row_with_pitch_is_formed_in_line():
    prob, ref, info = blocked(dict(ROW, pitch=3.0))
    placed = R.expand(Board(prob).placement(), {ref: info}, {"r": ["P2", "P1", "P3"]})
    xs = [placed[r][0] for r in ("P2", "P1", "P3")]
    assert [round(x - xs[0], 6) for x in xs] == [0.0, 3.0, 6.0]
    assert len({placed[r][1] for r in ROW["parts"]}) == 1 and "r" not in placed and ref not in placed


def test_mechanical_rows_and_rows_of_fixed_parts_stay():
    prob, ref, info = blocked(dict(ROW, kind="mechanical"))
    assert search.order_row(Board(prob), ref, info) == (0.0, None)
    whole, partial = R.formed([ROW, {"name": "k", "parts": ["KA", "P1"], "axis": "x", "kind": "hand"}],
                              {"P1", "P2", "P3"})
    assert [r["name"] for r in whole] == ["r"] and partial == ["k"]


def test_key_part_turned():
    """T's three pads reach anchors placed where its pads would be after a half turn."""
    pads = [(-1.5, 0.0), (1.5, 0.0), (0.0, 1.0)]
    anchors = {"K%d" % k: part(15 + x, 10 + y, [(0, 0)], ["N%d" % k], half=(0.3, 0.3), fixed=True)
               for k, (x, y) in enumerate(TURN[180](px * 3, py * 3) for px, py in pads)}
    parts = dict(anchors, T=part(15, 10, pads, ["N0", "N1", "N2"], half=(2.0, 1.5)),
                 R=part(5, 15, [(-0.6, 0), (0.6, 0)], ["N0", None]))
    b = Board(problem(parts))
    assert search.key_parts(b) == ["T"]
    dE, turned = search.turn_key_parts(b)
    assert turned == {"T": 180} and dE < 0


def test_refine_reports():
    prob, ref, info = blocked()
    out = search.refine(prob, Board(prob).placement(), {ref: info})
    assert out["rows"] == {"r": ["P3", "P2", "P1"]} and out["illegal"] == [] and out["gain"] < 0
    assert ref not in out["placement"] and {"P1", "P2", "P3"} <= set(out["placement"])


def test_refine_names_rows_not_searched():
    prob, ref, info = blocked(dict(ROW, kind="mechanical"))
    out = search.refine(prob, Board(prob).placement(), {ref: info})
    assert out["rows"] == {"r": ["P1", "P2", "P3"]} and out["rows_not_searched"] == ["r"]


def test_placed_rows_stay_rows():
    """Annealed from any start, a row's members come out in a line along its axis, at its pitch, each at its own
    rotation, in the order the search reports: the annealer neither turns nor scatters them."""
    from pcbweave.placement import congestion
    from .conftest import QUICK
    row = {"name": "r", "parts": ["P1", "P2", "P3"], "axis": "-y", "pitch": 2.0, "kind": "hand"}
    prob = row_problem()
    prob["parts"]["P2"]["rot"] = 90
    blocks, _ = R.blockify(prob, [row], set(row["parts"]))
    validate(prob)
    for seed in range(3):
        best = congestion.place(prob, blocks, seeds=1, recipe=QUICK, first_seed=seed)
        order = best["rows"]["r"]
        at = [best["placement"][r] for r in order]
        assert [a[2] for a in at] == [{"P2": 90}.get(r, 0) for r in order]          # nobody turned
        centres = []
        for r, (x, y, rot) in zip(order, at):
            g = row_problem()["parts"][r]["geom"][str(rot)]["box"]
            centres.append((x + (g[0] + g[2]) / 2, y + (g[1] + g[3]) / 2))
        assert len({round(c[0], 6) for c in centres}) == 1                               # one line across -y
        assert [round(centres[0][1] - c[1], 6) for c in centres] == [0.0, 2.0, 4.0]      # in order, at the pitch
        assert best["illegal"] == []

"""Run by test_kicad_roundtrip.py in KiCad's Python: for every pad of a board, compare its position and angle in KiCad
with the snapshot's frame rule applied to the LIBRARY footprint's pad (not to the board's own data):

    $KPY kicad_frame_probe.py BOARD.kicad_pcb LIBRARY.pretty...     -> prints "pads N mismatches M"

LIBRARY.pretty: the footprint libraries to look each footprint up in, first match by name wins (the board's own
library, then KiCad's stock ones).
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

import pcbnew  # noqa: E402

from pcbweave import snapshot as S  # noqa: E402

TOL = 1e-5      # mm


def main(path, libraries):
    where = {}
    for d in map(pathlib.Path, libraries):
        for m in d.glob("*.kicad_mod"):
            where.setdefault(m.stem, d)
    io = pcbnew.PCB_IO_MGR.FindPlugin(pcbnew.PCB_IO_MGR.KICAD_SEXP)
    board = pcbnew.LoadBoard(path)
    n = bad = 0
    for fp in board.GetFootprints():
        name = str(fp.GetFPID().GetLibItemName())
        lib = io.FootprintLoad(str(where[name]), name)
        part = {"x": pcbnew.ToMM(fp.GetPosition().x), "y": pcbnew.ToMM(fp.GetPosition().y),
                "rotation": S.norm_angle(fp.GetOrientationDegrees()), "face": "B" if fp.IsFlipped() else "F"}
        for q in fp.Pads():
            n += 1
            ok = False
            for l in lib.Pads():
                if l.GetNumber() != q.GetNumber():
                    continue
                bx, by = S.to_board(part, (pcbnew.ToMM(l.GetPosition().x), pcbnew.ToMM(l.GetPosition().y)))
                ang = S.pad_angle(part, {"rotation": l.GetOrientationDegrees()})
                d_ang = (ang - S.norm_angle(q.GetOrientationDegrees()) + 180) % 360 - 180
                if abs(bx - pcbnew.ToMM(q.GetPosition().x)) < TOL and abs(by - pcbnew.ToMM(q.GetPosition().y)) < TOL \
                        and abs(d_ang) < TOL:
                    ok = True
            bad += not ok
    print("pads", n, "mismatches", bad)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])

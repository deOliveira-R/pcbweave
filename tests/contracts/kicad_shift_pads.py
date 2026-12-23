"""Run by test_kicad_roundtrip.py in KiCad's Python: shift the copper of some pads from their position (KiCad's pad offset):

    $KPY kicad_shift_pads.py BOARD.kicad_pcb OUT.kicad_pcb X Y

of every part's first pad that has copper, by (X, Y) mm in the pad's own frame.
"""
import sys

import pcbnew


def main(board, out, x, y):
    b = pcbnew.LoadBoard(board)
    for fp in b.GetFootprints():
        for pad in [q for q in fp.Pads() if q.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH][:1]:
            pad.SetOffset(pad.GetPrincipalLayer(), pcbnew.VECTOR2I(pcbnew.FromMM(float(x)), pcbnew.FromMM(float(y))))
    pcbnew.SaveBoard(out, b)
    print("shifted")


if __name__ == "__main__":
    main(*sys.argv[1:])

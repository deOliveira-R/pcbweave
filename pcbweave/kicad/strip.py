"""Remove copper from a COPY of a board, one kind per process (a pcbnew Remove() leaves its Python unusable for
further removals). Runs in KiCad's Python:

    $KPY pcbweave/kicad/strip.py SRC.kicad_pcb DST.kicad_pcb tracks|unlocked|pours|rule_areas

tracks: every track and via. unlocked: tracks and vias not locked (the router's output). pours: copper zones except
those on plane layers (KiCad layer type 'power'). rule_areas: every rule area (keep-out). DST must not exist; SRC's
.kicad_pro and .kicad_dru are copied beside it.
"""
import pathlib
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

import pcbnew  # noqa: E402

from pcbweave.kicad.write import copy_project  # noqa: E402

KINDS = ("tracks", "unlocked", "pours", "rule_areas")


def doomed(board, kind):
    if kind == "tracks":
        return list(board.GetTracks())
    if kind == "unlocked":
        return [t for t in board.GetTracks() if not t.IsLocked()]
    if kind == "pours":
        return [z for z in board.Zones() if not z.GetIsRuleArea() and not (
            pcbnew.IsInnerCopperLayer(z.GetLayer()) and board.GetLayerType(z.GetLayer()) == pcbnew.LT_POWER)]
    if kind == "rule_areas":
        return [z for z in board.Zones() if z.GetIsRuleArea()]
    raise ValueError("unknown kind %r (one of %s)" % (kind, ", ".join(KINDS)))


def strip(src, dst, kind):
    src, dst = pathlib.Path(src).resolve(), pathlib.Path(dst).resolve()
    if dst == src or dst.exists():
        raise FileExistsError("strip makes a new board: %s exists or is the source" % dst)
    board = pcbnew.LoadBoard(str(src))
    items = doomed(board, kind)
    for item in items:
        board.Remove(item)
    copy_project(src, dst)
    pcbnew.SaveBoard(str(dst), board)
    return len(items)


if __name__ == "__main__":
    print("removed", strip(*sys.argv[1:4]), sys.argv[3])

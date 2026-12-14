"""The KiCad side of a route campaign. Runs in KiCad's Python (3.9, needs pcbnew); the campaign calls it through
pcbweave.kicad.run, one command per process. Each command prints one JSON line last.

    $KPY kicad_route.py prepare SRC.kicad_pcb DST.kicad_pcb OUT.dsn [--shifts shifts.json]
        A copy of SRC with each listed part moved by [dx, dy] mm (a part_shift variant), zones refilled, saved as
        DST (with SRC's project files beside it), and its router input exported as OUT.dsn. Prints the copy's
        unconnected count and per-net missing connections, as import does: what a run has before it routes.
    $KPY kicad_route.py dsn BOARD.kicad_pcb OUT.dsn
        The router input of a board (a later round starts from the board the previous round routed).
    $KPY kicad_route.py import BOARD.kicad_pcb ROUND.ses DST.kicad_pcb VIA_TYPES.json
        The router's session imported into a copy of BOARD, zones refilled, saved as DST. VIA_TYPES is the
        technology's via types as [[diameter, drill], ...] in mm: a via KiCad imported with another drill than its
        diameter's type has (it takes the net class's) gets that type's drill ("vias_typed": how many); a via of a
        diameter no type has is an error. Prints KiCad's count of
        unconnected items and, per net, the connections still missing (pcbweave.kicad.export.unrouted, the count the
        snapshot's 'unrouted' uses).

    $KPY kicad_route.py recount SRC.kicad_pcb DST.kicad_pcb
        A copy of SRC with its zones refilled, and KiCad's count on it as import prints it (after the completion's
        edit of the tracks, which fills nothing).

DST must not exist: like the writer, this never changes the board it reads.
"""
import json
import pathlib
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

import pcbnew  # noqa: E402

from pcbweave.kicad.export import unrouted  # noqa: E402
from pcbweave.kicad.write import copy_project, nm  # noqa: E402


def _new(dst):
    dst = pathlib.Path(dst).resolve()
    if dst.exists():
        raise FileExistsError("%s exists: a campaign writes new boards only" % dst)
    return dst


def _save(board, src, dst):
    copy_project(pathlib.Path(src).resolve(), dst)
    pcbnew.SaveBoard(str(dst), board)


def _dsn(board, out):
    if not pcbnew.ExportSpecctraDSN(board, str(out)):
        raise RuntimeError("KiCad could not export the DSN %s" % out)


def prepare(src, dst, dsn, shifts=None):
    dst = _new(dst)
    board = pcbnew.LoadBoard(str(src))
    moved = 0
    for ref, (dx, dy) in sorted((shifts or {}).items()):
        fp = board.FindFootprintByReference(ref)
        if fp is None:
            raise KeyError("part %s is not on the board" % ref)
        p = fp.GetPosition()
        fp.SetPosition(pcbnew.VECTOR2I(p.x + nm(dx), p.y + nm(dy)))
        moved += 1
    nets = unrouted(board)              # refills the zones and builds the connectivity
    count = board.GetConnectivity().GetUnconnectedCount(False)
    _save(board, src, dst)
    _dsn(board, dsn)
    return {"board": str(dst), "dsn": str(dsn), "moved": moved, "unconnected": count, "unrouted_nets": nets}


def dsn(src, out):
    _dsn(pcbnew.LoadBoard(str(src)), out)
    return {"dsn": str(out)}


def type_vias(board, via_types):
    """Give every via the drill of the via type of its diameter; returns how many changed."""
    drill_of = {nm(d): nm(dr) for d, dr in via_types}
    changed = 0
    for t in board.GetTracks():
        if t.GetClass() != "PCB_VIA":
            continue
        width = t.GetWidth(t.TopLayer())
        if width not in drill_of:
            raise RuntimeError("a via of %s at (%.4f, %.4f) is %.4f mm across: no via type of the technology"
                               % (t.GetNetname(), t.GetPosition().x / 1e6, t.GetPosition().y / 1e6, width / 1e6))
        if t.GetDrillValue() != drill_of[width]:
            t.SetDrill(drill_of[width])
            changed += 1
    return changed


def import_ses(src, ses, dst, via_types):
    dst = _new(dst)
    board = pcbnew.LoadBoard(str(src))
    if not pcbnew.ImportSpecctraSES(board, str(ses)):
        raise RuntimeError("KiCad could not import the session %s" % ses)
    typed = type_vias(board, via_types)
    nets = unrouted(board)              # refills the zones and builds the connectivity
    count = board.GetConnectivity().GetUnconnectedCount(False)
    _save(board, src, dst)
    return {"board": str(dst), "unconnected": count, "unrouted_nets": nets, "vias_typed": typed}


def recount(src, dst):
    """A copy of a board with its zones filled again, and KiCad's count on it (after an edit, which fills nothing)."""
    dst = _new(dst)
    board = pcbnew.LoadBoard(str(src))
    nets = unrouted(board)              # refills the zones and builds the connectivity
    count = board.GetConnectivity().GetUnconnectedCount(False)
    _save(board, src, dst)
    return {"board": str(dst), "unconnected": count, "unrouted_nets": nets}


def main(argv):
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("src"); p.add_argument("dst"); p.add_argument("dsn"); p.add_argument("--shifts")
    p = sub.add_parser("dsn")
    p.add_argument("src"); p.add_argument("out")
    p = sub.add_parser("import")
    p.add_argument("src"); p.add_argument("ses"); p.add_argument("dst"); p.add_argument("via_types")
    p = sub.add_parser("recount")
    p.add_argument("src"); p.add_argument("dst")
    a = ap.parse_args(argv)
    if a.command == "recount":
        out = recount(a.src, a.dst)
    elif a.command == "prepare":
        shifts = None
        if a.shifts:
            with open(a.shifts) as f:
                shifts = json.load(f)
        out = prepare(a.src, a.dst, a.dsn, shifts)
    elif a.command == "dsn":
        out = dsn(a.src, a.out)
    else:
        with open(a.via_types) as f:
            out = import_ses(a.src, a.ses, a.dst, json.load(f))
    print(json.dumps(out))


if __name__ == "__main__":
    main(sys.argv[1:])

"""The KiCad side of the finish. Runs in KiCad's Python (3.9, needs pcbnew); pcbweave.finish calls it through
pcbweave.kicad.run, one command per process. Each command prints one JSON line last.

    $KPY kicad_finish.py edit SRC.kicad_pcb EDITS.json DST.kicad_pcb
        A copy of SRC with an edit document applied (trim.py's, widen.py's): each track listed in `set_width` gets its
        new width, each one in `shorten` its new ends, each track in `add_tracks` ({net, layer, width, start, end})
        and each via in `add_vias` ({net, at, diameter, drill, layers: the board's outer two}, unlocked) is added, then
        every track and via in `remove_tracks` and `remove_vias` is removed (a missing key: no such edit), and the
        board is saved as DST (with SRC's project files beside it).
        Nothing else is done in this process (a pcbnew Remove() leaves its Python unusable for further work; zones
        are refilled by the next step). An edit names its item as the snapshot has it (net, layer, ends or centre);
        one that matches nothing on the board fails the command.
    $KPY kicad_finish.py fills BOARD.kicad_pcb OUT.json
        The filled copper of every copper zone as saved on BOARD (the writer refills before it saves):
        {"zones": [{"name", "net", "layer", "polygons": [{"outline": [...], "holes": [[...], ...]}]}]}, board frame.

DST must not exist: like the writer, this never changes the board it reads.
"""
import json
import pathlib
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

import pcbnew  # noqa: E402

from pcbweave.kicad.export import Board, chain, net_name  # noqa: E402
from pcbweave.kicad.write import copy_project, nm  # noqa: E402


def _key(net, layer, points):
    return (net, layer, tuple(sorted((nm(p[0]), nm(p[1])) for p in points)))


def edit(src, edits_path, dst):
    src, dst = pathlib.Path(src).resolve(), pathlib.Path(dst).resolve()
    if dst == src or dst.exists():
        raise FileExistsError("an edit makes a new board: %s exists or is the source" % dst)
    with open(edits_path) as f:
        edits = json.load(f)
    board = pcbnew.LoadBoard(str(src))
    B = Board(board)
    tracks, vias = {}, {}
    for t in board.GetTracks():
        if t.GetClass() in ("PCB_TRACK", "PCB_ARC"):
            ends = [(pcbnew.ToMM(t.GetStart().x), pcbnew.ToMM(t.GetStart().y)),
                    (pcbnew.ToMM(t.GetEnd().x), pcbnew.ToMM(t.GetEnd().y))]
            tracks.setdefault(_key(net_name(t), B.name[t.GetLayer()], ends), []).append(t)
        elif t.GetClass() == "PCB_VIA":
            p = t.GetPosition()
            vias.setdefault((net_name(t), p.x, p.y), []).append(t)

    def take(found, what):
        if not found:
            raise KeyError("no %s on the board" % what)
        return found.pop()

    for e in edits.get("set_width", []):
        take(list(tracks.get(_key(e["net"], e["layer"], [e["start"], e["end"]]), [])), "track %s" % e).SetWidth(
            nm(e["width"]))
    for e in edits.get("shorten", []):
        t = take(tracks.get(_key(e["net"], e["layer"], [e["start"], e["end"]])), "track %s" % e)
        t.SetStart(pcbnew.VECTOR2I(nm(e["to_start"][0]), nm(e["to_start"][1])))
        t.SetEnd(pcbnew.VECTOR2I(nm(e["to_end"][0]), nm(e["to_end"][1])))
    doomed = [take(tracks.get(_key(e["net"], e["layer"], [e["start"], e["end"]])), "track %s" % e)
              for e in edits.get("remove_tracks", [])]
    layer_of = {name: lay for lay, name in B.name.items()}
    for e in edits.get("add_tracks", []):
        net = board.FindNet(e["net"])
        if net is None:
            raise KeyError("no net %s on the board" % e["net"])
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(pcbnew.VECTOR2I(nm(e["start"][0]), nm(e["start"][1])))
        t.SetEnd(pcbnew.VECTOR2I(nm(e["end"][0]), nm(e["end"][1])))
        t.SetWidth(nm(e["width"]))
        t.SetLayer(layer_of[e["layer"]])
        t.SetNet(net)
        board.Add(t)
    outer = (B.name[B.copper[0]], B.name[B.copper[-1]])
    for e in edits.get("add_vias", []):
        net = board.FindNet(e["net"])
        if net is None:
            raise KeyError("no net %s on the board" % e["net"])
        if tuple(e["layers"]) != outer:
            raise ValueError("via %s: only a via through the whole board is added here" % e)
        v = pcbnew.PCB_VIA(board)
        v.SetViaType(pcbnew.VIATYPE_THROUGH)
        v.SetPosition(pcbnew.VECTOR2I(nm(e["at"][0]), nm(e["at"][1])))
        v.SetWidth(nm(e["diameter"]))
        v.SetDrill(nm(e["drill"]))
        v.SetLayerPair(layer_of[e["layers"][0]], layer_of[e["layers"][1]])
        v.SetNet(net)
        board.Add(v)
    doomed += [take(vias.get((e["net"], nm(e["at"][0]), nm(e["at"][1]))), "via %s" % e)
               for e in edits.get("remove_vias", [])]
    for item in doomed:
        board.Remove(item)
    copy_project(src, dst)
    pcbnew.SaveBoard(str(dst), board)
    return {"board": str(dst), "widened": len(edits.get("set_width", [])), "shortened": len(edits.get("shorten", [])),
            "removed": len(doomed), "added": len(edits.get("add_tracks", [])), "vias": len(edits.get("add_vias", []))}


def fills(path, out):
    board = pcbnew.LoadBoard(str(path))
    B = Board(board)
    zones = []
    for z in board.Zones():
        if z.GetIsRuleArea():
            continue
        for layer in B.copper:
            if not z.GetLayerSet().Contains(layer):
                continue
            ps = z.GetFilledPolysList(layer)
            polys = [{"outline": chain(ps.COutline(k)), "holes": [chain(ps.CHole(k, h)) for h in range(ps.HoleCount(k))]}
                     for k in range(ps.OutlineCount())]
            zones.append({"name": z.GetZoneName(), "net": net_name(z), "layer": B.name[layer], "polygons": polys})
    with open(out, "w") as f:
        json.dump({"zones": zones}, f)
    return {"fills": str(out), "zones": len(zones)}


def main(argv):
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("edit")
    p.add_argument("src"); p.add_argument("edits"); p.add_argument("dst")
    p = sub.add_parser("fills")
    p.add_argument("board"); p.add_argument("out")
    a = ap.parse_args(argv)
    out = edit(a.src, a.edits, a.dst) if a.command == "edit" else fills(a.board, a.out)
    print(json.dumps(out))


if __name__ == "__main__":
    main(sys.argv[1:])

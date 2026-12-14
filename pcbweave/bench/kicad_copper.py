"""The tracks and vias of a router's result put on a COPY of a board, every zone refilled. Runs in KiCad's Python:

    $KPY pcbweave/bench/kicad_copper.py SRC.kicad_pcb DST.kicad_pcb OUT.json

OUT.json: {"tracks": [{start, end, width, layer, net}], "vias": [{at, diameter, drill, net}]} (the router's own
file). DST must not exist; SRC's .kicad_pro and .kicad_dru are copied beside it. Vias are through vias.
"""
import json
import pathlib
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

import pcbnew  # noqa: E402

from pcbweave.kicad.write import copy_project  # noqa: E402

src, dst = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
with open(sys.argv[3]) as f:
    doc = json.load(f)
if dst.exists():
    sys.exit("%s exists" % dst)
copy_project(src, dst)
board = pcbnew.LoadBoard(str(src))
point = lambda p: pcbnew.VECTOR2I(pcbnew.FromMM(p[0]), pcbnew.FromMM(p[1]))
for t in doc["tracks"]:
    track = pcbnew.PCB_TRACK(board)
    track.SetStart(point(t["start"]))
    track.SetEnd(point(t["end"]))
    track.SetWidth(pcbnew.FromMM(t["width"]))
    track.SetLayer(board.GetLayerID(t["layer"]))
    track.SetNet(board.FindNet(t["net"]))
    board.Add(track)
for v in doc["vias"]:
    via = pcbnew.PCB_VIA(board)
    via.SetPosition(point(v["at"]))
    if hasattr(pcbnew.PCB_VIA, "GetFrontWidth"):         # KiCad 9 and later: a width per layer
        via.SetWidth(pcbnew.F_Cu, pcbnew.FromMM(v["diameter"]))
    else:
        via.SetWidth(pcbnew.FromMM(v["diameter"]))
    via.SetDrill(pcbnew.FromMM(v["drill"]))
    via.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    via.SetNet(board.FindNet(v["net"]))
    board.Add(via)
pcbnew.ZONE_FILLER(board).Fill(board.Zones())
pcbnew.SaveBoard(str(dst), board)
print("added %d tracks, %d vias" % (len(doc["tracks"]), len(doc["vias"])))

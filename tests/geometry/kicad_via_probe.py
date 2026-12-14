"""Write one board copy per probe via, for KiCad's DRC to judge. Runs in KiCad's Python (3.9, needs pcbnew):

    $KPY kicad_via_probe.py BOARD.kicad_pcb SITES.json OUT_DIR

SITES.json: [{"id", "at": [x, y], "net", "diameter", "drill", "layers": [top, bottom]}]. For each site the board is
saved as OUT_DIR/<id>.kicad_pcb (with BOARD's .kicad_pro and .kicad_dru beside it under that name) holding BOARD's
copper plus that one via. The one via is moved from site to site, never removed (a pcbnew Remove() breaks the
session). The via is a "free" via: otherwise KiCad gives a via that touches another net's copper (a track, a pad, an
old zone fill) that net when it saves or loads the board, and DRC would judge a different via. Prints a JSON map
{id: the via's uuid} as its last line.
"""
import json
import pathlib
import shutil
import sys

import pcbnew

NM_PER_MM = 1000000     # KiCad's internal unit is the nanometre
PROJECT_FILES = (".kicad_pro", ".kicad_dru")


def nm(v):
    return int(round(v * NM_PER_MM))


def main(board_path, sites_path, out_dir):
    board_path, out = pathlib.Path(board_path), pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    board = pcbnew.LoadBoard(str(board_path))
    layer = {board.GetStandardLayerName(l): l for l in board.GetEnabledLayers().CuStack()}
    sites = json.loads(pathlib.Path(sites_path).read_text())
    via = pcbnew.PCB_VIA(board)
    via.SetViaType(pcbnew.VIATYPE_THROUGH)
    via.SetIsFree(True)
    board.Add(via)
    uuids = {}
    for s in sites:
        via.SetPosition(pcbnew.VECTOR2I(nm(s["at"][0]), nm(s["at"][1])))
        via.SetWidth(nm(s["diameter"]))
        via.SetDrill(nm(s["drill"]))
        via.SetLayerPair(layer[s["layers"][0]], layer[s["layers"][1]])
        via.SetNet(board.FindNet(s["net"]))
        dst = out / (s["id"] + ".kicad_pcb")
        pcbnew.SaveBoard(str(dst), board)
        for ext in PROJECT_FILES:
            src = board_path.with_suffix(ext)
            if src.exists():
                shutil.copyfile(str(src), str(dst.with_suffix(ext)))
        uuids[s["id"]] = via.m_Uuid.AsString()
    print(json.dumps(uuids))


if __name__ == "__main__":
    main(*sys.argv[1:4])

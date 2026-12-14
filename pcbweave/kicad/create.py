"""Build a new, empty KiCad board from a recipe (pcbweave/kicad/recipe.py). Runs in KiCad's Python (3.9, pcbnew):

    $KPY pcbweave/kicad/create.py RECIPE.json DST.kicad_pcb

DST must not exist. Beside it the project file (.kicad_pro: design rules, net classes) and the custom rules
(.kicad_dru) are written from the recipe, so KiCad's rule check uses the technology file's numbers. The board has
its outline, every part with its nets, and the mechanical keep-outs as rule areas. It has no copper and no zone.
"""
import json
import pathlib
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

import pcbnew  # noqa: E402

from pcbweave.kicad.write import nm, pt  # noqa: E402

EDGE_LINE_WIDTH = 0.1          # mm: the outline's drawn width (KiCad's default for Edge.Cuts; it has no electrical meaning)
PROJECT_VERSION = 3            # the .kicad_pro format version KiCad 10 writes
NET_SETTINGS_VERSION = 4
FORBID = {"tracks": "SetDoNotAllowTracks", "vias": "SetDoNotAllowVias", "pads": "SetDoNotAllowPads",
          "footprints": "SetDoNotAllowFootprints", "zone_fills": "SetDoNotAllowZoneFills"}


def load_footprint(recipe, fpid):
    lib, name = fpid.split(":", 1)
    path = recipe["libraries"].get(lib) or str(pathlib.Path(recipe["stock_footprints"]) / (lib + ".pretty"))
    fp = pcbnew.FootprintLoad(path, name)
    if fp is None:
        raise FileNotFoundError("footprint %s (looked in %s)" % (fpid, path))
    return fp


def project_files(recipe, dst):
    p = recipe["project"]
    pro = {"meta": {"filename": dst.with_suffix(".kicad_pro").name, "version": PROJECT_VERSION},
           "board": {"design_settings": {"rules": p["rules"]}},
           "net_settings": {"classes": p["classes"], "meta": {"version": NET_SETTINGS_VERSION},
                            "netclass_patterns": p["patterns"]}}
    dst.with_suffix(".kicad_pro").write_text(json.dumps(pro, indent=2) + "\n")
    dst.with_suffix(".kicad_dru").write_text("(version 1)\n" + "\n".join(p["custom_rules"]) + "\n")


def create(recipe, dst):
    dst = pathlib.Path(dst).resolve()
    if dst.exists():
        raise FileExistsError("%s exists: the creator writes new boards only" % dst)
    tech = recipe["technology"]
    board = pcbnew.BOARD()
    stack = tech["stackup"]["copper_layers"]
    board.SetCopperLayerCount(len(stack))
    settings = board.GetDesignSettings()
    settings.SetBoardThickness(nm(tech["stackup"]["board_thickness"]))
    settings.m_CopperEdgeClearance = nm(tech["rules"]["copper_edge_clearance"])
    settings.m_MinClearance = nm(tech["rules"]["min_clearance"])
    layer = {board.GetStandardLayerName(l): l for l in board.GetEnabledLayers().CuStack()}
    for name in recipe["plane_layers"]:
        board.SetLayerType(layer[name], pcbnew.LT_POWER)

    net = {}
    for name in recipe["nets"]:
        net[name] = pcbnew.NETINFO_ITEM(board, name)
        board.Add(net[name])

    poly = recipe["outline"]
    for a, b in zip(poly, poly[1:] + poly[:1]):
        s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(pt(a)); s.SetEnd(pt(b))
        s.SetLayer(pcbnew.Edge_Cuts); s.SetWidth(nm(EDGE_LINE_WIDTH))
        board.Add(s)

    for ref, p in sorted(recipe["parts"].items()):
        fp = load_footprint(recipe, p["footprint"])
        fp.SetReference(ref); fp.SetValue(p["value"])
        board.Add(fp)
        for pad in fp.Pads():
            if pad.GetNumber() in p["pad_nets"]:
                pad.SetNet(net[p["pad_nets"][pad.GetNumber()]])
        fp.SetPosition(pt((p["x"], p["y"])))
        if p["face"] == "B":
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        fp.SetOrientationDegrees(p["rotation"])       # the snapshot convention: KiCad's orientation after any flip
        fp.Reference().SetLayer(pcbnew.B_Fab if p["face"] == "B" else pcbnew.F_Fab)
        fp.Value().SetVisible(False)

    for k in recipe["keepouts"]:
        z = pcbnew.ZONE(board)
        z.SetIsRuleArea(True); z.SetZoneName(k["name"])
        for what, setter in FORBID.items():
            getattr(z, setter)(what in k["forbids"])
        ls = pcbnew.LSET()
        for name in k["layers"]:
            ls.AddLayer(layer[name])
        z.SetLayerSet(ls)
        outline = z.Outline(); outline.NewOutline()
        for x, y in k["polygon"]:
            outline.Append(nm(x), nm(y))
        board.Add(z)

    project_files(recipe, dst)
    pcbnew.SaveBoard(str(dst), board)
    return {"board": str(dst), "parts": len(recipe["parts"]), "nets": len(recipe["nets"]),
            "keepouts": len(recipe["keepouts"])}


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        print(json.dumps(create(json.load(f), sys.argv[2])))

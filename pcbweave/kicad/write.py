"""Apply decision files to a COPY of a KiCad board. Runs in KiCad's Python (3.9, needs pcbnew):

    $KPY pcbweave/kicad/write.py SRC.kicad_pcb DST.kicad_pcb --technology baseline_4layer,small_via_050 \
        [--pinmap pinmap.json] [--placement placement.json] [--faces snapshot.json] [--access access.json]
        [--preroutes preroutes.json] [--stages plane]

DST must not exist yet: the writer never changes the board it reads. It copies SRC's .kicad_pro and .kicad_dru beside
DST under DST's name, so DST keeps SRC's rules and net classes.

- pinmap.json: each mapped part's pads take the nets the pin map gives them, exactly as pcbweave.snapshot.planned
  puts them on a snapshot (pcbweave.snapshot.pin_nets): an assigned pin its net, every other I/O pin of the part's pin
  file (the pin map's pin_file: beside the pin map, else one of the package's pin files) no net. A mapped net must already be a
  net of the board, and a pin map that leaves a board net on an I/O pin unassigned is refused.
- placement.json: each listed part goes to its x, y and rotation (snapshot convention).
- --faces: a snapshot; every part whose face there differs from SRC's changes face, at its new place if placement.json
  lists it, else where it stands (same x, y and rotation).
- access.json: every 'assigned' site becomes a locked via of its via type and net, with its stub as a locked track
  (pieces of no length are left out, pcbweave.snapshot.segments); a join (a site with no via type) is its stub
  alone. 'reserved' sites are not written: among them the open lanes, room the plan keeps free for the router.
- preroutes.json: every track and via, locked; every keep-out as a rule area; every copper zone whose stage is in
  --stages (default: plane, what the router must see) as a zone.

The writer only adds. Copper and areas already on SRC stay: strip them first (in their own process, see CONTRACTS.md)
when the new ones replace them or the parts move. Every zone is refilled before saving, so the fills match the copper.
"""
import json
import pathlib
import shutil
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

import pcbnew  # noqa: E402

from pcbweave import snapshot as S  # noqa: E402
from pcbweave.kicad.export import net_name  # noqa: E402
from pcbweave.schemas import technology as TECH  # noqa: E402

NM_PER_MM = 1000000     # KiCad's internal unit is the nanometre
PROJECT_FILES = (".kicad_pro", ".kicad_dru")
DEFAULT_STAGES = S.PLANNED_STAGES        # zones the router must see; "finish" pours are written after routing
NO_NET = 0                               # KiCad's net code of a pad that connects to nothing
PAD_CONNECTION = {"thermal": pcbnew.ZONE_CONNECTION_THERMAL, "solid": pcbnew.ZONE_CONNECTION_FULL,
                  "none": pcbnew.ZONE_CONNECTION_NONE, "thru_hole_only": pcbnew.ZONE_CONNECTION_THT_THERMAL}
VIA_KIND = {"through": pcbnew.VIATYPE_THROUGH, "blind": pcbnew.VIATYPE_BLIND, "buried": pcbnew.VIATYPE_BURIED,
            "micro": pcbnew.VIATYPE_MICROVIA}


def nm(v):
    """mm to KiCad's unit, rounded. (pcbnew.FromMM cuts instead: 0.19999999999999998, which is how a project file
    may write 0.2, becomes 199999, and KiCad then finds the track thinner than the board allows.)"""
    return int(round(v * NM_PER_MM))


def pt(p):
    return pcbnew.VECTOR2I(nm(p[0]), nm(p[1]))


class Writer:
    def __init__(self, board, tech):
        self.b, self.tech = board, tech
        self.layer = {board.GetStandardLayerName(l): l for l in board.GetEnabledLayers().CuStack()}

    def net(self, name):
        n = self.b.FindNet(name)
        if n is None or n.GetNetCode() <= 0:
            raise KeyError("net %s is not on the board" % name)
        return n

    def frame_point(self, frame, p):
        """A point of a decision file in the board frame ('board', or a part's library frame)."""
        if frame == "board":
            return p
        fp = self.b.FindFootprintByReference(frame)
        if fp is None:
            raise KeyError("frame part %s is not on the board" % frame)
        return S.local_to_board(p, pcbnew.ToMM(fp.GetPosition().x), pcbnew.ToMM(fp.GetPosition().y),
                                S.norm_angle(fp.GetOrientationDegrees()), "B" if fp.IsFlipped() else "F")

    def place(self, placement, faces):
        """Parts to their placement.json place and their --faces face; a part with a new face only changes face where
        it stands (the snapshot's x, y and rotation stay)."""
        for ref in sorted(set(placement) | set(faces)):
            fp = self.b.FindFootprintByReference(ref)
            if fp is None:
                raise KeyError("part %s is not on the board" % ref)
            here = (pcbnew.ToMM(fp.GetPosition().x), pcbnew.ToMM(fp.GetPosition().y), S.norm_angle(fp.GetOrientationDegrees()))
            x, y, rot = placement.get(ref, here)
            want = faces.get(ref)
            if want and want != ("B" if fp.IsFlipped() else "F"):
                fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
            fp.SetOrientationDegrees(rot)
            fp.SetPosition(pt((x, y)))

    def pinmap(self, doc):
        """Each mapped part's pads take the pin map's nets (module docstring). Returns the pads changed."""
        n = 0
        for ref, mapped in sorted(doc["parts"].items()):
            fp = self.b.FindFootprintByReference(ref)
            if fp is None:
                raise KeyError("pin map part %s is not on the board" % ref)
            pads = list(fp.Pads())
            part = {"pads": [{"number": q.GetNumber(), "net": net_name(q)} for q in pads]}
            want = S.pin_nets(part, mapped, S.load_pin_file(mapped["pin_file"]))
            for q in pads:
                number = q.GetNumber()
                if number not in want or net_name(q) == want[number]:
                    continue
                if want[number] is None:
                    q.SetNetCode(NO_NET)
                else:
                    q.SetNet(self.net(want[number]))
                n += 1
        return n

    def track(self, net, layer, width, points):
        for a, b in S.segments(points):
            t = pcbnew.PCB_TRACK(self.b)
            t.SetStart(pt(a)); t.SetEnd(pt(b)); t.SetWidth(nm(width)); t.SetLayer(self.layer[layer])
            t.SetNet(self.net(net)); t.SetLocked(True)
            self.b.Add(t)

    def via(self, net, at, via_type):
        vt = self.tech["via_types"][via_type]
        v = pcbnew.PCB_VIA(self.b)
        v.SetViaType(VIA_KIND[vt["kind"]])
        v.SetPosition(pt(at)); v.SetWidth(nm(vt["diameter"])); v.SetDrill(nm(vt["drill"]))
        v.SetLayerPair(self.layer[vt["layers"][0]], self.layer[vt["layers"][1]])
        v.SetNet(self.net(net)); v.SetLocked(True)
        self.b.Add(v)

    def access(self, doc):
        n = 0
        for s in doc["sites"]:
            if s["status"] != "assigned":
                continue
            if not S.is_lane(s):            # a join is its stub alone
                self.via(s["net"], self.frame_point(s["frame"], s["at"]), s["via_type"])
            if s["stub"]:
                st = s["stub"]
                self.track(s["net"], st["layer"], st["width"], [self.frame_point(s["frame"], p) for p in st["points"]])
            n += 1
        return n

    def area(self, name, layers, polygon):
        z = pcbnew.ZONE(self.b)
        ls = pcbnew.LSET()
        for name_ in layers:
            ls.AddLayer(self.layer[name_])
        z.SetLayerSet(ls)
        z.SetZoneName(name)
        ol = z.Outline()
        ol.NewOutline()
        for p in polygon:
            ol.Append(nm(p[0]), nm(p[1]))
        return z

    def keepout(self, k):
        z = self.area(k["name"], k["layers"], k["polygon"])
        z.SetIsRuleArea(True)
        f = set(k["forbids"])
        z.SetDoNotAllowTracks("tracks" in f); z.SetDoNotAllowVias("vias" in f); z.SetDoNotAllowPads("pads" in f)
        z.SetDoNotAllowFootprints("footprints" in f); z.SetDoNotAllowZoneFills("zone_fills" in f)
        self.b.Add(z)

    def zone(self, c):
        rules = self.tech["rules"]
        z = self.area(c["name"], c["layers"], c["polygon"])
        z.SetNetCode(self.net(c["net"]).GetNetCode())
        default = rules["pour_clearance"] if c["stage"] == "finish" else rules["plane_clearance"]
        z.SetLocalClearance(nm(c.get("clearance", default)))
        z.SetMinThickness(nm(rules["zone_min_thickness"]))
        z.SetAssignedPriority(c["priority"])
        z.SetPadConnection(PAD_CONNECTION[c["pad_connection"]])
        self.b.Add(z)

    def preroutes(self, doc, stages):
        for t in doc["tracks"]:
            self.track(t["net"], t["layer"], t["width"], t["points"])
        for v in doc["vias"]:
            self.via(v["net"], v["at"], v["via_type"])
        for k in doc.get("keepouts", []):
            self.keepout(k)
        zones = [c for c in doc.get("zones", []) if c["stage"] in stages]
        for c in zones:
            self.zone(c)
        return len(doc["tracks"]), len(doc["vias"]), len(doc.get("keepouts", [])), len(zones)


def copy_project(src, dst):
    for ext in PROJECT_FILES:
        f = src.with_suffix(ext)
        if f.exists():
            shutil.copyfile(str(f), str(dst.with_suffix(ext)))


def write(src, dst, technology, placement=None, faces=None, access=None, preroutes=None, stages=DEFAULT_STAGES,
          pinmap=None):
    src, dst = pathlib.Path(src).resolve(), pathlib.Path(dst).resolve()
    if dst == src or dst.exists():
        raise FileExistsError("the writer makes a new board: %s exists or is the source" % dst)
    copy_project(src, dst)
    board = pcbnew.LoadBoard(str(src))
    w = Writer(board, TECH.resolve(technology))
    done = []
    if pinmap:
        done.append("%d pads given the pin map's nets" % w.pinmap(pinmap))
    if placement or faces:
        w.place(placement or {}, faces or {})
    if access:
        done.append("%d access sites" % w.access(access))
    if preroutes:
        done.append("%d pre-route tracks, %d vias, %d keep-outs, %d zones" % w.preroutes(preroutes, stages))
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(str(dst), board)
    return done


def _json(path):
    if not path:
        return None
    with open(path) as f:
        return json.load(f)


def main(argv):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--technology", required=True, help="base[,option...]: the via types of access and pre-route vias")
    ap.add_argument("--pinmap", help="pinmap.json: the mapped parts' pads take its nets")
    ap.add_argument("--placement"); ap.add_argument("--faces", help="a snapshot: parts take its faces")
    ap.add_argument("--access"); ap.add_argument("--preroutes")
    ap.add_argument("--stages", default=",".join(DEFAULT_STAGES),
                    help="pre-route zone stages to write (plane, finish), comma-separated")
    a = ap.parse_args(argv)
    snap = _json(a.faces)
    faces = {ref: p["face"] for ref, p in snap["parts"].items()} if snap else None
    pinmap = _json(a.pinmap)
    if pinmap:
        S.name_pin_files(pinmap["parts"].values(), pathlib.Path(a.pinmap).resolve().parent)
    done = write(a.src, a.dst, a.technology, _json(a.placement), faces, _json(a.access), _json(a.preroutes),
                 tuple(n for n in a.stages.split(",") if n), pinmap)
    print("wrote", a.dst, *done)


if __name__ == "__main__":
    main(sys.argv[1:])

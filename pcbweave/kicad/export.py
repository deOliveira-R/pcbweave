"""KiCad board -> snapshot.json (schema pcbweave/1). Runs in KiCad's Python (3.9, needs pcbnew):

    $KPY pcbweave/kicad/export.py BOARD.kicad_pcb OUT.json --technology baseline_4layer,small_via_050
        [--source "name recorded as the board"]

Usually called through `python -m pcbweave.snapshot export`, which also fills islands and fixed parts from board.toml
and validates the result. The board's .kicad_pro must lie beside it with the same name, or KiCad gives every net the
Default class. Pads and courtyards are written in the footprint's library frame (pcbweave/snapshot.py).
"""
import json
import pathlib
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

import pcbnew  # noqa: E402

from pcbweave import snapshot as S  # noqa: E402
from pcbweave.schemas import technology as TECH  # noqa: E402

UNCONNECTED = "unconnected-"     # KiCad's prefix for the net of a pad that connects to nothing

SHAPES = {pcbnew.PAD_SHAPE_CIRCLE: "circle", pcbnew.PAD_SHAPE_RECTANGLE: "rect", pcbnew.PAD_SHAPE_OVAL: "oval",
          pcbnew.PAD_SHAPE_ROUNDRECT: "roundrect", pcbnew.PAD_SHAPE_TRAPEZOID: "trapezoid",
          pcbnew.PAD_SHAPE_CHAMFERED_RECT: "chamfered_rect", pcbnew.PAD_SHAPE_CUSTOM: "custom"}
KINDS = {pcbnew.PAD_ATTRIB_SMD: "smd", pcbnew.PAD_ATTRIB_PTH: "pth", pcbnew.PAD_ATTRIB_NPTH: "npth",
         pcbnew.PAD_ATTRIB_CONN: "connector"}
PAD_CONNECTION = {pcbnew.ZONE_CONNECTION_THERMAL: "thermal", pcbnew.ZONE_CONNECTION_FULL: "solid",
                  pcbnew.ZONE_CONNECTION_NONE: "none", pcbnew.ZONE_CONNECTION_THT_THERMAL: "thru_hole_only"}


def mm(v):
    return S.r6(pcbnew.ToMM(v))


def xy(p):
    return [mm(p.x), mm(p.y)]


def net_name(item):
    n = item.GetNetname()
    return None if not n or n.startswith(UNCONNECTED) else n


def chain(line):
    """A SHAPE_LINE_CHAIN's points (arcs already flattened by KiCad at the board's maximum error), the closing point
    not repeated."""
    pts = [xy(line.CPoint(k)) for k in range(line.PointCount())]
    return pts[:-1] if len(pts) > 1 and pts[0] == pts[-1] else pts


class Board:
    def __init__(self, board):
        self.b = board
        self.copper = list(board.GetEnabledLayers().CuStack())          # top to bottom
        self.name = {lay: board.GetStandardLayerName(lay) for lay in self.copper}

    def names(self, lset):
        return [self.name[lay] for lay in self.copper if lset.Contains(lay)]


def outline(B):
    ps = pcbnew.SHAPE_POLY_SET()
    if not B.b.GetBoardPolygonOutlines(ps, False):
        raise ValueError("the board outline on Edge.Cuts is not closed")
    if ps.OutlineCount() != 1:
        raise ValueError("expected one board outline, found %d" % ps.OutlineCount())
    return chain(ps.Outline(0)), [chain(ps.CHole(0, h)) for h in range(ps.HoleCount(0))]


def zones(B, parts):
    """Rule areas (keep-outs) and copper zones: those drawn on the board, then those its footprints carry. A
    footprint's area is stored in its part's library frame too ('local'), so it follows the part when it moves."""
    keepouts, copper = [], []
    owned = [(z, None) for z in B.b.Zones()]
    owned += [(z, fp.GetReference()) for fp in sorted(B.b.GetFootprints(), key=lambda f: f.GetReference())
              for z in fp.Zones()]
    for z, ref in owned:
        layers = B.names(z.GetLayerSet())
        ol = z.Outline()
        for k in range(ol.OutlineCount()):
            poly, local = chain(ol.COutline(k)), None
            if ref is not None:
                poly, local = carried(poly, parts[ref])
            if z.GetIsRuleArea():
                forbids = [name for name, on in (("tracks", z.GetDoNotAllowTracks()), ("vias", z.GetDoNotAllowVias()),
                                                 ("pads", z.GetDoNotAllowPads()), ("footprints", z.GetDoNotAllowFootprints()),
                                                 ("zone_fills", z.GetDoNotAllowZoneFills())) if on]
                keepouts.append(dict(name=z.GetZoneName(), layers=layers, polygon=poly, forbids=forbids, part=ref,
                                     local=local))
            else:
                clr = z.GetLocalClearance()
                copper.append(dict(name=z.GetZoneName(), net=net_name(z), layers=layers, polygon=poly,
                                   priority=int(z.GetAssignedPriority()),
                                   clearance=mm(clr.value() if hasattr(clr, "value") else clr),
                                   pad_connection=PAD_CONNECTION[z.GetPadConnection()], part=ref, local=local))
    return keepouts, copper


def carried(poly, part):
    """What is drawn at `poly` by a footprint: (its polygon on the board, the one in its part's library frame)."""
    local = S.canonical([list(S.to_local(part, q)) for q in poly])
    return [list(S.to_board(part, q)) for q in local], local


def drawn(B, parts, on):
    """Text and graphics on the layers of `on` ({KiCad layer: the copper layer it is written under}), the board's and then the
    footprints' (which follow their part, as areas do): [(the item, its footprint or None, a snapshot entry)]. One polygon a piece,
    never smaller than what is drawn; one with holes is cut open, so that it has one outline and what is inside a ring stays outside
    the polygon."""
    out, max_error = [], B.b.GetDesignSettings().m_MaxError
    owned = [(d, None) for d in B.b.GetDrawings()]
    owned += [(d, fp) for fp in sorted(B.b.GetFootprints(), key=lambda f: f.GetReference())
              for d in list(fp.GraphicalItems()) + list(fp.GetFields())]
    for d, fp in owned:
        if isinstance(d, pcbnew.PCB_FIELD) and not d.IsVisible():
            continue
        for lay in (l for l in on if d.IsOnLayer(l)):
            ps = pcbnew.SHAPE_POLY_SET()
            if hasattr(d, "TransformTextToPolySet"):            # (a text box and a dimension are text and lines)
                d.TransformTextToPolySet(ps, 0, max_error, pcbnew.ERROR_OUTSIDE)
            if type(d) not in (pcbnew.PCB_TEXT, pcbnew.PCB_FIELD):
                d.TransformShapeToPolygon(ps, lay, 0, max_error, pcbnew.ERROR_OUTSIDE)
            ps.Simplify()
            ps.Fracture()
            for k in range(ps.OutlineCount()):
                poly, local = chain(ps.COutline(k)), None
                ref = fp.GetReference() if fp else None
                if fp:
                    poly, local = carried(poly, parts[ref])
                out.append((d, fp, dict(layers=[on[lay]], polygon=poly, part=ref, local=local)))
    # in a fixed order: KiCad keeps a board's drawings by their identity, which a copy of the board changes
    return sorted(out, key=lambda x: (x[2]["part"] or "", x[2]["layers"], x[2]["polygon"]))


def drawings(B, parts):
    """What is drawn on copper layers: copper that no pad, track, via or pour is. `net_tie`: it joins the nets of its footprint's pads."""
    return [dict(net=net_name(d) if hasattr(d, "GetNetname") else None, net_tie=bool(fp and fp.IsNetTie()), **e)
            for d, fp, e in drawn(B, parts, {l: B.name[l] for l in B.copper})]


def mask_openings(B, parts):
    """What is drawn on the solder-mask layers: the mask is open there, over the outer copper layer beneath. KiCad has nothing against
    copper under the openings of a footprint that allows bridges."""
    on = {mask: B.name[cu] for cu, mask in ((pcbnew.F_Cu, pcbnew.F_Mask), (pcbnew.B_Cu, pcbnew.B_Mask)) if cu in B.name}
    return [e for _, fp, e in drawn(B, parts, on) if not (fp and fp.AllowSolderMaskBridges())]


def courtyard(fp, part):
    """The courtyard in the library frame. A footprint with no courtyard, or one in several pieces, gets a box: taken
    on a copy of the footprint turned back to rotation 0, so the box is the library's and not the placed part's
    (a box on the board's axes would grow with the part's rotation)."""
    fp.BuildCourtyardCaches()
    c = fp.GetCourtyard(pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd)
    if c.OutlineCount() == 1:
        return S.canonical([S.to_local(part, p) for p in chain(c.COutline(0))]), S.COURTYARD_DRAWN
    upright = pcbnew.FOOTPRINT(fp)
    upright.SetOrientationDegrees(0)
    if c.OutlineCount():
        upright.BuildCourtyardCaches()
        bb, source = upright.GetCourtyard(pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd).BBox(), S.COURTYARD_DRAWN
    else:
        bb, source = upright.GetBoundingBox(False), S.COURTYARD_BODY
    pts = [[mm(bb.GetLeft()), mm(bb.GetTop())], [mm(bb.GetRight()), mm(bb.GetTop())],
           [mm(bb.GetRight()), mm(bb.GetBottom())], [mm(bb.GetLeft()), mm(bb.GetBottom())]]
    at_zero = dict(part, rotation=0.0)
    return S.canonical([S.to_local(at_zero, p) for p in pts]), source


MASK_OVER = ((pcbnew.F_Cu, pcbnew.F_Mask), (pcbnew.B_Cu, pcbnew.B_Mask))     # (outer copper, the mask over it)


def is_aperture(B, q):
    """A paste or mask opening drawn as a pad (no copper, no hole): not a pad for routing, left out of 'pads'; its
    paste goes to the part's 'paste'."""
    return q.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH and not B.names(q.GetLayerSet())


def paste(B, fp, part):
    """The part's solder-paste openings on its own face, library frame: each pad's shape grown by its paste margin
    (KiCad's rule: a negative margin shrinks it), apertures included."""
    layer = pcbnew.B_Paste if fp.IsFlipped() else pcbnew.F_Paste
    max_error = B.b.GetDesignSettings().m_MaxError
    out = []
    for q in fp.Pads():
        if not q.GetLayerSet().Contains(layer):
            continue
        margin = q.GetSolderPasteMargin(layer)
        if margin.x != margin.y:
            raise ValueError("%s pad %s: a paste margin that differs by axis (%d, %d nm) is not supported"
                             % (fp.GetReference(), q.GetNumber(), margin.x, margin.y))
        ps = pcbnew.SHAPE_POLY_SET()
        q.TransformShapeToPolygon(ps, layer, margin.x, max_error, pcbnew.ERROR_INSIDE)
        out += [S.canonical([list(S.to_local(part, p)) for p in chain(ps.COutline(k))]) for k in range(ps.OutlineCount())]
    # in a fixed order, compared on the canonical grid (1 nm of noise after a turn must not reorder them)
    return sorted(out, key=lambda poly: [(round(x / S.CANONICAL_GRID), round(y / S.CANONICAL_GRID)) for x, y in poly])


def stable_order(pads):
    """Pads that share a number (an exposed pad in pieces, unnumbered holes) in the order of their library position.
    KiCad's own order of such pads can change when a footprint is flipped, and a pad's identity is its index."""
    slots = {}
    for i, q in enumerate(pads):
        slots.setdefault(q["number"], []).append(i)
    out = list(pads)
    for idx in slots.values():
        # compared on the canonical grid: a turn by an angle other than a quarter turn adds 1 nm of noise to 'at'
        key = lambda q: (round(q["at"][0] / S.CANONICAL_GRID), round(q["at"][1] / S.CANONICAL_GRID))
        for i, q in zip(idx, sorted((pads[i] for i in idx), key=key)):
            out[i] = q
    return out


def pad_entry(B, q, part):
    lset = q.GetLayerSet()
    npth = q.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH
    layers = [] if npth else B.names(lset)      # an unplated hole has no copper; it blocks every layer
    lay = next((l for l in B.copper if lset.Contains(l)), pcbnew.F_Cu)
    angle = q.GetOrientationDegrees()
    local_rot = angle - part["rotation"] if part["face"] == "F" else part["rotation"] - angle
    size = q.GetSize(lay)
    # a footprint may shift the copper from the pad's position, which is then only where the hole is
    hole = S.to_local(part, xy(q.GetPosition()))
    at = hole if npth else S.to_local(part, xy(q.ShapePos(lay)))
    drill = None
    ds = q.GetDrillSize()
    if ds.x > 0 and ds.y > 0:
        drill = dict(shape="circle" if q.GetDrillShape() == pcbnew.PAD_DRILL_SHAPE_CIRCLE else "oval",
                     size=[mm(ds.x), mm(ds.y)])
        if hole != at:
            drill["at"] = list(hole)
    ps = q.GetEffectivePolygon(lay, pcbnew.ERROR_INSIDE)      # for an unplated hole: the hole
    poly = S.canonical([S.to_local(part, p) for p in chain(ps.COutline(0))]) if ps.OutlineCount() else []
    entry = dict(number=q.GetNumber(), net=net_name(q), kind=KINDS[q.GetAttribute()], shape=SHAPES[q.GetShape(lay)],
                 size=[mm(size.x), mm(size.y)], rotation=S.norm_angle(local_rot), at=list(at), x=0.0, y=0.0,
                 layers=layers, drill=drill, outline=poly)
    entry["x"], entry["y"] = S.to_board(part, at)
    own = pcbnew.B_Cu if part["face"] == "B" else pcbnew.F_Cu
    entry["other_face"] = entry["kind"] in ("smd", "connector") and not lset.Contains(own)
    # the solder-mask opening over the pad's copper, as KiCad resolves it (pad, else footprint, else board)
    entry["mask_opening"] = {B.name[cu]: mm(q.GetSolderMaskExpansion(cu)) for cu, mask in MASK_OVER
                             if not npth and cu in B.name and lset.Contains(cu) and lset.Contains(mask)}
    own = q.GetLocalClearance()                 # (its own, else its footprint's; KiCad takes 0 for none)
    own = q.GetParentFootprint().GetLocalClearance() if own is None else own
    if own:
        entry["clearance"] = mm(own)
    return entry


def part_entry(B, fp):
    part = dict(footprint=str(fp.GetFPID().GetLibItemName()), value=fp.GetValue(),
                face="B" if fp.IsFlipped() else "F", x=mm(fp.GetPosition().x), y=mm(fp.GetPosition().y),
                rotation=S.norm_angle(fp.GetOrientationDegrees()), fixed=bool(fp.IsLocked()),
                fixed_reason="locked" if fp.IsLocked() else None, island=None)
    part["courtyard"], part["courtyard_source"] = courtyard(fp, part)
    part["pads"] = stable_order([pad_entry(B, q, part) for q in fp.Pads() if not is_aperture(B, q)])
    part["paste"] = paste(B, fp, part)
    part["through_hole"] = any(q["drill"] for q in part["pads"])
    return part


def copper_items(B, tech):
    tracks, vias = [], []
    for t in B.b.GetTracks():
        kind = t.GetClass()
        if kind == "PCB_VIA":
            span = [B.name[t.TopLayer()], B.name[t.BottomLayer()]]
            d, dr = mm(t.GetWidth(t.TopLayer())), mm(t.GetDrillValue())
            vias.append(dict(net=net_name(t), at=xy(t.GetPosition()), diameter=d, drill=dr, layers=span,
                             via_type=TECH.via_type_for(tech, d, dr, span), locked=bool(t.IsLocked())))
        else:
            e = dict(net=net_name(t), layer=B.name[t.GetLayer()], width=mm(t.GetWidth()), start=xy(t.GetStart()),
                     end=xy(t.GetEnd()), locked=bool(t.IsLocked()))
            if kind == "PCB_ARC":
                e["mid"] = xy(t.GetMid())
            tracks.append(e)
    return tracks, vias


def unrouted(board):
    """{net: connections still missing}: per net, the groups of its pads that copper does not join, less one. The
    zones are refilled first (in memory only; the board file is never saved), so a stale fill does not count."""
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.BuildConnectivity()
    conn = board.GetConnectivity()
    pads = {}
    for fp in board.GetFootprints():
        for q in fp.Pads():
            if net_name(q):
                pads.setdefault(net_name(q), []).append(q)
    out = {}
    for name, members in pads.items():
        seen, groups = set(), 0
        for q in members:
            if q.m_Uuid.AsString() in seen:
                continue
            groups += 1
            seen.add(q.m_Uuid.AsString())
            seen.update(x.m_Uuid.AsString() for x in conn.GetConnectedItems(q) if x.GetClass() == "PAD")
        if groups > 1:
            out[name] = groups - 1
    return dict(sorted(out.items()))


def plane_net(B, lay, copper):
    """The net of the copper zones on a plane layer (KiCad layer type 'power'), or None while it has none (its plane
    is not drawn yet: a writer adds it from a pour intent)."""
    on = sorted({z["net"] for z in copper if B.name[lay] in z["layers"] and z["net"]})
    if len(on) > 1:
        raise ValueError("plane layer %s carries zones of %d nets %s: a plane has one" % (B.name[lay], len(on), on))
    return on[0] if on else None


def export(path, technology, source=None):
    board = pcbnew.LoadBoard(str(path))
    B = Board(board)
    tech_ref = TECH.parse_ref(technology)
    tech = TECH.resolve(tech_ref)
    out_line, cutouts = outline(B)
    parts = {fp.GetReference(): part_entry(B, fp) for fp in sorted(board.GetFootprints(), key=lambda f: f.GetReference())}
    keepouts, copper = zones(B, parts)
    nets = {}
    for name, n in sorted(board.GetNetsByName().items(), key=lambda kv: str(kv[0])):
        name = str(name)
        if name and not name.startswith(UNCONNECTED):
            nets[name] = {"class": n.GetNetClassName(), "pads": []}
    for ref, p in parts.items():
        for i, q in enumerate(p["pads"]):
            if q["net"]:
                nets[q["net"]]["pads"].append([ref, i])
    layers = []
    for lay in B.copper:
        plane = board.GetLayerType(lay) == pcbnew.LT_POWER
        layers.append(dict(name=B.name[lay], face="F" if lay == pcbnew.F_Cu else "B" if lay == pcbnew.B_Cu else None,
                           role="plane" if plane else "signal", plane_net=plane_net(B, lay, copper) if plane else None))
    tracks, vias = copper_items(B, tech)
    return {"schema": S.SCHEMA, "units": "mm",
            "source": {"board": source or str(path), "kicad_version": pcbnew.Version()},
            "technology": tech_ref, "intent": None, "outline": out_line, "cutouts": cutouts, "layers": layers,
            "keepouts": keepouts, "copper_zones": copper, "drawings": drawings(B, parts),
            "mask_openings": mask_openings(B, parts), "parts": parts, "nets": nets,
            "plane_nets": sorted({l["plane_net"] for l in layers if l["plane_net"]}), "tracks": tracks, "vias": vias,
            "unrouted": unrouted(board)}


def main(argv):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("board"); ap.add_argument("out")
    ap.add_argument("--technology", required=True, help="base[,option...]")
    ap.add_argument("--source", help="what to record as the board (default: the path given)")
    a = ap.parse_args(argv)
    snap = export(a.board, a.technology, a.source)
    with open(a.out, "w") as f:
        json.dump(snap, f, indent=1)
        f.write("\n")
    print("exported", a.out, len(snap["parts"]), "parts", len(snap["tracks"]), "tracks", len(snap["vias"]), "vias")


if __name__ == "__main__":
    main(sys.argv[1:])

"""Run by test_kicad_drawings.py in KiCad's Python: a small board with what a snapshot says of drawings and of own clearances.

    $KPY kicad_draw_copper.py OUT.kicad_pcb CLASS_CLEARANCE

Beside each thing stand tracks of other nets at both sides of what KiCad asks (the names of their nets say which: `near`, `far`).
"""
import sys

import pcbnew

MM = pcbnew.FromMM
HALF, OWN, STEP = 1.0, 0.5, 0.02        # mm: half a thing's width, its own clearance, either side of what is asked


def at(x, y):
    return pcbnew.VECTOR2I(MM(x), MM(y))


def main(out, class_clearance):
    b = pcbnew.BOARD()

    def net(name):
        if b.FindNet(name):
            return b.FindNet(name)
        n = pcbnew.NETINFO_ITEM(b, name)
        b.Add(n)
        return n

    def beside(x, y, clearance, name):
        for side, how, off in ((1, "near", -STEP), (-1, "far", STEP)):
            t = pcbnew.PCB_TRACK(b)
            t.SetWidth(MM(0.2))
            t.SetLayer(pcbnew.F_Cu)
            t.SetNet(net("%s_%s" % (name, how)))
            t.SetStart(at(x + side * (HALF + clearance + off + 0.1), y - 0.3))
            t.SetEnd(at(x + side * (HALF + clearance + off + 0.1), y + 0.3))
            b.Add(t)

    def footprint(x, y, name):
        f = pcbnew.FOOTPRINT(b)
        f.SetReference(name)
        f.SetPosition(at(x, y))
        f.Reference().SetVisible(False)
        f.Value().SetVisible(False)
        b.Add(f)
        return f

    def pad(f, x, y, hole=False):
        q = pcbnew.PAD(f)
        q.SetNumber("1")
        q.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
        q.SetSize(at(2 * HALF, 2 * HALF))
        q.SetPosition(at(x, y))
        if hole:
            q.SetAttribute(pcbnew.PAD_ATTRIB_NPTH)
            q.SetDrillSize(at(2 * HALF, 2 * HALF))
            q.SetLayerSet(q.UnplatedHoleMask())
        else:
            q.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
            only = pcbnew.LSET()
            only.AddLayer(pcbnew.F_Cu)
            q.SetLayerSet(only)
        f.Add(q)
        return q

    def drawn(owner, x, y, filled):
        s = pcbnew.PCB_SHAPE(owner, pcbnew.SHAPE_T_RECT)
        s.SetStart(at(x - HALF + 0.05, y - HALF + 0.05))
        s.SetEnd(at(x + HALF - 0.05, y + HALF - 0.05))
        s.SetWidth(MM(0.1))
        s.SetFilled(filled)
        s.SetLayer(pcbnew.F_Cu)
        owner.Add(s)

    def opening(owner, x, y):
        s = pcbnew.PCB_SHAPE(owner, pcbnew.SHAPE_T_RECT)
        s.SetStart(at(x - HALF, y - HALF))
        s.SetEnd(at(x + HALF, y + HALF))
        s.SetWidth(0)
        s.SetFilled(True)
        s.SetLayer(pcbnew.F_Mask)
        owner.Add(s)

    pad(footprint(5, 5, "P1"), 5, 5).SetLocalClearance(MM(OWN))
    beside(5, 5, OWN, "pad")
    pad(footprint(12, 5, "H1"), 12, 5, hole=True).SetLocalClearance(MM(OWN))
    beside(12, 5, OWN, "hole")
    f = footprint(19, 5, "P2")
    pad(f, 19, 5)
    f.SetLocalClearance(MM(OWN))
    beside(19, 5, OWN, "part")
    drawn(b, 5, 12, True)
    beside(5, 12, float(class_clearance), "board_drawing")
    drawn(footprint(12, 12, "G1"), 12, 12, True)
    beside(12, 12, float(class_clearance), "part_drawing")
    drawn(b, 19, 12, False)                         # a frame, and a track inside it that touches nothing
    beside(19, 12, float(class_clearance), "frame")
    t = pcbnew.PCB_TRACK(b)
    t.SetWidth(MM(0.2))
    t.SetLayer(pcbnew.F_Cu)
    t.SetNet(net("inside_far"))
    t.SetStart(at(18.8, 12))
    t.SetEnd(at(19.2, 12))
    b.Add(t)
    f = footprint(5, 18, "NT1")                     # a net tie: a track of either pad's net may cross what joins them
    for k, dx in enumerate((-0.5, 0.5)):
        q = pad(f, 5 + dx, 18)
        q.SetNumber(str(k + 1))
        q.SetSize(at(0.4, 0.4))
        q.SetNet(net("tied_%d_far" % k))
    f.AddNetTiePadGroup("1, 2")
    s = pcbnew.PCB_SHAPE(f, pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(at(4.5, 18))
    s.SetEnd(at(5.5, 18))
    s.SetWidth(MM(0.4))
    s.SetLayer(pcbnew.F_Cu)
    f.Add(s)
    t = pcbnew.PCB_TRACK(b)
    t.SetWidth(MM(0.2))
    t.SetLayer(pcbnew.F_Cu)
    t.SetNet(net("tied_0_far"))
    t.SetStart(at(4.5, 18))
    t.SetEnd(at(4.5, 17))
    b.Add(t)
    # openings drawn on the mask: over bare board, over a pad, and over bare board by a part that allows bridges
    opening(b, 19, 18)
    pad(footprint(19, 24, "P3"), 19, 24)
    opening(b, 19, 24)
    f = footprint(12, 24, "B1")
    f.SetAllowSolderMaskBridges(True)
    opening(f, 12, 24)
    for x, y in ((19, 18), (12, 24)):               # two nets under each: only the first is an error
        for dx, how in ((-0.4, "a"), (0.4, "b")):
            t = pcbnew.PCB_TRACK(b)
            t.SetWidth(MM(0.2))
            t.SetLayer(pcbnew.F_Cu)
            t.SetNet(net("under_%d_%s" % (x, how)))
            t.SetStart(at(x + dx, y - 0.3))
            t.SetEnd(at(x + dx, y + 0.3))
            b.Add(t)
    box = pcbnew.PCB_TEXTBOX(b)                     # its text is copper too
    box.SetText("BOX")
    box.SetTextSize(at(1, 1))
    box.SetTextThickness(MM(0.15))
    box.SetLayer(pcbnew.F_Cu)
    box.SetStart(at(2, 22))
    box.SetEnd(at(8, 26))
    b.Add(box)
    text = pcbnew.PCB_TEXT(b)
    text.SetText("OK")
    text.SetLayer(pcbnew.F_Cu)
    text.SetPosition(at(12, 18))
    b.Add(text)
    for p, q in (((0, 0), (25, 0)), ((25, 0), (25, 28)), ((25, 28), (0, 28)), ((0, 28), (0, 0))):
        s = pcbnew.PCB_SHAPE(b, pcbnew.SHAPE_T_SEGMENT)
        s.SetLayer(pcbnew.Edge_Cuts)
        s.SetStart(at(*p))
        s.SetEnd(at(*q))
        s.SetWidth(MM(0.05))
        b.Add(s)
    b.SetCopperLayerCount(4)
    pcbnew.SaveBoard(out, b)


if __name__ == "__main__":
    main(*sys.argv[1:])

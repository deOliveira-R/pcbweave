"""A run as a film for ParaView: the whole board as the router knows it, one VTU file a step, and `run.pvd` that plays them.

    pcbweave route SNAPSHOT.json -o OUT.json --frames FOLDER        then open FOLDER/run.pvd

A watcher (`topo.watch`): it only reads. The layers lie above each other, LAYER_GAP apart, the front one on top; y is
turned over, so the board is seen as in KiCad. Every cell carries the same values, to colour by or to pick with a Threshold:

    kind      FREE, COPPER, RIM (the mesh's triangles), WIRE (a wire as drawn, as wide as it is), VIA (a line from layer to
              layer), SHORT (a side or cut with too little room, as a line)
    layer     its number; net: a number for each net, the same in every step (`nets.json`; -1: none)
    short     mm of room missing there (a triangle: at the worst of its corners)
    price     what the negotiation remembers of it (the history of a side, or of the dearest of a triangle's corners)
    changed   1 for a wire whose connection is not where it was at the step before
"""
from __future__ import annotations

import json
import math
import pathlib
from xml.sax.saxutils import quoteattr

from .draw import draw
from .layer import COPPER as COPPER_KIND
from .sketch import key
from .watch import TRACED, Routings, kind, net_of, state

FREE, COPPER, RIM, WIRE, VIA, SHORT = range(6)
LAYER_GAP = 5.0                 # mm between two layers (chosen: they are told apart at a slant and still seen together)
LIFT = 0.05                     # mm: the wires lie this much above their layer's mesh, the short places twice as much
LINE, TRIANGLE, QUAD = 3, 5, 9  # VTK's numbers for the cells
VALUES = ("kind", "layer", "net", "short", "price", "changed")


class Frames:
    def __init__(self, folder):
        self.folder = pathlib.Path(folder)
        self.folder.mkdir(parents=True)         # (a new folder each time: no film is written over another)
        self.last, self.nets, self.steps, self.routings = {}, {}, [], Routings()

    def __call__(self, w, message):
        if kind(message) not in TRACED:
            return
        now = state(w)
        changed = set() if self.routings.new(w) else {c for c in now if now[c] != self.last.get(c)}
        self.last = now
        name = "step_%04d.vtu" % len(self.steps)
        (self.folder / name).write_text(vtu(*self.cells(w, changed)))
        self.steps.append((name, message))
        sets = ['<DataSet timestep="%d" file=%s/>' % (i, quoteattr(n)) for i, (n, _) in enumerate(self.steps)]
        (self.folder / "run.pvd").write_text('<VTKFile type="Collection" version="1.0"><Collection>\n%s\n</Collection></VTKFile>\n'
                                             % "\n".join(sets))
        (self.folder / "steps.txt").write_text("".join("%4d  %s\n" % (i, m) for i, (_, m) in enumerate(self.steps)))
        (self.folder / "nets.json").write_text(json.dumps({v: k for k, v in self.nets.items()}, indent=1))

    def net(self, name):
        return -1 if name is None else self.nets.setdefault(net_of(name), len(self.nets))

    def cells(self, w, changed):
        """(points, [(VTK cell type, its points' indices, its VALUES)])."""
        points, cells = [], []

        def cell(what, corners, z, *values):
            cells.append((what, range(len(points), len(points) + len(corners)), values))
            points.extend((x, -y, z) for x, y in corners)
        for li, sk in enumerate(w.sketches):
            L, M, z = sk.layer, sk.mesh, -LAYER_GAP * li
            short, lines = {}, []
            for place, mm in sk.overfull().items():
                if place[0] == "corner":
                    short[place[1]] = max(mm, short.get(place[1], 0.0))
                else:
                    lines.append((place, mm))
            price = lambda place: sk.history.get(sk.named(place), 0.0)
            for t in M.triangles():
                if any(M.is_helper(v) for v in t):
                    continue
                land = [L.obstacles[k] for k in L.solid.get(t, ()) if k >= 0 and L.obstacles[k].kind == COPPER_KIND]
                cell(TRIANGLE, [L.xy[v] for v in t], z, COPPER if land else RIM if t in L.solid else FREE, li,
                     self.net(land[0].net) if land else -1, short.get(t, 0.0), max(price(("corner", t, c)) for c in range(3)), 0)
            for wid, line in sorted(draw(sk)[0].items()):
                wire = sk.wires[wid]
                for p, q in zip(line, line[1:]):
                    d = math.dist(p, q)
                    if d:
                        x, y = -(q[1] - p[1]) / d * wire.width / 2.0, (q[0] - p[0]) / d * wire.width / 2.0
                        cell(QUAD, [(p[0] + x, p[1] + y), (q[0] + x, q[1] + y), (q[0] - x, q[1] - y), (p[0] - x, p[1] - y)],
                             z + LIFT, WIRE, li, self.net(wire.conn), 0.0, 0.0, int(wire.conn in changed))
            for place, mm in lines:
                cell(LINE, [L.xy[v] for v in key(*place[1])], z + 2 * LIFT, SHORT, li, -1, mm, price(place), 0)
        bottom = -LAYER_GAP * (len(w.sketches) - 1)
        for name, planted in sorted(w.planted.items()):
            for (x, y), _, _ in planted:
                cells.append((LINE, range(len(points), len(points) + 2), (VIA, -1, self.net(name), 0.0, 0.0, int(name in changed))))
                points.extend([(x, -y, 0.0), (x, -y, bottom)])
        return points, cells


def vtu(points, cells):
    """An unstructured grid as VTK's XML, in text."""
    def array(name, numbers, what="Float64", parts=1):
        return '<DataArray type="%s" Name=%s NumberOfComponents="%d" format="ascii">%s</DataArray>' \
            % (what, quoteattr(name), parts, " ".join(map(repr, numbers)))
    ends, n = [], 0
    for _, ids, _ in cells:
        n += len(ids)
        ends.append(n)
    return "\n".join([
        '<VTKFile type="UnstructuredGrid" version="1.0" byte_order="LittleEndian"><UnstructuredGrid>',
        '<Piece NumberOfPoints="%d" NumberOfCells="%d">' % (len(points), len(cells)),
        "<Points>", array("Points", [x for p in points for x in p], parts=3), "</Points>",
        "<Cells>", array("connectivity", [i for _, ids, _ in cells for i in ids], "Int64"), array("offsets", ends, "Int64"),
        array("types", [what for what, _, _ in cells], "UInt8"), "</Cells>",
        "<CellData>", *[array(name, [float(values[k]) for _, _, values in cells]) for k, name in enumerate(VALUES)], "</CellData>",
        "</Piece></UnstructuredGrid></VTKFile>", ""])

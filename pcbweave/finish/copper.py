"""A net's copper as KiCad's connectivity sees it, read from a snapshot (no KiCad).

KiCad joins two items of one net on a layer they share when an ANCHOR of one lies inside the other's copper. Anchors:
a track's two ends, a via's centre, a pad's centre. Copper: a track's width around its centre line, a via's disc on
every layer it spans, a pad's shape on its layers, a zone's fill on its layer. Two tracks that cross with no anchor
inside the other are not joined.

Zone fills are not in a snapshot (CONTRACTS section 3), so a zone counts as copper inside its outline, except where a
keep-out forbids fills on its layer. On a routed board that is what the fill reaches for copper of the zone's own net
(the fill flows around other nets, never away from its own copper).
"""
from __future__ import annotations

from .. import snapshot as S
from ..geometry.items import Board, track_pieces
from ..geometry.kernel import GEOM_EPS
from ..geometry.primitives import core_distance, point_in_polygon

NO_FILL = "zone_fills"     # what a keep-out forbids when no zone may fill under it (snapshot keepouts' forbids)


def covers(kind, core, radius, p):
    """Does copper of this core and radius hold point p (to the coordinates' resolution)?"""
    return core_distance("point", p, kind, core) - radius <= GEOM_EPS


class Track:
    """A track that may be trimmed: `k` its index in the snapshot, `start` and `end` (mutable), `pieces` for an arc."""

    def __init__(self, k, t):
        self.k, self.net, self.layer, self.width = k, t["net"], t["layer"], t["width"]
        self.start, self.end = tuple(t["start"]), tuple(t["end"])
        self.arc = "mid" in t
        self._t = t

    @property
    def pieces(self):
        if self.arc:
            return track_pieces(self._t)
        return [(self.start, self.end)]

    def holds(self, p):
        return any(covers("segment", piece, self.width / 2.0, p) for piece in self.pieces)


class Via:
    def __init__(self, k, v, span):
        self.k, self.net, self.at, self.radius, self.layers = k, v["net"], tuple(v["at"]), v["diameter"] / 2.0, span

    def holds(self, p):
        return covers("point", self.at, self.radius, p)


class Copper:
    """Every pad, track, via and zone of a snapshot, grouped by net. Tracks and vias can be taken away (`drop`) and
    tracks shortened in place; pads and zones stay."""

    def __init__(self, snapshot, technology=None):
        board = Board(snapshot, technology)
        self.pads, self.pad_names = {}, {}       # per net, in one order: (item, centre) and "REF.NUMBER"
        for (ref, i), it in board.pad_items.items():
            if it.net:
                pad = snapshot["parts"][ref]["pads"][i]
                self.pads.setdefault(it.net, []).append((it, (pad["x"], pad["y"])))
                self.pad_names.setdefault(it.net, []).append("%s.%s" % (ref, pad["number"]))
        self.tracks, self.vias = {}, {}
        for k, t in enumerate(snapshot["tracks"]):
            if t["net"]:
                self.tracks.setdefault(t["net"], {})[k] = Track(k, t)
        for k, v in enumerate(snapshot["vias"]):
            if v["net"]:
                self.vias.setdefault(v["net"], {})[k] = Via(k, v, S.via_span(snapshot, v))
        no_fill = [(set(z["layers"]), z["polygon"]) for z in snapshot["keepouts"] if NO_FILL in z["forbids"]]
        self.zones = {}
        for z in snapshot["copper_zones"]:
            if z["net"]:
                for layer in z["layers"]:
                    self.zones.setdefault((z["net"], layer), []).append(z["polygon"])
        self._no_fill = no_fill

    def drop(self, kind, net, k):
        (self.tracks if kind == "track" else self.vias)[net].pop(k)

    def zone_holds(self, net, layer, p):
        if not any(point_in_polygon(p[0], p[1], poly) for poly in self.zones.get((net, layer), ())):
            return False
        return not any(layer in layers and point_in_polygon(p[0], p[1], poly) for layers, poly in self._no_fill)

    def holds(self, net, layer, p, but=None):
        """Is p inside copper of `net` on `layer`, other than the item `but`?"""
        for it, _ in self.pads.get(net, ()):
            if layer in it.layers and covers(it.core_kind, it.core, it.radius, p):
                return True
        for t in self.tracks.get(net, {}).values():
            if t is not but and t.layer == layer and t.holds(p):
                return True
        for v in self.vias.get(net, {}).values():
            if v is not but and layer in v.layers and v.holds(p):
                return True
        return self.zone_holds(net, layer, p)

    def anchors(self, net, layer, but=None):
        """The anchors of `net`'s items on `layer` (other than `but`): track ends, via and pad centres."""
        out = []
        for it, centre in self.pads.get(net, ()):
            if layer in it.layers:
                out.append(centre)
        for t in self.tracks.get(net, {}).values():
            if t is not but and t.layer == layer:
                out += [t.start, t.end]
        for v in self.vias.get(net, {}).values():
            if v is not but and layer in v.layers:
                out.append(v.at)
        return out

    def open_ends(self, t):
        """Which ends of track t (start, end) lie in no other copper of its net on its layer."""
        return [not self.holds(t.net, t.layer, p, but=t) for p in (t.start, t.end)]

    def via_layers(self, v):
        """The layers on which via v is joined to other copper of its net: its centre lies in that copper, or an
        anchor of it lies in the via's disc."""
        return [layer for layer in v.layers
                if self.holds(v.net, layer, v.at, but=v) or any(v.holds(a) for a in self.anchors(v.net, layer, but=v))]

    def at_via(self, net, layer, p):
        """Does p lie in a via of `net` that reaches `layer`?"""
        return any(layer in v.layers and v.holds(p) for v in self.vias.get(net, {}).values())

    def on_pad(self, net, layer, p):
        """Does p lie in a pad of `net` on `layer`?"""
        return any(layer in it.layers and covers(it.core_kind, it.core, it.radius, p) for it, _ in self.pads.get(net, ()))

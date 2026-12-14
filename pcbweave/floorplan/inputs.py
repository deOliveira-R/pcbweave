"""What the floor plan needs to know, read from the snapshot, board.toml and (optionally) access.json and a previous
zones.json. Nothing here decides anything: it gathers each island's need, the places its fixed parts pin it to, the
obstacles of each face, and the nets that tie the islands together.

Words used below:
- a **free** part is one the placer may move; a **fixed** part stays where the snapshot has it (snapshot `fixed`);
- an island gets a **zone** only if it has free parts: an island whose parts are all fixed has nothing to place;
  its parts are obstacles for the others and fixed ends of their nets;
- an island's **need** is the usable area its zone must offer: (courtyards of its free parts + the access sites
  reserved for them) / its target fill;
- the **ground** of a face is where a free part may stand by the placer's own rules (pcbweave.geometry.standing, on
  the placer's whole-board problem with the decisions known now: fixed parts and keep-outs grown by the placer's
  gap, locked copper, reserved sites at known places); usable area is counted on it;
- a net's **weight** is what a mm of it costs: the board's factor for nets that leave the board (board.toml
  [placement] external_net_weight) times the room a track of its class takes ((track width + clearance) of the
  technology's class against the Default class's: a Power track takes about twice a signal track's room).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .. import snapshot as S
from ..geometry import room, standing
from ..geometry.items import DEFAULT_CLASS
from ..placement import problem as placer
from ..schemas import OUTER_LAYER
from ..schemas import technology as T


def shoelace(poly):
    """Area of a polygon (mm2)."""
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2.0


def box_of(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def box_polygon(b):
    return [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]


@dataclass
class Island:
    name: str
    face: str                      # the face of its zone (board.toml: the face of its free parts)
    target: float                  # target fill in force
    free: list                     # references of its free parts
    fixed: list                    # references of its fixed parts
    parts_area: float = 0.0        # mm2: the room of the free parts (geometry.room: courtyards with a channel round)
    reserved: float = 0.0          # mm2: access sites reserved on its free parts (they move with them)
    band: float = 0.0              # mm2: escape bands around its free parts (sizing only, see Problem)
    pins: list = field(default_factory=list)       # courtyard boxes of its fixed parts: its zone must hold them
    anchors: list = field(default_factory=list)    # their centres: each must lie on a cell of the zone
    windows: list = field(default_factory=list)    # per free part, the (rows, columns) of cells it stands on, per turn

    @property
    def need(self):
        """mm2 of usable area its zone must offer."""
        return (self.parts_area + self.reserved + self.band) / self.target


@dataclass
class Net:
    name: str
    weight: float
    points: np.ndarray             # (n, 2) pads of fixed parts: ends whose place is known
    islands: tuple                 # zone islands with a free part on this net
    pins: tuple                    # how many of its pads lie on each of those islands' free parts (same order)


class Problem:
    """Everything the search reads. snapshot, board: loaded documents; access, previous, preroutes: loaded documents or
    None."""

    def __init__(self, snapshot, board, access=None, previous=None, preroutes=None):
        self.snapshot, self.board = snapshot, board
        self.tech = T.resolve(snapshot["technology"])
        pl = board["placement"]
        self.edge_margin, self.zone_margin = pl["edge_margin"], pl["zone_margin"]
        parts = snapshot["parts"]
        island_of = {r: name for name, isl in board["islands"].items() for r in isl["parts"]}
        missing = sorted(set(parts) - set(island_of))
        if missing:
            raise ValueError("parts in no board.toml island: %s" % ", ".join(missing))
        ghosts = sorted(r for r in island_of if r not in parts)
        if ghosts:
            raise ValueError("board.toml islands name parts the snapshot does not have: %s" % ", ".join(ghosts))
        lowered = (previous or {}).get("island_target_fill", {})
        strangers = sorted(set(lowered) - set(board["islands"]))
        if strangers:
            raise ValueError("the previous zones.json lowers the target fill of islands board.toml does not have: %s"
                             % ", ".join(strangers))
        self.island_target_fill = {}
        self.islands = {}
        for name in sorted(board["islands"]):
            isl = board["islands"][name]
            target = lowered.get(name, isl.get("target_fill", pl["target_fill"]))
            self.island_target_fill[name] = target
            refs = sorted(isl["parts"])
            it = Island(name, isl["face"], target,
                        [r for r in refs if not parts[r]["fixed"]], [r for r in refs if parts[r]["fixed"]])
            it.parts_area = sum(room.part_room(parts[r], self.tech) for r in it.free)
            for r in it.fixed:
                b = box_of(S.courtyard(parts[r]))
                it.pins.append(b)
                it.anchors.append(((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0))
            self.islands[name] = it
        self.zoned = [n for n in sorted(self.islands) if self.islands[n].free]
        self.island_of = island_of
        self._obstacles(board)
        self._ground(board, access, preroutes)
        self._reservations(access)
        self._nets(board)
        self.separation = sorted((d, f, s["range"]) for s in board.get("separation", [])
                                 for d in s["dirty"] for f in s["fragile"])

    # ------------------------------------------------------------------------------------------------ obstacles
    def _obstacles(self, board):
        """Per face: polygons a zone keeps clear of, each with the distance it keeps (`grow`). (Fixed parts lie inside
        zones: the ground, not the zone's shape, keeps parts off them.)"""
        s, parts = self.snapshot, self.snapshot["parts"]
        self.keepclear = {f: [] for f in S.FACES}      # face -> [(polygon, grow, why)]
        for f in S.FACES:
            layer = OUTER_LAYER[f]
            for k in s["keepouts"]:
                if layer in k["layers"] and "footprints" in k["forbids"]:
                    self.keepclear[f].append((k["polygon"], 0.0, "keep-out %s" % (k["name"] or k["part"] or "")))
            for c in s["cutouts"]:
                self.keepclear[f].append((c, self.edge_margin, "cut-out"))
        for k in board.get("keepouts", []):
            if "footprints" not in k["forbids"]:
                continue
            p = parts[k["part"]]
            b = (p["x"] + k["box"][0], p["y"] + k["box"][1], p["x"] + k["box"][2], p["y"] + k["box"][3])
            for f in k["faces"]:
                self.keepclear[f].append((box_polygon(b), 0.0, "board.toml keep-out of %s" % k["part"]))
        for band in board["placement"].get("escape_band", []):
            p = parts[band["part"]]
            b = box_of(S.courtyard(p))
            grown = (b[0] - band["sides"][0], b[1] - band["sides"][1], b[2] + band["sides"][2], b[3] + band["sides"][3])
            if p["fixed"]:
                self.keepclear[p["face"]].append((box_polygon(grown), 0.0, "escape band of %s" % band["part"]))
            else:   # it moves with its part: its ring adds to the island's need instead
                ring = (grown[2] - grown[0]) * (grown[3] - grown[1]) - (b[2] - b[0]) * (b[3] - b[1])
                self.islands[self.island_of[band["part"]]].band += ring

    # ------------------------------------------------------------------------------------------------- ground
    def _ground(self, board, access, preroutes):
        """Per face, the placer's ground (standing.forbidden) on its whole-board problem with the decisions known now,
        at the board's edge margin; and per free part the windows of cells it stands on at each turn it may take."""
        built = placer.build(self.snapshot, board, access=access, preroutes=preroutes)["problem"]
        self.ground = {f: standing.forbidden(built, f, self.edge_margin) for f in S.FACES}
        pitch = built["grid"]
        for it in self.islands.values():
            for r in it.free:
                boxes = [g["box"] for g in built["parts"][r]["geom"].values()]
                it.windows.append(sorted({standing.cells_of(b[2] - b[0], b[3] - b[1], pitch) for b in boxes}))

    # ------------------------------------------------------------------------------------------- reservations
    def _reservations(self, access):
        """Reserved sites on a free part move with it and add to that part's island's need (its own face: where a
        through via lands on the other face is not known before placement); a site takes its copper's area
        (pcbweave.snapshot.site_area: a circle of the via's diameter, or a lane's stub). Sites whose place is known
        (frame 'board' or a fixed part) are in the ground: no part stands on them."""
        parts = self.snapshot["parts"]
        for site in (access or {}).get("sites", []):
            if site["status"] != "reserved":
                continue
            owner = site["frame"] if site["frame"] != "board" else None
            if owner is not None and not parts[owner]["fixed"]:
                self.islands[self.island_of[owner]].reserved += S.site_area(self.tech, site)

    # ----------------------------------------------------------------------------------------------------- nets
    def _nets(self, board):
        """The nets that tie zones to each other or to fixed parts, and the nets with several pads in one zone (their
        length inside the zone depends on the zone's shape, search.py). Plane nets are left out: they reach their
        plane by a via wherever they are (the snapshot's plane_nets). Weights: see the module docstring."""
        s, parts = self.snapshot, self.snapshot["parts"]
        pl = board["placement"]
        external = set(pl.get("external_parts", []))
        planes = set(s["plane_nets"])
        zoned = set(self.zoned)
        classes = self.tech["classes"]
        room = {c: v["track_width"] + v["clearance"] for c, v in classes.items()}
        self.nets = []
        for name in sorted(s["nets"]):
            if name in planes:
                continue
            points, pins, weight = [], {}, room[s["nets"][name]["class"]] / room[DEFAULT_CLASS]
            if any(ref in external for ref, _ in s["nets"][name]["pads"]):
                weight *= pl["external_net_weight"]
            for ref, i in s["nets"][name]["pads"]:
                p = parts[ref]
                if p["fixed"]:
                    q = p["pads"][i]
                    points.append((q["x"], q["y"]))
                elif self.island_of[ref] in zoned:
                    pins[self.island_of[ref]] = pins.get(self.island_of[ref], 0) + 1
            if pins and (len(pins) > 1 or points or max(pins.values()) > 1):
                islands = tuple(sorted(pins))
                self.nets.append(Net(name, weight, np.asarray(points, float).reshape(-1, 2), islands,
                                     tuple(pins[i] for i in islands)))

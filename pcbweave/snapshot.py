"""The board snapshot (schema "pcbweave/1"): load, save, and the one coordinate transform every step uses.

Runs on KiCad's Python 3.9 as well as on the package's 3.13 (standard library only at import time).

Frame (docs/CONTRACTS.md, "Units and frame"): millimetres, KiCad's board coordinates, x to the right and y DOWN, seen
from the front (F) face. Angles in degrees, counter-clockwise as seen on that screen.

A part's pads and courtyard are stored in the footprint's LIBRARY frame (as drawn in the footprint editor, before
any flip or rotation). To put a library point (lx, ly) on the board:

    F face:  mirror nothing
    B face:  mirror top to bottom first: ly -> -ly
    then rotate by the part's rotation r:  bx = x + lx*cos(r) + ly*sin(r),   by = y - lx*sin(r) + ly*cos(r)

A pad's own angle on the board is r + local angle on F, r - local angle on B. Measured against pcbnew on every pad of
two real boards (919 pads, both faces); tests/contracts/test_kicad_roundtrip.py keeps it true.

    python -m pcbweave.snapshot export BOARD.kicad_pcb -o snapshot.json --technology baseline_4layer,small_via_050 \
        [--intent board.toml]
"""
from __future__ import annotations

import copy
import json
import math
import os
import pathlib
import subprocess
import sys

SCHEMA = "pcbweave/1"
DECIMALS = 6            # mm: KiCad's internal unit is 1 nm, so 6 decimals keep every coordinate exact
FACES = ("F", "B")
EXACT_TOL = 1e-12       # a cosine or sine this close to 0 or +-1 is a quarter turn: use the exact value
# mm: canonical() picks a polygon's first vertex on this grid, so KiCad's 1-2 nm rounding after a turn by an angle
# other than a quarter turn does not change which vertex comes first (chosen: 500 times the rounding, far below any
# real distance between two vertices of a pad or courtyard)
CANONICAL_GRID = 1e-3
SAME_TOL = 2e-6         # mm: two stored coordinates are the same point when this close (two 1 nm roundings)
# a lane's reservation discs stand this many of its (grown) half widths apart along it (site_discs). Geometry: discs
# a step s apart cover a band of half width h when their radius is sqrt(h^2 + (s/2)^2), so a step of one half width
# asks discs only 12 % wider than the band
LANE_DISC_STEP = 1.0
FRONT_COPPER, BACK_COPPER = "F.Cu", "B.Cu"   # KiCad's names for the two outer copper layers
ASSIGNED, RESERVED = "assigned", "reserved"      # an access site's status: copper to lay, or a place held
COURTYARD_DRAWN, COURTYARD_BODY = "courtyard", "body"   # a part's `courtyard_source`: drawn in its footprint, or the
#                                                         extent of the footprint's drawing when it draws none
PACKAGE_ROOT = pathlib.Path(__file__).resolve().parents[1]
PIN_FILES = pathlib.Path(__file__).resolve().parent / "mcu"     # the package's own MCU pin files (package data)
# the pre-route zone stage that is on the board before routing (CONTRACTS section 7); "finish" zones come after it
PLANE_STAGE = "plane"
PLANNED_STAGES = (PLANE_STAGE,)
PLANE_ROLE = "plane"                     # a snapshot layer's role when it carries a plane (CONTRACTS section 3)
# the decision files (their kinds) that planned() puts on the board, in the order it applies them
PLANNED_KINDS = ("pinmap", "placement", "access", "preroutes")
# KiCad's own Python (has pcbnew). Override with the environment variable PCBWEAVE_KICAD_PYTHON.
KICAD_PYTHON = os.environ.get(
    "PCBWEAVE_KICAD_PYTHON",
    "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3")


def r6(v):
    """Round to the snapshot's precision (1 nm)."""
    return round(float(v), DECIMALS) + 0.0


def norm_angle(a):
    """An angle in [0, 360), rounded to the snapshot's precision."""
    a = r6(a) % 360.0
    return 0.0 if abs(a - 360.0) < 10 ** -DECIMALS else r6(a)


def _cs(deg):
    t = math.radians(deg)
    c, s = math.cos(t), math.sin(t)
    # exact quarter turns: no 1e-17 residue
    return (round(c) if abs(c - round(c)) < EXACT_TOL else c), (round(s) if abs(s - round(s)) < EXACT_TOL else s)


def local_to_board(local, x, y, rotation, face):
    """A library-frame point to board coordinates, for a part at (x, y), rotation (degrees), on face 'F' or 'B'."""
    lx, ly = local
    if face == "B":
        ly = -ly
    c, s = _cs(rotation)
    return r6(x + lx * c + ly * s), r6(y - lx * s + ly * c)


def board_to_local(point, x, y, rotation, face):
    """The inverse of local_to_board."""
    dx, dy = point[0] - x, point[1] - y
    c, s = _cs(rotation)
    lx, ly = dx * c - dy * s, dx * s + dy * c
    if face == "B":
        ly = -ly
    return r6(lx), r6(ly)


def to_board(part, local):
    """A library-frame point of this part, on the board where the part stands now."""
    return local_to_board(local, part["x"], part["y"], part["rotation"], part["face"])


def to_local(part, point):
    return board_to_local(point, part["x"], part["y"], part["rotation"], part["face"])


def pad_angle(part, pad):
    """The pad's angle on the board (degrees): its size is along this angle."""
    return norm_angle(part["rotation"] + (pad["rotation"] if part["face"] == "F" else -pad["rotation"]))


def pad_outline(part, pad):
    """The pad's copper outline on the board (a closed polygon, last point not repeated)."""
    return [list(to_board(part, p)) for p in pad["outline"]]


def hole_at(part, pad):
    """Where a drilled pad's hole is on the board: in the middle of its copper, unless the footprint shifts that."""
    at = pad["drill"].get("at")
    return (pad["x"], pad["y"]) if at is None else to_board(part, at)


def canonical(polygon):
    """A polygon in the snapshot's canonical form: positive shoelace area (x right, y down: clockwise on screen) and
    starting at its smallest (x, y) vertex, compared on a CANONICAL_GRID grid. The exporter writes every part polygon
    so: the same shape exported twice starts at the same vertex, and same_polygon() compares it point by point."""
    pts = [list(p) for p in polygon]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))
    if area < 0:
        pts.reverse()
    k = min(range(len(pts)), key=lambda i: (round(pts[i][0] / CANONICAL_GRID), round(pts[i][1] / CANONICAL_GRID)))
    return pts[k:] + pts[:k]


def same_polygon(a, b, tol=SAME_TOL):
    """Two canonical polygons are the same shape: same vertex count, every vertex within tol."""
    return len(a) == len(b) and all(abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol for p, q in zip(a, b))


def courtyard(part):
    """The part's courtyard on the board, on its own face."""
    return [list(to_board(part, p)) for p in part["courtyard"]]


def other_face(face):
    return "B" if face == "F" else "F"


def flip_layers(layers):
    """Copper layers of a pad after its part changes face: F.Cu and B.Cu swap, inner layers stay."""
    swap = {FRONT_COPPER: BACK_COPPER, BACK_COPPER: FRONT_COPPER}
    return [swap.get(n, n) for n in layers]


def pads_numbered(part, number):
    """Indices of the part's pads with this number (a number can repeat: exposed pads, mounting tabs)."""
    return [i for i, q in enumerate(part["pads"]) if q["number"] == str(number)]


def move_part(part, x, y, rotation, face=None):
    """Place a part (in place): position, rotation and optionally face; its pads' board positions follow. A part
    that owns keep-outs or copper zones (KiCad footprint zones) must be moved with place_part(), which moves them too."""
    face = face or part["face"]
    if face != part["face"]:
        for q in part["pads"]:
            q["layers"] = flip_layers(q["layers"])
        part["face"] = face
    part["x"], part["y"], part["rotation"] = r6(x), r6(y), norm_angle(rotation)
    for q in part["pads"]:
        q["x"], q["y"] = to_board(part, q["at"])
    return part


# what a snapshot holds as polygons that may belong to a part (`drawings` and `mask_openings`: none before December 2026)
AREAS = ("keepouts", "copper_zones", "drawings", "mask_openings")


def owned_areas(snapshot, ref):
    """The areas of every kind (AREAS) that belong to this part (they came with its footprint)."""
    return [z for kind in AREAS for z in snapshot.get(kind, ()) if z["part"] == ref]


def without_areas(snapshot, refs):
    """{kind: the snapshot's areas of it less those of the parts `refs`}, to put in place of the snapshot's own."""
    return {kind: [z for z in snapshot[kind] if z["part"] not in refs] for kind in AREAS if kind in snapshot}


def place_part(snapshot, ref, x, y, rotation, face=None):
    """Place a part of the snapshot (in place): the part, its pads and the areas it owns (`owned_areas`)."""
    part = snapshot["parts"][ref]
    flips = face is not None and face != part["face"]
    move_part(part, x, y, rotation, face)
    for z in owned_areas(snapshot, ref):
        z["polygon"] = [list(to_board(part, p)) for p in z["local"]]
        if flips:
            z["layers"] = flip_layers(z["layers"])
    return part


def apply_placement(snapshot, placement, faces=None):
    """A new snapshot with placement.json applied ({ref: [x, y, rotation]}). faces: {ref: 'F'|'B'}, the face of
    each part named (placement.json never carries a face: see docs/CONTRACTS.md). A part named in faces but not in
    placement changes face where it stands (same x, y and rotation)."""
    out = copy.deepcopy(snapshot)
    _place_all(out, placement, faces or {})
    return out


def _place_all(snapshot, placement, faces):
    unknown = sorted((set(placement) | set(faces)) - set(snapshot["parts"]))
    if unknown:
        raise KeyError("not parts of the snapshot: %s" % ", ".join(unknown))
    for ref in sorted(set(placement) | set(faces)):
        p = snapshot["parts"][ref]
        x, y, rot = placement.get(ref, (p["x"], p["y"], p["rotation"]))
        place_part(snapshot, ref, x, y, rot, faces.get(ref))


def layer_names(snapshot):
    """The snapshot's copper layer names, top to bottom."""
    return [l["name"] for l in snapshot["layers"]]


def via_span(snapshot, via):
    """Every copper layer a via (or a via type's [top, bottom]) passes through, top to bottom."""
    names = layer_names(snapshot)
    top, bottom = (via["layers"] if isinstance(via, dict) else via)
    return names[names.index(top):names.index(bottom) + 1]


def pad_index(snapshot):
    """{(ref, pad index): pad} over the whole board."""
    return {(ref, i): q for ref, p in snapshot["parts"].items() for i, q in enumerate(p["pads"])}


def site_put(snapshot, site):
    """A function putting a point of the site's frame on the board: as it is for frame "board", else on the part
    the site names, as the snapshot has it."""
    if site["frame"] == "board":
        return lambda p: [p[0], p[1]]
    part = snapshot["parts"][site["frame"]]
    return lambda p: list(to_board(part, p))


def site_on_board(snapshot, site):
    """An access.json site in the board frame: (its `at`: the via centre, or a lane's end; stub points or None). A
    site whose frame is a part reference follows that part as the snapshot has it."""
    put = site_put(snapshot, site)
    return put(site["at"]), ([put(p) for p in site["stub"]["points"]] if site["stub"] else None)


def is_lane(site):
    """Is this access.json site a lane: no via, its stub only (docs/CONTRACTS.md section 7)? Its `at` is the
    stub's far end, where the router takes over."""
    return site["via_type"] is None


def site_faces(tech, site):
    """The faces ("F", "B") whose outer copper a site's copper reaches: the outer layers its via joins, or its
    lane's stub layer when that is an outer one."""
    layers = [site["stub"]["layer"]] if is_lane(site) else tech["via_types"][site["via_type"]]["layers"]
    return [face for face, layer in zip(FACES, (FRONT_COPPER, BACK_COPPER)) if layer in layers]


def site_area(tech, site):
    """mm2 of board a site's copper takes on its faces: the via's disc, or a lane's stub (length times width)."""
    if is_lane(site):
        pts = site["stub"]["points"]
        return sum(math.dist(a, b) for a, b in zip(pts, pts[1:])) * site["stub"]["width"]
    return math.pi * (tech["via_types"][site["via_type"]]["diameter"] / 2.0) ** 2


def site_discs(tech, site, grow):
    """Discs [(centre in the site's frame, radius)] that cover the site's copper grown by `grow` (mm): one for a
    via; for a lane, discs along its stub, LANE_DISC_STEP half widths apart, each just large enough that together they
    cover the band of its grown half width (the placer and the reservation checks know discs, not tracks)."""
    if not is_lane(site):
        return [(list(site["at"]), tech["via_types"][site["via_type"]]["diameter"] / 2.0 + grow)]
    half = site["stub"]["width"] / 2.0 + grow
    step = LANE_DISC_STEP * half
    radius = half * math.sqrt(1.0 + (LANE_DISC_STEP / 2.0) ** 2)
    pts = site["stub"]["points"]
    out = [(list(pts[0]), radius)]
    for a, b in zip(pts, pts[1:]):
        n = max(1, math.ceil(math.dist(a, b) / step))
        out += [([a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n], radius) for k in range(1, n + 1)]
    return out


def inside(point, polygon):
    """Point in a closed polygon (even-odd rule)."""
    x, y = point
    c = False
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            c = not c
    return c


def placement_of(snapshot):
    """placement.json of the snapshot as it stands: {ref: [x, y, rotation]}."""
    return {ref: [p["x"], p["y"], p["rotation"]] for ref, p in sorted(snapshot["parts"].items())}


def locked_copper(snapshot, owner="hand"):
    """The snapshot's locked copper as decision files: (access, preroutes). A locked via becomes an assigned access
    site serving the pads of its net that contain it on a layer the via reaches, or the pad reached by one unbranched
    run of locked tracks on one layer the via reaches, all of one width (that run becomes its stub, from the pad to
    the via); every other locked via and track becomes a pre-route. Rule areas and copper zones are not copper of a
    step and are not returned. Locked arcs have no pre-route form (pre-routes are polylines) and raise ValueError."""
    if any(t["locked"] and "mid" in t for t in snapshot["tracks"]):
        raise ValueError("a locked arc cannot be written as a pre-route (polylines only)")
    tracks = [t for t in snapshot["tracks"] if t["locked"]]
    pads = [((ref, i), q, pad_outline(p, q)) for ref, p in snapshot["parts"].items() for i, q in enumerate(p["pads"])]

    def pads_at(point, net, layers):
        return [pid for pid, q, poly in pads if q["net"] == net and set(layers) & set(q["layers"])
                and poly and inside(point, poly)]
    used, sites, vias = set(), [], []
    for k, v in enumerate(snapshot["vias"]):
        if not v["locked"]:
            continue
        span = via_span(snapshot, v)
        serves, stub = pads_at(v["at"], v["net"], span), None
        if not serves:
            chain, point = [], v["at"]
            while not serves:          # follow one unbranched run of locked tracks, all on one layer, to a pad
                joins = [(n, t) for n, t in enumerate(tracks) if t["net"] == v["net"] and n not in used
                         and t["layer"] in span
                         and n not in [c[0] for c in chain] and point in (t["start"], t["end"])]
                if len(joins) != 1 or (chain and (joins[0][1]["layer"], joins[0][1]["width"])
                                       != (chain[0][1]["layer"], chain[0][1]["width"])):
                    break
                chain.append(joins[0])
                point = joins[0][1]["start"] if joins[0][1]["end"] == point else joins[0][1]["end"]
                serves = pads_at(point, v["net"], [joins[0][1]["layer"]])
            if serves:
                used.update(n for n, _ in chain)
                pts = [v["at"]]
                for _, t in chain:
                    pts.append(t["start"] if t["end"] == pts[-1] else t["end"])
                t0 = chain[0][1]
                stub = {"layer": t0["layer"], "width": t0["width"], "points": pts[::-1]}
        if v["via_type"] is None:
            raise ValueError("via %d (%s/%s mm) matches no via type of the technology" % (k, v["diameter"], v["drill"]))
        if serves:
            sites.append({"id": "via%d" % k, "owner": owner, "status": "assigned", "frame": "board", "at": v["at"],
                          "via_type": v["via_type"], "net": v["net"], "serves": [list(s) for s in serves], "stub": stub})
        else:
            vias.append({"intent": None, "net": v["net"], "at": v["at"], "via_type": v["via_type"]})
    pre = [{"intent": None, "net": t["net"], "layer": t["layer"], "width": t["width"], "points": [t["start"], t["end"]]}
           for n, t in enumerate(tracks) if n not in used]
    access = {"schema": "pcbweave-access/1", "technology": snapshot["technology"], "sites": sites}
    return access, {"schema": "pcbweave-preroutes/1", "tracks": pre, "vias": vias}


# ------------------------------------------------------------------------------------------- the planned board

def pin_file_name(name, folder):
    """The name to carry for an MCU pin file that a file in `folder` (a board.toml, a pinmap.json) names: a relative
    name of a file the folder holds becomes its absolute path, so that it is found wherever the name is copied to (a
    pin map in a work folder); any other name stays as given: an absolute path, or one of the package's own pin files
    (pin_file_path)."""
    local = pathlib.Path(folder) / name
    return str(local.resolve()) if not pathlib.Path(name).is_absolute() and local.exists() else name


def name_pin_files(entries, folder):
    """Each entry's pin_file (a board.toml's [mcu] tables, a pin map's parts) as pin_file_name gives it."""
    for entry in entries:
        entry["pin_file"] = pin_file_name(entry["pin_file"], folder)


def pin_file_path(name):
    """Where an MCU pin file is: an absolute path as it stands, a relative one among the package's pin files."""
    return PIN_FILES / name


def load_pin_file(name):
    """An MCU pin file, by the name a board.toml or pinmap.json gives it once read (pin_file_name)."""
    with open(pin_file_path(name)) as f:
        return json.load(f)


def io_pins(pin_file):
    """The pin file's general I/O pins (those with a port): the pins a pin map assigns."""
    return {n for n, e in pin_file["pins"].items() if "port" in e}


def unlisted(part, pin_file, signals):
    """The nets the part carries on its I/O pins that are not among `signals` (net names): [(net, pad number)]. A pad
    with no net (an unused pin) is fine. Each would lose its pin without a word if a pin map left it out."""
    io = io_pins(pin_file)
    return sorted({(p["net"], p["number"]) for p in part["pads"]
                   if p["number"] in io and p["net"] is not None and p["net"] not in signals},
                  key=lambda x: (int(x[1]) if x[1].isdigit() else x[1], x[0]))


def pin_nets(part, mapped, pin_file):
    """{pad number: net or None}: what one part's pin map (`mapped`, a pinmap.json parts entry) puts on its pads:
    each assigned pin its net, every other I/O pin of the pin file no net. Pads not named keep theirs (supply and other
    role pins). Raises ValueError when the part carries a net on an I/O pin that no assignment names: applying the map
    would cut that net off its pin."""
    net_of = {a["pin"]: a["net"] for a in mapped["assignments"]}
    dropped = unlisted(part, pin_file, set(net_of.values()))
    if dropped:
        raise ValueError("the pin map assigns no pin to %s, which the board has on pin(s) %s: it would lose its "
                         "connection" % (", ".join(sorted({n for n, _ in dropped})),
                                         ", ".join(pin for _, pin in dropped)))
    return {n: net_of.get(n) for n in io_pins(pin_file) | set(net_of)}


def _apply_pinmap(snapshot, pinmap, pin_files):
    for ref, mapped in sorted(pinmap["parts"].items()):
        if ref not in snapshot["parts"]:
            raise ValueError("pin map: %s is not a part of the board" % ref)
        part = snapshot["parts"][ref]
        want = pin_nets(part, mapped, pin_files[ref])
        touched = set()
        for i, pad in enumerate(part["pads"]):
            if pad["number"] not in want or pad["net"] == want[pad["number"]]:
                continue
            new = want[pad["number"]]
            if new is not None and new not in snapshot["nets"]:
                raise ValueError("pin map: net %s (pin %s of %s) is not a net of the board" % (new, pad["number"], ref))
            if pad["net"] is not None:
                snapshot["nets"][pad["net"]]["pads"].remove([ref, i])
                touched.add(pad["net"])
            if new is not None:
                snapshot["nets"][new]["pads"].append([ref, i])
                touched.add(new)
            pad["net"] = new
        for net in touched:          # in the exporter's order: by reference, then pad index
            snapshot["nets"][net]["pads"].sort(key=lambda p: (p[0], p[1]))


def same_point(a, b):
    """Are two stored points the same (within SAME_TOL)?"""
    return abs(a[0] - b[0]) <= SAME_TOL and abs(a[1] - b[1]) <= SAME_TOL


def segments(points):
    """The straight pieces of a polyline: consecutive point pairs, leaving out pieces of no length."""
    return [(a, b) for a, b in zip(points, points[1:]) if not same_point(a, b)]


class _Copper:
    """Locked copper put on a snapshot (in place), each item once: a via or track equal to a locked one already there
    (same net, size, layers and place) is that one. So a decision that describes copper the snapshot already has (a
    board migrated to decision files carries both) does not double it. `origins` records, per track and via index,
    the decision item that laid or matched it first. With add=False nothing is added: every item must be found."""

    def __init__(self, snapshot, tech, add=True):
        self.s, self.tech, self.add = snapshot, tech, add
        self.origins = {"tracks": {}, "vias": {}}
        self.sites = {}             # site id -> {"via": index, "tracks": [indices]}
        self.by_net = {"tracks": {}, "vias": {}}
        for kind in ("tracks", "vias"):
            for k, item in enumerate(snapshot[kind]):
                if item["locked"]:
                    self.by_net[kind].setdefault(item["net"], []).append(k)

    def _known(self, item, what):
        """A decision's copper must belong to this board: its net (or none, as a snapshot allows), its layers."""
        if item["net"] is not None and item["net"] not in self.s["nets"]:
            raise ValueError("%s: net %s is not a net of the board" % (what, item["net"]))
        layers = item["layers"] if "layers" in item else [item["layer"]]
        if not set(layers) <= set(layer_names(self.s)):
            raise ValueError("%s: layers %s are not the board's" % (what, layers))

    def _put(self, kind, item, same, origin):
        if self.add:
            self._known(item, _named(origin))
        found = next((k for k in self.by_net[kind].get(item["net"], ()) if same(self.s[kind][k])), None)
        if found is None:
            if not self.add:
                raise ValueError("a %s of %s at %s is not on this planned snapshot"
                                 % (kind[:-1], item["net"], item.get("at") or item.get("start")))
            found = len(self.s[kind])
            self.s[kind].append(item)
            self.by_net[kind].setdefault(item["net"], []).append(found)
        self.origins[kind].setdefault(found, origin)
        return found

    def via(self, net, at, via_type, origin):
        t = self.tech["via_types"].get(via_type)
        if t is None:
            raise ValueError("%s: via type %s is not offered by technology %s"
                             % (_named(origin), via_type, self.tech.get("name")))
        v = {"net": net, "at": [r6(at[0]), r6(at[1])], "diameter": t["diameter"], "drill": t["drill"],
             "layers": list(t["layers"]), "via_type": via_type, "locked": True}
        k = self._put("vias", v, lambda w: (w["diameter"], w["drill"], list(w["layers"])) ==
                      (v["diameter"], v["drill"], v["layers"]) and same_point(w["at"], v["at"]), origin)
        if self.add:       # a board cannot tell an in-pad via from a plain one of the same size; the decision can
            self.s["vias"][k]["via_type"] = via_type
        return k

    def polyline(self, net, layer, width, points, origin):
        out = []
        for a, b in segments(points):
            t = {"net": net, "layer": layer, "width": r6(width), "start": [r6(a[0]), r6(a[1])],
                 "end": [r6(b[0]), r6(b[1])], "locked": True}
            out.append(self._put("tracks", t, lambda w: "mid" not in w and (w["layer"], w["width"]) ==
                                 (t["layer"], t["width"]) and ((same_point(w["start"], t["start"])
                                                                and same_point(w["end"], t["end"]))
                                                               or (same_point(w["start"], t["end"])
                                                                   and same_point(w["end"], t["start"]))), origin))
        return out

    def lay(self, access, preroutes):
        """Every assigned site (via and stub), then every pre-route track and via, in the files' order."""
        for site in (access or {}).get("sites", ()):
            if site["status"] != ASSIGNED:
                continue
            origin = {"from": "access", "site": site["id"]}
            if site["frame"] != "board" and site["frame"] not in self.s["parts"]:
                raise ValueError("%s: its frame %s is not a part of the board" % (_named(origin), site["frame"]))
            at, stub = site_on_board(self.s, site)
            self.sites[site["id"]] = {
                "via": None if is_lane(site) else self.via(site["net"], at, site["via_type"], origin),
                "tracks": self.polyline(site["net"], site["stub"]["layer"], site["stub"]["width"], stub, origin)
                if stub else []}
        for n, t in enumerate((preroutes or {}).get("tracks", ())):
            self.polyline(t["net"], t["layer"], t["width"], t["points"],
                          {"from": "preroutes", "route": t["intent"], "polyline": n})
        for v in (preroutes or {}).get("vias", ()):
            self.via(v["net"], v["at"], v["via_type"], {"from": "preroutes", "route": v["intent"]})
        return self


def _named(origin):
    """A decision item in words, for an error."""
    if origin["from"] == "access":
        return "access site %s" % origin["site"]
    return "pre-route of %s" % (origin["route"] or "no route")


def _same_area(a, b):
    """Two board-drawn areas are one when all but their names agree (an area the board already has, under the name
    KiCad gave it, is not drawn twice)."""
    rest = lambda z: {k: v for k, v in z.items() if k not in ("name", "polygon")}  # noqa: E731
    return rest(a) == rest(b) and same_polygon(canonical(a["polygon"]), canonical(b["polygon"]))


def _plane_nets(snapshot):
    """Each plane layer's plane_net from the copper zones on it (a layer with no zone yet keeps the net its intent
    gave it, `annotate`), and plane_nets from those."""
    for layer in snapshot["layers"]:
        if layer["role"] != PLANE_ROLE:
            continue
        on = sorted({z["net"] for z in snapshot["copper_zones"] if layer["name"] in z["layers"] and z["net"]})
        if len(on) > 1:
            raise ValueError("plane layer %s would carry zones of %d nets %s: a plane has one"
                             % (layer["name"], len(on), on))
        if on:
            layer["plane_net"] = on[0]
    snapshot["plane_nets"] = sorted({l["plane_net"] for l in snapshot["layers"] if l["plane_net"]})


def planned(snapshot, pinmap=None, pin_files=None, placement=None, faces=None, access=None, preroutes=None,
            technology=None):
    """The planned board: a new snapshot with the decisions taken so far applied, in this order.

    1. pinmap (pinmap.json): each mapped part's assigned pins carry their nets, its other I/O pins none (pin_nets);
       nets[...]["pads"] follow. pin_files: {ref: loaded pin file}; None loads each from the pin map's pin_file.
    2. placement (placement.json) and faces ({ref: face}), as apply_placement.
    3. access (access.json): every `assigned` site as a locked via (none for a lane) and its stub as locked tracks
       (site_on_board, on the placed parts). `reserved` sites are promises, not copper: they are not laid.
    4. preroutes (preroutes.json): every track and via as locked copper; its keep-outs appended to `keepouts` (rule
       areas drawn on the board); its zones of stage plane (PLANNED_STAGES) appended to `copper_zones`
       (clearance absent: the technology's plane_clearance), and the plane layers' nets follow them.
    Copper the snapshot already has (same net, size, layers and place, locked) is not laid twice (_Copper).

    `unrouted` is KiCad's count on the board the snapshot was exported from. Once a decision is applied it no longer
    describes this board and cannot be counted without KiCad, so it becomes null ("not counted").

    technology: the resolved technology (default: resolved from the snapshot). Raises ValueError for a decision that
    does not apply to this snapshot (a pin map that would cut a net off its pin or names an unknown net or part;
    copper on a net, layer or via type the board does not have; a site in the frame of an unknown part; two nets on
    one plane layer) and KeyError for a placement naming an unknown part."""
    out = copy.deepcopy(snapshot)
    if pinmap is not None:
        if pin_files is None:
            pin_files = {ref: load_pin_file(m["pin_file"]) for ref, m in pinmap["parts"].items()}
        _apply_pinmap(out, pinmap, pin_files)
    if placement or faces:
        _place_all(out, placement or {}, faces or {})
    if access is not None or preroutes is not None:
        if technology is None:
            from .schemas.technology import resolve
            technology = resolve(out["technology"])
        _Copper(out, technology).lay(access, preroutes)
        areas = [("keepouts", {"name": k["name"], "layers": list(k["layers"]),
                               "polygon": [list(p) for p in k["polygon"]], "forbids": list(k["forbids"]),
                               "part": None, "local": None})
                 for k in (preroutes or {}).get("keepouts", ())]
        areas += [("copper_zones", {"name": z["name"], "net": z["net"], "layers": list(z["layers"]),
                                    "polygon": [list(p) for p in z["polygon"]], "priority": z["priority"],
                                    "clearance": z.get("clearance", technology["rules"]["plane_clearance"]),
                                    "pad_connection": z["pad_connection"], "part": None, "local": None})
                  for z in (preroutes or {}).get("zones", ()) if z["stage"] in PLANNED_STAGES]
        for kind, area in areas:
            if not any(_same_area(area, a) for a in out[kind]):
                out[kind].append(area)
        _plane_nets(out)
    if any(d is not None for d in (pinmap, placement, faces, access, preroutes)):
        out["unrouted"] = None
    return out


def origins(planned_snapshot, access=None, preroutes=None, technology=None):
    """Which copper of a planned snapshot each decision item is, both ways:
    - "tracks", "vias": one entry per item of the snapshot: {"from": "access", "site": id}, {"from": "preroutes",
      "route": intent, "polyline": n} (a track) or {"from": "preroutes", "route": intent} (a via) for copper a
      decision laid (or matched: the first decision item that describes it is named), else {"from": "snapshot",
      "index": k} (k: its index, the same as in the snapshot planned from, since planned() only appends);
    - "sites": {site id: {"via": index (None for a lane), "tracks": [indices of its stub]}} for every assigned
      site.
    access, preroutes: the decisions it was planned with (or some of them); every item of theirs must be on it."""
    tech = technology
    if tech is None:
        from .schemas.technology import resolve
        tech = resolve(planned_snapshot["technology"])
    laid = _Copper(planned_snapshot, tech, add=False).lay(access, preroutes)
    out = {kind: [laid.origins[kind].get(k, {"from": "snapshot", "index": k})
                  for k in range(len(planned_snapshot[kind]))] for kind in ("tracks", "vias")}
    out["sites"] = laid.sites
    return out


def load(path, validate=True):
    """Read a snapshot. validate: check it against the schema and the frame (needs the package environment)."""
    with open(path) as f:
        snap = json.load(f)
    if validate:
        from .schemas import validate_snapshot
        validate_snapshot(snap)
    return snap


def save(snapshot, path):
    with open(path, "w") as f:
        json.dump(snapshot, f, indent=1)
        f.write("\n")


def annotate(snapshot, intent):
    """Fill what only the board's intent knows (board.toml, already loaded): each part's island, which parts are
    fixed and why, and the net of each plane layer that has no zone yet (its `pour` of stage plane: the zone itself
    comes with the pre-routes, but every step before them must already know that the net needs no routing between
    its pads; without it placement counted the ground net as wire). Returns a new snapshot."""
    out = copy.deepcopy(snapshot)
    island_of = {ref: name for name, isl in intent.get("islands", {}).items() for ref in isl["parts"]}
    fixed = {ref: pos["kind"] for ref, pos in intent.get("positions", {}).items()}
    for ref, p in out["parts"].items():
        p["island"] = island_of.get(ref)
        if ref in fixed:
            p["fixed"], p["fixed_reason"] = True, fixed[ref]
    out["intent"] = intent.get("name")
    pours = {layer: r["net"] for r in intent.get("routes", []) if r["kind"] == "pour" and r["stage"] == PLANE_STAGE
             for layer in r["layers"]}
    for layer in out["layers"]:
        zoned = any(layer["name"] in z["layers"] and z["net"] for z in out["copper_zones"])
        if layer["role"] == PLANE_ROLE and not zoned:
            layer["plane_net"] = pours.get(layer["name"])
    out["plane_nets"] = sorted({l["plane_net"] for l in out["layers"] if l["plane_net"]})
    return out


def export(board, out, technology, intent=None, source=None):
    """Board -> snapshot: runs the exporter in KiCad's Python, then (in this Python) annotates from board.toml and
    validates. technology: 'base[,option...]'. source: what to record as the board (default: its path)."""
    raw = pathlib.Path(str(out) + ".raw")
    cmd = [KICAD_PYTHON, str(PACKAGE_ROOT / "pcbweave/kicad/export.py"), str(board), str(raw), "--technology", technology]
    if source:
        cmd += ["--source", source]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode or not raw.exists():
        raise RuntimeError("export failed:\n" + r.stdout[-2000:] + r.stderr[-3000:])
    snap = load(raw, validate=False)
    raw.unlink()
    if intent:
        from .schemas import load_board
        snap = annotate(snap, load_board(intent))
    from .schemas import validate_snapshot
    validate_snapshot(snap)
    save(snap, out)
    return snap


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m pcbweave.snapshot")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="KiCad board -> snapshot.json")
    e.add_argument("board"); e.add_argument("-o", "--out", required=True)
    e.add_argument("--technology", required=True, help="base[,option...], files in pcbweave/tech")
    e.add_argument("--intent", help="board.toml: islands and fixed parts")
    e.add_argument("--source", help="what to record as the board (default: the path given)")
    v = sub.add_parser("validate", help="check a snapshot against its schema and frame")
    v.add_argument("path")
    a = ap.parse_args(argv)
    if a.cmd == "export":
        s = export(a.board, a.out, a.technology, a.intent, a.source)
        print("wrote", a.out, len(s["parts"]), "parts,", len(s["nets"]), "nets,", len(s["tracks"]), "tracks,",
              len(s["vias"]), "vias")
    else:
        load(a.path)
        print("valid:", a.path)


if __name__ == "__main__":
    sys.exit(main())

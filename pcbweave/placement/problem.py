"""A snapshot and its decision files as a placer problem (docs/CONTRACTS.md section 10).

The placer sees each part as a box (its courtyard's bounding box) with pads, at the four quarter turns, on one face.
Everything a part may not cover becomes an obstacle on a face; the via sites held for pins (access.json `reserved`)
become reserved discs; prices.json becomes the placer's congestion prices, under courtyards and along each net's
expected wire. A board.toml row whose parts all move becomes one block (rows.py).

A zone problem (one zones.json zone) moves only the free parts of the zone's islands, on the zone's face, inside the
zone's polygon; every other part stands where the snapshot has it and is fixed (its courtyard is an obstacle).

Locked copper (pre-routes, assigned via sites and their stubs) is an obstacle, except copper joined to a pad of a
part that moves: it was laid for where that part stood, and the pre-route step lays it again after placement.

An area a part owns (its footprint's keep-outs, board.toml [[keepouts]], its escape band) is an obstacle where the
part stands when the part is fixed; a free part carries it (the placer `reserved_boxes`), so it follows the part.

A fixed part is an obstacle by what it puts on each face: on its own face its courtyard; on the other face its copper
and its holes there, pad by pad (a connector with board screws is its body above and two holes below; what the
screw heads take is a [[keepouts]] entry). A footprint that draws no courtyard (snapshot `courtyard_source` "body":
slots, a feature of the board) is its pads on both faces: the box of its drawing is not room. Such a part cannot be
placed: it must be fixed. (On the first board the solenoid slots, copper on the lower face only, closed 13 x 6 mm of
both faces beside the driver, and the main connector's courtyard closed 244 mm2 of the lower face, where the hand
layout stands parts; found by scoring the hand positions with the placer's own rules.)
"""
from __future__ import annotations

import numpy as np

from . import rows as R
from .. import snapshot as S
from ..geometry.primitives import points_polygon, points_segment
from ..preroute.derive import stub_local
from ..schemas import technology as T
from pcbweave.placer.geometry import ROTS
from pcbweave.placer.problem import SCHEMA, validate

ISLAND_LEVEL = "island"             # the placer's group level for board.toml islands (CONTRACTS section 10)
# energy per (price x mm^2) of courtyard on a priced cell: with 1, a part of 1 mm^2 on a cell priced 1 costs as much
# as 1 mm of airwire (chosen, to be tuned by campaigns, for example by Bayesian tuning of the constants)
PRICE_WEIGHT = 1.0
# energy per (price x mm) of a net's expected wire on priced cells: a price is extra mm of route per mm (CONTRACTS
# prices.json), so 1 reads it in the energy's own unit, mm of airwire
WIRE_PRICE_WEIGHT = 1.0
FACE_OF_LAYER = {S.FRONT_COPPER: "F", S.BACK_COPPER: "B"}
LAYER_OF_FACE = {"F": S.FRONT_COPPER, "B": S.BACK_COPPER}
FOOTPRINTS = "footprints"           # what a keep-out forbids when parts may not stand on it (snapshot `forbids`)
# mm: the step of the candidate points when looking for a zone's centre (park; chosen: the first board's placement
# grid, [placement] grid; the centre found is within half a step of the deepest point, finer only costs time)
CENTRE_STEP = 0.25
POINT_KEY_DECIMALS = 4              # copper ends closer than 0.1 µm are the same point (far below any feature)
QUARTER = 90.0


def _box(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def _rounded(v):
    return [round(x, S.DECIMALS) + 0.0 for x in v]


def no_courtyard(part):
    """The footprint draws no courtyard: the snapshot's box is the extent of its drawing (CONTRACTS section 3)."""
    return part["courtyard_source"] != S.COURTYARD_DRAWN


def pad_faces(pad):
    """The faces a pad takes: those it has copper on, and both for a hole."""
    return [f for f in "FB" if LAYER_OF_FACE[f] in pad["layers"] or pad["drill"]]


def other_face_pads(part):
    """Indices of the pads with copper on the face opposite to the part's: plated holes, and surface pads the
    footprint puts on the other face (`other_face`)."""
    return [k for k, q in enumerate(part["pads"]) if (q["kind"] == "pth" and q["layers"]) or q["other_face"]]


def part_geom(part, face, rotations=ROTS, room=()):
    """The placer's geom for a part on `face`: per quarter turn, the box of its courtyard and of `room` (more points
    in its library frame that it needs free: stub_room) and the pad centres relative to the footprint origin, and
    the box of its copper on the other face (if any)."""
    other = other_face_pads(part)
    geom = {}
    for rot in rotations:
        put = lambda p: S.local_to_board(p, 0.0, 0.0, rot, face)  # noqa: E731
        g = {"box": _rounded(_box([put(p) for p in list(part["courtyard"]) + list(room)])),
             "pads": [list(put(q["at"])) for q in part["pads"]]}
        if other:
            g["copper_other_face"] = _rounded(_box([put(p) for k in other for p in part["pads"][k]["outline"]]))
        geom[rot] = g
    return geom


def stub_room(snapshot, board, tech):
    """{ref: points in the part's library frame}: the room each board.toml stub takes out of its part, the stub's
    copper and its net's clearance round it. A part is placed with its stubs: its box holds them, so they lie on the
    zone's ground, clear of the board's edge and of other parts. (Without it a driver chip on the first board stood with a
    pin row 1 mm from the edge, its supply stub could not be laid and the net stayed open in every run.)"""
    out = {}
    for r in board.get("routes", []):
        if r["kind"] != "stub":
            continue
        ref, number = r["pad"].rsplit(".", 1)
        part = snapshot["parts"][ref]
        for i in S.pads_numbered(part, number):
            local = stub_local(part, i, r["length"])
            if local is None:
                continue
            _, (ex, ey), _ = local
            grow = r["width"] / 2.0 + net_clearance(tech, snapshot, part["pads"][i]["net"])
            out.setdefault(ref, []).extend([(ex - grow, ey - grow), (ex + grow, ey + grow)])
    return out


def via_faces(tech, via_type):
    """The faces whose outer copper a via type reaches."""
    top, bottom = tech["via_types"][via_type]["layers"]
    return [FACE_OF_LAYER[l] for l in (top, bottom) if l in FACE_OF_LAYER]


def net_clearance(tech, snapshot, net):
    """The planning clearance of a net's class (with the router's slack); for no net (a site whose signal is not
    chosen yet) the largest of any class."""
    floor, slack = tech["rules"]["min_clearance"], tech["rules"]["router_slack"]
    if net is None:
        return max([floor] + [c["clearance"] for c in tech["classes"].values()]) + slack
    return max(floor, tech["classes"][snapshot["nets"][net]["class"]]["clearance"]) + slack


def site_discs(tech, snapshot, site):
    """A reserved site's discs, in its own frame: its copper (the via's pad, or a lane's stub) grown by its net's
    clearance (CONTRACTS section 10, pcbweave.snapshot.site_discs)."""
    return S.site_discs(tech, site, net_clearance(tech, snapshot, site["net"]))


def site_owner(site):
    """The part a site serves, whose own courtyard may cover it: its frame part, else the one part its pads are on."""
    if site["frame"] != "board":
        return site["frame"]
    parts = {ref for ref, _ in site["serves"]}
    return parts.pop() if len(parts) == 1 else None


class _Joins:
    """Union-find over locked copper items that share an end on one net."""

    def __init__(self):
        self.parent = {}

    def find(self, a):
        self.parent.setdefault(a, a)
        while self.parent[a] != a:
            self.parent[a] = self.parent[self.parent[a]]
            a = self.parent[a]
        return a

    def join(self, a, b):
        self.parent[self.find(a)] = self.find(b)


def locked_items(snapshot, tech, access, preroutes):
    """Every piece of locked copper the placement must respect, as (kind, net, faces, shape, touches):
    kind 'track' (shape: a, b, half width) or 'via' (shape: centre, radius); touches: the pads it is known to serve.
    Assigned sites give a via and their stub; reserved sites are not copper (they are reservations)."""
    items = []
    for t in (preroutes or {}).get("tracks", []):
        faces = [FACE_OF_LAYER[t["layer"]]] if t["layer"] in FACE_OF_LAYER else []
        for a, b in zip(t["points"], t["points"][1:]):
            items.append(("track", t["net"], faces, (a, b, t["width"] / 2.0), []))
    for v in (preroutes or {}).get("vias", []):
        d = tech["via_types"][v["via_type"]]["diameter"]
        items.append(("via", v["net"], via_faces(tech, v["via_type"]), (v["at"], d / 2.0), []))
    for site in (access or {}).get("sites", []):
        if site["status"] != "assigned":
            continue
        at, stub = S.site_on_board(snapshot, site)
        serves = [tuple(p) for p in site["serves"]]
        if not S.is_lane(site):
            d = tech["via_types"][site["via_type"]]["diameter"]
            items.append(("via", site["net"], via_faces(tech, site["via_type"]), (at, d / 2.0), serves))
        if stub:
            faces = [FACE_OF_LAYER[site["stub"]["layer"]]] if site["stub"]["layer"] in FACE_OF_LAYER else []
            for a, b in zip(stub, stub[1:]):
                items.append(("track", site["net"], faces, (a, b, site["stub"]["width"] / 2.0), serves))
    return items


def _ends(item):
    kind, _, _, shape, _ = item
    return [shape[0], shape[1]] if kind == "track" else [shape[0]]


def stale_copper(snapshot, items, moving):
    """Indices of locked items joined (end to end, on their net) to a pad of a moving part."""
    key = lambda net, p: (net, round(p[0], POINT_KEY_DECIMALS), round(p[1], POINT_KEY_DECIMALS))  # noqa: E731
    joins = _Joins()
    for k, it in enumerate(items):
        for p in _ends(it):
            joins.join(("item", k), key(it[1], p))
    pads = [(ref, i, S.pad_outline(snapshot["parts"][ref], q), q["net"]) for ref in moving
            for i, q in enumerate(snapshot["parts"][ref]["pads"]) if q["net"]]
    hit = set()
    for k, it in enumerate(items):
        if any(ref in moving for ref, _ in it[4]):
            hit.add(joins.find(("item", k)))
            continue
        for p in _ends(it):
            if any(net == it[1] and S.inside(p, poly) for _, _, poly, net in pads):
                hit.add(joins.find(("item", k)))
                break
    return {k for k in range(len(items)) if joins.find(("item", k)) in hit}


def find_zone(zones, zone):
    """The zones.json zone of this name (None for no name)."""
    if zone is None:
        return None
    if zones is None:
        raise ValueError("zone %r is named but no zones.json is given" % zone)
    for z in zones["zones"]:
        if z["name"] == zone:
            return z
    raise ValueError("zones.json has no zone %r (it has %s)" % (zone, ", ".join(z["name"] for z in zones["zones"])))


def island_faces(zones):
    """{island: face} from zones.json (the floor plan decides each island's face)."""
    return {isl: z["face"] for z in (zones or {}).get("zones", []) for isl in z["islands"]}


def owned_areas(snapshot, board):
    """Every area that belongs to a part and that other parts' courtyards may not cover, as (part, corners in the
    part's library frame, faces relative to the part: 'own' or 'other'):
    (1) snapshot keep-outs a footprint carries that forbid `footprints`; (3) board.toml [[keepouts]] that forbid
    `footprints` (boxes relative to the part's origin as it stands now); (6) [placement] escape bands (room round the
    part's courtyard, on its own face)."""
    parts = snapshot["parts"]
    out = []

    def relative(ref, faces):
        return sorted({"own" if f == parts[ref]["face"] else "other" for f in faces})

    def local(ref, box):
        p = parts[ref]
        x0, y0, x1, y1 = box
        return [S.to_local(p, (p["x"] + x, p["y"] + y)) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]

    for z in snapshot["keepouts"]:
        if z["part"] is not None and FOOTPRINTS in z["forbids"]:
            faces = [f for f in "FB" if LAYER_OF_FACE[f] in z["layers"]]
            if faces:
                out.append((z["part"], [list(q) for q in z["local"]], relative(z["part"], faces)))
    for k in board.get("keepouts", []):
        if FOOTPRINTS in k["forbids"]:
            out.append((k["part"], local(k["part"], k["box"]), relative(k["part"], k["faces"])))
    for band in board["placement"].get("escape_band", []):
        p = parts[band["part"]]
        x0, y0, x1, y1 = _box(S.courtyard(p))
        sx0, sy0, sx1, sy1 = band["sides"]
        grown = [x0 - sx0 - p["x"], y0 - sy0 - p["y"], x1 + sx1 - p["x"], y1 + sy1 - p["y"]]
        out.append((band["part"], local(band["part"], grown), ["own"]))
    return out


def _obstacles(snapshot, board, items, skip, carriers):
    """The obstacles per face, and what free parts carry: {ref: [(corners in its library frame, relative faces)]}.
    A part's own area (owned_areas) is an obstacle where its part stands when the part is fixed; a free part carries
    it, so it moves, turns and changes face with the part (CONTRACTS section 2) and never blocks the part itself."""
    obs = {f: {"circles": [], "rects": [], "capsules": []} for f in "FB"}
    carried = {}
    for z in snapshot["keepouts"]:                         # (1) rule areas drawn on the board
        if z["part"] is None and FOOTPRINTS in z["forbids"]:
            for f in "FB":
                if LAYER_OF_FACE[f] in z["layers"]:
                    obs[f]["rects"].append(_rounded(_box(z["polygon"])))
    for c in snapshot["cutouts"]:                          # (2) holes in the board
        for f in "FB":
            obs[f]["rects"].append(_rounded(_box(c)))
    for ref, corners, rel in owned_areas(snapshot, board):  # (1), (3), (6) areas a part owns
        if ref in carriers:
            carried.setdefault(ref, []).append((corners, rel))
            continue
        p = snapshot["parts"][ref]
        box = _rounded(_box([S.to_board(p, q) for q in corners]))
        for f in rel:
            obs[p["face"] if f == "own" else S.other_face(p["face"])]["rects"].append(box)
    for ref, p in snapshot["parts"].items():               # (4) a fixed part, where it has no courtyard: its pads
        if ref not in carriers:                            # (where it has one: its box, the placer's own)
            own = () if no_courtyard(p) else (p["face"],)
            for q in p["pads"]:
                for f in pad_faces(q):
                    if f not in own:
                        obs[f]["rects"].append(_rounded(_box(S.pad_outline(p, q))))
    grow = board["placement"]["preroute_clearance"]       # (5) locked copper
    for n, (kind, _, faces, shape, _) in enumerate(items):
        if n in skip:
            continue
        for f in faces:
            if kind == "track":
                (ax, ay), (bx, by), half = shape
                obs[f]["capsules"].append(_rounded([ax, ay, bx, by, half + grow]))
            else:
                (x, y), r = shape
                obs[f]["circles"].append(_rounded([x, y, r + grow]))
    return obs, carried


def carried_boxes(areas, face):
    """The placer's reserved_boxes for a free part on `face`: per quarter turn, {face: [[dx0, dy0, dx1, dy1]]}."""
    out = {}
    for rot in ROTS:
        boxes = {"F": [], "B": []}
        for corners, rel in areas:
            box = _rounded(_box([S.local_to_board(q, 0.0, 0.0, rot, face) for q in corners]))
            for f in rel:
                boxes[face if f == "own" else S.other_face(face)].append(box)
        out[rot] = boxes
    return out


def _spring(snapshot, serve, plane):
    """board.toml [[serves]] as a placer spring: the part's pad on the pin's net held at the pin."""
    ref, number = serve["pin"].rsplit(".", 1)
    held = snapshot["parts"][serve["part"]]
    pins = S.pads_numbered(snapshot["parts"][ref], number)
    pin = pins[0]
    net = snapshot["parts"][ref]["pads"][pin]["net"]
    on_net = [k for k, q in enumerate(held["pads"]) if q["net"] == net]
    signal = [k for k, q in enumerate(held["pads"]) if q["net"] and q["net"] not in plane]
    pad = (on_net or signal or [0])[0]
    return [serve["part"], pad, ref, pin]


def _link_spring(snapshot, link):
    """A board.toml link (route of kind "link") as a placer spring: a link is a short run from one part's pad of
    the net into the other's, so the part it runs to is held at the pad it comes from. (Without it the first board's
    test resistor stood 18 mm from its pin, and its link walled in a side of the chip.)"""
    on_net = lambda ref: next(k for k, q in enumerate(snapshot["parts"][ref]["pads"])  # noqa: E731
                              if q["net"] == link["net"])
    return [link["to"], on_net(link["to"]), link["from"], on_net(link["from"])]


def build(snapshot, board, zones=None, access=None, preroutes=None, prices=None, zone=None, name=None,
          row_orders=None):
    """The placer problem, and what it decided: {"problem", "free": [refs], "faces": {ref: face} for parts that
    change face, "stale_copper": number of locked items left out because they join a moving part, "blocks": {block
    ref: rows.build info} for the rows placed as blocks, "rows_not_formed": [names of rows only some of whose parts
    move]}.

    board: the loaded board.toml (its [placement], [[keepouts]], [[serves]], [[separation]], [[rows]] and
    the links among its [[routes]] are read).
    zone: a zones.json zone name: only that zone's islands move, inside its polygon.
    row_orders: {row: order} of the members along a block (default board.toml's)."""
    tech = T.resolve(snapshot["technology"])
    pl = board["placement"]
    faces_by_island = island_faces(zones)
    the_zone = find_zone(zones, zone)
    parts = snapshot["parts"]

    def moves(ref):
        p = parts[ref]
        if p["fixed"]:
            return False
        return the_zone is None or p["island"] in the_zone["islands"]

    free = sorted(r for r in parts if moves(r))
    if not free:
        raise ValueError("nothing to place: %s has no free part" % ("zone %r" % zone if zone else "the board"))
    new_face = {r: faces_by_island.get(parts[r]["island"], parts[r]["face"]) for r in free}
    face_of = lambda r: new_face.get(r, parts[r]["face"])  # noqa: E731
    turned = sorted(r for r in free if parts[r]["rotation"] % QUARTER)
    if turned:
        raise ValueError("free parts must stand at a quarter turn for the placer: %s" % ", ".join(turned))
    items = locked_items(snapshot, tech, access, preroutes)
    skip = stale_copper(snapshot, items, set(free))
    plane = set(snapshot["plane_nets"])
    edge = pl["zone_margin"] if the_zone else pl["edge_margin"]
    stubs = stub_room(snapshot, board, tech)
    out = {}
    for ref, p in parts.items():
        f = face_of(ref)
        quarter = p["rotation"] % QUARTER == 0
        rot = int(p["rotation"]) % 360 if quarter else 0
        if quarter:
            geom = part_geom(p, f, room=stubs.get(ref, ()) if ref in new_face else ())
        else:       # a fixed part at another angle: its true shape under every key (it never turns)
            g = part_geom(p, f, (p["rotation"],))[p["rotation"]]
            geom = {r: g for r in ROTS}
        fixed = ref not in new_face
        both = not fixed and bool(p["through_hole"] or other_face_pads(p))     # a fixed part: _obstacles (4)
        if no_courtyard(p):     # no box of its own: a point on its first pad, inside that pad's obstacle
            if not fixed:
                raise ValueError("%s has no courtyard: it cannot be placed (fix it in board.toml [positions])" % ref)
            f = (pad_faces(p["pads"][0]) if p["pads"] else [f])[0]
            for g in geom.values():
                g["box"] = (g["pads"][0] if g["pads"] else [0.0, 0.0]) * 2
        if fixed:
            for g in geom.values():
                g.pop("copper_other_face", None)
        out[ref] = {"side": f, "x": p["x"], "y": p["y"], "rot": rot, "fixed": fixed,
                    "both_faces": both, "edge_margin": edge,
                    "groups": {ISLAND_LEVEL: p["island"]} if p["island"] else {},
                    "pad_numbers": [q["number"] for q in p["pads"]], "pad_nets": [q["net"] for q in p["pads"]],
                    "geom": {str(r): g for r, g in geom.items()}}
    obstacles, carried = _obstacles(snapshot, board, items, skip, set(new_face))
    for ref, areas in carried.items():
        for rot, boxes in carried_boxes(areas, face_of(ref)).items():
            out[ref]["geom"][str(rot)]["reserved_boxes"] = boxes
    reserved = {"F": [], "B": []}
    for site in (access or {}).get("sites", []):
        if site["status"] != "reserved":
            continue
        discs = site_discs(tech, snapshot, site)
        faces = S.site_faces(tech, site)
        owner = site_owner(site)
        if site["frame"] in new_face:          # follows a moving part: the part carries it, turned with it
            for rot in ROTS:
                g = out[site["frame"]]["geom"][str(rot)].setdefault("reserved", {"F": [], "B": []})
                for at, r in discs:
                    dx, dy = S.local_to_board(at, 0.0, 0.0, rot, face_of(site["frame"]))
                    for f in faces:
                        g[f].append([dx, dy, r])
            continue
        put = S.site_put(snapshot, site)
        for at, r in discs:
            x, y = put(at)
            for f in faces:
                reserved[f].append([x, y, r] + ([owner] if owner in parts else []))
    outline = the_zone["polygon"] if the_zone else snapshot["outline"]
    separation = [{"level": ISLAND_LEVEL, "dirty": d, "fragile": list(s["fragile"]), "range": s["range"]}
                  for s in board.get("separation", []) for d in s["dirty"]]
    moving_islands = {parts[r]["island"] for r in free} - {None}
    rules = {"spring_weight": pl["spring_weight"], "price_weight": PRICE_WEIGHT, "wire_price_weight": WIRE_PRICE_WEIGHT,
             # group cohesion (bands, island springs, the score's cohesion) compares islands that move: one alone has
             # nothing to compare with
             "group_levels": [ISLAND_LEVEL] if len(moving_islands) > 1 else [],
             "net_weights": [{"touching": list(pl["external_parts"]), "factor": pl["external_net_weight"]}],
             "separation": separation}
    prob = {"schema": SCHEMA, "name": name or snapshot["source"]["board"] + (":" + zone if zone else ""),
            "grid": pl["grid"], "gap": pl["gap"], "outline": [list(q) for q in outline],
            "obstacles": obstacles,
            "parts": out, "nets": {n: [list(q) for q in v["pads"]] for n, v in snapshot["nets"].items()},
            "plane_nets": list(snapshot["plane_nets"]),
            "springs": [_spring(snapshot, s, plane) for s in board.get("serves", [])] +
                       [_link_spring(snapshot, r) for r in board.get("routes", []) if r["kind"] == "link"],
            "rules": rules}
    if reserved["F"] or reserved["B"]:
        prob["reserved"] = reserved
    if prices is not None:
        prob["prices"] = placer_prices(prices)
    blocks, not_formed = R.blockify(prob, board.get("rows", []), set(new_face), row_orders or {})
    validate(prob)
    changed = {r: new_face[r] for r in free if new_face[r] != parts[r]["face"]}
    return {"problem": prob, "free": free, "faces": changed, "stale_copper": len(skip), "blocks": blocks,
            "rows_not_formed": not_formed}


def start_at(prob, built, placement):
    """Put the problem's free parts (and blocks) where `placement` ({ref: [x, y, rotation]} of members) has them: a
    warm start. A block stands where its members do in the order it was built with."""
    for ref, (x, y, rot) in placement.items():
        if ref in prob["parts"]:
            prob["parts"][ref].update(x=x, y=y, rot=rot)
    for ref, info in built["blocks"].items():
        x, y = R.block_at(info, placement)
        prob["parts"][ref].update(x=x, y=y)


def placer_prices(prices):
    """prices.json as the placer's prices: its outer layers' `price` under the courtyards of each face, and on the
    wires the cheapest of the layers it prices, in each cell (a route takes the cheapest layer through a cell)."""
    out = {"origin": list(prices["origin"]), "cell": prices["cell"], "shape": list(prices["shape"])}
    for f, layer in LAYER_OF_FACE.items():
        if layer in prices["layers"]:
            out[f] = prices["layers"][layer]["price"]
    if prices["layers"]:
        cheapest = np.min([np.array(v["price"], dtype=float) for v in prices["layers"].values()], axis=0)
        out["wires"] = cheapest.round(S.DECIMALS).tolist()
    return out


def zone_centre(polygon, step=CENTRE_STEP):
    """A zone's centre, inside it even when it is not convex: of the points (on a grid of `step`) deepest inside it
    (within one step of the deepest), the one nearest the middle of its bounding box."""
    xs = [p[0] for p in polygon]
    ys = [p[1] for p in polygon]
    gx, gy = np.meshgrid(np.arange(min(xs), max(xs) + step, step), np.arange(min(ys), max(ys) + step, step))
    inside = points_polygon(gx, gy, polygon) == 0.0
    if not inside.any():
        raise ValueError("a zone polygon holds no point of a %g mm grid" % step)
    depth = np.where(inside, _edge_distance(gx, gy, polygon), -1.0)
    deep = depth >= depth.max() - step
    off = np.where(deep, np.hypot(gx - (min(xs) + max(xs)) / 2.0, gy - (min(ys) + max(ys)) / 2.0), np.inf)
    k = np.unravel_index(int(off.argmin()), off.shape)
    return float(gx[k]), float(gy[k])


def _edge_distance(px, py, polygon):
    best = np.full(np.shape(px), np.inf)
    ax, ay = polygon[-1]
    for bx, by in polygon:
        np.minimum(best, points_segment(px, py, ax, ay, bx, by), out=best)
        ax, ay = bx, by
    return best


def park(snapshot, zones, names):
    """The snapshot with the free parts of the zones named (not placed yet) standing at their zone's centre, on its
    face: where their wiring will come from, and out of every other zone. Where the snapshot had them (an earlier
    floor plan) they would block other zones' ground and fill their congestion cells."""
    placement, faces = {}, {}
    for name in names:
        z = find_zone(zones, name)
        cx, cy = zone_centre(z["polygon"])
        for ref, p in snapshot["parts"].items():
            if p["fixed"] or p["island"] not in z["islands"]:
                continue
            rot = p["rotation"]
            x0, y0, x1, y1 = _box([S.local_to_board(q, 0.0, 0.0, rot, z["face"]) for q in p["courtyard"]])
            placement[ref] = [cx - (x0 + x1) / 2.0, cy - (y0 + y1) / 2.0, rot]
            faces[ref] = z["face"]
    return S.apply_placement(snapshot, placement, faces)


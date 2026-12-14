"""Fan-out templates: where a package's pins can put their escape vias, worked out from the package's pads and the
technology alone (schema pcbweave-fanout/1, docs/CONTRACTS.md section 6).

A pin on the far side of a fine-pitch package (an MCU on the lower face, under a populated upper face) must "change
face": a short track (the stub) from its pad to a via just outside the pad rows. At 0.5 mm pitch two neighbouring
vias cannot stand side by side, so the vias are staggered in rings. This module lays a lattice of candidate via
sites around the package, gives each pin its options (a via at one of the sites near it, or a straight lane out on
its own layer for a pin that stays on its face) and lists every pair of sites or options that cannot both be used.

Everything is in the footprint's LIBRARY frame (the pads' `at`), so the template is drawn once per footprint and
technology and put on the board with the part (pcbweave.snapshot.to_board).

How the lattice is built, per side of the package (all spacings from the technology, see `Spacing`):
- ring 0 lies one via-to-copper spacing beyond the pads' outer ends;
- the next rings are spaced so that two vias one pin pitch apart along the side, in neighbouring rings, keep the
  via-to-via spacing (the classic staggered "dog-bone" fan-out);
- along the side, sites lie every half pitch (in front of each pin and between pins), and the lattice runs on past
  the last pin into the corners;
- a site that would come too close to any pad is dropped.

A pin's via options are the sites of its side within MAX_ALONG_PITCHES pitches along the side; its stub goes
straight to a site in front of it, or out of the pad's end and diagonally to a site beside it (or, where the
diagonal passes too near a neighbour's pad, straight out to the site's ring and then sideways). Its own-layer
option is a lane straight out, as far as the outermost ring plus one via-to-track spacing: that is the stretch the
vias of other pins could block. Its `stops` are where it may end instead, past each ring by the same spacing: a part
standing in front of the pin closer than the outermost ring leaves room for a shorter lane only (and the rings it
covers can hold no via either). A pin facing an inner pad (the exposed pad) has one more option, a join: a stub
straight in, under the package, ending inside that pad (its round end wholly on the pad, `joins` naming it). It
serves only a pin of the inner pad's own net (a ground pin beside a grounded exposed pad: the pad's vias are then
its way to the plane), which the planner decides; the template only says that it fits.

Conflicts (pairs that cannot both be used): two sites closer than the via-to-via spacing; a site and another pin's
stub, lane or join passing closer than the via-to-track spacing; two stubs, lanes or joins of different pins closer
than the track-to-track spacing.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .. import snapshot as S
from ..geometry.items import pad_core
from ..geometry.kernel import GEOM_EPS
from ..geometry.primitives import core_distance, point_segment, segment_segment
from ..schemas.technology import resolve

SCHEMA = "pcbweave-fanout/1"
# rings of via sites around the package (chosen: three staggered rings give every pin of a 0.5 mm pitch side a via
# even when all its neighbours need one too; to be tuned)
RINGS = 3
# along a side, sites lie every pitch / ALONG_DIVISIONS (chosen: 2, a site in front of every pin and one between
# every two pins)
ALONG_DIVISIONS = 2
# a pin may use sites up to this many pitches to either side of it along its side (chosen: 1, a site in front of
# the pin, of a neighbour, or between them, so a run of face-changing pins can fan out diagonally; on the first board
# a reach of 2 found the same optimum with a model twice the size; to be tuned)
MAX_ALONG_PITCHES = 1


@dataclass(frozen=True)
class Spacing:
    """Centre-to-edge and centre-to-centre spacings, from the technology's rules and one net class."""
    via_type: str
    via_radius: float
    hole_radius: float
    width: float            # stub and lane width: the class's track width
    via_copper: float       # via centre to another net's copper edge
    via_via: float          # via centre to via centre
    via_track: float        # via centre to another net's track centreline
    track_copper: float     # track centreline to another net's copper edge
    track_track: float      # track centreline to another net's track centreline

    @classmethod
    def of(cls, tech, net_class, via_type=None):
        rules, cl = tech["rules"], tech["classes"][net_class]
        via_type = via_type or cl["via_type"]
        vt = tech["via_types"][via_type]
        c = max(cl["clearance"], rules["min_clearance"]) + rules["router_slack"]      # planning clearance
        r, rh, w = vt["diameter"] / 2.0, vt["drill"] / 2.0, cl["track_width"]
        via_copper = max(r + c, rh + rules["min_hole_clearance"])
        return cls(via_type, r, rh, w, via_copper,
                   max(2 * r + c, 2 * rh + rules["min_hole_to_hole"]),
                   via_copper + w / 2.0, w / 2.0 + c, w + c)


def _library_part(part):
    """A copy of the part standing at the origin, unturned, on F: board coordinates are then library coordinates."""
    pads = [dict(p, x=p["at"][0], y=p["at"][1]) for p in part["pads"]]
    return dict(part, face="F", x=0.0, y=0.0, rotation=0.0, pads=pads)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _polyline_distance(a, b):
    return min(segment_segment(p, q, s, t) for p, q in zip(a, a[1:]) for s, t in zip(b, b[1:]))


def _point_polyline(x, line):
    return min(point_segment(x[0], x[1], p[0], p[1], q[0], q[1]) for p, q in zip(line, line[1:]))


def _box(line):
    xs, ys = [p[0] for p in line], [p[1] for p in line]
    return (min(xs), min(ys), max(xs), max(ys))


def _box_gap(a, b):
    """The largest axis gap between two boxes: a lower bound of the distance between anything inside them."""
    return max(a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3], 0.0)


def _length(line):
    return sum(math.dist(p, q) for p, q in zip(line, line[1:]))


def _r6(p):
    return [S.r6(p[0]), S.r6(p[1])]


def _ray_polygon(origin, direction, polygon):
    """The distances t > 0 at which the ray origin + t * direction crosses the polygon's edges, sorted."""
    out = []
    for p, q in zip(polygon, polygon[1:] + polygon[:1]):
        ex, ey = q[0] - p[0], q[1] - p[1]
        den = direction[0] * ey - direction[1] * ex
        if abs(den) <= GEOM_EPS:
            continue
        wx, wy = p[0] - origin[0], p[1] - origin[1]
        t = (wx * ey - wy * ex) / den
        k = (wx * direction[1] - wy * direction[0]) / den
        if t > GEOM_EPS and -GEOM_EPS <= k <= 1.0 + GEOM_EPS:
            out.append(t)
    return sorted(out)


def _join(lib, pins, number, width):
    """The join of pin `number` to the inner pad its inward ray meets first: (inner pad number, stub polyline), or
    None when the ray meets none. The stub ends one half width inside the inner pad (its round end wholly on the
    pad), or halfway across a pad narrower than that."""
    i, u = pins[number]
    pad = lib["pads"][i]
    centre, inward = (pad["x"], pad["y"]), (-u[0], -u[1])
    pin_indices = {k for k, _ in pins.values()}
    best = None
    for k, q in enumerate(lib["pads"]):
        if k in pin_indices or not q["layers"] or not q["number"]:
            continue
        hits = _ray_polygon(centre, inward, S.pad_outline(lib, q))
        if len(hits) < 2:
            continue
        depth = min(hits[0] + width / 2.0, (hits[0] + hits[1]) / 2.0)
        if best is None or hits[0] < best[0]:
            best = (hits[0], q["number"], depth)
    if best is None:
        return None
    _, joined, depth = best
    return joined, [centre, (centre[0] + inward[0] * depth, centre[1] + inward[1] * depth)]


def package_pins(part):
    """The package's peripheral pins: {pad number: (pad index, outward unit vector)}; the outward vector also names
    the pin's side. A pin is a numbered copper pad on the package's edge: its outward direction is the main axis of
    the line from the package centre to it, and its copper reaches the outer edge of all the pads' copper in that
    direction. Pads inside the rows (the exposed pad, whole or split into several pads sharing its number, thermal
    pads within it) do not reach that edge and are not pins. A pad that is neither (it reaches in among the pins' rows,
    as a shortened pin would) is an error, never a silently dropped pin."""
    lib = _library_part(part)
    pads = [(i, p) for i, p in enumerate(lib["pads"]) if p["layers"] and p["number"]]
    outlines = {i: S.pad_outline(lib, p) for i, p in pads}
    xs, ys = [p["x"] for _, p in pads], [p["y"] for _, p in pads]
    cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
    out, inner = {}, []
    for i, p in pads:
        dx, dy = p["x"] - cx, p["y"] - cy
        u = (math.copysign(1.0, dx), 0.0) if abs(dx) > abs(dy) else (0.0, math.copysign(1.0, dy))
        edge = max(_dot(q, u) for o in outlines.values() for q in o)
        if max(_dot(q, u) for q in outlines[i]) < edge - GEOM_EPS:
            inner.append(i)
            continue
        if p["number"] in out:
            raise ValueError("pad number %s repeats among the package's pins" % p["number"])
        out[p["number"]] = (i, u)
    # the inner ends of the rows, per side: an inner pad must stay short of every one
    row_end = {}
    for i, u in out.values():
        end = min(_dot(q, u) for q in outlines[i])
        row_end[u] = min(row_end.get(u, end), end)
    for i in inner:
        for u, end in row_end.items():
            if max(_dot(q, u) for q in outlines[i]) > end + GEOM_EPS:
                raise ValueError("pad %s reaches in among the pins of side %s without reaching the package's edge: "
                                 "neither a pin nor an inner pad" % (lib["pads"][i]["number"], u))
    return out


def build(part, technology, name, net_class, via_type=None, description=None):
    """A fan-out template for this part's footprint (part: a snapshot part; technology: a resolved technology or a
    reference to resolve; net_class: the class whose clearance, track width and via type it is drawn for)."""
    tech = technology if "via_types" in technology else resolve(technology)
    sp = Spacing.of(tech, net_class, via_type)
    lib = _library_part(part)
    cores = [(i, pad_core(lib, p)) for i, p in enumerate(lib["pads"]) if p["layers"]]
    pins = package_pins(part)

    def gap_to_pads(kind, core, skip=None):
        return min(core_distance(kind, core, k, c) - r for i, (k, c, r) in cores if i != skip)

    sides = {}
    for number, (i, u) in pins.items():
        sides.setdefault(u, []).append(number)

    sites, site_at = [], {}                 # site dicts; position -> index
    site_sides = []                         # per site: the sides whose lattice holds it
    ring_radius = {}                        # side -> [radial position of ring k]
    pitch_of = {}
    for side, numbers in sorted(sides.items()):
        u = side
        v = (-u[1], u[0])
        pads = [lib["pads"][pins[n][0]] for n in numbers]
        ts = sorted(_dot((p["x"], p["y"]), v) for p in pads)
        steps = [b - a for a, b in zip(ts, ts[1:]) if b - a > GEOM_EPS]
        if not steps:
            raise ValueError("side %s of the package has a single pin: no pitch" % (side,))
        pitch = min(steps)
        pitch_of[side] = pitch
        outer = max(_dot(q, u) for p in pads for q in S.pad_outline(lib, p))
        stagger = math.sqrt(sp.via_via ** 2 - pitch ** 2) if sp.via_via > pitch else sp.via_via
        ring_radius[side] = [outer + sp.via_copper + k * stagger for k in range(RINGS)]
        step = pitch / ALONG_DIVISIONS
        reach = MAX_ALONG_PITCHES * pitch
        count = int(round((ts[-1] - ts[0] + 2 * reach) / step))
        for k, radial in enumerate(ring_radius[side]):
            for j in range(count + 1):
                t = ts[0] - reach + j * step
                at = (u[0] * radial + v[0] * t, u[1] * radial + v[1] * t)
                key = tuple(_r6(at))
                if gap_to_pads("point", at) < sp.via_copper - GEOM_EPS:
                    continue
                if key in site_at:
                    site_sides[site_at[key]].add(side)
                    continue
                site_at[key] = len(sites)
                sites.append({"id": "s%d" % (len(sites) + 1), "at": list(key), "via_type": sp.via_type, "ring": k})
                site_sides.append({side})

    def stub_clear(line, own, joined=()):
        """Does the stub keep the track-to-copper spacing to every pad but its own (and those it joins)?"""
        return all(min(core_distance("segment", (p, q), k, c) - r for i, (k, c, r) in cores
                       if i != own and lib["pads"][i]["number"] not in joined) >= sp.track_copper - GEOM_EPS
                   for p, q in zip(line, line[1:]))

    options = {}                            # pin -> [option dicts]
    shape = {}                              # option id -> (pin, site index or None, polyline)
    for number in sorted(pins, key=lambda n: (len(n), n)):
        i, u = pins[number]
        side = u
        v = (-u[1], u[0])
        pad = lib["pads"][i]
        centre = (pad["x"], pad["y"])
        t_pin = _dot(centre, v)
        end_r = max(_dot(q, u) for q in S.pad_outline(lib, pad))
        end = (centre[0] + u[0] * (end_r - _dot(centre, u)), centre[1] + u[1] * (end_r - _dot(centre, u)))
        reach = MAX_ALONG_PITCHES * pitch_of[side]
        cands = []
        for k, s in enumerate(sites):
            if side not in site_sides[k]:
                continue
            at = tuple(s["at"])
            along = _dot(at, v) - t_pin
            if abs(along) > reach + GEOM_EPS:
                continue
            if abs(along) <= GEOM_EPS:            # in front of the pin: a straight stub
                lines = [[centre, at]]
            else:
                radial = _dot(at, u)
                knee = (centre[0] + u[0] * (radial - _dot(centre, u)), centre[1] + u[1] * (radial - _dot(centre, u)))
                lines = [[centre, end, at], [centre, knee, at]]
            for line in lines:
                if stub_clear(line, i):
                    cands.append((_length(line), k, line))
                    break
        cands.sort(key=lambda c: (c[0], c[1]))
        opts = []
        for _, k, line in cands:
            oid = "p%s-%s" % (number, sites[k]["id"])
            opts.append({"id": oid, "site": sites[k]["id"], "stub": [_r6(p) for p in line], "width": sp.width})
            shape[oid] = (number, k, [tuple(_r6(p)) for p in line])
        stops = [r + sp.via_track - _dot(centre, u) for r in ring_radius[side]]
        lane = [centre, (centre[0] + u[0] * stops[-1], centre[1] + u[1] * stops[-1])]
        oid = "p%s-lane" % number
        opts.append({"id": oid, "site": None, "stub": [_r6(p) for p in lane], "width": sp.width,
                     "stops": [S.r6(x) for x in stops],
                     "note": "leaves on its own layer, straight out past the via field (or past a nearer ring)"})
        shape[oid] = (number, None, [tuple(_r6(p)) for p in lane])
        join = _join(lib, pins, number, sp.width)
        if join is not None and stub_clear(join[1], i, (join[0],)):
            oid = "p%s-join" % number
            opts.append({"id": oid, "site": None, "stub": [_r6(p) for p in join[1]], "width": sp.width,
                         "joins": join[0], "note": "joins inner pad %s under the package (for a pin of its net)"
                         % join[0]})
            shape[oid] = (number, None, [tuple(_r6(p)) for p in join[1]])
        options[number] = opts

    conflicts = []
    near_sites = set()
    for a in range(len(sites)):
        for b in range(a + 1, len(sites)):
            if math.dist(sites[a]["at"], sites[b]["at"]) < sp.via_via - GEOM_EPS:
                conflicts.append([sites[a]["id"], sites[b]["id"]])
                near_sites.add((a, b))
                near_sites.add((b, a))
    ids = sorted(shape)
    box = {oid: _box(shape[oid][2]) for oid in ids}
    for k, s in enumerate(sites):
        at = tuple(s["at"])
        for oid in ids:
            pin, own_site, line = shape[oid]
            if own_site == k or (own_site is not None and (own_site, k) in near_sites):
                continue
            if _box_gap(box[oid], (at[0], at[1], at[0], at[1])) >= sp.via_track:
                continue
            if _point_polyline(at, line) < sp.via_track - GEOM_EPS:
                conflicts.append([s["id"], oid])
    for x in range(len(ids)):
        pa, ka, la = shape[ids[x]]
        for y in range(x + 1, len(ids)):
            pb, kb, lb = shape[ids[y]]
            if pa == pb or _box_gap(box[ids[x]], box[ids[y]]) >= sp.track_track:
                continue
            if ka is not None and kb is not None and (ka == kb or (ka, kb) in near_sites):
                continue
            if _polyline_distance(la, lb) < sp.track_track - GEOM_EPS:
                conflicts.append([ids[x], ids[y]])

    return {
        "schema": SCHEMA,
        "name": name,
        "description": description or (
            "%d rings of %s via sites around %s, drawn for net class %s of %s (stub width %g mm); built by "
            "pcbweave.escape.template" % (RINGS, sp.via_type, part["footprint"], net_class, tech["name"], sp.width)),
        "footprints": [part["footprint"]],
        "via_types": [sp.via_type],
        "sites": sites,
        "pins": options,
        "conflicts": conflicts,
    }

"""An independent, slow reference for the clearance rules, and the seeded site sampler the checks share.

The reference imports nothing from pcbweave.geometry: no spatial index (every item is looked at), pads taken from the
snapshot's outline polygons (KiCad's own flattened shapes, not the kernel's exact circles and rounded rectangles),
and its own distance functions. It does share with the kernel pcbweave.snapshot (pad outlines and angles, via spans,
layer names) and the same reading of the rules (KiCad's DRC: copper clearance by net class, hole clearance, hole to
hole, copper to edge, keep-outs), so a misreading of a rule would be in both: test_kicad_drc checks the rules against
KiCad itself. It treats an arc track as its chord (no fixture has arcs; the hand-worked tests cover them). Where the
two disagree, the place must lie within the outline's flattening error of a limit.
"""
import math
import random

from pcbweave import snapshot as S

# mm: how far from an obstacle's boundary a sampled site may fall (chosen: a little more than a via plus two
# clearances, so most sites land where some rule is near its limit)
NEAR_SPREAD = 0.8
# mm: the longest sampled track piece (chosen: a few clearances, like a fan-out stub)
TRACK_SPREAD = 1.0
STRATA = ("pad_other", "pad_same", "track", "via", "hole", "edge", "keepout", "uniform")


# ----------------------------------------------------------------------------------------------- reference distances

def _d_pp(p, q):
    return math.dist(p, q)


def _d_ps(p, a, b):
    ax, ay = a
    vx, vy = b[0] - ax, b[1] - ay
    n = vx * vx + vy * vy
    t = 0.0 if n == 0 else max(0.0, min(1.0, ((p[0] - ax) * vx + (p[1] - ay) * vy) / n))
    return math.dist(p, (ax + t * vx, ay + t * vy))


def _d_ss(a, b, c, d):
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
        return 0.0
    return min(_d_ps(a, c, d), _d_ps(b, c, d), _d_ps(c, a, b), _d_ps(d, a, b))


def _winding(p, poly):
    """Winding number of poly around p (non-zero = inside)."""
    w = 0
    for a, b in zip(poly, poly[1:] + poly[:1]):
        cross = (b[0] - a[0]) * (p[1] - a[1]) - (p[0] - a[0]) * (b[1] - a[1])
        if a[1] <= p[1] < b[1] and cross > 0:
            w += 1
        elif b[1] <= p[1] < a[1] and cross < 0:
            w -= 1
    return w


def _d_seg_poly(a, b, poly):
    if _winding(a, poly) or _winding(b, poly):
        return 0.0
    return min(_d_ss(a, b, p, q) for p, q in zip(poly, poly[1:] + poly[:1]))


def _d_seg_seg_or_point(a, b, shape):
    """Distance from query segment ab (a == b for a point) to ("seg", p, q) or ("poly", pts)."""
    if shape[0] == "seg":
        return _d_ss(a, b, shape[1], shape[2])
    return _d_seg_poly(a, b, shape[1])


class Reference:
    """Brute-force DRC rules on a snapshot (every track and via counts)."""

    def __init__(self, snapshot, tech, pad_clearance=None):
        self.s, self.t = snapshot, tech
        r = tech["rules"]
        self.min_cl, self.hole_cl, self.hole_hole, self.edge = (r["min_clearance"], r["min_hole_clearance"],
                                                                r["min_hole_to_hole"], r["copper_edge_clearance"])
        self.pad_cl = pad_clearance or {}
        self.layers = S.layer_names(snapshot)
        self.copper, self.holes = [], []          # (shape, radius, net, layers, extra track clearance)
        # every item is looked at, but one whose box is farther than this from the query cannot matter
        r_all = tech["rules"]
        self.reach = max([r_all["min_clearance"], r_all["min_hole_clearance"], r_all["min_hole_to_hole"],
                          r_all["copper_edge_clearance"]] + [c["clearance"] for c in tech["classes"].values()]
                         + list((pad_clearance or {}).values()))
        for ref, p in snapshot["parts"].items():
            for q in p["pads"]:
                if q["layers"]:
                    self.copper.append((("poly", [tuple(v) for v in S.pad_outline(p, q)]), 0.0, q["net"],
                                        set(q["layers"]), self.pad_cl.get(ref, 0.0)))
                if q["drill"]:
                    w, h = q["drill"]["size"]
                    c = (q["x"], q["y"])
                    if w == h:
                        self.holes.append((("seg", c, c), w / 2, q["net"], set(self.layers)))
                    else:
                        a = math.radians(S.pad_angle(p, q))
                        L = (max(w, h) - min(w, h)) / 2
                        ux, uy = (math.cos(a), -math.sin(a)) if w > h else (math.sin(a), math.cos(a))
                        self.holes.append((("seg", (c[0] - L * ux, c[1] - L * uy), (c[0] + L * ux, c[1] + L * uy)),
                                           min(w, h) / 2, q["net"], set(self.layers)))
        for t in snapshot["tracks"]:
            self.copper.append((("seg", tuple(t["start"]), tuple(t["end"])), t["width"] / 2, t["net"], {t["layer"]},
                                0.0))
        for v in snapshot["vias"]:
            c = tuple(v["at"])
            span = set(S.via_span(snapshot, v))
            self.copper.append((("seg", c, c), v["diameter"] / 2, v["net"], span, 0.0))
            self.holes.append((("seg", c, c), v["drill"] / 2, v["net"], span))
        self.outline = [tuple(p) for p in snapshot["outline"]]
        self.cutouts = [[tuple(p) for p in c] for c in snapshot["cutouts"]]

    def cl(self, net):
        cls = self.s["nets"][net]["class"] if net in self.s["nets"] else "Default"
        return max(self.t["classes"][cls]["clearance"], self.min_cl)

    def _far(self, a, b, shape, ro, r):
        pts = [shape[1], shape[2]] if shape[0] == "seg" else shape[1]
        g = r + ro + self.reach
        return (min(p[0] for p in pts) - g > max(a[0], b[0]) or max(p[0] for p in pts) + g < min(a[0], b[0])
                or min(p[1] for p in pts) - g > max(a[1], b[1]) or max(p[1] for p in pts) + g < min(a[1], b[1]))

    def margin(self, a, b, r, layers, net, hole=None, is_track=False):
        """Smallest (distance - required) over every rule within reach, for a query segment ab (a point when a ==
        b); +inf when nothing is within reach."""
        m = math.inf
        layers = set(layers)
        for shape, ro, onet, olayers, extra in self.copper:
            if not (layers & olayers) or (net is not None and onet == net) or self._far(a, b, shape, ro, r):
                continue
            d = _d_seg_seg_or_point(a, b, shape)
            need = max(self.cl(net), self.cl(onet), extra if is_track else 0.0)
            m = min(m, d - r - ro - need)
            if hole is not None:
                m = min(m, d - hole - ro - self.hole_cl)
        for shape, rh, onet, olayers in self.holes:
            if not (layers & olayers) or self._far(a, b, shape, rh, r):
                continue
            d = _d_seg_seg_or_point(a, b, shape)
            if net is None or onet != net:
                m = min(m, d - r - rh - self.hole_cl)
            if hole is not None:
                m = min(m, d - hole - rh - self.hole_hole)
        forbid = "tracks" if is_track else "vias"
        for z in self.s["keepouts"]:
            if forbid in z["forbids"] and layers & set(z["layers"]):
                m = min(m, _d_seg_poly(a, b, [tuple(p) for p in z["polygon"]]) - r)
        edges = []
        for poly in [self.outline] + self.cutouts:
            edges += list(zip(poly, poly[1:] + poly[:1]))
        inside = all(_winding(p, self.outline) for p in (a, b)) and not any(
            _winding(p, c) for c in self.cutouts for p in (a, b))
        de = min(_d_ss(a, b, p, q) for p, q in edges)
        if de - r - self.edge <= self.reach:
            m = min(m, de - r - self.edge)
        if not inside:
            m = min(m, -(de + r + self.edge))
        return m

    def via(self, at, via_type, net):
        t = self.t["via_types"][via_type]
        p = tuple(at)
        return self.margin(p, p, t["diameter"] / 2, S.via_span(self.s, t["layers"]), net, hole=t["drill"] / 2)

    def track(self, start, end, width, layer, net):
        return self.margin(tuple(start), tuple(end), width / 2, [layer], net, is_track=True)


# ------------------------------------------------------------------------------------------------------- sampling

def _near(rng, base):
    a = rng.uniform(0.0, 2.0 * math.pi)
    d = rng.uniform(0.0, NEAR_SPREAD)
    return (base[0] + d * math.cos(a), base[1] + d * math.sin(a))


def sample(snapshot, tech, n, seed, kinds=("via", "track"), strata=STRATA):
    """n seeded sites, spread evenly over the strata (near a pad of another net, near a pad of the site's own net,
    near a track, near a via, near a hole, near the edge, near a keep-out, anywhere on the board's box). Each:
    {"stratum", "kind", "net", and for a via "at", "via_type"; for a track "start", "end", "width", "layer"}."""
    rng = random.Random(seed)
    s = snapshot
    pads = [(p, q) for p in s["parts"].values() for q in p["pads"] if q["layers"]]
    holes = [(q["x"], q["y"]) for p in s["parts"].values() for q in p["pads"] if q["drill"]]
    nets = sorted(s["nets"])
    vtypes = sorted(tech["via_types"])
    widths = sorted({c["track_width"] for c in tech["classes"].values()})
    layers = S.layer_names(s)
    xs = [p[0] for p in s["outline"]]
    ys = [p[1] for p in s["outline"]]
    out = []
    for k in range(n):
        stratum = strata[k % len(strata)]
        net = rng.choice(nets)
        if stratum in ("pad_other", "pad_same"):
            p, q = rng.choice([pq for pq in pads if pq[1]["net"]] if stratum == "pad_same" else pads)
            base = rng.choice(S.pad_outline(p, q))
            if stratum == "pad_same":
                net = q["net"]
        elif stratum == "track" and s["tracks"]:
            t = rng.choice(s["tracks"])
            u = rng.random()
            base = (t["start"][0] + u * (t["end"][0] - t["start"][0]), t["start"][1] + u * (t["end"][1] - t["start"][1]))
        elif stratum == "via" and s["vias"]:
            base = tuple(rng.choice(s["vias"])["at"])
        elif stratum == "hole" and holes:
            base = rng.choice(holes)
        elif stratum == "edge":
            poly = rng.choice([s["outline"]] + s["cutouts"])
            i = rng.randrange(len(poly))
            a, b = poly[i], poly[(i + 1) % len(poly)]
            u = rng.random()
            base = (a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1]))
        elif stratum == "keepout" and s["keepouts"]:
            poly = rng.choice(s["keepouts"])["polygon"]
            i = rng.randrange(len(poly))
            a, b = poly[i], poly[(i + 1) % len(poly)]
            u = rng.random()
            base = (a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1]))
        else:
            base = (rng.uniform(min(xs), max(xs)), rng.uniform(min(ys), max(ys)))
        p0 = _near(rng, base) if stratum != "uniform" else base
        kind = kinds[(k // len(strata)) % len(kinds)]
        site = {"stratum": stratum, "kind": kind, "net": net}
        if kind == "via":
            site.update(at=[round(p0[0], 6), round(p0[1], 6)], via_type=rng.choice(vtypes))
        else:
            a = rng.uniform(0.0, 2.0 * math.pi)
            L = rng.uniform(0.0, TRACK_SPREAD)
            site.update(start=[round(p0[0], 6), round(p0[1], 6)],
                        end=[round(p0[0] + L * math.cos(a), 6), round(p0[1] + L * math.sin(a), 6)],
                        width=rng.choice(widths), layer=rng.choice(layers))
        out.append(site)
    return out

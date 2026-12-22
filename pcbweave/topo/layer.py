"""One copper layer as a triangulation of its obstacles.

    layer = Layer(obstacles, outline, cutouts, edge_clearance)

An Obstacle is a polygon (mm) with a net (None for none), the clearance other nets keep from it, its core (the
middle line or area of the copper, where tracks end), and a kind:
"copper" (a pad, via or fixed track: a wire of its net may end on it), "void" (a hole or keep-out: no wire enters).
The board outline is the rim: everything outside it, and inside a cut-out, is solid.

Every obstacle side, cut where sides meet, is a forced side of the mesh. A triangle is *solid* when its centre lies
in an obstacle or off the board, *free* otherwise. A wire lives in free triangles and ends by crossing a side of a
copper obstacle of its own net.

Each mesh point knows its owners (the obstacles and rims it lies on): a wire passing next to the point keeps its
clearance from them. A round outline is drawn as a polygon outside the true shape, so its corners stand a little off
the copper (`proud`): that much less is owed at the corner, or two vias a track just fits between would have their
polygons' corners too close for it. The drawing goes round the true shape: `hub_at` gives the core point a
corner stands for.
"""
from __future__ import annotations

import math

from .mesh import Mesh, planarize

NM_PER_MM = 1_000_000           # the mesh's integer unit is the snapshot's: 1 nm
ON_TOL = 2e-6                   # mm: a point this near a polygon's side lies on it (2 nm: above the mesh's rounding)
BUCKET = 1.0                    # mm: side of a bucket of the obstacle index (chosen: about one small part)
COPPER, VOID, RIM = "copper", "void", "rim"
GONE = "gone"                   # an obstacle that was taken out again (`disown`): its index stays, nothing else


class Obstacle:
    # the names, besides its net's, whose wires this copper is the same copper as (`same`): the connections that end
    # on it, where the wires of its net keep apart from each other (`topo.route`)
    also = frozenset()

    def __init__(self, polygon, net, clearance, kind=COPPER, key=None, core=None, grow=0.0):
        self.polygon = [(float(x), float(y)) for x, y in polygon]
        self.net, self.clearance, self.kind, self.key = net, float(clearance), kind, key
        # the middle of the copper, where a track that ends on it should end: a point, the two ends of a line, or
        # the corners of a polygon (None: the middle of the outline)
        self.core = [(float(x), float(y)) for x, y in core] if core else None
        self.grow = float(grow)         # the copper is its core grown by this radius
        xs, ys = [p[0] for p in self.polygon], [p[1] for p in self.polygon]
        self.bbox = (min(xs), min(ys), max(xs), max(ys))

    def same(self, net):
        """Is this the same copper as a wire of `net`? Such a wire may touch it, end on it, and owes it no
        clearance."""
        return self.kind == COPPER and net is not None and (self.net == net or net in self.also)

    def __repr__(self):
        return "Obstacle(%s %s net=%s)" % (self.kind, self.key, self.net)


def _inside(poly, x, y):
    """Is (x, y) strictly inside the polygon (even-odd rule)?"""
    inside = False
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


def _root(ob, x, y):
    """The point of the obstacle's core nearest (x, y), a point on its outline: the true copper there is the disc of
    radius `grow` about it. None for an outline that is the copper's own (no core, nothing grown) or a point over
    the core itself."""
    if not ob.core or ob.grow <= 0.0:
        return None
    c = ob.core
    if len(c) > 2 and _inside(c, x, y):
        return None
    lines = [(c[0], c[0])] if len(c) == 1 else [(c[0], c[1])] if len(c) == 2 else list(zip(c, c[1:] + c[:1]))
    best = None
    for (ax, ay), (bx, by) in lines:
        dx, dy = bx - ax, by - ay
        d2 = dx * dx + dy * dy
        t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / d2))
        f = (ax + t * dx, ay + t * dy)
        d = math.hypot(x - f[0], y - f[1])
        if best is None or d < best[0]:
            best = (d, f)
    return best[1]


def _on(poly, x, y):
    """Is (x, y) within ON_TOL of one of the polygon's sides?"""
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
        dx, dy = bx - ax, by - ay
        d2 = dx * dx + dy * dy
        t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / d2))
        if math.hypot(x - ax - t * dx, y - ay - t * dy) <= ON_TOL:
            return True
    return False


class Layer:
    def __init__(self, obstacles, outline, cutouts=(), edge_clearance=0.0):
        self.obstacles = list(obstacles)
        self.first = len(self.obstacles)        # the obstacles from this one on were planted (`adopt`)
        self.rims = [Obstacle(p, None, edge_clearance, RIM, ("rim", k)) for k, p in enumerate([outline] + list(cutouts))]
        self.closed = self.rims + [ob for ob in self.obstacles if ob.kind == VOID]     # what no wire enters
        from . import core              # (it reads this module)
        if core.build(self):            # (all that follows, from the compiled core)
            return
        pts, segs = [], []
        for ob in self.obstacles + self.rims:
            base = len(pts)
            pts += [(round(x * NM_PER_MM), round(y * NM_PER_MM)) for x, y in ob.polygon]
            n = len(ob.polygon)
            segs += [(base + k, base + (k + 1) % n) for k in range(n)]
        points, segments = planarize(pts, segs)
        self.mesh = m = Mesh(points)
        for u, v in segments:
            m.constrain(u, v)
        self.xy = [(x / NM_PER_MM, y / NM_PER_MM) for x, y in m.points]
        index = {}
        for k, ob in enumerate(self.obstacles):
            for i in range(int(ob.bbox[0] // BUCKET), int(ob.bbox[2] // BUCKET) + 1):
                for j in range(int(ob.bbox[1] // BUCKET), int(ob.bbox[3] // BUCKET) + 1):
                    index.setdefault((i, j), []).append(k)
        # owners of each real point: obstacle indices, and -1 - k for rim k
        self.owners = []
        self.roots = []                 # roots[v][j]: the point of owners[v][j]'s core nearest point v (None: v itself)
        self.proud = []                 # proud[v][j]: how far point v stands outside the true copper of owners[v][j]
        for x, y in self.xy[:m.n]:
            own = [k for k in index.get((int(x // BUCKET), int(y // BUCKET)), ())
                   if _on(self.obstacles[k].polygon, x, y) or _inside(self.obstacles[k].polygon, x, y)]
            own += [-1 - k for k, r in enumerate(self.rims) if _on(r.polygon, x, y)]
            self.owners.append(own)
            roots = [_root(self.obstacles[k], x, y) if k >= 0 else None for k in own]
            self.roots.append(roots)
            self.proud.append([0.0 if r is None else max(0.0, math.hypot(x - r[0], y - r[1]) - self.obstacles[k].grow)
                               for k, r in zip(own, roots)])
        self.owners += [[-1]] * 3                       # the helper corners: off the board
        self.roots += [[None]] * 3
        self.proud += [[0.0]] * 3
        # solid[t]: the obstacles a triangle's centre lies in (-1: off the board); absent for a free triangle
        self.solid = {}
        for t in m.triangles():
            x = sum(self.xy[i][0] for i in t) / 3.0
            y = sum(self.xy[i][1] for i in t) / 3.0
            if any(m.is_helper(i) for i in t) or not _inside(self.rims[0].polygon, x, y) \
                    or any(_inside(r.polygon, x, y) for r in self.rims[1:]):
                self.solid[t] = [-1]
                continue
            own = [k for k in index.get((int(x // BUCKET), int(y // BUCKET)), ())
                   if _inside(self.obstacles[k].polygon, x, y)]
            if own:
                self.solid[t] = own
        # ends[k]: the sides where a wire may end on obstacle k (each has a free triangle on its other side:
        # `outside`; the mesh there may change, the side does not)
        self.ends = {}
        for (u, v), t in m.side.items():
            if t in self.solid or (min(u, v), max(u, v)) not in m.constrained:
                continue
            for k in self.solid.get(m.side.get((v, u)), ()):
                if k >= 0 and self.obstacles[k].kind == COPPER:
                    self.ends.setdefault(k, []).append((min(u, v), max(u, v)))

    def add_point(self, x, y):
        """A new mesh point at (x, y) mm that belongs to no obstacle; returns its index. It is in no triangle yet
        (`remesh.split` puts it in one)."""
        v = self.mesh.add_point((round(x * NM_PER_MM), round(y * NM_PER_MM)))
        self.xy.append((self.mesh.points[v][0] / NM_PER_MM, self.mesh.points[v][1] / NM_PER_MM))
        self.owners.append([])
        self.roots.append([])
        self.proud.append([])
        return v

    def adopt(self, ob, centre, corners):
        """Make the mesh points `corners` (in order round the outline, the sides between them forced and the
        triangles between them and the point `centre` free of wires) the obstacle `ob`; returns its index."""
        k = len(self.obstacles)
        self.obstacles.append(ob)
        for v in corners:
            root = _root(ob, *self.xy[v])
            self.owners[v], self.roots[v] = [k], [root]
            self.proud[v] = [0.0 if root is None else max(0.0, math.hypot(self.xy[v][0] - root[0], self.xy[v][1] - root[1]) - ob.grow)]
        self.owners[centre], self.roots[centre], self.proud[centre] = [k], [None], [0.0]
        m = self.mesh
        for u, v in zip(corners, corners[1:] + corners[:1]):
            inner = m.side[(u, v)] if centre in m.side[(u, v)] else m.side[(v, u)]
            outer = m.side[(v, u)] if centre in m.side[(u, v)] else m.side[(u, v)]
            self.solid[inner] = [k]
            if ob.kind == COPPER and outer not in self.solid:
                self.ends.setdefault(k, []).append((min(u, v), max(u, v)))
        return k

    def disown(self, k, centre, corners):
        """The reverse of `adopt`: the points belong to no obstacle and the triangles between them are free."""
        m = self.mesh
        for u, v in zip(corners, corners[1:] + corners[:1]):
            del self.solid[m.side[(u, v)] if centre in m.side[(u, v)] else m.side[(v, u)]]
        for v in corners + [centre]:
            self.owners[v], self.roots[v], self.proud[v] = [], [], []
        self.ends.pop(k, None)
        if k == len(self.obstacles) - 1:
            self.obstacles.pop()
        else:                                   # (indices of the obstacles after it are in use)
            self.obstacles[k].kind = GONE

    def standing(self):
        """The obstacles and rims that are there (not the ones taken out again)."""
        return [ob for ob in self.obstacles if ob.kind != GONE] + self.rims

    def outside(self, e):
        """The free triangle at side e of an obstacle (`ends`)."""
        t = self.mesh.side[e]
        return t if t not in self.solid else self.mesh.side[(e[1], e[0])]

    def is_free(self, t):
        return t not in self.solid

    def owner(self, k):
        return self.obstacles[k] if k >= 0 else self.rims[-1 - k]

    def length(self, u, v):
        return math.hypot(self.xy[u][0] - self.xy[v][0], self.xy[u][1] - self.xy[v][1])

    def height(self, a, b, c):
        """Distance from point a to the segment b-c."""
        (ax, ay), (bx, by), (cx, cy) = self.xy[a], self.xy[b], self.xy[c]
        dx, dy = cx - bx, cy - by
        d2 = dx * dx + dy * dy
        t = 0.0 if d2 == 0.0 else max(0.0, min(1.0, ((ax - bx) * dx + (ay - by) * dy) / d2))
        return math.hypot(ax - bx - t * dx, ay - by - t * dy)

    def gap(self, a, b, z, owners):
        """From point a to the true copper behind the wall b-z of the obstacles `owners`. The wall of a round
        outline stands a little outside its copper, so the copper is at least as far as the wall, and at least as
        far as the nearest of the obstacle's copper anywhere: the larger of the two, for the nearest owner."""
        wall = self.height(a, b, z)
        best = math.inf
        for k in owners:
            root = _root(self.owner(k), *self.xy[a]) if k >= 0 else None
            best = min(best, wall if root is None else
                       max(wall, math.hypot(self.xy[a][0] - root[0], self.xy[a][1] - root[1]) - self.owner(k).grow))
        return best if owners else wall

    def is_own(self, v, net):
        """Does point v lie on copper of `net`? A wire of that net may then lie on the point (half on the copper)."""
        return any(k >= 0 and self.obstacles[k].same(net) for k in self.owners[v])

    def clearance_at(self, v, net, clearance):
        """What a wire of `net` with this clearance keeps from point v: the largest it owes any owner of v of
        another net (a rim or void: that owner's own clearance), less what the point stands proud of that owner."""
        need = 0.0
        for k, proud in zip(self.owners[v], self.proud[v]):
            ob = self.owner(k)
            if ob.kind == COPPER:
                if not ob.same(net):
                    need = max(need, max(clearance, ob.clearance) - proud)
            else:
                need = max(need, ob.clearance - proud)
        return need

    def hub_at(self, v, net, clearance):
        """(centre, how far point v is from it) of the round the wire nearest v goes: the core point of the owner
        that decides `clearance_at`, so that wires round a via are arcs about the via's middle, not about the
        corners of its polygon. Point v itself, and 0, where the outline is the copper's own."""
        best, hub = -math.inf, None
        for k, proud, root in zip(self.owners[v], self.proud[v], self.roots[v]):
            ob = self.owner(k)
            if ob.same(net):
                continue
            need = (max(clearance, ob.clearance) if ob.kind == COPPER else ob.clearance) - proud
            if need > best:
                best, hub = need, root
        if hub is None:
            return self.xy[v], 0.0
        return hub, math.hypot(self.xy[v][0] - hub[0], self.xy[v][1] - hub[1])

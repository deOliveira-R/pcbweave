"""The compiled core (`core/`, in Rust) behind the `Weave`: the same negotiation, descent and closing, on a board it
holds itself.

    w = core.Weave(sketches, connections, drill, log, rank)     # as `weave.Weave`; `core.there()`: is it built?

The board is handed over once, whole. After a call that changes it the core's board is written back into the Python
sketches, so whatever reads them (a drawing, a picture, a watcher, a test) reads the board as it is. `topo/weave.py` is
what the core must do: the same copper, to the last bit (`tests/topo/test_core.py`).

The core is a plain library with a few functions and JSON between (`core/src/ffi.rs`): nothing of it depends on the
version of Python, and numbers come back exactly."""
from __future__ import annotations

import ctypes
import json
import os
import pathlib
import sys
import time

from ..geometry.items import PAD, SURFACE_KINDS
from . import via, weave
from .layer import COPPER, GONE, Obstacle
from .mesh import Mesh
from .sketch import VIA, Wire, _stamps, via_name

SWITCH = "PCBWEAVE_CORE"        # the environment variable: "off" is the Python router, a path is that library
OFF = "off"
NAME = {"darwin": "libpcbweave_core.dylib", "win32": "pcbweave_core.dll"}.get(sys.platform, "libpcbweave_core.so")
# in the package where it was installed, in the source tree where it was built (`setup.py`; `cargo build --release`)
PLACES = (pathlib.Path(__file__).resolve().parent / NAME, pathlib.Path(__file__).resolve().parents[2] / "core" / "target" / "release" / NAME)
NONE = 2 ** 32 - 1              # the core's "no such point"
PROTOCOL = 8                    # what is said across the border: raised with every change of it, here and in `core/src/ffi.rs`
FNV = (0xcbf29ce484222325, 0x100000001b3, 2 ** 64)      # FNV-1a, 64 bits: its offset basis, its prime, its size (as `core/build.rs`)
TRIES_A_CALL = 10               # tries of `improve` between two looks at the clock (chosen: a try takes 1/100 to 1/3 s)
_Log = ctypes.CFUNCTYPE(None, ctypes.c_char_p)
_lib = None


class CoreError(RuntimeError):
    """The core stopped: what Python would have raised there, or a fault of its own."""


def _sources(folder):
    """The hash of the core's sources in `folder`, as `core/build.rs` stamps it into the library built from them."""
    h, prime, size = FNV
    for path in [folder / n for n in ("build.rs", "Cargo.toml", "Cargo.lock")] + sorted(folder.glob("src/*.rs")):
        for b in path.relative_to(folder).as_posix().encode() + path.read_bytes():
            h = (h ^ b) * prime % size
    return h


def _load(where, sources=None):
    """The library at `where`, if it speaks this border and was built from the sources in the folder `sources`, where
    one is given. One that is not is refused, loudly: with the Python router in its place nobody would see that the
    core was not run."""
    lib = ctypes.CDLL(where)
    try:
        lib.weave_protocol.restype, lib.weave_sources.restype = ctypes.c_uint32, ctypes.c_uint64
        spoken = lib.weave_protocol()
    except AttributeError:          # (a library from before the border had a number)
        spoken = 0
    if spoken != PROTOCOL:
        raise CoreError(f"core: {where} speaks border {spoken}, this package {PROTOCOL}: build the core again (cargo build --release in core/)")
    if sources and lib.weave_sources() != _sources(sources):
        raise CoreError(f"core: {where} is not built from the sources beside it: cargo build --release in core/")
    lib.weave_new.restype = ctypes.c_void_p
    lib.weave_new.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
    lib.weave_call.restype = ctypes.c_void_p
    lib.weave_call.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, _Log, ctypes.POINTER(ctypes.c_size_t)]
    lib.weave_bytes_free.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    lib.weave_free.argtypes = [ctypes.c_void_p]
    lib.ground_new.restype = ctypes.c_void_p
    lib.ground_new.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
    lib.ground_call.restype = ctypes.c_void_p
    lib.ground_call.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    lib.ground_free.argtypes = [ctypes.c_void_p]
    lib.layer_build.restype = ctypes.c_void_p
    lib.layer_build.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    return lib


def _library():
    global _lib
    named = os.environ.get(SWITCH)
    where = named or next((str(p) for p in PLACES if p.exists()), "")
    if where == OFF:
        return None
    if _lib is None:
        if not os.path.exists(where):
            return None
        # (a library that was named is taken as it is; the one in the source tree has its sources beside it)
        _lib = _load(where, None if named or where != str(PLACES[1]) else PLACES[1].parents[2])
    return _lib


def there():
    """Is there a compiled core to use?"""
    return _library() is not None


class _Names(dict):
    """Names by number, numbered as they are met (None: -1)."""

    def __missing__(self, name):
        self[name] = n = -1 if name is None else len(self)
        return n


def _obstacle(ob, nets):
    return {"poly": ob.polygon, "net": nets[ob.net], "cl": ob.clearance, "copper": ob.kind == COPPER, "core": ob.core or [], "grow": ob.grow,
            "also": sorted(nets[n] for n in ob.also)}


def _layer(sk, nets, conns):
    L, M = sk.layer, sk.mesh
    if sk.names or sk.history or sk.blocked or sk.cuts or L.first != len(L.obstacles):
        raise ValueError("core: a board is handed over before anything is negotiated on it")
    tris = M.triangles()
    return {"points": M.points, "xy": L.xy, "n": M.n, "tris": tris, "solid": [L.solid.get(t) for t in tris], "forced": sorted(M.constrained),
            "spoke": [M._spoke.get(v, NONE) for v in range(len(M.points))], "obs": [_obstacle(ob, nets) for ob in L.obstacles],
            "rims": [_obstacle(ob, nets) for ob in L.rims], "own": [list(zip(*x)) for x in zip(L.owners, L.roots, L.proud)], "ends": list(L.ends.items()),
            "wires": [(w.id, nets[w.net], conns[w.conn], w.width, w.clearance, w.path) for w in sk.wires.values()], "cross": list(sk.cross.items()),
            "next": sk._next}


def _point(n):
    return n if isinstance(n, int) else VIA if n == "any" else tuple(n["wall"]) if isinstance(n, dict) else via_name(n)


def _pair(*names):
    return tuple(sorted((_point(n) for n in names), key=repr))


def _named(kind, a, b, c):
    if kind == "corner":
        return ("corner", tuple(a), b)
    if kind == "at":
        return ("corner", _point(a), _pair(b, c))
    return (kind, (a, b) if kind == "side" and isinstance(a, int) and isinstance(b, int) else _pair(a, b))


def _cut(at):
    """A straight cut (`Sketch.cuts`): its far end is a point, or a wall as a pair of points."""
    u, v = at
    return u, v if isinstance(v, int) else tuple(v)


def _places(over):
    return {(kind, _cut(at) if kind == "cut" else tuple(at)) if c is None else (kind, tuple(at), c): mm for kind, at, c, mm in over}


class Weave(weave.Weave):
    def __init__(self, sketches, connections, drill=None, log=None, rank=None, watched=False, nets=()):
        """As `weave.Weave`. watched: the sketches are brought up to date before every message to `log`. nets: what
        `improve` may move, [(the names of the connections that join a net, its parts as [(layer index, obstacle index)],
        the widths its wires may have, widest first)]."""
        super().__init__(sketches, connections, drill, log, rank)
        self.watched = watched
        self.may_move = bool(nets)
        self._order = sorted(connections, key=self.rank)
        self._number = {c: i for i, c in enumerate(self._order)}
        numbers = _Names()
        conns = []
        for c in self._order:
            net, width, clearance, src, dst = connections[c]
            d = self.drill.get(c)
            conns.append({"net": numbers[net], "width": width, "clearance": clearance, "src": src, "dst": dst, "drill": None if d is None else {
                "sites": d.sites, "radius": d.radius, "clearance": d.clearance, "shapes": [_obstacle(ob, numbers) for ob in d.make((0.0, 0.0))]}})
        raw = json.dumps({"layers": [_layer(sk, numbers, self._number) for sk in sketches], "conns": conns,
                          "nets": [{"conns": [self._number[c] for c in names], "parts": parts, "widths": widths, "sites": via.SITE_COUNT}
                                   for names, parts, widths in nets]}).encode()
        self._nets = {i: n for n, i in numbers.items()}
        self._core = _library().weave_new(raw, len(raw))
        if not self._core:
            raise CoreError("core: the board was not understood")

    def __del__(self):
        if getattr(self, "_core", None):
            _lib.weave_free(self._core)

    def _call(self, call, **args):
        failed = []

        def log(text):
            if failed:
                return
            try:
                m = json.loads(text)
                if m["state"]:
                    self._take(m["state"])
                if self.log:
                    self.log(m["message"])
            except BaseException as e:      # (none can pass through the core: it is raised when the core is back)
                failed.append(e)
        raw = json.dumps(dict(args, call=call, watch=self.watched)).encode()
        n = ctypes.c_size_t()
        at = _lib.weave_call(self._core, raw, len(raw), _Log(log), ctypes.byref(n))
        got = json.loads(ctypes.string_at(at, n.value))
        _lib.weave_bytes_free(at, n.value)
        if failed:
            raise failed[0]
        if "error" in got:
            raise CoreError(got["error"])
        return got["ok"]

    def _change(self, call, **args):
        got = self._call(call, **args)
        self._take(self._call("state"))
        return got

    # ------------------------------------------------------------------------------------------ the board written back

    def _take(self, state):
        for li, (sk, s) in enumerate(zip(self.sketches, state["layers"])):
            self._take_layer(sk, s)
        name = self._order.__getitem__
        self.wires = {name(i): [tuple(x) for x in ws] for i, ws in enumerate(state["wires"]) if ws}
        self.planted = {name(i): [(tuple(at), r, [tuple(p) for p in ps]) for at, r, ps in vs] for i, vs in enumerate(state["planted"]) if vs}
        self.at_via, self.soft = [{} for _ in self.sketches], [{} for _ in self.sketches]
        for c, vs in self.planted.items():
            for at, _, ps in vs:
                for li, (k, _, corners) in enumerate(ps):
                    self.soft[li][k] = c
                    self.at_via[li].update({q: (c, at) for q in corners})
        for c, width in zip(self._order, state["widths"]):
            super().set_width(c, width)
        self.dear = {(x, y): v for x, y, v in state["dear"]}
        self.news = {name(i) for i in state["news"]}
        self.rips, self.rounds, self.work = state["rips"], state["rounds"], state["work"]

    def _take_layer(self, sk, s):
        """The fields of a layer that the core tells: those that changed since it last told them. The others stand."""
        if not s:
            return
        L, M, net, conn = sk.layer, sk.mesh, self._nets.__getitem__, self._order.__getitem__
        if "points" in s:
            M.points = [tuple(p) for p in s["points"]]
        if "spoke" in s:
            M._spoke = {v: u for v, u in enumerate(s["spoke"]) if u != NONE}
        if "forced" in s:
            M.constrained = {tuple(e) for e in s["forced"]}
        if "tris" in s:
            M.side, L.solid = {}, {}
            for t, solid in s["tris"]:
                t = a, b, c = tuple(t)
                M.side[(a, b)] = M.side[(b, c)] = M.side[(c, a)] = M._last = t
                if solid is not None:
                    L.solid[t] = solid
        if "xy" in s:
            L.xy = [tuple(p) for p in s["xy"]]
        if "own" in s:
            L.owners = [[k for k, _, _ in own] for own in s["own"]]
            L.roots = [[r and tuple(r) for _, r, _ in own] for own in s["own"]]
            L.proud = [[p for _, _, p in own] for own in s["own"]]
        if "planted" in s:
            del L.obstacles[L.first:]
            for k, (poly, n, cl, core, grow, gone) in enumerate(s["planted"]):
                L.obstacles.append(Obstacle(poly, net(n), cl, GONE if gone else COPPER, ("planted", k), core, grow))
        if "ends" in s:
            L.ends = {k: [tuple(e) for e in es] for k, es in s["ends"]}
        if "cross" in s:
            sk.cross = {tuple(e): [tuple(x) for x in xs] for e, xs in s["cross"]}
        if "wires" in s:
            sk.wires = {i: Wire(i, net(n), conn(c), width, cl, [tuple(e) for e in path]) for i, n, c, width, cl, path in s["wires"]}
        if "outs" in s:
            sk.outs = {tuple(e): {i: (net(n), half) for i, n, half in on} for e, on in s["outs"]}
        if "next" in s:
            sk._next = s["next"]
        if "present" in s:
            sk.present = s["present"]
        if "names" in s:
            sk.names = {v: via_name(at) for v, at in s["names"]}
        if "history" in s:
            sk.history = {_named(*x[:4]): x[4] for x in s["history"]}
        if "blocked" in s:
            sk.blocked = {(net(n), _named("side", a, b, None)[1]): v for n, a, b, v in s["blocked"]}
        if "rips" in s:
            sk.rip_history = {conn(c): n for c, n in s["rips"]}
        if "cuts" in s:
            sk.cuts = {_cut(e): (a, b) for e, a, b in s["cuts"]}
        sk.stamp = next(_stamps)

    # ------------------------------------------------------------------------------------------ what a Weave does

    def _found(self, got):
        over, bad = got
        return ({li: _places(o) for li, o in enumerate(over) if o}, {li: [(w, tuple(at), mm) for w, at, mm in b] for li, b in enumerate(bad) if b})

    def take_out(self, name, pushed=False):
        self._change("take_out", name=self._number[name])

    def place(self, name, rip=True, drill=True):
        return [self._order[i] for i in self._change("place", name=self._number[name])]

    def settle(self, slack=0.0):
        over, bad = self._found(self._change("settle", slack=slack))
        return self.out(), over, bad

    def standing(self, slack=0.0):
        """({layer index: overfull places}, {layer index: shortfalls}) of the board as it is."""
        return self._found(self._call("standing", slack=slack))

    def legal(self, slack=0.0):
        return self._call("legal", slack=slack)

    def descend(self, slack=0.0, news=None):
        return self._change("descend", slack=slack, names=None if news is None else sorted(self._number[c] for c in news))

    def close(self, slack=0.0):
        return [self._order[i] for i in self._change("close", slack=slack)]

    def in_the_way(self, name):
        return [self._order[i] for i in self._call("in_the_way", name=self._number[name])]

    def set_width(self, name, width):
        super().set_width(name, width)
        self._call("set_width", name=self._number[name], width=width)

    def widen(self, name, width, slack=0.0):
        return self._change("widen", name=self._number[name], width=width, slack=slack)

    # ------------------------------------------------------------------------------- what only the compiled router does

    def improve(self, seed, seconds=None, tries=None, slack=0.0):
        """The one move (`core/src/moves.rs`), made over and over: until `seconds` of processor time are over or `tries` tries
        are made, whichever comes first (None: that one does not end it), or at once where nothing may move. The tries begun
        in time are finished; while something is still wanted one of them may be a whole negotiation. Returns how many were
        made: with that number as `tries` the same seed makes the same board again, on any machine. Every gain is a message
        to `log`."""
        start, made = time.process_time(), 0
        while self.may_move and (tries is None or made < tries) and (seconds is None or time.process_time() - start < seconds):
            most = TRIES_A_CALL if tries is None else min(TRIES_A_CALL, tries - made)
            now = self._call("improve", slack=slack, seed=seed, first=made, most=most)
            made += now["made"]
            if now["kept"]:
                if self.watched:
                    self._take(self._call("state"))
                if self.log:
                    self.log("move %d: %d open, cost %.1f (%.1f mm, %d vias, %.1f mm below full width)"
                             % (made, now["wanted"], now["cost"], now["mm"], now["vias"], now["thin"]))
        self._take(self._call("state"))
        if self.log:
            self.log("%d tries made" % made)
        return made

    def missing(self):
        """The connections still wanted: of a net that `improve` may move as many of its own that are out as it has
        pieces less one, whichever those are; of the others all that are out."""
        return [self._order[i] for i in self._call("missing")]


# ------------------------------------------------------------------------------------------------- where a via may stand

def _core_of(it):
    return {"kind": it.core_kind, "core": [it.core] if it.core_kind == "point" else list(it.core), "r": it.radius}


class Ground:
    """The core's side of `via.Ground`: the copper that does not move, handed over once; `sites` and `legal` asked of it."""

    def __init__(self, kernel, xs, ys):
        b, R = kernel.board, kernel.rules
        self.kernel, self._nets = kernel, _Names()
        self._layer = {name: i for i, name in enumerate(b.layers)}
        mask = lambda layers: sum(1 << self._layer[name] for name in layers)
        item = lambda it: dict(_core_of(it), net=self._nets[it.net], layers=mask(it.layers))
        raw = json.dumps({
            "copper": [dict(item(it), cl=it.clearance, open=[it.opening.get(name, 0.0) for name in b.layers] if it.opening else [],
                            surface=it.kind == PAD and it.info in SURFACE_KINDS) for it in b.copper],
            "holes": [item(h) for h in b.holes], "keepouts": [item(z) for z in b.keepouts if "vias" in z.info],
            "paste": [item(p) for p in b.paste], "edges": [item(e) for e in b.edges], "outline": b.outline, "cutouts": b.cutouts,
            "reach": R.reach, "hole_clearance": R.hole_clearance, "hole_to_hole": R.hole_to_hole, "edge": R.edge, "plan": R.plan,
            "xs": xs, "ys": ys}).encode()
        self._core = _library().ground_new(raw, len(raw))
        if not self._core:
            raise CoreError("core: the board's copper was not understood")

    def __del__(self):
        if getattr(self, "_core", None):
            _lib.ground_free(self._core)

    def _via(self, via_type, net):
        r, hole, span, in_pad = self.kernel.board.via_geometry(via_type)
        return {"net": self._nets[net], "cq": self.kernel.rules.clearance(net), "r": r, "hole": hole, "span": [self._layer[name] for name in span],
                "in_pad": in_pad}

    def _call(self, **ask):
        raw, n = json.dumps(ask).encode(), ctypes.c_size_t()
        at = _lib.ground_call(self._core, raw, len(raw), ctypes.byref(n))
        got = json.loads(ctypes.string_at(at, n.value))
        _lib.weave_bytes_free(at, n.value)
        if "error" in got:
            raise CoreError(got["error"])
        return got["ok"]

    def legal(self, points, via_type, net):
        """`Kernel.via_legal` at each of the points."""
        return self._call(legal=[self._via(via_type, net), points])

    def sites(self, via_type, net, apart, source, targets, barred, others, count):
        return [tuple(p) for p in self._call(sites={"via": self._via(via_type, net), "apart": apart, "source": [_core_of(it) for it in source],
                                                    "targets": [_core_of(it) for it in targets], "others": [_core_of(it) for it in others],
                                                    "barred": [tuple(p) for p in barred], "count": count})]


# ------------------------------------------------------------------------------------------------------ a layer is built

def build(layer):
    """What `Layer.__init__` works out from the layer's obstacles and rims (the mesh, its points' owners, the solid
    triangles, where wires end), from the core, in the order Python makes it; False where there is no core."""
    if not there():
        return False
    nets = _Names()
    raw, n = json.dumps({"obs": [_obstacle(ob, nets) for ob in layer.obstacles], "rims": [r.polygon for r in layer.rims]}).encode(), ctypes.c_size_t()
    at = _lib.layer_build(raw, len(raw), ctypes.byref(n))
    got = json.loads(ctypes.string_at(at, n.value))
    _lib.weave_bytes_free(at, n.value)
    if "error" in got:
        raise CoreError(got["error"])
    b = got["ok"]
    layer.mesh = m = Mesh.__new__(Mesh)
    m.points, m.n = [tuple(p) for p in b["points"]], b["n"]
    m.side = {tuple(e): tuple(t) for e, t in b["sides"]}
    m.constrained = {tuple(e) for e in b["forced"]}
    m._spoke, m._last = {v: u for v, u in b["spoke"]}, tuple(b["last"])
    layer.xy = [tuple(p) for p in b["xy"]]
    layer.owners, layer.proud = b["owners"], b["proud"]
    layer.roots = [[r and tuple(r) for r in rs] for rs in b["roots"]]
    layer.solid = {tuple(t): own for t, own in b["solid"]}
    layer.ends = {k: [tuple(e) for e in es] for k, es in b["ends"]}
    return True

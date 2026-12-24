"""The compiled core (`core/`, in Rust): where the library lies, whether it is the right one, and how it is asked. The
router uses it by `topo/core.py`, the placer by `placer/search.py`.

It is a plain library with a few functions and JSON between (`core/src/ffi.rs`): nothing of it depends on the version of
Python, and numbers come back exactly. A call lets other threads of Python run."""
from __future__ import annotations

import ctypes
import json
import os
import pathlib
import sys

SWITCH = "PCBWEAVE_CORE"        # the environment variable: "off" is the Python router, a path is that library
OFF = "off"
NAME = {"darwin": "libpcbweave_core.dylib", "win32": "pcbweave_core.dll"}.get(sys.platform, "libpcbweave_core.so")
# in the package where it was installed, in the source tree where it was built (`setup.py`; `cargo build --release`)
PLACES = (pathlib.Path(__file__).resolve().parent / NAME, pathlib.Path(__file__).resolve().parents[1] / "core" / "target" / "release" / NAME)
PROTOCOL = 12                   # what is said across the border: raised with every change of it, here and in `core/src/ffi.rs`
FNV = (0xcbf29ce484222325, 0x100000001b3, 2 ** 64)      # FNV-1a, 64 bits: its offset basis, its prime, its size (as `core/build.rs`)
Log = ctypes.CFUNCTYPE(None, ctypes.c_char_p)
_lib = None


class CoreError(RuntimeError):
    """The core stopped: what Python would have raised there, or a fault of its own."""


def _sources(folder):
    """The hash of the core's sources in `folder`, as `core/build.rs` stamps it into the library built from them."""
    h, prime, size = FNV
    for name in ["build.rs", "Cargo.toml", "Cargo.lock"] + sorted(p.relative_to(folder).as_posix() for p in folder.glob("src/**/*.rs")):
        for b in name.encode() + (folder / name).read_bytes():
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
    asked, told, held = [ctypes.c_char_p, ctypes.c_size_t], [ctypes.POINTER(ctypes.c_size_t)], [ctypes.c_void_p]
    for name, takes in (("weave_new", asked), ("weave_call", held + asked + [Log] + told), ("ground_new", asked), ("ground_call", held + asked + told),
                        ("layer_build", asked + told), ("place_run", asked + told)):
        function = getattr(lib, name)
        function.argtypes, function.restype = takes, ctypes.c_void_p
    lib.weave_bytes_free.argtypes = held + [ctypes.c_size_t]
    lib.weave_free.argtypes = lib.ground_free.argtypes = held
    return lib


def library():
    """The library, or None: it is not built, or switched off."""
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
    return library() is not None


def hold(name, what):
    """What the core keeps of `what` (its function `name`): a handle for `ask`, given back by `let_go`."""
    raw = json.dumps(what).encode()
    held = getattr(library(), name)(raw, len(raw))
    if not held:
        raise CoreError(f"core: {name}: what was handed over was not understood")
    return held


def ask(name, what, *held, log=None):
    """The core's answer to `what` (its function `name`), asked of what it holds. log: called with every message on the way."""
    raw, n = json.dumps(what).encode(), ctypes.c_size_t()
    at = getattr(_lib or library(), name)(*held, raw, len(raw), *([log] if log else []), ctypes.byref(n))
    got = json.loads(ctypes.string_at(at, n.value))
    _lib.weave_bytes_free(at, n.value)
    if "error" in got:
        raise CoreError(got["error"])
    return got["ok"]


def let_go(name, held):
    getattr(_lib, name)(held)

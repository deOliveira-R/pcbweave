"""Every pcbweave file format: its JSON Schema (here, <kind>.schema.json), a loader and a validator.

    from pcbweave import schemas
    snap = schemas.load("snapshot", "snapshot.json")        # read + validate (schema and meaning)
    intent = schemas.load_board("board.toml")               # board.toml and targets.toml are TOML, validated as JSON
    schemas.validate("access", doc)                          # raises SchemaError listing every problem

Kinds: snapshot, technology, board, fanout, pinmap, access, zones, placement, preroutes, prices, report, targets,
campaign, oracle (docs/CONTRACTS.md). Beyond its schema, each kind's meaning is checked where a schema cannot say it: the snapshot's pads
sit where the frame rules put them, a technology value has an origin, a prices array has the stated shape, and so on.

jsonschema is imported only when validating, so the technology module stays usable from KiCad's Python 3.9.
"""
from __future__ import annotations

import json
import math
import pathlib

from . import technology

HERE = pathlib.Path(__file__).resolve().parent
KINDS = ("snapshot", "technology", "board", "fanout", "pinmap", "access", "zones", "placement", "preroutes", "prices",
         "report", "targets", "campaign", "oracle")
TOML_KINDS = ("board", "targets")      # hand-written files: TOML, read with tomllib and validated as JSON
SHOWN_PROBLEMS = 30     # a SchemaError's message lists this many problems; .problems holds them all
FRAME_TOL = 2e-6        # mm: a stored board position may differ from the frame rule by rounding (two 1 nm roundings)
SHARE_DECIMALS = 4      # campaign shares are stored to 4 decimals
FILL_TOL = 1e-3         # a stored fill may differ from its recomputed value by its rounding to 4 decimals


class SchemaError(ValueError):
    """A file does not follow its contract; .problems lists every problem found."""

    def __init__(self, kind, problems):
        self.kind, self.problems = kind, list(problems)
        shown = "\n  ".join(self.problems[:SHOWN_PROBLEMS])
        more = "" if len(self.problems) <= SHOWN_PROBLEMS else "\n  ... and %d more" % (len(self.problems) - SHOWN_PROBLEMS)
        super().__init__("%s: %d problem(s)\n  %s%s" % (kind, len(self.problems), shown, more))


def schema(kind):
    with open(HERE / ("%s.schema.json" % kind)) as f:
        return json.load(f)


_REGISTRY = None


def _registry():
    global _REGISTRY
    if _REGISTRY is None:
        from referencing import Registry, Resource
        res = [Resource.from_contents(schema(k)) for k in ("common",) + KINDS]
        _REGISTRY = Registry().with_resources((r.contents["$id"], r) for r in res)
    return _REGISTRY


def _structure(kind, doc):
    import jsonschema
    v = jsonschema.Draft202012Validator(schema(kind), registry=_registry())
    return ["%s: %s" % ("/".join(str(p) for p in e.absolute_path) or "(top)", e.message)
            for e in sorted(v.iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))]


def validate(kind, doc):
    """Raise SchemaError unless doc follows the contract of this kind (structure, then meaning)."""
    if kind not in KINDS:
        raise ValueError("unknown kind %r (one of %s)" % (kind, ", ".join(KINDS)))
    problems = _structure(kind, doc)
    if not problems:
        problems = _MEANING.get(kind, lambda d: [])(doc)
    if problems:
        raise SchemaError(kind, problems)
    return doc


def _board_files(board, folder):
    """A board.toml's paths are relative to its folder: the board, netlist and mechanical export become absolute
    paths; the MCUs' pin files are named as pcbweave.snapshot.pin_file_name says."""
    from .. import snapshot
    for key in ("kicad_board", "netlist"):
        if key in board:
            board[key] = str(folder / board[key])
    board["mechanics"]["source"] = str(folder / board["mechanics"]["source"])
    snapshot.name_pin_files(board.get("mcu", {}).values(), folder)


def _pinmap_files(pinmap, folder):
    from .. import snapshot
    snapshot.name_pin_files(pinmap["parts"].values(), folder)


# the kinds that name other files, and how their names are found from the file's folder once it is read
_NAMED_FILES = {"board": _board_files, "pinmap": _pinmap_files}


def load(kind, path):
    """Read a file of this kind and validate it (board.toml and targets.toml are read as TOML). The files it names
    by a relative path are found from its folder (_NAMED_FILES)."""
    if kind in TOML_KINDS:
        import tomllib
        with open(path, "rb") as f:
            doc = validate(kind, tomllib.load(f))
    else:
        with open(path) as f:
            doc = validate(kind, json.load(f))
    if kind in _NAMED_FILES:
        _NAMED_FILES[kind](doc, pathlib.Path(path).resolve().parent)
    return doc


def load_board(path):
    return load("board", path)


def validate_snapshot(snap):
    return validate("snapshot", snap)


# ---------------------------------------------------------------- meaning checks, one per kind


OUTER_LAYER = {"F": "F.Cu", "B": "B.Cu"}          # a face's outer copper layer (KiCad's names)
COPPER_PAD_KINDS = ("smd", "connector")           # pads with copper on one outer layer and no hole


def _snapshot_layers(s, tech):
    out = []
    names = [l["name"] for l in s["layers"]]
    if names != list(tech["stackup"]["copper_layers"]):
        out.append("layers %s differ from the technology's stack-up %s" % (names, tech["stackup"]["copper_layers"]))
    for k, l in enumerate(s["layers"]):
        face = "F" if k == 0 else "B" if k == len(names) - 1 else None
        if l["face"] != face:
            out.append("layer %s: face %s, but its place in the stack makes it %s" % (l["name"], l["face"], face))
    for l in s["layers"]:
        on = sorted({z["net"] for z in s["copper_zones"] if l["name"] in z["layers"] and z["net"]})
        if l["role"] == "plane" and on and [l["plane_net"]] != on:      # with no zone yet: the intent's net, or null
            out.append("layer %s: a plane layer's plane_net is the net of its copper zones %s, not %s"
                       % (l["name"], on, l["plane_net"]))
        if l["role"] != "plane" and l["plane_net"] is not None:
            out.append("layer %s: only a plane layer has a plane_net" % l["name"])
    planes = {l["plane_net"] for l in s["layers"] if l["plane_net"]}
    if set(s["plane_nets"]) != planes:
        out.append("plane_nets %s differ from the plane layers' nets %s" % (s["plane_nets"], sorted(planes)))
    return out


def _snapshot_part(S, ref, p, known):
    from ..geometry.items import EXACT_SHAPES
    out = []
    if p["courtyard"] != S.canonical(p["courtyard"]):
        out.append("%s: courtyard not in canonical form (pcbweave.snapshot.canonical)" % ref)
    for poly in p["paste"]:
        if poly != S.canonical(poly):
            out.append("%s: a paste opening is not in canonical form" % ref)
    if p["fixed"] != (p["fixed_reason"] is not None):
        out.append("%s: fixed is %s but fixed_reason is %s (a fixed part says why, a free one has no reason)"
                   % (ref, p["fixed"], p["fixed_reason"]))
    if p["through_hole"] != any(q["drill"] for q in p["pads"]):
        out.append("%s: through_hole must say whether some pad has a drill" % ref)
    own, far = OUTER_LAYER[p["face"]], OUTER_LAYER["B" if p["face"] == "F" else "F"]
    for i, q in enumerate(p["pads"]):
        name = "%s pad %d (%s)" % (ref, i, q["number"])
        if q["outline"] != S.canonical(q["outline"]):
            out.append("%s: outline not in canonical form" % name)
        bx, by = S.to_board(p, q["at"])
        if abs(bx - q["x"]) > FRAME_TOL or abs(by - q["y"]) > FRAME_TOL:
            out.append("%s: board position %s is not the frame rule's %s" % (name, [q["x"], q["y"]], [bx, by]))
        if q["layers"] and q["shape"] in EXACT_SHAPES:
            middle = [(min(c) + max(c)) / 2.0 for c in zip(*q["outline"])]
            if any(abs(m - a) > FRAME_TOL for m, a in zip(middle, q["at"])):
                out.append("%s: the middle of its copper is %s, not 'at' %s: export the board again" % (name, middle, q["at"]))
        if not set(q["layers"]) <= known:
            out.append("%s: unknown layers %s" % (name, q["layers"]))
        if q["kind"] in COPPER_PAD_KINDS:
            side = far if q["other_face"] else own
            if q["layers"] != [side]:
                out.append("%s: an %s pad of a part on %s with other_face %s has copper on %s only, not %s"
                           % (name, q["kind"], p["face"], q["other_face"], side, q["layers"]))
            if q["drill"] is not None:
                out.append("%s: an %s pad has no drill" % (name, q["kind"]))
        elif q["other_face"]:
            out.append("%s: only an smd or connector pad can be on the other face" % name)
        if q["kind"] == "pth":
            if q["drill"] is None or not q["layers"]:
                out.append("%s: a pth pad has a drill and copper layers" % name)
        elif q["kind"] == "npth":
            if q["drill"] is None or q["layers"] or q["net"] is not None:
                out.append("%s: an npth pad is a hole: a drill, no copper layers, no net" % name)
    return out


def _snapshot(s):
    from .. import snapshot as S
    out = []
    try:
        tech = technology.resolve(s["technology"])
    except (OSError, ValueError) as e:
        return ["technology %s: %s" % (s["technology"], e)]
    out += _snapshot_layers(s, tech)
    names = [l["name"] for l in s["layers"]]
    known = set(names)
    for ref, p in s["parts"].items():
        out += _snapshot_part(S, ref, p, known)
        for i, q in enumerate(p["pads"]):
            if q["net"] is not None and q["net"] not in s["nets"]:
                out.append("%s pad %d: net %s is not in nets" % (ref, i, q["net"]))
    classes = set(tech["classes"])
    carried = {}
    for ref, p in s["parts"].items():
        for i, q in enumerate(p["pads"]):
            if q["net"]:
                carried.setdefault(q["net"], []).append([ref, i])
    for name, n in s["nets"].items():
        if n["class"] not in classes:
            out.append("net %s: class %s is not in the technology (%s)" % (name, n["class"], sorted(classes)))
        if sorted(map(tuple, n["pads"])) != sorted(map(tuple, carried.get(name, []))):
            out.append("net %s: lists pads %s, but the pads carrying it are %s"
                       % (name, sorted(map(tuple, n["pads"])), sorted(map(tuple, carried.get(name, [])))))
    for name in s["unrouted"] or ():
        if name not in s["nets"]:
            out.append("unrouted: %s is not a net" % name)
    for k, t in enumerate(s["tracks"]):
        if t["layer"] not in known:
            out.append("track %d: unknown layer %s" % (k, t["layer"]))
        if t["net"] is not None and t["net"] not in s["nets"]:
            out.append("track %d: net %s is not in nets" % (k, t["net"]))
    for k, v in enumerate(s["vias"]):
        if not set(v["layers"]) <= known:
            out.append("via %d: unknown layers %s" % (k, v["layers"]))
            continue
        if names.index(v["layers"][0]) >= names.index(v["layers"][1]):
            out.append("via %d: span %s is not [top, bottom] in stack order" % (k, v["layers"]))
        if v["via_type"] is not None:
            t = tech["via_types"].get(v["via_type"])
            if t is None or abs(t["diameter"] - v["diameter"]) > FRAME_TOL or abs(t["drill"] - v["drill"]) > FRAME_TOL \
                    or list(t["layers"]) != list(v["layers"]):
                out.append("via %d: via_type %s does not match its size %s/%s and span %s"
                           % (k, v["via_type"], v["diameter"], v["drill"], v["layers"]))
        if v["net"] is not None and v["net"] not in s["nets"]:
            out.append("via %d: net %s is not in nets" % (k, v["net"]))
    for z in s["keepouts"] + s["copper_zones"] + [dict(d, name=kind) for kind in ("drawings", "mask_openings") for d in s.get(kind, [])]:
        if not set(z["layers"]) <= known:
            out.append("zone %r: unknown layers %s" % (z["name"], z["layers"]))
        if (z["part"] is None) != (z["local"] is None):
            out.append("zone %r: a part's area has both 'part' and 'local', a board's area neither" % z["name"])
        elif z["part"] is not None:
            p = s["parts"].get(z["part"])
            if p is None:
                out.append("zone %r: part %s is not on the board" % (z["name"], z["part"]))
            elif not S.same_polygon(z["polygon"], [list(S.to_board(p, q)) for q in z["local"]], FRAME_TOL):
                out.append("zone %r of %s: polygon is not to_board(part, local): moved without place_part()?"
                           % (z["name"], z["part"]))
    for z in s["copper_zones"] + [dict(d, name="(a drawing)") for d in s.get("drawings", [])]:
        if z["net"] is not None and z["net"] not in s["nets"]:
            out.append("copper zone %r: net %s is not in nets" % (z["name"], z["net"]))
    return out


def _leaves(d, prefix=""):
    for k, v in d.items():
        path = prefix + k
        if isinstance(v, dict):
            yield from _leaves(v, path + ".")
        else:
            yield path, v


def _technology(t):
    out = []
    origins = t.get("origins", {})
    for path, v in _leaves({k: t[k] for k in ("stackup", "rules", "classes", "via_types") if k in t}):
        if path not in origins:
            out.append("%s has no origin" % path)
    for path in origins:
        if path not in dict(_leaves({k: t[k] for k in ("stackup", "rules", "classes", "via_types") if k in t})):
            out.append("origin for %s, which has no value" % path)
    if t["kind"] in ("base", "resolved"):
        vt = t.get("via_types", {})
        for name, c in t.get("classes", {}).items():
            if c.get("via_type") not in vt:
                out.append("class %s: via_type %s is not offered" % (name, c.get("via_type")))
        layers = t["stackup"]["copper_layers"]
        for name, v in vt.items():
            if not set(v["layers"]) <= set(layers):
                out.append("via type %s spans layers outside the stack-up" % name)
            if v["drill"] >= v["diameter"]:
                out.append("via type %s: drill not smaller than its diameter" % name)
    return out


def _board(b):
    out = []
    parts_in = {}
    for name, isl in b.get("islands", {}).items():
        for ref in isl["parts"]:
            if ref in parts_in:
                out.append("%s is in islands %s and %s" % (ref, parts_in[ref], name))
            parts_in[ref] = name
    for row in b.get("rows", []):
        if len(set(row["parts"])) != len(row["parts"]):
            out.append("row %s repeats a part" % row["name"])
    for ref, mcu in b.get("mcu", {}).items():
        nets = [s["net"] for s in mcu.get("signals", [])]
        if len(set(nets)) != len(nets):
            out.append("mcu.%s.signals lists a net twice" % ref)
        pins = [s["pin"] for s in mcu.get("signals", []) if "pin" in s]
        if len(set(pins)) != len(pins):
            out.append("mcu.%s.signals fixes two signals on one pin" % ref)
    ids = [r["id"] for r in b.get("routes", [])]
    if len(set(ids)) != len(ids):
        out.append("routes: an id repeats")
    escaped = {r["part"] for r in b.get("routes", []) if r["kind"] == "escape"}
    for r in b.get("rules", {}).get("pad_clearance", []):
        if r["part"] not in escaped:
            out.append("rules.pad_clearance: %s has no escape route: the router keeps every track and via, its pads' "
                       "own nets included, %s mm off its pads, so each pad needs a locked way out" % (r["part"],
                                                                                                    r["clearance"]))
    numbers = {k for k, v in b["placement"].items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    missing = sorted(numbers - set(b["placement"]["origins"]))
    if missing:
        out.append("placement: no origin for %s" % ", ".join(missing))
    for ref in b["placement"].get("external_parts", []):
        if ref not in parts_in:
            out.append("placement.external_parts: %s is in no island" % ref)
    try:
        tech = technology.resolve(b["technology"])
    except (OSError, ValueError) as e:
        return out + ["technology %s: %s" % (b["technology"], e)]
    for cls, layers in b.get("rules", {}).get("class_layers", {}).items():
        if cls not in tech["classes"]:
            out.append("rules.class_layers: %s is not a class of the technology" % cls)
        if not set(layers) <= set(tech["stackup"]["copper_layers"]):
            out.append("rules.class_layers.%s: layers %s are not all in the stack-up" % (cls, layers))
    for cls in b.get("rules", {}).get("classes", {}):
        if cls not in tech["classes"]:
            out.append("rules.classes: %s is not a class of the technology" % cls)
    for r in b.get("routes", []):
        if r["kind"] == "stitching" and "via_type" in r and r["via_type"] not in tech["via_types"]:
            out.append("route %s: via type %s is not offered by the technology" % (r["id"], r["via_type"]))
    return out


def _fanout(t):
    out = []
    sites = {s["id"] for s in t["sites"]}
    options = [o["id"] for opts in t["pins"].values() for o in opts if "id" in o]
    ids = [s["id"] for s in t["sites"]] + options
    if len(set(ids)) != len(ids):
        out.append("a site or option id repeats")
    for pin, opts in t["pins"].items():
        for o in opts:
            if o["site"] is not None and o["site"] not in sites:
                out.append("pin %s: unknown site %s" % (pin, o["site"]))
            if "joins" in o and o["site"] is not None:
                out.append("pin %s: option %s joins pad %s and has a via site too" % (pin, o.get("id"), o["joins"]))
            if "stops" in o and (o["site"] is not None or "joins" in o or o["stops"] != sorted(o["stops"])):
                out.append("pin %s: option %s has stops but is not a lane, or they are not shortest first"
                           % (pin, o.get("id")))
    for a, b in t.get("conflicts", []):
        if a not in ids or b not in ids:
            out.append("conflict %s/%s names an unknown site or option" % (a, b))
    return out


def _pinmap(p):
    out = []
    for ref, m in p["parts"].items():
        pins = [a["pin"] for a in m["assignments"]]
        if len(set(pins)) != len(pins):
            out.append("%s: a pin carries two nets" % ref)
        nets = [a["net"] for a in m["assignments"]]
        if len(set(nets)) != len(nets):
            out.append("%s: a signal is on two pins" % ref)
        if set(pins) & set(m.get("unused", [])):
            out.append("%s: a pin is both assigned and unused" % ref)
    return out


def _access(a):
    out = []
    ids = [s["id"] for s in a["sites"]]
    if len(set(ids)) != len(ids):
        out.append("a site id repeats")
    by_id = {s["id"]: s for s in a["sites"]}
    for s in a["sites"]:
        if s["status"] == "assigned" and s["net"] is None:
            out.append("site %s: assigned without a net" % s["id"])
        if s["via_type"] is None and s["stub"]["points"][-1] != s["at"]:
            out.append("site %s: a lane (no via) whose stub does not end at its `at`" % s["id"])
        onto = s.get("onto")
        if onto is not None:
            if s["via_type"] is not None or s["status"] != "assigned":
                out.append("site %s: only an assigned site with no via of its own joins `onto` another" % s["id"])
            target = by_id.get(onto)
            if target is None or target["via_type"] is None or target["status"] != "assigned" \
                    or target["net"] != s["net"]:
                out.append("site %s: `onto` must name an assigned site of its net that has a via" % s["id"])
        elif s["via_type"] is None and s["status"] == "assigned" and len(s["serves"]) < 2:
            out.append("site %s: an open lane (no via, one pad) is room held free: it stays reserved" % s["id"])
    return out


def _zones(z):
    out = []
    names = [x["name"] for x in z["zones"]]
    if len(set(names)) != len(names):
        out.append("a zone name repeats")
    seen = {}
    for x in z["zones"]:
        for i in x["islands"]:
            if i in seen:
                out.append("island %s is in zones %s and %s" % (i, seen[i], x["name"]))
            seen[i] = x["name"]
    fills = z.get("island_target_fill", {})
    for x in z["zones"]:
        if "target_fill" in x and all(i in fills for i in x["islands"]) and fills and \
                abs(x["target_fill"] - min(fills[i] for i in x["islands"])) > FILL_TOL:
            out.append("zone %s: target_fill %s is not the lowest of its islands' %s"
                       % (x["name"], x["target_fill"], {i: fills[i] for i in x["islands"]}))
        if "fill" in x and "area" in x and "demand" in x and x["area"] > 0:
            want = (x["demand"].get("parts", 0) + x["demand"].get("reservations", 0)) / x["area"]
            if abs(want - x["fill"]) > FILL_TOL:
                out.append("zone %s: fill %s is not (parts + reservations) / area = %.4f" % (x["name"], x["fill"], want))
    return out


def _prices(p):
    out = []
    ny, nx = p["shape"]
    for lay, arrays in p["layers"].items():
        for name, arr in arrays.items():
            if len(arr) != ny or any(len(row) != nx for row in arr):
                out.append("%s.%s is not %d rows of %d" % (lay, name, ny, nx))
            elif any(not math.isfinite(v) or v < 0 for row in arr for v in row):
                out.append("%s.%s has a negative or non-finite value" % (lay, name))
    return out


def _report(r):
    out = []
    names = [c["check"] for c in r["checks"]]
    if len(set(names)) != len(names):
        out.append("a check appears twice")
    for c in r["checks"]:
        if c["status"] == "pass" and any(f["severity"] == "error" for f in c["findings"]):
            out.append("check %s passes with an error finding" % c["check"])
    return out


def _preroutes(p):
    out = []
    for z in p.get("zones", []):
        if len(set(z["layers"])) != len(z["layers"]):
            out.append("zone %s: a layer repeats" % z["name"])
    return out


def _targets(t):
    out = []
    ids = [x["id"] for x in t["targets"]]
    if len(set(ids)) != len(ids):
        out.append("a target id repeats")
    for x in t["targets"]:
        if x["metric"].endswith("_vs_baseline") != ("baseline" in x):
            out.append("target %s: a *_vs_baseline metric names a baseline, and only such a metric" % x["id"])
    return out


def _median(values):
    v = sorted(values)
    n = len(v)
    return float(v[n // 2]) if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2.0


def campaign_stats(runs):
    """The statistics of a campaign's runs (campaign.json 'stats'): what the validator expects there."""
    finals = [r["unrouted"] for r in runs]
    failing = {}
    for r in runs:
        for net in r["unrouted_nets"]:
            failing[net] = failing.get(net, 0) + 1
    rounds = sorted({x["round"] for r in runs for x in r["rounds"]})
    by_round = []
    for k in rounds:
        at = [x["unrouted"] for r in runs for x in r["rounds"] if x["round"] == k]
        by_round.append({"round": k, "median_unrouted": _median(at), "min_unrouted": min(at)})
    return {"runs": len(runs), "median_unrouted": _median(finals), "min_unrouted": min(finals),
            "complete_share": round(sum(1 for f in finals if f == 0) / len(finals), SHARE_DECIMALS),
            "net_failure_share": {n: round(c / len(runs), SHARE_DECIMALS) for n, c in sorted(failing.items())},
            "by_round": by_round}


def _campaign(c):
    out = []
    numbers = [r["run"] for r in c["runs"]]
    if len(set(numbers)) != len(numbers):
        out.append("a run number repeats")
    for r in c["runs"]:
        last = r.get("completion") or r["rounds"][-1]
        if (r["unrouted"], r["unrouted_nets"]) != (last["unrouted"], last["unrouted_nets"]):
            out.append("run %d: its result is not its completion's, or its last round's where it has none" % r["run"])
        if r["complete"] != (r["unrouted"] == 0):
            out.append("run %d: complete must say unrouted == 0" % r["run"])
        for x in r["rounds"]:
            if sum(x["unrouted_nets"].values()) != x["unrouted"]:
                out.append("run %d round %d: unrouted %d is not the sum over its nets" % (r["run"], x["round"], x["unrouted"]))
        if [x["round"] for x in r["rounds"]] != list(range(1, len(r["rounds"]) + 1)):
            out.append("run %d: rounds are not numbered 1, 2, ..." % r["run"])
    if not out and c["stats"] != campaign_stats(c["runs"]):
        out.append("stats are not those of the runs (pcbweave.schemas.campaign_stats): %s" % campaign_stats(c["runs"]))
    return out


def _oracle(o):
    out = []
    missing = sorted(set(o["unfittable"]) - set(o["nets"]))
    if missing:
        out.append("unfittable nets not in nets: %s" % missing)
    return out


_MEANING = {"snapshot": _snapshot, "technology": _technology, "board": _board, "fanout": _fanout,
            "pinmap": _pinmap, "access": _access, "zones": _zones, "prices": _prices, "report": _report,
            "preroutes": _preroutes, "targets": _targets, "campaign": _campaign, "oracle": _oracle}

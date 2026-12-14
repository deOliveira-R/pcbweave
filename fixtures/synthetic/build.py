"""The four tiny synthetic boards and the example decision files that go with them (package environment, no KiCad):

    .venv/bin/python fixtures/synthetic/build.py

Each board is described by hand below (parts, positions, nets, copper) and written as a full snapshot, so the
hard cases stay readable here and exact in the JSON. Every board is 20 x 20 mm, four layers, GND plane on In1,
technology baseline_4layer (through vias 0.6/0.3 only).

- qfn16_lower_face: a 16-pin QFN on the lower face (B) with nets to parts on both faces.
- plane_pads: GND pads on both faces that must reach the In1 plane, one of them beside a no-via keep-out.
- locked_wall: a locked VCC track rings a SIG pad on B, so SIG cannot leave on its own layer and no via fits inside.
- overfull_zone: an island of ten 0603 parts given a 4 x 4 mm zone (zones.json): about 2.7 times too full.

plane_pads also has a cut-out (a 2 x 1.5 mm hole inside the outline). Every pad has paste equal to its copper. A
board's 'unrouted' is counted here the way the exporter counts it: per net, the groups of pads its copper joins, less
one (no zone touches a pad on these boards).
"""
import json
import pathlib

from pcbweave import schemas, snapshot as S
from pcbweave.oracle.model import digest
from pcbweave.schemas import technology as TECHNOLOGY

HERE = pathlib.Path(__file__).resolve().parent
SIZE = 20.0                       # board side, mm
TECH = {"base": "baseline_4layer", "options": []}
LAYERS = [{"name": "F.Cu", "face": "F", "role": "signal", "plane_net": None},
          {"name": "In1.Cu", "face": None, "role": "plane", "plane_net": "GND"},
          {"name": "In2.Cu", "face": None, "role": "signal", "plane_net": None},
          {"name": "B.Cu", "face": "B", "role": "signal", "plane_net": None}]
OUTLINE = [[0.0, 0.0], [SIZE, 0.0], [SIZE, SIZE], [0.0, SIZE]]
RESOLVED = TECHNOLOGY.resolve({"base": "baseline_4layer", "options": []})
PLANE_CLEARANCE = RESOLVED["rules"]["plane_clearance"]
CUTOUT = (2.0, 1.5, 15.0, 10.0)   # plane_pads' hole: width, height, centre x, centre y (clear of every courtyard)
# 0603 (KiCad R_0603_1608Metric): pads 0.8 x 0.95 at +-0.825, courtyard +-1.48 x +-0.73
R0603_PAD, R0603_AT, R0603_CRT = (0.8, 0.95), 0.825, (1.48, 0.73)
# QFN-16 3 x 3 mm, 0.5 mm pitch (KiCad QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm): pads 0.25 x 0.7 at 1.475 from the centre,
# exposed pad 1.7 x 1.7, courtyard +-2.1. Pin 1 top of the left side, counter-clockwise.
QFN_PITCH, QFN_ROW, QFN_PAD, QFN_EP, QFN_CRT = 0.5, 1.475, (0.25, 0.7), 1.7, 2.1


def rect(w, h, cx=0.0, cy=0.0):
    return [[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2], [cx + w / 2, cy + h / 2], [cx - w / 2, cy + h / 2]]


def pad(number, net, at, size, rotation=0.0):
    w, h = size if rotation % 180 == 0 else (size[1], size[0])
    return {"number": number, "net": net, "kind": "smd", "shape": "rect", "size": list(size), "rotation": rotation,
            "at": list(at), "x": 0.0, "y": 0.0, "layers": [], "drill": None, "outline": S.canonical(rect(w, h, *at)),
            "other_face": False}


def part(footprint, value, face, x, y, rotation, pads, crt, island=None):
    p = {"footprint": footprint, "value": value, "face": face, "x": x, "y": y, "rotation": rotation, "fixed": False,
         "fixed_reason": None, "island": island, "courtyard": S.canonical(rect(2 * crt[0], 2 * crt[1])),
         "courtyard_source": "courtyard", "through_hole": False, "pads": pads,
         "paste": sorted(q["outline"] for q in pads)}
    for q in p["pads"]:
        q["layers"] = [S.FRONT_COPPER if face == "F" else S.BACK_COPPER]
        q["x"], q["y"] = S.to_board(p, q["at"])
    return p


def r0603(face, x, y, rotation, net1, net2, island=None, value="1k"):
    return part("R_0603_1608Metric", value, face, x, y, rotation,
                [pad("1", net1, (-R0603_AT, 0.0), R0603_PAD), pad("2", net2, (R0603_AT, 0.0), R0603_PAD)], R0603_CRT, island)


def qfn16(face, x, y, rotation, nets, ep_net):
    """nets: 16 net names (or None) for pins 1..16."""
    pads = []
    for k in range(16):
        side, i = divmod(k, 4)
        o = (i - 1.5) * QFN_PITCH
        at, rot = [((-QFN_ROW, o), 0.0), ((o, QFN_ROW), 90.0), ((QFN_ROW, -o), 0.0), ((-o, -QFN_ROW), 90.0)][side]
        pads.append(pad(str(k + 1), nets[k], at, (QFN_PAD[1], QFN_PAD[0]), rot))
    pads.append(pad("17", ep_net, (0.0, 0.0), (QFN_EP, QFN_EP)))
    return part("QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm", "MCU16", face, x, y, rotation, pads, (QFN_CRT, QFN_CRT), "core")


def unrouted(parts, tracks):
    """{net: groups of its pads that its tracks do not join, less one}: a track joins a pad when an end lies in it,
    and another track when they share an end (the synthetic boards have no vias and no zone touches a pad)."""
    nodes = [("pad", q, S.pad_outline(p, q)) for _, p in sorted(parts.items()) for q in p["pads"] if q["net"]]
    nodes += [("track", t, None) for t in tracks]
    group = list(range(len(nodes)))

    def root(i):
        while group[i] != i:
            i = group[i]
        return i
    for i, (ki, a, pa) in enumerate(nodes):
        for j, (kj, b, pb) in enumerate(nodes[:i]):
            if a["net"] != b["net"] or ki == kj == "pad":
                continue
            ends = [a["start"], a["end"]] if ki == "track" else [b["start"], b["end"]]
            other = (b, pb) if ki == "track" else (a, pa)
            joined = (any(S.inside(e, other[1]) for e in ends) if other[1] is not None
                      else any(e in (other[0]["start"], other[0]["end"]) for e in ends))
            if joined:
                group[root(i)] = root(j)
    out = {}
    for i, (kind, item, _) in enumerate(nodes):
        if kind == "pad":
            out.setdefault(item["net"], set()).add(root(i))
    return {net: len(g) - 1 for net, g in sorted(out.items()) if len(g) > 1}


def board(name, parts, classes=None, tracks=(), vias=(), keepouts=(), cutouts=()):
    nets = {}
    for ref, p in sorted(parts.items()):
        for i, q in enumerate(p["pads"]):
            if q["net"]:
                nets.setdefault(q["net"], {"class": (classes or {}).get(q["net"], "Default"), "pads": []})["pads"].append([ref, i])
    for t in list(tracks) + list(vias):
        nets.setdefault(t["net"], {"class": (classes or {}).get(t["net"], "Default"), "pads": []})
    nets.setdefault("GND", {"class": "Power", "pads": []})
    return {"schema": S.SCHEMA, "units": "mm", "source": {"board": "synthetic: " + name, "kicad_version": "none (hand-written)"},
            "technology": TECH, "intent": None, "outline": OUTLINE, "cutouts": [list(c) for c in cutouts],
            "layers": LAYERS, "keepouts": [dict(k, part=None, local=None) for k in keepouts],
            "copper_zones": [{"name": "GND plane", "net": "GND", "layers": ["In1.Cu"], "polygon": OUTLINE, "priority": 0,
                              "clearance": PLANE_CLEARANCE, "pad_connection": "thermal", "part": None, "local": None}],
            "parts": parts, "nets": dict(sorted(nets.items())), "plane_nets": ["GND"], "tracks": list(tracks),
            "vias": list(vias), "unrouted": unrouted(parts, tracks)}


def qfn16_lower_face():
    nets = ["A1", "A2", "GND", "A4", "B1", "B2", "B3", "B4", "VCC", "C2", "C3", "C4", "D1", "D2", "D3", "D4"]
    parts = {"U1": qfn16("B", 10.0, 10.0, 90.0, nets, "GND")}
    # upper-face partners: these pins must change face (a via each); lower-face partners: they stay on B
    for k, (net, face, x, y, rot) in enumerate([("A1", "F", 4.0, 6.0, 90.0), ("A2", "F", 4.0, 9.0, 90.0),
                                                 ("A4", "F", 4.0, 14.0, 90.0), ("B1", "B", 7.0, 16.0, 0.0),
                                                 ("B2", "B", 10.0, 16.0, 0.0), ("B3", "F", 13.0, 16.0, 0.0),
                                                 ("B4", "F", 16.0, 15.0, 0.0), ("C2", "F", 16.0, 9.0, 90.0),
                                                 ("C3", "B", 16.0, 6.0, 90.0), ("C4", "B", 13.0, 4.0, 0.0),
                                                 ("D1", "F", 10.0, 3.0, 0.0), ("D2", "F", 7.0, 3.0, 0.0),
                                                 ("D3", "B", 4.0, 3.0, 0.0), ("D4", "F", 16.0, 3.0, 0.0)]):
        parts["R%d" % (k + 1)] = r0603(face, x, y, rot, net, "GND")
    parts["C1"] = r0603("B", 14.0, 12.5, 0.0, "VCC", "GND", value="100n")
    return board("qfn16_lower_face", parts, {"GND": "Power", "VCC": "Power"})


def plane_pads():
    parts = {"C%d" % (k + 1): r0603(face, x, y, rot, "VCC", "GND", value="100n")
             for k, (face, x, y, rot) in enumerate([("F", 5.0, 5.0, 0.0), ("F", 5.0, 10.0, 90.0), ("B", 10.0, 5.0, 180.0),
                                                    ("B", 10.0, 10.0, 270.0), ("F", 15.0, 15.0, 0.0), ("B", 15.0, 5.0, 0.0)])}
    # the last GND pad (C6 pad 2 on B, at x 15.825) is boxed by a no-via keep-out on every layer: it needs a stub out
    keep = {"name": "no vias", "layers": ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"], "polygon": rect(3.0, 3.0, 15.5, 5.0),
            "forbids": ["vias"]}
    return board("plane_pads", parts, {"GND": "Power", "VCC": "Power"}, keepouts=[keep], cutouts=[rect(*CUTOUT)])


WALL_W = 0.2        # the locked VCC ring's track width
WALL_GAP = 0.35     # ring centreline to the walled pad's edge: no 0.6 mm via fits between them at 0.15 mm clearance


def locked_wall():
    parts = {"R1": r0603("B", 6.0, 10.0, 0.0, "VCC", "SIG"), "R2": r0603("B", 14.0, 10.0, 0.0, "SIG", "GND"),
             "R3": r0603("B", 6.0, 15.0, 0.0, "VCC", "GND")}
    px, py = parts["R1"]["pads"][1]["x"], parts["R1"]["pads"][1]["y"]
    hw, hh = R0603_PAD[0] / 2 + WALL_GAP, R0603_PAD[1] / 2 + WALL_GAP
    ring = [[px - hw, py - hh], [px + hw, py - hh], [px + hw, py + hh], [px - hw, py + hh], [px - hw, py - hh]]
    tracks = [{"net": "VCC", "layer": "B.Cu", "width": WALL_W, "start": [S.r6(a[0]), S.r6(a[1])], "end": [S.r6(b[0]), S.r6(b[1])],
               "locked": True} for a, b in zip(ring, ring[1:])]
    return board("locked_wall", parts, {"GND": "Power", "VCC": "Power"}, tracks=tracks)


OVERFULL_ZONE = 4.0   # mm, side of the crowd island's zone


def overfull_zone():
    parts = {"R%d" % (k + 1): r0603("F", 2.5 + 3.2 * (k % 5), 3.0 + 1.6 * (k // 5), 0.0, "N%d" % k, "N%d" % (k + 1),
                                    island="crowd") for k in range(10)}
    zones = {"schema": "pcbweave-zones/1", "source": "synthetic: overfull_zone",
             "zones": [{"name": "crowd", "face": "F", "polygon": rect(OVERFULL_ZONE, OVERFULL_ZONE, 6.0, 6.0),
                        "islands": ["crowd"], "target_fill": 0.6}]}
    return board("overfull_zone", parts), zones


STUB_W = RESOLVED["classes"]["Fine"]["track_width"]     # fan-out stubs at the Fine class width
OWN_REACH = 1.6     # an own-layer lane runs out to 1.6 times the pad's distance from the centre (chosen for the example)


def seg_distance(p, a, b):
    """Distance from point p to segment ab."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return ((a[0] + t * dx - p[0]) ** 2 + (a[1] + t * dy - p[1]) ** 2) ** 0.5


def fanout_template():
    """A fan-out template for the QFN-16: one ring of via sites just outside each pad row, a straight stub to each."""
    ring = QFN_ROW + 1.1          # mm from the centre: pad tip 1.825 + 0.3 via radius + 0.15 clearance, rounded up
    sites, pins = [], {}
    for k in range(16):
        side, i = divmod(k, 4)
        o = (i - 1.5) * QFN_PITCH * 2      # every second pitch: neighbouring sites of 0.6 mm cannot sit 0.5 mm apart
        at = [(-ring, o), (o, ring), (ring, -o), (-o, -ring)][side]
        pad_at = [(-QFN_ROW, (i - 1.5) * QFN_PITCH), ((i - 1.5) * QFN_PITCH, QFN_ROW), (QFN_ROW, -(i - 1.5) * QFN_PITCH),
                  (-(i - 1.5) * QFN_PITCH, -QFN_ROW)][side]
        sid = "s%d" % (k + 1)
        sites.append({"id": sid, "at": [S.r6(at[0]), S.r6(at[1])], "via_type": "through_060", "ring": 0})
        pins[str(k + 1)] = [{"site": sid, "stub": [list(pad_at), [S.r6(at[0]), S.r6(at[1])]], "width": STUB_W},
                            {"id": "own%d" % (k + 1), "site": None,
                             "stub": [list(pad_at), [S.r6(pad_at[0] * OWN_REACH), S.r6(pad_at[1] * OWN_REACH)]],
                             "width": STUB_W, "note": "leaves on its own layer"}]
    conflicts = [["s%d" % (4 * s + 1), "s%d" % (4 * ((s + 3) % 4) + 4)] for s in range(4)]   # corner sites of adjacent sides
    via, clearance = RESOLVED["via_types"]["through_060"]["diameter"], RESOLVED["rules"]["min_clearance"]
    for number, options in sorted(pins.items(), key=lambda kv: int(kv[0])):
        own = options[1]
        for site in sites:      # an own-layer lane that passes too close to another pin's site: both cannot be used
            if site["id"] != options[0]["site"] and \
                    seg_distance(site["at"], *own["stub"]) < via / 2 + STUB_W / 2 + clearance:
                conflicts.append([own["id"], site["id"]])
    return {"schema": "pcbweave-fanout/1", "name": "qfn16_3x3_p05_example",
            "description": "example only: one ring of 0.6/0.3 via sites around a 3 x 3 mm QFN-16",
            "footprints": ["QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm"], "via_types": ["through_060"], "sites": sites,
            "pins": pins, "conflicts": conflicts}


def prices():
    cell, n = 0.5, int(SIZE / 0.5)
    hot = [[1.0 if 8 <= i <= 12 and 8 <= j <= 12 else 0.0 for j in range(n)] for i in range(n)]
    return {"schema": "pcbweave-prices/1", "source": "synthetic example", "iteration": 0, "origin": [0.0, 0.0], "cell": cell,
            "shape": [n, n], "layers": {"F.Cu": {"price": hot}, "B.Cu": {"price": [[0.0] * n for _ in range(n)]}}}


def report():
    return {"schema": "pcbweave-report/1", "board": "synthetic: locked_wall", "technology": "baseline_4layer",
            "checks": [{"check": "locked_cut", "owner": "G", "status": "fail", "seconds": 0.01,
                        "summary": "1 net cut off by locked copper", "metrics": {"nets_cut": 1},
                        "findings": [{"severity": "error", "code": "locked_cut.walled",
                                      "message": "SIG at R1 pad 2 is ringed by locked VCC copper on B.Cu",
                                      "where": {"part": "R1", "pad": ["R1", 1], "net": "SIG", "layer": "B.Cu"}}]}]}


def campaign():
    """An example campaign on locked_wall: three seeded runs of two rounds; SIG, walled in, fails in every run."""
    finals = [{"SIG": 1}, {"SIG": 1, "VCC": 1}, {"SIG": 1}]
    runs = []
    for k, last in enumerate(finals):
        first = dict(last, GND=1)
        rounds = [{"round": 1, "passes": 12, "unrouted": sum(first.values()), "unrouted_nets": first, "seconds": 4.0,
                   "violations": 0, "warnings": []},
                  {"round": 2, "passes": 5, "unrouted": sum(last.values()), "unrouted_nets": last, "seconds": 2.0}]
        runs.append({"run": k, "seed": 1000 + k, "variation": {"net_order": "shuffled with the run's seed"},
                     "rounds": rounds, "unrouted": sum(last.values()), "unrouted_nets": last, "complete": False,
                     "seconds": 6.0, "log": "logs/run%d.log" % k})
    return {"schema": "pcbweave-campaign/1", "id": "example_locked_wall", "board": "synthetic: locked_wall",
            "created": "2026-12-03T00:00:00Z", "router": {"name": "freerouting", "version": "2.5.0",
                                                          "settings": {"rounds": 2, "max_passes": 80}},
            "input": {"snapshot": "snapshot.json", "technology": TECH, "decisions": {"preroutes": "decisions/preroutes.json"},
                      "dsn": "input.dsn"},
            "variation": {"seed": 1000, "kinds": ["net_order"], "why": "example"},
            "runs": runs, "stats": schemas.campaign_stats(runs), "note": "an example of the format, not a measurement"}


def oracle():
    """An example oracle verdict on locked_wall: SIG cannot leave R1 on B.Cu, so its global route overflows."""
    return {"schema": "pcbweave-oracle/1", "source": "example on synthetic: locked_wall", "digest": digest(locked_wall()),
            "seconds": 0.2, "iterations": 8,
            "score": 1.0, "prices": "prices.json",
            "nets": {"SIG": {"layers": ["B.Cu"], "length": 8.0, "vias": 0, "overflow": 1.0},
                     "VCC": {"layers": ["B.Cu"], "length": 5.0, "vias": 0, "overflow": 0.0},
                     "GND": {"layers": ["In1.Cu"], "length": 0.0, "vias": 2, "overflow": 0.0}},
            "unfittable": ["SIG"]}


def save(kind, doc, name):
    schemas.validate(kind, doc)
    (HERE / name).write_text(json.dumps(doc, indent=1) + "\n")


def main():
    save("snapshot", qfn16_lower_face(), "qfn16_lower_face.json")
    save("snapshot", plane_pads(), "plane_pads.json")
    save("snapshot", locked_wall(), "locked_wall.json")
    snap, zones = overfull_zone()
    save("snapshot", snap, "overfull_zone.json")
    save("zones", zones, "overfull_zone.zones.json")
    save("fanout", fanout_template(), "qfn16.fanout.json")
    save("prices", prices(), "prices.json")
    save("report", report(), "report.json")
    save("campaign", campaign(), "campaign.json")
    save("oracle", oracle(), "oracle.json")


if __name__ == "__main__":
    main()

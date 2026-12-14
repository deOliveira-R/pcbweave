"""The kernel against KiCad itself: probe vias on copies of the routed board1 board, judged by kicad-cli's DRC.

Needs KiCad. The board is the fixture's own (fixtures/board1_rev_c), copied into a temporary directory; nothing in
fixtures is written. About a minute. Run with -s to see every site:

    .venv/bin/python -m pytest -s -m kicad tests/geometry/test_kicad_drc.py

Set PCBWEAVE_GEOMETRY_WORKDIR to keep the board copies and DRC reports in a directory of your choice.
"""
import collections
import json
import math
import os
import pathlib
import random
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

from pcbweave import kicad as K, snapshot as S
from pcbweave.geometry import Kernel, sites
from pcbweave.schemas import technology as T

from .conftest import FIXTURES, BOARD1, BOARD1_PAD_CLEARANCE, read
from .reference import sample

pytestmark = [pytest.mark.kicad, pytest.mark.skipif(not K.available(), reason="KiCad's Python not installed")]

KICAD_CLI = os.environ.get("PCBWEAVE_KICAD_CLI", "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")
BOARD = FIXTURES / "board1_rev_c/board1_rev_c.kicad_pcb"       # the board of the BOARD1 snapshot
PROJECT_FILES = (".kicad_pcb", ".kicad_pro", ".kicad_dru")
SEED = 20261204
N_SAMPLED = 20            # probe vias sampled by stratum (reference.sample): on a routed board most are illegal
N_OPEN = 8                # probe vias on sites the kernel calls legal (the direction a planner relies on)
N_PAIRS = 7               # pairs of probe vias bracketing a limit the kernel found near other nets' items
N_SAME_PAIRS = 2          # ... at the hole-to-hole limit from a via of the probe's own net
N_HOLE_PAIRS = 2          # ... where the probe's copper meets another net's hole clearance (and nothing else)
N_KEEPOUT_PAIRS = 2       # ... at the boundary of a keep-out that forbids vias (and nothing else)
N_EDGE_PAIRS = 3          # ... near the edge, on a copy without the board's rule areas (on board1 the router's edge
#                           strip covers the edge, so KiCad's copper-to-edge rule is otherwise never the limit)
OPEN_BOX = 1.0            # mm: half side of the random box a legal site is picked from
SITE_STEP = 0.05          # mm: grid of those sites
BRACKET = 0.002           # mm: each of a pair sits this far inside or outside the limit
BOUNDARY_REACH = 1.5      # mm: how far along a random direction a limit is looked for
BISECT_STEPS = 30
WORKERS = 4               # DRC runs at once
FLATTEN_BAND = 0.005      # mm: see test_reference.FLATTEN_BAND
# KiCad violation types about the probe via that are not about where it stands: a lone via is "dangling" and leaves
# its net "unconnected"; neither is a clearance question
NOT_PLACEMENT = {"via_dangling", "unconnected_items"}


def _limit_pairs(k, pool, rng, n, rule=None):
    """n pairs of vias BRACKET either side of a limit found by bisection along a random direction from a pool site.
    rule: keep only pairs whose illegal member breaks this rule alone."""
    out = []
    for x in pool:
        if len(out) == 2 * n:
            break
        a = rng.uniform(0.0, 2.0 * math.pi)
        u = (math.cos(a), math.sin(a))

        def legal(t):
            return k.via((x["at"][0] + t * u[0], x["at"][1] + t * u[1]), x["via_type"], x["net"]).legal
        l0 = legal(0.0)
        if legal(BOUNDARY_REACH) == l0:
            continue
        lo, hi = 0.0, BOUNDARY_REACH
        for _ in range(BISECT_STEPS):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if legal(mid) == l0 else (lo, mid)
        pair = [dict(x, at=[S.r6(x["at"][0] + t * u[0]), S.r6(x["at"][1] + t * u[1])], stratum="limit:" + x["stratum"])
                for t in (hi - BRACKET, hi + BRACKET)]
        if rule is not None:
            broken = [{v.rule for v in k.via(y["at"], y["via_type"], y["net"]).violations} for y in pair]
            if {rule} not in broken:
                continue
        out += pair
    return out


def _same_net_pool(snap, tech, rng, n):
    """Sites on existing vias, for a via of that via's own net (moving out of it, hole to hole is the first limit)."""
    return [{"stratum": "via_same_net", "kind": "via", "net": v["net"], "via_type": rng.choice(sorted(tech["via_types"])),
             "at": list(v["at"])} for v in (rng.choice(snap["vias"]) for _ in range(n))]


def _open_sites(k, snap, tech, rng):
    """N_OPEN sites the kernel calls legal, each picked at random among the legal grid sites of a random box."""
    xs = [p[0] for p in snap["outline"]]
    ys = [p[1] for p in snap["outline"]]
    nets, vtypes = sorted(snap["nets"]), sorted(tech["via_types"])
    out = []
    while len(out) < N_OPEN:
        cx, cy = rng.uniform(min(xs), max(xs)), rng.uniform(min(ys), max(ys))
        net, vt = rng.choice(nets), rng.choice(vtypes)
        found = sites.in_region(k, [cx - OPEN_BOX, cy - OPEN_BOX, cx + OPEN_BOX, cy + OPEN_BOX], vt, net, SITE_STEP)
        if found:
            out.append({"stratum": "kernel_legal", "kind": "via", "net": net, "via_type": vt,
                        "at": list(rng.choice(found).at)})
    return out


def _via_net(board_text, uuid):
    """The net KiCad gave the via with this uuid when it loaded and saved the board."""
    i = board_text.find(uuid)
    start = board_text.rfind("(via", 0, i)
    m = re.search(r'\(net\s+("?)([^)"]*)\1\s*\)', board_text[start:i])
    return m.group(2) if m else None


def test_vias_agree_with_kicad_drc(tmp_path):
    work = pathlib.Path(os.environ.get("PCBWEAVE_GEOMETRY_WORKDIR") or tmp_path)
    work.mkdir(parents=True, exist_ok=True)
    snap = read(BOARD1)
    src = work / "board1.kicad_pcb"
    for ext in PROJECT_FILES:
        shutil.copyfile(BOARD.with_suffix(ext), src.with_suffix(ext))
    # the copy is the fixture's board: same vias, same tracks
    again = S.export(src, work / "again.json", ",".join([snap["technology"]["base"]] + snap["technology"]["options"]))
    assert [(v["at"], v["net"]) for v in again["vias"]] == [(v["at"], v["net"]) for v in snap["vias"]]
    assert len(again["tracks"]) == len(snap["tracks"])

    # the same board without its rule areas (strip.py, its own process): there the edge itself is the limit
    bare = work / "board1_no_rule_areas.kicad_pcb"
    if bare.exists():
        bare.unlink()
    K.strip(src, bare, "rule_areas")
    bare_snap = S.export(bare, work / "bare.json", ",".join([snap["technology"]["base"]] + snap["technology"]["options"]))

    tech = T.resolve(snap["technology"])
    kernels = {"full": Kernel(snap, tech, pad_clearance=BOARD1_PAD_CLEARANCE),
               "no_rule_areas": Kernel(bare_snap, tech, pad_clearance=BOARD1_PAD_CLEARANCE)}
    boards = {"full": src, "no_rule_areas": bare}
    k = kernels["full"]
    rng = random.Random(SEED)
    pool = sample(snap, tech, 4 * N_SAMPLED, SEED, kinds=("via",))
    inside = [x for x in pool if S.inside(x["at"], snap["outline"])][:N_SAMPLED]
    others = sample(snap, tech, 400, SEED + 1, kinds=("via",), strata=("pad_other", "track", "via", "hole"))
    holes = sample(snap, tech, 400, SEED + 3, kinds=("via",), strata=("hole",))
    zones = sample(snap, tech, 400, SEED + 4, kinds=("via",), strata=("keepout",))
    edges = sample(bare_snap, tech, 400, SEED + 2, kinds=("via",), strata=("edge",))
    probes = [dict(x, board="full") for x in inside + _open_sites(k, snap, tech, rng)
              + _limit_pairs(k, others, rng, N_PAIRS) + _limit_pairs(k, _same_net_pool(snap, tech, rng, 400), rng,
                                                                     N_SAME_PAIRS, rule="hole_to_hole")
              + _limit_pairs(k, holes, rng, N_HOLE_PAIRS, rule="hole_clearance")
              + _limit_pairs(k, zones, rng, N_KEEPOUT_PAIRS, rule="keepout")]
    probes += [dict(x, board="no_rule_areas") for x in _limit_pairs(kernels["no_rule_areas"], edges, rng, N_EDGE_PAIRS)]
    for n, x in enumerate(probes):
        t = tech["via_types"][x["via_type"]]
        x.update(id="site%02d" % n, diameter=t["diameter"], drill=t["drill"], layers=t["layers"])
    uuids = {}
    for name, board in boards.items():
        mine = [x for x in probes if x["board"] == name]
        (work / ("sites_%s.json" % name)).write_text(json.dumps(mine, indent=1))
        uuids.update(json.loads(K.run(str(pathlib.Path(__file__).with_name("kicad_via_probe.py")), board,
                                      work / ("sites_%s.json" % name), work / "probes")))

    def drc(x):
        board = work / "probes" / (x["id"] + ".kicad_pcb")
        report = board.with_suffix(".drc.json")
        subprocess.run([KICAD_CLI, "pcb", "drc", "--format", "json", "--severity-all", "--refill-zones",
                        "--save-board", "-o", str(report), str(board)], capture_output=True, check=True)
        found = json.loads(report.read_text())
        types = sorted({v["type"] for v in found["violations"]
                        if any(it.get("uuid") == uuids[x["id"]] for it in v["items"])})
        return types, _via_net(board.read_text(), uuids[x["id"]])
    with ThreadPoolExecutor(WORKERS) as pool_:
        results = list(pool_.map(drc, probes))

    rows, disagree, renamed = [], [], []
    for x, (types, net_after) in zip(probes, results):
        v = kernels[x["board"]].via(x["at"], x["via_type"], x["net"])
        kicad_legal = not (set(types) - NOT_PLACEMENT)
        if net_after != x["net"]:
            renamed.append((x["id"], x["net"], net_after))
        rows.append((x, v, types, kicad_legal))
        if v.legal != kicad_legal:
            disagree.append((x, v, types))
    agree = len(probes) - len(disagree)
    n_legal = sum(r[3] for r in rows)
    limits = collections.Counter((x["board"], x["stratum"], ",".join(sorted({y.rule for y in v.violations})))
                                 for x, v, _, _ in rows if x["stratum"].startswith("limit:") and not v.legal)
    print("\nKiCad %s DRC on %d probe vias (%d sampled by stratum, %d on kernel-legal sites, the rest in pairs "
          "%.3f mm either side of a limit): agreement %d of %d; KiCad legal %d, illegal %d; vias KiCad re-netted: %s"
          % (again["source"]["kicad_version"], len(probes), len(inside), N_OPEN, BRACKET,
             agree, len(probes), n_legal, len(probes) - n_legal, renamed or "none"))
    print("  limit pairs by (board, stratum, rule the illegal member breaks): %s" % dict(limits))
    for x, v, types, kl in rows:
        print("  %s %-13s %-18s %-12s %s (%.4f, %.4f) kernel %-7s margin %+.4f %-28s KiCad %-7s %s" % (
            x["id"], x["board"], x["stratum"], x["via_type"], x["net"], x["at"][0], x["at"][1],
            "legal" if v.legal else "illegal", v.margin, ",".join(sorted({y.rule for y in v.violations})) or "-",
            "legal" if kl else "illegal", ",".join(types) or "-"))
    (work / "agreement.json").write_text(json.dumps(
        {"sites": len(probes), "agree": agree, "renamed": renamed,
         "rows": [{"id": x["id"], "board": x["board"], "stratum": x["stratum"], "at": x["at"], "net": x["net"], "via_type": x["via_type"],
                   "kernel_legal": v.legal, "kernel_margin": v.margin, "kicad_types": t, "kicad_legal": kl}
                  for x, v, t, kl in rows]}, indent=1))
    assert not renamed
    assert all(abs(v.margin) <= FLATTEN_BAND for _, v, _ in disagree), disagree

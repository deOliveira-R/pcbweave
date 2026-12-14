"""The kernel against the routed board1 fixture: its own copper is legal, and 1000 seeded sites agree with the
independent brute-force reference (reference.py).

Run with -s to see the numbers."""
import collections
import math
import random
import time

import pytest

from pcbweave.geometry import GEOM_EPS, Kernel
from pcbweave.schemas import technology as T

from .conftest import BOARD1_PAD_CLEARANCE
from .reference import Reference, sample

SEED = 20261203
N_SITES = 1000
BOUNDARY_SHARE = 0.4      # share of the sites put just beside a limit (the rest are sampled by stratum)
BOUNDARY_SPREAD = 0.02    # mm: how far beside the limit (uniform on both sides)
BOUNDARY_REACH = 1.5      # mm: how far along a random direction the limit is looked for
BISECT_STEPS = 30         # halvings of BOUNDARY_REACH: far below a nanometre
# mm: KiCad flattens arcs (round pad corners, circles) to within its default maximum error of 0.005 mm; the
# reference uses those flattened outlines, the kernel the exact shapes, so they may disagree only this close to a
# limit
FLATTEN_BAND = 0.005
MARGIN_COMPARED = 0.1     # mm: margins are compared where both are this small (beyond, an item is out of reach)


@pytest.fixture(scope="module")
def setup(board1):
    tech = T.resolve(board1["technology"])
    return (board1, tech, Kernel(board1, tech, pad_clearance=BOARD1_PAD_CLEARANCE),
            Reference(board1, tech, BOARD1_PAD_CLEARANCE))


def judge(k, x):
    if x["kind"] == "via":
        return k.via(x["at"], x["via_type"], x["net"])
    return k.track(x["start"], x["end"], x["width"], x["layer"], x["net"])


def ref_margin(ref, x):
    if x["kind"] == "via":
        return ref.via(x["at"], x["via_type"], x["net"])
    return ref.track(x["start"], x["end"], x["width"], x["layer"], x["net"])


def moved(x, dx, dy):
    y = dict(x)
    if x["kind"] == "via":
        y["at"] = [x["at"][0] + dx, x["at"][1] + dy]
    else:
        y["start"] = [x["start"][0] + dx, x["start"][1] + dy]
        y["end"] = [x["end"][0] + dx, x["end"][1] + dy]
    return y


def boundary_sites(k, tech, snapshot, n, seed):
    """n sites just beside a limit: from a sampled site, move along a random direction to where the kernel's
    verdict changes (bisection), then BOUNDARY_SPREAD either side. The kernel only chooses the place; both judges
    then decide independently."""
    rng = random.Random(seed)
    out = []
    pool = sample(snapshot, tech, 20 * n, seed + 1)
    for x in pool:
        if len(out) == n:
            break
        a = rng.uniform(0.0, 2.0 * math.pi)
        ux, uy = math.cos(a), math.sin(a)
        lo, hi = 0.0, BOUNDARY_REACH
        legal0 = judge(k, x).legal
        if judge(k, moved(x, hi * ux, hi * uy)).legal == legal0:
            continue
        for _ in range(BISECT_STEPS):
            mid = (lo + hi) / 2.0
            if judge(k, moved(x, mid * ux, mid * uy)).legal == legal0:
                lo = mid
            else:
                hi = mid
        t = hi + rng.uniform(-BOUNDARY_SPREAD, BOUNDARY_SPREAD)
        y = moved(x, t * ux, t * uy)
        y["stratum"] = "boundary:" + x["stratum"]
        out.append(y)
    return out


def test_existing_copper_is_legal(setup):
    snap, tech, k, _ = setup
    bad_v = [i for i in range(len(snap["vias"])) if not k.existing_via(i).legal]
    bad_t = [i for i in range(len(snap["tracks"])) if not k.existing_track(i).legal]
    print("\nboard1: %d vias and %d tracks judged; illegal: %d vias, %d tracks (KiCad DRC of the board: 0 violations)"
          % (len(snap["vias"]), len(snap["tracks"]), len(bad_v), len(bad_t)))
    assert bad_v == [] and bad_t == []


def test_sites_agree_with_brute_force_reference(setup):
    snap, tech, k, ref = setup
    nb = int(N_SITES * BOUNDARY_SHARE)
    sites = sample(snap, tech, N_SITES - nb, SEED) + boundary_sites(k, tech, snap, nb, SEED)
    assert len(sites) == N_SITES
    t0 = time.perf_counter()
    verdicts = [judge(k, x) for x in sites]
    kernel_s = time.perf_counter() - t0
    margins = [ref_margin(ref, x) for x in sites]
    disagree, beyond_band, worst_diff = [], [], 0.0
    tally = collections.Counter()
    for x, v, m in zip(sites, verdicts, margins):
        ref_legal = m >= -GEOM_EPS
        tally[(x["stratum"].split(":")[0], x["kind"], v.legal)] += 1
        if v.legal != ref_legal:
            disagree.append((x, v.margin, m))
            if min(abs(v.margin), abs(m)) > FLATTEN_BAND:
                beyond_band.append((x, v, m))
        if abs(v.margin) <= MARGIN_COMPARED and abs(m) <= MARGIN_COMPARED:
            worst_diff = max(worst_diff, abs(v.margin - m))
    legal = sum(v.legal for v in verdicts)
    near = sum(abs(v.margin) <= FLATTEN_BAND for v in verdicts)
    print("\n%d sites (%d by stratum, %d beside a limit): %d legal, %d illegal; kernel %.3f s; disagreements %d "
          "(%d beyond the %.3f mm flattening band); %d sites within the band; largest margin difference where both "
          "margins are under %.1f mm: %.6f mm" % (len(sites), N_SITES - nb, nb, legal, len(sites) - legal, kernel_s,
                                                    len(disagree), len(beyond_band), FLATTEN_BAND, near,
                                                    MARGIN_COMPARED, worst_diff))
    for key in sorted(tally):
        print("   %-10s %-5s %-7s %d" % (key[0], key[1], "legal" if key[2] else "illegal", tally[key]))
    for x, mk, mr in disagree:
        print("   disagreement:", x, "kernel margin %.6f, reference %.6f" % (mk, mr))
    assert beyond_band == []
    assert worst_diff <= FLATTEN_BAND
    assert legal >= len(sites) // 4 and len(sites) - legal >= len(sites) // 4   # both verdicts well represented

"""Acceptance: with reservations, no courtyard covers a reserved site (synthetic cases), judged by check.py, which
measures exact courtyards on the placed snapshot, independently of the placer's own term."""
from pcbweave import snapshot as S
from pcbweave.checks import reserved_sites
from pcbweave.placement import check, congestion, problem as P

from .conftest import QUICK, intent, reserved_access

SEEDS = 2


def placed(snapshot, built):
    best = congestion.place(built["problem"], seeds=SEEDS, recipe=QUICK)
    moved = {r: best["placement"][r] for r in built["free"]}
    return best, S.apply_placement(snapshot, moved, built["faces"])


def test_without_reservations_parts_take_the_sites(qfn16, template):
    """The case is not vacuous: placed without reservations, parts stand on U1's via sites."""
    qfn16["parts"]["U1"]["fixed"] = True
    access = reserved_access(qfn16, template)
    _, snap = placed(qfn16, P.build(qfn16, intent()))
    assert check.covered_sites(snap, access)


def test_reserved_sites_of_a_fixed_part_stay_clear(qfn16, template):
    qfn16["parts"]["U1"]["fixed"] = True
    access = reserved_access(qfn16, template)
    best, snap = placed(qfn16, P.build(qfn16, intent(), access=access))
    assert best["illegal"] == []
    assert check.covered_sites(snap, access) == []
    assert reserved_sites.run(snap, {"access": access})["metrics"] == {"reserved_sites_covered": 0}


def test_reserved_sites_carried_by_a_moving_part_stay_clear(qfn16, template):
    access = reserved_access(qfn16, template)
    best, snap = placed(qfn16, P.build(qfn16, intent(), access=access))
    assert best["illegal"] == []
    assert check.covered_sites(snap, access) == []


def test_the_check_finds_a_covered_site(qfn16, template):
    qfn16["parts"]["U1"]["fixed"] = True
    access = reserved_access(qfn16, template)
    (x, y), _ = S.site_on_board(qfn16, access["sites"][0])
    part = qfn16["parts"]["R1"]
    snap = S.apply_placement(qfn16, {"R1": [x, y, part["rotation"]]})
    hits = check.covered_sites(snap, access)
    assert ("U1.s1", "R1", "F") in [h[:3] for h in hits]
    result = reserved_sites.run(snap, {"access": access})
    assert result["status"] == "fail" and result["metrics"]["reserved_sites_covered"] >= 1
    # U1 itself may cover its own sites
    assert all(h[1] != "U1" for h in hits)


def test_a_fixed_part_beside_a_site_that_stays_is_no_covering(qfn16, template):
    """A fixed part over a site of a fixed part is the board as it was given: no placement put it there. The same
    part free is a covering, and so is a fixed part under a site that a free part carries."""
    qfn16["parts"]["U1"]["fixed"] = True
    access = reserved_access(qfn16, template)
    (x, y), _ = S.site_on_board(qfn16, access["sites"][0])
    part = qfn16["parts"]["R1"]
    snap = S.apply_placement(qfn16, {"R1": [x, y, part["rotation"]]})
    assert [h for h in check.covered_sites(snap, access) if h[1] == "R1"]
    snap["parts"]["R1"]["fixed"] = True
    assert [h for h in check.covered_sites(snap, access) if h[1] == "R1"] == []
    snap["parts"]["U1"]["fixed"] = False
    assert [h for h in check.covered_sites(snap, access) if h[1] == "R1"]

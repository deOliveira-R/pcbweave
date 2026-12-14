"""A pad that cannot be served is reported with the reason, and the check fails on it."""
import copy

from pcbweave import checks
from pcbweave import snapshot as S
from pcbweave.plane import plan

# a no-via keep-out on every layer around C1, wider than the reach used below (synthetic board, mm)
BOX = (2.0, 2.0, 8.5, 8.0)
REACH, REACH_FAR = 1.0, 1.5


def boxed_in(s):
    s = copy.deepcopy(s)
    x0, y0, x1, y1 = BOX
    s["keepouts"].append({"name": "test box", "layers": ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
                          "polygon": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], "forbids": ["vias"],
                          "part": None, "local": None})
    return s


def test_boxed_in_pad_has_a_reason(plane_pads):
    s = boxed_in(plane_pads)
    r = plan(s, reach=REACH, reach_far=REACH_FAR)
    assert [u["name"] for u in r.uncovered] == ["C1.2"]
    reason = r.uncovered[0]["reason"]
    assert "no legal site within 1.50 mm" in reason and "keep-out 'test box'" in reason
    assert r.stats["sites"] == 5 and r.illegal == []
    e = checks.run_all(s, only=["plane_access"], decisions={"access": r.access})[0]
    assert e["status"] == "fail" and e["metrics"]["plane_pads_uncovered"] == 1
    assert [f["where"]["pad"] for f in e["findings"]] == [["C1", 1]]


def test_command_line(plane_pads, tmp_path):
    import json
    from pcbweave.plane.__main__ import main
    src = tmp_path / "snapshot.json"
    src.write_text(json.dumps(plane_pads))
    out = tmp_path / "access.json"
    assert main([str(src), "-o", str(out)]) == 0
    doc = json.loads(out.read_text())
    assert len([x for x in doc["sites"] if x["owner"] == "plane"]) == 6


# a via of another step inside the box, 1.2 mm from C1.2 along the pad row's axis (synthetic board, mm)
STANDING_OFFSET = 1.2


def test_a_pad_joins_a_via_that_stands_already(plane_pads):
    """The boxed-in pad has no site of its own, but another step's via of its net stands within reach: the plan
    joins the pad onto it with a stub and lays no via; the site names the standing one and the check passes."""
    from pcbweave import schemas
    s = boxed_in(plane_pads)
    pad = s["parts"]["C1"]["pads"][1]
    at = [pad["x"], round(pad["y"] + STANDING_OFFSET, 6)]
    theirs = {"id": "hand.gnd", "owner": "hand", "status": "assigned", "frame": "board", "at": at,
              "via_type": "through_060", "net": pad["net"], "serves": [], "stub": None, "intent": None}
    access = {"schema": "pcbweave-access/1", "technology": s["technology"], "sites": [theirs]}
    r = plan(s, access=access, reach=REACH, reach_far=REACH_FAR)
    assert r.uncovered == [] and r.illegal == []
    (join,) = [x for x in r.access["sites"] if x.get("onto")]
    assert join["onto"] == "hand.gnd" and join["via_type"] is None and join["serves"] == [["C1", 1]]
    assert join["stub"]["points"] == [[pad["x"], pad["y"]], at] and join["status"] == "assigned"
    assert r.stats["sites"] == 6 and len([v for v in S.planned(s, access=r.access)["vias"]]) == 6   # 5 new + theirs
    e = checks.run_all(s, only=["plane_access"], decisions={"access": r.access})[0]
    assert e["status"] == "pass", e["findings"]
    # the validator: a join names a site of its net that has a via; without `onto` it would be an open lane
    schemas.validate("access", r.access)
    for change in ({"onto": None}, {"onto": "nobody"}, {"onto": join["id"]}):
        bad = copy.deepcopy(r.access)
        next(x for x in bad["sites"] if x["id"] == join["id"]).update(change)
        try:
            schemas.validate("access", bad)
        except schemas.SchemaError:
            continue
        raise AssertionError("accepted %s" % change)


def test_two_pads_join_one_standing_via_each_by_its_own_stub(plane_pads):
    """A via that stands takes a stub from every pad that joins it: two options onto it are two sites and do not
    clash, and no option runs through it from one pad to the other (a join's stub ends on the via)."""
    from pcbweave.geometry import Kernel
    from pcbweave.plane import candidates as C, coverage, solve
    from pcbweave.schemas import technology as T
    s = boxed_in(plane_pads)
    a, b = ("C1", 1), ("C2", 1)                       # the GND pads of C1 and C2, both on F.Cu
    pa, pb = (s["parts"][r]["pads"][i] for r, i in (a, b))
    at = [round((pa["x"] + pb["x"]) / 2.0, 6), round((pa["y"] + pb["y"]) / 2.0, 6)]
    theirs = {"id": "hand.gnd", "owner": "hand", "status": "assigned", "frame": "board", "at": at,
              "via_type": "through_060", "net": "GND", "serves": [], "stub": None, "intent": None}
    tech = T.resolve(s["technology"])
    planned = S.planned(s, access={"sites": [theirs]}, technology=tech)
    k = Kernel(planned, tech, copper="locked", rule_set="plan")
    builder = C.Builder(k, planned, tech, standing=[theirs], reach=4.0, reach_far=4.0)
    options = C.number(builder.build([a, b], coverage.plane_layers(planned)["GND"]))
    onto = [o for o in options if o.standing]
    singles = {o.pads: o for o in onto if len(o.pads) == 1}
    assert set(singles) == {(a,), (b,)} and all(tuple(o.points[-1]) == tuple(at) for o in onto)
    assert singles[(a,)].site != singles[(b,)].site
    assert not solve.clash(singles[(a,)], singles[(b,)], k.rules, tech, planned)

"""What is drawn on copper and what a pad has as its own clearance: KiCad's word against the geometry kernel's, track by track."""
import json
import pathlib
import subprocess

import pytest

from pcbweave import kicad as K
from pcbweave import snapshot as S
from pcbweave.campaign.settings import KICAD_CLI
from pcbweave.geometry import Kernel
from pcbweave.schemas import technology as T
from pcbweave.topo import route

pytestmark = pytest.mark.kicad
TECH = "baseline_4layer"
CLASS = T.resolve(T.parse_ref(TECH))["classes"]["Default"]["clearance"]


@pytest.fixture(scope="module")
def boards(tmp_path_factory):
    d = tmp_path_factory.mktemp("drawings")
    K.run(pathlib.Path(__file__).with_name("kicad_draw_copper.py"), d / "b.kicad_pcb", CLASS)
    (d / "b.kicad_pro").write_text(json.dumps({"net_settings": {"classes": [{"name": "Default", "clearance": CLASS}]}}))
    subprocess.run([KICAD_CLI, "pcb", "drc", "--format", "json", "--severity-error", "-o", str(d / "drc.json"), str(d / "b.kicad_pcb")], check=True, capture_output=True)
    return S.export(d / "b.kicad_pcb", d / "b.json", TECH), json.loads((d / "drc.json").read_text())


def test_kicad_and_the_kernel_call_the_same_tracks_too_near(boards):
    b, drc = boards
    said = " ".join(i["description"] for v in drc["violations"] if v["type"] in ("clearance", "hole_clearance", "shorting_items") for i in v["items"])
    kernel = Kernel(b, copper="all")
    for k, t in enumerate(b["tracks"]):
        if t["net"].startswith("under"):
            continue
        assert kernel.existing_track(k).legal == t["net"].endswith("_far"), t["net"]
        assert ("[%s]" % t["net"] in said) == t["net"].endswith("_near"), t["net"]


def test_a_snapshot_says_what_is_drawn_on_copper(boards):
    b, _ = boards
    assert b["parts"]["P1"]["pads"][0]["clearance"] == b["parts"]["P2"]["pads"][0]["clearance"] == b["parts"]["H1"]["pads"][0]["clearance"] == 0.5
    assert [d["part"] for d in b["drawings"]].count("G1") == 1
    assert len(b["drawings"]) == 7                  # two filled boxes, a frame, two letters, a text box (KiCad gives all of it), a net tie
    assert [d["part"] for d in b["drawings"] if d["net_tie"]] == ["NT1"]
    assert all(d["net"] is None and d["layers"] == ["F.Cu"] for d in b["drawings"])
    old = [d["polygon"] for d in b["drawings"] if d["part"] == "G1"][0]
    p = b["parts"]["G1"]
    moved = S.apply_placement(b, {"G1": [p["x"] + 1.0, p["y"], 0.0]}, {"G1": "B"})
    new = next(d for d in moved["drawings"] if d["part"] == "G1")
    assert new["layers"] == ["B.Cu"] and min(q[0] for q in new["polygon"]) == pytest.approx(min(q[0] for q in old) + 1.0)


def test_an_opening_over_bare_board_is_closed_as_kicad_wants_it(boards):
    b, drc = boards
    assert [d["part"] for d in b["mask_openings"]] == [None, None]          # not that of the part that allows bridges
    said = " ".join(i["description"] for v in drc["violations"] if v["type"] == "solder_mask_bridge" for i in v["items"])
    assert "under_19" in said and "under_12" not in said
    kernel = Kernel(b, copper="all")
    assert [z.key[0] for z in kernel.board.keepouts] == ["mask_opening"]    # the one over a pad closes nothing
    legal = {t["net"]: kernel.existing_track(k).legal for k, t in enumerate(b["tracks"]) if t["net"].startswith("under")}
    assert legal == {"under_19_a": False, "under_19_b": False, "under_12_a": True, "under_12_b": True}


def test_the_router_takes_what_is_drawn(boards):
    """A connection straight across a drawing, an opening and a hole with a clearance of its own goes round all of them."""
    b = json.loads(json.dumps(boards[0]))
    b["tracks"] = [dict(t, locked=True) for t in b["tracks"] if t["net"].endswith("inside_far")]
    b["nets"]["across"] = {"class": "Default", "pads": []}
    ends = [("P1", 1.0), ("P2", 1.0)]
    for ref, _ in ends:
        b["parts"][ref]["pads"][0]["net"] = "across"
        b["nets"]["across"]["pads"].append([ref, 0])
    r = route.route(b, order="1")
    assert not any(r["open"].values())
    kernel = Kernel(dict(b, tracks=r["tracks"], vias=b["vias"] + r["added_vias"]), copper="all", rule_set="drc")
    assert all(kernel.existing_track(k).legal for k in range(len(r["tracks"])))

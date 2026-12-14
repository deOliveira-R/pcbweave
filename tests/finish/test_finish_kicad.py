"""The finish on a routed board (fixtures/routed: a run the router completed in a campaign on board1, with the
decisions it was planned from): what it trims, pours, stitches and reports. About 40 s."""
import hashlib
import json
import shutil

import pytest

from pcbweave import kicad
from pcbweave.finish.__main__ import main

from .conftest import ROOT

HOME = ROOT / "fixtures/routed"
ROUTED = HOME / "board1_routed.kicad_pcb"
INTENT = ROOT / "fixtures/board1/board.toml"

pytestmark = [pytest.mark.kicad, pytest.mark.skipif(not kicad.available(), reason="needs KiCad's Python")]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_routed_board_is_finished_and_reported_honestly(tmp_path):
    routed = tmp_path / "routed.kicad_pcb"
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        shutil.copyfile(ROUTED.with_suffix(ext), routed.with_suffix(ext))
    before = digest(routed)
    out = tmp_path / "out" / "finished.kicad_pcb"
    out.parent.mkdir()
    code = main([str(routed), "-o", str(out), "--preroutes", str(HOME / "preroutes.json"),
                 "--access", str(HOME / "access.json"), "--board", str(INTENT)])
    rec = json.loads((out.parent / "finished.finish.json").read_text())
    assert digest(routed) == before and out.exists() and out.with_suffix(".kicad_pro").exists()
    # the board the router completed is finished: every narrow power run widened, the others where there is room,
    # DRC clean
    assert code == 0 and rec["done"] and rec["problems"] == []
    assert rec["widen"] and all(r["became"] == r["class_width"] for r in rec["widen"] if r["least"] == r["class_width"])
    assert all(r["became"] is None or r["became"] > max(r["was"]) for r in rec["widen"])
    assert rec["track_widths"]["narrow"] == 0
    # the board came fully routed and without errors, and stays so
    d = rec["drc"]
    assert d["before"]["unconnected"] == d["after"]["unconnected"] == 0
    assert d["before"]["errors"] == d["after"]["errors"] == {}
    assert rec["unrouted"]["after"] == rec["unrouted"]["before"] == {}
    # the trim: every dangling item is gone except the plan's own copper, which is named; no net lost a connection
    left = len(rec["trim"]["left"])
    assert rec["trim"]["removed_vias"] and rec["trim"]["connections_changed"] == {}
    assert d["before"]["warnings"].get("via_dangling", 0) > 0
    # (what the trim leaves is judged before the pours: the copper area then joins the vias beside the power pad)
    assert sum(d["after"]["warnings"].get(k, 0) for k in ("via_dangling", "track_dangling")) <= left
    assert all(x["why"] != "router" for x in rec["trim"]["left"])
    # pours and stitching: no stitching via dangles
    assert rec["pours"]["zones"] > 0 and rec["stitching"]["placed"] > 0 and rec["stitching"]["dangling_after_fill"] == 0
    assert rec["quality"]["after"]["vias"] == rec["quality"]["before"]["vias"] - len(rec["trim"]["removed_vias"]) + \
        rec["stitching"]["placed"]


def test_kicad_applies_widths_shortenings_and_removals(tmp_path):
    from pcbweave import snapshot as S
    from pcbweave.finish import KICAD_SCRIPT
    src = tmp_path / "routed.kicad_pcb"
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        shutil.copyfile(ROUTED.with_suffix(ext), src.with_suffix(ext))
    tech = "baseline_4layer,small_via_050"
    snap = S.export(src, tmp_path / "routed.json", tech)
    free = [t for t in snap["tracks"] if not t["locked"] and "mid" not in t]
    short, gone, wide = free[0], free[1], free[2]
    mid = [S.r6((short["start"][0] + short["end"][0]) / 2), S.r6((short["start"][1] + short["end"][1]) / 2)]
    ref = lambda t: {k: t[k] for k in ("net", "layer", "start", "end")}  # noqa: E731
    wider = S.r6(wide["width"] * 2)
    edits = {"set_width": [dict(ref(wide), width=wider)],
             "shorten": [dict(ref(short), to_start=short["start"], to_end=mid)], "remove_tracks": [ref(gone)],
             "remove_vias": [{"net": snap["vias"][0]["net"], "at": snap["vias"][0]["at"]}]}
    (tmp_path / "edits.json").write_text(json.dumps(edits))
    kicad.run(KICAD_SCRIPT, "edit", src, tmp_path / "edits.json", tmp_path / "trimmed.kicad_pcb")
    after = S.export(tmp_path / "trimmed.kicad_pcb", tmp_path / "trimmed.json", tech)
    ends = [(t["net"], t["layer"], t["start"], t["end"]) for t in after["tracks"]]
    assert (short["net"], short["layer"], short["start"], mid) in ends
    assert (gone["net"], gone["layer"], gone["start"], gone["end"]) not in ends
    assert dict(ref(wide), width=wider, locked=False) in after["tracks"]
    assert len(after["tracks"]) == len(snap["tracks"]) - 1 and len(after["vias"]) == len(snap["vias"]) - 1
    # an edit that matches nothing on the board fails the command
    (tmp_path / "bad.json").write_text(json.dumps({"shorten": [], "remove_tracks": [], "remove_vias": [
        {"net": snap["vias"][0]["net"], "at": [-1.0, -1.0]}]}))
    with pytest.raises(RuntimeError, match="no via"):
        kicad.run(KICAD_SCRIPT, "edit", src, tmp_path / "bad.json", tmp_path / "bad.kicad_pcb")

"""Finishing and checks, the last step: a routed board -> a finished one, and the report that says whether it is done.

    from pcbweave.finish import finish
    rec = finish("round3.kicad_pcb", "finished.kicad_pcb", preroutes, board, access=access)

The steps, each a module with its pure-Python core on the snapshot; KiCad only applies and checks, one process per
job (pcbweave.kicad.run):
1. trim.py: what the router left dangling is removed or shortened (kicad_finish.py edit applies it);
2. widen.py: the router's narrow runs (widths.py: below the class's width on current-carrying nets, below the
   board's least width on the others) go to their class's width, or as near as is legal
   (kicad_finish.py edit applies it);
3. pours.py: preroutes.json's `finish` zones go on the board through the writer, every zone refilled;
4. stitch.py: board.toml's `stitching` intents become vias where the kernel allows one and the pour fill holds it
   (kicad_finish.py fills reads the fill; the writer lays the vias);
5. checks: KiCad's DRC before and after, by type; the track widths (widths.py); what each step did; the quality
   figures that are cheap from the snapshot (vias, total track length).

Every board is made in a temporary folder from a copy of the input, which is never written; OUT and its report
(OUT's name with REPORT_SUFFIX) appear only at the end, and neither may exist before. "Done" means DRC with 0 errors,
0 warnings, 0 unconnected, no narrow power track and a trim that left every net as connected as it was.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import tempfile
import time

from .. import kicad
from .. import snapshot as S
from ..campaign import settings
from ..campaign.run import DRC_SEVERITIES, drc_counts
from ..geometry.items import track_pieces
from ..preroute.derive import PREROUTES_SCHEMA
from ..schemas import technology as T
from . import current, pours, stitch, trim, widen, widths

SCHEMA = "pcbweave-finish/1"
KICAD_SCRIPT = pathlib.Path(__file__).resolve().parent / "kicad_finish.py"
PROJECT_FILES = (".kicad_pro", ".kicad_dru")     # what travels with a board (as the writer copies them)
REPORT_SUFFIX = ".finish.json"                  # the report beside OUT: OUT's name with this suffix
LOCK_NAMES = ("~%s.kicad_pcb.lck", "~%s.kicad_pro.lck")    # KiCad's lock files beside an open board (% its stem)
JSON_INDENT = 1                                 # CONTRACTS.md: every file is written with json.dump(..., indent=1)
SECONDS_DECIMALS = 1
LENGTH_DECIMALS = 1                             # mm of total track length in the report


def _locked(board):
    return [board.parent / (n % board.stem) for n in LOCK_NAMES if (board.parent / (n % board.stem)).exists()]


def _copy(src, dst):
    shutil.copyfile(src, dst)
    for ext in PROJECT_FILES:
        if src.with_suffix(ext).exists():
            shutil.copyfile(src.with_suffix(ext), dst.with_suffix(ext))


def drc(board, out):
    """KiCad's design rules check of a board (errors and warnings, as a campaign runs it): (counts, report)."""
    subprocess.run([settings.KICAD_CLI, "pcb", "drc", "--format", "json", *DRC_SEVERITIES, "-o", str(out),
                    str(board)], capture_output=True, text=True, check=True)
    report = json.loads(pathlib.Path(out).read_text())
    return drc_counts(report), report


def quality(snapshot):
    """The cheap figures of quality: via count, track count and total track length (mm)."""
    length = sum(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 for t in snapshot["tracks"] for a, b in track_pieces(t))
    return {"vias": len(snapshot["vias"]), "tracks": len(snapshot["tracks"]),
            "track_length": round(length, LENGTH_DECIMALS)}


def _violations(report):
    """A DRC report's findings in short: type, severity and the items' descriptions."""
    out = [{"type": v["type"], "severity": v["severity"], "items": [i["description"] for i in v["items"]]}
           for v in report["violations"]]
    out += [{"type": "unconnected_items", "severity": "error", "items": [i["description"] for i in v["items"]]}
            for v in report["unconnected_items"]]
    return out


def _dangling_vias(report):
    return [i["pos"] for v in report["violations"] if v["type"] == "via_dangling" for i in v["items"]]


def finish(routed, out, preroutes, board, access=None, technology=None):
    """Finish a routed board into OUT (see the module). preroutes, access: the decision files the board was made
    from (dicts); board: the board.toml path. technology: 'base[,option...]', default board.toml's. Returns the
    report (also written beside OUT)."""
    from ..schemas import load_board
    t0 = time.monotonic()
    routed, out = pathlib.Path(routed).resolve(), pathlib.Path(out).resolve()
    report_path = out.with_name(out.stem + REPORT_SUFFIX)
    for path in (out, report_path):
        if path.exists() or path == routed:
            raise FileExistsError("the finish makes new files: %s exists or is the input" % path)
    locks = _locked(routed) + _locked(out)
    if locks:
        raise RuntimeError("KiCad has the board open (%s): close it first" % ", ".join(map(str, locks)))
    intent = load_board(board)
    if technology is None:
        t = intent["technology"]
        technology = ",".join([t["base"]] + list(t.get("options", [])))
    tech = T.resolve(technology)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        src = tmp / "routed.kicad_pcb"
        _copy(routed, src)
        before, _ = drc(src, tmp / "drc_before.json")
        snap = S.export(src, tmp / "routed.json", technology, intent=board)

        edits, trimmed_rec = trim.plan(snap, access, preroutes, tech)
        trimmed = tmp / "trimmed.kicad_pcb"
        (tmp / "edits.json").write_text(json.dumps(edits))
        kicad.run(KICAD_SCRIPT, "edit", src, tmp / "edits.json", trimmed)
        after_trim = S.export(trimmed, tmp / "trimmed.json", technology, intent=board)

        widths_doc, widen_rec = widen.plan(after_trim, intent, tech)
        widened = tmp / "widened.kicad_pcb"
        (tmp / "widths.json").write_text(json.dumps(widths_doc))
        kicad.run(KICAD_SCRIPT, "edit", trimmed, tmp / "widths.json", widened)

        zones = pours.finish_zones(preroutes)
        poured = tmp / "poured.kicad_pcb"
        kicad.write(widened, poured, technology, preroutes=zones, stages=(pours.STAGE,))
        snap_p = S.export(poured, tmp / "poured.json", technology, intent=board)
        kicad.run(KICAD_SCRIPT, "fills", poured, tmp / "fills.json")
        fills = pours.Fills(json.loads((tmp / "fills.json").read_text()))

        vias, stitch_rec = stitch.plan(snap_p, fills, intent, tech)
        final = tmp / "finished.kicad_pcb"
        kicad.write(poured, final, technology, preroutes={"schema": PREROUTES_SCHEMA, "tracks": [], "vias": vias})
        after, drc_report = drc(final, tmp / "drc_after.json")
        snap_f = S.export(final, tmp / "finished.json", technology, intent=board)
        _copy(final, out)

    dangling_stitches = sum(any(abs(p["x"] - v["at"][0]) <= S.SAME_TOL and abs(p["y"] - v["at"][1]) <= S.SAME_TOL
                                for v in vias) for p in _dangling_vias(drc_report))
    w = widths.check(snap_f, tech)
    paths = current.check(snap_f, intent.get("rules", {}).get("current_paths", []), tech)
    trim_changed = {n: [snap["unrouted"].get(n, 0), after_trim["unrouted"].get(n, 0)]
                    for n in sorted(set(snap["unrouted"]) | set(after_trim["unrouted"]))
                    if snap["unrouted"].get(n, 0) != after_trim["unrouted"].get(n, 0)}
    problems = []
    if after["errors"]:
        problems.append("DRC: %d errors" % sum(after["errors"].values()))
    if after["warnings"]:
        problems.append("DRC: %d warnings" % sum(after["warnings"].values()))
    if after["unconnected"]:
        problems.append("DRC: %d unconnected" % after["unconnected"])
    if w["narrow"]:
        problems.append("%d runs of track narrower than they may be" % w["narrow"])
    problems += current.problems(paths)
    if trim_changed:
        problems.append("the trim changed the connections of %s" % ", ".join(trim_changed))
    rec = {"schema": SCHEMA, "board": str(out), "source": str(routed), "technology": technology,
           "seconds": round(time.monotonic() - t0, SECONDS_DECIMALS), "done": not problems, "problems": problems,
           "trim": dict(trimmed_rec, connections_changed=trim_changed), "widen": widen_rec,
           "pours": {"zones": len(zones["zones"]), "layers": sorted({l for z in zones["zones"] for l in z["layers"]})},
           "stitching": {"intents": stitch_rec, "placed": len(vias), "dangling_after_fill": dangling_stitches},
           "drc": {"before": before, "after": after, "after_items": _violations(drc_report)},
           "unrouted": {"before": snap["unrouted"], "after": snap_f["unrouted"]},
           "track_widths": w, "current_paths": paths,
           "quality": {"before": quality(snap), "after": quality(snap_f)}}
    with open(report_path, "w") as f:
        json.dump(rec, f, indent=JSON_INDENT)
        f.write("\n")
    return rec


def _counts(c):
    parts = ["%d %s" % (n, k) for k, n in c.items()]
    return ", ".join(parts) if parts else "none"


def summary(rec):
    """The report in one screen."""
    t, s, d, q, w = rec["trim"], rec["stitching"], rec["drc"], rec["quality"], rec["track_widths"]
    lines = ["finished %s (%.1f s)" % (rec["board"], rec["seconds"]),
             "trim: %d vias and %d tracks removed, %d tracks shortened; %d dangling items left (locked plan copper)"
             % (len(t["removed_vias"]), len(t["removed_tracks"]), t["shortened"], len(t["left"]))]
    lines += ["  left: %s %s at (%.3f, %.3f): %s" % (x["kind"], x["net"], x["at"][0], x["at"][1], x["why"])
              for x in t["left"]]
    full = [r for r in rec["widen"] if r["became"] == r["class_width"]]
    if full:
        lines.append("widen: %d runs to their class's width (%.1f mm of track)" % (
            len(full), sum(r["length"] for r in full)))
    signal = [r for r in rec["widen"] if r not in full and r["least"] != r["class_width"]
              and (r["became"] or min(r["was"])) >= r["least"]]
    if signal:
        lines.append("widen: %d signal runs stay below their class's width, at the board's least or more (%.1f mm)" % (
            len(signal), sum(r["length"] for r in signal)))
    for r in rec["widen"]:
        if r in full or r in signal:
            continue
        lines.append("widen: %s %s %.2f mm from %s mm: %s%s" % (
            r["net"], r["layer"], r["length"], "/".join("%g" % x for x in r["was"]),
            "left as it was" if r["became"] is None else "%g mm" % r["became"],
            " (class %g mm; blocked by %s)" % (r["class_width"], "; ".join(
                "%s %s %s" % (b["rule"], b["obstacle"], b["layer"] or "") for b in r["blocked_by"]))))
    lines.append("pours: %d zones on %s" % (rec["pours"]["zones"], ", ".join(rec["pours"]["layers"]) or "no layer"))
    for r in s["intents"]:
        lines.append("stitching %s: %d vias (%s, pitch %s mm; of %d legal grid points %d under a part, %d without the "
                     "net's fill, %d near another net's)" % (r["route"], r["placed"], r["via_type"], r["pitch"],
                                                             r["legal"], r["under_part"], r["no_fill"], r["other_net"]))
    if s["dangling_after_fill"]:
        lines.append("  %d stitching vias dangle after the refill" % s["dangling_after_fill"])
    for when in ("before", "after"):
        c = d[when]
        lines.append("DRC %s: errors: %s; warnings: %s; unconnected: %d" % (
            when, _counts(c["errors"]), _counts(c["warnings"]), c["unconnected"]))
    lines.append("unrouted after: %s" % (_counts(rec["unrouted"]["after"]) if rec["unrouted"]["after"] else "none"))
    lines.append("track widths (%s): %d neck-downs (longest %.2f mm), %d narrow runs" % (
        ", ".join(w["classes"]), w["necks"], w["longest_neck"], w["narrow"]))
    lines += ["  narrow: %s %s %s mm wide (at least %g), %.2f mm at (%.3f, %.3f)%s" % (
        f["net"], f["layer"], "/".join("%g" % x for x in f["widths"]), f["least"], f["length"], f["at"][0],
        f["at"][1], ", into a pad but too long" if f["into_pad"] and f["least"] == f["class_width"] else "")
        for f in w["findings"]]
    lines.append("quality: %d vias, %d tracks, %.1f mm of track (before: %d vias, %.1f mm)" % (
        q["after"]["vias"], q["after"]["tracks"], q["after"]["track_length"], q["before"]["vias"],
        q["before"]["track_length"]))
    lines.append("DONE" if rec["done"] else "NOT DONE: " + "; ".join(rec["problems"]))
    return "\n".join(lines)

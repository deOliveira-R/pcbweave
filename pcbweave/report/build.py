"""Assemble report.json from every check, and write it with report.md."""
from __future__ import annotations

import datetime
import json
import pathlib
import time

from .. import checks, schemas
from .markdown import render

REPORT_SCHEMA = "pcbweave-report/1"
# the figures of "quality" (via count, track length), those that the snapshot alone gives
TRACK_LENGTH_DECIMALS = 2
SECONDS_DECIMALS = 3


def _length(track):
    sx, sy = track["start"]
    ex, ey = track["end"]
    if "mid" not in track:
        return ((ex - sx) ** 2 + (ey - sy) ** 2) ** 0.5
    from ..geometry.items import track_pieces
    return sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in track_pieces(track))


def quality(snapshot):
    """Via count and total track length of the planned board (its routed copper, its locked copper and the
    decisions' copper alike)."""
    return {"via_count": len(snapshot["vias"]),
            "track_length_mm": round(sum(_length(t) for t in snapshot["tracks"]), TRACK_LENGTH_DECIMALS)}


def build(snapshot, decisions, paths=None, only=None):
    """report.json's content. snapshot: the exported board; decisions: {kind: loaded document} as
    pcbweave.checks.run_all takes them (the board is planned from them once, every check and the quality figures
    judge that planned board; when the decisions cannot be planned there are no quality figures); paths: {kind: file
    path} for the record; only: check names to run (default every check)."""
    t = time.perf_counter()
    report = {"schema": REPORT_SCHEMA, "board": snapshot["source"]["board"],
              "technology": schemas.technology.resolve(snapshot["technology"])["name"],
              "decisions": {k: str(v) for k, v in sorted((paths or {}).items())},
              "created": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    try:
        planned = checks.planned_board(snapshot, decisions)
    except (ValueError, KeyError) as ex:
        report["checks"] = checks.unplannable(ex, only)
    else:
        report["checks"] = checks.run_planned(planned, decisions, only)
        report["quality"] = quality(planned)
    report["seconds"] = round(time.perf_counter() - t, SECONDS_DECIMALS)
    schemas.validate("report", report)
    return report


def write(report, out_dir):
    """out_dir/report.json and out_dir/report.md; returns both paths."""
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    js, md = out / "report.json", out / "report.md"
    with open(js, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    md.write_text(render(report, checks.discover()), encoding="utf-8")
    return js, md

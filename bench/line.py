"""One line of a judged benchmark job, the designer's own routing beside ours:  python3 line.py JOB_FOLDER"""
import json
import pathlib
import sys

job = pathlib.Path(sys.argv[1])
verdict, reference = json.loads((job / "verdict.json").read_text()), json.loads((job / "job.json").read_text())["reference"]
print("%-58s closed %3d of %3d  unconnected %2d  beyond reference %-32s %5.0f mm %3d vias (reference %5.0f mm %3d vias)" % (
    job.parent.name[:58], verdict["closed"], verdict["closed"] + verdict["open"], verdict["check"]["unconnected"],
    verdict["beyond_reference"] or "none", verdict["track_length"], verdict["vias"],
    reference["track_length"], reference["vias"]))

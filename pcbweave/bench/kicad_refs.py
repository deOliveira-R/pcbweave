"""References a snapshot does not take (REF**, G***, one reference on two parts) renamed in place on a working copy
of a board. Runs in KiCad's Python:

    $KPY pcbweave/bench/kicad_refs.py BOARD.kicad_pcb
"""
import re
import sys

import pcbnew

PREFIX = "ZZ"                                           # a renamed part is PREFIX and a number no part has yet
VALID = re.compile(r"^[A-Za-z_][A-Za-z0-9_+-]*$")       # the snapshot schema's reference

board = pcbnew.LoadBoard(sys.argv[1])
taken, used, n = {fp.GetReference() for fp in board.GetFootprints()}, set(), 0
for fp in board.GetFootprints():
    ref = fp.GetReference()
    if not VALID.match(ref) or ref in used:
        n += 1
        while "%s%d" % (PREFIX, n) in taken:
            n += 1
        ref = "%s%d" % (PREFIX, n)
        taken.add(ref)
        fp.SetReference(ref)
    used.add(ref)
pcbnew.SaveBoard(sys.argv[1], board)
print("references renamed: %d" % n)

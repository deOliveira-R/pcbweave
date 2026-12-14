"""The escape planner: the escape plan before placement, and its second pass after placement and the pre-routes.

A fine-pitch MCU on one face of a board, with many of its signals going to parts on the other face: each such signal
needs a via right next to its pin, and the vias of neighbouring pins compete for the same few places. Which pin a
signal takes decides whether that pin needs a via at all. So the pin map and the vias are chosen together, as one
exact problem (CP-SAT), instead of one after the other. The same model plans a part whose pins are fixed (a
connector or debug footprint with an escape route and no [mcu.<ref>]): its pin map is an input, and only the ways
out are chosen.

- rules.py: which pin may carry which signal (the MCU's pin file against board.toml's signals);
- template.py: the fan-out template, the candidate via sites round a package and each pin's ways out, drawn from
  the footprint and the technology alone (pcbweave/templates/<name>.json);
- board.py: what the plan reads off a board: which signals change face, their destinations, the package body;
- planner.py: the CP-SAT model and its outputs, pinmap.json and access.json;
- __main__.py: the command line (`python -m pcbweave.escape template|plan`).

The pin_access check (pcbweave/checks/pin_access.py) verifies the result independently.
"""
from .planner import Infeasible, Result, TimedOut, plan

__all__ = ["plan", "Result", "Infeasible", "TimedOut"]

# Working in this repository

pcbweave is a public tool: PCB layout from schematic to routed board, with its own topological router
(`pcbweave/topo/`, read its README first). Boards that use the tool live elsewhere; this repository only develops it.
[docs/ROUTER_NOTES.md](docs/ROUTER_NOTES.md) holds what has been measured on the router and what is open.

## What may be in the repository

- **It is public.** No private board, part, net or project name, no personal path, address, key or token, in code,
  tests, documents, commit messages or logs that are committed.
- **The library names no board, part or net** (`tests/contracts/test_no_project_names.py`). Those live in board
  descriptions, fixtures and tests. The fixtures' real boards have their names taken out.
- **Third-party boards are not committed.** The benchmark names its boards and says where to get them
  (`bench/README.md`).
- **Not a museum.** Every file is live code, a test of live code, or a tool with a use. Experiments that ended, old
  variants and "in case we go back" paths are deleted, and what they showed goes in the notes.

## How the code is written

- **No magic numbers.** Every number that is a choice is a named constant, defined once, with a comment saying where
  the value comes from (measured, a standard, chosen and why).
- **Fix the cause in the design.** No guard, special case or retry round a symptom. If a structural fix is too large
  for now, say so and name the gate as temporary.
- **Minimal rules.** The aim is the smallest set of rules that routes well. When the router fails, ask which base
  definition (what a connection, a place, a via, a tree is) is too narrow and change that. A new pass or finishing
  step needs a reason why no base definition could carry it.
- **A wider capability must not make a board worse.** A feature that helps some boards (branching, for one) has to
  fall back to the plain behaviour on a board where it does not help. Show that with a measurement.
- **Solve inside the model.** The router's model is mathematical: wires as classes of paths, room as the capacity of
  cuts, the drawing as the shortest wire of its class, a cost to minimise. State a failure in those terms (which cut,
  which class, what is missing) before experimenting. Other routers and the designer's own routing show that a
  solution exists; they are not the source of the fix. The heuristic parts (prices, penalties, retry limits) are the
  first suspects.
- **Diagnose before fixing.** When the cause of a failure is not known, first build what shows it (a record of every
  step, a picture of the state, a count of who did what: `pcbweave/topo/watch.py`). A guess about a mechanism is a
  thing to measure. A fix goes in when a diagnostic shows the mechanism, and the same diagnostic then shows the fix.
- **Widen the view.** When work circles one problem, look at it from neighbouring fields (optimisation, graph theory,
  physics, numerical methods) and write down its formulation: unknowns, objective, constraints.

## How a change is judged

- **Tests before every commit**: `.venv/bin/python -m pytest -q -p no:cacheprovider` (the tests marked `kicad` need
  KiCad and are skipped without it). Speed is tested by counting work, never by a clock.
- **Router changes are judged on the benchmark**, over several orders of the connections (`--order SEED`), as ranges:
  connections closed, cost, worst case. One run of one board proves nothing: the result moves with an order that
  means nothing. The twenty boards must stay as good as they were; KiCad is the judge (`pcbweave bench judge`).
- **Report what was measured.** Wins plainly, caveats once, with the number. A claim from an earlier report that
  turned out too strong is corrected in the next one.

## Practical

- Python 3.13 for the whole tool. The modules KiCad's own Python (3.9) imports are listed in the main README and
  tested in `tests/contracts/test_kicad_python.py`: keep them importable there.
- Long runs go in the background, in a new folder each time; nothing is overwritten or deleted by a script.
- Commits: one line that says what is now true, then why. `Co-Authored-By` for the assistant, nothing else appended.

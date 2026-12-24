# pcbweave

PCB layout from schematic to routed board, as steps that read and write plain files.

A board is described once, in a `board.toml`: its functional islands, the parts that mechanics or a person fixed,
keep-outs, net classes, the MCU's signals and the routing intents. Every step reads one **snapshot** of the board
(`snapshot.json`: outline, parts, pads, nets, copper) and writes a **decision file** (zones, a placement, a pin
map, access sites, pre-routes, tracks). Checks report on any snapshot in seconds. KiCad is the source of footprints
and the judge of the result: a bridge exports a board to a snapshot and writes decisions back to a copy.

The router is topological: a wire first has no coordinates, only which obstacles it passes on which hand and in
what order it lies among the other wires. Room is tested on that order, and coordinates come last
([pcbweave/topo/README.md](pcbweave/topo/README.md)). The placer minimises an energy of springs and rules by
simulated annealing ([pcbweave/placer/README.md](pcbweave/placer/README.md)).

The state is research: the formats and the command line change without notice.

## Install

Python 3.13 or later. KiCad 10 is needed only by the steps that read or write a KiCad board.

```
uv tool install git+https://github.com/deOliveira-R/pcbweave     # the `pcbweave` command
```

The router's inner loop and the placer's search are compiled while installing, which needs a Rust compiler
([rustup.rs](https://rustup.rs)) and takes about a minute. Without one the package installs too and routes with the Python
router: much slower, and only the first of two steps, a legal board that is not made shorter and may lack connections the
second step would close. The placer then has its older stages only.
`route` says which of the two it uses. Having installed Rust later, install again (`uv tool install --reinstall ...`).

The router's result depends on the code, so a project that must get the same board from the same inputs installs a
commit (`...pcbweave@COMMIT`) and checks it with `pcbweave --version`, which prints the version and that commit.
A script that runs under KiCad's own Python (for `pcbnew`) can import the parts of the package that work there
(`pcbweave.snapshot`, `pcbweave.kicad`, and of the placer `pcbweave.placer.kicad`, `.geometry` and `.problem`) after appending `pcbweave --where` to its path.

To work on it:

```
uv venv --python 3.13 .venv && VIRTUAL_ENV=$PWD/.venv uv pip install -e ".[dev]"
.venv/bin/python -m pytest -q
```

## Use

One command, one step per sub-command (`pcbweave STEP --help`):

| Step | What it does |
|---|---|
| `snapshot` | a KiCad board -> `snapshot.json`; validate a snapshot |
| `flow` | the planning steps in order, from a board's description; the planned board as a KiCad file |
| `floorplan` | a zone for each island |
| `placement` | parts placed zone by zone |
| `placer` | the placer alone, on a problem file |
| `escape` | the MCU's pin map and the sites where its pins change layer |
| `plane` | access to the plane nets |
| `preroute` | pre-routes from the description's intents |
| `oracle` | a fast global-routing verdict on a planned board, and its congestion prices |
| `route` | the topological router on a snapshot's open connections |
| `campaign` | many routed runs of one board, compared |
| `finish` | a routed board -> a finished one (trim, widening, pours, stitching) |
| `bench` | a board someone routed, as a routing job: routed again by `route`, judged by KiCad beside the designer's routing |
| `report` | every check on a snapshot |
| `view` | a picture of a snapshot |

```
pcbweave snapshot export BOARD.kicad_pcb -o WORK/snapshot.json --technology baseline_4layer,small_via_050 --intent BOARD.toml
pcbweave report WORK/snapshot.json --out WORK
pcbweave route WORK/snapshot.json -o WORK/routed.json
pcbweave route WORK/snapshot.json -o WORK/routed.json --improve 60      # for a minute, not until it brings next to nothing
pcbweave route WORK/snapshot.json -o WORK/routed.json --tries 0         # the first fill alone: a legal board, soon
```

The router against a designer's own routing, on any routed KiCad board: its rules are read from the project file beside
it, or from the board file itself in KiCad 5 format (the public boards themselves are not in this repository):

```
pcbweave bench prepare SOMEONES_BOARD.kicad_pcb JOB     # needs KiCad: the board's rules, its bare copy, a snapshot
pcbweave bench route JOB                                # anywhere: JOB/out.json, JOB/route.log
pcbweave bench judge JOB                                # needs KiCad: connections left open, errors beyond the reference's own
```

[bench/README.md](bench/README.md) has the scripts that do this for a list of public boards, here or on a job
queue, and the regression set of twenty.

Start with [docs/CONTRACTS.md](docs/CONTRACTS.md): every file format, the coordinate frame (with a worked
example), the check interface and the fixtures.

## Layout

- `pcbweave/snapshot.py`: load and save snapshots, the one coordinate transform, moving parts (KiCad's Python can import it too).
- `pcbweave/schemas/`: one JSON Schema per format, loaders and validators; `technology.py` finds and combines technology files.
- `pcbweave/kicad/`: `export.py`, `write.py`, `strip.py` (run in KiCad's Python 3.9) and their wrappers.
- `pcbweave/geometry/`: the geometry kernel: clearances between shapes, as KiCad's rule check judges them.
- `pcbweave/checks/`: one module per check, found automatically.
- `pcbweave/floorplan/`, `placement/`, `placer/`, `escape/`, `plane/`, `preroute/`, `oracle/`, `topo/`, `campaign/`, `finish/`, `bench/`, `report/`, `flow/`: the steps.
- `core/`: what is compiled (Rust): the topological router's inner loop and the placer's search. Built when the package is
  installed, or with `cargo build --release` there after a change of it; without it the Python router runs (`docs/BOARD_MODEL.md`, section 8).
- `pcbweave/templates/`: fan-out templates (one JSON file each).
- `pcbweave/tech/`, `pcbweave/mcu/`: the technology files and MCU pin files (package data; `PCBWEAVE_TECH_DIR` names
  another technology folder).
- `bench/`: the benchmark's board lists and scripts (not part of the package).
- `fixtures/`: two real boards with their names taken out, and tiny synthetic boards (`fixtures/README.md`). The
  tests read only these.

The library code names no part, net or board: those live in `board.toml` files, fixtures and tests.

## License

MIT.

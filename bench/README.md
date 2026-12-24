# The benchmark: public boards routed again, beside their designers' routing

`pcbweave bench` makes one routed board into a routing job, routes it and has KiCad judge the result beside the
designer's own routing (see the main README). The scripts here do that for a list of boards, on this machine or as
an array of tasks on a job queue. The boards are third-party work and are not in this repository.

## The boards

Two collections. The first is the regression set: the lists `twenty` and `mask` name boards of [PCBench](https://github.com/PCBench/PCBench) (MIT; the lists were made at its commit
`dec3be7`): `PCBs/NAME/processed.kicad_pcb`, routed boards in KiCad 5 format. Clone it anywhere and pass its `PCBs`
folder as BOARDS.

- `lists/twenty.txt`: the regression set, twenty boards (lines: TIER NAME). Nineteen route whole every time and take
  seconds to minutes; `kitspace_f-91w` is the hard one (one connection is usually left open) and takes most of an hour.
- `lists/mask.txt`: five of them, for runs with `--mask` (other nets' copper kept out of the pads' solder-mask
  openings).

These boards were used while the router was built: a run of them is a regression check, not a test on unseen boards.

The second is broader: 35 boards of [pcb-corpus](https://github.com/punkfab/pcb-corpus) (235 open-hardware boards in
today's format, each with its designer's placement and its own project rules, each under its source's licence; the
lists were made at its commit `1e999b4`). Its `boards` folder is BOARDS. The boards were picked by a rule from the
collection's published features alone, before any was routed here: one a repository, about ten for each of parts on
both faces, tangled wiring, dense, via-heavy, fine pitch with several widths, four layers, ball grids, shaped or cut
outlines, differential pairs, power, through-hole and easy ones, over all sizes.

- `lists/corpus_work.txt` (17): to work on.
- `lists/corpus_held.txt` (18): was held out, and used for one confirmation on 23 December 2026 (`docs/ROUTER_NOTES.md`, "On boards
  nobody had looked at"). Ordinary boards since: the next confirmation needs new ones.

Forty were picked and five could not be prepared: two split an inner plane between several nets, one has a paste margin
that differs by axis, one an outline that is not closed, one zones on no copper layer. Custom rules (`.kicad_dru`) go
to KiCad's check, and the router is told the distances in them that hold for the whole board (`pcbweave/bench/custom.py`).

## The scripts

Every job is a new folder `WORK/NAME/TAG`; nothing is overwritten, so each run takes a new tag. `PCBWEAVE` names the
command where it is not on the path.

| Script | Needs KiCad | What it does |
|---|---|---|
| `prepare_list.sh LIST BOARDS WORK TAG [DATASET]` | yes | every board of the list prepared as a job; DATASET gets the part of each job a router needs (to send to another machine) |
| `route_list.sh LIST WORK PREP_TAG RUN_TAG [N] [-- ROUTE ARGUMENTS]` | to judge | each prepared job copied, routed here N at a time and judged; a line a board |
| `route_task.sh DATASET [ROUTE ARGUMENTS]` | no | one task of an array on a job queue: the `JOB_TASK`-th job of DATASET routed under `JOB_OUT` |
| `judge_fetched.sh FETCHED WORK PREP_TAG RUN_TAG` | yes | what the array brought back (`FETCHED/tN/NAME/`) judged here; a line a board |
| `line.py JOB` | no | the line of one judged job |

```
bench/prepare_list.sh bench/lists/twenty.txt PCBench/PCBs WORK p1 DATASET
bench/route_list.sh bench/lists/twenty.txt WORK p1 r1 4
bench/route_list.sh bench/lists/mask.txt WORK p1 m1 4 -- --mask
```

A line reads: connections closed of all, what KiCad finds unconnected, the kinds of error the routed board has more
of than the designer's board (by count), then track length and vias beside the designer's.

The order the router takes connections in means nothing, and the result moves with it: compare two versions of
the router over several orders (`-- --order 1`, `-- --order 2`, ...), as ranges, never on one run.

`pcbweave bench route JOB --watch` also writes `trace.jsonl` and `ledger.jsonl`, the run's records for diagnosing
it (`pcbweave/topo/watch.py`).

## On a job queue

`route_task.sh` assumes only what an array queue gives a task: its number in `JOB_TASK` (from 1) and a folder
`JOB_OUT` that is brought back. The machine needs Python 3.13 and pcbweave installed at the commit under test, and
the DATASET folder; it needs no KiCad. The seed of `--order` fixes what the router draws at random, and it measures no time:
every board routed both on a queue and on a laptop so far came out the same, copper for copper. Only with
`--improve SECONDS` where it stops is a matter of the machine.

Check that every task came back before judging: a machine that is lost returns nothing, and `judge_fetched.sh` only
sees what is there.

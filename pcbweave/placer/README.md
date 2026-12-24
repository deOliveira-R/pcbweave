# The placer (package `pcbweave.placer`)

Automatic PCB part placement by energy minimisation: in Python, stage by stage, and as one search in the compiled core.

Airwires are springs. Pulled by them, parts that share many nets come together, so a board's functional groups
(supply, MCU, interfaces, …) assemble by themselves. Simulated annealing then refines the layout against an energy
that also states the board's rules:
- which nets must stay short;
- which groups stay compact;
- which parts must keep away from which;
- where parts may not go.

A KiCad adapter turns a board into a problem file and routes candidate placements with Freerouting, so that
placements are compared by what a router makes of them, not only by airwire length.

The approach is the classic one: force-directed placement (Quinn & Breuer, 1979, written for PCBs), simulated
annealing (as in TimberWolf), and the spreading ideas of modern chip placers (ePlace, RePlAce, DREAMPlace). The
contribution here is a small, readable implementation built for PCBs. It handles parts on both faces, keep-outs
round mechanical features, rules about noisy and sensitive circuits, and studies with parameter sweeps.

## Install

Part of pcbweave (see the top-level README). Its KiCad adapter
runs in KiCad's own Python (it needs `pcbnew`); the rest runs anywhere.

## Use

```
pcbweave placer check examples/placer/two_groups/problem.json     # what the rules select
pcbweave placer study examples/placer/two_groups/study.toml       # conditions x seeds -> examples/placer/two_groups/results/
pcbweave placer score problem.json placement.json          # score any placement
```

From a KiCad board (in KiCad's Python):

```python
import pcbnew
from pcbweave.placer.kicad.export import problem_from_board, hold_at_pin
from pcbweave.placer.problem import save

board = pcbnew.LoadBoard("my_board.kicad_pcb")
prob = problem_from_board(
    board,
    fixed={"J1", "H1", "H2"},                                   # connectors, mounting holes: never move
    groups={"U1": {"island": "mcu"}, "U2": {"island": "supply"}, ...},
    rules={"group_levels": ["island"],
           "net_weights": [{"touching": ["J1"], "factor": 4.0}],   # wires that leave the board: short
           "separation": [{"level": "island", "dirty": "supply", "fragile": ["mcu"], "range": 10.0}]})
prob["springs"] = [hold_at_pin(prob["parts"], "C1", "U1", "7")]   # C1 at U1 pin 7
save(prob, "problem.json")
```

Then route the best placement against the reference (`pcbweave.placer.kicad.route`: stripped copy, apply placement,
your own pre-routing aids, Freerouting, measure).

## Ontology

| Concept | What | Where |
|---|---|---|
| **Problem** | the board and its rules, a JSON file | `problem.py`, [docs/problem-format.md](../../docs/placer/problem-format.md) |
| **Part** | a footprint: face, courtyard and pads at each rotation it may take (0/90/180/270°, or fewer: a part that must not turn lists one), fixed or free, groups, copper on the other face | problem file |
| **Group** | a label at a *level* (e.g. island → islet); a fixed pad can belong to one (`pad_groups`) | problem rules |
| **Keep-out** | circles, rectangles, capsules per face; the edge margin per part; fixed parts' courtyards | `ground.py` |
| **Board** | a problem plus one placement, with the energy kept up to date move by move | `board.py` |
| **Term** | one part of the energy, with its own cache and move-by-move update | `terms.py` |
| **Stage** | a function on a board: spring guess, spreading, annealing, legalisation | `springs.py`, `anneal.py`, `legalize.py` |
| **Recipe** | one run's settings: the stages or the compiled search, start, temperatures, which terms are on | `pipeline.py` |
| **Study** | recipes (conditions) × seeds, with parameter sweeps, from a TOML file | `study.py`, [docs/study-format.md](../../docs/placer/study-format.md) |
| **Airwire** | an edge of a net's minimum spanning tree over its pads; two of different nets that cross are a crossing | `airwires.py` |
| **Metrics** | weighted airwire length, airwire crossings, group cohesion, separation, netlist clustering | `metrics.py` |

## The energy

All lengths in mm:

| Term | Cost | Rule it states |
|---|---|---|
| Wirelength | each net's minimum spanning tree over its pads (45° length) × the net's weight | short connections; `net_weights` rules weigh some nets more |
| Springs | weight × distance from a part's pad to the pin it serves | a decoupling cap at its pin |
| Bands | weight × half-perimeter of each group's bounding box | groups stay compact |
| Separation | weight × (range − gap) for each dirty–fragile pair closer than the range | noisy circuits away from sensitive ones |
| Prices | price weight × the congestion prices under each courtyard (optional `prices` grid per face) | stay off crowded regions |
| Wire prices | wire price weight × the prices along each net's expected wire: its half perimeter × the mean price over its box (RUDY's estimate; optional `prices.wires` grid) | route around crowded regions |
| Crossings | weight × 2 mm for each pair of airwires of two nets that cross (off unless the recipe's `crossings` is set; measured, not shown to route cheaper in general: [notes](../../docs/ROUTER_NOTES.md)) | wires that need not change layer |
| Penalties | λ × (courtyard overlap + courtyard area on forbidden ground + on reserved sites) | legality; λ rises while annealing; reserved sites are optional discs per face, fixed or carried by a part, and boxes a part carries |

Plane nets (e.g. GND on an inner plane) carry no airwire. A part with copper on both faces (exposed-pad vias, through-hole pins) has its other-face copper checked against that face's fixed parts.

## The stages

1. **Spring guess:** every airwire is a spring (a net of k pads is a clique of 1/(k−1) springs), solved by
   Gauss-Seidel against the fixed parts; each part then takes the rotation its springs pull it to. With
   `island > 1`, springs inside a group are stiffer.
2. **Spreading:** the springs keep pulling while overlapping parts push apart (the lighter one moves more), the
   edge pushes back (a part on forbidden ground goes to the nearest legal spot, however far: the springs may pull
   parts well outside the outline, towards parts that stand elsewhere), and with separation on, dirty and fragile
   parts push apart.

   Or, with the start `placed`, the problem's own positions (an earlier result to refine), each part on forbidden
   ground first moved to the nearest spot of its ground.
3. **Annealing:** moves are shift, rotate and swap. The shift reach adapts to keep about 44 % of shifts accepted
   (Lam's rule). The start temperature is set by the share of uphill moves accepted: hot, warm or cool.
4. **Legalisation:** each part still illegal goes to the nearest legal spot anywhere on its ground; if some find
   none, every part is placed again, largest first, each at the legal spot nearest to it (repack); then a
   zero-temperature polish.

## The compiled search

With `search` in the recipe one step does all of this, in the compiled core (`core/src/place/`): parts come off the board
and go back where they cost least, by chance while it is warm, and the placement is legal at every moment, so nothing is
spread, penalised or repaired. It knows the energy's wirelength (straight, not at 45°), springs, bands, separation and
crossings, and every rule for the ground; a problem with prices or reserved sites it refuses, those are the stages'.

```toml
[conditions.search]
search = 1.0            # so many times the work of one run (about a second a free part); the stages' own keys then say nothing
crossings = 1.0
bands = 3.0
separation = 1.0
```

Give it several seeds and take the best: that is worth more than one long run, and more still when the best is the one that
routes best (`[route]` in the study file, [study-format.md](../../docs/placer/study-format.md)). What it gives and where its constants come
from: [docs/PLACER_NOTES.md](../../docs/PLACER_NOTES.md). From Python: `search.run(board, seed, work)`.

## What experiments have shown

On two real 4-layer boards of about 100 parts each, filling 41 % and 51 % of their legal area:
- **The groups assemble by themselves:** clustering the netlist alone recovers the designer's groups at 93–100 %
  purity (the higher figure with the external nets weighted).
- **Wire length alone dissolves groups:** shorter wiring doesn't need compact groups. Rules the netlist can't
  know, like keeping noisy circuits away from sensitive ones, have to be stated: bands and separation.
- **Warm start for rules that move whole groups:** with separation on, a warm start (20 % uphill acceptance) from
  the spring guess works best. A cool start can't move a whole group across the board, and on the fuller board it
  left parts overlapping.
- **Routed comparison:** routed with Freerouting under the same conditions as the hand layouts, the best placements
  needed 7–15 % less track. Completion and via counts were within Freerouting's run-to-run variation: the same board
  routed three times ranged over 0–2 unrouted connections and ±3 % signal vias.

## Layout

```
pcbweave/placer/         geometry, problem, ground, terms, board, springs, anneal, legalize, pipeline, study,
                         metrics, plot, search (the compiled one), routed (what a run costs routed), __main__ (command line)
pcbweave/placer/kicad/   export (board -> problem), route (compare placements by routing), strip
tests/placer/            synthetic boards only
examples/placer/         a small synthetic board and a study
docs/placer/             problem and study file formats
```

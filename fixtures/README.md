# Fixtures

Two real boards with their names taken out, at several stages, and tiny synthetic boards. The real boards' files are
frozen: they were exported once and are not made again here. The synthetic ones are written by `synthetic/build.py`.
Every file here validates against its schema (`tests/contracts/test_schemas.py`).

```
.venv/bin/python fixtures/synthetic/build.py
```

Technology of every real board: `baseline_4layer` + `small_via_050` (the 0.5/0.25 mm vias both boards use).
The board1 snapshots are annotated from board1's `board.toml` (islands, fixed parts), kept in `board1/`.

board1 appears at four stages, labelled `rev_a` to `rev_d` (oldest first). `rev_a` is placed and unrouted. `rev_b`
and `rev_c` are routed; their escapes and pre-routes were laid by an earlier, hand-driven layout. `rev_d` is the
board as the flow plans it from its `board.toml`. board2 appears routed, and stripped in `board2_placed/`.

| Directory | Board | Notes |
|---|---|---|
| `board1/` | board1's intent for the tests | `board.toml` (its `kicad_board` names `../routed/board1_routed.kicad_pcb`, whose `fp-lib-table` gives the footprints; `netlist` and `[mechanics] source` name the two files beside it), `net.net` (the netlist KiCad exports from the schematic), `mechanics.json` (the mechanical export the outline and keep-outs come from) |
| `board1_planned/` | board1 as the flow plans it, at rev_d | `pcbweave flow plan BOARD.toml -o WORK --until escape`, the files copied: `snapshot.json` (the board before any decision), `pinmap.json`, `access.json`, `preroutes.json` (the decisions the floor plan reads after the first escape pass). Made again the same way when the flow's first steps change what they decide |
| `board1_rev_c/` | board1 at rev_c, routed (`unrouted`: A_005 2, A_006 1, S_113 2) | 1390 tracks, 197 vias (183 tracks and 100 vias locked). Decision files taken from it: `placement.json` (every part), `access.json` (87 locked vias that serve a pad, with their stubs and route ids), `preroutes.json` (the other 92 locked tracks and 13 vias, and the board's own areas that the area intents describe), all with their board.toml route id except plane-access GND copper (CONTRACTS.md section 7), `pinmap.json` (the MCU's map; `escape` = the site serving the pin), `zones.json` (the board's hand-drawn floor plan, with each zone's usable area, demand and fill). The board itself, `board1_rev_c.kicad_pcb` with its `.kicad_pro` and `.kicad_dru`, for the KiCad tests that read it (the round trip, the frame rule, the geometry kernel against KiCad's DRC) |
| `routed/` | a board the router completed: one run of a campaign on board1 with its hand placement and every copper step by the tool, with its project files (`fp-lib-table` names `footprints/`) and the `preroutes.json` and `access.json` it was planned from | the input of the finish's KiCad tests: 0 unconnected, 0 DRC errors, 9 dangling vias before the finish |
| `board1_rev_b/` | board1 at rev_b, routed (8 unrouted) | 1342 tracks, 171 vias: before the GND fan-out found a site for nearly every pad |
| `board1_rev_a/` | board1 at rev_a | placed but unrouted (no tracks, no vias) |
| `board1_placed/` | board1 at rev_c, every track and via removed | made with `pcbweave/placer/kicad/strip.py ... tracks`; pours, plane and rule areas kept |
| `board2/` | the second board, routed (0 unrouted) | the held-out board: no `board.toml`, islands null. The board itself (`board2.kicad_pcb` with its project files), for the frame-rule test |
| `board2_placed/` | the same, every track and via removed | |
| `router/` | board1's router input as recorded | `board1_unrouted.dsn`, `freerouting.log`, and `snapshot.json` of the board that produced them (below) |
| `footprints/` | `custom.pretty`: the custom footprints that board1 (six) and the second board use | read by `pcbweave.kicad.create` through `routed/fp-lib-table`, and by the frame-rule test |
| `synthetic/` | four 20 x 20 mm boards and format examples | see `synthetic/build.py` |
| `targets.toml` | the measurable goals, in the `targets.toml` format | read by the campaign tool's statistics |
| `invalid/` | files that must be rejected | `board_copper_coordinates.toml`: a routing intent with typed copper |

**The router input** (`router/`). The DSN that Freerouting 2.5.0 was given for board1, and its log of one run (it
opens with "Board has 124 pre-existing clearance violation(s)", then 22 passes of round 1). The board was board1 at
rev_c, prepared up to the router: its placement equals rev_c's, and it has 183 locked tracks and 99 locked vias.
Exported again from that board with its project, the DSN differs from the recorded one only in its clearances
(0.15 mm and 0.0375 smd-smd from the project; 0.2 and 0.05 in the recorded file) and in what follows from them (the
keep-out radii around holes) and the order of two via padstacks. The DSN, the log and the snapshot are never
rewritten. The DSN's first line names the file only (the export wrote an absolute path).

**Baselines these fixtures give** (the numbers the escape planner and plane access start from):
- **Pin access.** 15 MCU signals change face (their other ends are on the far face). On rev_c 11 of them have a
  locked via serving their pin (`pinmap.json` `escape`); I_053, A_005, A_006 and S_113 have none (I_053 has no
  locked copper at all: the router joined it). Counted by MCU pin instead, a via serves 12 pins, one of them a GND pin.
- **Plane access.** GND SMD pads whose locked copper reaches no via or plated hole: 26 at rev_b and 6 on the
  router input of rev_c (docs/CONTRACTS.md section 11).

**Synthetic boards** (technology `baseline_4layer`, GND plane on In1):
- `qfn16_lower_face`: a QFN-16 on B, rotation 90; 14 signal pins go to resistors, 9 of them on F (each needs a via) and 5 on B; VCC to a capacitor on B.
- `plane_pads`: six capacitors with GND pads on both faces; C6 sits in a no-via keep-out, so its GND pad needs a stub out. A 2 x 1.5 mm cut-out at (15, 10).
- `locked_wall`: a locked VCC ring on B.Cu around R1's SIG pad, 0.35 mm from the pad: SIG cannot leave on B and no 0.6 mm via fits inside.
- `overfull_zone`: ten 0603 parts in island `crowd`; `overfull_zone.zones.json` gives them a 4 x 4 mm zone (16 mm2 for about 43 mm2 of courtyards).
- Format examples: `qfn16.fanout.json` (a fan-out template; its own-layer options have ids), `prices.json` (a 40 x 40 grid with a priced square on F.Cu), `report.json` (one failing check), `campaign.json` (three runs on locked_wall), `oracle.json` (a verdict on locked_wall). They show the formats; they are not measurements.

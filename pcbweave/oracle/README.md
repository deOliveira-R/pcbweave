# The oracle: a global router that judges a board

Before the real router (Freerouting, an hour per campaign) runs, the oracle routes every net of the board coarsely, in
seconds, and says which nets cannot fit and where they get stuck. It does not tell the real router what to do
(Freerouting takes no corridors); it is a fast, repeatable judge, so a placement or a set of via sites can be compared
with another before any campaign.

```
pcbweave oracle SNAPSHOT -o DIR [--pinmap pinmap.json] [--placement placement.json] \
    [--access access.json] [--preroutes preroutes.json] [--board board.toml]
```

judges the snapshot planned with the decisions given (`pcbweave.snapshot.planned`: the pin map's nets, the placement,
the assigned sites and pre-routes as locked copper),

writes `DIR/oracle.json` (with the digest of what it judged) and `DIR/prices.json` (docs/CONTRACTS.md section 7) and
prints a one-line verdict, then each
net that does not fit with the places that block it:

```
oracle: 3 of 89 nets do not fit: NET_A, NET_B, NET_C (3.00 tracks find no room; 30 rounds, 11.9 s)
  NET_A: B.Cu wall [[19, 42]] at (21.25, 9.75) over by 1.00
```

From Python: `pcbweave.oracle.run(planned, board)` (planned: a planned snapshot) returns the two documents, the blocking places,
the connections with no path and the verdict. The report check `pcbweave/checks/oracle.py` reads an `oracle.json` already
written (the report must run in seconds; the oracle takes up to tens of seconds on a full board).

## How it works, in plain words

**The board as a grid.** The board is cut into 0.5 mm squares (cells) on each signal layer (plane layers carry no
routing). For each cell the geometry kernel (`pcbweave.geometry`) says where a 0.2 mm track could run: it treats every
pad, locked track, locked via, hole, keep-out and the board edge as an obstacle, grown by the clearance. A cell can hold
free room on both sides of a thin obstacle (a locked track passing 0.35 mm from a pad, say), so each cell is split by
the separate free *regions* it touches, found on a 0.07 mm sample grid fine enough that even the thinnest obstacle
shows. A route steps from cell to cell (8 directions) staying inside one region, or crosses an obstacle: the blocked
part of a cell is a *wall* node that holds no track, so crossing it is allowed but always counts as over-full. That way
a net that is walled in is not merely "unroutable": it shows the cells that wall it in.

**Room, counted across a cut.** Tracks lie side by side across a gap: n tracks of width w at clearance c need
n w + (n - 1) c, so a gap W wide holds (W + c) / (w + c) of them. Said with the free points (where a track's centre
may lie, E = W - w wide): E / pitch + 1 tracks, pitch = w + c (0.35 mm for the 0.2 mm Default class). A 0.5 mm
track or a via takes (its width + c) / pitch of that room. Because of the "+1", room does not add up cell by cell: a
1 mm gap holds 3 Default tracks, not 2 x 2. So the oracle puts its limits on *windows*: each region of a cell (its
narrower free extent, across x or across y, and at most its free area / cell side, which catches a channel running
at a slant), and each two neighbouring cells of one region (side by side, stacked or
corner to corner: their narrowest free extent together, across every cut a track crossing from one to the other may
cross). A net counts once in a window. A run of free cells then holds about what fits across it, however the tracks
are spread over the cells.
Free extents are measured on the 0.07 mm sample points, with each edge sample's distance to the nearest obstacle
telling where the room ends between two samples (exact for an obstacle square to the cut, a little less otherwise).

**Vias.** A net may change layer only where a via of its class fits (checked by the kernel at 9 points per cell,
against every obstacle, with the planning rules: not in a pad, not in paste, not in the router's edge strip). The
oracle keeps one point per cell: the legal one nearest the cell's centre. A via takes room in the windows of every
layer it passes, at most what each holds (the kernel already found that the via itself fits; the windows judge what
else fits beside it). Two via sites closer than the two vias plus a clearance form a *via pair* that holds one via, so two
nets cannot put vias there both (neighbouring escape vias competing for sites, as seen on board1). A net's own plated
holes and locked vias change layer for free.

**A net's own copper.** Its pads and locked copper cost nothing to walk along and take nobody's room. A route leaves
them only into a free region that touches them (an *exit*), or through a wall. In an exit a track lies partly on its
own copper, which the free extents leave out, and may neck down to leave a pad between close neighbours, so there it
takes at most what the window holds: a 0.5 mm track leaving its pad does not overflow a gap a 0.2 mm track fits,
while the same gap further from the pad does stop it (a choice: the real router may or may not neck down). Copper of one net closer together than any
net's track can pass (narrowest class track plus two clearances: two neighbouring pins of one net) counts as joined:
nothing else can use that gap. A pad with no copper on the routable board (in a cut-out, beyond the edge) can never be
reached: its connection has no path.

**Routing one net.** The net's pads (each group already joined by locked copper counts as one) are joined by a minimum
spanning tree; each link is a two-pin connection, routed by A* (the cheapest path, guided by the straight-line
distance) from everything the net already reached. A step costs its length, more where a window is congested; a via
costs 2 mm of track, more where its windows or via pairs are taken.

**Negotiation (PathFinder).** All nets are routed. Then every over-full limit gets a lasting price (its *history*)
and sharing gets dearer each round (the *present factor*), and the nets that use an over-full place are torn up and
routed again. Nets that have alternatives move away; what is left over-full after 30 rounds does not fit. The history
prices are the Lagrange multipliers of the capacity limits: they are what `prices.json` reports, for placement and
plane access to steer away from.

**Repeatable.** Everything is visited in a fixed order (nets by name, ties by node number): two runs on one input give
the same `oracle.json` (except `seconds`, the measured run time) and the same `prices.json`.

**Layer restrictions.** With `--board`, board.toml's `[rules] class_layers` limits each class to its layers, as
Freerouting's `use_layer` does (below). A class whose set leaves out its pads' layer gets no path at all, as in
Freerouting: such a net is listed as not fitting, with its connections that have no path.

## What it outputs

- `oracle.json`: for every routed net, the layers its global route uses (the "layer per net" a `class_layers`
  restriction can be built from; a net with nothing to route reports the layers of its own copper), its length, its
  vias and its overflow: its share of the over-full limits it uses, plus one whole track of its class for each
  connection with no path at all; `unfittable`: the nets with overflow; `score`: the total, in tracks (0 = everything
  fits; variants are ranked by it). A board with a connection that cannot be made never scores 0.
- `prices.json` (source `oracle`): per signal layer and cell, `demand` (tracks the global routes put in the cell),
  `capacity` (tracks that fit across the whole cell) and `price` (history plus what is still over-full, of the
  dearest limit covering the cell).
- The places that block each unfittable net (a cell, two cells, a wall or a via pair): printed, and in `run()`'s
  result, as are the connections with no path. oracle.json has no field for them yet.

The report check (`oracle`) fails a verdict whose nets are not the snapshot's routed nets: it was made for another
board or an earlier version of this one.

All numbers are named in `settings.py` with their origin.

## Limits (what it does not see)

- Copper zones (pours, power areas) are not obstacles, as in the geometry kernel: KiCad refills them around tracks.
- It uses the technology's net classes (track widths, vias). The router's input may differ: the recorded DSN of the
  first board gives every net one class at 0.2 mm (the report's router-input check).
- Windows are one or two cells (side by side, stacked or corner to corner). A channel whose cross-section spans
  three cells or more is held by overlapping one- and two-cell windows, which is close for a straight channel but
  loose for a slanting one: a 45 degree slot 0.8 mm wide is judged to hold three 0.2 mm tracks where two fit (a
  0.5 mm one is correctly judged to hold one). Within one cell the room is counted as between walls even at
  the cell's open sides, which is exact for tracks of one width but strict for a wide track beside a narrow one: a
  0.5 mm and a 0.2 mm track in one cell need 0.85 mm side by side and are judged over-full, though they may fit
  straddling the cell's edge. Measured case: on the second board (placed-only, and routed with its locked copper kept)
  3V3 (0.5 mm) and C_010 share one cell at U202's pin tips after 30 rounds and are judged over by 0.57 tracks; on
  the routed board C_010 leaves the other way, between the pins. Why 30 rounds of negotiation do not move one of
  the two is not established. Small overflows like this one (under a track) also come and go with details of the
  model: treat a net over by a fraction of a track as a question, a net over by whole tracks as a verdict.
- It is a global router: two nets may cross on one layer without a via.
- A net that must cross a wall moves along it from round to round (every wall cell gets history once used), so the
  wall cell it finally names is one of several equivalent ones. A board with such a net never converges and always
  runs all 30 rounds.
- Whether its verdict ranks variants as campaigns do (one of the targets in `fixtures/targets.toml`) is not yet
  measured: that needs scoring the oracle against archived campaigns.

## Freerouting obeys a layer SET per class (tested)

An earlier test found that nets limited to `In2.Cu` alone got no copper at all (a net must leave an SMD pad on
the pad's own layer). The open question was whether a set that includes the pads' layer works, and its syntax.

**Syntax.** In the DSN's network section, a class of its own with the layer names listed in one `use_layer`, inside
the class's `circuit` block, beside its `use_via`:

```
(class restricted NET_A NET_B ...
  (circuit
    (use_via "Via[0-3]_600:300_um")
    (use_layer B.Cu In2.Cu)
  )
  (rule
    (width 200)
    (clearance 200)
  )
)
```

The nets are removed from the `kicad_default` class's list (a net is in one class).

**Method.** A copy of the recorded router input (`fixtures/router/board1_unrouted.dsn`), Freerouting 2.5.0 in Docker
(`eclipse-temurin:25-jre`, no network), 8 passes, one thread (`-mt 1 --router.optimizer.max_threads=1`), one container
at a time. Layers of each restricted net's wires were read from the session file (SES), leaving out the locked wiring
the DSN already had. Three runs:

| Run | Restricted nets | Set | Result |
|---|---|---|---|
| 1 | the 41 Default-class nets whose pads are all on B.Cu | `(use_layer B.Cu In2.Cu)` | 131 new wires: 94 on B.Cu, 37 on In2.Cu, **none on F.Cu**; 16 of the 41 nets used In2 through vias. 3 nets got no new wire (one already joined by locked copper, two left unrouted; both route in the control) |
| control | none (the DSN as recorded) | none | the same 41 nets: 97 new wires, 77 on B.Cu, 20 on In2.Cu, also none on F.Cu (so run 1 alone cannot show F.Cu was excluded); 12 of them used In2.Cu |
| 2 | those 12 nets (pads all on B.Cu, used In2.Cu in the control) | `(use_layer F.Cu B.Cu)` | 31 new wires: 24 on B.Cu, 7 on F.Cu, **none on In2.Cu** (the control had In2.Cu wires on all 12: 20 in total); the nets went to F.Cu instead, through vias. 2 nets got no new wire (left unrouted). Nets outside the class still used In2.Cu |

**Finding.** Freerouting obeys a layer set per class: the restricted nets used only the listed layers (run 2 excluded
a layer they used when free, and none of them touched it), and used every listed layer (run 1). A set that includes
the pads' layer therefore routes; the earlier In2-only test got nothing because it excluded the pads' layer. So
board.toml's `[rules] class_layers` maps one-to-one onto `(use_layer L1 L2 ...)` in a class of its own. Whether a
restriction makes the board route *better* is a campaign question (8 passes of one round are not a measurement: run
1 ended with 57 unrouted, run 2 with 58, the control with 59).

The router's count of pre-existing clearance violations changes with the extra class: 124 in the control, 130 in run 1,
129 in run 2. The added class carries its own `(rule (width 200) (clearance 200))`; why the count moves is not known
(the report's router-input check owns that log line).

The experiment was run on scratch copies; its scripts and logs are not part of this repository.

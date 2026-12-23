# The topological router (package `pcbweave.topo`)

Why: a grid or shape router decides where each track lies while it searches, so an early track blocks a later one
with copper that could have moved aside. Here a track first has no coordinates at all: only which obstacles it
passes on which hand, and in what order it lies among the other tracks. Room is tested on that order. Coordinates
come last, and all at once.

A layer is one sketch. A via is the same small obstacle in every layer's sketch, and it can be put in after the
wires: they are not cut, they pass round it (see "Vias").

## The steps

| Module | What it holds |
|---|---|
| `mesh` | An exact constrained Delaunay triangulation (whole-number coordinates, 1 nm): the layer cut into triangles whose sides include every obstacle side |
| `layer` | One copper layer: obstacles (polygon, net, clearance, core), the rim, which triangles are free, where a wire may end; how far each corner of a round outline stands outside the true copper |
| `board` | A snapshot's layers as `layer.Layer`s (the geometry kernel's shapes as polygons drawn just outside them) and its connections as source and target obstacles |
| `sketch` | The wires as ordered crossings of mesh sides; the room rules (a side, a corner); the search; the negotiation (`route_all`); draw, test, re-route (`settle`) |
| `draw` | Copper from the sketch: each wire a rubber band pulled tight round discs at the mesh points it passes |
| `check` | The sketch's own test of a drawing against the obstacles' true shapes (a core grown by a radius) and the other wires |
| `replay` | A routed board as single-layer problems with known answers and the router's own path for each (`split`), and what its router left open (`opens`) |
| `remesh` | The mesh changed under the wires: a point put in a triangle or on a side, a side turned, a point taken out; a via planted among the wires (`plant`) and taken out again (`uproot`) |
| `via` | Where an open connection changes layer: the sites, the way through all the layers, the region each via stands in |
| `complete` | A routed board finished: each open connection offered on a followed base, then through new vias, the router's copper kept wherever it stays legal |
| `follow` | A wire laid along a line already drawn (a router's track): an exact walk through the mesh. A finished board is taken over in seconds, with nothing to decide |
| `weave` | All the connections of a board negotiated together through all its layers: a connection is wires on one or more layers and the vias between them, ripped and put back whole |
| `route` | A snapshot's open connections routed whole (`pcbweave route`): the layers as sketches, the connections of each net, the negotiation, the width ladder for what finds no way and for what is in its way, the one move, the widths given back, the copper drawn |
| `core` | The compiled router (`core/`) as a `weave.Weave`: the first fill by the same steps, the same copper, and the one move, which only it makes |
| `laws` | What the sketch and its drawing owe each other (`docs/BOARD_MODEL.md`), as questions: does a line pass the copper its wire passes, does legal copper have room |
| `frames` | A run as a film for ParaView, one VTU file a step (`pcbweave route --frames FOLDER`) |
| `picture` | A layer as SVG: the mesh, the copper, the wires as drawn, their crossings, and where room is short |
| `watch` | The records of a run for diagnosing it: where the board stands at every step (`Trace`) and what each net costs and pays in every round (`Ledger`); `pcbweave route --trace FILE --ledger FILE` |

```
kernel = Kernel(fixed_snapshot, copper="all", pad_clearance=pc)
layer, conns = board.problem(kernel, "F.Cu", connections)     # {name: (net, width, clearance, sources, targets)}
sk = Sketch(layer)
failed, overfull, lines, short = settle(sk, conns, slack=board.SURPLUS)
# lines: {wire id: [(x, y), ...]} in mm; failed, overfull and short are empty when the layer is done
```

## How it decides

- **Order, not position.** On every mesh side the wires that cross it are kept in order; in every triangle the
  orders agree, so two wires never cross. A side holds its wires when their widths and clearances fit in its
  length; the wires round a corner must also fit between the corner and the side opposite.
- **Negotiation.** A wire may be laid where there is no room, or across another wire (which is then taken out), at
  a price. The price of a place that stays too full rises each round, and so does the price of taking out a wire
  that was taken out before (PathFinder's scheme: McMurchie and Ebeling, 1995). The constants and their origins
  head `sketch.py`.
- **Rubber bands.** The order gives each wire, at each mesh point it passes, the distance it must keep: a disc on
  a known hand. The wire is the shortest line past all its discs: straight pieces and arcs (Dai, Dayan and
  Staepelaere, 1991). The first pull is the funnel algorithm. Wires and copper of other nets push a wire where the
  mesh alone does not say so.
- **The drawing is the proof.** A sketch that passes its room rules is a claim. `settle` draws it, tests the
  drawing, charges a wire for the sides near where its drawing fell short, routes on, and keeps the best drawing
  it met. The board's rules proper are the geometry kernel's and KiCad's: every result below was checked by both.

## Vias

- **A point goes in under the wires.** A wire is the mesh sides it crosses, so a new mesh point changes the wires
  that pass its triangle. What there is to choose is the *region* the point stands in: which wires pass between
  it and each corner. Everything else follows, and no wire is cut. A side is turned, and a point taken out, the
  same way: each wire keeps where it enters and leaves the changed patch, and its order among the others.
- **A via is planted from its middle outward** (`remesh.plant`): the centre in a region, each outline corner
  where no wire comes between it and the centre, then the outline's sides forced by turns. The wires that passed
  there now pass on the side the region says; taken out again (`uproot`), they are the lines they were.
- **Where it stands is part of the search.** Sites are grid points legal against the copper that does not move
  (pads, locked tracks, the vias there are), not against the router's tracks. One search runs through the
  sketches of all the layers: it may stop at a site in a triangle and go on from it in another layer, at the
  price of a via (`VIA_COST`) and of the room the via would lack among the wires on every layer.
- **Then the negotiation.** `complete` plants the vias in every layer, offers the legs as any connection, and
  negotiates again a layer the via made too full. The copper is taken only if every layer comes out legal by
  the kernel; a track of the router's that the via pushed aside, or that comes too near it, is drawn anew.

## The one move (the compiled router only)

When the negotiation has filled the board once, a few connections come out and go in again one after the other, each
the cheapest way that makes nothing else give way, and the board stays so where it then costs less (ruin and recreate:
Schrimpf and others, 2000). Made over and over, this one step shortens the board, closes what is open and widens what is
narrow (`core/src/moves.rs`). At the end a wire that is still narrower than it started is made wider where it lies.

- **One number.** A board costs its mm of wire, `VIA_COST` a via, 1 a mm of wire narrower than its net may be, and 1000 a
  connection it still lacks. The number never rises, and there is nothing else that is made small.
- **A net is what hangs together of it** (`core/src/nets.rs`). The copper that stands falls into parts, and the
  connections join them, any to any; a wire may end on a via that another connection of its net drilled. What a net lacks
  is one connection less than it has pieces, whichever of its connections are out.
- **A way is as long as its line pulled tight** round the corners it has passed (`core/src/length.rs`). The negotiation
  counts through the middles of the mesh's sides, which on an open board are far from where the wire will lie.
- **While something is open a try may be a negotiation**, from the board that stands and with its prices at their start. The
  first fill gives a connection up when its prices are worn out, which on a tight board is long before the room is
  (docs/ROUTER_NOTES.md). After each the other tries get as much work before the next is made. One of them can take longer
  than the first fill did.
- **It is over when it brings next to nothing.** A sweep is as many tries as connections may move. The run ends with the first
  one that brings less than 0.1% of what the board's copper costs, and while something is open not before a negotiation has
  been refused on the board that stands. `--improve SECONDS` or `--tries N` takes the place of that end, and `--tries 0` is
  the first fill alone.
- **What a drawing refutes stays known.** A gap between coppers that stand, where the room rules find room and the
  drawing does not, is a cut from then on, unless the board that stands is itself too full there by the count: it is legal
  as drawn, and stays legal by its count.
- **Chance says where to look, never what is true.** The place, the number and the order are drawn at random; whether
  the board is legal, whole and cheaper is found out from the board as drawn. The core has no clock: what a try does, and
  where the run is over, follows from the seed (`--order`) and the tries before it, so the same order makes the same board
  again, on any machine. Only `--improve` stops where the machine is by then.

## Measured (board1)

- **The rules against boards known to be legal.** Every run of three campaigns on board1 (88 boards, 264 layers, about
  24,000 connections), each connection laid along its router's own tracks (`follow`): no side or corner
  overfull and no drawn piece short on any layer, 1 to 5 s a layer. 14 connections could not be laid so (the
  router's track crosses another of its net) and go to the search.
- **What Freerouting 2.6.0 left open** (`complete`). The twelve incomplete runs of two campaigns, 15 open
  connections: 13 closed, on 11 of the 12 boards; KiCad finds those 11 with 0 unconnected items and no clearance
  error or short (dangling via and track warnings as on the router's own boards). Ten boards take 3 to 8 s. Twelve
  closures are at the net class's width; V_149 closes only at 0.15 mm (class 0.20 mm). The router's copper stays: in
  ten boards 0 to 6 clusters are redrawn, in the V_149 board 20 of 174; a redrawn cluster gets its class's width
  where that fits. By the flow's own width judges (`finish.widths`, then `finish.widen`) ten of the eleven
  completed boards have the same findings as their router's board and the same or less copper below class width;
  the V_149 board has one more: a V_150 run of 8.6 mm at 0.37 mm (Power, 0.5 mm) that `widen` cannot widen (two vias
  and a pad). The router's own boards hold such runs too (5 of the 12: V_150 or M_101, 1.7 to 8.7 mm).
  The twelfth board (one run; I_051 and L_069) has a way on one layer that is not
  legal: it needs a via, or a search that moves more.
  Seven of the twelve runs were complete in an earlier round of their router (a campaign now stops there): the gain over
  a campaign as it runs today is 4 of the 5 runs that were never complete.
- **The search alone**, without the router's paths, on the 8 layers it had left overfull or short before the
  model's faults were mended (one name per triangle, the hole's ring, round copper as circles): 6 now legal (3 to
  93 s), 2 with one wire short (108 and 165 s). The model was the main cause; the search is slow where it is tight.

## What it does not do

- **Move a via**, the router's or its own, once it stands: a via is planted where the search priced it and taken
  or not. Nor does it take out a via of the router's that a better way would not need.
- **Vias that do not span the board** (blind, buried, micro): a new via stands on every layer.
- **Share a via between a plane and two faces on purpose**: a new via joins what its legs join.
- **End a wire on a wire.** A branch is a wire laid on a wire of its net as far as the copper they both end on; the place
  where they part has no name, and no width of its own.
- **Vary a track's width** along its length: a wire has one width, so a cluster that `complete` redraws is at its
  class's width or, where that does not fit somewhere, at its router's narrowest from end to end (measured above:
  one Power run on twelve boards). The router narrows in mid-route as well as into pads, so the remedy is a
  width at every crossing (room rules, drawing and check), not a neck at the ends.
- **Prove room everywhere before drawing.** A cut from a corner to any other corner or to the inside of a wall is a
  place the sketch can ask and price (`Sketch.cut`), but beyond the mesh's own sides it asks only those at which a
  drawing has fallen short.

# Router notes: what was measured, what is open

Working notes on the topological router (`pcbweave/topo/`; its README explains the method). Each line here was
measured or decided at some point; where code has moved since, the code is right and the note is to be corrected.
Results on private boards are left out: everything below can be repeated with the public benchmark (`bench/`).

## The problem as the router poses it

- **Unknowns:** for each connection, a class of paths (which obstacles it passes on which hand, in what order it
  lies among the other wires) on each layer it uses, and the sites of its vias.
- **Cost:** mm of wire as drawn, plus `VIA_COST` mm for each new via (`Weave.energy`).
- **Constraints:** room. Every cut between two coppers has a capacity; the wires across it must fit.
- **How the steps map to it:**
  - the negotiation (`Weave.negotiate`) is a price method: a place too full gets a price, and every connection is
    sought again against the prices;
  - the sketch tests only some cuts (mesh sides, a corner against its facing wall, registered cuts). The drawing
    (`draw`, `check`) finds the cuts that were missed, late; a piece that falls short names its cut, and the cut
    becomes a place with a price (`Weave._learn`);
  - the descent (`Weave.descend`) is a local search on a legal board: one connection sought again, kept only if the
    board stays legal and costs less;
  - the closing (`Weave.close`) tries what was left out on the board the descent left.
- **Wanted and not there:** a lower bound on the cost. Measured on one dense four-layer board: connections each
  routed alone cost about 70% of the finished board, and the difference is wires in each other's way (two-via hops
  under another wire), not cut capacity. A useful bound must count forced crossings (planarity), which a
  cut-capacity Lagrangian does not see. Splitting the connections into small groups that cross and routing each
  group alone explains about a third of the gap. Rules for any bound: check bound <= actual net by net, have a toy
  board where the bound is the optimum, over-estimate capacities and under-estimate demands.

## How to read a result

- **The result depends on an order that means nothing.** The negotiation takes connections by name wherever it needs
  an order. With six shuffles of that order on `kitspace_f-91w` the cost of the same code ranged over about 25%
  (811 to 1041 on one version, 832 to 966 on the next). A first comparison of those two versions on one order said
  "19% worse"; it was chance. So versions are compared over several seeds (`--order`), as ranges.
- **Taking a net out and putting it back** measures this same spread, not the net's effect.
- **KiCad is the judge**, on the routed board, beside the designer's own board: errors are counted beyond the
  reference's own, by kind.
- **Never quote the cost of a board that is not complete**, and never compare seconds on a loaded machine: count
  work (searches, trials, rounds).
- **The benchmark is thin.** Nineteen of the twenty boards route whole every time; only `kitspace_f-91w` is hard.
  The twenty were used while the router was built. A harder set, not seen before, is needed.

## The twenty boards (December 2026)

- All twenty judged by KiCad: nineteen fully connected with no error beyond the designer's board; f-91w leaves one
  of 83 connections open. Track is shorter than the designer's on nineteen (about 10% from drawing wires tight, the
  rest from the descent); vias are more on ten boards, fewer on eight.
- An autorouter of the usual kind, on the same bare boards, connects nineteen of twenty as well (it fails f-91w
  too) in 5 to 25 seconds a board. Ours takes 10 seconds to an hour. **Speed is the weak side.** Known costs: every
  descent trial copies and redraws much of the board; setting up via sites; `mesh.around` scans the side table.
- Results are the same on a laptop and on a cloud machine, copper for copper, on every board compared.

## What fixed what (so that it is not found twice)

- **Vias too full the moment they are planted** was the decisive fault of the first whole-board negotiations: the
  search priced a via's room only against its triangle's corners. `Weave._crowd` prices the planted via exactly and
  the way is sought again at that price. Before this, letting every wire drill was a disaster.
- **One planting can make dozens of places too full**, nearly all between the new via and copper beyond the
  triangle: `squeeze` prices every copper within `CUT_REACH` (`Sketch.beyond`).
- **A price must stay with the room, not with the site.** A via taken out was planted one site along, where the
  place had a new name, so its price never grew: a via against fixed copper is named by that copper
  (`Sketch.named`, `beside`).
- **Registered cuts.** The pieces of a drawing that fell short lay at straight cuts between two coppers that no
  mesh side joins. A cut is now a place the search can price (`Sketch.cut`, `across`, `cut_short`).
- **The exit rule walled pads in.** The "does it fit even alone?" test counted other nets' wires leaving the facing
  wall. Fixed (`corner_short(exits=False)`); the rule is still coarse: an exit counts against every corner facing
  its wall, wherever on the wall it is.
- **Width.** A class-width track often cannot leave a fine-pitch pad. `check.leaves` gives a necessary bound, each
  open connection starts at the widest step of the ladder that leaves both its ends, and what finds no way is sought
  again a step narrower. A wire has one width over its whole length (the finish step widens what it can).
- **A drawing bug** looked like a router fault for days: wires beside two same-net wires of different widths were
  spaced from the nearer one's width, not the widest.
- **Tolerances.** The drawing test's slack is a few µm on purpose; a 1e-6 tolerance makes `settle` loop and add vias.
- **Benchmark adapter traps:** a KiCad 5 board's true least width is `trace_min` in its setup, not its narrowest
  class; a pad's solder-mask opening can be wider than the clearance (`--mask`); a slotted pad has board edge inside
  it.
- **A router's track read off its own copper.** Two tracks can touch while their middle lines do not meet (a jog
  between them shorter than they are wide). `replay._chain` joined such lines end to end, and the straight piece
  left the copper, at worst through the gap between two pads: the layer was refused as too full. Now a way steps
  from one core to the nearest point of the next. On 57 routed versions of board1 (171 layers, 15582 wires; not
  public, so not repeatable from here): 420 ways off their copper before, 0 after; layers refused 23 before, 11
  after, none newly.
- **Tees.** A branch is a whole wire that lies on a wire of its net up to the copper both end on: no new kind of
  wire end. A net class has a tree shape (`free`, `star`, `chain`); free is the default, power classes are stars.

## The hard board: kitspace_f-91w

- Usually 82 of 83; the connection left out differs from version to version and from order to order. One version
  closed all 83.
- It is a real shortage of room in one pocket (two connections, one slot), not a price artefact, though
  "no way found" is often price and not geometry: the cost ceiling and the rip price are both unbounded memories.
- An experiment that widened a quarrel to its walls reached 83. Its own finding: a way that pushes a wire out still
  pays for that wire's room, so walls are never pushed at the dear price. That is a base-definition fix to try
  first.
- Measured and still true: nearly all remembered prices sit on places that are no longer too full, and the same
  connections cycle for rounds (the trace shows states met again).
- Closing puts the left-out connection in on a saved end state, and puts 0 of 1 in from bare. Not explained.

## Open, in the order it was meant to be done

1. **The degeneration check for tees**: a permanent measurement that a board routed with tees is no worse than
   without, over several orders.
2. **The price experiment**: do damped, two-way prices (a price falls when its place is no longer too full) shrink
   the spread over orders? Criteria as ranges, six orders.
3. **A harder public benchmark set.**
4. **A saved state of a run** as a library tool (the negotiation's whole state written at a named step, loaded and
   probed in seconds). The diagnoses above were made with throw-away scripts of this kind; only the trace and the
   ledger are in the library.
5. **A floating hub for stars** (the star's middle is the net's largest part until the board description names
   one); a branch that ends on a via of its own net; a declared chain order.
6. **The descent cannot move a trunk with its branches.**
7. **Connections that cycle** in the negotiation: what exact object should replace the remembered prices?
8. **The lower bound** (above), and the source of the routability condition the cuts rest on, to be checked against
   the literature.
9. **Keep the router's copper**: `route` draws every unlocked track anew; `complete` keeps what stays legal. Which
   of the two finishes a campaign by default is undecided.
10. **Portability**: the KiCad paths are macOS defaults with environment overrides; the technology folder is chosen
    only by `PCBWEAVE_TECH_DIR`. No end-to-end test of `bench` runs KiCad in the test suite.
11. **Routed layers still refused as a base**: 11 of the 171 above (short pieces, or 2 to 5 places too full). The
    one looked at breaks no rule of the kernel, and the sketch's own drawing of a
    0.5 mm wire comes out up to 0.08 mm short. `route` stops on such a layer and `complete` leaves it alone.

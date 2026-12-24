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
  - the one move (`core/src/moves.rs`) is a local search on a legal board: a few connections out and in again, kept only
    if the board stays legal and its number falls. What was left out goes in by the same step. Until December 2026 passes
    stood in its place: a *descent* (one connection sought again at a time), a *closing* (what was left out tried on the
    board the descent left) and, where that was not whole, a second routing from the least width. "The passes" in these
    notes are those.
- **Wanted and not there:** a lower bound on the cost. Measured on one dense four-layer board: connections each
  routed alone cost about 70% of the finished board, and the difference is wires in each other's way (two-via hops
  under another wire), not cut capacity. A useful bound must count forced crossings (planarity), which a
  cut-capacity Lagrangian does not see. Splitting the connections into small groups that cross and routing each
  group alone explains about a third of the gap. Rules for any bound: check bound <= actual net by net, have a toy
  board where the bound is the optimum, over-estimate capacities and under-estimate demands.

## How to read a result

- **The result depends on an order that means nothing.** The negotiation takes connections by name wherever it needs
  an order, and the one move draws where it looks from the same seed. Over six of them (`--order 1` to `6`, the table below)
  the cost of the same code ranges over 0 to 14% of a board's cheapest, 1.7% in the median (with the passes 1 to 17%, 4.5% in
  the median, and the hard board whole in three of the six). So versions are compared over several seeds, as ranges, and a
  gain of a percent on one order says nothing.
- **Taking a net out and putting it back** measures this same spread, not the net's effect.
- **KiCad is the judge**, on the routed board, beside the designer's own board: errors are counted beyond the
  reference's own, by kind.
- **Never quote the cost of a board that is not complete**, and never compare seconds on a loaded machine: count
  work (searches, trials, rounds).
- **The benchmark is thin.** All of the twenty boards route whole now in every order tried; only `kitspace_f-91w` is hard.
  The twenty were used while the router was built. A harder set, not seen before, is needed.

## The twenty boards (December 2026)

- **The baseline: twenty boards, six orders each, `pcbweave route` as it is by default** (the one move until it ends by
  itself), all 120 judged by KiCad: whole in every order, with no error beyond the designer's board. Track is shorter than
  the designer's in every order on nineteen boards and longer in every order on one (RGBMatrixPanel_CPLD); vias are more in
  every order on one and fewer in every order on thirteen. Summed over the boards (the mean of each one's runs): 15673 mm and
  301 vias, the designers' 19617 mm and 507. (The passes at a54eae0: 16033 mm and 420 vias, and f-91w whole in three of the six.)
- Cost (mm of track + 5 for each via + 1 a mm of track below its class's width) over the six orders:

  | Board | Cost | Spread | Vias |
  |---|---|---|---|
  | kitspace_f-91w | 800 to 915 | 14% | 53 to 61 |
  | MOD-MPU9150_mod-mpu9150 | 184 to 195 | 6% | 4 to 8 |
  | ottawa-badges-2016_ottawa-badge-tagger-2016 | 263 to 277 | 5% | 2 to 5 |
  | uedaino_uedaino | 1413 to 1459 | 3% | 27 to 35 |
  | mavbridge_mavbridge | 478 to 492 | 3% | 17 to 20 |
  | induction-hob_temperature-sender | 621 to 638 | 3% | 18 to 20 |
  | Brushless_ESC_Brushless_ESC | 1138 to 1165 | 2% | 32 to 42 |
  | RGBMatrixPanelCPLD-PhotonBackpack_RGBMatrixPanel_CPLD_negative | 983 to 1006 | 2% | 10 to 15 |
  | data-manager_data-manager | 1147 to 1171 | 2% | 26 to 34 |
  | laptimer58_Chickadee | 746 to 760 | 2% | 22 to 26 |
  | maytal_Maytal | 487 to 494 | 2% | 0 to 2 |
  | kicad-workshop_fancyboard | 429 to 436 | 2% | 2 to 5 |
  | cat-trainer_teensy_base_pcb | 860 to 870 | 1% | 0 to 0 |
  | ATtiny461Breakout_ATTiny461DevBoard | 245 to 248 | 1% | 3 to 5 |
  | TOBS_HybridChargeController | 2093 to 2114 | 1% | 28 to 33 |
  | raspberrypi-3-usb-hub_usb_hub | 752 to 759 | 1% | 0 to 0 |
  | RGBMatrixPanelCPLD-PhotonBackpack_RGBMatrixPanel_CPLD | 1490 to 1504 | 1% | 15 to 20 |
  | NiMH-Charger_NiMH Charger | 768 to 774 | 1% | 0 to 2 |
  | sensorboard_DiffIR | 203 to 204 | 0% | 2 to 2 |
  | ozinverter_ozinverterkicad | 1931 to 1939 | 0% | 0 to 1 |

- An autorouter of the usual kind, on the same bare boards, connects nineteen of twenty as well (it fails f-91w
  too) in 5 to 25 seconds a board. Ours takes 1 to 270 seconds of processor time on a laptop, 21 in the mean, most of it on
  what the first fill leaves to be made better (`--tries 0`, the first fill alone: 2.6 in the mean).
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
- **Tolerances.** The drawing test's slack is not a rounding error: a 1e-6 tolerance makes `settle` loop and add vias. How large
  it may be, see "What copper may do by KiCad's law".
- **Benchmark adapter traps:** a KiCad 5 board's true least width is `trace_min` in its setup, not its narrowest
  class; a pad's solder-mask opening can be wider than the clearance (`--mask`); a slotted pad has board edge inside
  it.
- **A router's track read off its own copper.** Two tracks can touch while their middle lines do not meet (a jog
  between them shorter than they are wide). `replay._chain` joined such lines end to end, and the straight piece
  left the copper, at worst through the gap between two pads: the layer was refused as too full. Now a way steps
  from one core to the nearest point of the next. On 57 routed versions of board1 (171 layers, 15582 wires; not
  public, so not repeatable from here): 420 ways off their copper before, 0 after; layers refused 23 before, 11
  after, none newly.
- **A drawn wire gave way to too little.** It now gives way to the round end of a wider wire, and a push holds for the
  whole of a piece that came too near and for every such piece, not only the first. In 120 runs of the benchmark 33
  changed: their summed cost went from 30983 to 30693, short places that no known cut explains from 4738 to 1374, and
  KiCad finds no new kind of error in any of the 33 (f-91w has `annular_width` errors in two, the board's own via size).
  Connections left out, all on f-91w: 5 before, 5 after.
- **A track ended across an area without tracks.** The drawing took every wire to the middle of its pad, also where such an
  area cuts the pad in two. It now ends on the part it comes to (KiCad counts that as connected). One of 37 boards has
  such pads: whole in 6 of 6 orders, 2 before.
- **A cut may end inside a wall**, which is what the theorem says and the sketch did not ask. A gap between a pad and the
  middle of the board's edge had no name, so a drawing that fell short there made the whole neighbourhood dearer.
  Naming it showed two older faults. A way that joins a wire of its net inside a cut's strip was not charged for the
  cut, since neither part crosses it alone: one connection was offered the same way, too narrow even for it alone, for
  30 rounds. And a place too narrow beside a planted via was refused at any price, though the via can move: with the
  named cuts alone TK44 was no longer whole in order 1, and in that state the connection left out has no way when such
  places are refused and one of cost 99 without a new via when they are priced.
- **What the three bought together** (not measured one by one; the smaller of the newer boards, six orders, nets with a pour routed or left out: 132 runs): whole in 128
  against 113, median costs -0.2% in all, 13% more processor time. f-91w on 60 orders: whole in 52 against 37 (19 became
  whole, 4 stopped being so, why is not looked into), left out 8 against 28, median cost -0.8%, time +3%. The other nineteen boards: whole in
  every order as before, summed median costs +0.26%, time +3% (on more orders the
  two that looked dearest are: MOD-MPU9150, 60 orders, mean +1.5%, not told from chance, median 227 before and 224 after;
  data-manager, 40 orders, mean +0.5%, real); in the 24 of 114 runs
  whose copper changed KiCad says the same as before: nothing beyond the designer's board, nothing open. Not run:
  acez180, amiga2000 and the held-out boards.
- **From the least width up, when a board is not whole**, was a way out for a while: the 12 runs above that still left a
  connection out were whole with it. The price was track below its class's width: 37% to 58% of it on f-91w, 47% to 53%
  on ISM01, 22% on tGB-prog. Such a board mostly looked cheaper (by up to 17%), because mm and vias do not count width; the
  number of the one move does. That closes such boards at their width, so the way out is gone.
- **A pad whose copper is not at its position.** A footprint may shift a pad's copper (KiCad's pad offset), and KiCad joins
  tracks at the middle of the copper. The snapshot wrote the position as the pad's middle, so everything saw the copper of a
  circle, oval, rectangle or rounded rectangle in the wrong place. One of 52 boards has such a part (the loudspeaker of
  laptimer58_Chickadee). Where the designer put it, it never showed. With the part elsewhere 24 of 32 routed boards had a track
  that ended beside the pad or copper too near to it. `at` is the middle of the copper now and a hole that stands off it says
  so: 32 of 32 have no error. The validator refuses a snapshot made before.
- **Tees.** A branch is a whole wire that lies on a wire of its net up to the copper both end on: no new kind of
  wire end. A net class has a tree shape (`free`, `star`, `chain`); free is the default, power classes are stars.

## What copper may do by KiCad's law (December 2026)

Until then the router asked 5 µm more than every clearance, as a guard. What that cost and what it guarded was not known; both
were found by taking it away.

- **It cost every exact fit.** A pad that leaves a wire of the least width exactly its clearance on both sides had no way, in
  any order, with nothing else on the board. No board of the benchmark has such a pad. Of 18 boards not seen before two have, 33
  and 12 of them. On the first (472 connections) 35 to 37 connections stayed open whatever ended the route. As the rules are now
  its first fill alone closes all of them, in three orders of three and in a seventh of the time.
- **It guarded three things that nobody had named.** Without it KiCad found something more on 90 of 146 runs of the benchmark:
  1. *Where KiCad lets nothing pass* (80 runs): copper at another net's solder-mask opening, a track at a keep-out.
  2. *Shapes known only as straight pieces* (8 runs, 6 of them among those 80): KiCad gives a pad of a free shape and the arcs of
     the board's edge so, with the pieces up to its maximum error (5 µm) inside the true shape, and its check measures to the true
     one.
  3. *Rules the router was never told* (4 runs, two boards), in a board's own `.kicad_dru`: item 21 below (read since).

  The last 4 are at a pour and at a logo, which the router does not see.
- **The law was asked of KiCad** (10.0.8), with made-up boards: every kind of pair, at several angles, with gaps round the limit.

  | Between | KiCad lets pass |
  |---|---|
  | copper and copper, a hole or the board's edge; hole and hole; a via and a keep-out | 0.5 µm, its DRC epsilon |
  | a track and a keep-out; copper and another net's mask opening | nothing: no air is an error or not by its rounding, 1 nm never is |

- **So a rule is asked as it is wherever the true shape is known**, and four numbers keep that coherent. The drawing may fall short
  by what KiCad lets pass, less what writing in whole nanometres moves (`check.SLACK`). Where KiCad lets nothing pass the rule asks
  for that much more (`items.STRICT`). What is known only as pieces is taken as much larger as they may be wrong
  (`items.OUTLINE_ERROR`, `items.ARC_MAX_ERROR`). An arc is drawn with its corners outside it by half of the slack at most, because
  two wires that face each other round two points both have such corners (`draw.ARC_SAG`; with 1 µm a third of all drawings fell
  short).
- **A stopgap is left**: the whole edge of a board is kept 5 µm further off, its straight sides too, because a snapshot does not say
  which of its pieces are arcs. A snapshot that gave arcs as arcs would need no `OUTLINE_ERROR`.
- **What it comes to** on the benchmark, against the version with the 5 µm: the 146 runs end whole at the same cost (-0.16% in the
  sum, no board over 1.2% dearer) in the same time. KiCad finds something more on 10 of them: the 4 of rules never told, 2 where
  a board's own via has a ring below that board's minimum, and 4 at a pour or a logo, which the router does not see.

## Where the time goes (December 2026)

Every change here was held to one test: the same copper as the baseline on all twenty boards in six orders, and on a
part-routed board with locked copper. A saving that changes one wire is a change of the router and is judged as one.
What is said of a descent was measured with the passes; the search, the drawing and the setup it is about are the code of today.

- **What was saved without changing a wire.** Choosing via sites (a third of the benchmark's time) took the exact
  distance of every grid point to sort them: the exact one is now asked only where arrays leave a doubt, and places
  certainly too near copper are ruled out in arrays first (setup 6 times less on fourteen boards timed both ways). In
  a descent 97% of the wires drawn had been drawn before from exactly the same inputs: `draw.Drawn` remembers them by
  those inputs. A search prices room only on a way that is cheaper than the one known to the same state.
- **A saving that looked safe and was not**: dropping a way dearer than a whole way already found. A state can be
  reached at two points, so the cheaper way to it can come off the heap later; dropping it lets in another that it
  stood in front of. It met such a case 6 times in 105 thousand steps and changed one run of 120, which a check of a
  few boards had passed. So the way found depends on the bound and on the order of the heap: a better lower bound for
  the search is a change of copper, to be judged over six orders.
- **mypyc on the code as it stands**: 1.1 to 1.5 times on two boards, measured on a busy machine, for storing code
  written by hand for every class. The profile of those boards is flat (no function had a tenth of the time to
  itself), so there is little for it to gain without types.
- **f-91w is now most of the time** (3400 s of 4400 on fourteen boards). Two thirds of its search time goes to
  searches whose way costs hundreds or thousands: the bound is the straight distance, some tens of mm, so once room is
  dear a search visits 15 to 28 thousand states, the whole board, where one among free places visits 700. Of the rest:
  the copper near each via site is found anew in every search (a fifth of the run), vias' sides are never remembered
  by `Drawn`, and a refused trial reads the whole weave back.

- **The negotiation compiled** (`core/`, docs/BOARD_MODEL.md section 8): the same copper on all 120 runs. The twenty
  boards in six orders take 27 minutes of processor time with the core on a laptop, about 270 s an order, where one
  order took the 4807 s above with the Python router on a cloud machine; a hard placement of one board 9069 s against 255 s; f-91w about an hour against one or two minutes.
- **What is left is the setup, which is still Python.** With the core, the setup (the layers' meshes, and where each
  connection may drill) was 664 s of the 1605 s of those 120 runs, and 29 s of 48 s on a part-routed board with locked
  copper, where the descent is 7.5 s and the negotiation under a second. Three savings in it that change no answer:
  marking the grid points too near a place just taken looked at the whole grid for each of the 64 places of each
  connection, and now looks at the points within reach; the grid's points were all sorted by their detour, and now only
  the nearest are, more when they run out; a via's shape on each layer was asked of the whole board's kernel once for
  every net, and is now asked of a board without its parts. The 120 runs: 1605 s to 901 s (setup 664 s to
  214 s); that board 48 s to 31 s.
- **Then the two heaviest parts of the setup went into the core**: where a via may stand (the grid's points by their
  detour, and the kernel's rule for a via, with its arithmetic in its order) and the building of a layer (the mesh, the
  owners of its points, the solid triangles, the sides where wires end). Each gives what Python gives, compared whole
  on the twenty boards and that board: every site and verdict, every field of every layer. The setup of the 120 runs:
  214 s to 100 s; that board 31 s to 23 s (its setup 17 s to 5 s). Python still makes the board's items and hands
  them over, and what is left of that board's time is the descent (7 s), the setup (5 s) and writing the state back
  into Python after each call (3 s).
- **Writing the board back was as dear as the descent.** After every call that may change the board the core wrote
  all of it for Python, which read all of it: on that board 11 of 13 such calls changed nothing, and the writing and
  reading were about 7 s of a run of 16 s (timed on a quiet machine, where the 23 s above is 16 s). The core now
  tells, of each layer, only the fields whose text changed since it last told them: that board 16 s to 11 s, the same
  copper there and on the 120 runs. On the benchmark it is a few percent, less than the clock's own spread between
  two runs of the 120.
- **Where a descent's time goes** (one board of the benchmark, sampled): three fifths in drawing the layers, a
  quarter in the searches. A trial draws every layer it changed whole: each wire's line is remembered by its inputs,
  but the passes that hold every wire off every wall and off the other wires' arcs go over the whole layer again.
  Counted on four boards, 90 to 97% of the lines of a drawing are the lines of the drawing before, and holding them
  off the walls was a third of the drawing. So what a line meets among the walls that stand through the routing
  (pads, tracks that were there, the outline) is now remembered with the line, and planted copper, which comes and
  goes, is asked only about the pieces of a line near it. The descent's time on those boards: 13 to 34% less, with
  the same copper on the 120 runs. Still done whole for every drawing: where the wires stand on each side they
  cross, and the arcs of each wire against the lines of the others.
- **What several cores would save on one board, reckoned before building it.** The trials of a descent were logged
  in their order with the time of each and whether it was kept, on four boards of the benchmark and that board, and
  played again as docs/BOARD_MODEL.md section 6 would run them: the next N at once, up to the first that is kept.
  With nothing counted for copying boards or for what each worker has to work out again, the descent would take
  1.3 to 1.6 times less with 2 cores, 1.7 to 2.4 with 4, 2.1 to 3.3 with 8 (kept: 43 to 166 of 304 to 554 trials).
  On that board the descent is 3 to 4 s of 10 s, so 4 cores save about 1.4 s there at best; on a benchmark board
  routed alone, up to half of its descent. Runs side by side already use every core. Not built.
- **The order of the sides where a wire may end is part of the result.** It is the order in which Python's mesh came
  by its sides. Sorting those sides changed the copper of 7 of the 120 runs, so the core keeps Python's order. What
  the mesh's building did leave to chance (the order of a set of triangles) is now an order of its own, with the same
  copper on all 120.
- **Where a try of the one move spends its time** (sampled on a board of 286 connections, 155 ms a try; one of 64
  connections takes 18): 21% in asking the room of every place again, 33% in drawing every wire again, 8% in checking that
  drawing, 29% in the searches. So about three fifths go over the whole board for a try that touches a few of its wires.
- **What several cores would save on the one move, reckoned before building it**: in 146 runs, up to where each ends by its
  own measure, 6670 of 60065 tries are kept. The next N tried at once, each on its own copy, up to the first that is kept:
  1.9 times fewer rounds with 2, 3.3 with 4, 5.2 with 8, 7.1 with 16, nothing counted for copying. (The descent kept 166 of
  545 on that part-routed board, and eight at once would have saved about 4 s there.)

- **In all**: the twenty boards in one order, old and new side by side on one kind of cloud machine: 6711 s of processor
  time before these savings, 4807 s after (1.4 times; 2.0 times without f-91w). The copper is the same.

## Order and the price of an ideal board (December 2026)

Measured at e2c0bf8. The *ideal* of a connection is its way sought alone on the empty board; its *regret* is how much
dearer its best way gets when every side that the ideals of other nets contest is closed to it.

- **Exact ties in the search are a fifth of the spread.** Nineteen boards, the order fixed, and only which of two
  heap entries of exactly the same cost is taken first reshuffled, six shuffles: the spread of the cost is 0.8% in
  the middle case against 3.7% over six orders, and the medians are the same. Six boards do not change at all; on
  four the shuffles spread as much as the orders; on the two widest (17% and 11%) hardly at all. A defined tie-break would not shrink the
  spread over orders, and nothing says which side of a tie is the good one. The order of a wire's end sides was not
  shuffled. The best of six orders is 1.6% cheaper than the middle one over the nineteen boards.
- **Which connection goes first is not the lever.** Nineteen boards in six seeds and f-91w in thirty, with the
  connections taken by most regret first, least regret first (the control) and shortest ideal first, against the plain
  shuffles. Sums of the nineteen median costs: 17125, 17169, 17133 against 17132. f-91w whole in 6, 6 and 8 of 30
  against 11, connections left out 38, 32 and 25 against 29. The order was used at every step that asks for one, with a
  shuffle inside steps of a factor 1.5; the regret was measured once, on the empty board. An order learned during the
  run was not tried.
- **Between boards, the price of conflict tells what a board will cost beyond its ideal.** The ideals are to be drawn:
  the finished boards (median of six orders) cost 2321 more than the drawn ideals over the twenty, and the five boards
  whose ideals show no conflict end 6 to 42 above theirs. (Those five are through-hole boards: there a wire's other way is the
  other face of the board at no cost, so the charge sees no conflict where there may be one. The price is blind on
  such boards, it does not show that they have none.) The search's own estimate of a way is 9% too long, and measured against
  it the same five seem to end 35 to 129 below. Two ways to charge for conflict, each regret at most 20 mm: every wire of a
  conflict pays, 4253 in all; only the cheapest set of wires that has to give way pays, 1902 in all. Both have a rank
  correlation of 0.95 with the cost beyond the drawn ideal (0.81 beyond the estimate), so the second says how much
  and not only in what order. Crossings that must happen, counted, give 0.68.
- **Within one board it does not tell which placement is better.** 56 turns and flips of one part, on four boards,
  routed in three orders, with the first charge: rank correlation 0.76, 0.46, 0.41, 0.12, where 0.6 on three boards
  was asked beforehand. On the last two boards three orders cannot rank such moves at all (the orders differ as much as
  the moves do). Moves that do much harm are foretold, but the gains are not: the best-foretold move of each board
  promised 13 to 53 and gave from 14 worse to 9 better. The second charge with drawn ideals promises less and ranks
  the same moves no better.
- **Between whole placements of one board it does choose, and counting crossings does it as well.** A rule written
  before any routing: per board, placements from the project's placer and the designer's own, priced (the second charge
  on drawn ideals), routed in six orders, ranked by the median cost. Eighteen boards, 270 placements, 1620 routings (f-91w
  was not in the test, and one board was left out because its placements could not be made in 64 GB). *Wide* sets (8 placements
  over the whole range of the price, with the designer's), 17 boards whose ranking the orders agree on, mean rank
  correlation with the measured cost: price 0.94, drawn ideal alone 0.94, the placer's airwire length 0.91, its airwire
  crossings 0.88. Any measure of length does well there. *Matched* sets (10 placements whose drawn ideals lie within 5%,
  spread over the conflict part: the test), 11 boards: crossings 0.64, price 0.61, airwire length 0.50, drawn ideal
  0.47. The price reached 0.6 on 8 of the 11, and the third of the placements it calls best measured cheaper than the
  third it calls worst, beyond the noise of the orders, on 9 of the 11. It was asked to beat all three others in the
  mean and did not beat the crossings. So: conflict is what tells placements of equal length apart, and the count of
  crossing airwires, which costs nothing, tells it as well as the price, which costs a search for every connection.
  The price's own use is what the count cannot give: millimetres (its slope against the cost beyond the drawn ideal is
  0.5 to 1.2 on most boards). On the five through-hole boards the conflict part is 0 for every placement, as above, and
  they have no matched set.
- **Length with a charge for each crossing ranks placements better than either, on the same results** (looked at
  after the fact, so a lead and not a test). Airwire length + 2 mm for each pair of crossing airwires: 0.72 on the
  matched sets and 0.94 on the wide ones; the charge chosen on ten boards and tried on the eleventh, 0.72, and 2 mm
  chosen every time. It beats the price on 7 of the 11 (mean difference 0.11, its spread over boards 0.21). Both
  parts are the placer's own numbers and need no routing; the placer reports the crossings and does not minimise
  them. Adding the charge to the price gains nothing (0.60 tried the same way).
- **Choosing among placements the placer already made by that charge: cheaper wherever the difference can be
  seen, which is on few boards.** Said before routing: of each board's 32 full placements the best three by length
  and the best three by length + 2 mm a crossing, six orders each, the charged picks to be cheaper on two thirds of
  the boards where the picks differ. They were on 8 of 13: neither that nor its refutation (half or fewer). The count
  could not decide: the two sets differ by 8 to 36% in crossings, but that is 0 to 32 mm of predicted gain, under the
  noise of the orders on most boards. On the five boards where the routed difference is over twice its noise the
  charged picks are cheaper on all five (17 to 45 mm, 2 to 11%). The test that is left is the placer with the charge
  in what it minimises.
- **The placer with that charge in what it minimises: not decided, and the reason is the annealer.** The energy can
  now charge `terms.CROSSING_CHARGE` (2 mm) for each pair of crossing airwires (`crossings` in the recipe; off unless
  asked, and then the placer places as before). The rule was written before routing: 19 boards, seeds 0-15 with and
  without, every legal placement routed in three orders (1,743 routings), a board deciding if the difference of the
  means over seeds is beyond twice its error; cheaper on two thirds of at least five deciding boards. Four decided:
  cheaper on Brushless_ESC (23%), fancyboard (9%) and ottawa-badges (9%), dearer on data-manager (12%). Fewer than
  five, so not decided. What was seen of the mechanism: crossings fall on every board (10 to 62%) and length rises
  1 to 9% on most; the gain foretold from them (0.8 mm a mm of airwire, 2 mm a crossing, fitted on earlier routings)
  has the sign of the measured one on 16 of 19; vias fall on 13; and length + 2 mm a crossing still ranks the
  routed cost among the charged placements (Spearman 0.5 to 0.99 on 18 boards, as among the plain ones), so the count
  is not gamed. Fewer placements end not whole (Brushless_ESC 1 against 4, mavbridge 1 against 5). Why it does not
  decide: at its own objective the annealer's spread over seeds is 5 to 22% of the value, more than the charge moves
  it on 12 boards, and on data-manager the charged run ends 11% *worse at its own objective*. A hotter start was
  the guess (the starting temperature is set from the uphill moves, which the charge makes larger: 25 to 65% hotter)
  and running at the plain temperature did not settle it (better on two boards, far worse on the largest). On the
  large boards the annealed placement is also much longer than the spring start it began from (1,811 to about 2,800
  mm on the 102-part board). The best three of 32 plain placements picked by the same charge route cheaper than the
  mean charged placement on 17 of 19 boards: with this annealer, choosing among seeds gains more than steering one.
  What is open is therefore the annealer, before its objective (next item; that it "loses" from its spring start was
  wrong: that start overlaps, and was never a placement).
- **Why the placer's result moves with its seed: diagnosed, by airwire length alone (nothing routed).** Nineteen
  boards, 32 plain seeds each against 8 of a random start, 8 of a short first reach (2 mm) and 4 of runs with four
  times the moves.
  - *The search forgets its start.* The first temperature is set from moves a quarter of the board long; airwire
    length rises to 1.4 to 5 times the start's within the first eight of 100 steps, and a random start ends where the
    spring start does (within two errors on 18 of 19 boards; worse on data-manager). It is still worth having: the
    start made legal with no search is longer than the search's end on 18 of 19, by up to 57%.
  - *It cools too fast to be repeatable, but slower is not the better buy.* Four times the moves takes the spread to
    0.6 of what it was (median) and shortens the mean on most boards of 24 parts or more. The best of four plain runs
    costs the same and is as good: the long run is beyond two errors better on one board, worse on two.
  - *A short first reach keeps the start*, at no cost: better beyond two errors on 8 boards (5 to 13%), worse on 3
    (4, 10 and 39%, two of them among the largest). Neither start is right for every board, which speaks for trying both.
  - *Parts without a net leave the board.* Off it the penalty is the same everywhere, so they wander (up to 1.3 m), and
    a swap can send a wired part after them. Refusing moves whose centre leaves the ground's map stops it, but on
    eight boards with 16 seeds no board got clearly shorter and one got longer: a fault, not the cause of the spread.
- **A descent in which every wire may push its neighbours recovers 0.4%.** The descent's move lets only a wire with
  vias push. With every wire put in anew pushing whoever is in its way, the pushed put in again, and the remembered
  prices forgotten first (with them 13 moves of 10,601 are kept: the prices forbid the push), 99 of 1,306 moves that
  pushed anyone are kept on the 114 runs and the sum of the median costs falls from 17132 to 17069. So the spread over
  orders is not two wires the wrong way round each other. It does mend single bad runs: the spread of the two widest
  boards falls from 17% to 7% and from 11% to 8%.
- **Why, net by net on seven of those moves**: where regret fell, 158 was promised and 20 came. The first charge takes
  from every wire of a conflict, also from one that already lies at its ideal in the routed board.

## The hard board: kitspace_f-91w

What follows was found with the passes. With the one move it is whole in all six orders (the table above).

- With the passes whole in orders 1, 3 and 4 (cost 947, 924, 887; order 4 with less track and fewer vias than the designer's
  board), 82 of 83 in order 5, 81 in orders 2 and 6. Which connections are left out differs.
- **Six orders say little about it.** Over thirty orders it is whole in 11 at 4ba6391, in 13 at c2e9aea and in 11 at
  e2c0bf8 (connections left out in all: 28, 28, 29). One standard error is about 4 whole boards, so thirty orders can
  show only a large change (about 8).
- **So there is room for all of it at the widths the ladder allows**: each whole board has 1 to 3 connections at
  0.15 mm. An earlier note here called it a real shortage in one pocket (two connections, one slot); the whole boards
  refute that. What fails in the other orders is mostly a width, see the next section.
- An experiment that widened a quarrel to its walls reached 83. Its own finding: a way that pushes a wire out still
  pays for that wire's room, so walls are never pushed at the dear price. That is a base-definition fix to try
  first.
- Measured and still true: nearly all remembered prices sit on places that are no longer too full, and the same
  connections cycle for rounds (the trace shows states met again).

## Prices and widths on the hard board (December 2026)

Ninety orders of `kitspace_f-91w`, and the twenty boards in six. Experiments in throw-away copies of the core; none
of the variants is in the library.

- **Falling prices change nothing where nothing quarrels.** A remembered price that falls (by a step or by half) each
  round its place is not too full: eighteen boards identical in cost, rips and searches in all six orders. On f-91w,
  30 orders: 14, 14 and 9 whole against 11, within the noise.
- **Offering a place again to those who wanted it, when its price falls, is worse**: 7 and 1 of 30 whole, with 1.5 and
  2 times the rips. The former contenders start the quarrel again.
- **With no remembered price at all** f-91w is whole in 61 of 90 against 34 (left out 43 against 93, 1.8 times the
  rounds); the nineteen others lose 0.3% in the sum of median costs.
- **Why, in the main pocket: a width.** Two thirds of what is left out is in one pocket: a chip with pads 0.4 mm apart,
  whose two pad rows leave a channel 0.9 mm wide. `/INT1` at its class's 0.2 mm in that channel shuts out `/SCL` and
  a 1.5 mm stub that have no other way (164 evictions of each other in 29 traced chains). In 180 runs none is whole
  with `/INT1` at 0.2 mm. Without remembered prices more connections are left out when a settling ends, so more are
  narrowed (4 a run in the middle case against 1), `/INT1` among them in 86 of 90 runs against 49. (Of the runs with
  `/INT1` at 0.15 mm, 69% are whole with remembered prices and 71% without: observed, not an intervention.)
- **Shown by intervention** (30 orders): `/INT1` started at 0.15 mm, what is left out in the pocket goes from 19 to 2
  (whole 16 against 11, within the noise); `/SCL` started narrow instead, 8 whole. The other third (display segment
  nets) is not diagnosed, and there no remembered price does something more: with `/INT1` narrow in both, 14 left out
  against 23. Whole runs also have `/MAG_PWR` on a long way through vias in 90 of 95; why is not known.
- **Not tested**: a price that falls to what the dearest contender would pay; the rip memory by itself; why 6 of 29
  traced chains end with everything in (the run had stopped before).
- **The narrowing rule narrows the wrong connection.** Only what is left out is narrowed, and that is the one shut
  out, not the one in its way. The negotiation cannot mend it: a connection's width is not its to change.
- **A rule that narrows whom the left-out connection would push or crowd** (asked with every memory forgotten: asked
  on the board as negotiated, the prices answer "nobody") finds `/INT1` by itself: 57 of 90 whole, left out 41,
  eighteen boards unchanged in every run. It is no better than no remembered prices and costs the same: 5 wires a
  run narrowed along their whole length, up to 17, and one order whole before is not. Narrowing only whom it would
  push: 18 of 30, the pocket back in 8. Not adopted.
- **Where a narrowed wire has to be narrow: at its ends.** 116 wires end below their class's width in the 30
  baseline runs. Made as wide as their class where they lie, 25 break nothing; of the other 91, every place then too
  full and every piece then drawn short is within 2.5 mm of the copper the connection ends on (its pads) for 81, within
  5 mm for 86, and further for 5 (display segment nets and a power net). The shortfalls are small, 0.02 mm in the
  middle case. `/INT1`: all 14 within 5 mm. (By the room of the sides alone it would fit at 97% of its crossings;
  an earlier note here said "0.9 mm of its 8 mm" unmeasured.) Judged piece by piece on the drawn copper two thirds
  of the narrow track cannot be widened, but there every neighbour stands at the least distance, so that says only
  that widening afterwards gains little.
- **Asked again at their class's width on the finished board**, nobody pushed, 30 of those 116 go in legally (25
  of them ground wires), and 117 of the 267 the yield rule leaves narrow.
- **Now in the router** (`route`, `Weave.in_the_way`, `Weave.widen`): whoever is in the way of a connection that is
  left out is narrowed and sought again with it, and at the end every connection that is narrower than it started is
  made wider where it lies, as wide as the board stays legal. f-91w on 90 orders: whole in 53 against 34 (26 orders
  became whole, 7 stopped being so), left out 46 against 93, at worst 3 against 4. The cost: connections below their
  class's width 5 a run against 4 in the median (9 without the widening), narrow track 46 mm a run against 32, and
  5% more searches (800,708 against 772,104). By class: the 0.3 mm nets have 2.5 narrow connections a run against
  3.1, but the supply net is narrow in 22 runs against 5 (4 to 40 mm of it); the 0.2 mm nets have 3.2 against 1.3.
  A connection that ends below its class's width is named so in the notes of `route`. Eighteen boards the same
  track for track in six orders; MOD-MPU9150 on 40 orders: 22 runs the same, 7 cheaper, 11 dearer (8 of them by
  under 1 mm), median 227.3 both, mean 222.8 against 224.0. The reference router and the core draw the same copper
  on nine runs of these two boards where both operations act.
- **A neck, measured and not built**: a wire as wide as its class except within a reach of the pad it ends on (at
  most `finish.widths.NECK_MAX_LENGTH`, which the finishing checks already allow). On the flow above, 90 orders of
  f-91w and 40 of MOD-MPU9150 (the two boards with narrow wires): a wire still narrow, made wide where it lies,
  fails within 1 mm of the copper it ends on in 56% and 63% of the cases, within 2.5 mm in 79% and 78%, within
  5 mm in 97% and 90%. So the mechanism is there. The prize is not: of the narrow track (53 and 31 mm a run) 67%
  and 72% lies within 2.5 mm of a pad of its net already, 95% and 91% within 5 mm, because the wires are short and
  the pads many. A reach of 2.5 mm would give back a third at most, and only for the four wires in five it holds;
  a reach of 5 mm next to nothing. The supply net is no exception (4 mm a run narrow, 60% of it within 2.5 mm of a
  pad of its own; 16 of its 27 narrow wires fail within 2.5 mm). Against that stands a width at every crossing in
  the room sums, the drawing, the checks and the copper, in both routers. Its worth is on a board with long narrow
  wires, and the benchmark has none.

## The one move (December 2026)

What follows the first fill in `pcbweave route` (what it is: `pcbweave/topo/README.md`; the code: `core/src/moves.rs`). It was
found with a prototype on 14 public boards and then run on 19 others; the core's first version made the prototype's copper try
for try on the 13 boards compared. The first comparisons gave it 300 s; how it ends by itself is at the end of this section.

- **The twenty boards, six orders each, 300 s of processor time on one processor.** The passes got the same time over fresh
  orders, the best board kept; the move got one order. The number is mm + 5 a via + 1 a mm of narrow track. All 120 boards
  are whole in both. In the sum the move's cost 2.9% less (asked beforehand: 2%), the median board 2.3%; nineteen boards
  are cheaper and one is not:

  | Board | The passes | The move | Change | Vias, mean |
  |---|---|---|---|---|
  | NiMH-Charger_NiMH Charger | 765 to 766 | 766 to 773 | +0.3% | 1.0 to 0.7 |
  | raspberrypi-3-usb-hub_usb_hub | 760 to 761 | 751 to 756 | -0.8% | 0.0 to 0.0 |
  | maytal_Maytal | 487 to 490 | 483 to 484 | -1.1% | 1.0 to 0.0 |
  | cat-trainer_teensy_base_pcb | 869 to 872 | 859 to 861 | -1.2% | 1.2 to 0.0 |
  | uedaino_uedaino | 1434 to 1461 | 1411 to 1441 | -1.4% | 35.3 to 31.3 |
  | ozinverter_ozinverterkicad | 1960 to 1968 | 1921 to 1930 | -1.8% | 2.8 to 0.0 |
  | sensorboard_DiffIR | 206 to 208 | 203 to 203 | -1.9% | 2.0 to 2.0 |
  | kitspace_f-91w | 871 to 979 | 832 to 1034 | -2.2% | 62.5 to 62.7 |
  | ottawa-badges-2016_ottawa-badge-tagger-2016 | 268 to 269 | 262 to 263 | -2.2% | 2.0 to 2.5 |
  | RGBMatrixPanelCPLD-PhotonBackpack_RGBMatrixPanel_CPLD | 1522 to 1532 | 1484 to 1498 | -2.3% | 21.0 to 17.3 |
  | ATtiny461Breakout_ATTiny461DevBoard | 250 to 252 | 243 to 246 | -2.4% | 2.7 to 3.0 |
  | induction-hob_temperature-sender | 636 to 642 | 615 to 627 | -3.1% | 19.3 to 18.2 |
  | TOBS_HybridChargeController | 2160 to 2176 | 2088 to 2105 | -3.5% | 40.2 to 29.8 |
  | data-manager_data-manager | 1185 to 1213 | 1138 to 1165 | -3.9% | 36.2 to 30.7 |
  | kicad-workshop_fancyboard | 442 to 453 | 429 to 430 | -4.1% | 6.0 to 2.3 |
  | RGBMatrixPanelCPLD-PhotonBackpack_RGBMatrixPanel_CPLD_negative | 1024 to 1035 | 978 to 993 | -4.7% | 20.2 to 11.8 |
  | laptimer58_Chickadee | 778 to 783 | 740 to 745 | -4.8% | 26.8 to 23.2 |
  | Brushless_ESC_Brushless_ESC | 1189 to 1205 | 1131 to 1140 | -5.1% | 47.8 to 34.5 |
  | mavbridge_mavbridge | 500 to 505 | 475 to 478 | -5.2% | 18.3 to 18.5 |
  | MOD-MPU9150_mod-mpu9150 | 201 to 218 | 174 to 184 | -16.1% | 10.7 to 6.5 |

- **Where the gain comes from.** One order of the passes costs 18168 in the sum. All the orders the time allows (2 to 843)
  bring the passes 2.8%, the move from the first of them 5.6%. Track 15823 to 15629 mm, vias 357 to 295. After half the
  time the move is 2.6% ahead on the 118 boards that are whole by then (f-91w is not in two orders: in one its first fill
  alone takes 181 s).
- **Against one run of the passes**, which takes 0.3 to 187 s (3.3 in the middle): after the same time the move's boards are
  1.1% cheaper in the sum, after twice the time 3.5%. It draws level after 0.86 of that time in the middle case; in 41 of
  the 120 runs it needs longer than the passes, 2.3 times as long at most.
- **Where it gains least.** On NiMH the passes end at 765 to 766 in every order, and the move's runs stop between 766 and 773:
  at boards that are one to five nets away from the better one (worked out exactly, see "What ends a run"). Why it gains
  under 1% on usb_hub was not looked into. How many orders the passes had time for does not explain it: they had 700 on
  DiffIR, 400 on ottawa-badges and 190 on fancyboard, where the move gains 1.9, 2.2 and 4.1%.
- **On the hard board the time is short.** `kitspace_f-91w`, order 2: 951 by the passes, 1034 by the move. It was whole after
  264 of the 300 s; a machine that makes 1.7 times the tries in the time ends the same run at 800 (and the passes at 951
  again).
- **KiCad** finds nothing on the 120 boards of a kind that the designer's board and the passes' do not have. On f-91w it
  counts the board's own small vias (55 on the designer's board): 11 beyond those in the sum of six orders, 7 with the passes.
- **13 other boards, two orders each**: 3.1% less in the sum, each board cheaper (0.4 to 11%), and all that was asked for is
  connected. On twelve of them the nets with a copper pour were left out of the job. What KiCad finds open there is all
  theirs: 324 places with the passes, 291 with the move, and on one board (IoT12) more with the move, 8 against 3, because
  its wires shut a pad of the pour in. Neither knows of pours. Other errors beyond the designer's come with both: a logo
  drawn in copper (item 18), and one board's own rule file, which the router does not read.
- **The first two versions did not pass.** Both left a connection of f-91w open in an order the passes close; what came of
  that is below. And the first could lock itself: a gap that a refused try had taught it could be too full on the board that
  stands, and then no board was legal any more. Two of its 146 runs ended 11 and 21% above what they reach without that.
  (Of the runs counted here, four were made with the third version and 142 with the second. The two differ only where the
  first fill leaves something open, which it does in those four. What stands now is a fourth, which shares the work between
  negotiations and other tries differently, see below. It makes the same tries in all 146: the four were compared try for
  try, and in the others nothing is negotiated.)
- **What each definition is worth** (one left out at a time, from an empty board, 33 boards, one run each): a net as the
  pieces that hang together 1.7% in the sum, a way as long as its line pulled tight 1.2%. Remembering the gaps a drawing
  refuted decides whether five boards are whole (38 connections open without it, 2 with it) and is worth 0.2% on the
  others.
- **The length alone does little for the passes**: with only the length changed they come out 0.8% cheaper in the sum of
  the median orders (24 boards, six orders), four boards dearer, and the best of six orders the same. Their descent
  already tries every wire without vias, which mends the same fault from the other side.
- **Where a way may push others, the tight length is dear**: on the first fill of `kitspace_f-91w` 2.6 and 4.4 times the
  states a search and 2.4 times the searches (two orders). So the first fill keeps the old length.
- **What the drawing still refuses, it refuses at the wire's own pad**: on four dense boards 84 to 99% of the short pieces
  are there, because a gap between two coppers is not asked for a wire that starts at one of them (open item 8). It is
  not that a wire ends in the middle of its pad (item 17): another point of the same pad would do for 58 of 2958 of them.
  Remembering "no wire of this width leaves by this side of this pad" cut the refusals and made no board cheaper: they
  cost time, and that fact is too coarse.
- **A finished board can still be bettered one wire at a time.** Of 555 wires on six boards, each taken out alone and put
  back where the search sends it, 120 come back dearer. In 84 the loss is mostly in the wire's own net: a way that ends
  on a wire of its net is measured to the nearest point of the mesh's side and not to where that wire crosses it. In the
  others it is what the way makes its neighbours longer, which the search does not see. Measured to the right point, 85
  come back dearer; but as tried that asks for a drawing before every search, which halves the tries, and the six boards
  came out 2% dearer in the same time (one seed).

### Why a last connection stays out

On `kitspace_f-91w` the first fill leaves something open in 9 of 28 orders, mostly a net of the display, and tries in which
nothing gives way did not always close it (of seven such orders three were not whole after 300 s). What was found:

- **The prices wear out before the room does.** To be crossed, a wire asks 4 mm times the square of how often it was pushed,
  and a way that costs over `COST_MAX` (10000) is no way: 50 pushes of one wire reach it. In two fills 153 of 155 failed
  placements failed in the search for that reason. With the pushes forgotten the same search finds a way over 1 to 8 wires.
- **No ceiling is no cure.** Without it six of seven such orders are whole at once, in 15 to 55 s (54 to 88 s with it, and
  something open). The seventh does not come to rest: 30 rounds, and 11 open where the ceiling leaves 1. Two wires that can
  only cross never end.
- **With the prices at their start again** the negotiation, from the board that stands, makes six of the seven whole in 0.3
  to 43 s. So it is one of the move's tries. There a connection may join any piece of its net: the last one of TK44, which
  had no way between its own two ends, goes in at once. All 12 starts known to leave something open (nine of f-91w, two of
  ISM01, one of TK44) are then whole within 300 s, ten of them 34 s after the fill or sooner. Those that the version before
  closed as well end about as dear or cheaper: 0.1% above it to 4.6% below in seven runs, 0.2% below to 0.3% above in the
  three of the benchmark.
- **It is a chain that is missing.** The smallest case: n wires straight through the first n of n + 1 slots for one wire
  each, and one more that can only take the first, so all have to move on by one. Tries in which nothing gives way do not
  find that for six wires in 600 tries. One negotiation does for 13, and three for 14.
- **Where something can never go in, the negotiations are for nothing**, and a run does not know that it is so. One of them
  can take longer than the first fill did. So after each, kept or not, the other tries look at as many states. Against the
  same runs without negotiations that costs 0.4% on six real boards with one pad walled in (four orders, 100 s, as many open
  in all 24). On 80 small made-up boards without room for everything it was 1.3% at 10 s (366 open in the sum, 365 without),
  and 0.8 and 1.0% in two runs of 30 s (355 open, 359 without). About half of the last is time lost: one board where the
  negotiation closes a connection at once and leaves time for 89 other tries, and the tries that are missing on the others.
  For the rest no cause was found: a first negotiation that closes nothing and is kept looked like one on ten boards, but in
  31 fresh draws of it the board is 8% ahead at once and level after 250 other tries (-0.1% +- 0.7, single ones from 7%
  cheaper to 15% dearer).
  Two other balances were tried, at 10 s. Where the other tries get their work only after a negotiation that came to nothing,
  the small boards end 2.5% dearer, six of 66 by 8 to 36%: one that makes the board a little cheaper and closes nothing is a
  gain, and the next followed at once. Where they also get as much as the first fill took, before the first negotiation, the
  small boards end 0.4% dearer, but of the 12 starts above one stays open and four end 4 to 6% dearer: the negotiation right
  after the fill is the one that closes most.
- **What a negotiation leaves is as much of it as is legal.** It puts all that is wanted in at any price, and what the rules of
  room do not see (a pad that no wire can leave as drawn) lies too near to something until its end. The whole of it was refused
  then, with all that it had found. Now what is not legal comes out, as after the first fill (one step for both:
  `Weave.fill`), and what is out is tried once more where nothing gives way, because of two that come out together each may
  have a way without the other. Where several are wanted at once one goes in again after 14 of 25 negotiations, and of the 9
  that were kept 4 were kept only for that. In the end it brings little: over 13 crowded placements 46 connections stayed
  open and now 44 (three runs one fewer, one run one more), and 24 boards with one pad walled in and 12 that were nearly done
  end as they did.
- **It is not the width.** Ten such starts filled again from the least width are all whole, and end 8% dearer: a board filled
  narrow lies in narrow ways, and the move does not lead it out. Narrowing what a try takes out finds a way more often (6
  times in 1635 tries, 5 in 3841 without: few to tell by) and ended ISM01 2 to 3% dearer; narrowing every wire is no better.

### What ends a run

- **A sweep that brings next to nothing.** A sweep is as many tries as connections may move, and the run is over with the
  first that brings less than 0.1% of what the board's copper costs. While something is open it goes on until a negotiation
  has been refused on the board that stands. Worked out from the logs of 146 runs of 300 s, other rules lie on one curve with
  it (so many tries a connection, so many without a gain, what a doubling of the tries brings): against one run of the passes
  4.3% cheaper for 2.5 times its time, 4.9% for 3.9 times, 5.1% for 5.6 times, 5.6% for all of the 300 s. So the kind of rule
  costs nothing, and this one says how near the end is instead of how long to go on. Under 0.1% what is left is less than
  what chance makes of a board.
- **Against one run of the passes, pair by pair** (the same order, one after the other on one machine): the twenty boards in
  six orders and the thirteen others in two. All 146 are whole in both and not one is dearer. In the sum 5.2% and 4.8%
  cheaper, the median board 4.4 and 4.7%, the least 1.5%; vias 417 to 301 and 370 to 316. The time is 4.2 and 4.1 times as
  long in the sum, 4.7 times in the middle of the twenty's runs, 12.9 at most.
- **Where something can never connect** (six real boards with one pad walled in, as above) the run ends with the first sweep
  that brings under 0.1%: a negotiation has been refused by then each time.
- **A board that comes nearly done is laid anew in part, unless its copper is locked.** Six routed boards with one or four
  nets opened again: all whole, in 4.2 to 8.5 times the time of the passes, and 2.1% cheaper than they came. A fifth of the
  copper of the other nets (10 to 34%) lies over 0.5 mm elsewhere afterwards, 8% over 2 mm; with the passes it was 5 and 1%.
  Every wire that may move is weighed against the board's cost, so what is to stay has to be locked.

The rest was measured on six to twenty boards with 300 processor seconds a run; each idea was written down with its prediction
first.

- **Most runs stop because they are stuck, not because time is over.** Of 27 runs nine gained nothing in their last 200 s
  (12,000 to 46,000 tries); on the others the step from 150 to 300 s brings 0.0 to 0.4%, on `kitspace_f-91w` 4%. So
  faster tries alone give the same boards sooner.
- **The boards runs get stuck at are close to each other.** Twelve starts of 60 s on six boards: 1.1 to 2.8% between the
  best and the worst, the middle one 0.4 to 1.3% above the best. Five starts of 60 s give 0.2% less in the sum than one
  run of 300 s. Which start will be good cannot be told while it runs. So from the same first fill 1% or so is all there
  is to win by any better way out, unless there are boards none of the starts comes near.
- **Good parts of different boards do not fit together**: the best board that can be put together net by net from the
  twelve (worked out exactly) is 0.02 to 0.37% better than the best of them.
- **How far the next cheaper board is** (exactly, from the same twelve): one net away for 3 to 9 of the twelve on the four
  larger boards, by 0.4 to 3 mm; but half of the way to the best takes 5 to 14 nets at once.
- **The fee of a push shuts some of them.** Where a net goes first over what stands (`net_first`), at the full fee it
  pushes nobody at such a board. At a sixteenth of the fee or none, with the pushed pushing on in turn, four of six ends
  of 60 s runs open (one by 1.6% in a single try). Not a rule for the whole run: such tries cost three times as much, and
  used from the start nineteen boards came out 0.5% dearer. Nor for the ends of 300 s runs: 0.06% in the sum, three of
  nineteen boards better.
- **Two whole nets out together, in any order: nothing** (10,006 tries on four stuck boards). The order among the
  connections of two trees is then a guess that is hardly ever right.
- **Vias stand on a raster.** Each via slid to its best place with all else standing: 0.14% in the sum of the twenty
  boards, 0.4 to 0.7% on four dense ones.

### On boards nobody had looked at

The 18 boards of `bench/lists/corpus_held.txt` were kept for one question: does the claim hold that the one move, given as
much processor time as the passes over fresh orders, ends about 3% cheaper and is whole wherever they are? What would count as a
yes was written down before any of them was routed. Two were left out by a rule of the same page (one run of the passes takes over 40
minutes); 16 in three orders each remain. (The version before the margin went.)

- **Not confirmed, by the letter.** On one board, which cannot be whole with the margin, the move left 107 connections open over
  its three orders and the passes 105. On another it was 1 and 3. In all 120 and 120.
- **The rest held, but the gain is smaller than on the benchmark.** The 14 boards that both left whole are 4.0% cheaper in the
  sum, but two large ones carry that. The median board is 1.3% cheaper (1.5 to 3.5% had been foretold), and none is over 1% dearer.
  Where the move ends by itself, against one run of the passes: 2.4% in the sum of the 11 smaller boards, 2.0% the median, for 2.4
  times the time. So on a board that nothing was tuned on, half of what the benchmark says is to be expected.
- **Why half**: what the move can take away is what a board's routing costs beyond its airwires (its cost less the shortest tree
  of straight lines of every net). Of that it takes a fifth: 20% on the benchmark, 18% on the unseen boards, and over 46 boards the gain
  follows it with a rank correlation of 0.92. The unseen boards have less of it, 17% of their cost and not 25%.
- **KiCad** finds nothing beyond the designer's board on 21 of the 48 runs of the move and on 19 of the passes. What it finds is
  always of something the router was never told (item 18 below).

**Once more without the margin** (all 18, three orders, each to its own end; it had been foretold, but these boards had been seen):

- Seventeen came out as whole as was foretold: the board with 33 exact fits has 0 open in each order (35 to 37 before), a large one that
  the passes did not finish has 0 in three orders, in 1.7 to 2.3 hours on the cloud. One keeps the 4 that it had, and one has 1 open in
  one order of three.
- The cost did not move: -0.6% in the sum of 12 boards, each from its own end to its own end, and none more than 0.7% dearer.
- **Foretold wrong: the board with 12 exact fits.** 16 open in two orders, the same ones, after 8.5 and 14 hours; the third order had not ended
  after 16. The margin was not what held them. The openings in the solder mask reach as far beyond that board's pads as its clearance, so a wire that
  leaves a pad of one chip at the clearance touches the neighbour's opening, where KiCad lets nothing pass. With the openings none of the 16 has a way on an
  empty board; without them all have. The designer's own board has at least 199 such errors, where KiCad stops counting. Hours of search cannot
  help there: that a connection has no way on an empty board could be found, and said, in seconds.

These 18 are ordinary boards from now on. The next claim needs new ones.

## Open, in the order it was meant to be done

1. **The degeneration check for tees**: a permanent measurement that a board routed with tees is no worse than
   without, over several orders.
2. **A neck**, when a board with long narrow wires asks for it: a wire is narrow along its whole length, and near the
   pad it ends on would do. Measured on the benchmark: a third of the narrow track at most (the section on prices
   and widths).
3. **A harder public benchmark set.**
4. **A saved state of a run** as a library tool (the negotiation's whole state written at a named step, loaded and
   probed in seconds). The diagnoses above were made with throw-away scripts of this kind; only the trace and the
   ledger are in the library.
5. **A floating hub for stars** (the star's middle is the net's largest part until the board description names
   one); a declared chain order.
6. **A try of the one move costs with the board, not with what it touches** (where its time goes, above), and a sweep has as
   many tries as the board has connections, so a run's time grows about with the square of the board. A try that costs only
   what it touches would be at most 2.6 times faster on the board that was sampled; several at once come on top.
7. **Connections that cycle** in the negotiation: what exact object should replace the remembered prices? On f-91w
   most cycling is the pocket above, a width and not a price. The display segment nets are traced now (the one move,
   above): they push each other until every way costs more than the ceiling, though there is room, and the same prices
   from their start find it. Still open is the object: without a ceiling one such board in seven never comes to rest.
8. **The lower bound** (above). The routability condition was checked against its sources (BOARD_MODEL, law 3):
   cuts too full that are not asked are between a fifth and two thirds of the short places no known cut explains,
   and the difference is wires of the cut's own coppers. To measure next: whether those are wires leaving their own
   copper on a side with no room. The one move meets the same gap from the other side: nearly all that the drawing
   refuses it is at the wire's own pad.
9. **Keep the router's copper**: `route` draws every unlocked track anew; `complete` keeps what stays legal. Which
   of the two finishes a campaign by default is undecided.
10. **Portability**: the KiCad paths are macOS defaults with environment overrides; the technology folder is chosen
    only by `PCBWEAVE_TECH_DIR`. No end-to-end test of `bench` runs KiCad in the test suite.
11. **Routed layers still refused as a base**: 11 of the 171 above were (short pieces, or 2 to 5 places too full), 1 is by the
    rules as they are now. `route` stops on such a layer and `complete` leaves it alone.
    Looked at again on finished boards: of 292 (the passes' and those of the move's first version, on the 146 lines of its
    benchmark) 14 are refused, as many of the one as of the other, for one to nine places 0.004 to 0.11 mm too full, or for
    short pieces. Of the 146 of the version without a margin 6 are: five for one place, one for short pieces.
    In those that were looked at one by one the count pins the end of a wire, in one of two ways. (a) To one side of its
    copper: a wire that in the sketch first winds round its own pad is counted there, and other wires are drawn round it,
    though its end could slide and as drawn it does not run there. (b) Before a whole wall: a track that leaves a pad takes
    half its width in front of all of the side it leaves by (`Sketch._wall_short`), wherever on it that is. Both need item
    17 first. For (b) because the drawing starts at the pad's middle. For (a) it was tried: with every wire's ends cut back
    to the last side of its copper that it runs along, 2 of the 14 read, and 9 others no longer do. There the first piece
    of a wire that was cut back leaves the middle of its pad by another side and passes the next pad 0.005 to 0.1 mm too
    near. Until this is mended the one move does not learn a gap that the board as it stands has too full (`moves.rs`,
    temporary).
12. **Say why a connection is left out.** One that has no way even alone, against only the copper that does not move,
    is enclosed by it: a fault of the board, which no order and no negotiation can mend, and the copper that encloses
    it can be named. One that has a way alone is the router's failure. Today both read "no way found".
13. **The benchmark's scripts know one order a run**: `judge_fetched.sh` judges a board once for each tag, so an array of
    several orders has to be sorted by order first.
14. **`route` does not speak of plane nets**: it leaves the pads of a net that has a plane alone and then says
    "open {}", where KiCad counts them open if their vias were taken off. It should name them.
15. **A redrawn wire starts at the narrowest width it had**: `replay.split` gives a connection the least width of its
    tracks, so one neck-down into a fine pad makes the whole new wire that narrow (on one board the signal track below
    its class's width went from 102 mm to 604 mm). An open connection starts at its class's width and goes down the
    ladder; a redrawn one could too. Read in the code and measured on that board, the change not tried.
16. **`finish.widen` takes a run whole or not at all**; piece by piece gained little (555 mm to 540 mm on that board),
    so 15 comes first.
17. **A wide track leaves the end pad of a fine row by its middle**, where its one neighbour is too near, though it fits by
    the outer corner (`check.leaves` finds that corner and lets the width through; the drawing goes to the middle). On
    ISM01 (pads 0.25 mm wide, 0.5 mm apart) such a track is short by (width - 0.35)/2 whatever is on the board. The same
    question as the pad cut in two: where on its pad may a wire end. The amounts fit this exactly; that the drawn ends
    stand at the middle is read from the code and not checked on the drawings. The change is not tried. On four other
    boards it is rare: another point of the pad would do for 58 of 2958 short pieces.
18. **What a board has and a snapshot does not say.** Drawings on copper, a pad's own clearance and drawn mask openings are in the
    snapshot since December 2026 (KiCad's law on each was asked with made-up boards). Checked by KiCad, errors a run before and
    after: 23 to 39 round the mounting holes of one board, 0; 4 at pads and 3 at openings on another, 0; 1 to 2 at TK44's logo, 0;
    no new kind of error, and nine benchmark boards have any of it, and the six whose copper changed cost +0.04% in the mean. A drawing with a net is a
    connection: on one board the router had laid 315 mm where 70 were wanting. What is still not said: a net that KiCad names
    `unconnected-(...)` and that has two pads (on one board the designer joined them).
19. **By how much a narrow mm is worse** than one of its net's width is chosen (it counts 1 more), not measured.
20. **An obstacle is closed to every net or is copper of one**, and two things are neither: a mask opening drawn over several pads
    should be closed to all nets but theirs (now it closes nothing; without a pad in it, it is closed to all), and a net tie is
    copper of all the nets it joins (now it is left out: on six ties no foreign track fits between the pads). One more kind of
    obstacle, closed to all but some nets, in both engines, would say both.
21. **Of a board's own rule file (`.kicad_dru`) the benchmark reads the distances that hold for the whole board** (`bench/custom.py`):
    to holes, between holes, to the edge, between tracks. A rule for some items only (a pad to a track) is named in job.json and
    not kept. Two boards had more hole errors than KiCad counts (199, 195) and have none; one of them costs 4.6% more for it.

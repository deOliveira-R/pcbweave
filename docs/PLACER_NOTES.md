# Placer notes: what was measured, what is open

These are about the search in the compiled core (`core/src/place/`, asked by `pcbweave/placer/search.py`). The energy and the
stages of the older placer are in [its README](../pcbweave/placer/README.md). Every figure is from December 2026 unless it
says otherwise; "routed" always means by this repository's router, and its number is mm of track + 5 a via + 1 a mm that is
narrower than its net may be.

## The problem as the search poses it

- **Unknowns:** for every free part a place on the grid and one of its turns, or: off the board.
- **Constraint:** legal at every moment. A part only ever goes where nothing is in its way, so there is no penalty for
  overlaps, no weight to raise, and nothing to repair at the end.
- **Objective:** one number in mm: the airwires (each net's least tree, straight lines, times the net's weight), 2 mm for each
  pair of airwires of two nets that cross, the problem's rules (springs, groups, distances), and a large number for a part
  that is off.
- **The move:** some parts come off and go back one after the other. Cold, each goes to its best legal place. Warm, at a
  temperature T in mm, it is drawn from all its legal places with weight exp(-number / T). Neither lists the places: blocks
  of them are bounded and halved (branch and bound); a draw gives every block the largest random noise of its places
  beside its bound, which makes it exact as far as the bounds are.
- **A run** cools from nothing by equal factors over the work it is given, and is cold for the last tenth of it. There is no
  clock in it: problem, seed and work fix the placement on any machine.

## What it gives

- **28 public boards** (the 33 of the benchmark less the five slowest to route; netlist and outline kept, connectors and other
  parts at the edge held still, all else free), the best of 8 runs by its own number against the designer's placement, both
  routed the same way in two orders, checked by KiCad: 25 are whole and as clean as the designer's board. On those 25 the routed
  number is 37% lower in the median (from 62% lower to 17% higher), track 9.8 m against 16.9 m, vias 246 against 278. **A
  netlist does not say why a designer put a part where it stands** (heat, noise, a hand that has to reach it): what the
  figure says is that the search finds short boards.
- **Two real four-layer boards** (121 and 101 parts, with weights, groups and distances), 4 runs each, routed: 20% and 12% lower
  than the older placer's, every run of the search under every run of the older one, nothing open. These runs took 1.4 and
  2.1 times the older placer's processor time. With a third of the work, so in less than its time, they end 0.3 to 1.7 points
  worse by the older placer's own energy; those are not routed yet.
- **Speed alone does not do it:** given ten times its moves the older placer still ended 29 and 37% over the search, by the
  number, on two public boards of middle size.
- **Warm against cold** with the same work (which takes 1.19 times the processor time), on the 22 public boards its temperatures
  were not chosen on: a single run ends 1.4% lower in the mean (routed 2.6%), the best of 8 routed 1.1%. A gain, and a small one:
  what makes the search good is the move.

## What the number is worth

- Track follows the airwires: 0.975 mm of it a mm of airwire on designers' placements, 0.973 on the search's.
- Vias do not follow the crossings: 10.7 a board against 10.0, while the crossings fell to a half or a third. Fitted board by board, a
  crossing is worth about 1.1 mm on two layers and 0.4 to 0.6 mm on three. Its price of 2 mm is more than that and costs next to
  nothing: against a price of 0 it gave 3.4% on one of the two real boards and nothing on the other.
- Between good placements of ONE board the routed number less the airwires scatters by 3.4%, and nothing made of straight lines
  was found that says which way.

## Tried, and out

- **Only a few parts at a time**, or only that and bodies: each scale was the best on some board and useless on another; all three
  with equal work were the best, or within a point of it, on 7 of 8 boards.
- **A layer for every airwire** in the number, with 5 mm a via and no price for a crossing: it says how many vias a board takes
  (correlation 0.95 over the boards) and nothing about which of a board's placements routes cheaper.
- **"The search finds what the number does not see"** as the reason why routed gains are smaller than the number's: refuted.
  Track is worth the same a mm of airwire on both; it is the crossings that are worth less than they are charged.

## The constants of a run, and where they come from

- The first temperature, a third of what a free part carries in the first placement, was chosen on six boards. (Seen afterwards, on
  the 8 boards whose runs end far apart, and not tested on new runs yet: a run decides where it will end between about a half and
  a fifth of it, and what comes later polishes.)
- The last one is half a step of the grid: a part held by one airwire then takes a step against it one time in seven.
- How much of the crossings in a block of places is not certain (`seat.rs`) is a guess that makes a search three times faster
  than counting on nothing, and is off by 0.03 to 0.08 mm a place in the mean. On boards made to be tangled it hides the best place on 3
  of 8. A bound from the geometry of the crossing alone, without a guess, is being judged.

## Open

- What a run's length should be, and whether several short ones or one long one is the better use of it.
- Moves judged by the router's own number: parts and their wires out and back together.
- Prices, reserved places and rooms are not in the core yet: a problem with them is refused, and the zone-by-zone placer
  (`pcbweave/placement/`) stays with the older stages until they are.

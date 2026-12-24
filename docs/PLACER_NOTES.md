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
  that is off and for each mm² of it.
- **The move:** some parts come off and go back one after the other. Cold, each goes to its best legal place. Warm, at a
  temperature T in mm, it is drawn from all its legal places with weight exp(-number / T). Neither lists the places: blocks
  of them are bounded and halved (branch and bound); a draw gives every block the largest random noise of its places
  beside its bound. How exact both are: below.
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
  2.1 times the older placer's processor time. With a third of the work it is better in less time: 18% and 14% lower, routed the
  same way, in 0.4 and 0.7 times its time, again every run under every one of the older placer's.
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

## Which of several runs to take

The least number is a guess at the least wiring. Taking of eight runs' placements the one that *routes* best (`[route]` in a
study), and judging the choice in an order of the connections it had not seen, costs 1.45% less than taking the one with the
least airwires and crossings (26 public boards with nothing left open: lower on 11, the same choice on 10, higher on 3 by at most
0.9%; 8 to 10% lower on three boards whose runs all lie within 6% of each other). Routing only the best three gives 0.5%.
Going on from there by small moves, each judged by routing, gives about as much again on other boards, for hundreds of routings.

## How long a run, and how many

Measured with 1568 runs of the 28 public boards, in work counted, against the best placement known of each (a *run*: about a
second of processor a free part, at least ten):

- One run ends 4.3% over the best known, one of 3.2 times the work 2.3%, the best of 3.2 runs 1.9%, the best of eight 0.9%.
  **So: several independent runs of one run's length, and the best of them**; they need nothing from each other.
- The ends of a board come in families. Slowness removes the far ones (on one board, ends more than a third over the best: 9 of
  24 runs with a third of the work, 6 of 24 with one run's, none of 8 with 3.2 times that) and does not choose between near
  ones; only another run does. A run decides over its whole first half: what it costs at 30% of its work correlates with what it
  ends at by 0.57, at half of it by 0.78. A race that stops the worst runs early gains 0.3 points: not worth having.

- **One run** (`search = 1` in a recipe) is 1.6e7 of counted work for each pad on a net that a free part has, the middle of what
  these runs took (half of them 1.0e7 to 2.2e7), so it lasts 0.3 to 1.6 s a free part. On the two real boards that is
  1.4 times the long runs above and 4 times the short ones. No unit fits all boards: what a run needs is tries a free part
  (between boards that goes with what a run loses by a correlation of -0.54, the work a pad hardly), and a try on a board
  whose nets have many pads costs fifty times one on a board of small nets. Those boards lose most (7 to 10% at 120 to 440
  tries a part).

## How exact a search for a place is

Parts were taken one at a time off 15 boards (13 public ones and the two real ones), 326 cold and 326 warm; every legal place of
each was priced and held against what the search found:

- **Lengths alone are bounded exactly**, and so are crossings as long as no least tree changes inside a block of places: a crossing at
  the middle of a block holds all over it if each of its four areas (which end lies on which side) is larger than it can change on
  the way to the block's edge. Of the blocks round the best places of 54 of these parts, 239 kept their trees: none counted a
  crossing or a length that the best place does not have. Of 85 where a tree changes 11 did, and in 3 the whole bound then
  lay over what the best place costs.
- So the best place is missed for 2% of the parts (by 0.03 mm in the mean of all, 3.5 mm at worst), and warm draws are right to
  0.07 of the temperature, which is the scatter of the 200 draws they were judged by. On small boards made to be as tangled
  as can be: 4 of 24.
- A guess stood there before (six numbers: how much of the crossings counted in the middle is certain): 7% missed, 13 of 24 on
  the tangled ones. A missed place spoils one try, so this alone shows in no placement's number.
- What came with the new bounds does: a block's places are worked out only when the block comes up. 28 boards, 64 runs each way with
  the same count of instructions: 0.6% lower in the mean (standard error 0.2; 0.4% if the processor time is made equal too, of
  which it takes 1.1 times as much), lower on 23 boards, worse on none. Most on the boards with much free ground, where a
  try got cheapest (1.0% on the nine of them, 0.4% on the nine where it got dearest).
- A bound that also holds where trees change is known: in the insertion of a point into a least tree every link the algorithm
  compares changes by no more than the point moves, so an edge stays wherever its margin is larger than that. It would win back
  those 2% of the tries. Not built.

## A board that is nearly full

- What a part costs while it is off has to grow with its size. Its airwires cost nothing then, so when every part that was off
  cost the same, the cheapest board without one of its parts was the one without the part of most wires, as a rule the
  largest. On one zone of a real board (18 parts that fill three quarters of it) every run ended so: some 40 tries a run seated the
  large part and left one small one out instead, dearer by 110 to 220 mm in the middle case, and none of them stood.
- By size too: that zone is whole in 14 of 16 runs of a third of a run's length and in all 16 of one run's; a synthetic one
  that is filled to four fifths in 15 of 24 very short runs (1 of 24 before), and in all 24 of three times as much. So what
  is left is a matter of tries, not of a kind of try that is missing. Where a part is out, it is a small one, and it is named.
- 28 of 31 boards come out the same part for part, and on the one of the other three whose runs end far apart as many runs
  find its best placement as before (78 of 128 against 81).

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

## Open

- **A courtyard may reach up to one cell of the grid into a keep-out, the edge margin or a fixed part's courtyard**, because that
  ground is read by cells whose middle is covered (`placer/ground.py`). Seen while height limits were still read that way: 0.14 and
  0.16 mm at a grid of 0.25. Height limits are measured by their true shapes since then, and no placed part reaches in. The other
  ground is left as it is: to measure it exactly would move every board.
- Under a lid the older stages take up to four times as long: a part that is too tall looks further for a free place, up to ten
  times as many questions, each as cheap as before.
- Moves judged by the router's own number: parts and their wires out and back together.
- Prices, reserved places and rooms are not in the core yet: a problem with them is refused, and the zone-by-zone placer
  (`pcbweave/placement/`) stays with the older stages until they are.

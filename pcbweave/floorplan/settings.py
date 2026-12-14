"""The floor plan's own tunable numbers, each with its origin. Every board value (target fill, edge margin, net
weights, separation ranges) comes from board.toml, and every technology value from the technology file: none is here.
"""

# the longest a zone's bounding box may be against its width. A strip puts its island's parts in a row: every net
# inside the island runs along it and its parts have no room to turn. Measured on the first board: its hand zones
# (the fixture's), placed and routed, run from 1.4 to 3.5 (the LED driver's column,
# 4.8 x 16.7 mm); the flow's floor plan that routed worse gave its supply a 70.8 x 12.5 mm strip (5.7), and the search
# without this rule gave 39.3 x 3.8 and 43.8 x 5.3 mm strips. The estimated length of the strip's own nets is no worse
# than elsewhere (mean error +3.7 mm on the 5.7 strip), so the objective cannot see this: it is a rule on the zone
MAX_ZONE_ASPECT = 3.5

# score weights (all "chosen, to be tuned by campaigns"). The wire term is in mm of estimated
# bundle length (half-perimeter of each net's ends, times the net's weight); the others are scaled to it.
# SPREAD: the share of a zone's extent (its bounding box's sides) that a net's pins in it cover, against points spread
# uniformly ((k - 1) / (k + 1), search.pin_spread): connected parts stay closer than uniform. Measured on
# the two placed versions of the first board (its hand placement in its hand zones, the
# fixture's, and the flow's placement in its own floor plan): the mean error of each net's estimated half-perimeter
# against the placed one is 5.3 and 5.1 mm at 0.25, 5.2 and 4.9 from 0.3 to 0.35, 5.3 and 5.5 at 0.5, 6.1 and 7.1 at
# 0.75, 7.5 and 9.7 at 1.0; every value from 0.25 to 1.0 ranks the two plans as the placed boards do. (An island does
# spread over its zone: the hand plan's parts cover a median 0.93 x 0.94 of their zone's sides; the flow's 0.60 x
# 0.71, its zones at fill under 0.25 the least.)
SPREAD = 0.35
# SEPARATION_WEIGHT: per mm that a dirty and a fragile zone come closer than their [[separation]] range
SEPARATION_WEIGHT = 10.0
# OVERFLOW_WEIGHT: per mm2 of demand above a zone's target fill. Used only when no arrangement fits (the best effort
# that is then reported as infeasible): large, so that any fitting share of area beats any shorter wiring
OVERFLOW_WEIGHT = 1000.0

# the places a cut line takes between its first and its last allowed position, evenly spaced in the room they give
# the first side (so 2 is the two ends alone; the line that shares the slack by need is one more). Measured
# on the first board: with 2 the search's best plan scores 1801 and puts the MCU's measurement
# island 20 mm from the MCU, since the one line that kept it beside the MCU lay between the ends (an earlier
# plan, outside this space, scored 1725); 3 gives 1707, proven optimal in 165 000 nodes; 4 and 5 give 1698 and
# 1700 and run out of NODE_BUDGET unproven. So 3: the most the budget proves, and the rest is below what the score
# resolves
CUT_LINES = 3

# the most search nodes one run may visit (chosen: about a minute of search; the boards so far need far fewer). When
# it is reached, the best arrangement found so far is returned and the result says it is not proven optimal
NODE_BUDGET = 400_000

# mm2: two areas closer than this are the same (chosen: far below one raster cell, 0.01 mm2: only float noise)
AREA_EPS = 1e-9


# zones.json storage (docs/CONTRACTS.md: areas to 0.01 mm2, fills to 4 decimals, as the fixtures store them)
AREA_DECIMALS = 2
FILL_DECIMALS = 4
# mm: coordinates of the score breakdown (the snapshot's 6 decimals would only show float noise)
SCORE_DECIMALS = 3

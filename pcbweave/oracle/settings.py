"""Every tunable number of the oracle, in one place, each with where it comes from.

The oracle (README.md beside this file) is a global router: it routes every net on a coarse grid, lets nets compete
for the room on the board, and raises the price of over-full places until the nets spread out or it gives up. The
numbers below set the grid, what a via costs, and how fast the prices rise.
"""
import math

from .. import snapshot as S
from ..geometry import raster

# ---- the grid

# mm: side of a grid cell. The congestion grid (0.5 mm), the same one the geometry kernel's capacity and RUDY use,
# so the oracle's prices.json lines up with theirs.
CELL = raster.CELL
# Points per cell side where the oracle asks the geometry kernel whether a via fits (3 x 3 = 9 points, 0.17 mm apart
# on a 0.5 mm cell: closer than one clearance, so a via that fits somewhere in the cell is very rarely missed). Chosen,
# to be tuned.
VIA_SAMPLES = 3
# The rule set of the geometry kernel the oracle asks: "plan" keeps tracks and vias out of the router's edge strip and
# plain vias out of pads and paste, as the real router and our own steps must (geometry/items.py, Rules).
RULE_SET = "plan"
# Points per cell along a track's centre line when marking the cells its copper runs through: two per cell, so a
# straight line never skips a cell it crosses by more than a corner. Chosen (geometry: half a cell step).
TRACK_POINTS_PER_CELL = 2
# How far beyond a copper item's reach (track width + clearance) a free point still counts as touching it, in fine
# samples' half-diagonals: two, so the first free sample row next to the copper is always included whichever way the
# sample grid falls. Chosen (geometry of the sample grid).
EXIT_SLACK_SAMPLES = 2

# ---- what fits (geometry, not choices)

# One via of a pair of via sites closer than the two vias' copper plus clearance: only one of the two may hold a via
# of another net (two would short). Geometry.
VIAS_PER_CONFLICT = 1.0
# A connection the oracle cannot route at all (its pad has no place on the routable board, or a layer restriction
# leaves it no path) counts as this many whole tracks of the net's class that find no room: all of its demand is
# unmet. Geometry: one connection is one track.
UNREACHED_TRACKS = 1.0

# ---- costs (in mm of track: a route's cost is its length plus these)

# mm of track one via costs, times its type's relative_cost from the technology. Chosen, to be tuned: a via is worth a
# short detour (2 mm) but not a long one, as a detailed router weighs it.
VIA_COST_MM = 2.0
# Length of a diagonal step, in cells (geometry: the grid is walked in 8 directions).
DIAGONAL = math.sqrt(2.0)

# ---- negotiation (PathFinder: L. McMurchie and C. Ebeling, "PathFinder: a negotiation-based performance-driven router
# for FPGAs", FPGA 1995). A place's cost factor is (1 + history) x (1 + present factor x shortfall).

# The present factor in the first round, and how much it grows each round (the paper's schedule: start low so nets
# first go where they like, then make sharing ever dearer). Chosen within the ranges the paper and VPR use.
PRESENT_FACTOR_START = 0.5
PRESENT_FACTOR_GROWTH = 1.5
# What one track of overflow adds to a limit's history price each round (the paper's h_n increment; VPR's default
# acc_fac is 1). The history is the lasting price: the Lagrange multiplier of the limit.
HISTORY_FACTOR = 1.0
# The most negotiation rounds. Chosen with the time budget: the target is the oracle under 60 s on the
# first board.
MAX_ITERATIONS = 30
# tracks: overflow at or below this is zero (floating-point noise of summed fractional demands).
OVERFLOW_EPS = 1e-9

# ---- output

# Digits kept in oracle.json and prices.json numbers: the snapshot's (1 nm in mm; tracks to the same resolution).
DECIMALS = S.DECIMALS

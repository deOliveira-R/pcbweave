"""Placement and its congestion loop: parts placed island by island with the placer's annealer, keeping reserved via
sites clear and paying congestion prices, then placed again where the congestion estimate finds cells over-full.

- problem: a snapshot and its decision files (zones, access, pre-routes, prices) as a placer problem
- congestion: the loop: place, measure RUDY demand against routing capacity, raise the prices of over-full cells,
  place again (at most a few passes)
- search: exhaustive searches the annealer is not good at: the order of a row, the four turns of key parts
- check: reserved access sites that a placed courtyard covers (the `reserved_sites_covered` metric)

The placer itself is pcbweave.placer (pure Python, standard library only).
"""

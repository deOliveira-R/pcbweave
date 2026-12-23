"""The geometry kernel: what every planner and check asks of a board's shapes, read from a snapshot and its
technology only (docs/CONTRACTS.md sections 3 and 4).

- kernel.Kernel: is a via of type T, or a track of width w, legal here for net N? (clearances per layer against pads
  of every shape, tracks, vias, holes, keep-outs, the edge and cut-outs; a spatial index keeps queries fast)
- sites: candidate via sites around a pad or in a region, on a named grid step
- raster.Grid and the rasters built on it: connectivity with walls (can net N still get from A to B on a layer?) and
  routing capacity per cell and layer
- rudy: wiring demand per cell from the nets' bounding boxes (RUDY), for a snapshot or a candidate placement, and
  the prices.json it feeds
"""
from .items import Board, Rules, pad_clearances
from .kernel import DRC_EPSILON, GEOM_EPS, Kernel, Verdict, Violation

__all__ = ["Board", "Rules", "Kernel", "Verdict", "Violation", "DRC_EPSILON", "GEOM_EPS", "pad_clearances"]

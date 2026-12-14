# Pre-routes from intents

The step after placement, before the second escape pass and plane access. A board's `board.toml` says *what* must be laid before the router runs ("the raw 12 V
from the connector through these capacitors to the rectifier, 0.8 mm, upper face"). This package works out *where*,
from the placed parts, so nobody types a copper coordinate and a moved part takes its copper along on the next run.

```
pcbweave preroute SNAPSHOT.json BOARD.toml -o preroutes.json [--pinmap pinmap.json] \
    [--placement placement.json] [--access access.json] [--access-out access.json] [--only ROUTE_ID ...]
```

The snapshot is planned with the pin map and placement given (`pcbweave.snapshot.planned`), so intents name the pads
that carry their nets on the board as the escape plan left it; the other owners' access sites are laid as copper.

It prints one line per intent (`ok`, `failed` with the reason, or `elsewhere` for the escape planner's escapes), judges every
item it made against the whole board, runs the two checks below on the result, and exits non-zero when an intent
failed, an item is illegal or a check fails. When it derives via sites (`via_in_pad`, `vias_beside`) it needs an
access.json to write them to (`--access` or `--access-out`); without one it writes nothing and exits 2, since
preroutes.json alone would hold tracks whose vias are missing.

## How each intent becomes copper

- **path, pair, link**: a small maze search per net (`search.py`): a 0.05 mm grid, moves in 8 directions (45-degree
  runs), a via at each layer change, every move kept legal by the geometry kernel's clearance field. It ends inside
  the end pad (or in a via site of the escape planner or plane access that serves it) and runs straight to the pad's centre. A path
  through several pads goes on from each pad it reaches (or, reached at a site's via, from that via).
  A pair lays its first net, then the second with a cost that keeps it at the pair's spacing beside the first.
  A link ends with a straight leg `approach` mm long into the second pad.
- **stub**: a straight track out of the pad, pointing away from the body's centre (the middle of the pads) along
  the part's own axis. Stubs, links and vias work on one face: a pad with a hole is refused.
- **via_in_pad**: a via at the pad's centre (an access site, owner `preroute`).
- **vias_beside**: a row of vias on the free side of the pads, one via plus one clearance apart. Each via is an
  access site whose stub is its leg to the pad; the track joining the row goes in preroutes.json.
- **keepout_under**, **copper_area**, **pour**: areas from the courtyards, the pads' box, the board outline.

Copper is laid in board.toml's order, each intent seeing the earlier ones as obstacles. **Keeping exits:** after
each path, pair or link, the cut check looks at the pads near the new copper. If the new copper walls one in, the
intent is searched again with a price on passing near that pad (up to `PROTECT_ROUNDS` times); if it still walls a
pad in, the intent fails and its copper is not laid. On board1
this kept two MCU pins free that the first attempt walled in (one of them is also walled in by the hand-typed
pre-routes on the board the router was given).

## The two checks it owns (`pcbweave/checks/`)

- **locked_ends**: every locked track end lands on its own net's copper. Errors: an end on another net's pad (a
  short left by a moved part), an end touching nothing (unless a `stub` intent says so).
- **cut**: no pad is walled in by locked copper: with all locked copper as walls, each pad's free area on its layer
  holds a place for a via, a via or through-hole pad of its net, or every pad of its net. The area is looked at in a
  2 mm window first and the window grows until the area is closed or the whole board is covered, so an enclosure of
  any size is found. Another pad of the net in the same area is not a way out on its own.

On the recorded router input of board1, `cut` names two of the three nets the router failed in every run.

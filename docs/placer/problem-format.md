# Problem file format (`pcbweave-placer/1`)

A JSON object. Lengths in mm, the board's coordinates (KiCad: x right, y down). Faces: `"F"` (the lower face in
KiCad's view, "front") and `"B"`.

```jsonc
{
  "schema": "pcbweave-placer/1",
  "name": "my board",
  "grid": 0.25,               // positions snap to this grid
  "gap": 0.6,                 // routing room between courtyards
  "outline": [[x, y], ...],   // closed polygon (arcs flattened)
  "obstacles": {              // what free parts may not cover, per face
    "F": {"circles": [[x, y, r]], "rects": [[x0, y0, x1, y1]], "capsules": [[x0, y0, x1, y1, r]]},
    "B": {...}
  },
  "height_limits": [          // optional: areas where parts may not be tall (see below); shapes as an obstacle's
    {"face": "B", "limit": 2.5, "rects": [[x0, y0, x1, y1]], "circles": [], "capsules": []}
  ],
  "parts": {
    "U1": {
      "side": "F", "x": 10.0, "y": -5.0, "rot": 90,   // the reference placement (footprint origin, degrees)
      "fixed": false,          // fixed parts never move; they are obstacles for the others
      "both_faces": false,     // occupies both faces (through-hole pins, exposed-pad vias)
      "edge_margin": 1.0,      // courtyard to board edge
      "height": 1.6,           // above the part's own face; every free part needs it once there are height_limits
      "height_other_face": 0.8,   // optional (0): what stands proud of the board on the other face (pins, a snap)
      "groups": {"island": "mcu", "islet": "core"},    // a label per level ('' or missing = none)
      "pad_numbers": ["1", "2", ...],
      "pad_nets": ["3V3", null, ...],                  // null = unconnected
      "geom": {                // relative to the footprint origin, at each rotation it may take (all four, or
                               // fewer: the annealer, the spring guess and legalisation turn it only to these;
                               // its "rot" must be one of them)
        "0":   {"box": [x0, y0, x1, y1], "pads": [[dx, dy], ...],
                "copper_other_face": [x0, y0, x1, y1],   // optional: free two-faced parts
                "reserved": {"F": [[dx, dy, r]], "B": []},   // optional: sites the part carries (see below)
                "reserved_boxes": {"F": [[dx0, dy0, dx1, dy1]], "B": []},   // optional: areas it carries
                "room": [dx0, dy0, dx1, dy1]},           // optional: board it needs beyond its courtyard (see below)
        "90":  {...}, "180": {...}, "270": {...}
      }
    }
  },
  "nets": {"3V3": [["U1", 0], ["C1", 1]]},    // [part, pad index]
  "plane_nets": ["GND"],                       // routed as a plane: no airwire
  "reserved": {                                // optional: sites no courtyard may cover, per face
    "F": [[x, y, r], [x, y, r, "U1"]],         // a disc; with a part: the part it serves, which may cover it
    "B": [...]
  },
  "room": {"outline": [[x, y], ...], "margin": 0.3},   // optional: where the board ends, for the parts' `room`
  "prices": {                                  // optional: congestion prices, cost per mm^2 of courtyard
    "origin": [x0, y0], "cell": 0.5, "shape": [rows, columns],
    "F": [[...columns...], ...rows...],        // per face; a face left out has no prices
    "B": [...],
    "wires": [...]                             // optional: extra cost per mm of wire (see below)
  },
  "springs": [["C1", 1, "U1", 6]],             // hold C1's pad 1 at U1's pad 6
  "rules": {
    "spring_weight": 2.0,                      // per mm of spring
    "group_levels": ["island", "islet"],       // coarse to fine; the first is the default level
    "net_weights": [{"touching": ["J1"], "factor": 4.0}],   // nets on any of these parts weigh x factor
    "pad_groups": [["J1", 2, "power"]],        // a fixed pad that belongs to a group (bands, island springs)
    "separation": [                            // dirty parts keep `range` from fragile ones (courtyard to courtyard)
      {"level": "islet", "dirty": "surge", "fragile_level": "island", "fragile": ["can", "mcu"], "range": 18.0}
    ],
    "price_weight": 1.0,                       // energy per (price x mm^2) under a courtyard (with `prices`)
    "wire_price_weight": 1.0                   // energy per (price x mm) of expected wire (with `prices.wires`)
  }
}
```

`pcbweave.placer.problem.validate` checks the structure and fills defaults (empty obstacle lists, rules).
`pcbweave placer check problem.json` reports what the rules select.

Fixed parts are anchors: a free part may not cover a fixed part's courtyard (grown by `gap`) on the faces the fixed
part occupies. For a free two-faced part, only `copper_other_face` counts on the other face, and it only has to stay
outside fixed parts' courtyards (no gap).

## Height limits by area (`height_limits`, optional)

A lid, a rib or a second board leaves less room over some of the board than over the rest. Each entry is an area of one
face, made of the shapes that an obstacle is made of, and the `limit` in mm that a part may reach up to there: a part exactly
as tall as the limit may stand in it.

- For a part that is taller the area is forbidden ground: its courtyard may not cover it. For every other part it is not
  there. `gap` is not added round it: what is next to the area is not in it.
- Areas may overlap; the lowest limit a courtyard touches rules, since each area is judged by itself. A `limit` of 0 lets no
  part in that has a height on that face.
- Each face is judged by what the part has there: its `height` on its own face, its `height_other_face` on the other, both over the
  whole courtyard. So an area on B also keeps out a part on F whose pins stand further out of B than its limit.
- Once there is an area, a free part without a `height` is an error: a height that is not known would be read as fitting. Fixed parts
  stay where they are and are not judged.

It is a legality rule like the keep-outs, but measured exactly and not by grid cells (by which a courtyard may reach up to one
cell into a keep-out): what is under the lid by a tenth of a mm does not fit. It holds for the stages, the legalisation and
the compiled search alike, and for the measure of what fits a zone (`pcbweave.placement.fit`). The fill that `check` prints and
the floor plan do not know the limits. `python -m pcbweave.placer check` names the parts that are too tall for some area.

## Room on the board (`room`, optional)

A part may need board beyond its courtyard that other parts are free to share: the depth its pin row takes to fan out
to vias, for example. A neighbouring part does not close that room (tracks pass between its pads and on the other
layers), but the board's edge does, on every layer. `geom[rot].room` is that area as one box relative to the part's
origin, at each rotation. It must lie inside the problem's `room.outline`, at least `room.margin` (copper to edge)
from its lines. That outline is the board's own even when the problem's `outline` is a smaller window: a window's
line is no wall.

Room is a legality rule: the area of the box beyond the room outline (mm², on the grid) joins the forbidden ground. Keep-outs,
fixed parts and other parts' courtyards do not count against it.

## Reserved sites (`reserved`, optional)

A reserved site is a disc of board, on one face, that no courtyard may cover: for example a via site kept free for a
pin's escape before the parts round it are placed. Its radius is what the site needs: the via's pad radius plus its
clearance. A site belongs to one face (a via that reaches both outer layers is listed under both).

Reservations are a legality rule, like the keep-outs, not a preference: the courtyard area over reserved discs (mm²,
exact) joins the overlap and the forbidden ground under the rising weight `lam`. A part that covers a site is
illegal, legalisation moves it, and `score` reports the covered area as `reserved`.

Two kinds:
- **On the board**, `reserved[face]`: `[x, y, r]` stays where it is. `[x, y, r, part]` names the part the site
  serves: that part's own courtyard may cover it (a via site close to its pins), every other part's may not.
- **Carried by a part**, `geom[rot].reserved[face]`: `[dx, dy, r]` relative to the part's origin at each rotation,
  like its pads. The discs move and turn with the part and never count against the part itself. When the part moves,
  every part it brings its discs under becomes illegal, and so does the part.
- **Boxes carried by a part**, `geom[rot].reserved_boxes[face]`: `[dx0, dy0, dx1, dy1]` relative to the part's
  origin at each rotation, for an area that belongs to the part but is not its courtyard: a connector's mating side,
  a screw head on the other face. They behave like carried discs: other courtyards may not cover them, the part's own
  may. Unlike the part's `box`, they do not have to stay inside the outline or off the keep-outs.

Which area counts: on a part's own face its courtyard (`box`); for a two-faced part on the other face its
`copper_other_face` box, or its courtyard when it has none. A free part pays for every disc or box it covers; a fixed
part only for those that free parts carry.

## Congestion prices (`prices`, optional)

A grid of prices per face, each the cost per mm² of courtyard standing on that cell: a router's estimate of where
the board is short of room, for example. Cell `[i][j]` covers x from `origin[0] + j * cell` to
`origin[0] + (j + 1) * cell` and y from `origin[1] + i * cell` to `origin[1] + (i + 1) * cell`. Off the grid the
price is 0. Every price is finite and at least 0.

Each free part adds `rules.price_weight` × (the prices integrated over its courtyard on its face, plus over its
`copper_other_face` box, or its courtyard, on the other face for a two-faced part). The integral is exact: a part
half over a cell pays half the cell's price × its area there. Unlike reservations, prices are a preference: a part
may stand on a priced cell when the wiring it saves is worth more. `score` reports the weighted cost as `prices`.

`prices.wires` (optional) prices wires rather than courtyards: the cost per mm of wire through each cell, e.g. a
global router's congestion price. Each net pays `rules.wire_price_weight` × the prices along the wire it is expected
to need: RUDY's estimate (Spindler and Johannes, DATE 2007), its half perimeter w + h spread evenly over the box round
its pads, each side counted as at least one cell. That is the net's half perimeter times the mean price over its box,
exact for the grid. A net lowers its cost by keeping its box off priced cells, which is what lowers the demand there;
a courtyard price only moves courtyards. `score` reports it as `wire_prices`.

Without `reserved` and `prices`, their terms are off.

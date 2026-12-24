# pcbweave contracts

This is the single reference for every file the layout method passes between its steps. Each format has a JSON
Schema in `pcbweave/schemas/<kind>.schema.json` and a loader that checks both its structure and its meaning:

```python
from pcbweave import schemas
snap = schemas.load("snapshot", "snapshot.json")         # raises schemas.SchemaError listing every problem
intent = schemas.load_board("board.toml")        # its paths are found from its folder (section 5)
schemas.validate("access", doc)                           # for a dict you built
```

Kinds: `snapshot`, `technology`, `board`, `fanout`, `pinmap`, `access`, `zones`, `placement`, `preroutes`, `prices`,
`report`, `targets`, `campaign`, `oracle`. Every step reads and writes only these files, through these loaders, and never
writes a field of its own: a missing field goes into the schema and its loader first.

| File | Schema id | Written by | Read by |
|---|---|---|---|
| `snapshot.json` | `pcbweave/1` | exporter (`pcbweave.snapshot`); `apply_placement`, `planned` (section 3, the planned board) | everyone |
| `pcbweave/tech/<name>.json` | `pcbweave-tech/1` | by hand | everyone, via the snapshot's `technology` |
| `board.toml` | `pcbweave-board/1` | by hand (the only hand input) | partition, floor plan, escape plan, pre-routes, checks |
| `pcbweave/templates/<name>.json` | `pcbweave-fanout/1` | escape planner | escape planner, access checks |
| `pinmap.json` | `pcbweave-pinmap/1` | escape planner | every later step, via `planned`; writer |
| `access.json` | `pcbweave-access/1` | escape planner (owner `escape`), plane access (owner `plane`), pre-routes (owner `preroute`) | everyone, via `planned`; placement; writer |
| `zones.json` | `pcbweave-zones/1` | floor plan | placement, report |
| `placement.json` | the placer's own (no id) | placement (`pcbweave.placer`) | writer, everyone via `planned` |
| `preroutes.json` | `pcbweave-preroutes/1` | pre-routes | every later step, via `planned`; placement; writer |
| `prices.json` | `pcbweave-prices/1` | congestion estimate (geometry kernel, placement), oracle | placement, plane access |
| `report.json` | `pcbweave-report/1` | report from every check | campaign tool, people |
| `oracle.json` | `pcbweave-oracle/1` | oracle | report, campaign tool |
| `campaign.json` | `pcbweave-campaign/1` | campaign tool | oracle scoring, people |
| `targets.toml` | `pcbweave-targets/1` | by hand | campaign tool |

All JSON is UTF-8, written with `json.dump(..., indent=1)`. A file's `"schema"` field names its format; a reader
rejects any other value.

---------------------------------------------------------------------------------------------------------------------

## 1. Units, frame and identity

**Units.** Lengths and coordinates in **millimetres**, angles in **degrees**. Numbers are stored to 6 decimals
(1 nm, KiCad's internal unit), so a value that went through KiCad and back is equal, not just close.

**Frame.** KiCad's board coordinates: **x to the right, y DOWN**, seen from the **F** face, origin where KiCad has it.
Positive angles turn **counter-clockwise as seen on that screen** (with y down, the point (1, 0) turned by 90 lands
at (0, -1): above).

**Faces.** `"F"` and `"B"` are KiCad's front (the `F.Cu` side, the side the board view looks at) and back. They are
never "upper" or "lower" in any file but `board.toml`'s `[faces]`, which says what each one is physically
(on board1, F is the upper face, toward the LED board). A part "on the lower face" of board1 is a part on `B`.

**Layers.** KiCad's copper layer names: `F.Cu`, `In1.Cu`, `In2.Cu`, ..., `B.Cu`, listed top to bottom.

**Polygons** are point lists `[[x, y], ...]`, closed implicitly (the last point is not a repeat of the first), arcs
flattened by KiCad at its maximum error setting. Part polygons (courtyards, pad outlines, paste openings, a part's
keep-outs) are written in **canonical form** (`pcbweave.snapshot.canonical`): positive shoelace sum in the frame they
are stored in (clockwise on screen), starting at the smallest (x, y) vertex compared on a 1 µm grid
(`CANONICAL_GRID`). The same shape exported twice therefore starts at the same vertex, but after a turn by an angle
other than a quarter turn its coordinates can differ by KiCad's 1-2 nm rounding: compare shapes with
`same_polygon(a, b)` (vertex by vertex within `SAME_TOL`, 2 nm), never with `==`.

**Boxes** are `[x0, y0, x1, y1]` with x0 <= x1, y0 <= y1.

**Identity.**
- A part: its reference (`"U201"`).
- A pad in machine-written files: `[reference, index]`, the index into that part's `pads` list in the snapshot.
  Pad numbers can repeat (an exposed pad split in several, a FET's drain tabs) or be empty (mounting holes), so the
  index is the only unique name. The list is in KiCad's order, except that pads sharing a number are ordered by their
  library position (KiCad reorders them when a footprint is flipped), so an index survives a face change. Paste or
  mask openings drawn as pads (no copper, no hole) are not pads: their paste is in the part's `paste`.
- A pad in hand-written files (`board.toml`): `"REF.NUMBER"` (`"U201.17"`). When several pads share the number, the
  name means all of them (they carry one net).
- A net: its name. KiCad's `unconnected-(...)` nets are not nets: such a pad has `"net": null`.

## 2. Rotation and flip: putting a part on the board

Each part stores its pads and courtyard in the footprint's **library frame**: as drawn in KiCad's footprint editor,
before any flip or rotation. A part's place is `x`, `y` (the footprint origin on the board), `rotation` (KiCad's
orientation as KiCad reports it after any flip, normalised to [0, 360)) and `face`.

To put a library point (lx, ly) of a part on the board:

1. **B face only: mirror top to bottom**, ly -> -ly. (This is how KiCad stores a flipped footprint, whichever way the
   flip was made; the orientation absorbs the difference.)
2. **Rotate by `rotation` and move to (x, y):**

```
bx = x + lx * cos(r) + ly * sin(r)
by = y - lx * sin(r) + ly * cos(r)
```

A pad's own angle on the board is `rotation + pad.rotation` on F and `rotation - pad.rotation` on B. Its `size` is
`[w, h]` along that angle.

`pcbweave.snapshot` implements exactly this: `local_to_board`, `board_to_local`, `to_board(part, local)`,
`to_local(part, point)`, `pad_angle`, `pad_outline(part, pad)` (board polygon), `courtyard(part)` (board polygon).
Never re-derive it. It was measured against pcbnew on all 919 pads of board1 and the second board (both faces, every
rotation used) by comparing with the library footprints, and `tests/contracts/test_kicad_roundtrip.py` keeps
measuring it on the fixture boards of both (`board1_rev_c/`, `board2/`).

**Worked example (board1, rev_c).** The crystal Y201 (`Crystal_SMD_3225-4Pin_3.2x2.5mm`) is on face `B` at
(18.0, 2.75), rotation 90. Its pad 1 is at (-1.1, 0.85) in the library footprint.
1. Mirror (B): (-1.1, -0.85).
2. cos 90 = 0, sin 90 = 1: bx = 18.0 + (-1.1)(0) + (-0.85)(1) = **17.15**; by = 2.75 - (-1.1)(1) + (-0.85)(0) = **3.85**.

KiCad has that pad at (17.15, 3.85). The snapshot stores `"at": [-1.1, 0.85]`, `"x": 17.15, "y": 3.85`.

**Moving a part** (`pcbweave.snapshot.place_part(snapshot, ref, x, y, rotation, face=None)`, `apply_placement`): set
x, y, rotation, recompute every pad's `x`, `y` from its `at`, and every keep-out or copper zone the part owns
(`part` = its reference) from its `local` polygon. **Changing face** also swaps `F.Cu` and `B.Cu` in each pad's and
owned area's `layers` (inner layers stay); `at`, `outline`, `courtyard`, `paste`, `local` and the pad's library
`rotation` do not change. `move_part(part, ...)` moves the part alone: on a part that owns areas it leaves them
behind, and the validator then rejects the snapshot. At angles other than quarter turns KiCad
rounds positions to its 1 nm grid, so a part written at 45 degrees and exported again differs from the rule by up
to 2 nm (`schemas.FRAME_TOL`).

## 3. `snapshot.json` (schema `pcbweave/1`)

The board as the algorithms need it, without KiCad. Every field is required.

| Field | Content |
|---|---|
| `schema` | `"pcbweave/1"` |
| `units` | `"mm"` |
| `source` | `{"board": what it was exported from, "kicad_version": ...}` |
| `technology` | `{"base": "baseline_4layer", "options": ["small_via_050"]}`: files in `pcbweave/tech` (section 4) |
| `intent` | the `board.toml` `name` that annotated it, or `null` |
| `outline` | the board edge (polygon). Slots open at the edge are part of it |
| `cutouts` | holes inside the outline (polygons) |
| `layers` | copper layers top to bottom: `{"name", "face": "F"/"B"/null, "role": "signal"/"plane", "plane_net"}`. `face` is F for the first, B for the last, null between. `plane` = KiCad layer type "power"; its `plane_net` is the one net of the copper zones on it (the exporter refuses a plane layer with zones of two nets), or, while it has none, the net of the board.toml `pour` of stage `plane` for that layer (`annotate` fills it, so every step before the pre-routes lay the zone already knows the net needs no routing), else null; a signal layer's is null |
| `keepouts` | KiCad rule areas: `{"name", "layers", "polygon", "forbids": [...], "part", "local"}`, forbids from `tracks`, `vias`, `pads`, `footprints`, `zone_fills`. Those drawn on the board have `part` and `local` null. **Those a footprint carries** (board1's Tag-Connect J202: no vias, no footprints, no fills on its own face under the probe's legs) have `part` = its reference and `local` = the polygon in its library frame; `polygon` = `to_board(part, local)` and moves with the part (section 2) |
| `copper_zones` | pours: `{"name", "net", "layers", "polygon", "priority", "clearance", "pad_connection", "part", "local"}` (`part`, `local` as for keep-outs). The outline only, not the fill (KiCad's filler recomputes that) |
| `drawings` | text and graphics on copper layers: `{"net", "net_tie", "layers", "polygon", "part", "local"}`, one polygon a piece and never smaller than the copper (`net_tie`: drawn by a footprint that joins nets on purpose; `pcbweave.geometry` leaves it out, its pads keep others away; `net` nearly always `null`; `part`, `local` as for keep-outs; one with holes is cut open along a line to each). Other nets keep the clearance of its net's class, without a net the Default class's. Absent in a snapshot from before December 2026: not known |
| `mask_openings` | text and graphics on the solder-mask layers: `{"layers", "polygon", "part", "local"}`, as `drawings`; `layers` names the outer copper layer the mask is open over. KiCad allows copper of one net in an opening. `pcbweave.geometry` closes one that no pad lies in to tracks and vias, and leaves one over pads alone. Those of a footprint that allows bridges are left out (KiCad has nothing against them). Absent before December 2026: not known |
| `parts` | `{reference: part}` (below) |
| `nets` | `{name: {"class": technology class, "pads": [[ref, index], ...]}}` |
| `plane_nets` | nets that have a plane layer (`["GND"]` on board1 and board2) |
| `tracks` | every track: `{"net", "layer", "width", "start", "end", "locked"}`; an arc also has `"mid"` (a point on it) |
| `vias` | every via: `{"net", "at", "diameter", "drill", "layers": [top, bottom], "via_type", "locked"}`, `layers` in stack order. `via_type` is the technology's type of that size and span, or `null` if none matches (`technology.via_type_for`; a type allowed in pads is chosen only when no plain one matches). `via_span(snapshot, via)` lists every layer it passes |
| `unrouted` | `{net: connections missing}`: per net, the groups of its pads that copper does not join, less one: KiCad's own "unrouted" count, per net. The exporter refills the zones first (in memory; the board file is never saved), so it counts what the board's copper and planes really join. Nets with none are left out. board1 at rev_c: `{"A_005": 2, "A_006": 1, "S_113": 2}`. **`null`**: not counted. A planned snapshot (below) whose decisions changed pads' nets, places or copper is no longer the board KiCad counted, and only KiCad can count it again |

`locked: true` marks copper placed by a step (pre-route, escape, plane access): fixed for the router. `locked: false`
is the router's output: present in routed snapshots so quality and congestion can be measured, but an algorithm
treats only locked copper as fixed. Not exported: silkscreen, text, fab drawings, zone fills.

**A part:**

| Field | Content |
|---|---|
| `footprint` | library name (e.g. `QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm`) |
| `value` | as in the schematic |
| `face`, `x`, `y`, `rotation` | its place (section 2) |
| `fixed` | never moved by a placer |
| `fixed_reason` | `null`, `"locked"` (locked in KiCad), `"mechanical"` or `"hand"` (`board.toml` `[positions]`) |
| `island` | its `board.toml` island, or `null` without an intent |
| `courtyard` | polygon, library frame |
| `courtyard_source` | `"courtyard"`, or `"body"` when the footprint has none (its bounding box without text). A box (no courtyard, or one in several pieces) is taken on the footprint turned back to rotation 0, so it is the library's box whatever the part's rotation |
| `through_hole` | some pad has a drill: the part occupies both faces |
| `pads` | list of pads (below), in KiCad's order (pads sharing a number by library position), without paste openings |
| `paste` | the part's solder-paste openings on its own face, polygons in the library frame: each pad's copper grown by its paste margin, and the openings drawn as pads without copper (Q101's drain land is mostly such windows). Use it to keep vias out of paste |

**A pad:** `number` (string, may be empty or repeat), `net` (or `null`), `kind` (`"smd"`, `"pth"`, `"npth"` an
unplated hole that blocks every layer, `"connector"` an SMD contact without paste such as a test-probe contact),
`shape` (`circle`, `rect`, `oval`, `roundrect`, `trapezoid`, `chamfered_rect`, `custom`), `size` `[w, h]` in the pad's
own frame, `rotation` (library frame), `at` (the middle of its copper, library frame: where KiCad joins tracks; for `npth`, of
the hole), `x`, `y` (the same on the board: always `to_board(part, at)`), `layers` (copper layers as placed; empty for
`npth`), `drill` (`null` or `{"shape": "circle"/"oval", "size": [w, h]}`, and `"at"`, where the hole is in the library frame,
only where the footprint shifts the copper off it), `outline` (the copper shape as a polygon in the library frame, arcs
flattened; for `npth`, the hole), `other_face` (true for an `smd` or `connector` pad whose copper the footprint puts
on the face opposite to its part: board1's J205 sits on F with its solder tabs on B.Cu; false for every other pad).
`mask_opening` (see its schema), and `clearance`, only where the pad or its footprint has one of its own: KiCad takes it in place of the net
class's, and for an `npth` in place of the hole clearance; `pcbweave.geometry` keeps the larger of the two.
Use `outline` for geometry, custom shapes included. Straight sides are exact. Round ones are pieces that KiCad puts up to its
maximum error (5 µm) *inside* the true shape, and its own check measures to the true one: for circles, ovals and rounded
rectangles `pcbweave.geometry` therefore measures from `size`, and the router keeps so much more from a custom pad (and from
the board's edge, whose arcs are pieces too: `geometry.items.OUTLINE_ERROR`). **Never assume a pad's layer from its part's face:
read `layers`.**

**How a snapshot is made.**

```
.venv/bin/python -m pcbweave.snapshot export BOARD.kicad_pcb -o snapshot.json \
    --technology baseline_4layer,small_via_050 [--intent BOARD.toml] [--source NAME]
.venv/bin/python -m pcbweave.snapshot validate snapshot.json
```

The export runs `pcbweave/kicad/export.py` in KiCad's Python (3.9), then, in the package's Python, fills `island` and
`fixed`/`fixed_reason` from `board.toml` (`pcbweave.snapshot.annotate`) and validates. KiCad's Python has no TOML
reader, which is why the two halves are split. The board's `.kicad_pro` must lie beside it under the same name, or
KiCad gives every net the class Default.

The validator checks, beyond the schema:
- every pad's `x, y` follows the frame rule, and every owned area's `polygon` is `to_board(part, local)`;
- layer names match the technology's stack-up, and each layer's `face` its place in it; a plane layer has a net;
- every net class exists in the technology; `nets` lists exactly the pads that carry each net (as a multiset);
- every `via_type` matches its via's size and span; a via's span is [top, bottom] in stack order;
- an `smd`/`connector` pad has no drill and copper on exactly one outer layer: its part's face's, or the other one
  when `other_face`; a `pth` pad has a drill and layers; an `npth` pad has a drill, no layers and no net;
- `through_hole` says whether some pad has a drill; `fixed` is true exactly when `fixed_reason` is set;
- polygons are canonical; `plane_nets` equals the plane layers' nets; `unrouted` (when counted) names nets of the
  board.

**Python helpers** (`pcbweave.snapshot`, standard library only): `load`, `save`, `to_board`, `to_local`, `pad_angle`,
`pad_outline`, `courtyard`, `pads_numbered(part, number)`, `pad_index(snapshot)`, `place_part`, `move_part`,
`owned_areas(snapshot, ref)`, `apply_placement`, `placement_of`, `layer_names`, `via_span`, `locked_copper` (a
snapshot's locked copper as `access.json` + `preroutes.json`; a via serves only pads on a layer it reaches),
`site_on_board`, `inside` (point in polygon), `canonical`, `same_polygon`, `segments(points)` (a polyline's pieces,
those of no length left out), `annotate`, `export`; for pin maps `pin_file_name(name, folder)` and `name_pin_files(entries, folder)` (how a
file names a pin file, section 5), `pin_file_path(name)`, `load_pin_file(name)`, `io_pins(pin_file)` (the pins with a port), `unlisted(part, pin_file, signals)`, `pin_nets(part,
mapped, pin_file)`; and `planned`, `origins` (below).

**The planned board.** Every step after the first and every check work on the board *with the decisions taken so far
applied*. That board is made in one place and nowhere else (the writer, section 9, puts the same decisions on a KiCad
board):

```python
pcbweave.snapshot.planned(snapshot, pinmap=None, pin_files=None, placement=None, faces=None, access=None,
                         preroutes=None, technology=None) -> a new snapshot (validates as pcbweave/1)
```

It returns a deep copy with, in this order:
1. **the pin map** (`pinmap.json`): on each mapped part, every assigned pin carries its net and every other I/O pin of
   its pin file (a pin with a `port`) carries none; pins with a role keep theirs (`pin_nets`). `nets[...]["pads"]`
   follow, in the exporter's order (reference, then pad index). `pin_files`: `{ref: loaded pin file}`, default each
   loaded from the pin map's `pin_file`. A pin map that would leave a net the part carries on an I/O pin without a
   pin (it would lose its connection), or that names a net the board lacks, is refused (ValueError);
2. **the placement** (`placement.json`, and `faces` `{ref: face}`), as `apply_placement`;
3. **access.json**: every `assigned` site as a locked via of its type and its stub as locked tracks, at
   `site_on_board` on the placed parts. `reserved` sites are promises, not copper: never laid;
4. **preroutes.json**: every track (one per polyline piece) and via as locked copper; its keep-outs appended to
   `keepouts` (board-drawn rule areas); its zones of stage `plane` (`PLANNED_STAGES`) appended to
   `copper_zones` (`clearance` absent: the technology's `plane_clearance`), and the plane layers' `plane_net` and
   `plane_nets` follow them (two nets on one plane layer: ValueError). `finish` pours come after routing and are not
   on the planned board.

Copper or an area the snapshot already has is not added again: a via equal to a locked one (net, diameter, drill,
span, place within `SAME_TOL`; it then takes the decision's `via_type`, which the board cannot tell from the size), a
track equal to a locked one (net, layer, width, ends either way round), an area equal but for its name. So a board
migrated to decision files (whose copper is both on it and in the files) plans to itself, and `planned(planned(s,
d), d) == planned(s, d)`. Decisions that do not belong to the board are refused (ValueError): copper on a net, layer
or via type it lacks, a site in the frame of a part it lacks. When any decision is given, `unrouted` becomes `null`. `PLANNED_KINDS` = `("pinmap",
"placement", "access", "preroutes")`: the decision kinds it takes.

`pcbweave.snapshot.origins(planned, access=None, preroutes=None)` says which copper of a planned snapshot each decision
item is, both ways: `"tracks"`, `"vias"` (one entry per item: `{"from": "access", "site": id}`, `{"from":
"preroutes", "route": intent, "polyline": n}` for a track, `{"from": "preroutes", "route": intent}` for a via, or
`{"from": "snapshot", "index": k}`, k its index in the snapshot it was planned from, since `planned` only appends) and
`"sites"` (`{site id: {"via": index, "tracks": [indices of its stub]}}` for every assigned site; `"via"` is null
for a lane, section 7).

**Who plans what.** A step that replaces decisions of its own (the escape planner its `escape` sites, plane access
its `plane` sites, the pre-routes their `preroute` sites and the whole of `preroutes.json`) takes the snapshot with
the pin map and placement applied plus the decision files, and plans the other owners' copper itself (with
`planned`): it must know which copper is its own. Every other reader takes a board planned with all the decisions:
the oracle (`oracle.run(planned, board)`), the checks (section 8), the report's quality figures.

Command lines: `python -m pcbweave.oracle` and `python -m pcbweave.report` take `--pinmap`, `--placement`, `--access`
and `--preroutes` and plan the snapshot with them; `python -m pcbweave.preroute` and `python -m pcbweave.plane` take
`--pinmap` and `--placement` (applied first) and their `--access` (and plane's `--preroutes`) as the decisions they
plan around; `python -m pcbweave.escape plan` writes the pin map and takes the snapshot as exported, with `--access`
and `--preroutes`; `python -m pcbweave.placement` takes no `--pinmap` yet: give it a snapshot that carries the pin map
(`planned(snapshot, pinmap=...)`, saved).

## 4. Technology: `pcbweave/tech/<name>.json` (schema `pcbweave-tech/1`)

What the board house can make. The files ship with the package (`pcbweave/tech`); the environment variable
`PCBWEAVE_TECH_DIR` names another folder to look them up in. Values come only from here, never from literals in code.

| Field | Content |
|---|---|
| `kind` | `"base"` (complete), `"option"` (adds or changes), `"resolved"` (a base with options applied) |
| `stackup` | `copper_layers` (top to bottom), `board_thickness` |
| `rules` | all required in a base: `min_clearance`, `min_track_width`, `min_via_diameter`, `min_via_annular_width`, `min_drill`, `min_hole_clearance`, `min_hole_to_hole`, `copper_edge_clearance` (KiCad DRC), `router_edge_keepout` (the strip along the edge given to the router; placed vias keep out of it too), `plane_clearance`, `pour_clearance`, `zone_min_thickness`, `min_thermal_spokes` (spokes a plane must make to a pad of its net) |
| `classes` | per net class: `clearance`, `track_width`, `via_type`, `diff_pair_width`, `diff_pair_gap` (edge to edge) |
| `via_types` | per id: `kind` (`through`, `blind`, `buried`, `micro`), `diameter`, `drill`, `layers` [top, bottom], `in_pad` (may stand in an SMD pad), `relative_cost` (per via, the baseline through via = 1) |
| `origins` | the origin of every value: key = its dotted path (`"rules.min_clearance"`, `"via_types.through_060.drill"`). The validator rejects a value without an origin |

**Resolving** (`pcbweave.schemas.technology.resolve("baseline_4layer,small_via_050")` or with the snapshot's
`technology` dict): start from the base, apply each option in order; dictionaries merge key by key, anything else is
replaced. The result's `name` is `"baseline_4layer+small_via_050"`.

| File | What it offers |
|---|---|
| `baseline_4layer` | 4 layers, 1.6 mm; through vias 0.6/0.3 only (`through_060`); every class uses it. Rules from the boards' `.kicad_pro` |
| `small_via_050` | adds `through_050` (0.5/0.25) and gives it to the Default and Fine classes. **This is what board1 and board2 use** (board1: 106 such vias), so their snapshots reference `baseline_4layer` + `small_via_050` |
| `via_in_pad` | adds `through_060_in_pad` (0.6/0.3, filled and capped) |
| `blind_f_in1` | adds `blind_f_in1` (0.3/0.1 laser via, F.Cu to In1.Cu) |

Costs of the options are placeholders ("chosen, to be replaced by the board house's quote").

## 5. `board.toml` (schema `pcbweave-board/1`): the board's intent

The only hand input. TOML, validated as JSON after `tomllib` reads it. board1's file is
`fixtures/board1/board.toml`. Its paths (`kicad_board`,
`netlist`, `[mechanics] source`) are relative to its own folder: `schemas.load_board` makes them absolute. A
`pin_file` (here and in `pinmap.json`) is a file in that folder when the folder holds it (read as its absolute path,
so a pin map written elsewhere still finds it), else the name of one of the package's own pin files
(`pcbweave/mcu/<part>.json`); an absolute path stands as it is. **It holds no copper coordinates and no zone polygons**: routing intents
name pads, parts, nets, layers and widths, and the schema has no field where a coordinate could go (every route kind
forbids unknown fields; `fixtures/invalid/board_copper_coordinates.toml` is rejected).

| Section | Content |
|---|---|
| `schema`, `name`, `description`, `kicad_board`, `netlist`, `technology` | identification; `technology` as in the snapshot |
| `[faces]` | `F`, `B`: what each is physically |
| `[mechanics]` | `source` (the mechanical export of the enclosure model), `outline` (its key), `transform` `{swap_xy, offset}`: model (mx, my) to board = (swapped if `swap_xy`) + `offset`; `[[mechanics.keepouts]]` `{key, order, faces, forbids, why}`: boxes in the source, `order` `model` (transform them), `board` or `board_yx` ([y0, x0, y1, x1] in the board frame) |
| `[[keepouts]]` | a keep-out that belongs to a part: `{part, box, faces, forbids, kind, why}`, `box` relative to the part's origin in the board frame, unrotated |
| `[placement]` | `grid`, `gap`, `edge_margin`, `zone_margin`, `external_net_weight`, `external_parts` (the parts whose nets leave the board: a net touching one weighs `external_net_weight`; the floor plan multiplies that by the room its class's track takes, (width + clearance) against the Default class's, from the technology), `spring_weight`, `preroute_clearance`, `target_fill` (required: the share of a zone's usable area its parts' courtyards should fill, section 7 `zones.json`), `[[placement.escape_band]]` `{part, sides [-x, -y, +x, +y], kind, why}`, and `[placement.origins]` with the origin of every number (the validator rejects a number without one) |
| `[positions.REF]` | `{x, y, rotation, face, kind, why}`. `kind = "mechanical"`: set by the enclosure, a cable or a window; it stays. `kind = "hand"`: placed by hand for routing, **to be derived** by the method; it disappears as the steps take over |
| `[islands.NAME]` | `{face, parts, role?, target_fill?, why}`: every part in exactly one island. `face` is for free parts (a positioned part keeps its own). `role`: `dirty`, `fragile`, `neutral`. `target_fill`: this island's own, by hand (else `[placement] target_fill`) |
| `[[rows]]` | `{name, parts (in order), axis (x, y, -x, -y), pitch?, align_with?, kind, why}` |
| `[[serves]]` | `{part, pin: "REF.NUMBER", why}`: which capacitor serves which pin |
| `[[separation]]` | `{dirty: [islands], fragile: [islands], range, why}` |
| `[rules]` | `classes` (technology class -> its nets; the rest are Default), `classes_why`, `class_layers` (technology class -> the copper layers the router may use for it: Freerouting's `use_layer` per class, the one way besides placement, via sites and pre-routes to steer that router; the set must include the layers of the class's pads, since a net leaves a pad on the pad's own layer), `class_layers_why`, `[[rules.pad_clearance]]` `{part, clearance, why}` (no track of another net comes within `clearance` of the part's pads: the planning kernel checks it, KiCad through a custom rule, and the router gets a keep-out for tracks and vias round each pad, `pcbweave.campaign.rules.with_rules`, which closes the pad to its own net too; so such a part must have an `escape` route, which gives each pad a locked way out), `[[rules.current_paths]]` `{net, pads, width, why}` (the pads through which a net's amperes flow and the least width of the copper that joins them: `pcbweave.finish.current` requires them to be one piece of copper at least that wide, on the plan after the pre-routes, with the pours still to come counted, and on the finished board. A net whose current path the intents lay stays out of the wide class, so the router draws its milliampere taps at signal width) |
| `[mcu.REF]` | `pin_file` (e.g. `stm32g0b1_ufqfpn48.json`, one of the package's pin files), `[[avoid_pins]]` `{pin, kind, why}`, `[[signals]]` (below) |
| `[[routes]]` | routing intents (below) |

**MCU signals.** `{net, function, also?, pair?, pin?, fixed?, why?}`. `function` (and each of `also`) is one of
`adc` (an ADC_IN channel), `timer` (a TIMx_CHy), `exti` (its own EXTI line: no other exti signal on the same line
number), `gpio`, `fdcan_rx`/`fdcan_tx` (both nets of a `pair` on one FDCAN pair of the pin file), `uart_tx`,
`uart_rx`, `swdio`, `swclk`, `hse_in`, `hse_out`, `reset`. A signal with `pin` is fixed, and `fixed` says why:
`function` (the only pin with that function: crystal, reset, debug, the bootloader's UART), `mechanical`, or `hand`
(chosen by hand, to be derived). Supply and ground pins are not listed: they keep the pin file's roles. The pin
file (`pcbweave/mcu/*.json`) gives each pin's `port`, `adc`, `timer`, `exti`, `role`, `drive`, and
`fdcan_pairs` ([rx, tx]) and `package_sides`.

**Routing intents** (`[[routes]]`, each with `id`, `kind`, `why`):

| kind | fields | meaning |
|---|---|---|
| `path` | `net`, `through` [pads in order], `layers` [in the order used], `width?`, `avoid?` (words), `lock?` | one net through these pads; a layer change is a via |
| `pair` | `nets` [2], `from` [2 pads], `via?` [parts both pass], `to` [2 pads], `layers`, `width?`, `gap?` (else the class's `diff_pair_gap`), `avoid?` | a differential pair side by side |
| `stub` | `pad`, `length`, `width` | a thin straight stub out of a pad, away from the part's body, on its face |
| `link` | `net`, `from` (part), `to` (part), `width`, `approach` | out of the first part's pad along its row, into the second over the last `approach` mm, on the first part's face |
| `via_in_pad` | `pad` | a via inside this pad |
| `vias_beside` | `pads`, `count`, `width?`, `to_layers` | a row of vias beside these pads (outside their paste), joined by a short wide track |
| `keepout_under` | `parts`, `margin?`, `layers`, `forbids` | a keep-out over these parts' courtyards (grown by `margin`) |
| `copper_area` | `net`, `covers` [pads], `margin?`, `layers` | a copper area covering these pads' bounding box |
| `escape` | `part`, `template`, `pads?` | escape a part's pads by a fan-out template: an MCU's (`[mcu.<ref>]`, its pin map free) or a part whose pins are fixed (then `pads`, default every pad with a net, each get a way out) |
| `pour` | `net`, `layers`, `stage` (`plane` before routing, `finish` after) | a board-wide pour |
| `stitching` | `net`, `pitch`, `via_type?` (else the net class's) | vias of the net on a grid at multiples of `pitch` from the origin, after routing, wherever one is legal and the net's pour holds it (`pcbweave.finish`, section 9) |

**Where each route kind lands.** The pre-route step (`pcbweave.preroute`) turns intents into decisions; every kind has one home:

| kind | written as | file and field |
|---|---|---|
| `path`, `pair`, `link`, `stub` | locked tracks (and the vias of a layer change) | `preroutes.json` `tracks`, `vias` |
| `vias_beside` | locked vias and the short wide track joining them | `access.json` sites (owner `preroute`, they serve the pads), their stubs; a joining track that serves no pad in `preroutes.json` `tracks` |
| `via_in_pad` | a via in the pad | `access.json` site (owner `preroute`), `stub` null; its `via_type` must allow `in_pad`, or the intent's `why` names the board house's plugging |
| `escape` | escape vias and stubs from a fan-out template | `access.json` sites (owner `escape`, the escape planner); an MCU's pin map in `pinmap.json` |
| `keepout_under` | a rule area over the parts' courtyards grown by `margin` | `preroutes.json` `keepouts` |
| `copper_area` | a copper zone over the pads' bounding box grown by `margin` | `preroutes.json` `zones`, `stage` `finish` (laid over the routed tracks: as a conduction area before routing it kept its net from routing) |
| `pour` | a copper zone over the outline | `preroutes.json` `zones`, `stage` = the intent's `stage` (`plane` or `finish`) |
| `stitching` | nothing before routing: the finish lays its vias, locked, on the routed board | the finished board only |

Every item carries `intent` = the route id. The writer puts all of them on the board (section 9).

The validator also checks: no part in two islands, no row repeating a part, no net listed twice among a part's
signals, no pin fixed twice, unique route ids, an origin for every `[placement]` number, `external_parts` in islands,
`class_layers` and `classes` naming technology classes and stack-up layers, an `escape` route for every part with a
`pad_clearance`, a `stitching` intent's `via_type` offered by the technology.

## 6. Fan-out template (schema `pcbweave-fanout/1`), `pcbweave/templates/<name>.json`

Candidate via sites around a package and each pin's way to them, **in the footprint's library frame** (put on the
board with `to_board`). The escape planner draws the templates of peripheral packages (`python -m pcbweave.escape template`,
`qfn48_7x7_p05`); a template that is knowledge rather than geometry is written by hand in the same format, each
number's origin in its `description` and option `note`s (`tc2050_legged`: one lane per pad of a Tag-Connect, out of
its pad field to a via). `fixtures/synthetic/qfn16.fanout.json` is the example.

| Field | Content |
|---|---|
| `name`, `description` | |
| `footprints` | the library footprint names it fits |
| `via_types` | the via types its sites use; a template applies to a board only if its technology offers all of them (`pcbweave.templates.for_footprint(footprint, resolved_technology)`) |
| `sites` | `{id, at, via_type, ring?}` (`ring` 0 = nearest the pads) |
| `pins` | pad number -> options, best first: `{id?, site (or null: leave on the pad's own layer along the stub), stub [polyline from the pad centre, any number of corners], width, stops?, joins?, note?}`. A pin with no own-layer option always leaves by a via. `id` names an option so a conflict can name it (an option without a site has no other name); ids are unique among sites and options. `stops` (a lane only): the lengths along the stub, from the pad centre, at which the lane may end, shortest first, the last its whole stub (the drawn templates: past each ring of via sites by the via-to-track spacing); without them only the whole lane. `joins` (site null): the number of an inner pad (the exposed pad) the stub runs into under the package; such an option serves only a pin of that pad's net (a ground pin beside a grounded exposed pad) |
| `conflicts` | pairs of ids (sites or options) that cannot both be used: overlapping vias, a stub, own-layer lane or join crossing a via or another lane (a lane's conflicts are those of its whole stub, whatever length the planner lays) |

## 7. Decision files

### `pinmap.json` (schema `pcbweave-pinmap/1`)

```json
{"schema": "pcbweave-pinmap/1", "source": "...",
 "parts": {"U201": {"pin_file": "stm32g0b1_ufqfpn48.json",
                    "assignments": [{"net": "A_005", "pin": "17", "function": "adc", "fixed": false, "escape": "via12"}],
                    "unused": ["1", "2", "3", "30", "44", "45", "46"], "score": {"length": 412.0}}}}
```

`parts` holds the parts with an `[mcu.<ref>]` table (a part whose pins are fixed has no pin map: its escape sites
are in `access.json` only). `assignments` lists signals only, one entry each (supply and ground pins keep the pin
file's roles; a ground pin's way to its plane is an `access.json` site, not an assignment).
`function` is the `board.toml` function it satisfies, `fixed` whether `board.toml` fixed it. `escape`: the
`access.json` site id of its way out (a via with its stub, or a lane), or `null` when it needs no copper of its own
(its pad already touches copper of its net: a pre-route from the pin, or a part of its net standing against it).
`unused`: free I/O pins. The validator rejects a pin carrying two signals, a signal on two pins, or a pin both
assigned and unused.

### `access.json` (schema `pcbweave-access/1`): ways out of pads (via sites and lanes)

```json
{"schema": "pcbweave-access/1", "technology": {"base": "baseline_4layer", "options": ["small_via_050"]},
 "sites": [{"id": "U201.17", "owner": "escape", "status": "reserved", "frame": "U201", "at": [-4.6, 1.75],
            "via_type": "through_050", "net": "A_005", "serves": [["U201", 16]],
            "stub": {"layer": "B.Cu", "width": 0.15, "points": [[-3.45, 1.75], [-4.6, 1.75]]},
            "template": {"name": "qfn48_7x7_p05", "option": "p17-s12", "site": "s12"}},
           {"id": "U201.20", "owner": "escape", "status": "reserved", "frame": "U201", "at": [0.75, 5.73],
            "via_type": null, "net": "S_111", "serves": [["U201", 19]],
            "stub": {"layer": "B.Cu", "width": 0.2, "points": [[0.75, 3.4375], [0.75, 5.73]]},
            "template": {"name": "qfn48_7x7_p05", "option": "p20-lane", "site": null}}]}
```

- A site is a way out of a pad: a via with its stub, or a site with no via (`via_type` null), its stub alone, on the
  pad's own layer (the validator wants that stub to end at `at`). There are three of those. A **lane** serves one pad
  and its far end is open: it is room the plan holds free for a signal that stays on its face (out past the via
  rings, or shorter where the planner says, `pcbweave.escape.planner`). It is judged like copper but **never laid**:
  it stays `reserved` after placement (the validator refuses an assigned one), the pre-routes of other nets may not
  cross it, plane access pays a penalty to block it, placement keeps parts off it, and the router lays the track.
  Locked on the board, lanes made the router worse (measured in campaigns on board1). A **join** serves two pads (a ground pin
  into its exposed pad): copper the plan lays, `assigned` like a via. A **join onto a standing via** serves one pad
  and names in `onto` another step's assigned site, on whose via its stub ends (plane access: a capacitor's ground
  pad onto the via in the MCU's ground pad, when no site of its own is as near); it is `assigned` too, and the via
  stays its owner's. `pcbweave.snapshot.is_lane(site)` is true for
  both; `site_faces`, `site_area` and `site_discs` give a site's faces, area and the discs that cover it. A reader
  that wants a via (pin access for a face-changing pad, a pre-route's goal, a copper area's layer joints) skips them.
- `status`: **`reserved`** = held for a pad; placement keeps it clear; not written to the board. **`assigned`** =
  copper the writer puts on the board (locked: the via and its stub, or a lane's stub). A site goes reserved ->
  assigned; an abandoned reservation is deleted, not kept.
- `owner`: the step that wrote the site and alone may change or delete it: `escape` (escape planner), `plane` (plane
  access), `preroute` (pre-routes), `hand` (migrated from a board). **Two writers, one file:** a step reads the file, replaces only the sites of
  its own owner, keeps every other site unchanged, and treats them as obstacles (the escape planner plans one part
  at a time: its own sites are the `escape` sites serving that part's pads). Order: the escape planner first, plane access
  after, reading the escape sites (a plane pad that escape copper already takes to its plane, an MCU ground pin's via or its
  join into a grounded exposed pad, is covered, and plane access leaves it); the pre-routes add the vias of its pre-routes as `preroute` sites only if they serve pads, else they
  stay in `preroutes.json`.
- `frame`: `"board"`, or a part reference: then `at` and the stub points are in that part's library frame and follow
  it when it moves (use this for reservations made before placement).
- `net`: may be `null` only while `reserved` for a pad whose signal is not chosen yet.
- `serves`: the pads it connects (`[[ref, index]]`); empty for a via that serves the net only.
- `stub`: `null` (the via is in the pad, or a pre-route joins it), or the locked track from the pad centre to the via
  (a lane's whole copper; never null for a lane).
- `template` (optional): the fan-out template `name` and the option's via `site` (null for a lane or join), and
  (optional, the escape planner writes it) the pin's `option` the site came from.
- `intent` (optional): the board.toml route id the site realises (an `escape`, `vias_beside` or `via_in_pad` route,
  or a path's layer change); null or absent for plane access and migrated copper no route describes.
- `pcbweave.snapshot.site_on_board(snapshot, site)` gives a site's `at` (via centre, or lane end) and stub in the
  board frame, whatever its `frame`. Every reader uses it.

### `zones.json` (schema `pcbweave-zones/1`): the floor plan

`{"schema", "source", "island_target_fill"?: {island: value}, "zones": [{"name", "face", "polygon", "islands": [...],
"target_fill"?, "area"?, "demand"?: {"parts", "reservations"}, "fill"?}]}`. One zone per group of islands; each
island in at most one zone.
- `area`: the placer's room in the zone (`pcbweave.geometry.standing`, shared by the floor plan and placement's fit
  measure): mm² of the placer's grid cells inside the polygon that some free part of the zone's islands can cover
  while standing wholly on cells a part may take, at a turn it may take: inside the zone's margin, off keep-outs, off
  fixed parts' courtyards and keep-out boxes grown by `[placement] gap`, off locked copper (pre-routes, assigned
  sites; grown by `preroute_clearance`) and off the sites reserved at known places (grown by their net's clearance).
  It is counted with the decisions known when the floor plan runs; placement's `usable` of the zone's problem is the
  same number.
- `demand.parts`: mm² of room of the zone's islands' free parts (`pcbweave.geometry.room`: each part's courtyard box
  grown by one routing channel of the default class); `demand.reservations`: mm² of the access sites
  reserved on those free parts (they move with them; a circle of the via's diameter each). A site reserved at a known
  place is not demand: it is no room. `fill` = (parts + reservations) / area. The validator recomputes `fill`.
- **Target fill and its feedback.** `island_target_fill` is the target in force per island: at first board.toml's
  (`[islands.X] target_fill`, else `[placement] target_fill`). When feedback says an island never fits (from
  placement, the oracle or a campaign), the floor plan lowers that island's value here; on its next run it reads its
  previous `zones.json` and keeps the lowered values, so board.toml is never edited by a step. A zone's
  `target_fill` is the lowest of its islands' (checked); "no zone above target fill" means `fill <= target_fill`.
- `fixtures/board1_rev_c/zones.json` is the hand-drawn floor plan, with its area, demand and fill written on the measure
  above (parts' room over the placer's room; target 0.87, board.toml). Two of its zones stand over that target.

### `placement.json`: the placer's format, unchanged

`{reference: [x, y, rotation]}`: footprint origin (mm) and rotation (the snapshot's convention: KiCad's orientation
after any flip). **It carries no face.** A part keeps its snapshot face; a face change is a decision of the floor plan
(zones.json island faces) and reaches the writer through `--faces snapshot.json` (a snapshot whose parts have the new
faces) or `apply_placement(snapshot, placement, faces={ref: face})`. A part named in `faces` but not in the placement
changes face where it stands (same x, y, rotation). Parts named in neither keep their place.

### `preroutes.json` (schema `pcbweave-preroutes/1`)

What routing intents put on the board before (and, for `finish` pours, after) the router runs. Board frame.

```
{"schema": "pcbweave-preroutes/1", "source"?,
 "tracks":   [{"intent", "net", "layer", "width", "points": [polyline]}],
 "vias":     [{"intent", "net", "at", "via_type"}],
 "keepouts": [{"intent", "name", "layers", "polygon", "forbids": [...]}],                          (optional)
 "zones":    [{"intent", "name", "net", "layers", "polygon", "priority", "clearance"?, "pad_connection",
               "stage": "plane" | "finish"}]}                                              (optional)
```

`intent` is the board.toml route id it realises (`null` only for copper migrated from a board that no route
describes). Tracks and vias are written locked; polylines only (an arc is not a pre-route). Keep-outs become rule
areas. A zone's `stage` says when it goes on the board: `plane` (a plane layer) before routing, `finish` (power
copper areas, and the pours that fill what the router left) after. `clearance` absent: the technology's
`plane_clearance` for `plane`, `pour_clearance` for `finish` (a copper area carries its own); its minimum width is
`zone_min_thickness`.

**Reference for the pre-routes.** `fixtures/board1_rev_c/preroutes.json` and `access.json` are board1's hand copper with
the route id it realises (a run of copper ending at pads belongs to the route that
names those pads). Every one of the 32 routes it was tagged with has reference items (the `stitching` route, laid after routing, came later and has none): tracks, vias and sites for the copper kinds, and
for the area kinds the board's own areas (`keepouts`: crystal_quiet; `zones`: vin_copper, gnd_plane, gnd_pours with
their stages). Unnamed: only GND copper of plane access (the plane-access step's: 10 bridge tracks and 2 vias in `preroutes.json`, 62 sites in `access.json`), which no route
describes. Do not write this fixture onto the rev_c board itself: its areas are already there.

### `prices.json` (schema `pcbweave-prices/1`): congestion per cell and layer

```json
{"schema": "pcbweave-prices/1", "source": "rudy", "iteration": 0, "origin": [0.0, 0.0], "cell": 0.5,
 "shape": [56, 150], "layers": {"F.Cu": {"price": [[...150 numbers...], ...56 rows...],
                                         "demand": [[...]], "capacity": [[...]]}}}
```

`shape` = [rows, columns]. **Cell [i][j] covers x from `origin[0] + j*cell` to `origin[0] + (j+1)*cell` and y from
`origin[1] + i*cell` to `origin[1] + (i+1)*cell`.** Example: origin (2.0, 1.0), cell 0.5: the point (3.3, 2.1) is in
column j = floor((3.3 - 2.0) / 0.5) = 2 and row i = floor((2.1 - 1.0) / 0.5) = 2, so `price[2][2]`. Per layer:
`price` (required): extra cost per mm of route in that cell, on top of its length, 0 = uncongested; `demand`
(optional): tracks estimated to want to cross the cell; `capacity` (optional): tracks that fit across it at the
class's width plus clearance, less blockages. Every array has `shape`; values are finite and >= 0.

### `oracle.json` (schema `pcbweave-oracle/1`): the global router's verdict

```json
{"schema": "pcbweave-oracle/1", "source": "...", "digest": "sha256:9f2c...", "seconds": 4.2, "iterations": 12,
 "score": 3.0, "prices": "prices.json",
 "nets": {"A_005": {"layers": ["B.Cu", "In2.Cu"], "length": 18.4, "vias": 1, "overflow": 1.0}},
 "unfittable": ["A_005"]}
```

`digest`: what it judged, `"sha256:"` and the SHA-256 (hex) of the planned board it was run on, less its `source`,
together with the board.toml rules it read (`[rules] class_layers` and `pad_clearance`):
`pcbweave.oracle.model.digest(planned, board)`. The oracle check recomputes it on the planned board and board.toml it
is given; a verdict made with another pin map, placement, access, pre-routes or board rules is stale.

`score`: total overflow (demand above capacity, in track crossings) after the last round; lower is better, 0 means
everything fits; variants are ranked by it. `nets[n].layers`: the layers its global route uses: the "layer per net"
from which a `[rules] class_layers` restriction can be made. `unfittable`: nets still crossing over-full cells. The
congestion map is a `prices.json` (source `oracle`) beside it. Example: `fixtures/synthetic/oracle.json`.

### `campaign.json` (schema `pcbweave-campaign/1`) and the archive

One campaign: N router runs on seeded variations of one board input, every round kept: the router gives the same answer on the same input and a very different one on a slightly different input, so one run says little.

```
{"schema": "pcbweave-campaign/1", "id", "board" (board.toml name), "commit"?, "created" (ISO 8601),
 "router": {"name", "version", "settings": {...}},
 "input": {"snapshot", "technology", "decisions": {kind: path}, "dsn"?},          paths inside the archive directory
 "variation": {"seed", "kinds": ["net_order" | "part_shift" | "none"], "part_shift"?, "why"?},
 "runs": [{"run", "seed", "variation"?, "rounds": [{"round", "passes", "unrouted", "unrouted_nets": {net: n},
           "seconds", "violations"?, "warnings"?: [verbatim]}], "unrouted", "unrouted_nets", "complete", "seconds",
           "log"?, "result"?}],
 "stats": {"runs", "median_unrouted", "min_unrouted", "complete_share", "net_failure_share": {net: share},
           "by_round": [{"round", "median_unrouted", "min_unrouted"}]},
 "report"?, "note"?}
```

- A run's result is its last round (`unrouted`, `unrouted_nets`, counted like the snapshot's `unrouted`); `complete`
  = `unrouted == 0`. `violations`: the clearance violations the router reports in the loaded design.
- `stats` are computed from the runs by `pcbweave.schemas.campaign_stats(runs)`, and the validator recomputes them:
  median and minimum of the runs' final counts (never "best of"), the share of complete runs, each net's share of runs
  that end with it unrouted (a net above `max_net_failure_share` in `targets.toml` is structural), and the same
  median and minimum round by round.
- **The archive**: one directory per campaign, `<archive>/<board>/<id>/`, holding
  `campaign.json`, the input `snapshot.json`, `decisions/<kind>.json`, the DSN, `logs/run<k>.log` and each run's
  result. It is the data on which the method's constants can later be tuned; nothing in it is rewritten.
- Example: `fixtures/synthetic/campaign.json` (a format example, not a measurement).

### `targets.toml` (schema `pcbweave-targets/1`)

The method's goals, by hand: `[[targets]] {id, board (a board.toml name, or '*'), metric, op ("<=", ">=", "=="),
value, baseline?, why}`. `metric` is one of: `complete_share`, `median_unrouted`, `min_unrouted`,
`max_net_failure_share` (from a campaign's `stats`), `median_unrouted_vs_baseline` (the median less the `baseline`
campaign's: an id, or `first`), `typed_copper_coordinates`, `report_seconds`, `oracle_seconds`,
`oracle_rank_agreement` (share of campaign pairs the oracle ranks as their medians do), and the check metrics
`pin_access_missing`, `plane_pads_uncovered`, `zones_over_target_fill`, `reserved_sites_covered`. The targets in force are
`fixtures/targets.toml`.

### `report.json` (schema `pcbweave-report/1`)

`{"schema", "board", "technology"?, "decisions"?: {kind: path}, "created"?, "seconds"?, "checks": [...],
"quality"?: {name: number}}`. Each check entry: `{"check", "owner", "status": "pass"|"fail"|"error"|"skipped",
"seconds", "summary", "metrics": {name: number or null}, "findings": [...]}`. A finding: `{"severity":
"error"|"warning"|"info", "code": "dotted.lower_case", "message", "where": {at?, box?, layer?, part?, pad?, pin?
(a pad number), net?, site?, template?, zone?, island?, route? (a board.toml route id), cell? ([row, column] of the
prices grid), track? (index in the snapshot's tracks), via? (index)}}`. `where` takes no other key. A check cannot pass
with an error finding.

## 8. The check interface (`pcbweave/checks/`)

A check is a module in `pcbweave/checks/`, found automatically (`pcbweave.checks.discover()`, every module whose name
does not start with `_`). Adding a check is adding a file; there is no list to edit.

```python
# pcbweave/checks/pin_access.py
OWNER = "E"                          # one owner per check
NEEDS = ("pinmap", "access")         # decision kinds it cannot run without
USES = ("board",)                    # optional: decision kinds it reads when they are given
from pcbweave.checks import finding

def run(snapshot, decisions):        # snapshot: the PLANNED board; decisions: {kind: dict}, every NEEDS present
    ...
    return {"status": "fail", "summary": "3 pins without a site", "metrics": {"pins_without_site": 3},
            "findings": [finding("error", "pin_access.no_site", "A_005 has no via site", part="U201", pad=["U201", 16])]}
```

`OWNER` is a letter for the part of the tool the check belongs to, written into report.json's `owner`: `D` the report
(`pcbweave.report`), `E` the escape planner, `F` plane access, `G` the pre-routes, `I` placement, `J` the oracle.

**The snapshot a check receives is the planned board** (section 3): the exported snapshot with the decisions' pin
map, placement, assigned sites and pre-routes on it, built once per report by `pcbweave.checks.planned_board(snapshot,
decisions)` (= `planned(snapshot, **{kind: decisions[kind] for kind in PLANNED_KINDS})`). A check reads copper and
pad nets from that board and never applies a decision itself. It reads a decision only for what the board does not
hold: which copper came from which site or route (`pcbweave.snapshot.origins`), reserved sites, zones, prices, board
rules, the oracle's verdict. So the congestion and via-density maps, the cut and locked-ends checks, plane and pin
access and the report's quality figures all see the same copper.

- `pcbweave.checks.run_all(snapshot, decisions, only=None)`: plans the board once, then runs every check (or those
  named) on it; returns one report entry per check, in name order.
- `pcbweave.checks.run_planned(planned, decisions, only=None)`: the same on a board already planned from these
  decisions (the report uses it, and computes its quality figures on the same board).
- `pcbweave.checks.run_check(name, module, planned, decisions)`: one check on a planned board.

`run()` receives every NEEDS kind and those USES kinds that were given. A check returns `pass` or `fail`; if its
module does not import (a syntax error, a missing dependency), if it raises, or if it returns anything else, its
entry has status **`error`** and the error as summary; if one of its NEEDS is missing, **`skipped`**. Decisions that
cannot be put on the snapshot (`planned` refuses them: a pin map that cuts a net off its pin, a part or net the board
lacks) leave no board to judge: every check's entry is **`error`** with that reason (`pcbweave.checks.unplannable`) and
the report has no `quality`. None of these stops the report: every entry is written. Each entry is validated against
report.json's format.

Metric names that `targets.toml` refers to, reported by the check that owns them: `pin_access_missing` (E,
`pin_access`: face-changing MCU signals, and pads of fixed-pin parts' escape routes, without a via site), `plane_pads_uncovered` (F, `plane_access`: plane-net SMD
pads whose locked copper reaches no via or plated hole; the reference count is in section 11),
`zones_over_target_fill` (H, `zone_fill`), `reserved_sites_covered` (I, `reserved_sites`: reserved access sites under
a part, `pcbweave.placement.check.covered_sites`).

Decision kinds (keys of `decisions`): `board` (the loaded board.toml), `pinmap`, `access`, `zones`, `placement`,
`preroutes`, `prices`, `oracle` (loaded documents), `fanout` (`{template name: template}`), `dsn` (the **path** of a Specctra
DSN file: the router's input, for the router-input check). The technology comes from the snapshot
(`technology.resolve(snapshot["technology"])`).

**The report** (`pcbweave.report.build(snapshot, decisions)`, `python -m pcbweave.report SNAPSHOT --KIND FILE ...`)
plans the board once, runs every check on it, and puts in `quality` the via count and total track length of that
planned board (`via_count`, `track_length_mm`: its own copper, routed or locked, and the decisions').

## 9. The KiCad side

Scripts in `pcbweave/kicad/` run in KiCad's Python (3.9, has `pcbnew`; path in `pcbweave.snapshot.KICAD_PYTHON`, or
the environment variable `PCBWEAVE_KICAD_PYTHON`). They import only the standard library and `pcbweave.snapshot`,
`pcbweave.schemas.technology`. From the package's Python, use the wrappers in `pcbweave.kicad`: `available()`,
`run(script, *args)`, `write(...)`, `strip(...)`, and `pcbweave.snapshot.export(...)`.

- **export.py**: board -> raw snapshot (section 3).
- **write.py**: `SRC DST --technology T [--pinmap] [--placement] [--faces SNAPSHOT] [--access] [--preroutes]
  [--stages S]`. **Writes a new board**: DST must not exist and differ from SRC; SRC's `.kicad_pro` and `.kicad_dru`
  are copied beside DST. It gives each pin-map part's pads the nets `planned` gives them (`pin_nets`, the pin files
  found by the pin map's `pin_file`, section 5; an unused I/O pin gets no net; a net the board lacks
  is never created: the write fails, and so does a pin map that cuts a net off its pin), places parts (a part whose
  face in `--faces` differs changes face, at its new place or where it stands), adds every `assigned` access site
  (via + stub) and every pre-route track and via, all locked (polyline pieces of no length left out, `segments`),
  every pre-route keep-out as a rule area and every pre-route zone whose `stage` is in `--stages` (default
  `plane`, `PLANNED_STAGES`; `finish` after routing). It refills every zone before saving. **It only adds**:
  copper and areas already on SRC stay, so strip SRC first when parts move or the new copper replaces old (unlike
  `planned`, it does not look for equal copper already there).
- **export.py** refills the zones in memory to count `unrouted` and never saves the board.
- **strip.py**: `SRC DST tracks|unlocked|pours|rule_areas` (`pours` keeps the zones of plane layers; `rule_areas`
  removes every rule area drawn on the board, the mechanical ones and the router's edge strips included, so
  use it only when all of them come back from intents): a copy without one kind of item. One kind per process:
  a pcbnew `Remove()` leaves that Python unusable for further removals.

**Round trip** (tested): export -> strip a copy -> write back a scrambled placement (every part moved, turned and one
in three flipped) -> write the original placement, the locked vias as `access.json` and the locked tracks as
`preroutes.json` -> export: parts (positions, faces, every pad, courtyard and paste), nets, keep-outs (J202's own
included), copper zones and locked copper are identical.

Also tested: a pin map written on a stripped copy (two signals swapped, one moved to a free pin) exports as
`planned(export of the copy, pinmap=...)` in every field but `source` and `unrouted`, and a pin map naming a net the
board lacks is refused; a part
moved, turned 30 or 45 degrees and flipped lands where `apply_placement` says, with its own keep-out; a face change with no new position; a site whose `frame` is a part lands where `site_on_board` says, a
`reserved` site stays off the board, a `blind_f_in1` via comes back with span [F.Cu, In1.Cu] and its type; pre-route
keep-outs and `plane` zones are written and a `finish` zone is not. Beware: when KiCad loads a board, a via
or track that touches another net's pad can take that net (seen with a via written onto a neighbouring pin's pad), so
the net a writer gave is not proof of a clean connection: DRC or a geometry check is.

Never write into a project's KiCad files in place: work on copies.

**The finish** (`pcbweave/finish/`, the last step): a routed board to a finished one.

```
.venv/bin/python -m pcbweave.finish ROUTED.kicad_pcb -o OUT.kicad_pcb --preroutes preroutes.json --board board.toml \
    [--access access.json] [--technology baseline_4layer,small_via_050]
```

ROUTED is copied and never written; OUT and its report `OUT-stem.finish.json` must not exist, nor a KiCad lock file
beside either board. Steps, each with a pure-Python core on the snapshot (KiCad only applies and checks):
1. **trim** (`trim.py`; applied by `finish/kicad_finish.py edit`, removals in their own process): what KiCad's DRC
   calls `track_dangling` and `via_dangling` (a track end in no copper of its net; a via joined on fewer than two
   layers; zones counted by their outline less keep-outs that forbid fills), until nothing changes. A dangling via
   goes; a track keeps the stretch between its outermost joints (its joined ends and other items' anchors lying on
   it). Locked copper is removed only when it is an unused way out: an `access.json` site of owner `escape` or
   `plane` (its via, then its stub; a lane's stub, back to what the router joined). Pre-routes, `preroute` sites and locked copper no decision names are left and
   reported; without `--access` no locked copper is removed.
2. **widen** (`widen.py`; applied by `finish/kicad_finish.py edit` with `set_width`): every narrow run the width
   check reports on a current-carrying net (below), and every run the router laid below its class's width on any
   other net (`widths.shrunk`), is widened as a whole, all its tracks to one width: its class's where the kernel finds every
   piece legal under KiCad's rules (rule set `drc`, the board's pad clearances included, its own net no obstacle, and
   the other nets' runs widened before it at their new width), else the widest legal step of the ladder below the
   class's width (`LADDER_STEP`), else as it was. Each run is reported: what it was, what it became, what blocks the
   class's width.
3. **pours**: the `finish` zones of `preroutes.json` through the writer (`--stages finish`), every zone refilled.
4. **stitching** (`stitch.py`): each `stitching` intent's grid points where the kernel (rule set `plan`, the poured
   board) allows a via of its type, where the net's fill (`finish/kicad_finish.py fills`: KiCad's filled polygons)
   holds the via's whole disc on an outer layer and on two layers at least, its centre keeps `COURTYARD_MARGIN`
   outside every courtyard, and no other net's fill lies within the
   via's radius and clearance on a layer it spans; written as locked vias through the writer.
5. **checks**, printed in one screen and written to the report: KiCad's DRC (errors and warnings, as a campaign runs
   it) before and after, by type, and the after findings; per-net `unrouted` before and after; the trim's record,
   with any net whose connections it changed (must be none); the stitching per intent (grid points legal, placed,
   without fill, near another net) and how many of its vias KiCad finds dangling; track widths (`widths.py`: every
   track of a `Power`-class net at its class width, except neck-downs: a narrow run that ends in a pad of its net
   and is at most `NECK_MAX_LENGTH` long, a pad or via ending a run; every track of any other net at the
   technology's `min_track_width` or more); quality (vias, tracks, total track length).
   `done` is true only with DRC at 0 errors, 0 warnings, 0 unconnected, no narrow run and no connection changed by
   the trim; the command exits 1 otherwise.

The report (`pcbweave-finish/1`, for people and campaigns; no schema file yet): `schema`, `board`, `source`,
`technology`, `seconds`, `done`, `problems` (lines), `trim` (`removed_vias`, `removed_tracks`, `shortened`, `left`,
`connections_changed`), `widen` (per run: `net`, `layer`, `at`, `length`, `was`, `became`,
`class_width`, `least`, `blocked_by`), `pours` (`zones`, `layers`), `stitching` (`intents`, `placed`, `dangling_after_fill`), `drc`
(`before`, `after` as `{"errors": {type: n}, "warnings": {type: n}, "unconnected": n}`, `after_items`), `unrouted`
(`before`, `after`), `track_widths`, `current_paths` (`paths`: per declared path `net`, `width`, `pads`, `joined`, `pieces`; `open`), `quality` (`before`, `after`).

## 10. From a snapshot to a placer problem (for placement)

The mapping placement implements (`pcbweave-placer/1`, `docs/placer/problem-format.md`). Inputs: the snapshot
(with the pin map on it, `planned(snapshot, pinmap=...)`: the pads' nets are the airwires; the command line takes no
`--pinmap` yet, section 3), board.toml, `zones.json`,
`access.json`, `preroutes.json`, `prices.json`. Placement keeps the copper decisions as files rather than on the
board: it must tell which locked copper joins a part it moves (row 5 below).

| the placer field | from |
|---|---|
| `parts[ref].side`, `x`, `y`, `rot`, `fixed` | the part's `face`, `x`, `y`, `rotation`, `fixed` |
| `parts[ref].both_faces` | `through_hole` |
| `parts[ref].geom` per quarter turn | the courtyard and pads put on the board at that rotation (`local_to_board` with x = y = 0); `copper_other_face` from pads with `other_face` or on the other outer layer |
| `parts[ref].pad_numbers`, `pad_nets` | the pads' `number`, `net` |
| `groups.island` | the part's `island` (board.toml) |
| `outline` | `outline`; `cutouts` and keep-outs below are obstacles |
| `obstacles[face]` | (1) snapshot `keepouts` that forbid `footprints` on the face's outer layer, board-drawn and part-owned alike (polygons: as rectangles they cover, or as the placer polygons when it takes them); (2) `cutouts` on both faces; (3) board.toml `[[keepouts]]` boxes, moved to their part's position; (4) each fixed part's courtyard on the faces it occupies; (5) locked copper of `preroutes.json` and assigned `access.json` sites: a track grown by `width / 2 + preroute_clearance` on its layer's face (inner layers: none), a through via grown by `diameter / 2 + preroute_clearance` on both faces, a blind one on its top face; (6) each `escape_band` around its part's courtyard, on the part's face |
| `reserved` (new, optional) | `{"F": [[x, y, r], ...], "B": [...]}`: the circles of every `reserved` access site (assigned ones are obstacles, 5), `pcbweave.snapshot.site_discs`: for a via one at `site_on_board`, `r` = the via type's diameter / 2 + the clearance of the site's net class (for a site with `net` null: the largest class clearance of the technology), on both faces for a through via, on its top layer's face only for a blind one; for a lane, circles along its stub (`LANE_DISC_STEP` half widths apart) covering the stub grown by that clearance, on its layer's face. A site on a part that moves is carried by it (`geom[rot].reserved`) |
| `prices` (new, optional) | `prices.json`'s `F.Cu` and `B.Cu` `price` arrays with its `origin`, `cell`, `shape`; their weight in `rules.price_weight` (a named constant of `pcbweave.placement`) |
| `springs` | board.toml `[[serves]]`: the capacitor `part` held at the `pin` pad (`hold_at_pin`), weight `spring_weight` |
| `rules.spring_weight` | `[placement] spring_weight` |
| `rules.net_weights` | `[{"touching": [placement] external_parts, "factor": external_net_weight}]` |
| `rules.group_levels` | `["island"]` |
| `rules.separation` | board.toml `[[separation]]`: the parts of the `dirty` islands keep `range` from those of the `fragile` ones |
| `grid`, `gap`, `edge_margin` | `[placement] grid`, `gap`, `edge_margin` |
| rows | board.toml `[[rows]]` (order, axis, pitch): the placer has no row term; placement places a row as one block, in order, or reports it |
| per zone | a sub-problem per `zones.json` zone: its islands' free parts, their `side` = the zone's `face`, the zone's polygon as the outline, `edge_margin` = `[placement] zone_margin`; the other zones' placed parts become fixed |

## 11. Fixtures (`fixtures/`, see `fixtures/README.md`)

| Fixture | What it is |
|---|---|
| `board1/` | board1's `board.toml` (its paths pointing into the fixtures), its netlist `net.net` and mechanical export `mechanics.json`: what `pcbweave.kicad.create` needs |
| `board1_planned/` | board1's board as the flow plans it (rev_d, `pcbweave.flow plan --until escape`): `snapshot.json` (the board before any decision), `pinmap.json`, `access.json` (the first escape pass and the sites the fixed-part intents reserve) and `preroutes.json` (the intents between fixed parts): the decisions the floor plan reads; its acceptance runs on them |
| `board1_rev_c/` | board1 routed at rev_c (`unrouted`: A_005 2, A_006 1, S_113 2): `snapshot.json` and its migrated decisions `placement.json`, `access.json` (87 locked vias that serve pads), `preroutes.json` (the other locked copper, 90 of 105 items tagged with their route), `pinmap.json`, `zones.json` (the hand-drawn floor plan with its measured fill), and the board itself (`board1_rev_c.kicad_pcb` with its project files) for the KiCad tests |
| `board1_rev_b/` | board1 routed one step earlier (8 unrouted, before the GND fan-out rework) |
| `board1_rev_a/` | board1 placed and unrouted (no copper) |
| `board1_placed/` | rev_c with every track and via removed (the placer's strip) |
| `board2/`, `board2_placed/` | the second board routed (0 unrouted; the board itself, `board2.kicad_pcb` with its project files, for the frame-rule test), and stripped: the held-out board (no `board.toml`, islands null) |
| `router/` | **the recorded router input**: `board1_unrouted.dsn` and `freerouting.log` are a recorded router run (Freerouting 2.5.0 reports 124 clearance violations in the loaded design, then 22 auto-routing passes, 57 left), and `snapshot.json` is the board saved with them (board1 at rev_c, prepared up to the router: same placement as rev_c, 183 locked tracks, 99 locked vias). Exported again from that board, the DSN differs only in its clearances: the recorded one has 0.2 mm (0.05 smd-smd), the board's project 0.15 (0.0375): the router saw a larger default clearance than KiCad's rules, a finding for the router-input check |
| `synthetic/` | four 20 x 20 mm boards: `qfn16_lower_face`, `plane_pads` (with a cut-out), `locked_wall`, `overfull_zone` (+ `overfull_zone.zones.json`); format examples `qfn16.fanout.json`, `prices.json`, `report.json`, `campaign.json`, `oracle.json` |
| `footprints/` | the custom footprints that board1 and the second board use (`custom.pretty`; `routed/fp-lib-table` names it) |
| `targets.toml` | the measurable goals in the `targets.toml` format |
| `invalid/` | `board_copper_coordinates.toml`, which must be rejected |

**Plane-access baseline** (plane access's target "0 GND pads without a via"). The count: a plane-net SMD pad is
*uncovered* when its locked copper (overlapping pads of its part, locked tracks and vias joined end to end or ending
in a pad, on shared layers) holds no via and no plated hole, so only the router can take it to the plane.
`tests/contracts/test_additions.py plane_pads_uncovered` is the reference. It gives **26** on the locked copper of
board1 at rev_b and **6** on the recorded router input of rev_c (C105.2, C214.2, C231.2, D103.1, Q303.1, R315.2).
The router input of rev_c has 6 such pads, all
six without any locked copper; rev_b's prepared board is not kept, only its routed one (26). This count, on these
fixtures, is the baseline plane access's target is measured against.

## 12. Environment and tests

```
cd pcbweave                # the tool's folder
uv venv --python 3.13 .venv && VIRTUAL_ENV=$PWD/.venv uv pip install -e ".[dev]"
.venv/bin/python -m pytest -q tests                  # tests marked kicad skip when KiCad is not installed
```

Dependencies: numpy, OR-Tools, jsonschema (validation), pytest (dev). Each module's tests live in
`tests/<module>/` and run on the synthetic snapshots without KiCad.

## The flow: one command from intent to a planned board

```
.venv/bin/python -m pcbweave.flow plan BOARD.toml -o WORK [--given KIND=FILE ...] [--from STEP] [--until STEP]
.venv/bin/python -m pcbweave.flow board WORK -o OUT.kicad_pcb
```

`plan` builds an empty board from the intent (`pcbweave.kicad.create`), exports its snapshot and runs the steps of
`pcbweave/flow/steps.py` in order: floorplan, reserve (the intents between fixed parts, derived before anything is
placed), escape, place, preroute, settle, plane, oracle, report. The module text of `pcbweave/flow/__init__.py`
says what each does and writes. It exits 1 when a step failed.

`WORK` holds:
- `base.kicad_pcb` and `snapshot.json`: the board with no decision applied;
- one file per decision kind (`zones`, `pinmap`, `access`, `placement`, `preroutes`, `prices`, `oracle`), each
  replaced by the step that owns it, and `report.json` / `report.md`;
- `flow.json`: one record per step run: `{"step", "status": "ok" | "problems" | "given" | "failed", "seconds",
  "summary", "problems": [...]}`. A problem is something a step could not do within its rules; it is recorded and the
  flow goes on. A failure is a step with no usable decision (no escape plan at all; a part that cannot be placed
  legally after the floor plan's re-plans): the flow stops;
- `notes/<name>.json`: what steps measured on the way and no later step reads (`placement`: every placement's
  zones, passes, fit verdicts and feedback, with the step it followed). It is what explains a decision afterwards.

`--given KIND=FILE` hands a decision in instead of computing it (a hand placement, a hand floor plan): a step whose
outputs are all given does not run, a given placement is never placed again, and a given floor plan is never
re-planned. `--from STEP` takes up the decisions an earlier run left in `WORK`.

`board` writes the planned board for the router: the base board with the pin map, placement, `assigned` sites, the
pre-routes and the plane zones. `reserved` sites (among them the open lanes) and `finish` zones are not on it.

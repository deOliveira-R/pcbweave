# The board model: physical, mathematical, and the way between them

Status: written as the design of the compiled core, and brought up to date when the core was built (`core/`, in Rust;
`pcbweave/topo/core.py` is the way to it). What is still **to build** says so.

Why it is written down: the router works on one description of a board and KiCad on another. Both exist and so do the
ways between them, but what the two owe each other is spread over the module texts and only partly tested. The core had
to be built to a definition.

## 1. The physical board

What is there, and where. It is what KiCad reads, what is made, and what the rules are judged on.

- Coordinates are whole numbers of 1 nm, as in KiCad. The snapshot (`schemas/snapshot.schema.json`) writes them as mm
  with six decimals, which is the same thing.
- **Copper** is a *core* (a point, a line or a polygon) grown by a radius: a round pad is a point, a track a line, a
  rectangle with round corners a smaller rectangle.
- Every copper has a net (or none), a clearance and the layers it is on. Board edge and holes are *rims*: no net,
  their own clearance.
- **Legal** means: copper of different nets is at least the larger of the two clearances apart, and at least its
  clearance from every rim. **Whole** means: every net's copper is one connected piece.

## 2. The mathematical board

What is decided, and nothing else: on which side of each obstacle a wire passes, and in what order wires lie.

- **A layer is a flat region with holes in it**, the obstacles. Two lines with the same ends are the same *way* when
  one can be slid into the other without passing over an obstacle (a homotopy class).
- **The mesh names the ways.** Every mesh point is a point of an obstacle's or a rim's outline, and every outline side is
  a mesh side (a constrained Delaunay triangulation). A way is then the list of mesh sides it crosses. With no side
  crossed twice in a row, and the first and last side given, that list is unique: one way, one list. (Points that belong to nothing exist only while a
  via is being planted.)
- **A wire** is such a list, with a net, a connection, a width and a clearance. It has no coordinates.
- **A layer's state** is, for every mesh side, the crossings on it in order. The orders agree inside every triangle,
  which is the same as saying that no two wires cross.
- **A region** is what is left of a triangle between its wires: a band round a corner, or the centre. Where a via
  stands is a region on every layer, not a place.
- **A via** is the same small obstacle planted in every layer. It is what joins the layers into one board.
- **A connection** is wires and vias in a chain from one copper of a net to another.

### Room

A *cut* is a straight line between two obstacles. It has a capacity, its length. The wires that must cross it need
their widths and the clearances between them and to both ends. A state has room when no cut is asked for more than it
has. That is needed. That it
is also enough (every cut has room, so a legal drawing exists) is published for models of one layer; the names to
start from are Cole and Siegel, Leiserson and Maley, and Maley, given from memory and not read for this. Whether it
carries over to round corners and wires of different widths is open (ROUTER_NOTES, open item 8), and nothing here
rests on it.

**Today** three kinds of cut are asked: every mesh side, every mesh corner to the wall facing it, and any other cut, from a
corner to a corner or to the inside of a wall, once a drawing has fallen short on it. So "has room" is a claim and not a proof.

## 3. The ways between them

| Way | From, to | Today |
|---|---|---|
| **embed** | obstacles to an empty mathematical board | `topo.board`, `layer`, `mesh` |
| **follow** | drawn tracks to wires: the sides a track's middle line crosses, tidied | `topo.follow` |
| **draw** | wires to copper: each wire the shortest line of its way that keeps its distances | `topo.draw` |

Many drawings have the same mathematical board. `follow` forgets which of them it was given; `draw` picks the shortest.

### The laws

They are what "the two descriptions understand each other" means. Each becomes a test that runs on the fixtures, on
made-up boards, and on the benchmark.

1. **Nothing decided is lost.** The drawing of S passes all copper of other nets, and every rim, on the side S says.
   *Holds today* (`topo.laws.strays`): on made-up boards with vias and branches, and on 2,010 wires of four benchmark
   boards late in their runs. It is not `follow(draw(S)) = S` list for list: in about half of the wires the line leaves
   its pad by another side than S names, or crosses a pad of its own net, where a wire may lie. S names more than it
   decides there. A branch is drawn only as far as the wire it joins, and is judged together with that wire.
2. **Drawing only tightens.** For a legal drawing D, `draw(follow(D))` has the same wires in the same ways, is legal,
   and is no longer than D (up to the arc's sag and what a drawing may fall short by, both named constants).
   Holds on made-up boards as the router leaves them; *not true today* for every board: see law 4.
3. **Room means copper.** If no cut of S is short, `draw(S)` is legal. *Not true today* for the cuts that are not asked. Every
   drawing that breaks it is recorded with the cut that was missing; the count is a measure of the model. On 40 made-up
   boards 13 of 106 drawings with room in every place asked fell short. In 12 of them a cut from the corner of a pad to the
   middle of the board's edge, across several triangles, is too full (two wires where there is room for one); the sketch
   then asked only for the cuts between two mesh points and, inside one triangle, from a corner to the wall opposite. Such cuts
   explain 166 of the 236 short places no known cut did. They are asked now once a drawing falls short there (the counts
   below are from before that).
   Real boards are different. In the 120 benchmark runs, before any of the mendings here, 557 short places were at a cut the
   router knows how to find and 4,738, in 45 of the runs, at none; there it only makes the neighbourhood dearer. On the two
   boards with most of them (one order) the cut to a wall explained 8 of 203. Most on the first were the drawing's fault: a
   push was kept for the first piece that came too near and not for the next (*mended*: 123 places fell to 12). On the
   second, 18 of 80 are cuts between two points further apart than the router looks, and 54 are not explained.
   With the mendings the 120 runs have 466 short places at a known cut and 1,374, in 39 of the runs, at none.
   *How many are cuts not asked* is bounded, not settled. At each of those places the fullest straight cut between two
   coppers was sought (their nearest points, corners or the middle of a wall, within 3 mm, crossing no other copper,
   the drawn wires across it counted). With every drawn wire counted, 916 of the 1,374 are at a cut too full: a
   ceiling, since a wire that ends on one of the cut's own coppers need not cross it and the routability theorem does
   not count it. With every wire of the two coppers' nets left out (more than the theorem leaves out, so a floor; the
   five boards that have 1,276 of the places): 296 at a cut too full, 239 of them from a corner to a wall (the sketch
   asks that only inside one triangle; whether these are inside one was not checked) and 51 between two mesh points
   where the sketch counts fewer wires than are drawn across. About 560 are at a cut that is too full only with the
   wires of its own coppers' nets counted, about 250 have room in every cut either way, 164 have no wire across any
   cut. The 560 suggest wires drawn out of their own copper on a side with no room, where the sketch names no side
   (law 1); that is a guess until it is measured (does the short wire end on one of the cut's coppers, and how far
   from that end is the short place). The other 410 are not explained.
   What the sources state (Gao and others 1988, Dai, Kong and Sato 1991 and Dai, Dayan and Staepelaere 1991 read; Leiserson
   and Maley 1985 and Maley 1990 only as others quote them): a layer can be routed if and only if every straight cut
   between two features that see each other has room, a cut ending on a corner or inside a wall; crossings at a cut's
   own ends do not count. No source says the sides of a triangulation are enough: the rubber-band router calls them a
   good approximation, and Yu and Dai 1997 show the cuts that must be asked are in general not planar. The proofs are
   for wires of one width and features that are points; unequal widths are asserted, not proved, and a terminal is
   required to be as wide as its wire, which a fine pad is not.
4. **Legal copper has room.** If D is legal, `follow(D)` is short on no cut. *Not true today* for every board: it held on
   264 layers of one project's boards, and 11 of 171 layers of another set were refused, for pieces drawn short or 2 to
   5 places too full; by the rules as the router asks them now 1 is, for one place (ROUTER_NOTES, open item 11). The 11,
   looked at one by one:
   - 7 were refused only by our own margin. Every clearance was asked 0.005 mm larger than the rule, and the router that made
     them had used a gap to the last hundredth. *Mended*: the margin is gone (ROUTER_NOTES, "What copper may do by KiCad's
     law"), and all 7 are taken as they stand.
   - 3 had a wire wider than the copper it ends on (0.375 mm on a stub of 0.2 mm). Its round end stands 0.09 mm outside
     the stub, and the next net's wire kept its distance from the stub only. *Mended*: where a wire ends it now pushes
     its neighbours in the drawing. The sketch's room rules do not know of that end yet, so where there is no room for it only
     the drawing finds out. One of the three still has a corner 0.008 mm too full, where a wire passes a via that faces
     the pad another wire ends on: the one that is still refused. Not explained.
   - 1 had two wires side by side up to 0.04 mm too near each other, with room beside them. *Mended*: the drawing kept a
     push for one guessed crossing, the middle of the piece that came too near, and passed it over on a long piece.
   So law 4 is to be read with the rules the copper was made by.
5. **A trial undone leaves nothing.** *Holds today*: after every refused try on made-up boards (`tests/topo/test_moves.py`),
   and after 180 refused trials of an earlier router on three benchmark boards.
   After a trial is rolled back, everything a decision can read is equal to what it
   was, bit for bit: meshes, obstacles, wires, prices, vias, the count of rips. (Only memories of work done may differ.
   Taking a via out with `uproot` is a move and not an undoing: the wires are the lines they were, the numbers of the
   points are not.) One thing stays on purpose: a try of the one move that the drawing refuses leaves the gaps where it fell
   short, now known to be full (`core/src/moves.rs`). They are true of the copper that stands, and the board that stands has
   room at each of them by its own count, so it stays legal.

All but law 3 have tests on made-up boards (`tests/topo/test_laws.py`, law 5 `test_moves.py`). Where a law fails on a real board, the failure is
written here with its cause before the core is built on it. 

**The judge does not change**: the geometry kernel and KiCad decide whether copper is legal, not the model.

## 4. The state in memory

One owner, the Rust core. The state is a set of flat tables; a thing is a row and is named by its number. No pointers and
no text inside: names of nets and connections are numbered once, at the border.

| Table | A row holds |
|---|---|
| points | x, y in nm; the coppers it belongs to; how far it stands outside the true copper |
| triangles | three points, three sides, the obstacles that fill it (none: free) |
| sides | two points, the triangle on each hand, whether it is an outline's, its length |
| crossings | for each side, the wires on it in order |
| wires | net, connection, width, clearance, the list of sides |
| obstacles | net, clearance, kind, core, radius |
| vias | connection, place, and its points on each layer |
| prices | history of places, rips of connections, charges on sides |

- **Positions are whole numbers; measures are doubles.** Lengths, room and prices are computed in the same order of
  operations as in Python, with Python's own `hypot` and `sum` written again in Rust. On 400,000 random cases the two agree
  to the last bit, and a replay of 159 searches
  from the early part of one run gives the same ways, costs and number of steps.
- **Order is part of the state.** Where the Python walks a dict in the order things were put in and the result
  depends on it, the core keeps that order explicitly: where a walk round a point starts (`Mesh.around`), the sides a
  search sets out from (`Layer.ends`), and the order in which sides were first crossed, which one step of the drawing
  reads. No hash table's own order reaches a decision; one place of the Python did walk a set (the cuts learned in a round)
  and now walks them as they were found.
- **Rows.** Points keep the numbers Python gives them, because numbers decide things (a side runs from its smaller number, a
  triangle starts at its smallest), so a point of a via that was taken out is not used again. Triangles and sides have
  rows of the core's own, used again. Using points again is a change of its own, judged as one.
- **Python reads, it does not write.** After a call that changes the board, the whole state is written back into the Python
  sketches, so the final drawing, the pictures and the tests read the board as it is.

## 5. The moves

The only ways to change a state. Each leaves every rule of section 2 true, or fails and changes nothing.

| Move | What it does | Today |
|---|---|---|
| add wire | puts a wire in along a list of sides, in a slot of the first | `Sketch.add` |
| remove wire | takes it out; its neighbours close up | `Sketch.remove` |
| widen | gives a wire another width | `Sketch.widen` |
| plant | puts an obstacle (a via) in a region, under the wires | `remesh.plant` |
| uproot | takes it out again | `remesh.uproot` |
| watch cut | makes a straight cut a place that is tested and priced | `Sketch.cut` |
| price | changes a history, a rip count or a charge | the negotiation |

Inside plant and uproot are the mesh's own steps (a point in, a point out, a side turned), each of which carries the wires
along (`remesh`). They are not offered outside the core.

**Undo.** A trial keeps a copy of the board and, if refused, goes back to it. The design had a journal here (write down what
a move overwrites, play it back). The copy needs no bookkeeping inside the moves, and was fast enough when measured: a pass of
758 trials on the slowest of nineteen boards fell from 658 s in Python to 17 s with it. A journal is worth building only where
a profile shows the copying.

**The one move** (`core/src/moves.rs`), which follows the first fill, is made of these: a few connections taken
out (their wires removed, their vias uprooted, and with a via whatever else ended on it), put in again, and undone where
the board does not cost less. What a net is there, and how long a way, is told in `pcbweave/topo/README.md`.

**Asking** changes nothing and needs only a frozen state: search, room, draw, check.

## 6. Several cores (to build)

Rule: **the result is the same for any number of cores.** Work may be done at the same time; decisions are taken in the
order one core would take them.

- **Whole runs side by side** (orders, boards): as today, one core each. Always the best use when there are many runs.
- **Tries of the one move.** A try is take out, search, draw, compare, and most are refused: 89 of 100 in 146 runs of the
  benchmark. So the next N are tried at once, each on its own copy of the board. The first in order that is kept is kept;
  what was tried after it on the old board is thrown away and tried again. The copper is that of one core. Reckoned from the
  logs of those runs, 4 at once need 3.3 times fewer rounds and 8 at once 5.2 times (ROUTER_NOTES, "Where the time goes").
- **Searches of the negotiation.** Each changes the board for the next, so they are tried ahead in the same way: a search
  notes the triangles and prices it read, and its result stands if none of them has changed when its turn comes. What this
  gains is not known and is measured before it is built.
- **How copies stay equal.** Every worker has a whole board of its own and makes the kept moves on it again.
  Nothing that changes is shared, so there are no locks. A board is about 0.3 to 2 MB as tables (reckoned from the rows
  of three benchmark boards; about 9 MB late in the slowest one's run, nearly all of it points no longer in use).

Two moves made at once on one shared board are left out on purpose: the result would depend on which came first.

## 7. Files

- **The snapshot stays JSON.** It is the physical board, for exchange: people, KiCad's Python and the schema read it. Reading
  it takes 0.4 to 3 ms a board on the benchmark (30 ms for all twenty), against seconds to an hour of routing.
- **A saved state** (ROUTER_NOTES, open item 4) is the tables of section 4 as they are, one numpy array each in an
  uncompressed `.npz`, with a version and the snapshot's hash. It loads by copying, not by parsing, and needs no new
  dependency. It is a working file for probing and resuming, not for exchange: a new version of the core may refuse it.

- **Pictures** are made from the tables and never read back. First SVG, which any browser opens: the mesh, the wires, the
  vias and the places short of room. Then VTU, the mesh format ParaView reads, one file a step, so that a run can be
  played and coloured by room, price or order.

## 8. How it is built

The whole negotiation is in the core: mesh, layers, wires, vias, search, drawing, checks, prices.
It was moved at once and not in steps, because a profile showed the search and the drawing sharing the time in proportions
that change from board to board, and because a state that lives on both sides has to be handed over at every step.
Python sets the board up, hands it over once, and draws the result. Of the setup, the core also builds each layer
(`core/src/lay.rs`, as `Layer.__init__`) and finds where a via may stand (`core/src/ground.rs`, as `via.Ground.sites`
with the kernel's rule for a via); the board's items are still made in Python.

- **The Python router stays as the reference for the first fill.** It is what the core must do there, and what runs, as far
  as it goes, where the core is not built: the board is then what the first fill makes it. `tests/topo/test_core.py` fills
  small crowded boards with both and compares the whole state after every step. On the benchmark the core gave the copper of
  the Python router on all 120 runs (twenty boards, six orders), to the last bit, also between macOS on arm64 (the core) and
  Linux on x86-64 (the Python).
- **The one move has no Python twin**, by decision (December 2026): a second copy proves that two programs agree, at the price
  of writing everything twice. It is held to laws instead, checked with the Python drawing, checks and kernel, which know
  nothing of it (`tests/topo/test_moves.py`).
- **The border** is a plain C library with JSON across it (`core/src/ffi.rs`, called with `ctypes`): it does not depend on the
  version of Python, and numbers come back exactly. `PCBWEAVE_CORE=off` chooses the Python router.
  After a call that changes the board Python's copy is brought up to date. Of each layer the core tells only the fields
  whose text differs from what it last told: nothing has to say which move changes which field.
- **Building it**: installing the package builds it on the machine (`setup.py`); after a change of it, `cargo build --release` in
  `core/`. A library in the source tree carries a hash of the sources it was built from (`core/build.rs`), and one that
  is older than the sources beside it is refused, as is any library that speaks another border than the package
  (`PROTOCOL`): the Python router in its place would hide that the core was not run. Ready-built files for each kind of machine would need a service that builds them, and few machines use it yet.
- KiCad's own Python (3.9) imports some modules of this package. None of them may load the core.

## 9. Open questions

- S names the side of its own copper a wire ends on, and the drawing is free to take another. Should the model leave it open?
  Then the same board would have one description where it now has several.
- Which cuts are enough for law 3, and can they be listed from the mesh instead of found by drawings?
- The drawing uses sines, cosines and arc tangents, which differ in the last bit between machines' libraries. The core
  calls the same library functions Python does, and the copper has been the same on every machine compared so far. A
  library of our own would be a change of its own, judged as one.

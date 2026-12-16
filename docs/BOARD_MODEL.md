# The board model: physical, mathematical, and the way between them

Status: design, written before the compiled core is built to it. Each statement says whether it holds **today** (in
the Python router) or is **to build**.

Why it is written down: the router works on one description of a board and KiCad on another. Both exist and so do the
ways between them, but what the two owe each other is spread over the module texts and only partly tested. The core
moves to Rust, and it has to be built to a definition.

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

**Today** three kinds of cut are asked: every mesh side, every mesh corner to the wall facing it, and any other cut once a
drawing has fallen short on it. So "has room" is a claim and not a proof.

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
   and is no longer than D (up to the arc's sag and the surplus on the clearances, both named constants).
   Holds on made-up boards as the router leaves them; *not true today* for every board: see law 4.
3. **Room means copper.** If no cut of S is short, `draw(S)` is legal. *Not true today* for the cuts that are not asked. Every
   drawing that breaks it is recorded with the cut that was missing; the count is a measure of the model. On 40 made-up
   boards 13 of 106 drawings with room in every place asked fell short. In 12 of them a cut from the corner of a pad to the
   middle of the board's edge, across several triangles, is too full (two wires where there is room for one); the sketch
   asks only for the cuts between two mesh points and, inside one triangle, from a corner to the wall opposite. Such cuts
   explain 166 of the 236 short places no known cut did.
   Real boards are different. In the 120 benchmark runs, before any of the mendings here, 557 short places were at a cut the
   router knows how to find and 4,738, in 45 of the runs, at none; there it only makes the neighbourhood dearer. On the two
   boards with most of them (one order) the cut to a wall explained 8 of 203. Most on the first were the drawing's fault: a
   push was kept for the first piece that came too near and not for the next (*mended*: 123 places fell to 12). On the
   second, 18 of 80 are cuts between two points further apart than the router looks, and 54 are not explained.
   With the mendings the 120 runs have 466 short places at a known cut and 1,374, in 39 of the runs, at none.
4. **Legal copper has room.** If D is legal, `follow(D)` is short on no cut. *Not true today* for every board: it held on
   264 layers of one project's boards, and 11 of 171 layers of another set are refused, for pieces drawn short or 2 to
   5 places too full (ROUTER_NOTES, open item 11). The 11, looked at one by one:
   - 7 are refused only by our own margin. Every clearance is asked 0.005 mm larger than the rule (`board.SURPLUS`), and the
     router that made them had used a gap to the last hundredth. With no margin they have room and their drawings are clean.
   - 3 had a wire wider than the copper it ends on (0.375 mm on a stub of 0.2 mm). Its round end stands 0.09 mm outside
     the stub, and the next net's wire kept its distance from the stub only. *Mended*: where a wire ends it now pushes
     its neighbours in the drawing. The sketch's room rules do not know of that end yet, so where there is no room for it only
     the drawing finds out. One of the three still has a corner 0.008 mm too full, where a wire passes a via that faces
     the pad another wire ends on. Not explained.
   - 1 had two wires side by side up to 0.04 mm too near each other, with room beside them. *Mended*: the drawing kept a
     push for one guessed crossing, the middle of the piece that came too near, and passed it over on a long piece.
   So law 4 is to be read with the margin the copper was made with.
5. **A trial undone leaves nothing.** *Holds today* (`topo.laws.state`; 180 refused trials on three benchmark boards).
   After a trial is rolled back, everything a decision can read is equal to what it
   was, bit for bit: meshes, obstacles, wires, prices, vias, the count of rips. (Only memories of work done may differ.
   Taking a via out with `uproot` is a move and not an undoing: the wires are the lines they were, the numbers of the
   points are not.)

All but law 3 have tests on made-up boards (`tests/topo/test_laws.py`). Where a law fails on a real board, the failure is
written here with its cause before the core is built on it. 

**The judge does not change**: the geometry kernel and KiCad decide whether copper is legal, not the model.

## 4. The state in memory (to build)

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
  depends on it, the table keeps that order explicitly. The rule is that no hash table's own order reaches a decision.
  Whether the Python keeps to it is not known yet: step 1 goes through every module for it. Two places are known where an
  order decides: where a walk round a point starts (`Mesh.around`), and the sides a search sets out from (`Layer.ends`).
- **Rows are used again.** Today a point of a via that was taken out keeps its number for good: late in a run of the
  slowest board the mesh had 169,000 points for 10,000 triangles, and every copy of the board carried them. But numbers
  decide things (a side runs from its smaller number, a triangle starts at its smallest), so a point that takes an old
  number can change a tie and with it the copper. First build: the same numbers as Python, and undo that does not copy.
  Using rows again is a change of its own, judged as one.
- **Python reads, it does not write.** It gets a frozen, read-only state as numpy arrays. A live view of tables that are
  being changed is not offered: it could see half a move.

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

**Undo.** Every move writes what it overwrote in a journal. A trial marks its place in the journal and, if refused,
plays it back from there: the cost is what the trial changed. Today the whole weave is written out and read back for
it; on the benchmark's slowest board that was 516 s of a profiled run of 6276 s.

**Asking** changes nothing and needs only a frozen state: search, room, draw, check.

## 6. Several cores (to build, after the core is right on one)

Rule: **the result is the same for any number of cores.** Work may be done at the same time; decisions are taken in the
order one core would take them.

- **Whole runs side by side** (orders, boards): as today, one core each. Always the best use when there are many runs.
- **Trials of the descent.** A trial is take out, search, draw, compare, and most are refused: 674 of 758 on the slowest
  board. So the next N trials are tried at once, each on its own copy of the board. The first in order that is kept is
  kept; what was tried after it on the old board is thrown away and tried again. The copper is that of one core.
- **Searches of the negotiation.** Each changes the board for the next, so they are tried ahead in the same way: a search
  notes the triangles and prices it read, and its result stands if none of them has changed when its turn comes. What this
  gains is not known and is measured before it is built.
- **How copies stay equal.** Every worker has a whole board of its own and plays the journal of the kept moves.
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

Each step gives the same copper as the one before on the twenty boards in six orders, or it does not go in. The part it
replaces is deleted, so there is one router at any time.

1. The laws of section 3 as tests of the Python router, law 5 first (the trials of section 6 rest on it). What fails is
   understood first. Every walk whose order decides something is made explicit in the Python, with no copper changed.
2. Numbers, mesh, layer and wires with their moves and the journal. Checked move by move against the Python.
3. The search. (Trial: roughly 40 times quicker than Python on the replayed searches, timed on a busy laptop. The rule
   for the row of wires that keep apart on one side of copper, `Sketch.row`, is not in the trial yet.)
4. The drawing and its check.
5. The negotiation and the descent around them; then several cores.

While the state is in Rust and something around it is still in Python, every call crosses the border once for a whole
question (a search, a drawing), never for a step inside one. Handing a whole board over as Python objects is not free either, and on
many boards the drawing takes most of the time. So step 2 measures the handing over; if it costs a good part of a
drawing, the drawing moves together with the state.

KiCad's own Python (3.9) imports some modules of this package. None of them may load the core.

Two crates, a plain core and a thin layer for Python, with one test program. Before this reaches the main branch it
has to install on a clean macOS (arm64) and a clean Linux (x86-64) machine, from source or ready-built, whichever is
measured to be good enough.

## 9. Open questions

- S names the side of its own copper a wire ends on, and the drawing is free to take another. Should the model leave it open?
  Then the same board would have one description where it now has several.
- Which cuts are enough for law 3, and can they be listed from the mesh instead of found by drawings?
- The drawing uses sines, cosines and arc tangents, which differ in the last bit between machines' libraries. The copper
  has been the same on every machine compared so far; the core needs one implementation that keeps it so. First choice: the same library functions Python itself calls, so that nothing
  changes; a library of our own would be a change of its own, judged as one.

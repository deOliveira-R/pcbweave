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
  crossed twice in a row that list is unique: one way, one list. (Points that belong to nothing exist only while a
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
has. For one layer it is known that this is also enough: if every cut has room, a legal drawing exists (Cole and Siegel
1984; Leiserson and Maley 1985; Maley 1990). The exact conditions of that result, above all for round corners and wires of
different widths, are still to be checked against the papers (ROUTER_NOTES, open item 8).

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

1. **Nothing decided is lost.** `follow(draw(S)) = S`: the same wires, the same sides, the same order on every side.
2. **Drawing only tightens.** For a legal drawing D, `draw(follow(D))` has the same wires in the same ways, is legal,
   and is no longer than D (up to the arc's sag and the surplus on the clearances, both named constants).
3. **Room means copper.** If no cut of S is short, `draw(S)` is legal. *Not true today* for the cuts that are not asked. Every
   drawing that breaks it is recorded with the cut that was missing; the count is a measure of the model.
4. **Legal copper has room.** If D is legal, `follow(D)` is short on no cut. (Measured on 264 layers of one project's
   boards; to become a test.)
5. **A move undone leaves nothing.** After any move and its undoing, every table is equal to what it was, byte for byte.

Laws 1 and 2 have tests for single wires today, not for whole boards. Where a law fails on a real board, the failure is
written here with its cause before the core is built on it. Known limits to settle: wires of one net that lie on each other
(a tee), and wires that share the side of copper they end on.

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
  to the last bit, and a replay of 159 searches of one board gives the same ways, costs and number of steps.
- **Order is part of the state.** Where the Python walks a dict in the order things were put in and the result
  depends on it, the table keeps that order explicitly. No hash table's own order ever reaches a decision.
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

## 8. How it is built

Each step gives the same copper as the one before on the twenty boards in six orders, or it does not go in. The part it
replaces is deleted, so there is one router at any time.

1. The laws of section 3 as tests of the Python router. What fails is understood first.
2. Numbers, mesh, layer and wires with their moves and the journal. Checked move by move against the Python.
3. The search. (Trial: 39 to 48 times quicker than Python on the replayed searches.)
4. The drawing and its check.
5. The negotiation and the descent around them; then several cores.

While the state is in Rust and something around it is still in Python, every call crosses the border once for a whole
question (a search, a drawing), never for a step inside one.

Two crates, a plain core and a thin layer for Python, with one test program. Ready-built packages for macOS (arm64) and
Linux (x86-64) have to install on a clean machine before this reaches the main branch.

## 9. Open questions

- Does law 1 hold for tees and for wires that share an end side, or does `follow` need the state's order as a hint?
- Which cuts are enough for law 3, and can they be listed from the mesh instead of found by drawings?
- The drawing uses sines, cosines and arc tangents, which differ in the last bit between machines' libraries. The copper
  has been the same on every machine compared so far; the core needs one implementation that keeps it so.

"""Exhaustive searches over small discrete choices the annealer handles poorly: where the space is
small, trying every permutation is right (row orders, rotations of key parts).

Both work on a placed placer Board (pcbweave.placer.board.Board) and judge every candidate by the Board's own
energy (airwires, springs, bands, separation, prices) with the legality weight raised so far that an illegal candidate never wins. A turn is kept only
if it lowers the energy; a row keeps its best order. Either is undone if it leaves a part it moved illegal.

- turn_key_parts: every combination of the quarter turns of the key parts, each turned about its own centre
  (4^k candidates; key parts: the free parts with the most pads that may turn and belong to no board.toml row).
- order_row: every order of a row's members along its block (rows.py; k! candidates). A row whose order is
  mechanical (board.toml `kind = "mechanical"`) is never reordered, nor one whose members carry areas of their own
  or copper on the other face (a new order would move them, which the block's reshape does not).
"""
from __future__ import annotations

import itertools

from . import rows as R
from pcbweave.placer import metrics
from pcbweave.placer.board import Board
from pcbweave.placer.legalize import LEGAL_TOL
from pcbweave.placer.problem import net_weights

# a part with at least this many pads is a key part: ICs and transistors, not two-pad passives (chosen)
KEY_PART_MIN_PADS = 3
# at most this many key parts are turned together: 4^5 = 1024 candidates (chosen, to keep the search under a second)
KEY_PARTS_MAX = 5
# the longest row searched: 7! = 5040 orders (chosen, as above; 6! = 720 is the typical size)
ROW_MAX_PARTS = 7
# legality weight while searching: overlap or reserved area of 1 µm^2 outweighs any wiring gain (chosen)
SEARCH_LAM = 1e6
MECHANICAL = "mechanical"


def in_rows(rows):
    """Every part that belongs to a board.toml row."""
    return {r for row in rows for r in row["parts"]}


def key_parts(b, count=KEY_PARTS_MAX, min_pads=KEY_PART_MIN_PADS, exclude=()):
    """The free parts that may turn with the most pads (at least min_pads), most first, at most count, leaving out
    `exclude`."""
    ranked = sorted((i for i in b.movable if len(b.P[i]["pad_nets"]) >= min_pads and len(b.rots[i]) > 1
                     and b.refs[i] not in exclude),
                    key=lambda i: (-len(b.P[i]["pad_nets"]), b.refs[i]))
    return [b.refs[i] for i in ranked[:count]]


def _best(b, candidates, need_gain=True):
    """Try each candidate move set; commit the best one (if need_gain, only when it lowers the energy) when it leaves
    its parts legal. Returns (energy change, the committed moves or None)."""
    lam = b.lam
    b.lam = SEARCH_LAM
    best = (0.0 if need_gain else float("inf"), None)
    for moves in candidates:
        dE, _ = b.delta(moves)
        if dE < best[0] - LEGAL_TOL:
            best = (dE, moves)
    dE, moves = best
    if moves is not None:
        undo = {i: (b.x[i], b.y[i], b.rot[i]) for i in moves}
        _, cache = b.delta(moves)
        b.commit(cache)
        if any(b.violation(i) > LEGAL_TOL for i in moves):
            _, cache = b.delta(undo)
            b.commit(cache)
            dE, moves = 0.0, None
    b.lam = lam
    return dE, moves


def turn_key_parts(b, refs=None, rows=()):
    """Every combination of quarter turns of the key parts (refs, default key_parts(b)), each about its centre and
    to the rotations it may take; members of `rows` are never turned. Returns (energy change, {ref: rotation} of the
    parts turned)."""
    keep = in_rows(rows)
    idx = [b.idx[r] for r in (refs if refs is not None else key_parts(b, exclude=keep)) if r not in keep]
    centres = {i: b.centre(i) for i in idx}

    def candidates():
        for rots in itertools.product(*(b.rots[i] for i in idx)):
            moves = {i: (*b.at_centre(i, *centres[i], r), r) for i, r in zip(idx, rots) if r != b.rot[i]}
            if moves:
                yield moves
    dE, moves = _best(b, candidates())
    return dE, {b.refs[i]: m[2] for i, m in (moves or {}).items()}


def searchable(info):
    """Whether a row's order may be searched (module docstring)."""
    return (info["kind"] != MECHANICAL and len(info["members"]) <= ROW_MAX_PARTS and not R.carries(info)
            and not any("copper_other_face" in g for g in info["local"].values()))


def order_row(b, ref, info):
    """Every order of a block's members (b: a Board holding the block `ref`, info: rows.build's). Returns (energy
    change, the best order), or (0, None) when the row is not searched or no order leaves it legal; the block is
    left in the best order."""
    if not searchable(info):
        return 0.0, None
    i = b.idx[ref]
    rot = b.rot[i]
    here = (b.x[i], b.y[i], rot)
    lam = b.lam
    b.lam = SEARCH_LAM
    best = (float("inf"), None)
    for order in itertools.permutations(info["members"]):
        g = R.geometry(info, order)
        b.reshape(i, rot, g["box"], g["pads"])
        dE, _ = b.delta({i: here})
        if dE < best[0] - LEGAL_TOL:
            best = (dE, list(order))
    dE, order = best
    g = R.geometry(info, order)
    b.reshape(i, rot, g["box"], g["pads"])
    _, cache = b.delta({i: here})
    b.commit(cache)
    b.lam = lam
    if b.violation(i) > LEGAL_TOL:
        g = R.geometry(info, info["order"])
        b.reshape(i, rot, g["box"], g["pads"])
        _, cache = b.delta({i: here})
        b.commit(cache)
        return 0.0, None
    return dE, order


def refine(prob, placement, blocks=None, rows=(), key=None):
    """A placement improved by the searches: each block's order searched, then the key parts (no row's members)
    turned. prob: a placer problem; blocks: {block ref: info} of its rows (problem.build); rows: board.toml rows,
    whose members are never turned.
    Returns {"placement" (blocks expanded into their members), "score", "illegal" (members of an illegal block
    named), "rows": {name: order}, "rows_not_searched": [names], "turned": {ref: rotation}, "gain"}."""
    blocks = blocks or {}
    b = Board(prob, net_weights(prob))
    b.load_placement(placement)
    gain, ordered, skipped = 0.0, {}, []
    for ref, info in sorted(blocks.items()):
        dE, order = order_row(b, ref, info)
        if order is None:
            skipped.append(info["row"])
            ordered[info["row"]] = list(info["order"])
        else:
            gain += dE
            ordered[info["row"]] = order
    dE, turned = turn_key_parts(b, key, rows)
    gain += dE
    illegal = []
    for i in b.movable:
        if b.violation(i) > LEGAL_TOL:
            illegal += blocks[b.refs[i]]["members"] if b.refs[i] in blocks else [b.refs[i]]
    return {"placement": R.expand(b.placement(), blocks, ordered), "score": metrics.score(b),
            "illegal": sorted(illegal), "rows": ordered, "rows_not_searched": skipped, "turned": turned,
            "gain": gain}

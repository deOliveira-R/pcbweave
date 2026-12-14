"""Rows (board.toml [[rows]]): parts that stand in a line along an axis, in order, placed as one block.

A row whose parts all move in a problem becomes one placer part, its block: the members side by side along the
row's axis, each at the rotation the snapshot gives it, in the row's order (board.toml's, or one the search chose),
their courtyard centres `pitch` apart (no pitch: each next to the one before with the gap between their courtyards),
on one line across the axis. The block lists one rotation only (the placer: a part turns only to the rotations its
geom lists): the axis is in board coordinates, so a turned block would run along another axis or backwards. The
annealer therefore moves a row but never turns it, and no member turns or leaves the line. After placement the block
becomes its members again (expand).

A row of which only some parts move cannot be formed in the problem (the others stand fixed): it is reported, and its
moving members are placed as single parts.
"""
from __future__ import annotations

from .. import snapshot as S

# a block's reference: the row's name after this prefix (a colon, which no board reference holds)
BLOCK = "row:"
# a row's axis (board.toml [[rows]] axis): the direction its parts follow, in board coordinates
AXES = {"x": (1.0, 0.0), "-x": (-1.0, 0.0), "y": (0.0, 1.0), "-y": (0.0, -1.0)}
BLOCK_ROT = 0           # the one rotation a block lists: its members stand as the snapshot turns them


def block_ref(row):
    return BLOCK + row["name"]


def formed(rows, free):
    """The rows whose parts all move (their blocks are built), and the names of those only some of whose parts do."""
    free = set(free)
    whole = [r for r in rows if set(r["parts"]) <= free]
    partial = [r["name"] for r in rows if set(r["parts"]) & free and not set(r["parts"]) <= free]
    return whole, partial


def _shift(box, dx, dy):
    return [box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy]


def slots(info, order):
    """{member: (dx, dy)}: each member's footprint origin relative to the block's origin, the members in `order`
    along the axis, the row centred on the origin."""
    ax, ay = AXES[info["axis"]]
    centres, at, prev = {}, 0.0, None
    for ref in order:
        x0, y0, x1, y1 = info["local"][ref]["box"]
        half = abs(ax) * (x1 - x0) / 2.0 + abs(ay) * (y1 - y0) / 2.0
        if prev is not None:
            at += info["pitch"] if info["pitch"] is not None else prev + info["gap"] + half
        centres[ref] = at
        prev = half
    mid = (min(centres.values()) + max(centres.values())) / 2.0
    out = {}
    for ref, c in centres.items():
        x0, y0, x1, y1 = info["local"][ref]["box"]
        out[ref] = (ax * (c - mid) - (x0 + x1) / 2.0, ay * (c - mid) - (y0 + y1) / 2.0)
    return out


def geometry(info, order):
    """The block's geom at its one rotation for members in `order`: the box round their courtyards, their pads (in
    the block's fixed member order, so pad indices never change), their carried areas and other-face copper."""
    at = slots(info, order)
    boxes, pads, carried, other = [], [], {"reserved": {"F": [], "B": []}, "reserved_boxes": {"F": [], "B": []}}, []
    for ref in info["members"]:
        g, (dx, dy) = info["local"][ref], at[ref]
        boxes.append(_shift(g["box"], dx, dy))
        pads += [[x + dx, y + dy] for x, y in g["pads"]]
        for f, discs in g.get("reserved", {}).items():
            carried["reserved"][f] += [[x + dx, y + dy, r] for x, y, r in discs]
        for f, bs in g.get("reserved_boxes", {}).items():
            carried["reserved_boxes"][f] += [_shift(q, dx, dy) for q in bs]
        if "copper_other_face" in g:
            other.append(_shift(g["copper_other_face"], dx, dy))
    out = {"box": [min(q[0] for q in boxes), min(q[1] for q in boxes), max(q[2] for q in boxes),
                   max(q[3] for q in boxes)], "pads": pads}
    for k, v in carried.items():
        if v["F"] or v["B"]:
            out[k] = v
    if other:
        out["copper_other_face"] = [min(q[0] for q in other), min(q[1] for q in other), max(q[2] for q in other),
                                    max(q[3] for q in other)]
    return out


def carries(info):
    """Whether a member carries areas of its own (reserved sites or boxes): a new order would move them."""
    return any(g.get("reserved") or g.get("reserved_boxes") for g in info["local"].values())


def build(row, parts, gap, order=None):
    """A row's block: (a placer part, info). parts: the problem's parts (the placer's), members included; gap: the
    problem's gap; order: the members' order along the axis (default board.toml's)."""
    members = list(row["parts"])
    first = parts[members[0]]
    local = {ref: dict(parts[ref]["geom"][str(parts[ref]["rot"])]) for ref in members}
    info = {"row": row["name"], "kind": row["kind"], "members": members, "axis": row["axis"],
            "pitch": row.get("pitch"), "gap": gap, "local": local,
            "rot": {ref: parts[ref]["rot"] for ref in members}, "order": list(order or members)}
    x = sum(parts[r]["x"] + (local[r]["box"][0] + local[r]["box"][2]) / 2.0 for r in members) / len(members)
    y = sum(parts[r]["y"] + (local[r]["box"][1] + local[r]["box"][3]) / 2.0 for r in members) / len(members)
    part = {"side": first["side"], "x": round(x, S.DECIMALS), "y": round(y, S.DECIMALS), "rot": BLOCK_ROT,
            "fixed": False, "both_faces": any(parts[r]["both_faces"] for r in members),
            "edge_margin": first["edge_margin"], "groups": dict(first["groups"]),
            "pad_numbers": ["%s.%s" % (r, n) for r in members for n in parts[r]["pad_numbers"]],
            "pad_nets": [n for r in members for n in parts[r]["pad_nets"]],
            "geom": {str(BLOCK_ROT): geometry(info, info["order"])}}
    info["offset"] = {}
    k = 0
    for r in members:
        info["offset"][r] = k
        k += len(parts[r]["pad_nets"])
    return part, info


def blockify(prob, rows, moving, orders=None):
    """Turn every row whose parts all move into its block, in a placer problem (changed in place): the members
    leave `parts`, the block takes their pads in nets, springs, board reservations and net-weight rules. orders: {row:
    order} (default board.toml's). Returns ({block ref: info}, [names of rows only some of whose parts move])."""
    whole, not_formed = formed(rows, moving)
    blocks, pad, of_block = {}, {}, {}
    for row in whole:
        ref = block_ref(row)
        part, info = build(row, prob["parts"], prob["gap"], (orders or {}).get(row["name"]))
        for m in info["members"]:
            for k in range(len(prob["parts"][m]["pad_nets"])):
                pad[(m, k)] = [ref, pad_of(info, m, k)]
            of_block[m] = ref
            del prob["parts"][m]
        prob["parts"][ref] = part
        blocks[ref] = info
    if not blocks:
        return blocks, not_formed
    prob["nets"] = {n: [pad.get(tuple(q), list(q)) for q in pins] for n, pins in prob["nets"].items()}
    prob["springs"] = [pad.get((a, qa), [a, qa]) + pad.get((c, qc), [c, qc]) for a, qa, c, qc in prob["springs"]]
    for f, discs in (prob.get("reserved") or {}).items():
        prob["reserved"][f] = [d[:3] + [of_block.get(d[3], d[3])] if len(d) > 3 else d for d in discs]
    for rule in prob["rules"].get("net_weights", []):
        rule["touching"] = sorted({of_block.get(r, r) for r in rule["touching"]})
    prob["rules"]["pad_groups"] = [pad.get((r, q), [r, q]) + [label]
                                   for r, q, label in prob["rules"].get("pad_groups", [])]
    return blocks, not_formed


def pad_of(info, ref, index):
    """The block's pad index of a member's pad."""
    return info["offset"][ref] + index


def expand(placement, blocks, orders=None):
    """A placement with every block replaced by its members ({ref: [x, y, rotation]}); orders: {row: order} chosen
    by the search (default each block's own)."""
    out = {r: v for r, v in placement.items() if r not in blocks}
    for ref, info in blocks.items():
        if ref not in placement:
            continue
        bx, by, _ = placement[ref]
        at = slots(info, (orders or {}).get(info["row"], info["order"]))
        for m, (dx, dy) in at.items():
            out[m] = [round(bx + dx, S.DECIMALS), round(by + dy, S.DECIMALS), info["rot"][m]]
    return out


def block_at(info, placement, order=None):
    """Where a block stands (x, y) when its members stand as in `placement` in `order` (default the block's): the
    inverse of expand, read from its first member."""
    m = info["members"][0]
    dx, dy = slots(info, order or info["order"])[m]
    return placement[m][0] - dx, placement[m][1] - dy

"""Where a free part can stand: one definition for the placer's fit measure (pcbweave.placement.fit) and the floor
plan's room (pcbweave.floorplan), on the placer's own grid.

- **Ground.** The placer's Ground for a face and an edge margin: a cell (placer grid, `grid` of the problem) is
  forbidden when its centre lies outside the outline or within the margin of its edge, on a keep-out, on locked copper
  (circles and capsules), or on a fixed part's courtyard or a keep-out box grown by the placer's gap.
- **Reserved sites.** The problem's reserved discs at known places (`reserved`, access.json sites not carried by a
  moving part) are forbidden too, by the same rule as Ground's circles (a cell whose centre lies inside), except a disc
  that names a moving part as the one it serves: that part may cover it (the placer's Reservations term), so it is room.
- **Standing.** A courtyard box w x h stands on kw x kh cells (kw = int(w / grid), at least 1, as the placer's fit
  windows count them). The cells some box can cover while standing wholly on free cells, at either way round, are
  the room a zone gives those parts: a strip narrower than every box gives none.
"""
from __future__ import annotations

import numpy as np

from pcbweave.placer.ground import Ground


def forbidden(prob, face, margin):
    """(bad cells (bool array, rows = y), origin (x0, y0) of cell [0][0]'s corner, cell pitch) of a placer problem
    on one face for one edge margin: Ground and the reserved discs (module docstring)."""
    G = Ground(prob, face, margin)
    bad = np.array(G.bad, dtype=bool)
    g = G.g
    moving = {r for r, p in prob["parts"].items() if not p["fixed"]}
    discs = [d for d in (prob.get("reserved") or {}).get(face, ()) if not (len(d) > 3 and d[3] in moving)]
    if discs:
        ys = G.y0 + (np.arange(bad.shape[0]) + 0.5) * g
        xs = G.x0 + (np.arange(bad.shape[1]) + 0.5) * g
        for x, y, r, *_ in discs:
            i0, i1 = np.searchsorted(ys, [y - r, y + r])
            j0, j1 = np.searchsorted(xs, [x - r, x + r])
            if i0 < i1 and j0 < j1:
                bad[i0:i1, j0:j1] |= (xs[None, j0:j1] - x) ** 2 + (ys[i0:i1, None] - y) ** 2 < r * r
    return bad, (G.x0, G.y0), g


def cells_of(w, h, g):
    """(kh, kw): the cells a w x h box stands on (the placer's count)."""
    return max(1, int(h / g)), max(1, int(w / g))


def windows(mask, kh, kw):
    """Per anchor cell (top left), the number of True cells in the kh x kw window starting there (0 past the edge)."""
    c = np.zeros((mask.shape[0] + 1, mask.shape[1] + 1), dtype=np.int64)
    c[1:, 1:] = np.cumsum(np.cumsum(mask, axis=0), axis=1)
    ny, nx = mask.shape
    out = np.zeros(mask.shape, dtype=np.int64)
    h, w = ny - kh + 1, nx - kw + 1
    if h > 0 and w > 0:
        out[:h, :w] = c[kh:, kw:] - c[:h, kw:] - c[kh:, :w] + c[:h, :w]
    return out


def covered(anchors, kh, kw):
    """Cells covered by a kh x kw window at any anchor (the anchors dilated by the window)."""
    c = np.zeros((anchors.shape[0] + kh, anchors.shape[1] + kw), dtype=np.int64)
    c[kh:, kw:] = np.cumsum(np.cumsum(anchors, axis=0), axis=1)
    ny, nx = anchors.shape
    y, x = np.arange(ny)[:, None], np.arange(nx)[None, :]
    # anchors in rows y-kh+1..y and columns x-kw+1..x, as prefix sums shifted by the window
    s = c[y + kh, x + kw] - c[y, x + kw] - c[y + kh, x] + c[y, x]
    return s > 0


def anchors(free, kh, kw):
    """Anchor cells (top left) where a kh x kw window lies wholly on free cells."""
    a = windows(free, kh, kw) == kh * kw
    a[free.shape[0] - kh + 1:, :] = False
    a[:, free.shape[1] - kw + 1:] = False
    return a


def stand(free, windows_of_parts):
    """(cells some part can cover standing wholly on free cells, indices of the parts that stand nowhere).
    windows_of_parts: per part, the (kh, kw) windows it may take (its rotations)."""
    cover = np.zeros(free.shape, dtype=bool)
    nowhere, done = [], {}
    for k, wins in enumerate(windows_of_parts):
        found = False
        for kh, kw in wins:
            if (kh, kw) not in done:
                a = anchors(free, kh, kw)
                done[kh, kw] = a.any()
                if done[kh, kw]:
                    cover |= covered(a, kh, kw)
            found = found or done[kh, kw]
        if not found:
            nowhere.append(k)
    return cover, nowhere

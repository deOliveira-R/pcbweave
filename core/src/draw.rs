//! Copper from a sketch, and whether it is legal: `topo/draw.py` and `topo/check.py` (what a drawing is, and why it is
//! repeated, is told there).
use crate::board::{Join, Layer, NONE, Ob, W, X, inside};
use crate::num::{P, dist, foot, hypot, max, min, point_segment, rem, round6};
use rustc_hash::{FxHashMap, FxHashSet};
use std::f64::consts::PI;
use std::sync::Arc;

const ARC_SAG: f64 = 0.001;
const ARC_STEP: f64 = 15.0 * (PI / 180.0);
const END_INSET: f64 = 0.5;
const WALL_HALVINGS: usize = 30;
const INSET_HALVINGS: usize = 12;
const SAME: f64 = 1e-6;
const PINNED: f64 = 1e-5;
const FIT: f64 = 1e-6;
const STRAIGHT: f64 = 1e-9;
const SWEEP_SLOP: f64 = 30.0 * (PI / 180.0);
const PASSES: usize = 12;
const KEPT_LINES: usize = 20_000;
const CHANGES: usize = 6;
/// Added to how far a wall may be from a line and still be asked about: far more than the rounding of the sums that
/// say how near is too near, and nothing beside a clearance.
const BOX_SLACK: f64 = 1e-3;

type Cell = (i64, i64);
fn cells(a: P, b: P, reach: f64) -> impl Iterator<Item = Cell> {
    let (x0, x1) = (min(a.0, b.0) - reach, max(a.0, b.0) + reach);
    let (y0, y1) = (min(a.1, b.1) - reach, max(a.1, b.1) + reach);
    let (j0, j1) = (y0.floor() as i64, y1.floor() as i64);
    (x0.floor() as i64..=x1.floor() as i64).flat_map(move |i| (j0..=j1).map(move |j| (i, j)))
}

/// cell -> the walls there: (obstacle, the wall's number, its ends, how far the copper stands round it).
/// `boxes`: round each obstacle's walls and what its copper stands round them.
struct Walls { obs: Vec<Arc<Ob>>, at: FxHashMap<Cell, Vec<(u32, u32, P, P, f64)>>, boxes: Vec<Box4> }
type Box4 = (f64, f64, f64, f64);
impl Walls {
    fn new<'a>(obs: impl Iterator<Item = &'a Arc<Ob>>) -> Self {
        let mut w = Walls { obs: vec![], at: FxHashMap::default(), boxes: vec![] };
        let mut n = 0;
        for ob in obs {
            let k = w.obs.len() as u32;
            w.obs.push(ob.clone());
            let (sides, grow) = if !ob.core.is_empty() && ob.grow > 0.0 { (Ob::lines(&ob.core), ob.grow) } else { (ring(&ob.poly), 0.0) };
            let mut round = (f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY);
            for (a, b) in sides {
                for c in cells(a, b, grow) { w.at.entry(c).or_default().push((k, n, a, b, grow)) }
                round = (min(round.0, min(a.0, b.0) - grow), min(round.1, min(a.1, b.1) - grow), max(round.2, max(a.0, b.0) + grow), max(round.3, max(a.1, b.1) + grow));
                n += 1;
            }
            w.boxes.push(round);
        }
        w
    }
}
fn ring(p: &[P]) -> Vec<(P, P)> { (0..p.len()).map(|k| (p[k], p[(k + 1) % p.len()])).collect() }

#[derive(Clone, Copy)]
struct Disc { first: f64, last: f64, c: P, r: f64, hand: f64, v: u32, sweep: f64 }
#[derive(Clone, Copy)]
struct Push { first: f64, last: f64, c: P, r: f64, hand: f64 }
#[derive(Clone, Copy)]
struct Arc_ { c: P, r: f64, s: f64, a0: f64, turn: f64 }
#[derive(Clone, Copy)]
struct Side { e: (u32, u32), a: P, b: P, reach: P, hub: [(P, f64); 2] }
/// One wire pulled tight: the line, its arcs (with the points it pushes others from), each point's crossing, and the
/// part of it that is off its own copper.
struct Pulled { line: Vec<P>, arcs: Vec<Arc_>, marks: Vec<f64>, outside: Vec<P> }

/// What drawing one layer has worked out so far (`draw.Drawn`): the same question has the same answer.
#[derive(Default)]
pub struct Memo { pulls: FxHashMap<Vec<u64>, Arc<Pulled>>, fixed: Option<Arc<(Walls, Walls, f64)>>, near: FxHashMap<(usize, i32, u64, u64, u64), (Arc<Pulled>, Vec<Hit>)>,
    /// work done, for tests that count it: lines pulled, lines held against the walls that stand
    pub work: [u64; 2] }
/// A wall that a piece of a line comes too near: (the piece, which of the piece's cells, which walls, where to bend round, how far off).
type Hit = (u32, u32, u8, P, f64);

/// The walls of `groups` (each with its number) that the line of a wire comes too near, in the order they are met:
/// piece by piece, cell by cell, group by group. few: the groups have few obstacles, so a piece is first held against
/// the box of each: one that is too near a wall is within `reach` of the box, and the others need no look at their cells.
fn near(groups: &[(u8, &Walls)], line: &[P], net: i32, width: f64, clearance: f64, reach: f64, few: bool) -> Vec<Hit> {
    let mut out = vec![];
    let mut seen: FxHashSet<(u8, u32)> = FxHashSet::default();
    let far = reach + BOX_SLACK;
    let within = |b: &Box4, lo: P, hi: P| b.0 <= hi.0 + far && lo.0 - far <= b.2 && b.1 <= hi.1 + far && lo.1 - far <= b.3;
    let boxes: Vec<Box4> = if few {
        let (lo, hi) = line.iter().fold(((f64::INFINITY, f64::INFINITY), (f64::NEG_INFINITY, f64::NEG_INFINITY)), |(lo, hi), p| ((min(lo.0, p.0), min(lo.1, p.1)), (max(hi.0, p.0), max(hi.1, p.1))));
        groups.iter().flat_map(|(_, ws)| ws.boxes.iter()).filter(|b| within(b, lo, hi)).copied().collect()
    } else { vec![] };
    if few && boxes.is_empty() { return out }
    for (k, p) in line.windows(2).enumerate() {
        seen.clear();
        if few && !boxes.iter().any(|b| within(b, (min(p[0].0, p[1].0), min(p[0].1, p[1].1)), (max(p[0].0, p[1].0), max(p[0].1, p[1].1)))) { continue }
        for (ci, cell) in cells(p[0], p[1], reach).enumerate() {
            for (g, ws) in groups {
                for (o, n, a, z, grow) in ws.at.get(&cell).into_iter().flatten() {
                    let ob = &ws.obs[*o as usize];
                    if ob.same(net) || !seen.insert((*g, *n)) { continue }
                    let need = grow + width / 2.0 + if ob.copper { max(clearance, ob.cl) } else { ob.cl };
                    let (gap, at) = nearest_on(p[0], p[1], *a, *z);
                    if gap < need + FIT { out.push((k as u32, ci as u32, *g, (round6(at.0), round6(at.1)), need)) }
                }
            }
        }
    }
    out
}
pub type Lines = Vec<Option<Arc<Vec<P>>>>;

fn unit(a: P, b: P) -> (P, f64) {
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    let n = hypot(dx, dy);
    ((dx / n, dy / n), n)
}

fn offsets(ws: &[W], first: impl Fn(usize) -> f64) -> Vec<f64> {
    let mut out: Vec<f64> = vec![];
    let mut last: Option<W> = None;
    let mut i = 0;
    while i < ws.len() {
        let mut j = i + 1;
        while j < ws.len() && ws[j].net == ws[j - 1].net { j += 1 }
        let mut wide = ws[i];
        for w in &ws[i + 1..j] { if w.width > wide.width { wide = *w } }
        let at = match last {
            None => { let mut m = first(i); for k in i + 1..j { m = max(m, first(k)) } m }
            Some(l) => out[out.len() - 1] + l.width / 2.0 + max(l.clearance, wide.clearance) + wide.width / 2.0,
        };
        out.resize(j, at);
        last = Some(wide);
        i = j;
    }
    out
}

fn funnel(start: P, end: P, portals: &[(P, P)]) -> Vec<(P, i64, bool)> {
    let turn = |a: P, b: P, c: P| (b.0 - a.0) * (c.1 - a.1) - (b.1 - a.1) * (c.0 - a.0);
    let same = |a: P, b: P| (a.0 - b.0).abs() < SAME && (a.1 - b.1).abs() < SAME;
    let n = portals.len() as i64 + 1;
    let mut out = vec![];
    let (mut apex, mut left, mut right) = (start, start, start);
    let (mut li, mut ri, mut i) = (-1i64, -1i64, 0i64);
    while i < n {
        let (nl, nr) = portals.get(i as usize).copied().unwrap_or((end, end));
        if turn(apex, right, nr) >= 0.0 {
            if same(apex, right) || turn(apex, left, nr) <= 0.0 { (right, ri) = (nr, i) } else {
                out.push((left, li, true));
                (apex, right) = (left, left);
                (i, ri) = (li + 1, li);
                continue;
            }
        }
        if turn(apex, left, nl) <= 0.0 {
            if same(apex, left) || turn(apex, right, nl) >= 0.0 { (left, li) = (nl, i) } else {
                out.push((right, ri, false));
                (apex, left) = (right, right);
                (i, li) = (ri + 1, ri);
                continue;
            }
        }
        i += 1;
    }
    out
}

type Circle = (P, f64, f64);
fn tangent(a: Circle, b: Circle) -> Option<(P, P, P)> {
    let ((ca, ra, sa), (cb, rb, sb)) = (a, b);
    let (dx, dy) = (cb.0 - ca.0, cb.1 - ca.1);
    let k = sb * rb - sa * ra;
    let d2 = dx * dx + dy * dy;
    if d2 == 0.0 || d2 < k * k - FIT * FIT { return None }
    let run = max(0.0, d2 - k * k).sqrt();
    let d = ((run * dx + k * dy) / d2, (run * dy - k * dx) / d2);
    let n = (-d.1, d.0);
    Some(((ca.0 - sa * ra * n.0, ca.1 - sa * ra * n.1), (cb.0 - sb * rb * n.0, cb.1 - sb * rb * n.1), d))
}

/// `draw._band`: (points, arcs, each point's crossing).
fn band(start: P, end: P, last: f64, discs: &[Disc], on: Vec<(usize, f64)>) -> (Vec<P>, Vec<Arc_>, Vec<f64>) {
    let circle = |k: usize| (discs[k].c, discs[k].r, discs[k].hand);
    let mut on = on;
    let mut gone = vec![false; discs.len()];
    let bends_of = |on: &[(usize, f64)]| {
        let mut out: Vec<(usize, usize)> = vec![];
        for (j, (k, _)) in on.iter().enumerate() {
            if let Some(l) = out.last_mut() && circle(on[l.1].0) == circle(*k) && discs[*k].r > 0.0 { l.1 = j } else { out.push((j, j)) }
        }
        out
    };
    let pieces_of = |on: &[(usize, f64)], bends: &[(usize, usize)]| -> Vec<Option<(P, P, P)>> {
        let mut chain = vec![(start, 0.0, 1.0)];
        chain.extend(bends.iter().map(|b| circle(on[b.0].0)));
        chain.push((end, 0.0, 1.0));
        chain.windows(2).map(|w| tangent(w[0], w[1])).collect()
    };
    let turn_at = |on: &[(usize, f64)], pieces: &[Option<(P, P, P)>], g: usize, bends: &[(usize, usize)]| {
        let d = &discs[on[bends[g].0].0];
        let (i, o) = (pieces[g].unwrap().2, pieces[g + 1].unwrap().2);
        let mut turn = d.hand * (i.0 * o.1 - i.1 * o.0).atan2(i.0 * o.0 + i.1 * o.1);
        if turn < 0.0 && turn + 2.0 * PI <= d.sweep + SWEEP_SLOP { turn += 2.0 * PI }
        turn
    };
    let drop = |on: &mut Vec<(usize, f64)>, gone: &mut [bool], b: (usize, usize)| { for (k, _) in on.drain(b.0..=b.1) { gone[k] = true } };
    for _ in 0..CHANGES * (discs.len() + 1) {
        let bends = bends_of(&on);
        let pieces = pieces_of(&on, &bends);
        if let Some(j) = pieces.iter().position(|p| p.is_none()) {
            let mut pick: Option<usize> = None;
            for x in [j.wrapping_sub(1), j] {
                if x < bends.len() && pick.is_none_or(|p| discs[on[bends[x].0].0].r < discs[on[bends[p].0].0].r) { pick = Some(x) }
            }
            let Some(x) = pick else { return (vec![start, end], vec![], vec![0.0, last]) };
            drop(&mut on, &mut gone, bends[x]);
            continue;
        }
        let (mut worst, mut away) = (-STRAIGHT, None);
        for g in 0..bends.len() {
            let turn = turn_at(&on, &pieces, g, &bends);
            if turn < worst { (worst, away) = (turn, Some(g)) }
        }
        if let Some(g) = away { drop(&mut on, &mut gone, bends[g]); continue }
        let (mut deepest, mut add) = (FIT, None);
        let mut used = gone.clone();
        for (k, _) in &on { used[*k] = true }
        for (j, piece) in pieces.iter().enumerate() {
            let (p, q, d) = piece.unwrap();
            let lo = if j > 0 { on[bends[j - 1].1].1 } else { 0.0 };
            let hi = if j < bends.len() { on[bends[j].0].1 } else { last };
            let reach = hypot(q.0 - p.0, q.1 - p.1);
            for (k, x) in discs.iter().enumerate() {
                if used[k] || x.last < lo || x.first > hi { continue }
                let along = (x.c.0 - p.0) * d.0 + (x.c.1 - p.1) * d.1;
                if 0.0 < along && along < reach {
                    let cut = x.r - x.hand * (d.0 * (x.c.1 - p.1) - d.1 * (x.c.0 - p.0));
                    if cut > deepest { (deepest, add) = (cut, Some((if j > 0 { bends[j - 1].1 + 1 } else { 0 }, k, min(max((x.first + x.last) / 2.0, lo), hi)))) }
                }
            }
        }
        let Some((i, k, at)) = add else { break };
        on.insert(i, (k, at));
    }
    let bends = bends_of(&on);
    let pieces = pieces_of(&on, &bends);
    if pieces.iter().any(|p| p.is_none()) { return (vec![start, end], vec![], vec![0.0, last]) }
    let (mut pts, mut marks, mut arcs) = (vec![start], vec![0.0], vec![]);
    for (g, (a, b)) in bends.iter().enumerate() {
        let (c, r, s) = circle(on[*a].0);
        let turn = max(0.0, turn_at(&on, &pieces, g, &bends));
        let p = pieces[g].unwrap().1;
        if r == 0.0 || turn == 0.0 { pts.push(p); marks.push(on[*a].1); continue }
        let step = min(ARC_STEP, 2.0 * (r / (r + ARC_SAG)).acos());
        let m = (turn / step - 1e-9).ceil().max(1.0);
        let a0 = (p.1 - c.1).atan2(p.0 - c.0);
        let out = r / (turn / m / 2.0).cos();
        for i in 0..m as usize {
            let ang = a0 + s * turn * (i as f64 + 0.5) / m;
            pts.push((c.0 + out * ang.cos(), c.1 + out * ang.sin()));
            marks.push(on[*a].1 + (on[*b].1 - on[*a].1) * (i as f64 + 0.5) / m);
        }
        arcs.push(Arc_ { c, r, s, a0, turn });
    }
    pts.push(end);
    marks.push(last);
    (pts, arcs, marks)
}

fn to_line(c: P, line: &[P]) -> f64 { line.windows(2).fold(f64::INFINITY, |b, w| min(b, point_segment(c, w[0], w[1]))) }

fn inset(poly: &[P], by: f64) -> Option<Vec<P>> {
    let n = poly.len();
    let mut area = crate::num::Sum::default();
    for k in 0..n { let (a, b) = (poly[k], poly[(k + 1) % n]); area.add(a.0 * b.1 - b.0 * a.1) }
    let turn = if area.get() > 0.0 { 1.0 } else { -1.0 };
    let lines: Vec<(P, P)> = ring(poly).into_iter().map(|(a, b)| {
        let (d, _) = unit(a, b);
        let (nx, ny) = (-d.1 * turn, d.0 * turn);
        ((a.0 + nx * by, a.1 + ny * by), d)
    }).collect();
    let mut out = vec![];
    for k in 0..n {
        let ((p, d), (q, e)) = (lines[(k + n - 1) % n], lines[k]);
        let den = d.0 * e.1 - d.1 * e.0;
        if den.abs() < 1e-12 { out.push(q); continue }
        let t = ((q.0 - p.0) * e.1 - (q.1 - p.1) * e.0) / den;
        out.push((p.0 + t * d.0, p.1 + t * d.1));
    }
    for k in 0..n {
        let j = (k + 1) % n;
        let (ox, oy) = (poly[j].0 - poly[k].0, poly[j].1 - poly[k].1);
        if (out[j].0 - out[k].0) * ox + (out[j].1 - out[k].1) * oy < 0.0 { return None }
    }
    Some(out)
}

type Edge = (P, P, f64);
fn edges_by(l: &Layer, ob: &Ob, width: f64) -> Vec<Edge> {
    let mut out = vec![];
    for rim in l.closed.iter() {
        let need = rim.cl + width / 2.0;
        let b = (ob.bbox.0 - need, ob.bbox.1 - need, ob.bbox.2 + need, ob.bbox.3 + need);
        for (p, q) in ring(&rim.poly) {
            if max(p.0, q.0) >= b.0 && min(p.0, q.0) <= b.2 && max(p.1, q.1) >= b.1 && min(p.1, q.1) <= b.3 { out.push((p, q, need)) }
        }
    }
    out
}

fn anchor(ob: &Ob, q: P, width: f64, walls: &[Edge]) -> P {
    if ob.core.is_empty() {
        let n = ob.poly.len() as f64;
        let (mut x, mut y) = (crate::num::Sum::default(), crate::num::Sum::default());
        for p in &ob.poly { x.add(p.0); y.add(p.1) }
        return (x.get() / n, y.get() / n);
    }
    let mut core = ob.core.clone();
    if core.len() > 2 && width / 2.0 > ob.grow {
        let by = width / 2.0 - ob.grow;
        let mut inner = inset(&core, by);
        if inner.is_none() {
            let (mut least, mut most) = (0.0, by);
            for _ in 0..INSET_HALVINGS {
                let mid = (least + most) / 2.0;
                if inset(&core, mid).is_none() { most = mid } else { least = mid }
            }
            inner = inset(&core, least);
        }
        core = inner.unwrap_or(core);
    }
    let (best, legal) = nearest_end(&core, q, walls);
    legal.or_else(|| nearest_end(&ob.poly, q, walls).1).unwrap_or(best)
}

/// `_nearest_end`: (the nearest point to q, the nearest a track from q may end at).
fn nearest_end(corners: &[P], q: P, walls: &[Edge]) -> (P, Option<P>) {
    let less = |a: (f64, P), b: (f64, P)| a.0 < b.0 || (a.0 == b.0 && (a.1.0 < b.1.0 || (a.1.0 == b.1.0 && a.1.1 < b.1.1)));
    let mut best = (f64::INFINITY, corners[0]);
    let mut legal: Option<(f64, P)> = None;
    for (a, b) in Ob::lines(corners) {
        let (dx, dy) = (b.0 - a.0, b.1 - a.1);
        let d2 = dx * dx + dy * dy;
        let at = |t: f64| (a.0 + t * dx, a.1 + t * dy);
        let t = if d2 == 0.0 { 0.0 } else { max(0.0, min(1.0, ((q.0 - a.0) * dx + (q.1 - a.1) * dy) / d2)) };
        let here = (dist(q, at(t)), at(t));
        if less(here, best) { best = here }
        let shut: Vec<P> = walls.iter().filter_map(|w| too_near(at, w)).collect();
        for u in [t].into_iter().chain(shut.iter().flat_map(|s| [s.0, s.1])) {
            if 0.0 <= u && u <= 1.0 && !shut.iter().any(|s| s.0 < u && u < s.1) && !walls.iter().any(|w| cross(q, at(u), w.0, w.1).is_some()) {
                let here = (dist(q, at(u)), at(u));
                if legal.is_none_or(|l| less(here, l)) { legal = Some(here) }
            }
        }
    }
    (best.1, legal.map(|l| l.1))
}

fn too_near(at: impl Fn(f64) -> P, w: &Edge) -> Option<P> {
    let far = |t: f64| point_segment(at(t), w.0, w.1);
    let need = w.2;
    let (mut lo, mut hi) = (0.0, 1.0);
    for _ in 0..WALL_HALVINGS {
        let (m1, m2) = (lo + (hi - lo) / 3.0, hi - (hi - lo) / 3.0);
        if far(m1) < far(m2) { hi = m2 } else { lo = m1 }
    }
    let low = (lo + hi) / 2.0;
    if far(low) >= need { return None }
    let end = |out: f64| {
        if far(out) < need { return if out == 0.0 { out - 1.0 } else { out + 1.0 } }
        let (mut inside, mut outside) = (low, out);
        for _ in 0..WALL_HALVINGS {
            let mid = (inside + outside) / 2.0;
            if far(mid) < need { inside = mid } else { outside = mid }
        }
        outside
    };
    Some((end(0.0), end(1.0)))
}

fn bearing(c: P, radius: f64, v: P, q: P) -> f64 {
    let (dx, dy) = (q.0 - v.0, q.1 - v.1);
    let (fx, fy) = (v.0 - c.0, v.1 - c.1);
    let (a, b, k) = (dx * dx + dy * dy, 2.0 * (fx * dx + fy * dy), fx * fx + fy * fy - radius * radius);
    let disc = b * b - 4.0 * a * k;
    let t = if a == 0.0 || disc < 0.0 { 1.0 } else { min(1.0, max(0.0, (-b + disc.sqrt()) / (2.0 * a))) };
    (fy + t * dy).atan2(fx + t * dx)
}

fn cross(p: P, q: P, a: P, b: P) -> Option<P> {
    let (rx, ry, sx, sy) = (q.0 - p.0, q.1 - p.1, b.0 - a.0, b.1 - a.1);
    let den = rx * sy - ry * sx;
    if den.abs() < 1e-15 { return None }
    let t = ((a.0 - p.0) * sy - (a.1 - p.1) * sx) / den;
    let u = ((a.0 - p.0) * ry - (a.1 - p.1) * rx) / den;
    let ok = |x: f64| (-1e-9..=1.0 + 1e-9).contains(&x);
    (ok(t) && ok(u)).then(|| (p.0 + t * rx, p.1 + t * ry))
}

/// (distance, the point of segment p-q) nearest segment a-b, of the ends of the two.
fn closest(p: P, q: P, a: P, b: P) -> (f64, P) {
    let foot = |x: P, u: P, v: P| {
        let (dx, dy) = (v.0 - u.0, v.1 - u.1);
        let d2 = dx * dx + dy * dy;
        let t = max(0.0, min(1.0, ((x.0 - u.0) * dx + (x.1 - u.1) * dy) / if d2 == 0.0 { 1.0 } else { d2 }));
        (u.0 + t * dx, u.1 + t * dy)
    };
    least([(p, foot(p, a, b)), (q, foot(q, a, b)), (foot(a, p, q), a), (foot(b, p, q), b)].map(|(x, y)| (dist(x, y), x)))
}
fn least(all: [(f64, P); 4]) -> (f64, P) {
    let mut best = all[0];
    for x in &all[1..] { if (x.0, x.1.0, x.1.1) < (best.0, best.1.0, best.1.1) { best = *x } }
    best
}
/// (distance, the point of segment p-q nearest to segment a-b).
fn nearest_on(a: P, b: P, p: P, q: P) -> (f64, P) {
    let f = |x: P, u: P, v: P| { let f = foot(x, u, v); (dist(x, f), f) };
    least([f(a, p, q), f(b, p, q), (f(p, a, b).0, p), (f(q, a, b).0, q)])
}

fn bearer(joins: &[Option<Join>], mut x: X) -> u32 {
    loop {
        let j = joins[x.0 as usize].as_ref().unwrap();
        let i = x.1 as usize;
        if j.base <= i && i <= j.top { return x.0 }
        x = if i < j.base { j.a } else { j.b }.unwrap();
    }
}

type Hub = (P, f64);
fn stand(l: &Layer, e: u32, ws: &[W], own: &[P]) -> (Vec<P>, [Hub; 2]) {
    let (u, v) = l.edges[e as usize];
    let n = ws.len();
    let at_point = |v: u32, w: &W, d: f64| if l.is_own(v, w.net) { d } else { l.clearance_at(v, w.net, w.clearance) + w.width / 2.0 };
    let mut near = offsets(ws, |k| at_point(u, &ws[k], own[k].0));
    let back: Vec<W> = ws.iter().rev().copied().collect();
    let mut far = offsets(&back, |k| at_point(v, &back[k], own[n - 1 - k].1));
    far.reverse();
    for k in 0..n { if !l.is_own(u, ws[k].net) || ws[k].net != ws[0].net { break } near[k] = 0.0 }
    for k in (0..n).rev() { if !l.is_own(v, ws[k].net) || ws[k].net != ws[n - 1].net { break } far[k] = 0.0 }
    if let Some(row) = l.row(e, ws) {
        far = row.iter().map(|a| l.len[e as usize] - a).collect();
        near = row;
    }
    let hub = |v: u32, w: &W| if l.is_own(v, w.net) { (l.xy[v as usize], 0.0) } else { l.hub_at(v, w.net, w.clearance) };
    (near.into_iter().zip(far).collect(), [hub(u, &ws[0]), hub(v, &ws[n - 1])])
}

fn copper_at(l: &Layer, e: u32, net: i32) -> Arc<Ob> {
    l.et[e as usize].iter().flat_map(|t| l.solid_at((*t != NONE).then_some(*t))).find(|k| **k >= 0 && l.obs[**k as usize].same(net))
        .map(|k| l.obs[*k as usize].clone()).expect("draw: a wire ends on no copper of its own")
}

fn pull(l: &Layer, width: f64, sides: &[Side], tees: [Option<P>; 2], shapes: [Option<Arc<Ob>>; 2], pushes: &[Push]) -> Pulled {
    let last = sides.len() - 1;
    let (mut gates, mut hands): (Vec<(P, P, f64, f64)>, Vec<f64>) = (vec![], vec![]);
    for (i, s) in sides.iter().enumerate() {
        let (o, (d, n)) = (s.a, unit(s.a, s.b));
        let tee = if i == 0 { tees[0] } else if i == last { tees[1] } else { None };
        let (mut lo, mut hi);
        if let Some(t) = tee {
            lo = min(n, max(0.0, (t.0 - o.0) * d.0 + (t.1 - o.1) * d.1));
            hi = lo;
        } else {
            (lo, hi) = s.reach;
            if i == 0 || i == last { let inset = min(END_INSET * width, n / 2.0); (lo, hi) = (max(inset, lo), max(inset, hi)) }
            hi = n - hi;
            if lo > hi { lo = (lo + hi) / 2.0; hi = lo }
        }
        gates.push((o, d, lo, hi));
        let b = &sides[if i > 0 { i - 1 } else { 1 }];
        let back = if b.e.0 == s.e.0 || b.e.0 == s.e.1 { b.b } else { b.a };
        let mid = (o.0 + d.0 * n / 2.0, o.1 + d.1 * n / 2.0);
        let hand = if (o.0 - mid.0) * (back.1 - mid.1) - (o.1 - mid.1) * (back.0 - mid.0) > 0.0 { 1.0 } else { -1.0 };
        hands.push(if i > 0 { hand } else { -hand });
    }
    let anchors = [0, 1].map(|x| tees[x].unwrap_or_else(|| {
        let (ob, g) = (shapes[x].as_ref().unwrap(), gates[if x == 0 { 0 } else { last }]);
        let m = (g.2 + g.3) / 2.0;
        anchor(ob, (g.0.0 + m * g.1.0, g.0.1 + m * g.1.1), width, &edges_by(l, ob, width))
    }));
    let portals: Vec<(P, P)> = gates.iter().zip(&hands).map(|((o, d, lo, hi), hand)| {
        let (a, b) = ((o.0 + lo * d.0, o.1 + lo * d.1), (o.0 + hi * d.0, o.1 + hi * d.1));
        if *hand == 1.0 { (a, b) } else { (b, a) }
    }).collect();
    let corners = funnel(anchors[0], anchors[1], &portals);
    let mut first = vec![anchors[0]];
    first.extend(corners.iter().map(|c| c.0));
    first.push(anchors[1]);
    let start = first.windows(2).find_map(|w| cross(w[0], w[1], sides[0].a, sides[0].b)).unwrap_or(portals[0].0);
    let end = first.windows(2).rev().find_map(|w| cross(w[1], w[0], sides[last].a, sides[last].b)).unwrap_or(portals[last].0);
    // the discs, with the hand each is on
    struct Run { d: Disc, round: usize }
    let mut runs: [Vec<Run>; 2] = [vec![], vec![]];
    let mut rounds: [Option<(P, usize, f64, usize)>; 2] = [None, None];
    let mut sweeps: Vec<f64> = vec![];
    for (i, s) in sides.iter().enumerate() {
        for (k, r) in [(0, s.reach.0), (1, s.reach.1)] {
            let hand = if k == 0 { hands[i] } else { -hands[i] };
            if (i == 0 || i == last) && (r == 0.0 || tees[(i > 0) as usize].is_some()) { continue }
            let h = (hand < 0.0) as usize;
            let v = if k == 0 { s.e.0 } else { s.e.1 };
            let (c, more) = s.hub[k];
            let (here, there) = if k == 0 { (s.a, s.b) } else { (s.b, s.a) };
            let at = if more > 0.0 { bearing(c, r + more, here, there) } else { 0.0 };
            match &mut rounds[h] {
                Some(rnd) if more > 0.0 && rnd.1 + 1 >= i && hypot(c.0 - rnd.0.0, c.1 - rnd.0.1) <= SAME => {
                    sweeps[rnd.3] += hand * rem(at - rnd.2, 2.0 * PI);
                    (rnd.1, rnd.2) = (i, at);
                }
                _ => { sweeps.push(0.0); rounds[h] = Some((c, i, at, sweeps.len() - 1)) }
            }
            match runs[h].last_mut() {
                Some(x) if x.d.v == v && x.d.last == i as f64 - 1.0 => { x.d.last = i as f64; x.d.r = max(x.d.r, r + more) }
                _ => runs[h].push(Run { d: Disc { first: i as f64, last: i as f64, c, r: r + more, hand, v, sweep: 0.0 }, round: rounds[h].unwrap().3 }),
            }
        }
    }
    let mut discs: Vec<Disc> = runs.iter().flatten().map(|x| Disc { sweep: sweeps[x.round], ..x.d }).collect();
    discs.extend(pushes.iter().map(|p| Disc { first: p.first, last: p.last, c: p.c, r: p.r, hand: p.hand, v: NONE, sweep: 0.0 }));
    discs.sort_by(|a, b| (a.first, a.last, a.c, a.r, a.hand).partial_cmp(&(b.first, b.last, b.c, b.r, b.hand)).unwrap());
    let mut on: Vec<(usize, f64)> = vec![];
    for (_, i, left) in &corners {
        if 0 < *i && *i < last as i64 {
            let s = &sides[*i as usize];
            let v = if *left == (hands[*i as usize] == 1.0) { s.e.0 } else { s.e.1 };
            let x = *i as f64;
            if let Some(k) = discs.iter().position(|d| d.v == v && d.first <= x && x <= d.last) && on.iter().all(|o| o.0 != k) { on.push((k, x)) }
        }
    }
    let (pts, mut arcs, marks) = band(anchors[0], anchors[1], last as f64, &discs, on);
    let n = pts.len();
    let outs = [cross(pts[0], pts[1], sides[0].a, sides[0].b).unwrap_or(start), cross(pts[n - 1], pts[n - 2], sides[last].a, sides[last].b).unwrap_or(end)];
    let (mut line, mut kept) = (vec![pts[0]], vec![marks[0]]);
    for (q, m) in pts[1..].iter().zip(&marks[1..]) {
        let l = line[line.len() - 1];
        if hypot(q.0 - l.0, q.1 - l.1) > SAME { line.push(*q); kept.push(*m) }
    }
    for p in [outs[0], outs[1], line[0], line[line.len() - 1]] { arcs.push(Arc_ { c: p, r: 0.0, s: 1.0, a0: 0.0, turn: 2.0 * PI }) }
    let mut outside = vec![outs[0]];
    outside.extend_from_slice(&pts[1..n - 1]);
    outside.push(outs[1]);
    Pulled { line, arcs, marks: kept, outside }
}

fn fixed(l: &Layer, memo: &mut Memo) -> Arc<(Walls, Walls, f64)> {
    memo.fixed.get_or_insert_with(|| {
        let most = l.obs[..l.first].iter().chain(l.rims.iter()).fold(0.0, |m, o| max(m, o.cl));
        Arc::new((Walls::new(l.obs[..l.first].iter()), Walls::new(l.rims.iter()), most))
    }).clone()
}

pub fn draw(l: &Layer, memo: &mut Memo) -> Lines {
    let joins = l.joins();
    let walls = fixed(l, memo);
    let planted = Walls::new(l.obs[l.first..].iter().filter(|o| !o.gone));
    let most = planted.obs.iter().fold(walls.2, |m, o| max(m, o.cl));
    let es = l.crossed();
    let nw = l.wires.len();
    let mut apart: FxHashMap<(u32, u32), f64> = FxHashMap::default();
    let mut pushed: Vec<Vec<Push>> = vec![vec![]; nw];
    let mut pulled: Vec<Option<Arc<Pulled>>> = vec![None; nw];
    let widest = l.wires.iter().flatten().map(|w| w.width / 2.0 + w.clearance).fold(0.0, max);
    for _ in 0..PASSES {
        if memo.pulls.len() >= KEPT_LINES { memo.pulls.clear(); memo.near.clear() }
        pulled = lay(l, memo, &joins, &es, &apart, &pushed);
        let got = |w: u32| pulled[w as usize].as_ref().unwrap();
        let mut new: FxHashMap<(u32, u32), f64> = FxHashMap::default();
        for e in &es {
            let xs = &l.cross[*e as usize];
            if xs.len() < 2 { continue }
            let (u, v) = l.edges[*e as usize];
            for (v, x) in [(u, xs[0]), (v, xs[xs.len() - 1])] {
                if l.is_own(v, l.wire(x.0).net) { new.insert((x.0, v), to_line(l.xy[v as usize], &got(bearer(&joins, x)).outside)); }
            }
        }
        let mut changed = new.iter().any(|(k, d)| (d - apart.get(k).copied().unwrap_or(0.0)).abs() > PINNED);
        apart = new;
        let mut index: FxHashMap<Cell, Vec<(u32, u32)>> = FxHashMap::default();
        for (wid, p) in pulled.iter().enumerate() {
            let Some(p) = p else { continue };
            for (k, w) in p.line.windows(2).enumerate() { for c in cells(w[0], w[1], 0.0) { index.entry(c).or_default().push((wid as u32, k as u32)) } }
        }
        for (a, pa) in pulled.iter().enumerate() {
            let Some(pa) = pa else { continue };
            let wa = l.w((a as u32, 0));
            for arc in &pa.arcs {
                let m = if arc.r > 0.0 { max(1.0, (arc.turn / ARC_STEP).ceil()) as usize } else { 0 };
                let mut seen: Vec<(u32, u32)> = vec![];
                for i in 0..=m {
                    let ang = if m > 0 { arc.a0 + arc.s * arc.turn * i as f64 / m as f64 } else { 0.0 };
                    let at = if m > 0 { (arc.c.0 + arc.r * ang.cos(), arc.c.1 + arc.r * ang.sin()) } else { arc.c };
                    for cell in cells(at, at, wa.width / 2.0 + wa.clearance + widest) {
                        for (b, k) in index.get(&cell).into_iter().flatten() {
                            let wb = l.w((*b, 0));
                            if wb.net == wa.net { continue }
                            let pitch = wa.pitch(&wb);
                            let line = &got(*b).line;
                            let (p0, p1) = (line[*k as usize], line[*k as usize + 1]);
                            let q = foot(at, p0, p1);
                            if hypot(at.0 - q.0, at.1 - q.1) >= pitch - FIT || hypot(q.0 - arc.c.0, q.1 - arc.c.1) <= arc.r || seen.contains(&(*b, *k)) { continue }
                            seen.push((*b, *k));
                            changed |= push(&mut pushed[*b as usize], &got(*b).marks[*k as usize..], p0, p1, arc.c, arc.r + pitch, true);
                        }
                    }
                }
            }
        }
        // The walls that stand through the whole routing are asked once for each line: most lines of a drawing were
        // lines of the one before. Planted copper comes and goes, and is asked every time.
        for (b, pb) in pulled.iter().enumerate() {
            let Some(pb) = pb else { continue };
            let w = l.w((b as u32, 0));
            let reach = w.width / 2.0 + max(most, w.clearance);
            let key = (Arc::as_ptr(pb) as usize, w.net, w.width.to_bits(), w.clearance.to_bits(), reach.to_bits());
            if !memo.near.contains_key(&key) { memo.work[1] += 1 }
            let stood = &memo.near.entry(key).or_insert_with(|| (pb.clone(), near(&[(0, &walls.0), (2, &walls.1)], &pb.line, w.net, w.width, w.clearance, reach, false))).1;
            let came = near(&[(1, &planted)], &pb.line, w.net, w.width, w.clearance, reach, true);
            let (mut i, mut j) = (0, 0);
            while i < stood.len() || j < came.len() {
                let first = j == came.len() || i < stood.len() && (stood[i].0, stood[i].1, stood[i].2) < (came[j].0, came[j].1, came[j].2);
                let (k, _, _, at, need) = if first { i += 1; stood[i - 1] } else { j += 1; came[j - 1] };
                let k = k as usize;
                changed |= push(&mut pushed[b], &pb.marks[k..], pb.line[k], pb.line[k + 1], at, need, false);
            }
        }
        if !changed { break }
    }
    pulled.into_iter().map(|p| p.map(|p| Arc::new(p.line.clone()))).collect()
}

/// A disc put in a wire's way, for the piece of it between its first two marks; true when that is news.
fn push(on: &mut Vec<Push>, marks: &[f64], p0: P, p1: P, c: P, r: f64, widen: bool) -> bool {
    let hand = if (p1.0 - p0.0) * (c.1 - p0.1) - (p1.1 - p0.1) * (c.0 - p0.0) > 0.0 { 1.0 } else { -1.0 };
    let new = Push { first: marks[0], last: marks[1], c, r, hand };
    let Some(old) = on.iter_mut().find(|p| p.c == c) else { on.push(new); return true };
    if old.r < r - FIT { *old = new; return true }
    if widen && (marks[0] < old.first || marks[1] > old.last) {
        (old.first, old.last) = (min(old.first, marks[0]), max(old.last, marks[1]));
        return true;
    }
    false
}

/// `draw._draw`: every wire pulled tight once, with the distances and the pushes there are.
fn lay(l: &Layer, memo: &mut Memo, joins: &[Option<Join>], es: &[u32], apart: &FxHashMap<(u32, u32), f64>, pushed: &[Vec<Push>]) -> Vec<Option<Arc<Pulled>>> {
    let mut reach: Vec<Vec<P>> = l.wires.iter().map(|w| w.as_ref().map_or(vec![], |w| vec![(0.0, 0.0); w.path.len()])).collect();
    let mut hubs: FxHashMap<u32, [Hub; 2]> = FxHashMap::default();
    for e in es {
        let xs = &l.cross[*e as usize];
        let (u, v) = l.edges[*e as usize];
        let d = |w: u32, v: u32| apart.get(&(w, v)).copied().unwrap_or(0.0);
        let own: Vec<P> = xs.iter().map(|x| (d(x.0, u), d(x.0, v))).collect();
        let (at, hub) = stand(l, *e, &l.ws(*e), &own);
        for (x, at) in xs.iter().zip(at) { reach[x.0 as usize][x.1 as usize] = at }
        hubs.insert(*e, hub);
    }
    let mut out: Vec<Option<Arc<Pulled>>> = vec![None; l.wires.len()];
    for wid in 0..l.wires.len() {
        let Some(w) = &l.wires[wid] else { continue };
        let j = joins[wid].as_ref().unwrap();
        let path = &w.path[j.base..=j.top];
        let ends = [path[0], path[path.len() - 1]];
        let xy = |e: u32| { let (u, v) = l.edges[e as usize]; (l.xy[u as usize], l.xy[v as usize]) };
        let tees = [(ends[0], j.a), (ends[1], j.b)].map(|(e, trunk)| trunk.map(|t| {
            let line = &out[bearer(joins, t) as usize].as_ref().unwrap().line;
            let (a, b) = xy(e);
            line.windows(2).find_map(|p| cross(p[0], p[1], a, b)).unwrap_or_else(|| {
                let mut best: Option<(f64, P)> = None;
                for p in line.windows(2) { let x = closest(p[0], p[1], a, b); if best.is_none_or(|b| x.0 < b.0) { best = Some(x) } }
                best.unwrap().1
            })
        }));
        let sides: Vec<Side> = path.iter().enumerate().map(|(i, e)| { let (a, b) = xy(*e); Side { e: l.edges[*e as usize], a, b, reach: reach[wid][j.base + i], hub: hubs[e] } }).collect();
        let shapes = [0, 1].map(|x| tees[x].is_none().then(|| copper_at(l, ends[x], w.net)));
        let mut ask: Vec<u64> = vec![w.width.to_bits(), sides.len() as u64];
        let mut f = |xs: &[f64]| ask.extend(xs.iter().map(|x| x.to_bits()));
        for s in &sides { f(&[f64::from_bits((s.e.0 as u64) << 32 | s.e.1 as u64), s.reach.0, s.reach.1, s.hub[0].0.0, s.hub[0].0.1, s.hub[0].1, s.hub[1].0.0, s.hub[1].0.1, s.hub[1].1]) }
        for x in 0..2 {
            if let Some(t) = tees[x] { f(&[1.0, t.0, t.1]) }
            if let Some(o) = &shapes[x] { f(&[2.0, o.poly.len() as f64, o.core.len() as f64, o.grow]); for p in o.poly.iter().chain(&o.core) { f(&[p.0, p.1]) } }
        }
        for p in &pushed[wid] { f(&[p.first, p.last, p.c.0, p.c.1, p.r, p.hand]) }
        let got = memo.pulls.get(&ask).cloned().unwrap_or_else(|| {
            memo.work[0] += 1;
            let p = Arc::new(pull(l, w.width, &sides, tees, shapes, &pushed[wid]));
            memo.pulls.insert(ask, p.clone());
            p
        });
        out[wid] = Some(got);
    }
    out
}

fn segment_gap(a: P, b: P, c: P, d: P) -> f64 {
    let side = |p: P, q: P, r: P| (q.0 - p.0) * (r.1 - p.1) - (q.1 - p.1) * (r.0 - p.0);
    if side(a, b, c) * side(a, b, d) < 0.0 && side(c, d, a) * side(c, d, b) < 0.0 { return 0.0 }
    min(min(min(point_segment(a, c, d), point_segment(b, c, d)), point_segment(c, a, b)), point_segment(d, a, b))
}

/// The part of piece a-b of wire w outside the copper that both it and wire v are the same as (`check._beyond`).
fn beyond(l: &Layer, w: &W, v: &W, mut a: P, mut b: P) -> Option<(P, P)> {
    if l.answering.is_empty() { return Some((a, b)) }
    for ob in l.standing() {
        if !(ob.same(w.net) && ob.same(v.net)) || ob.bbox.0 > max(a.0, b.0) || ob.bbox.2 < min(a.0, b.0) || ob.bbox.1 > max(a.1, b.1) || ob.bbox.3 < min(a.1, b.1) { continue }
        let ins = [inside(&ob.poly, a), inside(&ob.poly, b)];
        if ins[0] && ins[1] { return None }
        if !ins[0] && !ins[1] { continue }
        let (dx, dy) = (b.0 - a.0, b.1 - a.1);
        let mut best: Option<f64> = None;
        for (p, q) in ring(&ob.poly) {
            let (ex, ey) = (q.0 - p.0, q.1 - p.1);
            let den = dx * ey - dy * ex;
            if den == 0.0 { continue }
            let t = ((p.0 - a.0) * ey - (p.1 - a.1) * ex) / den;
            let s = ((p.0 - a.0) * dy - (p.1 - a.1) * dx) / den;
            if (0.0..=1.0).contains(&t) && (0.0..=1.0).contains(&s) { best = Some(best.map_or(t, |x| if ins[0] { max(x, t) } else { min(x, t) })) }
        }
        if let Some(t) = best { let at = (a.0 + t * dx, a.1 + t * dy); if ins[0] { a = at } else { b = at } }
    }
    Some((a, b))
}

/// Every drawn piece that falls short: (wire, the piece's middle, mm short).
pub fn shortfalls(l: &Layer, memo: &mut Memo, lines: &Lines, slack: f64) -> Vec<(u32, P, f64)> {
    let walls = fixed(l, memo);
    let planted = Walls::new(l.obs[l.first..].iter().filter(|o| !o.gone));
    let pieces: Vec<(u32, W, P, P)> = lines.iter().enumerate().filter_map(|(i, x)| x.as_ref().map(|x| (i as u32, x)))
        .flat_map(|(i, x)| x.windows(2).map(move |p| (i, l.w((i, 0)), p[0], p[1]))).collect();
    let ob_most = planted.obs.iter().fold(walls.2, |m, o| max(m, o.cl));
    let most = pieces.iter().fold(ob_most, |m, p| max(m, p.1.width / 2.0 + p.1.clearance));
    let mut near: FxHashMap<Cell, Vec<u32>> = FxHashMap::default();
    for (k, p) in pieces.iter().enumerate() { for c in cells(p.2, p.3, 0.0) { near.entry(c).or_default().push(k as u32) } }
    let mut bad = vec![];
    let mut seen = vec![u32::MAX; pieces.len()];
    for (k, (wid, w, a, b)) in pieces.iter().enumerate() {
        let mut worst = 0.0;
        for cell in cells(*a, *b, w.width / 2.0 + most) {
            for ws in [&walls.0, &planted, &walls.1] {
                for (o, _, p, q, grow) in ws.at.get(&cell).into_iter().flatten() {
                    let ob = &ws.obs[*o as usize];
                    if ob.same(w.net) { continue }
                    let need = grow + w.width / 2.0 + if ob.copper { max(w.clearance, ob.cl) } else { ob.cl };
                    worst = max(worst, need - slack - segment_gap(*a, *b, *p, *q));
                }
            }
            for j in near.get(&cell).into_iter().flatten() {
                let (_, v, c, d) = &pieces[*j as usize];
                if v.net == w.net || std::mem::replace(&mut seen[*j as usize], k as u32) == k as u32 { continue }
                let need = w.width / 2.0 + v.width / 2.0 + max(w.clearance, v.clearance);
                if need - slack - segment_gap(*a, *b, *c, *d) > worst
                    && let (Some(m), Some(t)) = (beyond(l, w, v, *a, *b), beyond(l, v, w, *c, *d)) {
                    worst = max(worst, need - slack - segment_gap(m.0, m.1, t.0, t.1));
                }
            }
        }
        if worst > 0.0 { bad.push((*wid, ((a.0 + b.0) / 2.0, (a.1 + b.1) / 2.0), worst)) }
    }
    bad
}

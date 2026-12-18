//! `topo/via.py`'s `Ground`: where a via may stand against the copper that does not move. The rule is the kernel's
//! (`geometry/kernel.py`, `_judge` for a via), with its arithmetic in its order, so that the verdict is the same.
use crate::num::{P, dist, hypot, max, min, round6};
use rustc_hash::FxHashMap;
use serde::Deserialize;
use std::cmp::Ordering;
use std::collections::BinaryHeap;

const GEOM_EPS: f64 = 5e-7;             // `kernel.GEOM_EPS`
const MARGIN_HORIZON: f64 = 0.5;        // `kernel.MARGIN_HORIZON`
const BUCKET: f64 = 1.0;                // mm: side of a bucket of the index (as `kernel.BUCKET`; any size gives the same answers)
/// A margin this far from -GEOM_EPS is on the same side of it after rounding to six decimals as before.
const ROUNDS: f64 = 1e-7;

#[derive(Deserialize, Clone, Copy, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum Kind { Point, Segment, Polygon }
#[derive(Deserialize)]
pub struct Item {
    kind: Kind, core: Vec<P>, r: f64, #[serde(default)] net: i32, #[serde(default)] layers: u64, #[serde(default)] cl: f64,
    /// per layer: how far the pad's mask opening reaches beyond its copper (none: no opening anywhere)
    #[serde(default)] open: Vec<f64>,
    /// a pad with its copper on one face only
    #[serde(default)] surface: bool,
}
#[derive(Deserialize)]
pub struct Raw {
    copper: Vec<Item>, holes: Vec<Item>, keepouts: Vec<Item>, paste: Vec<Item>, edges: Vec<Item>, outline: Vec<P>, cutouts: Vec<Vec<P>>,
    reach: f64, hole_clearance: f64, hole_to_hole: f64, edge: f64, plan: bool, xs: Vec<f64>, ys: Vec<f64>,
}
/// The via asked about: its net and that net's clearance, its copper's and hole's radius, the layers it spans in order.
#[derive(Deserialize)]
pub struct Via { net: i32, cq: f64, r: f64, hole: f64, span: Vec<u32>, in_pad: bool }
#[derive(Deserialize)]
pub struct Ask { via: Via, apart: f64, source: Vec<Item>, targets: Vec<Item>, others: Vec<Item>, barred: Vec<P>, count: usize }

/// `primitives.point_segment`.
fn point_segment(p: P, a: P, b: P) -> f64 {
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    let l2 = dx * dx + dy * dy;
    if l2 == 0.0 { return hypot(p.0 - a.0, p.1 - a.1) }
    let t = ((p.0 - a.0) * dx + (p.1 - a.1) * dy) / l2;
    let t = if t < 0.0 { 0.0 } else if t > 1.0 { 1.0 } else { t };
    hypot(p.0 - (a.0 + t * dx), p.1 - (a.1 + t * dy))
}
/// `primitives.point_in_polygon`.
fn point_in_polygon(p: P, poly: &[P]) -> bool {
    let (mut inside, mut a) = (false, poly[poly.len() - 1]);
    for b in poly {
        if (a.1 > p.1) != (b.1 > p.1) && p.0 < (a.0 - b.0) * (p.1 - b.1) / (a.1 - b.1) + b.0 { inside = !inside }
        a = *b;
    }
    inside
}
/// `primitives.point_polygon_edges`.
fn point_polygon_edges(p: P, poly: &[P]) -> f64 {
    let (mut best, mut a) = (f64::INFINITY, poly[poly.len() - 1]);
    for b in poly {
        let d = point_segment(p, a, *b);
        if d < best { best = d }
        a = *b;
    }
    best
}
/// `primitives.core_distance` from a point.
fn distance(p: P, kind: Kind, core: &[P]) -> f64 {
    match kind {
        Kind::Point => hypot(p.0 - core[0].0, p.1 - core[0].1),
        Kind::Segment => point_segment(p, core[0], core[1]),
        Kind::Polygon => if point_in_polygon(p, core) { 0.0 } else { point_polygon_edges(p, core) },
    }
}
/// `via._gap`: from a point to the nearest copper of the items.
fn gap(p: P, items: &[Item]) -> f64 {
    let mut best = f64::INFINITY;
    for it in items { best = min(best, max(0.0, distance(p, it.kind, &it.core) - it.r)) }
    best
}

#[derive(Default)]
struct Index { cells: FxHashMap<(i64, i64), Vec<u32>> }
impl Index {
    fn span(a: f64, b: f64) -> std::ops::RangeInclusive<i64> { (a / BUCKET).floor() as i64..=(b / BUCKET).floor() as i64 }
    fn of(items: &[Item]) -> Index {
        let mut ix = Index::default();
        for (k, it) in items.iter().enumerate() {
            let (mut x0, mut y0, mut x1, mut y1) = (f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY);
            for p in &it.core { x0 = x0.min(p.0); y0 = y0.min(p.1); x1 = x1.max(p.0); y1 = y1.max(p.1) }
            for i in Self::span(x0 - it.r, x1 + it.r) { for j in Self::span(y0 - it.r, y1 + it.r) { ix.cells.entry((i, j)).or_default().push(k as u32) } }
        }
        ix
    }
    /// Every item whose box may meet the box round `at` (an item in several buckets comes several times).
    fn near(&self, at: P, reach: f64) -> impl Iterator<Item = u32> + '_ {
        let ys = Self::span(at.1 - reach, at.1 + reach);
        Self::span(at.0 - reach, at.0 + reach).flat_map(move |i| ys.clone().map(move |j| (i, j))).flat_map(|c| self.cells.get(&c).into_iter().flatten().copied())
    }
}

pub struct Ground {
    raw: Raw, copper: Index, holes: Index, keepouts: Index, paste: Index, edges: Index, grid: Vec<P>,
    /// (a net, the items of it met so far by their bits: every grid point's `gap` from one)
    far: (i32, FxHashMap<Vec<u64>, Vec<f64>>),
}
/// A grid point by its detour, then its coordinates: the least first out of a `BinaryHeap`.
struct Next(f64, P);
impl PartialEq for Next { fn eq(&self, o: &Self) -> bool { self.cmp(o) == Ordering::Equal } }
impl Eq for Next {}
impl PartialOrd for Next { fn partial_cmp(&self, o: &Self) -> Option<Ordering> { Some(self.cmp(o)) } }
impl Ord for Next {
    fn cmp(&self, o: &Self) -> Ordering { (o.0, o.1.0, o.1.1).partial_cmp(&(self.0, self.1.0, self.1.1)).unwrap() }
}

impl Ground {
    pub fn new(raw: Raw) -> Ground {
        let grid = raw.ys.iter().flat_map(|y| raw.xs.iter().map(move |x| (*x, *y))).collect();
        Ground { copper: Index::of(&raw.copper), holes: Index::of(&raw.holes), keepouts: Index::of(&raw.keepouts), paste: Index::of(&raw.paste),
                 edges: Index::of(&raw.edges), grid, far: (-1, FxHashMap::default()), raw }
    }

    /// `Kernel.via_legal`. Only what can break a rule is looked at: an item further than the rules reach cannot.
    pub fn legal(&self, at: P, v: &Via) -> bool {
        let g = &self.raw;
        let horizon = g.reach + MARGIN_HORIZON;
        let reach = v.r + horizon;
        // (the kernel rounds a margin to six decimals before it compares)
        let bad = |margin: f64| if (margin + GEOM_EPS).abs() > ROUNDS { margin < -GEOM_EPS } else { round6(margin) < -GEOM_EPS };
        let span = v.span.iter().fold(0u64, |m, l| m | 1 << l);
        for k in self.copper.near(at, reach) {
            let it = &g.copper[k as usize];
            // (an item on several of the via's layers is judged once, on the first of them)
            let Some(layer) = v.span.iter().find(|l| it.layers >> **l & 1 == 1) else { continue };
            let d = distance(at, it.kind, &it.core);
            if d - v.r - it.r > horizon { continue }
            if it.net == v.net {
                if g.plan && !v.in_pad && it.surface && bad(d - v.r - it.r) { return false }
                continue;
            }
            let open = it.open.get(*layer as usize).copied().unwrap_or(0.0);
            let own = if it.cl > open { it.cl } else { open };
            let need = if v.cq > own { v.cq } else { own };
            if bad(d - v.r - it.r - need) || bad(d - v.hole - it.r - g.hole_clearance) { return false }
        }
        for k in self.holes.near(at, reach) {
            let h = &g.holes[k as usize];
            if h.layers & span == 0 { continue }
            let d = distance(at, h.kind, &h.core);
            if d - v.r - h.r > horizon { continue }
            if h.net != v.net && bad(d - v.r - h.r - g.hole_clearance) { return false }
            if bad(d - v.hole - h.r - g.hole_to_hole) { return false }
        }
        for k in self.keepouts.near(at, reach) {
            let z = &g.keepouts[k as usize];
            if z.layers & span != 0 { let gap = distance(at, Kind::Polygon, &z.core) - v.r; if gap <= horizon && bad(gap) { return false } }
        }
        if g.plan && !v.in_pad {
            for k in self.paste.near(at, reach) {
                let p = &g.paste[k as usize];
                if p.layers & span != 0 { let gap = distance(at, Kind::Polygon, &p.core) - v.r; if gap <= horizon && bad(gap) { return false } }
            }
        }
        let crossed: Vec<&Vec<P>> = if !point_in_polygon(at, &g.outline) { vec![&g.outline] } else { g.cutouts.iter().filter(|c| point_in_polygon(at, c)).collect() };
        for poly in crossed { if bad(-(point_polygon_edges(at, poly) + v.r + g.edge)) { return false } }
        for k in self.edges.near(at, reach) {
            let e = &g.edges[k as usize];
            let gap = distance(at, e.kind, &e.core) - v.r;
            if gap <= horizon && bad(gap - g.edge) { return false }
        }
        true
    }

    /// Every grid point's `gap` from the nearest of the items, each item's distances kept while the net is the same.
    fn nearest(&mut self, net: i32, items: &[Item]) -> Vec<f64> {
        if self.far.0 != net { self.far = (net, FxHashMap::default()) }
        let mut out = vec![f64::INFINITY; self.grid.len()];
        for it in items {
            let key: Vec<u64> = it.core.iter().flat_map(|p| [p.0.to_bits(), p.1.to_bits()]).chain([it.r.to_bits(), it.kind as u64]).collect();
            let grid = &self.grid;
            let far = self.far.1.entry(key).or_insert_with(|| grid.iter().map(|p| max(0.0, distance(*p, it.kind, &it.core) - it.r)).collect());
            for (o, f) in out.iter_mut().zip(far.iter()) { *o = min(*o, *f) }
        }
        out
    }

    /// `via.Ground.sites`: the grid's points by their detour from the source through them to the targets, each taken if a
    /// via is legal there and it stands clear of those taken before.
    pub fn sites(&mut self, a: &Ask) -> Vec<P> {
        let (from, to) = (self.nearest(a.via.net, &a.source), self.nearest(a.via.net, &a.targets));
        let mut heap: BinaryHeap<Next> = self.grid.iter().zip(from.iter().zip(&to)).map(|(p, (f, t))| Next(f + t, *p)).collect::<Vec<_>>().into();
        let mut out = a.barred.clone();
        let n = out.len();
        while out.len() - n < a.count && let Some(Next(_, at)) = heap.pop() {
            if out.iter().all(|q| dist(at, *q) >= a.apart) && self.legal(at, &a.via) && (a.others.is_empty() || gap(at, &a.others) >= a.apart - a.via.r) { out.push(at) }
        }
        out.split_off(n)
    }
}

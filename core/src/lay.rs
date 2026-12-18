//! `topo/layer.py`'s `Layer` and `topo/mesh.py`'s `planarize` and `Mesh`, as they are built from a board's obstacles:
//! the same points, triangles, forced sides and owners, in the same order.
use crate::board::{E, NONE, Ob, inside, nm, on_segment, orient};
use crate::num::{P, Sum, dist, hypot, max, min};
use rustc_hash::{FxHashMap, FxHashSet};
use serde::Serialize;

const SUPER_REACH: i64 = 20;            // `mesh.SUPER_REACH`
const MESH_BUCKET: i64 = 1_000_000;     // `mesh.BUCKET`, nm
const BUCKET: f64 = 1.0;                // `layer.BUCKET`, mm
const NM_PER_MM: f64 = 1e6;
const ON_TOL: f64 = 2e-6;               // `layer.ON_TOL`
type I = (i64, i64);
type T = [u32; 3];

// ------------------------------------------------------------------------------------- whole numbers of any size needed
/// The sign of x1 * y1 - x2 * y2 + x3 * y3, exact where the products pass 128 bits (the helper corners lie far out).
fn sign3(t: [(i128, i128); 3]) -> i32 {
    // each product as sign and 256 bits (four limbs of 64, least first)
    fn mul(x: i128, y: i128) -> (bool, [u64; 4]) {
        let (a, b) = (x.unsigned_abs(), y.unsigned_abs());
        let (a0, a1, b0, b1) = (a as u64 as u128, a >> 64, b as u64 as u128, b >> 64);
        let (ll, lh, hl, hh) = (a0 * b0, a0 * b1, a1 * b0, a1 * b1);
        let mid = (ll >> 64) + (lh as u64 as u128) + (hl as u64 as u128);
        let top = hh + (lh >> 64) + (hl >> 64) + (mid >> 64);
        ((x < 0) != (y < 0) && a != 0 && b != 0, [ll as u64, mid as u64, top as u64, (top >> 64) as u64])
    }
    fn add(a: &mut [u64; 5], b: &[u64; 4]) { let mut c = 0u128; for k in 0..5 { let s = a[k] as u128 + if k < 4 { b[k] as u128 } else { 0 } + c; a[k] = s as u64; c = s >> 64 } }
    let (mut pos, mut neg) = ([0u64; 5], [0u64; 5]);
    for (k, (x, y)) in t.iter().enumerate() {
        let (minus, m) = mul(*x, *y);
        add(if minus != (k == 1) { &mut neg } else { &mut pos }, &m);
    }
    for k in (0..5).rev() { if pos[k] != neg[k] { return if pos[k] > neg[k] { 1 } else { -1 } } }
    0
}
/// `mesh.in_circle`'s sign.
fn in_circle(a: I, b: I, c: I, d: I) -> i32 {
    let f = |p: I| ((p.0 - d.0) as i128, (p.1 - d.1) as i128);
    let (a, b, c) = (f(a), f(b), f(c));
    sign3([(a.0 * a.0 + a.1 * a.1, b.0 * c.1 - b.1 * c.0), (b.0 * b.0 + b.1 * b.1, a.0 * c.1 - a.1 * c.0), (c.0 * c.0 + c.1 * c.1, a.0 * b.1 - a.1 * b.0)])
}
fn crosses(a: I, b: I, c: I, d: I) -> bool {
    let (o1, o2) = (orient(a, b, c), orient(a, b, d));
    if (o1 > 0) == (o2 > 0) || o1 == 0 || o2 == 0 { return false }
    let (o3, o4) = (orient(c, d, a), orient(c, d, b));
    (o3 > 0) != (o4 > 0) && o3 != 0 && o4 != 0
}
/// `mesh._round_div`.
fn round_div(n: i128, d: i128) -> i128 {
    let (n, d) = if d < 0 { (-n, -d) } else { (n, d) };
    if n >= 0 { (2 * n + d) / (2 * d) } else { -((-2 * n + d) / (2 * d)) }
}

// ----------------------------------------------------------------------------------------------------------- planarize
/// Lists by key, the keys in the order they were first met (a Python dict of lists).
struct Lists<K> { at: FxHashMap<K, usize>, all: Vec<(K, Vec<u32>)> }
impl<K: std::hash::Hash + Eq + Copy> Lists<K> {
    fn new() -> Self { Lists { at: FxHashMap::default(), all: vec![] } }
    fn list(&mut self, k: K) -> &mut Vec<u32> {
        let n = self.all.len();
        let i = *self.at.entry(k).or_insert(n);
        if i == n { self.all.push((k, vec![])) }
        &mut self.all[i].1
    }
    fn get(&self, k: &K) -> &[u32] { self.at.get(k).map_or(&[], |i| &self.all[*i].1) }
}

/// `mesh.planarize`.
pub fn planarize(points: &[I], segments: &[(u32, u32)]) -> (Vec<I>, Vec<E>) {
    let (mut index, mut pts): (FxHashMap<I, u32>, Vec<I>) = (FxHashMap::default(), vec![]);
    fn point(index: &mut FxHashMap<I, u32>, pts: &mut Vec<I>, p: I) -> u32 {
        *index.entry(p).or_insert_with(|| { pts.push(p); pts.len() as u32 - 1 })
    }
    let mut segs: FxHashSet<E> = FxHashSet::default();
    for (u, v) in segments {
        let (a, b) = (point(&mut index, &mut pts, points[*u as usize]), point(&mut index, &mut pts, points[*v as usize]));
        if a != b { segs.insert((a.min(b), a.max(b))); }
    }
    for p in points { point(&mut index, &mut pts, *p); }
    loop {
        let mut list: Vec<E> = segs.iter().copied().collect();
        list.sort_unstable();
        let (mut grid, mut pgrid) = (Lists::<I>::new(), Lists::<I>::new());
        for (k, (u, v)) in list.iter().enumerate() {
            let (a, b) = (pts[*u as usize], pts[*v as usize]);
            for i in a.0.min(b.0).div_euclid(MESH_BUCKET)..=a.0.max(b.0).div_euclid(MESH_BUCKET) {
                for j in a.1.min(b.1).div_euclid(MESH_BUCKET)..=a.1.max(b.1).div_euclid(MESH_BUCKET) { grid.list((i, j)).push(k as u32) }
            }
        }
        for (i, p) in pts.iter().enumerate() { pgrid.list((p.0.div_euclid(MESH_BUCKET), p.1.div_euclid(MESH_BUCKET))).push(i as u32) }
        // (the points that cut a segment: sets, and the segments in the order they were first cut)
        let mut cuts = Lists::<u32>::new();
        let cut = |cuts: &mut Lists<u32>, k: u32, i: u32| { let on = cuts.list(k); if !on.contains(&i) { on.push(i) } };
        for (cell, ks) in &grid.all {
            for k in ks {
                let (u, v) = list[*k as usize];
                for i in pgrid.get(cell) {
                    if *i != u && *i != v && on_segment(pts[u as usize], pts[v as usize], pts[*i as usize]) { cut(&mut cuts, *k, *i) }
                }
            }
            for x in 0..ks.len() {
                for y in 0..x {
                    let (k, j) = (ks[x], ks[y]);
                    let ((a, b), (c, d)) = (list[k as usize], list[j as usize]);
                    if a == c || a == d || b == c || b == d { continue }
                    let (pa, pb, pc, pd) = (pts[a as usize], pts[b as usize], pts[c as usize], pts[d as usize]);
                    if !crosses(pa, pb, pc, pd) { continue }
                    let w = |v: i64| v as i128;
                    let den = w(pb.0 - pa.0) * w(pd.1 - pc.1) - w(pb.1 - pa.1) * w(pd.0 - pc.0);
                    let num = w(pc.0 - pa.0) * w(pd.1 - pc.1) - w(pc.1 - pa.1) * w(pd.0 - pc.0);
                    let at = (pa.0 + round_div(w(pb.0 - pa.0) * num, den) as i64, pa.1 + round_div(w(pb.1 - pa.1) * num, den) as i64);
                    let i = point(&mut index, &mut pts, at);
                    for (s, (e, f)) in [(k, (a, b)), (j, (c, d))] { if i != e && i != f { cut(&mut cuts, s, i) } }
                }
            }
        }
        if cuts.all.is_empty() { return (pts, list) }
        for (k, on) in &mut cuts.all {
            let (u, v) = list[*k as usize];
            segs.remove(&(u, v));
            let a = pts[u as usize];
            let far = |i: u32| { let p = pts[i as usize]; ((p.0 - a.0) as i128).pow(2) + ((p.1 - a.1) as i128).pow(2) };
            on.sort_unstable_by_key(|i| (far(*i), *i));
            let chain: Vec<u32> = std::iter::once(u).chain(on.iter().copied()).chain(std::iter::once(v)).collect();
            for w in chain.windows(2) { if w[0] != w[1] { segs.insert((w[0].min(w[1]), w[0].max(w[1]))); } }
        }
    }
}

// ---------------------------------------------------------------------------------------------------------------- Mesh
/// `mesh.Mesh` while it is built. `side` remembers when each side came (a Python dict's order).
pub struct Mesh {
    pub points: Vec<I>, pub n: u32, side: FxHashMap<E, (T, u64)>, seq: u64, out: Vec<Vec<u32>>,
    pub forced: FxHashSet<E>, pub spoke: Vec<u32>, spoke_seq: Vec<u64>, last: T,
}
impl Mesh {
    pub fn new(points: Vec<I>) -> Mesh {
        let n = points.len() as u32;
        let (x0, x1) = (points.iter().map(|p| p.0).min().unwrap(), points.iter().map(|p| p.0).max().unwrap());
        let (y0, y1) = (points.iter().map(|p| p.1).min().unwrap(), points.iter().map(|p| p.1).max().unwrap());
        let (cx, cy) = ((x0 + x1).div_euclid(2), (y0 + y1).div_euclid(2));
        let r = SUPER_REACH * (x1 - x0).max(y1 - y0).max(1);
        let mut points = points;
        points.extend([(cx - 2 * r, cy - r), (cx + 2 * r, cy - r), (cx, cy + 2 * r)]);
        let np = points.len();
        let mut m = Mesh { points, n, side: FxHashMap::default(), seq: 0, out: vec![vec![]; np], forced: FxHashSet::default(), spoke: vec![NONE; np],
                           spoke_seq: vec![0; np], last: [n, n + 1, n + 2] };
        m.add([n, n + 1, n + 2]);
        m.last = [n, n + 1, n + 2];
        for i in 0..n { m.insert(i) }
        m
    }
    fn p(&self, i: u32) -> I { self.points[i as usize] }
    fn get(&self, u: u32, v: u32) -> Option<T> { self.side.get(&(u, v)).map(|x| x.0) }
    fn add(&mut self, t: T) {
        let k = (0..3).min_by_key(|k| t[*k]).unwrap();
        let t = [t[k], t[(k + 1) % 3], t[(k + 2) % 3]];
        for k in 0..3 {
            let e = (t[k], t[(k + 1) % 3]);
            self.seq += 1;
            match self.side.get_mut(&e) { Some(x) => x.0 = t, None => { self.side.insert(e, (t, self.seq)); self.out[e.0 as usize].push(e.1) } }
            if self.spoke[e.0 as usize] == NONE { self.spoke_seq[e.0 as usize] = self.seq }
            self.spoke[e.0 as usize] = e.1;
        }
    }
    fn drop(&mut self, t: T) {
        let mut s = t;
        s.sort_unstable();
        for k in 0..3 {
            let e = (t[k], t[(k + 1) % 3]);
            if let Some(mut x) = self.get(e.0, e.1) {
                x.sort_unstable();
                if x == s { self.side.remove(&e); self.out[e.0 as usize].retain(|v| *v != e.1) }
            }
        }
    }
    /// The sides as Python's dict holds them: in the order they came.
    pub fn sides(&self) -> Vec<(E, T)> {
        let mut all: Vec<(u64, E, T)> = self.side.iter().map(|(e, (t, s))| (*s, *e, *t)).collect();
        all.sort_unstable();
        all.into_iter().map(|(_, e, t)| (e, t)).collect()
    }
    /// The points in the order they were first joined to another (the order of Python's `_spoke`).
    pub fn spokes(&self) -> Vec<(u32, u32)> {
        let mut all: Vec<(u64, u32)> = (0..self.spoke.len() as u32).filter(|v| self.spoke[*v as usize] != NONE).map(|v| (self.spoke_seq[v as usize], v)).collect();
        all.sort_unstable();
        all.into_iter().map(|(_, v)| (v, self.spoke[v as usize])).collect()
    }
    pub fn last(&self) -> T { self.last }
    pub fn triangles(&self) -> Vec<T> {
        let mut all: Vec<T> = self.side.values().map(|x| x.0).collect();
        all.sort_unstable();
        all.dedup();
        all
    }
    fn locate(&mut self, p: I) -> T {
        let mut t = self.last;
        if self.get(t[0], t[1]) != Some(t) { t = self.side.values().min_by_key(|x| x.1).unwrap().0 }
        for _ in 0..self.side.len() + 3 {
            match (0..3).find(|k| orient(self.p(t[*k]), self.p(t[(k + 1) % 3]), p) < 0) {
                Some(k) => t = self.get(t[(k + 1) % 3], t[k]).expect("locate: outside the triangulation"),
                None => { self.last = t; return t }
            }
        }
        self.sides().into_iter().map(|x| x.1).find(|t| (0..3).all(|k| orient(self.p(t[k]), self.p(t[(k + 1) % 3]), p) >= 0))
            .expect("locate: outside the triangulation")
    }
    fn insert(&mut self, i: u32) {
        let p = self.p(i);
        let first = self.locate(p);
        let (mut hole, mut stack) = (vec![first], vec![first]);
        while let Some(t) = stack.pop() {
            for k in 0..3 {
                if let Some(nb) = self.get(t[(k + 1) % 3], t[k]) && !hole.contains(&nb) && in_circle(self.p(nb[0]), self.p(nb[1]), self.p(nb[2]), p) > 0 {
                    hole.push(nb);
                    stack.push(nb);
                }
            }
        }
        hole.sort_unstable();
        let mut rim = vec![];
        for t in &hole {
            for k in 0..3 { if self.get(t[(k + 1) % 3], t[k]).is_none_or(|nb| !hole.contains(&nb)) { rim.push((t[k], t[(k + 1) % 3])) } }
        }
        for t in &hole { self.drop(*t) }
        let mut first = None;
        for (u, v) in rim {
            if orient(self.p(u), self.p(v), p) > 0 { self.add([u, v, i]); first.get_or_insert((u, v)); }
        }
        let (u, v) = first.unwrap();
        self.last = self.get(u, v).unwrap();
    }
    fn has_side(&self, u: u32, v: u32) -> bool { self.side.contains_key(&(u, v)) || self.side.contains_key(&(v, u)) }
    fn third(t: T, a: u32, b: u32) -> u32 { *t.iter().find(|x| **x != a && **x != b).unwrap() }
    /// `Mesh.around`; None where the point's triangles close no ring (Python's KeyError).
    fn around(&mut self, i: u32) -> Option<Vec<u32>> {
        let mut first = self.spoke[i as usize];
        if first == NONE || !self.side.contains_key(&(i, first)) {
            first = *self.out[i as usize].iter().min_by_key(|v| self.side[&(i, **v)].1).expect("around: a point in no triangle");
            self.spoke[i as usize] = first;
        }
        let (mut ring, mut v) = (vec![], first);
        loop {
            ring.push(v);
            v = Self::third(self.get(i, v)?, i, v);
            if v == first { return Some(ring) }
        }
    }
    /// `Mesh.constrain`.
    pub fn constrain(&mut self, u: u32, v: u32) {
        if !self.has_side(u, v) {
            let mut queue: std::collections::VecDeque<(u32, u32)> = self.crossed(u, v).into();
            let mut guard = 0;
            while let Some((a, b)) = queue.pop_front() {
                let (t1, t2) = (self.get(a, b).unwrap(), self.get(b, a).unwrap());
                let (c, d) = (Self::third(t1, a, b), Self::third(t2, a, b));
                assert!(!self.forced.contains(&(a.min(b), a.max(b))), "constrain: {u}-{v} crosses the forced side {a}-{b}");
                if orient(self.p(c), self.p(d), self.p(a)) * orient(self.p(c), self.p(d), self.p(b)) < 0 {
                    self.drop(t1);
                    self.drop(t2);
                    self.add([a, d, c]);
                    self.add([d, b, c]);
                    if !((c == u && d == v) || (c == v && d == u)) && crosses(self.p(u), self.p(v), self.p(c), self.p(d)) { queue.push_back((c, d)) }
                    guard = 0;
                } else {
                    queue.push_back((a, b));
                    guard += 1;
                    assert!(guard <= queue.len() + 1, "constrain: cannot force {u}-{v} (a point lies on it?)");
                }
            }
            assert!(self.has_side(u, v), "constrain: {u}-{v} was not made a side");
        }
        self.forced.insert((u.min(v), u.max(v)));
    }
    fn crossed(&mut self, u: u32, v: u32) -> Vec<(u32, u32)> {
        let (pu, pv) = (self.p(u), self.p(v));
        let ring = match self.around(u) {
            Some(r) => r,
            None => { let mut o: Vec<u32> = self.out[u as usize].clone(); o.sort_unstable_by_key(|b| self.side[&(u, *b)].1); o }
        };
        let mut start = None;
        for b in ring {
            let Some(t) = self.get(u, b) else { continue };
            let c = Self::third(t, u, b);
            let (ob, oc) = (orient(pu, pv, self.p(b)), orient(pu, pv, self.p(c)));
            if ob == 0 || oc == 0 {
                let on = if ob == 0 { b } else { c };
                assert!(on == v || !on_segment(pu, pv, self.p(on)), "constrain: point {on} lies on {u}-{v}");
            }
            if ob < 0 && 0 < oc { start = Some((b, c)); break }
        }
        let mut out = vec![start.unwrap_or_else(|| panic!("constrain: no triangle at {u} faces {v}"))];
        loop {
            let (a, b) = out[out.len() - 1];
            let w = Self::third(self.get(b, a).unwrap(), a, b);
            if w == v { return out }
            let o = orient(pu, pv, self.p(w));
            assert!(o != 0, "constrain: point {w} lies on {u}-{v}");
            out.push(if o > 0 { (a, w) } else { (w, b) });
        }
    }
}

// --------------------------------------------------------------------------------------------------------------- Layer
/// `layer._on`: is the point within ON_TOL of one of the polygon's sides?
fn on(poly: &[P], p: P) -> bool {
    (0..poly.len()).any(|k| {
        let (a, b) = (poly[k], poly[(k + 1) % poly.len()]);
        let (dx, dy) = (b.0 - a.0, b.1 - a.1);
        let d2 = dx * dx + dy * dy;
        let t = if d2 == 0.0 { 0.0 } else { max(0.0, min(1.0, ((p.0 - a.0) * dx + (p.1 - a.1) * dy) / d2)) };
        hypot(p.0 - a.0 - t * dx, p.1 - a.1 - t * dy) <= ON_TOL
    })
}

/// A layer as `Layer.__init__` leaves it, in Python's own order of everything.
#[derive(Serialize)]
pub struct Built {
    points: Vec<I>, n: u32, sides: Vec<(E, T)>, forced: Vec<E>, spoke: Vec<(u32, u32)>, last: T, xy: Vec<P>,
    owners: Vec<Vec<i32>>, roots: Vec<Vec<Option<P>>>, proud: Vec<Vec<f64>>, solid: Vec<(T, Vec<i32>)>, ends: Vec<(i32, Vec<E>)>,
}

/// obs: the obstacles; rims: the outline and the cut-outs.
pub fn build(obs: &[Ob], rims: &[Vec<P>]) -> Built {
    let (mut pts, mut segs) = (vec![], vec![]);
    for poly in obs.iter().map(|o| &o.poly).chain(rims) {
        let (base, n) = (pts.len() as u32, poly.len() as u32);
        pts.extend(poly.iter().map(|p| nm(*p)));
        segs.extend((0..n).map(|k| (base + k, base + (k + 1) % n)));
    }
    let (points, segments) = planarize(&pts, &segs);
    let mut m = Mesh::new(points);
    for (u, v) in segments { m.constrain(u, v) }
    let xy: Vec<P> = m.points.iter().map(|p| (p.0 as f64 / NM_PER_MM, p.1 as f64 / NM_PER_MM)).collect();
    let cell = |x: f64, y: f64| ((x / BUCKET).floor() as i64, (y / BUCKET).floor() as i64);
    let mut index = Lists::<I>::new();
    for (k, ob) in obs.iter().enumerate() {
        let ((i0, j0), (i1, j1)) = (cell(ob.bbox.0, ob.bbox.1), cell(ob.bbox.2, ob.bbox.3));
        for i in i0..=i1 { for j in j0..=j1 { index.list((i, j)).push(k as u32) } }
    }
    let (mut owners, mut roots, mut proud) = (vec![], vec![], vec![]);
    for p in &xy[..m.n as usize] {
        let mut own: Vec<i32> = index.get(&cell(p.0, p.1)).iter().filter(|k| on(&obs[**k as usize].poly, *p) || inside(&obs[**k as usize].poly, *p)).map(|k| *k as i32).collect();
        own.extend((0..rims.len()).filter(|k| on(&rims[*k], *p)).map(|k| -1 - k as i32));
        let rs: Vec<Option<P>> = own.iter().map(|k| if *k >= 0 { obs[*k as usize].root(*p) } else { None }).collect();
        proud.push(own.iter().zip(&rs).map(|(k, r)| r.map_or(0.0, |r| max(0.0, dist(*p, r) - obs[*k as usize].grow))).collect());
        owners.push(own);
        roots.push(rs);
    }
    for _ in 0..3 { owners.push(vec![-1]); roots.push(vec![None]); proud.push(vec![0.0]) }
    let mut solid: FxHashMap<T, Vec<i32>> = FxHashMap::default();
    let tris = m.triangles();
    for t in &tris {
        let (mut sx, mut sy) = (Sum::default(), Sum::default());
        for i in t { sx.add(xy[*i as usize].0); sy.add(xy[*i as usize].1) }
        let c = (sx.get() / 3.0, sy.get() / 3.0);
        if t.iter().any(|i| m.n <= *i && *i < m.n + 3) || !inside(&rims[0], c) || rims[1..].iter().any(|r| inside(r, c)) { solid.insert(*t, vec![-1]); continue }
        let own: Vec<i32> = index.get(&cell(c.0, c.1)).iter().filter(|k| inside(&obs[**k as usize].poly, c)).map(|k| *k as i32).collect();
        if !own.is_empty() { solid.insert(*t, own); }
    }
    let sides = m.sides();
    // (in the order Python's dict of sides gives them: the order in which a wire's ends are tried)
    let (mut at, mut ends): (FxHashMap<i32, usize>, Vec<(i32, Vec<E>)>) = (FxHashMap::default(), vec![]);
    for ((u, v), t) in &sides {
        let e = (*u.min(v), *u.max(v));
        if solid.contains_key(t) || !m.forced.contains(&e) { continue }
        let Some(back) = m.get(*v, *u) else { continue };
        for k in solid.get(&back).map_or(&[][..], |s| s) {
            if *k >= 0 && obs[*k as usize].copper {
                let i = *at.entry(*k).or_insert_with(|| { ends.push((*k, vec![])); ends.len() - 1 });
                ends[i].1.push(e);
            }
        }
    }
    let mut forced: Vec<E> = m.forced.iter().copied().collect();
    forced.sort_unstable();
    let solid = tris.iter().filter_map(|t| solid.get(t).map(|s| (*t, s.clone()))).collect();
    Built { n: m.n, sides, forced, spoke: m.spokes(), last: m.last(), points: m.points, xy, owners, roots, proud, solid, ends }
}

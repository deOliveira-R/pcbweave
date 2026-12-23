//! One copper layer: the triangulation (`topo/mesh.py`), what stands on it (`topo/layer.py`) and the wires
//! (`topo/sketch.py`), as flat tables. A point, a wire and an obstacle have the numbers they have in Python;
//! a triangle and a side have numbers of their own, which nothing may depend on.
use crate::num::{P, Sum, dist, max, min, point_segment, turn};
use rustc_hash::FxHashMap;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};

pub const NONE: u32 = u32::MAX;
pub const CENTRE: u8 = 3;
pub const ROOM_EPS: f64 = 1e-6;
pub const RIP_COST: f64 = 4.0;
const NM_PER_MM: f64 = 1_000_000.0;

pub type E = (u32, u32);
/// A crossing: the wire and its index in the wire's path.
pub type X = (u32, u32);
/// A region of a triangle: (corner, band) or (CENTRE, 0).
pub type Region = (u8, u32);
pub type Bands = [Vec<X>; 3];

static STAMPS: AtomicU64 = AtomicU64::new(1);
pub fn new_stamp() -> u64 { STAMPS.fetch_add(1, Ordering::Relaxed) }

pub fn key(u: u32, v: u32) -> E { if u < v { (u, v) } else { (v, u) } }
pub fn nm(p: P) -> (i64, i64) { ((p.0 * NM_PER_MM).round_ties_even() as i64, (p.1 * NM_PER_MM).round_ties_even() as i64) }

#[derive(Clone, Debug)]
pub struct Ob {
    pub poly: Vec<P>, pub net: i32, pub cl: f64, pub copper: bool, pub core: Vec<P>, pub grow: f64, pub also: Vec<i32>,
    pub bbox: (f64, f64, f64, f64), pub gone: bool,
}
impl Ob {
    pub fn new(poly: Vec<P>, net: i32, cl: f64, copper: bool, core: Vec<P>, grow: f64, also: Vec<i32>) -> Self {
        let mut b = (f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY);
        for p in &poly { b = (min(b.0, p.0), min(b.1, p.1), max(b.2, p.0), max(b.3, p.1)) }
        Ob { poly, net, cl, copper, core, grow, also, bbox: b, gone: false }
    }
    pub fn same(&self, net: i32) -> bool { self.copper && net >= 0 && (self.net == net || self.also.contains(&net)) }
    /// The sides of the core: `layer._root`'s and `check._walls`' lines.
    pub fn lines(c: &[P]) -> Vec<(P, P)> {
        match c.len() { 1 => vec![(c[0], c[0])], 2 => vec![(c[0], c[1])], n => (0..n).map(|k| (c[k], c[(k + 1) % n])).collect() }
    }
    pub fn root(&self, x: P) -> Option<P> {
        if self.core.is_empty() || self.grow <= 0.0 || (self.core.len() > 2 && inside(&self.core, x)) { return None }
        let mut best: Option<(f64, P)> = None;
        for (a, b) in Self::lines(&self.core) {
            let f = crate::num::foot(x, a, b);
            let d = dist(x, f);
            if best.is_none_or(|b| d < b.0) { best = Some((d, f)) }
        }
        best.map(|b| b.1)
    }
}
pub fn inside(poly: &[P], p: P) -> bool {
    let mut ins = false;
    for k in 0..poly.len() {
        let (a, b) = (poly[k], poly[(k + 1) % poly.len()]);
        if (a.1 > p.1) != (b.1 > p.1) && p.0 < a.0 + (p.1 - a.1) * (b.0 - a.0) / (b.1 - a.1) { ins = !ins }
    }
    ins
}

#[derive(Clone, Copy, Debug)]
pub struct Owner { pub k: i32, pub root: Option<P>, pub proud: f64 }

/// What a price calls a point: the mesh point, one via's site, or any via.
#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Debug)]
pub enum Name { Point(u32), Any, Site(u64, u64), Wall(u32, u32) }
pub fn site_name(p: P) -> Name { Name::Site((p.0 + 0.0).to_bits(), (p.1 + 0.0).to_bits()) }
pub fn beside<const N: usize>(mut n: [Name; N]) -> [Name; N] {
    if !n.iter().all(|x| matches!(x, Name::Site(..))) {
        for x in &mut n { if matches!(x, Name::Site(..)) { *x = Name::Any } }
    }
    n
}
pub fn pair(a: Name, b: Name) -> (Name, Name) { if a <= b { (a, b) } else { (b, a) } }
/// A place as the prices know it (`Sketch.named`).
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub enum Named { Side(Name, Name), Cut(Name, Name), Corner([u32; 3], u8), At(Name, Name, Name) }
/// The far end of a straight cut (`Sketch.cuts`): a mesh point, or the inside of a wall.
#[derive(Clone, Copy, PartialEq, Debug, serde::Serialize)]
#[serde(untagged)]
pub enum Far { Point(u32), Wall(u32, u32) }
/// A place of `overfull`, while the mesh stands as it is.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Place { Cut(u32, Far), Side(u32), Corner(u32, u8) }

#[derive(Clone, Debug)]
pub struct Wire { pub net: i32, pub conn: i32, pub width: f64, pub clearance: f64, pub path: Vec<u32> }
/// One wire as the sums of room see it.
#[derive(Clone, Copy, Debug)]
pub struct W { pub net: i32, pub width: f64, pub clearance: f64 }
impl W { pub fn pitch(&self, b: &W) -> f64 { self.width / 2.0 + max(self.clearance, b.clearance) + b.width / 2.0 } }

pub struct SelfCrossing;
pub type Strip = (Vec<u32>, Vec<E>, Vec<E>);
/// `Sketch.beyond`: (the wires that pass by where the point stands, those that pass wherever it stands).
pub type Between = (Vec<(u8, u32, X, bool)>, Vec<X>);
/// `Sketch.joins`: the wire's own part of its path, and the trunk it lies on at either end.
#[derive(Clone, Copy)]
pub struct Join { pub base: usize, pub top: usize, pub a: Option<X>, pub b: Option<X> }

#[derive(Clone)]
pub struct Layer {
    pub pts: Vec<(i64, i64)>, pub xy: Vec<P>, pub n: u32,
    pub tris: Vec<[u32; 3]>, pub te: Vec<[u32; 3]>, free_t: Vec<u32>,
    pub edges: Vec<E>, pub et: Vec<[u32; 2]>, pub len: Vec<f64>, pub forced: Vec<bool>, free_e: Vec<u32>, loose: Vec<u32>,
    pub eid: FxHashMap<E, u32>, pub spoke: Vec<u32>, last: u32,
    pub obs: Vec<Arc<Ob>>, pub first: usize, pub rims: Arc<Vec<Arc<Ob>>>,
    pub closed: Arc<Vec<Arc<Ob>>>, // what no wire enters (`Layer.closed`)
    pub own: Vec<Option<Arc<[Owner]>>>, pub solid: Vec<Option<Arc<[i32]>>>, pub ends: FxHashMap<u32, Vec<u32>>,
    /// name of its own -> the obstacles that answer to it (`Sketch._answering`)
    pub answering: Arc<FxHashMap<i32, Vec<u32>>>,
    pub cross: Vec<Vec<X>>, pub since: Vec<u64>, seq: u64, // since: when the side was first crossed (Python's dict order)
    pub wires: Vec<Option<Arc<Wire>>>, pub outs: FxHashMap<u32, Vec<(u32, i32, f64)>>,
    pub history: FxHashMap<Named, f64>, pub blocked: FxHashMap<(i32, Name, Name), f64>, pub names: FxHashMap<u32, Name>,
    pub rips: FxHashMap<i32, u32>, pub present: f64, pub cuts: Vec<((u32, Far), bool, bool)>, pub stamp: u64,
}

pub fn orient(a: (i64, i64), b: (i64, i64), c: (i64, i64)) -> i32 {
    ((b.0 - a.0) as i128 * (c.1 - a.1) as i128 - (b.1 - a.1) as i128 * (c.0 - a.0) as i128).signum() as i32
}
/// > 0 when d lies inside the circle through a, b, c. Asked of the board's own points only (the helper corners are
/// too far out for the product to fit).
pub fn in_circle(a: (i64, i64), b: (i64, i64), c: (i64, i64), d: (i64, i64)) -> i32 {
    let f = |p: (i64, i64)| ((p.0 - d.0) as i128, (p.1 - d.1) as i128);
    let (a, b, c) = (f(a), f(b), f(c));
    ((a.0 * a.0 + a.1 * a.1) * (b.0 * c.1 - b.1 * c.0) - (b.0 * b.0 + b.1 * b.1) * (a.0 * c.1 - a.1 * c.0)
        + (c.0 * c.0 + c.1 * c.1) * (a.0 * b.1 - a.1 * b.0)).signum() as i32
}
pub fn crosses(a: (i64, i64), b: (i64, i64), c: (i64, i64), d: (i64, i64)) -> bool {
    let (o1, o2) = (orient(a, b, c), orient(a, b, d));
    if (o1 > 0) == (o2 > 0) || o1 == 0 || o2 == 0 { return false }
    let (o3, o4) = (orient(c, d, a), orient(c, d, b));
    (o3 > 0) != (o4 > 0) && o3 != 0 && o4 != 0
}
pub fn on_segment(a: (i64, i64), b: (i64, i64), p: (i64, i64)) -> bool {
    if orient(a, b, p) != 0 { return false }
    if a.0 != b.0 { a.0.min(b.0) < p.0 && p.0 < a.0.max(b.0) } else { a.1.min(b.1) < p.1 && p.1 < a.1.max(b.1) }
}

/// The corner two sides of a triangle share: sides 0-1 share corner 1, 1-2 corner 2, 0-2 corner 0.
#[inline]
pub fn shared(a: usize, b: usize) -> usize { match (a.min(b), a.max(b)) { (0, 1) => 1, (1, 2) => 2, _ => 0 } }

/// Width the wires need side by side (`Sketch._need`), with what the ends ask of the first and the last.
pub fn need(ws: &[W], cl_u: impl Fn(&W) -> f64, cl_v: impl Fn(&W) -> f64) -> f64 {
    if ws.is_empty() { return 0.0 }
    let (mut widths, mut gaps) = (Sum::default(), Sum::default());
    let (mut cur, mut first, mut prev) = (ws[0], None, None::<W>);
    // a run of one net's wires takes the room of its widest; a run is summed when it ends
    let mut close = |run: W, prev: &mut Option<W>| {
        widths.add(run.width);
        if let Some(p) = prev { gaps.add(max(p.clearance, run.clearance)) } else { first = Some(run) }
        *prev = Some(run);
    };
    for w in &ws[1..] {
        if cur.net == w.net { if w.width > cur.width { cur = *w } } else { close(cur, &mut prev); cur = *w }
    }
    close(cur, &mut prev);
    let mut total = widths.get();
    total += gaps.get();
    total += cl_u(&first.unwrap());
    total += cl_v(&cur);
    total
}

impl Layer {
    #[allow(clippy::too_many_arguments)]
    pub fn new(pts: Vec<(i64, i64)>, xy: Vec<P>, n: u32, tris: &[[u32; 3]], solid: Vec<Option<Vec<i32>>>, forced: &[E], spoke: Vec<u32>,
               obs: Vec<Ob>, rims: Vec<Ob>, own: Vec<Vec<Owner>>, ends: Vec<(u32, Vec<E>)>) -> Self {
        let mut answering: FxHashMap<i32, Vec<u32>> = FxHashMap::default();
        for (k, ob) in obs.iter().enumerate() { for a in &ob.also { answering.entry(*a).or_default().push(k as u32) } }
        let obs: Vec<Arc<Ob>> = obs.into_iter().map(Arc::new).collect();
        let rims: Vec<Arc<Ob>> = rims.into_iter().map(Arc::new).collect();
        let closed = Arc::new(rims.iter().chain(obs.iter().filter(|o| !o.copper)).cloned().collect());
        let mut l = Layer {
            pts, xy, n, tris: vec![], te: vec![], free_t: vec![], edges: vec![], et: vec![], len: vec![], forced: vec![], free_e: vec![],
            loose: vec![], eid: FxHashMap::default(), spoke: vec![], last: 0, first: obs.len(), obs, closed,
            rims: Arc::new(rims), own: own.into_iter().map(|o| if o.is_empty() { None } else { Some(o.into()) }).collect(),
            solid: vec![], ends: FxHashMap::default(), answering: Arc::new(answering), cross: vec![], since: vec![], seq: 0, wires: vec![],
            outs: FxHashMap::default(), history: FxHashMap::default(), blocked: FxHashMap::default(), names: FxHashMap::default(),
            rips: FxHashMap::default(), present: 3.0, cuts: vec![], stamp: new_stamp(),
        };
        l.spoke = vec![NONE; l.pts.len()];
        for (t, s) in tris.iter().zip(solid) { let i = l.add_tri(*t); l.solid[i as usize] = s.map(|s| s.into()) }
        l.spoke = spoke;
        for e in forced { let i = l.eid[e]; l.forced[i as usize] = true }
        l.ends = ends.into_iter().map(|(k, es)| (k, es.iter().map(|e| l.eid[e]).collect())).collect();
        l
    }

    /// The wires a board comes with: (number, net, connection, width, clearance, path), and the order on every side.
    #[allow(clippy::type_complexity)]
    pub fn take_wires(&mut self, next: u32, wires: Vec<(u32, i32, i32, f64, f64, Vec<E>)>, cross: Vec<(E, Vec<X>)>) {
        self.wires = vec![None; next as usize];
        for (i, net, conn, width, clearance, path) in wires {
            let path: Vec<u32> = path.iter().map(|e| self.eid[e]).collect();
            let (first, last) = (path[0], path[path.len() - 1]);
            self.outs.entry(first).or_default().push((i, net, width / 2.0));
            if last != first { self.outs.entry(last).or_default().push((i, net, width / 2.0)) }
            self.wires[i as usize] = Some(Arc::new(Wire { net, conn, width, clearance, path }));
        }
        for (e, xs) in cross { let e = self.eid[&e]; self.set_cross(e, xs) }
    }

    // ------------------------------------------------------------------------------------------ the mesh

    fn edge(&mut self, u: u32, v: u32) -> u32 {
        let k = key(u, v);
        if let Some(e) = self.eid.get(&k) { return *e }
        let len = dist(self.xy[k.0 as usize], self.xy[k.1 as usize]);
        let e = if let Some(e) = self.free_e.pop() {
            let i = e as usize;
            (self.edges[i], self.et[i], self.len[i], self.forced[i]) = (k, [NONE; 2], len, false);
            e
        } else {
            self.edges.push(k);
            self.et.push([NONE; 2]);
            self.len.push(len);
            self.forced.push(false);
            self.cross.push(vec![]);
            self.since.push(0);
            self.edges.len() as u32 - 1
        };
        self.eid.insert(k, e);
        e
    }
    pub fn add_tri(&mut self, t: [u32; 3]) -> u32 {
        let k = (0..3).min_by_key(|k| t[*k]).unwrap();
        let t = [t[k], t[(k + 1) % 3], t[(k + 2) % 3]];
        let es = [self.edge(t[0], t[1]), self.edge(t[1], t[2]), self.edge(t[2], t[0])];
        let i = if let Some(i) = self.free_t.pop() {
            (self.tris[i as usize], self.te[i as usize], self.solid[i as usize]) = (t, es, None);
            i
        } else {
            self.tris.push(t);
            self.te.push(es);
            self.solid.push(None);
            self.tris.len() as u32 - 1
        };
        for c in 0..3 {
            self.et[es[c] as usize][(t[c] > t[(c + 1) % 3]) as usize] = i;
            self.spoke[t[c] as usize] = t[(c + 1) % 3];
        }
        i
    }
    /// A side that loses both its triangles keeps its number until `sweep`: a new triangle may take it up again.
    pub fn drop_tri(&mut self, t: u32) {
        for e in self.te[t as usize] {
            let et = &mut self.et[e as usize];
            for s in et.iter_mut() { if *s == t { *s = NONE } }
            if *et == [NONE; 2] { self.loose.push(e) }
        }
        self.tris[t as usize] = [NONE; 3];
        self.solid[t as usize] = None;
        self.free_t.push(t);
    }
    pub fn sweep(&mut self) {
        while let Some(e) = self.loose.pop() {
            let i = e as usize;
            if self.et[i] == [NONE; 2] && self.eid.get(&self.edges[i]) == Some(&e) {
                assert!(self.cross[i].is_empty(), "sweep: wires cross a side that is gone");
                self.eid.remove(&self.edges[i]);
                self.edges[i] = (NONE, NONE);
                self.forced[i] = false;
                self.free_e.push(e);
            }
        }
    }
    /// The triangle holding the directed side u -> v.
    #[inline]
    pub fn side(&self, u: u32, v: u32) -> Option<u32> {
        self.eid.get(&key(u, v)).map(|e| self.et[*e as usize][(u > v) as usize]).filter(|t| *t != NONE)
    }
    pub fn has_side(&self, u: u32, v: u32) -> bool { self.eid.get(&key(u, v)).is_some_and(|e| self.et[*e as usize] != [NONE; 2]) }
    pub fn third(&self, t: u32, u: u32, v: u32) -> u32 { *self.tris[t as usize].iter().find(|x| **x != u && **x != v).unwrap() }
    pub fn opposite(&self, u: u32, v: u32) -> (u32, u32) {
        (self.third(self.side(u, v).unwrap(), u, v), self.third(self.side(v, u).unwrap(), u, v))
    }
    pub fn is_forced(&self, u: u32, v: u32) -> bool { self.eid.get(&key(u, v)).is_some_and(|e| self.forced[*e as usize]) }
    pub fn force_side(&mut self, u: u32, v: u32, on: bool) { let e = self.eid[&key(u, v)]; self.forced[e as usize] = on }
    pub fn is_helper(&self, i: u32) -> bool { self.n <= i && i < self.n + 3 }
    pub fn around(&self, i: u32) -> Vec<u32> {
        let first = self.spoke[i as usize];
        let (mut ring, mut v) = (vec![], first);
        loop {
            ring.push(v);
            v = self.third(self.side(i, v).expect("around: the point's triangles close no ring"), i, v);
            if v == first { return ring }
        }
    }
    pub fn can_flip(&self, u: u32, v: u32) -> bool {
        if self.is_forced(u, v) || self.side(u, v).is_none() || self.side(v, u).is_none() { return false }
        let p = |i: u32| self.pts[i as usize];
        let (c, d) = self.opposite(u, v);
        orient(p(c), p(d), p(u)) * orient(p(c), p(d), p(v)) < 0
    }
    pub fn holds(&self, t: u32, p: (i64, i64)) -> bool {
        let q = self.tris[t as usize].map(|i| self.pts[i as usize]);
        (0..3).all(|k| orient(q[k], q[(k + 1) % 3], p) > 0)
    }
    /// A triangle that holds p, inside or on its rim (which of two it is for a point on a rim may differ from
    /// Python's, whose walk sets out from another triangle).
    pub fn locate(&mut self, p: (i64, i64)) -> u32 {
        let mut t = self.last;
        if self.tris.get(t as usize).is_none_or(|q| q[0] == NONE) { t = (0..self.tris.len()).find(|t| self.tris[*t][0] != NONE).unwrap() as u32 }
        let out = |l: &Self, t: u32| {
            let q = l.tris[t as usize];
            (0..3).find(|k| orient(l.pts[q[*k] as usize], l.pts[q[(k + 1) % 3] as usize], p) < 0)
        };
        for _ in 0..self.tris.len() * 3 + 3 {
            match out(self, t) {
                None => { self.last = t; return t }
                Some(k) => { let q = self.tris[t as usize]; t = self.side(q[(k + 1) % 3], q[k]).expect("locate: outside the triangulation") }
            }
        }
        (0..self.tris.len() as u32).find(|t| self.tris[*t as usize][0] != NONE && out(self, *t).is_none()).expect("locate: outside the triangulation")
    }

    // ------------------------------------------------------------------------------------------ what stands on it

    pub fn add_point(&mut self, p: P) -> u32 {
        let q = nm(p);
        self.pts.push(q);
        self.xy.push((q.0 as f64 / NM_PER_MM, q.1 as f64 / NM_PER_MM));
        self.own.push(None);
        self.spoke.push(NONE);
        self.pts.len() as u32 - 1
    }
    #[inline]
    pub fn free(&self, t: u32) -> bool { self.solid[t as usize].is_none() }
    pub fn solid_at(&self, t: Option<u32>) -> &[i32] { t.and_then(|t| self.solid[t as usize].as_deref()).unwrap_or(&[]) }
    pub fn owners(&self, v: u32) -> &[Owner] { self.own[v as usize].as_deref().unwrap_or(&[]) }
    pub fn owner(&self, k: i32) -> &Ob { if k >= 0 { &self.obs[k as usize] } else { &self.rims[(-1 - k) as usize] } }
    pub fn adopt(&mut self, ob: Ob, centre: u32, corners: &[u32]) -> u32 {
        let k = self.obs.len() as u32;
        for v in corners {
            let x = self.xy[*v as usize];
            let root = ob.root(x);
            let proud = root.map_or(0.0, |r| max(0.0, dist(x, r) - ob.grow));
            self.own[*v as usize] = Some([Owner { k: k as i32, root, proud }].into());
        }
        self.own[centre as usize] = Some([Owner { k: k as i32, root: None, proud: 0.0 }].into());
        for i in 0..corners.len() {
            let (u, v) = (corners[i], corners[(i + 1) % corners.len()]);
            let (a, b) = (self.side(u, v).unwrap(), self.side(v, u).unwrap());
            let (inner, outer) = if self.tris[a as usize].contains(&centre) { (a, b) } else { (b, a) };
            self.solid[inner as usize] = Some([k as i32].into());
            if ob.copper && self.free(outer) { let e = self.eid[&key(u, v)]; self.ends.entry(k).or_default().push(e) }
        }
        self.obs.push(Arc::new(ob));
        k
    }
    /// The obstacles whose copper a wire ends on that ends at a side.
    pub fn coppers_at(&self, e: u32) -> impl Iterator<Item = u32> {
        self.et[e as usize].into_iter().filter(|t| *t != NONE).flat_map(|t| self.solid_at(Some(t))).filter(|k| **k >= 0).map(|k| *k as u32)
            .filter(move |k| self.ends.get(k).is_some_and(|es| es.contains(&e)))
    }
    pub fn disown(&mut self, k: u32, centre: u32, corners: &[u32]) {
        for i in 0..corners.len() {
            let (u, v) = (corners[i], corners[(i + 1) % corners.len()]);
            let a = self.side(u, v).unwrap();
            let t = if self.tris[a as usize].contains(&centre) { a } else { self.side(v, u).unwrap() };
            self.solid[t as usize] = None;
        }
        for v in corners.iter().chain([&centre]) { self.own[*v as usize] = None }
        self.ends.remove(&k);
        if k as usize == self.obs.len() - 1 { self.obs.pop(); } else { Arc::make_mut(&mut self.obs[k as usize]).gone = true }
    }
    /// The obstacles and rims that are there (`Layer.standing`).
    pub fn standing(&self) -> impl Iterator<Item = &Arc<Ob>> { self.obs.iter().filter(|o| !o.gone).chain(self.rims.iter()) }
    pub fn stands(&self, k: u32) -> bool { self.obs.get(k as usize).is_some_and(|o| !o.gone) }
    pub fn outside(&self, e: u32) -> u32 { let [a, b] = self.et[e as usize]; if a != NONE && self.free(a) { a } else { b } }
    fn gap(&self, a: u32, b: u32, z: u32, owners: &[i32]) -> f64 {
        let x = self.xy[a as usize];
        let wall = point_segment(x, self.xy[b as usize], self.xy[z as usize]);
        if owners.is_empty() { return wall }
        let mut best = f64::INFINITY;
        for k in owners {
            let ob = self.owner(*k);
            let root = if *k >= 0 { ob.root(x) } else { None };
            best = min(best, root.map_or(wall, |r| max(wall, dist(x, r) - ob.grow)));
        }
        best
    }
    pub fn is_own(&self, v: u32, net: i32) -> bool { self.owners(v).iter().any(|o| o.k >= 0 && self.obs[o.k as usize].same(net)) }
    pub fn clearance_at(&self, v: u32, net: i32, cl: f64) -> f64 {
        let mut need = 0.0;
        for o in self.owners(v) {
            let ob = self.owner(o.k);
            if ob.copper { if !ob.same(net) { need = max(need, max(cl, ob.cl) - o.proud) } } else { need = max(need, ob.cl - o.proud) }
        }
        need
    }
    pub fn hub_at(&self, v: u32, net: i32, cl: f64) -> (P, f64) {
        let (mut best, mut hub) = (f64::NEG_INFINITY, None);
        for o in self.owners(v) {
            let ob = self.owner(o.k);
            if ob.same(net) { continue }
            let need = (if ob.copper { max(cl, ob.cl) } else { ob.cl }) - o.proud;
            if need > best { (best, hub) = (need, o.root) }
        }
        let x = self.xy[v as usize];
        hub.map_or((x, 0.0), |h| (h, dist(x, h)))
    }

    // ------------------------------------------------------------------------------------------ the order of wires

    /// `Sketch.widen`.
    pub fn widen(&mut self, wid: u32, width: f64) {
        let w = Arc::make_mut(self.wires[wid as usize].as_mut().unwrap());
        w.width = width;
        for e in [w.path[0], *w.path.last().unwrap()] {
            for o in self.outs.get_mut(&e).into_iter().flatten() { if o.0 == wid { o.2 = width / 2.0 } }
        }
        self.stamp = new_stamp();
    }
    #[inline]
    pub fn wire(&self, w: u32) -> &Wire { self.wires[w as usize].as_ref().unwrap() }
    #[inline]
    pub fn w(&self, x: X) -> W { let w = self.wire(x.0); W { net: w.net, width: w.width, clearance: w.clearance } }
    pub fn ws(&self, e: u32) -> Vec<W> { self.cross[e as usize].iter().map(|x| self.w(*x)).collect() }
    pub fn set_cross(&mut self, e: u32, xs: Vec<X>) {
        if self.cross[e as usize].is_empty() && !xs.is_empty() { self.seq += 1; self.since[e as usize] = self.seq }
        self.cross[e as usize] = xs;
    }
    fn insert_cross(&mut self, e: u32, at: usize, x: X) {
        if self.cross[e as usize].is_empty() { self.seq += 1; self.since[e as usize] = self.seq }
        self.cross[e as usize].insert(at, x);
    }
    /// The sides that are crossed, in the order they were first crossed (the order of Python's `cross`).
    pub fn crossed(&self) -> Vec<u32> {
        let mut es: Vec<u32> = (0..self.cross.len() as u32).filter(|e| !self.cross[*e as usize].is_empty()).collect();
        es.sort_unstable_by_key(|e| self.since[*e as usize]);
        es
    }
    /// The crossings of the k-th side of triangle t, in order from its k-th corner.
    #[inline]
    pub fn on(&self, t: u32, k: usize) -> impl DoubleEndedIterator<Item = X> + '_ {
        let q = self.tris[t as usize];
        self.along(self.te[t as usize][k], q[k] < q[(k + 1) % 3])
    }
    /// The crossings of side e, from its smaller end (fwd) or from the other.
    #[inline]
    pub fn along(&self, e: u32, fwd: bool) -> impl DoubleEndedIterator<Item = X> + '_ {
        let ws = &self.cross[e as usize];
        let n = ws.len();
        (0..n).map(move |k| ws[if fwd { k } else { n - 1 - k }])
    }
    pub fn on_side(&self, u: u32, v: u32) -> Vec<X> { self.eid.get(&key(u, v)).map_or(vec![], |e| self.along(*e, u < v).collect()) }
    fn corner(&self, t: u32, x: X) -> Option<usize> {
        let (p, i, s) = (&self.wire(x.0).path, x.1 as usize, &self.te[t as usize]);
        let e = p[i];
        for j in [i.wrapping_sub(1), i + 1] {
            if let Some(f) = p.get(j) && *f != e && let Some(b) = s.iter().position(|y| y == f) {
                return Some(shared(s.iter().position(|y| *y == e).unwrap(), b));
            }
        }
        None
    }
    pub fn mate(&self, t: u32, x: X) -> Option<X> {
        let (p, i, s) = (&self.wire(x.0).path, x.1 as usize, &self.te[t as usize]);
        [i.wrapping_sub(1), i + 1].into_iter().find(|j| p.get(*j).is_some_and(|f| *f != p[i] && s.contains(f))).map(|j| (x.0, j as u32))
    }
    pub fn bands(&self, t: u32, skip: Option<X>) -> Bands {
        [0, 1, 2].map(|c| self.on(t, c).filter(|x| Some(*x) != skip).take_while(|x| self.corner(t, *x) == Some(c)).collect())
    }

    // ------------------------------------------------------------------------------------------ room

    fn between(&self, u: u32, v: u32, ws: &[W]) -> f64 {
        let mut n = need(ws, |w| self.clearance_at(u, w.net, w.clearance), |w| self.clearance_at(v, w.net, w.clearance));
        if let (Some(f), Some(l)) = (ws.first(), ws.last()) {
            n -= (if self.is_own(u, f.net) { f.width / 2.0 } else { 0.0 }) + (if self.is_own(v, l.net) { l.width / 2.0 } else { 0.0 });
        }
        n
    }
    pub fn side_short(&self, e: u32, ws: &[W]) -> f64 {
        let (u, v) = self.edges[e as usize];
        max(max(0.0, self.between(u, v, ws) - self.len[e as usize]), self.ends_short(e, ws))
    }
    pub fn row(&self, e: u32, ws: &[W]) -> Option<Vec<f64>> {
        if self.answering.is_empty() || !self.forced[e as usize] { return None }
        let et = self.et[e as usize];
        let behind = |w: &W| et.iter().any(|t| self.solid_at((*t != NONE).then_some(*t)).iter().any(|k| *k >= 0 && self.obs[*k as usize].also.contains(&w.net)));
        if !ws.iter().any(behind) { return None }
        let mut at = vec![0.0];
        for p in ws.windows(2) { at.push(at[at.len() - 1] + if p[0].net == p[1].net { 0.0 } else { p[0].pitch(&p[1]) }) }
        let first = (self.len[e as usize] - at[at.len() - 1]) / 2.0;
        Some(at.into_iter().map(|x| first + x).collect())
    }
    fn ends_short(&self, e: u32, ws: &[W]) -> f64 {
        let Some(row) = self.row(e, ws) else { return 0.0 };
        let along = |s: u32, t: f64| {
            let (a, b) = (self.xy[self.edges[s as usize].0 as usize], self.xy[self.edges[s as usize].1 as usize]);
            (a.0 + (b.0 - a.0) * t / self.len[s as usize], a.1 + (b.1 - a.1) * t / self.len[s as usize])
        };
        let mine: Vec<(W, P)> = ws.iter().zip(&row).map(|(w, t)| (*w, along(e, *t))).collect();
        let mut ks: Vec<u32> = ws.iter().flat_map(|w| self.answering.get(&w.net).into_iter().flatten().copied()).collect();
        ks.sort_unstable();
        ks.dedup();
        let mut short = 0.0;
        for e2 in ks.iter().flat_map(|k| self.ends.get(k).into_iter().flatten().copied()).filter(|e2| *e2 != e) {
            let there = self.ws(e2);
            for (v, t) in there.iter().zip(self.row(e2, &there).unwrap_or_default()) {
                let p = along(e2, t);
                for (w, q) in &mine { if w.net != v.net { short = max(short, w.pitch(v) - dist(p, *q)) } }
            }
        }
        short
    }
    pub fn corner_short(&self, t: u32, c: usize, ws: &[W], exits: bool, leaving: Option<W>) -> f64 {
        let wall = self.te[t as usize][(c + 1) % 3];
        if !self.forced[wall as usize] { return 0.0 }
        let outs: &[(u32, i32, f64)] = if exits { self.outs.get(&wall).map_or(&[], |o| o) } else { &[] };
        let q = self.tris[t as usize];
        self.wall_short(q[c], q[(c + 1) % 3], q[(c + 2) % 3], ws, outs, leaving)
    }
    fn wall_short(&self, a: u32, b: u32, z: u32, ws: &[W], outs: &[(u32, i32, f64)], leaving: Option<W>) -> f64 {
        if ws.is_empty() { return 0.0 }
        let owners = self.solid_at(self.side(z, b));
        let far = |w: &W| {
            let mut n = 0.0;
            for k in owners {
                let ob = self.owner(*k);
                if !ob.copper { n = max(n, ob.cl) } else if !ob.same(w.net) { n = max(max(n, w.clearance), ob.cl) }
            }
            let mut half = 0.0;
            for (_, net, h) in outs { if *net != w.net { half = max(half, *h) } }
            if let Some(l) = leaving && l.net != w.net { half = max(half, l.width / 2.0) }
            n + half
        };
        let mut n = need(ws, |w| self.clearance_at(a, w.net, w.clearance), far);
        let (f, l) = (ws[0], ws[ws.len() - 1]);
        if self.is_own(a, f.net) { n -= f.width / 2.0 }
        if owners.iter().any(|k| *k >= 0 && self.obs[*k as usize].same(l.net)) { n -= l.width / 2.0 }
        max(0.0, n - self.gap(a, b, z, owners))
    }

    // ------------------------------------------------------------------------------------------ straight cuts

    /// Where the cut from u meets its far end (`Sketch._far`).
    fn far(&self, u: u32, v: Far) -> Option<P> {
        let (a, b) = match v { Far::Point(v) => return Some(self.xy[v as usize]), Far::Wall(a, b) => (self.xy[a as usize], self.xy[b as usize]) };
        let (p, dx, dy) = (self.xy[u as usize], b.0 - a.0, b.1 - a.1);
        let s = ((p.0 - a.0) * dx + (p.1 - a.1) * dy) / (dx * dx + dy * dy);
        (0.0 < s && s < 1.0).then(|| (a.0 + s * dx, a.1 + s * dy))
    }
    pub fn strip(&self, u: u32, v: Far) -> Option<Strip> {
        let (a, b) = (self.xy[u as usize], self.far(u, v)?);
        if matches!(v, Far::Point(v) if self.has_side(u, v)) { return None }
        let hand = |i: u32| turn(a, b, self.xy[i as usize]);
        for x in self.around(u) {
            let Some(t) = self.side(u, x) else { continue };
            if !self.free(t) { continue }
            let y = self.third(t, u, x);
            if hand(x) < 0.0 && 0.0 < hand(y) {
                if v == Self::wall(y, x) { return None }
                let mut s = (vec![t], vec![(u, y)], vec![(u, x)]);
                self.walk(hand, y, x, v, &mut s)?;
                return Some(s);
            }
        }
        None
    }
    fn wall(a: u32, b: u32) -> Far { let (a, b) = key(a, b); Far::Wall(a, b) }
    fn walk(&self, hand: impl Fn(u32) -> f64, mut left: u32, mut right: u32, v: Far, s: &mut Strip) -> Option<()> {
        loop {
            if self.is_forced(left, right) { return (v == Self::wall(left, right)).then_some(()) }
            let t = self.side(left, right)?;
            if !self.free(t) { return None }
            let z = self.third(t, left, right);
            s.0.push(t);
            if v == Far::Point(z) { s.1.push((left, z)); s.2.push((right, z)); return Some(()) }
            let h = hand(z);
            if h == 0.0 { return None }
            if h > 0.0 { s.1.push((left, z)); left = z } else { s.2.push((right, z)); right = z }
        }
    }
    /// The hand of the strip's side e: 0 left, 1 right.
    fn chain(&self, s: &Strip, e: u32) -> Option<u8> {
        let e = self.edges[e as usize];
        let has = |l: &[E]| l.iter().any(|(a, b)| key(*a, *b) == e);
        if has(&s.2) { Some(1) } else if has(&s.1) { Some(0) } else { None }
    }
    /// The free triangle that has both sides.
    pub fn triangle(&self, e1: u32, e2: u32) -> Option<u32> {
        let f = self.edges[e2 as usize];
        self.et[e1 as usize].into_iter().find(|t| *t != NONE && self.free(*t) && self.tris[*t as usize].contains(&f.0) && self.tris[*t as usize].contains(&f.1))
    }
    fn onward(&self, x: X, step: i64, s: &Strip) -> Option<u8> {
        let (p, mut j) = (&self.wire(x.0).path, x.1 as i64);
        while 0 <= j + step && ((j + step) as usize) < p.len() && p[(j + step) as usize] != p[j as usize]
            && self.triangle(p[j as usize], p[(j + step) as usize]).is_some_and(|t| s.0.contains(&t)) {
            j += step;
            if let Some(c) = self.chain(s, p[j as usize]) { return Some(c) }
        }
        None
    }
    pub fn across(&self, s: &Strip) -> Vec<X> {
        let mut out = vec![];
        for (a, b) in &s.1 { for x in self.on_side(*a, *b) { for step in [-1, 1] { if self.onward(x, step, s) == Some(1) { out.push(x) } } } }
        out
    }
    pub fn beyond(&self, t: u32, at: P, v: u32, bands: &Bands) -> Option<Between> {
        let b = self.xy[v as usize];
        let q = self.tris[t as usize];
        let hand = |i: u32| turn(at, b, self.xy[i as usize]);
        let off = |a: u32, c: u32, p: P| turn(self.xy[a as usize], self.xy[c as usize], p);
        let hs = q.map(hand);
        if hs.contains(&0.0) { return None }
        let mut door = None;
        for cl in 0..3 { for cr in 0..3 {
            if hs[cl] > 0.0 && 0.0 > hs[cr] && off(q[cl], q[cr], at) * off(q[cl], q[cr], b) < 0.0 {
                if door.is_some() { return None }
                door = Some((cl, cr));
            }
        } }
        let (cl, cr) = door?;
        let cw = 3 - cl - cr;
        let mut s = (vec![], vec![], vec![]);
        self.walk(hand, q[cl], q[cr], Far::Point(v), &mut s)?;
        let door = self.eid[&key(q[cl], q[cr])];
        let mut first: Vec<_> = bands[cw].iter().enumerate().map(|(i, x)| (cw as u8, i as u32, *x, true)).collect();
        for (c, mine) in [(cl, 0u8), (cr, 1)] {
            for (i, x) in bands[c].iter().enumerate() {
                let m = self.mate(t, *x).unwrap();
                let (y, z) = if self.wire(x.0).path[x.1 as usize] == door { (*x, m) } else { (m, *x) };
                if let Some(to) = self.onward(y, y.1 as i64 - z.1 as i64, &s) { first.push((c as u8, i as u32, *x, to == mine)) }
            }
        }
        let mut rest = vec![];
        for (a, b) in &s.1 { for x in self.on_side(*a, *b) { if [-1, 1].into_iter().any(|d| self.onward(x, d, &s) == Some(1)) { rest.push(x) } } }
        Some((first, rest))
    }
    fn planted(&self, v: Far) -> bool { matches!(v, Far::Point(v) if self.names.contains_key(&v)) }
    pub fn cut(&mut self, u: u32, v: Far) {
        let is = ((u, v), self.names.contains_key(&u), self.planted(v));
        match self.cuts.iter_mut().find(|c| c.0 == (u, v)) { Some(c) => *c = is, None => self.cuts.push(is) }
    }
    /// The cuts whose points have gone go too (`Sketch.live_cuts`).
    pub fn prune_cuts(&mut self) {
        let mut cuts = std::mem::take(&mut self.cuts);
        cuts.retain(|((u, v), a, b)| !(*a && !self.names.contains_key(u)) && !(*b && !self.planted(*v)));
        self.cuts = cuts;
    }
    pub fn cut_short(&self, u: u32, v: Far, ws: &[W]) -> f64 {
        match v {
            _ if ws.is_empty() => 0.0,
            Far::Point(v) => max(0.0, self.between(u, v, ws) - dist(self.xy[u as usize], self.xy[v as usize])),
            Far::Wall(a, b) if self.side(a, b).is_some_and(|t| self.free(t)) => self.wall_short(u, a, b, ws, &[], None),
            Far::Wall(a, b) => self.wall_short(u, b, a, ws, &[], None),
        }
    }
    pub fn cut_ws(&self, u: u32, v: Far) -> Vec<W> { self.strip(u, v).map_or(vec![], |s| self.across(&s).into_iter().map(|x| self.w(x)).collect()) }

    // ------------------------------------------------------------------------------------------ places and prices

    pub fn name(&self, v: u32) -> Name { *self.names.get(&v).unwrap_or(&Name::Point(v)) }
    pub fn pair_name(&self, u: u32, v: u32) -> (Name, Name) { let [a, b] = beside([self.name(u), self.name(v)]); pair(a, b) }
    pub fn side_name(&self, e: u32) -> Named { let (u, v) = self.edges[e as usize]; let (a, b) = self.pair_name(u, v); Named::Side(a, b) }
    pub fn corner_name(&self, t: u32, c: usize) -> Named {
        let q = self.tris[t as usize];
        if self.names.is_empty() || q.iter().all(|v| !self.names.contains_key(v)) { return Named::Corner(q, c as u8) }
        let m = beside(q.map(|v| self.name(v)));
        let (a, b) = pair(m[(c + 1) % 3], m[(c + 2) % 3]);
        Named::At(m[c], a, b)
    }
    pub fn cut_name(&self, u: u32, v: Far) -> Named {
        let far = match v { Far::Point(v) => self.name(v), Far::Wall(a, b) => Name::Wall(a, b) };
        let [a, b] = beside([self.name(u), far]);
        let (a, b) = pair(a, b);
        Named::Cut(a, b)
    }
    pub fn named(&self, p: Place) -> Named {
        match p { Place::Cut(u, v) => self.cut_name(u, v), Place::Side(e) => self.side_name(e), Place::Corner(t, c) => self.corner_name(t, c as usize) }
    }
    pub fn block_key(&self, net: i32, e: u32) -> (i32, Name, Name) { let (u, v) = self.edges[e as usize]; let (a, b) = self.pair_name(u, v); (net, a, b) }
    #[inline]
    pub fn price(&self, pitch: f64, short: f64, place: impl FnOnce() -> Named) -> f64 {
        if short <= ROOM_EPS { return 0.0 }
        let h = if self.history.is_empty() { 0.0 } else { *self.history.get(&place()).unwrap_or(&0.0) };
        self.present * (short / pitch - ROOM_EPS).ceil() * (1.0 + h)
    }
    pub fn rip(&self, conn: i32) -> f64 { let k = 1 + self.rips.get(&conn).copied().unwrap_or(0) as u64; RIP_COST * (k * k) as f64 }
    pub fn overfull(&mut self) -> Vec<(Place, f64)> {
        self.prune_cuts();
        let mut out = vec![];
        for ((u, v), ..) in &self.cuts {
            let s = self.cut_short(*u, *v, &self.cut_ws(*u, *v));
            if s > ROOM_EPS { out.push((Place::Cut(*u, *v), s)) }
        }
        for e in self.crossed() {
            let s = self.side_short(e, &self.ws(e));
            if s > ROOM_EPS { out.push((Place::Side(e), s)) }
        }
        let mut seen = vec![false; self.tris.len()];
        for w in self.wires.iter().flatten() {
            for p in w.path.windows(2) {
                let t = self.triangle(p[0], p[1]).expect("a wire goes on where no free triangle has both sides");
                if std::mem::replace(&mut seen[t as usize], true) { continue }
                let es = self.te[t as usize];
                if !es.iter().any(|e| self.forced[*e as usize]) { continue }
                let bands = self.bands(t, None);
                for c in 0..3 {
                    let ws: Vec<W> = bands[c].iter().map(|x| self.w(*x)).collect();
                    let s = self.corner_short(t, c, &ws, true, None);
                    if s > ROOM_EPS { out.push((Place::Corner(t, c as u8), s)) }
                }
            }
        }
        out
    }
    /// Is a place between these points one between copper that does not move (`sketch._search`'s `fixed`)?
    pub fn fixed(&self, points: &[u32]) -> bool { self.names.is_empty() || !points.iter().any(|p| self.names.contains_key(p)) }
    /// The wires that take room at a place (`Sketch.at`).
    pub fn at(&self, p: Place) -> Vec<u32> {
        match p {
            Place::Side(e) => self.cross[e as usize].iter().map(|x| x.0).collect(),
            Place::Cut(u, v) => self.strip(u, v).map_or(vec![], |s| self.across(&s).iter().map(|x| x.0).collect()),
            Place::Corner(t, c) => {
                let mut band: Vec<u32> = self.bands(t, None)[c as usize].iter().map(|x| x.0).collect();
                if let Some(l) = band.last() {
                    let last = self.wire(*l).net;
                    let wall = self.te[t as usize][(c as usize + 1) % 3];
                    band.extend(self.outs.get(&wall).into_iter().flatten().filter(|o| o.1 != last).map(|o| o.0));
                }
                band
            }
        }
    }
    pub fn joins(&self) -> Vec<Option<Join>> {
        (0..self.wires.len() as u32).map(|wid| {
            let w = self.wires[wid as usize].as_ref()?;
            let n = w.path.len() as i64;
            let end = |step: i64| {
                let at = if step == 1 { 0 } else { n - 1 };
                let mut best = (0i64, None);
                for x in &self.cross[w.path[at as usize] as usize] {
                    let v = self.wire(x.0);
                    let (i, nv) = (x.1 as i64, v.path.len() as i64);
                    if x.0 >= wid || v.net != w.net || (i != 0 && i != nv - 1) { continue }
                    let way = if i == 0 { 1 } else { -1 };
                    let mut m = 0;
                    while m < n && 0 <= i + way * m && i + way * m < nv && v.path[(i + way * m) as usize] == w.path[(at + step * m) as usize]
                        && self.lie_together(w.path[(at + step * m) as usize], (wid, (at + step * m) as u32), (x.0, (i + way * m) as u32)) { m += 1 }
                    if m > best.0 { best = (m, Some((x.0, (i + way * (m - 1)) as u32))) }
                }
                best
            };
            let ((mut lead, mut a), (mut tail, mut b)) = (end(1), end(-1));
            if lead < 2 || lead >= n { (lead, a) = (1, None) }
            if tail < 2 || lead > n - tail { (tail, b) = (1, None) }
            Some(Join { base: (lead - 1) as usize, top: (n - tail) as usize, a, b })
        }).collect()
    }
    fn lie_together(&self, e: u32, x: X, y: X) -> bool {
        let xs = &self.cross[e as usize];
        let (i, j) = (xs.iter().position(|z| *z == x).unwrap(), xs.iter().position(|z| *z == y).unwrap());
        let net = self.wire(x.0).net;
        xs[i.min(j)..=i.max(j)].iter().all(|z| self.wire(z.0).net == net)
    }

    // ------------------------------------------------------------------------------------------ wires in and out

    pub fn region(&self, i: usize, q: u32, b: &Bands) -> Region {
        let (n0, n1) = (b[i].len() as u32, b[(i + 1) % 3].len() as u32);
        if q < n0 { (i as u8, q) } else if q > n0 { (((i + 1) % 3) as u8, n0 + n1 - q) } else { (CENTRE, 0) }
    }
    pub fn slot(&self, i: usize, r: Region, b: &Bands) -> Option<u32> {
        let c = r.0 as usize;
        if r.0 == CENTRE { Some(b[i].len() as u32) } else if c == i { Some(r.1) }
        else if c == (i + 1) % 3 { Some((b[i].len() + b[c].len()) as u32 - r.1) } else { None }
    }
    pub fn add(&mut self, net: i32, conn: i32, width: f64, clearance: f64, sides: &[u32], slot: u32) -> Result<u32, SelfCrossing> {
        self.stamp = new_stamp();
        let wid = self.wires.len() as u32;
        self.wires.push(Some(Arc::new(Wire { net, conn, width, clearance, path: vec![sides[0]] })));
        self.insert_cross(sides[0], slot as usize, (wid, 0));
        for i in 1..sides.len() {
            let (e0, e1) = (sides[i - 1], sides[i]);
            let t = self.triangle(e0, e1).expect("add: no free triangle has both sides");
            let of = |e: u32| self.te[t as usize].iter().position(|x| *x == e).unwrap();
            let (a, b) = (of(e0), of(e1));
            let last = (wid, i as u32 - 1);
            let bands = self.bands(t, Some(last));
            let q = self.on(t, a).position(|x| x == last).unwrap() as u32;
            let Some(out) = self.slot(b, self.region(a, q, &bands), &bands) else {
                self.remove(wid);
                self.wires.pop(); // (its number goes to the next wire)
                return Err(SelfCrossing);
            };
            let total = self.cross[e1 as usize].len() as u32;
            let t3 = self.tris[t as usize];
            Arc::make_mut(self.wires[wid as usize].as_mut().unwrap()).path.push(e1);
            self.insert_cross(e1, if t3[b] < t3[(b + 1) % 3] { out } else { total - out } as usize, (wid, i as u32));
        }
        for e in [sides[0], sides[sides.len() - 1]] {
            let o = self.outs.entry(e).or_default();
            if !o.iter().any(|o| o.0 == wid) { o.push((wid, net, width / 2.0)) }
        }
        Ok(wid)
    }
    pub fn remove(&mut self, wid: u32) {
        let w = self.wires[wid as usize].take().unwrap();
        self.stamp = new_stamp();
        for e in &w.path {
            if let Some(o) = self.outs.get_mut(e) { o.retain(|o| o.0 != wid); if o.is_empty() { self.outs.remove(e); } }
            self.cross[*e as usize].retain(|x| x.0 != wid);
        }
    }
    pub fn mid(&self, u: u32, v: u32, q: u32, n: u32) -> P {
        let f = (q as f64 + 1.0) / (n as f64 + 2.0);
        let (a, b) = (self.xy[u as usize], self.xy[v as usize]);
        (a.0 + f * (b.0 - a.0), a.1 + f * (b.1 - a.1))
    }
}

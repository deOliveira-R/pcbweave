//! `topo/weave.py`: connections negotiated through the layers, then moved one by one to a board of less energy.
//! A connection's number is its rank (`Order`), so the order wherever one is needed is the order of the numbers.
use crate::board::{Far, Layer, Name, Named, Ob, Place, ROOM_EPS, W, nm};
use crate::draw::{Lines, Memo, draw, shortfalls};
use crate::nets::Net;
use crate::num::{P, Sum, dist, max, min, point_segment};
use crate::remesh::{Planted, plant, uproot};
use crate::search::{Ask, CUT_REACH, Found, Site, VIA_COST, search};
use rustc_hash::FxHashMap;
use std::collections::{BTreeSet, VecDeque};

pub const PRESENT: f64 = 3.0;
const GROWTH: f64 = 1.5;
pub const PRESENT_MAX: f64 = 1000.0;
const HISTORY: f64 = 1.0;
const MAX_ROUNDS: usize = 30;
const MAX_RIPS: usize = 5000;
const MAX_TRIES: usize = 20;
const DRAW_ROUNDS: usize = 8;
const BLOCK: f64 = 5.0;
const BLOCK_REACH: f64 = 0.5;
const KEPT_DRAWINGS: usize = 2;
const ENERGY_EPS: f64 = 1e-6;
const DESCENT_PASSES: usize = 8;
const MAX_VIAS: usize = 4;
const CLOSE_ROUNDS: usize = 3;

pub struct Drill { pub sites: Vec<P>, pub radius: f64, pub clearance: f64, pub shapes: Vec<Ob> }
/// `src`, `dst`, `drill.sites`: what it joins and where it may change layer (the one move gives it others: `aim`).
pub struct Conn { pub net: i32, pub clearance: f64, pub src: Vec<(usize, u32)>, pub dst: Vec<(usize, u32)>, pub drill: Option<Drill> }
#[derive(Clone)]
pub struct Via { pub at: P, pub radius: f64, pub planted: Vec<Planted> }

/// All that a trial changes and a refused trial gets back.
#[derive(Clone)]
pub struct Board {
    pub layers: Vec<Layer>,
    /// connection -> its wires (layer, wire); none: it is out
    pub wires: Vec<Vec<(usize, u32)>>,
    pub planted: Vec<Vec<Via>>,
    /// connection -> how wide its wires are, or are sought where it is out
    pub widths: Vec<f64>,
    /// per layer: point of a via's outline -> (its connection, where the via stands)
    pub at_via: Vec<FxHashMap<u32, (i32, P)>>,
    /// per layer: obstacle of a via -> its connection
    pub soft: Vec<FxHashMap<u32, i32>>,
}
type Short = Vec<(u32, P, f64)>;
struct Drawing { lines: Lines, length: f64, short: Option<(f64, Short)> }
type Box4 = (f64, f64, f64, f64);
/// Asked before the negotiation puts a connection in: it may give it other ends; false: it is not wanted any more.
pub type Ends<'a> = &'a mut dyn FnMut(&mut Weave, i32) -> bool;
pub type Over = Vec<(Place, f64)>;

pub struct Weave {
    pub b: Board, pub conns: Vec<Conn>, pub dear: FxHashMap<(u64, u64), f64>, pub news: BTreeSet<i32>, pub rips: usize, pub rounds: usize,
    /// the nets whose connections the one move may move, and which of them each connection is of (`nets.rs`)
    pub nets: Vec<Net>, pub in_net: Vec<Option<usize>>,
    /// ways are measured by their lines pulled tight (`length.rs`): in the one move
    pub tight: bool,
    /// the work of negotiations that came to nothing which the other tries have not matched yet (`moves.rs`)
    pub owed: u64,
    kept: Option<Board>, memo: Vec<Memo>, drawings: Vec<VecDeque<(u64, Drawing)>>, pub log: Box<dyn Fn(&Weave, &str)>,
    /// work done, for tests that count it: searches, states taken from their heaps, boards copied (`work()` adds the drawing's)
    pub work: [u64; 3],
    /// each layer's fields as they were last told across the border (`ffi::state` tells only those that changed)
    pub told: std::cell::RefCell<Vec<FxHashMap<String, String>>>,
}
pub fn spot(p: P) -> (u64, u64) { ((p.0 + 0.0).to_bits(), (p.1 + 0.0).to_bits()) }

impl Weave {
    pub fn new(layers: Vec<Layer>, conns: Vec<Conn>, widths: Vec<f64>, nets: Vec<Net>) -> Self {
        let (nl, nc) = (layers.len(), conns.len());
        let mut wires = vec![vec![]; nc];
        for (li, l) in layers.iter().enumerate() { for (wid, w) in l.wires.iter().enumerate() { if let Some(w) = w { wires[w.conn as usize].push((li, wid as u32)) } } }
        let mut in_net = vec![None; nc];
        for (n, net) in nets.iter().enumerate() { for c in &net.conns { in_net[*c as usize] = Some(n) } }
        Weave {
            nets, in_net, tight: false, owed: 0,
            b: Board { layers, wires, widths, planted: vec![vec![]; nc], at_via: vec![FxHashMap::default(); nl], soft: vec![FxHashMap::default(); nl] },
            conns, dear: FxHashMap::default(), news: BTreeSet::new(), rips: 0, rounds: 0, kept: None, memo: (0..nl).map(|_| Memo::default()).collect(),
            drawings: (0..nl).map(|_| VecDeque::new()).collect(), log: Box::new(|_, _| ()), work: [0; 3], told: std::cell::RefCell::new(vec![FxHashMap::default(); nl]),
        }
    }
    pub fn work(&self) -> Vec<u64> { self.work.iter().copied().chain((0..2).map(|i| self.memo.iter().map(|m| m.work[i]).sum())).collect() }
    fn say(&self, m: String) { (self.log)(self, &m) }
    pub fn is_in(&self, c: i32) -> bool { !self.b.wires[c as usize].is_empty() }
    pub fn out(&self) -> Vec<i32> { (0..self.conns.len() as i32).filter(|c| !self.is_in(*c)).collect() }

    /// A connection out, and with it every other that ends on a via of its own. (These form no ring: each went in after the
    /// one it ends on, and goes out with it.)
    pub fn take_out(&mut self, name: i32, pushed: bool) {
        for other in self.hanging(name) { self.take_out(other, pushed) }
        let b = &mut self.b;
        for (li, wid) in std::mem::take(&mut b.wires[name as usize]) { b.layers[li].remove(wid) }
        for via in std::mem::take(&mut b.planted[name as usize]) {
            for (li, p) in via.planted.iter().enumerate() {
                for q in &p.corners { b.at_via[li].remove(q); }
                b.soft[li].remove(&p.k);
                uproot(&mut b.layers[li], p);
            }
        }
        if pushed {
            for l in &mut b.layers { *l.rips.entry(name).or_insert(0) += 1 }
            self.rips += 1;
        }
    }

    fn sites(&mut self, name: i32, barred: &[u32], crowd: &[(u32, f64)]) -> Vec<Site> {
        let Some(d) = &self.conns[name as usize].drill else { return vec![] };
        if self.b.planted[name as usize].len() >= MAX_VIAS { return vec![] }
        let there: Vec<(P, f64)> = self.b.planted.iter().flatten().map(|v| (v.at, v.radius)).collect();
        let mut out = vec![];
        for (j, p) in d.sites.iter().enumerate() {
            let j = j as u32;
            if barred.contains(&j) || there.iter().any(|(q, r)| dist(*p, *q) < d.radius + r + d.clearance) { continue }
            let x = nm(*p);
            let tris: Vec<u32> = self.b.layers.iter_mut().map(|l| l.locate(x)).collect();
            if self.b.layers.iter().zip(&tris).all(|(l, t)| l.free(*t) && l.holds(*t, x)) {
                let mut dear = self.dear.get(&spot(*p)).copied().unwrap_or(0.0);
                if let Some(c) = crowd.iter().find(|c| c.0 == j) { dear += c.1 }
                out.push(Site { id: j, at: *p, tris, dear });
            }
        }
        out
    }

    fn seek(&mut self, name: i32, only: Option<usize>, src: &[(usize, u32)], dst: &[(usize, u32)], sites: &[Site], rip: bool) -> Option<Found> {
        let (c, width) = (&self.conns[name as usize], self.b.widths[name as usize]);
        let range = only.map_or(0..self.b.layers.len(), |li| li..li + 1);
        for l in &mut self.b.layers[range.clone()] { l.prune_cuts() }
        let via = c.drill.as_ref().map_or((0.0, 0.0), |d| (d.radius, d.clearance));
        self.work[0] += 1;
        search(&Ask {
            layers: &self.b.layers[range.clone()], name, probe: W { net: c.net, width, clearance: c.clearance }, sources: src, targets: dst, sites, via, rip,
            soft: &self.b.soft[range], tight: self.tight,
        }, &mut self.work[1])
    }

    fn vias_at(&self, li: usize, place: Place) -> Vec<(i32, P)> {
        let l = &self.b.layers[li];
        let pts = match place {
            Place::Cut(u, Far::Point(v)) => vec![u, v],
            Place::Cut(u, Far::Wall(..)) => vec![u],
            Place::Side(e) => { let (u, v) = l.edges[e as usize]; vec![u, v] }
            Place::Corner(t, c) => vec![l.tris[t as usize][c as usize]],
        };
        pts.iter().filter_map(|q| self.b.at_via[li].get(q).copied()).collect()
    }
    pub fn takers(&self, li: usize, place: Place) -> Vec<i32> {
        let l = &self.b.layers[li];
        l.at(place).into_iter().map(|w| l.wire(w).conn).chain(self.vias_at(li, place).into_iter().map(|v| v.0)).collect()
    }

    /// others: in order of rank. A via that goes with them is no end for this one any more (the next via gets its number).
    fn push(&mut self, name: i32, others: &[i32], out: &mut Vec<i32>) -> bool {
        for other in others {
            if *other == name { return false }
            self.take_out(*other, true);
            out.push(*other);
        }
        let c = &mut self.conns[name as usize];
        for ends in [&mut c.src, &mut c.dst] { ends.retain(|(li, k)| self.b.layers[*li].stands(*k)) }
        true
    }
    fn add(&mut self, name: i32, li: usize, steps: &[(u32, Option<u32>)]) -> bool {
        let c = &self.conns[name as usize];
        let sides: Vec<u32> = steps.iter().map(|s| s.0).collect();
        let Ok(wid) = self.b.layers[li].add(c.net, name, self.b.widths[name as usize], c.clearance, &sides, steps[0].1.unwrap()) else { return false };
        self.b.wires[name as usize].push((li, wid));
        true
    }
    fn into(&mut self, name: i32, li: usize, src: &[(usize, u32)], via: u32, out: &mut Vec<i32>, rip: bool) -> bool {
        for _ in 0..MAX_TRIES {
            let Some(got) = self.seek(name, Some(li), src, &[(0, via)], &[], rip) else { return false };
            if !got.ripped.is_empty() {
                if !self.push(name, &got.ripped, out) { return false }
                continue;
            }
            return self.add(name, li, &got.segments[0].1);
        }
        false
    }

    fn crowd(&self, name: i32, planted: &[Planted]) -> f64 {
        let c = &self.conns[name as usize];
        let pitch = self.b.widths[name as usize] + c.clearance;
        let mut total = 0.0;
        for (l, p) in self.b.layers.iter().zip(planted) {
            let mut short: Vec<(Named, f64)> = vec![];
            let mut note = |place: Place, mm: f64| if mm > ROOM_EPS {
                let n = l.named(place);
                match short.iter_mut().find(|s| s.0 == n) { Some(s) => s.1 = max(mm, s.1), None => short.push((n, mm)) }
            };
            for (i, q) in p.corners.iter().enumerate() {
                let first = p.corners[(i + 1) % p.corners.len()];
                let mut v = first;
                loop {
                    let t = l.side(*q, v).unwrap();
                    if l.free(t) {
                        let e = l.eid[&crate::board::key(*q, v)];
                        if v != p.centre && !p.corners.contains(&v) && !l.cross[e as usize].is_empty() { note(Place::Side(e), l.side_short(e, &l.ws(e))) }
                        let bands = l.bands(t, None);
                        for c in 0..3 {
                            let ws: Vec<W> = bands[c].iter().map(|x| l.w(*x)).collect();
                            note(Place::Corner(t, c as u8), l.corner_short(t, c, &ws, true, None));
                        }
                    }
                    v = l.third(t, *q, v);
                    if v == first { break }
                }
            }
            let mut s = Sum::default();
            for (n, mm) in short { s.add(l.present * (mm / pitch - ROOM_EPS).ceil() * (1.0 + l.history.get(&n).copied().unwrap_or(0.0))) }
            total += s.get();
        }
        total
    }

    /// Put one connection in; the connections it pushed out.
    pub fn place(&mut self, name: i32, rip: bool, drill: bool) -> Vec<i32> {
        let mut via: Option<Vec<(usize, u32)>> = None;              // (once a leg is in, it goes on from the via that leg ends on)
        let (mut out, mut barred, mut crowd): (Vec<i32>, Vec<u32>, Vec<(u32, f64)>) = (vec![], vec![], vec![]);
        for _ in 0..MAX_TRIES * (MAX_VIAS + 1) {
            let c = &self.conns[name as usize];
            let (src, dst) = (via.clone().unwrap_or_else(|| c.src.clone()), c.dst.clone());
            let sites = if drill { self.sites(name, &barred, &crowd) } else { vec![] };
            let Some(got) = self.seek(name, None, &src, &dst, &sites, rip) else { break };
            if !got.ripped.is_empty() {
                if !self.push(name, &got.ripped, &mut out) { break }
                continue;
            }
            let (li, steps) = &got.segments[0];
            let li = *li;
            let Some((site, stands)) = got.drilled.first() else {
                if !self.add(name, li, steps) { break }
                self.news.insert(name);
                return out;
            };
            let (site, at) = (sites[*site].id, sites[*site].at);
            let mut planted: Vec<Planted> = vec![];
            let radius = self.conns[name as usize].drill.as_ref().unwrap().radius;
            for (l, region) in stands.iter().enumerate() {
                let ob = self.via(name, l, at);
                match plant(&mut self.b.layers[l], ob, *region) { Some(p) => planted.push(p), None => break }
            }
            let whole = planted.len() == self.b.layers.len();
            let mut stays = whole;
            if whole && !crowd.iter().any(|c| c.0 == site) {
                let mm = self.crowd(name, &planted);
                crowd.push((site, mm));
                stays = mm <= 0.0;
            }
            if !stays {
                for (l, p) in self.b.layers.iter_mut().zip(&planted) { uproot(l, p) }
                if !whole { barred.push(site) }
                continue;
            }
            let ks: Vec<u32> = planted.iter().map(|p| p.k).collect();
            for (lk, p) in planted.iter().enumerate() {
                self.b.soft[lk].insert(p.k, name);
                for q in &p.corners { self.b.at_via[lk].insert(*q, (name, at)); }
            }
            self.b.planted[name as usize].push(Via { at, radius, planted });
            let from: Vec<(usize, u32)> = src.iter().filter(|s| s.0 == li).map(|s| (0, s.1)).collect();
            if !self.into(name, li, &from, ks[li], &mut out, rip) {
                self.take_out(name, false);
                barred.push(site);
                via = None;
                continue;
            }
            via = Some(ks.iter().enumerate().filter(|(lk, _)| *lk != li).map(|(lk, k)| (lk, *k)).collect());
        }
        self.take_out(name, false);
        out
    }
    /// The connection's via at `at`, as layer li's obstacle.
    fn via(&self, name: i32, li: usize, at: P) -> Ob {
        let o = &self.conns[name as usize].drill.as_ref().unwrap().shapes[li];
        Ob::new(o.poly.iter().map(|p| (p.0 + at.0, p.1 + at.1)).collect(), o.net, o.cl, o.copper, vec![at], o.grow, vec![])
    }

    pub fn cuts(&mut self, li: usize, at: P) -> Vec<(u32, Far)> {
        let l = &mut self.b.layers[li];
        let t = l.locate(nm(at));
        let l = &self.b.layers[li];
        let (mut seen, mut front): (BTreeSet<u32>, Vec<u32>) = (BTreeSet::new(), l.tris[t as usize].to_vec());
        while let Some(i) = front.pop() {
            if seen.contains(&i) || l.is_helper(i) || dist(l.xy[i as usize], at) > CUT_REACH { continue }
            seen.insert(i);
            front.extend(l.around(i));
        }
        let pts: Vec<u32> = seen.into_iter().filter(|i| !l.owners(*i).is_empty()).collect();
        let mut out = vec![];
        let full = |u: u32, v: Far, ends: [u32; 2]| !l.owners(u).iter().any(|a| ends.iter().all(|v| l.owners(*v).iter().any(|b| a.k == b.k)))
            && l.cut_short(u, v, &l.cut_ws(u, v)) > ROOM_EPS;
        for (k, u) in pts.iter().enumerate() {
            for v in &pts[k + 1..] { if full(*u, Far::Point(*v), [*v; 2]) { out.push((*u, Far::Point(*v))) } }
        }
        if !out.is_empty() { return out }
        let mut walls: Vec<_> = l.edges.iter().zip(&l.forced).filter(|(e, forced)| **forced && !l.names.contains_key(&e.0) && !l.names.contains_key(&e.1)
            && point_segment(at, l.xy[e.0 as usize], l.xy[e.1 as usize]) <= CUT_REACH).map(|(e, _)| *e).collect();
        walls.sort_unstable();
        for (a, b) in walls { for u in &pts { if full(*u, Far::Wall(a, b), [a, b]) { out.push((*u, Far::Wall(a, b))) } } }
        out
    }

    fn overfull(&mut self) -> Vec<Over> { self.b.layers.iter_mut().map(|l| l.overfull()).collect() }

    pub fn negotiate(&mut self, ends: Ends) -> Vec<Over> {
        let mut queue: VecDeque<i32> = self.missing().into();
        let mut over = vec![];
        for rnd in 0..MAX_ROUNDS {
            for l in &mut self.b.layers { l.present = min(PRESENT * GROWTH.powf(self.rounds as f64), PRESENT_MAX) }
            self.rounds += 1;
            let before = (self.missing(), self.rips);
            while !queue.is_empty() && self.rips < MAX_RIPS {
                let name = queue.pop_front().unwrap();
                if !self.is_in(name) && ends(self, name) { queue.extend(self.place(name, true, true)) }
            }
            let failed = self.missing();
            over = self.overfull();
            let n_over: usize = over.iter().map(|o| o.len()).sum();
            let at_vias = over.iter().enumerate().flat_map(|(li, o)| o.iter().map(move |p| (li, p.0))).filter(|(li, p)| !self.vias_at(*li, *p).is_empty()).count();
            self.say(format!("round {rnd}: {} connections in, {} not, {n_over} places overfull ({at_vias} at new vias), {} vias, {} rips",
                self.conns.len() - failed.len(), failed.len(), self.b.planted.iter().map(|v| v.len()).sum::<usize>(), self.rips));
            if (n_over == 0 && failed.is_empty()) || self.rips >= MAX_RIPS || rnd == MAX_ROUNDS - 1 { break }
            if n_over == 0 && (&failed, self.rips) == (&before.0, before.1) { break }
            let mut again: BTreeSet<i32> = BTreeSet::new();
            let mut crowded: BTreeSet<(u64, u64)> = BTreeSet::new();
            for (li, o) in over.iter().enumerate() {
                for (p, _) in o {
                    let n = self.b.layers[li].named(*p);
                    *self.b.layers[li].history.entry(n).or_insert(0.0) += HISTORY;
                    again.extend(self.takers(li, *p));
                    crowded.extend(self.vias_at(li, *p).iter().map(|v| spot(v.1)));
                }
            }
            for at in crowded { *self.dear.entry(at).or_insert(0.0) += HISTORY }
            queue = failed.into();
            for name in again {
                if self.is_in(name) { self.take_out(name, false); if ends(self, name) { queue.extend(self.place(name, true, true)) } }
            }
        }
        over
    }

    /// Layer li as it is drawn now, with its shortfalls when a slack is given: kept for each state of the layer.
    fn drawn(&mut self, li: usize, slack: Option<f64>) -> &Drawing {
        let l = &self.b.layers[li];
        let cache = &mut self.drawings[li];
        let i = cache.iter().position(|d| d.0 == l.stamp).unwrap_or_else(|| {
            while cache.len() >= KEPT_DRAWINGS { cache.pop_front(); }
            let lines = draw(l, &mut self.memo[li]);
            let mut s = Sum::default();
            for x in lines.iter().flatten() { for p in x.windows(2) { s.add(dist(p[0], p[1])) } }
            cache.push_back((l.stamp, Drawing { lines, length: s.get(), short: None }));
            cache.len() - 1
        });
        let d = &mut cache[i].1;
        if let Some(s) = slack && d.short.as_ref().is_none_or(|x| x.0 != s) { d.short = Some((s, shortfalls(l, &mut self.memo[li], &d.lines, s))) }
        &cache[i].1
    }
    /// (mm of wire and VIA_COST a via, mm of wire, vias)
    pub fn energy(&mut self) -> (f64, f64, usize) {
        let mut s = Sum::default();
        for li in 0..self.b.layers.len() { s.add(self.drawn(li, None).length) }
        let n = self.b.planted.iter().map(|v| v.len()).sum::<usize>();
        (s.get() + VIA_COST * n as f64, s.get(), n)
    }
    pub fn legal(&mut self, slack: f64) -> bool {
        (0..self.b.layers.len()).all(|li| self.b.layers[li].overfull().is_empty() && self.drawn(li, Some(slack)).short.as_ref().unwrap().1.is_empty())
    }
    pub fn lines(&mut self) -> Vec<Lines> { (0..self.b.layers.len()).map(|li| self.drawn(li, None).lines.clone()).collect() }

    fn boxes(names: &[i32], wires: &[Vec<(usize, u32)>], lines: &[Lines], out: &mut Vec<Box4>) {
        for name in names {
            let mut b: Option<Box4> = None;
            for (li, wid) in &wires[*name as usize] {
                for p in lines[*li][*wid as usize].as_ref().unwrap().iter() {
                    let o = b.unwrap_or((p.0, p.1, p.0, p.1));
                    b = Some((min(o.0, p.0), min(o.1, p.1), max(o.2, p.0), max(o.3, p.1)));
                }
            }
            out.extend(b);
        }
    }

    /// One trial of `descend`: the energy after it if it stays (the boxes of what it moved go to `changes`).
    fn trial(&mut self, name: i32, energy: f64, slack: f64, push: bool, changes: &mut Vec<Box4>) -> Option<f64> {
        if self.kept.is_none() { self.kept = Some(self.b.clone()); self.work[2] += 1 }
        let rips = self.rips;
        let (wires, lines) = (self.b.wires.clone(), self.lines());
        self.take_out(name, false);
        let mut pushed = self.place(name, push, !push);
        let mut whole = self.is_in(name);
        for other in &pushed {
            if whole && !self.is_in(*other) { self.place(*other, false, true); whole = self.is_in(*other) }
        }
        self.rips = rips;
        if whole {
            let now = self.energy().0;
            if now < energy - ENERGY_EPS && self.legal(slack) {
                pushed.sort_unstable();
                pushed.insert(0, name);
                self.kept = None;
                Self::boxes(&pushed, &wires, &lines, changes);
                let lines = self.lines();
                Self::boxes(&pushed, &self.b.wires, &lines, changes);
                return Some(now);
            }
        }
        self.b = self.kept.clone().unwrap();
        self.work[2] += 1;
        None
    }

    pub fn descend(&mut self, slack: f64, news: Option<&[i32]>) -> usize {
        for l in &mut self.b.layers { l.present = PRESENT_MAX }
        self.kept = None;
        let (mut energy, mm, vias) = self.energy();
        self.say(format!("descent from energy {energy:.0} ({mm:.0} mm, {vias} vias)"));
        let (mut kept, mut changes): (usize, Vec<Box4>) = (0, vec![]);
        let mut seen: Vec<Option<usize>> = vec![None; self.conns.len()];
        if let Some(news) = news {
            let mut news = news.to_vec();
            news.sort_unstable();
            news.dedup();
            let lines = self.lines();
            Self::boxes(&news, &self.b.wires, &lines, &mut changes);
            for c in 0..self.conns.len() as i32 { if self.is_in(c) && news.binary_search(&c).is_err() { seen[c as usize] = Some(0) } }
        }
        for n in 0..DESCENT_PASSES {
            let (mut moved, mut trials) = (0, 0);
            let mut order: Vec<i32> = (0..self.conns.len() as i32).filter(|c| self.is_in(*c)).collect();
            order.sort_by_key(|c| (std::cmp::Reverse(self.b.planted[*c as usize].len()), *c));
            for name in order {
                if self.conns[name as usize].drill.is_none() { continue }
                if let Some(s) = seen[name as usize] {
                    let (lines, mut b) = (self.lines(), vec![]);
                    Self::boxes(&[name], &self.b.wires, &lines, &mut b);
                    let b = b[0];
                    if !changes[s..].iter().any(|a| a.0 <= b.2 && b.0 <= a.2 && a.1 <= b.3 && b.1 <= a.3) { continue }
                }
                trials += 1;
                let ways: &[bool] = if self.b.planted[name as usize].is_empty() { &[false] } else { &[true, false] };
                for push in ways { if let Some(e) = self.trial(name, energy, slack, *push, &mut changes) { energy = e; moved += 1 } }
                seen[name as usize] = Some(changes.len());
            }
            kept += moved;
            let (e, mm, vias) = self.energy();
            self.say(format!("descent {n}: {trials} connections tried, {moved} moves kept, energy {e:.0} ({mm:.0} mm, {vias} vias)"));
            if moved == 0 { break }
        }
        self.kept = None;
        kept
    }

    fn learn(&mut self, lines: &[Lines], bad: &[Short]) -> BTreeSet<i32> {
        let (mut again, mut named, mut unnamed) = (BTreeSet::new(), 0, 0);
        for (li, short) in bad.iter().enumerate() {
            let mut ats: Vec<P> = vec![];
            for b in short { if !ats.contains(&b.1) { ats.push(b.1) } }
            for at in ats {
                let found = self.cuts(li, at);
                for (u, v) in &found {
                    self.b.layers[li].cut(*u, *v);
                    again.extend(self.takers(li, Place::Cut(*u, *v)));
                }
                if !found.is_empty() { named += 1; continue }
                unnamed += 1;
                let l = &mut self.b.layers[li];
                for (wid, line) in lines[li].iter().enumerate() {
                    let Some(line) = line else { continue };
                    if line.windows(2).fold(f64::INFINITY, |m, p| min(m, point_segment(at, p[0], p[1]))) > BLOCK_REACH { continue }
                    let w = l.wires[wid].clone().unwrap();
                    again.insert(w.conn);
                    let es: BTreeSet<u32> = w.path.iter().copied().collect();
                    for e in es {
                        let (u, v) = l.edges[e as usize];
                        if point_segment(at, l.xy[u as usize], l.xy[v as usize]) <= BLOCK_REACH { let k: (i32, Name, Name) = l.block_key(w.net, e); *l.blocked.entry(k).or_insert(0.0) += BLOCK }
                    }
                }
            }
        }
        self.say(format!("  {named} short pieces at cuts too full ({} cuts are places now), {unnamed} at none", self.b.layers.iter().map(|l| l.cuts.len()).sum::<usize>()));
        again
    }
    fn shorts(&mut self, lines: &[Lines], slack: f64) -> Vec<Short> {
        (0..lines.len()).map(|li| shortfalls(&self.b.layers[li], &mut self.memo[li], &lines[li], slack)).collect()
    }
    pub fn bad(&mut self, slack: f64) -> Vec<Short> { let lines = self.lines(); self.shorts(&lines, slack) }
    pub fn over(&mut self) -> Vec<Over> { self.overfull() }

    /// `Weave.in_the_way`.
    pub fn in_the_way(&mut self, name: i32) -> Vec<i32> {
        let (b, dear, rips, news) = (self.b.clone(), std::mem::take(&mut self.dear), self.rips, self.news.clone());
        for l in &mut self.b.layers { l.present = PRESENT; l.history.clear(); l.rips.clear(); l.blocked.clear() }
        let mut who: BTreeSet<i32> = self.place(name, true, true).into_iter().collect();
        if self.is_in(name) {
            let over = self.overfull();
            for (li, o) in over.iter().enumerate() { for (p, _) in o { who.extend(self.takers(li, *p)) } }
        }
        who.remove(&name);
        (self.b, self.dear, self.rips, self.news, self.kept) = (b, dear, rips, news, None);
        who.into_iter().collect()
    }
    /// `Weave.widen`.
    pub fn widen(&mut self, name: i32, width: f64, slack: f64) -> bool {
        let before = std::mem::replace(&mut self.b.widths[name as usize], width);
        let was: Vec<(usize, u32, f64)> = self.b.wires[name as usize].iter().map(|(li, wid)| (*li, *wid, self.b.layers[*li].wire(*wid).width)).collect();
        for (li, wid, _) in &was { self.b.layers[*li].widen(*wid, width) }
        self.kept = None;
        if self.legal(slack) { return true }
        self.b.widths[name as usize] = before;
        for (li, wid, w) in &was { self.b.layers[*li].widen(*wid, *w) }
        false
    }

    pub fn close(&mut self, slack: f64) -> Vec<i32> {
        for l in &mut self.b.layers { l.present = PRESENT_MAX; l.rips.clear() }
        let mut got = vec![];
        for name in self.out() {
            for push in [false, true] {
                let (before, rips) = (self.b.clone(), self.rips);
                self.work[2] += 1;
                let pushed = self.place(name, push, true);
                let mut whole = self.is_in(name);
                for other in pushed { if whole && !self.is_in(other) { self.place(other, false, true); whole = self.is_in(other) } }
                for _ in 0..if whole { CLOSE_ROUNDS } else { 0 } {
                    let over = self.overfull();
                    let mut crowd: BTreeSet<i32> = over.iter().enumerate().flat_map(|(li, o)| o.iter().flat_map(|p| self.takers(li, p.0)).collect::<Vec<_>>()).collect();
                    if crowd.is_empty() {
                        let lines = self.lines();
                        let bad = self.shorts(&lines, slack);
                        if bad.iter().all(|b| b.is_empty()) { break }
                        crowd = self.learn(&lines, &bad);
                    }
                    for other in crowd {
                        self.take_out(other, false);
                        self.place(other, false, true);
                        whole = whole && self.is_in(other);
                    }
                }
                self.rips = rips;
                if whole && self.legal(slack) { got.push(name); break }
                self.b = before;
            }
        }
        self.say(format!("closing: {} of {} connections that were out put in", got.len(), got.len() + self.out().len()));
        got
    }

    pub fn settle(&mut self, slack: f64, ends: Ends) -> (Vec<Over>, Vec<Short>) {
        let (mut over, mut bad) = (vec![], vec![]);
        for rnd in 0..DRAW_ROUNDS {
            over = self.negotiate(ends);
            let lines = self.lines();
            bad = self.shorts(&lines, slack);
            let on: BTreeSet<i32> = bad.iter().enumerate().flat_map(|(li, b)| b.iter().map(move |b| (li, b.0))).map(|(li, w)| self.b.layers[li].wire(w).conn).collect();
            self.say(format!("drawing {rnd}: {} pieces fall short, on {} connections", bad.iter().map(|b| b.len()).sum::<usize>(), on.len()));
            if bad.iter().all(|b| b.is_empty()) || over.iter().any(|o| !o.is_empty()) || rnd == DRAW_ROUNDS - 1 { break }
            for name in self.learn(&lines, &bad) { self.take_out(name, true) }
        }
        (over, bad)
    }
}

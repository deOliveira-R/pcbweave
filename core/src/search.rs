//! `Sketch.search`: the cheapest way to join copper to copper through the layers (what it does and why is told at
//! `_search` in topo/sketch.py).
use crate::board::{Bands, Between, CENTRE, Far, Layer, NONE, Named, Name, ROOM_EPS, Region, W, X, beside, need, pair, shared, site_name};
use crate::length::{Length, Middles, Tight};
use crate::num::{P, Sum, dist, hypot, max, min};
use rustc_hash::{FxHashMap, FxHashSet};
use std::collections::BinaryHeap;
use std::rc::Rc;

const COST_MAX: f64 = 10.0 * 1000.0;
pub const VIA_COST: f64 = 5.0;
pub const CUT_REACH: f64 = 1.5;

/// A place where a via may be drilled: its number, where it is, each layer's triangle there, a price added to it.
pub struct Site { pub id: u32, pub at: P, pub tris: Vec<u32>, pub dear: f64 }
pub struct Ask<'a> {
    pub layers: &'a [Layer], pub name: i32, pub probe: W, pub sources: &'a [(usize, u32)], pub targets: &'a [(usize, u32)],
    pub sites: &'a [Site], pub via: (f64, f64), pub rip: bool, pub soft: &'a [FxHashMap<u32, i32>],
    /// how long a way is: its line pulled tight, or through the middles of its slots (`length.rs`)
    pub tight: bool,
}
/// segments: one piece of the way a layer (the side and the slot on it; no slot on the sides of a wire it joined);
/// drilled: the sites, with each layer's region; ripped: the connections in the way.
pub struct Found { pub segments: Vec<(usize, Vec<(u32, Option<u32>)>)>, pub drilled: Vec<(usize, Vec<Region>)>, pub ripped: Vec<i32>, pub cost: f64 }

pub fn search(p: &Ask, pops: &mut u64) -> Option<Found> { if p.tight { found::<Tight>(p, pops) } else { found::<Middles>(p, pops) } }
/// `search`: made again until the way pays for the room it takes from itself.
fn found<L: Length>(p: &Ask, pops: &mut u64) -> Option<Found> {
    let mut watch: FxHashSet<(usize, u32)> = FxHashSet::default();
    loop {
        let got = once::<L>(p, &watch, pops)?;
        let before = watch.len();
        for (li, steps) in &got.segments {
            let sk = &p.layers[*li];
            let mut es: Vec<(u32, u32)> = steps.iter().filter_map(|(e, q)| q.map(|q| (*e, q))).collect();
            es.sort_unstable();
            for run in es.chunk_by(|a, b| a.0 == b.0) {
                let e = run[0].0;
                if run.len() > 1 && !watch.contains(&(*li, e)) && !sk.forced[e as usize] {
                    let mut ws = sk.ws(e);
                    for (_, q) in run.iter().rev() { ws.insert(*q as usize, p.probe) }
                    if sk.side_short(e, &ws) > ROOM_EPS { watch.insert((*li, e)); }
                }
            }
        }
        if watch.len() == before { return Some(got) }
    }
}

const TAG_IN: u64 = 0;
const TAG_END: u64 = 1;
const TAG_DRILL: u64 = 2;
#[derive(Clone, Copy, PartialEq)]
enum Yet { No, Yes, At(u32) }
#[derive(Clone, Copy)]
enum St { In { li: usize, t: u32, r: (u8, u32), entry: Option<u8>, yet: Yet }, End { li: usize, e: u32, stored: u32, tail: u32 }, Drill { site: u32, li: usize } }
fn pack(s: St) -> u64 {
    match s {
        St::In { li, t, r, entry, yet } => {
            let y = match yet { Yet::No => 0, Yet::Yes => 1, Yet::At(s) => s + 2 };
            assert!(li < 8 && t < 1 << 21 && r.1 < 1 << 10 && y < 1 << 20);
            TAG_IN | (li as u64) << 2 | (t as u64) << 5 | (r.0 as u64) << 26 | (r.1 as u64) << 28 | (entry.unwrap_or(3) as u64) << 38 | (y as u64) << 40
        }
        St::End { li, e, stored, tail } => { assert!(e < 1 << 22 && stored < 1 << 12 && tail < 1 << 20); TAG_END | (li as u64) << 2 | (e as u64) << 5 | (stored as u64) << 27 | (tail as u64) << 39 }
        St::Drill { site, li } => TAG_DRILL | (li as u64) << 2 | (site as u64) << 5,
    }
}
#[derive(Clone, Copy)]
enum Push { No, Wire(u32), Soft(i32) }
/// A way to a state: what it costs and by what line. `more`: another way to the same state, neither being as good as the
/// other wherever they go on to; `turn`: the number of its entry in the heap (0: a way as good as this one has come since).
struct Rec<L> { st: St, best: f64, prev: u32, step: Option<(u32, u32)>, push: Push, line: L, more: u32, turn: u32 }
/// (cost and what is still ahead at least, the entry's number, the way)
struct Item(f64, u32, u32);
impl PartialEq for Item { fn eq(&self, o: &Self) -> bool { self.1 == o.1 } }
impl Eq for Item {}
impl PartialOrd for Item { fn partial_cmp(&self, o: &Self) -> Option<std::cmp::Ordering> { Some(self.cmp(o)) } }
impl Ord for Item { fn cmp(&self, o: &Self) -> std::cmp::Ordering { o.0.total_cmp(&self.0).then(o.1.cmp(&self.1)) } }

type Beyond = Vec<(u32, Between)>;
struct Cut { uv: (u32, Far), hands: FxHashMap<u32, u8>, ws: Vec<W> }
struct Run<'a, L> {
    p: &'a Ask<'a>, probe: W, pitch: f64, goal: Vec<Vec<bool>>, bands: Vec<Vec<Option<Rc<Bands>>>>,
    beyond: FxHashMap<(usize, u32), Rc<Beyond>>, squeezes: FxHashMap<(usize, u32, (u8, u32)), f64>, stood: FxHashMap<(usize, u32), ((u8, u32), f64)>,
    cuts: Vec<Vec<Cut>>, cuts_in: Vec<FxHashMap<u32, Vec<usize>>>, trunks: Vec<FxHashMap<u32, (bool, bool)>>, bx: (f64, f64, f64, f64),
    heap: BinaryHeap<Item>, index: FxHashMap<u64, u32>, recs: Vec<Rec<L>>, n: u32, tails: Vec<Vec<u32>>, scratch: Vec<W>,
}

impl<'a, L: Length> Run<'a, L> {
    fn bands_of(&mut self, li: usize, t: u32) -> Rc<Bands> {
        let p = self.p;
        self.bands[li][t as usize].get_or_insert_with(|| Rc::new(p.layers[li].bands(t, None))).clone()
    }
    /// The wires of side e with the probe at each of `slots` (places among the wires that are there).
    fn both(&mut self, li: usize, e: u32, slots: &mut [u32]) -> Vec<W> {
        let sk = &self.p.layers[li];
        let mut out = std::mem::take(&mut self.scratch);
        out.clear();
        out.extend(sk.cross[e as usize].iter().map(|x| sk.w(*x)));
        slots.sort_unstable_by(|a, b| b.cmp(a));
        for q in slots { out.insert(*q as usize, self.probe) }
        out
    }
    fn exit_price(&mut self, li: usize, e: u32, stored: u32) -> f64 {
        let p = self.p;
        let sk = &p.layers[li];
        let [a, b] = sk.et[e as usize];
        let t = if sk.free(a) { a } else { b };
        let c = (0..3).find(|c| sk.te[t as usize][(c + 1) % 3] == e).unwrap();
        let bands = self.bands_of(li, t);
        let ws: Vec<W> = bands[c].iter().map(|x| sk.w(*x)).collect();
        let one = sk.price(self.pitch, sk.corner_short(t, c, &ws, true, Some(self.probe)), || sk.corner_name(t, c));
        let ws = self.both(li, e, &mut [stored]);
        let two = sk.price(self.pitch, sk.side_short(e, &ws), || sk.side_name(e));
        self.scratch = ws;
        one + two
    }
    fn beyond_of(&mut self, li: usize, site: u32) -> Rc<Beyond> {
        if let Some(f) = self.beyond.get(&(li, site)) { return f.clone() }
        let sk = &self.p.layers[li];
        let (at, t) = (self.p.sites[site as usize].at, self.p.sites[site as usize].tris[li]);
        let bands = self.bands_of(li, t);
        let q = sk.tris[t as usize];
        let mut seen: Vec<u32> = q.to_vec();
        let mut front: Vec<u32> = q.iter().flat_map(|c| sk.around(*c)).collect();
        let mut found = vec![];
        while let Some(x) = front.pop() {
            if seen.contains(&x) || sk.is_helper(x) || hypot(at.0 - sk.xy[x as usize].0, at.1 - sk.xy[x as usize].1) > CUT_REACH { continue }
            seen.push(x);
            front.extend(sk.around(x));
            if !sk.owners(x).is_empty() && let Some(b) = sk.beyond(t, at, x, &bands) && !(b.0.is_empty() && b.1.is_empty()) { found.push((x, b)) }
        }
        let f = Rc::new(found);
        self.beyond.insert((li, site), f.clone());
        f
    }
    fn squeeze(&mut self, li: usize, site: u32, r: (u8, u32)) -> f64 {
        if let Some(s) = self.squeezes.get(&(li, site, r)) { return *s }
        let p = self.p;
        let sk = &p.layers[li];
        let (at, t) = (p.sites[site as usize].at, p.sites[site as usize].tris[li]);
        let (via, net) = (p.via, self.probe.net);
        let bands = self.bands_of(li, t);
        let mut shorts: Vec<((Name, Name), f64)> = vec![];
        let mut lacks = |x: u32, near: &[W]| {
            if near.is_empty() { return }
            let mut n = need(near, |w| sk.clearance_at(x, w.net, w.clearance), |w| if w.net == net { 0.0 } else { via.0 + max(w.clearance, via.1) });
            if sk.is_own(x, near[0].net) { n -= near[0].width / 2.0 }
            let [a, b] = beside([site_name(at), sk.name(x)]);
            let place = pair(a, b);
            let i = shorts.iter().position(|s| s.0 == place).unwrap_or_else(|| { shorts.push((place, 0.0)); shorts.len() - 1 });
            shorts[i].1 = max(shorts[i].1, n - dist(at, sk.xy[x as usize]));
        };
        let mut near = vec![];
        for c in 0..3 {
            let b = &bands[c];
            let b = if r.0 as usize == c { &b[..r.1 as usize] } else { &b[..] };
            near.clear();
            near.extend(b.iter().map(|x| sk.w(*x)));
            lacks(sk.tris[t as usize][c], &near);
        }
        for (x, (first, rest)) in self.beyond_of(li, site).iter() {
            near.clear();
            near.extend(rest.iter().rev().map(|y| sk.w(*y)));
            near.extend(first.iter().rev().filter(|(c, i, _, n)| (r.0 == *c && *i >= r.1) == *n).map(|f| sk.w(f.2)));
            lacks(*x, &near);
        }
        let mut s = Sum::default();
        for ((a, b), short) in shorts { s.add(sk.price(self.pitch, short, || Named::Side(a, b))) }
        self.squeezes.insert((li, site, r), s.get());
        s.get()
    }
    fn regions(&mut self, li: usize, t: u32) -> Vec<(u8, u32)> {
        let b = self.bands_of(li, t);
        (0..3u8).flat_map(|c| (0..b[c as usize].len() as u32).map(move |k| (c, k))).chain([(CENTRE, 0)]).collect()
    }
    fn stand(&mut self, li: usize, site: u32) -> ((u8, u32), f64) {
        if let Some(s) = self.stood.get(&(li, site)) { return *s }
        let mut best: Option<((u8, u32), f64)> = None;
        for r in self.regions(li, self.p.sites[site as usize].tris[li]) {
            let s = self.squeeze(li, site, r);
            if best.is_none_or(|b| s < b.1) { best = Some((r, s)) }
        }
        self.stood.insert((li, site), best.unwrap());
        best.unwrap()
    }
    /// Is one of the ways to a state, from the first on, as good as this one?
    fn beaten(&self, mut first: u32, cost: f64, line: &L) -> bool {
        while first != NONE {
            let r = &self.recs[first as usize];
            if r.line.as_good(r.best, line, cost) { return true }
            first = r.more;
        }
        false
    }
    fn useless(&self, s: St, cost: f64, line: &L) -> bool { self.index.get(&pack(s)).is_some_and(|i| self.beaten(*i, cost, line)) }
    fn reach(&mut self, st: St, cost: f64, prev: u32, step: Option<(u32, u32)>, push: Push, line: L) {
        let mut i = self.index.get(&pack(st)).copied().unwrap_or(NONE);
        if self.beaten(i, cost, &line) { return }
        let (mut more, mut gone) = (NONE, NONE);
        while i != NONE {
            let r = &mut self.recs[i as usize];
            let next = r.more;
            if line.as_good(cost, &r.line, r.best) { (r.turn, gone) = (0, i) } else { (r.more, more) = (more, i) }
            i = next;
        }
        self.n += 1;
        let (b, (p, q)) = (self.bx, line.ends());
        let ahead = hypot((b.0 - max(p.0, q.0)).max(0.0).max(min(p.0, q.0) - b.2), (b.1 - max(p.1, q.1)).max(0.0).max(min(p.1, q.1) - b.3));
        let rec = Rec { st, best: cost, prev, step, push, line, more, turn: self.n };
        let i = if L::OVER && gone != NONE { self.recs[gone as usize] = rec; gone } else { self.recs.push(rec); self.recs.len() as u32 - 1 };
        self.index.insert(pack(st), i);
        self.heap.push(Item(cost + ahead, self.n, i));
    }
    fn cut_price(&self, li: usize, state: u32, gone: &[u32], t: u32, e: u32) -> Option<f64> {
        let sk = &self.p.layers[li];
        let mut total = 0.0;
        for c in self.cuts_in[li].get(&t).map_or(&[][..], |v| v) {
            let cut = &self.cuts[li][*c];
            let Some(out) = cut.hands.get(&e) else { continue };
            let mut came = gone.iter().rev().find_map(|g| cut.hands.get(g));
            let mut s = if came.is_none() { state } else { NONE };
            while s != NONE && let St::In { li: l, t, entry: Some(x), .. } = self.recs[s as usize].st && l == li {
                came = cut.hands.get(&sk.te[t as usize][x as usize]);
                if came.is_some() { break }
                s = self.recs[s as usize].prev;
            }
            if came.is_none_or(|c| c == out) { continue }
            let mut short = f64::INFINITY;
            for k in 0..=cut.ws.len() {
                let mut ws = cut.ws.clone();
                ws.insert(k, self.probe);
                short = short.min(sk.cut_short(cut.uv.0, cut.uv.1, &ws));
            }
            let ends = if let Far::Point(v) = cut.uv.1 { [cut.uv.0, v] } else { [cut.uv.0; 2] };
            if short > ROOM_EPS && sk.fixed(&ends) && sk.cut_short(cut.uv.0, cut.uv.1, &[self.probe]) > ROOM_EPS { return None }
            total += sk.price(self.pitch, short, || sk.cut_name(cut.uv.0, cut.uv.1));
        }
        Some(total)
    }
    fn joined(&self, li: usize, state: u32, e: u32, stored: u32, t2: u32) -> Vec<(Vec<u32>, f64)> {
        let sk = &self.p.layers[li];
        let (ws, mut out) = (&sk.cross[e as usize], vec![]);
        'at: for at in [stored as i64 - 1, stored as i64] {
            if at < 0 || at >= ws.len() as i64 { continue }
            let (wid, idx) = ws[at as usize];
            let Some((first, last)) = self.trunks[li].get(&wid) else { continue };
            let (path, s2, idx) = (&sk.wire(wid).path, &sk.te[t2 as usize], idx as usize);
            let (tail, ids): (Vec<u32>, Vec<u32>) = if *last && idx + 1 < path.len() && s2.contains(&path[idx + 1]) {
                (path[idx + 1..].to_vec(), (idx as u32 + 1..path.len() as u32).collect())
            } else if *first && idx > 0 && s2.contains(&path[idx - 1]) {
                (path[..idx].iter().rev().copied().collect(), (0..idx as u32).rev().collect())
            } else { continue };
            let (mut more, mut gone) = (0.0, vec![e]);
            for (e2, i2) in tail.iter().zip(&ids) {
                if !self.cuts_in[li].is_empty() {
                    let t = sk.triangle(gone[gone.len() - 1], *e2).unwrap();
                    let Some(past) = self.cut_price(li, state, &gone, t, *e2) else { continue 'at };
                    more += past;
                }
                gone.push(*e2);
                if *e2 == tail[tail.len() - 1] { continue }
                let on = &sk.cross[*e2 as usize];
                let k = on.iter().position(|x| *x == (wid, *i2)).unwrap();
                let mut v: Vec<W> = on.iter().map(|x| sk.w(*x)).collect();
                v.insert(k, self.probe);
                more += sk.price(self.pitch, sk.side_short(*e2, &v), || sk.side_name(*e2));
            }
            out.push((tail, more));
        }
        out
    }
}

fn once<L: Length>(p: &Ask, watch: &FxHashSet<(usize, u32)>, pops: &mut u64) -> Option<Found> {
    let nl = p.layers.len();
    let probe = p.probe;
    let mut goal: Vec<Vec<bool>> = p.layers.iter().map(|l| vec![false; l.edges.len()]).collect();
    for (li, k) in p.targets { for e in p.layers[*li as usize].ends.get(k).map_or(&[][..], |v| v) { goal[*li as usize][*e as usize] = true } }
    let mut sites_in: Vec<FxHashMap<u32, Vec<u32>>> = vec![FxHashMap::default(); nl];
    for (s, site) in p.sites.iter().enumerate() { for li in 0..nl { sites_in[li].entry(site.tris[li]).or_default().push(s as u32) } }
    let soft_owner = |li: usize, t: u32| p.layers[li].solid_at(Some(t)).iter().find_map(|k| if *k >= 0 { p.soft[li].get(&(*k as u32)).copied().filter(|c| *c != p.name) } else { None });
    let trunks: Vec<FxHashMap<u32, (bool, bool)>> = p.layers.iter().enumerate().map(|(li, l)| l.wires.iter().enumerate().filter_map(|(i, w)| w.as_ref().filter(|w| w.net == probe.net).map(|w| (i, w)))
        .map(|(i, w)| (i as u32, (goal[li][w.path[0] as usize], goal[li][w.path[w.path.len() - 1] as usize]))).filter(|(_, g)| g.0 || g.1).collect()).collect();
    let mut bx = (f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY);
    for li in 0..nl {
        let l = &p.layers[li];
        let mut take = |e: u32| for v in [l.edges[e as usize].0, l.edges[e as usize].1] {
            let q = l.xy[v as usize];
            bx = (bx.0.min(q.0), bx.1.min(q.1), bx.2.max(q.0), bx.3.max(q.1));
        };
        goal[li].iter().enumerate().filter(|g| *g.1).for_each(|g| take(g.0 as u32));
        for w in trunks[li].keys() { l.wire(*w).path.iter().for_each(|e| take(*e)) }
    }
    if bx.0.is_infinite() { return None }
    let (mut cuts, mut cuts_in) = (vec![], vec![]);
    for l in p.layers {
        let (mut c, mut at): (Vec<Cut>, FxHashMap<u32, Vec<usize>>) = (vec![], FxHashMap::default());
        for (uv, ..) in &l.cuts {
            let Some(s) = l.strip(uv.0, uv.1) else { continue };
            let mut hands: FxHashMap<u32, u8> = s.1.iter().map(|(a, b)| (l.eid[&crate::board::key(*a, *b)], 0)).collect();
            hands.extend(s.2.iter().map(|(a, b)| (l.eid[&crate::board::key(*a, *b)], 1)));
            for t in &s.0 { at.entry(*t).or_default().push(c.len()) }
            c.push(Cut { uv: *uv, hands, ws: l.across(&s).into_iter().map(|x| l.w(x)).collect() });
        }
        cuts.push(c);
        cuts_in.push(at);
    }
    let mut r = Run::<L> {
        p, probe, pitch: probe.width + probe.clearance, goal, bands: p.layers.iter().map(|l| vec![None; l.tris.len()]).collect(), beyond: FxHashMap::default(),
        squeezes: FxHashMap::default(), stood: FxHashMap::default(), cuts, cuts_in, trunks, bx, heap: BinaryHeap::new(), index: FxHashMap::default(),
        recs: vec![], n: 0, tails: vec![vec![]], scratch: vec![],
    };
    for (li, k) in p.sources {
        let li = *li as usize;
        let sk = &p.layers[li];
        for e in sk.ends.get(k).map_or(&[][..], |v| v) {
            let [a, b] = sk.et[*e as usize];
            let t = if sk.free(a) { a } else { b };
            let i = sk.te[t as usize].iter().position(|x| x == e).unwrap();
            let (u, v) = (sk.tris[t as usize][i], sk.tris[t as usize][(i + 1) % 3]);
            let total = sk.cross[*e as usize].len() as u32;
            for q in 0..=total {
                let stored = if u < v { q } else { total - q };
                let b = r.bands_of(li, t);
                let cost = r.exit_price(li, *e, stored);
                r.reach(St::In { li, t, r: sk.region(i, q, &b), entry: Some(i as u8), yet: Yet::No }, cost, NONE, Some((*e, stored)), Push::No, L::at(sk.mid(u, v, q, total)));
            }
        }
    }
    let mut end = NONE;
    while let Some(Item(_, turn, s)) = r.heap.pop() {
        *pops += 1;
        let Rec { st, best: d, turn: now, ref line, .. } = r.recs[s as usize];
        if turn != now { continue }
        if d > COST_MAX { break }
        let line = line.clone();
        match st {
            St::End { .. } => { end = s; break }
            St::Drill { site, li: came } => {
                let w = &p.sites[site as usize].tris;
                for li in 0..nl {
                    if li == came { continue }
                    let to = |q| St::In { li, t: w[li], r: q, entry: None, yet: Yet::At(site) };
                    let open: Vec<_> = r.regions(li, w[li]).into_iter().filter(|q| !r.useless(to(*q), d, &line)).collect();
                    if open.is_empty() { continue }
                    let mut rest = Sum::default();
                    for lk in 0..nl { if lk != came && lk != li { rest.add(r.stand(lk, site).1) } }
                    for q in open { let c = d + rest.get() + r.squeeze(li, site, q); r.reach(to(q), c, s, None, Push::No, line.clone()) }
                }
            }
            St::In { li, t, r: region, entry, yet } => {
                let sk = &p.layers[li];
                let bands = r.bands_of(li, t);
                let inside = !sk.free(t);
                for site in sites_in[li].get(&t).map_or(&[][..], |v| v) {
                    if yet == Yet::At(*site) { continue }
                    let there = line.to(p.sites[*site as usize].at);
                    let cost = line.cost(d, &there) + VIA_COST + p.sites[*site as usize].dear;
                    let to = St::Drill { site: *site, li };
                    if !r.useless(to, cost, &there) { let c = cost + r.squeeze(li, *site, region); r.reach(to, c, s, None, Push::No, there) }
                }
                let q3 = sk.tris[t as usize];
                for x in 0..3usize {
                    if entry == Some(x as u8) { continue }
                    let q = if inside { 0 } else { match sk.slot(x, region, &bands) { Some(q) => q, None => continue } };
                    let (u, v, e) = (q3[x], q3[(x + 1) % 3], sk.te[t as usize][x]);
                    let total = sk.cross[e as usize].len() as u32;
                    let stored = if u < v { q } else { total - q };
                    let past = line.through(sk.xy[u as usize], sk.xy[v as usize], entry.is_some_and(|en| x == (en as usize + 1) % 3), sk.mid(u, v, q, total));
                    let mut cost = line.cost(d, &past);
                    if !sk.blocked.is_empty() {
                        cost += sk.blocked.get(&sk.block_key(probe.net, e)).copied().unwrap_or(0.0);
                    }
                    let t2 = sk.et[e as usize][if u < v { 1 } else { 0 }];
                    let mut push = Push::No;
                    let forced = sk.forced[e as usize];
                    let ends_here = forced && r.goal[li][e as usize] && !inside;
                    let nxt = if ends_here { St::End { li, e, stored, tail: 0 } } else if t2 == NONE { continue } else {
                        let i2 = sk.te[t2 as usize].iter().position(|y| *y == e).unwrap();
                        let r2 = if sk.free(t2) { let b2 = r.bands_of(li, t2); sk.region(i2, total - q, &b2) } else { (CENTRE, 0) };
                        St::In { li, t: t2, r: r2, entry: Some(i2 as u8), yet: if yet == Yet::No { Yet::No } else { Yet::Yes } }
                    };
                    if (ends_here || r.trunks[li].is_empty()) && r.useless(nxt, cost, &past) { continue }
                    if let Some(en) = entry && !inside {
                        let c = shared(en as usize, x);
                        let mut short = 0.0;
                        if sk.forced[sk.te[t as usize][(c + 1) % 3] as usize] {
                            let k = if region.0 as usize == c { region.1 as usize } else { bands[c].len() };
                            let mut ws = std::mem::take(&mut r.scratch);
                            ws.clear();
                            ws.extend(bands[c][..k].iter().map(|x| sk.w(*x)));
                            ws.push(probe);
                            ws.extend(bands[c][k..].iter().map(|x| sk.w(*x)));
                            short = sk.corner_short(t, c, &ws, true, None);
                            r.scratch = ws;
                        }
                        if short > ROOM_EPS && sk.fixed(&sk.tris[t as usize]) && sk.corner_short(t, c, &[probe], false, None) > ROOM_EPS { continue }
                        cost += sk.price(r.pitch, short, || sk.corner_name(t, c));
                    }
                    if !inside && r.cuts_in[li].contains_key(&t) { match r.cut_price(li, s, &[], t, e) { Some(m) => cost += m, None => continue } }
                    if ends_here {
                        cost += r.exit_price(li, e, stored);
                    } else {
                        let open2 = sk.free(t2);
                        if inside || !open2 {
                            let owner = if open2 { None } else { soft_owner(li, t2) };
                            if !open2 && (owner.is_none() || !p.rip) { continue }
                            if !inside { cost += sk.rip(owner.unwrap()); push = Push::Soft(owner.unwrap()) }
                        } else if forced { continue } else {
                            let mut slots = vec![stored];
                            if watch.contains(&(li, e)) {
                                let mut b = s;
                                while b != NONE {
                                    let w = &r.recs[b as usize];
                                    if let (Some((f, at)), St::In { li: l, .. } | St::End { li: l, .. }) = (w.step, w.st) && f == e && l == li { slots.push(at) }
                                    b = w.prev;
                                }
                            }
                            let ws = r.both(li, e, &mut slots);
                            let short = sk.side_short(e, &ws);
                            r.scratch = ws;
                            let (a, b) = sk.edges[e as usize];
                            if short > ROOM_EPS && sk.fixed(&[a, b]) && sk.side_short(e, &[probe]) > ROOM_EPS { continue }
                            cost += sk.price(r.pitch, short, || sk.side_name(e));
                        }
                        if open2 && !inside && !r.trunks[li].is_empty() {
                            for (tail, more) in r.joined(li, s, e, stored, t2) {
                                let id = r.tails.iter().position(|y| *y == tail).unwrap_or_else(|| { r.tails.push(tail); r.tails.len() - 1 }) as u32;
                                r.reach(St::End { li, e, stored, tail: id }, cost + more, s, Some((e, stored)), push, past.clone());
                            }
                        }
                    }
                    r.reach(nxt, cost, s, Some((e, stored)), push, past);
                }
                if p.rip && !inside {
                    let (c, k) = (region.0 as usize, region.1);
                    let mut go = |q: (u8, u32), x: X| {
                        let cost = d + sk.rip(sk.wire(x.0).conn);
                        r.reach(St::In { li, t, r: q, entry, yet }, cost, s, None, Push::Wire(x.0), line.clone());
                    };
                    if region.0 == CENTRE {
                        for x in 0..3 { if let Some(w) = bands[x].last() { go((x as u8, bands[x].len() as u32 - 1), *w) } }
                    } else {
                        let n = bands[c].len() as u32;
                        if k < n { go(if k + 1 < n { (region.0, k + 1) } else { (CENTRE, 0) }, bands[c][k as usize]) }
                        if k > 0 { go((region.0, k - 1), bands[c][k as usize - 1]) }
                    }
                }
            }
        }
    }
    if end == NONE { return None }
    let recs = std::mem::take(&mut r.recs);
    let mut chain = vec![];
    let mut s = end;
    while s != NONE { chain.push(&recs[s as usize]); s = recs[s as usize].prev }
    chain.reverse();
    let (mut segments, mut drilled, mut ripped): (Vec<(usize, Vec<(u32, Option<u32>)>)>, Vec<_>, Vec<i32>) = (vec![], vec![], vec![]);
    let mut open = false;
    let region_of = |r: &Rec<L>| match r.st { St::In { li, r, .. } => (li, r), _ => unreachable!() };
    for k in 0..chain.len() {
        let c = chain[k];
        let li = match c.st {
            St::Drill { site, li: came } => {
                let mut stands: Vec<_> = (0..nl).map(|l| r.stand(l, site).0).collect();
                stands[came] = region_of(chain[k - 1]).1;
                let (to, q) = region_of(chain[k + 1]);
                stands[to] = q;
                drilled.push((site as usize, stands));
                open = false;
                continue;
            }
            St::In { li, .. } | St::End { li, .. } => li,
        };
        match c.push { Push::No => {} Push::Wire(w) => ripped.push(p.layers[li].wire(w).conn), Push::Soft(c) => ripped.push(c) }
        if !open { segments.push((li, vec![])); open = true }
        if let Some((e, q)) = c.step { segments.last_mut().unwrap().1.push((e, Some(q))) }
    }
    if let St::End { tail, .. } = recs[end as usize].st { for e in &r.tails[tail as usize] { segments.last_mut().unwrap().1.push((*e, None)) } }
    ripped.sort_unstable();
    ripped.dedup();
    Some(Found { segments, drilled, ripped, cost: recs[end as usize].best })
}

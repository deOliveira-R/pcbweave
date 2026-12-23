//! The one move: a few connections come out and go in again one after the other, each the cheapest way that makes nothing
//! else give way, and the board stays so where it then costs less. Made over and over (ruin and recreate: Schrimpf and
//! others, 2000), it finishes a board, makes it shorter and mends it: these differ only in the board it starts from.
//! While something is still wanted a try may also be the negotiation, in which everything gives way at a price.
//!
//! What a board costs is one number (`Weave::cost`): mm of wire, VIA_COST a via, THIN_COST a mm of wire below its net's
//! full width, OPEN_COST a connection still wanted. It never rises.
//!
//! What chance picks (which place, how many, who, in what order) says where to look and never what is true: whether a
//! board is legal, whole and cheaper is found out from the board as drawn. There is no clock here: what a try does, and
//! where a run is over, follows from the seed and the tries before it, so a run can be made again, try for try.
use crate::board::{Far, ROOM_EPS};
use crate::draw::Lines;
use crate::num::{P, dist, min, point_segment};
use crate::weave::{PRESENT, PRESENT_MAX, Weave};

/// Connections still wanted cost this much (chosen: more than any way costs, so putting one in always pays).
const OPEN_COST: f64 = 1000.0;
/// What a mm of wire below its net's full width costs more (chosen: as much again).
const THIN_COST: f64 = 1.0;
/// mm: a board that costs less by no more than this is the same board.
const LEAST_GAIN: f64 = 1e-3;
/// How many connections come out at a time, one of these at random (chosen: from one alone to what stands round a place).
const SIZES: [usize; 6] = [1, 2, 3, 5, 8, 12];
/// Of the connections in the way of one that has no way, this many come out at most (chosen: the largest of SIZES).
const MOST_IN_THE_WAY: usize = SIZES[SIZES.len() - 1];
/// Of the connections still wanted, this many go in together at most (chosen).
const WANTED_AT_ONCE: usize = 3;
/// One try in this many is made at a connection still wanted, while there is one (chosen: half of them).
const AT_WANTED: usize = 2;
/// One in this many of those takes out who is in its way, the others who is nearest (chosen: half of them).
const IN_THE_WAY: usize = 2;
/// One in this many of the other tries lets a whole net choose its ways first (chosen: a third of them).
const NET_FIRST: usize = 3;
/// A run is over with the first sweep, as many tries as connections may move, that brings less than this part of what the
/// board's copper costs. (Chosen: what is left then is less than what chance makes of a board, whose cost changes by 1 to 3%
/// with the order its connections are taken in. Measured: docs/ROUTER_NOTES.md, "What ends a run".)
const LEAST_OF_A_SWEEP: f64 = 1e-3;

/// Random numbers that a seed and a number fix (SplitMix64: Steele, Lea and Flood, 2014).
pub struct Rng(u64);
fn mix(mut x: u64) -> u64 {
    x = (x ^ (x >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94D049BB133111EB);
    x ^ (x >> 31)
}
impl Rng {
    fn new(seed: u64, number: u64) -> Rng { Rng(mix(mix(seed) ^ number)) }
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E3779B97F4A7C15);
        mix(self.0)
    }
    pub fn below(&mut self, n: usize) -> usize { (self.next() % n as u64) as usize }
    fn one_in(&mut self, n: usize) -> bool { self.below(n) == 0 }
    fn one_of<T: Copy>(&mut self, all: &[T]) -> Option<T> { if all.is_empty() { None } else { Some(all[self.below(all.len())]) } }
    /// From 0 to 1.
    fn part(&mut self) -> f64 { (self.next() >> 11) as f64 / (1u64 << 53) as f64 }
}
fn between(a: P, b: P, t: f64) -> P { (a.0 + t * (b.0 - a.0), a.1 + t * (b.1 - a.1)) }

/// What `improve` did and what the board then is: tries made, whether the last one stays, whether the run is over by its own
/// measure, what the board costs, the mm of wire and the vias of it, the mm of wire below full width, the connections still
/// wanted.
#[derive(serde::Serialize)]
pub struct Progress { pub made: u64, pub kept: bool, pub over: bool, pub cost: f64, pub mm: f64, pub vias: usize, pub thin: f64, pub wanted: usize }

/// What a run of tries remembers from one to the next.
#[derive(Default)]
pub struct Run {
    /// what the board cost when the sweep began
    began: f64,
    /// how much of the last negotiation's work the other tries have not matched yet
    owed: u64,
    /// has a negotiation been made in vain on the board that stands
    asked: bool,
}

impl Weave {
    /// The one move, up to `most` times, or until a try stays or the run is over by its own measure (whoever goes on all the
    /// same gets the same tries); `first`: the number of the first try (0: a run begins).
    pub fn improve(&mut self, slack: f64, seed: u64, first: u64, most: u64) -> Progress {
        self.firm();
        let was = (self.rips, self.rounds);     // (the first filling's counts: the move's pushes are none of them)
        self.tight = true;
        let cost = self.cost();
        if first == 0 { self.run = Run { began: cost, ..Run::default() } }
        let sweep = self.movable().len().max(1) as u64;
        let (mut made, mut kept, mut over) = (0, false, false);
        while made < most && !kept && !over {
            let rng = &mut Rng::new(seed, first + made);
            let wanted = self.wanted();
            let done = self.work[1];
            // (after every negotiation the other tries look at as many states as it did, and then the next is made on the board
            // they leave: which of the two kinds a board needs is not known, so in the long run each gets half of the states.
            // The first comes before anything is owed, and one of them has no bound but those of `settle`)
            if !wanted.is_empty() && self.run.owed == 0 {
                kept = self.negotiated(&wanted, slack, cost, rng);
                self.run.owed = self.work[1] - done;
                self.run.asked = true;
            } else {
                kept = self.attempt(wanted, slack, cost, rng);
                self.run.owed = self.run.owed.saturating_sub(self.work[1] - done);
            }
            self.run.asked &= !kept;
            made += 1;
            if (first + made) % sweep == 0 {
                let now = self.cost();
                let copper = now - OPEN_COST * self.missing().len() as f64;
                over = self.run.began - now < LEAST_OF_A_SWEEP * copper && (self.run.asked || self.wanted().is_empty());
                self.run.began = now;
            }
        }
        self.tight = false;
        (self.rips, self.rounds) = was;
        let (_, mm, vias) = self.energy();
        Progress { made, kept, over, cost: self.cost(), mm, vias, thin: self.thin(), wanted: self.missing().len() }
    }
    /// The connections still wanted that may move.
    fn wanted(&self) -> Vec<i32> { self.missing().into_iter().filter(|c| self.in_net[*c as usize].is_some()).collect() }

    /// What the board costs.
    pub fn cost(&mut self) -> f64 { self.energy().0 + OPEN_COST * self.missing().len() as f64 + THIN_COST * self.thin() }
    /// mm of wire below its net's full width.
    fn thin(&mut self) -> f64 {
        let lines = self.lines();
        self.movable().into_iter().filter(|c| self.b.widths[*c as usize] < self.net_of(*c).unwrap().widths[0])
            .flat_map(|c| self.straights(&lines, c)).fold(0.0, |mm, (p, q)| mm + dist(p, q))
    }
    /// The straight pieces a connection is drawn as (none: it is out).
    fn straights<'a>(&'a self, lines: &'a [Lines], c: i32) -> impl Iterator<Item = (P, P)> + 'a {
        self.b.wires[c as usize].iter().flat_map(|(li, wid)| lines[*li][*wid as usize].as_ref().unwrap().windows(2).map(|p| (p[0], p[1])))
    }

    /// The prices a try is made with: nothing gives way, and what was charged before is forgotten. (The gaps found too narrow
    /// stay known.)
    fn firm(&mut self) {
        for l in &mut self.b.layers { l.present = PRESENT_MAX; l.history.clear(); l.blocked.clear(); l.rips.clear() }
        self.dear.clear();
    }
    /// A try at all that is wanted: the negotiation from the board that stands, with its prices at their start. Each goes in at
    /// any price, and who made way for it the same, until nobody has to. What is not legal then comes out again, and what is
    /// out is tried once more where nothing gives way: one that has no way does not cost the others theirs. (The first filling
    /// gives a connection up when every way for it costs more than `COST_MAX`: on a tight board that is when its prices are
    /// worn, room or not.)
    fn negotiated(&mut self, wanted: &[i32], slack: f64, before: f64, rng: &mut Rng) -> bool {
        let keep = self.b.clone();
        self.work[2] += 1;
        let fixed: Vec<i32> = (0..self.conns.len() as i32).filter(|c| self.in_net[*c as usize].is_none() && self.is_in(*c)).collect();
        for c in wanted { self.b.widths[*c as usize] = *self.net_of(*c).unwrap().widths.last().unwrap() }
        (self.rips, self.rounds) = (0, 0);
        self.fill(slack, &mut |w, c| w.aim(c, rng));
        self.firm();
        // (who came out together with another may have a way now that the other is gone)
        for c in self.wanted() { self.seat(c, slack, true, rng) }
        // (a wire that may not move may make way here as in the first filling, but then it is in again: no later try puts it back)
        let stays = fixed.iter().all(|c| self.is_in(*c)) && self.cost() < before - LEAST_GAIN && self.legal(slack);
        if !stays { self.b = keep }
        stays
    }

    /// One try. True: the board costs less than `before` now. False: it is as it was, but for the gaps now known to be full.
    fn attempt(&mut self, wanted: Vec<i32>, slack: f64, before: f64, rng: &mut Rng) -> bool {
        let Some((at, mut open)) = self.place_to_try(&wanted, rng) else { return false };
        let size = rng.one_of(&SIZES).unwrap();
        let near = self.nearest(at);
        let mut who = if open.is_empty() || near.is_empty() || !rng.one_in(IN_THE_WAY) { vec![] } else { self.in_the_way(open[0]) };
        who.retain(|c| self.in_net[*c as usize].is_some());
        who.truncate(MOST_IN_THE_WAY);
        for c in &near { if who.len() < size && !who.contains(c) { who.push(*c) } }
        if near.is_empty() { open = wanted }                // (an empty board: all of it)
        let mut keep = self.b.clone();
        self.work[2] += 1;
        let mut net = vec![];
        if open.is_empty() && rng.one_in(NET_FIRST) {
            net = self.net_of(near[0]).unwrap().conns.clone();
            let Some(pushed) = self.net_first(&net, rng) else { self.b = keep; return false };
            who = pushed;
        }
        for c in &who { self.take_out(*c, false) }
        // (and what ended on a via of theirs)
        let mut hung = near;
        hung.retain(|c| !self.is_in(*c) && !who.contains(c) && !net.contains(c));
        hung.sort_unstable();
        who.extend(hung);
        who.extend(open);
        for i in (1..who.len()).rev() { who.swap(i, rng.below(i + 1)) }
        for c in &who { self.seat(*c, slack, false, rng) }
        if !self.legal(slack) {
            // there is room for each by the rules and not as drawn: the gaps where the drawing falls short are full, and stay
            // known; then the same again, and each one stays only if the board as drawn is legal with it.
            // TEMPORARY: not a gap that is too full on the board from before the try. That board is legal as drawn, so there
            // the count is wrong: it takes a wire that ends on the copper the gap begins at for one that passes. When a wire's
            // end is tied to its copper and no longer to one side of it (docs/ROUTER_NOTES.md), the question goes.
            for (li, u, v) in self.too_narrow(slack) {
                let l = &mut keep.layers[li];
                if l.cut_short(u, v, &l.cut_ws(u, v)) <= ROOM_EPS { l.cut(u, v) }
            }
            self.b = keep.clone();
            self.work[2] += 1;
            for c in who.iter().chain(&net) { self.take_out(*c, false) }
            for c in net.iter().chain(&who) { self.seat(*c, slack, true, rng) }
        }
        let stays = self.cost() < before - LEAST_GAIN && self.legal(slack);
        if !stays { self.b = keep }
        stays
    }

    /// Where the next try is made, and which of the connections still wanted go in there: between two ends of one of them,
    /// or on some wire (and then none of them). None: there is nothing there to pick.
    fn place_to_try(&mut self, wanted: &[i32], rng: &mut Rng) -> Option<(P, Vec<i32>)> {
        let there: Vec<i32> = self.movable().into_iter().filter(|c| self.is_in(*c)).collect();
        let t = rng.part();
        if there.is_empty() || !wanted.is_empty() && rng.one_in(AT_WANTED) {
            let mut open: Vec<i32> = vec![];
            for _ in 0..WANTED_AT_ONCE { let c = rng.one_of(wanted)?; if !open.contains(&c) { open.push(c) } }
            self.aim(open[0], rng);
            let c = &self.conns[open[0] as usize];
            let middle = |(li, k): (usize, u32)| {
                let q = &self.b.layers[li].obs[k as usize].poly;
                let s = q.iter().fold((0.0, 0.0), |s, p| (s.0 + p.0, s.1 + p.1));
                (s.0 / q.len() as f64, s.1 / q.len() as f64)
            };
            let (a, b) = (rng.one_of(&c.src)?, rng.one_of(&c.dst)?);
            return Some((between(middle(a), middle(b), t), open));
        }
        let lines = self.lines();
        let drawn: Vec<(P, P)> = self.straights(&lines, rng.one_of(&there)?).collect();
        let (a, b) = rng.one_of(&drawn)?;
        Some((between(a, b, t), vec![]))
    }
    /// The connections that may move and are in, the nearest to a point first.
    fn nearest(&mut self, at: P) -> Vec<i32> {
        let lines = self.lines();
        let mut near: Vec<(f64, i32)> = self.movable().into_iter().filter(|c| self.is_in(*c))
            .map(|c| (self.straights(&lines, c).fold(f64::INFINITY, |m, (p, q)| min(m, point_segment(at, p, q))), c)).collect();
        near.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)));
        near.into_iter().map(|n| n.1).collect()
    }
    /// A net's connections taken out and put in the cheapest ways there are, over what stands there: who has to make way.
    /// None: one that may not move would have to.
    fn net_first(&mut self, net: &[i32], rng: &mut Rng) -> Option<Vec<i32>> {
        for c in net { self.take_out(*c, false) }
        for l in &mut self.b.layers { l.present = PRESENT; l.rips.clear() }
        let mut all: Vec<i32> = vec![];
        for c in net { if self.aim(*c, rng) { all.extend(self.place(*c, true)) } }
        for (li, over) in self.over().iter().enumerate() { for (place, _) in over { all.extend(self.takers(li, *place)) } }
        for l in &mut self.b.layers { l.present = PRESENT_MAX; l.rips.clear() }
        let mut who: Vec<i32> = vec![];
        for c in all { if !who.contains(&c) && !net.contains(&c) { who.push(c) } }
        who.iter().all(|c| self.in_net[*c as usize].is_some()).then_some(who)
    }
    /// A connection that is out put in where nothing gives way, as wide as it goes in at all. drawn: it stays only if the
    /// board as drawn is legal with it, not only by the rules of room.
    fn seat(&mut self, c: i32, slack: f64, drawn: bool, rng: &mut Rng) {
        if self.is_in(c) || !self.aim(c, rng) { return }
        let widths = self.net_of(c).unwrap().widths.clone();
        for width in &widths {
            self.b.widths[c as usize] = *width;
            self.place(c, false);
            if !self.is_in(c) { continue }
            let fits = if drawn { self.legal(slack) } else { self.over().iter().all(|o| o.is_empty()) };
            if fits { return }
            self.take_out(c, false);
        }
        self.b.widths[c as usize] = widths[0];
    }
    /// The gaps between copper that stands at which the board as drawn falls short, where the rules of room find none too
    /// full: (layer, the cut).
    fn too_narrow(&mut self, slack: f64) -> Vec<(usize, u32, Far)> {
        if self.over().iter().any(|o| !o.is_empty()) { return vec![] }
        let mut out = vec![];
        for (li, short) in self.bad(slack).into_iter().enumerate() {
            let mut ats: Vec<P> = vec![];
            for b in short { if !ats.contains(&b.1) { ats.push(b.1) } }
            for (u, v) in ats.into_iter().flat_map(|at| self.cuts(li, at)).collect::<Vec<_>>() {
                if self.b.layers[li].fixed(&if let Far::Point(v) = v { [u, v] } else { [u; 2] }) { out.push((li, u, v)) }
            }
        }
        out
    }
}

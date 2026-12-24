//! The tries: which parts come off the board, how they go back, and whether the board then stays so.
//!
//! There are three scales, for each is the best on some board and useless on another, and which it will be nobody knows before: a few
//! parts one by one; many parts as one body; a whole neighbourhood that comes off, goes back and settles by tries of its own
//! before it is judged. Each gets the same work.
use super::board::{Board, Place, State, TURNS};
use super::price::Look;
use super::rect::{high, long, wide};
use super::seat::seat;
use super::{Chance, LEAST, OFF_COST};
use crate::num::P;

/// Parts that come off one by one at a time, at most (chosen: a part and what stands round it).
const FEW: usize = 6;
/// A part or a body that takes the place it wishes for may push out this many others at most (chosen: twice FEW).
const PUSHED: usize = 2 * FEW;
/// Tries a part inside a neighbourhood before it is judged (chosen: enough that tries of a few parts bring little more).
const SETTLE: usize = 10;
/// One of so many of them moves a body (chosen).
const BODY_INSIDE: usize = 3;
/// A net leads from one of its parts to another the rarer the more pads it has: always up to so many, then in proportion (chosen: a
/// ground net says nothing about who belongs together).
const TELLING: f64 = 4.0;
/// Steps along nets for every part that is looked for (chosen: many lead back to a part already found).
const STEPS: usize = 4;
/// How far chance may stretch or shrink a distance, or a size, before they are put in order: neighbours are not always the same ones.
const BLUR: (f64, f64) = (0.7, 1.3);
const BLUR_OF_SIZE: (f64, f64) = (0.5, 1.5);

#[derive(Clone, Copy, PartialEq)]
enum Scale { Few, Body, Neighbourhood }
const SCALES: [Scale; 3] = [Scale::Few, Scale::Body, Scale::Neighbourhood];

pub struct Tries {
    pub board: Board,
    pub look: Look,
    /// mm; 0: only what costs less stands
    pub temperature: f64,
    /// how many were made
    pub made: u64,
    /// which parts come off and which go first; where they go back and what stands
    pick: Chance,
    bath: Chance,
    /// the work each scale has had
    spent: [u64; SCALES.len()],
    /// parts that hold still: those outside a neighbourhood that settles
    still: Vec<bool>,
}

fn blurred(by: (f64, f64), chance: &mut Chance) -> f64 { by.0 + (by.1 - by.0) * chance.part() }
fn in_order(mut all: Vec<(f64, usize)>) -> impl Iterator<Item = usize> {
    all.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)));
    all.into_iter().map(|x| x.1)
}

impl Tries {
    pub fn new(board: Board, seed: u64) -> Tries {
        let still = vec![false; board.problem.parts.len()];
        Tries { board, look: Look::default(), temperature: 0.0, made: 0, pick: Chance::new(seed, 0), bath: Chance::new(seed, 1), spent: [0; SCALES.len()], still }
    }

    /// One try, of the scale that has had the least work so far.
    pub fn next(&mut self) {
        let free = self.board.free.clone();
        let (k, before) = ((0..SCALES.len()).min_by_key(|k| self.spent[*k]).unwrap(), self.look.work);
        match SCALES[k] {
            Scale::Neighbourhood if free.len() > 2 => self.neighbourhood(&free),
            scale => self.attempt(&free, scale == Scale::Body),
        }
        self.spent[k] += (self.look.work - before).max(1);
    }
    /// All of these come off and go back one by one, the large ones first as a rule (nothing is in their way yet).
    pub fn refill(&mut self, parts: &[usize]) {
        for i in parts { self.board.take_off(*i) }
        let sized = parts.iter().map(|i| (-self.size(*i) * blurred(BLUR_OF_SIZE, &mut self.pick), *i)).collect();
        for i in in_order(sized) { self.back(i) }
    }
    /// Every part to the legal place nearest to where it stands, the large ones first, turned as it is as long as that has a place.
    pub fn onto_places(&mut self, parts: &[usize]) {
        for i in parts { self.board.take_off(*i) }
        for i in in_order(parts.iter().map(|i| (-self.size(*i), *i)).collect()) {
            let was = self.board.now.at[i];
            let turns = std::iter::once(was.turn).chain(TURNS.into_iter().filter(|t| *t != was.turn));
            let place = turns.filter_map(|turn| Some(Place { at: self.board.legal(i, turn, |_| true)?.nearest(was.at, self.board.problem.grid)?.1, turn })).next();
            if let Some(place) = place { self.board.put(i, place) }
        }
    }
    fn size(&self, i: usize) -> f64 { let b = self.board.turn(i, self.board.now.at[i].turn).courtyard; wide(b) * high(b) }

    /// A part goes back where it finds a seat; without one it stays off.
    fn back(&mut self, i: usize) {
        let legal = TURNS.map(|turn| self.board.legal(i, turn, |_| true));
        if let Some(place) = seat(&self.board, &self.board.pieces[i], &legal, self.temperature, &mut self.look, &mut self.bath) { self.board.put(i, place) }
    }
    /// One try among `set`: with a few parts, or with several as one body.
    fn attempt(&mut self, set: &[usize], body: bool) {
        let (was, old) = (self.board.now.clone(), self.board.number());
        let done = if body && set.len() > 1 { self.bodily(set) } else { self.few(set) };
        self.judge(done, old, &was);
        self.made += 1;
    }
    /// The board stays as it is if it costs less than it did, or, warm, by chance (Metropolis); else it is as it was. A part alone that
    /// chance has put back stays: its place was drawn as a heat bath draws it, whatever it cost before.
    fn judge(&mut self, done: Option<Drawn>, old: f64, was: &State) {
        let rise = self.board.number() - old;
        let stays = match done {
            None => false,
            _ if rise < -LEAST => true,
            _ if self.temperature == 0.0 => false,
            Some(Drawn::Alone) if rise < OFF_COST / 2.0 => true,
            _ => self.bath.part() < (-rise / self.temperature).exp(),
        };
        if !stays { self.board.now.clone_from(was) }
    }

    fn few(&mut self, set: &[usize]) -> Option<Drawn> {
        let first = set[self.pick.below(set.len())];
        // (of seven tries two are with neighbours, two along nets, two of a part that wishes for a place, one with a part alone: chosen)
        let kind = if set.len() == 1 { 6 } else { self.pick.below(7) };
        if kind == 4 || kind == 5 { return self.wished(first, set) }
        let n = (1 + self.pick.below(FEW)).max(2).min(set.len());
        let mut parts = match kind { 0 | 1 => self.neighbours(first, set, n), 2 | 3 => self.along_nets(first, n), _ => vec![first] };
        for i in &parts { self.board.take_off(*i) }
        self.pick.shuffle(&mut parts);
        let how = if parts.len() == 1 && kind == 6 { Drawn::Alone } else { Drawn::Together };
        for i in parts { self.back(i) }
        Some(how)
    }
    /// A part takes the place it would have if nothing that may move were there; whoever is in its way finds another.
    fn wished(&mut self, i: usize, set: &[usize]) -> Option<Drawn> {
        self.board.take_off(i);
        let legal = TURNS.map(|turn| self.board.legal(i, turn, |j| self.still[j]));
        let place = seat(&self.board, &self.board.pieces[i], &legal, self.temperature, &mut self.look, &mut self.bath)?;
        self.push_out(&[(i, place)], set)
    }
    /// Several parts move as one body: to the best place that is free, or to the one it wishes for.
    fn bodily(&mut self, set: &[usize]) -> Option<Drawn> {
        let first = set[self.pick.below(set.len())];
        let wishes = self.pick.one_in(2);
        let n = self.pick.octave(2, set.len());
        let mut parts = if self.pick.one_in(2) { self.neighbours(first, set, n) } else { self.along_nets(first, n) };
        parts.retain(|i| !self.board.now.off[*i]);
        if parts.len() < 2 { return None }
        for i in &parts { self.board.take_off(*i) }
        let body = self.board.body(parts, |j| !wishes || self.still[j])?;
        let to = seat(&self.board, &body.piece, &body.legal, self.temperature, &mut self.look, &mut self.bath)?;
        let places = body.places(&self.board, to);
        self.push_out(&places, if wishes { set } else { &[] })
    }
    /// These parts go to these places; those of `set` that stand there come off and go back one by one.
    fn push_out(&mut self, places: &[(usize, Place)], set: &[usize]) -> Option<Drawn> {
        let mut out: Vec<usize> = set.iter().copied().filter(|j| !self.board.now.off[*j] && places.iter().any(|(i, p)| self.board.overlap(*i, *p, *j))).collect();
        if out.len() > PUSHED { return None }
        for j in &out { self.board.take_off(*j) }
        for (i, p) in places { self.board.put(*i, *p) }
        self.pick.shuffle(&mut out);
        for j in out { self.back(j) }
        Some(Drawn::Together)
    }
    /// A neighbourhood comes off, goes back and settles by tries of its own; only then the board is judged.
    fn neighbourhood(&mut self, free: &[usize]) {
        let (was, old) = (self.board.now.clone(), self.board.number());
        let (first, n) = (free[self.pick.below(free.len())], self.pick.octave(FEW.min(free.len()), free.len()));
        let set = self.neighbours(first, free, n);
        self.refill(&set);
        self.still = (0..self.still.len()).map(|i| !set.contains(&i)).collect();
        for k in 0..SETTLE * set.len() { self.attempt(&set, k % BODY_INSIDE == BODY_INSIDE - 1) }
        self.still.fill(false);
        self.judge(Some(Drawn::Together), old, &was);
    }

    /// n parts of `set`: the first and those nearest to it, give or take.
    fn neighbours(&mut self, first: usize, set: &[usize], n: usize) -> Vec<usize> {
        let far = |a: P, b: P| long((a.0 - b.0, a.1 - b.1));
        let from = self.board.middle(first);
        let others = set.iter().copied().filter(|j| *j != first).map(|j| (far(self.board.middle(j), from) * blurred(BLUR, &mut self.pick), j)).collect();
        std::iter::once(first).chain(in_order(others).take(n - 1)).collect()
    }
    /// Up to n parts: the first and those its nets, and theirs, lead to.
    fn along_nets(&mut self, first: usize, n: usize) -> Vec<usize> {
        let mut found = vec![first];
        for _ in 0..STEPS * n {
            if found.len() >= n { break }
            let nets = &self.board.pieces[found[self.pick.below(found.len())]].nets;
            if nets.is_empty() { continue }
            let pins = &self.board.pins[nets[self.pick.below(nets.len())].0];
            if self.pick.part() > TELLING / pins.len() as f64 { continue }
            let j = pins[self.pick.below(pins.len())].0;
            if !self.board.problem.parts[j].fixed && !self.still[j] && !found.contains(&j) { found.push(j) }
        }
        found
    }
}
/// How the parts of a try went back: one alone, its place drawn from its heat bath; or several, whose places hang on each other.
enum Drawn { Alone, Together }

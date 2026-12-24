//! A placement and what it costs, kept up to date as parts come off the board and go back.
use super::lines::{Line, Lines, STANDS};
use super::places::Ground;
use super::problem::{Problem, Turn};
use super::rect::{NOTHING, Rect, around, gap, half_round, high, long, meet, moved, wide};
use super::tree::Tree;
use super::{LEAST, OFF_COST};
use crate::num::P;

/// Where a part stands: its place, and how many quarter turns it is turned.
#[derive(Clone, Copy, Debug)]
pub struct Place { pub at: P, pub turn: usize }
/// One of these for each turn a part may take.
pub type ByTurn<T> = [Option<T>; 4];
pub const TURNS: [usize; 4] = [0, 1, 2, 3];

/// What goes back onto the board as one, seen from its own place: a part, or several that keep their places to each other.
#[derive(Default)]
pub struct Piece {
    pub pads: ByTurn<Vec<P>>,
    /// its nets, each with which of its pads are on it
    pub nets: Vec<(usize, Vec<usize>)>,
    /// the groups it is of, each with the box of what it brings to it
    pub groups: Vec<(usize, ByTurn<Rect>)>,
    /// the parts it is to stand apart from, how far, and the box that is measured from
    pub apart: Vec<(usize, f64, ByTurn<Rect>)>,
}

/// All that changes when a part comes off or goes back.
pub struct State {
    pub at: Vec<Place>,
    pub off: Vec<bool>,
    /// the airwires of all nets, each net's in its own stretch (`Board::first`)
    lines: Lines,
    /// what each net's and spring's wires cost
    costs: Vec<f64>,
    pub wires: f64,
    pub crossings: i64,
}
impl Clone for State {
    fn clone(&self) -> State { State { at: self.at.clone(), off: self.off.clone(), lines: self.lines.clone(), costs: self.costs.clone(), ..*self } }
    fn clone_from(&mut self, o: &State) {
        self.at.clone_from(&o.at);
        self.off.clone_from(&o.off);
        self.lines.copy_from(&o.lines);
        self.costs.clone_from(&o.costs);
        (self.wires, self.crossings) = (o.wires, o.crossings);
    }
}

pub struct Board {
    pub problem: Problem,
    /// the parts that may move
    pub free: Vec<usize>,
    /// every part as a piece
    pub pieces: Vec<Piece>,
    /// the pads (part, pad) of every net, and after the nets of every spring
    pub pins: Vec<Vec<(usize, usize)>>,
    /// what a mm of each costs; whether its wires can cross others (a net's do, a spring's do not)
    pub weights: Vec<f64>,
    /// where each one's airwires begin in `State::lines`
    first: Vec<usize>,
    pub now: State,
    tree: Tree,
}

impl Board {
    /// The placement the problem comes with, as it is.
    pub fn new(problem: Problem) -> Board {
        let n = problem.parts.len();
        let mut pieces: Vec<Piece> = problem.parts.iter().map(|p| Piece { pads: p.turns.each_ref().map(|t| t.as_ref().map(|t| t.pads.clone())), ..Piece::default() }).collect();
        let mut pins = vec![Vec::new(); problem.nets.len()];
        for (i, p) in problem.parts.iter().enumerate() {
            for (k, e) in p.nets.iter().enumerate().filter(|(_, e)| **e >= 0) { join(&mut pins, &mut pieces, *e as usize, (i, k)) }
        }
        for s in &problem.springs {
            pins.push(Vec::new());
            for pin in [(s.0, s.1), (s.2, s.3)] { let e = pins.len() - 1; join(&mut pins, &mut pieces, e, pin) }
        }
        let courtyard = |i: usize| problem.parts[i].turns.each_ref().map(|t| t.as_ref().map(|t| t.courtyard));
        for (g, group) in problem.groups.iter().enumerate() { for i in &group.parts { pieces[*i].groups.push((g, courtyard(*i))) } }
        for a in &problem.apart {
            pieces[a.0].apart.push((a.1, a.2, courtyard(a.0)));
            pieces[a.1].apart.push((a.0, a.2, courtyard(a.1)));
        }
        let first: Vec<usize> = std::iter::once(0).chain(pins.iter().scan(0, |at, p| { *at += p.len().saturating_sub(1); Some(*at) })).collect();
        let now = State { at: problem.parts.iter().map(|p| Place { at: p.at, turn: p.turn }).collect(), off: vec![false; n],
            lines: Lines::none(first[pins.len()]), costs: vec![0.0; pins.len()], wires: 0.0, crossings: 0 };
        let weights = problem.nets.iter().copied().chain(problem.springs.iter().map(|s| s.4)).collect();
        let mut b = Board { free: (0..n).filter(|i| !problem.parts[*i].fixed).collect(), problem, pieces, pins, weights, first, now, tree: Tree::default() };
        for e in 0..b.pins.len() { b.draw(e) }
        b
    }
    /// Is this a net, whose airwires may cross others (or a spring, whose wire does not count for that)?
    pub fn crosses(&self, e: usize) -> bool { e < self.problem.nets.len() }

    /// What the placement costs.
    pub fn number(&self) -> f64 { self.of_what_is_on() + OFF_COST * (0..self.now.off.len()).filter(|i| self.now.off[*i]).map(|i| 1.0 + self.size(i)).sum::<f64>() }
    /// mm²: a part's courtyard.
    pub fn size(&self, i: usize) -> f64 { let b = self.turn(i, self.now.at[i].turn).courtyard; wide(b) * high(b) }
    /// The same without what the parts off the board cost.
    pub fn of_what_is_on(&self) -> f64 { self.now.wires + self.problem.crossing * self.now.crossings as f64 + self.rules() }
    /// What it costs by the rules for groups and distances.
    pub fn rules(&self) -> f64 {
        let (p, mut cost) = (&self.problem, 0.0);
        if p.group_weight > 0.0 { cost += p.group_weight * (0..p.groups.len()).map(|g| half_round(self.group(g))).sum::<f64>() }
        if p.apart_weight > 0.0 {
            cost += p.apart_weight * p.apart.iter().filter(|a| !self.now.off[a.0] && !self.now.off[a.1])
                .map(|a| (a.2 - gap(self.courtyard(a.0), self.courtyard(a.1))).max(0.0)).sum::<f64>()
        }
        cost
    }
    pub fn turn(&self, i: usize, turn: usize) -> &Turn { self.problem.parts[i].turns[turn].as_ref().unwrap() }
    /// A part's courtyard where it stands.
    pub fn courtyard(&self, i: usize) -> Rect { let p = self.now.at[i]; moved(self.turn(i, p.turn).courtyard, p.at) }
    pub fn middle(&self, i: usize) -> P { let b = self.courtyard(i); ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0) }
    /// The box round what is on the board of a group.
    pub fn group(&self, g: usize) -> Rect {
        let g = &self.problem.groups[g];
        let pads = g.pads.iter().fold(NOTHING, |b, q| around(b, [q.0, q.1, q.0, q.1]));
        g.parts.iter().filter(|i| !self.now.off[**i]).fold(pads, |b, i| around(b, self.courtyard(*i)))
    }
    pub fn pad(&self, (i, k): (usize, usize)) -> P { let (p, d) = (self.now.at[i], self.turn(i, self.now.at[i].turn).pads[k]); (p.at.0 + d.0, p.at.1 + d.1) }
    /// The pads of a net that are on the board, those of the part `but` left out.
    pub fn points(&self, e: usize, but: Option<usize>) -> (Vec<f64>, Vec<f64>) {
        self.pins[e].iter().filter(|q| Some(q.0) != but && !self.now.off[q.0]).map(|q| self.pad(*q)).unzip()
    }
    /// The airwires that are there of all nets but these.
    pub fn others<'a>(&'a self, but: &'a [(usize, Vec<usize>)]) -> impl Iterator<Item = Line> + 'a {
        let of = |e: usize| self.first[e]..self.first[e + 1];
        (0..self.problem.nets.len()).filter(|e| !but.iter().any(|b| b.0 == *e)).flat_map(of).filter(|i| self.now.lines.there(*i)).map(|i| self.now.lines.get(i))
    }
    /// A net's least tree anew: what it costs and what it crosses follow.
    fn draw(&mut self, e: usize) {
        let (x, y) = self.points(e, None);
        self.tree.grow(&x, &y);
        let new: Vec<Line> = self.tree.edges().map(|(u, v)| [x[u], y[u], x[v], y[v]]).collect();
        let cost = self.weights[e] * new.iter().map(|l| long((l[0] - l[2], l[1] - l[3]))).sum::<f64>();
        self.now.wires += cost - std::mem::replace(&mut self.now.costs[e], cost);
        if !self.crosses(e) { return }
        let (from, to) = (self.first[e], self.first[e + 1]);
        let old: Vec<Line> = (from..to).filter(|i| self.now.lines.there(*i)).map(|i| self.now.lines.get(i)).collect();
        for i in from..to { self.now.lines.unset(i) }
        for l in old { self.now.crossings -= self.now.lines.crossed(l, STANDS, 0.0) as i64 }
        for l in &new { self.now.crossings += self.now.lines.crossed(*l, STANDS, 0.0) as i64 }
        for (i, l) in new.into_iter().enumerate() { self.now.lines.set(from + i, l) }
    }
    fn draw_nets_of(&mut self, i: usize) { for k in 0..self.pieces[i].nets.len() { self.draw(self.pieces[i].nets[k].0) } }
    pub fn take_off(&mut self, i: usize) {
        if std::mem::replace(&mut self.now.off[i], true) { return }
        self.draw_nets_of(i)
    }
    pub fn put(&mut self, i: usize, at: Place) {
        self.now.at[i] = at;
        self.now.off[i] = false;
        self.draw_nets_of(i)
    }

    /// Where a part may stand in a turn, among those of the others that `count` (its own places as given, less what they keep).
    pub fn legal(&self, i: usize, turn: usize, count: impl Fn(usize) -> bool) -> Option<Ground<'_>> { self.ground(&[(i, turn, (0, 0))], count) }
    /// The same for several parts that move as one, each in its turn and so many steps from the place of them all.
    pub fn ground(&self, parts: &[(usize, usize, (i64, i64))], count: impl Fn(usize) -> bool) -> Option<Ground<'_>> {
        let own: Option<Vec<_>> = parts.iter().map(|(i, turn, d)| Some((self.problem.parts[*i].turns[*turn].as_ref()?.places.as_ref()?, *d))).collect();
        let mut ground = Ground::of(own?);
        for j in self.free.iter().copied().filter(|j| !self.now.off[*j] && count(*j) && !parts.iter().any(|p| p.0 == *j)) {
            let other = self.now.at[j];
            for (k, (i, turn, _)) in parts.iter().enumerate() {
                for (mine, theirs) in self.turn(*i, *turn).keeps.iter().zip(&self.turn(j, other.turn).keeps) {
                    for a in mine { for b in theirs {
                        let b = moved(*b, other.at);
                        ground.bar(k, [b[0] - a[2], b[1] - a[3], b[2] - a[0], b[3] - a[1]], self.problem.grid)
                    } }
                }
            }
        }
        Some(ground)
    }
    /// Would part i at this place overlap part j where that stands?
    pub fn overlap(&self, i: usize, place: Place, j: usize) -> bool {
        let other = self.now.at[j];
        self.turn(i, place.turn).keeps.iter().zip(&self.turn(j, other.turn).keeps)
            .any(|(mine, theirs)| mine.iter().any(|a| theirs.iter().any(|b| meet(moved(*a, place.at), moved(*b, other.at), LEAST))))
    }
}

fn join(pins: &mut [Vec<(usize, usize)>], pieces: &mut [Piece], e: usize, (i, k): (usize, usize)) {
    pins[e].push((i, k));
    match pieces[i].nets.iter_mut().find(|n| n.0 == e) { Some(n) => n.1.push(k), None => pieces[i].nets.push((e, vec![k])) }
}

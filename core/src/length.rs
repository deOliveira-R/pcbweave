//! How long a way is while the search is still finding it, measured in one of two ways. Both answer the same questions,
//! so the search (`search.rs`) is written once.
//!
//! `Middles` goes through the middle of every slot the way crosses. Where the board is open the mesh's sides are long and
//! their middles far from where a wire would lie, so it counts too much there. The negotiation measures so, as its Python
//! twin does (`_search` in topo/sketch.py).
//!
//! `Tight` is the way's line pulled tight round the corners it has passed, as the drawing will pull it (the funnel
//! algorithm, one side at a time). It leaves out the room the other wires take at those corners.
use crate::num::{P, dist, foot, turn};
use std::rc::Rc;

pub trait Length: Clone {
    /// A better way to a state is written over the one before, and what went on from that one then goes on from this one
    /// (as in the Python twin's tables). Else both stay, each with the line it was measured by.
    const OVER: bool;
    /// A way that stands at a point: where it starts, or a via.
    fn at(p: P) -> Self;
    /// The way goes on out of a triangle through its side u -> v. `next`: that is the side after the one it came in by, so
    /// the two share u; else they share v. `middle`: the middle of its slot there.
    fn through(&self, u: P, v: P, next: bool, middle: P) -> Self;
    /// The way goes on to a point and stands there.
    fn to(&self, p: P) -> Self;
    /// What a way that costs `d` with this line costs with the line `next`.
    fn cost(&self, d: f64, next: &Self) -> f64;
    /// Is a way of cost `mine` with this line at least as good as one of cost `theirs` with the line `o` to the same side?
    fn as_good(&self, mine: f64, o: &Self, theirs: f64) -> bool;
    /// The two ends of the side it crossed last (twice the point where it stands): it goes on from between them.
    fn ends(&self) -> (P, P);
}

#[derive(Clone)]
pub struct Middles(P);
impl Length for Middles {
    const OVER: bool = true;
    fn at(p: P) -> Self { Middles(p) }
    fn through(&self, _: P, _: P, _: bool, middle: P) -> Self { Middles(middle) }
    fn to(&self, p: P) -> Self { Middles(p) }
    fn cost(&self, d: f64, next: &Self) -> f64 { d + dist(next.0, self.0) }
    fn as_good(&self, mine: f64, _: &Self, theirs: f64) -> bool { mine <= theirs }
    fn ends(&self) -> (P, P) { (self.0, self.0) }
}

/// From the start of the way to `apex` its line is settled, `g` mm of it. From there it may still end anywhere between two
/// chains of corners, which lead to the two ends of the side it crossed last (left and right as one goes out). No chain:
/// it stands at `apex`. `len`: mm to the nearest point of that side; `far`: mm to its two ends.
struct Funnel { g: f64, apex: P, left: Vec<P>, right: Vec<P>, len: f64, far: [f64; 2] }
#[derive(Clone)]
pub struct Tight(Rc<Funnel>);

impl Funnel {
    fn along(&self, chain: &[P]) -> f64 {
        let (mut at, mut mm) = (self.apex, self.g);
        for p in chain { mm += dist(at, *p); at = *p }
        mm
    }
    /// The chains of this funnel with one end of the side moved to `p`: that chain is pulled tight again, and the corners of
    /// the other one that it then runs round are settled.
    fn swung(&self, right: bool, p: P) -> Funnel {
        let mut f = Funnel { g: self.g, apex: self.apex, left: self.left.clone(), right: self.right.clone(), len: self.len, far: self.far };
        let hand = if right { 1.0 } else { -1.0 };
        let (near, other) = if right { (&mut f.right, &mut f.left) } else { (&mut f.left, &mut f.right) };
        while let Some(last) = near.last().copied() {
            let before = if near.len() > 1 { near[near.len() - 2] } else { f.apex };
            if hand * turn(before, last, p) < 0.0 { break }
            near.pop();
        }
        if near.is_empty() {
            let mut round = 0;
            while round < other.len() && hand * turn(f.apex, other[round], p) > 0.0 {
                f.g += dist(f.apex, other[round]);
                f.apex = other[round];
                round += 1;
            }
            other.drain(..round);
        }
        near.push(p);
        f
    }
    /// mm to the nearest point of the side: straight there from the apex, or round the corners of one chain first.
    fn to_side(&self) -> f64 {
        let (Some(l), Some(r)) = (self.left.last().copied(), self.right.last().copied()) else { return self.g };    // (the apex is on it)
        let to = foot(self.apex, l, r);
        let (chain, hand) = if turn(self.apex, self.left[0], to) > 0.0 { (&self.left, 1.0) } else if turn(self.apex, self.right[0], to) < 0.0 { (&self.right, -1.0) }
            else { return self.g + dist(self.apex, to) };
        let (mut at, mut mm) = (self.apex, self.g);
        for (i, corner) in chain.iter().enumerate() {
            mm += dist(at, *corner);
            at = *corner;
            let Some(next) = chain.get(i + 1) else { break };
            let to = foot(at, l, r);
            if hand * turn(at, *next, to) <= 0.0 { return mm + dist(at, to) }
        }
        mm
    }
}

impl Length for Tight {
    const OVER: bool = false;
    fn at(p: P) -> Self { Tight(Rc::new(Funnel { g: 0.0, apex: p, left: vec![], right: vec![], len: 0.0, far: [0.0; 2] })) }
    fn through(&self, u: P, v: P, next: bool, _: P) -> Self {
        let f = &self.0;
        let mut f = if f.left.is_empty() && f.right.is_empty() { Funnel { g: f.g, apex: f.apex, left: vec![v], right: vec![u], len: 0.0, far: [0.0; 2] } }
            else if next { f.swung(false, v) } else { f.swung(true, u) };
        f.far = [f.along(&f.left), f.along(&f.right)];
        f.len = f.to_side();
        Tight(Rc::new(f))
    }
    fn to(&self, p: P) -> Self {
        let f = self.0.swung(true, p);
        let g = f.along(&f.right);
        Tight(Rc::new(Funnel { g, apex: p, left: vec![], right: vec![], len: g, far: [g; 2] }))
    }
    fn cost(&self, d: f64, next: &Self) -> f64 { d - self.0.len + next.0.len }
    fn as_good(&self, mine: f64, o: &Self, theirs: f64) -> bool {
        let (a, b) = (mine - self.0.len, theirs - o.0.len);
        mine <= theirs && a + self.0.far[0] <= b + o.0.far[0] && a + self.0.far[1] <= b + o.0.far[1]
    }
    fn ends(&self) -> (P, P) { (*self.0.left.last().unwrap_or(&self.0.apex), *self.0.right.last().unwrap_or(&self.0.apex)) }
}

//! What a piece costs at a place, and what it costs at least anywhere near there: the search for a seat (`seat.rs`) asks both.
use super::board::{Board, ByTurn, Piece};
use super::lines::{Line, Moves, Near, STANDS, certain};
use super::rect::{Rect, around, gap, high, moved, wide};
use super::tree::Tree;
use crate::num::P;

/// A net of the piece, or a spring: its least tree without the piece, in the order of that tree.
struct Side {
    weight: f64,
    crosses: bool,
    x: Vec<f64>,
    y: Vec<f64>,
    parent: Vec<usize>,
    mm: Vec<f64>,
    /// how many airwires of other nets the edge from each point to its parent crosses
    crossed: Vec<u32>,
    /// the pads of the piece that are on it
    pads: Vec<usize>,
}
/// What the piece's nets cost at a place. pull: how fast that falls at most on the way from there (mm a mm).
pub struct Wires { pub cost: f64, pub pull: f64, pub crossings: u32 }

/// The board without the piece, seen from it.
#[derive(Default)]
pub struct Look {
    sides: Vec<Side>,
    others: Near,
    groups: Vec<(ByTurn<Rect>, Rect)>,
    apart: Vec<(ByTurn<Rect>, Rect, f64)>,
    group_weight: f64,
    apart_weight: f64,
    /// lengths that were reckoned or compared: the measure of how long a run is (a clock would not give the same run twice)
    pub work: u64,
    own: Vec<(Line, Moves)>,
    new: Vec<(Line, Moves)>,
    link: Vec<(f64, usize)>,
    x: Vec<f64>,
    y: Vec<f64>,
    tree: Tree,
}

impl Look {
    /// The piece is off the board: what is there without it. alone: the part it is, or none if its parts are off.
    pub fn at(&mut self, b: &Board, piece: &Piece) {
        (self.group_weight, self.apart_weight) = (b.problem.group_weight, b.problem.apart_weight);
        self.groups.clear();
        if self.group_weight > 0.0 { self.groups.extend(piece.groups.iter().map(|(g, own)| (*own, b.group(*g)))) }
        self.apart.clear();
        if self.apart_weight > 0.0 { self.apart.extend(piece.apart.iter().filter(|(j, ..)| !b.now.off[*j]).map(|(j, far, own)| (*own, b.courtyard(*j), *far))) }
        self.others.take(b.others(&piece.nets));
        self.sides.clear();
        for (e, pads) in &piece.nets {
            let (px, py) = b.points(*e, None);
            if px.is_empty() && pads.len() < 2 { continue }
            self.tree.grow(&px, &py);
            let (x, y): (Vec<f64>, Vec<f64>) = self.tree.order.iter().map(|k| (px[*k], py[*k])).unzip();
            let (parent, crosses) = (self.tree.parent.clone(), b.crosses(*e));
            let crossed = (0..x.len()).map(|k| if k == 0 || !crosses { 0 } else { self.others.crossed([x[k], y[k], x[parent[k]], y[parent[k]]], STANDS, 0.0) }).collect();
            self.sides.push(Side { weight: b.weights[*e], crosses, x, y, parent, mm: self.tree.mm.clone(), crossed, pads: pads.clone() });
        }
    }
    /// Nothing pulls the piece anywhere.
    pub fn idle(&self) -> bool { self.sides.is_empty() }

    /// The piece at a place, its pads there as given: what its nets cost, and how many airwires cross: with `count` those that cross
    /// wherever it is within so much of there in x and in y (0: there), as long as its trees stay as they are.
    pub fn wires(&mut self, pads: &[P], at: P, count: Option<f64>) -> Wires {
        let (mut cost, mut fx, mut fy, mut crossings) = (0.0, 0.0, 0.0, 0);
        self.own.clear();
        let near = count.unwrap_or(0.0);
        for s in &self.sides {
            let count = count.is_some() && s.crosses;
            self.new.clear();
            let n = s.x.len();
            let (mut mm, mut ux, mut uy) = (0.0, 0.0, 0.0);
            // an airwire that holds the piece: from its pad (at p) to a point of the net (at q)
            let mut hold = |p: P, q: P, len: f64| if len > 0.0 { ux += (p.0 - q.0) / len; uy += (p.1 - q.1) / len };
            if let [k] = s.pads[..] {
                // One point joins a least tree (Spira and Pan, 1975). From the leaves inward: of the shortest link from a branch to
                // the new point and the edge from the branch to its parent the shorter stays, the longer is the parent's to better.
                self.work += n as u64 + 1;
                let p = (at.0 + pads[k].0, at.1 + pads[k].1);
                self.link.clear();
                self.link.extend((0..n).map(|k| ((s.x[k] - p.0).powi(2) + (s.y[k] - p.1).powi(2), n + k)));
                let mut keep = |(square, id): (f64, usize)| {
                    if id < n {
                        mm += s.mm[id];
                        if count { crossings += s.crossed[id]; self.new.push(([s.x[id], s.y[id], s.x[s.parent[id]], s.y[s.parent[id]]], STANDS)) }
                        return
                    }
                    let (q, len) = ((s.x[id - n], s.y[id - n]), square.sqrt());
                    mm += len;
                    hold(p, q, len);
                    if count { let l = [p.0, p.1, q.0, q.1]; crossings += self.others.crossed(l, (1.0, 0.0), near); self.new.push((l, (1.0, 0.0))) }
                };
                for k in (1..n).rev() {
                    let (link, edge) = (self.link[k], (s.mm[k] * s.mm[k], k));
                    let (long, short) = if link.0 > edge.0 { (link, edge) } else { (edge, link) };
                    keep(short);
                    let parent = &mut self.link[s.parent[k]];
                    if long.0 < parent.0 { *parent = long }
                }
                keep(self.link[0]);
            } else {
                self.work += ((n + s.pads.len()).pow(2) / 2) as u64 + 1;
                self.x.clone_from(&s.x);
                self.y.clone_from(&s.y);
                for k in &s.pads { self.x.push(at.0 + pads[*k].0); self.y.push(at.1 + pads[*k].1) }
                self.tree.grow(&self.x, &self.y);
                for ((u, v), len) in self.tree.edges().zip(&self.tree.mm[1..]) {
                    mm += len;
                    let (p, q) = ((self.x[u], self.y[u]), (self.x[v], self.y[v]));
                    if (u >= n) != (v >= n) { if u >= n { hold(p, q, *len) } else { hold(q, p, *len) } }
                    if count { let (l, by) = ([p.0, p.1, q.0, q.1], ((u >= n) as u8 as f64, (v >= n) as u8 as f64)); crossings += self.others.crossed(l, by, near); self.new.push((l, by)) }
                }
            }
            for (l, by) in &self.new { crossings += self.own.iter().filter(|(m, on)| certain(*l, *by, *m, *on, near)).count() as u32 }
            self.own.append(&mut self.new);
            cost += s.weight * mm;
            fx += s.weight * ux;
            fy += s.weight * uy;
        }
        Wires { cost, pull: (fx * fx + fy * fy).sqrt(), crossings }
    }

    /// What the rules for groups and distances take for the piece at a place in this turn; at least so much anywhere within `near`
    /// of there in x and in y.
    pub fn rules(&self, turn: usize, at: P, near: f64) -> f64 {
        let mut cost = 0.0;
        for (own, rest) in &self.groups {
            let own = own[turn].unwrap();
            let all = around(*rest, moved(own, at));
            let (w, h) = if rest[2] < rest[0] { (wide(own), high(own)) } else { (wide(*rest).max(wide(own)), high(*rest).max(high(own))) };
            cost += self.group_weight * ((wide(all) - near).max(w) + (high(all) - near).max(h));
        }
        for (own, other, far) in &self.apart {
            cost += self.apart_weight * (far - gap(moved(own[turn].unwrap(), at), *other) - near * std::f64::consts::SQRT_2).max(0.0);
        }
        cost
    }
}

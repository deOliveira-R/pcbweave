//! Several parts that move as one body: they keep their places to each other, and it goes where every one of them has a legal place.
use super::LEAST;
use super::board::{Board, ByTurn, Piece, Place, TURNS};
use super::places::Ground;
use super::rect::{Rect, around, moved};
use crate::num::P;

/// A body, seen from the place of its first part, and where it may stand.
pub struct Body<'a> { pub piece: Piece, pub legal: ByTurn<Ground<'a>>, parts: Vec<usize>, steps: Vec<(i64, i64)> }

/// Steps of the grid after so many quarter turns, turned as the parts' own geometry is.
fn quarter(d: (i64, i64), turns: usize) -> (i64, i64) { (0..turns).fold(d, |d, _| (d.1, -d.0)) }
fn mm(d: (i64, i64), grid: f64) -> P { (d.0 as f64 * grid, d.1 as f64 * grid) }

impl Board {
    fn step(&self, at: P) -> (i64, i64) { let g = self.problem.grid; ((at.0 / g).round() as i64, (at.1 / g).round() as i64) }
    fn on_grid(&self, i: usize) -> bool {
        let (at, d) = (self.now.at[i].at, mm(self.step(self.now.at[i].at), self.problem.grid));
        (at.0 - d.0).abs() < LEAST && (at.1 - d.1).abs() < LEAST
    }
    /// The parts, all of them off the board, as one; `count`: which of the others are in its way. None: one of them stood off the grid.
    pub fn body(&self, parts: Vec<usize>, count: impl Fn(usize) -> bool + Copy) -> Option<Body<'_>> {
        if !parts.iter().all(|i| self.on_grid(*i)) { return None }
        let (grid, from) = (self.problem.grid, self.step(self.now.at[parts[0]].at));
        let steps: Vec<(i64, i64)> = parts.iter().map(|i| { let s = self.step(self.now.at[*i].at); (s.0 - from.0, s.1 - from.1) }).collect();
        let turned = |i: usize, turn: usize| (self.now.at[i].turn + turn) % 4;
        let mut body = Body { piece: Piece::default(), legal: [const { None }; 4], steps, parts };
        for turn in TURNS {
            if !body.parts.iter().all(|i| self.problem.parts[*i].turns[turned(*i, turn)].is_some()) { continue }
            let to: Vec<(i64, i64)> = body.steps.iter().map(|d| quarter(*d, turn)).collect();
            let pads = body.parts.iter().zip(&to).flat_map(|(i, d)| { let d = mm(*d, grid); self.turn(*i, turned(*i, turn)).pads.iter().map(move |p| (d.0 + p.0, d.1 + p.1)) }).collect();
            let parts: Vec<_> = body.parts.iter().zip(&to).map(|(i, d)| (*i, turned(*i, turn), *d)).collect();
            body.piece.pads[turn] = Some(pads);
            body.legal[turn] = self.ground(&parts, count);
        }
        self.belongings(&mut body);
        Some(body)
    }
    /// The nets, groups and distances of its parts, as its own.
    fn belongings(&self, body: &mut Body<'_>) {
        let Body { piece, parts, steps, .. } = body;
        let mut pads = 0;
        for (k, i) in parts.iter().enumerate() {
            let own = &self.pieces[*i];
            for (e, on) in &own.nets {
                let on = on.iter().map(|q| pads + q);
                match piece.nets.iter_mut().find(|n| n.0 == *e) { Some(n) => n.1.extend(on), None => piece.nets.push((*e, on.collect())) }
            }
            pads += self.problem.parts[*i].nets.len();
            // (a box of this part, by turns of the body)
            let seen = |b: &ByTurn<Rect>| -> ByTurn<Rect> {
                TURNS.map(|turn| piece.pads[turn].as_ref().and(b[(self.now.at[*i].turn + turn) % 4]).map(|b| moved(b, mm(quarter(steps[k], turn), self.problem.grid))))
            };
            for (g, b) in &own.groups {
                let b = seen(b);
                match piece.groups.iter_mut().find(|x| x.0 == *g) {
                    Some(x) => for turn in TURNS { if let (Some(a), Some(b)) = (x.1[turn], b[turn]) { x.1[turn] = Some(around(a, b)) } },
                    None => piece.groups.push((*g, b)),
                }
            }
            for (j, far, b) in &own.apart { if !parts.contains(j) { piece.apart.push((*j, *far, seen(b))) } }
        }
    }
}
impl Body<'_> {
    /// Where each of its parts stands when it stands at `to`.
    pub fn places(&self, b: &Board, to: Place) -> Vec<(usize, Place)> {
        let from = b.step(to.at);
        self.parts.iter().zip(&self.steps).map(|(i, d)| {
            let d = quarter(*d, to.turn);
            (*i, Place { at: mm((from.0 + d.0, from.1 + d.1), b.problem.grid), turn: (b.now.at[*i].turn + to.turn) % 4 })
        }).collect()
    }
}

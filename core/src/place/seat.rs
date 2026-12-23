//! Where a piece goes back: to its best legal place, or, warm, to a place drawn by chance, each with weight exp(-number / T): what
//! a heat bath of temperature T (mm) does with it.
//!
//! No list of all places is made. The grid is taken in blocks of up to 64 by 64 places; what a block costs at least is reckoned
//! from its middle: the number there less what the pull of the airwires can give on the way to its corner, less what is not
//! certain of the crossings. The block that promises most is halved both ways until it is one place (branch and bound: Land and
//! Doig, 1960). For a draw every block carries the largest Gumbel noise of its places too, and what is sought is the least number
//! less T times the noise (A* sampling: Maddison, Tarlow and Minka, 2014): the draw is exact as far as the bounds are.
use super::board::{Board, Piece, Place, TURNS};
use super::places::{Places, WORD};
use super::price::Look;
use super::{Chance, LEAST};
use crate::num::P;
use std::cmp::Ordering;
use std::collections::BinaryHeap;

/// Of places as good as each other the one nearer the middle of the board is taken; a piece that nothing pulls goes to the one
/// farthest from it, out of the others' way. mm a mm, too little to matter otherwise.
const TOWARDS_MIDDLE: f64 = 1e-5;
/// Blocks of this many places a side and fewer have their crossings counted; over a larger one they change too much to say anything.
const COUNTED: i64 = 16;
/// How much of the crossings counted in the middle of a block of 2, 4, 8, 16 places a side may be gone elsewhere in it, and how
/// many more than that. (A guess, three times faster than counting on nothing: docs/PLACER_NOTES.md.)
const NOT_CERTAIN: [f64; 5] = [0.0, 0.03, 0.075, 0.15, 0.21];
const NOT_CERTAIN_OF: f64 = 0.3;

struct Block {
    /// what is sought costs at least this: the number, less T times the noise
    key: f64,
    least: f64,
    /// the largest noise of its places, and how many they are
    noise: f64,
    n: usize,
    counted: bool,
    turn: usize,
    x: i64,
    y: i64,
    side: i64,
}
impl PartialEq for Block { fn eq(&self, o: &Block) -> bool { self.cmp(o) == Ordering::Equal } }
impl Eq for Block {}
impl PartialOrd for Block { fn partial_cmp(&self, o: &Block) -> Option<Ordering> { Some(self.cmp(o)) } }
/// The one that promises most is the greatest; of equals the smallest, then the first.
impl Ord for Block {
    fn cmp(&self, o: &Block) -> Ordering {
        o.key.total_cmp(&self.key).then(o.side.cmp(&self.side)).then((o.turn, o.y, o.x).cmp(&(self.turn, self.y, self.x)))
    }
}

/// The largest noise of n places.
fn largest(n: usize, chance: &mut Chance) -> f64 { (n as f64).ln() + chance.gumbel() }
/// The largest noise of n places, none larger than `most`.
fn largest_under(most: f64, n: usize, chance: &mut Chance) -> f64 { -((-most).exp() + (-largest(n, chance)).exp()).ln() }

/// The place for a piece that is off the board, among the legal ones; none: there is no legal place.
pub fn seat(b: &Board, piece: &Piece, legal: &[Option<Places>; 4], temperature: f64, look: &mut Look, chance: &mut Chance) -> Option<Place> {
    look.at(b, piece);
    let (grid, warm) = (b.problem.grid, temperature > 0.0);
    let half = |side: i64| (side - 1) as f64 / 2.0 * grid;
    let middle = |p: &Places, x: i64, y: i64, side: i64| -> P { ((p.window.x + x) as f64 * grid + half(side), (p.window.y + y) as f64 * grid + half(side)) };
    let bound = |look: &mut Look, turn: usize, at: P, side: i64| {
        let w = look.wires(piece.pads[turn].as_ref().unwrap(), at, false);
        w.cost - w.pull * (half(side) * std::f64::consts::SQRT_2) + look.rules(turn, at, half(side))
    };
    let mut heap = BinaryHeap::new();
    for turn in TURNS {
        let Some(places) = &legal[turn] else { continue };
        for y in (0..places.window.ny as i64).step_by(WORD as usize) { for x in (0..places.window.nx as i64).step_by(WORD as usize) {
            if !places.any(x, y, WORD) { continue }
            let least = bound(look, turn, middle(places, x, y, WORD), WORD);
            let (n, noise) = if warm { let n = places.count(x, y, WORD); (n, largest(n, chance)) } else { (1, 0.0) };
            heap.push(Block { key: least - temperature * noise, least, noise, n, counted: WORD > COUNTED, turn, x, y, side: WORD });
        } }
    }
    let mut best: Option<(f64, Place)> = None;
    while let Some(block) = heap.pop() {
        if best.is_some_and(|b| block.key >= b.0 - LEAST) { break }
        let places = legal[block.turn].as_ref().unwrap();
        let at = middle(places, block.x, block.y, block.side);
        if !block.counted {
            let w = look.wires(piece.pads[block.turn].as_ref().unwrap(), at, true);
            if block.side == 1 {
                let off = (at.0 - b.problem.middle.0).hypot(at.1 - b.problem.middle.1) * if look.idle() { -TOWARDS_MIDDLE } else { TOWARDS_MIDDLE };
                let cost = w.cost + b.problem.crossing * w.crossings as f64 + look.rules(block.turn, at, 0.0) + off - temperature * block.noise;
                if best.is_none_or(|b| cost < b.0) { best = Some((cost, Place { at, turn: block.turn })) }
                continue
            }
            let sure = (w.crossings as f64 * (1.0 - NOT_CERTAIN[block.side.trailing_zeros() as usize]) - NOT_CERTAIN_OF).max(0.0);
            let least = block.least + b.problem.crossing * sure;
            heap.push(Block { key: least - temperature * block.noise, least, counted: true, ..block });
            continue
        }
        // Its four quarters. Its noise is one place's, which lies in one of them by how many places each has; the others' are smaller.
        let side = block.side / 2;
        let mut owner = if warm { Some(chance.below(block.n)) } else { None };
        for (x, y) in [(block.x, block.y), (block.x + side, block.y), (block.x, block.y + side), (block.x + side, block.y + side)] {
            if !places.any(x, y, side) { continue }
            let least = bound(look, block.turn, middle(places, x, y, side), side);
            let (n, noise) = if warm {
                let n = places.count(x, y, side);
                match owner {
                    Some(k) if k < n => { owner = None; (n, block.noise) }
                    _ => { owner = owner.map(|k| k - n); (n, largest_under(block.noise, n, chance)) }
                }
            } else { (1, 0.0) };
            heap.push(Block { key: least - temperature * noise, least, noise, n, counted: side > COUNTED, turn: block.turn, x, y, side });
        }
    }
    best.map(|b| b.1)
}

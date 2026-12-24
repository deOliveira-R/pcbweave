//! Where a piece goes back: to its best legal place, or, warm, to a place drawn by chance, each with weight exp(-number / T): what
//! a heat bath of temperature T (mm) does with it.
//!
//! No list of all places is made. The grid is taken in blocks of up to 64 by 64 places; what a block costs at least is reckoned
//! from its middle: the number there less what the pull of the airwires can give on the way to its corner, and of the crossings
//! those that are there from every place of the block. The block that promises most is halved both ways until it is one place
//! (branch and bound: Land and Doig, 1960). For a draw every block carries the largest Gumbel noise of its places too, and what is
//! sought is the least number less T times the noise (A* sampling: Maddison, Tarlow and Minka, 2014). Which places of a block are
//! free is worked out when it comes up, for few ever do.
//!
//! A bound holds as long as no least tree changes inside its block. Where one does the best place may be missed; how often:
//! docs/PLACER_NOTES.md.
use super::board::{Board, Piece, Place, TURNS};
use super::places::{Ground, Map, WORD, any, count};
use super::price::Look;
use super::rect::long;
use super::{Chance, LEAST};
use crate::num::P;
use std::cmp::Ordering;
use std::collections::BinaryHeap;

/// Of places as good as each other the one nearer the middle of the board is taken; a piece that nothing pulls goes to the one
/// farthest from it, out of the others' way. mm a mm, too little to matter otherwise.
const TOWARDS_MIDDLE: f64 = 1e-5;
/// Blocks of this many places a side and fewer have their crossings counted; over a larger one they change too much to say anything.
const COUNTED: i64 = 16;
struct Block {
    /// what is sought costs at least this: the number, less T times the noise
    key: f64,
    least: f64,
    /// the largest noise of its places, and how many they are (at most, as long as they are not worked out)
    noise: f64,
    n: usize,
    /// which of its places are free, or those of the block it was cut from
    map: Option<usize>,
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
pub fn seat(b: &Board, piece: &Piece, legal: &[Option<Ground>; 4], temperature: f64, look: &mut Look, chance: &mut Chance) -> Option<Place> {
    look.at(b, piece);
    let (grid, warm) = (b.problem.grid, temperature > 0.0);
    let half = |side: i64| (side - 1) as f64 / 2.0 * grid;
    let middle = |p: &Ground, x: i64, y: i64, side: i64| -> P { ((p.window.x + x) as f64 * grid + half(side), (p.window.y + y) as f64 * grid + half(side)) };
    let bound = |look: &mut Look, turn: usize, at: P, side: i64| {
        let w = look.wires(piece.pads[turn].as_ref().unwrap(), at, None);
        w.cost - w.pull * (half(side) * std::f64::consts::SQRT_2) + look.rules(turn, at, half(side))
    };
    let mut heap = BinaryHeap::new();
    let mut maps: Vec<Map> = vec![];
    for turn in TURNS {
        let Some(ground) = &legal[turn] else { continue };
        for (x, y) in ground.blocks() {
            let n = ground.most(x, y);
            if n == 0 { continue }
            let least = bound(look, turn, middle(ground, x, y, WORD), WORD);
            let noise = if warm { largest(n, chance) } else { 0.0 };
            heap.push(Block { key: least - temperature * noise, least, noise, n, map: None, counted: WORD > COUNTED, turn, x, y, side: WORD });
        }
    }
    let mut best: Option<(f64, Place)> = None;
    while let Some(mut block) = heap.pop() {
        if best.is_some_and(|b| block.key >= b.0 - LEAST) { break }
        let ground = legal[block.turn].as_ref().unwrap();
        let map = match block.map {
            Some(k) => k,
            None => {
                // The noise was the largest of all places it might have, one of them's, each as likely as the other. If that one is not
                // free, the largest of those that are is smaller.
                let map = ground.map(block.x, block.y);
                let (n, most) = (count(&map, 0, 0, WORD), block.n);
                if n == 0 { continue }
                maps.push(map);
                (block.map, block.n) = (Some(maps.len() - 1), n);
                if warm && chance.below(most) >= n {
                    block.noise = largest_under(block.noise, n, chance);
                    block.key = block.least - temperature * block.noise;
                    heap.push(block);
                    continue
                }
                maps.len() - 1
            }
        };
        let map = &maps[map];
        let at = middle(ground, block.x, block.y, block.side);
        if !block.counted {
            let w = look.wires(piece.pads[block.turn].as_ref().unwrap(), at, Some(half(block.side)));
            if block.side == 1 {
                let off = long((at.0 - b.problem.middle.0, at.1 - b.problem.middle.1)) * if look.idle() { -TOWARDS_MIDDLE } else { TOWARDS_MIDDLE };
                let cost = w.cost + b.problem.crossing * w.crossings as f64 + look.rules(block.turn, at, 0.0) + off - temperature * block.noise;
                if best.is_none_or(|b| cost < b.0) { best = Some((cost, Place { at, turn: block.turn })) }
                continue
            }
            let least = block.least + b.problem.crossing * w.crossings as f64;
            heap.push(Block { key: least - temperature * block.noise, least, counted: true, ..block });
            continue
        }
        // Its four quarters. Its noise is one place's, which lies in one of them by how many places each has; the others' are smaller.
        let side = block.side / 2;
        let mut owner = if warm { Some(chance.below(block.n)) } else { None };
        for (x, y) in [(block.x, block.y), (block.x + side, block.y), (block.x, block.y + side), (block.x + side, block.y + side)] {
            let n = if warm { count(map, x, y, side) } else { any(map, x, y, side) as usize };
            if n == 0 { continue }
            let least = bound(look, block.turn, middle(ground, x, y, side), side);
            let noise = match owner {
                _ if !warm => 0.0,
                Some(k) if k < n => { owner = None; block.noise }
                _ => { owner = owner.map(|k| k - n); largest_under(block.noise, n, chance) }
            };
            heap.push(Block { key: least - temperature * noise, least, noise, n, map: block.map, counted: side > COUNTED, turn: block.turn, x, y, side });
        }
    }
    best.map(|b| b.1)
}

//! Where something may stand: the places of a grid inside a window, a bit each, looked at in blocks of WORD by WORD.
use super::rect::{Rect, long};
use crate::num::P;
use serde::Deserialize;

/// mm: rounding dust of a coordinate.
const DUST: f64 = 1e-6;
/// The side of the largest block of places that is looked at as one: the bits of a word.
pub const WORD: i64 = 64;

/// The first place (whole steps of the grid) and how many there are in x and in y.
#[derive(Clone, Copy, Deserialize)]
pub struct Window { pub x: i64, pub y: i64, pub nx: usize, pub ny: usize }
#[derive(Deserialize)]
struct Told { #[serde(flatten)] window: Window, free: Vec<u64> }

/// The places a part has for itself, whatever else is there: row by row, WORD a word.
#[derive(Deserialize)]
#[serde(from = "Told")]
pub struct Places {
    pub window: Window,
    free: Vec<u64>,
    /// how many each block holds
    held: Vec<u32>,
}
impl From<Told> for Places {
    fn from(t: Told) -> Places {
        let (w, side) = (t.window, WORD as usize);
        let row = w.nx.div_ceil(side);
        let mut held = vec![0; row * w.ny.div_ceil(side)];
        for (k, word) in t.free.iter().enumerate() { held[k / row / side * row + k % row] += word.count_ones() }
        Places { window: w, free: t.free, held }
    }
}
impl Places {
    /// The WORD places from (x, y) on, in x (steps of the grid; outside the window there is none).
    fn from(&self, x: i64, y: i64) -> u64 {
        let (w, row) = (self.window, self.window.nx.div_ceil(WORD as usize) as i64);
        let (x, y) = (x - w.x, y - w.y);
        if y < 0 || y >= w.ny as i64 { return 0 }
        let word = |k: i64| if k < 0 || k >= row { 0 } else { self.free[(y * row + k) as usize] };
        let (k, shift) = (x.div_euclid(WORD), x.rem_euclid(WORD));
        if shift == 0 { word(k) } else { word(k) >> shift | word(k + 1) << (WORD - shift) }
    }
}

/// A block of places, a word a row.
pub type Map = [u64; WORD as usize];
/// The bits of `side` places from the x-th on (x a multiple of `side`, `side` a power of two).
fn mask(x: i64, side: i64) -> u64 { (!0u64 >> (WORD - side)) << x.rem_euclid(WORD) }
/// The rows of the smaller block of side by side places at (x, y).
fn rows(map: &Map, x: i64, y: i64, side: i64) -> impl Iterator<Item = u64> + '_ {
    let y = y.rem_euclid(WORD) as usize;
    map[y..y + side as usize].iter().map(move |r| r & mask(x, side))
}
pub fn any(map: &Map, x: i64, y: i64, side: i64) -> bool { rows(map, x, y, side).any(|r| r != 0) }
pub fn count(map: &Map, x: i64, y: i64, side: i64) -> usize { rows(map, x, y, side).map(|r| r.count_ones() as usize).sum() }

/// Where a piece may stand in one of its turns: where each of its parts has a place of its own and nothing is in its way. Only the blocks
/// that are asked for are worked out, for a search comes to few of them.
pub struct Ground<'a> {
    pub window: Window,
    /// each part's own places, and how many steps from the piece's place its own is
    own: Vec<(&'a Places, (i64, i64))>,
    /// the places that what is there bars: the first and the last in x and in y
    barred: Vec<[i64; 4]>,
}
impl<'a> Ground<'a> {
    /// Parts that stand so many steps from the piece's place each; nothing is in their way yet.
    pub fn of(own: Vec<(&'a Places, (i64, i64))>) -> Ground<'a> {
        let (mut x0, mut y0, mut x1, mut y1) = (i64::MIN, i64::MIN, i64::MAX, i64::MAX);
        for (p, d) in &own {
            let w = p.window;
            (x0, y0, x1, y1) = (x0.max(w.x - d.0), y0.max(w.y - d.1), x1.min(w.x - d.0 + w.nx as i64), y1.min(w.y - d.1 + w.ny as i64));
        }
        let some = x1 > x0 && y1 > y0;
        let window = Window { x: x0, y: y0, nx: if some { (x1 - x0) as usize } else { 0 }, ny: if some { (y1 - y0) as usize } else { 0 } };
        Ground { window, own, barred: vec![] }
    }
    /// Its k-th part may not stand inside the rectangle (on its edge it may): mm, seen as places of a grid of `grid` mm.
    pub fn bar(&mut self, k: usize, r: Rect, grid: f64) {
        let d = self.own[k].1;
        let (over, under) = (|v: f64| ((v + DUST) / grid).floor() as i64 + 1, |v: f64| ((v - DUST) / grid).ceil() as i64 - 1);
        let b = [over(r[0]) - d.0, over(r[1]) - d.1, under(r[2]) - d.0, under(r[3]) - d.1];
        let w = self.window;
        if b[0] <= b[2] && b[1] <= b[3] && b[0] < w.x + w.nx as i64 && b[1] < w.y + w.ny as i64 && b[2] >= w.x && b[3] >= w.y { self.barred.push(b) }
    }
    /// The block at (x, y), counted from the window's corner, as far as its parts' own places go.
    fn free(&self, x: i64, y: i64) -> Map {
        let w = self.window;
        std::array::from_fn(|r| {
            let y = y + r as i64;
            if y >= w.ny as i64 { return 0 }
            let inside = if w.nx as i64 - x >= WORD { !0 } else { (1 << (w.nx as i64 - x)) - 1 };
            self.own.iter().fold(inside, |m, (p, d)| m & p.from(w.x + x + d.0, w.y + y + d.1))
        })
    }
    /// So many places it has at most in that block.
    pub fn most(&self, x: i64, y: i64) -> usize {
        match &self.own[..] {
            [(p, _)] => p.held[(y / WORD) as usize * p.window.nx.div_ceil(WORD as usize) + (x / WORD) as usize] as usize,
            _ => self.free(x, y).iter().map(|r| r.count_ones() as usize).sum(),
        }
    }
    /// The places that are free in that block.
    pub fn map(&self, x: i64, y: i64) -> Map {
        let (mut map, left, low) = (self.free(x, y), self.window.x + x, self.window.y + y);
        for b in &self.barred {
            let (x0, y0, x1, y1) = ((b[0] - left).max(0), (b[1] - low).max(0), (b[2] - left).min(WORD - 1), (b[3] - low).min(WORD - 1));
            if x0 > x1 || y0 > y1 { continue }
            let bar = !0u64 << x0 & !0u64 >> (WORD - 1 - x1);
            for r in &mut map[y0 as usize..=y1 as usize] { *r &= !bar }
        }
        map
    }
    /// The corners of its blocks.
    pub fn blocks(&self) -> impl Iterator<Item = (i64, i64)> + use<> {
        let w = self.window;
        (0..w.ny as i64).step_by(WORD as usize).flat_map(move |y| (0..w.nx as i64).step_by(WORD as usize).map(move |x| (x, y)))
    }
    /// The free place nearest to a point (mm), and how far it is.
    pub fn nearest(&self, to: P, grid: f64) -> Option<(f64, P)> {
        let mut best: Option<(f64, P)> = None;
        for (x, y) in self.blocks() {
            for (r, row) in self.map(x, y).iter().enumerate() { for k in (0..WORD).filter(|k| row >> k & 1 == 1) {
                let at = ((self.window.x + x + k) as f64 * grid, (self.window.y + y + r as i64) as f64 * grid);
                let far = long((at.0 - to.0, at.1 - to.1));
                if best.is_none_or(|b| far < b.0) { best = Some((far, at)) }
            } }
        }
        best
    }
}

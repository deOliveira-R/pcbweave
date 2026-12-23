//! Where something may stand: the places of a grid inside a window, a bit each, so that a block of 64 places is asked at once.
use super::rect::Rect;
use crate::num::P;
use serde::Deserialize;

/// mm: rounding dust of a coordinate.
const DUST: f64 = 1e-6;
/// The side of the largest block of places that is looked at as one: the bits of a word.
pub const WORD: i64 = 64;

/// The first place (whole steps of the grid) and how many there are in x and in y.
#[derive(Clone, Copy, Deserialize)]
pub struct Window { pub x: i64, pub y: i64, pub nx: usize, pub ny: usize }

/// The places of a window that are free, row by row, WORD a word.
#[derive(Clone, Deserialize)]
pub struct Places { #[serde(flatten)] pub window: Window, free: Vec<u64> }

/// The bits of `side` places from the x-th of a row on, in their word (x a multiple of `side`, `side` a power of two).
fn mask(x: usize, side: usize) -> u64 { (!0u64 >> (WORD as usize - side)) << (x % WORD as usize) }

impl Places {
    fn row(&self) -> usize { self.window.nx.div_ceil(WORD as usize) }
    pub fn all(window: Window) -> Places {
        let (row, over) = (window.nx.div_ceil(WORD as usize), window.nx % WORD as usize);
        let mut free = vec![!0u64; row * window.ny];
        if over > 0 { for y in 0..window.ny { free[y * row + row - 1] = (1 << over) - 1 } }
        Places { window, free }
    }
    fn has(&self, x: usize, y: usize) -> bool { self.free[y * self.row() + x / WORD as usize] >> (x % WORD as usize) & 1 == 1 }
    /// The free place nearest to a point (mm), and how far it is.
    pub fn nearest(&self, to: P, grid: f64) -> Option<(f64, P)> {
        let mut best: Option<(f64, P)> = None;
        for y in 0..self.window.ny { for x in (0..self.window.nx).filter(|x| self.has(*x, y)) {
            let at = ((self.window.x + x as i64) as f64 * grid, (self.window.y + y as i64) as f64 * grid);
            let far = (at.0 - to.0).hypot(at.1 - to.1);
            if best.is_none_or(|b| far < b.0) { best = Some((far, at)) }
        } }
        best
    }
    /// None of the places inside the rectangle (on its edge they stay): mm, seen as places of a grid of `grid` mm.
    pub fn forbid(&mut self, r: Rect, grid: f64) {
        let (w, row) = (self.window, self.row());
        let (over, under) = (|v: f64| ((v + DUST) / grid).floor() as i64 + 1, |v: f64| ((v - DUST) / grid).ceil() as i64 - 1);
        let (x0, y0) = ((over(r[0]) - w.x).max(0), (over(r[1]) - w.y).max(0));
        let (x1, y1) = ((under(r[2]) - w.x).min(w.nx as i64 - 1), (under(r[3]) - w.y).min(w.ny as i64 - 1));
        if x1 < x0 || y1 < y0 { return }
        let (a, b) = ((x0 / WORD) as usize, (x1 / WORD) as usize);
        let (first, last) = (!0u64 << (x0 % WORD), !0u64 >> (WORD - 1 - x1 % WORD));
        for y in y0 as usize..=y1 as usize {
            let r = &mut self.free[y * row..][..row];
            if a == b { r[a] &= !(first & last); continue }
            r[a] &= !first;
            r[a + 1..b].fill(0);
            r[b] &= !last;
        }
    }
    fn words(&self, x: i64, y: i64, side: i64) -> impl Iterator<Item = u64> + '_ {
        let (x, y, side, row) = (x as usize, y as usize, side as usize, self.row());
        let rows = if x >= self.window.nx { y..y } else { y..(y + side).min(self.window.ny) };
        rows.map(move |y| self.free[y * row + x / WORD as usize] & mask(x, side))
    }
    /// Is one free in the block of side by side places at (x, y)?
    pub fn any(&self, x: i64, y: i64, side: i64) -> bool { self.words(x, y, side).any(|w| w != 0) }
    /// How many are free in it?
    pub fn count(&self, x: i64, y: i64, side: i64) -> usize { self.words(x, y, side).map(|w| w.count_ones() as usize).sum() }
    /// Only those that are free in `o` too, where the first place of these is the (dx, dy)-th of `o`.
    pub fn both(&mut self, o: &Places, dx: usize, dy: usize) {
        let (skip, shift, row, other) = (dx / WORD as usize, dx % WORD as usize, self.row(), o.row());
        for y in 0..self.window.ny {
            let from = &o.free[(y + dy) * other..][..other];
            for (k, w) in self.free[y * row..][..row].iter_mut().enumerate() {
                let mut v = from.get(skip + k).map_or(0, |v| v >> shift);
                if shift > 0 { v |= from.get(skip + k + 1).map_or(0, |v| v << (WORD as usize - shift)) }
                *w &= v;
            }
        }
    }
}

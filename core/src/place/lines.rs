//! Airwires, and how many of them another one crosses. Two that share a point or only touch do not cross.
use super::rect::Rect;

/// From one point to another: x, y, x, y.
pub type Line = [f64; 4];

/// Where a line ends beside another: two lines cross where each has the other's ends on its two sides.
#[inline(always)]
fn cross(l: Line, m: Line) -> bool {
    let (dx, dy, ex, ey) = (l[2] - l[0], l[3] - l[1], m[2] - m[0], m[3] - m[1]);
    let (a, b) = (dx * (m[1] - l[1]) - dy * (m[0] - l[0]), dx * (m[3] - l[1]) - dy * (m[2] - l[0]));
    let (c, d) = (ex * (l[1] - m[1]) - ey * (l[0] - m[0]), ex * (l[3] - m[1]) - ey * (l[2] - m[0]));
    (a * b < 0.0) & (c * d < 0.0)
}

/// Airwires as four columns, which a processor takes several of at once. One that is not there is a point: it crosses nothing.
#[derive(Clone, Default)]
pub struct Lines { ax: Vec<f64>, ay: Vec<f64>, bx: Vec<f64>, by: Vec<f64> }
const NONE: Line = [0.0; 4];
impl Lines {
    pub fn none(n: usize) -> Lines { Lines { ax: vec![0.0; n], ay: vec![0.0; n], bx: vec![0.0; n], by: vec![0.0; n] } }
    pub fn len(&self) -> usize { self.ax.len() }
    pub fn push(&mut self, l: Line) { self.ax.push(l[0]); self.ay.push(l[1]); self.bx.push(l[2]); self.by.push(l[3]) }
    pub fn clear(&mut self) { self.ax.clear(); self.ay.clear(); self.bx.clear(); self.by.clear() }
    pub fn get(&self, i: usize) -> Line { [self.ax[i], self.ay[i], self.bx[i], self.by[i]] }
    pub fn set(&mut self, i: usize, l: Line) { (self.ax[i], self.ay[i], self.bx[i], self.by[i]) = (l[0], l[1], l[2], l[3]) }
    pub fn unset(&mut self, i: usize) { self.set(i, NONE) }
    /// Is there one at i (one without length is none)?
    pub fn there(&self, i: usize) -> bool { self.ax[i] != self.bx[i] || self.ay[i] != self.by[i] }
    /// How many of them the line crosses.
    pub fn crossed(&self, l: Line) -> u32 {
        let n = self.len();
        let (ax, ay, bx, by) = (&self.ax[..n], &self.ay[..n], &self.bx[..n], &self.by[..n]);
        (0..n).map(|i| cross(l, [ax[i], ay[i], bx[i], by[i]]) as u64).sum::<u64>() as u32
    }
    pub fn copy_from(&mut self, o: &Lines) { self.ax.clone_from(&o.ax); self.ay.clone_from(&o.ay); self.bx.clone_from(&o.bx); self.by.clone_from(&o.by) }
}

/// mm: a cell of the map of airwires (tried from 3 to 8: about the length of a short one is fastest).
const CELL: f64 = 5.0;
/// A line that passes more cells than this is held against all airwires instead (chosen: the map saves nothing then).
const MOST_CELLS: usize = 12;

/// Airwires with a map of which of them come near each cell of the board, a bit each: a short line is held against its neighbours only.
#[derive(Default)]
pub struct Near { lines: Lines, words: usize, from: (f64, f64), nx: usize, ny: usize, bits: Vec<u64> }
impl Near {
    pub fn take(&mut self, lines: impl Iterator<Item = Line>) {
        self.lines.clear();
        let mut all: Rect = super::rect::NOTHING;
        for l in lines {
            all = super::rect::around(all, [l[0].min(l[2]), l[1].min(l[3]), l[0].max(l[2]), l[1].max(l[3])]);
            self.lines.push(l);
        }
        let n = self.lines.len();
        self.words = n.div_ceil(u64::BITS as usize);
        self.from = (all[0], all[1]);
        (self.nx, self.ny) = if n == 0 { (0, 0) } else { ((super::rect::wide(all) / CELL) as usize + 1, (super::rect::high(all) / CELL) as usize + 1) };
        self.bits.clear();
        self.bits.resize(self.nx * self.ny * self.words, 0);
        for i in 0..n { self.enter(i) }
    }
    /// Line i into every cell it passes, row by row of the cells.
    fn enter(&mut self, i: usize) {
        let l = self.lines.get(i);
        let cell = |v: f64, from: f64, n: usize| (((v - from) / CELL) as usize).min(n - 1);
        for y in cell(l[1].min(l[3]), self.from.1, self.ny)..=cell(l[1].max(l[3]), self.from.1, self.ny) {
            // (its part in this row)
            let (low, high) = (self.from.1 + y as f64 * CELL, self.from.1 + (y + 1) as f64 * CELL);
            let x_at = |h: f64| if l[1] == l[3] { None } else { Some(l[0] + ((h - l[1]) / (l[3] - l[1])).clamp(0.0, 1.0) * (l[2] - l[0])) };
            let (a, b) = (x_at(low).unwrap_or(l[0]), x_at(high).unwrap_or(l[2]));
            for x in cell(a.min(b) - super::LEAST, self.from.0, self.nx)..=cell(a.max(b) + super::LEAST, self.from.0, self.nx) {
                self.bits[(y * self.nx + x) * self.words + i / 64] |= 1 << (i % 64);
            }
        }
    }
    /// How many of them the line crosses.
    pub fn crossed(&self, l: Line) -> u32 {
        let (x0, x1) = (l[0].min(l[2]) - self.from.0, l[0].max(l[2]) - self.from.0);
        let (y0, y1) = (l[1].min(l[3]) - self.from.1, l[1].max(l[3]) - self.from.1);
        if self.nx == 0 || x1 < 0.0 || y1 < 0.0 { return 0 }
        let (x0, x1) = ((x0.max(0.0) / CELL) as usize, ((x1 / CELL) as usize).min(self.nx - 1));
        let (y0, y1) = ((y0.max(0.0) / CELL) as usize, ((y1 / CELL) as usize).min(self.ny - 1));
        if x0 >= self.nx || y0 >= self.ny { return 0 }
        if (x1 - x0 + 1) * (y1 - y0 + 1) > MOST_CELLS { return self.lines.crossed(l) }
        let mut count = 0;
        for w in 0..self.words {
            let mut near = 0u64;
            for y in y0..=y1 { for x in x0..=x1 { near |= self.bits[(y * self.nx + x) * self.words + w] } }
            while near != 0 {
                let i = w * 64 + near.trailing_zeros() as usize;
                near &= near - 1;
                count += cross(l, self.lines.get(i)) as u32;
            }
        }
        count
    }
}

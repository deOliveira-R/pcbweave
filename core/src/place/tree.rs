//! Least trees of points: what a net needs of wire when nothing is in its way.

/// The points in the order they were taken in; for each the place of its parent in that order, and the length to it.
#[derive(Default)]
pub struct Tree { pub order: Vec<usize>, pub parent: Vec<usize>, pub mm: Vec<f64>, near: Vec<(f64, usize)>, taken: Vec<bool> }

impl Tree {
    /// The least tree from the first point on (Prim, 1957).
    pub fn grow(&mut self, x: &[f64], y: &[f64]) {
        let n = x.len();
        self.order.clear();
        self.parent.clear();
        self.mm.clear();
        if n == 0 { return }
        self.near.clear();
        self.near.resize(n, (f64::INFINITY, 0));
        self.taken.clear();
        self.taken.resize(n, false);
        let mut last = 0;
        self.take(0, 0, 0.0);
        for place in 0..n - 1 {
            let mut next = (f64::INFINITY, 0);
            for j in (0..n).filter(|j| !self.taken[*j]) {
                let d = (x[j] - x[last]).powi(2) + (y[j] - y[last]).powi(2);
                if d < self.near[j].0 { self.near[j] = (d, place) }
                if self.near[j].0 < next.0 { next = (self.near[j].0, j) }
            }
            last = next.1;
            self.take(last, self.near[last].1, next.0.sqrt());
        }
    }
    fn take(&mut self, j: usize, parent: usize, mm: f64) {
        self.taken[j] = true;
        self.order.push(j);
        self.parent.push(parent);
        self.mm.push(mm);
    }
    /// Its edges, as two points each: from every point but the first to its parent.
    pub fn edges(&self) -> impl Iterator<Item = (usize, usize)> + '_ { (1..self.order.len()).map(|k| (self.order[k], self.order[self.parent[k]])) }
}

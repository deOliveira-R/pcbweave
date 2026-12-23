//! Chance that a seed and a number fix: a run can be made again, try for try.

/// SplitMix64 (Steele, Lea and Flood, 2014).
pub struct Rng(u64);
fn mix(mut x: u64) -> u64 {
    x = (x ^ (x >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94D049BB133111EB);
    x ^ (x >> 31)
}
impl Rng {
    pub fn new(seed: u64, number: u64) -> Rng { Rng(mix(mix(seed) ^ number)) }
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E3779B97F4A7C15);
        mix(self.0)
    }
    pub fn below(&mut self, n: usize) -> usize { (self.next() % n as u64) as usize }
    pub fn one_in(&mut self, n: usize) -> bool { self.below(n) == 0 }
    pub fn one_of<T: Copy>(&mut self, all: &[T]) -> Option<T> { if all.is_empty() { None } else { Some(all[self.below(all.len())]) } }
    /// From 0 to 1.
    pub fn part(&mut self) -> f64 { (self.next() >> 11) as f64 / (1u64 << 53) as f64 }
    /// A whole number from a to b, every octave as often as every other.
    pub fn octave(&mut self, a: usize, b: usize) -> usize {
        if b <= a { return b }
        ((a as f64 * ((b + 1) as f64 / a as f64).powf(self.part())) as usize).clamp(a, b)
    }
    /// Gumbel noise. Of numbers x with such noise g each, the one with the largest x + g is drawn with weight exp(x), and
    /// the largest noise of n of them is ln n + g again: so many places can be drawn from by their largest alone.
    pub fn gumbel(&mut self) -> f64 {
        let u = ((self.next() >> 11) as f64 + 0.5) / (1u64 << 53) as f64;
        -(-u.ln()).ln()
    }
    pub fn shuffle<T>(&mut self, all: &mut [T]) { for k in (1..all.len()).rev() { all.swap(k, self.below(k + 1)) } }
}

//! CPython 3.13's `math.hypot` (two arguments) and `sum` over floats, bit for bit.

/// `vector_norm` of Modules/mathmodule.c for two values.
pub fn hypot(a: f64, b: f64) -> f64 {
    let v = [a.abs(), b.abs()];
    let max = if v[1] > v[0] { v[1] } else { v[0] };
    if max == 0.0 || max.is_infinite() { return max; }
    // frexp: max = m * 2^e with m in [0.5, 1); a power of two, so scaling loses nothing
    let e = ((max.to_bits() >> 52) & 0x7ff) as i64 - 1022;
    debug_assert!(e > -1021);
    let scale = f64::from_bits(((1023 - e) as u64) << 52);
    let (mut csum, mut f1, mut f2) = (1.0f64, 0.0f64, 0.0f64);
    for x in v {
        let x = x * scale;
        let (hi, lo) = mul(x, x);
        let s = csum + hi;
        f2 += hi - (s - csum);
        csum = s;
        f1 += lo;
    }
    let h = (csum - 1.0 + (f1 + f2)).sqrt();
    let (hi, lo) = mul(-h, h);
    let s = csum + hi;
    f2 += hi - (s - csum);
    csum = s;
    f1 += lo;
    let x = csum - 1.0 + (f1 + f2);
    (h + x / (2.0 * h)) / scale
}

/// The product and its exact rounding error (Dekker's split: no fused instruction needed, the same on every machine).
#[inline]
fn mul(x: f64, y: f64) -> (f64, f64) {
    const SPLIT: f64 = 134217729.0; // 2^27 + 1
    let z = x * y;
    let (p, q) = (x * SPLIT, y * SPLIT);
    let (xh, yh) = (p - (p - x), q - (q - y));
    let (xl, yl) = (x - xh, y - yh);
    (z, ((xh * yh - z) + xh * yl + xl * yh) + xl * yl)
}

/// Python's `sum` of floats: compensated (Neumaier), since 3.12.
#[derive(Default)]
pub struct Sum { hi: f64, lo: f64 }
impl Sum {
    #[inline]
    pub fn add(&mut self, x: f64) {
        let t = self.hi + x;
        self.lo += if self.hi.abs() >= x.abs() { (self.hi - t) + x } else { (x - t) + self.hi };
        self.hi = t;
    }
    #[inline]
    pub fn get(&self) -> f64 { if self.lo != 0.0 && self.lo.is_finite() { self.hi + self.lo } else { self.hi } }
}

/// Python's `max` and `min` of two: the first one stays when they are equal.
#[inline]
pub fn max(a: f64, b: f64) -> f64 { if b > a { b } else { a } }
#[inline]
pub fn min(a: f64, b: f64) -> f64 { if b < a { b } else { a } }

/// Python's `round(x, 6)`: the nearest number of six decimals, from the exact value.
pub fn round6(x: f64) -> f64 { format!("{x:.6}").parse().unwrap() }

unsafe extern "C" { safe fn remainder(x: f64, y: f64) -> f64; }
/// `math.remainder`: exact by definition, so the C library's.
pub fn rem(x: f64, y: f64) -> f64 { remainder(x, y) }

pub type P = (f64, f64);
pub fn dist(a: P, b: P) -> f64 { hypot(a.0 - b.0, a.1 - b.1) }

/// > 0 where the way a, b, c turns left at b.
pub fn turn(a: P, b: P, c: P) -> f64 { (b.0 - a.0) * (c.1 - a.1) - (b.1 - a.1) * (c.0 - a.0) }

/// The point of segment a-b nearest p.
pub fn foot(p: P, a: P, b: P) -> P {
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    let d2 = dx * dx + dy * dy;
    let t = if d2 == 0.0 { 0.0 } else { max(0.0, min(1.0, ((p.0 - a.0) * dx + (p.1 - a.1) * dy) / d2)) };
    (a.0 + t * dx, a.1 + t * dy)
}
/// `check.point_segment` (its own order of operations, so its own last bit).
pub fn point_segment(p: P, a: P, b: P) -> f64 {
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    let d2 = dx * dx + dy * dy;
    let t = if d2 == 0.0 { 0.0 } else { max(0.0, min(1.0, ((p.0 - a.0) * dx + (p.1 - a.1) * dy) / d2)) };
    hypot(p.0 - a.0 - t * dx, p.1 - a.1 - t * dy)
}

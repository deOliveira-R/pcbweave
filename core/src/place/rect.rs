//! Boxes with their sides along x and y: least x, least y, greatest x, greatest y.
use crate::num::P;

pub type Rect = [f64; 4];
/// The box of nothing: round anything it is that thing's box.
pub const NOTHING: Rect = [f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY];

pub fn around(a: Rect, b: Rect) -> Rect { [a[0].min(b[0]), a[1].min(b[1]), a[2].max(b[2]), a[3].max(b[3])] }
pub fn moved(r: Rect, by: P) -> Rect { [r[0] + by.0, r[1] + by.1, r[2] + by.0, r[3] + by.1] }
pub fn wide(r: Rect) -> f64 { r[2] - r[0] }
pub fn high(r: Rect) -> f64 { r[3] - r[1] }
/// How long a way is (the library's `hypot` guards against numbers no board has, and takes several times as long).
pub fn long(way: P) -> f64 { (way.0 * way.0 + way.1 * way.1).sqrt() }
/// Half the way round it (nothing: 0).
pub fn half_round(r: Rect) -> f64 { if r[2] < r[0] { 0.0 } else { wide(r) + high(r) } }
/// How far apart two are (0: they touch or overlap).
pub fn gap(a: Rect, b: Rect) -> f64 { long(((a[0] - b[2]).max(b[0] - a[2]).max(0.0), (a[1] - b[3]).max(b[1] - a[3]).max(0.0))) }
/// Whether they overlap by more than `least` both ways.
pub fn meet(a: Rect, b: Rect, least: f64) -> bool { a[0] < b[2] - least && b[0] < a[2] - least && a[1] < b[3] - least && b[1] < a[3] - least }

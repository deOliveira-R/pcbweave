//! What is to be placed, as Python hands it over (`placer/search.py`): every rule of the problem is told here as numbers, boxes and
//! free places, none is known by its name.
use super::places::Places;
use super::rect::Rect;
use crate::num::P;
use serde::Deserialize;

/// A part in one of its turns, seen from its own place.
#[derive(Deserialize)]
pub struct Turn {
    /// what it keeps to itself on each of the two faces: on one face no two parts' boxes overlap
    pub keeps: [Vec<Rect>; 2],
    /// its courtyard, from which groups and distances are measured
    pub courtyard: Rect,
    pub pads: Vec<P>,
    /// where it may stand as far as nothing that moves is in its way (a fixed part: nowhere else than it does)
    #[serde(default)]
    pub places: Option<Places>,
}
#[derive(Deserialize)]
pub struct Part {
    pub fixed: bool,
    pub at: P,
    pub turn: usize,
    /// by quarter turns; none: it may not be turned so
    pub turns: [Option<Turn>; 4],
    /// the net of each of its pads (-1: none that wants an airwire)
    pub nets: Vec<i32>,
}
/// Two pads (part, pad; part, pad) and what a mm between them costs: a wire that is to be short, held against nothing else.
#[derive(Deserialize)]
pub struct Spring(pub usize, pub usize, pub usize, pub usize, pub f64);
/// Parts that stay together, and fixed pads that belong to them.
#[derive(Deserialize)]
pub struct Group { pub parts: Vec<usize>, pub pads: Vec<P> }
/// Two parts and how far apart they are to stand.
#[derive(Deserialize)]
pub struct Apart(pub usize, pub usize, pub f64);

#[derive(Deserialize)]
pub struct Problem {
    /// mm: a part stands at whole steps of it
    pub grid: f64,
    pub parts: Vec<Part>,
    /// what a mm of each net's airwires costs
    pub nets: Vec<f64>,
    /// what a pair of airwires of two nets that cross costs
    pub crossing: f64,
    pub springs: Vec<Spring>,
    pub groups: Vec<Group>,
    /// what a mm of half the way round a group costs
    pub group_weight: f64,
    pub apart: Vec<Apart>,
    /// what a mm costs that two of these are too near
    pub apart_weight: f64,
    /// the middle of the board: of places as good as each other the one nearer to it is taken
    pub middle: P,
}

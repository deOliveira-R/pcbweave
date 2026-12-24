//! The placer's inner loop: the one move (`moves.rs`) made with parts. A few parts come off the board and go back one after the
//! other, each where it then costs least, and the board stays so where its number fell. While it is warm a part goes back by
//! chance, the likelier the less it costs there, and what stands may cost more by chance too: a heat bath, cooled slowly.
//!
//! A board here is a placement: every part at a place of the grid in one of its turns, or off the board. It is legal at every
//! moment: a part only ever goes where nothing is in its way. What it costs is one number (`Board::number`): the wire its nets need at
//! least (each net's least tree, straight, times its weight), what airwires that cross cost, the problem's rules (springs, groups that
//! stay together, parts that stay apart), and OFF_COST for a part off the board and for each mm² of it.
//!
//! What is true (what is legal, what a place costs) is reckoned exactly; what chance picks says only where to look and what is
//! taken while warm. There is no clock: a run follows from the problem, the seed and the work it is given.
pub mod rect;
pub mod places;
pub mod tree;
pub mod lines;
pub mod problem;
pub mod board;
pub mod price;
pub mod seat;
pub mod body;
pub mod tries;
pub mod run;

/// The random numbers a run takes its chances with.
pub type Chance = crate::chance::Rng;
/// mm: lengths, places and numbers no farther apart than this are the same.
const LEAST: f64 = 1e-6;
/// What a part off the board costs, and each mm² of its courtyard again (chosen: more than all wires of any board, for without one of
/// its parts it is none). By its area too, since its airwires cost nothing while it is off: were all alike, the cheapest board without
/// one of its parts would lack the one with the most wires, as a rule the largest and the hardest to find a place for.
const OFF_COST: f64 = 1e6;

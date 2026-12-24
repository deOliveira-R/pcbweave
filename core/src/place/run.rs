//! A run: from a placement, or from nothing, through falling temperatures to a board that no try makes better any more.
use super::board::{Board, Place, State};
use super::problem::Problem;
use super::tries::Tries;
use super::LEAST;
use serde::{Deserialize, Serialize};

/// The first temperature, as a share of what a free part costs in the placement the run starts from. (Chosen on six boards; the other
/// twenty-two of the benchmark had not been looked at: docs/PLACER_NOTES.md.)
const HOT: f64 = 1.0 / 3.0;
/// The last one, in steps of the grid: a part held by one airwire then takes a step against it one time in seven.
const COLD: f64 = 0.5;
/// This last share of the work is done cold, from the best board seen.
const AT_REST: f64 = 0.1;
/// A run is over too when so many tries on end, for each free part, compared no length: no part that has a wire has a place then, or
/// none whose wire leads to a part that has one beside it, and work would never add up. (Chosen: that such a part is there and was not
/// picked first once in all of them has a chance of e^-20.)
const IDLE: usize = 20;
/// How many times a run tells where it is.
const TOLD: u64 = 200;

#[derive(Deserialize)]
pub struct Ask {
    /// from nothing (all parts off, back one by one); else from the placement given, every part at the legal place nearest to its own
    pub from_nothing: bool,
    pub seed: u64,
    /// how long: lengths reckoned (`Look::work`), so that the same run comes again on any machine
    pub work: u64,
    /// the first and the last temperature in place of the laws HOT and COLD (mm; the first 0: a run that is cold all the way)
    pub hot: Option<f64>,
    pub cold: Option<f64>,
}
/// How far a run was, its temperature, the mean and the least number since it told that last, and its tries so far.
#[derive(Serialize)]
pub struct Told(f64, f64, f64, f64, u64);
#[derive(Serialize)]
pub struct Answer {
    /// x, y and quarter turns of every part, and which are off the board
    places: Vec<(f64, f64, usize)>,
    off: Vec<usize>,
    number: f64,
    wires: f64,
    rules: f64,
    crossings: i64,
    /// what the placement it began with cost
    began: f64,
    hot: f64,
    tries: u64,
    work: u64,
    told: Vec<Told>,
}

pub fn run(problem: Problem, ask: &Ask) -> Answer {
    let mut t = Tries::new(Board::new(problem), ask.seed);
    let free = t.board.free.clone();
    if ask.from_nothing { t.refill(&free) } else { t.onto_places(&free) }
    let began = t.board.number();
    let (hot, cold) = (ask.hot.unwrap_or(HOT * t.board.of_what_is_on() / free.len().max(1) as f64), ask.cold.unwrap_or(COLD * t.board.problem.grid));
    let mut best: (f64, State) = (began, t.board.now.clone());
    let (start, mut told, mut since) = (t.look.work, Vec::new(), Since::default());
    let mut idle = 0;
    while idle < IDLE * free.len() && t.look.work - start < ask.work {
        let share = (t.look.work - start) as f64 / ask.work as f64;
        let now = if hot > 0.0 && share < 1.0 - AT_REST { hot * (cold / hot).powf(share / (1.0 - AT_REST)) } else { 0.0 };
        if t.temperature > 0.0 && now == 0.0 && best.0 < t.board.number() - LEAST { t.board.now.clone_from(&best.1) }
        t.temperature = now;
        let before = t.look.work;
        t.next();
        idle = if t.look.work > before { 0 } else { idle + 1 };
        let number = t.board.number();
        if number < best.0 - LEAST { best = (number, t.board.now.clone()) }
        since.add(number);
        if share * TOLD as f64 >= told.len() as f64 { told.push(Told(share, now, since.sum / since.n, since.least, t.made)); since = Since::default() }
    }
    if best.0 < t.board.number() - LEAST { t.board.now.clone_from(&best.1) }
    let (b, s) = (&t.board, &t.board.now);
    Answer {
        places: s.at.iter().map(|p: &Place| (p.at.0, p.at.1, p.turn)).collect(), off: (0..s.off.len()).filter(|i| s.off[*i]).collect(),
        number: b.number(), wires: s.wires, rules: b.rules(), crossings: s.crossings, began, hot, tries: t.made, work: t.look.work - start, told,
    }
}
struct Since { sum: f64, n: f64, least: f64 }
impl Default for Since { fn default() -> Since { Since { sum: 0.0, n: 0.0, least: f64::INFINITY } } }
impl Since { fn add(&mut self, number: f64) { self.sum += number; self.n += 1.0; self.least = self.least.min(number) } }

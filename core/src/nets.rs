//! A net as what hangs together of it.
//!
//! The copper of a net that stands (pads, locked tracks, the vias there are) falls into *parts* that only wires can join.
//! The net's connections join them. A *piece* is parts with the wires and vias that join them, and a connection may go
//! from any piece to any other and end on any copper there, a via that another connection drilled too. So what a net
//! still lacks is one connection less than it has pieces, whichever of its connections are out.
use crate::board::Layer;
use crate::chance::Rng;
use crate::num::{P, dist, min, point_segment};
use crate::weave::{Conn, Weave, spot};
use rustc_hash::FxHashMap;
use std::collections::BTreeSet;

/// Copper: (layer, obstacle).
pub type Copper = (usize, u32);
pub struct Net {
    pub conns: Vec<i32>,
    /// the widths its wires may have, widest first
    pub widths: Vec<f64>,
    parts: Vec<Vec<Copper>>, part_of: FxHashMap<Copper, usize>,
    /// where its vias may stand, how far each place is from each part, and how many of them one search is told of
    sites: Vec<P>, far: Vec<Vec<f64>>, told: usize,
}
struct Piece { copper: Vec<Copper>, parts: Vec<usize>, vias: Vec<P> }

impl Net {
    pub fn new(conns: Vec<i32>, parts: Vec<Vec<Copper>>, widths: Vec<f64>, told: usize, layers: &[Layer], all: &[Conn]) -> Net {
        let mut seen = BTreeSet::new();
        let sites: Vec<P> = conns.iter().filter_map(|c| all[*c as usize].drill.as_ref()).flat_map(|d| d.sites.iter().copied()).filter(|p| seen.insert(spot(*p))).collect();
        let gap = |p: P, (li, k): &Copper| {
            let q = &layers[*li].obs[*k as usize].poly;
            (0..q.len()).map(|i| point_segment(p, q[i], q[(i + 1) % q.len()])).fold(f64::INFINITY, min)
        };
        let far = parts.iter().map(|part| sites.iter().map(|p| part.iter().map(|x| gap(*p, x)).fold(f64::INFINITY, min)).collect()).collect();
        let part_of = parts.iter().enumerate().flat_map(|(i, part)| part.iter().map(move |x| (*x, i))).collect();
        Net { conns, widths, parts, part_of, sites, far, told }
    }
}

impl Weave {
    pub fn net_of(&self, c: i32) -> Option<&Net> { self.in_net[c as usize].map(|n| &self.nets[n]) }
    /// The connections that may move: those of the nets that were handed over.
    pub fn movable(&self) -> Vec<i32> { (0..self.conns.len() as i32).filter(|c| self.in_net[*c as usize].is_some()).collect() }

    /// The other connections with a wire that ends on a via of this one.
    pub fn hanging(&self, name: i32) -> Vec<i32> {
        let mut on = vec![];
        for via in &self.b.planted[name as usize] {
            for (l, p) in self.b.layers.iter().zip(&via.planted) {
                for (wid, ..) in l.ends.get(&p.k).into_iter().flatten().filter_map(|e| l.outs.get(e)).flatten() {
                    let c = l.wire(*wid).conn;
                    if c != name && !on.contains(&c) { on.push(c) }
                }
            }
        }
        on.sort_unstable();
        on
    }

    /// The pieces of a net, in the order of their first parts.
    fn pieces(&self, net: &Net) -> Vec<Piece> {
        let (np, there): (usize, Vec<i32>) = (net.parts.len(), net.conns.iter().copied().filter(|c| self.is_in(*c)).collect());
        // the parts, then the connections that are in: each the number of the first one it hangs together with so far
        let mut with: Vec<usize> = (0..np + there.len()).collect();
        for (j, c) in there.iter().enumerate() {
            for (li, wid) in &self.b.wires[*c as usize] {
                let l = &self.b.layers[*li];
                let path = &l.wire(*wid).path;
                for k in [path[0], path[path.len() - 1]].into_iter().flat_map(|e| l.coppers_at(e)) {
                    let on = net.part_of.get(&(*li, k)).copied().or_else(|| there.iter().position(|d| Some(d) == self.b.soft[*li].get(&k)).map(|i| np + i));
                    let Some(on) = on else { continue };
                    let (a, b) = (with[on].min(with[np + j]), with[on].max(with[np + j]));
                    if a != b { for x in &mut with { if *x == b { *x = a } } }
                }
            }
        }
        (0..np).filter(|i| with[*i] == *i).map(|i| {
            let parts: Vec<usize> = (0..np).filter(|p| with[*p] == i).collect();
            let vias: Vec<_> = there.iter().enumerate().filter(|(j, _)| with[np + j] == i).flat_map(|(_, c)| &self.b.planted[*c as usize]).collect();
            let copper = parts.iter().flat_map(|p| net.parts[*p].iter().copied()).chain(vias.iter().flat_map(|v| v.planted.iter().enumerate().map(|(li, p)| (li, p.k)))).collect();
            Piece { copper, parts, vias: vias.iter().map(|v| v.at).collect() }
        }).collect()
    }

    /// The connections still wanted: of a net's that are out as many as it has pieces less one (the others would close a
    /// loop), and any other that is out.
    pub fn missing(&self) -> Vec<i32> {
        let mut out: Vec<i32> = self.out().into_iter().filter(|c| self.in_net[*c as usize].is_none()).collect();
        for net in &self.nets {
            let gone: Vec<i32> = net.conns.iter().copied().filter(|c| !self.is_in(*c)).collect();
            if !gone.is_empty() { out.extend(&gone[..gone.len().min(self.pieces(net).len() - 1)]) }
        }
        out.sort_unstable();
        out
    }

    /// A connection that is out gets its ends: one piece of its net, any of them, and all the others; and the places for a
    /// via that lie best between the two. False: the net is in one piece, and the connection is not wanted.
    pub fn aim(&mut self, c: i32, rng: &mut Rng) -> bool {
        let Some(n) = self.in_net[c as usize] else { return true };
        let net = &self.nets[n];
        let mut pieces = self.pieces(net);
        if pieces.len() < 2 { return false }
        let one = pieces.remove(rng.below(pieces.len()));
        let gap = |piece: &Piece, j: usize| piece.parts.iter().map(|i| net.far[*i][j]).chain(piece.vias.iter().map(|v| dist(*v, net.sites[j]))).fold(f64::INFINITY, min);
        let mut sites: Vec<(f64, P)> = net.sites.iter().enumerate().map(|(j, p)| (gap(&one, j) + pieces.iter().map(|q| gap(q, j)).fold(f64::INFINITY, min), *p)).collect();
        sites.sort_by(|a, b| a.0.total_cmp(&b.0));
        sites.truncate(net.told);
        let conn = &mut self.conns[c as usize];
        (conn.src, conn.dst) = (one.copper, pieces.into_iter().flat_map(|q| q.copper).collect());
        if let Some(d) = &mut conn.drill { d.sites = sites.into_iter().map(|s| s.1).collect() }
        true
    }
}

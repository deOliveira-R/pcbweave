//! The mesh changed under the wires: `topo/remesh.py`, move for move (what each move does is told there).
use crate::board::{Bands, CENTRE, E, Layer, NONE, Name, Ob, Region, Wire, X, crosses, in_circle, key, new_stamp, nm, on_segment, orient, site_name};
use crate::num::P;
use std::sync::Arc;

/// Why a move cannot be made here (Python's ValueError): the board is as it was before the move.
pub struct No;
type Try<T> = Result<T, No>;

/// One pass of a wire through the patch: its crossings i0 < i1 stay, `inner` goes between them.
struct Pass { wid: u32, i0: u32, i1: u32, inner: Vec<u32> }
type Order = Vec<(usize, usize)>;

#[derive(Clone)]
pub struct Planted { pub k: u32, pub centre: u32, pub corners: Vec<u32> }

fn rewire(l: &mut Layer, dead: &[u32], passes: &[Pass], orders: Vec<(u32, Order)>) {
    let mut wids: Vec<u32> = passes.iter().map(|p| p.wid).collect();
    wids.sort_unstable();
    wids.dedup();
    let mut at: Vec<Vec<u32>> = passes.iter().map(|p| vec![0; p.inner.len()]).collect();
    let mut moved: Vec<Vec<u32>> = vec![]; // per wire: old crossing -> new (NONE: gone)
    let mut olds = vec![];
    for wid in &wids {
        let w = l.wire(*wid).clone();
        let mut mine: Vec<usize> = (0..passes.len()).filter(|n| passes[*n].wid == *wid).collect();
        mine.sort_by_key(|n| (passes[*n].i0, passes[*n].i1));
        let (mut path, mut new, mut i) = (vec![], vec![NONE; w.path.len()], 0);
        for n in mine {
            let p = &passes[n];
            assert!(p.i0 >= i && p.i1 > p.i0, "remesh: passes of wire {wid} overlap");
            for j in i..=p.i0 { new[j as usize] = path.len() as u32; path.push(w.path[j as usize]) }
            for (k, e) in p.inner.iter().enumerate() { at[n][k] = path.len() as u32; path.push(*e) }
            i = p.i1;
        }
        for j in i..w.path.len() as u32 { new[j as usize] = path.len() as u32; path.push(w.path[j as usize]) }
        moved.push(new);
        olds.extend_from_slice(&w.path);
        l.wires[*wid as usize] = Some(Arc::new(Wire { path, ..w }));
    }
    for e in dead { l.cross[*e as usize].clear() }
    olds.sort_unstable();
    olds.dedup();
    for e in olds {
        l.cross[e as usize].retain_mut(|x| match wids.binary_search(&x.0) {
            Ok(m) => { x.1 = moved[m][x.1 as usize]; x.1 != NONE }
            Err(_) => true,
        });
    }
    for (e, seq) in orders { if !seq.is_empty() { let xs = seq.iter().map(|(n, k)| (passes[*n].wid, at[*n][*k])).collect(); l.set_cross(e, xs) } }
    l.sweep();
}

/// (wire, i0, i1, does it go from x to its mate).
fn pass(l: &Layer, t: u32, x: X) -> (u32, u32, u32, bool) {
    let m = l.mate(t, x).filter(|m| m.1.abs_diff(x.1) == 1).expect("remesh: a crossing does not pass through its triangle");
    (x.0, x.1.min(m.1), x.1.max(m.1), x.1 < m.1)
}
fn id(l: &Layer, u: u32, v: u32) -> u32 { l.eid[&key(u, v)] }
fn at(l: &Layer, t: u32, v: u32) -> usize { l.tris[t as usize].iter().position(|x| *x == v).unwrap() }

pub fn split(l: &mut Layer, t: u32, region: Region, xy: P) -> Try<u32> {
    if !l.holds(t, nm(xy)) { return Err(No) }
    let bands = l.bands(t, None);
    let through: [Vec<_>; 3] = [0, 1, 2].map(|c| bands[c].iter().map(|x| pass(l, t, *x)).collect());
    let q = l.tris[t as usize];
    let v = l.add_point(xy);
    l.drop_tri(t);
    for k in 0..3 { l.add_tri([q[k], q[(k + 1) % 3], v]); }
    let spokes = q.map(|c| id(l, v, c));
    let (mut passes, mut orders, mut far): (Vec<Pass>, [Order; 3], [Vec<(usize, bool)>; 3]) = (vec![], Default::default(), Default::default());
    for c in 0..3 {
        let near = if region.0 as usize != c { bands[c].len() } else { region.1 as usize };
        for (k, (wid, i0, i1, forward)) in through[c].iter().copied().enumerate() {
            let inner = if k < near { orders[c].push((passes.len(), 0)); vec![spokes[c]] } else {
                far[c].push((passes.len(), forward));
                let (a, b) = (spokes[(c + 1) % 3], spokes[(c + 2) % 3]);
                if forward { vec![a, b] } else { vec![b, a] }
            };
            passes.push(Pass { wid, i0, i1, inner });
        }
    }
    for c in 0..3 {
        for (n, forward) in far[c].iter().rev() {
            orders[(c + 1) % 3].push((*n, if *forward { 0 } else { 1 }));
            orders[(c + 2) % 3].push((*n, if *forward { 1 } else { 0 }));
        }
    }
    rewire(l, &[], &passes, spokes.into_iter().zip(orders).collect());
    Ok(v)
}

pub fn split_side(l: &mut Layer, u: u32, v: u32, slot: usize, xy: P) -> Try<u32> {
    let (Some(t1), Some(t2)) = (l.side(u, v), l.side(v, u)) else { return Err(No) };
    let p = nm(xy);
    if l.is_forced(u, v) || !l.free(t1) || !l.free(t2) || orient(l.pts[u as usize], l.pts[v as usize], p) != 0 { return Err(No) }
    let on = l.on_side(u, v);
    let (x, y) = l.opposite(u, v);
    let apex = [x, y];
    let round_apex = [(t1, x), (t2, y)].map(|(t, a)| { let b = l.bands(t, None); b[at(l, t, a)].iter().map(|x| pass(l, t, *x)).collect::<Vec<_>>() });
    let e = id(l, u, v);
    let rims = apex.map(|a| (id(l, u, a), id(l, v, a)));
    let i = l.add_point(xy);
    if !on_segment(l.pts[u as usize], l.pts[v as usize], l.pts[i as usize]) { return Err(No) }
    l.drop_tri(t1);
    l.drop_tri(t2);
    for t in [[u, i, x], [i, v, x], [v, i, y], [i, u, y]] { l.add_tri(t); }
    let (lo, hi, spoke) = (id(l, u, i), id(l, i, v), apex.map(|a| id(l, i, a)));
    let (mut passes, mut on_lo, mut on_hi, mut on_spoke): (Vec<Pass>, Order, Order, [Order; 2]) = (vec![], vec![], vec![], Default::default());
    let mut family: [Vec<(usize, usize, bool)>; 2] = Default::default(); // (place on u-v, pass, at the end of its inner)
    for (place, x) in on.iter().enumerate() {
        let path = &l.wire(x.0).path;
        let j = x.1 as usize;
        let half = if place < slot { lo } else { hi };
        let mut inner = vec![half];
        for (end, n) in [(false, path[j - 1]), (true, path[j + 1])] {
            let side = (0..2).find(|k| n == rims[*k].0 || n == rims[*k].1).unwrap();
            if (n == rims[side].0) != (place < slot) {
                inner.insert(if end { inner.len() } else { 0 }, spoke[side]);
                family[side].push((place, passes.len(), end));
            }
        }
        let k = inner.iter().position(|e| *e == half).unwrap();
        if place < slot { on_lo.push((passes.len(), k)) } else { on_hi.push((passes.len(), k)) }
        passes.push(Pass { wid: x.0, i0: x.1 - 1, i1: x.1 + 1, inner });
    }
    on_hi.reverse(); // (stored from v, the smaller index)
    if u > i { unreachable!("a new point has the largest index") }
    for side in 0..2 {
        for (wid, i0, i1, _) in &round_apex[side] {
            on_spoke[side].push((passes.len(), 0));
            passes.push(Pass { wid: *wid, i0: *i0, i1: *i1, inner: vec![spoke[side]] });
        }
        let mut mine = std::mem::take(&mut family[side]);
        mine.sort_by_key(|m| (m.0, m.1));
        if mine.iter().any(|m| m.0 >= slot) { mine.reverse() }
        for (_, n, end) in mine { on_spoke[side].push((n, if end { passes[n].inner.len() - 1 } else { 0 })) }
    }
    let [s0, s1] = on_spoke;
    rewire(l, &[e], &passes, vec![(lo, on_lo), (hi, on_hi), (spoke[0], s0), (spoke[1], s1)]);
    Ok(i)
}

pub fn flip(l: &mut Layer, u: u32, v: u32) -> (u32, u32) {
    let (t1, t2) = (l.side(u, v).unwrap(), l.side(v, u).unwrap());
    assert!(l.free(t1) && l.free(t2), "flip: not between two free triangles");
    let (c, d) = l.opposite(u, v);
    let old = id(l, u, v);
    let (b1, b2) = (l.bands(t1, None), l.bands(t2, None));
    let mut passes: Vec<(u32, u32, u32, bool)> = b1[at(l, t1, c)].iter().map(|x| { let p = pass(l, t1, *x); (p.0, p.1, p.2, true) }).collect();
    let mut order: Vec<usize> = (0..passes.len()).collect();
    let (uc, cv, vd, du) = (id(l, u, c), id(l, c, v), id(l, v, d), id(l, d, u));
    let mut through: Vec<(usize, u32, X)> = vec![];
    for x in &l.cross[old as usize] {
        let path = &l.wire(x.0).path;
        let i = x.1 as usize;
        assert!(i > 0 && i + 1 < path.len(), "flip: a wire ends on a side between free triangles");
        let (before, after) = (path[i - 1], path[i + 1]);
        let in1 = |e: u32| e == uc || e == cv;
        assert!(in1(before) != in1(after), "flip: a crossing does not pass from one triangle to the other");
        let (a1, a2) = if in1(before) { (before, after) } else { (after, before) };
        let straight = (a1 == uc) != (a2 == du);
        if straight { through.push((passes.len(), a1, *x)) }
        passes.push((x.0, x.1 - 1, x.1 + 1, straight));
    }
    let _ = vd;
    if let Some((_, a1, _)) = through.first().copied() {
        assert!(through.iter().all(|t| t.1 == a1), "flip: wires cross inside the triangles of a side");
        let es = l.edges[a1 as usize];
        let rank: Vec<X> = l.on_side(c, if es.1 == c { es.0 } else { es.1 });
        let mut by: Vec<(usize, usize)> = through.iter().map(|(n, _, x)| {
            let y = (x.0, if l.wire(x.0).path[x.1 as usize - 1] == a1 { x.1 - 1 } else { x.1 + 1 });
            (rank.iter().position(|z| *z == y).unwrap(), *n)
        }).collect();
        by.sort_unstable();
        order.extend(by.iter().map(|b| b.1));
    }
    let base = passes.len();
    passes.extend(b2[at(l, t2, d)].iter().map(|x| { let p = pass(l, t2, *x); (p.0, p.1, p.2, true) }));
    order.extend((base..passes.len()).rev());
    l.drop_tri(t1);
    l.drop_tri(t2);
    l.add_tri([u, d, c]);
    l.add_tri([d, v, c]);
    let new = id(l, c, d);
    let passes: Vec<Pass> = passes.into_iter().map(|(wid, i0, i1, s)| Pass { wid, i0, i1, inner: if s { vec![new] } else { vec![] } }).collect();
    if c > d { order.reverse() }
    rewire(l, &[old], &passes, vec![(new, order.into_iter().map(|n| (n, 0)).collect())]);
    (c, d)
}

fn pairs(ring: &[u32]) -> Vec<E> { (0..ring.len()).map(|k| (ring[k], ring[(k + 1) % ring.len()])).collect() }

fn tidy(l: &mut Layer, v: u32) {
    let mut stack = pairs(&l.around(v));
    while let Some((a, b)) = stack.pop() {
        let Some(t) = l.side(v, a) else { continue };
        if !l.tris[t as usize].contains(&b) || !l.can_flip(a, b) { continue }
        let d = l.opposite(a, b).1;
        let free = |u, v| l.free(l.side(u, v).unwrap());
        let p = |i: u32| l.pts[i as usize];
        if !(free(a, b) && free(b, a)) || in_circle(p(v), p(a), p(b), p(d)) <= 0 { continue }
        flip(l, a, b);
        stack.extend([(a, d), (d, b)]);
    }
}

/// (u, v) when point i has four sides and lies in line between two opposite ones.
fn in_line(l: &Layer, i: u32, ring: &[u32]) -> Option<E> {
    if ring.len() != 4 { return None }
    let p = |i: u32| l.pts[i as usize];
    [(ring[0], ring[2]), (ring[1], ring[3])].into_iter().find(|(u, v)| on_segment(p(*u), p(*v), p(i)))
}

pub fn erase(l: &mut Layer, v: u32) {
    let (ring, line) = loop {
        let ring = l.around(v);
        let line = in_line(l, v, &ring);
        if ring.len() == 3 || line.is_some() { break (ring, line) }
        let x = *ring.iter().find(|x| l.can_flip(v, **x)).expect("erase: no side of the point can be turned");
        flip(l, v, x);
    };
    let mut spokes: Vec<(E, u32)> = ring.iter().map(|x| (key(v, *x), id(l, v, *x))).collect();
    spokes.sort_unstable();
    let is_spoke = |e: u32| spokes.iter().any(|s| s.1 == e);
    let k = line.map(|li| ring.iter().position(|x| *x == li.0).unwrap()).unwrap_or(0);
    let far = |h: usize| ring[(k + if h == 0 { 1 } else { 3 }) % 4];
    // which side of the line a rim side of the four triangles is on
    let hand: Vec<(u32, usize)> = line.map_or(vec![], |li| (0..2).flat_map(|h| [(id(l, li.0, far(h)), h), (id(l, li.1, far(h)), h)]).collect());
    let hand = |e: u32| hand.iter().find(|x| x.0 == e).map(|x| x.1);
    let mut wids: Vec<u32> = spokes.iter().flat_map(|s| l.cross[s.1 as usize].iter().map(|x| x.0)).collect();
    wids.sort_unstable();
    wids.dedup();
    let halves = line.map(|li| (id(l, v, li.0), id(l, v, li.1)));
    let (mut passes, mut across): (Vec<(u32, u32, u32, bool)>, Vec<(usize, usize)>) = (vec![], vec![]);
    for wid in wids {
        // what is left of the wire with the point gone (told in Python): its crossings, LINE for one of the whole line
        const LINE: u32 = NONE;
        let path = &l.wire(wid).path;
        let (mut left, mut i): (Vec<(u32, usize)>, usize) = (vec![], 0);
        while i < path.len() {
            let mut j = i;
            while j < path.len() && is_spoke(path[j]) { j += 1 }
            let now = if j == i { i += 1; (path[i - 1], i - 1) } else {
                assert!(i > 0 && j < path.len(), "erase: wire {wid} ends at point {v}");
                let from = std::mem::replace(&mut i, j);
                let Some((near, beyond)) = halves else { continue };
                if hand(path[from - 1]).unwrap() == hand(path[j]).unwrap() { continue }
                let on: Vec<usize> = (from..j).filter(|n| path[*n] == near || path[*n] == beyond).collect();
                assert!(on.len() == 1, "erase: wire {wid} winds round point {v}");
                (LINE, on[0])
            };
            if left.last().is_some_and(|x| x.0 == now.0) { left.pop(); } else { left.push(now) }
        }
        assert!(left.first().is_some_and(|x| x.1 == 0) && left.last().is_some_and(|x| x.1 == path.len() - 1), "erase: wire {wid} ends at point {v}");
        let (mut i0, mut over) = (0, false);
        for (e, i) in &left[1..] {
            if *e == LINE {
                let (li, near) = (line.unwrap(), halves.unwrap().0);
                let place = |u, w| l.on_side(u, w).iter().position(|y| *y == (wid, *i as u32)).unwrap();
                across.push((if path[*i] == near { place(li.0, v) } else { l.cross[near as usize].len() + place(v, li.1) }, passes.len()));
                over = true;
                continue;
            }
            if over || *i != i0 + 1 { passes.push((wid, i0 as u32, *i as u32, over)) }
            (i0, over) = (*i, false);
        }
    }
    let tris: Vec<u32> = ring.iter().map(|x| l.side(v, *x).unwrap()).collect();
    for t in tris { l.drop_tri(t) }
    let mut orders = vec![];
    let mut back = NONE;
    if let Some((a, b)) = line {
        l.add_tri([a, far(0), b]);
        l.add_tri([b, far(1), a]);
        back = id(l, a, b);
        across.sort_unstable();
        let mut seq: Order = across.iter().map(|x| (x.1, 0)).collect();
        if a > b { seq.reverse() }
        orders.push((back, seq));
    } else { l.add_tri([ring[0], ring[1], ring[2]]); }
    let dead: Vec<u32> = spokes.iter().map(|s| s.1).collect();
    let passes: Vec<Pass> = passes.into_iter().map(|(wid, i0, i1, o)| Pass { wid, i0, i1, inner: if o { vec![back] } else { vec![] } }).collect();
    rewire(l, &dead, &passes, orders);
}

/// The sides the segment u-v crosses, in order from u (`Mesh._crossed`).
fn crossed(l: &Layer, u: u32, v: u32) -> Try<Vec<E>> {
    let p = |i: u32| l.pts[i as usize];
    let mut start = None;
    for b in l.around(u) {
        let Some(t) = l.side(u, b) else { continue };
        let c = l.third(t, u, b);
        let (ob, oc) = (orient(p(u), p(v), p(b)), orient(p(u), p(v), p(c)));
        if ob == 0 || oc == 0 {
            let on = if ob == 0 { b } else { c };
            if on != v && on_segment(p(u), p(v), p(on)) { return Err(No) }
        }
        if ob < 0 && 0 < oc { start = Some((b, c)); break }
    }
    let mut out = vec![start.ok_or(No)?];
    loop {
        let (a, b) = out[out.len() - 1];
        let w = l.third(l.side(b, a).expect("crossed: the mesh ends"), a, b);
        if w == v { return Ok(out) }
        let o = orient(p(u), p(v), p(w));
        if o == 0 { return Err(No) }
        out.push(if o > 0 { (a, w) } else { (w, b) });
    }
}

fn force(l: &mut Layer, u: u32, v: u32) -> Try<()> {
    if !l.has_side(u, v) {
        let mut queue: std::collections::VecDeque<E> = crossed(l, u, v)?.into();
        let mut guard = 0;
        while let Some((a, b)) = queue.pop_front() {
            if l.can_flip(a, b) && l.free(l.side(a, b).unwrap()) && l.free(l.side(b, a).unwrap()) {
                let (c, d) = flip(l, a, b);
                let p = |i: u32| l.pts[i as usize];
                if key(c, d) != key(u, v) && crosses(p(u), p(v), p(c), p(d)) { queue.push_back((c, d)) }
                guard = 0;
            } else {
                queue.push_back((a, b));
                guard += 1;
                if guard > queue.len() + 1 { return Err(No) }
            }
        }
    }
    l.force_side(u, v, true);
    Ok(())
}

fn put(l: &mut Layer, c: u32, xy: P) -> Try<u32> {
    let p = nm(xy);
    let pt = |l: &Layer, i: u32| l.pts[i as usize];
    let (mut t, mut u, mut v, mut bands): (u32, u32, u32, Bands);
    loop {
        let ring = l.around(c);
        let pc = pt(l, c);
        for a in &ring {
            let pa = pt(l, *a);
            let dot = (pa.0 - pc.0) as i128 * (p.0 - pc.0) as i128 + (pa.1 - pc.1) as i128 * (p.1 - pc.1) as i128;
            if orient(pc, pa, p) == 0 && dot > 0 { return split_side(l, c, *a, 0, xy) }
        }
        (u, v) = pairs(&ring).into_iter().find(|(u, v)| orient(pc, pt(l, *u), p) > 0 && orient(pt(l, *v), pc, p) > 0).ok_or(No)?;
        t = l.side(c, u).unwrap();
        bands = l.bands(t, None);
        let beyond = orient(pt(l, u), pt(l, v), p);
        let i = at(l, t, c);
        if beyond > 0 { return split(l, t, (i as u8, 0), xy) }
        if bands[i].is_empty() { break }
        if beyond == 0 || !(l.can_flip(u, v) && l.free(l.side(u, v).unwrap()) && l.free(l.side(v, u).unwrap())) { return Err(No) }
        flip(l, u, v);
    }
    let mut region = (CENTRE, 0);
    loop {
        let q = l.slot(at(l, t, u), region, &bands).ok_or(No)?;
        if orient(pt(l, u), pt(l, v), p) == 0 { return split_side(l, u, v, q as usize, xy) }
        let t2 = l.side(v, u).filter(|t| l.free(*t)).ok_or(No)?;
        let total = l.cross[id(l, u, v) as usize].len() as u32;
        let i2 = at(l, t2, v);
        (t, bands) = (t2, l.bands(t2, None));
        region = l.region(i2, total - q, &bands);
        let w = l.tris[t as usize][(i2 + 2) % 3];
        let (o1, o2, side) = (orient(pt(l, u), pt(l, w), p), orient(pt(l, w), pt(l, v), p), orient(pt(l, c), p, pt(l, w)));
        if o1 > 0 && o2 > 0 { return split(l, t, region, xy) }
        if side == 0 && o1 * o2 != 0 { return Err(No) }
        (u, v) = if if o1 * o2 == 0 { o1 == 0 } else { side > 0 } { (u, w) } else { (w, v) };
    }
}

pub fn plant(l: &mut Layer, ob: Ob, region: Region) -> Option<Planted> {
    let centre = ob.core[0];
    let t = l.locate(nm(centre));
    if !l.free(t) || !l.holds(t, nm(centre)) { return None }
    l.stamp = new_stamp();
    let c = split(l, t, region, centre).ok()?;
    tidy(l, c);
    let (mut corners, mut forced): (Vec<u32>, Vec<E>) = (vec![], vec![]);
    let done = (|| -> Try<()> {
        for xy in &ob.poly {
            let q = put(l, c, *xy)?;
            corners.push(q);
            if !l.has_side(c, q) { force(l, c, q)?; l.force_side(c, q, false) }
        }
        for (u, v) in pairs(&corners) { force(l, u, v)?; forced.push((u, v)) }
        let (mut a, mut b) = (l.around(c), corners.clone());
        a.sort_unstable();
        b.sort_unstable();
        let empty = |u, v| l.cross[id(l, u, v) as usize].is_empty();
        if a != b || !forced.iter().all(|(u, v)| empty(*u, *v)) || !corners.iter().all(|q| empty(c, *q)) { return Err(No) }
        Ok(())
    })();
    if done.is_err() {
        for (u, v) in forced { l.force_side(u, v, false) }
        for q in corners.iter().rev() { erase(l, *q) }
        erase(l, c);
        return None;
    }
    let name: Name = site_name(centre);
    for q in &corners { l.names.insert(*q, name); }
    Some(Planted { k: l.adopt(ob, c, &corners), centre: c, corners })
}

pub fn uproot(l: &mut Layer, p: &Planted) {
    let sides = pairs(&p.corners);
    for (u, v) in &sides { assert!(!l.outs.contains_key(&id(l, *u, *v)), "uproot: a wire ends on obstacle {}", p.k) }
    l.stamp = new_stamp();
    l.disown(p.k, p.centre, &p.corners);
    for q in &p.corners { l.names.remove(q); }
    for (u, v) in &sides { l.force_side(*u, *v, false) }
    for q in &p.corners { erase(l, *q) }
    erase(l, p.centre);
}

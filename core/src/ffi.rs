//! The core as Python sees it (`compiled.py`; the router: `topo/core.py`, the placer: `placer/search.py`): a board handed over as
//! JSON (numbers come back exactly), calls by name.
use crate::board::{E, Layer, Name, Named, Ob, Owner};
use crate::nets::{Copper, Net};
use crate::num::P;
use crate::weave::{Conn, Drill, Weave};
use serde::Deserialize;
use serde_json::{Value, json};
use std::ffi::{CString, c_char};
use std::panic::{AssertUnwindSafe, catch_unwind};

#[derive(Deserialize)]
struct RawOb { poly: Vec<P>, net: i32, cl: f64, copper: bool, core: Vec<P>, grow: f64, also: Vec<i32> }
impl From<RawOb> for Ob { fn from(o: RawOb) -> Ob { Ob::new(o.poly, o.net, o.cl, o.copper, o.core, o.grow, o.also) } }
#[derive(Deserialize)]
struct RawLayer {
    points: Vec<(i64, i64)>, xy: Vec<P>, n: u32, tris: Vec<[u32; 3]>, solid: Vec<Option<Vec<i32>>>, forced: Vec<E>, spoke: Vec<u32>,
    obs: Vec<RawOb>, rims: Vec<RawOb>, own: Vec<Vec<(i32, Option<P>, f64)>>, ends: Vec<(u32, Vec<E>)>,
    wires: Vec<(u32, i32, i32, f64, f64, Vec<E>)>, cross: Vec<(E, Vec<(u32, u32)>)>, next: u32,
}
#[derive(Deserialize)]
struct RawDrill { sites: Vec<P>, radius: f64, clearance: f64, shapes: Vec<RawOb> }
#[derive(Deserialize)]
struct RawConn { net: i32, width: f64, clearance: f64, src: Vec<(usize, u32)>, dst: Vec<(usize, u32)>, drill: Option<RawDrill> }
/// `sites`: how many of its places for a via one search is told of.
#[derive(Deserialize)]
struct RawNet { conns: Vec<i32>, parts: Vec<Vec<Copper>>, widths: Vec<f64>, sites: usize }
#[derive(Deserialize)]
struct Raw { layers: Vec<RawLayer>, conns: Vec<RawConn>, nets: Vec<RawNet> }

impl From<RawLayer> for Layer {
    fn from(r: RawLayer) -> Layer {
        let own = r.own.into_iter().map(|o| o.into_iter().map(|(k, root, proud)| Owner { k, root, proud }).collect()).collect();
        let mut l = Layer::new(r.points, r.xy, r.n, &r.tris, r.solid, &r.forced, r.spoke, r.obs.into_iter().map(Ob::from).collect(),
            r.rims.into_iter().map(Ob::from).collect(), own, r.ends);
        l.take_wires(r.next, r.wires, r.cross);
        l
    }
}
fn name(n: &Name) -> Value {
    match n { Name::Point(v) => json!(v), Name::Any => json!("any"), Name::Wall(a, b) => json!({"wall": [a, b]}), Name::Site(x, y) => json!([f64::from_bits(*x), f64::from_bits(*y)]) }
}
fn layer(l: &Layer) -> Value {
    let ob = |o: &Ob| json!([o.poly, o.net, o.cl, o.core, o.grow, o.gone]);
    let live: Vec<usize> = (0..l.tris.len()).filter(|t| l.tris[*t][0] != crate::board::NONE).collect();
    let es = |e: &u32| l.edges[*e as usize];
    json!({
        "points": l.pts, "xy": l.xy, "spoke": l.spoke,
        "own": l.own.iter().map(|o| o.as_deref().unwrap_or(&[]).iter().map(|o| json!([o.k, o.root, o.proud])).collect::<Vec<_>>()).collect::<Vec<_>>(),
        "tris": live.iter().map(|t| json!([l.tris[*t], l.solid[*t].as_deref()])).collect::<Vec<_>>(),
        "forced": (0..l.edges.len()).filter(|e| l.forced[*e]).map(|e| l.edges[e]).collect::<Vec<_>>(),
        "planted": l.obs[l.first..].iter().map(|o| ob(o)).collect::<Vec<_>>(),
        "ends": l.ends.iter().map(|(k, v)| json!([k, v.iter().map(es).collect::<Vec<_>>()])).collect::<Vec<_>>(),
        "cross": l.crossed().iter().map(|e| json!([es(e), l.cross[*e as usize]])).collect::<Vec<_>>(),
        "wires": l.wires.iter().enumerate().filter_map(|(i, w)| w.as_ref().map(|w| json!([i, w.net, w.conn, w.width, w.clearance, w.path.iter().map(es).collect::<Vec<_>>()]))).collect::<Vec<_>>(),
        "next": l.wires.len(),
        "outs": l.outs.iter().map(|(e, o)| json!([es(e), o])).collect::<Vec<_>>(),
        "history": l.history.iter().map(|(n, v)| match n {
            Named::Side(a, b) => json!(["side", name(a), name(b), null, v]), Named::Cut(a, b) => json!(["cut", name(a), name(b), null, v]),
            Named::Corner(t, c) => json!(["corner", t, c, null, v]), Named::At(m, a, b) => json!(["at", name(m), name(a), name(b), v]) }).collect::<Vec<_>>(),
        "blocked": l.blocked.iter().map(|((n, a, b), v)| json!([n, name(a), name(b), v])).collect::<Vec<_>>(),
        "names": l.names.iter().map(|(v, n)| json!([v, name(n)])).collect::<Vec<_>>(),
        "rips": l.rips.iter().collect::<Vec<_>>(), "present": l.present, "cuts": l.cuts,
    })
}
/// The board for Python. Of a layer only the fields that changed since they were last told: Python keeps the others
/// (most calls change little, and a whole board is some MB of text to write and to read).
fn state(w: &Weave) -> Value {
    let mut told = w.told.borrow_mut();
    let layers: Vec<Value> = w.b.layers.iter().zip(told.iter_mut()).map(|(l, told)| {
        let Value::Object(mut fields) = layer(l) else { unreachable!() };
        fields.retain(|k, v| {
            let now = v.to_string();
            if told.get(k) == Some(&now) { return false }
            told.insert(k.clone(), now);
            true
        });
        Value::Object(fields)
    }).collect();
    json!({
        "layers": layers, "wires": w.b.wires,
        "planted": w.b.planted.iter().map(|vs| vs.iter().map(|v| json!([v.at, v.radius, v.planted.iter().map(|p| json!([p.k, p.centre, p.corners])).collect::<Vec<_>>()])).collect::<Vec<_>>()).collect::<Vec<_>>(),
        "dear": w.dear.iter().map(|((x, y), v)| json!([f64::from_bits(*x), f64::from_bits(*y), v])).collect::<Vec<_>>(),
        "widths": w.b.widths, "rips": w.rips, "rounds": w.rounds, "work": w.work(),
    })
}

#[derive(Deserialize)]
struct Call { call: String, #[serde(default)] slack: f64, #[serde(default)] name: i32, #[serde(default)] width: f64, #[serde(default)] watch: bool,
    #[serde(default)] seed: u64, #[serde(default)] first: u64, #[serde(default)] most: u64 }
pub type Log = extern "C" fn(*const c_char);
/// What is said across the border: raised with every change of it, here and in `compiled.py` (`PROTOCOL`).
pub const PROTOCOL: u32 = 12;

fn call(w: &mut Weave, c: Call, log: Log) -> Value {
    let watch = c.watch;
    w.log = Box::new(move |w, m| {
        let m = json!({"message": m, "state": watch.then(|| state(w))}).to_string();
        log(CString::new(m).unwrap().as_ptr());
    });
    match c.call.as_str() {
        "state" => state(w),
        "out" => json!(w.out()),
        "take_out" => { w.take_out(c.name, false); Value::Null }
        "place" => json!(w.place(c.name, true)),
        "fill" => json!(w.fill(c.slack, &mut |_, _| true)),
        "legal" => json!(w.legal(c.slack)),
        "in_the_way" => json!(w.in_the_way(c.name)),
        "set_width" => { w.b.widths[c.name as usize] = c.width; Value::Null }
        "widen" => json!(w.widen(c.name, c.width, c.slack)),
        "improve" => json!(w.improve(c.slack, c.seed, c.first, c.most)),
        "missing" => json!(w.missing()),
        "lines" => json!(w.lines()),
        x => panic!("no call {x}"),
    }
}

fn give(v: Value, n: *mut usize) -> *mut u8 {
    let b = v.to_string().into_bytes().into_boxed_slice();
    unsafe { *n = b.len() }
    Box::into_raw(b) as *mut u8
}
fn caught(e: Box<dyn std::any::Any + Send>) -> String {
    e.downcast_ref::<String>().cloned().or_else(|| e.downcast_ref::<&str>().map(|s| s.to_string())).unwrap_or_else(|| "the core stopped".into())
}

/// # Safety
/// `p` points to `n` bytes of JSON.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn weave_new(p: *const u8, n: usize) -> *mut Weave {
    let raw: Raw = match serde_json::from_slice(unsafe { std::slice::from_raw_parts(p, n) }) { Ok(r) => r, Err(e) => { eprintln!("weave_new: {e}"); return std::ptr::null_mut() } };
    let widths = raw.conns.iter().map(|c| c.width).collect();
    let conns: Vec<Conn> = raw.conns.into_iter().map(|c| Conn {
        net: c.net, clearance: c.clearance, src: c.src, dst: c.dst,
        drill: c.drill.map(|d| Drill { sites: d.sites, radius: d.radius, clearance: d.clearance, shapes: d.shapes.into_iter().map(Ob::from).collect() }),
    }).collect();
    let layers: Vec<Layer> = raw.layers.into_iter().map(Layer::from).collect();
    let nets = raw.nets.into_iter().map(|n| Net::new(n.conns, n.parts, n.widths, n.sites, &layers, &conns)).collect();
    Box::into_raw(Box::new(Weave::new(layers, conns, widths, nets)))
}
/// # Safety
/// `w` came from `weave_new`; `p` points to `n` bytes of JSON; the bytes returned go back to `weave_bytes_free`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn weave_call(w: *mut Weave, p: *const u8, n: usize, log: Log, out: *mut usize) -> *mut u8 {
    let c: Call = match serde_json::from_slice(unsafe { std::slice::from_raw_parts(p, n) }) { Ok(c) => c, Err(e) => return give(json!({"error": e.to_string()}), out) };
    let w = unsafe { &mut *w };
    match catch_unwind(AssertUnwindSafe(|| call(w, c, log))) { Ok(v) => give(json!({"ok": v}), out), Err(e) => give(json!({"error": caught(e)}), out) }
}
/// # Safety
/// The bytes came from `weave_call`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn weave_bytes_free(p: *mut u8, n: usize) { drop(unsafe { Box::from_raw(std::ptr::slice_from_raw_parts_mut(p, n)) }) }
/// # Safety
/// `w` came from `weave_new` and is not used again.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn weave_free(w: *mut Weave) { drop(unsafe { Box::from_raw(w) }) }
/// The border this library speaks (`PROTOCOL`).
#[unsafe(no_mangle)]
pub extern "C" fn weave_protocol() -> u32 { PROTOCOL }
/// The hash of the sources this library was built from (`build.rs`).
#[unsafe(no_mangle)]
pub extern "C" fn weave_sources() -> u64 { env!("PCBWEAVE_CORE_SOURCES").parse().unwrap() }

#[derive(Deserialize)]
struct GroundCall { #[serde(default)] sites: Option<crate::ground::Ask>, #[serde(default)] legal: Option<(crate::ground::Via, Vec<P>)> }
/// # Safety
/// `p` points to `n` bytes of JSON.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ground_new(p: *const u8, n: usize) -> *mut crate::ground::Ground {
    match serde_json::from_slice(unsafe { std::slice::from_raw_parts(p, n) }) {
        Ok(r) => Box::into_raw(Box::new(crate::ground::Ground::new(r))), Err(e) => { eprintln!("ground_new: {e}"); std::ptr::null_mut() } }
}
/// # Safety
/// `g` came from `ground_new`; `p` points to `n` bytes of JSON; the bytes returned go back to `weave_bytes_free`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ground_call(g: *mut crate::ground::Ground, p: *const u8, n: usize, out: *mut usize) -> *mut u8 {
    let c: GroundCall = match serde_json::from_slice(unsafe { std::slice::from_raw_parts(p, n) }) { Ok(c) => c, Err(e) => return give(json!({"error": e.to_string()}), out) };
    let g = unsafe { &mut *g };
    let done = catch_unwind(AssertUnwindSafe(|| match (c.sites, c.legal) {
        (Some(a), _) => json!(g.sites(&a)),
        (_, Some((via, at))) => json!(at.iter().map(|p| g.legal(*p, &via)).collect::<Vec<_>>()),
        _ => panic!("no call"),
    }));
    match done { Ok(v) => give(json!({"ok": v}), out), Err(e) => give(json!({"error": caught(e)}), out) }
}
/// # Safety
/// `g` came from `ground_new` and is not used again.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ground_free(g: *mut crate::ground::Ground) { drop(unsafe { Box::from_raw(g) }) }

#[derive(Deserialize)]
struct RawBuild { obs: Vec<RawOb>, rims: Vec<Vec<P>> }
/// A layer built from its obstacles (`lay::build`). The bytes returned go back to `weave_bytes_free`.
/// # Safety
/// `p` points to `n` bytes of JSON.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn layer_build(p: *const u8, n: usize, out: *mut usize) -> *mut u8 {
    let raw: RawBuild = match serde_json::from_slice(unsafe { std::slice::from_raw_parts(p, n) }) { Ok(r) => r, Err(e) => return give(json!({"error": e.to_string()}), out) };
    let obs: Vec<Ob> = raw.obs.into_iter().map(Ob::from).collect();
    match catch_unwind(AssertUnwindSafe(|| crate::lay::build(&obs, &raw.rims))) { Ok(v) => give(json!({"ok": v}), out), Err(e) => give(json!({"error": caught(e)}), out) }
}

#[derive(Deserialize)]
struct RawPlace { problem: crate::place::problem::Problem, ask: crate::place::run::Ask }
/// A run of the placer (`place::run`). The bytes returned go back to `weave_bytes_free`.
/// # Safety
/// `p` points to `n` bytes of JSON.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn place_run(p: *const u8, n: usize, out: *mut usize) -> *mut u8 {
    let raw: RawPlace = match serde_json::from_slice(unsafe { std::slice::from_raw_parts(p, n) }) { Ok(r) => r, Err(e) => return give(json!({"error": e.to_string()}), out) };
    match catch_unwind(AssertUnwindSafe(|| crate::place::run::run(raw.problem, &raw.ask))) { Ok(v) => give(json!({"ok": v}), out), Err(e) => give(json!({"error": caught(e)}), out) }
}

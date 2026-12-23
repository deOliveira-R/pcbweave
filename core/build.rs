//! Stamps the library with a hash of the sources it is built from, so that `pcbweave/compiled.py` can refuse a library in the
//! source tree that is older than the sources beside it. The same hash is reckoned there (`_sources`).
use std::{env, fs, path::Path};

const BASIS: u64 = 0xcbf29ce484222325;      // FNV-1a, 64 bits: its offset basis and prime
const PRIME: u64 = 0x100000001b3;

/// The sources in a folder and in those below it, named from `here`.
fn sources(here: &Path, folder: &str, found: &mut Vec<String>) {
    for f in fs::read_dir(here.join(folder)).unwrap().map(|f| f.unwrap()) {
        let name = format!("{folder}/{}", f.file_name().into_string().unwrap());
        if f.path().is_dir() { sources(here, &name, found) } else if name.ends_with(".rs") { found.push(name) }
    }
}

fn main() {
    let here = env::var("CARGO_MANIFEST_DIR").unwrap();
    let here = Path::new(&here);
    let mut names: Vec<String> = ["build.rs", "Cargo.toml", "Cargo.lock"].iter().map(|s| s.to_string()).collect();
    let mut src = Vec::new();
    sources(here, "src", &mut src);
    src.sort();
    names.extend(src);
    let mut h = BASIS;
    for name in &names {
        for b in name.bytes().chain(fs::read(here.join(name)).unwrap()) { h = (h ^ b as u64).wrapping_mul(PRIME) }
        println!("cargo:rerun-if-changed={name}");
    }
    println!("cargo:rerun-if-changed=src");
    println!("cargo:rustc-env=PCBWEAVE_CORE_SOURCES={h}");
}

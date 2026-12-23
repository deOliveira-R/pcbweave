"""Which library is taken for the compiled core (`pcbweave/compiled.py`)."""
import pytest

from pcbweave import compiled

BUILT = pytest.mark.skipif(not compiled.PLACES[1].exists(), reason="no core built in the source tree")


@BUILT
def test_a_core_not_built_from_the_sources_beside_it_is_refused(monkeypatch):
    monkeypatch.delenv(compiled.SWITCH, raising=False)
    monkeypatch.setattr(compiled, "PLACES", compiled.PLACES[1:] * 2)
    monkeypatch.setattr(compiled, "_lib", None)
    assert compiled.there()                                          # as built: the stamp is the hash of the sources
    monkeypatch.setattr(compiled, "_lib", None)
    monkeypatch.setattr(compiled, "_sources", lambda folder: 0)      # the sources changed since
    with pytest.raises(compiled.CoreError, match="not built from the sources"):
        compiled.there()


@BUILT
def test_a_core_that_was_named_is_taken_whatever_the_sources_are(monkeypatch):
    monkeypatch.setenv(compiled.SWITCH, str(compiled.PLACES[1]))
    monkeypatch.setattr(compiled, "_lib", None)
    monkeypatch.setattr(compiled, "_sources", lambda folder: 0)
    assert compiled.there()


@pytest.mark.skipif(not compiled.there(), reason="the compiled core is not built (cargo build --release in core/)")
def test_a_core_that_speaks_another_border_is_refused(monkeypatch):
    monkeypatch.setattr(compiled, "_lib", None)
    monkeypatch.setattr(compiled, "PROTOCOL", compiled.PROTOCOL + 1)
    with pytest.raises(compiled.CoreError, match="speaks border"):
        compiled.there()


def test_every_source_of_the_core_is_in_its_stamp(tmp_path):
    for name in ("build.rs", "Cargo.toml", "Cargo.lock", "src/lib.rs", "src/place/mod.rs"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(name)
    stamps = {compiled._sources(tmp_path)}
    for name in ("Cargo.toml", "src/lib.rs", "src/place/mod.rs"):
        (tmp_path / name).write_text("changed")
        stamps.add(compiled._sources(tmp_path))
    assert len(stamps) == 4

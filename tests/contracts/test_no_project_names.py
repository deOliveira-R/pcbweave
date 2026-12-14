"""No project names in the library code: part references, net names and board names live in board.toml, fixtures
and tests only. The names are the fixtures' own: every real board's parts and nets, the name of the intent it was
annotated from, and the name of its board file (with each run of two or more of its words: `a_b_c` gives `a_b`,
`b_c`, `a_b_c`). The package's data folders (technology and MCU pin files) are data, not code: they are not read."""
import pathlib
import re

from pcbweave import snapshot as S
from pcbweave.schemas import technology as T

from .conftest import FIXTURES, ROOT, read

MIN_WORDS = 2       # a board file name's single words (`main`, `board`) are ordinary words; runs of two or more are its name
DATA_FOLDERS = (T.PACKAGE_TECH_DIR, S.PIN_FILES)


def board_file_names(source_board):
    """The runs of words of a board file's name: "dir/a_b_c.kicad_pcb@rev ..." -> {a_b, b_c, a_b_c}."""
    words = pathlib.PurePath(source_board.split("@")[0].split()[0]).name.split(".")[0].split("_")
    return {"_".join(words[i:j]) for i in range(len(words)) for j in range(i + MIN_WORDS, len(words) + 1)}


def project_names():
    names = set()
    for f in sorted(FIXTURES.glob("*/snapshot.json")):
        s = read(f)
        names |= set(s["parts"]) | set(s["nets"]) | board_file_names(s["source"]["board"])
        if s.get("intent"):
            names.add(s["intent"])
    return names


def test_the_fixtures_give_names():
    """Every real board's intent and board file name are among the names, and some board gives one (the scan has
    something to find)."""
    names, named = project_names(), False
    for f in sorted(FIXTURES.glob("*/snapshot.json")):
        s = read(f)
        own = board_file_names(s["source"]["board"]) | ({s["intent"]} if s.get("intent") else set())
        assert own <= names, f
        named = named or bool(own)
    assert named


def test_library_code_names_no_part_net_or_board():
    words = project_names()
    hits = []
    for f in sorted((ROOT / "pcbweave").rglob("*")):
        if f.suffix in (".py", ".json") and not any(d in f.parents for d in DATA_FOLDERS):
            text = f.read_text()
            hits += ["%s: %s" % (f.relative_to(ROOT), w) for w in sorted(words)
                     if re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(w), text)]
    assert not hits, hits

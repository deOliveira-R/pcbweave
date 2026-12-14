"""The one command: `pcbweave STEP ...` runs a step's own command line (`pcbweave STEP --help` describes it).

Each step is also a module with the same command line (`python -m pcbweave.STEP`); this only names them in one
place, so that a project can call the installed tool as it calls any other program.

Two questions a calling project has about the installation itself are answered here too: `pcbweave --version`
(which code it runs) and `pcbweave --where` (the folder a script run by KiCad's own Python puts on its path to
import the parts of the package that work there)."""
import importlib
import importlib.metadata
import json
import pathlib
import sys

DISTRIBUTION = "pcbweave"                           # the installed distribution's name (pyproject.toml)

# step -> the module whose main(argv) is its command line
STEPS = {
    "snapshot": "pcbweave.snapshot",                # a KiCad board -> snapshot.json; validate a snapshot
    "flow": "pcbweave.flow.__main__",               # the steps in order, from a board's description
    "report": "pcbweave.report.__main__",           # every check on a snapshot
    "floorplan": "pcbweave.floorplan.__main__",     # zones for the islands
    "placement": "pcbweave.placement.__main__",     # parts placed zone by zone
    "placer": "pcbweave.placer.__main__",           # the placer alone, on a problem file
    "escape": "pcbweave.escape.__main__",           # pin map and access sites of an MCU
    "plane": "pcbweave.plane.__main__",             # access to the plane nets
    "preroute": "pcbweave.preroute.__main__",       # pre-routes from the description's intents
    "oracle": "pcbweave.oracle.__main__",           # a fast global-routing verdict and its prices
    "route": "pcbweave.topo.__main__",              # the topological router on a snapshot's open connections
    "campaign": "pcbweave.campaign.__main__",       # many routed runs of one board, compared
    "finish": "pcbweave.finish.__main__",           # a routed board -> a finished one
    "bench": "pcbweave.bench.__main__",             # a board someone routed, routed again and judged beside theirs
    "view": "pcbweave.view",                        # a picture of a snapshot
}


def version():
    """The installed version, followed by the commit when the installation came from a git address (the record pip
    and uv leave: direct_url.json). A project that needs the same boards from the same inputs pins that commit."""
    try:
        dist = importlib.metadata.distribution(DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return "not installed (run from its source)"
    origin = json.loads(dist.read_text("direct_url.json") or "{}")
    commit = origin.get("vcs_info", {}).get("commit_id")
    return "%s %s" % (dist.version, commit) if commit else dist.version


def where():
    """The folder that holds the package."""
    return str(pathlib.Path(__file__).resolve().parents[1])


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in STEPS:
        return importlib.import_module(STEPS[argv[0]]).main(argv[1:])
    if argv in (["--version"], ["--where"]):
        print(version() if argv == ["--version"] else where())
        return 0
    asked = bool(argv) and argv[0] in ("-h", "--help")
    print("usage: pcbweave STEP ...\n       pcbweave --version | --where\n\nsteps: %s" % ", ".join(STEPS),
          file=sys.stdout if asked else sys.stderr)
    return 0 if asked else 2


if __name__ == "__main__":
    sys.exit(main())

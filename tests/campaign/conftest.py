import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
FIXTURES = ROOT / "fixtures"
SYNTHETIC = FIXTURES / "synthetic"
ROUTER_LOG = FIXTURES / "router" / "freerouting.log"
ROUTER_DSN = FIXTURES / "router" / "board1_unrouted.dsn"
TARGETS = FIXTURES / "targets.toml"


def read(path):
    return json.loads(pathlib.Path(path).read_text())


def dsn_text(nets):
    """A small DSN in KiCad's layout: the sections the campaign reads or rewrites, with these nets in one class."""
    blocks = "".join("    (net %s\n      (pins R%d-1 R%d-2)\n    )\n" % (n, k, k) for k, n in enumerate(nets))
    return ("(pcb test.dsn\n  (parser\n    (string_quote \")\n    (space_in_quoted_tokens on)\n  )\n"
            "  (structure\n    (via \"Via[0-3]_600:300_um\")\n    (rule\n      (width 200)\n      (clearance 200)\n    )\n  )\n"
            "  (library\n  )\n"
            "  (placement\n    (component R_0603\n      (place R0 1000 -1000 front 0 (PN \"10k (1%%)\"))\n    )\n  )\n"
            "  (network\n%s    (class kicad_default %s\n      (circuit (use_via Via[0-3]_600:300_um))\n    )\n  )\n"
            "  (wiring\n  )\n)\n" % (blocks, " ".join(nets)))


def session_text(vias=()):
    """A small session in the router's layout. vias: (net, padstack name, x, y), in session units."""
    nets = {}
    for net, name, x, y in vias:
        nets.setdefault(net, []).append('      (via "%s" %d %d\n        (type protect)\n      )\n' % (name, x, y))
    blocks = "".join("      (net %s\n%s      )\n" % (n, "".join(v)) for n, v in nets.items())
    return ("(session test.ses\n  (base_design test.dsn)\n  (routes \n    (resolution um 10)\n"
            "    (library_out \n      (padstack \"Via[0-3]_500:250_um\"\n        (shape\n          (circle F.Cu 5000 0 0)\n"
            "        )\n        (attach off)\n      )\n    )\n    (network_out \n%s    )\n  )\n)\n" % blocks)

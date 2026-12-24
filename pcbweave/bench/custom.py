"""The rules a board brings in a file of its own (.kicad_dru), as minimums of the technology.

A custom rule asks for a distance between the items its condition names, and KiCad takes it in place of what the net classes and
the board's minimums say. A technology has one distance of each kind for the whole board (MINIMUMS): here it becomes the largest
that any rule asks, whatever the rule's condition. Copper so placed keeps every such rule, and may keep more than the board asks
where the rule names a few items only. A clearance is
taken where the rule is for every track against every track (EVERY_TRACK): no net class then asks for less. A rule of another kind is not taken; `rules` names those that ask for copper to stand
further apart (NOT_TAKEN), so that a job can say what the router does not know."""
import re

from ..report.dsn import parse_tree

# the technology's name for each minimum <- the constraint of a custom rule
MINIMUMS = {"min_hole_clearance": "hole_clearance", "min_hole_to_hole": "hole_to_hole", "copper_edge_clearance": "edge_clearance"}
NOT_TAKEN = ("clearance", "physical_clearance", "physical_hole_clearance", "disallow")
CLEARANCE = "clearance"         # the name the least clearance between tracks is given under
EVERY_TRACK = re.compile(r"A\.Type == 'track' && B\.Type == (A\.Type|'track')", re.IGNORECASE)
MM = {"mm": 1.0, "mil": 0.0254, "in": 25.4, "um": 0.001}
MM_DIGITS = 6                   # KiCad keeps whole nanometres
NO_COPPER = ("Silk", "Mask", "Paste", "Fab", "CrtYd", "Courtyard")      # a rule for such a layer is none for copper


def _mm(value):
    """A length as the file writes it ("0.254mm", "5mil") in mm; one without a unit KiCad refuses."""
    number, unit = re.fullmatch(r"([-+]?[\d.]+)\s*([a-z]+)", value).groups()
    return round(float(number) * MM[unit], MM_DIGITS)


def rules(text):
    """({the technology's name: mm}, [the names of the rules not taken]) of a .kicad_dru file's text."""
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    found, left = {}, []
    for rule in parse_tree("(rules %s)" % "\n".join(lines))[1:]:
        if rule[0] != "rule":
            continue
        name, clauses = rule[1], [c for c in rule[2:] if isinstance(c, list)]
        if any(c[0] == "layer" and any(n in c[1] for n in NO_COPPER) for c in clauses):
            continue
        about = " ".join(" ".join(c[1].split()) for c in clauses if c[0] == "condition")
        for kind, *values in (c[1:] for c in clauses if c[0] == "constraint"):
            least = [_mm("".join(v[1:])) for v in values if isinstance(v, list) and v[0] == "min"]
            ours = next((o for o, theirs in MINIMUMS.items() if theirs == kind), None)
            if kind == CLEARANCE and EVERY_TRACK.fullmatch(about):
                ours = CLEARANCE
            if ours and least:
                found[ours] = max(found.get(ours, 0.0), *least)
            elif kind in NOT_TAKEN:
                left.append(name)
    return found, left

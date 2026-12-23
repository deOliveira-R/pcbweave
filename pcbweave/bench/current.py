"""The rules of a board in KiCad's format since version 6: its project file (.kicad_pro) holds the net classes and the
minimum values, and says which nets each class has. The file goes beside the reference as it is, so KiCad judges the
board by its designer's own rules and gives every net its class itself."""
from .rules import Rules

DEFAULT = "Default"                   # the class whose values a class takes where it states none of its own
MM_DIGITS = 6                         # of a length in mm: KiCad keeps whole nanometres, and what its file has beyond them is
                                      # floating-point dust (0.19999999999999998 for 0.2)
# the technology's name for each minimum <- the project's
MINIMUMS = {"min_track_width": "min_track_width", "min_via_diameter": "min_via_diameter",
            "min_via_annular_width": "min_via_annular_width", "min_drill": "min_through_hole_diameter",
            "min_hole_clearance": "min_hole_clearance", "min_hole_to_hole": "min_hole_to_hole",
            "copper_edge_clearance": "min_copper_edge_clearance"}


def rules(project):
    """The rules of a project file's document (`rules.Rules`). A minimum of 0 is one the project does not state. A
    class never asks for less than the board's own minimums, which KiCad applies to every item whatever its class."""
    mm = lambda value: round(value or 0.0, MM_DIGITS)
    stated = project["board"]["design_settings"]["rules"]
    declared = {name: mm(stated.get(name)) for name in ("min_clearance", *MINIMUMS.values())}
    found = {}
    listed = project["net_settings"]["classes"]
    default = next(c for c in listed if c["name"] == DEFAULT)
    for c in listed:
        value = lambda key, least: max(mm(c.get(key) or default[key]), declared[least])
        found[c["name"]] = {"clearance": value("clearance", "min_clearance"),
                            "track_width": value("track_width", "min_track_width"),
                            "via": (value("via_diameter", "min_via_diameter"), value("via_drill", "min_through_hole_diameter"))}
    return Rules(found, {ours: declared[theirs] for ours, theirs in MINIMUMS.items() if declared[theirs]})

"""What a benchmark board's file says whatever its format, and its own rules as a technology file.

Where the rules are kept depends on the format: `legacy` reads them from a KiCad 5 board file, `current` from the
project file beside a later one, and what a board's own rule file asks on top from `custom`. All give the same thing, a `Rules`, and everything after that is one path."""
from __future__ import annotations

import math
import re
from typing import NamedTuple

from ..schemas import technology as T

BASE = "baseline_4layer"              # the technology file whose process rules a benchmark board inherits
NAME = "bench"                        # the name of the technology a job's board is given
FRONT, BACK = "F.Cu", "B.Cu"


class Rules(NamedTuple):
    """classes: {name: {clearance, track_width, via: (diameter, drill)}}. minimums: the board's own minimum values
    under the technology's names for them (`rules` in a technology file); one it does not state is the base's."""
    classes: dict
    minimums: dict

    def at_least(self, asked):
        """These rules with no minimum below what `asked` (`custom.rules`) says, and no class's clearance below its `clearance`; a
        minimum not stated here is at least the base's."""
        base = T.load_file(BASE, T.PACKAGE_TECH_DIR)["rules"]
        asked = dict(asked)
        least = asked.pop("clearance", 0.0)
        return self._replace(classes={name: dict(c, clearance=max(c["clearance"], least)) for name, c in self.classes.items()},
                             minimums=dict(self.minimums, **{k: max(v, self.minimums.get(k, base[k])) for k, v in asked.items()}))


def copper_layers(text):
    """The board's copper layers, front to back."""
    order = lambda n: (0, 0) if n == FRONT else (2, 0) if n == BACK else (1, int(n[2:-3]))
    return sorted(set(re.findall(r"\(\d+\s+\"?([FB]\.Cu|In\d+\.Cu)\"?\s+\w+", text)), key=order)


def technology(own, copper, margins="board"):
    """The board's own rules (`Rules`) as a technology: its net classes and their vias on the base technology's
    process rules, and its own minimums in place of the base's.

    margins: "board" gives the router the board's own edge clearance and nothing on top of any clearance; "base"
    keeps the base technology's margins (measured for another router's via shape and edge strip). The designers of
    such boards pack copper at exactly the minimum clearance, so the base's margins refuse much of the reference's
    own copper."""
    tech = T.load_file(BASE, T.PACKAGE_TECH_DIR)
    tech.update(name=NAME, description="a benchmark board's own net classes on the baseline's process rules")
    tech["stackup"]["copper_layers"] = copper
    tech["via_types"], tech["classes"] = {}, {}
    for name, c in own.classes.items():
        vid = "through_%03d_%03d" % (round(c["via"][0] * 100), round(c["via"][1] * 100))
        tech["via_types"][vid] = {"kind": "through", "diameter": c["via"][0], "drill": c["via"][1],
                                  "layers": [copper[0], copper[-1]], "in_pad": False, "relative_cost": 1.0}
        tech["classes"][name] = {"clearance": c["clearance"], "track_width": c["track_width"], "via_type": vid,
                                 "diff_pair_width": c["track_width"], "diff_pair_gap": c["clearance"]}
    r = tech["rules"]
    r.update(own.minimums)
    r["min_clearance"] = min([r["min_clearance"]] + [c["clearance"] for c in own.classes.values()])
    # never above the narrowest class; a board that declares no minimum width gets its narrowest class
    narrowest = min(c["track_width"] for c in own.classes.values())
    r["min_track_width"] = min(narrowest, own.minimums.get("min_track_width", narrowest))
    if margins == "board":
        r["router_slack"], r["router_edge_keepout"] = 0.0, r["copper_edge_clearance"]
    return tech


def mask_opening(text):
    """How far a pad's solder-mask opening reaches beyond the pad (the board's pad_to_mask_clearance), 0 if none."""
    m = re.search(r"\(pad_to_mask_clearance ([0-9.]+)\)", text)
    return float(m.group(1)) if m else 0.0


def _arc_length(a, m, b):
    """The length of the arc from a to b through m."""
    ax, ay, bx, by = a[0] - m[0], a[1] - m[1], b[0] - m[0], b[1] - m[1]
    # the angle at m stands on the rest of the circle: the arc a-m-b turns through twice what it lacks of a half turn
    turn = 2 * (math.pi - abs(math.atan2(ax * by - ay * bx, ax * bx + ay * by)))
    chord = math.hypot(b[0] - a[0], b[1] - a[1])
    return chord if turn < 1e-9 else chord / (2 * math.sin(turn / 2)) * turn if turn < 2 * math.pi else math.pi * math.hypot(ax, ay)


def copper_totals(text):
    """(track length in mm, vias) of a board file's own routing."""
    at = lambda key: r"\(%s ([-\d.]+) ([-\d.]+)\)" % key
    points = lambda m: [(float(m[k]), float(m[k + 1])) for k in range(0, len(m), 2)]
    length = sum(math.dist(*points(m)) for m in re.findall(r"\(segment\s+" + at("start") + r"\s+" + at("end"), text))
    length += sum(_arc_length(*points(m)) for m in
                  re.findall(r"\(arc\s+" + at("start") + r"\s+" + at("mid") + r"\s+" + at("end") + r"\s+\(width", text))
    return length, len(re.findall(r"\(via\s", text))

"""The room a free part takes on its face, for sizing: its courtyard and the tracks that must pass it.

A zone sized by its parts' bare courtyards needs a fill target that says how much of it stays free for tracks, and
that share is not one number: many small parts need more room between them than a few large ones for the same
courtyard area (on the first board 0.525 of bare courtyards suited the small-part islands, and the hand layout
packed the supply's large parts to 0.67, both measured by campaigns). So each part brings its own
room: its courtyard's box grown by one routing channel, half a channel on every side. Per part that adds
channel * perimeter / 2 and so follows the number and the size of the parts with no number per island.

One channel is the narrowest gap the router uses for one track of the default class: the track and, on either side,
the clearance with the router's slack (an exact fit is no fit for the router: measured, the router never used a
channel exactly that wide).
"""
from __future__ import annotations

from .items import DEFAULT_CLASS


def channel(technology):
    """mm: the width of the narrowest gap that takes one track of the default class."""
    cls, rules = technology["classes"][DEFAULT_CLASS], technology["rules"]
    return cls["track_width"] + 2.0 * (max(cls["clearance"], rules["min_clearance"]) + rules["router_slack"])


def part_room(part, technology):
    """mm2: the part's courtyard box grown by one channel (half on every side)."""
    xs, ys = [p[0] for p in part["courtyard"]], [p[1] for p in part["courtyard"]]
    grow = channel(technology)
    return (max(xs) - min(xs) + grow) * (max(ys) - min(ys) + grow)

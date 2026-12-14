"""Seeded variations of one board: what makes each run of a campaign see a slightly different router input.

The router gives the same result every time it gets the same input, but a very different one after a tiny change.
Running it again therefore measures nothing; a campaign changes the input in small,
recorded, repeatable ways and looks at the spread of results:

- **net_order**: the order of the nets in the router's input file (the DSN's network section). The router works
  through the nets in some order, so a new order is a new problem with the same answer.
- **part_shift**: every free part moved by a few hundredths of a millimetre (settings.PART_SHIFT_MM). Which parts are
  free is movable.py's question: not fixed, no copper on or near their pads, room to the edge and the rule areas.

Everything here is plain Python and follows from the campaign's seed and the run's number alone: the same pair gives
the same variant, byte for byte. Each kind draws from its own random stream, so turning one kind off does not change
the other.
"""
from __future__ import annotations

import hashlib
import random

from .. import snapshot as S
from .movable import free_parts, held_parts
from .settings import PART_SHIFT_MM

KINDS = ("net_order", "part_shift", "none")


# Bytes of the hash kept as a run's seed: 6 bytes (48 bits) keep it an exact integer in any JSON reader (JavaScript's
# numbers hold 53 bits), and make two runs of all campaigns ever run sharing a seed vanishingly unlikely.
RUN_SEED_BYTES = 6


def run_seed(campaign_seed, run):
    """The seed of run k of a campaign: a hash of the pair, not a sum. With a sum, campaign 1000's run 1 and campaign
    1001's run 0 would be the same variant, and the router, repeatable on identical input, would repeat its result."""
    digest = hashlib.sha256(("%d/%d" % (campaign_seed, run)).encode()).digest()
    return int.from_bytes(digest[:RUN_SEED_BYTES], "big")


def _stream(seed, kind):
    """A random stream of its own for each kind of variation (a string seed is hashed the same way on every machine
    and Python version)."""
    return random.Random("%d/%s" % (seed, kind))


def part_shifts(free, seed, limit=PART_SHIFT_MM):
    """{reference: [dx, dy]} for each of the free parts (movable.free_parts, sorted), each component uniform in
    [-limit, limit], to KiCad's 1 nm."""
    rng = _stream(seed, "part_shift")
    return {ref: [S.r6(rng.uniform(-limit, limit)), S.r6(rng.uniform(-limit, limit))] for ref in free}


def net_order(names, seed):
    """The nets in a seeded order: sorted first, so the result does not depend on the order they were given in."""
    order = sorted(set(names))
    _stream(seed, "net_order").shuffle(order)
    return order


def check_kinds(kinds):
    """Raise ValueError unless kinds is one or more of net_order and part_shift, or none alone."""
    if not kinds or set(kinds) - set(KINDS) or ("none" in kinds and len(kinds) > 1):
        raise ValueError("variation kinds %s: one or more of net_order, part_shift, or none alone" % list(kinds))


def check_distinct(variants):
    """Raise ValueError if two variants would give the router the same input: it repeats itself on identical input,
    so the second would be the first run counted twice (variation none with several runs, or part_shift alone on a
    board with no free part)."""
    seen = {}
    for v in variants:
        key = repr((v["net_order"], sorted(v["part_shift"].items())))
        if key in seen:
            raise ValueError("runs %d and %d would get the same input and give the same result (variation %s, %d "
                             "free parts): vary something that changes" % (seen[key], v["run"], ",".join(v["kinds"]),
                                                                           len(v["part_shift"])))
        seen[key] = v["run"]


def make_variant(snapshot, dsn_nets, campaign_seed, run, kinds, limit=PART_SHIFT_MM, held=None):
    """Run k's variant: {"run", "seed", "kinds", "net_order": [...] or None, "part_shift": {ref: [dx, dy]},
    "part_shift_limit", "held": {ref: why a part that is not fixed stays}}. dsn_nets: the net names of the unvaried
    DSN. held: movable.held_parts(snapshot, limit), when already known (it does not depend on the seed)."""
    check_kinds(kinds)
    seed = run_seed(campaign_seed, run)
    shifting = "part_shift" in kinds
    held = (held_parts(snapshot, limit) if held is None else held) if shifting else {}
    return {"run": run, "seed": seed, "kinds": list(kinds),
            "net_order": net_order(dsn_nets, seed) if "net_order" in kinds else None,
            "part_shift": part_shifts(free_parts(snapshot, held=held), seed, limit) if shifting else {},
            "part_shift_limit": limit if shifting else None, "held": held}


def summary(variant, file):
    """What campaign.json records of a variant (the whole variant is in its own file)."""
    shifts = variant["part_shift"]
    out = {"file": file, "kinds": variant["kinds"]}
    if variant["net_order"] is not None:
        out["nets_reordered"] = len(variant["net_order"])
    if "part_shift" in variant["kinds"]:
        out["parts_shifted"] = len(shifts)
        out["parts_held"] = len(variant["held"])
        out["largest_shift"] = max((max(abs(dx), abs(dy)) for dx, dy in shifts.values()), default=0.0)
    return out


# ---------------------------------------------------------------- the DSN's network section
#
# A Specctra DSN file is an S-expression: (pcb NAME (parser ...) ... (network (net A (pins ...)) (net B ...)
# (class ...)) (wiring ...)). KiCad writes names with spaces or brackets between double quotes, so the scanner below
# treats a quoted string as one token. The parser section declares that quote character as (string_quote "), a lone
# quote that opens no string: the scanner steps over that declaration whole.

QUOTE = '"'
QUOTE_DECLARATION = "(string_quote"


def _block_end(text, start):
    """Index just past the bracketed block that opens at text[start] ('(')."""
    depth, k, quoted = 0, start, False
    while k < len(text):
        c = text[k]
        if quoted:
            quoted = c != QUOTE
        elif c == QUOTE:
            quoted = True
        elif text.startswith(QUOTE_DECLARATION, k):
            k = text.index(")", k + len(QUOTE_DECLARATION) + 1)     # past the declared character, at its ")"
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return k + 1
        k += 1
    raise ValueError("DSN: a block opened at character %d is never closed" % start)


def _tokens(block, count):
    """The first `count` tokens after a block's opening bracket (a quoted name is one token, without its quotes)."""
    out, k = [], 1
    while len(out) < count and k < len(block):
        while k < len(block) and block[k].isspace():
            k += 1
        if block[k] == QUOTE:
            end = block.index(QUOTE, k + 1)
            out.append(block[k + 1:end])
            k = end + 1
        else:
            end = k
            while end < len(block) and not block[end].isspace() and block[end] not in "()":
                end += 1
            out.append(block[k:end])
            k = end
    return out


def _children(text, start, end):
    """(start, end) of each bracketed child block between text[start] and text[end]."""
    out, k = [], start
    while k < end:
        if text.startswith(QUOTE_DECLARATION, k):
            k = text.index(")", k + len(QUOTE_DECLARATION) + 1) + 1
        elif text[k] == "(":
            stop = _block_end(text, k)
            out.append((k, stop))
            k = stop
        else:
            k += 1
    return out


def network_nets(text):
    """[(name, start, end)] of the (net ...) blocks of the DSN's network section, in file order."""
    pcb = text.index("(")
    for a, b in _children(text, pcb + 1, _block_end(text, pcb) - 1):
        if _tokens(text[a:b], 1) == ["network"]:
            head = a + 1 + len("network")
            return [(_tokens(text[c:d], 2)[1], c, d) for c, d in _children(text, head, b - 1)
                    if _tokens(text[c:d], 1) == ["net"]]
    raise ValueError("DSN: no network section")


def reorder_nets(text, order):
    """The DSN with its (net ...) blocks in this order (every net named exactly once). The blocks keep their text;
    they only swap places, so everything else in the file, the classes included, is unchanged."""
    nets = network_nets(text)
    names = [n for n, _, _ in nets]
    if sorted(names) != sorted(order) or len(set(order)) != len(order):
        raise ValueError("net order does not name each net of the DSN once: missing %s, extra %s"
                         % (sorted(set(names) - set(order)), sorted(set(order) - set(names))))
    block = {n: text[a:b] for n, a, b in nets}
    pieces, k = [], 0
    for (_, a, b), name in zip(nets, order):
        pieces += [text[k:a], block[name]]
        k = b
    pieces.append(text[k:])
    return "".join(pieces)

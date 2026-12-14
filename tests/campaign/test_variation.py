"""Seeded variants: reproducible from the seed, bounded, and only on parts free to move; the DSN net reorder."""
import copy
import json

import pytest

from pcbweave.campaign import movable, variation
from pcbweave.campaign.settings import PART_SHIFT_MM
from pcbweave.schemas import technology as T

from .conftest import ROUTER_DSN, SYNTHETIC, dsn_text, read

SNAP = read(SYNTHETIC / "qfn16_lower_face.json")
NETS = ["A1", "A2", "GND", "VCC", "\"odd (name)\"", "B1"]


def test_same_seed_same_variant_byte_for_byte():
    a = variation.make_variant(SNAP, NETS, 1000, 3, ["net_order", "part_shift"])
    b = variation.make_variant(copy.deepcopy(SNAP), list(reversed(NETS)), 1000, 3, ["net_order", "part_shift"])
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert a["seed"] == variation.run_seed(1000, 3)


def test_run_seeds_of_neighbouring_campaigns_do_not_meet():
    seeds = [variation.run_seed(s, k) for s in range(1000, 1010) for k in range(16)]
    assert len(set(seeds)) == len(seeds)
    assert all(0 <= x < 256 ** variation.RUN_SEED_BYTES for x in seeds)


def test_other_seed_or_run_other_variant():
    a = variation.make_variant(SNAP, NETS, 1000, 0, ["net_order", "part_shift"])
    b = variation.make_variant(SNAP, NETS, 1000, 1, ["net_order", "part_shift"])
    assert a["part_shift"] != b["part_shift"]
    orders = {tuple(variation.make_variant(SNAP, NETS, 1000, k, ["net_order"])["net_order"]) for k in range(8)}
    assert len(orders) > 1


def test_kinds_are_independent_streams():
    both = variation.make_variant(SNAP, NETS, 7, 0, ["net_order", "part_shift"])
    shift = variation.make_variant(SNAP, NETS, 7, 0, ["part_shift"])
    order = variation.make_variant(SNAP, NETS, 7, 0, ["net_order"])
    assert both["part_shift"] == shift["part_shift"] and both["net_order"] == order["net_order"]
    assert order["part_shift"] == {} and shift["net_order"] is None


def test_shifts_are_bounded_and_cover_every_free_part():
    v = variation.make_variant(SNAP, NETS, 5, 0, ["part_shift"])
    free = movable.free_parts(SNAP)
    assert free and sorted(v["part_shift"]) == free
    assert sorted(free + list(v["held"])) == sorted(SNAP["parts"])         # nothing fixed in this snapshot
    assert all(abs(d) <= PART_SHIFT_MM for xy in v["part_shift"].values() for d in xy)
    assert any(abs(d) > PART_SHIFT_MM / 2 for xy in v["part_shift"].values() for d in xy)


def _track(snap, start, end, net, layer, locked=True, width=0.2):
    snap["tracks"].append({"net": net, "layer": layer, "width": width, "start": list(start), "end": list(end),
                           "locked": locked})


def test_fixed_parts_and_parts_with_copper_on_their_pads_stay():
    snap = copy.deepcopy(SNAP)
    snap["parts"]["R1"]["fixed"], snap["parts"]["R1"]["fixed_reason"] = True, "hand"
    pad = snap["parts"]["R2"]["pads"][0]
    _track(snap, (pad["x"], pad["y"]), (pad["x"] + 1.0, pad["y"]), pad["net"], pad["layers"][0])
    pad = snap["parts"]["R3"]["pads"][1]
    _track(snap, (pad["x"], pad["y"]), (pad["x"] + 1.0, pad["y"]), pad["net"], pad["layers"][0], locked=False)
    held = movable.held_parts(snap)
    assert "R1" not in held and "R2" in held and "R3" in held               # unlocked copper holds a part too
    free = variation.free_parts(snap)
    assert "R1" not in free and "R2" not in free and "R3" not in free


def test_copper_of_another_net_within_clearance_holds_the_part():
    """A track of another net, not touching the pad but closer than clearance + the shift's reach: a shift
    towards it could break the clearance."""
    snap = copy.deepcopy(SNAP)
    pad = snap["parts"]["R2"]["pads"][0]
    tech = T.resolve(snap["technology"])
    right = max(x for x, _ in movable.S.pad_outline(snap["parts"]["R2"], pad))
    width = 0.2
    gap = movable.copper_clearance(tech) + movable.reach() / 2            # inside clearance + reach
    x = right + gap + width / 2
    _track(snap, (x, pad["y"] - 5), (x, pad["y"] + 5), "OTHER", pad["layers"][0], width=width)
    assert "R2" in movable.held_parts(snap) and "OTHER" in movable.held_parts(snap)["R2"]
    far = copy.deepcopy(SNAP)
    x = right + movable.copper_clearance(tech) + 2 * movable.reach() + width / 2
    _track(far, (x, pad["y"] - 5), (x, pad["y"] + 5), "OTHER", pad["layers"][0], width=width)
    assert "R2" not in movable.held_parts(far)


def test_a_pad_near_the_board_edge_or_a_rule_area_stays():
    snap = copy.deepcopy(SNAP)
    part = snap["parts"]["R2"]
    outline = movable.S.pad_outline(part, part["pads"][0])
    left = min(x for x, _ in outline)
    snap["cutouts"].append([[left - 0.2, 0.5], [left - 0.1, 0.5], [left - 0.1, 19.5], [left - 0.2, 19.5]])
    assert "cut-out" in movable.held_parts(snap)["R2"]
    snap = copy.deepcopy(SNAP)
    xs, ys = [x for x, _ in outline], [y for _, y in outline]
    snap["keepouts"].append({"name": "test area", "layers": ["F.Cu"], "forbids": ["pads"], "part": None,
                             "local": None, "polygon": [[min(xs) - 0.5, max(ys) + 0.01], [max(xs) + 0.5, max(ys) + 0.01],
                                                        [max(xs) + 0.5, max(ys) + 1], [min(xs) - 0.5, max(ys) + 1]]})
    assert "rule area" in movable.held_parts(snap)["R2"]


def test_segment_and_polygon_distances():
    sq = [[0, 0], [1, 0], [1, 1], [0, 1]]
    assert movable.polygon_segment(sq, [2, 0.5], [3, 0.5]) == 1.0
    assert movable.polygon_segment(sq, [-1, 0.5], [2, 0.5]) == 0.0          # crosses without an end inside
    assert movable.polygon_segment(sq, [0.5, 0.5], [0.6, 0.6]) == 0.0      # wholly inside
    assert movable.segment_distance([0, 0], [1, 1], [0, 1], [1, 0]) == 0.0
    assert movable.polygon_distance(sq, [[3, 0], [4, 0], [4, 1], [3, 1]]) == 2.0


def test_a_locked_track_on_the_other_layer_does_not_hold():
    snap = copy.deepcopy(SNAP)
    pad = snap["parts"]["R2"]["pads"][0]
    other = "B.Cu" if pad["layers"] == ["F.Cu"] else "F.Cu"
    _track(snap, (pad["x"], pad["y"]), (pad["x"] + 1.0, pad["y"]), pad["net"], other)
    assert "R2" in variation.free_parts(snap)


def test_bad_kinds_are_refused():
    for kinds in ([], ["none", "net_order"], ["shuffle"]):
        with pytest.raises(ValueError):
            variation.check_kinds(kinds)
    assert variation.make_variant(SNAP, NETS, 1, 0, ["none"])["part_shift"] == {}
    same = [variation.make_variant(SNAP, NETS, 1, k, ["none"]) for k in range(2)]
    with pytest.raises(ValueError, match="same result"):
        variation.check_distinct(same)                      # n identical runs measure nothing
    variation.check_distinct(same[:1])
    stuck = copy.deepcopy(SNAP)
    for p in stuck["parts"].values():
        p["fixed"], p["fixed_reason"] = True, "hand"
    with pytest.raises(ValueError, match="0 free parts"):    # part_shift alone with nothing free to move
        variation.check_distinct([variation.make_variant(stuck, NETS, 1, k, ["part_shift"]) for k in range(2)])


def test_network_nets_reads_quoted_names():
    nets = [n for n, _, _ in variation.network_nets(dsn_text(NETS))]
    assert nets == ["A1", "A2", "GND", "VCC", "odd (name)", "B1"]


def test_reorder_moves_whole_blocks_and_nothing_else():
    text = dsn_text(NETS)
    names = [n for n, _, _ in variation.network_nets(text)]
    order = variation.net_order(names, 42)
    out = variation.reorder_nets(text, order)
    assert [n for n, _, _ in variation.network_nets(out)] == order
    assert sorted(out.splitlines()) == sorted(text.splitlines())       # same lines, other order
    head = text.index("  (network")
    assert out[:head] == text[:head]                                    # placement etc. untouched
    assert out[out.index("    (class"):] == text[text.index("    (class"):]
    assert variation.reorder_nets(out, names) == text                   # and back


def test_reorder_refuses_an_order_that_misses_a_net():
    text = dsn_text(NETS)
    with pytest.raises(ValueError):
        variation.reorder_nets(text, ["A1", "A2"])


def test_reorder_on_a_real_router_input():
    text = ROUTER_DSN.read_text()
    names = [n for n, _, _ in variation.network_nets(text)]
    assert len(names) == 105
    out = variation.reorder_nets(text, variation.net_order(names, 1))
    assert out != text and len(out) == len(text)
    assert sorted(n for n, _, _ in variation.network_nets(out)) == sorted(names)

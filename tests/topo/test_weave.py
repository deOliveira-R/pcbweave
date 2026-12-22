"""All the connections of a small board negotiated together through two layers."""
import math
import random

import pytest

from pcbweave.topo import board as topo_board
from pcbweave.topo import remesh
from pcbweave.topo.check import shortfalls
from pcbweave.topo.draw import draw
from pcbweave.topo.layer import Layer, Obstacle
from pcbweave.topo.sketch import CENTRE, Sketch, key, search
from pcbweave.topo.sketch import VIA as A_VIA
from pcbweave.topo.weave import Drill, Weave


def weave(sketches, connections, drill=None, log=None):
    w = Weave(sketches, connections, drill, log)
    failed, over, bad = w.settle(TOL)
    return failed, {"overfull": over, "short": bad} if over or bad else {}, w.vias

W, C = 0.2, 0.2              # track width and clearance of every test net (mm)
VIA = 0.25                   # mm: radius of the test via
BOARD = [(0, 0), (10, 0), (10, 10), (0, 10)]
TOL = 0.004                  # mm a drawn track may fall short of a clearance (test_draw's SLACK: the straight
                             # pieces round a corner lie a little off the arc)
PAIRS = 10                   # nets of a random test board


def pad(x, y, net, half=0.3):
    return Obstacle([(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half)], net, C)


def via(xy, net):
    return Obstacle(topo_board.polygon("point", xy, VIA), net, C, core=[xy], grow=VIA)


GRID = [(x + 0.37, y + 0.41) for x in range(1, 9) for y in range(1, 9)]
# (off the lines the pads stand on, so no site is in line with a mesh point by design)


def drill(net, sites=GRID):
    return Drill(sites, VIA, C, lambda xy: [via(xy, net), via(xy, net)])


def legal(sketches):
    for sk in sketches:
        sk.check()
        assert not sk.overfull() and not shortfalls(sk, draw(sk)[0], TOL)


def test_two_nets_that_must_cross_are_woven_through_two_layers():
    # four pads against the rim of the front layer, A left and right, B top and bottom: on one layer the two cannot
    # both be drawn. With a second layer one of them goes under the other, through two vias.
    obs = [pad(0.4, 5, "A"), pad(9.6, 5, "A"), pad(5, 0.4, "B"), pad(5, 9.6, "B")]
    sketches = [Sketch(Layer(obs, BOARD, edge_clearance=C)), Sketch(Layer([], BOARD, edge_clearance=C))]
    conns = {"A": ("A", W, C, [(0, 0)], [(0, 1)]), "B": ("B", W, C, [(0, 2)], [(0, 3)])}
    failed, over, vias = weave(sketches, conns, {"A": drill("A"), "B": drill("B")})
    assert not failed and not over
    assert sorted(len(v) for v in vias.values()) == [2]                 # one of the two, down and up again
    assert len(sketches[0].wires) == 3 and len(sketches[1].wires) == 1
    legal(sketches)


def test_nets_that_fit_on_one_layer_drill_nothing():
    obs = [pad(2, 3, "A"), pad(8, 3, "A"), pad(2, 7, "B"), pad(8, 7, "B")]
    sketches = [Sketch(Layer(obs, BOARD, edge_clearance=C)), Sketch(Layer([], BOARD, edge_clearance=C))]
    conns = {"A": ("A", W, C, [(0, 0)], [(0, 1)]), "B": ("B", W, C, [(0, 2)], [(0, 3)])}
    failed, over, vias = weave(sketches, conns, {"A": drill("A"), "B": drill("B")})
    assert not failed and not over and not vias and len(sketches[1].wires) == 0
    legal(sketches)


def tee():
    # one net with a pad at each end of a line and a third pad off its middle (another net's pads beyond, so the
    # mesh has points there)
    obs = [pad(1, 5, "N"), pad(9, 5, "N"), pad(5, 7, "N"), pad(5, 3, "M"), pad(5, 9, "M")]
    sketches = [Sketch(Layer(obs, BOARD, edge_clearance=C))]
    conns = {"trunk": ("N", W, C, [(0, 1)], [(0, 0)]), "branch": ("N", W, C, [(0, 2)], [(0, 0), (0, 1)])}
    return sketches, conns


def length(line):
    return sum(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 for a, b in zip(line, line[1:]))


def test_a_wire_joins_a_wire_of_its_net_and_is_drawn_as_a_branch_of_it():
    sketches, conns = tee()
    w = Weave(sketches, conns)
    w.place("trunk")
    w.place("branch")
    sk = sketches[0]
    (_, trunk), (_, branch) = w.wires["trunk"][0], w.wires["branch"][0]
    # the branch goes on beside the trunk to the pad the trunk ends on: one track there
    assert sk.wires[branch].path[-1] == sk.wires[trunk].path[-1]
    first, last, at_start, at_end = sk.joins()[branch]
    assert at_start is None and at_end[0] == trunk and last < len(sk.wires[branch].path) - 1
    lines = draw(sk)[0]
    # its copper is the stub from its pad to the trunk's line, 2 mm away, and it ends on that line
    assert length(lines[branch]) < 2.0 + TOL and length(lines[trunk]) < 8.0 + TOL
    x, y = lines[branch][-1]
    assert abs(y - 5.0) < TOL and 1.0 < x < 9.0
    legal(sketches)


def test_a_branch_ends_on_its_trunk_where_the_trunks_line_does_not_cross_the_side_they_part_at(monkeypatch):
    from pcbweave.topo import draw as D
    sketches, conns = tee()
    w = Weave(sketches, conns)
    w.place("trunk")
    w.place("branch")
    sk = sketches[0]
    (_, trunk), (_, branch) = w.wires["trunk"][0], w.wires["branch"][0]
    line = draw(sk)[0][trunk]
    pieces = set(zip(line, line[1:]))
    side = sk.wires[branch].path[sk.joins()[branch][1]]
    ends = {sk.layer.xy[side[0]], sk.layer.xy[side[1]]}
    real, missed = D._cross, []

    def passes_the_sides_end(p, q, a, b):
        # (beside its copper a line may pass a side's end exactly: the crossing the tee was read from is not there)
        if (p, q) in pieces and {a, b} == ends:
            missed.append((p, q))
            return None
        return real(p, q, a, b)

    monkeypatch.setattr(D, "_cross", passes_the_sides_end)
    lines = draw(sk)[0]
    assert missed
    # the branch still ends on the trunk's line (y = 5), at the point of it nearest the side
    x, y = lines[branch][-1]
    assert abs(y - 5.0) < TOL and 1.0 < x < 9.0
    assert not shortfalls(sk, lines, TOL)


def test_a_branch_is_a_whole_wire_when_the_wire_it_lay_on_is_taken_out():
    sketches, conns = tee()
    w = Weave(sketches, conns)
    w.place("trunk")
    w.place("branch")
    w.take_out("trunk")
    sk = sketches[0]
    _, branch = w.wires["branch"][0]
    assert sk.joins()[branch][2:] == (None, None)
    line = draw(sk)[0][branch]
    assert abs(line[-1][0] - 1.0) < 0.3 + TOL and abs(line[-1][1] - 5.0) < 0.3 + TOL      # (in the pad at (1, 5))
    legal(sketches)


def cored(x, y, net):
    # a pad that says where its copper is, as a board's pads do: a track ends half its width inside it
    p = pad(x, y, net)
    return Obstacle(p.polygon, net, C, core=p.polygon)


def star(spokes):
    # the tee's board with one pad more, its net as a star about the pad at (1, 5): each connection has a name
    # of its own, which only its two ends answer to
    obs = [cored(1, 5, "N"), cored(9, 5, "N"), cored(5, 7, "N"), cored(9, 8, "N"), pad(5, 3, "M"), pad(5, 9, "M")]
    sketches = [Sketch(Layer(obs, BOARD, edge_clearance=C))]
    conns = {"s%d" % k: ("s%d" % k, W, C, [(0, k)], [(0, 0)]) for k in range(1, spokes + 1)}
    for c, (_, _, _, src, dst) in conns.items():
        for _, k in src + dst:
            obs[k].also = obs[k].also | {c}
    return sketches, conns


def test_wires_of_a_net_that_keep_apart_do_not_join_and_end_at_points_of_their_own():
    sketches, conns = star(2)
    w = Weave(sketches, conns)
    for c in conns:
        w.place(c)
    sk = sketches[0]
    assert all(a is None and b is None for _, _, a, b in sk.joins().values())
    lines = draw(sk)[0]
    (_, one), (_, two) = w.wires["s1"][0], w.wires["s2"][0]
    # the second is no stub onto the first (2 mm, `tee`): it goes all the way to the pad in the middle
    assert length(lines[two]) > 3.5
    # both end through the pad's side that faces them, a track and a clearance apart on it
    assert sk.wires[one].path[-1] == sk.wires[two].path[-1]
    assert abs(lines[one][-1][1] - lines[two][-1][1]) > W + C - TOL
    legal(sketches)


def test_a_pad_has_room_for_so_many_wires_that_keep_apart():
    # three do not fit on the 0.6 mm side that faces them, nor two there and one round the corner from them: the
    # negotiation takes them to sides of the pad where their ends are a track and a clearance apart
    sketches, conns = star(3)
    w = Weave(sketches, conns)
    assert w.settle(TOL) == ([], {}, {})
    sk = sketches[0]
    assert len({sk.wires[w.wires[c][0][1]].path[-1] for c in conns}) >= 2
    lines = draw(sk)[0]
    ends = [lines[w.wires[c][0][1]][-1] for c in conns]
    assert all(((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5 > W + C - TOL for i, p in enumerate(ends) for q in ends[:i])
    legal(sketches)
    # and a wire of the net's own name is the same copper as every pad of it: it joins as before
    sketches, conns = star(2)
    conns = {c: ("N",) + v[1:] for c, v in conns.items()}
    w = Weave(sketches, conns)
    for c in conns:
        w.place(c)
    assert any(b is not None for _, _, _, b in sketches[0].joins().values())


def crossing():
    obs = [pad(0.4, 5, "A"), pad(9.6, 5, "A"), pad(5, 0.4, "B"), pad(5, 9.6, "B")]
    sketches = [Sketch(Layer(obs, BOARD, edge_clearance=C)), Sketch(Layer([], BOARD, edge_clearance=C))]
    return sketches, {"A": ("A", W, C, [(0, 0)], [(0, 1)]), "B": ("B", W, C, [(0, 2)], [(0, 3)])}


def test_without_a_place_to_drill_one_of_two_crossing_nets_stays_out():
    sketches, conns = crossing()
    failed, over, vias = weave(sketches, conns)
    assert len(failed) + len(over) > 0 and not vias


def test_a_place_at_a_via_is_the_same_place_to_the_prices_wherever_the_via_stands():
    # a connection with a via is taken out and planted again every round it stands where it is too full: the
    # outline's mesh points are new each time, and the via may stand one site along. The room that was short is
    # the room beside the copper that does not move, so the place keeps its name (and its history) through both.
    sk = Sketch(Layer([pad(2, 3, "A"), pad(8, 3, "A"), pad(2, 7, "B"), pad(8, 7, "B")], BOARD, edge_clearance=C))

    def planted(at):
        p = remesh.plant(sk, via(at, "A"), (CENTRE, 0))
        _, centre, corners = p
        return p, {sk.named(("side", key(q, x))) for q in corners for x in sk.mesh.around(q)
                   if x != centre and x not in corners}
    first, places = planted((5.37, 4.41))
    assert places and all(A_VIA in place[1] for place in places)
    remesh.uproot(sk, first)
    assert not sk.names
    second, again = planted((5.37, 4.41))
    assert not set(first[2]) & set(second[2])       # (other points)
    assert again == places
    remesh.uproot(sk, second)
    _, moved = planted((5.62, 4.41))                # (one site along)
    assert moved & places


def bar(x0, y0, x1, y1, net="W"):
    return Obstacle([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], net, C)


NEAR, FAR, UP = (2.5, 5.03), (2.5, 8.6), (6.5, 5.0)      # (NEAR: off the line between the bars' corners)


def gate(sites, gap=1.0):
    # the front is cut in two by a wall at x = 5, so X (a pad each side) has to go under it. The left half is cut
    # again at y = 5 but for a gap (1 mm wide unless said), which Y (a pad above, a pad below, and no place to drill) has to
    # pass. X's nearest site, NEAR, is in that gap: a via fits there, a via and Y's wire do not. FAR is 0.7 mm
    # more of a way.
    obs = [pad(2.5, 7, "X"), pad(8, 5, "X"), pad(1, 8, "Y"), pad(1, 2, "Y"),
           bar(4.9, 0.3, 5.1, 9.7), bar(0.3, 4.9, 2.5 - gap / 2, 5.1), bar(2.5 + gap / 2, 4.9, 4.9, 5.1)]
    sketches = [Sketch(Layer(obs, BOARD, edge_clearance=C)), Sketch(Layer([], BOARD, edge_clearance=C))]
    conns = {"X": ("X", W, C, [(0, 0)], [(0, 1)]), "Y": ("Y", W, C, [(0, 2)], [(0, 3)])}
    return sketches, conns, {"X": drill("X", sites)}


def test_alone_a_via_stands_in_the_gap():
    sketches, conns, drills = gate([NEAR, FAR, UP])
    failed, over, vias = weave(sketches, {"X": conns["X"]}, drills)
    assert not failed and not over and vias == {"X": [NEAR, UP]}
    legal(sketches)


def test_a_via_gives_way_to_a_wire_that_has_no_other_way():
    sketches, conns, drills = gate([NEAR, FAR, UP])
    said = []
    failed, over, vias = weave(sketches, conns, drills, log=said.append)
    assert not failed and not over and vias == {"X": [FAR, UP]}
    assert len(said) > 1                        # (it took a round: the via was in the gap first)
    legal(sketches)


@pytest.mark.parametrize("seed", [14, 25, 28, 71, 76, 82, 98])
def test_a_via_never_shuts_a_wire_in(seed):
    # A has a way on the board without vias; with other nets' vias at random places it still has one, through a via at
    # the price of taking it out or past it where there is no room for both. (Beside a via there was "no room even
    # alone", as between two coppers that stay: no price bought a way out of a pad with a via at its door)
    rng = random.Random(seed)
    spots = [(x + 0.5 + 0.1 * rng.random(), y + 0.5 + 0.1 * rng.random()) for x in range(9) for y in range(9)]
    rng.shuffle(spots)
    pads = spots[:34]
    sk = Sketch(Layer([pad(*s, "A" if i < 2 else "P%d" % i) for i, s in enumerate(pads)], BOARD, edge_clearance=C))
    ask = ([sk], "A", W, C, [(0, 0)], [(0, 1)])
    assert search(*ask) is not None
    stand, soft = [], {}
    for _ in range(300):
        p = (0.6 + 8.8 * rng.random(), 0.6 + 8.8 * rng.random())
        if all(max(abs(p[0] - x), abs(p[1] - y)) > 0.3 + VIA + C for x, y in pads) \
                and all(math.dist(p, q) > 2 * VIA + C for q in stand):
            stand.append(p)
            planted = remesh.plant(sk, via(p, "V%d" % len(stand)), (CENTRE, 0))
            soft[planted[0]] = "V%d" % len(stand)
    assert search(*ask, soft=[soft]) is not None


WIDER = 0.3                  # mm more of a gap: a via and a wire beside it still do not fit, by less than a wire


def test_a_via_that_stands_at_a_place_too_full_is_one_of_those_that_take_room_there():
    sketches, conns, drills = gate([NEAR, UP], gap=1.0 + WIDER)
    w = Weave(sketches, conns, drills)
    w.place("Y")
    w.place("X", rip=False)                     # its only site is in the gap, beside Y's wire: the gap is too full
    over = sketches[0].overfull()
    assert not w.out() and w.vias == {"X": [NEAR, UP]} and over
    assert {c for place in over for c in w._takers(0, place)} == {"X", "Y"}
    assert all("Y" in w._takers(0, place) for place in over)


def test_with_no_other_site_the_wire_stays_out_or_the_gap_too_full():
    sketches, conns, drills = gate([NEAR, UP])
    failed, over, vias = weave(sketches, conns, drills)
    assert failed or over
    for sk in sketches:
        sk.check()


def pairs(seed):
    # pads on a 1 mm grid of the front, joined in pairs at random: far more crossings than one layer takes
    rnd = random.Random(seed)
    spots = rnd.sample([(x, y) for x in range(1, 10) for y in range(1, 10)], 2 * PAIRS)
    obs, conns, drills = [], {}, {}
    sites = [(x + 0.5, y + 0.5) for x in range(1, 9) for y in range(1, 9)]
    for i in range(PAIRS):
        net = "N%d" % i
        obs += [pad(*spots[2 * i], net, 0.2), pad(*spots[2 * i + 1], net, 0.2)]
        conns[net] = (net, W, C, [(0, 2 * i)], [(0, 2 * i + 1)])
        drills[net] = drill(net, sites)
    return [Sketch(Layer(obs, BOARD, edge_clearance=C)), Sketch(Layer([], BOARD, edge_clearance=C))], conns, drills


@pytest.mark.parametrize("seed", range(12))
def test_random_pairs_are_woven_through_two_layers(seed):
    sketches, conns, drills = pairs(seed)
    failed, over, vias = weave(sketches, conns, drills)
    for sk in sketches:
        sk.check()
    assert not failed and not over
    legal(sketches)


def test_descent_keeps_the_boards_legal_and_only_lowers_their_energy():
    saved, fewer = 0.0, 0
    for seed in range(6):
        sketches, conns, drills = pairs(seed)
        said = []
        w = Weave(sketches, conns, drills, said.append)
        assert not any(w.settle(TOL))
        before = w.energy()
        moves = w.descend(TOL)
        after = w.energy()
        assert not w.out() and (after[0] < before[0] if moves else after == before)
        energies = [float(m.split("energy ")[1].split()[0]) for m in said if m.startswith("descent")]
        assert energies == sorted(energies, reverse=True)
        for sk in sketches:
            sk.check()
        legal(sketches)
        saved, fewer = saved + before[0] - after[0], fewer + before[2] - after[2]
    assert saved > 0 and fewer >= 0             # (over six boards some move is found; no via is added)


@pytest.mark.parametrize("reach, again", [(8.0, []), (0.5, ["A"])])
def test_the_descent_tries_a_connection_again_only_when_a_kept_move_changed_copper_in_its_box(reach, again):
    # A at the left and B at the right of the board, each a straight wire. A is tried first and refused. B's trial
    # is made to stay, and to say it moved copper from x = `reach` to B: A is tried again only if that reaches its
    # box, and B's own move is no news to B
    obs = [pad(1, 2, "A"), pad(1, 8, "A"), pad(9, 2, "B"), pad(9, 8, "B")]
    sketches = [Sketch(Layer(obs, BOARD, edge_clearance=C)), Sketch(Layer([], BOARD, edge_clearance=C))]
    conns = {"A": ("A", W, C, [(0, 0)], [(0, 1)]), "B": ("B", W, C, [(0, 2)], [(0, 3)])}
    w = Weave(sketches, conns, {"A": drill("A"), "B": drill("B")})
    assert not any(w.settle(TOL))
    tried = []

    def move(name, energy, slack, push):
        tried.append(name)
        return (energy - 1.0, [(reach, 2.0, 9.0, 8.0)]) if tried == ["A", "B"] else None
    w._move = move
    w.descend(TOL, passes=3)
    assert tried[:2] == ["A", "B"] and tried[2:] == again


def test_a_descent_told_what_is_new_first_tries_that_and_what_has_copper_in_its_box():
    # A at the left, B at the right, C beside B: with B the news, C (its box meets B's) is tried and A is not
    obs = [pad(1, 2, "A"), pad(1, 8, "A"), pad(8, 2, "B"), pad(8, 8, "B"), pad(9, 4, "C"), pad(7, 6, "C")]
    sketches = [Sketch(Layer(obs, BOARD, edge_clearance=C)), Sketch(Layer([], BOARD, edge_clearance=C))]
    conns = {n: (n, W, C, [(0, 2 * k)], [(0, 2 * k + 1)]) for k, n in enumerate("ABC")}
    w = Weave(sketches, conns, {n: drill(n) for n in "ABC"})
    assert not any(w.settle(TOL)) and w.news == set("ABC")
    tried = []
    w._move = lambda name, energy, slack, push: tried.append(name)
    w.descend(TOL, news={"B"})
    assert sorted(set(tried)) == ["B", "C"]


def test_a_search_prices_room_only_on_ways_that_can_still_matter(monkeypatch):
    """Work, counted: how often the room of a place is added up while three boards are woven and descended. A way to a
    state already reached for less is dropped before its room is priced."""
    asked, need = [0], Sketch._need

    def counted(*args):
        asked[0] += 1
        return need(*args)
    monkeypatch.setattr(Sketch, "_need", counted)
    for seed in range(3):
        sketches, conns, drills = pairs(seed)
        w = Weave(sketches, conns, drills)
        w.settle(TOL)
        w.descend(TOL)
    assert asked[0] < 70_000            # (measured: 65 thousand, 75 thousand when every way is priced)

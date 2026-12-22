"""The records of a run (`topo.watch`): a watcher sees every step and changes nothing."""
from pcbweave.topo import watch
from pcbweave.topo.route import route
from tests.topo.test_complete import walled
from tests.topo.test_core import NO_ROOM, crowded


def test_a_watched_run_lays_the_same_copper_and_its_records_show(tmp_path):
    b = walled(2.0)                 # (a pad reached through new vias: rounds, a drawing and a descent)
    plain, said = route(b), []
    trace, ledger = watch.Trace(tmp_path / "trace.jsonl"), watch.Ledger(tmp_path / "ledger.jsonl")
    watched = route(b, None, said.append, watch.both(trace, ledger))
    assert (watched["tracks"], watched["added_vias"], watched["closed"]) == \
        (plain["tracks"], plain["added_vias"], plain["closed"])
    steps, rounds = watch.read(tmp_path / "trace.jsonl"), watch.read(tmp_path / "ledger.jsonl")
    assert len(steps) == sum(watch.kind(m) in watch.TRACED for m in said) and len(steps) > len(rounds) > 0
    assert len(rounds) == sum(watch.kind(m) == watch.ROUND for m in said)
    assert [s["step"] for s in steps] == list(range(len(steps)))
    last = [s for s in steps if "energy" in s][-1]
    assert last["out"] == 0 and last["overfull"] == 0 and last["vias"] == len(plain["added_vias"])
    # the ledger's true cost of the last round is that round's board: its vias are the net's
    assert rounds[-1]["vias"] == {"B": len(plain["added_vias"])} and rounds[-1]["cost"]["B"] > 0
    assert len(watch.show_trace(steps)) == len(steps) + 2
    assert len(watch.show_ledger(rounds, ("B",))) == len(rounds) + 1


def test_a_board_routed_twice_is_two_routings_in_the_records(tmp_path):
    trace, ledger = watch.Trace(tmp_path / "trace.jsonl"), watch.Ledger(tmp_path / "ledger.jsonl")
    done = route(crowded(*NO_ROOM), None, None, watch.both(trace, ledger), NO_ROOM[0])
    assert done["open"]                             # (connections stay out, so the board is routed again)
    steps, rounds = watch.read(tmp_path / "trace.jsonl"), watch.read(tmp_path / "ledger.jsonl")
    assert {s["routing"] for s in steps} == {r["routing"] for r in rounds} == {1, 2}
    first = {k: min(s["step"] for s in steps if s["routing"] == k) for k in (1, 2)}
    second = steps[first[2]]
    assert second["seen_at"] is None and second["changed"] == second["in"]
    assert all(s["seen_at"] is None or s["seen_at"] >= first[s["routing"]] for s in steps)
    assert len(watch.show_trace(steps)) == len(steps) + 3


def test_no_watcher_of_none():
    assert watch.both(None, None) is None

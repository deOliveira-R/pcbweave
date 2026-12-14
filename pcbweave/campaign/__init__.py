"""The route campaign: how a board is judged by the router.

One router run says little about a board: Freerouting gives the same answer to the same input, and a very
different one after a tiny change. So a board is judged by a campaign: N runs, each on a seeded variation of the
same input (the order of the nets, tiny shifts of the free parts), every round of every run logged, and the
statistics over all of them: the median and minimum count of connections left unrouted, the share of runs that
route completely (and with no DRC error), and how often each net fails; a run that ends early counts with the board
it had. A net that fails in most runs is a structural problem for the steps
upstream; one that fails rarely is noise.

    from pcbweave.campaign import campaign
    doc, home = campaign("board.kicad_pcb", n=8, seed=1000, rounds=3, passes=80,
                         archive="ARCHIVE", technology="baseline_4layer,small_via_050",
                         intent="board.toml")

    python -m pcbweave.campaign run board.kicad_pcb --runs 8 --seed 1000 --technology ... --archive DIR
    python -m pcbweave.campaign stats DIR/.../campaign.json

Modules: run (the campaign and its archive), variation (seeded variants), movable (which parts may shift), router (Docker), routerlog (what the
router says), stats (statistics and campaign.md), lock (one campaign per machine), settings (every tunable number),
kicad_route (the KiCad side, in KiCad's Python).
"""
from .run import campaign  # noqa: F401

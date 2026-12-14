"""Pre-routes from routing intents: the step after placement that lays the critical paths before the router.

    from pcbweave.preroute.derive import derive, verify
    preroutes, access, log = derive(snapshot, board)          # board: schemas.load_board("board.toml")
    verify(snapshot, preroutes, access, board)                # [] when every derived item is legal

    .venv/bin/python -m pcbweave.preroute SNAPSHOT BOARD.toml -o preroutes.json [--pinmap pinmap.json]
        [--placement placement.json] [--access access.json] [--access-out access.json]

`snapshot` is the board with the pin map and placement on it (pcbweave.snapshot.planned); the step lays the other
owners' access sites and its own copper itself, since it replaces its own. derive.py turns each intent into copper or
areas, search.py is the small maze search it uses. (This file imports nothing: derive.py imports a check, and a check
imports derive.py, so importing derive here would loop.)
"""

"""The oracle: a fast, repeatable global router that judges a board before the real
router runs. See README.md beside this file.

    from pcbweave import oracle
    result = oracle.run(planned, board=None)        # planned: pcbweave.snapshot.planned(snapshot, **decisions)
    result.oracle        # oracle.json document (schema pcbweave-oracle/1)
    result.prices        # prices.json document (source "oracle")
    result.blocked       # {net: [{"kind", "layer", "cell", "cells", "at", "overflow"}]}: the over-full places each
                         # net that does not fit takes room in
    result.no_path       # {net: connections with no path at all} (a pad off the routable board, a layer restriction)
    result.verdict       # one line

    .venv/bin/python -m pcbweave.oracle SNAPSHOT -o DIR [--pinmap M] [--placement L] [--access A] [--preroutes P]
        [--board BOARD_TOML]
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from . import output
from .model import Model, digest
from .route import Router


@dataclass
class Result:
    oracle: dict
    prices: dict
    blocked: dict
    no_path: dict
    verdict: str


def run(snapshot, board=None, source=None, prices_path="prices.json"):
    """Route every net of the board globally and judge it. snapshot: the planned board (pcbweave.snapshot.planned,
    the decisions' copper already on it); board: board.toml (its [rules] class_layers restrict each class's layers).
    source: the oracle.json `source` text (default: the snapshot's source board)."""
    start = time.perf_counter()
    router = Router(Model(snapshot, board)).run()
    seconds = time.perf_counter() - start
    src = source or "snapshot of %s" % snapshot["source"]["board"]
    doc = output.oracle_document(router, src, seconds, digest(snapshot, board), prices_path)
    return Result(doc, output.prices_document(router), output.blocked(router), dict(router.no_path),
                  output.verdict(doc))

"""pcbweave: a PCB layout method, from a board's intent to a routed board, as a Python package.

Every step reads and writes the files described in docs/CONTRACTS.md. This package root, pcbweave.snapshot and
pcbweave.kicad must stay importable by KiCad's own Python (3.9, standard library only): the exporter and the writer
run there.
"""

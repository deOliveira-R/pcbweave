"""Read what Freerouting says about one round from its log.

Freerouting writes one entry per event: a time stamp, a level (INFO, WARN, ERROR) and a message, sometimes followed
by lines without a time stamp that belong to it (the list of clearance violations, the unrouted connections). These
warnings say what the router objects to in its input, so a campaign keeps every warning verbatim and every pass's
count.

The patterns below match Freerouting 2.5.0's wording (fixtures/router/freerouting.log is a real log of it).
"""
from __future__ import annotations

import re

ENTRY = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+ (?P<level>[A-Z]+)\s+(?P<message>.*)$")
WARNING_LEVELS = ("WARN", "ERROR")
VERSION = re.compile(r"Freerouting v(?P<version>\S+)")
PRE_EXISTING = re.compile(r"Board has (?P<n>\d+) pre-existing clearance violation")
THREADS = re.compile(r"optimizer\.max_threads=(?P<n>\d+)")
FANOUT_PASS = re.compile(r"Fanout pass #(?P<pass>\d+) .*?completed in (?P<seconds>[\d.]+) seconds with "
                         r"(?P<escaped>\d+) SMD pins fanouted, (?P<not_routed>\d+) not routed")
ROUTE_PASS = re.compile(r"Auto-routing pass #(?P<pass>\d+) .*?completed in (?P<seconds>[\d.]+) seconds with score "
                        r"(?P<score>[\d.]+) \((?P<unrouted>\d+) unrouted and (?P<violations>\d+) violations\)")
STAGE_DONE = re.compile(r"Auto-routing stage completed: .*?\((?P<unrouted>\d+) unrouted and "
                        r"(?P<violations>\d+) violations\)")
SAVED = re.compile(r"Successfully saved output file")
JOB_STATE = re.compile(r"Job \S+ finished with state: (?P<state>[A-Z_]+)")


def entries(text):
    """[(level, message, verbatim)]: one per log entry, its continuation lines included in `verbatim`."""
    out = []
    for line in text.splitlines():
        m = ENTRY.match(line)
        if m:
            out.append([m["level"], m["message"], line])
        elif out:
            out[-1][2] += "\n" + line
    return [tuple(e) for e in out]


def parse(text):
    """What one round's log says:

    version            Freerouting's version, or None
    violations         clearance violations it found in the loaded design before routing (0 when it reports none)
    optimizer_threads  the optimiser's thread limit it used, or None
    fanout             [{pass, seconds, escaped, not_routed}]
    passes             [{pass, seconds, score, unrouted, violations}]: every auto-routing pass
    final              {unrouted, violations} at the end of the auto-routing stage, or None
    saved              whether it wrote its session file
    state              how it says the job ended (COMPLETED; TIMED_OUT at its own job limit), or None
    warnings           every WARN and ERROR entry, verbatim
    """
    out = {"version": None, "violations": 0, "optimizer_threads": None, "fanout": [], "passes": [], "final": None,
           "saved": False, "state": None, "warnings": []}
    for level, message, verbatim in entries(text):
        if level in WARNING_LEVELS:
            out["warnings"].append(verbatim)
        for pattern, action in _ACTIONS:
            m = pattern.search(message)
            if m:
                action(out, m)
    return out


def _number(text):
    return float(text) if "." in text else int(text)


def _record(key):
    def add(out, m):
        out[key].append({k: _number(v) for k, v in m.groupdict().items()})
    return add


def _set(key, field=None, convert=int):
    def put(out, m):
        out[key] = convert(m[field]) if field else {k: int(v) for k, v in m.groupdict().items()}
    return put


def _saved(out, m):
    out["saved"] = True


_ACTIONS = ((VERSION, _set("version", "version", str)), (PRE_EXISTING, _set("violations", "n")),
            (THREADS, _set("optimizer_threads", "n")), (FANOUT_PASS, _record("fanout")),
            (ROUTE_PASS, _record("passes")), (STAGE_DONE, _set("final")), (SAVED, _saved),
            (JOB_STATE, _set("state", "state", str)))

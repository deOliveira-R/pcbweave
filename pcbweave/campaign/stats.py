"""A campaign's statistics and its short human summary (campaign.md).

The numbers in campaign.json's `stats` come from pcbweave.schemas.campaign_stats, the one definition the validator
also uses: median and minimum of the runs' final unrouted counts (never "best of"), the share of runs that route
completely, each net's share of runs that end with it unrouted, and the same median and minimum round by round.

On top of them this module splits the failing nets at the threshold of the targets ("no net fails in more than a
quarter of runs", targets.toml metric `max_net_failure_share`):
- **structural**: fails in more than that share of runs; the cause is upstream (pins, vias, placement) and goes back
  to the step that owns it;
- **noise**: fails in that share or fewer; may be finished by hand.

With n runs a net that fails once already has a share of 1/n, so the split needs at least 1/threshold runs (four at
a quarter); with fewer, every failing net would be called structural, and the summary says so instead of splitting.

Two things the schema's numbers do not say, which the note and campaign.md add from results/run<k>.json:
- a run "complete" in the schema has nothing left unconnected, but may still break the design rules; the share of
  runs that are both fully routed and free of DRC errors is given beside it;
- runs that ended early (time limit, router failure, a tool error) are in the statistics with the board they had,
  and are named.
"""
from __future__ import annotations

import math

from ..schemas import campaign_stats, load

TAKEN = ("completed", "closed some")      # run.completion's statuses of a completed board the run kept
THRESHOLD_METRIC = "max_net_failure_share"
ANY_BOARD = "*"


def stats(runs):
    return campaign_stats(runs)


def structural_threshold(targets, board):
    """The max_net_failure_share target in force for this board: its own, else the one for every board ('*')."""
    found = {t["board"]: t["value"] for t in targets["targets"] if t["metric"] == THRESHOLD_METRIC}
    for key in (board, ANY_BOARD):
        if key in found:
            return found[key]
    raise KeyError("targets.toml has no %s target for %s or %r" % (THRESHOLD_METRIC, board, ANY_BOARD))


def load_threshold(path, board):
    return structural_threshold(load("targets", path), board)


def split_nets(net_failure_share, threshold):
    """{"structural": {net: share}, "noise": {net: share}}: above the threshold, and at or below it."""
    out = {"structural": {}, "noise": {}}
    for net, share in sorted(net_failure_share.items(), key=lambda kv: (-kv[1], kv[0])):
        out["structural" if share > threshold else "noise"][net] = share
    return out


def min_runs_for_split(threshold):
    """The fewest runs in which a net that fails once is still noise (1/n at or below the threshold)."""
    return math.ceil(1 / threshold)


def clean_share(sidecars):
    """Share of runs whose last board has nothing unconnected and no DRC error (results/run<k>.json); a board whose
    check did not run counts as not clean. None when there are no runs."""
    if not sidecars:
        return None
    return sum(1 for s in sidecars if s["rounds"] and _left(s) == 0
               and s.get("final_drc") is not None and not s["final_drc"]["errors"]) / len(sidecars)


def _left(sidecar):
    """Connections open on a run's last board: the completed one where the run took it (run.completion)."""
    done = sidecar.get("completion") or {}
    return done["unrouted"] if done.get("status") in TAKEN else sidecar["rounds"][-1]["unrouted"]


def _split_lines(st, threshold):
    need = min_runs_for_split(threshold)
    if st["runs"] < need:
        return ["structural/noise: not split, %d run(s): a net that fails once is already a share of %.2f, above %g; "
                "the split needs at least %d runs" % (st["runs"], 1 / st["runs"], threshold, need)]
    split = split_nets(st["net_failure_share"], threshold)
    return ["structural (fail in more than %g of %d runs): %s" % (threshold, st["runs"], _nets(split["structural"])),
            "noise (fail in %g of %d runs or fewer): %s" % (threshold, st["runs"], _nets(split["noise"]))]


def _ended(sidecars):
    return [s for s in sidecars if s["status"] != "done"]


def note(st, threshold, sidecars):
    """campaign.json's `note`: the split (or why there is none), the clean share, and the runs that ended early."""
    lines = _split_lines(st, threshold)
    clean = clean_share(sidecars)
    lines.append("fully routed with no DRC error: %s of runs (complete_share counts unconnected items only)"
                 % ("unknown" if clean is None else "%.2f" % clean))
    ended = _ended(sidecars)
    if ended:
        lines.append("runs that ended early, in the statistics with the board they had: %s"
                     % "; ".join("run %d after round %d: %s" % (s["run"], len(s["rounds"]), s["status"]) for s in ended))
    return "\n".join(lines)


def _nets(shares):
    return ", ".join("%s %.2f" % kv for kv in shares.items()) or "none"


def _warning_heads(sidecars):
    """{first line of a warning without its time stamp: how many rounds gave it}."""
    count = {}
    for s in sidecars:
        for r in s["rounds"]:
            for head in sorted({w.splitlines()[0].split(None, 3)[-1] for w in r["warnings"]}):
                count[head] = count.get(head, 0) + 1
    return count


def _drc_errors(drc):
    return "?" if drc is None else str(sum(drc["errors"].values()))


def markdown(campaign, threshold, sidecars):
    """campaign.md: what a person reads first."""
    st = campaign["stats"]
    settings = campaign["router"]["settings"]
    clean = clean_share(sidecars)
    out = ["# Campaign %s" % campaign["id"], "",
           "Board **%s**, started %s. %s %s, %d run(s), %s round(s) of at most %s passes each; variation %s, seed %d."
           % (campaign["board"], campaign["created"], campaign["router"]["name"], campaign["router"]["version"],
              st["runs"], settings["rounds"], settings["passes"], ", ".join(campaign["variation"]["kinds"]),
              campaign["variation"]["seed"]), "",
           "## Result", "",
           "| median unrouted | minimum | runs fully routed | fully routed with no DRC error |", "|---|---|---|---|",
           "| %g | %d | %.0f%% | %s |" % (st["median_unrouted"], st["min_unrouted"], 100 * st["complete_share"],
                                         "?" if clean is None else "%.0f%%" % (100 * clean)), ""]
    out += ["- " + line for line in _split_lines(st, threshold)]
    if st["runs"] >= min_runs_for_split(threshold):
        out += ["", "Structural nets fail too often for chance: their cause is upstream. Noise may be finished by hand."]
    out += ["", "## Round by round", "", "| round | median unrouted | minimum |", "|---|---|---|"]
    out += ["| %d | %g | %d |" % (r["round"], r["median_unrouted"], r["min_unrouted"]) for r in st["by_round"]]
    out += ["", "## Runs", "",
            "| run | status | unrouted after each round | router's own count | passes | violations before routing "
            "| DRC errors before / after | minutes |", "|---|---|---|---|---|---|---|---|"]
    side = {s["run"]: s for s in sidecars}
    for r in campaign["runs"]:
        s = side.get(r["run"], {"rounds": [], "status": "?", "round0": None, "final_drc": None})
        out.append("| %d | %s | %s | %s | %s | %s | %s / %s | %.1f |" % (
            r["run"], s["status"], " / ".join(str(x["unrouted"]) for x in r["rounds"]),
            " / ".join(str((x.get("router_final") or {}).get("unrouted", "?")) for x in s["rounds"]),
            " / ".join(str(x["passes"]) for x in r["rounds"]),
            " / ".join(str(x.get("violations", "?")) for x in r["rounds"]),
            _drc_errors((s["round0"] or {}).get("drc")), _drc_errors(s["final_drc"]), r["seconds"] / 60))
    ended = _ended(sidecars)
    if ended:
        out += ["", "## Runs that ended early (in the statistics with the board they had)", ""]
        out += ["- run %d (seed %d), after round %d: %s%s" % (s["run"], s["seed"], len(s["rounds"]), s["status"],
                                                              ": " + s["error"].splitlines()[0] if s.get("error") else "")
                for s in ended]
    heads = _warning_heads(sidecars)
    if heads:
        out += ["", "## Router warnings (rounds that gave each)", ""]
        out += ["- %d x %s" % (n, head) for head, n in sorted(heads.items(), key=lambda kv: (-kv[1], kv[0]))]
    out += ["", "Every round of every run is in campaign.json; per-pass counts, DRC counts and full warnings in "
            "results/run<k>.json; DRC reports in drc/; router logs in logs/.", ""]
    return "\n".join(out)

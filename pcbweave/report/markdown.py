"""report.md: the report in plain language, worst problems first."""
from __future__ import annotations

# the order checks are shown in: a check that broke is first, then those that found problems, then those that could not run
STATUS_ORDER = {"error": 0, "fail": 1, "skipped": 2, "pass": 3}
SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
STATUS_WORDS = {"error": "the check itself broke", "fail": "problems found", "skipped": "not run (an input is missing)",
                "pass": "no problems"}
# findings printed under a check before the rest are counted in one line (chosen: a page, not a wall)
SHOWN_PER_CHECK = 15
METRIC_DECIMALS = 3


def _where(where):
    """The short place of a finding: its coordinates, layer, net, part."""
    bits = []
    if "at" in where:
        bits.append("at (%.2f, %.2f)" % tuple(where["at"]))
    for key in ("layer", "net", "part", "zone", "island", "site", "route"):
        if key in where:
            bits.append("%s %s" % (key, where[key]))
    if "pad" in where:
        bits.append("pad %s.%s" % tuple(where["pad"]))
    if "cell" in where:
        bits.append("cell row %d col %d" % tuple(where["cell"]))
    return ", ".join(bits)


def _number(v):
    if v is None:
        return "none"
    return ("%d" % v) if float(v).is_integer() else ("%.*g" % (METRIC_DECIMALS + 1, v))


def render(report, modules=None):
    """The readable report. modules: {check name: module} (pcbweave.checks.discover()), for each check's ABOUT."""
    modules = modules or {}
    entries = report["checks"]
    counts = {s: sum(1 for e in entries if e["status"] == s) for s in STATUS_ORDER}
    lines = ["# Routability report: %s" % report["board"], ""]
    lines.append("Technology %s. Made %s in %.1f s." % (report.get("technology", "unknown"), report.get("created", "?"),
                                                         report.get("seconds", 0.0)))
    lines += ["", "**%d checks: %d found problems, %d broke, %d could not run, %d passed.**"
              % (len(entries), counts["fail"], counts["error"], counts["skipped"], counts["pass"]), ""]
    if report.get("quality"):
        lines += ["Board as it stands: " + ", ".join("%s %s" % (k.replace("_", " "), _number(v))
                                                      for k, v in sorted(report["quality"].items())) + ".", ""]
    problems = [e for e in entries if e["status"] != "pass"]
    if not problems:
        lines += ["Nothing to fix.", ""]
    for e in sorted(entries, key=lambda e: (STATUS_ORDER[e["status"]], -sum(1 for f in e["findings"] if f["severity"] == "error"),
                                            e["check"])):
        lines += ["## %s: %s" % (e["check"].replace("_", " "), STATUS_WORDS[e["status"]]), ""]
        about = getattr(modules.get(e["check"]), "ABOUT", None)
        if about:
            lines += ["*%s*" % about, ""]
        lines += [e["summary"], ""] if e["summary"] else []
        if e["metrics"]:
            lines += ["Numbers: " + ", ".join("%s = %s" % (k, _number(v)) for k, v in sorted(e["metrics"].items())) + ".", ""]
        ordered = sorted(e["findings"], key=lambda f: SEVERITY_ORDER[f["severity"]])
        for f in ordered[:SHOWN_PER_CHECK]:
            place = _where(f["where"])
            lines.append("- **%s** %s%s" % (f["severity"], f["message"], (" (%s)" % place) if place else ""))
        if len(ordered) > SHOWN_PER_CHECK:
            lines.append("- ... and %d more in report.json" % (len(ordered) - SHOWN_PER_CHECK))
        lines.append("")
    return "\n".join(lines)

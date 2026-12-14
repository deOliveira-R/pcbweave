"""Reserved sites kept clear (pcbweave.placement): does a placed part cover an access site reserved for a via?

A reserved site (access.json `reserved`) is a place the escape planner holds for a pin's via before placement; the
placement must keep parts off it. Judged on the planned board by pcbweave.placement.check:
a site is covered when a part's courtyard, on a face the site's via reaches, comes closer to its centre than the
site's radius (via pad plus its net's clearance); on the other face a part counts by its copper there. The part the
site serves may cover it.

Metric: `reserved_sites_covered` (targets.toml): reserved sites under some part.
"""
from __future__ import annotations

from ..placement.check import covered_sites
from . import finding

OWNER = "I"
ABOUT = "A place held for a via must stay clear of the parts placed around it."
NEEDS = ("access",)
USES = ()


def run(snapshot, decisions):
    hits = covered_sites(snapshot, decisions["access"])
    findings = [finding("error", "reserved_sites.covered", "%s covers reserved site %s on %s by %.3f mm"
                        % (ref, site, face, depth), part=ref, site=site)
                for site, ref, face, depth in hits]
    sites = {site for site, _, _, _ in hits}
    return {"status": "fail" if hits else "pass",
            "summary": "%d reserved sites under a part" % len(sites) if hits else "no reserved site covered",
            "metrics": {"reserved_sites_covered": len(sites)}, "findings": findings}

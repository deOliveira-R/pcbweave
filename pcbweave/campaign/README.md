# Route campaign

Why: Freerouting gives the same result every time it gets the same input, but a very different one after a tiny
change. So running it once, or again, tells little. A campaign routes N slightly different
copies of one prepared board and reports the spread.

```
pcbweave campaign run BOARD.kicad_pcb --seed 1000 --runs 8 --rounds 3 \
    --technology baseline_4layer,small_via_050 --intent board.toml \
    --archive ARCHIVE --targets TARGETS.toml
pcbweave campaign stats ARCHIVE/<board>/<id>/campaign.json --targets TARGETS.toml
```

The router is Freerouting `settings.FREEROUTING_VERSION`, looked for at `~/.pcbweave/freerouting-<version>.jar`
(the release's jar from github.com/freerouting/freerouting, renamed); `PCBWEAVE_FREEROUTING_JAR` names another.
Every campaign records the jar's SHA-256 and the version the router reports.

- **Variation** (`variation.py`): run k's seed is a hash of the campaign seed and k (a sum would make campaign 1000's
  run 1 the same as campaign 1001's run 0). It shuffles the order of the nets in the router's input, and moves every
  free part by at most `PART_SHIFT_MM` in x and y. A part is free (`movable.py`) when it is not fixed and its pads
  have room: no copper of any kind on or within clearance of them, and room to the board edge, other parts' pads
  and rule areas. Each held part and the reason are recorded in the variant. The same seed always gives the same
  variant. A campaign whose runs would get identical inputs (`--vary none` with several runs, or part_shift alone with no free part) is refused: the router would repeat itself.
- **Each round** (`run.py`): KiCad exports the DSN, the net order is applied, and Freerouting runs in its own named
  Docker container with one optimiser thread (`--router.optimizer.max_threads=1`; 2.5.0 ignores `-mt`), no network and absolute mounts. KiCad then imports the session and
  counts what is still unconnected, per net, and runs its design rules check on the routed board. The next round
  starts from that routed board; a run ends at the first round that leaves the board complete with no rule broken
  (`run._finished`), or at `--rounds`. A round is accepted only when the router exits with 0 and says it saved its
  session. The router is given its own time limit a little under the round's (settings.ROUTER_SAVE_S): at it, it stops and
  still writes its session, so a stalled optimiser costs time and not the routing (the round records `router_state`
  TIMED_OUT). Only a router that does not obey is stopped from outside: a run that passes its time budget has its
  container stopped by name.
- **Runs that end early** (time limit, router failure, tool error) stay in the statistics with the board they had
  and KiCad's count on it; leaving them out would make hard boards look easy. They are named in the note and in
  `campaign.md`.
- **Every round is kept**: in `campaign.json` (contract format) and in more detail in `results/run<k>.json`. The
  detail covers the router's count after each pass, KiCad's own unconnected count, the warnings verbatim and the
  timings.
- **Statistics** (`stats.py`): the median and minimum unrouted count, the share of runs that route completely, and
  how often each net fails. The nets are then split at `max_net_failure_share` from `targets.toml` (a quarter):
  above it a net is *structural*, at or below it *noise*. The split needs at least 1/threshold runs (four), since
  with fewer a single failure is already above it. `campaign.md` also gives the share of runs fully routed *and*
  free of DRC errors: the schema's "complete" looks at unconnected items only.
- **Queue** (`lock.py`): only one campaign runs on the machine at a time. A second one waits.
- **Archive**: one directory per campaign, holding everything needed to learn from it later (see `run.py`'s
  docstring). It holds KiCad boards, so it must lie outside any git working tree.

Every tunable number is in `settings.py`, each with where it comes from.

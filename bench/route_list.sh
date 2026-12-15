#!/bin/sh
# Every prepared board of a list routed on this machine, N at a time, and judged (the judging needs KiCad):
#   route_list.sh LIST WORK PREP_TAG RUN_TAG [N] [-- arguments of `pcbweave bench route`]
# Each run is the new folder WORK/NAME/RUN_TAG, a copy of the prepared job WORK/NAME/PREP_TAG (nothing is
# overwritten). One line per board at the end.
[ -n "$4" ] || { echo "route_list.sh LIST WORK PREP_TAG RUN_TAG [N] [-- ROUTE ARGUMENTS]"; exit 1; }
LIST=$1; WORK=$2; PREP=$3; RUN=$4; N=${5:-1}
[ $# -gt 5 ] && shift 5 || shift $#
[ "$1" = "--" ] && shift
HERE=$(cd "$(dirname "$0")" && pwd)
while read -r tier name; do
  [ -e "$WORK/$name/$RUN" ] && { echo "$WORK/$name/$RUN exists: choose another RUN_TAG"; exit 1; }
  [ -e "$WORK/$name/$PREP/job.json" ] || { echo "$WORK/$name/$PREP is not a prepared job"; exit 1; }
done < "$LIST"
while read -r tier name; do cp -r "$WORK/$name/$PREP" "$WORK/$name/$RUN"; done < "$LIST"
# exit 1 of the router is a result (connections left open), not a failure of the run
cut -d' ' -f2- "$LIST" | tr '\n' '\0' | xargs -0 -P "$N" -I{} sh -c '"$0" bench route "$@" > /dev/null 2>&1; true' \
  "${PCBWEAVE:-pcbweave}" "$WORK/{}/$RUN" "$@"
while read -r tier name; do
  job="$WORK/$name/$RUN"
  [ -e "$job/out.json" ] || { echo "$name: no out.json (the router did not finish)"; continue; }
  "${PCBWEAVE:-pcbweave}" bench judge "$job" > "$job/judge.log" 2>&1 || { echo "$name: judge failed: $(tail -1 "$job/judge.log" | cut -c1-160)"; continue; }
  python3 "$HERE/line.py" "$job"
done < "$LIST"

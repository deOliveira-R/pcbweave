#!/bin/sh
# The routed jobs an array brought back, judged here by KiCad:  judge_fetched.sh FETCHED WORK PREP_TAG RUN_TAG
# FETCHED holds the tasks' folders (FETCHED/tN/NAME/ with out.json and route.log). Each is judged in the new folder
# WORK/NAME/RUN_TAG: a copy of the prepared job WORK/NAME/PREP_TAG with the router's files added (nothing is
# overwritten). One line per board.
[ -n "$4" ] || { echo "judge_fetched.sh FETCHED WORK PREP_TAG RUN_TAG"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
for d in "$1"/t*/*/; do
  [ -d "$d" ] || continue
  name=$(basename "$d"); prep="$2/$name/$3"; job="$2/$name/$4"
  [ -e "$d/out.json" ] || { echo "$name: no out.json (the router did not finish)"; continue; }
  [ -e "$job" ] && { echo "$name: $job exists, not judged again"; continue; }
  cp -r "$prep" "$job" && cp "$d/out.json" "$d/route.log" "$job/" || { echo "$name: no prepared job $prep"; continue; }
  "${PCBWEAVE:-pcbweave}" bench judge "$job" > "$job/judge.log" 2>&1 || { echo "$name: judge failed: $(tail -1 "$job/judge.log" | cut -c1-160)"; continue; }
  python3 "$HERE/line.py" "$job"
done

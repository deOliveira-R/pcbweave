#!/bin/sh
# Every board of a list (lines: TIER NAME) prepared as a benchmark job (needs KiCad):
#   prepare_list.sh LIST BOARDS WORK TAG [DATASET]
# BOARDS is the board set's folder of boards: BOARDS/NAME/board.kicad_pcb with its project file beside it, or
# BOARDS/NAME/processed.kicad_pcb in KiCad 5 format. Each job is the new folder
# WORK/NAME/TAG (nothing is overwritten). DATASET, when given, is a new folder that gets what the router needs of
# each job (DATASET/NAME/: bare.snapshot.json, job.json, tech/): the part to send to another machine.
[ -n "$4" ] || { echo "prepare_list.sh LIST BOARDS WORK TAG [DATASET]"; exit 1; }
LIST=$1; BOARDS=$2; WORK=$3; TAG=$4; DATA=$5
[ -z "$DATA" ] || mkdir "$DATA" || exit 1
while read -r tier name; do
  job="$WORK/$name/$TAG"
  mkdir -p "$WORK/$name"
  board="$BOARDS/$name/board.kicad_pcb"; [ -f "$board" ] || board="$BOARDS/$name/processed.kicad_pcb"
  if "${PCBWEAVE:-pcbweave}" bench prepare "$board" "$job" > "$WORK/$name/$TAG.prepare.log" 2>&1; then
    if [ -n "$DATA" ]; then
      mkdir "$DATA/$name" && cp "$job/bare.snapshot.json" "$job/job.json" "$DATA/$name/" && cp -r "$job/tech" "$DATA/$name/tech"
    fi
    echo "$tier $name: prepared"
  else
    echo "$tier $name: NOT prepared: $(tail -1 "$WORK/$name/$TAG.prepare.log" | cut -c1-200)"
  fi
done < "$LIST"

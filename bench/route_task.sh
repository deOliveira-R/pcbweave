#!/bin/sh
# One task of a routing array on a job queue (needs no KiCad):  route_task.sh DATASET [arguments of `pcbweave bench route`]
# The task routes the JOB_TASK-th job folder (in name order) of DATASET, in a copy under JOB_OUT, the folder the
# queue brings back. It succeeds when the router wrote its result: connections left open are a result, not a failure.
# PCBWEAVE names the command where it is not on the path.
set -o pipefail 2>/dev/null
DATA=$1; shift
name=$(ls "$DATA" | sed -n "${JOB_TASK:-1}p")
[ -n "$name" ] || { echo "no job number ${JOB_TASK:-1} in $DATA"; exit 2; }
cp -r "$DATA/$name" "$JOB_OUT/$name"
"${PCBWEAVE:-pcbweave}" bench route "$JOB_OUT/$name" "$@"
echo "$name: router exit $?; $(tail -1 "$JOB_OUT/$name/route.log")"
[ -e "$JOB_OUT/$name/out.json" ]

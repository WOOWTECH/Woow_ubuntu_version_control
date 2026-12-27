#!/usr/bin/env bash
# CI only: fetch the public logs of this run's jobs whose collect step ran and check them with
# public-log-check.py: from the start of the collect step to its "masked N" line, nothing may be
# shown. Prints counts only; the logs are neither printed nor kept.
#
#   public-logs.sh   (needs GH_TOKEN with actions: read, RUN_ID, RUN_ATTEMPT, GITHUB_REPOSITORY)
set -euo pipefail
shopt -s inherit_errexit
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
STEP='Mask generated credentials, scrub and print the logs'
dir=${RUNNER_TEMP:?}/public-logs
mkdir -p "$dir"
jobs=$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$RUN_ID/attempts/$RUN_ATTEMPT/jobs?per_page=100" \
  --jq ".jobs[] | select(any(.steps[]?; .name == \"$STEP\" and .conclusion != \"skipped\" and .conclusion != null)) | [.id, .name] | @tsv")
[[ -n $jobs ]] || { echo 'no job of this run ran its collect step' >&2; exit 1; }
while IFS=$'\t' read -r id name; do
  file=$dir/${name//[^A-Za-z0-9._-]/_}.log
  for attempt in 1 2 3 4 5 6; do
    if gh api "repos/$GITHUB_REPOSITORY/actions/jobs/$id/logs" >"$file" 2>/dev/null && [[ -s $file ]]; then
      break
    fi
    echo "log of $name not available yet (attempt $attempt)"
    sleep 10
  done
done <<<"$jobs"
python3 -I "$HERE/public-log-check.py" --dir "$dir"

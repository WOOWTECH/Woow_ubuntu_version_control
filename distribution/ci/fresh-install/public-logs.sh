#!/usr/bin/env bash
# Run by hand after a fresh-install run has completed (no workflow job runs it): check the public
# log of every job of the run whose collect step ran, with public-log-check.py (from the start of
# the collect step to its "masked N" line nothing may be shown). Streams each log through the
# check; prints one line per job with counts only; writes nothing.
#
#   public-logs.sh <run id> [<run attempt>]   (needs gh with read access to the repository)
#
# It runs after the run, not as a job of it: in run 52135114934 a job of the run itself got no log
# of the run's other, already finished jobs through its GITHUB_TOKEN (six attempts, 10 s apart).
set -euo pipefail
shopt -s inherit_errexit
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
run=${1:?usage: public-logs.sh <run id> [<run attempt>]}
attempt=${2:-1}
repo=${GITHUB_REPOSITORY:-$(gh repo view --json nameWithOwner --jq .nameWithOwner)}
# The collect step's name (the experiment jobs of runs 1 to 6 called it "Scrub and print the logs").
jobs=$(gh api "repos/$repo/actions/runs/$run/attempts/$attempt/jobs?per_page=100" --jq '.jobs[]
  | select(any(.steps[]?; (.name == "Mask generated credentials, scrub and print the logs" or .name == "Scrub and print the logs")
      and .conclusion != "skipped" and .conclusion != null))
  | [.id, .name] | @tsv')
[[ -n $jobs ]] || { echo "no job of run $run ran its collect step" >&2; exit 1; }
total=0
failed=0
while IFS=$'\t' read -r id name; do
  total=$((total + 1))
  if ! gh api "repos/$repo/actions/jobs/$id/logs" | python3 -I "$HERE/public-log-check.py" - "$name"; then
    failed=$((failed + 1))
  fi
done <<<"$jobs"
echo "run $run: $((total - failed)) of $total job log(s) passed"
((failed == 0))

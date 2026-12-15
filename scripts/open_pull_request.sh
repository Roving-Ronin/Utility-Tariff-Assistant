#!/usr/bin/env bash
# Open a pull request for a pushed branch and, when asked, merge it, delete the branch and rebuild the plan browser.
# Used by the workflows that open (and merge) their own PRs: the plan imports, Horizon Power and Prune Plans.
#
# Every call goes through GitHub's REST API with retries. VIC Business's import of 2026-12-11 converted for an hour,
# pushed its branch, then lost it all to one 504 from the GraphQL API behind `gh pr create`. A call that timed out
# may still have worked, so before each retry the PR is looked up again: it's opened once and merged once.
#
#   scripts/open_pull_request.sh BRANCH BASE TITLE BODY_FILE MERGE
#
# MERGE is "true" to merge. Needs GH_TOKEN and GITHUB_REPOSITORY (set in Actions). Prints the PR's number.
set -euo pipefail

branch=$1 base=$2 title=$3 body_file=$4 merge=$5
repo=${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is not set}
owner=${repo%%/*}
TRIES=${TRIES:-5}
WAIT=${WAIT:-15}  # seconds before the first retry, doubled each time

# Run a command until it works, at most TRIES times
retry() {
  local n=1 wait=$WAIT
  until "$@"; do
    if [ "$n" -ge "$TRIES" ]; then
      echo "Gave up after $n tries: $*" >&2
      return 1
    fi
    echo "Try $n failed; again in ${wait}s" >&2
    sleep "$wait"
    n=$((n + 1)) wait=$((wait * 2))
  done
}

find_pr() {
  gh api "repos/$repo/pulls?head=$owner:$branch&state=all" --jq '.[0].number // empty'
}

open_pr() {
  number=$(find_pr) || return 1
  [ -n "$number" ] && return 0
  number=$(gh api "repos/$repo/pulls" -f title="$title" -f head="$branch" -f base="$base" \
    -F body=@"$body_file" --jq .number) || return 1
}

merge_pr() {
  [ "$(gh api "repos/$repo/pulls/$number" --jq .merged)" = "true" ] && return 0
  gh api -X PUT "repos/$repo/pulls/$number/merge" -f merge_method=merge --silent
}

number=""
retry open_pr
echo "Pull request #$number" >&2
if [ "$merge" = "true" ]; then
  retry merge_pr
  # The branch and the plan browser can wait for another day: a failure here doesn't fail the run
  gh api -X DELETE "repos/$repo/git/refs/heads/$branch" --silent || echo "Branch $branch not deleted" >&2
  # A merge with the workflow token doesn't start other workflows: ask for the plan browser by name
  retry gh workflow run pages.yaml --ref "$base" || echo "Plan browser not started" >&2
fi
echo "$number"

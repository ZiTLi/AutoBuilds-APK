#!/usr/bin/env bash
# Push the current branch, rebasing onto newer remote commits first.
#
# A build run takes 10-40 minutes; other commits (merged pull requests, a
# parallel workflow's bot commit) often land on main meanwhile, and a plain
# `git push` is then rejected. The bot commits here only touch generated
# files (patch-config.json state, failed-pairs.json, the Obtainium feed), so
# rebasing them onto the newer main is safe.
set -euo pipefail
branch="${1:-$(git rev-parse --abbrev-ref HEAD)}"
for attempt in 1 2 3 4 5; do
  if git push origin "HEAD:${branch}"; then
    exit 0
  fi
  echo "Push rejected (attempt ${attempt}); rebasing onto origin/${branch}..."
  sleep $((attempt * 3))
  git fetch origin "${branch}"
  git rebase "origin/${branch}"
done
echo "::error::Could not push to ${branch} after 5 attempts"
exit 1

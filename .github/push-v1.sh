#!/usr/bin/env bash
# Commit and push whatever this job built in v1/.
#
# Shared by both refresh jobs, because the push is the step that already failed twice for
# reasons that had nothing to do with the sources.
set -u

git config user.name "snowexplorer-status"
git config user.email "actions@users.noreply.github.com"
git add v1

if git diff --staged --quiet; then
  echo "nothing changed"
  exit 0
fi

git commit -m "Status $(date -u +%Y-%m-%dT%H:%MZ)"

# Two things can go wrong here and both already did.
#
# A bare push dies with "! [rejected] main -> main (fetch first)" when anyone else pushed during
# the build — a source file, a fix, another agent — and the whole run fails after the work is
# done. With two jobs this is now the normal case, not the exception: whichever finishes second
# is guaranteed to be behind.
#
# A rebase is the wrong repair: the freshly built v1/*.json always conflict with whatever shipped
# in the meantime, and the apply stops on the first one. Merging with -X ours keeps the files this
# job just produced. The two jobs write disjoint report files, so "ours" here takes this job's
# half and leaves the other job's files untouched — they are not in conflict.
for attempt in 1 2 3 4 5; do
  if git fetch origin main; then
    # A report deleted upstream must go before the merge, not during it. Deleting a source
    # leaves its old v1/ file behind in the runner's checkout, and git then refuses with
    # "CONFLICT (modify/delete)" — a conflict type -X ours does not resolve. Three attempts
    # died on exactly that for lac-blanc.json.
    git ls-tree -r --name-only origin/main -- v1 | sort > /tmp/upstream-v1.txt
    for path in v1/*.json; do
      [ -e "$path" ] || continue
      grep -qxF "$path" /tmp/upstream-v1.txt || rm -f "$path"
    done
    # The deletions have to be committed before the merge, not just staged: merge refuses to run
    # with local modifications and reports "Your local changes would be overwritten".
    git add -A v1
    if ! git diff --staged --quiet; then
      git commit -m "Drop reports whose source is gone" || true
    fi
  fi
  # A fetch that failed above skips the cleanup, and a commit that failed leaves the v1 tree
  # dirty. The merge then dies with "Your local changes to v1/lac-blanc.json would be overwritten
  # by merge" on every attempt, even though the next fetch succeeds. Commit what is left.
  git add -A v1
  if ! git diff --staged --quiet; then
    git commit -q -m "Prepare v1 for merge" || true
  fi
  if git fetch origin main \
     && git merge -X ours --no-edit origin/main \
     && git push; then
    echo "pushed on attempt $attempt"
    exit 0
  fi
  git merge --abort 2>/dev/null || true
  echo "push attempt $attempt failed, retrying"
  sleep 15
done

echo "push did not land"
exit 1

#!/usr/bin/env bash
# Recompute on the newest state if another workflow wins the Git push.
set -euo pipefail

mode=$1
shift
state=$(mktemp -d)
trap 'git worktree remove --force "$state" 2>/dev/null || rmdir "$state" 2>/dev/null || true' EXIT
branch=refs/heads/work-reference
tracking=refs/remotes/origin/work-reference

for attempt in 1 2 3; do
    git fetch --no-tags origin "refs/heads/main:refs/remotes/origin/main"
    git fetch --no-tags --depth=1 origin "+$branch:$tracking"
    base=$(git rev-parse "$tracking")
    git worktree add --detach --no-checkout "$state" "$base"
    # The disposable reference tree needs every retained pickup and carry file.
    git -C "$state" -c core.sparseCheckout=false -c index.sparse=false checkout --detach "$base"
    python work_pickup.py "$mode" --state "$state" \
      --run "$GITHUB_RUN_ID" --attempt "$GITHUB_RUN_ATTEMPT" "$@"
    if [[ -d "$state/data" ]]; then
        git -C "$state" -c core.sparseCheckout=false -c index.sparse=false add -A -- data
    fi
    if git -C "$state" diff --cached --quiet; then
        exit 0
    fi
    git -C "$state" -c user.name='github-actions[bot]' \
      -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
      commit -m "Update Work reference ($mode)"
    if git -C "$state" push origin "HEAD:$branch"; then
        exit 0
    fi
    remote=$(git ls-remote --exit-code origin "$branch")
    if [[ "${remote%%$'\t'*}" == "$base" || $attempt == 3 ]]; then
        exit 1
    fi
    git worktree remove --force "$state"
done
